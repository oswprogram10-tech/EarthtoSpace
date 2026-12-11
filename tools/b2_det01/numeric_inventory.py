"""B2-DET-01: inventory of numeric operations whose bits may depend on the platform, the compiler or the thread
count, in the product code (game/ and build/; tools/ and tests/ are not product paths).

It walks the AST of every module and lists:
- calls of libm-backed functions (cos, sin, tan, arccos/arcsin/arctan/arctan2, exp, expm1, log, log1p, log2,
  log10, pow / np.power, cbrt, hypot, tanh/sinh/cosh) through math.* or np.*; ``x ** y`` with a non-integer or
  non-constant exponent (pow);
- sqrt (IEEE correctly rounded on every platform: listed, low risk);
- floating aggregation: np.sum / mean / dot / cumsum / prod / average / matmul / ``@``, math.fsum, sum(), and
  ``+=`` / ``-=`` inside a numba ``prange`` loop on a name defined outside it (a parallel reduction whose
  combination order depends on the thread count);
- random numbers (game.core.rng and any numpy / random module use) and stochastic comparisons;
- numba decorators with fastmath=True (FMA contraction / reassociation allowed) or parallel=True;
- float ``%`` and floor division (fmod / floor semantics) on non-integer operands are not detectable without
  types and are not listed.

Each row gets a category from its module (1 authoritative simulation state, 2 AI decisions / commands,
3 statistics / UI display, 4 graphics rendering, 0 loader / tooling at load time) and a risk class:
  libm = result bits depend on the platform math library (the B203-HASH01 class),
  reduction = depends on thread count / chunking,
  fastmath = depends on compiler contraction,
  ieee = correctly rounded basic operation (same bits on IEEE-754 hardware with the same operation order),
  rng = project RNG stream (deterministic integer arithmetic) or a foreign RNG (flagged).

    python -I tools/b2_det01/numeric_inventory.py --out NUMERIC_CALLSITE_INVENTORY.csv
"""

from __future__ import annotations

import argparse
import ast
import re
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBM = {"cos", "sin", "tan", "arccos", "arcsin", "arctan", "arctan2", "acos", "asin", "atan", "atan2", "exp",
        "expm1", "exp2", "log", "log1p", "log2", "log10", "pow", "power", "float_power", "cbrt", "hypot", "tanh",
        "sinh", "cosh", "erf", "gamma", "lgamma"}
IEEE = {"sqrt"}
AGG = {"sum", "mean", "dot", "cumsum", "prod", "average", "matmul", "fsum", "nansum", "var", "std", "einsum",
       "tensordot", "inner", "vdot", "linalg"}
RNG_MODULES = {"random", "np.random", "numpy.random"}


def category(rel: str) -> int:
    if rel.startswith("game/renderer/") or rel.startswith("game/ui/globe") or "/shaders" in rel:
        return 4
    if rel.startswith("game/ui/") or rel in ("game/core/state_diff.py", "game/core/snapshot.py") or rel.startswith("build/") \
            or rel.startswith("game/ui"):
        return 3
    if rel.startswith("game/ai/"):
        return 2
    if rel in ("game/core/loader.py", "game/core/persistence.py") or rel.startswith("game/geo/") and "split" not in rel:
        return 0
    return 1


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


