"""Explicit numeric-contract conversion of a save (B2-DET-02, design 11.8.7 B2-U02). Never automatic.

convert_save_numeric_contract(src, dst, target) is the minimal path LEGACY_A0 -> DETERMINISTIC_B_COS:

1. the source is read and fully validated by load_simulation (same checks and one-week trial tick as a load);
2. its bytes are hashed before and after: the source file is never written, moved or deleted;
3. the copy in memory gets numeric_contract = target and one history row {from, to, week, utc};
   NOTHING else changes: no money, cargo, escrow amount, contract or payment obligation is recomputed. Values
   that are derived every week (route_transport_cost, phase penalties) simply follow the new contract from the
   next tick on;
4. the det_cos domain is checked for the save's current week (B2-U03);
5. the new save is written to a temporary file next to dst, re-loaded and validated (incl. the trial tick),
   and only then renamed to dst. On any failure the temporary file is removed and dst is not created.

No running game is touched: the function works on files and on cores it creates itself.
"""

from __future__ import annotations

import hashlib
import os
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
from game.core.persistence import SaveLoadError, load_simulation, save_simulation

# The only conversion this candidate supports (design: minimal explicit path).
SUPPORTED_CONVERSIONS = {(NUMERIC_CONTRACT_LEGACY_A0, NUMERIC_CONTRACT_DET_B_COS)}


class ConversionError(Exception):
    """Conversion refused or failed; the source file and dst are unchanged (str(exc) is a Korean reason)."""


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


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
    if dst_p.exists():
        raise ConversionError(f"대상 파일이 이미 있습니다 ({dst_p.name}); 덮어쓰지 않습니다")
    if dst_p.resolve() == src_p.resolve():
        raise ConversionError("원본과 대상이 같은 파일입니다")
    src_hash_before = _sha256(src_p)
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
    tmp = dst_p.with_name(dst_p.name + f".tmp-{os.getpid()}")
    try:
        save_simulation(core, tmp)
        check = load_simulation(tmp)  # re-validate what was written (incl. trial tick under the new contract)
        if check.state.compute_state_hash() != st.compute_state_hash():
            raise ConversionError("다시 읽은 저장의 해시가 변환 상태와 다릅니다")
        os.replace(tmp, dst_p)
    except SaveLoadError as exc:
        raise ConversionError(f"변환 저장 검증 실패: {exc}") from exc
    finally:
        if tmp.exists():
            tmp.unlink()
    src_hash_after = _sha256(src_p)
    if src_hash_after != src_hash_before:
        raise ConversionError("원본 저장 파일이 바뀌었습니다(외부 변경)")
    return {
        "source": src_p.name, "source_sha256": src_hash_before, "source_sha256_after": src_hash_after,
        "target": dst_p.name, "target_sha256": _sha256(dst_p), "week": week, "utc": stamp,
        "from": contract_name(cur), "to": contract_name(tgt),
        "state_hash_before": hash_before, "state_hash_after_tagged": st.compute_state_hash(),
        "state_hash_untagged_before": untagged_before, "state_hash_untagged_after": untagged_after,
    }
