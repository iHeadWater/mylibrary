"""Durable authorization from independently authenticated gateway events."""

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from hydrolitagent.common import Problem, clean

from . import auth
from .context import Caller, is_hex, is_vault_alias

_ACTIONS = {"preserve_file", "authorize_job", "commit_change"}
_TTL_SECONDS = 3600


def _binding(
    caller, vault, marker, job, action, confirmation, preview_message, created, now
):
    if not caller.has_gateway_context:
        raise Problem("INVALID_CALLER")
    if (
        not isinstance(action, str)
        or action not in _ACTIONS
        or not is_vault_alias(vault)
        or not clean(marker, 256)
        or not is_hex(job, 20)
        or not is_hex(confirmation, 64)
        or not is_hex(preview_message, 64)
        # SQLite REAL preserves each accepted integer timestamp exactly.
        or not all(type(t) in (int, float) and 0 <= t < 2**53 for t in (created, now))
    ):
        raise Problem("INVALID_APPROVAL")
    auth.require(caller, action, {})
    if not 0 <= now - created <= _TTL_SECONDS:
        raise Problem("CONFIRMATION_EXPIRED")
    return (caller.scope(vault, marker), job, action, confirmation, preview_message, created)


class ApprovalStore:
    """Use an existing private service state directory for approval records."""

    def __init__(self, directory: Path | str):
        self._database = Path(directory).absolute() / "approvals.sqlite3"
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    scope TEXT NOT NULL,
                    job TEXT NOT NULL,
                    action TEXT NOT NULL,
                    confirmation TEXT NOT NULL,
                    preview_message TEXT NOT NULL,
                    created REAL NOT NULL,
                    approval_message TEXT NOT NULL,
                    PRIMARY KEY (scope, approval_message),
                    CHECK (preview_message <> approval_message)
                )
                """
            )
            db.execute(
                """
                CREATE INDEX IF NOT EXISTS approvals_binding ON approvals
                    (scope, job, action, confirmation, preview_message, created)
                """
            )

    @contextmanager
    def _connect(self):
        try:
            with closing(sqlite3.connect(self._database, autocommit=False)) as db, db:
                yield db
        except sqlite3.Error:
            raise Problem("APPROVAL_STORE_UNAVAILABLE") from None

    def record(
        self,
        caller: Caller,
        *,
        vault: str,
        marker: str,
        job: str,
        action: str,
        confirmation: str,
        preview_message: str,
        created: int | float,
        now: int | float,
    ) -> None:
        """Record an event after the service matches it to the owned task's live preview.

        Supply the task bindings from server state and the current time from the host.
        """
        bound = _binding(
            caller, vault, marker, job, action, confirmation, preview_message, created, now
        )
        if caller.message_id == preview_message:
            raise Problem("CONFIRMATION_REQUIRED")
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO approvals
                    (scope, job, action, confirmation, preview_message, created, approval_message)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (scope, approval_message) DO NOTHING
                """,
                (*bound, caller.message_id),
            )
            prior = db.execute(
                """
                SELECT scope, job, action, confirmation, preview_message, created
                FROM approvals WHERE scope = ? AND approval_message = ?
                """,
                (bound[0], caller.message_id),
            ).fetchone()
            if prior != bound:
                raise Problem("APPROVAL_EVENT_REUSED")

    def require(
        self,
        caller: Caller,
        *,
        vault: str,
        marker: str,
        job: str,
        action: str,
        confirmation: str,
        preview_message: str,
        created: int | float,
        now: int | float,
    ) -> None:
        """Verify approval against the current server-stored preview and caller scope."""
        bound = _binding(
            caller, vault, marker, job, action, confirmation, preview_message, created, now
        )
        with self._connect() as db:
            approved = db.execute(
                """
                SELECT 1 FROM approvals
                WHERE scope = ? AND job = ? AND action = ? AND confirmation = ?
                  AND preview_message = ? AND created = ?
                LIMIT 1
                """,
                bound,
            ).fetchone()
        if approved is None:
            raise Problem("APPROVAL_REQUIRED")
