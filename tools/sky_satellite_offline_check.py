#!/usr/bin/env python3
"""Offline instructions and a no-network pre-check for the 19 dated satellites (celestial metadata R1).

The game never downloads and never bundles a kernel. To see the 19 moons on real dates, a person fetches the official files
themselves (on any machine, then copies them) and names two folders:
  EARTHTOSPACE_SKY_KERNEL_DIR     the four DE440-set files (tools/sky_kernel_status.py lists them)
  EARTHTOSPACE_SKY_SATELLITE_DIR  the five NAIF satellite kernels below
  EARTHTOSPACE_SKY_SATELLITES=1   the switch (default off)

    python tools/sky_satellite_offline_check.py [--dir <satellite folder>] [--json <out>]

Lists each needed file with its official link, exact size and MD5 from the shipped manifest (assets/sky/s32_ext_manifest.json,
only the files the 19 moons use), and, with a folder, checks each file offline: missing, wrong size, wrong MD5 (damaged or a
different file) or ok. The game applies the same checks and more (header pairs, SPK type) at run time; a file that fails only
hides its own moons. Never prints the folder's path. Exit 0 = all five ok, 1 = not all ok (or no folder given)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.engine1.adapters.dated_sky import ENV_SATELLITE_DIR as ENV_DIR  # noqa: E402
from game.engine1.adapters.dated_sky import SATELLITE_FILES, SATELLITES  # noqa: E402
from game.sky import ext_manifest as M  # noqa: E402
from game.sky import source_catalog as SC  # noqa: E402


def needed_files(cat: dict | None = None, man: dict | None = None) -> list[dict]:
    """The orbit files of the 19 moons: name, link, bytes, md5, moons (catalogue order, then name)."""
    raw = SC.CATALOG_PATH.read_bytes()
    cat = cat or SC.loads(raw)
    man = man or M.checked(M.load(), cat, raw)
    by_file: dict[str, list[str]] = {}
    for b in cat["bodies"]:
        if b["body_id"] in SATELLITES:
            src = cat["sources"][b["orbit"]["source"]]
            by_file.setdefault(src["title"], []).append(b["body_id"])
    if sorted(by_file) != sorted(SATELLITE_FILES):  # the adapter's own list of the five files
        raise RuntimeError(f"catalogue files {sorted(by_file)} differ from the adapter's {sorted(SATELLITE_FILES)}")
    out = []
    for name in sorted(by_file):
        f = man["files"][name]
        out.append({"file": name, "url": f["url"], "bytes": f["bytes"], "md5": f["md5"], "moons": by_file[name]})
    return out


def check_folder(folder: Path, files: list[dict]) -> list[dict]:
    rows = []
    for f in files:
        p = folder / f["file"]
        if not p.is_file():
            state = "missing"
        elif p.stat().st_size != f["bytes"]:
            state = "wrong_size"
        else:
            h = hashlib.md5()  # noqa: S324 - NAIF publishes MD5; compared, not used for security
            with p.open("rb") as fh:
                for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
                    h.update(chunk)
            state = "ok" if h.hexdigest() == f["md5"] else "wrong_md5"
        rows.append({"file": f["file"], "state": state, "moons": f["moons"]})
    return rows


STATE_KO = {"ok": "정상(크기·MD5 일치)", "missing": "없음", "wrong_size": "크기가 다름(받다 끊겼거나 다른 파일)",
            "wrong_md5": "MD5가 다름(손상되었거나 다른 파일)"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", type=Path, default=None)
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    files = needed_files()
    total = sum(f["bytes"] for f in files)
    print(f"위성 19개에 필요한 공식 NAIF 파일 {len(files)}개(합계 {total:,}바이트). 게임은 내려받지도 포함하지도 않습니다.")
    for f in files:
        print(f"  {f['file']}  {f['bytes']:,}바이트  MD5 {f['md5']}  ({len(f['moons'])}개 위성)\n    {f['url']}")
    print("받은 파일을 한 폴더에 그대로 두고(이름·내용 변경 금지) EARTHTOSPACE_SKY_SATELLITE_DIR로 지정,")
    print("DE440 파일 4개 폴더는 EARTHTOSPACE_SKY_KERNEL_DIR, 스위치는 EARTHTOSPACE_SKY_SATELLITES=1(기본 꺼짐).")
    folder = a.dir or (Path(os.environ[ENV_DIR]) if os.environ.get(ENV_DIR, "").strip() else None)
    result = {"files": files, "checked": None}
    code = 1
    if folder is None:
        print("폴더를 지정하지 않아 파일 검사는 하지 않았습니다(--dir 또는 EARTHTOSPACE_SKY_SATELLITE_DIR).")
    elif not folder.is_dir():
        print("지정한 폴더가 없습니다.")
        result["checked"] = "no_folder"
    else:
        rows = check_folder(folder, files)
        result["checked"] = rows
        for r in rows:
            print(f"  {r['file']}: {STATE_KO[r['state']]} -> {', '.join(r['moons'])}")
        ok = sum(r["state"] == "ok" for r in rows)
        print(f"정상 {ok}/{len(rows)}. 정상이 아닌 파일의 위성만 그리지 않고, 나머지는 그대로 표시됩니다.")
        code = 0 if ok == len(rows) else 1
    if a.json:
        a.json.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
