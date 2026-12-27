"""Validate client registrations and apply the shared static operation policy."""

import re
import secrets
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest

from hydrolitagent.common import Problem

from .context import Caller, is_hex, is_vault_alias

TOPICS_READ = "topics.read"
NOTES_READ = "notes.read"
ARCHIVE_WRITE = "archive.write"
WORKER_EXECUTE = "worker.execute"
PERMISSIONS = frozenset({TOPICS_READ, NOTES_READ, ARCHIVE_WRITE, WORKER_EXECUTE})
_DEFAULT = frozenset({TOPICS_READ})
_BASE_FIELDS = {"id", "type", "enabled", "token_sha256"}
_GATEWAY_FIELDS = {"subject_id", "gateway_sha256"}
_CONTEXT_FIELDS = frozenset({"subject", "session", "message", "gateway"})
_HEADERS = {f"x-mylibrary-{name}": name for name in _CONTEXT_FIELDS}


@dataclass(frozen=True)
class _Registration:
    id: str
    type: str
    enabled: bool
    permissions: frozenset[str]
    token_digest: bytes = field(repr=False)
    subject_id: str | None = field(repr=False)
    gateway_digest: bytes | None = field(repr=False)


def _registration(data: object) -> _Registration:
    if not isinstance(data, Mapping) or data.get("type") not in ("local", "gateway"):
        raise Problem("INVALID_AUTH_CONFIG")
    client_type = data["type"]
    required = _BASE_FIELDS | (_GATEWAY_FIELDS if client_type == "gateway" else set())
    if not required <= data.keys() or data.keys() - required - {"permissions"}:
        raise Problem("INVALID_AUTH_CONFIG")
    client_id = data["id"]
    permissions = data.get("permissions", (TOPICS_READ,))
    if (
        not isinstance(client_id, str)
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", client_id) is None
        or type(data["enabled"]) is not bool
        or not isinstance(permissions, (list, tuple))
        or not all(isinstance(p, str) and p in PERMISSIONS for p in permissions)
        or len(set(permissions)) != len(permissions)
        or not is_hex(data["token_sha256"], 64)
    ):
        raise Problem("INVALID_AUTH_CONFIG")
    subject = data.get("subject_id")
    gateway = data.get("gateway_sha256")
    if client_type == "gateway" and not all(is_hex(v, 64) for v in (subject, gateway)):
        raise Problem("INVALID_AUTH_CONFIG")
    return _Registration(
        client_id,
        client_type,
        data["enabled"],
        frozenset(permissions),
        bytes.fromhex(data["token_sha256"]),
        subject,
        bytes.fromhex(gateway) if gateway is not None else None,
    )


def _gateway_context(headers: Iterable[tuple[str, str]]) -> dict[str, str]:
    if not isinstance(headers, Iterable) or isinstance(headers, (str, bytes, Mapping)):
        raise Problem("INVALID_CALLER")
    context = {}
    for pair in headers:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise Problem("INVALID_CALLER")
        name, value = pair
        if not isinstance(name, str):
            raise Problem("INVALID_CALLER")
        key = _HEADERS.get(name.lower())
        if key is not None:
            if key in context or not is_hex(value, 64):
                raise Problem("INVALID_CALLER")
            context[key] = value
    return context


class Registry:
    """An immutable authorization snapshot. Load a fresh snapshot per request."""

    def __init__(self, records: Sequence[Mapping]):
        if not isinstance(records, (list, tuple)):
            raise Problem("INVALID_AUTH_CONFIG")
        clients = tuple(_registration(data) for data in records)
        ids = {client.id for client in clients}
        digests = [
            digest
            for client in clients
            for digest in (client.token_digest, client.gateway_digest)
            if digest is not None
        ]
        if len(ids) != len(clients) or len(set(digests)) != len(digests):
            raise Problem("INVALID_AUTH_CONFIG")
        self._clients = clients

    def authenticate(self, token: str, headers: Iterable[tuple[str, str]]) -> Caller:
        """Accept a raw bearer and the undecuplicated HTTP header pairs."""
        if not is_hex(token, 64):
            raise Problem("UNAUTHORIZED")
        digest = sha256(token.encode()).digest()
        client = None
        for candidate in self._clients:
            if compare_digest(digest, candidate.token_digest) and candidate.enabled:
                client = candidate
        if client is None:
            raise Problem("UNAUTHORIZED")

        context = _gateway_context(headers)
        if client.type == "local":
            if context:
                raise Problem("INVALID_CALLER")
            subject = sha256(f"local-subject:{client.id}".encode()).hexdigest()
            session = sha256(f"local-session:{client.id}".encode()).hexdigest()
            return Caller(
                client.id, client.type, subject, session, secrets.token_hex(32), client.permissions
            )
        if not context:
            return Caller(
                client.id, client.type, None, None, None, client.permissions & _DEFAULT
            )
        if context.keys() != _CONTEXT_FIELDS:
            raise Problem("INVALID_CALLER")
        subject_matches = compare_digest(context["subject"], client.subject_id)
        gateway_matches = compare_digest(
            sha256(context["gateway"].encode()).digest(), client.gateway_digest
        )
        if not (subject_matches and gateway_matches):
            raise Problem("INVALID_CALLER")
        return Caller(
            client.id,
            client.type,
            context["subject"],
            context["session"],
            context["message"],
            client.permissions,
        )


