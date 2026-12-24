"""P1 host provisioning, client trust, container boundaries and owner gate."""

import json
import os
import shutil
import ssl
from pathlib import Path

import pytest
import yaml

from scripts import daoyuan_library as phone
from scripts import library_service as host
from scripts.hermes_video_preflight import Problem

ROOT = Path(__file__).resolve().parents[1]
posix = pytest.mark.skipif(
    os.name != "posix" or not shutil.which("openssl"), reason="Linux/Mac host"
)


@posix
def test_sample_provision_is_private_and_cannot_rebind(tmp_path):
    home = tmp_path.resolve() / "private"
    host.provision(home)
    data = json.loads((home / "server/settings.json").read_bytes())
    pc, mobile = [
        json.loads((home / role / "client.json").read_bytes())
        for role in ("pc", "daoyuan")
    ]
    assert data["phone_token"] == mobile["token"] != pc["token"] == data["pc_token"]
    assert mobile["vault"] == pc["vault"] == data["vault"] == "sample"
    assert pc["ca_pem"] == mobile["ca_pem"] == (home / "server/server.crt").read_text()
    assert set((home / "pc").iterdir()) == {home / "pc/client.json"}
    assert not (home / "daoyuan/server.key").exists()
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
        home / "server/server.crt", home / "server/server.key"
    )
    assert all(not (p.stat().st_mode & 0o077) for p in home.rglob("*") if p.is_file())
    with pytest.raises(Problem):
        host.provision(home)
    assert json.loads((home / "server/settings.json").read_bytes()) == data


@pytest.fixture
def gateway(monkeypatch):
    env = {
        "HERMES_SESSION_USER_ID": "owner",
        "HERMES_PROFILE": "daoyuan",
        "HERMES_HOME": "/opt/data/profiles/daoyuan",
        "HERMES_SESSION_PROFILE": "daoyuan",
        "HERMES_SESSION_PLATFORM": "feishu",
        "HERMES_SESSION_CHAT_TYPE": "dm",
        "HERMES_SESSION_MESSAGE_ID": "msg",
        "HERMES_SESSION_CHAT_ID": "chat",
        "HYDROLITAGENT_CAPTURE_OWNER": "feishu:owner",
    }
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return env


@pytest.mark.parametrize(
    "name,value",
    [
        ("HERMES_SESSION_USER_ID", "intruder"),
        ("HERMES_PROFILE", "default"),
        ("HERMES_HOME", "/other"),
        ("HERMES_SESSION_CHAT_TYPE", "group"),
        ("HERMES_SESSION_MESSAGE_ID", ""),
        ("HERMES_SESSION_PLATFORM", "telegram"),
    ],
)
def test_phone_verifies_owner_before_credentials(
    gateway, monkeypatch, name, value, tmp_path
):
    monkeypatch.setenv(name, value)
    with pytest.raises(Problem, match="OWNER_DM_REQUIRED"):
        phone.ask(tmp_path / "missing", "list_topics", {})


@posix
def test_phone_rejects_untrusted_client_files(gateway, tmp_path):
    path = tmp_path.resolve() / "client.json"
    path.write_text(
        '{"vault":"sample","token":"' + "a" * 64 + '","ca_pem":"not a cert"}'
    )
    for mode in (0o644, 0o600):
        path.chmod(mode)
        with pytest.raises(Problem, match="INVALID_CLIENT"):
            phone.ask(path, "list_topics", {})


def test_only_read_only_mounts_and_separate_credentials():
    cfg = yaml.safe_load((ROOT / "docker/compose.library.yml").read_text())
    assert cfg["networks"]["access"]["internal"] is True
    services = cfg["services"]
    assert set(services) == {"mylibrary", "pc", "daoyuan"}
    for role, svc in services.items():
        assert svc["read_only"] and svc["cap_drop"] == ["ALL"]
        assert svc["networks"] == ["access"] and "ports" not in svc
        assert "docker.sock" not in str(svc)
        assert "API_KEY" not in str(svc)
        for volume in svc["volumes"]:
            assert volume["read_only"] and not volume["bind"]["create_host_path"]
        if role != "mylibrary":
            assert len(svc["volumes"]) == 1 and svc["volumes"][0]["source"].endswith(
                "/" + role
            )
    assert not ({"pc", "daoyuan"} & set(services["mylibrary"].get("depends_on", [])))


