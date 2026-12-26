"""Read-only discovery using real topic configuration in synthetic vaults."""

import builtins
import io
import json
import os
from pathlib import Path

import pytest

from hydrolitagent.taste import sources as sources_api

DEFAULT_TOPIC = "cs-conference-papers"


def test_public_discovery_api_is_available():
    assert callable(sources_api.discover)


def _write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8")
    return path


def _topic(root, slug=DEFAULT_TOPIC, folder=None):
    location = root / (folder or f"topics/{slug}")
    _write(location / "index.md", "# Synthetic topic\n")
    _write(location / "mapping.toml", f'topic = "{slug}"\ntitle = "Synthetic topic"\n')
    return location


def _refs(topic, *paths):
    return _write(topic / "refs.toml", "".join(f'[[ref]]\nkind = "file"\nvalue = "{path}"\n' for path in paths))


def _snapshot(root):
    return {
        path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
        for path in root.rglob("*")
    }


def _guard_open(monkeypatch, *paths):
    """Fail on content access through either the alias or the underlying path."""
    blocked = {path.resolve() for path in paths}

    def guard(original):
        def checked(file, *args, **kwargs):
            if not isinstance(file, int) and Path(os.fsdecode(file)).resolve() in blocked:
                pytest.fail("Discovery opened a card or redirected configuration file")
            return original(file, *args, **kwargs)

        return checked

    monkeypatch.setattr(builtins, "open", guard(builtins.open))
    monkeypatch.setattr(io, "open", guard(io.open))
    monkeypatch.setattr(os, "open", guard(os.open))


@pytest.mark.parametrize("registered", [False, True], ids=["default-folder", "registered-folder"])
def test_discovers_only_referenced_cards_without_opening_them(tmp_path, monkeypatch, registered):
    root = tmp_path / "vault"
    folder = "reading/conferences" if registered else None
    topic = _topic(root, folder=folder)
    if registered:
        _write(
            root / "topics" / "_registry.toml",
            f'schema_version = 1\n[[topics]]\nslug = "{DEFAULT_TOPIC}"\npath = "{folder}"\n',
        )
    unrelated = _topic(root, "other-topic")
    _refs(unrelated, "cards/OTHER999/card.md")
    references = [
        "cards/PAPER001/card_brief.md",
        "cards/PAPER001/card.md",
        "cards/PAPER002/card_brief.md",
        "notes/PAPER003/card.md",
    ]
    _refs(topic, *references)
    protected = [
        _write(root / ref, "Private synthetic canary body\n")
        for ref in [*references, "cards/OTHER999/card.md", "cards/UNREAD99/card.md"]
    ]
    protected.extend(unrelated / name for name in ("mapping.toml", "refs.toml"))
    before = _snapshot(tmp_path)

    with monkeypatch.context() as guard:
        _guard_open(guard, *protected)
        result = sources_api.discover(root)

    assert set(result) == {"candidates", "warnings"}
    assert sorted(result["candidates"], key=lambda item: item["key"]) == [
        {"key": "PAPER001", "kind": "card"},
        {"key": "PAPER002", "kind": "brief"},
    ]
    assert isinstance(result["warnings"], list)
    report = json.dumps(result)
    assert "Private synthetic canary" not in report
    assert root.as_posix() not in report
    assert _snapshot(tmp_path) == before


def test_explicit_topic_only_resolves_existing_file_targets(tmp_path):
    topic = _topic(tmp_path, "explicit-topic")
    _refs(topic, "cards/PAPER004/card.md", "cards/MISSING1/card.md", "cards/DIRECTRY/card.md")
    _write(tmp_path / "cards/PAPER004/card.md", "Synthetic content")
    (tmp_path / "cards/DIRECTRY/card.md").mkdir(parents=True)
    before = _snapshot(tmp_path)

    result = sources_api.discover(tmp_path, topic="explicit-topic")

    assert result["candidates"] == [{"key": "PAPER004", "kind": "card"}]
    assert result["warnings"]
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("topic", ["unknown-topic", "../private-topic"])
def test_bad_topic_is_rejected(tmp_path, topic):
    _topic(tmp_path)
    with pytest.raises(ValueError):
        sources_api.discover(tmp_path, topic=topic)


