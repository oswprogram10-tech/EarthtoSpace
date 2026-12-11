"""Explicit numeric-contract conversion of a save (B2-DET-02 / B2-DET-03, design 11.8.7 B2-U02, B2-U10). Never
automatic.

convert_save_numeric_contract(src, dst, target) is the minimal path LEGACY_A0 -> DETERMINISTIC_B_COS:

1. the source is read and fully validated by load_simulation (same checks and one-week trial tick as a load);
2. its bytes are hashed before and after: the source file is never written, moved or deleted;
3. the copy in memory gets numeric_contract = target and one history row {from, to, week, utc};
   NOTHING else changes: no money, cargo, escrow amount, contract or payment obligation is recomputed. Values
   that are derived every week (route_transport_cost, phase penalties) simply follow the new contract from the
   next tick on;
4. the det_cos domain is checked for the save's current week (B2-U03);
5. the new save is written to a temporary file of this conversion next to dst, re-read and validated (incl. the
   trial tick), and then PUBLISHED AT dst WITHOUT EVER REPLACING ANYTHING (B2-DET-03 B2-A06-D01, see below).

Publication (B2-DET-03, ATOMIC_NO_CLOBBER_PROTOCOL)
- The temporary file is created with O_CREAT | O_EXCL (a name nobody else has; an existing file or link of that
  name is never opened), written, flushed and fsync()ed, closed, then validated.
- It is published with one operating-system call that fails if ANY directory entry named dst exists at that
  moment - a regular file, a directory, a symbolic link (also a dangling one) or a hard link - whoever created
  it and whenever (also after this conversion started):
    POSIX (Linux):  link(tmp, dst), then unlink(tmp). link() never replaces and never follows a link at dst.
    Windows:        MoveFileExW(tmp, dst) without MOVEFILE_REPLACE_EXISTING (os.rename), which fails when dst
                    exists.
  The existence test and the creation are one step inside the file system, so two conversions (or any other
  program) racing for the same dst cannot both succeed and nothing is overwritten. dst never shows a partial
  file: it appears complete or not at all.
- A file system that cannot do this (POSIX link() unsupported, e.g. FAT/exFAT) makes the conversion FAIL with
  ConversionError; there is no fallback to a replacing rename. Network file systems are not verified.
- The early "dst exists?" test only gives a quick message; it is not what protects dst.

Errors (B2-DET-03 B2-A06-D03)
- Every refusal or I/O failure (missing directory, permissions, disk full, failed write/flush/fsync, failed
  publication, an existing dst) raises ConversionError with a Korean reason; its __cause__ is the original
  exception. The temporary file of this conversion is removed on every handled failure; if that removal itself
  fails, the reason says so and names the file. Unexpected programming errors are not caught.
- A process killed while converting can leave its temporary file (never a partial dst). Such files are named
  ``.<dst name>.e2s-convert-<pid>-<token>.tmp``; stale_conversion_temps() lists them and
  remove_stale_conversion_temps() deletes only those whose process is no longer running (and that are older than
  a minimum age). A published dst is never touched by the clean-up: it has a different name, and on POSIX a
  temporary name left after link() is only a second name of dst, so removing it leaves dst intact.
- This is no promise about power loss: fsync() is called, but durability across a power failure is not tested.

No running game is touched: the function works on files and on cores it creates itself.
"""

from __future__ import annotations

import errno
import hashlib
import os
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from game.core.numeric_contract import (
    NUMERIC_CONTRACT_DET_B_COS,
    NUMERIC_CONTRACT_LEGACY_A0,
    NumericContractError,
    NumericDomainError,
    check_phase_domain,
    contract_name,
    parse_numeric_contract,
)
from game.core.persistence import SaveLoadError, load_simulation, serialize_simulation

# The only conversion this candidate supports (design: minimal explicit path).
SUPPORTED_CONVERSIONS = {(NUMERIC_CONTRACT_LEGACY_A0, NUMERIC_CONTRACT_DET_B_COS)}

TEMP_TAG = "e2s-convert"
_TEMP_RE = re.compile(r"^\.(?P<dst>.+)\." + TEMP_TAG + r"-(?P<pid>\d+)-(?P<token>[0-9a-f]{16})\.tmp$")


class ConversionError(Exception):
    """Conversion refused or failed; the source file and dst are unchanged (str(exc) is a Korean reason)."""


def _io_reason(exc: OSError) -> str:
    name = errno.errorcode.get(exc.errno, "") if exc.errno else ""
    text = exc.strerror or str(exc)
    return f"{type(exc).__name__}{'/' + name if name else ''}: {text}"


