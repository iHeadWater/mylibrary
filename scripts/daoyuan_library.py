"""Trusted Daoyuan DM adapter. Run with python -I -S, no project installation."""

import http.client
import json
import os
import re
import ssl
import sys
from contextlib import closing
from pathlib import Path

if __package__:
    from scripts.hermes_video_preflight import Problem, require_owner
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from hermes_video_preflight import Problem, require_owner

HOST = "mylibrary:8766"


def ask(path, tool, args):
    require_owner()
    if not isinstance(args, dict) or "vault" in args:
        raise Problem("INVALID_REQUEST")
    try:
        if (
            path.resolve() != path
            or not path.is_file()
            or path.stat().st_size > 8192
            or path.stat().st_mode & 0o077
            or path.stat().st_uid not in (0, os.getuid())
        ):
            raise ValueError
        cfg = json.loads(path.read_bytes())
        if (
            set(cfg) != {"ca_pem", "token", "vault"}
            or not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", cfg["vault"])
            or not re.fullmatch("[0-9a-f]{64}", cfg["token"])
        ):
            raise ValueError
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=cfg["ca_pem"])
    except (OSError, TypeError, ValueError, KeyError):
        raise Problem("INVALID_CLIENT") from None

    body = json.dumps({"tool": tool, "args": dict(vault=cfg["vault"], **args)}).encode()
    headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + cfg["token"],
        "X-Feishu-User": os.environ["HERMES_SESSION_USER_ID"],
    }
    try:
        with closing(
            http.client.HTTPSConnection(HOST, context=context, timeout=120)
        ) as conn:
            conn.request("POST", "/v1/topics", body, headers)
            response = conn.getresponse()
            if response.status in (401, 403):
                raise Problem("UNAUTHORIZED")
            if response.status not in (200, 400):
                raise ValueError
            data = json.loads(response.read(2**20 + 2048))
        if not isinstance(data, dict):
            raise TypeError
        if response.status == 400 and re.fullmatch(
            "[A-Z_]{1,64}", data.get("error", "")
        ):
            raise Problem(data["error"])
        if (
            response.status != 200
            or data.get("ok") is not True
            or data.get("api_version") != 1
            or data.get("vault") != cfg["vault"]
        ):
            raise ValueError
        return data
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        raise Problem("SERVICE_UNAVAILABLE") from None


def main():
    try:
        if len(sys.argv) != 2:
            raise Problem("INVALID_REQUEST")
        args = json.loads(sys.stdin.buffer.read(32769))
        print(
            json.dumps(
                ask(
                    Path(__file__).resolve().with_name("client.json"), sys.argv[1], args
                ),
                ensure_ascii=False,
            )
        )
        return 0
    except Problem as exc:
        code = str(exc)
    except (ValueError, RecursionError):
        code = "INVALID_REQUEST"
    print(json.dumps({"ok": False, "error": code}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
