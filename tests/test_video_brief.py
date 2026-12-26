"""Offline brief notes with synthetic transcripts, frame files and model replies."""

import json

import pytest
from PIL import Image

from hydrolitagent.literature.video_notes import assemble, brief, frames, modes, online


class Client:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.prompts = []
        self.pictures = []

    def ask(self, prompt, max_tokens, temperature, json_mode=False):
        assert json_mode
        self.prompts.append(prompt)
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer, ensure_ascii=False)

    def ask_vision(self, parts, *, max_tokens):
        pictures = [p["image_url"]["url"] for p in parts if p["type"] == "image_url"]
        assert len(pictures) == 1 and pictures[0].startswith("data:image/jpeg;base64,")
        self.pictures.extend(pictures)
        return self.ask(parts, max_tokens, 0, True)


def material(work, duration, count):
    for folder in ("frames", "images"):
        (work / folder).mkdir()
    meta = {
        "duration": duration,
        "id": "local-example",
        "source": "file",
        "title": "雨后河道观测",
        "chapters": [],
    }
    blocks = [
        {
            "start": i * duration / count,
            "end": (i + 1) * duration / count,
            "text": f"观测点{i + 1}。"
            + "降雨结束后，水位仍然在上升。" * (100 if duration >= 1200 else 2),
        }
        for i in range(count)
    ]
    for stem, data in (("meta", meta), ("transcript", blocks), ("polished", blocks)):
        (work / f"{stem}.json").write_text(json.dumps(data), encoding="utf-8")
    return meta, blocks


def plan(count=1, starts=(2, 22, 42), length=10):
    return {
        "summary": "雨停与洪峰之间存在时差。",
        "sections": [
            {"from": i, "to": i, "title": f"测站{i}的水位为何滞后"} for i in range(1, count + 1)
        ],
        "clips": [
            {"start": s, "end": s + length, "title": f"回看测站{i}的过程线"}
            for i, s in enumerate(starts, 1)
        ],
    }


def paragraph(i, repeat=1):
    return {
        "block": i,
        "text": f"测站{i}的记录表明，" + "水位在降雨结束后仍继续升高。" * repeat,
        "quote": "降雨结束后，水位仍然在上升。",
    }


def body(i=1, repeat=1):
    return {"paragraphs": [paragraph(i, repeat)]}


def picture(t, usable=True):
    return {"items": [{"t": t, "desc": f"测站在第{t}秒的水位曲线", "usable": usable}]}


def jpeg(path):
    image = Image.new("RGB", (32, 32), "white")
    image.paste("blue", (0, 0, 16, 16))
    image.save(path)
    return path


def generate(work, meta, blocks, client):
    return modes.generate("brief", work, work / "synthetic.mp4", meta, blocks, client)


