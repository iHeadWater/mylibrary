"""Cross-client acceptance against a disposable vault, never the user's config."""

import hashlib
import importlib
import io
import itertools
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from hydrolitagent.common import Problem
from hydrolitagent.library_service.catalog import Library
from hydrolitagent.library_service.context import Caller
from hydrolitagent.topics import cli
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
WEB_URL = "https://example.org/flood"
WEB_PAYLOAD = {
    "schema_version": 1,
    "source": {
        "url": WEB_URL,
        "title": "洪水证据",
        "coverage": "full",
        "passages": [{"id": "p1", "text": "河道水位证据。"}],
    },
    "note": {"summary": "网页结论", "citations": ["p1"]},
}
SUBJECT = "1" * 64
SESSION = "2" * 64
OTHER_SUBJECT = "3" * 64
OTHER_SESSION = "4" * 64
APPROVAL = "5" * 64
LOCAL_SUBJECT = "6" * 64
LOCAL_SESSION = "7" * 64
ALL_PERMISSIONS = frozenset(
    {"topics.read", "notes.read", "archive.write", "worker.execute"}
)


def v2(name, *members):
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-02B RED: 冻结接口 {name} 尚未实现，请按矩阵创建：{exc}")
    missing = [member for member in members if not hasattr(module, member)]
    if missing:
        pytest.fail(f"QA-02B RED: {name} 缺少冻结接口成员 {missing}")
    return module


def opaque(label):
    return hashlib.sha256(str(label).encode("utf-8")).hexdigest()


def fingerprint(data):
    return v2("hydrolitagent.worker.contract", "fingerprint").fingerprint(data)


def caller(
    message="one",
    *,
    client_type="gateway",
    client_id=None,
    subject=SUBJECT,
    session=SESSION,
    permissions=ALL_PERMISSIONS,
):
    if client_type == "local":
        return Caller(
            client_id or "pc",
            "local",
            subject,
            session,
            opaque(message),
            permissions,
        )
    return Caller(
        client_id or "gw",
        "gateway",
        subject,
        opaque(session),
        opaque(message),
        permissions,
    )


def snapshot(vault):
    return {
        str(p.relative_to(vault)): p.read_bytes() for p in vault.rglob("*") if p.is_file()
    }


