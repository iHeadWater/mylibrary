"""Exercise the isolated zipapp, including a second private message."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from hydrolitagent.daoyuan import media
from scripts import install_daoyuan_video as install

ROOT = Path(__file__).resolve().parents[1]


def source(home):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        for name in install.MEMBERS:
            content = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            content = content.replace(
                b'"/opt/data/profiles/daoyuan"', repr(str(home)).encode()
            )
            content = content.replace(
                media.WHEEL_URL.encode(), b"data:application/octet-stream,fake%20wheel"
            )
            content = content.replace(
                media.WHEEL_SHA.encode(),
                hashlib.sha256(b"fake wheel").hexdigest().encode(),
            )
            z.writestr(install.PREFIX + name, content)
    return stream.getvalue()


def test_bad_download_does_not_execute(tmp_path):
    with pytest.raises(ValueError):
        install.build(source(tmp_path), tmp_path / "app.zip", "0" * 64)
    assert not (tmp_path / "app.zip").exists()


def test_default_instance_never_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    monkeypatch.setattr(install, "download", lambda *args: pytest.fail("default bot"))
    assert install.main() == 2


@pytest.mark.skipif(
    os.name == "nt" or not shutil.which("rclone"), reason="Linux rclone adapter"
)
def test_install_cli_and_archive(tmp_path, monkeypatch):
    from hydrolitagent.topics import cli

    home = tmp_path.resolve() / "data/profiles/daoyuan"
    home.mkdir(parents=True)
    (home / ".env").write_text("FEISHU_ALLOWED_USERS=tester\n")
    (home / "mylibrary-phone-test").mkdir()
    config = home / "rclone.conf"
    config.write_text("[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n")
    vault = tmp_path / "Vault"
    (vault / ".obsidian").mkdir(parents=True)
    assert (
        cli.main(["new", "river", "--title", "河流", "--vault", str(vault), "--json"])
        == 0
    )
    # Only model the Drive-specific opaque directory ID; all file IO goes through rclone.
    binary = shutil.which("rclone")
    wrapper = tmp_path / "rclone"
    wrapper.write_text(f"""#!{sys.executable}
import sys, subprocess, json
assert '--drive-root-folder-id' in sys.argv and 'root' in sys.argv
r=subprocess.run([{binary!r}, *sys.argv[1:]],stdout=subprocess.PIPE,check=True)
if '--dirs-only' in sys.argv:
    print(json.dumps([dict(row,ID='test-marker') for row in json.loads(r.stdout)]))
else:
    sys.stdout.buffer.write(r.stdout)
""")
    wrapper.chmod(0o700)
    env = dict(
        PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
        HOME=str(tmp_path),
        RCLONE_CONFIG=str(config),
        HERMES_HOME=str(home),
        HERMES_SESSION_PROFILE="daoyuan",
        HERMES_SESSION_CHAT_TYPE="dm",
        HERMES_SESSION_CHAT_ID="chat",
        HERMES_SESSION_PLATFORM="feishu",
        HERMES_SESSION_USER_ID="tester",
        HERMES_SESSION_MESSAGE_ID="one",
    )
    data = source(home)
    bundle = tmp_path / "app.zip"
    install.build(data, bundle, install.digest(install.sources(data)))

    def call(*args, payload=None, ok=True):
        path = bundle if args[0] == "install" else home / "mylibrary-video/app.zip"
        ret = subprocess.run(
            [sys.executable, "-I", "-S", str(path), *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            input=json.dumps(payload).encode(),
            check=False,
        )
        assert ret.returncode == (0 if ok else 2), ret.stdout + ret.stderr
        assert b"tester" not in ret.stdout + ret.stderr
        return json.loads(ret.stdout)

    args = ("install", "--my-drive", "--drive", "gdrive:Vault")
    assert call(*args)["topics"] == 1
    assert call(*args)["ok"]
    assert (home / "skills/mylibrary-video/SKILL.md").is_file()
    assert not list((home / "mylibrary-phone-test").iterdir())
    url = "BV1REx46NEc4"
    job = call(
        "fetch",
        payload={
            "url": url,
            "title": "河流",
            "subtitles": "00:00:01,000 --> 00:00:05,000\n河流的速度与水深和坡度有关。",
        },
    )
    preview = call(
        "preview",
        payload={
            "job": job["job"],
            "note": {
                "summary": "河道水力",
                "limits": "稳态",
                "topics": {"river": "水深影响流速。"},
                "chapters": [{"cue": 1, "heading": "流速", "body": "坡度很重要。"}],
            },
        },
    )
    env["HERMES_SESSION_MESSAGE_ID"] = "two"
    assert (
        call("commit", payload={"confirmation": preview["confirmation"], "choice": 1})[
            "status"
        ]
        == "saved"
    )
    assert "坡度" in call("read", payload={"url": url})["markdown"]
    env["HERMES_SESSION_USER_ID"] = "stranger"
    assert call("read", payload={"url": url}, ok=False)["error"] == "OWNER_DM_REQUIRED"
