"""发布生成页：幂等写入、最小清理、手改保护。

生成物只落在 ``topics/_generated/``。清单记录的是「上次由本工具写出的字节」，
所以手改过的文件既不会被覆盖，也不会被当成垃圾删掉。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import TopicsError, is_redirected

GENERATED_DIRNAME = "_generated"
MANIFEST_FILENAME = ".topics-layer.json"
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class PublishResult:
    written: tuple[str, ...] = ()
    unchanged: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    dirty: tuple[str, ...] = ()


def _digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_name(name: object) -> bool:
    """Only bare filenames; a manifest entry may never point outside ``_generated``."""
    if not isinstance(name, str) or not name or name in {".", ".."}:
        return False
    if "/" in name or "\\" in name:
        return False
    if any(ord(char) < 32 for char in name):
        return False
    return Path(name).name == name


def _generated_dir(topics_root: Path) -> Path:
    generated = topics_root / GENERATED_DIRNAME
    if generated.is_symlink() or (
        hasattr(generated, "is_junction") and generated.is_junction()
    ):
        raise TopicsError("GENERATED_DIR_REDIRECTED", f"{generated} 是链接或 junction，拒绝写入")
    if generated.exists() and not generated.is_dir():
        raise TopicsError("GENERATED_DIR_INVALID", f"{generated} 不是目录，拒绝写入")
    return generated


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except (OSError, ValueError):
        return None


def read_manifest(path: Path) -> dict[str, str]:
    """Return ``{filename: sha256}``; a missing or broken manifest reads as empty."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict) or not isinstance(raw.get("files"), dict):
        return {}
    return {
        name: digest
        for name, digest in raw["files"].items()
        if _safe_name(name) and isinstance(digest, str)
    }


def atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` atomically (temp file in the same directory + replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".topics-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def require_owned(topics_root: Path, names: tuple[str, ...] | list[str]) -> None:
    """Refuse when existing generated targets are not owned by the manifest.

    Missing targets are allowed so legitimate first builds still work. No
    files are written; redirected or non-file manifests/targets are rejected.
    """
    generated = _generated_dir(topics_root)
    manifest_path = generated / MANIFEST_FILENAME
    if is_redirected(manifest_path):
        raise TopicsError("INDEX_CONFLICT", f"生成清单是链接或 junction，拒绝自动写入：{manifest_path.name}")
    if manifest_path.exists() and not manifest_path.is_file():
        raise TopicsError("INDEX_CONFLICT", f"生成清单不是普通文件，拒绝自动写入：{manifest_path.name}")
    recorded = read_manifest(manifest_path) if manifest_path.is_file() else {}
    for name in names:
        if not _safe_name(name):
            raise TopicsError("GENERATED_NAME_INVALID", f"生成文件名不合法：{name!r}")
        target = generated / name
        if is_redirected(target):
            raise TopicsError("INDEX_CONFLICT", f"生成目标是链接或 junction，拒绝自动写入：{name}")
        if not target.exists():
            continue
        if not target.is_file():
            raise TopicsError("INDEX_CONFLICT", f"生成目标不是普通文件，拒绝自动写入：{name}")
        expected = recorded.get(name)
        if expected is None:
            raise TopicsError("INDEX_CONFLICT", f"生成目标缺少清单归属记录，拒绝自动写入：{name}")
        current = _read_bytes(target)
        if current is None:
            raise TopicsError("INDEX_CONFLICT", f"生成目标不可读，拒绝自动写入：{name}")
        if _digest_bytes(current) != expected:
            raise TopicsError("INDEX_CONFLICT", f"生成目标与清单哈希不符，拒绝自动写入：{name}")


# 旧名保留：模块内仍在用，外部若引用了私有名也不至于断。
_atomic_write = atomic_write_text


def _manifest_text(files: dict[str, str]) -> str:
    body = {"schema_version": SCHEMA_VERSION, "files": dict(sorted(files.items()))}
    return json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def publish(
    topics_root: Path,
    rendered: dict[str, str],
    *,
    dry_run: bool = False,
    prune: bool = True,
) -> PublishResult:
    """Write rendered pages and drop pages this tool wrote that are no longer produced.

    ``prune=False`` keeps untouched entries, so ``--topic`` builds do not delete
    other topics' pages just because they were filtered out of this run.
    """
    generated = _generated_dir(topics_root)
    manifest_path = generated / MANIFEST_FILENAME
    recorded = read_manifest(manifest_path)

    written: list[str] = []
    unchanged: list[str] = []
    removed: list[str] = []
    dirty: list[str] = []
    files: dict[str, str] = {} if prune else dict(recorded)

    for name in sorted(rendered):
        if not _safe_name(name):
            raise TopicsError("GENERATED_NAME_INVALID", f"生成文件名不合法：{name!r}")
        text = rendered[name]
        expected = text.encode("utf-8")
        digest = _digest_bytes(expected)
        target = generated / name
        current = _read_bytes(target)
        if current is None:
            if target.exists():
                # 存在但读不出（例如 GBK 手改）：不猜，按 dirty 保留现场。
                dirty.append(name)
                if name in recorded:
                    files[name] = recorded[name]
                continue
        elif current == expected:
            unchanged.append(name)
            files[name] = digest
            continue
        elif recorded.get(name) != _digest_bytes(current):
            # 手改过：保留现场，也不把编辑后的哈希记成「我们的字节」。
            dirty.append(name)
            if name in recorded:
                files[name] = recorded[name]
            continue
        written.append(name)
        files[name] = digest
        if not dry_run:
            _atomic_write(target, text)

    for name in (sorted(recorded) if prune else ()):
        if name in rendered or not _safe_name(name):
            continue
        target = generated / name
        current = _read_bytes(target)
        if current is None:
            if target.exists():
                dirty.append(name)
                files[name] = recorded[name]
            continue
        if recorded[name] == _digest_bytes(current):
            removed.append(name)
            if not dry_run:
                target.unlink()
        else:
            # 手改过的旧页不删，并继续登记，保证下一轮仍然报 dirty。
            dirty.append(name)
            files[name] = recorded[name]

    if not dry_run:
        text = _manifest_text(files)
        expected = text.encode("utf-8")
        current = _read_bytes(manifest_path)
        if current != expected:
            _atomic_write(manifest_path, text)

    return PublishResult(
        written=tuple(written),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
        dirty=tuple(dirty),
    )
