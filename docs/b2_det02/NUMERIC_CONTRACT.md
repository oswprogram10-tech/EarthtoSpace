# 수치 규약 (NUMERIC_CONTRACT) — B2-DET-02 제품 적용 후보

상태: **후보**. 새 게임의 기본값이 아니고, 공식 해시도 아니며, main에 병합되지 않았다. 최종 필드 이름과 버전 번호는 독립 검수와 사용자 승인 뒤에 정한다(설계 11.8.7 B2-U02).

## 1. 무엇이 바뀌나
두 규약에서 다른 것은 **궤도 위상 벌점** 하나뿐이다.

    phase_penalty = 0.5 * (1 - cos(2*pi*(week - window_offset) / synodic_weeks))

| 규약 | 번호 | cos | 성격 |
|---|---|---|---|
| `LEGACY_A0` | 0 | 플랫폼 cos(NumPy·LLVM `llvm.cos` → C 런타임 libm) | 지금 제품과 같다. 운영체제나 수학 라이브러리에 따라 마지막 비트가 다를 수 있다(B203-HASH01). 이 차이는 A0에 그대로 남는다 |
| `DETERMINISTIC_B_COS` | 1 | `game.core.detmath.det_cos` | IEEE-754 binary64 덧셈·뺄셈·곱셈, 반올림 기법 한 번, 비교만 정해진 순서로 쓴다. 라이브러리를 호출하지 않는다 |

- 각도 계산식 `2*pi*(week-off)/syn`은 두 규약이 비트 단위로 같다.
- sin(발사 위도 배율), exp, log, pow, sqrt 등 다른 계산은 두 규약에서 같은 코드다.
- 지리·렌더러의 삼각함수는 주간 틱 밖이라 범위에서 뺐다(`CALLSITE_AUDIT.csv`).

## 2. det_cos 커널
- **알고리즘:** FreeBSD msun `e_rem_pio2.c`의 "medium" Cody-Waite 범위 축소와 `k_cos.c` / `k_sin.c` 다항식을 쓴다.
  - 범위 축소는 최대 3회이고, pi/2를 33+33+33+53비트로 나눈다.
  - 작은 |x|에서도 항상 medium 경로를 쓴다. 그래서 FreeBSD cos 자체와는 마지막 비트가 다를 수 있다.
  - 오차는 1 ulp 미만이다. 정확 반올림은 아니다.
- **상수 19개:** INVPIO2, PIO2_1·1T·2·2T·3·3T, C1~C6, S1~S6.
  - FreeBSD 소스의 16진 워드와 비트 단위로 대조했다.
  - 테스트 `test_constants_match_freebsd_hex`가 이를 확인한다.
  - `TOINT = 1.5*2^52`는 FreeBSD `rnint`(가장 가까운 짝수로 반올림)와 같다.
- **정의역:** 유한하고 `|x| < MEDIUM_LIMIT = 2^20*pi/2`(약 1.647e6)인 값이다.
  - 정의역 밖이나 NaN, ±Inf를 넣으면 NaN을 돌려준다.
  - 호출자는 그 전에 거부해야 하며(4절), 플랫폼 cos로 대신하는 일은 없다.
- **컴파일:** 모든 함수를 `@njit(fastmath=False)`로 컴파일한다. 실제 LLVM IR과 기계어로 확인한 결과는 다음과 같다(`ir/ir_check.json`).
  - libm 호출 0개, `llvm.cos/sin` 0개.
  - `llvm.fma/fmuladd` 0개, `vfmadd` 계열 0개, fast-math 플래그 0개.
  - 실제 숙주 커널(시장 stage4, 에스크로 stage1)에 인라인된 경로도 FMA와 fast-math 플래그가 0개다.
  - 대조군(같은 다항식을 fastmath=True로 컴파일)에서는 플래그 18~19개와 FMA 7~8개를 찾아냈다. 검출기가 제대로 작동한다는 뜻이다.
