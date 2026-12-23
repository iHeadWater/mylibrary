"""Optional operator-enabled tool for a dedicated Daoyuan gateway only."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = Path("/opt/data/profiles/daoyuan")
BUNDLE_SHA = "@APP_SHA256@"
FIELDS = ("job", "cloud_confirmation", "path")
NAME = "mylibrary_analyze_video"


def failure(code):
    return json.dumps({"ok": False, "error": code})


def analyze(args, **kwargs):
    """No arbitrary commands, keys, URLs or identity fields from tool callers."""
    try:
        from gateway.session_context import get_session_env
        from hermes_constants import get_hermes_home

        session = {
            "HERMES_SESSION_" + field: get_session_env("HERMES_SESSION_" + field)
            for field in (
                "PLATFORM",
                "PROFILE",
                "CHAT_ID",
                "CHAT_TYPE",
                "MESSAGE_ID",
                "USER_ID",
                "THREAD_ID",
            )
        }
        if (
            get_hermes_home() != HOME
            or os.getenv("HERMES_PROFILE") != "daoyuan"
            or session["HERMES_SESSION_PROFILE"] != "daoyuan"
            or session["HERMES_SESSION_PLATFORM"] != "feishu"
            or session["HERMES_SESSION_CHAT_TYPE"] != "dm"
        ):
            return failure("DAOYUAN_DM_REQUIRED")
        if (
            not isinstance(args, dict)
            or set(args) != set(FIELDS)
            or not all(isinstance(v, str) and len(v) <= 2048 for v in args.values())
        ):
            return failure("INVALID_REQUEST")
        app = HOME / "mylibrary-video/app.zip"
        if app.resolve() != app or not app.is_file() or app.stat().st_size > 1024**2:
            return failure("PLUGIN_VERSION_MISMATCH")
        data = app.read_bytes()
        if hashlib.sha256(data).hexdigest() != BUNDLE_SHA:
            return failure("PLUGIN_VERSION_MISMATCH")
        env = {
            k: os.environ[k]
            for k in (
                "DASHSCOPE_API_KEY",
                "DASHSCOPE_BASE_URL",
                "DASHSCOPE_API_HOST",
                "VIDEO_NOTES_CLOUD",
                "HYDROLITAGENT_CAPTURE_OWNER",
                "FEISHU_ALLOWED_USERS",
                "RCLONE_CONFIG",
                "MYLIBRARY_VIDEO_ROOT",
            )
            if k in os.environ
        }
        env.update(
            session,
            HERMES_HOME=str(HOME),
            HERMES_PROFILE="daoyuan",
            HOME=str(HOME),
            PATH="/usr/local/bin:/usr/bin:/bin",
        )
        # The operator explicitly enabled the China (Beijing) DashScope tool.
        env.setdefault(
            "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        if not env.get("DASHSCOPE_API_KEY"):
            return failure("CLOUD_NOT_CONFIGURED")
        # Run the exact bytes checked above. Never load profile code into the gateway.
        with tempfile.TemporaryDirectory() as folder:
            trusted = Path(folder) / "verified.zip"
            trusted.write_bytes(data)
            result = subprocess.run(
                [sys.executable, "-I", "-S", str(trusted), "analyze"],
                input=json.dumps(args).encode(),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=700,
            )
        return json.dumps(json.loads(result.stdout), ensure_ascii=False)
    except Exception:  # noqa: BLE001 - never return subprocess, profile or provider diagnostics
        return failure("VISION_TOOL_FAILED")


def register(ctx):
    ctx.register_tool(
        name=NAME,
        toolset="mylibrary-vision",
        handler=analyze,
        schema={
            "name": NAME,
            "description": "仅道元本人私聊，已确认原片备份及单独同意向北京百炼付费传输整段视频后，分析可见画面。",
            "parameters": {
                "type": "object",
                "properties": {k: {"type": "string"} for k in FIELDS},
                "required": list(FIELDS),
                "additionalProperties": False,
            },
        },
    )
