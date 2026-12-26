"""Authenticated REST and stateless streamable HTTP MCP on one loopback port."""

import json
import re

from mcp.server.transport_security import (
    RequestBodyLimitMiddleware,
    TransportSecuritySettings,
)
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.routing import Route

from ._api import APPROVE, MAX_REQUEST, VideoAPI, error
from .auth import authenticate, load_clients, unique_object
from .mcp import create_server

HOSTS = ("127.0.0.1", "localhost", "[::1]")
ROUTES = (
    ("POST", "/v1/videos/info", "get_video_info"),
    ("POST", "/v1/videos/download", "download_video"),
    ("POST", "/v1/jobs", "submit_video_job"),
    ("GET", "/v1/jobs/{job}", "get_video_job"),
    ("POST", "/v1/jobs/{job}/approve", APPROVE),
    ("POST", "/v1/jobs/{job}/authorize", "authorize_video_job"),
    ("POST", "/v1/jobs/{job}/cancel", "cancel_video_job"),
    ("GET", "/v1/jobs/{job}/preview", "read_video_preview"),
    ("GET", "/v1/jobs/{job}/images/{image}", "read_video_image"),
)


def _number(value):
    if not re.fullmatch("[0-9]{1,10}", value):
        raise ValueError
    return int(value)


async def _arguments(request, tool):
    args = dict(request.path_params)
    if "image" in args:
        args["image"] = _number(args["image"])
    query = request.query_params.multi_items()
    for field, value in query:
        if field in args:
            raise ValueError
        if tool == "read_video_preview" and field == "offset":
            args[field] = _number(value)
        elif tool in ("read_video_preview", "read_video_image") and field == "mode":
            args[field] = value
        else:
            raise ValueError
    body = await request.body()
    if body:
        if (
            request.method != "POST"
            or request.headers.get("content-type", "").split(";")[0].strip().lower()
            != "application/json"
        ):
            raise ValueError
        data = json.loads(body, object_pairs_hook=unique_object)
        if not isinstance(data, dict) or args.keys() & data.keys():
            raise ValueError
        args.update(data)
    return args


def create_app(jobs):
    clients = load_clients()
    api = VideoAPI(jobs)

    async def health(request):
        return JSONResponse({"ok": True, "api_version": 1})

    def endpoint(tool):
        async def invoke(request):
            try:
                args = await _arguments(request, tool)
            except (ValueError, RecursionError):
                return JSONResponse(error("INVALID_REQUEST"), 400)
            data = await api.call(
                request.scope["video_client"], tool, args, http_approval=tool == APPROVE
            )
            status = 200
            if data.get("ok") is False:
                status = {
                    "FORBIDDEN": 403,
                    "JOB_NOT_FOUND": 404,
                    "VIDEO_ERROR": 500,
                }.get(data["error"], 400)
            return JSONResponse(data, status)

        return invoke

    app = create_server(api).streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_REQUEST,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[*HOSTS, *(host + ":*" for host in HOSTS)]
        ),
        custom_starlette_routes=[
            Route("/healthz", health),
            *(
                Route(path, endpoint(tool), methods=[method])
                for method, path, tool in ROUTES
            ),
        ],
    )
    app.router.redirect_slashes = False
    limited = RequestBodyLimitMiddleware(app, MAX_REQUEST)

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            hosts = headers.getlist("host")
            if (
                "origin" in headers
                or len(hosts) != 1
                or not re.fullmatch(
                    r"(127\.0\.0\.1|localhost|\[::1\])(:[0-9]{1,5})?", hosts[0]
                )
            ):
                return await JSONResponse(error("FORBIDDEN"), 403)(scope, receive, send)
            if scope["path"] != "/healthz" or scope["method"] != "GET":
                client = authenticate(headers, clients)
                if client is None:
                    response = JSONResponse(
                        error("UNAUTHORIZED"),
                        401,
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                    return await response(scope, receive, send)
                scope["video_client"] = client
        await limited(scope, receive, send)

    return guarded


def serve(app, host, port):
    import uvicorn

    uvicorn.run(
        app,
        host=host,
        port=port,
        access_log=False,
        proxy_headers=False,
        ws="none",
        log_level="warning",
        limit_concurrency=32,
    )
