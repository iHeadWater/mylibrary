"""Host-only MyLibrary lifecycle. Run python -m scripts.library_service from the checkout."""

import argparse
import contextlib
import io
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from hydrolitagent.common import Problem
from hydrolitagent.library_service import auth, settings
from hydrolitagent.storage.local import Local
from hydrolitagent.topics.config import is_redirected

from . import library_clients as clients
from . import library_migration as migration

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home() / ".local/share/mylibrary-read"
PROJECT = "mylibrary-read"


def sample(vault, marker):
    """Exercise the native CLI only against a new, throwaway example library."""
    from hydrolitagent.topics import cli

    (vault / ".obsidian").mkdir()
    (vault / ".obsidian/mylibrary.id").write_text(marker, encoding="utf-8")
    for args in (
        ["rain", "--title", "雷达降雨"],
        ["river", "--title", "河流洪水", "--path", "方向/河流"],
    ):
        with contextlib.redirect_stdout(io.StringIO()):
            if cli.main(["new", *args, "--vault", str(vault), "--no-build", "--json"]) != 0:
                raise Problem("SAMPLE_FAILED")


def provision(home, binding=None):
    """Initialize an unused home with TLS and one topics.read desktop."""
    home = Path(home).absolute()
    if binding is None:
        binding = {"vault": "sample", "marker": secrets.token_hex(16)}
    if not isinstance(binding, dict):
        raise Problem("INVALID_BINDING")
    settings.binding(binding, sample="remote" not in binding)
    if clients.present(home):
        raise Problem("ALREADY_INITIALIZED")
    home.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.parent.resolve(strict=True) != home.parent:
        raise Problem("PRIVATE_CONFIG_REQUIRED")
    with tempfile.TemporaryDirectory(dir=home.parent) as directory:
        stage = Path(directory) / "stage"
        stage.mkdir(mode=0o700)
        for name in ("server", "clients", "clients/desktop", "sample"):
            (stage / name).mkdir(mode=0o700)
        if "remote" not in binding:
            sample(stage / "sample", binding["marker"])
            for entry in (stage / "sample").rglob("*"):
                entry.chmod(0o700 if entry.is_dir() else 0o600)
        server = stage / "server"
        pem = clients.generate_tls(server)
        token = secrets.token_hex(32)
        desktop = clients.record(clients.DESKTOP, "local", token, [auth.TOPICS_READ])
        clients.write_json(server / "settings.json", {"schema_version": 2, **binding})
        clients.write_json(server / "clients.json", clients.registry_doc([desktop]))
        clients.write_json(
            stage / "clients/desktop/client.json", clients.client_doc(binding["vault"], token, pem),
        )
        clients.validate_layout(stage)
        if clients.present(home):
            raise Problem("ALREADY_INITIALIZED")
        stage.rename(home)
        clients.sync_dir(home.parent)


def preflight(home):
    home = Path(home).absolute()
    clients.ensure_stable(home)
    cfg, _, _ = clients.validate_layout(home)
    if settings.load_server(home / "server", home / "rclone.conf") != cfg:
        raise Problem("INVALID_SERVICE_CONFIG")
    settings.private(home / "sample", directory=True)
    if "remote" not in cfg and Local(home / "sample").marker() != cfg["marker"]:
        raise Problem("VAULT_MISMATCH")
    return cfg


def prepare_publisher(home, cfg):
    home = Path(home).absolute()
    settings.private(home, directory=True)
    clients.ensure_stable(home)
    binding = settings.server_binding(cfg)
    if settings.load_server(home / "server", home / "rclone.conf") != cfg:
        raise Problem("VAULT_MISMATCH")
    if "remote" in binding:
        grants = settings.check_remote(home / "publish.conf", write=True)
        if grants & settings.check_remote(home / "rclone.conf"):
            raise Problem("DISTINCT_DRIVE_GRANTS_REQUIRED")
    else:
        settings.private(home / "sample", directory=True)
        if Local(home / "sample").marker() != binding["marker"]:
            raise Problem("VAULT_MISMATCH")
    journal = home / "journal"
    if clients.present(journal):
        clients.exact_folder(journal, {"binding.json", "state"})
        settings.private(journal / "state", directory=True)
        if settings.read_json(journal / "binding.json") != binding:
            raise Problem("VAULT_MISMATCH")
        return
    if "remote" not in binding:
        from hydrolitagent.topics import cli

        root = home / "sample"
        if any(is_redirected(path) for path in root.rglob("*")):
            raise Problem("UNSAFE_PATH")
        if not (root / "topics/_generated/_topics.json").exists() and not cli.build(root)["ok"]:
            raise Problem("SAMPLE_FAILED")
    with tempfile.TemporaryDirectory(dir=home) as directory:
        stage = Path(directory) / "journal"
        stage.mkdir(mode=0o700)
        (stage / "state").mkdir(mode=0o700)
        clients.write_json(stage / "binding.json", binding)
        stage.rename(journal)
        clients.sync_dir(home)


