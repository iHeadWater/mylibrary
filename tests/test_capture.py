"""Mobile capture contracts. No network, real vault, model or Hermes required."""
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
def vault(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    root.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(tmp_path.resolve() / "data/profiles/daoyuan"))
    monkeypatch.setenv("HERMES_PROFILE", "daoyuan")
    monkeypatch.setenv("HERMES_SESSION_PROFILE", "daoyuan")
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_STATE", str(tmp_path / "private"))
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_OWNER", "feishu:owner")
    monkeypatch.delenv("HYDROLITAGENT_CAPTURE_AUTO_EXACT", raising=False)
    monkeypatch.setenv("HYDROLITAGENT_TOPICS_VAULT", str(root))
    for name, value in dict(PLATFORM="feishu", CHAT_TYPE="dm", USER_ID="owner",
                            CHAT_ID="chat", MESSAGE_ID="msg1").items():
        monkeypatch.setenv("HERMES_SESSION_" + name, value)
    for slug, title, extra in [("flood", "山洪预警", []), ("radar", "雷达降水", ["--path", "学习/雷达"])]:
        assert topics.main(["new", slug, "--title", title, "--json", *extra]) == 0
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
        code = main([operation, "--hermes", "--json", "--input", "-", *args])
        result = json.loads(capsys.readouterr().out)
        assert code == (2 if error else 0), result
        assert result["ok"] == (not error)
        if error:
            assert result["error"] == error, result
        return result
    return invoke


def snapshot(root):
    return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def reply(monkeypatch, choice=1):
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "response")
    return {"request_id": "msg1", "choice": choice}


def test_phone_roundtrip_preview_repeat_read_and_edit(vault, run, request_data, monkeypatch):
    before = snapshot(vault)
    plan = run("prepare", request_data)
    assert [c["slug"] for c in plan["candidates"]] == ["flood", "radar"]
    assert plan["status"] == "needs_choice"
    assert "用雷达" in plan["message"] and "雷达降水" in plan["message"]
    answer = reply(monkeypatch, 2)
    assert run("commit", answer, "--dry-run")["status"] == "preview"
    assert before == snapshot(vault)
    saved = run("commit", answer)
    assert saved["sync"] == "unverified" and saved["status"] == "saved"
    path = vault / saved["note"]
    assert path.parent == vault / "sources/web"
    text = path.read_text(encoding="utf-8")
    assert "用雷达" in text and "p3" in text and "未读全文" in text
    refs = vault / "学习/雷达/refs.toml"
    assert len(load_refs(refs)[0]) == 2
    assert path.name in (vault / "topics/_generated/radar.md").read_text(encoding="utf-8")
    path.write_text(text + "人工修订", encoding="utf-8")
    after = snapshot(vault)
    assert run("commit", answer)["status"] == "already_saved"
    run("commit", {**answer, "choice": 1}, error="CHOICE_CONFLICT")
    url = "https://example.org/paper?x=2"
    assert "人工修订" in run("read", {"url": url})["markdown"]
    assert run("read", {"url": url + "3"})["status"] == "not_found"
    request_data["source"]["url"] = url
    request_data["request_id"] = "msg2"
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "msg2")
    assert run("prepare", request_data)["status"] == "already_saved"
    assert snapshot(vault) == after


def test_nil_and_no_content(vault, run, request_data):
    before = snapshot(vault)
    source = request_data["source"]
    source.update(title="海底地质", coverage="title", passages=[])
    request_data.pop("note")
    plan = run("prepare", request_data)
    assert not plan["candidates"] and plan["status"] == "title_only"
    assert "标题" in plan["message"]
    assert snapshot(vault) == before


def test_bound_choice_cancel_expiry(vault, run, request_data, monkeypatch):
    before = snapshot(vault)
    run("prepare", request_data)
    answer = {"request_id": "msg1", "choice": 1}
    run("commit", answer, error="REPLY_REQUIRED")
    reply(monkeypatch)
    for key in ("USER_ID", "CHAT_ID", "THREAD_ID", "ID"):
        with monkeypatch.context() as patch:
            patch.setenv("HERMES_SESSION_" + key, "other")
            if key == "USER_ID":
                patch.setenv("HYDROLITAGENT_CAPTURE_OWNER", "feishu:other")
            run("commit", answer, error="REQUEST_NOT_FOUND")
    run("commit", dict(answer, choice=9), error="CHOICE_INVALID")
    run("cancel", {"request_id": "msg1"})
    run("commit", answer, error="REQUEST_CANCELLED")
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "msg2")
    run("prepare", dict(request_data, request_id="msg2"))
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now + 86400)
    run("commit", dict(answer, request_id="msg2"), error="REQUEST_EXPIRED")
    assert snapshot(vault) == before


