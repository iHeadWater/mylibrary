"""QA-01 T02 RED: frozen client context, auth registry and approval store.

Owner: auth/approvals. Frozen interface (do not narrow when implementing),
all under ``hydrolitagent.library_service`` and built on
``hydrolitagent.common.Problem``:

- ``context.Caller`` — frozen dataclass in ADR order ``client_id``,
  ``client_type``, ``subject_id``, ``session_id``, ``message_id``,
  ``permissions`` (frozenset[str]); ``caller.scope(vault, marker)`` is a stable
  ownership identifier that ignores message id and permission changes.
- ``auth.Registry(records)`` — client records ``id``/``type``/``enabled``/
  ``permissions``/``token_sha256``, gateway records additionally
  ``subject_id`` and ``gateway_sha256``. Digests and raw tokens are 64-char
  lowercase hex. Duplicate ids or credentials, unknown fields/permissions and
  incomplete records are rejected; ``enabled=False`` records stay valid in the
  registry but never authenticate. ``registry.authenticate(token, headers)``
  takes the raw token (no Bearer) and a possibly-duplicated, case-insensitive
  ``(str, str)`` header sequence; the four ``X-MyLibrary-*`` context headers
  carry 64-char lowercase hex synthetic identities. A gateway without any
  trusted headers is capped at ``topics.read``; conflicting, spoofed, disabled
  or incomplete inputs are rejected.
- ``auth.require(caller, tool, args)`` — static permission gate (dynamic task
  ownership and deployment switches are batch 2). Combined permissions:
  ``submit_job`` with ``preserved`` and ``preview_change`` with ``job`` need
  ``archive.write`` + ``worker.execute``.
- ``approvals.ApprovalStore(directory)`` — persistent independent approvals:
  ``record``/``require(caller, *, vault, marker, job, action, confirmation,
  preview_message, created, now)``. Trusted full-header gateway callers only;
  the confirmation must come from a different message than the preview; one
  hour validity; bound to scope, task, action and preview message; records
  survive restart. ``job`` is 20-char lowercase hex, ``confirmation`` 64-char;
  actions are ``preserve_file`` / ``authorize_job`` / ``commit_change``.

Every test asserts real behavior; missing modules fail loudly per test, never
at collection. No network, no skips.
"""

import dataclasses
import hashlib
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

PC_TOKEN = "a" * 64
GW_TOKEN = "b" * 64
GATEWAY_TOKEN = "1" * 64
SUBJECT = "c" * 64
SESSION = "d" * 64
MESSAGE = "e" * 64
ALT_MESSAGE = "f" * 64
OTHER_SESSION = "9" * 64
JOB = "ab" * 10
JOB2 = "cd" * 10
CONFIRMATION = "e" * 64
OTHER_CONFIRMATION = "3" * 64
CREATED = 1_000_000_000


def v2(name, *members):
    try:
        module = importlib.import_module(name)
    except ModuleNotFoundError as exc:
        pytest.fail(f"QA-01 RED: 冻结接口 {name} 尚未实现，请按矩阵创建：{exc}")
    missing = [member for member in members if not hasattr(module, member)]
    if missing:
        pytest.fail(f"QA-01 RED: {name} 缺少冻结接口成员 {missing}")
    return module


def digest_of(token):
    return hashlib.sha256(token.encode()).hexdigest()


def base_records():
    return [
        {
            "id": "pc",
            "type": "local",
            "enabled": True,
            "token_sha256": digest_of(PC_TOKEN),
        },
        {
            "id": "gw",
            "type": "gateway",
            "enabled": True,
            "permissions": [
                "topics.read",
                "notes.read",
                "archive.write",
                "worker.execute",
            ],
            "token_sha256": digest_of(GW_TOKEN),
            "subject_id": SUBJECT,
            "gateway_sha256": digest_of(GATEWAY_TOKEN),
        },
    ]


def gateway_headers(
    subject=SUBJECT, session=SESSION, message=MESSAGE, gateway=GATEWAY_TOKEN
):
    return [
        ("X-MyLibrary-Subject", subject),
        ("X-MyLibrary-Session", session),
        ("X-MyLibrary-Message", message),
        ("X-MyLibrary-Gateway", gateway),
    ]


@pytest.fixture
def problem():
    return v2("hydrolitagent.common", "Problem").Problem


