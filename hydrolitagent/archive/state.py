"""Durable archive state: JSON receipts, TTL and consent records."""

import base64
import json
import re
import secrets
import time

from hydrolitagent.common import Problem
from hydrolitagent.topics.publish import atomic_write_text

TTL = 3600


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


def encode_changes(changes, video):
    writes = {
        f"media/videos/{video['id']}/{f['name']}": f["data"]
        for f in video.get("frames", [])
    }
    writes.update(
        {name: base64.b64encode(data).decode() for name, data in changes.items()}
    )
    return writes
