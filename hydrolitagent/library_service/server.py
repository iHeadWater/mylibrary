"""Authenticated, stateless Streamable HTTP for one library."""

import json
import os
import re
from dataclasses import replace
from pathlib import Path
from urllib.parse import unquote

import anyio
from mcp import MCPError, types
from mcp.server import Server
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.drive import MIB

from . import auth, interface
from .catalog import Library
from .context import Caller, is_hex

HOSTS = ["127.0.0.1:8766", "localhost:8766", "mylibrary:8766"]
MAX_REQUEST = 32 * 1024
MAX_PUBLISH = 128 * 1024
MAX_ENVELOPE = 64 * 1024
MAX_WEB_REQUEST = MIB + MAX_ENVELOPE
MAX_UPLOAD = 2048 * MIB  # The publisher also enforces the file-type ceiling.
_CALLER = "mylibrary.caller"
_APPROVAL_ACTIONS = {"preserve_file", "authorize_job", "commit_change"}

TOOLS = {
    "list_topics": ("list", "列出主题和真实相对目录。", (), ("offset", "limit")),
    "get_topic": ("show", "查看主题、素材、引用和视频。", ("slug",), ("offset", "limit")),
    "get_topic_route": ("route", "分页读取主题学习路线。", ("slug",), ("offset",)),
    "search_topics": ("search", "按主题、子题、路线和素材标题匹配主题。", ("query",), ("limit",)),
}
_READ_TOOLS = {
    **TOOLS,
    "read_web_note": (
        "read_web_note", "按 URL 分页读取已归档的网页笔记。", ("url",), ("offset",),
    ),
    "read_video_note": (
        "read_video_note", "按 URL 或视频 ID 分页读取已归档的笔记。", (), ("url", "video_id", "offset"),
    ),
    "list_recent_videos": (
        "list_recent_videos", "按笔记修改时间列出最近归档的视频。", (), ("offset", "limit"),
    ),
}
_FIELDS = {
    "offset": {"type": "integer", "minimum": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": 50},
    "slug": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]*$", "maxLength": 128},
    "query": {"type": "string", "minLength": 1, "maxLength": 512},
    "url": {"type": "string", "minLength": 1, "maxLength": 4096},
    "video_id": {"type": "string", "minLength": 1},
}


def definitions(vault, names=TOOLS):
    for name in names:
        _, description, required, optional = _READ_TOOLS[name]
        yield types.Tool(
            name=name,
            description=description,
            inputSchema={
                **interface.obj(
                    vault={"type": "string", "enum": [vault]},
                    **{key: _FIELDS[key] for key in required + optional},
                ),
                "required": ["vault", *required],
            },
            annotations=types.ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, idempotentHint=True,
            ),
        )


def error(code):
    return {"ok": False, "error": code}


def _safe_code(value, fallback):
    if isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", value):
        return value
    return fallback


def _failure(code):
    status = {
        "UNAUTHORIZED": 401,
        "INVALID_CALLER": 403,
        "FORBIDDEN": 403,
        "REQUEST_TOO_LARGE": 413,
        "INVALID_AUTH_CONFIG": 503,
        "PUBLISHER_UNAVAILABLE": 503,
        "APPROVAL_STORE_UNAVAILABLE": 503,
    }.get(code, 400)
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse(error(code), status, headers=headers)


def _result(data):
    if not isinstance(data, dict) or type(data.get("ok")) is not bool:
        raise Problem("PUBLISH_FAILED")
    if not data["ok"]:
        return error(_safe_code(data.get("error"), "PUBLISH_FAILED"))
    return data


def _header(headers, name, *, optional=False):
    values = headers.getlist(name)
    if optional and not values:
        return None
    if len(values) != 1:
        raise Problem("INVALID_REQUEST")
    return values[0]


def _content_length(headers, *, optional=False):
    length = _header(headers, "content-length", optional=optional)
    if length is None:
        return None
    if re.fullmatch(r"[0-9]{1,16}", length) is None:
        raise Problem("INVALID_REQUEST")
    return int(length)


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _invalid_constant(_value):
    raise ValueError


