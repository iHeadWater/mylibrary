"""Topic location catalog and read-only lookup contracts.

These tests are the TDD contract for the topic-location work:

* ``topics build`` persists a complete, deterministic, vault-relative catalog
  (``_topics.json`` + ``_topics.md``) and keeps it independent of any machine;
* ``topics list`` / ``topics show`` are read-only, work without a catalog, and
  expose resolved locations plus the first-time build hint;
* privacy/isolation: no absolute paths in stored files, no writes from read
  commands, and two vaults never leak into each other.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import getpass
from pathlib import Path

import pytest

from hydrolitagent.topics import cli, config


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _topic(
    root: Path,
    slug: str = "demo",
    title: str = "演示",
    *,
    folder: str | None = None,
    body: str | None = None,
) -> Path:
    topic_folder = root / (folder or f"topics/{slug}")
    topic_folder.mkdir(parents=True, exist_ok=True)
    (topic_folder / "index.md").write_text(f"# {title}\n", encoding="utf-8")
    if body is None:
        body = f'topic = "{slug}"\ntitle = "{title}"\n'
    _write(topic_folder / "mapping.toml", body)
    return topic_folder


def _registry(root: Path, *entries: tuple[str, str]) -> None:
    lines = ["schema_version = 1", ""]
    for slug, path in entries:
        lines += ["[[topics]]", f'slug = "{slug}"', f'path = "{path}"', ""]
    _write(root / "topics" / "_registry.toml", "\n".join(lines))


def _set_root(monkeypatch, root: Path) -> None:
    monkeypatch.setattr(cli, "resolve_literature_root", lambda: root)


def _run(capsys, *args: str) -> tuple[int, str, str]:
    code = cli.main(list(args))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _json(capsys, *args: str) -> tuple[int, dict, str]:
    code, out, err = _run(capsys, *args)
    try:
        report = json.loads(out)
    except json.JSONDecodeError:
        pytest.fail(f"expected JSON output, got stdout={out!r} stderr={err!r}")
    return code, report, err


def _catalog_files(root: Path) -> tuple[Path, Path]:
    gen = root / "topics" / "_generated"
    return gen / "_topics.json", gen / "_topics.md"


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _assert_no_local_path(text: str, *roots: Path) -> None:
    for root in roots:
        assert str(root) not in text
        assert root.as_posix() not in text
    assert not re.search(r"[A-Za-z]:[\\/]", text), "stored catalog leaked a drive-letter path"
    username = getpass.getuser()
    if username and len(username) >= 3:
        assert username not in text, "stored catalog leaked the current username"
    assert not re.search(r"\b\d{4}-\d{2}-\d{2}\b", text), "stored catalog leaked a date"


# ---------------------------------------------------------------- catalog
def test_build_writes_complete_catalog_with_relative_paths(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _topic(root, "beta", "乙")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "build", "--json")

    assert code == 0
    assert report["catalog"] == {"markdown": "_topics.md", "json": "_topics.json"}
    by_slug = {entry["slug"]: entry for entry in report["topics"]}
    assert by_slug["alpha"]["path_rel"] == "topics/alpha"
    assert Path(by_slug["alpha"]["path"]).resolve() == (root / "topics" / "alpha").resolve()
    assert by_slug["alpha"]["registered"] is False

    json_path, md_path = _catalog_files(root)
    assert json_path.is_file()
    assert md_path.is_file()
    raw_json = json_path.read_text(encoding="utf-8")
    catalog = json.loads(raw_json)
    assert catalog["schema_version"] == 1
    assert [entry["slug"] for entry in catalog["topics"]] == ["alpha", "beta"]
    assert catalog["topics"][0] == {
        "slug": "alpha",
        "title": "甲",
        "path": "topics/alpha",
        "registered": False,
        "mapping": "topics/alpha/mapping.toml",
        "index": "topics/alpha/index.md",
        "generated": "topics/_generated/alpha.md",
    }
    _assert_no_local_path(raw_json, root)

    md = md_path.read_text(encoding="utf-8")
    assert "# 主题目录" in md
    assert "自动生成" in md
    for needle in ("alpha", "甲", "topics/alpha", "默认位置", "../alpha/index.md", "alpha.md"):
        assert needle in md
    _assert_no_local_path(md, root)

    page = (root / "topics" / "_generated" / "alpha.md").read_text(encoding="utf-8")
    assert "全部主题" in page
    assert "_topics.md" in page


def test_catalog_does_not_store_material_content_or_links(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    folder = _topic(root, "demo", "演示")
    _write(folder / "materials" / "secret-notes.txt", "私有材料\n")
    _write(
        folder / "refs.toml",
        '[[ref]]\nkind = "link"\nvalue = "https://secret.example/private"\ntitle = "私密链接"\n',
    )
    _set_root(monkeypatch, root)

    code, _, _ = _json(capsys, "build", "--json")

    assert code == 0
    json_path, md_path = _catalog_files(root)
    raw_json = json_path.read_text(encoding="utf-8")
    raw_md = md_path.read_text(encoding="utf-8")
    catalog = json.loads(raw_json)
    assert set(catalog) == {"schema_version", "topics"}
    assert set(catalog["topics"][0]) == {
        "slug",
        "title",
        "path",
        "registered",
        "mapping",
        "index",
        "generated",
    }
    for text in (raw_json, raw_md):
        assert "secret-notes.txt" not in text
        assert "https://secret.example/private" not in text
        assert "私密链接" not in text


def test_catalog_marks_registered_location(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _topic(root, "demo", "外部主题", folder="学习/演示")
    _registry(root, ("demo", "学习/演示"))
    _set_root(monkeypatch, root)

    mappings, warnings = config.load_all_mappings(root / "topics", vault_root=root)
    assert warnings == ()
    by_slug = {mapping.slug: mapping for mapping in mappings}
    assert by_slug["alpha"].registered is False
    assert by_slug["demo"].registered is True

    code, _, _ = _json(capsys, "build", "--json")
    assert code == 0

    catalog = json.loads(_catalog_files(root)[0].read_text(encoding="utf-8"))
    demo = next(entry for entry in catalog["topics"] if entry["slug"] == "demo")
    assert demo["path"] == "学习/演示"
    assert demo["registered"] is True
    assert demo["mapping"] == "学习/演示/mapping.toml"
    assert demo["index"] == "学习/演示/index.md"
    assert demo["generated"] == "topics/_generated/demo.md"
    md = _catalog_files(root)[1].read_text(encoding="utf-8")
    assert "登记位置" in md
    assert "../../学习/演示/index.md" in md


def test_catalog_missing_index_is_null_and_not_linked(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    folder = _topic(root, "noindex", "无入口")
    (folder / "index.md").unlink()
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "build", "--json")

    assert code == 0
    assert any(warning["code"] == "TOPIC_INDEX_MISSING" for warning in report["warnings"])
    entry = json.loads(_catalog_files(root)[0].read_text(encoding="utf-8"))["topics"][0]
    assert entry["index"] is None
    md = _catalog_files(root)[1].read_text(encoding="utf-8")
    assert "../noindex/index.md" not in md
    assert "noindex" in md


def test_build_topic_filter_still_writes_full_catalog(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _topic(root, "beta", "乙")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "build", "--topic", "alpha", "--json")

    assert code == 0
    assert [entry["slug"] for entry in report["topics"]] == ["alpha"]
    catalog = json.loads(_catalog_files(root)[0].read_text(encoding="utf-8"))
    assert [entry["slug"] for entry in catalog["topics"]] == ["alpha", "beta"]
    assert (root / "topics" / "_generated" / "alpha.md").is_file()
    assert (root / "topics" / "_generated" / "beta.md").exists() is False
    md = _catalog_files(root)[1].read_text(encoding="utf-8")
    assert "(<alpha.md>)" in md
    assert "(<beta.md>)" not in md
    code, _, _ = _json(capsys, "build", "--json")
    assert code == 0
    md = _catalog_files(root)[1].read_text(encoding="utf-8")
    assert "(<beta.md>)" in md


def test_build_dry_run_does_not_write_catalog(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "build", "--dry-run", "--json")

    assert code == 0
    assert report["dry_run"] is True
    assert not (root / "topics" / "_generated").exists()


def test_manual_catalog_edit_is_reported_dirty(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _set_root(monkeypatch, root)
    assert _json(capsys, "build", "--json")[0] == 0
    json_path, _ = _catalog_files(root)
    json_path.write_text("手改\n", encoding="utf-8")

    code, report, _ = _json(capsys, "build", "--json")

    assert code == 2
    assert "_topics.json" in report["dirty"]
    assert json_path.read_text(encoding="utf-8") == "手改\n"


def test_catalog_names_do_not_collide_with_slug_pages(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "index", "索引主题")
    _topic(root, "topics", "主题")
    _set_root(monkeypatch, root)

    code, _, _ = _json(capsys, "build", "--json")

    assert code == 0
    gen = root / "topics" / "_generated"
    assert (gen / "_topics.json").is_file()
    assert (gen / "_topics.md").is_file()
    assert (gen / "index.md").is_file()
    assert (gen / "topics.md").is_file()
    catalog = json.loads((gen / "_topics.json").read_text(encoding="utf-8"))
    assert [entry["slug"] for entry in catalog["topics"]] == ["index", "topics"]


# ---------------------------------------------------------------- list / show
def test_list_json_shape_and_build_hint(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "demo", "演示")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "list", "--json")

    assert code == 0
    assert report["operation"] == "topics_list"
    assert report["ok"] is True
    assert Path(report["vault"]).resolve() == root.resolve()
    assert Path(report["topics_root"]).resolve() == (root / "topics").resolve()
    assert report["catalog_exists"] is False
    assert report["exit_code"] == 0
    entry = report["topics"][0]
    assert entry["slug"] == "demo"
    assert entry["title"] == "演示"
    assert entry["path_rel"] == "topics/demo"
    assert Path(entry["path"]).resolve() == (root / "topics" / "demo").resolve()
    assert entry["registered"] is False
    assert entry["mapping"] == str((root / "topics" / "demo" / "mapping.toml").resolve())
    assert entry["index"] == str((root / "topics" / "demo" / "index.md").resolve())
    assert entry["index_exists"] is True
    assert entry["generated"] == str(
        (root / "topics" / "_generated" / "demo.md").resolve()
    )
    assert entry["generated_exists"] is False
    assert not (root / "topics" / "_generated").exists()

    code, out, _ = _run(capsys, "list")
    assert code == 0
    assert "demo" in out
    assert "topics/demo" in out
    assert "演示" in out
    assert "topics build" in out
    assert not (root / "topics" / "_generated").exists()

    code, report, _ = _json(capsys, "build", "--json")
    assert code == 0
    code, report, _ = _json(capsys, "list", "--json")
    assert code == 0
    assert report["catalog_exists"] is True
    assert report["topics"][0]["generated_exists"] is True
    code, out, _ = _run(capsys, "list")
    assert code == 0
    assert "topics build" not in out


def test_show_exposes_catalog_exists_and_missing_catalog_hint(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "vault"
    _topic(root, "demo", "演示")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "show", "demo", "--json")
    assert code == 0
    assert report["catalog_exists"] is False
    assert report["generated_exists"] is False

    code, out, _ = _run(capsys, "show", "demo")
    assert code == 0
    assert "topics build" in out
    assert not (root / "topics" / "_generated").exists()

    assert _json(capsys, "build", "--json")[0] == 0
    code, report, _ = _json(capsys, "show", "demo", "--json")
    assert code == 0
    assert report["catalog_exists"] is True
    code, out, _ = _run(capsys, "show", "demo")
    assert code == 0
    assert "topics build" not in out


def test_list_does_not_write_and_show_does_not_write(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "demo", "演示")
    _set_root(monkeypatch, root)
    before = _snapshot(root)

    for args in (
        ("list", "--json"),
        ("list",),
        ("show", "demo", "--json"),
        ("show", "demo"),
    ):
        code, _, _ = _run(capsys, *args)
        assert code == 0

    assert _snapshot(root) == before
    assert not (root / "topics" / "_generated").exists()


def test_show_json_paths_metadata_and_errors(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    folder = _topic(
        root,
        "demo",
        "演示",
        body=(
            'topic = "demo"\n'
            'title = "演示"\n'
            'themes = ["TH-abc123"]\n'
            'videos = ["BV1REx46NEc4"]\n'
            "\n"
            "[subtopics.week1]\n"
            'title = "第一周"\n'
            'videos = ["BV1REx46NEc4"]\n'
        ),
    )
    _write(folder / "refs.toml", '[[ref]]\nkind = "link"\nvalue = "https://example.com"\n')
    _write(folder / "materials" / "notes.txt", "笔记\n")
    _write(root / "reading" / "themes" / "TH-abc123.md", "# 主题页\n")
    _set_root(monkeypatch, root)
    assert _json(capsys, "build", "--json")[0] == 0

    code, report, _ = _json(capsys, "show", "demo", "--json")

    assert code == 0
    assert report["operation"] == "topics_show"
    assert report["ok"] is True
    assert report["slug"] == "demo"
    assert report["title"] == "演示"
    assert report["path_rel"] == "topics/demo"
    assert Path(report["path"]).resolve() == folder.resolve()
    assert report["registered"] is False
    assert report["mapping"] == str((folder / "mapping.toml").resolve())
    assert report["index"] == str((folder / "index.md").resolve())
    assert report["index_exists"] is True
    assert report["refs"] == str((folder / "refs.toml").resolve())
    assert report["refs_exists"] is True
    assert report["materials"] == str((folder / "materials").resolve())
    assert report["materials_exists"] is True
    assert report["generated"] == str(
        (root / "topics" / "_generated" / "demo.md").resolve()
    )
    assert report["generated_exists"] is True
    assert report["themes"] == ["TH-abc123"]
    assert report["videos"] == ["BV1REx46NEc4"]
    assert report["subtopics"] == [{"slug": "week1", "title": "第一周"}]
    assert report["warnings"] == []
    assert report["exit_code"] == 0

    code, report, _ = _json(capsys, "show", "nope", "--json")
    assert code == 2
    assert report["operation"] == "topics_show"
    assert report["ok"] is False
    assert report["error"] == "TOPIC_NOT_FOUND"
    assert report["slug"] == "nope"
    assert report["warnings"] == []
    assert report["exit_code"] == 2

    code, report, _ = _json(capsys, "show", "../bad", "--json")
    assert code == 2
    assert report["error"] == "TOPIC_INVALID"


def test_show_bad_mapping_and_warning_filtering(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "demo", "演示")
    _topic(root, "bad", "坏主题", body='title = "坏主题"\n')
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "show", "demo", "--json")
    assert code == 0
    assert report["warnings"] == []

    code, report, _ = _json(capsys, "show", "bad", "--json")
    assert code == 2
    assert report["ok"] is False
    assert report["error"] == "MAPPING_FIELD_MISSING"
    assert any(warning["code"] == "MAPPING_FIELD_MISSING" for warning in report["warnings"])


def test_show_accepts_non_pattern_default_folder_slugs(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "学习", "中文目录")
    _topic(root, "Normal-1", "大写目录")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "list", "--json")
    assert code == 0
    assert [entry["slug"] for entry in report["topics"]] == ["Normal-1", "学习"]

    assert _json(capsys, "build", "--json")[0] == 0
    for slug in ("学习", "Normal-1"):
        code, report, _ = _json(capsys, "show", slug, "--json")
        assert code == 0
        assert report["slug"] == slug
        assert report["index_exists"] is True
        assert report["generated_exists"] is True


def test_redirected_topic_dir_is_a_config_error_not_a_crash(tmp_path, monkeypatch, capsys):
    import subprocess
    import sys

    if sys.platform != "win32":
        pytest.skip("junction 只在 Windows 上")
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    external = tmp_path / "external-topic"
    external.mkdir(parents=True)
    (external / "index.md").write_text("# 外部\n", encoding="utf-8")
    (external / "mapping.toml").write_text(
        'topic = "linked"\ntitle = "外部"\n', encoding="utf-8"
    )
    topics_dir = root / "topics"
    topics_dir.mkdir(parents=True, exist_ok=True)
    junction = topics_dir / "linked"
    created = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(external)],
        capture_output=True,
    )
    if created.returncode != 0:
        pytest.skip("无法创建 junction")
    _set_root(monkeypatch, root)
    try:
        code, report, _ = _json(capsys, "list", "--json")
        assert code == 2
        assert report["ok"] is False
        assert [entry["slug"] for entry in report["topics"]] == ["alpha"]
        assert any(
            warning["code"] == "TOPIC_DIR_REDIRECTED" for warning in report["warnings"]
        )

        code, report, _ = _json(capsys, "show", "linked", "--json")
        assert code == 2
        assert report["ok"] is False
        assert report["error"] == "TOPIC_DIR_REDIRECTED"
        assert report["warnings"]

        code, report, _ = _json(capsys, "build", "--json")
        assert code == 2
        assert any(
            warning["code"] == "TOPIC_DIR_REDIRECTED" for warning in report["warnings"]
        )
        gen = root / "topics" / "_generated"
        assert (gen / "alpha.md").is_file()
        assert not (gen / "linked.md").exists()
        catalog = json.loads((gen / "_topics.json").read_text(encoding="utf-8"))
        assert [entry["slug"] for entry in catalog["topics"]] == ["alpha"]
    finally:
        subprocess.run(["cmd", "/c", "rmdir", str(junction)], capture_output=True)


def test_catalog_escapes_newlines_and_brackets_in_title(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(
        root,
        "demo",
        "演示",
        body='topic = "demo"\ntitle = "甲 [草稿]\\n第二行"\n',
    )
    _set_root(monkeypatch, root)
    assert _json(capsys, "build", "--json")[0] == 0

    md = _catalog_files(root)[1].read_text(encoding="utf-8")
    assert r"甲 \[草稿\] 第二行" in md
    assert "甲 [草稿]" not in md
    entry_lines = [line for line in md.splitlines() if line.startswith("- ")]
    assert len(entry_lines) == 1
    assert "第二行" in entry_lines[0]


def test_error_json_envelope_for_missing_vault_and_bad_registry(
    tmp_path, monkeypatch, capsys
):
    missing = tmp_path / "missing-vault"

    code, report, _ = _json(capsys, "list", "--json", "--vault", str(missing))
    assert code == 2
    assert report["operation"] == "topics_list"
    assert report["ok"] is False
    assert report["error"] == "VAULT_NOT_FOUND"
    assert report["warnings"] == []
    assert report["exit_code"] == 2

    code, report, _ = _json(capsys, "show", "demo", "--json", "--vault", str(missing))
    assert code == 2
    assert report["operation"] == "topics_show"
    assert report["ok"] is False
    assert report["error"] == "VAULT_NOT_FOUND"
    assert report["slug"] == "demo"
    assert report["warnings"] == []

    code, report, _ = _json(
        capsys, "build", "--topic", "alpha", "--vault", str(missing), "--json"
    )
    assert code == 2
    assert report["operation"] == "topics_build"
    assert report["error"] == "VAULT_NOT_FOUND"
    assert report["topic"] == "alpha"
    assert report["warnings"] == []

    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _write(
        root / "topics" / "_registry.toml",
        'schema_version = 1\n[[topics]]\nslug = "ghost"\npath = "../outside"\n',
    )
    code, report, _ = _json(capsys, "list", "--json", "--vault", str(root))
    assert code == 2
    assert report["operation"] == "topics_list"
    assert report["error"] == "REGISTRY_PATH_OUTSIDE"
    assert report["warnings"] == []


def test_stale_registry_path_is_reported_by_list_and_show(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _registry(root, ("ghost", "vanished/dir"))
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "list", "--json")
    assert code == 2
    assert [entry["slug"] for entry in report["topics"]] == ["alpha"]
    assert any(
        warning["code"] == "REGISTRY_PATH_MISSING" for warning in report["warnings"]
    )

    code, report, _ = _json(capsys, "show", "ghost", "--json")
    assert code == 2
    assert report["error"] == "REGISTRY_PATH_MISSING"
    assert report["warnings"]


def test_manual_markdown_catalog_edit_is_reported_dirty(
    tmp_path, monkeypatch, capsys
):
    root = tmp_path / "vault"
    _topic(root, "alpha", "甲")
    _set_root(monkeypatch, root)
    assert _json(capsys, "build", "--json")[0] == 0
    _, md_path = _catalog_files(root)
    md_path.write_text("手改的目录\n", encoding="utf-8")

    code, report, _ = _json(capsys, "build", "--json")
    assert code == 2
    assert "_topics.md" in report["dirty"]
    assert md_path.read_text(encoding="utf-8") == "手改的目录\n"


def test_list_config_error_exits_2_but_lists_valid_topics(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "demo", "演示")
    _write(root / "topics" / "wip" / "index.md", "# 草稿\n")
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "list", "--json")

    assert code == 2
    assert report["ok"] is False
    assert report["exit_code"] == 2
    assert [entry["slug"] for entry in report["topics"]] == ["demo"]
    assert any(warning["code"] == "MAPPING_MISSING" for warning in report["warnings"])


def test_list_human_quiet_and_missing_catalog_hint(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    _topic(root, "demo", "演示")
    _set_root(monkeypatch, root)

    code, out, _ = _run(capsys, "list")
    assert code == 0
    assert "topics build" in out
    assert "demo" in out

    code, out, err = _run(capsys, "list", "--quiet")
    assert code == 0
    assert out == ""
    assert err == ""

    assert _json(capsys, "build", "--json")[0] == 0
    code, out, _ = _run(capsys, "list")
    assert code == 0
    assert "topics build" not in out


# ---------------------------------------------------------------- lifecycle / isolation
def test_new_auto_builds_catalog_and_no_build_skips(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    root.mkdir()
    _set_root(monkeypatch, root)

    code, report, _ = _json(capsys, "new", "alpha", "--title", "甲", "--json")
    assert code == 0
    assert report["ok"] is True
    catalog = json.loads(_catalog_files(root)[0].read_text(encoding="utf-8"))
    assert [entry["slug"] for entry in catalog["topics"]] == ["alpha"]

    other = tmp_path / "other"
    other.mkdir()
    _set_root(monkeypatch, other)
    code, report, _ = _json(capsys, "new", "beta", "--title", "乙", "--no-build", "--json")
    assert code == 0
    assert not (other / "topics" / "_generated").exists()
    code, report, _ = _json(capsys, "list", "--json")
    assert code == 0
    assert report["catalog_exists"] is False
    assert "topics build" in _run(capsys, "list")[1]


def test_new_path_registers_and_catalog_marks_it(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    root.mkdir()
    _set_root(monkeypatch, root)

    code, report, _ = _json(
        capsys,
        "new",
        "demo",
        "--title",
        "演示",
        "--path",
        "学习/演示",
        "--json",
    )
    assert code == 0
    assert report["registered"] is True
    catalog = json.loads(_catalog_files(root)[0].read_text(encoding="utf-8"))
    entry = catalog["topics"][0]
    assert entry["path"] == "学习/演示"
    assert entry["registered"] is True
    assert (root / "topics" / "_registry.toml").is_file()


def test_add_and_remove_rebuild_catalog(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    root.mkdir()
    _set_root(monkeypatch, root)
    assert _json(capsys, "new", "demo", "--title", "演示", "--json")[0] == 0
    catalog_before = _catalog_files(root)[0].read_bytes()

    code, report, _ = _json(
        capsys, "add", "demo", "https://example.com/tutorial", "--title", "教程", "--json"
    )
    assert code == 0
    assert report["ok"] is True
    assert _catalog_files(root)[0].is_file()
    assert _catalog_files(root)[0].read_bytes() == catalog_before
    assert "https://example.com/tutorial" in (
        root / "topics" / "demo" / "refs.toml"
    ).read_text(encoding="utf-8")

    code, report, _ = _json(
        capsys, "remove", "demo", "https://example.com/tutorial", "--json"
    )
    assert code == 0
    assert report["ok"] is True
    assert "https://example.com/tutorial" not in (
        root / "topics" / "demo" / "refs.toml"
    ).read_text(encoding="utf-8")


def test_catalog_is_location_independent_and_list_resolves_current_vault(
    tmp_path, monkeypatch, capsys
):
    vault_a = tmp_path / "a"
    vault_b = tmp_path / "b differently named"
    for root in (vault_a, vault_b):
        _topic(root, "alpha", "甲")
        _topic(root, "demo", "演示", folder="学习/演示")
        _registry(root, ("demo", "学习/演示"))

    code, _, _ = _json(capsys, "build", "--vault", str(vault_a), "--json")
    assert code == 0
    code, _, _ = _json(capsys, "build", "--vault", str(vault_b), "--json")
    assert code == 0

    json_a, md_a = _catalog_files(vault_a)
    json_b, md_b = _catalog_files(vault_b)
    assert json_a.read_bytes() == json_b.read_bytes()
    assert md_a.read_bytes() == md_b.read_bytes()
    _assert_no_local_path(json_a.read_text(encoding="utf-8"), vault_a, vault_b)
    _assert_no_local_path(md_a.read_text(encoding="utf-8"), vault_a, vault_b)

    for root in (vault_a, vault_b):
        code, report, _ = _json(capsys, "list", "--vault", str(root), "--json")
        assert code == 0
        assert Path(report["vault"]).resolve() == root.resolve()
        by_slug = {entry["slug"]: entry for entry in report["topics"]}
        assert by_slug["alpha"]["path_rel"] == "topics/alpha"
        assert Path(by_slug["alpha"]["path"]).resolve() == (root / "topics" / "alpha").resolve()
        assert by_slug["demo"]["path_rel"] == "学习/演示"
        assert by_slug["demo"]["registered"] is True


def test_two_vaults_do_not_leak_writes_or_topics(tmp_path, monkeypatch, capsys):
    vault_a = tmp_path / "a"
    vault_b = tmp_path / "b"
    _topic(vault_a, "alpha", "甲")
    _topic(vault_b, "beta", "乙")
    _set_root(monkeypatch, vault_a)

    before_b = _snapshot(vault_b)
    code, report, _ = _json(capsys, "build", "--json")
    assert code == 0
    assert [entry["slug"] for entry in report["topics"]] == ["alpha"]
    _run(capsys, "list")
    _run(capsys, "show", "alpha")
    _json(capsys, "show", "alpha", "--json")
    assert _snapshot(vault_b) == before_b
    assert not (vault_b / "topics" / "_generated").exists()

    code, report, _ = _json(capsys, "list", "--vault", str(vault_b), "--json")
    assert code == 0
    assert [entry["slug"] for entry in report["topics"]] == ["beta"]
    assert Path(report["vault"]).resolve() == vault_b.resolve()

    code, report, _ = _json(capsys, "show", "beta", "--vault", str(vault_b), "--json")
    assert code == 0
    assert report["slug"] == "beta"


def test_list_and_show_respect_vault_flag_for_registered_topic(tmp_path, capsys):
    vault = tmp_path / "other-vault"
    _topic(vault, "demo", "演示", folder="学习/演示")
    _registry(vault, ("demo", "学习/演示"))

    code, report, _ = _json(capsys, "list", "--vault", str(vault), "--json")
    assert code == 0
    entry = report["topics"][0]
    assert entry["registered"] is True
    assert entry["path_rel"] == "学习/演示"
    assert Path(entry["path"]).resolve() == (vault / "学习" / "演示").resolve()

    code, report, _ = _json(capsys, "show", "demo", "--vault", str(vault), "--json")
    assert code == 0
    assert report["registered"] is True
    assert report["path_rel"] == "学习/演示"
