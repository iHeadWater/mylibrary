"""QA-02A T07 RED: frozen hydrolitagent.worker package for the compute node.

Owner: worker. The new package splits the compute node out of the retiring
``hydrolitagent.daoyuan`` remote stack and must keep the existing protocol and
function signatures while raising ``hydrolitagent.common.Problem``:

- ``contract`` — JOB (20-hex), HASH (64-hex), ``VERSION == "3d791f3.1"``
  (pinned literally, no retired package imports), ``valid_spec`` (bool),
  ``fingerprint``.
- ``node`` — ``Service(root, token)`` over a temp jobs directory: submit
  idempotency, scope ownership, and the verified retirement semantics that a
  cancelled job stays cancelled when the same job is re-submitted (no restart
  of cancelled work, ``claim`` stays empty). Restart, retry and RPC use an
  independent fresh job.
- ``pipeline`` — ``assert_node`` (dedicated-node flag, no gateway env).
- ``runner`` — ``environment(root, spec)`` (credential isolation for briefs,
  PYTHONPATH = repository root), ``run_one`` spawns the new entry only; the
  controlled spawn test pins synthetic preflight/disk conditions instead of
  probing real models or free disk.
- ``transport`` — independent HTTPS ``Client(state, job, scope)`` with
  ``MINI_ORIGIN``: missing config is ``NODE_NOT_CONFIGURED`` everywhere; an
  available config is accepted only where the POSIX permission checks can be
  verified, and explicitly ``INVALID_NODE_CONFIG`` on Windows (never relax
  worker config permissions for testability). The protocol (offline node,
  version mismatch, video availability) is exercised with a synthetic HTTPS
  connection double; on Windows the caller object is built with
  ``object.__new__(Client)`` plus non-sensitive fields instead of relaxing
  any check.
- ``reader`` — the escaping preview renderer.

Everything runs against pytest ``tmp_path`` directories with synthetic specs.
No network, video, paid call or real node. No skips; missing modules fail
their own tests via importlib without breaking collection.
"""

import http.client
import importlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TOKEN = "X" * 64
SCOPE = "d" * 64
JOB = "ab" * 10
JOB2 = "cd" * 10
OTHER_SCOPE = "9" * 64
VIDEO_SPEC = {"kind": "video", "id": "BV1REx46NEc4"}
PROTOCOL_VERSION = "3d791f3.1"


def v2(name, *members):
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-02A RED: 冻结接口 {name} 尚未实现，请按矩阵创建：{exc}")
    missing = [member for member in members if not hasattr(module, member)]
    if missing:
        pytest.fail(f"QA-02A RED: {name} 缺少冻结接口成员 {missing}")
    return module


@pytest.fixture
def service(tmp_path):
    node = v2("hydrolitagent.worker.node", "Service")
    return node.Service(tmp_path.resolve() / "jobs", TOKEN)


# ------------------------------------------------------------- import graph
def test_worker_package_imports_without_legacy_modules():
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys\n"
         "import hydrolitagent.worker.contract\n"
         "import hydrolitagent.worker.node\n"
         "import hydrolitagent.worker.reader\n"
         "import hydrolitagent.worker.runner\n"
         "import hydrolitagent.worker.pipeline\n"
         "import hydrolitagent.worker.service\n"
         "import hydrolitagent.worker.transport\n"
         "bad = sorted(\n"
         "    m for m in sys.modules\n"
         "    if m == 'scripts' or m.startswith(('scripts.', 'hydrolitagent.daoyuan'))\n"
         ")\n"
         "print('OK' if not bad else 'BAD:' + ','.join(bad))\n"],
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-02A RED: worker 包导入失败（接口未实现或依赖了 scripts/旧专属包）：\n"
            + result.stderr[-1500:]
        )
    assert result.stdout.strip() == "OK", f"新包拖入了旧依赖：{result.stdout}"


