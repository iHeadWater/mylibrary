"""Plan ordinary and web-note sources in a disposable metadata checkout."""

import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

from hydrolitagent.archive import content, creation, notes
from hydrolitagent.archive import state as archive_state
from hydrolitagent.common import Problem, clean
from hydrolitagent.storage.drive import CATALOG, MANIFEST, digest
from hydrolitagent.topics import cli, config


def link_fields(link):
    if not isinstance(link, dict) or link.keys() - {"url", "title"}:
        raise Problem("INVALID_LINK")
    url = link.get("url")
    if not clean(url, 2048) or not url.startswith(("https://", "http://")):
        raise Problem("INVALID_LINK")
    try:
        parsed = urlsplit(url)
        if any(
            re.search(
                r"(token|secret|signature|password|api[-_]?key|authorization|credential|^sig$)",
                k,
                re.IGNORECASE,
            )
            for k, _ in parse_qsl(parsed.query, keep_blank_values=True)
        ):
            raise ValueError
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.port == 0
            or any(c.isspace() or c in "<>\\" for c in url)
        ):
            raise ValueError
    except ValueError:
        raise Problem("INVALID_LINK") from None
    title = notes.plain(link["title"], 240) if "title" in link else ""
    return url, title


def check_destination(drive, material):
    listing = json.loads(
        drive.call(
            "lsjson",
            "--dirs-only",
            "-R",
            "--ignore-case",
            "--max-depth",
            str(material.count("/") + 1),
            "--include",
            "/" + material + "/**",
            drive.remote,
        )
    )
    if any(
        entry.get("Path", "").casefold() == material.casefold() for entry in listing
    ):
        raise Problem("MATERIAL_EXISTS")


def stage(drive, root, data, file):
    if "web_note" in data:
        if (
            data.keys() - {"web_note", "topic", "new_topic"}
            or ("topic" in data) == ("new_topic" in data)
        ):
            raise Problem("INVALID_REQUEST")
        return content.stage_web(drive, root, data)
    new = "new_topic" in data
    link = "link" in data
    if (
        new == ("topic" in data)
        or link
        and file
        or not (new or link or file)
        or data.keys() - {"new_topic", "topic", "link", "attachment"}
    ):
        raise Problem("INVALID_REQUEST")
    spec = creation.specification(data["new_topic"]) if new else None
    source, title = (
        link_fields(data["link"]) if link else (str(file) if file else "", "")
    )
    if new and not source:
        # The existing fast path reads only the catalog until the user confirms.
        files, similar, route, paths = creation.catalog_preview(root, drive, spec)
        return {
            "catalog_files": files,
            "catalog_paths": paths,
            "similar": similar,
            "route": route.decode(),
            "choices": [spec],
            "files": [
                spec["path"] + "/" + name
                for name in ("index.md", "mapping.toml", "refs.toml")
            ]
            + [
                f"topics/_generated/{spec['slug']}.md",
                creation.CATALOG_MD,
                MANIFEST,
                CATALOG,
            ],
        }

    before, rows = drive.checkout(root)
    similar = []
    if new:
        result, changes, similar = creation.stage(root, drive, rows, before, spec)
        item = spec
    else:
        notes.catalog(root, rows)
        item = next((row for row in rows if row["slug"] == data["topic"]), None)
        if not item:
            raise Problem("TOPIC_NOT_FOUND")
        changes = {}
        result = {
            "topic": item["slug"],
            "index": f"topics/_generated/{item['slug']}.md",
        }
        baseline = cli.build(root, topic=item["slug"])
        if (
            not baseline["ok"]
            or baseline["dirty"]
            or any(
                digest((root / p).read_bytes()) != before.get(p)
                for p in (result["index"], CATALOG, creation.CATALOG_MD, MANIFEST)
            )
        ):
            raise Problem("INDEX_CONFLICT")

    folder = root / item["path"]
    refs = folder / "refs.toml"
    old, warnings = config.load_refs(refs)
    if warnings:
        raise Problem("REF_CONFLICT")
    original = refs.read_bytes() if refs.exists() else b""
    if file:
        material = item["path"] + "/materials/" + file.name
        if material in before:
            if (
                before[material] != digest(file.read_bytes())
                or drive.read(material) != file.read_bytes()
            ):
                raise Problem("MATERIAL_EXISTS")
            return None
        check_destination(drive, material)
        result["material"] = material
    added = cli.cmd_add(
        SimpleNamespace(
            choice=SimpleNamespace(root=root),
            slug=item["slug"],
            source=source,
            title=title,
            sub="",
            move=False,
            link=False,
            dest=None,
            dry_run=False,
            no_build=True,
        )
    )
    if added["action"] == "unchanged":
        return None
    if link:
        # Preserve hand-written comments while using the CLI's ref normalization.
        current, _ = config.load_refs(refs)
        if len(current) == len(old) + 1 and current[:-1] == old:
            refs.write_bytes(original)
            cli.record_video_ref(refs, old, current[-1])
        elif not (
            added["kind"] == "video"
            and added["value"].startswith("youtube-")
            and cli.youtube_placeholder(added["value"]) in old
            and len(current) == len(old)
            and any(r.kind == "video" and r.value == added["value"] for r in current)
        ):
            raise Problem("REF_CONFLICT")
        result["link"] = added["value"]
        changes[refs.relative_to(root).as_posix()] = refs.read_bytes()
    else:
        changes[material] = (root / material).read_bytes()
    report = cli.build(root, topic=item["slug"])
    if not report["ok"] or report["dirty"]:
        raise Problem("INDEX_CONFLICT")
    for path in (result["index"], creation.CATALOG_MD, MANIFEST, CATALOG):
        changes.pop(path, None)
        raw = (root / path).read_bytes()
        if before.get(path) != digest(raw):
            changes[path] = raw
    route = (folder / "index.md").read_text("utf8") if new else ""
    detail = (title + " " + source) if link else file.name
    preview = (
        {
            "link": {
                "url": source,
                "title": title,
                "parameters": "?" in source or "#" in source,
            }
        }
        if link
        else {}
    )
    return {
        **preview,
        "before": before,
        "choices": [item],
        "similar": similar,
        "route": route + "\n" + detail,
        "files": list(changes),
        "proposal": {
            "result": result,
            "files": archive_state.encode_changes(changes, {}),
        },
    }


def writes(drive, root, job):
    if "catalog_files" in job:
        before, rows = drive.checkout_creation(
            root, job["catalog_files"], job["catalog_paths"]
        )
        result, changes, _ = creation.stage(
            root, drive, rows, before, job["choices"][0]
        )
        if changes[result["created_topic"] + "/index.md"] != job["route"].encode():
            raise Problem("REMOTE_CHANGED")
        job.update(before=before, creation_rows=rows)
        return result, archive_state.encode_changes(changes, {})
    proposed = job["proposal"]
    if "material" in proposed["result"]:
        check_destination(drive, proposed["result"]["material"])
    if "brief_files" in job:
        before = drive.list_files(["/" + name for name in job["brief_files"]])
    else:
        created = proposed["result"].get("created_topic")
        if created:
            drive.require_new_folder(job["choices"][0]["slug"])
        before = drive.inventory()[0]
    if before != job["before"]:
        raise Problem("REMOTE_CHANGED")
    names = {n.casefold(): n for n in before}
    for name in proposed["files"]:
        if names.setdefault(name.casefold(), name) != name:
            raise Problem("AMBIGUOUS_DRIVE_FILE")
    return proposed["result"], proposed["files"]
