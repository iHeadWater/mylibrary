"""Owner-only credential files and administration for the library host."""

import json
import os
import secrets
import shutil
import ssl
import subprocess
import tempfile
from contextlib import contextmanager
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from threading import RLock

from hydrolitagent.common import Problem
from hydrolitagent.library_service import auth, settings
from hydrolitagent.library_service.context import is_hex

DESKTOP = "desktop"
_WINDOWS_LOCK = RLock()
_TLS_NAMES = ("mylibrary", "localhost", "127.0.0.1")
CLIENT_CHANGE = ".client-change"


def present(path):
    return os.path.lexists(path)


def exact_folder(path, names):
    settings.private(path, directory=True)
    if {child.name for child in path.iterdir()} != set(names):
        raise Problem("UNEXPECTED_MOUNT_CONTENT")


def mkdir(path):
    if not present(path):
        path.mkdir(mode=0o700)
    settings.private(path, directory=True)


@contextmanager
def deployment_lock(home):
    """Serialize host operations without creating a file during a dry run."""
    settings.private(home, directory=True)
    if os.name != "posix":
        # The supported Docker host is POSIX. Offline fixture calls also run on Windows.
        with _WINDOWS_LOCK:
            yield
        return
    import fcntl

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(home, flags)
    try:
        if not os.path.samestat(os.fstat(fd), settings.private(home, directory=True)):
            raise Problem("PRIVATE_CONFIG_REQUIRED")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("DEPLOYMENT_BUSY") from None
        yield
    finally:
        os.close(fd)


def sync_dir(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_bytes(path, data):
    settings.private(path.parent, directory=True)
    if present(path):
        settings.private(path)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".private-")
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, data):
    write_bytes(path, json_bytes(data))


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n").encode()


def digest(token):
    return sha256(token.encode()).hexdigest()


def registry_doc(records):
    settings.checked_registry(records)
    return {"schema_version": settings.SCHEMA_VERSION, "clients": records}


def generate_tls(directory):
    with tempfile.TemporaryDirectory(dir=directory.parent) as temp:
        config = Path(temp) / "openssl.cnf"
        config.write_text(
            "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=server\n"
            "[dn]\nCN=mylibrary\n[server]\n"
            "subjectAltName=DNS:mylibrary,DNS:localhost,IP:127.0.0.1\n"
            "basicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n",
            encoding="ascii",
        )
        try:
            subprocess.run(
                ["openssl", "req", "-x509", "-nodes", "-newkey", "rsa:2048", "-days", "365",
                 "-sha256", "-config", str(config), "-keyout", str(directory / "server.key"),
                 "-out", str(directory / "server.crt")],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError):
            raise Problem("TLS_GENERATION_FAILED") from None
    for name in ("server.key", "server.crt"):
        (directory / name).chmod(0o600)
    return server_certificate(directory)


def _check_tls_name(server, client, name):
    to_server, from_server = ssl.MemoryBIO(), ssl.MemoryBIO()
    to_client, from_client = ssl.MemoryBIO(), ssl.MemoryBIO()
    listener = server.wrap_bio(to_server, from_server, server_side=True)
    peer = client.wrap_bio(to_client, from_client, server_hostname=name)
    waiting = [(peer, from_client, to_server), (listener, from_server, to_client)]
    for _ in range(16):
        retry = []
        for connection, outgoing, incoming in waiting:
            try:
                connection.do_handshake()
            except ssl.SSLWantReadError:
                retry.append((connection, outgoing, incoming))
            if outgoing.pending:
                incoming.write(outgoing.read())
        if not retry:
            return
        waiting = retry
    raise Problem("INVALID_TLS_CONFIG")


def server_certificate(directory):
    """Validate the existing TLS pair and its pinned names entirely in memory."""
    key, cert = directory / "server.key", directory / "server.crt"
    settings.read_private(key, maximum=64 * 1024, code="INVALID_TLS_CONFIG")
    try:
        pem = settings.read_private(cert, maximum=64 * 1024, code="INVALID_TLS_CONFIG")
        pem = pem.decode("ascii")
        if (
            pem.count("-----BEGIN CERTIFICATE-----") != 1
            or not pem.strip().startswith("-----BEGIN CERTIFICATE-----")
            or not pem.strip().endswith("-----END CERTIFICATE-----")
        ):
            raise Problem("INVALID_TLS_CONFIG")
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(cert, key, password=lambda: b"")
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.hostname_checks_common_name = False
        client.load_verify_locations(cadata=pem)
        for name in _TLS_NAMES:
            _check_tls_name(server, client, name)
    except (OSError, ValueError, UnicodeError):
        raise Problem("INVALID_TLS_CONFIG") from None
    return pem


