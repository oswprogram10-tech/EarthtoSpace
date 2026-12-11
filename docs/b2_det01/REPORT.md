# B2-DET-01 보고서 — 교차환경 결정론 설계 (격리 실험)

- 기준: main `1fa78d3`. 수치 재현 기준은 `519e4e4`(Codex 감사와 같은 원시 캡처 기준). 작업 브랜치 `b2-det-01`. main에 병합하지 않음.
- 성격: **실험과 설계 검토**. 제품 코드, 공식·후보 기준 해시, 저장 형식, 기획서는 바꾸지 않았다. 후보 커널은 `experiments/b2_det01/`에만 있다. 게임에 연결해 본 것은 실험 실행기 프로세스 안에서만이다(모듈 전역을 그 프로세스에서만 바꾸고, 빈 Numba 캐시를 따로 씀).
- B2-VALIDATION-01, B2-PERF-01-PROFILE과는 별개 결과다. 하나의 통합 PASS로 묶지 않는다.
- B203-HASH01 해결 상태는 **여전히 OPEN**이다. 이 실험은 해결 후보를 비교했을 뿐이다. Windows와 Linux를 둘 다 직접 확인하지 못했으므로 교차환경 해결을 선언하지 않는다.

## 1. 무엇을 했나

| 요구 | 결과물 |
|---|---|
| 4.2 수치 호출 목록 | `NUMERIC_CALLSITE_INVENTORY.csv`(148행) — AST 자동 수집(`tools/b2_det01/numeric_inventory.py`) + 손 검토(분류·기준값 비교) |
| 4.3 대안 비교 | `DETERMINISM_OPTIONS.md` (A~E) |
| 4.4 실측·시제품 | 실제 호출 횟수(`evidence/trig_calls.json`), 시제품 `experiments/b2_det01/detmath.py`(B 결정론 cos/sin, D 위상 표, E 정수 CORDIC), 고정밀 비교 `compare_kernels.py` |
| 4.5 환경 | 이 PC에서 ISA·FMA·스레드·최적화 단계·Python 경로 비교(`evidence/kernels/bits_*.json`, `evidence/asm/`). Linux는 미검증 |
| 4.6 게임 영향 | `game_impact.py`·`compare_runs.py`, 400주·1,000주, 저장·이어 하기(4절) |
| 4.7 권고 | `DETERMINISM_OPTIONS.md` 4절, `USER_DECISIONS_REQUIRED.md` |

## 2. 수치 호출 목록 요약 (4.2)

- 상태에 영향을 주는 플랫폼 수학 호출은 위상 cos 두 함수(4단계 시장, 1단계 에스크로)와 위도 sin 두 함수(4단계 시장, 미션·AI)뿐이다. 나머지 libm 호출은 렌더링(31곳), UI(3곳), 오프라인 시나리오 생성(21곳)이다.
- 제품 커널에 `fastmath=True`는 없다. `prange` 반복 안의 스칼라 누적은 AST로 찾은 범위에서 없다. 난수는 SplitMix64 정수 연산이고, 임무 판정도 정수 나눗셈 한 번이다.
- 위험 목록과 실제 수정 범위를 나눴다. **실제 수정 범위 후보는 위상 cos뿐이다.** 위도 sin은 관찰된 차이가 없는 인접 경로로 따로 표시했다. 확인되지 않은 연산을 결함으로 부르지 않았다.
- 실제 호출량(4주 평균): 2035 AI 켬 기준으로 위상 cos가 주당 4단계 257회, 1단계 23회, 위도 sin(커널)이 61회다. 1957 AI 켬은 위상 cos 176회, 9회, 위도 sin 80회다. M1은 위상 cos 0.5회다. 1836은 주기가 2 이상인 간선이 없어 0회다.
- 실제 입력: 주기 4·60·67·72·112주, 오프셋 0~20. 주 0~5,200(100년)의 각도 범위는 약 −1.75 ~ +8,168 rad다.

## 3. 시제품 커널과 측정 (4.4, 4.5)

### 3.1 후보

