"""Contract tests for PC download preparation and video-service reuse.

These tests stay offline: a fake ``yt-dlp`` module hands metadata back through
``subprocess.run`` and synthesizes real local media with ffmpeg for downloads.
"""

from __future__ import annotations

import importlib.machinery
import json
import re
import shutil
import socket
import subprocess
import sys
import types
from pathlib import Path

import pytest

from hydrolitagent.literature.video_notes import download, online

REAL_RUN = subprocess.run
FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
KEY = "youtube-X4SyCMN4P8Y"
BV = "BV1REx46NEc4"
SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
SECRET = "SECRET_TOKEN_c0ffee"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError("network access is disabled in contract tests")

    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(socket.socket, "connect", deny)


def raw_meta(key: str = KEY, **overrides) -> dict:
    vid = key.removeprefix("youtube-")
    data = {
        "id": vid,
        "title": "测试视频",
        "duration": 8,
        "uploader": "测试作者",
        "webpage_url": f"https://www.youtube.com/watch?v={vid}",
        "chapters": [
            {"start_time": 1.26, "title": "开篇"},
            {"start_time": 4.0, "title": ""},
        ],
        "description": "公开简介",
        "subtitles": {
            "zh": [
                {
                    "ext": "vtt",
                    "url": f"https://example.invalid/{SECRET}/zh.vtt",
                    "data": f"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n{SECRET}",
                }
            ]
        },
        "automatic_captions": {
            "en": [{"ext": "vtt", "url": f"https://example.invalid/{SECRET}/en.vtt"}]
        },
        "formats": [{"url": f"https://example.invalid/{SECRET}/media"}],
        "http_headers": {"Authorization": f"Bearer {SECRET}"},
    }
    data.update(overrides)
    return data


def make_clip(dest: Path, seconds: int = 8) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    REAL_RUN(
        [
            FFMPEG,
            "-y",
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
            str(seconds),
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(dest),
        ],
        check=True,
        capture_output=True,
    )


class FakeYtDlp:
    """Answer the yt-dlp subprocess calls; pass ffmpeg/ffprobe through."""

    def __init__(self, meta: dict):
        self.meta = meta
        self.calls: list[list[str]] = []
        self.metadata_mode = "ok"
        self.failure_stderr = "ERROR: unavailable"

    @staticmethod
    def _is_ytdlp(argv: list[str]) -> bool:
        if argv[:3] == [sys.executable, "-m", "yt_dlp"]:
            return True
        return Path(argv[0]).name.lower().startswith("yt-dlp")

    @staticmethod
    def _output(argv: list[str]) -> Path | None:
        for i, token in enumerate(argv):
            if token in ("-o", "--output") and i + 1 < len(argv):
                value = argv[i + 1]
            elif token.startswith("--output="):
                value = token.split("=", 1)[1]
            else:
                continue
            if value == "-":
                return None
            return Path(value.replace("%(ext)s", "mp4"))
        return None

    def _is_metadata(self, argv: list[str]) -> bool:
        flags = ("--dump-single-json", "--print-json", "--simulate")
        return any(flag in argv for flag in flags) and self._output(argv) is None

    @property
    def metadata_calls(self) -> list[list[str]]:
        return [c for c in self.calls if self._is_metadata(c)]

    @property
    def download_calls(self) -> list[list[str]]:
        return [c for c in self.calls if self._output(c) is not None]

    def __call__(self, args, *pargs, **kwargs):
        argv = (
            [str(x) for x in args] if isinstance(args, (list, tuple)) else [str(args)]
        )
        if not self._is_ytdlp(argv):
            return REAL_RUN(args, *pargs, **kwargs)

        self.calls.append(argv)
        assert not kwargs.get("shell"), "yt-dlp must be called without a shell"
        check = bool(kwargs.get("check"))

        if self._is_metadata(argv):
            if self.metadata_mode == "fail":
                if check:
                    raise subprocess.CalledProcessError(
                        1, argv, output="", stderr=self.failure_stderr
                    )
                return subprocess.CompletedProcess(
                    argv, 1, stdout="", stderr=self.failure_stderr
                )
            if self.metadata_mode == "invalid":
                return subprocess.CompletedProcess(
                    argv, 0, stdout=f"not-json {SECRET}", stderr="WARNING: noisy"
                )
            return subprocess.CompletedProcess(
                argv,
                0,
                stdout=json.dumps(self.meta, ensure_ascii=False),
                stderr=f"WARNING: noisy stderr {SECRET}",
            )

        dest = self._output(argv)
        assert dest is not None, f"unexpected yt-dlp command: {argv}"
        make_clip(dest)
        return subprocess.CompletedProcess(
            argv, 0, stdout=json.dumps(self.meta), stderr=""
        )


