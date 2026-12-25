"""The Windows host is opt-in. Tests never touch the user's library or login key."""

import asyncio
import json
import os
import socket
import ssl
import sys
from pathlib import Path

import pytest

from hydrolitagent.common import Problem
from hydrolitagent.library_service import windows
from hydrolitagent.library_service.catalog import Library
from hydrolitagent.storage.local import Local
from hydrolitagent.topics import vault
from scripts import library_windows as host
from scripts.library_service import sample

win = pytest.mark.skipif(sys.platform != "win32", reason="Windows native host")


def test_windows_entry_does_not_run_on_other_platforms(monkeypatch):
    monkeypatch.setattr(host.sys, "platform", "linux")
    with pytest.raises(Problem, match="WINDOWS_REQUIRED"):
        host.run("up")


def test_unconfirmed_vault_never_selected(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "resolve", lambda *_: vault.Choice(tmp_path, "fallback"))
    with pytest.raises(Problem, match="VAULT_SELECTION_REQUIRED"):
        windows.configured_library()
    assert not list(tmp_path.iterdir())


def test_default_reader_still_requires_marker_and_single_link(tmp_path):
    library = Library.local(tmp_path, "sample", "id")
    assert type(library._reader()) is Local
    with pytest.raises(Problem, match="VAULT_UNAVAILABLE"):
        library.read("sample", "list", {})
    path = tmp_path / "data"
    path.write_bytes(b"x")
    (tmp_path / "other").hardlink_to(path)
    with pytest.raises(Problem, match="UNSAFE_PATH"):
        Local(tmp_path)._read(path, 10)


@pytest.fixture
def library(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "测试目录"
    root.mkdir()
    sample(root, "test-id")
    (root / ".obsidian/mylibrary.id").unlink()
    monkeypatch.setenv(vault.ENV, str(root))
    return windows.configured_library()


@win
def test_real_queries_do_not_create_markers_or_indexes(library):
    root = library.source
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*")}
    assert library.read("local", "list", {})["total"] == 2
    for op, args in [
        ("route", {"slug": "river"}),
        ("show", {"slug": "river"}),
        ("search", {"query": "河流"}),
    ]:
        assert library.read("local", op, args)["ok"]
    assert before == {p: p.stat().st_mtime_ns for p in root.rglob("*")}
    with pytest.raises(Problem, match="VAULT_MISMATCH"):
        library.read("sample", "list", {})
    root.rename(root.with_name("old"))
    root.mkdir()
    sample(root, "replacement")
    with pytest.raises(Problem, match="VAULT_MISMATCH"):
        library.read("local", "list", {})


@win
def test_zero_links_only_allowed_on_drive_virtual_volume(library, monkeypatch):
    import win32api
    import win32con

    reader = library._reader()
    path = library.source / "topics/rain/mapping.toml"
    with path.open("rb") as f:
        fd = f.fileno()
        fields = list(os.fstat(fd))
        fields[3] = 0
        info = os.stat_result(fields)
        for label, flags, fs, allowed in [
            ("Google Drive", 0, "FAT32", True),
            ("Google Drive", win32con.FILE_SUPPORTS_HARD_LINKS, "FAT32", False),
            ("Google Drive", 0, "NTFS", False),
            ("other", 0, "FAT32", False),
        ]:
            volume = (label, 0, 0, flags, fs)
            monkeypatch.setattr(win32api, "GetVolumeInformation", lambda _, v=volume: v)
            assert reader._valid_file(path, info, fd) is allowed
        assert not reader._valid_file(path.with_name("different"), os.fstat(fd), fd)


@win
def test_private_config_and_lock(tmp_path, monkeypatch, library):
    from win32com.shell import shell

    monkeypatch.setattr(shell, "SHGetFolderPath", lambda *_: str(tmp_path.resolve()))
    home = windows.private_home()
    assert home == windows.private_home()
    assert not host.running(home)
    with host.instance_lock(home) as acquired:
        assert acquired and host.running(home)
        first = windows.provision(home, library)
        assert windows.provision(home, library) == first
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
            home / "server.crt", home / "server.key"
        )
        with pytest.raises(Problem, match="VAULT_MISMATCH"):
            windows.provision(
                home, windows.WindowsLibrary.local(library.source, "local", "new")
            )
    assert not host.running(home)
    assert host.stop(home) == {"status": "stopped"}
    cfg = host.run("config")
    entry = cfg["mcpServers"]["mylibrary"]
    assert Path(entry["command"]).is_absolute()
    assert Path(entry["args"][0]).is_absolute()
    assert entry["args"][1:] == ["stdio"]
    assert first["token"] not in json.dumps(cfg)


@win
def test_reject_existing_inherited_directory(tmp_path, monkeypatch):
    from win32com.shell import shell

    monkeypatch.setattr(shell, "SHGetFolderPath", lambda *_: str(tmp_path.resolve()))
    (tmp_path / "MyLibrary-Read").mkdir()
    with pytest.raises(Problem, match="PRIVATE_CONFIG_REQUIRED"):
        windows.private_home()


@win
def test_shared_tls_server_and_graceful_stop(tmp_path, monkeypatch, library):
    import uvicorn

    from hydrolitagent.library_service import server

    home = tmp_path / "state"
    home.mkdir()
    config = windows.provision(home, library)
    original = uvicorn.Server.serve

    async def run(sock):
        started = asyncio.Event()

        async def serve(instance):
            assert instance.config.host == "127.0.0.1" and instance.config.port == 8766
            started.set()
            await original(instance, sockets=[sock])

        monkeypatch.setattr(uvicorn.Server, "serve", serve)
        task = asyncio.create_task(host.serve(home, library, config))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            left, right = await asyncio.gather(host.check(home), host.check(home))
            assert left == right
            assert left["total"] == 2 and len(left["tools"]) == 4
        finally:
            (home / "stop").touch()
            await asyncio.wait_for(task, timeout=8)
        assert not (home / "stop").exists()

    # Keep the production port and the user's running instance untouched.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        address = f"127.0.0.1:{sock.getsockname()[1]}"
        monkeypatch.setattr(host, "URL", f"https://{address}/mcp")
        monkeypatch.setattr(server, "HOSTS", [address])
        asyncio.run(run(sock))


@win
def test_login_is_opt_in_and_preserves_foreign_value(monkeypatch):
    import winreg
    from contextlib import nullcontext

    entries = {}

    def query(key, name):
        if name not in entries:
            raise FileNotFoundError
        return entries[name], winreg.REG_SZ

    monkeypatch.setattr(winreg, "CreateKeyEx", lambda *_: nullcontext())
    monkeypatch.setattr(winreg, "QueryValueEx", query)
    monkeypatch.setattr(
        winreg, "SetValueEx", lambda k, name, r, t, value: entries.update({name: value})
    )
    monkeypatch.setattr(winreg, "DeleteValue", lambda k, name: entries.pop(name))
    assert host.autostart(True) == {"autostart": True}
    assert "pythonw.exe" in entries["MyLibraryRead"]
    host.autostart(False)
    assert not entries
    entries["MyLibraryRead"] = "unrelated"
    with pytest.raises(Problem, match="LOGIN_ENTRY_CONFLICT"):
        host.autostart(False)
    assert entries["MyLibraryRead"] == "unrelated"
