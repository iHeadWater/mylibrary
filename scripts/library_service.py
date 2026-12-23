"""Host-only P1 lifecycle. Run python -m scripts.library_service from the checkout."""

import argparse
import contextlib
import io
import json
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path

from hydrolitagent.library_service import settings
from scripts import daoyuan_service as mini
from scripts.hermes_video_preflight import Problem

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home() / ".local/share/mylibrary-read"
SAMPLE_OWNER = settings.SAMPLE_OWNER


def sample(vault, marker):
    """Exercise the native CLI only against a new, throwaway example library."""
    from hydrolitagent.topics import cli

    (vault / ".obsidian").mkdir()
    (vault / ".obsidian/mylibrary.id").write_text(marker)
    for args in [
        ["rain", "--title", "雷达降雨"],
        ["river", "--title", "河流洪水", "--path", "方向/河流"],
    ]:
        with contextlib.redirect_stdout(io.StringIO()):
            if (
                cli.main(["new", *args, "--vault", str(vault), "--no-build", "--json"])
                != 0
            ):
                raise Problem("SAMPLE_FAILED")


def provision(home, binding=None):
    """Create a fresh set of per-client credentials. Never rebind or reset an existing home."""
    if home.exists() or home.is_symlink():
        raise Problem("ALREADY_INITIALIZED")
    if binding is None:
        binding = {
            "vault": "sample",
            "marker": secrets.token_hex(16),
            "owner": SAMPLE_OWNER,
        }
    else:
        settings.binding(binding)
    home.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home.parent) as temp:
        stage = Path(temp) / "stage"
        stage.mkdir(mode=0o700)
        for name in ("server", "pc", "daoyuan", "sample"):
            (stage / name).mkdir(mode=0o700)
        if "remote" not in binding:
            sample(stage / "sample", binding["marker"])
        server = stage / "server"
        cfg = Path(temp) / "openssl.cnf"
        cfg.write_text(
            "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n"
            "[dn]\nCN=mylibrary\n[ext]\nsubjectAltName=DNS:mylibrary,DNS:localhost,IP:127.0.0.1\n"
            "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n"
        )
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-days",
                "365",
                "-sha256",
                "-config",
                str(cfg),
                "-keyout",
                str(server / "server.key"),
                "-out",
                str(server / "server.crt"),
            ],
            check=True,
            stderr=subprocess.DEVNULL,
        )
        config = dict(binding)
        for role, key in (("pc", "pc_token"), ("daoyuan", "phone_token")):
            config[key] = secrets.token_hex(32)
            client = {
                "token": config[key],
                "ca_pem": (server / "server.crt").read_text(),
                "vault": binding["vault"],
            }
            (stage / role / "client.json").write_text(json.dumps(client))
        for name in ("hermes_video_preflight.py", "daoyuan_library.py"):
            shutil.copyfile(ROOT / "scripts" / name, stage / "daoyuan" / name)
        (server / "settings.json").write_text(json.dumps(config))
        for path in stage.rglob("*"):
            if path.is_file():
                path.chmod(0o600)
        stage.rename(home)


def private(path):
    if (
        path.resolve() != path
        or path.stat().st_uid != os.getuid()
        or path.stat().st_mode & 0o077
    ):
        raise Problem("PRIVATE_CONFIG_REQUIRED")


def preflight(home):
    try:
        private(home)
        for role, expected_files in {
            "server": {"settings.json", "server.crt", "server.key"},
            "pc": {"client.json"},
            "daoyuan": {
                "client.json",
                "hermes_video_preflight.py",
                "daoyuan_library.py",
            },
        }.items():
            folder = home / role
            private(folder)
            if {f.name for f in folder.iterdir()} != expected_files:
                raise Problem("UNEXPECTED_MOUNT_CONTENT")
            for name in expected_files:
                path = folder / name
                private(path)
                if not path.is_file() or path.stat().st_nlink != 1:
                    raise Problem("PRIVATE_CONFIG_REQUIRED")
        if (home / "rclone.conf").exists():
            private(home / "rclone.conf")
        server = home / "server"
        cfg = settings.load_server(server, home / "rclone.conf")
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
            server / "server.crt", server / "server.key"
        )
        for role, key in (("pc", "pc_token"), ("daoyuan", "phone_token")):
            expected = {
                "vault": cfg["vault"],
                "token": cfg[key],
                "ca_pem": (server / "server.crt").read_text(),
            }
            if json.loads((home / role / "client.json").read_bytes()) != expected:
                raise Problem("CLIENT_MISMATCH")
        for name in ("daoyuan_library.py", "hermes_video_preflight.py"):
            path = home / "daoyuan" / name
            if path.read_bytes() != (ROOT / "scripts" / name).read_bytes():
                raise Problem("CLIENT_MISMATCH")
        return cfg
    except (OSError, ValueError, TypeError, KeyError):
        raise Problem("INVALID_SERVICE_CONFIG") from None


