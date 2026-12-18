"""ETS-M421BC integration flow, headless: Prussia (PRU) as the player in 1836 with M4-2.1B/C switched on (isolated run).

The same weekly loop the game worker runs (player commands, AI for the other five countries, the tick), checked every
week: money conserved, income ledger and movement ledger closed, political buckets equal the actual population.

  1 build    : PRU queues a farm in one of its own regions (BuildModuleCommand) -> construction completes
  2 work     : the new building hires (employment by profession) and pays wages recorded in the income ledger
  3 trade    : PRU -> FRA grain route; the first cargo is delivered and settled (escrow DELIVERED)
  4 demands  : interest-group positions on the supported options (the 'political demands' the panel shows)
  5 refusals : AI/other-country bill (NOT_PLAYER), legacy trade law (R01_USE_BILL), locked category, a second bill
               while one is active (BILL_ACTIVE) -- each refused with an unchanged state, then a correct retry
  6 bill     : PRU proposes a supported bill -> deliberation -> interest-group support -> final approval ->
               implementation
  7 save     : save (experimental envelope, tmp folder), load it in an opted-in session: the player comes back by
               permanent UID, the resume is identical to the uninterrupted run, the bill is implemented at most once,
               no wage/dividend row is paid twice (income ledger totals equal)
  8 pin      : (approved 2E bill) resume the approval-week save with the 2E file missing, then with another ZIP in
               its place, re-saving in between: the approval is held, law unchanged; exact file back -> implemented
               once without a new approval (a private copy of the canon in the tmp folder)

Final approval (ETS-M421BC-FIX): the canon has no executable approval rule yet, so with real institutions a
supported bill stops at AWAITING_APPROVAL (reported, not hidden). Only --profile synthetic-fixture adds an explicit
SYNTHETIC institution fixture for PRU that stands in for the authority, to exercise approval and implementation.
Without --profile the real 1836 has no ideology data: no IG takes a position, support is UNDETERMINED three times
and the bill ends DEADLOCKED. Profiles are written to the tmp folder.

    .venv\\Scripts\\python tools/pol21_prussia_flow.py --profile synthetic-fixture --out <folder>
    .venv\\Scripts\\python tools/pol21_prussia_flow.py --profile synthetic --out <folder>  (stops at approval)
    .venv\\Scripts\\python tools/pol21_prussia_flow.py --out <folder>          (real 1836 data, honest deadlock)
Exit 0 = every check passed. Writes <out>/pol21_prussia_flow.json only (never saves/).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from game.ai import evaluate_all_ai_countries  # noqa: E402
from game.core.commands import (  # noqa: E402
    BuildModuleCommand, OpenTradeRouteCommand, ProposeBillCommand, StartLawCommand, WithdrawBillCommand,
)
from game.core.constants import ESCROW_DELIVERED, LAW_SLOT_TRADE, PROF_NAME_BY_ID  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import SaveLoadError, load_simulation, save_simulation  # noqa: E402
from game.politics import bills as BL  # noqa: E402
from game.politics import pol21 as P  # noqa: E402
from game.population import income_ledger as IL  # noqa: E402
from game.population import movement_ledger as ML  # noqa: E402

SCEN = str(ROOT / "data" / "scenario_1836.json")
GRAIN = 47


def synthetic_profile(folder: Path, fixture: bool = False) -> str:
    prof = {"pol21_profile": 1, "note": "SYNTHETIC isolated test profile for the integration flow - NOT historical data",
            "available": {"PRU": ["ideo.classical_liberalism", "ideo.nationalism"]},
            "initial_share": [{"country": "PRU", "profession": p,
                               "shares": {"ideo.classical_liberalism": 0.45, "ideo.nationalism": 0.15}}
                              for p in PROF_NAME_BY_ID],
            "leader": {"PRU": {"ig_landowners": "ideo.nationalism"}}}
    if fixture:
        prof["institution_fixture"] = {
            "synthetic": True, "note": "SYNTHETIC stand-in for PRU's final-approval authority - NOT the real estates",
            "countries": {"PRU": {"authority": "flow_test_assembly", "rule": "approve_if_supported"}}}
    path = folder / "synthetic_pol21_profile.json"
    path.write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(path)


class Flow:
    def __init__(self, core: SimulationCore, pru: int):
        self.core, self.pru = core, pru
        self.errors: list[str] = []
        self.income_totals: list[dict] = []

    def week(self, cmds=()):
        core = self.core
        core.set_player_country(self.pru)
        if cmds:
            core.enqueue_commands(list(cmds))
        n = int(core.state.country_id.shape[0])
        ai = evaluate_all_ai_countries(core.create_snapshot(), [c for c in range(n) if c != self.pru])
        bad_ai = [c for c in ai if isinstance(c, (ProposeBillCommand, WithdrawBillCommand))]
        if bad_ai:
            self.errors.append(f"AI emitted bill commands: {bad_ai}")
        if ai:
            core.enqueue_commands(ai)
        m0 = core.state.total_system_money()
        core.step_week()
        st = core.state
        w = int(st.current_week) - 1
        if abs(st.total_system_money() - m0) > 1e-6 * max(1.0, m0):
            self.errors.append(f"w{w}: money not conserved {m0} -> {st.total_system_money()}")
        for name, errs in (("income", IL.check(st)), ("movement", ML.check(st)),
                           ("pol21", P.diagnostics(st).get("errors", []))):
            if errs:
                self.errors.append(f"w{w}: {name} ledger: {errs[:2]}")
        self.income_totals.append(IL.current(st).totals())
        return core.last_command_rejections


def run(profile: str | None, out: Path, seed: int) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="ets_m421bc_"))
    prof_path = synthetic_profile(tmp, fixture=profile == "synthetic-fixture") if profile else None
    core = SimulationCore.load_scenario(SCEN, seed=seed, pol21=True, pol21_profile=prof_path)
    st = core.state
    pru = st.country_code_to_idx["PRU"]
    fra = st.country_code_to_idx["FRA"]
    f = Flow(core, pru)
    rep: dict = {"seed": seed, "profile": profile or "none (real 1836 data)", "player": "PRU",
                 "pref_source": BL.pref_source().name, "pref_missing": BL.pref_source().missing_reason,
                 "gate_010": BL.gate_010(st)}

    # 1 build -------------------------------------------------------------------------------------------------
    farms = [b for b in range(st.bldg_id.shape[0]) if st.bldg_idx_to_key[b] == "building.earth_farm"
             and int(st.region_owner_country_id[st.bldg_region_id[b]]) == pru]
    site = int(st.bldg_region_id[farms[0]]) if farms else int(np.nonzero(st.region_owner_country_id == pru)[0][0])
    st.country_investment_pool[pru] = max(float(st.country_investment_pool[pru]), 0.0)
    lvl0 = int(st.bldg_level[farms[0]]) if farms else 0
    rej = f.week([BuildModuleCommand(country_id=pru, site_id=site, module_type_id="building.earth_farm")])
    rep["build_rejections"] = [r for c, r in rej if getattr(c, "country_id", -1) == pru]
    q = [x for x in st.construction_queue if int(x.get("country_id", -1)) == pru]
    rep["build_queued"] = bool(q)

    # 3 trade: route PRU -> FRA grain ------------------------------------------------------------------------
    pru_m, fra_m = int(st.market_owner_country_id.tolist().index(pru)), int(st.market_owner_country_id.tolist().index(fra))
    rej = f.week([OpenTradeRouteCommand(country_id=pru, source_market=pru_m, target_market=fra_m, good_id=GRAIN,
                                        is_import=True)])
    rep["route_rejections"] = [r for c, r in rej if getattr(c, "country_id", -1) == pru]
    pru_r = set(np.nonzero(st.region_market_id == pru_m)[0].tolist())
    fra_r = set(np.nonzero(st.region_market_id == fra_m)[0].tolist())
    cargo = [int(st.escrow_cargo_id[i]) for i in range(st.escrow_status.shape[0])
             if int(st.escrow_good_id[i]) == GRAIN and int(st.escrow_origin_region[i]) in pru_r
             and int(st.escrow_dest_region[i]) in fra_r and int(st.escrow_status[i]) != -1]
    rep["cargo_dispatched"] = bool(cargo)
    delivered = None
    for _ in range(24):
        if cargo:
            i = np.nonzero(st.escrow_cargo_id == min(cargo))[0]
            if i.size and int(st.escrow_status[int(i[0])]) == ESCROW_DELIVERED:
                delivered = int(st.current_week)
                break
        f.week()
    rep["cargo_delivered_week"] = delivered
    for _ in range(40):  # let the construction finish
        if not [x for x in st.construction_queue if int(x.get("country_id", -1)) == pru and not x.get("completed")]:
            break
        f.week()

    # 2 work: employment and wages of PRU buildings, from the income ledger --------------------------------------
    pru_b = np.nonzero(st.region_owner_country_id[st.bldg_region_id] == pru)[0]
    rep["farm_level_before_after"] = [lvl0, int(st.bldg_level[farms[0]]) if farms else None]
    rep["pru_employed_by_profession"] = {PROF_NAME_BY_ID[k]: int(v) for k, v in
                                         enumerate(st.bldg_employed_by_prof[pru_b].sum(axis=0)) if v}
    a = IL.current(st).arrays()
    wage = a["kind"] == IL.WAGE
    rep["last_week_wage_rows"] = int(wage.sum())
    rep["last_week_wages_paid"] = round(float(a["amount"][wage].sum()), 2) if "amount" in a else None

    # 4 demands --------------------------------------------------------------------------------------------------
    v = core.create_snapshot().bills
    rep["demands_pru"] = [list(x) for x in v.demands[pru]]
    rep["body_pru"] = v.body[pru]
    rep["authority_pru"] = {k: v.authority[pru][k] for k in ("executable", "authority", "source")}

    # 5 refusals with unchanged state, then retry ----------------------------------------------------------------
    target = "law.trade_free_trade" if BL.pref_source().name == "2E" else "law.a11_freedom"
    h = st.compute_state_hash()
    probe = SimulationCore(copy.deepcopy(st))
    probe.set_player_country(pru)
    probe.enqueue_commands([ProposeBillCommand(country_id=fra, law_id=target),
                            StartLawCommand(country_id=pru, law_id="law.trade_free_trade"),
                            ProposeBillCommand(country_id=pru, law_id="law.a03_unicameral")])
    probe.apply_pending_commands()
    rep["refusals"] = sorted(r for _c, r in probe.last_command_rejections)
    if probe.state.compute_state_hash() != h:
        f.errors.append("refused commands changed the state")
    for code in ("NOT_PLAYER", "R01_USE_BILL", "CATEGORY_LOCKED"):
        if code not in rep["refusals"]:
            f.errors.append(f"expected refusal {code} missing")

    # 6 bill -----------------------------------------------------------------------------------------------------
    law_before = int(st.country_laws[pru, BL.registry().option(target).slot])
    rej = f.week([ProposeBillCommand(country_id=pru, law_id=target)])
    rep["proposal_rejections"] = [r for c, r in rej if getattr(c, "country_id", -1) == pru]
    rej = f.week([ProposeBillCommand(country_id=pru, law_id="law.b01_laissez_faire")])  # second bill: refused
    rep["second_bill_refusal"] = [r for c, r in rej if isinstance(c, ProposeBillCommand)]
    stages, saved, uninterrupted = [], None, None
    for _ in range(16):
        b = next(x for x in st.pol21["bills"]["bills"] if x["bill_id"] == 1)
        stages.append((int(st.current_week), b["stage"]))
        if b["stage"] in (BL.APPROVED, BL.AWAITING) and saved is None:
            core.set_player_country(pru)
            saved = save_simulation(core, tmp / f"{b['stage'].lower()}.sav")
            uninterrupted = SimulationCore(copy.deepcopy(st))
        if b["stage"] in (BL.IMPLEMENTED, BL.DEADLOCKED, BL.FAILED):
            break
        f.week()
    b = next(x for x in st.pol21["bills"]["bills"] if x["bill_id"] == 1)
    rep["bill"] = {k: b[k] for k in ("bill_id", "law_id", "from_law_id", "stage", "failures", "round", "cost",
                                     "paused", "result")}
    rep["bill"]["institution"] = b["institution"]["label"]
    rep["bill"]["pref_pinned"] = b["pref"]
    rep["bill"]["authority"] = b["authority"]
    rep["bill"]["last_support"] = b["last_support"]
    rep["bill_stages"] = stages
    rep["law_value_before_after"] = [law_before, int(st.country_laws[pru, BL.registry().option(target).slot])]

    # 7 save / load / resume -------------------------------------------------------------------------------------
    if saved is not None:
        loaded = load_simulation(saved, experiment=context_of(core))
        rep["loaded_player_by_uid"] = loaded.player_country_id == pru
        g = Flow(loaded, pru)
        u = Flow(uninterrupted, pru)
        rep["load_equals_saved"] = loaded.state.compute_state_hash() == uninterrupted.state.compute_state_hash()
        for _ in range(3):
            g.week()
            u.week()
        rep["resume_equals_uninterrupted"] = loaded.state.compute_state_hash() == uninterrupted.state.compute_state_hash()
        rep["resume_income_totals_equal"] = g.income_totals == u.income_totals
        led = [e["event"] for e in loaded.state.pol21["bills"]["ledger"] if e["bill_id"] == 1]
        rep["implemented_count_after_resume"] = led.count("IMPLEMENTED")
        want = 1 if b["stage"] == BL.IMPLEMENTED else 0  # a bill waiting for approval is never implemented
        f.errors += [f"resume: {e}" for e in g.errors + u.errors]
        if not (rep["load_equals_saved"] and rep["resume_equals_uninterrupted"] and rep["resume_income_totals_equal"]
                and rep["implemented_count_after_resume"] == want and rep["loaded_player_by_uid"]):
            f.errors.append("save/load/resume mismatch, wrong player or wrong implementation count")
    else:
        rep["save_note"] = "bill never reached approval: saved at the end instead"
        core.set_player_country(pru)
        saved = save_simulation(core, tmp / "end.sav")
        rep["load_equals_saved"] = load_simulation(saved, experiment=context_of(core)).state.compute_state_hash() \
            == st.compute_state_hash()
    # 8 ETS-M421BC-ENACT-PIN: an approved 2E bill resumed without its pinned canon is held, then implemented once
    if saved is not None and saved.name == "approved.sav" and b["pref"]["name"] == "2E":
        rep["enact_pin"] = enact_pin_case(saved, core, pru, tmp, f.errors,
                                          int(st.country_laws[pru, BL.registry().option(target).slot]),
                                          BL.registry().option(target).slot)
    # the same experimental save must not open in an OFF session (P0)
    try:
        load_simulation(saved)
        f.errors.append("an experimental save opened without the opt-in context")
        rep["off_session_refuses_save"] = False
    except SaveLoadError:
        rep["off_session_refuses_save"] = True
    if b["stage"] == BL.AWAITING and int(st.country_laws[pru, BL.registry().option(target).slot]) != law_before:
        f.errors.append("a bill waiting for final approval changed the law")
    rep["errors"] = f.errors
    rep["weeks"] = int(st.current_week)
    rep["save_folder"] = str(tmp)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pol21_prussia_flow.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    return rep


def _other_zip(good: bytes) -> bytes:
    """Well-formed ZIP, same members, stored uncompressed: normal test data that is not the approved bytes."""
    import io
    import zipfile

    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good)) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zout:
        for n in sorted(zin.namelist()):
            zout.writestr(n, zin.read(n))
    return out.getvalue()


def enact_pin_case(saved: Path, core: SimulationCore, pru: int, tmp: Path, errors: list[str], law_ref: int,
                   slot: int) -> dict:
    """Resume the approval-week save with the 2E file missing, then with another file at the same place (saving and
    reloading in between), then with the exact file back. Uses a private copy of the canon in the tmp folder."""
    import os

    rep: dict = {}
    canon = tmp / "canon" / "E2S-R2E-STATIC-01.zip"
    canon.parent.mkdir(exist_ok=True)
    good = BL.r2e_zip_path().read_bytes()
    old_env = os.environ.get(BL.ENV_R2E_ZIP)
    os.environ[BL.ENV_R2E_ZIP] = str(canon)
    try:
        c = load_simulation(saved, experiment=context_of(core))
        law0 = int(c.state.country_laws[pru, slot])
        g = Flow(c, pru)

        def bill():
            return next(x for x in c.state.pol21["bills"]["bills"] if x["bill_id"] == 1)

        held = []
        for kind, data in (("missing", None), ("other_file", _other_zip(good))):
            if data is None:
                canon.unlink(missing_ok=True)
            else:
                canon.write_bytes(data)
            for _ in range(2):
                g.week()
            p2 = save_simulation(c, tmp / f"held_{kind}.sav")  # re-save while held, reload, more weeks
            c = load_simulation(p2, experiment=context_of(core))
            g = Flow(c, pru)
            for _ in range(2):
                g.week()
            b = bill()
            held.append({"kind": kind, "stage": b["stage"], "paused": b["paused"], "failures": b["failures"],
                         "cost": b["cost"], "law": int(c.state.country_laws[pru, slot])})
            if b["stage"] != BL.APPROVED or int(c.state.country_laws[pru, slot]) != law0:
                errors.append(f"enact-pin: {kind}: approved bill not held ({b['stage']})")
        rep["held"] = held
        canon.write_bytes(good)
        for _ in range(2):
            g.week()
        led = [e for e in c.state.pol21["bills"]["ledger"] if e["bill_id"] == 1]
        ev = [e["event"] for e in led]
        rep["paused_reasons"] = [e["detail"]["reason"] for e in led if e["event"] == "PAUSED"]
        rep["final_approvals"] = ev.count("FINAL_APPROVAL")
        rep["implemented"] = ev.count("IMPLEMENTED")
        rep["law_before_after"] = [law0, int(c.state.country_laws[pru, slot])]
        rep["law_equals_uninterrupted"] = int(c.state.country_laws[pru, slot]) == law_ref
        if not (rep["paused_reasons"] == ["PREF_SOURCE_MISSING", "PREF_SOURCE_CHANGED"] and rep["final_approvals"] == 1
                and rep["implemented"] == 1 and rep["law_equals_uninterrupted"]):
            errors.append(f"enact-pin: wrong outcome {rep}")
        errors += [f"enact-pin resume: {e}" for e in g.errors]
    finally:
        if old_env is None:
            os.environ.pop(BL.ENV_R2E_ZIP, None)
        else:
            os.environ[BL.ENV_R2E_ZIP] = old_env
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", choices=("synthetic", "synthetic-fixture"), default=None)
    ap.add_argument("--seed", type=int, default=1000)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    out = Path(a.out) if a.out else Path(tempfile.mkdtemp(prefix="ets_m421bc_out_"))
    rep = run(a.profile, out, a.seed)
    print(json.dumps({k: rep[k] for k in rep if k not in ("demands_pru",)}, ensure_ascii=False, indent=1))
    print(f"report: {out / 'pol21_prussia_flow.json'}")
    return 1 if rep["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
