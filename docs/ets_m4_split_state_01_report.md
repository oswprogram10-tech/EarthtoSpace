# ETS-M4-SPLIT-STATE-01 보고서 — 상위 지리 주 아래 여러 국가 분할 주 공존 (격리 후보)

- 기준(base): 지도 후보 `claude/ets-p0-map-pilot-01` @ `8593d109dde38116e6e95624872edc01d4d7656d` (= main `915bbc4` + 비활성 파일럿)
- 후보 브랜치: `claude/ets-m4-split-state-01` (로컬 전용). 원격 푸시·PR·main 병합·배포 없음.
- 후보 SHA: 이 문서를 담은 커밋. 인계 번들 `ets_m4_split_state_01.bundle`
- 구현: xingchi(OpenCode) 장애가 계속되어 Claude Code가 직접 작성했다. 독립 검수와 테스트 도구는 Codex 몫이다.

## 1. 기존 모델 재사용 (새 엔진·등록부 없음)
기획서(마스터 9.x "주 + 프로빈스 2계층 및 분할 주")와 `docs/m4_1_plan.md` 3절의 모델이 이미 코드에 있다.

| 개념 | 이미 있던 것 | 이번에 한 일 |
|---|---|---|
| 상위 지리 주(StateRegion) | 지도 `states` 600개 → `SimState.state_codes`, `province_state_idx`(정적, 편집 불가) | 스냅샷에 읽기 전용으로 노출 |
| 국가별 실제 플레이 주(분할 주) | RegionNode: `province_region_id` + `region_owner_country_id` + `region_uid` | 그대로 읽기만 |
| 시대별 귀속·통제·주장 | ETS-P0 파일럿 레이어(`game/geo/era_map_pilot.py`) | 같은 로더 확장(새 등록부 없음) |

상위 지리 주 ID(지도 주 코드)와 국가별 플레이 주·프로빈스 소속은 따로 남는다. 새 모듈 `game/geo/state_regions.py`는 둘을 읽어 비교만 한다. 상태 변경, ID 발급, 등록은 하지 않는다.

## 2. 무엇이 바뀌었나
| 파일 | 내용 |
|---|---|
| `game/core/snapshot.py` | `province_state_idx`, `state_codes` 읽기 전용 필드 2개 추가. 저장·해시·SimState는 그대로 |
| `game/geo/era_map_pilot.py` | 값 추가: `DISPUTED`(주장국 2개 이상), `COUNTRY`(근거 출처 + `shape_matches_boundary: true` + 포함 정치체 1개일 때만). `fixture` 상태는 합성 지도·합성 출처에서만 허용. 실레이어에 합성 출처, 합성 레이어에 실지도는 거부. `inspect_layer`는 중복 기록과 플레이 주 불일치를 문제 목록으로 돌려준다. `load_map_pilot`은 그대로 엄격하게 거부한다 |
| `game/geo/state_regions.py` (새) | 상위 지리 주 하나의 구성을 보여 준다: 국가별 분할 주, 플레이 주 없는 프로빈스, 프로빈스별 판정(아래 7종), 문제 목록. 조회 명령 `python -m game.geo.state_regions` 포함 |
| `game/ui/split_state_candidate.py` (새) | 환경 변수 `ETS_SPLIT_STATE_CANDIDATE=1`일 때만 켜지는 스위치 |
| `game/ui/panels/region_inspector.py` | 후보가 켜졌을 때만 개요 탭에 "상위 지리 주" 글 표시. 꺼져 있으면 숨김 |
| `game/ui/main_window.py` | 후보가 켜졌을 때만 레이어를 읽어 넘긴다. 합성 시나리오에서는 지구본이 합성 지도를 쓴다 |
| `game/ui/country_select.py` | 후보가 켜졌을 때만 합성 표본 시나리오를 목록에 추가 |
| `tools/ets_m4_split_state_01_fixture.py`, `data/candidates/ets_m4_split_state_01/` | 합성 fixture 생성기와 결과물(지도·시나리오·레이어). 다시 생성하면 바이트가 같다 |
| `tests/test_ets_m4_split_state_01.py` (새, 11건), `tests/test_ets_p0_map_pilot_01.py` | 자체 시험. 기존 파일럿 시험 1건의 기대를 좁혔다(7절) |

