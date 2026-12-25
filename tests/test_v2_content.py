"""QA-02A T08 RED: frozen hydrolitagent.archive.content business module.

Owner: content. Frozen interface (ADR 0010 内容与数据兼容, notes.read tools):

- ``content.read(reader, tool, args)`` — reader is ``storage.local.Local`` or
  ``storage.drive.Drive``; ``tool`` is ``read_web_note`` (args ``url``),
  ``read_video_note`` (args ``url`` XOR ``video_id``) or
  ``list_recent_videos`` (args ``offset``/``limit``, default 5, max 50).
  Returns a plain business dict without vault keys: ``source`` (vault
  relative), ``topics`` (registered slugs), ``markdown``, ``next`` (character
  offset, ``None`` on the last page; notes page at 4000 characters with
  sensitive URLs redacted before paging). Video identity reuses
  ``online.identify`` and ``scan.video_paths``. Unregistered content, unknown
  paths, invalid or mutually exclusive args raise Problem.
- ``list_recent_videos`` returns ``videos`` (rows with ``title``/``path``),
  ``total``, ``next``, ``time_basis`` — newest first; ``drive_created`` on
  Drive, an explicit file time basis on Local.
- ``content.stage_web(drive, root, data)`` — ``root`` is an empty private
  staging directory; ``data`` is ``{"web_note": <capture.source.draft dict>,
  "topic": <slug>}`` or the same with ``new_topic``, nothing else. Returns the
  same plan shape as ``library_service.changes.stage`` (before, choices,
  similar, route, files, proposal with result and base64 files keyed by vault
  relative paths), ``None`` when the change is already fully present; the
  source vault stays untouched.

The stage tests drive a real ``storage.drive.Drive`` over the rclone *local*
backend in temp directories (no real remote). They are the documented
cross-platform gap: machines without rclone cannot run them. Every test makes
real behavior assertions; missing modules fail their own test via importlib
without breaking collection. No skips, no network, no paid calls.
"""

import base64
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def v2(name, *members):
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-02A RED: 冻结接口 {name} 尚未实现，请按矩阵创建：{exc}")
    missing = [member for member in members if not hasattr(module, member)]
    if missing:
        pytest.fail(f"QA-02A RED: {name} 缺少冻结接口成员 {missing}")
    return module


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in Path(root).rglob("*")
        if p.is_file()
    }


def _draft(title="山洪预警", url="https://example.org/flood?id=7", summary="结论要点",
           passages=None, citation_ids=None):
    from hydrolitagent.capture.source import draft

    passages = passages or [{"id": "p1", "text": "雷达估计暴雨强度。"}]
    payload = {
        "schema_version": 1,
        "source": {"url": url, "title": title, "coverage": "full", "passages": passages},
        "note": {
            "summary": summary,
            "citations": citation_ids or [p["id"] for p in passages],
        },
    }
    return draft(payload)


def _title_only(url="https://example.org/only"):
    from hydrolitagent.capture.source import draft

    return draft(
        {"schema_version": 1, "source": {"url": url, "title": "只有标题", "coverage": "title"}}
    )


@pytest.fixture
def common():
    return v2("hydrolitagent.common", "Problem").Problem


@pytest.fixture
def vault(tmp_path):
    """Real topics CLI vault: default flood plus custom-located radar."""
    from hydrolitagent.topics import cli

    root = tmp_path / "Vault"
    (root / ".obsidian").mkdir(parents=True)
    (root / ".obsidian/mylibrary.id").write_text("qa-id\n", encoding="utf-8")
    assert cli.main(["new", "flood", "--title", "山洪预警", "--vault", str(root), "--json"]) == 0
    assert cli.main(
        ["new", "radar", "--title", "雷达降水", "--path", "学习/雷达", "--vault", str(root), "--json"]
    ) == 0
    return root


@pytest.fixture
def published(vault):
    """One web note published to both topics via the existing archive module."""
    from hydrolitagent.capture import archive
    from hydrolitagent.topics import search

    item = _draft()
    entries = {e.mapping.slug: e for e in search.catalog(vault)}
    assert archive.publish(vault, entries["flood"], item, dry_run=False)["status"] == "saved"
    assert archive.publish(vault, entries["radar"], item, dry_run=False)["status"] == "saved"
    return item


def video_note_file(root, name, key="youtube-Ab_cd-0123Z"):
    folder = root / "sources/videos"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name + ".md")
    path.write_text(
        '---\nsource_id: "video:' + key + '"\nplatform: youtube\n---\n\n# ' + name + "\n\n正文\n",
        encoding="utf-8",
    )
    return path


