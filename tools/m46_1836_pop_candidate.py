"""ETS-M46-1836-POP-CANDIDATE-R1: review-only 1836 start candidate that changes three states' population only.

The stock data/scenario_1836.json (main, pinned by hash) is copied and only the ``size`` of the existing POP cohorts
of three states changes:

    hist1836.FRA_BOURBON       108,538   (1836-12-31 registered population, approved year-end proxy for the start)
    hist1836.GBR_UPPER_CANADA  374,099   (1836 colonial count)
    hist1836.GBR_NEWFOUNDLAND   73,705   (1836 colonial count)

Each state total (people -> engine units of people_per_unit) is split over the existing cohorts in proportion to their
sizes by the largest remainder method (exact rational quotas, ties by the smaller permanent POP id); a state that
cannot keep every existing cohort at >= 1 unit, or itself at >= min_units, is refused. Cohort ids, professions,
culture, cash, buildings, owners, stockpiles, countries, the scenario id and everything else stay byte for byte.

Newfoundland's 73,705 people is exactly half way between two units (7,370.5). Two variants are written:
    generator_tie  7,370 units (73,700) - the existing generator's rule int(round(k * 1000 / ppu)): the default
    half_up_tie    7,371 units (73,710) - the R2 preview's exact half-up alternative
No engine rule changes: the variants differ only in the integer written for that one state.

The candidates are written to review/m46_1836_pop_candidate_r1/ (outside data/ and assets/, so never bundled by the
packaging step and never read by the game's own start dialog). The real game loader reads them like any scenario.

    python tools/m46_1836_pop_candidate.py            # check: committed candidates / manifest == rebuilt from stock
    python tools/m46_1836_pop_candidate.py --write    # rebuild them
    python tools/m46_1836_pop_candidate.py --play [--variant half_up_tie] [--workdir DIR]
        # review launcher: the normal start dialog and main window on the candidate; the working folder (default
        # review_runs/m46_1836_pop_candidate_r1/<variant>) holds the window's default saves/ folder, so its saves stay
        # apart from the normal saves/ folder. Saves are normal format-6 files (no game code changes here).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BASE_MAIN_SHA = "ff7dbf9464f88dfce098ac5887a46d51f6eefcc0"
PREV_REVIEW_SHA = "2f0b0459e45319329655870cb88badd11899e77e"  # preview R2 (population only), reviewed
STOCK_REL = "data/scenario_1836.json"
COUNTRIES_REL = "data/history/1836/countries.json"
# the stock file of main (unchanged since 076abb0): raw bytes and canonical JSON (sorted keys, line endings ignored)
STOCK_RAW_SHA256 = "d56ecdc75a2c850aeb57c8088a43cdcfc2f8d8c64e257a07f1c72411c78c9bbc"
STOCK_CANONICAL_SHA256 = "83b296fd40ca934e6305804cff00fc8acdf189cc6b70501658e4d6b49b5d32ac"

REVIEW_DIR = Path("review/m46_1836_pop_candidate_r1")
MANIFEST_PATH = REVIEW_DIR / "candidate_manifest.json"
MANIFEST_SCHEMA = "ets.m46.1836_pop_candidate_manifest.v1"
VARIANTS = {"generator_tie": "scenario_1836_pop_candidate_r1.json",
            "half_up_tie": "scenario_1836_pop_candidate_r1_halfup.json"}
DEFAULT_VARIANT = "generator_tie"
RUN_DIR = Path("review_runs/m46_1836_pop_candidate_r1")

# Source, date, jurisdiction and raw figure of each target, recorded apart from the engine units. Cited, not copied.
TARGETS: tuple[dict, ...] = (
    {"state_code": "hist1836.FRA_BOURBON", "name_ko": "부르봉섬", "people": 108538,
     "date": "1836-12-31", "date_use": "year-end figure used as the 1836-01-01 start (approved proxy)",
     "jurisdiction": "Ile Bourbon, registered population as printed (free, enslaved and two annexed groups); "
                     "whether garrison and officials without property are included is not established",
     "raw_formula": "36803+69296+1346+1093",
     "sources": ["https://beta-omk.manioc.org/files/original/11294/SCH13274.pdf",
                 "https://beta-omk.manioc.org/files/original/13425/MMC16129-3.pdf#page=29"],
     "approval": "producer approval 2026-12-20 12:53:17 KST (year-end proxy); preview R1 Windows review confirmed",
     "reread_here": "not re-read in this environment"},
    {"state_code": "hist1836.GBR_UPPER_CANADA", "name_ko": "어퍼캐나다", "people": 374099,
     "date": "1836", "date_use": "year of the count (month unknown)",
     "jurisdiction": "Upper Canada colonial aggregate; coverage of the interior and of Indigenous people unclear",
     "raw_formula": "374099 (raw figure; the audit row carried 374000 rounded to thousands)",
     "sources": ["https://www150.statcan.gc.ca/n1/pub/98-187-x/4064809-eng.htm"],
     "approval": "raw figure confirmed by the independent Windows review (preview R1/R2 instruction)",
     "reread_here": "not re-read: the host is not reachable from this environment"},
    {"state_code": "hist1836.GBR_NEWFOUNDLAND", "name_ko": "뉴펀들랜드", "people": 73705,
     "date": "1836", "date_use": "year of the count (month unknown)",
     "jurisdiction": "Newfoundland colonial aggregate; coverage of the interior and of Indigenous people unclear",
     "raw_formula": "73705 (raw figure; the audit row carried 73700 rounded to hundreds)",
     "sources": ["https://www150.statcan.gc.ca/n1/pub/98-187-x/4064809-eng.htm"],
     "approval": "raw figure confirmed by the independent Windows review (preview R1/R2 instruction)",
     "reread_here": "not re-read: the host is not reachable from this environment"},
)
TARGET_CODES = tuple(t["state_code"] for t in TARGETS)
# things this candidate must not touch (listed in the manifest for the reviewer)
NOT_IN_SCOPE = ("hist1836.GBR_MALACCA and hist1836.GBR_MAURITIUS (source pending)", "partial and grid estimates",
                "Delaware earth_hitech_fab and every other facility or industry", "unconfirmed deposits",
                "the Belgium pilot scenario and the 1,117 read-only states", "1957 / 2035 / M1 scenarios")


class CandidateError(Exception):
    pass


def canonical_sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def scenario_text(obj: dict) -> str:
    """The generator's own file form (tools/build_scenario_1836.py: indent 1, UTF-8, trailing newline)."""
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n")


