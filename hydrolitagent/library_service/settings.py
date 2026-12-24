"""Deployment-owned bindings. No implicit default vault or gateway identity."""

import json
import re
from hashlib import sha256
from pathlib import Path

from scripts.hermes_video_preflight import Problem, clean, drive_flags

SAMPLE_OWNER = "sample-owner"


def binding(data, *, sample=False):
    fields = {"vault", "owner", "marker"}
    if not sample:
        fields.add("remote")
    if (
        not isinstance(data, dict)
        or set(data) != fields
        or not all(clean(v, 256) for v in data.values())
        or not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", data["vault"])
        or not re.fullmatch("[a-zA-Z0-9_-]{1,128}", data["owner"])
        or (data["vault"] == "sample") != sample
        or (data["owner"] == SAMPLE_OWNER) != sample
    ):
        raise Problem("INVALID_BINDING")
    if not sample:
        drive_flags(data["remote"], True)
    return data


def check_tokens(pc, phone):
    if pc == phone or not all(
        isinstance(t, str) and re.fullmatch("[a-f0-9]{64}", t) for t in (pc, phone)
    ):
        raise Problem("INVALID_AUTH_CONFIG")


def check_remote(path, *, write=False):
    """Require separate, role-specific rclone configurations."""
    error = (
        "PRIVATE_PUBLISH_DRIVE_REQUIRED" if write else "PRIVATE_READONLY_DRIVE_REQUIRED"
    )
    lines = [
        line.strip()
        for line in path.read_text("utf8").splitlines()
        if line.strip() and not line.strip().startswith(("#", ";"))
    ]
    if not lines or lines[0] != "[gdrive]":
        raise Problem(error)
    fields = {}
    for line in lines[1:]:
        key, sep, value = line.partition("=")
        key = key.strip()
        if (
            not sep
            or key in fields
            or key
            not in {
                "type",
                "scope",
                "token",
                "client_id",
                "client_secret",
                "root_folder_id",
                "team_drive",
            }
        ):
            raise Problem(error)
        fields[key] = value.strip()
    if (
        fields.get("type") != "drive"
        or fields.get("scope") != ("drive" if write else "drive.readonly")
        or fields.get("team_drive")
        or not fields.get("token")
    ):
        raise Problem(error)

    token = fields["token"]
    unique = {token}
    try:
        data = json.loads(token)
    except ValueError:
        data = None
    if isinstance(data, dict):
        for field in ("access_token", "refresh_token"):
            if isinstance(data.get(field), str) and data[field]:
                unique.add(data[field])
    return {sha256(v.encode()).digest() for v in unique}


def load_server(directory: Path, remote_config: Path):
    settings = json.loads((directory / "settings.json").read_bytes())
    if not isinstance(settings, dict):
        raise Problem("INVALID_BINDING")
    check_tokens(settings.get("pc_token"), settings.get("phone_token"))
    binding(
        {k: v for k, v in settings.items() if k not in ("pc_token", "phone_token")},
        sample="remote" not in settings,
    )
    if "remote" in settings:
        check_remote(remote_config)
    return settings
