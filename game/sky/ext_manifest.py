"""Strict list of the external SPK orbit files the extended sky may open: official sources and local derivatives.

``assets/sky/s32_ext_manifest.json`` names every satellite, Pluto/Charon and Bennu file by role:

* ``source``: the official file as published (URL, bytes, MD5 where NAIF publishes one), the (target, centre) pairs
  and the coverage of its *published header* (NAIF ``aa_summaries.txt``), which of those pairs the adapter uses, and
  the planetary ephemeris the relative orbits were made with. ``full_file`` says what was NOT verified (the whole file
  was not read here).
* ``derivative``: a local file made from one source with NAIF SPKSUB (SPK type 2 kept, segments of some targets
  only). It records its parent, the recipe (bodies, window), the review that compared it with the parent, and, once
  pinned, its exact bytes and SHA-256. ``status: "hold"`` means it is never opened: the reason is given instead.

Nothing here is a tolerance: sizes, hashes and pairs must be equal. A file not listed is not opened. The Horizons
small-body files have no fixed hash and are checked by body and orbit solution (``generated``). The planetary centres
(system barycentres 4..9, the Sun) always come from DE440; a centre carried inside a source file is never read.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "assets" / "sky" / "s32_ext_manifest.json"
SCHEMA = "ets.sky.s32_ext_manifest/1"
WINDOW = ("1836-01-01", "2101-01-01")  # the validated game window, TDB
_HEX = {"md5": re.compile(r"[0-9a-f]{32}"), "sha256": re.compile(r"[0-9a-f]{64}")}


class ManifestError(ValueError):
    pass


def load(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or MANIFEST_PATH).read_text(encoding="utf-8"))


def _pairs(v) -> set[tuple[int, int]]:
    return {(int(a), int(b)) for a, b in v}


def orbit_files(cat: dict) -> dict[str, dict]:
    """File title -> {key, pairs} for every catalogue orbit source that is one official file (not Horizons)."""
    out: dict[str, dict] = {}
    for b in cat["bodies"]:
        key = b["orbit"]["source"]
        if key == "horizons":
            continue
        row = out.setdefault(cat["sources"][key]["title"], {"key": key, "pairs": set()})
        row["pairs"].add((b["naif_id"], b["orbit"]["center_naif_id"]))
    return out


def problems(man: dict, cat: dict) -> list[str]:
    """Every way the manifest fails to describe the catalogue's files exactly. Empty means usable."""
    out: list[str] = []
    if man.get("schema") != SCHEMA:
        return [f"schema {man.get('schema')!r}, expected {SCHEMA!r}"]
    files = man.get("files", {})
    want = orbit_files(cat)
    sources = {n: f for n, f in files.items() if f.get("role") == "source"}
    if set(sources) != set(want):
        out.append(f"sources {sorted(sources)} differ from the catalogue's orbit files {sorted(want)}")
    for name, f in files.items():
        role = f.get("role")
        if role not in ("source", "derivative"):
            out.append(f"{name}: role {role!r}")
            continue
        if f.get("data_type") != 2 or f.get("frame") != 1:
            out.append(f"{name}: only SPK type 2 in frame 1 is listed")
        header, used = _pairs(f.get("header_pairs", [])), _pairs(f.get("used_pairs", []))
        if not used or not used <= header:
            out.append(f"{name}: used pairs {sorted(used)} are not all in the header {sorted(header)}")
        if role == "source":
            w = want.get(name)
            if w is None:
                continue
            k = cat["sources"][w["key"]].get("kernel", {})
            if f.get("catalogue_source") != w["key"]:
                out.append(f"{name}: catalogue_source {f.get('catalogue_source')!r}, the catalogue uses {w['key']!r}")
            for field in ("bytes", "md5"):
                if f.get(field) != k.get(field):
                    out.append(f"{name}: {field} {f.get(field)!r}, the catalogue has {k.get(field)!r}")
            if f.get("url") != cat["sources"][w["key"]].get("url"):
                out.append(f"{name}: url differs from the catalogue")
            if f.get("header_coverage_tdb") != k.get("coverage_tdb"):
                out.append(f"{name}: coverage {f.get('header_coverage_tdb')} differs from the catalogue")
            if f.get("relative_planetary_ephemeris") != k.get("planetary_ephemeris"):
                out.append(f"{name}: planetary ephemeris differs from the catalogue")
            if used != w["pairs"]:
                out.append(f"{name}: used pairs {sorted(used)}, the catalogue needs {sorted(w['pairs'])}")
            a, z = f.get("header_coverage_tdb") or ("9999", "0000")
            if f.get("covers_game_window") is not (a <= WINDOW[0] and z >= WINDOW[1]):
                out.append(f"{name}: covers_game_window {f.get('covers_game_window')!r} but the header says {a}..{z}")
            if not str(f.get("full_file", "")).startswith(("unverified", "verified")):
                out.append(f"{name}: full_file must say what was verified")
        else:
            parent = sources.get(f.get("derived_from", ""))
            if parent is None:
                out.append(f"{name}: derived_from {f.get('derived_from')!r} is not a listed source")
                continue
            recipe = f.get("recipe") or {}
            bodies = {int(v) for v in recipe.get("bodies", [])}
            from_parent = {p for p in _pairs(parent.get("header_pairs", [])) if p[0] in bodies}
            if not bodies or header != from_parent:
                out.append(f"{name}: header {sorted(header)} is not the parent's pairs of bodies {sorted(bodies)}")
            if used != _pairs(parent.get("used_pairs", [])) & header or used != header:
                out.append(f"{name}: a derivative holds exactly the pairs it is used for")
            if f.get("relative_planetary_ephemeris") != parent.get("relative_planetary_ephemeris"):
                out.append(f"{name}: planetary ephemeris differs from its parent")
            if list(recipe.get("must_cover_tdb", [])) != list(WINDOW):
                out.append(f"{name}: must cover the game window {WINDOW}")
            status = f.get("status")
            if status == "pinned":
                if not (isinstance(f.get("bytes"), int) and f["bytes"] > 0):
                    out.append(f"{name}: pinned without its size")
                if not _HEX["sha256"].fullmatch(str(f.get("sha256"))):
                    out.append(f"{name}: pinned without its SHA-256")
                if not (recipe.get("begin_tdb") and recipe.get("end_tdb")):
                    out.append(f"{name}: pinned without the SPKSUB begin/end it was made with")
            elif status == "hold":
                if not f.get("hold_reason"):
                    out.append(f"{name}: on hold without a reason")
                if f.get("bytes") is not None or f.get("sha256") is not None:
                    out.append(f"{name}: on hold but carries a size or hash; pin it or clear them")
            else:
                out.append(f"{name}: status {status!r}, expected 'pinned' or 'hold'")
        for field, rx in _HEX.items():
            if f.get(field) is not None and not rx.fullmatch(str(f[field])):
                out.append(f"{name}: {field} {f[field]!r} is not a lowercase hex digest")
    return out


def checked(man: dict, cat: dict) -> dict:
    p = problems(man, cat)
    if p:
        raise ManifestError("; ".join(p))
    return man


def derivatives_of(man: dict, source_name: str) -> list[tuple[str, dict]]:
    """Derivatives of one source, in manifest order (that order is the load priority after the source itself)."""
    return [(n, f) for n, f in man["files"].items() if f["role"] == "derivative" and f["derived_from"] == source_name]