- **B `det_cos`/`det_sin`**: FreeBSD msun(Sun fdlibm 고지 유지 조건)의 범위 축소(π/2를 33+33+33+53비트로 나눈 3단 Cody-Waite)와 다항식을 Numba로 옮겼다. 덧셈·곱셈·비교, 정수 반올림 트릭, 지수 비트 읽기(LLVM bitcast)만 쓴다. 정의역은 유한값이면서 |x| < 2^20·π/2 ≈ 1.6×10^6이고, 밖이면 NaN을 낸다.
- **D 위상 표**: 정확한 유리수 각도 2πk/주기의 위상을 Decimal로 계산한 뒤 한 번만 반올림한다.
- **E 정수 CORDIC**: 각도를 한 바퀴의 정수 분수로 둔다. int64 40단, 표는 Decimal로 만든다.

처음 시제품은 지수를 구할 때 `numba_frexp`(C 런타임)를 불렀다. 이를 비트 읽기로 바꾼 뒤 LLVM IR에 남은 호출은 `llvm.fabs`(정확한 연산)와 Python 연결 코드뿐이다. 바꾸기 전후 정확도 표는 완전히 같았다.

### 3.2 정확도 (고정밀 기준값 대비)

- 기준값 계산: 입력 binary64를 그대로 Decimal로 옮기고, 115자리 π로 범위를 축소한 뒤 45자리 Taylor 급수로 계산했다. 반올림 경계에서 1e-6 ULP 안쪽이면 90자리로 다시 계산했는데, 해당 사례는 0건이었다.
- 입력 88,512개(정의역 안 88,506개):
  - 두 반례와 그 이웃 ±8 ULP
  - 실제 시나리오 각도 24,742개
  - k·π/4 부근 범위 축소 경계 3,690개
  - 0 근처와 비정규수, 정의역 끝, 특수값
  - 시드 고정 무작위 60,000개(±2π, ±10^4, 로그 균등 10^-12~1.6×10^6)
- 모든 binary64 입력에 대한 증명이 아니다. 위 입력에서의 비교다.

| 커널 | 참값과 같음 | 1 ULP | 2 ULP 이상 |
|---|---|---|---|
| A Windows UCRT (Numba `np.cos`, Python `math.cos`, NumPy ufunc 모두 같음) | 86,200 (97.39%) | 2,306 | 0 |
| B `det_cos` (Numba, Python 같음) | 86,213 (97.41%) | 2,293 | 0 |

- B와 Windows가 서로 다른 입력: 1,183개.
- 두 반례:

| 각도 | 참값 | Linux glibc 2.41 (Codex 실측) | Windows UCRT | B |
|---|---|---|---|---|
| `0x1.c9f971ff84fccp+2` (2035 edge16) | `…625p-1` | `…625p-1` | `…626p-1` | `…626p-1` |
| `0x1.00b68725dcf13p+3` (1957 edge11) | `-…355p-3` | `-…354p-3` | `-…355p-3` | `-…355p-3` |

- 위도 sin(실제 위도 185개, float32를 double로 넓힌 값): Windows는 10개, B는 7개가 1 ULP 틀리고, 2 ULP 이상은 둘 다 0개다. 4자리 반올림(미션 승수) 결과는 Windows와 B가 같다. 반올림 경계까지 가장 가까운 거리는 0.006×10^-4다.
- 특수값: NaN, ±Inf는 모두 NaN이다. 정의역 밖(1.65×10^6, 10^7, 10^300)에서 B는 NaN을 내고 Windows는 값을 낸다. 이 차이는 의도한 설계다(호출 측이 막아야 함).

### 3.3 비트 재현 (이 PC 안)

88,512개 출력의 SHA-256(`bits_*.json`)을 비교했다.

| 조건 | B `det_cos` | B `prange` 병렬 | Windows cos | fastmath=True(음성 대조) |
|---|---|---|---|---|
| native znver3, 스레드 12/4/1 | `50447c2a…` | `50447c2a…` | `13b7a8cd…` | `8e283ec4…` (80,858개 다름) |
| `NUMBA_CPU_NAME=generic` (SSE2 기계어 확인) | 같음 | 같음 | 같음 | 다름 |
| x86-64, SSE3~AVX2·FMA 끔 | 같음 | 같음 | 같음 | 다름 |
| znver3, FMA·AVX 끔 | 같음 | 같음 | 같음 | 다름 |
| `NUMBA_OPT=0` | 같음 | 같음 | 같음 | B와 같음(최적화가 꺼져 축약이 안 일어남) |

