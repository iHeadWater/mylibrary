"""主题素材索引的单元测试。

只测不该由人肉判断的硬约束：映射校验、扫描回退链、渲染确定性、发布幂等与清理。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hydrolitagent.topics import config


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _topic(tmp_path: Path, slug: str = "flood-soil-sand", body: str | None = None) -> Path:
    folder = tmp_path / "topics" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.md").write_text("# 主题\n", encoding="utf-8")
    if body is None:
        body = f'topic = "{slug}"\ntitle = "山洪—水土沙"\n'
    return _write(folder / "mapping.toml", body)


# ---------------------------------------------------------------- mapping 解析
def test_load_mapping_minimal(tmp_path):
    path = _topic(tmp_path)
    mapping = config.load_mapping(path)

    assert mapping.slug == "flood-soil-sand"
    assert mapping.title == "山洪—水土沙"
    assert mapping.themes == ()
    assert mapping.videos == ()
    assert mapping.subtopics == ()
    assert mapping.warnings == ()


def test_load_mapping_full(tmp_path):
    path = _topic(
        tmp_path,
        body=(
            'topic = "flood-soil-sand"\n'
            'title = "山洪—水土沙"\n'
            'themes = ["TH-877103b1db3d0e741b1577ae"]\n'
            'videos = ["BV1REx46NEc4", "2025-03-14 泥沙讲座"]\n'
            "\n"
            "[subtopics.sediment-transport]\n"
            'title = "泥沙输移"\n'
            'videos = ["BV1xxxxxxxxx"]\n'
        ),
    )
    mapping = config.load_mapping(path)

    assert mapping.themes == ("TH-877103b1db3d0e741b1577ae",)
    assert mapping.videos == ("BV1REx46NEc4", "2025-03-14 泥沙讲座")
    assert len(mapping.subtopics) == 1
    sub = mapping.subtopics[0]
    assert sub.slug == "sediment-transport"
    assert sub.title == "泥沙输移"
    assert sub.videos == ("BV1xxxxxxxxx",)


def test_missing_topic_field(tmp_path):
    path = _topic(tmp_path, body='title = "山洪"\n')
    with pytest.raises(config.TopicsError) as exc:
        config.load_mapping(path)
    assert exc.value.code == "MAPPING_FIELD_MISSING"


def test_missing_title_field(tmp_path):
    path = _topic(tmp_path, body='topic = "flood-soil-sand"\n')
    with pytest.raises(config.TopicsError) as exc:
        config.load_mapping(path)
    assert exc.value.code == "MAPPING_FIELD_MISSING"


def test_topic_must_equal_dir_name(tmp_path):
    path = _topic(tmp_path, body='topic = "other"\ntitle = "山洪"\n')
    with pytest.raises(config.TopicsError) as exc:
        config.load_mapping(path)
    assert exc.value.code == "MAPPING_TOPIC_MISMATCH"


def test_invalid_theme_id(tmp_path):
    path = _topic(tmp_path, body='topic = "flood-soil-sand"\ntitle = "山洪"\nthemes = ["TH_bad"]\n')
    with pytest.raises(config.TopicsError) as exc:
        config.load_mapping(path)
    assert exc.value.code == "MAPPING_THEME_INVALID"


def test_unknown_field_warns_not_fatal(tmp_path):
    path = _topic(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nfuture_field = 1\n',
    )
    mapping = config.load_mapping(path)
    assert [w["code"] for w in mapping.warnings] == ["UNKNOWN_FIELD"]


def test_duplicate_video_refs_warn(tmp_path):
    path = _topic(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nvideos = ["BV1REx46NEc4", "BV1REx46NEc4"]\n',
    )
    mapping = config.load_mapping(path)
    assert [w["code"] for w in mapping.warnings] == ["DUPLICATE_VIDEO"]

    # 去重后只保留一次，顺序不变
    assert mapping.videos == ("BV1REx46NEc4",)


def test_empty_video_ref_rejected(tmp_path):
    path = _topic(tmp_path, body='topic = "flood-soil-sand"\ntitle = "山洪"\nvideos = ["  "]\n')
    with pytest.raises(config.TopicsError) as exc:
        config.load_mapping(path)
    assert exc.value.code == "MAPPING_VIDEO_INVALID"


def test_malformed_toml(tmp_path):
    path = _topic(tmp_path, body="topic = \n")
    with pytest.raises(config.TopicsError) as exc:
        config.load_mapping(path)
    assert exc.value.code == "MAPPING_TOML_INVALID"


def test_load_all_mappings_reports_missing_mapping(tmp_path):
    _topic(tmp_path, slug="flood-soil-sand")
    # 有入口页、没有 mapping：应报 MAPPING_MISSING，但不阻断其他主题
    other = tmp_path / "topics" / "no-mapping"
    other.mkdir()
    (other / "index.md").write_text("# 主题\n", encoding="utf-8")

    mappings, warnings = config.load_all_mappings(tmp_path / "topics")

    assert [m.slug for m in mappings] == ["flood-soil-sand"]
    assert [w["code"] for w in warnings] == ["MAPPING_MISSING"]


def test_load_all_mappings_reports_missing_index(tmp_path):
    path = _topic(tmp_path, slug="flood-soil-sand")
    (path.parent / "index.md").unlink()

    mappings, warnings = config.load_all_mappings(tmp_path / "topics")

    assert [m.slug for m in mappings] == ["flood-soil-sand"]
    assert [w["code"] for w in warnings] == ["TOPIC_INDEX_MISSING"]


def test_resolve_topics_root_uses_literature_root(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "resolve_literature_root", lambda: tmp_path)
    assert config.resolve_topics_root() == tmp_path / "topics"

# ---------------------------------------------------------------- frontmatter 与扫描
from hydrolitagent.topics import scan  # noqa: E402


def _note(path: Path, body: str) -> Path:
    return _write(path, body)


def test_parse_frontmatter_scalars_and_lists():
    text = (
        "---\n"
        'title: "山洪泥沙"\n'
        "author: 张三\n"
        "duration_s: 3725\n"
        "themes: []\n"
        "tags: [视频笔记, 泥沙]\n"
        "---\n\n正文\n"
    )
    fm = scan.parse_frontmatter(text)

    assert fm["title"] == "山洪泥沙"
    assert fm["author"] == "张三"
    assert fm["duration_s"] == "3725"
    assert fm["themes"] == []
    assert fm["tags"] == ["视频笔记", "泥沙"]


def test_parse_frontmatter_multiline_list():
    text = "---\ntags:\n  - 视频笔记\n  - 泥沙\n---\n正文\n"
    assert scan.parse_frontmatter(text)["tags"] == ["视频笔记", "泥沙"]


def test_parse_frontmatter_missing_returns_empty():
    assert scan.parse_frontmatter("# 没有 frontmatter\n") == {}


def test_scan_videos_matches_bv_from_source_id(tmp_path):
    root = tmp_path
    _note(
        root / "sources" / "videos" / "山洪讲座（BV1REx46NEc4）.md",
        "---\n"
        'title: "山洪讲座"\n'
        "author: 李四\n"
        "source_id: video:BV1REx46NEc4\n"
        "platform: bilibili\n"
        "duration_s: 3725\n"
        "---\n正文\n",
    )
    videos = scan.scan_videos(root)

    assert len(videos) == 1
    video = videos[0]
    assert video.title == "山洪讲座"
    assert video.author == "李四"
    assert video.duration_s == 3725
    assert {"BV1REx46NEc4", "山洪讲座（BV1REx46NEc4）"}.issubset(video.keys)


def test_scan_videos_falls_back_to_bv_in_filename(tmp_path):
    _note(
        tmp_path / "sources" / "videos" / "旧笔记（BV1REx46NEc4）.md",
        "---\ntitle: 旧笔记\n---\n正文\n",
    )
    videos = scan.scan_videos(tmp_path)
    assert "BV1REx46NEc4" in videos[0].keys


def test_scan_videos_old_note_without_frontmatter(tmp_path):
    _note(tmp_path / "sources" / "videos" / "2025-03-14 泥沙讲座.md", "正文\n")
    videos = scan.scan_videos(tmp_path)
    assert videos[0].keys == ("2025-03-14 泥沙讲座",)
    assert videos[0].title == "2025-03-14 泥沙讲座"


def test_scan_videos_parses_duration_string(tmp_path):
    _note(
        tmp_path / "sources" / "videos" / "a.md",
        "---\ntitle: a\nduration_s: \"90\"\n---\n",
    )
    assert scan.scan_videos(tmp_path)[0].duration_s == 90


def test_scan_videos_empty_when_dir_missing(tmp_path):
    assert scan.scan_videos(tmp_path) == ()


def test_scan_video_drafts_reports_unimported(tmp_path):
    draft = tmp_path / "video-notes" / "草稿"
    draft.mkdir(parents=True)
    (draft / "meta.json").write_text(
        '{"id": "BV1REx46NEc4", "title": "草稿", "duration": 120}', encoding="utf-8"
    )
    drafts = scan.scan_video_drafts(tmp_path)
    assert [(d.id, d.title, d.duration_s) for d in drafts] == [("BV1REx46NEc4", "草稿", 120)]


def test_scan_video_drafts_skips_bad_json(tmp_path):
    draft = tmp_path / "video-notes" / "坏"
    draft.mkdir(parents=True)
    (draft / "meta.json").write_text("{", encoding="utf-8")
    assert scan.scan_video_drafts(tmp_path) == ()


def test_scan_theme_pages_collects_th_ids(tmp_path):
    themes = tmp_path / "reading" / "themes"
    themes.mkdir(parents=True)
    (themes / "TH-abc123.md").write_text("# 主题\n", encoding="utf-8")
    (themes / "not-a-theme.md").write_text("# x\n", encoding="utf-8")
    assert scan.scan_theme_pages(tmp_path) == {"TH-abc123": themes / "TH-abc123.md"}


# ---------------------------------------------------------------- 渲染
from hydrolitagent.topics import render  # noqa: E402


def _mapping(tmp_path, body=None):
    return config.load_mapping(_topic(tmp_path, body=body))


def _video(tmp_path, stem, *, title=None, author="", duration=None, keys=None, themes=()):
    return scan.VideoNote(
        title=title or stem,
        author=author,
        duration_s=duration,
        platform="bilibili",
        keys=tuple(keys) if keys is not None else (stem,),
        path=tmp_path / "sources" / "videos" / f"{stem}.md",
        themes=tuple(themes),
    )


def test_render_theme_links_relative(tmp_path):
    mapping = _mapping(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nthemes = ["TH-abc123"]\n',
    )
    result = render.render_topic(mapping, (), {"TH-abc123": tmp_path / "reading/themes/TH-abc123.md"})

    assert "[TH-abc123](../../reading/themes/TH-abc123.md)" in result.text
    assert result.missing_themes == ()


def test_render_video_section_order(tmp_path):
    videos = (
        _video(tmp_path, "a", title="第一", keys=("BV1aaaaaaaaa",)),
        _video(tmp_path, "b", title="第二", keys=("BV1bbbbbbbbb",)),
    )
    mapping = _mapping(
        tmp_path,
        body=(
            'topic = "flood-soil-sand"\n'
            'title = "山洪"\n'
            'videos = ["BV1bbbbbbbbb", "BV1aaaaaaaaa"]\n'
        ),
    )
    result = render.render_topic(mapping, videos, {})

    assert result.text.index("第二") < result.text.index("第一")
    assert result.text.count("sources/videos/") == 2


def test_render_unfiled_sorted(tmp_path):
    videos = (
        _video(tmp_path, "b", title="乙"),
        _video(tmp_path, "a", title="甲"),
    )
    mapping = _mapping(tmp_path)
    result = render.render_topic(mapping, videos, {})

    assert result.text.index("甲") < result.text.index("乙")
    assert "未归类视频" in result.text


def test_render_missing_theme_reported(tmp_path):
    mapping = _mapping(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nthemes = ["TH-missing"]\n',
    )
    result = render.render_topic(mapping, (), {})

    assert result.missing_themes == ("TH-missing",)
    assert "缺失" in result.text


def test_render_missing_video_not_linked(tmp_path):
    mapping = _mapping(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nvideos = ["BV1zzzzzzzzz"]\n',
    )
    result = render.render_topic(mapping, (), {})

    assert result.missing_videos == ("BV1zzzzzzzzz",)
    assert "BV1zzzzzzzzz" in result.text
    assert result.text.count("sources/videos/") == 0


def test_human_duration_formats():
    assert render.human_duration(None) == ""
    assert render.human_duration(9) == "00:09"
    assert render.human_duration(3725) == "01:02:05"


def test_render_is_deterministic(tmp_path):
    mapping = _mapping(tmp_path)
    videos = (_video(tmp_path, "a", title="甲", duration=60),)
    first = render.render_topic(mapping, videos, {}).text
    second = render.render_topic(mapping, videos, {}).text
    assert first == second


def test_render_subtopic_grouping(tmp_path):
    mapping = _mapping(
        tmp_path,
        body=(
            'topic = "flood-soil-sand"\n'
            'title = "山洪"\n'
            "\n"
            "[subtopics.sediment]\n"
            'title = "泥沙输移"\n'
            'videos = ["BV1aaaaaaaaa"]\n'
        ),
    )
    videos = (_video(tmp_path, "a", title="甲", keys=("BV1aaaaaaaaa",)),)
    result = render.render_topic(mapping, videos, {})
    assert "子题：泥沙输移" in result.text


def test_render_frontmatter_theme_conflict(tmp_path):
    mapping = _mapping(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nvideos = ["a"]\n',
    )
    videos = (_video(tmp_path, "a", title="甲", themes=("other-topic",)),)
    result = render.render_topic(mapping, videos, {})
    assert result.conflicts and result.conflicts[0]["code"] == "THEME_CONFLICT"


# ---------------------------------------------------------------- 发布与幂等
from hydrolitagent.topics import publish  # noqa: E402


def _publish_root(tmp_path):
    return tmp_path / "topics"


def test_first_build_writes_generated(tmp_path):
    root = _publish_root(tmp_path)
    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.written == ("a.md",)
    assert result.unchanged == ()
    assert (root / "_generated" / "a.md").read_text(encoding="utf-8") == "hello\n"
    assert (root / "_generated" / ".topics-layer.json").is_file()


def test_second_build_unchanged(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n"})
    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.unchanged == ("a.md",)
    assert result.written == ()


def test_changed_content_rewrites(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n"})
    result = publish.publish(root, {"a.md": "hello again\n"})

    assert result.written == ("a.md",)
    assert (root / "_generated" / "a.md").read_text(encoding="utf-8") == "hello again\n"


def test_removed_topic_cleans_own_file(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n", "b.md": "bye\n"})
    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.removed == ("b.md",)
    assert not (root / "_generated" / "b.md").exists()


def test_manual_edit_not_overwritten(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n"})
    target = root / "_generated" / "a.md"
    target.write_text("手改的内容\n", encoding="utf-8")

    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.dirty == ("a.md",)
    assert target.read_text(encoding="utf-8") == "手改的内容\n"


def test_manual_edit_of_removed_topic_kept(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n", "b.md": "bye\n"})
    (root / "_generated" / "b.md").write_text("手改\n", encoding="utf-8")

    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.dirty == ("b.md",)
    assert (root / "_generated" / "b.md").read_text(encoding="utf-8") == "手改\n"


def test_corrupt_manifest_recovered(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n"})
    (root / "_generated" / ".topics-layer.json").write_text("{", encoding="utf-8")
    (root / "_generated" / "unknown.md").write_text("别人的\n", encoding="utf-8")

    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.unchanged == ("a.md",)
    assert (root / "_generated" / "unknown.md").exists()
    # 清单被重建为当前产物
    assert "a.md" in (root / "_generated" / ".topics-layer.json").read_text(encoding="utf-8")


def test_dry_run_writes_nothing(tmp_path):
    root = _publish_root(tmp_path)
    result = publish.publish(root, {"a.md": "hello\n"}, dry_run=True)

    assert result.written == ("a.md",)
    assert not (root / "_generated").exists()


# ---------------------------------------------------------------- CLI
import json  # noqa: E402

from hydrolitagent.topics import cli  # noqa: E402


def _cli_root(tmp_path, *, body=None):
    root = tmp_path
    _topic(root, body=body)
    _note(
        root / "sources" / "videos" / "讲座（BV1REx46NEc4）.md",
        "---\ntitle: 讲座\nsource_id: video:BV1REx46NEc4\nduration_s: 90\n---\n正文\n",
    )
    themes = root / "reading" / "themes"
    themes.mkdir(parents=True)
    (themes / "TH-abc123.md").write_text("# 主题\n", encoding="utf-8")
    return root


def test_cli_build_json_shape(tmp_path, monkeypatch, capsys):
    root = _cli_root(
        tmp_path,
        body=(
            'topic = "flood-soil-sand"\n'
            'title = "山洪"\n'
            'themes = ["TH-abc123"]\n'
            'videos = ["BV1REx46NEc4"]\n'
        ),
    )
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert report["operation"] == "topics_build"
    assert report["ok"] is True
    assert report["topics"][0]["slug"] == "flood-soil-sand"
    assert report["topics"][0]["videos"] == 1
    assert report["unfiled_videos"] == []
    assert (root / "topics" / "_generated" / "flood-soil-sand.md").is_file()


def test_cli_dry_run_no_write(tmp_path, monkeypatch, capsys):
    root = _cli_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["build", "--dry-run", "--json"])
    capsys.readouterr()

    assert code == 0
    assert not (root / "topics" / "_generated").exists()


def test_cli_exit_0_clean(tmp_path, monkeypatch, capsys):
    root = _cli_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    assert cli.main(["build", "--json"]) == 0
    capsys.readouterr()


def test_cli_exit_2_bad_mapping(tmp_path, monkeypatch, capsys):
    root = tmp_path
    _topic(root, body="topic = \n")
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    assert cli.main(["build", "--json"]) == 2
    capsys.readouterr()


def test_cli_exit_3_broken_link(tmp_path, monkeypatch, capsys):
    root = _cli_root(
        tmp_path,
        body=(
            'topic = "flood-soil-sand"\n'
            'title = "山洪"\n'
            'themes = ["TH-missing"]\n'
        ),
    )
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    assert cli.main(["build", "--json"]) == 3
    capsys.readouterr()


def test_cli_topic_filter(tmp_path, monkeypatch, capsys):
    root = _cli_root(tmp_path)
    other = root / "topics" / "other-topic"
    other.mkdir()
    (other / "index.md").write_text("# 另一个\n", encoding="utf-8")
    (other / "mapping.toml").write_text('topic = "other-topic"\ntitle = "另一个"\n', encoding="utf-8")
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["build", "--topic", "other-topic", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert [t["slug"] for t in report["topics"]] == ["other-topic"]
    assert (root / "topics" / "_generated" / "other-topic.md").exists()


def test_cli_unknown_topic_returns_2(tmp_path, monkeypatch, capsys):
    root = _cli_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    assert cli.main(["build", "--topic", "nope", "--json"]) == 2
    capsys.readouterr()


def test_topics_root_missing_returns_empty_ok(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: tmp_path)

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert report["topics"] == []


def test_cli_topic_filter_preserves_other_outputs(tmp_path, monkeypatch, capsys):
    root = _cli_root(tmp_path)
    other = root / "topics" / "other-topic"
    other.mkdir()
    (other / "index.md").write_text("# 另一个\n", encoding="utf-8")
    (other / "mapping.toml").write_text('topic = "other-topic"\ntitle = "另一个"\n', encoding="utf-8")
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    assert cli.main(["build", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["build", "--topic", "other-topic", "--json"]) == 0
    capsys.readouterr()

    assert (root / "topics" / "_generated" / "flood-soil-sand.md").exists()
    assert (root / "topics" / "_generated" / "other-topic.md").exists()


# ---------------------------------------------------------------- 评审回归（round 1）
def test_manifest_rejects_path_traversal(tmp_path):
    root = _publish_root(tmp_path)
    outside = root / "outside.md"
    root.mkdir(parents=True, exist_ok=True)
    outside.write_text("重要文件\n", encoding="utf-8")
    gen = root / "_generated"
    gen.mkdir(parents=True)
    digest = __import__("hashlib").sha256("重要文件\n".encode()).hexdigest()
    (gen / ".topics-layer.json").write_text(
        json.dumps({"schema_version": 1, "files": {"../outside.md": digest}}),
        encoding="utf-8",
    )

    result = publish.publish(root, {})

    assert outside.read_text(encoding="utf-8") == "重要文件\n"
    assert "../outside.md" not in result.removed


def test_generated_file_non_utf8_reported_dirty(tmp_path):
    root = _publish_root(tmp_path)
    gen = root / "_generated"
    gen.mkdir(parents=True)
    (gen / "a.md").write_bytes("手改\n".encode("gbk"))

    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.dirty == ("a.md",)
    assert (gen / "a.md").read_bytes() == "手改\n".encode("gbk")


def test_dirty_removed_still_reported_next_run(tmp_path):
    root = _publish_root(tmp_path)
    publish.publish(root, {"a.md": "hello\n", "b.md": "bye\n"})
    (root / "_generated" / "b.md").write_text("手改\n", encoding="utf-8")

    first = publish.publish(root, {"a.md": "hello\n"})
    second = publish.publish(root, {"a.md": "hello\n"})

    assert first.dirty == ("b.md",)
    assert second.dirty == ("b.md",)


def test_corrupt_manifest_changed_content_is_dirty(tmp_path):
    root = _publish_root(tmp_path)
    gen = root / "_generated"
    gen.mkdir(parents=True)
    (gen / "a.md").write_text("旧内容\n", encoding="utf-8")
    (gen / ".topics-layer.json").write_text("{", encoding="utf-8")

    result = publish.publish(root, {"a.md": "新内容\n"})

    assert result.dirty == ("a.md",)
    assert (gen / "a.md").read_text(encoding="utf-8") == "旧内容\n"


def test_render_cross_topic_not_unfiled(tmp_path):
    mapping = _mapping(tmp_path)
    videos = (_video(tmp_path, "b", title="乙"),)
    result = render.render_topic(mapping, videos, {}, other_referenced=frozenset({"b"}))
    assert "未归类视频（0）" in result.text


def test_yaml_scalar_quotes_leading_indicator():
    from hydrolitagent.literature.video_notes.assemble import _yaml_scalar

    assert _yaml_scalar("- 泥沙") == '"- 泥沙"'
    assert _yaml_scalar("普通标题") == "普通标题"


def test_parse_frontmatter_unescapes_quoted():
    text = '---\ntitle: "洪水\\"2024\\"规划"\n---\n'
    assert scan.parse_frontmatter(text)["title"] == '洪水"2024"规划'


def test_scan_videos_handles_bom(tmp_path):
    path = tmp_path / "sources" / "videos" / "a.md"
    path.parent.mkdir(parents=True)
    path.write_bytes("﻿---\ntitle: 甲\n---\n".encode("utf-8"))
    assert scan.scan_videos(tmp_path)[0].title == "甲"


def test_cli_topic_scope_ignores_other_topic_warnings(tmp_path, monkeypatch, capsys):
    root = _cli_root(tmp_path)
    wip = root / "topics" / "wip"
    wip.mkdir()
    (wip / "index.md").write_text("# 草稿\n", encoding="utf-8")
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    assert cli.main(["build", "--topic", "flood-soil-sand", "--json"]) == 0
    capsys.readouterr()


def test_cli_not_found_json_shape(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: tmp_path)
    code = cli.main(["build", "--topic", "nope", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    for key in ("operation", "ok", "exit_code", "warnings", "reading_layer"):
        assert key in report


# ---------------------------------------------------------------- 评审回归（round 2）
def test_cli_topic_filter_does_not_report_other_topic_videos(tmp_path, monkeypatch, capsys):
    root = tmp_path
    for slug, bv in (("aaa", "BV1aaaaaaaaa"), ("bbb", "BV1bbbbbbbbb")):
        folder = root / "topics" / slug
        folder.mkdir(parents=True)
        (folder / "index.md").write_text("# 主题\n", encoding="utf-8")
        (folder / "mapping.toml").write_text(
            f'topic = "{slug}"\ntitle = "{slug}"\nvideos = ["{bv}"]\n', encoding="utf-8"
        )
        _note(
            root / "sources" / "videos" / f"{slug}.md",
            f"---\ntitle: {slug}\nsource_id: video:{bv}\n---\n",
        )
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["build", "--topic", "aaa", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert report["unfiled_videos"] == []
    text = (root / "topics" / "_generated" / "aaa.md").read_text(encoding="utf-8")
    assert "未归类视频（0）" in text


def test_cli_orphan_dirty_visible(tmp_path, monkeypatch, capsys):
    root = tmp_path
    for slug in ("aaa", "bbb"):
        folder = root / "topics" / slug
        folder.mkdir(parents=True)
        (folder / "index.md").write_text("# 主题\n", encoding="utf-8")
        (folder / "mapping.toml").write_text(
            f'topic = "{slug}"\ntitle = "{slug}"\n', encoding="utf-8"
        )
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    assert cli.main(["build", "--json"]) == 0
    capsys.readouterr()

    (root / "topics" / "_generated" / "bbb.md").write_text("手改\n", encoding="utf-8")
    import shutil
    shutil.rmtree(root / "topics" / "bbb")

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["dirty"] == ["bbb.md"]


def test_cli_topic_bad_mapping_reports_real_error(tmp_path, monkeypatch, capsys):
    root = tmp_path
    folder = root / "topics" / "aaa"
    folder.mkdir(parents=True)
    (folder / "index.md").write_text("# 主题\n", encoding="utf-8")
    (folder / "mapping.toml").write_text("topic = \n", encoding="utf-8")
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["build", "--topic", "aaa", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "MAPPING_TOML_INVALID"


def test_publish_rejects_generated_path_as_file(tmp_path):
    root = _publish_root(tmp_path)
    root.mkdir(parents=True, exist_ok=True)
    (root / "_generated").write_text("不是目录\n", encoding="utf-8")

    with pytest.raises(config.TopicsError) as exc:
        publish.publish(root, {"a.md": "x\n"})
    assert exc.value.code == "GENERATED_DIR_INVALID"


def test_manifest_ignores_control_char_names(tmp_path):
    root = _publish_root(tmp_path)
    gen = root / "_generated"
    gen.mkdir(parents=True)
    (gen / ".topics-layer.json").write_text(
        json.dumps({"schema_version": 1, "files": {"bad\u0000.md": "x"}}),
        encoding="utf-8",
    )

    result = publish.publish(root, {"a.md": "hello\n"})

    assert result.removed == ()
    assert (gen / "a.md").is_file()


# ---------------------------------------------------------------- 评审回归（round 3）
def test_safe_name_rejects_control_chars_directly(tmp_path):
    assert publish._safe_name("bad\x00.md") is False
    assert publish._safe_name("../outside.md") is False
    gen = tmp_path / "gen"
    gen.mkdir()
    (gen / ".topics-layer.json").write_text(
        json.dumps({"schema_version": 1, "files": {"bad\u0000.md": "x"}}),
        encoding="utf-8",
    )
    assert publish.read_manifest(gen / ".topics-layer.json") == {}


def test_publish_rejects_generated_symlink(tmp_path):
    root = _publish_root(tmp_path)
    root.mkdir(parents=True, exist_ok=True)
    real = root / "real"
    real.mkdir()
    try:
        (root / "_generated").symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")

    with pytest.raises(config.TopicsError) as exc:
        publish.publish(root, {"a.md": "x\n"})
    assert exc.value.code == "GENERATED_DIR_REDIRECTED"


def test_render_duplicate_video_keys_not_unfiled(tmp_path):
    mapping = _mapping(
        tmp_path,
        body='topic = "flood-soil-sand"\ntitle = "山洪"\nvideos = ["BV1X"]\n',
    )
    first = scan.VideoNote(
        title="甲", author="", duration_s=None, platform="bilibili",
        keys=("BV1X",), path=tmp_path / "sources/videos/a.md",
    )
    duplicate = scan.VideoNote(
        title="甲的副本", author="", duration_s=None, platform="bilibili",
        keys=("BV1X",), path=tmp_path / "sources/videos/a-copy.md",
    )
    result = render.render_topic(mapping, (first, duplicate), {})
    assert "未归类视频（0）" in result.text


def test_cli_generated_redirect_json_shape(tmp_path, monkeypatch, capsys):
    root = tmp_path
    folder = root / "topics" / "aaa"
    folder.mkdir(parents=True)
    (folder / "index.md").write_text("# 主题\n", encoding="utf-8")
    (folder / "mapping.toml").write_text('topic = "aaa"\ntitle = "aaa"\n', encoding="utf-8")
    (root / "topics" / "_generated").write_text("不是目录\n", encoding="utf-8")
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "GENERATED_DIR_INVALID"
    assert report["exit_code"] == 2
