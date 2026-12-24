"""Public links and captions only in the gateway. Never forward URLs, cookies or model keys."""

import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from hydrolitagent.literature.video_notes import online
from scripts.hermes_video_preflight import Problem

WHEEL_URL = "https://files.pythonhosted.org/packages/7f/3d/16ea7d5638cf585991f2c5705e8083688dde633d32d0871f2404e0f4d827/yt_dlp-2026.10.26-py3-none-any.whl"
WHEEL_SHA = "a05c5b5d8562f7e8a62f5334348b406af4930d56d3a65f8021d14af0e22339ae"


def identify(raw, *, allow_redirect=True):
    if not isinstance(raw, str) or len(raw) > 2048:
        raise Problem("INVALID_LINK")
    short = re.fullmatch(r"https://b23\.tv/[A-Za-z0-9]{3,24}/?(?:\?[^\s]*)?", raw)
    if short and allow_redirect:
        conn = http.client.HTTPSConnection("b23.tv", timeout=10)
        try:
            conn.request("GET", urlsplit(raw).path)
            response = conn.getresponse()
            if response.status not in (301, 302, 303, 307, 308):
                raise Problem("INVALID_LINK")
            raw = response.getheader("Location", "")
        finally:
            conn.close()
    try:
        key = online.identify(raw)
        if short and not (raw.startswith("https://") and online.BV.fullmatch(key)):
            raise Problem("INVALID_LINK")
        return key
    except online.SourceError as exc:
        raise Problem(str(exc)) from None


def command(args, error, timeout):
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in (
            "PATH",
            "HOME",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "TMPDIR",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "LANG",
            "SSL_CERT_FILE",
        )
    }
    if os.getenv("HERMES_HOME"):
        env["HOME"] = str(Path(os.environ["HERMES_HOME"]) / "mylibrary-video")
    try:
        return subprocess.run(
            args,
            env=env,
            timeout=timeout,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise Problem(error) from None


def ytdlp(bv):
    wheel = Path(sys.argv[0]).resolve().parent / "yt_dlp.whl"
    if (
        wheel.is_symlink()
        or not wheel.is_file()
        or hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL_SHA
    ):
        raise Problem("DOWNLOADER_MISSING")
    return command(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import sys;sys.path.insert(0,sys.argv.pop(1));import yt_dlp;yt_dlp.main()",
            str(wheel),
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-cache-dir",
            "--no-playlist",
            "--socket-timeout",
            "20",
            "--retries",
            "2",
            "--no-warnings",
            *online.metadata_args(bv),
            online.watch_url(bv),
        ],
        "YOUTUBE_UNAVAILABLE"
        if online.YOUTUBE.fullmatch(bv)
        else "BILIBILI_UNAVAILABLE",
        120 if online.YOUTUBE.fullmatch(bv) else 600,
    )


def metadata(bv):
    try:
        return json.loads(ytdlp(bv))
    except ValueError:
        raise Problem("INVALID_METADATA") from None


def validate(cues, duration):
    try:
        return online.validate(cues, duration)
    except online.SourceError as exc:
        raise Problem(str(exc)) from None


def collect(bv, *, frames=False, transcribe=False, subtitles=None, title=None):
    if frames or transcribe:
        raise Problem("LOCAL_PROCESSING_DISABLED")
    try:
        return online.capture(bv, metadata, title=title, subtitles=subtitles)
    except online.SourceError as exc:
        raise Problem(str(exc)) from None
