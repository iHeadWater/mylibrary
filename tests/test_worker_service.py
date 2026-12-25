"""Exercise the single-machine deployment without Docker, model keys or a real vault."""

import errno
import hashlib
import io
import json
import os
import shutil
import sqlite3
import ssl
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from hydrolitagent.worker import transport
from hydrolitagent.worker.contract import MIB
from hydrolitagent.worker import node
from hydrolitagent.common import Problem

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "https://mylibrary-api:8765"


def test_three_separate_roles_and_no_host_ports():
    cfg = yaml.safe_load((ROOT / "docker/compose.worker-mini.yml").read_text())
    assert cfg["networks"]["access"]["internal"] is True
    api, runner, probe = (cfg["services"][k] for k in ("api", "runner", "probe"))
    assert set(api["networks"]) == set(probe["networks"]) == {"access"}
    assert set(runner["networks"]) == {"outbound"}
    for svc in (api, runner, probe):
        assert svc["pull_policy"] == "never"
        assert "ports" not in svc and "docker.sock" not in str(svc)
        assert svc["read_only"] and svc["cap_drop"] == ["ALL"]
        assert not svc.get("privileged")
        assert svc["logging"]["options"]["max-file"]
        assert "/opt/data" not in str(svc)
        assert "HERMES_" not in str(svc)
    assert "DASHSCOPE_API_KEY" not in str(api) + str(probe)
    assert "DEEPSEEK_API_KEY" not in str(api) + str(probe)
    assert "/server" not in str(runner) + str(probe)
    assert "/jobs" not in str(probe)
    for svc in (api, runner):
        assert svc["healthcheck"]["test"]
        mount = next(v for v in svc["volumes"] if v["target"] == "/jobs")
        assert mount["bind"]["create_host_path"] is False
    assert runner["mem_limit"] == "4g" and runner["cpus"] == 2


@pytest.mark.skipif(os.name == "nt" or not shutil.which("openssl"), reason="POSIX host")
def test_bootstrap_private_repeatable_pinned_tls(tmp_path):
    from scripts import worker_service as ctl

    base = tmp_path.resolve()
    ctl.provision(base)
    cfg = base / "client/worker.json"
    original = cfg.read_bytes()
    assert len(original) <= 2048 and cfg.stat().st_mode & 0o077 == 0
    doc = json.loads(original)
    assert doc["origin"] == ORIGIN
    assert (base / "server/token").read_text() == doc["token"]
    assert (base / "server/server.crt").read_text() == doc["ca_pem"]
    assert "PRIVATE KEY" not in str(doc)
    client = transport.Client(cfg.parent / "state", "a" * 20, "b" * 64)
    assert (
        client.context.check_hostname
        and client.context.verify_mode == ssl.CERT_REQUIRED
    )
    ctl.provision(base)
    assert cfg.read_bytes() == original
    (base / "server/token").unlink()
    with pytest.raises(ctl.Error):
        ctl.provision(base)
    assert cfg.read_bytes() == original


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
@pytest.mark.parametrize(
    "origin,extra",
    [
        (ORIGIN, {}),
        (ORIGIN, {"ca_pem": "bad"}),
        ("https://example.org", {"ca_pem": "unexpected"}),
    ],
)
def test_bad_private_cert_never_falls_back_to_global_trust(tmp_path, origin, extra):
    config = tmp_path.resolve() / "worker.json"
    config.write_text(json.dumps(dict(origin=origin, token="T" * 64, **extra)))
    config.chmod(0o600)
    with pytest.raises(Problem, match="INVALID_NODE_CONFIG"):
        transport.Client(config.parent / "state", "a" * 20, "b" * 64)


@pytest.mark.skipif(os.name == "nt", reason="POSIX private worker-client export")
def test_remote_worker_client_uses_system_tls_without_custom_ca(tmp_path):
    config = tmp_path.resolve() / "worker.json"
    config.write_text(
        json.dumps({"origin": "https://worker.example.org:8765", "token": "T" * 64}),
        encoding="utf-8",
    )
    config.chmod(0o600)
    client = transport.Client(config.parent / "state", "a" * 20, "b" * 64)
    assert client.origin == "https://worker.example.org:8765"
    assert client.context is None


