"""Real media and HTML/JPEG output with offline model and source fixtures."""

import base64
import json
import shutil
import subprocess

import pytest

from hydrolitagent.literature.video_notes import client, cloud, download
from hydrolitagent.video_service import pipeline, preview


def test_download_to_draft_with_real_decoding(tmp_path, monkeypatch):
    if not all(shutil.which(exe) for exe in ("ffmpeg", "ffprobe")):
        pytest.skip("FFmpeg and ffprobe required for decoding")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv(
        "DASHSCOPE_BASE_URL", "https://example.invalid/compatible-mode/v1"
    )
    monkeypatch.setenv("DASHSCOPE_API_KEY", "mock")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "mock")
    monkeypatch.setattr(cloud, "ensure_available", lambda *a, **k: True)
    key = "youtube-X4SyCMN4P8Y"
    monkeypatch.setattr(
        download,
        "metadata",
        lambda _: {"id": key[8:], "title": "色块", "duration": 8, "url": "ephemeral"},
    )
    calls = []

    def generate(_, dest):
        calls.append("download")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=320x180:rate=10",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=16000:cl=mono",
                "-t",
                "8",
                "-c:v",
                "mpeg4",
                "-c:a",
                "aac",
                str(dest),
            ],
            check=True,
        )

    def fake_model(url, body, **kwargs):
        if "input" in body:
            calls.append("asr")
            audio = body["input"]["messages"][0]["content"][0]["input_audio"]["data"]
            assert audio.startswith("data:audio/mp3")
            return {"sentence": {"text": "画面展示多种测试色块。", "end_time": 7900}}
        calls.append("vision")
        assert any("image_url" in part for part in body["messages"][0]["content"])
        text = json.dumps({"items": [{"t": 2, "desc": "多种色块", "usable": True}]})
        return {"choices": [{"message": {"content": text}}]}

    def fake_text(self, prompt, **kwargs):
        return {
            6000: '{"segments":[{"id":0,"text":"画面展示多种测试色块。"}]}',
            1500: '{"sections":[{"from":1,"to":1,"title":"颜色"}]}',
            2400: "测试色块按列排列。",
            3000: "测试色块介绍。",
            1200: '{"items":[{"para":1,"t":2}]}',
        }[kwargs["max_tokens"]]

    monkeypatch.setattr(download, "download_media", generate)
    monkeypatch.setattr(cloud, "_request_json", fake_model)
    monkeypatch.setattr(client.DeepSeek, "ask", fake_text)
    monkeypatch.setattr(
        client.DeepSeek, "ask_vision", lambda *a, **k: pytest.fail("fallback")
    )

    media, draft = tmp_path / "download", tmp_path / "draft"
    stages = []
    pipeline.execute(media, key, "download", stages.append)
    assert calls == ["download"]
    assert "ephemeral" not in (media / "meta.json").read_text(encoding="utf8")
    result = pipeline.execute(draft, key, "video", stages.append, cached=media)
    assert calls == ["download", "asr", "vision"]
    assert stages[-1] == "verify"
    assert "图｜多种色块" in preview.page(draft, result, 0)["markdown"]
    assert base64.b64decode(preview.image(draft, result, 1)["jpeg"]).startswith(
        b"\xff\xd8"
    )
    assert (draft / "note.html").is_file()
