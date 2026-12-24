"""ETS-M5C-ENDGAME-2100-A reference run: a stock scenario from week 0 through the 2100 settlement and a year beyond.

For one scenario / seed / AI setting, on the official start without any fixture:
1. plays with the settlement record on until 2099 W52 and saves; the same save bytes without the record start an OFF twin;
2. plays both through 2100. Every week the state hashes must be equal; at five weeks the ON save must contain exactly the
   OFF save's bytes. In mid 2100 the ON game is saved and reopened, and the reopened game plays on beside it;
3. after the tick of 2100 W52 the settlement must exist once and be the same in the original, in the reopened game and in
   a game rolled back to the 2099 save and played again;
4. an independent check rebuilds GDP from the HUD (state_diff) of the OFF twin, week by week, and the other values straight
   from its arrays, and computes the score with its own few lines (no endgame code);
5. plays 52 more weeks: the settlement must stay the same object, also through another save;
6. every save of the run (R2) must restore and save again to the same bytes.
Output: one JSON record with the settlement, its evidence and the last-week (preview) values beside the confirmed ones.

    .venv/bin/python tools/endgame_2100_settlement.py --scenario data/scenario_2035.json --seed 42 --ai on --out run.json
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import msgpack
import zstandard

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from endgame.settlement import attach  # noqa: E402
from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402


MOMENTS = ("2099w52", "mid", "settled", "end")  # the saves of a run: before 2100, in it, at the settlement, a year later


def step(core: SimulationCore, ai: bool) -> None:
    if ai:
        n = int(core.state.country_id.shape[0])
        core.enqueue_commands(evaluate_all_ai_countries(core.create_snapshot(), list(range(n))))
    core.step_week()


def raw_bytes(path: Path) -> bytes:
    return zstandard.ZstdDecompressor().decompress(path.read_bytes())


def independent(st, hud_gdp: dict[str, list[float]]) -> dict:
    """The approved rule written out again from the OFF twin's arrays and HUD values; exact fractions, no endgame import."""
    tags = [t for i, t in enumerate(st.country_idx_to_code) if (st.region_owner_country_id == i).any()]
    prestige, gdp, people, stones = {}, {}, {}, {}
    for t in tags:
        c = st.country_code_to_idx[t]
        prestige[t] = Fraction(float(st.country_prestige[c]))
        gdp[t] = sum(map(Fraction, hud_gdp[t])) / 52
        people[t] = sum((int(st.pop_size[p]) * Fraction(float(st.region_self_sufficiency_ema[st.pop_region_id[p]])) / 100
                         for p in range(st.pop_id.shape[0]) if int(st.pop_size[p]) > 0
                         and int(st.region_layer[st.pop_region_id[p]]) != 0
                         and int(st.region_owner_country_id[st.pop_region_id[p]]) == c), Fraction(0))
        stones[t] = Fraction(len(set(st.country_milestones.get(t, ()))), 11) * 1000

    def scaled(d):
        top = max(d.values())
        return {t: v * 1000 / top if top > 0 else Fraction(0) for t, v in d.items()}

    p, g, s = scaled(prestige), scaled(gdp), scaled(people)
    total = {t: (30 * p[t] + 30 * g[t] + 25 * s[t] + 15 * stones[t]) / 100 for t in tags}
    return {t: {"total": [str(total[t].numerator), str(total[t].denominator)],
                "rank": 1 + sum(v > total[t] for v in total.values())} for t in tags}


