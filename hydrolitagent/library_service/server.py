"""One authenticated topic API for PC MCP and the trusted Feishu gateway."""

import hashlib
import json
import os
import re
import secrets
from pathlib import Path
from urllib.parse import unquote

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route

from scripts.hermes_video_preflight import Problem

from . import interface, settings
from .actions import Caller
from .broker import Broker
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


def create_app(library, pc_token, phone_token, owner, *, publisher=None):
    settings.check_tokens(pc_token, phone_token)
    if not isinstance(owner, str) or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", owner):
        raise Problem("INVALID_AUTH_CONFIG")

    body_limit = 128 * 1024 if publisher else MAX_REQUEST

    def caller(headers=None, message=None):
        if headers is None:
            return Caller(
                "pc",
                hashlib.sha256(pc_token.encode()).hexdigest(),
                message or secrets.token_hex(16),
            )
        session = headers.getlist("x-mylibrary-session")
        message = headers.getlist("x-mylibrary-message")
        if (
            len(session) != 1
            or len(message) != 1
            or not all(re.fullmatch("[a-f0-9]{64}", v) for v in session + message)
        ):
            raise Problem("INVALID_CALLER")
        return Caller(
            "phone",
            hashlib.sha256((owner + "." + session[0]).encode()).hexdigest(),
            message[0],
        )

    async def upload(request):
        h = request.headers
        try:
            if h.getlist("x-mylibrary-vault") != [library.vault]:
                raise Problem("VAULT_MISMATCH")
            if "transfer-encoding" in h or len(h.getlist("content-length")) != 1:
                raise Problem("INVALID_ATTACHMENT")
            name = unquote(h["x-filename"], errors="strict")
            sha = h["x-content-sha256"]
            if not re.fullmatch("[a-f0-9]{64}", sha):
                raise Problem("INVALID_ATTACHMENT")
            request_id = h.get("x-mylibrary-request")
            if request_id is not None and not re.fullmatch(
                "[a-zA-Z0-9_-]{1,96}", request_id
            ):
                raise Problem("INVALID_REQUEST")
            identity = (
                caller(h)
                if request.url.path == "/v1/file"
                else caller(message=request_id)
            )
            data = {
                "vault": library.vault,
                "filename": name,
                "size": int(h["content-length"]),
                "sha256": sha,
            }
            result = await publisher.call(
                identity, "upload_file", data, request.stream()
            )
            return JSONResponse(result, 200 if result["ok"] else 400)
        except Problem as exc:
            return JSONResponse(error(str(exc)), 400)
        except (KeyError, ValueError, TypeError):
            return JSONResponse(error("INVALID_ATTACHMENT"), 400)

    async def execute(tool, args, headers=None):
        if not isinstance(tool, str) or not isinstance(args, dict):
            return error("INVALID_REQUEST")
        args = args.copy()
        try:
            if tool not in TOOLS:
                if not publisher or tool not in interface.OPERATIONS:
                    return error("INVALID_REQUEST")
                if args.get("vault") != library.vault:
                    return error("VAULT_MISMATCH")
                message = interface.validate(tool, args, pc=headers is None)
                return await publisher.call(caller(headers, message), tool, args)
            vault = args.pop("vault", None)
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
            if len(body) + len(chunk) > body_limit:
                return JSONResponse(error("REQUEST_TOO_LARGE"), 413)
            body.extend(chunk)
        try:
            data = json.loads(body)
            if not isinstance(data, dict) or data.keys() != {"tool", "args"}:
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse(error("INVALID_REQUEST"), 400)
        data = await execute(data["tool"], data["args"], request.headers)
        return JSONResponse(data, 200 if data["ok"] else 400)

    async def list_tools(ctx, params):
        tools = list(definitions(library.vault))
        if publisher:
            tools.extend(interface.definitions(library.vault))
        return types.ListToolsResult(tools=tools)

    async def call_tool(ctx, params):
        data = await execute(params.name, params.arguments)
        image = data.pop("jpeg", None)
        content = [
            types.TextContent(type="text", text=json.dumps(data, ensure_ascii=False))
        ]
        if image:
            content.append(
                types.ImageContent(type="image", mimeType="image/jpeg", data=image)
            )
        return types.CallToolResult(
            content=content,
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
        max_request_body_size=body_limit,
        transport_security=TransportSecuritySettings(allowed_hosts=HOSTS),
        custom_starlette_routes=[
            *(
                [
                    Route(name, upload, methods=["POST"])
                    for name in ("/v1/file", "/v1/pc-file")
                ]
                if publisher
                else []
            ),
            Route("/healthz", health),
            Route("/v1/topics", phone, methods=["POST"]),
        ],
    )

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            path = scope["path"]
            tokens = {"/mcp": pc_token, "/v1/topics": phone_token}
            if publisher:
                tokens.update({"/v1/file": phone_token, "/v1/pc-file": pc_token})
            token = tokens.get(path)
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
                    path in ("/v1/topics", "/v1/file")
                    and headers.getlist("x-feishu-user") != [owner]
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

    app = create_app(
        library,
        cfg["pc_token"],
        cfg["phone_token"],
        cfg["owner"],
        publisher=Broker() if os.getenv("MYLIBRARY_PUBLISH") == "1" else None,
    )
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
