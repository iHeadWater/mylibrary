"""V3 host configuration, client lifecycle, and offline migration acceptance."""

import hashlib
import importlib
import json
import os
import shutil
import ssl
import subprocess
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest

from hydrolitagent.common import Problem

ROOT = Path(__file__).resolve().parents[1]


def module(name, *members):
    try:
        result = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-03 RED: required module {name} is missing: {exc}")
    missing = [member for member in members if not hasattr(result, member)]
    if missing:
        pytest.fail(f"QA-03 RED: {name} is missing required API {missing}")
    return result


def sample_binding():
    return {"vault": "sample", "marker": "a" * 32}


def write_v2_home(home):
    server = home / "server"
    server.mkdir(parents=True)
    (server / "settings.json").write_text(
        json.dumps({"schema_version": 2, **sample_binding()}), encoding="utf-8"
    )
    (server / "clients.json").write_text(
        json.dumps({"schema_version": 2, "clients": []}), encoding="utf-8"
    )
    (server / "server.crt").write_text("synthetic test CA", encoding="utf-8")
    (server / "server.key").write_text("synthetic private key", encoding="utf-8")
    for path in server.iterdir():
        path.chmod(0o600)
    return server


def invoke(host, monkeypatch, home, *args):
    monkeypatch.setattr(host, "HOME", home)
    monkeypatch.setattr(sys, "argv", ["library_service", *args])
    return host.main()


def test_v2_binding_is_minimal_and_rejects_owner_or_credentials():
    settings = module("hydrolitagent.library_service.settings", "binding")
    assert settings.binding(sample_binding(), sample=True) == sample_binding()
    for extra in (
        {"owner": "sample-owner"},
        {"client_id": "desktop"},
        {"token": "a" * 64},
        {"permissions": ["topics.read"]},
    ):
        with pytest.raises(Problem):
            settings.binding({**sample_binding(), **extra}, sample=True)


def test_server_settings_and_registry_are_strict_v2_and_reload_per_call(tmp_path):
    settings = module(
        "hydrolitagent.library_service.settings", "load_server", "load_registry"
    )
    server = write_v2_home(tmp_path / "home")
    config = settings.load_server(server, tmp_path / "unused-rclone.conf")
    assert config == {"schema_version": 2, **sample_binding()}
    token = "b" * 64
    client = {
        "id": "desktop",
        "type": "local",
        "enabled": True,
        "permissions": ["topics.read"],
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
    }
    registry_path = server / "clients.json"
    registry_path.write_text(
        json.dumps({"schema_version": 2, "clients": [client]}), encoding="utf-8"
    )
    first = settings.load_registry(server)
    assert first.authenticate(token, []).permissions == frozenset({"topics.read"})
    client["enabled"] = False
    registry_path.write_text(
        json.dumps({"schema_version": 2, "clients": [client]}), encoding="utf-8"
    )
    with pytest.raises(Problem):
        settings.load_registry(server).authenticate(token, [])
    registry_path.write_text(
        json.dumps({"schema_version": 1, "clients": [client]}), encoding="utf-8"
    )
    with pytest.raises(Problem):
        settings.load_registry(server)


