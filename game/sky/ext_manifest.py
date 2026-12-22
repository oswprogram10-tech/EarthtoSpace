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

import hashlib
import json
import re
from datetime import date
from pathlib import Path

MANIFEST_PATH = Path(__file__).resolve().parents[2] / "assets" / "sky" / "s32_ext_manifest.json"
SCHEMA = "ets.sky.s32_ext_manifest/1"
WINDOW = ("1836-01-01", "2101-01-01")  # the game window in TDB, HALF-OPEN: [1836-01-01 00:00, 2101-01-01 00:00)
WINDOW_INTERVAL = "half_open"  # the end instant is outside the game (timescale refuses it), so a file need not hold it
_HEX = {"md5": re.compile(r"[0-9a-f]{32}"), "sha256": re.compile(r"[0-9a-f]{64}")}


class ManifestError(ValueError):
    pass


def load(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or MANIFEST_PATH).read_text(encoding="utf-8"))


# The published headers, transcribed from NAIF ``aa_summaries.txt`` of each folder (read 2026-10-24); Bennu from the
# segment list read by HTTP range in R1. A manifest must repeat them exactly: an extra pair would let a file pass
# that holds something the official file does not.
PUBLISHED_HEADERS: dict[str, tuple[tuple[tuple[int, int], ...], tuple[str, str]]] = {
    "mar099.bsp": (((3, 0), (4, 0), (10, 0), (399, 3), (401, 4), (402, 4), (499, 4)), ("1600-01-01", "2600-01-02")),
    "jup365.bsp": (((3, 0), (5, 0), (10, 0), (399, 3), (501, 5), (502, 5), (503, 5), (504, 5), (505, 5), (514, 5),
                    (515, 5), (516, 5), (599, 5)), ("1600-01-10", "2200-01-10")),
    "sat441.bsp": (((3, 0), (6, 0), (10, 0), (399, 3), (601, 6), (602, 6), (603, 6), (604, 6), (605, 6), (606, 6),
                    (607, 6), (608, 6), (609, 6), (612, 6), (613, 6), (614, 6), (632, 6), (634, 6), (699, 6)),
                   ("1749-12-30", "2250-01-06")),
    "ura184_part-3.bsp": (((3, 0), (7, 0), (10, 0), (399, 3), (701, 7), (702, 7), (703, 7), (704, 7), (705, 7),
                           (716, 7), (717, 7), (718, 7), (719, 7), (720, 7), (721, 7), (722, 7), (723, 7), (724, 7),
                           (799, 7), (75051, 7)), ("1600-01-04", "2399-12-17")),
    "nep098_part-1.bsp": (((3, 0), (8, 0), (10, 0), (399, 3), (801, 8), (802, 8), (803, 8), (899, 8)),
                          ("1800-01-01", "2199-12-31")),
    "plu060.bsp": (((3, 0), (9, 0), (10, 0), (399, 3), (901, 9), (902, 9), (903, 9), (904, 9), (905, 9), (999, 9)),
                   ("1800-01-02", "2199-12-30")),
    "sb-101955-118_long.bsp": (((2101955, 10),), ("1900-01-01", "2135-10-01")),
}
ANCHOR = {"file": "de440.bsp", "planetary_ephemeris": "DE440"}
TOP_KEYS = {"schema", "purpose", "redistribution", "catalogue", "anchor", "scope", "generated", "files"}
SOURCE_KEYS = {"role", "catalogue_source", "url", "bytes", "md5", "sha256", "data_type", "frame", "header_pairs",
               "header_coverage_tdb", "covers_game_window", "header_from", "used_pairs", "relative_planetary_ephemeris",
               "full_file"}
DERIVATIVE_KEYS = {"role", "derived_from", "tool", "recipe", "bytes", "md5", "sha256", "data_type", "frame",
                   "header_pairs", "used_pairs", "relative_planetary_ephemeris", "review", "status", "hold_reason"}
OPTIONAL_KEYS = {"note"}
RECIPE_KEYS = {"bodies", "must_cover_tdb", "must_cover_interval", "begin_tdb", "end_tdb"}
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")  # ASCII digits only; fullmatch, so nothing before or after


def iso_day(v) -> date | None:
    """The date if ``v`` is exactly a real ISO day "YYYY-MM-DD" (a str, no time, no spaces, no extra text), else None.
    Dates are always compared as dates: string order is not date order for a malformed day."""
    if type(v) is not str or not _DAY.fullmatch(v):
        return None
    try:
        return date(int(v[:4]), int(v[5:7]), int(v[8:10]))
    except ValueError:  # 2100-14-77, 1836-02-30
        return None


