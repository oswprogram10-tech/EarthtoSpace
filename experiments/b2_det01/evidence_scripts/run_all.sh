#!/bin/bash
# B2-DET-01-EVIDENCE-01: the 17 runs of the supplement (Windows: Git Bash; Linux: bash). Run from the repository root
# of branch b2-det-01. OUT is created; every run uses its own fresh NUMBA_CACHE_DIR (evidence_collect.py).
#   bash experiments/b2_det01/evidence_scripts/run_all.sh OUT [python]
set -u
OUT=${1:?output folder}; P=${2:-python}
mkdir -p "$OUT"
job() {  # mode variant scenario weeks seed aiflag tag npzweeks
  local ai=$6; [ "$ai" = "-" ] && ai=""
  local O="$OUT/$1_$7_$2"
  PYTHONIOENCODING=utf-8 "$P" -I experiments/b2_det01/evidence_collect.py "$1" --variant "$2" --scenario "$3" --weeks "$4" \
      --seed "$5" $ai --npz-weeks "$8" --out "$O" > "$O.log" 2>&1
  echo "done $1 $7 $2 rc=$?"
}
for V in B_cos A0; do
  job run $V data/scenario_2035.json 1000 1000 --all-ai s2035_1000_on_1000 0,277,278,339,340,659,660,687,688,776,777,860,861,1000
  job run $V data/scenario_2035.json 400 42 --all-ai s2035_42_on_400 0,334,335,372,373,400
  job run $V data/scenario_2035.json 400 42 - s2035_42_off_400 0,277,278,349,350,400
  job run $V data/scenario_2035.json 400 777 - s2035_777_off_400 0,277,278,349,350,400
  job run $V data/scenario_1957.json 400 1000 --all-ai s1957_1000_on_400 0,334,335,400
done
job run B_cos data/scenario_1957.json 400 777 - s1957_777_off_400 0,400
for spec in "data/scenario_2035.json 1000 1000 --all-ai s2035_1000_on_1000" "data/scenario_2035.json 400 42 --all-ai s2035_42_on_400" \
            "data/scenario_2035.json 400 42 - s2035_42_off_400" "data/scenario_2035.json 400 777 - s2035_777_off_400" \
            "data/scenario_1957.json 400 1000 --all-ai s1957_1000_on_400" "data/scenario_1957.json 400 777 - s1957_777_off_400"; do
  set -- $spec; job plain B_cos "$1" "$2" "$3" "$4" "$5" ""
done
