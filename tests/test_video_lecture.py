"""Offline lecture generation and recovery using synthetic frames and scripted replies."""

import json
from unittest.mock import Mock

import pytest
from PIL import Image

from hydrolitagent.literature.video_notes import bodies, frames, layout, modes


def client_for(*text, vision=()):
    client = Mock(spec=["ask", "ask_vision"])
    client.ask.side_effect = text
    client.ask_vision.side_effect = vision
    return client


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def shot(t, desc="示意图", usable=True):
    return {"t": t, "desc": desc, "usable": usable}


def prepare_frames(work, times):
    (work / "frames").mkdir()
    for t in times:
        Image.new("RGB", (8, 8), (t, 0, 0)).save(work / "frames" / f"f{t:04d}.jpg")


def material(n):
    sections = [{"title": f"话题{i}", "from": i, "to": i} for i in range(1, n + 1)]
    blocks = [{"start": 8 * i, "end": 8 * i + 7, "text": f"素材{i + 1}"} for i in range(n)]
    return sections, blocks


def test_lecture_generates_detailed_draft_and_reuses_it(tmp_path):
    _, blocks = material(3)
    blocks[-1].update(start=24, end=36)
    blocks[1]["end"] = 23
    meta = {"title": "示例课", "duration": 36, "chapters": [{"start": 0, "title": "原理"}]}
    for name, data in (("meta", meta), ("transcript", blocks), ("polished", blocks)):
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    (tmp_path / "images").mkdir()
    prepare_frames(tmp_path, range(2, 34, 4))
    sections = [
        {"title": "读图", "from": 1, "to": 2},
        {"title": "练习", "from": 3, "to": 3},
    ]
    shots = [
        shot(2, "散点图"),
        shot(6, "散点图"),
        shot(10, "折线图"),
        shot(14, "台标"),
        shot(18, "柱状图"),
        shot(22, "饼图"),
        shot(26, "人像", False),
        shot(30, "纯黑"),
    ]
    choices = [(1, 2), (1, 2), (1, 6), (2, 11), (1, 18), (2, 22), (2, 18)]
    client = client_for(
        json.dumps({"sections": sections}),
        "## 读图\n甲。\n\n乙。",
        "丙。",
        "口述甲。",
        "口述乙。",
        json.dumps({"items": [{"para": p, "t": t} for p, t in choices]}),
        vision=[json.dumps({"items": shots[:5]}), json.dumps({"items": shots[5:]})],
    )
    args = ("lecture", tmp_path, tmp_path / "mock.mp4", meta, blocks)
    draft = modes.generate(*args, client)
    assert draft.sections == sections
    assert draft.bodies == ["甲。\n\n乙。", "丙。"]
    assert draft.full == ["### 第 1 部分\n\n口述甲。", "### 第 2 部分\n\n口述乙。"]
    assert draft.clips == []
    assert draft.shots == shots
    assert draft.layout == [
        {
            "section": 1,
            "items": [
                {"para": 1, "t": 2, "desc": "散点图"},
                {"para": 2, "t": 10, "desc": "折线图"},
                {"para": 2, "t": 22, "desc": "饼图"},
            ],
        },
        {"section": 2, "items": []},
    ]
    prompts = [call.args[0] for call in client.ask.call_args_list]
    assert "原理" in prompts[0]
    assert "素材1" in prompts[1] and "素材2" in prompts[1] and "素材3" not in prompts[1]
    assert "素材3" in prompts[2] and "素材2" not in prompts[2]
    style = bodies.load_style()
    assert style["body"] in prompts[1] and style["spoken"] in prompts[3]
    assert "台标" not in prompts[5] and "人像" not in prompts[5]
    assert [
        [p["text"] for p in call.args[0][:-1:2]] for call in client.ask_vision.call_args_list
    ] == [[f"第 {t} 秒：" for t in times] for times in ([2, 6, 10, 14, 18], [22, 26, 30])]
    assert read(tmp_path / "outline.json") == {"sections": sections}
    for name in ("bodies", "full", "shots", "layout"):
        assert read(tmp_path / f"{name}.json") == getattr(draft, name)
    assert modes.generate(*args, client_for()) == draft


