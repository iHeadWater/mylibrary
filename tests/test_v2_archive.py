"""QA-01 T03 RED: frozen archive interfaces for query, creation, notes, state.

Owner: archive. Frozen interface (do not narrow when implementing):

- ``hydrolitagent.archive.query.run(reader, op, args)`` — the read-only topic
  projection currently living in ``hydrolitagent.daoyuan.query`` (list / show /
  route / search with pagination, per-page summary and redact-before-paging),
  running over ``hydrolitagent.storage.local.Local``.
- ``hydrolitagent.archive.creation.specification`` — same behavior as
  ``hydrolitagent.daoyuan.creation.specification``.
- ``hydrolitagent.archive.notes.source`` — same behavior as
  ``hydrolitagent.daoyuan.notes.source``.
- ``hydrolitagent.archive.state.save`` / ``load`` — same behavior as
  ``hydrolitagent.daoyuan.workflow.save`` / ``load``.

Retired phone video generation flows stay out of the new package and are not
tested here. Old imports in QA-00 suites are intentionally untouched. Every
test asserts real behavior; missing modules fail loudly, never at collection.
No network, no rclone, no skips.
"""

import importlib
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def v2(name, *members):
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-01 RED: 冻结接口 {name} 尚未实现，请按矩阵创建：{exc}")
    missing = [member for member in members if not hasattr(module, member)]
    if missing:
        pytest.fail(f"QA-01 RED: {name} 缺少冻结接口成员 {missing}")
    return module


REGISTRY = (
    "schema_version = 1\n"
    "\n"
    "[[topics]]\n"
    'slug = "river"\n'
    'path = "方向/河流"\n'
)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "Vault"
    (root / "topics/rain").mkdir(parents=True)
    (root / "topics/_registry.toml").write_text(REGISTRY, encoding="utf-8")
    (root / "topics/rain/mapping.toml").write_text(
        'topic = "rain"\ntitle = "雷达降雨"\n', encoding="utf-8"
    )
    (root / "topics/rain/index.md").write_text(
        "# 雷达降雨\n## 产流模型\n分布式水文模拟\n", encoding="utf-8"
    )
    folder = root / "方向/河流"
    folder.mkdir(parents=True)
    (folder / "mapping.toml").write_text(
        'topic = "river"\ntitle = "河流洪水"\n', encoding="utf-8"
    )
    (folder / "refs.toml").write_text(
        '[[ref]]\nkind = "video"\nvalue = "BV1REx46NEc4"\ntitle = "水土保持"\n',
        encoding="utf-8",
    )
    (folder / "materials/资料").mkdir(parents=True)
    (folder / "materials/资料/案例.pdf").write_bytes(b"PRIVATE PDF")
    return root