class Visitor(ast.NodeVisitor):
    def __init__(self, rel: str, lines: list[str]):
        self.rel, self.lines, self.rows = rel, lines, []
        self.func: list[str] = []
        self.njit: list[dict] = []
        self.prange_depth = 0
        self.outer_names: list[set[str]] = []

    def _row(self, node, op, risk, note=""):
        dec = self.njit[-1] if self.njit else {}
        self.rows.append({
            "file": self.rel, "line": node.lineno, "function": ".".join(self.func) or "<module>", "operation": op,
            "risk": risk, "category": category(self.rel), "in_njit": bool(dec), "fastmath": dec.get("fastmath", ""),
            "parallel": dec.get("parallel", ""), "in_prange": self.prange_depth > 0,
            "code": self.lines[node.lineno - 1].strip()[:160], "note": note})

    def visit_FunctionDef(self, node):
        dec = {}
        for d in node.decorator_list:
            name = _dotted(d.func) if isinstance(d, ast.Call) else _dotted(d)
            if name.split(".")[-1] in ("njit", "jit", "vectorize", "guvectorize"):
                dec = {"njit": True}
                if isinstance(d, ast.Call):
                    for kw in d.keywords:
                        if kw.arg in ("fastmath", "parallel") and isinstance(kw.value, ast.Constant):
                            dec[kw.arg] = bool(kw.value.value)
                if dec.get("fastmath"):
                    self._row(node, "@njit(fastmath=True)", "fastmath", "contraction / reassociation allowed")
        self.func.append(node.name)
        self.njit.append(dec) if dec else None
        assigned = {t.id for n in ast.walk(node) if isinstance(n, (ast.Assign, ast.AnnAssign)) for t in
                    (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)}
        assigned |= {a.arg for a in node.args.args}
        self.outer_names.append(assigned)
        self.generic_visit(node)
        self.outer_names.pop()
        if dec:
            self.njit.pop()
        self.func.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_For(self, node):
        is_prange = isinstance(node.iter, ast.Call) and _dotted(node.iter.func).split(".")[-1] == "prange"
        if is_prange:
            body_assigned = {t.id for n in ast.walk(node) if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
            for n in ast.walk(node):
                if isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult)):
                    if n.target.id not in body_assigned:
                        self.prange_depth += 1
                        self._row(n, f"prange reduction {n.target.id} {type(n.op).__name__}=", "reduction",
                                  "scalar reduction across prange iterations: float combination order follows the thread chunks")
                        self.prange_depth -= 1
            self.prange_depth += 1
            self.generic_visit(node)
            self.prange_depth -= 1
        else:
            self.generic_visit(node)

    def visit_Call(self, node):
        name = _dotted(node.func)
        last = name.split(".")[-1]
        head = name.split(".")[0]
        if head in ("math", "np", "numpy") or name in ("sum",):
            if last in LIBM:
                self._row(node, name, "libm")
            elif last in IEEE:
                self._row(node, name, "ieee", "sqrt is correctly rounded (IEEE-754)")
            elif last in AGG or name == "sum":
                self._row(node, name, "aggregation", "result depends on summation order; same order -> same bits")
            if ".random" in name or name.startswith("random."):
                self._row(node, name, "rng-foreign", "not the project RNG stream")
        low = name.lower()
        if (re.search(r"(^|[._])rng|splitmix", low) or low.endswith("_rng")) and head not in ("np", "numpy"):
            self._row(node, name, "rng", "project RNG stream (game/core/rng.py, SplitMix64 integer arithmetic)")
        self.generic_visit(node)

    def visit_BinOp(self, node):
        if isinstance(node.op, ast.Pow):
            r = node.right
            const_int = isinstance(r, ast.Constant) and isinstance(r.value, int)
            const_half = isinstance(r, ast.Constant) and r.value == 0.5
            if not const_int:
                self._row(node, "** (pow)", "ieee" if const_half else "libm",
                          "x ** 0.5 -> sqrt in numba" if const_half else "float or variable exponent -> pow")
        if isinstance(node.op, ast.MatMult):
            self._row(node, "@ (matmul)", "aggregation")
        self.generic_visit(node)


# Reviewed by hand (B2-DET-01): what each platform-dependent call actually feeds. Key: (file, function).
OVERRIDES = {
    ("game/economy/market.py", "compute_phase_penalty"): (1, "stage4 route cost, window closure (phase >= 0.35), strategic reorder surcharge: the B203-HASH01 path (observed 1 ULP difference)"),
    ("game/economy/market.py", "compute_latitude_multiplier"): (1, "stage4 surcharge x latitude multiplier for origins with atmosphere (float32 latitude); no difference observed in the captures"),
    ("game/economy/escrow.py", "_phase_penalty_escrow"): (1, "stage1 in-transit cargo waits while phase >= 0.35 (escrow state); same formula as market.py, separate copy"),
    ("game/economy/orders.py", "_phase_penalty_numba"): (1, "same formula, defined but no caller found in game/ (dead copy)"),
    ("game/economy/logistics.py", "compute_edge_phase_penalty"): (3, "compute_next_window_weeks (state_diff UI) and compute_multihop_path (tests only); not in the tick"),
    ("game/core/engine.py", "get_phase_penalty"): (3, "OrbitGraph inspection method (tests); not in the tick"),
    ("game/core/constants.py", "compute_latitude_multiplier_rad"): (2, "AI layers.py:1249 launch-site scoring and missions.py:225 launch multiplier rounded to 4 decimals (mission state): categories 1 and 2"),
    ("game/core/state_diff.py", "build_state_diff"): (3, "UI diff only"),
}
OFFLINE = ("game/geo/history.py", "game/geo/sea_lanes.py", "game/geo/transport.py")


