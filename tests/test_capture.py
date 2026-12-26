"""Local capture CLI state and archive contracts using temporary sample vaults."""
import io
import json
import os
import sys
import time
from pathlib import Path

import pytest

from hydrolitagent.topics import cli as topics
from hydrolitagent.topics.config import load_refs


@pytest.fixture
def vault(tmp_path, monkeypatch, capsys, request_data):
    root = (tmp_path / "vault").resolve()
    root.mkdir()
    state = tmp_path / "capture-state"
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_STATE", str(state))
    monkeypatch.delenv("HYDROLITAGENT_CAPTURE_AUTO_EXACT", raising=False)
    monkeypatch.delenv("HYDROLITAGENT_CAPTURE_OWNER", raising=False)
    for key in tuple(os.environ):
        if key.startswith("HERMES_") or key == "MYLIBRARY_GATEWAY":
            monkeypatch.delenv(key)
    for slug, title, extra in (
        ("flood", request_data["source"]["title"], []),
        ("radar", request_data["source"]["passages"][0]["text"], ["--path", "learning/radar"]),
    ):
        assert topics.main(["new", slug, "--title", title, "--vault", str(root), "--json", *extra]) == 0
    capsys.readouterr()
    return root


@pytest.fixture
def request_data():
    return {
        "schema_version": 1,
        "request_id": "msg1",
        "source": {
            "url": "https://Example.org/paper?x=2&utm_source=mobile",
            "title": "山洪预警与雷达",
            "coverage": "excerpt",
            "passages": [{"id": "p3", "text": "采用雷达估计暴雨强度。"}],
        },
        "note": {"summary": "用雷达估计暴雨。", "citations": ["p3"], "limits": "未读全文"},
    }


@pytest.fixture
def run(vault, monkeypatch, capsys):
    from hydrolitagent.capture.cli import main

    def invoke(operation, payload, *args, error=None):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload, ensure_ascii=False)))
        code = main([operation, "--vault", str(vault), "--json", "--input", "-", *args])
        result = json.loads(capsys.readouterr().out)
        assert code == (2 if error else 0), result
        assert result["ok"] == (not error)
        if error:
            assert result["error"] == error, result
        return result
    return invoke



def snapshot(root):
    return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def reply(request_id="msg1"):
    return {"request_id": request_id, "slug": "flood"}



def test_local_roundtrip_preview_repeat_read_and_edit(vault, run, request_data, monkeypatch):
    before = snapshot(vault)
    plan = run("prepare", request_data)
    assert {c["slug"] for c in plan["candidates"]} == {"flood", "radar"}
    assert plan["status"] == "needs_choice"
    assert request_data["source"]["title"] in plan["message"]
    assert request_data["note"]["summary"] in plan["message"]
    answer = {"request_id": "msg1", "slug": "radar"}
    assert run("commit", answer, "--dry-run")["status"] == "preview"
    assert before == snapshot(vault)
    saved = run("commit", answer)
    assert saved["sync"] == "unverified" and saved["status"] == "saved"
    path = vault / saved["note"]
    assert path.parent == vault / "sources/web"
    text = path.read_text(encoding="utf-8")
    assert "用雷达" in text and "p3" in text and "未读全文" in text
    refs = vault / "learning/radar/refs.toml"
    assert len(load_refs(refs)[0]) == 2
    assert path.name in (vault / "topics/_generated/radar.md").read_text(encoding="utf-8")
    path.write_text(text + "人工修订", encoding="utf-8")
    after = snapshot(vault)
    assert run("commit", answer)["status"] == "already_saved"
    run("commit", {"request_id": "msg1", "slug": "flood"}, error="CHOICE_CONFLICT")
    url = "https://example.org/paper?x=2"
    assert "人工修订" in run("read", {"url": url})["markdown"]
    assert run("read", {"url": url + "3"})["status"] == "not_found"
    request_data["source"]["url"] = url
    request_data["request_id"] = "msg2"
    assert run("prepare", request_data)["status"] == "already_saved"
    assert snapshot(vault) == after


def test_nil_and_no_content(vault, run, request_data):
    before = snapshot(vault)
    source = request_data["source"]
    source.update(title="海底地质", coverage="title", passages=[])
    request_data.pop("note")
    plan = run("prepare", request_data)
    assert not plan["candidates"] and plan["status"] == "title_only"
    assert request_data["source"]["title"] in plan["message"]
    assert snapshot(vault) == before