def test_host_cli_uses_mock_home_and_sys_argv_for_client_lifecycle(tmp_path, monkeypatch):
    host = module("scripts.library_service", "main")
    server = write_v2_home(tmp_path / "private")
    home = server.parent
    result = invoke(
        host,
        monkeypatch,
        home,
        "client",
        "add",
        "--id",
        "desktop-two",
        "--type",
        "local",
    )
    registry_path = server / "clients.json"
    record = json.loads(registry_path.read_bytes())["clients"][0]
    assert record["permissions"] == ["topics.read"]
    export = json.loads((home / "clients/desktop-two/client.json").read_bytes())
    assert set(export) == {"vault", "token", "ca_pem"}
    assert hashlib.sha256(export["token"].encode()).hexdigest() == record["token_sha256"]
    listing = invoke(host, monkeypatch, home, "client", "list")
    assert export["token"] not in json.dumps(listing)
    assert export["token"] not in registry_path.read_text(encoding="utf-8")
    assert result is None or isinstance(result, (dict, str))

    invoke(
        host,
        monkeypatch,
        home,
        "client",
        "permissions",
        "--id",
        "desktop-two",
        "--set",
        "topics.read,notes.read",
    )
    record = json.loads(registry_path.read_bytes())["clients"][0]
    assert set(record["permissions"]) == {"topics.read", "notes.read"}
    invoke(host, monkeypatch, home, "client", "disable", "--id", "desktop-two")
    assert json.loads(registry_path.read_bytes())["clients"][0]["enabled"] is False
    invoke(host, monkeypatch, home, "client", "enable", "--id", "desktop-two")
    assert json.loads(registry_path.read_bytes())["clients"][0]["enabled"] is True
    old_token = export["token"]
    invoke(host, monkeypatch, home, "client", "rotate", "--id", "desktop-two")
    rotated = json.loads((home / "clients/desktop-two/client.json").read_bytes())
    assert rotated["token"] != old_token
    with pytest.raises(Problem):
        module("hydrolitagent.library_service.settings", "load_registry").load_registry(
            server
        ).authenticate(old_token, [])


def test_gateway_export_is_separate_and_read_only_client_has_no_write_tools(
    tmp_path, monkeypatch
):
    host = module("scripts.library_service", "main")
    server = write_v2_home(tmp_path / "private")
    home = server.parent
    subject = "c" * 64
    invoke(
        host,
        monkeypatch,
        home,
        "client",
        "add",
        "--id",
        "gateway-a",
        "--type",
        "gateway",
        "--subject-id",
        subject,
    )
    gateway = json.loads((home / "gateway/gateway-a/gateway.json").read_bytes())
    assert set(gateway) == {"gateway_token", "subject_id"}
    assert gateway["subject_id"] == subject
    assert len(gateway["gateway_token"]) == 64
    client = json.loads((home / "clients/gateway-a/client.json").read_bytes())
    assert client["token"] != gateway["gateway_token"]
    assert "gateway_token" not in json.loads((server / "clients.json").read_bytes())["clients"][0]
    assert set(json.loads((server / "clients.json").read_bytes())["clients"][0]["permissions"]) == {
        "topics.read"
    }


def test_tls_client_export_verifies_only_its_temporary_server_certificate(
    tmp_path, monkeypatch
):
    host = module("scripts.library_service", "provision")
    if not shutil.which("openssl"):
        pytest.skip("temporary TLS certificate generation requires local openssl")
    home = tmp_path.resolve() / "private"
    host.provision(home)
    export = json.loads((home / "clients/desktop/client.json").read_bytes())
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cadata=export["ca_pem"])
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert (home / "server/server.key").is_file()
    assert "PRIVATE KEY" not in json.dumps(export)
    server_cfg = json.loads((home / "server/settings.json").read_bytes())
    registry = json.loads((home / "server/clients.json").read_bytes())
    assert server_cfg["schema_version"] == 2
    assert not ({"owner", "token", "pc_token", "phone_token"} & server_cfg.keys())
    assert [client["id"] for client in registry["clients"]] == ["desktop"]
    assert registry["clients"][0]["permissions"] == ["topics.read"]
    assert not (home / "gateway").exists()
    assert not (home / "daoyuan").exists()
    if os.name == "posix":
        assert all(path.stat().st_mode & 0o077 == 0 for path in home.rglob("*") if path.is_file())


