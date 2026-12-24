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
