"""Server-owned caller context and task ownership."""

import json
import re
from dataclasses import dataclass
from hashlib import sha256


def is_hex(value: object, length: int) -> bool:
    return (
        isinstance(value, str)
        and len(value) == length
        and re.fullmatch(r"[0-9a-f]+", value) is not None
    )


def is_vault_alias(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", value) is not None
    )


@dataclass(frozen=True)
class Caller:
    """Identity established by the host before business parameters are processed."""

    client_id: str
    client_type: str
    subject_id: str | None
    session_id: str | None
    message_id: str | None
    permissions: frozenset[str]

    def __post_init__(self):
        object.__setattr__(self, "permissions", frozenset(self.permissions))

    @property
    def has_gateway_context(self) -> bool:
        return self.client_type == "gateway" and all(
            is_hex(value, 64)
            for value in (self.subject_id, self.session_id, self.message_id)
        )

    def scope(self, vault: str, marker: str) -> str:
        binding = (vault, marker, self.client_id, self.subject_id, self.session_id)
        return sha256(json.dumps(binding, separators=(",", ":")).encode()).hexdigest()