@pytest.fixture
def ytdlp(monkeypatch):
    monkeypatch.setattr(download, "youtube_runtime", lambda: "node")
    monkeypatch.setattr(download, "ejs_version", lambda: "0.8.0")
    monkeypatch.delenv("MYLIBRARY_YOUTUBE_COOKIES_FILE", raising=False)
    monkeypatch.delenv("MYLIBRARY_YOUTUBE_PROXY", raising=False)

    def trial(cmd, folder, config):
        assert "--max-filesize" in cmd
        return subprocess.run(cmd, check=False)

    monkeypatch.setattr(download._media, "trial_download", trial)
    fake = types.ModuleType("yt_dlp")
    fake.__spec__ = importlib.machinery.ModuleSpec("yt_dlp", loader=None)
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)

    def install(meta: dict | None = None) -> FakeYtDlp:
        handler = FakeYtDlp(raw_meta() if meta is None else meta)
        monkeypatch.setattr(subprocess, "run", handler)
        return handler

    return install


def safe_code(exc: BaseException) -> str:
    code = str(exc)
    assert SAFE_CODE.fullmatch(code), f"unsafe error code: {code!r}"
    return code


def require_media_tools() -> None:
    if not FFMPEG:
        pytest.skip("ffmpeg unavailable")
    if not FFPROBE:
        pytest.skip("ffprobe unavailable")


def test_metadata_parses_json_and_fails_with_safe_code(ytdlp):
    yt = ytdlp()
    got = download.metadata(KEY)
    assert got["id"] == "X4SyCMN4P8Y" and got["title"] == "测试视频"

    yt.metadata_mode = "invalid"
    with pytest.raises(online.SourceError) as caught:
        download.metadata(KEY)
    code = safe_code(caught.value)
    assert SECRET not in code and "not-json" not in code


def test_bot_and_auth_errors_are_distinct_from_generic_unavailable(ytdlp):
    yt = ytdlp()
    yt.metadata_mode = "fail"
    yt.failure_stderr = (
        f"ERROR: Sign in to confirm you're not a bot. Use --cookies. {SECRET}"
    )
    with pytest.raises(online.SourceError) as bot:
        download.metadata(KEY)
    bot_code = safe_code(bot.value)

    yt.failure_stderr = f"ERROR: unexpected extractor crash {SECRET}"
    with pytest.raises(online.SourceError) as other:
        download.metadata(KEY)
    other_code = safe_code(other.value)

    assert bot_code != other_code
    assert bot_code not in {
        "YOUTUBE_UNAVAILABLE",
        "BILIBILI_UNAVAILABLE",
        "UNSUPPORTED_DURATION",
    }
    assert SECRET not in bot_code + other_code


def test_fetch_meta_keeps_stable_fields_and_rounds_chapters(ytdlp):
    ytdlp()
    meta = download.fetch_meta(KEY)
    assert meta["id"] == KEY
    assert meta["platform"] == "youtube" and meta["duration"] == 8
    assert meta["webpage_url"] == online.watch_url(KEY)
    assert meta["chapters"] == [
        {"start": 1.3, "title": "开篇"},
        {"start": 4.0, "title": ""},
    ]
    blob = json.dumps(meta, ensure_ascii=False)
    assert SECRET not in blob
    assert "subtitles" not in meta and "formats" not in meta


@pytest.mark.parametrize(
    "duration",
    ["missing", None, 0, -1, "8", 7201, 100000],
    ids=["missing", "none", "zero", "negative", "text", "over-limit", "huge"],
)
def test_prepare_rejects_bad_duration_before_download(tmp_path, ytdlp, duration):
    meta = raw_meta()
    if duration == "missing":
        meta.pop("duration")
    else:
        meta["duration"] = duration
    yt = ytdlp(meta)
    work = tmp_path / "work"

    with pytest.raises(online.SourceError) as caught:
        download.prepare(work, KEY, max_seconds=online.MAX_DURATION)

    assert safe_code(caught.value) == (
        "UNSUPPORTED_DURATION"
        if duration in (7201, 100000)
        else "METADATA_DURATION_UNKNOWN"
    )
    assert yt.download_calls == []
    assert not (work / "media.mp4").exists()


def test_prepare_rechecks_measured_duration_after_download(tmp_path, ytdlp):
    require_media_tools()
    yt = ytdlp(raw_meta(duration=2))
    work = tmp_path / "work"

    with pytest.raises(online.SourceError) as caught:
        download.prepare(work, KEY, max_seconds=5)

    assert safe_code(caught.value) == "UNSUPPORTED_DURATION"
    assert len(yt.download_calls) == 1