def read(work, stem):
    return json.loads((work / f"{stem}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", ["BV" + "0" * 10, "youtube-" + "_" * 11])
def test_long_chapters_topics_and_linked_paragraphs(tmp_path, key):
    meta, blocks = material(tmp_path, 3600, 6)
    meta.pop("source")
    meta.update(
        id=key,
        webpage_url="https://untrusted.invalid",
        chapters=[{"start": t, "title": f"原片章节{t}"} for t in (0, 1198, 2400)],
    )
    outline = plan(6, (120, 1330, 2520), 240)
    times = (240, 1450, 2640)
    for t in times:
        jpeg(frames.frame_paths(tmp_path, t))
    client = Client(outline, *(body(i, 27) for i in range(1, 7)), *map(picture, times))
    draft = generate(tmp_path, meta, blocks, client)
    assert "原片章节1198" in client.prompts[0] and "观测点6" in client.prompts[0]
    assert draft.sections == outline["sections"] and draft.clips == outline["clips"]
    assert "回看测站1的过程线" in client.prompts[1]
    assert "回看测站1的过程线" not in client.prompts[2]
    assert "摘要" in draft.bodies[0] and outline["summary"] in draft.bodies[0]
    assert sum(map(len, draft.bodies)) >= 2000
    for i, text in enumerate(draft.bodies):
        assert online.watch_url(key, i * 600) in text
        assert "原话" in text and "提炼" in text and "降雨结束后，水位仍然在上升。" in text
        assert "##" not in text and "![[" not in text and "untrusted" not in text
    assert len(client.pictures) == 3
    assert [s["t"] for s in draft.shots] == list(times)
    assert [row["section"] for row in draft.layout if row["items"]] == [1, 3, 5]
    markdown, images = assemble.build_markdown(
        meta, draft.sections, draft.bodies, draft.layout, tmp_path
    )
    assert images == 3 and "全文整理" not in markdown
    assert read(tmp_path, "outline") == {"sections": draft.sections}
    assert read(tmp_path, "full") == draft.full == []
    for name in ("bodies", "clips", "shots", "layout"):
        assert read(tmp_path, name) == getattr(draft, name)
    assert generate(tmp_path, meta, blocks, Client()) == draft


def test_short_local_topics_place_shots_after_their_paragraphs(tmp_path):
    meta, blocks = material(tmp_path, 60, 3)
    outline = plan()
    outline["sections"][0]["to"] = 3
    for t in (7, 27, 47):
        jpeg(frames.frame_paths(tmp_path, t))
    client = Client(
        outline,
        {"paragraphs": [paragraph(i) for i in (1, 2, 3)]},
        picture(7),
        picture(27, False),
        picture(47),
    )
    draft = generate(tmp_path, meta, blocks, client)
    text = draft.bodies[0]
    assert all(stamp in text for stamp in ("00:00", "00:20", "00:40"))
    assert "](" not in text and "http" not in text
    assert [(item["t"], item["para"]) for item in draft.layout[0]["items"]] == [(7, 2), (47, 4)]
    assert sum(c["end"] - c["start"] for c in draft.clips) == 30


def test_subsecond_video_has_a_single_bounded_clip_and_real_frame(tmp_path):
    meta, blocks = material(tmp_path, 0.8, 1)
    jpeg(frames.frame_paths(tmp_path, 0))
    outline = plan(1, (0,), 0.8)
    draft = generate(tmp_path, meta, blocks, Client(outline, body(), picture(0)))
    assert draft.clips == outline["clips"]
    assert draft.layout[0]["items"][0]["t"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"start": -1},
        {"start": True},
        {"start": "2"},
        {"end": 2},
        {"end": 61},
        {"end": float("nan")},
        {"end": float("inf")},
        {"title": " "},
        {"title": "<a href='//bad.invalid'>转到</a>"},
        {"title": "![替换](other)"},
    ],
)
def test_invalid_clip_is_never_cached_or_sent_to_vision(tmp_path, bad):
    meta, blocks = material(tmp_path, 60, 1)
    outline = plan()
    outline["clips"][0].update(bad)
    client = Client(outline)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, client)
    assert not client.pictures and not (tmp_path / "clips.json").exists()


@pytest.mark.parametrize(
    "starts,length",
    [
        ((1, 100, 600), 240),
        ((600, 1, 1000), 240),
        ((1, 600), 300),
        ((0, 600, 1200, 1800, 2400, 3000), 120),
        ((10, 700, 1300), 199),
        ((10, 700, 1300), 301),
    ],
)
def test_long_highlights_require_three_to_five_ordered_nonoverlapping_clips(
    tmp_path, starts, length
):
    meta, blocks = material(tmp_path, 3600, 6)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(plan(6, starts, length)))


@pytest.mark.parametrize(
    "bad", [None, [], "not json", {"summary": "无章节"}, {"sections": [None]}]
)
def test_malformed_plan_fails_explicitly(tmp_path, bad):
    meta, blocks = material(tmp_path, 60, 1)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(bad))


@pytest.mark.parametrize(
    "change",
    [
        {"from": True},
        {"from": 2},
        {"to": 0},
        {"to": 3},
        {"title": ""},
        {"title": "冒充标题\n## 新章节"},
        {"title": "[[其他笔记]]"},
    ],
)
def test_invalid_topic_outline_is_not_silently_repaired(tmp_path, change):
    meta, blocks = material(tmp_path, 60, 2)
    outline = plan(2)
    outline["sections"][0].update(change)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(outline))


