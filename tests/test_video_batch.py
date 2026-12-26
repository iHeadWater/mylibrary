"""A paid batch shares inputs, never drafts, and has a safe restart."""

import json
from types import SimpleNamespace

import pytest

from hydrolitagent.literature.video_notes import __main__ as cli, modes


def prepare(monkeypatch, work):
    meta = dict(id="BV1REx46NEc4", title="A <example>", duration=130.0, uploader="test")
    video = work / "media.mp4"
    video.write_bytes(b"media")
    modes.save(work / "meta.json", meta)
    calls = []
    cfg = cli.cloud.CloudConfig("https://example.invalid", "https://example.invalid", "k")
    monkeypatch.setattr(cli, "prepare_run", lambda *a: (work, meta, video, None))
    monkeypatch.setattr(cli.cloud.CloudConfig, "from_env", lambda: cfg)
    monkeypatch.setattr(cli.cloud, "ensure_available", lambda *a, **kw: True)
    monkeypatch.setattr(
        cli,
        "DeepSeek",
        lambda: SimpleNamespace(
            model="fake",
            summary=lambda: {"calls": 1},
            usage=[],
            ask=lambda *a, **kw: '{"segments":[{"id":0,"text":"ok"}]}',
        ),
    )

    def fake_asr(*a, **kw):
        calls.append("transcript")
        return [dict(start=12.5, end=60, text="testing")]

    monkeypatch.setattr(cli.cloud.CloudASR, "transcribe", fake_asr)

    def produce(mode, work, video, meta, blocks, client, **kw):
        calls.append(mode)
        assert blocks[0]["text"] == "ok"
        short = mode == "brief"
        return modes.Draft(
            [{"title": "section", "from": 1, "to": 1}],
            ["content " + mode],
            [] if short else ["### overview\n\ntext"],
            [],
            [{"section": 1, "items": []}],
            [{"start": 12, "end": 20, "title": "Testing </script>"}] if short else [],
        )

    monkeypatch.setattr(modes, "generate", produce)
    return calls


def test_multi_mode_runs_the_models_once_and_imports_only_selected_draft(tmp_path, monkeypatch):
    calls = prepare(monkeypatch, tmp_path)
    assert cli.main(["run", "test", "--mode", "podcast", "--mode", "brief"]) == 0
    assert calls == ["transcript", "podcast", "brief"]
    for name in ["podcast", "brief"]:
        folder = modes.draft_dir(tmp_path, name)
        assert (folder / "transcript.json").read_bytes() == (
            tmp_path / "transcript.json"
        ).read_bytes()
        text = (folder / "note.md").read_text(encoding="utf-8")
        html = (folder / "note.html").read_text(encoding="utf-8")
        assert "content " + name in text and "note_mode: " + name in text
        assert ("## 全文整理" in text) == (name == "podcast")
        assert ("精听" in html) == (name == "brief")
        assert "Testing </script>" not in html
        assert 'src="../../media.mp4"' in html and 'data-second="12"' in html
        assert "?t=12" in text
        summary = json.loads((folder / "run.json").read_text(encoding="utf8"))
        assert summary["mode"] == name and summary["providers"]["text"] == "fake"
    imp = [
        "import",
        "--work-dir",
        str(tmp_path),
        "--into-vault",
        "--vault",
        str(tmp_path / "vault"),
    ]
    assert cli.main(imp) != 0
    assert not (tmp_path / "vault").exists()
    assert cli.main(imp + ["--mode", "brief"]) == 0
    notes = list((tmp_path / "vault/sources/videos").glob("*.md"))
    assert len(notes) == 1 and "content brief" in notes[0].read_text(encoding="utf8")
    assert cli.main(imp + ["--mode", "podcast"]) != 0


def test_old_lecture_uses_root_layout_and_keeps_full_text(tmp_path, monkeypatch):
    prepare(monkeypatch, tmp_path)
    assert cli.main(["run", "test", "--mode", "lecture"]) == 0
    assert "## 全文整理" in (tmp_path / "note.md").read_text(encoding="utf8")
    assert (tmp_path / "note.html").exists()


def test_changed_input_cannot_reuse_old_polishing(tmp_path, monkeypatch):
    prepare(monkeypatch, tmp_path)
    assert cli.main(["run", "test", "--mode", "podcast"]) == 0
    modes.save(tmp_path / "transcript.json", [{"text": "different", "start": 0, "end": 1}])
    with pytest.raises(ValueError, match="checkpoint"):
        cli.main(["run", "test", "--mode", "podcast"])


def test_pause_preserves_metering_and_resumes_without_retranscribing(tmp_path, monkeypatch):
    calls = prepare(monkeypatch, tmp_path)
    with monkeypatch.context() as patch:

        def stop(*args, log):
            log("[5] write")
            raise RuntimeError("do not log my private material")

        patch.setattr(modes, "generate", stop)
        with pytest.raises(RuntimeError):
            cli.main(["run", "test", "--mode", "podcast"])
    (first,) = (tmp_path / "attempts").glob("*.json")
    data = json.loads(first.read_text(encoding="utf8"))
    assert (data["status"], data["stage"], data["mode"]) == ("paused", "writing", "podcast")
    assert data["calls"] == 1 and "private" not in first.read_text(encoding="utf8")
    assert cli.main(["run", "test", "--mode", "podcast"]) == 0
    assert calls.count("transcript") == 1
    assert sorted(
        json.loads(p.read_bytes())["status"] for p in (tmp_path / "attempts").glob("*.json")
    ) == ["complete", "paused"]


def test_a_locked_meter_does_not_cancel_progress_or_hide_a_content_failure(
    tmp_path, monkeypatch
):
    calls = prepare(monkeypatch, tmp_path)
    save = modes.save

    def busy(path, data):
        if path.parent.name == "attempts":
            raise PermissionError("meter locked")
        return save(path, data)

    monkeypatch.setattr(modes, "save", busy)
    assert cli.main(["run", "test", "--mode", "podcast"]) == 0
    assert calls == ["transcript", "podcast"]

    def denied(*args, **kwargs):
        raise PermissionError("real checkpoint blocked")

    monkeypatch.setattr(modes, "generate", denied)
    with pytest.raises(PermissionError, match="real checkpoint blocked"):
        cli.main(["run", "test", "--mode", "podcast"])
