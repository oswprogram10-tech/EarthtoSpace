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
ENV_BODY_SLICE = "EARTHTOSPACE_SELFTEST_BODY_SLICE"  # draw | fallback | off: build/body_slice_selftest.py (staged test copy only)
ENV_NONCE = "EARTHTOSPACE_SELFTEST_NONCE"  # echoed into the report: the caller proves the report is the one this run wrote
REPORT_SCHEMA = "ets-installer-selftest/2"  # /2 (acceptance R2): adds build, requested_sky_case and nonce
STATE_FILE = "selftest_state.json"  # sidecar in the user-data root: what start 1 recorded
# The stage contract's never-rules (build/release_assets_policy.json: models and kernels). build/ is not in the package, so the
# packaged self-test carries this copy; tests/test_installer_metadata_hardening.py keeps it equal to the policy and the audit.
NEVER_PATTERNS = ("*.glb", "*.gltf", "*.blend", "*.fbx", "*.bsp", "*.bpc", "*.bds", "*.dsk", "*.tpc", "*.tls", "*.tf", "*.tsc",
                  "*.bc", "*.ti", "*.tm", "*.cmt", "*/kernels/*")
FORBIDDEN_SUFFIXES = tuple(p[1:] for p in NEVER_PATTERNS if p.startswith("*.")) + (".nbc", ".nbi")  # .nbc/.nbi: build-time Numba cache


def never_match(rel: str) -> str | None:
    import fnmatch

    low = rel.lower()
    base = low.rsplit("/", 1)[-1]
    return next((p for p in NEVER_PATTERNS if fnmatch.fnmatchcase(base, p) or fnmatch.fnmatchcase(low, p)), None)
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


def manifest_tree_hash(files: list[dict]) -> str:
    """tools/stage_release_assets.tree_hash (tools/ is not packaged; a test keeps the two equal)."""
    h = hashlib.sha256()
    for f in sorted(files, key=lambda x: x["path"]):
        h.update(f"{f['sha256']}  {f['path']}\n".encode("utf-8"))
    return h.hexdigest()


def manifest_problems(m: dict) -> list[str]:
    """A STAGE_MANIFEST.json that cannot be trusted as the list of expected files: a path listed twice (a later valid row must
    never hide an earlier one), a non-canonical path, a count that is not the listed count, or a tree hash that does not match."""
    out: list[str] = []
    files = m.get("files")
    if not isinstance(files, list) or not files:
        return ["STAGE_MANIFEST.json lists no files"]
    seen: dict[str, int] = {}
    for f in files:
        rel = f.get("path") if isinstance(f, dict) else None
        if not isinstance(rel, str) or not rel or rel != rel.strip() or "\\" in rel or rel.startswith(("/", "./", "_internal/")) \
                or any(part in ("", ".", "..") for part in rel.split("/")):
            out.append(f"STAGE_MANIFEST.json: non-canonical path {rel!r}")
            continue
        key = rel.lower()  # Windows folders ignore case: two rows for one file are a duplicate too
        seen[key] = seen.get(key, 0) + 1
    out += [f"STAGE_MANIFEST.json: {k} is listed {n} times" for k, n in sorted(seen.items()) if n > 1]
    total = (m.get("totals") or {}).get("files")
    if total != len(files):
        out.append(f"STAGE_MANIFEST.json: totals.files {total} is not the {len(files)} listed files")
    if not out and manifest_tree_hash(files) != m.get("tree_sha256"):
        out.append("STAGE_MANIFEST.json: tree_sha256 does not match the listed files")
    return out


def verify_bundle(app_root: Path, manifest_path: Path, install_dir: Path | None = None) -> list[str]:
    """Problems found comparing a packaged app folder with its STAGE_MANIFEST.json (empty = exactly the staged set).

    Checks the manifest itself (each path once, counts, tree hash), every staged file by SHA-256, reports files in the staged
    roots that are not in the manifest, any 3D model or kernel file anywhere under the app folder, and - when the install folder
    is not the app folder (PyInstaller onedir: the data sit in _internal) - any second copy of a staged file at the canonical
    path's twin outside the app folder (a damaged twin must not be hidden by a valid copy)."""
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems: list[str] = manifest_problems(m)
    listed = {f["path"]: f for f in m["files"] if isinstance(f, dict) and isinstance(f.get("path"), str)}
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
    if install_dir is not None and Path(install_dir).resolve() != Path(app_root).resolve():
        for root in STAGED_ROOTS:
            twin = Path(install_dir) / root
            if twin.exists():
                problems.append(f"second copy outside the application folder: {root}/ (staged files belong under {Path(app_root).name}/ only)")
    for p in sorted(app_root.rglob("*")):
        if p.is_file() and (p.suffix.lower() in FORBIDDEN_SUFFIXES or never_match(p.relative_to(app_root).as_posix())
                            or p.name in FORBIDDEN_NAMES):
            problems.append(f"NOT_APPROVED file in the package: {p.relative_to(app_root).as_posix()}")
    from build.dist_metadata import find_leaks

    for rel in find_leaks(app_root):  # a developer/build path recorded in package metadata (pip's direct_url.json)
        problems.append(f"developer or build path in package metadata: {rel}")
    registry = app_root / "assets" / "manifest" / "detail_map_assets.json"
    if registry.is_file() and b"pending_sources" in registry.read_bytes():
        problems.append("development-only 'pending_sources' is in the packaged detail registry")
    return problems


