"""Exercise the isolated zipapp, including a second private message."""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import pytest

from hydrolitagent.daoyuan import media
from scripts import install_daoyuan_video as install

ROOT = Path(__file__).resolve().parents[1]


def source(home, *, topics=False):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        for name in install.TOPICS_MEMBERS if topics else install.MEMBERS:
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
            z.writestr(
                (install.TOPICS_PREFIX if topics else install.PREFIX) + name, content
            )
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
@pytest.mark.parametrize("topics", [False, True])
def test_install_cli_and_archive(tmp_path, monkeypatch, topics):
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
    data = source(home, topics=topics)
    bundle = tmp_path / "app.zip"
    install.build(
        data,
        bundle,
        install.digest(install.sources(data, topics=topics)),
        topics=topics,
    )
    app_name = "mylibrary-topics" if topics else "mylibrary-video"

    def call(*args, payload=None, ok=True):
        path = bundle if args[0] == "install" else home / app_name / "app.zip"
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
    if topics:
        assert (home / "skills/mylibrary-topics/SKILL.md").is_file()
        assert not (home / "mylibrary-video").exists()
        assert not (home / "mylibrary-topics/yt_dlp.whl").exists()
        with ZipFile(bundle) as app:
            assert "hydrolitagent/daoyuan/workflow.py" not in app.namelist()
        assert call("list", payload={})["topics"][0]["title"] == "河流"
        assert call("search", payload={"query": "河流"})["candidates"][0]["exact"]
        assert call("commit", payload={}, ok=False)["error"] == "INVALID_REQUEST"
        env["HERMES_SESSION_USER_ID"] = "stranger"
        assert call("list", payload={}, ok=False)["error"] == "OWNER_DM_REQUIRED"
        return
    assert (home / "skills/mylibrary-video/SKILL.md").is_file()
    assert (home / "skills/mylibrary-topic-manage/SKILL.md").is_file()
    preview = call(
        "create",
        payload={
            "new_topic": dict(
                title="新的研究", slug="research", goal="目标", steps=["起步"]
            )
        },
    )
    assert preview["choices"][0]["new"]
    assert call("cancel", payload={"job": preview["job"]})["status"] == "cancelled"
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


def set_daoyuan_session(monkeypatch):
    for key, value in dict(
        HERMES_HOME="/opt/data/profiles/daoyuan",
        HERMES_SESSION_PROFILE="daoyuan",
        HERMES_PROFILE="",
        HERMES_SESSION_PLATFORM="feishu",
        HERMES_SESSION_CHAT_TYPE="dm",
    ).items():
        monkeypatch.setenv(key, value)


def test_bootstrap_topics_only(tmp_path, monkeypatch):
    set_daoyuan_session(monkeypatch)
    args = ["--my-drive", "--drive", "gdrive:Vault"]
    monkeypatch.setattr(sys, "argv", ["bootstrap", "install-topics", *args])
    data = source(tmp_path, topics=True)
    monkeypatch.setattr(
        install, "TOPICS_EXPECTED", install.digest(install.sources(data, topics=True))
    )

    def download(url, limit):
        assert url.endswith("/" + install.TOPICS_REVISION)
        return data

    def execute(command):
        assert command[:3] == [sys.executable, "-I", "-S"]
        assert command[4:] == ["install", *args]
        with ZipFile(command[3]) as app:
            assert b"main(topics=True)" in app.read("__main__.py")
            assert b"name: mylibrary-topics" in app.read("SKILL.md")
            assert "hydrolitagent/daoyuan/media.py" not in app.namelist()
        return 0

    monkeypatch.setattr(install, "download", download)
    monkeypatch.setattr(subprocess, "call", execute)
    assert install.main() == 0


