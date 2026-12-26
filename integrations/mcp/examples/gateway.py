#!/usr/bin/env python3
"""Offline, synthetic example of the trusted-gateway contract.

This file deliberately does NOT read credentials, open sockets, start services,
or write to any library.  It only demonstrates the shapes a real host/gateway
must produce: trusted X-MyLibrary-* headers, an independent approval event,
and parsing of an MCP CallToolResult.  A real gateway must verify owner DM
identity and the owner's separate confirmation on its own platform.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.parse

ACTION = ("preserve_file", "authorize_job", "commit_change")
HEX64 = re.compile(r"[0-9a-f]{64}")
JOB = re.compile(r"[0-9a-f]{20}")
VAULT = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class ExampleError(ValueError):
    """Synthetic example validation error (not a service response)."""


def synthetic_hex(label: str, length: int = 64) -> str:
    """Deterministic synthetic identifier for offline demos only."""
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:length]


def build_gateway_headers(
    *, subject_id: str, session_id: str, message_id: str, gateway_token: str
) -> list[tuple[str, str]]:
    """Return the four trusted headers a gateway injects per request.

    The real forwarding layer must strip any inbound X-MyLibrary-* headers first.
    """
    for name, value in (
        ("subject_id", subject_id),
        ("session_id", session_id),
        ("message_id", message_id),
        ("gateway_token", gateway_token),
    ):
        if not isinstance(value, str) or not HEX64.fullmatch(value):
            raise ExampleError(f"{name} must be 64 lowercase hex characters")
    return [
        ("X-MyLibrary-Subject", subject_id),
        ("X-MyLibrary-Session", session_id),
        ("X-MyLibrary-Message", message_id),
        ("X-MyLibrary-Gateway", gateway_token),
    ]


def approval_payload(
    *, vault: str, job: str, action: str, confirmation: str
) -> dict[str, str]:
    """Build the exact body for POST /v1/approvals after host-side consent.

    This helper is for the trusted gateway/host process.  Models must never
    receive gateway tokens or call /v1/approvals.
    """
    if (
        not isinstance(vault, str)
        or not VAULT.fullmatch(vault)
        or not isinstance(job, str)
        or not JOB.fullmatch(job)
        or action not in ACTION
        or not isinstance(confirmation, str)
        or not HEX64.fullmatch(confirmation)
    ):
        raise ExampleError("invalid approval event shape")
    return {
        "vault": vault,
        "job": job,
        "action": action,
        "confirmation": confirmation,
    }


def parse_mcp_result(response: dict) -> dict:
    """Interpret a JSON-RPC CallToolResult-like body without trusting text."""
    if not isinstance(response, dict):
        raise ExampleError("response must be an object")
    if "error" in response:
        return {"ok": False, "error": response["error"], "is_error": True}
    result = response.get("result")
    if not isinstance(result, dict):
        raise ExampleError("missing result object")
    structured = result.get("structuredContent")
    if not isinstance(structured, dict) or type(structured.get("ok")) is not bool:
        return {"ok": False, "error": "INVALID_RESPONSE", "is_error": True}
    is_error = bool(result.get("isError")) or not structured["ok"]
    return {"ok": not is_error, "is_error": is_error, "structured": structured}


def demo() -> dict:
    """Run the whole demonstration with deterministic synthetic values."""
    subject = synthetic_hex("example-subject")
    session = synthetic_hex("example-session")
    preview_message = synthetic_hex("example-preview-message")
    approval_message = synthetic_hex("example-approval-message")
    gateway_token = synthetic_hex("example-gateway-token")
    token = synthetic_hex("example-client-token")
    confirmation = synthetic_hex("example-confirmation")
    job = synthetic_hex("example-job", 20)

    headers = build_gateway_headers(
        subject_id=subject,
        session_id=session,
        message_id=preview_message,
        gateway_token=gateway_token,
    )
    assert len(headers) == 4
    assert approval_message != preview_message

    event = approval_payload(
        vault="example-library",
        job=job,
        action="commit_change",
        confirmation=confirmation,
    )

    read_request_example = {
        "method": "tools/call",
        "params": {
            "name": "list_topics",
            "arguments": {"vault": "example-library", "limit": 1},
        },
    }
    synthetic_mcp_response = {
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "ok": True,
                            "vault": "example-library",
                            "api_version": 1,
                            "total": 0,
                            "topics": [],
                        },
                        ensure_ascii=False,
                    ),
                }
            ],
            "structuredContent": {
                "ok": True,
                "vault": "example-library",
                "api_version": 1,
                "total": 0,
                "topics": [],
            },
            "isError": False,
        }
    }
    parsed = parse_mcp_result(synthetic_mcp_response)
    assert parsed["ok"] and not parsed["is_error"]

    # Only the trusted host may turn an independently verified owner reply into
    # this event.  A model cannot approve a preview by filling in a field.
    return {
        "status": "offline-example",
        "network_calls": 0,
        "real_credentials_used": False,
        "model_can_approve": False,
        "trusted_headers": {
            "names": [name for name, _value in headers],
            "all_synthetic_hex64": True,
        },
        "authorization_header": "Bearer <CLIENT_TOKEN_FROM_HOST>",
        "request_id_rule": "gateway callers omit request_id; message comes from X-MyLibrary-Message",
        "approval_event": event,
        "approval_message_is_separate": True,
        "read_request_example": read_request_example,
        "parsed_mcp_result": parsed,
        "host_obligations": [
            "strip inbound X-MyLibrary-* headers before trusted forwarding",
            "verify owner DM and the owner's separate confirmation event",
            "keep gateway tokens out of model context and logs",
        ],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(demo(), ensure_ascii=False, indent=2))
    except ExampleError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        raise SystemExit(2)