STAGE_MANIFEST_NAME = "STAGE_MANIFEST.json"


def _manifest_alias(name: str) -> bool:
    """Any spelling of the stage manifest's name: another case, other separators or an added suffix (``stage-manifest.JSON``,
    ``STAGE_MANIFEST.json.bak``)."""
    return "stagemanifest" in "".join(ch for ch in name.lower() if ch.isalnum())


def stage_manifest_choice(install_dir: Path) -> tuple[Path | None, list[str]]:
    """The one STAGE_MANIFEST.json that counts, and the problems that refuse the folder (acceptance R3).

    The build puts it next to the EXE (build/build_windows.ps1: ``$DistDir/STAGE_MANIFEST.json``; a staging folder has it at
    its top). Only that exact name in that place counts. Any other copy or spelling anywhere under the folder - under
    ``_internal``, in another case, with another separator or suffix - is refused even when its bytes are identical, so the
    bundle check, the build identity and the raw pair proof can never read two different lists. Missing = refused."""
    install_dir = Path(install_dir)
    canonical: Path | None = None
    problems: list[str] = []
    try:
        top = {p.name: p for p in install_dir.iterdir()}  # the names as stored: an exact-case match, also on Windows
    except OSError as exc:
        return None, [f"the folder cannot be listed ({type(exc).__name__})"]
    c = top.get(STAGE_MANIFEST_NAME)
    if c is not None and c.is_file() and not c.is_symlink():
        canonical = c
    others = []
    for p in sorted(install_dir.rglob("*"), key=lambda q: q.relative_to(install_dir).as_posix()):
        if p == c and canonical is not None:
            continue
        if _manifest_alias(p.name):
            others.append(p.relative_to(install_dir).as_posix() + ("/" if p.is_dir() else ""))
    problems += [f"second STAGE_MANIFEST copy or alias: {rel} (only {STAGE_MANIFEST_NAME} next to the EXE counts; refused even if "
                 f"identical)" for rel in others]
    if canonical is None:
        problems.insert(0, f"{STAGE_MANIFEST_NAME} not found next to the EXE (exact name; a copy elsewhere or another spelling "
                           f"does not count)")
    return canonical, problems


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


PAIR_FILES = ("assets/sky/s32_source_catalog.json", "assets/sky/s32_ext_manifest.json")


def _step_bundle(rep: _Report, altered_pair: bool = False) -> None:
    """``altered_pair`` (acceptance case ``pair-mismatch`` on a disposable copy): the bundle must differ from the staged
    manifest in the S32 pair and in nothing else."""
    from build.numba_cache import resolve_app_root

    root = resolve_app_root()
    if not getattr(sys, "frozen", False):
        rep.add("packaged bundle matches the staged manifest", True, "skipped: not a packaged build")
        return
    manifest, choice = stage_manifest_choice(install_root())  # the same choice as build_identity and the raw pair proof
    if manifest is None:
        name = BUNDLE_ALTERED_CHECK if altered_pair else BUNDLE_CHECK
        rep.add(name, False, "; ".join(choice[:10]))
        return
    problems = choice + verify_bundle(root, manifest, install_root())
    if altered_pair:
        allowed = {f"changed: {p}" for p in PAIR_FILES}
        rep.add("packaged bundle differs from the staged manifest only in the altered S32 pair (disposable copy)",
                bool(problems) and set(problems) <= allowed, "; ".join(problems[:10]) or "no difference: the pair was not altered")
        return
    rep.add("packaged bundle matches the staged manifest", not problems, "; ".join(problems[:10]) or f"{manifest}")


