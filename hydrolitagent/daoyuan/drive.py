"""One explicit My Drive vault, never a sync or configuration change."""

import hashlib
import json
import os
import re
import subprocess
import time

from hydrolitagent.topics.config import load_refs
from scripts.hermes_video_preflight import Problem, drive_flags, entries, safe_path

CATALOG = "topics/_generated/_topics.json"
MANIFEST = "topics/_generated/.topics-layer.json"
MIB = 1024 * 1024


def digest(data):
    # Interoperate with Google Drive's binary file checksum, not authentication.
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def checked(path):
    if (
        not safe_path(path)
        or any(part.startswith(".") for part in path.split("/"))
        and path != MANIFEST
    ):
        raise Problem("UNSAFE_PATH")
    return path


def topic_folder(path):
    folder = checked(path)
    # All extra filter components must be literal, never rclone globs.
    if (
        re.search(r"[*?{}\[\]<>|]", folder)
        or folder.split("/")[0].casefold()
        in {"media", "sources", "zotero", "cards", "reading", "video-notes"}
        or folder.startswith("topics/_generated")
    ):
        raise Problem("UNSAFE_TOPIC")
    return folder


class Drive:
    def __init__(self, remote):
        self.flags = drive_flags(remote, True)
        self.remote = remote
        self.started = time.perf_counter()
        self.timings = {}
        self.calls = 0

    def call(self, *args, pass_fds=(), timeout=180):
        start = time.perf_counter()
        self.calls += 1
        try:
            return subprocess.run(
                [
                    "rclone",
                    "--retries",
                    "1",
                    "--low-level-retries",
                    "1",
                    "--ask-password=false",
                    "--drive-skip-shortcuts",
                    *self.flags,
                    *args,
                ],
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                timeout=timeout,
                pass_fds=pass_fds,
                env={
                    k: v
                    for k, v in os.environ.items()
                    if not k.startswith("DASHSCOPE_")
                },
                check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            raise Problem("DRIVE_UNAVAILABLE") from None
        finally:
            # Record only operation names, never Drive paths or subprocess output.
            key = (
                "copy_upload"
                if args[0] == "copy" and args[-1] == self.remote
                else args[0]
            )
            self.timings[key] = self.timings.get(key, 0) + round(
                (time.perf_counter() - start) * 1000
            )

    def original_matches(self, video):
        name = checked(video["original"])
        if not re.fullmatch(
            r"media/videos/local-[a-f0-9]{10}/original\.[a-z0-9]+", name
        ):
            raise Problem("UNSAFE_PATH")
        rows = json.loads(
            self.call(
                "lsjson",
                "-R",
                "--hash-type",
                "md5",
                "--include",
                "/" + name.rsplit(".", 1)[0] + ".*",
                self.remote,
            )
        )
        rows = [
            row
            for row in rows
            if not row.get("IsDir")
            or row.get("Path", "").startswith(name.rsplit(".", 1)[0] + ".")
        ]
        if not rows:
            return False
        if (
            len(rows) != 1
            or rows[0].get("Path") != name
            or rows[0].get("IsDir") is not False
            or rows[0].get("Size") != video["bytes"]
            or (rows[0].get("Hashes") or {}).get("md5") != video["md5"]
        ):
            raise Problem("ORIGINAL_CONFLICT")
        return True

    def upload_original(self, stream, name):
        # Linux profile: rclone reads the already checked descriptor, not a
        # user-supplied path. No local copy, temp file or cached upload body.
        fd = stream.fileno()
        self.call(
            "copyto",
            "--copy-links",
            "--immutable",
            "--ignore-existing",
            "--buffer-size",
            "128K",
            "--multi-thread-streams",
            "0",
            "--drive-chunk-size",
            "8M",
            f"/proc/self/fd/{fd}",
            self.remote + "/" + checked(name),
            pass_fds=(fd,),
            timeout=3600,
        )

    def stat(self, rel):
        return json.loads(self.call("lsjson", "--stat", self.remote + "/" + rel))

    def marker(self, *, require_id=True):
        # --stat on a directory can return rclone's synthetic root, without ID.
        rows = json.loads(
            self.call(
                "lsjson",
                "--dirs-only",
                "--max-depth",
                "1",
                "--include",
                "/.obsidian/",
                self.remote,
            )
        )
        if not isinstance(rows, list) or len(rows) != 1:
            raise Problem("VAULT_MARKER_MISSING")
        marker = rows[0]
        if (
            marker.get("Path") != ".obsidian"
            or marker.get("IsDir") is not True
            or (require_id and not marker.get("ID"))
        ):
            raise Problem("VAULT_MARKER_MISSING")
        return marker.get("ID")

    def read(self, rel, limit=8 * MIB):
        path = self.remote + "/" + checked(rel)
        stat = self.stat(rel)
        if (
            not isinstance(stat, dict)
            or stat.get("IsDir") is not False
            or type(stat.get("Size")) is not int
            or not 0 <= stat["Size"] <= limit
        ):
            raise Problem("INVALID_METADATA")
        data = self.call("cat", "--count", str(limit + 1), path)
        if len(data) != stat["Size"]:
            raise Problem("REMOTE_CHANGED")
        return data

    def require_new_folder(self, slug):
        # A directory can exist without a mapping (even when entirely empty).
        listing = json.loads(
            self.call("lsjson", "--max-depth", "1", self.remote + "/topics")
        )
        if any(item["Path"].casefold() == slug for item in listing):
            raise Problem("TOPIC_EXISTS")

    def inventory(self, proposed=None):
        """List just index inputs. Never fetch attachments to enumerate materials."""
        catalog = self.read(CATALOG, 2 * MIB)
        topics = entries(json.loads(catalog))
        patterns = [
            "/topics/_registry.toml",
            "/topics/_generated/*",
            "/topics/*/mapping.toml",
            "/sources/videos/*.md",
            "/media/videos/BV*/frame-*.jpg",
            "/reading/themes/TH-*.md",
            "/log.md",
        ]
        if proposed:
            patterns.append(f"/{topic_folder(proposed)}/**")
        for row in topics:
            folder = topic_folder(row["path"])
            patterns.extend(
                f"/{folder}/{item}"
                for item in ("mapping.toml", "index.md", "refs.toml", "materials/**")
            )
        if len(topics) > 100:
            raise Problem("TOO_MANY_TOPICS")
        files = self.list_files(patterns)
        if files.get(CATALOG) != digest(catalog):
            raise Problem("REMOTE_CHANGED")
        return files, topics

    def list_files(self, patterns, *, names_only=False):
        """Enumerate only selected paths, rejecting ambiguous Drive names."""
        flags = [v for p in patterns for v in ("--include", p)]
        listing = json.loads(
            self.call(
                "lsjson",
                "-R",
                "--files-only",
                *(() if names_only else ("--hash-type", "md5")),
                *flags,
                self.remote,
            )
        )
        files = {}
        seen = set()
        for item in listing:
            path = item["Path"]
            if safe_path(path) and (
                path == "topics/_generated/.DS_Store"
                or path.startswith("topics/_generated/._")
            ):
                continue
            if (
                safe_path(path)
                and "/materials/" in path
                and any(p.startswith(".") for p in path.split("/"))
            ):
                continue
            path = checked(path)
            md5 = (item.get("Hashes") or {}).get("md5") or ""
            if path.casefold() in seen or (
                not names_only and not re.fullmatch("[a-f0-9]{32}", md5)
            ):
                raise Problem("AMBIGUOUS_DRIVE_FILE")
            seen.add(path.casefold())
            files[path] = md5
        return files

    def creation_inputs(self, rows, proposed=None):
        # The PC page for a new topic includes unfiled videos. Other topics'
        # attachments, external files, frame images and logs do not affect it.
        patterns = [
            "/topics/_registry.toml",
            "/topics/_generated/*",
            "/topics/*/mapping.toml",
            "/topics/*/index.md",
            "/sources/videos/*.md",
        ]
        for row in rows:
            folder = topic_folder(row["path"])
            patterns.extend(
                f"/{folder}/{name}"
                for name in ("mapping.toml", "index.md", "refs.toml")
            )
        if proposed:
            patterns.append(f"/{topic_folder(proposed)}/**")
        return self.list_files(patterns)

    def checkout_creation(self, root, expected, paths=None):
        # Older pending previews did not store the catalog's relative paths.
        if paths is None:
            catalog = self.read(CATALOG, 2 * MIB)
            if digest(catalog) != expected[CATALOG]:
                raise Problem("REMOTE_CHANGED")
            paths = [t["path"] for t in entries(json.loads(catalog))]
        if len(paths) >= 100:
            raise Problem("TOO_MANY_TOPICS")
        files = self.creation_inputs([{"path": p} for p in paths])
        if self.catalog_files(files) != expected:
            raise Problem("REMOTE_CHANGED")
        # Existing generated topic pages only affect whether links are rendered.
        wanted = set(files)
        for path in files:
            if path.startswith("topics/_generated/") and path not in (
                MANIFEST,
                CATALOG,
                "topics/_generated/_topics.md",
            ):
                wanted.discard(path)
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).touch(exist_ok=False)
        self.retrieve(root, files, wanted)
        # Never take the preview's paths as authority for the actual build.
        catalog = (root / CATALOG).read_bytes()
        if len(catalog) > 2 * MIB:
            raise Problem("INVALID_CATALOG")
        rows = entries(json.loads(catalog))
        if [row["path"] for row in rows] != paths:
            raise Problem("REMOTE_CHANGED")
        return files, rows

    @staticmethod
    def catalog_files(files):
        return {
            p: h
            for p, h in files.items()
            if p.startswith("topics/_generated/") or p == "topics/_registry.toml"
        }

    def checkout(self, root):
        files, topics = self.inventory()
        wanted = {
            CATALOG,
            MANIFEST,
            "topics/_registry.toml",
            "topics/_generated/_topics.md",
            "log.md",
        }
        for t in topics:
            wanted.update(
                t["path"] + "/" + n for n in ("mapping.toml", "index.md", "refs.toml")
            )
            wanted.add("topics/_generated/" + t["slug"] + ".md")
        wanted.update(p for p in files if p.startswith("sources/videos/"))
        for path in files:
            checked(path)
            if path not in wanted:
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch(exist_ok=False)
        self.retrieve(root, files, wanted)
        # PC indices may link PDFs outside materials/. Check existence only.
        for row in topics:
            refs, _ = load_refs(root / row["path"] / "refs.toml")
            for ref in refs:
                if ref.kind == "file" and ref.value not in files:
                    rel = checked(ref.value)
                    if self.stat(rel).get("IsDir") is not False:
                        raise Problem("MISSING_FILE_REF")
                    candidate = root / rel
                    candidate.parent.mkdir(parents=True, exist_ok=True)
                    candidate.touch(exist_ok=True)
        return files, topics

    def retrieve(self, root, files, wanted):
        """Materialize selected metadata in a fresh private staging directory."""
        wanted = sorted(wanted.intersection(files))
        if not wanted:
            return
        for name in wanted:
            checked(name)
        paths = root.parent / "inputs.txt"
        paths.write_text("\n".join(wanted) + "\n", encoding="utf8")
        self.call(
            "copy",
            "--files-from-raw",
            str(paths),
            "--max-transfer",
            "64M",
            self.remote,
            str(root),
        )
        for path in wanted:
            f = root / path
            if (
                f.resolve() != f
                or not f.is_file()
                or f.stat().st_size > 8 * MIB
                or digest(f.read_bytes()) != files[path]
            ):
                raise Problem("INCOMPLETE_SNAPSHOT")

    def upload_batch(self, root, changes, *, create_only):
        """Copy a nonempty, explicit set of staged files. Never mirror or delete."""
        if not changes:
            raise Problem("INVALID_WRITE_SET")
        root.mkdir()
        for name, data in changes.items():
            path = root / checked(name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        paths = root.parent / "upload-list.txt"
        paths.write_text("\n".join(changes) + "\n", encoding="utf8")
        self.call(
            "copy",
            "--ignore-existing" if create_only else "--ignore-times",
            "--files-from-raw",
            str(paths),
            str(root),
            self.remote,
        )

    def upload(self, path, local, previous):
        # rclone has no compare-and-swap. Use one writer, check old contents
        # immediately before each change, then verify the remote bytes.
        data = local.read_bytes()
        flags = ["--ignore-existing"]
        if previous is not None:
            if digest(self.read(path)) != previous:
                raise Problem("REMOTE_CHANGED")
            flags = ["--ignore-times"]
        self.call("copyto", *flags, str(local), self.remote + "/" + checked(path))
        if self.read(path) != data:
            raise Problem("VERIFY_FAILED")
