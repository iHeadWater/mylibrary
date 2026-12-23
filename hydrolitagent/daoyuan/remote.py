"""Gateway-only operations. One pinned HTTPS origin, no media tools or model keys."""

import http.client
import json
import os
import re
import secrets
import ssl
import time
from contextlib import closing
from urllib.parse import urlsplit

from scripts.hermes_video_preflight import Problem

from . import contract as api
from . import local_video, media, notes

MINI_ORIGIN = "https://mylibrary-api:8765"

OPS = (
    "pc-submit",
    "pc-start",
    "pc-status",
    "pc-open",
    "pc-stop",
    "pc-retry",
    "pc-preview",
    "pc-release",
    "pc-doctor",
    "pc-attach",
    "pc-wait",
)
NO_DRIVE = {
    "pc-wait",
    "pc-doctor",
    "pc-release",
    "pc-submit",
    "pc-status",
    "pc-open",
    "pc-stop",
}


class Client:
    video = True

    def __init__(self, state, job, scope):
        config = state.parent / "worker.json"
        if not config.exists():
            raise Problem("NODE_NOT_CONFIGURED")
        try:
            if (
                config.resolve() != config
                or not config.is_file()
                or config.stat().st_size > 2048
                or config.stat().st_mode & 0o077
                or config.stat().st_uid not in (0, os.getuid())
            ):
                raise ValueError
            data = json.loads(config.read_bytes())
            self.origin = data["origin"]
            self.token = data["token"]
            if not (
                re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", self.origin)
                and re.fullmatch("[A-Za-z0-9_-]{40,128}", self.token)
            ):
                raise ValueError
            self.context = None
            if self.origin == MINI_ORIGIN:
                # Never change the trust store of Hermes or any external service.
                self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                self.context.load_verify_locations(cadata=data["ca_pem"])
            elif "ca_pem" in data:
                raise ValueError
        except (OSError, ValueError, KeyError, TypeError):
            raise Problem("INVALID_NODE_CONFIG") from None
        self.path = "/v1/" + job + "/"
        self.scope = scope

    def request(self, op, body, *, binary=False, size=None):
        headers = {
            "Authorization": "Bearer " + self.token,
            "X-Scope": self.scope,
            "Content-Length": str(size if size is not None else len(body)),
        }
        limit = api.MAX_ASSET if binary else api.MAX_JSON
        try:
            with closing(
                http.client.HTTPSConnection(
                    urlsplit(self.origin).netloc,
                    timeout=120 if size else 30,
                    context=self.context,
                )
            ) as conn:
                conn.request("POST", self.path + op, body, headers)
                reply = conn.getresponse()
                data = reply.read(limit + 1)
                if len(data) > limit:
                    raise Problem("NODE_REPLY_TOO_LARGE")
                if reply.status == 200 and binary:
                    return data
                result = json.loads(data)
                if not isinstance(result, dict):
                    raise ValueError
                if reply.status != 200:
                    error = result.get("error")
                    if isinstance(error, str) and re.fullmatch("[A-Z_]{2,64}", error):
                        raise Problem(error)
                    raise ValueError
                return result
        except (OSError, ValueError, http.client.HTTPException):
            raise Problem("NODE_UNAVAILABLE") from None

    def check(self, video):
        info = self.request("doctor", b"{}")
        if info.get("status") != "online":
            raise Problem("NODE_OFFLINE")
        if info.get("version") != api.VERSION:
            raise Problem("PC_VERSION_MISMATCH")
        if video and info.get("video_configured") is not True:
            raise Problem("NODE_VIDEO_UNAVAILABLE")

    def call(self, action, data=None):
        if action == "submit":
            self.check(data["kind"] != "brief")
        if action == "retry":
            self.check(self.video)
        return self.request(action, json.dumps(data or {}, ensure_ascii=False).encode())

    def upload(self, stream, size):
        self.check(True)
        return self.request("upload", stream, size=size)

    def asset(self, index):
        return self.request("asset/" + str(index), b"", binary=True)


def connection(state, key, task):
    client = Client(state, key, task["scope"])
    client.video = task.get("remote", {}).get("kind") != "brief"
    if client.origin != task["origin"]:
        raise Problem("NODE_CHANGED")
    return client


def source(state, scope, payload):
    from . import workflow

    if set(payload) == {"url"}:
        return dict(
            kind="video", id=media.identify(payload["url"], allow_redirect=False)
        ), {}
    if set(payload) == {"preserved"}:
        key = payload["preserved"]
        if not isinstance(key, str) or not api.JOB.fullmatch(key):
            raise Problem("INVALID_REQUEST")
        old = workflow.load(state / (key + ".json"))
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
        ), dict(
            original=video,
            stamp=old["file_stamp"],
            backup_reply=old["backup_reply"],
            backup_marker=old["marker"],
        )
    if set(payload) == {"brief"}:
        try:
            item = payload["brief"]
            p = item["paper"]
            record = {k: p[k] for k in ("schema_version", "operation", "status", "ok")}
            record["item"] = {
                k: v
                for k, v in p["item"].items()
                if k
                in (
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
                )
            }
            record["pdf"] = {
                k: v
                for k, v in p["pdf"].items()
                if k in ("attachment_key", "sha256", "file_size_bytes")
            }
            return dict(
                kind="brief",
                id=record["item"]["item_key"],
                paper=record,
                body=item["body"],
            ), {}
        except (KeyError, TypeError, AttributeError):
            pass
    raise Problem("INVALID_REQUEST")