def _step_sky_metadata(rep: _Report, expect_pair: bool = True) -> dict:
    """The dated sky's own loaders find the S32 catalogue and external manifest in the application folder, and they agree
    (the manifest's catalogue SHA-256, the strict schema of both). No kernel is needed or opened; nothing is downloaded.
    ``expect_pair=False`` (acceptance case ``pair-mismatch``, run on a disposable copy whose pair was altered on purpose):
    the check passes only when the loaders refuse the pair."""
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
        where = f"{cat_path.relative_to(root) if inside else cat_path} / {man_path.relative_to(root) if inside else man_path}"
        if not expect_pair:
            rep.add(MISMATCH_CHECK, False, f"the loaders accepted the pair: {where}")
        else:
            rep.add(name, inside, where)
    except Exception as exc:  # noqa: BLE001
        if not expect_pair:
            # Only the refusal the alteration causes counts: the manifest's catalogue SHA-256 is not that of the bytes read.
            # Any other error (a missing or unreadable file, an import error) is a failed check, not an expected refusal.
            exact = isinstance(exc, M.ManifestError) and MISMATCH_REASON in str(exc)
            info = {"refused": type(exc).__name__, "refusal_reason": MISMATCH_REASON if exact else f"other: {type(exc).__name__}"}
            rep.add(MISMATCH_CHECK, exact, (f"refused as expected: {type(exc).__name__}: {exc}" if exact else
                                            f"refused for another reason than the catalogue SHA-256: {type(exc).__name__}: {exc}")[:300])
        else:
            rep.add(name, False, f"{type(exc).__name__}: {exc}"[:300])
    return info


MISMATCH_CHECK = "an altered S32 catalogue/manifest pair is refused by the dated sky's loaders (disposable copy)"
MISMATCH_REASON = "is not that of the catalogue read"  # game/sky/ext_manifest.problems: the catalogue SHA-256 binding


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


# ------------------------------------------------------------------------------------------------ acceptance matrix
ENV_SKY_CASE = "EARTHTOSPACE_SELFTEST_SKY_CASE"  # one case of docs/installer_celestial_acceptance_matrix.md
SKY_CASES = ("none", "base", "full", "sat-missing:<file>", "sat-rejected:<file>", "base-missing:<file>", "base-bad:<file>",
             "pair-mismatch", "pluto-base", "pluto-full", "pluto-sat-missing:<file>", "pluto-sat-rejected:<file>",
             "pluto-missing", "pluto-rejected")
# P1 R2: the Pluto-system rows are SEPARATE cases. The rows above keep their numbers (none 0, base 10, full 29, one satellite
# file missing or rejected 25..27) and now require the Pluto switch OFF; with it ON they fail and name the pluto-* row.
# pluto-base 12, pluto-full 31, pluto-sat-*:<file> 31 minus that file's moons (jup365.bsp: 27); pluto-missing / pluto-rejected:
# plu060.bsp absent or refused with the 19 moons on -> 29, and the overview has no empty orbit line and no Pluto target.
PLUTO_BODIES = 2  # Pluto and Charon (plu060.bsp, dated_sky.PLUTO_SYSTEM)
PLUTO_FILE = "plu060.bsp"
BASE_BODIES = 10  # game.sky.provider.BODIES: Sun, 8 planets, Moon (DE440)
SKY_DATE_LABELS = ("1836-01-01", "1957-10-04", "2035-01-01", "2100-12-31")
# The evidence word each moon's position must carry on the four dates, from the committed S32 catalogue (its fitted arcs end at
# each solution date; later days are predictions). Pinned here so that a run whose moons all say "predicted" (or anything else)
# fails; tests/test_installer_acceptance_evidence_r2.py keeps this table equal to the catalogue.
_F, _P = "fitted_unsplit", "predicted"
SKY_EXPECTED_EVIDENCE: dict[str, tuple[str, str, str, str]] = {
    "phobos": (_P, _F, _P, _P), "deimos": (_P, _F, _P, _P), "io": (_F, _F, _P, _P), "europa": (_F, _F, _P, _P),
    "ganymede": (_F, _F, _P, _P), "callisto": (_F, _F, _P, _P), "mimas": (_F, _F, _P, _P), "enceladus": (_F, _F, _P, _P),
    "tethys": (_F, _F, _P, _P), "dione": (_F, _F, _P, _P), "rhea": (_F, _F, _P, _P), "titan": (_F, _F, _P, _P),
    "iapetus": (_F, _F, _P, _P), "miranda": (_P, _F, _P, _P), "ariel": (_P, _F, _P, _P), "umbriel": (_P, _F, _P, _P),
    "titania": (_F, _F, _P, _P), "oberon": (_F, _F, _P, _P), "triton": (_P, _F, _P, _P)}
# Pluto's and Charon's evidence word on the four dates, from the committed catalogue (fitted span 1978-01-01 .. 2024-04-03):
# "predicted" on all four; the page tells the two before the fitted span (backward) from the two after it (forecast).
SKY_EXPECTED_PLUTO: dict[str, tuple[str, str, str, str]] = {"pluto": (_P, _P, _P, _P), "charon": (_P, _P, _P, _P)}
SKY_PLUTO_WORDING = ("backward", "backward", "forecast", "forecast")  # 1836 / 1957 before 1978-01-01; 2035 / 2100 after 2024-04-03


