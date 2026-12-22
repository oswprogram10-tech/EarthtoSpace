"""Source catalogue of the 32 Stable 1.0 bodies that DE440 cannot place at a date (metadata only).

``assets/sky/s32_source_catalog.json`` says, per body, which published source could give a real orbit, rotation and
size for the game window, and what kind of evidence each value is. Nothing in the running game reads it: no kernel is
opened, nothing is downloaded, and no position is computed here. It is the work list for a later renderer step.

A caller must show ``fitted_unsplit``, ``predicted`` and ``approximate`` as such, never as an observation, and must keep
a body schematic for every part listed in ``with_external_files.schematic``.

The outcome follows whether an official file exists: a rotation counts as ``full`` only when its source is a kernel, and
``rotation_from_paper`` only when the source is a paper. Where a ``rotation.selection`` record lists two candidate models
(Psyche: mission kernel and paper), the catalogue does not adopt either (``adopted`` stays null); the order of
``source`` and ``alternates`` is then not a recommendation.
"""

from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parents[2] / "assets" / "sky" / "s32_source_catalog.json"
SCHEMA = "ets.sky.source_catalog/1"
WINDOW = ("1836-01-01", "2101-01-01")  # same as timescale.RANGE_START/RANGE_END; the end is exclusive
J2000_DAY = date(2000, 1, 1)

EVIDENCE = ("observed", "fitted_unsplit", "predicted", "approximate", "none")
ROTATION_KINDS = ("full_model", "pole_and_rate", "rate_only", "tumbling", "none")
SIZE_KINDS = {"triaxial_radii": 3, "mean_radius": 1}
OUTCOMES = {  # outcome -> (position, rotation) words it allows
    "position_and_rotation": ("full", "full"),
    "position_partial": (None, "full"),
    "rotation_from_paper": ("full", "paper_values"),
    "position_only": ("full", "none"),
}
READERS = ("supported", "needs_small_body_spk_types")
CENTER_PARENT = {4: "mars", 5: "jupiter", 6: "saturn", 7: "uranus", 8: "neptune", 9: "pluto", 10: "sun"}


class CatalogError(ValueError):
    """The catalogue file breaks its own schema."""


def load(path: str | Path | None = None) -> dict:
    """The catalogue as a dict. Raises CatalogError with every problem found."""
    try:
        raw = Path(path or CATALOG_PATH).read_bytes()
    except OSError as e:
        raise CatalogError(f"cannot read the catalogue: {e}") from None
    return loads(raw)


def loads(raw: bytes) -> dict:
    """The catalogue parsed from exactly these bytes (UTF-8 JSON), validated like ``load``."""
    try:
        cat = json.loads(bytes(raw).decode("utf-8"))
    except ValueError as e:
        raise CatalogError(f"cannot read the catalogue: {e}") from None
    problems = validate(cat)
    if problems:
        raise CatalogError("; ".join(problems))
    return cat


def body(cat: dict, body_id: str) -> dict:
    for b in cat["bodies"]:
        if b["body_id"] == body_id:
            return b
    raise KeyError(body_id)


def position_evidence(b: dict, day: str) -> str:
    """Evidence word for the body's position on ``day`` (YYYY-MM-DD, TDB)."""
    date.fromisoformat(day)
    for s in b["orbit"]["spans"]:
        if s["from"] <= day < s["to"]:
            return s["evidence"]
    raise ValueError(f"{day} is outside {WINDOW[0]} .. {WINDOW[1]}")


def meridian_sigma_deg(b: dict, day: str) -> float | None:
    """How far the prime meridian may be off on ``day``, from the source's own rate error alone (deg, 1 number for
    |days from J2000| x rate error). None when the source gives no rate error or no prime meridian. This is plain
    arithmetic on published errors, not a published value; at 180 or more the facing side is unknown."""
    r = b["rotation"]
    if r["prime_meridian"] is None or r["rate_sigma_deg_per_day"] is None:
        return None
    return abs((date.fromisoformat(day) - J2000_DAY).days) * r["rate_sigma_deg_per_day"]