def test_short_lecture_persists_empty_shots_without_calling_vision_or_layout(tmp_path):
    sections, blocks = material(1)
    blocks[0]["end"] = 4
    client = client_for(json.dumps({"sections": sections}), "正文", "### 口述\n\n讲解")
    draft = modes.generate(
        "lecture",
        tmp_path,
        tmp_path / "mock.mp4",
        {"title": "短课", "duration": 4},
        blocks,
        client,
    )
    assert draft.shots == read(tmp_path / "shots.json") == []
    assert draft.layout == read(tmp_path / "layout.json") == [{"section": 1, "items": []}]
    client.ask_vision.assert_not_called()


def test_empty_lecture_does_not_call_the_model(tmp_path):
    client = client_for()
    with pytest.raises(ValueError):
        modes.generate("lecture", tmp_path, tmp_path / "mock.mp4", {"duration": 4}, [], client)
    assert not client.mock_calls


def test_bodies_resume_each_section_then_each_spoken_group(tmp_path):
    sections, blocks = material(5)
    args = (tmp_path, sections, blocks, {"title": "示例课"})
    written = ["一", "二", "三", "四", "五"]
    with pytest.raises(RuntimeError, match="body"):
        bodies.ensure_bodies(*args, client_for("一", RuntimeError("body")))
    assert read(tmp_path / "bodies.json") == ["一"]
    assert not (tmp_path / "full.json").exists()
    # A hard link keeps the prior checkpoint visible only if updates replace the file.
    previous = tmp_path / "previous"
    previous.hardlink_to(tmp_path / "bodies.json")
    client = client_for(*written[1:], "甲", RuntimeError("spoken"))
    with pytest.raises(RuntimeError, match="spoken"):
        bodies.ensure_bodies(*args, client)
    assert read(previous) == ["一"]
    assert read(tmp_path / "bodies.json") == written
    assert read(tmp_path / "full.json") == ["### 第 1 部分\n\n甲"]
    first_group = tmp_path / "first_group"
    first_group.hardlink_to(tmp_path / "full.json")
    retry = client_for("乙", "丙")
    result = bodies.ensure_bodies(*args, retry)
    assert result == (
        written,
        ["### 第 1 部分\n\n甲", "### 第 2 部分\n\n乙", "### 第 3 部分\n\n丙"],
    )
    assert read(first_group) == result[1][:1]
    second, third = [call.args[0] for call in retry.ask.call_args_list]
    assert "《话题3》" in second and "《话题4》" in second and "《话题2》" not in second
    assert "《话题5》" in third and "《话题4》" not in third


def test_failed_checkpoint_write_preserves_prior_json(tmp_path):
    path = tmp_path / "bodies.json"
    path.write_text('["ok"]', encoding="utf-8")
    # Invalid UTF-8 simulates a failure after the encoder has begun writing.
    with pytest.raises(UnicodeEncodeError):
        bodies.ensure_bodies(tmp_path, *material(2), {"title": "示例课"}, client_for("\ud800"))
    assert read(path) == ["ok"]
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("invalid", [["多余", "一节"], [""], {"body": "正文"}])
def test_bad_body_checkpoint_stops_before_new_calls(tmp_path, invalid):
    path = tmp_path / "bodies.json"
    path.write_text(json.dumps(invalid), encoding="utf-8")
    client = client_for()
    with pytest.raises(ValueError, match="bodies.json"):
        bodies.ensure_bodies(tmp_path, *material(1), {"title": "示例课"}, client)
    assert read(path) == invalid
    client.ask.assert_not_called()


@pytest.mark.parametrize(
    "body, full, failed", [("  ", "口述", "bodies"), ("正文", " ", "full")]
)
def test_empty_model_text_is_not_checkpointed(tmp_path, body, full, failed):
    with pytest.raises(ValueError):
        bodies.ensure_bodies(
            tmp_path, *material(1), {"title": "示例课"}, client_for(body, full)
        )
    assert not (tmp_path / f"{failed}.json").exists()


def test_layout_resumes_after_sections_with_and_without_candidates(tmp_path):
    sections, blocks = material(3)
    shots = [shot(2), shot(10, "标题画面"), shot(18, "曲线")]
    args = (tmp_path, sections, ["甲", "乙", "丙"], blocks, shots)
    client = client_for('{"items":[{"para":1,"t":2}]}', RuntimeError("layout"))
    with pytest.raises(RuntimeError, match="layout"):
        layout.ensure_layout(*args, client)
    prefix = [
        {"section": 1, "items": [{"para": 1, "t": 2, "desc": "示意图"}]},
        {"section": 2, "items": []},
    ]
    assert read(tmp_path / "layout.json") == prefix
    previous = tmp_path / "previous"
    previous.hardlink_to(tmp_path / "layout.json")
    retry = client_for('{"items":[]}')
    assert layout.ensure_layout(*args, retry) == prefix + [{"section": 3, "items": []}]
    assert read(previous) == prefix
    assert "曲线" in retry.ask.call_args.args[0]


