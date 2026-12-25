"""Exclusive Linux job supervisor. Keep its entire process group in a limited cgroup."""

import contextlib
import errno
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from hydrolitagent.daoyuan.contract import MIB, VERSION
from scripts.hermes_video_preflight import Problem

from . import node, pipeline

TIMEOUT = 4 * 3600
MAX_DISK = 8 * 1024 * MIB


def environment(root, spec):
    env = dict(
        PATH=os.environ["PATH"],
        HOME=str(root),
        TMPDIR=str(root),
        PYTHONPATH=str(Path(__file__).resolve().parents[3]),
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        PYTHON_DOTENV_DISABLED="1",
        MYLIBRARY_DEDICATED_NODE="1",
        PYTHONUTF8="1",
        HF_HUB_OFFLINE="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
    )
    if spec["kind"] != "brief":
        for key in ("DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL", "DEEPSEEK_API_KEY"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def limits():
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (4 * 1024 * MIB, 4 * 1024 * MIB))
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 * MIB, 4 * 1024 * MIB))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def heartbeat(service, *, force=False):
    file = service.root / "heartbeat.json"
    if not force and file.exists() and abs(time.time() - file.stat().st_mtime) < 10:
        return
    status = dict(
        status="online", version=VERSION, endpoints_called=False, video_configured=True
    )
    try:
        if os.getenv("MYLIBRARY_SMOKE") == "true":
            raise Problem("SMOKE_ONLY")
        pipeline.preflight()
    except Problem as exc:
        status.update(video_configured=False, reason=str(exc))
    pipeline.dump(file, status)


def guard(service, job, start):
    heartbeat(service)
    if time.monotonic() - start >= TIMEOUT:
        raise Problem("NODE_TIMEOUT")
    if service.stopping(job):
        raise Problem("CANCELLED")
    folder = service.root / job
    if (
        node.free_space(service.root) < 512 * MIB
        or node.used_bytes(folder) > MAX_DISK
    ):
        raise Problem("NODE_LOW_SPACE")


def run_one(service):
    pipeline.assert_node()
    task = service.claim()
    if not task:
        return False
    job, spec = task
    root = service.root / job
    start = time.monotonic()
    error = root / "error"
    try:
        guard(service, job, start)
        for name in ("stage", "error", "manifest.json", "timings.json"):
            (root / name).unlink(missing_ok=True)
        # The supervisor is single-threaded. Do not inherit the API token, gateway
        # environment, cwd, console logs or a shell. Kill descendants as a unit.
        with (root / "request").open("w+b") as request:
            request.write(json.dumps(spec).encode())
            request.seek(0)
            with subprocess.Popen(
                [sys.executable, "-P", "-m", "hydrolitagent.daoyuan.worker.pipeline"],
                stdin=request,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=root,
                env=environment(root, spec),
                start_new_session=True,
                preexec_fn=limits,
            ) as child:
                try:
                    while child.poll() is None:
                        guard(service, job, start)
                        with contextlib.suppress(subprocess.TimeoutExpired):
                            child.wait(1)
                finally:
                    if child.poll() is None:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(child.pid, signal.SIGKILL)
        if child.returncode or not (root / "manifest.json").is_file():
            reason = error.read_text("ascii") if error.is_file() else ""
            if not re.fullmatch("[A-Z_]{2,64}", reason):
                reason = "PC_RUN_FAILED"
            raise Problem(reason)
        service.finish(job, "ready")
        # Keep only the validated result, never remove a gateway/Drive original.
        for folder in ("work", "staging", "runtime"):
            shutil.rmtree(root / folder, ignore_errors=True)
        for path in root.glob("input.*"):
            path.unlink(missing_ok=True)
    except (OSError, Problem) as exc:
        if isinstance(exc, Problem):
            reason = str(exc)
        elif exc.errno == errno.ENOSPC:
            reason = "NODE_LOW_SPACE"
        else:
            reason = "NODE_IO_FAILED"
        service.finish(
            job, "failed", reason
        )
    return True


def main():
    pipeline.assert_node()
    import fcntl

    os.umask(0o077)
    if sys.argv[1:] == ["doctor"]:
        if os.getenv("MYLIBRARY_SMOKE") == "true":
            raise Problem("SMOKE_ONLY")
        pipeline.preflight()
        print('{"ok":true,"endpoints_called":false}')
        return
    service = node.Service(Path(os.environ["MYLIBRARY_JOBS"]), secrets.token_hex(32))
    with (service.root / "runner.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        service.recover()
        heartbeat(service, force=True)
        while True:
            heartbeat(service)
            service.expire()
            if not run_one(service):
                time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except Problem as exc:
        print(json.dumps(dict(ok=False, error=str(exc))))
        sys.exit(2)
