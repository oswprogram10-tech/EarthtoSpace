# Codex 요청 — B2-PERF-02

    git fetch origin b2-perf-02 && git checkout <최종 SHA>
    .venv/bin/python -m pip install -e ".[dev]"
    .venv/bin/python -m pytest tests/test_b2_perf02_ai_cache.py tests/test_ai_m2.py -q        # 기대: 모두 통과
    # 결과 불변(기준 main 1fa78d3 대비): 작업 폴더 두 개를 만들고 같은 사례를 --warmup 0으로 실행
    git worktree add ../perf-base 1fa78d3 && git worktree add ../perf-cand <최종 SHA>
    for c in "2035 42" "2035 777" "1957 1000" "m1 42" "1836 42" "m4-600-40 42"; do set -- $c
      for v in base:../perf-base cand:../perf-cand; do
        .venv/bin/python -I tools/b2_perf02/bench.py --root ${v#*:} --variant ${v%%:*} --case $1 --seed $2 --warmup 0 --mode timing --out out/inv
      done; done
    .venv/bin/python -I tools/b2_perf02/invariance.py out/inv out/inv_out    # 'cand'를 base와 비교: 기대 모두 identical
    # (선택) 짝지은 측정: tools/b2_perf02/paired.py --out out/bench --variants base=../perf-base,cand=../perf-cand --reps 3
