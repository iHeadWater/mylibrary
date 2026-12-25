"""Green characterization of behavior ADR 0010 keeps for the V3 migration.

Baseline commit 9b9df4952c944354a023d6c90d37ed80de039e94. These tests pin
public, platform-portable behavior that existing suites only cover indirectly:

- stable source identity (`capture.source.canonical` / `source_id`, reused by
  the future `web_note` preview),
- topic queries against non-default (`--path` registered) locations with
  paginated route pages and redaction-before-paging,
- note evidence rules and content-conflict refusal in `capture.archive`,
- one-note-per-video identity resolution.

Everything runs against disposable synthetic vaults; no user vault, network,
model call or real credentials is involved. Deliberately duplicated coverage
stays out: video URL identification (`tests/test_youtube_sources.py`), query
parity and pagination (`tests/test_daoyuan_topics.py`,
`tests/test_library_service.py`) are cited in tests/library_v2_matrix.md
instead of being re-tested here.
"""

from pathlib import Path

import pytest

from hydrolitagent.capture import archive
from hydrolitagent.capture.source import canonical, draft, source_id
from hydrolitagent.daoyuan import notes as video_notes
from hydrolitagent.library_service.catalog import Library
from hydrolitagent.topics import cli, search
from hydrolitagent.topics.config import Ref, TopicsError, load_refs
from scripts.hermes_video_preflight import Problem
from scripts.library_service import sample


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# ---------------------------------------------------------------- 稳定来源 ID
def test_canonical_keeps_resource_identity_and_strips_trackers():
    base = "https://Example.org/Papers/?utm_source=chat&fbclid=x&id=9"
    plain = "https://example.org/Papers/?id=9"
    # Tracker noise and host case do not change the identity.
    assert canonical(base) == plain
    assert source_id(base) == source_id(plain)
    assert len(source_id(plain)) == 64
    # Repeated non-tracker parameters keep their order.
    assert canonical("https://example.org/p?a=1&a=2") == "https://example.org/p?a=1&a=2"
    # Default ports disappear; non-default ports stay.
    assert canonical("https://example.org:443/a") == "https://example.org/a"
    assert canonical("http://example.org:80/") == "http://example.org/"
    assert canonical("https://example.org:8443/a") == "https://example.org:8443/a"
    # Route-style fragments are part of the resource, plain anchors are not.
    assert canonical("https://example.org/#!/a") == "https://example.org/#!/a"
    assert canonical("https://example.org/a#sec") == "https://example.org/a"
    # Different schemes or paths are different resources.
    assert source_id("https://example.org/a") != source_id("http://example.org/a")
    assert source_id("https://example.org/a") != source_id("https://example.org/b")


def test_link_refs_recognize_tracker_noise_as_same_source():
    identity = source_id("https://example.org/lecture?id=7")
    assert archive.same_link(
        Ref("link", "https://example.org/lecture?utm_source=x&id=7", "讲义"), identity
    )
    assert not archive.same_link(
        Ref("link", "https://example.org/other?id=7", "别的"), identity
    )
    # Non-link refs never count as the same web source.
    assert not archive.same_link(Ref("video", "BV1REx46NEc4", "视频"), identity)