- CPU 설정을 바꾸면 기계어가 실제로 달라졌다. native에는 VEX 명령 132개가 있었고, generic과 x86-64에는 VEX 명령 0개, SSE 명령 135개가 있었다.
- B의 IR에는 `contract`/`fast` 플래그가 없고, 어셈블리에 FMA 명령도 0개다. fastmath를 켜면 FMA 명령이 30개 생기고, 정수 반올림 트릭이 지워져 cos(0x1.c9f…p+2)가 1.0이 된다. **`fastmath=False`는 이 후보의 필수 조건이다.**
- **Linux·macOS·ARM·Intel CPU에서는 돌려 보지 않았다(NOT_TESTED).** B는 IEEE-754 기본 연산만 쓰므로 같은 결과가 나올 것으로 예상한다. 하지만 예상일 뿐 측정이 아니다.

### 3.4 위상값과 창 열림 판정

실제 간선 7종(오프셋, 주기) × 주 0~5,200, 모두 36,407쌍을 비교했다.

| 비교 | 비트가 같은 쌍 |
|---|---|
| B = Windows | 36,185 (99.4%) |
| 올바른 반올림 cos로 계산한 현 공식 = Windows | 35,905 (98.6%) |
| D 위상 표 = Windows | 6,288 (17.3%) |
| E CORDIC = Windows | 8 |

- 창 열림 판정(위상 ≥ 0.35)이 정확한 유리수 위상과 달라진 경우: 다섯 방법 모두 0건이다. 0.35에 가장 가까운 정확한 위상은 0.0045 떨어져 있다(주기 60, k=12).
- 정확한 유리수 위상 대비 최대 오차: 현 공식(A, B, 올바른 반올림 모두) 3.75e-13, D 5.3e-17, E 4.6e-12.
- B와 Windows가 다른 222쌍 중 가장 이른 것은 주 74(오프셋 4, 주기 60)다. 하지만 그 주에 그 간선이 상태에 쓰이지 않으면 게임 결과는 같다(4절).

### 3.5 속도

단일 스레드, 컴파일 후, 7회 중앙값(`perf.json`). 같은 PC에서 다른 작업이 함께 돌고 있었을 수 있다.

| | cos 한 번 | 위상 한 번 |
|---|---|---|
| A Windows | 11.4 ns | 17.4 ns |
| B | 15.6 ns | 21.9 ns |
| D 표 | – | 7.3 ns |
| E CORDIC | – | 58.9 ns |

주당 호출 약 300회를 곱하면, B로 바꿨을 때 틱이 늘어나는 양은 약 1~2 µs로 추정된다. 이는 10 ms 목표의 0.02%다. 실제 틱 시간 비교는 4절에 있다.

## 4. 게임 영향 (4.6)

### 4.1 방법

- `experiments/b2_det01/game_impact.py`가 실험 프로세스 안에서 모듈 전역(`market.compute_phase_penalty`, `escrow._phase_penalty_escrow`, `orders._phase_penalty_numba`, 그리고 B_cossin은 위도 승수 3곳)을 후보로 바꾼다. 그다음 `tools/run_headless.run_headless`를 그대로 돌린다(AI 루프·헤드리스 검사 포함).
- 매주 상태 해시, 배열별 요약 해시, 돈 합계, AI 명령 요약, 틱 시간을 기록한다. 실행마다 빈 Numba 캐시를 새로 쓴다.
- 실행기 신뢰성 확인:
  - 원본(A0) 결과가 공식·후보 기준 해시와 같다. M1 120주 `6d866c1541f8`(공식), 2035 s42 AI 켬 400주 `2a175310145f`, 2035 s777 AI 끔 400주 `50439d53a1f5`, 1957 s1000 AI 켬 400주 `5d3ea3d7a333`(후보 기준).
  - 양성 대조(위상을 항상 0.25로)는 1주차부터 달라졌다. 바꿔 끼운 함수가 실제 커널에 닿는다는 뜻이다.
