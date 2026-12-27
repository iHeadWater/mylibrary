"""QA-02A T08 RED: frozen hydrolitagent.archive.content business module.

Owner: content. Frozen interface (ADR 0010 内容与数据兼容, notes.read tools):

- ``content.read(reader, tool, args)`` — reader is ``storage.local.Local`` or
  ``storage.drive.Drive``; ``tool`` is ``read_web_note`` (args ``url``),
  ``read_video_note`` (args ``url`` XOR ``video_id``) or
  ``list_recent_videos`` (args ``offset``/``limit``, default 5, max 50).
  Returns a plain business dict without vault keys: ``source`` (vault
  relative, located by the stable source id that keeps the id query), the
  registered topic slugs, ``markdown``, ``next`` (character offset, ``None``
  on the last page; notes page at 4000 characters). Markdown is redacted with
  the existing ``archive.query.redact`` rules (credentials, signed query
  parameters and fragments removed) before paging. Video identity reuses
  ``online.identify`` and ``scan.video_paths``. Unregistered content, unknown
  paths, invalid or mutually exclusive args raise Problem.
- ``list_recent_videos`` returns ``videos`` (rows with ``title``/``path``),
  ``total``, ``next``, ``time_basis`` — newest first; ``drive_created`` on
  Drive, an explicit file time basis on Local.
- ``content.stage_web(drive, root, data)`` — ``root`` is an empty private
  staging directory (created by the caller); ``data.web_note`` carries the
  RAW ``schema_version=1`` / ``source`` / ``note`` evidence input and the
  production code validates it through ``capture.source.draft`` itself, so a
  pre-rendered draft or evidence citing unknown passages is rejected. ``data``
  is ``{"web_note": ..., "topic": <slug>}`` or the same with ``new_topic``,
  nothing else. Returns the same plan shape as
  ``library_service.changes.stage`` (before, choices, similar, route, files,
  proposal with result and base64 files keyed by vault relative paths),
  ``None`` when the change is already fully present; the source vault stays
  untouched.

The stage tests drive a real ``storage.drive.Drive`` over the rclone *local*
backend in temp directories (no real remote). Following repository practice
they are optional integration tests on platforms without the real
``rclone`` executable; on machines that have it (this one) they always run.
Every test makes real behavior assertions; missing modules fail their own
test via importlib without breaking collection. No skips beyond that marker,
no network, no paid calls.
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

from hydrolitagent.storage.drive import CATALOG

REPO = Path(__file__).resolve().parents[1]
URL = "https://example.org/flood?id=7"
SENSITIVE_URL = "https://user:PRIVATE@example.org/doc?token=SECRET&x=1"
REDACTED_URL = "https://example.org/doc"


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


def _payload(title="山洪预警", url=URL, summary="结论要点", passages=None, citation_ids=None):
    """stage_web 的原始 schema_version=1 证据输入（生产代码自行 draft 校验）。"""
    passages = passages or [{"id": "p1", "text": "雷达估计暴雨强度。"}]
    return {
        "schema_version": 1,
        "source": {"url": url, "title": title, "coverage": "full", "passages": passages},
        "note": {
            "summary": summary,
            "citations": citation_ids or [p["id"] for p in passages],
        },
    }


def _title_only_payload(url="https://example.org/only"):
    return {"schema_version": 1, "source": {"url": url, "title": "只有标题", "coverage": "title"}}


def _draft(payload):
    """仅用于期望值计算与旧 archive.publish 的预渲染结果。"""
    from hydrolitagent.capture.source import draft

    return draft(payload)


def _long_evidence_payload():
    """三段各不超 2000 字、合计超过 4000 字并全部引用；脱敏 URL 跨过分页边界。"""
    from hydrolitagent.archive.query import redact

    filler = "水文模型需要长时间序列观测数据支撑率定与验证工作。"

    def build(p1_len, p2_pre, p2_tail):
        passages = [
            {"id": "p1", "text": (filler * 110)[:p1_len]},
            {
                "id": "p2",
                "text": (filler * 110)[:p2_pre] + " " + SENSITIVE_URL + " " + (filler * 110)[:p2_tail],
            },
            {"id": "p3", "text": (filler * 110)[:1990]},
        ]
        assert all(len(p["text"]) <= 2000 for p in passages)
        return _payload(
            summary="长文结论",
            passages=passages,
        )

    probe = _draft(build(100, 100, 100))
    start = redact(probe["markdown"]).index(REDACTED_URL)
    shift = (4000 - 8) - start
    p1_len = min(1990, 100 + max(0, shift))
    p2_pre = min(1950, 100 + max(0, shift - (p1_len - 100)))
    p2_tail = max(0, min(120, 1950 - p2_pre - 60))
    item = _draft(build(p1_len, p2_pre, p2_tail))
    redacted = redact(item["markdown"])
    url_start = redacted.index(REDACTED_URL)
    assert 3900 < url_start < 4000, "脱敏 URL 必须恰好跨过 4000 字符分页边界"
    assert url_start + len(REDACTED_URL) > 4000
    return item, redacted


@pytest.fixture
def common():
    return v2("hydrolitagent.common", "Problem")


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

    item = _draft(_payload())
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
def test_content_read_web_note_pages_topics_and_snapshot(vault, published, common):
    from hydrolitagent.archive.query import redact

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    reader = local.Local(vault.resolve())
    before = snapshot(vault)
    page = content.read(reader, "read_web_note", {"url": URL})
    # 来源定位仍由保留 id 查询的稳定来源 ID 决定。
    assert page["source"] == "sources/web/" + published["source_id"] + ".md"
    assert sorted(page["topics"]) == ["flood", "radar"]  # 含自定义登记位置的学习/雷达
    assert len(page["markdown"]) <= 4000
    offset, pages = 0, []
    while True:
        walked = content.read(reader, "read_web_note", {"url": URL, "offset": offset})
        pages.append(walked["markdown"])
        if walked["next"] is None:
            break
        offset = walked["next"]
    full = "".join(pages)
    # 展示文本按现有规则脱敏（查询参数、凭据、片段全部移除）后再分页。
    expected = redact(published["markdown"])
    assert full == expected
    assert "?id=7" not in full and "https://example.org/flood" in full
    assert published["markdown"].count("?id=7") == 1  # 库内原件不受影响
    assert snapshot(vault) == before
    with pytest.raises(common.Problem):
        content.read(reader, "read_web_note", {"url": "https://example.org/never-published"})


def test_content_read_web_note_requires_both_refs_for_same_topic(vault, common):
    from hydrolitagent.capture.source import source_id
    from hydrolitagent.topics import cli
    from hydrolitagent.topics.config import Ref, render_refs

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    note_rel = "sources/web/" + source_id(URL) + ".md"
    note = vault / note_rel
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text("# Registered body\n", encoding="utf-8")
    link = Ref("link", URL, "Flood")
    file_ref = Ref("file", note_rel, "Flood note")
    refs = vault / "topics/flood/refs.toml"
    reader = local.Local(vault.resolve())
    for present in (link, file_ref):
        refs.write_text(render_refs([present]), encoding="utf-8")
        assert cli.build(vault, topic="flood")["ok"]
        with pytest.raises(common.Problem):
            content.read(reader, "read_web_note", {"url": URL})
    refs.write_text(render_refs([link, file_ref]), encoding="utf-8")
    assert cli.build(vault, topic="flood")["ok"]
    page = content.read(reader, "read_web_note", {"url": URL})
    assert page["source"] == note_rel
    assert page["topics"] == ["flood"]
    assert "Registered body" in page["markdown"]


def test_content_read_redacts_sensitive_urls_across_page_boundary(vault, common):
    from hydrolitagent.capture import archive
    from hydrolitagent.topics import search

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    item, _expected = _long_evidence_payload()
    entry = next(e for e in search.catalog(vault) if e.mapping.slug == "flood")
    assert archive.publish(vault, entry, item, dry_run=False)["status"] == "saved"
    reader = local.Local(vault.resolve())
    offset, pages = 0, []
    while True:
        page = content.read(reader, "read_web_note", {"url": URL, "offset": offset})
        pages.append(page["markdown"])
        if page["next"] is None:
            break
        offset = page["next"]
    assert len(pages) > 1
    full = "".join(pages)
    assert "PRIVATE" not in full and "SECRET" not in full
    assert all("PRIVATE" not in p and "SECRET" not in p for p in pages)
    assert "https://example.org/doc" in full


def test_content_read_video_note_url_or_video_id_exclusive(vault, common):
    from hydrolitagent.topics import cli

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    key = "youtube-Ab_cd-0123Z"
    note = video_note_file(vault, "样例视频")
    # 正向关联：笔记存在后由真实 CLI 登记实际 Ref("video", key)。
    assert cli.main(["add", "flood", "https://youtu.be/Ab_cd-0123Z", "--vault", str(vault), "--json"]) == 0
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


@pytest.mark.parametrize(
    "file_field",
    [
        'file: "D:\\\\Example\\\\PrivateFolder\\\\Talk.mp4"',
        "file: >-\n  /Users/example/PrivateFolder/\n  Talk.mp4",
        "file: 'D:/O''Brien/PrivateFolder/Talk.mp4'",
        '"file": "/Users/example/PrivateFolder/Talk.mp4"',
        "'file': >-\n  /Users/example/PrivateFolder/\n  Talk.mp4",
    ],
)
def test_content_read_video_note_redacts_absolute_file_fields_but_keeps_relative_links(
    vault, common, file_field
):
    from hydrolitagent.topics import cli

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    key = "youtube-Ab_cd-0123Z"
    note = video_note_file(vault, "Private Field（youtube-Ab_cd-0123Z）", key=key)
    note.write_text(
        '---\n'
        'source_id: "video:' + key + '"\n'
        'platform: youtube\n'
        + file_field + "\n"
        '---\n\n'
        '# Private Field\n\n'
        '[本地相对视频](../../media/videos/Talk.mp4)\n',
        encoding="utf-8",
    )
    assert cli.main(
        ["add", "flood", "https://youtu.be/Ab_cd-0123Z", "--vault", str(vault), "--json"]
    ) == 0
    reader = local.Local(vault.resolve())
    before = snapshot(vault)
    page = content.read(reader, "read_video_note", {"video_id": key})
    assert "PrivateFolder" not in page["markdown"]
    assert "D:\\Example" not in page["markdown"]
    assert "../../media/videos/Talk.mp4" in page["markdown"]
    assert snapshot(vault) == before


def test_content_read_video_note_transfers_only_registered_note(
    vault, monkeypatch, common
):
    from hydrolitagent.topics import cli, search
    from hydrolitagent.topics.config import Ref, render_refs

    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    key = "youtube-Ab_cd-0123Z"
    target = video_note_file(vault, "Target（youtube-Ab_cd-0123Z）", key=key)
    unrelated = video_note_file(
        vault, "Unrelated（BV1REx46NEc4）", key="BV1REx46NEc4"
    )
    assert cli.main(
        ["add", "flood", "https://youtu.be/Ab_cd-0123Z", "--vault", str(vault), "--json"]
    ) == 0
    radar = next(e for e in search.catalog(vault) if e.mapping.slug == "radar")
    (radar.mapping.path.parent / "refs.toml").write_text(
        render_refs([Ref("video", "BV1REx46NEc4", "Unrelated")]), encoding="utf-8"
    )
    assert cli.build(vault, topic="radar")["ok"]
    target_rel = target.relative_to(vault).as_posix()
    unrelated_rel = unrelated.relative_to(vault).as_posix()
    reader = local.Local(vault.resolve())
    transferred = []
    original = local.Local.retrieve

    def record(self, root, files, wanted):
        transferred.extend(set(files).intersection(wanted))
        return original(self, root, files, wanted)

    monkeypatch.setattr(local.Local, "retrieve", record)
    page = content.read(reader, "read_video_note", {"video_id": key})
    assert page["source"] == target_rel
    assert page["topics"] == ["flood"]
    assert target.stem in page["markdown"]
    assert target_rel in transferred
    assert unrelated_rel not in transferred
    duplicate = video_note_file(vault, "Target copy（youtube-Ab_cd-0123Z）", key=key)
    assert duplicate.exists()
    with pytest.raises(common.Problem):
        content.read(reader, "read_video_note", {"video_id": key})


def test_content_list_recent_videos_local_newest_first_pagination(vault, common):
    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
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


def test_content_drive_recent_videos_use_drive_created(tmp_path, monkeypatch, common):
    from hydrolitagent.storage import drive as storage_drive

    content = v2("hydrolitagent.archive.content", "read")
    rows = [
        {"Path": "sources/videos/早.md", "ModTime": "2026-01-02T10:00:00Z"},
        {"Path": "sources/videos/晚.md", "ModTime": "2026-01-03T10:00:00Z"},
    ]

    def fake_call(self, *args, **kwargs):
        if any(isinstance(a, str) and ".obsidian" in a for a in args):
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


def test_content_read_refuses_unregistered_and_invalid_args(vault, published, common):
    content = v2("hydrolitagent.archive.content", "read")
    local = v2("hydrolitagent.storage.local", "Local")
    # 未登记到任何主题 refs 的网页正文不得返回。
    orphan = hashlib.sha256(b"https://example.org/orphan").hexdigest()
    (vault / "sources/web").mkdir(parents=True, exist_ok=True)
    (vault / "sources/web" / (orphan + ".md")).write_text("孤儿正文\n", encoding="utf-8")
    reader = local.Local(vault.resolve())
    with pytest.raises(common.Problem):
        content.read(reader, "read_web_note", {"url": "https://example.org/orphan"})
    for tool, bad in (
        ("read_web_note", {"url": URL, "vault": "demo"}),
        ("read_web_note", {}),
        ("read_web_note", {"url": 5}),
        ("unknown_tool", {}),
        ("read_video_note", {}),
    ):
        with pytest.raises(common.Problem):
            content.read(reader, tool, bad)


# ---------------------------------------------------------------- stage_web
def _clear_rclone_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("RCLONE_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("MYLIBRARY_HOST_CHECKED_VOLUME", raising=False)


rclone_required = pytest.mark.skipif(
    shutil.which("rclone") is None, reason="rclone local backend unavailable"
)


@pytest.fixture
def rclone_env(tmp_path, monkeypatch):
    """Local rclone backend rooted at tmp_path; Vault and Copy live side by side."""
    _clear_rclone_env(monkeypatch)
    config = tmp_path / "rclone.conf"
    config.write_text("[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n", encoding="utf-8")
    monkeypatch.setenv("RCLONE_CONFIG", str(config))
    monkeypatch.chdir(tmp_path)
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


@rclone_required
def test_content_stage_web_plans_note_refs_and_rehearsal(
    vault, staged_drive, rclone_env, common
):
    from hydrolitagent.storage import drive as storage_drive
    from hydrolitagent.topics import config as topics_config

    content = v2("hydrolitagent.archive.content", "stage_web")
    payload = _payload()
    item = _draft(payload)
    before = snapshot(vault)
    plan = content.stage_web(staged_drive, _fresh(rclone_env, "staging"), {"web_note": payload, "topic": "flood"})
    assert plan is not None
    assert set(plan) >= {"before", "choices", "similar", "route", "files", "proposal"}
    assert plan["choices"][0]["slug"] == "flood"
    note_rel = "sources/web/" + item["source_id"] + ".md"
    assert note_rel in plan["files"]  # 来源 ID 位置
    assert "topics/flood/refs.toml" in plan["files"]
    assert list(plan["files"]) == list(plan["proposal"]["files"])
    assert "?id=7" not in plan["route"]
    ordered = list(plan["files"])
    assert ordered.index(note_rel) < ordered.index("topics/flood/refs.toml")
    generated = next(i for i, path in enumerate(ordered) if path.startswith("topics/_generated/"))
    assert ordered.index("topics/flood/refs.toml") < generated
    if CATALOG in ordered:
        assert ordered[-1] == CATALOG
    assert payload["note"]["summary"] in plan["route"]
    assert payload["source"]["passages"][0]["text"] in plan["route"]
    note_bytes = base64.b64decode(plan["proposal"]["files"][note_rel])
    assert note_bytes == item["markdown"].encode()  # 网页证据
    assert URL in note_bytes.decode()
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
    # 完全重复：副本上同一份 web_note 不再生成发布计划。
    assert content.stage_web(copy_drive, _fresh(rclone_env, "staging2"), {"web_note": payload, "topic": "flood"}) is None
    # 相同内容跨主题复用：只登记实际登记位置 学习/雷达/refs.toml 的引用，不重写笔记。
    plan_radar = content.stage_web(
        copy_drive, _fresh(rclone_env, "staging3"), {"web_note": payload, "topic": "radar"}
    )
    assert plan_radar is not None
    assert note_rel not in plan_radar["files"]
    assert any(p.startswith("学习/雷达/") for p in plan_radar["files"])
    _rehearse(copy, plan_radar)
    radar_refs, _ = topics_config.load_refs(copy / "学习/雷达/refs.toml")
    assert [(r.kind, r.value) for r in radar_refs] == [("link", item["url"]), ("file", note_rel)]
    # 冲突拒绝：同源不同内容不得再次生成计划。
    with pytest.raises(common.Problem):
        content.stage_web(
            copy_drive,
            _fresh(rclone_env, "staging4"),
            {"web_note": _payload(summary="另一份结论"), "topic": "flood"},
        )


def _fresh(root, name):
    directory = Path(root) / name
    directory.mkdir()
    return directory


@rclone_required
def test_content_stage_web_new_topic_plan(vault, staged_drive, rclone_env):
    content = v2("hydrolitagent.archive.content", "stage_web")
    payload = _payload()
    item = _draft(payload)
    before = snapshot(vault)
    plan = content.stage_web(
        staged_drive,
        _fresh(rclone_env, "staging-new"),
        {
            "web_note": payload,
            "new_topic": {"title": "新的研究", "slug": "research", "goal": "目标", "steps": ["起步"]},
        },
    )
    assert plan is not None
    assert plan["choices"][0]["slug"] == "research"
    note_rel = "sources/web/" + item["source_id"] + ".md"
    assert note_rel in plan["files"]
    assert any(p.startswith("topics/research/") for p in plan["files"])
    assert "?id=7" not in plan["route"]
    ordered = list(plan["files"])
    refs_rel = "topics/research/refs.toml"
    generated = next(i for i, path in enumerate(ordered) if path.startswith("topics/_generated/"))
    assert ordered.index(note_rel) < ordered.index(refs_rel) < generated
    assert ordered == list(plan["proposal"]["files"])
    assert CATALOG in ordered
    assert ordered[-1] == CATALOG
    assert payload["note"]["summary"] in plan["route"]
    assert payload["source"]["passages"][0]["text"] in plan["route"]
    assert URL in base64.b64decode(plan["proposal"]["files"][note_rel]).decode()
    assert snapshot(vault) == before


@rclone_required
def test_content_stage_web_rejects_invalid_or_exclusive_params(
    vault, staged_drive, rclone_env, common
):
    content = v2("hydrolitagent.archive.content", "stage_web")
    item = _draft(_payload())  # 预渲染结果不再是合法输入
    for index, bad in enumerate(
        (
            {"web_note": item, "topic": "flood"},  # 预渲染 markdown 直传被拒
            {"web_note": _payload(citation_ids=["pX"]), "topic": "flood"},  # 引用不存在的证据
            {"web_note": _payload(), "topic": "flood", "link": {"url": "https://example.org/x"}},
            {"web_note": _payload(), "topic": "flood", "attachment": "a.pdf"},
            {"web_note": _payload(), "topic": "flood", "job": "x"},
            {"web_note": _payload()},
            {"web_note": _payload(), "topic": "flood",
             "new_topic": {"title": "t", "slug": "s", "goal": "g", "steps": ["s"]}},
            {"web_note": _payload(), "topic": "missing-topic"},
            {"web_note": {"source_id": "broken"}, "topic": "flood"},
            {"topic": "flood"},
            {"web_note": _title_only_payload(), "topic": "flood"},  # 仅标题没有正文依据
        )
    ):
        with pytest.raises(common.Problem):
            content.stage_web(staged_drive, _fresh(rclone_env, f"staging-bad-{index}"), bad)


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
