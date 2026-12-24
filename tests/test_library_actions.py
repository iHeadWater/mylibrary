"""Cross-client acceptance against a disposable vault, never the user's config."""

import io
import json
import os
import shutil

import pytest

from hydrolitagent.daoyuan import contract, workflow
from hydrolitagent.library_service.actions import Actions, Caller
from hydrolitagent.library_service.catalog import Library
from hydrolitagent.topics import cli
from scripts.hermes_video_preflight import Problem
from scripts.library_service import sample

SPEC = {
    "title": "人工智能产业",
    "slug": "ai-industry",
    "goal": "关注产业变化",
    "steps": ["核实来源", "查阅资料"],
}
LINK = {"url": "https://example.org/work", "title": "资料"}
NOTE = {"reason": "关联应用", "limits": "仅参考", "summary": "产业近况"}
URL = "https://youtu.be/X4SyCMN4P8Y?si=private"


def snapshot(vault):
    return {
        str(p.relative_to(vault)): p.read_bytes()
        for p in vault.rglob("*")
        if p.is_file()
    }


@pytest.fixture
def library(tmp_path, monkeypatch):
    if not shutil.which("rclone") or os.name != "posix":
        pytest.skip("publisher runs on a Docker Linux host")
    for key in list(os.environ):
        if key.startswith(("RCLONE_", "HERMES_")):
            monkeypatch.delenv(key)
    base = tmp_path.resolve()
    root = base / "vault"
    root.mkdir()
    sample(root, "sample-id")
    (root / "方向/河流/refs.toml").write_text("# my hand-written comment\n")
    assert cli.build(root)["ok"]
    state = base / "state"
    state.mkdir()
    lib = Library.local(root, "sample", "sample-id")
    engine = Actions(lib, state)

    def call(tool, message="one", *, role="phone", session="dm", stream=None, **args):
        return engine.execute(
            Caller(role, session, message),
            tool,
            {"vault": "sample", **args},
            stream=stream,
        )

    call.engine, call.state, call.vault, call.lib = engine, state, root, lib
    return call


def choice(preview):
    return {k: preview[k] for k in ("job", "confirmation")}


def test_preview_commit_and_receipt_survive_restart(library):
    call = library
    before = snapshot(call.vault)
    preview = call("preview_change", new_topic=SPEC, link=LINK)
    assert preview["status"] == "needs_confirmation" and "资料" in preview["markdown"]
    assert call("preview_change", new_topic=SPEC, link=LINK) == preview
    assert snapshot(call.vault) == before
    with pytest.raises(Problem):
        call("commit_change", **choice(preview))
    with pytest.raises(Problem):
        call("commit_change", "reply", session="other", **choice(preview))
    with pytest.raises(Problem):
        call("commit_change", "reply", role="pc", **choice(preview))
    receipt = call("commit_change", "reply", **choice(preview))
    assert receipt["status"] == "saved" and receipt["topic"] == "ai-industry"
    assert len(receipt["publish_version"]) == 64
    assert "人工智能产业" in (call.vault / "topics/_generated/_topics.md").read_text(
        "utf8"
    )
    view = call.lib.read("sample", "show", {"slug": "ai-industry"})
    assert view["refs"][0]["value"] == LINK["url"]
    after = snapshot(call.vault)
    assert call("commit_change", "reply", **choice(preview)) == receipt
    restarted = Actions(call.lib, call.state)
    assert (
        restarted.execute(
            Caller("phone", "dm", "new"),
            "get_receipt",
            {"vault": "sample", "job": preview["job"]},
        )
        == receipt
    )
    assert snapshot(call.vault) == after


def test_only_link_does_not_rewrite_comments_or_duplicate(library):
    draft = library("preview_change", topic="river", link=LINK)
    assert "方向/河流/refs.toml" in draft["files"]
    library("commit_change", "save", **choice(draft))
    assert (
        (library.vault / "方向/河流/refs.toml")
        .read_text("utf8")
        .startswith("# my hand-written")
    )
    assert (
        library("preview_change", "again", topic="river", link=LINK)["status"]
        == "already_saved"
    )


def test_conflict_blocks_before_first_write_and_cancel_closes(library):
    preview = library("preview_change", topic="river", link=LINK)
    (library.vault / "方向/河流/index.md").write_bytes(b"# user changes")
    before = snapshot(library.vault)
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        library("commit_change", "yes", **choice(preview))
    assert library("cancel_job", "no", job=preview["job"])["status"] == "cancelled"
    with pytest.raises(Problem):
        library("commit_change", "late", **choice(preview))
    assert before == snapshot(library.vault)


