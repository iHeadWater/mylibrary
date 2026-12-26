"""QA-02B T05 RED: unified library service over the shared client registry.

The service must replace the legacy PC/phone token pair with one /mcp endpoint
authenticated by the registry from batch 1. It keeps the four read-only topic
tools, adds the three note tools through Library.read, routes writable tools to
the publisher, exposes streaming uploads on /v1/files and independent approval
events on /v1/approvals. Read-only runs must not import the publisher stack.
"""

import copy
import hashlib
import json
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import pytest
from starlette.testclient import TestClient

from hydrolitagent.library_service import auth, server
from hydrolitagent.library_service.catalog import Library

REPO = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
VAULT = "demo"
MARKER = "mcp-id"
PC_TOKEN = "a" * 64
GW_TOKEN = "b" * 64
GW2_TOKEN = "c" * 64
GW_GATEWAY = "1" * 64
GW2_GATEWAY = "2" * 64
SUBJECT = "d" * 64
SUBJECT2 = "3" * 64
SESSION = "e" * 64
SESSION2 = "4" * 64
MESSAGE = "f" * 64
MESSAGE2 = "5" * 64
APPROVAL_MESSAGE = "6" * 64
JOB = "ab" * 10
CONFIRMATION = "c" * 64
URL = "https://example.org/flood?id=7"
VIDEO_URL = "https://youtu.be/Ab_cd-0123Z"
VIDEO_ID = "youtube-Ab_cd-0123Z"
LINK = {"url": "https://example.org/work", "title": "Work"}
ALL_PERMISSIONS = [
    "topics.read",
    "notes.read",
    "archive.write",
    "worker.execute",
]
TOPIC_TOOLS = {
    "list_topics",
    "get_topic",
    "get_topic_route",
    "search_topics",
}
NOTE_TOOLS = {
    "read_web_note",
    "read_video_note",
    "list_recent_videos",
}
COMPUTE_TOOLS = {
    "check_worker",
    "submit_job",
    "authorize_job",
    "read_preview",
    "read_image",
    "release_job",
}
WRITE_TOOLS = {
    "preserve_file",
    "preview_change",
    "commit_change",
    "pending_change",
    "get_receipt",
}
MUTATING_TOOLS = {
    "preserve_file",
    "preview_change",
    "commit_change",
    "submit_job",
    "authorize_job",
    "cancel_job",
    "release_job",
}
MCP_ONLY_FORBIDDEN = {"upload_file", "record_approval"}


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def local_record(client_id="pc", token=PC_TOKEN, permissions=None, enabled=True):
    record = {
        "id": client_id,
        "type": "local",
        "enabled": enabled,
        "token_sha256": digest(token),
    }
    if permissions is not None:
        record["permissions"] = list(permissions)
    return record


def gateway_record(
    client_id="gw",
    token=GW_TOKEN,
    gateway=GW_GATEWAY,
    subject=SUBJECT,
    permissions=None,
):
    return {
        "id": client_id,
        "type": "gateway",
        "enabled": True,
        "permissions": list(permissions or ALL_PERMISSIONS),
        "token_sha256": digest(token),
        "subject_id": subject,
        "gateway_sha256": digest(gateway),
    }


def records():
    return [
        local_record(permissions=ALL_PERMISSIONS),
        gateway_record("gw-a", GW_TOKEN, GW_GATEWAY, SUBJECT, ALL_PERMISSIONS),
        gateway_record(
            "gw-b",
            GW2_TOKEN,
            GW2_GATEWAY,
            SUBJECT2,
            ["topics.read", "notes.read"],
        ),
    ]


def headers(
    *,
    subject=SUBJECT,
    session=SESSION,
    message=MESSAGE,
    gateway=GW_GATEWAY,
):
    return [
        ("X-MyLibrary-Subject", subject),
        ("X-MyLibrary-Session", session),
        ("X-MyLibrary-Message", message),
        ("X-MyLibrary-Gateway", gateway),
    ]


def full_headers(message=MESSAGE, session=SESSION):
    return headers(message=message, session=session)


def first_gateway_headers(message=MESSAGE, session=SESSION):
    return full_headers(message, session)


