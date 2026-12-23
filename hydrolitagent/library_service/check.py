"""TLS health probe and independent, isolated client checks for the Compose stack."""

import asyncio
import http.client
import json
import ssl
import subprocess
import sys
from contextlib import closing
from pathlib import Path

HOST = "mylibrary:8766"
SAMPLE = [
    ("list_topics", {}),
    ("get_topic", {"slug": "river"}),
    ("get_topic_route", {"slug": "river"}),
    ("search_topics", {"query": "河流洪水"}),
]


def health():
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


async def pc(config, calls):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=config["ca_pem"])
    headers = {"Authorization": "Bearer " + config["token"]}
    results = []
    async with (
        httpx2.AsyncClient(
            headers=headers, verify=ctx, trust_env=False, timeout=120
        ) as http,
        streamable_http_client("https://" + HOST + "/mcp", http_client=http) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        tools = (await session.list_tools()).tools
        if {t.name for t in tools} != {name for name, _ in SAMPLE}:
            raise ValueError
        for name, args in calls:
            result = await session.call_tool(name, dict(vault=config["vault"], **args))
            if result.is_error:
                raise ValueError
            results.append(result.structured_content)
    return results


def simulate_dm():
    # Only the private test client on the example network is allowed this fixture.
    env = {
        "HERMES_PROFILE": "daoyuan",
        "HERMES_SESSION_PROFILE": "daoyuan",
        "HERMES_HOME": "/opt/data/profiles/daoyuan",
        "HERMES_SESSION_USER_ID": "sample-owner",
        "HERMES_SESSION_PLATFORM": "feishu",
        "HERMES_SESSION_CHAT_TYPE": "dm",
        "HERMES_SESSION_MESSAGE_ID": "fixture",
        "HERMES_SESSION_CHAT_ID": "sample-chat",
        "HYDROLITAGENT_CAPTURE_OWNER": "feishu:sample-owner",
    }
    return [
        json.loads(
            subprocess.check_output(
                [sys.executable, "-I", "-S", "/client/daoyuan_library.py", name],
                input=json.dumps(args, ensure_ascii=False).encode(),
                env=env,
                timeout=30,
            )
        )
        for name, args in SAMPLE
    ]


def check(role):
    cfg = json.loads(Path("/client/client.json").read_bytes())
    sample = cfg["vault"] == "sample"
    if role == "pc":
        rows = asyncio.run(pc(cfg, SAMPLE if sample else SAMPLE[:1]))
    elif role == "daoyuan" and sample:
        rows = simulate_dm()
    else:
        raise ValueError
    if not all(
        row["ok"] and row["vault"] == cfg["vault"] and row["api_version"] == 1
        for row in rows
    ):
        raise ValueError
    if sample and not (
        rows[0]["total"] == 2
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


if __name__ == "__main__":
    try:
        if sys.argv[1] == "health":
            health()
        else:
            print(json.dumps(check(sys.argv[1])))
    except Exception as exc:  # noqa: BLE001 - never print credentials from SDK exceptions
        print("CHECK_FAILED", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
