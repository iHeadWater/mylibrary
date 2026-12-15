"""One global knowledge pool, incremental candidate evolution and reading reuse.

Stage 5: the live workflow reads Markdown, not PDFs. Every model call goes
through one ``CardRunner`` obtained from ``composition``:

* discovery and refinement are synthesis tasks (``paper=None``; the prompt
  carries the cards), role ``theme_discovery`` / ``theme_synthesis``;
* a focused reading is a ``focused_reading`` task against a ``PreparedPaper``
  converted by the configured ``PaperConverter`` and cached by ``PaperStore``.

Focused readings are accepted only when ``domain.grounding`` verifies the
model's reading receipt against the prepared Markdown. A verified reading proves
the output is grounded in the text; it never proves the science is correct.

This module never imports a concrete provider, and never receives a PDF path
from the model side: the only PDF it touches is the source that the converter
hashes before conversion.
"""
from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from hydrolitagent._config import resolve_literature_root
from hydrolitagent.cards import theme_pool as pool
from hydrolitagent.cards import themes as core
from hydrolitagent.cards.application.prepare_paper import prepare_paper
from hydrolitagent.cards.application.workspace import (
    runtime_dir,
    stage_paper_workspace,
    stage_text_workspace,
)
from hydrolitagent.cards.domain.grounding import (
    audit_reading_output,
    expected_canaries,
)
from hydrolitagent.cards.domain.reading_repair import (
    RETRYABLE_RUNNER_CODES,
    repair_prompt,
    repair_request,
    retry_prompt,
)
from hydrolitagent.cards.domain import theme_prose
from hydrolitagent.cards.domain.sentence_index import annotate, inventory
from hydrolitagent.cards.domain.source_access import (
    MARKDOWN_PREPARED,
    PARTIAL_READING_MIN_COVERAGE,
    PARTIAL_READING_MIN_QUOTES,
)
from hydrolitagent.cards.ports.paper import ConversionFailure
from hydrolitagent.cards.ports.runner import CardRunRequest
from hydrolitagent.cards.progress import report_progress
from hydrolitagent.cards.publication import text_hash

# A stage that answered nothing is retried this many times before the run stops.
# It matches the subject-card path: two chances for a truncated answer or a
# dropped connection, then the failure is reported as it came (#65).
MAX_STAGE_RETRIES = 2


def _summary(config, state, report):
    report["themes"] = []
    for tid, entry in sorted(state["themes"].items()):
        if entry["status"] != pool.ACTIVE:
            continue
        current = entry["current"]
        directory = pool.root_path(config, current["directory"])
        report["themes"].append({"theme_id": tid, "title": entry["title"], "status": entry["status"],
            "initial_path": str(directory / "initial.md"), "revised_path": str(directory / "revised.md"),
            "readings": [{"evidence_id": ref["source"]["evidence_id"],
                          "path": str(pool.reading_path(config, ref) / "reading.md")}
                         for ref in current["readings"]]})
    report["candidate_count"] = report["refined_count"] = len(report["themes"])
    report["retired_count"] = sum(e["status"] == pool.RETIRED for e in state["themes"].values())
    report["status"] = "CANDIDATES_REFINED" if report["themes"] else "NO_CANDIDATES"


def _links(config, refs, directory, literature_root=None):
    lines = ["\n\n---\n程序维护的来源引用（不代表独立科学核验）：\n"]
    for ref in refs:
        eid = ref["source"]["evidence_id"]
        card = _source_card_path(config, ref["source"], literature_root) / "card.md"
        read = pool.reading_path(config, ref) / "reading.md"
        lines.append(f"- [{eid} 粗卡](<{core._link(card, directory)}>)"
                     f" · [定向精读](<{core._link(read, directory)}>)")
    return "\n".join(lines) + "\n"


def _source_card_path(config, record, literature_root=None):
    """Locate a source's card without adding a kind field to the pool record.

    Evidence packs are relative to ``evidence_packs_dir``; drafts are relative
    to the literature root. The record keeps one stable field, and the existing
    file decides which root it belongs to.
    """

    directory = record["package_directory"]
    pack = core._safe_path(config.paths.evidence_packs_dir, directory)
    if (pack / "card.md").is_file():
        return pack
    root = Path(literature_root) if literature_root is not None else resolve_literature_root()
    return core._safe_path(root, directory)


