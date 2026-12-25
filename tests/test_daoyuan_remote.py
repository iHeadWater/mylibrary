"""Mobile to independent node to PC to isolated rclone. No paid calls."""

import json
from pathlib import Path

import pytest
import test_daoyuan_node as node_tests
import test_daoyuan_video as drive_tests
from test_daoyuan_node import KEY, make_work
from test_daoyuan_video import snapshot

from hydrolitagent.daoyuan import delivery, media, remote, workflow
from hydrolitagent.daoyuan.worker import pipeline
from hydrolitagent.topics.config import load_refs
from scripts.hermes_video_preflight import Problem

service = node_tests.service
setup = drive_tests.setup

URL = "https://youtu.be/X4SyCMN4P8Y?si=private"
SPEC = dict(
    title="AI 产业全景与前沿资讯",
    slug="ai-industry",
    goal="追踪产业变化",
    steps=["理解分工", "核对趋势"],
)
NOTE = dict(summary="内容梳理", limits="对照原始链接核实", reason="对比产业上下游")


def test_windows_video_note_matches_lf_without_rclone():
    info = {"id": KEY, "title": "示例", "files": [], "timeline": []}
    text = (
        f"---\nsource_id: video:{KEY}\ntranscript: transcript.json\n---\n"
        "\n## 全文整理\n正文\n"
    )
    expected = delivery.prepare_video({}, info, text)
    assert delivery.prepare_video({}, info, text.replace("\n", "\r\n")) == expected
    assert expected[3] + "/transcript.json" in expected[1]
    with pytest.raises(Problem, match="INVALID_PC_NOTE"):
        delivery.prepare_video({}, info, text.replace(KEY, "wrong"))


@pytest.fixture
def bridge(setup, service, monkeypatch):
    class Bridge:
        def __init__(self, state, job, scope):
            self.job = job
            self.scope = scope
            self.origin = "https://worker.example"

        def call(self, action, data=None):
            return service.call(self.job, self.scope, action, data)

        def asset(self, index):
            return service.asset(self.job, self.scope, index)

        def upload(self, stream, size):
            return service.upload(self.job, self.scope, stream, size)

    monkeypatch.setattr(remote, "Client", Bridge)
    monkeypatch.setattr(media, "collect", lambda *a, **kw: pytest.fail("gateway media"))
    return setup


def message(mp, value):
    mp.setenv("HERMES_SESSION_MESSAGE_ID", value)


def start(run, mp):
    request = run("pc-submit", url=URL)
    assert request["status"] == "needs_consent"
    payload = dict(job=request["job"], consent=request["consent"])
    with pytest.raises(Problem, match="CLOUD_CONFIRMATION_REQUIRED"):
        run("pc-start", **payload)
    message(mp, "grant")
    assert run("pc-start", **payload)["status"] == "queued"
    return request["job"]


def ready(run, service, mp):
    pytest.importorskip("numpy")
    job = start(run, mp)
    claimed, spec = service.claim()
    assert claimed == job and spec == dict(kind="video", id=KEY)
    make_work(service.root / job)
    pipeline.import_video(service.root / job, spec)
    service.finish(job, "ready")
    assert run("pc-status", job=job)["status"] == "ready"
    return job


def test_missing_node_and_no_local_fallback(setup, monkeypatch):
    run, vault, drive = setup
    monkeypatch.setattr(
        drive, "call", lambda *a, **kw: pytest.fail("unexpected drive access")
    )
    monkeypatch.setattr(media, "collect", lambda *a, **kw: pytest.fail("gateway video"))
    with pytest.raises(Problem, match="NODE_NOT_CONFIGURED"):
        run("pc-submit", url=URL)


def test_ack_does_not_scan_drive_and_cannot_cross_chat(bridge, monkeypatch):
    run, _, drive = bridge
    monkeypatch.setattr(
        drive, "call", lambda *a, **kw: pytest.fail("unexpected drive access")
    )
    r = run("pc-submit", url=URL)
    assert run("pc-submit", url=URL) == r
    assert "private" not in json.dumps(r)
    with pytest.raises(Problem):
        run("pc-submit", url=URL, host="malicious")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "different")
    with pytest.raises(Problem):
        run("pc-start", job=r["job"], consent=r["consent"])