@pytest.fixture
def context():
    return v2("hydrolitagent.library_service.context", "Caller")


@pytest.fixture
def auth():
    return v2("hydrolitagent.library_service.auth", "Registry", "require")


@pytest.fixture
def registry(auth):
    return auth.Registry(base_records())


@pytest.fixture
def approval_setup(tmp_path, registry, context, problem):
    approvals = v2("hydrolitagent.library_service.approvals", "ApprovalStore")
    directory = tmp_path / "approvals"
    directory.mkdir()
    store = approvals.ApprovalStore(directory)
    recorder = registry.authenticate(GW_TOKEN, gateway_headers())
    executor = registry.authenticate(GW_TOKEN, gateway_headers(message=ALT_MESSAGE))
    static = registry.authenticate(GW_TOKEN, ())
    pc = registry.authenticate(PC_TOKEN, ())
    return store, approvals, directory, recorder, executor, static, pc


def caller_with(context, permissions, client_id="app", client_type="local"):
    return context.Caller(
        client_id, client_type, SUBJECT, SESSION, MESSAGE, frozenset(permissions)
    )


def approval_kwargs(**over):
    kwargs = dict(
        vault="demo",
        marker="sample-id",
        job=JOB,
        action="authorize_job",
        confirmation=CONFIRMATION,
        preview_message=MESSAGE,
        created=CREATED,
        now=CREATED + 60,
    )
    kwargs.update(over)
    return kwargs


# ------------------------------------------------------------------ Caller
def test_caller_is_frozen_in_adr_order_and_scope_is_stable(context):
    assert [f.name for f in dataclasses.fields(context.Caller)] == [
        "client_id",
        "client_type",
        "subject_id",
        "session_id",
        "message_id",
        "permissions",
    ]
    caller = context.Caller(
        "gw", "gateway", SUBJECT, SESSION, MESSAGE, frozenset({"topics.read"})
    )
    assert caller.client_id == "gw" and caller.client_type == "gateway"
    assert caller.subject_id == SUBJECT and caller.session_id == SESSION
    assert caller.message_id == MESSAGE
    assert caller.permissions == frozenset({"topics.read"})
    assert isinstance(caller.permissions, frozenset)
    with pytest.raises(dataclasses.FrozenInstanceError):
        caller.message_id = ALT_MESSAGE
    # 归属只看客户端、主体与会话；消息号与权限变化不改变归属。
    shifted = context.Caller("gw", "gateway", SUBJECT, SESSION, ALT_MESSAGE, frozenset())
    scope = caller.scope("demo", "sample-id")
    assert isinstance(scope, str) and scope
    assert scope == caller.scope("demo", "sample-id")
    assert scope == shifted.scope("demo", "sample-id")
    assert scope != caller.scope("other", "sample-id")
    assert scope != caller.scope("demo", "other-id")
    elsewhere = context.Caller(
        "gw", "gateway", SUBJECT, OTHER_SESSION, MESSAGE, frozenset({"topics.read"})
    )
    assert scope != elsewhere.scope("demo", "sample-id")


# ----------------------------------------------------------------- Registry
def test_registry_accepts_valid_records(auth):
    assert auth.Registry(base_records()) is not None
    assert auth.Registry([base_records()[0]]) is not None


def test_registry_rejects_invalid_records_and_duplicate_credentials(auth, problem):
    pc, gw = base_records()
    variants = [
        # 重复凭据与重复标识
        [pc, dict(gw, token_sha256=digest_of(PC_TOKEN))],
        base_records()
        + [
            dict(
                gw,
                id="gw2",
                token_sha256=digest_of("2" * 64),
                gateway_sha256=digest_of(GATEWAY_TOKEN),
            )
        ],
        [pc, dict(pc, id="pc2")],
        # 摘要格式：64 位小写十六进制
        [dict(pc, token_sha256=digest_of(PC_TOKEN).upper())],
        [dict(pc, token_sha256="a" * 63)],
        [dict(pc, token_sha256="z" * 64)],
        [dict(pc, token_sha256=7)],
        # 注册表不存明文令牌
        [dict(pc, token="raw-token-kept-here")],
        # 非法字段与权限
        [dict(pc, type="robot")],
        [dict(pc, id="")],
        [dict(pc, id=5)],
        [dict(pc, enabled="yes")],
        [dict(pc, permissions="topics.read")],
        [dict(pc, permissions=["topics.read", "vault.write"])],
        [dict(pc, permissions=["topics.read", 7])],
        # gateway 专属字段缺失或不该出现在 local 上
        [dict(gw, permissions=["topics.read"], subject_id=SUBJECT)],
        [
            dict(
                gw,
                permissions=["topics.read"],
                gateway_sha256=digest_of(GATEWAY_TOKEN),
            )
        ],
        [dict(pc, subject_id=SUBJECT)],
        [dict(pc, gateway_sha256=digest_of(GATEWAY_TOKEN))],
    ]
    for records in variants:
        with pytest.raises(problem):
            auth.Registry(records)


