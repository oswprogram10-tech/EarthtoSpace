"""M4-2.1A: static registration / compile / store of the approved Round 2E canon E2S-R2E-STATIC-01.

Scope (design v4.4 0.3, 8.3.49 follow-up, 11.8.6): the official 2E static canon, ABCD 5,652 cells = 36 ideologies x
157 law options in 40 categories, adopted 2026-12-14 23:03 KST as the static preference canon, is read from its
approved ZIP (SHA-256 R2E_ZIP_SHA256), checked, compiled into arrays and stored in a .etspol file. Static only:
nothing here is wired into the engine, AI, snapshot, SimState, compute_state_hash or the game save
(persistence.py). M4-2.1B/2.1C, M4-3 and 2X stay locked. The scores are static D+ preference data; they are not
axis scores and have no game effect here.

The ZIP is an approved input outside version control (.m421a-inputs/ by default). It is never extracted to disk,
changed or repaired: its bytes, its MANIFEST.json and the five listed files must hash to the pinned values.

Kept apart (int8 x 2 + validity mask, design 8.3.24 / A-N01):
- score_x2 int8[36, 157] = 2 x score, so the 143 valid half scores are exact integers;
- valid bool[36, 157]: False = NO_STANCE (2,899 cells, score 0, tier none), True = a stance; a valid 0 (414 cells)
  is an explicit/derived neutral and never merged with NO_STANCE;
- tier int8[36, 157]: the source tier code (ideology_compiler.TIER_NAMES), provenance only.

Fidelity: render_member() rebuilds ABCD_MATRIX_LONG.csv, ABCD_MATRIX_WIDE.csv and LAW_OPTION_REGISTRY.csv byte for
byte from a stored bundle; fidelity_differences() compares every row of the ZIP with the bundle and those bytes
with the pinned SHA-256. ABCD_R4_PAIRS.csv and README.txt are hash-checked and recorded, not stored.

axis_basis (A-N01): the representation of halves is checked here; the 36 x 10 axis_basis provenance (360 records)
is separate from the official 2E ZIP, which contains none. This bundle records registry coverage; complete coverage
includes documented no-stance dispositions and does not mean historical verification or changed values.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import msgpack
import numpy as np
import zstandard as zstd

from game.politics.ideology_compiler import TIER_CODE, TIER_NAMES, compile_from_dir
from game.politics.ideology_registry import (
    AXIS_COUNT,
    DPLUS_DIR,
    IDEOLOGY_COUNT,
    IDEOLOGY_PREFIX,
    POLITICS_MODEL_VERSION,
    ideology_registry,
)
from game.politics.registry import DATA_DIR
from game.politics.static_bundle import (
    APPROVED_R6_FILE_SHA256,
    APPROVED_R6_ZIP_SHA256,
    StaticBundleError,
    publish_bundle_bytes,
    verify_r6_sources,
)

R2E_BUNDLE_KIND = "ets.politics.static.r2e"
R2E_BUNDLE_FORMAT_VERSION = 1

# --- pinned approved canon (design 8.3.49 follow-up) -----------------------------------------------------------
R2E_ARTIFACT = "E2S-R2E-STATIC-01"
R2E_ZIP_NAME = "E2S-R2E-STATIC-01.zip"
R2E_ZIP_SHA256 = "906b49a1eb211b6ed6446744b820191e11e8c30f8a023356ca0542e37263108c"
R2E_ZIP_BYTES = 169262
MANIFEST_NAME = "MANIFEST.json"
# MANIFEST.json as found in the approved ZIP (pinned by the ZIP SHA-256 above).
R2E_MANIFEST_SHA256 = "833ecb735ead32ff53186919e967212c595afc6c422c9f6ef5f83ed62d072ff2"
R2E_MANIFEST_BYTES = 2572
# The five files MANIFEST.json lists: name -> (sha256, bytes).
R2E_FILES: dict[str, tuple[str, int]] = {
    "ABCD_MATRIX_LONG.csv": ("897a1fb8632cdb679af0db5fac9fdd3909c332d41604fb5cfadb728cff097a7a", 340552),
    "ABCD_MATRIX_WIDE.csv": ("866243c78c5bc5a2361216f9876cdbba7d453b02424e5dee45cd384e2e7b5bbb", 30090),
    "ABCD_R4_PAIRS.csv": ("bf2efaa253334a0d6b357b8ca9bea997a2a869071042fc8355f82f8392cf2c88", 1521179),
    "LAW_OPTION_REGISTRY.csv": ("40cc6ce287597b8b0bac7c6c3efef10f99755e4d8ce6f719449ab8984e769207", 4938),
    "README.txt": ("262369a49267a30dea91e40efd86f4e6fab25a3236ad9bfaaec64572e63569a9", 344),
}
RENDERED_MEMBERS = ("ABCD_MATRIX_LONG.csv", "ABCD_MATRIX_WIDE.csv", "LAW_OPTION_REGISTRY.csv")
DEFAULT_ZIP_PATH = Path(__file__).resolve().parents[2] / ".m421a-inputs" / R2E_ZIP_NAME

N_CATEGORIES, N_OPTIONS, N_CELLS = 40, 157, 5652
EXPECTED_NO_STANCE, EXPECTED_VALID_ZERO, EXPECTED_VALID_HALF = 2899, 414, 143
GROUPS = ("A", "B", "C", "D")

LONG_HEADER = "ideology,group,category,law,slot,value,score,tier,valid"
REGISTRY_HEADER = "group,category,law,slot,value"
WIDE_TIER_LETTER = {"vector": "V", "tag": "T", "explicit": "E", "core": "C"}
_SCORE_RE = re.compile(r"(-?)([0-2])\.(00|50)")
_KEY_RE = re.compile(r"[a-z][a-z0-9_]*")
_CAT_RE = re.compile(r"[A-D][0-9]{2}")
_INT_RE = re.compile(r"0|[1-9][0-9]*")
# Permanent ids as registered; not every one has the 'law.' prefix (D06 value 3 is 'licensed' in laws.json and
# in the canon alike), so the id is preserved as it is and only checked against laws.json.
_LAW_RE = re.compile(r"[A-Za-z0-9_.]+")
REGISTRY_FILES = ("laws.json", "ideologies.json")

_ARRAYS: dict[str, str] = {"score_x2": "|i1", "tier": "|i1", "valid": "|b1"}
_LISTS = ("ideology_keys", "ideology_ordinal", "category_ids", "category_group", "category_slot", "law_ids",
          "law_category_index", "law_value")
_CONTENT_KEYS = ("kind", "bundle_format", "politics_model_version", "scope", "source", "a_r6", "registry_sha256",
                 "counts", "axis_basis", *_LISTS, "arrays")


@dataclass(frozen=True)
class R2EStaticBundle:
    content_sha256: str
    source: dict[str, Any]
    a_r6: dict[str, Any]
    registry_sha256: dict[str, str]
    counts: dict[str, Any]
    axis_basis: dict[str, Any]
    ideology_keys: tuple[str, ...]  # original keys of the canon (no 'ideo.' prefix), canon row order
    ideology_ordinal: tuple[int, ...]  # registry ordinal of each key (ideologies.json)
    category_ids: tuple[str, ...]  # A01..D?? in registry order
    category_group: tuple[str, ...]
    category_slot: tuple[int, ...]  # LAW_SLOT index (laws.json slot)
    law_ids: tuple[str, ...]  # permanent law ids, registry order
    law_category_index: tuple[int, ...]
    law_value: tuple[int, ...]
    score_x2: np.ndarray  # int8[36, 157]
    tier: np.ndarray  # int8[36, 157]
    valid: np.ndarray  # bool[36, 157]

    def cell(self, ideology_key: str, law_id: str) -> tuple[float, str, bool]:
        """(score, tier name, valid) of one canon cell; NO_STANCE is (0.0, 'none', False)."""
        key = ideology_key[len(IDEOLOGY_PREFIX):] if ideology_key.startswith(IDEOLOGY_PREFIX) else ideology_key
        i, j = self.ideology_keys.index(key), self.law_ids.index(law_id)
        return int(self.score_x2[i, j]) / 2, TIER_NAMES[int(self.tier[i, j])], bool(self.valid[i, j])


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --- 1. read: the approved ZIP, in memory ------------------------------------------------------------------------

def read_r2e_zip(path: str | Path = DEFAULT_ZIP_PATH) -> dict[str, bytes]:
    """Verify the approved ZIP (bytes, member list, MANIFEST.json, the five files) and return {member: bytes}."""
    p = Path(path)
    if not p.is_file():
        raise StaticBundleError(f"승인 2E ZIP이 없습니다: {p}")
    data = p.read_bytes()
    if len(data) != R2E_ZIP_BYTES or _sha(data) != R2E_ZIP_SHA256:
        raise StaticBundleError(f"승인 2E ZIP이 아닙니다: {len(data)}바이트 {_sha(data)} "
                                f"(승인 {R2E_ZIP_BYTES}바이트 {R2E_ZIP_SHA256})")
    errors: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        want = sorted([MANIFEST_NAME, *R2E_FILES])
        if sorted(names) != want or len(set(names)) != len(names) or any(i.is_dir() for i in infos):
            raise StaticBundleError(f"ZIP 구성원이 승인 목록과 다릅니다: {names} (승인 {want})")
        members = {n: zf.read(n) for n in want}  # zipfile checks each member's CRC
    pinned = {MANIFEST_NAME: (R2E_MANIFEST_SHA256, R2E_MANIFEST_BYTES), **R2E_FILES}
    for n, (sha, size) in pinned.items():
        b = members[n]
        if len(b) != size or _sha(b) != sha:
            errors.append(f"{n}: {len(b)}바이트 {_sha(b)} (승인 {size}바이트 {sha})")
    if errors:
        raise StaticBundleError("; ".join(errors))
    manifest = json.loads(members[MANIFEST_NAME].decode("utf-8"))
    listed = {f["name"]: (f["sha256"], f["bytes"]) for f in manifest.get("files", [])}
    if listed != R2E_FILES or manifest.get("artifact") != R2E_ARTIFACT:
        raise StaticBundleError("MANIFEST.json의 파일 목록 또는 산출물 이름이 승인 값과 다릅니다")
    return members


# --- 2. compile ----------------------------------------------------------------------------------------------------

def _lines(b: bytes, name: str) -> list[str]:
    try:
        text = b.decode("ascii")
    except UnicodeDecodeError as exc:
        raise StaticBundleError(f"{name}: ASCII가 아닌 바이트가 있습니다") from exc
    if not text.endswith("\n") or "\r" in text or "\n\n" in text:
        raise StaticBundleError(f"{name}: 줄 형식(LF, 빈 줄 없음, 끝 줄바꿈)이 아닙니다")
    return text[:-1].split("\n")


def parse_score_x2(s: str) -> int:
    """'-1.50' -> -3. Only the canon's form: -2..2 on the 0.5 grid with two decimals; '-0.00' is refused."""
    m = _SCORE_RE.fullmatch(s)
    if not m or (m.group(2) == "2" and m.group(3) != "00") or s == "-0.00":
        raise StaticBundleError(f"점수 {s!r}는 -2.00~2.00의 0.50 단위 두 자리 표기가 아닙니다")
    x2 = int(m.group(2)) * 2 + (1 if m.group(3) == "50" else 0)
    return -x2 if m.group(1) else x2