# --------------------------------------------------------------------------------------
# Source → prepared paper
# --------------------------------------------------------------------------------------


def _cached_prepared(source, pipeline):
    """Reuse the Markdown a validated draft was already built from.

    The store is content-addressed, so a draft that recorded the PDF hash and
    size can reuse its conversion without touching the PDF at all -- the only
    road available for a personal-library draft, which has no evidence-pack
    delivery. The draft's recorded converter is tried first, then the
    configured one; a miss returns ``None`` and nothing is converted.
    """

    identity = source["record"]
    size_bytes = source.get("pdf_size_bytes")
    if type(size_bytes) is not int or size_bytes < 1:
        return None
    recorded = source.get("converter") or (None, None)
    candidates = [recorded, (pipeline.converter.converter_id, pipeline.converter.converter_version)]
    for converter_id, converter_version in candidates:
        if not isinstance(converter_id, str) or not isinstance(converter_version, str):
            continue
        prepared = pipeline.store.get_cached(
            pdf_sha256=identity["pdf_sha256"],
            size_bytes=size_bytes,
            converter_id=converter_id,
            converter_version=converter_version,
            group_id=identity["group_id"],
            parent_key=identity["parent_key"],
            attachment_key=identity["attachment_key"],
        )
        if prepared is not None:
            return prepared
    return None


def _prepared_source(config, source, *, delivery_preparer, pipeline):
    """Return ``(delivery, prepared)``; ``delivery`` may be ``None``.

    For a draft source the prepared Markdown is reused from the paper cache
    when present, because a personal-library draft has no pack to deliver a PDF
    from. A group draft without a cached conversion keeps the pack delivery
    path, whose identity checks are unchanged.
    """

    identity = source["record"]
    if source.get("kind") == "draft":
        prepared = _cached_prepared(source, pipeline)
        if prepared is not None:
            if prepared.source.pdf_sha256 != identity["pdf_sha256"]:
                raise core.ThemeError("THEME_INPUT_CHANGED", "已转换 Markdown 与草稿记录的 PDF 身份不符")
            return None, prepared
        if identity["group_id"] is None:
            raise core.ThemeError(
                "THEME_DRAFT_MARKDOWN_MISSING",
                "草稿记录的已转换 Markdown 不在本机缓存，个人库草稿也没有证据包 PDF 交付",
                fix="用同一转换器重新生成该篇草稿，或改用 --paper-input 重新制卡后再跑主题",
            )
    delivery = delivery_preparer(config.zotero, config.pdf_gate, config.tasks,
        config.paths.tasks_file, config.paths.lock_file, config.paths.evidence_packs_dir,
        identity["parent_key"], allow_trial_states=True)
    if (delivery.pdf_sha256 != identity["pdf_sha256"] or delivery.parent_key != identity["parent_key"]
            or delivery.group_id != identity["group_id"]
            or delivery.attachment_key != identity["attachment_key"]
            or core._file_sha(delivery.pdf_path) != identity["pdf_sha256"]):
        raise core.ThemeError("THEME_PDF_MISMATCH", "原始 PDF 与证据包身份不符，未调用模型")
    try:
        prepared = prepare_paper(
            delivery.pdf_path,
            converter=pipeline.converter,
            store=pipeline.store,
            options=pipeline.options,
            group_id=identity["group_id"],
            parent_key=identity["parent_key"],
            attachment_key=identity["attachment_key"],
        )
    except ConversionFailure as exc:
        # One unreadable PDF blocks its theme, not the whole pool run.
        raise core.ThemeError(exc.error.code, exc.error.message,
                              fix=exc.error.fix) from exc
    if prepared.source.pdf_sha256 != identity["pdf_sha256"]:
        raise core.ThemeError("THEME_INPUT_CHANGED", "原始 PDF 在转换前改变，未接受结果")
    return delivery, prepared


def _reading_prompt(prepared):
    """Input material for one focused reading, built from the prepared paper."""

    markdown = prepared.markdown_path.read_text(encoding="utf-8")
    return {
        "markdown_file": "paper.md",
        "markdown_sha256": prepared.markdown_sha256,
        "page_count": prepared.page_count,
        "reading_canaries": list(expected_canaries(markdown)),
        "page_anchors": [
            {
                "page": anchor.page,
                "role": anchor.role,
                "heading": anchor.heading,
                "source": anchor.source,
            }
            for anchor in prepared.page_anchors
        ],
        "figures": [
            {"figure_id": figure.figure_id, "page": figure.page,
             "file": f"figures/{figure.path.name}", "caption": figure.caption}
            for figure in prepared.figures
        ],
    }


