"""This process's memory, now and at its peak, in MiB, for the measuring tools. A failure is an error, never 0.

Windows: GetProcessMemoryInfo (WorkingSetSize, PeakWorkingSetSize) on the handle of GetCurrentProcess. Both are
declared with their real types: the process handle is a 64-bit HANDLE (c_void_p). Left undeclared, ctypes takes
the return value as a 32-bit int and passes that on, the call fails with ERROR_INVALID_HANDLE (WinError 6), and an
unchecked result read as 0 MiB (S32 runtime R1 on Windows). The result is checked and GetLastError reported.
Linux: VmRSS and VmHWM of /proc/self/status. Elsewhere: ru_maxrss (peak only; "now" is then that peak too).
"""

from __future__ import annotations

import ctypes
import sys

MIB = 1048576.0


class MemoryProbeError(OSError):
    pass


def _pmc_type():
    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):  # noqa: N801 - Windows name; DWORD is 32 bits on Windows
        _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    return PROCESS_MEMORY_COUNTERS


def declare(kernel32, psapi=None):
    """Give the two functions their real signatures. Returns (GetCurrentProcess, GetProcessMemoryInfo, PMC)."""
    from ctypes import wintypes

    pmc = _pmc_type()
    current = kernel32.GetCurrentProcess
    current.argtypes = []
    current.restype = wintypes.HANDLE
    info = getattr(kernel32, "K32GetProcessMemoryInfo", None)  # Windows 7+; psapi.dll forwards to it
    if info is None:
        info = psapi.GetProcessMemoryInfo
    info.argtypes = [wintypes.HANDLE, ctypes.POINTER(pmc), wintypes.DWORD]
    info.restype = wintypes.BOOL
    return current, info, pmc


def windows_mib(kernel32=None, psapi=None, last_error=None) -> tuple[float, float]:
    if kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        last_error = ctypes.get_last_error
    current, info, pmc = declare(kernel32, psapi)
    c = pmc()
    c.cb = ctypes.sizeof(pmc)
    handle = current()
    if not info(handle, ctypes.byref(c), c.cb):
        err = last_error() if last_error is not None else 0
        raise MemoryProbeError(err, f"GetProcessMemoryInfo failed (WinError {err})")
    if c.WorkingSetSize <= 0 or c.PeakWorkingSetSize < c.WorkingSetSize:
        raise MemoryProbeError(0, f"GetProcessMemoryInfo gave {c.WorkingSetSize} / peak {c.PeakWorkingSetSize} bytes")
    return c.WorkingSetSize / MIB, c.PeakWorkingSetSize / MIB


def linux_status_kb(status_text: str | None = None) -> dict:
    if status_text is None:
        with open("/proc/self/status", encoding="ascii", errors="replace") as f:
            status_text = f.read()
    kb = {}
    for line in status_text.splitlines():
        key, _, rest = line.partition(":")
        if key in ("VmRSS", "VmHWM", "RssAnon", "RssFile") and rest.split():
            kb[key] = float(rest.split()[0])
    return kb


def linux_mib(status_text: str | None = None) -> tuple[float, float]:
    kb = linux_status_kb(status_text)
    if not kb.get("VmRSS") or not kb.get("VmHWM"):
        raise MemoryProbeError(0, "VmRSS / VmHWM missing in /proc/self/status")
    return kb["VmRSS"] / 1024.0, kb["VmHWM"] / 1024.0


def memory_mib() -> dict:
    """{"now_mib", "peak_mib", "method"} (Linux adds "anon_mib", "file_mib"); raises MemoryProbeError when it cannot
    be measured."""
    if sys.platform == "win32":
        now, peak = windows_mib()
        method = "GetProcessMemoryInfo working set"
    elif sys.platform.startswith("linux"):
        now, peak = linux_mib()
        method = "/proc/self/status VmRSS/VmHWM"
        kb = linux_status_kb()
        if "RssAnon" in kb and "RssFile" in kb:  # file pages include mapped kernel files (vary with the disk cache)
            return {"now_mib": round(now, 2), "peak_mib": round(peak, 2), "method": method,
                    "anon_mib": round(kb["RssAnon"] / 1024.0, 2), "file_mib": round(kb["RssFile"] / 1024.0, 2)}
    else:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (MIB if sys.platform == "darwin" else 1024.0)
        if peak <= 0:
            raise MemoryProbeError(0, "ru_maxrss is 0")
        now, method = peak, "ru_maxrss (peak only)"
    return {"now_mib": round(now, 2), "peak_mib": round(peak, 2), "method": method}


def measure() -> dict:
    """Like memory_mib(), with the failure written down instead of raised: {"error": "..."} and no numbers."""
    try:
        return memory_mib()
    except Exception as exc:  # noqa: BLE001 - reported, never turned into 0
        return {"error": f"{type(exc).__name__}: {exc}"}