async def _read_json(request, limit):
    size = _content_length(request.headers, optional=True)
    if size is not None and size > limit:
        raise Problem("REQUEST_TOO_LARGE")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise Problem("REQUEST_TOO_LARGE")
        body.extend(chunk)
    if size is not None and size != len(body):
        raise Problem("INVALID_REQUEST")
    try:
        decoded = json.loads(
            body, object_pairs_hook=_unique_fields, parse_constant=_invalid_constant,
        )
    except (ValueError, RecursionError):
        raise Problem("INVALID_REQUEST") from None
    return decoded, bytes(body)


def _check_mcp_size(body, size, max_size):
    params = None
    if isinstance(body, dict) and body.get("method") == "tools/call":
        params = body.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    limit = MAX_REQUEST
    if isinstance(tool, str) and tool in interface.OPERATIONS:
        limit = min(max_size, MAX_PUBLISH)
        args = params.get("arguments")
        if (
            max_size == MAX_WEB_REQUEST
            and tool == "preview_change"
            and isinstance(args, dict)
            and "web_note" in args
        ):
            try:
                encoded = json.dumps(
                    args, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
                ).encode()
            except (ValueError, RecursionError):
                raise Problem("INVALID_REQUEST") from None
            if len(encoded) > MIB:
                raise Problem("REQUEST_TOO_LARGE")
            limit = len(encoded) + MAX_ENVELOPE
    if size > limit:
        raise Problem("REQUEST_TOO_LARGE")


def _request_caller(ctx):
    request = ctx.request
    caller = request.scope.get(_CALLER) if isinstance(request, Request) else None
    if not isinstance(caller, Caller):
        raise Problem("INVALID_CALLER")
    return caller


async def _safe_mcp_errors(ctx, call_next):
    try:
        return await call_next(ctx)
    except MCPError as exc:
        # The SDK includes the original client-supplied method in error data.
        raise MCPError(code=exc.error.code, message=exc.error.message) from None


