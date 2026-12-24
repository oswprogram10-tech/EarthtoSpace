"""TEST-ONLY installed body slice R2: one synthetic Ceres at its canonical installed paths, drawn natively. Never a release.

Purpose (ETS-M5D-INSTALLED-BODY-SYNTHETIC-R2): prove the installed path for body models end to end - files at the
exact paths a cleared pack would use, the registry's checks, the renderer at every level - with a file set that is wholly
original, synthetic and disposable, before any real model is registered. Nothing here approves rights, changes a default
or touches the game's own model path:

* The game is not changed. ``game.engine1.session._model_source`` / ``ModelSource.from_env`` (external folder, default OFF,
  packaged game needs redistribution "APPROVED") are exactly #70's. This module is imported only by the packaged
  self-test (build/installer_selftest.py, when EARTHTOSPACE_SELFTEST_BODY_SLICE is set) and by tests; it hands its supplier
  straight to ``model_view.inspection_frame`` / ``frame.build_frame`` (their ``models`` argument).
* Only a disposable copy made by tools/stage_body_slice_test.py holds the files: the three GLBs at the canonical paths of
  build/body_glb_release_manifest.json (assets/bodies/glb/ceres/lod0|1|2.glb, under _internal), the slice's runtime
  manifest and its synthetic notice in assets/bodies/glb/ets-synthetic-slice/, and BODY_SLICE_TEST_BUILD.json next to the
  EXE (nonce, exact build commit, EXE and STAGE_MANIFEST SHA-256, file SHA-256). The release audit and the GLB allowlist
  refuse that copy (CI checks both); the 126 release rows stay PENDING.
* Isolated mode, all exact, nothing else turns it on: EARTHTOSPACE_SELFTEST_BODY_SLICE = draw | fallback | off;
  for draw/fallback ETS_M5D_BODY_RENDER=1 and ETS_M5D_BODY_SLICE_TEST=ETS-M5D-BODY-SLICE-SYNTH-01 (off: both unset);
  EARTHTOSPACE_SELFTEST_NONCE and ETS_M5D_BODY_SLICE_BUILD equal to the marker's nonce and build commit (= the
  STAGE_MANIFEST source commit); an isolated user-data folder outside the package. Any external model setting
  (ETS_M5D_BODY_ASSETS / EARTHTOSPACE_BODY_ASSET_DIR / _MANIFEST), dated-sky setting or other self-test case set at the same
  time: refused (exit 2) before anything is read.
* Exact files, pinned here independently of the manifest (``FILES``: bytes and SHA-256 of tools/body_slice_fixture.py).
  Anything missing, extra, twice (also by case), an alias-like name, a link, junction or other reparse point, an alternate
  data stream, a model file anywhere else in the package: refused, every body drawn the existing way. The registry
  (game.body_assets) still checks the manifest, size, SHA-256, rights document digest and validity date at every read, and
  ``ModelSource`` keeps its per-source token, throttled rights recheck and fallback.
* A packaged game draws a pack only with redistribution "APPROVED" (ModelSource.release). The supplier here is not the
  game's: it accepts exactly the synthetic record below for ceres (redistribution SYNTHETIC_TEST_ONLY, approval NONE) and
  nothing else, then applies ModelSource's own checks. A real pack can never pass: its bytes are not these bytes.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

SLICE_ID = "ETS-M5D-BODY-SLICE-SYNTH-01"
ENV_SLICE = "ETS_M5D_BODY_SLICE_TEST"
ENV_RENDER = "ETS_M5D_BODY_RENDER"
ENV_MODE = "EARTHTOSPACE_SELFTEST_BODY_SLICE"  # draw | fallback | off
ENV_EXPECT = "EARTHTOSPACE_SELFTEST_BODY_SLICE_EXPECT"  # fallback: JSON list of the exact problems the damage must cause
ENV_BUILD = "ETS_M5D_BODY_SLICE_BUILD"  # the exact build commit the caller expects (= marker = STAGE_MANIFEST)
MODES = ("draw", "fallback", "off")  # exact values only: no spaces, no other case (R3)

# Check names the independent compare (tools/stage_body_slice_test.py compare) requires, per case (R3).
CHECK_GATE = "isolated synthetic mode: exact gate, nonce, build, separate user data, no mixed settings"
CHECK_EXPECTED = "the damaged copy is refused with exactly the expected problems, nothing more or less (existing view)"
CHECK_INTACT = "the staged release files are intact; every bundle finding is the slice or its planted copy"
CHECK_BUILD = "build = staged release set + exactly the synthetic files"
CHECK_EXACT = "synthetic file set exact (pinned bytes, canonical paths, nothing else)"
CHECK_SUPPLIER = "the registry passes all three levels and the synthetic record only"
CHECK_CREDIT = "runtime registry credit is the synthetic test credit"
CHECK_GAME_PATH = "the game's own model path ignores the slice (no ceres level handed out)"
CHECK_SAVE = "representative game: save and load keep the state hash"
CHECK_READS = "cold then warm: each of the three files read once for all fixed and automatic frames, then re-used"
CHECK_EXPIRY = "rights expired while drawing: next recheck drops the model, the same frame is the existing view"
CHECK_FIXED, CHECK_AUTO = "fixed level ", "automatic step "  # name prefixes: 3 fixed and len(AUTO_PATH) automatic checks


def required_checks(case: str, native_run: bool) -> tuple[set[str], int, int]:
    """(check names that must be present and passed, fixed-level checks, automatic-step checks) for a passed report."""
    names = {CHECK_GATE, CHECK_GAME_PATH, CHECK_SAVE}
    names |= {CHECK_EXPECTED, CHECK_INTACT} if case == "fallback" else {CHECK_BUILD, CHECK_EXACT}
    if case == "draw":
        names |= {CHECK_SUPPLIER, CHECK_CREDIT} | ({CHECK_READS, CHECK_EXPIRY} if native_run else set())
    return names, (3 if native_run else 0), (len(AUTO_PATH) if native_run else 0)


def parse_expected(raw) -> tuple[list[str] | None, str]:
    """The fallback expectation: a JSON list of distinct, non-empty problem lines (exact text, nothing stripped)."""
    if not isinstance(raw, str):
        return None, f"{ENV_EXPECT} is not set"
    def pairs(items):
        raise ValueError("objects are not allowed")
    try:
        v = json.loads(raw, object_pairs_hook=pairs)
    except ValueError as exc:
        return None, f"{ENV_EXPECT} must be a JSON list of the exact expected problems ({exc})"
    if (not isinstance(v, list) or not v or not all(isinstance(x, str) and x and x == x.strip() for x in v)
            or len(set(v)) != len(v)):
        return None, f"{ENV_EXPECT} must be a non-empty JSON list of distinct, exact problem lines"
    return v, ""
SCHEMA = "ets-body-slice-selftest/3"  # /3 (R3): fallback reports carry expected_problems (exact list)
MARKER = "BODY_SLICE_TEST_BUILD.json"
MARKER_SCHEMA = "ets-body-slice-test-build/1"
MARKER_KEYS = ("schema", "test_only", "not_a_release", "slice_id", "body", "nonce", "build_commit", "exe_sha256",
               "stage_manifest_sha256", "files")
EXIT_NOT_RUN = 3  # every other check passed but the native draw could not run (no GL context): never a pass

BODY = "ceres"
PACK = "M"
GLB_ROOT = "assets/bodies/glb"  # under the application folder (_internal in a PyInstaller build)
LOD_REL = {lod: f"{BODY}/lod{lod}.glb" for lod in (0, 1, 2)}  # = the release manifest's payload_path under GLB_ROOT
NOTICE_DIR = "ets-synthetic-slice"
MANIFEST_REL = f"{NOTICE_DIR}/body_assets_manifest.json"
NOTICE_REL = f"{NOTICE_DIR}/SYNTHETIC_TEST_ONLY.md"
LICENSE_ID = "ETS-SYNTHETIC-TEST-ONLY"
REDISTRIBUTION = "SYNTHETIC_TEST_ONLY"
APPROVAL = "NONE: synthetic test geometry made in this repository; approves no real model and no third-party rights"
CREDIT = "EarthtoSpace synthetic test sphere (test only; not a model of the real body)"
VALID_UNTIL = "2099-12-31"  # lets a test move the registry's clock past it (expiry path); not a rights decision
LOD_RGB = {0: (200, 56, 48), 1: (48, 184, 64), 2: (56, 72, 208)}  # one plain colour per file LOD: shows which was drawn

# (bytes, SHA-256) of each file, relative to GLB_ROOT: tools/body_slice_fixture.py writes them, tests write them again.
FILES = {
    LOD_REL[0]: (46776, "bda227b41696ab5f66ed16741fa51597c26bd85bba59dc5797c9b914cb8e5d48"),
    LOD_REL[1]: (12972, "3647f3a342d6c780cd14f584c1a9cd024459ea71f9e581394e05911cfc4acbe6"),
    LOD_REL[2]: (4516, "f7631467e4388beec05b43aed5899f67ae6a245a5af054185d8880ff1ac480dd"),
    MANIFEST_REL: (1629, "ec20e37910f7f237fcab5c24f35ef142fe6a01b9afd8b50943553c5dfec132e1"),
    NOTICE_REL: (638, "6df620f601e64bbf27e179b7ce997c886a430e905befd4d508750ba921b0aeee"),
}
MODEL_SUFFIXES = (".glb", ".gltf")
REPARSE = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: symlinks, junctions and every other reparse point
SLICE_PX = 128  # fixed-level pictures
AUTO_PX = 256  # automatic pictures: tall enough that the projected radius passes both thresholds (160 / 700 px)
# Automatic run: camera distance in body radii -> the engine level the real selector (frame.BODY_LOD_PX, hysteresis)
# must choose at AUTO_PX with a 40 degree field of view: far, mid, hysteresis band (stays), near, far, band (stays), re-entry.
AUTO_PATH = ((10.0, 0), (2.0, 1), (2.6, 1), (1.1, 2), (10.0, 0), (2.6, 0), (1.1, 2))


def glb_lod(level: int) -> int:
    return 2 - level  # game.body_assets.contract.glb_lod (a test keeps them equal); engine 0 = coarsest, file 0 = finest


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _no_duplicate_keys(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"key {k!r} appears twice")
        out[k] = v
    return out


def _json(p: Path):
    return json.loads(Path(p).read_text(encoding="utf-8"), object_pairs_hook=_no_duplicate_keys)


# ---------------------------------------------------------------------------------------------- the file set
def is_reparse(p: Path) -> bool:
    """A symlink, junction or other reparse point (or unreadable: fail closed)."""
    try:
        st = os.lstat(p)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & REPARSE:
        return True
    try:
        return bool(Path(p).is_junction())
    except (AttributeError, OSError):
        return False


def extra_streams(p: Path) -> list[str]:
    """Windows NTFS: named data streams of a file (``file:name``); a plain file has only ``::$DATA``. Elsewhere []."""
    if os.name != "nt":
        return []
    import ctypes
    from ctypes import wintypes

    class FindStreamData(ctypes.Structure):
        _fields_ = [("StreamSize", ctypes.c_longlong), ("cStreamName", ctypes.c_wchar * 296)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.FindFirstStreamW.restype = wintypes.HANDLE
    k.FindFirstStreamW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.FindNextStreamW.restype = wintypes.BOOL
    k.FindNextStreamW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k.FindClose.argtypes = [wintypes.HANDLE]
    d = FindStreamData()
    h = k.FindFirstStreamW(str(p), 0, ctypes.byref(d), 0)
    if h is None or h == wintypes.HANDLE(-1).value:
        return [f"<the streams cannot be listed: error {ctypes.get_last_error()}>"]
    names = []
    try:
        while True:
            names.append(d.cStreamName)
            if not k.FindNextStreamW(h, ctypes.byref(d)):
                break
    finally:
        k.FindClose(h)
    return [n for n in names if n != "::$DATA"]


def _walk(base: Path):
    """(path, is_dir, problem) for everything under ``base``; never enters a link, junction or reparse point."""
    try:
        entries = sorted(os.scandir(base), key=lambda e: e.name)
    except OSError as exc:
        yield base, True, f"cannot be listed ({type(exc).__name__})"
        return
    for e in entries:
        p = Path(e.path)
        if is_reparse(p):
            yield p, False, "link, junction or reparse point"
            continue
        is_dir = e.is_dir(follow_symlinks=False)
        yield p, is_dir, ""
        if is_dir:
            yield from _walk(p)


def _alias_like(name: str) -> bool:
    return ":" in name or name != name.rstrip(". ") or "~" in name


def slice_rels() -> dict[str, str]:
    """application-folder-relative path -> pinned SHA-256."""
    return {f"{GLB_ROOT}/{rel}": sha for rel, (_n, sha) in FILES.items()}


def check(install_dir: Path, app_root: Path, staged: set[str]) -> list[str]:
    """Problems with the synthetic file set (empty: exactly the pinned files at their one place and nothing else under
    assets/bodies but the staged release files; no model file or slice file name anywhere else in the package)."""
    install_dir, app_root = Path(install_dir), Path(app_root)
    problems: list[str] = []
    want = slice_rels()
    allowed = {r for r in staged if r.startswith("assets/bodies/")} | set(want)
    dirs = {"/".join(r.split("/")[:n]) for r in allowed for n in range(1, r.count("/") + 1)}
    for rel in ("assets", "assets/bodies", GLB_ROOT, f"{GLB_ROOT}/{BODY}", f"{GLB_ROOT}/{NOTICE_DIR}"):
        p = app_root / rel
        if os.path.lexists(p) and is_reparse(p):
            problems.append(f"link, junction or reparse point: {rel}")
    if problems:
        return problems
    seen: dict[str, str] = {}
    bodies = app_root / "assets" / "bodies"
    for p, is_dir, why in (_walk(bodies) if bodies.is_dir() else ()):
        rel = p.relative_to(app_root).as_posix()
        if why:
            problems.append(f"{why}: {rel}")
            continue
        key = rel.casefold()
        if key in seen:
            problems.append(f"found twice (by case): {seen[key]} and {rel}")
            continue
        seen[key] = rel
        if _alias_like(p.name):
            problems.append(f"alias-like name: {rel}")
        elif is_dir and rel not in dirs:
            problems.append(f"unexpected folder: {rel}")
        elif not is_dir and rel not in allowed:
            problems.append(f"unexpected file: {rel}")
    for rel, sha in want.items():
        p = app_root / rel
        n = FILES[rel[len(GLB_ROOT) + 1:]][0]
        if rel not in seen.values() or not p.is_file():
            problems.append(f"missing file: {rel}")
            continue
        size = p.stat().st_size
        if size != n:
            problems.append(f"size: {rel} has {size} bytes, the pinned synthetic file {n}")
        elif _sha(p) != sha:
            problems.append(f"modified: {rel} is not the pinned synthetic file")
        for s in extra_streams(p):
            problems.append(f"alternate data stream: {rel}{s if s.startswith(':') else ' ' + s}")
    names = {Path(r).name.casefold() for r in want} | {MARKER.casefold()}
    for p, _is_dir, why in _walk(install_dir):
        rel = p.relative_to(install_dir).as_posix()
        in_app = p.is_relative_to(app_root)
        arel = p.relative_to(app_root).as_posix() if in_app else None
        if why or _is_dir or (in_app and arel in want) or rel == MARKER:
            continue
        if p.suffix.lower() in MODEL_SUFFIXES or p.name.casefold() in names:
            if not (in_app and arel.startswith("assets/bodies/")):  # those are reported above
                problems.append(f"second copy or model file outside the canonical place: {rel}")
    return problems


# ---------------------------------------------------------------------------------------------- isolated mode
def mixed_settings(env) -> list[str]:
    """External or other self-test settings that must never be combined with the slice."""
    names = ("ETS_M5D_BODY_ASSETS", "EARTHTOSPACE_BODY_ASSET_DIR", "EARTHTOSPACE_BODY_ASSET_MANIFEST",
             "EARTHTOSPACE_SELFTEST_SKY_CASE", "EARTHTOSPACE_SKY_KERNEL_DIR", "EARTHTOSPACE_SKY_SATELLITE_DIR",
             "EARTHTOSPACE_SKY_SATELLITES", "EARTHTOSPACE_SELFTEST_ALLOW_REAL")
    return [k for k in names if str(env.get(k, "")).strip()]


def gate_problems(env, mode, install_dir: Path) -> list[str]:
    out = []
    if not isinstance(mode, str) or mode not in MODES:
        return [f"{ENV_MODE} must be one of {MODES}, got {mode!r}"]
    render, gate = env.get(ENV_RENDER), env.get(ENV_SLICE)
    if mode == "off":
        if render or gate:
            out.append(f"case off: {ENV_RENDER} and {ENV_SLICE} must both be unset")
    else:
        if render != "1":
            out.append(f"{ENV_RENDER} must be exactly 1")
        if gate != SLICE_ID:
            out.append(f"{ENV_SLICE} must be exactly {SLICE_ID}")
    if mode == "fallback":
        _v, why = parse_expected(env.get(ENV_EXPECT))
        if why:
            out.append(why)
    elif env.get(ENV_EXPECT) is not None:
        out.append(f"{ENV_EXPECT} is set exactly for case fallback")
    mixed = mixed_settings(env)
    if mixed:
        out.append("mixed settings are never combined with the synthetic slice: " + ", ".join(mixed))
    ud = str(env.get("EARTHTOSPACE_USER_DATA", "")).strip()
    if not ud:
        out.append("EARTHTOSPACE_USER_DATA must name an isolated user-data folder")
    else:
        u, i = Path(ud).resolve(), Path(install_dir).resolve()
        if u.is_relative_to(i) or i.is_relative_to(u):
            out.append("the user-data folder and the package folder must be apart")
    return out


def marker_problems(install_dir: Path, env, exe_sha256: str, stage_manifest: Path) -> list[str]:
    """BODY_SLICE_TEST_BUILD.json must name this run's nonce, the exact build and this EXE and these files."""
    p = Path(install_dir) / MARKER
    if not p.is_file() or is_reparse(p):
        return [f"{MARKER} is missing next to the EXE (not a staged synthetic test copy)"]
    try:
        m = _json(p)
    except (OSError, ValueError) as exc:
        return [f"{MARKER} cannot be read ({type(exc).__name__}: {exc})"]
    if not isinstance(m, dict) or tuple(sorted(m)) != tuple(sorted(MARKER_KEYS)):
        return [f"{MARKER} must hold exactly the keys {MARKER_KEYS}"]
    out = []
    try:
        commit = _json(stage_manifest).get("source_commit")
    except (OSError, ValueError, AttributeError):
        commit = None
    nonce, build = str(env.get("EARTHTOSPACE_SELFTEST_NONCE", "")), env.get(ENV_BUILD)
    checks = {
        "schema": m["schema"] == MARKER_SCHEMA,
        "test_only": m["test_only"] is True,
        "not_a_release": m["not_a_release"] is True,
        "slice_id": m["slice_id"] == SLICE_ID,
        "body": m["body"] == BODY,
        "nonce (= EARTHTOSPACE_SELFTEST_NONCE, not empty)": bool(nonce) and m["nonce"] == nonce,
        f"build_commit (= {ENV_BUILD} = STAGE_MANIFEST source_commit)": (
            isinstance(build, str) and len(build) == 40 and m["build_commit"] == build == commit),
        "exe_sha256 (= this EXE)": m["exe_sha256"] == exe_sha256,
        "stage_manifest_sha256 (= STAGE_MANIFEST.json next to the EXE)": m["stage_manifest_sha256"] == _sha(stage_manifest),
        "files (= the pinned synthetic files)": m["files"] == slice_rels(),
    }
    out += [f"{MARKER}: {k} does not match" for k, ok in checks.items() if not ok]
    return out