@pytest.mark.parametrize("config", ["registry", "mapping", "refs"])
def test_invalid_topic_configuration_is_rejected(tmp_path, config):
    topic = _topic(tmp_path)
    locations = {
        "registry": tmp_path / "topics" / "_registry.toml",
        "mapping": topic / "mapping.toml",
        "refs": topic / "refs.toml",
    }
    _write(locations[config], "invalid = [\n")
    before = _snapshot(tmp_path)

    with pytest.raises(ValueError):
        sources_api.discover(tmp_path)

    assert _snapshot(tmp_path) == before


def _link(alias, target, *, directory=False):
    alias.parent.mkdir(parents=True, exist_ok=True)
    try:
        if directory and os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(alias))
        else:
            alias.symlink_to(target, target_is_directory=directory)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"This environment cannot create the required redirect: {exc}")


def _assert_redirect_is_rejected(root):
    try:
        result = sources_api.discover(root)
    except ValueError:
        return
    assert result["candidates"] == []
    assert result["warnings"]


@pytest.mark.parametrize("target_location", ["inside", "outside"])
@pytest.mark.parametrize("redirect", ["refs", "card", "card-folder", "mapping"])
def test_redirected_input_is_rejected_before_open(tmp_path, monkeypatch, redirect, target_location):
    root = tmp_path / "vault"
    topic = _topic(root)
    destination = (root if target_location == "inside" else tmp_path) / "synthetic-destination"
    card_ref = "cards/PAPER005/card.md"
    if redirect == "refs":
        target = _refs(destination, card_ref)
        _link(topic / "refs.toml", target)
        _write(root / card_ref, "Synthetic card")
    elif redirect == "mapping":
        alias = topic / "mapping.toml"
        target = _write(destination / alias.name, alias.read_text(encoding="utf-8"))
        alias.unlink()
        _link(alias, target)
    else:
        _refs(topic, card_ref)
        target = _write(destination / "card.md", "Synthetic redirect canary")
        alias = root / card_ref
        if redirect == "card-folder":
            _link(alias.parent, target.parent, directory=True)
        else:
            _link(alias, target)
    before = _snapshot(tmp_path)

    with monkeypatch.context() as guard:
        _guard_open(guard, target)
        _assert_redirect_is_rejected(root)

    assert _snapshot(tmp_path) == before


def _simulate_redirect(monkeypatch, alias, *, junction=False):
    """Provide redirect metadata even where creating links is unavailable."""
    name = "is_junction" if junction else "is_symlink"
    original = getattr(Path, name, lambda path: False)

    def redirected(path):
        return path == alias or original(path)

    monkeypatch.setattr(Path, name, redirected, raising=False)


@pytest.mark.parametrize("redirect", ["refs", "card", "card-folder", "mapping"])
def test_redirect_metadata_blocks_discovery_even_without_link_privileges(tmp_path, monkeypatch, redirect):
    topic = _topic(tmp_path)
    card_ref = "cards/PAPER005/card.md"
    refs = _refs(topic, card_ref)
    card = _write(tmp_path / card_ref, "Synthetic card body")
    mapping = topic / "mapping.toml"
    blocked = {"refs": refs, "card": card, "card-folder": card, "mapping": mapping}[redirect]
    alias = card.parent if redirect == "card-folder" else blocked
    before = _snapshot(tmp_path)

    with monkeypatch.context() as guard:
        _simulate_redirect(guard, alias, junction=redirect == "card-folder")
        _guard_open(guard, blocked)
        _assert_redirect_is_rejected(tmp_path)

    assert _snapshot(tmp_path) == before


