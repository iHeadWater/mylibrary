"""Manage just the MyLibrary services. No access to a gateway, vault or Docker socket from containers."""

import argparse
import json
import os
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
from pathlib import Path

COMPOSE = Path(__file__).resolve().parents[1] / "docker/compose.daoyuan-mini.yml"
GIB = 1024**3
NAME = "mylibrary-api"
PROJECT = "mylibrary-mini"


class Error(Exception):
    pass


def check_space(home):
    # The APFS image grows on the host, even if its virtual volume still has space.
    if shutil.disk_usage(home).free < 12 * GIB:
        raise Error("HOST_LOW_SPACE")


def check_disk(disk):
    usage = shutil.disk_usage(disk)
    if disk.is_symlink() or not os.path.ismount(disk) or not 0 < usage.total <= 8 * GIB:
        raise Error("JOB_VOLUME_REQUIRED")
    if usage.free < GIB:
        raise Error("NODE_LOW_SPACE")


def mount_disk(home):
    """A sparse APFS image bounds all work across uploads, retries and container restarts."""
    if sys.platform != "darwin":
        raise Error("MACOS_REQUIRED")
    disk = home / "disk"
    image = home / "jobs.sparseimage"
    if disk.is_symlink() or image.is_symlink():
        raise Error("UNSAFE_PATH")
    disk.mkdir(mode=0o700, exist_ok=True)
    if not os.path.ismount(disk):
        if any(disk.iterdir()):
            raise Error("JOB_VOLUME_REQUIRED")
        if not image.exists():
            if (home / "volume-id").exists():
                raise Error("JOB_VOLUME_MISSING")
            subprocess.run(
                [
                    "hdiutil",
                    "create",
                    "-quiet",
                    "-type",
                    "SPARSE",
                    "-size",
                    "8g",
                    "-fs",
                    "APFS",
                    "-volname",
                    "MyLibrary Jobs",
                    str(image),
                ],
                check=True,
            )
        subprocess.run(
            [
                "hdiutil",
                "attach",
                "-quiet",
                "-nobrowse",
                "-owners",
                "off",
                "-mountpoint",
                str(disk),
                str(image),
            ],
            check=True,
        )
    check_disk(disk)


def volume(home):
    """Never initialize a replacement under an absent mount."""
    jobs = home / "disk/jobs"
    identity = home / "volume-id"
    marker = jobs / ".volume"
    if jobs.is_symlink() or marker.is_symlink() or identity.is_symlink():
        raise Error("UNSAFE_PATH")
    if not jobs.exists() and not identity.exists():
        jobs.mkdir(mode=0o700)
        value = secrets.token_hex(16)
        marker.write_text(value)
        identity.write_text(value)
    if (
        not identity.is_file()
        or not marker.is_file()
        or marker.read_text() != identity.read_text()
    ):
        raise Error("JOB_VOLUME_MISMATCH")
    return identity.read_text()


def provision(home):
    """Generate a service-specific TLS certificate and a separate, read-only client export."""
    server = home / "server"
    client = home / "client"
    if server.is_symlink() or client.is_symlink():
        raise Error("UNSAFE_PATH")
    if not server.exists() and not client.exists():
        with tempfile.TemporaryDirectory(dir=home) as td:
            root = Path(td)
            private = root / "server"
            public = root / "client"
            private.mkdir(mode=0o700)
            public.mkdir(mode=0o700)
            config = root / "openssl.cnf"
            config.write_text(
                "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=server\n"
                f"[dn]\nCN={NAME}\n[server]\nsubjectAltName=DNS:{NAME}\n"
                "basicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature,keyEncipherment\n"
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
                    str(config),
                    "-keyout",
                    str(private / "server.key"),
                    "-out",
                    str(private / "server.crt"),
                ],
                check=True,
                stderr=subprocess.DEVNULL,
            )
            token = secrets.token_hex(32)
            (private / "token").write_text(token)
            doc = dict(
                origin=f"https://{NAME}:8765",
                token=token,
                ca_pem=(private / "server.crt").read_text(),
            )
            for folder in (private, public):
                (folder / "worker.json").write_text(json.dumps(doc))
                for f in folder.iterdir():
                    f.chmod(0o600)
            private.rename(server)
            public.rename(client)
    for path in (
        server / "server.crt",
        server / "server.key",
        server / "token",
        server / "worker.json",
        client / "worker.json",
    ):
        if (
            not path.is_file()
            or path.is_symlink()
            or path.stat().st_mode & 0o077
            or path.stat().st_uid != os.getuid()
        ):
            raise Error("INVALID_SERVICE_CONFIG")
    doc = json.loads((client / "worker.json").read_bytes())
    if doc != json.loads((server / "worker.json").read_bytes()) or doc != dict(
        origin=f"https://{NAME}:8765",
        token=(server / "token").read_text(),
        ca_pem=(server / "server.crt").read_text(),
    ):
        raise Error("INVALID_SERVICE_CONFIG")
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
        server / "server.crt", server / "server.key"
    )