def _sha256_file(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError as exc:
        raise ConversionError(f"파일을 읽을 수 없습니다 ({p.name}; {_io_reason(exc)})") from exc


def temp_name_for(dst: Path, pid: int | None = None, token: str | None = None) -> Path:
    """Name of a conversion temporary file for dst (same directory, hidden, owned by pid)."""
    return dst.with_name(f".{dst.name}.{TEMP_TAG}-{os.getpid() if pid is None else pid}-{token or secrets.token_hex(8)}.tmp")


def _create_exclusive(tmp: Path, data: bytes) -> None:
    """Create tmp (must not exist; links are not followed), write data, flush and fsync. Removes tmp on failure."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o666)
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    os.close(fd)


def _publish_no_clobber(tmp: Path, dst: Path) -> None:
    """Make the complete file tmp appear at dst; raise FileExistsError if anything named dst exists (never replaces).

    POSIX: link + unlink. Windows: rename without replace. See the module description."""
    if sys.platform == "win32":
        os.rename(tmp, dst)  # MoveFileExW without MOVEFILE_REPLACE_EXISTING: fails if dst exists
        return
    os.link(tmp, dst, follow_symlinks=False)  # EEXIST if any entry named dst exists
    try:
        os.unlink(tmp)
    except OSError:
        pass  # only a second name of the published file is left; the caller retries and reports it


def _remove_own_temp(tmp: Path) -> str | None:
    """Remove this conversion's temporary file if it is still there; return a problem text if that failed."""
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        return None
    except OSError as exc:
        return f"임시 파일을 지우지 못했습니다 ({tmp.name}; {_io_reason(exc)})"
    return None


def convert_save_numeric_contract(src: str | Path, dst: str | Path, target: int | str,
                                  utc: str | None = None) -> dict:
    """Write a converted copy of src at dst. Returns a record of what was done; raises ConversionError."""
    src_p, dst_p = Path(src), Path(dst)
    try:
        tgt = parse_numeric_contract(target)
    except NumericContractError as exc:
        raise ConversionError(str(exc)) from exc
    if not src_p.is_file():
        raise ConversionError(f"원본 저장 파일이 없습니다 ({src_p.name})")
    if os.path.lexists(dst_p):  # quick message only; _publish_no_clobber is what protects dst
        raise ConversionError(f"대상 경로에 이미 무언가 있습니다 ({dst_p.name}); 덮어쓰지 않습니다")
    if not dst_p.parent.is_dir():
        raise ConversionError(f"대상 폴더가 없습니다 ({dst_p.parent})")
    src_hash_before = _sha256_file(src_p)
    try:
        core = load_simulation(src_p)  # full validation + trial tick on a copy
    except SaveLoadError as exc:
        raise ConversionError(f"원본 저장 파일 검증 실패: {exc}") from exc
    st = core.state
    cur = int(st.numeric_contract)
    if (cur, tgt) not in SUPPORTED_CONVERSIONS:
        raise ConversionError(f"지원하지 않는 변환입니다 ({contract_name(cur)} -> {contract_name(tgt)})")
    hash_before = st.compute_state_hash()
    untagged_before = st.compute_state_hash(include_numeric_contract=False)
    week = int(st.current_week)
    stamp = utc or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    st.numeric_contract = tgt
    st.numeric_contract_history = list(st.numeric_contract_history) + [
        {"from": contract_name(cur), "to": contract_name(tgt), "week": week, "utc": stamp}
    ]
    try:
        check_phase_domain(st)
    except NumericDomainError as exc:
        raise ConversionError(f"변환 후 규약의 정의역 검사 실패: {exc}") from exc
    untagged_after = st.compute_state_hash(include_numeric_contract=False)
    if untagged_after != untagged_before:  # nothing but the contract may change
        raise ConversionError("변환 중 상태 배열이 바뀌었습니다(내부 오류)")
    tagged_after = st.compute_state_hash()
    data = serialize_simulation(core)
    data_sha = hashlib.sha256(data).hexdigest()

    tmp = temp_name_for(dst_p)
    try:
        try:
            _create_exclusive(tmp, data)
        except OSError as exc:
            raise ConversionError(f"임시 파일을 만들거나 쓸 수 없습니다 ({_io_reason(exc)})") from exc
        try:
            check = load_simulation(tmp)  # re-validate what was written (incl. trial tick under the new contract)
        except SaveLoadError as exc:
            raise ConversionError(f"변환 저장 검증 실패: {exc}") from exc
        if check.state.compute_state_hash() != tagged_after:
            raise ConversionError("다시 읽은 저장의 해시가 변환 상태와 다릅니다")
        if _sha256_file(tmp) != data_sha:
            raise ConversionError("임시 파일의 내용이 쓴 내용과 다릅니다(외부 변경)")
        try:
            _publish_no_clobber(tmp, dst_p)
        except FileExistsError as exc:
            raise ConversionError(f"대상 경로에 이미 무언가 있습니다 ({dst_p.name}); 덮어쓰지 않았습니다") from exc
        except OSError as exc:
            if sys.platform == "win32" and isinstance(exc, PermissionError) and os.path.lexists(dst_p):
                # e.g. an existing directory at dst: MoveFileExW refuses with access denied, nothing replaced
                raise ConversionError(f"대상 경로에 이미 무언가 있습니다 ({dst_p.name}); 덮어쓰지 않았습니다") from exc
            if sys.platform != "win32" and exc.errno in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV):
                raise ConversionError("이 파일 시스템에서는 덮어쓰기 없는 원자적 게시를 할 수 없어 변환하지 않았습니다 "
                                      f"({_io_reason(exc)})") from exc
            raise ConversionError(f"변환 저장을 게시하지 못했습니다 ({_io_reason(exc)})") from exc
    except ConversionError as exc:
        problem = _remove_own_temp(tmp)
        if problem:
            raise ConversionError(f"{exc} / {problem}") from exc.__cause__
        raise
    leftover = _remove_own_temp(tmp)  # normally already gone (moved, or unlinked after link)
    dst_sha = _sha256_file(dst_p)
    src_hash_after = _sha256_file(src_p)
    if dst_sha != data_sha:
        raise ConversionError("게시된 대상 파일의 내용이 변환 결과와 다릅니다(외부 변경); 대상 파일은 지우지 않았습니다")
    if src_hash_after != src_hash_before:
        raise ConversionError("원본 저장 파일이 바뀌었습니다(외부 변경)")
    rec = {
        "source": src_p.name, "source_sha256": src_hash_before, "source_sha256_after": src_hash_after,
        "target": dst_p.name, "target_sha256": dst_sha, "week": week, "utc": stamp,
        "from": contract_name(cur), "to": contract_name(tgt),
        "state_hash_before": hash_before, "state_hash_after_tagged": tagged_after,
        "state_hash_untagged_before": untagged_before, "state_hash_untagged_after": untagged_after,
    }
    if leftover:
        rec["temp_cleanup_problem"] = leftover
    return rec