# --------------------------------------------------------------------------------------
# Step material shared by the one-shot run and the file-based session protocol
# --------------------------------------------------------------------------------------
# ``theme_pool_runner.run`` asks a runner for every answer in one process;
# ``theme_session`` writes the same three kinds of step to files instead. Both
# must build byte-identical prompts and bindings, otherwise the same answer
# would be saved under two different fingerprints. These helpers are that one
# definition.


def existing_themes(config, state):
    """The pool's current themes as discovery input: identity, lineage and body."""

    existing = []
    for tid, entry in state["themes"].items():
        directory = pool.root_path(config, entry["current"]["directory"])
        existing.append({"theme_id": tid, "title": entry["title"], "status": entry["status"],
            "predecessors": entry["predecessors"], "successors": entry["successors"],
            "revised_markdown": (directory / "revised.md").read_text(encoding="utf-8")})
    return existing


def available_readings(sources, catalog):
    """Saved readings whose source record still matches the live source set."""

    return [{"reading_id": r["reading_id"], "evidence_id": r["source"]["evidence_id"],
        "focus": r["focus"], "context": r["context"], "markdown": r["markdown"]}
        for r in catalog.values()
        if r["source"] == sources.get(r["source"]["evidence_id"], {}).get("record")]


def discovery_input(config, options, state, sources, catalog):
    """Input material for one pool-wide discovery step."""

    old_sources = {s["evidence_id"]: s for s in state["observed_sources"]}
    return {"research_goal": options.research_goal, "existing_themes": existing_themes(config, state),
        "cards": [{"evidence_id": eid, "markdown": s["card"],
                   "changed": old_sources.get(eid) != s["record"]} for eid, s in sources.items()],
        "available_readings": available_readings(sources, catalog)}


def _contract_prompt(prompt, schema_text):
    """Put the answer contract into the prompt instead of trusting the server.

    The direct runner asks for ``response_format: json_schema`` and falls back to
    plain text when the server refuses it (DeepSeek answers
    ``JSON_SCHEMA_UNSUPPORTED``). Nothing else then tells the model which field
    names to use, and a real run answered ``action``/``markdown`` where the
    contract says ``kind``/``title``/``candidate_markdown``.
    """

    return (prompt + "\n\n## 输出字段（必须严格遵守）\n"
            "服务端可能不支持结构化输出。下面的 JSON schema 是本次回答的唯一字段依据："
            "字段名、类型与必填项照抄，不要自造字段名，也不要改名。\n```json\n"
            + schema_text.rstrip() + "\n```")


def discovery_prompt(assets, input_material):
    return _contract_prompt(
        assets["discovery.md"] + "\n\n" + assets["pool-discovery.md"]
        + "\n\n输入材料：\n" + core._json(input_material),
        assets["pool-discovery.schema.json"])


def reading_prompt(assets, *, candidate, focus, evidence_id, rough_card, reading_parameters):
    return _contract_prompt(
        assets["focused-reading-markdown.md"] + "\n\n输入材料：\n" + core._json({
            "candidate": candidate, "focus": focus, "evidence_id": evidence_id,
            "rough_card": rough_card, "reading_parameters": reading_parameters}),
        assets["focused-reading-markdown.schema.json"])


def reading_binding(*, asset_hashes, source, focus, candidate, model, reasoning_effort,
                    converter):
    """The fingerprint a saved reading is keyed by, in both execution modes."""

    return {"protocol_version": pool.PROTOCOL, "source": source["record"],
        "focus": focus, "context": candidate, "model": model,
        "reasoning_effort": reasoning_effort,
        "assets": {k: asset_hashes[k] for k in core.READING_ASSETS},
        "converter": {"id": converter.converter_id,
                      "version": converter.converter_version}}


def refinement_input(options, action, child, focused, existing):
    parents = [e for e in existing if e["theme_id"] in action["theme_ids"]]
    return {"candidate": child, "research_goal": options.research_goal,
        "focused_readings": focused, "previous_themes": parents,
        "change_kind": action["kind"], "change_reason": action["reason"]}