def satellite_families() -> dict[str, tuple[str, ...]]:
    """Satellite kernel file -> the moons it places, read from the shipped catalogue (NAIF ids) and the external
    manifest (``used_pairs``). Nothing is hard-coded here."""
    from game.engine1.adapters import dated_sky as D
    from game.sky import ext_manifest as M
    from game.sky import source_catalog as SC

    raw = Path(SC.CATALOG_PATH).read_bytes()
    naif = {b["body_id"]: b["naif_id"] for b in SC.loads(raw)["bodies"]}
    files = M.load()["files"]
    out: dict[str, tuple[str, ...]] = {}
    for f in D.SATELLITE_FILES:
        used = {int(p[0]) for p in files[f].get("used_pairs") or ()}
        out[f] = tuple(b for b in D.SATELLITES if naif.get(b) in used)
    return out


def _sky_case_parse(case: str) -> tuple[str, str]:
    kind, _, file = case.partition(":")
    return kind.strip(), file.strip()


def _step_sky_case(rep: _Report, env, case: str) -> dict:
    """One row of the installed-EXE acceptance matrix, with the game's own entry (``load_source()`` follows the same
    environment variables the game reads; nothing here sets or changes them). Counts the bodies with a real dated
    position on four dates through the game's DatedScene, the satellite file states and the Korean reasons and setup
    text the player sees. Never downloads, never names a folder."""
    from game.engine1 import session as S
    from game.engine1.adapters import dated_sky as D
    from game.engine1.adapters import earthtospace as A
    from game.sky import status as ST
    from game.sky.provider import ENV_KERNEL_DIR, REQUIRED_FILES
    from game.sky.timescale import et_from_tdb_calendar

    kind, file = _sky_case_parse(case)
    name = f"sky acceptance case {case}"
    pluto_case = kind.startswith("pluto-")
    env = os.environ  # the game reads the process environment; so does this step
    info: dict = {"case": case, "kernel_dir_set": bool(str(env.get(ENV_KERNEL_DIR, "")).strip()),
                  "satellite_dir_set": bool(str(env.get(D.ENV_SATELLITE_DIR, "")).strip()),
                  "satellite_switch": D.satellites_switch()}
    known = {"none", "base", "full", "pair-mismatch"} | ({"sat-missing", "sat-rejected"} if file in D.SATELLITE_FILES else set()) \
        | ({"base-missing", "base-bad"} if file in REQUIRED_FILES else set()) \
        | {"pluto-base", "pluto-full", "pluto-missing", "pluto-rejected"} \
        | ({"pluto-sat-missing", "pluto-sat-rejected"} if file in D.SATELLITE_FILES else set())
    no_file = ("none", "base", "full", "pair-mismatch", "pluto-base", "pluto-full", "pluto-missing", "pluto-rejected")
    if kind not in known or (file and kind in no_file):
        rep.add(name, False, f"unknown case; use one of {', '.join(SKY_CASES)}")
        return info
    src = D.load_source()  # exactly what the game does (game/engine1/controller.py)
    try:
        st = src.status
        info["kernel_status"] = {"code": getattr(st, "code", None), "files": {f.name: f.state for f in getattr(st, "files", ())}}
        info["base_reason"] = src.reason
        info["satellite_state"] = src.satellites.state
        info["satellite_reason"] = src.satellites.reason()
        sky = src.satellites.sky
        info["satellite_files"] = {k: f.status for k, f in sorted(sky.files.items())} if sky is not None else {}
        problems: list[str] = []
        rows = []
        plu_rows = []
        if pluto_case:
            info["pluto"] = {"switch": D.pluto_switch(), "dir_set": bool(str(env.get(D.ENV_PLUTO_DIR, "")).strip()),
                             "state": src.pluto.state, "reason": src.pluto.reason(),
                             "files": ({k: f.status for k, f in sorted(src.pluto.sky.files.items())}
                                       if src.pluto.sky is not None else {})}
        elif D.pluto_switch():
            problems.append(f"{D.ENV_PLUTO} is on: case {kind} checks the sky without Pluto and Charon "
                            f"(use the pluto-{kind} row for the switched-on numbers)")
        for d in SKY_DATES:
            ses = S.ExploreSession(source=src, start_year=d[0])
            sc = ses.scene
            t = et_from_tdb_calendar(*d) - sc.epoch_et
            inst = sc.sky(t)
            moons_drawn = [b for b in sc.moons() if sc.drawn(b, t)]
            row = {"tdb": f"{d[0]:04d}-{d[1]:02d}-{int(d[2]):02d}", "dated_bodies": 0 if inst is None else len(inst.pos),
                   "moons_drawn": len(moons_drawn), "moon_reasons": {}, "evidence": {}, "body_evidence": {}}
            for b in sc.moons():
                if b not in moons_drawn:
                    row["moon_reasons"][b] = sc.moon_reason(b, t)
                elif inst is not None and inst.ext.get(b) is not None:
                    e = inst.ext[b].position_evidence
                    row["evidence"][e] = row["evidence"].get(e, 0) + 1
                    row["body_evidence"][b] = e
            rows.append(row)
            if pluto_case:
                plu_rows.append(_pluto_row(ses, t, inst, row["tdb"]))
            if d is SKY_DATES[0]:
                info["report_text_sha256"] = hashlib.sha256(ses.sky_report().encode("utf-8")).hexdigest()
                report = ses.sky_report()
        info["dates"] = rows
        if pluto_case:
            info["pluto"]["dates"] = plu_rows
        counts = {r["dated_bodies"] for r in rows}
        if [r["tdb"] for r in rows] != list(SKY_DATE_LABELS):
            problems.append(f"dates {[r['tdb'] for r in rows]}, expected exactly {list(SKY_DATE_LABELS)}")
        n_sat = len(D.SATELLITES)
        fam = satellite_families()
        info["families"] = {k: len(v) for k, v in fam.items()}
        if sorted(sum(fam.values(), ())) != sorted(D.SATELLITES):
            problems.append("the satellite files do not place each of the 19 moons exactly once")
        observed = sum(r["evidence"].get("observed", 0) for r in rows)
        if observed:
            problems.append(f"{observed} positions labelled observed")  # the catalogue never rates these files as observed

        def expect_counts(n: int) -> None:
            if counts != {n}:
                problems.append(f"dated bodies per date {[r['dated_bodies'] for r in rows]}, expected {n} on each")

        def expect_moons(gone: tuple[str, ...] | None) -> None:
            """gone None: no moon may be drawn; else every other moon carries exactly its pinned evidence word on each date."""
            for i, r in enumerate(rows):
                if gone is None:
                    want: dict[str, str] = {}
                else:
                    want = {b: SKY_EXPECTED_EVIDENCE[b][i] for b in D.SATELLITES if b not in gone}
                if r["body_evidence"] != want or r["moons_drawn"] != len(want):
                    wrong = sorted(b for b in set(want) | set(r["body_evidence"]) if want.get(b) != r["body_evidence"].get(b))
                    problems.append(f"{r['tdb']}: {r['moons_drawn']} moons drawn, evidence differs for {wrong[:6]} "
                                    f"(expected {len(want)} with the catalogue's phase)")

        def expect_sat_reason(state: str) -> None:
            if src.satellites.state != state or not info["satellite_reason"].startswith(D.SAT_STATE_KO[state]):
                problems.append(f"satellite reason '{info['satellite_reason']}', expected state {state}: '{D.SAT_STATE_KO[state]}'")

        def expect_setup_text() -> None:
            for must in (ENV_KERNEL_DIR, "내려받지 않습니다"):
                if must not in report:
                    problems.append(f"the date report does not tell the player: {must}")

        if kind == "none":
            if info["kernel_dir_set"]:
                problems.append(f"{ENV_KERNEL_DIR} is set: case none needs a clean environment")
            if src.provider is not None or st.code != "DIR_NOT_SET":
                problems.append(f"kernel status {st.code}, expected DIR_NOT_SET")
            expect_counts(0)
            expect_setup_text()
            expect_moons(None)
            if src.satellites.state not in (D.SAT_OFF, D.SAT_NO_BASE):
                problems.append(f"satellites {src.satellites.state}")
            else:
                expect_sat_reason(src.satellites.state)
        elif kind == "base":
            if os.environ.get(D.ENV_SATELLITES, "").strip():
                problems.append(f"{D.ENV_SATELLITES} is set: case base checks the default (off)")
            if src.provider is None:
                problems.append(f"no verified base set: {src.reason}")
            if src.satellites.state != D.SAT_OFF:
                problems.append(f"satellites {src.satellites.state}, expected OFF by default")
            expect_sat_reason(D.SAT_OFF)
            expect_counts(BASE_BODIES)
            expect_moons(None)
        elif kind in ("full", "sat-missing", "sat-rejected"):
            want = {f: "ok" for f in D.SATELLITE_FILES}
            gone: tuple[str, ...] = ()
            if kind != "full":
                want[file] = "missing" if kind == "sat-missing" else "rejected"
                gone = fam[file]
            got = {f: info["satellite_files"].get(f) for f in D.SATELLITE_FILES}
            if src.provider is None:
                problems.append(f"no verified base set: {src.reason}")
            if src.satellites.state != D.SAT_OPEN:
                problems.append(f"satellites {src.satellites.state} ({src.satellites.reason()}), expected OPEN")
            if got != want:
                problems.append(f"satellite files {got}, expected {want}")
            expect_counts(BASE_BODIES + n_sat - len(gone))
            expect_moons(gone)
            expect_sat_reason(D.SAT_OPEN)
            why = D.REASON_KO["file_missing" if kind == "sat-missing" else "file_rejected"] if gone else ""
            for r in rows:
                if set(r["moon_reasons"]) != set(gone) or any(v != why for v in r["moon_reasons"].values()):
                    problems.append(f"{r['tdb']}: moons not drawn {r['moon_reasons']}, expected {list(gone)} with '{why}'")
        elif pluto_case:
            problems += _pluto_case_problems(kind, file, src, info, rows, fam, expect_counts, expect_moons,
                                             expect_sat_reason)
        elif kind in ("base-missing", "base-bad"):
            states = info["kernel_status"]["files"]
            bad_states = ("MISSING",) if kind == "base-missing" else ("SIZE", "HASH")
            if src.provider is not None:
                problems.append("the base set was accepted")
            if states.get(file) not in bad_states or any(v != "OK" for k, v in states.items() if k != file):
                problems.append(f"file states {states}, expected {file} {'/'.join(bad_states)} and the other three OK")
            if file not in src.reason or any(k in src.reason for k in REQUIRED_FILES if k != file):
                problems.append(f"the reason does not name exactly {file}: {src.reason}")
            if src.satellites.state not in (D.SAT_OFF, D.SAT_NO_BASE):
                problems.append(f"satellites {src.satellites.state}")
            expect_counts(0)
            expect_setup_text()
            expect_moons(None)
        elif kind == "pair-mismatch":
            # With the base set and the switch on: the moons are refused (FAILED) and the 10 base bodies stay. Without
            # kernels (CI): nothing is dated; the refusal itself is the metadata check above.
            info["base_present"] = src.provider is not None
            if not D.satellites_switch():
                problems.append(f"{D.ENV_SATELLITES} is off: case pair-mismatch checks the switched-on path")
            if info["kernel_dir_set"] and src.provider is None:
                problems.append(f"no verified base set: {src.reason}")
            if src.provider is not None:
                if src.satellites.state != D.SAT_FAILED:
                    problems.append(f"satellites {src.satellites.state}, expected FAILED (no moon from an unverified pair)")
                expect_sat_reason(D.SAT_FAILED)
                expect_counts(BASE_BODIES)
            else:
                expect_counts(0)
            expect_moons(None)
        info["problems"] = problems
        rep.add(name, not problems, "; ".join(problems)[:600] or
                "; ".join(f"{r['tdb']}: {r['dated_bodies']} dated, moons {r['moons_drawn']}" for r in rows))
        return info
    finally:
        D.release_source(src)


