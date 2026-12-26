"""Black-box tests of the installed hydrolitagent command's dispatch path."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hydrolitagent import _config
from hydrolitagent.cli import main
from hydrolitagent.topics import vault as topic_vault


REPO = Path(__file__).resolve().parents[1]
SYNTHETIC_CASE = REPO / "tests" / "fixtures" / "taste" / "synthetic-case.json"
ENTRY_POINT = "from hydrolitagent.cli import main; raise SystemExit(main())"


def _cli(cwd, *arguments, stdin=None):
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO), env.get("PYTHONPATH")]))
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-c", ENTRY_POINT, "taste", *arguments],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )


def _snapshot(root):
    return {
        path.relative_to(root).as_posix(): (path.read_bytes(), path.stat().st_mtime_ns) if path.is_file() else None
        for path in root.rglob("*")
    }


def test_taste_is_dispatched_by_the_main_cli(tmp_path):
    response = _cli(tmp_path, "--help")

    assert response.returncode == 0, response.stderr
    for command in ("start", "step", "validate", "sources"):
        assert command in response.stdout


@pytest.fixture
def run_taste(tmp_path):
    def run(*arguments, stdin=None, expected_exit=0):
        response = _cli(tmp_path, *arguments, stdin=stdin)
        assert response.returncode == expected_exit, response.stderr
        return json.loads(response.stdout), response.stdout + response.stderr

    return run


def test_cli_roundtrips_state_in_new_processes_without_writes(run_taste, tmp_path):
    before = _snapshot(tmp_path)
    opening, _ = run_taste("start", "--case", "case-001")
    assert set(opening) == {"state", "view"}
    assert opening["state"]["case_id"] == "case-001"
    assert opening["state"]["stage"] == "opening"
    assert set(opening["view"]) == {"background", "question"}

    hint, _ = run_taste("step", "--state", "-", "--event", "hint", stdin=json.dumps(opening["state"]))
    assert hint["state"]["opening_hint"] is True
    assert hint["state"]["transfer_hint"] is False
    assert set(hint["view"]) == {"hint"}

    reveal, _ = run_taste("step", "--state", json.dumps(hint["state"]), "--event", "skip")
    assert reveal["state"]["stage"] == "reveal"
    assert reveal["state"]["opening_skip"] is True
    assert set(reveal["view"]) == {"result", "reconstruction", "math", "rubric", "sources"}

    transfer, _ = run_taste("step", "--state", "-", "--event", "next", stdin=json.dumps(reveal["state"]))
    assert transfer["state"]["stage"] == "transfer"
    assert set(transfer["view"]) == {"background", "question"}

    ended, _ = run_taste("step", "--state", "-", "--event", "private", stdin=json.dumps(transfer["state"]))
    assert ended == {"state": None, "view": {"ended": True}}
    assert _snapshot(tmp_path) == before


def test_validate_reports_only_status_for_bundled_and_explicit_files(run_taste, tmp_path):
    local_case = tmp_path / "synthetic.json"
    local_case.write_bytes(SYNTHETIC_CASE.read_bytes())
    before = _snapshot(tmp_path)

    for arguments in (("--case", "case-001"), ("--file", str(local_case))):
        result, _ = run_taste("validate", *arguments)
        assert result == {"ok": True}

    assert _snapshot(tmp_path) == before


def test_sources_accepts_a_selected_topic_inside_the_explicit_vault(run_taste, tmp_path):
    vault = tmp_path / "synthetic-vault"
    topic = vault / "topics" / "synthetic-topic"
    card = vault / "cards" / "PAPER002" / "card_brief.md"
    topic.mkdir(parents=True)
    card.parent.mkdir(parents=True)
    (topic / "index.md").write_text("# Synthetic topic\n", encoding="utf-8")
    (topic / "mapping.toml").write_text('topic = "synthetic-topic"\ntitle = "Synthetic topic"\n', encoding="utf-8")
    (topic / "refs.toml").write_text(
        '[[ref]]\nkind = "file"\nvalue = "cards/PAPER002/card_brief.md"\n', encoding="utf-8"
    )
    card.write_text("Synthetic card body canary", encoding="utf-8")
    before = _snapshot(tmp_path)

    result, output = run_taste("sources", "--vault", str(vault), "--topic", "synthetic-topic")

    assert result == {"candidates": [{"key": "PAPER002", "kind": "brief"}], "warnings": []}
    assert "Synthetic card body canary" not in output
    assert _snapshot(tmp_path) == before


def _assert_safe_error(result, output, canary):
    assert set(result) == {"ok", "error"}
    assert result["ok"] is False
    assert isinstance(result["error"], str) and result["error"]
    assert canary not in output


@pytest.mark.parametrize("invalid_input", ["json", "event", "transition", "case", "file"])
def test_cli_rejects_bad_input_without_echoing_it(run_taste, tmp_path, invalid_input):
    canary = "synthetic-private-canary"
    opening, _ = run_taste("start", "--case", "case-001")
    state = opening["state"]
    if invalid_input == "file":
        private_file = tmp_path / f"{canary}.json"
        case = json.loads(SYNTHETIC_CASE.read_text(encoding="utf-8"))
        case.update(use="draft", verified=True)
        private_file.write_text(json.dumps(case), encoding="utf-8")
        arguments = ("validate", "--file", str(private_file))
    else:
        arguments = {
            "json": ("step", "--state", f"{{{canary}", "--event", "hint"),
            "event": ("step", "--state", json.dumps(state), "--event", canary),
            "transition": ("step", "--state", json.dumps(state), "--event", "next"),
            "case": ("start", "--case", canary),
        }[invalid_input]
    before = _snapshot(tmp_path)

    result, output = run_taste(*arguments, expected_exit=2)

    _assert_safe_error(result, output, canary)
    assert _snapshot(tmp_path) == before


def _source_topic(vault):
    topic = vault / "topics" / "cs-conference-papers"
    topic.mkdir(parents=True)
    (topic / "index.md").write_text("# Synthetic topic\n", encoding="utf-8")
    (topic / "mapping.toml").write_text(
        'topic = "cs-conference-papers"\ntitle = "Synthetic topic"\n', encoding="utf-8"
    )
    return topic


def _call_main(monkeypatch, capsys, *arguments):
    monkeypatch.setattr(sys, "argv", ["hydrolitagent", "taste", *arguments])
    with pytest.raises(SystemExit) as exit_status:
        main()
    output = capsys.readouterr()
    return exit_status.value.code, json.loads(output.out), output.out + output.err


@pytest.fixture
def source_preferences(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    config = root / "profile" / "topics.json"
    monkeypatch.setattr(_config, "PROJECT_ROOT", root)
    monkeypatch.setattr(topic_vault, "preference", lambda: config)
    monkeypatch.delenv(topic_vault.ENV, raising=False)
    monkeypatch.setenv(_config.LITERATURE_ROOT_ENV, str(root / "literature"))
    return config


def test_sources_share_topic_vault_selection_without_writing(source_preferences, tmp_path, monkeypatch, capsys):
    root = tmp_path.resolve()
    for name in ("saved", "dotenv", "environment", "argument"):
        topic = _source_topic(root / name)
        card = root / name / "cards" / name / "card.md"
        card.parent.mkdir(parents=True)
        card.write_text("Synthetic card", encoding="utf-8")
        (topic / "refs.toml").write_text(
            f'[[ref]]\nkind = "file"\nvalue = "cards/{name}/card.md"\n', encoding="utf-8"
        )
    topic_vault.remember(root / "saved")
    original = source_preferences.read_bytes()

    def check(name, *args):
        before = _snapshot(root)
        status, result, _ = _call_main(monkeypatch, capsys, "sources", *args)
        assert status == 0
        assert result["candidates"] == [{"key": name, "kind": "card"}]
        assert _snapshot(root) == before
        assert source_preferences.read_bytes() == original

    check("saved")
    (root / ".env").write_text(f"{topic_vault.ENV}=dotenv\n", encoding="utf-8")
    check("dotenv")
    monkeypatch.setenv(topic_vault.ENV, "environment")
    check("environment")
    check("argument", "--vault", str(root / "argument"))


@pytest.mark.parametrize("kind", ["invalid", "offline", "missing_marker"])
def test_sources_never_fall_back_from_unusable_preference(
    source_preferences, tmp_path, monkeypatch, capsys, kind
):
    root = tmp_path.resolve()
    _source_topic(root / "literature")
    saved = root / "saved"
    if kind == "missing_marker":
        _source_topic(saved)
    source_preferences.parent.mkdir()
    source_preferences.write_text(
        "{" if kind == "invalid" else json.dumps({"vault": str(saved), "obsidian": True}),
        encoding="utf-8",
    )
    before = _snapshot(root)
    status, result, output = _call_main(monkeypatch, capsys, "sources")
    assert (status, result) == (2, {"ok": False, "error": "SOURCE_DISCOVERY_FAILED"})
    assert str(root) not in output
    assert _snapshot(root) == before


@pytest.mark.parametrize("setting", [_config.LITERATURE_ROOT_ENV, topic_vault.ENV])
def test_configured_relative_vault_cannot_bypass_redirect_checks(
    tmp_path, monkeypatch, capsys, source_preferences, setting
):
    project = tmp_path / "synthetic-project"
    alias = project / "synthetic-junction-canary"
    alias.mkdir(parents=True)
    target = tmp_path / "synthetic-target-canary"
    topic = _source_topic(target)
    refs = topic / "refs.toml"
    refs.write_text('[[ref]]\nkind = "file"\nvalue = "cards/PAPER001/card.md"\n', encoding="utf-8")
    card = target / "cards" / "PAPER001" / "card.md"
    card.parent.mkdir(parents=True)
    card.write_text("Synthetic target card", encoding="utf-8")
    before = _snapshot(tmp_path)
    monkeypatch.setattr(_config, "PROJECT_ROOT", project)
    monkeypatch.setenv(setting, alias.name)
    monkeypatch.chdir(tmp_path)
    resolve = Path.resolve
    is_junction = getattr(Path, "is_junction", lambda path: False)
    open_path = Path.open
    target_reads = []

    def resolve_junction(path, *args, **kwargs):
        if path.is_relative_to(alias):
            path = target / path.relative_to(alias)
        return resolve(path, *args, **kwargs)

    def opening(path, *args, **kwargs):
        if resolve_junction(path).is_relative_to(target):
            target_reads.append(path.name)
        return open_path(path, *args, **kwargs)

    with monkeypatch.context() as simulated:
        simulated.setattr(Path, "is_junction", lambda path: path == alias or is_junction(path), raising=False)
        simulated.setattr(Path, "resolve", resolve_junction)
        simulated.setattr(Path, "open", opening)
        explicit = _call_main(simulated, capsys, "sources", "--vault", str(alias))
        configured = _call_main(simulated, capsys, "sources")

    expected = (2, {"ok": False, "error": "SOURCE_REDIRECTED"})
    assert {"explicit": explicit[:2], "configured": configured[:2], "target_reads": target_reads} == {
        "explicit": expected,
        "configured": expected,
        "target_reads": [],
    }
    for _, result, output in (explicit, configured):
        for canary in (alias.name, target.name, "PAPER001"):
            _assert_safe_error(result, output, canary)
    assert _snapshot(tmp_path) == before


def test_sources_diagnostics_distinguish_redirects_outside_refs_and_malformed_config(tmp_path, monkeypatch, capsys):
    vault = tmp_path / "synthetic-vault-canary"
    topic = _source_topic(vault)
    refs = topic / "refs.toml"
    is_junction = getattr(Path, "is_junction", lambda path: False)
    reports = {}

    refs.write_text('[[ref]]\nkind = "file"\nvalue = "../outside-ref-canary.md"\n', encoding="utf-8")
    reports["outside"] = _call_main(monkeypatch, capsys, "sources", "--vault", str(vault))
    refs.write_text("malformed-ref-canary = [\n", encoding="utf-8")
    reports["malformed"] = _call_main(monkeypatch, capsys, "sources", "--vault", str(vault))
    with monkeypatch.context() as simulated:
        simulated.setattr(Path, "is_junction", lambda path: path == topic or is_junction(path), raising=False)
        reports["redirected"] = _call_main(simulated, capsys, "sources", "--vault", str(vault))

    assert {name: (status, report["error"]) for name, (status, report, _) in reports.items()} == {
        "outside": (2, "CARD_OUTSIDE"),
        "malformed": (2, "SOURCE_DISCOVERY_FAILED"),
        "redirected": (2, "SOURCE_REDIRECTED"),
    }
    for _, report, output in reports.values():
        for canary in (vault.name, "outside-ref-canary", "malformed-ref-canary"):
            _assert_safe_error(report, output, canary)