- **라이선스:** Sun fdlibm 고지문을 `detmath.py` 머리에 그대로 실었다.
- **골든 벡터:** 88,512개(DET-01 `values.npz`, x의 sha256 `fad933ca…`)에서 Numba 결과와 순수 Python `det_cos_py` 결과가 비트 단위로 같다(결과 sha256 `50447c2a…`).

## 3. 상태·저장 메타데이터
- `SimState.numeric_contract: int`
  - 기본값 0(LEGACY_A0).
  - SoA 배열이 아니라 스칼라라서 snapshot이나 independence 경로에는 영향이 없다.
- `SimState.numeric_contract_history: list[{from, to, week, utc}]`: 명시적 변환을 할 때만 한 줄 붙는다.
- **해시:** 규약이 0이 아닐 때만 `compute_state_hash`에 `b"numeric_contract" + int32` 태그를 덧붙인다.
  - 그래서 A0 해시는 기존과 비트 단위로 같다.
  - `include_numeric_contract=False`를 주면 배열만으로 만든 해시가 나와 DET-01 실험값과 비교할 수 있다.
- **저장:**
  - A0는 형식 6으로 저장하며, 기존 파일과 바이트 단위로 같다(규약 키 없음).
  - B_cos는 형식 7로 저장하고, 머리에 `__numeric_contract__`(이름 문자열)와 `__numeric_contract_history__`를 둔다.
  - 기존 읽기 도구(main)는 형식 7을 "더 새로운 게임 버전의 저장 파일"로 거부한다.
  - `SAVE_FORMAT_VERSION`은 6 그대로이고, `MAX_READABLE_SAVE_FORMAT`만 7이다.

| 입력 | 처리 |
|---|---|
| 규약 필드가 없는 저장(형식 ≤6), 시나리오 로드 | LEGACY_A0 |
| 형식 ≤6인데 규약 키가 있음 | 손상으로 거부 |
| 형식 7, 알려진 이름 | 그 규약 |
| 형식 7, 모르는 이름이나 숫자, bool, 타입 오류 | 거부(A0나 B_cos로 바꾸지 않는다) |
| 형식 7, 이력 형식 오류(키 불일치, from=to, week<0, 마지막 to≠규약) | 거부 |
| A0인데 이력이 있음 | 저장 시 거부 |

- 이 메타데이터는 저장 형식 번호, 시뮬레이션 규칙 버전, 기능 준비, 게임 속 해금과 다른 개념이다.
- 설계 8.3.47~48 APP-15 / UD-09(미래 법률 규칙 버전)를 미리 정하지 않는다.

## 4. 정의역 계약 (B2-U03)
- 연결의 `edge_synodic_weeks`와 `edge_window_offset`은 int16이고, 로드 뒤에는 바뀌지 않는다.
- 실제 시나리오의 주기:
  - m1: [67]
  - 2035: [4, 60, 67, 72, 112]
  - 1957: [4, 67, 112]
  - 1836: syn>1인 연결 없음
- 주기가 2 이상이고 `|week-off| ≤ 524287`이면 정의역 안이다. int16 위상이라면 0~491,519주(약 9,400년)의 모든 주가 안전하다.
- **B_cos 게임의 처리:**
  - 시나리오 로드 때, 매주 틱을 시작하기 전(`step_week_with_metrics` 맨 앞), 저장 로드 검증 때, 변환 때 `check_phase_domain`을 실행한다.
  - 정의역 밖이면 "이번 주 진행을 시작하지 않았습니다(상태 변경 없음)" 오류를 낸다. 상태는 바뀌지 않는다.
  - 커널 안에 NaN이 들어오면 막는 마지막 방어선(ValueError)도 있다.
- **A0 게임:** 정의역 검사를 하지 않는다(기존 동작 그대로).
- **UI 창 계산:** `compute_next_window_weeks`는 다음 주들까지 살펴보므로, 9,400년 경계 바로 앞에서는 표시 계산이 오류를 낼 수 있다. 실제 게임에서는 도달할 수 없는 범위이며, 알려진 한계로 기록한다.
