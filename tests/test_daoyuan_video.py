"""Daoyuan's full conversation against an isolated rclone backend."""

import os
import shutil
from pathlib import Path

import pytest

from hydrolitagent.daoyuan import media, workflow
from hydrolitagent.daoyuan.drive import Drive
from hydrolitagent.topics import cli
from hydrolitagent.topics.config import load_refs
from scripts import hermes_video_preflight as auth

BV = "BV1REx46NEc4"
URL = f"https://www.bilibili.com/video/{BV}/?spm_id_from=abc"
VIDEO = {
    "id": BV,
    "title": "山洪预警案例",
    "duration": 90,
    "author": "讲师",
    "origin": "字幕",
    "cues": [
        {"start": 0, "end": 35, "text": "雷达反射率需要结合雨量站数据校正。"},
        {"start": 45, "end": 89, "text": "山洪预警需要考虑土壤含水量与误报率。"},
    ],
    "frames": [],
}
NOTE = {
    "summary": "预警阈值随土壤湿度变化。",
    "limits": "只有一个流域的案例。",
    "chapters": [
        {"cue": 1, "heading": "雷达降雨", "body": "用站点降水校正雷达。"},
        {"cue": 2, "heading": "山洪预警", "body": "关注土壤含水量。"},
    ],
    "topics": {
        "flood": "可用于比较湿润条件下的误报率。",
        "rain": "比较站点与雷达估雨。",
    },
}


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


@pytest.fixture
def setup(tmp_path, monkeypatch):
    if not shutil.which("rclone"):
        pytest.skip("needs local rclone")
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "rclone.conf"
    cfg.write_text("[gdrive]\ntype = local\nroot_folder_id = Zotero_Papers\n")
    monkeypatch.setenv("RCLONE_CONFIG", str(cfg))
    vault = tmp_path / "Papers/Vault"
    (vault / ".obsidian").mkdir(parents=True)
    for slug, title, extra in [
        ("flood", "山洪预警", ["--path", "学习/山洪"]),
        ("rain", "雷达降雨", []),
    ]:
        assert (
            cli.main(
                ["new", slug, "--title", title, "--vault", str(vault), "--json", *extra]
            )
            == 0
        )
    (vault / "学习/山洪/refs.toml").write_bytes(b"# user comment\n")
    (vault / "学习/山洪/materials").mkdir(exist_ok=True)
    (vault / "学习/山洪/materials/prior.txt").write_bytes(b"prior")
    assert cli.build(vault)["ok"]
    monkeypatch.setattr(media, "collect", lambda bv, **kw: dict(VIDEO))
    monkeypatch.setattr(auth, "PROFILE_HOME", str(tmp_path.resolve()))
    for key, val in dict(
        HERMES_HOME=str(tmp_path.resolve()),
        HERMES_SESSION_PROFILE="daoyuan",
        HERMES_SESSION_CHAT_TYPE="dm",
        HERMES_SESSION_PLATFORM="feishu",
        HERMES_SESSION_CHAT_ID="chat",
        HERMES_SESSION_USER_ID="tester",
        HYDROLITAGENT_CAPTURE_OWNER="feishu:tester",
        HERMES_SESSION_MESSAGE_ID="m1",
    ).items():
        monkeypatch.setenv(key, val)
    monkeypatch.delenv("HERMES_PROFILE", raising=False)
    orig = Drive.marker

    def marker(self):
        orig(self, require_id=False)
        return "marker-id"

    monkeypatch.setattr(Drive, "marker", marker)
    state = tmp_path / "state"
    state.mkdir()
    drive = Drive("gdrive:Papers/Vault")

    def run(op, **kw):
        return workflow.run(state, drive, op, kw)

    return run, vault, drive


def prepare(run):
    fetched = run("fetch", url=URL)
    assert fetched["video"]["cues"][1]["start"] == 45
    assert fetched["topics"][0]["slug"] == "flood"
    preview = run("preview", job=fetched["job"], note=NOTE)
    assert "00:45" in preview["markdown"]
    return preview["confirmation"]