def approve(home, key):
    """Only a local caller's active, owned task may receive host TTY approval."""
    from hydrolitagent.library_service import actions, jobs
    from hydrolitagent.library_service.catalog import Library

    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise Problem("INTERACTIVE_APPROVAL_REQUIRED")
    cfg = preflight(home)
    journal = home / "journal"
    if not clients.present(journal):
        raise Problem("PUBLISH_DISABLED")
    prepare_publisher(home, cfg)
    args = (cfg["vault"], cfg["marker"])
    library = Library.drive(cfg["remote"], *args) if "remote" in cfg else Library.local(home / "sample", *args)
    state = journal / "state"
    task = settings.read_json(
        state / (actions.check_key(key) + ".json"),
        code="APPROVAL_REQUIRED", maximum=32 * settings.MAX_CONFIG,
    )
    if (
        not isinstance(task, dict)
        or task.get("client_type") != "local"
        or not settings.client_id(task.get("client_id"))
        or "result" in task
        or "writes" in task
        or not task.get("confirmation")
        or not actions._pending_actions(task)
    ):
        raise Problem("APPROVAL_REQUIRED")
    desktop = home / "clients" / task["client_id"] / "client.json"
    token = settings.read_json(desktop, code="APPROVAL_REQUIRED")["token"]
    caller = settings.load_registry(home / "server").authenticate(token, ())
    if caller.client_type != "local" or task.get("scope") != caller.scope(*args):
        raise Problem("APPROVAL_REQUIRED")
    auth.require_permissions(caller, *actions._default_required(task))
    compute = "remote" in task and "proposal" not in task
    info = jobs.consent(key, task) if compute else actions.describe(key, task)
    if compute and task["remote"]["kind"] == "brief":
        info["brief"] = task["remote"]
    if "route" in task:
        info["markdown"] = task["route"]
    if task.get("retry_consent"):
        info["retry"] = task["retry_status"]
    print(json.dumps({"vault": cfg["vault"], **info}, ensure_ascii=False, indent=2), file=sys.stderr)
    print("请核对本次操作。仅同意上述操作时输入 confirmation 末 8 位", file=sys.stderr)
    if sys.stdin.readline().strip() != task["confirmation"][-8:]:
        raise Problem("APPROVAL_REQUIRED")
    # The deployment lock serializes registry changes while the owner confirms.
    engine = actions.Actions(library, state)
    engine.approve(key, task["confirmation"])
    return {"ok": True, "job": key, "status": "approved"}


def migrate(home, *, dry_run=False):
    home = Path(home).absolute()
    with clients.deployment_lock(home):
        return migration.switch(home, dry_run=dry_run, action="migrate")


def rollback(home, *, dry_run=False):
    home = Path(home).absolute()
    with clients.deployment_lock(home):
        return migration.switch(home, dry_run=dry_run, action="rollback")


def _worker_service():
    try:
        from scripts import worker_service as mini
    except ImportError:
        raise Problem("DEPLOYMENT_SUPPORT_UNAVAILABLE") from None
    return mini


def _docker_env(mini, home):
    env = mini.compose_env(home, smoke=True)
    for key in ("DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"):
        env.pop(key, None)
    try:
        endpoint = mini.local_endpoint()
    except Problem:
        raise
    except Exception:
        raise Problem("LOCAL_DOCKER_REQUIRED") from None
    env.update(DOCKER_HOST=endpoint, BUILDX_BUILDER="default", COMPOSE_BAKE="false")
    return env