def _pluto_row(ses, t: float, inst, tdb: str) -> dict:
    """P1 R2: Pluto and Charon on one date (drawn, evidence word, backward/forecast wording or the reason they are not drawn)
    and the overview of that instant as the page builds it: every orbit line has 2 points or more (an empty one closed the
    page with "the buffer cannot be empty") and Pluto is a target only when it has a place."""
    from game.engine1.adapters import dated_sky as D
    from game.engine1.nav import BODY, View

    sc = ses.scene
    row: dict = {"tdb": tdb, "drawn": [], "evidence": {}, "wording": {}, "reasons": {}}
    sky = ses.source.pluto.sky
    for b in sc.pluto_system():
        if not sc.drawn(b, t):
            row["reasons"][b] = sc.moon_reason(b, t)
            continue
        row["drawn"].append(b)
        st = inst.ext[b]
        row["evidence"][b] = st.position_evidence
        first = D.pluto_lines(inst, b, sky)[0]
        row["wording"][b] = ("backward" if "과거 방향 역산" in first else
                             "forecast" if first.endswith(D.EVIDENCE_KO["predicted"]) else "other")
    keep = ses.hour
    ses.hour = t / 3600.0  # the page at this instant (week 0 + hours: the same scene time)
    try:
        ses.reset_path()
        fr = ses.frame(0.0, 320, 200)
        targets = ses.nav.targets(t_s=ses.t_s)
    finally:
        ses.hour = keep  # the date report of the row is read at the session's own instant, as before
    row["overview"] = {"orbit_lines": len(fr.orbit_lines),
                       "shortest_line": min((len(x) for x in fr.orbit_lines), default=0),
                       "targets": len(targets), "pluto_target": View(BODY, "pluto") in targets,
                       "pluto_marker": any(m.view == View(BODY, "pluto") for m in fr.markers)}
    return row