def create_app(library, registry, *, publisher=None, worker=False):
    """Use a registry snapshot or reload a registry before each protected request."""
    if not isinstance(registry, auth.Registry) and not callable(registry):
        raise Problem("INVALID_AUTH_CONFIG")

    worker_enabled = bool(worker and publisher is not None)
    publish_tools = ()
    if publisher is not None:
        publish_tools = tuple(
            name for name in interface.OPERATIONS
            if worker_enabled or name not in interface.WORKER_TOOLS
        )
    enabled_tools = (*_READ_TOOLS, *publish_tools)
    limiter = anyio.CapacityLimiter(1)

    async def authenticate(headers):
        credentials = headers.getlist("authorization")
        if len(credentials) != 1 or not credentials[0].startswith("Bearer "):
            raise Problem("UNAUTHORIZED")
        try:
            snapshot = (
                registry if isinstance(registry, auth.Registry)
                else await anyio.to_thread.run_sync(registry)
            )
        except Exception:
            raise Problem("INVALID_AUTH_CONFIG") from None
        if not isinstance(snapshot, auth.Registry):
            raise Problem("INVALID_AUTH_CONFIG")
        caller = snapshot.authenticate(credentials[0][7:], headers.items())
        if not worker_enabled:
            # Task-dependent operations also recheck this permission in the publisher.
            caller = replace(caller, permissions=caller.permissions - {auth.WORKER_EXECUTE})
        return caller

    async def health(request):
        return JSONResponse({"ok": True, "api_version": 1})

    async def publish_response(caller, tool, data, *, stream=None):
        result = _result(await publisher.call(caller, tool, data, stream=stream))
        return JSONResponse(result) if result["ok"] else _failure(result["error"])

    async def upload(request):
        try:
            caller = request.scope[_CALLER]
            bound_vault = _header(request.headers, "x-mylibrary-vault")
            if bound_vault != library.vault:
                raise Problem("VAULT_MISMATCH")
            if "transfer-encoding" in request.headers:
                raise Problem("INVALID_ATTACHMENT")
            size = _content_length(request.headers)
            digest = _header(request.headers, "x-content-sha256")
            filename = unquote(_header(request.headers, "x-filename"), errors="strict")
            if not 0 < size <= MAX_UPLOAD or not is_hex(digest, 64):
                raise Problem("INVALID_ATTACHMENT")
            if not clean(filename, 160) or filename.startswith("."):
                raise Problem("INVALID_ATTACHMENT")
            message = _header(request.headers, "x-mylibrary-request", optional=True)
            if caller.client_type == "local":
                if not interface.valid_request_id(message):
                    raise Problem("INVALID_REQUEST")
                caller = replace(caller, message_id=message)
            elif message is not None:
                raise Problem("INVALID_REQUEST")
            data = {"vault": bound_vault, "filename": filename, "size": size, "sha256": digest}
            auth.require(caller, "upload_file", data)
            return await publish_response(caller, "upload_file", data, stream=request.stream())
        except Problem as exc:
            return _failure(_safe_code(str(exc), "INVALID_ATTACHMENT"))
        except (ClientDisconnect, UnicodeError):
            return _failure("INVALID_ATTACHMENT")
        except Exception:
            return _failure("PUBLISH_FAILED")

    async def approve(request):
        try:
            caller = request.scope[_CALLER]
            if not caller.has_gateway_context:
                raise Problem("INVALID_CALLER")
            content_type = _header(request.headers, "content-type")
            if content_type.split(";", 1)[0].strip().lower() != "application/json":
                raise Problem("INVALID_REQUEST")
            data, _ = await _read_json(request, MAX_REQUEST)
            if (
                not isinstance(data, dict)
                or data.keys() != {"vault", "job", "action", "confirmation"}
                or not isinstance(data["action"], str)
                or data["action"] not in _APPROVAL_ACTIONS
                or not is_hex(data["job"], 20)
                or not is_hex(data["confirmation"], 64)
            ):
                raise Problem("INVALID_APPROVAL")
            if data["vault"] != library.vault:
                raise Problem("VAULT_MISMATCH")
            auth.require(
                caller, data["action"], {"job": data["job"], "confirmation": data["confirmation"]},
            )
            return await publish_response(caller, "record_approval", data)
        except Problem as exc:
            return _failure(_safe_code(str(exc), "INVALID_APPROVAL"))
        except ClientDisconnect:
            return _failure("INVALID_REQUEST")
        except Exception:
            return _failure("PUBLISH_FAILED")

    async def execute(caller, tool, args):
        if tool not in enabled_tools or not isinstance(args, dict):
            raise Problem("INVALID_REQUEST")
        if args.get("vault") != library.vault:
            raise Problem("VAULT_MISMATCH")
        data = interface.strip_ready_pdf_path(args) if tool == "submit_job" else args
        auth.require(caller, tool, data)
        if tool in _READ_TOOLS:
            op = _READ_TOOLS[tool][0]
            return await anyio.to_thread.run_sync(
                library.read,
                library.vault,
                op,
                {key: value for key, value in data.items() if key != "vault"},
                limiter=limiter,
            )
        data = data.copy()
        message = interface.validate(tool, data, local=caller.client_type == "local")
        if message is not None:
            caller = replace(caller, message_id=message)
        return await publisher.call(caller, tool, data)

    async def list_tools(ctx, params):
        caller = _request_caller(ctx)
        read = auth.available_tools(caller, _READ_TOOLS)
        write = auth.available_tools(caller, publish_tools)
        return types.ListToolsResult(
            tools=[
                *definitions(library.vault, read),
                *interface.definitions(library.vault, write, local=caller.client_type == "local"),
            ]
        )

    async def call_tool(ctx, params):
        try:
            result = await execute(_request_caller(ctx), params.name, params.arguments)
            data = _result(result).copy()
            image = data.pop("jpeg", None)
            content = [types.TextContent(
                type="text", text=json.dumps(data, ensure_ascii=False, allow_nan=False),
            )]
            if image:
                content.append(types.ImageContent(type="image", mimeType="image/jpeg", data=image))
        except Problem as exc:
            data = error(_safe_code(str(exc), "SERVICE_UNAVAILABLE"))
            content = [types.TextContent(type="text", text=json.dumps(data))]
        except Exception:
            data = error("SERVICE_UNAVAILABLE")
            content = [types.TextContent(type="text", text=json.dumps(data))]
        return types.CallToolResult(
            content=content, structuredContent=data, isError=not data["ok"],
        )

    routes = [Route("/healthz", health, methods=["GET"])]
    protected = {"/mcp"}
    if publisher is not None:
        routes.extend([
            Route("/v1/files", upload, methods=["POST"]),
            Route("/v1/approvals", approve, methods=["POST"]),
        ])
        protected.update({"/v1/files", "/v1/approvals"})
    server = Server(
        "mylibrary", version="1", on_call_tool=call_tool, on_list_tools=list_tools,
    )
    server.middleware.append(_safe_mcp_errors)
    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_WEB_REQUEST if publisher is not None else MAX_REQUEST,
        transport_security=TransportSecuritySettings(allowed_hosts=HOSTS),
        custom_starlette_routes=routes,
    )

    async def guarded(scope, receive, send):
        if scope["type"] != "http":
            return await app(scope, receive, send)
        headers = Headers(raw=[(key.lower(), value) for key, value in scope["headers"]])
        hosts = headers.getlist("host")
        if (
            scope["scheme"] != "https"
            or "origin" in headers
            or len(hosts) != 1
            or hosts[0] not in HOSTS
        ):
            return await _failure("FORBIDDEN")(scope, receive, send)
        path = scope["path"]
        if path not in protected:
            return await app(scope, receive, send)
        replay = receive
        try:
            caller = await authenticate(headers)
            scope = {**scope, _CALLER: caller}
            if path == "/mcp" and scope["method"] == "POST":
                limit = MAX_REQUEST
                if publisher is not None:
                    if auth.ARCHIVE_WRITE in caller.permissions:
                        limit = MAX_WEB_REQUEST
                    elif auth.WORKER_EXECUTE in caller.permissions:
                        limit = MAX_PUBLISH
                decoded, body = await _read_json(Request(scope, receive), limit)
                _check_mcp_size(decoded, len(body), limit)
                del decoded

                # Replay only the bounded MCP body. Uploads never pass through this buffer.
                async def replay():
                    nonlocal body
                    if body is not None:
                        message = {"type": "http.request", "body": body, "more_body": False}
                        body = None
                        return message
                    return await receive()
        except Problem as exc:
            return await _failure(_safe_code(str(exc), "INVALID_REQUEST"))(scope, receive, send)
        except ClientDisconnect:
            return await _failure("INVALID_REQUEST")(scope, receive, send)
        return await app(scope, replay, send)

    return guarded