def test_registry_authenticates_local_client_with_raw_token(registry, context, problem):
    caller = registry.authenticate(PC_TOKEN, ())
    assert isinstance(caller, context.Caller)
    assert caller.client_id == "pc" and caller.client_type == "local"
    # 缺省 permissions 仅 topics.read。
    assert caller.permissions == frozenset({"topics.read"})
    for bad in (
        "Bearer " + PC_TOKEN,  # 只接受原始 token，不解析 Bearer 前缀
        "9" * 64,
        PC_TOKEN[:-1] + "8",
        "",
    ):
        with pytest.raises(problem):
            registry.authenticate(bad, ())
    disabled = auth.Registry([dict(base_records()[0], enabled=False)])
    with pytest.raises(problem):
        disabled.authenticate(PC_TOKEN, ())


def test_registry_authenticates_gateway_with_trusted_headers(registry):
    caller = registry.authenticate(GW_TOKEN, gateway_headers())
    assert caller.client_id == "gw" and caller.client_type == "gateway"
    assert caller.subject_id == SUBJECT
    assert caller.session_id == SESSION and caller.message_id == MESSAGE
    assert caller.permissions == frozenset(
        {"topics.read", "notes.read", "archive.write", "worker.execute"}
    )
    lowercase = [(name.lower(), value) for name, value in gateway_headers()]
    same = registry.authenticate(GW_TOKEN, lowercase)
    assert same.session_id == SESSION and same.message_id == MESSAGE
    duplicated = [*gateway_headers(), ("X-MyLibrary-Message", MESSAGE)]
    repeated = registry.authenticate(GW_TOKEN, duplicated)
    assert repeated.message_id == MESSAGE


def test_registry_rejects_conflicting_or_incomplete_gateway_headers(
    registry, problem
):
    cases = [
        gateway_headers() + [("X-MyLibrary-Message", ALT_MESSAGE)],  # 同名冲突
        [h for h in gateway_headers() if h[0] != "X-MyLibrary-Message"],
        [h for h in gateway_headers() if h[0] != "X-MyLibrary-Gateway"],
        [h for h in gateway_headers() if h[0] != "X-MyLibrary-Subject"],
        gateway_headers(subject="owner-1"),  # 与绑定的 subject_id 不符
        gateway_headers(subject="z" * 64),
        gateway_headers(session="not-hex"),
        gateway_headers(message="f" * 63),
        gateway_headers(gateway="2" * 64),  # 网关凭据不符
        gateway_headers(gateway=""),
    ]
    for headers in cases:
        with pytest.raises(problem):
            registry.authenticate(GW_TOKEN, headers)


def test_gateway_without_trusted_headers_is_capped_at_topics_read(
    registry, auth, problem
):
    static = registry.authenticate(GW_TOKEN, ())
    assert static.permissions == frozenset({"topics.read"})
    auth.require(static, "list_topics", {"vault": "demo"})
    with pytest.raises(problem):
        auth.require(static, "read_web_note", {"url": "https://example.org/a"})
    with pytest.raises(problem):
        auth.require(static, "submit_job", {"url": "https://youtu.be/X4SyCMN4P8Y"})


