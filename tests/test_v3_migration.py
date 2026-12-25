"""V3 host configuration, client lifecycle, and offline migration acceptance."""

import hashlib
import importlib
import json
import os
import shutil
import sqlite3
import ssl
import subprocess
import sys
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


def research_binding():
    return {"vault": "research", "marker": "b" * 32, "remote": "gdrive:Folder"}


def write_v2_home(home, binding=None):
    binding = binding or sample_binding()
    home.mkdir(parents=True, mode=0o700, exist_ok=True)
    server = home / "server"
    server.mkdir(mode=0o700)
    (server / "settings.json").write_text(
        json.dumps({"schema_version": 2, **binding}), encoding="utf-8"
    )
    (server / "clients.json").write_text(
        json.dumps({"schema_version": 2, "clients": []}), encoding="utf-8"
    )
    (server / "server.crt").write_text("synthetic test CA", encoding="utf-8")
    (server / "server.key").write_text("synthetic private key", encoding="utf-8")
    for path in server.iterdir():
        path.chmod(0o600)
    return server


def v1_saved_receipt():
    """Exact durable receipt shape written by the V1 workflow.publish path."""
    return {
        "scope": "a" * 64,
        "confirmation": "b" * 64,
        "choice": 1,
        "result": {
            "status": "saved",
            "topic": "river",
            "source": "sources/demo.md",
            "publish_version": "d" * 64,
        },
        "created": 1_700_000_000,
        "reply": "c" * 64,
    }


@pytest.fixture
def _private_umask():
    previous = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(previous)


def write_v1_record(home, key, task):
    path = home / "journal/state" / f"{key}.json"
    path.write_text(json.dumps(task), encoding="utf-8")
    path.chmod(0o600)
    return path


def active_worker_task(home):
    from hydrolitagent.worker.node import Service

    worker_home = home.parent / "mylibrary-mini"
    disk = worker_home / "disk"
    jobs = disk / "jobs"
    jobs.mkdir(parents=True, mode=0o700)
    volume_id = "d" * 32
    (worker_home / "volume-id").write_text(volume_id, encoding="ascii")
    (jobs / ".volume").write_text(volume_id, encoding="ascii")
    for directory in (worker_home, disk, jobs):
        directory.chmod(0o700)
    (worker_home / "volume-id").chmod(0o600)
    (jobs / ".volume").chmod(0o600)
    service = Service(jobs.resolve(), "d" * 64)
    key = "e" * 20
    service.call(key, "f" * 64, "submit", {"kind": "video", "id": "youtube-X4SyCMN4P8Y"})
    assert service.claim()[0] == key
    (jobs / "jobs.sqlite").chmod(0o600)
    (jobs / key).chmod(0o700)
    for path in (jobs / key).rglob("*"):
        path.chmod(0o700 if path.is_dir() else 0o600)
    return worker_home, service, key


def drained_worker_home(tmp_path, monkeypatch=None, *, heartbeat=True):
    from hydrolitagent.worker import runner
    from hydrolitagent.worker.node import Service

    worker_home = tmp_path.resolve() / "mylibrary-mini"
    jobs = worker_home / "disk/jobs"
    jobs.mkdir(parents=True, mode=0o700)
    volume = "a" * 32
    for path, content in (
        (worker_home / "volume-id", volume),
        (jobs / ".volume", volume),
    ):
        path.write_text(content, encoding="ascii")
        path.chmod(0o600)
    for directory in (worker_home, worker_home / "disk", jobs):
        directory.chmod(0o700)
    service = Service(jobs.resolve(), "b" * 64)
    (jobs / "jobs.sqlite").chmod(0o600)
    lock = jobs / "runner.lock"
    if heartbeat:
        lock.touch(mode=0o600)
        def offline_preflight():
            raise Problem("MODEL_NOT_CONFIGURED")

        if monkeypatch is not None:
            monkeypatch.setattr(runner.pipeline, "preflight", offline_preflight)
        runner.heartbeat(service, force=True)
        path = jobs / "heartbeat.json"
        data = json.loads(path.read_bytes())
        data["version"] = "3d791f3.1"
        path.write_text(json.dumps(data), encoding="utf-8")
        path.chmod(0o600)
        os.utime(path, (1, 1))  # Migration accepts a stopped worker's stale heartbeat.
    with sqlite3.connect(jobs / "jobs.sqlite") as db:
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone() == (0,)
    if lock.exists():
        assert lock.read_bytes() == b""
    return worker_home, service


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
    settings_path = server / "settings.json"
    valid_settings = settings_path.read_bytes()
    settings_path.write_text(
        json.dumps({"schema_version": 2, **sample_binding(), "owner": "private"}),
        encoding="utf-8",
    )
    with pytest.raises(Problem):
        settings.load_server(server, tmp_path / "unused-rclone.conf")
    settings_path.write_bytes(valid_settings)
    settings_path.chmod(0o600)
    settings_path.write_text(
        json.dumps({"schema_version": 1, **sample_binding()}), encoding="utf-8"
    )
    with pytest.raises(Problem):
        settings.load_server(server, tmp_path / "unused-rclone.conf")
    settings_path.write_bytes(valid_settings)
    settings_path.chmod(0o600)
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