def test_unmounted_oversize_or_low_space_disk_refused(tmp_path, monkeypatch):
    from scripts import worker_service as ctl

    gib = 1024**3
    monkeypatch.setattr(
        ctl.shutil, "disk_usage", lambda p: SimpleNamespace(total=8 * gib, free=6 * gib)
    )
    with pytest.raises(ctl.Error):
        ctl.check_disk(tmp_path)
    monkeypatch.setattr(ctl.os.path, "ismount", lambda p: True)
    ctl.check_disk(tmp_path)
    for total, free in [(80 * gib, 72 * gib), (8 * gib, 128 * 1024**2)]:
        monkeypatch.setattr(
            ctl.shutil,
            "disk_usage",
            lambda p, total=total, free=free: SimpleNamespace(total=total, free=free),
        )
        with pytest.raises(ctl.Error):
            ctl.check_disk(tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="Mac/Linux host")
def test_smoke_cannot_inherit_model_or_host_credentials(tmp_path, monkeypatch):
    from scripts import worker_service as ctl

    for key in (
        "DASHSCOPE_API_KEY",
        "DEEPSEEK_API_KEY",
        "MYLIBRARY_NODE_TOKEN",
        "COMPOSE_FILE",
        "COMPOSE_PROFILES",
    ):
        monkeypatch.setenv(key, "untrusted")
    env = ctl.compose_env(tmp_path, smoke=True)
    assert "untrusted" not in env.values()
    assert env["MINI_OFFLINE"] == "true"
    assert env["DASHSCOPE_API_KEY"] == env["DEEPSEEK_API_KEY"] == ""
    assert env["COMPOSE_DISABLE_ENV_FILE"] == "1"


def test_runner_restart_publishes_current_configuration(tmp_path, monkeypatch):
    from hydrolitagent.worker import runner

    service = node.Service(tmp_path.resolve(), "T" * 64)
    monkeypatch.setattr(runner.pipeline, "preflight", lambda: None)
    runner.heartbeat(service)
    assert service.health()["video_configured"]

    def missing():
        raise Problem("MODEL_NOT_CONFIGURED")

    monkeypatch.setattr(runner.pipeline, "preflight", missing)
    runner.heartbeat(service, force=True)
    assert not service.health()["video_configured"]


def test_production_rejects_unlimited_cgroup(tmp_path):
    from hydrolitagent.worker import service

    (tmp_path / "cpu.max").write_text("200000 100000")
    (tmp_path / "pids.max").write_text("128")
    (tmp_path / "memory.max").write_text(str(4 * 1024**3))
    service.limits(tmp_path)
    for filename in ("cpu.max", "pids.max", "memory.max"):
        file = tmp_path / filename
        good = file.read_text()
        file.write_text("max")
        with pytest.raises(Problem, match="RESOURCE_LIMIT_REQUIRED"):
            service.limits(tmp_path)
        file.write_text(good)


def test_offline_smoke_rejects_media_even_on_direct_api_call(tmp_path, monkeypatch):
    monkeypatch.setenv("MYLIBRARY_SMOKE", "true")
    service = node.Service(tmp_path.resolve(), "x" * 64)
    with pytest.raises(Problem, match="SMOKE_ONLY"):
        service.call(
            "a" * 20, "b" * 64, "submit", dict(kind="video", id="youtube-X4SyCMN4P8Y")
        )
    assert not service.claim()


@pytest.mark.parametrize("name", ["worker", "mini"])
def test_compose_tmpfs_is_one_mount_not_four(name):
    cfg = yaml.safe_load((ROOT / ("docker/compose.worker.yml" if name == "worker" else "docker/compose.worker-mini.yml")).read_text())
    for svc in cfg["services"].values():
        (mount,) = svc["tmpfs"]
        assert mount.startswith("/tmp:size=") and mount.endswith(",noexec,nosuid,nodev")


@pytest.mark.skipif(os.name == "nt", reason="Mac/Linux host")
@pytest.mark.parametrize("key", ["DOCKER_HOST", "DOCKER_CONTEXT", "BUILDX_BUILDER"])
def test_remote_daemon_and_builder_refused_before_any_action(
    tmp_path, monkeypatch, key
):
    from scripts import worker_service as ctl

    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setenv(key, "ssh://not-this-machine")
    monkeypatch.setattr(
        ctl.subprocess, "check_output", lambda *a, **k: "ssh://remote-context"
    )
    monkeypatch.setattr(
        ctl.subprocess, "run", lambda *a, **k: pytest.fail("started remote compose")
    )
    for action in ("up", "stop", "status", "smoke"):
        with pytest.raises(ctl.Error, match="LOCAL_DOCKER_REQUIRED"):
            ctl.run(tmp_path, action, build=True)


