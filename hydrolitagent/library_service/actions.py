"""Durable, per-vault operations. Identity always comes from the trusted transport."""

import os
import sqlite3
import stat
import tempfile
import time
import weakref
from contextlib import closing
from pathlib import Path

from hydrolitagent.archive import attachments, query
from hydrolitagent.archive import state as archive_state
from hydrolitagent.common import Problem, clean
from hydrolitagent.library_service import auth, changes
from hydrolitagent.library_service.approvals import ApprovalStore
from hydrolitagent.library_service.context import Caller
from hydrolitagent.storage.drive import Drive
from hydrolitagent.storage.local import Local
from hydrolitagent.topics.config import TopicsError, is_redirected
from hydrolitagent.worker import contract as api

PREVIEW_PAGE = query.PREVIEW_PAGE


class SampleDrive(Drive):
    """Use the real rclone transfer and recovery implementation against a fixed bind."""

    def __init__(self, root):
        super().__init__("gdrive:sample")
        self.remote = str(root)
        if os.name == "posix":
            self.flags = ("--config", os.devnull)
        else:
            # rclone rejects the Windows NUL device as --config; use a real
            # empty config next to the disposable local backend.
            config = tempfile.NamedTemporaryFile(
                mode="w", suffix=".conf", delete=False
            )
            config.close()
            weakref.finalize(self, os.unlink, config.name)
            self.flags = ("--config", config.name)

    def marker(self):
        value = Local(self.remote).marker()
        for base, dirs, files in os.walk(self.remote):
            for name in dirs + files:
                path = Path(base) / name
                if path.is_symlink() or is_redirected(path):
                    raise Problem("UNSAFE_PATH")
        return value


_POST_CONFIRMATION = {
    "confirmation",
    "approved",
    "started_with",
    "writes",
    "result",
    "choice",
    "reply",
    "cleanup_origin",
}