def test_multiple_questions_require_explicit_reply(run, request_data, monkeypatch):
    run("prepare", request_data)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "msg2")
    request_data["source"]["url"] = "https://example.org/second"
    run("prepare", dict(request_data, request_id="msg2"))
    answer = reply(monkeypatch)
    run("commit", {"choice": 1}, error="REQUEST_AMBIGUOUS")
    assert run("commit", answer)["slug"] == "flood"


def test_request_collision_and_catalog_change(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    request_data["source"]["url"] = "https://example.org/other"
    run("prepare", request_data, error="REQUEST_CONFLICT")
    (vault / "topics/flood/index.md").write_text("# Changed", encoding="utf-8")
    run("commit", reply(monkeypatch), error="CATALOG_CHANGED")
    assert not (vault / "sources").exists()


def test_reject_wrong_context_source_and_evidence(run, request_data, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setenv("HERMES_SESSION_CHAT_TYPE", "group")
        run("prepare", request_data, error="PRIVATE_CHAT_REQUIRED")
    with monkeypatch.context() as patch:
        patch.delenv("HERMES_SESSION_USER_ID")
        run("prepare", request_data, error="SESSION_REQUIRED")
    run("prepare", [], error="INVALID_INPUT")
    run("prepare", dict(request_data, note={"summary": "x", "citations": ["p4"]}),
        error="INVALID_CITATION")
    for url in ("file:///private", "https://user:pass@example.org", "https://a\nb.com"):
        request_data["source"]["url"] = url
        run("prepare", request_data, error="INVALID_URL")


def test_redirect_and_unconfirmed_vault(run, vault, request_data, monkeypatch):
    from hydrolitagent.topics import vault as vaults
    run("prepare", request_data)
    answer = reply(monkeypatch)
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
    answer = reply(monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(topics, "build", lambda *a, **kw: {"ok": False})
        err = run("commit", answer, error="INDEX_FAILED")
        assert err["reference"] == "saved" and err["index"] == "failed"
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "retry")
    again = run("prepare", dict(request_data, request_id="retry"))
    assert again["status"] == "incomplete" and again["request_id"] == "msg1"
    assert run("commit", answer)["status"] == "saved"
    assert len(load_refs(vault / "topics/flood/refs.toml")[0]) == 2


def test_private_owner_and_explicit_topic(run, request_data, monkeypatch):
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_OWNER", "feishu:other")
    run("prepare", request_data, error="OWNER_REQUIRED")
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_OWNER", "feishu:owner")
    request_data["topic"] = "radar"
    assert run("prepare", request_data)["status"] == "needs_choice"
    run("commit", {"request_id": "msg1", "slug": "radar"}, error="REPLY_REQUIRED")
    reply(monkeypatch)
    assert run("commit", {"request_id": "msg1", "slug": "radar"})["slug"] == "radar"


def test_exact_opt_in_and_read_only_prepare(run, request_data, vault, monkeypatch):
    request_data["source"]["title"] = "山洪预警"
    monkeypatch.setenv("HYDROLITAGENT_CAPTURE_AUTO_EXACT", "1")
    assert run("prepare", request_data, "--dry-run")["status"] == "ready"
    assert not (vault.parent / "private").exists()
    assert run("prepare", request_data)["status"] == "ready"
    assert run("commit", {"request_id": "msg1", "slug": "flood"})["status"] == "saved"


@pytest.mark.parametrize("action", ["commit", "cancel"])
def test_message_replay_does_not_take_new_task(vault, run, request_data, monkeypatch, action):
    run("prepare", request_data)
    reply(monkeypatch)
    params = {"choice": 1} if action == "commit" else {}
    run(action, params)
    request_data["source"]["url"] = "https://example.com/new"
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "msg2")
    run("prepare", dict(request_data, request_id="msg2"))
    reply(monkeypatch)
    before = snapshot(vault)
    assert run(action, params)["request_id"] == "msg1"
    assert before == snapshot(vault)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "new-response")
    assert run("commit", {"choice": 2})["request_id"] == "msg2"