@pytest.mark.skipif(os.name == "nt", reason="Mac/Linux host")
def test_up_reserves_room_on_host_even_with_existing_mount(tmp_path, monkeypatch):
    from scripts import worker_service as ctl

    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "BUILDKIT_HOST", "BUILDX_BUILDER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(ctl.sys, "platform", "darwin")
    monkeypatch.setattr(
        ctl.subprocess, "check_output", lambda *a, **k: "unix:///var/run/docker.sock"
    )
    monkeypatch.setattr(ctl.os.path, "ismount", lambda p: True)
    monkeypatch.setattr(
        ctl.subprocess, "run", lambda *a, **k: pytest.fail("unexpected build/start")
    )
    monkeypatch.setattr(
        ctl.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(
            total=8 * ctl.GIB, free=0 if p == tmp_path else 7 * ctl.GIB
        ),
    )
    with pytest.raises(ctl.Error, match="HOST_LOW_SPACE"):
        ctl.run(tmp_path, "up", build=True)


def test_missing_job_mount_does_not_reset_state(tmp_path):
    from scripts import worker_service as ctl

    (tmp_path / "disk").mkdir()
    original = ctl.volume(tmp_path)
    (tmp_path / "disk").rename(tmp_path / "offline")
    (tmp_path / "disk").mkdir()
    with pytest.raises(ctl.Error, match="JOB_VOLUME_MISMATCH"):
        ctl.volume(tmp_path)
    assert (
        not (tmp_path / "disk/jobs").exists()
        and (tmp_path / "volume-id").read_text() == original
    )


def test_stale_clock_does_not_hide_stopped_runner(tmp_path):
    import time

    svc = node.Service(tmp_path.resolve(), "a" * 64)
    hb = svc.root / "heartbeat.json"
    hb.write_text('{"status":"online","video_configured":true}')
    future = time.time() + 86400
    os.utime(hb, (future, future))
    assert svc.health()["status"] == "offline"


def standalone_health_fixture(tmp_path, monkeypatch):
    from hydrolitagent.worker import service
    from hydrolitagent.worker import pipeline

    monkeypatch.setattr(service, "JOBS", tmp_path)
    calls = []
    monkeypatch.setattr(pipeline, "assert_node", lambda: calls.append("node"))
    monkeypatch.setattr(
        service,
        "validate_host",
        lambda: pytest.fail("standalone health entered the Mini host validator"),
    )
    return service, calls


def test_standalone_runner_health_accepts_fresh_heartbeat(tmp_path, monkeypatch):
    service, calls = standalone_health_fixture(tmp_path, monkeypatch)
    heartbeat = tmp_path / "heartbeat.json"
    heartbeat.write_text(
        json.dumps(
            {
                "status": "online",
                "version": "old-compatible-version",
                "video_configured": False,
                "endpoints_called": False,
            }
        ),
        encoding="utf-8",
    )
    # On Windows a just-written mtime can round slightly ahead of time.time().
    # Keep this positive case inside the 45-second window, away from the edge.
    stamp = time.time() - 1
    os.utime(heartbeat, (stamp, stamp))
    service.main("standalone-runner-health")
    assert calls == ["node"]


@pytest.mark.parametrize("state", ["expired", "future", "missing"])
def test_standalone_runner_health_rejects_expired_future_or_missing_heartbeat(
    tmp_path, monkeypatch, state
):
    service, calls = standalone_health_fixture(tmp_path, monkeypatch)
    heartbeat = tmp_path / "heartbeat.json"
    if state != "missing":
        heartbeat.write_text(
            json.dumps(
                {
                    "status": "online",
                    "version": "old-compatible-version",
                    "video_configured": False,
                    "endpoints_called": False,
                }
            ),
            encoding="utf-8",
        )
        delta = 46 if state == "future" else -46
        stamp = time.time() + delta
        os.utime(heartbeat, (stamp, stamp))
    with pytest.raises(Problem, match="NODE_OFFLINE"):
        service.main("standalone-runner-health")
    assert calls == ["node"]


def test_worker_compose_uses_standalone_runner_health_without_smoke_or_mini_volume():
    cfg = yaml.safe_load((ROOT / "docker/compose.worker.yml").read_text(encoding="utf-8"))
    runner = cfg["services"]["runner"]
    assert "standalone-runner-health" in str(runner.get("healthcheck", {}).get("test", []))
    assert "MYLIBRARY_SMOKE" not in str(runner)
    assert "MINI_VOLUME_ID" not in str(runner)


