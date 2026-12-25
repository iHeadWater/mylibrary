"""Fresh processes simulate Hermes local terminal calls across separate DM turns."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture
def phone(tmp_path):
    root = tmp_path / "sandbox"
    root.mkdir()
    env = dict(os.environ, HYDROLITAGENT_TOPICS_VAULT=str(root),
               HYDROLITAGENT_CAPTURE_STATE=str(tmp_path / "state"),
               HYDROLITAGENT_CAPTURE_OWNER="feishu:tester",
               HERMES_HOME=str(tmp_path.resolve() / "data/profiles/daoyuan"), HERMES_PROFILE="daoyuan",
               HERMES_SESSION_CHAT_TYPE="dm", HERMES_SESSION_PLATFORM="feishu",
               HERMES_SESSION_USER_ID="tester", HERMES_SESSION_CHAT_ID="test-dm",
               HERMES_SESSION_MESSAGE_ID="first", PYTHONUTF8="1")
    for key in ("HYDROLITAGENT_CAPTURE_REMOTE", "HYDROLITAGENT_CAPTURE_AUTO_EXACT"):
        env.pop(key, None)
    # Match MyOpenClaw's no-deps package installation. No optional imports.
    base = [sys.executable, "-S", "-c", "from hydrolitagent.cli import main; main()"]
    cwd = Path(__file__).resolve().parents[1]
    for slug, title in [("radar", "雷达降水"), ("flood", "山洪预警")]:
        subprocess.run([*base, "topics", "new", slug, "--title", title, "--json"],
                       env=env, cwd=cwd, capture_output=True, check=True)

    def call(operation, payload, *, error=None):
        result = subprocess.run([*base, "capture", operation, "--hermes", "--json"],
                                input=json.dumps(payload).encode(), cwd=cwd, env=env, capture_output=True)
        assert result.returncode == (2 if error else 0), result.stderr or result.stdout
        data = json.loads(result.stdout)
        assert data.get("error") == error
        return data
    return env, root, call


def test_phone_cli(phone):
    env, root, call = phone
    status = call("doctor", {})
    assert status["topics"] == 2 and not status["remote_configured"]
    url = "https://example.org/flood"
    assert call("read", {"url": url})["status"] == "not_found"
    article = {"schema_version": 1, "source": {"url": url, "title": "山洪预警",
               "coverage": "abstract", "passages": [{"id": "p1", "text": "雷达降水"}]}}
    assert call("prepare", article)["status"] == "needs_choice"
    env["HERMES_SESSION_MESSAGE_ID"] = "second"
    assert call("commit", {"choice": 1})["slug"] == "flood"
    assert "仅依据摘要" in call("read", {"url": url})["markdown"]
    call("sync", {"url": url}, error="REMOTE_DISABLED")


@pytest.mark.skipif(not shutil.which("rclone"), reason="rclone not installed")
def test_optional_remote_is_verified_and_never_overwritten(phone, tmp_path):
    env, root, call = phone
    url = "https://example.org/flood"
    article = {"schema_version": 1, "source": {"url": url, "title": "山洪预警",
               "coverage": "full", "passages": [{"id": "p1", "text": "雷达降水"}]}}
    call("prepare", article)
    env["HERMES_SESSION_MESSAGE_ID"] = "second"
    note = root / call("commit", {"choice": 1})["note"]
    config = tmp_path / "rclone.conf"
    # Keep Windows drive letters out of the remote subpath, as in production.
    config.write_text(
        f"[testcapture]\ntype = alias\nremote = {tmp_path.as_posix()}\n", encoding="utf-8"
    )
    env["RCLONE_CONFIG"] = str(config)
    remote = tmp_path / "remote"
    env["HYDROLITAGENT_CAPTURE_REMOTE"] = "testcapture:remote"
    result = call("sync", {"url": url})
    assert result["sync"] == "verified" and not result.get("link")
    dest = remote / note.name
    assert dest.read_bytes() == note.read_bytes()
    assert call("sync", {"url": url})["sync"] == "verified"
    dest.write_text("手工修改")
    call("sync", {"url": url}, error="REMOTE_CONFLICT")
    assert dest.read_text() == "手工修改"


def test_hermes_skill_and_compose_overlay():
    import yaml

    root = Path(__file__).resolve().parents[1]
    assert not (root / "skills/mylibrary-capture").exists()
    skill = root / "integrations/daoyuan/mylibrary-capture/SKILL.md"
    front = yaml.safe_load(skill.read_text(encoding="utf-8").split("---")[1])
    assert front["name"] == "mylibrary-capture"
    overlay = root / "docker/compose.hermes-capture.yml"
    cfg = yaml.safe_load(overlay.read_text(encoding="utf-8"))
    assert set(cfg["services"]) == {"hermes-daoyuan"}
    service = cfg["services"]["hermes-daoyuan"]
    assert "HYDROLITAGENT_CAPTURE_REMOTE" not in service["environment"]
    assert all(v["read_only"] and not v["bind"]["create_host_path"] for v in service["volumes"])
    assert {v["target"] for v in service["volumes"]} == {
        "/opt/mylibrary-mobile/hydrolitagent", "/opt/data/profiles/daoyuan/skills/mylibrary-capture"
    }