# ------------------------------------------------------------------- read
def test_content_read_web_note_pages_topics_and_snapshot(vault, published):
    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    common = v2("hydrolitagent.common", "Problem")
    reader = local.Local(vault.resolve())
    before = snapshot(vault)
    page = content.read(reader, "read_web_note", {"url": "https://example.org/flood?id=7"})
    assert page["source"] == "sources/web/" + published["source_id"] + ".md"
    assert sorted(page["topics"]) == ["flood", "radar"]  # 含自定义登记位置的学习/雷达
    assert len(page["markdown"]) <= 4000
    offset, pages = 0, []
    while True:
        walked = content.read(
            reader, "read_web_note", {"url": "https://example.org/flood?id=7", "offset": offset}
        )
        pages.append(walked["markdown"])
        if walked["next"] is None:
            break
        offset = walked["next"]
    full = "".join(pages)
    assert full == published["markdown"]
    assert page["markdown"] == full[: len(page["markdown"])]
    # 只读：库快照不变。
    assert snapshot(vault) == before
    with pytest.raises(common.Problem):
        content.read(reader, "read_web_note", {"url": "https://example.org/never-published"})


def test_content_read_redacts_sensitive_urls_before_paging(vault):
    from hydrolitagent.capture import archive
    from hydrolitagent.topics import search

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    filler = "水文模型需要长时间序列观测数据支撑率定。" * 120  # 让正文跨页
    sensitive = "详见 https://user:PRIVATE@example.org/doc?token=SECRET&x=1 与内网资料。"
    item = _draft(
        summary="长文结论",
        passages=[
            {"id": "p1", "text": filler},
            {"id": "p2", "text": sensitive},
        ],
    )
    entry = next(e for e in search.catalog(vault) if e.mapping.slug == "flood")
    assert archive.publish(vault, entry, item, dry_run=False)["status"] == "saved"
    reader = local.Local(vault.resolve())
    offset, pages = 0, []
    while True:
        page = content.read(reader, "read_web_note", {"url": item["url"], "offset": offset})
        pages.append(page["markdown"])
        if page["next"] is None:
            break
        offset = page["next"]
    assert len(pages) > 1
    full = "".join(pages)
    assert "PRIVATE" not in full and "SECRET" not in full
    assert all("PRIVATE" not in p and "SECRET" not in p for p in pages)
    assert "https://example.org/doc" in full


def test_content_read_video_note_url_or_video_id_exclusive(vault):
    from hydrolitagent.capture import archive
    from hydrolitagent.topics import cli, search

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    common = v2("hydrolitagent.common", "Problem")
    key = "youtube-Ab_cd-0123Z"
    note = video_note_file(vault, "样例视频")
    refs = vault / "topics/flood/refs.toml"
    cli.record_video_ref(refs, (), cli.youtube_placeholder(key))
    entry = next(e for e in search.catalog(vault) if e.mapping.slug == "flood")
    assert archive.publish(
        vault, entry, _draft(url="https://example.org/flood?id=7"), dry_run=False
    )["status"] == "saved"
    reader = local.Local(vault.resolve())
    before = snapshot(vault)
    by_url = content.read(reader, "read_video_note", {"url": "https://youtu.be/Ab_cd-0123Z"})
    by_id = content.read(reader, "read_video_note", {"video_id": key})
    assert by_url == by_id
    assert by_url["source"] == note.relative_to(vault).as_posix()
    assert by_url["topics"] == ["flood"]
    assert by_url["next"] is None
    assert "正文" in by_url["markdown"]
    assert snapshot(vault) == before
    for bad in (
        {"url": "https://youtu.be/Ab_cd-0123Z", "video_id": key},  # 二选一
        {},
        {"video_id": "youtube-XXXXXXXXXXX"},  # 未登记
        {"url": "http://youtu.be/Ab_cd-0123Z"},  # 非 https
        {"url": "https://www.youtube.com.evil.example/watch?v=Ab_cd-0123Z"},
        {"path": "sources/anything.md"},
    ):
        with pytest.raises(common.Problem):
            content.read(reader, "read_video_note", bad)