def format_score(x2: int) -> str:
    return f"{x2 / 2:.2f}"


def _registry(members: dict[str, bytes], errors: list[str]) -> tuple[list, list]:
    """LAW_OPTION_REGISTRY.csv rows, cross-checked against data/politics/laws.json (permanent ids, slots, values)."""
    lines = _lines(members["LAW_OPTION_REGISTRY.csv"], "LAW_OPTION_REGISTRY.csv")
    if lines[0] != REGISTRY_HEADER:
        errors.append(f"LAW_OPTION_REGISTRY.csv 머리행 {lines[0]!r}")
    rows = []
    for n, line in enumerate(lines[1:], 2):
        f = line.split(",")
        if len(f) != 5 or f[0] not in GROUPS or not _CAT_RE.fullmatch(f[1]) or not _LAW_RE.fullmatch(f[2]) \
                or not _INT_RE.fullmatch(f[3]) or not _INT_RE.fullmatch(f[4]):
            errors.append(f"LAW_OPTION_REGISTRY.csv {n}행 형식 오류: {line!r}")
            continue
        rows.append((f[0], f[1], f[2], int(f[3]), int(f[4])))
    laws = json.loads((DATA_DIR / "laws.json").read_text(encoding="utf-8"))
    live = [(c["group"], c["id"], o["id"], int(c["slot"]), int(o["value"]))
            for c in laws["categories"] for o in c["options"]]
    if rows != live:
        errors.append(f"LAW_OPTION_REGISTRY.csv가 data/politics/laws.json 등록부(ID·슬롯·값·순서)와 다릅니다: "
                      f"{sorted(set(rows) ^ set(live))[:5]}")
    cats: list[tuple[str, str, int]] = []
    for g, c, _l, s, _v in rows:
        if not cats or cats[-1][1] != c:
            if any(x[1] == c for x in cats):
                errors.append(f"분류 {c}의 옵션이 연속되지 않습니다")
            cats.append((g, c, s))
        elif cats[-1] != (g, c, s):
            errors.append(f"분류 {c}의 그룹·슬롯이 옵션마다 다릅니다")
    if len(cats) != N_CATEGORIES or len(rows) != N_OPTIONS or len({r[2] for r in rows}) != N_OPTIONS:
        errors.append(f"분류 {len(cats)} / 옵션 {len(rows)} (계약 {N_CATEGORIES} / {N_OPTIONS}, 고유 ID)")
    return cats, rows


