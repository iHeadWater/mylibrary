"""CLI preferences, cost notice and checkpoints must not use live models."""

import json
from types import SimpleNamespace

import pytest

from hydrolitagent.literature.video_notes import __main__ as cli, asr, cloud, modes, proofread
from hydrolitagent.video_service.cli import main


def test_user_default_and_repeated_mode_before_paid_calls(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(modes, "preference", lambda: tmp_path / "video.json")
    monkeypatch.delenv("VIDEO_NOTES_DEFAULT_MODE", raising=False)
    assert main(["config", "set-default-mode", "podcast", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["default_mode"] == "podcast"
    assert modes.resolve(None) == ("podcast",)
    monkeypatch.setenv("VIDEO_NOTES_DEFAULT_MODE", "brief")
    assert main(["config", "show", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["default_mode"] == "brief"
    args = cli.build_parser().parse_args(
        ["run", "input.mp4", "--mode", "lecture", "--mode", "podcast", "--mode", "lecture"]
    )
    assert modes.resolve(args.modes) == ("lecture", "podcast")
    assert modes.resolve(None, service=True) == ("brief",)
    info = modes.estimate(("podcast",), 13889.642)
    assert (info["audio_chunks"], info["candidate_frames"], info["vision_batches"]) == (
        58,
        463,
        93,
    )
    assert modes.estimate(("lecture", "podcast"), 360)["audio_chunks"] == 2


def test_cloud_failures_never_switch_when_running_a_task(tmp_path):
    class Down:
        def transcribe(self, *a, **kw):
            raise cloud.CloudASRError("offline")

        def ask_vision(self, *a, **kw):
            raise cloud.CloudVisionError("offline")

    with pytest.raises(cloud.CloudASRError):
        asr.ensure_transcript(
            tmp_path, tmp_path / "video", tmp_path, cloud_asr=Down(), strict=True
        )
    with pytest.raises(cloud.CloudVisionError):
        cloud.VisionClient(None, Down(), strict=True).ask_vision([])
    assert not (tmp_path / "transcript.json").exists()


def test_asr_retry_uses_completed_audio_parts(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.time, "sleep", lambda _: None)

    def post(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise cloud.CloudASRError("stop")
        return {"sentence": {"text": "ok", "end_time": 1000}}

    def extract(video, start, duration, dest):
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(b"x" * 2048)

    config = cloud.CloudConfig("https://example.invalid", "https://example.invalid", "test")
    runner = cloud.CloudASR(config, post=post, run_ffmpeg=extract, chunk_seconds=240)
    with pytest.raises(cloud.CloudASRError):
        runner.transcribe(tmp_path / "media.mp4", tmp_path, duration=481)
    result = runner.transcribe(tmp_path / "media.mp4", tmp_path, duration=481)
    assert [s["start"] for s in result] == [0, 240, 480]
    assert len(calls) == 4


def test_proofreading_resume_has_no_duplicate_model_calls(tmp_path):
    calls = []
    segments = [dict(text="Hi", start=i, end=i + 1) for i in range(3)]

    def ask(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("interrupted")
        return '{"segments":[{"id":0,"text":"OK"}]}'

    client = SimpleNamespace(ask=ask)
    with pytest.raises(RuntimeError):
        proofread.ensure_polished(tmp_path, segments, client, group=1)
    assert len(proofread.ensure_polished(tmp_path, segments, client, group=1)) == 3
    assert len(calls) == 4