@pytest.fixture
def drive_setup(tmp_path):
    home = tmp_path.resolve() / "private"
    host.provision(
        home,
        {
            "vault": "research",
            "owner": "owner-1",
            "remote": "gdrive:Folder",
            "marker": "folder-id",
        },
    )
    config = home / "rclone.conf"
    config.write_text("[gdrive]\ntype = drive\nscope = drive.readonly\ntoken = fake\n")
    config.chmod(0o600)
    return home


@posix
@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "writable",
        "scope_missing",
        "backend",
        "ambiguous",
        "credentials",
        "client_missing",
        "permissions",
        "token",
        "ca",
        "adapter",
        "owner_missing",
        "mixed_vault",
    ],
)
def test_preflight_refuses_ambiguous_or_damaged_install(drive_setup, change):
    home = drive_setup
    path = home / "rclone.conf"
    client = home / "daoyuan/client.json"
    data = path.read_text()
    bad = {
        "extra": data + "[personal]\ntype = drive\n",
        "writable": data.replace("drive.readonly", "drive"),
        "scope_missing": data.replace("scope = drive.readonly", ""),
        "backend": data.replace("type = drive", "type = local"),
        "ambiguous": data + "scope = drive\n",
        "credentials": data + "service_account_file = /private/key\n",
    }
    if change in bad:
        path.write_text(bad[change])
    elif change == "client_missing":
        client.unlink()
    elif change == "permissions":
        client.chmod(0o644)
    elif change == "token":
        client.write_bytes((home / "pc/client.json").read_bytes())
    elif change == "ca":
        d = json.loads(client.read_bytes())
        client.write_text(json.dumps(dict(d, ca_pem="another")))
    elif change == "adapter":
        (home / "daoyuan/daoyuan_library.py").write_text("print('wrong')")
    else:
        path = home / "server/settings.json"
        d = json.loads(path.read_bytes())
        if change == "owner_missing":
            d.pop("owner")
        else:
            d.update(vault="sample")
        path.write_text(json.dumps(d))
    with pytest.raises(Problem):
        host.preflight(home)


@posix
def test_preflight_confirms_both_clients_without_gateway_or_drive(drive_setup):
    assert host.preflight(drive_setup)["vault"] == "research"


def test_pc_network_opt_in_and_explicit_loopback():
    cfg = yaml.safe_load((ROOT / "docker/compose.library-pc.yml").read_text())
    assert cfg["services"]["mylibrary"]["ports"] == ["127.0.0.1:8766:8766"]
    assert "pc_port" in cfg["services"]["mylibrary"]["networks"]


def test_bad_drive_input_never_creates_sample(tmp_path, monkeypatch):
    import sys

    home = tmp_path.resolve() / "service"
    null = tmp_path / "binding.json"
    null.write_text("null")
    monkeypatch.setattr(host, "HOME", home)
    monkeypatch.setattr(
        sys, "argv", ["library_service", "init-drive", "--binding", str(null)]
    )
    with pytest.raises(Problem):
        host.main()
    assert not home.exists()


@posix
@pytest.mark.parametrize("role", ["pc", "daoyuan", "server"])
def test_mounts_must_not_contain_unexpected_credentials(drive_setup, role):
    shutil.copyfile(
        drive_setup / "pc/client.json", drive_setup / role / "extra-secret.json"
    )
    with pytest.raises(Problem):
        host.preflight(drive_setup)