def compile_r2e_members(members: dict[str, bytes]) -> dict[str, Any]:
    """Compile the verified members into the bundle content (plain msgpack-able dict, fixed key order).

    No number is made or changed: every score, tier and validity flag is the canon's. Any broken rule raises
    StaticBundleError listing every reason; nothing is repaired or picked silently."""
    errors: list[str] = []
    manifest = json.loads(members[MANIFEST_NAME].decode("utf-8"))
    cats, reg_rows = _registry(members, errors)
    if errors:
        raise StaticBundleError("; ".join(errors))
    cat_index = {c: n for n, (_g, c, _s) in enumerate(cats)}
    law_index = {r[2]: n for n, r in enumerate(reg_rows)}

    lines = _lines(members["ABCD_MATRIX_LONG.csv"], "ABCD_MATRIX_LONG.csv")
    if lines[0] != LONG_HEADER:
        errors.append(f"ABCD_MATRIX_LONG.csv 머리행 {lines[0]!r}")
    keys: list[str] = []
    cells: dict[tuple[str, str], tuple[int, int, bool]] = {}
    for n, line in enumerate(lines[1:], 2):
        f = line.split(",")
        if len(f) != 9:
            errors.append(f"LONG {n}행 열 수 {len(f)}")
            continue
        ideo, grp, cat, law, slot, value, score, tier, valid = f
        if not _KEY_RE.fullmatch(ideo):
            errors.append(f"LONG {n}행 이념 키 {ideo!r}")
            continue
        r = reg_rows[law_index[law]] if law in law_index else None
        if r is None or (r[0], r[1], str(r[3]), str(r[4])) != (grp, cat, slot, value):
            errors.append(f"LONG {n}행 법률 {law!r}의 그룹·분류·슬롯·값이 등록부와 다릅니다")
            continue
        if valid not in ("0", "1") or tier not in TIER_CODE:
            errors.append(f"LONG {n}행 유효 {valid!r} / 등급 {tier!r}")
            continue
        try:
            x2 = parse_score_x2(score)
        except StaticBundleError as exc:
            errors.append(f"LONG {n}행 {exc}")
            continue
        ok = valid == "1"
        if not ok and (x2 != 0 or tier != "none"):
            errors.append(f"LONG {n}행 입장 없음(valid 0)에 점수 {score} / 등급 {tier}가 있습니다")
        if ok and tier == "none":
            errors.append(f"LONG {n}행 유효 칸의 근거 등급이 none입니다")
        if (ideo, law) in cells:
            errors.append(f"LONG {n}행 키 중복: {ideo} {law}")
            continue
        if ideo not in keys:
            keys.append(ideo)
        cells[(ideo, law)] = (x2, TIER_CODE[tier], ok)
    if len(keys) != IDEOLOGY_COUNT or len(cells) != N_CELLS or len(cells) != len(keys) * N_OPTIONS:
        errors.append(f"이념 {len(keys)} / 칸 {len(cells)} (계약 {IDEOLOGY_COUNT} x {N_OPTIONS} = {N_CELLS})")
    reg = ideology_registry()
    ordinal = {i.id: i.ordinal for i in reg.ideologies}
    if {IDEOLOGY_PREFIX + k for k in keys} != set(ordinal):
        errors.append(f"이념 키가 ideologies.json과 다릅니다: {sorted({IDEOLOGY_PREFIX + k for k in keys} ^ set(ordinal))}")
    if errors:
        raise StaticBundleError("; ".join(errors))

    shape = (IDEOLOGY_COUNT, N_OPTIONS)
    score_x2 = np.zeros(shape, dtype=np.int8)
    tier_a = np.zeros(shape, dtype=np.int8)
    valid_a = np.zeros(shape, dtype=np.bool_)
    for i, k in enumerate(keys):
        for j, r in enumerate(reg_rows):
            score_x2[i, j], tier_a[i, j], valid_a[i, j] = cells[(k, r[2])]

    counts = _counts(score_x2, valid_a, [r[0] for r in reg_rows], len(cats))
    mc = manifest.get("counts", {})
    want = {"cells": N_CELLS, "ideologies": IDEOLOGY_COUNT, "options": N_OPTIONS, "categories": N_CATEGORIES,
            "no_stance": EXPECTED_NO_STANCE, "valid_zero": EXPECTED_VALID_ZERO}
    for k, v in want.items():
        if counts[k] != v or mc.get(k) != v:
            errors.append(f"집계 {k}: 계산 {counts[k]} / MANIFEST {mc.get(k)} (계약 {v})")
    if counts["valid_half"] != EXPECTED_VALID_HALF:
        errors.append(f"유효 반정수 {counts['valid_half']} (계약 {EXPECTED_VALID_HALF})")
    for g in GROUPS:
        got = {k: counts["by_group"][g][k] for k in ("cells", "ns", "valid_zero")}
        if got != manifest.get("data_by_group", {}).get(g):
            errors.append(f"그룹 {g} 집계 {got}가 MANIFEST {manifest.get('data_by_group', {}).get(g)}와 다릅니다")
    if errors:
        raise StaticBundleError("; ".join(errors))

    a_r6 = _a_r6_record(manifest, keys, reg_rows, score_x2, tier_a, valid_a, errors)
    if errors:
        raise StaticBundleError("; ".join(errors))
    missing = len(reg.axis_basis_missing())
    arrays = {"score_x2": score_x2, "tier": tier_a, "valid": valid_a}
    return {
        "kind": R2E_BUNDLE_KIND,
        "bundle_format": R2E_BUNDLE_FORMAT_VERSION,
        "politics_model_version": int(POLITICS_MODEL_VERSION),
        "scope": "E2S-R2E-STATIC-01 ABCD 5,652 cells (36 ideologies x 157 options, 40 categories), official 2E "
                 "static canon (design 8.3.49 follow-up); static only, not wired into the runtime; scores are "
                 "static D+ preferences, not axis scores or game effects",
        "source": {"artifact": R2E_ARTIFACT, "zip_name": R2E_ZIP_NAME, "zip_sha256": R2E_ZIP_SHA256,
                   "zip_bytes": R2E_ZIP_BYTES,
                   "manifest": {"sha256": R2E_MANIFEST_SHA256, "bytes": R2E_MANIFEST_BYTES},
                   "files": {n: {"sha256": s, "bytes": b} for n, (s, b) in R2E_FILES.items()},
                   "manifest_status": str(manifest.get("status")),
                   "runtime_enabled": bool(manifest.get("runtime_enabled")),
                   "runtime_verified": bool(manifest.get("runtime_verified"))},
        "a_r6": a_r6,
        "registry_sha256": {n: _sha((DATA_DIR / n).read_bytes()) for n in REGISTRY_FILES},
        "counts": counts,
        "axis_basis": {"required": IDEOLOGY_COUNT * AXIS_COUNT, "recorded": IDEOLOGY_COUNT * AXIS_COUNT - missing,
                       "missing": missing, "complete": missing == 0,
                       "note": "record count from the ideology registry; no axis_basis records in the official 2E ZIP"},
        "ideology_keys": keys,
        "ideology_ordinal": [ordinal[IDEOLOGY_PREFIX + k] for k in keys],
        "category_ids": [c for _g, c, _s in cats],
        "category_group": [g for g, _c, _s in cats],
        "category_slot": [s for _g, _c, s in cats],
        "law_ids": [r[2] for r in reg_rows],
        "law_category_index": [cat_index[r[1]] for r in reg_rows],
        "law_value": [r[4] for r in reg_rows],
        "arrays": {k: {"dtype": dt, "shape": list(shape), "data": np.ascontiguousarray(arrays[k], np.dtype(dt)).tobytes()}
                   for k, dt in _ARRAYS.items()},
    }