def test_content_list_recent_videos_local_newest_first_pagination(vault):
    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    common = v2("hydrolitagent.common", "Problem")
    stamp = 1_600_000_000
    for order, name in enumerate(("甲视频", "乙视频", "丙视频")):
        path = video_note_file(vault, name)
        os.utime(path, (stamp + order * 1000, stamp + order * 1000))
    reader = local.Local(vault.resolve())
    before = snapshot(vault)
    result = content.read(reader, "list_recent_videos", {})
    assert result["total"] == 3 and result["next"] is None
    assert [v["title"] for v in result["videos"]] == ["丙视频", "乙视频", "甲视频"]
    assert all(v["path"].startswith("sources/videos/") for v in result["videos"])
    assert isinstance(result["time_basis"], str) and result["time_basis"]
    assert result["time_basis"] != "drive_created"
    first = content.read(reader, "list_recent_videos", {"limit": 1})
    assert [v["title"] for v in first["videos"]] == ["丙视频"] and first["next"] is not None
    second = content.read(reader, "list_recent_videos", {"limit": 2, "offset": first["next"]})
    assert [v["title"] for v in second["videos"]] == ["乙视频", "甲视频"]
    assert second["next"] is None
    for bad in ({"limit": 0}, {"limit": 51}, {"offset": -1}, {"limit": True}):
        with pytest.raises(common.Problem):
            content.read(reader, "list_recent_videos", bad)
    assert snapshot(vault) == before


def test_content_drive_recent_videos_use_drive_created(tmp_path, monkeypatch):
    from hydrolitagent.storage import drive as storage_drive

    content = v2("hydrolitagent.archive.content", "read")
    common = v2("hydrolitagent.common", "Problem")
    rows = [
        {"Path": "sources/videos/早.md", "ModTime": "2026-01-02T10:00:00Z"},
        {"Path": "sources/videos/晚.md", "ModTime": "2026-01-03T10:00:00Z"},
    ]

    def fake_call(self, *args, **kwargs):
        if any(".obsidian" in str(a) for a in args):
            return json.dumps([{"Path": ".obsidian", "IsDir": True, "ID": "local-marker"}]).encode()
        return json.dumps(rows).encode()

    monkeypatch.setattr(storage_drive.Drive, "call", fake_call)
    drive = storage_drive.Drive("gdrive:Vault")
    result = content.read(drive, "list_recent_videos", {})
    assert result["time_basis"] == "drive_created"
    assert [v["title"] for v in result["videos"]] == ["晚", "早"]
    assert all(v["path"].startswith("sources/videos/") for v in result["videos"])
    rows.append({"Path": "sources/videos/晚.md", "ModTime": "2026-01-03T10:00:00Z"})
    with pytest.raises(common.Problem):
        content.read(drive, "list_recent_videos", {})


def test_content_read_refuses_unregistered_and_invalid_args(vault, published):
    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    common = v2("hydrolitagent.common", "Problem")
    # 未登记到任何主题 refs 的网页正文不得返回。
    orphan = hashlib.sha256(b"https://example.org/orphan").hexdigest()
    (vault / "sources/web").mkdir(parents=True, exist_ok=True)
    (vault / "sources/web" / (orphan + ".md")).write_text("孤儿正文\n", encoding="utf-8")
    reader = local.Local(vault.resolve())
    with pytest.raises(common.Problem):
        content.read(reader, "read_web_note", {"url": "https://example.org/orphan"})
    for tool, bad in (
        ("read_web_note", {"url": "https://example.org/flood?id=7", "vault": "demo"}),
        ("read_web_note", {}),
        ("read_web_note", {"url": 5}),
        ("unknown_tool", {}),
        ("read_video_note", {}),
    ):
        with pytest.raises(common.Problem):
            content.read(reader, tool, bad)


# ---------------------------------------------------------------- stage_web
@pytest.fixture
def rclone_env(tmp_path, monkeypatch):
    """Local rclone backend rooted at tmp_path; Vault and Copy live side by side."""
    config = tmp_path / "rclone.conf"
    config.write_text("[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n", encoding="utf-8")
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("MYLIBRARY_HOST_CHECKED_VOLUME", raising=False)
    return tmp_path


@pytest.fixture
def staged_drive(vault, rclone_env, monkeypatch):
    from hydrolitagent.storage import drive as storage_drive

    original = storage_drive.Drive.call

    def guarded(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        if any(isinstance(a, str) and ".obsidian" in a for a in args):
            rows = json.loads(result)
            for row in rows:
                row["ID"] = "local-marker"
            return json.dumps(rows).encode()
        return result

    monkeypatch.setattr(storage_drive.Drive, "call", guarded)
    return storage_drive.Drive("gdrive:Vault")


def _rehearse(copy, plan):
    for rel, encoded in plan["proposal"]["files"].items():
        target = copy / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(encoded))