class FakeBroker:
    def __init__(self):
        self.calls = []

    async def call(self, caller, tool, data, stream=None):
        chunks = None
        if stream is not None:
            chunks = []
            async for chunk in stream:
                chunks.append(chunk)
            chunks = b"".join(chunks)
        self.calls.append(
            {
                "caller": caller,
                "tool": tool,
                "data": copy.deepcopy(data),
                "stream": chunks,
            }
        )
        response = {
            "ok": True,
            "tool": tool,
            "data": data,
            "client_id": caller.client_id,
            "client_type": caller.client_type,
            "subject_id": caller.subject_id,
            "session_id": caller.session_id,
            "message_id": caller.message_id,
            "permissions": sorted(caller.permissions),
        }
        if chunks is not None:
            response["stream_size"] = len(chunks)
        return response


def parse_response(response):
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" not in content_type:
        return response.json()
    events = [
        line[5:].strip()
        for line in response.text.splitlines()
        if line.startswith("data:")
    ]
    assert events, response.text
    return json.loads(events[-1])


def send(
    client,
    token,
    *,
    extra_headers=(),
    method="tools/call",
    params=None,
    raw=None,
    endpoint="/mcp",
    json_body=None,
):
    request_headers = [
        ("Authorization", "Bearer " + token),
        ("Accept", "application/json, text/event-stream"),
        *extra_headers,
    ]
    if raw is not None:
        request_headers.append(("Content-Type", "application/json"))
        response = client.post(endpoint, headers=request_headers, content=raw)
    elif json_body is not None:
        response = client.post(endpoint, headers=request_headers, json=json_body)
    else:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params if params is not None else {},
        }
        response = client.post(endpoint, headers=request_headers, json=payload)
    return response


def tool_result(client, token, name, arguments, *, extra_headers=()):
    response = send(
        client,
        token,
        extra_headers=extra_headers,
        params={"name": name, "arguments": arguments},
    )
    body = parse_response(response)
    if response.status_code != 200:
        return {"isError": True, "http_status": response.status_code, "body": body}
    if "error" in body:
        return {"isError": True, "rpc_error": body["error"]}
    return body["result"]


def tools(client, token, extra_headers=()):
    response = send(
        client,
        token,
        extra_headers=extra_headers,
        method="tools/list",
        params={},
    )
    assert response.status_code == 200, response.text
    body = parse_response(response)
    assert "result" in body, body
    return {tool["name"]: tool for tool in body["result"]["tools"]}


def rpc_body(name, arguments, *, request_id=1):
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


@contextmanager
def running_client(vault, registry, *, broker=None, worker=True):
    library = Library.local(vault, VAULT, MARKER)
    app = server.create_app(
        library, registry, publisher=broker, worker=worker
    )
    with TestClient(app, base_url="https://127.0.0.1:8766") as client:
        yield client


def make_vault(tmp_path):
    from hydrolitagent.capture import archive
    from hydrolitagent.capture.source import draft
    from hydrolitagent.topics import cli, search

    root = tmp_path.resolve() / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/mylibrary.id").write_text(MARKER, encoding="utf-8")
    assert cli.main(["new", "flood", "--title", "Flood", "--vault", str(root), "--json"]) == 0
    assert cli.main(["new", "radar", "--title", "Radar", "--vault", str(root), "--json"]) == 0
    payload = {
        "schema_version": 1,
        "source": {
            "url": URL,
            "title": "Flood evidence",
            "coverage": "full",
            "passages": [{"id": "p1", "text": "River level evidence."}],
        },
        "note": {"summary": "Short summary.", "citations": ["p1"]},
    }
    item = draft(payload)
    entry = next(e for e in search.catalog(root) if e.mapping.slug == "flood")
    assert archive.publish(root, entry, item, dry_run=False)["status"] == "saved"
    folder = root / "sources/videos"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "Video note.md").write_text(
        '---\nsource_id: "video:'
        + VIDEO_ID
        + '"\nplatform: youtube\n---\n\n# Video note\n\nEvidence.\n',
        encoding="utf-8",
    )
    assert cli.main(
        ["add", "flood", VIDEO_URL, "--vault", str(root), "--json"]
    ) == 0
    return root


@pytest.fixture
def vault(tmp_path):
    return make_vault(tmp_path)


