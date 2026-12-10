#!/bin/bash
# B2-FIX-02 same-machine performance: before (67f5d27 worktree) vs after (main), alternating, 2 rounds.
SP="C:/Users/oswtv/AppData/Local/Temp/claude/s/715645188881/scratchpad/fix02/s7/perf"
PY="D:/지도 게임/.venv/Scripts/python"
export PYTHONIOENCODING=utf-8
run() { tag=$1; dir=$2; shift 2
  (cd "$dir" && "$PY" tools/bench_scale.py "$@" --out "$SP/$tag.json" > "$SP/$tag.log" 2>&1); echo "$tag rc=$?"; }
for rep in 1 2; do
 for side in before after; do
  dir="D:/e2s-fix02-base"; [ $side = after ] && dir="D:/지도 게임"
  run ${side}_codex_r$rep "$dir" --family codex --regions 100 500 1000
  run ${side}_codex_v2_r$rep "$dir" --family codex --regions 100 500 1000 --pop-model 2
  run ${side}_m4_r$rep "$dir" --family m4 --regions 450 600 --countries 40 --ai
  run ${side}_m4_v2_r$rep "$dir" --family m4 --regions 450 600 --countries 40 --ai --pop-model 2
  for sc in scenario_1836 scenario_2035 scenario_1957; do
    run ${side}_${sc}_r$rep "$dir" --scenario data/$sc.json --ai --weeks 205
  done
 done
done
