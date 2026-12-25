"""Per-user, read-only MyLibrary MCP host for Windows. Run with -m scripts.library_windows."""

import argparse
import asyncio
import json
import secrets
import ssl
import subprocess
import sys
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

# Login and MCP clients invoke this file by absolute path, with an arbitrary cwd.
ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))

from hydrolitagent.library_service import windows
from hydrolitagent.topics.config import TopicsError
from scripts.hermes_video_preflight import Problem

URL = "https://127.0.0.1:8766/mcp"


def command(action, *, hidden=False):
    python = Path(sys.executable)
    if hidden:
        python = python.with_name("pythonw.exe")
    return [str(python), str(Path(__file__).resolve()), action]


@contextmanager
def instance_lock(home):
    """Windows releases the lock even if the process dies. No PID-based kills."""
    import msvcrt

    with (home / "instance.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except PermissionError:
            yield False
        else:
            yield True


def running(home):
    with instance_lock(home) as acquired:
        return not acquired


def credentials(home):
    try:
        return json.loads((home / "client.json").read_bytes())
    except FileNotFoundError:
        raise Problem("NOT_INITIALIZED") from None


@asynccontextmanager
async def session(home):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    config = credentials(home)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cadata=config["ca_pem"])
    async with (
        httpx2.AsyncClient(
            headers={"Authorization": "Bearer " + config["token"]},
            verify=ctx,
            trust_env=False,
            timeout=60,
        ) as http,
        streamable_http_client(URL, http_client=http) as streams,
        ClientSession(*streams) as client,
    ):
        await client.initialize()
        yield client


async def check(home):
    from hydrolitagent.library_service.server import TOOLS

    async with session(home) as client:
        tools = sorted(t.name for t in (await client.list_tools()).tools)
        if tools != sorted(TOOLS):
            raise Problem("UNEXPECTED_TOOLS")
        result = await client.call_tool("list_topics", {"vault": "local", "limit": 1})
        data = result.structured_content or {}
        if result.is_error or not data.get("ok"):
            raise Problem(data.get("error", "QUERY_FAILED"))
        return {
            "status": "running",
            "url": URL,
            "vault": "local",
            "total": data["total"],
            "tools": tools,
        }


async def bridge(home):
    """Forward an agent's stdio connection to the shared HTTPS instance."""
    from mcp.server import Server
    from mcp.server.stdio import stdio_server

    async with session(home) as client:

        async def list_tools(ctx, params):
            return await client.list_tools()

        async def call_tool(ctx, params):
            return await client.call_tool(params.name, params.arguments)

        proxy = Server(
            "mylibrary", version="1", on_list_tools=list_tools, on_call_tool=call_tool
        )
        async with stdio_server() as streams:
            await proxy.run(*streams, proxy.create_initialization_options())


async def serve(home, library, config):
    import uvicorn

    from hydrolitagent.library_service.server import create_app

    # No publisher. The independent phone secret is never persisted or exported.
    app = create_app(library, config["token"], secrets.token_hex(32), "pc-only")
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=8766,
            proxy_headers=False,
            access_log=False,
            use_colors=False,  # pythonw.exe has no stdout at login.
            log_level="warning",
            ws="none",
            limit_concurrency=16,
            ssl_certfile=str(home / "server.crt"),
            ssl_keyfile=str(home / "server.key"),
        )
    )
    stop = home / "stop"

    async def watch():
        while not stop.exists():
            await asyncio.sleep(0.3)
        server.should_exit = True

    watcher = asyncio.create_task(watch())
    try:
        await server.serve()
    finally:
        watcher.cancel()
        stop.unlink(missing_ok=True)


def host(home, login):
    with instance_lock(home) as acquired:
        if not acquired:
            return
        (home / "stop").unlink(missing_ok=True)
        # Drive for desktop may mount after the user has signed in.
        deadline = time.monotonic() + (120 if login else 0)
        while True:
            try:
                library = windows.configured_library()
                break
            except (OSError, TopicsError, Problem):
                if time.monotonic() >= deadline or (home / "stop").exists():
                    raise
                time.sleep(2)
        config = windows.provision(home, library)
        library.read(library.vault, "list", {"limit": 1})
        asyncio.run(serve(home, library, config))


def up(home):
    library = windows.configured_library()
    initialized = (home / "client.json").is_file()
    if initialized and credentials(home)["binding"] != library.binding():
        raise Problem("VAULT_MISMATCH")
    process = None
    if not running(home):
        process = subprocess.Popen(
            command("serve"),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW
            | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    for _ in range(150):
        if (process is None or process.poll() is not None) and not running(home):
            raise Problem("START_FAILED_RUN_SERVE")
        if running(home) and (home / "client.json").is_file():
            if credentials(home)["binding"] != library.binding():
                raise Problem("VAULT_MISMATCH")
            try:
                return asyncio.run(check(home))
            except (OSError, ExceptionGroup):
                pass  # wait for TLS startup
        time.sleep(0.2)
    raise Problem("START_TIMEOUT")


def stop(home):
    if running(home):
        (home / "stop").touch()
        for _ in range(100):
            if not running(home):
                break
            time.sleep(0.2)
        else:
            raise Problem("STOP_TIMEOUT")
    return {"status": "stopped"}


def autostart(enable):
    import winreg

    name = "MyLibraryRead"
    subkey = r"Software\Microsoft\Windows\CurrentVersion\Run"
    value = subprocess.list2cmdline(command("login", hidden=True))
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        subkey,
        0,
        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
    ) as key:
        try:
            existing, _ = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            existing = None
        if existing is not None and existing != value:
            raise Problem("LOGIN_ENTRY_CONFLICT")
        if enable:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        elif existing:
            winreg.DeleteValue(key, name)
    return {"autostart": enable}


def run(action):
    if sys.platform != "win32":
        raise Problem("WINDOWS_REQUIRED")
    if action == "config":
        cmd, *args = command("stdio")
        return {"mcpServers": {"mylibrary": {"command": cmd, "args": args}}}
    if action == "disable-login":
        return autostart(False)
    home = windows.private_home()
    if action == "enable-login":
        up(home)
        return autostart(True)
    if action in ("serve", "login"):
        return host(home, action == "login")
    if action == "up":
        return up(home)
    if action == "stop":
        return stop(home)
    if not running(home):
        if action == "status":
            return {"status": "stopped"}
        raise Problem("NOT_RUNNING")
    if action == "stdio":
        return asyncio.run(bridge(home))
    return asyncio.run(check(home))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "up",
            "check",
            "status",
            "stop",
            "serve",
            "enable-login",
            "disable-login",
            "config",
            "stdio",
            "login",
        ),
    )
    action = parser.parse_args().action
    try:
        result = run(action)
    except (Problem, TopicsError, OSError, ValueError, KeyError, ExceptionGroup) as exc:
        while isinstance(exc, ExceptionGroup):
            exc = exc.exceptions[0]
        code = (
            str(exc)
            if isinstance(exc, Problem)
            else getattr(exc, "code", "SERVICE_UNAVAILABLE")
        )
        if sys.stderr:
            print(json.dumps({"ok": False, "error": code}), file=sys.stderr)
        return 2
    if result is not None and sys.stdout:
        print(json.dumps(result if action == "config" else dict(ok=True, **result)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