def test_readonly_and_publisher_authorization_and_journal_binding_are_separate(
    tmp_path,
):
    settings = module("hydrolitagent.library_service.settings", "check_remote")
    host = module("scripts.library_service", "prepare_publisher")
    home = tmp_path.resolve() / "private"
    server = write_v2_home(home)
    cfg = {"schema_version": 2, **sample_binding(), "remote": "gdrive:Folder"}
    publish = home / "publish.conf"
    publish.write_text(
        "[gdrive]\ntype=drive\nscope=drive.readonly\ntoken=fake-read\n",
        encoding="utf-8",
    )
    with pytest.raises(Problem):
        settings.check_remote(publish, write=True)
    publish.write_text(
        "[gdrive]\ntype=drive\nscope=drive\ntoken=fake-publish\n",
        encoding="utf-8",
    )
    assert settings.check_remote(publish, write=True)
    if os.name == "posix":
        remote = home / "rclone.conf"
        remote.write_text(
            "[gdrive]\ntype=drive\nscope=drive.readonly\ntoken=fake-read\n",
            encoding="utf-8",
        )
        remote.chmod(0o600)
        publish.chmod(0o600)
        host.prepare_publisher(home, cfg)
        binding_path = home / "journal/binding.json"
        binding = json.loads(binding_path.read_bytes())
        assert binding == {"vault": "sample", "marker": "a" * 32, "remote": "gdrive:Folder"}
        assert not ({"owner", "token", "permissions", "client_id"} & binding.keys())
    assert server.is_dir()


def test_read_and_publish_drive_grants_must_be_distinct(tmp_path):
    settings = module("hydrolitagent.library_service.settings", "check_remote")
    read_config = tmp_path / "rclone.conf"
    publish_config = tmp_path / "publish.conf"
    read_config.write_text(
        '[gdrive]\ntype=drive\nscope=drive.readonly\ntoken={"access_token":"same-access","refresh_token":"same-refresh"}\n',
        encoding="utf-8",
    )
    publish_config.write_text(
        '[gdrive]\ntype=drive\nscope=drive\ntoken={"access_token":"same-access","refresh_token":"same-refresh"}\n',
        encoding="utf-8",
    )
    assert settings.check_remote(read_config).intersection(
        settings.check_remote(publish_config, write=True)
    )
    publish_config.write_text(
        '[gdrive]\ntype=drive\nscope=drive\ntoken={"access_token":"write-access","refresh_token":"write-refresh"}\n',
        encoding="utf-8",
    )
    assert not settings.check_remote(read_config).intersection(
        settings.check_remote(publish_config, write=True)
    )


def test_drive_binding_input_failure_does_not_initialize_mocked_home(tmp_path, monkeypatch):
    import scripts.library_service as host

    monkeypatch.setattr(
        host,
        "os",
        SimpleNamespace(
            name="posix",
            environ={k: v for k, v in os.environ.items() if not k.startswith("HERMES_")},
        ),
    )
    home = tmp_path / "not-created"
    bad_binding = tmp_path / "binding.json"
    bad_binding.write_text("null", encoding="utf-8")
    with pytest.raises(Problem):
        invoke(host, monkeypatch, home, "init-drive", "--binding", str(bad_binding))
    assert not home.exists()


def old_v1_home(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("temporary v1 TLS fixture requires local openssl")
    home = tmp_path.resolve() / "v1-home"
    server = home / "server"
    pc = home / "pc"
    mobile = home / "daoyuan"
    sample = home / "sample"
    for folder in (server, pc, mobile):
        folder.mkdir(parents=True, exist_ok=True)
    (sample / ".obsidian").mkdir(parents=True)
    (sample / ".obsidian/mylibrary.id").write_text("a" * 32, encoding="utf-8")
    config = home / "openssl.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=server\n"
        "[dn]\nCN=mylibrary\n[server]\nsubjectAltName=DNS:mylibrary,DNS:localhost,IP:127.0.0.1\n"
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "1", "-config", str(config), "-keyout", str(server / "server.key"), "-out", str(server / "server.crt")],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cert = (server / "server.crt").read_text(encoding="utf-8")
    pc_token = "1" * 64
    phone_token = "2" * 64
    (server / "settings.json").write_text(
        json.dumps(
            {
                "vault": "sample",
                "marker": "a" * 32,
                "owner": "sample-owner",
                "pc_token": pc_token,
                "phone_token": phone_token,
            }
        ),
        encoding="utf-8",
    )
    (mobile / "daoyuan_library.py").write_text("# legacy client fixture\n", encoding="utf-8")
    (mobile / "hermes_video_preflight.py").write_text("# legacy helper fixture\n", encoding="utf-8")
    (pc / "client.json").write_text(
        json.dumps({"vault": "sample", "token": pc_token, "ca_pem": cert}),
        encoding="utf-8",
    )
    (mobile / "client.json").write_text(
        json.dumps({"vault": "sample", "token": phone_token, "ca_pem": cert}),
        encoding="utf-8",
    )
    for path in home.rglob("*"):
        if path.is_file():
            path.chmod(0o600)
    return home