def test_unselected_redirected_topic_mapping_is_never_opened(tmp_path, monkeypatch):
    selected = _topic(tmp_path)
    _refs(selected, "cards/PAPER006/card_brief.md")
    _write(tmp_path / "cards" / "PAPER006" / "card_brief.md", "Synthetic card")
    unrelated = _topic(tmp_path, "unrelated-topic", folder="another/registered-topic")
    unrelated_mapping = unrelated / "mapping.toml"
    _write(
        tmp_path / "topics" / "_registry.toml",
        'schema_version = 1\n[[topics]]\nslug = "unrelated-topic"\npath = "another/registered-topic"\n',
    )
    before = _snapshot(tmp_path)

    with monkeypatch.context() as guard:
        _simulate_redirect(guard, unrelated, junction=True)
        _guard_open(guard, unrelated_mapping)
        result = sources_api.discover(tmp_path)

    assert result["candidates"] == [{"key": "PAPER006", "kind": "brief"}]
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("listable", [True, False])
def test_case_insensitive_lookup_preserves_directory_spelling(tmp_path, monkeypatch, listable):
    """Simulate a volume that accepts aliases but resolve() keeps the caller's spelling."""
    topic = _topic(tmp_path)
    actual = tmp_path / "cards" / "Paper007"
    card = _write(actual / "card.md", "Synthetic full card")
    brief = _write(actual / "card_brief.md", "Synthetic brief card")
    _refs(topic, "cards/paper007/card_brief.md", "cards/PAPER007/card.md")
    stat = Path.stat
    listdir = os.listdir

    def alias_stat(path, *args, **kwargs):
        if path.parent == actual.parent and path.name.lower() == "paper007":
            path = actual
        elif path.parent.parent == actual.parent and path.parent.name.lower() == "paper007":
            path = actual / path.name
        return stat(path, *args, **kwargs)

    def guarded_listdir(path):
        if not listable and path == actual.parent:
            raise PermissionError
        return listdir(path)

    monkeypatch.setattr(sources_api.sys, "platform", "darwin")
    monkeypatch.setattr(Path, "stat", alias_stat)
    monkeypatch.setattr(os, "listdir", guarded_listdir)
    _guard_open(monkeypatch, card, brief)
    result = sources_api.discover(tmp_path)
    if listable:
        assert result == {"candidates": [{"key": "Paper007", "kind": "card"}], "warnings": []}
    else:
        assert len(result["candidates"]) == 1
        assert result["candidates"][0]["kind"] == "card"
        assert result["warnings"] == [{"code": "CARD_NAMES_UNAVAILABLE"}]


def test_card_keys_follow_actual_directory_identity_on_this_filesystem(tmp_path):
    topic = _topic(tmp_path)
    _write(tmp_path / "cards" / "PAPER007" / "card.md", "Synthetic full card")
    alternate = tmp_path / "cards" / "paper007"
    aliases_same_directory = alternate.is_dir()
    _write(alternate / "card_brief.md", "Synthetic brief card")
    _refs(topic, "cards/paper007/card_brief.md", "cards/PAPER007/card.md")
    before = _snapshot(tmp_path)

    result = sources_api.discover(tmp_path)

    expected = [{"key": "PAPER007", "kind": "card"}]
    if not aliases_same_directory:
        expected.append({"key": "paper007", "kind": "brief"})
    assert sorted(result["candidates"], key=lambda item: item["key"]) == expected
    assert _snapshot(tmp_path) == before

    if aliases_same_directory:
        _refs(topic, "cards/paper007/card.md")
        assert sources_api.discover(tmp_path)["candidates"] == expected


@pytest.mark.parametrize("kind", ["file", " file "], ids=["exact-kind", "padded-kind"])
def test_outside_ref_has_its_own_sanitized_diagnostic(tmp_path, monkeypatch, kind):
    root = tmp_path / "vault"
    topic = _topic(root)
    outside = _write(tmp_path / "outside-canary.md", "Protected synthetic contents")
    _write(topic / "refs.toml", f'[[ref]]\nkind = "{kind}"\nvalue = "../outside-canary.md"\n')
    before = _snapshot(tmp_path)

    with monkeypatch.context() as guard:
        _guard_open(guard, outside)
        try:
            result = sources_api.discover(root)
        except ValueError as error:
            diagnostic = str(error)
            assert "outside" in diagnostic.lower()
        else:
            assert result["candidates"] == []
            assert any(warning.get("code") == "CARD_OUTSIDE" for warning in result["warnings"])
            diagnostic = json.dumps(result)

    assert outside.name not in diagnostic
    assert _snapshot(tmp_path) == before
