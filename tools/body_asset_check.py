"""External body models (ETS-GFX-S10-41-ASSEMBLY-01): check, draft and ID-table tool. The model folder is only read.

    python tools/body_asset_check.py check --root <folder> [--manifest <file>] [--json <out>]
    python tools/body_asset_check.py draft --root <folder> --out <file outside the folder>
    python tools/body_asset_check.py ids [--write]     # assets/bodies/body_asset_ids.json from main's own files

``draft`` writes a manifest from what the files themselves say: 42 rows in main's order, the three levels of a body
kept together, names that are not exactly an ID listed apart. It confirms nothing: id_status is PROPOSED or
UNMATCHED, rights are UNCONFIRMED (on hold when a pack has two documents) and whatever a file does not say stays
null, so a draft is never usable until a person fills it in.
Reports hold names relative to the folder, never the folder's own path. Exit code 0: all 126 files usable.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.body_assets import contract as C  # noqa: E402
from game.body_assets.glb import GlbError, read_info  # noqa: E402
from game.body_assets.validate import (IRREGULAR_TOL, SPHERE_TOL, embedded_unit, km_to_m, unit_problem,  # noqa: E402
                                       validate)

SCENE = "assets/engine1/earthtospace_scene.json"
CATALOG = "assets/maps/provinces/catalog.json"
ASTEROIDS = "assets/maps/asteroids/index.json"


# ---------------------------------------------------------------------- ids
EQUIV_TOL_M = 0.001  # P0: the registered radius must be one of the two equivalent radii of the mesh within this


def mesh_equivalent_radii_m(npz_path: Path, triangles_key: str) -> tuple[float, float]:
    """(area-equivalent, volume-equivalent) radius in metres of a closed triangle mesh (vertices in km), computed
    directly from its triangles: sqrt(A / 4 pi) and (3 |V| / 4 pi)^(1/3), V by the divergence theorem."""
    import numpy as np

    with np.load(npz_path) as z:
        v = z["vertices_km"].astype(np.float64)
        t = z[triangles_key].astype(np.int64)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    area = 0.5 * float(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum())
    vol = abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum())) / 6.0
    return (area / (4.0 * np.pi)) ** 0.5 * 1000.0, (3.0 * vol / (4.0 * np.pi)) ** (1.0 / 3.0) * 1000.0


def equivalent_kind(body: str, radius_m: float, area_m: float, volume_m: float) -> str:
    """Which equivalent radius ``radius_m`` is. Exactly one must agree within EQUIV_TOL_M; otherwise there is no
    evidence and the table is not written (a person decides, nothing is guessed)."""
    a, v = abs(radius_m - area_m) <= EQUIV_TOL_M, abs(radius_m - volume_m) <= EQUIV_TOL_M
    if a == v:
        raise ValueError(f"{body}: radius {radius_m:.3f} m is {'both' if a else 'neither'} the area-equivalent "
                         f"{area_m:.3f} m and the volume-equivalent {volume_m:.3f} m (tolerance {EQUIV_TOL_M} m)")
    return "area_equivalent" if a else "volume_equivalent"


def asteroid_radius_kind(body: str, radius_m: float) -> str:
    """P0: the asteroid index rows were all labelled area_equivalent; their mesh says which they are."""
    folder = ROOT / "assets/maps/asteroids" / body
    return equivalent_kind(body, radius_m, *mesh_equivalent_radii_m(folder / "surface_provinces.npz", "triangles"))


def build_ids(known: dict | None = None) -> dict:
    """The 42 IDs exactly as main spells them. ``known``: body -> {"pack", "lods"} kept from the present table."""
    def load(p):
        return json.loads((ROOT / p).read_text(encoding="utf-8"))

    scene, rows = load(SCENE), []
    for b, v in scene["bodies"].items():
        rows.append((b, scene["labels_ko"][b], SCENE, v["radius_m"], "equatorial" if v.get("flattening") else "mean",
                     v.get("flattening") or 0.0))
    for b, v in load(CATALOG).items():
        m = load(f"assets/maps/provinces/{b}/surface_runtime_manifest.json")
        kind = "mean"
        if m.get("shape") == "triaxial approximation":
            kind = "volume_equivalent"
        elif "surface-area" in m.get("radius_definition", ""):
            kind = "area_equivalent"
        rows.append((b, v["title"], CATALOG, m["radius_km"] * 1000.0, kind, 0.0))
    for b in load(ASTEROIDS)["bodies"]:
        m = load(f"assets/maps/asteroids/{b}/surface_runtime_manifest.json")
        r = m["radius_km"] * 1000.0
        rows.append((b, m["source"]["ko"], ASTEROIDS, r, asteroid_radius_kind(b, r), 0.0))
    known = known or {}
    out = []
    for b, ko, src, r, kind, f in rows:
        k = known.get(b, {})
        lods = k.get("lods", {})
        out.append({"body_id": b, "name_ko": ko, "source": src, "radius_m": round(r, 3), "radius_kind": kind,
                    "flattening": f, "pack": k.get("pack"), "lods": {str(n): lods.get(str(n)) for n in C.GLB_LODS}})
    return {"schema": C.TABLE_SCHEMA, "assembly_id": C.ASSEMBLY_ID,
            "note": "Metadata only; no model, texture or link is in git. IDs and radii come from the source files "
                    "named here (tools/body_asset_check.py ids). radius_kind mean: a round body; the source file does "
                    "not say more. area_equivalent / volume_equivalent: the radius of the sphere with the same "
                    "surface area / volume as the source shape model (asteroid rows: recomputed from the mesh "
                    "triangles, agreement within 0.001 m). pack: only where the pack's own document names the body. lods: size and SHA-256 "
                    "only of files somebody opened in this project; null = not checked.",
            "bodies": out}


def ids(args) -> int:
    path = ROOT / C.TABLE_PATH
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"bodies": []}
    new = build_ids({b["body_id"]: b for b in old["bodies"]})
    if args.write:
        path.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(new['bodies'])} IDs, {'written' if args.write else 'same' if new == old else 'DIFFERENT'}")
    return 0 if args.write or new == old else 1


# ---------------------------------------------------------------------- check
def summary(rep) -> dict:
    bodies = {}
    for b in rep.table:
        lods = rep.check_files(b)
        bodies[b] = {"usable_glb_lods": list(lods), "fallback": not lods,
                     "issues": [{"code": i.code, "lod": i.lod, "text": i.text} for i in rep.issues if i.body_id == b]}
    general = [{"code": i.code, "scope": i.scope, "text": i.text} for i in rep.issues if i.body_id is None]
    known = sum(k in rep.models[b].lods for b in rep.table if b in rep.models for k in rep.table[b].known
                if k in rep.usable[b])
    return {"assembly_id": C.ASSEMBLY_ID, "bodies_expected": len(rep.table),
            "files_expected": len(rep.table) * len(C.GLB_LODS),
            "files_usable": sum(len(v["usable_glb_lods"]) for v in bodies.values()),
            "bodies_complete": sum(len(v["usable_glb_lods"]) == len(C.GLB_LODS) for v in bodies.values()),
            "bodies_fallback": sum(v["fallback"] for v in bodies.values()),
            "bytes_usable": sum(rep.models[b].lods[k].bytes for b, v in bodies.items() for k in v["usable_glb_lods"]),
            "files_also_matching_repo_record": known,
            "issue_counts": dict(sorted(collections.Counter(i.code for i in rep.issues).items())),
            "general_issues": general, "bodies": bodies}


def check(args) -> int:
    rep = validate(args.root, args.manifest or args.root / C.MANIFEST_NAME)
    s = summary(rep)
    if args.json:
        _write(args.root, args.json, s)
    print(f"files usable {s['files_usable']}/{s['files_expected']} ({s['bytes_usable'] / 1048576:.2f} MiB), "
          f"bodies complete {s['bodies_complete']}/{s['bodies_expected']}, fallback {s['bodies_fallback']}")
    print("issues", s["issue_counts"])
    for i in s["general_issues"]:
        print(f"  {i['code']}: {i['text']}")
    for b, v in s["bodies"].items():
        for i in v["issues"][:3]:
            print(f"  {b}{'' if i['lod'] is None else ' LOD%d' % i['lod']} {i['code']}: {i['text']}")
    return 0 if s["files_usable"] == s["files_expected"] else 1


# ---------------------------------------------------------------------- draft
LOD_TOKEN = re.compile(r"(?:^|[-_. ])lod[-_ ]?(\d+)$", re.IGNORECASE)
RADIUS_KEYS = (("equatorial_km", "equatorial_radius_m"), ("mean_km", "representative_radius_m"),
               ("fit_radius_km", "framing_radius_m"))


def _source(rel: Path, e: dict) -> tuple[str, int | None, str]:
    """(source name, LOD, where each came from) of one file. The name is what the file itself calls the body;
    a file that does not say is named by its file name without the LOD suffix. Nothing is translated or guessed."""
    stem = rel.stem.strip()
    m = LOD_TOKEN.search(stem)
    name_lod = int(m.group(1)) if m else None
    stem_name = stem[:m.start()] if m else stem
    said = str(e.get("body", "")).strip()
    lod = e.get("lod")
    lod = lod if lod in C.GLB_LODS and not isinstance(lod, bool) else None
    how = "file" if said else "file name"
    if lod is None:
        lod = name_lod if name_lod in C.GLB_LODS else None
    elif name_lod is not None and name_lod != lod:
        lod, how = None, how + "; LOD in the file and in its name differ"
    return said or stem_name.strip(" -_."), lod, how


def draft_manifest(root: Path) -> dict:
    """42 rows, one per main ID in the table's order, each with the files whose own body name is exactly that ID.

    Grouping: one group per (pack folder, source name), with the LOD from the file or its name, so the three
    levels of one body stay together however the files are named. Only an exact match (trimmed, letter case
    ignored) puts a group on an ID; anything else is listed under ``unassigned`` for a person. Two groups for one
    ID are not chosen between: both stay unassigned. Nothing is confirmed: id_status is PROPOSED (exact match)
    or UNMATCHED (no file), rights stay UNCONFIRMED, and a pack with more than one third-party document is put on
    hold instead of picking one."""
    table = C.body_table()
    groups: dict = {}
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() != ".glb" or not path.is_file():
            continue
        rel = path.relative_to(root)
        data = path.read_bytes()
        try:
            info = read_info(data)
            e, problem = info.extras, None
        except GlbError as exc:
            e, problem = {}, str(exc)
        name, lod, how = _source(rel, e)
        pack = rel.parts[0] if rel.parts[0] in C.PACK_METRES_PER_UNIT else None
        g = groups.setdefault((pack, name.casefold()), {"source_name": name, "pack": pack, "files": []})
        g["files"].append({"lod": lod, "file": rel.as_posix(), "bytes": len(data),
                           "sha256": hashlib.sha256(data).hexdigest(), "named_by": how,
                           "glb_problem": problem, "extras": e})
    claims = collections.defaultdict(list)
    for key, g in groups.items():
        if key[1] in table:
            claims[key[1]].append(key)
    rows, unassigned = [], []
    for b, ref in table.items():
        mine = claims.get(b, [])
        if len(mine) == 1:
            rows.append(_draft_row(b, ref, groups[mine[0]]))
        else:
            rows.append(_draft_row(b, ref, None, "two or more source groups claim this ID" if mine else ""))
    for key in sorted(groups, key=lambda k: (str(k[0]), k[1])):
        if len(claims.get(key[1], [])) != 1:
            g = groups[key]
            why = "more than one group has this name" if key[1] in claims else "no exact main ID for this name"
            unassigned.append({"source_name": g["source_name"], "pack": g["pack"], "reason": why,
                               "lods": [_lod_row(x) for x in g["files"]]})
    return {"schema": C.SCHEMA, "assembly_id": C.ASSEMBLY_ID, "glb_lod_order": C.LOD_ORDER,
            "draft": {"rows": len(rows), "files": sum(len(g["files"]) for g in groups.values()),
                      "source_groups": len(groups), "unassigned_groups": len(unassigned),
                      "note": "Nothing here is confirmed. id_match 'exact' only means the file's own body name equals "
                              "the ID; a person sets id_status CONFIRMED. Rights stay UNCONFIRMED."},
            "rights": {p: _draft_rights(root, p) for p in C.PACK_METRES_PER_UNIT},
            "models": rows, "unassigned": unassigned}


def _lod_row(x: dict) -> dict:
    row = {k: x[k] for k in ("lod", "file", "bytes", "sha256")}
    if x["glb_problem"]:
        row["glb_problem"] = x["glb_problem"]
    if x["named_by"] != "file":
        row["named_by"] = x["named_by"]
    return row


def _draft_row(b: str, ref, g: dict | None, why: str = "") -> dict:
    row = {"body_id": b, "id_status": "PROPOSED" if g else "UNMATCHED", "id_match": "exact" if g else "none",
           "source_name": g and g["source_name"], "source_key": None, "revision_status": None,
           "pack": g and g["pack"], "metres_per_unit": None, "axes": None, "equatorial_radius_m": None,
           "representative_radius_m": None, "framing_radius_m": None, "physical_radius_m": None,
           "rights_id": g and g["pack"], "lods": [], "draft_notes": [why] if why else []}
    if g is None:
        return row
    files = sorted(g["files"], key=lambda x: (x["lod"] is None, x["lod"] or 0, x["file"]))
    row["lods"] = [_lod_row(x) for x in files]
    raw_keys = [x["extras"].get("temporary_key") for x in files]
    keys = {k for k in raw_keys if isinstance(k, str)}
    row["source_key"] = keys.pop() if len(keys) == 1 else None
    if len(keys) > 1:
        row["draft_notes"].append("the levels carry different temporary keys")
    if any(k is not None and not isinstance(k, str) for k in raw_keys):
        row["draft_notes"].append("a temporary_key is not a text: left out")
    for x in files:  # numbers the files write that cannot be used: said, never written into the draft
        bad = [unit_problem(x["extras"])] + [
            f"{k} = {_shown(x['extras'][k])}" for k, _ in (*RADIUS_KEYS, ("physical_radius_km", None))
            if _number(x["extras"].get(k)) and km_to_m(x["extras"][k]) is None]
        bad = [b for b in bad if b]
        if bad:
            row["draft_notes"].append(f"LOD{x['lod']}: not a finite positive number after km -> m: "
                                      f"{'; '.join(bad)} (left for a person)")

    def agreed(what, fn):
        vals = {fn(x["extras"]) for x in files} - {None}
        if len(vals) > 1:
            row["draft_notes"].append(f"the levels disagree on {what}")
        return vals.pop() if len(vals) == 1 else None

    row["metres_per_unit"] = agreed("the unit", embedded_unit)
    for key, field in RADIUS_KEYS:
        row[field] = agreed(key, lambda e, k=key: km_to_m(e.get(k)))
    phys = agreed("physical_radius_km", lambda e: km_to_m(e.get("physical_radius_km")))
    row["physical_radius_m"] = phys
    if phys is not None:
        # a proposal only: put the physical radius where it agrees with main's reference of that kind
        if ref.radius_kind == "equatorial" and abs(phys / ref.radius_m - 1) <= SPHERE_TOL:
            row["equatorial_radius_m"] = row["equatorial_radius_m"] or phys
        elif ref.radius_kind != "equatorial" and abs(phys / ref.mean_radius_m - 1) <= (
                SPHERE_TOL if ref.radius_kind == "mean" else IRREGULAR_TOL):
            row["representative_radius_m"] = row["representative_radius_m"] or phys
        else:
            row["draft_notes"].append("physical_radius_km does not match main's radius: left for a person")
    if any(x["lod"] is None for x in files) or len({x["lod"] for x in files}) != len(files):
        row["draft_notes"].append("a level is missing or appears twice")
    return row


def _draft_rights(root: Path, pack: str) -> dict:
    folder = root / pack
    docs = sorted(p for p in folder.rglob("*") if p.is_file() and "THIRD_PARTY" in p.name.upper()
                  and "provenance" not in p.relative_to(root).parts) if folder.is_dir() else []
    cands = [{"file": p.relative_to(root).as_posix(), "bytes": p.stat().st_size,
              "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in docs]
    one = cands[0] if len(cands) == 1 else None
    rec = {"status": "UNCONFIRMED", "license_id": None, "credit": None, "redistribution": "NOT_APPROVED",
           "provenance": "SINGLE" if one else "AMBIGUOUS" if cands else "NOT_FOUND",
           "third_party_doc": {"file": one and one["file"], "sha256": one and one["sha256"]}}
    if len(cands) > 1:
        rec["hold"] = (f"{len(cands)} third-party documents"
                       f"{' with the same content' if len({c['sha256'] for c in cands}) == 1 else ''}: "
                       "none is chosen; a person picks one and sets provenance SINGLE")
        rec["third_party_doc_candidates"] = cands
    return rec


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _shown(v) -> str:
    try:
        return f"{float(v):g}"
    except OverflowError:
        return f"an integer of {v.bit_length()} bits"


def _write(root: Path, out: Path, doc: dict) -> None:
    """Strict JSON only (no NaN or Infinity): a document that cannot be written so is refused, nothing written."""
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("the output must be outside the model folder: originals are never changed")
    try:
        text = json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
    except ValueError as exc:
        raise SystemExit(f"refused: the result holds a number JSON cannot carry ({exc}); nothing was written")
    out.write_text(text, encoding="utf-8", newline="\n")


def draft(args) -> int:
    doc = draft_manifest(args.root)
    _write(args.root, args.out, doc)
    d = doc["draft"]
    print(f"{d['rows']} rows, {sum(m['id_match'] == 'exact' for m in doc['models'])} with an exact source name; "
          f"{d['files']} files in {d['source_groups']} source groups, {d['unassigned_groups']} unassigned; "
          f"rights on hold: {sorted(p for p, r in doc['rights'].items() if r.get('hold'))}. Nothing is confirmed.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--manifest", type=Path)
    p.add_argument("--json", type=Path)
    p.set_defaults(fn=check)
    p = sub.add_parser("draft")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(fn=draft)
    p = sub.add_parser("ids")
    p.add_argument("--write", action="store_true")
    p.set_defaults(fn=ids)
    args = ap.parse_args(argv)
    if getattr(args, "root", None) is not None and not args.root.is_dir():
        ap.error("--root is not a folder")
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
