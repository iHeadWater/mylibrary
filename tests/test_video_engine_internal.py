"""Offline queue, process tree and PC integration tests."""

import base64
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from PIL import Image

from hydrolitagent.literature import video_notes
from hydrolitagent.literature.video_notes import download
from hydrolitagent.video_service import (
    approval,
    contract,
    executor,
    jobs,
    pipeline,
    preview,
)
from hydrolitagent.video_service.errors import VideoError

URL = "https://youtu.be/X4SyCMN4P8Y"
KEY = "youtube-X4SyCMN4P8Y"
CALLER = {"client": "owner", "request_id": "m1", "url": URL}


@pytest.fixture
def service(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected worker, network or PC model call")

    monkeypatch.setattr(download, "metadata", unexpected)
    monkeypatch.setattr(download, "prepare", unexpected)
    monkeypatch.setattr(pipeline, "_run_pc", unexpected)
    monkeypatch.setattr(executor, "execute", unexpected)
    return jobs.VideoJobs(tmp_path)


def grant(info):
    return {"client": "owner", "job": info["job"], "confirmation": info["confirmation"]}


def queue(service):
    submitted = service.submit(**CALLER)
    token = grant(submitted)
    service.approve(**token, event_id="e1", via="local")
    return service.authorize(**token), token


def test_identity_consent_and_replays(service):
    data = service.submit(**CALLER)
    assert data["status"] == "needs_consent"
    assert data == service.submit(**CALLER)
    assert data == service.submit(**dict(CALLER, request_id="alias", url=data["url"]))
    with pytest.raises(VideoError, match="JOB_CONFLICT"):
        service.submit(**dict(CALLER, request_id="alias", kind="download"))
    with pytest.raises(VideoError, match="INVALID_LINK"):
        service.submit(**dict(CALLER, url="file:///tmp/example"))
    token = grant(data)
    with pytest.raises(VideoError, match="APPROVAL_REQUIRED"):
        service.authorize(**token)
    with pytest.raises(VideoError, match="JOB_NOT_FOUND"):
        service.get(client="other", job=data["job"])
    with pytest.raises(VideoError, match="JOB_NOT_FOUND"):
        service.cancel(client="other", job=data["job"])
    second = service.submit(**dict(CALLER, client="other"))
    assert second["job"] != data["job"]
    with pytest.raises(VideoError, match="INVALID_CONFIRMATION"):
        service.approve(
            **dict(token, client="other", job=second["job"]), via="relay", event_id="e"
        )
    args = dict(token, via="relay", event_id="e")
    approved = service.approve(**args)
    assert approved["approved"] and approved == service.approve(**args)
    assert not service.run_once()
    with pytest.raises(VideoError, match="EVENT_CONFLICT"):
        service.approve(**dict(args, via="local"))
    queued = service.authorize(**token)
    assert queued["status"] == "queued"
    assert queued == service.approve(**args) == service.authorize(**token)
    assert service.cancel(client="owner", job=data["job"])["status"] == "cancelled"
    assert service.authorize(**token)["status"] == "cancelled"
    assert not service.run_once()


def test_expiry_before_authorize_and_before_claim(service, monkeypatch):
    now = 10000
    monkeypatch.setattr(approval.time, "time", lambda: now)
    info = service.submit(**CALLER)
    service.approve(**grant(info), event_id="e1", via="relay")
    now += 3601
    with pytest.raises(VideoError):
        service.authorize(**grant(info))
    renewed = service.get(client="owner", job=info["job"])
    assert renewed["confirmation"] != info["confirmation"]
    service.approve(**grant(renewed), event_id="e2", via="relay")
    service.authorize(**grant(renewed))
    now += 3601
    assert service.run_once()
    assert service.get(client="owner", job=info["job"])["error"] == "APPROVAL_EXPIRED"


def test_failure_retry_requires_distinct_approval(service, monkeypatch):
    queued, original = queue(service)
    calls = []

    def fail(root, job, attempt, *_):
        calls.append(attempt)
        jobs.record_progress(root, job, attempt, "body")
        raise RuntimeError("sensitive diagnostic from C:/private")

    monkeypatch.setattr(executor, "execute", fail)
    assert service.run_once()
    service = jobs.VideoJobs(service.root)
    failed = service.get(client="owner", job=queued["job"])
    assert failed["error"] == "WORKER_FAILED" and failed["stage"] == "body"
    assert "sensitive" not in str(failed)
    assert failed["confirmation"] != original["confirmation"]
    assert service.authorize(**original) == failed
    assert service.approve(**original, event_id="e1", via="local") == failed
    assert not service.run_once()
    with pytest.raises(VideoError, match="EVENT_CONFLICT"):
        service.approve(**grant(failed), event_id="e1", via="local")
    service.approve(**grant(failed), event_id="e2", via="local")
    service.authorize(**grant(failed))
    assert service.run_once()
    assert calls == [1, 2]


def test_interrupted_job_never_auto_bills(service, monkeypatch):
    queued, _ = queue(service)

    def interrupt(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(executor, "execute", interrupt)
    with pytest.raises(KeyboardInterrupt):
        service.run_once()
    assert not jobs.VideoJobs(service.root).run_once()
    status = service.get(client="owner", job=queued["job"])
    assert status["error"] == "INTERRUPTED"
    assert status["attempt"] == 2 and not status["approved"]


def test_exclusive_consumer_and_cancel_race(service, monkeypatch):
    data = service.submit(**CALLER, kind="download")
    started = Event()
    stop = Event()

    def run(root, job, attempt, cancelled):
        started.set()
        assert stop.wait(5) and cancelled()
        return {"public": {}}

    monkeypatch.setattr(executor, "execute", run)
    other = jobs.VideoJobs(service.root)
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(service.run_once)
        assert started.wait(5)
        try:
            assert not other.run_once()
            assert other.get(client="owner", job=data["job"])["status"] == "running"
            other.cancel(client="owner", job=data["job"])
        finally:
            stop.set()
        assert future.result()
    assert service.get(client="owner", job=data["job"])["status"] == "cancelled"


def fake_download(monkeypatch, duration=120, captions=True):
    raw = {"id": KEY[8:], "title": "Title", "duration": duration, "url": "secret"}
    if captions:
        raw["subtitles"] = {
            "en": [{"data": "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello world!\n"}]
        }

    def prepare(work, key, *, meta, log, max_seconds):
        assert key == KEY and max_seconds == 7200 and "secret" not in str(meta)
        (work / "meta.json").write_text(json.dumps(meta), encoding="utf8")
        (work / "media.mp4").write_bytes(b"fake")
        return meta

    monkeypatch.setattr(download, "metadata", lambda key: raw)
    monkeypatch.setattr(download, "prepare", prepare)

    def inline(root, job, attempt, cancelled):
        source, kind, cached = jobs.execution_spec(root, job, attempt)
        directory = root / job
        directory.mkdir(exist_ok=True)
        return pipeline.execute(
            directory / "work",
            source,
            kind,
            lambda stage: jobs.record_progress(root, job, attempt, stage),
            cached=cached,
        )

    monkeypatch.setattr(executor, "execute", inline)


@pytest.mark.parametrize(
    "duration,code",
    [(v, "METADATA_DURATION_UNKNOWN") for v in (None, True, 0, float("nan"), "42")]
    + [(v, "UNSUPPORTED_DURATION") for v in (4, 7200.01)],
)
def test_duration_blocks_download(service, monkeypatch, duration, code):
    fake_download(monkeypatch, duration)
    info = service.submit(**CALLER, kind="download")
    assert service.run_once()
    assert service.get(client="owner", job=info["job"])["error"] == code
    assert not list(service.root.rglob("media.mp4"))


def test_download_only(service, monkeypatch):
    fake_download(monkeypatch, 7200)
    info = service.submit(**CALLER, kind="download")
    assert info["status"] == "queued" and not info["may_incur_cost"]
    assert service.run_once()
    ready = service.get(client="owner", job=info["job"])
    assert ready["filename"] == "media.mp4" and ready["bytes"] == 4
    assert str(service.root) not in str(ready) and "secret" not in str(ready)
    with pytest.raises(VideoError, match="NOT_READY"):
        service.preview(client="owner", job=info["job"])


@pytest.mark.parametrize("same_owner", [True, False])
def test_reuse_only_owned_download_and_check_measured_duration(
    service, monkeypatch, same_owner
):
    fake_download(monkeypatch)
    download_request = dict(CALLER, request_id="download", kind="download")
    if not same_owner:
        download_request["client"] = "other"
    service.submit(**download_request)
    assert service.run_once()
    info, _ = queue(service)

    def prepare(work, key, *, meta, log, max_seconds):
        assert (work / "media.mp4").exists() == same_owner
        assert max_seconds == 7200
        return dict(meta, duration=7201)

    monkeypatch.setattr(download, "prepare", prepare)
    assert service.run_once()
    status = service.get(client="owner", job=info["job"])
    assert status["error"] == "UNSUPPORTED_DURATION"


def test_child_rejects_job_without_live_claim(tmp_path):
    service = jobs.VideoJobs(tmp_path)
    job = service.submit(**CALLER)["job"]
    with pytest.raises(VideoError, match="CANCELLED"):
        executor.execute(service.root, job, 1, lambda: False)


def test_state_root_defaults_to_cli_location(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("MYLIBRARY_VIDEO_STATE", raising=False)
    assert contract.state_root() == tmp_path / ".mylibrary" / "video"
    assert not contract.state_root().exists()
    monkeypatch.setenv("MYLIBRARY_VIDEO_STATE", str(tmp_path / "private"))
    assert contract.state_root() == (tmp_path / "private").resolve()


def test_progress_drops_diagnostics():
    stages = []
    log = pipeline._Progress(stages.append)
    for message in ["[3] secret", "diagnostic", "[5] text", "[4] text", "[6] text"]:
        log.write(message)
    assert stages == ["correction", "body", "vision"]


@pytest.mark.parametrize(
    "message",
    [
        "[cloud] 视觉调用失败，后续回退本地：private",
        "[2] 云端转写失败，回退本地：private",
        "[cloud] 未配置或不可用，使用本地 faster-whisper + DeepSeek",
        "[cloud] --cloud off，使用本地 faster-whisper + DeepSeek",
    ],
)
def test_service_stops_before_pc_fallback(tmp_path, monkeypatch, message):
    def main(args):
        print(message, flush=True)
        pytest.fail("local fallback was reached")

    monkeypatch.setattr(
        video_notes, "__main__", SimpleNamespace(main=main), raising=False
    )
    with pytest.raises(VideoError, match="^CLOUD_FALLBACK_BLOCKED$"):
        pipeline._run_pc(tmp_path, KEY, lambda _: None)


@pytest.mark.parametrize(
    ("diagnostic", "code"),
    [
        (
            "--cloud on 需要 DASHSCOPE_BASE_URL / DASHSCOPE_API_KEY，且端点可访问",
            "CLOUD_UNAVAILABLE",
        ),
        ("other private diagnostic", "PC_RUN_FAILED"),
    ],
)
def test_service_maps_pc_exit_to_safe_code(tmp_path, monkeypatch, diagnostic, code):
    def main(args):
        raise SystemExit(diagnostic)

    monkeypatch.setattr(
        video_notes, "__main__", SimpleNamespace(main=main), raising=False
    )
    with pytest.raises(VideoError) as error:
        pipeline._run_pc(tmp_path, KEY, lambda _: None)
    assert str(error.value) == code


def test_pc_entrypoint_isolated_to_work_directory(tmp_path, monkeypatch):
    calls, stages = [], []

    def main(args):
        calls.append(args)
        print("[7] layout")
        return 0

    monkeypatch.setattr(
        video_notes, "__main__", SimpleNamespace(main=main), raising=False
    )
    pipeline._run_pc(tmp_path, KEY, stages.append)
    assert calls == [
        [
            "run",
            "https://www.youtube.com/watch?v=X4SyCMN4P8Y",
            "--work-dir",
            str(tmp_path),
            "--cloud",
            "on",
        ]
    ]
    assert stages == ["layout"]


def test_worker_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(executor, "TIMEOUT", 0)
    with pytest.raises(VideoError, match="WORKER_TIMEOUT"):
        executor._supervise(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            tmp_path,
            lambda: False,
        )


def test_capacity_recovers_after_consent_expires(service, monkeypatch):
    monkeypatch.setattr(contract, "MAX_PENDING", 1)
    now = 0
    monkeypatch.setattr(approval.time, "time", lambda: now)
    service.submit(**CALLER)
    other = dict(CALLER, client="other", kind="download")
    with pytest.raises(VideoError, match="QUEUE_FULL"):
        service.submit(**other)
    now = 3601
    assert service.submit(**other)["status"] == "queued"
    with pytest.raises(VideoError, match="QUEUE_FULL"):
        queue(service)


@pytest.mark.parametrize("captions", [True, False])
def test_draft_pagination_and_images(service, monkeypatch, captions):
    fake_download(monkeypatch, captions=captions)
    note = "测试" * contract.PAGE + "![[images/f0002.jpg]]\n## 全文整理\nComplete"

    def pc(work, key, progress):
        assert (work / "transcript.json").exists() == captions
        (work / "images").mkdir()
        Image.new("RGB", (5, 5)).save(work / "images/f0002.jpg")
        (work / "note.md").write_bytes(note.encode())
        (work / "note.html").write_bytes(b"<html></html>")

    monkeypatch.setattr(pipeline, "_run_pc", pc)
    info, _ = queue(service)
    assert service.run_once()
    owner = {"client": "owner", "job": info["job"]}
    assert service.get(**owner)["status"] == "ready"
    with pytest.raises(VideoError):
        service.preview(**owner, offset=True)
    with pytest.raises(VideoError):
        service.image(**owner, image=0)
    with pytest.raises(VideoError):
        service.image(**dict(owner, client="other"), image=1)
    offset, recovered = 0, ""
    while offset is not None:
        page = service.preview(**owner, offset=offset)
        recovered += page["markdown"]
        offset = page["next"]
    assert recovered == note
    data = service.image(**owner, image=1)
    assert base64.b64decode(data["jpeg"]).startswith(b"\xff\xd8")
    work = service.root / info["job"] / "work"
    (work / data["name"]).write_bytes(b"not a JPEG")
    with pytest.raises(VideoError, match="INVALID_ARTIFACT"):
        service.image(**owner, image=1)
    with pytest.raises(VideoError, match="INVALID_IMAGE"):
        preview.verify(work)


def test_process_tree_cancellation(tmp_path, monkeypatch):
    # The grandchild would write a marker if it survived the cancellation.
    started, marker = tmp_path / "started", tmp_path / "marker"
    child = (
        f"from pathlib import Path; import time; Path({str(started)!r}).touch(); "
        f"time.sleep(0.7); Path({str(marker)!r}).touch()"
    )
    parent = (
        "import subprocess,sys,time; sys.stdin.readline(); "
        f"subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(10)"
    )
    monkeypatch.setattr(executor, "POLL", 0.03)
    monkeypatch.setattr(executor, "TIMEOUT", 5)
    with pytest.raises(VideoError, match="CANCELLED"):
        executor._supervise([sys.executable, "-c", parent], tmp_path, started.exists)
    time.sleep(0.9)
    assert started.exists() and not marker.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object lifetime")
def test_windows_supervisor_death_stops_child_and_grandchild(tmp_path):
    import _winapi

    # Neither descendant watches stdin after startup. Only the Job Object can
    # stop them early when the supervisor dies without running its finally.
    ready = tmp_path / "ready"
    grandchild = (
        "import os, time; from pathlib import Path; "
        f"path = Path({str(ready)!r}); tmp = path.with_suffix('.tmp'); "
        "tmp.write_text(f'{os.getppid()} {os.getpid()}'); tmp.replace(path); "
        "time.sleep(20)"
    )
    child = (
        "import subprocess, sys, time; "
        "sys.stdin.readline().strip() == 'run' or sys.exit(1); "
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]); time.sleep(20)"
    )
    supervisor = (
        "import sys; from pathlib import Path; "
        "from hydrolitagent.video_service.executor import _supervise; "
        f"_supervise([sys.executable, '-c', {child!r}], Path({str(tmp_path)!r}), lambda: False)"
    )
    # Target the interpreter that owns the job handle, bypassing venv launchers.
    worker = subprocess.Popen(
        [sys._base_executable, "-c", supervisor],
        cwd=Path(__file__).resolve().parents[1],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    handles = []
    try:
        deadline = time.monotonic() + 8
        while not ready.exists():
            assert worker.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
        child_pid, grandchild_pid = map(int, ready.read_text().split())
        access = _winapi.SYNCHRONIZE | 0x0001  # PROCESS_TERMINATE for cleanup
        for pid in (child_pid, grandchild_pid):
            handle = _winapi.OpenProcess(access, False, pid)
            handles.append(handle)
            assert _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
        worker.kill()
        worker.wait(timeout=3)
        for handle in handles:
            assert _winapi.WaitForSingleObject(handle, 3000) == _winapi.WAIT_OBJECT_0
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=3)
        for handle in handles:
            try:
                if _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT:
                    _winapi.TerminateProcess(handle, 1)
                    _winapi.WaitForSingleObject(handle, 2000)
            finally:
                _winapi.CloseHandle(handle)