def test_phone_archive_and_replay(setup, monkeypatch):
    run, vault, drive = setup
    before = snapshot(vault)
    cfg = Path(os.environ["RCLONE_CONFIG"]).read_bytes()
    confirmation = prepare(run)
    assert snapshot(vault) == before
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("commit", confirmation=confirmation, choice=1)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    result = run("commit", confirmation=confirmation, choice=1)
    assert result["status"] == "saved"
    files = snapshot(vault)
    note = files[result["source"]].decode()
    assert "00:45" in note and "?t=45" in note and "土壤含水量" in note
    assert "误报率" in files[result["interpretation"]].decode()
    assert result["interpretation"].startswith("学习/山洪/materials/视频解读/")
    assert files["学习/山洪/refs.toml"].startswith(b"# user comment")
    assert [x.value for x in load_refs(vault / "学习/山洪/refs.toml")[0]] == [BV]
    index = files["topics/_generated/flood.md"].decode()
    assert "prior.txt" in index and "视频解读" in index and "sources/videos" in index
    assert files["学习/山洪/index.md"] == before["学习/山洪/index.md"]
    assert files["topics/_generated/rain.md"] == before["topics/_generated/rain.md"]
    assert "flood" in files["topics/_generated/_topics.md"].decode()
    assert (
        run("commit", confirmation=confirmation, choice=1)["status"] == "already_saved"
    )
    assert run("read", url=BV)["markdown"] == note
    assert snapshot(vault) == files
    assert cli.build(vault, topic="flood")["ok"] and snapshot(vault) == files
    assert Path(os.environ["RCLONE_CONFIG"]).read_bytes() == cfg


def test_wrong_chat_and_conflict(setup, monkeypatch):
    run, vault, drive = setup
    confirmation = prepare(run)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "other")
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("commit", confirmation=confirmation, choice=1)
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "chat")
    (vault / "学习/山洪/refs.toml").write_bytes(b"# from PC")
    before = snapshot(vault)
    with pytest.raises(auth.Problem, match="REMOTE_CHANGED"):
        run("commit", confirmation=confirmation, choice=1)
    assert before == snapshot(vault)


def test_interrupted_delivery_resumes(setup, monkeypatch):
    run, vault, drive = setup
    confirmation = prepare(run)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    original = drive.upload

    def fail(path, *args):
        if path.endswith("refs.toml"):
            raise auth.Problem("DRIVE_UNAVAILABLE")
        original(path, *args)

    monkeypatch.setattr(drive, "upload", fail)
    with pytest.raises(auth.Problem, match="DRIVE_UNAVAILABLE"):
        run("commit", confirmation=confirmation, choice=1)
    assert list((vault / "sources/videos").glob("*.md"))
    assert run("fetch", url=URL)["status"] == "incomplete"
    monkeypatch.setattr(drive, "upload", original)
    assert run("commit", confirmation=confirmation, choice=1)["status"] == "saved"
    assert len(list((vault / "sources/videos").glob("*.md"))) == 1
    assert (vault / "log.md").read_text(encoding="utf8").count(BV) == 1


def test_bad_citation_and_cancel(setup, monkeypatch):
    run, vault, _ = setup
    before = snapshot(vault)
    job = run("fetch", url=BV)["job"]
    with pytest.raises(auth.Problem, match="INVALID_NOTE"):
        run(
            "preview",
            job=job,
            note=dict(NOTE, chapters=[dict(NOTE["chapters"][0], cue=99)]),
        )
    confirm = run("preview", job=job, note=NOTE)["confirmation"]
    run("cancel", job=job)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("commit", confirmation=confirm, choice=1)
    assert before == snapshot(vault)


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/" + BV,
        URL + "&p=2",
        BV + "/x",
        "file:///passwd",
        "https://www.bilibili.com@other/video/" + BV,
    ],
)
def test_only_public_single_bv(link):
    with pytest.raises(auth.Problem):
        media.identify(link)


SRT = """1
00:00:00,000 --> 00:00:35,000
雷达反射率需要结合雨量站数据校正。

2
00:00:45,000 --> 00:01:29,000
山洪预警需要考虑土壤含水量与误报率。
"""


def test_real_subtitles_no_model_or_network(monkeypatch):
    monkeypatch.setattr(
        media.subprocess, "run", lambda *a, **k: pytest.fail("unexpected subprocess")
    )
    result = media.collect(BV, title="测试视频", subtitles=SRT)
    assert result["cues"][1]["start"] == 45
    assert result["origin"] == "提供的字幕"
    for value in ("只有一个标题", SRT.replace("00:00:35,000", "00:00:00,000")):
        with pytest.raises(auth.Problem, match="NO_TRANSCRIPT"):
            media.collect(BV, title="测试视频", subtitles=value)