# Shared with the source-access gate, so the record and its later re-check use
# the same floors.
THEME_PARTIAL_MIN_COVERAGE = PARTIAL_READING_MIN_COVERAGE
THEME_PARTIAL_MIN_QUOTES = PARTIAL_READING_MIN_QUOTES


def _audit_reading(prepared, output):
    """Ground one reading and report every problem instead of the first one.

    Nothing about a *fixable* answer is raised here: the caller decides whether
    to send it back for another round. Only a changed input (a Markdown digest
    that no longer matches, a page count the paper does not have) raises, because
    another answer would be rejected for the same reason.
    """

    markdown = prepared.markdown_path.read_text(encoding="utf-8")
    if text_hash(markdown) != prepared.markdown_sha256:
        raise core.ThemeError("MARKDOWN_SHA_MISMATCH", "转换产物在落盘后发生了变化，拒绝使用")
    declared_pages = output.get("source_page_count")
    if declared_pages is not None and declared_pages != prepared.page_count:
        raise core.ThemeError("THEME_READING_PAGE_COUNT_MISMATCH",
                              "模型页数与已转换 Markdown 的页锚点数不一致",
                              declared=declared_pages, actual=prepared.page_count)
    return audit_reading_output(
        output, markdown, prepared.page_anchors, max_failed_quotes=None,
    )


def _reading_access(prepared, audit):
    """Project a verified reading into the ``source_access`` record."""

    reading = audit.reading
    if reading is None:
        raise core.ThemeError("THEME_READING_NOT_VERIFIED",
                              "定向精读的引文覆盖率不足，未作为主题证据保存",
                              reading=None)
    reading_body = reading.as_dict()
    warnings: list[str] = []
    if not reading.accepted:
        if (reading.quote_coverage < THEME_PARTIAL_MIN_COVERAGE
                or reading.verified_quotes < THEME_PARTIAL_MIN_QUOTES):
            raise core.ThemeError("THEME_READING_NOT_VERIFIED",
                                  "定向精读的引文覆盖率不足，未作为主题证据保存",
                                  reading=reading_body)
        reading_body["partial_accepted"] = True
        warnings.append(f"THEME_READING_PARTIAL:{reading.quote_coverage}")
    return ({
        "method": MARKDOWN_PREPARED,
        "source_pdf_sha256": prepared.source.pdf_sha256,
        "markdown_sha256": prepared.markdown_sha256,
        "parent_key": prepared.source.parent_key,
        "page_count": prepared.page_count,
        "converter_id": prepared.converter_id,
        "converter_version": prepared.converter_version,
        "reading": reading_body,
        "excluded_quote_count": len(audit.excluded),
    }, warnings)


def _partial_reading_acceptable(audit):
    """Whether a reading that ran out of repair rounds can still be stored.

    The same bounded floors as the source-access gate. A long report may be
    stored as PARTIAL evidence (never as a full-coverage pass) when it covers
    enough body pages with enough verified quotes.
    """

    reading = getattr(audit, "reading", None)
    if reading is None:
        return False
    if reading.accepted:
        return True
    return (
        reading.quote_coverage >= THEME_PARTIAL_MIN_COVERAGE
        and reading.verified_quotes >= THEME_PARTIAL_MIN_QUOTES
    )


def _raise_reading_violation(audit):
    """Report the first violation of an answer that cannot be repaired."""

    first = audit.violations[0]
    raise core.ThemeError(
        first.code,
        first.message,
        diagnostic={"violations": [item.as_dict() for item in audit.violations],
                    "location_index": audit.detail.get("location_index", 0),
                    "declared_page": audit.detail.get("declared_page"),
                    "found_page": audit.detail.get("found_page")},
    )


