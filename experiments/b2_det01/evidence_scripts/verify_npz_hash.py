"""B2-DET-01-EVIDENCE-01: recompute the official state hash from an evidence NPZ alone (HASH_CONTRACT.md section 7).

Uses the component order of evidence_collect.components(); the NPZ supplies every array, the scalars and the meta blob.
Prints one line per NPZ: file, recomputed hash, stored hash, equal.

    python -I verify_npz_hash.py <npz> [<npz> ...]
"""
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[2]))

import numpy as np  # noqa: E402

import evidence_collect as EC  # noqa: E402


def main() -> int:
    bad = 0
    for p in sys.argv[1:]:
        z = np.load(p)
        sc = json.loads(bytes(z["__scalars_json__"]).decode())
        mb = bytes(z["__meta_blob_utf8__"])
        st = SimpleNamespace(**{k: z[k] for k in z.files if not k.startswith("__")})
        for k in ("current_week", "era", "rng_state", "escrow_next_cargo_id", "research_frontier_cost_mult",
                  "pop_model_version", "next_country_uid", "next_pop_uid", "next_bldg_uid", "next_region_uid", "geo_static_hash"):
            setattr(st, k, sc[k])
        EC.meta_blob = lambda _st, _mb=mb: _mb if _mb else None
        h = hashlib.sha256()
        for _name, b, _dt, _shp in EC.components(st):
            h.update(b)
        ok = h.hexdigest() == sc["state_hash"]
        bad += not ok
        print(Path(p).parent.parent.name + "/" + Path(p).name, h.hexdigest(), sc["state_hash"], ok)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