def run(home, action, *, pc=False, build=True):
    smoke = action == "smoke"
    private(home)
    project = "mylibrary-read" + ("-test-" + secrets.token_hex(5) if smoke else "")
    env = mini.compose_env(home, smoke=True)
    for key in (
        "DOCKER_CONTEXT",
        "DOCKER_TLS",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
    ):
        env.pop(key, None)
    env.update(
        DOCKER_HOST=mini.local_endpoint(),
        BUILDX_BUILDER="default",
        COMPOSE_BAKE="false",
        LIBRARY_HOME=str(home),
        LIBRARY_UID=str(os.getuid()),
        LIBRARY_GID=str(os.getgid()),
    )
    base = [
        "docker",
        "compose",
        "-p",
        project,
        "-f",
        str(ROOT / "docker/compose.library.yml"),
    ]

    def compose(*args, capture=False):
        return subprocess.run(
            [*base, *args],
            env=env,
            check=True,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    if action == "stop":
        compose("stop", "mylibrary")
        return {"ok": True, "status": "stopped"}

    config = preflight(home)
    if "remote" in config:
        private(home / "rclone.conf")
        base.extend(["-f", str(ROOT / "docker/compose.library-drive.yml")])
    if pc:
        base.extend(["-f", str(ROOT / "docker/compose.library-pc.yml")])
    try:
        if action in ("smoke", "up"):
            if build:
                compose("build", "mylibrary")
            compose("up", "--wait", "--wait-timeout", "90", "--no-build", "mylibrary")

        def probe(role):
            return json.loads(
                compose("run", "--rm", "--no-deps", "-T", role, capture=True)
            )

        result = probe("pc")
        if config["vault"] == "sample":
            if result != probe("daoyuan") or result.get("total") != 2:
                raise Problem("CLIENT_MISMATCH")
            result["simulated_feishu"] = True
        result["daoyuan_config_verified"] = True
        result["live_feishu_verified"] = False
        return result
    finally:
        if smoke:
            compose("down", "--timeout", "5")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("smoke", "init-sample", "init-drive", "up", "check", "stop")
    )
    parser.add_argument(
        "--binding",
        type=Path,
        help="Deployment-selected Drive binding JSON for init-drive",
    )
    parser.add_argument(
        "--pc", action="store_true", help="Publish on loopback only (up)"
    )
    parser.add_argument("--no-build", action="store_true")
    opt = parser.parse_args()
    if (
        (opt.action == "init-drive") != bool(opt.binding)
        or opt.pc
        and opt.action != "up"
    ):
        parser.error("check --binding or --pc")
    if (
        os.name != "posix"
        or any(k.startswith("HERMES_") for k in os.environ)
        or Path("/opt/data/profiles/daoyuan").exists()
    ):
        raise Problem("RUN_ON_DOCKER_HOST")
    if opt.action == "smoke":
        with tempfile.TemporaryDirectory(prefix="mylibrary-read-") as td:
            home = Path(td).resolve() / "test"
            provision(home)
            return run(home, opt.action, build=not opt.no_build)
    if opt.action.startswith("init-"):
        provision(
            HOME,
            settings.binding(json.loads(opt.binding.read_bytes()))
            if opt.binding
            else None,
        )
        return {"ok": True, "status": "initialized"}
    return run(HOME, opt.action, pc=opt.pc, build=not opt.no_build)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(main()))
    except (
        Problem,
        mini.Error,
        OSError,
        ValueError,
        KeyError,
        subprocess.SubprocessError,
    ) as exc:
        code = (
            str(exc)
            if isinstance(exc, (Problem, mini.Error))
            else "SERVICE_COMMAND_FAILED"
        )
        print(json.dumps({"ok": False, "error": code}))
        sys.exit(2)
