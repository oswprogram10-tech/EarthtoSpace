#!/bin/bash
# one job: matrix SC SEED ai|noai   or   legacy base|now SC SEED ai|noai
P=C:/Users/oswtv/AppData/Local/Temp/claude/s/715645188881/scratchpad/fix02/s7
PY="D:/지도 게임/.venv/Scripts/python"
export PYTHONIOENCODING=utf-8 NUMBA_NUM_THREADS=3
if [ "$1" = matrix ]; then
  sc=$2; seed=$3; ai=$4; flag=""; [ "$ai" = ai ] && flag="--all-ai"
  cd "D:/지도 게임" && "$PY" tools/verify_b2.py --scenario data/$sc.json --seed $seed $flag --json "$P/matrix/${sc}_${seed}_${ai}.json" > "$P/matrix/${sc}_${seed}_${ai}.log" 2>&1
  echo "matrix $sc $seed $ai rc=$?"
else
  side=$2; sc=$3; seed=$4; ai=$5; flag=""; [ "$ai" = ai ] && flag="--ai"
  repo="D:/지도 게임"; [ "$side" = base ] && repo="D:/e2s-fix02-legacy"
  cd "$repo" && "$PY" "D:/지도 게임/tools/b2_fix02/legacy_compare.py" --repo "$repo" --scenario data/$sc.json --seed $seed $flag --json "$P/legacy_$side/${sc}_${seed}_${ai}.json" > "$P/legacy_$side/${sc}_${seed}_${ai}.log" 2>&1
  echo "legacy $side $sc $seed $ai rc=$?"
fi
