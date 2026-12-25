"""ETS-M5B-ROUTE-INTAKE-R2: the weekly raw data to keep, from the files of tools/m5b_route_intake_r2_run.py --trace --work.

    python tools/m5b_route_intake_r2_weekly.py DIR --out docs/raw/m5b_route_intake_r2/weekly     (DIR holds <scenario>.<arm>.<ai>.<seed>.npz)

One small file a run (numpy.load): ``hash`` [week] first eight bytes of the state hash; ``people``, ``sol``, ``employed``, ``cash``, ``wages``
[week, settlement] (``cash`` and ``wages`` of the facilities), ``store``, ``needed``, ``used``, ``landed``, ``on_the_way`` [week, settlement in space, ice|propellants|fuel]
(``meta.space`` tells which; ``needed`` and ``used``: power, cooling and life support); 1836: every 4th week. ``labour`` and ``work`` [13 weeks, Earth|space, ...] and the names of
everything in ``meta``. Whole numbers of people; other values rounded to three digits (labour: six)."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np

GOODS = {"ice": 2, "propellants": 3, "fuel": 5}  # places among the stored goods, id 47 onwards


def digits(x: np.ndarray, n: int = 3) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    size = 10.0 ** (n - 1 - np.floor(np.log10(np.maximum(np.abs(x), 1e-12))))
    return (np.round(x * size) / size).astype(np.float32)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("runs", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for f in sorted(a.runs.glob("*.npz")):
        if not re.fullmatch(r"\d+\.\w+\.(on|off)\.\d+", f.stem) or (a.out / f.name).exists():
            continue
        z = np.load(f)
        m = json.loads(str(z["meta"]))
        R, S = {n: i for i, n in enumerate(m["REG"])}, {n: i for i, n in enumerate(m["SUP"])}
        reg, sup, g = z["reg"], z["sup"], list(GOODS.values())
        space = np.flatnonzero(m["space"])  # goods: only the settlements in space
        meta = {k: m[k] for k in ("scenario", "arm", "seed", "ai", "weeks", "window", "commit", "final_hash", "save", "money_start", "money_end", "errors", "regions", "space",
                                  "kinds", "WORK", "LABOUR", "platform")} | {"goods": list(GOODS)}
        np.savez_compressed(a.out / f.name, meta=json.dumps(meta), hash=np.array([int(x[:16], 16) for x in z["hash"]], dtype=np.uint64),
                            people=reg[:, :, R["pop"]].astype(np.int32), sol=digits(reg[:, :, R["sol"]]), employed=reg[:, :, R["employed"]].astype(np.int32),
                            cash=digits(reg[:, :, R["f_cash"]]), wages=digits(reg[:, :, R["f_wages"]]),
                            **{n: digits(sup[:, space][:, :, g, S[k]]) for n, k in (("store", "stock"), ("needed", "need"), ("used", "got"), ("landed", "arrived"), ("on_the_way", "on_the_way"))},
                            labour=digits(z["labour"], 6), work=digits(z["work"]))


if __name__ == "__main__":
    main()
