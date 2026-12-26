"""Worker connection, job source and start/replay helpers shared with the publisher."""

import http.client
import json
import os
import re
import secrets
import time
from urllib.parse import urlsplit

from hydrolitagent.archive import attachments, notes, query
from hydrolitagent.archive import state as archive_state
from hydrolitagent.common import Problem
from hydrolitagent.literature.video_notes import modes, online
from hydrolitagent.topics.scan import parse_frontmatter
from hydrolitagent.worker import contract as api
from hydrolitagent.worker import transport
from hydrolitagent.worker.transport import MINI_ORIGIN

Client = transport.Client


def identify(raw, *, allow_redirect=False):
    if not isinstance(raw, str) or len(raw) > 2048:
        raise Problem("INVALID_LINK")
    short = re.fullmatch(r"https://b23\.tv/[A-Za-z0-9]{3,24}/?(?:\?[^\s]*)?", raw)
    if short and allow_redirect:
        conn = http.client.HTTPSConnection("b23.tv", timeout=10)
        try:
            conn.request("GET", urlsplit(raw).path)
            response = conn.getresponse()
            if response.status not in (301, 302, 303, 307, 308):
                raise Problem("INVALID_LINK")
            raw = response.getheader("Location", "")
        finally:
            conn.close()
    try:
        key = online.identify(raw)
        if short and not (raw.startswith("https://") and online.BV.fullmatch(key)):
            raise Problem("INVALID_LINK")
        return key
    except online.SourceError as exc:
        raise Problem(str(exc)) from None


def connection(state, key, task):
    client = Client(state, key, task["scope"])
    client.video = task.get("remote", {}).get("kind") != "brief"
    if client.origin != task["origin"]:
        raise Problem("NODE_CHANGED")
    return client


def existing(drive, root, task):
    if task["remote"]["kind"] == "brief":
        return
    files = drive.list_files(["/sources/videos/*.md"])
    # Public PC note names include the ID. Legacy notes may use any filename.
    # Reuse unchanged source IDs without pulling the entire vault or any media.
    key = task["remote"]["id"]
    wanted = {name for name in files if key in name}
    for batch in (wanted, set(files) - wanted):
        if batch:
            drive.retrieve(root, files, batch)
            old = notes.source(root, key)
            if old:
                if task.get("original"):
                    if (
                        parse_frontmatter(old.read_text(encoding="utf-8-sig")).get(
                            "sha256"
                        )
                        != task["original"]["sha256"]
                    ):
                        raise Problem("ORIGINAL_CONFLICT")
                return dict(
                    status="already_saved", source=old.relative_to(root).as_posix()
                )


def _brief_record(payload):
    item = payload["brief"]
    if not isinstance(item, dict) or set(item) != {"paper", "body"}:
        raise ValueError
    paper = item["paper"]
    if not isinstance(paper, dict) or paper.keys() - {
        "schema_version",
        "operation",
        "status",
        "ok",
        "item",
        "pdf",
    }:
        raise ValueError
    pdf = dict(paper["pdf"])
    if "local_path" in pdf:
        # Only the known READY paper_input metadata field is discarded here;
        # paths are never forwarded to the worker or used for file reads.
        if (
            paper.get("status") != "READY"
            or set(pdf)
            - {"attachment_key", "sha256", "file_size_bytes", "local_path"}
        ):
            raise ValueError
        pdf.pop("local_path")
    if set(pdf) - {"attachment_key", "sha256", "file_size_bytes"}:
        raise ValueError
    source_item = paper["item"]
    allowed = {
        "item_key",
        "item_type",
        "title",
        "creators",
        "authors_full",
        "date",
        "doi",
        "url",
        "venue",
        "child_count",
    }
    if not isinstance(source_item, dict) or set(source_item) - allowed:
        raise ValueError
    record = {k: paper[k] for k in ("schema_version", "operation", "status", "ok")}
    record["item"] = {k: v for k, v in source_item.items() if k in allowed}
    record["pdf"] = {
        k: v for k, v in pdf.items() if k in ("attachment_key", "sha256", "file_size_bytes")
    }
    body = item["body"]
    if not isinstance(body, str):
        raise ValueError
    return dict(kind="brief", id=record["item"]["item_key"], paper=record, body=body), {}


def source(state, scope, payload):
    payload = dict(payload)
    requested = payload.pop("modes", None)
    if "brief" in payload and requested is not None:
        raise Problem("INVALID_REQUEST")
    if "brief" not in payload:
        try:
            selected = modes.resolve(requested, service=True)
        except ValueError:
            raise Problem("INVALID_REQUEST") from None
        # Keep the existing representation of a default job. This also
        # preserves its request identity and pending approval on upgrade.
        extra = {} if selected == ("lecture",) else {"modes": list(selected)}
    if set(payload) == {"url"}:
        return dict(
            kind="video", id=identify(payload["url"], allow_redirect=False), **extra
        ), {}
    if set(payload) == {"preserved"}:
        key = payload["preserved"]
        if not isinstance(key, str) or not api.JOB.fullmatch(key):
            raise Problem("INVALID_REQUEST")
        old = archive_state.load(state / (key + ".json"))
        video = old.get("video", {})
        if (
            scope != old["scope"]
            or not old.get("backup_reply")
            or not video.get("original")
            or "writes" in old
            or "remote" in old
            or old.get("released")
        ):
            raise Problem("BACKUP_REQUIRED")
        return dict(
            kind="file",
            id=video["id"],
            title=video["title"],
            size=video["bytes"],
            sha256=video["sha256"],
            ext="." + video["original"].rsplit(".", 1)[1],
            **extra,
        ), dict(
            original=video,
            stamp=old["file_stamp"],
            backup_reply=old["backup_reply"],
            backup_marker=old["marker"],
        )
    if set(payload) == {"brief"}:
        try:
            return _brief_record(payload)
        except (KeyError, TypeError, AttributeError, ValueError):
            raise Problem("INVALID_REQUEST") from None
    raise Problem("INVALID_REQUEST")