def test_linux_worker_guide_waits_for_start_before_manual_health_check():
    lines = (ROOT / "scripts/worker.md").read_text(encoding="utf-8").splitlines()
    up_index = next(
        index
        for index, line in enumerate(lines)
        if "docker compose -f docker/compose.worker.yml up" in line
    )
    health_index = next(
        index
        for index, line in enumerate(lines)
        if "docker compose -f docker/compose.worker.yml exec -T runner python -m "
        "hydrolitagent.worker.service standalone-runner-health" in line
    )
    up_args = lines[up_index].split()
    assert "--wait" in up_args
    assert "--wait-timeout" in up_args
    timeout = int(up_args[up_args.index("--wait-timeout") + 1])
    assert 30 <= timeout <= 300
    assert up_index < health_index


@pytest.mark.parametrize(
    "mode,error", [("true", "SMOKE_ONLY"), ("false", "NODE_VIDEO_UNAVAILABLE")]
)
def test_mode_change_blocks_media_already_in_queue(tmp_path, monkeypatch, mode, error):
    import io
    import hashlib

    svc = node.Service(tmp_path.resolve(), "a" * 64)
    spec = dict(kind="video", id="youtube-X4SyCMN4P8Y")
    scope = "b" * 64
    key = "c" * 20
    svc.call(key, scope, "submit", spec)
    svc.claim()
    svc.recover()
    second = "d" * 20
    svc.call(second, scope, "submit", dict(spec, id="BV1REx46NEc4"))
    third = "e" * 20
    data = b"original" * 12
    file = dict(
        kind="file",
        id="local-0123456789",
        title="input",
        ext=".mp4",
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    svc.call(third, scope, "submit", file)
    monkeypatch.setenv("MYLIBRARY_SMOKE", mode)
    (svc.root / "heartbeat.json").write_text(
        '{"status":"online","video_configured":false}'
    )
    with pytest.raises(Problem, match=error):
        svc.call(key, scope, "retry", {"attempt": 1})
    with pytest.raises(Problem, match=error):
        svc.upload(third, scope, io.BytesIO(data), len(data))
    assert not svc.claim()
    assert svc.call(second, scope, "status")["error"] == error
    assert not (svc.root / third / "input.mp4").exists()


def test_mini_offline_queue_rejects_media(tmp_path, monkeypatch):
    svc = node.Service(tmp_path.resolve(), "a" * 64)
    monkeypatch.setenv("MYLIBRARY_SMOKE", "false")
    with pytest.raises(Problem, match="NODE_OFFLINE"):
        svc.call(
            "a" * 20, "c" * 64, "submit", dict(kind="video", id="youtube-X4SyCMN4P8Y")
        )


def test_video_retry_rechecks_video_configuration(monkeypatch):
    client = object.__new__(transport.Client)

    def failed(action, *args):
        if action == "doctor":
            from hydrolitagent.worker.contract import VERSION

            return dict(status="online", version=VERSION, video_configured=False)
        pytest.fail("retry reached worker")

    monkeypatch.setattr(client, "request", failed)
    with pytest.raises(Problem, match="NODE_VIDEO_UNAVAILABLE"):
        client.call("retry", dict(attempt=1))


@pytest.mark.skipif(
    sys.platform != "darwin"
    or not (
        os.getenv("GITHUB_ACTIONS") == "true" or os.getenv("MYLIBRARY_TEST_APFS") == "1"
    ),
    reason="opt-in isolated macOS disk image test",
)
def test_macos_job_volume_survives_real_detach_and_remount(tmp_path):
    from scripts import worker_service as ctl

    home = tmp_path.resolve()
    disk = home / "disk"
    for turn in range(2):
        try:
            ctl.mount_disk(home)
            assert (home / "jobs.sparseimage").is_file()
            assert ctl.shutil.disk_usage(disk).total <= 8 * ctl.GIB
            if not turn:
                previous = ctl.volume(home)
                (disk / "jobs" / "test-queue").write_bytes(b"ready")
            else:
                assert previous == ctl.volume(home)
                assert (disk / "jobs" / "test-queue").read_bytes() == b"ready"
        finally:
            if os.path.ismount(disk):
                subprocess.run(["hdiutil", "detach", "-quiet", str(disk)], check=True)


def test_production_refuses_a_substituted_jobs_directory(monkeypatch, tmp_path):
    from hydrolitagent.worker import service, pipeline

    monkeypatch.setattr(pipeline, "assert_node", lambda: None)
    monkeypatch.setattr(service, "limits", lambda: None)
    monkeypatch.setattr(service, "JOBS", tmp_path)
    monkeypatch.setattr(
        service.shutil, "disk_usage", lambda p: SimpleNamespace(total=8 * 1024**3)
    )
    monkeypatch.setenv("MYLIBRARY_SMOKE", "false")
    monkeypatch.setenv("MYLIBRARY_VOLUME_ID", "a" * 32)
    (tmp_path / ".volume").write_text("b" * 32)
    with pytest.raises(Problem, match="JOB_VOLUME_REQUIRED"):
        service.validate_host()
    (tmp_path / ".volume").write_text("a" * 32)
    service.validate_host()
    monkeypatch.setattr(
        service.shutil, "disk_usage", lambda p: SimpleNamespace(total=32 * 1024**3)
    )
    with pytest.raises(Problem, match="JOB_VOLUME_REQUIRED"):
        service.validate_host()


HOST_VOLUME_BYTES = 460 * 1024**3
CHECKED_QUOTA = 7800 * MIB
BRIEF = dict(
    kind="brief",
    id="PT44BCH3",
    paper=dict(item=dict(item_key="PT44BCH3"), pdf={}),
    body="note",
)
JOB = "a" * 20
SCOPE = "b" * 64


def _compose_calls(ctl, monkeypatch, calls):
    for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "BUILDKIT_HOST", "BUILDX_BUILDER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(ctl.sys, "platform", "darwin")
    monkeypatch.setattr(
        ctl.subprocess, "check_output", lambda *a, **k: "unix:///var/run/docker.sock"
    )
    monkeypatch.setattr(ctl, "check_space", lambda home: None)
    monkeypatch.setattr(ctl, "provision", lambda home: None)
    monkeypatch.setattr(ctl, "volume", lambda home: "a" * 32)

    def fake_run(cmd, **kwargs):
        calls.append((list(cmd), dict(kwargs.get("env") or {})))

    monkeypatch.setattr(ctl.subprocess, "run", fake_run)


def _patch_validate_host(monkeypatch, jobs, *, marker="a" * 32):
    from hydrolitagent.worker import pipeline, service

    monkeypatch.setattr(pipeline, "assert_node", lambda: None)
    monkeypatch.setattr(service, "limits", lambda: None)
    monkeypatch.setattr(service, "JOBS", jobs)
    monkeypatch.setattr(
        service.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES),
    )
    monkeypatch.setenv("MYLIBRARY_SMOKE", "false")
    monkeypatch.setenv("MYLIBRARY_VOLUME_ID", "a" * 32)
    if marker is not None:
        (jobs / ".volume").write_text(marker)
    return service