@pytest.fixture
def library(tmp_path, monkeypatch):
    if not shutil.which("rclone"):
        pytest.skip("rclone local backend unavailable")
    for key in list(os.environ):
        if key.startswith(("RCLONE_", "HERMES_")):
            monkeypatch.delenv(key)
    base = tmp_path.resolve()
    config = base / "rclone.conf"
    config.write_text(
        "[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.chdir(base)
    root = base / "vault"
    root.mkdir()
    sample(root, "sample-id")
    (root / "方向/河流/refs.toml").write_text("# my hand-written comment\n")
    assert cli.build(root)["ok"]
    state = base / "state"
    state.mkdir()
    lib = Library.local(root, "sample", "sample-id")
    Actions = v2("hydrolitagent.library_service.actions", "Actions").Actions
    engine = Actions(lib, state)
    approvals = itertools.count(1)

    def call(
        tool,
        message="one",
        *,
        client_type="gateway",
        client_id=None,
        subject=SUBJECT,
        session=SESSION,
        permissions=ALL_PERMISSIONS,
        stream=None,
        **args,
    ):
        return engine.execute(
            caller(
                message,
                client_type=client_type,
                client_id=client_id,
                subject=subject,
                session=session,
                permissions=permissions,
            ),
            tool,
            {"vault": "sample", **args},
            stream=stream,
        )

    def grant(
        draft,
        action,
        *,
        client_type="gateway",
        client_id=None,
        subject=SUBJECT,
        session=SESSION,
        message=None,
        permissions=ALL_PERMISSIONS,
    ):
        if client_type == "local":
            return engine.approve(draft["job"], draft["confirmation"])
        label = message or f"approval-{next(approvals)}"
        return engine.execute(
            caller(
                label,
                client_type="gateway",
                client_id=client_id,
                subject=subject,
                session=session,
                permissions=permissions,
            ),
            "record_approval",
            {
                "vault": "sample",
                "job": draft["job"],
                "action": action,
                "confirmation": draft["confirmation"],
            },
        )

    call.engine, call.state, call.vault, call.lib = engine, state, root, lib
    call.caller, call.grant = caller, grant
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
    call.grant(preview, "commit_change")
    with pytest.raises(Problem):
        call("commit_change", "reply", session="other", **choice(preview))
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
    Actions = v2("hydrolitagent.library_service.actions", "Actions").Actions
    restarted = Actions(call.lib, call.state)
    assert (
        restarted.execute(
            call.caller("new"),
            "get_receipt",
            {"vault": "sample", "job": preview["job"]},
        )
        == receipt
    )
    assert snapshot(call.vault) == after


def test_completed_commit_replay_clears_only_its_empty_started_marker(library, monkeypatch):
    call = library
    preview = call("preview_change", "completed-marker-preview", topic="river", link=LINK)
    call.grant(preview, "commit_change")
    receipt = call("commit_change", "completed-marker-commit", **choice(preview))
    assert receipt["status"] == "saved"

    own_marker = call.state / (preview["job"] + ".started")
    other_marker = call.state / ("f" * 20 + ".started")
    own_marker.touch()
    other_marker.touch()
    before = snapshot(call.vault)
    publication = v2("hydrolitagent.archive.publication", "publish")
    monkeypatch.setattr(
        publication,
        "publish",
        lambda *args, **kwargs: pytest.fail("completed replay republished content"),
    )

    replay = call("commit_change", "completed-marker-commit", **choice(preview))
    assert replay == receipt
    assert not own_marker.exists()
    assert other_marker.is_file()
    assert snapshot(call.vault) == before


def test_archive_writer_reads_all_pages_of_its_redacted_preview_without_worker(library):
    call = library
    archive_only = frozenset({"archive.write"})
    payload = {
        "schema_version": 1,
        "source": {
            "url": "https://example.org/long?utm_source=private&id=7",
            "title": "Long evidence",
            "coverage": "full",
            "passages": [
                {"id": f"p{index}", "text": f"evidence-{index}:" + chr(65 + index) * 1900}
                for index in range(3)
            ],
        },
        "note": {"summary": "Conclusion from the cited evidence.", "citations": ["p0", "p1", "p2"]},
    }
    first = call(
        "preview_change",
        "long-evidence-preview",
        client_id="archive-writer",
        permissions=archive_only,
        web_note=payload,
        topic="river",
    )
    assert first["next"] == 5500
    owner = call.caller(
        "long-evidence-preview", client_id="archive-writer", permissions=archive_only
    )
    scope = owner.scope(call.lib.vault, call.lib.marker)
    task = call.engine.load(first["job"], scope)
    assert len(task["route"]) > 5500
    second = call(
        "read_preview",
        "long-evidence-page-2",
        client_id="archive-writer",
        permissions=archive_only,
        job=first["job"],
        offset=first["next"],
    )
    pages = first["markdown"] + second["markdown"]
    assert pages == task["route"]
    assert second["next"] is None
    assert "https://example.org/long" in pages
    assert "utm_source=private" not in pages and "id=7" not in pages

    with pytest.raises(Problem):
        call(
            "read_preview",
            "long-evidence-other-session",
            client_id="archive-writer",
            session="other-session",
            permissions=archive_only,
            job=first["job"],
            offset=0,
        )
    with pytest.raises(Problem):
        call(
            "read_preview",
            "long-evidence-wrong-permission",
            client_id="archive-writer",
            permissions=frozenset({"worker.execute"}),
            job=first["job"],
            offset=0,
        )
    with pytest.raises(Problem):
        call(
            "read_preview",
            "long-evidence-no-task-permission",
            client_id="archive-writer",
            permissions=frozenset({"topics.read"}),
            job=first["job"],
            offset=0,
        )


def test_ipv6_web_preview_pages_use_the_full_redacted_character_offsets(
    library, tmp_path
):
    call = library
    archive_only = frozenset({"archive.write"})
    payload = {
        "schema_version": 1,
        "source": {
            "url": "https://[::1]/item?id=private",
            "title": "IPv6 source",
            "coverage": "full",
            "passages": [{"id": "p1", "text": "Synthetic cited evidence."}],
        },
        "note": {"summary": "A validated conclusion.", "citations": ["p1"]},
    }
    prefix_steps = ["A" * 400 for _ in range(11)]
    initial_steps = [*prefix_steps, "B", "C", "D"]
    new_topic = {
        "slug": "ipv6-page-boundary",
        "title": "IPv6 Page Boundary",
        "goal": "Check the rendered preview boundary",
        "steps": initial_steps,
    }

    from hydrolitagent.archive.content import stage_web

    def staged_route(name, spec):
        staging = tmp_path / name
        staging.mkdir()
        plan = stage_web(
            call.engine.drive,
            staging,
            {"web_note": payload, "new_topic": spec},
        )
        return plan["route"]

    initial_route = staged_route("initial-stage", new_topic)
    target_url_start = 5488
    initial_url_start = initial_route.index("https://[::1]/item")
    extra = target_url_start - initial_url_start
    assert 0 <= extra <= 3 * 399
    lengths = [1, 1, 1]
    for index in range(len(lengths)):
        amount = min(extra, 399)
        lengths[index] += amount
        extra -= amount
    assert extra == 0
    new_topic = {
        **new_topic,
        "steps": [*prefix_steps, *(letter * size for letter, size in zip("BCD", lengths))],
    }
    planned_route = staged_route("boundary-stage", new_topic)
    url_start = planned_route.index("https://[::1]/item")
    assert url_start == target_url_start
    assert url_start + 8 < 5500 <= url_start + 13  # Cut before the IPv6 closing bracket.

    first = call(
        "preview_change",
        "ipv6-boundary-preview",
        client_id="archive-ipv6",
        permissions=archive_only,
        web_note=payload,
        new_topic=new_topic,
    )
    owner = call.caller(
        "ipv6-boundary-preview",
        client_id="archive-ipv6",
        permissions=archive_only,
    )
    task = call.engine.load(
        first["job"], owner.scope(call.lib.vault, call.lib.marker)
    )
    from hydrolitagent.archive.query import redact

    expected = redact(task["route"])
    assert task["route"] == planned_route
    assert first["next"] == 5500
    assert len(first["markdown"]) == 5500
    second = call(
        "read_preview",
        "ipv6-boundary-page-2",
        client_id="archive-ipv6",
        permissions=archive_only,
        job=first["job"],
        offset=first["next"],
    )
    assert second["next"] is None
    assert first["markdown"] + second["markdown"] == expected
    assert "https://[::1]/item" in expected
    assert "[链接]" not in first["markdown"] + second["markdown"]
    assert "id=private" not in first["markdown"] + second["markdown"]


def test_worker_preview_paginates_only_after_full_document_redaction(library, monkeypatch):
    from hydrolitagent.worker import client as worker_client
    from hydrolitagent.worker import contract as worker_contract

    call = library
    raw_note = (
        "A" * 5480
        + "https://user:private@example.org/item?token=SECRET"
        + "B" * 200
    )
    assert raw_note.index("https://") < 5500 < raw_note.index("token=SECRET")
    note_bytes = raw_note.encode("utf-8")
    transcript_bytes = b'{"segments":[]}'
    frame_bytes = b"synthetic-frame"

    def file_row(name, data):
        return {
            "name": name,
            "bytes": len(data),
            "sha256": worker_contract.fingerprint(data),
            "md5": hashlib.md5(data, usedforsecurity=False).hexdigest(),
        }

    job = "a" * 20
    remote_id = "youtube-X4SyCMN4P8Y"
    manifest = {
        "version": worker_contract.VERSION,
        "id": remote_id,
        "kind": "video",
        "title": "Synthetic Worker preview",
        "files": [
            file_row("note.md", note_bytes),
            file_row("transcript.json", transcript_bytes),
            file_row("f0001.jpg", frame_bytes),
        ],
        "timeline": [{"second": 1, "title": "Opening"}],
    }

    class SyntheticWorker:
        origin = "https://worker.example.org:8765"

        def call(self, action, _data=None):
            if action == "manifest":
                return manifest
            if action == "reader":
                return {"code": "reader-code", "expires_in": 1800}
            pytest.fail(f"unexpected synthetic Worker action {action}")

        def asset(self, index):
            assert index == 0
            return note_bytes

    remote = SyntheticWorker()
    monkeypatch.setattr(
        worker_client,
        "connection",
        lambda _state, _job, _task: remote,
    )
    owner = call.caller(
        "worker-preview-owner",
        client_type="gateway",
        client_id="worker-reader",
        permissions=frozenset({"worker.execute"}),
    )
    scope = owner.scope(call.lib.vault, call.lib.marker)
    archive_state = importlib.import_module("hydrolitagent.archive.state")
    archive_state.save(
        call.engine.path(job),
        {
            "scope": scope,
            "remote": {"kind": "video", "id": remote_id},
            "origin": remote.origin,
            "granted": "synthetic-consent",
            "required": ["worker.execute"],
        },
    )

    from hydrolitagent.archive.query import redact

    expected = redact(raw_note)
    first = call(
        "read_preview",
        "worker-preview-page-1",
        client_type="gateway",
        client_id="worker-reader",
        permissions=frozenset({"worker.execute"}),
        job=job,
        offset=0,
    )
    assert first["next"] == len(first["markdown"]) == 5500
    second = call(
        "read_preview",
        "worker-preview-page-2",
        client_type="gateway",
        client_id="worker-reader",
        permissions=frozenset({"worker.execute"}),
        job=job,
        offset=first["next"],
    )
    assert second["next"] is None
    pages = first["markdown"] + second["markdown"]
    assert pages == expected
    assert "https://example.org/item" in pages
    assert "user:private" not in pages and "token=SECRET" not in pages


def test_only_link_does_not_rewrite_comments_or_duplicate(library):
    call = library
    draft = call("preview_change", topic="river", link=LINK)
    assert "方向/河流/refs.toml" in draft["files"]
    call.grant(draft, "commit_change")
    call("commit_change", "save", **choice(draft))
    assert (
        (call.vault / "方向/河流/refs.toml")
        .read_text("utf8")
        .startswith("# my hand-written")
    )
    assert (
        call("preview_change", "again", topic="river", link=LINK)["status"]
        == "already_saved"
    )


def test_conflict_blocks_before_first_write_and_cancel_closes(library):
    call = library
    preview = call("preview_change", topic="river", link=LINK)
    call.grant(preview, "commit_change")
    (call.vault / "方向/河流/index.md").write_bytes(b"# user changes")
    before = snapshot(call.vault)
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        call("commit_change", "yes", **choice(preview))
    assert call("cancel_job", "no", job=preview["job"])["status"] == "cancelled"
    with pytest.raises(Problem):
        call("commit_change", "late", **choice(preview))
    assert before == snapshot(call.vault)


def test_partial_publication_is_resumable_and_locks_other_writers(library, monkeypatch):
    call = library
    preview = call("preview_change", new_topic=SPEC, link=LINK)
    call.grant(preview, "commit_change")
    drive = call.engine.drive
    original = drive.upload
    written = []

    def interrupt(path, *a):
        if written:
            raise Problem("DRIVE_UNAVAILABLE")
        written.append(path)
        original(path, *a)

    monkeypatch.setattr(drive, "upload", interrupt)
    with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
        call("commit_change", "accept", **choice(preview))
    assert call("get_job", "check", job=preview["job"])["status"] == "incomplete"
    assert call("pending_change", "pending")["job"] == preview["job"]
    for op, params in [
        ("cancel_job", {"job": preview["job"]}),
        ("preview_change", {"new_topic": SPEC}),
    ]:
        with pytest.raises(Problem, match="UNFINISHED_UPLOAD"):
            call(op, "wrong", **params)
    with pytest.raises(Problem, match="UNFINISHED_UPLOAD"):
        call(
            "preview_change",
            "other-writer",
            client_id="gw-b",
            new_topic=SPEC,
        )
    monkeypatch.setattr(drive, "upload", original)
    assert call("commit_change", "continue", **choice(preview))["status"] == "saved"


def test_local_approval_and_message_cannot_double_grant(library):
    call = library
    draft = call("preview_change", client_type="local", new_topic=SPEC)
    with pytest.raises(Problem, match="APPROVAL_REQUIRED"):
        call("commit_change", "yes", client_type="local", **choice(draft))
    call.engine.approve(draft["job"], draft["confirmation"])
    assert (
        call("commit_change", "yes", client_type="local", **choice(draft))["status"]
        == "saved"
    )
    approval_message = "shared-approval"
    a = call("preview_change", "first", topic="river", link=LINK)
    call.grant(a, "commit_change", message=approval_message)
    assert call("commit_change", "shared", **choice(a))["status"] == "saved"
    b = call("preview_change", "second", topic="rain", link=LINK)
    with pytest.raises(Problem, match="CONFIRMATION_REQUIRED"):
        call("commit_change", "shared", **choice(b))
    with pytest.raises(Problem):
        call.grant(b, "commit_change", message=approval_message)
    call.grant(b, "commit_change")
    assert call("commit_change", "shared", **choice(b))["status"] == "saved"


def test_ordinary_upload_hash_no_paths_and_attachment_in_custom_topic(library):
    call = library
    raw = b"paper body"
    payload = {
        "filename": "资料.pdf",
        "sha256": fingerprint(raw),
        "size": len(raw),
    }
    original = snapshot(call.vault)
    with pytest.raises(Problem):
        call(
            "upload_file",
            stream=io.BytesIO(raw),
            **dict(payload, filename="../secrets.pdf"),
        )
    with pytest.raises(Problem):
        call(
            "upload_file",
            stream=io.BytesIO(raw + b"."),
            **dict(payload, sha256="0" * 64),
        )
    file = call("upload_file", "file", stream=io.BytesIO(raw), **payload)
    with pytest.raises(Problem):
        call("preview_change", session="another", topic="river", attachment=file["job"])
    preview = call("preview_change", topic="river", attachment=file["job"])
    assert snapshot(call.vault) == original
    call.grant(preview, "commit_change")
    receipt = call("commit_change", "ok", **choice(preview))
    assert (call.vault / receipt["material"]).read_bytes() == raw
    assert "资料.pdf" in (call.vault / receipt["index"]).read_text("utf8")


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
    call = library
    before = snapshot(call.vault)
    with pytest.raises(Problem):
        call("preview_change", **payload)
    assert snapshot(call.vault) == before


def test_expired_or_mutated_proposal_is_never_published(library, monkeypatch):
    call = library
    state = v2("hydrolitagent.archive.state", "load", "save")
    preview = call("preview_change", new_topic=SPEC)
    path = call.state / (preview["job"] + ".json")
    call.grant(preview, "commit_change")
    real_time = time.time
    with monkeypatch.context() as mp:
        mp.setattr(time, "time", lambda: real_time() + 3700)
        with pytest.raises(Problem):
            call("commit_change", "expired", **choice(preview))
    data = state.load(path)
    data["choices"][0]["goal"] = "not approved"
    state.save(path, data)
    with pytest.raises(Problem):
        call("commit_change", "tampered", **choice(preview))


@pytest.fixture
def worker(library, monkeypatch, tmp_path):
    client = v2("hydrolitagent.worker.client", "Client", "MINI_ORIGIN", "existing")
    node = v2("hydrolitagent.worker.node", "Service")
    service = node.Service(tmp_path.resolve() / "node", "X" * 64)

    class LocalClient:
        origin = client.MINI_ORIGIN

        def __init__(self, state, job, scope):
            self.key = job
            self.scope = scope

        def call(self, op, data=None):
            return service.call(self.key, self.scope, op, data)

        def asset(self, i):
            return service.asset(self.key, self.scope, i)

        def upload(self, stream, size):
            return service.upload(self.key, self.scope, stream, size)

    monkeypatch.setattr(client, "Client", LocalClient)
    try:
        media = importlib.import_module("hydrolitagent.worker.media")
    except ModuleNotFoundError:
        pass
    else:
        if hasattr(media, "collect"):
            monkeypatch.setattr(
                media, "collect", lambda *a, **kw: pytest.fail("local media forbidden")
            )
    monkeypatch.setenv("MYLIBRARY_VIDEO_ROOT", str(library.state))
    return service


def finish_video(worker, library=None):
    pytest.importorskip("numpy")
    from test_worker_node import make_work

    pipeline = v2("hydrolitagent.worker.pipeline", "import_video")

    key, spec = worker.claim()
    make_work(worker.root / key)
    pipeline.import_video(worker.root / key, spec)
    worker.finish(key, "ready")
    return key


def test_select_one_video_mode_for_worker_archive(worker, library):
    pytest.importorskip("numpy")
    from test_video_modes_worker import URL as clip_url, make_work
    from hydrolitagent.worker import pipeline

    before = snapshot(library.vault)
    proposal = library("submit_job", url=clip_url, modes=["brief", "podcast"])
    assert proposal["modes"] == ["podcast", "brief"]
    assert worker.claim() is None
    library.grant(proposal, "authorize_job")
    library("authorize_job", "charge", **choice(proposal))
    key, spec = worker.claim()
    assert spec["modes"] == proposal["modes"]
    for mode in spec["modes"]:
        make_work(worker.root / key / "work", mode)
    pipeline.import_video(worker.root / key, spec)
    worker.finish(key, "ready")
    hashes = set()
    for mode in spec["modes"]:
        result = library("read_preview", "read-" + mode, job=key, mode=mode)
        assert f"note_mode: {mode}" in result["markdown"]
        image = library("read_image", "img-" + mode, job=key, image=1, mode=mode)
        hashes.add(image["sha256"])
    assert len(hashes) == 2
    with pytest.raises(Problem, match="MODE_REQUIRED"):
        library("preview_change", "missing", job=key, new_topic=SPEC, note=NOTE)
    preview = library("preview_change", "select", job=key, mode="brief", new_topic=SPEC, note=NOTE)
    assert snapshot(library.vault) == before
    library.grant(preview, "commit_change")
    receipt = library("commit_change", "accept", **choice(preview))
    assert receipt["images"] == 1
    source = (library.vault / receipt["source"]).read_text("utf8")
    assert "## 精听片段" in source and "## 全文整理" not in source
    assert (library.vault / receipt["transcript"]).is_file()


def test_youtube_to_topic_with_real_pc_import_and_second_topic(worker, library):
    before = snapshot(library.vault)
    proposal = library("submit_job", url=URL)
    assert proposal["status"] == "needs_consent" and worker.claim() is None
    assert library("submit_job", url=URL) == proposal
    job = proposal["job"]
    with pytest.raises(Problem):
        library("authorize_job", **choice(proposal))
    library.grant(proposal, "authorize_job")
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
    library.grant(preview, "commit_change")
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
    delivery = v2("hydrolitagent.worker.delivery", "prepare_video")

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
    library.grant(attached, "commit_change")
    saved = library("commit_change", "also", **choice(attached))
    assert saved["source"] == receipt["source"] and worker.claim() is None
    assert saved["interpretation"].startswith("方向/河流/")
    assert len(list(library.vault.glob("sources/videos/*.md"))) == 1


def test_pc_brief_preview_and_commit(library, worker, tmp_path):
    from test_brief_cards import KEY, VALID_BODY, _paper_input

    pipeline = v2("hydrolitagent.worker.pipeline", "brief")

    before = snapshot(library.vault)
    proposal = library(
        "submit_job",
        brief={
            "paper": json.loads(_paper_input(tmp_path).read_bytes()),
            "body": VALID_BODY,
        },
    )
    library.grant(proposal, "authorize_job")
    library("authorize_job", "start", **choice(proposal))
    key, spec = worker.claim()
    assert "secret.pdf" not in str(spec)
    pipeline.brief(worker.root / key, spec)
    worker.finish(key, "ready")
    preview = library("preview_change", "read", job=key)
    assert (
        snapshot(library.vault) == before and VALID_BODY.strip() in preview["markdown"]
    )
    library.grant(preview, "commit_change")
    result = library("commit_change", "yes", **choice(preview))
    assert result["source"] == f"cards/{KEY}/card_brief.md"
    assert (library.vault / result["record"]).read_bytes() == (
        worker.root / key / "out/brief.json"
    ).read_bytes()


def test_worker_failure_stops_until_new_consent(worker, library):
    request = library("submit_job", url=URL)
    library.grant(request, "authorize_job")
    with pytest.raises(Problem):
        library(
            "authorize_job",
            "revoked",
            permissions=frozenset({"topics.read", "notes.read"}),
            **choice(request),
        )
    assert worker.claim() is None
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
    library.grant(status, "authorize_job")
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
        sha256=fingerprint(clip),
        size=len(clip),
        stream=io.BytesIO(clip),
    )
    assert result["status"] == "needs_backup_consent"
    with pytest.raises(Problem):
        library("submit_job", "early", preserved=result["job"])
    with pytest.raises(Problem):
        library("preserve_file", **choice(result))
    library.grant(result, "preserve_file")
    saved = library("preserve_file", "protect", **choice(result))
    assert (library.vault / saved["original"]).read_bytes() == clip
    proposal = library("submit_job", "submit", preserved=result["job"])
    assert worker.claim() is None
    library.grant(proposal, "authorize_job")
    assert library("authorize_job", "compute", **choice(proposal))["status"] == "queued"
    key, spec = worker.claim()
    assert spec["kind"] == "file" and spec["sha256"] == fingerprint(clip)
    assert (library.vault / saved["original"]).read_bytes() == clip
    pipeline = v2("hydrolitagent.worker.pipeline", "read", "dump", "import_video")
    pytest.importorskip("numpy")
    from test_worker_node import make_work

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
    library.grant(preview, "commit_change")
    receipt = library("commit_change", "archive", **choice(preview))
    assert (library.vault / receipt["original"]).read_bytes() == clip
    assert receipt["original"] in (library.vault / receipt["source"]).read_text("utf8")
    assert not list(library.state.rglob("*.mp4"))