def _counts(score_x2: np.ndarray, valid: np.ndarray, law_group: list[str], n_categories: int) -> dict[str, Any]:
    g = np.array(law_group)
    by = {}
    for grp in GROUPS:
        s, v = score_x2[:, g == grp], valid[:, g == grp]
        by[grp] = {"cells": int(v.size), "ns": int((~v).sum()), "valid_zero": int((v & (s == 0)).sum()),
                   "valid_half": int((v & (s % 2 != 0)).sum())}
    return {"cells": int(valid.size), "ideologies": int(valid.shape[0]), "options": int(valid.shape[1]),
            "categories": n_categories, "no_stance": int((~valid).sum()),
            "valid": int(valid.sum()), "valid_zero": int((valid & (score_x2 == 0)).sum()),
            "valid_half": int((valid & (score_x2 % 2 != 0)).sum()), "by_group": by}


def _a_r6_record(manifest, keys, reg_rows, score_x2, tier, valid, errors: list[str]) -> dict[str, Any]:
    """A-group r6 compatibility: the canon's A sources must be the approved r6 release, and its 1,656 A cells must
    equal a fresh compile of the verified r6 copy in data/politics/r2a_dplus/ (score, tier, validity)."""
    if manifest.get("source_zip_sha256", {}).get("A") != APPROVED_R6_ZIP_SHA256:
        errors.append("MANIFEST의 A 원본 ZIP SHA가 승인 r6와 다릅니다")
    if manifest.get("source_matrix_sha256", {}).get("A") != APPROVED_R6_FILE_SHA256["alaw_dplus_matrix_long.csv"]:
        errors.append("MANIFEST의 A 행렬 SHA가 승인 r6 alaw_dplus_matrix_long.csv와 다릅니다")
    verify_r6_sources(DPLUS_DIR)
    m = compile_from_dir(DPLUS_DIR)
    diff = 0
    for i, k in enumerate(keys):
        for j, r in enumerate(reg_rows):
            if r[0] != "A":
                continue
            ii, jj = m.ideology_index(k), m.law_index(r[2])
            want = (round(float(m.score[ii, jj]) * 2), int(m.tier[ii, jj]), bool(m.valid[ii, jj]))
            if (int(score_x2[i, j]), int(tier[i, j]), bool(valid[i, j])) != want:
                diff += 1
    if diff or len(m.law_ids) != sum(r[0] == "A" for r in reg_rows):
        errors.append(f"A군 {diff}칸이 승인 r6 컴파일과 다릅니다")
    return {"zip_sha256": APPROVED_R6_ZIP_SHA256, "matrix_sha256": APPROVED_R6_FILE_SHA256["alaw_dplus_matrix_long.csv"],
            "cells": int(m.valid.size), "differences": diff}


