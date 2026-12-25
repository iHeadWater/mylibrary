"""Offline switches between the legacy and v2 deployment layouts."""

import os
import re
import shutil
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.library_service import auth, settings
from hydrolitagent.library_service.context import is_hex
from hydrolitagent.storage.local import Local

from . import library_clients as clients

_V1_DIRS = ("server", "pc", "daoyuan")
_V2_DIRS = ("server", "clients", "gateway")
_V1_SERVER = {"settings.json", "server.key", "server.crt"}
_V1_GATEWAY = {"client.json", "daoyuan_library.py", "hermes_video_preflight.py"}
_GRANTS = ("rclone.conf", "publish.conf")
_STATE_CODE = "UNKNOWN_JOURNAL_STATE"
_ACTIONS = {"preserve_file", "authorize_job", "commit_change"}
_PUBLICATION_RECEIPT_FIELDS = {
    "scope", "confirmation", "choice", "result", "created", "reply",
    "required", "preview_message", "marker", "backup_marker", "vault", "job", "status",
}


def on_legacy_node():
    return any(name.startswith("HERMES_") for name in os.environ) or Path(
        "/opt/data/profiles"
    ).exists()


def _validate_sample(home, binding):
    if "remote" not in binding:
        sample = home / "sample"
        settings.private(sample, directory=True)
        if Local(sample).marker() != binding["marker"]:
            raise Problem("VAULT_MISMATCH")


