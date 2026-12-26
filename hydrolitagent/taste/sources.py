"""Read-only discovery of cards referenced by a research topic."""

import os
import re
import sys
import tomllib
from pathlib import Path, PurePosixPath, PureWindowsPath

from hydrolitagent import _config
from hydrolitagent.topics import vault as topic_vault
from hydrolitagent.topics.config import (
    MAPPING_FILENAME,
    REFS_FILENAME,
    REGISTRY_FILENAME,
    REGISTRY_SCHEMA_VERSION,
    SLUG_PATTERN,
    TopicsError,
    is_redirected,
    load_mapping,
    load_refs,
)
from hydrolitagent.topics.scan import resolve_refs


_CARD_KEY = re.compile(r"[A-Za-z0-9_-]+")
_CARD_KINDS = {"card_brief.md": "brief", "card.md": "card"}


class OutsideVaultReference(ValueError):
    """A file reference uses a path outside the vault reference format."""


class SourceRedirectedError(ValueError):
    """The vault or selected topic configuration uses a filesystem redirect."""


def _has_redirect(path: Path, *, under: Path | None = None) -> bool:
    parts = path.relative_to(under).parts if under is not None else path.parts
    current = under if under is not None else Path(parts[0])
    if under is None:
        parts = parts[1:]
        if is_redirected(current):
            return True
    for part in parts:
        current /= part
        if is_redirected(current):
            return True
    return False


def _reject_redirect(path: Path, *, under: Path | None = None) -> None:
    if _has_redirect(path, under=under):
        raise SourceRedirectedError("source configuration or vault is redirected")


def _absolute_path(value: Path | str, *, base: Path | None = None) -> Path:
    try:
        path = Path(value).expanduser()
    except (RuntimeError, TypeError):
        raise ValueError("invalid vault directory") from None
    if base is not None:
        path = base / path
    return Path(os.path.abspath(path))


def configured_vault() -> Path:
    """Follow topics' precedence while checking lexical paths before resolve()."""
    project = _config.PROJECT_ROOT
    dotenv = {}
    if topic_vault.ENV not in os.environ:
        dotenv_path = project / ".env"
        _reject_redirect(dotenv_path)
        dotenv = _config.read_dotenv_values(dotenv_path)
    override = os.environ.get(topic_vault.ENV, dotenv.get(topic_vault.ENV))
    if override is not None:
        if not override.strip() or "\x00" in override:
            raise ValueError("invalid topic vault")
        return _absolute_path(override, base=project)

    _reject_redirect(topic_vault.preference())
    try:
        saved = topic_vault.saved_choice()
        if saved is not None:
            _reject_redirect(saved.root)
            if saved.obsidian:
                _reject_redirect(saved.root / ".obsidian", under=saved.root)
            saved.require(writing=False)
            return saved.root
    except TopicsError:
        raise ValueError("invalid topic vault preference") from None

    value = (
        os.environ.get(_config.LITERATURE_ROOT_ENV)
        or dotenv.get(_config.LITERATURE_ROOT_ENV)
        or os.environ.get(_config.ROOT_ENV)
        or dotenv.get(_config.ROOT_ENV)
    )
    if value:
        return _absolute_path(value, base=project)

    _reject_redirect(_config.DEFAULT_PATHS_CONFIG)
    section = _config.load_paths_config()
    value = section.get("root")
    if not value:
        return _config.DEFAULT_LITERATURE_ROOT
    if not isinstance(value, str):
        raise ValueError("literature root must be text")
    root = _absolute_path(value, base=project)
    _reject_redirect(root)
    if not root.is_relative_to(project) and section.get("external") is not True:
        raise ValueError("external literature root requires explicit configuration")
    return root


def _config_file(path: Path, root: Path) -> bool:
    _reject_redirect(path, under=root)
    if path.is_file():
        return True
    if path.exists():
        raise ValueError("topic configuration must be a file")
    return False


def _registered_folder(root: Path, topic: str) -> Path | None:
    # Keep the selected path lexical until each component has been checked.
    registry_path = root / "topics" / REGISTRY_FILENAME
    if not _config_file(registry_path, root):
        return None
    registry = tomllib.loads(registry_path.read_text(encoding="utf-8-sig"))
    version = registry.get("schema_version", REGISTRY_SCHEMA_VERSION)
    entries = registry.get("topics", [])
    if type(version) is not int or version != REGISTRY_SCHEMA_VERSION or not isinstance(entries, list):
        raise ValueError("invalid topic registry")

    folder = None
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("invalid topic registry entry")
        slug = entry.get("slug")
        location = entry.get("path")
        if not isinstance(slug, str) or not SLUG_PATTERN.fullmatch(slug.strip()):
            raise ValueError("invalid topic registry slug")
        if not isinstance(location, str) or not location.strip():
            raise ValueError("invalid topic registry path")
        if slug.strip() != topic:
            continue
        if folder is not None:
            raise ValueError("duplicate topic registration")
        relative = PurePosixPath(location.strip().replace("\\", "/"))
        if (
            relative.is_absolute()
            or not relative.parts
            or PureWindowsPath(relative).drive
            or any(part == ".." or ":" in part or "\x00" in part for part in relative.parts)
        ):
            raise ValueError("invalid topic registry path")
        folder = root.joinpath(*relative.parts)
    return folder