def test_partial_publication_is_resumable_and_locks_other_writers(library, monkeypatch):
    preview = library("preview_change", new_topic=SPEC, link=LINK)
    drive = library.engine.drive
    original = drive.upload
    written = []

    def interrupt(path, *a):
        if written:
            raise Problem("DRIVE_UNAVAILABLE")
        written.append(path)
        original(path, *a)

    monkeypatch.setattr(drive, "upload", interrupt)
    with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
        library("commit_change", "accept", **choice(preview))
    assert library("get_job", "check", job=preview["job"])["status"] == "incomplete"
    assert library("pending_change", "pending")["job"] == preview["job"]
    for op, params in [
        ("cancel_job", {"job": preview["job"]}),
        ("preview_change", {"new_topic": SPEC}),
    ]:
        with pytest.raises(Problem, match="UNFINISHED_UPLOAD"):
            library(op, "wrong", **params)
    monkeypatch.setattr(drive, "upload", original)
    assert library("commit_change", "continue", **choice(preview))["status"] == "saved"


def test_pc_needs_independent_approval_and_message_cannot_double_grant(library):
    draft = library("preview_change", role="pc", new_topic=SPEC)
    with pytest.raises(Problem, match="APPROVAL_REQUIRED"):
        library("commit_change", "yes", role="pc", **choice(draft))
    library.engine.approve(draft["job"], draft["confirmation"])
    assert (
        library("commit_change", "yes", role="pc", **choice(draft))["status"] == "saved"
    )
    a = library("preview_change", "first", topic="river", link=LINK)
    library("commit_change", "shared", **choice(a))
    b = library("preview_change", "second", topic="rain", link=LINK)
    with pytest.raises(Problem, match="CONFIRMATION_REQUIRED"):
        library("commit_change", "shared", **choice(b))


def test_ordinary_upload_hash_no_paths_and_attachment_in_custom_topic(library):
    raw = b"paper body"
    payload = {
        "filename": "资料.pdf",
        "sha256": contract.fingerprint(raw),
        "size": len(raw),
    }
    original = snapshot(library.vault)
    with pytest.raises(Problem):
        library(
            "upload_file",
            stream=io.BytesIO(raw),
            **dict(payload, filename="../secrets.pdf"),
        )
    with pytest.raises(Problem):
        library(
            "upload_file",
            stream=io.BytesIO(raw + b"."),
            **dict(payload, sha256="0" * 64),
        )
    file = library("upload_file", "file", stream=io.BytesIO(raw), **payload)
    with pytest.raises(Problem):
        library(
            "preview_change", session="another", topic="river", attachment=file["job"]
        )
    preview = library("preview_change", topic="river", attachment=file["job"])
    assert snapshot(library.vault) == original
    receipt = library("commit_change", "ok", **choice(preview))
    assert (library.vault / receipt["material"]).read_bytes() == raw
    assert "资料.pdf" in (library.vault / receipt["index"]).read_text("utf8")


@pytest.mark.parametrize(
    "payload",
    [
        {"topic": "river", "link": {"url": "/etc/passwd"}},
        {"topic": "river", "link": {"url": "https://x:y@example.org/"}},
        {"topic": "river", "link": LINK, "new_topic": SPEC},
        {"topic": "river", "attachment": "../credentials"},
        {"new_topic": SPEC, "confirmed": True},
    ],
)
def test_invalid_requests_never_write(library, payload):
    before = snapshot(library.vault)
    with pytest.raises(Problem):
        library("preview_change", **payload)
    assert snapshot(library.vault) == before


def test_expired_or_mutated_proposal_is_never_published(library, monkeypatch):
    preview = library("preview_change", new_topic=SPEC)
    path = library.state / (preview["job"] + ".json")
    data = workflow.load(path)
    with monkeypatch.context() as mp:
        mp.setattr(workflow.time, "time", lambda: data["created"] + 3700)
        with pytest.raises(Problem):
            library("commit_change", "expired", **choice(preview))
    data["choices"][0]["goal"] = "not approved"
    workflow.save(path, data)
    with pytest.raises(Problem):
        library("commit_change", "tampered", **choice(preview))


