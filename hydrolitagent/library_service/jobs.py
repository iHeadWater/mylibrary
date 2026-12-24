"""Adapt the existing remote Worker protocol. Never decode or infer in this service."""

import base64
import time

from hydrolitagent.daoyuan import contract as api
from hydrolitagent.daoyuan import delivery, local_video, remote, workflow
from hydrolitagent.literature.video_notes import online
from scripts.hermes_video_preflight import Problem

from .actions import describe, fingerprint


def consent(key, task):
    spec = task["remote"]
    paid = spec["kind"] != "brief"
    usage = (
        {"max_seconds": online.MAX_DURATION, "input_bytes": spec.get("size")}
        if paid
        else {"body_bytes": len(spec["body"].encode())}
    )
    return {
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
    if not task.get("granted"):
        return consent(key, task)
    report = remote.dispatch(
        engine.state,
        engine.drive,
        "pc-status",
        {"job": key},
        scope,
        caller.message,
        [],
        root,
    )
    if report["status"] in ("cancelled", "expired"):
        workflow.save(engine.path(key), {"scope": scope, "cancelled": True})
    if "consent" in report:
        report.pop("consent")
        if not (
            task.get("retry_consent")
            and task["retry_status"] == report["status"]
            and task["retry_attempt"] == report["attempt"]
            and time.time() - task["retry_time"] <= workflow.TTL
        ):
            task = engine.load(key, scope)
            task.pop("approved", None)
            task["created"] = task["retry_time"]
            task["confirmation"] = fingerprint(task)
        workflow.save(engine.path(key), task)
        report = {**consent(key, task), **report}
    return report


def submit(engine, caller, scope, data, root):
    # No model request, upload or platform fetch during submission.
    spec, _ = remote.source(engine.state, scope, data)
    if not api.valid_spec(spec):
        raise Problem("INVALID_REQUEST")
    key = api.identity([scope, caller.message, "pc-submit"])[:20]
    path = engine.path(key)
    identity = api.identity(spec)
    record = path.with_suffix(".submit")
    if path.exists():
        if record.exists() and workflow.load(record) != identity:
            raise Problem("JOB_CONFLICT")
        task = engine.load(key, scope)
        if "result" in task or "proposal" in task:
            return describe(key, task)
        if task.get("remote") != spec:
            raise Problem("JOB_CONFLICT")
        if task.get("confirmation"):
            return status(engine, caller, scope, key, task, root)
    for other in engine.state.glob("*.json"):
        if not api.JOB.fullmatch(other.stem) or other == path:
            continue
        prev = workflow.load(other)
        if prev.get("remote", {}).get("id") == spec["id"] and (
            prev.get("granted") or prev.get("created", 0) + workflow.TTL > time.time()
        ):
            raise Problem("JOB_BUSY")
    if spec["kind"] != "brief":
        existing = remote.existing(engine.drive, root, {"remote": spec})
        if existing:
            return existing
    workflow.save(record, identity)
    remote.receipt(engine.state, scope, caller.message, data)
    task = engine.load(key, scope)
    task.update(role=caller.role, marker=engine.library.marker)
    if "preserved" in data:
        task["preserved"] = data["preserved"]
    task["confirmation"] = fingerprint(task)
    workflow.save(path, task)
    return consent(key, task)


def run(engine, caller, scope, tool, data, root):
    if tool == "submit_job":
        return submit(engine, caller, scope, data, root)
    key = data.get("job")
    if tool == "preview_change":
        attaching = key is None
        if not attaching:
            task = engine.load(key, scope)
            if "proposal" in task or "result" in task:
                if not same_request(engine.path(key), task, data):
                    raise Problem("JOB_CONFLICT")
                return describe(key, task)
            if not task.get("granted"):
                raise Problem("CLOUD_CONFIRMATION_REQUIRED")
        else:
            key = api.identity([scope, caller.message, "attach"])[:20]
            if engine.path(key).exists():
                task = engine.load(key, scope)
                if not same_request(engine.path(key), task, data):
                    raise Problem("JOB_CONFLICT")
                return describe(key, task)
        # The PC preview writes its own journal. Stage that intermediate format
        # privately so a crash cannot replace the service job with half a record.
        stage = root.parent / "preview"
        stage.mkdir()
        if attaching:
            answer = delivery.attach(
                stage, engine.drive, root, scope, caller.message, data
            )
        else:
            client = remote.connection(engine.state, key, task)
            answer = delivery.preview(
                stage, key, task, engine.drive, root, client, caller.message, data
            )
        task = workflow.load(stage / (answer["job"] + ".json"))
        task.update(
            role=caller.role,
            request=api.identity(data),
            route=answer["markdown"],
            similar=answer["similar"],
            files=list(task["proposal"]["files"]),
        )
        for name in ("source", "media", "images"):
            if name in answer:
                task[name] = answer[name]
        task.pop("approved", None)
        task["confirmation"] = fingerprint(task)
        workflow.save(engine.path(key).with_suffix(".request"), task["request"])
        workflow.save(engine.path(key), task)
        return describe(key, task)

    task = engine.load(key, scope)
    if tool == "release_job" and set(data) == {"job"}:
        return remote.dispatch(
            engine.state,
            engine.drive,
            "pc-release",
            data,
            scope,
            caller.message,
            [],
            root,
        )
    if tool == "read_image":
        number = data.get("image")
        if (
            set(data) != {"job", "image"}
            or type(number) is not int
            or number < 1
            or not task.get("granted")
        ):
            raise Problem("INVALID_IMAGE")
        client = remote.connection(engine.state, key, task)
        manifest = api.validate_manifest(task["remote"], client.call("manifest"))
        if task.get("pc_assets") and task["pc_assets"]["manifest"] != api.identity(
            manifest
        ):
            raise Problem("REMOTE_CHANGED")
        if number + 1 >= len(manifest["files"]):
            raise Problem("INVALID_IMAGE")
        row = manifest["files"][number + 1]
        image = api.verify_asset(row, client.asset(number + 1))
        return {
            "job": key,
            "image": number,
            "sha256": row["sha256"],
            "jpeg": base64.b64encode(image).decode("ascii"),
        }
    if tool == "read_preview":
        if data.keys() - {"job", "offset"}:
            raise Problem("INVALID_REQUEST")
        if "route" in task:
            offset = data.get("offset", 0)
            if type(offset) != int or not 0 <= offset < len(task["route"]):
                raise Problem("INVALID_OFFSET")
            page = task["route"][offset : offset + 5500]
            return {
                "job": key,
                "markdown": page,
                "next": offset + 5500 if offset + 5500 < len(task["route"]) else None,
            }
        return remote.dispatch(
            engine.state, engine.drive, "pc-open", data, scope, caller.message, [], root
        )

    if set(data) != {"job", "confirmation"}:
        raise Problem("INVALID_REQUEST")
    token = data["confirmation"]
    if tool == "preserve_file":
        if "upload" not in task or "video" not in task:
            raise Problem("INVALID_ATTACHMENT")
        if not task.get("backup_reply"):
            engine.grant(caller, task, token, reply=[key, token])
            local_video.preserve(engine.drive, task, str(engine.attachment(key, scope)))
            task.update(backup_reply=caller.message, created=time.time())
            workflow.save(engine.path(key), task)
        return describe(key, task)

    if "remote" not in task or "proposal" in task:
        raise Problem("CLOUD_CONFIRMATION_REQUIRED")
    if (
        task.get("granted")
        and not task.get("retry_consent")
        and task.get("started_with") == token
    ):
        return status(engine, caller, scope, key, task, root)
    retry = bool(task.get("retry_consent"))
    engine.grant(caller, task, token, reply=[key, token])
    payload = {"job": key, "consent": task["retry_consent" if retry else "consent"]}
    if task.get("preserved"):
        payload["path"] = str(engine.attachment(task["preserved"], scope))
    task.update(started_with=token)
    workflow.save(engine.path(key), task)
    result = remote.dispatch(
        engine.state,
        engine.drive,
        "pc-retry" if retry else "pc-start",
        payload,
        scope,
        caller.message,
        [],
        root,
    )
    if result["status"] == "already_saved":
        workflow.save(
            engine.path(key), {"scope": scope, "result": {"source": result["source"]}}
        )
    return result


def same_request(path, task, data):
    record = path.with_suffix(".request")
    return (
        task.get("request") or (record.exists() and workflow.load(record))
    ) == api.identity(data)
