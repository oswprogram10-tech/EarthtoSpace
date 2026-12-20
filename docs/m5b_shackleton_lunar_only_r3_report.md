# M5-B R3 보고서: 달 기지(2035 Shackleton)에만 적용한 새 건물 채용·급여 수정

작성일: 2026-12-20. 브랜치 `m5b/shackleton-lunar-only-r3`, 코드 커밋 `2eb30cedc79aa53dd59b080ff1985780e2c36160`. 기준 `origin/main` `f869d40a107543fd76914b1e58e84afe65bad8fd`.
구현 담당 Claude, 독립 검수·최종 병합은 Dot/Codex. 이 브랜치는 main에 병합하지 않았고 PR도 만들지 않았다.

보존한 이전 브랜치(손대지 않음):

| 브랜치 | SHA | 내용 |
|---|---|---|
| `m5b/shackleton-uncrewed-payroll` (r1) | `2b6dd3ab3b15c2aa890d72fda095e965494da6eb` | 사람 없는 지역의 새 건물에 유령 인력·급여가 생기는 문제 수정 |
| `m5b/shackleton-partial-workforce-r2` (r2) | 코드 `f2b4bd68117134f16fbf4a5aa85d260a9e1c957b`, 문서 `3b13e9107b9d04109aadeef1da92bc4f57508469` | 새 건물을 실제 놀고 있는 같은 직업 인구로만 채용(모든 지역) |

## 1. 무엇이 바뀌었나

### 1.1 문제
r2는 새 건물이 완공될 때 "그 지역에서 놀고 있는 같은 직업 인구만" 고용하도록 바꿨다. 그런데 이 규칙이 모든 지역에 적용되어,
독립 검수에서 지구 농장도 바뀐 것이 드러났다(검수 기록: 50명·임금 1200 → 1명·24). 사용자는 이번 수정을
**2035 Shackleton 파일럿 달 기지의 건설 완료·증축 인력과 총급여에만** 적용하라고 지시했다.

### 1.2 수정 (코드 1개 파일, 22줄 추가·2줄 삭제)
`game/core/engine.py`
- 모듈 상수 2개: `M5B_LUNAR_BASE_START_YEAR = 2035`, `M5B_LUNAR_BASE_CODES = {"luna_shackleton"}`.
- `_advance_construction_queue`의 완공 처리에서 **건물이 속한 지역**(`bldg_region_id`)의 내부 지역 코드
  (`region_idx_to_code`, 시나리오 데이터에서 오고 저장 파일에 들어감)가 `luna_shackleton`이고 게임 시작 연도
  (`start_year`, 시나리오 데이터에서 오고 저장 파일에 들어감)가 2035일 때만:
  새 건물(레벨 0→1)이 그 주 급여 지급 전에 그 지역의 놀고 있는 같은 직업 인구까지만 고용한다.
- 그 밖의 모든 곳(지구, 다른 달 지역, 화성, 궤도, 1957·1836 시작 게임)의 새 건물은 main과 똑같이 틀(노동자 10·기계공 20·기술자 20)을 채운 채 연다.
- 증축(레벨 1 이상 → +1)은 **main에 이미 있던 규칙 그대로**다(모든 지역에서 추가된 자리만큼 놀고 있는 같은 직업 인구로 채움). 이번에 바꾸지 않았고, 달 기지에서 급여 기록 시점에 맞게 동작하는지 시험으로 고정했다.

화면 표시 이름이나 배열 번호(임시 번호)는 쓰지 않는다. 지역 이름을 바꿔도 규칙이 따라가지 않고 코드만 따라간다는 것을 시험으로 확인했다.

### 1.3 왜 "2035 시작 게임"까지 조건에 넣었나
1957 시나리오에도 같은 코드 `luna_shackleton` 지역이 있다(인구 0, 원자로·방열기·생명유지 자리만 레벨 0). 코드만으로 거르면
1957 게임의 달 건설도 바뀐다. 사용자 지시가 "2035 Shackleton 파일럿"이므로 시작 연도도 함께 확인했다. 그 결과 1957 Shackleton은 main과 같다.

선택지(결정 필요 없음, 참고): 나중에 1957의 달 기지에도 같은 규칙을 원하면 `M5B_LUNAR_BASE_START_YEAR` 조건을 빼거나 1957을 더하면 된다.
지금은 지시 범위대로 2035만 적용했다.

### 1.4 그대로 둔 것
지구·다른 천체·일반 지역 임금 배분(`accounting.py` 손대지 않음), 초기 건물 등록(`loader.py` 손대지 않음), 정착·거주민 상태,
자원, 저장 형식(새 배열 없음, `start_year`·`region_idx_to_code`는 원래 저장되던 값), 새 건물 일자리 틀(사용자 결정 "틀은 그대로 두기"), 다른 진행 브랜치.
새 정책·기능 켜기는 없다.

