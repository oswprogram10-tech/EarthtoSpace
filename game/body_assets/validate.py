"""Check a registration manifest and the files it names. Reads only; never writes, repairs or guesses.

Two steps: ``Report`` (the manifest alone, no model file opened) and ``Report.check_files(body)`` (size, SHA-256 and
the content of that body's GLBs). A value that is empty or not marked CONFIRMED is an issue, not a default.

R2: rights are checked again every time a file is read (``Report.read``): the manifest itself, the pack's third-party
document and its optional ``valid_until`` date must still be what was checked, otherwise the whole pack (or, for a
changed manifest, everything) falls back to the existing view. The files are only read, never moved or changed. A
reference to a body or level that is not (or no longer) usable answers None, never an exception, and so does every
number too large for a float.

R3: ``Report.epoch[body]`` counts every time a body's usable levels were taken away (a failed read, a rights or
manifest change). ``read`` re-checks the rights, the manifest and that count once more after the bytes and their
SHA-256 were checked, just before it returns them: a change while the file was being read answers None. A unit
written inside a file must be a finite positive number also after km -> m.
"""

from __future__ import annotations

import collections
import datetime
import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import contract as C
from .contract import BodyRef, Issue
from .glb import GlbError, read_info

HEX = set("0123456789abcdef")
SPHERE_TOL = 0.01  # declared radius against main's reference of the same kind
IRREGULAR_TOL = 0.10  # area- and volume-equivalent radii of one irregular body differ by a few per cent
MESH_TOL = 0.02  # the surface mesh against the declared equatorial radius
IRREGULAR_EXTENT = (0.8, 2.5)  # half length / representative radius of an elongated body
ROUND_EXTENT = (0.99, 1.06)  # the same for a round body; the widest is Mimas, about 1.05


@dataclass(frozen=True)
class LodRow:
    lod: int
    file: str
    bytes: int
    sha256: str


@dataclass(frozen=True)
class ModelRow:
    body_id: str
    pack: str
    metres_per_unit: float
    equatorial_radius_m: float | None
    representative_radius_m: float | None
    framing_radius_m: float | None  # includes rings; for the camera only
    rights_id: str
    lods: dict[int, LodRow]


