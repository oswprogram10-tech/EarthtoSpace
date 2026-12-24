"""Tables over a folder of tools/m5b_supply_runs.py files named TAG-RULES-AI-SEED-JITTER.npz. Reads only.

    .venv\\Scripts\\python tools/m5b_supply_report.py FOLDER --tag long --weeks 3380 9000 [--csv runs.csv]

For each number of weeks and each condition: bases that fell (more than half of over 1,000 people lost within 26 weeks) by group, people in
space, bases with less than half their first people at the end, power really short and shown, mines and reactors, and the paired difference to condition 0 in the same games.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from m5b_supply_runs import collapses  # noqa: E402

GROUPS = {"mars_arcadia": "mars_ceres_psyche", "asteroid_ceres": "mars_ceres_psyche", "asteroid_psyche": "mars_ceres_psyche", "luna_shackleton": "moon",
          "luna_tranquillitatis": "moon", "earth_leo_hub": "orbit", "earth_geo_station": "orbit", "neo_bennu": "bennu"}
ORDER = ("0", "P", "MINE,OXYGEN", "P,MINE,OXYGEN", "P,MINE", "P,OXYGEN", "DEMAND", "CASH", "DEMAND,MINE,OXYGEN")


NOT_RUN = "NOT_RUN"  # the state of the game was never hashed at that week


def _whole_hash(value) -> str:
    """A state hash as ``SimState.compute_state_hash`` writes it: 64 lower-case hexadecimal signs."""
    text = str(value)
    if not re.fullmatch(r"[0-9a-f]{64}", text):
        raise ValueError(f"no state hash: {text[:80]!r}")
    return text


def hashes_at(z, weeks: int) -> tuple[str, str]:
    """(hash, bare hash) of the game after ``weeks`` weeks, 16 signs each. A file holds the hashes of its last week; those of an earlier
    week only if they were written down when it was played (``hash_weeks`` with ``hashes`` and ``bare_hashes``, row by row). A game cut
    short in a table never gets the hash of its end: it is NOT_RUN. A file whose marks are not whole weeks that were played, or not whole
    hashes, is an error: nothing is rounded, guessed or passed on."""
    end = len(z["people"])
    known = {end: (_whole_hash(z["hash"]), _whole_hash(z["bare_hash"]))}
    there = [k for k in ("hash_weeks", "hashes", "bare_hashes") if k in z.files]
    if there:
        if len(there) != 3:
            raise ValueError(f"only {', '.join(there)} of hash_weeks, hashes and bare_hashes")
        at, full, bare = (z[k] for k in there)
        if at.dtype.kind not in "iu" or not at.ndim == full.ndim == bare.ndim == 1:
            raise ValueError(f"hash_weeks must be a list of whole weeks, not {at.dtype} {at.shape}")
        at = [int(w) for w in at]
        if not len(at) == len(set(at)) == len(full) == len(bare):
            raise ValueError("hash_weeks, hashes and bare_hashes do not belong together")
        for w, h, b in zip(at, full, bare):
            if not 1 <= w <= end:
                raise ValueError(f"a hash for week {w} of a game of {end} weeks")
            pair = _whole_hash(h), _whole_hash(b)
            if known.setdefault(w, pair) != pair:
                raise ValueError(f"two different hashes for week {w}")
    full, bare = known.get(weeks, (NOT_RUN, NOT_RUN))
    return full[:16], bare[:16]


def one(path: Path, weeks: int) -> dict:
    z = np.load(path)
    tag, rules, ai, seed, jitter = path.stem.split("-")
    names, people = [str(x) for x in z["space"]], z["people"][:weeks]
    full, bare = hashes_at(z, len(people))
    row = {"tag": tag, "rules": rules, "ai": ai, "seed": int(seed), "jitter": int(jitter), "weeks": len(people), "hash": full, "bare_hash": bare}
    fell = [(names[r], w) for r, w in collapses(people)]
    by = Counter(GROUPS[n] for n, _w in fell)
    row |= {f"fell_{g}": by[g] for g in ("mars_ceres_psyche", "moon", "orbit", "bennu")}
    row["fell_without_bennu"] = len(fell) - by["bennu"]
    row["first_fall_without_bennu"] = min((w for n, w in fell if n != "neo_bennu"), default=len(people))
    start = np.where(people[0] > 0, people[0], people.max(0))  # a base that began empty is held against its best week
    row["bases_under_half_of_start"] = int(((start > 0) & (people[-1] < 0.5 * start)).sum())
    row["people_end"] = float(people[-1].sum())
    row["bases_over_1000"] = int((people[-1] > 1000).sum())
    lived = people > 0
    need, made, shown = z["need"][:weeks].sum(2) + z["residents"][:weeks], z["made"][:weeks], z["shown"][:weeks]
    short = np.maximum(0.0, need - made) / np.maximum(need, 1e-9) > 0.05
    row["power_short"], row["power_shown_short"] = int(short[lived].sum()), int((shown[:, :, 2] > 0.05)[lived].sum())
    row["power_hidden"] = int((short & ~(shown[:, :, 2] > 0.05))[lived].sum())
    row["shown_need_off_mw"] = float(np.abs(shown[:, :, 1] - need)[lived].max())
    lv, f = z["levels"][:weeks], [str(x).split(".")[-1] for x in z["facilities"]]
    moon = [names.index(n) for n in ("luna_shackleton", "luna_tranquillitatis")]
    row["moon_reactor_levels"] = float(lv[-1, moon, f.index("space_reactor")].sum())
    row["moon_mine_levels"] = float(lv[-1, moon, f.index("space_isru_plant")].sum())
    row["mine_highest"] = float(lv[:, :, f.index("space_isru_plant")].max())
    row["life_support_highest"] = float(lv[:, :, f.index("life_support_plant")].max())
    row["moon_mine_efficiency"] = float(np.nanmean(z["efficiency"][:weeks][-1000:, moon]))
    row["ice_dug"] = float(z["ice_made"][:weeks].mean())
    if "table" in z.files:
        row["cargo_table_full_weeks"] = int((z["table"][:weeks] >= int(z["table_rows"])).sum())
    row["treasury_end"] = float(z["treasury"][:weeks][-1])
    row["ms_a_week"] = float(z["ms"][20:weeks].mean())
    return row


def kinds(paths: list[Path], weeks: int) -> dict:
    """Electricity of the bases with people, MW: what each kind of user needs, what is made, what the row tells the AI, and how often it is wrong."""
    mean, count, off = [], np.zeros(4, dtype=int), 0.0
    for p in paths:
        z = np.load(p)
        lived, need, res = z["people"][:weeks] > 0, z["need"][:weeks], z["residents"][:weeks]
        made, shown, total = z["made"][:weeks], z["shown"][:weeks], need.sum(2) + res
        short, seen = (np.maximum(0.0, total - made) / np.maximum(total, 1e-9) > 0.05) & lived, (shown[:, :, 2] > 0.05) & lived
        mean.append([x[lived].mean() for x in (need[:, :, 2], need[:, :, 1], need[:, :, 0], res, total, made, shown[:, :, 1])])
        count += [short.sum(), seen.sum(), (short & ~seen).sum(), (seen & ~short).sum()]
        off = max(off, float(np.abs(shown[:, :, 1] - total)[lived].max()))
    names = ("industry", "life_support_and_base", "radiators", "residents", "all_need", "made", "row_shown_to_ai")
    return dict(zip(names, np.mean(mean, axis=0).astype(float).round(1).tolist())) | dict(zip(("short", "seen", "missed", "false_alarm"), count.tolist())) | {"row_off_by_at_most": round(off, 4)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--tag", default="long")
    ap.add_argument("--ai", nargs="*", help="only these (all, off, a country code)")
    ap.add_argument("--weeks", type=int, nargs="+", default=[3380])
    ap.add_argument("--csv", type=Path)
    ap.add_argument("--bases", action="store_true", help="only people and falls base by base")
    ap.add_argument("--kinds", action="store_true", help="only the electricity by kind of user against the row the AI reads")
    a = ap.parse_args()
    rows: list[dict] = []
    if a.bases:
        for weeks in a.weeks:
            print(f"== {a.tag}, {weeks} weeks: people at the end, average a game (times the base fell, all games)")
            for c in ORDER:
                paths = [p for p in sorted(a.folder.glob(f"{a.tag}-{c}-*.npz")) if not a.ai or p.stem.split("-")[2] in a.ai]
                if paths:
                    people = [np.load(p)["people"][:weeks] for p in paths]
                    fell = Counter(r for x in people for r, _w in collapses(x))
                    names = np.load(paths[0])["space"]
                    print(f"{c} ({len(paths)}): " + ", ".join(f"{n} {np.mean([x[-1, i] for x in people]):,.0f} ({fell[i]})" for i, n in enumerate(names)))
        return 0
    if a.kinds:
        for c in ORDER:
            paths = [p for p in sorted(a.folder.glob(f"{a.tag}-{c}-*.npz")) if not a.ai or p.stem.split("-")[2] in a.ai]
            if paths:
                print(c, len(paths), "games:", kinds(paths, a.weeks[0]))
        return 0
    for weeks in a.weeks:
        now = []
        for p in sorted(a.folder.glob(f"{a.tag}-*.npz")):
            if a.ai and p.stem.split("-")[2] not in a.ai:
                continue
            r = one(p, weeks)
            if r["weeks"] == weeks:
                now.append(r)
        rows += now
        by = {c: {(r["ai"], r["seed"], r["jitter"]): r for r in now if r["rules"] == c} for c in ORDER}
        by = {c: v for c, v in by.items() if v}
        print(f"\n== {a.tag}, {weeks} weeks; averages a game, bases that fell are sums".ljust(76) + "".join(c.rjust(20) for c in by))
        print("games".ljust(34) + "".join(str(len(v)).rjust(20) for v in by.values()))
        for k in now[0]:
            if k in ("tag", "rules", "ai", "seed", "jitter", "weeks", "hash", "bare_hash"):
                continue
            total = k.startswith("fell_") or k == "bases_under_half_of_start"
            print(k.ljust(34) + "".join((f"{sum(r[k] for r in v.values())}" if total else f"{np.mean([r[k] for r in v.values()]):,.2f}").rjust(20) for v in by.values()))
        for k in ("people_end", "fell_without_bennu", "fell_mars_ceres_psyche"):
            line = []
            for c, v in list(by.items())[1:]:
                d = np.array([v[g][k] - by["0"][g][k] for g in v if g in by["0"]], dtype=float)
                line.append(f"{c}: {d.mean():+,.2f} +- {d.std(ddof=1) / len(d) ** .5:,.2f}" if len(d) > 1 else c)
            print(f"paired to 0, {k}: " + " | ".join(line))
    if a.csv and rows:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, rows[0], lineterminator="\n")
            w.writeheader()
            w.writerows({k: f"{v:.6g}" if isinstance(v, float) else v for k, v in r.items()} for r in rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
