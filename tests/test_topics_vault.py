"""CLI contracts for first use and local-only topic vault selection."""
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from hydrolitagent import _config as cfg
from hydrolitagent.topics import cli

ENV = "HYDROLITAGENT_TOPICS_VAULT"
NEW = ("new", "demo", "--title", "示例")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    # Refuse to touch a real profile if shared fixtures are accidentally disabled.
    assert Path.home().is_relative_to(tmp_path)
    assert cfg.DEFAULT_PATHS_CONFIG.is_relative_to(tmp_path)
    Path.home().mkdir(exist_ok=True)
    monkeypatch.chdir(tmp_path)
    cfg.DEFAULT_PATHS_CONFIG.write_text('[literature]\nroot = "outputs"\n')
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("unexpected prompt"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)


def invoke(capsys, *args, code=0):
    rc = cli.main([*map(str, args), "--json"])
    out = capsys.readouterr()
    assert rc == code, out
    return json.loads(out.out)


def tty(monkeypatch, answer):
    for stream in (sys.stdin, sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    responses = iter([answer])
    monkeypatch.setattr("builtins.input", lambda *a: next(responses))


@pytest.mark.parametrize("args", [NEW, ("build",), ("add", "demo", "https://example.org"),
                                  ("remove", "demo", "doc.md")])
def test_existing_outputs_is_not_consent(tmp_path, capsys, args):
    out = tmp_path / "outputs"
    (out / "topics/previous").mkdir(parents=True)
    (out / "topics/previous/mapping.toml").write_text('topic = "previous"\ntitle = "Previous"\n')
    before = set(tmp_path.rglob("*"))
    report = invoke(capsys, *args, code=2)
    assert report["error"] == "VAULT_SELECTION_REQUIRED"
    assert report["vault_status"]["confirmed"] is False
    assert set(tmp_path.rglob("*")) == before


def test_redirected_stdin_without_json(tmp_path, capsys):
    assert cli.main(list(NEW)) == 2
    assert "VAULT_SELECTION_REQUIRED" in capsys.readouterr().err
    assert not (tmp_path / "outputs").exists()


def test_read_and_preview_never_save(tmp_path, monkeypatch, capsys):
    for stream in (sys.stdin, sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    before = set(tmp_path.rglob("*"))
    for args in [("list",), (*NEW, "--dry-run"), ("build", "--dry-run")]:
        assert cli.main(list(args)) == 0
        capsys.readouterr()
    assert invoke(capsys, *NEW, code=2)["error"] == "VAULT_SELECTION_REQUIRED"
    assert set(tmp_path.rglob("*")) == before


def test_cancel_no_writes(tmp_path, monkeypatch, capsys):
    tty(monkeypatch, "")
    before = set(tmp_path.rglob("*"))
    assert cli.main(list(NEW)) == 2
    assert "VAULT_CANCELLED" in capsys.readouterr().err
    assert set(tmp_path.rglob("*")) == before


@pytest.mark.parametrize("local", [True, False])
def test_prompt_once_then_show_actual_target(tmp_path, monkeypatch, capsys, local):
    dest = tmp_path / ("outputs" if local else "云端 库")
    if not local:
        dest.mkdir()
    tty(monkeypatch, "1" if local else str(dest))
    assert cli.main(list(NEW)) == 0
    capsys.readouterr()
    assert cli.main(["build"]) == 0
    result = capsys.readouterr()
    assert str(dest) in result.out + result.err
    assert (dest / "topics/demo/index.md").is_file()
    assert invoke(capsys, "config", "show")["source"] == "saved"


def test_priority_and_clear(tmp_path, monkeypatch, capsys):
    def check(path, source):
        state = invoke(capsys, "config", "show")
        assert state["vault"] == str(path)
        assert state["source"] == source
        assert state["confirmed"] is (source != "fallback")
        assert state["available"] is True and not state["issue"]

    output, custom, generic, lit, saved, env, explicit = [
        tmp_path / s for s in ("outputs", "custom", "generic", "lit", "saved", "env", "explicit")
    ]
    for p in (output, custom, generic, lit, saved, env, explicit):
        p.mkdir()
    check(output, "fallback")
    cfg.DEFAULT_PATHS_CONFIG.write_text('[literature]\nroot = "custom"\n')
    check(custom, "literature_config")
    monkeypatch.setenv(cfg.ROOT_ENV, str(generic))
    check(generic, cfg.ROOT_ENV)
    monkeypatch.setenv(cfg.LITERATURE_ROOT_ENV, str(lit))
    check(lit, cfg.LITERATURE_ROOT_ENV)
    invoke(capsys, "config", "set-vault", saved)
    check(saved, "saved")
    monkeypatch.setenv(ENV, str(env))
    check(env, ENV)
    report = invoke(capsys, *NEW, "--vault", explicit)
    assert report["vault_status"]["source"] == "argument"
    assert (explicit / "topics/demo/index.md").is_file()
    assert cfg.resolve_literature_root() == lit
    check(env, ENV)
    monkeypatch.delenv(ENV)
    check(saved, "saved")
    invoke(capsys, "config", "unset-vault")
    check(lit, cfg.LITERATURE_ROOT_ENV)


@pytest.mark.parametrize("issue", ["missing", "readonly", "offline"])
def test_unavailable_never_falls_back(tmp_path, monkeypatch, capsys, issue):
    dest = tmp_path / "vault"
    marker = dest / ".obsidian"
    marker.mkdir(parents=True)
    invoke(capsys, "config", "set-vault", dest)
    if issue == "missing":
        dest.rename(tmp_path / "disconnected")
    elif issue == "offline":
        marker.rename(dest / "offline")
    else:
        original = os.access
        monkeypatch.setattr(os, "access", lambda p, mode: False if Path(p) == dest else original(p, mode))
    state = invoke(capsys, "config", "show")
    assert not state["available"] and state["confirmed"] and state["issue"]
    before = set(tmp_path.rglob("*"))
    invoke(capsys, *NEW, code=2)
    if issue == "offline":
        invoke(capsys, "list", code=2)
    assert set(tmp_path.rglob("*")) == before


def test_source_only_migration(tmp_path, capsys):
    src, dest = tmp_path / "outputs", tmp_path / "Obsidian"
    src.mkdir()
    dest.mkdir()
    invoke(capsys, *NEW, "--vault", src)
    for name in ("first", "second", "third", "fourth"):
        invoke(capsys, "new", name, "--title", name, "--vault", dest)
    old = {p: p.read_bytes() for p in dest.rglob("*") if p.is_file()
           and p.name not in ("_topics.md", "_topics.json", ".topics-layer.json")}
    folder = src / "topics/demo"
    (folder / "materials").mkdir(exist_ok=True)
    (folder / "materials/note.md").write_text("note")
    original = {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    invoke(capsys, "config", "set-vault", dest)
    shutil.copytree(folder, dest / "topics/demo")
    invoke(capsys, "build", "--topic", "demo")
    assert {item["slug"] for item in invoke(capsys, "list")["topics"]} == {
        "first", "second", "third", "fourth", "demo",
    }
    for path in folder.rglob("*"):
        if path.is_file():
            assert (dest / path.relative_to(src)).read_bytes() == path.read_bytes()
    assert len(invoke(capsys, "list", "--vault", src)["topics"]) == 1
    assert all(p.read_bytes() == raw for p, raw in {**old, **original}.items())
    assert "note.md" in (dest / "topics/_generated/demo.md").read_text(encoding="utf-8")


def symlink(path, target, directory=True):
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")


@pytest.mark.parametrize("operation", ["new", "add", "remove", "saved"])
def test_redirected_write_is_blocked(tmp_path, capsys, operation):
    vault, outside = tmp_path / "vault", tmp_path / "outside"
    outside.mkdir()
    vault.mkdir()
    if operation == "saved":
        invoke(capsys, "config", "set-vault", vault)
        vault.rename(tmp_path / "offline")
        symlink(vault, outside)
        args = NEW
    elif operation == "new":
        (vault / "topics").mkdir()
        symlink(vault / "topics/demo", outside)
        args = (*NEW, "--vault", vault)
    else:
        invoke(capsys, *NEW, "--vault", vault)
        materials = vault / "topics/demo/materials"
        materials.mkdir(exist_ok=True)
        if operation == "add":
            source = tmp_path / "article.md"
            source.write_text("original")
            symlink(materials / source.name, outside / source.name, directory=False)
            args = ("add", "demo", source, "--vault", vault)
        else:
            (materials / "note.md").write_text("important")
            symlink(vault / ".trash", outside)
            args = ("remove", "demo", "note.md", "--vault", vault)
    invoke(capsys, *args, code=2)
    assert not list(outside.iterdir())
    if operation == "remove":
        assert (materials / "note.md").read_text() == "important"


def test_external_materials_and_dangling_destination(tmp_path, capsys):
    vault, outside = tmp_path / "vault", tmp_path / "outside"
    vault.mkdir()
    outside.mkdir()
    invoke(capsys, *NEW, "--vault", vault)
    folder = vault / "topics/demo"
    source = tmp_path / "article.md"
    source.write_text("original")
    symlink(folder / "materials", outside)
    symlink(folder / source.name, outside / source.name, directory=False)
    invoke(capsys, "add", "demo", source, "--dest", ".", "--vault", vault, code=2)
    assert not list(outside.iterdir())


def test_local_outputs_dangling_link_never_creates_target(tmp_path, capsys, monkeypatch):
    missing = tmp_path / "unmounted"
    symlink(tmp_path / "outputs", missing)
    tty(monkeypatch, "1")
    assert cli.main(list(NEW)) == 2
    capsys.readouterr()
    assert not missing.exists()


def test_discover_obsidian(tmp_path, monkeypatch, capsys):
    home = Path.home()
    base = home / "Library/Application Support" if sys.platform == "darwin" else home
    registry = base / "obsidian/obsidian.json"
    registry.parent.mkdir(parents=True)
    library = tmp_path / "Library"
    (library / ".obsidian").mkdir(parents=True)
    unmounted = tmp_path / "offline"
    unmounted.mkdir()
    registry.write_text(json.dumps({"vaults": {
        "abc": {"path": str(library)}, "def": {"path": str(unmounted)},
    }}))
    state = invoke(capsys, "config", "show")
    assert str(unmounted) not in state["candidates"]
    assert str(library) in state["candidates"]
    tty(monkeypatch, "2")
    assert cli.main(list(NEW)) == 0
    assert str(library) in capsys.readouterr().err
    assert invoke(capsys, "config", "show")["vault"] == str(library)
    assert (library / "topics/demo/index.md").is_file()


def test_broken_preference_does_not_use_literature(tmp_path, monkeypatch, capsys):
    pref = Path.home() / ".config/hydrolitagent/topics.json"
    pref.parent.mkdir(parents=True)
    pref.write_bytes(b"\xff")
    monkeypatch.setenv(cfg.ROOT_ENV, str(tmp_path))
    report = invoke(capsys, *NEW, code=2)
    assert report["error"] == "VAULT_CONFIG_INVALID"
    assert not (tmp_path / "topics").exists()
    assert pref.read_bytes() == b"\xff"


def test_dotenv_scope_and_process_precedence(tmp_path, monkeypatch, capsys):
    dest = tmp_path / "obsidian"
    dest.mkdir()
    (tmp_path / ".env").write_text(f"{ENV}={dest}\n", encoding="utf-8")
    assert invoke(capsys, "config", "show")["vault"] == str(dest)
    monkeypatch.setenv(ENV, str(tmp_path))
    assert invoke(capsys, "config", "show")["vault"] == str(tmp_path)
    assert cfg.resolve_literature_root() == tmp_path / "outputs"


def test_relative_topic_env_uses_project_root(tmp_path, monkeypatch, capsys):
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.chdir(other)
    monkeypatch.setenv(ENV, "vault")
    assert invoke(capsys, "config", "show")["vault"] == str(tmp_path / "vault")


def test_first_use_machine_readable_candidates(capsys):
    state = invoke(capsys, "config", "show")
    assert state["confirmed"] is False
    assert isinstance(state["candidates"], list)


def test_saved_loop_is_reported_without_traceback(tmp_path, capsys):
    library = tmp_path / "library"
    library.mkdir()
    invoke(capsys, "config", "set-vault", library)
    library.rename(tmp_path / "unmounted")
    symlink(library, library)
    invoke(capsys, *NEW, code=2)
    assert not (tmp_path / "outputs").exists()


def test_explicit_legacy_outputs_is_confirmed(tmp_path, monkeypatch, capsys):
    out = tmp_path / "outputs"
    out.mkdir()
    monkeypatch.setenv(cfg.LITERATURE_ROOT_ENV, str(out))
    assert invoke(capsys, *NEW)["vault_status"]["confirmed"] is True
    assert (out / "topics/demo/index.md").is_file()


def test_set_vault_reports_env_override(tmp_path, monkeypatch, capsys):
    dest = tmp_path / "saved"
    dest.mkdir()
    monkeypatch.setenv(ENV, str(tmp_path))
    report = invoke(capsys, "config", "set-vault", dest)
    assert report["vault"] == str(tmp_path)
    assert report["saved_vault"] == str(dest)


@pytest.mark.parametrize("kind", ["missing-user", "loop"])
def test_invalid_argument_is_json_error(tmp_path, capsys, kind):
    path = "~__nonexistent_username__"
    if kind == "loop":
        path = tmp_path / "loop"
        symlink(path, path)
    assert invoke(capsys, "config", "show", "--vault", path, code=2)["error"]


def test_local_outputs_initialization_once_only(tmp_path, capsys):
    out = tmp_path / "outputs"
    args = ("config", "set-vault", "--local-outputs")
    assert invoke(capsys, *args)["vault"] == str(out)
    assert out.is_dir()
    out.rename(tmp_path / "offline")
    invoke(capsys, *args, code=2)
    assert not out.exists()


def test_legacy_env_loop_returns_json(tmp_path, monkeypatch, capsys):
    link = tmp_path / "loop"
    symlink(link, link)
    monkeypatch.setenv(cfg.LITERATURE_ROOT_ENV, str(link))
    assert invoke(capsys, *NEW, code=2)["error"]


def test_shared_agent_entry_is_visible_to_git():
    import subprocess

    repo = Path(__file__).resolve().parents[1]
    if not (repo / ".git").exists():
        pytest.skip("checkout required")
    assert (repo / "AGENTS.md").is_file()
    result = subprocess.run(["git", "check-ignore", "AGENTS.md"], cwd=repo)
    assert result.returncode == 1
