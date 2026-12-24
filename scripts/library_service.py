"""Host-only shared library lifecycle. Run python -m scripts.library_service from the checkout."""

import argparse
import contextlib
import hashlib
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


P1_CLIENT = "6bd15fa169173a32b9c0766e4b69457400cfb02f3612c1ad0760ec7921eaa5cb"


def upgrade_client(home):
    preflight(home, allow_old=True)
    path = home / "daoyuan/daoyuan_library.py"
    current = (ROOT / "scripts/daoyuan_library.py").read_bytes()
    if path.read_bytes() != current:
        with tempfile.TemporaryDirectory(dir=home) as td:
            updated = Path(td) / path.name
            updated.write_bytes(current)
            updated.chmod(0o600)
            if hashlib.sha256(path.read_bytes()).hexdigest() != P1_CLIENT:
                raise Problem("CLIENT_MISMATCH")
            updated.replace(path)
    preflight(home)
    return {"ok": True, "status": "client_verified"}


def preflight(home, *, allow_old=False):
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
            if (
                allow_old
                and name == "daoyuan_library.py"
                and hashlib.sha256(path.read_bytes()).hexdigest() == P1_CLIENT
            ):
                continue
            if path.read_bytes() != (ROOT / "scripts" / name).read_bytes():
                raise Problem("CLIENT_MISMATCH")
        return cfg
    except (OSError, ValueError, TypeError, KeyError):
        raise Problem("INVALID_SERVICE_CONFIG") from None


def prepare_publisher(home, cfg):
    from hydrolitagent.daoyuan.workflow import save

    if "remote" in cfg:
        conf = home / "publish.conf"
        private(conf)
        if not conf.is_file() or conf.stat().st_nlink != 1:
            raise Problem("PRIVATE_PUBLISH_DRIVE_REQUIRED")
        grants = settings.check_remote(conf, write=True)
        if grants & settings.check_remote(home / "rclone.conf"):
            raise Problem("DISTINCT_DRIVE_GRANTS_REQUIRED")
    else:
        private(home / "sample")
    journal = home / "journal"
    binding = {k: v for k, v in cfg.items() if not k.endswith("_token")}
    file = journal / "binding.json"
    if journal.exists():
        for path in (journal, journal / "state", file):
            private(path)
        if json.loads(file.read_bytes()) != binding:
            raise Problem("VAULT_MISMATCH")
        return
    if "remote" not in cfg:
        from hydrolitagent.topics import cli

        sample_root = home / "sample"
        if any(p.is_symlink() for p in sample_root.rglob("*")):
            raise Problem("UNSAFE_PATH")
        if (
            not (sample_root / "topics/_generated/_topics.json").exists()
            and not cli.build(sample_root)["ok"]
        ):
            raise Problem("SAMPLE_FAILED")
    with tempfile.TemporaryDirectory(dir=home) as td:
        stage = Path(td) / "journal"
        (stage / "state").mkdir(mode=0o700, parents=True)
        stage.chmod(0o700)
        save(stage / "binding.json", binding)
        (stage / "binding.json").chmod(0o600)
        stage.rename(journal)


def approve(home, key):
    # An MCP client cannot call this function. Only the owner at a host TTY can.
    from hydrolitagent.daoyuan import workflow
    from hydrolitagent.library_service import actions, jobs
    from hydrolitagent.library_service.catalog import Library

    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise Problem("INTERACTIVE_APPROVAL_REQUIRED")
    cfg = preflight(home)
    if not (home / "journal").is_dir():
        raise Problem("PUBLISH_DISABLED")
    prepare_publisher(home, cfg)
    args = (cfg["vault"], cfg["marker"])
    lib = (
        Library.drive(cfg["remote"], *args)
        if "remote" in cfg
        else Library.local(home / "sample", *args)
    )
    engine = actions.Actions(lib, home / "journal/state")
    task = workflow.load(engine.path(key))
    if task.get("role") != "pc" or "result" in task or not task.get("confirmation"):
        raise Problem("APPROVAL_REQUIRED")
    compute = "remote" in task and "proposal" not in task
    info = jobs.consent(key, task) if compute else actions.describe(key, task)
    if compute and task["remote"]["kind"] == "brief":
        info["brief"] = task["remote"]
    if "route" in task:
        info["markdown"] = task["route"]
    if task.get("retry_consent"):
        info["retry"] = task["retry_status"]
    print(
        json.dumps({"vault": cfg["vault"], **info}, ensure_ascii=False, indent=2),
        file=sys.stderr,
    )
    print("请核对本次操作。仅同意上述操作时输入 confirmation 末 8 位", file=sys.stderr)
    if sys.stdin.readline().strip() != task["confirmation"][-8:]:
        raise Problem("APPROVAL_REQUIRED")
    engine.approve(key, task["confirmation"])
    return {"ok": True, "job": key, "status": "approved"}


