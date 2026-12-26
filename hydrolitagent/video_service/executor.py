"""Isolated worker process. Stdin gates startup and signals loss of the parent."""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import contract
from .errors import VideoError

TIMEOUT = 6 * 3600
POLL = 0.5


@contextmanager
def _tree(process):
    if os.name == "nt":
        from ._engine_windows import assigned

        with assigned(process):
            yield
    else:
        try:
            yield
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _budget(directory):
    if shutil.disk_usage(directory).free < 256 * 1024**2:
        raise VideoError("DISK_FULL")
    size = 0
    for path in directory.rglob("*"):
        try:
            size += path.stat().st_size
        except FileNotFoundError:
            continue
        if size > contract.MAX_WORK:
            raise VideoError("WORK_LIMIT")


def _supervise(command, directory, cancelled):
    deadline = time.monotonic() + TIMEOUT
    _budget(directory)
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt",
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        env=dict(os.environ, PYTHON_DOTENV_DISABLED="1", PYTHONUTF8="1"),
    )
    try:
        with _tree(process):
            if cancelled():
                raise VideoError("CANCELLED")
            # No subprocess or platform work can start until assignment succeeds.
            process.stdin.write(b"run\n")
            process.stdin.flush()
            check = time.monotonic() + 5
            while process.poll() is None:
                if cancelled():
                    raise VideoError("CANCELLED")
                if time.monotonic() >= deadline:
                    raise VideoError("WORKER_TIMEOUT")
                if time.monotonic() >= check:
                    _budget(directory)
                    check = time.monotonic() + 5
                time.sleep(POLL)
            _budget(directory)
            return process.returncode
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        process.stdin.close()


def execute(root, job, attempt, cancelled):
    directory = root / job
    directory.mkdir(mode=0o700, exist_ok=True)
    result = directory / "result.json"
    result.unlink(missing_ok=True)
    command = [
        sys.executable,
        "-m",
        "hydrolitagent.video_service.executor",
        str(root),
        job,
        str(attempt),
    ]
    code = _supervise(command, directory, cancelled)
    if not result.is_file() or result.stat().st_size > contract.MAX_ASSET:
        raise VideoError("WORKER_FAILED")
    data = json.loads(result.read_bytes())
    if code or "error" in data:
        raise VideoError(data.get("error", "WORKER_FAILED"))
    return data


def _watch_parent():
    # The worker alone owns the write end. A hard kill also closes it.
    if not os.read(0, 1):
        os.killpg(os.getpgrp(), signal.SIGKILL)


def _child(root, job, attempt):
    if not re.fullmatch(r"[a-f0-9]{32}", job) or not attempt.isdecimal():
        return 1
    if sys.stdin.buffer.readline(4) != b"run\n":
        return 1
    if os.name != "nt":
        if os.getpgrp() != os.getpid():
            return 1
        threading.Thread(target=_watch_parent, daemon=True).start()

    from hydrolitagent.literature.video_notes.online import SourceError

    from . import jobs, pipeline

    directory = Path(root) / job

    def progress(stage):
        jobs.record_progress(directory.parent, job, int(attempt), stage)

    try:
        source, kind, cached, selected = jobs.execution_spec(
            Path(root), job, int(attempt), include_modes=True
        )
        data = pipeline.execute(
            directory / "work", source, kind, progress, cached=cached, selected=selected
        )
    except (VideoError, SourceError) as exc:
        data = {"error": str(VideoError(str(exc)))}
    except (Exception, SystemExit):  # noqa: BLE001 - never persist upstream errors
        data = {"error": "PIPELINE_FAILED"}
    (directory / "result.json").write_text(json.dumps(data), encoding="utf-8")
    return int("error" in data)


if __name__ == "__main__":
    raise SystemExit(_child(*sys.argv[1:]))
