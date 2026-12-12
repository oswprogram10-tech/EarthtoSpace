"""Differential BE-02 audit: mutate shipped scenarios, compare checker verdict with the real loader.

Usage: python -I be02_diff.py <worktree> <out.json>
Classes: expected 'FAIL' when the loader raises OR silently resolves a reference to something
other than what the field names (dangling / misresolved), 'PASS' when the loader resolves it as written.
"""
import copy, json, sys, tempfile, traceback
from pathlib import Path
WT = Path(sys.argv[1]); sys.path.insert(0, str(WT))
from tools.check_scenario_refs import check_refs
from game.core.loader import load_scenario_into_state

base = {n: json.loads((WT / f"data/{n}.json").read_text()) for n in ("scenario_2035", "scenario_1957", "scenario_1836", "m1_scenario")}

def reg(d, code=None, i=None):
    if code: return next(r for r in d["regions"] if r["code"] == code)
    return d["regions"][i]

CASES = []
def case(name, scen, expect, mut, note=""):
    CASES.append((name, scen, expect, mut, note))

# --- country references
case("region_owner_neg1", "scenario_2035", "FAIL", lambda d: reg(d, i=0).__setitem__("owner_country", -1))
case("region_owner_unknown_code", "scenario_2035", "FAIL", lambda d: reg(d, i=0).__setitem__("owner_country", "ZZZ"))
case("region_owner_ext_id_valid", "scenario_2035", "PASS", lambda d: reg(d, i=0).__setitem__("owner_country", d["countries"][2]["id"]))
case("subject_of_unknown_tag", "scenario_2035", "FAIL", lambda d: d["countries"][1].__setitem__("subject_of", "ZZZ"))
case("subject_of_valid_tag", "scenario_2035", "PASS", lambda d: d["countries"][1].__setitem__("subject_of", d["countries"][0]["code"]))
def fwd(d):
    for i, c in enumerate(d["countries"]): c["id"] = 100 + i
    d["countries"][0]["subject_of"] = 103
case("subject_of_forward_ext_id", "scenario_2035", "FAIL", fwd)
def back(d):
    for i, c in enumerate(d["countries"]): c["id"] = 100 + i
    d["countries"][3]["subject_of"] = 100
case("subject_of_backward_ext_id", "scenario_2035", "PASS", back)
case("country_id_numeric_string", "scenario_2035", "PASS", lambda d: d["countries"][0].__setitem__("id", str(d["countries"][0]["id"])), "loader int() accepts")
case("corp_hq_unknown", "scenario_2035", "FAIL", lambda d: d["corps"][0].__setitem__("hq_country", "ZZZ"))
case("market_owner_unknown", "scenario_2035", "FAIL", lambda d: d["markets"][0].__setitem__("owner_country", "ZZZ"))
# --- markets
case("region_market_unknown_code", "scenario_2035", "FAIL", lambda d: reg(d, i=0).__setitem__("market", "ZZZ"))
case("region_market_out_of_range_int", "scenario_2035", "FAIL", lambda d: reg(d, i=0).__setitem__("market", 99))
case("markets_empty_default", "m1_scenario", "FAIL", lambda d: (d.__setitem__("markets", []), [r.pop("market", None) for r in d["regions"]]))
# --- buildings / pops
def bowner(d, val):
    for r in d["regions"]:
        for b in r.get("buildings", []):
            b["owner"] = val; return
case("bldg_owner_country_unknown", "scenario_2035", "FAIL", lambda d: bowner(d, {"type": "COUNTRY", "country": "ZZZ"}))
case("bldg_owner_pop_unknown", "scenario_2035", "FAIL", lambda d: bowner(d, {"type": "POP", "pop_id": 987654321}))
case("bldg_owner_corp_oob", "scenario_2035", "FAIL", lambda d: bowner(d, {"type": "CORP", "index": 9}))
case("bldg_owner_pop_id_string", "scenario_2035", "PASS", lambda d: bowner(d, {"type": "POP", "pop_id": str(reg(d, i=0)["pops"][0]["id"])}), "loader int() accepts")
case("bldg_owner_encoded_bad_kind", "scenario_2035", "FAIL", lambda d: bowner(d, (7 << 56) | 0))
case("bldg_owner_encoded_ok", "scenario_2035", "PASS", lambda d: bowner(d, (1 << 56) | 0))
case("bldg_owner_negative_int", "scenario_2035", "FAIL", lambda d: bowner(d, -1))
def dup_pop(d):
    r = reg(d, i=0); r["pops"][1]["id"] = r["pops"][0]["id"]
case("pop_id_duplicate", "scenario_2035", "FAIL", dup_pop)
def unsorted_regions(d):
    d["regions"].reverse()
case("regions_reversed_order", "scenario_2035", "PASS", unsorted_regions)
def pops_no_ids_with_owner(d):
    for r in d["regions"]:
        for p in r.get("pops", []): p.pop("id", None)
    # owner pop_id 0 = first pop row after stable sort in loader region order
    bowner(d, {"type": "POP", "pop_id": 0})
