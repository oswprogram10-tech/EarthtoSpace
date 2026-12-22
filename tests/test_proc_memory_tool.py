"""S32 runtime R2: the memory figure of the measuring tools (tools/proc_memory.py) is right or an error, never 0.

R1 on Windows: GetCurrentProcess / GetProcessMemoryInfo were called without their types, the 64-bit process handle
was cut to a 32-bit int, the call failed with WinError 6 and the unchecked structure read as 0 MiB. The Windows
calls are checked here with stand-in DLL functions (their declared types, the failure path); the real call runs
in the Windows checks of the tools.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import proc_memory as M  # noqa: E402


class Fn:
    def __init__(self, result):
        self.result, self.argtypes, self.restype, self.calls = result, None, ctypes.c_int, []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result(*args) if callable(self.result) else self.result


class Kernel32:
    def __init__(self, ok: bool, k32: bool = True, working=600 * 1048576, peak=640 * 1048576):
        self.GetCurrentProcess = Fn(0xFFFFFFFFFFFFFFFF)  # the pseudo handle, a 64-bit -1

        def info(handle, ref, cb):
            if not ok:
                return 0
            pmc = ref._obj
            assert cb == ctypes.sizeof(pmc) and pmc.cb == cb
            pmc.WorkingSetSize, pmc.PeakWorkingSetSize = working, peak
            return 1

        if k32:
            self.K32GetProcessMemoryInfo = Fn(info)
        self.info = info


def test_the_handle_and_the_call_have_their_real_types():
    k = Kernel32(ok=True)
    M.windows_mib(k, last_error=lambda: 0)
    assert k.GetCurrentProcess.restype is wintypes.HANDLE and k.GetCurrentProcess.argtypes == []
    assert ctypes.sizeof(wintypes.HANDLE) == ctypes.sizeof(ctypes.c_void_p)  # 8 bytes on 64-bit Python
    f = k.K32GetProcessMemoryInfo
    assert f.argtypes[0] is wintypes.HANDLE and f.argtypes[2] is wintypes.DWORD and f.restype is wintypes.BOOL
    assert f.calls[0][0] == 0xFFFFFFFFFFFFFFFF  # the handle is passed on whole
    pmc = M._pmc_type()
    assert ctypes.sizeof(pmc) == 8 + 8 * ctypes.sizeof(ctypes.c_size_t)  # 72 bytes on 64-bit (MS docs layout)


def test_values_are_mib_of_the_working_set():
    assert M.windows_mib(Kernel32(ok=True), last_error=lambda: 0) == (600.0, 640.0)


def test_psapi_is_used_when_kernel32_lacks_the_k32_name():
    class Psapi:
        GetProcessMemoryInfo = None

    k = Kernel32(ok=True, k32=False)
    p = Psapi()
    p.GetProcessMemoryInfo = Fn(k.info)
    assert M.windows_mib(k, p, last_error=lambda: 0) == (600.0, 640.0)
    assert p.GetProcessMemoryInfo.restype is wintypes.BOOL


def test_a_failed_call_is_an_error_with_its_code_never_zero():
    with pytest.raises(M.MemoryProbeError, match="WinError 6"):
        M.windows_mib(Kernel32(ok=False), last_error=lambda: 6)
    with pytest.raises(M.MemoryProbeError):
        M.windows_mib(Kernel32(ok=True, working=0, peak=0), last_error=lambda: 0)


def test_measure_reports_the_error_instead_of_numbers(monkeypatch):
    def broken():
        raise M.MemoryProbeError(6, "GetProcessMemoryInfo failed (WinError 6)")

    monkeypatch.setattr(M, "memory_mib", broken)
    got = M.measure()
    assert set(got) == {"error"} and "WinError 6" in got["error"]


def test_linux_status_figures():
    text = "Name:\tpython\nVmHWM:\t  587456 kB\nVmRSS:\t  574300 kB\n"
    now, peak = M.linux_mib(text)
    assert (round(now, 2), round(peak, 2)) == (560.84, 573.69)
    with pytest.raises(M.MemoryProbeError):
        M.linux_mib("Name:\tpython\n")
    kb = M.linux_status_kb(text + "RssAnon:\t  265712 kB\nRssFile:\t  308588 kB\n")
    assert kb == {"VmHWM": 587456.0, "VmRSS": 574300.0, "RssAnon": 265712.0, "RssFile": 308588.0}


def test_this_process_is_measured():
    got = M.memory_mib()
    assert got["now_mib"] > 10 and got["peak_mib"] >= got["now_mib"], got