def main():
    import uvicorn

    from . import settings

    directory = Path("/server")
    if not callable(getattr(settings, "load_registry", None)):
        raise Problem("INVALID_AUTH_CONFIG")
    cfg = settings.load_server(directory, Path("/drive/rclone.conf"))
    if (
        not isinstance(cfg, dict)
        or type(cfg.get("schema_version")) is not int
        or cfg["schema_version"] != 2
        or set(cfg) not in (
            {"schema_version", "vault", "marker"},
            {"schema_version", "vault", "marker", "remote"},
        )
    ):
        raise Problem("INVALID_BINDING")

    def load_registry():
        registry = settings.load_registry(directory)
        if not isinstance(registry, auth.Registry):
            raise Problem("INVALID_AUTH_CONFIG")
        return registry

    load_registry()
    args = (cfg["vault"], cfg["marker"])
    if "remote" in cfg:
        library = Library.drive(cfg["remote"], *args)
    elif cfg["vault"] == "sample":
        library = Library.local("/vault", *args)
    else:
        raise Problem("INVALID_BINDING")

    publisher = None
    if os.getenv("MYLIBRARY_PUBLISH") == "1":
        from .broker import Broker

        publisher = Broker()
    app = create_app(
        library, load_registry,
        publisher=publisher,
        worker=os.getenv("MYLIBRARY_WORKER") == "1",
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
        ssl_certfile=str(directory / "server.crt"),
        ssl_keyfile=str(directory / "server.key"),
    )


if __name__ == "__main__":
    try:
        main()
    except Problem as exc:
        raise SystemExit(_safe_code(str(exc), "SERVICE_UNAVAILABLE")) from None
    except Exception:
        raise SystemExit("SERVICE_UNAVAILABLE") from None
