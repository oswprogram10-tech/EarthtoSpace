"""ETS-M5B-R1-LEGACY-PAYROLL-R2: explicit, provenance-checked conversion of R1 Shackleton settlement saves.

R1 (e06a61d) did not release the jobs of people leaving Shackleton (R2's ``_board`` does). A save R1 made right after a
withdrawal departure still lists the leavers' jobs, and the next week pays them (Windows review: 0 residents, 1 job,
1.615042 paid).

An R1 save cannot be told from an R2..R6 save by its contents: the same 5201 envelope, version and blocks. Under the
R2..R6 rules the same job-versus-resident shape also comes up with no R1 involved (Windows review counterexample:
seed 42, a natural death leaves 20 engineers holding 21 jobs, 1 withdraws -> 19 / 20, and the next week pays
$2401.109079; the first candidate's automatic load step cut it to 19 / 19 and paid $2394.179101). So:

* the normal load never corrects anything (no hook in ``game.core.persistence``; state, pay and ledgers as saved);
* only this module, run on purpose by the person (``tools/m5b_r1_convert.py SRC DST --apply``), converts, and only a
  file whose exact bytes are in :data:`R1_ALLOWLIST`: the controlled R1 reproductions made on the R1 commit by
  ``tools/m5b_r1_legacy_saves.py``. A header, a file name, a job surplus, a SHA-256 typed by someone or a person saying
  "this is R1" is no evidence. A new entry needs a reviewed commit with the file and the R1 code that wrote it.

The conversion releases, per profession, what R2 would have released at that departure (the leavers of the RETURN
voyage that boarded in the tick before the save): ``max(0, x) - max(0, x - leavers)``, ``x`` = jobs - residents of that
profession at the site, in R2's release order; it must equal the count recorded for that file in the allowlist.
Only ``bldg_employed_by_prof`` and ``bldg_employment_ratio`` of site buildings change; wages already paid, ledgers,
treasury, cash, stock, people, the movement ledger and voyages are kept. The input is never written; the output goes
only to a new path (an existing file, the input itself or a missing folder is refused) and is reopened and checked
before it is kept.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from game.space import settlement as S

R1_COMMIT = "e06a61df3fb7209601c6d608d42a3c98e01d1a05"

# Exact bytes of the controlled R1 reproductions (tools/m5b_r1_legacy_saves.py on R1_COMMIT, 2035 test start, seed
# 1000, USA; the same files are tests/fixtures/m5b_r1_legacy/). "release" is what the conversion must find: profession
# -> jobs of the people who left in the tick before the save. Files with nothing to release are R1 too; for them the
# tool reports 0 and writes nothing.
R1_ALLOWLIST: dict[str, dict] = {
    "8e1f1996e38b464919316ad98bb2ae1c8919cc9eae50c3624f636ffa491c5234": {
        "name": "r1_evac1_after_departure.sav", "commit": R1_COMMIT, "week": 17, "release": {4: 1}},
    "55a32c81362a8f606a6e83b36ca8e771a941fd1caf683e29eca95910374dcf1a": {
        "name": "r1_partial_after_departure.sav", "commit": R1_COMMIT, "week": 21, "release": {6: 4}},
    "69868ba9ad48b6c39acca657591fc3aa894fe8c799cd6e53d726016553e7ae58": {
        "name": "r1_crewed.sav", "commit": R1_COMMIT, "week": 18, "release": {}},
    "53392e66573491ac07cf2c3a60cced5e54fe921d854b5123fb9a5baf70b96e60": {
        "name": "r1_in_transit.sav", "commit": R1_COMMIT, "week": 9, "release": {}},
    "d318c02f106ea52a4057261296591d394ebdc69c7bc37903f883df91ba06d6df": {
        "name": "r1_partial_two_weeks_later.sav", "commit": R1_COMMIT, "week": 23, "release": {}},
}

# What this code writes for the convertible entries above (converted sha256 -> source sha256): such a file is refused
# as "already converted". Any other converted file (e.g. resaved by the game) is refused as unknown provenance anyway.
CONVERTED: dict[str, str] = {
    "2a7e59607ad583567257c411b9429f1263c91cf1d9d1b697ca77767b29288e39":
        "8e1f1996e38b464919316ad98bb2ae1c8919cc9eae50c3624f636ffa491c5234",
    "dda1c2597dfb114842beb80d1f633cd285b61d535b0c26328f120b8c66c0e3d8":
        "55a32c81362a8f606a6e83b36ca8e771a941fd1caf683e29eca95910374dcf1a",
}


class ConvertRefused(Exception):
    """The conversion was refused; nothing was written."""


@dataclass
class ConvertReport:
    source: str
    source_sha256: str
    entry: dict
    week: int
    rows: list[dict] = field(default_factory=list)  # profession, left, excess, cut (+ released when applied)
    written: str | None = None
    written_sha256: str | None = None
    hash_before: str = ""
    hash_after: str = ""

    @property
    def changes(self) -> int:
        return sum(int(r["cut"]) for r in self.rows)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def r1_leaver_jobs(state) -> list[dict]:
    """Jobs still held for the people who left Shackleton in the tick before the save (changes nothing).

    Only meaningful for a file already proven R1 (:data:`R1_ALLOWLIST`): under R2..R6 the leavers' jobs were released
    at boarding and the same arithmetic would cut a general surplus instead (the Windows counterexample)."""
    if not S.is_on(state):
        return []
    r = S.site_region(state)
    if r < 0:
        return []
    site_uid, week = int(state.region_uid[r]), int(state.current_week)
    left: dict[int, int] = {}
    for v in S._voyages(state):
        if v["kind"] == S.RETURN and int(v["from_uid"]) == site_uid and int(v["boarded_week"]) == week - 1:
            left[int(v["profession"])] = left.get(int(v["profession"]), 0) + int(v["n"])
    rows = []
    for prof in sorted(left):
        x = S._job_excess(state, r, prof)
        cut = max(0, x) - max(0, x - left[prof])
        if cut > 0:
            rows.append({"profession": prof, "left": left[prof], "excess": x, "cut": cut})
    return rows


def _check_paths(src: Path, dst: Path | None) -> None:
    if not src.is_file():
        raise ConvertRefused(f"원본 파일이 없습니다: {src}")
    if dst is None:
        return
    if dst.exists() or dst.is_symlink():
        raise ConvertRefused(f"출력 경로에 이미 파일이 있습니다(덮어쓰지 않음): {dst}")
    if dst.resolve() == src.resolve():
        raise ConvertRefused("출력 경로가 원본과 같습니다(원본은 바꾸지 않음)")
    if not dst.parent.is_dir():
        raise ConvertRefused(f"출력 폴더가 없습니다: {dst.parent}")


def _load_bytes(data: bytes, ctx, tmp: Path):
    from game.core.errors import SaveLoadError
    from game.core.persistence import load_simulation

    p = tmp / "source.sav"
    p.write_bytes(data)  # the exact bytes that were checked, not the path again
    try:
        return load_simulation(p, experiment=ctx)
    except SaveLoadError as e:
        raise ConvertRefused(f"R1 정착 시험 저장으로 열 수 없습니다: {e}") from e


def convert(src, dst, ctx, apply: bool = False) -> ConvertReport:
    """Plan (``apply=False``, the default: nothing is written) or carry out the conversion of ``src`` into the new
    file ``dst``. Raises :class:`ConvertRefused` for anything but an allowlisted R1 file and a free new path."""
    from game.core.persistence import load_simulation, save_simulation

    src = Path(src)
    dst = Path(dst) if dst is not None else None
    _check_paths(src, dst if apply else None)
    data = src.read_bytes()
    sha = _sha(data)
    if sha in CONVERTED:
        raise ConvertRefused("이미 변환된 파일입니다(다시 변환하지 않음)")
    entry = R1_ALLOWLIST.get(sha)
    if entry is None:
        raise ConvertRefused(
            "R1 출처를 확인할 수 없는 파일입니다(허용 목록의 R1 재현본과 바이트가 다름). 헤더·파일 이름·고용 초과·"
            "직접 입력한 SHA나 'R1'이라는 표시는 증빙이 아니며, R2 이후 저장·변환본·손상 파일도 여기서 거부합니다")
    tmp = Path(tempfile.mkdtemp(prefix="m5b_r1_convert_"))
    try:
        core = _load_bytes(data, ctx, tmp)
        st = core.state
        if not S.is_on(st) or int(st.current_week) != int(entry["week"]):
            raise ConvertRefused("허용 목록 기록과 저장 내용이 다릅니다(주 번호)")
        rows = r1_leaver_jobs(st)
        if {int(r["profession"]): int(r["cut"]) for r in rows} != {int(k): int(v) for k, v in entry["release"].items()}:
            raise ConvertRefused("허용 목록 기록과 비울 일자리 수가 다릅니다")
        rep = ConvertReport(source=str(src), source_sha256=sha, entry=dict(entry), week=int(st.current_week),
                            rows=rows, hash_before=core.get_state_hash())
        if not apply:
            return rep
        if rep.changes == 0:
            raise ConvertRefused("변경할 일자리가 0개라 새 파일을 만들지 않습니다")
        _check_paths(src, dst)
        r = S.site_region(st)
        for row in rows:
            row["released"] = S._release_jobs(st, r, int(row["profession"]), int(row["cut"]))
        if any(row["released"] != row["cut"] for row in rows):
            raise ConvertRefused("일자리를 계획만큼 비우지 못했습니다")
        rep.hash_after = core.get_state_hash()
        out = save_simulation(core, tmp / "converted.sav")
        back = load_simulation(out, experiment=ctx)  # reopened before it is kept
        if back.get_state_hash() != rep.hash_after or r1_leaver_jobs(back.state):
            raise ConvertRefused("변환본을 다시 열어 확인하지 못했습니다")
        new = out.read_bytes()
        with open(dst, "xb") as f:  # exclusive create: never replaces a file that appeared meanwhile
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        if _sha(dst.read_bytes()) != _sha(new) or _sha(src.read_bytes()) != sha:
            raise ConvertRefused("파일 확인에 실패했습니다")
        rep.written, rep.written_sha256 = str(dst), _sha(new)
        return rep
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
