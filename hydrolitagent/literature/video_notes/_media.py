"""Local verification and bounded recovery for a missing platform duration."""

from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

from . import _youtube
from .online import SourceError

TRIAL_BYTES = 2 * 1024**3
RESERVE_BYTES = 1024**3
TRIAL_SECONDS = 30 * 60


def probe_media(path: Path) -> float:
    """Require playable A/V streams and a positive measured container duration."""
    try:
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-show_entries",
                "format=duration:stream=codec_type:stream_disposition=attached_pic",
                "-of",
                "json",
                str(path.absolute()),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=True,
            env=_youtube.child_env(),
        )
        info = json.loads(result.stdout)
        raw_duration = info["format"]["duration"]
        if type(raw_duration) not in (str, float, int) or getattr(result, "stderr", ""):
            raise ValueError
        duration = float(raw_duration)
        streams = {
            stream["codec_type"]
            for stream in info["streams"]
            if not stream.get("disposition", {}).get("attached_pic")
        }
        if not 0 < duration < math.inf or not {"audio", "video"} <= streams:
            raise ValueError
        return duration
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
    ):
        raise SourceError("MEDIA_INVALID") from None


def check_budget(folder: Path, started: float) -> None:
    if time.monotonic() - started >= TRIAL_SECONDS:
        raise SourceError("DOWNLOAD_TIMEOUT")
    if shutil.disk_usage(folder).free < RESERVE_BYTES:
        raise SourceError("DOWNLOAD_SIZE_EXCEEDED")
    total = 0
    # Include partial files, separate tracks and intermediates during merging.
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:
            continue  # A fragment was merged or renamed during the scan.
        if total > TRIAL_BYTES:
            raise SourceError("DOWNLOAD_SIZE_EXCEEDED")


def _terminate_tree(process: subprocess.Popen) -> None:
    # A merge can still be writing even after the parent downloader is killed.
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                check=False,
                timeout=5,
                capture_output=True,
                env=_youtube.child_env(),
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if process.poll() is None:
        process.kill()
    process.wait()


def trial_download(
    command: list[str], folder: Path, config: str | None
) -> subprocess.CompletedProcess:
    started = time.monotonic()
    check_budget(folder, started)
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_youtube.child_env(),
        start_new_session=os.name != "nt",
    ) as process:
        try:
            while True:
                try:
                    stdout, stderr = process.communicate(input=config, timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    config = None  # communicate resumes without resending stdin.
                    check_budget(folder, started)
        finally:
            if process.poll() is None:
                _terminate_tree(process)
        check_budget(folder, started)
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
