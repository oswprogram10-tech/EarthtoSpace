"""Explicit numeric-contract conversion of a save (B2-DET-02/03/04, design 11.8.7 B2-U02, B2-U10, B2-U16..U18).
Never automatic.

convert_save_numeric_contract(src, dst, target) is the minimal path LEGACY_A0 -> DETERMINISTIC_B_COS:

1. the source bytes are read ONCE, hashed and fully validated from those bytes (load_simulation_bytes: same checks
   and one-week trial tick as a load). The source file is never written, moved or deleted;
2. the copy in memory gets numeric_contract = target and one history row {from, to, week, utc};
   NOTHING else changes: no money, cargo, escrow amount, contract or payment obligation is recomputed. Values
   that are derived every week (route_transport_cost, phase penalties) simply follow the new contract from the
   next tick on;
3. the det_cos domain is checked for the save's current week (B2-U03);
4. the new save is written into a temporary file that THIS conversion created and holds open, read back through
   that same open file, validated (incl. the trial tick), and the very file that was validated is PUBLISHED AT dst
   WITHOUT EVER REPLACING ANYTHING (B2-DET-04, FILE_IDENTITY_PUBLICATION_PROTOCOL).

Ownership and publication (B2-DET-04, B2-U16; B2-AUDIT-07 B2-A07-D01..D03)
Ownership of the temporary file is the open handle this conversion got when the operating system CREATED the file
for it - never a path, a name, a pid, a token or a stat comparison. Everything after creation (write, read-back,
validation, publication, discarding) goes through that handle:

  Linux:   open(dst's folder, O_TMPFILE | O_RDWR) creates a file with NO name in the folder opened once at the
           start (a directory handle). Nobody can open, replace or delete it by path because it has no path.
           Publication is linkat(/proc/self/fd/N, folder handle, dst, AT_SYMLINK_FOLLOW): it gives exactly the
           inode we hold and validated the name dst, and fails with EEXIST if ANY entry named dst exists (file,
           directory, symbolic link - also dangling - or hard link). Discarding = closing the handle; a killed
           conversion leaves nothing behind (the kernel frees the unnamed inode).
  Windows: CreateFileW(CREATE_NEW, GENERIC_READ|GENERIC_WRITE|DELETE, share READ only, DELETE_ON_CLOSE) at
           ``.<dst name>.e2s-convert-<pid>-<token>.tmp`` next to dst. CREATE_NEW fails if anything of that name
           exists; the existing entry is then left alone and another random name is tried (at most 3). While the
           handle is open no other program can write, rename or delete the file (share mode). Publication clears
           delete-on-close (SetFileInformationByHandle FileDispositionInfoEx) and renames THE OPEN FILE by handle
           (FileRenameInfo, ReplaceIfExists = FALSE, full path of dst), which fails if anything named dst exists.
           Discarding = re-arming delete (FileDispositionInfo) and closing the handle: the file object we created
           is deleted, never a path. A killed conversion's file is deleted by the system when its handles close,
           except in the instant between clearing delete-on-close and the rename (a named file can be left; see
           stale_conversion_temps).
  Where these guarantees cannot be had, the conversion FAILS with ConversionError before anything is published:
  other operating systems, Linux without O_TMPFILE support in that file system or without /proc, Windows network
  drives and UNC paths, and Windows file systems other than NTFS (the only one verified). There is no fallback to
  a path-based rename. Network file systems are not verified and not claimed.
- The early "dst exists?" test only gives a quick message; it is not what protects dst.

Results (B2-DET-04 B2-A07-D04, B2-U18; POST_PUBLICATION_STATUS_CONTRACT)
- ConversionError (published = False): nothing was published by this run; dst is not this run's file.
- return value, status "published": dst is the validated converted save (record with its SHA-256).
- return value, status "published_with_warnings": dst IS the validated converted save, but a check after
  publication had a problem (source changed or unreadable afterwards, closing or folder flush failed, dst replaced
  by another program right after publication, ...). post_publication_problems lists them in Korean. The published
  file is never rolled back or deleted.
- PublicationUncertainError (a ConversionError, published = None): the publication call failed in a way that left
  it impossible to tell whether dst is this run's file; the reason asks to check dst. Nothing is deleted.
- Unexpected programming errors are not caught. This is no promise about power loss: fsync is called, but
  durability across a power failure is not tested.

Leftover temporary files (B2-U17): there is no automatic deletion. stale_conversion_temps() only LISTS files of the
temporary-name pattern (left by a Windows conversion killed in the instant described above, by power loss, or by
the DET-02/03 candidates); deleting one is left to the user after checking it (a temporary file is never a game
save: the game's file dialog shows only *.sgs).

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
from game.core.persistence import SaveLoadError, load_simulation_bytes, serialize_simulation

# The only conversion this candidate supports (design: minimal explicit path).
SUPPORTED_CONVERSIONS = {(NUMERIC_CONTRACT_LEGACY_A0, NUMERIC_CONTRACT_DET_B_COS)}

TEMP_TAG = "e2s-convert"
_TEMP_RE = re.compile(r"^\.(?P<dst>.+)\." + TEMP_TAG + r"-(?P<pid>\d+)-(?P<token>[0-9a-f]{16})\.tmp$")
_TEMP_NAME_ATTEMPTS = 3

STATUS_PUBLISHED = "published"
STATUS_PUBLISHED_WITH_WARNINGS = "published_with_warnings"


class ConversionError(Exception):
    """Conversion refused or failed; nothing was published by this run (str(exc) is a Korean reason)."""

    published: bool | None = False


class PublicationUncertainError(ConversionError):
    """The publication call failed and it cannot be determined whether dst is this run's file. Check dst."""

    published = None