def _file_job(size=96):
    data = b"x" * size
    spec = dict(
        kind="file",
        id="local-0123456789",
        title="input",
        ext=".mp4",
        size=size,
        sha256=hashlib.sha256(data).hexdigest(),
    )
    return data, spec


def test_compose_maps_host_checked_volume_from_mini_env():
    cfg = yaml.safe_load((ROOT / "docker/compose.worker-mini.yml").read_text())
    mapped = "${MINI_HOST_CHECKED_VOLUME:-0}"
    assert cfg["x-env"]["MYLIBRARY_HOST_CHECKED_VOLUME"] == mapped
    for name in ("api", "runner"):
        assert cfg["services"][name]["environment"][
            "MYLIBRARY_HOST_CHECKED_VOLUME"
        ] == (mapped)


@pytest.mark.skipif(os.name == "nt", reason="Mac/Linux host")
@pytest.mark.parametrize("smoke", [False, True])
@pytest.mark.parametrize(
    "inherited",
    [
        ("MINI_HOST_CHECKED_VOLUME", "1"),
        ("MYLIBRARY_HOST_CHECKED_VOLUME", "1"),
    ],
)
def test_compose_env_forces_host_checked_volume_off(
    tmp_path, monkeypatch, smoke, inherited
):
    from scripts import worker_service as ctl

    monkeypatch.setenv(*inherited)
    env = ctl.compose_env(tmp_path, smoke=smoke)
    assert env["MINI_HOST_CHECKED_VOLUME"] == "0"


