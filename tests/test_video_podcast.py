"""Offline podcast contract tests. All transcripts, clients and images are synthetic."""

import json
import re
from io import BytesIO

import pytest
from PIL import Image

from hydrolitagent.literature.video_notes import (
    assemble,
    bodies,
    frames,
    modes,
    outline,
    podcast,
)


def blocks_for(count, duration):
    step = duration / count
    return [
        {"start": i * step, "end": (i + 1) * step, "text": f"问答素材{i + 1}。"}
        for i in range(count)
    ]


def section(start, end, title="话题"):
    return {"from": start, "to": end, "title": title}


class Interview:
    def __init__(self, *plans):
        self.plans = iter(plans)
        self.outlines = []
        self.body_prompts = []
        self.spoken_prompts = []
        self.style = bodies.load_style()
        self.fail_on = None
        self.usage = []
        self.seen = []
        self.descriptions = {}

    def ask(self, prompt, *, max_tokens, temperature, json_mode=False):
        if self.style["body"] in prompt:
            self.body_prompts.append(prompt)
            i = len(self.body_prompts)
            if self.fail_on == ("body", i):
                raise RuntimeError("正文中断")
            return f"## 误加的标题\n\n提问者问了什么？\n\n回答标记{i}。"
        if self.style["spoken"] in prompt:
            self.spoken_prompts.append(prompt)
            i = len(self.spoken_prompts)
            if self.fail_on == ("spoken", i):
                raise RuntimeError("口语稿中断")
            return f"口语标记{i}。"
        assert json_mode and max_tokens == 4096
        self.outlines.append(prompt)
        result = next(self.plans)
        if isinstance(result, Exception):
            raise result
        if isinstance(result, str):
            return result
        return json.dumps({"sections": result})

    def ask_vision(self, parts, *, max_tokens):
        times = [int(t) for p in parts for t in re.findall(r"第 (\d+) 秒", p.get("text", ""))]
        images = [p["image_url"]["url"] for p in parts if p["type"] == "image_url"]
        assert times and len(images) == len(times)
        assert all(uri.startswith("data:image/jpeg;base64,") for uri in images)
        self.seen.extend(times)
        if self.fail_on == ("vision", times[0]):
            raise RuntimeError("看图中断")
        return json.dumps(
            {"items": [self.descriptions.get(t, shot(t, "嘉宾面对话筒")) for t in times]}
        )


def test_plan_retries_incomplete_ranges_and_uses_interview_context():
    blocks = blocks_for(4, 100)
    chapters = [{"start": 0, "title": "作者章节"}]
    valid = [section(1, 2, "如何提问"), section(3, 4, "如何追问")]
    client = Interview([section(1, 1), section(3, 4)], valid)
    assert podcast.plan(client, blocks, {"title": "合成对话", "chapters": chapters}) == valid
    first, retry = client.outlines
    for phrase in ["访谈", "话题", "问答", "作者章节", "合成对话", "[4]", blocks[-1]["text"]]:
        assert phrase in first
    assert "教学视频" not in first
    assert first != retry


def test_author_fallback_maps_chapters_to_distinct_blocks():
    blocks = blocks_for(6, 60)
    chapters = [
        {"start": 29.9, "title": "复盘"},
        {"start": 0, "title": "缘起"},
        {"start": 30, "title": "复盘"},
        {"start": 80, "title": "范围外"},
    ]
    client = Interview('{"sections":[', [section(1, 4), section(4, 6)])
    result = podcast.plan(client, blocks, {"title": "访谈", "chapters": chapters})
    assert result == [section(1, 3, "缘起"), section(4, 6, "复盘")]
    assert len(client.outlines) == 2


@pytest.mark.parametrize("count", [1, 3, 32])
def test_equal_split_fallback_never_creates_empty_ranges(count):
    blocks = blocks_for(count, 120)
    client = Interview([None], [section(0, count), section(1, count + 1)])
    result = podcast.plan(client, blocks, {"title": "访谈", "chapters": []})
    assert len(client.outlines) == 2
    assert len(result) == min(count, outline.FALLBACK_SECTIONS)
    assert outline.covers_all(result, count)
    assert all(s["title"].strip() and 1 <= s["from"] <= s["to"] <= count for s in result)


