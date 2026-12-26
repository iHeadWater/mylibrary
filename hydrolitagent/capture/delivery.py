"""Optional single-note delivery. Never change sharing or mirror a vault."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from ..topics.config import TopicsError


def _rclone(*args: str) -> bytes:
    try:
        return subprocess.run(
            ["rclone", "--retries", "1", "--low-level-retries", "2", *args],
            timeout=60, check=True, capture_output=True, stdin=subprocess.DEVNULL,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise TopicsError("REMOTE_UNAVAILABLE", "远端未核实，本地笔记仍可阅读",
                          sync="unverified") from exc


def deliver(note: Path, *, dry_run: bool) -> dict:
    remote = os.getenv("HYDROLITAGENT_CAPTURE_REMOTE", "").rstrip("/")
    if not re.fullmatch(r"[\w][\w.-]*:[^:\r\n]+", remote) or ".." in remote.split(":")[1].split("/"):
        raise TopicsError("REMOTE_DISABLED", "请在宿主配置独立的 rclone 目标子目录")
    if dry_run:
        return dict(status="preview", sync="unverified")
    target = f"{remote}/{note.name}"
    _rclone("copyto", "--ignore-existing", str(note), target)
    original = note.read_bytes()
    actual = _rclone("cat", "--count", str(len(original) + 1), target)
    if actual != original or note.read_bytes() != original:
        raise TopicsError("REMOTE_CONFLICT", "笔记内容不一致，未覆盖远端文件", sync="conflict")
    report = dict(status="delivered", sync="verified")
    if os.getenv("HYDROLITAGENT_CAPTURE_DRIVE_LINK") == "1":
        # Only when the operator has identified this backend as Google Drive.
        # 'rclone link' would change sharing permissions and must not be used.
        try:
            info = json.loads(_rclone("lsjson", "--stat", target))
            file_id = info.get("ID") if isinstance(info, dict) else None
            if isinstance(file_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", file_id):
                report["link"] = f"https://drive.google.com/file/d/{file_id}/view"
        except (TopicsError, ValueError):
            pass  # The copy was verified. Reading in chat remains available.
    return report
