"""Make a TEST-ONLY copy of a built app with the synthetic body slice in its one canonical place (never a release).

  python tools/stage_body_slice_test.py --dist dist\\stable_app --out D:\\ETS-slice\\app
  python tools/stage_body_slice_test.py --compare <the self-test reports, e.g. (Get-ChildItem D:\\ETS-slice\\out\\*.json).FullName>

* ``--dist`` is a finished PyInstaller one-folder build (the EXE and its _internal folder), e.g. what
  build\\build_windows.ps1 -Tool pyinstaller -Target stable left in dist\\stable_app. It is only read: nothing in it changes.
* ``--out`` must be a new or empty folder outside the repository and outside --dist. The build is copied there, the five
  slice files of tools/body_slice_fixture.py are written to _internal/assets/bodies/glb/ets-synthetic-slice and a
  marker BODY_SLICE_TEST_BUILD.json is written next to the EXE (test only, not a release, slice id, file SHA-256).
* The copy is never an installer and must never be published: tools/audit_release_payload.py and the self-test's
  bundle check both refuse it (they name the slice files). Delete the folder when the test is done.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game.engine1.adapters import body_slice as S  # noqa: E402
from tools import body_slice_fixture as F  # noqa: E402

MARKER = "BODY_SLICE_TEST_BUILD.json"


def _commit() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def stage(dist: Path, out: Path) -> dict:
    dist, out = Path(dist).resolve(), Path(out).resolve()
    internal = dist / "_internal"
    if not internal.is_dir():
        raise SystemExit(f"refusing: {dist} is not a PyInstaller one-folder build (no _internal)")
    if out.is_relative_to(ROOT.resolve()) or out.is_relative_to(dist) or dist.is_relative_to(out):
        raise SystemExit("refusing: --out must lie outside the repository and outside --dist")
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"refusing: {out} is not empty")
    models = [p.relative_to(dist).as_posix() for p in dist.rglob("*") if p.suffix.lower() in (".glb", ".gltf")]
    if models:
        raise SystemExit(f"refusing: the build already holds model files: {models[:5]}")
    shutil.copytree(dist, out, symlinks=False, dirs_exist_ok=True)
    shas = F.write(out / "_internal" / S.SLICE_REL)
    problems = S.check(out / "_internal")
    if problems:
        raise SystemExit(f"the staged slice does not pass its own check: {problems}")
    marker = {"test_only": True, "not_a_release": True, "slice_id": S.SLICE_ID, "body": S.BODY,
              "place": f"_internal/{S.SLICE_REL}", "files": shas, "source_commit": _commit(),
              "gate": {"ETS_M5D_BODY_RENDER": "1", S.ENV_SLICE: S.SLICE_ID}}
    (out / MARKER).write_text(json.dumps(marker, indent=1) + "\n", encoding="utf-8")
    return marker


def compare(reports: list[Path]) -> list[str]:
    """Problems across the self-test reports of one test build (draw, off and any fallback cases):
    each passed; the same EXE (SHA-256); the same representative game state hash and save bytes; 'draw' drew the
    slice's LOD 2, 1, 0 at levels 0, 1, 2 in three different pictures; 'off' and every 'fallback' drew exactly the
    existing view of 'draw' at every level, pixel for pixel (same picture SHA-256)."""
    out: list[str] = []
    reps = {}
    for p in reports:
        try:
            reps[Path(p).name] = json.loads(Path(p).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            out.append(f"{p}: unreadable ({type(exc).__name__})")
    for n, r in reps.items():
        if r.get("selftest") != "ets-body-slice-selftest/1" or r.get("passed") is not True or r.get("exit_code") != 0:
            out.append(f"{n}: not a passed body-slice self-test")
    cases = {n: r.get("case") for n, r in reps.items()}
    if sorted(set(cases.values()) & {"draw", "off"}) != ["draw", "off"]:
        out.append(f"need at least one 'draw' and one 'off' report, got {cases}")
    for key in ("executable_sha256", "game"):
        vals = {json.dumps(r.get(key), sort_keys=True) for r in reps.values()}
        if len(vals) != 1:
            out.append(f"{key} differs between the reports")
    draws = [r for r in reps.values() if r.get("case") == "draw"]
    if draws:
        lv = draws[0].get("body_slice", {}).get("levels", [])
        if [x.get("lod") for x in lv] != [2, 1, 0] or not all(x.get("drawn") for x in lv) or len({x.get("image_sha256") for x in lv}) != 3:
            out.append("draw: not LOD 2, 1, 0 drawn in three different pictures")
        existing = [x.get("existing_view_sha256") for x in lv]
        for n, r in reps.items():
            if r.get("case") in ("off", "fallback"):
                got = [x.get("image_sha256") for x in r.get("body_slice", {}).get("levels", [])]
                if got != existing or any(x.get("drawn") for x in r.get("body_slice", {}).get("levels", [])):
                    out.append(f"{n}: not the existing view of the draw report at every level")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dist", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--compare", type=Path, nargs="+", help="self-test reports of one test build (draw, off, fallback ...)")
    a = ap.parse_args(argv)
    if a.compare:
        problems = compare(a.compare)
        print("\n".join(problems) or f"COMPARE OK: {len(a.compare)} reports agree")
        return 1 if problems else 0
    if a.dist is None or a.out is None:
        ap.error("give --dist and --out (or --compare)")
    m = stage(a.dist, a.out)
    print(json.dumps(m, indent=1))
    print(f"TEST-ONLY slice build ready in {a.out} (not a release; delete it after the test)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
