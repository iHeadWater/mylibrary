"""No model, real queue, downloader, vault, or network is needed here."""

import json
import os
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient

from hydrolitagent.video_service import _api, auth, server

URL = "https://youtu.be/X4SyCMN4P8Y"
CANONICAL = "https://www.youtube.com/watch?v=X4SyCMN4P8Y"
CLIENT = secrets.token_hex(32)
RELAY = secrets.token_hex(32)
PC = {
    "Authorization": "Bearer " + CLIENT,
    "Accept": "application/json, text/event-stream",
}
BOT = {**PC, "Authorization": "Bearer " + RELAY}
APPROVAL = {"event_id": "user-event-1", "confirmation": "challenge"}


class VideoError(Exception):
    pass


@pytest.fixture
def jobs(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "hydrolitagent.video_service.errors",
        SimpleNamespace(VideoError=VideoError),
    )
    jobs = Mock()
    jobs.get.side_effect = lambda client, job: {"job": job, "owner": client}
    jobs.submit.return_value = {"job": "first", "status": "needs_consent"}
    jobs.approve.return_value = {"job": "first", "status": "needs_consent"}
    jobs.authorize.return_value = {"job": "first", "status": "queued"}
    jobs.preview.return_value = {"markdown": "page", "images": [1], "next": 24}
    jobs.image.return_value = {"name": "001.jpg", "image": 1, "jpeg": "/9j/2Q=="}
    jobs.cancel.return_value = {"job": "first", "status": "cancelled"}
    return jobs


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "clients.json"
    path.write_text(
        json.dumps({"pc": {"token": CLIENT}, "bot": {"token": RELAY, "relay": True}})
    )
    if os.name == "nt":
        import win32api
        import win32security as security

        token = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
        sid = security.GetTokenInformation(token, security.TokenUser)[0]
        acl = security.ACL()
        acl.AddAccessAllowedAce(security.ACL_REVISION, 0x1F01FF, sid)
        security.SetNamedSecurityInfo(
            str(path),
            security.SE_FILE_OBJECT,
            security.DACL_SECURITY_INFORMATION
            | security.PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            acl,
            None,
        )
    else:
        path.chmod(0o600)
    monkeypatch.setenv("MYLIBRARY_VIDEO_CLIENTS_FILE", str(path))
    return path


@pytest.fixture
def http(config, jobs):
    with TestClient(
        server.create_app(jobs), base_url="http://127.0.0.1:8767"
    ) as client:
        yield client


def mcp(transport, name=None, headers=PC, **args):
    response = transport.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call" if name else "tools/list",
            "params": {"name": name, "arguments": args} if name else {},
        },
    )
    assert response.status_code == 200
    return response.json()["result"]


def test_bad_configuration_fails_closed(config, monkeypatch):
    if os.name != "nt":
        config.chmod(0o644)
        with pytest.raises(ValueError, match="INVALID_AUTH_CONFIG"):
            auth.load_clients()
        config.chmod(0o600)
    for invalid in [
        {},
        [],
        {"pc": {"token": "x" * 64}},
        {"pc": {"token": CLIENT, "relay": "true"}},
        {"pc": {"token": CLIENT, "extra": 1}},
        {"local": {"token": CLIENT}},
        {"pc": {"token": CLIENT}, "bot": {"token": CLIENT}},
    ]:
        config.write_text(json.dumps(invalid))
        with pytest.raises(ValueError, match="INVALID_AUTH_CONFIG"):
            auth.load_clients()
    config.write_text(f'{{"pc":{{"token":"{CLIENT}","token":"{RELAY}"}}}}')
    with pytest.raises(ValueError, match="INVALID_AUTH_CONFIG"):
        auth.load_clients()
    monkeypatch.delenv("MYLIBRARY_VIDEO_CLIENTS_FILE")
    with pytest.raises(ValueError, match="INVALID_AUTH_CONFIG"):
        server.create_app(None)


def test_only_health_is_public(http, jobs):
    assert http.get("/healthz").json()["ok"]
    for path in ["/mcp", "/v1/jobs", "/v1/jobs/first/approve", "/unknown"]:
        assert http.post(path).status_code == 401
        assert (
            http.post(path, headers={"Authorization": "Bearer wrong"}).status_code
            == 401
        )
        assert http.post(path, headers=[*PC.items(), *BOT.items()]).status_code == 401
    for header in [{"Origin": "null"}, {"Host": "other"}]:
        assert http.get("/v1/jobs/first", headers={**PC, **header}).status_code == 403
    for path in ["/mcp", "/v1/jobs"]:
        assert (
            http.post(
                path, headers=PC, content=iter([b"x" * _api.MAX_REQUEST, b"x"])
            ).status_code
            == 413
        )
    assert not jobs.mock_calls


def test_mcp_and_http_identity_and_image(http, jobs):
    tools = mcp(http)["tools"]
    assert {t["name"] for t in tools} == {
        "check_video_environment",
        "get_video_info",
        "submit_video_job",
        "download_video",
        "get_video_job",
        "read_video_image",
        "read_video_preview",
        "cancel_video_job",
        "authorize_video_job",
    }
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)

    def read(headers):
        data = mcp(http, "get_video_job", headers, job="first")["structuredContent"]
        assert data == http.get("/v1/jobs/first", headers=headers).json()
        return data["owner"]

    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(read, [PC, BOT] * 4)) == ["pc", "bot"] * 4
    result = mcp(http, "read_video_image", job="first", image=1)
    assert result["content"][1]["mimeType"] == "image/jpeg"
    assert "jpeg" not in result["structuredContent"]
    assert (
        result["content"][1]["data"]
        == http.get("/v1/jobs/first/images/1", headers=PC).json()["jpeg"]
    )
    jobs.image.assert_called_with(client="pc", job="first", image=1)


