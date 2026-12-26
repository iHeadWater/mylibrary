"""Public session behavior, including exact disclosure and privacy boundaries."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from hydrolitagent.taste import session as session_api

SYNTHETIC_CASE = Path(__file__).parent / "fixtures" / "taste" / "synthetic-case.json"


def test_public_session_api_is_available():
    assert callable(session_api.start)
    assert callable(session_api.step)


@pytest.fixture
def case_data():
    return json.loads(SYNTHETIC_CASE.read_text(encoding="utf-8"))


def test_start_only_exposes_opening_and_fresh_state(case_data):
    original = deepcopy(case_data)
    started = session_api.start(case_data)

    assert started == {
        "state": {
            "version": 1,
            "case_id": case_data["id"],
            "stage": "opening",
            "opening_hint": False,
            "opening_skip": False,
            "transfer_hint": False,
            "transfer_skip": False,
        },
        "view": case_data["opening"],
    }
    assert json.loads(json.dumps(started)) == started
    assert case_data == original


@pytest.mark.parametrize("opening_event", ["answered", "skip"])
@pytest.mark.parametrize("transfer_event", ["answered", "skip"])
def test_progress_only_releases_stage_fields(case_data, opening_event, transfer_event):
    expected_state = session_api.start(case_data)["state"]
    state = deepcopy(expected_state)
    original = deepcopy(case_data)

    def advance(event, view, **changes):
        nonlocal state
        before = deepcopy(state)
        response = session_api.step(case_data, state, event)
        expected_state.update(changes)
        assert response == {"state": expected_state, "view": view}
        assert state == before
        assert case_data == original
        state = json.loads(json.dumps(response["state"]))

    reveal = case_data["reveal"]
    transfer = case_data["transfer"]
    advance("hint", {"hint": case_data["hint"]}, opening_hint=True)
    advance(
        opening_event,
        {
            "result": reveal["result"],
            "reconstruction": reveal["reconstruction"],
            "math": reveal["math"],
            "rubric": reveal["rubric"],
            "sources": [case_data["sources"][1]],
        },
        stage="reveal",
        opening_skip=opening_event == "skip",
    )
    advance("next", {"background": transfer["background"], "question": transfer["question"]}, stage="transfer")
    advance("hint", {"hint": transfer["hint"]}, transfer_hint=True)
    advance(
        transfer_event,
        {"rubric": transfer["rubric"], "pattern": case_data["pattern"]},
        stage="done",
        transfer_skip=transfer_event == "skip",
    )


def _state_at(case_data, stage):
    events_to_stage = {
        "opening": (),
        "reveal": ("answered",),
        "transfer": ("answered", "next"),
        "done": ("answered", "next", "answered"),
    }
    state = session_api.start(case_data)["state"]
    for event in events_to_stage[stage]:
        state = session_api.step(case_data, state, event)["state"]
    return state


@pytest.mark.parametrize("event", ["private", "stop"])
@pytest.mark.parametrize("stage", ["opening", "reveal", "transfer"])
def test_private_and_stop_end_without_state_or_summary(case_data, stage, event):
    state = _state_at(case_data, stage)
    before = deepcopy(state)

    result = session_api.step(case_data, state, event)

    assert result == {"state": None, "view": {"ended": True}}
    assert state == before


@pytest.mark.parametrize(
    ("stage", "events"),
    [
        ("opening", ["start", "next"]),
        ("reveal", ["start", "hint", "answered", "skip"]),
        ("transfer", ["start", "next"]),
        ("done", ["start", "hint", "answered", "skip", "next", "private", "stop"]),
    ],
)
def test_invalid_transitions_are_rejected(case_data, stage, events):
    state = _state_at(case_data, stage)
    for event in events:
        before = deepcopy(state)
        with pytest.raises(ValueError):
            session_api.step(case_data, state, event)
        assert state == before


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"version": 2}, id="version"),
        pytest.param({"case_id": "case-902"}, id="wrong-case"),
        pytest.param({"stage": "unrecognized"}, id="unknown-stage"),
        pytest.param({"opening_hint": "false"}, id="non-boolean-hint"),
        pytest.param({"raw_answer": "unrelated input canary"}, id="extra-state"),
    ],
)
def test_invalid_state_is_rejected_without_disclosure(case_data, changes):
    state = session_api.start(case_data)["state"] | changes
    before = deepcopy(state)

    with pytest.raises(ValueError) as error:
        session_api.step(case_data, state, "hint")

    assert state == before
    assert "unrelated input canary" not in str(error.value)
    assert case_data["reveal"]["result"] not in str(error.value)


def test_no_free_text_event_or_resume_after_stop(case_data):
    state = session_api.start(case_data)["state"]
    free_text = "free-text response canary"

    with pytest.raises(ValueError) as error:
        session_api.step(case_data, state, free_text)
    assert free_text not in str(error.value)

    ended = session_api.step(case_data, state, "stop")
    with pytest.raises(ValueError):
        session_api.step(case_data, ended["state"], "next")


def test_stage_projections_omit_unknown_case_fields(case_data):
    baseline = deepcopy(case_data)
    case_data["private_note"] = "top-level private canary"
    for name in ("opening", "reveal", "transfer", "pattern"):
        case_data[name]["private_note"] = f"{name} private canary"
    case_data["reveal"]["math"]["private_note"] = "math private canary"
    case_data["sources"][1]["private_note"] = "source private canary"

    expected = session_api.start(baseline)
    actual = session_api.start(case_data)
    assert actual == expected

    for event in ("hint", "answered", "next", "hint", "answered"):
        expected = session_api.step(baseline, expected["state"], event)
        actual = session_api.step(case_data, actual["state"], event)
        assert actual == expected
