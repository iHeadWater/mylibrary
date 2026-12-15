"""Rough cards -> candidates -> per-paper focused reading -> revised candidates.

The live pipeline reads prepared Markdown: every source PDF is converted once by
the configured ``PaperConverter``, and a focused reading is accepted only when
``domain.grounding`` verifies its quotes and canaries against that conversion.
Model prose remains opaque output; only the process contract is enforced.

Each model result is durably saved before rendering; reruns resume immutable
steps. Historical PDF-reading batches are read as static fixtures and migrated
into the pool; they are never regenerated.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from hydrolitagent.cards.evidence_packages import EvidencePackageError, load_evidence_manifest
from hydrolitagent.cards.pdf_delivery import PdfDeliveryError, prepare_pdf_delivery
from hydrolitagent.cards.pdf_gate import PdfGateError
from hydrolitagent.cards.publication import atomic_text, text_hash, validate_saved_package
from hydrolitagent.cards.tasks import PipelineRunLock, TaskStoreError
from hydrolitagent.cards.zotero import ZoteroApiError

PROTOCOL = "unified-theme-pool-v1"
# Assets the historical PDF-reading batch used. Kept so legacy batches can be
# replayed and decoded; the live pipeline does not read them.
LEGACY_ASSETS = ("discovery.md", "discovery.schema.json", "focused-reading.md",
          "focused-reading.schema.json", "refinement.md", "refinement.schema.json")
ASSETS = LEGACY_ASSETS + ("pool-discovery.md", "pool-discovery.schema.json")
# Assets the Markdown-first pipeline actually uses. The focused reading prompt
# and schema differ from v1: the model reads paper.md and must return a reading
# receipt, so the output can be grounded instead of trusted.
READING_ASSETS = ("focused-reading-markdown.md", "focused-reading-markdown.schema.json")
# The v1 assets stay in the binding even though the live pipeline no longer reads
# them: a legacy batch's recorded asset hashes are compared against this set, so
# dropping them would make every migrated pool look stale. They are not used to
# generate anything.
PIPELINE_ASSETS = (*ASSETS, *READING_ASSETS)
SOURCE_FIELDS = ("evidence_id", "group_id", "parent_key", "attachment_key", "pdf_sha256")


class ThemeError(RuntimeError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details


# --- Runner seam ----------------------------------------------------------------------
# The live theme workflow receives a ``composition.MarkdownPipeline`` (converter,
# paper store, runner, options). It never names a provider: the runner id is
# configuration, and the registry decides how to build it.


def _default_pipeline(config):
    """Build the configured Markdown pipeline through the composition root."""

    from hydrolitagent.cards.composition import build_theme_pipeline
    return build_theme_pipeline(config)


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _digest(value):
    return text_hash(_json(value))


def _nonempty(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ThemeError("THEME_OUTPUT_EMPTY", f"{label} 为空或不是文本；原始输出保留")
    return value  # Never normalize headings, labels, tables, or prose.


def _safe_path(root, *parts):
    target = root.joinpath(*parts)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ThemeError("THEME_PATH_OUTSIDE_ROOT", "输出路径指向配置目录之外，未写入")
    # Do not publish through symbolic links or Windows junctions.
    current = target
    while current != root:
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise ThemeError("THEME_PATH_REDIRECTED", "输出路径包含重定向，未覆盖")
        current = current.parent
    return target


def _publish(path, content):
    """Atomic no-clobber publication, including interrupted partial bundles."""
    expected = content.encode("utf-8")
    def matches_existing():
        # Git autocrlf may change physical line endings on another Windows checkout.
        # Treat that as transport normalization, never as permission to rewrite prose.
        normalized = content.replace("\r\n", "\n").replace("\r", "\n")
        return not path.is_symlink() and path.read_text(encoding="utf-8") == normalized
    if path.exists():
        if not matches_existing():
            raise ThemeError("THEME_FILE_CONFLICT", "文件已存在且与保存记录不同；保留修改，不重跑或覆盖", path=str(path))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".theme-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(expected)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(name, path)  # Unlike replace(), cannot overwrite a concurrently created file.
        except FileExistsError:
            if not matches_existing():
                raise ThemeError("THEME_FILE_CONFLICT", "文件在保存期间发生变化，未覆盖", path=str(path))
        except OSError:
            # Some filesystems reject hard links outright: Google Drive's Windows
            # virtual drive returns WinError 1. The run lock already excludes a
            # concurrent writer here, so an atomic replace keeps the same
            # no-overwrite outcome while letting the pipeline run on that vault.
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _file_sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


CARD_SELECTION = re.compile(r"(EV-[A-Z0-9]{8})(?:@(v[1-9][0-9]*))?\Z")


def _parse_selection(selected):
    """``["EV-ABCD1234", "EV-EFGH5678@v2"]`` → ``[(card_id, version_id | None)]``.

    A reference without a version means "the current version of that card"; the
    version is never guessed from the drafts, because that is how two runs of one
    paper silently pick different inputs.
    """

    if not isinstance(selected, (list, tuple)):
        raise ThemeError("THEME_SELECTION_INVALID", "卡片选择必须是列表", selection=type(selected).__name__)
    parsed, seen = [], set()
    for raw in selected:
        text = str(raw).strip()
        match = CARD_SELECTION.fullmatch(text)
        if match is None:
            raise ThemeError("THEME_SELECTION_INVALID",
                             "卡片选择形如 EV-ABCD1234 或 EV-ABCD1234@v1", selection=text)
        card_id, version_id = match.group(1), match.group(2)
        if card_id in seen:
            raise ThemeError("THEME_SELECTION_INVALID", "同一张卡被选了两次", card_id=card_id)
        seen.add(card_id)
        parsed.append((card_id, version_id))
    if not parsed:
        raise ThemeError("THEME_SELECTION_INVALID", "至少要选一张卡")
    return parsed


def _selected_sources(config, selected, literature_root=None):
    """Only the drafts behind the chosen card versions; nothing is scanned in.

    The selection replaces the ambiguity rule: when one paper has several valid
    drafts, the saved card version names which one, so the run does not have to
    refuse (``THEME_DUPLICATE_SOURCE``) or guess.
    """

    from hydrolitagent.cards.application.card_version import load_card_version
    from hydrolitagent.cards.application.draft_sources import newest_validation, scan_drafts
    from hydrolitagent.cards.domain.errors import CardGenerationError

    root = (Path(literature_root).expanduser().resolve()
            if literature_root is not None else Path(config.paths.literature_root))
    scan = scan_drafts(config, literature_root)
    by_draft = {}
    for item in scan.items:
        # The scanned ``record`` is the pool's source record; the draft fingerprint
        # lives in the validation record the saved card version was built from.
        validation, _ = newest_validation(item.directory)
        digest = (validation or {}).get("draft_sha256")
        if isinstance(digest, str):
            by_draft[(item.evidence_id, digest)] = item
    result = {}
    for card_id, version_id in _parse_selection(selected):
        try:
            version = load_card_version(root, card_id, version_id)
        except CardGenerationError as exc:
            raise ThemeError(exc.code, str(exc), card_id=card_id, version_id=version_id) from exc
        manifest = version.get("manifest") or {}
        item = by_draft.get((card_id, manifest.get("draft_sha256")))
        if item is None:
            raise ThemeError("THEME_SELECTION_NOT_VALIDATED",
                             "选中的卡片版本找不到当前合格的草稿；草稿可能已改动或校验已失效",
                             card_id=card_id, version_id=version["version_id"])
        result[card_id] = {
            "kind": "draft",
            "pack": _safe_path(config.paths.evidence_packs_dir, "draft-readings", item.evidence_id),
            "card": item.card,
            "record": item.record,
            "directory": item.directory,
            "literature_root": scan.root,
            "pdf_size_bytes": item.pdf_size_bytes,
            "converter": (item.converter_id, item.converter_version),
            "card_version": f"{card_id}@{version['version_id']}",
        }
    return result, dict(scan.rejected)


def _collect_sources(config, literature_root=None, selected=None):
    """Return ``(sources, report_fields)`` for one theme run.

    ``selected`` (card references) switches the run from "scan every valid draft"
    to "exactly these cards"; everything downstream is the same.

    Two kinds of sources share one evidence identity: validated single-paper
    drafts and legacy rough evidence packs. A pack wins when both describe the
    same paper, so an old batch keeps its behaviour.

    A draft's focused readings are written under
    ``<evidence_packs_dir>/draft-readings/<evidence_id>/``: the theme pool's
    reading references are relative to that root, and the pool's immutable
    revision rules stay unchanged.
    """

    from hydrolitagent.cards.application.draft_sources import scan_drafts

    if selected is not None:
        chosen, rejected = _selected_sources(config, selected, literature_root)
        report_fields = {
            "sources_by_kind": {"evidence_pack": 0, "draft": len(chosen)},
            "source_ids": list(chosen),
            "duplicate_sources": [],
            "rejected_drafts": rejected,
            "selected_cards": [source["card_version"] for source in chosen.values()],
        }
        return chosen, report_fields

    result = {}
    root = config.paths.evidence_packs_dir
    for manifest_path in sorted(root.glob("*/manifest.json")):
        manifest = load_evidence_manifest(manifest_path)
        if manifest["group_id"] != config.zotero.group_id or manifest["card_status"] != "ROUGH":
            continue
        pack = _safe_path(root, manifest_path.parent.name)
        manifest = validate_saved_package(pack)
        eid = manifest["evidence_id"]
        if not re.fullmatch(r"EV-[A-Z0-9]{8}", eid) or eid != "EV-" + manifest["parent_key"]:
            raise ThemeError("THEME_SOURCE_ID_INVALID", "证据包标识与父条目不一致")
        if eid in result:
            raise ThemeError("THEME_DUPLICATE_SOURCE", "同一篇文献存在多个证据包；不重复读取", evidence_id=eid)
        card = (pack / "card.md").read_text(encoding="utf-8")
        result[eid] = {"kind": "evidence_pack", "pack": pack, "card": card, "record": {
            **{k: manifest[k] for k in SOURCE_FIELDS}, "card_sha256": text_hash(card),
            "package_directory": pack.name}}
    pack_count = len(result)
    pack_ids = set(result)
    scan = scan_drafts(config, literature_root)
    duplicates: list[dict] = []
    by_id: dict[str, Any] = {}
    pack_seen: set[str] = set()
    for item in scan.items:
        if item.evidence_id in pack_ids:
            # A pack owns the identity; the drafts are recorded, never fatal.
            if item.evidence_id not in pack_seen:
                pack_seen.add(item.evidence_id)
                duplicates.append({"evidence_id": item.evidence_id,
                                   "code": "DUPLICATE_SOURCE_PREFERRED_PACK"})
            continue
        previous = by_id.get(item.evidence_id)
        if previous is None:
            by_id[item.evidence_id] = item
            continue
        winner, loser = _prefer_draft(previous, item)
        by_id[item.evidence_id] = winner
        duplicates.append({"evidence_id": item.evidence_id,
                           "code": "DUPLICATE_SOURCE_SUPERSEDED",
                           "kept": winner.directory.name,
                           "dropped": loser.directory.name})
    for evidence_id, item in by_id.items():
        result[evidence_id] = {
            "kind": "draft",
            "pack": _safe_path(root, "draft-readings", evidence_id),
            "card": item.card,
            "record": item.record,
            "directory": item.directory,
            "literature_root": scan.root,
            "pdf_size_bytes": item.pdf_size_bytes,
            "converter": (item.converter_id, item.converter_version),
        }
    report_fields = {
        "sources_by_kind": {"evidence_pack": pack_count, "draft": len(result) - pack_count},
        "source_ids": list(result),
        "duplicate_sources": duplicates,
        "rejected_drafts": dict(scan.rejected),
    }
    return result, report_fields


def _validation_moment(value: Any) -> datetime | None:
    """A timezone-aware instant, or ``None`` when the stamp is unusable."""

    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _prefer_draft(first: Any, second: Any) -> tuple[Any, Any]:
    """Order two drafts of the same paper, newest validation first.

    Regenerating a card leaves the previous draft in place, and both stay
    valid against their own validation records. Picking the newer one is
    deterministic, so the run continues and the choice is reported. Two drafts
    validated at the same instant, or without a usable timestamp, remain
    genuinely ambiguous and still stop the run.
    """

    left, right = _validation_moment(first.validated_at), _validation_moment(second.validated_at)
    if left is None or right is None or left == right:
        raise ThemeError("THEME_DUPLICATE_SOURCE",
                         "同一篇文献存在多个已验证草稿且无法确定先后；请人工选择",
                         evidence_id=first.evidence_id)
    return (first, second) if left > right else (second, first)


def _sources(config, literature_root=None):
    return _collect_sources(config, literature_root)[0]


def _assert_sources(sources, config=None):
    from hydrolitagent.cards.application.draft_sources import inspect_draft

    for source in sources.values():
        if source.get("kind") == "draft":
            fresh, _ = inspect_draft(source["directory"], literature_root=source["literature_root"],
                                     group_id=config.zotero.group_id)
            if fresh is None or fresh.record != source["record"] or fresh.card != source["card"]:
                raise ThemeError("THEME_INPUT_CHANGED", "运行过程中草稿来源改变；不混用新旧结果")
            continue
        manifest = validate_saved_package(source["pack"])
        if manifest is None or any(manifest[k] != source["record"][k] for k in SOURCE_FIELDS):
            raise ThemeError("THEME_INPUT_CHANGED", "运行过程中证据包来源改变；不混用新旧结果")
        if text_hash((source["pack"] / "card.md").read_text(encoding="utf-8")) != source["record"]["card_sha256"]:
            raise ThemeError("THEME_INPUT_CHANGED", "运行过程中粗卡改变；不混用新旧结果")


def _discovery(output, sources):
    _nonempty(output.get("problem_clusters_markdown"), "问题簇说明")
    raw = output.get("themes")
    if not isinstance(raw, list):
        raise ThemeError("THEME_ROUTE_INVALID", "缺少可读取的候选主题清单")
    themes = []
    seen = set()
    for theme in raw:
        if not isinstance(theme, dict):
            raise ThemeError("THEME_ROUTE_INVALID", "候选主题路由不是对象")
        _nonempty(theme.get("title"), "主题名称")
        _nonempty(theme.get("candidate_markdown"), "候选主题正文")
        tasks = theme.get("paper_tasks")
        if not isinstance(tasks, list) or not tasks:
            raise ThemeError("THEME_ROUTE_INVALID", "候选主题没有关联可精读的来源")
        grouped = {}
        for task in tasks:
            if not isinstance(task, dict) or not isinstance(task.get("evidence_id"), str) or task["evidence_id"] not in sources:
                raise ThemeError("THEME_UNKNOWN_SOURCE", "主题引用了统一文献池之外的证据包；未调用 PDF 或写入模型指定路径")
            focus = _nonempty(task.get("focus"), "定向精读任务")
            grouped.setdefault(task["evidence_id"], [])
            if focus not in grouped[task["evidence_id"]]:
                grouped[task["evidence_id"]].append(focus)
        normalized = {"title": theme["title"], "candidate_markdown": theme["candidate_markdown"],
            "paper_tasks": [{"evidence_id": eid, "focus": "\n\n".join(foci)} for eid, foci in sorted(grouped.items())]}
        fingerprint = _digest(normalized)
        if fingerprint not in seen:
            themes.append(normalized)
            seen.add(fingerprint)
    return themes


def _result_record(path, binding, invoke, report):
    if path.exists():
        wrapper = json.loads(path.read_text(encoding="utf-8"))
        record = wrapper["record"]
        if _digest(record) != wrapper["sha256"] or record["binding"] != binding:
            raise ThemeError("THEME_CHECKPOINT_CONFLICT", "步骤记录与输入或指纹不符；未重跑", path=str(path))
        report["reused_step_count"] += 1
        return record
    result = invoke()
    if not result.get("ok"):
        error = result.get("error", {})
        raise ThemeError(error.get("code", "THEME_MODEL_FAILED"), error.get("message", "主题步骤调用失败"),
                         provider=error)
    if not isinstance(result.get("output"), dict):
        raise ThemeError("THEME_TRANSPORT_INVALID", "模型没有返回可保存的结果对象")
    record = {"protocol_version": binding.get("protocol_version", PROTOCOL), "binding": binding, "output": result["output"],
        "created_at": datetime.now(timezone.utc).isoformat(),
        # Only the keys the result actually carries are written: a legacy result
        # keeps its exact previous on-disk shape instead of gaining null fields.
        "execution": {**{k: result[k] for k in (
                "cli_version", "ephemeral", "usage", "source_access",
                "runner_id", "warnings") if k in result},
            "model": result.get("configured_model", result.get("model")),
            "reasoning_effort": result.get("configured_reasoning_effort", result.get("reasoning_effort"))},
        "scientific_correctness_verified": False}
    _publish(path, _json({"record": record, "sha256": _digest(record)}))
    report["saved_step_count"] += 1
    return record


def _link(path, directory):
    try:
        return Path(os.path.relpath(path, directory)).as_posix()
    except ValueError:
        # Windows paths on separate drives have no relative representation.
        return path.as_posix()


def _run(config, report, **kwargs):
    from hydrolitagent.cards.theme_pool_runner import run
    return run(config, report, **kwargs)


def run_themes(config, *, progress=None, dry_run=False,
               delivery_preparer=None, remaining_seconds=None, migration_only=False,
               pipeline=None, literature_root=None, selected=None):
    """Run the theme pipeline.

    ``pipeline`` is the ``composition.MarkdownPipeline`` (converter, paper store,
    runner, options). Without it the configured runner is built through
    ``composition`` on first use, so ``run_themes(config)`` stays callable.
    ``literature_root`` overrides where validated drafts are scanned; the CLI
    leaves it unset so the same resolver as the single-paper path applies.
    ``selected`` narrows the sources to the given card references.
    """
    started = time.monotonic()
    cap = config.pipeline.max_run_seconds
    remaining_seconds = remaining_seconds or (lambda: float("inf") if cap is None else cap - (time.monotonic() - started))
    report = {"schema_version": 1, "ok": True, "operation": "themes_run", "status": "STARTED",
        "protocol_version": PROTOCOL, "run_id": uuid4().hex, "model_call_count": 0,
        "saved_step_count": 0, "reused_step_count": 0, "candidate_count": 0,
        "refined_count": 0, "themes": [], "dry_run": dry_run,
        "migration_only": migration_only, "git_modified": False}
    try:
        if dry_run:
            _run(config, report, progress=progress,
                delivery_preparer=delivery_preparer, remaining_seconds=remaining_seconds,
                pipeline=pipeline, literature_root=literature_root, selected=selected)
        else:
            with PipelineRunLock(config.paths.lock_file.with_name(config.paths.lock_file.name + ".themes")):
                _run(config, report, progress=progress,
                    delivery_preparer=delivery_preparer or prepare_pdf_delivery, remaining_seconds=remaining_seconds,
                    pipeline=pipeline, literature_root=literature_root, selected=selected)
    except KeyboardInterrupt:
        report.update(ok=False, status="CANCELLED", error={"code": "CANCELLED", "message": "已中止；保存的候选/精读步骤保留，下次继续"})
    except (ThemeError, EvidencePackageError, PdfDeliveryError, PdfGateError, TaskStoreError, ZoteroApiError) as exc:
        report.update(ok=False, status="BLOCKED", error={"code": exc.code, "message": str(exc), **getattr(exc, "details", {})})
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        report.update(ok=False, status="BLOCKED", error={"code": "THEME_LOCAL_ERROR",
            "message": "文件、配置或步骤记录不可读取；已完成结果保留，不覆盖、不自动重跑", "exception_type": type(exc).__name__})
    report.update(elapsed_seconds=round(time.monotonic() - started, 2), model_invoked=report["model_call_count"] > 0)
    if not dry_run:
        path = config.paths.logs_dir / "theme-runs" / (report["run_id"] + ".json")
        report["report_path"] = str(path)
        try:
            atomic_text(path, _json(report))
        except OSError:
            report.pop("report_path", None)
            report.update(ok=False, report_warning="摘要写入失败；已保存的主题和精读不会撤销")
    return report



def load_subject_card_sources(config, selected):
    """#33 input boundary: accept #30 drafts only through the #31 gate.

    The legacy evidence-pack scanner remains separate. Resolve every selection
    before returning any input for a theme-generation call.
    """
    from hydrolitagent.cards.card_validation import CardValidationError, load_validated_subject_card
    if not isinstance(selected, list) or not selected:
        raise ThemeError("CARD_SELECTION_INVALID", "需要显式选择主体卡、输入和校验记录")
    result = []
    for reference in selected:
        if not isinstance(reference, dict) or any(
            not isinstance(reference.get(key), (str, Path))
            for key in ("draft_path", "input_path", "validation_path")
        ):
            raise ThemeError("CARD_SELECTION_INVALID", "主体卡选择缺少草稿、输入或校验记录路径")
        try:
            accepted = load_validated_subject_card(config, **{
                key: reference[key] for key in ("draft_path", "input_path", "validation_path")
            })
        except CardValidationError as exc:
            raise ThemeError(exc.code, str(exc), validation=exc.report) from exc
        draft = accepted["draft"]
        result.append({"card": draft["card_body_markdown"], "source": draft["source"],
                       "machine_fields": draft["machine_fields"], "validation": accepted["validation"]})
    return result