@pytest.mark.parametrize(
    "version", ["OLD_VIDEO_APP", "PREVIOUS_CREATE_APP", "PREVIOUS_PREVIEW_APP"]
)
def test_upgrade_existing_video_keeps_pending_and_settings(
    tmp_path, monkeypatch, version
):
    from hydrolitagent.daoyuan import entry
    from scripts.hermes_video_preflight import Problem

    home = tmp_path.resolve()
    root = home / "mylibrary-video"
    state = root / "state"
    state.mkdir(parents=True)
    skill = home / "skills" / root.name / "SKILL.md"
    skill.parent.mkdir(parents=True)
    old = b"old video app"
    settings = {"owner": "fake", "marker": "bound", "remote": "gdrive:Vault"}
    (root / "settings.json").write_text(json.dumps(settings))
    (root / "yt_dlp.whl").write_bytes(b"wheel")
    monkeypatch.setattr(media, "WHEEL_SHA", hashlib.sha256(b"wheel").hexdigest())
    skill.write_bytes(b"original")
    (state / "pending.json").write_bytes(b"journal")
    (root / "app.zip").write_bytes(old)
    app = home / "installer.zip"
    data = source(home)
    install.build(data, app, install.digest(install.sources(data)))
    monkeypatch.setattr(sys, "argv", [str(app)])
    with pytest.raises(Problem, match="CONFLICT"):
        entry.install(home, root, settings, topics=False)
    if version != "OLD_VIDEO_APP":
        manage = home / "skills/mylibrary-topic-manage/SKILL.md"
        manage.parent.mkdir(parents=True)
        manage.write_bytes(b"prior management")
        monkeypatch.setattr(
            entry,
            "PREVIOUS_MANAGE_SKILL",
            hashlib.sha256(manage.read_bytes()).hexdigest(),
        )
    monkeypatch.setattr(
        entry,
        version,
        hashlib.sha256(old).hexdigest(),
    )
    monkeypatch.setattr(
        entry, "OLD_VIDEO_SKILL", hashlib.sha256(b"original").hexdigest()
    )
    with pytest.raises(Problem, match="CONFLICT"):
        entry.install(home, root, dict(settings, owner="other"), topics=False)
    skill.write_bytes(b"local edit")
    with pytest.raises(Problem, match="CONFLICT"):
        entry.install(home, root, settings, topics=False)
    assert (root / "app.zip").read_bytes() == old
    skill.write_bytes(b"original")
    entry.install(home, root, settings, topics=False)
    entry.install(home, root, settings, topics=False)
    assert (root / "app.zip").read_bytes() == app.read_bytes()
    assert b"name: mylibrary-video" in skill.read_bytes()
    assert (home / "skills/mylibrary-topic-manage/SKILL.md").is_file()
    assert (state / "pending.json").read_bytes() == b"journal"
    assert entry.read_settings(root) == settings


def test_concurrent_install_does_not_overwrite_other_skill(tmp_path, monkeypatch):
    from hydrolitagent.daoyuan import entry
    from scripts.hermes_video_preflight import Problem

    home = tmp_path.resolve()
    app = home / "installer.zip"
    data = source(home)
    install.build(data, app, install.digest(install.sources(data)))
    monkeypatch.setattr(sys, "argv", [str(app)])
    other = home / "skills/mylibrary-topic-manage/SKILL.md"

    def download(*args, **kwargs):
        other.parent.mkdir(parents=True)
        other.write_bytes(b"created during download")
        return io.BytesIO(b"wheel")

    monkeypatch.setattr(media, "WHEEL_SHA", hashlib.sha256(b"wheel").hexdigest())
    monkeypatch.setattr(entry, "urlopen", download)
    with pytest.raises(Problem, match="SKILL_CONFLICT"):
        entry.install(home, home / "mylibrary-video", {}, topics=False)
    assert other.read_bytes() == b"created during download"


