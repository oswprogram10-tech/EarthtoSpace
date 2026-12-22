# ETS-M5C-POLITY-FOUNDATION-R1 보고서

우주 기업·연방·노동권의 정의와 읽기 전용 화면. 기본 OFF, 게임 효과 없음.

- 기준: `origin/main` `ff7dbf9464f88dfce098ac5887a46d51f6eefcc0` (2026-12-21 작업 시작 시점)
- 브랜치: `m5c/polity-foundation-r1` (PR·main 병합·기본 ON·릴리스 없음)
- 상태: 자체 자동 테스트까지. **Windows 실기와 통합 검수는 미검증(Codex 차례)**

## 1. 무엇이 바뀌었나

| 파일 | 내용 | 공용? |
|---|---|---|
| `data/politics/m5c_polity_definitions.json` | 새 파일. 정의 45개 + 연결 관문 9개, 영구 ID 54개 | 아니오 |
| `game/politics/polity_foundation.py` | 새 파일. 정의 검사, ID 조회, 현재 기록 읽기, 화면 글 | 아니오 |
| `game/ui/panels/polity_tab.py` | 새 파일. 버튼 없는 읽기 전용 탭 | 아니오 |
| `game/core/state_diff.py` | import 1줄, `polity` 칸 1줄, 생성 1줄 | **예** |
| `game/ui/panels/politics_panel.py` | import 1줄, 탭 생성 7줄, 갱신 2줄 | **예** |
| `tests/test_m5c_polity_foundation.py`, `tests/test_m5c_polity_ui.py` | 새 테스트 | 아니오 |
| `tools/m5c_polity_check.py` | 새 점검 도구(OFF/ON 비교, 화면 캡처) | 아니오 |
| `docs/m5c_polity_foundation_r1_report.md`, `docs/m5c_polity_foundation_r1/` | 이 보고서와 증거 | 아니오 |
| `docs/HANDOFF.md` | 맨 위 문단 1개 | **예** |

켜는 법: 환경 변수 `ETS_M5C_POLITY_FOUNDATION=1`. 그 밖의 값이나 미설정은 OFF이며, OFF에서는 탭 자체가 만들어지지 않는다.
시나리오 데이터, `SimState`, 저장 형식, 상태 해시, 명령, AI, 난수, 법률 데이터는 바꾸지 않았다.

켜면 정치 화면에 "기업·연방·노동권" 탭이 하나 생긴다. 맨 위에 "실제 미적용"이라고 적고, 다섯 쪽으로 나눈다.
기업 / 연방·종속국 / 정착지의 소속과 권한 / 노동권 / 연결 전에 필요한 것.

## 2. 기획과 기존 시스템 대조

정본은 마스터 기획서 v4.4와 출시 로드맵(2026-12-15 개정)이다. 작업 당시 저장소 사본은 v4.1이라 Drive 원본을 읽기 전용으로 확인했다(사본은 2026-12-22에 v4.4로 갱신).

| 주제 | 이미 있는 것 | 이번 처리 |
|---|---|---|
| 우주 개발·식민지 통치·생명유지·자동화 법(D02~D05) | 법률 자료에 있고 기존 규칙이 사용 | 카테고리 ID만 참조. 효과 그대로 |
| 우주 거주권·노동법·시민권 등(D08, C01~C05, A04·A06·A08·A10, B02·B04) | 법률 자료에 있으나 일반 게임 효과 없음 | 카테고리 ID만 참조. "효과 없음" 표시 |
| 종속국(자치령·괴뢰국·기업 특허령) | `independence.py`와 국가 배열 | 기존 유형을 참조. 새 유형 없음 |
| 기업 | 번호·본사국·자본 배열만 | 있는 기록만 표시. 이름·영구 번호는 "자료 없음" |
| 연방 | 개체도 회원 명단도 없음 | 정의만. "자료 없음" 표시 |
| 형성 가능한 우주 국가 10개 | 기획서에만 있음 | 이름·규모·필요한 곳·기술만. 비율과 보너스 수치는 넣지 않음 |
| 조약·관세동맹 | M4-4 시험 기능 | 연방과 합치지 않음. 변경 없음 |

구분을 지킨 것:

