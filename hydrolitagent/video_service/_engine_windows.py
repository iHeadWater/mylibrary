"""Windows process-tree lifetime tied to a non-inheritable Job Object handle."""

import ctypes
from contextlib import contextmanager
from ctypes import wintypes as win


class _Limits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_longlong),
        ("job_time", ctypes.c_longlong),
        ("flags", win.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", win.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", win.DWORD),
        ("scheduling", win.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _Limits),
        ("io_counters", ctypes.c_ulonglong * 6),
        ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t),
        ("peak_process", ctypes.c_size_t),
        ("peak_job", ctypes.c_size_t),
    ]


@contextmanager
def assigned(process):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes = [win.LPVOID, win.LPCWSTR]
    create.restype = win.HANDLE
    configure = kernel.SetInformationJobObject
    configure.argtypes = [win.HANDLE, ctypes.c_int, win.LPVOID, win.DWORD]
    assign = kernel.AssignProcessToJobObject
    assign.argtypes = [win.HANDLE, win.HANDLE]
    close = kernel.CloseHandle
    close.argtypes = [win.HANDLE]

    handle = create(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not configure(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not assign(handle, int(process._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        yield
    finally:
        close(handle)
