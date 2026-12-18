"""ETS-M421BC-FIX reproduction: which code opens which save, and are OFF saves byte-identical to the base?

Run the same tool against two checkouts with --code-root (the game package is imported from there):

  saves  --out DIR   write, with that code: OFF saves of 1836 / 1957 / 2035 (all-AI, seed 1000, 10 weeks) and, when
                     the code has the experimental runtime, an experimental PRU save (synthetic profile + synthetic
                     fixture, A11 bill approved) and the first candidate's format-6 file with a political block
  probe  --dir DIR   try to open every *.sav of DIR with that code's default loader (an OFF session) and, when the
                     code has it, with an opted-in 1836 context; print which open and which are refused, and why

    python tools/m421bc_fix_check.py --code-root <candidate> saves --out <tmp>\\new
    python tools/m421bc_fix_check.py --code-root <base main>  saves --out <tmp>\\base
    python tools/m421bc_fix_check.py --code-root <base main>  probe --dir <tmp>\\new     (old loader vs new files)
    python tools/m421bc_fix_check.py --code-root <candidate> probe --dir <tmp>\\new

The manifest (manifest.json) lists SHA-256 per file: OFF files must be identical between the two code roots.
Only temporary folders are written; no player save is read or written.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path


def _import(code_root: Path):
    sys.path.insert(0, str(code_root))
    import os

    for k in ("ETS_POL21_EXPERIMENT", "ETS_POL21_PROFILE"):  # OFF unless this tool switches it on explicitly
        os.environ.pop(k, None)

    os.chdir(code_root)  # scenario paths are relative to the checkout
    import game
    from game.core.engine import SimulationCore
    from game.core import persistence

    if Path(game.__file__).resolve().parents[1] != code_root:
        raise SystemExit(f"game package imported from {game.__file__}, not from {code_root}")
    return SimulationCore, persistence


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cmd_saves(code_root: Path, out: Path) -> dict:
    SimulationCore, persistence = _import(code_root)
    from game.ai import evaluate_all_ai_countries

    out.mkdir(parents=True, exist_ok=True)
    man: dict = {"code_root": str(code_root), "files": {}}
    for name in ("1836", "1957", "2035"):
        core = SimulationCore.load_scenario(f"data/scenario_{name}.json", seed=1000)  # OFF (switch removed above)
        n = int(core.state.country_id.shape[0])
        for _ in range(10):
            cmds = evaluate_all_ai_countries(core.create_snapshot(), list(range(n)))
            if cmds:
                core.enqueue_commands(cmds)
            core.step_week()
        p = persistence.save_simulation(core, out / f"off_{name}.sav")
        man["files"][p.name] = {"sha256": _sha(p), "state_hash": core.state.compute_state_hash()}
    try:
        from game.core import experiment_save as XS
        from game.core.commands import ProposeBillCommand
        from game.core.constants import PROF_NAME_BY_ID
    except ImportError:
        man["experimental"] = "not in this code"
    else:
        prof = {"pol21_profile": 1, "note": "SYNTHETIC - not historical",
                "available": {"PRU": ["ideo.classical_liberalism", "ideo.nationalism"]},
                "initial_share": [{"country": "PRU", "profession": q,
                                   "shares": {"ideo.classical_liberalism": 0.45, "ideo.nationalism": 0.15}}
                                  for q in PROF_NAME_BY_ID],
                "leader": {"PRU": {"ig_landowners": "ideo.nationalism"}},
                "institution_fixture": {"synthetic": True, "countries": {
                    "PRU": {"authority": "check_assembly", "rule": "approve_if_supported"}}}}
        pp = out / "synthetic_profile.json"
        pp.write_text(json.dumps(prof), encoding="utf-8")
        core = SimulationCore.load_scenario("data/scenario_1836.json", seed=1000, pol21=True, pol21_profile=str(pp))
        pru = core.state.country_code_to_idx["PRU"]
        core.set_player_country(pru)
        core.enqueue_commands([ProposeBillCommand(country_id=pru, law_id="law.a11_freedom")])
        for _ in range(5):
            core.step_week()
        stage = core.state.pol21["bills"]["bills"][0]["stage"]
        p = persistence.save_simulation(core, out / "exp_pru_approved.sav")
        man["files"][p.name] = {"sha256": _sha(p), "state_hash": core.state.compute_state_hash(), "bill_stage": stage}
        import msgpack
        import zstandard as zstd

        env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(p.read_bytes()), raw=False)
        legacy = out / "legacy_v6_with_pol21.sav"
        legacy.write_bytes(zstd.ZstdCompressor(level=3).compress(msgpack.packb(env["state"], use_bin_type=True)))
        man["files"][legacy.name] = {"sha256": _sha(legacy), "note": "the first candidate's layout (format 6 + pol21)"}
        man["experimental"] = {"format": XS.EXPERIMENT_SAVE_FORMAT, "tag": XS.EXPERIMENT_TAG}
    (out / "manifest.json").write_text(json.dumps(man, indent=1, ensure_ascii=False), encoding="utf-8")
    return man


def cmd_probe(code_root: Path, folder: Path) -> dict:
    SimulationCore, persistence = _import(code_root)
    res: dict = {"code_root": str(code_root), "save_format": persistence.SAVE_FORMAT_VERSION, "files": {}}
    ctx = None
    try:
        from game.core import experiment_save as XS

        on = SimulationCore.load_scenario("data/scenario_1836.json", pol21=True)
        on.set_player_country(on.state.country_code_to_idx["GBR"])
        ctx = XS.context_of(on)
    except ImportError:
        pass
    for p in sorted(folder.glob("*.sav")):
        before = _sha(p)
        row: dict = {}
        for label, kw in (("default_loader", {}), ("opted_in_1836", {"experiment": ctx})):
            if label == "opted_in_1836" and ctx is None:
                continue
            try:
                core = persistence.load_simulation(p, **kw)
                st = core.state
                row[label] = {"opened": True, "scenario_countries": list(st.country_idx_to_code),
                              "has_political_block": bool(getattr(st, "pol21", None)),
                              "player": (st.country_idx_to_code[core.player_country_id]
                                         if 0 <= core.player_country_id < len(st.country_idx_to_code) else None)}
            except persistence.SaveLoadError as exc:
                row[label] = {"opened": False, "reason": str(exc)[:200]}
        row["file_unchanged"] = _sha(p) == before
        res["files"][p.name] = row
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--code-root", default=str(Path(__file__).resolve().parents[1]))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("saves")
    s.add_argument("--out", default=None)
    p = sub.add_parser("probe")
    p.add_argument("--dir", required=True)
    a = ap.parse_args()
    root = Path(a.code_root).resolve()
    if a.cmd == "saves":
        out = Path(a.out).resolve() if a.out else Path(tempfile.mkdtemp(prefix="ets_m421bc_fix_"))
        print(json.dumps(cmd_saves(root, out), indent=1, ensure_ascii=False))
    else:
        print(json.dumps(cmd_probe(root, Path(a.dir).resolve()), indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
