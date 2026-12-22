"""PROPOSAL EXAMPLES ONLY (ETS-ENDGAME-FOUNDATION-R1). Not used by the game, not a decided rule.

Reads reference runs of tools/endgame_2100_reference.py and prints, for the undecided parts of the 2100 settlement
(master design v4.4 §8.5.7; CONTENT-INTEGRATION-01), what each candidate rule would give on real data. The candidates
use no tuning constants: every one is relative to the countries in the same game.

  N1 linear relative: 1000 * x / max(x)            (0 for all if max <= 0)
  N2 log relative:    1000 * ln(1+x) / ln(1+max x)  (0 for all if max <= 0)
  S1 space = 0.5 * N(non-Earth pop) + 0.5 * 10 * pop-weighted mean S of own non-Earth regions
  S2 space = N(self-sufficient population), self-sufficient population = sum over own regions of pop * S / 100
  M1 milestone = 1000 * achieved / 11            M2 milestone = N1(achieved count)
  G1 GDP = the settlement week's value           G2 GDP = mean of the 52 weeks of 2100
S uses the stored self-sufficiency where present, otherwise the instantaneous value.

    .venv/bin/python tools/endgame_proposal_examples.py REF.json [REF.json ...] > examples.md
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path


def n1(vals: dict[str, float]) -> dict[str, float]:
    m = max(vals.values(), default=0.0)
    return {k: (1000.0 * v / m if m > 0 else 0.0) for k, v in vals.items()}


def n2(vals: dict[str, float]) -> dict[str, float]:
    m = max(vals.values(), default=0.0)
    return {k: (1000.0 * math.log1p(max(0.0, v)) / math.log1p(m) if m > 0 else 0.0) for k, v in vals.items()}


def _s(region: dict) -> float:
    s = region["self_sufficiency_stored"]
    return float(region["self_sufficiency_instant"] if s is None else s)


def components(raw: dict, gdp_mean: dict[str, float] | None) -> dict:
    tags = [c["tag"] for c in raw["countries"]]
    prestige = {c["tag"]: c["prestige"] for c in raw["countries"]}
    gdp_week = {c["tag"]: c["gdp_weekly_value_added"] for c in raw["countries"]}
    pop = {c["tag"]: float(c["non_earth_pop"]) for c in raw["countries"]}
    ms = {c["tag"]: float(len(c["milestones"])) for c in raw["countries"]}
    regions = {t: [r for r in raw["space_regions"] if r["owner"] == t] for t in tags}
    mean_s = {t: (sum(r["pop"] * _s(r) for r in regions[t]) / pop[t] if pop[t] > 0 else 0.0) for t in tags}
    ss_pop = {t: sum(r["pop"] * _s(r) / 100.0 for r in regions[t]) for t in tags}
    out = {"raw": {t: {"prestige": prestige[t], "gdp_week": gdp_week[t], "gdp_mean_2100": (gdp_mean or {}).get(t),
                       "non_earth_pop": pop[t], "pop_weighted_S": mean_s[t], "self_sufficient_pop": ss_pop[t],
                       "milestones": ms[t]} for t in tags}}
    np1 = n1(pop)
    out["P_N1"], out["P_N2"] = n1(prestige), n2(prestige)
    out["G1_N1"], out["G1_N2"] = n1(gdp_week), n2(gdp_week)
    if gdp_mean:
        out["G2_N1"], out["G2_N2"] = n1(gdp_mean), n2(gdp_mean)
    out["S1_N1"] = {t: 0.5 * np1[t] + 0.5 * 10.0 * mean_s[t] for t in tags}
    out["S2_N1"] = n1(ss_pop)
    out["M1"] = {t: 1000.0 * ms[t] / 11.0 for t in tags}
    out["M2"] = n1(ms)
    return out


def _fmt(d: dict[str, float]) -> str:
    return " · ".join(f"{k} {v:,.0f}" for k, v in d.items())


def report(path: Path) -> list[str]:
    r = json.loads(path.read_text(encoding="utf-8"))
    gdp = r["gdp_each_week_of_2100"]
    end = r["raw_end_of_2100"]
    gdp_mean = {c["tag"]: sum(gdp[c["tag"]]) / len(gdp[c["tag"]]) for c in end["countries"] if gdp.get(c["tag"])}
    c = components(end, gdp_mean)
    lines = [f"### {Path(r['scenario']).stem} · seed {r['seed']} · AI {'on' if r['ai'] else 'off'} (end of 2100, week {end['current_week']})", ""]
    lines.append("| country | prestige | GDP week | GDP mean 2100 | GDP week range in 2100 | non-Earth pop | pop-weighted S | milestones |")
    lines.append("|---|---:|---:|---:|---|---:|---:|---:|")
    for t, v in c["raw"].items():
        lo, hi = (min(gdp[t]), max(gdp[t])) if gdp.get(t) else (0.0, 0.0)
        lines.append(f"| {t} | {v['prestige']:,.1f} | {v['gdp_week']:,.0f} | {v['gdp_mean_2100'] or 0:,.0f} | {lo:,.0f}–{hi:,.0f} | "
                     f"{v['non_earth_pop']:,.0f} | {v['pop_weighted_S']:.1f} | {v['milestones']:.0f} |")
    lines.append("")
    for key in ("P_N1", "P_N2", "G1_N1", "G1_N2", "G2_N1", "G2_N2", "S1_N1", "S2_N1", "M1", "M2"):
        if key in c:
            lines.append(f"- {key}: {_fmt(c[key])}")
    if end["record_issues"]:
        lines.append(f"- record issues: {'; '.join(end['record_issues'])}")
    subj = [x["tag"] for x in end["countries"] if x["subject_type"] != 0 or x["subject_of"]]
    lines.append(f"- countries at settlement: {len(end['countries'])}, subjects: {subj or 'none'}")
    lines.append("")
    return lines


def summary_rows(paths: list[Path]) -> list[str]:
    """One line per run: the checks, the bases alive, the GDP leader by one week and by the 2100 mean, milestones."""
    rows = ["| run | 2100 W01 | read pure | reopen same | same after +1y | non-Earth bases with people at end of 2100 / all | countries | "
            "GDP leader week / mean | milestone achievers per id | prestige range | seconds |",
            "|---|---:|---|---|---|---|---:|---|---|---|---:|"]
    for p in paths:
        r = json.loads(p.read_text(encoding="utf-8"))
        end = r["raw_end_of_2100"]
        gdp = r["gdp_each_week_of_2100"]
        week = {c["tag"]: c["gdp_weekly_value_added"] for c in end["countries"]}
        mean = {t: sum(v) / len(v) for t, v in gdp.items() if v}
        start_alive = sum(1 for v in r["start"]["countries"].values() if v["non_earth_pop"] > 0)
        bases_end = sum(1 for x in end["space_regions"] if x["pop"] > 0)
        bases_all = len(end["space_regions"])
        ach = [len(m["achievers"]) for m in end["milestones"]]
        pres = [c["prestige"] for c in end["countries"]]
        cont = all(c["hash_equal"] and c["raw_equal"] for c in r["continued_after_reopen"])
        rows.append(f"| {Path(r['scenario']).stem[9:]} s{r['seed']} AI {'on' if r['ai'] else 'off'} | {r['w01_week']} | "
                    f"{r['read_is_pure']} | {r['reopen_equal']} | {cont} | "
                    f"{bases_end}/{bases_all} (countries with space people at start: {start_alive}) | {len(end['countries'])} | "
                    f"{max(week, key=week.get)} / {max(mean, key=mean.get) if mean else '-'} | {ach} | "
                    f"{min(pres):.0f}–{max(pres):.0f} | {r['wall_seconds']:.0f} |")
    return rows


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--summary":
        print("\n".join(summary_rows([Path(p) for p in argv[1:]])))
        return 0
    print("PROPOSAL EXAMPLES ONLY — not a decided rule; nothing here is used by the game.\n")
    for p in argv:
        print("\n".join(report(Path(p))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