case("pops_default_ids_owner_row0", "scenario_2035", "PASS", pops_no_ids_with_owner)
def regions_reverse_default_ids(d):
    d["regions"].reverse()
    for r in d["regions"]:
        for p in r.get("pops", []): p.pop("id", None)
    bowner(d, {"type": "POP", "pop_id": 0})
case("regions_reversed_default_pop_ids", "scenario_2035", "PASS", regions_reverse_default_ids)
# --- edges / overrides / leases
case("edge_from_unknown", "scenario_2035", "FAIL", lambda d: d["edges"][0].__setitem__("from", "ZZZ"))
case("law_override_unknown_region", "scenario_1836", "FAIL", lambda d: d["law_overrides"][0].__setitem__("region", "ZZZ"))
case("law_override_unknown_category", "scenario_1836", "FAIL", lambda d: d["law_overrides"][0].__setitem__("category", "lawcat.zzz"), "registry ref, out of BE-02 scope?")
case("lease_unknown_lessee", "scenario_2035", "FAIL", lambda d: d.__setitem__("initial_leases", [{"lessee_country": "ZZZ", "host_country": d["countries"][0]["code"], "host_region": reg(d, i=0)["code"]}]))
case("lease_unknown_region", "scenario_2035", "FAIL", lambda d: d.__setitem__("initial_leases", [{"lessee_country": d["countries"][1]["code"], "host_country": d["countries"][0]["code"], "host_region": "ZZZ"}]))
case("lease_valid", "scenario_2035", "PASS", lambda d: d.__setitem__("initial_leases", [{"lessee_country": d["countries"][1]["code"], "host_country": d["countries"][0]["code"], "host_region": reg(d, i=0)["code"]}]))
# --- geography (1836)
case("geo_map_id_null", "scenario_1836", "FAIL", lambda d: d["geography"].__setitem__("map_id", None))
case("geo_map_id_wrong", "scenario_1836", "FAIL", lambda d: d["geography"].__setitem__("map_id", "nope"))
def geo_unknown_region(d):
    k = next(iter(d["geography"].get("region_states") or d["geography"]["region_provinces"]))
    blk = "region_states" if d["geography"].get("region_states") else "region_provinces"
    d["geography"][blk]["ZZZ"] = d["geography"][blk].pop(k)
case("geo_unknown_region", "scenario_1836", "FAIL", geo_unknown_region)
def anchor_wrong_region(d):
    rs = [r for r in d["regions"] if any("anchor" in b for b in r.get("buildings", []))]
    a = next(b for b in rs[0]["buildings"] if "anchor" in b); bb = next(b for b in rs[1]["buildings"] if "anchor" in b)
    a["anchor"] = dict(bb["anchor"])
case("anchor_other_region", "scenario_1836", "FAIL", anchor_wrong_region)
# --- map markers (consumed by UI capital lookup, not validated by loader)
case("marker_region_unknown", "scenario_1836", "FAIL", lambda d: d["map_markers"][0].__setitem__("region", "ZZZ"), "UI capital_regions dangling")
case("marker_owner_unknown", "scenario_1836", "FAIL", lambda d: d["map_markers"][0].__setitem__("owner", "ZZZ"), "UI silently drops capital")
case("marker_province_not_on_map", "scenario_1836", "FAIL", lambda d: d["map_markers"][0].__setitem__("province_uid", 99999999))
def marker_province_other_region(d):
    m0, m1 = d["map_markers"][0], d["map_markers"][1]
    m0["province_uid"] = m1["province_uid"]
case("marker_province_other_region", "scenario_1836", "FAIL", marker_province_other_region)

results = []
for name, scen, expect, mut, note in CASES:
    d = copy.deepcopy(base[scen]); mut(d)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / f"{scen}.json"; p.write_text(json.dumps(d))
        try:
            issues = check_refs(d, p)
        except Exception as e:
            issues = [{"reason": f"CHECKER_CRASH {type(e).__name__}: {e}"}]
        try:
            load_scenario_into_state(p, seed=42); loader = "loads"
        except Exception as e:
            loader = f"raises {type(e).__name__}: {str(e)[:120]}"
    got = "FAIL" if issues else "PASS"
    cls = "OK" if got == expect else ("FALSE_NEGATIVE" if expect == "FAIL" else "FALSE_POSITIVE")
    results.append({"case": name, "scenario": scen, "expected": expect, "checker": got, "class": cls,
                    "loader": loader, "issues": [i.get("reason") for i in issues][:4], "note": note})
json.dump(results, open(sys.argv[2], "w"), indent=1)
for r in results:
    print(f"{r['class']:15s} {r['case']:36s} chk={r['checker']} exp={r['expected']} loader={r['loader'][:70]} {r['issues'][:2]}")
