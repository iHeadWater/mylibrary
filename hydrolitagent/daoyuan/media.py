"""Public Bilibili videos only. Never forward URLs, cookies or model keys."""

import base64
import hashlib
import http.client
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from hydrolitagent.literature.video_notes import subs
from scripts.hermes_video_preflight import Problem

WHEEL_URL = "https://files.pythonhosted.org/packages/7f/3d/16ea7d5638cf585991f2c5705e8083688dde633d32d0871f2404e0f4d827/yt_dlp-2026.10.26-py3-none-any.whl"
WHEEL_SHA = "a05c5b5d8562f7e8a62f5334348b406af4930d56d3a65f8021d14af0e22339ae"
MAX_DURATION = 7200


def identify(raw):
    if not isinstance(raw, str) or len(raw) > 2048:
        raise Problem("INVALID_LINK")
    if re.fullmatch(r"BV[A-Za-z0-9]{10}", raw):
        return raw
    if re.fullmatch(r"https://b23\.tv/[A-Za-z0-9]{3,24}/?(?:\?[^\s]*)?", raw):
        conn = http.client.HTTPSConnection("b23.tv", timeout=10)
        try:
            conn.request("GET", urlsplit(raw).path)
            response = conn.getresponse()
            if response.status not in (301, 302, 303, 307, 308):
                raise Problem("INVALID_LINK")
            raw = response.getheader("Location", "")
        finally:
            conn.close()
    url = urlsplit(raw)
    match = re.fullmatch(r"/video/(BV[A-Za-z0-9]{10})/?", url.path)
    if not (
        match
        and url.scheme == "https"
        and url.netloc in ("www.bilibili.com", "m.bilibili.com", "bilibili.com")
        and parse_qs(url.query, keep_blank_values=True).get("p", ["1"]) == ["1"]
    ):
        raise Problem("INVALID_LINK")
    return match[1]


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


def ytdlp(bv, *args):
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
            *args,
            "https://www.bilibili.com/video/" + bv + "/",
        ],
        "BILIBILI_UNAVAILABLE",
        600,
    )


def metadata(bv):
    return json.loads(ytdlp(bv, "--simulate", "--write-subs", "--dump-single-json"))


def download(bv, video, frames):
    fmt = (
        "bv[ext=mp4][height<=720]+ba[ext=m4a]/b[ext=mp4]"
        if frames
        else "ba[ext=m4a]/b[ext=mp4]"
    )
    ytdlp(
        bv,
        "--max-filesize",
        "512M",
        "--no-progress",
        "--merge-output-format",
        "mp4",
        "-f",
        fmt,
        "-o",
        str(video),
    )
    if not video.is_file() or video.stat().st_size > 512 * 1024 * 1024:
        raise Problem("MEDIA_MISSING")


def ffmpeg(clip, *args, seek=None):
    return command(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-f",
            "mov",
            *(["-ss", str(seek)] if seek is not None else []),
            "-i",
            str(clip),
            *args,
        ],
        "MEDIA_INVALID",
        180,
    )


def extract(clip, duration):
    frames = []
    for second in sorted({int(duration * i / 8) for i in (1, 3, 5, 7)}):
        jpeg = ffmpeg(
            clip,
            "-frames:v",
            "1",
            "-vf",
            "scale=720:-2",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-",
            seek=second,
        )
        if jpeg.startswith(b"\xff\xd8") and len(jpeg) <= 1024 * 1024:
            frames.append(
                dict(
                    second=second,
                    name=f"frame-{second}.jpg",
                    data=base64.b64encode(jpeg).decode(),
                )
            )
    if not frames:
        raise Problem("NO_FRAMES")
    return frames


# Run explicitly requested local ASR in an isolated environment, never via
# Hermes' filtered model credentials. No audio is sent to a model endpoint.
ASR = """import sys, json, numpy as np
from faster_whisper import WhisperModel
audio=np.fromfile(sys.argv[1],dtype=np.float32)
model=WhisperModel('small',device='cpu',compute_type='int8')
segments,_=model.transcribe(audio,language='zh',vad_filter=True,condition_on_previous_text=False)
print(json.dumps([dict(start=s.start,end=s.end,text=s.text.strip()) for s in segments if s.text.strip()]))
"""


def transcript(clip):
    pcm = clip.with_suffix(".pcm")
    ffmpeg(
        clip,
        "-t",
        str(MAX_DURATION),
        "-vn",
        "-f",
        "f32le",
        "-ac",
        "1",
        "-ar",
        "16000",
        str(pcm),
    )
    if not shutil.which("uv"):
        raise Problem("LOCAL_ASR_NEEDS_UV")
    return json.loads(
        command(
            [
                "uv",
                "run",
                "--no-config",
                "--no-project",
                "--no-env-file",
                "--isolated",
                "--python",
                sys.executable,
                "--with",
                "faster-whisper==1.2.1",
                "--with",
                "numpy",
                "python",
                "-I",
                "-c",
                ASR,
                str(pcm),
            ],
            "LOCAL_ASR_FAILED",
            3600,
        )
    )


def validate(cues, duration):
    if (
        not cues
        or len(cues) > 6000
        or not math.isfinite(duration)
        or not 0 < duration <= MAX_DURATION
    ):
        raise Problem("NO_TRANSCRIPT")
    previous = 0
    for row in cues:
        if not (
            previous <= row["start"] < row["end"] <= duration + 3
            and row["text"].strip()
            and len(row["text"]) <= 5500
        ):
            raise Problem("NO_TRANSCRIPT")
        previous = row["start"]
    if sum(len(c["text"]) for c in cues) < 10:
        raise Problem("NO_TRANSCRIPT")
    return cues


def collect(bv, *, frames=False, transcribe=False, subtitles=None, title=None):
    if subtitles is not None:
        if (
            not isinstance(subtitles, str)
            or len(subtitles) > 500000
            or not isinstance(title, str)
            or not title.strip()
        ):
            raise Problem("NO_TRANSCRIPT")
        cues = subs.parse_vtt(subtitles)
        duration = max((c["end"] for c in cues), default=0)
        return dict(
            id=bv,
            title=title,
            author="",
            origin="提供的字幕",
            duration=duration,
            cues=validate(cues, duration),
            frames=[],
        )
    meta = metadata(bv)
    if meta.get("id") != bv or meta.get("_type") in ("playlist", "multi_video"):
        raise Problem("MULTIPART_OR_WRONG_VIDEO")
    duration = meta.get("duration")
    if type(duration) not in (float, int) or not 0 < duration <= MAX_DURATION:
        raise Problem("UNSUPPORTED_DURATION")
    cues = []
    tracks = meta.get("subtitles") or {}
    for lang in sorted(tracks, key=lambda k: not k.lower().startswith(("zh", "ai-zh"))):
        if lang == "danmaku":
            continue
        for track in tracks[lang]:
            if track.get("data"):
                cues = subs.parse_srt(track["data"])
                if cues:
                    break
        if cues:
            break
    origin = "平台字幕"
    if not cues and not transcribe:
        raise Problem("NO_TRANSCRIPT")
    shots = []
    if not cues or frames:
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.mp4"
            download(bv, clip, frames)
            if not cues:
                cues = transcript(clip)
                origin = "本地语音转写"
            if frames:
                shots = extract(clip, duration)
    return dict(
        id=bv,
        title=meta["title"],
        author=meta.get("uploader") or "",
        origin=origin,
        duration=duration,
        cues=validate(cues, duration),
        frames=shots,
    )