def test_healthz_old_routes_closed_and_tools_match_queries(vault):
    broker = FakeBroker()
    reg = auth.Registry(records())
    with running_client(vault, reg, broker=broker) as client:
        assert client.get("/healthz").json() == {"ok": True, "api_version": 1}
        for path in ("/v1/topics", "/v1/file", "/v1/pc-file"):
            response = send(
                client,
                PC_TOKEN,
                endpoint=path,
                raw=b"{}",
                extra_headers=[
                    ("X-MyLibrary-Vault", VAULT),
                    ("X-Filename", "a.txt"),
                    ("X-Content-SHA256", "0" * 64),
                ],
            )
            assert response.status_code >= 400
        assert broker.calls == []

        pc_tools = tools(client, PC_TOKEN)
        gw_a_tools = tools(client, GW_TOKEN, full_headers())
        gw_b_tools = tools(
            client,
            GW2_TOKEN,
            headers(
                subject=SUBJECT2,
                session=SESSION2,
                message=MESSAGE2,
                gateway=GW2_GATEWAY,
            ),
        )
        assert TOPIC_TOOLS | NOTE_TOOLS | COMPUTE_TOOLS | WRITE_TOOLS <= pc_tools.keys()
        assert not (MCP_ONLY_FORBIDDEN & pc_tools.keys())
        assert TOPIC_TOOLS | NOTE_TOOLS | COMPUTE_TOOLS | WRITE_TOOLS <= gw_a_tools.keys()
        assert set(gw_b_tools) == TOPIC_TOOLS | NOTE_TOOLS
        assert not (set(gw_b_tools) & (WRITE_TOOLS | COMPUTE_TOOLS))
        for name in TOPIC_TOOLS | NOTE_TOOLS:
            assert pc_tools[name]["annotations"]["readOnlyHint"] is True
            assert gw_a_tools[name]["annotations"]["readOnlyHint"] is True
        for name in MUTATING_TOOLS:
            assert gw_a_tools[name]["annotations"]["readOnlyHint"] is False

        read_calls = [
            ("list_topics", {"vault": VAULT}),
            ("get_topic", {"vault": VAULT, "slug": "flood"}),
            ("get_topic_route", {"vault": VAULT, "slug": "flood"}),
            ("search_topics", {"vault": VAULT, "query": "Flood"}),
            ("read_web_note", {"vault": VAULT, "url": URL}),
            ("read_video_note", {"vault": VAULT, "video_id": VIDEO_ID}),
            ("list_recent_videos", {"vault": VAULT}),
        ]
        for name, arguments in read_calls:
            pc = tool_result(client, PC_TOKEN, name, arguments)
            gwa = tool_result(client, GW_TOKEN, name, arguments, extra_headers=full_headers())
            gwb = tool_result(
                client,
                GW2_TOKEN,
                name,
                arguments,
                extra_headers=headers(
                    subject=SUBJECT2,
                    session=SESSION2,
                    message=MESSAGE2,
                    gateway=GW2_GATEWAY,
                ),
            )
            assert not pc.get("isError"), (name, pc)
            assert pc["structuredContent"] == gwa["structuredContent"]
            assert pc["structuredContent"] == gwb["structuredContent"]
            assert json.loads(pc["content"][0]["text"]) == pc["structuredContent"]
            assert str(vault) not in json.dumps(pc, ensure_ascii=False)
        assert broker.calls == []

        forbidden = tool_result(
            client,
            GW2_TOKEN,
            "preview_change",
            {"vault": VAULT, "topic": "flood", "link": LINK},
            extra_headers=headers(
                subject=SUBJECT2,
                session=SESSION2,
                message=MESSAGE2,
                gateway=GW2_GATEWAY,
            ),
        )
        assert forbidden["isError"]
        assert broker.calls == []

        for name in MCP_ONLY_FORBIDDEN:
            assert name not in pc_tools
            result = tool_result(client, PC_TOKEN, name, {"vault": VAULT})
            assert result["isError"], (name, result)
        assert broker.calls == []