- 변형:
  - B_cos: 위상 cos만 B로 바꿈.
  - B_cossin: 위상 cos와 위도 sin을 모두 B로 바꿈.
  - D_table: 위상 표 사용.

### 4.2 결과 (원본 A0 대비, 이 Windows PC)

| 조건 | 변형 | 최종 해시 | 처음 달라진 주 | 해시가 다른 주 수 | 처음 달라진 배열 | AI 명령이 다른 주 | 헤드리스 검사 |
|---|---|---|---|---|---|---|---|
| 2035 s42 AI 켬 400주 | B_cos | **같음** `2a175310145f` | 335 | 38 | escrow_amount_money | 0 | 통과 |
| | B_cossin | 다름 | 1 | 400 | 국고·순수지·escrow·운송비 | 0 | 통과 |
| | D_table | 다름 | 7 | 394 | escrow·운송비 | 0 | 통과 |
| 2035 s777 AI 끔 400주 | B_cos | **같음** `50439d53a1f5` | 278 | 72 | escrow_amount_money | 0 | 통과 |
| | B_cossin | 다름 | 1 | 400 | 국고 등 | 0 | 통과 |
| | D_table | 다름 | 25 | 376 | escrow·운송비 | 0 | 통과 |
| 2035 s42 AI 끔 400주 (FIX-04 반례 조건) | B_cos | **같음** `9239f99c28a0` | 278 | 72 | escrow_amount_money | 0 | 통과 |
| | B_cossin | 다름 | 1 | 400 | 국고 등 | 0 | 통과 |
| | D_table | 다름 | 25 | 376 | escrow·운송비 | 0 | 통과 |
| 1957 s1000 AI 켬 400주 | B_cos | **다름** `405a75d1faf4` | 335 | 66 | escrow·운송비 | 0 | 통과 |
| | B_cossin | 다름 | 1 | 400 | 국고 등 | 0 | 통과 |
| | D_table | 다름 | 28 | 373 | escrow | 0 | 통과 |
| 1957 s777 AI 끔 400주 | B_cos | **같음** `783dabfb5895`, 400주 내내 차이 없음 | – | 0 | – | – | 통과 |
| | B_cossin | 다름 | 1 | 400 | 국고 등 | 0 | 통과 |
| | D_table | 다름 | 12 | 389 | escrow | 0 | 통과 |
| 2035 s1000 AI 켬 1,000주 | B_cos | **같음** `82df1271ac4d` | 278 | 174 | escrow_amount_money | 0 | 통과 |
| | B_cossin | 다름 | 1 | 1,000 | 국고 등(나중에 건물 현금·매출까지 번짐) | 0 | 통과 |

결과 해석:

- **B_cos(추천안)는 이 PC의 현재 결과와 거의 같다.**
  - 6개 조건 중 5개는 최종 해시가 원본과 같았다.
  - 중간에 달라진 주가 있어도 바뀐 배열은 운송비(`route_transport_cost`)와 운송 중 화물 금액(`escrow_amount_money`)뿐이었다. 국고, 건물 현금, 인구 같은 다른 상태로는 번지지 않았다. 1 ULP 차이가 화물 정산 때 더 큰 잔액에 더해지면서 반올림으로 흡수되고, 상태가 다시 같아졌다.
  - 1957 s1000은 400주째에도 한 슬롯이 남아 최종 해시가 달랐다. 최종 상태 값을 직접 비교하니(`final_value_diff_1957_1000_on_B_cos.json`), 달라진 값은 에스크로 금액 1개였다. 차이는 1.4e-14(상대 1.2e-16, 1 ULP)이고, 나머지 모든 배열은 비트까지 같았다.
  - 최종 해시만 보면 이런 중간 차이를 놓친다. 그래서 주별 해시로 비교했다.