def _range_problems(where: str, v) -> list[str]:
    """[begin, end] of exact ISO days with begin before end."""
    if not (isinstance(v, list) and len(v) == 2):
        return [f"{where}: must be [begin, end]"]
    days = [iso_day(x) for x in v]
    if None in days:
        return [f"{where}: {v} is not two exact ISO dates (YYYY-MM-DD)"]
    return [] if days[0] < days[1] else [f"{where}: begin {v[0]} must be before end {v[1]}"]


def _placeholder(hexdigits: str) -> bool:
    return len(set(hexdigits)) == 1  # 000..0, fff..f: a slot left unfilled, not a digest or a commit


def catalogue_sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def recipe_days(entry: dict) -> tuple[date, date] | None:
    """The SPKSUB begin/end of a derivative as dates (half-open like the game window), None when not recorded."""
    r = entry.get("recipe") or {}
    b, e = iso_day(r.get("begin_tdb")), iso_day(r.get("end_tdb"))
    return (b, e) if b and e else None


def exact_int(v) -> bool:
    """An integer in the JSON sense: not a bool (True == 1 in Python), not 801.0."""
    return type(v) is int


def _pair_list(v) -> list[tuple[int, int]] | None:
    """The pairs if ``v`` is a list of [int, int] without repeats, in ascending order; otherwise None."""
    if not isinstance(v, list) or not all(isinstance(p, list) and len(p) == 2 and all(map(exact_int, p)) for p in v):
        return None
    out = [(p[0], p[1]) for p in v]
    return out if out == sorted(set(out)) else None


def _pairs(v) -> set[tuple[int, int]]:
    return set(_pair_list(v) or ())


def _keys(name: str, d, required: set[str], optional: set[str] = frozenset()) -> list[str]:
    if not isinstance(d, dict):
        return [f"{name}: not an object"]
    out = []
    if required - set(d):
        out.append(f"{name}: missing {sorted(required - set(d))}")
    if set(d) - required - optional:
        out.append(f"{name}: unknown keys {sorted(set(d) - required - optional)}")
    return out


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


def problems(man: dict, cat: dict, catalogue_bytes: bytes | None = None) -> list[str]:
    """Every way the manifest fails to describe the catalogue's files exactly. Empty means usable. Never raises.

    ``catalogue_bytes``: the catalogue file exactly as read (``cat`` parsed from them). When given, the manifest's
    catalogue SHA-256 must be theirs; the adapter always gives them (``checked``)."""
    try:
        out = _problems(man, cat)
        if catalogue_bytes is not None:
            c = man.get("catalogue") if isinstance(man, dict) else None
            have = catalogue_sha256(bytes(catalogue_bytes))
            if not isinstance(c, dict) or c.get("sha256") != have:
                out.append(f"catalogue: the manifest's SHA-256 {c.get('sha256') if isinstance(c, dict) else None} "
                           f"is not that of the catalogue read ({have})")
        return out
    except Exception as e:  # a malformed manifest is a problem to report, not a crash
        return [f"malformed manifest: {type(e).__name__}: {e}"]