def _pluto_case_problems(kind: str, file: str, src, info: dict, rows: list, fam: dict, expect_counts, expect_moons,
                         expect_sat_reason) -> list[str]:
    """P1 R2: what a pluto-* row must show. The 10 / 29 rows are untouched; this is an explicit second check."""
    from game.engine1.adapters import dated_sky as D

    p: list[str] = []
    plu = info["pluto"]
    sats_on = kind != "pluto-base"
    plu_ok = kind not in ("pluto-missing", "pluto-rejected")
    if not plu["switch"]:
        p.append(f"{D.ENV_PLUTO} is off: case {kind} checks the switched-on path")
    if src.provider is None:
        p.append(f"no verified base set: {src.reason}")
    if src.pluto.state != D.SAT_OPEN:
        p.append(f"Pluto source {src.pluto.state} ({src.pluto.reason()}), expected OPEN")
    want_file = "ok" if plu_ok else ("missing" if kind == "pluto-missing" else "rejected")
    if plu["files"].get(PLUTO_FILE) != want_file:
        p.append(f"{PLUTO_FILE} {plu['files'].get(PLUTO_FILE)}, expected {want_file}")
    gone: tuple[str, ...] = ()
    if sats_on:
        want = {f: "ok" for f in D.SATELLITE_FILES}
        if kind in ("pluto-sat-missing", "pluto-sat-rejected"):
            want[file] = "missing" if kind == "pluto-sat-missing" else "rejected"
            gone = fam[file]
        got = {f: info["satellite_files"].get(f) for f in D.SATELLITE_FILES}
        if src.satellites.state != D.SAT_OPEN or got != want:
            p.append(f"satellites {src.satellites.state}, files {got}, expected OPEN with {want}")
        expect_sat_reason(D.SAT_OPEN)
        expect_moons(gone)
    else:
        if os.environ.get(D.ENV_SATELLITES, "").strip():
            p.append(f"{D.ENV_SATELLITES} is set: case pluto-base checks the satellites at their default (off)")
        expect_sat_reason(D.SAT_OFF)
        expect_moons(None)
    n = BASE_BODIES + (len(D.SATELLITES) - len(gone) if sats_on else 0) + (PLUTO_BODIES if plu_ok else 0)
    expect_counts(n)
    why = D.PLU_REASON_KO["file_missing" if kind == "pluto-missing" else "file_rejected"] if not plu_ok else ""
    lines = 8 + (1 if plu_ok else 0)  # the eight planets, and Pluto's path (the official plu060 holds all of it)
    for i, r in enumerate(plu.get("dates") or []):
        want_drawn = list(D.PLUTO_SYSTEM) if plu_ok else []
        if r["drawn"] != want_drawn:
            p.append(f"{r['tdb']}: Pluto system drawn {r['drawn']}, expected {want_drawn}")
        if plu_ok:
            want_ev = {b: SKY_EXPECTED_PLUTO[b][i] for b in D.PLUTO_SYSTEM}
            want_wd = {b: SKY_PLUTO_WORDING[i] for b in D.PLUTO_SYSTEM}
            if r["evidence"] != want_ev or r["wording"] != want_wd:
                p.append(f"{r['tdb']}: evidence {r['evidence']} / wording {r['wording']}, expected {want_ev} / {want_wd}")
        elif set(r["reasons"]) != set(D.PLUTO_SYSTEM) or any(v != why for v in r["reasons"].values()):
            p.append(f"{r['tdb']}: Pluto system not drawn {r['reasons']}, expected both with '{why}'")
        ov = r["overview"]
        if ov["orbit_lines"] != lines or ov["shortest_line"] < 2:
            p.append(f"{r['tdb']}: overview {ov['orbit_lines']} orbit lines, shortest {ov['shortest_line']} points "
                     f"(expected {lines}, each 2 points or more)")
        if ov["pluto_target"] != plu_ok or ov["pluto_marker"] != plu_ok:
            p.append(f"{r['tdb']}: Pluto target {ov['pluto_target']} / marker {ov['pluto_marker']}, expected {plu_ok}")
        if ov["targets"] != 8 + (1 if plu_ok else 0):
            p.append(f"{r['tdb']}: {ov['targets']} overview targets, expected {8 + (1 if plu_ok else 0)}")
    if len(plu.get("dates") or []) != len(SKY_DATES):
        p.append("the Pluto rows do not cover the four dates")
    return p


