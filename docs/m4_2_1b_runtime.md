# M4-2.1B 정치 런타임 (실험, 기본 OFF)

설계 근거: v4.4 §8.3.23–8.3.31, §8.3.38. 코드: `game/politics/pol21.py`. 상수: `data/politics/politics_balance.json`(전부 설계 초기 실험값, `TODO(balance)`).

## 켜는 방법 (격리 실행 전용)
- 코드: `SimulationCore.load_scenario("data/scenario_1836.json", pol21=True, pol21_profile=None)`
- 헤드리스: `tools/run_headless.py --scenario data/scenario_1836.json --pol21 [--pol21-profile 합성.json]`
- 실제 게임 진입점: 환경 변수 `ETS_POL21_EXPERIMENT=1`(선택 `ETS_POL21_PROFILE=합성.json`)
- 인구 모델 2(1836)만 지원. 1957/2035/M1에서는 환경 변수를 무시하고(로그 경고), 코드로 `pol21=True`를 주면 오류.
- 끈 상태(기본): `SimState.pol21 == {}`. 계산·저장·해시 모두 없음 → 기존 플레이·저장·해시 그대로.

## 상태 (`SimState.pol21`, 한 블록으로 저장)
| 키 | 형태 | 뜻 |
|---|---|---|
| `region_uid` | int64[K] | 영구 지역 UID(오름차순). 지역 분할 시 다음 갱신에서 추가 |
| `share` | float64[K,13,37] | 지역×직업 버킷의 36이념+중립(37번째) 분포. 인구 0 버킷은 중립 1 센티널 |
| `available` | bool[C,36] | 확산 가능 이념. 발현 규칙이 서술형이라 **전부 False**(시험 프로필만 예외) |
| `leader` | int16[C,18] | IG 지도자 이념, 자료 없음 = −1 |
| `ig_power` | float64[C,18] | IG 정치력 = Σ N_b·m_bg·a_bg (m: 직업 주 IG 1.0, a = 1) |
| `ig_ideo` | float64[C,18,37] | IG 구성원 이념 분포(인구 가중, 합 1 또는 구성원 없음 0) |
| `pi` | float64[K,13] | 잠재 참여도 π_b |
| `last_week` | int | 마지막으로 반영한 주(같은 주 원장 재처리 금지) |
| `initial_source` | str | `unknown`(실제 1836) 또는 `test_profile:<sha>` |

저장: 비어 있지 않은 버킷의 0 아닌 float64 값만 희소 저장(손실 없음). 해시: 켠 상태에서만 포함. 켠 게임은 일반 형식 6이 아니라 별도 실험 저장 봉투(형식 2101)로만 쓴다(ETS-M421BC-FIX P0, `game/core/experiment_save.py`). 블록 판 2에는 `scenario_id`와 합성 기관 fixture가 들어간다.

## 주간 갱신 순서 (엔진 8단계 뒤, 기존 단계 순서는 그대로)
1. 이번 틱 인구 이동 원장(`movement_ledger`)의 시작 프레임으로 버킷 인구 N 계산
2. 원장 항목을 기록 순서대로 반영: 이동 `s_dst'=(N_dst s_dst + n s_src)/(N_dst+n)`, 출생은 버킷 분포 승계(빈 버킷은 지역 가중평균, 없으면 중립), 사망은 비례 제거, HOLD는 무변화
3. 결과 N이 실제 인구와 같은지 확인(불일치는 `POL21_LEDGER_MISMATCH` 이벤트, 숨기지 않음)
4. 동결 입력(문해율·급진 비율·장바구니 미충족·지역 불안) → π, λ, 효용 U
5. `region_uid % 4 == week % 4` 버킷만 `s'=s+λ(T−s)`(중첩 로짓 목표)
6. 18 IG 집계

원장은 켠 상태에서만 각 항목에 버킷 키(`region_uid*16+직업`)를 기록 시점 기준으로 남긴다(`src_key`/`dst_key`, `start_key`). 지역 전체 이동(REGION_MOVE)은 원래 지역을 출발 버킷으로 기록.

## 구현/추정/미구현 구분 (UI·스냅숏 `input_status`와 동일)
- 구현: B(직업 친화도), 원장 기반 질량 이동, 4주 분산 EMA, 중첩 로짓, IG 집계, 희소 저장
- 추정: E의 생활비 항(x = 1 − 장바구니 충족률), 위기 c(지역 불안만), IG 가입(주 IG만)
- 미구현(0): E 기타 항, 정부 책임 G, P(M/D/R), O(조직), F(노출), 참여도 o, 이념 발현 규칙
- 미상: 1836 초기 역사 이념 분포, IG 지도자 이념, IG 활동도 a
- 잠금: 위기 c의 실업률 항(1836 실업 자료 미상, `data/history/1836/pop_v2.json`)

## C(2.1C)가 쓰는 인터페이스
- `pol21.view(state)` / `StateSnapshot.pol21`: `ig_share`, `ig_ideo`, `leader`, `ideology_ids`, `ig_ids`
- IG 법안 태도 = 구성원 분포 `ig_ideo`(중립 제외)와 지도자(있으면 0.35)의 R4 ΔS 유효 평균
- 실제 1836처럼 전부 중립이면 IG 입장이 없음(포괄도 0) → 이해집단 지지 판정 불가(`UNDETERMINED`). (ETS-M421BC-FIX: 처음 적었던 "정족수 미달"은 정정. IG 지지는 표결·정족수가 아니며 최종 승인과 분리됨, `docs/m4_2_1c_bills.md`)
