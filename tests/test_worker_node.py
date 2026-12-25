"""Dedicated node, no credentials, cloud calls or external videos required."""

import hashlib
import io
import json
import os
from pathlib import Path

import pytest

from hydrolitagent.worker import node, pipeline
from hydrolitagent.literature.video_notes import assemble, online
from hydrolitagent.common import Problem

JOB = "a" * 20
SCOPE = "b" * 64
TOKEN = "T" * 48
KEY = "youtube-X4SyCMN4P8Y"
REQUEST = {"kind": "video", "id": KEY}


@pytest.fixture
def service(tmp_path):
    return node.Service(tmp_path.resolve() / "jobs", TOKEN)


def test_job_is_idempotent_scoped_and_cancelled(service):
    first = service.call(JOB, SCOPE, "submit", REQUEST)
    assert first["status"] == "queued"
    assert service.call(JOB, SCOPE, "submit", REQUEST) == first
    with pytest.raises(Problem, match="JOB_CONFLICT"):
        service.call(JOB, SCOPE, "submit", dict(REQUEST, id="BV1REx46NEc4"))
    with pytest.raises(Problem, match="JOB_NOT_FOUND"):
        service.call(JOB, "e" * 64, "status")
    with pytest.raises(Problem, match="JOB_BUSY"):
        service.call("f" * 20, SCOPE, "submit", REQUEST)
    assert service.call(JOB, SCOPE, "cancel")["status"] == "cancelled"
    assert not service.claim()
    assert service.call(JOB, SCOPE, "submit", REQUEST)["status"] == "cancelled"


@pytest.mark.parametrize(
    "extra",
    [
        {"id": "/tmp/video"},
        {"command": "bash"},
        {"url": "http://invalid"},
        {"token": "abc"},
        {"kind": "unknown"},
    ],
)
def test_runner_is_not_a_generic_command_service(service, extra):
    with pytest.raises(Problem, match="INVALID_REQUEST"):
        service.call(JOB, SCOPE, "submit", REQUEST | extra)
    assert not service.claim()


def test_restart_requires_new_confirmation_and_reuses_work(service):
    service.call(JOB, SCOPE, "submit", REQUEST)
    assert service.claim() == (JOB, REQUEST)
    service.recover()
    state = service.call(JOB, SCOPE, "status")
    assert state["status"] == "interrupted"
    assert service.claim() is None
    assert service.call(JOB, SCOPE, "retry", {"attempt": 1})["attempt"] == 2
    assert service.claim() == (JOB, REQUEST)
    service.finish(JOB, "failed", "MODEL_UNAVAILABLE")
    with pytest.raises(Problem):
        service.call(JOB, SCOPE, "retry", {"attempt": 1})


def test_rpc_does_not_expose_jobs_or_private_details(service):
    def post(secret, data=b"{}"):
        response = []
        body = b"".join(
            service(
                {
                    "PATH_INFO": f"/v1/{JOB}/submit",
                    "REQUEST_METHOD": "POST",
                    "HTTP_AUTHORIZATION": "Bearer " + secret,
                    "HTTP_X_SCOPE": SCOPE,
                    "wsgi.input": io.BytesIO(data),
                    "CONTENT_LENGTH": str(len(data)),
                },
                lambda status, headers: response.append(status),
            )
        )
        assert TOKEN.encode() not in body
        return response[0][:3], json.loads(body)

    assert post("wrong")[0] == "403"
    assert post(TOKEN, b"private nonsense")[0] == "400"
    assert not service.claim()
    assert post(TOKEN, json.dumps(REQUEST).encode())[1]["status"] == "queued"