def test_gateway_context_rotation_and_registry_per_request(vault, monkeypatch):
    broker = FakeBroker()
    reg = auth.Registry(records())
    linked = {"vault": VAULT, "topic": "flood", "link": LINK}

    with running_client(vault, reg, broker=broker) as client:
        bare = tools(client, GW_TOKEN)
        assert set(bare) == TOPIC_TOOLS
        denied = tool_result(client, GW_TOKEN, "read_web_note", {"vault": VAULT, "url": URL})
        assert denied["isError"]
        ok = tool_result(client, GW_TOKEN, "list_topics", {"vault": VAULT})
        assert not ok.get("isError")

        first = tool_result(client, GW_TOKEN, "preview_change", linked, extra_headers=full_headers())
        assert not first.get("isError"), first
        caller = broker.calls[-1]["caller"]
        assert caller.client_type == "gateway"
        assert caller.client_id == "gw-a"
        assert caller.subject_id == SUBJECT
        assert caller.session_id == SESSION
        assert caller.message_id == MESSAGE
        assert caller.permissions == frozenset(ALL_PERMISSIONS)

        second = tool_result(
            client,
            GW_TOKEN,
            "preview_change",
            linked,
            extra_headers=full_headers(message=MESSAGE2, session=SESSION2),
        )
        assert not second.get("isError"), second
        caller2 = broker.calls[-1]["caller"]
        assert caller2.message_id == MESSAGE2 and caller2.session_id == SESSION2
        assert caller2.subject_id == SUBJECT

        before_bad = len(broker.calls)
        bad_headers = [
            headers(subject="0" * 64),
            headers(gateway="0" * 64),
            headers()[:-1],
            headers() + [("X-MyLibrary-Message", MESSAGE)],
            headers() + [("x-mylibrary-subject", SUBJECT)],
            headers(session="short"),
        ]
        original_read = Library.read
        monkeypatch.setattr(
            Library,
            "read",
            lambda *args, **kwargs: pytest.fail("unauthenticated catalog access"),
        )
        for invalid in bad_headers:
            response = send(
                client,
                GW_TOKEN,
                extra_headers=invalid,
                method="tools/list",
                params={},
            )
            assert response.status_code in (401, 403), (invalid, response.text)
        response = send(
            client,
            PC_TOKEN,
            extra_headers=full_headers(),
            method="tools/list",
            params={},
        )
        assert response.status_code in (401, 403)
        response = send(
            client,
            "0" * 64,
            extra_headers=full_headers(),
            method="tools/list",
            params={},
        )
        assert response.status_code in (401, 403)
        monkeypatch.setattr(Library, "read", original_read)
        assert len(broker.calls) == before_bad

    disabled = auth.Registry(
        [
            local_record(permissions=ALL_PERMISSIONS),
            {
                **gateway_record("gw-disabled", GW_TOKEN, GW_GATEWAY, SUBJECT),
                "enabled": False,
            },
        ]
    )
    with running_client(vault, disabled, broker=broker) as client:
        response = send(
            client,
            GW_TOKEN,
            extra_headers=full_headers(),
            method="tools/list",
            params={},
        )
        assert response.status_code in (401, 403)

    state = {"registry": auth.Registry(records())}
    broker2 = FakeBroker()
    with running_client(vault, lambda: state["registry"], broker=broker2) as client:
        before = tool_result(
            client,
            PC_TOKEN,
            "preview_change",
            {**linked, "request_id": "one"},
        )
        assert not before.get("isError"), before
        first_caller = broker2.calls[-1]["caller"]
        assert first_caller.client_id == "pc"

        replacement = auth.Registry(
            [
                local_record("pc-new", PC_TOKEN, ALL_PERMISSIONS),
                *records()[1:],
            ]
        )
        state["registry"] = replacement
        after = tool_result(
            client,
            PC_TOKEN,
            "preview_change",
            {**linked, "request_id": "one"},
        )
        assert not after.get("isError"), after
        second_caller = broker2.calls[-1]["caller"]
        assert second_caller.client_id == "pc-new"
        assert second_caller.subject_id != first_caller.subject_id
        assert second_caller.session_id != first_caller.session_id

        rotated = auth.Registry(
            [
                local_record(permissions=ALL_PERMISSIONS),
                gateway_record("gw-a", "9" * 64, GW_GATEWAY, SUBJECT, ALL_PERMISSIONS),
            ]
        )
        state["registry"] = rotated
        old = send(
            client,
            GW_TOKEN,
            extra_headers=full_headers(),
            method="tools/list",
            params={},
        )
        assert old.status_code in (401, 403)
        new = tools(client, "9" * 64, full_headers())
        assert "preview_change" in new


