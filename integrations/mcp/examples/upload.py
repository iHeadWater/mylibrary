#!/usr/bin/env python3
"""Offline, synthetic example of POST /v1/files request planning.

No network connection is made, no real token or file path is read, and no
knowledge base is touched.  The real client streams bytes to /v1/files; this
example shows the headers and checks a conforming streaming transfer needs.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.parse

HEX64 = re.compile(r"[0-9a-f]{64}")
REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,96}")
VAULT = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
FORBIDDEN_NAME = re.compile(r"[/\\:*?\"<>|{}\[\]]")
ALLOWED = {".pdf", ".txt", ".md", ".docx", ".png", ".jpg", ".csv",
           ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}


class ExampleError(ValueError):
    """Synthetic example validation error."""


def synthetic_hex(label: str, length: int = 64) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:length]


class MemoryStream:
    """Tiny streaming stand-in; real clients must not load a whole file here."""

    def __init__(self, data: bytes, chunk: int = 128 * 1024):
        self._data = memoryview(data)
        self._chunk = chunk
        self._offset = 0

    def iter_chunks(self):
        while self._offset < len(self._data):
            end = min(self._offset + self._chunk, len(self._data))
            yield bytes(self._data[self._offset : end])
            self._offset = end


def validate_upload_name(name: str) -> str:
    if (
        not isinstance(name, str)
        or not 0 < len(name) <= 160
        or name.startswith(".")
        or FORBIDDEN_NAME.search(name)
        or name != name.strip()
        or any(ord(ch) < 32 for ch in name)
        or name.rsplit(".", 1)[-1].lower() not in {x.lstrip(".") for x in ALLOWED}
    ):
        raise ExampleError("invalid attachment filename")
    return name


def plan_upload(
    *,
    vault: str,
    filename: str,
    data: bytes,
    mode: str = "local",
    request_id: str | None = None,
    token: str | None = None,
    trusted_headers: list[tuple[str, str]] | None = None,
) -> dict:
    """Return the exact headers and streaming body for /v1/files.

    ``token`` is a synthetic value in this example.  A real host supplies the
    client token from its private client export, never from model arguments.
    """
    if not isinstance(vault, str) or not VAULT.fullmatch(vault):
        raise ExampleError("invalid vault alias")
    name = validate_upload_name(filename)
    if not isinstance(data, bytes):
        raise ExampleError("data must be bytes")
    token = token or synthetic_hex("synthetic-upload-token")
    if not HEX64.fullmatch(token):
        raise ExampleError("token must be 64 lowercase hex for this example")

    headers = {
        "Authorization": "Bearer " + token,
        "X-MyLibrary-Vault": vault,
        "X-Filename": urllib.parse.quote(name, safe=""),
        "X-Content-SHA256": hashlib.sha256(data).hexdigest(),
        "Content-Length": str(len(data)),
    }
    if mode == "local":
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            raise ExampleError("local upload needs a valid X-MyLibrary-Request")
        if trusted_headers:
            raise ExampleError("local uploads must not send gateway headers")
        headers["X-MyLibrary-Request"] = request_id
    elif mode == "gateway":
        if request_id is not None:
            raise ExampleError("gateway uploads must omit request_id")
        if not trusted_headers or len(trusted_headers) != 4:
            raise ExampleError("gateway upload needs the four trusted headers")
        expected = {
            "x-mylibrary-subject",
            "x-mylibrary-session",
            "x-mylibrary-message",
            "x-mylibrary-gateway",
        }
        if {k.lower() for k, _ in trusted_headers} != expected or any(
            not isinstance(v, str) or not HEX64.fullmatch(v)
            for _k, v in trusted_headers
        ):
            raise ExampleError("invalid trusted gateway headers")
        for key, value in trusted_headers:
            headers[key] = value
    else:
        raise ExampleError("mode must be local or gateway")

    return {
        "method": "POST",
        "target": "/v1/files",
        "headers": headers,
        "stream": MemoryStream(data),
        "size": len(data),
        "sha256": headers["X-Content-SHA256"],
    }


def parse_upload_response(body: dict, *, vault: str) -> dict:
    """Read the attachment job from a synthetic /v1/files response."""
    if not isinstance(body, dict) or type(body.get("ok")) is not bool:
        raise ExampleError("invalid upload response")
    if not body["ok"]:
        return {"ok": False, "error": body.get("error", "UPLOAD_FAILED")}
    if (
        body.get("vault") != vault
        or body.get("api_version") != 1
        or not isinstance(body.get("job"), str)
        or not re.fullmatch(r"[0-9a-f]{20}", body["job"])
    ):
        raise ExampleError("unexpected upload response fields")
    return {
        "ok": True,
        "job": body["job"],
        "status": body.get("status"),
        "next_use": "attachment job for preview_change" if body.get("status") == "uploaded" else "needs backup consent",
    }


def demo() -> dict:
    data = "合成附件内容\n".encode("utf-8")
    vault = "example-library"
    local = plan_upload(
        vault=vault,
        filename="示例资料.pdf",
        data=data,
        mode="local",
        request_id="example-local-upload-1",
    )
    streamed = b"".join(local["stream"].iter_chunks())
    assert streamed == data
    assert urllib.parse.unquote(local["headers"]["X-Filename"]) == "示例资料.pdf"
    assert parse_upload_response(
        {
            "ok": True,
            "vault": vault,
            "api_version": 1,
            "job": "0123456789abcdef0123",
            "status": "uploaded",
        },
        vault=vault,
    )["ok"]

    gateway_headers = [
        ("X-MyLibrary-Subject", synthetic_hex("upload-subject")),
        ("X-MyLibrary-Session", synthetic_hex("upload-session")),
        ("X-MyLibrary-Message", synthetic_hex("upload-message")),
        ("X-MyLibrary-Gateway", synthetic_hex("upload-gateway-token")),
    ]
    gateway = plan_upload(
        vault=vault,
        filename="sample.pdf",
        data=b"synthetic bytes",
        mode="gateway",
        trusted_headers=gateway_headers,
    )
    assert "X-MyLibrary-Request" not in gateway["headers"]

    return {
        "status": "offline-example",
        "network_calls": 0,
        "real_credentials_used": False,
        "local_headers": sorted(local["headers"]),
        "gateway_headers": sorted(gateway["headers"]),
        "filename_encoded": local["headers"]["X-Filename"],
        "streamed_bytes": len(streamed),
        "sha256": local["sha256"],
        "notes": [
            "attachments only go through /v1/files, never a host path parameter",
            "local uploads require X-MyLibrary-Request; gateway uploads forbid it",
            "gateway forwarding must strip inbound X-MyLibrary-* headers first",
        ],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(demo(), ensure_ascii=False, indent=2))
    except ExampleError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        raise SystemExit(2)
