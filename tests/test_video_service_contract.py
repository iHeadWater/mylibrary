"""Offline contracts for shared video jobs and isolated worker execution."""

from __future__ import annotations

import base64
import io
import json
import re
import socket
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import hydrolitagent.literature.video_notes.__main__ as vn_cli
from hydrolitagent.literature.video_notes import download, online
from hydrolitagent.video_service import executor, jobs
from hydrolitagent.video_service import pipeline as engine
from hydrolitagent.video_service.errors import VideoError

SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
CLIENT_A = "client-a"
CLIENT_B = "client-b"
KEY = "youtube-X4SyCMN4P8Y"
URL = "https://youtu.be/X4SyCMN4P8Y"
BV = "BV1REx46NEc4"
B_URL = "https://www.bilibili.com/video/BV1REx46NEc4/"
LONG_NOTE = (
    "# 测试视频\n\n"
    + ("视频笔记分页内容。" * 8000)
    + "\n\n![[images/f0001.jpg]]\n\n*图｜测试色块*\n\n## 全文整理\n\n多种色块。\n"
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError("network access is disabled in contract tests")

    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)


@pytest.fixture
def clock(monkeypatch):
    state = {"now": time.time()}
    monkeypatch.setattr(time, "time", lambda: state["now"])
    return state