@pytest.mark.parametrize(
    "data",
    [
        "[gdrive]\ntype=drive\nscope=drive.readonly\ntoken=fake\n[other]\ntype=drive\n",
        "[gdrive]\ntype=local\nscope=drive.readonly\ntoken=fake\n",
        "[gdrive]\ntype=drive\ntoken=fake\n",
    ],
    ids=["extra-remote", "wrong-backend", "missing-scope"],
)
def test_server_settings_reject_ambiguous_drive_binding(tmp_path, data):
    settings = module("hydrolitagent.library_service.settings", "load_server")
    server = write_v2_home(tmp_path / "home", research_binding())
    remote = tmp_path / "rclone.conf"
    remote.write_text(data, encoding="utf-8")
    remote.chmod(0o600)
    with pytest.raises(Problem):
        settings.load_server(server, remote)


def test_host_cli_uses_mock_home_and_sys_argv_for_client_lifecycle(tmp_path, monkeypatch):
    if not shutil.which("openssl"):
        pytest.skip("temporary host certificate generation requires local openssl")
    host = module("scripts.library_service", "main", "provision")
    home = tmp_path.resolve() / "private"
    host.provision(home)
    for key in tuple(os.environ):
        if key.startswith("HERMES_"):
            monkeypatch.delenv(key)
    server = home / "server"
    initial = json.loads((server / "clients.json").read_bytes())
    assert any(client["id"] == "desktop" for client in initial["clients"])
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
    record = next(
        client
        for client in json.loads(registry_path.read_bytes())["clients"]
        if client["id"] == "desktop-two"
    )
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
    record = next(
        client
        for client in json.loads(registry_path.read_bytes())["clients"]
        if client["id"] == "desktop-two"
    )
    assert set(record["permissions"]) == {"topics.read", "notes.read"}
    invoke(host, monkeypatch, home, "client", "disable", "--id", "desktop-two")
    record = next(
        client
        for client in json.loads(registry_path.read_bytes())["clients"]
        if client["id"] == "desktop-two"
    )
    assert record["enabled"] is False
    invoke(host, monkeypatch, home, "client", "enable", "--id", "desktop-two")
    record = next(
        client
        for client in json.loads(registry_path.read_bytes())["clients"]
        if client["id"] == "desktop-two"
    )
    assert record["enabled"] is True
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
    if not shutil.which("openssl"):
        pytest.skip("temporary host certificate generation requires local openssl")
    host = module("scripts.library_service", "main", "provision")
    home = tmp_path.resolve() / "private"
    host.provision(home)
    server = home / "server"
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
    gateway_record = next(
        record
        for record in json.loads((server / "clients.json").read_bytes())["clients"]
        if record["id"] == "gateway-a"
    )
    assert "gateway_token" not in gateway_record
    assert set(gateway_record["permissions"]) == {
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


@pytest.mark.skipif(os.name != "posix", reason="POSIX ownership and mode checks")
def test_provision_refuses_overwrite_and_preflight_rejects_unsafe_exports(
    tmp_path,
):
    if not shutil.which("openssl"):
        pytest.skip("temporary TLS certificate generation requires local openssl")
    host = module("scripts.library_service", "provision", "preflight")
    home = tmp_path.resolve() / "private"
    host.provision(home)
    before = {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()}
    with pytest.raises(Problem):
        host.provision(home)
    assert {p.relative_to(home): p.read_bytes() for p in home.rglob("*") if p.is_file()} == before
    assert host.preflight(home)["vault"] == "sample"


@pytest.mark.skipif(os.name != "posix", reason="POSIX file mode and redirect checks")
@pytest.mark.parametrize(
    "damage",
    ["extra", "redirect", "wide-mode", "bad-ca", "bad-token", "mixed-vault", "hardlink"],
)
def test_preflight_rejects_unsafe_mounts_credentials_and_mixed_binding(
    tmp_path, damage
):
    if not shutil.which("openssl"):
        pytest.skip("temporary TLS certificate generation requires local openssl")
    host = module("scripts.library_service", "provision", "preflight")
    home = tmp_path.resolve() / "private"
    host.provision(home)
    client_path = home / "clients/desktop/client.json"
    if damage == "extra":
        (home / "clients/desktop/extra.json").write_text("{}", encoding="utf-8")
        (home / "clients/desktop/extra.json").chmod(0o600)
    elif damage == "redirect":
        saved = tmp_path / "outside-client.json"
        saved.write_bytes(client_path.read_bytes())
        saved.chmod(0o600)
        client_path.unlink()
        client_path.symlink_to(saved)
    elif damage == "wide-mode":
        client_path.chmod(0o644)
    elif damage in ("bad-ca", "bad-token"):
        export = json.loads(client_path.read_bytes())
        export["ca_pem" if damage == "bad-ca" else "token"] = "invalid"
        client_path.write_text(json.dumps(export), encoding="utf-8")
        client_path.chmod(0o600)
    elif damage == "mixed-vault":
        export = json.loads(client_path.read_bytes())
        export["vault"] = "research"
        client_path.write_text(json.dumps(export), encoding="utf-8")
        client_path.chmod(0o600)
    else:
        hardlink = home / "clients/desktop/second-link.json"
        os.link(client_path, hardlink)
    with pytest.raises(Problem):
        host.preflight(home)


def test_readonly_and_publisher_authorization_and_journal_binding_are_separate(
    tmp_path,
):
    settings = module("hydrolitagent.library_service.settings", "check_remote")
    publish = tmp_path / "publish.conf"
    publish.write_text(
        "[gdrive]\ntype=drive\nscope=drive.readonly\ntoken=fake-read\n",
        encoding="utf-8",
    )
    publish.chmod(0o600)
    with pytest.raises(Problem):
        settings.check_remote(publish, write=True)
    publish.write_text(
        "[gdrive]\ntype=drive\nscope=drive\ntoken=fake-publish\n",
        encoding="utf-8",
    )
    assert settings.check_remote(publish, write=True)


@pytest.mark.skipif(os.name != "posix", reason="POSIX publisher binding permissions")
def test_prepare_publisher_uses_consistent_research_binding_and_blocks_rebind(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("temporary TLS certificate generation requires local openssl")
    host = module("scripts.library_service", "provision", "prepare_publisher")
    home = tmp_path.resolve() / "private"
    binding = research_binding()
    host.provision(home, binding)
    remote = home / "rclone.conf"
    publish = home / "publish.conf"
    remote.write_text(
        "[gdrive]\ntype=drive\nscope=drive.readonly\ntoken=fake-read\n",
        encoding="utf-8",
    )
    publish.write_text(
        "[gdrive]\ntype=drive\nscope=drive\ntoken=fake-publish\n",
        encoding="utf-8",
    )
    remote.chmod(0o600)
    publish.chmod(0o600)
    cfg = json.loads((home / "server/settings.json").read_bytes())
    host.prepare_publisher(home, cfg)
    binding_path = home / "journal/binding.json"
    journal_binding = json.loads(binding_path.read_bytes())
    assert journal_binding == binding
    assert not ({"owner", "token", "permissions", "client_id", "schema_version"} & journal_binding.keys())
    with pytest.raises(Problem):
        host.prepare_publisher(home, {**cfg, "marker": "c" * 32})


def test_read_and_publish_drive_grants_must_be_distinct(tmp_path):
    settings = module("hydrolitagent.library_service.settings", "check_remote")
    read_config = tmp_path / "rclone.conf"
    publish_config = tmp_path / "publish.conf"
    read_config.write_text(
        '[gdrive]\ntype=drive\nscope=drive.readonly\ntoken={"access_token":"same-access","refresh_token":"same-refresh"}\n',
        encoding="utf-8",
    )
    read_config.chmod(0o600)
    publish_config.write_text(
        '[gdrive]\ntype=drive\nscope=drive\ntoken={"access_token":"same-access","refresh_token":"same-refresh"}\n',
        encoding="utf-8",
    )
    publish_config.chmod(0o600)
    assert settings.check_remote(read_config).intersection(
        settings.check_remote(publish_config, write=True)
    )
    publish_config.write_text(
        '[gdrive]\ntype=drive\nscope=drive\ntoken={"access_token":"write-access","refresh_token":"write-refresh"}\n',
        encoding="utf-8",
    )
    publish_config.chmod(0o600)
    assert not settings.check_remote(read_config).intersection(
        settings.check_remote(publish_config, write=True)
    )


@pytest.mark.skipif(os.name != "posix", reason="POSIX publisher credential permissions")
def test_prepare_publisher_rejects_overlapping_refresh_tokens(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("temporary TLS certificate generation requires local openssl")
    host = module("scripts.library_service", "provision", "prepare_publisher")
    home = tmp_path.resolve() / "private"
    binding = research_binding()
    host.provision(home, binding)
    token = json.dumps(
        {"access_token": "same-access", "refresh_token": "same-refresh"}
    )
    readonly = home / "rclone.conf"
    publisher = home / "publish.conf"
    readonly.write_text(
        f"[gdrive]\ntype=drive\nscope=drive.readonly\ntoken={token}\n",
        encoding="utf-8",
    )
    publisher.write_text(
        f"[gdrive]\ntype=drive\nscope=drive\ntoken={token}\n",
        encoding="utf-8",
    )
    readonly.chmod(0o600)
    publisher.chmod(0o600)
    cfg = json.loads((home / "server/settings.json").read_bytes())
    with pytest.raises(Problem, match="DISTINCT_DRIVE_GRANTS_REQUIRED"):
        host.prepare_publisher(home, cfg)


def test_drive_binding_input_failure_does_not_initialize_mocked_home(tmp_path, monkeypatch):
    settings = module("hydrolitagent.library_service.settings", "binding")
    home = tmp_path / "not-created"
    bad_binding = tmp_path / "binding.json"
    bad_binding.write_text("null", encoding="utf-8")
    with pytest.raises(Problem):
        settings.binding(json.loads(bad_binding.read_bytes()))
    assert not home.exists()


def old_v1_home(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("temporary v1 TLS fixture requires local openssl")
    home = tmp_path.resolve() / "v1-home"
    home.mkdir(mode=0o700)
    server = home / "server"
    pc = home / "pc"
    mobile = home / "daoyuan"
    sample = home / "sample"
    journal = home / "journal"
    state = journal / "state"
    for folder in (server, pc, mobile, state):
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    sample.mkdir(mode=0o700)
    library_host = module("scripts.library_service", "sample")
    library_host.sample(sample, "a" * 32)
    from hydrolitagent.topics import cli as topics_cli

    assert topics_cli.build(sample)["ok"]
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
    config.unlink()
    cert = (server / "server.crt").read_text(encoding="utf-8")
    pc_token = "1" * 64
    phone_token = "2" * 64
    v1_binding = {"vault": "sample", "marker": "a" * 32, "owner": "sample-owner"}
    (server / "settings.json").write_text(
        json.dumps({**v1_binding, "pc_token": pc_token, "phone_token": phone_token}),
        encoding="utf-8",
    )
    (journal / "binding.json").write_text(json.dumps(v1_binding), encoding="utf-8")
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
    for folder in (home, server, pc, mobile, journal, state):
        folder.chmod(0o700)
    for path in home.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o700)
        elif path.is_file():
            path.chmod(0o600)
    completed_job = "1" * 20
    completed = v1_saved_receipt()
    write_v1_record(home, completed_job, completed)
    approval_message = "f" * 64
    approval_file = state / f"grant-{approval_message}"
    approval_file.write_text(
        json.dumps([completed_job, completed["confirmation"]]), encoding="utf-8"
    )
    approval_file.chmod(0o600)
    for path in home.rglob("*"):
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o700)
        elif path.is_file():
            path.chmod(0o600)
    return home, completed_job


def test_v1_fixture_has_owner_binding_and_real_completed_task_shape(tmp_path):
    home, job = old_v1_home(tmp_path)
    binding = json.loads((home / "journal/binding.json").read_bytes())
    task = json.loads((home / "journal/state" / f"{job}.json").read_bytes())
    server = json.loads((home / "server/settings.json").read_bytes())
    assert binding == {"vault": "sample", "marker": "a" * 32, "owner": "sample-owner"}
    assert "schema_version" not in server
    assert server["pc_token"] == "1" * 64 and server["phone_token"] == "2" * 64
    assert task["result"] and task["confirmation"] and "writes" not in task
    pending = "2" * 20
    pending_task = {
        "scope": "2" * 64,
        "created": 1_700_000_001,
        "marker": "a" * 32,
        "choices": [{"slug": "river"}],
        "preview_message": "3" * 64,
        "confirmation": "4" * 64,
        "proposal": {"result": {"topic": "river"}, "files": {}},
    }
    write_v1_record(home, pending, pending_task)
    assert pending_task["proposal"] and pending_task["confirmation"]
    assert "result" not in pending_task and "approved" not in pending_task
    partial = "5" * 20
    partial_task = {
        "scope": "6" * 64,
        "created": 1_700_000_002,
        "marker": "a" * 32,
        "confirmation": "7" * 64,
        "choice": 1,
        "result": {"status": "saved", "topic": "river"},
        "writes": {"topics/river/refs.toml": "YWJj"},
        "reply": "8" * 64,
    }
    write_v1_record(home, partial, partial_task)
    partial_task_path = home / "journal/state" / f"{partial}.json"
    partial_started = partial_task_path.with_suffix(".started")
    partial_started.write_text("in-progress", encoding="ascii")
    partial_started.chmod(0o600)
    assert partial_task["writes"] and partial_task["result"]
    assert partial_task_path.with_suffix(".started").is_file()
    worker_home, worker, worker_job = active_worker_task(home)
    assert worker.call(worker_job, "f" * 64, "status")["status"] == "running"
    assert (worker_home / "disk/jobs/jobs.sqlite").is_file()
    assert (worker_home / "volume-id").read_text(encoding="ascii") == (
        worker_home / "disk/jobs/.volume"
    ).read_text(encoding="ascii")
    if os.name == "posix":
        assert (home / "journal").stat().st_mode & 0o777 == 0o700
        assert (home / "journal/state").stat().st_mode & 0o777 == 0o700
        assert all(path.stat().st_mode & 0o777 == 0o600 for path in home.rglob("*") if path.is_file())


def test_real_v1_layout_dry_run_is_read_only_and_migration_preserves_pc_token(tmp_path):
    host = module("scripts.library_service", "migrate")
    home, completed_job = old_v1_home(tmp_path)
    old_certificate = (home / "server/server.crt").read_bytes()
    completed_path = home / "journal/state" / f"{completed_job}.json"
    completed_bytes = completed_path.read_bytes()
    before = {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()}
    dry = host.migrate(home, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()} == before
    result = host.migrate(home)
    assert result["schema_version"] == 2
    desktop = json.loads((home / "clients/desktop/client.json").read_bytes())
    assert desktop["token"] == "1" * 64
    assert desktop["ca_pem"].replace("\r\n", "\n").encode() == (
        old_certificate.decode("ascii").replace("\r\n", "\n").encode()
    )
    assert (home / "server/server.crt").read_bytes() == old_certificate
    assert not completed_path.exists()
    archived = [
        path
        for path in home.rglob("*.json")
        if path.is_file() and not path.is_relative_to(home / "journal/state")
    ]
    assert any(path.read_bytes() == completed_bytes for path in archived)


def test_completed_v1_receipt_with_empty_marker_previews_archives_and_rolls_back(
    tmp_path,
):
    host = module("scripts.library_service", "migrate", "rollback")
    home, completed_job = old_v1_home(tmp_path)
    task_path = home / "journal/state" / f"{completed_job}.json"
    task = json.loads(task_path.read_bytes())
    assert "result" in task and "writes" not in task
    original_task = task_path.read_bytes()
    marker = task_path.with_suffix(".started")
    marker.touch(mode=0o600)
    before = {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    }

    dry = host.migrate(home, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert marker.is_file() and marker.read_bytes() == b""
    assert {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    } == before

    host.migrate(home)
    archived_marker = home / "archive/v1/journal/state" / marker.name
    assert archived_marker.is_file() and archived_marker.read_bytes() == b""
    rollback_dry = host.rollback(home, dry_run=True)
    assert rollback_dry["ok"] is True and rollback_dry["dry_run"] is True
    assert archived_marker.is_file() and archived_marker.read_bytes() == b""
    assert host.rollback(home)["status"] == "rolled_back"
    restored_marker = home / "journal/state" / marker.name
    assert restored_marker.is_file() and restored_marker.read_bytes() == b""
    assert (home / "journal/state" / f"{completed_job}.json").read_bytes() == original_task


def test_empty_started_marker_does_not_accept_completed_receipt_without_publish_version(
    tmp_path,
):
    host = module("scripts.library_service", "migrate")
    home, completed_job = old_v1_home(tmp_path)
    task_path = home / "journal/state" / f"{completed_job}.json"
    task = json.loads(task_path.read_bytes())
    task["result"].pop("publish_version")
    task_path.write_text(json.dumps(task), encoding="utf-8")
    task_path.chmod(0o600)
    marker = task_path.with_suffix(".started")
    marker.touch(mode=0o600)
    before = {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    }

    with pytest.raises(Problem, match="UNFINISHED_PUBLICATION"):
        host.migrate(home, dry_run=True)
    assert marker.is_file() and marker.read_bytes() == b""
    assert {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    } == before


@pytest.mark.parametrize("marker_state", ["orphan-empty", "nonempty"])
def test_orphan_or_nonempty_started_marker_still_blocks_migration(tmp_path, marker_state):
    host = module("scripts.library_service", "migrate")
    home, completed_job = old_v1_home(tmp_path)
    job = "9" * 20 if marker_state == "orphan-empty" else completed_job
    marker = home / "journal/state" / f"{job}.started"
    marker.write_bytes(b"active" if marker_state == "nonempty" else b"")
    marker.chmod(0o600)
    before = {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    }
    with pytest.raises(Problem):
        host.migrate(home)
    assert {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    } == before


def test_completed_v2_publish_receipt_with_empty_marker_rolls_back(
    tmp_path, _private_umask
):
    if not shutil.which("rclone"):
        pytest.skip("local-only V2 receipt fixture requires rclone")
    host = module("scripts.library_service", "migrate", "rollback")
    home, _completed_v1 = old_v1_home(tmp_path)
    host.migrate(home)

    from hydrolitagent.library_service.actions import Actions
    from hydrolitagent.library_service.catalog import Library
    from hydrolitagent.library_service.context import Caller

    server = json.loads((home / "server/settings.json").read_bytes())
    library = Library.local(home / "sample", "sample", server["marker"])
    engine = Actions(library, home / "journal/state")
    permissions = frozenset({"archive.write"})
    preview_caller = Caller(
        "desktop", "local", None, "r2-session", "r2-preview", permissions
    )
    preview = engine.execute(
        preview_caller,
        "preview_change",
        {
            "vault": "sample",
            "topic": "river",
            "link": {"url": "https://example.org/r2-completed"},
        },
    )
    engine.approve(preview["job"], preview["confirmation"])
    commit_caller = Caller(
        "desktop", "local", None, "r2-session", "r2-commit", permissions
    )
    result = engine.execute(
        commit_caller,
        "commit_change",
        {
            "vault": "sample",
            "job": preview["job"],
            "confirmation": preview["confirmation"],
        },
    )
    assert result["status"] == "saved" and len(result["publish_version"]) == 64
    task_path = engine.path(preview["job"])
    task = json.loads(task_path.read_bytes())
    assert "writes" not in task and len(task["result"]["publish_version"]) == 64
    marker = task_path.with_suffix(".started")
    marker.touch(mode=0o600)

    def assert_owner_private_tree():
        if os.name != "posix":
            return
        for path in (home, *home.rglob("*")):
            info = path.lstat()
            assert not path.is_symlink()
            assert info.st_uid == os.getuid()
            assert info.st_mode & 0o077 == 0

    assert_owner_private_tree()
    if os.name == "posix":
        approvals = home / "journal/state/approvals.sqlite3"
        mode = approvals.stat().st_mode & 0o777
        approvals.chmod(0o644)
        try:
            with pytest.raises(Problem, match="UNKNOWN_JOURNAL_STATE"):
                host.rollback(home, dry_run=True)
        finally:
            approvals.chmod(mode)
        assert marker.is_file() and marker.read_bytes() == b""
        assert_owner_private_tree()

    dry = host.rollback(home, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert marker.is_file() and marker.read_bytes() == b""
    assert host.rollback(home)["status"] == "rolled_back"
    archived_marker = home / "archive/v2/journal/state" / marker.name
    assert archived_marker.is_file() and archived_marker.read_bytes() == b""
    archived_receipt = json.loads(
        (home / "archive/v2/journal/state" / task_path.name).read_bytes()
    )
    assert "writes" not in archived_receipt
    assert len(archived_receipt["result"]["publish_version"]) == 64
    assert_owner_private_tree()


def test_v1_old_phone_token_cannot_authenticate_after_migration(tmp_path):
    host = module("scripts.library_service", "migrate")
    settings = module("hydrolitagent.library_service.settings", "load_registry")
    home, _ = old_v1_home(tmp_path)
    host.migrate(home)
    with pytest.raises(Problem):
        settings.load_registry(home / "server").authenticate("2" * 64, [])


def test_migration_rollback_uses_saved_matching_backup(tmp_path):
    host = module("scripts.library_service", "migrate", "rollback")
    home, _ = old_v1_home(tmp_path)
    original = json.loads((home / "server/settings.json").read_bytes())
    active_names = ("server", "pc", "daoyuan", "journal", "sample")

    def active_files():
        return {
            path.relative_to(home): path.read_bytes()
            for name in active_names
            for path in (home / name).rglob("*")
            if path.is_file()
        }

    original_files = active_files()
    host.migrate(home)
    before_rollback = {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    }
    dry = host.rollback(home, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert {
        path.relative_to(home): path.read_bytes()
        for path in home.rglob("*")
        if path.is_file()
    } == before_rollback
    assert host.rollback(home)["status"] == "rolled_back"
    assert json.loads((home / "server/settings.json").read_bytes()) == original
    assert active_files() == original_files
    assert (home / "archive/v1").is_dir() and (home / "archive/v2").is_dir()
    assert not (home / "journal/state/approvals.sqlite3").exists()
    assert not (home / "journal/state/messages").exists()


@pytest.mark.parametrize(
    "state", ["unknown", "partial", "unconfirmed", "processing", "binding-mismatch"]
)
def test_migration_blocks_unknown_busy_partial_or_mismatched_state(tmp_path, state):
    host = module("scripts.library_service", "migrate")
    home, _ = old_v1_home(tmp_path)
    journal = home / "journal"
    state_dir = journal / "state"
    if state == "unknown":
        write_v1_record(
            home,
            "9" * 20,
            {"scope": "9" * 64, "created": 1_700_000_003, "marker": "a" * 32, "mystery": True},
        )
    elif state == "partial":
        task = {
            "scope": "2" * 64,
            "created": 1_700_000_004,
            "marker": "a" * 32,
            "confirmation": "3" * 64,
            "choice": 1,
            "result": {"status": "saved", "topic": "river"},
            "writes": {"topics/river/refs.toml": "YWJj"},
            "reply": "4" * 64,
        }
        write_v1_record(home, "2" * 20, task)
        started = state_dir / ("2" * 20 + ".started")
        started.write_text("in-progress", encoding="ascii")
        started.chmod(0o600)
    elif state == "unconfirmed":
        write_v1_record(
            home,
            "3" * 20,
            {
                "scope": "3" * 64,
                "created": 1_700_000_005,
                "marker": "a" * 32,
                "choices": [{"slug": "river"}],
                "preview_message": "4" * 64,
                "confirmation": "5" * 64,
                "proposal": {"result": {"topic": "river"}, "files": {}},
            },
        )
    elif state == "processing":
        write_v1_record(
            home,
            "4" * 20,
            {
                "scope": "4" * 64,
                "created": 1_700_000_006,
                "marker": "a" * 32,
                "remote": {"kind": "video", "id": "youtube-X4SyCMN4P8Y"},
                "confirmation": "5" * 64,
                "granted": "6" * 64,
            },
        )
    else:
        binding_file = journal / "binding.json"
        binding_file.write_text(
            json.dumps({"vault": "research", "marker": "b" * 32, "owner": "sample-owner"}),
            encoding="utf-8",
        )
        binding_file.chmod(0o600)
    before = {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()}
    with pytest.raises(Problem):
        host.migrate(home)
    assert {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()} == before


def test_worker_drain_check_rejects_real_active_synthetic_job_without_docker(tmp_path):
    from scripts.library_migration import check_worker_drained

    home = tmp_path.resolve() / "v1-home"
    home.mkdir(mode=0o700)
    worker_home, service, job = active_worker_task(home)
    with pytest.raises(Problem, match="TASKS_NOT_DRAINED"):
        check_worker_drained(worker_home)
    assert service.call(job, "f" * 64, "status")["status"] == "running"


def test_worker_drain_accepts_empty_database_without_heartbeat(tmp_path):
    from scripts.library_migration import check_worker_drained
    worker_home, _service = drained_worker_home(tmp_path, heartbeat=False)
    check_worker_drained(worker_home)


def test_worker_drain_accepts_stale_heartbeat_from_stopped_worker(tmp_path, monkeypatch):
    from scripts.library_migration import check_worker_drained

    worker_home, _service = drained_worker_home(tmp_path, monkeypatch)
    check_worker_drained(worker_home)


@pytest.mark.parametrize("damage", ["malformed_heartbeat", "nonempty_lock", "unknown_file"])
def test_worker_drain_rejects_damaged_or_unknown_metadata(tmp_path, damage):
    from scripts.library_migration import check_worker_drained

    worker_home, _service = drained_worker_home(tmp_path, heartbeat=False)
    jobs = worker_home / "disk/jobs"
    if damage == "malformed_heartbeat":
        path = jobs / "heartbeat.json"
        path.write_text("not json", encoding="ascii")
        path.chmod(0o600)
    elif damage == "nonempty_lock":
        path = jobs / "runner.lock"
        path.write_text("unrecognized lock data", encoding="ascii")
        path.chmod(0o600)
    else:
        path = jobs / "unexpected.txt"
        path.write_text("synthetic unknown file", encoding="ascii")
        path.chmod(0o600)
    with pytest.raises(Problem):
        check_worker_drained(worker_home)


@pytest.mark.skipif(os.name != "posix", reason="POSIX exclusive runner lock")
def test_worker_drain_rejects_active_runner_lock(tmp_path, monkeypatch):
    import fcntl

    from scripts.library_migration import check_worker_drained

    worker_home, _service = drained_worker_home(tmp_path, monkeypatch, heartbeat=True)
    lock_path = worker_home / "disk/jobs/runner.lock"
    lock = lock_path.open("a+")
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with pytest.raises(Problem):
            check_worker_drained(worker_home)
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
    check_worker_drained(worker_home)


def test_legacy_upgrade_client_action_is_removed(tmp_path, monkeypatch):
    import scripts.library_service as host

    home = tmp_path.resolve() / "private"
    with pytest.raises(SystemExit):
        invoke(host, monkeypatch, home, "upgrade-client")


def test_new_service_and_settings_modules_do_not_depend_on_phone_scripts():
    service = module("scripts.library_service")
    settings = module("hydrolitagent.library_service.settings")
    for imported in (service, settings):
        source = Path(imported.__file__).read_text(encoding="utf-8")
        assert "scripts.daoyuan_library" not in source
        assert "scripts.hermes_video_preflight" not in source