def test_upgrade_app_preserves_pinned_local_skill_and_existing_binding(
    tmp_path, monkeypatch
):
    from hydrolitagent.daoyuan import entry
    from scripts.hermes_video_preflight import Problem

    home = tmp_path.resolve()
    root = home / "mylibrary-video"
    app = home / "new.zip"
    data = source(home)
    install.build(data, app, install.digest(install.sources(data)))
    monkeypatch.setattr(sys, "argv", [str(app)])
    monkeypatch.setattr(entry.auth, "PROFILE_HOME", str(home))
    monkeypatch.setattr(entry.auth, "require_owner", lambda: None)
    monkeypatch.setenv("HERMES_SESSION_USER_ID", "tester")
    monkeypatch.setattr(entry.Drive, "marker", lambda self: "bound")
    monkeypatch.setattr(
        entry.auth, "inspect_drive", lambda *a, **kw: {"topic_count": 6, "samples": []}
    )
    monkeypatch.setattr(media, "WHEEL_SHA", hashlib.sha256(b"wheel").hexdigest())
    monkeypatch.setattr(entry, "urlopen", lambda *a, **kw: io.BytesIO(b"wheel"))
    args = ["--my-drive", "--drive", "gdrive:Vault"]
    upgrade = ["upgrade-app", *args, "--keep-manage-sha256"]
    with pytest.raises(Problem, match="INSTALL_CONFLICT"):
        entry.dispatch([*upgrade, "0" * 64])
    assert not root.exists()
    entry.dispatch(["install", *args])
    manage = home / "skills/mylibrary-topic-manage/SKILL.md"
    video = home / "skills/mylibrary-video/SKILL.md"
    manage.write_bytes(manage.read_bytes() + "\n后台执行\n提交后回查\n".encode())
    digest = hashlib.sha256(manage.read_bytes()).hexdigest()
    installed = root / "app.zip"
    with ZipFile(installed, "a") as z:
        z.writestr("version", b"prior")
    old = installed.read_bytes()
    (root / "state/job.json").write_bytes(b"saved")

    def snapshot():
        return {
            p: (p.read_bytes(), p.stat().st_mtime_ns)
            for p in (
                manage,
                video,
                root / "settings.json",
                root / "yt_dlp.whl",
                root / "state/job.json",
            )
        }

    with pytest.raises(Problem, match="INSTALL_CONFLICT"):
        entry.dispatch([*upgrade, digest])
    monkeypatch.setattr(entry, "PREVIOUS_PREVIEW_APP", hashlib.sha256(old).hexdigest())
    with pytest.raises(Problem, match="SKILL_CONFLICT"):
        entry.dispatch(["install", *args])
    with pytest.raises(Problem, match="SKILL_CONFLICT"):
        entry.dispatch([*upgrade, digest[:8]])
    for path in (video, manage, root / "yt_dlp.whl"):
        original = path.read_bytes()
        path.write_bytes(original + b"changed")
        with pytest.raises(Problem, match="CONFLICT"):
            entry.dispatch([*upgrade, digest])
        path.write_bytes(original)
    monkeypatch.setenv("HERMES_SESSION_USER_ID", "other")
    with pytest.raises(Problem, match="INSTALL_CONFLICT"):
        entry.dispatch([*upgrade, digest])
    monkeypatch.setenv("HERMES_SESSION_USER_ID", "tester")
    assert installed.read_bytes() == old
    with closing(sqlite3.connect(root / "state/lock")) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            entry.dispatch([*upgrade, digest])
    if os.name != "nt":
        saved = manage.rename(home / "saved")
        manage.symlink_to(saved)
        with pytest.raises(Problem, match="SKILL_CONFLICT"):
            entry.dispatch([*upgrade, digest])
        manage.unlink()
        saved.rename(manage)
    with ZipFile(app) as bundle, ZipFile(installed, "w") as prior:
        for name in bundle.namelist():
            prior.writestr(
                name,
                b"obsolete" if name == entry.MANAGE_TEMPLATE else bundle.read(name),
            )
    changed = installed.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(
            entry, "PREVIOUS_PREVIEW_APP", hashlib.sha256(changed).hexdigest()
        )
        with pytest.raises(Problem, match="SKILL_CONFLICT"):
            entry.dispatch([*upgrade, digest])
        assert installed.read_bytes() == changed
    installed.write_bytes(old)
    before = snapshot()
    for _ in range(2):
        result = entry.dispatch([*upgrade, digest])
        assert result["app_sha256"] == hashlib.sha256(app.read_bytes()).hexdigest()
        assert result["kept_manage_sha256"] == digest
        assert "next" not in result
        assert snapshot() == before
        assert installed.read_bytes() == app.read_bytes()


def test_bootstrap_upgrade_app(monkeypatch, tmp_path):
    set_daoyuan_session(monkeypatch)
    args = [
        "upgrade-app",
        "--my-drive",
        "--drive",
        "gdrive:Vault",
        "--keep-manage-sha256",
        "a" * 64,
    ]
    monkeypatch.setattr(sys, "argv", ["bootstrap", *args])
    data = source(tmp_path)
    monkeypatch.setattr(install, "EXPECTED", install.digest(install.sources(data)))
    monkeypatch.setattr(install, "download", lambda *a: data)

    def execute(command):
        assert command[:3] == [sys.executable, "-I", "-S"]
        assert command[4:] == args
        return 0

    monkeypatch.setattr(subprocess, "call", execute)
    assert install.main() == 0


