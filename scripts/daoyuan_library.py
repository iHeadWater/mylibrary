"""Trusted Daoyuan DM adapter. Run with python -I -S, no project installation."""

import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import stat
import sys
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote

if __package__:
    from scripts.hermes_video_preflight import Problem, require_owner
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from hermes_video_preflight import Problem, require_owner

HOST = "mylibrary:8766"


def credentials(path):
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

    return cfg, context


def ask(path, tool, args):
    require_owner()
    if not isinstance(args, dict) or "vault" in args:
        raise Problem("INVALID_REQUEST")
    cfg, context = credentials(path)
    session = [
        os.environ["HERMES_SESSION_CHAT_ID"],
        os.getenv("HERMES_SESSION_THREAD_ID", ""),
    ]
    headers = {
        "X-Feishu-User": os.environ["HERMES_SESSION_USER_ID"],
        "X-MyLibrary-Message": hashlib.sha256(
            os.environ["HERMES_SESSION_MESSAGE_ID"].encode()
        ).hexdigest(),
        "X-MyLibrary-Session": hashlib.sha256(json.dumps(session).encode()).hexdigest(),
    }
    if tool == "upload_file":
        if set(args) != {"path"} or not isinstance(args["path"], str):
            raise Problem("INVALID_REQUEST")
        return transfer(cfg, context, Path(args["path"]), headers)
    body = json.dumps(
        {"tool": tool, "args": dict(vault=cfg["vault"], **args)}, ensure_ascii=False
    ).encode()
    headers["Content-Type"] = "application/json"
    result = send(cfg, context, HOST, "/v1/topics", headers, body)
    if tool == "read_image":
        result["preview_file"] = str(cache_preview(result))
        result.pop("jpeg", None)
    return result


def cache_preview(data):
    """A bounded, owner-requested still, never the movie or a local decode."""
    try:
        image = base64.b64decode(data["jpeg"], validate=True)
        checksum = hashlib.sha256(image).hexdigest()
        if checksum != data["sha256"] or not 0 < len(image) <= 4 * 2**20:
            raise ValueError
        root = Path(os.environ["HERMES_HOME"]) / "cache/mylibrary-previews"
        if root.resolve() != root:
            raise ValueError
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid():
            raise ValueError
        path = root / (checksum + ".jpg")
        if path.exists():
            if (
                path.resolve() != path
                or path.stat().st_size != len(image)
                or path.read_bytes() != image
            ):
                raise ValueError
        else:
            if sum(p.stat().st_size for p in root.iterdir()) + len(image) > 32 * 2**20:
                raise Problem("PREVIEW_CACHE_FULL")
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as handle:
                handle.write(image)
        return path
    except (OSError, TypeError, ValueError, KeyError):
        raise Problem("INVALID_IMAGE") from None


@contextmanager
def open_input(path, *, phone):
    """Open below a host-approved directory, pinning every component without links."""
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts:
        raise Problem("INVALID_ATTACHMENT")
    if phone:
        home = Path(os.environ["HERMES_HOME"])
        allowed = [
            home / name
            for name in (
                "cache/documents",
                "cache/videos",
                "video_cache",
                "document_cache",
                "mylibrary-video/inbox",
            )
        ]
        extra = os.getenv("MYLIBRARY_VIDEO_ROOT")
        if extra and Path(extra).is_absolute() and len(Path(extra).parts) >= 3:
            allowed.append(Path(extra))
        if not any(path.is_relative_to(root) for root in allowed) or any(
            p.startswith(".") for p in path.parts
        ):
            raise Problem("INVALID_ATTACHMENT")
    parent = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            next_fd = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
            )
            os.close(parent)
            parent = next_fd
        fd = os.open(
            path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
        )
    except OSError:
        raise Problem("INVALID_ATTACHMENT") from None
    finally:
        os.close(parent)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Problem("INVALID_ATTACHMENT")
        yield handle


class PinnedReader:
    """Bound the HTTP body to the previously verified file and length."""

    def __init__(self, handle):
        self.handle = handle
        self.original = self.signature()
        self.remaining = self.original[-1]

    def signature(self):
        st = os.fstat(self.handle.fileno())
        return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size

    def read(self, n=-1):
        if self.signature() != self.original:
            raise Problem("ATTACHMENT_CHANGED")
        size = self.remaining if n < 0 else min(n, self.remaining)
        block = self.handle.read(size)
        if self.signature() != self.original or len(block) != size:
            raise Problem("ATTACHMENT_CHANGED")
        self.remaining -= size
        return block


def transfer(cfg, context, path, headers=None, *, request_id=None):
    phone = headers is not None
    headers = headers or {}
    video = path.suffix.lower() in {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
    with open_input(path, phone=phone) as handle:
        reader = PinnedReader(handle)
        size = reader.remaining
        if not phone and request_id:
            if not re.fullmatch("[a-zA-Z0-9_-]{1,96}", request_id):
                raise Problem("INVALID_REQUEST")
            headers["X-MyLibrary-Request"] = request_id
        if not 0 < size <= (2**31 if video else 4 * 2**20):
            raise Problem("INVALID_ATTACHMENT")
        digest = hashlib.sha256()
        while reader.remaining:
            digest.update(reader.read(128 * 1024))
        reader.remaining = size
        headers.update(
            {
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
                "X-MyLibrary-Vault": cfg["vault"],
                "X-Filename": quote(path.name),
                "X-Content-SHA256": digest.hexdigest(),
            }
        )
        handle.seek(0)
        return send(
            cfg,
            context,
            HOST if phone else "127.0.0.1:8766",
            "/v1/file" if phone else "/v1/pc-file",
            headers,
            reader,
        )


def send(cfg, context, host, endpoint, headers, body):
    headers["Authorization"] = "Bearer " + cfg["token"]
    try:
        with closing(
            http.client.HTTPSConnection(
                host, context=context, timeout=910, blocksize=128 * 1024
            )
        ) as conn:
            conn.request("POST", endpoint, body, headers)
            response = conn.getresponse()
            if response.status in (401, 403):
                raise Problem("UNAUTHORIZED")
            if response.status not in (200, 400):
                raise ValueError
            data = json.loads(response.read(6 * 2**20 + 2048))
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
        raw = sys.stdin.buffer.read(131073)
        if len(raw) > 131072:
            raise Problem("REQUEST_TOO_LARGE")
        args = json.loads(raw)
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
    except (OSError, ValueError, RecursionError):
        code = "INVALID_REQUEST"
    print(json.dumps({"ok": False, "error": code}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