def test_empty_title_uses_chapter_and_client_failure_propagates():
    blocks = blocks_for(2, 100)
    meta = {"title": "访谈", "chapters": [{"start": 0, "title": "作者标题"}]}
    client = Interview([section(1, 2, " ")])
    assert podcast.plan(client, blocks, meta) == [section(1, 2, "作者标题")]
    with pytest.raises(RuntimeError, match="模拟中断"):
        podcast.plan(Interview(RuntimeError("模拟中断")), blocks, meta)


@pytest.mark.parametrize("bad", [True, 1.8])
def test_invalid_block_numbers_cannot_be_coerced_into_a_valid_plan(bad):
    valid = [section(1, 2, "追问")]
    client = Interview([section(bad, 2)], valid)
    assert podcast.plan(client, blocks_for(2, 10), {"title": "访谈"}) == valid
    assert len(client.outlines) == 2


def test_unnamed_chapters_and_missing_titles_use_source_text():
    meta = {"title": "访谈", "chapters": [{"start": 0, "title": ""}]}
    blocks = blocks_for(1, 30)
    blocks[0]["text"] = "如何记录 3.5 毫米的降雨？另一句。"
    client = Interview([section(1, 1, None)])
    assert podcast.plan(client, blocks, meta) == [section(1, 1, "如何记录 3.5 毫米的降雨？")]


def read(work, name):
    return json.loads((work / f"{name}.json").read_text(encoding="utf-8"))


def long_blocks(count=221, width=320):
    blocks = blocks_for(count, count * 60)
    for i, block in enumerate(blocks, 1):
        prefix = f"观测站【{i:03}】的读数如何变化？"
        block["text"] = prefix + "雨" * (width - len(prefix))
    return blocks