def resolve_app_root_path() -> Path:
    from build.numba_cache import resolve_app_root

    return resolve_app_root()


def build_identity() -> dict:
    """What was run: the EXE's own SHA-256 (packaged builds) and the STAGE_MANIFEST identity next to it. Never a folder path."""
    out: dict = {"frozen": bool(getattr(sys, "frozen", False)), "executable_name": Path(sys.executable).name}
    try:
        if out["frozen"]:
            out["executable_sha256"] = _sha(Path(sys.executable).resolve())
            c, _problems = stage_manifest_choice(install_root())  # the bundle check refuses the folder when _problems
            if c is not None:
                m = json.loads(c.read_text(encoding="utf-8"))
                out["stage_manifest"] = {k: m.get(k) for k in ("source_commit", "source_tree", "tree_sha256")}
                out["stage_manifest"]["files"] = len(m.get("files") or [])
                out["stage_manifest_sha256"] = _sha(c)
    except Exception as exc:  # noqa: BLE001 - the identity is reported, a failure to read it is visible in the report
        out["error"] = f"{type(exc).__name__}"
    return out


EARLY_STOP_CHECK = ("the self-test stopped at the package layout, before Numba, the game modules and the player's data were "
                    "touched")
BUNDLE_CHECK = "packaged bundle matches the staged manifest"
BUNDLE_ALTERED_CHECK = "packaged bundle differs from the staged manifest only in the altered S32 pair (disposable copy)"


