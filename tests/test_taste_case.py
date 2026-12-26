"""Structural case validation against a synthetic case and bundled resource."""

import json
from pathlib import Path

import pytest

from hydrolitagent.taste import case as case_api

SYNTHETIC_CASE = Path(__file__).parent / "fixtures" / "taste" / "synthetic-case.json"


def test_public_case_api_is_available():
    assert callable(case_api.validate_case)
    assert callable(case_api.load_case)


@pytest.fixture
def case_data():
    return json.loads(SYNTHETIC_CASE.read_text(encoding="utf-8"))


def test_valid_demo_and_verified_lesson(case_data):
    assert case_api.validate_case(case_data) is None
    case_data.update(use="lesson", verified=True)
    assert case_api.validate_case(case_data) is None


def test_bundled_demo_loads_from_another_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = case_api.load_case("case-001")

    assert data["id"] == "case-001"
    assert data["use"] == "demo"
    assert case_api.validate_case(data) is None


def test_case_loader_does_not_use_working_directory_json(case_data, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    local_file = tmp_path / f'{case_data["id"]}.json'
    local_file.write_text(json.dumps(case_data), encoding="utf-8")

    for identifier in (case_data["id"], str(local_file), "../case-001"):
        with pytest.raises(ValueError):
            case_api.load_case(identifier)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        pytest.param(("version",), 2, id="unknown-version"),
        pytest.param(("version",), True, id="boolean-version"),
        pytest.param(("id",), "", id="empty-id"),
        pytest.param(("id",), "../case-901", id="path-id"),
        pytest.param(("use",), "unknown", id="unknown-use"),
        pytest.param(("sources",), [], id="no-sources"),
        pytest.param(("sources", 1, "id"), "A", id="duplicate-source-id"),
        pytest.param(("sources", 0, "locator"), "  ", id="missing-locator"),
        pytest.param(("sources", 0, "data"), {"reference": "0.8"}, id="textual-number"),
        pytest.param(("sources", 0, "data"), {"reference": True}, id="boolean-number"),
        pytest.param(("sources", 0, "data"), {"reference": float("nan")}, id="nan-data"),
        pytest.param(("sources", 0, "data"), {"reference": float("inf")}, id="infinite-data"),
        pytest.param(("reveal", "evidence"), ["UNKNOWN"], id="unknown-source-reference"),
        pytest.param(("opening", "question"), "", id="empty-opening-question"),
        pytest.param(("reveal", "math", "worked"), "", id="empty-worked-example"),
        pytest.param(("transfer", "rubric"), [], id="empty-transfer-rubric"),
        pytest.param(("transfer", "kind"), "paper", id="unbound-transfer-paper"),
        pytest.param(("pattern", "status"), "confirmed", id="confirmed-pattern"),
    ],
)
def test_invalid_case_fields_raise_value_error(case_data, path, value):
    target = case_data
    for component in path[:-1]:
        target = target[component]
    target[path[-1]] = value

    with pytest.raises(ValueError):
        case_api.validate_case(case_data)


def test_transfer_hint_is_required(case_data):
    del case_data["transfer"]["hint"]

    with pytest.raises(ValueError):
        case_api.validate_case(case_data)


@pytest.mark.parametrize(
    "url",
    [
        pytest.param("https://not a hostname/", id="space-in-host"),
        pytest.param("https://example.org:notaport/", id="non-numeric-port"),
        pytest.param("https://example.org:70000/", id="out-of-range-port"),
        pytest.param("https://:443/", id="missing-host-with-port"),
        pytest.param("https:///paper", id="missing-authority"),
        pytest.param("https://learner:password@example.org/paper", id="credentials"),
        pytest.param("https://example.org/pa\nper", id="control-character"),
    ],
)
def test_malformed_source_authorities_are_rejected(case_data, url):
    case_data["sources"][0]["url"] = url

    with pytest.raises(ValueError):
        case_api.validate_case(case_data)


@pytest.mark.parametrize("verified", [None, False, 1, "true"])
def test_lesson_requires_explicit_boolean_verification(case_data, verified):
    case_data["use"] = "lesson"
    if verified is not None:
        case_data["verified"] = verified

    with pytest.raises(ValueError):
        case_api.validate_case(case_data)


def test_even_a_verified_draft_is_not_eligible_for_a_session(case_data):
    case_data.update(use="draft", verified=True)

    with pytest.raises(ValueError):
        case_api.validate_case(case_data)