# A task-dependent operation requires one of these permissions for discovery.
# Its caller must also pass require_permissions with the owned task's permissions.
_TASK_PERMISSIONS = frozenset({ARCHIVE_WRITE, WORKER_EXECUTE})
_TOOLS = {
    "list_topics": (TOPICS_READ, "offset limit"),
    "get_topic": (TOPICS_READ, "slug offset limit"),
    "search_topics": (TOPICS_READ, "query limit"),
    "get_topic_route": (TOPICS_READ, "slug offset"),
    "read_web_note": (NOTES_READ, "url offset"),
    "read_video_note": (NOTES_READ, "url video_id offset"),
    "list_recent_videos": (NOTES_READ, "offset limit"),
    "upload_file": (ARCHIVE_WRITE, "filename size sha256"),
    "preserve_file": (ARCHIVE_WRITE, "job confirmation"),
    "preview_change": (
        ARCHIVE_WRITE,
        "topic new_topic link attachment job note video_id url web_note request_id mode "
        "additional_topics match_topics",
    ),
    "commit_change": (ARCHIVE_WRITE, "job confirmation"),
    "pending_change": (ARCHIVE_WRITE, ""),
    "get_receipt": (ARCHIVE_WRITE, "job"),
    "check_worker": (WORKER_EXECUTE, ""),
    "submit_job": (WORKER_EXECUTE, "url preserved brief request_id modes"),
    "authorize_job": (WORKER_EXECUTE, "job confirmation"),
    "read_preview": (None, "job offset mode"),
    "read_image": (WORKER_EXECUTE, "job image mode"),
    "release_job": (WORKER_EXECUTE, "job"),
    "get_job": (None, "job"),
    "cancel_job": (None, "job"),
}
_PRIVATE_KEYS = {
    "apikey", "authorization", "bearer", "client", "clientid", "clienttype", "drive",
    "gateway", "gatewaysha256", "identity", "marker", "messageid", "owner", "permission",
    "permissions", "privatekey", "remote", "requestid", "role", "scope", "session",
    "sessionid", "subject", "subjectid", "tokensha256", "vault", "vaultroot",
}
_PRIVATE_SUFFIXES = ("credential", "credentials", "password", "path", "secret", "token")


def _validate_business_values(args: Mapping):
    # Free-form text can mention a path. Structured fields may not select one.
    pending = list(args.values())
    while pending:
        value = pending.pop()
        if isinstance(value, Mapping):
            for key, item in value.items():
                if not isinstance(key, str) or not key:
                    raise Problem("INVALID_REQUEST")
                normalized = key.lower().replace("-", "").replace("_", "")
                if normalized in _PRIVATE_KEYS or normalized.endswith(_PRIVATE_SUFFIXES):
                    raise Problem("INVALID_REQUEST")
                pending.append(item)
        elif isinstance(value, (list, tuple)):
            pending.extend(value)


def _permitted(caller: Caller, permission: str | None) -> bool:
    if permission is None:
        return not _TASK_PERMISSIONS.isdisjoint(caller.permissions)
    return permission in caller.permissions


def available_tools(caller: Caller, tools: Iterable[str]) -> tuple[str, ...]:
    """Filter the deployment's enabled MCP tools by the same base policy as require."""
    return tuple(
        name for name in tools if name in _TOOLS and _permitted(caller, _TOOLS[name][0])
    )


def require_permissions(caller: Caller, *permissions: str) -> None:
    """Require every listed permission, including those inferred from stored task data."""
    needed = frozenset(permissions)
    if not needed <= PERMISSIONS or not needed <= caller.permissions:
        raise Problem("FORBIDDEN")


def require(caller: Caller, tool: str, args: Mapping) -> None:
    """Check static permission and argument boundaries before business validation."""
    if not isinstance(tool, str) or tool not in _TOOLS:
        raise Problem("UNKNOWN_TOOL")
    permission, fields = _TOOLS[tool]
    if not _permitted(caller, permission):
        raise Problem("FORBIDDEN")
    if not isinstance(args, Mapping) or args.keys() - {"vault", *fields.split()}:
        raise Problem("INVALID_REQUEST")
    if "vault" in args and not is_vault_alias(args["vault"]):
        raise Problem("INVALID_REQUEST")
    if "request_id" in args:
        request_id = args["request_id"]
        if (
            caller.client_type != "local"
            or not isinstance(request_id, str)
            or re.fullmatch(r"[A-Za-z0-9_-]{1,96}", request_id) is None
        ):
            raise Problem("INVALID_REQUEST")
    if tool == "upload_file" and "filename" in args:
        name = args["filename"]
        if (
            not isinstance(name, str)
            or name in {"", ".", ".."}
            or re.search(r"[/\\:\x00]", name)
        ):
            raise Problem("INVALID_REQUEST")
    _validate_business_values(args)
    if tool == "submit_job" and "preserved" in args:
        require_permissions(caller, ARCHIVE_WRITE)
    if tool == "preview_change":
        if "job" in args:
            require_permissions(caller, WORKER_EXECUTE)
        if args.keys() & {"url", "video_id"}:
            require_permissions(caller, NOTES_READ)