- 소유 / 운영 / 이용 / 통행 / 채굴 / 개발 허가 / 관할 / 주권 / 거주 / 국적 / 참정권은 11개의 별도 항목이다. 하나가 있다고 다른 것이 생기지 않는다.
- "기업"(경제 행위자), "기업 특허령"(종속국), "기업 특허 통치제"(정부 형태)는 서로 다른 항목이다.
- "우주 노동자 귀환"과 "노동자 공동결정"은 승인되지 않은 후보로만 표시한다. 새 법을 만들지 않았다.
- 계약 종료 뒤 유예 기간은 기획서에 검증 후보만 있으므로 "미확정"이고 수치를 적지 않았다.

### 발견한 불일치

2026-12-22 사용자 결정: 1·4번은 이 브랜치에서 문서만 정리했고, 2·3번은 별도 브랜치 `m5c/regional-colony-law-r1`에서 진행한다.

1. 기획서(ECON-CORP-01)와 `game/core/semantic_hash.py` 주석은 배포 시나리오에 기업이 없다고 하지만, `scenario_2035.json`에는 2개(미국·중국 본사, 소유 시설 0곳), `m1_scenario.json`에는 1개가 있다.
2. 독립 위기에서 "행성 연방 협정"을 고르면 그 거점만이 아니라 **본국 전체**의 식민지 통치법이 바뀐다. 기획서 R2D-APP-11은 지역 한정을 요구한다.
3. 독립 계산은 본국 법만 읽고, 지역별 법 예외 표는 읽지 않는다.
4. 저장소의 기획서 사본(v4.1)이 정본(v4.4)보다 낡았다.

## 3. 조회 계약

- 정의 ID: `m5c.<종류>.<이름>`. 영구이며 이름을 바꾸거나 재사용하지 않는다. 없앨 때는 `retired_ids`로 옮긴다. 테스트가 54개를 고정한다.
- `lookup(id)` → `OK` / `BAD_ID`(형식 오류) / `UNKNOWN_ID`(미등록) / `RETIRED`(폐기) / `UNAVAILABLE`(파일을 못 읽음). 예외를 내지 않고 비슷한 항목으로 대신하지 않는다.
- `resolve_ref("country:<country_uid>" | "region:<region_uid>" | "corp:<corp_id>")`. 기업은 영구 번호가 없어 `permanent=False`이며 **저장하면 안 된다**.
- 기록의 상태는 다섯 가지로 나눈다: 확인된 값(실제 0 포함) / 미설정 / 자료 없음 / 알 수 없는 값 / 잘못된 참조.
- 정의 파일 검사기는 숫자, 문장 속 수치(%·주·명 등), 모르는 항목, 없는 법·기술·관문·상태 참조, 중복·폐기 ID를 거부한다. 하나라도 어기면 파일 전체를 쓰지 않는다.
- 게임에 실제로 적용되는지는 데이터 파일에 적지 않고 법률 자료의 `implementation_status`에서 계산한다. 파일만 고쳐서 "적용됨"으로 보이게 할 수 없다.
- 파일이 없거나 깨져도 주간 진행은 멈추지 않고 탭에 안내 문장만 나온다.
- 다른 나라의 탐사하지 않은 거점은 표시하지 않는다.

## 4. 다음에 연결할 조건 (지금은 모두 막혀 있음)

| 관문 | 담당 | 필요한 것 | 막힌 항목 |
|---|---|---|---|
| `corporate_ledger` | M4-6 | 영구 기업 번호, 소유·운영·지급 원장, 저장 이관, 자금 보존 | 기업, 운영권, 채굴권, 단체교섭, 공동결정, 원격 노동 |
| `labor_law_effects` | M4-6 | 법별 실행 명세와 활성화 관문 | 결사, 교섭, 노동시간, 안전, 예속, 자동화 |
| `elections` | M4-6 | 실제 유권자, 국적 자료 | 시민권, 참정권 |
| `world_integration` | M4-6 | 전 세계 국가·AI·화면 통합 검수 | 연방, 종속국 권한, 우주 국가 10개 |
| `resident_movement` | M5-B | 허가·탑승·도착·귀환 원장, 주민 수 보존 | 거주 허가, 계약 종료, 귀환 |
| `life_support_settlement` | M5-B | 실제 공급·인도·지급 책임 | 생명유지 최소 보장 |
| `station_rights` | M5-B | 소유·운영·이용·관할·통행 기록 | 이용권, 통행권, 관할 |
| `user_decision` | 사용자 | 새 법·규칙·수치의 승인 | 귀환 법, 연방 회원 규칙, 지역 한정 자치, 공동결정 |
| `save_schema` | 사용자 | 새 필드, 옛 저장 이관, 해시 계약 | 기업 번호, 연방, 주민별 권리 |

