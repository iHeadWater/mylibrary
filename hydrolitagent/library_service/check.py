"""TLS health probe and independent, isolated client checks for the Compose stack."""

import asyncio
import http.client
import json
import ssl
import subprocess
import sys
import tempfile
import time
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
        if not {name for name, _ in SAMPLE} <= {t.name for t in tools}:
            raise ValueError
        for name, args in calls:
            result = await session.call_tool(name, dict(vault=config["vault"], **args))
            if result.is_error:
                raise ValueError
            results.append(result.structured_content)
    return results


def simulate_dm(calls=SAMPLE, message="fixture", *, reject=False):
    # Only the private test client on the example network is allowed this fixture.
    env = {
        "HERMES_PROFILE": "daoyuan",
        "MYLIBRARY_VIDEO_ROOT": "/tmp/inbox",
        "HERMES_SESSION_PROFILE": "daoyuan",
        "HERMES_HOME": "/opt/data/profiles/daoyuan",
        "HERMES_SESSION_USER_ID": "sample-owner",
        "HERMES_SESSION_PLATFORM": "feishu",
        "HERMES_SESSION_CHAT_TYPE": "dm",
        "HERMES_SESSION_MESSAGE_ID": message,
        "HERMES_SESSION_CHAT_ID": "sample-chat",
        "HYDROLITAGENT_CAPTURE_OWNER": "feishu:sample-owner",
    }
    results = []
    for name, args in calls:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "/client/daoyuan_library.py", name],
            input=json.dumps(args, ensure_ascii=False).encode(),
            env=env,
            timeout=90,
            capture_output=True,
            check=False,
        )
        if proc.returncode != (2 if reject else 0):
            raise ValueError("operation failed", name)
        results.append(json.loads(proc.stdout))
    return results


def dm(name, message, **args):
    return simulate_dm([(name, args)], message)[0]


def confirm(name, message, draft):
    return dm(name, message, job=draft["job"], confirmation=draft["confirmation"])


def brief():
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
    job = dm("submit_job", "brief", brief={"paper": paper, "body": body})
    confirm("authorize_job", "compute", job)
    for _ in range(45):
        state = dm("get_job", "status", job=job["job"])
        if state["status"] not in ("running", "queued"):
            break
        time.sleep(1)
    if state["status"] != "ready":
        raise ValueError
    draft = dm("preview_change", "preview-card", job=job["job"])
    if body not in draft["markdown"]:
        raise ValueError
    result = confirm("commit_change", "save-card", draft)
    if result["source"] != "cards/PT44BCH3/card_brief.md":
        raise ValueError


def publish(worker):
    # Called exclusively by smoke --publish in a fresh project with synthetic data.
    spec = {
        "slug": "delta",
        "title": "三角洲",
        "goal": "了解案例",
        "steps": ["阅读资料"],
    }
    draft = simulate_dm(
        [
            (
                "preview_change",
                {"new_topic": spec, "link": {"url": "https://example.org/demo"}},
            )
        ],
        "proposal",
    )[0]
    auth = {k: draft[k] for k in ("job", "confirmation")}
    save = [("commit_change", auth)]
    if (
        simulate_dm(save, "proposal", reject=True)[0].get("error")
        != "CONFIRMATION_REQUIRED"
    ):
        raise ValueError
    result = simulate_dm(save, "approve")[0]
    if result != simulate_dm([("get_receipt", {"job": draft["job"]})], "verify")[0]:
        raise ValueError
    inbox = Path("/tmp/inbox")
    inbox.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=inbox) as td:
        source = Path(td) / "河流.txt"
        source.write_bytes(b"sample")
        uploaded = dm("upload_file", "upload", path=str(source))
        draft = dm(
            "preview_change", "draft-file", topic="river", attachment=uploaded["job"]
        )
        saved = confirm("commit_change", "save-file", draft)
        if (
            saved["material"] != "方向/河流/materials/河流.txt"
            or source.read_bytes() != b"sample"
        ):
            raise ValueError
    if worker:
        brief()
    return result


def check(role):
    cfg = json.loads(Path("/client/client.json").read_bytes())
    sample = cfg["vault"] == "sample"
    if role in ("publish", "worker") and sample:
        return publish(role == "worker")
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


if __name__ == "__main__":
    try:
        if sys.argv[1] == "health":
            health()
        else:
            print(json.dumps(check(sys.argv[1])))
    except Exception as exc:  # noqa: BLE001 - never print credentials from SDK exceptions
        print("CHECK_FAILED", type(exc).__name__, file=sys.stderr)
        sys.exit(2)
