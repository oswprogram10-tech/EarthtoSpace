"""Extra BE-02 v2 (pop_model_version 2) ordering counterexamples: checker pop_id defaults vs loader rows."""
import copy, json, sys, tempfile
from pathlib import Path
WT = Path(sys.argv[1]); sys.path.insert(0, str(WT))
from tools.check_scenario_refs import check_refs
from game.core.loader import load_scenario_into_state
from game.core.constants import decode_owner_entity_id
base = json.loads((WT / "data/scenario_1836.json").read_text())

def variant(rev, uid_shift, drop_ids):
    d = copy.deepcopy(base)
    if rev: d["regions"].reverse()
    if uid_shift:  # explicit uids that invert crc order for 3 regions
        for k, r in enumerate(d["regions"][:3]): r["uid"] = 10 + k
    if drop_ids:
        for r in d["regions"]:
            for p in r.get("pops", []): p.pop("id", None)
    return d

out = []
for rev in (False, True):
    for shift in (False, True):
        d = variant(rev, shift, True)
        # pick a target pop row: the checker's view of pop id k must be the loader's row k
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "s.json"
            for target in (0, 7, 123):
                dd = copy.deepcopy(d)
                b = next(b for r in dd["regions"] for b in r.get("buildings", []))
                b["owner"] = {"type": "POP", "pop_id": target}
                p.write_text(json.dumps(dd))
                issues = check_refs(dd, p)
                st = load_scenario_into_state(p, seed=42)
                # loader: owner of the building we changed
                bi = int(next(i for i in range(len(st.bldg_id)) if int(st.bldg_id[i]) == int(b["id"])))
                kind, row = decode_owner_entity_id(int(st.bldg_owner_entity_id[bi]))
                out.append({"reversed": rev, "explicit_uids": shift, "pop_id": target, "checker_issues": [i["reason"] for i in issues],
                            "loader_row": row, "loader_pop_id_at_row": int(st.pop_id[row]),
                            "ok": (not issues) and int(st.pop_id[row]) == target})
json.dump(out, open(sys.argv[2], "w"), indent=1)
for o in out: print(o)
