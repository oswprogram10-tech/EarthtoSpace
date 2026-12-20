"""ETS-M5B-R1-LEGACY-PAYROLL-R2: convert one R1 Shackleton settlement save, on purpose, into a new file.

Only a file whose exact bytes are a controlled R1 reproduction (game.space.settlement_r1_convert.R1_ALLOWLIST, made on
R1 e06a61d) is accepted; anything else (an R2..R6 save, a converted file, a damaged or unknown file) is refused and
nothing is written. Without --apply it only shows what would change. The input is never written; DST must be a new
path in an existing folder.

    .venv\\Scripts\\python tools/m5b_r1_convert.py SRC.sav DST.sav            (preview: what would change)
    .venv\\Scripts\\python tools/m5b_r1_convert.py SRC.sav DST.sav --apply    (write DST.sav)

Exit codes: 0 done (or preview), 2 refused.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import game.core.engine  # noqa: E402,F401
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.space.settlement import PROF_KO  # noqa: E402
from game.space.settlement_r1_convert import ConvertRefused, convert  # noqa: E402


def settlement_context():
    core = SimulationCore.load_scenario(str(ROOT / "data" / "scenario_2035.json"), seed=1000, m5b_settlement=True)
    core.set_player_country(0)
    return context_of(core)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="R1 섀클턴 정착 시험 저장의 떠난 사람 일자리를 새 파일로 변환")
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--apply", action="store_true", help="실제로 새 파일을 씀(없으면 미리 보기만)")
    a = ap.parse_args(argv)
    try:
        rep = convert(a.src, a.dst, settlement_context(), apply=a.apply)
    except ConvertRefused as e:
        print(f"거부: {e} (아무 파일도 쓰지 않음)")
        return 2
    print(f"R1 출처 확인: {rep.entry['name']} (R1 {rep.entry['commit'][:7]}, sha256 {rep.source_sha256[:12]}…), 주 {rep.week}")
    for r in rep.rows:
        name = PROF_KO.get(int(r["profession"]), f"직업 {r['profession']}")
        print(f"  {name}: 떠난 사람 {r['left']}명, 남은 초과 일자리 {r['excess']}개 → 비울 일자리 {r['cut']}개")
    print(f"변경 {rep.changes}건 (섀클턴 건물의 직업별 고용만; 지급한 임금·국고·재고·인구·이주 기록은 그대로)")
    if rep.written:
        print(f"새 파일: {rep.written} (sha256 {rep.written_sha256}); 원본은 바꾸지 않음")
    else:
        print("미리 보기만 했습니다. 쓰려면 --apply")
    return 0


if __name__ == "__main__":
    sys.exit(main())
