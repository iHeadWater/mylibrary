"""Durable, per-vault operations. Identity always comes from the trusted transport."""

import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from hydrolitagent.daoyuan import contract as api
from hydrolitagent.daoyuan import local_video, query, remote, workflow
from hydrolitagent.daoyuan.drive import MIB, Drive
from hydrolitagent.topics.config import TopicsError
from scripts.hermes_video_preflight import Problem, clean

from . import changes
from .catalog import Local

STAGING_LIMIT = 3 * 1024 * MIB


@dataclass(frozen=True)
class Caller:
    role: str
    session: str
    message: str


class SampleDrive(Drive):
    """Use the real rclone transfer and recovery implementation against a fixed bind."""

    def __init__(self, root):
        super().__init__("gdrive:sample")
        self.remote = str(root)
        self.flags = ("--config", os.devnull)

    def marker(self):
        local = Local(self.remote)
        value = local.marker()
        for base, dirs, files in os.walk(self.remote):
            if any((Path(base) / p).is_symlink() for p in dirs + files):
                raise Problem("UNSAFE_PATH")
        return value


def fingerprint(job):
    return api.identity(
        {
            k: v
            for k, v in job.items()
            if k not in {"confirmation", "approved", "started_with"}
        }
    )


def check_key(key):
    if not isinstance(key, str) or not api.JOB.fullmatch(key):
        raise Problem("INVALID_JOB")
    return key


class TrackedDrive:
    """Record transfer intent before the first possible remote change."""

    def __init__(self, drive, flag):
        self.drive, self.flag = drive, flag

    def __getattr__(self, name):
        return getattr(self.drive, name)

    def upload(self, *args, **kwargs):
        self.flag.touch()
        return self.drive.upload(*args, **kwargs)

    def upload_batch(self, *args, **kwargs):
        self.flag.touch()
        return self.drive.upload_batch(*args, **kwargs)


