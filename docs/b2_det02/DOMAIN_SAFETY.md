# 정의역 안전성 (DOMAIN_SAFETY) — B2-U03

## 실제 입력 계약
| 항목 | 값 | 근거 |
|---|---|---|
| 입력 단위 | 주(정수) `week - window_offset`, 주기 `synodic_weeks`(정수) → 라디안 `2π·d/syn` | `market.compute_phase_penalty`, `escrow._phase_penalty_escrow`와 같은 식 |
| 자료형 | `edge_window_offset`, `edge_synodic_weeks`는 int16. 로드 뒤 바뀌지 않음(쓰는 코드 없음) | `state.py`, grep |
| 주기 0·1·음수 | 벌점 0 (기존과 같음, 커널에 들어가지 않음) | `test_phase_contract_dispatch_bits` (syn -3..400) |
| 실제 주기 | m1 [67] / 2035 [4,60,67,72,112] / 1957 [4,67,112] / 1836 없음 | 시나리오 데이터 |
| 안전 거리 | `|week-off| ≤ 524287` (π·524287 = 1,647,096.18 < MEDIUM_LIMIT) | `B_COS_SAFE_WEEK_DISTANCE` |
| 캠페인 길이 | int16 위상이면 0~491,519주(약 9,400년)가 모든 연결에서 정의역 안 | `test_phase_domain_errors_boundary` |
| 모드·새 천체 | 주기는 int16이라 범위가 정해져 있다. 어떤 int16 값이든 위 거리 계약을 따르며, 2 이상이면 같은 경계가 적용된다 | 같은 테스트 (-32768 / 32767 위상) |

## 처리 방식 (선택지 A: 정의역 밖 거부)
- B_cos 게임은 매주 틱 맨 앞에서 `check_phase_domain`을 실행한다. 정의역 밖이면 `NumericDomainError`를 낸다.
  - 메시지: "이번 주 진행을 시작하지 않았습니다(상태 변경 없음)"
  - 배열, RNG, 화물 번호, 돈 집계, 주차가 그대로인 것을 테스트로 확인했다.
- 같은 검사를 실행하는 곳: 시나리오 로드, 저장 로드(`validate_loaded_state`), 규약 변환.
- 커널 안의 마지막 방어선: `det_cos`가 NaN을 돌려주면 `ValueError`를 낸다. NaN이 경제 계산으로 퍼지지 않는다.
- 플랫폼 cos로 대신 계산하는 일, 해시 반올림, 경제 수치 보정은 없다.
- A0 게임은 이 검사를 하지 않는다. 기존 동작 그대로다.

## 시험
| 분류 | 시험 | 결과 |
|---|---|---|
| 정상 값 | 골든 벡터 88,512개: Numba와 Python 결과가 비트 단위로 같음 | 통과 |
| 경계 바로 안 | `nextafter(MEDIUM_LIMIT, 0)`, 부호 반대쪽 | 유한하고 \|c\|≤1, 두 구현이 같음 |
| 경계와 바깥 | ±MEDIUM_LIMIT, 1e7, -1e300 | NaN (플랫폼 cos 아님) |
| ±0 | 0.0, -0.0 | 1.0 |
| NaN, ±Inf | det_cos 입력 | NaN |
| 주차 경계 | d와 -d는 정상, d+1과 -(d+1)은 주기 2인 연결 2개만 오류, 주기 3은 안 | 통과 |
| 아주 먼 주차 | 2^30주로 틱을 시도 | 거부, 상태 변경 없음 |
| 긴 캠페인 | 24조건 × 1000주 B_cos: 모든 주 유한, 원장 일치, smoke/규약 실패 0 | `REGRESSION_MATRIX.csv` E |
| 손상 저장 | 정의역 밖 주차인 B_cos 저장 (`v7_out_of_domain`) | 거부 |
| 무작위 주기 | 3,000개 (week, offset, syn∈[-3,400)) 조합: 시장·에스크로·Python 세 경로의 비트가 같음 | 통과 |

## 한계
- UI의 다음 창 계산은 앞으로 몇 주까지 살펴보므로, 9,400년 경계 직전에는 표시용 계산이 오류를 낼 수 있다. 게임에서는 도달할 수 없다.
- Linux에서의 비트 일치는 이 환경에서 확인하지 못했다(미검증). Codex에 요청한다.
