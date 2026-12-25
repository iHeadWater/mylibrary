"""Stage verified PC output with the existing mobile Topic writer."""

import json
import re
import secrets
import tempfile
import time
from pathlib import Path

from hydrolitagent.literature.video_notes import fmt, online
from hydrolitagent.literature.video_notes.naming import folder_name
from hydrolitagent.topics.scan import parse_frontmatter
from scripts.hermes_video_preflight import Problem

from . import contract as api
from . import creation, local_video, notes, remote
from .drive import checked


def prepare_video(task, info, text):
    # The manifest covers the original bytes. Normalize only the verified
    # Markdown for line-based parsing and rewriting (Windows exports CRLF).
    text = text.replace("\r\n", "\n")
    video = dict(task.get("original", {}), id=info["id"], title=info["title"])
    meta = parse_frontmatter(text)
    if (
        meta.get("source_id") != "video:" + info["id"]
        or "\n## 全文整理\n" not in text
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


def preview(state, key, task, drive, root, client, message, payload):
    from . import workflow

    if drive.marker() != task["marker"]:
        raise Problem("VAULT_CHANGED")
    local_video.verify(drive, task.get("original", {}))
    info, text = remote.document(client, task)
    similar = []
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
        video, body, timeline, prefix = prepare_video(task, info, text)
        before, item, result, changes, detail, similar = stage(
            drive, root, payload, video, body, timeline
        )
        task["pc_assets"] = dict(
            prefix=prefix, rows=info["files"][1:], manifest=api.identity(info)
        )
        inventory(drive, task["pc_assets"])
        result.update(
            images=len(info["files"]) - 2, transcript=prefix + "/transcript.json"
        )
        if task.get("original"):
            task["video"] = task["original"]
            result.update(original=video["original"], sha256=video["sha256"])
    task.update(
        created=time.time(),
        before=before,
        proposal=dict(result=result, files=workflow.encode_changes(changes, {})),
    )
    response = workflow.preview(state, key, task, message, [item], detail, similar)
    response.update(
        files=list(changes), images=result.get("images", 0), source=result["source"]
    )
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


def publish_assets(state, key, task, drive, folder):
    """Bounded batches. No image bytes in the durable local journal."""
    assets = task["pc_assets"]
    client = remote.connection(state, key, task)
    info = api.validate_manifest(task["remote"], client.call("manifest"))
    if api.identity(info) != assets["manifest"]:
        raise Problem("REMOTE_CHANGED")
    client.call("pin")
    current = inventory(drive, assets)
    rows = assets["rows"]
    for offset in range(0, len(rows), 8):
        batch = {
            assets["prefix"] + "/" + row["name"]: (i, row)
            for i, row in enumerate(rows[offset : offset + 8], offset + 1)
        }
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            base = Path(tmp)
            todo = {
                name: api.verify_asset(row, client.asset(i))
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
            remote.connection(state, key, task).call("release")
        except Problem:
            return False
    return True


def stage(drive, root, payload, video, body, timeline, checkout=None):
    similar = []
    new = "new_topic" in payload
    note = payload.get("note")
    if (
        set(payload) != {"job", "note", "new_topic" if new else "topic"}
        or not isinstance(note, dict)
        or set(note) != {"reason", "limits", "summary"}
    ):
        raise Problem("INVALID_NOTE")
    before, rows = checkout or drive.checkout(root)
    item = (
        creation.specification(payload["new_topic"])
        if new
        else next((r for r in rows if r["slug"] == payload["topic"]), None)
    )
    if not item:
        raise Problem("INVALID_CHOICE")
    slug = item["slug"]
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
            root, drive, rows, before, item, video, interpretation
        )
    else:
        result, changes = notes.stage(root, rows, before, video, interpretation, slug)
    item = dict(item, new=new, reason=reason)
    detail = changes[result["interpretation"]].decode()
    return before, item, result, changes, detail, similar


def attach(state, drive, root, scope, message, payload):
    """Another interpretation of an existing PC note, even with the node offline."""
    from . import workflow

    data = payload.copy()
    if "url" in data:
        key = remote.media.identify(data.pop("url"), allow_redirect=False)
    else:
        key = data.pop("video_id", None)
        if not isinstance(key, str) or not re.fullmatch("local-[0-9a-f]{10}", key):
            raise Problem("INVALID_REQUEST")
    marker = drive.marker()
    checkout = drive.checkout(root)
    path = notes.source(root, key)
    if not path:
        raise Problem("NOT_FOUND")
    body = path.read_text(encoding="utf8")
    meta = parse_frontmatter(body)
    if meta.get("source_id") != "video:" + key or "\n## 全文整理\n" not in body:
        raise Problem("SOURCE_CONFLICT")
    video = dict(id=key, title=notes.plain(meta.get("title"), 240))
    if key.startswith("local-"):
        original = local_video.verify_existing(drive, body, key)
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
        drive, root, data, video, body, [], checkout
    )
    receipt.update(
        before=before,
        proposal=dict(result=result, files=workflow.encode_changes(changes, {})),
    )
    preview = workflow.preview(
        state, data["job"], receipt, message, [item], detail, similar
    )
    return dict(preview, source=result["source"], files=list(changes))