@pytest.fixture
def env(tmp_path, monkeypatch):
    from hydrolitagent.video_service.jobs import VideoJobs

    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "home"
    home.mkdir()
    archive = tmp_path / "archive"
    archive.mkdir()
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(key, str(home))

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("COOKIE_SECRET=video-contract-cookie-secret\n", encoding="utf-8")
    proxy = "http://proxyuser:video-contract-proxy-secret@127.0.0.1:9"
    secrets = {
        "DEEPSEEK_API_KEY": "sk-deepseek-video-contract-secret",
        "DASHSCOPE_API_KEY": "sk-dashscope-video-contract-secret",
        "cookie": "video-contract-cookie-secret",
        "proxy": "video-contract-proxy-secret",
    }
    monkeypatch.setenv("MYLIBRARY_VIDEO_STATE", str(state))
    monkeypatch.setenv("MYLIBRARY_LITERATURE_ROOT", str(archive))
    monkeypatch.setenv("MYLIBRARY_VIDEO_CLIENTS_FILE", str(tmp_path / "clients.json"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", secrets["DEEPSEEK_API_KEY"])
    monkeypatch.setenv("DASHSCOPE_API_KEY", secrets["DASHSCOPE_API_KEY"])
    monkeypatch.setenv("MYLIBRARY_YOUTUBE_COOKIES_FILE", str(cookies))
    monkeypatch.setenv("MYLIBRARY_YOUTUBE_PROXY", proxy)
    for name in (
        "DASHSCOPE_BASE_URL",
        "DASHSCOPE_API_HOST",
        "DASHSCOPE_ASR_MODEL",
        "DASHSCOPE_VISION_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)

    instance = VideoJobs(state)
    return SimpleNamespace(
        jobs=instance,
        root=state,
        home=home,
        archive=archive,
        tmp=tmp_path,
        secrets=secrets,
    )


@pytest.fixture
def error(env):
    from hydrolitagent.video_service.errors import VideoError

    return VideoError


class FakePipeline:
    """Replace the in-process PC pipeline used by the worker."""

    def __init__(self, monkeypatch, *, fail_prepare=None, fail_main=None):
        self.prepare_calls = []
        self.main_calls = []
        self.fail_prepare = fail_prepare
        self.fail_main = fail_main
        self.long_note = LONG_NOTE
        jpeg = io.BytesIO()
        Image.new("RGB", (12, 12)).save(jpeg, format="JPEG")
        self.image_bytes = jpeg.getvalue()

        def stable_meta(bv):
            return {
                "id": bv,
                "title": "测试视频",
                "duration": 8,
                "uploader": "测试作者",
                "webpage_url": online.watch_url(bv),
                "platform": online.platform(bv),
                "chapters": [],
                "description": "",
            }

        def fake_prepare(
            work,
            bv,
            *,
            meta=None,
            log=print,
            max_height=720,
            max_seconds=None,
        ):
            work = Path(work)
            self.prepare_calls.append(
                SimpleNamespace(
                    work=work,
                    bv=bv,
                    meta=meta,
                    max_height=max_height,
                    max_seconds=max_seconds,
                )
            )
            if self.fail_prepare is not None:
                raise self.fail_prepare
            work.mkdir(parents=True, exist_ok=True)
            (work / "media.mp4").write_bytes(b"fake-media-" + bv.encode("utf-8"))
            result = stable_meta(bv)
            (work / "meta.json").write_text(
                json.dumps(result, ensure_ascii=False), encoding="utf-8"
            )
            return result

        def fake_metadata(key):
            return {
                "id": key.removeprefix("youtube-"),
                "title": "测试视频",
                "duration": 8,
            }

        def fake_main(argv):
            argv = [str(x) for x in argv]
            self.main_calls.append(argv)
            if self.fail_main is not None:
                raise self.fail_main
            work = Path(argv[argv.index("--work-dir") + 1])
            work.mkdir(parents=True, exist_ok=True)
            (work / "note.md").write_text(self.long_note, encoding="utf-8")
            (work / "note.html").write_text(
                "<!doctype html><html><body>测试笔记</body></html>",
                encoding="utf-8",
            )
            for name in ("images", "frames"):
                (work / name).mkdir(exist_ok=True)
                (work / name / "f0001.jpg").write_bytes(self.image_bytes)
            (work / "run.json").write_text(
                json.dumps(
                    {"video": "测试视频", "duration": 8, "images": 1},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            return 0

        def inline(root, job, attempt, cancelled):
            key, kind, cached = jobs.execution_spec(root, job, attempt)
            work = root / job / "work"
            work.parent.mkdir(exist_ok=True)
            try:
                return engine.execute(
                    work,
                    key,
                    kind,
                    lambda stage: jobs.record_progress(root, job, attempt, stage),
                    cached=cached,
                )
            except online.SourceError as exc:
                raise VideoError(str(exc)) from None

        monkeypatch.setattr(download, "prepare", fake_prepare)
        monkeypatch.setattr(download, "metadata", fake_metadata)
        monkeypatch.setattr(vn_cli, "main", fake_main)
        monkeypatch.setattr(executor, "execute", inline)


def local_approval(env, job, token, client=CLIENT_A):
    env.jobs.approve(
        client=client, job=job, confirmation=token, via="local", event_id="event-" + job
    )


@pytest.fixture
def pipeline(monkeypatch, env):
    def install(**kwargs):
        return FakePipeline(monkeypatch, **kwargs)

    return install


def video_error(VideoError, method, **kwargs):
    with pytest.raises(VideoError) as caught:
        method(**kwargs)
    code = str(caught.value)
    assert SAFE_CODE.fullmatch(code), f"unsafe error code: {code!r}"
    return code


def submit_video(env, *, client=CLIENT_A, request_id="req-1", url=URL, kind="video"):
    return env.jobs.submit(client=client, request_id=request_id, url=url, kind=kind)


def job_id(result):
    assert isinstance(result, dict), result
    job = result.get("job")
    assert isinstance(job, str) and job, result
    assert "status" in result, result
    return job


def confirmation(env, result, *, client=CLIENT_A):
    job = job_id(result)
    token = result.get("confirmation")
    if not token:
        token = env.jobs.get(client=client, job=job).get("confirmation")
    assert isinstance(token, str) and token, result
    return token


def ready_video(env, pipe, *, client=CLIENT_A, request_id="req-1"):
    submitted = submit_video(env, client=client, request_id=request_id)
    job = job_id(submitted)
    assert submitted["status"] == "needs_consent"
    token = confirmation(env, submitted, client=client)
    local_approval(env, job, token, client)
    authorized = env.jobs.authorize(client=client, job=job, confirmation=token)
    assert authorized["job"] == job and authorized["status"] == "queued"
    assert env.jobs.run_once() is True
    got = env.jobs.get(client=client, job=job)
    assert got["job"] == job and got["status"] == "ready"
    return job


def test_submit_get_and_ownership(env, error):
    submitted = submit_video(env)
    job = job_id(submitted)
    assert submitted["status"] == "needs_consent"
    assert confirmation(env, submitted)

    got = env.jobs.get(client=CLIENT_A, job=job)
    assert got["job"] == job and got["status"] == "needs_consent"
    assert video_error(error, env.jobs.get, client=CLIENT_B, job=job)
    assert video_error(error, env.jobs.get, client=CLIENT_A, job="no-such-job")


def test_submit_is_idempotent_per_client_and_rejects_changed_request(env, error):
    first = submit_video(env, request_id="req-same")
    job = job_id(first)
    assert submit_video(env, request_id="req-same") == first

    other = submit_video(env, client=CLIENT_B, request_id="req-same")
    assert job_id(other) != job and other["status"] == "needs_consent"

    assert video_error(
        error,
        env.jobs.submit,
        client=CLIENT_A,
        request_id="req-same",
        url=B_URL,
        kind="video",
    )
    assert video_error(
        error,
        env.jobs.submit,
        client=CLIENT_A,
        request_id="req-same",
        url=URL,
        kind="download",
    )


def test_submit_accepts_only_supported_public_single_videos(env, error):
    bili = submit_video(env, request_id="bili", url=B_URL)
    assert job_id(bili) and bili["status"] == "needs_consent"

    for url in (
        "",
        "http://youtu.be/X4SyCMN4P8Y",
        "https://example.com/watch?v=X4SyCMN4P8Y",
        "youtube-X4SyCMN4P8Y",
        "https://www.youtube.com/playlist?list=PL000",
        "https://youtu.be/X4SyCMN4P8Y\n",
    ):
        assert video_error(
            error,
            env.jobs.submit,
            client=CLIENT_A,
            request_id="bad-url",
            url=url,
            kind="video",
        )
    for kind in ("audio", "", "Video", "file"):
        assert video_error(
            error,
            env.jobs.submit,
            client=CLIENT_A,
            request_id="bad-kind",
            url=URL,
            kind=kind,
        )


def test_authorize_requires_confirmation_and_queues_once(env, pipeline, error):
    pipe = pipeline()
    submitted = submit_video(env)
    job = job_id(submitted)
    token = confirmation(env, submitted)

    assert env.jobs.run_once() is False
    assert pipe.prepare_calls == [] and pipe.main_calls == []

    assert video_error(
        error,
        env.jobs.authorize,
        client=CLIENT_A,
        job=job,
        confirmation="wrong-token",
    )
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "needs_consent"
    assert pipe.prepare_calls == [] and pipe.main_calls == []

    assert (
        video_error(
            error, env.jobs.authorize, client=CLIENT_A, job=job, confirmation=token
        )
        == "APPROVAL_REQUIRED"
    )
    local_approval(env, job, token)
    first = env.jobs.authorize(client=CLIENT_A, job=job, confirmation=token)
    assert first["job"] == job and first["status"] == "queued"
    second = env.jobs.authorize(client=CLIENT_A, job=job, confirmation=token)
    assert second == first
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "queued"

    assert env.jobs.run_once() is True
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "ready"
    assert len(pipe.prepare_calls) == 1 and len(pipe.main_calls) == 1
    assert env.jobs.run_once() is False


def test_authorize_expires_after_one_hour(env, clock, pipeline, error):
    pipe = pipeline()
    stale = submit_video(env, request_id="stale")
    stale_job = job_id(stale)
    stale_token = confirmation(env, stale)

    clock["now"] += 3601
    assert video_error(
        error,
        env.jobs.authorize,
        client=CLIENT_A,
        job=stale_job,
        confirmation=stale_token,
    )
    assert env.jobs.get(client=CLIENT_A, job=stale_job)["status"] == "needs_consent"

    fresh = submit_video(env, request_id="fresh")
    fresh_job = job_id(fresh)
    fresh_token = confirmation(env, fresh)
    clock["now"] += 3000
    local_approval(env, fresh_job, fresh_token)
    queued = env.jobs.authorize(
        client=CLIENT_A, job=fresh_job, confirmation=fresh_token
    )
    assert queued["job"] == fresh_job and queued["status"] == "queued"

    assert env.jobs.run_once() is True
    assert env.jobs.get(client=CLIENT_A, job=fresh_job)["status"] == "ready"
    assert pipe.prepare_calls and pipe.prepare_calls[0].bv == KEY


def test_relay_approval_expires_is_idempotent_and_event_id_is_single_use(
    env, clock, pipeline, error
):
    pipe = pipeline()
    stale = submit_video(env, request_id="relay-stale")
    stale_job = job_id(stale)
    stale_token = confirmation(env, stale)

    clock["now"] += 3601
    assert video_error(
        error,
        env.jobs.approve,
        client=CLIENT_A,
        job=stale_job,
        confirmation=stale_token,
        event_id="evt-stale",
        via="relay",
    )
    assert env.jobs.get(client=CLIENT_A, job=stale_job)["status"] == "needs_consent"
    assert env.jobs.run_once() is False

    fresh = submit_video(env, request_id="relay-fresh")
    fresh_job = job_id(fresh)
    fresh_token = confirmation(env, fresh)
    assert video_error(
        error,
        env.jobs.approve,
        client=CLIENT_A,
        job=fresh_job,
        confirmation="wrong-token",
        event_id="evt-wrong",
        via="relay",
    )
    assert env.jobs.get(client=CLIENT_A, job=fresh_job)["status"] == "needs_consent"

    clock["now"] += 3000
    first = env.jobs.approve(
        client=CLIENT_A,
        job=fresh_job,
        confirmation=fresh_token,
        event_id="evt-fresh",
        via="relay",
    )
    assert (
        first["job"] == fresh_job
        and first["approved"]
        and first["status"] == "needs_consent"
    )
    second = env.jobs.approve(
        client=CLIENT_A,
        job=fresh_job,
        confirmation=fresh_token,
        event_id="evt-fresh",
        via="relay",
    )
    assert second == first
    assert env.jobs.run_once() is False
    env.jobs.authorize(client=CLIENT_A, job=fresh_job, confirmation=fresh_token)

    assert env.jobs.run_once() is True
    assert env.jobs.get(client=CLIENT_A, job=fresh_job)["status"] == "ready"
    assert env.jobs.run_once() is False

    other = submit_video(env, request_id="relay-other", url=B_URL)
    other_job = job_id(other)
    other_token = confirmation(env, other)
    assert video_error(
        error,
        env.jobs.approve,
        client=CLIENT_A,
        job=other_job,
        confirmation=other_token,
        event_id="evt-fresh",
        via="relay",
    )
    assert env.jobs.get(client=CLIENT_A, job=other_job)["status"] == "needs_consent"
    assert env.jobs.run_once() is False
    assert len(pipe.prepare_calls) == 1


def test_download_kind_is_explicit_and_skips_note_pipeline(env, pipeline):
    pipe = pipeline()
    submitted = submit_video(env, request_id="dl-1", kind="download")
    job = job_id(submitted)
    assert submitted["status"] == "queued"
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "queued"
    assert pipe.prepare_calls == []

    assert env.jobs.run_once() is True
    got = env.jobs.get(client=CLIENT_A, job=job)
    assert got["job"] == job and got["status"] == "ready"
    assert pipe.main_calls == []
    assert len(pipe.prepare_calls) == 1
    call = pipe.prepare_calls[0]
    assert call.bv == KEY and call.max_seconds == online.MAX_DURATION
    assert call.work.resolve().is_relative_to(env.root.resolve())
    assert env.jobs.run_once() is False


def test_video_job_passes_worker_limit_and_runs_cli_once(env, pipeline):
    pipe = pipeline()
    submitted = submit_video(env, request_id="video-1")
    job = job_id(submitted)
    assert submitted["status"] == "needs_consent"
    token = confirmation(env, submitted)

    assert env.jobs.run_once() is False
    assert pipe.prepare_calls == [] and pipe.main_calls == []
    local_approval(env, job, token)
    assert (
        env.jobs.authorize(client=CLIENT_A, job=job, confirmation=token)["status"]
        == "queued"
    )

    assert env.jobs.run_once() is True
    got = env.jobs.get(client=CLIENT_A, job=job)
    assert got["job"] == job and got["status"] == "ready"
    assert len(pipe.prepare_calls) == 1 and len(pipe.main_calls) == 1
    call = pipe.prepare_calls[0]
    assert call.bv == KEY and call.max_seconds == online.MAX_DURATION
    assert call.work.resolve().is_relative_to(env.root.resolve())
    argv = pipe.main_calls[0]
    assert any(token in argv for token in (URL, online.watch_url(KEY), KEY)), argv
    assert env.jobs.run_once() is False


def test_preview_paginates_ready_note_and_rejects_bad_offsets(env, pipeline, error):
    pipe = pipeline()
    job = ready_video(env, pipe)
    assert pipe.prepare_calls and pipe.main_calls

    pages = []
    seen = set()
    offset = 0
    for _ in range(200):
        page = env.jobs.preview(client=CLIENT_A, job=job, offset=offset)
        assert page["job"] == job and "status" in page
        markdown = page["markdown"]
        assert isinstance(markdown, str) and markdown
        pages.append(markdown)
        nxt = page["next"]
        if nxt is None:
            break
        assert type(nxt) is int and offset < nxt < len(pipe.long_note)
        assert nxt not in seen
        seen.add(nxt)
        offset = nxt
    else:
        pytest.fail("preview pagination did not terminate")

    assert "".join(pages) == pipe.long_note
    assert env.jobs.preview(client=CLIENT_A, job=job)["markdown"] == pages[0]

    for bad in (len(pipe.long_note) + 1, -1, "0", None):
        assert video_error(
            error, env.jobs.preview, client=CLIENT_A, job=job, offset=bad
        )

    pending = submit_video(env, url=B_URL, request_id="pending-preview")
    assert video_error(error, env.jobs.preview, client=CLIENT_A, job=job_id(pending))


def test_image_returns_verified_jpeg_and_rejects_bad_indices(env, pipeline, error):
    pipe = pipeline()
    job = ready_video(env, pipe)

    answer = env.jobs.image(client=CLIENT_A, job=job, image=1)
    assert answer["job"] == job and "status" in answer
    assert base64.b64decode(answer["jpeg"], validate=True) == pipe.image_bytes

    for bad in (0, 2, 99, "1", None):
        assert video_error(error, env.jobs.image, client=CLIENT_A, job=job, image=bad)

    pending = submit_video(env, url=B_URL, request_id="pending-image")
    assert video_error(
        error,
        env.jobs.image,
        client=CLIENT_A,
        job=job_id(pending),
        image=1,
    )


def test_clients_cannot_read_or_operate_on_each_others_jobs(env, pipeline, error):
    pipe = pipeline()
    submitted = submit_video(env, client=CLIENT_A, request_id="shared-request")
    job = job_id(submitted)
    token = confirmation(env, submitted, client=CLIENT_A)

    assert video_error(error, env.jobs.get, client=CLIENT_B, job=job)
    assert video_error(
        error,
        env.jobs.authorize,
        client=CLIENT_B,
        job=job,
        confirmation=token,
    )
    assert video_error(
        error,
        env.jobs.approve,
        client=CLIENT_B,
        job=job,
        confirmation=token,
        event_id="b-evt",
        via="relay",
    )
    assert video_error(error, env.jobs.cancel, client=CLIENT_B, job=job)
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "needs_consent"

    local_approval(env, job, token)
    queued = env.jobs.authorize(client=CLIENT_A, job=job, confirmation=token)
    assert queued["status"] == "queued"
    assert env.jobs.run_once() is True
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "ready"

    assert video_error(error, env.jobs.preview, client=CLIENT_B, job=job)
    assert video_error(error, env.jobs.image, client=CLIENT_B, job=job, image=1)
    assert env.jobs.preview(client=CLIENT_A, job=job)["markdown"]
    assert env.jobs.image(client=CLIENT_A, job=job, image=1)["jpeg"]
    assert len(pipe.prepare_calls) == 1 and len(pipe.main_calls) == 1


def test_cancel_queued_job_prevents_execution(env, pipeline):
    pipe = pipeline()
    submitted = submit_video(env)
    job = job_id(submitted)
    token = confirmation(env, submitted)
    local_approval(env, job, token)
    assert (
        env.jobs.authorize(client=CLIENT_A, job=job, confirmation=token)["status"]
        == "queued"
    )

    cancelled = env.jobs.cancel(client=CLIENT_A, job=job)
    assert cancelled["job"] == job and cancelled["status"] == "cancelled"
    assert env.jobs.get(client=CLIENT_A, job=job)["status"] == "cancelled"

    assert env.jobs.run_once() is False
    assert pipe.prepare_calls == [] and pipe.main_calls == []


@pytest.mark.parametrize(
    "stage,code",
    [
        ("prepare", "UNSUPPORTED_DURATION"),
        ("main", "NO_TRANSCRIPT"),
    ],
)
def test_pipeline_failure_marks_job_failed_with_safe_error(env, pipeline, stage, code):
    if stage == "prepare":
        pipe = pipeline(fail_prepare=online.SourceError(code))
    else:
        pipe = pipeline(fail_main=online.SourceError(code))
    submitted = submit_video(env, request_id=f"fail-{stage}")
    job = job_id(submitted)
    token = confirmation(env, submitted)
    local_approval(env, job, token)
    assert (
        env.jobs.authorize(client=CLIENT_A, job=job, confirmation=token)["status"]
        == "queued"
    )

    assert env.jobs.run_once() is True
    got = env.jobs.get(client=CLIENT_A, job=job)
    assert got["job"] == job and got["status"] == "failed"
    blob = json.dumps(got, ensure_ascii=False)
    assert code in blob
    assert "Traceback" not in blob and "SECRET" not in blob
    assert env.jobs.run_once() is False
    if stage == "prepare":
        assert pipe.prepare_calls and pipe.main_calls == []
    else:
        assert pipe.prepare_calls and pipe.main_calls


def test_worker_secrets_are_not_persisted_and_no_archive_or_home_writes(env, pipeline):
    pipe = pipeline()
    ready_video(env, pipe)

    for path in env.root.rglob("*"):
        if not path.is_file():
            continue
        data = path.read_bytes()
        for name, value in env.secrets.items():
            assert value.encode("utf-8") not in data, f"{name} persisted in {path}"

    assert not any(env.archive.iterdir()), list(env.archive.iterdir())
    assert not any(env.home.iterdir()), list(env.home.iterdir())