def test_link_download_and_local_transcription(monkeypatch):
    assert media.identify(URL) == BV
    meta = {
        "id": BV,
        "duration": 90,
        "uploader": "作者",
        "title": "山洪预警",
        "subtitles": {"zh-Hans": [{"data": SRT}]},
    }
    monkeypatch.setattr(media, "metadata", lambda bv: meta)
    assert media.collect(BV)["cues"] == VIDEO["cues"]
    meta["id"] = BV + "_p1"
    with pytest.raises(auth.Problem, match="MULTIPART_OR_WRONG_VIDEO"):
        media.collect(BV)
    meta.update(id=BV, subtitles={})
    with pytest.raises(auth.Problem, match="NO_TRANSCRIPT"):
        media.collect(BV)
    monkeypatch.setattr(media, "download", lambda *a: None)
    monkeypatch.setattr(media, "transcript", lambda *a: VIDEO["cues"])
    assert media.collect(BV, transcribe=True)["origin"] == "本地语音转写"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_real_jpeg_frames(tmp_path):
    import base64
    import subprocess

    clip = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=duration=5:size=128x96:rate=2",
            "-c:v",
            "mpeg4",
            str(clip),
        ],
        check=True,
    )
    shots = media.extract(clip, 5)
    assert shots and len(shots) <= 4
    assert all(base64.b64decode(s["data"]).startswith(b"\xff\xd8") for s in shots)


def test_marker_uses_directory_listing_for_stable_id(monkeypatch):
    d = Drive("gdrive:Vault")

    def local(*args):
        if "--stat" in args:
            return b'{"IsDir":true}'
        assert "--dirs-only" in args and "/.obsidian/" in args
        return b'[{"Path":".obsidian","IsDir":true,"ID":"vault-id"}]'

    monkeypatch.setattr(d, "call", local)
    assert d.marker() == "vault-id"
    monkeypatch.setattr(
        d,
        "call",
        lambda *a: (
            b'[{"Path":".obsidian","IsDir":true,"ID":"one"},{"Path":".obsidian","IsDir":true,"ID":"two"}]'
        ),
    )
    with pytest.raises(auth.Problem):
        d.marker()


def test_existing_frames_are_immutable(setup, monkeypatch):
    run, vault, _ = setup
    frame = vault / f"media/videos/{BV}/frame-1.jpg"
    frame.parent.mkdir(parents=True)
    frame.write_bytes(b"prior")
    monkeypatch.setattr(
        media,
        "collect",
        lambda *a, **k: dict(
            VIDEO, frames=[dict(second=1, name="frame-1.jpg", data="bmV3")]
        ),
    )
    confirmation = prepare(run)
    before = snapshot(vault)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    with pytest.raises(auth.Problem, match="MEDIA_CONFLICT"):
        run("commit", confirmation=confirmation, choice=1)
    assert before == snapshot(vault)


def test_reply_cannot_confirm_two_jobs(setup, monkeypatch):
    run, vault, _ = setup
    first = prepare(run)
    second = prepare(run)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    run("commit", confirmation=first, choice=1)
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("commit", confirmation=second, choice=2)


def test_cancel_removes_only_own_images(setup, monkeypatch):
    run, vault, _ = setup
    state = vault.parent.parent / "state"
    config = state / "other.json"
    config.write_bytes(b"{}")
    os.utime(config, (1, 1))
    monkeypatch.setattr(
        media,
        "collect",
        lambda *a, **k: dict(
            VIDEO, frames=[dict(second=1, name="frame-1.jpg", data="bmV3")]
        ),
    )
    key = run("fetch", url=URL)["job"]
    image = Path(run("frames", job=key)["paths"][0])
    assert image.exists()
    run("cancel", job=key)
    assert not image.exists() and config.exists()


def test_paginated_evidence(setup, monkeypatch):
    run, _, _ = setup
    monkeypatch.setattr(
        media, "collect", lambda *a, **k: dict(VIDEO, cues=VIDEO["cues"] * 75)
    )
    first = run("fetch", url=URL)
    assert len(first["video"]["cues"]) < 150
    more = run("cues", job=first["job"], offset=first["next"])
    assert more["cues"][0]["number"] == first["next"] + 1
    assert more["next"] is None


def test_hand_edited_index_not_published(setup, monkeypatch):
    run, vault, _ = setup
    (vault / "topics/_generated/flood.md").write_bytes(b"my work")
    confirmation = prepare(run)
    before = snapshot(vault)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    with pytest.raises(auth.Problem, match="INDEX_CONFLICT"):
        run("commit", confirmation=confirmation, choice=1)
    assert before == snapshot(vault)