@pytest.mark.skipif(os.name == "nt", reason="Mac/Linux host")
def test_macos_up_sets_host_checked_volume_only_after_mount(tmp_path, monkeypatch):
    from scripts import worker_service as ctl

    calls = []
    mounted = []
    _compose_calls(ctl, monkeypatch, calls)
    monkeypatch.setenv("MINI_HOST_CHECKED_VOLUME", "1")
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")

    def mount_ok(home):
        mounted.append("ok")

    monkeypatch.setattr(ctl, "mount_disk", mount_ok)
    ctl.run(tmp_path, "up", build=False)
    assert mounted == ["ok"]
    up_envs = [env for cmd, env in calls if "up" in cmd]
    assert up_envs and all(env["MINI_HOST_CHECKED_VOLUME"] == "1" for env in up_envs)

    calls.clear()

    def mount_fail(home):
        raise ctl.Error("JOB_VOLUME_REQUIRED")

    monkeypatch.setattr(ctl, "mount_disk", mount_fail)
    with pytest.raises(ctl.Error, match="JOB_VOLUME_REQUIRED"):
        ctl.run(tmp_path, "up", build=False)
    assert not any("up" in cmd for cmd, env in calls)


@pytest.mark.skipif(os.name == "nt", reason="Mac/Linux host")
@pytest.mark.parametrize("action", ["smoke", "stop", "status"])
def test_smoke_stop_status_keep_host_checked_volume_off(tmp_path, monkeypatch, action):
    from scripts import worker_service as ctl

    calls = []
    _compose_calls(ctl, monkeypatch, calls)
    monkeypatch.setenv("MINI_HOST_CHECKED_VOLUME", "1")
    monkeypatch.setattr(
        ctl, "mount_disk", lambda home: pytest.fail("smoke/stop/status mounted disk")
    )
    if action == "status":
        (tmp_path / "volume-id").write_text("a" * 32)
    ctl.run(tmp_path, action, build=False)
    assert calls
    assert all(env["MINI_HOST_CHECKED_VOLUME"] == "0" for cmd, env in calls)


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_validate_host_virtiofs_size_requires_host_checked_flag(
    monkeypatch, tmp_path, flag
):
    service = _patch_validate_host(monkeypatch, tmp_path)
    if flag is None:
        monkeypatch.delenv("MYLIBRARY_HOST_CHECKED_VOLUME", raising=False)
    else:
        monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", flag)
    with pytest.raises(Problem, match="JOB_VOLUME_REQUIRED"):
        service.validate_host()


def test_validate_host_accepts_virtiofs_size_after_host_check(monkeypatch, tmp_path):
    service = _patch_validate_host(monkeypatch, tmp_path)
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")
    service.validate_host()


@pytest.mark.parametrize("marker", [None, "b" * 32])
def test_validate_host_checked_volume_still_requires_marker(
    monkeypatch, tmp_path, marker
):
    service = _patch_validate_host(monkeypatch, tmp_path, marker=marker)
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")
    with pytest.raises(Problem, match="JOB_VOLUME_REQUIRED"):
        service.validate_host()


def test_validate_host_checked_volume_still_requires_limits(monkeypatch, tmp_path):
    service = _patch_validate_host(monkeypatch, tmp_path)
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")

    def missing_limits():
        raise Problem("RESOURCE_LIMIT_REQUIRED")

    monkeypatch.setattr(service, "limits", missing_limits)
    with pytest.raises(Problem, match="RESOURCE_LIMIT_REQUIRED"):
        service.validate_host()


def test_host_volume_quota_is_7800_mib():
    assert node.HOST_VOLUME_QUOTA == CHECKED_QUOTA


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_used_bytes_sums_regular_files_and_ignores_symlinks(tmp_path):
    root = tmp_path / "jobs"
    root.mkdir()
    (root / "a.bin").write_bytes(b"12345")
    nested = root / "sub"
    nested.mkdir()
    (nested / "b.bin").write_bytes(b"xyz")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"n" * 400)
    (root / "link").symlink_to(outside)
    (nested / "alias").symlink_to(root / "a.bin")
    assert node.used_bytes(root) == 8


def test_free_space_uses_raw_stat_until_host_checked(tmp_path, monkeypatch):
    raw_free = 64 * 1024**3
    monkeypatch.setattr(
        node.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=raw_free),
    )
    monkeypatch.setattr(node, "used_bytes", lambda root: 7400 * MIB, raising=False)
    monkeypatch.delenv("MYLIBRARY_HOST_CHECKED_VOLUME", raising=False)
    assert node.free_space(tmp_path, quota=CHECKED_QUOTA) == raw_free
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "0")
    assert node.free_space(tmp_path, quota=CHECKED_QUOTA) == raw_free


