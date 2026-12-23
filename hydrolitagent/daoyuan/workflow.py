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

from . import media, notes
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
    current, _ = drive.inventory()
    for name, encoded in writes.items():
        if current.get(name) == digest(base64.b64decode(encoded)):
            expected[name] = current[name]
    if current != expected:
        raise Problem("REMOTE_CHANGED")
    for n, (name, encoded) in enumerate(writes.items()):
        data = base64.b64decode(encoded)
        if current.get(name) != digest(data):
            local = folder / f"upload-{n}"
            local.write_bytes(data)
            drive.upload(name, local, current.get(name))
        elif drive.read(name) != data:
            raise Problem("VERIFY_FAILED")
        expected[name] = digest(data)
    if drive.marker() != job["marker"] or drive.inventory()[0] != expected:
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


def run(state, drive, op, payload):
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
            return dispatch(state, drive, op, payload, Path(tmp))


def dispatch(state, drive, op, payload, folder):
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
            op == "commit"
            and prior["scope"] == scope_id
            and prior.get("reply") == message
            and prior.get("confirmation") != payload.get("confirmation")
        ):
            raise Problem("CONFIRMATION_REQUIRED")
    root = folder / "vault"
    root.mkdir()
    if op in ("fetch", "read"):
        bv = media.identify(payload.get("url"))
        for partial in pending:
            if partial["video"]["id"] == bv:
                if partial["scope"] != scope_id:
                    raise Problem("UNFINISHED_UPLOAD")
                return dict(
                    status="incomplete",
                    confirmation=partial["confirmation"],
                    choice=partial["choice"],
                )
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
        matches = rank(items, query, limit=50)
        matched = {m["slug"] for m in matches}
        matches.extend(
            dict(slug=i.mapping.slug, title=i.mapping.title, matched=[])
            for i in items
            if i.mapping.slug not in matched
        )
        key = secrets.token_hex(10)
        job = dict(
            scope=scope_id,
            created=time.time(),
            video=video,
            before=before,
            marker=marker,
            topics=matches,
        )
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
        save(path, dict(scope=scope_id, created=now, reply=job["reply"], released=True))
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
        text, _ = notes.render(job["video"], note)
        choices = [t for t in job["topics"] if t["slug"] in note["topics"]]
        if len(choices) != len(note["topics"]):
            raise Problem("INVALID_NOTE")
        choices = [
            dict(**t, reason=notes.plain(note["topics"][t["slug"]])) for t in choices
        ]
        job.update(
            note=note,
            choices=choices,
            preview_message=message,
            confirmation=token[:20] + "-" + secrets.token_hex(5),
        )
        save(path, job)
        return dict(
            status="needs_confirmation",
            confirmation=job["confirmation"],
            choices=choices,
            markdown=text,
        )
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
    if drive.marker() != job["marker"]:
        raise Problem("VAULT_CHANGED")
    before, rows = drive.checkout(root)
    if before != job["before"]:
        raise Problem("REMOTE_CHANGED")
    slug = job["choices"][choice - 1]["slug"]
    video = job["video"]
    result, changes = notes.stage(root, rows, before, video, job["note"], slug)
    writes = {
        f"media/videos/{video['id']}/{f['name']}": f["data"] for f in video["frames"]
    }
    for name, data in writes.items():
        if name in before and drive.read(name) != base64.b64decode(data):
            raise Problem("MEDIA_CONFLICT")
    writes.update(
        {name: base64.b64encode(data).decode() for name, data in changes.items()}
    )
    job.update(result=result, choice=choice, writes=writes, reply=message)
    save(path, job)
    return publish(job, drive, path, folder)


def atomic_image(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)