def build_r2e_bundle(zip_path: str | Path = DEFAULT_ZIP_PATH) -> dict[str, Any]:
    return compile_r2e_members(read_r2e_zip(zip_path))


# --- 3. store ------------------------------------------------------------------------------------------------------

def encode_r2e_bundle(content: dict[str, Any]) -> bytes:
    body = msgpack.packb(content, use_bin_type=True)
    outer = msgpack.packb({"kind": R2E_BUNDLE_KIND, "content_sha256": _sha(body), "content": body}, use_bin_type=True)
    return zstd.ZstdCompressor(level=19).compress(outer)


def write_r2e_bundle(path: str | Path, content: dict[str, Any] | None = None,
                     zip_path: str | Path = DEFAULT_ZIP_PATH) -> str:
    """Publish a verified .etspol outside saves/ (same contract as the A r6 bundle); returns the content SHA-256."""
    return publish_bundle_bytes(
        path, lambda: encode_r2e_bundle(content if content is not None else build_r2e_bundle(zip_path)),
        lambda b: decode_r2e_bundle(b).content_sha256)


def read_r2e_bundle(path: str | Path) -> R2EStaticBundle:
    return decode_r2e_bundle(Path(path).read_bytes())


def _check(c: dict[str, Any], errors: list[str]) -> dict[str, np.ndarray]:
    if list(c) != list(_CONTENT_KEYS):
        errors.append(f"항목 구성이 계약과 다릅니다: {list(c)}")
        return {}
    if c["kind"] != R2E_BUNDLE_KIND or c["bundle_format"] != R2E_BUNDLE_FORMAT_VERSION:
        errors.append(f"종류/형식 {c['kind']!r} {c['bundle_format']!r}")
    if c["politics_model_version"] != POLITICS_MODEL_VERSION:
        errors.append(f"정치 모델 {c['politics_model_version']} (지원 {POLITICS_MODEL_VERSION})")
    src = c["source"]
    if not isinstance(src, dict) or (src.get("zip_sha256"), src.get("zip_bytes"), src.get("manifest"),
                                     src.get("files")) != (R2E_ZIP_SHA256, R2E_ZIP_BYTES,
                                                           {"sha256": R2E_MANIFEST_SHA256, "bytes": R2E_MANIFEST_BYTES},
                                                           {n: {"sha256": s, "bytes": b} for n, (s, b) in R2E_FILES.items()}):
        errors.append("승인 2E 원본 해시 기록이 다릅니다(다른 판본의 데이터)")
    if not isinstance(c["a_r6"], dict) or c["a_r6"].get("differences") != 0 or \
            c["a_r6"].get("zip_sha256") != APPROVED_R6_ZIP_SHA256:
        errors.append("A군 r6 호환 기록이 없거나 차이가 있습니다")
    ab = c["axis_basis"]
    if not isinstance(ab, dict) or not all(type(ab.get(k)) is int for k in ("required", "recorded", "missing")) \
            or ab["required"] != IDEOLOGY_COUNT * AXIS_COUNT or ab["recorded"] + ab["missing"] != ab["required"] \
            or ab.get("complete") is not (ab["missing"] == 0):
        errors.append("axis_basis 상태 기록이 맞지 않습니다")
    for k in _LISTS:
        t = str if k in ("ideology_keys", "category_ids", "category_group", "law_ids") else int
        if not isinstance(c[k], list) or not all(type(x) is t for x in c[k]):
            errors.append(f"{k}는 {t.__name__} 목록이어야 합니다")
    if errors:
        return {}
    keys, laws, cats = c["ideology_keys"], c["law_ids"], c["category_ids"]
    if len(keys) != IDEOLOGY_COUNT or len(set(keys)) != IDEOLOGY_COUNT or sorted(c["ideology_ordinal"]) != \
            list(range(IDEOLOGY_COUNT)):
        errors.append("이념 키/순번 목록 오류")
    if len(laws) != N_OPTIONS or len(set(laws)) != N_OPTIONS or len(c["law_category_index"]) != N_OPTIONS \
            or len(c["law_value"]) != N_OPTIONS:
        errors.append("법률 옵션 목록 오류")
    if len(cats) != N_CATEGORIES or len(set(cats)) != N_CATEGORIES or len(c["category_group"]) != N_CATEGORIES \
            or len(c["category_slot"]) != N_CATEGORIES or not all(0 <= x < N_CATEGORIES for x in c["law_category_index"]):
        errors.append("법률 분류 목록 오류")
    if not isinstance(c["arrays"], dict) or list(c["arrays"]) != list(_ARRAYS):
        errors.append("배열 구성이 계약과 다릅니다")
    if errors:
        return {}
    a: dict[str, np.ndarray] = {}
    for k, dt in _ARRAYS.items():
        rec = c["arrays"][k]
        d = np.dtype(dt)
        if not isinstance(rec, dict) or set(rec) != {"dtype", "shape", "data"} or rec["dtype"] != dt \
                or rec["shape"] != [IDEOLOGY_COUNT, N_OPTIONS] or not isinstance(rec["data"], bytes) \
                or len(rec["data"]) != N_CELLS * d.itemsize:
            errors.append(f"배열 {k} dtype/shape/길이 오류")
            continue
        if d == np.bool_ and not np.isin(np.frombuffer(rec["data"], np.uint8), (0, 1)).all():
            errors.append(f"배열 {k}에 0/1이 아닌 bool 바이트가 있습니다")
        x = np.frombuffer(rec["data"], dtype=d).reshape(IDEOLOGY_COUNT, N_OPTIONS).copy()
        x.setflags(write=False)
        a[k] = x
    if errors:
        return {}
    s, t, v = a["score_x2"], a["tier"], a["valid"]
    none = TIER_CODE["none"]
    if (np.abs(s.astype(np.int16)) > 4).any() or ((t < 0) | (t >= len(TIER_NAMES))).any():
        errors.append("점수 또는 등급 코드 범위 오류")
    if ((~v) & ((s != 0) | (t != none))).any():
        errors.append("입장 없음 칸에 점수 또는 근거 등급이 있습니다(입장 없음과 0이 섞임)")
    if (v & (t == none)).any():
        errors.append("유효 칸의 근거 등급이 none입니다")
    counts = _counts(s, v, [c["category_group"][x] for x in c["law_category_index"]], len(c["category_ids"]))
    if counts != c["counts"] or (counts["no_stance"], counts["valid_zero"], counts["valid_half"]) != \
            (EXPECTED_NO_STANCE, EXPECTED_VALID_ZERO, EXPECTED_VALID_HALF):
        errors.append(f"집계가 기록/계약과 다릅니다: {counts['no_stance']} / {counts['valid_zero']} / {counts['valid_half']}")
    return a


