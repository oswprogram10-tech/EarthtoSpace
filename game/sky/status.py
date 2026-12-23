"""What is wrong with the dated-sky files, file by file, in words a player can act on. Reads only.

``open_sky`` is the one entry: the verified provider when everything is in order, otherwise None, and a
``KernelStatus`` in both cases. The provider stops at the first defect; this module then looks at all four files, so
the player sees every problem at once. It decides nothing: only ``SkyProvider`` accepts files. No network, no writes,
and no text holds the player's folder path.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from . import provider as P
from .load_control import LoadControl
from .timescale import JD_J2000, SECONDS_PER_DAY, calendar_from_jd

ROLE_KO = {"de440.bsp": "태양·행성·달 위치", "pck00011.tpc": "자전 모델·반지름",
           "moon_pa_de440_200625.bpc": "달 자세", "moon_de440_250416.tf": "달 좌표계 정의"}
STATE_KO = {"OK": "정상", "MISSING": "없음", "SIZE": "크기 다름(덜 받았거나 다른 파일)",
            "HASH": "내용 다름(손상되었거나 다른 판)", "UNREADABLE": "읽을 수 없음",
            "RANGE": "기간 부족(1836~2100년을 다 담지 않음)",
            "FORMAT": "형식 오류", "CHANGED": "검사 중에 바뀜", "SAME": "크기·해시는 맞으나 자료를 열지 못함",
            "UNCHECKED": "확인하지 않음"}


@dataclass(frozen=True)
class FileStatus:
    name: str
    state: str  # a key of STATE_KO
    bytes_expected: int | None
    bytes_found: int | None


@dataclass(frozen=True)
class KernelStatus:
    """``code``: "READY" or the failed check (DIR_NOT_SET, DIR_MISSING, FILE_MISSING, SIZE, HASH, CHANGED, RANGE,
    FORMAT, MANIFEST, UNEXPECTED)."""

    code: str
    files: tuple[FileStatus, ...]
    coverage: tuple[str, str] | None = None  # TDB dates read from the opened files; None unless READY

    @property
    def ready(self) -> bool:
        return self.code == "READY"

    def named(self, *states: str) -> list[str]:
        return [f.name for f in self.files if f.state in states]


def open_sky(kernel_dir=None, control: LoadControl | None = None) -> tuple[P.SkyProvider | None, KernelStatus]:
    """Never raises (but LoadCancelled when ``control`` is cancelled), never downloads. With a provider the status is
    READY; without one it says why."""
    try:
        provider = P.SkyProvider(kernel_dir, control=control)
        return provider, _ready(provider)
    except P.SkyDataUnavailable as exc:
        code, file = exc.code, exc.file
    except Exception:  # noqa: BLE001 - an optional display must never stop the game
        code, file = "UNEXPECTED", None
    try:
        return None, KernelStatus(code, _look(kernel_dir, code, file, control))
    except Exception:  # noqa: BLE001
        return None, KernelStatus(code, ())


def _date(et: float) -> str:
    y, m, d = calendar_from_jd(JD_J2000 + et / SECONDS_PER_DAY)
    return f"{y:04d}-{m:02d}-{int(d):02d}"


def _ready(provider: P.SkyProvider) -> KernelStatus:
    size = {k: v["bytes"] for k, v in P._load_manifest().items()}
    lo, hi = provider.coverage_et()
    return KernelStatus("READY", tuple(FileStatus(n, "OK", size[n], size[n]) for n in P.REQUIRED_FILES),
                        (_date(lo), _date(hi)))


def _look(kernel_dir, code: str, bad_file: str | None, control=None) -> tuple[FileStatus, ...]:
    try:
        want = P._load_manifest()
    except P.SkyDataUnavailable:
        want = {}
    raw = kernel_dir if kernel_dir is not None else os.environ.get(P.ENV_KERNEL_DIR)
    out = []
    for name in P.REQUIRED_FILES:
        e = want.get(name)
        state, found = ("UNCHECKED", None) if not raw else _file(Path(raw) / name, e, control)
        if state == "OK" and name == bad_file:
            state = code  # right bytes for the list, yet the provider refused the content
        elif state == "OK" and code in ("FORMAT", "UNEXPECTED") and bad_file is None:
            state = "SAME"  # refused as a whole: no file may be called fine
        out.append(FileStatus(name, state, e and e["bytes"], found))
    return tuple(out)


def _file(path: Path, entry: dict | None, control=None) -> tuple[str, int | None]:
    try:
        if not path.is_file():
            return "MISSING", None
        size = path.stat().st_size
        if entry is None:
            return "UNCHECKED", size
        if size != entry["bytes"]:
            return "SIZE", size
        return ("OK" if P._sha256(path, control) == entry["sha256"] else "HASH"), size
    except OSError:
        return "UNREADABLE", None


# ------------------------------------------------------------------------------------------------ Korean text
def reason(status: KernelStatus) -> str:
    """One line for the date strip; empty when READY."""
    head = "천체력 자료(JPL 커널)"
    missing, bad = status.named("MISSING"), status.named("SIZE", "HASH", "CHANGED", "UNREADABLE")
    if status.code == "DIR_NOT_SET":
        return f"{head} 폴더가 지정되지 않음"
    if status.code == "DIR_MISSING":
        return f"{head} 폴더를 찾을 수 없어 파일이 없음"
    if status.code == "FILE_MISSING":
        also = f", 손상되거나 다른 파일 {len(bad)}개: {', '.join(bad)}" if bad else ""
        return f"{head} 파일이 없음 {len(missing)}개: {', '.join(missing)}{also}"
    if status.code in ("SIZE", "HASH", "CHANGED"):
        return f"{head} 검증 실패 · 손상되거나 다른 파일 {len(bad)}개: {', '.join(bad)}" if bad else f"{head} 검증 실패"
    if status.code == "RANGE":
        return f"{head} 검증 실패 · 기간 부족: {', '.join(status.named('RANGE'))}"
    if status.code == "MANIFEST":
        return "게임에 든 천체력 파일 목록을 읽을 수 없음"
    where = ", ".join(status.named("FORMAT", "UNREADABLE"))
    return "" if status.ready else f"{head} 검증 실패 · 내용을 읽을 수 없음" + (f": {where}" if where else "")


def file_lines(status: KernelStatus) -> list[str]:
    def size(n):
        return "?" if n is None else f"{n:,}"

    total = sum(f.bytes_expected or 0 for f in status.files)
    out = [f"필요한 파일 4개(합계 {total / 1048576:.2f} MiB), 정상 {len(status.named('OK'))}개:" if total else
           "필요한 파일 4개:"]
    for f in status.files:
        text = f"  {f.name} — {STATE_KO[f.state]} · {ROLE_KO[f.name]} · 필요 {size(f.bytes_expected)}바이트"
        out.append(text + (f", 실제 {size(f.bytes_found)}바이트" if f.state == "SIZE" else ""))
    if status.coverage:
        out.append(f"파일에 든 기간: {status.coverage[0]} ~ {status.coverage[1]} (위치·달 자세). "
                   "자전 모델은 계산식이라 기간 표시가 없음")
    return out
