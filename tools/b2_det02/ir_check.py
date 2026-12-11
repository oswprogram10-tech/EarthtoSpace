"""B2-DET-02: LLVM IR / machine code check of the B_cos path (no libm, no FMA, no fast-math flags).

For each compiled function: counts of libm cos/sin calls, llvm.cos/sin intrinsics, llvm.fma / llvm.fmuladd,
fast-math flags on floating-point instructions (fast, reassoc, contract, afn, arcp, nnan, ninf, nsz), and
vfmadd / vfmsub / vfnmadd instructions in the assembly. A negative control compiles the same Python bodies
with fastmath=True to show the detector finds the flags (and FMA where the CPU has it).

    python -I tools/b2_det02/ir_check.py --out DIR
"""
from __future__ import annotations

import argparse
import json
import platform
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import os  # noqa: E402
import tempfile  # noqa: E402
import warnings  # noqa: E402

# Inspection of code loaded from Numba's on-disk cache returns nothing useful: compile everything fresh into an
# empty cache directory, and turn the "Inspection disabled for cached code" warning into an error.
os.environ["NUMBA_CACHE_DIR"] = tempfile.mkdtemp(prefix="b2det02_ir_")
warnings.filterwarnings("error", message="Inspection disabled for cached code")

import numba  # noqa: E402
import numpy as np  # noqa: E402
from numba import njit, types  # noqa: E402

from game.core import detmath  # noqa: E402
from game.core.numeric_contract import phase_penalty_b_cos  # noqa: E402
from game.economy.escrow import _phase_penalty_escrow, _phase_penalty_escrow_c  # noqa: E402
from game.economy.market import compute_phase_penalty, compute_phase_penalty_c  # noqa: E402

FP_OPS = re.compile(r"=\s*(fadd|fsub|fmul|fdiv|frem|fneg|fcmp|call)\s+((?:fast|reassoc|contract|afn|arcp|nnan|ninf|nsz)(?:\s+(?:fast|reassoc|contract|afn|arcp|nnan|ninf|nsz))*)\b")