프로빈스 판정 7종:
- `CONFIRMED`: 확인된 연결
- `SCENARIO_ONLY`: 시나리오 배정만 있고 근거는 미확인
- `MIXED_NEEDS_SPLIT`: 다국 혼합 도형. 추후 선별 분할 후보
- `UNKNOWN`: 귀속 미상
- `DISPUTED`: 분쟁
- `UNASSIGNED`: 미배정(자료 없음). 무주지가 아니다
- `CONFLICT`: 충돌. 레이어의 귀속과 실제 플레이 주 소유국이 다르다

## 3. 결과는 세 갈래로 나뉜다
### 3.1 확인된 실제 연결 (라인란트·팔츠 실자료): **0건**
조회 결과:
- DEU_BAYERN = 프로이센 '라인 주'(826·827) + 플레이 주 없음(819·820·828)
- DEU_NIEDERSACHSEN = 프로이센 '베스트팔렌·니더라인'(818) + 플레이 주 없음 5

표본의 기존 도형은 모두 여러 정치체가 섞여 있거나(826·827), 귀속 근거가 없다(818·820). 그래서 `CONFIRMED`는 하나도 없다. 두 국가 공존을 입증하는 실자료도 없다.

### 3.2 합성 예시 (구조 실행): `data/candidates/ets_m4_split_state_01/`
- **ST_0_W, 두 국가 공존**: C000 분할 주(1·2)와 C001 분할 주(3)가 같은 상위 주에 있다. 4는 플레이 주 없이 분쟁(C000·C001).
- **ST_1_W, 단일 국가**: C000 한 주 안에 9 확인 / 10 혼합(분할 후보) / 11 충돌(레이어는 C001, 소유국은 C000) / 12 시나리오만.
- **ST_0_E, 데이터 문제 표시**: 5가 중복 기록(첫 기록만 사용), 6이 플레이 주 불일치. 엄격 로더는 같은 파일을 거부한다.
- **ST_2_W, 결측**: 4개 프로빈스 모두 미배정(자료 없음).

모든 출처는 SYNTHETIC이며 역사적 의미가 없다. 경제는 2035 템플릿을 썼다(`tools/bench_scale.make_scenario`).

### 3.3 분할 필요 후보 (도형 하나에 여러 국가 실제 영토)
| UID | 이름 | 포함 정치체 | 현재 시나리오 | 처리 |
|---|---|---|---|---|
| 826 | Rheinland-Pfalz | 프로이센 라인주, 바이에른 라인 지구, 라인헤센, 비르켄펠트, 마이젠하임 | 전체가 PRU '라인 주'(근사) | 한 나라에 넣지 않음. 혼합·분할 후보로 기록 |
| 827 | Saarland | 프로이센 라인주, 바이에른 라인 지구 | 전체가 PRU '라인 주'(근사) | 같음 |

참고 사항:
- 818(프로이센 라인주·베스트팔렌 포함, 다른 정치체 미검토)과 820(베츨라어 월경지)은 근거 부족으로 `UNKNOWN`이다. 혼합인지 확정하지 않았다.
- **참고 발견(라인란트 밖)**: 실제 1836에서 IND_SOUTH_2에 영국과 프랑스(프랑스령 인도) 플레이 주가 공존한다. 시나리오 배정만 있고 근거는 미확인이며, 이번 범위 밖이라 그대로 두었다.

## 4. 바꾸지 않은 것
- 기본 시나리오(1836·1957·2035)·지도 자산·파일럿 데이터 파일은 diff 0이다.
- 공식 경계·소유권·플레이 주, 시장·POP·재고·저장 형식, PR #4 자국 주 편집도 그대로다.
- 새 UID·좌표·도형은 만들지 않았다. A안 17개 도형도 신설하지 않았다.
- 환경 변수가 없으면 화면과 시나리오 목록이 전과 같다.

