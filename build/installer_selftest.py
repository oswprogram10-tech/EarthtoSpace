"""Headless self-check of an installed or packaged build (installer foundation r1; never used in normal play).

``build/m2_app.py`` runs it instead of opening a window when ``EARTHTOSPACE_SELFTEST`` is set. The installer probe
(``tools/ci_installer_probe.py``) starts the installed EXE three times with it: the first start creates a sentinel save, a
sentinel user theme and a settings file in an isolated user-data folder, the later starts (also after uninstall and
reinstall) prove they are untouched and still load. It also proves, from a foreign working directory, that bundled data is
found without the working directory, and (packaged build only) that the bundled data, assets and built-in theme are
exactly the staged, approved set of ``STAGE_MANIFEST.json`` with no 3D model or kernel file anywhere.

Safety: it refuses to run unless ``EARTHTOSPACE_USER_DATA`` points to an isolated folder (or
``EARTHTOSPACE_SELFTEST_ALLOW_REAL=1``), so it can never touch a player's real saves, settings or themes.
Result: JSON written to ``EARTHTOSPACE_SELFTEST_OUT`` (a windowed EXE has no console); exit code 0 = all checks passed.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import traceback
from pathlib import Path

ENV_FLAG = "EARTHTOSPACE_SELFTEST"
ENV_OUT = "EARTHTOSPACE_SELFTEST_OUT"
ENV_ALLOW_REAL = "EARTHTOSPACE_SELFTEST_ALLOW_REAL"
STATE_FILE = "selftest_state.json"  # sidecar in the user-data root: what start 1 recorded
FORBIDDEN_SUFFIXES = (".glb", ".gltf", ".blend", ".bsp", ".bpc", ".bds", ".dsk", ".tpc", ".tls", ".nbc", ".nbi")  # .nbc/.nbi: build-time Numba cache
FORBIDDEN_NAMES: tuple[str, ...] = ()  # celestial metadata R1: the two S32 metadata files are staged (release_assets_policy.json)
ENV_LAYOUT = "EARTHTOSPACE_SELFTEST_LAYOUT"  # expected position of the user-data folder: separate | inside | contains
LAYOUTS = ("separate", "inside", "contains")
MOD_FILES = {"mods/dummy_mod/mod.json": (json.dumps({"id": "dummy_mod", "note": "installer probe sentinel; the game never reads it"}, sort_keys=True) + "\n").encode("utf-8"),
             "mods/dummy_mod/payload.bin": bytes(range(256)) * 64}
STAGED_ROOTS = ("data", "assets", "game/themes/builtin")  # the roots tools/stage_release_assets.py fills
SEED_THEME = {"theme_id": "user.selftest", "schema_version": 1, "game_version_compat": ">=0.1", "display_name": "selftest",
              "author": "installer probe", "license": "CC0-1.0", "eras": [2]}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})
        return bool(ok)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c["ok"] for c in self.checks)


def verify_bundle(app_root: Path, manifest_path: Path) -> list[str]:
    """Problems found comparing a packaged app folder with its STAGE_MANIFEST.json (empty = exactly the staged set).

    Checks every staged file by SHA-256, reports files in the staged roots that are not in the manifest, and reports any
    3D model or kernel file anywhere under the app folder."""
    problems: list[str] = []
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    listed = {f["path"]: f for f in m["files"]}
    for rel, f in listed.items():
        p = app_root / rel
        if not p.is_file():
            problems.append(f"missing: {rel}")
        elif p.stat().st_size != f["bytes"] or _sha(p) != f["sha256"]:
            problems.append(f"changed: {rel}")
    for root in STAGED_ROOTS:
        base = app_root / root
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                rel = p.relative_to(app_root).as_posix()
                if p.is_file() and rel not in listed:
                    problems.append(f"not staged: {rel}")
    for p in sorted(app_root.rglob("*")):
        if p.is_file() and (p.suffix.lower() in FORBIDDEN_SUFFIXES or p.name in FORBIDDEN_NAMES):
            problems.append(f"NOT_APPROVED file in the package: {p.relative_to(app_root).as_posix()}")
    from build.dist_metadata import find_leaks

    for rel in find_leaks(app_root):  # a developer/build path recorded in package metadata (pip's direct_url.json)
        problems.append(f"developer or build path in package metadata: {rel}")
    registry = app_root / "assets" / "manifest" / "detail_map_assets.json"
    if registry.is_file() and b"pending_sources" in registry.read_bytes():
        problems.append("development-only 'pending_sources' is in the packaged detail registry")
    return problems


def install_root() -> Path:
    """The install folder: the folder of the EXE in a packaged build (the PyInstaller data folder lies inside it), else the source tree."""
    from build.numba_cache import resolve_app_root

    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else resolve_app_root().resolve()


def actual_layout(ud: Path, root: Path) -> str:
    if ud == root or ud.is_relative_to(root):
        return "inside"  # the player's folder sits inside the install folder
    if root.is_relative_to(ud):
        return "contains"  # the install folder sits inside the player's folder
    return "separate"


def _step_paths(rep: _Report, env) -> dict:
    from build.numba_cache import resolve_app_root
    from game import user_paths

    root = resolve_app_root().resolve()
    inst = install_root()
    ud = user_paths.user_data_root(env).resolve()
    info = {"cwd": os.getcwd(), "frozen": bool(getattr(sys, "frozen", False)), "executable": sys.executable,
            "app_root": str(root), "install_root": str(inst), "user_data_root": str(ud)}
    want = str(env.get(ENV_LAYOUT, "separate")).strip() or "separate"
    got = actual_layout(ud, inst)
    rep.add(f"user data layout is '{want}' (user data vs install folder)", want in LAYOUTS and got == want, f"actual '{got}': {ud} vs {inst}")
    return info


def _step_resources(rep: _Report) -> None:
    """Bundled data must come from the application's own folders. With a foreign working directory that holds broken copies,
    that is proven by the file being valid; when the working directory IS the app folder, the file is rightly found under it,
    so the test is 'inside an application search root', never 'outside the working directory'."""
    from build.numba_cache import resolve_resource, resource_search_roots

    roots = [r.resolve() for r in resource_search_roots()]
    for rel in ("data/m1_scenario.json", "data/scenario_2035.json"):
        name = f"{rel} found in an application folder and valid"
        try:
            p = resolve_resource(rel).resolve()
            json.loads(p.read_text(encoding="utf-8"))
            inside = any(p.is_relative_to(r) for r in roots)
            rep.add(name, p.is_file() and inside, f"{p} (roots: {[str(r) for r in roots]})")
        except Exception as exc:  # noqa: BLE001
            rep.add(name, False, f"{type(exc).__name__}: {exc}")


def _step_bundle(rep: _Report) -> None:
    from build.numba_cache import resolve_app_root

    root = resolve_app_root()
    if not getattr(sys, "frozen", False):
        rep.add("packaged bundle matches the staged manifest", True, "skipped: not a packaged build")
        return
    candidates = [root / "STAGE_MANIFEST.json", Path(sys.executable).resolve().parent / "STAGE_MANIFEST.json"]
    manifest = next((c for c in candidates if c.is_file()), None)
    if manifest is None:
        rep.add("packaged bundle matches the staged manifest", False, "STAGE_MANIFEST.json not found next to the app")
        return
    problems = verify_bundle(root, manifest)
    rep.add("packaged bundle matches the staged manifest", not problems, "; ".join(problems[:10]) or f"{manifest}")


def _step_sky_metadata(rep: _Report) -> dict:
    """The dated sky's own loaders find the S32 catalogue and external manifest in the application folder, and they agree
    (the manifest's catalogue SHA-256, the strict schema of both). No kernel is needed or opened; nothing is downloaded."""
    from build.numba_cache import resolve_app_root
    from game.sky import ext_manifest as M
    from game.sky import source_catalog as SC

    root = resolve_app_root().resolve()
    info: dict = {}
    name = "S32 sky catalogue and external manifest found by the dated sky in the application folder and consistent"
    try:
        cat_path, man_path = Path(SC.CATALOG_PATH).resolve(), Path(M.MANIFEST_PATH).resolve()
        raw = cat_path.read_bytes()
        man = M.checked(M.load(), SC.loads(raw), raw)
        info = {"catalogue_sha256": hashlib.sha256(raw).hexdigest(), "manifest_sha256": _sha(man_path),
                "catalogue_bodies": len(SC.loads(raw)["bodies"]), "manifest_files": len(man["files"])}
        inside = cat_path.is_relative_to(root) and man_path.is_relative_to(root)
        rep.add(name, inside, f"{cat_path.relative_to(root) if inside else cat_path} / {man_path.relative_to(root) if inside else man_path}")
    except Exception as exc:  # noqa: BLE001
        rep.add(name, False, f"{type(exc).__name__}: {exc}"[:300])
    return info


SKY_DATES = ((1836, 1, 1.5), (1957, 10, 4.0), (2035, 1, 1.0), (2100, 12, 31.0))  # TDB calendar days inside [1836, 2101)


def _step_sky_satellites(rep: _Report, env) -> dict:
    """Optional: only when the person running the check has put the official kernels in two folders and named them
    (EARTHTOSPACE_SKY_KERNEL_DIR: the DE440 set; EARTHTOSPACE_SKY_SATELLITE_DIR: the five NAIF satellite kernels). Then
    the packaged dated sky opens the 19 moons with the shipped catalogue and manifest and gives their positions on four
    dates. Without both folders it is NOT_RUN (no check is added, nothing fails). Never downloads; reports file names and
    states only, never a folder path. The game's own switch (EARTHTOSPACE_SKY_SATELLITES, default off) is not changed."""
    from game.engine1.adapters import dated_sky as D
    from game.sky.provider import ENV_KERNEL_DIR
    from game.sky.timescale import et_from_tdb_calendar

    kdir, sdir = str(env.get(ENV_KERNEL_DIR, "")).strip(), str(env.get(D.ENV_SATELLITE_DIR, "")).strip()
    if not (kdir and sdir):
        return {"status": "NOT_RUN", "why": f"{ENV_KERNEL_DIR} and {D.ENV_SATELLITE_DIR} are not both set (the kernels are external)"}
    name = "19 satellites: positions on 4 dates from the verified external kernels, with the catalogue's evidence words"
    src = D.load_source(kdir, satellites=True, satellite_dir=sdir)
    try:
        sat = src.satellites
        info: dict = {"status": "RUN", "satellite_state": sat.state, "files": {}, "dates": []}
        if sat.sky is None:
            rep.add(name, False, sat.reason() if src.provider is not None else src.reason)
            return info
        info["files"] = {k: f.status for k, f in sorted(sat.sky.files.items())}
        h, ok = hashlib.sha256(), True
        for d in SKY_DATES:
            et = et_from_tdb_calendar(*d)
            row = {"tdb": f"{d[0]:04d}-{d[1]:02d}-{int(d[2]):02d}", "positions": 0, "evidence": {}}
            for b in D.SATELLITES:
                st = sat.sky.body_state(b, et)
                row["evidence"][st.position_evidence] = row["evidence"].get(st.position_evidence, 0) + 1
                has = st.position_km is not None
                ok &= has == (st.position_evidence != "none") and has == (st.position_reason == "")
                if has:
                    row["positions"] += 1
                    h.update(f"{b} {row['tdb']} ".encode() + " ".join(f"{v:.3f}" for v in st.position_km).encode() + b"\n")
            info["dates"].append(row)
        info["positions_sha256"] = h.hexdigest()  # km rounded to 1 m: the same on any machine with the same files
        ok &= all(r["positions"] == len(D.SATELLITES) for r in info["dates"])
        rep.add(name, ok, "; ".join(f"{r['tdb']}: {r['positions']}/{len(D.SATELLITES)} {r['evidence']}" for r in info["dates"]))
        return info
    finally:
        D.release_source(src)


def _step_themes(rep: _Report, env, first: bool) -> None:
    from game import user_paths
    from game.themes.loader import ThemeRegistry, default_user_theme_dir

    tdir = user_paths.themes_dir(env)
    seed = tdir / "selftest" / "theme.json"
    payload = (json.dumps(SEED_THEME, sort_keys=True) + "\n").encode("utf-8")
    if first:
        seed.parent.mkdir(parents=True, exist_ok=True)
        seed.write_bytes(payload)
    rep.add("sentinel user theme is intact", seed.is_file() and seed.read_bytes() == payload, str(seed))
    reg = ThemeRegistry(user_dir=tdir)
    by_id = {m.theme_id: m.builtin for m in reg.available()}
    rep.add("built-in theme ships and the user theme loads apart from it", by_id.get("builtin.antique") is True and by_id.get("user.selftest") is False, str(by_id))
    if getattr(sys, "frozen", False) and os.environ.get(user_paths.ENV_USER_DATA):
        rep.add("a packaged build looks for user themes in the user-data folder", default_user_theme_dir() == tdir, str(default_user_theme_dir()))


def _step_settings(rep: _Report, env, first: bool) -> None:
    from game import user_paths
    from game.themes.settings import MapThemeSettings, load_settings, save_settings

    sp = user_paths.settings_path(env)
    base = {"version": 1, "map_theme": {"mode": "fixed", "theme_id": "builtin.antique"}, "future_key": {"keep": [1, 2, 3]}}
    if first:
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text(json.dumps(base, indent=1), encoding="utf-8")
    before = sp.read_bytes() if sp.is_file() else b""
    settings, warns = load_settings(sp)
    rep.add("settings load without warnings and do not change the file", settings.mode == "fixed" and not warns and sp.read_bytes() == before, str(warns))
    save_settings(sp, MapThemeSettings(mode="fixed", theme_id="builtin.antique"))  # atomic rewrite keeps unknown keys
    kept = json.loads(sp.read_text(encoding="utf-8")).get("future_key") == {"keep": [1, 2, 3]}
    rep.add("a settings save keeps keys it does not know", kept)


def _step_mods(rep: _Report, env, first: bool) -> None:
    """A dummy mod folder the game must never touch (nothing reads mods/ yet): written by start 1, byte-identical ever after."""
    from game import user_paths

    base = user_paths.mods_dir(env).parent
    if first:
        for rel, data in MOD_FILES.items():
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            (base / rel).write_bytes(data)
    bad = [rel for rel, data in MOD_FILES.items() if not (base / rel).is_file() or (base / rel).read_bytes() != data]
    rep.add("dummy mod sentinel (mods/dummy_mod, 2 files) is intact", not bad, ", ".join(bad) or str(base / "mods" / "dummy_mod"))


def _step_saves(rep: _Report, env, start: str, first: bool) -> None:
    from build.numba_cache import resolve_resource
    from game import user_paths
    from game.core.engine import SimulationCore
    from game.core.persistence import load_simulation, save_simulation

    saves = user_paths.saves_dir(env)
    state_path = user_paths.user_data_root(env) / STATE_FILE
    sentinel = saves / "sentinel.sgs"
    if first:
        core = SimulationCore.load_scenario(str(resolve_resource("data/m1_scenario.json")), seed=42)
        for _ in range(3):
            core.step_week()
        save_simulation(core, sentinel)
        state_path.write_text(json.dumps({"hash": core.state.compute_state_hash(), "sha256": _sha(sentinel), "week": int(core.state.current_week)}), encoding="utf-8")
    rec = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    rep.add("sentinel save from the first start is byte-identical", sentinel.is_file() and bool(rec) and _sha(sentinel) == rec.get("sha256"), str(sentinel))
    try:
        back = load_simulation(sentinel)
        rep.add("sentinel save loads and its state hash is the recorded one", back.state.compute_state_hash() == rec.get("hash"))
        # save again from the loaded game to a new file and load that one too (this start's own save/load round trip)
        out = save_simulation(back, saves / f"start_{start}.sgs")
        again = load_simulation(out)
        rep.add(f"start {start}: save and load round trip keeps the state hash", again.state.compute_state_hash() == rec.get("hash"), str(out))
    except Exception as exc:  # noqa: BLE001
        rep.add("sentinel save loads and its state hash is the recorded one", False, f"{type(exc).__name__}: {exc}")


def _cache_files(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in (".nbi", ".nbc")]


def _same_path(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def _cache_listing(folder: Path) -> list[dict]:
    """Relative name, size and modification time of every cache file (no absolute path): compared between two starts."""
    out = []
    for p in sorted(_cache_files(folder), key=lambda q: q.relative_to(folder).as_posix()):
        st = p.stat()
        out.append({"name": p.relative_to(folder).as_posix(), "bytes": st.st_size, "mtime_ns": st.st_mtime_ns})
    return out


def _step_cache_run(rep: _Report, env) -> dict:
    """Runs FIRST in every start, so its time is the cost of the first kernel use in a fresh process: the Numba cache folder is
    chosen and used by Numba, outside the install folder, and nothing is written next to the program or into the working folder."""
    import time

    import numba

    from build.numba_cache import ENV_NUMBA_CACHE, configure_numba_cache, resolve_resource
    from game.core.engine import SimulationCore

    frozen = bool(getattr(sys, "frozen", False))
    if not frozen:  # a source run (tests) has not gone through the packaged start-up; do what it does
        configure_numba_cache()
    chosen = os.environ.get(ENV_NUMBA_CACHE, "")
    cfg = str(getattr(numba.config, "CACHE_DIR", "") or "")
    rep.add("Numba cache folder is chosen and Numba itself uses it", bool(chosen) and bool(cfg) and _same_path(cfg, chosen) and os.path.isabs(chosen), "set by the program before its kernels were loaded" if chosen and cfg else "NUMBA_CACHE_DIR / numba.config.CACHE_DIR missing")
    inst = install_root()
    if frozen:
        inside = _same_path(chosen, inst) or Path(os.path.abspath(chosen)).is_relative_to(Path(os.path.abspath(inst))) if chosen else True
        rep.add("Numba cache folder is outside the install folder", not inside, "cache folder is not inside the program folder")
    locators: list[str] = []
    try:
        from numba.core import caching

        impl = getattr(caching, "CacheImpl", None) or caching._CacheImpl
        locators = [c.__name__ for c in impl._locator_classes]
    except Exception:  # noqa: BLE001
        locators = ["?"]
    from build.numba_cache import is_stable_package

    if frozen and is_stable_package():
        rep.add("the only Numba cache locator is the packaged-program one (no fallback folder exists)", locators == ["PackagedCacheLocator"], ", ".join(locators))
    before = _cache_listing(Path(chosen)) if chosen else []
    t0 = time.perf_counter()
    core = SimulationCore.load_scenario(str(resolve_resource("data/m1_scenario.json")), seed=42)
    for _ in range(3):
        core.step_week()
    secs = time.perf_counter() - t0
    after = _cache_listing(Path(chosen)) if chosen else []
    # Only a packaged start is a fresh process whose kernels were all decorated AFTER the folder was chosen. A source/test run may
    # already hold compiled kernels from an earlier test (cached elsewhere), so there the count is reported, not required.
    rep.add("Numba wrote or reused cache files in that folder", len(after) > 0 or not frozen,
            f"cache files before {len(before)}, after {len(after)}; first kernel use took {secs:.1f}s ({'cold' if not before else 'warm'} start, new process)")
    if frozen:
        cwd = Path.cwd()
        stray = sorted({p.relative_to(root).as_posix() for root in {Path(inst), resolve_app_root_path(), cwd} if root.is_dir() for p in _cache_files(root)})
        rep.add("no Numba cache file in the install folder or in the working folder", not stray and not (cwd / "numba").exists(), ", ".join(stray[:5]) or "none")
    return {"frozen": frozen, "locators": locators, "files_before": len(before), "files_after_first_use": len(after), "first_use_seconds": round(secs, 2),
            "chosen": chosen, "hash": core.state.compute_state_hash()}


def _step_cache_finish(rep: _Report, env, first: bool, ctx: dict) -> dict:
    """After the save step wrote (first start) or loaded the recorded hash: the cached kernels reproduce the first start's state."""
    from game import user_paths

    state_path = user_paths.user_data_root(env) / STATE_FILE
    rec = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    if not first:
        rep.add("kernels from the cache reproduce the first start's simulation hash", ctx["hash"] == rec.get("hash"), "same seed and weeks as the first start")
    # The listing is taken NOW, after every step of this start: later steps (save, load, snapshot) compile more kernels, and those
    # files belong to this start too. Comparing an earlier listing with the next start's would call them "new".
    final = _cache_listing(Path(ctx["chosen"])) if ctx["chosen"] else []
    out = {k: v for k, v in ctx.items() if k not in ("hash", "chosen")}
    out.update({"files": final, "files_after": len(final)})
    return out


def resolve_app_root_path() -> Path:
    from build.numba_cache import resolve_app_root

    return resolve_app_root()


def run_selftest(environ=None) -> int:
    """Run all checks; write the JSON report; return 0 (all passed), 1 (a check failed) or 2 (refused / unusable setup)."""
    env = os.environ if environ is None else environ
    start = str(env.get(ENV_FLAG, "1")).strip() or "1"
    out = Path(env[ENV_OUT]) if env.get(ENV_OUT) else None
    rep = _Report()
    result: dict = {"selftest": "ets-installer-selftest/1", "start": start}
    code = 1
    try:
        from game import user_paths

        if not env.get(user_paths.ENV_USER_DATA) and env.get(ENV_ALLOW_REAL) != "1":
            rep.add("isolated user-data folder is set", False, f"{user_paths.ENV_USER_DATA} is not set; refusing to touch real player data")
            code = 2
        else:
            first = start == "1"
            result["paths"] = _step_paths(rep, env)
            _step_resources(rep)
            _step_bundle(rep)
            result["sky_metadata"] = _step_sky_metadata(rep)
            result["sky_satellites"] = _step_sky_satellites(rep, env)
            cache_ctx = _step_cache_run(rep, env)
            _step_themes(rep, env, first)
            _step_settings(rep, env, first)
            _step_mods(rep, env, first)
            _step_saves(rep, env, start, first)
            result["cache"] = _step_cache_finish(rep, env, first, cache_ctx)
            code = 0 if rep.passed else 1
    except Exception as exc:  # noqa: BLE001 - the report must still be written
        rep.add("self-test ran to the end", False, f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=4)}")
        code = 1
    result.update({"passed": code == 0, "exit_code": code, "checks": rep.checks})
    text = json.dumps(result, indent=1, ensure_ascii=False)
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    elif sys.stdout is not None:
        print(text)
    return code
