"""Streamed attachment upload for the desktop and trusted gateway paths.

The desktop path only ever sends its bearer token to loopback. The gateway
path requires the four trusted forwarding headers and a file below an
explicitly bounded inbox directory. Credentials are never printed.
"""

import hashlib
import http.client
import json
import os
import re
import ssl
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import quote

from hydrolitagent.common import Problem

LOCAL_HOST = "127.0.0.1:8766"
GATEWAY_HOST = "mylibrary:8766"
_VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
_GATEWAY_HEADERS = {
    "x-mylibrary-subject": "X-MyLibrary-Subject",
    "x-mylibrary-session": "X-MyLibrary-Session",
    "x-mylibrary-message": "X-MyLibrary-Message",
    "x-mylibrary-gateway": "X-MyLibrary-Gateway",
}


def credentials(path):
    """Load and validate one client export, returning ``(cfg, TLSContext)``.

    Args:
        path: Path to ``client.json`` containing vault, token and ca_pem.

    Returns:
        The validated config mapping and its pinned TLS context.

    Raises:
        Problem: ``INVALID_CLIENT`` for any unsafe or malformed export.
    """
    try:
        path = Path(path)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
            raise ValueError
        if os.name == "posix" and (
            path.resolve() != path
            or path.stat().st_mode & 0o077
            or path.stat().st_uid not in (0, os.getuid())
        ):
            raise ValueError
        cfg = json.loads(path.read_bytes())
        if (
            not isinstance(cfg, dict)
            or set(cfg) != {"ca_pem", "token", "vault"}
            or not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", cfg["vault"])
            or not re.fullmatch("[0-9a-f]{64}", cfg["token"])
            or not isinstance(cfg["ca_pem"], str)
            or not cfg["ca_pem"]
        ):
            raise ValueError
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=cfg["ca_pem"])
    except (OSError, TypeError, ValueError, KeyError):
        raise Problem("INVALID_CLIENT") from None
    return cfg, context


class PinnedReader:
    """Bound the HTTP body to the previously verified file and length."""

    def __init__(self, handle):
        """Capture the file signature that every read must keep matching.

        Args:
            handle: Open binary file handle positioned for reading.
        """
        self.handle = handle
        self.original = self.signature()
        self.remaining = self.original[-1]

    def signature(self):
        """Return the identity fields of the pinned file."""
        st = os.fstat(self.handle.fileno())
        return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size

    def read(self, n=-1):
        """Read at most the verified remainder, refusing any changed file.

        Args:
            n: Maximum number of bytes to read, or -1 for the remainder.

        Returns:
            The next block, empty only once the verified length is sent.
        """
        if self.signature() != self.original:
            raise Problem("ATTACHMENT_CHANGED")
        size = self.remaining if n < 0 else min(n, self.remaining)
        block = self.handle.read(size)
        if self.signature() != self.original or len(block) != size:
            raise Problem("ATTACHMENT_CHANGED")
        self.remaining -= size
        return block


@contextmanager
def _open_pinned(path, root):
    """Open a regular file without following links, optionally below ``root``.

    Args:
        path: Absolute file path to open.
        root: Optional bounded directory the resolved path must stay below.

    Yields:
        The open binary handle, pinned to the verified regular file.
    """
    if root is not None:
        if (
            not root.is_absolute()
            or root.is_symlink()
            or not root.is_dir()
            or ".." in root.parts
            or not path.resolve().is_relative_to(root.resolve())
        ):
            raise Problem("INVALID_ATTACHMENT")
        if any(part.startswith(".") for part in path.parts[1:]):
            raise Problem("INVALID_ATTACHMENT")
    if not path.is_absolute() or ".." in path.parts or path.name in ("", ".", ".."):
        raise Problem("INVALID_ATTACHMENT")
    if os.name == "posix" and path.anchor == "/":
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
            os.close(parent)
            parent = None
        except OSError:
            if parent is not None:
                os.close(parent)
            raise Problem("INVALID_ATTACHMENT") from None
        try:
            handle = os.fdopen(fd, "rb")
        except OSError:
            os.close(fd)
            raise Problem("INVALID_ATTACHMENT") from None
        with handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Problem("INVALID_ATTACHMENT")
            yield handle
        return
    prefix = Path(path.anchor)
    for part in path.parts[1:]:
        prefix = prefix / part
        if prefix.is_symlink():
            raise Problem("INVALID_ATTACHMENT")
    if path.is_symlink() or not path.is_file():
        raise Problem("INVALID_ATTACHMENT")
    try:
        handle = path.open("rb")
    except OSError:
        raise Problem("INVALID_ATTACHMENT") from None
    with handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Problem("INVALID_ATTACHMENT")
        yield handle


