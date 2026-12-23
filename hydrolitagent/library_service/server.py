"""One authenticated, read-only topic API for PC MCP and the trusted Feishu gateway."""

import json
import re
import secrets
from pathlib import Path

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route

from scripts.hermes_video_preflight import Problem

from . import settings
from .catalog import Library

HOSTS = ["127.0.0.1:8766", "localhost:8766", "mylibrary:8766"]
MAX_REQUEST = 32768
TOOLS = {
    "list_topics": ("list", "列出主题和真实相对目录。", ("offset", "limit")),
    "get_topic": ("show", "查看主题、素材、引用和视频。", ("slug", "offset", "limit")),
    "get_topic_route": (
        "route",
        "分页读取主题学习路线，offset 为字符偏移。",
        ("slug", "offset"),
    ),
    "search_topics": (
        "search",
        "按主题、子题、路线标题及素材标题匹配主题。",
        ("query", "limit"),
    ),
}
FIELDS = {
    "offset": {"type": "integer", "minimum": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
    "slug": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]*$", "maxLength": 128},
    "query": {"type": "string", "minLength": 1, "maxLength": 512},
}


def definitions(vault):
    for name, (_, description, keys) in TOOLS.items():
        yield types.Tool(
            name=name,
            description=description,
            inputSchema={
                "type": "object",
                "properties": {
                    "vault": {"type": "string", "enum": [vault]},
                    **{k: FIELDS[k] for k in keys},
                },
                "required": ["vault", *(k for k in keys if k in ("slug", "query"))],
                "additionalProperties": False,
            },
            annotations=types.ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, idempotentHint=True
            ),
        )


def error(code):
    return {"ok": False, "error": code}


def create_app(library, pc_token, phone_token, owner):
    settings.check_tokens(pc_token, phone_token)
    if not isinstance(owner, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", owner):
        raise Problem("INVALID_AUTH_CONFIG")

    async def execute(tool, args):
        if not isinstance(tool, str) or tool not in TOOLS or not isinstance(args, dict):
            return error("INVALID_REQUEST")
        args = args.copy()
        vault = args.pop("vault", None)
        try:
            return await anyio.to_thread.run_sync(
                library.read, vault, TOOLS[tool][0], args, limiter=limiter
            )
        except Problem as exc:
            return error(str(exc))
        except Exception:  # noqa: BLE001 - sanitize at the API boundary
            # Never send a local path, credentials, malformed registry or SDK traceback.
            return error("VAULT_UNAVAILABLE")

    async def health(request):
        return JSONResponse({"ok": True, "api_version": 1})

    async def phone(request):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_REQUEST:
                return JSONResponse(error("REQUEST_TOO_LARGE"), 413)
            body.extend(chunk)
        try:
            data = json.loads(body)
            if not isinstance(data, dict) or data.keys() != {"tool", "args"}:
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse(error("INVALID_REQUEST"), 400)
        data = await execute(data["tool"], data["args"])
        return JSONResponse(data, 200 if data["ok"] else 400)

    async def list_tools(ctx, params):
        return types.ListToolsResult(tools=list(definitions(library.vault)))

    async def call_tool(ctx, params):
        data = await execute(params.name, params.arguments)
        return types.CallToolResult(
            content=[
                types.TextContent(
                    type="text", text=json.dumps(data, ensure_ascii=False)
                )
            ],
            structuredContent=data,
            isError=not data["ok"],
        )

    limiter = anyio.CapacityLimiter(1)
    server = Server(
        "mylibrary", version="1", on_call_tool=call_tool, on_list_tools=list_tools
    )
    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_REQUEST,
        transport_security=TransportSecuritySettings(allowed_hosts=HOSTS),
        custom_starlette_routes=[
            Route("/healthz", health),
            Route("/v1/topics", phone, methods=["POST"]),
        ],
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            path = scope["path"]
            token = {"/mcp": pc_token, "/v1/topics": phone_token}.get(path)
            auth = headers.getlist("authorization")
            if (
                "origin" in headers
                or len(headers.getlist("host")) != 1
                or headers["host"] not in HOSTS
            ):
                return await JSONResponse(error("FORBIDDEN"), 403)(scope, receive, send)
            if path != "/healthz" and (
                not token
                or len(auth) != 1
                or not secrets.compare_digest(
                    auth[0].encode("latin-1"), ("Bearer " + token).encode()
                )
                or (
                    path == "/v1/topics" and headers.getlist("x-feishu-user") != [owner]
                )
            ):
                return await JSONResponse(error("UNAUTHORIZED"), 401)(
                    scope, receive, send
                )
        await app(scope, receive, send)

    return guarded


def main():
    import uvicorn

    server = Path("/server")
    cfg = settings.load_server(server, Path("/drive/rclone.conf"))
    args = (cfg["vault"], cfg["marker"])
    if "remote" in cfg:
        library = Library.drive(cfg["remote"], *args)
    elif cfg["vault"] == "sample":
        library = Library.local("/vault", *args)
    else:
        raise Problem("INVALID_BINDING")

    app = create_app(library, cfg["pc_token"], cfg["phone_token"], cfg["owner"])
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8766,
        proxy_headers=False,
        access_log=False,
        log_level="warning",
        ws="none",
        limit_concurrency=16,
        ssl_certfile=str(server / "server.crt"),
        ssl_keyfile=str(server / "server.key"),
    )


if __name__ == "__main__":
    main()
