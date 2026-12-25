"""Offline checks for bounded trials and opt-in YouTube settings."""

import json
import os
import shlex
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from hydrolitagent.literature.video_notes import _media, _youtube, download
from hydrolitagent.literature.video_notes.online import SourceError

HEADER = b"# Netscape HTTP Cookie File\n"
EXPORT = HEADER + b"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tTEST\tfake-value\n"


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    monkeypatch.delenv(_youtube.COOKIES, raising=False)
    monkeypatch.delenv(_youtube.PROXY, raising=False)


def test_budget_counts_tracks_fragments_and_merge_together(tmp_path, monkeypatch):
    assert _media.TRIAL_BYTES == 2 * 1024**3
    monkeypatch.setattr(_media, "TRIAL_BYTES", 12)
    monkeypatch.setattr(_media, "RESERVE_BYTES", 0)
    (tmp_path / "audio.part").write_bytes(b"1234")
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts/video.frag").write_bytes(b"12345678")
    start = time.monotonic()
    _media.check_budget(tmp_path, start)
    (tmp_path / "merge.mp4").write_bytes(b"x")
    with pytest.raises(SourceError, match="^DOWNLOAD_SIZE_EXCEEDED$"):
        _media.check_budget(tmp_path, start)


def test_budget_reserve_and_elapsed_boundaries(tmp_path, monkeypatch):
    disk = SimpleNamespace(free=1024**3)
    monkeypatch.setattr(_media.shutil, "disk_usage", lambda path: disk)
    monkeypatch.setattr(_media, "time", SimpleNamespace(monotonic=lambda: 1800))
    _media.check_budget(tmp_path, 1)
    with pytest.raises(SourceError, match="^DOWNLOAD_TIMEOUT$"):
        _media.check_budget(tmp_path, 0)
    disk.free -= 1
    with pytest.raises(SourceError, match="^DOWNLOAD_SIZE_EXCEEDED$"):
        _media.check_budget(tmp_path, 1)


def test_trial_timeout_releases_parent_and_child_locks(tmp_path, monkeypatch):
    # A lock held by each process lets us verify cleanup on Windows and POSIX
    # without PID reuse races. Both processes also have a finite lifetime.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(_media, "TRIAL_SECONDS", 1.5)
    monkeypatch.setattr(_media, "RESERVE_BYTES", 0)
    script = tmp_path / "fake_download.py"
    script.write_text(
        """
import sqlite3, subprocess, sys, time
from pathlib import Path

role = sys.argv[1]
db = sqlite3.connect(role + ".db")
db.execute("BEGIN EXCLUSIVE")
Path(role + ".ready").touch()
if role == "parent":
    subprocess.run([sys.executable, "-I", __file__, "child"], check=True)
else:
    time.sleep(12)
""",
        encoding="utf-8",
    )
    command = [sys.executable, "-I", str(script), "parent"]
    start = time.monotonic()
    with pytest.raises(SourceError, match="^DOWNLOAD_TIMEOUT$"):
        _media.trial_download(command, tmp_path, None)
    assert 1.5 <= time.monotonic() - start < 9
    for role in ("parent", "child"):
        assert (tmp_path / f"{role}.ready").is_file()
        with closing(sqlite3.connect(tmp_path / f"{role}.db", timeout=1)) as db:
            db.execute("BEGIN EXCLUSIVE")


def test_read_only_cookie_export_survives_failed_download(tmp_path, monkeypatch):
    source = tmp_path / "my export.txt"
    source.write_bytes(EXPORT)
    source.chmod(0o400)
    monkeypatch.setenv(_youtube.COOKIES, str(source))
    try:
        with (
            pytest.raises(SourceError, match="^DOWNLOAD_TIMEOUT$"),
            _youtube.options("node", "0.8.0") as (args, config),
        ):
            assert config is None
            assert "--cookies-from-browser" not in args
            assert str(source) not in args
            copy = Path(args[args.index("--cookies") + 1])
            assert not copy.samefile(source)
            assert copy.read_bytes() == EXPORT
            if os.name != "nt":
                assert copy.stat().st_mode & 0o077 == 0
            copy.write_bytes(b"downloader changes")
            raise SourceError("DOWNLOAD_TIMEOUT")
        assert not copy.exists()
        assert source.read_bytes() == EXPORT
    finally:
        source.chmod(0o600)


@pytest.mark.parametrize(
    "data",
    [None, b"not a cookie export", HEADER, HEADER + b"broken\trow\n", EXPORT + b"\0"],
)
def test_invalid_cookie_export_fails_closed(tmp_path, monkeypatch, data):
    source = tmp_path / "invalid.txt"
    if data is not None:
        source.write_bytes(data)
    monkeypatch.setenv(_youtube.COOKIES, str(source))
    with (
        pytest.raises(SourceError, match="^COOKIES_INVALID$"),
        _youtube.options("node", "0.8.0"),
    ):
        pytest.fail("invalid export was accepted")


@pytest.mark.parametrize(
    "proxy",
    ["ftp://example.invalid", "http://example.invalid:99999", "http://x\n--verbose"],
)
def test_invalid_proxy_rejected_without_echo(monkeypatch, proxy):
    monkeypatch.setenv(_youtube.PROXY, proxy)
    with (
        pytest.raises(SourceError, match="^PROXY_UNAVAILABLE$"),
        _youtube.options("node", "0.8.0"),
    ):
        pytest.fail("invalid proxy was accepted")


def test_proxy_only_reaches_youtube_via_stdin(tmp_path, monkeypatch):
    source = tmp_path / "export.txt"
    source.write_bytes(EXPORT)
    proxy = "http://user:fake-password@example.invalid:1234"
    monkeypatch.setenv(_youtube.COOKIES, str(source))
    monkeypatch.setenv(_youtube.PROXY, proxy)
    monkeypatch.setattr(download, "_ytdlp", lambda: ["fake-yt-dlp"])
    monkeypatch.setattr(download, "youtube_runtime", lambda: "node")
    monkeypatch.setattr(download, "ejs_version", lambda: "0.8.0")
    copies = []
    key = "youtube-X4SyCMN4P8Y"
    bv = "BV1wJK16UEjC"

    def run(argv, **kwargs):
        assert "fake-password" not in str(argv)
        assert "fake-value" not in str(argv)
        assert str(source) not in argv
        assert _youtube.PROXY not in kwargs["env"]
        assert _youtube.COOKIES not in kwargs["env"]
        if argv[-1] == download.video_url(key):
            video_id = key[8:]
            assert argv[argv.index("--config-locations") + 1] == "-"
            assert shlex.split(kwargs["input"]) == ["--proxy", proxy]
            copy = Path(argv[argv.index("--cookies") + 1])
            assert copy.read_bytes() == EXPORT
            copies.append(copy)
        else:
            assert argv[-1] == download.video_url(bv)
            video_id = bv
            assert "--cookies" not in argv and "--config-locations" not in argv
            assert kwargs.get("input") is None
        data = {"id": video_id, "title": "fixture"}
        return subprocess.CompletedProcess(argv, 0, json.dumps(data), "")

    monkeypatch.setattr(download.subprocess, "run", run)
    download.metadata(key)
    download.download_media(key, tmp_path / "media.mp4")
    download.metadata(bv)
    assert len(copies) == 2 and copies[0] != copies[1]
    assert all(not path.exists() for path in copies)
    assert source.read_bytes() == EXPORT