def _trusted_headers(headers):
    """Return the four trusted gateway headers under canonical names.

    Args:
        headers: Caller-supplied mapping of forwarding headers.

    Returns:
        A new mapping with exactly the four canonical header names.
    """
    if not isinstance(headers, dict):
        raise Problem("INVALID_CALLER")
    canonical = {}
    for name, value in headers.items():
        if not isinstance(name, str):
            raise Problem("INVALID_CALLER")
        target = _GATEWAY_HEADERS.get(name.lower())
        if target is None or target in canonical:
            raise Problem("INVALID_CALLER")
        if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
            raise Problem("INVALID_CALLER")
        canonical[target] = value
    if set(canonical) != set(_GATEWAY_HEADERS.values()):
        raise Problem("INVALID_CALLER")
    return canonical


def _send(cfg, context, host, headers, body):
    """POST one streamed body and map only safe response codes to ``Problem``.

    Args:
        cfg: Validated client config carrying vault and token.
        context: TLS context pinning the service certificate.
        host: Only a loopback or gateway-internal service host.
        headers: Request headers without the Authorization entry.
        body: Streamed file reader pinned to the verified bytes.

    Returns:
        The decoded service response mapping.
    """
    headers = dict(headers, Authorization="Bearer " + cfg["token"])
    try:
        with closing(
            http.client.HTTPSConnection(
                host, context=context, timeout=910, blocksize=128 * 1024
            )
        ) as conn:
            conn.request("POST", "/v1/files", body, headers)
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
    except Problem:
        raise
    except (OSError, ValueError, TypeError, http.client.HTTPException):
        raise Problem("SERVICE_UNAVAILABLE") from None


def transfer(cfg, context, path, headers=None, *, request_id=None, inbox=None):
    """Stream one attachment to ``POST /v1/files`` after pinning its bytes.

    The desktop form sends only to loopback and may carry ``request_id``.
    The gateway form requires all four trusted headers and ``inbox``; the
    server path is never taken from tool arguments.

    Args:
        cfg: Client config with vault and token, from :func:`credentials`.
        context: TLS context pinning the service certificate.
        path: Regular file to stream.
        headers: Optional complete set of trusted gateway headers.
        request_id: Desktop idempotency id, keyword-only.
        inbox: Bounded gateway directory, keyword-only.

    Returns:
        The decoded service response mapping.

    Raises:
        Problem: For invalid paths or headers, changed files, and safe
            service error codes. Credentials are never included.
    """
    try:
        vault = cfg["vault"]
        token = cfg["token"]
    except (TypeError, KeyError):
        raise Problem("INVALID_CLIENT") from None
    if (
        not isinstance(vault, str)
        or not vault
        or not isinstance(token, str)
        or not token
    ):
        raise Problem("INVALID_CLIENT")
    try:
        path = Path(path)
    except (TypeError, ValueError):
        raise Problem("INVALID_ATTACHMENT") from None
    if headers is None:
        if inbox is not None:
            raise Problem("INVALID_REQUEST")
        root = None
        host = LOCAL_HOST
        out = {}
        if request_id is not None:
            if not isinstance(request_id, str) or not re.fullmatch(
                "[A-Za-z0-9_-]{1,96}", request_id
            ):
                raise Problem("INVALID_REQUEST")
            out["X-MyLibrary-Request"] = request_id
    else:
        if inbox is None:
            raise Problem("INVALID_ATTACHMENT")
        if request_id is not None:
            raise Problem("INVALID_REQUEST")
        out = _trusted_headers(headers)
        root = Path(inbox)
        host = GATEWAY_HOST
    video = path.suffix.lower() in _VIDEO_SUFFIXES
    with _open_pinned(path, root) as handle:
        reader = PinnedReader(handle)
        size = reader.remaining
        if not 0 < size <= (2**31 if video else 4 * 2**20):
            raise Problem("INVALID_ATTACHMENT")
        digest = hashlib.sha256()
        while reader.remaining:
            digest.update(reader.read(128 * 1024))
        reader.remaining = size
        out.update(
            {
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
                "X-MyLibrary-Vault": vault,
                "X-Filename": quote(path.name),
                "X-Content-SHA256": digest.hexdigest(),
            }
        )
        handle.seek(0)
        return _send(cfg, context, host, out, reader)