def _problems(man: dict, cat: dict) -> list[str]:
    if not isinstance(man, dict) or man.get("schema") != SCHEMA:
        return [f"schema {man.get('schema') if isinstance(man, dict) else man!r}, expected {SCHEMA!r}"]
    out: list[str] = _keys("manifest", man, TOP_KEYS)
    if man.get("redistribution") != "NOT_APPROVED":
        out.append("redistribution must stay NOT_APPROVED")
    anchor = man.get("anchor")
    out += _keys("anchor", anchor, set(ANCHOR) | {"rule"})
    if not isinstance(anchor, dict) or {k: anchor.get(k) for k in ANCHOR} != ANCHOR:
        out.append(f"anchor must be {ANCHOR}: every centre comes from DE440, never from a file's own copy")
    c = man.get("catalogue")
    out += _keys("catalogue", c, {"path", "commit", "sha256"})
    if isinstance(c, dict):
        sha, commit = c.get("sha256"), c.get("commit")
        if not (type(sha) is str and _HEX["sha256"].fullmatch(sha) and type(commit) is str
                and re.fullmatch(r"[0-9a-f]{40}", commit)):
            out.append("catalogue: commit and sha256 must be full lowercase hex")
        elif _placeholder(sha) or _placeholder(commit):
            out.append("catalogue: commit or sha256 is a placeholder (one digit repeated), not a reference")
    g = man.get("generated")
    out += _keys("generated", g, {"role", "name", "check"})
    if isinstance(g, dict) and g.get("role") != "generated":
        out.append("generated: role must be 'generated'")
    files = man.get("files")
    if not isinstance(files, dict) or not files:
        return [*out, "files: not an object"]
    want = orbit_files(cat)
    sources = {n: f for n, f in files.items() if isinstance(f, dict) and f.get("role") == "source"}
    if set(sources) != set(want):
        out.append(f"sources {sorted(sources)} differ from the catalogue's orbit files {sorted(want)}")
    for name, f in files.items():
        role = f.get("role") if isinstance(f, dict) else None
        if role not in ("source", "derivative"):
            out.append(f"{name}: role {role!r}")
            continue
        out += _keys(name, f, SOURCE_KEYS if role == "source" else DERIVATIVE_KEYS, OPTIONAL_KEYS)
        if not (exact_int(f.get("data_type")) and f["data_type"] == 2 and exact_int(f.get("frame")) and f["frame"] == 1):
            out.append(f"{name}: only SPK type 2 in frame 1 (exact integers) is listed")
        hp, up = _pair_list(f.get("header_pairs")), _pair_list(f.get("used_pairs"))
        if hp is None or up is None:
            out.append(f"{name}: pairs must be [exact int, exact int] lists, ascending, without repeats")
            continue
        header, used = set(hp), set(up)
        if not used or not used <= header:
            out.append(f"{name}: used pairs {sorted(used)} are not all in the header {sorted(header)}")
        for field, rx in _HEX.items():
            if f.get(field) is not None and not rx.fullmatch(str(f[field])):
                out.append(f"{name}: {field} {f[field]!r} is not a lowercase hex digest")
        if role == "source":
            out += _source_problems(name, f, hp, used, want, cat)
        else:
            out += _derivative_problems(name, f, header, used, sources)
    return out


def _source_problems(name, f, hp, used, want, cat) -> list[str]:
    out: list[str] = []
    published = PUBLISHED_HEADERS.get(name)
    if published is None:
        return [f"{name}: no published header is on record for this file"]
    out += _range_problems(f"{name}: header_coverage_tdb", f.get("header_coverage_tdb"))
    if tuple(hp) != published[0]:
        out.append(f"{name}: header pairs {hp} are not the published header {list(published[0])}")
    if f.get("header_coverage_tdb") != list(published[1]):
        out.append(f"{name}: coverage {f.get('header_coverage_tdb')} is not the published {list(published[1])}")
    w = want.get(name)
    if w is None:
        return out
    k = cat["sources"][w["key"]].get("kernel", {})
    if f.get("catalogue_source") != w["key"]:
        out.append(f"{name}: catalogue_source {f.get('catalogue_source')!r}, the catalogue uses {w['key']!r}")
    if not (exact_int(f.get("bytes")) and f["bytes"] > 0):
        out.append(f"{name}: bytes must be a positive exact integer")
    for field in ("bytes", "md5"):
        if f.get(field) != k.get(field) or type(f.get(field)) is not type(k.get(field)):
            out.append(f"{name}: {field} {f.get(field)!r}, the catalogue has {k.get(field)!r}")
    if f.get("sha256") is not None:
        out.append(f"{name}: no SHA-256 of the whole official file was computed here; it must stay null")
    if f.get("url") != cat["sources"][w["key"]].get("url"):
        out.append(f"{name}: url differs from the catalogue")
    if f.get("header_coverage_tdb") != k.get("coverage_tdb"):
        out.append(f"{name}: coverage {f.get('header_coverage_tdb')} differs from the catalogue")
    if f.get("relative_planetary_ephemeris") != k.get("planetary_ephemeris"):
        out.append(f"{name}: planetary ephemeris differs from the catalogue")
    if used != w["pairs"]:
        out.append(f"{name}: used pairs {sorted(used)}, the catalogue needs {sorted(w['pairs'])}")
    a, z = published[1]
    if type(f.get("covers_game_window")) is not bool or f["covers_game_window"] is not (a <= WINDOW[0] and z >= WINDOW[1]):
        out.append(f"{name}: covers_game_window {f.get('covers_game_window')!r} but the header says {a}..{z}")
    if not str(f.get("full_file", "")).startswith(("unverified", "verified")):
        out.append(f"{name}: full_file must say what was verified")
    return out


