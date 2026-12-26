"""Stateless HTTP and private local stdio transports for mylibrary-video."""

import json

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from ._api import FIELDS, TOOLS, VideoAPI, error
from .auth import LOCAL


def create_server(api: VideoAPI, *, stdio=False):
    async def list_tools(ctx, params):
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=name,
                    description=description,
                    inputSchema={
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {key: FIELDS[key] for key in fields},
                        "required": [key for key in fields if key not in ("offset", "mode", "modes")],
                    },
                )
                for name, (description, fields) in TOOLS.items()
            ]
        )

    async def call_tool(ctx, params):
        client = LOCAL if stdio else None
        if not stdio and ctx.request is not None:
            client = ctx.request.scope.get("video_client")
        if client is None:
            data = error("UNAUTHORIZED")
        else:
            args = {} if params.arguments is None else params.arguments
            data = await api.call(client, params.name, args)
        result = dict(data)
        jpeg = result.pop("jpeg", None)
        content = [
            types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))
        ]
        if jpeg:
            content.append(
                types.ImageContent(type="image", mimeType="image/jpeg", data=jpeg)
            )
        return types.CallToolResult(
            content=content, structuredContent=result, isError=result.get("ok") is False
        )

    return Server(
        "mylibrary-video", version="1", on_list_tools=list_tools, on_call_tool=call_tool
    )


async def run_stdio(jobs):
    server = create_server(VideoAPI(jobs), stdio=True)
    async with stdio_server() as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())
