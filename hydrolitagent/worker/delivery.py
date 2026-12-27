"""Stage verified Worker output with the existing PC note writer."""

import json
import re
import secrets
import tempfile
import time
from pathlib import Path

from hydrolitagent.archive import attachments, creation, notes
from hydrolitagent.archive import state as archive_state
from hydrolitagent.common import Problem
from hydrolitagent.literature.video_notes import fmt, modes, online
from hydrolitagent.literature.video_notes.naming import folder_name
from hydrolitagent.storage.drive import checked
from hydrolitagent.topics import scan
from hydrolitagent.topics.config import SLUG_PATTERN
from hydrolitagent.topics.scan import parse_frontmatter
from hydrolitagent.worker import client as worker_client
from hydrolitagent.worker import contract as api


def _complete(meta, text, expected):
    if expected not in modes.NAMES or meta.get("note_mode", "lecture") != expected:
        return False
    if expected == "brief":
        return "\n## 精听片段\n" in text and "\n## 全文整理\n" not in text
    return "\n## 全文整理\n" in text


def prepare_video(task, info, text):
    # The manifest covers the original bytes. Normalize only the verified
    # Markdown for line-based parsing and rewriting (Windows exports CRLF).
    text = text.replace("\r\n", "\n")
    video = dict(task.get("original", {}), id=info["id"], title=info["title"])
    meta = parse_frontmatter(text)
    if (
        meta.get("source_id") != "video:" + info["id"]
        or not _complete(meta, text, info.get("mode", "lecture"))
        or "transcript: transcript.json\n" not in text
    ):
        raise Problem("INVALID_PC_NOTE")
    # Album names are derived locally. No remote path is passed to rclone.
    album = folder_name(video)
    if re.search(r"[{}*?\[\]<>|]", album):
        raise Problem("UNSAFE_PATH")
    prefix = checked("media/videos/" + album)
    images = set()

    def adapt(match):
        name = match[2]
        if not api.FRAME.fullmatch(name):
            raise Problem("INVALID_PC_NOTE")
        images.add(name)
        return f"![[{prefix}/{name}]]"

    text = re.sub(r"!\[\[media/videos/([^/\n]+)/([^/\n]+?)\]\]", adapt, text)
    if images != {r["name"] for r in info["files"][2:]}:
        raise Problem("INVALID_PC_NOTE")
    text = text.replace(
        "transcript: transcript.json\n",
        "transcript: "
        + json.dumps(prefix + "/transcript.json", ensure_ascii=False)
        + "\n",
        1,
    )
    if "original" in video:
        if "file: input." not in text:
            raise Problem("INVALID_PC_NOTE")
        fields = dict(
            file=video["original"],
            original=video["original"],
            file_bytes=video["bytes"],
            sha256=video["sha256"],
            md5=video["md5"],
            file_date=video["date"],
        )
        header = "\n".join(
            k + ": " + json.dumps(v, ensure_ascii=False) for k, v in fields.items()
        )
        text = re.sub(r"(?m)^file: input\.[a-z0-9]+$", lambda _: header, text, count=1)
        text += f"\n[原片](../../{video['original']})\n"
    timeline = []
    for item in info["timeline"]:
        second = item["second"]
        stamp = fmt(second)
        if "original" not in video:
            stamp = f"[{stamp}]({online.watch_url(info['id'], second)})"
        timeline.append("- " + stamp + " " + notes.plain(item["title"], 160))
    return video, text, timeline, prefix


def _preview_response(state_dir, key, job, message, choices, markdown, similar):
    job.update(choices=choices, preview_message=message)
    job["confirmation"] = api.identity(
        {k: v for k, v in job.items() if k != "confirmation"}
    )
    archive_state.save(Path(state_dir) / (key + ".json"), job)
    return dict(
        status="needs_confirmation",
        job=key,
        confirmation=job["confirmation"],
        choices=choices,
        markdown=markdown,
        similar=similar,
    )


def _payload_parts(payload):
    new = "new_topic" in payload
    base = {"job", "note", "new_topic" if new else "topic"}
    if set(payload) not in (base, base | {"additional_topics"}):
        raise Problem("INVALID_NOTE")
    note = payload.get("note")
    if not isinstance(note, dict) or set(note) != {"reason", "limits", "summary"}:
        raise Problem("INVALID_NOTE")
    if "additional_topics" not in payload:
        return new, note, ()
    values = payload["additional_topics"]
    if (
        not isinstance(values, list)
        or not values
        or any(
            not isinstance(value, str) or not SLUG_PATTERN.fullmatch(value)
            for value in values
        )
        or len(set(values)) != len(values)
    ):
        raise Problem("INVALID_REQUEST")
    primary = (
        payload["new_topic"].get("slug")
        if new and isinstance(payload.get("new_topic"), dict)
        else payload.get("topic")
    )
    if isinstance(primary, str) and primary in values:
        raise Problem("INVALID_REQUEST")
    return new, note, tuple(values)