def decode_r2e_bundle(data: bytes) -> R2EStaticBundle:
    try:
        outer = msgpack.unpackb(zstd.ZstdDecompressor().decompress(data), raw=False)
    except (zstd.ZstdError, ValueError, msgpack.UnpackException) as exc:
        raise StaticBundleError(f"2E 정적 묶음을 풀 수 없습니다(손상): {exc}") from exc
    if not isinstance(outer, dict) or set(outer) != {"kind", "content_sha256", "content"}:
        raise StaticBundleError("2E 정적 묶음의 겉 구조가 계약과 다릅니다")
    if outer["kind"] != R2E_BUNDLE_KIND:
        raise StaticBundleError(f"2E 정적 묶음이 아닙니다: {outer['kind']!r}")
    body = outer["content"]
    if not isinstance(body, bytes) or _sha(body) != outer["content_sha256"]:
        raise StaticBundleError("내용 SHA-256이 기록과 다릅니다(손상 또는 변조)")
    try:
        c = msgpack.unpackb(body, raw=False)
    except (ValueError, msgpack.UnpackException) as exc:
        raise StaticBundleError(f"내용을 풀 수 없습니다: {exc}") from exc
    if not isinstance(c, dict):
        raise StaticBundleError("내용이 사전 형식이 아닙니다")
    errors: list[str] = []
    a = _check(c, errors)
    if errors:
        raise StaticBundleError("; ".join(errors))
    return R2EStaticBundle(
        content_sha256=outer["content_sha256"], source=c["source"], a_r6=c["a_r6"],
        registry_sha256=dict(c["registry_sha256"]), counts=c["counts"], axis_basis=c["axis_basis"],
        **{k: tuple(c[k]) for k in _LISTS}, **a)