def test_aligned_chapter_boundaries_are_required(tmp_path):
    meta, blocks = material(tmp_path, 60, 2)
    meta["chapters"] = [{"start": 0, "title": "观察"}, {"start": 30, "title": "解释"}]
    outline = plan()
    outline["sections"][0]["to"] = 2
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(outline))


@pytest.mark.parametrize(
    "bad",
    [
        {"block": 0},
        {"block": 2},
        {"block": 1.0},
        {"quote": "凭空编造的引语"},
        {"text": "  "},
        {"text": "https://bad.invalid"},
        {"text": "[说明](other)"},
        {"text": "<script>跳转</script>"},
        {"text": "![[images/other.jpg]]"},
    ],
)
def test_untrusted_body_cannot_invent_links_quotes_or_timestamps(tmp_path, bad):
    meta, blocks = material(tmp_path, 60, 1)
    response = body()
    response["paragraphs"][0].update(bad)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(plan(), response))
    assert not (tmp_path / "bodies.json").exists()


@pytest.mark.parametrize(
    "summary",
    [
        "联系 mailto:info@example.invalid",
        "文字{: onclick='click()'}",
        "标题\u2028错误换行",
        "跳转 obsidian:open?vault=bad",
    ],
)
def test_summary_rejects_active_content(tmp_path, summary):
    meta, blocks = material(tmp_path, 60, 1)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(dict(plan(), summary=summary)))
    assert not (tmp_path / "outline.json").exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"items": []},
        {"items": [None]},
        picture(8),
        picture(7, "false"),
        {"items": [{"t": 7, "desc": "![图](other)", "usable": True}]},
    ],
)
def test_vision_must_describe_the_actual_frame(tmp_path, bad):
    meta, blocks = material(tmp_path, 60, 1)
    jpeg(frames.frame_paths(tmp_path, 7))
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(plan(), body(), bad))
    assert not (tmp_path / "layout.json").exists()


def test_resume_partial_writing_then_vision_without_hiding_provider_failure(tmp_path):
    meta, blocks = material(tmp_path, 60, 2)
    for t in (7, 27, 47):
        jpeg(frames.frame_paths(tmp_path, t))
    with pytest.raises(RuntimeError, match="writing failed"):
        generate(
            tmp_path, meta, blocks, Client(plan(2), body(), RuntimeError("writing failed"))
        )
    assert read(tmp_path, "outline")["sections"] == plan(2)["sections"]
    with pytest.raises(RuntimeError, match="vision failed"):
        generate(
            tmp_path, meta, blocks, Client(body(2), picture(7), RuntimeError("vision failed"))
        )
    assert len(read(tmp_path, "bodies")) == 2
    assert read(tmp_path, "shots") == picture(7)["items"]
    draft = generate(tmp_path, meta, blocks, Client(picture(27), picture(47)))
    assert len(draft.shots) == 3
    assert generate(tmp_path, meta, blocks, Client()) == draft


@pytest.mark.parametrize("location", ["sections", "clips", "paragraphs"])
def test_extra_fields_cannot_inject_links_into_checkpoints(tmp_path, location):
    meta, blocks = material(tmp_path, 60, 1)
    outline, response = plan(), body()
    for t in (7, 27, 47):
        jpeg(frames.frame_paths(tmp_path, t))
    data = response if location == "paragraphs" else outline
    data[location][0]["url"] = "https://untrusted.invalid"
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client(outline, response))
    assert all(
        "untrusted" not in p.read_text(encoding="utf-8") for p in tmp_path.glob("*.json")
    )


@pytest.mark.parametrize(
    "start,end",
    [
        (-1, 10),
        (20, 10),
        (60, 61),
        (True, 10),
        (0, float("nan")),
        (float("inf"), 10),
    ],
)
def test_invalid_transcript_time_fails_before_a_model_call(tmp_path, start, end):
    meta, blocks = material(tmp_path, 60, 1)
    blocks[0].update(start=start, end=end)
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client())


