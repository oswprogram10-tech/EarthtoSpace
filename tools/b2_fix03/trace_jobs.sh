#!/bin/bash
# B2-FIX-03 section 8: hash traces. Conditions on the isolated 519e4e4 worktree, plus controls.
T=${E2S_SCRATCH:?set E2S_SCRATCH to a scratch folder}/fix03/trace
PY="D:/지도 게임/.venv/Scripts/python"; TR="D:/지도 게임/tools/b2_fix03/hash_trace.py"
BASE=D:/e2s-fix03-trace; HEAD="D:/지도 게임"
export PYTHONIOENCODING=utf-8
job() { name=$1; shift; "$PY" "$TR" --out "$T/$name.jsonl" --label "$name" "$@" > "$T/$name.log" 2>&1; echo "$name rc=$?"; }
export -f job; export T PY TR
cat <<JOBS | xargs -P 4 -L 1 bash -c 'job "$@"' _
c1_2035_noai_s777_w120 --repo $BASE --scenario data/scenario_2035.json --seed 777 --weeks 120
c2_2035_noai_s777_w400 --repo $BASE --scenario data/scenario_2035.json --seed 777 --weeks 400
c3_2035_ai_s42_w400 --repo $BASE --scenario data/scenario_2035.json --seed 42 --weeks 400 --ai
c4_1957_ai_s1000_w400 --repo $BASE --scenario data/scenario_1957.json --seed 1000 --weeks 400 --ai
k1_m1_noai_s42_w120 --repo $BASE --scenario data/m1_scenario.json --seed 42 --weeks 120
k2_repeat_2035_noai_s777_w120 --repo $BASE --scenario data/scenario_2035.json --seed 777 --weeks 120
JOBS
# the main tree's path has a space, which xargs would split: run the HEAD controls directly
job k4_head_2035_noai_s777_w400 --repo "$HEAD" --scenario data/scenario_2035.json --seed 777 --weeks 400 &
job k5_head_2035_ai_s42_w400 --repo "$HEAD" --scenario data/scenario_2035.json --seed 42 --weeks 400 --ai &
job k6_head_1957_ai_s1000_w400 --repo "$HEAD" --scenario data/scenario_1957.json --seed 1000 --weeks 400 --ai &
wait
NUMBA_NUM_THREADS=1 job k3_threads1_2035_noai_s777_w120 --repo $BASE --scenario data/scenario_2035.json --seed 777 --weeks 120