# --- 4. fidelity ---------------------------------------------------------------------------------------------------

def render_member(b: R2EStaticBundle, name: str) -> bytes:
    """Rebuild one canon file byte for byte from a stored bundle (RENDERED_MEMBERS only)."""
    law_cat = [b.category_ids[x] for x in b.law_category_index]
    law_grp = [b.category_group[x] for x in b.law_category_index]
    law_slot = [b.category_slot[x] for x in b.law_category_index]
    if name == "LAW_OPTION_REGISTRY.csv":
        out = [REGISTRY_HEADER] + [f"{law_grp[j]},{law_cat[j]},{l},{law_slot[j]},{b.law_value[j]}"
                                   for j, l in enumerate(b.law_ids)]
    elif name == "ABCD_MATRIX_LONG.csv":
        out = [LONG_HEADER]
        for i, k in enumerate(b.ideology_keys):
            for j, l in enumerate(b.law_ids):
                out.append(f"{k},{law_grp[j]},{law_cat[j]},{l},{law_slot[j]},{b.law_value[j]},"
                           f"{format_score(int(b.score_x2[i, j]))},{TIER_NAMES[int(b.tier[i, j])]},{int(b.valid[i, j])}")
    elif name == "ABCD_MATRIX_WIDE.csv":
        out = ["ideology," + ",".join(b.law_ids)]
        for i, k in enumerate(b.ideology_keys):
            out.append(k + "," + ",".join(
                format_score(int(b.score_x2[i, j])) + WIDE_TIER_LETTER[TIER_NAMES[int(b.tier[i, j])]]
                if b.valid[i, j] else "NS" for j in range(len(b.law_ids))))
    else:
        raise StaticBundleError(f"다시 만들 수 없는 파일: {name}")
    return ("\n".join(out) + "\n").encode("ascii")