def run_stage_calls(*, stage, base_prompt, invoke, examine=None, max_repairs=0,
                    progress=None, subject="精读", acceptable=None):
    """Call the model until the answer is usable, or until the rounds run out.

    ``invoke(prompt)`` makes one call and returns the payload; ``examine(payload)``
    audits a reading and never raises for a fixable problem. Two separate budgets
    are spent:

    * a *retry* covers a call that answered nothing (truncated JSON, a dropped
      connection). Nothing was said, so nothing has to be corrected.
    * a *repair* covers an answer that is wrong in a way the model can fix. It
      costs a round out of ``max_repairs`` and the prompt says what was missing.

    A synthesis has nothing to ground: ``examine`` is omitted and only retries
    apply. Returns ``(payload, audit)``; ``audit`` is ``None`` for a synthesis.
    """

    prompt = base_prompt
    repairs = retries = 0
    while True:
        try:
            payload = invoke(prompt)
        except core.ThemeError as exc:
            if exc.code not in RETRYABLE_RUNNER_CODES or retries >= MAX_STAGE_RETRIES:
                raise
            retries += 1
            prompt = retry_prompt(base_prompt, exc.code, str(exc))
            report_progress(progress, "phase", stage=stage,
                            message=f"第 {retries} 次调用没有拿到可用的回答（{exc.code}），重试一次")
            continue
        if examine is None:
            return payload, None
        audit = examine(payload)
        request = repair_request(audit)
        if request is None:
            if audit.violations:
                _raise_reading_violation(audit)
            return payload, audit
        if repairs >= max_repairs:
            if request.violations:
                _raise_reading_violation(audit)
            if acceptable is not None and acceptable(audit):
                return payload, audit
            raise core.ThemeError(
                "THEME_READING_NOT_VERIFIED",
                "定向精读的引文覆盖率不足，未作为主题证据保存",
                reading=audit.reading.as_dict() if audit.reading is not None else None,
                coverage=request.coverage,
            )
        repairs += 1
        prompt = repair_prompt(base_prompt, payload.get("output") or {}, request,
                               round_number=repairs, max_rounds=max_repairs,
                               subject=subject)
        report_progress(
            progress, "phase", stage=stage,
            message=(f"第 {repairs} 次{subject}不达标（{len(request.violations)} 处问题"
                     + (f"，缺 {len(request.missing_pages)} 页" if request.missing_pages else "")
                     + "），交回同一模型补充"),
        )


# --------------------------------------------------------------------------------------
# One pool change
# --------------------------------------------------------------------------------------