### 1.5 바뀐 파일
| 파일 | 종류 |
|---|---|
| `game/core/engine.py` | 수정(위 1.2) |
| `tests/test_m5b_lunar_only_r3.py` | 새 시험 14개(R3 범위) |
| `tests/test_m5b_partial_workforce.py` | r2 시험 12개를 그대로 가져옴(달 기지 경우는 R3에서도 성립) |
| `tests/test_m5b_shackleton_uncrewed_payroll.py` | r1 시험 4개를 그대로 가져옴 |
| `tools/m5b_shackleton_uncrewed_repro.py` | 합성 저장 재현 도구(r2에서 가져와 `unbuilt=False` 증축용 옵션 추가) |
| `tools/m5b_shackleton_ui_smoke.py` | 실제 창 경로 점검 도구(r2에서 가져옴) |
| `tools/m5b_r3_scope_check.py` | main·r2·r3를 같은 경우로 대조하는 도구(새로 작성) |
| `docs/m5b_shackleton_lunar_only_r3_report.md`, `docs/HANDOFF.md` | 문서 |

M4-5 등 다른 진행 브랜치와 겹치는 파일은 `game/core/engine.py`의 완공 처리 한 곳과 `docs/HANDOFF.md`뿐이다.

## 2. 어떻게 확인했나 (Linux, Python 3.12.3, NumPy 2.2.6, Numba 0.68.1)

### 2.1 지구 농장과 달 바깥 경로: main·r2·r3 실제 대조
`tools/m5b_r3_scope_check.py`를 세 체크아웃(main `f869d40`, r2 `f2b4bd6`, r3 작업본)에서 돌렸다. 각 경우 시드 1000으로 불러오고,
건물을 주문하고 1주 뒤 완공을 강제한 다음 **7단계 급여 기록 직후** 값을 잰다. 해시는 그 주 끝과 4주 뒤.

| 경우 | 완공 직전 놀고 있는 인구 | main (인원 / 급여 / 4주 뒤 해시) | r2 | r3 |
|---|---|---|---|---|
| 1836 생피에르 새 농장(인력 부족) | 노동자 20, 기계공 7, 기술자 2 | 50 / 120 / `c7f010a1408dbe30` | 19 / 120 / 다름 | **main과 같음** |
| 같은 농장, 기존 현금 유지 | 같음 | 50 / 1200 / `534850b5b97cd9ef` | 19 / 456 / 다름 | **main과 같음** |
| 같은 농장 증축 | — | 100 / 2400 | 같음 | 같음 |
| 2035 케네디 우주센터 농장 | — | 50 / 120 | 같음 | 같음 |
| 화성 아르카디아 수경농장(비운 지역) | 0 | 50 / 60 | 같음 | 같음 |
| 달 고요의 바다 ISRU(비운 지역) | 0 | 50 / 60 | 같음 | 같음 |
| 1957 저궤도 허브 원자로 자리 | 0 | 50 / 50 | 0 / 0 | **main과 같음** |
| 1957 Shackleton 원자로 자리 | 0 | 50 / 50 | 0 / 0 | **main과 같음** |
| 2035 Shackleton 새 ISRU(주민 유지) | 충분 | 50 / 60 | 같음 | 같음 |

9개 경우 모두 r3는 main과 인원·급여·상태 해시까지 같다. 검수에서 지적된 "지구 농장 50명 → 1명대" 변화는 r3에서 사라졌다.
(생피에르 농장 급여 120은 새 건물 운영 자금 120에 묶인 값이다. 현금을 유지하면 main 1200, r2 456으로 차이가 그대로 보인다.)

### 2.2 달 기지: 급여 기록 시점 시험 (완공·증축 모두)
`tests/test_m5b_lunar_only_r3.py`(14개)와 r2에서 가져온 `tests/test_m5b_partial_workforce.py`(12개), r1의 `tests/test_m5b_shackleton_uncrewed_payroll.py`(4개).
모든 값은 7단계 급여 지급 직후(실제 급여 기록 시점) 확인.

| 경우 | 새 건물(완공) | 증축 |
|---|---|---|
| 0명 | 0명, 급여 0 | 추가 0명 |
| 실제 1명(기계공) | 1명, 급여 1.2 | 기계공 1명 추가 |
| 자격 없는 인구(광부 1명) | 0명(새 건물 틀에 광부 자리 없음) | ISRU 증축은 광부 1명(ISRU에 광부 자리 있음), 거주 모듈 증축은 0명 |
| 실업자 1명 | 0명(실업자는 8단계에서만 자격 획득) | — |
| 인력 소진(기계공이 이미 원자로에서 일함) | 0명 | 0명 |
| 일부 인력(기계공 7·기술자 3·광부 5) | 10명 | — |
| 충분한 인력 | 50명(틀 전체) | 광부 50·기계공 20·기술자 30(추가 자리 전부) |
| 같은 주 두 시설 경쟁, 기계공 1명 | 새 ISRU + 새 돔 → 합계 1명 | 거주 모듈 + 생명유지 증축 → 합계 1명 |
| 같은 주 새 건물 2 + 증축 1, 기계공 1명 | 합계 1명 | (같은 시험) |
| W8 저장 → 재개 | 끝까지 해시 같음 | — |
| 유인 착륙 미션 | 거주 인구가 아님(채용 0) | — |

