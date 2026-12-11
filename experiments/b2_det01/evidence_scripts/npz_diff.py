"""B2-DET-01-EVIDENCE-01: element-level difference of two evidence NPZ files (same week, e.g. B_cos vs A0).

For each array that differs: shape, number of differing elements, first indices with both values (decimal and hex)
and the ulp distance for float64. Writes JSON.

    python -I npz_diff.py A.npz B.npz out.json
"""
import json
import sys

import numpy as np


def _ulp(a: float, b: float) -> int:
    ia = np.array([a], dtype="<f8").view("<i8")[0]
    ib = np.array([b], dtype="<f8").view("<i8")[0]
    ia = ia if ia >= 0 else -(ia & 0x7FFFFFFFFFFFFFFF)
    ib = ib if ib >= 0 else -(ib & 0x7FFFFFFFFFFFFFFF)
    return int(abs(int(ia) - int(ib)))


def main() -> int:
    A, B, out = np.load(sys.argv[1]), np.load(sys.argv[2]), sys.argv[3]
    res = {"a": sys.argv[1].replace("\\", "/").split("/")[-3:], "b": sys.argv[2].replace("\\", "/").split("/")[-3:], "arrays": {}}
    for k in sorted(set(A.files) | set(B.files)):
        if k not in A.files or k not in B.files:
            res["arrays"][k] = {"only_in": "a" if k in A.files else "b"}
            continue
        x, y = A[k], B[k]
        if x.shape != y.shape:
            res["arrays"][k] = {"shape_a": list(x.shape), "shape_b": list(y.shape)}
            continue
        if x.tobytes() == y.tobytes():
            continue
        if x.dtype.kind == "f":
            neq = ~((x == y) | (np.isnan(x) & np.isnan(y)))
        else:
            neq = x != y
        idx = np.argwhere(neq)
        rows = []
        for i in idx[:20]:
            t = tuple(int(v) for v in i)
            va, vb = x[t], y[t]
            r = {"index": list(t), "a": repr(va.item()), "b": repr(vb.item())}
            if x.dtype == np.float64:
                r.update({"a_hex": float(va).hex(), "b_hex": float(vb).hex(), "ulp": _ulp(float(va), float(vb)),
                          "abs_diff": repr(abs(float(va) - float(vb)))})
            rows.append(r)
        res["arrays"][k] = {"dtype": x.dtype.str, "shape": list(x.shape), "n_differing": int(idx.shape[0]), "first": rows}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    print(json.dumps({k: v.get("n_differing", v) for k, v in res["arrays"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
