"""Owner-scoped, two-message video preview and resumable publication."""

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from hydrolitagent.literature.video_notes import online
from hydrolitagent.topics.cli import youtube_placeholder
from hydrolitagent.topics.publish import atomic_write_text
from hydrolitagent.topics.search import rank
from scripts.hermes_video_preflight import Problem, require_owner

from . import cloud_video, creation, delivery, local_video, media, notes, remote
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
    local_video.verify(drive, job.get("video", {}))
    writes = job["writes"]
    expected = job["before"].copy()
    proposed = job["result"].get("created_topic")

    def inventory():
        if "brief_files" in job:
            return drive.list_files(["/" + name for name in job["brief_files"]])
        if "creation_rows" in job:
            return drive.creation_inputs(job["creation_rows"], proposed)
        return drive.inventory(proposed)[0]

    current = inventory()
    for name, encoded in writes.items():
        if current.get(name) == digest(base64.b64decode(encoded)):
            expected[name] = current[name]
    if current != expected:
        raise Problem("REMOTE_CHANGED")
    if "pc_assets" in job:
        delivery.publish_assets(path.parent, path.stem, job, drive, folder)
        if inventory() != expected or drive.marker() != job["marker"]:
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
    local_video.verify(drive, job.get("video", {}))
    if "pc_assets" in job:
        delivery.verify_media(drive, job["pc_assets"])
    result = job["result"]
    receipt = {
        k: job[k]
        for k in ("scope", "confirmation", "choice", "result", "created", "reply")
    }
    if not delivery.release(path.parent, path.stem, job):
        result["cleanup_pending"] = True
        receipt["cleanup_origin"] = job["origin"]
    save(path, receipt)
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


def analysis_input(key, job, extra):
    video = job["video"]
    matches = job["topics"]
    public = {
        **video,
        "frames": [{"name": f["name"], "second": f["second"]} for f in video["frames"]],
    }
    if video.get("source") == "file" and not video.get("original"):
        public.pop("cues")
        return dict(
            status="needs_backup",
            job=key,
            video=public,
            topics=matches,
            backup_confirmation=job["backup_confirmation"],
            backup_target=job["backup_target"],
            **extra,
        )
    if not video["cues"]:
        return dict(
            status="needs_topic",
            job=key,
            video=public,
            topics=matches,
            next=None,
            **extra,
        )
    first = page(video, 0)
    public["cues"] = first["cues"]
    return dict(
        status="needs_analysis",
        job=key,
        video=public,
        topics=matches,
        next=first["next"],
        **extra,
    )