달 바깥 확인용 시험: 인력 부족 지구 농장(main의 50명·1200 유지), 지구 농장 증축(main과 같음), 비운 고요의 바다·화성(틀 50명 유지),
1957 Shackleton(틀 50명·급여 50 유지), 지역 표시 이름을 바꿔도 규칙이 코드만 따름.

시험 결과:
- r3: M5-B 시험 30개 모두 통과.
- 같은 시험을 main에서: 11개 실패(모두 달 기지 새 건물 경우), 19개 통과(증축·지구·달 바깥 시험 전부).
- 같은 시험을 r2에서: 5개 실패(정확히 R3 범위 시험: 지구 농장 인력 부족, 고요의 바다, 화성, 1957 Shackleton, 표시 이름), 25개 통과.

### 2.3 달 화물·전력·산소 보존 (main 대조, 매주 W16까지)
합성 저장(일반 저장·불러오기 경로 사용)에서 매주 에스크로 정산 화물 수, 비축 해시, 지역 재화(전력·산소 등)를 main과 비교했다.

| 상황 | 결과 |
|---|---|
| 주민 0명 | 매주 같음, 정산 화물 11건 양쪽 같음 |
| 주민 유지(원래 2035 인구) | 매주 같음, 12건 양쪽 같음 |
| 주민 1명(기계공) | W9까지 같음. W10부터 비축·지역 재화가 다름 |

주민 1명일 때의 차이는 의도한 결과다. r3에서는 그 1명이 실제로 새 ISRU에서 일하고, main에서는 8단계가 그를 다른 곳으로 옮긴다.
화물 정산 건수(11건)는 같고 돈 합계 보존 시험도 통과한다.

### 2.4 3개 시작점 기본 동작·저장 재개
- 기본 해시 30개 실행이 모두 main 기준과 같다: 1957 1000주·260주, 1836 520주, 2035 400주·1000주 × 시드 42·777·1000 × AI 켬·끔.
  예: 2035 400주 시드 1000 AI 켬 `785e20addde5…`, 1957 260주 시드 1000 AI 켬 `68b4f162f599…`. 기본 실행에서는 새 건물 완공이 0번이다.
- AI 끔: 1836·1957·2035의 W20 저장 파일이 main과 바이트 단위로 같다(`2fe12cf643e3df48`, `3df0f80397d292fb`, `e4e21705064e307a`).
  main에서 만든 저장을 r3에서 불러와 20주 더 돌리면 main에서 쉬지 않고 돌린 결과와 같다.
- AI 켬(시드 42): W30 저장 → 다시 열기 → 30주 더 = 쉬지 않고 돌린 결과. main·r3 똑같다(1836 `0a9c819e21c39556`, 1957 `42c074267175240c`, 2035 `023f3bc3a8c27c73`).

### 2.5 실제 2035 게임 진입 경로 (실제 창, Linux 오프스크린 + Xvfb)
`tools/m5b_shackleton_ui_smoke.py`: 국가 선택 창(2035 [USA]) → 불러오기 버튼으로 합성 저장 열기 → 거점 상세 → ISRU 행 → 증설(+1 레벨) → 한 주씩 진행.

| 실행 | 결과 |
|---|---|
| r3, 주민 0명 | 8/8 통과. 완공 주(W9) 고용 0, 임금 0, 창의 건물 표 순이익 0 |
| r3, 주민 기계공 1명 | 8/8 통과. 완공 주 실제 1명 고용, 임금 1.2, 창의 순이익 −1.2 |
| main(비교), 주민 0명 | 7/7 통과(수정 전 기대값): 완공 주 유령 임금 60, 창의 순이익 −60 |
| main(비교), 주민 1명 | 7/7 통과(수정 전 기대값): 주민 1명에 50명분 급여 60 |

### 2.6 회귀 시험과 헤드리스 점검
- 빠른 시험 전체(`-m "not slow"`, 이 환경의 메모리 때문에 시험 파일 123개를 4묶음으로 나눠 실행): 340 + 331 + 447 + 542 = **1,660개 통과, 실패 0**
  (건너뜀 61개는 원래 조건부로 건너뛰는 시험). 공식 기준 해시 시험 `test_region_edit_e2e.py::test_official_reference_hashes_unchanged` 통과.