연결할 때 지킬 것: 관문이 열리면 (1) 새 기록은 각 담당 원장에 만들고 이 모듈은 읽기만 한다. (2) 법 효과를 만들면 `laws.json`의 `implementation_status`를 그 작업에서 바꾼다. 화면 표시는 따라 바뀐다. (3) 효과가 검증되기 전에는 탑재 실적으로 세지 않는다.
로드맵 M5-C의 미래 10개 이념은 이번 범위(기업·연방·노동권)에 넣지 않았다.

### 통합 순서 제안

1. M4-6과 M5-B 후보를 먼저 main에 넣는다. 이 브랜치는 둘에 의존하지 않으므로 순서가 바뀌어도 동작한다.
2. 이 브랜치를 합친다. 확인한 병렬 브랜치 11개(M4-6 5, M5-B 1, M5-D 5) 가운데 `state_diff.py`·`politics_panel.py`를 main과 다르게 바꾼 것은 없었다. `docs/HANDOFF.md`는 8개가 바꿔서 맨 위 문단에서 충돌할 수 있다. 양쪽 문단을 모두 남기면 된다.
3. 정치 탭은 맨 끝에 추가된다. 다른 작업이 정치 탭을 추가하면 이 탭을 계속 맨 끝에 둔다(기존 탭 번호 보존).

## 5. 어떻게 확인했나

환경: Linux, Python 3.12.3, 화면 없는 모드. 코드 커밋 `5d8b006` 기준.

| 확인 | 결과 |
|---|---|
| 새 테스트 | 65개 통과 (정의·ID·안전 처리 59, 화면 6) |
| 빠른 테스트 전체 | 2,269개 중 2,195 통과, 73 건너뜀, **1 실패** |
| 같은 실패를 원본 main에서 확인 | main에서도 똑같이 실패. 이 컨테이너에 Qt `xcb` 구성 요소가 없어서이며 이번 변경과 무관 (`test_r3_gl_widget_releases_its_objects_once_in_its_own_context`) |
| 원본 main과 이 브랜치(60주, seed 42, AI 켬) | 1836·1957·2035 모두 최종 상태 해시와 저장 파일이 같음 |
| OFF와 ON, 60주, AI 켬·끔 | 세 시나리오 6/6 같음 (매주 해시, 저장 바이트, 중간 저장 후 재개) |
| OFF와 ON, 2035 400주, seed 42·777·1000, AI 켬·끔 | 6/6 같음. 유인 거점 7곳 모두 1,950명 → 3,180명 이상, 베누 200명 → 1,163명 이상 |
| OFF와 ON, 1957 260주, seed 42·777·1000, AI 켬·끔 | 6/6 같음 (주민이 있는 우주 거점 없음) |
| OFF와 ON, 1836 260주, seed 42·777·1000, AI 켬·끔 | 6/6 같음 (우주 거점 없음) |
| `run_headless --assert` | 2035 400주, 1957 260주 (모두 AI 켬, seed 1000) 통과 |
| 기준 해시 `reference_hashes.py --quick --check` | OK 1, CANDIDATE 2, MISMATCH 1. 원본 main에서도 네 값이 똑같음 (2035 seed 777 AI 끔의 불일치는 main에 이미 있던 것) |
| 창 최소 폭 | OFF와 ON이 같고 1364 px 이하 |
| 켰을 때 추가 계산 시간 | 주당 중앙값 1836 0.05 ms, 1957 0.14 ms, 2035 0.53 ms |

빠른 테스트는 4묶음으로 나눠 돌렸다. 메모리가 모자라 2묶음이 도중에 종료되어, 멈춘 파일부터 나머지를 다시 돌려 전체 2,269개를 채웠다. 그 뒤 탭 이름만 줄였고 새 테스트, 창 폭 테스트, M3 화면 테스트를 다시 통과했다.

정의 검사 확인: 중복·폐기·잘못된 ID, 모르는 항목, 숫자, 문장 속 수치, 없는 법·기술·관문·상태 참조 등 깨진 문서 28종을 모두 거부했다. 파일 없음·빈 파일·깨진 JSON 등 5종에서도 주간 진행이 계속됐다. 없는 종주국·본사국·소유자, 범위를 벗어난 국가 번호, 모르는 종속 유형은 숨기지 않고 "잘못된 참조"나 "알 수 없는 값"으로 표시했다.