# ---------------------------------------------------------------------------------------------- the supplier
def _model_source_class():
    from game.engine1.adapters.body_models import ModelSource

    class SyntheticSlice(ModelSource):
        """ModelSource over the synthetic copy only. Its own rule replaces "redistribution APPROVED": exactly the synthetic
        record for ceres; then ModelSource.allowed (registry rights recheck: manifest, notice digest, validity date)."""

        reads = 0

        def synthetic_ok(self, body_id: str) -> bool:
            r = self._pack_rights(body_id)
            return (body_id == BODY and r.get("redistribution") == REDISTRIBUTION and r.get("license_id") == LICENSE_ID
                    and r.get("approval") == APPROVAL and r.get("credit") == CREDIT)

        def allowed(self, body_id: str, force: bool = False) -> bool:
            if body_id not in self._blocked and not self.synthetic_ok(body_id):
                self.block(body_id, "not the synthetic test record: never drawn")
                return False
            return super().allowed(body_id, force)

        def mesh(self, body_id: str, lod: int):
            if (body_id, lod) not in self._meshes and (body_id, lod) not in self._failed:
                self.reads += 1
            return super().mesh(body_id, lod)

    return SyntheticSlice


def supplier(app_root: Path, clock=None):
    """(the supplier, "") over a checked copy, or (None, reason). Call ``check`` first; this adds the registry's verdict."""
    from game.body_assets.registry import BodyAssetRegistry
    from game.body_assets.validate import validate

    root = Path(app_root) / GLB_ROOT
    reg = BodyAssetRegistry(validate(root, root / MANIFEST_REL))
    if reg.available(BODY) != (True, True, True):
        return None, "the registry did not pass all three levels: " + "; ".join(reg.why(BODY))[:300]
    rep = reg._rep
    if sorted(rep.models) != [BODY] or sorted(rep.rights) != [PACK]:
        return None, f"the registry holds more than the synthetic body: {sorted(rep.models)} / {sorted(rep.rights)}"
    cls = _model_source_class()
    ms = cls(reg, release=False, **({"clock": clock} if clock is not None else {}))
    if not ms.synthetic_ok(BODY):
        return None, "not the synthetic test record"
    return ms, ""