@posix
def test_only_dedicated_publisher_config_can_write(drive_setup):
    home = drive_setup
    cfg = host.preflight(home)
    for scope in ("drive.readonly", "drive"):
        file = home / "publish.conf"
        file.write_text("[gdrive]\ntype=drive\nscope=" + scope + "\ntoken=example\n")
        file.chmod(0o600)
        if scope == "drive.readonly":
            with pytest.raises(Problem):
                host.prepare_publisher(home, cfg)
        else:
            host.prepare_publisher(home, cfg)
    binding = json.loads((home / "journal/binding.json").read_bytes())
    assert binding == {k: v for k, v in cfg.items() if not k.endswith("_token")}
    assert (home / "journal/state").is_dir()
    assert host.preflight(home) == cfg
    with pytest.raises(Problem):
        host.prepare_publisher(home, {**cfg, "marker": "different"})


@posix
def test_mobile_stream_only_explicit_inbox(gateway, tmp_path, monkeypatch):
    base = tmp_path.resolve()
    inbox = base / "inbox"
    inbox.mkdir()
    monkeypatch.setenv("MYLIBRARY_VIDEO_ROOT", str(inbox))
    source = inbox / "example.mp4"
    source.write_bytes(b"original")
    forbidden = base / "sensitive"
    forbidden.write_bytes(b"x")
    link = inbox / "video.mp4"
    link.symlink_to(forbidden)
    for path in (forbidden, link):
        with pytest.raises(Problem), phone.open_input(path, phone=True):
            pytest.fail()
    with phone.open_input(source, phone=True) as f:
        assert f.read() == b"original"
    assert source.read_bytes() == b"original"


@posix
def test_known_p1_only_client_upgrade(drive_setup, monkeypatch):
    import hashlib

    home = drive_setup
    target = home / "daoyuan/daoyuan_library.py"
    old = b"known p1"
    monkeypatch.setattr(host, "P1_CLIENT", hashlib.sha256(old).hexdigest())
    original = target.read_bytes()
    target.write_bytes(old + b"user")
    with pytest.raises(Problem, match="CLIENT_MISMATCH"):
        host.upgrade_client(home)
    assert target.read_bytes() == old + b"user"
    target.write_bytes(old)
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file() and p != target}
    host.upgrade_client(home)
    assert target.read_bytes() == original
    assert all(p.read_bytes() == data for p, data in before.items())
    assert host.preflight(home)["vault"] == "research"


@posix
def test_upload_refuses_modified_bytes(gateway, tmp_path, monkeypatch):
    root = tmp_path.resolve()
    monkeypatch.setenv("MYLIBRARY_VIDEO_ROOT", str(root))
    source = root / "test.mp4"
    source.write_bytes(b"start")

    def send(*args):
        with source.open("ab") as output:
            output.write(b"more")
        args[-1].read(100)

    monkeypatch.setattr(phone, "send", send)
    with pytest.raises(Problem, match="ATTACHMENT_CHANGED"):
        phone.transfer({"vault": "sample"}, None, source, {})


@posix
def test_drive_roles_must_have_distinct_grants(drive_setup):
    for name, scope, access in (
        ("rclone.conf", "drive.readonly", "a"),
        ("publish.conf", "drive", "b"),
    ):
        token = json.dumps({"access_token": access, "refresh_token": "same"})
        path = drive_setup / name
        path.write_text(f"[gdrive]\ntype=drive\nscope={scope}\ntoken={token}\n")
        path.chmod(0o600)
    with pytest.raises(Problem, match="DISTINCT_DRIVE_GRANTS_REQUIRED"):
        host.prepare_publisher(drive_setup, host.preflight(drive_setup))


@posix
def test_image_preview_is_one_verified_asset(tmp_path, monkeypatch, gateway):
    import base64
    import hashlib

    root = tmp_path.resolve()
    monkeypatch.setenv("HERMES_HOME", str(root))
    raw = b"test-frame"
    data = {
        "jpeg": base64.b64encode(raw).decode(),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    path = phone.cache_preview(data)
    assert path.is_relative_to(root / "cache") and path.read_bytes() == raw
    assert not (path.stat().st_mode & 0o077)
    with pytest.raises(Problem):
        phone.cache_preview({**data, "sha256": "a" * 64})
    assert path.read_bytes() == raw