def validate(cat: dict) -> list[str]:
    """Every schema problem as text; an empty list means the catalogue is sound."""
    out: list[str] = []
    try:
        if cat["schema"] != SCHEMA:
            out.append(f"schema {cat['schema']!r}")
        if cat["redistribution"] != "NOT_APPROVED":
            out.append("redistribution must stay NOT_APPROVED")
        if tuple(cat["window_tdb"]) != WINDOW:
            out.append("window_tdb differs from the game window")
        if set(cat["evidence_words"]) != set(EVIDENCE):
            out.append("evidence_words differ from EVIDENCE")
        for key, s in cat["sources"].items():
            out += [f"source {key}: {p}" for p in _source_problems(s)]
        for name in ("body_id", "name_ko", "naif_id"):
            seen = [b[name] for b in cat["bodies"]]
            out += [f"duplicate {name} {v!r}" for v in sorted({v for v in seen if seen.count(v) > 1}, key=str)]
        for b in cat["bodies"]:
            out += [f"{b['body_id']}: {p}" for p in _body_problems(b, cat["sources"])]
        used = {s for b in cat["bodies"] for s in _source_keys(b)}
        out += [f"source {k}: not used by any body" for k in sorted(set(cat["sources"]) - used - {"naif_ids", "ssd_sat_discovery"})]
    except (KeyError, TypeError, AttributeError, IndexError, ValueError) as e:
        out.append(f"malformed catalogue: {type(e).__name__}: {e}")
    return out


def _source_problems(s: dict) -> list[str]:
    out = []
    if s["kind"] not in ("kernel", "service", "document", "paper"):
        out.append(f"kind {s['kind']!r}")
    if not s["url"].startswith("https://"):
        out.append("url is not https")
    if not s["read"] or not s["title"] or not s["publisher"]:
        out.append("title, publisher and read must be filled")
    if (s["kind"] == "kernel") != ("kernel" in s):
        out.append("kernel details must go with kind 'kernel'")
    k = s.get("kernel")
    if k and k["form"] == "SPK":
        a, z = k["coverage_tdb"]
        if not date.fromisoformat(a) < date.fromisoformat(z):
            out.append("coverage is empty")
        if not k["naif_ids"] or k["bytes"] <= 0:
            out.append("SPK needs naif_ids and bytes")
    return out


def _source_keys(b: dict) -> set[str]:
    o, r = b["orbit"], b["rotation"]
    keys = {o["source"], *o["alternates"], *(a["source"] for a in r["alternates"]), *(z["source"] for z in b["size"]),
            *b["with_external_files"]["kernels"]}
    return keys | {k for k in (r["source"], r["sigma_source"]) if k}


def _finite(values) -> bool:
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def _body_problems(b: dict, sources: dict) -> list[str]:
    out = [f"unknown source {k!r}" for k in sorted(_source_keys(b) - set(sources))]
    if out:
        return out
    return (_id_problems(b) + _orbit_problems(b, sources) + _rotation_problems(b) + _selection_problems(b)
            + _size_problems(b) + _outcome_problems(b, sources))


def _id_problems(b: dict) -> list[str]:
    out, n, c = [], b["naif_id"], b["orbit"]["center_naif_id"]
    if n >= 2_000_000:  # small body: original 7-digit id, extended 8-digit id, both 2x + permanent number
        if c != 10 or b["parent_id"] != "sun":
            out.append("a small body must go round the Sun (10)")
        if b["naif_id_extended"] != n + 18_000_000:
            out.append("naif_id_extended is not 20000000 + permanent number")
    else:
        if n // 100 != c:
            out.append(f"NAIF id {n} does not belong to centre {c}")
        if b["parent_id"] != ("sun" if n == 999 else CENTER_PARENT.get(c)):
            out.append(f"parent {b['parent_id']!r} does not match centre {c}")
        if b["naif_id_extended"] is not None:
            out.append("naif_id_extended is for small bodies only")
    return out


