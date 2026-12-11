# Codex 요청 — B2-DET-02 Linux 재현과 독립 검수

목적: 제품 경로 B_cos가 Linux(x86-64)에서 Windows와 같은 비트를 내는지 확인한다. A0의 교차 OS 차이(B203-HASH01)는 그대로 남는 것이 정상이다. 공식 해시는 바꾸지 않는다.

## 준비
    git fetch origin b2-det-02 && git checkout <최종 SHA>   # SHA는 보고서 표 참조
    python -m venv .venv && .venv/bin/python -m pip install -e ".[dev]"

## 1. 단위 테스트(골든 벡터 88,512개, 상수, 정의역, 저장, 변환)
    .venv/bin/python -m pytest tests/test_b2_det02_numeric_contract.py -q
    # 기대: 42 passed. test_golden_vectors_numba_and_python_bit_identical의 결과 sha256 50447c2a…

## 2. IR / 기계어 (Linux LLVM에서도 libm·FMA·fast-math 0인지)
    .venv/bin/python -I tools/b2_det02/ir_check.py --out out/ir
    # 기대 verdict: 모두 true (control_fma_seen은 CPU에 FMA가 없으면 false일 수 있음)

## 3. B_cos 주간 해시 (Windows 증거와 비교)
ZIP의 `evidence/weekly/full_bcos/<조건>/weekly.csv`와 `evidence/weekly/bcos24/<조건>/weekly.csv`(Windows)를 함께 받는다.

    for c in "2035 42 400 --all-ai" "2035 42 400" "2035 777 400" "2035 1000 1000 --all-ai" "1957 1000 400 --all-ai" "1957 777 400"; do
      set -- $c
      .venv/bin/python -I tools/b2_det02/evidence_collect.py run --numeric-contract DETERMINISTIC_B_COS --light \
        --scenario data/scenario_$1.json --seed $2 --weeks $3 $4 --out out/linux_bcos/s$1_$2_$3_${4:+on}
    done
    # 비교: 각 weekly.csv의 state_hash_untagged / state_hash 열이 Windows 파일과 모든 주에서 같은지
    # (기대: 같음. 다르면 첫 차이 주와 그 주의 component_sha256 행을 함께 보고)

## 4. A0 회귀(같은 Linux에서 main vs DET-02)
    git worktree add ../main-ref 1fa78d3
    .venv/bin/python -I tools/b2_det02/run_matrix.py --out out/m --main-root ../main-ref --groups a0reg_main,a0reg_det02 --jobs 4
    .venv/bin/python -I tools/b2_det02/compare.py --matrix out/m --ev01 /nonexistent --out out/cmp   # A 행만 의미 있음
    # 기대: A 24/24 identical (Linux A0끼리)

## 5. 저장·변환
    .venv/bin/python -I tools/b2_det02/save_evidence.py --main-root ../main-ref --out out/saves
    # 기대: a0_bytes_identical, a0_cross_readable, 50/50 x3, old_reader_refuses_bcos, conversion_ok 모두 true

## 6. 기존 해시 의미
    .venv/bin/python tools/reference_hashes.py --check
    # Linux의 A0 값은 Windows와 다를 수 있다(B203-HASH01). main을 같은 Linux에서 돌린 결과와 같기만 하면 된다.

## 보고할 것
- 환경(Python/NumPy/Numba/llvmlite/CPU/glibc), 위 1~6의 결과, B_cos가 Windows와 다르다면 첫 차이 주와 구성요소.