def test_no_implicit_local_mode_in_hermes(vault, request_data, monkeypatch, capsys):
    from hydrolitagent.capture.cli import main
    monkeypatch.setenv("HERMES_SESSION_CHAT_TYPE", "group")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request_data)))
    assert main(["prepare"]) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "PRIVATE_CHAT_REQUIRED"


def test_note_can_be_linked_to_another_topic(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    saved = run("commit", reply(monkeypatch))
    note = vault / saved["note"]
    note.write_text("我的修订", encoding="utf-8")
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "more")
    again = dict(request_data, request_id="more", topic="radar")
    assert run("prepare", again)["status"] == "needs_choice"
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "more-reply")
    run("commit", {"request_id": "more", "slug": "radar"})
    assert note.read_text(encoding="utf-8") == "我的修订"
    assert len(list(note.parent.glob("*.md"))) == 1
    assert len(load_refs(vault / "学习/雷达/refs.toml")[0]) == 2


def test_uppercase_url_preserves_parseable_refs(run, request_data, vault, monkeypatch):
    request_data["source"]["url"] = "HTTPS://example.org/A"
    run("prepare", request_data)
    run("commit", reply(monkeypatch))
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
    run("commit", reply(monkeypatch), error="REFS_CHANGED")
    assert path.read_text(encoding="utf-8") == "# 人工调整"


def test_two_prepares_same_source_keep_first_note(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "msg2")
    request_data["note"]["summary"] = "并发生成的第二份"
    run("prepare", dict(request_data, request_id="msg2"))
    first = run("commit", reply(monkeypatch))
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "another")
    assert run("commit", {"request_id": "msg2", "choice": 1})["status"] == "already_saved"
    assert "第二份" not in (vault / first["note"]).read_text(encoding="utf-8")
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "third")
    assert run("prepare", dict(request_data, request_id="third"))["status"] == "already_saved"


def test_release_interrupted_job_and_repair_after_catalog_change(run, vault, request_data, monkeypatch):
    run("prepare", request_data)
    with monkeypatch.context() as patch:
        patch.setattr(topics, "build", lambda *a, **kw: {"ok": False})
        run("commit", reply(monkeypatch), error="INDEX_FAILED")
    (vault / "topics/flood/index.md").write_text("# 山洪预警（变更）", encoding="utf-8")
    before = snapshot(vault)
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "release")
    assert run("cancel", {"request_id": "msg1"})["status"] == "released"
    assert snapshot(vault) == before
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "reprepare")
    request_data["note"]["summary"] = "另一份草稿"
    run("prepare", dict(request_data, request_id="reprepare"))
    monkeypatch.setenv("HERMES_SESSION_MESSAGE_ID", "again")
    saved = run("commit", {"choice": 1})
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

@pytest.mark.parametrize("field", ["HERMES_PROFILE", "HERMES_SESSION_PROFILE", "HERMES_HOME"])
def test_wrong_hermes_profile_rejected_before_capture(run, monkeypatch, field):
    monkeypatch.setenv(field, "/opt/data" if field == "HERMES_HOME" else "default")
    run("doctor", {}, error="DAOYUAN_REQUIRED")


def test_missing_session_never_falls_back_to_local_in_hermes(monkeypatch):
    from hydrolitagent.capture.session import session
    from hydrolitagent.topics.config import TopicsError

    for key in tuple(os.environ):
        if key.startswith("HERMES_"):
            monkeypatch.delenv(key)
    assert session(False) == ("local", "")
    for key in ("HERMES_PROFILE", "HERMES_HOME", "HERMES_SESSION_PROFILE"):
        with monkeypatch.context() as patch:
            patch.setenv(key, "default")
            with pytest.raises(TopicsError) as exc:
                session(False)
            assert exc.value.code == "SESSION_REQUIRED"


def test_relative_daoyuan_home_rejected(run, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", "data/profiles/daoyuan")
    run("doctor", {}, error="DAOYUAN_REQUIRED")


def test_gateway_route_without_process_profile(run, monkeypatch):
    monkeypatch.delenv("HERMES_PROFILE")
    assert run("doctor", {})["hermes"]
    monkeypatch.delenv("HERMES_SESSION_PROFILE")
    run("doctor", {}, error="DAOYUAN_REQUIRED")