class _UnsafePublication(OSError):
    """The environment cannot give the creation / identity / no-clobber guarantees; nothing was published."""


class _UncertainPublication(OSError):
    """The publication call failed and whether dst is our file could not be checked; nothing was deleted."""


def _io_reason(exc: OSError) -> str:
    code = getattr(exc, "winerror", None)
    name = errno.errorcode.get(exc.errno, "") if exc.errno else ""
    text = exc.strerror or str(exc)
    extra = f"/WinError {code}" if code else ""
    return f"{type(exc).__name__}{'/' + name if name else ''}{extra}: {text}"


def _sha256_file(p: Path) -> str:
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError as exc:
        raise ConversionError(f"파일을 읽을 수 없습니다 ({p.name}; {_io_reason(exc)})") from exc


def temp_name_for(dst: Path, pid: int | None = None, token: str | None = None) -> Path:
    """Name of a Windows conversion temporary file for dst (same folder, hidden, tagged with the creating pid).

    The name only helps people find leftovers; it proves nothing about who owns a file (B2-A07-D01)."""
    return dst.with_name(f".{dst.name}.{TEMP_TAG}-{os.getpid() if pid is None else pid}-{token or secrets.token_hex(8)}.tmp")


# --- the owned temporary file ----------------------------------------------------------------------------------------