def test_confirmed_second_topic_reuses_original(setup, monkeypatch):
    run, vault, _ = setup
    first = prepare(run)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    saved = run("commit", confirmation=first, choice=1)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m3")
    more = run("fetch", url=URL, additional=True)
    second = run(
        "preview", job=more["job"], note=dict(NOTE, topics={"rain": "另一种解读。"})
    )
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m4")
    result = run("commit", confirmation=second["confirmation"], choice=1)
    assert saved["source"] == result["source"]
    assert len(list((vault / "sources/videos").glob("*.md"))) == 1
    assert "另一种解读" in (vault / result["interpretation"]).read_text(encoding="utf8")


def test_failed_publish_can_be_released_without_writing(setup, monkeypatch):
    run, vault, drive = setup
    confirmation = prepare(run)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    before = snapshot(vault)
    with monkeypatch.context() as patch:

        def fail(*args):
            raise auth.Problem("DRIVE_UNAVAILABLE")

        patch.setattr(drive, "upload", fail)
        with pytest.raises(auth.Problem, match="DRIVE_UNAVAILABLE"):
            run("commit", confirmation=confirmation, choice=1)
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("abandon", confirmation=confirmation, accept_partial=True)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m3")
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("abandon", confirmation=confirmation)
    assert (
        run("abandon", confirmation=confirmation, accept_partial=True)["status"]
        == "released_unverified"
    )
    assert before == snapshot(vault)
    assert run("fetch", url=URL)["status"] == "needs_analysis"


def test_transcription_does_not_consume_confirmation_window(setup, monkeypatch):
    run, _, _ = setup
    now = [500.0]
    monkeypatch.setattr(workflow.time, "time", lambda: now[0])

    def slow(*args, **kw):
        now[0] += 4000
        return dict(VIDEO)

    monkeypatch.setattr(media, "collect", slow)
    assert prepare(run)


NEW = dict(
    slug="flood-model",
    title="山洪预警模型",
    goal="评估预警效果",
    steps=["比较数据来源", "检验漏报率"],
)


def test_new_topic_from_phone(setup, monkeypatch):
    from hydrolitagent.daoyuan import query

    run, vault, drive = setup
    before = snapshot(vault)
    config = Path(os.environ["RCLONE_CONFIG"]).read_bytes()
    preview = run("create", new_topic=NEW)
    assert preview["choices"][0]["path"] == "topics/flood-model"
    assert preview["similar"][0]["slug"] == "flood"
    assert "检验漏报率" in preview["markdown"]
    token = preview["confirmation"]
    assert before == snapshot(vault)
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("commit", confirmation=token, choice=1)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    result = run("commit", confirmation=token, choice=1)
    assert result["status"] == "saved" and result["topic"] == "flood-model"
    assert run("commit", confirmation=token, choice=1)["status"] == "already_saved"
    assert (
        "评估预警效果"
        in query.run(drive, "route", dict(slug="flood-model"))["markdown"]
    )
    assert query.run(drive, "list", {})["total"] == 3
    assert cli.show_topic(vault, "flood-model")["title"] == NEW["title"]
    after = snapshot(vault)
    assert "山洪预警模型" in after["topics/_generated/_topics.md"].decode()
    assert cli.build(vault, topic="flood-model")["ok"] and snapshot(vault) == after
    for name, data in before.items():
        if not name.startswith("topics/_generated/"):
            assert after[name] == data
    assert config == Path(os.environ["RCLONE_CONFIG"]).read_bytes()


@pytest.mark.parametrize(
    "changes,error",
    [
        (dict(slug="flood"), "TOPIC_EXISTS"),
        (dict(title="雷达降雨"), "TOPIC_EXISTS"),
        (dict(slug="../private"), "INVALID_TOPIC"),
        (dict(path="outside"), "INVALID_TOPIC"),
        (dict(steps=[]), "INVALID_TOPIC"),
        (dict(title="注入\n#"), "INVALID_TOPIC"),
    ],
)
def test_invalid_new_topic(setup, changes, error):
    run, vault, _ = setup
    before = snapshot(vault)
    with pytest.raises(auth.Problem, match=error):
        run("create", new_topic=dict(NEW, **changes))
    assert snapshot(vault) == before


def test_create_auto_slug_cancel_and_conflict(setup, monkeypatch):
    run, vault, _ = setup
    before = snapshot(vault)
    new = {k: v for k, v in NEW.items() if k != "slug"}
    preview = run("create", new_topic=new)
    assert preview["choices"][0]["slug"].isascii()
    run("cancel", job=preview["job"])
    assert snapshot(vault) == before
    preview = run("create", new_topic=NEW)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    target = vault / "topics/flood-model"
    target.mkdir()
    (target / "index.md").write_bytes(b"PC")
    before = snapshot(vault)
    with pytest.raises(auth.Problem, match="TOPIC_EXISTS|REMOTE_CHANGED"):
        run("commit", confirmation=preview["confirmation"], choice=1)
    assert snapshot(vault) == before