def require_stopped(home):
    """Refuse transitions while either deployment project or any bind user runs."""
    mini = _worker_service()
    env = _docker_env(mini, home)

    def docker(*args):
        try:
            return subprocess.check_output(["docker", *args], env=env, text=True).strip()
        except (OSError, subprocess.SubprocessError):
            raise Problem("DEPLOYMENT_STATUS_UNAVAILABLE") from None

    projects = {PROJECT, mini.PROJECT}
    for project in projects:
        if docker("ps", "-q", "--filter", f"label=com.docker.compose.project={project}"):
            raise Problem("DEPLOYMENT_RUNNING")
    for container in docker("ps", "-q").splitlines():
        mounts = settings.parse_json(
            docker("inspect", "--format", "{{json .Mounts}}", container),
            "DEPLOYMENT_STATUS_UNAVAILABLE",
        )
        if not isinstance(mounts, list):
            raise Problem("DEPLOYMENT_STATUS_UNAVAILABLE")
        for mount in mounts:
            if not isinstance(mount, dict):
                raise Problem("DEPLOYMENT_STATUS_UNAVAILABLE")
            if mount.get("Type") == "bind":
                source = mount.get("Source")
                if not isinstance(source, str) or not Path(source).is_absolute():
                    raise Problem("DEPLOYMENT_STATUS_UNAVAILABLE")
                source = Path(source)
                if source.is_relative_to(home) or home.is_relative_to(source):
                    raise Problem("DEPLOYMENT_RUNNING")


@contextlib.contextmanager
def sample_worker(home, build):
    """Use a fresh, offline mini project with no persistent Worker task volume."""
    mini = _worker_service()
    base = home.parent / "mylibrary-mini"
    base.mkdir(mode=0o700)
    (base / "disk").mkdir(mode=0o700)
    mini.provision(base)
    env = _docker_env(mini, base)
    env["MINI_VOLUME_ID"] = mini.volume(base)
    project = mini.PROJECT + "-test-" + secrets.token_hex(5)

    def compose(*args):
        subprocess.run(
            ["docker", "compose", "-p", project, "-f", str(mini.COMPOSE), *args],
            env=env, check=True,
        )

    try:
        if build:
            compose("build", "api")
        compose("up", "--wait", "--wait-timeout", "120", "--no-build", "--pull", "never", "api", "runner")
        yield project + "_access"
    finally:
        compose("down", "--timeout", "5")


def _restricted_host():
    return bool(os.environ.get("MYLIBRARY_DEDICATED_NODE")) or migration.on_legacy_node()


def _remote_worker_client(path):
    code = "INVALID_NODE_CONFIG"
    path = Path(path)
    if not path.is_absolute():
        raise Problem(code)
    data = settings.read_json(path, maximum=2048, code=code)
    if (
        not isinstance(data, dict)
        or data.keys() != {"origin", "token"}
        or not isinstance(data["origin"], str)
        or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", data["origin"])
        or not isinstance(data["token"], str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{40,128}", data["token"])
    ):
        raise Problem(code)
    origin = urlsplit(data["origin"])
    name = origin.hostname.removesuffix(".")
    try:
        port = origin.port
    except ValueError:
        raise Problem(code) from None
    if (
        port == 0
        or name in {"api", "mylibrary-api", "mylibrary-mini", "localhost"}
        or name.endswith(".localhost")
    ):
        raise Problem(code)
    if re.fullmatch(r"[0-9.]+", name):
        try:
            address = ipaddress.IPv4Address(name)
        except ValueError:
            raise Problem(code) from None
        if address.is_loopback or address.is_unspecified:
            raise Problem(code)
    elif not name or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in name.split(".")
    ):
        raise Problem(code)
    return path


def _local_reader(home):
    records, _ = settings.registry_records(home / "server")
    readers = {
        record["id"] for record in records
        if record["type"] == "local" and record["enabled"]
        and auth.TOPICS_READ in record.get("permissions", (auth.TOPICS_READ,))
    }
    return clients.DESKTOP if clients.DESKTOP in readers else min(readers, default=None)


def run(
    home, action, *, pc=False, build=True, publish=False, worker=False,
    multi_client=False, worker_client=None,
):
    if os.name != "posix" or _restricted_host():
        raise Problem("RUN_ON_DOCKER_HOST")
    if worker_client is not None and (action != "up" or not publish or not worker):
        raise Problem("INVALID_REQUEST")
    with clients.deployment_lock(home):
        if worker_client is not None:
            return stack(
                home, action, pc, build, publish, None, multi_client, worker_client=worker_client,
            )
        if action == "smoke" and worker:
            with sample_worker(home, build) as network:
                return stack(home, action, pc, build, publish, network, multi_client)
        network = _worker_service().PROJECT + "_access" if worker else None
        return stack(home, action, pc, build, publish, network, multi_client)


