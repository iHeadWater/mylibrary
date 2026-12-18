"""主题注册表、素材引用、new/add/remove 的测试。

只测硬约束：路径判型、落点、幂等、退出码与渲染确定性。上一批基础测试在
``test_topics.py``。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hydrolitagent.topics import cli, config, render, scan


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


def _mapping(tmp_path: Path, body: str | None = None):
    return config.load_mapping(_topic(tmp_path, body=body))


def _video(tmp_path: Path, stem: str, *, title: str | None = None, keys=None, themes=()):
    return scan.VideoNote(
        title=title or stem,
        author="",
        duration_s=None,
        platform="bilibili",
        keys=tuple(keys) if keys is not None else (stem,),
        path=tmp_path / "sources" / "videos" / f"{stem}.md",
        themes=tuple(themes),
    )


def _registry(root: Path, body: str) -> Path:
    return _write(root / "topics" / "_registry.toml", body)


def _new_root(tmp_path: Path) -> Path:
    _topic(tmp_path)
    return tmp_path


# ---------------------------------------------------------------- 注册表
def test_load_registry_arbitrary_folder(tmp_path):
    topic_dir = tmp_path / "学习" / "演示"
    topic_dir.mkdir(parents=True)
    (topic_dir / "index.md").write_text("# 演示\n", encoding="utf-8")
    _write(topic_dir / "mapping.toml", 'topic = "demo"\ntitle = "演示"\n')
    _registry(
        tmp_path,
        'schema_version = 1\n\n[[topics]]\nslug = "demo"\npath = "学习/演示"\n',
    )

    mappings, warnings = config.load_all_mappings(tmp_path / "topics", vault_root=tmp_path)

    assert [m.slug for m in mappings] == ["demo"]
    assert mappings[0].path.parent == topic_dir
    assert warnings == ()


def test_registry_duplicate_with_implicit_topic(tmp_path):
    _topic(tmp_path, slug="demo", body='topic = "demo"\ntitle = "演示"\n')
    _registry(
        tmp_path,
        'schema_version = 1\n\n[[topics]]\nslug = "demo"\npath = "topics/demo"\n',
    )

    mappings, warnings = config.load_all_mappings(tmp_path / "topics", vault_root=tmp_path)

    assert len(mappings) == 1
    assert any(w["code"] == "TOPIC_DUPLICATE_SLUG" for w in warnings)


def test_registry_path_outside_vault_rejected(tmp_path):
    _registry(
        tmp_path,
        'schema_version = 1\n\n[[topics]]\nslug = "demo"\npath = "../outside"\n',
    )
    with pytest.raises(config.TopicsError) as exc:
        config.load_registry(tmp_path / "topics", tmp_path)
    assert exc.value.code == "REGISTRY_PATH_OUTSIDE"


def test_registry_missing_path_warns(tmp_path):
    _registry(
        tmp_path,
        'schema_version = 1\n\n[[topics]]\nslug = "demo"\npath = "没有这个目录"\n',
    )
    entries, warnings = config.load_registry(tmp_path / "topics", tmp_path)
    assert entries == ()
    assert [w["code"] for w in warnings] == ["REGISTRY_PATH_MISSING"]


def test_registry_version_unsupported(tmp_path):
    _registry(tmp_path, "schema_version = 2\n")
    with pytest.raises(config.TopicsError) as exc:
        config.load_registry(tmp_path / "topics", tmp_path)
    assert exc.value.code == "REGISTRY_VERSION_UNSUPPORTED"


# ---------------------------------------------------------------- refs
def test_load_refs_kinds_and_labels(tmp_path):
    path = _write(
        tmp_path / "refs.toml",
        '[[ref]]\nkind = "file"\nvalue = "sources/notes/a.md"\ntitle = "笔记"\nsub = "week1"\n'
        '[[ref]]\nkind = "link"\nvalue = "https://example.com"\n'
        '[[ref]]\nkind = "video"\nvalue = "BV1REx46NEc4"\n',
    )
    refs, warnings = config.load_refs(path)

    assert [(r.kind, r.value) for r in refs] == [
        ("file", "sources/notes/a.md"),
        ("link", "https://example.com"),
        ("video", "BV1REx46NEc4"),
    ]
    assert refs[0].title == "笔记" and refs[0].sub == "week1"
    assert warnings == ()

    roundtrip = config.render_refs(refs)
    again, _ = config.load_refs(_write(tmp_path / "refs2.toml", roundtrip))
    assert again == refs


def test_ref_file_must_be_relative(tmp_path):
    for value in ("D:/x.pdf", "/abs.pdf", "https://example.com/a.pdf"):
        path = _write(tmp_path / "refs.toml", f'[[ref]]\nkind = "file"\nvalue = "{value}"\n')
        with pytest.raises(config.TopicsError) as exc:
            config.load_refs(path)
        assert exc.value.code == "REF_INVALID"


def test_ref_link_must_be_http(tmp_path):
    path = _write(tmp_path / "refs.toml", '[[ref]]\nkind = "link"\nvalue = "ftp://x"\n')
    with pytest.raises(config.TopicsError) as exc:
        config.load_refs(path)
    assert exc.value.code == "REF_INVALID"


def test_duplicate_refs_deduped(tmp_path):
    path = _write(
        tmp_path / "refs.toml",
        '[[ref]]\nkind = "link"\nvalue = "https://a"\n'
        '[[ref]]\nkind = "link"\nvalue = "https://a"\n',
    )
    refs, warnings = config.load_refs(path)
    assert len(refs) == 1
    assert [w["code"] for w in warnings] == ["DUPLICATE_REF"]


# ---------------------------------------------------------------- 素材扫描
def test_scan_materials_recursive_and_sorted(tmp_path):
    topic_dir = tmp_path / "topic"
    _write(topic_dir / "materials" / "b.pdf", "b")
    _write(topic_dir / "materials" / "a.pdf", "a")
    _write(topic_dir / "materials" / "week1" / "c.pdf", "c")
    _write(topic_dir / "materials" / ".hidden.pdf", "h")

    items = scan.scan_materials(topic_dir)

    assert [item.rel for item in items] == ["a.pdf", "b.pdf", "week1/c.pdf"]
    assert [item.group for item in items] == ["", "", "week1"]


def test_resolve_refs_statuses(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "sources").mkdir()
    _write(vault / "sources" / "ok.md", "x")
    outside = _write(tmp_path / "outside.md", "secret")
    link = vault / "escape.md"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")

    refs = (
        config.Ref("file", "sources/ok.md"),
        config.Ref("file", "sources/missing.md"),
        config.Ref("file", "escape.md"),
    )
    resolved = scan.resolve_refs(vault, refs)

    assert [item.status for item in resolved] == ["ok", "missing", "outside"]


# ---------------------------------------------------------------- 渲染
def test_render_materials_links_and_backlink(tmp_path):
    mapping = _mapping(tmp_path)
    topic_dir = mapping.path.parent
    _write(topic_dir / "materials" / "week1" / "讲义.pdf", "x")
    _write(tmp_path / "sources" / "notes" / "reading.md", "x")
    refs, _ = config.load_refs(
        _write(
            topic_dir / "refs.toml",
            '[[ref]]\nkind = "file"\nvalue = "sources/notes/reading.md"\ntitle = "阅读清单"\n'
            '[[ref]]\nkind = "link"\nvalue = "https://example.com/t"\ntitle = "教程"\n',
        )
    )
    resolved = scan.resolve_refs(tmp_path, refs)
    result = render.render_topic(
        mapping,
        (),
        {},
        generated_dir=tmp_path / "topics" / "_generated",
        materials=scan.scan_materials(topic_dir),
        file_refs=tuple(r for r in resolved if isinstance(r, scan.ResolvedFileRef)),
        link_refs=tuple(r for r in resolved if isinstance(r, config.Ref) and r.kind == "link"),
    )

    assert "## 资料（2）" in result.text
    assert "### week1" in result.text
    assert "阅读清单" in result.text
    assert "## 链接（1）" in result.text
    assert "[教程](<https://example.com/t>)" in result.text
    assert "../flood-soil-sand/index.md" in result.text
    assert result.material_count == 2


def test_render_missing_file_reported(tmp_path):
    mapping = _mapping(tmp_path, body='topic = "flood-soil-sand"\ntitle = "山洪"\n')
    resolved = scan.resolve_refs(tmp_path, (config.Ref("file", "sources/nope.md"),))
    result = render.render_topic(mapping, (), {}, file_refs=tuple(resolved))
    assert result.missing_files == ("sources/nope.md",)
    assert "缺失文件引用" in result.text


def test_render_no_index_omits_backlink(tmp_path):
    mapping = _mapping(tmp_path)
    (mapping.path.parent / "index.md").unlink()
    result = render.render_topic(mapping, (), {})
    assert "学习路线" not in result.text


def test_render_video_refs(tmp_path):
    mapping = _mapping(tmp_path, body='topic = "flood-soil-sand"\ntitle = "山洪"\n')
    video = _video(tmp_path, "a", title="甲", keys=("BV1aaaaaaaaa",))
    result = render.render_topic(
        mapping,
        (video,),
        {},
        video_refs=(config.Ref("video", "BV1aaaaaaaaa", sub="week1"),),
    )
    assert "甲" in result.text
    assert "子题：week1" in result.text
    assert result.missing_videos == ()


# ---------------------------------------------------------------- CLI new
def test_cli_new_default_scaffold(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["new", "demo-learn", "--title", "演示学习", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    target = root / "topics" / "demo-learn"
    assert (target / "mapping.toml").is_file()
    assert (target / "refs.toml").is_file()
    assert "学习路线" in (target / "index.md").read_text(encoding="utf-8")
    assert (root / "topics" / "_generated" / "demo-learn.md").is_file()
    assert report["created"] == ["index.md", "mapping.toml", "refs.toml"]


def test_cli_new_path_registers(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(
        ["new", "demo-learn", "--title", "演示", "--path", "学习/演示", "--json"]
    )
    capsys.readouterr()

    assert code == 0
    registry = (root / "topics" / "_registry.toml").read_text(encoding="utf-8")
    assert 'slug = "demo-learn"' in registry
    assert 'path = "学习/演示"' in registry
    assert (root / "topics" / "_generated" / "demo-learn.md").is_file()


def test_cli_vault_override_keeps_topic_in_other_vault(tmp_path, capsys):
    other = tmp_path / "other-vault"
    other.mkdir()

    code = cli.main(
        [
            "new",
            "demo-learn",
            "--title",
            "演示",
            "--path",
            "学习/演示",
            "--vault",
            str(other),
            "--json",
        ]
    )
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert report["path"] == str(other / "学习" / "演示")
    assert (other / "学习" / "演示" / "mapping.toml").is_file()
    assert (other / "topics" / "_registry.toml").is_file()
    assert (other / "topics" / "_generated" / "demo-learn.md").is_file()


def test_cli_new_refuses_existing(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["new", "flood-soil-sand", "--title", "重复", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "TOPIC_EXISTS"


def test_cli_new_keeps_existing_index(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    folder = root / "topics" / "demo-learn"
    folder.mkdir(parents=True)
    (folder / "index.md").write_text("# 我自己的路线\n", encoding="utf-8")

    cli.main(["new", "demo-learn", "--title", "演示", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert (folder / "index.md").read_text(encoding="utf-8") == "# 我自己的路线\n"
    assert "index.md" in report["kept"]


def test_cli_new_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["new", "demo-learn", "--title", "演示", "--dry-run", "--json"])
    capsys.readouterr()

    assert code == 0
    assert not (root / "topics" / "demo-learn").exists()


# ---------------------------------------------------------------- CLI add
def test_cli_add_copies_local_file(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    source = _write(root / "incoming" / "讲义.pdf", "pdf")

    code = cli.main(["add", "flood-soil-sand", str(source), "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 0
    assert report["action"] == "copied"
    copied = root / "topics" / "flood-soil-sand" / "materials" / "讲义.pdf"
    assert copied.read_text(encoding="utf-8") == "pdf"
    text = (root / "topics" / "_generated" / "flood-soil-sand.md").read_text(encoding="utf-8")
    assert "资料（1）" in text and "讲义.pdf" in text


def test_cli_add_dest_outside_materials_writes_ref(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    source = _write(root / "incoming" / "a.pdf", "pdf")

    code = cli.main(["add", "flood-soil-sand", str(source), "--dest", "assets", "--json"])
    capsys.readouterr()

    assert code == 0
    refs = (root / "topics" / "flood-soil-sand" / "refs.toml").read_text(encoding="utf-8")
    assert 'value = "topics/flood-soil-sand/assets/a.pdf"' in refs


def test_cli_add_link_existing_vault_file(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    source = _write(root / "sources" / "notes" / "reading.md", "x")

    cli.main(["add", "flood-soil-sand", str(source), "--link", "--json"])
    capsys.readouterr()

    refs = (root / "topics" / "flood-soil-sand" / "refs.toml").read_text(encoding="utf-8")
    assert 'kind = "file"' in refs
    assert 'value = "sources/notes/reading.md"' in refs


def test_cli_add_url_and_duplicate(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    cli.main(["add", "flood-soil-sand", "https://example.com/t", "--title", "教程", "--json"])
    first = json.loads(capsys.readouterr().out)
    cli.main(["add", "flood-soil-sand", "https://example.com/t", "--json"])
    second = json.loads(capsys.readouterr().out)

    assert first["action"] == "added"
    assert second["action"] == "unchanged"


def test_cli_add_bv_registers_video_ref(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    cli.main(["add", "flood-soil-sand", "BV1REx46NEc4", "--json"])
    capsys.readouterr()

    refs = (root / "topics" / "flood-soil-sand" / "refs.toml").read_text(encoding="utf-8")
    assert 'kind = "video"' in refs
    text = (root / "topics" / "_generated" / "flood-soil-sand.md").read_text(encoding="utf-8")
    assert "缺失视频引用：BV1REx46NEc4" in text


def test_cli_add_unknown_sub_warns(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    source = _write(root / "incoming" / "a.pdf", "pdf")

    cli.main(["add", "flood-soil-sand", str(source), "--sub", "nope", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert any(w["code"] == "SUBTOPIC_UNKNOWN" for w in report["warnings"])


def test_cli_add_source_not_found(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["add", "flood-soil-sand", "./不存在.pdf", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "SOURCE_NOT_FOUND"


def test_cli_add_move(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    source = _write(root / "incoming" / "a.pdf", "pdf")

    cli.main(["add", "flood-soil-sand", str(source), "--move", "--json"])
    capsys.readouterr()

    assert not source.exists()
    assert (root / "topics" / "flood-soil-sand" / "materials" / "a.pdf").is_file()


# ---------------------------------------------------------------- CLI remove
def test_cli_remove_material_to_trash(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    material = _write(root / "topics" / "flood-soil-sand" / "materials" / "a.pdf", "pdf")

    code = cli.main(["remove", "flood-soil-sand", "a.pdf", "--json"])
    capsys.readouterr()

    assert code == 0
    assert not material.exists()
    assert (root / ".trash" / "flood-soil-sand" / "a.pdf").is_file()
    text = (root / "topics" / "_generated" / "flood-soil-sand.md").read_text(encoding="utf-8")
    assert "资料（0）" in text


def test_cli_remove_ref(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    refs_path = root / "topics" / "flood-soil-sand" / "refs.toml"
    refs_path.write_text(
        '[[ref]]\nkind = "link"\nvalue = "https://example.com"\n', encoding="utf-8"
    )

    code = cli.main(["remove", "flood-soil-sand", "https://example.com", "--json"])
    capsys.readouterr()

    assert code == 0
    assert "example.com" not in refs_path.read_text(encoding="utf-8")


def test_cli_remove_not_found(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(["remove", "flood-soil-sand", "没有.pdf", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "MATERIAL_NOT_FOUND"


def test_cli_remove_dry_run_keeps_file(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    material = _write(root / "topics" / "flood-soil-sand" / "materials" / "a.pdf", "pdf")

    code = cli.main(["remove", "flood-soil-sand", "a.pdf", "--dry-run", "--json"])
    capsys.readouterr()

    assert code == 0
    assert material.is_file()
    assert not (root / ".trash").exists()


# ---------------------------------------------------------------- 错误路径
def test_cli_build_bad_refs_exit_2(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    _write(root / "topics" / "flood-soil-sand" / "refs.toml", "ref = \n")

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert any(w["code"] == "REFS_TOML_INVALID" for w in report["warnings"])


def test_cli_build_bad_registry_exit_2(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    _write(root / "topics" / "_registry.toml", "schema_version = 9\n")

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "REGISTRY_VERSION_UNSUPPORTED"


def test_cli_add_directory_rejected(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    folder = root / "incoming"
    folder.mkdir()

    code = cli.main(["add", "flood-soil-sand", str(folder), "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "SOURCE_NOT_FILE"


def test_cli_new_path_preserves_other_registry_entries(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    _registry(
        root,
        'schema_version = 1\n\n[[topics]]\nslug = "broken"\npath = "还没有这个目录"\n',
    )

    cli.main(
        ["new", "demo-learn", "--title", "演示", "--path", "学习/演示", "--json"]
    )
    capsys.readouterr()

    registry = (root / "topics" / "_registry.toml").read_text(encoding="utf-8")
    assert 'slug = "broken"' in registry
    assert 'slug = "demo-learn"' in registry


# ---------------------------------------------------------------- 评审回归
def test_ref_parent_segment_rejected(tmp_path):
    path = _write(
        tmp_path / "refs.toml", '[[ref]]\nkind = "file"\nvalue = "../private/x.md"\n'
    )
    with pytest.raises(config.TopicsError) as exc:
        config.load_refs(path)
    assert exc.value.code == "REF_INVALID"


def test_cli_build_symlink_escape_exit_2(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    root.mkdir()
    _topic(root)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    outside = _write(tmp_path / "secret.md", "x")
    link = root / "secret.md"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")
    _write(
        root / "topics" / "flood-soil-sand" / "refs.toml",
        '[[ref]]\nkind = "file"\nvalue = "secret.md"\n',
    )

    code = cli.main(["build", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert any(w["code"] == "FILE_OUTSIDE_VAULT" for w in report["warnings"])
    assert report["topics"][0]["outside_files"] == ["secret.md"]


def test_cli_new_path_duplicate_implicit_rejected(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(
        ["new", "flood-soil-sand", "--title", "重复", "--path", "学习/重复", "--json"]
    )
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "TOPIC_EXISTS"
    assert not (root / "学习" / "重复").exists()


def test_cli_new_path_rejects_generated_dir(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(
        ["new", "demo", "--title", "演示", "--path", "topics/_generated/demo", "--json"]
    )
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "TOPIC_PATH_INVALID"


def test_cli_io_error_reported(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    def boom(*args, **kwargs):
        raise OSError("磁盘只读")

    monkeypatch.setattr(cli, "atomic_write_text", boom)
    code = cli.main(["new", "demo", "--title", "演示", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "IO_ERROR"


def test_cli_add_dry_run_validates_dest(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    source = _write(root / "incoming" / "a.pdf", "pdf")

    code = cli.main(
        [
            "add",
            "flood-soil-sand",
            str(source),
            "--dest",
            str(tmp_path.parent / "outside"),
            "--dry-run",
            "--json",
        ]
    )
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "PATH_OUTSIDE_VAULT"
    assert source.is_file()


def test_cli_add_url_with_dest_rejected(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)

    code = cli.main(
        ["add", "flood-soil-sand", "https://example.com", "--dest", "x", "--json"]
    )
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "SOURCE_ARGS_UNSUPPORTED"


def test_cli_add_move_symlink_rejected(tmp_path, monkeypatch, capsys):
    root = _new_root(tmp_path)
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)
    real = _write(root / "incoming" / "real.pdf", "pdf")
    link = root / "incoming" / "link.pdf"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不允许创建符号链接")

    code = cli.main(["add", "flood-soil-sand", str(link), "--move", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert code == 2
    assert report["error"] == "SOURCE_IS_LINK"


def test_scan_materials_skips_junction(tmp_path):
    import subprocess
    import sys

    if sys.platform != "win32":
        pytest.skip("junction 只在 Windows 上")
    topic_dir = tmp_path / "topic"
    outside = tmp_path / "outside"
    _write(outside / "secret.txt", "x")
    materials = topic_dir / "materials"
    materials.mkdir(parents=True)
    junction = materials / "linked"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
    )
    if created.returncode != 0:
        pytest.skip("无法创建 junction")
    try:
        assert scan.scan_materials(topic_dir) == ()
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junction)], capture_output=True)