def run(scenario: str, seed: int, ai: bool, extra_weeks: int = 52, start_week: int = 0, keep: Path | None = None) -> dict:
    """``start_week`` > 0 is only for quick tests: the in-memory week counter is moved there after 4 played weeks."""
    t0 = time.perf_counter()
    on = SimulationCore.load_scenario(scenario, seed=seed, endgame_settlement=True)
    if start_week:
        for _ in range(4):
            step(on, ai)
        on.state.current_week = start_week
        on.endgame = attach(on.state)
    first = on.endgame.first_week
    while on.current_week < first - 1:
        step(on, ai)
    ctx = context_of(on)
    ok: dict[str, bool] = {}
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        before = save_simulation(on, d / "2099w52.sgs")
        led, on.endgame = on.endgame, None
        plain = save_simulation(on, d / "2099w52_off.sgs")
        on.endgame = led
        off = load_simulation(plain)
        ok["off_twin_has_no_record"] = off.endgame is None
        again = None
        same_hash, same_bytes = True, True
        hud: dict[str, list[float]] = {}
        while on.current_week < first + 52:
            for core in (on, off, again):
                if core is not None:
                    step(core, ai)
            same_hash &= on.get_state_hash() == off.get_state_hash()
            done = on.current_week - 1
            if done >= first:
                for c, tag in enumerate(off.state.country_idx_to_code):
                    hud.setdefault(tag, [0.0] * (done - first)).append(
                        float(build_state_diff(off, player_country_id=c, paused=True, speed=1).player.gdp))
            if done - first in (-1, 0, 25, 50, 51):
                a = msgpack.unpackb(raw_bytes(save_simulation(on, d / "a.sgs")), raw=False)["inner"]
                same_bytes &= a == raw_bytes(save_simulation(off, d / "b.sgs"))
            if done - first == 25:
                again = load_simulation(save_simulation(on, d / "mid.sgs"), experiment=ctx)
        ok["state_hash_equals_off_every_week"] = same_hash
        ok["save_inside_equals_off_bytes"] = same_bytes
        settled = on.endgame
        s = settled.settlement
        ok["settled_once_at_2101w01"] = s is not None and s.week == first + 52
        ok["reopened_mid_2100_settles_the_same"] = again.endgame == settled and again.endgame.digest == settled.digest
        rolled = load_simulation(before, experiment=ctx)
        ok["rollback_has_no_settlement"] = rolled.endgame.settlement is None and rolled.endgame.weeks == ()
        while rolled.current_week < first + 52:
            step(rolled, ai)
        ok["rollback_settles_the_same"] = rolled.endgame == settled
        own = independent(off.state, hud)
        ok["independent_score_equal"] = s.status == "CONFIRMED" and own == {
            r.tag: {"total": list(r.total_exact), "rank": r.rank} for r in s.rows}
        last_week = {t: v[-1] for t, v in hud.items()}
        after = load_simulation(save_simulation(on, d / "settled.sgs"), experiment=ctx)
        for _ in range(extra_weeks):
            for core in (on, off, after):
                step(core, ai)
        ok["sandbox_keeps_the_settlement"] = on.endgame is settled and after.endgame == settled
        ok["sandbox_hash_equals_off"] = on.get_state_hash() == off.get_state_hash() == after.get_state_hash()
        end = load_simulation(save_simulation(on, d / "end.sgs"), experiment=ctx)
        ok["saved_again_keeps_the_settlement"] = end.endgame == settled
        ok["every_save_restores_to_the_same_bytes"] = all(
            save_simulation(load_simulation(d / f"{n}.sgs", experiment=ctx), d / "copy.sgs").read_bytes()
            == (d / f"{n}.sgs").read_bytes() for n in MOMENTS)
        if keep is not None:
            for n in MOMENTS:
                name = f"{Path(scenario).stem}__ai{'on' if ai else 'off'}_seed{seed}__{n}.sgs"
                (keep / name).write_bytes((d / f"{n}.sgs").read_bytes())
    return {
        "scenario": scenario, "seed": seed, "ai": ai, "first_week": first, "final_week": on.current_week, "checks": ok,
        "record_sha256": settled.digest, "status": s.status, "reasons": s.reasons, "excluded": s.excluded,
        "unattributed": s.unattributed, "sol": [s.sol_status, s.sol_missing],
        "countries": [{
            "tag": r.tag, "uid": r.uid, "rank": r.rank, "total": r.total, "points": dict(zip(
                ("prestige", "gdp", "space", "milestone"), r.points)), "prestige": r.prestige,
            "gdp_mean": sum(r.gdp_weeks) / 52 if None not in r.gdp_weeks else None,
            "gdp_last_week_as_in_preview": last_week.get(r.tag), "gdp_weeks": r.gdp_weeks,
            "sites": [dataclasses.asdict(x) for x in r.sites], "milestones": r.milestones,
            "records_not_counted": r.records_not_counted, "subject_of_uid": r.subject_of_uid} for r in s.rows],
        "wall_seconds": round(time.perf_counter() - t0, 1),
    }


def pairs(folder: Path) -> dict:
    """Saves of finished runs (``--keep``): in every two games of one start and moment, each game is given the other's record.
    ``spliced`` keeps the file's fingerprints, ``signed_anew`` computes all of them again as only a deliberate editor would."""
    from endgame.save import pair_sha256
    from game.core.persistence import SaveLoadError

    out: dict = {}
    for n in MOMENTS:
        files = sorted(folder.glob(f"*__{n}.sgs"))
        envs = {f: msgpack.unpackb(raw_bytes(f), raw=False) for f in files}
        count = out[n] = {"own_opened": 0, "same_record": 0, "spliced": [0, 0], "signed_anew": [0, 0]}  # [refused, opened]
        for f in files:
            start = f.name.split("__")[0]
            ctx = context_of(SimulationCore.load_scenario(ROOT / "data" / f"{start}.json", endgame_settlement=True))
            count["own_opened"] += load_simulation(f, experiment=ctx).endgame is not None
            for g in files:
                if g == f or g.name.split("__")[0] != start:
                    continue
                if envs[g]["record_sha256"] == envs[f]["record_sha256"]:
                    count["same_record"] += 1  # the very same record: nothing would be mixed up
                    continue
                mixed = {**envs[f], "record": envs[g]["record"], "record_sha256": envs[g]["record_sha256"]}
                anew = {**mixed, "pair_sha256": pair_sha256(mixed["inner_sha256"], mixed["record_sha256"])}
                for kind, env in (("spliced", mixed), ("signed_anew", anew)):
                    with tempfile.TemporaryDirectory() as tmp:
                        p = Path(tmp) / "x.sgs"
                        p.write_bytes(zstandard.ZstdCompressor().compress(msgpack.packb(env, use_bin_type=True)))
                        try:
                            load_simulation(p, experiment=ctx)
                            count[kind][1] += 1
                        except SaveLoadError:
                            count[kind][0] += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--ai", choices=("on", "off"), default="off")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep", type=Path, help="existing folder for the four saves of this run (evidence, not for the repository)")
    ap.add_argument("--pairs", type=Path, help="no run: mix up the saves that runs with --keep left in this folder")
    a = ap.parse_args()
    if a.pairs is not None:
        res = pairs(a.pairs)
        Path(a.out).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(res))
        return 1 if any(v["spliced"][1] for v in res.values()) else 0
    if a.scenario is None:
        ap.error("--scenario or --pairs is needed")
    res = run(a.scenario, a.seed, a.ai == "on", keep=a.keep)
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    bad = [k for k, v in res["checks"].items() if not v]
    top = ", ".join(f"{c['tag']} {c['total']:.3f}" for c in res["countries"] if c["rank"] == 1)
    print(f"{a.scenario} seed {a.seed} AI {a.ai}: {res['status']} first: {top or '-'} failed checks: {bad} "
          f"{res['wall_seconds']}s", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
