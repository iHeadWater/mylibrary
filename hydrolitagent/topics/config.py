"""主题目录的配置解析。

主题是人工层：一个目录 = 一个主题，``index.md`` 是入口，``mapping.toml`` 是
主题 ↔ 论文主题页 / 视频笔记的人工映射，``refs.toml`` 是 ``topics add`` 维护的
素材引用，``materials/`` 里是本主题自有的文件。

主题默认放在 ``topics/<slug>/``；放在 vault 其他目录的主题登记在
``topics/_registry.toml``。这里只负责把文件读成结构，不碰 ``themes/``、
``reading/``、``cards/`` 下的任何生成物。
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath, PureWindowsPath

from hydrolitagent._config import resolve_literature_root

THEME_PATTERN = re.compile(r"TH-[A-Za-z0-9-]+")
SLUG_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")

MAPPING_FILENAME = "mapping.toml"
INDEX_FILENAME = "index.md"
REFS_FILENAME = "refs.toml"
REGISTRY_FILENAME = "_registry.toml"
MATERIALS_DIRNAME = "materials"

REGISTRY_SCHEMA_VERSION = 1

KNOWN_KEYS = frozenset({"topic", "title", "themes", "videos", "subtopics"})
KNOWN_SUBTOPIC_KEYS = frozenset({"title", "videos"})
KNOWN_REF_KEYS = frozenset({"kind", "value", "title", "sub"})
KNOWN_REGISTRY_KEYS = frozenset({"schema_version", "topics"})
KNOWN_REGISTRY_TOPIC_KEYS = frozenset({"slug", "path"})
REF_KINDS = frozenset({"file", "link", "video"})


class TopicsError(RuntimeError):
    """Stable error codes so callers can branch without parsing messages."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code = code
        self.details = details


@dataclass(frozen=True)
class SubTopic:
    slug: str
    title: str
    videos: tuple[str, ...]


@dataclass(frozen=True)
class Ref:
    """``refs.toml`` 的一条素材引用。"""

    kind: str  # file | link | video
    value: str
    title: str = ""
    sub: str = ""


@dataclass(frozen=True)
class RegisteredTopic:
    """登记在 ``_registry.toml`` 里的主题（不在 ``topics/<slug>/``）。"""

    slug: str
    path: Path
    path_text: str


@dataclass(frozen=True)
class TopicMapping:
    slug: str
    title: str
    themes: tuple[str, ...]
    videos: tuple[str, ...]
    subtopics: tuple[SubTopic, ...]
    path: Path
    warnings: tuple[dict, ...]
    registered: bool = False


def resolve_topics_root(literature_root: Path | None = None) -> Path:
    """``<产物根>/topics``。CLI 传入已选择的主题库；未传参时保留旧的文献根行为。"""
    base = Path(literature_root) if literature_root is not None else resolve_literature_root()
    return base / "topics"