def _num(v) -> float | None:
    """A positive finite number, or None (also for an integer too large for a float)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) and f > 0 else None


def _date(v) -> datetime.date | None:
    """``valid_until`` as a date; None when absent. A malformed value raises ValueError."""
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError("valid_until must be a YYYY-MM-DD text")
    return datetime.date.fromisoformat(v)


def _is_sha(v) -> bool:
    return isinstance(v, str) and len(v) == 64 and set(v) <= HEX


def _no_duplicate_keys(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"key {k!r} appears twice")
        out[k] = v
    return out


def safe_path(root: Path, rel) -> Path | None:
    """``rel`` inside ``root``, or None (absolute, drive letter, "..", backslash, or a link that leaves the folder)."""
    if not isinstance(rel, str) or not rel or "\\" in rel or ":" in rel or "\0" in rel:
        return None
    p = PurePosixPath(rel)
    if p.is_absolute() or ".." in p.parts:
        return None
    full = (root / p).resolve()
    return full if full.is_relative_to(root.resolve()) else None


@dataclass
class Report:
    root: Path
    table: dict[str, BodyRef]
    issues: list[Issue] = field(default_factory=list)
    models: dict[str, ModelRow] = field(default_factory=dict)  # rows whose manifest part is complete
    rights: dict[str, dict] = field(default_factory=dict)
    usable: dict[str, tuple[int, ...]] = field(default_factory=dict)  # filled by check_files: GLB LODs that passed
    manifest_path: Path | None = None
    manifest_sha256: str | None = None  # the manifest as it was checked; any later change stops everything
    today: object = datetime.date.today  # clock for valid_until (tests replace it)
    epoch: dict[str, int] = field(default_factory=dict)  # body -> how often its levels were taken away (R3)

    def add(self, code: str, scope: str, text: str, body_id: str | None = None, lod: int | None = None) -> None:
        self.issues.append(Issue(code, scope, text, body_id, lod))

    def of(self, body_id: str) -> list[Issue]:
        return [i for i in self.issues if i.scope == "manifest" or i.body_id == body_id]

    def blocked(self, body_id: str) -> bool:
        return any(i.scope in ("manifest", "body") for i in self.of(body_id))

    def drop(self, body_id: str, lod: int | None = None) -> None:
        """Take one level (``lod``) or every level of a body away for good; references issued before are stale."""
        if lod is None:
            self.usable[body_id] = ()
        elif body_id in self.usable:
            self.usable[body_id] = tuple(x for x in self.usable[body_id] if x != lod)
        self.epoch[body_id] = self.epoch.get(body_id, 0) + 1

    # ------------------------------------------------------------------ files
    def check_files(self, body_id) -> tuple[int, ...]:
        """GLB LODs of ``body_id`` that passed; () for anything unknown, blocked or failing. Never raises."""
        if not isinstance(body_id, str) or body_id not in self.table:
            return ()
        if body_id not in self.usable:
            try:
                ok = not self.blocked(body_id) and body_id in self.models
                self.usable[body_id] = self._files(body_id) if ok else ()
            except Exception as exc:  # noqa: BLE001 - a structured fallback, never a crash
                self.drop(body_id)
                self.add("CHECK_FAILED", "body", f"{type(exc).__name__}: {str(exc)[:160]}", body_id)
        return self.usable[body_id]

    def _files(self, body_id: str) -> tuple[int, ...]:
        m, ref = self.models[body_id], self.table[body_id]
        if not self.rights_live(body_id):
            return ()
        infos = {}
        for lod, row in sorted(m.lods.items()):
            data = self.read(body_id, lod)
            if data is None:
                continue
            try:
                info = infos[lod] = read_info(data)
            except GlbError as exc:
                self.add("GLB_INVALID", "lod", str(exc), body_id, lod)
                continue
            self._embedded(m, lod, info)
            self._size(m, ref, lod, info)
        self._lod_order(body_id, infos)
        return () if self.blocked(body_id) else tuple(sorted(infos))

    def read(self, body_id, lod) -> bytes | None:
        """The bytes of one file, only if the rights are still the checked ones and size and SHA-256 are the registered
        ones at this moment. None for a body or level that is not registered (a stale reference).

        The rights, the manifest and the body's ``epoch`` are checked before the file is opened and once more after
        its bytes and SHA-256 were checked: anything that changed in between answers None (fail closed)."""
        m = self.models.get(body_id) if isinstance(body_id, str) else None
        row = m.lods.get(lod) if m is not None and isinstance(lod, int) and not isinstance(lod, bool) else None
        if row is None:
            if isinstance(body_id, str) and body_id in self.table:
                self.add("NOT_REGISTERED", "lod", f"no usable registration for LOD{lod!r}", body_id,
                         lod if isinstance(lod, int) and not isinstance(lod, bool) else None)
            return None
        if not self.rights_live(body_id):
            return None
        epoch = self.epoch.get(body_id, 0)
        path = safe_path(self.root, row.file)
        if path is None:
            self.add("PATH_UNSAFE", "lod", "path leaves the asset folder", body_id, lod)
            return None
        try:
            if not path.is_file():
                self.add("FILE_MISSING", "lod", row.file, body_id, lod)
                return None
            size = path.stat().st_size
            data = path.read_bytes() if size == row.bytes else b""
        except OSError as exc:
            self.add("FILE_UNREADABLE", "lod", f"{row.file} ({type(exc).__name__})", body_id, lod)
            return None
        if len(data) != row.bytes:
            self.add("SIZE_MISMATCH", "lod", f"{row.file}: {size} bytes, registered {row.bytes}", body_id, lod)
            return None
        if hashlib.sha256(data).hexdigest() != row.sha256:
            self.add("HASH_MISMATCH", "lod", f"{row.file}: not the registered file", body_id, lod)
            return None
        if not self.rights_live(body_id) or self.epoch.get(body_id, 0) != epoch:  # changed while reading
            if not any(i.code == "CHANGED_WHILE_READING" and i.body_id == body_id and i.lod == lod for i in self.issues):
                self.add("CHANGED_WHILE_READING", "lod", "rights, manifest or registration changed while the file "
                         "was read", body_id, lod)
            return None
        return data

    def rights_live(self, body_id: str) -> bool:
        """Checked again at every read: the manifest, the pack's third-party document and its validity date.

        A changed manifest stops every body; a changed or missing document, or a passed ``valid_until``, stops every
        body of that pack. The stop is recorded (``usable`` emptied, an issue added); no file is touched."""
        if self.manifest_path is not None and self.manifest_sha256 is not None:
            try:
                same = hashlib.sha256(Path(self.manifest_path).read_bytes()).hexdigest() == self.manifest_sha256
            except OSError:
                same = False
            if not same:
                if not any(i.code == "MANIFEST_CHANGED" for i in self.issues):
                    self.add("MANIFEST_CHANGED", "manifest", "the manifest changed after it was checked")
                for b in self.table:
                    self.drop(b)
                return False
        m = self.models.get(body_id)
        if m is None:
            return False
        rec = self.rights.get(m.rights_id)
        code, why = None, ""
        if not isinstance(rec, dict) or rec.get("status") != C.CONFIRMED:
            code, why = "RIGHTS_UNCONFIRMED", "the rights record is no longer confirmed"
        else:
            doc = rec.get("third_party_doc") or {}
            path = safe_path(self.root, doc.get("file"))
            try:
                ok = path is not None and hashlib.sha256(path.read_bytes()).hexdigest() == doc.get("sha256")
            except OSError:
                ok = False
            if not ok:
                code, why = "RIGHTS_DOC_MISMATCH", f"{doc.get('file')}: missing or not the registered document"
            else:
                try:
                    until = _date(rec.get("valid_until"))
                except ValueError:
                    code, why = "RIGHTS_UNCONFIRMED", "valid_until is not a YYYY-MM-DD date"
                else:
                    if until is not None and self.today() > until:
                        code, why = "RIGHTS_EXPIRED", f"rights valid until {until.isoformat()}"
        if code is None:
            return True
        for b, row in self.models.items():
            if row.rights_id == m.rights_id:
                self.drop(b)
                if not any(i.code == code and i.body_id == b for i in self.issues):
                    self.add(code, "body", why, b)
        return False

    def _embedded(self, m: ModelRow, lod: int, info) -> None:
        """Notes the maker wrote inside the file must agree with the manifest."""
        e, b = info.extras, m.body_id
        if e.get("body_id") not in (None, b):
            self.add("ID_MISMATCH", "body", f"the file says body_id {e['body_id']!r}", b, lod)
        name = str(e.get("body", "")).strip().casefold()
        if name in self.table and name != b:
            self.add("ID_MISMATCH", "body", f"the file is a model of {name!r}", b, lod)
        if "lod" in e and (isinstance(e["lod"], bool) or e["lod"] != lod):
            self.add("LOD_MISMATCH", "body", f"registered as LOD{lod}, the file says {e['lod']!r}", b, lod)
        bad_unit = unit_problem(e)
        if bad_unit:
            self.add("UNIT_INVALID", "body", f"the file's unit is not usable: {bad_unit}", b, lod)
        unit = embedded_unit(e)
        if unit is not None and not math.isclose(unit, m.metres_per_unit, rel_tol=1e-9):
            self.add("UNIT_MISMATCH", "body", f"the file says 1 unit = {unit:g} m", b, lod)

    def _size(self, m: ModelRow, ref: BodyRef, lod: int, info) -> None:
        """The mesh itself must have the registered physical size once the unit is applied."""
        sizes = [h * m.metres_per_unit for _, h in info.half_extents]
        if m.equatorial_radius_m is not None:
            ok = any(abs(s / m.equatorial_radius_m - 1.0) <= MESH_TOL for s in sizes)
            want = m.equatorial_radius_m
        else:
            want = m.representative_radius_m
            lo, hi = _extent(ref)
            ok = any(lo - MESH_TOL <= s / want <= hi + MESH_TOL for s in sizes)
        if not ok:
            self.add("SIZE_NOT_PHYSICAL", "body", f"no mesh of about {want:g} m; found {[f'{s:g}' for s in sizes]}",
                     m.body_id, lod)

    def _lod_order(self, body_id: str, infos: dict) -> None:
        """LOD0 must be the finest: the file says so, or the triangle counts show it."""
        lods = sorted(infos)
        tri = [infos[k].triangles for k in lods]
        if any(b > a for a, b in zip(tri, tri[1:])):
            self.add("LOD_ORDER", "body", f"LOD0 must be the finest; triangles by LOD {dict(zip(lods, tri))}", body_id)
            return
        for i, k in enumerate(lods):
            by_file = "lod" in infos[k].extras
            by_count = len(tri) > 1 and all(tri[i] != t for j, t in enumerate(tri) if j != i)
            if not (by_file or by_count):
                self.add("LOD_UNCONFIRMED", "body", "nothing shows which level this file is", body_id, k)


def _extent(ref: BodyRef) -> tuple[float, float]:
    """How much longer than the representative radius the longest half axis may be."""
    if ref.radius_kind == "equatorial":
        k = ref.radius_m / ref.mean_radius_m
        return k * (1.0 - SPHERE_TOL), k * (1.0 + SPHERE_TOL)
    return ROUND_EXTENT if ref.radius_kind == "mean" else IRREGULAR_EXTENT


UNIT_KEYS = (("km_per_unit", 1000.0), ("m_per_unit", 1.0), ("metres_per_unit", 1.0))


def km_to_m(v) -> float | None:
    """Kilometres -> metres: a finite positive number before and after, or None (never inf, NaN or an error)."""
    return _scaled(v, 1000.0)


def _scaled(v, factor: float) -> float | None:
    x = _num(v)
    if x is None:
        return None
    y = x * factor
    return y if math.isfinite(y) and y > 0 else None


def embedded_unit(extras: dict) -> float | None:
    """1 unit in metres as the file writes it (the first unit key that holds a usable number), or None."""
    for key, f in UNIT_KEYS:
        v = _scaled(extras.get(key), f)
        if v is not None:
            return v
    return None


def unit_problem(extras: dict) -> str:
    """A unit key holding a number that is not finite and positive before and after the conversion; "" if none."""
    for key, f in UNIT_KEYS:
        v = extras.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        if _scaled(v, f) is None:
            return f"{key} = {_short(v)}"
    return ""


def _short(v) -> str:
    try:
        return f"{float(v):g}"
    except OverflowError:
        return f"an integer of {v.bit_length()} bits"


def validate(root, manifest, table: dict[str, BodyRef] | None = None) -> Report:
    """Manifest part only. A manifest that cannot be read is one "manifest" issue, never an exception."""
    rep = Report(Path(root), table if table is not None else C.body_table())
    try:
        raw = Path(manifest).read_bytes()
        rep.manifest_path, rep.manifest_sha256 = Path(manifest), hashlib.sha256(raw).hexdigest()
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except FileNotFoundError:
        rep.add("MANIFEST_MISSING", "manifest", "no manifest file")
        return rep
    except (OSError, ValueError, RecursionError) as exc:
        rep.add("MANIFEST_BROKEN", "manifest", f"{type(exc).__name__}: {exc}" if isinstance(exc, ValueError) else
                type(exc).__name__)
        return rep
    try:
        _manifest(rep, doc)
    except Exception as exc:  # noqa: BLE001 - wrong types or numbers anywhere: stop everything, never raise
        rep.models.clear()
        rep.add("MANIFEST_BROKEN", "manifest", f"unexpected structure ({type(exc).__name__}: {str(exc)[:160]})")
    return rep


def _manifest(rep: Report, doc: dict) -> None:
    for key, want, code in (("schema", C.SCHEMA, "MANIFEST_SCHEMA"), ("assembly_id", C.ASSEMBLY_ID, "ASSEMBLY_UNKNOWN"),
                            ("glb_lod_order", C.LOD_ORDER, "LOD_ORDER_UNCONFIRMED")):
        if doc.get(key) != want:
            rep.add(code, "manifest", f"{key} must be {want!r}, got {doc.get(key)!r}")
    if any(i.scope == "manifest" for i in rep.issues):
        return
    rep.rights = dict(doc["rights"])
    rows = list(doc["models"])
    count = collections.Counter(r.get("body_id") for r in rows)
    files = collections.defaultdict(set)
    hashes = collections.defaultdict(set)
    for n, r in enumerate(rows):
        b = r.get("body_id")
        if b is None:
            rep.add("ID_UNCONFIRMED", "note", f"row {n}: no body_id (source key {r.get('source_key')!r})")
            continue
        if b not in rep.table:
            hint = " (a scenario node code, not a body ID)" if isinstance(b, str) and "_" in b else ""
            rep.add("ID_UNKNOWN", "note", f"row {n}: {b!r} is not one of the {len(rep.table)} main IDs{hint}")
            continue
        for x in r["lods"]:
            if x.get("file"):
                files[str(x["file"]).casefold()].add((b, x.get("lod"), n))
            if x.get("sha256"):
                hashes[x["sha256"]].add((b, x.get("lod"), n))
        if count[b] > 1:
            continue
        _row(rep, b, r)
    for b in sorted(k for k, c in count.items() if c > 1 and k in rep.table):
        rep.add("ID_DUPLICATE", "body", f"{count[b]} rows claim this body", b)
    for what, seen in (("file", files), ("SHA-256", hashes)):
        for users in seen.values():
            if len(users) > 1:
                for b in sorted({u[0] for u in users}):
                    rep.add("FILE_DUPLICATE", "body", f"one {what} is registered {len(users)} times", b)
    for b in rep.table:
        if b not in count:
            rep.add("MODEL_MISSING", "body", "no row in the manifest", b)


def _row(rep: Report, b: str, r: dict) -> None:
    ref = rep.table[b]

    def bad(code: str, text: str, lod: int | None = None, scope: str = "body") -> None:
        rep.add(code, scope, text, b, lod)

    if r.get("id_status") != C.CONFIRMED:
        bad("ID_UNCONFIRMED", f"id_status is {r.get('id_status')!r}")
    if r.get("revision_status") != "CURRENT":
        bad("MODEL_OUTDATED" if r.get("revision_status") == "SUPERSEDED" else "REVISION_UNCONFIRMED",
            f"revision_status is {r.get('revision_status')!r}")
    pack = r.get("pack")
    if pack not in C.PACK_METRES_PER_UNIT:
        bad("PACK_UNKNOWN", f"pack is {pack!r}")
    elif ref.pack not in (None, pack):
        bad("PACK_MISMATCH", f"pack {pack}, the pack document lists it in {ref.pack}")
    unit = _num(r.get("metres_per_unit"))
    if unit is None:
        bad("UNIT_UNCONFIRMED", "metres_per_unit is empty")
    elif pack in C.PACK_METRES_PER_UNIT and unit != C.PACK_METRES_PER_UNIT[pack]:
        bad("UNIT_MISMATCH", f"1 unit = {unit:g} m, pack {pack} uses {C.PACK_METRES_PER_UNIT[pack]:g} m")
    if r.get("axes") != C.AXES:
        bad("AXES_UNCONFIRMED", f"axes is {r.get('axes')!r}, expected {C.AXES!r}")
    eq, mean = _num(r.get("equatorial_radius_m")), _num(r.get("representative_radius_m"))
    _radii(bad, ref, eq, mean)
    rights_id = r.get("rights_id")
    _rights(bad, rep.rights.get(rights_id) if rights_id == pack else None)  # never another pack's rights
    lods: dict[int, LodRow] = {}
    for x in r["lods"]:
        lod = x.get("lod")
        if isinstance(lod, bool) or lod not in C.GLB_LODS:
            bad("LOD_UNCONFIRMED", f"lod is {lod!r}")
            continue
        if lod in lods or any(i.code == "LOD_DUPLICATE" and i.body_id == b and i.lod == lod for i in rep.issues):
            bad("LOD_DUPLICATE", f"LOD{lod} is registered twice", lod)
            lods.pop(lod, None)
            continue
        f, size, sha = x.get("file"), x.get("bytes"), x.get("sha256")
        if not f:
            bad("FILE_MISSING", "no file registered", lod, "lod")
        elif safe_path(rep.root, f) is None or not f.lower().endswith(".glb"):
            bad("PATH_UNSAFE", "must be a relative .glb path inside the asset folder", lod, "lod")
        elif isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= C.MAX_GLB_BYTES:
            bad("SIZE_UNCONFIRMED", f"bytes is {size!r}", lod, "lod")
        elif not _is_sha(sha):
            bad("HASH_UNCONFIRMED", "sha256 is empty or malformed", lod, "lod")
        elif lod in ref.known and ref.known[lod] != (size, sha):
            bad("MODEL_OUTDATED", "not the file this project checked for this level", lod, "lod")
        else:
            lods[lod] = LodRow(lod, f, size, sha)
    for lod in C.GLB_LODS:
        if all(x.get("lod") != lod for x in r["lods"]):
            bad("FILE_MISSING", "no row for this level", lod, "lod")
    if not rep.blocked(b):
        rep.models[b] = ModelRow(b, pack, unit, eq, mean, _num(r.get("framing_radius_m")), rights_id, lods)


def _radii(bad, ref: BodyRef, eq: float | None, mean: float | None) -> None:
    """Compare like with like: an equatorial radius is never checked against a representative one."""
    if eq is None and mean is None:
        bad("RADIUS_UNCONFIRMED", "neither equatorial_radius_m nor representative_radius_m is given")
        return
    if eq is not None and mean is not None and eq < mean * 0.999:
        bad("RADIUS_MISMATCH", "the equatorial radius is smaller than the representative radius")
    irregular = ref.radius_kind in ("area_equivalent", "volume_equivalent")
    tol = IRREGULAR_TOL if irregular else SPHERE_TOL
    if mean is not None and abs(mean / ref.mean_radius_m - 1.0) > tol:
        bad("RADIUS_MISMATCH", f"representative {mean:g} m, main has {ref.mean_radius_m:g} m")
    if eq is not None:
        lo, hi = _extent(ref)
        if not lo <= eq / ref.mean_radius_m <= hi:
            bad("RADIUS_MISMATCH", f"equatorial {eq:g} m does not fit main's {ref.radius_kind} {ref.radius_m:g} m")


def _rights(bad, x) -> None:
    if not isinstance(x, dict):
        bad("RIGHTS_UNCONFIRMED", "no rights record")
        return
    empty = [k for k in ("license_id", "credit") if not (isinstance(x.get(k), str) and x[k].strip())]
    doc = x.get("third_party_doc")
    if not isinstance(doc, dict) or not doc.get("file") or not _is_sha(doc.get("sha256")):
        empty.append("third_party_doc")
    if x.get("status") != C.CONFIRMED or empty:
        bad("RIGHTS_UNCONFIRMED", f"status is {x.get('status')!r}; empty: {', '.join(empty) or 'none'}")
    elif x.get("hold") or x.get("provenance") not in (None, "SINGLE"):
        bad("RIGHTS_UNCONFIRMED", f"rights are on hold ({x.get('provenance')!r}): a person must pick the document")
    else:
        try:
            _date(x.get("valid_until"))
        except ValueError:
            bad("RIGHTS_UNCONFIRMED", "valid_until is not a YYYY-MM-DD date")