def test_upgrade_video_updates_only_factory_video_skill(tmp_path, monkeypatch):
    from scripts.hermes_video_preflight import Problem
    from hydrolitagent.daoyuan import entry

    home = tmp_path.resolve()
    root = home / "mylibrary-video"
    (root / "state").mkdir(parents=True)
    (root / "state/job.json").write_bytes(b"saved")
    (root / "settings.json").write_bytes(b"{}")
    (root / "yt_dlp.whl").write_bytes(b"wheel")
    monkeypatch.setattr(media, "WHEEL_SHA", hashlib.sha256(b"wheel").hexdigest())
    app = home / "new.zip"
    data = source(home)
    install.build(data, app, install.digest(install.sources(data)))
    monkeypatch.setattr(sys, "argv", [str(app)])
    old = root / "app.zip"
    video = home / "skills/mylibrary-video/SKILL.md"
    manage = home / "skills/mylibrary-topic-manage/SKILL.md"
    for p in [video, manage]:
        p.parent.mkdir(parents=True)
    manage.write_bytes(b"custom")
    digest = hashlib.sha256(b"custom").hexdigest()
    with ZipFile(app) as bundle, ZipFile(old, "w") as prior:
        prior.writestr("SKILL.md", b"old factory")
        prior.writestr(entry.MANAGE_TEMPLATE, bundle.read(entry.MANAGE_TEMPLATE))
        expected = bundle.read("SKILL.md")
    prior_bytes = old.read_bytes()
    monkeypatch.setattr(
        entry, "PREVIOUS_KEEP_APP", hashlib.sha256(prior_bytes).hexdigest()
    )
    monkeypatch.setattr(
        entry, "PREVIOUS_VIDEO_SKILL", hashlib.sha256(b"old factory").hexdigest()
    )
    video.write_bytes(b"locally modified")
    with pytest.raises(Problem, match="SKILL_CONFLICT"):
        entry.upgrade_app(home, root, {}, digest, update_video=True)
    assert old.read_bytes() == prior_bytes
    video.write_bytes(b"old factory")
    with pytest.raises(Problem, match="SKILL_CONFLICT"):
        entry.upgrade_app(home, root, {}, digest)
    for _ in range(2):
        assert (
            entry.upgrade_app(home, root, {}, digest, update_video=True)["next"]
            == "/reload-skills"
        )
        assert video.read_bytes() == expected and old.read_bytes() == app.read_bytes()
        assert manage.read_bytes() == b"custom"
        assert (root / "state/job.json").read_bytes() == b"saved"


def test_host_tool_pins_app_limits_operation_and_keeps_profile_separate(
    tmp_path, monkeypatch
):
    from hydrolitagent.daoyuan import entry
    from scripts.hermes_video_preflight import Problem
    import runpy
    from types import SimpleNamespace

    home = tmp_path.resolve()
    app = home / "mylibrary-video/app.zip"
    app.parent.mkdir()
    data = source(home)
    install.build(data, app, install.digest(install.sources(data)))
    target = home / "plugins/mylibrary-vision"
    entry.install_vision(home, app)
    entry.install_vision(home, app)
    mod = runpy.run_path(str(target / "__init__.py"))
    session = {
        "HERMES_SESSION_PLATFORM": "feishu",
        "HERMES_SESSION_PROFILE": "daoyuan",
        "HERMES_SESSION_CHAT_TYPE": "dm",
        "HERMES_SESSION_MESSAGE_ID": "r",
        "HERMES_SESSION_CHAT_ID": "c",
        "HERMES_SESSION_USER_ID": "tester",
    }
    monkeypatch.setitem(
        sys.modules,
        "gateway.session_context",
        SimpleNamespace(get_session_env=lambda name: session.get(name, "")),
    )
    monkeypatch.setitem(
        sys.modules, "hermes_constants", SimpleNamespace(get_hermes_home=lambda: home)
    )
    monkeypatch.setenv("HERMES_PROFILE", "daoyuan")
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fake-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "other-secret")
    tools = {}
    mod["register"](SimpleNamespace(register_tool=lambda **kw: tools.update(kw)))
    assert tools["name"] == "mylibrary_analyze_video"
    args = {"job": "a" * 20, "path": "/fake/video.mp4", "cloud_confirmation": "a" * 32}
    calls = []

    def execute(command, **kwargs):
        assert command[1:3] == ["-I", "-S"] and command[-1] == "analyze"
        assert Path(command[3]).read_bytes() == app.read_bytes()
        assert "other-secret" not in repr(kwargs) and "fake-key" not in str(command)
        assert json.loads(kwargs["input"]) == args
        calls.append(True)
        return SimpleNamespace(stdout=b'{"ok":true}', returncode=0)

    monkeypatch.setattr(subprocess, "run", execute)
    call = tools["handler"]
    assert json.loads(call(args))["ok"]
    session["HERMES_SESSION_PROFILE"] = "other"
    assert not json.loads(call(args))["ok"]
    session["HERMES_SESSION_PROFILE"] = "daoyuan"
    original = app.read_bytes()
    app.write_bytes(b"changed")
    assert not json.loads(call(args))["ok"]
    assert len(calls) == 1
    (target / "plugin.yaml").write_bytes(b"user edit")
    app.write_bytes(original)
    with pytest.raises(Problem, match="PLUGIN_CONFLICT"):
        entry.install_vision(home, app)