def test_upload_must_match_approved_bytes_before_queue(service):
    data = b"fake clip" * 20
    spec = dict(
        kind="file",
        id="local-0123456789",
        title="说课",
        ext=".mp4",
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    assert service.call(JOB, SCOPE, "submit", spec)["status"] == "awaiting_upload"
    assert not service.claim()
    with pytest.raises(Problem, match="UPLOAD_MISMATCH"):
        service.upload(JOB, SCOPE, io.BytesIO(data[:-1]), len(data))
    assert not service.claim()
    service.upload(JOB, SCOPE, io.BytesIO(data), len(data))
    assert service.claim() == (JOB, spec)


def make_work(root, key=KEY, title="AI 产业"):
    work = root / "work"
    (work / "frames").mkdir(parents=True)
    meta = {"id": key, "title": title, "duration": 12}
    sections = [{"title": "第一节", "from": 1, "to": 1}]
    parts = ["完整段落"]
    body = ["正文第一段\n\n正文第二段"]
    layout = [{"section": 1, "items": [{"t": 4, "para": 1, "desc": "真实图注"}]}]
    segs = [dict(start=0, end=11, text="原文")]
    for name, data in dict(
        meta=meta,
        transcript=segs,
        polished=segs,
        outline={"sections": sections},
        bodies=body,
        layout=layout,
        full=parts,
    ).items():
        (work / f"{name}.json").write_text(json.dumps(data), encoding="utf8")
    frame = work / "frames/f0004.jpg"
    frame.write_bytes(
        (Path(__file__).parents[1] / "docs/assets/showcase/cpc.jpg").read_bytes()
    )
    assemble.write_note(
        work, meta, sections, body, layout, parts, blocks=1, shots=[{"usable": True}]
    )
    return work


def test_real_pc_import_and_manifest(tmp_path):
    pytest.importorskip("numpy")
    w = make_work(tmp_path)
    pipeline.import_video(tmp_path, REQUEST)
    info = json.loads((tmp_path / "manifest.json").read_bytes())
    note, transcript, frame = info["files"]
    assert info["id"] == KEY and info["timeline"][0]["second"] == 0
    assert frame["name"] == "f0004.jpg"
    assert (
        frame["sha256"]
        == hashlib.sha256((w / "images/f0004.jpg").read_bytes()).hexdigest()
    )
    text = (tmp_path / "out" / note["name"]).read_text(encoding="utf8")
    assert "## 全文整理" in text and "图｜真实图注" in text
    assert "media/videos/AI 产业（youtube-X4SyCMN4P8Y）/f0004.jpg" in text
    assert transcript["name"] == "transcript.json"


def test_worker_archive_preserves_verified_video_note_crlf_without_rclone(tmp_path):
    from hydrolitagent.literature.video_notes import assemble
    from hydrolitagent.worker.delivery import prepare_video

    meta = {"id": KEY, "title": "Synthetic video", "duration": 12}
    work = tmp_path / "work"
    work.mkdir()
    assemble.write_note(
        work,
        meta,
        [{"title": "Section", "from": 0, "to": 11}],
        ["Synthetic transcript text."],
        [],
        ["Synthetic full transcript text."],
        blocks=1,
        shots=[],
    )
    markdown = (work / "note.md").read_text(encoding="utf-8")
    info = {
        "id": KEY,
        "title": meta["title"],
        "files": [{"name": "note.md"}, {"name": "transcript.json"}],
        "timeline": [],
    }
    expected = prepare_video({}, info, markdown)
    assert prepare_video({}, info, markdown.replace("\n", "\r\n")) == expected
    with pytest.raises(Problem, match="INVALID_PC_NOTE"):
        prepare_video({}, info, markdown.replace(KEY, "youtube-OTHER123456"))


@pytest.mark.parametrize(
    "damage", ["frame", "coverage", "transcript", "layout", "source"]
)
def test_missing_evidence_never_publishes(tmp_path, damage):
    pytest.importorskip("numpy")
    w = make_work(tmp_path)
    if damage == "frame":
        (w / "images/f0004.jpg").unlink()
    else:
        name, obj = {
            "coverage": ("outline", {"sections": []}),
            "transcript": ("transcript", []),
            "layout": ("layout", []),
            "source": ("meta", {"id": "BV1REx46NEc4"}),
        }[damage]
        (w / f"{name}.json").write_text(json.dumps(obj))
    with pytest.raises(Problem, match="INCOMPLETE_NOTE"):
        pipeline.import_video(tmp_path, REQUEST)
    assert not (tmp_path / "manifest.json").exists()


def test_no_subtitles_still_runs_pc_on_node(tmp_path, monkeypatch):
    from hydrolitagent.literature.video_notes import download

    monkeypatch.setattr(
        download, "metadata", lambda key: dict(id=key[8:], title="AI", duration=120)
    )
    args = pipeline.prepare(tmp_path, REQUEST)
    assert args[0:2] == ["run", online.watch_url(KEY)]
    assert "--subs" not in args and args[args.index("--cloud") + 1] == "on"


def test_subtitles_sent_to_pc_as_valid_file(tmp_path, monkeypatch):
    from hydrolitagent.literature.video_notes import download, subs

    monkeypatch.setattr(
        download,
        "metadata",
        lambda key: dict(
            id=key[8:],
            title="AI",
            duration=20,
            subtitles={
                "zh": [
                    {
                        "data": "00:00:01.000 --> 00:00:19.000\n人工字幕是有效的测试内容。"
                    }
                ]
            },
        ),
    )
    args = pipeline.prepare(tmp_path, REQUEST)
    assert (
        subs.load(Path(args[args.index("--subs") + 1]))[0]["text"]
        == "人工字幕是有效的测试内容。"
    )


def test_guard_rejects_gateway_context_and_never_echoes_keys(monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_ID", "")
    with pytest.raises(Problem, match="DEDICATED_NODE_REQUIRED"):
        pipeline.assert_node()


def test_brief_goes_through_same_queue(tmp_path, service):
    from test_brief_cards import KEY as paper
    from test_brief_cards import VALID_BODY, _paper_input

    request = dict(
        kind="brief",
        id=paper,
        paper=json.loads(_paper_input(tmp_path).read_bytes()),
        body=VALID_BODY,
    )
    request["paper"]["pdf"].pop("local_path")
    service.call(JOB, SCOPE, "submit", request)
    job, spec = service.claim()
    directory = service.root / job
    pipeline.brief(directory, spec)
    service.finish(job, "ready")
    manifest = service.call(job, SCOPE, "manifest")
    assert [f["name"] for f in manifest["files"]] == ["card_brief.md", "brief.json"]
    assert VALID_BODY.strip() in service.asset(job, SCOPE, 0).decode()


def test_private_reader_cannot_render_untrusted_html(service, tmp_path):
    from test_brief_cards import KEY as paper
    from test_brief_cards import VALID_BODY, _paper_input

    request = dict(
        kind="brief",
        id=paper,
        paper=json.loads(_paper_input(tmp_path).read_bytes()),
        body=VALID_BODY + "\n<script>evil()</script>",
    )
    request["paper"]["pdf"].pop("local_path")
    service.call(JOB, SCOPE, "submit", request)
    job, spec = service.claim()
    pipeline.brief(service.root / job, spec)
    service.finish(job, "ready")
    access = service.call(job, SCOPE, "reader")

    def read(method="GET", form=b"", cookie=""):
        reply = []
        page = b"".join(
            service(
                {
                    "REQUEST_METHOD": method,
                    "PATH_INFO": "/read/" + job + "/",
                    "HTTP_COOKIE": cookie,
                    "wsgi.input": io.BytesIO(form),
                    "CONTENT_LENGTH": str(len(form)),
                },
                lambda s, h: reply.append((s, dict(h))),
            )
        )
        status, headers = reply[0]
        assert headers["Cache-Control"] == "no-store"
        return status, headers, page

    assert "一句话" not in read()[2].decode()
    assert read("POST", b"code=wrong")[0].startswith("403")
    status, headers, page = read("POST", ("code=" + access["code"]).encode())
    assert "Secure" in headers["Set-Cookie"] and "HttpOnly" in headers["Set-Cookie"]
    assert read("POST", ("code=" + access["code"]).encode())[0].startswith("403")
    status, headers, page = read(cookie=headers["Set-Cookie"].split(";")[0])
    assert "一句话" in page.decode() and b"<script>" not in page
    assert "default-src 'none'" in headers["Content-Security-Policy"]


def test_node_stops_before_both_pc_fallbacks(tmp_path, monkeypatch):
    import contextlib

    pytest.importorskip("numpy")
    from hydrolitagent.literature.video_notes import asr, cloud

    class Failure:
        def transcribe(self, *a, **kw):
            raise ValueError("no")

        def ask_vision(self, *a, **kw):
            raise ValueError("no")

    class Forbidden:
        def ask_vision(self, *a, **kw):
            pytest.fail("unexpected image upload")

    monkeypatch.setattr(
        asr, "transcribe", lambda *a, **kw: pytest.fail("local transcription")
    )
    with contextlib.redirect_stdout(pipeline.Progress(tmp_path)):
        with pytest.raises(Problem, match="CLOUD_FALLBACK_BLOCKED"):
            asr.ensure_transcript(
                tmp_path, tmp_path / "sample", tmp_path, cloud_asr=Failure()
            )
        with pytest.raises(Problem, match="CLOUD_FALLBACK_BLOCKED"):
            cloud.VisionClient(Forbidden(), Failure()).ask_vision([])


@pytest.mark.skipif(
    os.name != "posix" or os.uname().sysname != "Linux", reason="Linux runner"
)
def test_isolated_child_real_brief(service, monkeypatch, tmp_path):
    from test_brief_cards import KEY as paper
    from test_brief_cards import VALID_BODY, _paper_input

    from hydrolitagent.worker import runner

    monkeypatch.setenv("MYLIBRARY_DEDICATED_NODE", "1")
    monkeypatch.setenv("MYLIBRARY_NODE_TOKEN", "secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret")
    request = dict(
        kind="brief",
        id=paper,
        paper=json.loads(_paper_input(tmp_path).read_bytes()),
        body=VALID_BODY,
    )
    request["paper"]["pdf"].pop("local_path")
    service.call(JOB, SCOPE, "submit", request)
    assert "DEEPSEEK_API_KEY" not in runner.environment(tmp_path, request)
    assert "secret" not in str(
        runner.environment(tmp_path, REQUEST).get("MYLIBRARY_NODE_TOKEN")
    )
    runner.run_one(service)
    assert service.call(JOB, SCOPE, "status")["status"] == "ready"
    assert service.asset(JOB, SCOPE, 0)


def test_runner_checks_platform_before_claim_and_timeout_before_launch(
    service, monkeypatch
):
    from hydrolitagent.worker import runner

    monkeypatch.setenv("MYLIBRARY_DEDICATED_NODE", "1")
    monkeypatch.setattr(runner, "TIMEOUT", -1)
    monkeypatch.setattr(
        runner.subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected child")
    )
    service.call(JOB, SCOPE, "submit", REQUEST)
    if pipeline.sys.platform != "linux":
        with pytest.raises(Problem, match="DEDICATED_NODE_REQUIRED"):
            runner.main()
        with pytest.raises(Problem, match="DEDICATED_NODE_REQUIRED"):
            runner.run_one(service)
        assert service.call(JOB, SCOPE, "status")["status"] == "queued"
        return
    runner.run_one(service)
    assert service.call(JOB, SCOPE, "status")["error"] == "NODE_TIMEOUT"


def test_reissued_code_offers_login_even_with_stale_cookie(service):
    env = {
        "PATH_INFO": "/read/" + JOB + "/",
        "REQUEST_METHOD": "GET",
        "HTTP_COOKIE": "preview=old",
    }
    assert b"<form" in b"".join(service(env, lambda status, headers: None))


@pytest.mark.parametrize(
    "name", ["track.srt", "work/transcript.json", "work/outline.json"]
)
def test_invalid_recovery_cache_fails_closed(tmp_path, name, monkeypatch):
    from hydrolitagent.literature.video_notes import download

    monkeypatch.setattr(
        download, "metadata", lambda *a: pytest.fail("unexpected metadata")
    )
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"1\n00:00:00,000 --> 00:00:11,000\npartially saved cue\n")
    with pytest.raises(Problem, match="INVALID_CHECKPOINT"):
        pipeline.prepare(tmp_path, REQUEST)


def test_expiration_retries_interrupted_private_cleanup(service, monkeypatch):
    service.call(JOB, SCOPE, "submit", REQUEST)
    data = service.root / JOB / "private"
    data.write_bytes(b"demo")
    service.call(JOB, SCOPE, "cancel")
    with monkeypatch.context() as patch:
        patch.setattr(node.shutil, "rmtree", lambda *a, **kw: None)
        service.expire()
        assert data.exists()
    service.expire()
    assert not data.exists()


@pytest.mark.parametrize("kind", ["file", "video"])
def test_no_paid_run_when_frame_grid_empty(tmp_path, monkeypatch, kind):
    from hydrolitagent.literature.video_notes import download, local

    monkeypatch.setattr(
        download, "metadata", lambda key: dict(id=key[8:], title="AI", duration=4)
    )
    monkeypatch.setattr(local, "probe", lambda path: dict(duration=4, has_video=True))
    monkeypatch.setattr(local, "meta_for", lambda *a, **k: {"id": KEY})
    with pytest.raises(Problem, match="UNSUPPORTED_DURATION"):
        pipeline.prepare(tmp_path, dict(REQUEST, kind=kind, ext=".mp4", title="短片"))


def test_retry_discards_unfinished_audio_and_untagged_frames(tmp_path, monkeypatch):
    from hydrolitagent.literature.video_notes import download

    monkeypatch.setattr(
        download, "metadata", lambda key: dict(id=key[8:], title="AI", duration=8)
    )
    for name in ["audio-chunks/incomplete.wav", "frames/f0004.jpg", "images/f0004.jpg"]:
        path = tmp_path / "work" / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"broken" * 1000)
    pipeline.prepare(tmp_path, REQUEST)
    assert not list((tmp_path / "work").rglob("*.jpg"))
    assert not list((tmp_path / "work").rglob("*.wav"))