def long_index(root):
    """A route page set that spans the 4000-character page boundary."""
    lines = ["# 河流洪水", "a" * 2500, "b" * 2500]
    lines.append("参见 https://user:PRIVATE@example.org/doc?token=SECRET 中的说明")
    (root / "方向/河流/index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def reader_for(storage_local, root):
    return storage_local.Local(root.resolve())


# ------------------------------------------------------------------- query
def test_archive_query_runs_read_only_ops_over_local_reader(vault):
    local = v2("hydrolitagent.storage.local", "Local")
    query = v2("hydrolitagent.archive.query", "run")
    common = v2("hydrolitagent.common", "Problem")
    reader = reader_for(local, vault)
    listed = query.run(reader, "list", {})
    assert listed["total"] == 2 and listed["next"] is None
    assert {t["slug"] for t in listed["topics"]} == {"rain", "river"}
    paths = {t["slug"]: t["path_rel"] for t in listed["topics"]}
    assert paths["river"] == "方向/河流" and paths["rain"] == "topics/rain"
    registered = {t["slug"]: t["registered"] for t in listed["topics"]}
    assert registered == {"rain": False, "river": True}
    page = query.run(reader, "list", {"limit": 1})
    assert [t["slug"] for t in page["topics"]] == ["rain"] and page["next"] == 1
    rest = query.run(reader, "list", {"limit": 1, "offset": page["next"]})
    assert [t["slug"] for t in rest["topics"]] == ["river"] and rest["next"] is None
    show = query.run(reader, "show", {"slug": "river"})
    assert show["path_rel"] == "方向/河流"
    assert show["materials"] == ["资料/案例.pdf"]
    assert show["videos"] == ["BV1REx46NEc4"]
    found = query.run(reader, "search", {"query": "产流模型"})
    assert found["candidates"] and found["candidates"][0]["slug"] == "rain"
    for bad_op, bad_args in (
        ("build", {}),
        ("recent", {}),
        ("show", {"slug": "../x"}),
        ("list", {"limit": True}),
        ("list", {"limit": 0}),
        ("list", {"offset": -1}),
        ("route", {"slug": "missing-topic"}),
        ("search", {"query": ""}),
        ("new", {"slug": "x"}),
    ):
        with pytest.raises(common.Problem):
            query.run(reader, bad_op, bad_args)


def test_archive_query_route_pages_are_bounded_and_redacted_before_paging(vault):
    local = v2("hydrolitagent.storage.local", "Local")
    query = v2("hydrolitagent.archive.query", "run")
    long_index(vault)
    reader = reader_for(local, vault)
    route = query.run(reader, "route", {"slug": "river"})
    assert route["next"] == 4000
    offset = 0
    pages = []
    while True:
        page = query.run(reader, "route", {"slug": "river", "offset": offset})
        assert page["total"] > 4000
        pages.append(page["markdown"])
        if page["next"] is None:
            break
        assert page["next"] == offset + 4000
        offset = page["next"]
    assert len(pages) > 1
    assert all(len(p) <= 4000 for p in pages)
    full = "".join(pages)
    assert len(full) == route["total"]
    assert "https://example.org/doc" in full
    assert all("PRIVATE" not in p and "SECRET" not in p for p in pages)


def test_archive_query_refuses_duplicate_registered_and_default_slugs(vault):
    local = v2("hydrolitagent.storage.local", "Local")
    query = v2("hydrolitagent.archive.query", "run")
    common = v2("hydrolitagent.common", "Problem")
    (vault / "topics/river").mkdir()
    (vault / "topics/river/mapping.toml").write_text(
        'topic = "river"\ntitle = "河流洪水"\n', encoding="utf-8"
    )
    with pytest.raises(common.Problem, match="TOPIC_DUPLICATE_SLUG"):
        query.run(reader_for(local, vault), "list", {})


# ---------------------------------------------------------------- creation
def test_archive_creation_specification_normalizes_and_validates_topics():
    creation = v2("hydrolitagent.archive.creation", "specification")
    common = v2("hydrolitagent.common", "Problem")
    spec = creation.specification(
        {"title": "山洪预警", "slug": "flood", "goal": "关注预警", "steps": ["核实来源", "查阅资料"]}
    )
    assert spec["slug"] == "flood" and spec["path"] == "topics/flood"
    assert spec["title"] == "山洪预警" and spec["goal"] == "关注预警"
    assert spec["steps"] == ["核实来源", "查阅资料"]
    derived = creation.specification(
        {"title": "Flood Forecasting", "goal": "g", "steps": ["s"]}
    )
    assert derived["slug"] == "flood-forecasting"
    assert derived["path"] == "topics/flood-forecasting"
    bracketed = creation.specification(
        {"title": "研究[预报]", "goal": "g", "steps": ["s"]}
    )
    assert bracketed["title"] == "研究［预报］"
    for bad in (
        {},
        {"title": "t", "slug": "flood", "goal": "g", "steps": ["s"], "extra": 1},
        {"title": "", "slug": "flood", "goal": "g", "steps": ["s"]},
        {"title": "t", "slug": "flood", "goal": "", "steps": ["s"]},
        {"title": "t", "slug": "flood", "goal": "g", "steps": []},
        {"title": "t", "slug": "flood", "goal": "g", "steps": ["s"] * 21},
        {"title": "t", "slug": "flood", "goal": "g", "steps": [""]},
        {"title": "t\x00", "slug": "flood", "goal": "g", "steps": ["s"]},
        {"title": "t", "slug": "Flood", "goal": "g", "steps": ["s"]},
        {"title": "t", "slug": "flood_x", "goal": "g", "steps": ["s"]},
        {"title": "t", "slug": "x" * 81, "goal": "g", "steps": ["s"]},
        {"title": "t", "goal": "g", "steps": "s"},
        "not-a-dict",
    ):
        with pytest.raises(common.Problem, match="INVALID_TOPIC"):
            creation.specification(bad)


# ------------------------------------------------------------------- notes
def test_archive_notes_source_resolves_video_identity_uniquely(tmp_path):
    notes = v2("hydrolitagent.archive.notes", "source")
    common = v2("hydrolitagent.common", "Problem")
    folder = tmp_path / "sources/videos"
    folder.mkdir(parents=True)
    meta = '---\nsource_id: "video:youtube-Ab_cd-0123Z"\nplatform: youtube\n---\n'
    (folder / "a.md").write_text(meta, encoding="utf-8")
    assert notes.source(tmp_path, "youtube-Ab_cd-0123Z") == folder / "a.md"
    assert notes.source(tmp_path, "BV1REx46NEc4") is None
    (folder / "b.md").write_text(meta, encoding="utf-8")
    with pytest.raises(common.Problem, match="DUPLICATE_VIDEO"):
        notes.source(tmp_path, "youtube-Ab_cd-0123Z")


# ------------------------------------------------------------------- state
def test_archive_state_persists_and_reports_loss(tmp_path):
    state = v2("hydrolitagent.archive.state", "save", "load")
    common = v2("hydrolitagent.common", "Problem")
    path = tmp_path / "state" / "job.json"
    payload = {"job": "0123456789abcdef0123", "确认": "e" * 64, "rows": [1, 2, 3]}
    state.save(path, payload)
    assert path.is_file()
    assert state.load(path) == payload
    overwritten = dict(payload, rows=[9])
    state.save(path, overwritten)
    assert state.load(path) == overwritten
    missing = tmp_path / "state" / "gone.json"
    with pytest.raises(common.Problem, match="CONFIRMATION_REQUIRED"):
        state.load(missing)


# --------------------------------------------------------- import boundary
def test_new_archive_modules_do_not_depend_on_scripts_or_legacy_packages():
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys\n"
         "import hydrolitagent.storage.local\n"
         "import hydrolitagent.archive.query\n"
         "import hydrolitagent.archive.creation\n"
         "import hydrolitagent.archive.notes\n"
         "import hydrolitagent.archive.state\n"
         "bad = sorted(\n"
         "    m for m in sys.modules\n"
         "    if m == 'scripts' or m.startswith(('scripts.', 'hydrolitagent.daoyuan'))\n"
         ")\n"
         "print('OK' if not bad else 'BAD:' + ','.join(bad))\n"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-01 RED: 新 archive 模块导入失败（接口未实现或依赖了 scripts/旧专属包）：\n"
            + result.stderr[-1500:]
        )
    assert result.stdout.strip() == "OK", f"新模块拖入了旧依赖：{result.stdout}"
