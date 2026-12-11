#!/bin/bash
# Sequential (quiet machine): timing x3 reps per case, then cprofile x1 and alloc x1 per case.
cd "$(dirname "$0")/../../.."  # repository root (run from the branch checkout)
P=.venv/Scripts/python.exe
O=OUT/runs
export PYTHONIOENCODING=utf-8 EARTHTOSPACE_SIM_THREADS=4
# compile warm-up so the first case's rep 0 does not pay the cache fill (first_week_ms is still recorded per run)
"$P" -I tools/b2_perf01/profile_run.py --case codex-500-1 --mode timing --weeks 7 --rep 99 --out OUT/warm >/dev/null 2>&1
"$P" -I tools/b2_perf01/profile_run.py --case m4-600-40 --mode timing --weeks 7 --rep 99 --out OUT/warm >/dev/null 2>&1
"$P" -I tools/b2_perf01/profile_run.py --case 1836 --mode timing --weeks 7 --rep 99 --out OUT/warm >/dev/null 2>&1
for rep in 0 1 2; do
  for c in 1836 codex-500-1 codex-1000-1 m4-600-40; do
    "$P" -I tools/b2_perf01/profile_run.py --case $c --mode timing --rep $rep --out $O 2>&1 | tail -1
  done
done
for c in 1836 codex-500-1 codex-1000-1 m4-600-40; do
  "$P" -I tools/b2_perf01/profile_run.py --case $c --mode cprofile --rep 0 --out $O 2>&1 | tail -1
  "$P" -I tools/b2_perf01/profile_run.py --case $c --mode alloc --rep 0 --weeks 25 --out $O 2>&1 | tail -1
done
echo ALLDONE