def test_free_space_caps_remaining_quota_when_host_checked(tmp_path, monkeypatch):
    raw_free = 64 * 1024**3
    monkeypatch.setattr(
        node.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=raw_free),
    )
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")
    monkeypatch.setattr(node, "used_bytes", lambda root: 7400 * MIB, raising=False)
    assert node.free_space(tmp_path, quota=CHECKED_QUOTA) == 400 * MIB
    monkeypatch.setattr(node, "used_bytes", lambda root: CHECKED_QUOTA, raising=False)
    assert node.free_space(tmp_path, quota=CHECKED_QUOTA) == 0
    monkeypatch.setattr(
        node, "used_bytes", lambda root: CHECKED_QUOTA + MIB, raising=False
    )
    assert node.free_space(tmp_path, quota=CHECKED_QUOTA) == 0
    monkeypatch.setattr(
        node.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=100 * MIB),
    )
    monkeypatch.setattr(node, "used_bytes", lambda root: 7400 * MIB, raising=False)
    assert node.free_space(tmp_path, quota=CHECKED_QUOTA) == 100 * MIB


def test_upload_rejects_when_host_checked_quota_cannot_hold_file(tmp_path, monkeypatch):
    svc = node.Service(tmp_path.resolve(), "T" * 64)
    data, spec = _file_job()
    svc.call(JOB, SCOPE, "submit", spec)
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")
    monkeypatch.setattr(
        node.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=64 * 1024**3),
    )
    monkeypatch.setattr(
        node, "used_bytes", lambda root: CHECKED_QUOTA - 400 * MIB, raising=False
    )
    with pytest.raises(Problem, match="NODE_LOW_SPACE"):
        svc.upload(JOB, SCOPE, io.BytesIO(data), len(data))
    assert svc.call(JOB, SCOPE, "status")["status"] == "awaiting_upload"
    assert not svc.claim()
    assert not (svc.root / JOB / "input.mp4").exists()


@pytest.mark.parametrize(
    "err,mapped",
    [(errno.ENOSPC, True), (errno.EIO, False)],
)
def test_upload_maps_enospc_and_preserves_other_oserror(
    tmp_path, monkeypatch, err, mapped
):
    svc = node.Service(tmp_path.resolve(), "T" * 64)
    data, spec = _file_job()
    svc.call(JOB, SCOPE, "submit", spec)
    original = Path.open

    def open_hook(self, mode="r", *args, **kwargs):
        handle = original(self, mode, *args, **kwargs)
        if self.name == "input" and "w" in str(mode):

            def write(_block):
                raise OSError(err, os.strerror(err))

            handle.write = write
        return handle

    monkeypatch.setattr(Path, "open", open_hook)
    if mapped:
        with pytest.raises(Problem, match="NODE_LOW_SPACE"):
            svc.upload(JOB, SCOPE, io.BytesIO(data), len(data))
    else:
        with pytest.raises(OSError) as caught:
            svc.upload(JOB, SCOPE, io.BytesIO(data), len(data))
        assert caught.value.errno == errno.EIO
        assert not isinstance(caught.value, Problem)


def test_guard_uses_host_checked_free_space_and_keeps_max_disk(tmp_path, monkeypatch):
    from hydrolitagent.worker import runner

    real_used_bytes = node.used_bytes
    svc = node.Service(tmp_path.resolve(), "T" * 64)
    svc.call(JOB, SCOPE, "submit", BRIEF)
    assert svc.claim()[0] == JOB
    monkeypatch.setattr(runner, "heartbeat", lambda service, force=False: None)
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")
    monkeypatch.setattr(
        runner.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=64 * 1024**3),
    )
    monkeypatch.setattr(
        node.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=64 * 1024**3),
    )
    monkeypatch.setattr(
        node, "used_bytes", lambda root: CHECKED_QUOTA - 400 * MIB, raising=False
    )
    with pytest.raises(Problem, match="NODE_LOW_SPACE"):
        runner.guard(svc, JOB, time.monotonic())

    def used_for_max_disk(root):
        path = Path(root)
        if path == svc.root:
            return 0
        return real_used_bytes(path)

    monkeypatch.setattr(node, "used_bytes", used_for_max_disk)
    folder = svc.root / JOB
    folder.mkdir(mode=0o700, exist_ok=True)
    with (folder / "big").open("wb") as handle:
        handle.truncate(runner.MAX_DISK + 1)
    with pytest.raises(Problem, match="NODE_LOW_SPACE"):
        runner.guard(svc, JOB, time.monotonic())