class WindowInterview(Interview):
    """The former whole-transcript prompt gets a perfectly contiguous but drifting plan."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.interrupt = None

    def ask(self, prompt, *, max_tokens, temperature, json_mode=False):
        if not json_mode:
            return super().ask(prompt, max_tokens=max_tokens, temperature=temperature)
        assert max_tokens == 4096
        self.outlines.append(prompt)
        rows = re.findall(r"^\[(\d+)\].*?｜观测站【(\d+)】", prompt, re.M)
        assert [int(n) for n, _ in rows] == list(range(1, len(rows) + 1))
        ids = [int(i) for _, i in rows]
        self.calls.append(ids)
        if len(self.calls) == self.interrupt:
            raise RuntimeError("规划中断")
        step = 2 if len(ids) > 18 else 4
        result = []
        for i in range(0, len(ids), step):
            observed = ids[i % 110] if len(ids) > 18 else ids[i]
            phrase = f"观测站【{observed:03}】"
            result.append(
                {**section(i + 1, min(i + step, len(ids)), phrase), "evidence": phrase}
            )
        return json.dumps({"sections": result})


def test_long_plan_cannot_drift_into_earlier_topics_with_valid_ranges():
    blocks = long_blocks()
    chapters = [
        {"start": 60 * 97 + 1, "title": "作者后章"},
        {"start": 0, "title": "作者前章"},
        {"start": 60 * 97 - 1, "title": "重合章节"},
    ]
    client = WindowInterview()
    result = podcast.plan(client, blocks, {"title": "访谈", "chapters": chapters})
    assert outline.covers_all(result, len(blocks))
    assert all(s["title"] in blocks[s["from"] - 1]["text"] for s in result)
    assert all(set(s) == {"from", "to", "title"} for s in result)
    assert [i for ids in client.calls for i in ids] == list(range(1, 222))
    assert all(1 <= len(ids) <= 18 and not (ids[0] <= 97 < ids[-1]) for ids in client.calls)
    assert 98 in [s["from"] for s in result]
    for prompt, ids in zip(client.outlines, client.calls, strict=True):
        assert all(word in prompt for word in ["话题", "evidence", "原文", "标题", "2", "5"])
        assert [int(i) for i in re.findall(r"观测站【(\d+)】", prompt)] == ids


def test_window_character_limit_and_short_input_boundary():
    short = long_blocks(8, 1000)
    client = Interview([section(1, 8, "完整对话")])
    assert podcast.plan(client, short, {"title": "对话"}) == [section(1, 8, "完整对话")]
    blocks = long_blocks(24, 1000)
    windows = WindowInterview()
    podcast.plan(windows, blocks, {"title": "访谈"})
    assert [i for ids in windows.calls for i in ids] == list(range(1, 25))
    assert all(len(ids) * 1000 <= 6000 for ids in windows.calls)


def test_window_rejects_another_sections_evidence_and_falls_back_locally():
    blocks = long_blocks(12, 800)
    chapters = [{"start": 360, "title": "后章"}]

    def anchored(a, b, i):
        phrase = f"观测站【{i:03}】"
        return {**section(a, b, phrase), "evidence": phrase}

    swapped = [anchored(1, 3, 5), anchored(4, 6, 1)]
    corrected = [anchored(1, 3, 1), anchored(4, 6, 4)]
    client = Interview(swapped, corrected, corrected, corrected)
    result = podcast.plan(client, blocks, {"title": "访谈", "chapters": chapters})
    assert len(client.outlines) == 4
    assert [s["title"] for s in result[:2]] == ["观测站【001】", "观测站【004】"]
    assert outline.covers_all(result, 12)
    assert all(s["title"] in blocks[s["from"] - 1]["text"] for s in result[2:])
    assert result[2]["from"] == 7


def test_verified_quote_can_repair_a_drifting_title_without_rebilling():
    blocks = long_blocks(12, 800)
    chapters = [{"start": 360, "title": "后章"}]
    first = [section(1, 3, "观测站【001】"), section(4, 6, "观测站【004】")]
    later = [
        {**section(1, 3, "观测站【001】"), "evidence": "观测站【007】的读数如何变化"},
        {**section(4, 6, "访谈中的其他故事"), "evidence": "观测站【010】的读数如何变化"},
    ]
    client = Interview(first, later)
    result = podcast.plan(client, blocks, {"title": "访谈", "chapters": chapters})
    assert [s["title"] for s in result] == [
        "观测站【001】",
        "观测站【004】",
        later[0]["evidence"],
        later[1]["evidence"],
    ]
    assert len(client.outlines) == 2


def test_local_headings_skip_interjections_and_keep_a_complete_question():
    blocks = [
        {
            "start": 1,
            "end": 10,
            "text": "嗯，对。明白。预测结果为什么会偏高？因为输入时间错了。",
        }
    ]
    (item,) = podcast._local_sections(blocks)
    assert item["title"] == item["evidence"] == "预测结果为什么会偏高？"


def test_interview_without_speaker_labels_requests_neutral_attribution(tmp_path):
    client = Interview()
    podcast.ensure_bodies(
        tmp_path, [section(1, 1, "方法")], blocks_for(1, 42), {"title": "讨论"}, client
    )
    for prompt in client.body_prompts + client.spoken_prompts:
        assert "说话人标注" in prompt
        assert "中性转述" in prompt
        assert "口误" in prompt


def test_one_bad_quote_does_not_throw_away_all_the_other_topics():
    blocks = [
        {"text": "对。我们分析了输入数据的缺口。"},
        {"text": "完整率决定能否沿用旧表。"},
        {"text": "降水每小时更新。"},
        {"text": "嗯。怎样保留逐时记录？"},
    ]
    rows = [
        {**section(1, 3, "输入数据的缺口"), "evidence": "输入数据的缺口"},
        {**section(4, 4, "另一个视频"), "evidence": "与这次对话无关"},
    ]
    for index, row in enumerate(blocks):
        row.update(start=index * 10, end=(index + 1) * 10)
    client = Interview(rows, rows)
    result = podcast._plan_window(client, blocks, lambda _: None)
    assert [s["title"] for s in result] == ["输入数据的缺口", "怎样保留逐时记录？"]
    assert [s["from"] for s in result] == [1, 4]
    assert len(client.outlines) == 2


def test_minor_caption_punctuation_keeps_original_evidence_without_a_second_call():
    blocks = [
        {"text": "先筛选样本，再计算误差。", "start": 0, "end": 4},
        {"text": "保留完整分布。", "start": 4, "end": 8},
    ]
    rows = [{**section(1, 2, "筛选样本和计算误差"), "evidence": "筛选样本再计算误差"}]
    client = Interview(rows)
    (item,) = podcast._plan_window(client, blocks, lambda _: None)
    assert item["evidence"] == "筛选样本，再计算误差"
    assert len(client.outlines) == 1


def test_oversize_block_and_missing_title_do_not_trigger_extra_requests():
    blocks = long_blocks(5, 600)
    blocks[0]["text"] += "长回答。" * 1700
    evidence = "观测站【002】的读数如何变化"
    client = Interview([{**section(1, 4, ""), "evidence": evidence}])
    result = podcast.plan(client, blocks, {"title": "访谈"})
    assert result == [
        section(1, 1, "观测站【001】的读数如何变化？"),
        section(2, 5, evidence),
    ]
    assert len(client.outlines) == 1
    assert "长回答" not in client.outlines[0]


def test_reversed_local_ranges_must_be_corrected_before_joining(tmp_path):
    blocks = long_blocks(12, 800)
    chapters = [{"start": 360, "title": "后章"}]
    first = [section(1, 3, "观测站【001】"), section(4, 6, "观测站【004】")]
    second = [section(1, 3, "观测站【007】"), section(4, 6, "观测站【010】")]
    client = Interview(first[::-1], first, second)
    meta = {"title": "访谈", "chapters": chapters}
    result = podcast.plan(client, blocks, meta, work=tmp_path)
    assert len(client.outlines) == 3
    assert [s["from"] for s in result] == [1, 4, 7, 10]
    assert podcast.plan(Interview(), blocks, meta, work=tmp_path) == result
    blocks[0]["text"] = blocks[0]["text"].replace("001", "999")
    revised = Interview([section(1, 3, "观测站【999】"), first[1]])
    result = podcast.plan(revised, blocks, meta, work=tmp_path)
    assert len(revised.outlines) == 1
    assert result[0]["title"] == "观测站【999】"


def test_long_outline_resumes_after_interrupted_window(tmp_path, jpeg):
    blocks = long_blocks(48)
    meta = prepare(tmp_path, blocks, 48 * 60, jpeg)
    client = WindowInterview()
    client.interrupt = 2

    def run():
        return podcast.generate(tmp_path, tmp_path / "fake.mp4", meta, blocks, client)

    with pytest.raises(RuntimeError, match="规划中断"):
        run()
    assert not (tmp_path / "outline.json").exists()
    assert not list(tmp_path.glob("*.tmp"))
    first, failed = client.calls
    draft = run()
    assert client.calls[2] == failed
    assert client.calls.count(first) == 1
    assert [i for ids in client.calls[:1] + client.calls[2:] for i in ids] == list(range(1, 49))
    assert read(tmp_path, "outline") == {"sections": draft.sections}
    before = len(client.calls)
    assert run() == draft
    assert len(client.calls) == before


def test_writing_checkpoints_resume_each_stage(tmp_path):
    client = Interview()
    blocks = blocks_for(3, 180)
    sections = [section(i, i, f"追问{i}") for i in range(1, 4)]

    def write():
        return podcast.ensure_bodies(tmp_path, sections, blocks, {"title": "访谈"}, client)

    client.fail_on = ("body", 2)
    with pytest.raises(RuntimeError, match="正文中断"):
        write()
    assert read(tmp_path, "bodies") == ["提问者问了什么？\n\n回答标记1。"]
    client.fail_on = ("spoken", 2)
    with pytest.raises(RuntimeError, match="口语稿中断"):
        write()
    assert len(read(tmp_path, "bodies")) == 3
    assert len(read(tmp_path, "full")) == 1
    written, full = write()
    assert len(written) == len(full) == 3
    assert written == read(tmp_path, "bodies")
    assert full == read(tmp_path, "full")
    assert write() == (written, full)
    assert len(client.body_prompts) == len(client.spoken_prompts) == 4
    for i, prompt in zip([1, 2, 2, 3], client.body_prompts, strict=True):
        assert [n for n, b in enumerate(blocks, 1) if b["text"] in prompt] == [i]
    assert all(part.startswith("### ") for part in full)
    for prompt in client.body_prompts + client.spoken_prompts:
        for phrase in ["访谈", "提问", "回答", "专名", "数值", "不编造"]:
            assert phrase in prompt
        assert "教学视频" not in prompt


def test_one_long_topic_preserves_all_source_and_body_parts(tmp_path):
    blocks = blocks_for(44, 1200)
    for i, b in enumerate(blocks):
        b["text"] = f"话题标记【{i}】。" + "提问与回应。" * 50
    blocks[-1]["text"] += "长回答。" * 900 + "最后一句。"
    client = Interview()
    written, full = podcast.ensure_bodies(
        tmp_path, [section(1, len(blocks))], blocks, {"title": "访谈"}, client
    )
    assert len(written) == len(full) == 1
    assert len(client.body_prompts) > 1
    assert max(map(len, client.body_prompts)) < 4000
    prompts = "".join(client.body_prompts)
    for i in range(len(blocks)):
        assert prompts.count(f"话题标记【{i}】") == 1
    assert "最后一句。" in client.body_prompts[-1]
    for i in range(1, len(client.body_prompts) + 1):
        assert f"回答标记{i}。" in written[0]
        assert f"回答标记{i}。" in "".join(client.spoken_prompts)
    assert f"口语标记{len(client.spoken_prompts)}。" in full[0]


@pytest.mark.parametrize("finish,answer", [("length", "没写完"), ("stop", "  ")])
def test_never_commit_empty_or_truncated_writing(tmp_path, finish, answer):
    class Interrupted(Interview):
        def ask(self, prompt, **kwargs):
            self.usage.append({"finish": finish})
            return answer

    with pytest.raises(RuntimeError):
        podcast.ensure_bodies(
            tmp_path, [section(1, 1)], blocks_for(1, 10), {"title": "访谈"}, Interrupted()
        )
    assert not (tmp_path / "bodies.json").exists()


def test_client_wrapping_local_text_model_still_reports_truncation(tmp_path):
    class Wrapper:
        def __init__(self):
            self.local = Interview()

        def ask(self, prompt, **kwargs):
            self.local.usage.append({"finish": "length"})
            return "回答写了一半"

    with pytest.raises(RuntimeError, match="截断"):
        podcast.ensure_bodies(
            tmp_path, [section(1, 1)], blocks_for(1, 60), {"title": "访谈"}, Wrapper()
        )
    assert not (tmp_path / "bodies.json").exists()


@pytest.mark.parametrize("spoken", [False, True])
def test_heading_alone_is_not_a_completed_section(tmp_path, spoken):
    class HeadingOnly(Interview):
        def ask(self, prompt, **kwargs):
            if spoken and self.style["body"] in prompt:
                return "完整回答。"
            return "### 只有标题" if spoken else "## 只有标题"

    with pytest.raises(RuntimeError):
        podcast.ensure_bodies(
            tmp_path, [section(1, 1)], blocks_for(1, 60), {"title": "访谈"}, HeadingOnly()
        )
    assert not (tmp_path / ("full.json" if spoken else "bodies.json")).exists()


def test_long_spoken_rewrite_is_bounded_and_keeps_every_paragraph(tmp_path):
    text = "\n\n".join(f"回答【{i}】" + "长句。" * 120 for i in range(24))
    (tmp_path / "bodies.json").write_text(json.dumps([text]), encoding="utf-8")
    client = Interview()
    written, full = podcast.ensure_bodies(
        tmp_path, [section(1, 1)], blocks_for(1, 60), {"title": "访谈"}, client
    )
    assert written == [text]
    assert not client.body_prompts
    assert max(map(len, client.spoken_prompts)) < 3000
    for i in range(24):
        assert "".join(client.spoken_prompts).count(f"回答【{i}】") == 1
    for i in range(1, len(client.spoken_prompts) + 1):
        assert f"口语标记{i}。" in full[0]


def shot(t, desc, usable=False):
    return {"t": t, "desc": desc, "usable": usable}


@pytest.fixture
def jpeg():
    stream = BytesIO()
    Image.new("RGB", (8, 8), "navy").save(stream, format="JPEG")
    return stream.getvalue()


def prepare(work, blocks, duration, jpeg):
    meta = {
        "title": "合成访谈",
        "duration": duration,
        "chapters": [],
        "source": "file",
        "id": "test",
    }
    for name, data in [("meta", meta), ("polished", blocks), ("transcript", blocks)]:
        (work / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    (work / "frames").mkdir()
    (work / "images").mkdir()
    for t in frames.frame_times(duration, step=30):
        frames.frame_paths(work, t).write_bytes(jpeg)
    return meta


@pytest.mark.parametrize("duration,expected", [(8544.618, 285), (13889.642, 463)])
def test_long_interview_end_to_end_and_warm_resume(tmp_path, jpeg, duration, expected):
    blocks = blocks_for(124, duration)
    sections = [section(i, i + 1, f"讨论{i}") for i in range(1, 125, 2)]
    meta = prepare(tmp_path, blocks, duration, jpeg)
    client = Interview(sections)

    def run():
        return modes.generate("podcast", tmp_path, tmp_path / "fake.mp4", meta, blocks, client)

    draft = run()
    assert draft.sections == sections and draft.clips == []
    assert len(draft.bodies) == len(draft.full) == len(draft.layout) == 62
    assert len(draft.shots) == expected
    assert client.seen == list(range(2, int(duration) - 2, 30))
    assert read(tmp_path, "outline") == {"sections": sections}
    for name in ["bodies", "full", "shots", "layout"]:
        assert read(tmp_path, name) == getattr(draft, name)
    for i, row in enumerate(draft.layout):
        start, end = blocks[2 * i]["start"], blocks[2 * i + 1]["end"]
        eligible = [t for t in client.seen if start <= t < end]
        nearest = min(eligible, key=lambda t: abs(t - (start + end) / 2))
        assert row == {
            "section": i + 1,
            "items": [{"para": 1, "t": nearest, "desc": "嘉宾面对话筒"}],
        }
    text, count = assemble.build_markdown(meta, sections, draft.bodies, draft.layout, tmp_path)
    assert count == 62
    assert text.count("提问者问了什么？\n\n![[images/f") == 62
    assert len(list((tmp_path / "images").glob("*.jpg"))) == 62
    assert run() == draft
    assert len(client.outlines) == 1
    assert len(client.body_prompts) == len(client.spoken_prompts) == 62
    assert len(client.seen) == expected


def test_prefer_usable_then_portrait_and_never_borrow_boundary_frame(tmp_path, jpeg):
    blocks = blocks_for(2, 244)
    meta = prepare(tmp_path, blocks, 244, jpeg)
    client = Interview([section(1, 1), section(2, 2)])
    client.descriptions = {
        2: shot(2, "统计图", True),
        32: shot(32, "片头动画", True),
        62: shot(62, "主持人提问"),
        92: shot(92, "对照图", True),
        122: shot(122, "嘉宾回答"),
        152: shot(152, "纯黑"),
        182: shot(182, ""),
        212: shot(212, "两位嘉宾交谈"),
    }
    draft = podcast.generate(tmp_path, tmp_path / "fake.mp4", meta, blocks, client)
    assert [row["items"][0]["t"] for row in draft.layout] == [92, 212]


def test_resume_grid_after_vision_error_does_not_repeat_text_or_completed_batch(tmp_path, jpeg):
    blocks = blocks_for(1, 210)
    meta = prepare(tmp_path, blocks, 210, jpeg)
    client = Interview([section(1, 1)])

    def run():
        return podcast.generate(tmp_path, tmp_path / "fake.mp4", meta, blocks, client)

    times = frames.frame_times(210, step=30)
    client.fail_on = ("vision", times[frames.CAPTION_BATCH])
    with pytest.raises(RuntimeError, match="看图中断"):
        run()
    assert len(read(tmp_path, "shots")) == frames.CAPTION_BATCH
    assert not (tmp_path / "layout.json").exists()
    client.fail_on = None
    draft = run()
    assert len(client.body_prompts) == len(client.spoken_prompts) == len(client.outlines) == 1
    assert client.seen == times + times[frames.CAPTION_BATCH :]
    assert len(draft.shots) == len(times)


def test_short_sections_extract_real_midpoints_and_checkpoint_captions(tmp_path, jpeg):
    blocks = blocks_for(2, 3.8)
    prepare(tmp_path, blocks, 3.8, jpeg)
    sections = [section(1, 1), section(2, 2)]
    client = Interview()
    video = tmp_path / "fake.mp4"
    extracted = []

    def extract(src, t, dest):
        assert src == video
        extracted.append(t)
        dest.write_bytes(jpeg)
        return dest

    def arrange():
        return podcast.arrange(
            tmp_path,
            video,
            sections,
            blocks,
            frames.load_done(tmp_path),
            client,
            extract=extract,
            grid_times=[],
        )

    client.fail_on = ("vision", 3)
    with pytest.raises(RuntimeError, match="看图中断"):
        arrange()
    assert read(tmp_path, "shots") == [shot(1, "嘉宾面对话筒")]
    client.fail_on = None
    layout = arrange()
    assert extracted == [1, 3]
    assert client.seen == [1, 3, 3]
    assert [row["items"][0]["t"] for row in layout] == [1, 3]
    assert all(frames.frame_paths(tmp_path, t).read_bytes() == jpeg for t in (1, 3))
    assert read(tmp_path, "shots") == [shot(t, "嘉宾面对话筒") for t in (1, 3)]
    assert arrange() == layout and client.seen == [1, 3, 3]


def test_portrait_beats_unusable_scenery_and_logo(tmp_path, jpeg):
    blocks = blocks_for(1, 124)
    meta = prepare(tmp_path, blocks, 124, jpeg)
    client = Interview([section(1, 1)])
    client.descriptions = {
        2: shot(2, "主持人提问"),
        32: shot(32, "房间空景"),
        62: shot(62, "节目 LOGO", True),
        92: shot(92, "纯字幕条"),
    }
    draft = podcast.generate(tmp_path, tmp_path / "fake.mp4", meta, blocks, client)
    assert draft.layout[0]["items"] == [{"para": 1, "t": 2, "desc": "主持人提问"}]


def test_portrait_beats_a_sponsor_interstitial_even_if_marked_as_a_graphic(tmp_path, jpeg):
    blocks = blocks_for(1, 94)
    meta = prepare(tmp_path, blocks, 94, jpeg)
    client = Interview([section(1, 1)])
    client.descriptions = {
        2: shot(2, "主持人坐在麦克风前"),
        32: shot(32, "产品和品牌广告语", True),
        62: shot(62, "赞助商插页", True),
    }
    result = podcast.generate(tmp_path, tmp_path / "demo.mp4", meta, blocks, client)
    assert result.layout[0]["items"][0]["t"] == 2


@pytest.mark.parametrize(
    "description", ["同上男子在讲话", "同上画面，男子在讲话", "同上，男子在讲话"]
)
def test_selected_captions_stand_alone_without_changing_cached_observations(
    tmp_path, jpeg, description
):
    blocks = blocks_for(1, 24)
    meta = prepare(tmp_path, blocks, 24, jpeg)
    client = Interview([section(1, 1)])
    client.descriptions = {2: shot(2, description)}
    result = podcast.generate(tmp_path, tmp_path / "demo.mp4", meta, blocks, client)
    assert result.layout[0]["items"][0]["desc"] == "男子在讲话"
    assert read(tmp_path, "shots")[0]["desc"] == description


def test_subsecond_midpoint_does_not_reuse_a_grid_image_from_before_the_section(tmp_path, jpeg):
    blocks = [{"start": 2.1, "end": 2.5, "text": "短问答"}]
    prepare(tmp_path, blocks, 10, jpeg)
    grid = shot(2, "前一个话题", True)
    shots = {2: grid}
    client = Interview()
    extracted = []

    def extract(src, t, dest):
        extracted.append(t)
        dest.write_bytes(jpeg)

    def arrange():
        return podcast.arrange(
            tmp_path,
            tmp_path / "fake.mp4",
            [section(1, 1)],
            blocks,
            shots,
            client,
            extract=extract,
            grid_times=[2],
        )

    layout = arrange()
    assert extracted == [pytest.approx(2.3)]
    assert shots[2] == grid
    assert layout[0]["items"][0]["t"] != 2
    assert arrange() == layout
    assert len(client.seen) == len(extracted) == 1


def test_known_opener_at_midpoint_is_not_recaptioned_or_overwritten(tmp_path, jpeg):
    blocks = [{"start": 0, "end": 4, "text": "第一问。"}]
    prepare(tmp_path, blocks, 10, jpeg)
    shots = {2: shot(2, "片头动画")}
    client = Interview()
    extracted = []

    def extract(src, t, dest):
        extracted.append(t)
        dest.write_bytes(jpeg)

    layout = podcast.arrange(
        tmp_path,
        tmp_path / "fake.mp4",
        [section(1, 1)],
        blocks,
        shots,
        client,
        extract=extract,
        grid_times=[2],
    )
    assert shots[2] == shot(2, "片头动画")
    assert client.seen == extracted == [3]
    assert layout[0]["items"] == [{"para": 1, "t": 3, "desc": "嘉宾面对话筒"}]