def _has_outside_ref(path: Path) -> bool:
    entries = tomllib.loads(path.read_text(encoding="utf-8-sig")).get("ref", [])
    if not isinstance(entries, list):
        return False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        if not isinstance(kind, str) or kind.strip() != "file":
            continue
        value = entry.get("value")
        if not isinstance(value, str):
            continue
        raw = value.strip().replace("\\", "/")
        relative = PurePosixPath(raw)
        if relative.is_absolute() or PureWindowsPath(raw).drive or "://" in raw or ".." in relative.parts:
            return True
    return False


def _topic_refs(root: Path, topic: str):
    registered = _registered_folder(root, topic)
    default_mapping = root / "topics" / topic / MAPPING_FILENAME
    implicit = _config_file(default_mapping, root)
    if registered is not None and implicit:
        raise ValueError("duplicate topic registration")
    mapping_path = default_mapping if registered is None else registered / MAPPING_FILENAME
    if not _config_file(mapping_path, root):
        raise ValueError("topic mapping is missing")
    mapping = load_mapping(mapping_path, expected_slug=topic)
    warnings = [{"code": item["code"]} for item in mapping.warnings]
    refs_path = mapping_path.with_name(REFS_FILENAME)
    if not _config_file(refs_path, root):
        return (), warnings + [{"code": "REFS_MISSING"}]
    try:
        refs, ref_warnings = load_refs(refs_path)
    except TopicsError as exc:
        if exc.code == "REF_INVALID" and _config_file(refs_path, root) and _has_outside_ref(refs_path):
            raise OutsideVaultReference("file reference points outside the vault") from None
        raise
    warnings.extend({"code": item["code"]} for item in ref_warnings)
    return refs, warnings


def _mac_card_names(parent: Path) -> dict[str, str | None]:
    """Index stored spellings once, without opening cards or walking their contents."""
    names: dict[str, str | None] = {}
    for name in os.listdir(parent):
        if _CARD_KEY.fullmatch(name):
            folded = name.lower()
            # Case-sensitive APFS can have distinct keys differing only in case.
            names[folded] = None if folded in names else name
    return names


def _card_folder_name(path: Path, requested: str) -> str:
    if os.name == "nt" and path.name == requested:
        # resolve() can preserve caller casing when a final-path handle is unavailable.
        try:
            from _winapi import GetLongPathName

            return Path(GetLongPathName(str(path))).name
        except (ImportError, OSError):
            pass
    return path.name


def discover(vault_root: Path | str, topic: str = "cs-conference-papers") -> dict:
    """Return local card candidates and discovery warnings for a topic."""
    if not isinstance(topic, str) or not SLUG_PATTERN.fullmatch(topic):
        raise ValueError("invalid topic identifier")
    try:
        root = _absolute_path(vault_root)
        _reject_redirect(root)
        if not root.is_dir():
            raise ValueError("invalid vault directory")
        refs, warnings = _topic_refs(root, topic)
    except (OSError, TopicsError, UnicodeError, tomllib.TOMLDecodeError):
        raise ValueError("could not read topic configuration") from None

    cards = {}
    mac_names = None
    fallback_keys = {}
    for ref in refs:
        if ref.kind != "file":
            continue
        relative = PurePosixPath(ref.value)
        if len(relative.parts) != 3:
            continue
        folder, key, filename = relative.parts
        kind = _CARD_KINDS.get(filename)
        if folder != "cards" or kind is None or not _CARD_KEY.fullmatch(key):
            continue
        if _has_redirect(root.joinpath(*relative.parts), under=root):
            warnings.append({"code": "CARD_REDIRECTED"})
            continue
        try:
            target, = resolve_refs(root, (ref,))
        except OSError:
            warnings.append({"code": "CARD_UNREADABLE"})
            continue
        if target.status != "ok":
            warnings.append({"code": "CARD_OUTSIDE" if target.status == "outside" else "CARD_MISSING"})
            continue
        if sys.platform == "darwin":
            # realpath on macOS can retain the spelling from the reference.
            if mac_names is None:
                try:
                    mac_names = _mac_card_names(target.path.parent.parent)
                except OSError:
                    # A known path can be searchable even if listing its parent is denied.
                    mac_names = {}
                    warnings.append({"code": "CARD_NAMES_UNAVAILABLE"})
            if mac_names:
                key = mac_names.get(key.lower()) or key
            else:
                try:
                    info = target.path.parent.stat()
                except OSError:
                    warnings.append({"code": "CARD_UNREADABLE"})
                    continue
                key = fallback_keys.setdefault((info.st_dev, info.st_ino), key)
        else:
            key = _card_folder_name(target.path.parent, key)
        if kind == "card" or key not in cards:
            cards[key] = kind

    candidates = [{"key": key, "kind": cards[key]} for key in sorted(cards)]
    return {"candidates": candidates, "warnings": warnings}
