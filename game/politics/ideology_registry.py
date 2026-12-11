"""M4-2.1A ideology registry (design 8.3.24-8.3.26): 36 ideologies, 10 axes, 8 families, IG and profession affinity.

Static data only. data/politics/{ideologies,ig_ideology_affinity,profession_politics}.json are loaded once,
checked against their contract and turned into read-only NumPy arrays. Nothing in the engine, AI, snapshot or
save reads this yet (M4-2.1B / 2.1C are locked); there is no SimState field for it.

- Axis values (design 8.3.24 "int8x2 + validity mask"): an axis value is -2..+2 in steps of 0.5 (integers by
  default, a 0.5 only with a recorded axis_basis) and is stored as int8 code = 2 x value (-4..4) in vectors_x2, with
  vector_valid bool[36, 10]. A JSON null is "no position" (valid False, code 0); a 0 is an explicit neutral (valid
  True, code 0). The two are never merged. encode_axis_value / decode_axis_value are the only conversion;
  vectors is the decoded float32 view (exact: halves are binary fractions) for consumers.
- axis_basis (per ideology, optional, per axis): provenance records {"basis": text, "source": text}. The registry
  stores and checks them but never invents one; axes without a record are reported by axis_basis_missing().
  The shipped data has none yet (design 8.3.24/11.8.6: the detailed basis is still to be confirmed).
- ig_affinity float32[18, 36]: primary 1.5, secondary 0.8, unlisted 0 (the IG6 fascism/nazism 0.8 is a documented
  conditional and is NOT in this matrix).
- prof_affinity float32[13, 36] is compiled, not stored: J = clip(H[primary] + 0.5 * mean(H[secondaries]), 0, 2).
- The ideology vectors and tags are cross-checked against the approved D+ source
  (data/politics/r2a_dplus/alaw_dplus_source.json, ids there are without the 'ideo.' prefix). Any difference is an
  error; neither side is picked silently.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from game.core import constants as K
from game.politics.registry import DATA_DIR, PoliticsRegistryError

# Version of the static politics data contract (ideology registry + D+ compile). Independent of
# persistence.SAVE_FORMAT_VERSION: nothing of this is saved yet.
POLITICS_MODEL_VERSION = 1

IDEOLOGY_COUNT = 36
AXIS_COUNT = 10
AXES: tuple[str, ...] = ("power", "coordination", "redistribution", "ownership", "citizenship", "tradition",
                         "regional_power", "international_order", "environment", "automation")
FAMILY_IDS: tuple[str, ...] = ("traditional", "liberal_market", "socialist", "national_state", "self_determination",
                               "preservation", "technology", "solar_digital")
IDEOLOGY_PREFIX = "ideo."
AFFINITY_PRIMARY = 1.5  # design 8.3.26
AFFINITY_SECONDARY = 0.8
PROF_SECONDARY_FACTOR = 0.5
PROF_AFFINITY_MAX = 2.0
DPLUS_DIR = DATA_DIR / "r2a_dplus"


class IdeologyRegistryError(PoliticsRegistryError):
    """The ideology data breaks its contract."""


AXIS_SCALE = 2  # design 8.3.24: int8 x 2
AXIS_MIN, AXIS_MAX = -2.0, 2.0
AXIS_BASIS_FIELDS = ("basis", "source")


def axis_value_error(v) -> str | None:
    """Why v is not a legal axis value (None: legal). Legal: null, or a number in -2..2 on the 0.5 grid."""
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v):
        return f"{v!r}는 숫자 또는 null이어야 합니다"
    if not AXIS_MIN <= v <= AXIS_MAX:
        return f"{v!r}는 -2~2 범위 밖입니다"
    if float(v) * AXIS_SCALE != round(float(v) * AXIS_SCALE):
        return f"{v!r}는 0.5 단위가 아닙니다"
    return None


def is_half(v) -> bool:
    """A legal axis value that is not a whole number (the 0.5 exception of design 8.3.24)."""
    return axis_value_error(v) is None and v is not None and float(v) != int(float(v))


def axis_vector_errors(owner: str, vector, axis_basis) -> list[str]:
    """B2-FIX-03 B202-06: the one axis contract for every entry point (the registry, the D+ compiler API and the
    static compile CLI that calls it).

    - ``vector``: a list of AXIS_COUNT values, each null or -2..2 on the 0.5 grid (axis_value_error);
    - ``axis_basis`` (None or missing = no records): an object keyed by axis name; each record is exactly
      {"basis": non-empty text, "source": non-empty text} (design 8.3.24 provenance, never generated);
    - a half value needs a record for ITS axis (a record on another axis does not count).

    Ideology axis provenance (axis_basis) is not the law categories' common axis basis (E-BASIS of the D+
    compiler); the two are checked and reported separately."""
    errors: list[str] = []
    if not isinstance(vector, list) or len(vector) != AXIS_COUNT:
        return [f"{owner}: 벡터는 {AXIS_COUNT}칸 목록이어야 합니다"]
    for v in vector:
        why = axis_value_error(v)  # -2..2 on the 0.5 grid or null (int8 x 2 storage, design 8.3.24)
        if why:
            errors.append(f"{owner}: 벡터 값 {why}")
    basis = {} if axis_basis is None else axis_basis
    if not isinstance(basis, dict):
        return errors + [f"{owner}: axis_basis는 축 이름을 키로 한 객체여야 합니다"]
    for ax, rec in basis.items():
        if ax not in AXES:
            errors.append(f"{owner}: axis_basis에 없는 축 {ax!r}")
        elif not isinstance(rec, dict) or set(rec) != set(AXIS_BASIS_FIELDS) or not all(
                isinstance(rec[k], str) and rec[k].strip() for k in AXIS_BASIS_FIELDS):
            errors.append(f"{owner}: axis_basis[{ax}]는 비어 있지 않은 basis, source 문자열만 가져야 합니다")
    for ax, v in zip(AXES, vector):
        # a half value is an exception that needs a recorded basis (design 8.3.24 "근거 있는 0.5 예외")
        if is_half(v) and ax not in basis:
            errors.append(f"{owner}: {ax} 축의 0.5 값 {v}에 axis_basis 근거가 없습니다")
    return errors


def encode_axis_value(v) -> tuple[int, bool]:
    """(int8 code = 2 x value, valid). null -> (0, False); an explicit 0 -> (0, True)."""
    why = axis_value_error(v)
    if why:
        raise IdeologyRegistryError(f"축 값 {why}")
    if v is None:
        return 0, False
    return int(round(float(v) * AXIS_SCALE)), True


def axis_code_error(code, valid) -> str | None:
    """B2-FIX-03 B202-05: why (code, valid) is not a stored axis value (None: it is one).

    The stored form is int8 code = 2 x value with a bool validity mask (design 8.3.24):
    - ``code``: a Python int or a NumPy signed integer (np.int8 as stored, or a wider signed integer read from a
      widened array), -4..4. Not accepted: bool / np.bool_, any float (also 2.0), str, unsigned NumPy integers,
      None or any other type; nothing is converted before it is checked;
    - ``valid``: a Python bool or np.bool_ (the mask's own type); 0 / 1 or strings are not a mask value;
    - no position (valid False) is stored as code 0, so (code != 0, False) is not a stored value."""
    if not isinstance(valid, (bool, np.bool_)):
        return f"유효 표시 {valid!r}는 bool이어야 합니다"
    if isinstance(code, (bool, np.bool_)) or not isinstance(code, (int, np.signedinteger)):
        return f"축 부호 {code!r}({type(code).__name__})는 정수(int 또는 NumPy 부호 있는 정수)여야 합니다"
    c = int(code)
    if not -AXIS_MAX * AXIS_SCALE <= c <= AXIS_MAX * AXIS_SCALE:
        return f"축 부호 {c}는 -4~4 범위 밖입니다"
    if not valid and c != 0:
        return f"위치 없음(유효 아님)인 축의 부호는 0이어야 합니다 (부호 {c})"
    return None


def decode_axis_value(code, valid) -> int | float | None:
    """Inverse of encode_axis_value: None for no position, an int for whole values, a float for halves.
    The pair is checked first (axis_code_error); nothing is coerced."""
    why = axis_code_error(code, valid)
    if why:
        raise IdeologyRegistryError(why)
    if not valid:
        return None
    c = int(code)
    return c // AXIS_SCALE if c % AXIS_SCALE == 0 else c / AXIS_SCALE


@dataclass(frozen=True, slots=True)
class AxisBasis:
    """Provenance of one axis value (design 8.3.24 axis_basis); text as recorded, never generated."""
    basis: str
    source: str


@dataclass(frozen=True, slots=True)
class Ideology:
    ordinal: int
    id: str
    name_ko: str
    vector: tuple[int | float | None, ...]  # AXES order, None = no position, halves as float
    axis_basis: tuple[AxisBasis | None, ...]  # AXES order, None = not recorded
    tags: tuple[str, ...]
    programs: str
    emergence: str
    family: str


@dataclass(frozen=True, slots=True)
class ConditionalAffinity:
    """Documented but inactive affinity (design 8.3.26 IG6 note); never part of ig_affinity."""
    ig: str
    ideologies: tuple[str, ...]
    weight: float
    min_crisis: float
    active: bool
    note_ko: str


@dataclass(frozen=True)
class IdeologyRegistry:
    axes: tuple[str, ...]
    ideologies: tuple[Ideology, ...]  # by ordinal
    families: tuple[str, ...]
    family_members: dict[str, tuple[str, ...]]
    vectors_x2: np.ndarray  # int8[36, 10]: code = 2 x axis value (storage contract)
    vector_valid: np.ndarray  # bool[36, 10]
    vectors: np.ndarray  # float32[36, 10]: decoded values, 0 where not valid
    family_of: np.ndarray  # int8[36], index into families
    ig_ids: tuple[str, ...]  # interest_groups.json slot order
    ig_affinity: np.ndarray  # float32[18, 36]
    conditional_affinities: tuple[ConditionalAffinity, ...]
    profession_names: tuple[str, ...]  # PROF_NAME_BY_ID order
    prof_primary_ig: tuple[str, ...]
    prof_secondary_igs: tuple[tuple[str, ...], ...]
    prof_affinity: np.ndarray  # float32[13, 36], compiled
    a_job: np.ndarray  # float32[13]; TODO(balance): initial experimental values (profession_politics.json)

    def index(self, ideology_id: str) -> int:
        for i in self.ideologies:
            if i.id == ideology_id:
                return i.ordinal
        raise KeyError(ideology_id)

    def axis_value(self, ideology_id: str, axis: str) -> int | float | None:
        r, a = self.index(ideology_id), self.axes.index(axis)
        return decode_axis_value(int(self.vectors_x2[r, a]), bool(self.vector_valid[r, a]))

    def axis_basis_missing(self) -> list[tuple[str, str]]:
        """(ideology, axis) pairs without a recorded axis_basis (null axes included)."""
        return [(i.id, ax) for i in self.ideologies for ax, b in zip(self.axes, i.axis_basis) if b is None]


def _read(name: str) -> dict:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def _read_dplus_source() -> dict:
    return json.loads((DPLUS_DIR / "alaw_dplus_source.json").read_text(encoding="utf-8"))


def _readonly(a: np.ndarray) -> np.ndarray:
    a.setflags(write=False)
    return a


def _dups(xs) -> list:
    seen, out = set(), []
    for x in xs:
        if x in seen and x not in out:
            out.append(x)
        seen.add(x)
    return out


def build_ideology_registry(ideo_doc: dict, aff_doc: dict, prof_doc: dict, igs_doc: dict,
                            dplus_source: dict) -> IdeologyRegistry:
    errors: list[str] = []

    # --- axes and ideologies -------------------------------------------------------------------------------
    if tuple(ideo_doc.get("axes", ())) != AXES:
        errors.append(f"축 순서가 계약과 다릅니다: {ideo_doc.get('axes')} (계약 {list(AXES)})")
    rows = list(ideo_doc.get("ideologies", []))
    ids = [str(r.get("id")) for r in rows]
    if len(rows) != IDEOLOGY_COUNT:
        errors.append(f"이념 수 {len(rows)}개, 계약은 {IDEOLOGY_COUNT}개")
    if _dups(ids):
        errors.append(f"이념 ID 중복: {_dups(ids)}")
    ords = [r.get("ordinal") for r in rows]
    if sorted(o for o in ords if isinstance(o, int)) != list(range(len(rows))) or not all(isinstance(o, int) for o in ords):
        errors.append(f"이념 ordinal이 0..{len(rows) - 1}을 한 번씩 쓰지 않습니다")
    for r in rows:
        if not str(r.get("id", "")).startswith(IDEOLOGY_PREFIX):
            errors.append(f"이념 ID {r.get('id')}: '{IDEOLOGY_PREFIX}' 접두사가 없습니다")
        vec = r.get("vector")
        if not isinstance(vec, list) or len(vec) != AXIS_COUNT:
            errors.append(f"{r.get('id')}: 벡터는 {AXIS_COUNT}칸이어야 합니다")
            continue
        # the shared axis contract (values, axis_basis records, a half only with its own axis's record)
        errors.extend(axis_vector_errors(str(r.get("id")), vec, r.get("axis_basis", {})))
        tags = r.get("tags")
        if not isinstance(tags, list) or not tags or _dups(tags):
            errors.append(f"{r.get('id')}: 태그 목록이 비었거나 중복이 있습니다")
        for key in ("name_ko", "programs", "emergence", "family"):
            if not isinstance(r.get(key), str) or not r.get(key):
                errors.append(f"{r.get('id')}: '{key}' 값이 없습니다")
    if errors:
        raise IdeologyRegistryError("; ".join(errors))
    rows.sort(key=lambda r: r["ordinal"])
    known = {r["id"] for r in rows}

    # --- families: 8 ids in design order, every ideology in exactly one ------------------------------------
    fams = list(ideo_doc.get("families", []))
    fam_ids = tuple(str(f.get("id")) for f in fams)
    if fam_ids != FAMILY_IDS:
        errors.append(f"계열 목록/순서가 계약과 다릅니다: {list(fam_ids)}")
    where: dict[str, list[str]] = {}
    for f in fams:
        for m in f.get("members", []):
            where.setdefault(str(m), []).append(str(f.get("id")))
    for m in sorted(where):
        if m not in known:
            errors.append(f"계열 {where[m]}에 없는 이념 {m}")
        elif len(where[m]) > 1:
            errors.append(f"이념 {m}이 계열 {where[m]}에 두 번 이상 들어 있습니다")
    for r in rows:
        if r["id"] not in where:
            errors.append(f"이념 {r['id']}이 어느 계열에도 없습니다")
        elif where[r["id"]] != [r["family"]]:
            errors.append(f"이념 {r['id']}의 family '{r['family']}'가 계열 목록 {where[r['id']]}과 다릅니다")

    # --- cross-check with the approved D+ source ---------------------------------------------------------
    if tuple(dplus_source.get("axes", ())) != AXES:
        errors.append("D+ 원본의 축 순서가 계약과 다릅니다")
    src = {IDEOLOGY_PREFIX + str(i["id"]): i for i in dplus_source.get("ideologies", [])}
    if set(src) != known:
        errors.append(f"D+ 원본과 이념 ID가 다릅니다: 등록부에만 {sorted(known - set(src))}, D+에만 {sorted(set(src) - known)}")
    for r in rows:
        s = src.get(r["id"])
        if s is None:
            continue
        if int(s["ordinal"]) != r["ordinal"] + 1:
            errors.append(f"{r['id']}: ordinal {r['ordinal']}과 D+ 표시 순번 {s['ordinal']}이 맞지 않습니다")
        if list(s["vector"]) != list(r["vector"]):
            errors.append(f"{r['id']}: 벡터 {r['vector']}가 D+ 원본 {s['vector']}와 다릅니다")
        if sorted(s["tags"]) != sorted(r["tags"]):  # the release lists tags alphabetically; order is not data
            errors.append(f"{r['id']}: 태그 {r['tags']}가 D+ 원본 {s['tags']}와 다릅니다")

    # --- IG affinity -------------------------------------------------------------------------------------
    ig_rows = sorted(igs_doc["interest_groups"], key=lambda g: g["slot"])
    ig_ids = tuple(str(g["id"]) for g in ig_rows)
    if len(ig_ids) != K.IG_COUNT:
        errors.append(f"이익집단 수 {len(ig_ids)}, 계약은 {K.IG_COUNT}")
    w = aff_doc.get("weights", {})
    if (w.get("primary"), w.get("secondary"), w.get("unlisted")) != (AFFINITY_PRIMARY, AFFINITY_SECONDARY, 0.0):
        errors.append(f"친화도 가중치 {w}가 계약(주 1.5, 보조 0.8, 미기재 0)과 다릅니다")
    arows = list(aff_doc.get("rows", []))
    if [str(a.get("ig")) for a in arows] != list(ig_ids):
        errors.append("IG 친화도 행이 interest_groups.json의 18개 IG ID와 슬롯 순서로 일치하지 않습니다")
    pos = {r["id"]: r["ordinal"] for r in rows}
    h64 = np.zeros((K.IG_COUNT, IDEOLOGY_COUNT), dtype=np.float64)
    for g, a in enumerate(arows[: K.IG_COUNT]):
        if "slot" in a and int(a["slot"]) != g:
            errors.append(f"IG 친화도 {a.get('ig')}: slot {a['slot']}이 실제 슬롯 {g}와 다릅니다")
        prim, sec = list(a.get("primary", [])), list(a.get("secondary", []))
        if not prim:
            errors.append(f"IG 친화도 {a.get('ig')}: 주 이념이 없습니다")
        for x in _dups(prim + sec):
            errors.append(f"IG 친화도 {a.get('ig')}: 이념 {x}이 두 번 이상 나옵니다")
        for x, val in [(p, AFFINITY_PRIMARY) for p in prim] + [(s, AFFINITY_SECONDARY) for s in sec]:
            if x not in pos:
                errors.append(f"IG 친화도 {a.get('ig')}: 없는 이념 {x}")
            elif h64[g, pos[x]] == 0.0:
                h64[g, pos[x]] = val
    conds = []
    for c in aff_doc.get("conditional_affinities", []):
        if c.get("ig") not in ig_ids or any(x not in pos for x in c.get("ideologies", [])):
            errors.append(f"조건부 친화도 {c.get('ig')}: 없는 IG 또는 이념")
        if c.get("active") is not False or c.get("in_static_matrix") is not False:
            errors.append(f"조건부 친화도 {c.get('ig')}: 2.1A에서는 비활성(active=false)이고 정적 행렬 밖이어야 합니다")
        conds.append(ConditionalAffinity(str(c.get("ig")), tuple(c.get("ideologies", [])), float(c.get("weight", 0)),
                                         float(c.get("min_crisis", 0)), bool(c.get("active")), str(c.get("note_ko", ""))))

    # --- professions: J = clip(H[primary] + 0.5 * mean(H[secondary]), 0, 2) --------------------------------
    prows = list(prof_doc.get("rows", []))
    if [str(p.get("profession")) for p in prows] != list(K.PROF_NAME_BY_ID):
        errors.append("직업 행이 PROF_NAME_BY_ID의 13개 직업과 같은 순서로 일치하지 않습니다")
    ig_pos = {g: n for n, g in enumerate(ig_ids)}
    j64 = np.zeros((K.PROFESSION_COUNT, IDEOLOGY_COUNT), dtype=np.float64)
    a_job = np.zeros(K.PROFESSION_COUNT, dtype=np.float32)
    prim_ig, sec_igs = [], []
    for p_idx, p in enumerate(prows[: K.PROFESSION_COUNT]):
        prim, sec = p.get("primary_ig"), list(p.get("secondary_igs", []))
        bad = [x for x in [prim, *sec] if x not in ig_pos]
        if bad or prim in sec or _dups(sec):
            errors.append(f"직업 {p.get('profession')}: IG 참조 오류 (없는 IG {bad} 또는 중복)")
            continue
        aj = p.get("a_job")
        if isinstance(aj, bool) or not isinstance(aj, (int, float)) or not np.isfinite(aj):
            errors.append(f"직업 {p.get('profession')}: a_job 값이 숫자가 아닙니다")
            continue
        row = h64[ig_pos[prim]].copy()
        if sec:
            row += PROF_SECONDARY_FACTOR * np.mean(h64[[ig_pos[s] for s in sec]], axis=0)
        j64[p_idx] = np.clip(row, 0.0, PROF_AFFINITY_MAX)
        a_job[p_idx] = np.float32(aj)
        prim_ig.append(str(prim))
        sec_igs.append(tuple(str(s) for s in sec))
    if errors:
        raise IdeologyRegistryError("; ".join(errors))

    vectors_x2 = np.zeros((IDEOLOGY_COUNT, AXIS_COUNT), dtype=np.int8)
    valid = np.zeros((IDEOLOGY_COUNT, AXIS_COUNT), dtype=np.bool_)
    for r in rows:
        for a, v in enumerate(r["vector"]):
            vectors_x2[r["ordinal"], a], valid[r["ordinal"], a] = encode_axis_value(v)
    vectors = np.where(valid, vectors_x2.astype(np.float32) / np.float32(AXIS_SCALE), np.float32(0.0)).astype(np.float32)

    def _basis(r) -> tuple[AxisBasis | None, ...]:
        b = r.get("axis_basis", {})
        return tuple(AxisBasis(b[ax]["basis"], b[ax]["source"]) if ax in b else None for ax in AXES)

    family_of = np.array([FAMILY_IDS.index(r["family"]) for r in rows], dtype=np.int8)
    ideologies = tuple(Ideology(int(r["ordinal"]), str(r["id"]), str(r["name_ko"]),
                                tuple(decode_axis_value(int(vectors_x2[r["ordinal"], a]), bool(valid[r["ordinal"], a]))
                                      for a in range(AXIS_COUNT)), _basis(r),
                                tuple(str(t) for t in r["tags"]), str(r["programs"]), str(r["emergence"]),
                                str(r["family"])) for r in rows)
    return IdeologyRegistry(
        axes=AXES, ideologies=ideologies, families=FAMILY_IDS,
        family_members={str(f["id"]): tuple(str(m) for m in f["members"]) for f in fams},
        vectors_x2=_readonly(vectors_x2), vector_valid=_readonly(valid), vectors=_readonly(vectors),
        family_of=_readonly(family_of),
        ig_ids=ig_ids, ig_affinity=_readonly(h64.astype(np.float32)), conditional_affinities=tuple(conds),
        profession_names=tuple(K.PROF_NAME_BY_ID), prof_primary_ig=tuple(prim_ig), prof_secondary_igs=tuple(sec_igs),
        prof_affinity=_readonly(j64.astype(np.float32)), a_job=_readonly(a_job),
    )


@lru_cache(maxsize=1)
def ideology_registry() -> IdeologyRegistry:
    return build_ideology_registry(_read("ideologies.json"), _read("ig_ideology_affinity.json"),
                                   _read("profession_politics.json"), _read("interest_groups.json"),
                                   _read_dplus_source())