def fidelity_differences(b: R2EStaticBundle, zip_path: str | Path = DEFAULT_ZIP_PATH) -> list[str]:
    """Every difference between a stored bundle and the approved ZIP ([] = faithful): each of the 5,652 rows of
    ABCD_MATRIX_LONG.csv (key, group, category, slot, value, score, tier, valid) and the rebuilt bytes of the
    LONG / WIDE / registry files against their pinned SHA-256 and the ZIP members."""
    members = read_r2e_zip(zip_path)
    out: list[str] = []
    lines = members["ABCD_MATRIX_LONG.csv"].decode("ascii")[:-1].split("\n")[1:]
    have = {}
    for i, k in enumerate(b.ideology_keys):
        for j, l in enumerate(b.law_ids):
            x = b.law_category_index[j]
            have[(k, l)] = (b.category_group[x], b.category_ids[x], str(b.category_slot[x]), str(b.law_value[j]),
                            format_score(int(b.score_x2[i, j])), TIER_NAMES[int(b.tier[i, j])], str(int(b.valid[i, j])))
    rows = 0
    for line in lines:
        f = line.split(",")
        rows += 1
        got = have.pop((f[0], f[3]), None)
        if got != (f[1], f[2], f[4], f[5], f[6], f[7], f[8]):
            out.append(f"행 다름: {line} / 묶음 {got}")
    if have:
        out.append(f"원본에 없는 묶음 칸 {len(have)}개")
    if rows != N_CELLS:
        out.append(f"원본 행 수 {rows}")
    for name in RENDERED_MEMBERS:
        r = render_member(b, name)
        if r != members[name] or _sha(r) != R2E_FILES[name][0] or len(r) != R2E_FILES[name][1]:
            out.append(f"{name} 재구성 바이트가 원본과 다릅니다")
    return out
