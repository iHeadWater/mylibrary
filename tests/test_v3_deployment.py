"""V3 deployment boundaries and the shared streamed attachment transport."""

import hashlib
import importlib
import inspect
import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hydrolitagent.common import Problem

ROOT = Path(__file__).resolve().parents[1]


def compose(name):
    path = ROOT / "docker" / name
    if not path.is_file():
        pytest.fail(f"QA-03 RED: required deployment file is missing: docker/{name}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_public_library_compose_keeps_desktop_read_only_and_gateway_separate():
    cfg = compose("compose.library.yml")
    services = cfg["services"]
    assert set(services) == {"mylibrary", "pc"}
    pc = services["pc"]
    assert pc["profiles"] == ["tools"]
    assert len(pc["volumes"]) == 1
    mount = pc["volumes"][0]
    assert mount["source"] == "${LIBRARY_HOME:?}/clients/${LIBRARY_PROBE_ID:-desktop}"
    assert mount["target"] == "/client" and mount["read_only"] is True
    assert "gateway" not in str(cfg).lower()
    for service in services.values():
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "ports" not in service and "docker.sock" not in str(service)
    assert cfg["networks"]["access"]["internal"] is True


def test_host_parser_accepts_explicit_remote_worker_client_without_starting_compose():
    host = importlib.import_module("scripts.library_service")
    config = host._parser().parse_args(
        ["up", "--publish", "--worker", "--worker-client", "/private/worker.json"]
    )
    assert config.worker_client == Path("/private/worker.json")


def test_host_main_rejects_invalid_remote_worker_combinations_before_host_calls(
    tmp_path, monkeypatch, capsys
):
    host = importlib.import_module("scripts.library_service")
    absolute = str(tmp_path.resolve() / "worker.json")
    cases = (
        ["up", "--publish", "--worker-client", absolute],
        ["up", "--worker", "--worker-client", absolute],
        ["up", "--publish", "--worker", "--worker-client", "relative/worker.json"],
        ["smoke", "--publish", "--worker", "--worker-client", absolute],
    )
    monkeypatch.setattr(
        host, "run", lambda *args, **kwargs: pytest.fail("invalid args reached host.run")
    )
    monkeypatch.setattr(
        host.subprocess,
        "run",
        lambda *args, **kwargs: pytest.fail("invalid args reached Compose"),
    )
    for arguments in cases:
        monkeypatch.setattr(sys, "argv", ["library_service", *arguments])
        with pytest.raises(SystemExit) as stopped:
            host.main()
        assert stopped.value.code == 2
        assert "worker-client" in capsys.readouterr().err


def _require_worker_client_stack_keyword(host):
    signature = inspect.signature(host.stack)
    if "worker_client" not in signature.parameters:
        pytest.fail("R2 RED: host.stack lacks the worker_client keyword")
    assert list(signature.parameters)[:7] == [
        "home", "action", "pc", "build", "publish", "worker", "multi_client"
    ]
    parameter = signature.parameters["worker_client"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY and parameter.default is None


def test_stack_uses_remote_worker_overlay_and_passes_only_private_client_path(
    tmp_path, monkeypatch
):
    home = tmp_path.resolve() / "home"
    host, calls = _fake_host_stack(
        home, monkeypatch, {"ok": True, "api_version": 1, "total": 2}
    )
    _require_worker_client_stack_keyword(host)
    monkeypatch.setattr(host, "prepare_publisher", lambda _home, _cfg: None)
    worker_client = tmp_path.resolve() / "worker-client.json"
    worker_client.write_text(
        json.dumps({"origin": "https://worker.example.org:8765", "token": "a" * 64}),
        encoding="utf-8",
    )
    worker_client.chmod(0o600)

    result = host.stack(
        home, "up", False, False, True, None, worker_client=worker_client
    )
    assert result["total"] == 2
    up_args, up_env = next((args, env) for args, env in calls if "up" in args)
    probe_args, env = next((args, env) for args, env in calls if "run" in args)
    assert any("compose.library-worker-remote.yml" in arg for arg in up_args)
    assert any("compose.library-worker-remote.yml" in arg for arg in probe_args)
    assert env["LIBRARY_WORKER_CLIENT"] == str(worker_client)
    assert "LIBRARY_WORKER_NETWORK" not in env
    assert "a" * 64 not in str(up_args) + str(up_env) + str(probe_args) + str(env)
    assert "worker-mini" not in str(up_args) + str(probe_args)


def test_check_rejects_remote_worker_client_before_compose(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "home"
    host, calls = _fake_host_stack(
        home, monkeypatch, {"ok": True, "api_version": 1, "total": 2}
    )
    worker_client = tmp_path.resolve() / "worker-client.json"
    worker_client.write_text(
        json.dumps({"origin": "https://worker.example.org:8765", "token": "a" * 64}),
        encoding="utf-8",
    )
    worker_client.chmod(0o600)
    with pytest.raises(Problem, match="INVALID_REQUEST"):
        host.stack(home, "check", False, False, True, None, worker_client=worker_client)
    assert calls == []


@pytest.mark.parametrize("config", ["missing", "http"])
def test_stack_rejects_missing_or_non_https_remote_worker_client_before_compose(
    tmp_path, monkeypatch, config
):
    home = tmp_path.resolve() / "home"
    host, calls = _fake_host_stack(
        home, monkeypatch, {"ok": True, "api_version": 1, "total": 2}
    )
    _require_worker_client_stack_keyword(host)
    monkeypatch.setattr(host, "prepare_publisher", lambda _home, _cfg: None)
    worker_client = tmp_path.resolve() / "worker-client.json"
    if config == "http":
        worker_client.write_text(
            json.dumps({"origin": "http://worker.example.org:8765", "token": "a" * 64}),
            encoding="utf-8",
        )
        worker_client.chmod(0o600)
    with pytest.raises(Problem, match="INVALID_NODE_CONFIG"):
        host.stack(
            home, "up", False, False, True, None, worker_client=worker_client
        )
    assert calls == []


def test_remote_worker_client_overlay_uses_a_project_owned_egress_network():
    cfg = compose("compose.library-worker-remote.yml")
    services = cfg["services"]
    assert set(services) == {"mylibrary", "publisher"}
    api = services["mylibrary"]
    publisher = services["publisher"]
    assert api.get("environment", {}).get("MYLIBRARY_WORKER") == "1"
    assert "LIBRARY_WORKER_CLIENT" not in api.get("environment", {})
    assert "worker_remote" in publisher["networks"]
    mounts = {mount["target"]: mount for mount in publisher["volumes"]}
    assert set(mounts) == {"/publish/worker.json"}
    assert mounts["/publish/worker.json"]["read_only"] is True
    assert mounts["/publish/worker.json"]["bind"]["create_host_path"] is False
    assert cfg["networks"]["worker_remote"] == {}
    assert "LIBRARY_WORKER_NETWORK" not in str(cfg)
    assert "mylibrary-mini_access" not in str(cfg["networks"]).lower()
    assert all("ports" not in service for service in services.values())
    assert "worker" not in api.get("networks", [])


def test_worker_mini_guide_keeps_remote_client_and_gateway_boundaries_explicit():
    guide = (ROOT / "scripts/worker_mini.md").read_text(encoding="utf-8").lower()
    assert "worker.json" in guide
    assert "mylibrary-mini_access" in guide
    assert "publisher" in guide
    assert "mcp" in guide


def _fake_host_stack(home, monkeypatch, response):
    host = importlib.import_module("scripts.library_service")
    if not shutil.which("openssl"):
        pytest.skip("temporary host TLS setup requires local openssl")
    host.provision(home)
    home.parent.chmod(0o700)
    home.chmod(0o700)
    for path in home.rglob("*"):
        if path.is_dir():
            path.chmod(0o700)
        elif path.is_file():
            path.chmod(0o600)
    home_info = home.lstat()
    assert not home.is_symlink() and home.resolve(strict=True) == home
    if os.name == "posix":
        assert home_info.st_mode & 0o077 == 0
        assert home_info.st_uid == os.getuid()
        from hydrolitagent.library_service import settings

        try:
            settings.private(home, directory=True)
        except Problem:
            pytest.fail(
                f"synthetic host directory is not private: mode={home_info.st_mode & 0o777:o} "
                f"owner={home_info.st_uid} current={os.getuid()} resolved={home.resolve(strict=True)}"
            )
    mini = SimpleNamespace(
        PROJECT="mylibrary-mini",
        compose_env=lambda _home, smoke: {"LIBRARY_PROBE_ID": "untrusted-env"},
        local_endpoint=lambda: "unix:///synthetic/docker.sock",
    )
    monkeypatch.setattr(host, "_worker_service", lambda: mini)
    monkeypatch.setattr(host, "preflight", lambda _home: {"vault": "sample"})
    if not hasattr(host.os, "getuid"):
        monkeypatch.setattr(host.os, "getuid", lambda: 1000, raising=False)
    if not hasattr(host.os, "getgid"):
        monkeypatch.setattr(host.os, "getgid", lambda: 1000, raising=False)
    calls = []

    def fake_compose(args, *, env, check, stdout=None):
        calls.append((list(args), dict(env)))
        return SimpleNamespace(stdout=json.dumps(response).encode("utf-8"))

    monkeypatch.setattr(host.subprocess, "run", fake_compose)
    return host, calls


def _synthetic_probe_clients(host, home, *, next_client=False):
    server = home / "server"
    registry = json.loads((server / "clients.json").read_bytes())
    for record in registry["clients"]:
        if record["id"] == "desktop":
            record["enabled"] = False
    if next_client:
        desktop = json.loads((home / "clients/desktop/client.json").read_bytes())
        for client_id, token in (("local-next", "a" * 64), ("local-alpha", "b" * 64)):
            registry["clients"].append(
                host.clients.record(client_id, "local", token, [host.auth.TOPICS_READ])
            )
            folder = home / "clients" / client_id
            folder.mkdir(mode=0o700)
            host.clients.write_json(
                folder / "client.json",
                host.clients.client_doc(desktop["vault"], token, desktop["ca_pem"]),
            )
    host.clients.write_json(
        server / "clients.json", host.clients.registry_doc(registry["clients"])
    )
    host.clients.validate_layout(home)


def test_host_probe_selects_first_enabled_local_reader_not_external_env(
    tmp_path, monkeypatch
):
    home = tmp_path.resolve() / "home"
    host, calls = _fake_host_stack(
        home, monkeypatch, {"ok": True, "api_version": 1, "total": 2}
    )
    _synthetic_probe_clients(host, home, next_client=True)
    result = host.stack(home, "check", False, False, False, None)
    assert result["total"] == 2
    run = next((args, env) for args, env in calls if "run" in args)
    assert run[1]["LIBRARY_PROBE_ID"] == "local-alpha"


def test_host_without_local_reader_reports_health_only(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "home"
    host, calls = _fake_host_stack(
        home,
        monkeypatch,
        {"ok": True, "api_version": 1, "check": "health_only"},
    )
    _synthetic_probe_clients(host, home)
    result = host.stack(home, "check", False, False, False, None)
    assert result == {"ok": True, "api_version": 1, "check": "health_only"}
    assert any("health" in args for args, _env in calls)


def test_host_query_failure_does_not_fall_back_to_health_only(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "home"
    host, calls = _fake_host_stack(
        home,
        monkeypatch,
        {"ok": False, "error": "FORBIDDEN"},
    )
    with pytest.raises(Problem):
        host.stack(home, "check", False, False, False, None)
    assert len(calls) == 1
    assert "health" not in calls[0][0]


def test_pc_port_is_explicit_loopback_only():
    cfg = compose("compose.library-pc.yml")
    service = cfg["services"]["mylibrary"]
    assert service["ports"] == ["127.0.0.1:8766:8766"]
    assert "pc_port" in service["networks"]
    assert cfg["networks"]["pc_port"] == {}


def test_worker_overlay_requires_explicit_api_enablement():
    cfg = compose("compose.library-worker.yml")
    services = cfg["services"]
    assert set(services) == {"mylibrary", "publisher"}
    api = services["mylibrary"]
    assert api["environment"]["MYLIBRARY_WORKER"] == "1"
    assert "build" not in api and "ports" not in api
    assert "LIBRARY_WORKER_CLIENT" not in api.get("environment", {})
    assert "/publish/worker.json" not in str(api)
    publisher = services["publisher"]
    assert publisher["networks"] == ["worker"]
    (worker_client,) = publisher["volumes"]
    assert worker_client["target"] == "/publish/worker.json"
    assert worker_client["read_only"] is True
    assert worker_client["bind"]["create_host_path"] is False
    assert cfg["networks"]["worker"]["external"] is True
    assert cfg["networks"]["worker"]["name"] == "${LIBRARY_WORKER_NETWORK:?}"
    assert all("ports" not in service for service in services.values())
    assert "docker.sock" not in str(cfg)


def test_synthetic_smoke_gateways_have_only_their_client_and_gateway_mounts():
    cfg = compose("compose.library-smoke.yml")
    services = cfg["services"]
    assert set(services) == {"gateway-a", "gateway-b"}
    for name, service in services.items():
        assert service["profiles"] == ["tools"]
        mounts = {mount["target"]: mount for mount in service["volumes"]}
        assert set(mounts) == {"/client", "/gateway"}
        assert mounts["/client"]["read_only"] is True
        assert mounts["/gateway"]["read_only"] is True
        assert mounts["/client"]["source"].endswith(f"/clients/{name}")
        assert mounts["/gateway"]["source"].endswith(f"/gateway/{name}")
        assert service["networks"] == ["access"]
        assert "ports" not in service and "docker.sock" not in str(service)
    for service in services.values():
        assert "MYLIBRARY_GATEWAY_SUBJECT" not in service.get("environment", {})


def test_worker_image_and_context_do_not_copy_or_import_legacy_scripts():
    dockerfile = ROOT / "docker/Dockerfile.worker"
    ignore = ROOT / "docker/Dockerfile.worker.dockerignore"
    if not dockerfile.is_file() or not ignore.is_file():
        pytest.fail("QA-03 RED: neutral worker Dockerfile and ignore file are required")
    image = dockerfile.read_text(encoding="utf-8")
    assert "scripts/daoyuan_service.py" not in image
    assert "scripts/hermes_video_preflight.py" not in image
    assert "scripts/worker_service.py" not in image
    package = ROOT / "hydrolitagent/worker"
    old_imports = ("hydrolitagent.daoyuan", "scripts.hermes_video_preflight")
    for path in package.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not any(old in text for old in old_imports), path
    host = ROOT / "scripts/worker_service.py"
    if not host.is_file():
        pytest.fail("QA-03 RED: neutral worker host entry point is missing")
    host_text = host.read_text(encoding="utf-8")
    assert "HERMES_" in host_text
    assert "/opt/data/profiles" in host_text
    assert "/opt/data/profiles/daoyuan" not in host_text
    library_image = (ROOT / "docker/Dockerfile.library").read_text(encoding="utf-8")
    assert "hydrolitagent/daoyuan" not in library_image
    assert "scripts/daoyuan_library.py" not in library_image
    assert "scripts/hermes_video_preflight.py" not in library_image
    worker_ignore_text = ignore.read_text(encoding="utf-8")
    assert worker_ignore_text.splitlines()[0] == "**"
    worker_allowed = [line for line in worker_ignore_text.splitlines() if line.startswith("!")]
    assert "!hydrolitagent/worker/**" in worker_allowed
    assert "!hydrolitagent/storage/**" in worker_allowed
    assert "!hydrolitagent/**" not in worker_allowed
    assert not any(
        line.startswith(("!hydrolitagent/daoyuan", "!scripts/"))
        for line in worker_allowed
    )
    library_ignore = (ROOT / "docker/Dockerfile.library.dockerignore").read_text(
        encoding="utf-8"
    )
    assert library_ignore.splitlines()[0] == "**"
    library_allowed = [line for line in library_ignore.splitlines() if line.startswith("!")]
    assert "!hydrolitagent/library_service/*.py" in library_allowed
    assert "!hydrolitagent/archive/*.py" in library_allowed
    assert "!hydrolitagent/**" not in library_allowed
    assert not any(
        line.startswith(("!hydrolitagent/daoyuan", "!scripts/"))
        for line in library_allowed
    )
    for compose_name in ("compose.worker-mini.yml", "compose.worker.yml"):
        cfg = compose(compose_name)
        build = next(service["build"] for service in cfg["services"].values() if "build" in service)
        assert build["context"] == ".."
        assert build["dockerfile"] == "docker/Dockerfile.worker"


def transfer_api():
    try:
        return importlib.import_module("hydrolitagent.library_service.transfer")
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-03 RED: shared streamed transfer module is missing: {exc}")


def gateway_headers():
    return {
        "X-MyLibrary-Subject": "1" * 64,
        "X-MyLibrary-Session": "2" * 64,
        "X-MyLibrary-Message": "3" * 64,
        "X-MyLibrary-Gateway": "4" * 64,
    }


def test_shared_transfer_contract_keeps_desktop_request_and_gateway_inbox_inputs():
    transfer = transfer_api()
    assert callable(transfer.credentials)
    assert callable(transfer.transfer)
    signature = inspect.signature(transfer.transfer)
    assert list(signature.parameters) == [
        "cfg",
        "context",
        "path",
        "headers",
        "request_id",
        "inbox",
    ]
    assert signature.parameters["headers"].default is None
    assert signature.parameters["request_id"].kind is inspect.Parameter.KEYWORD_ONLY
    assert signature.parameters["inbox"].kind is inspect.Parameter.KEYWORD_ONLY


def test_desktop_upload_without_request_id_is_rejected_before_connection(
    tmp_path, monkeypatch
):
    transfer = transfer_api()
    source = tmp_path / "synthetic.txt"
    source.write_bytes(b"temporary body")
    connected = []

    def no_connection(*_args, **_kwargs):
        connected.append(True)
        pytest.fail("desktop transfer opened a connection without a request id")

    monkeypatch.setattr(transfer.http.client, "HTTPSConnection", no_connection)
    with pytest.raises(Problem):
        transfer.transfer(
            {"vault": "sample", "token": "a" * 64}, object(), source
        )
    assert not connected


def test_gateway_upload_requires_explicit_inbox_and_rejects_outside_path(
    tmp_path, monkeypatch
):
    transfer = transfer_api()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"synthetic")

    def no_network(*_args, **_kwargs):
        pytest.fail("transfer reached a network with an out-of-inbox path")

    monkeypatch.setattr(transfer.http.client, "HTTPSConnection", no_network)
    with pytest.raises(Problem):
        transfer.transfer(
            {"vault": "sample", "token": "a" * 64},
            object(),
            outside,
            gateway_headers(),
            inbox=inbox,
        )


def test_gateway_inbox_file_streams_with_four_trusted_headers_and_digest(
    tmp_path, monkeypatch
):
    transfer = transfer_api()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    source = inbox / "synthetic.txt"
    raw = b"temporary upload body"
    source.write_bytes(raw)
    observed = {}

    class Response:
        status = 200

        def read(self, _size=-1):
            return json.dumps(
                {"ok": True, "api_version": 1, "vault": "sample", "job": "a" * 20}
            ).encode()

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, method, target, body, headers):
            blocks = []
            while True:
                block = body.read(5)
                if not block:
                    break
                blocks.append(block)
            observed.update(method=method, target=target, headers=dict(headers), raw=b"".join(blocks))

        def getresponse(self):
            return Response()

        def close(self):
            pass

    monkeypatch.setattr(transfer.http.client, "HTTPSConnection", Connection)
    result = transfer.transfer(
        {"vault": "sample", "token": "a" * 64},
        object(),
        source,
        gateway_headers(),
        inbox=inbox,
    )
    assert result["ok"] is True
    assert observed["method"] == "POST" and observed["target"] == "/v1/files"
    assert observed["raw"] == raw
    assert all(observed["headers"][key] == value for key, value in gateway_headers().items())
    assert observed["headers"]["Content-Length"] == str(len(raw))
    assert observed["headers"]["X-Content-SHA256"] == hashlib.sha256(raw).hexdigest()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_gateway_inbox_rejects_symlinked_file_without_network(tmp_path, monkeypatch):
    transfer = transfer_api()
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"synthetic")
    link = inbox / "linked.txt"
    link.symlink_to(outside)

    def no_network(*_args, **_kwargs):
        pytest.fail("transfer reached network with a symlinked inbox file")

    monkeypatch.setattr(transfer.http.client, "HTTPSConnection", no_network)
    with pytest.raises(Problem):
        transfer.transfer(
            {"vault": "sample", "token": "a" * 64},
            object(),
            link,
            gateway_headers(),
            inbox=inbox,
        )


def test_streamed_upload_uses_v1_files_and_refuses_mid_transfer_change(
    tmp_path, monkeypatch
):
    transfer = transfer_api()
    source = tmp_path / "sample.txt"
    source.write_bytes(b"x" * (256 * 1024))
    observed = {}

    class Connection:
        def __init__(self, *_args, **_kwargs):
            pass

        def request(self, method, target, body, headers):
            observed.update(method=method, target=target, headers=headers)
            assert hasattr(body, "read"), "upload body must be streamed"
            assert body.read(128 * 1024)
            with source.open("ab") as changed:
                changed.write(b"changed")
            body.read(128 * 1024)

        def close(self):
            pass

    monkeypatch.setattr(transfer.http.client, "HTTPSConnection", Connection)
    with pytest.raises(Problem, match="ATTACHMENT_CHANGED"):
        transfer.transfer(
            {"vault": "sample", "token": "a" * 64},
            object(),
            source,
            request_id="desktop-upload-1",
        )
    assert observed["method"] == "POST" and observed["target"] == "/v1/files"
    assert observed["headers"]["X-MyLibrary-Request"] == "desktop-upload-1"


def test_publish_file_preview_and_multi_client_write_share_synthetic_identity(
    tmp_path, monkeypatch
):
    from hydrolitagent.library_service import check

    subject = "7" * 64
    cfg_a = {"vault": "sample", "token": "1" * 64}
    cfg_b = {"vault": "sample", "token": "2" * 64}
    client_a = check.GatewayClient(
        cfg_a, object(), {"gateway_token": "3" * 64, "subject_id": subject}
    )
    client_b = check.GatewayClient(
        cfg_b, object(), {"gateway_token": "4" * 64, "subject_id": subject}
    )
    assert client_a is not client_b and client_a.gateway != client_b.gateway
    monkeypatch.setattr(check, "_gateway_client", lambda: client_b)
    original_path = Path
    monkeypatch.setattr(
        check,
        "Path",
        lambda value: tmp_path / "inbox" if str(value) == "/tmp/inbox" else original_path(value),
    )
    events = []
    topic_saved = {"status": "saved", "topic": "delta"}
    topic_draft = {"job": "a" * 20, "confirmation": "b" * 64}
    file_draft = {"job": "c" * 20, "confirmation": "d" * 64}
    topic_preview_message = []
    uploads = []

    async def fake_mcp(cfg, _context, headers, tool=None, args=None):
        events.append((cfg["token"], tool, dict(headers), dict(args or {})))
        if tool is None:
            return ["list_topics", "get_topic", "get_topic_route", "search_topics"]
        if cfg["token"] == cfg_a["token"] and tool == "preview_change" and "new_topic" in (args or {}):
            topic_preview_message.append(headers["X-MyLibrary-Message"])
            return topic_draft
        if cfg["token"] == cfg_b["token"] and tool == "preview_change":
            raise Problem("FORBIDDEN")
        if tool == "preview_change":
            return file_draft
        if (
            tool == "commit_change"
            and topic_preview_message
            and headers["X-MyLibrary-Message"] == topic_preview_message[0]
        ):
            raise Problem("CONFIRMATION_REQUIRED")
        if tool == "get_receipt":
            return topic_saved
        return {"ok": True, "vault": "sample", "api_version": 1}

    monkeypatch.setattr(check, "_mcp", fake_mcp)
    monkeypatch.setattr(check.GatewayClient, "approve", lambda *_args, **_kwargs: None)

    class StopAfterFilePreview(Exception):
        pass

    def saved_commit(_client, _draft, label):
        if label == "topic-save":
            return topic_saved
        raise StopAfterFilePreview

    monkeypatch.setattr(check, "_saved_commit", saved_commit)

    def fake_transfer(_cfg, _context, path, headers, *, inbox):
        uploads.append(dict(headers))
        assert Path(path).is_relative_to(inbox)
        assert set(headers) == {
            "X-MyLibrary-Subject",
            "X-MyLibrary-Session",
            "X-MyLibrary-Message",
            "X-MyLibrary-Gateway",
        }
        return {"status": "uploaded", "job": "e" * 20}

    monkeypatch.setattr(check.transfer, "transfer", fake_transfer)
    with pytest.raises(StopAfterFilePreview):
        check.publish(client_a)
    assert check.multi_check() == {"ok": True, "isolated": True}
    topic_preview = next(
        event for event in events if event[0] == cfg_a["token"] and event[1] == "preview_change"
        and "new_topic" in event[3]
    )
    file_preview = next(
        event for event in events if event[0] == cfg_a["token"] and event[1] == "preview_change"
        and "attachment" in event[3]
    )
    multi_write = next(
        event for event in events
        if event[0] == cfg_b["token"]
        and event[1] == "preview_change"
        and event[2]["X-MyLibrary-Message"] == topic_preview[2]["X-MyLibrary-Message"]
    )
    assert topic_preview[2]["X-MyLibrary-Message"] == topic_preview_message[0]
    assert topic_preview[2]["X-MyLibrary-Session"] == multi_write[2]["X-MyLibrary-Session"]
    assert topic_preview[2]["X-MyLibrary-Message"] == multi_write[2]["X-MyLibrary-Message"]
    assert topic_preview[2]["X-MyLibrary-Gateway"] != multi_write[2]["X-MyLibrary-Gateway"]
    assert uploads[0]["X-MyLibrary-Session"] == topic_preview[2]["X-MyLibrary-Session"]
    assert uploads[0]["X-MyLibrary-Gateway"] == topic_preview[2]["X-MyLibrary-Gateway"]
    assert file_preview[3]["attachment"] == "e" * 20
    assert file_preview[3]["topic"] == "river"


def test_transfer_client_module_has_no_legacy_script_dependency():
    transfer = transfer_api()
    text = Path(inspect.getfile(transfer)).read_text(encoding="utf-8")
    assert "scripts.hermes_video_preflight" not in text
    assert "scripts.daoyuan_library" not in text