# ---------------------------------------------------------------- contract
def test_contract_keeps_job_hash_version_and_spec_protocol():
    contract = v2(
        "hydrolitagent.worker.contract",
        "JOB",
        "HASH",
        "VERSION",
        "valid_spec",
        "fingerprint",
    )
    # 协议版本字面固定，不导入将被退役的旧包来断言。
    assert contract.VERSION == PROTOCOL_VERSION
    assert contract.JOB.fullmatch(JOB) and not contract.JOB.fullmatch("xyz")
    assert contract.HASH.fullmatch(SCOPE) and not contract.HASH.fullmatch("short")
    assert contract.valid_spec(dict(VIDEO_SPEC)) is True
    assert contract.valid_spec({"kind": "video", "id": "not-a-video"}) is False
    assert contract.valid_spec({"kind": "playlist", "id": "x"}) is False
    assert re.fullmatch("[0-9a-f]{64}", contract.fingerprint("雷达".encode()))


# -------------------------------------------------------------------- node
def test_node_service_synthetic_task_lifecycle_and_ownership(service):
    common = v2("hydrolitagent.common", "Problem")
    contract = v2("hydrolitagent.worker.contract", "VERSION")
    assert contract.VERSION == PROTOCOL_VERSION
    report = service.call(JOB, SCOPE, "submit", dict(VIDEO_SPEC))
    assert report["status"] == "queued" and report["version"] == PROTOCOL_VERSION
    # 幂等：同任务同归属同规格重复提交返回原状态。
    assert service.call(JOB, SCOPE, "submit", dict(VIDEO_SPEC)) == report
    with pytest.raises(common.Problem):
        service.call(JOB, SCOPE, "submit", {"kind": "video", "id": "BV1REx46NEc5"})
    with pytest.raises(common.Problem):
        service.call(JOB, OTHER_SCOPE, "submit", dict(VIDEO_SPEC))
    # 归属隔离：另一个 scope 看不到这个任务。
    with pytest.raises(common.Problem):
        service.call(JOB, OTHER_SCOPE, "status")
    # 已取消的任务重发必须保持 cancelled，claim 不得复活它（实测旧语义）。
    assert service.call(JOB, SCOPE, "cancel")["status"] == "cancelled"
    resumed = service.call(JOB, SCOPE, "submit", dict(VIDEO_SPEC))
    assert resumed["status"] == "cancelled"
    assert service.claim() is None
    # 重启恢复、retry 与 RPC 全部使用独立新任务。
    service.call(JOB2, SCOPE, "submit", dict(VIDEO_SPEC))
    claimed, spec = service.claim()
    assert claimed == JOB2 and spec == VIDEO_SPEC
    assert service.call(JOB2, SCOPE, "status")["status"] == "running"
    restarted = type(service)(service.root, TOKEN)
    restarted.recover()
    assert service.call(JOB2, SCOPE, "status")["status"] == "interrupted"
    with pytest.raises(common.Problem, match="RETRY_DENIED"):
        restarted.call(JOB2, SCOPE, "retry", {"attempt": 3})
    restarted.call(JOB2, SCOPE, "retry", {"attempt": 1})
    assert service.call(JOB2, SCOPE, "status")["status"] == "queued"
    # RPC 门：无 Bearer 或错令牌一律拒绝；放行的 RPC 对应同一新任务。
    env = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/v1/" + JOB2 + "/status",
        "HTTP_X_SCOPE": SCOPE,
        "CONTENT_LENGTH": "0",
        "wsgi.input": io.BytesIO(b""),
    }
    for auth in ("", "Bearer wrong", "bearer " + TOKEN.lower()):
        with pytest.raises(common.Problem, match="FORBIDDEN"):
            service.rpc({**env, "HTTP_AUTHORIZATION": auth})
    ok = service.rpc({**env, "HTTP_AUTHORIZATION": "Bearer " + TOKEN})
    assert ok["status"] == "queued"


# ---------------------------------------------------------------- pipeline
def test_pipeline_assert_node_requires_dedicated_flag_and_refuses_gateway(
    monkeypatch,
):
    pipeline = v2("hydrolitagent.worker.pipeline", "assert_node")
    common = v2("hydrolitagent.common", "Problem")
    monkeypatch.delenv("MYLIBRARY_DEDICATED_NODE", raising=False)
    for key in list(os.environ):
        if key.startswith("HERMES_"):
            monkeypatch.delenv(key, raising=False)
    with pytest.raises(common.Problem, match="DEDICATED_NODE_REQUIRED"):
        pipeline.assert_node()
    # 专用节点标志齐全且无网关环境时放行（平台判定用 monkeypatch 保持可移植；
    # 专用节点本身不得存在网关 profile 目录）。
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("MYLIBRARY_DEDICATED_NODE", "1")
    pipeline.assert_node()
    monkeypatch.setenv("HERMES_PROFILE", "qa-synthetic")
    with pytest.raises(common.Problem, match="DEDICATED_NODE_REQUIRED"):
        pipeline.assert_node()


