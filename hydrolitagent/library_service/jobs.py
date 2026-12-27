"""Adapt the Worker protocol to the shared publisher state."""

import base64
import secrets
import time

from hydrolitagent.archive import attachments, notes, query
from hydrolitagent.archive import state as archive_state
from hydrolitagent.common import Problem
from hydrolitagent.library_service.actions import PREVIEW_PAGE, describe, fingerprint
from hydrolitagent.literature.video_notes import modes, online
from hydrolitagent.topics import scan
from hydrolitagent.worker import client as worker_client
from hydrolitagent.worker import contract as api
from hydrolitagent.worker import delivery


def _required(task):
    if task.get("required") is not None:
        return list(task["required"])
    required = {"worker.execute"} if "remote" in task else {"archive.write"}
    if task.get("preserved") or "original" in task:
        required.add("archive.write")
    return sorted(required)


def consent(key, task):
    spec = task["remote"]
    paid = spec["kind"] != "brief"
    usage = (
        {"max_seconds": online.MAX_DURATION, "input_bytes": spec.get("size")}
        if paid
        else {"body_bytes": len(spec["body"].encode())}
    )
    if paid:
        usage["estimated_max"] = modes.estimate(api.video_modes(spec), online.MAX_DURATION)
    return {
        **({"modes": api.video_modes(spec)} if paid else {}),
        "may_incur_cost": paid,
        "usage": usage,
        "job": key,
        "status": "needs_consent",
        "confirmation": task["confirmation"],
        "source": task["remote"]["id"],
        "kind": task["remote"]["kind"],
        "node": task["origin"],
    }


def status(engine, caller, scope, key, task, root):
    engine.require_task(caller, task)
    if not task.get("granted"):
        return consent(key, task)
    client = worker_client.connection(engine.state, key, task)
    try:
        report = client.call("status")
    except Problem as exc:
        if str(exc) != "JOB_NOT_FOUND":
            raise
        report = dict(status="unsubmitted", attempt=0)
    if report["status"] in ("cancelled", "expired"):
        archive_state.save(
            engine.path(key),
            {
                "scope": scope,
                "cancelled": True,
                "required": _required(task),
            },
        )
        return dict(job=key, **report)
    if report["status"] in (
        "interrupted",
        "failed",
        "awaiting_upload",
        "unsubmitted",
    ):
        status_name = report["status"]
        attempt = report["attempt"]
        keep = (
            task.get("retry_consent")
            and task.get("retry_status") == status_name
            and task.get("retry_attempt") == attempt
            and time.time() - task.get("retry_time", 0) <= archive_state.TTL
        )
        if not keep:
            now = time.time()
            task = dict(task)
            task.pop("approved", None)
            task.update(
                retry_status=status_name,
                retry_consent=secrets.token_hex(16),
                retry_attempt=attempt,
                retry_time=now,
                retry_request=caller.message_id,
                preview_message=caller.message_id,
                created=now,
            )
            task["confirmation"] = fingerprint(task)
            archive_state.save(engine.path(key), task)
        response = consent(key, task)
        response.update(report)
        response["job"] = key
        return response
    return dict(job=key, **report)


def submit(engine, caller, scope, data, root):
    # No model request, upload or platform fetch during submission.
    required = {"worker.execute"}
    if "preserved" in data:
        required.add("archive.write")
    required = sorted(required)
    spec, _extra = worker_client.source(engine.state, scope, data)
    if not api.valid_spec(spec):
        raise Problem("INVALID_REQUEST")
    key = api.identity([scope, caller.message_id, "pc-submit"])[:20]
    path = engine.path(key)
    identity = api.identity(spec)
    record = path.with_suffix(".submit")
    if path.exists():
        if record.exists() and archive_state.load(record) != identity:
            raise Problem("JOB_CONFLICT")
        task = engine.load(key, scope)
        engine.require_task(caller, task)
        if "result" in task or "proposal" in task:
            return describe(key, task)
        if task.get("remote") != spec:
            raise Problem("JOB_CONFLICT")
        if task.get("confirmation"):
            return status(engine, caller, scope, key, task, root)
    for other in engine.state.glob("*.json"):
        if not api.JOB.fullmatch(other.stem) or other == path:
            continue
        prev = archive_state.load(other)
        if prev.get("remote", {}).get("id") == spec["id"] and (
            prev.get("granted")
            or prev.get("created", 0) + archive_state.TTL > time.time()
        ):
            raise Problem("JOB_BUSY")
    if spec["kind"] != "brief":
        existing = worker_client.existing(engine.drive, root, {"remote": spec})
        if existing:
            return existing
    archive_state.save(record, identity)
    worker_client.receipt(engine.state, scope, caller.message_id, data)
    task = engine.load(key, scope)
    task.update(
        client_type=caller.client_type,
        client_id=caller.client_id,
        subject_id=caller.subject_id,
        session_id=caller.session_id,
        marker=engine.library.marker,
        required=required,
        preview_message=caller.message_id,
    )
    if "preserved" in data:
        task["preserved"] = data["preserved"]
    task["confirmation"] = fingerprint(task)
    archive_state.save(path, task)
    return consent(key, task)