def test_create_request_identity_and_forged_fields(vault):
    broker = FakeBroker()
    reg = auth.Registry(records())
    with running_client(vault, reg, broker=broker) as client:
        missing = tool_result(
            client,
            PC_TOKEN,
            "preview_change",
            {"vault": VAULT, "topic": "flood", "link": LINK},
        )
        assert missing["isError"] and broker.calls == []

        local = tool_result(
            client,
            PC_TOKEN,
            "preview_change",
            {"vault": VAULT, "topic": "flood", "link": LINK, "request_id": "local-1"},
        )
        assert not local.get("isError"), local
        local_call = broker.calls[-1]
        assert local_call["caller"].client_type == "local"
        assert local_call["caller"].message_id == "local-1"
        assert local_call["data"] == {"vault": VAULT, "topic": "flood", "link": LINK}

        gateway = tool_result(
            client,
            GW_TOKEN,
            "preview_change",
            {"vault": VAULT, "topic": "flood", "link": LINK},
            extra_headers=full_headers(),
        )
        assert not gateway.get("isError"), gateway
        gateway_call = broker.calls[-1]
        assert gateway_call["caller"].message_id == MESSAGE
        assert gateway_call["data"] == {"vault": VAULT, "topic": "flood", "link": LINK}

        before = len(broker.calls)
        local_forgeries = [
            {"request_id": ""},
            {"request_id": "../bad"},
            {"role": "pc"},
            {"session": SESSION},
            {"message_id": MESSAGE},
            {"confirmed": True},
            {"path": "/secret"},
            {"owner": "someone"},
        ]
        for extra in local_forgeries:
            args = {"vault": VAULT, "topic": "flood", "link": LINK, **extra}
            result = tool_result(client, PC_TOKEN, "preview_change", args)
            assert result["isError"], (extra, result)
        gateway_forgeries = [
            {"request_id": "forged"},
            {"role": "pc"},
            {"session": SESSION},
            {"message_id": MESSAGE2},
            {"subject": SUBJECT},
            {"client_id": "gw-a"},
            {"confirmed": True},
            {"path": "/secret"},
            {"owner": "owner"},
            {"vault": "other"},
        ]
        for extra in gateway_forgeries:
            args = {"vault": VAULT, "topic": "flood", "link": LINK, **extra}
            result = tool_result(
                client,
                GW_TOKEN,
                "preview_change",
                args,
                extra_headers=full_headers(),
            )
            assert result["isError"], (extra, result)
        assert len(broker.calls) == before


def test_files_endpoint_streams_and_enforces_identity(vault):
    broker = FakeBroker()
    reg = auth.Registry(records())
    raw = b"abc"
    common = [
        ("X-MyLibrary-Vault", VAULT),
        ("X-Filename", quote("\u6cb3.txt")),
        ("X-Content-SHA256", digest("abc")),
    ]
    with running_client(vault, reg, broker=broker) as client:
        gateway = send(
            client,
            GW_TOKEN,
            endpoint="/v1/files",
            raw=raw,
            extra_headers=[*common, *full_headers()],
        )
        assert gateway.status_code == 200, gateway.text
        body = parse_response(gateway)
        assert body["ok"] and body["tool"] == "upload_file"
        call = broker.calls[-1]
        assert call["caller"].client_type == "gateway"
        assert call["caller"].message_id == MESSAGE
        assert call["stream"] == raw
        assert call["data"] == {
            "vault": VAULT,
            "filename": "\u6cb3.txt",
            "size": 3,
            "sha256": digest("abc"),
        }

        before = len(broker.calls)
        forged = send(
            client,
            GW_TOKEN,
            endpoint="/v1/files",
            raw=raw,
            extra_headers=[
                *common,
                *full_headers(),
                ("X-MyLibrary-Request", "forged"),
            ],
        )
        assert forged.status_code >= 400
        bare = send(
            client,
            GW_TOKEN,
            endpoint="/v1/files",
            raw=raw,
            extra_headers=common,
        )
        assert bare.status_code >= 400
        local_without_request = send(
            client,
            PC_TOKEN,
            endpoint="/v1/files",
            raw=raw,
            extra_headers=common,
        )
        assert local_without_request.status_code >= 400
        for extra in (
            [("X-MyLibrary-Request", "local-upload-1")],
            [("X-MyLibrary-Request", "local-upload-2")],
        ):
            local = send(
                client,
                PC_TOKEN,
                endpoint="/v1/files",
                raw=raw,
                extra_headers=[*common, *extra],
            )
            assert local.status_code == 200, local.text
            call = broker.calls[-1]
            assert call["caller"].client_type == "local"
            assert call["caller"].message_id == extra[0][1]
            assert call["stream"] == raw
        assert len(broker.calls) == before + 2

        before = len(broker.calls)
        for headers_bad in [
            [("X-MyLibrary-Vault", "other"), ("X-Filename", "a.txt"), ("X-Content-SHA256", digest("abc")), *full_headers()],
            [("X-MyLibrary-Vault", VAULT), ("X-Filename", "a.txt"), ("X-Content-SHA256", "z" * 64), *full_headers()],
            [("X-MyLibrary-Vault", VAULT), ("X-Filename", "../a.txt"), ("X-Content-SHA256", digest("abc")), *full_headers()],
            [*common, *full_headers()[:-1]],
        ]:
            response = send(
                client,
                GW_TOKEN,
                endpoint="/v1/files",
                raw=raw,
                extra_headers=headers_bad,
            )
            assert response.status_code >= 400
        assert len(broker.calls) == before