@pytest.mark.parametrize("choice", [1, 2])
def test_new_video_option(setup, monkeypatch, choice):
    run, vault, drive = setup
    before = snapshot(vault)
    job = run("fetch", url=URL)["job"]
    note = dict(
        NOTE, topics={"flood": "山洪案例", "flood-model": "在模型中检验土壤含水量。"}
    )
    preview = run("preview", job=job, note=note, new_topic=NEW)
    assert [x["slug"] for x in preview["choices"]] == ["flood", "flood-model"]
    assert preview["choices"][-1]["steps"] == NEW["steps"]
    assert before == snapshot(vault)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    token = preview["confirmation"]
    saved = run("commit", confirmation=token, choice=choice)
    assert saved["topic"] == preview["choices"][choice - 1]["slug"]
    assert (vault / "topics/flood-model").exists() == (choice == 2)
    assert "视频解读" in (vault / saved["index"]).read_text(encoding="utf8")
    assert len(list((vault / "sources/videos").glob("*.md"))) == 1
    assert run("fetch", url=BV)["status"] == "already_saved"


def test_interrupted_new_topic_before_catalog(setup, monkeypatch):
    run, vault, drive = setup
    preview = run("create", new_topic=NEW)
    original = drive.upload_batch

    def fail(folder, changes, **kwargs):
        if "topics/_generated/_topics.json" in changes:
            raise auth.Problem("DRIVE_UNAVAILABLE")
        original(folder, changes, **kwargs)

    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    kwargs = dict(confirmation=preview["confirmation"], choice=1)
    with monkeypatch.context() as patch:
        patch.setattr(drive, "upload_batch", fail)
        with pytest.raises(auth.Problem, match="DRIVE_UNAVAILABLE"):
            run("commit", **kwargs)
    assert (vault / "topics/flood-model/refs.toml").exists()
    assert run("pending")["confirmation"] == kwargs["confirmation"]
    with pytest.raises(auth.Problem, match="UNFINISHED_UPLOAD"):
        run("fetch", url=BV)
    assert run("commit", **kwargs)["status"] == "saved"
    assert run("pending")["status"] == "clear"


def test_creation_rejects_case_alias_of_generated_page(setup):
    run, vault, _ = setup
    (vault / "topics/_generated/FLOOD-MODEL.md").write_bytes(b"private")
    before = snapshot(vault)
    with pytest.raises(auth.Problem, match="TOPIC_EXISTS"):
        run("create", new_topic=NEW)
    assert before == snapshot(vault)


def test_creation_redacts_suggestions(setup):
    run, vault, _ = setup
    (vault / "学习/山洪/index.md").write_text(
        "# 山洪预警 https://user:PRIVATE@example.org/a?token=PRIVATE", encoding="utf8"
    )
    preview = run("create", new_topic=NEW)
    assert "PRIVATE" not in str(preview)
    assert "PRIVATE" not in str(run("fetch", url=URL))


def test_abandon_message_cannot_create_another_topic(setup, monkeypatch):
    run, _, drive = setup
    first = run("create", new_topic=NEW)["confirmation"]
    other = run("create", new_topic=dict(NEW, slug="other"))["confirmation"]
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise auth.Problem("DRIVE_UNAVAILABLE")

        patch.setattr(drive, "upload_batch", fail)
        with pytest.raises(auth.Problem, match="DRIVE_UNAVAILABLE"):
            run("commit", confirmation=first, choice=1)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m3")
    run("abandon", confirmation=first, accept_partial=True)
    with pytest.raises(auth.Problem, match="CONFIRMATION_REQUIRED"):
        run("commit", confirmation=other, choice=1)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m4")
    assert run("commit", confirmation=other, choice=1)["status"] == "saved"


