"""Replay approved publication bytes with conflict and read-back checks."""

import base64

from hydrolitagent.archive import attachments, state
from hydrolitagent.archive.creation import publish_batches
from hydrolitagent.common import Problem
from hydrolitagent.storage.drive import digest


def publish(job, drive, path, folder):
    """Replay the exact staged bytes. Never regenerate a partial commit."""
    if job["marker"] != drive.marker():
        raise Problem("VAULT_CHANGED")
    attachments.verify(drive, job.get("video", {}))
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
        from hydrolitagent.worker import delivery

        delivery.publish_assets(path.parent, path.stem, job, drive, folder)
        if inventory() != expected or drive.marker() != job["marker"]:
            raise Problem("REMOTE_CHANGED")
    if "creation_rows" in job:
        changes = {name: base64.b64decode(data) for name, data in writes.items()}
        publish_batches(drive, folder, job["result"], expected, changes, inventory)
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
    attachments.verify(drive, job.get("video", {}))
    if "pc_assets" in job:
        from hydrolitagent.worker import delivery

        delivery.verify_media(drive, job["pc_assets"])
    result = job["result"]
    receipt = {
        k: job[k]
        for k in (
            "scope",
            "confirmation",
            "choice",
            "result",
            "created",
            "reply",
            "required",
            "preview_message",
        )
        if k in job
    }
    from hydrolitagent.worker import delivery

    if not delivery.release(path.parent, path.stem, job):
        result["cleanup_pending"] = True
        receipt["cleanup_origin"] = job["origin"]
    state.save(path, receipt)
    state.cleanup(path)
    return dict(status="saved", **result)