# ------------------------------------------------------------------ require
def test_require_maps_common_tools_to_permissions(auth, context, problem):
    topics = caller_with(context, ["topics.read"])
    for tool, args in (
        ("list_topics", {"vault": "demo"}),
        ("get_topic", {"vault": "demo", "slug": "river"}),
        ("search_topics", {"vault": "demo", "query": "产流"}),
        ("get_topic_route", {"vault": "demo", "slug": "river"}),
    ):
        auth.require(topics, tool, args)  # 不抛出即通过
    for tool in ("read_web_note", "preview_change", "submit_job"):
        with pytest.raises(problem):
            auth.require(topics, tool, {})
    notes = caller_with(context, ["notes.read"])
    for tool, args in (
        ("read_web_note", {"url": "https://example.org/a"}),
        ("read_video_note", {"video_id": "youtube-Ab_cd-0123Z"}),
        ("list_recent_videos", {"vault": "demo"}),
    ):
        auth.require(notes, tool, args)
    with pytest.raises(problem):
        auth.require(notes, "list_topics", {"vault": "demo"})
    archive = caller_with(context, ["archive.write"])
    for tool, args in (
        ("upload_file", {"vault": "demo", "filename": "a.pdf"}),
        ("preserve_file", {"vault": "demo"}),
        ("preview_change", {"vault": "demo", "topic": "river"}),
        ("commit_change", {"vault": "demo"}),
    ):
        auth.require(archive, tool, args)
    with pytest.raises(problem):
        auth.require(
            archive,
            "submit_job",
            {"vault": "demo", "url": "https://youtu.be/X4SyCMN4P8Y"},
        )
    worker = caller_with(context, ["worker.execute"])
    for tool, args in (
        ("check_worker", {"vault": "demo"}),
        ("submit_job", {"vault": "demo", "url": "https://youtu.be/X4SyCMN4P8Y"}),
        ("authorize_job", {"vault": "demo"}),
        ("read_preview", {"vault": "demo"}),
        ("read_image", {"vault": "demo"}),
    ):
        auth.require(worker, tool, args)
    with pytest.raises(problem):
        auth.require(worker, "commit_change", {"vault": "demo"})
    with pytest.raises(problem):
        auth.require(caller_with(context, []), "list_topics", {"vault": "demo"})


def test_require_needs_combined_permissions_for_computed_changes(
    auth, context, problem
):
    worker = caller_with(context, ["worker.execute"])
    with pytest.raises(problem):
        auth.require(worker, "submit_job", {"vault": "demo", "preserved": JOB})
    with pytest.raises(problem):
        auth.require(worker, "preview_change", {"vault": "demo", "job": JOB})
    both = caller_with(context, ["archive.write", "worker.execute"])
    auth.require(both, "submit_job", {"vault": "demo", "preserved": JOB})
    auth.require(both, "preview_change", {"vault": "demo", "job": JOB})
    auth.require(
        both,
        "submit_job",
        {"vault": "demo", "url": "https://youtu.be/X4SyCMN4P8Y"},
    )


def test_require_rejects_unknown_tools_and_host_paths(auth, context, problem):
    any_caller = caller_with(context, ["topics.read"])
    with pytest.raises(problem):
        auth.require(any_caller, "drop_topic", {"vault": "demo"})
    with pytest.raises(problem):
        auth.require(any_caller, "", {})
    archive = caller_with(context, ["archive.write", "worker.execute"])
    # ADR：工具参数只含业务数据，不得指定主机路径或实际库位置。
    with pytest.raises(problem):
        auth.require(
            archive,
            "submit_job",
            {
                "vault": "demo",
                "url": "https://youtu.be/X4SyCMN4P8Y",
                "path": "/host/secret",
            },
        )
    with pytest.raises(problem):
        auth.require(
            any_caller, "list_topics", {"vault": "demo", "drive": "gdrive:other"}
        )


# --------------------------------------------------------------- approvals
@pytest.fixture
def recorded(approval_setup):
    store, _approvals, _directory, recorder, executor, static, pc = approval_setup
    store.record(recorder, **approval_kwargs())
    return store, approval_setup


def test_approval_store_records_and_requires_gateway_confirmation(recorded, problem):
    store, setup = recorded
    _store, _approvals, directory, _recorder, executor, _static, _pc = setup
    # 执行请求来自原会话，消息号可以不同。
    store.require(executor, **approval_kwargs())
    # 同一条记录在组件重启后仍然可验证。
    approvals = v2("hydrolitagent.library_service.approvals", "ApprovalStore")
    approvals.ApprovalStore(directory).require(executor, **approval_kwargs())
    with pytest.raises(problem):
        store.require(executor, **approval_kwargs(job="ff" * 10))


