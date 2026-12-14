"""ETS-POL-2.1A-STATIC-START: write or check the offline static politics bundle (A group r6 only).

    .venv\\Scripts\\python tools/politics_static_bundle.py --write OUT.etspol
    .venv\\Scripts\\python tools/politics_static_bundle.py --check IN.etspol
    .venv\\Scripts\\python tools/politics_static_bundle.py --verify-sources

--write          publish a verified .etspol outside saves/ and print the content SHA. Identical output is a no-op.
                 Use a new path for changed output. Outside Windows the filesystem must support hard links.
--check          read IN, validate it, and compare it with a fresh compile of the repository data.
--verify-sources only check data/politics/r2a_dplus/ against the approved r6 hashes.
--dir            release folder (default data/politics/r2a_dplus).

Exit codes: 0 ok, 1 contract or I/O error, 2 bundle differs from the repository data. Never touches game saves, the
engine or any official hash. Not a review or benchmark tool.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game.core  # noqa: E402,F401  (import order: core before politics)
from game.politics.ideology_registry import DPLUS_DIR  # noqa: E402
from game.politics.static_bundle import (  # noqa: E402
    StaticBundleError,
    compare_with_live,
    read_static_bundle,
    verify_r6_sources,
    write_static_bundle,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", type=Path)
    g.add_argument("--check", type=Path)
    g.add_argument("--verify-sources", action="store_true")
    ap.add_argument("--dir", type=Path, default=DPLUS_DIR)
    args = ap.parse_args(argv)
    try:
        if args.verify_sources:
            files = verify_r6_sources(args.dir)
            print(f"OK r6 sources: {len(files)} files match the approved SHA-256")
            return 0
        if args.write:
            sha = write_static_bundle(args.write, None if args.dir == DPLUS_DIR else _content(args.dir))
            print(f"OK wrote {args.write} content_sha256={sha}")
            return 0
        b = read_static_bundle(args.check)
        diff = compare_with_live(b, args.dir)
        ns = int((~b.dplus_valid).sum())
        zero = int((b.dplus_valid & (b.dplus_score == 0)).sum())
        print(f"bundle content_sha256={b.content_sha256} cells={b.dplus_valid.size} valid={int(b.dplus_valid.sum())} "
              f"valid_zero={zero} no_stance={ns}")
        if diff:
            print("DIFFERS from repository data: " + "; ".join(diff))
            return 2
        print("OK same as a fresh compile of the repository data")
        return 0
    except (StaticBundleError, OSError) as e:
        print(f"ERROR {e}")
        return 1


def _content(d: Path) -> dict:
    from game.politics.static_bundle import build_static_bundle
    return build_static_bundle(d)


if __name__ == "__main__":
    sys.exit(main())