def test_old_request_never_grants_a_different_change(library):
    first = library("preview_change", "first", topic="rain", link=LINK)
    draft = library("preview_change", "second", topic="river", link=LINK)
    library.grant(first, "commit_change")
    with pytest.raises(Problem):
        library("commit_change", "first", **choice(draft))
    library.grant(draft, "commit_change")
    receipt = library("commit_change", "new", **choice(draft))
    assert library("preview_change", "second", topic="river", link=LINK) == receipt


def test_invalidated_attachment_or_directory_cannot_commit(library):
    raw = b"paper"
    params = {
        "filename": "abc.pdf",
        "sha256": fingerprint(raw),
        "size": len(raw),
    }
    upload = library("upload_file", "file", stream=io.BytesIO(raw), **params)
    draft = library("preview_change", "plan", topic="river", attachment=upload["job"])
    with pytest.raises(Problem):
        library("commit_change", "file", **choice(draft))
    library.grant(draft, "commit_change")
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
    call = library
    draft = call("preview_change", topic="rain", link=LINK)
    call.grant(draft, "commit_change")
    publication = v2("hydrolitagent.archive.publication", "publish")
    original = publication.publish

    def hand_edit(*args):
        (call.vault / "topics/rain/index.md").write_text("Manual edit")
        return original(*args)

    monkeypatch.setattr(publication, "publish", hand_edit)
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        call("commit_change", "yes", **choice(draft))
    assert call("cancel_job", "stop", job=draft["job"])["status"] == "cancelled"
    assert (
        call("preview_change", "again", topic="river", link=LINK)["status"]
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
    call = library
    raw = b"file"
    attachments = v2("hydrolitagent.archive.attachments", "STAGING_LIMIT")
    state = v2("hydrolitagent.archive.state", "save")

    monkeypatch.setattr(attachments, "STAGING_LIMIT", len(raw) + 1)
    data = {
        "filename": "doc.pdf",
        "sha256": fingerprint(raw),
        "size": len(raw),
    }
    with pytest.raises(Problem):
        call(
            "upload_file",
            "wrong-digest",
            stream=io.BytesIO(raw),
            **{**data, "sha256": fingerprint(b"evil")},
        )
    with monkeypatch.context() as mp:
        original = state.save

        def fail_job(path, record):
            if path.suffix == ".json":
                raise OSError
            return original(path, record)

        mp.setattr(state, "save", fail_job)
        with pytest.raises(OSError):
            call("upload_file", "transfer", stream=io.BytesIO(raw), **data)
    assert (
        call("upload_file", "transfer", stream=io.BytesIO(raw), **data)["status"]
        == "uploaded"
    )


def test_link_preview_and_placeholder_promotion(library):
    call = library
    draft = call(
        "preview_change",
        topic="river",
        link={"url": "https://www.youtube.com/watch?v=X4SyCMN4P8Y"},
    )
    assert draft["link"]["parameters"] and "?" not in draft["link"]["url"]
    call.grant(draft, "commit_change")
    call("commit_change", "save", **choice(draft))
    folder = call.vault / "sources/videos"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "example.md").write_text(
        "---\nsource_id: video:youtube-X4SyCMN4P8Y\nplatform: youtube\n---\n"
    )
    assert cli.build(call.vault)["ok"]
    update = call("preview_change", "promote", topic="river", link={"url": URL})
    call.grant(update, "commit_change")
    call("commit_change", "apply", **choice(update))
    assert "my hand-written comment" in (
        call.vault / "方向/河流/refs.toml"
    ).read_text("utf8")


