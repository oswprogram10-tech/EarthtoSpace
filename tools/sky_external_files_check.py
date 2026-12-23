#!/usr/bin/env python3
"""All external files of the dated sky, offline: the 4 base files and the 5 satellite kernels (metadata acceptance).

The game never downloads, never bundles and never activates them by itself. A person fetches the official files, keeps
them in two folders of their own (outside the install folder is recommended; the uninstaller removes only what it
installed) and names them with environment variables (see docs/installer_celestial_acceptance_matrix.md):
  EARTHTOSPACE_SKY_KERNEL_DIR     the 4 required DE440-set files (assets/sky/kernel_manifest.json, SHA-256 pinned)
  EARTHTOSPACE_SKY_SATELLITE_DIR  the 5 NAIF satellite kernels (assets/sky/s32_ext_manifest.json, MD5 as NAIF publishes)
  EARTHTOSPACE_SKY_SATELLITES=1   the satellite switch (default off)

    python tools/sky_external_files_check.py [--base <folder>] [--satellites <folder>] [--json <out>]

Without folders it lists the 9 files (name, official link, exact size, hash). With folders it checks each file: missing,
wrong size, wrong hash, or ok, and the totals (9 files, 4,367,286,448 bytes). Use it before installing, after an
uninstall (the files must still be there, unchanged) and after a recovery. Never prints a folder path; never writes into
the folders. Exit 0 = both folders given and all 9 ok, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.engine1.adapters.dated_sky import ENV_SATELLITE_DIR  # noqa: E402
from game.sky import provider as P  # noqa: E402
from tools import sky_satellite_offline_check as SAT  # noqa: E402

EXPECTED_COUNT = 9
EXPECTED_BYTES = 4_367_286_448  # 132,814,000 (4 base files) + 4,234,472,448 (5 satellite kernels)
STATE_KO = {"ok": "정상", "missing": "없음", "wrong_size": "크기가 다름(받다 끊겼거나 다른 파일)",
            "wrong_hash": "해시가 다름(손상되었거나 다른 파일)"}


def needed() -> list[dict]:
    """The 9 files: family ('base' / 'satellite'), file, url, bytes, algorithm and hash."""
    man = P._load_manifest()  # the 4 required entries, strictly checked by the game's own loader
    raw = json.loads((ROOT / "assets/sky/kernel_manifest.json").read_text(encoding="utf-8"))
    url = {f["file"]: f["url"] for f in raw["files"]}
    out = [{"family": "base", "file": n, "url": url[n], "bytes": man[n]["bytes"], "algo": "sha256", "hash": man[n]["sha256"]}
           for n in P.REQUIRED_FILES]
    out += [{"family": "satellite", "file": f["file"], "url": f["url"], "bytes": f["bytes"], "algo": "md5", "hash": f["md5"],
             "moons": f["moons"]} for f in SAT.needed_files()]
    return out


def _digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check(files: list[dict], base: Path | None, sat: Path | None) -> list[dict]:
    rows = []
    for f in files:
        folder = base if f["family"] == "base" else sat
        if folder is None:
            rows.append({**f, "state": None})
            continue
        p = folder / f["file"]
        if not p.is_file():
            state = "missing"
        elif p.stat().st_size != f["bytes"]:
            state = "wrong_size"
        else:
            state = "ok" if _digest(p, f["algo"]) == f["hash"] else "wrong_hash"
        rows.append({**f, "state": state})
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", type=Path, default=None, help=f"default: {P.ENV_KERNEL_DIR}")
    ap.add_argument("--satellites", type=Path, default=None, help=f"default: {ENV_SATELLITE_DIR}")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)

    def env_dir(name):
        v = os.environ.get(name, "").strip()
        return Path(v) if v else None

    base = a.base or env_dir(P.ENV_KERNEL_DIR)
    sat = a.satellites or env_dir(ENV_SATELLITE_DIR)
    files = needed()
    total = sum(f["bytes"] for f in files)
    if (len(files), total) != (EXPECTED_COUNT, EXPECTED_BYTES):
        print(f"목록이 바뀜: {len(files)}개 {total:,}바이트 (기대 {EXPECTED_COUNT}개 {EXPECTED_BYTES:,}바이트)")
        return 1
    print(f"날짜별 하늘 외부 파일 {len(files)}개, 합계 {total:,}바이트. 게임은 내려받지도 포함하지도 켜지도 않습니다.")
    for f in files:
        print(f"  [{f['family']}] {f['file']}  {f['bytes']:,}바이트  {f['algo'].upper()} {f['hash']}\n    {f['url']}")
    rows = check(files, base if base and base.is_dir() else None, sat if sat and sat.is_dir() else None)
    for label, folder in (("기본(base)", base), ("위성(satellite)", sat)):
        if folder is None:
            print(f"{label} 폴더를 지정하지 않음: 검사하지 않음")
        elif not folder.is_dir():
            print(f"{label} 폴더가 없음")
    for r in rows:
        if r["state"] is not None:
            print(f"  {r['file']}: {STATE_KO[r['state']]}")
    ok = [r for r in rows if r["state"] == "ok"]
    ok_bytes = sum(r["bytes"] for r in ok)
    print(f"정상 {len(ok)}/{len(files)}개, {ok_bytes:,}/{total:,}바이트")
    if a.json:
        a.json.write_text(json.dumps({"files": rows, "ok": len(ok), "ok_bytes": ok_bytes, "count": len(files), "bytes": total},
                                     ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0 if len(ok) == EXPECTED_COUNT else 1


if __name__ == "__main__":
    raise SystemExit(main())
