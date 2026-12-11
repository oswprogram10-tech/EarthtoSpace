"""M4-2.1A product D+ compiler (design 8.3.28, 8.3.37, 8.3.42): the 36 x 46 A-group law preference matrix.

Input is the approved R2A D+ release copied byte for byte into data/politics/r2a_dplus/ (alaw_dplus_source.json,
vector_fallback_exceptions.json, ranking_constraints.json, release_changes.json). Pure Python/NumPy, deterministic,
and the same definitions as the release's reference compiler r2a_dplus_release.py:

- per cell the highest source wins: core > explicit > tag > vector > NO_STANCE;
- vector S = 2 - sum_k |v_k - a_k| / |K| over the axes both the ideology and the law define (the law's axes are
  the category's common axis basis, E-BASIS); no common axis, or a law with vector_fallback false (only
  law.a01_chartered_company_rule, approved in vector_fallback_exceptions.json), gives NO_STANCE;
- NO_STANCE = score 0 + valid False; a valid 0 is an explicit/derived neutral. score, tier and valid are kept apart;
- no automatic scaling, clipping or rank correction: a broken rule (same-cell conflict, tag conflict, core tie,
  ranking constraint, NO_STANCE coverage, expected counts, unknown law id) raises DplusCompileError.

Only the A group (A01-A11, 46 options) is compiled. B-D group preferences are not generated here (Round 2B-2E);
there is no API for them. Not wired into the engine, AI, snapshot or saves (M4-2.1B/2.1C locked).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from game.politics.ideology_registry import DPLUS_DIR, IDEOLOGY_PREFIX, axis_value_error, axis_vector_errors
from game.politics.registry import PoliticsRegistryError, registry

TIER_NONE, TIER_VECTOR, TIER_TAG, TIER_EXPLICIT, TIER_CORE = 0, 1, 2, 3, 4
TIER_NAMES: tuple[str, ...] = ("none", "vector", "tag", "explicit", "core")
TIER_CODE = {n: c for c, n in enumerate(TIER_NAMES)}
N_IDEO, N_LAW, N_AXES = 36, 46, 10
A_GROUP = "A"


class DplusCompileError(PoliticsRegistryError):
    """The D+ source data breaks a compile or validation rule (codes as in the reference compiler)."""


@dataclass(frozen=True, slots=True)
class Cell:
    score: float
    tier: str
    valid: bool


@dataclass(frozen=True)
class DplusMatrix:
    ideology_ids: tuple[str, ...]  # 'ideo.*' in ordinal order
    law_ids: tuple[str, ...]  # canonical option order: laws.json A01..A11, option value order
    law_category: tuple[str, ...]  # category id per law column
    categories: tuple[str, ...]  # A01..A11
    score: np.ndarray  # float32[36, 46]; 0 where not valid
    tier: np.ndarray  # int8[36, 46]; TIER_* code (provenance only, never an order key)
    valid: np.ndarray  # bool[36, 46]; False = NO_STANCE

    def ideology_index(self, ideology_id: str) -> int:
        key = ideology_id if ideology_id.startswith(IDEOLOGY_PREFIX) else IDEOLOGY_PREFIX + ideology_id
        return self.ideology_ids.index(key)

    def law_index(self, law_id: str) -> int:
        return self.law_ids.index(law_id)

    def category_columns(self, category: str) -> tuple[int, ...]:
        """Column indices of one category in canonical option order (the deterministic tie key)."""
        return tuple(n for n, c in enumerate(self.law_category) if c == category)

    def cell(self, ideology_id: str, law_id: str) -> Cell:
        i, l = self.ideology_index(ideology_id), self.law_index(law_id)
        return Cell(float(self.score[i, l]), TIER_NAMES[int(self.tier[i, l])], bool(self.valid[i, l]))


def _read(d: Path, name: str) -> dict:
    return json.loads((d / name).read_text(encoding="utf-8"))


def load_dplus_inputs(d: Path = DPLUS_DIR) -> dict:
    return {"source": _read(d, "alaw_dplus_source.json"),
            "exceptions": _read(d, "vector_fallback_exceptions.json")["exceptions"],
            "constraints": _read(d, "ranking_constraints.json"),
            "changes": _read(d, "release_changes.json")}


def _in_range(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and -2.0 <= x <= 2.0


def _dups(xs) -> list:
    seen, out = set(), []
    for x in xs:
        if x in seen and x not in out:
            out.append(x)
        seen.add(x)
    return sorted(out, key=str)


def _canonical_a_laws() -> list[tuple[str, str]]:
    """(law id, category id) of the A-group options in laws.json, category slot then option value order."""
    reg = registry()
    return [(o.id, c.id) for c in reg.categories if c.group == A_GROUP for o in sorted(c.options, key=lambda o: o.value)]


def _structure(src: dict, exceptions: list, rc: dict) -> list[str]:
    e: list[str] = []
    axes = list(src.get("axes", []))
    ideos, laws = list(src.get("ideologies", [])), list(src.get("laws", []))
    ids = [i["id"] for i in ideos]
    ords = [i["ordinal"] for i in ideos]
    lids = [l["id"] for l in laws]
    if len(axes) != N_AXES or len(set(axes)) != N_AXES:
        e.append(f"E-COUNT 축 {len(axes)}개(고유 {len(set(axes))}개), 계약 {N_AXES}개")
    if len(ids) != N_IDEO or len(lids) != N_LAW:
        e.append(f"E-COUNT 이념 {len(ids)} / 법률 {len(lids)}, 계약 {N_IDEO} / {N_LAW}")
    for name, xs in (("이념 ID", ids), ("이념 순번", ords), ("법률 ID", lids),
                     ("순위 제약 ID", [r["id"] for r in rc.get("ranking_constraints", [])]),
                     ("태그 입장", [(t["ideology"], t["tag"]) for t in src.get("tag_stances", [])])):
        if _dups(xs):
            e.append(f"E-ID {name} 중복: {_dups(xs)}")
    if sorted(ords) != list(range(1, N_IDEO + 1)):
        e.append("E-ID 이념 순번이 1..36이 아닙니다")
    for i in ideos:
        # same axis contract as the registry: null or -2..2 on the 0.5 grid (int8 x 2 storage, design 8.3.24)
        vec = i.get("vector")
        if not isinstance(vec, list) or len(vec) != N_AXES or any(axis_value_error(v) is not None for v in vec):
            e.append(f"E-RANGE 이념 {i['id']} 벡터 {vec}")
        # B2-FIX-03 B202-06: the registry's whole axis contract, provenance included (a half value only with an
        # axis_basis record for its own axis). E-AXIS-BASIS is the ideology's axis provenance; E-BASIS (below)
        # is the law categories' common axis basis.
        else:
            e.extend(f"E-AXIS-BASIS {x}" for x in axis_vector_errors(f"이념 {i['id']}", vec, i.get("axis_basis")))
    for l in laws:
        if any(a not in axes or not _in_range(v) for a, v in l["axes"].items()):
            e.append(f"E-RANGE 법률 {l['id']} 축 {l['axes']}")
        if not isinstance(l.get("vector_fallback"), bool):
            e.append(f"E-FALLBACK {l['id']}: vector_fallback은 true 또는 false여야 합니다")
    # product check: every law id is a registered option (laws.json, 157 options) of the same category, and the
    # 46 laws are exactly the A group. Columns follow the laws.json order (the consumer tie key), not the file's.
    opts = registry().options
    for l in laws:
        o = opts.get(l["id"])
        if o is None:
            e.append(f"E-LAWID {l['id']}: laws.json(157개 선택지)에 없는 법률 ID")
        elif o.category_id != l.get("category"):
            e.append(f"E-LAWID {l['id']}: 범주 {l.get('category')}가 laws.json의 {o.category_id}와 다릅니다")
    canon = _canonical_a_laws()
    if not any(x.startswith("E-LAWID") for x in e) and sorted((l["id"], l["category"]) for l in laws) != sorted(canon):
        e.append("E-LAWID D+ 법률이 laws.json의 A군 선택지 46개와 같지 않습니다")
    known_i, known_l = set(ids), set(lids)
    known_tags = {t for l in laws for t in l.get("tags", [])}
    for s in src.get("stances", []):
        if s["ideology"] not in known_i or s["law"] not in known_l:
            e.append(f"E-ID 입장이 없는 이념/법률을 가리킵니다: {s['ideology']} {s['law']}")
        if s["tier"] not in ("core", "explicit"):
            e.append(f"E-TIER {s['ideology']} {s['law']}: tier {s['tier']}")
        if not _in_range(s["value"]):
            e.append(f"E-RANGE {s['ideology']} {s['law']}: 값 {s['value']}")
        if s["tier"] == "core" and abs(s["value"]) != 2:
            e.append(f"E-TIER {s['ideology']} {s['law']}: core 값 {s['value']}가 ±2가 아닙니다")
    for t in src.get("tag_stances", []):
        if t["ideology"] not in known_i or t["tag"] not in known_tags:
            e.append(f"E-ID 태그 입장이 없는 이념/태그를 가리킵니다: {t['ideology']} {t['tag']}")
        if not _in_range(t["value"]):
            e.append(f"E-RANGE 태그 입장 {t['ideology']} {t['tag']}: {t['value']}")
    for r in rc.get("ranking_constraints", []):
        if (r["ideology"] not in known_i or any(x not in known_l for x in r["better"] + r["worse"])
                or r["op"] not in (">", ">=", "==")):
            e.append(f"E-ID 순위 제약 {r['id']}: 없는 이념/법률 또는 연산자 {r['op']}")
    seen: dict = {}
    for s in src.get("stances", []):
        k = (s["ideology"], s["law"])
        if k in seen:
            e.append(f"E-DUP 같은 칸에 입장이 둘 {k}: {seen[k]} / {s['value']}")
        seen[k] = s["value"]
    basis: dict = {}
    for l in laws:
        ks = frozenset(l["axes"])
        if basis.setdefault(l["category"], ks) != ks:
            e.append(f"E-BASIS {l['id']}: 축 {sorted(ks)}이 범주 공통 기저 {sorted(basis[l['category']])}와 다릅니다")
    approved = {x["law"]: x for x in exceptions}
    by_id = {l["id"]: l for l in laws}
    for l in laws:
        if l.get("vector_fallback") is False:
            if l["id"] not in approved:
                e.append(f"E-FALLBACK {l['id']}: 승인된 예외 없이 벡터 대체가 꺼져 있습니다")
            elif approved[l["id"]]["tag"] not in l.get("tags", []):
                e.append(f"E-FALLBACK {l['id']}: 예외 태그 {approved[l['id']]['tag']}가 법률 태그가 아닙니다")
    for law in approved:
        if law not in by_id or by_id[law].get("vector_fallback") is not False:
            e.append(f"E-FALLBACK 예외 {law}는 vector_fallback=false 법률이 아닙니다")
    return e


def _compile_cells(src: dict) -> tuple[dict, list[str]]:
    exp = {(s["ideology"], s["law"]): s for s in src["stances"]}
    tagv: dict = {}
    for t in src["tag_stances"]:
        tagv.setdefault((t["ideology"], t["tag"]), set()).add(t["value"])
    cells, errors = {}, []
    ax = src["axes"]
    for i in src["ideologies"]:
        for l in src["laws"]:
            k = (i["id"], l["id"])
            hits: set = set()
            for tg in l.get("tags", []):
                hits |= tagv.get((i["id"], tg), set())
            if len(hits) > 1:
                errors.append(f"E-TAG {k}: 태그 입장 충돌 {sorted(hits)}")
            if k in exp:
                cells[k] = (float(exp[k]["value"]), exp[k]["tier"], True)
            elif len(hits) == 1:
                cells[k] = (float(next(iter(hits))), "tag", True)
            elif l.get("vector_fallback", True):
                common = [n for n, a in enumerate(ax) if i["vector"][n] is not None and l["axes"].get(a) is not None]
                if common:
                    s = 2.0 - sum(abs(i["vector"][n] - l["axes"][ax[n]]) for n in common) / len(common)
                    cells[k] = (s, "vector", True)
                else:
                    cells[k] = (0.0, "none", False)
            else:
                cells[k] = (0.0, "none", False)
    for k, (s, _t, v) in cells.items():
        if v and not -2.0 <= s <= 2.0:
            errors.append(f"E-RANGE 컴파일 값 {k}: {s}")
    return cells, errors


def _categories(src: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for l in src["laws"]:
        out.setdefault(l["category"], []).append(l["id"])
    return out


def _semantic(src: dict, exceptions: list, rc: dict, cells: dict) -> list[str]:
    e: list[str] = []
    groups = _categories(src)
    for i in src["ideologies"]:
        o = i["id"]
        for _c, ids in groups.items():
            pos = [l for l in ids if cells[(o, l)][1] == "core" and cells[(o, l)][0] > 0]
            neg = [l for l in ids if cells[(o, l)][1] == "core" and cells[(o, l)][0] < 0]
            other = [l for l in ids if cells[(o, l)][1] not in ("core", "none")]
            for l in pos:
                e += [f"E-CORE {o} {l} +2 core가 {m} {cells[(o, m)][0]:+.2f}와 같거나 밀립니다"
                      for m in other if cells[(o, m)][0] >= 2.0]
            for l in neg:
                e += [f"E-CORE {o} {l} -2 core가 {m} {cells[(o, m)][0]:+.2f}와 같거나 덜 낮습니다"
                      for m in other if cells[(o, m)][0] <= -2.0]
    for r in rc.get("ranking_constraints", []):
        o = r["ideology"]
        for b in r["better"]:
            for w in r["worse"]:
                cb, cw = cells[(o, b)], cells[(o, w)]
                if not cb[2] or not cw[2]:
                    e.append(f"E-RC-NS {r['id']} {o}: {b} 또는 {w}가 NO_STANCE입니다")
                    continue
                ok = {">": cb[0] > cw[0], ">=": cb[0] >= cw[0], "==": cb[0] == cw[0]}[r["op"]]
                if not ok:
                    e.append(f"E-RC {r['id']} {o}: {b} {cb[0]:+.2f} {r['op']} {w} {cw[0]:+.2f}가 거짓입니다")
    for x in exceptions:
        ns = sorted(o["id"] for o in src["ideologies"] if not cells[(o["id"], x["law"])][2])
        want = sorted(x["no_stance_ideologies"])
        if ns != want:
            e.append(f"E-COVER {x['law']}: NO_STANCE 이념 {ns}가 승인 목록 {want}와 다릅니다")
    return e


def _composition(cells: dict, expected: dict | None) -> list[str]:
    if not expected:
        return []
    got = {"cells": len(cells)}
    for v in cells.values():
        got[v[1]] = got.get(v[1], 0) + 1
    return [f"E-COUNT {k}: 컴파일 {got.get(k, 0)}개, 기대 {n}개" for k, n in expected.items() if got.get(k, 0) != n]


def ranking_constraint_results(matrix: DplusMatrix, constraints: dict) -> list[tuple[str, str, str, str, bool]]:
    """Every (constraint id, ideology, better, worse, holds) comparison; NO_STANCE never holds."""
    out = []
    for r in constraints.get("ranking_constraints", []):
        for b in r["better"]:
            for w in r["worse"]:
                cb, cw = matrix.cell(r["ideology"], b), matrix.cell(r["ideology"], w)
                ok = cb.valid and cw.valid and {">": cb.score > cw.score, ">=": cb.score >= cw.score,
                                                "==": cb.score == cw.score}[r["op"]]
                out.append((r["id"], r["ideology"], b, w, ok))
    return out


def compile_dplus(source: dict, exceptions: list, constraints: dict, expected_counts: dict | None = None) -> DplusMatrix:
    """Compile and validate; raises DplusCompileError listing every broken rule."""
    errors = _structure(source, exceptions, constraints)
    if errors:
        raise DplusCompileError("; ".join(errors))
    cells, errors = _compile_cells(source)
    errors += _semantic(source, exceptions, constraints, cells)
    errors += _composition(cells, expected_counts)
    if errors:
        raise DplusCompileError("; ".join(errors))
    ideos = sorted(source["ideologies"], key=lambda i: i["ordinal"])
    laws = _canonical_a_laws()
    score = np.zeros((N_IDEO, N_LAW), dtype=np.float32)
    tier = np.zeros((N_IDEO, N_LAW), dtype=np.int8)
    valid = np.zeros((N_IDEO, N_LAW), dtype=np.bool_)
    for r, i in enumerate(ideos):
        for c, (lid, _cat) in enumerate(laws):
            s, t, v = cells[(i["id"], lid)]
            score[r, c], tier[r, c], valid[r, c] = s, TIER_CODE[t], v
    for a in (score, tier, valid):
        a.setflags(write=False)
    cats = tuple(dict.fromkeys(c for _l, c in laws))
    return DplusMatrix(tuple(IDEOLOGY_PREFIX + i["id"] for i in ideos), tuple(l for l, _c in laws),
                       tuple(c for _l, c in laws), cats, score, tier, valid)


def compile_from_dir(d: Path = DPLUS_DIR) -> DplusMatrix:
    x = load_dplus_inputs(d)
    return compile_dplus(x["source"], x["exceptions"], x["constraints"], x["changes"].get("expected_counts"))


@lru_cache(maxsize=1)
def dplus_matrix() -> DplusMatrix:
    return compile_from_dir(DPLUS_DIR)


def long_rows(matrix: DplusMatrix) -> list[list[str]]:
    """Rows of alaw_dplus_matrix_long.csv (ideology without prefix, law, score %.2f, tier, valid 0/1)."""
    out = [["ideology", "law", "score", "tier", "valid"]]
    for r, iid in enumerate(matrix.ideology_ids):
        for c, lid in enumerate(matrix.law_ids):
            out.append([iid[len(IDEOLOGY_PREFIX):], lid, f"{float(matrix.score[r, c]):.2f}",
                        TIER_NAMES[int(matrix.tier[r, c])], str(int(matrix.valid[r, c]))])
    return out