def test_local_request_cancel_and_expiry(vault, run, request_data, monkeypatch):
    before = snapshot(vault)
    run("prepare", request_data)
    run("commit", {"request_id": "msg1", "choice": 9}, error="CHOICE_INVALID")
    run("cancel", {"request_id": "msg1"})
    run("commit", {"request_id": "msg1", "choice": 1}, error="REQUEST_CANCELLED")
    second = dict(request_data, request_id="msg2")
    second["source"]["url"] = "https://example.org/second"
    run("prepare", second)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 86400)
    run("commit", {"request_id": "msg2", "choice": 1}, error="REQUEST_EXPIRED")
    assert snapshot(vault) == before

def test_multiple_questions_require_explicit_request_id(run, request_data):
    run("prepare", request_data)
    second = dict(request_data, request_id="msg2")
    second["source"]["url"] = "https://example.org/second"
    run("prepare", second)
    run("commit", {"choice": 1}, error="REQUEST_AMBIGUOUS")
    assert run("commit", {"request_id": "msg1", "slug": "flood"})["slug"] == "flood"

def test_request_collision_and_catalog_change(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    request_data["source"]["url"] = "https://example.org/other"
    run("prepare", request_data, error="REQUEST_CONFLICT")
    (vault / "topics/flood/index.md").write_text("# Changed", encoding="utf-8")
    run("commit", {"request_id": "msg1", "slug": "flood"}, error="CATALOG_CHANGED")
    assert not (vault / "sources").exists()


def test_reject_invalid_source_and_evidence(run, request_data):
    run("prepare", [], error="INVALID_INPUT")
    run("prepare", dict(request_data, note={"summary": "x", "citations": ["p4"]}),
        error="INVALID_CITATION")
    for url in ("file:///private", "https://user:pass@example.org", "https://a\nb.com"):
        request_data["source"]["url"] = url
        run("prepare", request_data, error="INVALID_URL")

def test_redirect_and_unconfirmed_vault(run, vault, request_data, monkeypatch):
    from hydrolitagent.topics import vault as vaults
    run("prepare", request_data)
    answer = reply()
    with monkeypatch.context() as patch:
        patch.setattr(vaults, "resolve", lambda *a: vaults.Choice(vault, "fallback"))
        run("commit", answer, error="VAULT_SELECTION_REQUIRED")
    outside = vault.parent / "outside"
    outside.mkdir()
    try:
        (vault / "sources").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink not supported")
    run("commit", answer, error="PATH_OUTSIDE_VAULT")
    assert not list(outside.iterdir())


def test_resume_after_index_failure(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    answer = reply()
    with monkeypatch.context() as patch:
        patch.setattr(topics, "build", lambda *a, **kw: {"ok": False})
        err = run("commit", answer, error="INDEX_FAILED")
        assert err["reference"] == "saved" and err["index"] == "failed"
    again = run("prepare", dict(request_data, request_id="retry"))
    assert again["status"] == "incomplete" and again["request_id"] == "msg1"
    assert run("commit", answer)["status"] == "saved"
    assert len(load_refs(vault / "topics/flood/refs.toml")[0]) == 2


def test_explicit_local_topic(run, request_data):
    request_data["topic"] = "radar"
    assert run("prepare", request_data)["status"] == "needs_choice"
    assert run("commit", {"request_id": "msg1", "slug": "radar"})["slug"] == "radar"

def test_exact_opt_in_and_read_only_prepare(run, request_data, vault, monkeypatch):
    from hydrolitagent.topics.search import catalog

    request_data["source"]["title"] = next(
        entry.mapping.title for entry in catalog(vault) if entry.mapping.slug == "flood"
    )
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_AUTO_EXACT", "1")
    assert run("prepare", request_data, "--dry-run")["status"] == "ready"
    assert not (vault.parent / "capture-state").exists()
    assert run("prepare", request_data)["status"] == "ready"
    assert run("commit", {"request_id": "msg1", "slug": "flood"})["status"] == "saved"


@pytest.mark.parametrize("action", ["commit", "cancel"])
def test_request_id_replay_does_not_take_new_task(vault, run, request_data, action):
    run("prepare", request_data)
    params = reply() if action == "commit" else {"request_id": "msg1"}
    run(action, params)
    second = dict(request_data, request_id="msg2")
    second["source"]["url"] = "https://example.com/new"
    run("prepare", second)
    before = snapshot(vault)
    assert run(action, params)["request_id"] == "msg1"
    assert snapshot(vault) == before
    assert run("commit", reply("msg2"))["request_id"] == "msg2"

def test_note_can_be_linked_to_another_topic(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    saved = run("commit", {"request_id": "msg1", "slug": "flood"})
    note = vault / saved["note"]
    note.write_text("我的修订", encoding="utf-8")
    again = dict(request_data, request_id="more", topic="radar")
    assert run("prepare", again)["status"] == "needs_choice"
    run("commit", {"request_id": "more", "slug": "radar"})
    assert note.read_text(encoding="utf-8") == "我的修订"
    assert len(list(note.parent.glob("*.md"))) == 1
    assert len(load_refs(vault / "learning/radar/refs.toml")[0]) == 2


def test_uppercase_url_preserves_parseable_refs(run, request_data, vault, monkeypatch):
    request_data["source"]["url"] = "HTTPS://example.org/A"
    run("prepare", request_data)
    run("commit", {"request_id": "msg1", "slug": "flood"})
    assert load_refs(vault / "topics/flood/refs.toml")[0][0].value == "https://example.org/A"


def test_refs_edit_during_publish_is_preserved(run, request_data, vault, monkeypatch):
    from hydrolitagent.capture import archive
    run("prepare", request_data)
    original = archive._create_note
    path = vault / "topics/flood/refs.toml"

    def concurrent_edit(*args):
        original(*args)
        path.write_text("# 人工调整", encoding="utf-8")
    monkeypatch.setattr(archive, "_create_note", concurrent_edit)
    run("commit", {"request_id": "msg1", "slug": "flood"}, error="REFS_CHANGED")
    assert path.read_text(encoding="utf-8") == "# 人工调整"


def test_two_prepares_same_source_keep_first_note(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    request_data["note"]["summary"] = "并发生成的第二份"
    run("prepare", dict(request_data, request_id="msg2"))
    first = run("commit", reply())
    assert run("commit", {"request_id": "msg2", "slug": "flood"})["status"] == "already_saved"
    assert "第二份" not in (vault / first["note"]).read_text(encoding="utf-8")
    assert run("prepare", dict(request_data, request_id="third"))["status"] == "already_saved"


def test_release_interrupted_job_and_repair_after_catalog_change(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    with monkeypatch.context() as patch:
        patch.setattr(topics, "build", lambda *a, **kw: {"ok": False})
        run("commit", {"request_id": "msg1", "slug": "flood"}, error="INDEX_FAILED")
    (vault / "topics/flood/index.md").write_text("# 山洪预警（变更）", encoding="utf-8")
    before = snapshot(vault)
    assert run("cancel", {"request_id": "msg1"})["status"] == "released"
    assert snapshot(vault) == before
    request_data["note"]["summary"] = "另一份草稿"
    run("prepare", dict(request_data, request_id="reprepare"))
    saved = run("commit", {"request_id": "reprepare", "slug": "flood"})
    assert "另一份草稿" not in (vault / saved["note"]).read_text(encoding="utf-8")


@pytest.mark.parametrize("field", ["title", "url"])
def test_reject_control_characters_in_toml_fields(field, run, request_data):
    request_data["source"][field] += "\x7f"
    run("prepare", request_data, error="INVALID_URL" if field == "url" else "INVALID_INPUT")


def test_hash_route_is_not_a_section_anchor():
    from hydrolitagent.capture.source import source_id
    root = "https://example.org/"
    assert source_id(root + "#/article/1") != source_id(root + "#/article/2")
    assert source_id(root + "#!/a") != source_id(root + "#!/b")
    assert source_id(root + "#section") == source_id(root)



@pytest.mark.parametrize("operation", ["prepare", "commit", "cancel", "read", "doctor", "sync"])
@pytest.mark.parametrize(
    "key,value",
    [
        ("HERMES_HOME", ""),
        ("HERMES_PROFILE", ""),
        ("HERMES_SESSION_ID", ""),
        ("HERMES_SESSION_UNRELATED", ""),
        ("MYLIBRARY_GATEWAY", "1"),
    ],
)
def test_gateway_environment_refuses_every_capture_operation_before_io(
    vault, monkeypatch, capsys, operation, key, value
):
    from hydrolitagent.capture.cli import main

    state = Path(os.environ["HYDROLITAGENT_CAPTURE_STATE"])
    before = snapshot(vault)
    monkeypatch.setenv(key, value)
    missing = vault.parent / "not-read.json"
    code = main([
        operation,
        "--vault",
        str(vault),
        "--json",
        "--input",
        str(missing),
    ])
    result = json.loads(capsys.readouterr().out)
    assert code == 2 and result["exit_code"] == 2
    assert result["error"] == "GATEWAY_MCP_REQUIRED"
    assert "MCP" in result.get("message", "")
    assert snapshot(vault) == before
    assert not list(state.glob("*")) if state.exists() else True


def test_retired_capture_flag_is_hidden_and_rejected(capsys):
    from hydrolitagent.capture.cli import main

    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    help_text = capsys.readouterr().out
    assert help_exit.value.code == 0
    assert "--hermes" not in help_text
    with pytest.raises(SystemExit) as flag_exit:
        main(["prepare", "--hermes", "--json"])
    assert flag_exit.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