def same_request(path, task, data):
    record = path.with_suffix(".request")
    return (
        task.get("request") or (record.exists() and archive_state.load(record))
    ) == api.identity(data)


def _preview_files(staged, answer):
    files = list(staged["proposal"]["files"])
    for path in answer.get("files", ()):
        if path not in files:
            files.append(path)
    return files


def _discovery_source(data):
    if not isinstance(data, dict):
        raise Problem("INVALID_REQUEST")
    keys = set(data)
    if "job" in keys:
        if not keys <= {"job", "match_topics", "mode"}:
            raise Problem("INVALID_REQUEST")
        return "job"
    if keys == {"url", "match_topics"}:
        return "url"
    if keys == {"video_id", "match_topics"}:
        return "video_id"
    raise Problem("INVALID_REQUEST")


def discovery(engine, caller, scope, data, root):
    """Read-only topic discovery for one exact video source and mode."""

    source = _discovery_source(data)
    if source == "job":
        key = data.get("job")
        if not isinstance(key, str) or not api.JOB.fullmatch(key):
            raise Problem("INVALID_JOB")
        task = engine.load(key, scope)
        engine.require_task(caller, task)
        spec = task.get("remote")
        if not isinstance(spec, dict) or spec.get("kind") not in ("video", "file"):
            raise Problem("INVALID_REQUEST")
        if not task.get("granted"):
            raise Problem("CLOUD_CONFIRMATION_REQUIRED")
        mode = data.get("mode")
        available = api.video_modes(spec)
        if len(available) > 1 and mode is None:
            raise Problem("MODE_REQUIRED")
        if mode is not None and mode not in available:
            raise Problem("INVALID_REQUEST")
        video_key = spec.get("id")
        if not isinstance(video_key, str) or not video_key:
            raise Problem("INVALID_REQUEST")
        matched = notes.discover(
            engine.drive, root, video_key, require_source=False
        )
    else:
        raw = data[source]
        if source == "url":
            video_key = worker_client.identify(raw, allow_redirect=False)
        else:
            if (
                not isinstance(raw, str)
                or raw != scan.normalize_video_id(raw)
                or not scan.is_video_id(raw)
            ):
                raise Problem("INVALID_REQUEST")
            video_key = raw
        matched = notes.discover(engine.drive, root, video_key, require_source=True)
    return {"status": "discovery", "matched_topics": matched}


def preview_change(engine, caller, scope, data, root):
    if "match_topics" in data:
        if data["match_topics"] is not True:
            raise Problem("INVALID_REQUEST")
        return discovery(engine, caller, scope, data, root)
    key = data.get("job")
    attaching = key is None
    if not attaching:
        task = engine.load(key, scope)
        engine.require_task(caller, task)
        if "proposal" in task or "result" in task:
            if not same_request(engine.path(key), task, data):
                raise Problem("JOB_CONFLICT")
            return describe(key, task)
        if not task.get("granted"):
            raise Problem("CLOUD_CONFIRMATION_REQUIRED")
        # The PC preview writes its own journal. Stage that intermediate format
        # privately so a crash cannot replace the service job with half a record.
        stage_dir = root.parent / "preview"
        stage_dir.mkdir()
        client = worker_client.connection(engine.state, key, task)
        answer = delivery.preview(
            stage_dir,
            key,
            task,
            engine.drive,
            root,
            client,
            caller.message_id,
            data,
        )
        staged = archive_state.load(stage_dir / (answer["job"] + ".json"))
        required = sorted(set(_required(task)) | {"archive.write"})
        staged.update(
            client_type=caller.client_type,
            client_id=caller.client_id,
            subject_id=caller.subject_id,
            session_id=caller.session_id,
            request=api.identity(data),
            route=answer["markdown"],
            similar=answer["similar"],
            files=_preview_files(staged, answer),
            required=required,
            preview_message=caller.message_id,
        )
        for name in ("source", "media", "images", "selected_topics"):
            if name in answer:
                staged[name] = answer[name]
        staged.pop("approved", None)
        staged["confirmation"] = fingerprint(staged)
        archive_state.save(engine.path(key).with_suffix(".request"), staged["request"])
        archive_state.save(engine.path(key), staged)
        return describe(key, staged)

    key = api.identity([scope, caller.message_id, "attach"])[:20]
    path = engine.path(key)
    request = api.identity(data)
    if path.exists():
        task = engine.load(key, scope)
        engine.require_task(caller, task)
        if not same_request(path, task, data):
            raise Problem("JOB_CONFLICT")
        return describe(key, task)
    stage_dir = root.parent / "preview"
    stage_dir.mkdir()
    answer = delivery.attach(
        stage_dir, engine.drive, root, scope, caller.message_id, data
    )
    staged = archive_state.load(stage_dir / (answer["job"] + ".json"))
    staged.update(
        client_type=caller.client_type,
        client_id=caller.client_id,
        subject_id=caller.subject_id,
        session_id=caller.session_id,
        request=request,
        route=answer["markdown"],
        similar=answer["similar"],
        files=_preview_files(staged, answer),
        required=["archive.write", "notes.read"],
        preview_message=caller.message_id,
    )
    for name in ("source", "media", "images", "selected_topics"):
        if name in answer:
            staged[name] = answer[name]
    staged.pop("approved", None)
    staged["confirmation"] = fingerprint(staged)
    archive_state.save(path.with_suffix(".request"), request)
    archive_state.save(path, staged)
    return describe(key, staged)


