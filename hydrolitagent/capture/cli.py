"""JSON protocol for web capture. All reading and writing is local."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

from .._config import resolve_literature_root
from ..topics import vault
from ..topics.config import TopicsError
from ..topics.search import catalog, rank
from . import archive
from .session import bind, bound_request, database, get, remember, session, unfinished
from .source import draft, message, source_id, text


def prepare(root, payload, scope, message_id, dry_run):
    request_id = text(payload.get("request_id", message_id))
    if message_id and request_id != message_id:
        raise TopicsError("REQUEST_CONFLICT", "请求标识与当前 Hermes 消息不一致")
    item = draft(payload)
    entries = catalog(root)
    found = archive.lookup(root, entries, item["source_id"])
    selected = payload.get("topic")
    if selected is not None and selected not in [e.mapping.slug for e in entries]:
        raise TopicsError("TOPIC_NOT_FOUND", "指定的主题不存在")
    if not dry_run:
        with database(root) as conn:
            retry = unfinished(conn, scope, item["source_id"])
            if retry:
                return retry
    if found["status"] == "already_saved":
        if not selected or selected in found["topics"]:
            return dict(found, request_id=request_id, source_id=item["source_id"])
    if "markdown" in found:
        # Re-link an existing note without replacing the reader's edits.
        item["markdown"] = found["markdown"]
    candidates = rank(entries, item.pop("query"))
    if selected:
        target = next(e.mapping for e in entries if e.mapping.slug == selected)
        candidates = [dict(slug=selected, title=target.title, matched=["指定主题"])]
    auto = None
    if not selected and os.getenv("HYDROLITAGENT_CAPTURE_AUTO_EXACT") == "1":
        exact = [c for c in rank(entries, item["title"]) if c["exact"]]
        if len(exact) == 1:
            auto = exact[0]["slug"]
    status = "ready" if auto else "needs_choice"
    if item["coverage"] == "title":
        status = "title_only"
    revision = archive.revision(entries, root)
    if not dry_run and status != "title_only":
        with database(root) as conn:
            remember(conn, scope, request_id, dict(item=item, revision=revision, auto=auto,
                                                   options=[c["slug"] for c in candidates]))
    return dict(status=status, request_id=request_id, source_id=item["source_id"],
                catalog_revision=revision, candidates=candidates, slug=auto or selected,
                linked_topics=found["linked_topics"], message=message(item, candidates))


def choose(payload, data):
    slug = payload.get("slug")
    if "choice" in payload:
        i = payload["choice"]
        if slug is not None or type(i) is not int or not 1 <= i <= len(data["options"]):
            raise TopicsError("CHOICE_INVALID", "请回复候选主题的编号")
        slug = data["options"][i - 1]
    if not isinstance(slug, str) or not slug:
        raise TopicsError("CHOICE_INVALID", "需要候选编号或明确的主题标识")
    return slug


def respond(root, payload, scope, message_id, operation, dry_run):
    request_id = text(payload["request_id"]) if "request_id" in payload else None
    with database(root, readonly=dry_run) as conn:
        request_id = bound_request(conn, scope, message_id, request_id, operation)
        row = get(conn, scope, request_id, allow_cancelled=operation == "cancel")
        key = (scope, row["id"])
        if operation == "cancel":
            if row["state"] == "saved":
                raise TopicsError("ALREADY_COMMITTED", "归档已开始，请核对保存状态")
            bind(conn, scope, message_id, row["id"], operation)
            conn.execute("UPDATE tasks SET state='cancelled',data='' WHERE scope=? AND id=?", key)
            return dict(status="released" if row["slug"] else "cancelled", request_id=row["id"])
        data = json.loads(row["data"])
        slug = choose(payload, data)
        if row["slug"] and slug != row["slug"]:
            raise TopicsError("CHOICE_CONFLICT", "该请求已选定其他主题")
        if message_id == row["id"] and (data["auto"] != slug or
                                        os.getenv("HYDROLITAGENT_CAPTURE_AUTO_EXACT") != "1"):
            raise TopicsError("REPLY_REQUIRED", "请先等待用户选择")
        if not dry_run:
            bind(conn, scope, message_id, row["id"], operation)
        entries = catalog(root)
        item = data["item"]
        if row["state"] == "saved":
            return dict(archive.lookup(root, entries, item["source_id"]), slug=slug, request_id=row["id"])
        if archive.revision(entries, root) != data["revision"]:
            raise TopicsError("CATALOG_CHANGED", "主题目录已变化，请重新发送链接")
        entry = next((e for e in entries if e.mapping.slug == slug), None)
        if not entry:
            raise TopicsError("TOPIC_NOT_FOUND", "指定的主题不存在")
        if not dry_run and row["state"] == "pending":
            # Persist the selected target before any vault writes. A crashed process
            # can then resume only this exact choice. Re-read under the writer lock.
            conn.execute("UPDATE tasks SET state='writing',slug=? WHERE scope=? AND id=?", (slug, *key))
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            if get(conn, *key)["state"] == "saved":
                return dict(archive.lookup(root, catalog(root), item["source_id"]),
                            slug=slug, request_id=row["id"])
            entries = catalog(root)
            if archive.revision(entries, root) != data["revision"]:
                raise TopicsError("CATALOG_CHANGED", "主题目录已变化，请核对原任务")
            entry = next(e for e in entries if e.mapping.slug == slug)
            existing = archive.lookup(root, entries, item["source_id"])
            if slug in existing.get("topics", ()):
                conn.execute("UPDATE tasks SET state='saved' WHERE scope=? AND id=?", key)
                return dict(existing, slug=slug, request_id=row["id"])
        report = archive.publish(root, entry, item, dry_run=dry_run)
        if not dry_run:
            conn.execute("UPDATE tasks SET state='saved' WHERE scope=? AND id=?", key)
        return dict(report, request_id=row["id"], source_id=item["source_id"])


def dispatch(args, payload):
    if not isinstance(payload, dict):
        raise TopicsError("INVALID_INPUT", "请输入 JSON 对象")
    scope, message_id = session(args.hermes)
    choice = vault.resolve(args.vault, resolve_literature_root)
    writing = args.operation == "commit" and not args.dry_run
    if writing and not choice.confirmed:
        raise TopicsError("VAULT_SELECTION_REQUIRED", "请先确认主题库根目录")
    if writing or choice.confirmed:
        choice.require(writing=writing)
    root = choice.root
    if args.operation == "doctor":
        return dict(status="checked", topics=len(catalog(root)), confirmed=choice.confirmed,
                    available=choice.status()["available"], hermes=bool(message_id),
                    remote_configured=bool(os.getenv("HYDROLITAGENT_CAPTURE_REMOTE")),
                    rclone=bool(shutil.which("rclone")))
    if args.operation == "sync":
        from .delivery import deliver

        identity = source_id(payload.get("url"))
        found = archive.lookup(root, catalog(root), identity)
        if not choice.confirmed or found["status"] != "already_saved":
            raise TopicsError("NOT_ARCHIVED", "只能发送已确认库中完整归档的笔记")
        return deliver(archive.note_path(root, identity), dry_run=args.dry_run)
    if args.operation == "read":
        return archive.lookup(root, catalog(root), source_id(payload.get("url")))
    if args.operation == "prepare":
        return prepare(root, payload, scope, message_id, args.dry_run)
    return respond(root, payload, scope, message_id, args.operation, args.dry_run)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="hydrolitagent capture", description=__doc__)
    parser.add_argument("operation", choices=("prepare", "commit", "cancel", "read", "doctor", "sync"))
    parser.add_argument("--input", default="-", help="UTF-8 JSON 文件，默认读取标准输入")
    parser.add_argument("--vault", help="本次主题库根目录")
    parser.add_argument("--json", action="store_true", help="默认输出 JSON")
    parser.add_argument("--hermes", action="store_true", help="要求已授权的 Hermes 私聊")
    parser.add_argument("--dry-run", action="store_true", help="仅预演，不保存任务或写库")
    args = parser.parse_args(argv)
    try:
        if args.operation == "doctor":
            raw = "{}"
        else:
            raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8-sig")
        if args.dry_run and args.operation == "cancel":
            raise TopicsError("INVALID_INPUT", "取消不支持预演")
        result = dispatch(args, json.loads(raw))
        report = dict(ok=True, exit_code=0, **result)
    except TopicsError as exc:
        report = dict(ok=False, exit_code=2, error=exc.code, message=str(exc), **exc.details)
    except (ValueError, RecursionError):
        report = dict(ok=False, exit_code=2, error="INVALID_INPUT", message="请检查 JSON 输入")
    except (OSError, sqlite3.Error):
        report = dict(ok=False, exit_code=2, error="IO_ERROR", message="请检查本地会话目录、文件和库权限")
    print(json.dumps(dict(schema_version=1, operation="capture_" + args.operation, **report),
                     ensure_ascii=False, indent=2))
    return report["exit_code"]
