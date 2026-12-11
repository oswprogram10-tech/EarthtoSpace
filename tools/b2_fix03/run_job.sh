#!/bin/bash
# B2-FIX-03 regression job: matrix SC SEED ai|noai  (tools/verify_b2.py, 1000 weeks)
#                        or legacy SC SEED ai|noai (tools/b2_fix02/legacy_compare.py on this tree)
P=${E2S_SCRATCH:?set E2S_SCRATCH to a scratch folder}/fix03/reg
PY="D:/지도 게임/.venv/Scripts/python"
export PYTHONIOENCODING=utf-8 NUMBA_NUM_THREADS=2
mkdir -p "$P/matrix" "$P/legacy_now"
if [ "$1" = matrix ]; then
  sc=$2; seed=$3; ai=$4; flag=""; [ "$ai" = ai ] && flag="--all-ai"
  cd "D:/지도 게임" && "$PY" tools/verify_b2.py --scenario data/$sc.json --seed $seed $flag --json "$P/matrix/${sc}_${seed}_${ai}.json" > "$P/matrix/${sc}_${seed}_${ai}.log" 2>&1
  echo "matrix $sc $seed $ai rc=$?"
else
  sc=$2; seed=$3; ai=$4; flag=""; [ "$ai" = ai ] && flag="--ai"
  cd "D:/지도 게임" && "$PY" tools/b2_fix02/legacy_compare.py --repo "D:/지도 게임" --scenario data/$sc.json --seed $seed $flag --json "$P/legacy_now/${sc}_${seed}_${ai}.json" > "$P/legacy_now/${sc}_${seed}_${ai}.log" 2>&1
  echo "legacy $sc $seed $ai rc=$?"
fi