def run(engine, caller, scope, tool, data, root):
    if tool == "submit_job":
        return submit(engine, caller, scope, data, root)
    if tool == "preview_change":
        return preview_change(engine, caller, scope, data, root)
    key = data.get("job")
    if not isinstance(key, str) or not api.JOB.fullmatch(key):
        raise Problem("INVALID_REQUEST")
    task = engine.load(key, scope)
    engine.require_task(caller, task)
    if tool == "release_job" and set(data) == {"job"}:
        if task.get("cleanup_origin"):
            client = worker_client.connection(
                engine.state,
                key,
                dict(scope=scope, origin=task["cleanup_origin"]),
            )
            client.call("release")
            task.pop("cleanup_origin")
            task.get("result", {}).pop("cleanup_pending", None)
            archive_state.save(engine.path(key), task)
            return {"status": "released"}
        raise Problem("INVALID_REQUEST")
    if tool == "read_image":
        number = data.get("image")
        if (
            set(data) - {"mode"} != {"job", "image"}
            or type(number) is not int
            or number < 1
            or not task.get("granted")
        ):
            raise Problem("INVALID_IMAGE")
        client = worker_client.connection(engine.state, key, task)
        manifest = api.validate_manifest(task["remote"], client.call("manifest"))
        manifest = api.select_variant(manifest, data.get("mode", task.get("selected_mode")))
        if task.get("pc_assets") and task["pc_assets"]["manifest"] != api.identity(
            manifest
        ):
            raise Problem("REMOTE_CHANGED")
        if number + 1 >= len(manifest["files"]):
            raise Problem("INVALID_IMAGE")
        row = manifest["files"][number + 1]
        image = api.verify_asset(row, client.asset(manifest.get("offset", 0) + number + 1))
        return {
            "job": key,
            "image": number,
            "sha256": row["sha256"],
            "jpeg": base64.b64encode(image).decode("ascii"),
        }
    if tool == "read_preview":
        if data.keys() - {"job", "offset", "mode"}:
            raise Problem("INVALID_REQUEST")
        if (
            task.get("cancelled")
            or task.get("released")
            or ("result" in task and "writes" not in task)
        ):
            raise Problem("INVALID_REQUEST")
        if "route" in task:
            if "mode" in data and data["mode"] != task.get("selected_mode"):
                raise Problem("INVALID_REQUEST")
            page, next_page = query.redacted_preview(
                task["route"], data.get("offset", 0), PREVIEW_PAGE
            )
            return {
                "job": key,
                "markdown": page,
                "next": next_page,
            }
        if "remote" not in task or not task.get("granted"):
            raise Problem("INVALID_REQUEST")
        client = worker_client.connection(engine.state, key, task)
        return worker_client.open_preview(key, task, client, data.get("offset", 0), data.get("mode"))

    if set(data) != {"job", "confirmation"}:
        raise Problem("INVALID_REQUEST")
    token = data["confirmation"]
    if tool == "preserve_file":
        if "upload" not in task or "video" not in task:
            raise Problem("INVALID_ATTACHMENT")
        if not task.get("backup_reply"):
            engine.check_approval(
                caller, scope, key, task, "preserve_file", token
            )
            attachments.preserve(
                engine.drive,
                task,
                str(engine.attachment(key, scope)),
                root=engine.state,
            )
            task.update(backup_reply=caller.message_id, created=time.time())
            archive_state.save(engine.path(key), task)
        return describe(key, task)

    if tool == "authorize_job":
        if "remote" not in task or "proposal" in task:
            raise Problem("CLOUD_CONFIRMATION_REQUIRED")
        retry = bool(task.get("retry_consent"))
        if (
            task.get("granted")
            and not retry
            and task.get("started_with") == token
        ):
            return status(engine, caller, scope, key, task, root)
        engine.check_approval(caller, scope, key, task, "authorize_job", token)
        payload = {"job": key, "consent": task["retry_consent" if retry else "consent"]}
        if task.get("preserved"):
            payload["path"] = str(engine.attachment(task["preserved"], scope))
        task.update(started_with=token)
        archive_state.save(engine.path(key), task)
        client = worker_client.connection(engine.state, key, task)
        result = worker_client.start(
            engine.state,
            key,
            task,
            engine.drive,
            root,
            payload,
            caller.message_id,
            client,
            "pc-retry" if retry else "pc-start",
        )
        if result["status"] == "already_saved":
            archive_state.save(
                engine.path(key),
                {
                    "scope": scope,
                    "result": {"source": result["source"]},
                    "required": _required(task),
                },
            )
        return result
    raise Problem("INVALID_REQUEST")