@pytest.mark.skipif(
    os.name != "posix" or os.uname().sysname != "Linux", reason="Linux worker"
)
def test_pc_real_decode_and_illustrations_on_isolated_node(tmp_path, monkeypatch):
    """Synthetic A/V fixture on worker only. Mock platform and paid endpoints."""
    import shutil
    import subprocess

    pytest.importorskip("numpy")
    pytest.importorskip("av")
    pytest.importorskip("yt_dlp")
    if not shutil.which("ffmpeg"):
        pytest.skip("dedicated Linux node only")
    from hydrolitagent.literature.video_notes import client, cloud, download

    monkeypatch.setenv("MYLIBRARY_DEDICATED_NODE", "1")
    monkeypatch.setenv(
        "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", "mock")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "mock")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    if any(k.startswith("HERMES_") for k in os.environ):
        pytest.skip("never run under gateway")
    pipeline.assert_node()
    monkeypatch.setattr(
        download, "metadata", lambda key: dict(id=key[8:], title="测试画面", duration=8)
    )

    def generate(key, dest, **kwargs):
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=10",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440",
                "-t",
                "8",
                "-c:v",
                "mpeg4",
                "-c:a",
                "aac",
                str(dest),
            ],
            check=True,
        )

    monkeypatch.setattr(download, "download_media", generate)
    monkeypatch.setattr(cloud, "ensure_available", lambda *a, **k: True)
    calls = []

    def post(url, body, **kwargs):
        calls.append(body["model"])
        if "input" in body:
            assert body["input"]["messages"][0]["content"][0]["input_audio"][
                "data"
            ].startswith("data:audio/mp3")
            return {"sentence": {"text": "画面展示多种测试色块。", "end_time": 7900}}
        assert any(
            item["type"] == "image_url" for item in body["messages"][0]["content"]
        )
        return {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"items": [dict(t=2, desc="多种色块", usable=True)]}
                        )
                    }
                }
            ]
        }

    monkeypatch.setattr(cloud, "_request_json", post)

    def ask(self, prompt, **kwargs):
        return {
            6000: '{"segments":[{"id":0,"text":"画面展示多种测试色块。"}]}',
            1500: '{"sections":[{"from":1,"to":1,"title":"颜色"}]}',
            2400: "测试色块按列排列。",
            3000: "测试色块介绍。",
            1200: '{"items":[{"para":1,"t":2}]}',
        }[kwargs["max_tokens"]]

    monkeypatch.setattr(client.DeepSeek, "ask", ask)
    monkeypatch.setattr(
        client.DeepSeek,
        "ask_vision",
        lambda *a, **k: pytest.fail("unexpected fallback"),
    )
    pipeline.execute(tmp_path, REQUEST)
    assert len(calls) == 2
    assert (tmp_path / "out/f0002.jpg").read_bytes().startswith(b"\xff\xd8")
    assert "图｜多种色块" in (tmp_path / "out/note.md").read_text(encoding="utf8")
    clip = tmp_path / "work/media.mp4"
    import hashlib

    from hydrolitagent.literature.video_notes import local

    other = tmp_path / "other"
    other.mkdir()
    shutil.copyfile(clip, other / "input.mp4")
    pipeline.execute(
        other,
        dict(
            kind="file",
            id=local.fingerprint(clip),
            ext=".mp4",
            size=clip.stat().st_size,
            sha256=hashlib.sha256(clip.read_bytes()).hexdigest(),
            title="附件",
        ),
    )
    assert (other / "out/f0002.jpg").read_bytes() == (
        tmp_path / "out/f0002.jpg"
    ).read_bytes()
    assert str(tmp_path) not in (other / "out/note.md").read_text(encoding="utf8")