def test_approvals_endpoint_forwards_only_independent_gateway_events(vault):
    broker = FakeBroker()
    reg = auth.Registry(records())
    payload = {
        "vault": VAULT,
        "job": JOB,
        "action": "authorize_job",
        "confirmation": CONFIRMATION,
    }
    with running_client(vault, reg, broker=broker) as client:
        response = send(
            client,
            GW_TOKEN,
            endpoint="/v1/approvals",
            json_body=payload,
            extra_headers=full_headers(message=APPROVAL_MESSAGE),
        )
        assert response.status_code == 200, response.text
        body = parse_response(response)
        assert body["ok"] and body["tool"] == "record_approval"
        call = broker.calls[-1]
        assert call["tool"] == "record_approval"
        assert call["data"] == payload
        assert call["caller"].client_type == "gateway"
        assert call["caller"].message_id == APPROVAL_MESSAGE
        assert call["caller"].subject_id == SUBJECT
        assert call["caller"].session_id == SESSION
        assert call["caller"].permissions == frozenset(ALL_PERMISSIONS)

        before = len(broker.calls)
        for bad_body in [
            {**payload, "preview_message": MESSAGE},
            {**payload, "created": 1},
            {**payload, "message": APPROVAL_MESSAGE},
            {k: v for k, v in payload.items() if k != "confirmation"},
            [payload],
        ]:
            bad = send(
                client,
                GW_TOKEN,
                endpoint="/v1/approvals",
                json_body=bad_body,
                extra_headers=full_headers(message=APPROVAL_MESSAGE),
            )
            assert bad.status_code >= 400, bad_body
        for token, extra in [
            (PC_TOKEN, []),
            (GW_TOKEN, []),
            (GW_TOKEN, full_headers()[:-1]),
            (
                GW2_TOKEN,
                headers(
                    subject=SUBJECT2,
                    session=SESSION2,
                    message=MESSAGE2,
                    gateway=GW2_GATEWAY,
                ),
            ),
        ]:
            bad = send(
                client,
                token,
                endpoint="/v1/approvals",
                json_body=payload,
                extra_headers=extra,
            )
            assert bad.status_code >= 400
        mcp = tool_result(
            client,
            GW_TOKEN,
            "record_approval",
            payload,
            extra_headers=full_headers(),
        )
        assert mcp["isError"]
        assert len(broker.calls) == before