@pytest.fixture
def worker(library, monkeypatch, tmp_path):
    from hydrolitagent.daoyuan import media, remote
    from hydrolitagent.daoyuan.worker.node import Service

    node = Service(tmp_path.resolve() / "node", "X" * 64)

    class Client:
        origin = remote.MINI_ORIGIN

        def __init__(self, state, job, scope):
            self.key = job
            self.scope = scope

        def call(self, op, data=None):
            return node.call(self.key, self.scope, op, data)

        def asset(self, i):
            return node.asset(self.key, self.scope, i)

        def upload(self, stream, size):
            return node.upload(self.key, self.scope, stream, size)

    monkeypatch.setattr(remote, "Client", Client)
    monkeypatch.setattr(
        media, "collect", lambda *a, **kw: pytest.fail("local media forbidden")
    )
    monkeypatch.setenv("MYLIBRARY_VIDEO_ROOT", str(library.state))
    return node


def finish_video(worker):
    pytest.importorskip("numpy")
    from test_daoyuan_node import make_work

    from hydrolitagent.daoyuan.worker import pipeline

    key, spec = worker.claim()
    make_work(worker.root / key)
    pipeline.import_video(worker.root / key, spec)
    worker.finish(key, "ready")
    return key


def test_youtube_to_topic_with_real_pc_import_and_second_topic(worker, library):
    before = snapshot(library.vault)
    proposal = library("submit_job", url=URL)
    assert proposal["status"] == "needs_consent" and worker.claim() is None
    assert library("submit_job", url=URL) == proposal
    job = proposal["job"]
    with pytest.raises(Problem):
        library("authorize_job", **choice(proposal))
    assert library("authorize_job", "charge", **choice(proposal))["status"] == "queued"
    assert library("authorize_job", "charge", **choice(proposal))["status"] == "queued"
    with pytest.raises(Problem):
        library("submit_job", "repeat", url=URL)
    assert finish_video(worker) == job
    assert library("get_job", "status", job=job)["status"] == "ready"
    text = library("read_preview", "review", job=job)
    assert "图｜" in text["markdown"] and "正文第二段" in text["markdown"]
    preview = library("preview_change", "plan", job=job, new_topic=SPEC, note=NOTE)
    assert snapshot(library.vault) == before
    with pytest.raises(Problem):
        library("commit_change", "charge", **choice(preview))
    receipt = library("commit_change", "accept", **choice(preview))
    assert receipt["images"] == 1
    assert (
        library("preview_change", "plan", job=job, new_topic=SPEC, note=NOTE) == receipt
    )
    with pytest.raises(Problem, match="JOB_CONFLICT"):
        library("submit_job", url="https://youtu.be/abcdefghijk")
    source = (library.vault / receipt["source"]).read_text("utf8")
    assert "## 全文整理" in source and "正文第二段" in source
    transcript = library.vault / receipt["transcript"]
    assert (
        transcript.read_bytes()
        == (worker.root / job / "out/transcript.json").read_bytes()
    )
    assert (transcript.parent / "f0004.jpg").read_bytes() == (
        worker.root / job / "out/f0004.jpg"
    ).read_bytes()
    from hydrolitagent.daoyuan import delivery

    pc_text = (worker.root / job / "out/note.md").read_text("utf8")
    manifest = json.loads((worker.root / job / "manifest.json").read_text("utf8"))
    assert source == delivery.prepare_video({}, manifest, pc_text)[1]
    assert NOTE["reason"] in (library.vault / receipt["interpretation"]).read_text(
        "utf8"
    )
    assert library.lib.read("sample", "show", {"slug": SPEC["slug"]})["videos"] == [
        "youtube-X4SyCMN4P8Y"
    ]
    assert (
        library(
            "submit_job", "duplicate", url="https://www.youtube.com/watch?v=X4SyCMN4P8Y"
        )["status"]
        == "already_saved"
    )
    attached = library("preview_change", "second", url=URL, topic="river", note=NOTE)
    saved = library("commit_change", "also", **choice(attached))
    assert saved["source"] == receipt["source"] and worker.claim() is None
    assert saved["interpretation"].startswith("方向/河流/")
    assert len(list(library.vault.glob("sources/videos/*.md"))) == 1