class _OwnedTemp:
    """A temporary file this process created and holds open. All operations go through the handle (fd)."""

    fd: int = -1
    name: str | None = None  # Windows: the temporary name; Linux: None (the file has no name until published)
    published = False

    def write_all(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            n = os.write(self.fd, view)
            view = view[n:]
        os.fsync(self.fd)

    def read_all(self) -> bytes:
        os.lseek(self.fd, 0, os.SEEK_SET)
        parts = []
        while True:
            b = os.read(self.fd, 1 << 20)
            if not b:
                return b"".join(parts)
            parts.append(b)

    def identity(self) -> tuple[int, int]:
        st = os.fstat(self.fd)
        return st.st_dev, st.st_ino

    def dst_identity(self, dst: Path) -> tuple[int, int] | None:
        """(st_dev, st_ino) of the entry named dst without following links; None if there is none."""
        try:
            st = os.stat(dst, follow_symlinks=False)
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino

    def __str__(self) -> str:
        return self.name or "<unnamed O_TMPFILE>"


class _LinuxOwnedTemp(_OwnedTemp):
    def __init__(self, dst: Path):
        if not hasattr(os, "O_TMPFILE"):
            raise _UnsafePublication(errno.EOPNOTSUPP, "O_TMPFILE가 없는 환경")
        cloexec = getattr(os, "O_CLOEXEC", 0)
        self.dfd = os.open(dst.parent, os.O_RDONLY | os.O_DIRECTORY | cloexec)
        try:
            self.fd = os.open(".", os.O_TMPFILE | os.O_RDWR | cloexec, 0o666, dir_fd=self.dfd)
        except OSError as exc:
            os.close(self.dfd)
            if exc.errno in (errno.EOPNOTSUPP, errno.EISDIR, errno.EINVAL, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)):
                raise _UnsafePublication(exc.errno, f"이 파일 시스템은 이름 없는 임시 파일(O_TMPFILE)을 지원하지 않습니다 ({exc.strerror})") from exc
            raise

    def publish(self, dst: Path) -> list[str]:
        try:
            os.link(f"/proc/self/fd/{self.fd}", dst.name, dst_dir_fd=self.dfd, follow_symlinks=True)
        except FileExistsError:
            raise
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.EXDEV, errno.EPERM, errno.EOPNOTSUPP, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)):
                if self.dst_identity(dst) == self.identity():  # pragma: no cover - defensive
                    self.published = True
                    return ["게시 호출이 오류를 냈지만 대상 파일은 이 변환이 검증한 파일입니다"]
                raise _UnsafePublication(exc.errno, f"파일 핸들로 게시할 수 없는 환경입니다 ({exc.strerror})") from exc
            raise
        self.published = True
        try:
            os.fsync(self.dfd)
        except OSError as exc:
            return [f"게시 뒤 폴더 기록(fsync)에 실패했습니다 ({_io_reason(exc)})"]
        return []

    def dst_identity(self, dst: Path) -> tuple[int, int] | None:
        try:
            st = os.stat(dst.name, dir_fd=self.dfd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino

    def discard(self) -> str | None:
        return self.close()  # the unnamed inode is freed by the kernel; no path is ever removed

    def close(self) -> str | None:
        problems = []
        for fd in (self.fd, self.dfd):
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError as exc:
                    problems.append(_io_reason(exc))
        self.fd = self.dfd = -1
        return f"파일 핸들을 닫지 못했습니다 ({'; '.join(problems)})" if problems else None


class _WinOwnedTemp(_OwnedTemp):
    _GENERIC_READ, _GENERIC_WRITE, _DELETE = 0x80000000, 0x40000000, 0x00010000
    _FILE_SHARE_READ, _CREATE_NEW = 0x1, 1
    _ATTR_NORMAL, _DELETE_ON_CLOSE = 0x80, 0x04000000
    _FileRenameInfo, _FileDispositionInfo, _FileDispositionInfoEx = 3, 4, 21
    _ON_CLOSE = 0x8
    _EXISTS = (80, 183)  # ERROR_FILE_EXISTS, ERROR_ALREADY_EXISTS

    def __init__(self, dst: Path):
        import ctypes
        import msvcrt
        from ctypes import wintypes

        self._ct, self._msvcrt = ctypes, msvcrt
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = wintypes.HANDLE
        k.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                  wintypes.DWORD, wintypes.HANDLE)
        k.SetFileInformationByHandle.restype = wintypes.BOOL
        k.SetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        k.GetVolumePathNameW.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
        k.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
        k.GetVolumeInformationByHandleW.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPVOID,
                                                    wintypes.LPVOID, wintypes.LPVOID, wintypes.LPWSTR, wintypes.DWORD)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._k = k
        folder = os.path.abspath(dst.parent)
        if folder.startswith("\\\\"):
            raise _UnsafePublication(errno.EOPNOTSUPP, "네트워크(UNC) 경로는 검증하지 않아 지원하지 않습니다")
        vol = ctypes.create_unicode_buffer(1024)
        if k.GetVolumePathNameW(folder, vol, 1024) and k.GetDriveTypeW(vol.value) == 4:  # DRIVE_REMOTE
            raise _UnsafePublication(errno.EOPNOTSUPP, "네트워크 드라이브는 검증하지 않아 지원하지 않습니다")
        invalid = wintypes.HANDLE(-1).value
        for _ in range(_TEMP_NAME_ATTEMPTS):
            tmp = temp_name_for(dst)
            h = k.CreateFileW("\\\\?\\" + os.path.abspath(tmp), self._GENERIC_READ | self._GENERIC_WRITE | self._DELETE,
                              self._FILE_SHARE_READ, None, self._CREATE_NEW, self._ATTR_NORMAL | self._DELETE_ON_CLOSE, None)
            if h not in (None, invalid):
                break
            err = ctypes.get_last_error()
            if err in self._EXISTS:
                continue  # someone else's entry with that name: never opened, never removed
            raise ctypes.WinError(err)
        else:
            raise FileExistsError(errno.EEXIST, f"임시 파일 이름 {_TEMP_NAME_ATTEMPTS}개가 모두 이미 있습니다")
        self.name = tmp.name
        self._h = h
        self.fd = msvcrt.open_osfhandle(h, 0)  # the C runtime fd owns the handle from here on
        fs = ctypes.create_unicode_buffer(64)
        if not k.GetVolumeInformationByHandleW(h, None, 0, None, None, None, fs, 64) or fs.value != "NTFS":
            got = fs.value or "알 수 없음"
            self.close()  # delete-on-close: the file we created goes away with the handle
            raise _UnsafePublication(errno.EOPNOTSUPP, f"검증한 파일 시스템(NTFS)이 아닙니다 ({got})")

    def _set_info(self, cls: int, buf: bytes) -> None:
        b = self._ct.create_string_buffer(buf, len(buf))
        if not self._k.SetFileInformationByHandle(self._h, cls, b, len(buf)):
            raise self._ct.WinError(self._ct.get_last_error())

    def publish(self, dst: Path) -> list[str]:
        import struct

        try:
            self._set_info(self._FileDispositionInfoEx, struct.pack("<I", self._ON_CLOSE))  # clear delete-on-close
        except OSError as exc:
            raise _UnsafePublication(exc.errno, f"삭제 예약을 해제할 수 없는 파일 시스템입니다 ({_io_reason(exc)})") from exc
        target = ("\\\\?\\" + os.path.abspath(dst)).encode("utf-16-le")
        try:
            self._set_info(self._FileRenameInfo, struct.pack("<I4xQI", 0, 0, len(target)) + target + b"\0\0")
        except OSError as exc:
            # Before arming deletion again, make sure the open file did NOT get the name dst after all.
            try:
                now = self.dst_identity(dst)
            except OSError as exc2:
                # Cannot tell: leave the file as it is (delete-on-close stays cleared, nothing deleted).
                raise _UncertainPublication(exc.errno, f"{_io_reason(exc)}; 확인 실패 {_io_reason(exc2)}") from exc
            if now == self.identity():
                self.published = True
                self.name = dst.name
                return [f"게시 호출이 오류를 냈지만 대상 파일은 이 변환이 검증한 파일입니다 ({_io_reason(exc)})"]
            self._rearm_delete()
            if getattr(exc, "winerror", None) in self._EXISTS:
                raise FileExistsError(errno.EEXIST, "대상 경로에 이미 무언가 있습니다") from exc
            raise
        self.published = True
        self.name = dst.name
        return []

    def _rearm_delete(self) -> None:
        import struct

        try:
            self._set_info(self._FileDispositionInfo, struct.pack("<B", 1))  # delete when the handle closes
            self._delete_armed = True
        except OSError as exc:
            self._delete_armed = False
            self._rearm_problem = _io_reason(exc)

    def discard(self) -> str | None:
        problem = None
        if getattr(self, "_delete_armed", True) is False:
            problem = f"임시 파일 삭제 예약에 실패해 파일이 남았을 수 있습니다 ({self.name}; {self._rearm_problem})"
        closed = self.close()
        return "; ".join(p for p in (problem, closed) if p) or None

    def close(self) -> str | None:
        if self.fd < 0:
            return None
        fd, self.fd = self.fd, -1
        try:
            os.close(fd)
        except OSError as exc:
            return f"파일 핸들을 닫지 못했습니다 ({_io_reason(exc)})"
        return None


