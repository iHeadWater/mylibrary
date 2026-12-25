"""TLS health probe and independent, isolated client checks for the Compose stack."""

import asyncio
import hashlib
import http.client
import json
import re
import ssl
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from hydrolitagent.common import Problem
from hydrolitagent.library_service import transfer

HOST = "mylibrary:8766"
CLIENT_PATH = Path("/client/client.json")
GATEWAY_PATH = Path("/gateway/gateway.json")
SAMPLE = [
    ("list_topics", {}),
    ("get_topic", {"slug": "river"}),
    ("get_topic_route", {"slug": "river"}),
    ("search_topics", {"query": "河流洪水"}),
]
# Deterministic synthetic identities, shared across the two simulated gateway
# containers. Subject and credentials still come from each mount; only the
# sample vault may enter this simulated path.
_SYNTHETIC_SESSION = hashlib.sha256(b"mylibrary-check:synthetic-session").hexdigest()
_SHARED_PREVIEW_MESSAGE = hashlib.sha256(
    b"mylibrary-check:synthetic-topic-preview"
).hexdigest()
_SHARED_READ_MESSAGE = hashlib.sha256(b"mylibrary-check:synthetic-read").hexdigest()
_SYNTHETIC_MESSAGES = {
    "topic-preview": _SHARED_PREVIEW_MESSAGE,
    "multi-write": _SHARED_PREVIEW_MESSAGE,
    "gateway-tools": _SHARED_READ_MESSAGE,
    "list_topics": _SHARED_READ_MESSAGE,
    "multi-read": _SHARED_READ_MESSAGE,
}