def preview(state, key, task, drive, root, client, message, payload):
    if drive.marker() != task["marker"]:
        raise Problem("VAULT_CHANGED")
    attachments.verify(drive, task.get("original", {}))
    payload = dict(payload)
    mode = payload.pop("mode", None)
    if len(api.video_modes(task["remote"])) > 1 and mode is None:
        raise Problem("MODE_REQUIRED")
    if task["remote"].get("kind") != "brief":
        _payload_parts(payload)
    info, text = worker_client.document(client, task, mode)
    similar = []
    media = []
    if info["kind"] == "brief":
        if set(payload) != {"job"}:
            raise Problem("INVALID_REQUEST")
        paper = info["id"]
        card = f"cards/{paper}/card_brief.md"
        record = f"briefs/{paper}/brief.json"
        changes = {
            card: text.encode(),
            record: api.verify_asset(info["files"][1], client.asset(1)),
        }
        before = drive.list_files(["/" + name for name in changes])
        if before:
            raise Problem("BRIEF_EXISTS")
        result = dict(topic=paper, source=card, record=record)
        task["brief_files"] = list(changes)
        item = dict(title=info["title"], slug=paper)
        detail = text
    else:
        task["selected_mode"] = info.get("mode", "lecture")
        video, body, timeline, prefix = prepare_video(task, info, text)
        before, item, result, changes, detail, similar = stage(
            drive, root, payload, video, body, timeline
        )
        assets = dict(
            prefix=prefix,
            rows=info["files"][1:],
            manifest=api.identity(info),
        )
        current = inventory(drive, assets)
        assets["existing"] = _existing_media(assets, current)
        task["pc_assets"] = assets
        media = _media_changes(assets, current)
        result.update(
            images=len(info["files"]) - 2, transcript=prefix + "/transcript.json"
        )
        if task.get("original"):
            task["video"] = task["original"]
            result.update(original=video["original"], sha256=video["sha256"])
    task.update(
        created=time.time(),
        before=before,
        proposal=dict(result=result, files=archive_state.encode_changes(changes, {})),
    )
    response = _preview_response(
        state, key, task, message, [item], detail, similar
    )
    files = list(changes)
    files.extend(path for path in media if path not in files)
    response.update(
        files=files, images=result.get("images", 0), source=result["source"]
    )
    if "selected_topics" in result:
        response["selected_topics"] = result["selected_topics"]
    if "pc_assets" in task:
        response["media"] = task["pc_assets"]["prefix"]
    return response


def inventory(drive, assets):
    prefix = assets["prefix"]
    current = drive.list_files(["/" + prefix + "/*"])
    expected = {prefix + "/" + r["name"]: r["md5"] for r in assets["rows"]}
    if any(expected.get(k) != v for k, v in current.items()):
        raise Problem("MEDIA_CONFLICT")
    return current


def _media_changes(assets, current):
    prefix = assets["prefix"]
    changed = []
    seen = set()
    for row in assets["rows"]:
        path = checked(prefix + "/" + row["name"])
        if path in seen or current.get(path) == row["md5"]:
            continue
        seen.add(path)
        changed.append(path)
    return changed


def _existing_media(assets, current):
    prefix = assets["prefix"]
    return {
        row["name"]: row["md5"]
        for row in assets["rows"]
        if current.get(prefix + "/" + row["name"]) == row["md5"]
    }


def check_media(drive, assets, *, current=None):
    """Reject missing or changed media that was already present at preview."""

    existing = assets.get("existing")
    if existing is None:
        return current if current is not None else inventory(drive, assets)
    if not isinstance(existing, dict) or any(
        not isinstance(name, str) or not isinstance(digest, str)
        for name, digest in existing.items()
    ):
        raise Problem("MEDIA_CONFLICT")
    if current is None:
        current = inventory(drive, assets)
    prefix = assets["prefix"]
    expected = {
        prefix + "/" + row["name"]: row["md5"] for row in assets["rows"]
    }
    for name, digest_value in existing.items():
        path = prefix + "/" + name
        if (
            expected.get(path) != digest_value
            or current.get(path) != digest_value
        ):
            raise Problem("MEDIA_CONFLICT")
    return current


