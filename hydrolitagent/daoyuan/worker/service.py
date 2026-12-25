"""Entrypoints for the isolated Docker Desktop services and their private probe."""

import json
import os
import shutil
import sys
import time
from pathlib import Path

from hydrolitagent.daoyuan import remote
from hydrolitagent.daoyuan.contract import MIB, VERSION
from scripts.hermes_video_preflight import Problem

JOBS = Path("/jobs")
SERVER = Path("/server")


def limits(root=Path("/sys/fs/cgroup")):
    """Require enforced cgroup v2 caps, including on restart after a Docker update."""
    try:
        cpu, period = map(int, (root / "cpu.max").read_text().split())
        memory = int((root / "memory.max").read_text())
        pids = int((root / "pids.max").read_text())
        if 0 < cpu <= 2 * period and 0 < memory <= 4096 * MIB and 0 < pids <= 128:
            return
    except (ValueError, OSError):
        pass
    raise Problem("RESOURCE_LIMIT_REQUIRED")


def validate_host():
    from . import pipeline

    pipeline.assert_node()
    if os.environ["MYLIBRARY_SMOKE"] != "true":
        limits()
        if (
            os.environ.get("MYLIBRARY_HOST_CHECKED_VOLUME") != "1"
            and shutil.disk_usage(JOBS).total > 8192 * MIB
        ):
            raise Problem("JOB_VOLUME_REQUIRED")
    marker_path = JOBS / ".volume"
    if marker_path.is_symlink():
        raise Problem("JOB_VOLUME_REQUIRED")
    try:
        marker = marker_path.read_text()
    except OSError:
        raise Problem("JOB_VOLUME_REQUIRED") from None
    if marker != os.environ["MYLIBRARY_VOLUME_ID"]:
        raise Problem("JOB_VOLUME_REQUIRED")


def probe(action):
    client = remote.Client(Path("/client/state"), "0" * 20, "0" * 64)
    info = client.call("doctor")
    if info.get("status") != "online" or info.get("version") != VERSION:
        raise Problem("NODE_OFFLINE")
    result = dict(
        status="online",
        version=VERSION,
        video_configured=info["video_configured"],
        endpoints_called=False,
        reason=info.get("reason"),
    )
    if action == "sample":
        # Synthetic READY record. No video, Zotero, Drive or model access.
        paper = dict(
            schema_version=1,
            operation="paper_input",
            ok=True,
            status="READY",
            item=dict(
                item_key="PT44BCH3",
                title="Sample",
                item_type="conferencePaper",
                venue="test",
                date="2026",
            ),
            pdf=dict(attachment_key="RHWCWQT3", file_size_bytes=100, sha256="a" * 64),
        )
        body = "## 一句话\n\n这是离线启动测试使用的样例正文，验证容器中的任务队列和快读卡渲染程序可以正常工作。"
        client.call("submit", dict(kind="brief", id="PT44BCH3", paper=paper, body=body))
        for _ in range(45):
            if client.call("status")["status"] not in ("running", "queued"):
                break
            time.sleep(1)
        if body not in client.asset(0).decode("utf8"):
            raise Problem("SMOKE_FAILED")
        result["sample"] = "ready"
    if action == "verify":
        if client.call("status")[
            "status"
        ] != "ready" or "离线启动测试" not in client.asset(0).decode("utf8"):
            raise Problem("SMOKE_FAILED")
        result["restored"] = True
    print(json.dumps(result))


def main(action):
    if action in ("sample", "doctor", "verify"):
        return probe(action)
    validate_host()
    if action == "runner-health":
        if abs(time.time() - (JOBS / "heartbeat.json").stat().st_mtime) > 45:
            raise Problem("NODE_OFFLINE")
    elif action == "api-health":
        # Check the actual authenticated endpoint, not just a listening port.
        remote.Client(SERVER / "state", "0" * 20, "0" * 64).check(False)
    elif action == "api":
        os.environ["MYLIBRARY_NODE_TOKEN"] = (SERVER / "token").read_text()
        os.execvp(
            "gunicorn",
            [
                "gunicorn",
                "--no-control-socket",
                "--bind=0.0.0.0:8765",
                "--threads=4",
                "--timeout=3600",
                "--certfile=/server/server.crt",
                "--keyfile=/server/server.key",
                "hydrolitagent.daoyuan.worker.node:application()",
            ],
        )
    elif action == "runner":
        from . import runner

        runner.main()
    else:
        raise Problem("INVALID_ACTION")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (OSError, Problem, KeyError, ValueError) as exc:
        print(
            json.dumps(
                {
                    "error": str(exc)
                    if isinstance(exc, Problem)
                    else "SERVICE_UNAVAILABLE"
                }
            )
        )
        sys.exit(2)
