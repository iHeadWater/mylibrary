"""Pure state transitions for a research taste session."""

from copy import deepcopy

from .case import validate_case


_FLAGS = ("opening_hint", "opening_skip", "transfer_hint", "transfer_skip")
_STATE_FIELDS = {"version", "case_id", "stage", *_FLAGS}
_STAGES = ("opening", "reveal", "transfer", "done")


def _select(data: dict, *keys: str) -> dict:
    return {key: deepcopy(data[key]) for key in keys}


def _reveal(case: dict) -> dict:
    reveal = case["reveal"]
    sources = {source["id"]: source for source in case["sources"]}
    return {
        **_select(reveal, "result", "reconstruction", "rubric"),
        "math": _select(reveal["math"], "old", "obstacle", "tool", "worked", "limit"),
        "sources": [
            _select(sources[source_id], "id", "title", "venue", "url", "locator", "data")
            for source_id in reveal["evidence"]
        ],
    }


def _validate_state(state: object, case_id: str) -> str:
    if not isinstance(state, dict) or state.keys() != _STATE_FIELDS:
        raise ValueError("invalid session state fields")
    if type(state["version"]) is not int or state["version"] != 1:
        raise ValueError("invalid session state version")
    if state["case_id"] != case_id:
        raise ValueError("session state belongs to a different case")
    stage = state["stage"]
    if stage not in _STAGES or any(type(state[flag]) is not bool for flag in _FLAGS):
        raise ValueError("invalid session stage or flags")
    if (
        (stage == "opening" and state["opening_skip"])
        or (stage in ("opening", "reveal") and state["transfer_hint"])
        or (stage != "done" and state["transfer_skip"])
    ):
        raise ValueError("session flags are inconsistent with its stage")
    return stage


def start(case: dict) -> dict:
    """Open a fresh session and return its visible opening."""
    validate_case(case)
    return {
        "state": {
            "version": 1,
            "case_id": case["id"],
            "stage": "opening",
            **dict.fromkeys(_FLAGS, False),
        },
        "view": _select(case["opening"], "background", "question"),
    }


def step(case: dict, state: dict, event: str) -> dict:
    """Advance a session and return the next visible material."""
    validate_case(case)
    stage = _validate_state(state, case["id"])
    if not isinstance(event, str) or stage == "done":
        raise ValueError("event is invalid for the current session stage")
    if event in ("private", "stop"):
        return {"state": None, "view": {"ended": True}}

    transfer = case["transfer"]
    new_state = state.copy()
    match stage, event:
        case ("opening", "hint"):
            new_state["opening_hint"] = True
            view = _select(case, "hint")
        case ("opening", "answered" | "skip"):
            new_state.update(stage="reveal", opening_skip=event == "skip")
            view = _reveal(case)
        case ("reveal", "next"):
            new_state["stage"] = "transfer"
            view = _select(transfer, "background", "question")
        case ("transfer", "hint"):
            new_state["transfer_hint"] = True
            view = _select(transfer, "hint")
        case ("transfer", "answered" | "skip"):
            new_state.update(stage="done", transfer_skip=event == "skip")
            view = {
                **_select(transfer, "rubric"),
                "pattern": _select(case["pattern"], "status", "claim", "limit", "next"),
            }
        case _:
            raise ValueError("event is invalid for the current session stage")
    return {"state": new_state, "view": view}
