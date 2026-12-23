"""Short-lived pending choices outside the vault, scoped to the host conversation."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from ..topics.config import TopicsError

TTL = 30 * 60


def session(hermes: bool) -> tuple[str, str]:
    if not hermes and not any(
        k in ("HERMES_HOME", "HERMES_PROFILE") or k.startswith("HERMES_SESSION_")
        for k in os.environ
    ):
        return "local", ""
    env = {key: os.environ.get("HERMES_SESSION_" + key, "") for key in (
        "PLATFORM", "CHAT_ID", "USER_ID", "THREAD_ID", "PROFILE", "KEY", "ID", "CHAT_TYPE", "MESSAGE_ID")}
    if not all(env[k] for k in ("PLATFORM", "CHAT_ID", "USER_ID", "MESSAGE_ID")):
        raise TopicsError("SESSION_REQUIRED", "需要由 Hermes 网关注入消息与私聊身份")
    if env["CHAT_TYPE"] != "dm":
        raise TopicsError("PRIVATE_CHAT_REQUIRED", "仅限私聊")
    home = Path(os.getenv("HERMES_HOME", ""))
    profiles = (os.getenv("HERMES_PROFILE", ""), env["PROFILE"])
    if ("daoyuan" not in profiles or any(p not in ("", "daoyuan") for p in profiles)
            or not home.is_absolute() or home != home.resolve()
            or home.parts[-3:] != ("data", "profiles", "daoyuan")
            or env["PLATFORM"] != "feishu"):
        raise TopicsError("DAOYUAN_REQUIRED", "请使用道元飞书私聊")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", env["USER_ID"]):
        raise TopicsError("OWNER_REQUIRED", "未授权的采集用户")
    if os.environ.get("HYDROLITAGENT_CAPTURE_OWNER") != env["PLATFORM"] + ":" + env["USER_ID"]:
        raise TopicsError("OWNER_REQUIRED", "未授权的采集用户")
    message = env.pop("MESSAGE_ID")
    return hashlib.sha256(json.dumps(env, sort_keys=True).encode()).hexdigest(), message


@contextmanager
def database(root: Path, *, readonly=False):
    directory = Path(os.getenv("HYDROLITAGENT_CAPTURE_STATE") or
                     Path.home() / ".local/state/hydrolitagent/capture").expanduser().resolve()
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
            conn.execute("""CREATE TABLE IF NOT EXISTS replies(
                scope TEXT, message TEXT, task TEXT, operation TEXT,
                PRIMARY KEY(scope, message))""")
            conn.execute("DELETE FROM tasks WHERE created < ?", (time.time() - 7 * 86400,))
            conn.execute("""DELETE FROM replies WHERE NOT EXISTS (
                SELECT 1 FROM tasks WHERE scope=replies.scope AND id=replies.task)""")
        yield conn
        conn.commit()


def get(conn, scope, request_id, *, allow_cancelled=False):
    if request_id is None:
        rows = conn.execute("""SELECT * FROM tasks WHERE scope=? AND state='pending'
                               AND created>=?""", (scope, time.time() - TTL)).fetchall()
        if len(rows) > 1:
            raise TopicsError("REQUEST_AMBIGUOUS", "请引用要处理的那条消息")
        row = rows[0] if rows else None
    else:
        row = conn.execute("SELECT * FROM tasks WHERE scope=? AND id=?", (scope, request_id)).fetchone()
    if not row:
        raise TopicsError("REQUEST_NOT_FOUND", "未找到本次私聊的待确认任务")
    if row["state"] == "cancelled" and not allow_cancelled:
        raise TopicsError("REQUEST_CANCELLED", "已取消")
    if row["state"] == "pending" and time.time() - row["created"] > TTL:
        raise TopicsError("REQUEST_EXPIRED", "选择已过期，请重新发送链接")
    return row


def remember(conn, scope, request_id, data):
    encoded = json.dumps(data, ensure_ascii=False, sort_keys=True)
    inserted = conn.execute("INSERT OR IGNORE INTO tasks VALUES (?,?,?,?, 'pending', NULL)",
                            (scope, request_id, time.time(), encoded))
    if not inserted.rowcount and get(conn, scope, request_id)["data"] != encoded:
        raise TopicsError("REQUEST_CONFLICT", "同一消息已对应另一份内容，请重新发送链接")


def bound_request(conn, scope, message_id, request_id, operation):
    """A redelivered reply must never select a newer pending article."""
    if not message_id:
        return request_id
    prior = conn.execute("SELECT * FROM replies WHERE scope=? AND message=?",
                         (scope, message_id)).fetchone()
    if prior is None:
        return request_id
    if request_id and request_id != prior["task"]:
        raise TopicsError("REQUEST_CONFLICT", "该回复已经对应其他任务")
    if prior["operation"] != operation:
        get(conn, scope, prior["task"])
        raise TopicsError("REQUEST_CONFLICT", "该回复已处理")
    return prior["task"]


def bind(conn, scope, message_id, task, operation):
    if message_id:
        conn.execute("INSERT OR IGNORE INTO replies VALUES (?,?,?,?)",
                     (scope, message_id, task, operation))


def unfinished(conn, scope, identity):
    for row in conn.execute("SELECT * FROM tasks WHERE scope=? AND state='writing'", (scope,)):
        if json.loads(row["data"])["item"]["source_id"] == identity:
            return dict(status="incomplete", request_id=row["id"], slug=row["slug"],
                        message="上次写入尚未核实，请重试原任务。")
    return None