## 5. 어떻게 확인했나 (Linux, offscreen)
- 빠른 테스트 전체 `-m "not slow"`: **875 통과, 3 건너뜀, 0 실패**. 기준은 864였고, 새 시험 11건이 늘었다.
- `tools/reference_hashes.py --check` 7회: base `8593d10`과 **완전히 같다**(OK 1, CANDIDATE 3, MISMATCH 3). MISMATCH 3건은 base에도 있는 기존 Linux 차이다.
- 1836, 52주, 시드 42, AI 켬: base와 후보의 상태 해시가 같다(`8583612f…`, 돈 950,847,352.80).
- 사용자 진입 경로(offscreen): 국가 선택 창 → 합성 표본 선택 → 메인 창 → 거점 선택. 인스펙터에 "여러 국가 분할 주 공존", "[분쟁]", "[충돌]"이 나온다. 환경 변수가 없으면 목록에 후보가 없다.
- 3주 진행 → 저장 → 불러오기 뒤에도 상위 주 구성이 같다.

## 6. 재현
```bash
# 번들에서 후보 꺼내기 (base 8593d10이 있는 저장소에서)
git fetch ets_m4_split_state_01.bundle claude/ets-m4-split-state-01:claude/ets-m4-split-state-01
git worktree add ../wt-split claude/ets-m4-split-state-01 && cd ../wt-split
python -m pytest -q tests/test_ets_m4_split_state_01.py tests/test_ets_p0_map_pilot_01.py
python -m pytest -q -m "not slow"
python -m game.geo.state_regions --scenario data/candidates/ets_m4_split_state_01/scenario.json --layer data/candidates/ets_m4_split_state_01/layer.json --multi --state ST_0_W --state ST_1_W --state ST_0_E --state ST_2_W
python -m game.geo.state_regions --scenario data/scenario_1836.json --layer data/history/1836/map_pilot/ets_p0_map_pilot_01.json --uid 826 --uid 818 --multi
python tools/ets_m4_split_state_01_fixture.py   # fixture 재생성(바이트 동일해야 함)
ETS_SPLIT_STATE_CANDIDATE=1 python build/m2_app.py   # 화면: 시나리오 목록 마지막 "후보 ETS-M4-SPLIT-STATE-01" 또는 1836 → 거점 개요 탭
python tools/reference_hashes.py --check
```

## 7. 기대값을 바꾼 시험
- `tests/test_ets_p0_map_pilot_01.py::test_pilot_is_not_wired_into_the_game`
  - **이전**: game/ui 어디에도 `era_map_pilot`이 없어야 했다.
  - **지금**: 환경 변수로 막힌 후보 스위치 `game/ui/split_state_candidate.py` 한 파일만 예외로 둔다. 나머지 game/core·ui·ai·economy·build는 그대로 금지다.
  - 기본값이 꺼져 있다는 것은 `test_candidate_is_off_by_default`로 확인한다.

## 8. 미지원·미검증
- **미지원(범위 밖)**: A안 도형 신설, 전 세계 개편, 새 UID, 공식 경계·소유권 변경, 레이어를 시뮬레이션에 적용하는 경로(`activation_verdict`는 항상 거부), 1957·2035 연결, 지구본 위 상위 주 색칠·강조.
- **미검증**: 실제 Windows 창과 GPU 지구본에서의 표시, 패키징, 1,000주 장기 실행. 외부 사료 원문(파일럿 MD06), IND_SOUTH_2 영국·프랑스 경계 근거도 확인하지 않았다.
- **CI**: CI는 명시 목록만 돌므로 새 시험은 CI에 들어가 있지 않다. ci.yml은 바꾸지 않았다(Codex 판단).
- **성능**: 인스펙터 후보 표시는 거점을 그릴 때마다 스냅샷을 읽는다(후보에서만). 성능은 재지 않았다.
