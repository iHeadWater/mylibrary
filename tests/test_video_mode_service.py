"""Mode requests across the standalone queue and its two API surfaces."""

import json
import sqlite3

import pytest

from hydrolitagent.video_service import _api, jobs, preview, pipeline
from hydrolitagent.video_service.errors import VideoError

SOURCE = dict(client="user", url="https://youtu.be/X4SyCMN4P8Y", request_id="one")


def test_existing_database_migration_consent_identity_and_modes(tmp_path, monkeypatch):
    with sqlite3.connect(tmp_path / "jobs.sqlite3") as db:
        db.execute("""CREATE TABLE jobs (job TEXT PRIMARY KEY, client TEXT NOT NULL,
            source TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
            attempt INTEGER NOT NULL DEFAULT 1, queued_at REAL, stage TEXT NOT NULL,
            progress INTEGER DEFAULT 0, error TEXT, result TEXT)""")
        db.execute("""INSERT INTO jobs(job,client,source,kind,status,stage)
            VALUES ('saved','user','youtube-X4SyCMN4P8Y','video','ready','ready')""")
    service = jobs.VideoJobs(tmp_path)
    assert service.submit(**SOURCE)["job"] == "saved"
    want = ["brief", "podcast"]
    with pytest.raises(VideoError, match="JOB_CONFLICT"):
        service.submit(**SOURCE, modes=want)
    args = dict(SOURCE, request_id="two")
    receipt = service.submit(**args, modes=want)
    assert receipt["modes"] == ["podcast", "brief"]
    assert receipt["job"] != "saved" and receipt["status"] == "needs_consent"
    assert service.submit(**args, modes=["podcast", "brief", "brief"]) == receipt
    with pytest.raises(VideoError, match="INVALID_REQUEST"):
        service.submit(**args, modes=["bogus"])
    with pytest.raises(VideoError, match="INVALID_REQUEST"):
        service.submit(**args, modes=["brief"], kind="download")
    monkeypatch.setenv("VIDEO_NOTES_DEFAULT_MODE", "podcast")
    assert service.submit(**dict(SOURCE, request_id="three"))["modes"] == ["podcast"]


def test_modes_only_valid_for_generation():
    data = {"url": SOURCE["url"], "request_id": "A"}
    assert _api._valid("submit_video_job", dict(data, modes=["podcast", "brief"]))
    assert not _api._valid("download_video", dict(data, modes=["podcast"]))
    for value in [[], None, "brief", ["bad"], [False], ["brief"] * 4]:
        assert not _api._valid("submit_video_job", dict(data, modes=value))
    assert _api._valid("read_video_image", {"job": "A", "mode": "brief", "image": 1})
    assert not _api._valid("read_video_preview", {"job": "A", "mode": "../x"})


def test_different_drafts_have_separate_verified_previews(tmp_path, monkeypatch):
    from PIL import Image
    from hydrolitagent.literature.video_notes import modes

    service = jobs.VideoJobs(tmp_path)
    owner = dict(client="user", job="one")
    data = {}
    for mode in ("lecture", "brief"):
        d = modes.draft_dir(tmp_path, mode)
        (d / "images").mkdir(parents=True)
        Image.new("RGB", (4, 4)).save(d / "images/f0002.jpg")
        note = f"---\nnote_mode: {mode}\n---\n{mode}\n![[images/f0002.jpg]]\n"
        note += (
            "## 全文整理\ncomplete" if mode == "lecture" else "## 精听片段\n- [00:00:01](#t=1)"
        )
        (d / "note.md").write_text(note, encoding="utf8")
        (d / "note.html").write_text("done", encoding="utf8")
        data[mode] = preview.verify(d, mode=mode)
    with pytest.raises(VideoError, match="INCOMPLETE_NOTE"):
        preview.verify(modes.draft_dir(tmp_path, "brief"))
    monkeypatch.setattr(service, "_draft", lambda *_: (tmp_path, {"variants": data}))
    assert "brief" in service.preview(**owner, mode="brief")["markdown"]
    assert "lecture" in service.preview(**owner)["markdown"]
    with pytest.raises(VideoError):
        service.image(**owner, image=1, mode="podcast")
    assert service.image(**owner, image=1, mode="brief")["jpeg"]


def test_service_preserves_two_hour_limit_even_for_sparse_vision():
    with pytest.raises(VideoError, match="UNSUPPORTED_DURATION"):
        pipeline._duration({"duration": 7201})
