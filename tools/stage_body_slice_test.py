"""Make a TEST-ONLY copy of a built app with the synthetic body slice at its canonical paths, damage it on purpose, and run
the packaged self-test matrix on it (ETS-M5D-INSTALLED-BODY-SYNTHETIC-R2, R3 judging). Never a release, never an installer.

  python tools/stage_body_slice_test.py stage  --dist dist/stable_app --out <new folder> --nonce <n> [--commit <sha>]
  python tools/stage_body_slice_test.py damage --copy <staged folder> --kind <kind>        # prints the exact expected problems
  python tools/stage_body_slice_test.py matrix --dist dist/stable_app --work <new folder> --commit <sha> [--allow-native-not-run]
                                              [--damages kind,kind,...] [--summary <file.json>]
  python tools/stage_body_slice_test.py compare --nonce <n> --commit <sha> [--allow-native-not-run] <self-test reports ...>

* ``--dist`` is a finished PyInstaller one-folder build (the EXE, STAGE_MANIFEST.json and _internal). It is only read.
* ``stage`` copies it to ``--out`` (new or empty, outside the repository and outside --dist), writes the five files of
  tools/body_slice_fixture.py under _internal/assets/bodies/glb (ceres/lod0|1|2.glb = the canonical paths of
  build/body_glb_release_manifest.json; ets-synthetic-slice/ = manifest and notice) and BODY_SLICE_TEST_BUILD.json next to
  the EXE (nonce, exact build commit, EXE and STAGE_MANIFEST SHA-256, file SHA-256).
* ``matrix`` stages one copy and starts its EXE once per row, each in a fresh sandbox (working folder, user data,
  LOCALAPPDATA, HOME, XDG cache, temp; tools/ci_celestial_acceptance.py): draw, off, every damage the host can make, the
  isolated-mode refusals (mixed settings, wrong gate/nonce/build) and the layout refusals (STAGE_MANIFEST only in
  _internal = M3, a second copy). After each row the copy is restored and compared file by file with the pristine copy.
  It also runs the release audit and the GLB allowlist on the copy: both must refuse exactly the three synthetic GLBs.
  ``--allow-native-not-run``: a host without an OpenGL 3.3 context (a CI runner) records the native draw as NOT_RUN
  (exit 3) instead of failing; never a pass for the native rows. Without it every row must draw natively.
* Delete the folders when the test is done; they must never be published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from build import body_slice_selftest as S  # noqa: E402
from build import installer_selftest as ST  # noqa: E402
from tools import body_slice_fixture as F  # noqa: E402

GLB = f"_internal/{S.GLB_ROOT}"
EXE_NAMES = ("EarthtoSpace.exe", "EarthtoSpace")


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def find_exe(folder: Path) -> Path:
    found = [folder / n for n in EXE_NAMES if (folder / n).is_file()]
    if len(found) != 1:
        raise SystemExit(f"refusing: {folder} must hold exactly one of {EXE_NAMES} next to _internal")
    return found[0]


def tree(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): _sha(p) for p in sorted(folder.rglob("*")) if p.is_file() and not p.is_symlink()}


def stage(dist: Path, out: Path, nonce: str, commit: str | None = None) -> dict:
    dist, out = Path(dist).resolve(), Path(out).resolve()
    if not (dist / "_internal").is_dir() or not (dist / ST.STAGE_MANIFEST_NAME).is_file():
        raise SystemExit(f"refusing: {dist} is not a staged PyInstaller one-folder build (_internal + STAGE_MANIFEST.json)")
    if out.is_relative_to(ROOT.resolve()) or out.is_relative_to(dist) or dist.is_relative_to(out):
        raise SystemExit("refusing: --out must lie outside the repository and outside --dist")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"refusing: {out} is not empty")
    if not nonce or not nonce.strip():
        raise SystemExit("refusing: --nonce must not be empty")
    models = [p.relative_to(dist).as_posix() for p in dist.rglob("*") if p.suffix.lower() in S.MODEL_SUFFIXES]
    if models:
        raise SystemExit(f"refusing: the build already holds model files: {models[:5]}")
    manifest = json.loads((dist / ST.STAGE_MANIFEST_NAME).read_text(encoding="utf-8"))
    if commit is not None and commit != manifest.get("source_commit"):
        raise SystemExit(f"refusing: --commit {commit} is not the build's source commit {manifest.get('source_commit')}")
    exe = find_exe(dist)
    shutil.copytree(dist, out, symlinks=False, dirs_exist_ok=True)
    F.write(out / GLB)
    staged = {f["path"] for f in manifest["files"]}
    problems = S.check(out, out / "_internal", staged)
    if problems:
        raise SystemExit(f"the staged copy does not pass its own check: {problems}")
    marker = {"schema": S.MARKER_SCHEMA, "test_only": True, "not_a_release": True, "slice_id": S.SLICE_ID, "body": S.BODY,
              "nonce": nonce, "build_commit": manifest["source_commit"], "exe_sha256": _sha(out / exe.name),
              "stage_manifest_sha256": _sha(out / ST.STAGE_MANIFEST_NAME), "files": S.slice_rels()}
    (out / S.MARKER).write_text(json.dumps(marker, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return marker


# ---------------------------------------------------------------------------------------------- damage
def _flip(p: Path, at: int = 100) -> None:
    b = bytearray(p.read_bytes())
    b[at] ^= 0x01
    p.write_bytes(bytes(b))


def _link_dir(link: Path, target: Path) -> str:
    """A directory junction on Windows, a symlink elsewhere; '' when the host refuses (then the row is not run)."""
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            link.symlink_to(target, target_is_directory=True)
        return ""
    except (OSError, ImportError, AttributeError) as exc:
        return f"{type(exc).__name__}: {exc}"


def damage(copy: Path, kind: str) -> tuple[str, ...]:
    """Apply one damage to a staged copy; -> the EXACT problem lines S.check must report for it, nothing more or less
    (R3: a fallback row passes only in that one expected state). () = the host cannot make it (not run)."""
    copy = Path(copy)
    g = copy / GLB
    lod = {k: g / S.LOD_REL[k] for k in (0, 1, 2)}
    rel = {k: f"{S.GLB_ROOT}/{S.LOD_REL[k]}" for k in (0, 1, 2)}
    size = {k: S.FILES[S.LOD_REL[k]][0] for k in (0, 1, 2)}
    notice, manifest = f"{S.GLB_ROOT}/{S.NOTICE_REL}", f"{S.GLB_ROOT}/{S.MANIFEST_REL}"
    pin = " is not the pinned synthetic file"
    if kind == "missing-lod1":
        lod[1].unlink()
        return (f"missing file: {rel[1]}",)
    if kind == "byte-lod0":
        _flip(lod[0])
        return (f"modified: {rel[0]}{pin}",)
    if kind == "size-lod2":
        lod[2].write_bytes(lod[2].read_bytes() + b"\0")
        return (f"size: {rel[2]} has {size[2] + 1} bytes, the pinned synthetic file {size[2]}",)
    if kind == "lod-swap":
        a, b = lod[0].read_bytes(), lod[2].read_bytes()
        lod[0].write_bytes(b)
        lod[2].write_bytes(a)
        return (f"size: {rel[0]} has {size[2]} bytes, the pinned synthetic file {size[0]}",
                f"size: {rel[2]} has {size[0]} bytes, the pinned synthetic file {size[2]}")
    if kind == "manifest-and-file":  # the file changed AND the manifest rewritten to match: the pins still refuse
        _flip(lod[1])
        m = g / S.MANIFEST_REL
        doc = json.loads(m.read_text(encoding="utf-8"))
        doc["models"][0]["lods"][1]["sha256"] = _sha(lod[1])
        # bytes, not text mode: the same LF bytes on every OS (Windows text mode wrote CRLF, a size change, not this row)
        m.write_bytes((json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii"))
        return (f"modified: {rel[1]}{pin}", f"modified: {manifest}{pin}")
    if kind == "notice-edit":
        p = g / S.NOTICE_REL
        p.write_bytes(p.read_bytes().replace(b"NONE:", b"DONE:"))
        return (f"modified: {notice}{pin}",)
    if kind == "extra-body":  # the synthetic bytes at another body's canonical path
        p = g / "eris" / "lod0.glb"
        p.parent.mkdir()
        p.write_bytes(lod[0].read_bytes())
        return (f"unexpected folder: {S.GLB_ROOT}/eris", f"unexpected file: {S.GLB_ROOT}/eris/lod0.glb")
    if kind == "alias-name":  # an 8.3-style alias next to the real file
        (g / S.BODY / "LOD0~1.GLB").write_bytes(lod[0].read_bytes())
        return (f"alias-like name: {S.GLB_ROOT}/{S.BODY}/LOD0~1.GLB",)
    if kind == "case-twin":  # a case-sensitive file system only
        p = g / S.BODY / "LOD0.glb"
        if os.path.exists(p):
            return ()
        p.write_bytes(lod[0].read_bytes())
        if not lod[0].is_file() or _sha(lod[0]) != S.FILES[S.LOD_REL[0]][1]:
            return ()
        twin = f"{S.GLB_ROOT}/{S.BODY}/LOD0.glb"  # sorted first, so the real lod0.glb is the second name of the pair
        return (f"unexpected file: {twin}", f"found twice (by case): {twin} and {rel[0]}", f"missing file: {rel[0]}")
    if kind == "twin-top":  # a second copy next to the EXE (outside _internal)
        p = copy / S.GLB_ROOT / S.LOD_REL[0]
        p.parent.mkdir(parents=True)
        p.write_bytes(lod[0].read_bytes())
        return (f"second copy or model file outside the canonical place: {S.GLB_ROOT}/{S.LOD_REL[0]}",)
    if kind == "linked-folder":  # the ceres folder replaced by a junction (Windows) / symlink to an identical copy outside
        outside = copy.parent / f"{copy.name}-linked-ceres"
        shutil.copytree(g / S.BODY, outside)
        shutil.rmtree(g / S.BODY)
        if _link_dir(g / S.BODY, outside):
            shutil.copytree(outside, g / S.BODY)
            return ()
        return (f"link, junction or reparse point: {S.GLB_ROOT}/{S.BODY}",)
    if kind == "ads":  # Windows NTFS: an alternate data stream on lod0 (the main stream unchanged)
        if os.name != "nt":
            return ()
        with open(f"{lod[0]}:ets-extra", "wb") as f:
            f.write(b"hidden")
        return (f"alternate data stream: {rel[0]}:ets-extra:$DATA",)
    raise SystemExit(f"unknown damage {kind!r}")


DAMAGES = ("missing-lod1", "byte-lod0", "size-lod2", "lod-swap", "manifest-and-file", "notice-edit", "extra-body",
           "alias-name", "case-twin", "twin-top", "linked-folder", "ads")


def restore(copy: Path, pristine: dict[str, str]) -> list[str]:
    """Put the slice back exactly as staged; -> differences from the pristine copy (empty = restored)."""
    copy = Path(copy)
    g = copy / GLB
    for p in (g / S.BODY, copy / "assets", copy.parent / f"{copy.name}-linked-ceres"):
        if os.path.lexists(p):
            if S.is_reparse(p):
                os.rmdir(p) if os.name == "nt" else p.unlink()
            else:
                shutil.rmtree(p)
    for p in sorted(g.iterdir()) if g.is_dir() else ():
        if p.name != S.NOTICE_DIR:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    shutil.rmtree(g / S.NOTICE_DIR, ignore_errors=True)
    F.write(g)
    internal_twin = copy / "_internal" / ST.STAGE_MANIFEST_NAME
    if internal_twin.exists():
        if not (copy / ST.STAGE_MANIFEST_NAME).exists():
            internal_twin.replace(copy / ST.STAGE_MANIFEST_NAME)
        else:
            internal_twin.unlink()
    now = tree(copy)
    return [f"{r}: {'added' if r not in pristine else 'removed' if r not in now else 'changed'}"
            for r in sorted(set(now) | set(pristine)) if now.get(r) != pristine.get(r)]


# ---------------------------------------------------------------------------------------------- matrix
def _start(exe: Path, work: Path, out: Path, env_extra: dict, timeout: float = 1500.0):
    from tools import ci_celestial_acceptance as CA

    box = CA.sandbox(work, out.stem)
    before = CA.snapshot(box, exe.parent)
    if out.exists():
        out.unlink()
    env = CA.clean_env({})
    for k in (S.ENV_RENDER, S.ENV_SLICE, S.ENV_EXPECT, S.ENV_BUILD, S.ENV_MODE, ST.ENV_NONCE, ST.ENV_ALLOW_REAL,
              "ETS_M5D_BODY_ASSETS", "EARTHTOSPACE_BODY_ASSET_DIR", "EARTHTOSPACE_BODY_ASSET_MANIFEST"):
        env.pop(k, None)  # nothing of the caller's own environment decides a row
    env.update({"EARTHTOSPACE_SELFTEST": "1", "EARTHTOSPACE_SELFTEST_OUT": str(out), "SOLARIS_NO_ERROR_DIALOG": "1",
                "EARTHTOSPACE_USER_DATA": str(box["ud"]), "LOCALAPPDATA": str(box["lad"]), "HOME": str(box["home"]),
                "XDG_CACHE_HOME": str(box["xdg"]), "TMP": str(box["tmp"]), "TEMP": str(box["tmp"]), "TMPDIR": str(box["tmp"])})
    env.update({k: v for k, v in env_extra.items() if v is not None})
    t0 = time.time()
    try:
        code = subprocess.run([str(exe)], cwd=box["cwd"], env=env, timeout=timeout, capture_output=True).returncode
    except subprocess.TimeoutExpired:
        code = None
    try:
        report = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    after = CA.snapshot(box, exe.parent)
    return code, report, before, after, round(time.time() - t0, 1)


DRIVER_CACHE = ("xdg/mesa_shader_cache/", "xdg/mesa_shader_cache_db/")  # the Mesa GL driver's own cache (Linux), never ours


def split_driver_cache(left: list[str], drew: bool) -> tuple[list[str], list[str]]:
    """(what the start left behind, the GL driver's own shader-cache files). Only a start that drew natively may leave the
    driver's cache, and only files added in that one folder; everything else stays a finding."""
    if not drew:
        return left, []
    driver = [x for x in left if x.startswith(DRIVER_CACHE) and x.endswith(" added")]
    return [x for x in left if x not in driver], driver


def matrix(dist: Path, work: Path, commit: str, allow_not_run: bool = False, damages=DAMAGES) -> list[dict]:
    from tools import ci_celestial_acceptance as CA

    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    nonce = secrets.token_hex(8)
    copy = work / "app"
    stage(dist, copy, nonce, commit)
    exe = find_exe(copy)
    pristine = tree(copy)
    rows: list[dict] = []
    gate = {S.ENV_RENDER: "1", S.ENV_SLICE: S.SLICE_ID, S.ENV_BUILD: commit, ST.ENV_NONCE: nonce}
    off = {S.ENV_RENDER: None, S.ENV_SLICE: None, S.ENV_BUILD: commit, ST.ENV_NONCE: nonce}
    native_ok = (0, S.EXIT_NOT_RUN) if allow_not_run else (0,)

    def judge(name: str, env: dict, codes: tuple, untouched: tuple, check=None) -> dict:
        out = work / "reports" / f"{name}.json"
        out.parent.mkdir(exist_ok=True)
        code, rep, before, after, secs = _start(exe, work, out, env)
        problems = []
        if code not in codes or rep.get("exit_code") != code:
            problems.append(f"exit {code} (report {rep.get('exit_code')!r}), expected one of {codes}")
        if check is not None:
            problems += check(rep)
        native = (rep.get("native") or {}).get("status")
        left, driver = split_driver_cache(CA.left_behind(before, after, untouched), native == "RUN")
        problems += [f"left behind: {x}" for x in left[:8]]
        row = {"row": name, "exit": code, "seconds": secs, "verdict": "PASS" if not problems else "FAIL", "problems": problems,
               "native": native, "driver_shader_cache_files": len(driver), "report": str(out)}
        if code == S.EXIT_NOT_RUN and not problems:
            row["verdict"] = "PASS (native NOT_RUN)"
        rows.append(row)
        print(f"{name}: {row['verdict']} - exit {code}, {secs}s" + ("; " + "; ".join(problems) if problems else ""), flush=True)
        return rep

    def slice_report(case: str):
        def c(rep):
            out = []
            if rep.get("selftest") != S.SCHEMA or rep.get("case") != case:
                out.append(f"not a {case} body-slice report")
            if rep.get("nonce") != nonce or (rep.get("build") or {}).get("stage_manifest", {}).get("source_commit") != commit:
                out.append("nonce or build commit not this run's")
            return out
        return c

    keep = CA.NORMAL_UNTOUCHED
    judge("D1-draw", {**gate, S.ENV_MODE: "draw"}, native_ok, keep, slice_report("draw"))
    judge("O1-off", {**off, S.ENV_MODE: "off"}, native_ok, keep, slice_report("off"))
    for kind in damages:
        expect = damage(copy, kind)
        if expect:
            judge(f"F-{kind}", {**gate, S.ENV_MODE: "fallback", S.ENV_EXPECT: json.dumps(list(expect))}, native_ok, keep,
                  slice_report("fallback"))
        else:
            rows.append({"row": f"F-{kind}", "verdict": "NOT_RUN", "problems": ["this host cannot make this damage"]})
            print(f"F-{kind}: NOT_RUN (this host cannot make it)", flush=True)
        diff = restore(copy, pristine)
        if diff:
            raise SystemExit(f"the copy could not be restored after {kind}: {diff[:5]}")
    refusals = {
        "G1-mixed-external-folder": {**gate, S.ENV_MODE: "draw", "ETS_M5D_BODY_ASSETS": "1", "EARTHTOSPACE_BODY_ASSET_DIR": str(work)},
        "G2-mixed-sky-case": {**gate, S.ENV_MODE: "draw", "EARTHTOSPACE_SELFTEST_SKY_CASE": "none"},
        "G3-gate-not-exact": {**gate, S.ENV_MODE: "draw", S.ENV_SLICE: S.SLICE_ID[:-1] + "2"},
        "G4-render-switch-off": {**gate, S.ENV_MODE: "draw", S.ENV_RENDER: None},
        "G5-wrong-nonce": {**gate, S.ENV_MODE: "draw", ST.ENV_NONCE: nonce + "x"},
        "G6-wrong-build": {**gate, S.ENV_MODE: "draw", S.ENV_BUILD: "0" * 40},
        "G7-off-with-gate": {**gate, S.ENV_MODE: "off"},
    }
    for name, env in refusals.items():
        judge(name, env, (2,), keep, lambda rep: [] if rep.get("checks") and rep["checks"][-1]["ok"] is False else ["no refusal check"])
    for name, plant in (("L1-m3-manifest-only-in-internal", "move"), ("L2-twin-manifest-in-internal", "copy")):
        src, dst = copy / ST.STAGE_MANIFEST_NAME, copy / "_internal" / ST.STAGE_MANIFEST_NAME
        shutil.copy2(src, dst) if plant == "copy" else src.replace(dst)
        judge(name, {**gate, S.ENV_MODE: "draw"}, (1,), ("cwd", "ud", "lad", "home", "xdg", "tmp", "package"),
              lambda rep: [] if [c["name"] for c in rep.get("checks", [])] == [ST.BUNDLE_CHECK, ST.EARLY_STOP_CHECK]
              and rep["checks"][1]["ok"] is True else ["not the early layout refusal (bundle + early-stop checks)"])
        diff = restore(copy, pristine)
        if diff:
            raise SystemExit(f"the copy could not be restored after {name}: {diff[:5]}")
    rows.append(release_refusals(copy))
    reports = sorted(str(p) for p in (work / "reports").glob("[DOF]*.json") if p.is_file())
    problems = compare([Path(p) for p in reports], allow_not_run, nonce=nonce, commit=commit)
    rows.append({"row": "C1-compare", "verdict": "PASS" if not problems else "FAIL", "problems": problems})
    print(f"C1-compare: {'PASS' if not problems else 'FAIL'} " + "; ".join(problems), flush=True)
    return rows


def release_refusals(copy: Path) -> dict:
    """The normal release audit and the GLB allowlist on the synthetic copy: each must refuse exactly the three GLBs."""
    want = sorted(f"{GLB}/{S.LOD_REL[k]}" for k in (0, 1, 2))
    rep = copy.parent / "audit-slice-copy.json"
    a = subprocess.run([sys.executable, str(ROOT / "tools" / "audit_release_payload.py"), "--payload", str(copy), "--root", str(ROOT),
                        "--no-pyz", "--report", str(rep)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        forbidden = sorted(x["path"] for x in json.loads(rep.read_text(encoding="utf-8"))["forbidden"])
    except (OSError, ValueError, KeyError, TypeError):
        forbidden = None
    b = subprocess.run([sys.executable, str(ROOT / "tools" / "body_glb_release_allowlist.py"), "check-payload", str(copy)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    refused = sorted(line[len("REFUSED "):].split(":", 1)[0] for line in b.stdout.splitlines() if line.startswith("REFUSED "))
    problems = []
    if a.returncode == 0 or forbidden != want:
        problems.append(f"release audit: exit {a.returncode}, forbidden {forbidden}, expected exactly {want}")
    if b.returncode != 1 or refused != want:
        problems.append(f"GLB allowlist: exit {b.returncode}, refused {refused}, expected exactly {want}; {b.stdout[-300:]}")
    print(f"R1-release-refuses-synthetic: {'PASS' if not problems else 'FAIL'} " + "; ".join(problems), flush=True)
    return {"row": "R1-release-refuses-synthetic", "verdict": "PASS" if not problems else "FAIL", "problems": problems,
            "audit_exit": a.returncode, "allowlist_exit": b.returncode, "forbidden": forbidden, "refused": refused}


HEX64 = frozenset("0123456789abcdef")
REPORT_KEYS = ("selftest", "case", "slice_id", "body", "frozen", "position", "executable_sha256", "stage_manifest_sha256",
               "marker_sha256", "nonce", "build", "paths", "bundle_findings", "slice_problems", "game_path", "game", "native",
               "passed", "exit_code", "checks")


def _hex64(v) -> bool:
    return isinstance(v, str) and len(v) == 64 and set(v) <= HEX64


def _checks_problems(n: str, r: dict, native_run: bool) -> list[str]:
    """Every check present, named once, passed (True itself); the case's required checks all there (R3)."""
    out = []
    checks = r.get("checks")
    if not isinstance(checks, list) or not checks or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) and isinstance(c.get("ok"), bool) for c in checks):
        return [f"{n}: checks missing or malformed"]
    names = [c["name"] for c in checks]
    if len(set(names)) != len(names):
        out.append(f"{n}: a check is listed twice")
    failed = [c["name"] for c in checks if c["ok"] is not True]
    if failed:
        out.append(f"{n}: detailed checks failed: {failed[:4]}")
    need, fixed, auto = S.required_checks(r.get("case"), native_run)
    missing = sorted(need - set(names))
    if missing:
        out.append(f"{n}: required checks missing: {missing}")
    if sum(x.startswith(S.CHECK_FIXED) for x in names) != fixed or sum(x.startswith(S.CHECK_AUTO) for x in names) != auto:
        out.append(f"{n}: expected {fixed} fixed-level and {auto} automatic-step checks")
    return out


def _frames_problems(n: str, nat: dict, draw: bool, existing: list | None) -> list[str]:
    """A native RUN record complete: 3 fixed levels 0/1/2 and every automatic step of S.AUTO_PATH in order, each frame with
    its pictures; draw drew LOD 2/1/0 (fixed) and the expected automatic levels, re-entry = the first near picture; off and
    fallback drew the existing view in every frame (= the draw report's existing views when there is one)."""
    out = []
    fixed, auto = nat.get("fixed"), nat.get("automatic")
    if not isinstance(fixed, list) or not isinstance(auto, list) or not all(isinstance(x, dict) for x in fixed + auto):
        return [f"{n}: native fixed/automatic records missing"]
    if [x.get("level") for x in fixed] != [0, 1, 2]:
        out.append(f"{n}: fixed levels are not exactly 0, 1, 2")
    want = [(d, w) for d, w in S.AUTO_PATH]
    got = [(x.get("distance_radii"), x.get("level")) for x in auto]
    if [x.get("step") for x in auto] != list(range(len(want))) or got != want:
        out.append(f"{n}: the automatic record is incomplete or out of order ({len(auto)} of {len(want)} steps)")
    for x in fixed + auto:
        if not (_hex64(x.get("image_sha256")) and _hex64(x.get("existing_view_sha256")) and isinstance(x.get("drawn"), bool)
                and isinstance(x.get("selector"), str)):
            out.append(f"{n}: a frame record lacks its pictures or draw flag")
            break
    if out:
        return out
    if any(not x["selector"].startswith("forced") for x in fixed) or any(not x["selector"].startswith("automatic") for x in auto):
        out.append(f"{n}: fixed frames must be the forced selector, automatic steps the real selector")
    if draw:
        if [x.get("lod") for x in fixed] != [2, 1, 0] or not all(x["drawn"] for x in fixed) or len({x["image_sha256"] for x in fixed}) != 3:
            out.append("draw: fixed levels did not draw LOD 2, 1, 0 in three different pictures")
        if [x.get("lod") for x in auto] != [S.glb_lod(w) for _d, w in want] or not all(x["drawn"] for x in auto):
            out.append("draw: the automatic run did not draw the expected LOD at every step")
        if any(x["image_sha256"] == x["existing_view_sha256"] for x in fixed + auto):
            out.append("draw: a model frame is the existing view")
        near = [x["image_sha256"] for x, (_d, w) in zip(auto, want) if w == 2]
        if len(set(near)) != 1:
            out.append("draw: re-entry did not give the first near picture")
        if nat.get("automatic_changes") != 4 or nat.get("reads") != 3:
            out.append(f"draw: automatic changes {nat.get('automatic_changes')!r} (want 4), reads {nat.get('reads')!r} (want 3)")
        e = nat.get("expiry") or {}
        if not (e.get("drawn") is False and e.get("model") is False and e.get("same_as_existing_view") is True
                and e.get("live_keys") == 0):
            out.append("draw: the rights expiry did not fall back to the existing view")
    else:
        rows = fixed + auto
        if any(x["drawn"] for x in rows) or any(x["image_sha256"] != x["existing_view_sha256"] for x in rows):
            out.append(f"{n}: not the existing view in every frame")
        elif existing is not None and [x["image_sha256"] for x in rows] != existing:
            out.append(f"{n}: not the existing view of the draw report in every frame")
    return out


def compare(reports: list[Path], allow_not_run: bool = False, *, nonce: str, commit: str) -> list[str]:
    """Across the draw, off and fallback reports of one copy (R3: an independent judge of the reports, not of the copy):
    every report complete (exact required keys), this run's nonce and build commit, passed with EVERY detailed check passed
    (with ``allow_not_run``, exit 3 and native NOT_RUN otherwise); exactly one draw and one off; the same EXE, STAGE_MANIFEST,
    marker, state hash and save bytes; draw/off = exactly the slice, a fallback = exactly its expected problems; the native
    records complete (3 fixed levels, every automatic step) and off/fallback frame for frame the draw report's existing view."""
    out: list[str] = []
    if not (isinstance(nonce, str) and nonce) or not (isinstance(commit, str) and len(commit) == 40):
        return ["compare needs this run's nonce and the exact 40-character build commit"]
    reps = {}
    for p in reports:
        try:
            reps[Path(p).name] = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out.append(f"{p}: unreadable ({type(exc).__name__})")
    slice_lines = sorted(S.bundle_lines(S.slice_rels()))
    for n, r in list(reps.items()):
        if not isinstance(r, dict):
            out.append(f"{n}: not a report")
            del reps[n]
            continue
        need = REPORT_KEYS + {"draw": ("credits",), "fallback": ("expected_problems",)}.get(r.get("case"), ())
        missing = [k for k in need if k not in r]
        if missing:
            out.append(f"{n}: required fields missing: {missing}")
            continue
        if r["selftest"] != S.SCHEMA or r["case"] not in S.MODES or r["slice_id"] != S.SLICE_ID or r["body"] != S.BODY:
            out.append(f"{n}: not a {S.SCHEMA} report of {S.SLICE_ID}")
            continue
        if r["nonce"] != nonce:
            out.append(f"{n}: nonce {r['nonce']!r} is not this run's")
        build = r["build"] if isinstance(r["build"], dict) else {}
        if (build.get("stage_manifest") or {}).get("source_commit") != commit:
            out.append(f"{n}: build commit is not {commit}")
        native = r["native"].get("status") if isinstance(r["native"], dict) else None
        run_ok = r["passed"] is True and r["exit_code"] == 0 and native == "RUN"
        nr_ok = allow_not_run and r["passed"] is False and r["exit_code"] == S.EXIT_NOT_RUN and native == "NOT_RUN"
        if not (run_ok or nr_ok):
            out.append(f"{n}: not a passed body-slice self-test (exit {r['exit_code']!r}, native {native!r})")
        out += _checks_problems(n, r, native == "RUN")
        if r["case"] == "fallback":
            exp = r["expected_problems"]
            if not (isinstance(exp, list) and exp and isinstance(r["slice_problems"], list)
                    and sorted(r["slice_problems"]) == sorted(exp)):
                out.append(f"{n}: the refusal is not exactly the expected problems")
        elif r["slice_problems"] != [] or sorted(r["bundle_findings"] or []) != slice_lines:
            out.append(f"{n}: the copy is not exactly the staged release set plus the synthetic files")
        if r["case"] == "draw" and r["credits"] != {S.BODY: S.CREDIT}:
            out.append(f"{n}: not the synthetic test credit")
        if not isinstance(r["game_path"], dict) or r["game_path"].get("ceres_levels") != [False, False, False]:
            out.append(f"{n}: the game's own model path handed out a ceres level")
        g = r["game"] if isinstance(r["game"], dict) else {}
        if not (_hex64(g.get("save_sha256")) and isinstance(g.get("state_hash"), str) and g.get("state_hash")):
            out.append(f"{n}: the game record is incomplete")
    cases = [r.get("case") for r in reps.values() if isinstance(r, dict)]
    if cases.count("draw") != 1 or cases.count("off") != 1:
        out.append(f"need exactly one draw and one off report, got {sorted(map(str, cases))}")
    for key in ("executable_sha256", "stage_manifest_sha256", "marker_sha256", "game"):
        vals = {json.dumps(r.get(key), sort_keys=True) for r in reps.values()}
        if len(vals) != 1 or vals == {"null"}:
            out.append(f"{key} differs between the reports or is missing")
    draws = [r for r in reps.values() if r.get("case") == "draw" and (r.get("native") or {}).get("status") == "RUN"]
    existing = None
    if draws:
        out += _frames_problems("draw", draws[0]["native"], True, None)
        nat = draws[0]["native"]
        if isinstance(nat.get("fixed"), list) and isinstance(nat.get("automatic"), list):
            existing = [x.get("existing_view_sha256") for x in nat["fixed"] + nat["automatic"] if isinstance(x, dict)]
    elif not allow_not_run:
        out.append("no draw report with the native draw run")
    for n, r in reps.items():
        nat2 = r.get("native") if isinstance(r, dict) else None
        if isinstance(nat2, dict) and nat2.get("status") == "RUN" and r.get("case") in ("off", "fallback"):
            out += _frames_problems(n, nat2, False, existing)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("stage")
    a1.add_argument("--dist", type=Path, required=True)
    a1.add_argument("--out", type=Path, required=True)
    a1.add_argument("--nonce", required=True)
    a1.add_argument("--commit")
    a2 = sub.add_parser("damage")
    a2.add_argument("--copy", type=Path, required=True)
    a2.add_argument("--kind", choices=DAMAGES, required=True)
    a3 = sub.add_parser("matrix")
    a3.add_argument("--dist", type=Path, required=True)
    a3.add_argument("--work", type=Path, required=True)
    a3.add_argument("--commit", required=True)
    a3.add_argument("--allow-native-not-run", action="store_true")
    a3.add_argument("--summary", type=Path)
    a3.add_argument("--damages", help=f"comma list of damage rows (default all: {','.join(DAMAGES)})")
    a4 = sub.add_parser("compare")
    a4.add_argument("reports", type=Path, nargs="+")
    a4.add_argument("--nonce", required=True, help="the nonce of the staged copy (BODY_SLICE_TEST_BUILD.json)")
    a4.add_argument("--commit", required=True, help="the exact build commit (STAGE_MANIFEST.json source_commit)")
    a4.add_argument("--allow-native-not-run", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "stage":
        print(json.dumps(stage(a.dist, a.out, a.nonce, a.commit), indent=1))
        print(f"TEST-ONLY synthetic copy ready in {a.out} (not a release; delete it after the test)")
        return 0
    if a.cmd == "damage":
        why = damage(a.copy, a.kind)
        print(json.dumps(list(why)) if why else "NOT_RUN: this host cannot make this damage")
        return 0 if why else 3
    if a.cmd == "compare":
        problems = compare(a.reports, a.allow_native_not_run, nonce=a.nonce, commit=a.commit)
        print("\n".join(problems) or f"COMPARE OK: {len(a.reports)} reports agree")
        return 1 if problems else 0
    damages = tuple(x for x in (a.damages or "").split(",") if x) or DAMAGES
    unknown = [x for x in damages if x not in DAMAGES]
    if unknown:
        ap.error(f"unknown damage rows {unknown}")
    rows = matrix(a.dist, a.work, a.commit, a.allow_native_not_run, damages)
    if a.summary:
        a.summary.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    bad = [r["row"] for r in rows if r["verdict"] == "FAIL"]
    print(f"MATRIX: {len(rows)} rows, {sum(r['verdict'].startswith('PASS') for r in rows)} PASS, "
          f"{sum(r['verdict'] == 'NOT_RUN' for r in rows)} NOT_RUN, {len(bad)} FAIL" + (f" {bad}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
