r"""ETS-20-E01: does a changed tree play, save and refuse exactly as another one? (baseline against candidate)

The same file is run once per tree, started in the root of that tree; it uses only names both trees have. Every line of the trace is something a player or a later
rule can observe: the official state hash of every week, money and goods of the closed system, the events, every refused order with
its reason, the read-only snapshot, the bytes of the save. ``diff`` then compares two traces.

    PYTHONPATH=<tree> python tools/e01_compare.py trace --out base.json [--only NAME] [--weeks N]
    PYTHONPATH=<tree> python tools/e01_compare.py saves --write DIR
    PYTHONPATH=<tree> python tools/e01_compare.py open  --saves DIR --out opened.json
    python tools/e01_compare.py diff base.json candidate.json

``trace`` gives orders of all kinds from a fixed random sequence (most are refused, which is the point) besides the AI's own, so
an order that is judged differently shows up as another hash, event or refusal. ``open`` opens every save in every kind of session:
which file opens where, and what the refusal says, is part of the contract too.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import random
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

S36, S57, S35, M1, BEL = ("data/scenario_1836.json", "data/scenario_1957.json", "data/scenario_2035.json",
                          "data/m1_scenario.json", "data/scenario_1836_belgium_pilot.json")
# name -> (scenario, seed, AI on, weeks, player row, load_scenario switches)
CASES: dict[str, tuple[str, int, bool, int, int, dict]] = {
    **{f"1836_ai_s{s}": (S36, s, True, 120, 0, {}) for s in (42, 777, 1000)},
    **{f"1957_ai_s{s}": (S57, s, True, 120, 0, {}) for s in (42, 777, 1000)},
    **{f"2035_ai_s{s}": (S35, s, True, 120, 0, {}) for s in (42, 777, 1000)},
    "1836_noai_s42": (S36, 42, False, 120, 1, {}),
    "1957_noai_s777": (S57, 777, False, 120, 1, {}),
    "2035_noai_s1000": (S35, 1000, False, 120, 1, {}),
    "m1_noai_s42": (M1, 42, False, 60, 0, {}),
    "x_pol21": (S36, 42, True, 40, 2, {"pol21": True}),
    "x_civil": (S36, 42, True, 40, 2, {"pol21": True, "civil": True}),
    "x_farm": (S36, 42, True, 60, -2, {"farm_pilot": True}),
    "x_treaty": (S36, 42, True, 60, 1, {"treaty_pilot": True}),
    "x_ideology": (S36, 42, True, 40, 1, {"pol21": True, "treaty_pilot": True, "ideology_diplomacy": True}),
    "x_civil_treaty": (S36, 42, True, 40, 1, {"pol21": True, "civil": True, "treaty_pilot": True, "ideology_diplomacy": True}),
    "x_relief": (S36, 42, True, 60, 0, {"relief_pilot": True}),
    "x_resources": (S36, 42, True, 60, 0, {"resource_discovery": True}),
    "x_journal": (S57, 42, True, 60, 0, {"civil_journal": True}),
    "x_settlement": (S35, 42, True, 60, 0, {"m5b_settlement": True}),
    "x_arcadia": (S35, 42, True, 60, 0, {"m5b_settlement": "m5b_arcadia_passengers"}),
    "x_power": (S35, 42, True, 60, 0, {"m5b_power": True}),
    "x_pair": (S35, 42, True, 60, 0, {"m5b_settlement": True, "m5b_power": True, "m5b_combined": True}),
    "x_delivery": (S35, 42, True, 60, 0, {"m5c_delivery": True}),
    "x_endgame": (S35, 42, True, 40, 0, {"endgame_settlement": True}),
    "x_endgame_delivery": (S35, 42, True, 40, 0, {"endgame_settlement": True, "m5c_delivery": True}),
    "x_belgium": (BEL, 42, True, 40, -3, {}),
}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:20]


def _plain(x):
    """A value as stable text: arrays by dtype, shape and bytes; dataclasses by field; floats exactly."""
    if isinstance(x, np.ndarray):
        return ["nd", str(x.dtype), list(x.shape), _sha(np.ascontiguousarray(x).tobytes())]
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return [type(x).__name__, {f.name: _plain(getattr(x, f.name)) for f in dataclasses.fields(x)}]
    if isinstance(x, dict) or type(x).__name__ == "mappingproxy":
        return {repr(k): _plain(v) for k, v in sorted(x.items(), key=lambda kv: repr(kv[0]))}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    if isinstance(x, (set, frozenset)):
        return sorted(repr(v) for v in x)
    if isinstance(x, (np.floating, float)):
        return float(x).hex()
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, str):
        return x.replace(str(Path.cwd()), "<tree>")  # some texts name a missing file by its full path
    return x if isinstance(x, (int, bool, type(None))) else repr(type(x))


def digest(x) -> str:
    return _sha(json.dumps(_plain(x), sort_keys=True, ensure_ascii=False).encode("utf-8"))


def fields_digest(x) -> str:
    """A snapshot or a session context, without the field for content modules that 1.0 does not have (None in the game as it ships)."""
    return digest({f.name: getattr(x, f.name) for f in dataclasses.fields(x) if f.name != "modules" or x.modules is not None})


def player_row(core, want: int) -> int:
    codes = list(core.state.country_idx_to_code)
    if want == -2:
        return codes.index("PRU")
    if want == -3:
        return codes.index("BEL")
    return want


def some_orders(core, rnd: random.Random, player: int) -> list:
    """Orders of every kind with random contents; the same sequence in every tree."""
    from game.core import commands as C
    from game.space.missions import ALL_MISSION_SPECS
    from game.space.tech import TECH_SPECS
    from game.economy.farm_pilot import PM_IDS
    from game.politics.civil_transition import RESPONSES
    from game.politics.laws import LAW_OPTION_BY_ID

    st = core.state
    n_c, n_r, n_b, n_m = (int(a.shape[0]) for a in (st.country_id, st.region_id, st.bldg_id, st.market_id))
    c = player if rnd.random() < 0.6 else rnd.randrange(-1, n_c + 1)
    own = [r for r in range(n_r) if int(st.region_owner_country_id[r]) == c] or [0]
    r = rnd.choice(own) if rnd.random() < 0.8 else rnd.randrange(-1, n_r + 1)
    mine = [b for b in range(n_b) if int(st.bldg_region_id[b]) in own] or [0]
    b = rnd.choice(mine) if rnd.random() < 0.8 else rnd.randrange(-1, n_b + 1)
    keys = sorted(set(st.bldg_idx_to_key)) + ["building.nothing"]
    tech = [t.tech_id for t in TECH_SPECS] + ["tech.nothing", "tech.m43c_intensive_farming"]
    missions = sorted(ALL_MISSION_SPECS) + ["mission.nothing"]
    laws = sorted(LAW_OPTION_BY_ID) + ["law.public_life_support", "law.nothing"]
    other = rnd.randrange(0, n_c)
    uid = int(st.region_uid[r]) if 0 <= r < n_r else -5
    geo = st.province_region_id if getattr(st, "province_region_id", None) is not None else np.zeros(0, dtype=np.int64)
    held = [int(st.province_uid[i]) for i in np.flatnonzero(geo == r)] if geo.shape[0] else []
    some = tuple(held[:rnd.randrange(0, 3)])
    b_uid = int(st.bldg_uid[b]) if 0 <= b < n_b else 0
    make = [
        lambda: C.BuildModuleCommand(c, r, rnd.choice(keys), rnd.randrange(0, 3)),
        lambda: C.BuildModuleCommand(c, r, st.bldg_idx_to_key[b] if 0 <= b < n_b else "x", 0),
        lambda: C.ChangePMCommand(c, b, rnd.choice(["pm.advanced", "pm.basic", "pm.tier3_throttle_50", "pm.tier3_normal_100",
                                                    "pm.nothing", *PM_IDS])),
        lambda: C.OpenTradeRouteCommand(c, rnd.randrange(-1, n_m + 1), rnd.randrange(0, n_m), rnd.randrange(0, 60), rnd.random() < 0.3),
        lambda: C.CloseTradeRouteCommand(c, rnd.randrange(0, 12)),
        lambda: C.SetTaxRateCommand(c, rnd.randrange(0, 7), rnd.choice([None, True, False])),
        lambda: C.StartLawCommand(c, rnd.choice(laws)),
        lambda: C.SelectTechCommand(c, rnd.choice(tech)),
        lambda: C.LaunchMissionCommand(c, rnd.choice(missions), rnd.choice(["STANDARD", "SAFETY_FIRST", "RUSH"]), r, rnd.randrange(-1, n_r)),
        lambda: C.ReleaseRegionCommand(c, (r,) if rnd.random() < 0.7 else (), rnd.choice(["DOMINION", "PUPPET", "FULL", "X"]),
                                       rnd.choice(["", "새 나라"]), False, some if rnd.random() < 0.3 else ()),
        lambda: C.NegotiateLeaseCommand(c, other, rnd.randrange(0, n_r), float(rnd.randrange(0, 4000)), rnd.choice(["SIGN", "CANCEL", "X"])),
        lambda: C.ResolveIndependenceCommand(c, r, rnd.choice(["GRANT_AUTONOMY", "CRACKDOWN", "FEDERAL_COMPACT", "PEACEFUL_INDEPENDENCE", "X"]),
                                             scope=rnd.choice(["NATIONAL", "REGION", "X"])),
        lambda: C.SplitRegionCommand(c, uid, some, tuple(held), rnd.choice(["", "나뉜 땅"])),
        lambda: C.RenameRegionCommand(c, uid, rnd.choice(["새 이름", "", "가" * 80])),
        lambda: C.ProposeBillCommand(c, rnd.choice(laws)),
        lambda: C.WithdrawBillCommand(c, rnd.randrange(0, 5)),
        lambda: C.ProposeTreatyCommand(c, other, rnd.choice(["clause.trade.mutual_export_duty_waiver", "clause.x"]), 4, 52),
        lambda: C.TreatyActionCommand(c, rnd.randrange(0, 5), rnd.choice(["sign", "decline", "ratify", "withdraw", "x"])),
        lambda: C.ProposePeaceAgreementCommand(c, other, reparation_payer_id=c, reparation_amount=1000.0, reparation_count=4),
        lambda: C.ProposeCustomsUnionCommand(c, (other,), 0.1),
        lambda: C.CustomsUnionActionCommand(c, rnd.randrange(0, 3), rnd.choice(["cu_sign", "cu_decline", "cu_ratify", "cu_withdraw", "cu_leave", "x"])),
        lambda: C.RespondMovementCommand(c, rnd.randrange(0, 3), rnd.choice([*RESPONSES, "x"])),
        lambda: C.PlaceReliefOrderCommand(c, r, float(rnd.randrange(0, 200)), float(rnd.randrange(0, 50))),
        lambda: C.CancelReliefOrderCommand(c, rnd.randrange(0, 4)),
        lambda: C.AckJournalCommand(c, rnd.choice(["m5a.civil.public_finance_research", "x"])),
        lambda: C.SettlementCommand(c, rnd.choice(["dispatch", "withdraw", "cancel", "x"]), r, rnd.randrange(-1, 13),
                                    rnd.randrange(0, 40), rnd.randrange(0, 3), f"q{rnd.randrange(0, 9)}"),
        lambda: C.DeliveryContractCommand(c, rnd.choice(["sign", "end", "x"]), uid, b_uid, rnd.choice([57, 58, 60, 1]),
                                          10.0, 5.0, 5000.0, 20, 1),
    ]
    out = []
    for _ in range(rnd.randrange(0, 4)):
        out.append(rnd.choice(make)())
    return out


def start(name: str):
    from game.core.engine import SimulationCore

    scen, seed, ai, weeks, who, switches = CASES[name]
    core = SimulationCore.load_scenario(scen, seed=seed, **switches)
    p = player_row(core, who)
    core.set_player_country(p)
    return core, p, ai, weeks


def play(core, p: int, ai: bool, weeks: int, rnd: random.Random | None, rows: list | None, every: int = 1) -> None:
    from game.ai.controller import evaluate_all_ai_countries

    for w in range(weeks):
        cmds = some_orders(core, rnd, p) if rnd is not None else []
        if ai:
            others = [c for c in range(int(core.state.country_id.shape[0])) if c != p]
            cmds = cmds + list(evaluate_all_ai_countries(core.create_snapshot(), others))
        core.enqueue_commands(cmds)
        prod, cons, lost = core.step_week_with_metrics()
        if rows is None:
            continue
        st = core.state
        pop = np.bincount(st.pop_region_id, weights=st.pop_size, minlength=int(st.region_id.shape[0]))
        rows.append({
            "week": int(st.current_week), "hash": core.get_state_hash(), "money": float(st.total_system_money()).hex(),
            "minted": float(st.tick_money_minted).hex(), "burned": float(st.tick_money_burned).hex(),
            "goods": digest(st.snapshot_all_goods()), "flows": digest([prod, cons, lost]), "population": digest(pop),
            "events": digest(core.last_week_events), "n_events": len(core.last_week_events),
            "refused": digest([(type(c).__name__, c.to_log_key(), why) for c, why in core.last_command_rejections]),
            "n_refused": len(core.last_command_rejections), "notes": digest([(c.to_log_key(), a, b) for c, a, b in core.last_command_permission_notes]),
            "applied": digest([c.to_log_key() for c in (core.executed_commands_history[-1][1] if core.executed_commands_history
                                                        and core.executed_commands_history[-1][0] == int(st.current_week) - 1 else [])]),
            "stages": sorted(core.last_stage_ms),
            **({"snapshot": fields_digest(core.create_snapshot())} if w % 10 == 0 else {}),
        })


def trace(names: list[str], weeks: int | None) -> dict:
    from game.core.experiment_save import context_of
    from game.core.persistence import SaveLoadError, load_simulation, save_simulation

    out = {}
    for name in names:
        t0 = time.perf_counter()
        core, p, ai, n = start(name)
        n = min(n, weeks) if weeks else n
        rows: list = []
        first = {"hash": core.get_state_hash(), "snapshot": fields_digest(core.create_snapshot()), "context": fields_digest(context_of(core))}
        rnd = random.Random(f"e01:{name}")
        play(core, p, ai, n // 2, rnd, rows)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.sgs"
            try:
                save_simulation(core, path)
                data = path.read_bytes()
                again = load_simulation(path, experiment=context_of(core))
                save = {"bytes": len(data), "sha": _sha(data), "loaded_hash": again.get_state_hash(),
                        "loaded_player": int(again.player_country_id), "warnings": digest(list(again.load_warnings))}
                again.set_player_country(p)
            except SaveLoadError as exc:
                again, save = None, {"refused": str(exc)}
        state = rnd.getstate()
        play(core, p, ai, n - n // 2, rnd, rows)
        if again is not None:  # the loaded game goes on with the same orders: it must reach the same week in the same state
            twin = random.Random()
            twin.setstate(state)
            play(again, p, ai, n - n // 2, twin, None)
            save["resumed_equal"] = again.get_state_hash() == core.get_state_hash()
        # every field of the state, also what the official hash leaves out; the field only the new tree has must be empty
        whole = {f.name: getattr(core.state, f.name) for f in dataclasses.fields(core.state)}
        assert not whole.pop("module_blocks", None)
        out[name] = {"start": first, "weeks": rows, "save": save, "end": digest(whole)}
        print(f"{name:22s} {len(rows):4d}w  {rows[-1]['hash'][:12]}  refused {sum(r['n_refused'] for r in rows):4d}"
              f"  events {sum(r['n_events'] for r in rows):5d}  resumed_equal={save.get('resumed_equal')}  {time.perf_counter() - t0:.1f}s", flush=True)
    return out


def write_saves(folder: Path) -> None:
    from game.core.experiment_save import context_of
    from game.core.persistence import save_simulation

    folder.mkdir(parents=True, exist_ok=True)
    for name in CASES:
        core, p, ai, _n = start(name)
        play(core, p, ai, 12, random.Random(f"save:{name}"), None)
        save_simulation(core, folder / f"{name}.sgs")
        print(name, core.get_state_hash()[:12], context_of(core).kind, flush=True)


def open_saves(folder: Path) -> dict:
    """Every save in the session it was made in, and in one session of every other kind."""
    from game.ai.controller import evaluate_all_ai_countries  # noqa: F401 - same imports in both trees
    from game.core.experiment_save import NO_CONTEXT, context_of
    from game.core.persistence import SaveLoadError, load_simulation

    contexts = {"none": NO_CONTEXT}
    for name in CASES:
        if name.startswith("x_"):
            contexts[name] = context_of(start(name)[0])
    out = {}
    for f in sorted(folder.glob("*.sgs")):
        row = {}
        for ctx_name, ctx in contexts.items():
            try:
                core = load_simulation(f, experiment=ctx)
            except SaveLoadError as exc:
                row[ctx_name] = {"refused": str(exc)}
                continue
            res = {"hash": core.get_state_hash(), "player": int(core.player_country_id), "warnings": list(core.load_warnings)}
            if ctx_name in (f.stem, "none"):
                p = player_row(core, CASES[f.stem][4])
                core.set_player_country(p)
                play(core, p, CASES[f.stem][2], 6, random.Random(f"open:{f.stem}"), None)
                res["after_6_weeks"] = core.get_state_hash()
            row[ctx_name] = res
        out[f.stem] = row
        opened = [k for k, v in row.items() if "hash" in v]
        print(f"{f.stem:22s} opens in {opened}", flush=True)
    return out


def diff(a: dict, b: dict) -> int:
    found = leaves = 0

    def walk(x, y, path: str) -> None:
        nonlocal found, leaves
        if type(x) is dict and type(y) is dict:
            for k in sorted(set(x) | set(y)):
                if k not in x or k not in y:
                    found += 1
                    print(f"only in one: {path}/{k}")
                else:
                    walk(x[k], y[k], f"{path}/{k}")
        elif type(x) is list and type(y) is list and len(x) == len(y):
            for i, (p, q) in enumerate(zip(x, y)):
                walk(p, q, f"{path}[{i}]")
        else:
            leaves += 1
            if x != y:
                found += 1
                if found <= 40:
                    print(f"differs: {path}: {str(x)[:120]} | {str(y)[:120]}")

    walk(a, b, "")
    print(f"{'IDENTICAL' if not found else 'DIFFERENT'}: {len(a)} cases, {leaves} values compared, {found} differences")
    return 1 if found else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=("trace", "saves", "open", "diff"))
    ap.add_argument("files", nargs="*", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--only", action="append", help="case name or prefix (repeatable)")
    ap.add_argument("--weeks", type=int)
    ap.add_argument("--write", type=Path)
    ap.add_argument("--saves", type=Path)
    a = ap.parse_args()
    if a.what == "diff":
        return diff(*(json.loads(f.read_text(encoding="utf-8")) for f in a.files))
    if a.what == "saves":
        write_saves(a.write)
        return 0
    import game

    print("tree:", Path(game.__file__).resolve().parents[1])
    res = open_saves(a.saves) if a.what == "open" else trace(
        [n for n in CASES if not a.only or any(n.startswith(o) for o in a.only)], a.weeks)
    if a.out:
        a.out.write_text(json.dumps(res, ensure_ascii=False, indent=0), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
