"""Short-lived pending choices outside the vault for the local CLI."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from ..topics.config import TopicsError

TTL = 30 * 60


def require_local():
    """Reject gateway-served environments before any capture IO happens.

    Raises:
        TopicsError: ``GATEWAY_MCP_REQUIRED`` when a gateway environment is
            present, directing the caller to the MyLibrary MCP entry point.
    """
    if (
        os.getenv("MYLIBRARY_GATEWAY") == "1"
        or "HERMES_HOME" in os.environ
        or "HERMES_PROFILE" in os.environ
        or any(name.startswith("HERMES_SESSION_") for name in os.environ)
    ):
        raise TopicsError(
            "GATEWAY_MCP_REQUIRED",
            "网关环境请通过 MyLibrary MCP 提交，此本地命令不处理网关请求",
        )


@contextmanager
def database(root: Path, *, readonly=False):
    """Open the per-vault pending-task store kept outside the vault.

    Existing ``tasks`` rows and tables are preserved unchanged; this context
    only expires tasks older than seven days, as before.

    Args:
        root: Vault root whose pending tasks are stored.
        readonly: Open an existing store read-only without creating it.

    Yields:
        The SQLite connection for this vault.
    """
    directory = (
        Path(
            os.getenv("HYDROLITAGENT_CAPTURE_STATE")
            or Path.home() / ".local/state/hydrolitagent/capture"
        )
        .expanduser()
        .resolve()
    )
    if directory.is_relative_to(root):
        raise TopicsError("STATE_IN_VAULT", "请将会话状态放在主题库之外")
    db = directory / (hashlib.sha256(str(root).encode()).hexdigest() + ".sqlite3")
    if readonly:
        if not db.exists():
            raise TopicsError("REQUEST_NOT_FOUND", "未找到待确认任务")
        target = db.as_uri() + "?mode=ro"
    else:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = str(db)
    with closing(sqlite3.connect(target, uri=readonly, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        if not readonly:
            # One writer per vault, including across separate CLI invocations.
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TABLE IF NOT EXISTS tasks(
                scope TEXT, id TEXT, created REAL, data TEXT, state TEXT, slug TEXT,
                PRIMARY KEY(scope, id))""")
            conn.execute(
                "DELETE FROM tasks WHERE created < ?", (time.time() - 7 * 86400,)
            )
        yield conn
        conn.commit()


def get(conn, scope, request_id, *, allow_cancelled=False):
    """Return the pending, writing or finished task selected by ``request_id``.

    Args:
        conn: Open capture store connection.
        scope: Task scope, always ``local`` for this CLI.
        request_id: Caller request identifier, or ``None`` for the sole
            unexpired pending task.
        allow_cancelled: Whether a cancelled task may be returned.

    Returns:
        The matching task row.
    """
    if request_id is None:
        rows = conn.execute(
            """SELECT * FROM tasks WHERE scope=? AND state='pending'
                               AND created>=?""",
            (scope, time.time() - TTL),
        ).fetchall()
        if len(rows) > 1:
            raise TopicsError("REQUEST_AMBIGUOUS", "请引用要处理的那条消息")
        row = rows[0] if rows else None
    else:
        row = conn.execute(
            "SELECT * FROM tasks WHERE scope=? AND id=?", (scope, request_id)
        ).fetchone()
    if not row:
        raise TopicsError("REQUEST_NOT_FOUND", "未找到待确认任务")
    if row["state"] == "cancelled" and not allow_cancelled:
        raise TopicsError("REQUEST_CANCELLED", "已取消")
    if row["state"] == "pending" and time.time() - row["created"] > TTL:
        raise TopicsError("REQUEST_EXPIRED", "选择已过期，请重新发送链接")
    return row


def remember(conn, scope, request_id, data):
    """Store one pending task, refusing to reuse the identifier for new data.

    Args:
        conn: Open capture store connection.
        scope: Task scope, always ``local`` for this CLI.
        request_id: Caller-supplied request identifier.
        data: JSON-serializable task payload.
    """
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True)
    inserted = conn.execute(
        "INSERT OR IGNORE INTO tasks VALUES (?,?,?,?, 'pending', NULL)",
        (scope, request_id, time.time(), encoded),
    )
    if not inserted.rowcount and get(conn, scope, request_id)["data"] != encoded:
        raise TopicsError(
            "REQUEST_CONFLICT", "同一消息已对应另一份内容，请重新发送链接"
        )


def unfinished(conn, scope, identity):
    """Report a writing task for the same source that must be resumed first.

    Args:
        conn: Open capture store connection.
        scope: Task scope, always ``local`` for this CLI.
        identity: Stable source identifier to resume.

    Returns:
        The resumable task summary, or ``None`` when nothing is writing.
    """
    for row in conn.execute(
        "SELECT * FROM tasks WHERE scope=? AND state='writing'", (scope,)
    ):
        if json.loads(row["data"])["item"]["source_id"] == identity:
            return dict(
                status="incomplete",
                request_id=row["id"],
                slug=row["slug"],
                message="上次写入尚未核实，请重试原任务。",
            )
    return None
