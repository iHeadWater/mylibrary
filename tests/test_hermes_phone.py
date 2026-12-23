import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import install_hermes_phone as phone

ROOT = Path(__file__).resolve().parents[1]


def archive():
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        for name in phone.MEMBERS:
            z.writestr(
                phone.PREFIX + name, (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            )
        z.writestr(phone.PREFIX + ".env", b"private")
        z.writestr(phone.PREFIX + "../bad", b"bad")
    return stream.getvalue()


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    target = tmp_path_factory.mktemp("app").resolve() / "MyLibrary-Phone.zip"
    # Simulate an explicitly pinned release built from the local tree, even on future branches.
    data = archive()
    phone.build(data, target, phone.digest(phone.read_sources(data)))
    return target


def test_only_shipped_sources(bundle):
    with ZipFile(bundle) as z:
        assert set(z.namelist()) == set(phone.MEMBERS) - {phone.SKILL} | {
            "SKILL.md",
            "__main__.py",
        }
        assert z.testzip() is None


def test_bad_download_never_executes(tmp_path):
    target = tmp_path / "app.zip"
    with pytest.raises(SystemExit):
        phone.build(archive(), target, "0" * 64)
    assert not target.exists()


@pytest.fixture
def online(run, monkeypatch):
    home, env, _ = run
    for key in list(os.environ):
        if key.startswith(("HYDROLITAGENT_", "HERMES_")):
            monkeypatch.delenv(key)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, "argv", ["install_hermes_phone.py", "install"])
    return home


def test_install_from_download(online, monkeypatch):
    data = archive()
    monkeypatch.setattr(phone, "download", lambda: data)
    monkeypatch.setattr(phone, "EXPECTED", phone.digest(phone.read_sources(data)))
    assert phone.install() == 0
    assert (online / "skills/mylibrary-phone/SKILL.md").is_file()
    assert (online / "mylibrary-phone-test/app.zip").is_file()


