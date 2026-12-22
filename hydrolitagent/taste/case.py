"""Validation and loading for research taste cases."""

import json
import math
import re
from importlib.resources import files
from urllib.parse import urlsplit


_CASE_ID = re.compile(r"case-[a-z0-9]+(?:-[a-z0-9]+)*")
_HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
_AUTHORITY = re.compile(r"(?:\[[^\]]+\]|[^:\[\]]+)(?::[0-9]+)?")


def _object(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _text_fields(data: dict, field: str, *keys: str) -> None:
    for key in keys:
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field}.{key} must be nonempty text")


def _text_list(value: object, field: str) -> list[str]:
    if not isinstance(value, list) or not value or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{field} must be a nonempty list of nonempty text")
    return value


def _valid_case_id(value: object) -> bool:
    return isinstance(value, str) and _CASE_ID.fullmatch(value) is not None


def _valid_source_url(value: str) -> bool:
    if "\\" in value or any(char.isspace() or ord(char) < 32 or 127 <= ord(char) < 160 for char in value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname
        if url.scheme not in ("https", "http") or not host or url.username is not None:
            return False
        if not _AUTHORITY.fullmatch(url.netloc):
            return False
        port = url.port
        if port == 0:
            return False
        if url.netloc.startswith("["):
            return True  # urlsplit validates bracketed IP addresses.
        labels = host.encode("idna").decode("ascii").removesuffix(".").split(".")
        return all(_HOST_LABEL.fullmatch(label) for label in labels)
    except (ValueError, UnicodeError):
        return False


def _validate_sources(value: object) -> set[str]:
    if not isinstance(value, list) or not value:
        raise ValueError("case.sources must be a nonempty list")
    source_ids = set()
    for index, entry in enumerate(value):
        field = f"case.sources[{index}]"
        source = _object(entry, field)
        _text_fields(source, field, "id", "title", "venue", "url", "locator")
        if source["id"] in source_ids:
            raise ValueError("case.sources must have unique IDs")
        source_ids.add(source["id"])

        if not _valid_source_url(source["url"]):
            raise ValueError(f"{field}.url must be an HTTP(S) URL")

        metrics = _object(source.get("data"), f"{field}.data")
        if not metrics or any(
            not isinstance(name, str)
            or not name.strip()
            or (type(number) is not int and not (type(number) is float and math.isfinite(number)))
            for name, number in metrics.items()
        ):
            raise ValueError(f"{field}.data must map nonempty names to finite numbers")
    return source_ids


def validate_case(data: object) -> None:
    """Validate a case or raise ValueError for malformed material."""
    case = _object(data, "case")
    version = case.get("version")
    if type(version) is not int or version != 1:
        raise ValueError("case.version must be 1")
    if not _valid_case_id(case.get("id")):
        raise ValueError("case.id must be a valid case identifier")
    use = case.get("use")
    if use not in ("demo", "lesson"):
        raise ValueError("case.use must be demo or lesson")
    if use == "lesson" and case.get("verified") is not True:
        raise ValueError("lessons require case.verified to be true")

    source_ids = _validate_sources(case.get("sources"))
    _text_fields(case, "case", "hint")
    opening = _object(case.get("opening"), "case.opening")
    _text_fields(opening, "case.opening", "background", "question")

    reveal = _object(case.get("reveal"), "case.reveal")
    evidence = _text_list(reveal.get("evidence"), "case.reveal.evidence")
    if not source_ids.issuperset(evidence) or len(set(evidence)) != len(evidence):
        raise ValueError("case.reveal.evidence must reference unique IDs in case.sources")
    _text_fields(reveal, "case.reveal", "result", "reconstruction")
    worked_example = _object(reveal.get("math"), "case.reveal.math")
    _text_fields(worked_example, "case.reveal.math", "old", "obstacle", "tool", "worked", "limit")
    _text_list(reveal.get("rubric"), "case.reveal.rubric")

    transfer = _object(case.get("transfer"), "case.transfer")
    if transfer.get("kind") != "hypothetical":
        raise ValueError("case.transfer.kind must be hypothetical")
    _text_fields(transfer, "case.transfer", "background", "question", "hint")
    _text_list(transfer.get("rubric"), "case.transfer.rubric")

    pattern = _object(case.get("pattern"), "case.pattern")
    if pattern.get("status") != "candidate":
        raise ValueError("case.pattern.status must be candidate")
    _text_fields(pattern, "case.pattern", "claim", "limit", "next")


def load_case(case_id: str) -> dict:
    """Load a case from the bundled resources."""
    if not _valid_case_id(case_id):
        raise ValueError("invalid case identifier")
    resource = files(__package__).joinpath("assets", "cases", f"{case_id}.json")
    try:
        data = json.loads(resource.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("unknown bundled case") from None
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError("could not read bundled case") from None
    validate_case(data)
    if data["id"] != case_id:
        raise ValueError("bundled case identifier does not match its resource name")
    return data
