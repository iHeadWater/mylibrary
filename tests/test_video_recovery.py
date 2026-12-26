import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hydrolitagent.literature.video_notes import modes, outline, proofread


def test_transient_reader_lock_does_not_repeat_a_completed_model_call(tmp_path, monkeypatch):
    path = tmp_path / "progress.json"
    modes.save(path, {"done": 1})
    replace = Path.replace
    attempts = []

    def locked(tmp, dest):
        attempts.append(tmp)
        if len(attempts) < 3:
            assert json.loads(path.read_bytes()) == {"done": 1}
            raise PermissionError("busy")
        return replace(tmp, dest)

    monkeypatch.setattr(Path, "replace", locked)
    modes.save(path, {"done": 2})
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert json.loads(path.read_bytes()) == {"done": 2}
    assert not list(tmp_path.glob("*.tmp"))


def test_permanent_lock_leaves_old_checkpoint_intact(tmp_path, monkeypatch):
    dest = tmp_path / "records.json"
    modes.save(dest, [1])
    attempts = []

    def denied(tmp, path):
        attempts.append(1)
        raise PermissionError("read-only")

    monkeypatch.setattr(Path, "replace", denied)
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(PermissionError):
        modes.save(dest, [2])
    assert 1 < len(attempts) < 10
    assert json.loads(dest.read_bytes()) == [1]
    assert not list(tmp_path.glob("*.tmp"))


def test_failed_proofreading_does_not_cache_a_fabricated_success(tmp_path):
    responses = []

    def bad(*a, **kw):
        responses.append(a[0])
        return '{"segments":[]}'

    with pytest.raises(ValueError, match="校对"):
        proofread.ensure_polished(
            tmp_path,
            [{"start": 0, "end": 1, "text": "word"}],
            SimpleNamespace(ask=bad),
            group=60,
            context="Demo",
        )
    assert len(responses) == 2 and "Demo" in responses[0]
    assert not (tmp_path / "polished.json").exists()
    assert not list((tmp_path / "polished-parts").glob("*.json"))


def test_chunk_repair_reuses_text_without_dropping_ids(tmp_path):
    replies = iter(
        [
            '{"segments":[{"id":0,"text":"a"}]}',
            '{"segments":[{"id":1,"text":"b"},{"id":0,"text":"a"}]}',
        ]
    )
    data = proofread.ensure_polished(
        tmp_path,
        [dict(text="one", start=0, end=1), dict(text="two", start=2, end=3)],
        SimpleNamespace(ask=lambda *a, **kw: next(replies)),
        group=60,
    )
    assert [r["text"] for r in data] == ["a", "b"]


def test_short_fallback_and_invalid_inverted_sections():
    s = outline.fallback([{"text": "only"}])
    assert s == [dict(title="第 1 部分", **{"from": 1, "to": 1})]
    assert not outline.covers_all([{"from": 1, "to": 1}, {"from": 2, "to": 1}], 1)


def test_consumption_counts_individual_brief_images():
    assert modes.estimate(["brief"], 3600)["vision_batches"] == 5
    assert modes.estimate(["brief", "podcast"], 3600)["vision_batches"] == 29


def test_disabled_cloud_is_explicit_and_sends_no_audio():
    assert modes.estimate(["podcast"], 60, local_audio=True)["inputs"] == ["text", "images"]


def test_untrusted_clip_titles_do_not_create_markup(tmp_path):
    from hydrolitagent.literature.video_notes.player import enhance

    meta = {"title": "<Example>", "id": "BV1REx46NEc4", "duration": 8}
    body = enhance(
        "<main><h2>一、A</h2></main>",
        tmp_path / "media.mp4",
        tmp_path,
        meta,
        "brief",
        [{"title": "<script>"}],
        [2],
        [{"start": 2, "end": 4, "title": '"></main><script>alert(1)</script>'}],
    )
    assert "<script>alert" not in body and "<Example>" not in body
    assert '<h2 id="chapter-0">' in body and 'src="media.mp4"' in body


def test_player_uses_an_existing_selected_frame_as_poster(tmp_path):
    from hydrolitagent.literature.video_notes.player import enhance

    images = tmp_path / "images"
    images.mkdir()
    (images / "f0022.jpg").write_bytes(b"chosen")
    meta = {"title": "Demo", "id": "BV1REx46NEc4", "duration": 90}
    html = enhance(
        '<main><img src="https://example.invalid/image">'
        '<figure><img src="images/f0022.jpg" alt="demo"></figure></main>',
        tmp_path / "media.mp4",
        tmp_path,
        meta,
        "podcast",
        [],
        [],
        [],
    )
    assert 'poster="images/f0022.jpg"' in html