def test_vision_plugin_repin_only_from_identical_previous_release(
    tmp_path, monkeypatch
):
    from hydrolitagent.daoyuan import entry
    from scripts.hermes_video_preflight import Problem

    home = tmp_path.resolve()
    data = source(home)
    app = home / "app.zip"
    install.build(data, app, install.digest(install.sources(data)))
    entry.install_vision(home, app)
    path = home / "plugins/mylibrary-vision/__init__.py"
    previous = path.read_bytes()
    old = hashlib.sha256(app.read_bytes()).hexdigest()
    monkeypatch.setattr(entry, "PREVIOUS_LOCAL_APP", old)
    with ZipFile(app, "a") as package:
        package.writestr("version", "youtube")
    path.write_bytes(previous + b"# extra")
    with pytest.raises(Problem, match="PLUGIN_CONFLICT"):
        entry.install_vision(home, app)
    path.write_bytes(previous)
    entry.install_vision(home, app)
    assert path.read_bytes() == previous.replace(
        old.encode(), hashlib.sha256(app.read_bytes()).hexdigest().encode()
    )


def test_new_daoyuan_bundle_has_only_client_and_supports_previous_youtube():
    from hydrolitagent.daoyuan import entry

    assert (
        entry.PREVIOUS_YOUTUBE_APP
        == "07cb3386fbb9bddd24cf2b115fda9ae7eac196d62cee150e7f12a1073e61ab95"
    )
    assert (
        entry.YOUTUBE_SKILL
        == "e41bd1886ec0b1801f3f8ed2f227282db083ee4bc5f01f704c61e4a1fadfb2f1"
    )
    assert "hydrolitagent/daoyuan/remote.py" in install.MEMBERS
    assert not any(
        "/worker/" in p or p.endswith(("asr.py", "download.py", "frames.py"))
        for p in install.MEMBERS
    )
    skill = (ROOT / install.SKILL).read_text(encoding="utf8")
    for op in (
        "pc-doctor",
        "pc-submit",
        "pc-start",
        "pc-status",
        "pc-wait",
        "pc-preview",
        "pc-open",
        "pc-stop",
        "pc-retry",
        "pc-attach",
        "pc-release",
    ):
        assert op in skill


def test_video_curator_changes_require_exact_review_and_backup(tmp_path, monkeypatch):
    from hydrolitagent.daoyuan import entry
    from scripts.hermes_video_preflight import Problem

    home = tmp_path.resolve()
    root = home / "mylibrary-video"
    (root / "state").mkdir(parents=True)
    (root / "settings.json").write_bytes(b"{}")
    (root / "yt_dlp.whl").write_bytes(b"wheel")
    monkeypatch.setattr(media, "WHEEL_SHA", hashlib.sha256(b"wheel").hexdigest())
    data = source(home)
    app = home / "new.zip"
    install.build(data, app, install.digest(install.sources(data)))
    monkeypatch.setattr(sys, "argv", [str(app)])
    (root / "app.zip").write_bytes(app.read_bytes())
    video = home / "skills/mylibrary-video/SKILL.md"
    manage = home / "skills/mylibrary-topic-manage/SKILL.md"
    for path, content in [(manage, b"manage edits"), (video, b"curator edits")]:
        path.parent.mkdir(parents=True)
        path.write_bytes(content)
    digest = hashlib.sha256(manage.read_bytes()).hexdigest()
    approved = hashlib.sha256(video.read_bytes()).hexdigest()
    for invalid in (None, "f" * 64):
        with pytest.raises(Problem, match="SKILL_CONFLICT"):
            entry.upgrade_app(
                home, root, {}, digest, update_video=True, reviewed=invalid
            )
        assert video.read_bytes() == b"curator edits"
    entry.upgrade_app(home, root, {}, digest, update_video=True, reviewed=approved)
    assert (
        root / ("video-skill-" + approved + ".bak")
    ).read_bytes() == b"curator edits"
    assert manage.read_bytes() == b"manage edits"
    with ZipFile(app) as bundle:
        assert video.read_bytes() == bundle.read("SKILL.md")


def test_daoyuan_zip_contains_private_tls_client_but_no_service(tmp_path):
    data = source(tmp_path.resolve())
    app = tmp_path / "app.zip"
    install.build(data, app, install.digest(install.sources(data)))
    with ZipFile(app) as bundle:
        assert b"MINI_ORIGIN" in bundle.read("hydrolitagent/daoyuan/remote.py")
        assert b"delivery=chat" in bundle.read("SKILL.md")
        assert not any(
            "/worker/" in name or name.endswith("daoyuan_service.py")
            for name in bundle.namelist()
        )