@pytest.mark.parametrize(
    "err,expected",
    [(errno.ENOSPC, "NODE_LOW_SPACE"), (errno.EIO, "NODE_IO_FAILED")],
)
def test_run_one_maps_enospc_separately_from_other_oserror(
    tmp_path, monkeypatch, err, expected
):
    from hydrolitagent.worker import runner

    svc = node.Service(tmp_path.resolve(), "T" * 64)
    svc.call(JOB, SCOPE, "submit", BRIEF)
    monkeypatch.setattr(runner.pipeline, "assert_node", lambda: None)

    def boom(*_a, **_k):
        raise OSError(err, os.strerror(err))

    monkeypatch.setattr(runner, "guard", boom)
    assert runner.run_one(svc) is True
    state = svc.call(JOB, SCOPE, "status")
    assert state["status"] == "failed" and state["error"] == expected


def _guard_ready(tmp_path, monkeypatch):
    from hydrolitagent.worker import runner

    svc = node.Service(tmp_path.resolve(), "T" * 64)
    svc.call(JOB, SCOPE, "submit", BRIEF)
    assert svc.claim()[0] == JOB
    monkeypatch.setattr(runner, "heartbeat", lambda service, force=False: None)
    monkeypatch.setattr(
        node.shutil,
        "disk_usage",
        lambda p: SimpleNamespace(total=HOST_VOLUME_BYTES, free=64 * 1024**3),
    )
    return runner, svc


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_guard_does_not_follow_job_symlink_over_max_disk(tmp_path, monkeypatch):
    runner, svc = _guard_ready(tmp_path, monkeypatch)
    folder = svc.root / JOB
    outside = tmp_path / "outside.bin"
    with outside.open("wb") as handle:
        handle.truncate(runner.MAX_DISK + 1)
    (folder / "link").symlink_to(outside)
    runner.guard(svc, JOB, time.monotonic())


def test_guard_counts_job_folder_with_used_bytes(tmp_path, monkeypatch):
    runner, svc = _guard_ready(tmp_path, monkeypatch)
    folder = svc.root / JOB
    seen = []
    real_used_bytes = node.used_bytes

    def spy(root):
        seen.append(Path(root))
        return real_used_bytes(root)

    monkeypatch.setattr(node, "used_bytes", spy)
    runner.guard(svc, JOB, time.monotonic())
    assert seen.count(folder) == 1

    monkeypatch.setattr(node, "used_bytes", lambda root: 0)
    with (folder / "big").open("wb") as handle:
        handle.truncate(runner.MAX_DISK + 1)
    runner.guard(svc, JOB, time.monotonic())


class _QueuedUpdateError:
    def __init__(self, db, message):
        self._db = db
        self._message = message

    def execute(self, sql, parameters=()):
        if isinstance(sql, str) and "SET status='queued'" in sql:
            raise sqlite3.OperationalError(self._message)
        return self._db.execute(sql, parameters)

    def __getattr__(self, name):
        return getattr(self._db, name)


def _upload_with_queued_update_error(svc, monkeypatch, message):
    original = svc.db

    @contextmanager
    def db_hook():
        with original() as db:
            yield _QueuedUpdateError(db, message)

    monkeypatch.setattr(svc, "db", db_hook)


def test_upload_sqlite_disk_full_maps_to_node_low_space(tmp_path, monkeypatch):
    svc = node.Service(tmp_path.resolve(), "T" * 64)
    data, spec = _file_job()
    svc.call(JOB, SCOPE, "submit", spec)
    _upload_with_queued_update_error(svc, monkeypatch, "database or disk is full")
    with pytest.raises(Problem, match="NODE_LOW_SPACE"):
        svc.upload(JOB, SCOPE, io.BytesIO(data), len(data))
    assert svc.call(JOB, SCOPE, "status")["status"] == "awaiting_upload"
    assert not (svc.root / JOB / "input.mp4").exists()


def test_upload_sqlite_locked_error_is_not_masked(tmp_path, monkeypatch):
    svc = node.Service(tmp_path.resolve(), "T" * 64)
    data, spec = _file_job()
    svc.call(JOB, SCOPE, "submit", spec)
    _upload_with_queued_update_error(svc, monkeypatch, "database is locked")
    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        svc.upload(JOB, SCOPE, io.BytesIO(data), len(data))


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_validate_host_rejects_symlinked_volume_marker(monkeypatch, tmp_path):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    outside = tmp_path / "marker"
    outside.write_text("a" * 32)
    (jobs / ".volume").symlink_to(outside)
    service = _patch_validate_host(monkeypatch, jobs, marker=None)
    monkeypatch.setenv("MYLIBRARY_HOST_CHECKED_VOLUME", "1")
    with pytest.raises(Problem, match="JOB_VOLUME_REQUIRED"):
        service.validate_host()
