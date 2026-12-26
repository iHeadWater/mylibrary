"""云端 ASR / 视觉的单元测试（不访问网络）。"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from hydrolitagent.literature.video_notes import asr, cloud


class _Response:
    def __init__(self, payload: bytes, status: int = 200):
        self.payload = payload
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload

    def close(self):
        return None


def _cfg(**overrides):
    values = {
        "base_url": "https://host/compatible-mode/v1",
        "host": "https://host",
        "api_key": "secret",
    }
    values.update(overrides)
    return cloud.CloudConfig(**values)


# ---------------------------------------------------------------- 配置
def test_config_from_env_requires_both_values():
    assert cloud.CloudConfig.from_env({}) is None
    assert cloud.CloudConfig.from_env({"DASHSCOPE_BASE_URL": "https://h"}) is None
    assert cloud.CloudConfig.from_env({"DASHSCOPE_API_KEY": "k"}) is None


def test_config_from_env_derives_host_and_models():
    cfg = cloud.CloudConfig.from_env(
        {
            "DASHSCOPE_BASE_URL": "https://h/compatible-mode/v1/",
            "DASHSCOPE_API_KEY": "k",
            "DASHSCOPE_ASR_MODEL": "asr-x",
            "DASHSCOPE_VISION_MODEL": "vl-x",
        }
    )
    assert cfg is not None
    assert cfg.base_url == "https://h/compatible-mode/v1"
    assert cfg.host == "https://h"
    assert cfg.asr_model == "asr-x"
    assert cfg.vision_model == "vl-x"


def test_ensure_available_caches_and_handles_failure(monkeypatch):
    cloud.reset_availability_cache()
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return _Response(b"{}")

    monkeypatch.setattr(cloud.urllib.request, "urlopen", fake_urlopen)
    assert cloud.ensure_available(_cfg()) is True
    assert cloud.ensure_available(_cfg()) is True
    assert len(calls) == 1  # 第二次走缓存

    cloud.reset_availability_cache()

    def boom(request, timeout):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(cloud.urllib.request, "urlopen", boom)
    assert cloud.ensure_available(_cfg()) is False


# ---------------------------------------------------------------- 时间戳解析
def test_words_to_segments_splits_on_strong_punctuation():
    words = [
        {"text": "概率", "begin_time": 160, "end_time": 960, "punctuation": ""},
        {"text": "是什么", "begin_time": 960, "end_time": 1600, "punctuation": "？"},
        {"text": "它是体积", "begin_time": 2000, "end_time": 3000, "punctuation": "。"},
    ]
    segments = cloud.words_to_segments(words, offset=300)

    assert [s["text"] for s in segments] == ["概率是什么？", "它是体积。"]
    assert segments[0]["start"] == 300.16
    assert segments[0]["end"] == 301.6
    assert segments[1]["start"] == 302.0


def test_text_to_segments_distributes_by_length():
    segments = cloud.text_to_segments(
        "第一句。第二句更长。", begin_ms=0, end_ms=6000, offset=60
    )
    assert len(segments) == 2
    assert segments[0]["text"] == "第一句。"
    assert segments[0]["start"] == 60.0
    assert segments[0]["end"] < segments[1]["end"]
    assert segments[1]["end"] == pytest.approx(66.0)


# ---------------------------------------------------------------- 云端 ASR
def test_run_ffmpeg_sets_mp3_format_for_part_file(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, check, env):
        seen["cmd"] = cmd
        assert "DASHSCOPE_API_KEY" not in env
        Path(cmd[-1]).write_bytes(b"mp3")

    monkeypatch.setattr(cloud.subprocess, "run", fake_run)
    monkeypatch.setattr(cloud, "ffmpeg_bin", lambda: "ffmpeg")

    dest = tmp_path / "chunk_000.mp3"
    cloud._run_ffmpeg(tmp_path / "v.mp4", 0, 300, dest)

    assert dest.read_bytes() == b"mp3"
    assert seen["cmd"][-3:] == ["-f", "mp3", str(tmp_path / "chunk_000.mp3.part")]


def test_cloud_asr_chunks_and_offsets(tmp_path):
    calls = []

    def fake_post(url, *, body, api_key, log=print, **kwargs):
        calls.append((url, body))
        return {
            "sentence": {
                "words": [
                    {"text": "甲", "begin_time": 0, "end_time": 500, "punctuation": "。"}
                ]
            }
        }

    def fake_ffmpeg(video, start, duration, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mp3")

    runner = cloud.CloudASR(
        _cfg(), post=fake_post, run_ffmpeg=fake_ffmpeg, log=lambda _m: None
    )
    segments = runner.transcribe(
        tmp_path / "v.mp4", tmp_path / "work", duration=600, log=lambda _m: None
    )

    assert len(calls) == 2
    assert calls[0][0].endswith("/api/v1/services/aigc/multimodal-generation/generation")
    assert calls[0][1]["parameters"] == {"format": "mp3", "sample_rate": "16000"}
    assert calls[0][1]["input"]["messages"][0]["content"][0]["type"] == "input_audio"
    assert [s["start"] for s in segments] == [0.0, 300.0]


def test_cloud_asr_empty_response_raises(tmp_path):
    def fake_post(*args, **kwargs):
        return {"sentence": {"words": []}, "text": ""}

    def fake_ffmpeg(video, start, duration, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mp3")

    runner = cloud.CloudASR(
        _cfg(), post=fake_post, run_ffmpeg=fake_ffmpeg, log=lambda _m: None
    )
    with pytest.raises(cloud.CloudASRError):
        runner.transcribe(tmp_path / "v.mp4", tmp_path / "work", duration=10)


def test_request_json_retries_on_429(monkeypatch):
    attempts = []

    def fake_urlopen(request, timeout):
        attempts.append(1)
        if len(attempts) == 1:
            raise urllib.error.HTTPError(
                request.full_url, 429, "burst", {}, _Response(b"slow down")
            )
        return _Response(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(cloud.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(cloud.time, "sleep", lambda _s: None)

    result = cloud._request_json(
        "https://host/x", api_key="k", body={"a": 1}, log=lambda _m: None
    )

    assert result == {"ok": True}
    assert len(attempts) == 2


# ---------------------------------------------------------------- 回退
def test_ensure_transcript_falls_back_to_local(tmp_path, monkeypatch):
    monkeypatch.setattr(
        asr,
        "transcribe",
        lambda video, models: [{"start": 0, "end": 1, "text": "本地"}],
    )

    class BadCloud:
        def transcribe(self, *args, **kwargs):
            raise cloud.CloudASRError("down")

    work = tmp_path / "work"
    work.mkdir()
    video = tmp_path / "v.mp4"
    video.write_bytes(b"")
    segments = asr.ensure_transcript(
        work,
        video,
        tmp_path / "models",
        cloud_asr=BadCloud(),
        duration=10,
        log=lambda _m: None,
    )

    assert segments == [{"start": 0, "end": 1, "text": "本地"}]
    assert (work / "transcript.json").is_file()


def test_vision_client_falls_back_once():
    class Local:
        def ask(self, *args, **kwargs):
            return "text"

        def ask_vision(self, parts, **kwargs):
            return "local"

        def summary(self):
            return {}

    class BadCloud:
        def __init__(self):
            self.calls = 0

        def ask_vision(self, parts, **kwargs):
            self.calls += 1
            raise RuntimeError("down")

    bad = BadCloud()
    client = cloud.VisionClient(Local(), bad, log=lambda _m: None)

    assert client.ask_vision([]) == "local"
    assert client.ask_vision([]) == "local"
    assert bad.calls == 1  # 第一次失败后本进程内不再调云端
    assert client.ask("x") == "text"


def test_cloud_vision_request_shape():
    seen = {}

    def fake_post(url, *, body, api_key, log=print, **kwargs):
        seen["url"] = url
        seen["body"] = body
        return {"choices": [{"message": {"content": "{\"items\":[]}"}}]}

    vision = cloud.CloudVision(_cfg(), post=fake_post, log=lambda _m: None)
    assert vision.ask_vision([{"type": "text", "text": "hi"}]) == '{"items":[]}'
    assert seen["url"] == "https://host/compatible-mode/v1/chat/completions"
    assert seen["body"]["model"] == "qwen3-vl-plus"
    assert seen["body"]["messages"][0]["content"][0]["text"] == "hi"
    assert seen["body"]["response_format"] == {"type": "json_object"}


def test_cloud_vision_strips_code_fence():
    def fake_post(*args, **kwargs):
        return {"choices": [{"message": {"content": '```json\n{"items":[]}\n```'}}]}

    vision = cloud.CloudVision(_cfg(), post=fake_post, log=lambda _m: None)
    assert json.loads(vision.ask_vision([])) == {"items": []}


def test_cloud_vision_malformed_json_raises():
    def fake_post(*args, **kwargs):
        return {"choices": [{"message": {"content": "这不是 JSON"}}]}

    vision = cloud.CloudVision(_cfg(), post=fake_post, log=lambda _m: None)
    with pytest.raises(cloud.CloudVisionError):
        vision.ask_vision([])


def test_cloud_asr_accepts_output_sentence(tmp_path):
    def fake_post(*args, **kwargs):
        return {
            "output": {
                "sentence": {
                    "words": [
                        {"text": "乙", "begin_time": 0, "end_time": 400, "punctuation": "。"}
                    ]
                }
            }
        }

    def fake_ffmpeg(video, start, duration, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"mp3")

    runner = cloud.CloudASR(
        _cfg(), post=fake_post, run_ffmpeg=fake_ffmpeg, log=lambda _m: None
    )
    segments = runner.transcribe(tmp_path / "v.mp4", tmp_path / "work", duration=10)
    assert [s["text"] for s in segments] == ["乙。"]


def test_cmd_run_cloud_on_unavailable_exits(monkeypatch, capsys):
    from types import SimpleNamespace

    from hydrolitagent.literature.video_notes import __main__ as vn_cli

    monkeypatch.setattr(cloud.CloudConfig, "from_env", classmethod(lambda cls: None))
    with pytest.raises(SystemExit):
        vn_cli.cmd_run(SimpleNamespace(cloud="on", quiet=True))


def test_cmd_run_cloud_off_skips_health_check(monkeypatch):
    from types import SimpleNamespace

    from hydrolitagent.literature.video_notes import __main__ as vn_cli

    class Stop(Exception):
        pass

    def forbidden(*args, **kwargs):
        raise AssertionError("--cloud off 不应该做健康检查")

    monkeypatch.setattr(vn_cli.cloud, "ensure_available", forbidden)
    monkeypatch.setattr(vn_cli.cloud.CloudConfig, "from_env", classmethod(lambda cls: None))
    monkeypatch.setattr(vn_cli, "DeepSeek", lambda: None)

    def stop(*args, **kwargs):
        raise Stop()

    monkeypatch.setattr(vn_cli, "prepare_run", stop)
    with pytest.raises(Stop):
        vn_cli.cmd_run(SimpleNamespace(cloud="off", quiet=True, target=None))
