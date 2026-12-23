"""Owner-scoped, two-message video preview and resumable publication."""

import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from hydrolitagent.topics.publish import atomic_write_text
from hydrolitagent.topics.search import rank
from scripts.hermes_video_preflight import Problem, require_owner

from . import creation, media, notes
from . import query as topic_query
from .drive import digest

TTL = 3600


def scope(drive):
    fields = [
        os.getenv("HERMES_SESSION_" + k, "")
        for k in ("USER_ID", "CHAT_ID", "THREAD_ID")
    ]
    return hashlib.sha256(json.dumps([drive.remote, *fields]).encode()).hexdigest()


def save(path, data):
    atomic_write_text(path, json.dumps(data, ensure_ascii=False))


def load(path):
    if path.is_symlink() or not path.is_file():
        raise Problem("CONFIRMATION_REQUIRED")
    return json.loads(path.read_bytes())


def cleanup(path):
    for image in path.parent.glob(path.stem + "-frame-*.jpg"):
        if re.fullmatch(r"[0-9a-f]{20}-frame-[0-9]+\.jpg", image.name):
            image.unlink()


def publish(job, drive, path, folder):
    """Replay the exact staged bytes. Never regenerate a partial commit."""
    if job["marker"] != drive.marker():
        raise Problem("VAULT_CHANGED")
    writes = job["writes"]
    expected = job["before"].copy()
    proposed = job["result"].get("created_topic")

    def inventory():
        if "creation_rows" in job:
            return drive.creation_inputs(job["creation_rows"], proposed)
        return drive.inventory(proposed)[0]

    current = inventory()
    for name, encoded in writes.items():
        if current.get(name) == digest(base64.b64decode(encoded)):
            expected[name] = current[name]
    if current != expected:
        raise Problem("REMOTE_CHANGED")
    if "creation_rows" in job:
        changes = {name: base64.b64decode(data) for name, data in writes.items()}
        creation.publish_batches(
            drive, folder, job["result"], expected, changes, inventory
        )
    else:
        for n, (name, encoded) in enumerate(writes.items()):
            data = base64.b64decode(encoded)
            if current.get(name) != digest(data):
                local = folder / f"upload-{n}"
                local.write_bytes(data)
                drive.upload(name, local, current.get(name))
            elif drive.read(name) != data:
                raise Problem("VERIFY_FAILED")
            expected[name] = digest(data)
    if drive.marker() != job["marker"] or inventory() != expected:
        raise Problem("VERIFY_FAILED")
    result = job["result"]
    save(
        path,
        {
            k: job[k]
            for k in ("scope", "confirmation", "choice", "result", "created", "reply")
        },
    )
    cleanup(path)
    return dict(status="saved", **result)


def encode_changes(changes, video):
    writes = {
        f"media/videos/{video['id']}/{f['name']}": f["data"]
        for f in video.get("frames", [])
    }
    writes.update(
        {name: base64.b64encode(data).decode() for name, data in changes.items()}
    )
    return writes


def plan_topic(drive, root, job, spec, note=None):
    if drive.marker() != job["marker"]:
        raise Problem("VAULT_CHANGED")
    before, rows = drive.checkout(root)
    if "before" in job and before != job["before"]:
        raise Problem("REMOTE_CHANGED")
    job["before"] = before
    result, changes, similar = creation.stage(
        root, drive, rows, before, spec, job.get("video"), note
    )
    if result.get("source") in before:
        job["reused_source"] = result["source"]
        job["folders"] = {t["slug"]: t["path"] for t in rows}
    job["proposal"] = dict(
        result=result, files=encode_changes(changes, job.get("video", {}))
    )
    return similar


def preview(state, key, job, message, choices, markdown, similar):
    job.update(
        choices=choices,
        preview_message=message,
        confirmation=key + "-" + secrets.token_hex(5),
    )
    save(state / (key + ".json"), job)
    return dict(
        status="needs_confirmation",
        job=key,
        confirmation=job["confirmation"],
        choices=choices,
        markdown=markdown,
        similar=similar,
    )


def page(video, offset):
    cues = video["cues"]
    if type(offset) is not int or not 0 <= offset < len(cues):
        raise Problem("INVALID_OFFSET")
    part = []
    length = 0
    for n, cue in enumerate(cues[offset : offset + 80], offset + 1):
        length += len(cue["text"])
        if length > 5500 and part:
            break
        part.append(dict(**cue, number=n))
    end = offset + len(part)
    return dict(cues=part, next=end if end < len(cues) else None)