def _v1_layout(root, home):
    settings.private(root, directory=True)
    server = root / "server"
    clients.exact_folder(server, _V1_SERVER)
    clients.exact_folder(root / "pc", {"client.json"})
    clients.exact_folder(root / "daoyuan", _V1_GATEWAY)
    legacy = settings.read_json(server / "settings.json", code="INVALID_BINDING")
    if not isinstance(legacy, dict):
        raise Problem("INVALID_BINDING")
    fields = {"owner", "pc_token", "phone_token"}
    if (
        not fields <= legacy.keys()
        or not isinstance(legacy["owner"], str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", legacy["owner"])
        or not is_hex(legacy["pc_token"], 64)
        or not is_hex(legacy["phone_token"], 64)
        or legacy["pc_token"] == legacy["phone_token"]
    ):
        raise Problem("INVALID_BINDING")
    sample = "remote" not in legacy
    binding = settings.binding(
        {key: value for key, value in legacy.items() if key not in fields}, sample=sample,
    )
    if (legacy["owner"] == "sample-owner") != sample:
        raise Problem("INVALID_BINDING")
    pem = clients.server_certificate(server)
    for folder, key in (("pc", "pc_token"), ("daoyuan", "phone_token")):
        data = settings.read_json(root / folder / "client.json", code="CLIENT_MISMATCH")
        clients.check_client(data, binding["vault"], pem, clients.digest(legacy[key]))
    for name in _V1_GATEWAY - {"client.json"}:
        settings.private(root / "daoyuan" / name)
    _validate_sample(home, binding)
    return legacy, binding, pem


def _grants(root, binding, *, publisher):
    if "remote" not in binding:
        return ()
    read = settings.check_remote(root / _GRANTS[0])
    if publisher or clients.present(root / _GRANTS[1]):
        write = settings.check_remote(root / _GRANTS[1], write=True)
        if read & write:
            raise Problem("DISTINCT_DRIVE_GRANTS_REQUIRED")
        return _GRANTS
    return _GRANTS[:1]


def _state_json(path):
    return settings.read_json(path, code=_STATE_CODE, maximum=32 * settings.MAX_CONFIG)


def _classify(task, binding):
    if not isinstance(task, dict) or not is_hex(task.get("scope"), 64):
        raise Problem(_STATE_CODE)
    if "marker" in task and task["marker"] != binding["marker"]:
        raise Problem("VAULT_MISMATCH")
    if "backup_marker" in task and task["backup_marker"] != binding["marker"]:
        raise Problem("VAULT_MISMATCH")
    if "writes" in task or "release_reply" in task:
        raise Problem("UNFINISHED_PUBLICATION")
    result = task.get("result")
    if isinstance(result, dict) and result:
        if (
            result.get("cleanup_pending") or "cleanup_origin" in task
            or task.keys() & {"proposal", "catalog_files", "remote", "upload", "started_with"}
        ):
            raise Problem("TASKS_NOT_DRAINED")
        if (
            task.get("status", "saved") not in ("saved", "already_saved")
            or result.get("status", "saved") not in ("saved", "already_saved")
            or not result.keys() & {"source", "topic", "index", "material", "record", "note", "link"}
        ):
            raise Problem(_STATE_CODE)
        return
    if task.get("cancelled") is True and task.keys() <= {"scope", "cancelled", "required"}:
        return
    if (
        task.get("released") is True
        and clean(task.get("consent_reply"), 256)
        and task.keys() <= {"scope", "released", "consent_reply", "created", "retry"}
    ):
        return  # A legacy deduplication receipt, no live approval.
    if task.get("staging_removed") is True and task.get("backup_reply") and "upload" in task:
        return  # An original was preserved and its transport copy was already removed.
    if any(
        name in task for name in (
            "proposal", "remote", "upload", "catalog_files", "confirmation", "granted",
        )
    ):
        raise Problem("TASKS_NOT_DRAINED")
    raise Problem(_STATE_CODE)


def _finished_publication(task, key, binding):
    if task is None or task.keys() - _PUBLICATION_RECEIPT_FIELDS:
        return False
    result = task.get("result")
    created = task.get("created")
    return (
        isinstance(result, dict)
        and is_hex(result.get("publish_version"), 64)
        and is_hex(task.get("confirmation"), 64)
        and type(task.get("choice")) is int
        and task["choice"] == 1
        and type(created) in (int, float)
        and 0 <= created < 2**53
        and clean(task.get("reply"), 256)
        and all(
            receipt.get("status", "saved") == "saved"
            and receipt.get("job", key) == key
            and receipt.get("vault", binding["vault"]) == binding["vault"]
            and receipt.get("marker", binding["marker"]) == binding["marker"]
            for receipt in (task, result)
        )
        and not result.keys() & {"pending", "writes", "cleanup_origin", "cleanup_pending"}
        and any(clean(result.get(field), 2048) for field in (
            "source", "topic", "index", "material", "record", "note", "link",
        ))
    )


@contextmanager
def _offline_runner(lock, code):
    if not clients.present(lock):
        yield
        return
    with settings.open_private(lock, code=code) as stream:
        if stream.read(1):
            raise Problem(code)
        if os.name == "posix":
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem("TASKS_NOT_DRAINED") from None
        yield  # Closing the descriptor releases any lock.


def _worker_heartbeat(path, code):
    data = settings.read_json(path, maximum=4096, code=code)
    if (
        not isinstance(data, dict)
        or data.get("status") != "online"
        or not clean(data.get("version"), 64)
        or data.get("endpoints_called") is not False
        or type(data.get("video_configured")) is not bool
    ):
        raise Problem(code)
    fields = {"status", "version", "endpoints_called", "video_configured"}
    if not data["video_configured"]:
        fields.add("reason")
        reason = data.get("reason")
        if not isinstance(reason, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", reason):
            raise Problem(code)
    if data.keys() != fields:
        raise Problem(code)


def check_worker_drained(root):
    """Inspect the stopped local Worker in place without mounting or opening it writable."""
    if not clients.present(root):
        return
    code = "WORKER_STATE_UNAVAILABLE"
    settings.private(root, directory=True, code=code)
    identity = root / "volume-id"
    jobs = root / "disk/jobs"
    if not clients.present(identity) and not clients.present(jobs):
        return
    settings.private(jobs, directory=True, code=code)
    volume = settings.read_private(identity, maximum=64, code=code).strip()
    if not re.fullmatch(rb"[0-9a-f]{32}", volume) or settings.read_private(
        jobs / ".volume", maximum=64, code=code,
    ).strip() != volume:
        raise Problem(code)
    db_file = jobs / "jobs.sqlite"
    lock = jobs / "runner.lock"
    heartbeat = jobs / "heartbeat.json"
    entries = {path.name for path in jobs.iterdir()} - {".volume", db_file.name}
    if not entries and not clients.present(db_file):
        return  # A provisioned volume whose services have never started.
    settings.private(db_file, code=code)
    entries -= {lock.name, heartbeat.name}
    if any(not is_hex(entry, 20) for entry in entries):
        raise Problem(code)
    with _offline_runner(lock, code):
        if clients.present(heartbeat):
            _worker_heartbeat(heartbeat, code)
        try:
            uri = db_file.as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise Problem(code)
                visited = set()
                for job, status, pinned in db.execute("SELECT job, status, pinned FROM jobs"):
                    if not is_hex(job, 20) or status not in ("cancelled", "expired") or pinned != 0:
                        raise Problem("TASKS_NOT_DRAINED")
                    if job in entries:
                        settings.private(jobs / job, directory=True, code=code)
                    visited.add(job)
                if entries - visited:
                    raise Problem(code)
        except sqlite3.Error:
            raise Problem(code) from None


def _approval_db(path):
    settings.private(path, code=_STATE_CODE)
    try:
        uri = path.absolute().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise Problem(_STATE_CODE)
            db.execute(
                "SELECT scope, job, action, confirmation, preview_message, created, approval_message "
                "FROM approvals LIMIT 0"
            )
    except sqlite3.Error:
        raise Problem(_STATE_CODE) from None


def _messages(path):
    settings.private(path, directory=True, code=_STATE_CODE)
    for file in path.iterdir():
        if not re.fullmatch(r"[a-f0-9]{64}-[a-f0-9]{64}", file.name):
            raise Problem(_STATE_CODE)
        entry = _state_json(file)
        if not isinstance(entry, dict):
            raise Problem(_STATE_CODE)
        if (
            entry.keys() == {"kind", "tool"}
            and entry["kind"] == "request"
            and clean(entry["tool"], 64)
        ):
            continue
        if (
            entry.keys() == {"kind", "job", "confirmation"}
            and isinstance(entry["kind"], str)
            and entry["kind"] in _ACTIONS
            and is_hex(entry["job"], 20)
            and is_hex(entry["confirmation"], 64)
        ):
            continue
        raise Problem(_STATE_CODE)


def _state(directory, binding, *, legacy):
    settings.private(directory, directory=True, code=_STATE_CODE)
    paths = sorted(directory.iterdir())
    jobs = {}
    for path in paths:
        if re.fullmatch(r"[a-f0-9]{20}\.json", path.name):
            task = _state_json(path)
            _classify(task, binding)
            jobs[path.stem] = task
    for path in paths:
        name = path.name
        if re.fullmatch(r"[a-f0-9]{20}\.json", name):
            continue
        if re.fullmatch(r"[a-f0-9]{20}\.started", name):
            code = "UNFINISHED_PUBLICATION"
            if not _finished_publication(jobs.get(path.stem), path.stem, binding):
                raise Problem(code)
            settings.read_private(path, maximum=0, code=code)
            continue
        if re.fullmatch(r"[a-f0-9]{20}\.(?:submit|request)", name):
            if path.stem not in jobs or not is_hex(_state_json(path), 64):
                raise Problem(_STATE_CODE)
        elif name == "lock":
            if settings.read_private(path, maximum=32 * 1024, code=_STATE_CODE):
                raise Problem(_STATE_CODE)
        elif is_hex(name, 20) and name in jobs:
            settings.private(path, directory=True, code=_STATE_CODE)
            if next(path.iterdir(), None) is not None:
                raise Problem("TASKS_NOT_DRAINED")
        elif legacy and re.fullmatch(r"grant-[a-f0-9]{64}", name):
            event = _state_json(path)
            if event != ["not-an-approval"] and not (
                isinstance(event, list) and len(event) == 2
                and is_hex(event[0], 20) and is_hex(event[1], 64)
            ):
                raise Problem(_STATE_CODE)
        elif not legacy and name == "messages":
            _messages(path)
        elif not legacy and name == "approvals.sqlite3":
            _approval_db(path)
        else:
            raise Problem(_STATE_CODE)


def _journal(root, binding, *, legacy=None):
    journal = root / "journal"
    if not clients.present(journal):
        return False
    clients.exact_folder(journal, {"binding.json", "state"})
    saved = settings.read_json(journal / "binding.json", code="VAULT_MISMATCH")
    expected = dict(binding, owner=legacy["owner"]) if legacy is not None else binding
    if saved != expected:
        raise Problem("VAULT_MISMATCH")
    _state(journal / "state", binding, legacy=legacy is not None)
    return True


def _copy_private(source, target):
    if stat.S_ISDIR(source.lstat().st_mode):
        settings.private(source, directory=True)
        target.mkdir(mode=0o700)
        for item in source.iterdir():
            _copy_private(item, target / item.name)
        return
    with settings.open_private(source) as reader, open(target, "xb", opener=_private_opener) as writer:
        shutil.copyfileobj(reader, writer)
        writer.flush()
        os.fsync(writer.fileno())


def _private_opener(path, flags):
    return os.open(path, flags, 0o600)


def _move(source, target):
    settings.private(source, directory=True, code="MIGRATION_RECOVERY_REQUIRED")
    settings.private(target.parent, directory=True, code="MIGRATION_RECOVERY_REQUIRED")
    if clients.present(target):
        raise Problem("MIGRATION_RECOVERY_REQUIRED")
    source.rename(target)
    clients.sync_dir(source.parent)
    if source.parent != target.parent:
        clients.sync_dir(target.parent)


def _switch_plan(home, txn, record):
    if (
        not isinstance(record, dict)
        or record.keys() != {"action", "from", "to", "index", "committed"}
        or record["action"] not in ("migrate", "rollback")
        or type(record["committed"]) is not bool
    ):
        raise Problem("MIGRATION_RECOVERY_REQUIRED")
    migrate = record["action"] == "migrate"
    roles = (set(_V1_DIRS) | {"journal"}, set(_V2_DIRS) | {"journal"})
    if not migrate:
        roles = roles[::-1]
    source, target = record["from"], record["to"]
    for entries, allowed in zip((source, target), roles):
        if (
            not isinstance(entries, list)
            or not all(isinstance(name, str) and name in allowed for name in entries)
            or "server" not in entries
            or len(entries) != len(set(entries))
        ):
            raise Problem("MIGRATION_RECOVERY_REQUIRED")
    backup = home / "archive" / ("v1" if migrate else "v2")
    moves = [
        *((home / name, txn / "old" / name) for name in source),
        *((txn / "new" / name, home / name) for name in target),
        (txn / "old", backup),
    ]
    if type(record["index"]) is not int or not -1 <= record["index"] < len(moves):
        raise Problem("MIGRATION_RECOVERY_REQUIRED")
    return moves


def _recover(home, txn):
    settings.private(txn, directory=True, code="MIGRATION_RECOVERY_REQUIRED")
    marker = txn / "plan.json"
    record = settings.read_json(marker, code="MIGRATION_RECOVERY_REQUIRED")
    moves = _switch_plan(home, txn, record)
    if not record["committed"]:
        for index in range(record["index"], -1, -1):
            source, target = moves[index]
            left, right = clients.present(source), clients.present(target)
            if left == right:
                raise Problem("MIGRATION_RECOVERY_REQUIRED")
            if right:
                _move(target, source)
            record["index"] = index - 1
            clients.write_json(marker, record)
    shutil.rmtree(txn)
    clients.sync_dir(txn.parent)


def _stage_v2(target, home, binding, legacy, pem, journal):
    server = target / "server"
    server.mkdir(mode=0o700)
    for name in ("server.crt", "server.key"):
        _copy_private(home / "server" / name, server / name)
    token = legacy["pc_token"]
    default = clients.record(clients.DESKTOP, "local", token, [auth.TOPICS_READ])
    clients.write_json(server / "settings.json", {"schema_version": 2, **binding})
    clients.write_json(server / "clients.json", clients.registry_doc([default]))
    base = target / "clients"
    base.mkdir(mode=0o700)
    desktop = base / clients.DESKTOP
    desktop.mkdir(mode=0o700)
    clients.write_json(desktop / "client.json", clients.client_doc(binding["vault"], token, pem))
    if journal:
        (target / "journal").mkdir(mode=0o700)
        (target / "journal/state").mkdir(mode=0o700)
        clients.write_json(target / "journal/binding.json", binding)
    clients.validate_layout(target)
    _journal(target, binding)


def _transition(home, archive, action, prepare, old, grants, validate):
    txn = archive / ".switch"
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=archive) as directory:
        pending = Path(directory) / "switch"
        pending.mkdir(mode=0o700)
        (pending / "old").mkdir(mode=0o700)
        (pending / "new").mkdir(mode=0o700)
        for name in grants:
            _copy_private(home / name, pending / "old" / name)
        prepare(pending / "new")
        record = {
            "action": action, "from": old,
            "to": sorted(path.name for path in (pending / "new").iterdir()),
            "index": -1, "committed": False,
        }
        clients.write_json(pending / "plan.json", record)
        _move(pending, txn)
    marker = txn / "plan.json"
    try:
        for index, (source, target) in enumerate(_switch_plan(home, txn, record)):
            record["index"] = index
            clients.write_json(marker, record)
            _move(source, target)
        validate()
        record["committed"] = True
        clients.write_json(marker, record)
    except BaseException:
        _recover(home, txn)
        raise
    _recover(home, txn)


def switch(home, *, dry_run, action):
    """Perform the offline filesystem operation while the caller holds the host lock."""
    if clients.present(home / clients.CLIENT_CHANGE):
        raise Problem("CLIENT_RECOVERY_REQUIRED")
    check_worker_drained(home.parent / "mylibrary-mini")
    archive = home / "archive"
    if clients.present(archive):
        settings.private(archive, directory=True)
    txn = archive / ".switch"
    if clients.present(txn):
        if dry_run:
            raise Problem("MIGRATION_RECOVERY_REQUIRED")
        _recover(home, txn)
    if action == "migrate":
        if any(clients.present(home / name) for name in ("clients", "gateway")) or clients.present(archive / "v1"):
            raise Problem("ALREADY_MIGRATED")
        legacy, binding, pem = _v1_layout(home, home)
        journal = _journal(home, binding, legacy=legacy)
        grants = _grants(home, binding, publisher=journal)
        old = [*_V1_DIRS, *(["journal"] if journal else [])]

        def prepare(target):
            _stage_v2(target, home, binding, legacy, pem, journal)

        def validate():
            clients.validate_layout(home)
            _journal(home, binding)

        version, status = 2, "migrated"
    else:
        backup = archive / "v1"
        if not clients.present(backup) or clients.present(archive / "v2"):
            raise Problem("ROLLBACK_BACKUP_REQUIRED")
        settings.private(backup, directory=True)
        if any(clients.present(home / name) for name in ("pc", "daoyuan")):
            raise Problem("UNEXPECTED_MOUNT_CONTENT")
        if any(path.name not in {*_V1_DIRS, "journal", *_GRANTS} for path in backup.iterdir()):
            raise Problem("UNEXPECTED_MOUNT_CONTENT")
        current, _, current_cert = clients.validate_layout(home)
        binding = settings.server_binding(current)
        legacy, archived_binding, archived_cert = _v1_layout(backup, home)
        if binding != archived_binding or current_cert != archived_cert:
            raise Problem("VAULT_MISMATCH")
        prior_journal = _journal(backup, binding, legacy=legacy)
        journal = _journal(home, binding)
        grants = _grants(home, binding, publisher=journal)
        for name in _grants(backup, binding, publisher=prior_journal):
            if settings.read_private(backup / name) != settings.read_private(home / name):
                raise Problem("VAULT_MISMATCH")
        old = [name for name in (*_V2_DIRS, "journal") if clients.present(home / name)]

        def prepare(target):
            for name in (*_V1_DIRS, *(["journal"] if prior_journal else [])):
                _copy_private(backup / name, target / name)
            _v1_layout(target, home)
            _journal(target, binding, legacy=legacy)

        def validate():
            _v1_layout(home, home)
            _journal(home, binding, legacy=legacy)

        version, status = 1, "rolled_back"

    if not dry_run:
        clients.mkdir(archive)
        _transition(home, archive, action, prepare, old, grants, validate)
    return {"ok": True, "dry_run": dry_run, "schema_version": version,
            "status": "ready" if dry_run else status}
