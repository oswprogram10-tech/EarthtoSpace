"""B2-FIX-04 B203-HASH01: isolated probe of the cosine the product's compiled route-cost path actually uses.

Runs in its own process against a given tree (normally the clean 519e4e4 worktree) without changing it. Set
NUMBA_CACHE_DIR to an empty temporary folder so the probe neither reads nor writes the tree's Numba cache.

For each (current_week, window_offset, synodic_weeks) of a route-operands.json edge that differs between two
captures, it records, as float.hex():
- the angle 2*pi*(week - offset)/synodic computed the product's way (Python float and inside Numba);
- cos(angle) from math.cos (the C runtime), np.cos on a scalar and on an array (NumPy's own loops), a freshly
  compiled Numba function (np.cos and math.cos), and the product's compute_phase_penalty: its compiled
  dispatcher, its pure-Python body, and a fresh Numba kernel that calls it inside a loop like
  market.py's route-cost loop does;
- the correctly rounded cosine (Decimal, 60 digits) and the ULP distance of each value from it;
- the symbol the compiled compute_phase_penalty calls for cos (from its LLVM IR and assembly);
- which phase reproduces, bit for bit, the captured route_transport_cost of each route through the edge.

    set NUMBA_CACHE_DIR=<empty temp dir>
    python -I tools/b2_fix04/trig_probe.py --repo D:/e2s-fix03-trace --capture D:/audit03/win-2035-off-777-103 \
        --edges 16 --out probe.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import struct
import sys
from decimal import Decimal, getcontext
from pathlib import Path

PI_60 = Decimal("3.14159265358979323846264338327950288419716939937510582097494459")


def exact_cos(x: float) -> Decimal:
    """cos of the exact binary value of x, 60 significant digits (argument reduced with 60-digit pi)."""
    getcontext().prec = 80
    d = Decimal(x)  # exact
    two_pi = 2 * PI_60
    d = d - two_pi * (d / two_pi).to_integral_value(rounding="ROUND_FLOOR")
    term, total, k = Decimal(1), Decimal(1), 0
    while True:
        k += 2
        term = -term * d * d / (k * (k - 1))
        total += term
        if abs(term) < Decimal("1e-75"):
            return total


def nearest_double(d: Decimal) -> float:
    f = float(d)  # correctly rounded conversion from the decimal string
    return f


def bits(x: float) -> int:
    return struct.unpack("<q", struct.pack("<d", x))[0]


def ulp(a: float, b: float) -> int:
    return bits(a) - bits(b)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", type=Path, required=True)
    ap.add_argument("--capture", type=Path, required=True, help="capture folder with route-operands.json")
    ap.add_argument("--edges", type=int, nargs="+", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    sys.path.insert(0, str(repo))
    import numba
    import numpy as np
    from numba import njit

    import game.core  # noqa: F401  (519e4e4 needs game.core first: import order)
    import game.economy.market as mk
    assert Path(mk.__file__).resolve().is_relative_to(repo), mk.__file__
    from game.economy.market import compute_effective_surcharge, compute_phase_penalty

    stages = json.loads((args.capture / "stages.json").read_text(encoding="utf-8"))
    week = int(stages["visible_week"]) - 1  # current_week during the tick
    ops = json.loads((args.capture / "route-operands.json").read_text(encoding="utf-8"))

    @njit(cache=False)
    def nb_np_cos(x):
        return np.cos(x)

    @njit(cache=False)
    def nb_math_cos(x):
        return math.cos(x)

    @njit(cache=False)
    def nb_angle(w, off, syn):
        return 2.0 * np.pi * float(w - off) / float(syn)

    @njit(cache=False)
    def nb_phase_in_loop(w, offs, syns):
        out = np.empty(offs.shape[0])
        for i in range(offs.shape[0]):
            out[i] = compute_phase_penalty(w, int(offs[i]), int(syns[i]))
        return out

    compute_phase_penalty(0, 0, 2)  # compile the (int64, int64, int64) signature the product uses
    ir = compute_phase_penalty.inspect_llvm()
    asm = compute_phase_penalty.inspect_asm()
    sig_ir = next(iter(ir.values()))
    sig_asm = next(iter(asm.values()))
    ir_calls = sorted(set(re.findall(r"call [^@]*@([A-Za-z0-9_.$]+)\(", sig_ir)))
    asm_calls = sorted(set(re.findall(r"\b(?:call|jmp)[a-z]*\s+[*]?(?:qword ptr \[rip \+ )?([A-Za-z_.$@?][A-Za-z0-9_.$@?]*)", sig_asm)))

    # Where the "cos" symbol the compiled code calls is resolved (Windows: which C runtime DLL exports it).
    import ctypes
    import llvmlite.binding as llb
    sym = {"llvmlite_address_of_cos": llb.address_of_symbol("cos")}
    if sys.platform == "win32":
        for dll in ("ucrtbase", "msvcrt", "api-ms-win-crt-math-l1-1-0"):
            try:
                sym[f"{dll}.cos"] = ctypes.cast(getattr(ctypes.CDLL(dll), "cos"), ctypes.c_void_p).value
            except OSError as exc:
                sym[f"{dll}.cos"] = f"unavailable: {exc.__class__.__name__}"
        sym["resolves_to"] = [k for k, v in sym.items() if k != "llvmlite_address_of_cos" and v == sym["llvmlite_address_of_cos"]]
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetModuleHandleExW.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.HMODULE)]
        k32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]

        def module_of(addr):
            h = wintypes.HMODULE()
            if not k32.GetModuleHandleExW(0x4 | 0x2, ctypes.c_void_p(addr), ctypes.byref(h)):  # FROM_ADDRESS|UNCHANGED_REFCOUNT
                return None
            buf = ctypes.create_unicode_buffer(1024)
            k32.GetModuleFileNameW(h, buf, 1024)
            return Path(buf.value).name  # file name only: no local paths in the evidence

        for k in [k for k, v in sym.items() if isinstance(v, int)]:
            sym[f"{k}.module"] = module_of(sym[k])
        # Follow jump thunks from the linked 'cos': E9 rel32 (incremental-link thunk) and FF 25 disp32
        # (jmp qword ptr [rip+disp32], an import-table entry), up to 6 hops.
        addr, chain = sym["llvmlite_address_of_cos"], []
        for _ in range(6):
            head = ctypes.string_at(addr, 8)
            chain.append({"address": addr, "module": module_of(addr), "first_bytes": head.hex()})
            if head[0] == 0xE9:
                addr = addr + 5 + int.from_bytes(head[1:5], "little", signed=True)
            elif head[:2] == b"\xff\x25":
                addr = ctypes.c_void_p.from_address(addr + 6 + int.from_bytes(head[2:6], "little", signed=True)).value
            else:
                break
        sym["linked_cos_jump_chain"] = chain
        sym["linked_cos_final_address"] = addr
        sym["linked_cos_final_module"] = module_of(addr)
        sym["linked_cos_final_is_ucrtbase_cos"] = addr == sym.get("ucrtbase.cos")

    result = {"repo": str(repo), "cos_symbol": sym, "capture": str(args.capture), "current_week": week,
              "numba": numba.__version__, "numpy": np.__version__, "python": sys.version,
              "compute_phase_penalty_ir_calls": ir_calls, "compute_phase_penalty_asm_calls": asm_calls,
              "ir_cos_lines": [l.strip() for l in sig_ir.splitlines() if "cos" in l][:10],
              "asm_cos_lines": [l.strip() for l in sig_asm.splitlines() if "cos" in l.lower()][:10],
              "edges": []}
    for e in args.edges:
        part = route = None
        for r in ops:
            for p in r.get("parts", r.get("edges", [])):
                if p["edge"] == e:
                    part, route = p, r
                    break
            if part:
                break
        off, syn = int(part.get("offset", part.get("window_offset"))), int(part.get("synodic", part.get("synodic_weeks")))
        ang_py = 2.0 * math.pi * float(week - off) / float(syn)
        ang_nb = float(nb_angle(week, off, syn))
        ex = exact_cos(ang_py)
        cr = nearest_double(ex)
        import ctypes
        llvm_cos = ctypes.CFUNCTYPE(ctypes.c_double, ctypes.c_double)(llb.address_of_symbol("cos"))
        cands = {
            "the 'cos' symbol compiled code links to (called directly)": float(llvm_cos(ang_py)),
            "math.cos (C runtime)": math.cos(ang_py),
            "np.cos scalar": float(np.cos(np.float64(ang_py))),
            "np.cos array[1]": float(np.cos(np.array([ang_py]))[0]),
            "np.cos array[16] (SIMD path)": float(np.cos(np.full(16, ang_py))[0]),
            "numba njit np.cos": float(nb_np_cos(ang_py)),
            "numba njit math.cos": float(nb_math_cos(ang_py)),
        }
        phases = {
            "product compute_phase_penalty (compiled dispatcher)": float(compute_phase_penalty(week, off, syn)),
            "product compute_phase_penalty.py_func (Python, np.cos)": float(compute_phase_penalty.py_func(week, off, syn)),
            "fresh njit loop calling compute_phase_penalty": float(nb_phase_in_loop(week, np.array([off]), np.array([syn]))[0]),
        }
        for k, c in list(cands.items()):
            phases[f"0.5*(1-cos) with {k}"] = 0.5 * (1.0 - c)
        # which phase reproduces the captured route cost bit for bit (other hops' costs as captured, in order)
        repro = []
        for r in ops:
            ps = r.get("parts", r.get("edges", []))
            if not any(p["edge"] == e for p in ps):
                continue
            want = float.fromhex(r["cost_hex"])
            ok = {}
            for name, ph in phases.items():
                t = 0.0
                for p in ps:
                    if p["edge"] == e:
                        prop = float(p.get("propellant_price", p.get("prop_price")))
                        t += float(compute_effective_surcharge(float(p["delta_v"]), prop, 0.05, 1.0, ph)) * float(p["latitude_multiplier"])
                    else:
                        t += float(p["cost"])
                ok[name] = t.hex() == want.hex()
            repro.append({"route_id": r.get("route_id", r.get("id")), "captured_cost_hex": want.hex(), "reproduced_by": ok})
        result["edges"].append({
            "edge": e, "offset": off, "synodic": syn, "angle_python_hex": ang_py.hex(), "angle_numba_hex": ang_nb.hex(),
            "angle_captured_hex": part.get("angle_hex", float(part["angle"]).hex()),
            "cos_exact_60_digits": str(ex)[:64], "cos_correctly_rounded_hex": cr.hex(),
            "cos": {k: {"hex": v.hex(), "repr": repr(v), "ulp_from_correctly_rounded": ulp(v, cr)} for k, v in cands.items()},
            "phase": {k: {"hex": v.hex(), "repr": repr(v)} for k, v in phases.items()},
            "captured_phase_hex": part.get("phase_hex"),
            "route_cost_reproduction": repro,
        })
    args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    for x in result["edges"]:
        print(f"edge {x['edge']}: angle {x['angle_python_hex']} correctly rounded cos {x['cos_correctly_rounded_hex']}")
        for k, v in x["cos"].items():
            print(f"   {k:32s} {v['hex']}  ulp {v['ulp_from_correctly_rounded']:+d}")
        for k, v in x["phase"].items():
            print(f"   phase {k:60s} {v['hex']}")
        for r in x["route_cost_reproduction"][:2]:
            print(f"   route {r['route_id']}: reproduced by {[k for k, v in r['reproduced_by'].items() if v]}")
    print("cos calls in compute_phase_penalty IR:", result["compute_phase_penalty_ir_calls"])
    print("asm calls:", result["compute_phase_penalty_asm_calls"], "asm cos lines:", result["asm_cos_lines"])
    print("cos symbol:", result["cos_symbol"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