def receipt(state, scope, message, payload):
    from . import workflow

    spec, extra = source(state, scope, payload)
    if not api.valid_spec(spec):
        raise Problem("INVALID_REQUEST")
    key = api.identity([scope, message, "pc-submit"])[:20]
    path = state / (key + ".json")
    client = Client(state, key, scope)
    if path.exists():
        task = workflow.load(path)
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
        workflow.save(path, task)
    return dict(
        status="needs_consent",
        job=key,
        consent=task["consent"],
        source=spec["id"],
        kind=spec["kind"],
        node=client.origin,
    )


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
                    from hydrolitagent.topics.scan import parse_frontmatter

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


class ApprovedStream:
    """Read only the exact original approved for this node and request."""

    def __init__(self, clip, stream, stamp, size):
        self.clip, self.stream, self.stamp, self.remaining = clip, stream, stamp, size
        self.check()

    def check(self):
        if (
            local_video.signature(self.clip, os.fstat(self.stream.fileno()))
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
    from . import workflow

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
        > workflow.TTL
    ):
        raise Problem("CLOUD_CONFIRMATION_REQUIRED")
    if task.get("granted") and not retry:
        raise Problem("ALREADY_SUBMITTED")
    marker = drive.marker()
    if marker != task.get("marker", task.get("backup_marker", marker)):
        raise Problem("VAULT_CHANGED")
    task["marker"] = marker
    local_video.verify(drive, task.get("original", {}))
    old = existing(drive, root, task)
    if old:
        return old
    workflow.record_consent(state, task["scope"], message)
    task.update(granted=message)
    task.pop(nonce)
    workflow.save(path, task)
    if retry and task["retry_status"] not in ("awaiting_upload", "unsubmitted"):
        return client.call("retry", {"attempt": task["retry_attempt"]})
    if "original" not in task:
        return client.call("submit", task["remote"])
    with local_video.opened(payload.get("path")) as (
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


def document(client, task):
    info = api.validate_manifest(task["remote"], client.call("manifest"))
    data = api.verify_asset(info["files"][0], client.asset(0))
    return info, data.decode("utf8")


def dispatch(state, drive, op, payload, scope, message, pending, root):
    from . import delivery, workflow

    if op == "pc-doctor":
        if payload:
            raise Problem("INVALID_REQUEST")
        client = Client(state, "0" * 20, scope)
        return client.call("doctor")
    if op == "pc-attach":
        if pending:
            raise Problem("UNFINISHED_UPLOAD")
        return delivery.attach(state, drive, root, scope, message, payload)
    if op == "pc-submit":
        return receipt(state, scope, message, payload)
    key = payload.get("job")
    if not isinstance(key, str) or not api.JOB.fullmatch(key):
        raise Problem("INVALID_REQUEST")
    path = state / (key + ".json")
    task = workflow.load(path)
    if op == "pc-release" and task.get("scope") == scope and task.get("cleanup_origin"):
        client = connection(
            state, key, dict(scope=scope, origin=task["cleanup_origin"])
        )
        client.call("release")
        task.pop("cleanup_origin")
        task.get("result", {}).pop("cleanup_pending", None)
        workflow.save(path, task)
        return dict(status="released")
    if task.get("scope") != scope or "remote" not in task or task.get("released"):
        raise Problem("CONFIRMATION_REQUIRED")
    if "writes" in task:
        raise Problem("UNFINISHED_UPLOAD")
    client = connection(state, key, task)
    if op in ("pc-start", "pc-retry", "pc-preview") and pending:
        raise Problem("UNFINISHED_UPLOAD")
    if op in ("pc-start", "pc-retry"):
        return dict(
            job=key,
            **start(state, key, task, drive, root, payload, message, client, op),
        )
    if op == "pc-stop":
        result = dict(status="cancelled")
        if task.get("granted"):
            try:
                result = client.call("cancel")
            except Problem as exc:
                if str(exc) != "JOB_NOT_FOUND":
                    raise
        workflow.save(path, dict(scope=scope, created=time.time(), released=True))
        return result
    if not task.get("granted"):
        raise Problem("CLOUD_CONFIRMATION_REQUIRED")
    if op == "pc-status":
        try:
            report = client.call("status")
        except Problem as exc:
            if str(exc) != "JOB_NOT_FOUND":
                raise
            report = dict(status="unsubmitted", attempt=0)
        if report["status"] in (
            "interrupted",
            "failed",
            "awaiting_upload",
            "unsubmitted",
        ):
            task.update(
                retry_status=report["status"],
                retry_consent=secrets.token_hex(16),
                retry_attempt=report["attempt"],
                retry_time=time.time(),
                retry_request=message,
            )
            workflow.save(path, task)
            report["consent"] = task["retry_consent"]
        return dict(job=key, **report)
    if op == "pc-open":
        info, text = document(client, task)
        offset = payload.get("offset", 0)
        if type(offset) is not int or not 0 <= offset < len(text):
            raise Problem("INVALID_OFFSET")
        result = dict(
            status="ready",
            job=key,
            title=info["title"],
            images=max(0, len(info["files"]) - 2),
            timeline=info["timeline"],
            markdown=text[offset : offset + 5500],
            next=offset + 5500 if offset + 5500 < len(text) else None,
        )
        if client.origin == MINI_ORIGIN:
            result["delivery"] = "chat"
        elif not offset:
            result.update(
                url=client.origin + "/read/" + key + "/", **client.call("reader")
            )
        return result
    if op == "pc-preview":
        return delivery.preview(state, key, task, drive, root, client, message, payload)
    raise Problem("INVALID_REQUEST")


def wait_for_job(state, drive, payload):
    from . import workflow

    # Do not hold the SQLite writer lock while sleeping. A second DM can
    # cancel the same job, query it or submit a different operation.
    deadline = time.monotonic() + 300
    while True:
        report = workflow.run(state, drive, "pc-status", payload)
        if (
            report["status"] not in ("queued", "running", "stopping")
            or time.monotonic() >= deadline
        ):
            return report
        time.sleep(10)