def test_prepare_recovers_missing_duration_locally_and_strips_secrets(tmp_path, ytdlp):
    require_media_tools()
    meta = raw_meta()
    meta.pop("duration")
    yt = ytdlp(meta)
    work = tmp_path / "work"

    got = download.prepare(work, KEY, max_seconds=None)

    assert got["id"] == KEY
    assert 7.0 <= got["duration"] <= 9.0
    stored = json.loads((work / "meta.json").read_text(encoding="utf-8"))
    assert stored["id"] == KEY and 7.0 <= stored["duration"] <= 9.0
    assert (work / "media.mp4").stat().st_size > 1000
    blob = json.dumps(stored, ensure_ascii=False)
    assert SECRET not in blob
    assert "subtitles" not in stored and "automatic_captions" not in stored
    assert len(yt.download_calls) == 1


def test_prepare_reuses_valid_cache_without_ytdlp_or_media_changes(tmp_path, ytdlp):
    require_media_tools()
    yt = ytdlp(raw_meta())
    work = tmp_path / "work"

    first = download.prepare(work, KEY, max_seconds=online.MAX_DURATION)
    media, meta_path = work / "media.mp4", work / "meta.json"
    media_before = media.read_bytes()
    calls_before = len(yt.calls)

    second = download.prepare(work, KEY, max_seconds=online.MAX_DURATION)

    assert second == first
    assert len(yt.calls) == calls_before
    assert media.read_bytes() == media_before
    assert json.loads(meta_path.read_text(encoding="utf-8")) == first


@pytest.mark.parametrize(
    "payload",
    [
        "{not-json",
        [],
        {"id": "youtube-OTHER123456", "title": "别的视频", "duration": 8},
        {"id": KEY, "title": "缺少时长"},
    ],
    ids=["corrupt-json", "not-a-mapping", "foreign-id", "missing-duration"],
)
def test_prepare_rejects_invalid_cached_metadata(tmp_path, ytdlp, payload):
    yt = ytdlp(raw_meta())
    work = tmp_path / "work"
    work.mkdir()
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (work / "meta.json").write_text(text, encoding="utf-8")

    with pytest.raises(online.SourceError) as caught:
        download.prepare(work, KEY, max_seconds=7200)

    safe_code(caught.value)
    assert yt.calls == []
    assert not (work / "media.mp4").exists()


def test_cli_run_reuses_downloaded_media_and_stage_caches(tmp_path, monkeypatch, ytdlp):
    require_media_tools()
    from hydrolitagent.literature.video_notes import __main__ as vn_cli

    yt = ytdlp(raw_meta())
    work = tmp_path / "work"
    (work / "frames").mkdir(parents=True)
    make_clip(work / "media.mp4", 8)
    media_before = (work / "media.mp4").read_bytes()
    meta = download.fetch_meta(KEY)
    (work / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8"
    )

    segs = [
        {"start": 0.5, "end": 3.0, "text": "第一段讲解内容。"},
        {"start": 3.2, "end": 7.5, "text": "第二段讲解内容。"},
    ]
    caches = {
        "transcript.json": segs,
        "polished.json": segs,
        "outline.json": {"sections": [{"title": "第一节", "from": 1, "to": 1}]},
        "bodies.json": ["第一段正文。\n\n第二段正文。"],
        "full.json": ["### 第一部分\n\n这是口语化全文整理。"],
        "shots.json": [{"t": 2, "desc": "测试色块", "usable": True}],
        "layout.json": [
            {"section": 1, "items": [{"para": 1, "t": 2, "desc": "测试色块"}]}
        ],
    }
    for name, data in caches.items():
        (work / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    jpeg = b"\xff\xd8\xff\xe0clireuse\xff\xd9"
    (work / "frames" / "f0002.jpg").write_bytes(jpeg)
    yt.calls.clear()

    class FakeDeepSeek:
        def ask(self, *args, **kwargs):
            pytest.fail("model call should be replaced by stage caches")

        def ask_vision(self, *args, **kwargs):
            pytest.fail("vision call should be replaced by stage caches")

        def summary(self):
            return {"usage": {}, "calls": 0}

    monkeypatch.setattr(vn_cli, "DeepSeek", FakeDeepSeek)

    code = vn_cli.main(
        [
            "run",
            online.watch_url(KEY),
            "--work-dir",
            str(work),
            "--cloud",
            "off",
            "--quiet",
            "--no-subs",
        ]
    )

    assert code == 0
    assert yt.calls == []
    assert (work / "media.mp4").read_bytes() == media_before
    note = (work / "note.md").read_text(encoding="utf-8")
    assert "测试色块" in note and "第一段正文" in note
    assert (work / "note.html").exists()
    assert (work / "images" / "f0002.jpg").read_bytes() == jpeg