def receipt(state, scope, message, payload):
    spec, extra = source(state, scope, payload)
    if not api.valid_spec(spec):
        raise Problem("INVALID_REQUEST")
    key = api.identity([scope, message, "pc-submit"])[:20]
    path = state / (key + ".json")
    client = Client(state, key, scope)
    if path.exists():
        task = archive_state.load(path)
        if (
            task.get("remote") != spec
            or task["scope"] != scope
            or task.get("origin") != client.origin
        ):
            raise Problem("JOB_CONFLICT")
        if task.get("granted"):
            return dict(job=key, status="submitted")
    else:
        task = dict(
            scope=scope,
            created=time.time(),
            remote=spec,
            origin=client.origin,
            request_message=message,
            consent=secrets.token_hex(16),
            **extra,
        )
        archive_state.save(path, task)
    return dict(
        status="needs_consent",
        job=key,
        consent=task["consent"],
        source=spec["id"],
        kind=spec["kind"],
        node=client.origin,
    )


def document(client, task, mode=None):
    info = api.validate_manifest(task["remote"], client.call("manifest"))
    info = api.select_variant(info, mode)
    data = api.verify_asset(info["files"][0], client.asset(info.get("offset", 0)))
    return info, data.decode("utf8")


def open_preview(key, task, client, offset=0, mode=None):
    info, text = document(client, task, mode)
    page, next_page = query.redacted_preview(text, offset, query.PREVIEW_PAGE)
    result = dict(
        status="ready",
        job=key,
        title=info["title"],
        images=max(0, len(info["files"]) - 2),
        timeline=info["timeline"],
        markdown=page,
        next=next_page,
    )
    if "mode" in info:
        result.update(mode=info["mode"], modes=api.video_modes(task["remote"]))
    if client.origin == MINI_ORIGIN:
        result["delivery"] = "chat"
    elif not offset:
        result.update(
            url=client.origin + "/read/" + key + "/" +
                (("?mode=" + info["mode"]) if "variants" in info else ""),
            **client.call("reader")
        )
    return result


class ApprovedStream:
    """Read only the exact original approved for this node and request."""

    def __init__(self, clip, stream, stamp, size):
        self.clip, self.stream, self.stamp, self.remaining = clip, stream, stamp, size
        self.check()

    def check(self):
        if (
            attachments.signature(self.clip, os.fstat(self.stream.fileno()))
            != self.stamp
        ):
            raise Problem("LOCAL_VIDEO_CHANGED")

    def read(self, n=-1):
        self.check()
        if not self.remaining or n == 0:
            return b""
        limit = min(self.remaining, 128 * 1024, n if n > 0 else 128 * 1024)
        chunk = self.stream.read(limit)
        self.check()
        if len(chunk) != limit:
            raise Problem("LOCAL_VIDEO_CHANGED")
        self.remaining -= len(chunk)
        return chunk


def start(state, key, task, drive, root, payload, message, client, op):
    path = state / (key + ".json")
    retry = op == "pc-retry"
    nonce = "retry_consent" if retry else "consent"
    expected = task.get(nonce)
    if (
        not expected
        or payload.get("consent") != expected
        or message
        in (
            task["request_message"],
            task.get("backup_reply"),
            task.get("granted"),
            task.get("preview_message"),
            task.get("retry_request"),
        )
        or time.time() - task.get("retry_time" if retry else "created", 0)
        > archive_state.TTL
    ):
        raise Problem("CLOUD_CONFIRMATION_REQUIRED")
    if task.get("granted") and not retry:
        raise Problem("ALREADY_SUBMITTED")
    marker = drive.marker()
    if marker != task.get("marker", task.get("backup_marker", marker)):
        raise Problem("VAULT_CHANGED")
    task["marker"] = marker
    attachments.verify(drive, task.get("original", {}))
    old = existing(drive, root, task)
    if old:
        return old
    archive_state.record_consent(state, task["scope"], message)
    task.update(granted=message)
    task.pop(nonce)
    archive_state.save(path, task)
    if retry and task["retry_status"] not in ("awaiting_upload", "unsubmitted"):
        return client.call("retry", {"attempt": task["retry_attempt"]})
    if "original" not in task:
        return client.call("submit", task["remote"])
    with attachments.opened(payload.get("path"), root=state) as (
        clip,
        stream,
        info,
        _,
        file_id,
        stamp,
    ):
        if (
            stamp != task["stamp"]
            or file_id != task["remote"]["id"]
            or info.st_size != task["remote"]["size"]
        ):
            raise Problem("LOCAL_VIDEO_CHANGED")
        result = client.call("submit", task["remote"])
        if result["status"] == "awaiting_upload":
            return client.upload(
                ApprovedStream(clip, stream, stamp, info.st_size), info.st_size
            )
        return result