def _orbit_problems(b: dict, sources: dict) -> list[str]:
    out, o = [], b["orbit"]
    if o["frame"] != "ICRF" or o["units"] != {"position": "km", "velocity": "km/s"} or o["time_scale"] != "TDB":
        out.append("orbit must be ICRF, km, km/s, TDB")
    spans, edge = o["spans"], WINDOW[0]
    for s in spans:
        if s["from"] != edge or not date.fromisoformat(s["from"]) < date.fromisoformat(s["to"]):
            out.append(f"orbit spans have a hole, an overlap or an empty part at {s['from']}")
        if s["evidence"] not in EVIDENCE or not s["basis"]:
            out.append(f"bad evidence in the span from {s['from']}")
        edge = s["to"]
    if edge != WINDOW[1]:
        out.append("orbit spans do not end at the window end")
    if out:
        return out
    none = [(s["from"], s["to"]) for s in spans if s["evidence"] == "none"]
    if none != [(g["from"], g["to"]) for g in o["gaps"]] or any(not g["reason"] for g in o["gaps"]):
        out.append("gaps must repeat exactly the 'none' spans, each with a reason")
    arc = o["solution"]["data_arc"]
    for s in spans:
        if s["evidence"] == "observed" and (arc is None or s["from"][:4] < arc[0] or s["to"] > f"{int(arc[1]) + 1}-01-01"):
            out.append("a span is called observed outside the stated observation arc")
        if s["evidence"] == "fitted_unsplit" and (arc is not None or s["to"] > o["solution"]["date"]):
            out.append("fitted_unsplit is only for an unstated arc and must end by the solution date")
    k = sources[o["source"]].get("kernel")
    if k:
        a, z = k["coverage_tdb"]
        if b["naif_id"] not in k["naif_ids"]:
            out.append(f"{o['source']} does not hold {b['naif_id']}")
        if any(s["evidence"] != "none" and (s["from"] < a or s["to"] > z) for s in spans):
            out.append(f"a span lies outside the coverage of {o['source']}")
    sig = o["position_sigma_rtn_km"]
    if sig and any(len(v) != 3 or not _finite(v) or min(v) <= 0 for key, v in sig.items() if key != "kind"):
        out.append("position_sigma_rtn_km must be three positive numbers a date")
    if any(position_evidence(b, d) == "none" for d in o["vectors_confirmed_tdb"]):
        out.append("a vector is said to be confirmed inside a gap")
    return out


def _rotation_problems(b: dict) -> list[str]:
    out, r = [], b["rotation"]
    kind = r["kind"]
    if kind not in ROTATION_KINDS or r["evidence"] not in EVIDENCE or r["window_evidence"] not in EVIDENCE:
        return ["unknown rotation word"]
    has = (r["pole_ra"] is not None and r["pole_dec"] is not None, r["prime_meridian"] is not None, r["period_h"] is not None)
    want = {"full_model": has[0] and has[1], "pole_and_rate": has[0] and not has[1] and has[2],
            "rate_only": not has[0] and not has[1] and has[2], "tumbling": not any(has), "none": not any(has)}
    if not want[kind]:
        out.append(f"rotation numbers do not fit kind {kind}")
    for key in ("pole_ra", "pole_dec", "prime_meridian"):
        if r[key] is not None and (len(r[key]) != 3 or not _finite(r[key])):
            out.append(f"{key} must be three numbers")
    if has[0] and not (0 <= r["pole_ra"][0] < 360 and -90 <= r["pole_dec"][0] <= 90):
        out.append("pole outside its range")
    if has[1] and has[2] and abs(abs(r["prime_meridian"][1]) * r["period_h"] / 8640 - 1) > 1e-6:
        out.append("rate and period disagree")
    if r["window_evidence"] != ("approximate" if kind == "full_model" else "none"):
        out.append("window_evidence: a full model outside its measured time is approximate, anything less is none")
    if kind != "full_model" and not r["missing"]:
        out.append("what is missing must be named")
    if any(r[k] is not None for k in ("rate_sigma_deg_per_day", "period_sigma_h", "pole_sigma_deg")) != (r["sigma_source"] is not None):
        out.append("errors need a sigma_source, and only errors have one")
    return out