# --- recovery of temporary files left by killed conversions --------------------------------------------------------

def _pid_running(pid: int) -> bool:
    """True if a process with this pid exists (or cannot be checked); False only when it surely does not."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such process; anything else: keep
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def stale_conversion_temps(directory: str | Path) -> list[dict]:
    """Conversion temporary files in directory: name, owning pid, whether that pid still runs, age in seconds."""
    out = []
    d = Path(directory)
    now = time.time()
    for p in sorted(d.iterdir()):
        m = _TEMP_RE.match(p.name)
        if not m:
            continue
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        pid = int(m.group("pid"))
        out.append({"name": p.name, "target": m.group("dst"), "pid": pid, "running": _pid_running(pid),
                    "age_s": max(0.0, now - st.st_mtime),
                    "is_regular_file": os.path.isfile(p) and not os.path.islink(p)})
    return out


def remove_stale_conversion_temps(directory: str | Path, min_age_s: float = 600.0) -> list[dict]:
    """Delete conversion temporary files whose process no longer runs and that are at least min_age_s old.

    Only names of the conversion pattern, only regular files (not links or directories), never a file whose pid is
    alive (or cannot be checked), never this process's own. Returns one row per candidate with what was done."""
    rows = []
    d = Path(directory)
    for t in stale_conversion_temps(d):
        p = d / t["name"]
        if t["pid"] == os.getpid():
            action = "kept: this process"
        elif t["running"]:
            action = "kept: owner process running"
        elif not t["is_regular_file"]:
            action = "kept: not a regular file"
        elif t["age_s"] < min_age_s:
            action = f"kept: younger than {min_age_s:g} s"
        else:
            try:
                os.unlink(p)
                action = "removed"
            except FileNotFoundError:
                action = "already gone"
            except OSError as exc:
                action = f"failed: {_io_reason(exc)}"
        rows.append({**t, "action": action})
    return rows
