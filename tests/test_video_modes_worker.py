"""Exercise the shared publisher and its isolated worker entirely offline."""

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from hydrolitagent.common import Problem
from hydrolitagent.library_service import interface, jobs
from hydrolitagent.literature.video_notes import modes
from hydrolitagent.worker import client, contract, delivery, pipeline

KEY = "BV1REx46NEc4"
URL = "https://www.bilibili.com/video/" + KEY + "/"
SPEC = {"kind": "video", "id": KEY, "modes": ["podcast", "brief"]}


def test_batch_is_a_video_request_not_a_paper_card(tmp_path):
    spec, _ = client.source(tmp_path, "scope", {"url": URL, "modes": ["brief", "podcast"]})
    assert spec == SPEC
    assert contract.valid_spec(spec)
    assert contract.valid_spec({"kind": "video", "id": KEY})
    assert not contract.valid_spec(dict(SPEC, modes=["all"]))
    assert not contract.valid_spec(dict(SPEC, modes=["brief", "brief"]))
    assert not contract.valid_spec(dict(SPEC, kind="brief"))
    assert not contract.valid_spec(dict(SPEC, modes=[]))
    consent = jobs.consent("one", dict(remote=spec, confirmation="C", origin="node"))
    assert consent["modes"] == SPEC["modes"]
    assert consent["may_incur_cost"]
    assert "modes" in interface.OPERATIONS["submit_job"][2]
    for name in ("read_preview", "read_image", "preview_change"):
        assert "mode" in interface.OPERATIONS[name][2]


def make_work(work, mode):
    from PIL import Image

    d = modes.draft_dir(work, mode)
    (d / "frames").mkdir(parents=True, exist_ok=True)
    (d / "images").mkdir(exist_ok=True)
    data = dict(id=KEY, title="Sample", duration=30, uploader="test")
    for file, body in [
        ("meta", data),
        ("transcript", [{"start": 0, "end": 25, "text": "one"}]),
        ("polished", [{"start": 0, "end": 25, "text": "one"}]),
        ("run", dict(blocks=1, sections=1, images=1, mode=mode)),
        ("outline", {"sections": [{"from": 1, "to": 1, "title": "One"}]}),
        ("bodies", ["Test"]),
        ("full", [] if mode == "brief" else ["Complete"]),
        ("layout", [{"section": 1, "items": [{"t": 2, "para": 1, "desc": "Fig"}]}]),
        ("clips", [{"start": 1, "end": 5, "title": "One"}] if mode == "brief" else []),
    ]:
        pipeline.dump(d / (file + ".json"), body)
    image = Image.new("RGB", (16, 16), "red" if mode == "brief" else "blue")
    for directory in ("frames", "images"):
        image.save(d / directory / "f0002.jpg")
    note = f"---\ntitle: Sample\nsource_id: video:{KEY}\nsource_type: video\nnote_mode: {mode}\ntranscript: transcript.json\n---\n\n## One\n\n{mode}\n\n![[images/f0002.jpg]]\n*图｜Fig*\n"
    note += (
        "## 精听片段\n\n- [00:00:01](#t=1)\n"
        if mode == "brief"
        else "\n\n## 全文整理\n\nComplete\n"
    )
    (d / "note.md").write_text(note, encoding="utf8", newline="\n")
    (d / "note.html").write_text("<p>draft</p>", encoding="utf8")


def test_batch_roundtrip_reader_selects_only_its_own_assets(tmp_path):
    for mode in SPEC["modes"]:
        make_work(tmp_path / "work", mode)
    pipeline.import_video(tmp_path, SPEC)
    info = pipeline.read(tmp_path / "manifest.json")
    assert contract.validate_manifest(SPEC, info)
    task = {"remote": SPEC}

    def asset(i):
        return (tmp_path / "out" / info["files"][i]["name"]).read_bytes()

    fake = SimpleNamespace(call=lambda op: info, asset=asset, origin=client.MINI_ORIGIN)
    for mode in SPEC["modes"]:
        single, text = client.document(fake, task, mode)
        assert len(single["files"]) == 3
        assert f"note_mode: {mode}" in text
        assert client.open_preview("x", task, fake, mode=mode)["mode"] == mode
        video, body, timeline, _ = delivery.prepare_video(task, single, text)
        assert video["id"] == KEY and "media/videos/" in body and timeline
        assert single["files"][2]["name"] == "f0002.jpg"
        assert contract.verify_asset(single["files"][2], asset(single["offset"] + 2))
    with pytest.raises(Problem):
        client.document(fake, task, "lecture")
    tampered = copy.deepcopy(info)
    tampered["files"][3]["name"] = "../note.md"
    with pytest.raises(Problem):
        contract.validate_manifest(SPEC, tampered)
    with pytest.raises(Problem):
        contract.validate_manifest(dict(SPEC, modes=["brief"]), info)


def test_paper_brief_keeps_its_own_schema_and_legacy_note_rules():
    assert not contract.valid_spec(
        {
            "kind": "brief",
            "id": "A1234567",
            "paper": {"item": {"item_key": "A1234567"}, "pdf": {}},
            "body": "test",
            "modes": ["brief"],
        }
    )
    with pytest.raises(Problem, match="INVALID_PC_NOTE"):
        delivery.prepare_video(
            {"remote": {"kind": "video", "id": KEY}},
            dict(id=KEY, title="test", files=[]),
            f"---\nsource_id: video:{KEY}\ntranscript: transcript.json\n---\n## 精听片段\nabc\n",
        )