@contextlib.contextmanager
def sample_worker(home, build):
    """Use a fresh, offline mini project. Never attach smoke to a live runner."""
    base = home.parent / "mylibrary-mini"
    base.mkdir(mode=0o700)
    (base / "disk").mkdir()
    mini.provision(base)
    env = mini.compose_env(base, smoke=True)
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
        MINI_VOLUME_ID=mini.volume(base),
    )
    project = "mylibrary-worker-test-" + secrets.token_hex(5)

    def compose(*args):
        subprocess.run(
            ["docker", "compose", "-p", project, "-f", str(mini.COMPOSE), *args],
            env=env,
            check=True,
        )

    try:
        if build:
            compose("build", "api")
        compose(
            "up",
            "--wait",
            "--wait-timeout",
            "120",
            "--no-build",
            "--pull",
            "never",
            "api",
            "runner",
        )
        yield project + "_access"
    finally:
        compose("down", "--timeout", "5")


def run(home, action, *, pc=False, build=True, publish=False, worker=False):
    if action == "smoke" and worker:
        with sample_worker(home, build) as network:
            return stack(home, action, pc, build, publish, network)
    return stack(
        home, action, pc, build, publish, mini.PROJECT + "_access" if worker else None
    )


def stack(home, action, pc, build, publish, worker):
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

    def overlay(name):
        base.extend(["-f", str(ROOT / f"docker/compose.library-{name}.yml")])

    if action == "stop":
        overlay("publish")
        compose("stop", "mylibrary", "publisher")
        return {"ok": True, "status": "stopped"}

    config = preflight(home)
    if "remote" in config:
        private(home / "rclone.conf")
        base.extend(["-f", str(ROOT / "docker/compose.library-drive.yml")])
    if pc:
        overlay("pc")
    if publish:
        prepare_publisher(home, config)
        overlay("publish")
        if "remote" in config:
            overlay("publish-drive")
        if worker:
            path = home.parent / "mylibrary-mini/client/worker.json"
            private(path)
            if not path.is_file() or path.stat().st_nlink != 1:
                raise Problem("INVALID_NODE_CONFIG")
            env.update(
                LIBRARY_WORKER_CLIENT=str(path),
                LIBRARY_WORKER_NETWORK=worker,
            )
            overlay("worker")
    try:
        if action in ("smoke", "up"):
            if build:
                compose("build", "mylibrary")
            if action == "up" and not publish and (home / "journal").exists():
                # Stop any existing writable component on downgrade to read-only.
                overlay("publish")
                compose("stop", "publisher")
                del base[-2:]
            compose("up", "--wait", "--wait-timeout", "90", "--no-build", "mylibrary")

        def probe(role, *command):
            return json.loads(
                compose("run", "--rm", "--no-deps", "-T", role, *command, capture=True)
            )

        if smoke and publish:
            mutation = probe(
                "daoyuan",
                "python",
                "-m",
                "hydrolitagent.library_service.check",
                "worker" if worker else "publish",
            )
            if mutation.get("status") != "saved":
                raise Problem("PUBLISH_FAILED")
        result = probe("pc")
        if config["vault"] == "sample":
            if (
                result != probe("daoyuan")
                or result.get("total", 0) < 2
                or (smoke and result["total"] != 2 + int(publish))
            ):
                raise Problem("CLIENT_MISMATCH")
            result["simulated_feishu"] = True
            if smoke and publish:
                result["verified_commit"] = True
                result["attachment_verified"] = True
                result["worker_brief_verified"] = bool(worker)
        result["daoyuan_config_verified"] = True
        result["live_feishu_verified"] = False
        return result
    finally:
        if smoke:
            compose("down", "--timeout", "5", "--volumes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "smoke",
            "init-sample",
            "upgrade-client",
            "init-drive",
            "up",
            "check",
            "stop",
            "approve",
            "upload",
        ),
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
    parser.add_argument(
        "--publish",
        action="store_true",
        help="Enable the single publisher (up or smoke)",
    )
    parser.add_argument(
        "--worker",
        action="store_true",
        help="Use the mini stack (up --publish or disposable smoke --publish)",
    )
    parser.add_argument("--file", type=Path)
    parser.add_argument("--job")
    parser.add_argument("--request-id")
    opt = parser.parse_args()
    if (
        opt.publish
        and opt.action not in ("smoke", "up")
        or opt.worker
        and not opt.publish
        or (opt.action == "approve") != bool(opt.job)
        or (opt.action == "upload") != bool(opt.file)
        or (opt.request_id and opt.action != "upload")
    ):
        parser.error("check --publish, --worker, --file or --job")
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
    if opt.action == "upgrade-client":
        return upgrade_client(HOME)
    if opt.action == "approve":
        return approve(HOME, opt.job)
    if opt.action == "upload":
        from scripts import daoyuan_library as client

        preflight(HOME)
        return client.transfer(
            *client.credentials(HOME / "pc/client.json"),
            opt.file.absolute(),
            request_id=opt.request_id,
        )
    if opt.action == "smoke":
        with tempfile.TemporaryDirectory(prefix="mylibrary-read-") as td:
            home = Path(td).resolve() / "test"
            provision(home)
            return run(
                home,
                opt.action,
                build=not opt.no_build,
                publish=opt.publish,
                worker=opt.worker,
            )
    if opt.action.startswith("init-"):
        provision(
            HOME,
            settings.binding(json.loads(opt.binding.read_bytes()))
            if opt.binding
            else None,
        )
        return {"ok": True, "status": "initialized"}
    return run(
        HOME,
        opt.action,
        pc=opt.pc,
        build=not opt.no_build,
        publish=opt.publish,
        worker=opt.worker,
    )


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