def publish_assets(state, key, task, drive, folder):
    """Bounded batches. No image bytes in the durable local journal."""
    assets = task["pc_assets"]
    client = worker_client.connection(state, key, task)
    info = api.validate_manifest(task["remote"], client.call("manifest"))
    info = api.select_variant(info, task.get("selected_mode"))
    if api.identity(info) != assets["manifest"]:
        raise Problem("REMOTE_CHANGED")
    client.call("pin")
    current = inventory(drive, assets)
    check_media(drive, assets, current=current)
    rows = assets["rows"]
    for offset in range(0, len(rows), 8):
        batch = {
            assets["prefix"] + "/" + row["name"]: (i, row)
            for i, row in enumerate(rows[offset : offset + 8], offset + 1)
        }
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            base = Path(tmp)
            todo = {
                name: api.verify_asset(row, client.asset(info.get("offset", 0) + i))
                for name, (i, row) in batch.items()
                if name not in current
            }
            if todo:
                drive.upload_batch(base / "send", todo, create_only=True)
                todo.clear()
            expected = {name: row["md5"] for name, (_, row) in batch.items()}
            check = base / "verify"
            check.mkdir()
            drive.retrieve(check, expected, set(expected))
            for name, (_, row) in batch.items():
                api.verify_asset(row, (check / name).read_bytes())
    verify_media(drive, assets)


def verify_media(drive, assets):
    if len(inventory(drive, assets)) != len(assets["rows"]):
        raise Problem("VERIFY_FAILED")


def release(state, key, task):
    if task.get("pc_assets"):
        try:
            worker_client.connection(state, key, task).call("release")
        except Problem:
            return False
    return True


def stage(drive, root, payload, video, body, timeline, checkout=None):
    similar = []
    new, note, additional = _payload_parts(payload)
    before, rows = checkout or drive.checkout(root)
    item = (
        creation.specification(payload["new_topic"])
        if new
        else next((r for r in rows if r["slug"] == payload["topic"]), None)
    )
    if not item:
        raise Problem("INVALID_CHOICE")
    slug = item["slug"]
    if slug in additional:
        raise Problem("INVALID_REQUEST")
    reason = notes.plain(note["reason"])
    old = notes.source(root, video["id"])
    if old and old.read_bytes() != body.encode():
        raise Problem("SOURCE_CONFLICT")
    # Use PC bytes for the complete note. Only the per-topic interpretation
    # comes from the mobile conversation.
    video.update(pc_body=body, pc_timeline=timeline)
    interpretation = dict(
        summary=notes.plain(note["summary"]),
        limits=notes.plain(note["limits"]),
        topics={slug: reason},
    )
    if new:
        result, changes, similar = creation.stage(
            root,
            drive,
            rows,
            before,
            item,
            video,
            interpretation,
            additional_topics=additional,
        )
    else:
        result, changes = notes.stage(
            root,
            rows,
            before,
            video,
            interpretation,
            slug,
            additional=additional,
        )
    item = dict(item, new=new, reason=reason)
    detail = changes[result["interpretation"]].decode()
    return before, item, result, changes, detail, similar


def attach(state, drive, root, scope, message, payload):
    """Another interpretation of an existing PC note, even with the node offline."""
    data = payload.copy()
    if "url" in data:
        key = worker_client.identify(data.pop("url"), allow_redirect=False)
    else:
        key = data.pop("video_id", None)
        if (
            not isinstance(key, str)
            or key != scan.normalize_video_id(key)
            or not scan.is_video_id(key)
        ):
            raise Problem("INVALID_REQUEST")
    marker = drive.marker()
    checkout = drive.checkout(root)
    path = notes.source(root, key)
    if not path:
        raise Problem("NOT_FOUND")
    raw = path.read_bytes()
    try:
        source = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise Problem("SOURCE_CONFLICT") from None
    body = source.replace("\r\n", "\n").replace("\r", "\n")
    meta = parse_frontmatter(body)
    if meta.get("source_id") != "video:" + key or not _complete(
        meta, body, meta.get("note_mode", "lecture")
    ):
        raise Problem("SOURCE_CONFLICT")
    video = dict(id=key, title=notes.plain(meta.get("title"), 240))
    if key.startswith("local-"):
        original = attachments.verify_existing(drive, body, key)
        video.update(
            source="file",
            original=original,
            bytes=int(meta["file_bytes"]),
            sha256=meta["sha256"],
            md5=meta["md5"],
        )
    receipt = dict(
        video=video.copy(),
        marker=marker,
        scope=scope,
        created=time.time(),
        attached=True,
    )
    data["job"] = secrets.token_hex(10)
    before, item, result, changes, detail, similar = stage(
        drive, root, data, video, source, [], checkout
    )
    receipt.update(
        before=before,
        proposal=dict(result=result, files=archive_state.encode_changes(changes, {})),
    )
    preview = _preview_response(state, data["job"], receipt, message, [item], detail, similar)
    response = dict(preview, source=result["source"], files=list(changes))
    if "selected_topics" in result:
        response["selected_topics"] = result["selected_topics"]
    return response
