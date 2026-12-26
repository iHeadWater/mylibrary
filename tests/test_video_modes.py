"""Offline checks spanning the three video note strategies."""

import pytest

from hydrolitagent.literature.video_notes import modes


@pytest.mark.parametrize(
    "names,want",
    [
        (None, ("lecture",)),
        (["brief", "podcast", "brief"], ("podcast", "brief")),
        (["lecture", "brief", "podcast"], ("lecture", "podcast", "brief")),
    ],
)
def test_explicit_modes_and_builtin_default(names, want):
    assert modes.normalize(names) == want


@pytest.mark.parametrize("bad", ["brief", [], [None], ["auto"], ["brief,lecture"], [1]])
def test_invalid_request_does_not_turn_into_a_paid_default(bad):
    with pytest.raises(ValueError):
        modes.normalize(bad)


def test_config_is_used_only_for_omitted_modes():
    assert modes.normalize(None, "podcast") == ("podcast",)
    assert modes.normalize(["brief"], "lecture") == ("brief",)
    assert modes.settings(("lecture",)) == (300, 12)
    assert modes.settings(("lecture", "podcast")) == (240, 60)
    assert modes.settings(("brief",)) == (240, 60)


def test_draft_points_are_contiguous_and_bounded():
    draft = modes.Draft(
        sections=[{"title": "Intro", "from": 1, "to": 1}],
        bodies=["Reading"],
        full=[],
        shots=[],
        layout=[{"section": 1, "items": []}],
        clips=[{"start": 0, "end": 2, "title": "Intro"}],
    )
    blocks = [{"start": 0, "end": 2, "text": "hi"}]
    draft.validate("brief", blocks, 2)
    with pytest.raises(ValueError):
        draft.validate("lecture", blocks, 2)
    draft.clips[0]["end"] = 4
    with pytest.raises(ValueError):
        draft.validate("brief", blocks, 2)