@pytest.mark.parametrize("bad", ["bad json", "{}", '{"items":{}}', '{"items":[{}]}'])
def test_layout_invalid_reply_does_not_count_as_no_images(tmp_path, bad):
    sections, blocks = material(1)
    with pytest.raises(ValueError):
        layout.ensure_layout(tmp_path, sections, ["甲"], blocks, [shot(2)], client_for(bad))
    assert not (tmp_path / "layout.json").exists()


def test_layout_rejects_noncontiguous_checkpoint_without_overwriting_it(tmp_path):
    path = tmp_path / "layout.json"
    invalid = [{"section": 2, "items": []}]
    path.write_text(json.dumps(invalid), encoding="utf-8")
    sections, blocks = material(2)
    with pytest.raises(ValueError):
        layout.ensure_layout(tmp_path, sections, ["甲", "乙"], blocks, [], client_for())
    assert read(path) == invalid


def test_arrange_preserves_standalone_api_and_fenced_json():
    sections, blocks = material(1)
    client = client_for('```json\n{"items":[{"para":1,"t":2}]}\n```')
    assert layout.arrange(client, sections, ["甲"], blocks, [shot(2)]) == [
        {"section": 1, "items": [{"para": 1, "t": 2, "desc": "示意图"}]}
    ]


@pytest.mark.parametrize(
    "bad",
    [
        RuntimeError("vision"),
        "bad json",
        '{"items":[]}',
        json.dumps([shot(22)]),
        json.dumps([shot(22), shot(22)]),
        json.dumps([shot(22), shot(28)]),
        json.dumps([shot(22), None]),
        json.dumps([shot(22), shot("unknown")]),
        json.dumps([shot(22), shot(26, usable="false")]),
        json.dumps([shot(22), {"t": 26, "usable": True}]),
        json.dumps([shot(22), {"t": 26, "usable": True, "desc": " "}]),
    ],
)
def test_vision_keeps_only_complete_batches_and_retries_the_failed_one(tmp_path, bad):
    times = [2, 6, 10, 14, 18, 22, 26]
    prepare_frames(tmp_path, times)
    args = (tmp_path, tmp_path / "mock.mp4", {"duration": 30})
    shots = [shot(t) for t in times]
    client = client_for(vision=[json.dumps({"items": shots[:5]}), bad])
    with pytest.raises(RuntimeError if isinstance(bad, RuntimeError) else ValueError):
        frames.ensure_shots(*args, client)
    assert read(tmp_path / "shots.json") == shots[:5]
    previous = tmp_path / "previous"
    previous.hardlink_to(tmp_path / "shots.json")
    retry = client_for(vision=[json.dumps(shots[5:][::-1])])
    assert frames.ensure_shots(*args, retry) == shots
    assert read(previous) == shots[:5]
    assert read(tmp_path / "shots.json") == shots
    assert len(retry.ask_vision.call_args.args[0]) == 5


def test_custom_step_and_legacy_frame_migration(tmp_path):
    prepare_frames(tmp_path, [2, 12, 22])
    (tmp_path / "frames/f0002.jpg").rename(tmp_path / "frames/s1_0002.jpg")
    (tmp_path / "shots.json").write_text(
        json.dumps([dict(shot(2), section=1)]), encoding="utf-8"
    )
    client = client_for(vision=[json.dumps([shot(12), shot(22)])])
    shots = frames.ensure_shots(
        tmp_path, tmp_path / "mock.mp4", {"duration": 30}, client, step=10
    )
    assert (tmp_path / "frames/f0002.jpg").is_file()
    assert shots == [shot(2), shot(12), shot(22)]


def test_nearby_cached_caption_is_persisted_even_without_a_new_batch(tmp_path):
    prepare_frames(tmp_path, [3])
    (tmp_path / "shots.json").write_text(json.dumps([shot(3)]), encoding="utf-8")
    client = client_for()
    shots = frames.ensure_shots(tmp_path, tmp_path / "mock.mp4", {"duration": 8}, client)
    assert shots == read(tmp_path / "shots.json") == [shot(2), shot(3)]
    assert (tmp_path / "frames/f0002.jpg").is_file()
    client.ask_vision.assert_not_called()
