"""Run like a Hermes terminal, without site packages, personal configs or network."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import hermes_video_preflight as check

SCRIPT = Path(check.__file__).resolve()
ENTRY = {
    "slug": "flood",
    "title": "山洪预警",
    "path": "学习/山洪",
    "mapping": "学习/山洪/mapping.toml",
}
CATALOG = {"schema_version": 1, "topics": [ENTRY]}


@pytest.fixture
def dm(tmp_path):
    return dict(
        HERMES_HOME="/opt/data/profiles/daoyuan",
        HERMES_PROFILE="daoyuan",
        HERMES_SESSION_PLATFORM="feishu",
        HERMES_SESSION_CHAT_TYPE="dm",
        HERMES_SESSION_PROFILE="daoyuan",
        HERMES_SESSION_USER_ID="ou_private",
        HERMES_SESSION_CHAT_ID="test-chat",
        HERMES_SESSION_MESSAGE_ID="message",
        LARK_USER_OPEN_ID="ou_default",
        HYDROLITAGENT_CAPTURE_OWNER="feishu:ou_private",
        PATH=os.environ.get("PATH", ""),
        HOME=str(tmp_path),
        RCLONE_CONFIG=str(tmp_path / "rclone.conf"),
    )


def invoke(dm, *args, ok=True):
    env = dict(dm)
    if os.name == "nt":
        env["SystemRoot"] = os.environ["SystemRoot"]
    res = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        encoding="utf8",
        timeout=20,
        cwd=dm["HOME"],
    )
    assert res.returncode == (0 if ok else 2), res.stdout + res.stderr
    assert not res.stderr
    for token in ("ou_private", "never-print", "test-chat", dm["HOME"]):
        assert token not in res.stdout
    return json.loads(res.stdout)


def test_no_drive_implicit_or_paid_calls(dm):
    dm.update(
        DEEPSEEK_API_KEY="never-print",
        DASHSCOPE_API_KEY="never-print",
        ALIYUN_MAAS_BASE_URL="https://never-print.invalid",
        PATH="",
    )
    report = invoke(dm)
    assert report["drive"]["status"] == "not_selected"
    assert report["models"]["text"]["configured"]
    for task in ("asr", "vision"):
        assert report["models"][task]["configured"] is False
        assert report["models"][task]["verified"] is False
    dm["DASHSCOPE_BASE_URL"] = "https://never-print.invalid/compatible-mode/v1"
    assert invoke(dm)["models"]["asr"]["configured"]
    dm["VIDEO_NOTES_CLOUD"] = "off"
    assert not invoke(dm)["models"]["vision"]["enabled"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("HERMES_SESSION_PLATFORM", "discord"),
        ("HERMES_SESSION_CHAT_TYPE", "group"),
        ("HERMES_SESSION_PROFILE", "coder"),
        ("HERMES_HOME", "/opt/data/profiles/coder"),
        ("HERMES_SESSION_MESSAGE_ID", ""),
        ("HERMES_SESSION_USER_ID", "stranger"),
        ("HERMES_HOME", "/opt/data"),
        ("HERMES_PROFILE", "default"),
        ("HERMES_SESSION_PROFILE", "default"),
        ("HYDROLITAGENT_CAPTURE_OWNER", ""),
        ("HYDROLITAGENT_CAPTURE_OWNER", "feishu:ou_private,ou_second"),
        ("HYDROLITAGENT_CAPTURE_OWNER", "feishu:another"),
    ],
)
def test_refuse_before_read(dm, key, value):
    dm[key] = value
    assert (
        invoke(dm, "--drive", "gdrive:demo", ok=False)["error"] == "OWNER_DM_REQUIRED"
    )


@pytest.mark.parametrize(
    "remote",
    [
        "--config",
        "local:/tmp",
        "gdrive:../secret",
        "gdrive:a//b",
        "gdrive,root_folder_id=id:",
        "gdrive:x:y",
        "gdrive:/root",
        "gdrive:a\\b",
        "gdrive:foo\nbar",
    ],
)
def test_invalid_drive_rejected(dm, remote):
    assert invoke(dm, "--drive=" + remote, ok=False)["error"] == "INVALID_DRIVE"


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"schema_version": True, "topics": [ENTRY]},
        {"schema_version": 1, "topics": []},
        {"schema_version": 1, "topics": [ENTRY, ENTRY]},
        {"schema_version": 1, "topics": [dict(ENTRY, path="../outside")]},
        {"schema_version": 1, "topics": [dict(ENTRY, title="a\nb")]},
    ],
)
def test_invalid_catalog(bad):
    with pytest.raises(check.Problem):
        check.entries(bad)


def test_metadata_only(dm, monkeypatch):
    calls = []

    def fake(*args):
        calls.append(args)
        if args[0] == "cat":
            if args[-1].endswith(".toml"):
                return 'topic="flood"\ntitle="山洪预警"'.encode()
            return json.dumps(CATALOG).encode()
        if args[-1].endswith(".obsidian"):
            return json.dumps({"IsDir": True, "ID": "opaque"}).encode()
        size = (
            len('topic="flood"\ntitle="山洪预警"'.encode())
            if args[-1].endswith(".toml")
            else len(json.dumps(CATALOG))
        )
        return json.dumps({"IsDir": False, "Size": size}).encode()

    monkeypatch.setattr(check, "rclone", fake)
    report = check.inspect_drive("gdrive:")
    assert report["topic_count"] == 1 and report["samples"] == [
        {"slug": "flood", "title": "山洪预警"}
    ]
    assert report["write_verified"] is False
    assert [a[0] for a in calls].count("cat") == 2
    assert all(a[0] in {"cat", "lsjson"} for a in calls)
    assert all("--count" in a for a in calls if a[0] == "cat")


@pytest.mark.skipif(not shutil.which("rclone"), reason="requires rclone local backend")
def test_real_rclone_local(tmp_path, dm):
    # Use the same file layout as the topic registry with a non-default folder.
    Path(dm["RCLONE_CONFIG"]).write_text("[gdrive]\ntype = local\n", encoding="utf8")
    root = tmp_path / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    index = root / "topics/_generated/_topics.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps(CATALOG), encoding="utf8")
    mapping = root / ENTRY["mapping"]
    mapping.parent.mkdir(parents=True)
    mapping.write_text('topic="flood"\ntitle="山洪预警"\n', encoding="utf8")

    def snapshot():
        return {
            f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()
        }

    before = snapshot()
    report = invoke(dm, "--drive", "gdrive:Vault")
    assert report["drive"]["status"] == "sample_verified"
    assert report["drive"]["samples"][0]["title"] == "山洪预警"
    assert not report["models"]["text"]["configured"]
    assert before == snapshot()
    mapping.write_text('topic="other"\ntitle="changed"', encoding="utf8")
    fail = invoke(dm, "--drive", "gdrive:Vault", ok=False)
    assert fail["error"] == "STALE_CATALOG"
    assert "山洪预警" not in json.dumps(fail, ensure_ascii=False)
    assert (
        invoke(dm, "--drive", "gdrive:never-print", ok=False)["error"]
        == "DRIVE_UNAVAILABLE"
    )


@pytest.mark.parametrize("rel", ["_topics.json", "mapping.toml"])
@pytest.mark.parametrize(
    "meta",
    [{"IsDir": True}, {"IsDir": False, "Size": 9999999}, {"IsDir": False, "Size": -1}],
)
def test_never_cat_directory_or_unbounded_file(monkeypatch, rel, meta):
    def fake(*args):
        target = args[-1]
        if target.endswith(rel):
            assert args[0] == "lsjson"
            return json.dumps(meta).encode()
        if args[0] == "lsjson":
            return json.dumps(
                dict(IsDir=target.endswith(".obsidian"), Size=len(json.dumps(CATALOG)))
            ).encode()
        return json.dumps(CATALOG).encode()

    monkeypatch.setattr(check, "rclone", fake)
    with pytest.raises(check.Problem):
        check.inspect_drive("gdrive:Vault")


@pytest.mark.parametrize(
    "base",
    [
        "https://bad host",
        "https://user@host",
        "https://example.org:invalid",
        "https://example.org/?secret",
    ],
)
def test_malformed_endpoint_rejected(base, dm):
    dm.update(
        DASHSCOPE_BASE_URL=base,
        DASHSCOPE_API_KEY="never-print",
        VIDEO_NOTES_CLOUD="invalid",
    )
    report = invoke(dm)["models"]
    assert report["cloud_mode"] == "invalid"
    assert not report["asr"]["configured"]
    assert report["asr"]["enabled"] is None


def test_isolated_venv_modules_without_path_or_import(tmp_path, monkeypatch):
    import site

    venv = tmp_path / "venv"
    exe = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python3")
    exe.parent.mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
    monkeypatch.setattr(sys, "executable", str(exe))
    packages = Path(site.getsitepackages([str(venv)])[-1])
    pkg = packages / "yt_dlp"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("raise AssertionError('no imports')")
    (pkg / "__main__.py").write_text("raise AssertionError('no execution')")
    (packages / "faster_whisper").mkdir()
    assert check.python_modules() == {"yt_dlp": True, "faster_whisper": False}
    (pkg / "__main__.py").unlink()
    assert not check.python_modules()["yt_dlp"]


def test_cli_and_python_are_separate_checks(dm):
    dm.update(PATH="")
    report = invoke(dm)
    assert report["tools"]["yt-dlp"] is False
    assert set(report["python_modules"]) == {"yt_dlp", "faster_whisper"}
    assert all(isinstance(flag, bool) for flag in report["python_modules"].values())


def test_filter_and_endpoint_are_distinct(dm):
    dm.update(DASHSCOPE_API_KEY="never-print")
    models = invoke(dm)["models"]
    assert models["dashscope_key_visible"] and not models["dashscope_url_valid"]
    assert not models["deepseek_key_visible"]


@pytest.mark.skipif(not shutil.which("rclone"), reason="requires rclone local backend")
def test_drive_failure_stage(dm, tmp_path):
    Path(dm["RCLONE_CONFIG"]).write_text("[gdrive]\ntype = local\n", encoding="utf8")
    root = tmp_path / "Vault"
    root.mkdir()

    def failed_at():
        report = invoke(dm, "--drive", "gdrive:Vault", ok=False)
        return report["drive"]["failed_at"]

    assert failed_at() == "vault_marker"
    (root / ".obsidian").mkdir()
    assert failed_at() == "topic_catalog"
    index = root / "topics/_generated/_topics.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps(CATALOG), encoding="utf8")
    assert failed_at() == "topic_mapping"


def test_bad_arguments_are_redacted(dm):
    assert (
        invoke(dm, "--drive", "gdrive:Vault", "never-print", ok=False)["error"]
        == "INVALID_ARGUMENTS"
    )


def test_unreadable_module_path_does_not_leak(dm, monkeypatch, capsys):
    for key, value in dm.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", ["preflight"])

    def deny(_):
        raise PermissionError("never-print")

    monkeypatch.setattr(Path, "is_file", deny)
    assert check.main() == 2
    captured = capsys.readouterr()
    assert not captured.err and "never-print" not in captured.out
    assert json.loads(captured.out)["error"] == "MODULE_PROBE_FAILED"


def test_no_default_lark_fallback(dm):
    dm.update(LARK_USER_OPEN_ID="ou_private", HYDROLITAGENT_CAPTURE_OWNER="")
    assert invoke(dm, ok=False)["error"] == "OWNER_DM_REQUIRED"


def test_default_gateway_cannot_read_even_with_matching_owner(dm):
    dm.update(
        HERMES_HOME="/opt/data",
        HERMES_SESSION_PROFILE="default",
        HERMES_PROFILE="default",
        LARK_USER_OPEN_ID="ou_private",
    )
    assert invoke(dm, "--drive", "gdrive:Vault", ok=False) == dict(
        ok=False, error="OWNER_DM_REQUIRED"
    )


def test_dedicated_bot_without_route(dm):
    dm["HERMES_SESSION_PROFILE"] = ""
    assert invoke(dm)["drive"]["status"] == "not_selected"


def test_owner_overlay_only_binds_daoyuan():
    import yaml

    overlay = SCRIPT.parents[1] / "docker/compose.daoyuan-owner.yml"
    assert yaml.safe_load(overlay.read_text(encoding="utf8"))["services"] == {
        "hermes-daoyuan": {
            "environment": {
                "HYDROLITAGENT_CAPTURE_OWNER": "feishu:${DAOYUAN_FEISHU_ALLOWED_USERS:?set the single Daoyuan owner}"
            }
        }
    }


def test_gateway_route_with_explicit_owner(dm):
    dm["HERMES_PROFILE"] = ""
    assert invoke(dm)["ok"]
    dm["HERMES_SESSION_PROFILE"] = ""
    assert invoke(dm, ok=False)["error"] == "OWNER_DM_REQUIRED"


def test_gateway_profile_allowlist(dm, tmp_path, monkeypatch, capsys):
    home = tmp_path.resolve() / "data/profiles/daoyuan"
    home.mkdir(parents=True)
    monkeypatch.setattr(check, "PROFILE_HOME", str(home), raising=False)
    for key, value in dm.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("HERMES_HOME", str(home))
    for key in (
        "HERMES_PROFILE",
        "HYDROLITAGENT_CAPTURE_OWNER",
        "FEISHU_ALLOWED_USERS",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(sys, "argv", ["preflight"])
    path = home / ".env"
    path.write_text("OTHER=never-print\nFEISHU_ALLOWED_USERS='ou_private'\n")
    assert check.main() == 0
    output = capsys.readouterr()
    assert (
        not output.err
        and "ou_private" not in output.out
        and "never-print" not in output.out
    )
    monkeypatch.setattr(sys, "argv", ["preflight", "--drive", "gdrive:Vault"])
    monkeypatch.setattr(check, "rclone", lambda *a: pytest.fail("unauthorized"))
    for value in (
        "*",
        "other",
        "ou_private,other",
        "ou_private\n#x\rFEISHU_ALLOWED_USERS=other",
        "ou_private\nOTHER=X\u2028FEISHU_ALLOWED_USERS=other",
        "ou_private\nFEISHU_ALLOWED_USERS=other",
    ):
        path.write_text("FEISHU_ALLOWED_USERS=" + value, encoding="utf8")
        assert check.main() == 2
        assert json.loads(capsys.readouterr().out)["error"] == "OWNER_DM_REQUIRED"


def test_scoped_drive_root_for_every_read(monkeypatch):
    calls = []
    folder = "gdrive:Documents/Papers/Obsidian"
    data = {
        folder + "/topics/_generated/_topics.json": json.dumps(CATALOG).encode(),
        folder + "/" + ENTRY["mapping"]: 'topic="flood"\ntitle="山洪预警"'.encode(),
    }

    def run(cmd, **kwargs):
        calls.append(cmd)
        if "--drive-root-folder-id" not in cmd:
            # Default remote starts inside the sibling Zotero_Papers.
            raise subprocess.CalledProcessError(3, cmd)
        assert cmd[cmd.index("--drive-root-folder-id") + 1] == "root"
        path = cmd[-1]
        assert path.startswith(folder + "/")
        if path.endswith("/.obsidian"):
            out = b'{"IsDir":true}'
        elif "lsjson" in cmd:
            out = json.dumps({"IsDir": False, "Size": len(data[path])}).encode()
        else:
            assert "cat" in cmd
            out = data[path]
        return subprocess.CompletedProcess(cmd, 0, stdout=out)

    monkeypatch.setattr(check.subprocess, "run", run)
    before = os.environ.copy()
    with pytest.raises(check.Problem, match="DRIVE_UNAVAILABLE"):
        check.inspect_drive(folder)
    assert len(calls) == 1
    assert check.inspect_drive(folder, my_drive=True)["topic_count"] == 1
    assert len(calls) == 6 and before == os.environ
    with pytest.raises(check.Problem, match="INVALID_DRIVE"):
        check.inspect_drive("gdrive:", my_drive=True)
    assert len(calls) == 6


def test_no_root_without_folder(dm):
    assert invoke(dm, "--my-drive", ok=False)["error"] == "INVALID_DRIVE"