# Threshold comparisons fed by a platform-dependent value or the RNG (reviewed by hand; an AST cannot tell which
# comparisons see such values). They are where an ULP difference can become a discrete difference.
MANUAL = [
    ("game/economy/market.py", 893, "stage4 kernel", "pp0 >= 0.35", "threshold", 1, "hop closed while phase >= 0.35; closest exact phase of the real synodics to 0.35 is 0.0045 away (measured)"),
    ("game/economy/market.py", 1042, "stage4 kernel", "pph >= 0.35", "threshold", 1, "same window rule, strategic reorder path"),
    ("game/economy/market.py", 1103, "stage4 kernel", "pp0 >= 0.35", "threshold", 1, "same window rule"),
    ("game/economy/market.py", 1231, "stage4 kernel", "pp0 < 0.35 or is_strat_g", "threshold", 1, "same window rule"),
    ("game/economy/market.py", 1297, "stage4 kernel", "compute_phase_penalty(...) < 0.35", "threshold", 1, "same window rule"),
    ("game/economy/market.py", 1333, "stage4 kernel", "pp0 >= 0.35", "threshold", 1, "same window rule"),
    ("game/economy/escrow.py", 105, "stage1 escrow kernel", "pp < 0.35", "threshold", 1, "in-transit cargo departs only when the window is open"),
    ("game/economy/escrow.py", 127, "stage1 escrow kernel", "pp_next < 0.35", "threshold", 1, "next hop window"),
    ("game/space/missions.py", 466, "advance_missions_week", "roll <= reliability", "threshold", 1, "roll = (splitmix64 draw % 10000) / 10000: integer arithmetic and one correctly rounded division, platform independent"),
    ("game/space/missions.py", 225, "launch site", "round(compute_latitude_multiplier_rad(lat), 4)", "threshold", 1, "math.sin result rounded to 4 decimals: a 1-ulp sin difference can change the rounded value only at a .00005 tie; none checked here"),
    ("game/economy/logistics.py", 184, "compute_multihop_path", "max_phase < 0.35", "threshold", 3, "UI / tests only"),
]


def scan(paths: list[Path]) -> list[dict]:
    rows = []
    for p in paths:
        rel = p.relative_to(ROOT).as_posix()
        src = p.read_text(encoding="utf-8")
        v = Visitor(rel, src.splitlines())
        v.visit(ast.parse(src))
        for r in v.rows:
            key = (r["file"], r["function"].split(".")[0])
            if key in OVERRIDES:
                r["category"], r["note"] = OVERRIDES[key][0], OVERRIDES[key][1]
            elif r["file"] in OFFLINE:
                r["category"], r["note"] = 0, "offline 1836 scenario builder (tools/build_scenario_1836.py) writes committed JSON; not run during play or load"
        rows += v.rows
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    files = sorted(p for d in ("game", "build") for p in (ROOT / d).rglob("*.py") if "__pycache__" not in p.parts)
    rows = scan(files)
    for f, ln, fn, op, risk, cat, note in MANUAL:
        code = (ROOT / f).read_text(encoding="utf-8").splitlines()[ln - 1].strip()[:160]
        rows.append({"file": f, "line": ln, "function": fn, "operation": op, "risk": risk, "category": cat, "in_njit": f != "game/space/missions.py",
                     "fastmath": False if f != "game/space/missions.py" else "", "parallel": "", "in_prange": False, "code": code, "note": note})
    cols = ["file", "line", "function", "operation", "risk", "category", "in_njit", "fastmath", "parallel", "in_prange", "code", "note"]
    with a.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    from collections import Counter
    c = Counter((r["risk"], r["category"]) for r in rows)
    for k in sorted(c):
        print(k, c[k])
    print(len(rows), "rows from", len(files), "files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
