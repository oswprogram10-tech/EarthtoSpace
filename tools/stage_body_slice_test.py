"""Make a TEST-ONLY copy of a built app with the synthetic body slice in its one canonical place (never a release).

  python tools/stage_body_slice_test.py --dist dist\\EarthtoSpace --out D:\\ETS-slice\\app

* ``--dist`` is a finished PyInstaller one-folder build (the EXE and its _internal folder), e.g. what
  build\\build_windows.ps1 -Target stable left in dist\\EarthtoSpace. It is only read: nothing in it changes.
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dist", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    m = stage(a.dist, a.out)
    print(json.dumps(m, indent=1))
    print(f"TEST-ONLY slice build ready in {a.out} (not a release; delete it after the test)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