def test_pc_brief_preview_and_commit(library, worker, tmp_path):
    from test_brief_cards import KEY, VALID_BODY, _paper_input

    from hydrolitagent.daoyuan.worker import pipeline

    before = snapshot(library.vault)
    proposal = library(
        "submit_job",
        brief={
            "paper": json.loads(_paper_input(tmp_path).read_bytes()),
            "body": VALID_BODY,
        },
    )
    library("authorize_job", "start", **choice(proposal))
    key, spec = worker.claim()
    assert "secret.pdf" not in str(spec)
    pipeline.brief(worker.root / key, spec)
    worker.finish(key, "ready")
    preview = library("preview_change", "read", job=key)
    assert (
        snapshot(library.vault) == before and VALID_BODY.strip() in preview["markdown"]
    )
    result = library("commit_change", "yes", **choice(preview))
    assert result["source"] == f"cards/{KEY}/card_brief.md"
    assert (library.vault / result["record"]).read_bytes() == (
        worker.root / key / "out/brief.json"
    ).read_bytes()


def test_worker_failure_stops_until_new_consent(worker, library):
    request = library("submit_job", url=URL)
    library("authorize_job", "start", **choice(request))
    key, _spec = worker.claim()
    worker.finish(key, "failed", "NO_TRANSCRIPT")
    status = library("get_job", "check", job=key)
    assert status["error"] == "NO_TRANSCRIPT"
    assert status["may_incur_cost"] and status["usage"] == request["usage"]
    assert (
        library("get_job", "check-again", job=key)["confirmation"]
        == status["confirmation"]
    )
    with pytest.raises(Problem):
        library("authorize_job", "check", **choice(status))
    assert library("authorize_job", "retry", **choice(status))["attempt"] == 2
    assert library("cancel_job", "cancel", job=key)["status"] == "cancelled"
    assert worker.claim() is None


def test_no_worker_no_fallback(library):
    with pytest.raises(Problem, match="NODE_NOT_CONFIGURED"):
        library("submit_job", url=URL)


def test_local_video_backed_up_before_separate_compute_consent(library, worker):
    clip = b"0000ftypisom" * 600
    result = library(
        "upload_file",
        filename="lecture.mp4",
        sha256=contract.fingerprint(clip),
        size=len(clip),
        stream=io.BytesIO(clip),
    )
    assert result["status"] == "needs_backup_consent"
    with pytest.raises(Problem):
        library("submit_job", "early", preserved=result["job"])
    with pytest.raises(Problem):
        library("preserve_file", **choice(result))
    saved = library("preserve_file", "protect", **choice(result))
    assert (library.vault / saved["original"]).read_bytes() == clip
    proposal = library("submit_job", "submit", preserved=result["job"])
    assert worker.claim() is None
    assert library("authorize_job", "compute", **choice(proposal))["status"] == "queued"
    key, spec = worker.claim()
    assert spec["kind"] == "file" and spec["sha256"] == contract.fingerprint(clip)
    assert (library.vault / saved["original"]).read_bytes() == clip
    pytest.importorskip("numpy")
    from test_daoyuan_node import make_work

    from hydrolitagent.daoyuan.worker import pipeline

    work = make_work(worker.root / key, spec["id"], spec["title"])
    meta = pipeline.read(work / "meta.json")
    meta.update(source="file", date="2026-01-01", original_path="input.mp4")
    pipeline.dump(work / "meta.json", meta)
    from hydrolitagent.literature.video_notes import assemble

    assemble.write_note(
        work,
        meta,
        pipeline.read(work / "outline.json")["sections"],
        pipeline.read(work / "bodies.json"),
        pipeline.read(work / "layout.json"),
        pipeline.read(work / "full.json"),
        blocks=1,
        shots=[{"usable": True}],
    )
    pipeline.import_video(worker.root / key, spec)
    worker.finish(key, "ready")
    preview = library("preview_change", "draft", job=key, topic="river", note=NOTE)
    receipt = library("commit_change", "archive", **choice(preview))
    assert (library.vault / receipt["original"]).read_bytes() == clip
    assert receipt["original"] in (library.vault / receipt["source"]).read_text("utf8")
    assert not list(library.state.rglob("*.mp4"))


def test_old_request_never_grants_a_different_change(library):
    library("preview_change", "first", topic="rain", link=LINK)
    draft = library("preview_change", "second", topic="river", link=LINK)
    with pytest.raises(Problem, match="CONFIRMATION_REQUIRED"):
        library("commit_change", "first", **choice(draft))
    receipt = library("commit_change", "new", **choice(draft))
    assert library("preview_change", "second", topic="river", link=LINK) == receipt


