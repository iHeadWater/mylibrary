"""Local yt-dlp runtime and opt-in YouTube settings. No network checks."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError, requires, version
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .online import SourceError

COOKIES = "MYLIBRARY_YOUTUBE_COOKIES_FILE"
PROXY = "MYLIBRARY_YOUTUBE_PROXY"


def child_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in (COOKIES, PROXY, "MYLIBRARY_VIDEO_CLIENTS_FILE")
        and not k.endswith("_API_KEY")
    }


def package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def ejs_version() -> str | None:
    """yt-dlp pins the matching local solver in its default extra."""
    installed = package_version("yt-dlp-ejs")
    if not installed:
        return None
    try:
        requirements = requires("yt-dlp")
    except PackageNotFoundError:
        return None
    for requirement in requirements or ():
        pin = re.match(r"yt-dlp-ejs\s*==\s*([^;\s]+)", requirement)
        if pin and installed != pin[1]:
            return None
    return installed


def youtube_runtime() -> str | None:
    for name, minimum in (("node", (22, 0)), ("deno", (2, 3))):
        path = shutil.which(name)
        if not path:
            continue
        try:
            result = subprocess.run(
                [path, "--version"],
                check=False,
                timeout=5,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=child_env(),
            )
            match = re.match(r"(?:v|deno )?(\d+)\.(\d+)\.", result.stdout)
            if (
                match
                and not result.returncode
                and tuple(map(int, match.groups())) >= minimum
            ):
                return f"{name}:{path}"
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _cookies(path: str) -> bytes:
    """Read the Netscape export once. yt-dlp can update only its private copy."""
    try:
        source = Path(path).expanduser()
        if not source.is_file():
            raise ValueError
        with source.open("rb") as stream:
            data = stream.read(16 * 1024**2 + 1)
        if len(data) > 16 * 1024**2 or b"\0" in data:
            raise ValueError
        lines = data.decode("utf-8-sig").splitlines()
        if not lines or lines[0].strip() not in (
            "# Netscape HTTP Cookie File",
            "# HTTP Cookie File",
        ):
            raise ValueError
        found = False
        for line in lines[1:]:
            line = line.removeprefix("#HttpOnly_")
            if not line.strip() or line.startswith("#"):
                continue
            domain, subdomains, route, secure, expiry, name, _ = line.split("\t")
            if (
                not domain
                or not name
                or not route.startswith("/")
                or subdomains not in ("TRUE", "FALSE")
                or secure not in ("TRUE", "FALSE")
                or (expiry and not expiry.isdigit())
            ):
                raise ValueError
            found = True
        if not found:
            raise ValueError
        return data.removeprefix(b"\xef\xbb\xbf")
    except (OSError, ValueError, RuntimeError):
        raise SourceError("COOKIES_INVALID") from None


def _proxy_config(raw: str) -> str:
    try:
        address = urlsplit(raw)
        if (
            address.scheme
            not in ("http", "https", "socks4", "socks4a", "socks5", "socks5h")
            or not address.hostname
            or address.port == 0
            or address.path not in ("", "/")
            or address.query
            or address.fragment
            or re.search(r"[\s\x00-\x1f\x7f\\]", raw)
        ):
            raise ValueError
    except ValueError:
        raise SourceError("PROXY_UNAVAILABLE") from None
    # Read via stdin to keep optional proxy credentials out of process listings.
    return "--proxy " + shlex.quote(raw) + "\n"


@contextmanager
def options(runtime: str | None, ejs: str | None):
    # Existing dedicated nodes ship plain yt-dlp. Keep their public-only
    # extraction mode if neither JS component is bundled. New installations
    # require both components and never silently downgrade their configuration.
    if not runtime and not ejs and os.getenv("MYLIBRARY_DEDICATED_NODE") == "1":
        yield ["--no-js-runtimes", "--no-remote-components"], None
        return
    if not runtime:
        raise SourceError("JS_RUNTIME_MISSING")
    if not ejs:
        raise SourceError("JS_COMPONENT_MISSING")
    args = ["--js-runtimes", runtime, "--no-remote-components"]
    proxy = os.environ.get(PROXY)
    config = _proxy_config(proxy) if proxy else None
    if config:
        args.extend(("--config-locations", "-"))
    cookies = os.environ.get(COOKIES)
    if not cookies:
        yield args, config
        return
    data = _cookies(cookies)
    with TemporaryDirectory(prefix="video-yt-") as folder:
        path = Path(folder) / "cookies.txt"
        path.write_bytes(data)
        path.chmod(0o600)
        yield [*args, "--cookies", str(path)], config
