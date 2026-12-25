"""Native launch only. Concurrent stdio hosts share one active queue consumer."""

import os
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager


def _watch_parent():
    # The launcher owns the only write end. EOF also covers a killed MCP host.
    if not os.read(0, 1):
        os.kill(os.getpid(), signal.SIGTERM)


@contextmanager
def managed_worker(external):
    process = None
    if not external:
        env = dict(os.environ, PYTHON_DOTENV_DISABLED="1")
        env.pop("MYLIBRARY_VIDEO_CLIENTS_FILE", None)
        process = subprocess.Popen(
            [sys.executable, "-m", "hydrolitagent.video_service._api_worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        del env
    # Metadata subprocesses and the API must not inherit worker credentials.
    for key in (
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "DASHSCOPE_API_KEY",
        "MYLIBRARY_YOUTUBE_COOKIES_FILE",
        "MYLIBRARY_YOUTUBE_PROXY",
    ):
        os.environ.pop(key, None)
    try:
        yield
    finally:
        if process is not None:
            process.stdin.close()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    from .worker import main

    # VideoJobs.run_once holds a per-root SQLite lock across all processes.
    threading.Thread(target=_watch_parent, daemon=True).start()
    raise SystemExit(main())