def test_content_stage_web_plans_note_refs_and_rehearsal(vault, staged_drive, rclone_env, common):
    from hydrolitagent.storage import drive as storage_drive
    from hydrolitagent.topics import config as topics_config

    content = v2("hydrolitagent.archive.content", "stage_web")
    item = _draft()
    before = snapshot(vault)
    staging = rclone_env / "staging"
    staging.mkdir()
    plan = content.stage_web(staged_drive, staging, {"web_note": item, "topic": "flood"})
    assert plan is not None
    assert set(plan) >= {"before", "choices", "similar", "route", "files", "proposal"}
    assert plan["choices"][0]["slug"] == "flood"
    note_rel = "sources/web/" + item["source_id"] + ".md"
    assert note_rel in plan["files"]  # 来源 ID 位置
    assert "topics/flood/refs.toml" in plan["files"]
    note_bytes = base64.b64decode(plan["proposal"]["files"][note_rel])
    assert note_bytes == item["markdown"].encode()  # 网页证据
    assert snapshot(vault) == before  # 调用前后原库不变
    # 在临时副本演练 proposal：笔记、link+file 引用与索引一致。
    copy = rclone_env / "Copy"
    shutil.copytree(vault, copy)
    _rehearse(copy, plan)
    assert (copy / note_rel).read_bytes() == note_bytes
    refs, _ = topics_config.load_refs(copy / "topics/flood/refs.toml")
    assert [(r.kind, r.value) for r in refs] == [("link", item["url"]), ("file", note_rel)]
    assert note_rel.rsplit("/", 1)[1] in (copy / "topics/_generated/flood.md").read_text(encoding="utf-8")
    copy_drive = storage_drive.Drive("gdrive:Copy")
    fresh = rclone_env / "staging2"
    fresh.mkdir()
    # 完全重复：副本上同一份 web_note 不再生成发布计划。
    assert content.stage_web(copy_drive, fresh, {"web_note": item, "topic": "flood"}) is None
    # 相同内容跨主题复用：只登记雷达主题的引用，不重写笔记。
    plan_radar = content.stage_web(
        copy_drive, rclone_env / "staging3", {"web_note": item, "topic": "radar"}
    )
    assert plan_radar is not None
    assert note_rel not in plan_radar["files"]
    assert any(p.startswith("topics/radar/") for p in plan_radar["files"])
    _rehearse(copy, plan_radar)
    radar_refs, _ = topics_config.load_refs(copy / "学习/雷达/refs.toml")
    assert [(r.kind, r.value) for r in radar_refs] == [("link", item["url"]), ("file", note_rel)]
    # 冲突拒绝：同源不同内容不得再次生成计划。
    conflicting = _draft(summary="另一份结论")
    with pytest.raises(common.Problem):
        content.stage_web(
            copy_drive, rclone_env / "staging4", {"web_note": conflicting, "topic": "flood"}
        )


def test_content_stage_web_new_topic_plan(vault, staged_drive, rclone_env):
    content = v2("hydrolitagent.archive.content", "stage_web")
    item = _draft()
    before = snapshot(vault)
    staging = rclone_env / "staging-new"
    staging.mkdir()
    plan = content.stage_web(
        staged_drive,
        staging,
        {
            "web_note": item,
            "new_topic": {"title": "新的研究", "slug": "research", "goal": "目标", "steps": ["起步"]},
        },
    )
    assert plan is not None
    assert plan["choices"][0]["slug"] == "research"
    note_rel = "sources/web/" + item["source_id"] + ".md"
    assert note_rel in plan["files"]
    assert any(p.startswith("topics/research/") for p in plan["files"])
    assert snapshot(vault) == before


def test_content_stage_web_rejects_invalid_or_exclusive_params(
    vault, staged_drive, rclone_env, common
):
    content = v2("hydrolitagent.archive.content", "stage_web")
    item = _draft()
    title_only = _title_only()
    new_topic = {"title": "t", "slug": "s", "goal": "g", "steps": ["s"]}
    for index, bad in enumerate(
        (
            {"web_note": item, "topic": "flood", "link": {"url": "https://example.org/x"}},
            {"web_note": item, "topic": "flood", "attachment": "a.pdf"},
            {"web_note": item, "topic": "flood", "job": "x"},
            {"web_note": item},
            {"web_note": item, "topic": "flood", "new_topic": new_topic},
            {"web_note": item, "topic": "missing-topic"},
            {"web_note": {"source_id": "broken"}, "topic": "flood"},
            {"topic": "flood"},
            {"web_note": title_only, "topic": "flood"},  # 仅标题没有正文依据
        )
    ):
        staging = rclone_env / ("staging-bad-" + str(index))
        staging.mkdir()
        with pytest.raises(common.Problem):
            content.stage_web(staged_drive, staging, bad)


def test_content_module_imports_without_legacy_modules():
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys\n"
         "import hydrolitagent.archive.content\n"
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
        timeout=300,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-02A RED: archive.content 导入失败（接口未实现或依赖了 scripts/旧专属包）：\n"
            + result.stderr[-1500:]
        )
    assert result.stdout.strip() == "OK", f"新模块拖入了旧依赖：{result.stdout}"
