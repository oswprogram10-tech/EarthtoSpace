# Codex 요청 — B2-VALIDATION-02

    git fetch origin b2-validation-02 && git checkout <최종 SHA>
    python -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"
    .venv/bin/python -m pytest tests/test_b2_validation01_sol_inputs.py tests/test_b2_validation02_load_atomicity.py -q
    # 기대: 37 + 2 passed (load_atomicity는 PySide6 offscreen 필요: QT_QPA_PLATFORM=offscreen)
    git worktree add ../main-ref 1fa78d3
    .venv/bin/python -I tools/b2_validation02/save_invariance.py load ../main-ref out/main.json <Audit-03 evidence/*.sav> <Audit-04 fixtures/*.sav>
    .venv/bin/python -I tools/b2_validation02/save_invariance.py load . out/branch.json <같은 파일들>
    .venv/bin/python -I tools/b2_validation02/save_invariance.py compare out/main.json out/branch.json out/NORMAL_SAVE_INVARIANCE.csv
    # 기대: verdict_changed = boundary-infinite_sol, boundary-nan_sol, boundary-zero_sol 세 개뿐, 나머지 해시 모두 같음
    .venv/bin/python -m pytest -m "not slow" -q
    # 그리고 Audit-05 원문의 CLOSED 조건과 AUDIT05_CONDITION_TRACE.csv를 대조해 C10/C11 판정