def _derivative_problems(name, f, header, used, sources) -> list[str]:
    out: list[str] = []
    parent = sources.get(f.get("derived_from", ""))
    if parent is None:
        return [f"{name}: derived_from {f.get('derived_from')!r} is not a listed source"]
    recipe = f.get("recipe")
    out += _keys(f"{name} recipe", recipe, RECIPE_KEYS)
    recipe = recipe if isinstance(recipe, dict) else {}
    raw_bodies = recipe.get("bodies")
    if not (isinstance(raw_bodies, list) and raw_bodies and all(map(exact_int, raw_bodies))
            and raw_bodies == sorted(set(raw_bodies))):
        out.append(f"{name}: recipe bodies must be exact integers, ascending, without repeats")
        return out
    bodies = set(raw_bodies)
    from_parent = {p for p in _pairs(parent.get("header_pairs")) if p[0] in bodies}
    if header != from_parent or {p[0] for p in from_parent} != bodies:
        out.append(f"{name}: header {sorted(header)} is not the parent's pairs of bodies {sorted(bodies)}")
    if used != _pairs(parent.get("used_pairs")) & header or used != header:
        out.append(f"{name}: a derivative holds exactly the pairs it is used for")
    if f.get("relative_planetary_ephemeris") != parent.get("relative_planetary_ephemeris"):
        out.append(f"{name}: planetary ephemeris differs from its parent")
    if list(recipe.get("must_cover_tdb", [])) != list(WINDOW) or recipe.get("must_cover_interval") != WINDOW_INTERVAL:
        out.append(f"{name}: must cover the game window {WINDOW}, {WINDOW_INTERVAL}")
    out += _range_problems(f"{name}: recipe must_cover_tdb", recipe.get("must_cover_tdb"))
    ends = [recipe.get("begin_tdb"), recipe.get("end_tdb")]
    if (ends[0] is None) != (ends[1] is None):
        out.append(f"{name}: recipe begin_tdb and end_tdb: both or neither (the SPKSUB range is one record)")
    elif ends[0] is not None:
        days = [iso_day(x) for x in ends]
        if None in days:
            out.append(f"{name}: recipe begin_tdb/end_tdb {ends} must be exact ISO dates (YYYY-MM-DD) as given to SPKSUB")
        elif not days[0] < days[1]:
            out.append(f"{name}: recipe begin {ends[0]} must be before end {ends[1]}")
        elif not (days[0] <= iso_day(WINDOW[0]) and iso_day(WINDOW[1]) <= days[1]):
            out.append(f"{name}: recipe {ends[0]}..{ends[1]} does not hold the game window [{WINDOW[0]}, {WINDOW[1]})")
    status = f.get("status")
    if status == "pinned":
        if not (exact_int(f.get("bytes")) and f["bytes"] > 0):
            out.append(f"{name}: pinned without its size")
        if not _HEX["sha256"].fullmatch(str(f.get("sha256"))):
            out.append(f"{name}: pinned without its SHA-256")
        if not (recipe.get("begin_tdb") and recipe.get("end_tdb")):
            out.append(f"{name}: pinned without the SPKSUB begin/end it was made with")
    elif status == "hold":
        if not (isinstance(f.get("hold_reason"), str) and f["hold_reason"]):
            out.append(f"{name}: on hold without a reason")
        if f.get("bytes") is not None or f.get("sha256") is not None:
            out.append(f"{name}: on hold but carries a size or hash; pin it or clear them")
    else:
        out.append(f"{name}: status {status!r}, expected 'pinned' or 'hold'")
    return out


def checked(man: dict, cat: dict, catalogue_bytes: bytes) -> dict:
    """The manifest if usable at run time: it must also be bound to the catalogue bytes actually read."""
    if not isinstance(catalogue_bytes, (bytes, bytearray)):
        raise TypeError("checked() needs the catalogue file's bytes")
    p = problems(man, cat, catalogue_bytes)
    if p:
        raise ManifestError("; ".join(p))
    return man


def derivatives_of(man: dict, source_name: str) -> list[tuple[str, dict]]:
    """Derivatives of one source, in manifest order (that order is the load priority after the source itself)."""
    return [(n, f) for n, f in man["files"].items() if f["role"] == "derivative" and f["derived_from"] == source_name]