def test_approval_store_rejects_same_message_non_gateway_and_static_gateway(
    approval_setup, problem
):
    store, _approvals, _directory, recorder, _executor, static, pc = approval_setup
    # 确认事件必须是主人的另一条明确回复，同一消息不得自批准。
    with pytest.raises(problem):
        store.record(
            recorder, **approval_kwargs(preview_message=recorder.message_id)
        )
    with pytest.raises(problem):
        store.record(pc, **approval_kwargs())
    with pytest.raises(problem):
        store.record(static, **approval_kwargs())


def test_approval_store_enforces_one_hour_window(approval_setup, problem):
    store, _approvals, _directory, recorder, executor, _static, _pc = approval_setup
    store.record(recorder, **approval_kwargs())
    store.require(executor, **approval_kwargs(now=CREATED + 3500))
    with pytest.raises(problem):
        store.require(executor, **approval_kwargs(now=CREATED + 3700))


def test_approval_store_binds_scope_task_action_and_preview(
    approval_setup, context, problem
):
    store, _approvals, _directory, recorder, executor, _static, pc = approval_setup
    store.record(recorder, **approval_kwargs())
    for changed in (
        approval_kwargs(vault="other"),
        approval_kwargs(marker="other-id"),
        approval_kwargs(job=JOB2),
        approval_kwargs(action="commit_change"),
        approval_kwargs(preview_message=ALT_MESSAGE),
        approval_kwargs(confirmation=OTHER_CONFIRMATION),
        approval_kwargs(created=CREATED + 500),
    ):
        with pytest.raises(problem):
            store.require(executor, **changed)
    # 确认事件不能跨任务或跨阶段复用。
    store.record(
        recorder,
        **approval_kwargs(
            job=JOB2, action="commit_change", confirmation=OTHER_CONFIRMATION
        ),
    )
    with pytest.raises(problem):
        store.require(executor, **approval_kwargs(job=JOB2, action="authorize_job"))
    with pytest.raises(problem):
        store.require(executor, **approval_kwargs(job=JOB, action="commit_change"))
    # 归属不同会话或客户端的执行请求不能使用该授权。
    other_session = context.Caller(
        "gw",
        "gateway",
        SUBJECT,
        OTHER_SESSION,
        ALT_MESSAGE,
        frozenset({"topics.read", "notes.read", "archive.write", "worker.execute"}),
    )
    with pytest.raises(problem):
        store.require(other_session, **approval_kwargs())
    with pytest.raises(problem):
        store.require(pc, **approval_kwargs())


def test_approval_store_validates_job_action_confirmation_formats(
    approval_setup, problem
):
    store, _approvals, _directory, recorder, executor, _static, _pc = approval_setup
    for bad in (
        approval_kwargs(job="xyz"),
        approval_kwargs(job="ab" * 9),
        approval_kwargs(job="AB" * 10),
        approval_kwargs(confirmation="E" * 64),
        approval_kwargs(confirmation="e" * 63),
        approval_kwargs(confirmation="not-hex"),
        approval_kwargs(action="drop_topic"),
        approval_kwargs(action=""),
        approval_kwargs(vault="Not Valid!"),
        approval_kwargs(marker=""),
    ):
        with pytest.raises(problem):
            store.record(recorder, **bad)
    with pytest.raises(problem):
        store.require(executor, **approval_kwargs(job="ff" * 10))
    # 未记录过的授权一律拒绝。
    with pytest.raises(problem):
        store.require(executor, **approval_kwargs(confirmation=OTHER_CONFIRMATION))


def test_new_auth_modules_do_not_depend_on_scripts_or_legacy_packages():
    result = subprocess.run(
        [sys.executable, "-c",
         "import sys\n"
         "import hydrolitagent.common\n"
         "import hydrolitagent.library_service.context\n"
         "import hydrolitagent.library_service.auth\n"
         "import hydrolitagent.library_service.approvals\n"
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
        timeout=120,
    )
    if result.returncode != 0:
        pytest.fail(
            "QA-01 RED: 新 auth/approval 模块导入失败（接口未实现或依赖了 scripts/旧专属包）：\n"
            + result.stderr[-1500:]
        )
    assert result.stdout.strip() == "OK", f"新模块拖入了旧依赖：{result.stdout}"