def stack(home, action, pc, build, publish, worker, multi_client=False, *, worker_client=None):
    smoke = action == "smoke"
    if worker_client is not None:
        if action != "up" or not publish:
            raise Problem("INVALID_REQUEST")
        worker_client = _remote_worker_client(worker_client)
    project = PROJECT + ("-test-" + secrets.token_hex(5) if smoke else "")
    mini = _worker_service()
    env = _docker_env(mini, home)
    for key in ("LIBRARY_PROBE_ID", "LIBRARY_WORKER_CLIENT", "LIBRARY_WORKER_NETWORK"):
        env.pop(key, None)
    env.update(LIBRARY_HOME=str(home), LIBRARY_UID=str(os.getuid()), LIBRARY_GID=str(os.getgid()))
    base = ["docker", "compose", "-p", project, "-f", str(ROOT / "docker/compose.library.yml")]

    def compose(*args, capture=False):
        return subprocess.run(
            [*base, *args], env=env, check=True,
            stdout=subprocess.PIPE if capture else None,
        ).stdout

    def overlay(name):
        base.extend(["-f", str(ROOT / f"docker/compose.library-{name}.yml")])

    if action == "stop":
        overlay("publish")
        compose("stop", "mylibrary", "publisher")
        return {"ok": True, "status": "stopped"}

    cfg = preflight(home)
    reader = _local_reader(home)
    if reader is not None:
        env["LIBRARY_PROBE_ID"] = reader  # The registry loader validates every path component.
    if "remote" in cfg:
        overlay("drive")
    if pc:
        overlay("pc")
    if smoke:
        if cfg["vault"] != "sample" or reader is None:
            raise Problem("INVALID_SMOKE_CONFIG")
        overlay("smoke")
    if publish:
        prepare_publisher(home, cfg)
        overlay("publish")
        if "remote" in cfg:
            overlay("publish-drive")
        if worker_client is not None:
            env["LIBRARY_WORKER_CLIENT"] = str(worker_client)
            overlay("worker-remote")
        elif worker:
            path = home.parent / "mylibrary-mini/client/worker.json"
            settings.private(path, code="INVALID_NODE_CONFIG")
            env.update(LIBRARY_WORKER_CLIENT=str(path), LIBRARY_WORKER_NETWORK=worker)
            overlay("worker")

    def probe(role, mode=None):
        command = ["python", "-m", "hydrolitagent.library_service.check", mode] if mode else []
        result = settings.parse_json(
            compose("run", "--rm", "--no-deps", "-T", role, *command, capture=True),
            "CHECK_FAILED",
        )
        if not isinstance(result, dict):
            raise Problem("CHECK_FAILED")
        return result

    try:
        if action in ("smoke", "up"):
            if build:
                compose("build", "mylibrary")
            if not publish and not smoke and clients.present(home / "journal"):
                overlay("publish")
                compose("stop", "publisher")
                del base[-2:]
            compose("up", "--wait", "--wait-timeout", "90", "--no-build", "--pull", "never", "mylibrary")
        if smoke and publish:
            mutation = probe("gateway-a", "worker" if worker else "publish")
            if mutation.get("ok") is not True or mutation.get("status") != "saved":
                raise Problem("PUBLISH_FAILED")
        if reader is None:
            compose(
                "exec", "-T", "mylibrary", "python", "-m",
                "hydrolitagent.library_service.check", "health", capture=True,
            )
            return {"ok": True, "api_version": 1, "check": "health_only"}
        result = probe("pc")
        if result.get("ok") is not True or result.get("api_version") != 1:
            raise Problem("CHECK_FAILED")
        if smoke:
            expected_total = 3 if publish else 2
            if (
                result.get("total") != expected_total
                or result != probe("gateway-a")
                or result != probe("gateway-b")
            ):
                raise Problem("CLIENT_MISMATCH")
            result["simulated_gateways"] = 2
            if multi_client:
                isolation = probe("gateway-b", "multi")
                if isolation.get("ok") is not True or isolation.get("isolated") is not True:
                    raise Problem("CLIENT_MISMATCH")
                result["isolated"] = True
            if publish:
                result.update(verified_commit=True, attachment_verified=True, worker_brief_verified=bool(worker))
        return result
    finally:
        if smoke:
            compose("down", "--timeout", "5", "--volumes")


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init-sample")
    actions.add_parser("init-drive").add_argument("--binding", type=Path, required=True)
    actions.add_parser("check")
    actions.add_parser("stop")
    for name in ("up", "smoke"):
        command = actions.add_parser(name)
        command.add_argument("--no-build", action="store_true")
        command.add_argument("--publish", action="store_true")
        command.add_argument("--worker", action="store_true")
        if name == "up":
            command.add_argument("--pc", action="store_true")
            command.add_argument("--worker-client", type=Path)
        else:
            command.add_argument("--multi-client", action="store_true")
    actions.add_parser("approve").add_argument("--job", required=True)
    upload = actions.add_parser("upload")
    upload.add_argument("--file", type=Path, required=True)
    upload.add_argument("--request-id", required=True)
    for name in ("migrate", "rollback"):
        actions.add_parser(name).add_argument("--dry-run", action="store_true")
    client = actions.add_parser("client").add_subparsers(dest="command", required=True)
    client.add_parser("list")
    for command in ("add", "permissions", "rotate", "disable", "enable"):
        entry = client.add_parser(command)
        entry.add_argument("--id", required=True)
        if command == "add":
            entry.add_argument("--type", choices=("local", "gateway"), required=True)
            entry.add_argument("--subject-id")
            entry.add_argument("--permissions")
        elif command == "permissions":
            entry.add_argument("--set", dest="permissions", required=True)
    return parser


