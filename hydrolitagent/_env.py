"""进程环境与目录可写性探针。

回答一个具体问题:**产物目录写不进去,是不是因为进程被沙箱降级了?**

Windows 的强制完整性控制(MIC)会把 Low 完整性进程的写入限制在同样低标记的位置。
某些编码助手的沙箱会给工作区目录打 ``Mandatory Label\\Low Mandatory Level`` ACE,
于是从该目录启动的解释器只能写工作区内 —— 而本仓库的产物根常常指向工作区外的
同步盘(见 ADR-0003)。两者叠加就得到 ``PermissionError 13``。

判定刻意保守:只有「Low **且** 目标在工作区外」才归因沙箱。网络请求不受完整性影响,
仓库内也照常可写,乱归因会把人引向错误方向。
"""

from __future__ import annotations

import os
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

_INTEGRITY_BY_SID = {
    "S-1-16-4096": "low",
    "S-1-16-8192": "medium",
    "S-1-16-12288": "high",
    "S-1-16-16384": "system",
}


def _query_integrity_sid() -> str | None:
    """Read the process token's integrity SID, or ``None`` when unavailable."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # 句柄在 64 位上是 8 字节；不声明原型会被 ctypes 截断成 4 字节 int，
    # 于是 OpenProcessToken 拿到无效句柄并返回 ERROR_INVALID_HANDLE。
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)
    ]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertSidToStringSidA.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p)
    ]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    token = wintypes.HANDLE()
    # TOKEN_QUERY
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise OSError(ctypes.get_last_error(), "OpenProcessToken failed")
    try:
        size = wintypes.DWORD()
        # TokenIntegrityLevel == 25
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
        if not size.value:
            return None
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 25, buffer, size, ctypes.byref(size)):
            raise OSError(ctypes.get_last_error(), "GetTokenInformation failed")
        # TOKEN_MANDATORY_LABEL { SID_AND_ATTRIBUTES { PSID Label; DWORD Attributes; } }
        sid_pointer = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents.value
        if not sid_pointer:
            return None
        text = ctypes.c_char_p()
        if not advapi32.ConvertSidToStringSidA(ctypes.c_void_p(sid_pointer), ctypes.byref(text)):
            return None
        try:
            return text.value.decode("ascii") if text.value else None
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


def process_integrity_level() -> str | None:
    """``low`` / ``medium`` / ``high`` / ``system``; ``None`` off Windows or on failure."""
    if sys.platform != "win32":
        return None
    try:
        sid = _query_integrity_sid()
    except Exception:
        # 探测失败不该让主流程失败；调用方按「未知」处理。
        return None
    return _INTEGRITY_BY_SID.get(sid) if sid else None


@dataclass(frozen=True)
class WriteProbe:
    ok: bool
    error_type: str | None = None
    error: str | None = None


def probe_writable(directory: Path) -> WriteProbe:
    """Really write and remove a process-unique file; never inspect permissions.

    Uses ``Path.write_text`` rather than ``tempfile.mkstemp``: on a Low-integrity
    process writing to a Google Drive volume, ``mkstemp`` **hangs** instead of
    raising, which turns a permission problem into an apparent performance bug.
    """
    directory = Path(directory)
    probe = directory / f".write-probe-{os.getpid()}-{uuid.uuid4().hex[:8]}.tmp"
    created = False
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe.write_text("probe", encoding="utf-8")
        created = True
    except OSError as exc:
        return WriteProbe(ok=False, error_type=type(exc).__name__, error=str(exc))
    finally:
        if created:
            try:
                probe.unlink()
            except OSError as exc:
                # 能建不能删：目录对这次运行并不真正可用，且会留下垃圾。
                return WriteProbe(ok=False, error_type=type(exc).__name__, error=str(exc))
    return WriteProbe(ok=True)


def diagnose_write_failure(
    *, integrity: str | None, external: bool, project_root: Path
) -> dict[str, str] | None:
    """Attribute a write failure to sandbox downgrade, or return ``None``.

    Only Low integrity **and** a target outside the workspace fits the pattern.
    """
    if integrity != "low" or not external:
        return None
    root = str(project_root)
    return {
        "code": "LOW_INTEGRITY_EXTERNAL_ROOT",
        "cause": (
            "当前进程是 Low 完整性（S-1-16-4096），只能写工作区内；"
            "产物根在工作区外，因此被拒绝。常见于编码助手的 Windows 沙箱"
            "给工作区目录打了 Low 完整性标签。"
        ),
        "fix": f'管理员命令行执行：icacls "{root}" /setintegritylevel Medium /T /C',
        "verify": "uv run hydrolitagent paths --check",
    }


__all__ = [
    "WriteProbe",
    "diagnose_write_failure",
    "probe_writable",
    "process_integrity_level",
]