- **B_cossin은 1주차부터 달라진다.** 위도 승수의 1 ULP 차이(대기 있는 발사 지역)가 4단계 추가 운송비에 바로 들어가기 때문이다. 이후 국고, 순수지, 건물 현금·매출로 번진다. 경제 지표의 상대 차이는 작지만(돈 합계 차이 최대 1.4e-15), 해시 기준선은 전부 바뀐다.
- **D_table은 7~28주 사이에 달라지고**, 이후 대부분의 주에서 해시가 다르다. 새 수치 규약이므로 예상된 결과다.
- **AI 명령은 모든 변형·조건에서 원본과 같았다**(명령 목록 요약 해시를 주별로 비교). 창 열림 판정이 뒤집히지 않았으므로, 차이는 비용의 마지막 비트에 머물렀다.
- **돈 보존**: 모든 변형에서 헤드리스 검사(돈이 생기지 않음, AI 끔이면 돈 불변, 식민지 생존 등)가 통과했다. AI 끔 실행의 돈 합계 변동은 원본과 같은 크기(최대 3.9e-15, 부동소수점 합산 반올림 수준)였다. 우주 인구 최종값(2035)은 모든 변형에서 원본과 같았다.

### 4.3 저장·이어 하기

같은 변형으로 200주에 저장 → 불러오기 → 400주까지 이어 한 결과와, 끊지 않고 400주를 돈 결과를 비교했다.

| 변형 | 조건 | 연속 실행 | 저장 후 이어 하기 | 같음 |
|---|---|---|---|---|
| B_cos | 2035 s42 AI 켬 | `2a175310145f` | `2a175310145f` | 예 |
| D_table | 2035 s42 AI 켬 | `13794e446400` | `13794e446400` | 예 |
| B_cossin | 1957 s1000 AI 켬 | `8b9c347db6bc` | `8b9c347db6bc` | 예 |

- 저장 파일에는 어떤 수학 커널로 계산했는지 표시가 없다. 그래서 다른 커널로 만든 저장도 그대로 열린다. 열린 뒤에는 지금 실행 중인 커널로 계산한다.
- B_cos는 원본과 278주 이전에는 상태가 같으므로, 그 이전에 원본으로 저장한 파일을 B로 이어 하면 B 연속 실행과 같은 결과가 나와야 한다. 이는 위 결과에서 나온 추론이고, 교차 저장 실행은 따로 돌리지 않았다.

### 4.4 성능

- 장기 실행의 틱 중앙값은 원본과 변형 사이에서 ±10% 안에서 오르내렸다(예: 2035 s42 AI 켬 4.80 → 4.79 ms, 1957 s1000 AI 켬 2.69 → 2.51 ms). 실행 3개를 동시에 돌린 측정이라 잡음이 크다. 이 숫자로 B가 빠르거나 느리다고 말할 수 없다.
- 3.5절 미세 측정(호출당 +4 ns, 주당 약 300회)으로 보면, B의 틱 비용 증가는 약 1~2 µs로 추정된다. 조용한 기계에서 같은 실행을 비교하는 일은 하지 않았다. 필요하면 B2-PERF와 같은 방식으로 따로 잰다.

### 4.5 첫 분기 원인 확인

- B와 Windows의 위상값이 다른 (주, 오프셋, 주기) 222쌍 중 실제 상태를 처음 바꾼 것은 다음과 같다.
  - 2035: 주 277~279 부근의 (12, 112) 또는 (0, 67) 간선.
  - 1957·2035 AI 켬: 주 333~334의 (12, 112) 간선.
- 첫 분기 주(278, 335)는 이 표의 주와 맞아떨어진다. 그보다 이른 차이(주 74, 85, 227)는 그 주에 해당 간선이 운송비 계산에 쓰이지 않아 상태가 바뀌지 않았다.

## 5. 남은 문제와 미검증

- Linux, macOS, ARM, Intel, GPU: **미검증**. Linux 값은 Codex가 잰 두 반례뿐이다.
- 외부 라이브러리 후보 C: 내려받지 않았으므로 **미검증**.
- 후보 B의 상수(π/2 분할, 다항식 계수)는 이번 실험을 위해 옮겨 적은 값이다. 검증은 정확도 비교(88,506개, 최대 1 ULP)로만 했다. 채택 전에 FreeBSD 원본(`e_rem_pio2.c`, `k_cos.c`, `k_sin.c`)과 한 자리씩 대조해야 한다. 원본은 이번에 내려받지 않았다.
- 모든 binary64 입력에 대한 정확도 증명은 하지 않았다.
- 실험 실행기는 모듈 전역을 바꾸는 방식이다. 제품에 실제로 넣을 때는 커널 파일을 정식으로 바꾸고 다시 시험해야 한다.
- B203-HASH01 해결은 OPEN 그대로다. 공식 해시도 그대로다.