def test_additional_preview_matches_new_interpretation(setup, monkeypatch):
    run, vault, _ = setup
    token = prepare(run)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    prior = run("commit", confirmation=token, choice=1)
    source = vault / prior["source"]
    original = source.read_bytes()
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m3")
    job = run("fetch", url=URL, additional=True)["job"]
    note = dict(
        NOTE,
        topics={NEW["slug"]: "新的解读角度"},
        chapters=[dict(NOTE["chapters"][0], body="仅在完整笔记中")],
    )
    second = run("preview", job=job, note=note, new_topic=NEW)
    assert second["reused_source"] == prior["source"]
    assert "仅在完整笔记中" not in second["markdown"]
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m4")
    result = run("commit", confirmation=second["confirmation"], choice=1)
    assert (vault / result["interpretation"]).read_text(encoding="utf8") == second[
        "markdown"
    ]
    assert original == source.read_bytes()


@pytest.mark.parametrize("with_video", [False, True])
def test_new_topic_stage_matches_pc_on_all_platforms(tmp_path, with_video):
    """CI can exercise the same creation pipeline even without rclone."""
    import json

    from hydrolitagent.daoyuan import creation
    from hydrolitagent.daoyuan.drive import CATALOG, digest

    root = tmp_path.resolve() / "staging"
    root.mkdir()
    assert cli.create_topic(root, "old", "已有主题")["ok"]
    original = snapshot(root)
    before = {name: digest(data) for name, data in original.items()}
    rows = auth.entries(json.loads(original[CATALOG]))

    class Local:
        def require_new_folder(self, slug):
            assert not (root / "topics" / slug).exists()

    spec = creation.specification(NEW)
    video_args = (
        (VIDEO, dict(NOTE, topics={NEW["slug"]: "新的模型视角"})) if with_video else ()
    )
    result, changes, _ = creation.stage(root, Local(), rows, before, spec, *video_args)
    assert list(changes)[-1] == CATALOG
    assert result["created_topic"] == spec["path"]
    assert snapshot(root) == {**original, **changes}
    assert cli.list_topics(root)["ok"]
    assert len(cli.list_topics(root)["topics"]) == 2
    assert cli.build(root, topic=NEW["slug"])["ok"]
    assert snapshot(root) == {**original, **changes}


def test_preview_does_not_scan_sources_or_external_refs(setup, monkeypatch):
    from hydrolitagent.daoyuan.drive import CATALOG, MANIFEST

    run, vault, drive = setup
    (vault / "sources/videos").mkdir(parents=True)
    for i in range(100):
        (vault / f"sources/videos/unfiled{i}.md").write_text("# paper")
    (vault / "other").mkdir()
    with (vault / "topics/rain/refs.toml").open("a", encoding="utf8") as refs:
        for i in range(20):
            (vault / f"other/file{i}.pdf").write_bytes(b"pdf")
            refs.write(f'\n[[ref]]\nkind="file"\nvalue="other/file{i}.pdf"\n')
    assert cli.build(vault)["ok"]
    calls = []
    downloads = []
    original = drive.call

    def spy(*args):
        calls.append(args)
        if args[0] == "copy":
            downloads.extend(
                Path(args[args.index("--files-from-raw") + 1])
                .read_text(encoding="utf8")
                .splitlines()
            )
        return original(*args)

    monkeypatch.setattr(drive, "call", spy)
    before = snapshot(vault)
    preview = run("create", new_topic=NEW)
    assert len(calls) <= 4
    assert set(downloads) == {CATALOG, MANIFEST}
    assert not any(
        any(
            part in str(args)
            for part in ("sources/", "materials/", "other/", "media/", "reading/")
        )
        for args in calls
    )
    assert before == snapshot(vault)
    assert preview["timings_ms"]["total"] >= 0
    calls.clear()
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    saved = run("commit", confirmation=preview["confirmation"], choice=1)
    assert not any("other/" in str(args) or "materials/" in str(args) for args in calls)
    assert "unfiled99" in (vault / saved["index"]).read_text(encoding="utf8")
    assert (vault / "topics/flood-model/index.md").read_text(
        encoding="utf8"
    ) == preview["markdown"]
    after = snapshot(vault)
    assert cli.build(vault, topic=NEW["slug"])["ok"] and after == snapshot(vault)


def test_catalog_changed_after_preview(setup, monkeypatch):
    run, vault, _ = setup
    p = run("create", new_topic=NEW)
    assert cli.create_topic(vault, "pc", "PC")["ok"]
    before = snapshot(vault)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    with pytest.raises(auth.Problem, match="REMOTE_CHANGED"):
        run("commit", confirmation=p["confirmation"], choice=1)
    assert before == snapshot(vault)


