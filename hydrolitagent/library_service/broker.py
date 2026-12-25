"""Private, bounded RPC on a Unix socket shared only by the API and publisher."""

import asyncio
import json
import os
import socketserver
from contextlib import suppress
from pathlib import Path

from hydrolitagent.common import Problem

from . import auth
from .context import Caller

SOCKET = "/ipc/publish.sock"
MAX_BUSINESS = 1024 * 1024
MAX_ENVELOPE = 64 * 1024
MAX_MESSAGE = MAX_BUSINESS + MAX_ENVELOPE
MAX_RESULT = 6 * 2**20


def encode_caller(caller):
    """Serialize the server-owned Caller without losing the permission set."""
    if not isinstance(caller, Caller):
        raise Problem("INVALID_CALLER")
    return {
        "client_id": caller.client_id,
        "client_type": caller.client_type,
        "subject_id": caller.subject_id,
        "session_id": caller.session_id,
        "message_id": caller.message_id,
        "permissions": sorted(caller.permissions),
    }


def decode_caller(data):
    """Rebuild a frozen Caller from the trusted broker header only."""
    if not isinstance(data, dict) or set(data) != {
        "client_id",
        "client_type",
        "subject_id",
        "session_id",
        "message_id",
        "permissions",
    }:
        raise Problem("INVALID_CALLER")
    permissions = data["permissions"]
    if (
        not isinstance(permissions, (list, tuple))
        or not all(
            isinstance(permission, str) and permission in auth.PERMISSIONS
            for permission in permissions
        )
        or len(set(permissions)) != len(permissions)
    ):
        raise Problem("INVALID_CALLER")
    return Caller(
        data["client_id"],
        data["client_type"],
        data["subject_id"],
        data["session_id"],
        data["message_id"],
        frozenset(permissions),
    )


def _business_size(data):
    try:
        encoded = json.dumps(
            data, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        raise Problem("INVALID_REQUEST") from None
    if len(encoded) > MAX_BUSINESS:
        raise Problem("REQUEST_TOO_LARGE")
    return len(encoded)


class Broker:
    def __init__(self, path=SOCKET):
        self.path = path

    async def call(self, caller, tool, data, stream=None):
        payload = encode_caller(caller)
        _business_size(data)
        header = (
            json.dumps(
                [payload, tool, data], ensure_ascii=False, separators=(",", ":")
            ).encode()
            + b"\n"
        )
        if len(header) > MAX_MESSAGE:
            raise Problem("REQUEST_TOO_LARGE")
        try:
            async with asyncio.timeout(900):
                reader, writer = await asyncio.open_unix_connection(
                    self.path, limit=MAX_RESULT
                )
                try:
                    writer.write(header)
                    await writer.drain()
                    # The publisher can reject an upload before the first media byte.
                    if stream is not None and await reader.readexactly(1) == b"+":
                        async for chunk in stream:
                            writer.write(chunk)
                            await writer.drain()
                        writer.write_eof()
                    return json.loads(await reader.readline())
                finally:
                    writer.close()
                    with suppress(OSError):
                        await writer.wait_closed()
        except (OSError, asyncio.IncompleteReadError, ValueError):
            raise Problem("PUBLISHER_UNAVAILABLE") from None


class Incoming:
    """Send a one-byte continue signal when the validated store starts reading."""

    def __init__(self, handler):
        self.handler = handler
        self.started = False

    def read(self, size):
        if not self.started:
            self.handler.wfile.write(b"+")
            self.started = True
        return self.handler.rfile.read(size)


class Request(socketserver.StreamRequestHandler):
    timeout = 180

    def handle(self):
        stream = None
        try:
            line = self.rfile.readline(MAX_MESSAGE + 1)
            if not line.endswith(b"\n") or len(line) > MAX_MESSAGE:
                raise Problem("INVALID_REQUEST")
            identity, tool, data = json.loads(line)
            if not isinstance(tool, str):
                raise Problem("INVALID_REQUEST")
            _business_size(data)
            if tool == "upload_file":
                stream = Incoming(self)
            result = self.server.engine.execute(
                decode_caller(identity), tool, data, stream=stream
            )
            answer = json.dumps(result, ensure_ascii=False).encode()
            if len(answer) >= MAX_RESULT:
                raise Problem("RESPONSE_TOO_LARGE")
        except Problem as exc:
            answer = json.dumps({"ok": False, "error": str(exc)}).encode()
        except Exception:  # noqa: BLE001 - don't forward client parameters or internal paths
            answer = b'{"ok":false,"error":"PUBLISH_FAILED"}'
        with suppress(OSError):
            if stream and not stream.started:
                self.wfile.write(b"-")
            self.wfile.write(answer + b"\n")


def serve(path, engine):
    # Unix-only publisher. Importable by the PC adapter on other platforms.
    class Publisher(socketserver.ThreadingUnixStreamServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass  # disconnects never invalidate durable receipts

    server = Publisher(str(path), Request)
    server.engine = engine
    return server


def main():
    from . import settings
    from .actions import Actions
    from .catalog import Library

    os.umask(0o077)
    base = Path("/publish")
    cfg = json.loads((base / "binding.json").read_bytes())
    settings.binding(cfg, sample="remote" not in cfg)
    args = cfg["vault"], cfg["marker"]
    if "remote" in cfg:
        settings.check_remote(Path("/drive/publish.conf"), write=True)
        library = Library.drive(cfg["remote"], *args)
    else:
        library = Library.local("/vault", *args)
    engine = Actions(library, base / "state")
    Path(SOCKET).unlink(missing_ok=True)
    with serve(SOCKET, engine) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
