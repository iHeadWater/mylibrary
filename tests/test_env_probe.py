"""环境探针：进程完整性级别与目录可写性。

这些是纯函数与真实文件系统探测，不调模型、不碰产物。判定逻辑的关键约束是
**只在 Low + 仓库外时才归因沙箱** —— 网络能力不受完整性影响，误报会把人引向错误方向。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from hydrolitagent import _env


# ---------------------------------------------------------------- 完整性级别
def test_integrity_level_none_on_non_windows(monkeypatch):
    monkeypatch.setattr(_env.sys, "platform", "linux")
    assert _env.process_integrity_level() is None


def test_integrity_level_parses_known_sids(monkeypatch):
    monkeypatch.setattr(_env.sys, "platform", "win32")
    for sid, expected in (
        ("S-1-16-4096", "low"),
        ("S-1-16-8192", "medium"),
        ("S-1-16-12288", "high"),
        ("S-1-16-16384", "system"),
    ):
        monkeypatch.setattr(_env, "_query_integrity_sid", lambda sid=sid: sid)
        assert _env.process_integrity_level() == expected


def test_integrity_level_unknown_sid_is_none(monkeypatch):
    monkeypatch.setattr(_env.sys, "platform", "win32")
    monkeypatch.setattr(_env, "_query_integrity_sid", lambda: "S-1-16-999")
    assert _env.process_integrity_level() is None


def test_integrity_level_query_failure_is_none(monkeypatch):
    monkeypatch.setattr(_env.sys, "platform", "win32")

    def boom():
        raise OSError("no token")

    monkeypatch.setattr(_env, "_query_integrity_sid", boom)
    assert _env.process_integrity_level() is None


# ---------------------------------------------------------------- 写探针
def test_probe_writable_ok(tmp_path):
    probe = _env.probe_writable(tmp_path)

    assert probe.ok is True
    assert probe.error is None
    # 不残留探针文件
    assert list(tmp_path.iterdir()) == []


def test_probe_writable_creates_missing_directory(tmp_path):
    target = tmp_path / "nested" / "deeper"
    probe = _env.probe_writable(target)

    assert probe.ok is True
    assert target.is_dir()
    assert list(target.iterdir()) == []


def test_probe_writable_reports_error(tmp_path, monkeypatch):
    def deny(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "write_text", deny)
    probe = _env.probe_writable(tmp_path)

    assert probe.ok is False
    assert probe.error_type == "PermissionError"
    assert "13" in probe.error


def test_probe_writable_does_not_use_mkstemp(tmp_path, monkeypatch):
    """探针必须真的能跑通；mkstemp 的禁用由下面的 AST 守卫钉住。"""
    assert _env.probe_writable(tmp_path).ok is True


# ---------------------------------------------------------------- 诊断归因
def test_diagnosis_sandbox_when_low_and_external(tmp_path):
    diag = _env.diagnose_write_failure(
        integrity="low", external=True, project_root=Path("D:/Code/mylibrary")
    )

    assert diag is not None
    assert diag["code"] == "LOW_INTEGRITY_EXTERNAL_ROOT"
    assert "setintegritylevel" in diag["fix"]
    assert "D:/Code/mylibrary" in diag["fix"] or "D:\\Code\\mylibrary" in diag["fix"]


def test_diagnosis_none_when_low_but_inside_repo():
    """仓库内可写，Low 不是原因 —— 不能误报。"""
    assert (
        _env.diagnose_write_failure(
            integrity="low", external=False, project_root=Path("D:/Code/mylibrary")
        )
        is None
    )


def test_diagnosis_none_when_medium_and_external():
    assert (
        _env.diagnose_write_failure(
            integrity="medium", external=True, project_root=Path("D:/Code/mylibrary")
        )
        is None
    )


def test_diagnosis_none_when_integrity_unknown():
    assert (
        _env.diagnose_write_failure(
            integrity=None, external=True, project_root=Path("D:/Code/mylibrary")
        )
        is None
    )

@pytest.mark.skipif(sys.platform != "win32", reason="Windows token API")
def test_integrity_level_reads_real_token():
    """真实读取必须与 whoami 一致 —— 曾因未声明 argtypes 导致句柄截断而恒返 None。"""
    import subprocess

    level = _env.process_integrity_level()
    assert level in {"low", "medium", "high", "system"}

    out = subprocess.run(
        ["whoami", "/groups"], capture_output=True, text=True, errors="replace"
    ).stdout
    sid = _env._query_integrity_sid()
    assert sid and sid in out


def test_probe_writable_fails_when_cleanup_fails(tmp_path, monkeypatch):
    """能建不能删的目录不算可写 —— 否则会留下垃圾且误报。"""
    def deny_unlink(self, *args, **kwargs):
        raise PermissionError(13, "cannot delete")

    monkeypatch.setattr(Path, "unlink", deny_unlink)
    probe = _env.probe_writable(tmp_path)

    assert probe.ok is False
    assert probe.error_type == "PermissionError"


def test_probe_does_not_call_mkstemp():
    """模块级守卫：mkstemp 在 Low + 网络盘上挂起，任何 helper 都不得改用它。"""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(_env))
    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert "mkstemp" not in called