def test_preview_keeps_full_confirmation_window(setup, monkeypatch):
    run, vault, drive = setup
    now = [2000.0]
    monkeypatch.setattr(workflow.time, "time", lambda: now[0])
    original = drive.require_new_folder

    def delayed(slug):
        now[0] += 524
        return original(slug)

    monkeypatch.setattr(drive, "require_new_folder", delayed)
    p = run("create", new_topic=NEW)
    now[0] += 3550
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "m2")
    assert run("commit", confirmation=p["confirmation"], choice=1)["status"] == "saved"


def test_catalog_preview_redacts_title_and_skips_finder_files(setup):
    run, vault, _ = setup
    assert cli.create_topic(
        vault, "link", "山洪预警模型 https://user:PRIVATE@example.org/p?key=PRIVATE"
    )["ok"]
    for name in [".DS_Store", "._link.md"]:
        (vault / "topics/_generated" / name).write_bytes(b"PRIVATE")
    preview = run("create", new_topic=NEW)
    assert "https://example.org/p" in str(preview["similar"])
    assert "PRIVATE" not in str(preview)


def test_preview_reads_only_catalog_on_every_platform(tmp_path, monkeypatch):
    from hydrolitagent.daoyuan import creation
    from hydrolitagent.daoyuan.drive import CATALOG, MANIFEST, digest

    root = tmp_path.resolve() / "pc"
    assert cli.create_topic(root, "old", "山洪")["ok"]
    files = snapshot(root)

    class Preview:
        def list_files(self, patterns):
            assert not any("sources" in p or "materials" in p for p in patterns)
            return {
                n: digest(v)
                for n, v in files.items()
                if n.startswith("topics/_generated/")
            }

        def retrieve(self, folder, hashes, wanted):
            assert wanted == {CATALOG, MANIFEST}
            for name in wanted:
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / name).write_bytes(files[name])

        def require_new_folder(self, slug):
            assert slug == NEW["slug"]

    staging = tmp_path.resolve() / "preview"
    _, matches, route, _ = creation.catalog_preview(
        staging, Preview(), creation.specification(NEW)
    )
    assert matches[0]["slug"] == "old"
    assert cli.create_topic(root, **NEW)["ok"]
    assert route == (root / "topics/flood-model/index.md").read_bytes()
    files[CATALOG] += b" "
    with pytest.raises(auth.Problem, match="INDEX_CONFLICT"):
        creation.catalog_preview(
            tmp_path.resolve() / "other", Preview(), creation.specification(NEW)
        )


def test_creation_commit_batches_checked_files(setup, monkeypatch):
    from hydrolitagent.daoyuan.drive import CATALOG, MANIFEST

    run, vault, drive = setup
    p = run("create", new_topic=NEW)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "second")
    ops = []
    uploads = []
    readbacks = []
    original = drive.call

    def spy(*args):
        ops.append(args[0])
        if args[0] == "copy":
            paths = set(
                Path(args[args.index("--files-from-raw") + 1])
                .read_text(encoding="utf8")
                .splitlines()
            )
            if args[-1] == drive.remote:
                uploads.append(paths)
                assert ("--ignore-existing" in args) == (len(uploads) == 1)
            else:
                readbacks.append(paths)
        return original(*args)

    monkeypatch.setattr(drive, "call", spy)
    result = run("commit", confirmation=p["confirmation"], choice=1)
    assert result["status"] == "saved"
    assert len(ops) <= 16 and "cat" not in ops and "copyto" not in ops
    assert uploads == [
        {
            "topics/flood-model/index.md",
            "topics/flood-model/mapping.toml",
            "topics/flood-model/refs.toml",
            "topics/_generated/flood-model.md",
        },
        {"topics/_generated/_topics.md", MANIFEST},
        {CATALOG},
    ]
    assert set.union(*uploads) <= set.union(*readbacks[1:])
    assert sum(map(len, readbacks[1:])) == 10  # Seven writes + three old index files
    after = snapshot(vault)
    assert cli.build(vault, topic="flood-model")["ok"] and snapshot(vault) == after


