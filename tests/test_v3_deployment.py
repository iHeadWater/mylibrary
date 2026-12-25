"""V3 deployment boundaries and the shared streamed attachment transport."""

import importlib
import inspect
from pathlib import Path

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
    assert mount["source"].endswith("/clients/desktop")
    assert mount["target"] == "/client" and mount["read_only"] is True
    assert "gateway" not in str(cfg).lower()
    for service in services.values():
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert "ports" not in service and "docker.sock" not in str(service)


def test_worker_overlay_requires_explicit_api_enablement():
    cfg = compose("compose.library-worker.yml")
    api = cfg["services"]["mylibrary"]
    assert api["environment"]["MYLIBRARY_WORKER"] == "1"
    assert api["build"]["dockerfile"] == "docker/Dockerfile.library"
    worker = cfg["services"].get("worker")
    assert worker is not None
    assert "8765" in str(worker)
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
    assert services["gateway-a"]["environment"]["MYLIBRARY_GATEWAY_SUBJECT"] == services[
        "gateway-b"
    ]["environment"]["MYLIBRARY_GATEWAY_SUBJECT"]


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
    assert "scripts.hermes_video_preflight" not in host_text
    assert "/opt/data/profiles/daoyuan" not in host_text
    assert "HERMES_" not in host_text


def transfer_api():
    try:
        return importlib.import_module("hydrolitagent.library_service.transfer")
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-03 RED: shared streamed transfer module is missing: {exc}")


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
            {"X-MyLibrary-Subject": "b" * 64},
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


def test_transfer_client_module_has_no_legacy_script_dependency():
    transfer = transfer_api()
    text = Path(inspect.getfile(transfer)).read_text(encoding="utf-8")
    assert "scripts.hermes_video_preflight" not in text
    assert "scripts.daoyuan_library" not in text