def _open_owned_temp(dst: Path) -> _OwnedTemp:
    if sys.platform == "win32":
        return _WinOwnedTemp(dst)
    if sys.platform.startswith("linux"):
        return _LinuxOwnedTemp(dst)
    raise _UnsafePublication(errno.EOPNOTSUPP, f"이 운영체제({sys.platform})에서는 안전한 게시를 검증하지 않았습니다")


def _publish_no_clobber(tmp: _OwnedTemp, dst: Path) -> list[str]:
    """Give the validated open file tmp the name dst; FileExistsError if anything named dst exists (never replaces).

    Returns problems noticed right after a successful publication (see the module description)."""
    return tmp.publish(dst)


# --- conversion ----------------------------------------------------------------------------------------------------

def _read_source(p: Path) -> bytes:
    try:
        return p.read_bytes()
    except OSError as exc:
        raise ConversionError(f"원본 저장 파일을 읽을 수 없습니다 ({p.name}; {_io_reason(exc)})") from exc


def convert_save_numeric_contract(src: str | Path, dst: str | Path, target: int | str,
                                  utc: str | None = None) -> dict:
    """Write a converted copy of src at dst. Returns a record (status published / published_with_warnings);
    raises ConversionError (nothing published) or PublicationUncertainError (check dst)."""
    src_p, dst_p = Path(src), Path(dst)
    try:
        tgt = parse_numeric_contract(target)
    except NumericContractError as exc:
        raise ConversionError(str(exc)) from exc
    if not src_p.is_file():
        raise ConversionError(f"원본 저장 파일이 없습니다 ({src_p.name})")
    if os.path.lexists(dst_p):  # quick message only; the publication is what protects dst
        raise ConversionError(f"대상 경로에 이미 무언가 있습니다 ({dst_p.name}); 덮어쓰지 않습니다")
    if not dst_p.parent.is_dir():
        raise ConversionError(f"대상 폴더가 없습니다 ({dst_p.parent})")
    src_bytes = _read_source(src_p)
    src_hash_before = hashlib.sha256(src_bytes).hexdigest()
    try:
        core = load_simulation_bytes(src_bytes)  # full validation + trial tick on exactly the bytes hashed above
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

    try:
        tmp = _open_owned_temp(dst_p)
    except _UnsafePublication as exc:
        raise ConversionError(f"이 환경에서는 덮어쓰기 없는 안전한 게시를 보장할 수 없어 변환하지 않았습니다 ({exc.strerror or exc})") from exc
    except OSError as exc:  # creation failed: this run created nothing, so there is nothing of ours to remove
        raise ConversionError(f"임시 파일을 만들 수 없습니다 ({_io_reason(exc)})") from exc

    post: list[str] = []
    try:
        try:
            tmp.write_all(data)
        except OSError as exc:
            raise ConversionError(f"임시 파일에 쓸 수 없습니다 ({_io_reason(exc)})") from exc
        try:
            written = tmp.read_all()  # through the same open file: what will be published
        except OSError as exc:
            raise ConversionError(f"임시 파일을 다시 읽을 수 없습니다 ({_io_reason(exc)})") from exc
        if hashlib.sha256(written).hexdigest() != data_sha:
            raise ConversionError("임시 파일의 내용이 쓴 내용과 다릅니다")
        try:
            check = load_simulation_bytes(written)  # re-validate (incl. trial tick under the new contract)
        except SaveLoadError as exc:
            raise ConversionError(f"변환 저장 검증 실패: {exc}") from exc
        if check.state.compute_state_hash() != tagged_after:
            raise ConversionError("다시 읽은 저장의 해시가 변환 상태와 다릅니다")
        ident = tmp.identity()
        try:
            post.extend(_publish_no_clobber(tmp, dst_p) or [])
        except FileExistsError as exc:
            raise ConversionError(f"대상 경로에 이미 무언가 있습니다 ({dst_p.name}); 덮어쓰지 않았습니다") from exc
        except _UnsafePublication as exc:
            raise ConversionError("이 파일 시스템에서는 덮어쓰기 없는 안전한 게시를 할 수 없어 변환하지 않았습니다 "
                                  f"({exc.strerror or exc})") from exc
        except _UncertainPublication as exc:
            raise PublicationUncertainError(
                f"변환 저장 게시 중 오류가 났고 대상의 상태를 확인할 수 없습니다. {dst_p.name}을(를) 직접 확인하세요 "
                f"({exc.strerror or exc})") from exc
        except OSError as exc:
            try:
                now = tmp.dst_identity(dst_p)
            except OSError:
                raise PublicationUncertainError(
                    f"변환 저장 게시 중 오류가 났고 대상의 상태를 확인할 수 없습니다. {dst_p.name}을(를) 직접 확인하세요 "
                    f"({_io_reason(exc)})") from exc
            if now != ident:
                if sys.platform == "win32" and isinstance(exc, PermissionError) and now is not None:
                    raise ConversionError(f"대상 경로에 이미 무언가 있습니다 ({dst_p.name}); 덮어쓰지 않았습니다") from exc
                raise ConversionError(f"변환 저장을 게시하지 못했습니다 ({_io_reason(exc)})") from exc
            tmp.published = True  # the call reported an error, yet dst is exactly our validated file
            post.append(f"게시 호출이 오류를 냈지만 대상 파일은 이 변환이 검증한 파일입니다 ({_io_reason(exc)})")
    except ConversionError as exc:
        if isinstance(exc, PublicationUncertainError):
            tmp.close()
            raise
        problem = tmp.discard()  # by handle only: the file this run created, never a path
        if problem:
            raise ConversionError(f"{exc} / {problem}") from exc.__cause__
        raise

    # Published: dst is the validated converted save. Everything below is a diagnostic; nothing is rolled back.
    try:
        now = tmp.dst_identity(dst_p)
        if now != ident:
            post.append(f"게시 직후 대상 경로({dst_p.name})가 다른 파일로 바뀌었습니다(다른 프로그램)")
    except OSError as exc:
        post.append(f"게시한 대상 파일을 다시 확인하지 못했습니다 ({_io_reason(exc)})")
    closed = tmp.close()
    if closed:
        post.append(closed)
    try:
        src_hash_after = hashlib.sha256(src_p.read_bytes()).hexdigest()
        if src_hash_after != src_hash_before:
            post.append("변환 중 또는 직후에 원본 저장 파일이 바뀌었습니다(다른 프로그램); 대상은 읽어 둔 원본으로 만들었습니다")
    except OSError as exc:
        src_hash_after = None
        post.append(f"게시 뒤 원본 저장 파일을 다시 읽지 못했습니다 ({src_p.name}; {_io_reason(exc)})")
    return {
        "status": STATUS_PUBLISHED_WITH_WARNINGS if post else STATUS_PUBLISHED,
        "published": True,
        "post_publication_problems": post,
        "source": src_p.name, "source_sha256": src_hash_before, "source_sha256_after": src_hash_after,
        "target": dst_p.name, "target_sha256": data_sha, "week": week, "utc": stamp,
        "from": contract_name(cur), "to": contract_name(tgt),
        "state_hash_before": hash_before, "state_hash_after_tagged": tagged_after,
        "state_hash_untagged_before": untagged_before, "state_hash_untagged_after": untagged_after,
    }


# --- leftover temporary files: listing only (B2-U17) ----------------------------------------------------------------

def _pid_running(pid: int) -> bool:
    """True if a process with this pid exists (or cannot be checked); False only when it surely does not.
    Informational only: a pid proves nothing about who owns a file (pids are reused)."""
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
    """LIST files named like conversion temporary files in directory (nothing is opened, changed or deleted).

    Each row: name, target name, the pid in the name, whether such a pid runs now (informational), age, size,
    whether it is a regular file. Deleting one is the user's decision after checking it (B2-U17)."""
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
        out.append({"name": p.name, "target": m.group("dst"), "pid": pid, "pid_running_now": _pid_running(pid),
                    "age_s": max(0.0, now - st.st_mtime), "size_bytes": int(st.st_size),
                    "is_regular_file": os.path.isfile(p) and not os.path.islink(p)})
    return out
