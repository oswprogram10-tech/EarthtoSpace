"""M4-2.1A: verify, compile, store and re-read the official 2E static canon E2S-R2E-STATIC-01 (ABCD 5,652 cells).

    .venv\\Scripts\\python tools/politics_r2e_static.py --verify-zip
    .venv\\Scripts\\python tools/politics_r2e_static.py --write OUT.etspol
    .venv\\Scripts\\python tools/politics_r2e_static.py --check IN.etspol

--verify-zip  check the approved ZIP (bytes, member list, MANIFEST.json, five files: SHA-256 and length).
--write       compile the ZIP and publish a verified .etspol outside saves/ (never replaces a different file).
--check       read IN in this process, validate it, and compare every row and the rebuilt LONG / WIDE / registry
              bytes with the approved ZIP (full fidelity), and the A group with the approved r6 compile.
--zip         the approved ZIP (default .m421a-inputs/E2S-R2E-STATIC-01.zip; outside version control).

Exit codes: 0 ok, 1 contract or I/O error, 2 bundle differs from the approved ZIP. Static only: never touches game
saves, the engine, the AI or any official hash. The scores are static preferences, not axis scores or effects.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core  # noqa: E402,F401  (import order: core before politics)
from game.politics.r2e_static import (  # noqa: E402
    DEFAULT_ZIP_PATH,
    fidelity_differences,
    read_r2e_bundle,
    read_r2e_zip,
    write_r2e_bundle,
)
from game.politics.static_bundle import StaticBundleError  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", type=Path)
    g.add_argument("--check", type=Path)
    g.add_argument("--verify-zip", action="store_true")
    ap.add_argument("--zip", type=Path, default=DEFAULT_ZIP_PATH)
    args = ap.parse_args(argv)
    try:
        if args.verify_zip:
            m = read_r2e_zip(args.zip)
            print(f"OK approved 2E ZIP: {len(m)} members match the pinned SHA-256 and length")
            return 0
        if args.write:
            sha = write_r2e_bundle(args.write, zip_path=args.zip)
            print(f"OK wrote {args.write} content_sha256={sha}")
            return 0
        b = read_r2e_bundle(args.check)
        c, ab = b.counts, b.axis_basis
        print(f"bundle content_sha256={b.content_sha256} cells={c['cells']} categories={c['categories']} "
              f"options={c['options']} ideologies={c['ideologies']} no_stance={c['no_stance']} "
              f"valid_zero={c['valid_zero']} valid_half={c['valid_half']} a_r6_differences={b.a_r6['differences']}")
        print(f"axis_basis recorded={ab['recorded']} missing={ab['missing']} complete={ab['complete']} "
              f"(registry records; no axis_basis in the official ZIP)")
        diff = fidelity_differences(b, args.zip)
        if diff:
            print(f"DIFFERS from the approved ZIP ({len(diff)}): " + "; ".join(diff[:10]))
            return 2
        print("OK every row and the rebuilt LONG / WIDE / registry bytes equal the approved ZIP")
        return 0
    except (StaticBundleError, OSError) as e:
        print(f"ERROR {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