def test_real_v1_layout_dry_run_is_read_only_and_migration_preserves_pc_token(tmp_path):
    host = module("scripts.library_service", "migrate")
    home = old_v1_home(tmp_path)
    before = {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()}
    dry = host.migrate(home, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()} == before
    result = host.migrate(home)
    assert result["schema_version"] == 2
    assert json.loads((home / "clients/desktop/client.json").read_bytes())["token"] == "1" * 64
    assert not (home / "clients/daoyuan/client.json").exists()
    assert (home / "archive/v1/daoyuan/client.json").is_file()


def test_v1_old_phone_token_cannot_authenticate_after_migration(tmp_path):
    host = module("scripts.library_service", "migrate")
    settings = module("hydrolitagent.library_service.settings", "load_registry")
    home = old_v1_home(tmp_path)
    host.migrate(home)
    with pytest.raises(Problem):
        settings.load_registry(home / "server").authenticate("2" * 64, [])


def test_migration_rollback_uses_saved_matching_backup(tmp_path):
    host = module("scripts.library_service", "migrate", "rollback")
    home = old_v1_home(tmp_path)
    original = json.loads((home / "server/settings.json").read_bytes())
    host.migrate(home)
    dry = host.rollback(home, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert host.rollback(home)["status"] == "rolled_back"
    assert json.loads((home / "server/settings.json").read_bytes()) == original


@pytest.mark.parametrize("state", ["unknown", "partial", "busy", "binding-mismatch"])
def test_migration_blocks_unknown_busy_partial_or_mismatched_state(tmp_path, state):
    host = module("scripts.library_service", "migrate")
    home = old_v1_home(tmp_path)
    journal = home / "journal"
    journal.mkdir()
    if state == "unknown":
        (journal / "mystery.json").write_text("{}", encoding="utf-8")
    elif state == "partial":
        (journal / "state.json").write_text('{"status":"writing"}', encoding="utf-8")
    elif state == "busy":
        (journal / "worker.json").write_text('{"status":"running"}', encoding="utf-8")
    else:
        (journal / "binding.json").write_text(
            '{"vault":"other","marker":"b"}', encoding="utf-8"
        )
    with pytest.raises(Problem):
        host.migrate(home)


def test_legacy_upgrade_client_action_is_removed(tmp_path, monkeypatch):
    import scripts.library_service as host

    monkeypatch.setattr(
        host,
        "os",
        SimpleNamespace(
            name="posix",
            environ={k: v for k, v in os.environ.items() if not k.startswith("HERMES_")},
        ),
    )
    monkeypatch.setattr(
        host,
        "Path",
        lambda *_: SimpleNamespace(exists=lambda: False),
    )
    monkeypatch.setattr(
        host,
        "upgrade_client",
        lambda *_: pytest.fail("retired client upgrade invoked"),
        raising=False,
    )
    with pytest.raises(SystemExit):
        invoke(host, monkeypatch, tmp_path / "unused", "upgrade-client")


def test_new_service_and_settings_modules_do_not_depend_on_phone_scripts():
    service = module("scripts.library_service")
    settings = module("hydrolitagent.library_service.settings")
    for imported in (service, settings):
        source = Path(imported.__file__).read_text(encoding="utf-8")
        assert "scripts.daoyuan_library" not in source
        assert "scripts.hermes_video_preflight" not in source
