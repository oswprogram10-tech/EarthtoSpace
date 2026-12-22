# M5-D 상세 지도 세계 배치 확대 R1

- 브랜치 `m5d/world-detail-placement-r1`, 기준 main `6f5098c598bf4a41bd21c3d615c6f10996149698` (PR #35 병합 후)
- 상태: **기본 OFF 그대로**(`EARTHTOSPACE_DETAIL_MAP=1`일 때만). main 병합·RC·기본 ON·모델 업로드·배포 없음. PR #42는 이 작업 세션이 연 것이 아니라 저장소 계정에서 열려 있다.
- PR #35의 파일(`view.py`, `renderer.py`, `glcontext.py`, 그 시험과 도구)은 바꾸지 않았다.

## 0. R2 보완 (독립 Windows 검수 HOLD, P1 두 건)

검수 대상은 `8beed84`, 최신 main `aa336eed5cef8d515c37cc2ac2374ef006359ce7`(PR #37)을 일반 병합했다. 두 결함만 고쳤다.

| 결함 | 원인 | 수정 |
|---|---|---|
| 젠네 장면에서 `states_by_year`를 빼거나 null로 바꾸면 조선 기와집이 허용됨 | 표가 없으면 모두 “예전 pilot”으로 여기고 권한 검사를 건너뜀 | 예전 형식은 법성포·정선·안성 3곳만, **장면 이름·주·지역 번호가 정확히 같고 1836년일 때만** 허용. 그 밖의 누락·null·빈 표는 거부. 예전 목록(`summary.json`)에서도 이 3곳만 버튼에 나타남 |
| 1957·2035년 젠네와 뱅크스 반도가 1836년 주와 지역 번호를 돌려줌 | 장면 파일에 첫 연도 값 하나만 저장 | 장면과 목록에 연도별 지역 번호(`region_uid_by_year`)를 저장하고, 열 때 그해의 주와 번호를 돌려줌. 등록부(`state_uids`)와 다르면 거부 |

연도별 지역 번호(승인된 주 자료에서 읽은 값과 등록부가 같은지 시험한다):

| 지역 | 1836 | 1957 | 2035 |
|---|---|---|---|
| 젠네 부근 | 961868411 | 1391625810 | 2019800761 |
| 뱅크스 반도 | 531188116 | 675132325 | 1279310610 |
| 통영 부근 | 1240285317 | 장면 없음 | 장면 없음 |

**R1에서 만든 신규 3곳의 장면 파일은 연도별 번호가 없어 거부된다.** 5절의 `m5d_detail_world.py build`를 한 번 다시 실행해야 한다. 기존 pilot 3곳은 다시 만들 필요가 없다.

R2 확인 결과(Linux, 실제 Windows 아님):

- 수정 전 코드에서 두 결함을 재현했고, 수정 후 같은 확인에서 모두 해소됨.
- 신규 3곳을 다시 만든 결과는 추가된 번호 표를 빼면 R1과 내용이 같고 지형 배열도 같음. pilot 3곳의 장면은 바이트까지 같음.
- 한국 pilot 실제 창 화면 18장: 최신 main과 바이트까지 같음.
- 실제 게임 창: 1836 41/41, 1957 33/33, 2035 33/33. 고른 주, 화면 속 장면, 등록부의 번호가 같은지와 누락·null 거부를 새로 검사함.
- 규칙을 일부러 망가뜨린 10가지를 모두 잡음(두 결함을 되돌린 것 포함).
- GPU 실패 주입 검사: 합성 장면과 실제 장면 모두 3/3 통과. 만든 자원과 한 번씩 해제된 자원의 수가 같음(합성 644/644, 실제 30,492/30,492).
- 상세 지도 집중 시험: 새 시험 33개, 기존 화면 시험 19개, 그리기 실패 시험 11개 모두 통과.
- 전체 빠른 시험(`cf83243`, 시험 파일 171개를 3개씩 병렬 실행): 통과 2,618, 건너뜀 63, 실패 4. 실패한 4건은 주간 계산 10 ms 제한 3건과 응답 대기 1건으로, 따로 실행하면 모두 통과했다. 같은 커밋의 GitHub CI는 6개 작업 모두 성공.
- 그 뒤 main이 `8ba1a35ca2e3321f7a0bf821c50ad464af1c66e1`(PR #38)로 바뀌어 `docs/HANDOFF.md`가 충돌했다. 양쪽 기록을 모두 남겨 일반 병합했고, 겹치는 코드는 없었다. 병합한 코드에서 상세 지도 시험, 아르카디아 여객 시험 16개, 세 시대 창 검사를 다시 통과했다. 전체 빠른 시험은 병합 뒤 이 환경에서 다시 돌리지 않았고 CI로 확인한다.
- 합성 장면을 쓰는 기존 화면 시험은 장면 이름을 실제 pilot 이름으로도 저장하게 했다. 이름이 정확해야 열리기 때문이며, 기존 조건은 줄이지 않았다.
- 경제·저장·지도 경계 파일은 바꾸지 않았다.

## 0-1. R3 보완 (Windows 검수 신규 P1 한 건)

R2(`455bab0`, CI 6개 작업 모두 성공)의 두 수정은 Windows에서 통과했다. 새로 나온 결함 하나만 고쳤다. main은 `8ba1a35`에서 바뀌지 않았고 이미 병합되어 있다.

**결함:** 법성포·정선·안성 장면에 `region_uid_by_year`만 끼워 넣으면, `{"1836": 961868411}`은 조선 주 코드에 젠네 번호를 붙인 채 열렸고, `{}`와 null은 오류로 멈췄다. 예전 형식인지는 한 필드로 판단하고, 번호를 덮어쓸지는 다른 필드로 판단한 것이 원인이다.

**수정:**

- 예전 형식은 `states_by_year`와 `region_uid_by_year`가 **둘 다 아예 없을 때만** 인정한다. 값이 null이나 `{}`여도 있는 것으로 본다.
- 검수된 3곳에 두 필드 중 하나라도 있으면, 내용이 맞더라도 거부한다.
- 새 형식은 두 필드가 모두 있어야 하고, 주·연도·번호가 등록부와 정확히 맞아야 한다(R2와 같음).
- 거부는 지형과 모델을 읽기 전에 한다. 검사한 내용을 그대로 장면에 쓰고 파일을 다시 읽지 않으며, 지역 번호는 파일이 아니라 등록부 값을 쓴다.
- 거부되면 기존과 같은 한글 안내 화면이 나오고 지구본으로 돌아갈 수 있다.

**R2에서 만든 장면은 다시 만들 필요가 없다.** 모델·자료·지역·시대 범위도 바뀌지 않았다.

**확인 결과(클라우드 Linux, 실제 Windows 아님):**

| 확인한 것 | 결과 |
|---|---|
| 수정 전 재현 | pilot 장면에서 젠네 번호로 열림, `{}`는 KeyError, null은 TypeError |
| 위조 15가지 × pilot 3곳 | 모두 거부. 지형·모델 읽기 0, GPU 자원 0 |
| 실제 게임 창 | 1836 54/54(pilot 3곳의 정상 열기와 손상 9건 포함), 1957 33/33, 2035 33/33 |
| 6개 지역의 지역·연도 조합 10개 | 모두 그 연도의 정확한 주와 번호로 열림 |
| 한국 실제 창 화면 | main `8ba1a35`와 18장 모두 바이트까지 같음 |
| GPU 실패 주입 | 합성·실제 장면 모두 3/3, 만든 수와 해제한 수 같음(644/644, 30,492/30,492) |
| 모델 kit와 재생성 | 33개·막힘 0. 신규 3곳의 장면과 목록이 R2와 바이트까지 같음 |
| 규칙을 일부러 망가뜨린 6가지 | 모두 잡힘(R2 상태로 되돌린 것 포함) |
| 상세 지도 시험 | 배치 시험 50개, 화면 시험 20개 통과 |

경제·저장 코드는 바꾸지 않았고, 상세 지도는 기본 OFF 그대로다. 전체 빠른 시험과 최종 커밋의 CI 결과는 PR #42 작업 보고에 적는다.

1~2절의 수치는 R1 당시 기록이다.

## 1. 무엇이 바뀌었나

1. **자산 등록부** `assets/manifest/detail_map_assets.json`: 승인 모델 33개(주거 4, 자연물 29)가 어느 연도·주·기후에서 쓰일 수 있는지와 그 근거, 아직 없는 파일의 이름을 한곳에 적었다. 모델 파일은 들어 있지 않다.
2. **선택 규칙** `game/renderer/detail_map/selection.py`: 1836·1957·2035마다 정확한 주 코드로만 고른다. 이웃 주, 비슷한 기후, 같은 주의 다른 시대로 넓히지 않는다. 없으면 고르지 않고 이유를 남긴다.
3. **지역 3곳 추가** (`tools/m5d_detail_world.py`, `tools/m5d_detail/regions_world.json`)
4. **화면 연결** (`main_window.py`, `scene.py`, `detail_map/__init__.py` 최소 변경): 1836 고정 조건을 시대별 조회로 바꿨고, 장면을 열기 직전에 등록부와 다시 대조한다.

### 시대별로 보이는 것

| 지역 | 1836 | 1957 | 2035 | 내용 |
|---|---|---|---|---|
| 기존 pilot 3곳(법성포·정선·안성) | 있음 | 없음 | 없음 | 변경 없음 |
| 경상도 남해안 포구(통영 북동 해안) | 있음 | 없음 | 없음 | 승인 초가·기와 15채, 길 25(현관길 포함), 논밭 140, 자연물 4,637 |
| 젠네 부근 니제르강 내륙 삼각주 | 있음 | 있음 | 있음 | 지형과 건조 초원 식생 3,426. **집·길·밭·강 없음** |
| 뱅크스 반도 남동 해안 | 있음 | 있음 | 있음 | 지형·바다와 온대 식생 4,423. **집·길·밭·물길 없음** |

- 집이 놓이는 지역은 기존 pilot의 규칙을 그대로 쓴다(현관이 길에 연결, 건설 자리 평지화, 논밭은 지면 표현).
- 승인 주거 모델은 1836년 남해안 시안뿐이다. 그래서 **1957·2035년에는 어떤 집도 놓지 않는다**. 조선 밖의 주거도 놓지 않는다.
- 통영 창은 옛 도심에서 약 4 km 떨어진 해안이다. 도심에는 통제영이 있었는데 승인 모델이 없어, 마을만 그리면 사실과 다르게 보이기 때문이다. 실제 1836년 마을의 복원이 아니다.
- 자연 장면은 “사람이 살지 않았다”는 뜻이 아니라, 승인된 모델과 근거가 없다는 뜻이다. 화면 위 안내 줄에도 그렇게 표시된다.
- 자연물은 종이나 연대를 특정하지 않은 일반 형태다. 뱅크스 반도의 고유 식생이 아니다. 지형은 현대 고도 자료이며 해안선도 현대 자료에서 나온 것이다.
- 기후 구분(Köppen)은 저장소의 `nature_zones.json` 값이고 그 파일이 신뢰도를 “보통”으로 적었다.

## 2. 어떻게 확인했나

모두 클라우드 Linux(소프트웨어 렌더러 llvmpipe) 결과다. **실제 Windows 결과가 아니다.** 모델은 저장소에 잠긴 SHA-256과 같은 승인 ZIP 6개에서, 지형은 SHA-256으로 잠근 고도 타일에서 만들었다.

| 확인한 것 | 결과 |
|---|---|
| 모델 kit | 33개 모델, 막힘 0 (기존 29 + 이미 잠긴 초지 ZIP 안의 건조 초원 풀·우산형 나무 4) |
| 기존 pilot 3곳 재생성 | 장면 JSON과 지형 배열이 변경 전과 바이트까지 같음 |
| 기존 pilot 실제 게임 창 화면 | main과 18장 모두 바이트까지 같음 |
| 신규 3곳 배치 규칙 재검사 | 위반 0 (물 위의 집·길, 겹침, 현관길 끊김, 평지화 범위 등 전 항목) |
| 창 안의 주(state) | 세 창 모두, 세 연도 모두 하나의 예정된 주 안에 있음 |
| 실제 게임 창(시대별) | 1836 36/36, 1957 29/29, 2035 29/29 |
| 지구본 | 끝까지 확대해도 상세 모델 생성·불러오기·그리기 0. 스위치를 끄면 상세 모듈 자체를 불러오지 않음 |
| 가까운/먼 모델(LOD) | 가까이(90 m)에서 가까운 모델이 통영 30, 젠네 15, 뱅크스 36개. 멀리(430·950 m)에서는 0개, 먼 모델만 사용 |
| 누락·금지 | 모델 kit가 비면 이유를 글로 표시하고 그리지 않음. 등록되지 않은 집을 장면에 넣으면 거부. 다른 연도의 주 코드 거부 |
| 게임 상태 해시 | 상세 지도를 오간 뒤에도 같음. 경제·저장·지도 경계 파일 변경 없음 |
| 규칙을 일부러 망가뜨린 10가지 | 처음에는 8가지만 잡힘. 시험을 보강한 뒤 10가지 모두 잡힘 |

- 기존 시험 `test_local_scenes_lay_fields_along_roads_and_name_missing_assets_honestly`는 장면 폴더의 모든 파일을 pilot으로 보았다. 자연 장면이 같은 폴더에 들어오므로 `summary.json`에 적힌 pilot만 보게 했다. 조건은 줄이지 않았고, 통영 장면은 새 시험이 길·밭·현관 조건을 따로 검사한다.
- `tools/m5d_detail_map.py`의 검증 함수는 집이 하나도 없는 장면에서만 큰길이 없어도 되게 했다.

전체 빠른 시험(`-m "not slow"`, 시험 파일 169개를 3개씩 병렬 실행): 통과 2,572, 건너뜀 63, 실패 3. 실패한 3건은 속도·응답 시간에 민감한 시험(`test_build_m1_app`, `test_smoke_scenarios`, `test_m4_5_forecast_pair`의 `test_a_stale_answer_is_never_used`)이고, 하나씩 따로 실행하면 모두 통과했다.

GitHub CI: 코드가 모두 들어간 커밋 `8beed84`에서 6개 작업 모두 성공. 이 가운데 Windows 작업은 자동 시험·포장·상태 해시 확인이며, 상세 지도 화면은 확인하지 않는다(CI에는 승인 모델이 없다).

## 3. 필요한 파일

### 3-1. 이미 승인됐지만 클라우드에서 읽을 수 없는 ZIP (Drive 연결기 10 MB 제한)

로컬 PC에서 SHA-256을 계산해 `tools/m5d_detail/kit_sources.json`에 잠근 다음 사용한다. 이 저장소에는 올리지 않는다.

| 파일 | 바이트 | 쓰임 |
|---|---|---|
| `EarthtoSpace-OpenCode-Direct-temperate-02.zip` | 16,310,110 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-temperate-03.zip` | 11,988,132 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-temperate-04.zip` | 15,796,521 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-temperate-05.zip` | 13,077,798 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-temperate-06.zip` | 16,499,799 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-temperate-07.zip` | 12,894,729 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-temperate-08.zip` | 15,059,110 | 온대 숲 나무(조선·유럽 등 C/D 습윤 기후) |
| `EarthtoSpace-OpenCode-Direct-med-01.zip` | 15,287,676 | 지중해 식생(Cs) |
| `EarthtoSpace-OpenCode-Direct-med-02.zip` | 17,066,563 | 지중해 식생(Cs) |
| `EarthtoSpace-OpenCode-Direct-med-03.zip` | 10,558,988 | 지중해 식생(Cs) |
| `EarthtoSpace-OpenCode-Direct-desert.zip` | 13,166,357 | 사막 식생(BW) |
| `M5D-Nature-Map-LOD-R1.zip` | 16,675,630 | 지도 거리 LOD |

읽었지만 쓰지 않은 것: `NTA_TR_Stable1.zip`(열대림)과 `ETS-Wetlands-1.0.zip` 안의 맹그로브. 저장소에 기후가 확실한 열대 구역이 없다.

### 3-2. 아직 만들어지지 않은 모델

파일 이름은 이번에 정한 **등록용 이름**이다(지금 존재하는 파일이 아니다). 형식: GLB, 미터 단위, 가까운 거리 `__near`와 먼 거리 `__map` 한 쌍, 건물의 문은 +Z 방향, README에 시대·지역 근거. 주거는 사용자 승인이 필요하다.

| 필요한 것 | 연도 | 파일 |
|---|---|---|
| 1957년 경남 해안 주거 | 1957 | `ets_dwelling_korea_south_coast_1957_01__near.glb`<br>`ets_dwelling_korea_south_coast_1957_01__map.glb`<br>`ets_dwelling_korea_south_coast_1957_02__near.glb`<br>`ets_dwelling_korea_south_coast_1957_02__map.glb` |
| 2035년 경남 해안 주거 | 2035 | `ets_dwelling_korea_south_coast_2035_01__near.glb`<br>`ets_dwelling_korea_south_coast_2035_01__map.glb`<br>`ets_dwelling_korea_south_coast_2035_02__near.glb`<br>`ets_dwelling_korea_south_coast_2035_02__map.glb` |
| 1836년 서해안 포구 민가 | 1836 | `ets_dwelling_joseon_west_coast_1836_01__near.glb`<br>`ets_dwelling_joseon_west_coast_1836_01__map.glb` |
| 1836년 강원 산간 민가(너와집·굴피집) | 1836 | `ets_dwelling_joseon_mountain_1836_01__near.glb`<br>`ets_dwelling_joseon_mountain_1836_01__map.glb`<br>`ets_dwelling_joseon_mountain_1836_02__near.glb`<br>`ets_dwelling_joseon_mountain_1836_02__map.glb` |
| 1836년 장옥·가가(장터 점포) | 1836 | `ets_facility_joseon_market_shop_1836_01__near.glb`<br>`ets_facility_joseon_market_shop_1836_01__map.glb` |
| 1836년 관아·객사 | 1836 | `ets_facility_joseon_office_1836_01__near.glb`<br>`ets_facility_joseon_office_1836_01__map.glb` |
| 1836년 포구 선창(돌 접안 시설) | 1836 | `ets_facility_joseon_quay_1836_01__near.glb`<br>`ets_facility_joseon_quay_1836_01__map.glb` |
| 1836년 담장·대문·사립문 | 1836 | `ets_prop_joseon_wall_gate_1836_01__near.glb`<br>`ets_prop_joseon_wall_gate_1836_01__map.glb`<br>`ets_prop_joseon_wall_gate_1836_02__near.glb`<br>`ets_prop_joseon_wall_gate_1836_02__map.glb` |
| 1836년 다리(돌·나무·섶) | 1836 | `ets_prop_joseon_bridge_1836_01__near.glb`<br>`ets_prop_joseon_bridge_1836_01__map.glb` |
| 벼(모내기·여름·수확기·빈 논 4단계) | 시대별 | `ets_crop_rice_season_01__near.glb`<br>`ets_crop_rice_season_01__map.glb`<br>`ets_crop_rice_season_02__near.glb`<br>`ets_crop_rice_season_02__map.glb`<br>`ets_crop_rice_season_03__near.glb`<br>`ets_crop_rice_season_03__map.glb`<br>`ets_crop_rice_season_04__near.glb`<br>`ets_crop_rice_season_04__map.glb` |
| 밭작물(보리·콩·조, 계절 단계) | 시대별 | `ets_crop_dry_field_season_01__near.glb`<br>`ets_crop_dry_field_season_01__map.glb`<br>`ets_crop_dry_field_season_02__near.glb`<br>`ets_crop_dry_field_season_02__map.glb`<br>`ets_crop_dry_field_season_03__near.glb`<br>`ets_crop_dry_field_season_03__map.glb` |
| 젠네·몹티 지역 주거(양식·연대는 근거 자료와 함께 사용자 승인 필요) | 시대별 | `ets_dwelling_inner_niger_delta_01__near.glb`<br>`ets_dwelling_inner_niger_delta_01__map.glb` |
| 뱅크스 반도 지역 주거(양식·연대는 근거 자료와 함께 사용자 승인 필요) | 시대별 | `ets_dwelling_banks_peninsula_01__near.glb`<br>`ets_dwelling_banks_peninsula_01__map.glb` |

## 4. 남은 문제와 미검증

- **실제 Windows: 미검증.** 아래 절차로 Codex 확인이 필요하다.
- 1957·2035의 경상남도처럼 장면이 없는 곳에서는 버튼이 나타나지 않는다. 이유는 `report` 명령과 등록부에만 있고 화면에는 나오지 않는다.
- 지역이 6곳(pilot 3 + 신규 3)으로 늘었을 뿐 전 세계가 아니다. 나머지는 모델이나 근거가 생기는 만큼 `regions_world.json`과 등록부에 추가한다.
- 밸런스 값 `TODO(balance)`: 건조 지역 식생 밀도(`nature_dry_catalog.json`), 통영의 집 밀도·비율·논밭 면적(`regions_world.json`), 건조 지면 색 `ground_base`.
- 통영 창의 기와집 비율은 15채 중 7채로, 목표 비율(약 31%)보다 높다. 정해진 시드에서 뽑힌 결과이며 손으로 고치지 않았다.

## 5. Windows 확인 절차 (Codex용)

승인 ZIP 6개가 있는 폴더를 `ZIPS`라고 한다. 저장소 루트의 PowerShell에서 순서대로 실행한다.

```powershell
git fetch origin m5d/world-detail-placement-r1
git checkout --detach FETCH_HEAD
```
```powershell
.venv\Scripts\python tools/m5d_detail_kit.py --zips ZIPS
```
```powershell
.venv\Scripts\python tools/m5d_detail_map.py fetch --cache local_data/m5d_dem
```
```powershell
.venv\Scripts\python tools/m5d_detail_map.py build --cache local_data/m5d_dem
```
```powershell
.venv\Scripts\python tools/m5d_detail_world.py fetch --cache local_data/m5d_dem
```
```powershell
.venv\Scripts\python tools/m5d_detail_world.py build --cache local_data/m5d_dem
```
```powershell
.venv\Scripts\python -m pytest -q tests/test_m5d_detail_world.py tests/test_m5d_detail_map_view.py tests/test_m5d_detail_identity.py tests/test_m5d_detail_map.py tests/test_m5d_detail_kit.py
```
```powershell
.venv\Scripts\python tools/m5d_detail_world_capture.py --year 1836 --out local_data/world_cap
```
```powershell
.venv\Scripts\python tools/m5d_detail_world_capture.py --year 1957 --out local_data/world_cap
```
```powershell
.venv\Scripts\python tools/m5d_detail_world_capture.py --year 2035 --out local_data/world_cap
```

기대 결과: kit 33개 모델·막힘 0, 세 지역 모두 `bad=0`, 화면 검사 1836 54/54, 1957 33/33, 2035 33/33. 눈으로 볼 것: 통영의 현관길이 큰길에 닿는지, 젠네·뱅크스 반도에 집과 길이 없는지, 지구본을 끝까지 확대해도 나무나 집이 나타나지 않는지.

지역별로 무엇이 왜 없는지는 자료 없이도 볼 수 있다.

```powershell
.venv\Scripts\python tools/m5d_detail_world.py report
```