@pytest.mark.parametrize("stop", [1, 2, 3])
def test_creation_resume_partial_batch(setup, monkeypatch, stop):
    from hydrolitagent.daoyuan.drive import CATALOG

    run, vault, drive = setup
    p = run("create", new_topic=NEW)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "second")
    args = dict(confirmation=p["confirmation"], choice=1)
    old = snapshot(vault)
    original = drive.call
    uploads = []

    def interrupt(*cmd):
        if cmd[0] == "copy" and cmd[-1] == drive.remote:
            paths = Path(cmd[cmd.index("--files-from-raw") + 1])
            names = paths.read_text(encoding="utf8").splitlines()
            uploads.append(names)
            if len(uploads) == stop:
                paths.write_text(names[0] + "\n", encoding="utf8")
                original(*cmd)
                raise auth.Problem("DRIVE_UNAVAILABLE")
        return original(*cmd)

    monkeypatch.setattr(drive, "call", interrupt)
    with pytest.raises(auth.Problem, match="DRIVE_UNAVAILABLE"):
        run("commit", **args)
    assert run("pending")["status"] == "incomplete"
    partial = snapshot(vault)
    if stop < 3:
        assert old[CATALOG] == partial[CATALOG]
    done = {n for n in partial if old.get(n) != partial[n]}
    assert done
    assert run("commit", **args)["status"] == "saved"
    assert all(not done.intersection(chunk) for chunk in uploads[stop:])
    assert run("commit", **args)["status"] == "already_saved"
    assert cli.show_topic(vault, "flood-model")["ok"]


@pytest.mark.parametrize(
    "change",
    [
        "topics/flood-model/index.md",
        "topics/_generated/_topics.md",
        "topics/_generated/_topics.json",
        "topics/rain/mapping.toml",
    ],
)
def test_batch_conflict_before_publication(setup, monkeypatch, change):
    from hydrolitagent.daoyuan.drive import CATALOG

    run, vault, drive = setup
    p = run("create", new_topic=NEW)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "second")
    old = snapshot(vault)
    original = drive.call

    def edit(*cmd):
        result = original(*cmd)
        if cmd[0] == "copy" and cmd[-1] == drive.remote and "--ignore-existing" in cmd:
            (vault / change).write_bytes(b"PC edit")
        return result

    monkeypatch.setattr(drive, "call", edit)
    with pytest.raises(
        auth.Problem, match="REMOTE_CHANGED|VERIFY_FAILED|INCOMPLETE_SNAPSHOT"
    ):
        run("commit", confirmation=p["confirmation"], choice=1)
    assert (vault / change).read_bytes() == b"PC edit"
    assert change == CATALOG or (vault / CATALOG).read_bytes() == old[CATALOG]
    assert run("pending")["status"] == "incomplete"
    for name in (
        "topics/_generated/_topics.md",
        "topics/_generated/.topics-layer.json",
    ):
        if name != change:
            assert (vault / name).read_bytes() == old[name]


def test_batch_timing_distinguishes_readback_and_upload(monkeypatch):
    from types import SimpleNamespace

    from hydrolitagent.daoyuan import drive

    d = Drive("gdrive:Vault")
    monkeypatch.setattr(
        drive.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=b"")
    )
    d.call("copy", d.remote, "private")
    d.call("copy", "private", d.remote)
    assert set(d.timings) == {"copy", "copy_upload"} and d.calls == 2


@pytest.mark.parametrize("failure", ["extra", "readback", "none"])
def test_batch_checks_on_all_platforms(tmp_path, failure):
    from hydrolitagent.daoyuan import creation
    from hydrolitagent.daoyuan.drive import CATALOG, MANIFEST, digest

    shared = {CATALOG, MANIFEST, creation.CATALOG_MD}
    paths = shared | {
        "topics/new/index.md",
        "topics/new/mapping.toml",
        "topics/new/refs.toml",
        "topics/_generated/new.md",
    }
    if failure == "extra":
        paths.add("log.md")
    changes = {k: b"new" for k in paths}
    remote = {k: b"old" for k in shared}
    calls = []

    def inventory():
        return {k: digest(v) for k, v in remote.items()}

    class Local:
        def upload_batch(self, folder, todo, *, create_only):
            assert create_only == remote.keys().isdisjoint(todo)
            calls.append(set(todo))
            remote.update(todo)

        def retrieve(self, root, expected, wanted):
            for name in wanted:
                assert expected[name] == digest(remote[name])
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(
                    b"bad"
                    if failure == "readback" and name.endswith("refs.toml")
                    else remote[name]
                )

    def publish():
        creation.publish_batches(
            Local(),
            tmp_path,
            dict(topic="new", created_topic="topics/new"),
            inventory(),
            changes,
            inventory,
        )

    if failure != "none":
        with pytest.raises(
            auth.Problem,
            match="INVALID_WRITE_SET" if failure == "extra" else "VERIFY_FAILED",
        ):
            publish()
        assert all(remote[k] == b"old" for k in shared)
        if failure == "extra":
            assert calls == []
    else:
        publish()
        assert calls == [paths - shared, shared - {CATALOG}, {CATALOG}]
        assert remote == changes
