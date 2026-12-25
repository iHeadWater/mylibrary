"""File-backed HTTP principals. Local stdio is a separate, reserved identity."""

import json
import os
import re
import secrets
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Client:
    name: str
    relay: bool = False


LOCAL = Client("local")


class AuthConfigError(ValueError):
    """A missing, unreadable, public or malformed clients file."""


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("DUPLICATE_FIELD")
    return result


def _private(path: Path, info) -> bool:
    if os.name != "nt":
        # Docker Desktop projects Windows ACLs as 0777. Only trust the explicit
        # read-only single-file secret mount, never a permissive host directory.
        if (
            path == Path("/run/secrets/video-clients.json")
            and info.st_uid == 0
            and stat.S_IMODE(info.st_mode) == 0o777
            and path.is_mount()
            and os.statvfs(path).f_flag & os.ST_RDONLY
        ):
            return True
        return info.st_uid in (0, os.getuid()) and not info.st_mode & 0o077

    # Windows st_mode does not reflect access granted to other users.
    import win32api
    import win32security as security

    token = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)  # TOKEN_QUERY
    user = security.GetTokenInformation(token, security.TokenUser)[0]
    trusted = (
        user,
        security.CreateWellKnownSid(security.WinLocalSystemSid),
        security.CreateWellKnownSid(security.WinBuiltinAdministratorsSid),
    )
    descriptor = security.GetFileSecurity(
        str(path),
        security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
    )
    acl = descriptor.GetSecurityDescriptorDacl()
    if descriptor.GetSecurityDescriptorOwner() not in trusted or acl is None:
        return False
    for i in range(acl.GetAceCount()):
        ace = acl.GetAce(i)
        if ace[0][0] != security.ACCESS_DENIED_ACE_TYPE and ace[-1] not in trusted:
            return False
    return True


def load_clients() -> dict[bytes, Client]:
    try:
        path = Path(os.environ["MYLIBRARY_VIDEO_CLIENTS_FILE"]).expanduser()
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size > 65536
            or not _private(path, info)
        ):
            raise ValueError
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError
            config = json.load(stream, object_pairs_hook=unique_object)
        if not isinstance(config, dict) or not config:
            raise ValueError
        clients = {}
        for name, entry in config.items():
            if (
                name == LOCAL.name
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name)
                or not isinstance(entry, dict)
                or entry.keys() - {"token", "relay"}
                or type(entry.get("relay", False)) is not bool
            ):
                raise ValueError
            token = entry["token"]
            if (
                not re.fullmatch(r"[A-Za-z0-9._~+/-]{32,256}={0,2}", token)
                or len(set(token)) < 12
            ):
                raise ValueError
            credential = token.encode("ascii")
            if credential in clients:
                raise ValueError
            clients[credential] = Client(name, entry.get("relay", False))
        return clients
    except Exception:  # noqa: BLE001 - fail closed without exposing file or ACL details
        raise AuthConfigError("INVALID_AUTH_CONFIG") from None


def authenticate(headers, clients) -> Client | None:
    values = headers.getlist("authorization")
    if len(values) != 1:
        return None
    scheme, _, token = values[0].partition(" ")
    if scheme.lower() != "bearer" or not token.isascii():
        return None
    presented = token.encode("ascii")
    for credential, client in clients.items():
        if secrets.compare_digest(credential, presented):
            return client
    return None