class Actions:
    def __init__(self, library, state):
        self.library = library
        self.state = state
        self.drive = (
            SampleDrive(library.source)
            if isinstance(library.source, Path)
            else Drive(library.source)
        )

    def path(self, key):
        return self.state / (check_key(key) + ".json")

    def load(self, key, scope):
        data = workflow.load(self.path(key))
        if data.get("scope") != scope:
            raise Problem("SCOPE_MISMATCH")
        return data

    def approve(self, key, challenge):
        """Called only by the interactive host command, never exposed as an agent tool."""
        with closing(sqlite3.connect(self.state / "lock", timeout=1)) as db:
            db.execute("BEGIN IMMEDIATE")
            path = self.path(key)
            data = workflow.load(path)
            if (
                data.get("role") != "pc"
                or not challenge
                or data.get("confirmation") != challenge
                or "result" in data
            ):
                raise Problem("APPROVAL_REQUIRED")
            data["approved"] = challenge
            workflow.save(path, data)

    def grant(self, caller, task, challenge, *, reply):
        if (
            not challenge
            or task.get("confirmation") != challenge
            or fingerprint(task) != challenge
            or time.time() - task["created"] > workflow.TTL
        ):
            raise Problem("CONFIRMATION_REQUIRED")
        if caller.role == "pc":
            if task.get("approved") != challenge:
                raise Problem("APPROVAL_REQUIRED")
            return
        message = caller.message
        if message in (
            task.get("preview_message"),
            task.get("request_message"),
            task.get("granted"),
            task.get("backup_reply"),
        ):
            raise Problem("CONFIRMATION_REQUIRED")
        mark = self.state / ("grant-" + api.identity([task["scope"], message]))
        if mark.exists() and workflow.load(mark) != reply:
            raise Problem("CONFIRMATION_REQUIRED")
        workflow.save(mark, reply)

    def execute(self, caller, tool, params, *, stream=None):
        if not isinstance(params, dict) or params.get("vault") != self.library.vault:
            raise Problem("VAULT_MISMATCH")
        if (
            caller.role not in ("phone", "pc")
            or not clean(caller.session, 256)
            or not clean(caller.message, 256)
        ):
            raise Problem("INVALID_CALLER")
        scope = api.identity(
            [self.library.vault, self.library.marker, caller.role, caller.session]
        )
        data = params.copy()
        del data["vault"]
        try:
            with closing(sqlite3.connect(self.state / "lock", timeout=1)) as db:
                db.execute("BEGIN IMMEDIATE")
                if (
                    tool
                    in {
                        "submit_job",
                        "authorize_job",
                        "preview_change",
                        "commit_change",
                        "preserve_file",
                    }
                    and self.drive.marker() != self.library.marker
                ):
                    raise Problem("VAULT_MISMATCH")
                with tempfile.TemporaryDirectory() as td:
                    root = Path(td).resolve() / "vault"
                    root.mkdir()
                    response = self.dispatch(caller, scope, tool, data, root, stream)
                return {
                    "ok": True,
                    "vault": self.library.vault,
                    "api_version": 1,
                    **query.redact(response),
                }
        except TopicsError as exc:
            raise Problem(exc.code) from None
        except sqlite3.OperationalError:
            raise Problem("LIBRARY_BUSY") from None

    def dispatch(self, caller, scope, tool, data, root, stream):
        pending = [
            p
            for p in self.state.glob("*.json")
            if api.JOB.fullmatch(p.stem) and "writes" in workflow.load(p)
        ]
        key = data.get("job")
        if caller.role == "phone" and tool not in (
            "commit_change",
            "authorize_job",
            "preserve_file",
        ):
            mark = self.state / ("grant-" + api.identity([scope, caller.message]))
            if not mark.exists():
                workflow.save(mark, ["not-an-approval"])
        if tool == "check_worker" and not data:
            health = remote.dispatch(
                self.state, self.drive, "pc-doctor", {}, scope, caller.message, [], root
            )
            return {
                k: health[k]
                for k in (
                    "status",
                    "reason",
                    "video_configured",
                    "version",
                    "endpoints_called",
                )
                if k in health
            }
        if tool == "pending_change" and not data:
            if not pending:
                return {"status": "clear"}
            return describe(pending[0].stem, self.load(pending[0].stem, scope))
        if pending and not (
            tool in {"commit_change", "get_job", "get_receipt", "cancel_job"}
            and key
            and self.path(key) in pending
        ):
            raise Problem("UNFINISHED_UPLOAD")
        if tool in (
            "submit_job",
            "authorize_job",
            "read_preview",
            "read_image",
            "preserve_file",
            "release_job",
        ) or (tool == "preview_change" and data.keys() & {"job", "url", "video_id"}):
            from .jobs import run

            return run(self, caller, scope, tool, data, root)
        if tool in ("preview_change", "upload_file"):
            key = api.identity([scope, caller.message, tool])[:20]
            path = self.path(key)
            request = api.identity(data)
            if path.exists():
                task = self.load(key, scope)
                request_file = path.with_suffix(".request")
                if task.get("request") != request and not (
                    request_file.exists() and workflow.load(request_file) == request
                ):
                    raise Problem("JOB_CONFLICT")
                if tool == "upload_file":
                    receive(stream, data)
                return describe(key, task)
            task = {
                "scope": scope,
                "request": request,
                "role": caller.role,
                "created": time.time(),
                "marker": self.library.marker,
                "preview_message": caller.message,
            }
            if tool == "upload_file":
                task["upload"] = store(self.state, key, data, stream)
                if Path(data["filename"]).suffix.lower() in local_video.FORMATS:
                    path_in = self.attachment_path(key, data)
                    try:
                        video, stamp = local_video.inspect({"path": str(path_in)})
                    except Problem:
                        path_in.unlink()
                        path_in.parent.rmdir()
                        raise
                    task.update(
                        video=video,
                        file_stamp=stamp,
                        request_message=caller.message,
                        backup_target="media/videos/"
                        + video["id"]
                        + "/original"
                        + path_in.suffix.lower(),
                    )
                    task["confirmation"] = fingerprint(task)
            else:
                file = None
                if "attachment" in data:
                    upload = self.load(data["attachment"], scope)
                    if "video" in upload:
                        raise Problem("USE_VIDEO_WORKER")
                    file = self.attachment(data["attachment"], scope)
                    task.update(
                        attachment=data["attachment"], file_info=upload["upload"]
                    )
                plan = changes.stage(self.drive, root, data, file)
                if plan is None:
                    return {"status": "already_saved"}
                task.update(plan)
                task["confirmation"] = fingerprint(task)
            workflow.save(path.with_suffix(".request"), request)
            workflow.save(path, task)
            return describe(key, task)

        path = self.path(key)
        task = self.load(key, scope)
        if tool in ("get_job", "get_receipt", "cancel_job") and set(data) == {"job"}:
            if tool == "get_receipt" and ("result" not in task or "writes" in task):
                raise Problem("NOT_SAVED")
            if (
                tool == "get_job"
                and "remote" in task
                and "result" not in task
                and "proposal" not in task
            ):
                from .jobs import status

                return status(self, caller, scope, key, task, root)
            if tool == "cancel_job" and not task.get("cancelled"):
                if "writes" in task and path.with_suffix(".started").exists():
                    raise Problem("UNFINISHED_UPLOAD")
                if "result" in task and "writes" not in task:
                    return describe(key, task)
                if "remote" in task and task.get("granted"):
                    client = remote.connection(self.state, key, task)
                    try:
                        if "writes" in task and "pc_assets" in task:
                            client.call("release")
                        if client.call("cancel")["status"] == "stopping":
                            return {"job": key, "status": "stopping"}
                    except Problem as exc:
                        if str(exc) != "JOB_NOT_FOUND":
                            raise
                if task.get("upload") and not task.get("staging_removed"):
                    self.attachment(key, scope).unlink()
                task = {"scope": scope, "cancelled": True}
                workflow.save(path, task)
            return describe(key, task)
        if tool == "commit_change" and set(data) == {"job", "confirmation"}:
            token = data["confirmation"]
            if not token or task.get("confirmation") != token:
                raise Problem("CONFIRMATION_REQUIRED")
            if "result" not in task:
                if not ("proposal" in task or "catalog_files" in task):
                    raise Problem("CONFIRMATION_REQUIRED")
                if "attachment" in task:
                    self.attachment(task["attachment"], scope)
                self.grant(caller, task, token, reply=[key, token])
                result, writes = changes.writes(self.drive, root, task)
                result["publish_version"] = api.identity(
                    [
                        self.library.marker,
                        writes,
                        task.get("pc_assets"),
                        task.get("original"),
                    ]
                )
                task.update(
                    writes=writes, result=result, choice=1, reply=caller.message
                )
                task.pop("proposal", None)
                workflow.save(path, task)
            if "writes" in task:
                flag = path.with_suffix(".started")
                workflow.publish(
                    task, TrackedDrive(self.drive, flag), path, root.parent
                )
                flag.unlink(missing_ok=True)
                # Only our private upload, never the sender's path or the vault original.
                if task.get("preserved") and task["result"].get("original"):
                    self.drop_verified_copy(task["preserved"], scope)
            return describe(key, self.load(key, scope))
        raise Problem("INVALID_REQUEST")

    def drop_verified_copy(self, key, scope):
        try:
            source = self.load(key, scope)
            if source.get("backup_reply") and "upload" in source:
                path = self.attachment_path(key, source["upload"])
                if path.resolve() == path and not path.is_symlink():
                    path.unlink(missing_ok=True)
                    source["staging_removed"] = True
                    workflow.save(self.path(key), source)
        except (OSError, Problem):
            # The receipt remains valid even when an operator must clear staging.
            return

    def attachment_path(self, key, data):
        return self.state / check_key(key) / data["filename"]

    def attachment(self, key, scope):
        data = self.load(key, scope).get("upload")
        if not data:
            raise Problem("INVALID_ATTACHMENT")
        path = self.attachment_path(key, data)
        if (
            path.resolve() != path
            or not path.is_file()
            or path.stat().st_size != data["size"]
        ):
            raise Problem("INVALID_ATTACHMENT")
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != data["sha256"]:
                raise Problem("INVALID_ATTACHMENT")
        return path


