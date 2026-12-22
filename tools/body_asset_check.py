"""External body models (ETS-GFX-S10-41-ASSEMBLY-01): check, draft and ID-table tool. The model folder is only read.

    python tools/body_asset_check.py check --root <folder> [--manifest <file>] [--json <out>]
    python tools/body_asset_check.py draft --root <folder> --out <file outside the folder>
    python tools/body_asset_check.py ids [--write]     # assets/bodies/body_asset_ids.json from main's own files

``draft`` writes a manifest from what the files themselves say. It confirms nothing: id_status is PROPOSED, rights are
UNCONFIRMED and whatever a file does not say stays null, so a draft is never usable until a person fills it in.
Reports hold names relative to the folder, never the folder's own path. Exit code 0: all 126 files usable.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.body_assets import contract as C  # noqa: E402
from game.body_assets.glb import GlbError, read_info  # noqa: E402
from game.body_assets.validate import embedded_unit, validate  # noqa: E402

SCENE = "assets/engine1/earthtospace_scene.json"
CATALOG = "assets/maps/provinces/catalog.json"
ASTEROIDS = "assets/maps/asteroids/index.json"


# ---------------------------------------------------------------------- ids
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
        rows.append((b, m["source"]["ko"], ASTEROIDS, m["radius_km"] * 1000.0, "area_equivalent", 0.0))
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
                    "not say more. pack: only where the pack's own document names the body. lods: size and SHA-256 "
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
def draft_manifest(root: Path) -> dict:
    table = C.body_table()
    models: dict = {}
    for path in sorted(root.rglob("*")):
        if path.suffix.lower() != ".glb" or not path.is_file():
            continue
        rel = path.relative_to(root)
        data = path.read_bytes()
        try:
            e = read_info(data).extras
        except GlbError:
            e = {}
        name = str(e.get("body", "")).strip().casefold()
        key = name or rel.as_posix()
        pack = rel.parts[0] if rel.parts[0] in C.PACK_METRES_PER_UNIT else None
        km = {k: e.get(k) for k in ("equatorial_km", "mean_km", "fit_radius_km")}
        row = models.setdefault((pack, key), {
            "body_id": name if name in table else None, "id_status": "PROPOSED", "source_key": e.get("temporary_key"),
            "revision_status": None, "pack": pack, "metres_per_unit": embedded_unit(e), "axes": None,
            "equatorial_radius_m": _m(km["equatorial_km"]), "representative_radius_m": _m(km["mean_km"]),
            "framing_radius_m": _m(km["fit_radius_km"]), "rights_id": pack, "lods": []})
        lod = e.get("lod")
        row["lods"].append({"lod": lod if lod in C.GLB_LODS and not isinstance(lod, bool) else None,
                            "file": rel.as_posix(), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    rights = {}
    for pack in C.PACK_METRES_PER_UNIT:
        docs = sorted(p for p in (root / pack).rglob("*") if p.is_file() and "THIRD_PARTY" in p.name.upper()
                      and "provenance" not in p.relative_to(root).parts) if (root / pack).is_dir() else []
        one = docs[0] if len(docs) == 1 else None
        rights[pack] = {"status": "UNCONFIRMED", "license_id": None, "credit": None, "redistribution": "NOT_APPROVED",
                        "third_party_doc": {"file": one and one.relative_to(root).as_posix(),
                                            "sha256": one and hashlib.sha256(one.read_bytes()).hexdigest()}}
    return {"schema": C.SCHEMA, "assembly_id": C.ASSEMBLY_ID, "glb_lod_order": C.LOD_ORDER, "rights": rights,
            "models": [models[k] for k in sorted(models, key=str)]}


def _m(km):
    return km * 1000.0 if isinstance(km, (int, float)) and not isinstance(km, bool) else None


def _write(root: Path, out: Path, doc: dict) -> None:
    if out.resolve().is_relative_to(root.resolve()):
        raise SystemExit("the output must be outside the model folder: originals are never changed")
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def draft(args) -> int:
    doc = draft_manifest(args.root)
    _write(args.root, args.out, doc)
    print(f"{len(doc['models'])} models, {sum(len(m['lods']) for m in doc['models'])} files; "
          f"{sum(m['body_id'] is None for m in doc['models'])} without a body ID. Nothing is confirmed yet.")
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