def early_layout_refusal(environ=None) -> int | None:
    """Acceptance R4: the package layout is checked FIRST, before build/m2_app.py chooses a Numba cache folder or imports a
    game module (the game modules import Numba, and some kernels compile and cache as soon as they are imported).

    A packaged self-test whose folder has no canonical STAGE_MANIFEST.json, or has a second copy or alias of it anywhere
    (``stage_manifest_choice``), writes its refusal report here and the caller exits with the returned code (1) at once:
    no Numba cache folder is chosen or created, no kernel compiles, no user-data, settings, save or theme file is written,
    and nothing lands in the working folder. ``None``: the layout is the canonical one; the full self-test runs as before.
    The report keeps schema ets-installer-selftest/2 with exactly two checks: the bundle check (failed, naming every
    problem) and EARLY_STOP_CHECK, which says whether Numba or a game module had been loaded by then."""
    env = os.environ if environ is None else environ
    if not getattr(sys, "frozen", False):
        return None
    _manifest, problems = stage_manifest_choice(install_root())
    if not problems:
        return None
    sky_case = str(env.get(ENV_SKY_CASE, "")).strip()
    rep = _Report()
    rep.add(BUNDLE_ALTERED_CHECK if sky_case == "pair-mismatch" else BUNDLE_CHECK, False, "; ".join(problems[:10]))
    loaded = sorted(m for m in ("numba", "game.core", "game.sky", "game.engine1") if m in sys.modules)
    rep.add(EARLY_STOP_CHECK, not loaded, "loaded before the refusal: " + (", ".join(loaded) if loaded else "nothing"))
    result = {"selftest": REPORT_SCHEMA, "start": str(env.get(ENV_FLAG, "1")).strip() or "1", "nonce": str(env.get(ENV_NONCE, "")),
              "requested_sky_case": sky_case, "build": build_identity(), "passed": False, "exit_code": 1, "checks": rep.checks}
    text = json.dumps(result, indent=1, ensure_ascii=False)
    out = Path(env[ENV_OUT]) if env.get(ENV_OUT) else None
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
    elif sys.stdout is not None:
        print(text)
    return 1


def run_selftest(environ=None) -> int:
    """Run all checks; write the JSON report; return 0 (all passed), 1 (a check failed) or 2 (refused / unusable setup)."""
    env = os.environ if environ is None else environ
    start = str(env.get(ENV_FLAG, "1")).strip() or "1"
    out = Path(env[ENV_OUT]) if env.get(ENV_OUT) else None
    rep = _Report()
    result: dict = {"selftest": REPORT_SCHEMA, "start": start, "nonce": str(env.get(ENV_NONCE, "")),
                    "requested_sky_case": str(env.get(ENV_SKY_CASE, "")).strip(), "build": build_identity()}
    code = 1
    try:
        from game import user_paths

        if not env.get(user_paths.ENV_USER_DATA) and env.get(ENV_ALLOW_REAL) != "1":
            rep.add("isolated user-data folder is set", False, f"{user_paths.ENV_USER_DATA} is not set; refusing to touch real player data")
            code = 2
        elif str(env.get(ENV_BODY_SLICE, "")).strip():  # TEST-ONLY synthetic body slice in a staged copy (never a release)
            from build import body_slice_selftest

            code = body_slice_selftest.run(env, rep, result, out=out)
        else:
            first = start == "1"
            result["paths"] = _step_paths(rep, env)
            _step_resources(rep)
            sky_case = str(env.get(ENV_SKY_CASE, "")).strip()
            _step_bundle(rep, altered_pair=sky_case == "pair-mismatch")
            result["sky_metadata"] = _step_sky_metadata(rep, expect_pair=sky_case != "pair-mismatch")
            if sky_case:  # acceptance matrix row (replaces the optional satellite step)
                result["sky_case"] = _step_sky_case(rep, env, sky_case)
            else:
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