def health():
    """Report liveness only, pinned to the mounted service certificate.

    Returns:
        The strict ``health_only`` summary proving only that the TLS
        endpoint answered a valid health response. It asserts no query
        result, total, or permission.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile="/server/server.crt")
    with closing(
        http.client.HTTPSConnection("127.0.0.1:8766", context=context, timeout=3)
    ) as conn:
        conn.request("GET", "/healthz")
        response = conn.getresponse()
        if response.status != 200 or json.loads(response.read()) != {
            "ok": True,
            "api_version": 1,
        }:
            raise ValueError
    return {"ok": True, "api_version": 1, "check": "health_only"}


async def _mcp(cfg, context, headers, tool=None, args=None):
    """Run one independent MCP exchange under exactly the given headers.

    Args:
        cfg: Client config with vault and token.
        context: TLS context pinning the service certificate.
        headers: Extra trusted headers for this single exchange.
        tool: Tool name, or ``None`` to list tools.
        args: Business arguments without the vault field.

    Returns:
        Tool names for a listing, else the structured tool result.
    """
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    all_headers = {"Authorization": "Bearer " + cfg["token"], **headers}
    names = None
    data = None
    failed = False
    async with (
        httpx2.AsyncClient(
            headers=all_headers, verify=context, trust_env=False, timeout=120
        ) as http,
        streamable_http_client("https://" + HOST + "/mcp", http_client=http) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        if tool is None:
            names = [item.name for item in (await session.list_tools()).tools]
        else:
            result = await session.call_tool(
                tool, {"vault": cfg["vault"], **(args or {})}
            )
            data = result.structured_content
            failed = result.is_error
    # Parse business failures only after the transport context has exited, so
    # an anyio task group cannot wrap the static code in an ExceptionGroup.
    # Transport failures still propagate unchanged and are never rejections.
    if tool is None:
        return names
    if failed or not isinstance(data, dict) or data.get("ok") is not True:
        code = data.get("error") if isinstance(data, dict) else None
        raise Problem(
            code
            if isinstance(code, str) and re.fullmatch("[A-Z][A-Z0-9_]{0,63}", code)
            else "SERVICE_UNAVAILABLE"
        )
    return data


def _load_client():
    """Load the mounted desktop or gateway client export."""
    return transfer.credentials(CLIENT_PATH)


def _load_gateway():
    """Load the mounted trusted gateway export without printing it.

    Returns:
        The validated gateway mapping with subject and gateway token.
    """
    try:
        gateway = json.loads(GATEWAY_PATH.read_bytes())
        if (
            not isinstance(gateway, dict)
            or set(gateway) != {"gateway_token", "subject_id"}
            or not all(
                isinstance(gateway[key], str)
                and re.fullmatch("[0-9a-f]{64}", gateway[key])
                for key in gateway
            )
        ):
            raise ValueError
    except (OSError, TypeError, ValueError, KeyError):
        raise ValueError("INVALID_GATEWAY") from None
    return gateway


class GatewayClient:
    """Simulated trusted gateway holding one client and one subject.

    Exchanges use the shared synthetic session. Approval steps mint distinct
    messages below it, while the named preview, write-attempt and read steps
    deliberately reuse fixed synthetic messages across both gateways.
    """

    def __init__(self, cfg, context, gateway):
        """Bind the client export, TLS context and gateway export.

        Args:
            cfg: Client config with vault and token.
            context: TLS context pinning the service certificate.
            gateway: Gateway mapping with subject_id and gateway_token.
        """
        self.cfg = cfg
        self.context = context
        self.gateway = gateway
        self.session = _SYNTHETIC_SESSION
        self.counter = 0

    def new_message(self, label="call"):
        """Mint the next distinct 64-hex message identifier for this session.

        Args:
            label: Human-readable step name mixed into the identifier.

        Returns:
            A new message identifier, except for the fixed synthetic labels
            shared deliberately between the two simulated gateways.
        """
        fixed = _SYNTHETIC_MESSAGES.get(label)
        if fixed is not None:
            return fixed
        self.counter += 1
        return hashlib.sha256(
            f"mylibrary-check:{self.session}:{self.counter}:{label}".encode()
        ).hexdigest()

    def headers(self, label="call", *, message=None):
        """Build the four trusted headers for one independent message.

        Args:
            label: Step name used when minting a fresh message.
            message: Existing message identifier to reuse, if any.

        Returns:
            The subject, session, message and gateway headers.
        """
        return {
            "X-MyLibrary-Subject": self.gateway["subject_id"],
            "X-MyLibrary-Session": self.session,
            "X-MyLibrary-Message": message or self.new_message(label),
            "X-MyLibrary-Gateway": self.gateway["gateway_token"],
        }

    def call_with_message(self, tool, args, label=None, *, message=None):
        """Call one MCP tool and return its result with the message used.

        Args:
            tool: Tool name to call.
            args: Business arguments without the vault field.
            label: Step name for a freshly minted message.
            message: Message identifier to inject instead of minting one.

        Returns:
            A pair of the structured result and the message identifier.
        """
        message = message or self.new_message(label or tool)
        data = asyncio.run(
            _mcp(self.cfg, self.context, self.headers(message=message), tool, args)
        )
        return data, message

    def call(self, tool, args=None, label=None, *, message=None):
        """Call one MCP tool under a fresh independent message.

        Args:
            tool: Tool name to call.
            args: Business arguments without the vault field.
            label: Step name for the minted message.
            message: Message identifier to inject instead of minting one.

        Returns:
            The structured tool result.
        """
        return self.call_with_message(tool, args or {}, label, message=message)[0]

    def tools(self, label="tools-list"):
        """List the tools visible to this gateway client.

        Args:
            label: Step name for the minted message.

        Returns:
            The visible tool names.
        """
        return asyncio.run(_mcp(self.cfg, self.context, self.headers(label), None))

    def approve(self, job, action, confirmation, label="approve"):
        """Record one independent approval over the separate approvals API.

        Args:
            job: Previewed task identifier.
            action: ``commit_change`` or ``authorize_job``.
            confirmation: Token returned by the preview being approved.
            label: Step name for the minted approval message.

        Returns:
            The decoded approval response.
        """
        body = json.dumps(
            {
                "vault": self.cfg["vault"],
                "job": job,
                "action": action,
                "confirmation": confirmation,
            }
        ).encode()
        headers = {
            "Authorization": "Bearer " + self.cfg["token"],
            "Content-Type": "application/json",
            **self.headers(label),
        }
        with closing(
            http.client.HTTPSConnection(HOST, context=self.context, timeout=30)
        ) as conn:
            conn.request("POST", "/v1/approvals", body, headers)
            response = conn.getresponse()
            data = json.loads(response.read(64 * 1024))
        if (
            response.status != 200
            or not isinstance(data, dict)
            or data.get("ok") is not True
            or data.get("api_version") != 1
            or data.get("vault") != self.cfg["vault"]
        ):
            code = data.get("error") if isinstance(data, dict) else None
            raise Problem(
                code
                if isinstance(code, str) and re.fullmatch("[A-Z][A-Z0-9_]{0,63}", code)
                else "SERVICE_UNAVAILABLE"
            )
        return data


def _gateway_client():
    """Build a simulated gateway from the mounted client and gateway files.

    The simulation is sample-only: a non-sample vault must never enter it,
    so no real subject or paid service can be reached through this probe.
    """
    cfg, context = _load_client()
    if cfg["vault"] != "sample":
        raise ValueError
    return GatewayClient(cfg, context, _load_gateway())


def _read_summary(cfg, context, headers_for):
    """Run the read-only sample calls and build the shared summary shape.

    Args:
        cfg: Client config with vault and token.
        context: TLS context pinning the service certificate.
        headers_for: Callable mapping a tool name to exchange headers.

    Returns:
        The ``ok``/``api_version``/``total``/``checks`` summary mapping.
    """
    sample = cfg["vault"] == "sample"
    calls = SAMPLE if sample else SAMPLE[:1]
    tools = asyncio.run(_mcp(cfg, context, headers_for(None), None))
    if not {name for name, _ in SAMPLE} <= set(tools):
        raise ValueError
    rows = [
        asyncio.run(_mcp(cfg, context, headers_for(name), name, args))
        for name, args in calls
    ]
    if not all(
        row["ok"] and row["vault"] == cfg["vault"] and row["api_version"] == 1
        for row in rows
    ):
        raise ValueError
    if sample and not (
        rows[0]["total"] >= 2
        and rows[1]["path_rel"] == "方向/河流"
        and rows[1]["registered"]
        and "学习路线" in rows[2]["markdown"]
        and rows[3]["candidates"][0]["slug"] == "river"
    ):
        raise ValueError
    return {
        "ok": True,
        "api_version": 1,
        "total": rows[0]["total"],
        "checks": [row["result_sha256"] for row in rows],
    }


def pc_check():
    """Verify the mounted local desktop client with read-only MCP calls."""
    cfg, context = _load_client()
    return _read_summary(cfg, context, lambda _name: {})


def gateway_check():
    """Verify the mounted simulated gateway with read-only MCP calls."""
    client = _gateway_client()
    return _read_summary(
        client.cfg,
        client.context,
        lambda name: client.headers(name or "gateway-tools"),
    )


def multi_check():
    """Verify the second gateway sees at most four read tools and no writes."""
    client = _gateway_client()
    tools = client.tools("multi-list")
    if len(tools) > 4 or not set(tools) <= {
        "list_topics",
        "get_topic",
        "get_topic_route",
        "search_topics",
    }:
        raise ValueError
    client.call("list_topics", {}, label="multi-read")
    attempt = {
        "new_topic": {
            "slug": "multi-isolation",
            "title": "隔离验证",
            "goal": "验证无写入权限",
            "steps": ["阅读资料"],
        },
        "link": {"url": "https://example.org/demo"},
    }
    try:
        client.call("preview_change", attempt, label="multi-write")
    except Problem as exc:
        if str(exc) not in {"FORBIDDEN", "INVALID_REQUEST", "UNKNOWN_TOOL"}:
            raise ValueError from None
    else:
        raise ValueError
    return {"ok": True, "isolated": True}


def _preview(client, args, label):
    """Preview one change and return its draft with the message used."""
    return client.call_with_message("preview_change", args, label=label)


def _saved_commit(client, draft, label):
    """Approve one preview independently, then commit it with a new message."""
    client.approve(
        draft["job"], "commit_change", draft["confirmation"], label + "-approve"
    )
    saved = client.call(
        "commit_change",
        {"job": draft["job"], "confirmation": draft["confirmation"]},
        label=label + "-commit",
    )
    if saved.get("status") != "saved":
        raise ValueError
    return saved


def brief(client):
    """Run the synthetic paper brief through approval and the Worker."""
    ready = client.call("check_worker", {}, label="worker-doctor")
    if ready.get("status") != "online":
        raise ValueError
    paper = {
        "schema_version": 1,
        "operation": "paper_input",
        "ok": True,
        "status": "READY",
        "item": {
            "item_key": "PT44BCH3",
            "title": "Sample",
            "item_type": "conferencePaper",
            "venue": "test",
            "date": "2026",
        },
        "pdf": {
            "attachment_key": "RHWCWQT3",
            "file_size_bytes": 100,
            "sha256": "a" * 64,
        },
    }
    body = "## 一句话\n\n这是离线验证用的样例正文，检查跨容器的任务队列、快读卡渲染、人工确认和归档回执。"
    consent, _message = client.call_with_message(
        "submit_job", {"brief": {"paper": paper, "body": body}}, label="brief-submit"
    )
    job, confirmation = consent["job"], consent["confirmation"]
    client.approve(job, "authorize_job", confirmation, "brief-approve")
    client.call(
        "authorize_job",
        {"job": job, "confirmation": confirmation},
        label="brief-authorize",
    )
    state = {}
    for _ in range(45):
        state = client.call("get_job", {"job": job}, label="brief-status")
        if state.get("status") not in ("running", "queued"):
            break
        time.sleep(1)
    if state.get("status") != "ready":
        raise ValueError
    draft, _message = _preview(client, {"job": job}, "brief-preview")
    if body not in draft["markdown"]:
        raise ValueError
    saved = _saved_commit(client, draft, "brief-save")
    if saved.get("source") != "cards/PT44BCH3/card_brief.md":
        raise ValueError
    return saved


def publish(client, *, worker=False):
    """Exercise preview, independent approval, commit and file archive."""
    spec = {
        "slug": "delta",
        "title": "三角洲",
        "goal": "了解案例",
        "steps": ["阅读资料"],
    }
    draft, preview_message = _preview(
        client,
        {"new_topic": spec, "link": {"url": "https://example.org/demo"}},
        "topic-preview",
    )
    try:
        client.call(
            "commit_change",
            {"job": draft["job"], "confirmation": draft["confirmation"]},
            label="topic-commit-same-message",
            message=preview_message,
        )
    except Problem as exc:
        if str(exc) != "CONFIRMATION_REQUIRED":
            raise ValueError from None
    else:
        raise ValueError
    saved = _saved_commit(client, draft, "topic-save")
    receipt = client.call("get_receipt", {"job": draft["job"]}, label="topic-receipt")
    if receipt != saved:
        raise ValueError
    inbox = Path("/tmp/inbox")
    inbox.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=inbox) as folder:
        source = Path(folder) / "河流.txt"
        source.write_bytes(b"sample")
        uploaded = transfer.transfer(
            client.cfg,
            client.context,
            source,
            client.headers("file-upload"),
            inbox=inbox,
        )
        if uploaded.get("status") != "uploaded" or not uploaded.get("job"):
            raise ValueError
        draft, _message = _preview(
            client, {"topic": "river", "attachment": uploaded["job"]}, "file-preview"
        )
        saved = _saved_commit(client, draft, "file-save")
        if (
            saved.get("material") != "方向/河流/materials/河流.txt"
            or source.read_bytes() != b"sample"
        ):
            raise ValueError
    if worker:
        return brief(client)
    return saved


def check(role):
    """Dispatch one container probe role to its isolated verification.

    Args:
        role: ``pc``, ``gateway``, ``multi``, ``publish`` or ``worker``.

    Returns:
        The role-specific summary mapping printed by the CLI entry point.
    """
    if role == "pc":
        return pc_check()
    if role == "gateway":
        return gateway_check()
    if role == "multi":
        return multi_check()
    if role in ("publish", "worker"):
        client = _gateway_client()
        if client.cfg["vault"] != "sample":
            raise ValueError
        return publish(client, worker=role == "worker")
    raise ValueError


if __name__ == "__main__":
    try:
        if sys.argv[1] == "health":
            print(json.dumps(health()))
        else:
            print(json.dumps(check(sys.argv[1]), ensure_ascii=False))
    except (
        Exception
    ) as exc:  # noqa: BLE001 - never print credentials from SDK exceptions
        print("CHECK_FAILED", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