def run(state, drive, op, payload, *, verified_marker=None):
    require_owner()
    if (
        not isinstance(payload, dict)
        or state.resolve() != state
        or (state / "lock").is_symlink()
    ):
        raise Problem("INVALID_REQUEST")
    # Separate durable journal survives network errors and process termination.
    with closing(sqlite3.connect(state / "lock", timeout=1)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            result = dispatch(state, drive, op, payload, Path(tmp), verified_marker)
            if op in ("create", "commit"):
                result["timings_ms"] = dict(
                    drive.timings,
                    total=round((time.perf_counter() - drive.started) * 1000),
                )
                result["rclone_calls"] = drive.calls
            return result


def dispatch(state, drive, op, payload, folder, verified_marker=None):
    scope_id = scope(drive)
    message = os.environ["HERMES_SESSION_MESSAGE_ID"]
    now = time.time()
    pending = []
    for old in state.glob("*.json"):
        if not re.fullmatch("[0-9a-f]{20}", old.stem):
            continue
        if old.is_symlink():
            raise Problem("UNSAFE_PATH")
        prior = load(old)
        if "created" not in prior or "scope" not in prior:
            continue
        if "writes" in prior:
            pending.append(prior)
        elif prior["created"] < now - 86400:
            cleanup(old)
            old.unlink()
            continue
        if (
            op in ("commit", "abandon")
            and prior["scope"] == scope_id
            and message in (prior.get("reply"), prior.get("release_reply"))
            and prior.get("confirmation") != payload.get("confirmation")
        ):
            raise Problem("CONFIRMATION_REQUIRED")
    root = folder / "vault"
    root.mkdir()
    if op == "pending":
        if not pending:
            return dict(status="clear")
        partial = pending[0]
        if partial["scope"] != scope_id:
            raise Problem("UNFINISHED_UPLOAD")
        return dict(
            status="incomplete",
            confirmation=partial["confirmation"],
            choice=partial["choice"],
            topic=partial["result"]["topic"],
        )
    if op == "create":
        if pending:
            raise Problem("UNFINISHED_UPLOAD")
        spec = creation.specification(payload.get("new_topic"))
        marker = verified_marker or drive.marker()
        catalog_files, similar, route, paths = creation.catalog_preview(
            root, drive, spec
        )
        job = dict(
            scope=scope_id,
            created=time.time(),
            marker=marker,
            catalog_files=catalog_files,
            catalog_paths=paths,
            route_digest=hashlib.sha256(route).hexdigest(),
        )
        markdown = route.decode("utf8")
        return preview(
            state,
            secrets.token_hex(10),
            job,
            message,
            [dict(spec, new=True)],
            markdown,
            similar,
        )
    if op in ("fetch", "read"):
        bv = media.identify(payload.get("url"))
        for partial in pending:
            if partial.get("video", {}).get("id") == bv:
                if partial["scope"] != scope_id:
                    raise Problem("UNFINISHED_UPLOAD")
                return dict(
                    status="incomplete",
                    confirmation=partial["confirmation"],
                    choice=partial["choice"],
                )
        if pending:
            raise Problem("UNFINISHED_UPLOAD")
        marker = drive.marker()
        before, rows = drive.checkout(root)
        items = notes.catalog(root, rows)
        old = notes.source(root, bv)
        if op == "read" or (old and payload.get("additional") is not True):
            if not old:
                raise Problem("NOT_FOUND")
            return dict(
                status="already_saved",
                source=old.relative_to(root).as_posix(),
                markdown=old.read_text(encoding="utf-8-sig"),
            )
        video = media.collect(
            bv,
            frames=payload.get("frames") is True,
            transcribe=payload.get("transcribe") is True,
            subtitles=payload.get("subtitles"),
            title=payload.get("title"),
        )
        if old:
            video["frames"] = []
        query = video["title"] + " " + " ".join(c["text"] for c in video["cues"])
        matches = rank(items, query, limit=50, format_match=topic_query.redact)
        matched = {m["slug"] for m in matches}
        matches.extend(
            dict(slug=i.mapping.slug, title=i.mapping.title, matched=[])
            for i in items
            if i.mapping.slug not in matched
        )
        matches = topic_query.redact(matches)
        key = secrets.token_hex(10)
        job = dict(
            scope=scope_id,
            created=time.time(),
            video=video,
            before=before,
            marker=marker,
            topics=matches,
        )
        if old:
            job["reused_source"] = old.relative_to(root).as_posix()
            job["folders"] = {t["slug"]: t["path"] for t in rows}
        save(state / (key + ".json"), job)
        public = {
            **video,
            "frames": [
                {"name": f["name"], "second": f["second"]} for f in video["frames"]
            ],
        }
        first = page(video, 0)
        public["cues"] = first["cues"]
        return dict(
            status="needs_analysis",
            job=key,
            video=public,
            topics=matches,
            next=first["next"],
        )

    token = (
        payload.get("confirmation", "")
        if op in ("commit", "abandon")
        else payload.get("job", "")
    )
    if not isinstance(token, str) or not re.fullmatch(
        "[0-9a-f]{20}(-[0-9a-f]{10})?", token
    ):
        raise Problem("CONFIRMATION_REQUIRED")
    path = state / (token[:20] + ".json")
    job = load(path)
    if job["scope"] != scope_id:
        raise Problem("CONFIRMATION_REQUIRED")
    if op == "abandon":
        if (
            "writes" not in job
            or job["confirmation"] != token
            or payload.get("accept_partial") is not True
            or message in (job["reply"], job["preview_message"])
        ):
            raise Problem("CONFIRMATION_REQUIRED")
        # Release only the local queue. Preserve a receipt, never undo remote edits.
        save(
            path,
            dict(
                scope=scope_id,
                created=now,
                reply=job["reply"],
                release_reply=message,
                released=True,
            ),
        )
        cleanup(path)
        return dict(status="released_unverified", possible_files=list(job["writes"]))
    if job.get("released"):
        raise Problem("EXPIRED_OR_CLOSED")
    if op == "commit" and type(payload.get("choice")) is not int:
        raise Problem("CONFIRMATION_REQUIRED")
    if op == "commit" and "result" in job:
        if job["confirmation"] != token or job["choice"] != payload.get("choice"):
            raise Problem("CONFIRMATION_REQUIRED")
        if "writes" not in job:
            return dict(status="already_saved", **job["result"])
        return publish(job, drive, path, folder)
    if "result" in job or now - job["created"] > TTL:
        raise Problem("EXPIRED_OR_CLOSED")
    if op == "cancel":
        cleanup(path)
        path.unlink()
        return dict(status="cancelled")
    if op in ("cues", "frames", "preview") and "video" not in job:
        raise Problem("INVALID_REQUEST")
    if op == "cues":
        return page(job["video"], payload.get("offset"))
    if op == "frames":
        out = []
        for f in job["video"]["frames"]:
            dest = state / (token[:20] + "-" + f["name"])
            atomic_image(dest, base64.b64decode(f["data"]))
            out.append(str(dest))
        return dict(paths=out)
    if op == "preview":
        note = payload.get("note")
        text, timeline = notes.render(job["video"], note)
        choices = [t for t in job["topics"] if t["slug"] in note["topics"]]
        job.pop("proposal", None)
        similar = []
        if "new_topic" in payload:
            if pending:
                raise Problem("UNFINISHED_UPLOAD")
            spec = creation.specification(payload["new_topic"])
            if spec["slug"] not in note["topics"]:
                raise Problem("INVALID_NOTE")
            similar = plan_topic(drive, root, job, spec, note)
            choices.append(dict(spec, new=True))
        if len(choices) != len(note["topics"]):
            raise Problem("INVALID_NOTE")
        choices = [
            dict(**t, reason=notes.plain(note["topics"][t["slug"]])) for t in choices
        ]
        job["note"] = note
        if job.get("reused_source"):
            # Additional topics only save the interpretation, not another full note.
            parts = []
            for item in choices:
                slug = item["slug"]
                folder = item["path"] if item.get("new") else job["folders"][slug]
                parts.append(
                    notes.interpretation(
                        job["video"],
                        note,
                        slug,
                        timeline,
                        root / job["reused_source"],
                        root / folder,
                    )
                )
            text = "\n---\n".join(parts)
        response = preview(state, token[:20], job, message, choices, text, similar)
        if job.get("reused_source"):
            response["reused_source"] = job["reused_source"]
        return response
    choice = payload.get("choice")
    if (
        op != "commit"
        or job.get("confirmation") != token
        or job.get("preview_message") == message
        or type(choice) is not int
        or not 1 <= choice <= len(job["choices"])
    ):
        raise Problem("CONFIRMATION_REQUIRED")
    if pending:
        raise Problem("UNFINISHED_UPLOAD")
    if (verified_marker or drive.marker()) != job["marker"]:
        raise Problem("VAULT_CHANGED")
    selected = job["choices"][choice - 1]
    proposal = job.pop("proposal", None)
    if "catalog_files" in job:
        # New standalone previews defer all derived pages to confirmation.
        # Old previews and video proposals keep their exact staged bytes.
        before, rows = drive.checkout_creation(
            root, job["catalog_files"], job.get("catalog_paths")
        )
        result, changes, _ = creation.stage(root, drive, rows, before, selected)
        if (
            hashlib.sha256(changes[selected["path"] + "/index.md"]).hexdigest()
            != job["route_digest"]
        ):
            raise Problem("REMOTE_CHANGED")
        job.update(before=before, creation_rows=rows)
        writes = encode_changes(changes, {})
    elif selected.get("new"):
        drive.require_new_folder(selected["slug"])
        before, _ = drive.inventory()
        if before != job["before"]:
            raise Problem("REMOTE_CHANGED")
        result, writes = proposal["result"], proposal["files"]
    else:
        before, rows = drive.checkout(root)
        if before != job["before"]:
            raise Problem("REMOTE_CHANGED")
        video = job["video"]
        result, changes = notes.stage(
            root, rows, before, video, job["note"], selected["slug"]
        )
        writes = encode_changes(changes, video)
    for name, data in writes.items():
        if (
            name.startswith("media/")
            and name in before
            and drive.read(name) != base64.b64decode(data)
        ):
            raise Problem("MEDIA_CONFLICT")
    names = {name.casefold(): name for name in before}
    for name in writes:
        if names.setdefault(name.casefold(), name) != name:
            raise Problem("AMBIGUOUS_DRIVE_FILE")
    job.update(result=result, choice=choice, writes=writes, reply=message)
    save(path, job)
    return publish(job, drive, path, folder)


def atomic_image(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)