def is_redirected(path: Path) -> bool:
    """True for symlinks and Windows junctions (``is_symlink`` misses junctions)."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        return bool(is_junction and is_junction())
    except OSError:
        return True


def _warn(code: str, message: str, **details) -> dict:
    return {"code": code, "message": message, **details}


def _require_text(table: dict, name: str, *, code: str) -> str:
    value = table.get(name)
    if not isinstance(value, str) or not value.strip():
        raise TopicsError(code, f"{name} 必须是非空字符串")
    return value.strip()


def _text_list(table: dict, name: str, *, item_code: str) -> tuple[str, ...]:
    value = table.get(name, [])
    if not isinstance(value, list):
        raise TopicsError(item_code, f"{name} 必须是字符串数组")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise TopicsError(item_code, f"{name} 含空值或非字符串")
        items.append(item.strip())
    return tuple(items)


def _dedupe(values: tuple[str, ...], name: str, warnings: list[dict]) -> tuple[str, ...]:
    seen: set[str] = set()
    kept: list[str] = []
    for value in values:
        if value in seen:
            warnings.append(_warn("DUPLICATE_VIDEO", f"{name} 重复引用：{value}"))
            continue
        seen.add(value)
        kept.append(value)
    return tuple(kept)


def _check_themes(themes: tuple[str, ...]) -> tuple[str, ...]:
    for theme in themes:
        if not THEME_PATTERN.fullmatch(theme):
            raise TopicsError("MAPPING_THEME_INVALID", f"主题编号不合法：{theme}")
    return themes


def _load_subtopics(raw, warnings: list[dict]) -> tuple[SubTopic, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise TopicsError("MAPPING_SUBTOPIC_INVALID", "subtopics 必须是表")
    result: list[SubTopic] = []
    for slug, value in raw.items():
        if not SLUG_PATTERN.fullmatch(slug):
            raise TopicsError("MAPPING_SUBTOPIC_INVALID", f"子题标识不合法：{slug}")
        if not isinstance(value, dict):
            raise TopicsError("MAPPING_SUBTOPIC_INVALID", f"子题 {slug} 必须是表")
        for key in value:
            if key not in KNOWN_SUBTOPIC_KEYS:
                warnings.append(_warn("UNKNOWN_FIELD", f"子题 {slug} 的未知字段：{key}"))
        title = _require_text(value, "title", code="MAPPING_SUBTOPIC_INVALID")
        videos = _dedupe(
            _text_list(value, "videos", item_code="MAPPING_VIDEO_INVALID"),
            f"子题 {slug}",
            warnings,
        )
        result.append(SubTopic(slug=slug, title=title, videos=videos))
    return tuple(result)


def load_mapping(
    path: Path,
    *,
    enforce_dir_name: bool = True,
    expected_slug: str | None = None,
) -> TopicMapping:
    """Read one ``mapping.toml``; raise ``TopicsError`` on anything unusable.

    默认位置（``topics/<slug>/``）要求 ``topic`` 与目录名一致；登记主题的目录名
    可以是任意名字，只要求与登记 slug 一致（``expected_slug``）。
    """
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        raise TopicsError("MAPPING_UNREADABLE", f"读取失败：{path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise TopicsError("MAPPING_TOML_INVALID", f"TOML 解析失败：{path}") from exc

    if not isinstance(raw, dict):
        raise TopicsError("MAPPING_TOML_INVALID", "顶层必须是表")

    warnings: list[dict] = []
    for key in raw:
        if key not in KNOWN_KEYS:
            warnings.append(_warn("UNKNOWN_FIELD", f"未知字段：{key}"))

    slug = _require_text(raw, "topic", code="MAPPING_FIELD_MISSING")
    if expected_slug is not None:
        if slug != expected_slug:
            raise TopicsError(
                "MAPPING_TOPIC_MISMATCH",
                f"topic={slug} 与登记 slug {expected_slug} 不一致",
            )
    elif enforce_dir_name and slug != path.parent.name:
        raise TopicsError(
            "MAPPING_TOPIC_MISMATCH",
            f"topic={slug} 与目录名 {path.parent.name} 不一致",
        )
    title = _require_text(raw, "title", code="MAPPING_FIELD_MISSING")
    themes = _check_themes(_text_list(raw, "themes", item_code="MAPPING_THEME_INVALID"))
    videos = _dedupe(
        _text_list(raw, "videos", item_code="MAPPING_VIDEO_INVALID"), "videos", warnings
    )
    subtopics = _load_subtopics(raw.get("subtopics"), warnings)

    return TopicMapping(
        slug=slug,
        title=title,
        themes=themes,
        videos=videos,
        subtopics=subtopics,
        path=path,
        warnings=tuple(warnings),
    )


def load_all_mappings(
    topics_root: Path,
    *,
    vault_root: Path | None = None,
) -> tuple[tuple[TopicMapping, ...], tuple[dict, ...]]:
    """Scan ``topics/*/`` plus topics registered in ``_registry.toml``.

    ``index.md`` marks a topic; ``mapping.toml`` describes it. A directory with
    either one alone is reported, never guessed at. Registered topics may live
    anywhere inside the vault and are allowed to have a folder name that differs
    from their slug.
    """
    mappings: list[TopicMapping] = []
    warnings: list[dict] = []
    seen: set[str] = set()

    if topics_root.is_dir():
        for folder in sorted(topics_root.iterdir(), key=lambda item: item.name):
            if not folder.is_dir() or folder.name.startswith((".", "_")):
                continue
            if is_redirected(folder):
                warnings.append(
                    _warn(
                        "TOPIC_DIR_REDIRECTED",
                        "主题目录是链接或 junction，已跳过",
                        topic=folder.name,
                    )
                )
                continue
            index = folder / INDEX_FILENAME
            mapping_path = folder / MAPPING_FILENAME
            if not mapping_path.is_file():
                if index.is_file():
                    warnings.append(
                        _warn("MAPPING_MISSING", "有主题入口但缺 mapping.toml", topic=folder.name)
                    )
                continue
            try:
                mapping = load_mapping(mapping_path)
            except TopicsError as exc:
                warnings.append(
                    _warn(exc.code, str(exc), topic=folder.name)
                )
                continue
            if mapping.slug in seen:
                warnings.append(
                    _warn("TOPIC_DUPLICATE_SLUG", f"主题 {mapping.slug} 重复", topic=mapping.slug)
                )
                continue
            if not index.is_file():
                warnings.append(
                    _warn("TOPIC_INDEX_MISSING", "有 mapping.toml 但缺 index.md", topic=folder.name)
                )
            seen.add(mapping.slug)
            mappings.append(mapping)

    if vault_root is not None:
        registered, registry_warnings = load_registry(topics_root, vault_root)
        warnings.extend(registry_warnings)
        for entry in registered:
            if entry.slug in seen:
                warnings.append(
                    _warn(
                        "TOPIC_DUPLICATE_SLUG",
                        f"主题 {entry.slug} 既在 topics/ 下又被注册表登记",
                        topic=entry.slug,
                    )
                )
                continue
            mapping_path = entry.path / MAPPING_FILENAME
            if not mapping_path.is_file():
                warnings.append(
                    _warn("MAPPING_MISSING", f"登记主题缺 mapping.toml：{entry.path_text}", topic=entry.slug)
                )
                continue
            try:
                mapping = load_mapping(
                    mapping_path, enforce_dir_name=False, expected_slug=entry.slug
                )
            except TopicsError as exc:
                warnings.append(_warn(exc.code, str(exc), topic=entry.slug))
                continue
            mapping = replace(mapping, registered=True)
            if not (entry.path / INDEX_FILENAME).is_file():
                warnings.append(
                    _warn("TOPIC_INDEX_MISSING", "有 mapping.toml 但缺 index.md", topic=entry.slug)
                )
            seen.add(entry.slug)
            mappings.append(mapping)

    mappings.sort(key=lambda mapping: mapping.slug)
    return tuple(mappings), tuple(warnings)


# ---------------------------------------------------------------- 注册表
def resolve_in_vault(vault_root: Path, text: str, *, code: str, label: str) -> Path:
    """把 vault 相对路径解析成绝对路径；绝对路径、URL、越界一律报错。"""
    raw = text.strip().replace("\\", "/")
    if not raw:
        raise TopicsError(code, f"{label} 不能为空")
    if "://" in raw or PureWindowsPath(raw).drive:
        raise TopicsError(code, f"{label} 必须是 vault 相对路径：{text}")
    candidate = Path(raw)
    if candidate.is_absolute():
        raise TopicsError(code, f"{label} 必须是 vault 相对路径：{text}")
    root = Path(vault_root).expanduser().resolve()
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root):
        raise TopicsError(code, f"{label} 越出 vault：{text}")
    return resolved


def load_registry(
    topics_root: Path, vault_root: Path, *, include_missing: bool = False
) -> tuple[tuple[RegisteredTopic, ...], tuple[dict, ...]]:
    """Read ``topics/_registry.toml``; missing file means no registered topics.

    ``include_missing=True`` keeps entries whose directory does not exist yet so a
    rewrite (``topics new``) does not silently drop them.
    """
    path = Path(topics_root) / REGISTRY_FILENAME
    if not path.is_file():
        return (), ()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        raise TopicsError("REGISTRY_UNREADABLE", f"读取失败：{path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise TopicsError("REGISTRY_TOML_INVALID", f"TOML 解析失败：{path}") from exc

    if not isinstance(raw, dict):
        raise TopicsError("REGISTRY_TOML_INVALID", "顶层必须是表")
    warnings: list[dict] = []
    for key in raw:
        if key not in KNOWN_REGISTRY_KEYS:
            warnings.append(_warn("UNKNOWN_FIELD", f"注册表未知字段：{key}"))

    version = raw.get("schema_version", REGISTRY_SCHEMA_VERSION)
    if version != REGISTRY_SCHEMA_VERSION:
        raise TopicsError(
            "REGISTRY_VERSION_UNSUPPORTED", f"不支持的 schema_version：{version!r}"
        )

    items = raw.get("topics", [])
    if not isinstance(items, list):
        raise TopicsError("REGISTRY_ENTRY_INVALID", "topics 必须是数组")

    root = Path(vault_root).expanduser().resolve()
    registered: list[RegisteredTopic] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise TopicsError("REGISTRY_ENTRY_INVALID", "topics 的每一项必须是表")
        for key in item:
            if key not in KNOWN_REGISTRY_TOPIC_KEYS:
                warnings.append(_warn("UNKNOWN_FIELD", f"注册项未知字段：{key}"))
        slug = _require_text(item, "slug", code="REGISTRY_ENTRY_INVALID")
        if not SLUG_PATTERN.fullmatch(slug):
            raise TopicsError("REGISTRY_ENTRY_INVALID", f"主题标识不合法：{slug}")
        text = _require_text(item, "path", code="REGISTRY_ENTRY_INVALID")
        target = resolve_in_vault(
            root, text, code="REGISTRY_PATH_OUTSIDE", label="登记路径"
        )
        if slug in seen:
            warnings.append(_warn("REGISTRY_DUPLICATE_SLUG", f"重复登记：{slug}", topic=slug))
            continue
        if not target.is_dir():
            warnings.append(
                _warn("REGISTRY_PATH_MISSING", f"登记目录不存在：{text}", topic=slug)
            )
            if not include_missing:
                continue
        seen.add(slug)
        registered.append(
            RegisteredTopic(slug=slug, path=target, path_text=target.relative_to(root).as_posix())
        )
    return tuple(registered), tuple(warnings)


def render_registry(entries: tuple[RegisteredTopic, ...] | list[RegisteredTopic]) -> str:
    """Canonical ``_registry.toml`` text."""
    lines = [
        "# 主题注册表：登记不在 topics/<slug>/ 下的主题。",
        "",
        f"schema_version = {REGISTRY_SCHEMA_VERSION}",
    ]
    for entry in sorted(entries, key=lambda item: item.slug):
        lines.extend(
            [
                "",
                "[[topics]]",
                f"slug = {toml_string(entry.slug)}",
                f"path = {toml_string(entry.path_text)}",
            ]
        )
    return "\n".join(lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------- 素材引用
def _load_ref(table: dict, warnings: list[dict]) -> Ref:
    for key in table:
        if key not in KNOWN_REF_KEYS:
            warnings.append(_warn("UNKNOWN_FIELD", f"引用未知字段：{key}"))
    kind = _require_text(table, "kind", code="REF_INVALID")
    if kind not in REF_KINDS:
        raise TopicsError("REF_INVALID", f"kind 必须是 file/link/video：{kind}")
    value = _require_text(table, "value", code="REF_INVALID")
    title = table.get("title", "")
    sub = table.get("sub", "")
    if not isinstance(title, str) or not isinstance(sub, str):
        raise TopicsError("REF_INVALID", "title / sub 必须是字符串")

    if kind == "file":
        value = value.replace("\\", "/")
        if value.startswith("/") or "://" in value or PureWindowsPath(value).drive:
            raise TopicsError("REF_INVALID", f"file 引用必须是 vault 相对路径：{value}")
        if ".." in PurePosixPath(value).parts:
            raise TopicsError("REF_INVALID", f"file 引用不能包含 ..：{value}")
    elif kind == "link":
        if not value.startswith(("http://", "https://")):
            raise TopicsError("REF_INVALID", f"link 必须是 http(s) URL：{value}")
    return Ref(kind=kind, value=value, title=title.strip(), sub=sub.strip())


def load_refs(path: Path) -> tuple[tuple[Ref, ...], tuple[dict, ...]]:
    """Read ``refs.toml``; a missing file means no references."""
    if is_redirected(path):
        raise TopicsError("TOPIC_PATH_OUTSIDE", f"拒绝读取重定向的引用文件：{path.name}")
    if not path.is_file():
        return (), ()
    try:
        return parse_refs(path.read_text(encoding="utf-8-sig"), path=path)
    except (OSError, UnicodeDecodeError) as exc:
        raise TopicsError("REFS_UNREADABLE", f"读取失败：{path}") from exc


def parse_refs(text: str, *, path: Path) -> tuple[tuple[Ref, ...], tuple[dict, ...]]:
    """Check a proposed refs edit before replacing the original file."""
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise TopicsError("REFS_TOML_INVALID", f"TOML 解析失败：{path}") from exc

    if not isinstance(raw, dict):
        raise TopicsError("REFS_TOML_INVALID", "顶层必须是表")
    warnings: list[dict] = []
    for key in raw:
        if key != "ref":
            warnings.append(_warn("UNKNOWN_FIELD", f"引用文件未知字段：{key}"))

    items = raw.get("ref", [])
    if not isinstance(items, list):
        raise TopicsError("REFS_TOML_INVALID", "ref 必须是数组")

    refs: list[Ref] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        if not isinstance(item, dict):
            raise TopicsError("REF_INVALID", "ref 的每一项必须是表")
        ref = _load_ref(item, warnings)
        key = (ref.kind, ref.value)
        if key in seen:
            warnings.append(_warn("DUPLICATE_REF", f"重复引用：{ref.value}"))
            continue
        seen.add(key)
        refs.append(ref)
    return tuple(refs), tuple(warnings)


def topic_video_ids(
    mapping: TopicMapping, refs: Iterable[Ref] = ()
) -> tuple[str, ...]:
    """Stable registered video union: mapping, subtopics, then video refs.

    Raw ``kind=link`` URL collections are discovery-only and never count as
    official registration, official reading membership or unfiled ownership.
    """
    seen: set[str] = set()
    ordered: list[str] = []

    def add(values: Iterable[str]) -> None:
        for value in values:
            if value and value not in seen:
                seen.add(value)
                ordered.append(value)

    add(mapping.videos)
    for sub in mapping.subtopics:
        add(sub.videos)
    add(ref.value for ref in refs if ref.kind == "video")
    return tuple(ordered)


def toml_string(value: str) -> str:
    """JSON string syntax is a valid TOML basic string for our payloads."""
    return json.dumps(value, ensure_ascii=False)


def render_refs(refs: tuple[Ref, ...] | list[Ref]) -> str:
    """Canonical ``refs.toml`` text (comments are not preserved)."""
    lines = ["# 由 topics add 维护；可手改，下次写入会规范化。"]
    for ref in refs:
        lines.extend(
            [
                "",
                "[[ref]]",
                f"kind = {toml_string(ref.kind)}",
                f"value = {toml_string(ref.value)}",
            ]
        )
        if ref.title:
            lines.append(f"title = {toml_string(ref.title)}")
        if ref.sub:
            lines.append(f"sub = {toml_string(ref.sub)}")
    return "\n".join(lines).rstrip("\n") + "\n"