def test_cancel_and_retry_with_new_message(bridge, monkeypatch, service):
    run, vault, _ = bridge
    before = snapshot(vault)
    job = start(run, monkeypatch)
    service.claim()
    service.recover()
    status = run("pc-status", job=job)
    assert status["status"] == "interrupted"
    with pytest.raises(Problem):
        run("pc-retry", job=job, consent=status["consent"])
    message(monkeypatch, "retry")
    assert run("pc-retry", job=job, consent=status["consent"])["attempt"] == 2
    assert run("pc-stop", job=job)["status"] == "cancelled"
    assert snapshot(vault) == before


def test_youtube_full_note_new_topic_and_recovery(bridge, service, monkeypatch):
    run, vault, drive = bridge
    before = snapshot(vault)
    job = ready(run, service, monkeypatch)
    read = run("pc-open", job=job)
    assert read["url"] == "https://worker.example/read/" + job + "/"
    assert "图｜" in read["markdown"] and read["images"] == 1
    assert not read["next"]
    request = dict(job=job, note=NOTE, new_topic=SPEC)
    preview = run("pc-preview", **request)
    assert preview["status"] == "needs_confirmation" and preview["choices"][0]["new"]
    assert "ai-industry" in str(preview["files"])
    assert snapshot(vault) == before
    save = dict(confirmation=preview["confirmation"], choice=1)
    with pytest.raises(Problem):
        run("commit", **save)
    # Even when preview is issued in a later message, a model grant is never a write grant.
    message(monkeypatch, "preview2")
    preview = run("pc-preview", **request)
    message(monkeypatch, "yes")
    with pytest.raises(Problem):
        run("commit", **save)
    save["confirmation"] = preview["confirmation"]
    upload = drive.upload

    def interrupt(name, *args):
        if name.endswith("refs.toml"):
            raise Problem("DRIVE_UNAVAILABLE")
        return upload(name, *args)

    monkeypatch.setattr(drive, "upload", interrupt)
    with pytest.raises(Problem, match="DRIVE_UNAVAILABLE"):
        run("commit", **save)
    assert run("pending")["status"] == "incomplete"
    assert list(vault.glob("media/videos/*/f0004.jpg"))
    assert not (vault / "topics/ai-industry/refs.toml").exists()
    with pytest.raises(Problem):
        run("pc-stop", job=job)
    monkeypatch.setattr(drive, "upload", upload)
    message(monkeypatch, "resume")
    result = run("commit", **save)
    assert result["status"] == "saved"
    assert run("commit", **save)["status"] == "already_saved"
    assert run("pending")["status"] == "clear"
    note = vault / result["source"]
    text = note.read_text(encoding="utf8")
    album = vault / "media/videos" / note.stem
    assert (album / "f0004.jpg").read_bytes() == (
        service.root / job / "out/f0004.jpg"
    ).read_bytes()
    assert (
        "原文" in (album / "transcript.json").read_text(encoding="utf8")
        or json.loads((album / "transcript.json").read_bytes())[0]["text"] == "原文"
    )
    assert f"![[media/videos/{note.stem}/f0004.jpg]]" in text
    assert "正文第二段" in text and "## 全文整理" in text
    detail = (vault / result["interpretation"]).read_text(encoding="utf8")
    assert NOTE["reason"] in detail and note.name in detail and "&t=0s" in detail
    assert note.name in (vault / result["index"]).read_text(encoding="utf8")
    assert len(load_refs(vault / "topics/ai-industry/refs.toml")[0]) == 1
    assert not any(
        "9j/4" in p.read_text(encoding="utf8") for p in Path("state").rglob("*.json")
    )
    message(monkeypatch, "same")
    r = run("pc-submit", url="https://www.youtube.com/watch?v=X4SyCMN4P8Y")
    message(monkeypatch, "check")
    assert (
        run("pc-start", job=r["job"], consent=r["consent"])["status"] == "already_saved"
    )
    assert service.claim() is None


def test_conflict_or_corruption_prevents_publishing(bridge, service, monkeypatch):
    run, vault, _ = bridge
    job = ready(run, service, monkeypatch)
    preview = run("pc-preview", job=job, note=NOTE, topic="flood")
    save = dict(confirmation=preview["confirmation"], choice=1)
    message(monkeypatch, "confirm")
    before = snapshot(vault)
    image = service.root / job / "out/f0004.jpg"
    image.write_bytes(b"broken")
    with pytest.raises(Problem, match="ASSET_MISMATCH"):
        run("commit", **save)
    assert snapshot(vault) == before