def test_retry_authorization_before_first_worker_request(worker, library, monkeypatch):
    client = v2("hydrolitagent.worker.client", "existing")
    request = library("submit_job", url=URL)
    library.grant(request, "authorize_job")

    def unavailable(*args):
        raise Problem("DRIVE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(client, "existing", unavailable)
        with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
            library("authorize_job", "start", **choice(request))
    assert library("authorize_job", "start", **choice(request))["status"] == "queued"


def test_untouched_video_commit_can_be_cancelled(worker, library, monkeypatch):
    call = library
    request = call("submit_job", url=URL)
    call.grant(request, "authorize_job")
    call("authorize_job", "charge", **choice(request))
    key = finish_video(worker)
    draft = call("preview_change", "plan", job=key, topic="river", note=NOTE)
    call.grant(draft, "commit_change")
    publication = v2("hydrolitagent.archive.publication", "publish")
    original = publication.publish

    def change(*args):
        (call.vault / "topics/rain/index.md").write_text("Manual change")
        return original(*args)

    monkeypatch.setattr(publication, "publish", change)
    with pytest.raises(Problem, match="REMOTE_CHANGED"):
        call("commit_change", "accept", **choice(draft))
    assert call("cancel_job", "stop", job=key)["status"] == "cancelled"
    assert call("pending_change", "check")["status"] == "clear"


def test_bad_media_does_not_consume_disk(library, worker):
    data = b"_" * 1200
    with pytest.raises(Problem, match="INVALID_LOCAL_VIDEO"):
        library(
            "upload_file",
            filename="bad.mp4",
            stream=io.BytesIO(data),
            size=len(data),
            sha256=fingerprint(data),
        )
    assert not list(library.state.rglob("*.mp4"))


def test_cancel_in_flight_worker_waits_for_worker(library, worker):
    draft = library("submit_job", url=URL)
    library.grant(draft, "authorize_job")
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
    library.grant(draft, "authorize_job")
    library("authorize_job", "run", **choice(draft))
    key = finish_video(worker)
    state = v2("hydrolitagent.archive.state", "save")
    save = state.save

    def interrupt(path, value):
        if isinstance(value, dict) and "route" in value:
            raise OSError("failed save")
        return save(path, value)

    with monkeypatch.context() as m:
        m.setattr(state, "save", interrupt)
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
    client = v2("hydrolitagent.worker.client", "existing")
    request = library("submit_job", url=URL)
    library.grant(request, "authorize_job")
    library("authorize_job", "first", **choice(request))
    key, _ = worker.claim()
    worker.finish(key, "failed", "NO_TRANSCRIPT")
    retry = library("get_job", "check", job=key)

    def unavailable(*args):
        raise Problem("DRIVE_UNAVAILABLE")

    library.grant(retry, "authorize_job")
    with monkeypatch.context() as m:
        m.setattr(client, "existing", unavailable)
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
    call = library
    attachments = v2("hydrolitagent.archive.attachments", "STAGING_LIMIT")
    clip = b"123"
    data = {
        "size": len(clip),
        "filename": "input.txt",
        "sha256": fingerprint(clip),
    }
    monkeypatch.setattr(attachments, "STAGING_LIMIT", 5)
    uploaded = call("upload_file", "one", stream=io.BytesIO(clip), **data)
    with pytest.raises(Problem, match="STAGING_FULL"):
        call("upload_file", "two", stream=io.BytesIO(clip), **data)

    def down():
        raise Problem("DRIVE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(call.engine.drive, "marker", down)
        assert call("check_worker", "health")["status"] == "offline"
        assert (
            call("cancel_job", "cancel", job=uploaded["job"])["status"] == "cancelled"
        )
    assert (
        call("upload_file", "two", stream=io.BytesIO(clip), **data)["status"]
        == "uploaded"
    )


def test_get_image_verifies_pc_bytes_and_scope(worker, library):
    import base64

    draft = library("submit_job", url=URL)
    assert draft["may_incur_cost"] and draft["usage"]["max_seconds"] > 0
    library.grant(draft, "authorize_job")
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
    with pytest.raises(Problem):
        library("authorize_job", "check", **choice(proposal))
    assert worker.claim() is None


def test_same_message_is_isolated_by_client_subject_and_session(library):
    call = library
    first = call(
        "preview_change",
        "same",
        client_id="gw-a",
        subject=SUBJECT,
        session=SESSION,
        topic="river",
        link=LINK,
    )
    call.grant(
        first,
        "commit_change",
        client_id="gw-a",
        subject=SUBJECT,
        session=SESSION,
    )
    contexts = [
        {"client_id": "gw-b", "subject": SUBJECT, "session": SESSION},
        {"client_id": "gw-a", "subject": OTHER_SUBJECT, "session": SESSION},
        {"client_id": "gw-a", "subject": SUBJECT, "session": OTHER_SESSION},
    ]
    for context in contexts:
        with pytest.raises(Problem):
            call("get_job", "same", job=first["job"], **context)
        with pytest.raises(Problem):
            call("commit_change", "same", **context, **choice(first))
        with pytest.raises(Problem):
            call("cancel_job", "same", job=first["job"], **context)
        separate = call(
            "preview_change",
            "same",
            topic="river",
            link=LINK,
            **context,
        )
        assert separate["job"] != first["job"]
        assert (
            call("preview_change", "same", topic="river", link=LINK, **context)
            == separate
        )
    receipt = call(
        "commit_change",
        "commit-first",
        client_id="gw-a",
        subject=SUBJECT,
        session=SESSION,
        **choice(first),
    )
    assert receipt["status"] == "saved"
    for context in contexts:
        with pytest.raises(Problem):
            call("get_receipt", "same", job=first["job"], **context)


def test_gateway_approval_is_bound_to_action_job_context_and_message(library):
    call = library
    draft = call(
        "preview_change",
        "preview-one",
        client_id="gw-a",
        topic="river",
        link=LINK,
    )
    context = {"client_id": "gw-a", "subject": SUBJECT, "session": SESSION}
    with pytest.raises(Problem):
        call(
            "record_approval",
            "local-approval",
            client_type="local",
            client_id="pc",
            job=draft["job"],
            action="commit_change",
            confirmation=draft["confirmation"],
        )
    with pytest.raises(Problem):
        call.grant(draft, "commit_change", message="preview-one", **context)
    with pytest.raises(Problem):
        call.grant(
            draft,
            "commit_change",
            permissions=frozenset({"topics.read", "notes.read"}),
            **context,
        )
    for wrong in (
        {"client_id": "gw-b"},
        {"subject": OTHER_SUBJECT},
        {"session": OTHER_SESSION},
    ):
        with pytest.raises(Problem):
            call.grant(draft, "commit_change", **{**context, **wrong})
    with pytest.raises(Problem):
        call.grant(draft, "preserve_file", message="wrong-action", **context)
    with pytest.raises(Problem):
        call("commit_change", "after-wrong", **context, **choice(draft))
    with pytest.raises(Problem):
        call("commit_change", "commit-one", **context, **choice(draft))
    call.grant(draft, "commit_change", message="approve-one", **context)
    with pytest.raises(Problem):
        call(
            "commit_change",
            "commit-one",
            permissions=frozenset({"topics.read", "notes.read"}),
            **context,
            **choice(draft),
        )
    with pytest.raises(Problem):
        call("commit_change", "commit-one", client_id="gw-b", **choice(draft))
    receipt = call("commit_change", "commit-one", **context, **choice(draft))
    assert receipt["status"] == "saved"
    assert call("commit_change", "commit-one", **context, **choice(draft)) == receipt


def test_status_message_cannot_be_reused_as_approval_message(library):
    call = library
    draft = call("preview_change", "preview-status", topic="river", link=LINK)
    call("get_job", "status-shared", job=draft["job"])
    with pytest.raises(Problem):
        call.grant(draft, "commit_change", message="status-shared")


def test_local_approval_expires_before_approval(library, monkeypatch):
    call = library
    actions = v2("hydrolitagent.library_service.actions", "Actions")
    clock = [1000.0]
    monkeypatch.setattr(actions.time, "time", lambda: clock[0])
    draft = call("preview_change", "local-expiry", client_type="local", topic="river", link=LINK)
    clock[0] += 3700
    with pytest.raises(Problem):
        call.engine.approve(draft["job"], draft["confirmation"])


def test_local_approval_expires_before_first_commit_without_writes(library, monkeypatch):
    call = library
    actions = v2("hydrolitagent.library_service.actions", "Actions")
    clock = [2000.0]
    monkeypatch.setattr(actions.time, "time", lambda: clock[0])
    before = snapshot(call.vault)
    draft = call("preview_change", "local-commit-expiry", client_type="local", topic="river", link=LINK)
    call.engine.approve(draft["job"], draft["confirmation"])
    clock[0] += 3700
    with pytest.raises(Problem):
        call("commit_change", "local-commit-expiry-run", client_type="local", **choice(draft))
    assert snapshot(call.vault) == before


def test_web_note_previews_approves_publishes_and_reads_back(library):
    call = library
    before = snapshot(call.vault)
    draft = call("preview_change", "web-preview", web_note=WEB_PAYLOAD, topic="river")
    assert draft["status"] == "needs_confirmation"
    assert "网页结论" in draft["markdown"] and "河道水位证据" in draft["markdown"]
    assert snapshot(call.vault) == before
    with pytest.raises(Problem):
        call("commit_change", "web-commit", **choice(draft))
    call.grant(draft, "commit_change")
    receipt = call("commit_change", "web-commit", **choice(draft))
    assert receipt["status"] == "saved"
    notes = list((call.vault / "sources/web").glob("*.md"))
    assert len(notes) == 1
    assert "网页结论" in notes[0].read_text("utf8")
    assert notes[0].read_text("utf8").count("河道水位证据") == 1
    page = call.lib.read("sample", "read_web_note", {"url": WEB_URL})
    assert page["source"] == notes[0].relative_to(call.vault).as_posix()
    assert page["topics"] == ["river"] and page["next"] is None
    assert "网页结论" in page["markdown"] and "河道水位证据" in page["markdown"]
    reuse = call("preview_change", "web-reuse", web_note=WEB_PAYLOAD, topic="rain")
    call.grant(reuse, "commit_change")
    call("commit_change", "web-reuse-commit", **choice(reuse))
    assert len(list((call.vault / "sources/web").glob("*.md"))) == 1
    page = call.lib.read("sample", "read_web_note", {"url": WEB_URL})
    assert sorted(page["topics"]) == ["rain", "river"]
    changed = {
        **WEB_PAYLOAD,
        "note": {"summary": "另一份结论", "citations": ["p1"]},
    }
    with pytest.raises(Problem):
        call("preview_change", "web-changed", web_note=changed, topic="river")


def test_web_note_is_exclusive_and_commit_replays_idempotently(library):
    call = library
    raw = b"x"
    upload = call(
        "upload_file",
        "attachment",
        filename="doc.txt",
        sha256=fingerprint(raw),
        size=len(raw),
        stream=io.BytesIO(raw),
    )
    title_only = {
        "schema_version": 1,
        "source": {
            "url": "https://example.org/only",
            "title": "只有标题",
            "coverage": "title",
        },
    }
    for bad in (
        {"web_note": WEB_PAYLOAD, "topic": "river", "link": LINK},
        {"web_note": WEB_PAYLOAD, "topic": "river", "attachment": upload["job"]},
        {"web_note": title_only, "topic": "river"},
    ):
        with pytest.raises(Problem):
            call("preview_change", "invalid-web", **bad)
    draft = call("preview_change", "web-valid", web_note=WEB_PAYLOAD, topic="river")
    before = snapshot(call.vault)
    call.grant(draft, "commit_change")
    revoked = frozenset({"topics.read", "notes.read", "worker.execute"})
    with pytest.raises(Problem):
        call(
            "commit_change",
            "no-write",
            permissions=revoked,
            **choice(draft),
        )
    assert snapshot(call.vault) == before
    receipt = call("commit_change", "write", **choice(draft))
    assert receipt["status"] == "saved"
    assert call("commit_change", "write", **choice(draft)) == receipt


def prepare_real_video(worker, library):
    pytest.importorskip("numpy")

    for slug, folder, title in (
        ("rain", library.vault / "topics/rain", "雷达降雨资料"),
        ("river", library.vault / "方向/河流", "河流洪水资料"),
    ):
        folder.mkdir(parents=True, exist_ok=True)
        refs = folder / "refs.toml"
        refs.write_text(
            "# 保留的自定义链接标题\n"
            "[[ref]]\n"
            'kind = "link"\n'
            'value = "https://youtu.be/X4SyCMN4P8Y"\n'
            'title = "' + title + '"\n',
            encoding="utf8",
        )

    if cli.main(["new", "unselected", "--title", "未选择主题",
                 "--vault", str(library.vault), "--no-build", "--json"]) != 0:
        pytest.fail("failed to create disposable unselected topic")
    unselected_refs = library.vault / "topics/unselected/refs.toml"
    unselected_refs.write_text(
        "# 未选择主题保持原链接\n"
        "[[ref]]\n"
        'kind = "link"\n'
        'value = "https://youtu.be/X4SyCMN4P8Y"\n'
        'title = "未选择主题资料"\n',
        encoding="utf8",
    )

    assert cli.build(library.vault)["ok"]
    proposal = library("submit_job", "video-source", url=URL)
    assert proposal["status"] == "needs_consent"
    library.grant(proposal, "authorize_job")
    assert library("authorize_job", "video-authorize",
                   **choice(proposal))["status"] == "queued"
    job = finish_video(worker)
    assert library("get_job", "video-ready", job=job)["status"] == "ready"
    assert job == proposal["job"]
    source_name = "AI 产业（youtube-X4SyCMN4P8Y）.md"
    return job, source_name


def test_discovery_preview_matches_topics_without_write_or_consumption(worker, library):
    call = library
    job, _source = prepare_real_video(worker, library)
    before = snapshot(call.vault)
    preview = call("preview_change", "discover-video",
                   job=job, match_topics=True)
    assert preview["status"] == "discovery"
    assert preview["matched_topics"] == ["rain", "river", "unselected"]
    assert snapshot(call.vault) == before
    assert "confirmation" not in preview
    discovery_caller = call.caller("discover-video")
    discovery_scope = discovery_caller.scope("sample", "sample-id")
    assert call.engine._ledger_get(
        discovery_scope,
        discovery_caller.message_id,
    ) == {"kind": "request", "tool": "preview_change"}
    normal = call("preview_change", "normal-video-preview",
                  job=job, topic="river", note=NOTE)
    assert normal["status"] == "needs_confirmation"


def test_exact_multi_topic_selection_commit_is_bounded(worker, library):
    call = library
    job, source_name = prepare_real_video(worker, library)
    before = snapshot(call.vault)
    unselected_before = (call.vault / "topics/unselected/refs.toml").read_bytes()
    unselected_page_before = (
        call.vault / "topics/_generated/unselected.md"
    ).read_bytes()
    preview = call("preview_change", "multi-video-preview",
                   job=job, topic="river",
                   additional_topics=["rain"], note=NOTE)
    assert preview["status"] == "needs_confirmation"
    assert preview["selected_topics"] == ["rain", "river"]
    assert snapshot(call.vault) == before

    with pytest.raises(Problem):
        call("commit_change", "multi-before-grant", **choice(preview))
    assert snapshot(call.vault) == before

    call.grant(preview, "commit_change")
    receipt = call("commit_change", "multi-video-commit", **choice(preview))
    assert receipt["topic"] == "river"
    assert receipt["selected_topics"] == ["rain", "river"]
    assert receipt["interpretation"].startswith("方向/河流/")
    source_name = Path(receipt["source"]).name
    after = snapshot(call.vault)
    delta = {
        Path(path).as_posix()
        for path in after if after[path] != before.get(path)
    }
    preview_files = set(preview["files"])
    assert len(preview_files) == len(preview["files"])
    assert {
        "topics/rain/refs.toml",
        "topics/_generated/rain.md",
        "topics/_generated/river.md",
        "方向/河流/refs.toml",
        "topics/_generated/.topics-layer.json",
    }.issubset(preview_files)
    assert receipt["source"] in delta
    assert receipt["interpretation"] in delta
    assert any(path.endswith("/transcript.json") for path in delta)
    assert any(path.endswith("/f0004.jpg") for path in delta)
    assert preview_files == delta
    assert call("commit_change", "multi-video-commit",
                **choice(preview)) == receipt

    assert len(list(call.vault.glob("sources/videos/*.md"))) == 1
    assert (call.vault / "sources/videos" / source_name).is_file()
    for slug in ("rain", "river"):
        page = call.vault / "topics/_generated" / (slug + ".md")
        text = page.read_text("utf8")
        video_lines = text.split("## 链接（", 1)[0].split("## 视频（", 1)[1]
        matching = [
            line for line in video_lines.splitlines()
            if "https://youtu.be/X4SyCMN4P8Y" in line
            and "sources/videos/" + source_name in line
        ]
        assert len(matching) == 1
        assert text.count("https://youtu.be/X4SyCMN4P8Y") == 1
        assert text.count("sources/videos/" + source_name) == 1
        custom_title = "雷达降雨资料" if slug == "rain" else "河流洪水资料"
        assert custom_title in matching[0]
        refs_text = (
            call.vault / "topics/rain/refs.toml"
            if slug == "rain"
            else call.vault / "方向/河流/refs.toml"
        ).read_text("utf8")
        assert custom_title in refs_text
        assert refs_text.count('kind = "video"') == 1
    assert "雷达降雨资料" in (
        call.vault / "topics/rain/refs.toml"
    ).read_text("utf8")
    assert "河流洪水资料" in (
        call.vault / "方向/河流/refs.toml"
    ).read_text("utf8")
    assert (
        call.vault / "topics/unselected/refs.toml"
    ).read_bytes() == unselected_before
    assert (
        call.vault / "topics/_generated/unselected.md"
    ).read_bytes() == unselected_page_before

    with pytest.raises(Problem):
        call("commit_change", "extra-topic-injection",
             additional_topics=["unselected"], **choice(preview))


def test_as_link_forces_raw_link_and_does_not_archive_video(library):
    call = library
    videos = call.vault / "sources/videos"
    videos.mkdir(parents=True, exist_ok=True)
    source_name = "AI 产业（youtube-X4SyCMN4P8Y）.md"
    (videos / source_name).write_text(
        "---\n"
        "source_id: video:youtube-X4SyCMN4P8Y\n"
        "title: AI 产业\n"
        "platform: youtube\n"
        "---\n"
        "[观看原视频](https://youtu.be/X4SyCMN4P8Y)\n",
        encoding="utf8",
    )
    rain_mapping = call.vault / "topics/rain/mapping.toml"
    rain_mapping.write_text(
        'topic = "rain"\ntitle = "雷达降雨"\n'
        'videos = ["youtube-X4SyCMN4P8Y"]\n',
        encoding="utf8",
    )
    assert cli.build(call.vault)["ok"]
    before = snapshot(call.vault)
    draft = call("preview_change", "raw-video-preview",
                 topic="river",
                 link={
                     "url": "https://youtu.be/X4SyCMN4P8Y",
                     "title": "资料",
                     "as_link": True,
                 })
    assert draft["status"] == "needs_confirmation"
    assert snapshot(call.vault) == before
    refs_before = (call.vault / "方向/河流/refs.toml").read_text("utf8")
    video_count = len(list(call.vault.glob("sources/videos/*.md")))
    call.grant(draft, "commit_change")
    receipt = call("commit_change", "raw-video-commit", **choice(draft))
    assert receipt["link"] == "https://youtu.be/X4SyCMN4P8Y"
    refs_after = (call.vault / "方向/河流/refs.toml").read_text("utf8")
    assert "资料" in refs_after
    assert refs_before.count('kind = "video"') == refs_after.count('kind = "video"')
    assert len(list(call.vault.glob("sources/videos/*.md"))) == video_count
    assert (call.vault / "sources/videos" / source_name).is_file()


def test_identical_frame_is_preview_unchanged_and_deleted_frame_blocks_commit(
    worker, library
):
    call = library
    job, _source = prepare_real_video(worker, library)
    frame = (
        call.vault
        / "media/videos/AI 产业（youtube-X4SyCMN4P8Y）/f0004.jpg"
    )
    frame.parent.mkdir(parents=True, exist_ok=True)
    frame.write_bytes((worker.root / job / "out/f0004.jpg").read_bytes())

    preview = call(
        "preview_change",
        "identical-frame-preview",
        job=job,
        topic="river",
        additional_topics=["rain"],
        note=NOTE,
    )
    assert preview["status"] == "needs_confirmation"
    frame_rel = frame.relative_to(call.vault).as_posix()
    assert frame_rel not in preview["files"]

    call.grant(preview, "commit_change")
    frame.unlink()
    before_commit = snapshot(call.vault)
    with pytest.raises(Problem, match="MEDIA_CONFLICT|REMOTE_CHANGED"):
        call("commit_change", "deleted-frame-commit", **choice(preview))
    assert snapshot(call.vault) == before_commit
    assert not frame.exists()


def test_selected_generated_pages_include_one_grouped_video_row(worker, library):
    call = library
    job, source_name = prepare_real_video(worker, library)
    draft = call("preview_change", "grouped-video-preview",
                 job=job, topic="river",
                 additional_topics=["rain"], note=NOTE)
    assert draft["status"] == "needs_confirmation"
    assert "topics/_generated/river.md" in draft["files"]
    assert "topics/_generated/rain.md" in draft["files"]
    call.grant(draft, "commit_change")
    receipt = call("commit_change", "grouped-video-commit", **choice(draft))
    source_name = Path(receipt["source"]).name
    for slug in ("rain", "river"):
        text = (call.vault / "topics/_generated" / (slug + ".md")).read_text("utf8")
        video_block = text.split("## 链接（", 1)[0].split("## 视频（", 1)[1]
        matching = [
            line for line in video_block.splitlines()
            if "https://youtu.be/X4SyCMN4P8Y" in line
            and "sources/videos/" + source_name in line
        ]
        assert len(matching) == 1
        assert text.count("https://youtu.be/X4SyCMN4P8Y") == 1


def test_invalid_additional_topics_fail_before_changes(worker, library):
    call = library
    job, _source = prepare_real_video(worker, library)
    before = snapshot(call.vault)
    for index, bad in enumerate((["missing"], ["river", "river"], [True])):
        with pytest.raises(Problem):
            call("preview_change", "invalid-extra-" + str(index),
                 job=job, topic="river",
                 additional_topics=bad, note=NOTE)
    assert snapshot(call.vault) == before


def test_selection_tampering_and_no_preapproval_never_write(worker, library):
    call = library
    job, _source = prepare_real_video(worker, library)
    before = snapshot(call.vault)
    draft = call("preview_change", "selected-video-preview",
                 job=job, topic="river",
                 additional_topics=["rain"], note=NOTE)
    tampered = choice(draft) | {"additional_topics": ["unselected"]}
    with pytest.raises(Problem):
        call("commit_change", "selected-before-grant", **choice(draft))
    assert snapshot(call.vault) == before
    call.grant(draft, "commit_change")
    with pytest.raises(Problem):
        call("commit_change", "selected-tampered", **tampered)
    assert snapshot(call.vault) == before


def test_cli_show_topic_video_parity_stable_unique_union(library):
    call = library
    folder = call.vault / "方向/河流"
    (call.vault / "sources/videos").mkdir(parents=True, exist_ok=True)
    bv_note = call.vault / "sources/videos/统一视频（BV1REx46NEc4）.md"
    bv_note.write_text(
        "---\nsource_id: video:BV1REx46NEc4\ntitle: 统一视频\n---\n正文\n",
        encoding="utf8",
    )
    refs = folder / "refs.toml"
    refs.write_text(
        refs.read_text("utf8")
        + '\n[[ref]]\nkind = "video"\nvalue = "BV1REx46NEc4"\n'
        'title = "统一视频"\n',
        encoding="utf8",
    )
    mapping = folder / "mapping.toml"
    mapping.write_text(
        'topic = "river"\ntitle = "河流洪水"\n'
        'videos = ["youtube-X4SyCMN4P8Y"]\n'
        '[subtopics.upper]\ntitle = "上游"\n'
        'videos = ["youtube-X4SyCMN4P8Y"]\n',
        encoding="utf8",
    )
    assert cli.build(call.vault)["ok"]
    cli_detail = cli.show_topic(call.vault, "river")
    mcp_detail = call.lib.read("sample", "show", {"slug": "river"})
    assert cli_detail["videos"] == mcp_detail["videos"]
    assert cli_detail["videos"] == [
        "youtube-X4SyCMN4P8Y",
        "BV1REx46NEc4",
    ]


def test_partial_local_checkout_cannot_preview_over_rich_rain_index(
    worker, library, monkeypatch
):
    call = library
    job, _source = prepare_real_video(worker, library)
    material = call.vault / "topics/rain/materials/important.md"
    material.parent.mkdir(parents=True, exist_ok=True)
    material.write_text("# 重要资料\n保留的本地索引条目。\n", encoding="utf8")
    assert cli.build(call.vault)["ok"]
    before = snapshot(call.vault)

    original_checkout = call.engine.drive.checkout

    def checkout_without_rich_material_stub(root):
        checked, rows = original_checkout(root)
        stub = root / "topics/rain/materials/important.md"
        stub.unlink(missing_ok=True)
        return checked, rows

    monkeypatch.setattr(call.engine.drive, "checkout", checkout_without_rich_material_stub)
    with pytest.raises(Problem, match="INDEX_(STALE|CONFLICT)"):
        call(
            "preview_change",
            "stale-rain-mirror",
            job=job,
            topic="river",
            additional_topics=["rain"],
            note=NOTE,
        )
    assert snapshot(call.vault) == before


def test_new_topic_multi_topic_video_registration_control(worker, library):
    call = library
    job, _source = prepare_real_video(worker, library)
    before = snapshot(call.vault)
    preview = call(
        "preview_change",
        "new-topic-multi-preview",
        job=job,
        new_topic=SPEC,
        additional_topics=["rain"],
        note=NOTE,
    )
    assert preview["status"] == "needs_confirmation"
    assert preview["selected_topics"] == ["ai-industry", "rain"]
    assert snapshot(call.vault) == before

    call.grant(preview, "commit_change")
    receipt = call("commit_change", "new-topic-multi-commit", **choice(preview))
    assert receipt["topic"] == "ai-industry"
    assert receipt["selected_topics"] == ["ai-industry", "rain"]
    assert call(
        "commit_change",
        "new-topic-multi-replay",
        **choice(preview),
    ) == receipt
    assert len(list(call.vault.glob("sources/videos/*.md"))) == 1
    assert (call.vault / receipt["source"]).is_file()
    assert (call.vault / receipt["interpretation"]).is_file()
    assert (
        call.vault / "topics/rain/refs.toml"
    ).read_text("utf8").count('kind = "video"') == 1
    assert not list(
        (call.vault / "topics/rain/materials").glob("视频解读/*.md")
    )


def test_missing_manifest_closes_multi_topic_preview(worker, library):
    call = library
    job, _source = prepare_real_video(worker, library)
    manifest = call.vault / "topics/_generated/.topics-layer.json"
    assert manifest.is_file()
    manifest.unlink()
    before = snapshot(call.vault)
    with pytest.raises(Problem, match="INDEX_(STALE|CONFLICT)"):
        call(
            "preview_change",
            "missing-topic-manifest",
            job=job,
            topic="river",
            additional_topics=["rain"],
            note=NOTE,
        )
    assert snapshot(call.vault) == before


def test_existing_crlf_video_note_attach_preserves_source(library):
    call = library
    key = "youtube-X4SyCMN4P8Y"
    note = call.vault / "sources/videos/AI产业（youtube-X4SyCMN4P8Y）.md"
    note.parent.mkdir(parents=True, exist_ok=True)
    source_bytes = (
        "---\r\n"
        "source_id: \"video:youtube-X4SyCMN4P8Y\"\r\n"
        "title: AI产业\r\n"
        "note_mode: lecture\r\n"
        "---\r\n"
        "## 全文整理\r\n"
        "CRLF archived source.\r\n"
    ).encode("utf-8")
    note.write_bytes(source_bytes)

    for folder, slug in (
        (call.vault / "方向/河流", "river"),
        (call.vault / "topics/rain", "rain"),
    ):
        folder.mkdir(parents=True, exist_ok=True)
        mapping = folder / "mapping.toml"
        mapping.write_text(
            'topic = "' + slug + '"\n'
            'title = "' + ("河流洪水" if slug == "river" else "雷达降雨") + '"\n'
            'videos = ["youtube-X4SyCMN4P8Y"]\n',
            encoding="utf8",
        )
    assert cli.build(call.vault)["ok"]
    before = snapshot(call.vault)

    preview = call(
        "preview_change",
        "attach-crlf-source",
        video_id=key,
        topic="river",
        additional_topics=["rain"],
        note=NOTE,
    )
    assert preview["status"] == "needs_confirmation"
    assert snapshot(call.vault) == before
    call.grant(preview, "commit_change")
    receipt = call("commit_change", "attach-crlf-commit", **choice(preview))
    assert receipt["selected_topics"] == ["rain", "river"]
    assert note.read_bytes() == source_bytes


def test_explicit_bv_note_wins_duplicate_scan_and_attach(library):
    call = library
    key = "BV1REx46NEc4"
    videos = call.vault / "sources/videos"
    videos.mkdir(parents=True, exist_ok=True)

    demo = videos / "Demo（BV1REx46NEc4）.md"
    demo.write_text(
        "---\n"
        "source_id: video:BV1REx46NEc4\n"
        "title: Demo\n"
        "platform: bilibili\n"
        "---\n\n"
        "## 全文整理\n"
        "Explicit Bilibili source.\n",
        encoding="utf-8",
        newline="\n",
    )
    legacy = videos / "First（BV1REx46NEc4）.md"
    legacy.write_text(
        "---\ntitle: First\n---\n\n"
        "## 全文整理\n"
        "Legacy filename-only note.\n",
        encoding="utf-8",
        newline="\n",
    )

    rain = call.vault / "topics/rain"
    river = call.vault / "方向/河流"
    rain.mkdir(parents=True, exist_ok=True)
    river.mkdir(parents=True, exist_ok=True)
    (rain / "mapping.toml").write_text(
        'topic = "rain"\ntitle = "雷达降雨"\n'
        'videos = ["First（BV1REx46NEc4）"]\n',
        encoding="utf-8",
    )
    (river / "mapping.toml").write_text(
        'topic = "river"\ntitle = "河流洪水"\n'
        'videos = ["BV1REx46NEc4"]\n',
        encoding="utf-8",
    )
    assert cli.build(call.vault)["ok"]
    rain_page = call.vault / "topics/_generated/rain.md"
    assert "Demo" in rain_page.read_text("utf-8")
    assert "First" not in rain_page.read_text("utf-8")

    discovery = call(
        "preview_change",
        "bv-discovery",
        video_id=key,
        match_topics=True,
    )
    assert discovery["status"] == "discovery"
    assert discovery["matched_topics"] == ["rain", "river"]

    page = call.lib.read(
        "sample",
        "read_video_note",
        {"video_id": key},
    )
    assert page["source"] == "sources/videos/Demo（BV1REx46NEc4）.md"
    assert page["topics"] == ["rain", "river"]
    assert "Explicit Bilibili source." in page["markdown"]

    rain_refs_before = (rain / "refs.toml").read_bytes()
    before = snapshot(call.vault)
    preview = call(
        "preview_change",
        "bv-attach-rain",
        video_id=key,
        topic="rain",
        note=NOTE,
    )
    assert preview["status"] == "needs_confirmation"
    assert snapshot(call.vault) == before
    call.grant(preview, "commit_change")
    receipt = call("commit_change", "bv-attach-rain-commit", **choice(preview))
    assert receipt["source"] == "sources/videos/Demo（BV1REx46NEc4）.md"
    assert (rain / "refs.toml").read_bytes() == rain_refs_before
    assert demo.read_text("utf-8").startswith("---\nsource_id:")