# ---------------------------------------------------------------------------------------------- native draw
def gl_context():
    """(context, "") or (None, reason). Windows: the default WGL context (a hidden window). Linux: EGL first; a GLX context
    on a virtual X server can end the process with an X error instead of raising, so it is tried only without EGL."""
    import moderngl

    tries = [{"backend": "egl"}, {}] if sys.platform.startswith("linux") else [{}]
    last = None
    for kw in tries:
        try:
            return moderngl.create_standalone_context(require=330, **kw), ""
        except Exception as exc:  # noqa: BLE001
            last = exc
    return None, f"{type(last).__name__}: {last}"


def _pixels(img):
    import numpy as np

    return (np.clip(img, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)


def _row(img, base, drawn, ref) -> dict:
    disc = img.astype(int).sum(-1) > 30
    mean = img[disc].mean(axis=0).round(1).tolist() if disc.any() else [0.0, 0.0, 0.0]
    return {"lod": ref.lod if ref is not None else None, "drawn": bool(drawn), "cover": int(disc.sum()), "mean_rgb": mean,
            "image_sha256": hashlib.sha256(img.tobytes()).hexdigest(),
            "existing_view_sha256": hashlib.sha256(base.tobytes()).hexdigest()}


def _colour_is(row: dict, lod: int) -> bool:
    import numpy as np

    return int(np.argmax(row["mean_rgb"])) == int(np.argmax(LOD_RGB[lod])) and row["cover"] > 200


def auto_frame(models, lod_state, distance_radii: float, px: int = AUTO_PX):
    """A frame of ceres from ``distance_radii`` body radii with the engine's REAL level selector (frame.LodState defaults,
    kept across frames by the caller): no forced thresholds. The inspection scene places ceres 1 AU from the star
    (catalogue inspection of one of the 42 bodies, not a dated position)."""
    from game.engine1.adapters import model_view as V
    from game.engine1.assets import AssetStore
    from game.engine1.camera import OrbitState
    from game.engine1.frame import build_frame
    from game.engine1.nav import BODY as BODY_LEVEL
    from game.engine1.nav import Navigator, View

    sc = V.inspection_scene(BODY)
    nav = Navigator(sc)
    view = View(BODY_LEVEL, BODY)
    nav.stack.append(view)
    orbit = OrbitState(0.0, 0.0, sc.bodies[BODY].radius_m * distance_radii, 40.0)
    nav.orbits[view] = orbit
    return build_frame(nav, view, nav.camera(view, 0.0, orbit), 0.0, px, px, lod_state, AssetStore(), models=models)


def native(rep, ms, mode: str, out: Path | None = None) -> dict:
    """The real native draw (explore renderer, not just the loader): fixed levels through model_view.inspection_frame,
    then a separate automatic run with the real selector, warm frames, and (draw) a rights expiry while drawing."""
    from game.engine1.adapters import model_view as V
    from game.engine1.frame import BODY_LOD_PX, LodState
    from game.engine1.render import EngineRenderer, render_offscreen

    ctx, why = gl_context()
    if ctx is None:
        return {"status": "NOT_RUN", "why": why}
    info: dict = {"status": "RUN", "gl": {k: ctx.info.get(k, "") for k in ("GL_VENDOR", "GL_RENDERER", "GL_VERSION")},
                  "thresholds_px": list(BODY_LOD_PX)}
    r = EngineRenderer(ctx, None)
    draw = mode == "draw"
    reads0 = getattr(ms, "reads", 0)

    def render(frame):
        r.assets = None
        img = _pixels(render_offscreen(frame, None, {}, {}, ctx=ctx, renderer=r))
        return img, BODY in r.models_drawn

    try:
        fixed = []
        for k in range(3):
            base, _ = render(V.inspection_frame(None, BODY, k, V.SHOTS[0], SLICE_PX, SLICE_PX))
            frame = V.inspection_frame(ms, BODY, k, V.SHOTS[0], SLICE_PX, SLICE_PX)
            img, drawn = render(frame)
            ref = next((bd.model for bd in frame.bodies if bd.id == BODY), None)
            row = {"level": k, "selector": "forced (model_view.FORCE): fixed level, not automatic", **_row(img, base, drawn, ref)}
            if out is not None:
                row["picture"] = _png(img, out.with_name(f"{out.stem}_fixed{k}.png"))
            lod = glb_lod(k)
            if draw:
                ok = drawn and ref is not None and ref.lod == lod and _colour_is(row, lod) and row["image_sha256"] != row["existing_view_sha256"]
                rep.add(f"{CHECK_FIXED}{k}: LOD{lod} at assets/bodies/glb/{LOD_REL[lod]} drawn natively in its own colour", ok, json.dumps(row))
            else:
                rep.add(f"{CHECK_FIXED}{k}: the existing view, pixel for pixel", not drawn and row["image_sha256"] == row["existing_view_sha256"], json.dumps(row))
            fixed.append(row)
        info["fixed"] = fixed

        lod_m, lod_b = LodState(), LodState()
        auto, first_near = [], None
        for n, (dist, want) in enumerate(AUTO_PATH):
            fb = auto_frame(None, lod_b, dist)
            base, _ = render(fb)
            fm = auto_frame(ms, lod_m, dist)
            img, drawn = render(fm)
            bd = next(b for b in fm.bodies if b.id == BODY)
            row = {"step": n, "distance_radii": dist, "projected_px": round(bd.radius_px, 1), "level": lod_m.body(BODY).level,
                   "selector": "automatic (frame.BODY_LOD_PX with hysteresis)", **_row(img, base, drawn, bd.model)}
            ok = row["level"] == want and lod_b.body(BODY).level == want
            if draw:
                ok = ok and drawn and bd.model is not None and bd.model.lod == glb_lod(want) and _colour_is(row, glb_lod(want))
                if want == 2 and first_near is None:
                    first_near = row["image_sha256"]
                elif want == 2:
                    ok = ok and row["image_sha256"] == first_near  # re-entry: the same picture as the first near frame
            else:
                ok = ok and not drawn and row["image_sha256"] == row["existing_view_sha256"]
            rep.add(f"{CHECK_AUTO}{n} ({dist:g} radii, {row['projected_px']} px): engine level {want}"
                    + (f", LOD{glb_lod(want)} drawn" if draw else ", existing view"), ok, json.dumps(row))
            auto.append(row)
        info["automatic"] = auto
        info["automatic_changes"] = lod_m.body(BODY).changes
        if draw:
            info["reads"] = ms.reads - reads0
            rep.add(CHECK_READS, info["reads"] == 3, str(info["reads"]))
            info["expiry"] = _expire(rep, ms, render, lod_m)
    finally:
        r.release()
        ctx.release()
    return info


def _expire(rep, ms, render, lod_m) -> dict:
    """Rights expiry while drawing (the registry's own clock moved past valid_until, nothing on disk changed): after the
    next throttled recheck the body is no longer handed out and the very same frame is the existing view."""
    import datetime

    from game.body_assets.validate import _date

    from game.engine1.adapters.body_models import RECHECK_S
    from game.engine1.frame import LodState

    reg = ms.registry._rep
    reg.today = lambda: _date(VALID_UNTIL) + datetime.timedelta(days=1)
    now = [float(ms.clock()) + RECHECK_S + 1.0]
    ms.clock = lambda: now[0]
    fm = auto_frame(ms, lod_m, 1.1)
    img, drawn = render(fm)
    base, _ = render(auto_frame(None, LodState(), 1.1))
    why = ms.registry.why(BODY)
    row = {"drawn": bool(drawn), "model": next((b.model for b in fm.bodies if b.id == BODY), None) is not None,
           "same_as_existing_view": hashlib.sha256(img.tobytes()).digest() == hashlib.sha256(base.tobytes()).digest(),
           "live_keys": len(ms.live_keys()), "status": ms.status(BODY), "registry": [w for w in why if "RIGHTS" in w]}
    ok = not drawn and not row["model"] and row["same_as_existing_view"] and row["live_keys"] == 0 and any("RIGHTS_EXPIRED" in w for w in why)
    rep.add(CHECK_EXPIRY, ok, json.dumps(row, ensure_ascii=False))
    return row


def _png(img, path: Path) -> str:
    try:
        from PIL import Image

        Image.fromarray(img).save(path)
        return path.name
    except Exception as exc:  # noqa: BLE001 - pictures are evidence only
        return f"not written ({type(exc).__name__})"


# ---------------------------------------------------------------------------------------------- the run
def game_and_save(rep, env, mode: str) -> dict:
    """A representative game (M1, seed 42, 3 weeks) and its save: the slice draws nothing into the simulation, so the state
    hash and the save bytes are the same in every case (compared across the reports)."""
    from build.numba_cache import resolve_resource
    from game import user_paths
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    core = SimulationCore.load_scenario(str(resolve_resource("data/m1_scenario.json")), seed=42)
    for _ in range(3):
        core.step_week()
    path = save_simulation(core, user_paths.saves_dir(env) / f"body_slice_{mode}.sgs")
    h = core.state.compute_state_hash()
    back = load_simulation(path).state.compute_state_hash()
    rep.add(CHECK_SAVE, back == h, str(path))
    return {"state_hash": h, "save_sha256": _sha(path), "week": int(core.state.current_week)}


def bundle_lines(rels) -> set[str]:
    """What installer_selftest.verify_bundle says about the complete slice and nothing else."""
    out = {f"not staged: {r}" for r in rels}
    return out | {f"NOT_APPROVED file in the package: {r}" for r in rels if r.lower().endswith(MODEL_SUFFIXES)}


def game_path_ignores_slice(env) -> dict:
    """The game's own model path (session._model_source -> ModelSource.from_env) with this very environment: it reads no
    slice file and hands out no ceres level (no external folder is set; a packaged game needs redistribution APPROVED)."""
    from game.engine1.session import _model_source

    ms = _model_source(env)
    refs = [ms.resolve(BODY, k) if ms is not None else None for k in range(3)]
    return {"source": type(ms).__name__ if ms is not None else None, "why": getattr(ms, "why", None),
            "release": getattr(ms, "release", None), "ceres_levels": [r is not None for r in refs]}


def run(env, rep, result: dict, *, install_dir: Path | None = None, app_root: Path | None = None,
        exe: Path | None = None, out: Path | None = None) -> int:
    """The body-slice self-test. 0 passed, 1 a check failed, 2 refused (not the isolated mode), 3 native draw not run."""
    from build import installer_selftest as ST

    frozen = bool(getattr(sys, "frozen", False))
    if install_dir is None:
        if not frozen:
            rep.add("packaged synthetic test copy", False, "the body-slice self-test runs only in a staged packaged copy")
            return 2
        from build.numba_cache import resolve_app_root

        install_dir, app_root, exe = Path(sys.executable).resolve().parent, resolve_app_root(), Path(sys.executable)
    install_dir, app_root, exe = Path(install_dir), Path(app_root), Path(exe)
    mode = env.get(ENV_MODE)  # exact: " draw " or "Draw" is refused by gate_problems, never normalised (R3)
    result.update({"selftest": SCHEMA, "case": mode, "slice_id": SLICE_ID, "body": BODY, "frozen": frozen,
                   "position": "inspection of one of the 42 catalogue bodies at 1 AU; not a dated sky position",
                   "executable_sha256": _sha(exe)})
    manifest, choice = ST.stage_manifest_choice(install_dir)
    gate = gate_problems(env, mode, install_dir) + choice
    if manifest is not None:
        gate += marker_problems(install_dir, env, result["executable_sha256"], manifest)
        result["stage_manifest_sha256"] = _sha(manifest)
    result["marker_sha256"] = _sha(install_dir / MARKER) if (install_dir / MARKER).is_file() else None
    rep.add(CHECK_GATE, not gate,
            "; ".join(gate) or f"case {mode}")
    if gate:
        return 2
    result["paths"] = ST._step_paths(rep, env)
    staged = {f["path"] for f in _json(manifest)["files"]}
    findings = ST.verify_bundle(app_root, manifest, install_dir)
    want = bundle_lines(slice_rels())
    problems = check(install_dir, app_root, staged)
    result["bundle_findings"], result["slice_problems"] = sorted(findings), problems
    if mode == "fallback":
        expect, _why = parse_expected(env.get(ENV_EXPECT))
        result["expected_problems"] = expect
        # R3: exactly the one expected damage state. A second, unexpected problem (another damage at the same time) fails.
        rep.add(CHECK_EXPECTED, sorted(problems) == sorted(expect) and len(problems) == len(expect),
                json.dumps({"expected": expect, "problems": problems}, ensure_ascii=False)[:900])
        twin = "second copy outside the application folder: assets/"
        rep.add(CHECK_INTACT,
                bool(findings) and not any(f.startswith(("missing: ", "changed: ", "STAGE_MANIFEST")) for f in findings)
                and all("assets/bodies/" in f or f.startswith(twin) for f in findings), "; ".join(findings)[:600])
    else:
        rep.add(CHECK_BUILD, set(findings) == want and len(findings) == len(want),
                "; ".join(sorted(set(findings) ^ want))[:600] or f"exactly the {len(want)} slice findings")
        rep.add(CHECK_EXACT, not problems, "; ".join(problems)[:600])
    ms = None
    if mode == "draw" and not problems:
        ms, why = supplier(app_root)
        rep.add(CHECK_SUPPLIER, ms is not None, why)
        if ms is not None:
            credit = {BODY: ms.registry.model(BODY, 2).credit}
            rep.add(CHECK_CREDIT, credit == {BODY: CREDIT}, str(credit))
            result["credits"] = credit
    result["game_path"] = game_path_ignores_slice(env)
    rep.add(CHECK_GAME_PATH,
            result["game_path"]["ceres_levels"] == [False, False, False] and result["game_path"]["release"] in (None, frozen),
            json.dumps(result["game_path"], ensure_ascii=False))
    result["game"] = game_and_save(rep, env, mode)
    result["native"] = native(rep, ms, mode, out) if rep.passed else {"status": "NOT_RUN", "why": "an earlier check failed"}
    if not rep.passed:
        return 1
    return 0 if result["native"]["status"] == "RUN" else EXIT_NOT_RUN