# ------------------------------------------------------------------------------------------------ rules
def unit_rules(people: int, ppu: int) -> dict:
    """Every rounding of a people count to engine units, kept apart. 'generator' is the existing builder's float rule
    int(round(thousands * 1000 / ppu)) (Python round: an exact half goes to the even neighbour)."""
    return {"floor": people // ppu, "half_up": (people + ppu // 2) // ppu,
            "generator": int(round((people / 1000) * 1000 / ppu)), "exact_half": people % ppu * 2 == ppu}


VARIANT_RULE = {"generator_tie": "generator", "half_up_tie": "half_up"}


def redistribute(cohorts: list[tuple[int, int]], target: int, min_units: int) -> list[int]:
    """Split ``target`` units over existing cohorts ``(permanent pop id, size)`` in proportion to their sizes: exact
    quotas, floors, the remainder one by one to the largest fractional parts, ties by the smaller pop id. Raises
    CandidateError when the minimum cohort (>= 1 unit for every non-empty cohort) or min_units cannot be kept."""
    ids = [int(i) for i, _ in cohorts]
    sizes = [int(s) for _, s in cohorts]
    if not cohorts or len(set(ids)) != len(ids) or sum(sizes) <= 0 or any(s < 0 for s in sizes):
        raise CandidateError("코호트가 없거나 ID가 겹치거나 인구가 없습니다")
    if target < min_units:
        raise CandidateError(f"목표 {target}단위가 주 최소 {min_units}단위보다 작습니다")
    total = sum(sizes)
    quota = [Fraction(target * s, total) for s in sizes]
    out = [q.numerator // q.denominator for q in quota]
    order = sorted(range(len(sizes)), key=lambda i: (-(quota[i] - out[i]), ids[i]))
    for i in order[:target - sum(out)]:
        out[i] += 1
    if any(s > 0 and o < 1 for s, o in zip(sizes, out)):
        raise CandidateError("기존 코호트를 1단위 이상으로 유지할 수 없습니다(최소 코호트)")
    return out


# ------------------------------------------------------------------------------------------------ build
def load_stock(root: Path = ROOT) -> tuple[dict, dict]:
    raw = (root / STOCK_REL).read_bytes()
    stock = json.loads(raw.decode("utf-8"))
    if canonical_sha(stock) != STOCK_CANONICAL_SHA256:
        raise CandidateError(f"{STOCK_REL}가 main {BASE_MAIN_SHA[:7]}의 stock이 아닙니다(정규 해시)")
    figures = json.loads((root / COUNTRIES_REL).read_text(encoding="utf-8"))
    return stock, figures


def build_candidate(stock: dict, figures: dict, variant: str) -> tuple[dict, list[dict]]:
    """(candidate scenario, per-target record). Only the target cohorts' ``size`` changes."""
    if variant not in VARIANTS:
        raise CandidateError(f"모르는 변형 {variant}")
    ppu, min_units = int(figures["people_per_unit"]), int(figures["min_units"])
    cand = copy.deepcopy(stock)
    regions = {r["code"]: r for r in cand["regions"]}
    records = []
    for t in TARGETS:
        reg = regions.get(t["state_code"])
        if reg is None:
            raise CandidateError(f"{t['state_code']}가 stock 시나리오에 없습니다")
        rules = unit_rules(t["people"], ppu)
        target = rules[VARIANT_RULE[variant]]
        before = [(int(p["id"]), int(p["size"])) for p in reg["pops"]]
        after = redistribute(before, target, min_units)
        for p, s in zip(reg["pops"], after):
            p["size"] = s
        stock_units = sum(s for _, s in before)
        records.append({
            "state_code": t["state_code"], "name_ko": t["name_ko"], "raw_people": t["people"],
            "thousands": str(Decimal(t["people"]) / 1000), "date": t["date"], "date_use": t["date_use"],
            "jurisdiction": t["jurisdiction"], "raw_formula": t["raw_formula"], "sources": t["sources"],
            "approval": t["approval"], "reread_here": t["reread_here"],
            "unit_rules": rules, "rule_used": VARIANT_RULE[variant], "engine_units": target,
            "engine_people": target * ppu, "engine_minus_raw_people": target * ppu - t["people"],
            "stock_units": stock_units, "stock_people": stock_units * ppu,
            "engine_minus_stock_people": (target - stock_units) * ppu,
            "cohorts": [{"pop_id": pid, "profession": p["profession"], "before": s0, "after": s1}
                        for p, (pid, s0), s1 in zip(reg["pops"], before, after)],
        })
    return cand, records


def changed_paths(a, b, path: str = "") -> list[str]:
    """JSON paths where two values differ (types compared too)."""
    if type(a) is not type(b):
        return [path or "/"]
    if isinstance(a, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += [f"{path}/{k}"] if (k not in a or k not in b) else changed_paths(a[k], b[k], f"{path}/{k}")
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [f"{path}#len"]
        return [p for i, (x, y) in enumerate(zip(a, b)) for p in changed_paths(x, y, f"{path}[{i}]")]
    return [] if a == b else [path or "/"]


def expected_paths(stock: dict, records: list[dict]) -> set[str]:
    idx = {r["code"]: i for i, r in enumerate(stock["regions"])}
    return {f"/regions[{idx[r['state_code']]}]/pops[{j}]/size" for r in records
            for j, c in enumerate(r["cohorts"]) if c["before"] != c["after"]}


def build_all(root: Path = ROOT) -> tuple[dict, dict[str, str]]:
    """(manifest, {variant: candidate file text})."""
    stock, figures = load_stock(root)
    texts, variants = {}, {}
    for variant, fname in VARIANTS.items():
        cand, records = build_candidate(stock, figures, variant)
        paths = changed_paths(stock, cand)
        if set(paths) != expected_paths(stock, records):
            raise CandidateError(f"{variant}: 지정한 POP size 밖이 바뀌었습니다")
        text = scenario_text(cand)
        texts[variant] = text
        variants[variant] = {
            "file": (REVIEW_DIR / fname).as_posix(), "raw_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "canonical_sha256": canonical_sha(cand), "changed_paths": len(paths),
            "changed_cohorts": sum(c["before"] != c["after"] for r in records for c in r["cohorts"]),
            "cohorts_listed": sum(len(r["cohorts"]) for r in records), "scenario_id": cand["scenario_id"],
            "targets": records}
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "note": "Generated by tools/m46_1836_pop_candidate.py --write. Review-only candidates; the game's start dialog "
                "and packaging never read review/. Nothing here is a default.",
        "base_main_sha": BASE_MAIN_SHA, "previous_review_sha": PREV_REVIEW_SHA,
        "stock": {"file": STOCK_REL, "raw_sha256": STOCK_RAW_SHA256, "canonical_sha256": STOCK_CANONICAL_SHA256,
                  "scenario_id": stock["scenario_id"]},
        "people_per_unit": int(figures["people_per_unit"]), "min_units": int(figures["min_units"]),
        "default_variant": DEFAULT_VARIANT, "variants": variants, "not_in_scope": list(NOT_IN_SCOPE),
    }
    return manifest, texts


def manifest_text(manifest: dict) -> str:
    return json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def check(root: Path = ROOT) -> list[str]:
    try:
        if hashlib.sha256(_lf((root / STOCK_REL).read_bytes())).hexdigest() != STOCK_RAW_SHA256:
            return [f"{STOCK_REL}: main의 stock 바이트가 아닙니다"]
        manifest, texts = build_all(root)
    except (CandidateError, OSError, ValueError) as exc:
        return [str(exc)]
    out = []
    for variant, fname in VARIANTS.items():
        p = root / REVIEW_DIR / fname
        try:
            if _lf(p.read_bytes()) != texts[variant].encode("utf-8"):
                out.append(f"{p.name}: 다시 만든 후보와 바이트가 다릅니다")
        except OSError as exc:
            out.append(f"{p.name}: {exc}")
    try:
        if _lf((root / MANIFEST_PATH).read_bytes()).decode("utf-8") != manifest_text(manifest):
            out.append("candidate_manifest.json이 다시 만든 것과 다릅니다")
    except OSError as exc:
        out.append(f"{MANIFEST_PATH}: {exc}")
    return out


def candidate_path(variant: str = DEFAULT_VARIANT, root: Path = ROOT) -> Path:
    return root / REVIEW_DIR / VARIANTS[variant]


# ------------------------------------------------------------------------------------------------ review launcher
def play(variant: str, workdir: Path | None) -> int:
    """The normal start dialog and main window on the candidate file (review only)."""
    problems = check(ROOT)
    if problems:
        for p in problems:
            print(f"오류: {p}")
        return 1
    scenario = candidate_path(variant)
    work = (workdir or (ROOT / RUN_DIR / variant)).resolve()
    (work / "saves").mkdir(parents=True, exist_ok=True)
    os.chdir(work)  # the window's save / open dialogs default to ./saves: the review folder, not the normal one
    print(f"후보 {variant}: {scenario}\n작업 폴더(저장 기본 위치): {work / 'saves'}")
    from build import m2_app
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    m2_app.configure_numba_cache()
    m2_app.warmup_numba_kernels(m2_app.resolve_data_path("data/m1_scenario.json"))
    fmt = QSurfaceFormat()
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    QSurfaceFormat.setDefaultFormat(fmt)
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(m2_app.AEROSPACE_TELEMETRY_QSS)
    dlg = m2_app.CountrySelectDialog(scenario_path=scenario)
    if dlg.exec() != m2_app.CountrySelectDialog.DialogCode.Accepted:
        return 0
    win = m2_app.MainWindow(scenario_path=dlg.selected_scenario_path, player_country_id=dlg.selected_country_id,
                            start_worker=True, enable_m3=dlg.enable_m3,
                            start_variant=getattr(dlg, "selected_start_variant", ""))
    win.setWindowTitle(win.windowTitle() + f"  [검수 후보 {variant} — 정식 아님]")
    win.show()
    return int(app.exec())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="rebuild the candidate files and the manifest")
    ap.add_argument("--play", action="store_true", help="review launcher (start dialog + main window)")
    ap.add_argument("--variant", choices=sorted(VARIANTS), default=DEFAULT_VARIANT)
    ap.add_argument("--workdir", type=Path, default=None)
    args = ap.parse_args(argv)
    if args.play:
        return play(args.variant, args.workdir)
    if args.write:
        manifest, texts = build_all(ROOT)
        (ROOT / REVIEW_DIR).mkdir(parents=True, exist_ok=True)
        for variant, fname in VARIANTS.items():
            (ROOT / REVIEW_DIR / fname).write_text(texts[variant], encoding="utf-8", newline="\n")
        (ROOT / MANIFEST_PATH).write_text(manifest_text(manifest), encoding="utf-8", newline="\n")
        for v, m in manifest["variants"].items():
            print(f"wrote {m['file']} raw_sha256={m['raw_sha256']} changed_cohorts={m['changed_cohorts']}")
        return 0
    problems = check(ROOT)
    for p in problems:
        print(f"오류: {p}")
    if not problems:
        print("OK: stock is main's; both candidates and the manifest match a fresh build")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