SELECTION_FIELDS = ("source", "frame", "epoch", "body_frame", "for", "against")


def _selection_problems(b: dict) -> list[str]:
    """A ``selection`` record names every candidate rotation model with its frame, epoch and reasons, and adopts none."""
    r = b["rotation"]
    sel = r.get("selection")
    if sel is None:
        return []
    out = []
    if sel["adopted"] is not None or sel["status"] != "not_decided" or not sel["decided_by"]:
        out.append("selection: this catalogue adopts no rotation model (adopted null, status not_decided, decided_by)")
    names = [c["source"] for c in sel["candidates"]]
    if sorted(names) != sorted({r["source"], *(a["source"] for a in r["alternates"])}) or len(set(names)) != len(names):
        out.append("selection: candidates must be the rotation source and its alternates, once each")
    if any(not isinstance(c.get(k), str) or not c[k] for c in sel["candidates"] for k in SELECTION_FIELDS):
        out.append("selection: each candidate needs " + ", ".join(SELECTION_FIELDS))
    d = sel["difference"]
    if not _finite([d["prime_meridian_deg"], d["pole_arc_deg"]]) or not d["note"]:
        out.append("selection: the difference must be stated")
    return out


def _size_problems(b: dict) -> list[str]:
    out = [] if b["size"] else ["no size entry"]
    for z in b["size"]:
        n = SIZE_KINDS.get(z["kind"])
        if n is None or z["evidence"] not in ("observed", "approximate"):
            out.append("unknown size word")
        elif len(z["km"]) != n or not _finite(z["km"]) or min(z["km"]) <= 0 or z["km"] != sorted(z["km"], reverse=True):
            out.append(f"{z['source']}: {z['kind']} needs {n} positive km values, longest first")
        elif z["sigma_km"] is not None and (len(z["sigma_km"]) != n or any(len(p) != 2 or not _finite(p) or min(p) <= 0 for p in z["sigma_km"])):
            out.append(f"{z['source']}: sigma_km needs [minus, plus] for each value")
    return out


def _outcome_problems(b: dict, sources: dict) -> list[str]:
    w, r = b["with_external_files"], b["rotation"]
    if w["outcome"] not in OUTCOMES or w["reader"] not in READERS:
        return ["unknown outcome word"]
    out, (pos, rot) = [], OUTCOMES[w["outcome"]]
    if w["rotation"] != rot or (w["position"] != pos if pos else w["position"] == "full"):
        out.append("position/rotation words do not fit the outcome")
    if (w["position"] == "full") == bool(b["orbit"]["gaps"]):
        out.append("a body with a date gap cannot be 'full', and one without a gap must be")
    if (rot in ("full", "paper_values")) != (r["kind"] == "full_model"):
        out.append("rotation outcome does not fit the rotation kind")
    kind = sources[r["source"]]["kind"]
    if (rot == "full" and kind != "kernel") or (rot == "paper_values" and kind != "paper"):
        out.append("a full rotation needs an official kernel as its source, paper values a paper")
    if bool(w["schematic"]) != (w["outcome"] != "position_and_rotation"):
        out.append("what stays schematic must be listed")
    if b["orbit"]["source"] not in w["kernels"] or (rot == "full" and r["source"] not in w["kernels"]):
        out.append("the files needed must include the orbit and rotation source")
    return out