## 6. 파일 위치

| 경로 | 내용 |
|---|---|
| `docs/b2_det01/NUMERIC_CALLSITE_INVENTORY.csv` | 수치 호출 목록(분류 0~4, 위험 종류, 손 검토 메모) |
| `docs/b2_det01/DETERMINISM_OPTIONS.md` | 대안 A~E 비교와 권고 순위 |
| `docs/b2_det01/USER_DECISIONS_REQUIRED.md` | 사용자 결정 사항 |
| `docs/b2_det01/ENVIRONMENT.json` | 측정 환경, 돌린 조건과 돌리지 않은 조건 |
| `docs/b2_det01/evidence/trig_calls.json` | 실제 cos/sin 호출 횟수와 입력 |
| `docs/b2_det01/evidence/kernels/` | `accuracy.json`(ULP 표, 반례, 특수값, 불일치 목록), `phase.json`(위상 36,407쌍), `bits_*.json`(조건별 출력 SHA), `perf.json`, `asm.json` |
| `docs/b2_det01/evidence/asm/` | B·fastmath 대조·플랫폼 cos의 LLVM IR과 어셈블리(native, generic, x86-64 SSE2) |
| `docs/b2_det01/evidence/runs/` | 장기 실행 주별 기록(해시·돈·틱·AI 요약), `ALL_COMPARISONS.json`, 저장·이어 하기, 1957 최종 값 비교 |
| `experiments/b2_det01/` | `detmath.py`(후보 커널), `compare_kernels.py`, `measure_trig_calls.py`, `game_impact.py`, `compare_runs.py` |
| `tools/b2_det01/numeric_inventory.py` | 목록 생성 도구 |
| (ZIP만) `values.npz` | 88,512개 골든 입력, 기준값, 커널별 출력. Linux 재현에 쓴다 |

`docs/HANDOFF.md`는 이 실험 브랜치에서 고치지 않았다(세 브랜치가 같은 파일을 고쳐 충돌하지 않게 하려는 것). 채택이 결정되면 그 작업에서 갱신한다.

## 7. 재현 명령 (PowerShell, 이 브랜치 폴더에서)

```
.venv\Scripts\python -I tools/b2_det01/numeric_inventory.py --out NUMERIC_CALLSITE_INVENTORY.csv
.venv\Scripts\python experiments/b2_det01/measure_trig_calls.py --weeks 4 --out trig_calls.json
.venv\Scripts\python experiments/b2_det01/compare_kernels.py values --out OUT
.venv\Scripts\python experiments/b2_det01/compare_kernels.py phase --out OUT
.venv\Scripts\python experiments/b2_det01/compare_kernels.py bits --out OUT --label native
.venv\Scripts\python experiments/b2_det01/compare_kernels.py perf --out OUT
.venv\Scripts\python experiments/b2_det01/compare_kernels.py asm --out OUT
.venv\Scripts\python experiments/b2_det01/game_impact.py run --variant B_cos --scenario data/scenario_2035.json --weeks 400 --seed 42 --all-ai --out B.json
.venv\Scripts\python experiments/b2_det01/game_impact.py resume --variant B_cos --scenario data/scenario_2035.json --weeks 400 --seed 42 --all-ai --save-week 200 --out R.json
.venv\Scripts\python -I experiments/b2_det01/compare_runs.py --a0 A0.json --variant B.json --out CMP.json
```
ISA 조건은 `NUMBA_CPU_NAME`, `NUMBA_CPU_FEATURES`, `NUMBA_NUM_THREADS`, `NUMBA_OPT` 환경 변수로 바꾼다(`ENVIRONMENT.json`).

## 8. 이 브랜치의 시험

빠른 테스트 `pytest -m "not slow"`: **686개 통과, 1개 건너뜀**(GPU 지구본 표시, 화면 없는 환경), 330초(`evidence/pytest_fast.log`). 첫 커밋 `9784ed4`의 메시지에는 723개라고 잘못 적었다. 723개는 B2-VALIDATION-01 브랜치의 수치이고, 그 브랜치에만 있는 새 시험 37개를 빼면 686개다.
