"""All three real strategies, offline provider fixtures, real JPEG verification."""

import json
import re
import shutil
import subprocess

import pytest

from hydrolitagent.literature.video_notes import client, cloud, download, modes, online
from hydrolitagent.video_service import pipeline, preview
from hydrolitagent.worker import contract, pipeline as worker
from hydrolitagent.worker.delivery import prepare_video


@pytest.mark.skipif(
    not all(shutil.which(s) for s in ("ffmpeg", "ffprobe")), reason="needs ffmpeg"
)
def test_offline_batch_across_the_engine_standalone_and_worker(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    work = tmp_path / "work"
    key = "youtube-X4SyCMN4P8Y"
    metadata = {
        "id": key.removeprefix("youtube-"),
        "title": "Visual demo",
        "duration": 40,
        "uploader": "teacher",
    }
    monkeypatch.setattr(download, "metadata", lambda *_: metadata)
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://example.invalid/compatible-mode/v1")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    monkeypatch.setattr(cloud, "ensure_available", lambda *a, **k: True)
    calls = []

    def generate(key, dest, **kwargs):
        calls.append("media")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=3",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=270:sample_rate=16000",
                "-t",
                "40",
                "-c:v",
                "mpeg4",
                "-c:a",
                "aac",
                str(dest),
            ],
            check=True,
        )
        return dest

    def send(url, body, **kwargs):
        if "input" in body:
            calls.append("speech")
            return {"sentence": {"text": "展示彩色条形图和不同图例。", "end_time": 39900}}
        parts = body["messages"][0]["content"]
        seconds = [int(t) for p in parts for t in re.findall(r"第 (\d+) 秒", p.get("text", ""))]
        assert seconds and len(seconds) == len([p for p in parts if "image_url" in p])
        calls.append("frames")
        text = json.dumps(
            {"items": [{"t": t, "desc": f"图例 {t}", "usable": True} for t in seconds]}
        )
        return {"choices": [{"message": {"content": text}}]}

    def text(self, prompt, **kw):
        k = kw["max_tokens"]
        if k == 6000:
            calls.append("proofread")
            return '{"segments":[{"id":0,"text":"彩色条形图。"}]}'
        calls.append("writing")
        if k in (1500, 4096):
            plan = {"sections": [{"from": 1, "to": 1, "title": "图形"}]}
            if "精读方案" in prompt:
                plan.update(
                    summary="概括",
                    clips=[
                        {"start": s, "end": s + 8, "title": f"图形{s}"} for s in (1, 12, 23)
                    ],
                )
            return json.dumps(plan, ensure_ascii=False)
        if k == 1200:
            return '{"items":[{"para":1,"t":2}]}'
        if "撰写中文精读" in prompt:
            return '{"paragraphs":[{"block":1,"text":"颜色与标记"}]}'
        if k == 2400:
            return "讲解图形的不同特征。"
        assert k == 3000
        return "不同的图形。"

    monkeypatch.setattr(download, "download_media", generate)
    monkeypatch.setattr(cloud, "_request_json", send)
    monkeypatch.setattr(client.DeepSeek, "ask", text)
    monkeypatch.setattr(client.DeepSeek, "ask_vision", lambda *a, **k: pytest.fail("fallback"))
    selected = list(modes.NAMES)
    result = pipeline.execute(work, key, "video", lambda s: None, selected=selected)
    assert calls.count("media") == calls.count("speech") == calls.count("proofread") == 1
    assert set(result["variants"]) == set(selected)
    for mode in selected:
        draft = modes.draft_dir(work, mode)
        page = preview.page(draft, result["variants"][mode], 0)
        assert f"note_mode: {mode}" in page["markdown"]
        assert ("## 全文整理" in page["markdown"]) == (mode != "brief")
        assert preview.image(draft, result["variants"][mode], 1)["jpeg"]
        html = (draft / "note.html").read_text(encoding="utf8")
        assert 'data-second="0"' in html
        assert ('id="listen"' in html) == (mode == "brief")
    spec = {"id": key, "kind": "video", "modes": selected}
    worker.import_video(tmp_path, spec)
    info = contract.validate_manifest(spec, worker.read(tmp_path / "manifest.json"))
    for mode in selected:
        variant = contract.select_variant(info, mode)
        note = (tmp_path / "out" / info["files"][variant["offset"]]["name"]).read_text(
            encoding="utf8"
        )
        assert f"note_mode: {mode}" in note
        assert prepare_video({"remote": spec}, variant, note)[2]
    calls.clear()
    pipeline.execute(work, key, "video", lambda s: None, selected=selected)
    assert calls == []