증거: `docs/m5c_polity_foundation_r1/` (실제 창 1364 px ON, 노동권 쪽, OFF 화면, 비교 결과 `parity.json`, 1836 260주는 출력 기록 `parity_1836_260w_console.txt`).

재현 명령 (Linux는 `.venv/bin/python`):

```powershell
.venv\Scripts\python -m pytest tests/test_m5c_polity_foundation.py tests/test_m5c_polity_ui.py
```

```powershell
.venv\Scripts\python -m pytest -m "not slow"
```

```powershell
.venv\Scripts\python tools/m5c_polity_check.py
```

```powershell
.venv\Scripts\python tools/m5c_polity_check.py --scenario 2035 --weeks 400 --seeds 42 777 1000
```

```powershell
.venv\Scripts\python tools/m5c_polity_check.py --scenario 1836 1957 --weeks 260 --seeds 42 777 1000
```

```powershell
.venv\Scripts\python tools/run_headless.py --scenario data/scenario_2035.json --weeks 400 --all-ai --seed 1000 --assert
```

```powershell
.venv\Scripts\python tools/run_headless.py --scenario data/scenario_1957.json --weeks 260 --all-ai --seed 1000 --assert
```

화면 캡처:

```powershell
.venv\Scripts\python tools/m5c_polity_check.py --screens m5c_screens
```

## 6. 미검증

- 실제 Windows 화면(글꼴, 125% 배율, 마우스·키보드 조작)과 패키징한 EXE.
- 실제 창의 워커 스레드로 오래 진행하면서 탭을 연 상태. 자동 테스트는 화면 없는 모드에서 워커 함수를 직접 불렀다.
- 켰을 때의 주간 갱신 성능은 이 환경에서만 쟀다.
- M4-6·M5-B 후보와 합친 상태.
- 1,000주 장기(slow) 테스트는 돌리지 않았다.

새로 넣은 밸런스 수치는 없다(`TODO(balance)` 0건).

## 7. Windows 검수 절차 (PowerShell, 저장소 루트)

준비:

```powershell
git fetch origin m5c/polity-foundation-r1
```

```powershell
git switch --detach origin/m5c/polity-foundation-r1
```

자동 테스트:

```powershell
.venv\Scripts\python -m pytest tests/test_m5c_polity_foundation.py tests/test_m5c_polity_ui.py
```

OFF/ON 비교(세 시나리오, AI 켬·끔):

```powershell
.venv\Scripts\python tools/m5c_polity_check.py --json m5c_check.json
```

기본 화면(OFF):

```powershell
Remove-Item Env:ETS_M5C_POLITY_FOUNDATION -ErrorAction SilentlyContinue; .venv\Scripts\python build/m2_app.py
```

1. 1836·1957·2035를 차례로 시작해 정치 화면을 연다. "기업·연방·노동권" 탭이 **없어야** 한다.

미리보기(ON):

```powershell
$env:ETS_M5C_POLITY_FOUNDATION="1"; .venv\Scripts\python build/m2_app.py
```

2. 2035 미국: 정치 화면 맨 끝에 탭이 하나 생기고 "실제 미적용" 문구가 항상 보인다. 다섯 쪽을 모두 열어 글자가 잘리거나 가로로 밀리지 않는지 본다(100%·125%).
3. "기업" 쪽: 기업 0번(미국)·1번(중국), 소유 시설 0곳. "연방·종속국" 쪽: 종속국 없음, 연방 회원 자료 없음.
4. 몇 주 진행하면서 스크롤을 내려 둔다. 스크롤 위치가 튀지 않아야 한다.
5. 저장 → 불러오기 뒤에도 탭이 나온다. ON에서 만든 저장을 OFF로 열고, 반대로도 연다.
6. 1957: 기업 없음, 미국은 달·화성이 "탐사 전"으로 나온다. 1836: 기업·우주 거점 없음.
7. 안전 처리: `data/politics/m5c_polity_definitions.json`의 이름을 잠시 바꾸고 ON으로 실행한다. 게임은 진행되고 탭에 안내 문장만 나와야 한다. 끝나면 이름을 되돌린다.
8. 검수 뒤 환경 변수를 지운다.

```powershell
Remove-Item Env:ETS_M5C_POLITY_FOUNDATION
```