def test_pc_brief_can_preview_and_confirm_in_isolation(
    bridge, service, monkeypatch, tmp_path
):
    from test_brief_cards import KEY as paper
    from test_brief_cards import VALID_BODY, _paper_input

    run, vault, _ = bridge
    before = snapshot(vault)
    data = json.loads(_paper_input(tmp_path).read_bytes())
    r = run("pc-submit", brief=dict(paper=data, body=VALID_BODY))
    message(monkeypatch, "start")
    run("pc-start", job=r["job"], consent=r["consent"])
    job, spec = service.claim()
    assert "secret.pdf" not in str(spec)
    pipeline.brief(service.root / job, spec)
    service.finish(job, "ready")
    preview = run("pc-preview", job=job)
    assert VALID_BODY.strip() in preview["markdown"]
    assert before == snapshot(vault)
    message(monkeypatch, "confirm")
    result = run("commit", choice=1, confirmation=preview["confirmation"])
    assert result["status"] == "saved"
    assert (vault / f"cards/{paper}/card_brief.md").is_file()
    assert (vault / f"briefs/{paper}/brief.json").is_file()


def local_request(run, mp, tmp_path):
    clip = tmp_path / "cache/videos/lecture.mp4"
    clip.parent.mkdir(parents=True)
    clip.write_bytes(b"0000ftypisom" * 550)
    old = run("fetch", path=str(clip))
    message(mp, "preserve")
    run(
        "preserve",
        job=old["job"],
        path=str(clip),
        backup_confirmation=old["backup_confirmation"],
    )
    request = run("pc-submit", preserved=old["job"])
    message(mp, "start")
    return clip, dict(job=request["job"], consent=request["consent"], path=str(clip))


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="Linux only")
def test_upload_revalidates_after_submit(bridge, service, monkeypatch, tmp_path):
    run, _, _ = bridge
    clip, grant = local_request(run, monkeypatch, tmp_path)
    call = service.call

    def mutate(*args):
        result = call(*args)
        if args[2] == "submit":
            with clip.open("ab") as stream:
                stream.write(b"extra bytes")
        return result

    monkeypatch.setattr(service, "call", mutate)
    monkeypatch.setattr(
        service, "upload", lambda *a: pytest.fail("changed file was sent")
    )
    with pytest.raises(Problem, match="LOCAL_VIDEO_CHANGED"):
        run("pc-start", **grant)


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="Linux only")
def test_disconnected_upload_can_be_reapproved_and_archived(
    bridge, service, monkeypatch, tmp_path
):
    pytest.importorskip("numpy")
    run, vault, _ = bridge
    clip, grant = local_request(run, monkeypatch, tmp_path)
    source = clip.read_bytes()

    def fail(*a):
        raise Problem("NODE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(service, "upload", fail)
        with pytest.raises(Problem, match="NODE_UNAVAILABLE"):
            run("pc-start", **grant)
    message(monkeypatch, "query")
    status = run("pc-status", job=grant["job"])
    assert status["status"] == "awaiting_upload" and status["consent"]
    grant.update(consent=status["consent"])
    with pytest.raises(Problem):
        run("pc-retry", **grant)
    message(monkeypatch, "resume")
    run("pc-retry", **grant)
    job, spec = service.claim()
    assert (
        job == grant["job"]
        and (service.root / job / "input.mp4").read_bytes() == source
    )
    work = make_work(service.root / job, spec["id"], spec["title"])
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
    pipeline.import_video(service.root / job, spec)
    service.finish(job, "ready")
    preview = run("pc-preview", job=job, topic="rain", note=NOTE)
    message(monkeypatch, "save")
    result = run("commit", choice=1, confirmation=preview["confirmation"])
    assert clip.read_bytes() == (vault / result["original"]).read_bytes() == source
    assert result["sha256"] == spec["sha256"]
    assert result["original"] in (vault / result["source"]).read_text(encoding="utf8")


def test_media_rechecked_after_text_and_abandon_releases(bridge, service, monkeypatch):
    run, vault, drive = bridge
    job = ready(run, service, monkeypatch)
    preview = run("pc-preview", job=job, note=NOTE, topic="flood")
    original = drive.upload

    def conflict(*args):
        original(*args)
        next(vault.glob("media/videos/*/f0004.jpg")).write_bytes(b"external edit")

    monkeypatch.setattr(drive, "upload", conflict)
    message(monkeypatch, "yes")
    with pytest.raises(Problem, match="MEDIA_CONFLICT"):
        run("commit", choice=1, confirmation=preview["confirmation"])
    assert run("pending")["status"] == "incomplete"
    message(monkeypatch, "accept")
    result = run("abandon", confirmation=preview["confirmation"], accept_partial=True)
    assert any(name.endswith("f0004.jpg") for name in result["possible_files"])


def test_after_verified_save_release_can_retry_without_second_write(
    bridge, service, monkeypatch
):
    run, vault, _ = bridge
    job = ready(run, service, monkeypatch)
    preview = run("pc-preview", job=job, note=NOTE, topic="rain")
    message(monkeypatch, "yes")
    with monkeypatch.context() as m:
        call = service.call

        def fail_release(*args):
            if args[2] == "release":
                raise Problem("NODE_UNAVAILABLE")
            return call(*args)

        m.setattr(service, "call", fail_release)
        assert run("commit", choice=1, confirmation=preview["confirmation"])[
            "cleanup_pending"
        ]
    before = snapshot(vault)
    assert run("pc-release", job=job)["status"] == "released"
    assert snapshot(vault) == before
    with service.db() as db:
        assert not service.get(db, job, workflow.scope(bridge[2]))["pinned"]


def test_append_second_topic_without_node_or_more_charges(bridge, monkeypatch, service):
    run, vault, drive = bridge
    job = ready(run, service, monkeypatch)
    preview = run("pc-preview", job=job, note=NOTE, topic="flood")
    message(monkeypatch, "save")
    first = run("commit", choice=1, confirmation=preview["confirmation"])
    original = snapshot(vault / "media")
    monkeypatch.setattr(remote, "Client", lambda *a: pytest.fail("unnecessary worker"))
    message(monkeypatch, "another")
    pending = run("pc-attach", url=URL, note=NOTE, topic="rain")
    assert pending["source"] == first["source"]
    message(monkeypatch, "append")
    second = run("commit", choice=1, confirmation=pending["confirmation"])
    assert first["interpretation"] != second["interpretation"]
    assert original == snapshot(vault / "media")
    assert len(list((vault / "sources/videos").glob("*.md"))) == 1


def test_wait_releases_writer_lock_while_sleeping(bridge, monkeypatch, service):
    run, _, _ = bridge
    job = start(run, monkeypatch)

    def finish(_):
        assert run("pending")["status"] == "clear"
        service.claim()
        service.finish(job, "failed", "MODEL_UNAVAILABLE")

    monkeypatch.setattr(remote.time, "sleep", finish)
    assert run("pc-wait", job=job)["status"] == "failed"


def test_node_health_check_does_not_call_models(bridge):
    run, _, _ = bridge
    response = run("pc-doctor")
    assert response["status"] == "offline" and response["endpoints_called"] is False


def test_stop_when_first_request_never_reached_server(bridge, monkeypatch, service):
    run, _, _ = bridge
    r = run("pc-submit", url=URL)
    message(monkeypatch, "approve")

    def offline(*a):
        raise Problem("NODE_UNAVAILABLE")

    with monkeypatch.context() as m:
        m.setattr(service, "call", offline)
        with pytest.raises(Problem):
            run("pc-start", job=r["job"], consent=r["consent"])
    status = run("pc-status", job=r["job"])
    assert status["status"] == "unsubmitted"
    assert run("pc-stop", job=r["job"])["status"] == "cancelled"
    message(monkeypatch, "retry")
    with pytest.raises(Problem):
        run("pc-retry", job=r["job"], consent=status["consent"])
    assert not service.claim()


@pytest.mark.parametrize(
    "health",
    [
        {"status": "offline"},
        {"status": "online", "version": "old"},
        {"status": "online", "version": remote.api.VERSION, "video_configured": False},
    ],
)
def test_media_stays_private_when_service_not_ready(tmp_path, monkeypatch, health):
    client = object.__new__(remote.Client)

    def rpc(op, *args, **kwargs):
        assert op == "doctor"
        return health

    monkeypatch.setattr(client, "request", rpc)
    with pytest.raises(Problem):
        client.call("submit", {"kind": "video", "id": KEY})
    with pytest.raises(Problem):
        client.upload(None, 500)


def test_private_docker_hostname_not_sent_as_a_phone_link(bridge, service, monkeypatch):
    original = remote.Client.__init__

    def local(self, *args, **kwargs):
        original(self, *args, **kwargs)
        self.origin = "https://mylibrary-api:8765"

    monkeypatch.setattr(remote.Client, "__init__", local)
    run, _, _ = bridge
    job = ready(run, service, monkeypatch)
    result = run("pc-open", job=job)
    assert result["delivery"] == "chat"
    assert "图｜" in result["markdown"] and result["images"] == 1
    assert "url" not in result and "code" not in result