def test_requests(http, jobs):
    args = {"url": URL, "request_id": "req"}
    assert (
        http.post("/v1/jobs", headers=PC, json=args).json()["status"] == "needs_consent"
    )
    jobs.submit.assert_called_with(
        client="pc", kind="video", request_id="req", url=CANONICAL
    )
    assert http.post("/v1/videos/download", headers=BOT, json=args).status_code == 200
    jobs.submit.assert_called_with(
        client="bot", kind="download", request_id="req", url=CANONICAL
    )
    assert http.get("/v1/jobs/first/preview?offset=15", headers=PC).json()["next"] == 24
    jobs.preview.assert_called_once_with(client="pc", job="first", offset=15)
    assert (
        http.post("/v1/jobs/first/cancel", headers=PC).json()["status"] == "cancelled"
    )
    jobs.cancel.assert_called_once_with(client="pc", job="first")


def test_modes_are_shared_between_http_and_mcp_with_no_model_selection(http, jobs):
    args = {"url": URL, "request_id": "batch", "modes": ["brief", "podcast"]}
    listed = {t["name"]: t["inputSchema"] for t in mcp(http)["tools"]}
    assert "modes" not in listed["submit_video_job"]["required"]
    assert "modes" in listed["submit_video_job"]["properties"]
    assert "modes" not in listed["download_video"]["properties"]
    assert mcp(http, "submit_video_job", **args)["structuredContent"] == http.post(
        "/v1/jobs", headers=PC, json=args
    ).json()
    jobs.submit.assert_called_with(
        client="pc", kind="video", request_id="batch", url=CANONICAL, modes=args["modes"]
    )
    assert http.get("/v1/jobs/first/preview?offset=6&mode=brief", headers=PC).status_code == 200
    jobs.preview.assert_called_with(client="pc", job="first", mode="brief", offset=6)
    assert http.get("/v1/jobs/first/images/1?mode=podcast", headers=PC).status_code == 200
    jobs.image.assert_called_with(client="pc", job="first", mode="podcast", image=1)
    for query in ["mode=brief&mode=lecture", "mode=bad", "model=custom"]:
        assert http.get("/v1/jobs/first/preview?" + query, headers=PC).status_code == 400


def test_relay_only_approval_separate_authorization(http, jobs):
    path = "/v1/jobs/first/approve"
    assert http.post(path, headers=PC, json=APPROVAL).status_code == 403
    for body in [
        {"confirmation": "challenge"},
        {**APPROVAL, "client": "pc"},
        {**APPROVAL, "event_id": "challenge"},
        {**APPROVAL, "job": "other"},
    ]:
        assert http.post(path, headers=BOT, json=body).status_code == 400
    assert mcp(http, _api.APPROVE, BOT, job="first", **APPROVAL)["isError"]
    jobs.approve.assert_not_called()
    assert http.post(path, headers=BOT, json=APPROVAL).status_code == 200
    jobs.approve.assert_called_once_with(
        client="bot", job="first", via="relay", **APPROVAL
    )
    jobs.authorize.assert_not_called()
    assert (
        http.post(
            "/v1/jobs/first/authorize", headers=BOT, json={"confirmation": "challenge"}
        ).status_code
        == 200
    )
    jobs.authorize.assert_called_once_with(
        client="bot", job="first", confirmation="challenge"
    )


def test_reject_untrusted_options(http, jobs):
    for extra in [
        {"client": "bot"},
        {"proxy": "p"},
        {"work_dir": "path"},
        {"kind": "download"},
        {"url": "file:///video"},
    ]:
        body = {"url": URL, "request_id": "req", **extra}
        assert http.post("/v1/jobs", headers=PC, json=body).status_code == 400
        assert mcp(http, "submit_video_job", **body)["isError"]
    assert mcp(http, "read_video_image", job="first", image=True)["isError"]
    for suffix in [
        "?client=bot",
        "/preview?offset=0&offset=1",
        "/preview?offset=-1",
        "/images/0",
        "/images/abc",
    ]:
        assert http.get("/v1/jobs/first" + suffix, headers=PC).status_code == 400
    assert not jobs.mock_calls


def test_sanitized_metadata_diagnostics_errors(http, jobs, monkeypatch, caplog):
    metadata = Mock(
        return_value={
            "id": "X4SyCMN4P8Y",
            "title": "Title",
            "duration": 20,
            "url": "signed",
        }
    )
    monkeypatch.setattr(_api.download, "metadata", metadata)
    info = http.post("/v1/videos/info", headers=PC, json={"url": URL}).json()
    metadata.assert_called_once_with("youtube-X4SyCMN4P8Y")
    assert info["url"] == CANONICAL and "signed" not in str(info)
    assert mcp(http, "get_video_info", url=URL)["structuredContent"] == info
    monkeypatch.setattr(
        _api.download,
        "diagnostics",
        lambda: {"ok": True, "ffmpeg": "private path"},
        raising=False,
    )
    assert mcp(http, "check_video_environment")["structuredContent"]["ffmpeg"] is True
    jobs.get.side_effect = VideoError("JOB_NOT_FOUND")
    assert http.get("/v1/jobs/first", headers=PC).json()["error"] == "JOB_NOT_FOUND"
    jobs.get.side_effect = RuntimeError(CLIENT)
    assert (
        mcp(http, "get_video_job", job="first")["structuredContent"]["error"]
        == "VIDEO_ERROR"
    )
    assert CLIENT not in caplog.text