def main():
    parser = _parser()
    opt = parser.parse_args()
    action = opt.action
    worker_client = getattr(opt, "worker_client", None)
    if worker_client is not None and (
        not opt.worker or not opt.publish or not worker_client.is_absolute()
    ):
        parser.error("--worker-client requires up --publish --worker and an absolute path")
    if getattr(opt, "worker", False) and not opt.publish:
        parser.error("--worker requires --publish")
    if _restricted_host():
        raise Problem("RUN_ON_DOCKER_HOST")
    if action == "client":
        return clients.manage(
            HOME, opt.command, client=getattr(opt, "id", None), kind=getattr(opt, "type", None),
            subject=getattr(opt, "subject_id", None), permissions=getattr(opt, "permissions", None),
        )
    if os.name != "posix":
        raise Problem("RUN_ON_DOCKER_HOST")
    if action in {"migrate", "rollback"}:
        with clients.deployment_lock(HOME):
            if not opt.dry_run:
                require_stopped(HOME)
            return migration.switch(HOME, dry_run=opt.dry_run, action=action)
    if action in {"init-sample", "init-drive"}:
        binding = None
        if action == "init-drive":
            binding = settings.binding(settings.read_json(opt.binding, code="INVALID_BINDING"))
        provision(HOME, binding)
        return {"ok": True, "status": "initialized"}
    if action == "approve":
        with clients.deployment_lock(HOME):
            return approve(HOME, opt.job)
    if action == "upload":
        from hydrolitagent.library_service import interface

        if not interface.valid_request_id(opt.request_id):
            raise Problem("INVALID_REQUEST")
        with clients.deployment_lock(HOME):
            server_cfg = preflight(HOME)
            if not clients.present(HOME / "journal"):
                raise Problem("PUBLISH_DISABLED")
            prepare_publisher(HOME, server_cfg)
            try:
                from hydrolitagent.library_service import transfer
            except ImportError:
                raise Problem("DEPLOYMENT_SUPPORT_UNAVAILABLE") from None
            cfg, context = transfer.credentials(HOME / "clients/desktop/client.json")
            caller = settings.load_registry(HOME / "server").authenticate(cfg["token"], ())
            auth.require_permissions(caller, auth.ARCHIVE_WRITE)
            return transfer.transfer(
                cfg, context, opt.file.absolute(), request_id=opt.request_id,
            )
    if action == "smoke":
        with tempfile.TemporaryDirectory(prefix="mylibrary-read-") as directory:
            home = Path(directory).resolve() / "test"
            provision(home)
            subject = secrets.token_hex(32)
            permissions = [auth.TOPICS_READ]
            if opt.publish:
                permissions.extend([auth.NOTES_READ, auth.ARCHIVE_WRITE])
            if opt.worker:
                permissions.append(auth.WORKER_EXECUTE)
            clients.manage(
                home, "add", client="gateway-a", kind="gateway", subject=subject,
                permissions=",".join(permissions),
            )
            clients.manage(home, "add", client="gateway-b", kind="gateway", subject=subject)
            return run(
                home, action, build=not opt.no_build, publish=opt.publish,
                worker=opt.worker, multi_client=opt.multi_client,
            )
    return run(
        HOME, action, pc=getattr(opt, "pc", False), build=not getattr(opt, "no_build", False),
        publish=getattr(opt, "publish", False), worker=getattr(opt, "worker", False),
        worker_client=worker_client,
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(main()))
    except Exception as exc:
        code = str(exc) if isinstance(exc, Problem) else ""
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code):
            code = "SERVICE_COMMAND_FAILED"
        print(json.dumps({"ok": False, "error": code}))
        sys.exit(2)