- `tools/run_headless.py --scenario data/scenario_2035.json --weeks 400 --all-ai --seed 1000 --assert`: 모든 점검 통과,
  상태 해시 `785e20addde51b70…`(main과 같음), 총 화폐 234,365,502.20.
- `tools/run_headless.py --scenario data/scenario_1957.json --weeks 260 --all-ai --seed 1000 --assert`: 모든 점검 통과,
  상태 해시 `68b4f162f5994dee…`(main과 같음), 총 화폐 205,649,382.60.

## 3. 실제 게임에서 시험할 수 있는 것과 없는 것
- 기본 2035 게임에서 Shackleton은 처음부터 주민이 많고 건물이 지어져 있어, 일반 플레이에서는 "새 건물이 사람 없이 완공되는" 상황이 바로 생기지 않는다.
  그래서 재현에는 합성 저장(인구를 비우고 ISRU를 레벨 0으로 되돌린 저장)이 필요하다. 이 저장은 일반 저장 형식으로 만들고 실제 불러오기 버튼으로 연다.
- 주민 1명 배치는 시험용 주입이다(빈 인구 행을 다시 쓰고 1인당 현금 50을 국고에서 옮김, 돈 보존). 게임 안에서 달로 사람을 보내 처음 정착시키는 기능은 아직 없다(유인 착륙 미션은 사람을 옮기지 않음, 지구→우주 이주는 이미 사람이 있는 지역으로만 감).

## 4. 검증하지 못한 것 (미검증)
- Windows 11 실제 실행·패키징(이번 환경은 Linux). 아래 5절 명령으로 재현 가능.
- 실제 GPU 창(이번 UI 점검은 Linux 오프스크린·Xvfb 소프트웨어 렌더).
- 느린 시험(`slow` 표시, 1,000주 장기 시험 묶음). 대신 1,000주 기본 해시는 2.4절에서 직접 비교했다.
- 성능 측정(완공 때 달 기지에서만 놀고 있는 인구 계산을 한 번 더 함. 기본 실행에서는 완공 0번이라 영향 없음).
- `start_year`가 없는 아주 옛 저장 파일: 불러올 때 기본값이 2035라서, 그 파일이 1957 시작 게임이었다면 달 기지 규칙이 적용될 수 있다. 현재 저장은 모두 `start_year`를 담고 있다(1957·2035·1836 확인).

## 5. Windows 재현법 (PowerShell, 저장소 루트)
```powershell
git fetch origin m5b/shackleton-lunar-only-r3
git checkout m5b/shackleton-lunar-only-r3
.venv\Scripts\python -m pytest tests/test_m5b_lunar_only_r3.py tests/test_m5b_partial_workforce.py tests/test_m5b_shackleton_uncrewed_payroll.py -q
.venv\Scripts\python tools/m5b_r3_scope_check.py --json r3_scope.json
.venv\Scripts\python tools/m5b_shackleton_uncrewed_repro.py --weeks 12
.venv\Scripts\python tools/m5b_shackleton_uncrewed_repro.py --weeks 12 --resident 4=1
.venv\Scripts\python tools/m5b_shackleton_ui_smoke.py --out ui_r3
.venv\Scripts\python tools/m5b_shackleton_ui_smoke.py --out ui_r3_res --resident-machinist
.venv\Scripts\python tools/run_headless.py --scenario data/scenario_2035.json --weeks 400 --all-ai --seed 1000 --assert
.venv\Scripts\python tools/run_headless.py --scenario data/scenario_1957.json --weeks 260 --all-ai --seed 1000 --assert
.venv\Scripts\python -m pytest -m "not slow"
```
main과 대조하려면 main 체크아웃(또는 `git worktree add ..\ets_main origin/main`)에서
`.venv\Scripts\python <r3 브랜치의 tools\m5b_r3_scope_check.py> --root ..\ets_main --json main_scope.json`처럼 `--root`로 체크아웃을 지정한다.

## 6. 남은 문제
- 사람 없는 시설 운영, 첫 정착(달에 처음 사람을 보내 사는 인구로 만드는 것)은 아직 지원하지 않는다(r1·r2 때와 같음).
- 새 건물 일자리 틀에 광부 자리가 없다(사용자 결정 "틀은 그대로 두기"로 유지). 그래서 광부만 있는 달 기지에서 새 ISRU는 0명으로 연다. 증축은 ISRU의 광부 자리를 쓴다.
- 임금률이 시간이 지나며 낮아지는 기존 동작은 이번 범위 밖이라 그대로다.
- 범위 확장 여부(1957 달 기지, 다른 달·화성 거점)는 사용자 결정이 필요하다. 지금은 2035 Shackleton만.
