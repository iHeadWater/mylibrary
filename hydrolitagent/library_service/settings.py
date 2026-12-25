"""Validated, deployment-owned v2 bindings and client registries."""

import json
import os
import re
import stat
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.validation import drive_flags
from hydrolitagent.topics.config import is_redirected

from .auth import Registry
from .context import is_vault_alias

SCHEMA_VERSION = 2
MAX_CONFIG = 1024 * 1024
SERVER_FILES = frozenset({"settings.json", "clients.json", "server.crt", "server.key"})


def client_id(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value) is not None
        and value not in {"con", "prn", "aux", "nul"}
        and re.fullmatch(r"(?:com|lpt)[0-9]", value) is None
    )


def binding(data, *, sample=False):
    fields = {"vault", "marker"} if sample else {"vault", "marker", "remote"}
    if (
        not isinstance(data, dict)
        or data.keys() != fields
        or not all(clean(value, 256) for value in data.values())
        or not is_vault_alias(data["vault"])
        or (data["vault"] == "sample") != sample
    ):
        raise Problem("INVALID_BINDING")
    if not sample:
        drive_flags(data["remote"], True)
    return data


def server_binding(data):
    if (
        not isinstance(data, dict)
        or type(data.get("schema_version")) is not int
        or data["schema_version"] != SCHEMA_VERSION
    ):
        raise Problem("INVALID_BINDING")
    return binding(
        {key: value for key, value in data.items() if key != "schema_version"},
        sample="remote" not in data,
    )


def private(path, *, directory=False, code="PRIVATE_CONFIG_REQUIRED"):
    """Check a non-redirected, owner-only directory or single-link regular file."""
    path = Path(path).absolute()
    try:
        info = path.lstat()
        if (
            is_redirected(path)
            or path.resolve(strict=True) != path
            or (
                os.name == "posix"
                and (info.st_uid != os.getuid() or info.st_mode & 0o077)
            )
            or (directory and not stat.S_ISDIR(info.st_mode))
            or (not directory and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1))
        ):
            raise Problem(code)
    except (OSError, RuntimeError, ValueError):
        raise Problem(code) from None
    return info


@contextmanager
def open_private(path, *, code="PRIVATE_CONFIG_REQUIRED"):
    path = Path(path).absolute()
    before = private(path, code=code)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    try:
        with os.fdopen(os.open(path, flags), "rb") as stream:
            after = os.fstat(stream.fileno())
            if (
                not os.path.samestat(before, after)
                or after.st_nlink != 1
                or not stat.S_ISREG(after.st_mode)
                or before.st_mode != after.st_mode
                or before.st_uid != after.st_uid
            ):
                raise Problem(code)
            yield stream
    except (OSError, ValueError):
        raise Problem(code) from None


def read_private(path, *, maximum=MAX_CONFIG, code="PRIVATE_CONFIG_REQUIRED"):
    with open_private(path, code=code) as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise Problem(code)
    return data


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _reject_constant(_value):
    raise ValueError


def parse_json(data, code):
    try:
        return json.loads(
            data, object_pairs_hook=_unique_fields, parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        raise Problem(code) from None


def read_json(path, *, code="INVALID_SERVICE_CONFIG", maximum=MAX_CONFIG):
    return parse_json(read_private(path, maximum=maximum, code=code), code)


def check_remote(path, *, write=False):
    """Require separate, role-specific rclone configurations and return grant digests."""
    code = "PRIVATE_PUBLISH_DRIVE_REQUIRED" if write else "PRIVATE_READONLY_DRIVE_REQUIRED"
    try:
        text = read_private(path, code=code).decode("utf-8")
    except UnicodeError:
        raise Problem(code) from None
    lines = [
        line.strip() for line in text.splitlines()
        if line.strip() and not line.strip().startswith(("#", ";"))
    ]
    if not lines or lines[0] != "[gdrive]":
        raise Problem(code)
    allowed = {
        "type", "scope", "token", "client_id", "client_secret", "root_folder_id", "team_drive",
    }
    fields = {}
    for line in lines[1:]:
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or key in fields or key not in allowed:
            raise Problem(code)
        fields[key] = value.strip()
    expected = "drive" if write else "drive.readonly"
    token = fields.get("token")
    if (
        fields.get("type") != "drive"
        or fields.get("scope") != expected
        or fields.get("team_drive")
        or not clean(token, MAX_CONFIG)
    ):
        raise Problem(code)
    grants = {token}
    if token.startswith("{"):
        record = parse_json(token, code)
        if not isinstance(record, dict):
            raise Problem(code)
        for field in ("access_token", "refresh_token"):
            if field in record:
                if not clean(record[field], MAX_CONFIG):
                    raise Problem(code)
                grants.add(record[field])
        if len(grants) == 1:
            raise Problem(code)
    return {sha256(value.encode()).digest() for value in grants}


def checked_registry(records):
    if not isinstance(records, list) or any(
        not isinstance(record, dict) or not client_id(record.get("id"))
        for record in records
    ):
        raise Problem("INVALID_AUTH_CONFIG")
    return Registry(records)


def registry_records(directory):
    directory = Path(directory)
    private(directory, directory=True, code="INVALID_AUTH_CONFIG")
    config = read_json(directory / "clients.json", code="INVALID_AUTH_CONFIG")
    if (
        not isinstance(config, dict)
        or config.keys() != {"schema_version", "clients"}
        or type(config["schema_version"]) is not int
        or config["schema_version"] != SCHEMA_VERSION
    ):
        raise Problem("INVALID_AUTH_CONFIG")
    registry = checked_registry(config["clients"])
    return config["clients"], registry


def load_registry(directory):
    return registry_records(directory)[1]


def load_server(directory, remote_config):
    directory = Path(directory)
    private(directory, directory=True)
    config = read_json(directory / "settings.json", code="INVALID_BINDING")
    binding = server_binding(config)
    if "remote" in binding:
        check_remote(remote_config)
    return config