# ------------------------------------------------------------------ runner
def test_runner_environment_isolates_brief_credentials_and_pins_pythonpath(
    tmp_path, monkeypatch
):
    runner = v2("hydrolitagent.worker.runner", "environment")
    root = tmp_path.resolve() / "job"
    root.mkdir()
    monkeypatch.setenv("DASHSCOPE_API_KEY", "secret-key")
    monkeypatch.setenv("DASHSCOPE_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "other-secret")
    brief = runner.environment(root, {"kind": "brief"})
    # brief 不携带任何模型凭据。
    for key in ("DASHSCOPE_API_KEY", "DASHSCOPE_BASE_URL", "DEEPSEEK_API_KEY"):
        assert key not in brief
    video = runner.environment(root, dict(VIDEO_SPEC))
    assert video["DASHSCOPE_API_KEY"] == "secret-key"
    assert video["DEEPSEEK_API_KEY"] == "other-secret"
    # PYTHONPATH 是新包父级的父级（仓库根）。
    expected = str(Path(runner.__file__).resolve().parents[2])
    assert brief["PYTHONPATH"] == expected == str(REPO)
    assert video["PYTHONPATH"] == expected
    assert brief["HOME"] == str(root) and brief["TMPDIR"] == str(root)
    assert brief["MYLIBRARY_DEDICATED_NODE"] == "1"
    assert brief["PYTHONNOUSERSITE"] == "1"
    assert brief["PYTHONUTF8"] == "1"


def test_runner_pythonpath_finds_pipeline_from_foreign_cwd(tmp_path):
    v2("hydrolitagent.worker.runner", "environment")
    v2("hydrolitagent.worker.pipeline", "assert_node")
    workdir = tmp_path / "elsewhere"
    workdir.mkdir()
    result = subprocess.run(
        [sys.executable, "-P", "-c", "import hydrolitagent.worker.pipeline; print('ok')"],
        cwd=workdir,
        env={"PYTHONPATH": str(REPO), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-02A RED: PYTHONPATH=仓库根 时无法从非项目 cwd 导入 worker.pipeline：\n"
            + result.stderr[-1500:]
        )
    assert result.stdout.strip() == "ok"


def test_runner_spawns_new_entry_without_legacy_module_names(tmp_path, monkeypatch):
    runner = v2("hydrolitagent.worker.runner", "run_one", "environment")
    pipeline = v2("hydrolitagent.worker.pipeline", "assert_node")
    node = v2("hydrolitagent.worker.node", "Service")
    service = node.Service(tmp_path.resolve() / "jobs", TOKEN)
    service.call(JOB2, SCOPE, "submit", dict(VIDEO_SPEC))
    # 合成条件：解除平台守卫，并固定预检与磁盘余量，不探测真实模型或磁盘。
    monkeypatch.setattr(pipeline, "assert_node", lambda: None)
    monkeypatch.setattr(pipeline, "preflight", lambda: None)
    monkeypatch.setattr(node, "free_space", lambda root, quota=0: 16 * 1024**3)
    monkeypatch.setattr(node, "used_bytes", lambda root: 0)
    captured = {}

    def fake_popen(argv, **kwargs):
        captured["argv"] = argv
        captured["cwd"] = kwargs.get("cwd")
        captured["env"] = kwargs.get("env")
        captured["start_new_session"] = kwargs.get("start_new_session")
        raise OSError("stop before real spawn")

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    assert runner.run_one(service) is True
    assert captured["argv"] == [sys.executable, "-P", "-m", "hydrolitagent.worker.pipeline"]
    assert "daoyuan" not in " ".join(captured["argv"])
    assert Path(captured["cwd"]) == service.root / JOB2
    assert captured["env"]["MYLIBRARY_DEDICATED_NODE"] == "1"
    assert captured["env"]["PYTHONPATH"] == str(REPO)
    assert captured["start_new_session"] is True
    assert service.call(JOB2, SCOPE, "status")["status"] == "failed"
    assert service.claim() is None


# --------------------------------------------------------------- transport
def _write_worker_config(base, origin, token):
    config = base / "worker.json"
    config.write_text(json.dumps({"origin": origin, "token": token}), encoding="utf-8")
    if os.name == "posix":
        config.chmod(0o600)
    return config


def _protocol_client(transport, tmp_path, origin="https://worker.example", token="y" * 64):
    """Client 实例：POSIX 走真实构造与权限检查；Windows 用手工字段验证协议，
    不要求平台放宽 Worker 配置权限。"""
    if os.name == "posix":
        _write_worker_config(tmp_path, origin, token)
        return transport.Client(tmp_path / "state", JOB2, SCOPE)
    client = object.__new__(transport.Client)
    client.origin = origin
    client.token = token
    client.context = None
    client.path = "/v1/" + JOB2 + "/"
    client.scope = SCOPE
    return client


def test_transport_config_rules_are_platform_honest(tmp_path):
    transport = v2("hydrolitagent.worker.transport", "Client", "MINI_ORIGIN")
    common = v2("hydrolitagent.common", "Problem")
    assert transport.MINI_ORIGIN == "https://mylibrary-api:8765"
    # 缺失配置文件在任何平台都是 NODE_NOT_CONFIGURED。
    with pytest.raises(common.Problem, match="NODE_NOT_CONFIGURED"):
        transport.Client(tmp_path / "state", JOB2, SCOPE)
    if os.name == "posix":
        # POSIX 上严格验证文件权限后放行合法配置。
        _write_worker_config(tmp_path, "https://worker.example", "y" * 64)
        client = transport.Client(tmp_path / "state", JOB2, SCOPE)
        assert client.origin == "https://worker.example"
        bad = tmp_path / "bad"
        bad.mkdir()
        _write_worker_config(bad, "http://insecure.example", "x" * 64)
        with pytest.raises(common.Problem, match="INVALID_NODE_CONFIG"):
            transport.Client(bad / "state", JOB2, SCOPE)
    else:
        # Windows 无法验证 POSIX 权限位：读取可用配置明确拒绝，绝不放宽。
        _write_worker_config(tmp_path, "https://worker.example", "y" * 64)
        with pytest.raises(common.Problem, match="INVALID_NODE_CONFIG"):
            transport.Client(tmp_path / "state", JOB2, SCOPE)


def test_transport_rejects_offline_node_and_version_mismatch(tmp_path, monkeypatch):
    transport = v2("hydrolitagent.worker.transport", "Client")
    common = v2("hydrolitagent.common", "Problem")
    client = _protocol_client(transport, tmp_path.resolve())
    replies = {}

    class FakeConnection:
        def __init__(self, host, timeout=None, context=None):
            self.host = host

        def request(self, method, path, body=None, headers=None):
            assert method == "POST" and path.startswith("/v1/" + JOB2 + "/")
            assert headers["Authorization"] == "Bearer " + "y" * 64
            assert headers["X-Scope"] == SCOPE

        def getresponse(self):
            class Reply:
                status = 200
                data = json.dumps(replies["doctor"], ensure_ascii=False).encode()

                def read(self, limit):
                    return self.data[:limit]

            return Reply()

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", FakeConnection)
    replies["doctor"] = {"status": "offline"}
    with pytest.raises(common.Problem, match="NODE_OFFLINE"):
        client.check(False)
    replies["doctor"] = {"status": "online", "version": "wrong-version"}
    with pytest.raises(common.Problem, match="PC_VERSION_MISMATCH"):
        client.check(False)
    replies["doctor"] = {"status": "online", "version": PROTOCOL_VERSION}
    client.check(False)
    replies["doctor"] = {
        "status": "online",
        "version": PROTOCOL_VERSION,
        "video_configured": False,
    }
    with pytest.raises(common.Problem, match="NODE_VIDEO_UNAVAILABLE"):
        client.check(True)


# ------------------------------------------------------------------ reader
def test_reader_render_escapes_untrusted_note_html():
    reader = v2("hydrolitagent.worker.reader", "render")
    info = {"title": "样例<script>", "files": ["note.md", "transcript.json"]}
    html = reader.render("正文<script>alert(1)</script>", info).decode("utf-8")
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "样例&lt;script&gt;" in html