def test_invalidated_attachment_or_directory_cannot_commit(library):
    raw = b"paper"
    params = {
        "filename": "abc.pdf",
        "sha256": contract.fingerprint(raw),
        "size": len(raw),
    }
    upload = library("upload_file", "file", stream=io.BytesIO(raw), **params)
    draft = library("preview_change", "plan", topic="river", attachment=upload["job"])
    with pytest.raises(Problem):
        library("commit_change", "file", **choice(draft))
    library("cancel_job", "cancel", job=upload["job"])
    with pytest.raises(Problem):
        library("commit_change", "save", **choice(draft))
    target = library.vault / "方向/河流/materials/abc.pdf"
    target.mkdir(parents=True)
    upload = library("upload_file", "file2", stream=io.BytesIO(raw), **params)
    with pytest.raises(Problem, match="MATERIAL_EXISTS"):
        library("preview_change", "other", topic="river", attachment=upload["job"])


def test_conflict_after_journaling_but_before_network_writes_can_cancel(
    library, monkeypatch
):
    draft = library("preview_change", topic="rain", link=LINK)
    original = workflow.publish

    def hand_edit(*args):
        (library.vault / "topics/rain/index.md").write_text("Manual edit")
        return original(*args)

    monkeypatch.setattr(workflow, "publish", hand_edit)
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        library("commit_change", "yes", **choice(draft))
    assert library("cancel_job", "stop", job=draft["job"])["status"] == "cancelled"
    assert (
        library("preview_change", "again", topic="river", link=LINK)["status"]
        == "needs_confirmation"
    )


def test_explicit_link_secrets_refused(library):
    with pytest.raises(Problem, match="INVALID_LINK"):
        library(
            "preview_change",
            topic="rain",
            link={"url": "https://example.org/?id=123&token=SECRET"},
        )


def test_transfer_interrupted_before_journal_reuses_verified_content(
    library, monkeypatch
):
    raw = b"file"
    from hydrolitagent.library_service import actions

    monkeypatch.setattr(actions, "STAGING_LIMIT", len(raw) + 1)
    data = {
        "filename": "doc.pdf",
        "sha256": contract.fingerprint(raw),
        "size": len(raw),
    }
    with monkeypatch.context() as mp:
        original = workflow.save

        def fail_job(path, record):
            if path.suffix == ".json":
                raise OSError
            return original(path, record)

        mp.setattr(workflow, "save", fail_job)
        with pytest.raises(OSError):
            library("upload_file", "transfer", stream=io.BytesIO(raw), **data)
    assert (
        library("upload_file", "transfer", stream=io.BytesIO(raw), **data)["status"]
        == "uploaded"
    )


def test_link_preview_and_placeholder_promotion(library):
    draft = library(
        "preview_change",
        topic="river",
        link={"url": "https://www.youtube.com/watch?v=X4SyCMN4P8Y"},
    )
    assert draft["link"]["parameters"] and "?" not in draft["link"]["url"]
    library("commit_change", "save", **choice(draft))
    folder = library.vault / "sources/videos"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "example.md").write_text(
        "---\nsource_id: video:youtube-X4SyCMN4P8Y\nplatform: youtube\n---\n"
    )
    assert cli.build(library.vault)["ok"]
    update = library("preview_change", "promote", topic="river", link={"url": URL})
    library("commit_change", "apply", **choice(update))
    assert "my hand-written comment" in (
        library.vault / "方向/河流/refs.toml"
    ).read_text("utf8")