def test_no_download_outside_dm(online, monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_CHAT_TYPE", "group")
    monkeypatch.setattr(phone, "download", lambda: pytest.fail("must check DM first"))
    with pytest.raises(SystemExit):
        phone.install()


@pytest.fixture
def run(tmp_path, bundle):
    tmp_path = tmp_path.resolve()
    home = tmp_path / "data/profiles/daoyuan"
    home.mkdir(parents=True)
    env = dict(
        HERMES_HOME=str(home),
        HOME=str(home),
        LC_ALL="C",
        HERMES_PROFILE="daoyuan",
        HERMES_SESSION_PROFILE="daoyuan",
        HERMES_SESSION_PLATFORM="feishu",
        HERMES_SESSION_CHAT_TYPE="dm",
        HERMES_SESSION_CHAT_ID="chat",
        HERMES_SESSION_MESSAGE_ID="first",
        HERMES_SESSION_USER_ID="ou_tester",
        LARK_USER_OPEN_ID="ou_default",
        HYDROLITAGENT_CAPTURE_OWNER="feishu:ou_tester",
        HYDROLITAGENT_TOPICS_VAULT=str(tmp_path / "private"),
        HYDROLITAGENT_CAPTURE_REMOTE="remote:private",
        HYDROLITAGENT_CAPTURE_AUTO_EXACT="1",
    )
    if sys.platform == "win32":
        env["SystemRoot"] = os.environ["SystemRoot"]
    app = home / "mylibrary-phone-test/app.zip"

    def call(*args, payload=None, ok=True):
        path = bundle if args == ("install",) else app
        ret = subprocess.run(
            [sys.executable, "-I", "-S", "-X", "utf8=0", str(path), *args],
            cwd=tmp_path,
            env=env,
            input=json.dumps(payload or {}, ensure_ascii=False),
            encoding="utf-8",
            capture_output=True,
            text=True,
        )
        assert ret.returncode == (0 if ok else 2), ret.stdout + ret.stderr
        assert "ou_tester" not in ret.stdout + ret.stderr
        return json.loads(ret.stdout)

    return home, env, call


@pytest.mark.parametrize(
    "name,value",
    [
        ("HERMES_SESSION_CHAT_TYPE", "group"),
        ("HERMES_SESSION_USER_ID", "other"),
        ("HERMES_SESSION_MESSAGE_ID", ""),
        ("HERMES_SESSION_PLATFORM", "discord"),
        ("HERMES_SESSION_PROFILE", "coder"),
        ("HERMES_PROFILE", "default"),
        ("HERMES_SESSION_PROFILE", "default"),
        ("HYDROLITAGENT_CAPTURE_OWNER", ""),
        ("HYDROLITAGENT_CAPTURE_OWNER", "feishu:ou_tester,ou_second"),
        ("HYDROLITAGENT_CAPTURE_OWNER", "feishu:someone_else"),
    ],
)
def test_unauthorized_install(run, name, value):
    home, env, call = run
    env[name] = value
    call("install", ok=False)
    assert not list(home.iterdir())


def test_preserve(run):
    home, env, call = run
    skill = home / "skills/mylibrary-phone/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("mine")
    call("install", ok=False)
    assert skill.read_text(encoding="utf-8") == "mine"
    assert not (home / "mylibrary-phone-test").exists()


def test_mobile(run):
    home, env, call = run
    assert call("install")["topics"] == 2
    skill = (home / "skills/mylibrary-phone/SKILL.md").read_text(encoding="utf-8")
    assert "name: mylibrary-phone" in skill and "/opt/mylibrary-mobile" not in skill
    d = call("capture", "doctor", "--hermes", "--json")
    assert (
        d["hermes"] and d["available"] and d["confirmed"] and not d["remote_configured"]
    )
    assert len(call("topics", "list", "--json")["topics"]) == 2
    url = "https://example.org/radar"
    article = {
        "schema_version": 1,
        "source": {
            "url": url,
            "title": "山洪预警",
            "coverage": "abstract",
            "passages": [{"id": "p1", "text": "雷达降水"}],
        },
    }
    assert (
        call("capture", "prepare", "--hermes", "--json", payload=article)["status"]
        == "needs_choice"
    )
    env["HERMES_SESSION_MESSAGE_ID"] = "second"
    assert (
        call("capture", "commit", "--hermes", "--json", payload={"choice": 1})["slug"]
        == "flood"
    )
    assert call("install")["topics"] == 2
    env["HERMES_SESSION_ID"] = "reopened"
    assert (
        "雷达降水"
        in call("capture", "read", "--hermes", "--json", payload={"url": url})[
            "markdown"
        ]
    )
    call("capture", "read", "--vault", "/tmp", "--hermes", "--json", ok=False)
    call("topics", "config", "set-vault", "/tmp", ok=False)
    assert not (home.parent / "private").exists()
    env.update(
        HERMES_SESSION_USER_ID="ou_other", HYDROLITAGENT_CAPTURE_OWNER="feishu:ou_other"
    )
    call("topics", "list", "--json", ok=False)
    call("install", ok=False)


def test_tenant_owner(run):
    home, env, call = run
    env.update(HERMES_SESSION_USER_ID="tenant", HERMES_SESSION_USER_ID_ALT="ou_tester")
    assert call("install", ok=False)["error"] == "OWNER_MISMATCH"
    env["HYDROLITAGENT_CAPTURE_OWNER"] = "feishu:tenant"
    assert call("install")["ok"]
    for f in (home / "mylibrary-phone-test/vault").rglob("*"):
        if f.is_file():
            assert b".phone-" not in f.read_bytes(), f


@pytest.mark.skipif(sys.platform == "win32", reason="Linux container symlink guard")
def test_linked_db(run, tmp_path):
    home, env, call = run
    assert call("install")["topics"] == 2
    root = home / "mylibrary-phone-test"

    db = (
        root
        / "state"
        / (hashlib.sha256(str(root / "vault").encode()).hexdigest() + ".sqlite3")
    )
    db.symlink_to(tmp_path / "external")
    call(
        "capture",
        "read",
        "--hermes",
        "--json",
        payload={"url": "https://example.org/"},
        ok=False,
    )
    assert not (tmp_path / "external").exists()


def test_foreign_trial(run):
    home, env, call = run
    root = home / "mylibrary-phone-test"
    root.mkdir()
    (root / "note.md").write_text("mine")
    call("install", ok=False)
    assert [p.name for p in root.iterdir()] == ["note.md"]


@pytest.mark.skipif(sys.platform == "win32", reason="Linux container symlink guard")
def test_linked_skill_dir(run, tmp_path):
    home, env, call = run
    (home / "skills").symlink_to(tmp_path)
    call("install", ok=False)
    assert not (tmp_path / "mylibrary-phone").exists()


def test_default_profile_cannot_install_or_run(run):
    home, env, call = run
    assert call("install")["ok"]
    shared = home.parent.parent
    assert not (shared / "skills").exists()
    assert not (shared / "mylibrary-phone-test").exists()
    env.update(
        HERMES_SESSION_PROFILE="default",
        HERMES_PROFILE="default",
        HERMES_HOME=str(shared),
        LARK_USER_OPEN_ID="ou_tester",
    )
    assert call("install", ok=False)["error"] == "DAOYUAN_REQUIRED"
    assert call("topics", "list", "--json", ok=False)["error"] == "DAOYUAN_REQUIRED"


def test_no_cross_app_fallback(run):
    home, env, call = run
    env.update(HYDROLITAGENT_CAPTURE_OWNER="", LARK_USER_OPEN_ID="ou_tester")
    assert call("install", ok=False)["error"] == "OWNER_NOT_CONFIGURED"
    assert not list(home.iterdir())


@pytest.fixture
def routed(online, monkeypatch):
    # Point only the isolated copy at a synthetic MyOpenClaw profile.
    monkeypatch.setattr(phone, "PROFILE_HOME", str(online), raising=False)
    monkeypatch.delenv("HERMES_PROFILE")
    monkeypatch.delenv("HYDROLITAGENT_CAPTURE_OWNER")
    monkeypatch.delenv("FEISHU_ALLOWED_USERS", raising=False)
    installer = online / "installer.py"
    installer.write_text(
        Path(phone.__file__)
        .read_text(encoding="utf8")
        .replace('"/opt/data/profiles/daoyuan"', repr(str(online))),
        encoding="utf8",
    )
    monkeypatch.setattr(phone, "__file__", str(installer))
    (online / ".env").write_text(
        '# profile\nOTHER=never-print\nFEISHU_ALLOWED_USERS="ou_tester"\n'
    )
    return online


def test_single_user_gateway_install_and_revocation(routed, monkeypatch):
    original = (routed / ".env").read_bytes()
    data = archive()
    monkeypatch.setattr(phone, "download", lambda: data)
    monkeypatch.setattr(phone, "EXPECTED", phone.digest(phone.read_sources(data)))
    env = os.environ.copy()
    assert phone.install() == 0
    assert (routed / ".env").read_bytes() == original
    app = routed / "mylibrary-phone-test/app.zip"

    def doctor():
        ret = subprocess.run(
            [sys.executable, "-I", "-S", str(app), "capture", "doctor", "--json"],
            env=env,
            check=False,
            capture_output=True,
            encoding="utf8",
        )
        assert "ou_tester" not in ret.stdout + ret.stderr
        assert "never-print" not in ret.stdout + ret.stderr
        return json.loads(ret.stdout)

    assert doctor()["ok"]
    (routed / ".env").write_text("FEISHU_ALLOWED_USERS=someone_else\n")
    assert doctor()["error"] == "OWNER_MISMATCH"
    (routed / ".env").unlink()
    assert doctor()["error"] == "OWNER_NOT_CONFIGURED"


@pytest.mark.parametrize(
    "line",
    [
        "export\tFEISHU_ALLOWED_USERS=ou_tester",
        "FEISHU_ALLOWED_USERS=ou_tester\n#x\rFEISHU_ALLOWED_USERS=other",
        "FEISHU_ALLOWED_USERS=ou_tester\nOTHER=X\u2028FEISHU_ALLOWED_USERS=other",
        "FEISHU_ALLOWED_USERS=*",
        "FEISHU_ALLOWED_USERS=ou_tester,other",
        "FEISHU_ALLOWED_USERS=ou_tester\nexport FEISHU_ALLOWED_USERS=other",
        "FEISHU_ALLOWED_USERS=\u0024USER",
        "FEISHU_ALLOWED_USERS=other",
        "FEISHU_ALLOWED_USERS=ou_tester\nFEISHU_ALLOWED_USERS=ou_tester",
        'TEXT="x\nFEISHU_ALLOWED_USERS=ou_tester\nend"',
        # pytest copies parameter IDs into PYTEST_CURRENT_TEST on Windows.
        pytest.param("FEISHU_ALLOWED_USERS=ou_tester\n" + "#" * 131072, id="oversized"),
        "FEISHU_ALLOWED_USERS=ou_tester\nHYDROLITAGENT_CAPTURE_OWNER=feishu:other",
    ],
)
def test_ambiguous_profile_refused_before_download(routed, line, monkeypatch):
    (routed / ".env").write_text(line, encoding="utf8")
    monkeypatch.setattr(phone, "download", lambda: pytest.fail("unauthorized"))
    with pytest.raises(SystemExit):
        phone.install()


@pytest.mark.parametrize(
    "key,value",
    [
        ("HERMES_SESSION_PROFILE", ""),
        ("HERMES_PROFILE", "default"),
        ("HERMES_SESSION_CHAT_TYPE", "group"),
        ("HERMES_SESSION_USER_ID", "other"),
        ("HYDROLITAGENT_CAPTURE_OWNER", "feishu:other"),
        ("HYDROLITAGENT_CAPTURE_OWNER", ""),
        ("FEISHU_ALLOWED_USERS", "other"),
        ("HERMES_HOME", "/opt/data"),
    ],
)
def test_no_override_from_profile(routed, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit):
        phone.context()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux symlink guard")
def test_linked_profile_file_refused(routed):
    path = routed / ".env"
    path.rename(routed / "other")
    path.symlink_to(routed / "other")
    with pytest.raises(SystemExit):
        phone.context()