def client_doc(vault, token, pem):
    return {"vault": vault, "token": token, "ca_pem": pem}


def record(client, kind, token, permissions, *, subject=None, gateway=None):
    result = {
        "id": client, "type": kind, "enabled": True,
        "permissions": list(permissions), "token_sha256": digest(token),
    }
    if kind == "gateway":
        result.update(subject_id=subject, gateway_sha256=digest(gateway))
    return result


def _bindings(home):
    settings.private(home, directory=True)
    server = home / "server"
    exact_folder(server, settings.SERVER_FILES)
    config = settings.read_json(server / "settings.json", code="INVALID_BINDING")
    settings.server_binding(config)
    records, _ = settings.registry_records(server)
    return config, records, server_certificate(server)


def check_client(data, vault, pem, expected):
    if (
        not isinstance(data, dict)
        or data.keys() != {"vault", "token", "ca_pem"}
        or data["vault"] != vault
        or not isinstance(data["ca_pem"], str)
        or data["ca_pem"].replace("\r\n", "\n") != pem.replace("\r\n", "\n")
        or not is_hex(data["token"], 64)
        or not compare_digest(digest(data["token"]), expected)
    ):
        raise Problem("CLIENT_MISMATCH")


def validate_layout(home):
    """Verify the server registry, all credential exports and their isolation."""
    config, records, pem = _bindings(home)
    for kind, file in (("clients", "client.json"), ("gateway", "gateway.json")):
        expected = {
            entry["id"]: entry for entry in records
            if kind == "clients" or entry["type"] == "gateway"
        }
        parent = home / kind
        if not expected and not present(parent):
            continue
        exact_folder(parent, expected)
        for name, entry in expected.items():
            exact_folder(parent / name, {file})
            data = settings.read_json(parent / name / file, code="CLIENT_MISMATCH")
            if kind == "clients":
                check_client(data, config["vault"], pem, entry["token_sha256"])
            elif (
                not isinstance(data, dict)
                or data.keys() != {"gateway_token", "subject_id"}
                or data["subject_id"] != entry["subject_id"]
                or not is_hex(data["gateway_token"], 64)
                or not compare_digest(digest(data["gateway_token"]), entry["gateway_sha256"])
            ):
                raise Problem("CLIENT_MISMATCH")
    return config, records, pem


def ensure_stable(home):
    if present(home / CLIENT_CHANGE):
        raise Problem("CLIENT_RECOVERY_REQUIRED")
    archive = home / "archive"
    if present(archive):
        settings.private(archive, directory=True)
        if present(archive / ".switch"):
            raise Problem("MIGRATION_RECOVERY_REQUIRED")


def _permissions(value):
    if value is None:
        return [auth.TOPICS_READ]
    pairs = value.split(",") if value else []
    if len(pairs) != len(set(pairs)) or not set(pairs) <= auth.PERMISSIONS:
        raise Problem("INVALID_PERMISSION")
    return sorted(pairs)


def _public(record):
    return {
        "id": record["id"], "type": record["type"], "enabled": record["enabled"],
        "permissions": record.get("permissions", [auth.TOPICS_READ]),
    }


