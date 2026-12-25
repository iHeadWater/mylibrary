"""Fresh local CLI processes share only a temporary capture state directory."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from hydrolitagent.topics import cli as topics


@pytest.fixture
def local_cli(tmp_path):
    root = (tmp_path / "vault").resolve()
    root.mkdir()
    state = tmp_path / "capture-state"
    env = dict(os.environ)
    for name in tuple(env):
        if name.startswith("HERMES_") or name in {
            "MYLIBRARY_GATEWAY",
            "HYDROLITAGENT_CAPTURE_OWNER",
            "HYDROLITAGENT_CAPTURE_AUTO_EXACT",
            "HYDROLITAGENT_CAPTURE_REMOTE",
        }:
            env.pop(name)
    env["HYDROLITAGENT_CAPTURE_STATE"] = str(state)
    cwd = Path(__file__).resolve().parents[1]
    for slug, title in (
        ("radar", "Synthetic evidence passage"),
        ("flood", "Synthetic flood report"),
    ):
        assert topics.main(["new", slug, "--title", title, "--vault", str(root), "--json"]) == 0
    command = [sys.executable, "-c", "from hydrolitagent.cli import main; main()"]

    def call(operation, payload, *, error=None):
        result = subprocess.run(
            [*command, "capture", operation, "--json", "--input", "-", "--vault", str(root)],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            env=env,
            cwd=cwd,
            capture_output=True,
            check=False,
        )
        assert result.returncode == (2 if error else 0), result.stderr or result.stdout
        data = json.loads(result.stdout)
        assert data.get("ok") is (error is None)
        if error:
            assert data.get("error") == error
        return data

    return env, root, state, call


def article(url):
    return {
        "schema_version": 1,
        "request_id": "local-first",
        "source": {
            "url": url,
            "title": "Synthetic flood report",
            "coverage": "abstract",
            "passages": [{"id": "p1", "text": "Synthetic evidence passage."}],
        },
        "note": {"summary": "Synthetic conclusion", "citations": ["p1"]},
    }


def test_local_capture_cli_roundtrip_across_fresh_processes(local_cli):
    env, root, state, call = local_cli
    status = call("doctor", {})
    assert status["topics"] == 2
    assert not {"platform", "profile", "hermes", "owner"} & status.keys()
    url = "https://example.org/flood"
    assert call("read", {"url": url})["status"] == "not_found"
    prepared = call("prepare", article(url))
    assert prepared["status"] == "needs_choice"
    assert prepared["request_id"] == "local-first"
    saved = call("commit", {"request_id": "local-first", "slug": "flood"})
    assert saved["status"] == "saved"
    repeated = call("commit", {"request_id": "local-first", "slug": "flood"})
    assert repeated["status"] == "already_saved"
    readback = call("read", {"url": url})
    assert readback["status"] == "already_saved"
    assert "Synthetic conclusion" in readback["markdown"]
    assert state.is_dir() and (root / readback["note"]).is_file()
    assert call("sync", {"url": url}, error="REMOTE_DISABLED")["error"] == "REMOTE_DISABLED"


@pytest.mark.skipif(not shutil.which("rclone"), reason="local rclone executable unavailable")
def test_optional_local_sync_is_verified_and_never_overwrites(local_cli, tmp_path):
    env, root, _state, call = local_cli
    url = "https://example.org/local-sync"
    call("prepare", article(url))
    saved = call("commit", {"request_id": "local-first", "slug": "flood"})
    note = root / saved["note"]
    remote_root = tmp_path / "remote"
    remote_root.mkdir()
    config = tmp_path / "rclone.conf"
    config.write_text(
        f"[testcapture]\ntype = alias\nremote = {remote_root.as_posix()}\n",
        encoding="utf-8",
    )
    env["RCLONE_CONFIG"] = str(config)
    env["HYDROLITAGENT_CAPTURE_REMOTE"] = "testcapture:archive"
    result = call("sync", {"url": url})
    assert result["sync"] == "verified" and not result.get("link")
    destination = remote_root / "archive" / note.name
    assert destination.read_bytes() == note.read_bytes()
    assert call("sync", {"url": url})["sync"] == "verified"
    destination.write_text("synthetic conflicting edit", encoding="utf-8")
    call("sync", {"url": url}, error="REMOTE_CONFLICT")
    assert destination.read_text(encoding="utf-8") == "synthetic conflicting edit"
