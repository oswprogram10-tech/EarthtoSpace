"""B2-FIX-03 section 8: weekly hash trace of one headless condition on a given code tree.

NOT Codex's hash_trace_portable.py (that script was not available to this run); it records the fields the
B2-FIX-03 instruction lists, so a trace from another machine can be compared week by week:

- per week: official state hash (SimState.compute_state_hash, full SHA-256), semantic hash
  (game.core.semantic_hash.compute_semantic_hash), a fingerprint of every SimState field (SHA-256 of dtype,
  shape and little-endian bytes for arrays; of canonical JSON for other values), the AI command list SHA-256
  (game.core.commands.hash_command_log over the commands evaluate_all_ai_countries returned that week, the same
  call tools/run_headless.py makes), a running SHA-256 over those, and the number of commands / rejections;
- once: Python, OS, CPU, NumPy / Numba / llvmlite / msgpack / zstandard versions, NUMBA_* settings, the tree's
  git SHA, whether its tracked files are clean, and a SHA-256 over its game/ and data/ sources.

The run loop is the one of tools/run_headless.py (load_scenario(seed), AI over every country when --ai, then
step_week); nothing is changed in the simulation, its hashes or its floats.

    python tools/b2_fix03/hash_trace.py --repo D:/e2s-fix03-trace --scenario data/scenario_2035.json --seed 777 \
        --weeks 400 --out trace.jsonl
    python tools/b2_fix03/hash_trace.py --compare a.jsonl b.jsonl
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as e:  # pragma: no cover - reported, not fatal
        return f"<git failed: {e}>"


def _tree_digest(repo: Path) -> str:
    h = hashlib.sha256()
    for top in ("game", "data"):
        for p in sorted((repo / top).rglob("*")):
            if p.is_file() and p.suffix in (".py", ".json") and "__pycache__" not in p.parts:
                h.update(str(p.relative_to(repo)).replace("\\", "/").encode())
                h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def environment(repo: Path) -> dict:
    import numpy

    out = {
        "python": sys.version, "implementation": platform.python_implementation(),
        "platform": platform.platform(), "machine": platform.machine(), "processor": platform.processor(),
        "numpy": numpy.__version__, "byteorder": sys.byteorder,
        "numba_env": {k: v for k, v in sorted(os.environ.items()) if k.startswith("NUMBA_")},
        "repo": str(repo), "git_head": _git(repo, "rev-parse", "HEAD"),
        "git_tracked_clean": _git(repo, "status", "--porcelain", "--untracked-files=no") == "",
        "source_digest_game_data": _tree_digest(repo),
    }
    for mod in ("numba", "llvmlite", "msgpack", "zstandard", "PySide6"):
        try:
            out[mod] = __import__(mod).__version__
        except Exception as e:  # noqa: BLE001
            out[mod] = f"<{type(e).__name__}>"
    try:
        import numba

        out["numba_threading_layer_config"] = numba.config.THREADING_LAYER
        out["numba_num_threads"] = numba.config.NUMBA_NUM_THREADS
        out["numba_cpu_name"] = numba.config.CPU_NAME or ""
    except Exception:  # noqa: BLE001
        pass
    return out


def _canon(v, np):
    """JSON-safe canonical form: dicts become key-sorted [repr(key), value] lists (keys may be tuples), arrays
    and NumPy scalars become (dtype, shape, hex of little-endian bytes)."""
    if isinstance(v, dict):
        return [["dict"]] + sorted(([repr(k), _canon(x, np)] for k, x in v.items()), key=lambda kv: kv[0])
    if isinstance(v, (list, tuple)):
        return [_canon(x, np) for x in v]
    if isinstance(v, (set, frozenset)):
        return [["set"]] + sorted((_canon(x, np) for x in v), key=repr)
    if isinstance(v, (np.ndarray, np.generic)):
        a = np.ascontiguousarray(v)
        return ["nd", a.dtype.newbyteorder("<").str, list(a.shape), a.astype(a.dtype.newbyteorder("<")).tobytes().hex()]
    if isinstance(v, float):
        return ["f", v.hex()]
    if v is None or isinstance(v, (bool, int, str)):
        return v
    return ["repr", type(v).__name__, repr(v)]


def _fingerprint(value, np) -> str:
    h = hashlib.sha256()
    if isinstance(value, np.ndarray):
        a = np.ascontiguousarray(value)
        if a.dtype.byteorder == ">":
            a = a.byteswap().view(a.dtype.newbyteorder("<"))
        h.update(str(a.dtype.str).encode())
        h.update(repr(a.shape).encode())
        h.update(a.tobytes())
    else:
        h.update(json.dumps(_canon(value, np), separators=(",", ":")).encode("utf-8"))
    return h.hexdigest()[:16]


def trace(repo: Path, scenario: str, seed: int, weeks: int, ai: bool, out: Path, label: str) -> dict:
    sys.path.insert(0, str(repo))
    import numpy as np

    import game.core  # noqa: F401
    assert Path(game.core.__file__).resolve().is_relative_to(repo.resolve()), game.core.__file__
    from game.ai import evaluate_all_ai_countries
    from game.core.commands import hash_command_log
    from game.core.engine import SimulationCore
    from game.core.semantic_hash import compute_semantic_hash

    env = environment(repo)
    core = SimulationCore.load_scenario(str(repo / scenario), seed=seed)
    st = core.state
    names = [f.name for f in dataclasses.fields(st)]
    cum = hashlib.sha256()
    n_cmd_total = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        head = {"kind": "header", "label": label, "scenario": scenario, "seed": seed, "weeks": weeks, "ai": ai,
                "env": env, "fields": names,
                "week0": {"official": st.compute_state_hash(), "semantic": compute_semantic_hash(st),
                          "fields": [_fingerprint(getattr(st, n), np) for n in names]}}
        f.write(json.dumps(head, sort_keys=True) + "\n")
        for _ in range(weeks):
            cmds = []
            if ai:
                cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(int(st.country_id.shape[0]))))
                core.enqueue_commands(cmds)
            cmd_sha = hash_command_log(cmds)
            cum.update(bytes.fromhex(cmd_sha))
            n_cmd_total += len(cmds)
            core.step_week()
            rec = {"kind": "week", "week": int(st.current_week), "official": st.compute_state_hash(),
                   "semantic": compute_semantic_hash(st), "ai_commands": len(cmds), "ai_cmd_sha": cmd_sha,
                   "ai_cmd_cum_sha": cum.hexdigest(), "rejections": len(core.last_command_rejections),
                   "fields": [_fingerprint(getattr(st, n), np) for n in names]}
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    return {"label": label, "final_week": int(st.current_week), "official": st.compute_state_hash(),
            "semantic": compute_semantic_hash(st), "ai_commands_total": n_cmd_total,
            "ai_cmd_cum_sha": cum.hexdigest(), "git_head": env["git_head"], "clean": env["git_tracked_clean"]}


def _load(p: Path) -> tuple[dict, list[dict]]:
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return rows[0], rows[1:]


def compare(a: Path, b: Path) -> int:
    ha, wa = _load(a)
    hb, wb = _load(b)
    print(f"A {a.name}: {ha['env']['platform']} python {ha['env']['python'].split()[0]} numpy {ha['env']['numpy']} "
          f"numba {ha['env'].get('numba')} head {ha['env']['git_head'][:12]}")
    print(f"B {b.name}: {hb['env']['platform']} python {hb['env']['python'].split()[0]} numpy {hb['env']['numpy']} "
          f"numba {hb['env'].get('numba')} head {hb['env']['git_head'][:12]}")
    if ha["fields"] != hb["fields"]:
        print("field lists differ; comparing official / semantic / command hashes only")
    for x, y in [(ha["week0"], hb["week0"])] + list(zip(wa, wb)):
        wk = x.get("week", 0)
        bad = [k for k in ("official", "semantic", "ai_cmd_sha", "ai_cmd_cum_sha") if k in x and x[k] != y.get(k)]
        if bad:
            fields = [n for n, p, q in zip(ha["fields"], x["fields"], y["fields"]) if p != q] if ha["fields"] == hb["fields"] else []
            print(f"FIRST DIFFERENCE week {wk}: {bad}; fields differing: {fields}")
            return 1
    print(f"identical for {len(wa)} weeks (official, semantic, every field, AI commands)" if len(wa) == len(wb)
          else f"identical for the {min(len(wa), len(wb))} common weeks; lengths {len(wa)} / {len(wb)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", type=Path)
    ap.add_argument("--scenario")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--weeks", type=int, default=120)
    ap.add_argument("--ai", action="store_true")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--label", default="")
    ap.add_argument("--compare", nargs=2, type=Path)
    args = ap.parse_args(argv)
    if args.compare:
        return compare(*args.compare)
    res = trace(args.repo.resolve(), args.scenario, args.seed, args.weeks, args.ai, args.out, args.label)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