def fingerprint(job):
    return api.identity(
        {k: v for k, v in job.items() if k not in _POST_CONFIRMATION}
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


def _pending_actions(task):
    if task.get("cancelled") or task.get("released"):
        return set()
    if "result" in task and "writes" not in task:
        return set()
    actions = set()
    if "proposal" in task or "catalog_files" in task:
        actions.add("commit_change")
    if "upload" in task and "video" in task and not task.get("backup_reply"):
        actions.add("preserve_file")
    if "remote" in task and (
        "retry_consent" in task or not task.get("granted")
    ):
        actions.add("authorize_job")
    return actions


def _default_required(task):
    if task.get("required") is not None:
        return list(task["required"])
    required = set()
    if "remote" in task:
        required.add("worker.execute")
        if task.get("preserved") or "original" in task:
            required.add("archive.write")
    else:
        required.add("archive.write")
    return sorted(required)


def _check_created(created):
    if type(created) not in (int, float):
        raise Problem("INVALID_APPROVAL")
    if not 0 <= time.time() - created <= archive_state.TTL:
        raise Problem("CONFIRMATION_EXPIRED")


def _sanitize_brief(params):
    """Drop only READY brief.paper.pdf.local_path before boundary validation."""
    brief = params.get("brief")
    if not isinstance(brief, dict):
        return params
    paper = brief.get("paper")
    if not isinstance(paper, dict) or paper.get("status") != "READY":
        return params
    pdf = paper.get("pdf")
    if not isinstance(pdf, dict) or "local_path" not in pdf:
        return params
    return {
        **params,
        "brief": {
            **brief,
            "paper": {
                **paper,
                "pdf": {
                    k: v for k, v in pdf.items() if k != "local_path"
                },
            },
        },
    }


class Actions:
    def __init__(self, library, state):
        self.library = library
        self.state = Path(state).resolve()
        self.drive = (
            SampleDrive(library.source)
            if isinstance(library.source, Path)
            else Drive(library.source)
        )
        self.approvals = ApprovalStore(self.state)

    def path(self, key):
        return self.state / (check_key(key) + ".json")

    def load(self, key, scope):
        data = archive_state.load(self.path(key))
        if data.get("scope") != scope:
            raise Problem("SCOPE_MISMATCH")
        return data

    def require_task(self, caller, task):
        auth.require_permissions(caller, *_default_required(task))

    def _ledger_path(self, scope, message):
        return self.state / "messages" / (
            scope + "-" + api.identity(message)
        )

    def _ledger_get(self, scope, message):
        path = self._ledger_path(scope, message)
        if not path.exists():
            return None
        return archive_state.load(path)

    def _ledger_set(self, scope, message, value):
        archive_state.save(self._ledger_path(scope, message), value)

    def _note_request(self, scope, message, tool):
        path = self._ledger_path(scope, message)
        if not path.exists():
            archive_state.save(
                path, {"kind": "request", "tool": tool}
            )

    def _approval_requirement(self, caller, key, task, action, token):
        if fingerprint(task) != token:
            raise Problem("CONFIRMATION_REQUIRED")
        if task.get("client_type") == "local":
            if task.get("approved") != token:
                raise Problem("APPROVAL_REQUIRED")
            _check_created(task.get("created"))
        else:
            self.approvals.require(
                caller,
                vault=self.library.vault,
                marker=self.library.marker,
                job=key,
                action=action,
                confirmation=token,
                preview_message=task.get("preview_message"),
                created=task["created"],
                now=time.time(),
            )

    def check_approval(self, caller, scope, key, task, action, token):
        """Verify the independent/local approval and bind the executing message."""
        if not isinstance(token, str) or not token or task.get("confirmation") != token:
            raise Problem("CONFIRMATION_REQUIRED")
        binding = {"kind": action, "job": key, "confirmation": token}
        existing = self._ledger_get(scope, caller.message_id)
        if existing is not None and existing.get("kind") == "request":
            raise Problem("CONFIRMATION_REQUIRED")
        if existing is not None and existing != binding:
            try:
                self._approval_requirement(caller, key, task, action, token)
            except Problem as exc:
                if str(exc) == "APPROVAL_REQUIRED":
                    raise Problem("CONFIRMATION_REQUIRED") from None
                raise
        else:
            self._approval_requirement(caller, key, task, action, token)
        self._ledger_set(scope, caller.message_id, binding)
        return binding

    def approve(self, key, challenge):
        """Called only by the interactive host command, never exposed as an agent tool."""
        with closing(sqlite3.connect(self.state / "lock", timeout=1)) as db:
            db.execute("BEGIN IMMEDIATE")
            path = self.path(key)
            data = archive_state.load(path)
            if (
                data.get("client_type") != "local"
                or not challenge
                or data.get("confirmation") != challenge
                or fingerprint(data) != challenge
                or "result" in data
                or "writes" in data
            ):
                raise Problem("APPROVAL_REQUIRED")
            _check_created(data.get("created"))
            data["approved"] = challenge
            archive_state.save(path, data)

    def execute(self, caller, tool, params, *, stream=None):
        if not isinstance(params, dict) or params.get("vault") != self.library.vault:
            raise Problem("VAULT_MISMATCH")
        if tool == "submit_job":
            params = _sanitize_brief(params)
        if (
            not isinstance(caller, Caller)
            or not clean(caller.client_id, 128)
            or caller.client_type not in ("local", "gateway")
            or not clean(caller.session_id or "", 256)
            or not clean(caller.message_id or "", 256)
        ):
            raise Problem("INVALID_CALLER")
        if tool == "record_approval":
            if set(params) != {"vault", "job", "action", "confirmation"}:
                raise Problem("INVALID_REQUEST")
            if not caller.has_gateway_context:
                raise Problem("INVALID_CALLER")
            scope = caller.scope(self.library.vault, self.library.marker)
            data = {k: v for k, v in params.items() if k != "vault"}
        else:
            auth.require(caller, tool, params)
            scope = caller.scope(self.library.vault, self.library.marker)
            data = params.copy()
            del data["vault"]
            request_id = data.pop("request_id", None)
            if request_id is not None and (
                caller.client_type != "local" or caller.message_id != request_id
            ):
                raise Problem("INVALID_REQUEST")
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
                if tool not in (
                    "record_approval",
                    "commit_change",
                    "preserve_file",
                    "authorize_job",
                ):
                    self._note_request(scope, caller.message_id, tool)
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
        if tool == "record_approval":
            return self.record_approval(caller, scope, data)
        pending = [
            p
            for p in self.state.glob("*.json")
            if api.JOB.fullmatch(p.stem) and "writes" in archive_state.load(p)
        ]
        key = data.get("job")
        if tool == "check_worker" and not data:
            from hydrolitagent.worker import client as worker_client

            health = worker_client.Client(self.state, "0" * 20, scope).call("doctor")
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
            partial = pending[0]
            task = archive_state.load(partial)
            if task.get("scope") != scope:
                raise Problem("UNFINISHED_UPLOAD")
            self.require_task(caller, task)
            return describe(partial.stem, task)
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
        ) or (
            tool == "preview_change"
            and (
                data.keys() & {"job", "url", "video_id"}
                or data.get("match_topics") is True
            )
        ):
            from .jobs import run

            return run(self, caller, scope, tool, data, root)
        if tool in ("preview_change", "upload_file"):
            return self._stage_request(caller, scope, tool, data, root, stream)

        path = self.path(key)
        task = self.load(key, scope)
        self.require_task(caller, task)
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
                    from hydrolitagent.worker import client as worker_client

                    client = worker_client.connection(self.state, key, task)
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
                    try:
                        (self.state / key).rmdir()
                    except OSError:
                        pass
                required = _default_required(task)
                task = {
                    "scope": scope,
                    "cancelled": True,
                    "required": required,
                }
                archive_state.save(path, task)
            return describe(key, task)
        if tool == "commit_change" and set(data) == {"job", "confirmation"}:
            return self.commit(caller, scope, key, task, data, root)
        raise Problem("INVALID_REQUEST")

    def record_approval(self, caller, scope, data):
        key = check_key(data.get("job"))
        action = data.get("action")
        confirmation = data.get("confirmation")
        if not isinstance(action, str) or not isinstance(confirmation, str):
            raise Problem("INVALID_APPROVAL")
        task = self.load(key, scope)
        if action not in _pending_actions(task):
            raise Problem("INVALID_APPROVAL")
        if (
            task.get("confirmation") != confirmation
            or fingerprint(task) != confirmation
        ):
            raise Problem("CONFIRMATION_REQUIRED")
        self.require_task(caller, task)
        if self._ledger_get(scope, caller.message_id) is not None:
            raise Problem("CONFIRMATION_REQUIRED")
        self.approvals.record(
            caller,
            vault=self.library.vault,
            marker=self.library.marker,
            job=key,
            action=action,
            confirmation=confirmation,
            preview_message=task.get("preview_message"),
            created=task["created"],
            now=time.time(),
        )
        return {"job": key, "action": action}

    def _stage_request(self, caller, scope, tool, data, root, stream):
        key = api.identity([scope, caller.message_id, tool])[:20]
        path = self.path(key)
        request = api.identity(data)
        if path.exists():
            task = self.load(key, scope)
            request_file = path.with_suffix(".request")
            if task.get("request") != request and not (
                request_file.exists()
                and archive_state.load(request_file) == request
            ):
                raise Problem("JOB_CONFLICT")
            self.require_task(caller, task)
            if tool == "upload_file":
                if stream is None:
                    raise Problem("INVALID_ATTACHMENT")
                attachments.receive(stream, data)
            return describe(key, task)
        task = {
            "scope": scope,
            "request": request,
            "client_type": caller.client_type,
            "client_id": caller.client_id,
            "subject_id": caller.subject_id,
            "session_id": caller.session_id,
            "created": time.time(),
            "marker": self.library.marker,
            "preview_message": caller.message_id,
            "required": ["archive.write"],
        }
        if tool == "upload_file":
            if stream is None:
                raise Problem("INVALID_ATTACHMENT")
            upload = attachments.store(self.state, key, data, stream)
            task["upload"] = upload
            if Path(data["filename"]).suffix.lower() in attachments.FORMATS:
                path_in = attachments.attachment_path(self.state, key, data)
                try:
                    video, stamp = attachments.inspect(
                        path_in, filename=data["filename"], root=self.state
                    )
                except Problem:
                    path_in.unlink(missing_ok=True)
                    try:
                        path_in.parent.rmdir()
                    except OSError:
                        pass
                    raise
                task.update(
                    video=video,
                    file_stamp=stamp,
                    request_message=caller.message_id,
                    backup_target="media/videos/"
                    + video["id"]
                    + "/original"
                    + path_in.suffix.lower(),
                )
                task["confirmation"] = fingerprint(task)
            archive_state.save(path.with_suffix(".request"), request)
            archive_state.save(path, task)
            return describe(key, task)
        file = None
        if "attachment" in data:
            upload = self.load(data["attachment"], scope)
            if "video" in upload:
                raise Problem("USE_VIDEO_WORKER")
            file = self.attachment(data["attachment"], scope)
            task.update(attachment=data["attachment"], file_info=upload["upload"])
        plan = changes.stage(self.drive, root, data, file)
        if plan is None:
            return {"status": "already_saved"}
        task.update(plan)
        task["confirmation"] = fingerprint(task)
        archive_state.save(path.with_suffix(".request"), request)
        archive_state.save(path, task)
        return describe(key, task)

    def commit(self, caller, scope, key, task, data, root):
        token = data["confirmation"]
        if not isinstance(token, str) or not token or task.get("confirmation") != token:
            raise Problem("CONFIRMATION_REQUIRED")
        path = self.path(key)
        if "result" in task and "writes" not in task:
            self._clear_completed_started(path, task)
            return describe(key, task)
        if "result" not in task:
            if not ("proposal" in task or "catalog_files" in task):
                raise Problem("CONFIRMATION_REQUIRED")
            self.check_approval(
                caller, scope, key, task, "commit_change", token
            )
            if "attachment" in task:
                self.attachment(task["attachment"], scope)
            if "pc_assets" in task:
                from hydrolitagent.worker import delivery

                delivery.check_media(self.drive, task["pc_assets"])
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
                writes=writes, result=result, choice=1, reply=caller.message_id
            )
            task.pop("proposal", None)
            archive_state.save(path, task)
        else:
            existing = self._ledger_get(scope, caller.message_id)
            if existing is not None and existing.get("kind") == "request":
                raise Problem("CONFIRMATION_REQUIRED")
            self._ledger_set(
                scope,
                caller.message_id,
                {"kind": "commit_change", "job": key, "confirmation": token},
            )
        flag = path.with_suffix(".started")
        from hydrolitagent.archive import publication

        publication.publish(task, TrackedDrive(self.drive, flag), path, root.parent)
        flag.unlink(missing_ok=True)
        if task.get("preserved") and task["result"].get("original"):
            self.drop_verified_copy(task["preserved"], scope)
        return describe(key, self.load(key, scope))

    def _clear_completed_started(self, path, task):
        """Remove only this completed task's empty private transfer marker."""
        result = task.get("result")
        if (
            not isinstance(result, dict)
            or not result
            or result.get("cleanup_pending")
            or task.get("cleanup_origin")
            or task.get("writes")
            or task.get("proposal")
        ):
            return
        flag = path.with_suffix(".started")
        try:
            info = flag.lstat()
        except OSError:
            return
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size != 0
            or flag.is_symlink()
            or is_redirected(flag)
            or flag.resolve() != flag
            or flag.parent != self.state
        ):
            return
        try:
            flag.unlink()
        except OSError:
            return

    def drop_verified_copy(self, key, scope):
        try:
            source = self.load(key, scope)
            if source.get("backup_reply") and "upload" in source:
                path = attachments.attachment_path(self.state, key, source["upload"])
                if path.resolve() == path and not path.is_symlink():
                    path.unlink(missing_ok=True)
                    try:
                        path.parent.rmdir()
                    except OSError:
                        pass
                    source["staging_removed"] = True
                    archive_state.save(self.path(key), source)
        except (OSError, Problem):
            # The receipt remains valid even when an operator must clear staging.
            return

    def attachment_path(self, key, data):
        return attachments.attachment_path(self.state, key, data)

    def attachment(self, key, scope):
        data = self.load(key, scope).get("upload")
        if not data:
            raise Problem("INVALID_ATTACHMENT")
        return attachments.attachment(self.state, key, data)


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
        for k in (
            "file_info",
            "link",
            "images",
            "source",
            "media",
            "selected_topics",
        )
        if k in task
    }
    markdown, next_page = query.redacted_preview(
        task["route"], 0, PREVIEW_PAGE
    )
    return {
        **extras,
        "job": key,
        "status": "needs_confirmation",
        "confirmation": task["confirmation"],
        "choices": task["choices"],
        "files": task["files"],
        "similar": task["similar"],
        "markdown": markdown,
        "next": next_page,
    }