def test_second_topic_frame_does_not_follow_previous_topic_if_anchor_is_late(tmp_path):
    meta, blocks = material(tmp_path, 60, 4)
    meta.pop("source")  # Local fingerprint alone is sufficient.
    outline = plan(2, (1, 29, 46))
    outline["sections"][0]["to"] = 2
    outline["sections"][1].update({"from": 3, "to": 4})
    times = (6, 34, 51)
    for t in times:
        jpeg(frames.frame_paths(tmp_path, t))
    client = Client(outline, body(1), body(4), *map(picture, times))
    draft = generate(tmp_path, meta, blocks, client)
    assert [i["t"] for i in draft.layout[1]["items"]] == [34, 51]
    assert "00:45" in draft.bodies[1]


def test_long_talk_rejects_token_clips_and_collapsed_notes(tmp_path):
    meta, blocks = material(tmp_path, 3600, 6)
    outline = plan(6, (0, 1000, 2000), 240)
    outline["clips"][0]["end"] = 1
    outline["clips"][1]["end"] = 1400
    with pytest.raises(ValueError, match="片段"):
        generate(tmp_path, meta, blocks, Client(outline))


def test_long_talk_needs_more_than_one_sentence_per_topic(tmp_path):
    meta, blocks = material(tmp_path, 3600, 6)
    with pytest.raises(ValueError, match="字"):
        generate(tmp_path, meta, blocks, Client(plan(6, (0, 1000, 2000), 240), body(1)))


def test_extract_only_highlights_and_resume_damaged_jpeg(tmp_path):
    material(tmp_path, 60, 1)
    clips = plan()["clips"]
    calls = []

    def extract(video, t, path):
        assert path == tmp_path / "frames" / f"f{t:04d}.jpg"
        calls.append(t)
        return jpeg(path)

    video = tmp_path / "synthetic.mp4"
    client = Client(*map(picture, (7, 27, 47)))
    shots = brief._pictures(tmp_path, video, clips, client, print, extract=extract)
    assert calls == [7, 27, 47]
    frames.frame_paths(tmp_path, 27).write_bytes(b"truncated")
    client = Client(picture(27))
    assert brief._pictures(tmp_path, video, clips, client, print, extract=extract) == shots
    assert calls == [7, 27, 47, 27] and len(client.pictures) == 1


def test_no_usable_midpoints_try_only_bounded_alternate_frames(tmp_path):
    material(tmp_path, 60, 1)
    calls = []

    def extract(video, t, path):
        calls.append(t)
        return jpeg(path)

    clips = plan()["clips"]
    client = Client(*(picture(t, False) for t in (7, 27, 47)), picture(5))
    shots = brief._pictures(
        tmp_path, tmp_path / "synthetic.mp4", clips, client, print, extract=extract
    )
    assert calls == [7, 27, 47, 5]
    assert any(s["usable"] for s in shots)
    assert all(any(c["start"] <= t < c["end"] for c in clips) for t in calls)


def test_no_fake_illustration_when_all_images_are_unusable(tmp_path):
    meta, blocks = material(tmp_path, 60, 1)
    times = (7, 27, 47, 5, 25)
    for t in times:
        jpeg(frames.frame_paths(tmp_path, t))
    client = Client(plan(), body(), *(picture(t, False) for t in times))
    with pytest.raises(ValueError, match="代表画面"):
        generate(tmp_path, meta, blocks, client)
    assert len(client.pictures) == 5
    assert not (tmp_path / "layout.json").exists()


def test_missing_exports_rebuilt_without_model_or_vision_calls(tmp_path):
    meta, blocks = material(tmp_path, 60, 1)
    for t in (7, 27, 47):
        jpeg(frames.frame_paths(tmp_path, t))
    client = Client(plan(), body(), *map(picture, (7, 27, 47)))
    draft = generate(tmp_path, meta, blocks, client)
    for name in ("outline", "clips", "layout", "full"):
        (tmp_path / f"{name}.json").unlink()
    (tmp_path / "bodies.json").write_text('["[bad](other)"]', encoding="utf-8")
    assert generate(tmp_path, meta, blocks, Client()) == draft
    assert read(tmp_path, "outline") == {"sections": draft.sections}
    assert read(tmp_path, "bodies") == draft.bodies
    assert read(tmp_path, "clips") == draft.clips
    assert read(tmp_path, "layout") == draft.layout
    assert read(tmp_path, "full") == []