def run(state, drive, op, payload, *, verified_marker=None):
    require_owner()
    if (
        not isinstance(payload, dict)
        or state.resolve() != state
        or (state / "lock").is_symlink()
    ):
        raise Problem("INVALID_REQUEST")
    if (
        op
        in (
            "fetch",
            "preserve",
            "analyze",
            "preview",
            "commit",
            "create",
            "read",
            "pc-preview",
            "pc-attach",
            "pc-start",
            "pc-retry",
        )
        and shutil.disk_usage(state).free < 256 * 1024**2
    ):
        raise Problem("LOW_DISK_SPACE")
    if op == "pc-wait":
        return remote.wait_for_job(state, drive, payload)
    # Separate durable journal survives network errors and process termination.
    with closing(sqlite3.connect(state / "lock", timeout=1)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            result = dispatch(state, drive, op, payload, Path(tmp), verified_marker)
            if op in (
                "create",
                "commit",
                "pc-start",
                "pc-preview",
                "pc-attach",
                "pc-retry",
            ):
                result["timings_ms"] = dict(
                    drive.timings,
                    total=round((time.perf_counter() - drive.started) * 1000),
                )
                result["rclone_calls"] = drive.calls
            return result


def record_consent(state, scope_id, message, *, retry=None):
    # A cancelled, failed or finished job must not free up the same message
    # to authorize a different upload. Ordinary receipt cleanup applies.
    save(
        state / (secrets.token_hex(10) + ".json"),
        {
            "scope": scope_id,
            "created": time.time(),
            "consent_reply": message,
            "released": True,
            "retry": retry,
        },
    )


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
        if (
            op in ("preserve", "analyze", "commit", "abandon", "pc-start", "pc-retry")
            and prior.get("consent_reply") == message
            and prior["scope"] == scope_id
            and not (
                prior.get("retry")
                and prior["retry"]
                == [op, payload.get("confirmation" if op == "commit" else "job")]
            )
        ):
            raise Problem(
                "CLOUD_CONFIRMATION_REQUIRED"
                if op == "analyze"
                else "CONFIRMATION_REQUIRED"
            )
        if "writes" in prior:
            pending.append(prior)
        elif not prior.get("cleanup_origin") and prior["created"] < now - (
            7 * 86400 if "remote" in prior else 86400
        ):
            cleanup(old)
            old.unlink()
            continue
        if (
            op in ("commit", "abandon", "analyze", "preserve", "pc-start", "pc-retry")
            and prior["scope"] == scope_id
            and message in (prior.get("reply"), prior.get("release_reply"))
            and (
                op in ("analyze", "preserve", "pc-start", "pc-retry")
                or prior.get("confirmation") != payload.get("confirmation")
            )
        ):
            raise Problem("CONFIRMATION_REQUIRED")
    root = folder / "vault"
    root.mkdir()
    if op in remote.OPS:
        return remote.dispatch(
            state, drive, op, payload, scope_id, message, pending, root
        )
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
        link_only = payload.get("link_only") is True
        if "link_only" in payload and (
            not link_only or op != "fetch" or set(payload) != {"url", "link_only"}
        ):
            raise Problem("INVALID_LINK")
        local = None
        if "path" in payload:
            local, stamp = local_video.inspect(payload)
            bv = local["id"]
        elif (
            op == "read"
            and set(payload) == {"video_id"}
            and isinstance(payload["video_id"], str)
            and re.fullmatch(r"local-[a-f0-9]{10}", payload["video_id"])
        ):
            bv = payload["video_id"]
        else:
            if payload.get("frames") or payload.get("transcribe"):
                raise Problem("LOCAL_PROCESSING_DISABLED")
            bv = media.identify(payload.get("url"), allow_redirect=not link_only)
            if link_only and not online.YOUTUBE.fullmatch(bv):
                raise Problem("INVALID_LINK")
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
        details = {}
        if old and bv.startswith("local-"):
            details["original"] = local_video.verify_existing(
                drive, old.read_text(encoding="utf-8-sig"), bv, payload.get("path")
            )
        if op == "read" or (old and payload.get("additional") is not True):
            if not old:
                raise Problem("NOT_FOUND")
            return dict(
                status="already_saved",
                source=old.relative_to(root).as_posix(),
                **details,
                markdown=old.read_text(encoding="utf-8-sig"),
            )
        if link_only:
            video = dict(
                id=bv,
                platform="youtube",
                title=youtube_placeholder(bv).title,
                webpage_url=online.watch_url(bv),
                link_only=True,
                cues=[],
                frames=[],
            )
        else:
            video = local or media.collect(
                bv,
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
        if local:
            job["file_stamp"] = stamp
        if old:
            job["reused_source"] = old.relative_to(root).as_posix()
            job["folders"] = {t["slug"]: t["path"] for t in rows}
        extra = {}
        if local:
            job["backup_target"] = (
                "media/videos/"
                + bv
                + "/original"
                + Path(payload["path"]).suffix.lower()
            )
            job["backup_confirmation"] = secrets.token_hex(16)
            job["request_message"] = message
        if local and payload.get("request_cloud") is True:
            reason = cloud_video.unavailable(
                video["bytes"], Path(payload["path"]).suffix.lower()
            )
            extra["cloud"] = reason or "needs_consent"
            if reason in (None, "CLOUD_NOT_CONFIGURED"):
                job["request_cloud"] = True
        save(state / (key + ".json"), job)
        return analysis_input(key, job, extra)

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
    if "attached" in job and op not in ("commit", "abandon", "cancel"):
        raise Problem("INVALID_REQUEST")
    if "remote" in job and op not in ("commit", "abandon"):
        raise Problem("INVALID_REQUEST")
    if op == "abandon":
        if (
            "writes" not in job
            or job["confirmation"] != token
            or payload.get("accept_partial") is not True
            or message in (job["reply"], job["preview_message"])
        ):
            raise Problem("CONFIRMATION_REQUIRED")
        receipt = dict(
            scope=scope_id,
            created=now,
            reply=job["reply"],
            release_reply=message,
            released=True,
        )
        result = dict(status="released_unverified", possible_files=list(job["writes"]))
        if "pc_assets" in job:
            assets = job["pc_assets"]
            result["possible_files"].extend(
                assets["prefix"] + "/" + r["name"] for r in assets["rows"]
            )
            if not delivery.release(state, path.stem, job):
                result["cleanup_pending"] = True
                receipt["cleanup_origin"] = job["origin"]
        save(path, receipt)
        cleanup(path)
        return result
    if job.get("released"):
        raise Problem("EXPIRED_OR_CLOSED")
    if op == "commit" and type(payload.get("choice")) is not int:
        raise Problem("CONFIRMATION_REQUIRED")
    if op == "commit" and "result" in job:
        if job["confirmation"] != token or job["choice"] != payload.get("choice"):
            raise Problem("CONFIRMATION_REQUIRED")
        if "writes" not in job:
            return dict(status="already_saved", **job["result"])
        if message != job["reply"]:
            record_consent(state, scope_id, message, retry=["commit", token])
        return publish(job, drive, path, folder)
    if "result" in job or now - job["created"] > TTL:
        raise Problem("EXPIRED_OR_CLOSED")
    if op == "cancel":
        cleanup(path)
        path.unlink()
        return dict(status="cancelled")
    if op == "preserve":
        if (
            not job.get("backup_confirmation")
            or payload.get("backup_confirmation") != job["backup_confirmation"]
            or token != path.stem
            or message == job["request_message"]
        ):
            raise Problem("BACKUP_CONFIRMATION_REQUIRED")
        if (verified_marker or drive.marker()) != job["marker"]:
            raise Problem("VAULT_CHANGED")
        first = "original" not in job["video"]
        if first:
            record_consent(state, scope_id, message, retry=["preserve", token])
        local_video.preserve(drive, job, payload.get("path"))
        if first:
            job.update(created=time.time(), backup_reply=message)
            if job.get("request_cloud"):
                job["cloud_confirmation"] = secrets.token_hex(16)
            save(path, job)
        extra = (
            {"cloud_confirmation": job["cloud_confirmation"]}
            if "cloud_confirmation" in job
            else {}
        )
        return analysis_input(token, job, extra)
    if op == "analyze":
        if (
            not job.get("cloud_confirmation")
            or payload.get("cloud_confirmation") != job["cloud_confirmation"]
            or token != path.stem
            or message in (job["request_message"], job.get("backup_reply"))
            or "preview_message" in job
        ):
            raise Problem("CLOUD_CONFIRMATION_REQUIRED")
        if (verified_marker or drive.marker()) != job["marker"]:
            raise Problem("VAULT_CHANGED")
        if not job["video"].get("original"):
            raise Problem("BACKUP_REQUIRED")
        local_video.verify(drive, job["video"])
        with local_video.opened(payload.get("path")) as (
            clip,
            stream,
            info,
            _,
            file_id,
            stamp,
        ):
            if file_id != job["video"]["id"] or stamp != job["file_stamp"]:
                raise Problem("LOCAL_VIDEO_CHANGED")
            record_consent(state, scope_id, message)
            del job["cloud_confirmation"]
            save(path, job)  # consume before any possible charge, even on interruption
            cues = cloud_video.analyze(stream, info.st_size, clip.suffix.lower())
            if local_video.signature(clip, os.fstat(stream.fileno())) != stamp:
                raise Problem("LOCAL_VIDEO_CHANGED")
        for cue in cues:
            cue["visual"] = True
        prior = job["video"]["cues"]
        combined = sorted(prior + cues, key=lambda cue: cue["start"])
        origin = (
            "提供的字幕及" if prior else ""
        ) + "百炼云端画面分析，画面时间为估计值，未核实语音"
        job["video"].update(cues=combined, visual_only=not prior, origin=origin)
        job["created"] = time.time()
        save(path, job)
        return analysis_input(token, job, {})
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
        if job["video"].get("source") == "file" and not job["video"].get("original"):
            raise Problem("BACKUP_REQUIRED")
        if job["video"].get("source") == "file" and not job["video"]["cues"]:
            note = notes.registration(note)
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
    local_video.verify(drive, job.get("video", {}))
    selected = job["choices"][choice - 1]
    proposal = job.pop("proposal", None)
    if "remote" in job or "attached" in job:
        if not proposal:
            raise Problem("CONFIRMATION_REQUIRED")
        if selected.get("new"):
            drive.require_new_folder(selected["slug"])
        before = (
            drive.list_files(["/" + name for name in job["brief_files"]])
            if "brief_files" in job
            else drive.inventory()[0]
        )
        if before != job["before"]:
            raise Problem("REMOTE_CHANGED")
        result, writes = proposal["result"], proposal["files"]
    elif "catalog_files" in job:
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
    if job.get("video", {}).get("original"):
        result.update(original=job["video"]["original"], sha256=job["video"]["sha256"])
    job.update(result=result, choice=choice, writes=writes, reply=message)
    save(path, job)
    return publish(job, drive, path, folder)


def atomic_image(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)