def run(config, report, *, progress, pipeline, delivery_preparer, remaining_seconds,
        literature_root=None, selected=None):
    """Run one pool change through the configured runner."""

    sources, source_report = core._collect_sources(config, literature_root, selected)
    report.update(protocol_version=pool.PROTOCOL, source_count=len(sources),
                  pool_path=str(config.paths.themes_dir),
                  index_path=str(config.paths.themes_dir / "index.md"),
                  reused_reading_count=0, updated_theme_count=0,
                  note="统一文献池与主题池；运行记录不隔开知识。候选可自动演化，正式主题不自动覆盖",
                  **source_report)
    if not sources:
        report.update(status="NO_ROUGH_CARDS")
        return
    options = config.theme_pipeline
    assets_root = options.assets_dir or config.paths.templates_dir / "themes"
    assets = {name: (assets_root / name).read_text(encoding="utf-8")
              for name in core.PIPELINE_ASSETS}
    for name in core.PIPELINE_ASSETS:
        if name.endswith(".json"):
            json.loads(assets[name])
    cg = replace(config.card_generator, model=options.model or config.card_generator.model,
        reasoning_effort=options.reasoning_effort or config.card_generator.reasoning_effort,
        generation_timeout_seconds=options.timeout_seconds or config.card_generator.generation_timeout_seconds)
    # The runner is configuration, not a hard-coded provider: an unknown id is
    # rejected by the registry when the pipeline is built, with the list of ids
    # that would have worked.
    binding = {"protocol_version": pool.PROTOCOL, "group_id": config.zotero.group_id,
        "research_goal": options.research_goal, "sources": [s["record"] for s in sources.values()],
        "model": cg.model, "reasoning_effort": cg.reasoning_effort,
        "assets": {k: text_hash(v) for k, v in assets.items()}}
    state, imported = pool.migrate(config, binding, apply=not report["dry_run"])
    report["imported_theme_count"] = imported
    pool.check_index(config, state)
    if report["dry_run"]:
        report.update(status="LOCAL_PREVIEW", candidate_count=sum(
            e["status"] == pool.ACTIVE for e in state["themes"].values()),
            input_changed=state["last_input"] != core._digest(binding))
        return
    if report.get("migration_only"):
        _summary(config, state, report)
        report["action"] = "MIGRATED" if imported else "UNCHANGED"
        return
    if state["last_input"] == core._digest(binding):
        _summary(config, state, report)
        refs = {r["reading_id"] for e in state["themes"].values() if e["status"] == pool.ACTIVE
                for r in e["current"]["readings"]}
        report.update(action="UNCHANGED", reused_reading_count=len(refs),
                      reused_step_count=1 + len(refs) + report["candidate_count"])
        return
    # Built lazily: a dry run, a migration-only run and an unchanged rerun must
    # not require a working runner.
    pipeline = pipeline or core._default_pipeline(config)
    base = pool.load(config)  # None for a completely new, uninitialized pool.
    catalog = pool.reading_catalog(config, state)
    change_id = "CHANGE-" + core._digest({"base": base, "input": binding})[:24]
    change_dir = pool.root_path(config, "changes/" + change_id)
    report.update(change_id=change_id, change_path=str(change_dir))
    core._publish(change_dir / "inputs.json", core._json({"base_registry": base, "input": binding}))

    def unchanged():
        core._assert_sources(sources, config)
        if pool.load(config) != base:
            raise core.ThemeError("THEME_POOL_CHANGED", "处理中主题池发生变化，保留结果、不覆盖")
        pool.check_index(config, state)

    def run_stage(stage, *, schema_name, role, prompt, source=None, check=None, subject="精读"):
        """One runner call; a reading is converted and grounded, a synthesis is not.

        A reading that comes back short is asked for again with the pages it
        missed, up to ``theme_pipeline.max_repairs`` times; a call that answered
        nothing is retried without spending one of those rounds. The coverage
        threshold is untouched by either path.
        """

        unchanged()
        report["current_stage"] = stage
        report_progress(progress, "phase", stage=stage, message=stage)
        schema_text = assets[schema_name]
        schema = json.loads(schema_text)
        prepared = delivery = None
        base_prompt = prompt
        if source is not None:
            delivery, prepared = _prepared_source(
                config, source, delivery_preparer=delivery_preparer, pipeline=pipeline
            )
            base_prompt = prompt(prepared)
        numbered = None
        if prepared is not None:
            markdown_text = prepared.markdown_path.read_text(encoding="utf-8")
            numbered, sentences = annotate(markdown_text)
            # The model can only cite what exists. Without the real ranges it
            # extrapolates an identifier onto a page that has none, and the whole
            # reading is rejected for a mistake the program could have prevented.
            base_prompt = base_prompt + (
                "\n\n## 可引用的句子编号（只有这些）\n"
                "下面按页列出真实存在的编号范围。只能引用这份清单里出现过的编号，"
                "不要按页码推算。标着“没有可引用的句子”的页只有图，不要为它们编造证据。\n"
                + inventory(sentences, prepared.page_count)
            )

        def invoke(attempt_prompt):
            remaining = remaining_seconds()
            if remaining < 1:
                raise core.ThemeError("RUN_TIME_LIMIT", "本轮时间预算已用完，保存结果下次继续")
            run_id = uuid.uuid4().hex[:16]
            timeout_seconds = min(cg.generation_timeout_seconds, remaining)
            if prepared is not None:
                workspace = stage_paper_workspace(
                    prepared,
                    run_id=run_id,
                    root=runtime_dir(config),
                    context={"role": role, "stage": stage,
                             "paper": _reading_prompt(prepared)},
                    schema_text=schema_text,
                    numbered_markdown=numbered,
                )
            else:
                workspace = stage_text_workspace(
                    run_id=run_id,
                    root=runtime_dir(config),
                    context={"role": role, "stage": stage},
                    schema_text=schema_text,
                )
            report["model_call_count"] += 1
            try:
                result = pipeline.runner.run(CardRunRequest(
                    run_id=run_id, paper=prepared, prompt=attempt_prompt, output_schema=schema,
                    workspace=workspace, timeout_seconds=timeout_seconds, role=role,
                    model=cg.model, reasoning_effort=cg.reasoning_effort,
                    reading_mode="file", progress=progress,
                ))
                if not result.ok:
                    error = result.error
                    raise core.ThemeError(
                        error.code if error else "THEME_MODEL_FAILED",
                        error.message if error else "主题步骤调用失败",
                        provider={"runner_id": result.runner_id,
                                  **(dict(error.detail) if error and error.detail else {})},
                    )
                if not isinstance(result.output, Mapping):
                    raise core.ThemeError("THEME_TRANSPORT_INVALID",
                                          "运行器没有返回可保存的结果对象")
                payload = {
                    "ok": True,
                    "output": dict(result.output),
                    "runner_id": result.runner_id,
                    "usage": dict(result.usage) if result.usage else None,
                    "configured_model": result.model or cg.model,
                    "configured_reasoning_effort": result.reasoning_effort or cg.reasoning_effort,
                    "warnings": list(result.warnings),
                }
                # A source reused from the paper cache has no delivered PDF to
                # re-hash; its identity is the cache manifest, checked above.
                if delivery is not None and core._file_sha(delivery.pdf_path) != source["record"]["pdf_sha256"]:
                    raise core.ThemeError("THEME_INPUT_CHANGED", "原始 PDF 在处理期间改变，未接受结果")
                unchanged()
                shutil.rmtree(workspace, ignore_errors=True)
                return payload
            except Exception:
                # A failed attempt keeps its staged material for diagnosis; the
                # caller records the blocker and the saved steps stay reusable.
                report["last_workspace"] = str(workspace)
                raise

        if prepared is not None:
            examine = lambda item: _audit_reading(prepared, item["output"])  # noqa: E731
        elif check is not None:
            examine = lambda item: check(item["output"])  # noqa: E731
        else:
            examine = None
        payload, audit = run_stage_calls(
            stage=stage,
            base_prompt=base_prompt,
            invoke=invoke,
            examine=examine,
            max_repairs=options.max_repairs if examine is not None else 0,
            progress=progress,
            subject=subject,
            acceptable=_partial_reading_acceptable if prepared is not None else None,
        )
        if prepared is not None:
            access, access_warnings = _reading_access(prepared, audit)
            payload["source_access"] = access
            payload["warnings"].extend(access_warnings)
            if access.get("excluded_quote_count"):
                payload["warnings"].append(
                    f"QUOTE_UNVERIFIED_TOLERATED:{access['excluded_quote_count']}"
                )
        return payload

    existing = existing_themes(config, state)
    discovery_prompt_text = discovery_prompt(
        assets, discovery_input(config, options, state, sources, catalog))
    discovery = core._result_record(change_dir / "discovery-result.json",
        {"protocol_version": pool.PROTOCOL, "base": core._digest(base), "input": binding},
        lambda: run_stage("统一主题池：跨文献关联与候选演化",
                          schema_name="pool-discovery.schema.json",
                          role="theme_discovery", prompt=discovery_prompt_text,
                          check=theme_prose.review_candidate, subject="主题分拣"), report)
    dropped = []
    actions = pool.plan_actions(discovery["output"], state, sources, change_id, catalog,
                                min_sources=options.min_sources_per_theme, dropped=dropped)
    unchanged()
    core._publish(change_dir / "plan.json", core._json(actions))
    core._publish(change_dir / "problem-clusters.md", discovery["output"]["problem_clusters_markdown"])
    if dropped:
        # A paper without a partner did not form a theme. That is a result, not a
        # failure: it is written down where a reader can find it.
        core._publish(change_dir / "unclustered.md",
                      pool.unclustered_markdown(dropped, options.min_sources_per_theme))
    report["unclustered"] = dropped
    saved = {}
    report["action_count"] = len(actions)
    for action in actions:
        for child in action["themes"]:
            tid = child["theme_id"]
            directory = pool.root_path(config, f"candidates/{tid}/versions/{change_id}")
            initial = "<!-- CANDIDATE_INITIAL; AI-generated -->\n" + child["candidate_markdown"]
            core._publish(directory / "initial.md", initial)
            core._publish(directory / "plan.json", core._json({"action": action["kind"],
                "predecessors": action["theme_ids"], "reason": action["reason"], "candidate": child}))
            item = {"theme_id": tid, "title": child["title"], "initial_path": str(directory / "initial.md"), "readings": []}
            report["themes"].append(item)
            refs, focused = [], []
            try:
                for task in child["paper_tasks"]:
                    source = sources[task["evidence_id"]]
                    reuse = task["reuse_reading_id"]
                    if reuse:
                        ref = {k: v for k, v in catalog[reuse].items() if k != "markdown"}
                        body = pool.check_reading(config, ref)
                        report["reused_reading_count"] += 1
                        report["reused_step_count"] += 1
                    else:
                        read_binding = reading_binding(
                            asset_hashes=binding["assets"], source=source,
                            focus=task["focus"], candidate=child["candidate_markdown"],
                            model=cg.model, reasoning_effort=cg.reasoning_effort,
                            converter=pipeline.converter)
                        read_dir = core._safe_path(source["pack"], "readings", "RD-" + core._digest(read_binding)[:24])
                        prompt = (lambda prepared, candidate=child["candidate_markdown"],
                                  focus=task["focus"], evidence_id=task["evidence_id"],
                                  rough_card=source["card"]: reading_prompt(
                                      assets, candidate=candidate, focus=focus,
                                      evidence_id=evidence_id, rough_card=rough_card,
                                      reading_parameters=_reading_prompt(prepared)))
                        record = core._result_record(read_dir / "result.json", read_binding,
                            lambda: run_stage(f"定向精读 {tid} {task['evidence_id']}",
                                              schema_name="focused-reading-markdown.schema.json",
                                              role="focused_reading", prompt=prompt, source=source),
                            report)
                        ref = pool.reading_reference(config, read_dir, record, source["record"],
                                                     task["focus"], child["candidate_markdown"])
                        body = record["output"]["reading_markdown"]
                    refs.append(ref)
                    focused.append({"evidence_id": task["evidence_id"], "reading_id": ref["reading_id"],
                        "reading_markdown": body, "original_focus": ref["focus"], "current_focus": task["focus"],
                        "reuse_reason": task["reuse_reason"]})
                    item["readings"].append({"evidence_id": task["evidence_id"],
                                            "path": str(pool.reading_path(config, ref) / "reading.md")})
                revision_input = refinement_input(
                    options, action, child, focused, existing)
                revision = core._result_record(directory / "revision-result.json",
                    {"protocol_version": pool.PROTOCOL, "input": revision_input},
                    lambda: run_stage(f"主题回填 {tid}", schema_name="refinement.schema.json",
                        role="theme_synthesis",
                        prompt=_contract_prompt(
                            assets["refinement.md"] + "\n\n输入材料：\n" + core._json(revision_input),
                            assets["refinement.schema.json"]),
                        check=theme_prose.review, subject="主题正文"),
                    report)
                body = core._nonempty(revision["output"].get("revised_markdown"), "回填主题正文")
                audit_body = core._nonempty(revision["output"].get("audit_markdown"), "主题审计记录")
                unchanged()
                core._publish(directory / "revised.md", "<!-- CANDIDATE_REFINED; NOT CONFIRMED -->\n" + body
                              + _links(config, refs, directory, literature_root))
                # The revision bookkeeping is evidence about the answer, not part
                # of it: it lives beside the prose so the page stays readable.
                core._publish(directory / "revised.audit.md",
                              "<!-- THEME_AUDIT; 修订对照与证据归属，不作为正文 -->\n" + audit_body)
                core._publish(directory / "manifest.json", core._json({"theme_id": tid, "status": pool.ACTIVE,
                    "formal_confirmation": None, "change_id": change_id, "reason": action["reason"],
                    "kind": action["kind"], "predecessors": action["theme_ids"], "readings": refs}))
                saved[tid] = {"directory": directory.relative_to(config.paths.themes_dir).as_posix(),
                    "hashes": pool.file_hashes(directory, ("initial.md", "revised.md", "revised.audit.md",
                                                         "plan.json", "manifest.json",
                                                         "revision-result.json")), "readings": refs}
                item.update(status=pool.ACTIVE, revised_path=str(directory / "revised.md"))
                report["updated_theme_count"] += 1
                report_progress(progress, "phase", message=f"{tid} 新版本已保存；等待本次变更完整提交")
            except (core.ThemeError, core.PdfDeliveryError, core.PdfGateError, core.ZoteroApiError) as exc:
                item.update(status="BLOCKED", error={"code": exc.code, "message": str(exc)})
                raise
    unchanged()
    next_state = pool.apply_actions(state, actions, saved, change_id, binding)
    pool.commit(config, base, next_state, change_dir)
    _summary(config, next_state, report)
    report["action"] = "EVOLVED" if actions else "NO_CHANGE_NEEDED"