def test_unreadable_screenshot_rejected_by_worker(tmp_path):
    pytest.importorskip("numpy")
    work = make_work(tmp_path)
    for name in ("images", "frames"):
        (work / name / "f0004.jpg").write_bytes(b"not a jpeg")
    with pytest.raises(Problem, match="INCOMPLETE_NOTE"):
        pipeline.import_video(tmp_path, REQUEST)


def test_short_lived_metadata_not_refetched_or_persisted(tmp_path, monkeypatch):
    from hydrolitagent.literature.video_notes import download

    requests = []

    def metadata(key):
        requests.append(key)
        return dict(
            id=key[8:],
            title="single",
            duration=8 if len(requests) == 1 else 10800,
            subtitles={"zh": [{"url": "secret-url"}]},
        )

    monkeypatch.setattr(download, "metadata", metadata)
    pipeline.prepare(tmp_path, REQUEST)
    work = tmp_path / "work"
    (work / "media.mp4").write_bytes(b"mock video")
    monkeypatch.setattr(download, "probe_media", lambda path: 8)
    info = download.prepare(work, KEY)
    assert info["duration"] == 8 and requests == [KEY] and "secret" not in str(info)
    pipeline.dump(work / "meta.json", dict(info, duration=10800))
    with pytest.raises(Problem, match="UNSUPPORTED_DURATION"):
        pipeline.prepare(tmp_path, REQUEST)


def test_stage_timings_survive_failure_without_raw_pc_logs(tmp_path):
    with pytest.raises(Problem):
        with pipeline.Progress(tmp_path) as progress:
            progress.write("[1] 上游 secret")
            progress.write("[2] 云端转写失败，回退本地：secret")
    metrics = pipeline.read(tmp_path / "timings.json")
    assert metrics["media"] >= 0 and metrics["total"] >= 0
    assert "secret" not in repr(metrics)


def test_second_client_uses_same_api_and_separate_scope(service):
    other = "c" * 64
    second = "c" * 20
    service.call(JOB, SCOPE, "submit", REQUEST)
    assert service.call(second, other, "submit", REQUEST)["status"] == "queued"
    with pytest.raises(Problem, match="JOB_NOT_FOUND"):
        service.call(JOB, other, "cancel")
    assert service.call(JOB, SCOPE, "status")["status"] == "queued"
    assert service.call(second, other, "cancel")["status"] == "cancelled"
