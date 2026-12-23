"""TEST-ONLY installed body slice: one synthetic body at all three levels, bundled inside a test build. Default OFF.

Purpose (ETS-M5D-INSTALLED-BODY-SLICE): prove the installed path end to end (canonical staged place -> runtime
registry and credits -> native draw at each level) with a file set that is wholly original, synthetic and disposable,
before any real, cleared pack exists. It is NOT a release path, it approves no rights and it changes no default:

* Two switches, both exact, nothing else turns it on:
    ETS_M5D_BODY_RENDER=1                                  the existing render hook switch
    ETS_M5D_BODY_SLICE_TEST=ETS-M5D-BODY-SLICE-SYNTH-01    this gate; any other value is refused (existing view)
* The folder is fixed: <application folder>/assets/bodies/glb/ets-synthetic-slice (in a PyInstaller build the
  application folder is _internal). No environment variable names or moves it. The developer's external folder
  (ETS_M5D_BODY_ASSETS / EARTHTOSPACE_BODY_ASSET_DIR / EARTHTOSPACE_BODY_ASSET_MANIFEST) is never mixed with it: when
  any of them is set together with the gate, the slice is refused. ModelSource.from_env keeps refusing a developer
  folder inside the application folder, this one included.
* The file set is exact: the five names of FILES, each exactly once, with exactly the pinned SHA-256 (the bytes
  tools/body_slice_fixture.py writes, the same on every platform). Anything missing, extra, found twice (also by
  case, or a second copy next to the EXE or elsewhere under assets/bodies), modified, a manifest that is absent or
  names anything but this one body, its three levels and its one synthetic rights record: refused with the reason in
  ``why``; every body is then drawn the existing way.
* The release build never contains it: build/release_assets_policy.json excludes *.glb, tools/audit_release_payload.py
  forbids the suffix and the self-test's bundle check names every slice file. Only tools/stage_body_slice_test.py
  writes it, into a COPY of a built app.
* In a packaged game ModelSource draws only redistribution "APPROVED"; this source accepts instead exactly its own
  synthetic record (license ETS-SYNTHETIC-TEST-ONLY, redistribution SYNTHETIC_TEST_ONLY) for this one body, whose bytes
  are pinned here. No real pack can pass: its files are not these bytes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from game.body_assets import contract as C
from game.body_assets.registry import BodyAssetRegistry
from game.body_assets.validate import validate

from .body_models import APP_ROOT, ModelSource, release_build, render_enabled

SLICE_ID = "ETS-M5D-BODY-SLICE-SYNTH-01"
ENV_SLICE = "ETS_M5D_BODY_SLICE_TEST"
SLICE_REL = "assets/bodies/glb/ets-synthetic-slice"  # under the application folder; fixed, never from the environment
BODY = "ceres"
PACK = "M"
LICENSE_ID = "ETS-SYNTHETIC-TEST-ONLY"
REDISTRIBUTION = "SYNTHETIC_TEST_ONLY"
APPROVAL = "NONE: synthetic test geometry made in this repository; approves no real model and no third-party rights"
CREDIT = "EarthtoSpace synthetic test sphere (test only; not a model of the real body)"
RIGHTS_DOC = "SYNTHETIC_TEST_ONLY.md"
LOD_FILES = {lod: f"{BODY}-LOD{lod}.glb" for lod in C.GLB_LODS}
LOD_RGB = {0: (200, 56, 48), 1: (48, 184, 64), 2: (56, 72, 208)}  # one plain colour per file LOD: shows which was drawn
EXTERNAL_ENV = (C.ENV_SWITCH, C.ENV_DIR, C.ENV_MANIFEST)
LEVELS = len(C.GLB_LODS)  # engine levels 0 (coarsest) .. 2


def file_lod(level: int) -> int:
    """Engine level -> the file's LOD (0 = finest), by the registry's contract."""
    return C.glb_lod(level)

# The exact bytes (tools/body_slice_fixture.py; tests/test_m5d_body_slice.py writes them again and compares).
FILES = {
    C.MANIFEST_NAME: "8f6ce9d18761360924b2151d1c8c98c96a22b8efb145af641c9550856ad8d2ba",
    RIGHTS_DOC: "6b9a50ead5ffc65ea5bf0e4ae53e393db02dc7a1bc3033769523175513bb6b93",
    LOD_FILES[0]: "bda227b41696ab5f66ed16741fa51597c26bd85bba59dc5797c9b914cb8e5d48",
    LOD_FILES[1]: "3647f3a342d6c780cd14f584c1a9cd024459ea71f9e581394e05911cfc4acbe6",
    LOD_FILES[2]: "f7631467e4388beec05b43aed5899f67ae6a245a5af054185d8880ff1ac480dd",
}

REASON_GATE = f"{ENV_SLICE} must be exactly {SLICE_ID}"
REASON_MIXED = "the developer's external model switches are set; the test slice is never mixed with them"
REASON_NO_FOLDER = f"no slice folder at {SLICE_REL}"


def requested(env) -> bool:
    """The gate variable is present at all (its value is checked by ``source``)."""
    return bool(str(env.get(ENV_SLICE, "")).strip())


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _twins(app_root: Path, root: Path) -> list[str]:
    """Copies outside the one canonical place: the slice folder next to the EXE (a PyInstaller build keeps the
    application folder in _internal), and any model file or slice file name elsewhere under assets/bodies."""
    out = []
    if app_root.name == "_internal":
        top = app_root.parent / SLICE_REL
        if top.exists():
            out.append(f"second copy outside the canonical place: {SLICE_REL} next to the EXE")
    names = {n.casefold() for n in FILES} - {C.MANIFEST_NAME.casefold()}
    bodies = app_root / "assets" / "bodies"
    if bodies.is_dir():
        for p in sorted(bodies.rglob("*")):
            if not p.is_file() or p.is_relative_to(root):
                continue
            if p.suffix.lower() in (".glb", ".gltf") or p.name.casefold() in names:
                out.append(f"second copy outside the canonical place: {p.relative_to(app_root).as_posix()}")
    return out


def _entries(doc) -> list[str]:
    """Anything in the manifest other than exactly this one body, its three levels and its one rights record."""
    bad = []
    if not isinstance(doc, dict):
        return ["the manifest is not a JSON object"]
    if doc.get("slice_id") != SLICE_ID or doc.get("test_only") is not True:
        bad.append(f"unapproved entry: slice_id/test_only must be {SLICE_ID!r}/true")
    rights = doc.get("rights")
    if not isinstance(rights, dict) or sorted(rights) != [PACK]:
        bad.append(f"unapproved entry: rights must hold only {PACK!r}, found {sorted(rights) if isinstance(rights, dict) else rights!r}")
    else:
        r = rights[PACK]
        want = {"license_id": LICENSE_ID, "redistribution": REDISTRIBUTION, "credit": CREDIT, "approval": APPROVAL}
        for k, v in want.items():
            if not isinstance(r, dict) or r.get(k) != v:
                bad.append(f"unapproved entry: rights {PACK}.{k} is not the synthetic test record")
        doc_ref = r.get("third_party_doc") if isinstance(r, dict) else None
        if not isinstance(doc_ref, dict) or doc_ref.get("file") != RIGHTS_DOC:
            bad.append(f"unapproved entry: rights {PACK}.third_party_doc must be {RIGHTS_DOC}")
    models = doc.get("models")
    if not isinstance(models, list):
        return bad + ["unapproved entry: models is not a list"]
    for n, row in enumerate(models):
        b = row.get("body_id") if isinstance(row, dict) else None
        if b != BODY:
            bad.append(f"unapproved entry: models[{n}] is {b!r}; only {BODY!r} is in the slice")
            continue
        if row.get("pack") != PACK or row.get("rights_id") != PACK:
            bad.append(f"unapproved entry: models[{n}] pack/rights_id must be {PACK!r}")
        lods = row.get("lods") if isinstance(row.get("lods"), list) else []
        got = sorted((x.get("lod"), x.get("file")) for x in lods if isinstance(x, dict))
        if got != sorted(LOD_FILES.items()) or len(lods) != len(LOD_FILES):
            bad.append(f"unapproved entry: models[{n}] levels {got}, expected {sorted(LOD_FILES.items())}")
    if sum(isinstance(r, dict) and r.get("body_id") == BODY for r in models) != 1:
        bad.append(f"unapproved entry: {BODY!r} must have exactly one row")
    return bad


def check(app_root: Path | None = None) -> list[str]:
    """Problems with the bundled slice under ``app_root`` (default: the application folder; empty: exactly the pinned
    file set at the one place)."""
    app_root = Path(APP_ROOT if app_root is None else app_root)
    root = app_root / SLICE_REL
    if not root.is_dir():
        return [REASON_NO_FOLDER]
    try:
        if any(p.is_symlink() for p in [root, *root.parents] if p.is_relative_to(app_root)) or \
                not root.resolve().is_relative_to(app_root.resolve()):
            return ["the slice folder is a link or leaves the application folder"]
    except OSError as exc:
        return [f"the slice folder cannot be read ({type(exc).__name__})"]
    problems: list[str] = []
    seen: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            problems.append(f"unexpected link: {rel}")
        elif p.is_dir():
            problems.append(f"unexpected folder: {rel}")
        elif rel.casefold() in seen:
            problems.append(f"found twice: {seen[rel.casefold()]} and {rel}")
        else:
            seen[rel.casefold()] = rel
            if rel not in FILES:
                problems.append(f"unexpected file: {rel}")
    for name, sha in FILES.items():
        p = root / name
        if name not in seen.values():
            problems.append(f"missing file: {name}" + (" (the slice's runtime manifest)" if name == C.MANIFEST_NAME else ""))
        elif _sha(p) != sha:
            problems.append(f"modified: {name} is not the pinned synthetic file")
    problems += _twins(app_root, root)
    man = root / C.MANIFEST_NAME
    if man.is_file():
        try:
            problems += _entries(json.loads(man.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            problems.append(f"the manifest cannot be read ({type(exc).__name__})")
    return problems


class SliceModelSource(ModelSource):
    """ModelSource over the bundled slice only. In a packaged game it accepts exactly the synthetic test record of
    the one slice body instead of redistribution "APPROVED"."""

    release_refusal = "시험용 합성 묶음이 아님: 배포판에서는 쓰지 않음"

    def release_ok(self, body_id: str) -> bool:
        r = self._pack_rights(body_id)
        return (body_id == BODY and r.get("redistribution") == REDISTRIBUTION and r.get("license_id") == LICENSE_ID
                and r.get("approval") == APPROVAL)

    def credits(self) -> dict[str, str]:
        """Credit lines of what this source can draw (the runtime registry's own text)."""
        rep = getattr(self.registry, "_rep", None)
        if rep is None or BODY not in rep.models:
            return {}
        return {BODY: str(rep.rights.get(rep.models[BODY].rights_id, {}).get("credit", ""))}


def refused(why: str) -> SliceModelSource:
    return SliceModelSource(BodyAssetRegistry(why=why), why=why)


def source(env, app_root: Path | None = None, release: bool | None = None) -> SliceModelSource | None:
    """None unless the render switch is on and the gate is present; a refused source (existing view, reason in
    ``why``) for any problem; else the slice's registry. Never raises."""
    if not render_enabled(env) or not requested(env):
        return None
    try:
        if str(env.get(ENV_SLICE, "")).strip() != SLICE_ID:
            return refused(REASON_GATE)
        mixed = [k for k in EXTERNAL_ENV if str(env.get(k, "")).strip()]
        if mixed:
            return refused(f"{REASON_MIXED} ({', '.join(mixed)})")
        app_root = Path(APP_ROOT if app_root is None else app_root)
        problems = check(app_root)
        if problems:
            return refused("; ".join(problems))
        root = app_root / SLICE_REL
        reg = BodyAssetRegistry(validate(root, root / C.MANIFEST_NAME))
        if reg.available(BODY) != (True,) * len(C.GLB_LODS):
            return refused("the registry did not pass all three levels: " + "; ".join(reg.why(BODY))[:300])
        return SliceModelSource(reg, release=release_build() if release is None else release)
    except Exception as exc:  # noqa: BLE001 - a test feature must never stop the game
        return refused(f"{type(exc).__name__}: {exc}")