def test_resume_after_failed_recaption_does_not_reuse_stale_caption(tmp_path):
    material(tmp_path, 60, 1)
    clips, video = plan()["clips"], tmp_path / "synthetic.mp4"

    def extract(video, t, path):
        return jpeg(path)

    client = Client(*map(picture, (7, 27, 47)))
    brief._pictures(tmp_path, video, clips, client, print, extract=extract)
    frames.frame_paths(tmp_path, 7).write_bytes(b"")
    with pytest.raises(RuntimeError, match="stopped"):
        brief._pictures(
            tmp_path, video, clips, Client(RuntimeError("stopped")), print, extract=extract
        )
    client = Client(picture(7, False))
    shots = brief._pictures(tmp_path, video, clips, client, print, extract=extract)
    assert len(client.pictures) == 1 and shots[0]["usable"] is False


def test_no_arbitrary_clip_titles_or_urls_from_unreviewed_cache(tmp_path):
    meta, blocks = material(tmp_path, 60, 1)
    with pytest.raises(RuntimeError, match="stopped"):
        generate(tmp_path, meta, blocks, Client(plan(), RuntimeError("stopped")))
    state = read(tmp_path, "brief")
    state["summary"] = "![图](untrusted)"
    (tmp_path / "brief.json").write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(ValueError):
        generate(tmp_path, meta, blocks, Client())


@pytest.mark.parametrize("length", [120, 180])
def test_five_clips_at_exact_long_budget_limits_and_end_of_video(tmp_path, length):
    meta, blocks = material(tmp_path, 1800, 3)
    starts = (0, 360, 720, 1080, 1800 - length)
    outline = plan(3, starts, length)
    times = [s + length // 2 for s in starts]
    for t in times:
        jpeg(frames.frame_paths(tmp_path, t))
    client = Client(outline, *(body(i, 40) for i in range(1, 4)), *map(picture, times))
    draft = generate(tmp_path, meta, blocks, client)
    assert len(client.pictures) == 5
    assert sum(len(row["items"]) for row in draft.layout) == 5
    assert draft.clips[-1]["end"] == meta["duration"]


def test_a_repeated_or_intro_frame_does_not_get_inserted_twice(tmp_path):
    meta, blocks = material(tmp_path, 60, 1)
    captions = []
    for t, desc in [(7, "片头"), (27, "流量曲线"), (47, "流量曲线")]:
        jpeg(frames.frame_paths(tmp_path, t))
        captions.append({"items": [{"t": t, "desc": desc, "usable": True}]})
    response = {"paragraphs": [{"block": 1, "text": "流量随时间变化。"}]}
    draft = generate(tmp_path, meta, blocks, Client(plan(), response, *captions))
    assert "原话" not in draft.bodies[0]
    assert draft.layout[0]["items"] == [{"t": 27, "desc": "流量曲线", "para": 2}]


def test_empty_frame_cannot_become_an_illustration(tmp_path):
    material(tmp_path, 60, 1)
    client = Client()

    def empty(video, second, path):
        path.touch()

    with pytest.raises(OSError):
        brief._pictures(
            tmp_path, tmp_path / "synthetic.mp4", plan()["clips"], client, print, extract=empty
        )
    assert not client.pictures and not (tmp_path / "shots.json").exists()


@pytest.mark.parametrize("record", [[None], [{}], {"bad": "shape"}])
def test_broken_caption_cache_raises_a_clear_error(tmp_path, record):
    material(tmp_path, 60, 1)
    (tmp_path / "shots.json").write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError, match="图注"):
        brief._pictures(
            tmp_path,
            tmp_path / "synthetic.mp4",
            plan()["clips"],
            Client(),
            print,
            extract=lambda *args: pytest.fail("Unexpected extraction"),
        )