def scan(llvm: str, asm: str) -> dict:
    return {
        "libm_cos_sin_calls": len(re.findall(r"call[^\n]*@(?:cos|sin|cosf|sinf|__cos|__sin|_cos|_sin)\(", llvm)),
        "llvm_cos_sin_intrinsics": len(re.findall(r"@llvm\.(?:cos|sin)\.f(?:32|64)\(", llvm)),
        "llvm_fma_or_fmuladd": len(re.findall(r"@llvm\.(?:fma|fmuladd)\.", llvm)),
        "fast_math_flagged_fp_instructions": len(FP_OPS.findall(llvm)),
        "asm_fma_instructions": len(re.findall(r"\bv?f(?:n)?m(?:add|sub)\d{3}[sp]d\b", asm)),
        "asm_cos_sin_symbol_refs": len(re.findall(r"(?<![\w.$])\$?_?(?:cos|sin)\b(?!\w)", asm)),
        "llvm_bytes": len(llvm), "asm_bytes": len(asm),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    i64, f64 = types.int64, types.float64
    targets = [
        ("detmath._rem_pio2", detmath._rem_pio2, (f64,), "B_cos"),
        ("detmath._k_cos", detmath._k_cos, (f64, f64), "B_cos"),
        ("detmath._k_sin", detmath._k_sin, (f64, f64), "B_cos"),
        ("detmath.det_cos", detmath.det_cos, (f64,), "B_cos"),
        ("detmath.det_cos_array", detmath.det_cos_array, (types.float64[::1],), "B_cos"),
        ("numeric_contract.phase_penalty_b_cos", phase_penalty_b_cos, (i64, i64, i64), "B_cos"),
        ("market.compute_phase_penalty_c", compute_phase_penalty_c, (i64, i64, i64, i64), "dispatch (A0 branch keeps platform cos)"),
        ("escrow._phase_penalty_escrow_c", _phase_penalty_escrow_c, (i64, i64, i64, i64), "dispatch (A0 branch keeps platform cos)"),
        ("market.compute_phase_penalty", compute_phase_penalty, (i64, i64, i64), "A0 (unchanged)"),
        ("escrow._phase_penalty_escrow", _phase_penalty_escrow, (i64, i64, i64), "A0 (unchanged)"),
    ]
    rows = []
    for name, disp, sig, role in targets:
        disp.compile(sig)
        llvm = disp.inspect_llvm(sig)
        asm = disp.inspect_asm(sig)
        stem = name.replace(".", "__")
        (a.out / f"{stem}.ll").write_text(llvm, encoding="utf-8")
        (a.out / f"{stem}.s").write_text(asm, encoding="utf-8")
        flags = disp.targetoptions
        rows.append({"function": name, "role": role, "signature": str(sig), "fastmath_option": flags.get("fastmath", False), **scan(llvm, asm)})
    # negative control: same bodies, fastmath=True (top level only; detector must see flags / FMA)
    ctl_rows = []
    for name, py, sig in [("control.k_cos_fastmath", detmath._k_cos.py_func, (f64, f64)),
                          ("control.k_sin_fastmath", detmath._k_sin.py_func, (f64, f64))]:
        d = njit(fastmath=True)(py)
        d.compile(sig)
        llvm, asm = d.inspect_llvm(sig), d.inspect_asm(sig)
        (a.out / f"{name.replace('.', '__')}.ll").write_text(llvm, encoding="utf-8")
        (a.out / f"{name.replace('.', '__')}.s").write_text(asm, encoding="utf-8")
        ctl_rows.append({"function": name, "role": "negative control", "signature": str(sig), "fastmath_option": True, **scan(llvm, asm)})
    # host kernels: the real stage-4 market and stage-1 escrow kernels into which the B_cos path is inlined,
    # compiled by running two weeks of a DETERMINISTIC_B_COS 2035 game
    from game.core.engine import SimulationCore
    from game.core.numeric_contract import NUMERIC_CONTRACT_DET_B_COS
    import game.economy.escrow as E
    import game.economy.market as M
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=42, numeric_contract=NUMERIC_CONTRACT_DET_B_COS)
    for _ in range(2):
        core.step_week()
    host_rows = []
    for mname, disp in (("market.stage4_clear_markets_and_trade_kernel", M.stage4_clear_markets_and_trade_kernel),
                        ("escrow._stage1_advance_multihop_and_mark_c", E._stage1_advance_multihop_and_mark_c)):
        for sig in disp.signatures:
            llvm, asm = disp.inspect_llvm(sig), disp.inspect_asm(sig)
            host_rows.append({"function": mname, "role": "host kernel (B_cos inlined; A0 branch keeps platform cos)",
                              "signature": "<%d args>" % len(sig), "fastmath_option": disp.targetoptions.get("fastmath", False),
                              "det_cos_inlined_or_called": "detmath7det_cos" in llvm or "_k_cos" in llvm, **scan(llvm, asm)})
    import llvmlite.binding as llb
    env = {"numba_cache_dir": "<fresh temp dir>", "numba": numba.__version__, "numpy": np.__version__, "python": sys.version.split()[0], "platform": platform.platform(),
           "machine": platform.machine(), "llvm_host_cpu": llb.get_host_cpu_name(),
           "llvm_cpu_features_has_fma": "+fma" in llb.get_host_cpu_features().flatten()}
    verdict = {
        "b_cos_no_libm": all(r["libm_cos_sin_calls"] == 0 and r["llvm_cos_sin_intrinsics"] == 0 and r["asm_cos_sin_symbol_refs"] == 0
                             for r in rows if r["role"] == "B_cos"),
        "b_cos_no_fma": all(r["llvm_fma_or_fmuladd"] == 0 and r["asm_fma_instructions"] == 0 for r in rows if r["role"] == "B_cos"),
        "all_targets_no_fast_math_flags": all(r["fast_math_flagged_fp_instructions"] == 0 for r in rows),
        "all_targets_fastmath_false": all(not r["fastmath_option"] for r in rows),
        "host_kernels_no_fma_no_fast_math": all(r["llvm_fma_or_fmuladd"] == 0 and r["asm_fma_instructions"] == 0
                                                and r["fast_math_flagged_fp_instructions"] == 0 and not r["fastmath_option"] for r in host_rows),
        "host_kernels_contain_b_cos": all(r["det_cos_inlined_or_called"] for r in host_rows),
        "control_detects_fast_math": all(r["fast_math_flagged_fp_instructions"] > 0 for r in ctl_rows),
        "control_fma_seen": any(r["asm_fma_instructions"] > 0 or r["llvm_fma_or_fmuladd"] > 0 for r in ctl_rows),
    }
    res = {"environment": env, "targets": rows, "host_kernels": host_rows, "negative_control": ctl_rows, "verdict": verdict}
    (a.out / "ir_check.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(verdict, indent=1))
    for r in rows + host_rows + ctl_rows:
        print(r["function"], {k: r[k] for k in ("libm_cos_sin_calls", "llvm_cos_sin_intrinsics", "llvm_fma_or_fmuladd",
                                                "fast_math_flagged_fp_instructions", "asm_fma_instructions")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