def _recover_credentials(home):
    journal = home / CLIENT_CHANGE
    if not present(journal):
        return
    settings.private(journal, directory=True, code="CLIENT_RECOVERY_REQUIRED")
    update = settings.read_json(journal / "update.json", code="CLIENT_RECOVERY_REQUIRED")
    if (
        not isinstance(update, dict)
        or update.keys() != {"id", "gateway", "adding", "parents", "before", "after"}
        or not settings.client_id(update["id"])
        or type(update["gateway"]) is not bool
        or type(update["adding"]) is not bool
        or not isinstance(update["parents"], list)
        or not all(name in ("clients", "gateway") for name in update["parents"])
        or not is_hex(update["before"], 64)
        or not is_hex(update["after"], 64)
    ):
        raise Problem("CLIENT_RECOVERY_REQUIRED")
    live = sha256(settings.read_private(home / "server/clients.json")).hexdigest()
    if live == update["before"]:
        entries = [("clients", "client.json")]
        if update["gateway"]:
            entries.append(("gateway", "gateway.json"))
        for folder, file in entries:
            parent = home / folder
            directory = parent / update["id"]
            target = directory / file
            if update["adding"]:
                if present(directory):
                    settings.private(directory, directory=True)
                    if present(target):
                        settings.private(target)
                        target.unlink()
                    directory.rmdir()
                    sync_dir(parent)
                if folder not in update["parents"] and present(parent):
                    settings.private(parent, directory=True)
                    parent.rmdir()
            else:
                write_bytes(target, settings.read_private(journal / file))
    elif live != update["after"]:
        raise Problem("CLIENT_RECOVERY_REQUIRED")
    validate_layout(home)
    shutil.rmtree(journal)
    sync_dir(home)


def _replace_credentials(home, records, updates, *, client, adding):
    registry = json_bytes(registry_doc(records))
    path = home / "server/clients.json"
    if not updates:
        write_bytes(path, registry)
        return
    journal = home / CLIENT_CHANGE
    with tempfile.TemporaryDirectory(prefix=".prepare-client-", dir=home) as temp:
        staged = Path(temp) / "change"
        staged.mkdir(mode=0o700)
        if not adding:
            for target in updates:
                write_bytes(staged / target.name, settings.read_private(target))
        write_json(staged / "update.json", {
            "id": client,
            "gateway": any(target.name == "gateway.json" for target in updates),
            "adding": adding,
            "parents": [name for name in ("clients", "gateway") if present(home / name)],
            "before": sha256(settings.read_private(path)).hexdigest(),
            "after": sha256(registry).hexdigest(),
        })
        staged.rename(journal)
        sync_dir(home)
    try:
        for target, data in updates.items():
            if adding:
                for directory in (target.parent.parent, target.parent):
                    mkdir(directory)
            write_json(target, data)
        # The API watches only this file. Both digests switch in one replace.
        write_bytes(path, registry)
    finally:
        _recover_credentials(home)


def manage(home, command, *, client=None, kind=None, subject=None, permissions=None):
    if command != "list" and not settings.client_id(client):
        raise Problem("INVALID_CLIENT_ID")
    if command == "add" and (
        kind not in {"local", "gateway"}
        or (kind == "gateway" and not is_hex(subject, 64))
        or (kind == "local" and subject is not None)
    ):
        raise Problem("INVALID_AUTH_CONFIG")
    home = Path(home).absolute()
    with deployment_lock(home):
        _recover_credentials(home)
        ensure_stable(home)
        config, records, pem = validate_layout(home)
        if command == "list":
            return {"ok": True, "clients": [_public(item) for item in records]}
        found = next((item for item in records if item["id"] == client), None)
        if command == "add" and found is not None:
            raise Problem("CLIENT_EXISTS")
        if command != "add" and found is None:
            raise Problem("CLIENT_NOT_FOUND")
        updates = {}
        if command in {"add", "rotate"}:
            if found is not None:
                kind, subject = found["type"], found.get("subject_id")
            token = secrets.token_hex(32)
            gateway = secrets.token_hex(32) if kind == "gateway" else None
            new = record(
                client, kind, token,
                _permissions(permissions) if found is None else _public(found)["permissions"],
                subject=subject, gateway=gateway,
            )
            if found is not None:
                new["enabled"] = found["enabled"]
            updates[home / "clients" / client / "client.json"] = client_doc(config["vault"], token, pem)
            if gateway is not None:
                updates[home / "gateway" / client / "gateway.json"] = {
                    "gateway_token": gateway, "subject_id": subject,
                }
        else:
            new = found.copy()
            if command == "permissions":
                new["permissions"] = _permissions(permissions)
            elif command in {"enable", "disable"}:
                new["enabled"] = command == "enable"
            else:
                raise Problem("INVALID_REQUEST")
        changed = [new if item["id"] == client else item for item in records]
        if found is None:
            changed.append(new)
        _replace_credentials(home, changed, updates, client=client, adding=found is None)
        return {"ok": True, "client": _public(new)}