# ------------------------------------------- 非默认位置主题查询与页面摘要
@pytest.fixture
def library(tmp_path):
    root = tmp_path / "Vault"
    root.mkdir()
    sample(root, "char-id")  # rain at topics/rain, river registered at 方向/河流
    lines = ["# 产流模型", "a" * 2500]
    lines.append("参见 https://user:PRIVATE@example.org/doc?token=SECRET 中的说明")
    lines.append("b" * 2500)
    (root / "方向/河流/index.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return Library.local(root.resolve(), "char", "char-id")


def test_registered_topic_is_addressable_like_default_topics(library):
    listed = library.read("char", "list", {})
    assert [t["slug"] for t in listed["topics"]] == ["rain", "river"]
    assert {t["slug"]: t["path_rel"] for t in listed["topics"]} == {
        "rain": "topics/rain",
        "river": "方向/河流",
    }
    assert {t["slug"]: t["registered"] for t in listed["topics"]} == {
        "rain": False,
        "river": True,
    }
    show = library.read("char", "show", {"slug": "river"})
    assert show["path_rel"] == "方向/河流" and show["registered"] is True


def test_route_pages_are_bounded_and_redacted_before_paging(library):
    route = library.read("char", "route", {"slug": "river"})
    assert route["next"] == 4000  # the fixture index spans several pages
    offset = 0
    pages = []
    while True:
        page = library.read("char", "route", {"slug": "river", "offset": offset})
        assert page["total"] > 4000
        assert page["slug"] == "river" and page["path_rel"] == "方向/河流"
        pages.append(page["markdown"])
        if page["next"] is None:
            break
        assert page["next"] == offset + 4000
        offset = page["next"]
    assert len(pages) > 1
    assert all(len(p) <= 4000 for p in pages)
    assert all("PRIVATE" not in p and "SECRET" not in p for p in pages)
    full = "".join(pages)
    assert len(full) == route["total"]
    assert "https://example.org/doc" in full and "SECRET" not in full


def test_registered_and_default_slugs_must_stay_unique(library):
    # river is registered at 方向/河流; a default topics/river folder with the
    # same slug is refused instead of silently shadowing one definition.
    (Path(library.source) / "topics/river").mkdir()
    (Path(library.source) / "topics/river/mapping.toml").write_bytes(b"")
    with pytest.raises(Problem, match="TOPIC_DUPLICATE_SLUG"):
        library.read("char", "list", {})


# ------------------------------------------------ 笔记证据引用与内容冲突
PASSAGES = [
    {"id": "p2", "text": "第二段证据。"},
    {"id": "p1", "text": "第一段证据。"},
]


def _payload(coverage="excerpt", passages=None, note=None, **extra):
    payload = {
        "schema_version": 1,
        "source": {
            "url": "https://example.org/a",
            "title": "样例",
            "coverage": coverage,
            "passages": PASSAGES if passages is None else passages,
        },
    }
    if note is not None:
        payload["note"] = note
    payload.update(extra)
    return payload


def test_note_markdown_keeps_citation_order_and_optional_sections():
    item = draft(
        _payload(
            note={
                "summary": "结论要点",
                "citations": ["p2", "p1", "p2"],
                "relation": "支撑主题",
                "limits": "未复核",
            }
        )
    )
    md = item["markdown"]
    assert md.splitlines()[2] == "[原文](<https://example.org/a>) · 仅依据摘录"
    # 原文依据按首次出现顺序去重。
    cited = [line[3:5] for line in md.splitlines() if line.startswith("> [")]
    assert cited == ["p2", "p1"]
    assert "## 要点" in md and "结论要点" in md
    assert "## 与主题的关系（解读）" in md and "支撑主题" in md
    assert "## 局限和待核查事项" in md and "未复核" in md
    assert md.index("## 与主题的关系") < md.index("## 局限和待核查事项")
    assert item["coverage"] == "excerpt" and item["summary"] == "结论要点"


def test_missing_note_defaults_to_first_passage_and_query_text():
    item = draft(_payload(coverage="abstract"))
    assert item["summary"] == "原文摘录：第二段证据。"
    md = item["markdown"]
    assert "[原文](<https://example.org/a>) · 仅依据摘要" in md
    assert "> [p2] 第二段证据。" in md and "> [p1] 第一段证据。" in md
    # 检索文本由题名、摘要和全部摘录组成。
    assert item["query"] == " ".join(
        [item["title"], item["summary"], "第二段证据。", "第一段证据。"]
    )


def test_title_only_source_rejects_body_evidence():
    base = _payload()
    base["source"] = {
        "url": "https://example.org/t",
        "title": "只有标题",
        "coverage": "title",
    }
    with pytest.raises(TopicsError) as passages:
        draft({**base, "source": {**base["source"], "passages": PASSAGES}})
    assert passages.value.code == "INVALID_INPUT"
    with pytest.raises(TopicsError) as note:
        draft({**base, "note": {"summary": "x", "citations": ["p1"]}})
    assert note.value.code == "INVALID_INPUT"
    bare = draft(base)
    assert bare["summary"] == "仅见标题，暂无正文依据。"
    assert "## 要点" not in bare["markdown"] and bare["query"].startswith("只有标题 ")


def test_duplicate_passage_ids_and_oversized_passage_lists_are_rejected():
    with pytest.raises(TopicsError) as dup:
        draft(_payload(passages=PASSAGES + [PASSAGES[0]]))
    assert dup.value.code == "INVALID_CITATION"
    many = [{"id": f"p{i}", "text": f"证据 {i}。"} for i in range(31)]
    with pytest.raises(TopicsError) as limit:
        draft(_payload(passages=many))
    assert limit.value.code == "INVALID_INPUT"


@pytest.fixture
def flood_vault(tmp_path):
    root = tmp_path / "vault"
    (root / ".obsidian").mkdir(parents=True)
    assert cli.main(["new", "flood", "--title", "山洪预警", "--vault", str(root), "--json"]) == 0
    return root


def _published_item():
    return draft(
        _payload(
            coverage="full",
            note={"summary": "结论要点", "citations": ["p2", "p1"]},
        )
    )


def test_publish_files_note_and_refs_then_repeats_idempotently(flood_vault):
    item = _published_item()
    entry = search.catalog(flood_vault)[0]
    before_all = snapshot(flood_vault)
    # 预览只报告位置，不写库。
    preview = archive.publish(flood_vault, entry, item, dry_run=True)
    assert preview["status"] == "preview"
    assert preview["reference"] == "topics/flood/refs.toml"
    assert preview["index"] == "topics/_generated/flood.md"
    assert snapshot(flood_vault) == before_all
    first = archive.publish(flood_vault, entry, item, dry_run=False)
    assert first["status"] == "saved" and first["index"] == "saved"
    note = flood_vault / first["note"]
    assert first["note"] == "sources/web/" + item["source_id"] + ".md"
    assert note.read_text(encoding="utf-8") == item["markdown"]
    refs, _ = load_refs(flood_vault / "topics/flood/refs.toml")
    assert [(r.kind, r.value) for r in refs] == [
        ("link", item["url"]),
        ("file", first["note"]),
    ]
    assert note.name in (flood_vault / preview["index"]).read_text(encoding="utf-8")
    # 相同内容重复发布：笔记与引用保持原样。
    before = snapshot(flood_vault)
    again = archive.publish(flood_vault, search.catalog(flood_vault)[0], item, dry_run=False)
    assert again["status"] == "saved" and again["note"] == first["note"]
    assert snapshot(flood_vault) == before


def test_publish_refuses_to_overwrite_a_different_note(flood_vault):
    item = _published_item()
    path = archive.note_path(flood_vault, item["source_id"])
    path.parent.mkdir(parents=True)
    path.write_text("# 人工修订的原件\n", encoding="utf-8")
    before = snapshot(flood_vault)
    with pytest.raises(TopicsError) as conflict:
        archive.publish(flood_vault, search.catalog(flood_vault)[0], item, dry_run=False)
    assert conflict.value.code == "NOTE_CONFLICT"
    assert snapshot(flood_vault) == before
    assert path.read_text(encoding="utf-8") == "# 人工修订的原件\n"


def test_same_note_content_appends_to_another_topic(flood_vault):
    item = _published_item()
    first = archive.publish(flood_vault, search.catalog(flood_vault)[0], item, dry_run=False)
    assert cli.main(["new", "radar", "--title", "雷达降水", "--vault", str(flood_vault), "--json"]) == 0
    radar = next(e for e in search.catalog(flood_vault) if e.mapping.slug == "radar")
    second = archive.publish(flood_vault, radar, item, dry_run=False)
    assert second["note"] == first["note"]  # 相同内容复用同一笔记文件
    refs, _ = load_refs(flood_vault / "topics/radar/refs.toml")
    assert [(r.kind, r.value) for r in refs] == [
        ("link", item["url"]),
        ("file", first["note"]),
    ]


# ------------------------------------------------------------ 现有视频标识
def test_one_video_id_resolves_to_at_most_one_note(tmp_path):
    folder = tmp_path / "sources/videos"
    folder.mkdir(parents=True)
    meta = '---\nsource_id: "video:youtube-Ab_cd-0123Z"\nplatform: youtube\n---\n'
    (folder / "a.md").write_text(meta, encoding="utf8")
    assert video_notes.source(tmp_path, "youtube-Ab_cd-0123Z") == folder / "a.md"
    (folder / "b.md").write_text(meta, encoding="utf8")
    with pytest.raises(Problem, match="DUPLICATE_VIDEO"):
        video_notes.source(tmp_path, "youtube-Ab_cd-0123Z")
    # 其他平台标识不会因标题或文件名巧合而错误命中。
    assert video_notes.source(tmp_path, "BV1REx46NEc4") is None