def describe(key, task):
    if "writes" in task:
        return {
            "job": key,
            "status": "incomplete",
            "confirmation": task["confirmation"],
        }
    if "result" in task:
        return {"job": key, "status": "saved", **task["result"]}
    if task.get("cancelled"):
        return {"job": key, "status": "cancelled"}
    if "upload" in task:
        if "backup_reply" in task:
            return {
                "job": key,
                "status": "preserved",
                "original": task["video"]["original"],
                **task["upload"],
            }
        if "video" in task:
            return {
                "job": key,
                "status": "needs_backup_consent",
                "target": task["backup_target"],
                "confirmation": task["confirmation"],
                **task["upload"],
            }
        return {"job": key, "status": "uploaded", **task["upload"]}
    extras = {
        k: task[k]
        for k in ("file_info", "link", "images", "source", "media")
        if k in task
    }
    return {
        **extras,
        "job": key,
        "status": "needs_confirmation",
        "confirmation": task["confirmation"],
        "choices": task["choices"],
        "files": task["files"],
        "similar": task["similar"],
        "markdown": task["route"][:5500],
        "next": 5500 if len(task["route"]) > 5500 else None,
    }


def store(state, key, data, stream):
    name = data.get("filename")
    size = data.get("size")
    maximum = (
        api.MAX_FILE
        if clean(name, 160) and Path(name).suffix.lower() in local_video.FORMATS
        else 4 * MIB
    )
    if (
        set(data) != {"filename", "size", "sha256"}
        or not clean(name, 160)
        or name.startswith(".")
        or re.search(r'[/\\:*?"<>|{}\[\]]', name)
        or Path(name).suffix.lower()
        not in {
            ".pdf",
            ".txt",
            ".md",
            ".docx",
            ".png",
            ".jpg",
            ".csv",
            *local_video.FORMATS,
        }
        or type(size) != int
        or not 0 < size <= maximum
        or stream is None
    ):
        raise Problem("INVALID_ATTACHMENT")
    if (state / key).exists():
        # A crash after renaming the upload but before recording the job must
        # not need enough room for a second copy. Verify both byte streams.
        existing = state / key / name
        if (
            existing.resolve() != existing
            or not existing.is_file()
            or existing.stat().st_size != size
        ):
            raise Problem("JOB_CONFLICT")
        with existing.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != data["sha256"]:
                raise Problem("JOB_CONFLICT")
        receive(stream, data)
        return data
    used = sum(
        f.stat().st_size
        for folder in state.iterdir()
        if folder.is_dir() and not folder.is_symlink()
        for f in folder.rglob("*")
        if f.is_file()
    )
    if used + size > STAGING_LIMIT:
        raise Problem("STAGING_FULL")
    if shutil.disk_usage(state).free < size + 1024 * MIB:
        raise Problem("LOW_DISK_SPACE")
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        stage = Path(tmp) / "upload"
        stage.mkdir()
        with (stage / name).open("xb") as output:
            receive(stream, data, output)
        stage.rename(state / key)
    return data


def receive(stream, data, output=None):
    digest = hashlib.sha256()
    remaining = data["size"]
    while remaining:
        block = stream.read(min(128 * 1024, remaining))
        if not block or len(block) > remaining:
            raise Problem("INCOMPLETE_UPLOAD")
        digest.update(block)
        if output:
            output.write(block)
        remaining -= len(block)
    if stream.read(1) or digest.hexdigest() != data["sha256"]:
        raise Problem("INVALID_ATTACHMENT")