def test_request_body_limits_for_metadata_publish_and_web_note(vault):
    read_only = auth.Registry(records())
    with running_client(vault, read_only, worker=False) as client:
        body = rpc_body("list_topics", {"vault": VAULT})
        padded = body + b" " * (32 * 1024 - len(body) + 1)
        response = send(client, PC_TOKEN, raw=padded)
        assert response.status_code in (400, 413), response.text

    broker = FakeBroker()
    reg = auth.Registry(records())
    with running_client(vault, reg, broker=broker) as client:
        read_body = rpc_body("list_topics", {"vault": VAULT})
        read_padded = read_body + b" " * (32 * 1024 - len(read_body) + 100)
        response = send(client, PC_TOKEN, raw=read_padded)
        assert response.status_code in (400, 413), response.text

        normal_body = rpc_body(
            "preview_change",
            {"vault": VAULT, "topic": "flood", "link": LINK},
        )
        assert len(normal_body) < 32 * 1024
        normal_padded = normal_body + b" " * (64 * 1024 - len(normal_body))
        response = send(client, GW_TOKEN, raw=normal_padded, extra_headers=full_headers())
        assert response.status_code == 200, response.text
        parsed = parse_response(response)
        assert not parsed["result"]["isError"], parsed
        assert len(broker.calls) == 1
        too_large_publish = normal_body + b" " * (128 * 1024 - len(normal_body) + 100)
        response = send(client, GW_TOKEN, raw=too_large_publish, extra_headers=full_headers())
        assert response.status_code in (400, 413), response.text
        assert len(broker.calls) == 1

        def arguments_for(count):
            payload = {
                "schema_version": 1,
                "source": {
                    "url": URL,
                    "title": "Flood evidence",
                    "coverage": "full",
                    "passages": [{"id": "p1", "text": "River level evidence."}],
                },
                "note": {
                    "summary": "Short summary.",
                    "citations": ["p1"] * count,
                },
            }
            return {
                "vault": VAULT,
                "topic": "flood",
                "web_note": payload,
            }

        low, high = 0, 220_000
        while low + 1 < high:
            middle = (low + high) // 2
            size = len(
                json.dumps(
                    arguments_for(middle),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            )
            if size <= MIB:
                low = middle
            else:
                high = middle
        accepted_args = arguments_for(low)
        accepted_body = rpc_body("preview_change", accepted_args)
        accepted_size = len(
            json.dumps(
                accepted_args,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        assert accepted_size <= MIB and accepted_size > MIB - 16
        assert len(accepted_body) > MIB
        from hydrolitagent.capture.source import draft

        assert draft(accepted_args["web_note"])["markdown"]
        response = send(client, GW_TOKEN, raw=accepted_body, extra_headers=full_headers())
        assert response.status_code == 200, response.text
        parsed = parse_response(response)
        assert not parsed["result"]["isError"], parsed
        assert len(broker.calls) == 2
        assert broker.calls[-1]["data"]["web_note"]["note"]["citations"] == ["p1"] * low

        rejected_body = rpc_body("preview_change", arguments_for(low + 1000))
        response = send(client, GW_TOKEN, raw=rejected_body, extra_headers=full_headers())
        assert response.status_code in (400, 413), response.text
        assert len(broker.calls) == 2


def paper_with_local_path():
    return {
        "schema_version": 1,
        "operation": "paper_input",
        "ok": True,
        "status": "READY",
        "item": {
            "item_key": "PT44BCH3",
            "item_type": "conferencePaper",
            "title": "Learning Event-to-Field Operators",
            "creators": "Xingyusha",
            "authors_full": "Xingyu Sha",
            "date": "2026-12",
            "doi": "10.48550/arXiv.2605.26358",
            "url": "https://openreview.net/forum?id=7b41APqLRi",
            "venue": "NeurIPS 2026",
            "child_count": 1,
        },
        "pdf": {
            "attachment_key": "RHWCWQT3",
            "sha256": "a" * 64,
            "file_size_bytes": 123,
            "local_path": r"C:\private\papers\secret.pdf",
        },
    }


def test_fast_card_local_path_is_dropped_before_validation(vault):
    broker = FakeBroker()
    reg = auth.Registry(records())
    paper = paper_with_local_path()
    brief = {"paper": paper, "body": "## One\n\nBody."}
    with running_client(vault, reg, broker=broker) as client:
        response = tool_result(
            client,
            GW_TOKEN,
            "submit_job",
            {"vault": VAULT, "brief": brief},
            extra_headers=full_headers(),
        )
        assert not response.get("isError"), response
        call = broker.calls[-1]
        assert call["tool"] == "submit_job"
        assert call["caller"].client_type == "gateway"
        assert call["caller"].message_id == MESSAGE
        forwarded = call["data"]
        assert forwarded["vault"] == VAULT
        assert forwarded["brief"]["paper"]["pdf"] == {
            "attachment_key": "RHWCWQT3",
            "sha256": "a" * 64,
            "file_size_bytes": 123,
        }
        assert forwarded["brief"]["paper"]["item"] == paper["item"]
        assert forwarded["brief"]["body"] == brief["body"]
        assert "local_path" not in json.dumps(forwarded)
        assert "secret.pdf" not in json.dumps(forwarded)

        before = len(broker.calls)
        bad_pdfs = [
            {"attachment_key": "RHWCWQT3", "path": r"C:\private\secret.pdf"},
            {"attachment_key": "RHWCWQT3", "local_path": "a", "remote_path": "b"},
            {"attachment_key": "RHWCWQT3", "remote": "x"},
            {"attachment_key": "RHWCWQT3", "token": "secret"},
        ]
        for index, pdf in enumerate(bad_pdfs):
            bad_paper = copy.deepcopy(paper)
            bad_paper["pdf"] = pdf
            result = tool_result(
                client,
                PC_TOKEN,
                "submit_job",
                {
                    "vault": VAULT,
                    "brief": {"paper": bad_paper, "body": brief["body"]},
                    "request_id": f"bad-{index}",
                },
            )
            assert result["isError"], (pdf, result)
        top_level = copy.deepcopy(paper)
        top_level["local_path"] = r"C:\private\secret.pdf"
        result = tool_result(
            client,
            PC_TOKEN,
            "submit_job",
            {
                "vault": VAULT,
                "brief": {"paper": top_level, "body": brief["body"]},
                "request_id": "bad-top",
            },
        )
        assert result["isError"]
        assert len(broker.calls) == before


def test_worker_flag_controls_compute_tools(vault):
    broker = FakeBroker()
    reg = auth.Registry(records())
    archive_shared = {"read_preview"}
    with running_client(vault, reg, broker=broker, worker=False) as client:
        pc = tools(client, PC_TOKEN)
        gw = tools(client, GW_TOKEN, full_headers())
        assert not ((COMPUTE_TOOLS - archive_shared) & pc.keys())
        assert not ((COMPUTE_TOOLS - archive_shared) & gw.keys())
        assert archive_shared <= pc.keys() and archive_shared <= gw.keys()
        assert "read_preview" not in tools(client, GW2_TOKEN, headers(
            subject=SUBJECT2, session=SESSION2, message=MESSAGE2, gateway=GW2_GATEWAY
        ))
        assert TOPIC_TOOLS | NOTE_TOOLS <= pc.keys()
        assert WRITE_TOOLS <= pc.keys()
        for name in COMPUTE_TOOLS - archive_shared:
            result = tool_result(client, PC_TOKEN, name, {"vault": VAULT})
            assert result["isError"], (name, result)
        assert broker.calls == []
    with running_client(vault, reg, broker=broker, worker=True) as client:
        assert COMPUTE_TOOLS <= tools(client, PC_TOKEN).keys()


def test_read_only_server_imports_without_publisher_legacy_or_scripts():
    script = (
        "import hashlib, json, pathlib, sys, tempfile\n"
        "import hydrolitagent.library_service.server as server\n"
        "from hydrolitagent.library_service.auth import Registry\n"
        "from hydrolitagent.library_service.catalog import Library\n"
        "root = pathlib.Path(tempfile.mkdtemp()).resolve() / 'Vault'\n"
        "(root / '.obsidian').mkdir(parents=True)\n"
        "(root / '.obsidian/mylibrary.id').write_text('id', encoding='utf-8')\n"
        "records = [{'id': 'pc', 'type': 'local', 'enabled': True, "
        "'token_sha256': hashlib.sha256(('a' * 64).encode()).hexdigest(), "
        "'permissions': ['topics.read']}]\n"
        "app = server.create_app(Library.local(root, 'demo', 'id'), Registry(records))\n"
        "bad = sorted(m for m in sys.modules if m == 'scripts' or "
        "m.startswith(('scripts.', 'hydrolitagent.daoyuan')) or m in {"
        "'hydrolitagent.library_service.actions', "
        "'hydrolitagent.library_service.jobs', "
        "'hydrolitagent.worker.pipeline'})\n"
        "print('OK' if not bad else 'BAD:' + ','.join(bad))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-02B T05 RED: read-only server import failed:\n"
            + result.stderr[-2000:]
        )
    assert result.stdout.strip() == "OK", result.stdout
