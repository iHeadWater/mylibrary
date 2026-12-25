import json
import os
import sys
from unittest.mock import AsyncMock, Mock

import anyio
import pytest
from mcp import types

from hydrolitagent.literature.video_notes import __main__ as pc
from hydrolitagent.video_service import _api, _api_worker, cli, mcp, server


def test_cli_offline_and_media_only(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(
        cli.download, "diagnostics", lambda: {"ok": True}, raising=False
    )
    assert cli.main(["setup", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"ok": True}
    key = "youtube-X4SyCMN4P8Y"
    meta = {"id": key}
    work = Mock(return_value=(tmp_path, meta))
    prepare = Mock(return_value=meta)
    monkeypatch.setattr(pc, "work_for_run", work)
    monkeypatch.setattr(cli.download, "prepare", prepare)
    assert (
        cli.main(
            [
                "download",
                "https://youtu.be/X4SyCMN4P8Y",
                "--work-dir",
                str(tmp_path),
                "--max-height",
                "1080",
                "--json",
            ]
        )
        == 0
    )
    work.assert_called_once_with(key, str(tmp_path))
    assert prepare.call_args.args == (tmp_path, key)
    options = prepare.call_args.kwargs
    assert (
        options["max_height"] == 1080
        and options["max_seconds"] is None
        and options["meta"] == meta
    )
    options["log"]("progress")
    assert json.loads(capsys.readouterr().out)["media"] == str(tmp_path / "media.mp4")


def test_direct_delegation_and_safe_error(monkeypatch, capsys):
    legacy = Mock(return_value=0)
    monkeypatch.setattr(pc, "main", legacy)
    for cmd in ("fetch", "import", "run"):
        argv = [cmd, "target", "--quiet"]
        assert cli.main(argv) == 0
        legacy.assert_called_with(argv)
    legacy.side_effect = cli.online.SourceError("YOUTUBE_BOT_CHECK")
    assert cli.main(["run", "target"]) != 0
    assert capsys.readouterr().err.strip() == "YOUTUBE_BOT_CHECK"


@pytest.mark.parametrize("status", ["needs_consent", "failed"])
def test_local_confirmation_only_from_tty(monkeypatch, capsys, status):
    jobs = Mock()
    jobs.get.return_value = {
        "status": status,
        "job": "first",
        "source": "BV1REx46NEc4",
        "url": "https://example.invalid",
        "may_incur_cost": True,
        "max_seconds": 7200,
        "confirmation": "fresh-abc123",
    }
    jobs.approve.return_value = {"approved": True}
    monkeypatch.setattr(cli, "_jobs", lambda: jobs)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    argv = ["approve", "first", "--client", "pc", "--json"]
    assert cli.main(argv) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "TTY_REQUIRED"
    jobs.get.assert_not_called()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda: "wrong")
    assert cli.main(argv) == 1
    jobs.approve.assert_not_called()
    display = capsys.readouterr().err
    assert all(
        field in display
        for field in (
            "first",
            "BV1REx46NEc4",
            "may_incur_cost",
            "max_seconds",
            "7200",
            "fresh-abc123",
        )
    )
    monkeypatch.setattr("builtins.input", lambda: "abc123")
    assert cli.main(argv) == 0
    kwargs = jobs.approve.call_args.kwargs
    assert kwargs.pop("event_id")
    assert kwargs == {
        "client": "pc",
        "job": "first",
        "confirmation": "fresh-abc123",
        "via": "local",
    }
    jobs.authorize.assert_not_called()


def test_local_job_commands(monkeypatch, capsys):
    jobs = Mock()
    monkeypatch.setattr(cli, "_jobs", lambda: jobs)
    jobs.get.return_value = {"job": "first", "status": "ready"}
    jobs.preview.return_value = {"markdown": "page", "next": None}
    jobs.cancel.return_value = {"status": "cancelled"}
    assert cli.main(["status", "first", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "ready"
    jobs.get.assert_called_once_with(client="local", job="first")
    assert cli.main(["preview", "first", "--offset", "42", "--client", "pc"]) == 0
    jobs.preview.assert_called_once_with(client="pc", job="first", offset=42)
    assert cli.main(["cancel", "first"]) == 0
    jobs.cancel.assert_called_once_with(client="local", job="first")


def test_stdio_identity_no_relay(capsys):
    jobs = Mock()
    jobs.get.return_value = {"status": "running"}

    async def call():
        service = mcp.create_server(_api.VideoAPI(jobs), stdio=True)
        assert service.name == "mylibrary-video"
        invoke = service.get_request_handler("tools/call").handler
        result = await invoke(
            None,
            types.CallToolRequestParams(name="get_video_job", arguments={"job": "one"}),
        )
        assert result.structured_content == {"status": "running"}
        jobs.get.assert_called_once_with(client="local", job="one")
        forbidden = await invoke(
            None, types.CallToolRequestParams(name=_api.APPROVE, arguments={})
        )
        assert forbidden.is_error
        jobs.approve.assert_not_called()

    anyio.run(call)
    assert not capsys.readouterr().out


def test_worker_lifetime_and_explicit_external_mode(monkeypatch, capsys):
    popen = Mock()
    jobs = Mock()
    monkeypatch.setattr(_api_worker.subprocess, "Popen", popen)
    monkeypatch.setattr(cli, "_jobs", lambda: jobs)
    monkeypatch.setattr(server, "create_app", lambda _: "app")
    serve = Mock()
    monkeypatch.setattr(server, "serve", serve)
    monkeypatch.setattr(mcp, "run_stdio", AsyncMock())
    # Synthetic credentials only. Never pass the host environment into the mock.
    monkeypatch.setattr(
        os,
        "environ",
        {
            "MYLIBRARY_VIDEO_CLIENTS_FILE": "config",
            "DEEPSEEK_API_KEY": "fixture",
            "MYLIBRARY_YOUTUBE_PROXY": "fixture",
            "MYLIBRARY_YOUTUBE_COOKIES_FILE": "fixture",
        },
    )
    assert cli.main(["serve", "--host", "0.0.0.0", "--external-worker"]) == 0
    serve.assert_called_once_with("app", "0.0.0.0", 8767)
    assert cli.main(["mcp", "--external-worker"]) == 0
    popen.assert_not_called()
    assert "DEEPSEEK_API_KEY" not in os.environ
    os.environ["DEEPSEEK_API_KEY"] = "fixture"
    assert cli.main(["mcp"]) == 0
    popen.assert_called_once()
    assert popen.call_args.kwargs["env"]["DEEPSEEK_API_KEY"] == "fixture"
    assert "MYLIBRARY_VIDEO_CLIENTS_FILE" not in popen.call_args.kwargs["env"]
    assert "DEEPSEEK_API_KEY" not in os.environ
    popen.return_value.stdin.close.assert_called_once()
    popen.return_value.wait.assert_called_once()
    assert not capsys.readouterr().out