def test_retry_authorization_before_first_worker_request(worker, library, monkeypatch):
    from hydrolitagent.daoyuan import remote

    request = library("submit_job", url=URL)

    def unavailable(*args):
        raise Problem("DRIVE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(remote, "existing", unavailable)
        with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
            library("authorize_job", "start", **choice(request))
    assert library("authorize_job", "start", **choice(request))["status"] == "queued"


def test_untouched_video_commit_can_be_cancelled(worker, library, monkeypatch):
    request = library("submit_job", url=URL)
    library("authorize_job", "charge", **choice(request))
    key = finish_video(worker)
    draft = library("preview_change", "plan", job=key, topic="river", note=NOTE)
    original = workflow.publish

    def change(*args):
        (library.vault / "topics/rain/index.md").write_text("Manual change")
        return original(*args)

    monkeypatch.setattr(workflow, "publish", change)
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        library("commit_change", "accept", **choice(draft))
    assert library("cancel_job", "stop", job=key)["status"] == "cancelled"
    assert library("pending_change", "check")["status"] == "clear"


def test_bad_media_does_not_consume_disk(library, worker):
    data = b"_" * 1200
    with pytest.raises(Problem, match="INVALID_LOCAL_VIDEO"):
        library(
            "upload_file",
            filename="bad.mp4",
            stream=io.BytesIO(data),
            size=len(data),
            sha256=contract.fingerprint(data),
        )
    assert not list(library.state.rglob("*.mp4"))


def test_cancel_in_flight_worker_waits_for_worker(library, worker):
    draft = library("submit_job", url=URL)
    library("authorize_job", "run", **choice(draft))
    key, _ = worker.claim()
    assert library("cancel_job", "stop", job=key)["status"] == "stopping"
    worker.finish(key, "failed", "FAILED")
    assert library("get_job", "check", job=key)["status"] == "cancelled"
    assert library("submit_job", "again", url=URL)["status"] == "needs_consent"


def test_crash_before_final_preview_keeps_worker_result_reusable(
    library, worker, monkeypatch
):
    draft = library("submit_job", url=URL)
    library("authorize_job", "run", **choice(draft))
    key = finish_video(worker)
    save = workflow.save

    def interrupt(path, value):
        if isinstance(value, dict) and "route" in value:
            raise OSError("failed save")
        return save(path, value)

    with monkeypatch.context() as m:
        m.setattr(workflow, "save", interrupt)
        with pytest.raises(OSError):
            library("preview_change", "preview", job=key, topic="river", note=NOTE)
    assert library("get_job", "query", job=key)["status"] == "ready"
    assert (
        library("preview_change", "preview", job=key, topic="river", note=NOTE)[
            "status"
        ]
        == "needs_confirmation"
    )


def test_retry_can_recover_after_drive_error_and_expiry(library, worker, monkeypatch):
    from hydrolitagent.daoyuan import remote

    request = library("submit_job", url=URL)
    library("authorize_job", "first", **choice(request))
    key, _ = worker.claim()
    worker.finish(key, "failed", "NO_TRANSCRIPT")
    retry = library("get_job", "check", job=key)

    def unavailable(*args):
        raise Problem("DRIVE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(remote, "existing", unavailable)
        with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
            library("authorize_job", "again", **choice(retry))
    assert library("authorize_job", "again", **choice(retry))["attempt"] == 2
    worker.claim()
    library("cancel_job", "stop", job=key)
    worker.finish(key, "failed", "FAILED")
    worker.expire()
    assert library("get_job", "done", job=key)["status"] == "expired"
    assert library("submit_job", "fresh", url=URL)["status"] == "needs_consent"


def test_bounded_storage_and_readiness_during_drive_loss(library, worker, monkeypatch):
    from hydrolitagent.library_service import actions

    clip = b"123"
    data = {
        "size": len(clip),
        "filename": "input.txt",
        "sha256": contract.fingerprint(clip),
    }
    monkeypatch.setattr(actions, "STAGING_LIMIT", 5)
    uploaded = library("upload_file", "one", stream=io.BytesIO(clip), **data)
    with pytest.raises(Problem, match="STAGING_FULL"):
        library("upload_file", "two", stream=io.BytesIO(clip), **data)

    def down():
        raise Problem("DRIVE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(library.engine.drive, "marker", down)
        assert library("check_worker", "health")["status"] == "offline"
        assert (
            library("cancel_job", "cancel", job=uploaded["job"])["status"]
            == "cancelled"
        )
    assert (
        library("upload_file", "two", stream=io.BytesIO(clip), **data)["status"]
        == "uploaded"
    )


def test_get_image_verifies_pc_bytes_and_scope(worker, library):
    import base64

    draft = library("submit_job", url=URL)
    assert draft["may_incur_cost"] and draft["usage"]["max_seconds"] > 0
    library("authorize_job", "start", **choice(draft))
    key = finish_video(worker)
    with pytest.raises(Problem, match="SCOPE_MISMATCH"):
        library("read_image", "read", job=key, image=1, session="other")
    file = worker.root / key / "out/f0004.jpg"
    response = library("read_image", "read", job=key, image=1)
    assert base64.b64decode(response["jpeg"]) == file.read_bytes()
    file.write_bytes(b"changed")
    with pytest.raises(Problem):
        library("read_image", "read", job=key, image=1)


@pytest.mark.parametrize("query", ["check_worker", "pending_change"])
def test_status_message_does_not_authorize_worker(query, worker, library):
    proposal = library("submit_job", url=URL)
    library(query, "check")
    with pytest.raises(Problem, match="CONFIRMATION_REQUIRED"):
        library("authorize_job", "check", **choice(proposal))
    assert worker.claim() is None