def compose_env(home, *, smoke):
    # Do not auto-load a project .env or let a caller splice in unrelated Compose services.
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("COMPOSE_", "MINI_", "MYLIBRARY_"))
    }
    env.update(
        COMPOSE_DISABLE_ENV_FILE="1",
        MINI_HOME=str(home),
        MINI_UID=str(os.getuid()),
        MINI_GID=str(os.getgid()),
        MINI_OFFLINE=str(smoke).lower(),
        MINI_HOST_CHECKED_VOLUME="0",
    )
    for name in ("DASHSCOPE_API_KEY", "DEEPSEEK_API_KEY"):
        if smoke:
            env[name] = ""
    return env


def local_endpoint():
    # Docker Desktop context names vary. Resolve once, then pin the local socket
    # for the build, lifecycle commands and probe, including stop.
    if os.getenv("BUILDX_BUILDER", "default") != "default" or os.getenv(
        "BUILDKIT_HOST"
    ):
        raise Error("LOCAL_DOCKER_REQUIRED")
    endpoint = os.getenv("DOCKER_HOST")
    if not endpoint or os.getenv("DOCKER_CONTEXT"):
        endpoint = subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            text=True,
        ).strip()
    if endpoint not in (
        "unix:///var/run/docker.sock",
        f"unix://{Path.home()}/.docker/run/docker.sock",
        f"unix://{Path.home()}/.docker/desktop/docker.sock",
    ):
        raise Error("LOCAL_DOCKER_REQUIRED")
    return endpoint


def run(home, action, *, build):
    endpoint = local_endpoint()
    smoke = action == "smoke"
    project = PROJECT + ("-test-" + secrets.token_hex(5) if smoke else "")
    env = compose_env(home, smoke=smoke)
    for key in (
        "DOCKER_CONTEXT",
        "DOCKER_TLS",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
    ):
        env.pop(key, None)
    env.update(DOCKER_HOST=endpoint, BUILDX_BUILDER="default", COMPOSE_BAKE="false")
    env["MINI_VOLUME_ID"] = "unavailable"

    def compose(*args):
        subprocess.run(
            [
                "docker",
                "compose",
                "--project-name",
                project,
                "--file",
                str(COMPOSE),
                *args,
            ],
            check=True,
            env=env,
        )

    if action == "stop":
        compose("stop", "api", "runner")
        return
    if action == "status":
        if not (home / "volume-id").is_file():
            raise Error("NOT_INITIALIZED")
        env["MINI_VOLUME_ID"] = (home / "volume-id").read_text()
        compose("run", "--rm", "--no-deps", "-T", "probe", "doctor")
        return
    if smoke:
        (home / "disk").mkdir()
    elif sys.platform != "darwin":
        raise Error("MACOS_REQUIRED")
    check_space(home)
    provision(home)
    if build:
        compose("build", "--builder", "default", "api")
    if not smoke:
        check_space(home)
        mount_disk(home)
        if action == "up" and sys.platform == "darwin":
            env["MINI_HOST_CHECKED_VOLUME"] = "1"
    env["MINI_VOLUME_ID"] = volume(home)
    try:
        compose(
            "up",
            "--detach",
            "--wait",
            "--wait-timeout",
            "120",
            "--no-build",
            "--pull",
            "never",
            "api",
            "runner",
        )
        compose(
            "run", "--rm", "--no-deps", "-T", "probe", "sample" if smoke else "doctor"
        )
        if smoke:
            compose("restart", "--timeout", "5", "api", "runner")
            compose(
                "up",
                "--wait",
                "--wait-timeout",
                "90",
                "--no-build",
                "--no-recreate",
                "api",
                "runner",
            )
            compose("run", "--rm", "--no-deps", "-T", "probe", "verify")
    finally:
        if smoke:
            compose("down", "--timeout", "5")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("smoke", "up", "status", "stop"))
    parser.add_argument(
        "--no-build",
        action="store_true",
        help="Reuse the local image for this revision",
    )
    opts = parser.parse_args()
    if os.name != "posix":
        print(json.dumps(dict(ok=False, error="POSIX_REQUIRED")))
        return 2
    os.umask(0o077)
    try:
        if (
            any(name.startswith("HERMES_") for name in os.environ)
            or Path("/opt/data/profiles/daoyuan").exists()
        ):
            raise Error("RUN_ON_DOCKER_HOST")
        if opts.action == "smoke":
            with tempfile.TemporaryDirectory(prefix="mylibrary-test-") as temp:
                run(Path(temp).resolve(), opts.action, build=not opts.no_build)
        else:
            home = Path.home() / ".local/share/mylibrary-mini"
            if opts.action == "up":
                home.mkdir(mode=0o700, parents=True, exist_ok=True)
            if (
                not home.is_dir()
                or home.is_symlink()
                or home.stat().st_mode & 0o077
                or home.stat().st_uid != os.getuid()
            ):
                raise Error("PRIVATE_HOME_REQUIRED")
            run(home, opts.action, build=not opts.no_build)
    except (Error, OSError, ValueError, subprocess.SubprocessError) as exc:
        print(
            json.dumps(
                dict(
                    ok=False,
                    error=str(exc)
                    if isinstance(exc, Error)
                    else "SERVICE_COMMAND_FAILED",
                )
            )
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
