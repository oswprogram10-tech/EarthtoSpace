# ETS-M5C-CORP-OWNER-IDENTITY-R1 보고서

기업을 배열의 줄 순서가 아니라 저장된 고유 번호로 가리키고, 시설의 소유·운영·관할·위임을 서로 다른 참조로 나눠 읽는 기반이다. **게임 규칙, 저장 형식, 공식 해시는 바뀌지 않았다.**

- 기준: `origin/main` `4299b291c502cba532d5a10e51f64fe24ccab716` (작업 끝에도 최신)
- 브랜치: `m5c/corp-owner-identity-r1` (PR·main 병합·활성화·배포 없음)
- 근거: 마스터 기획서 v4.4 R2D-APP-01·02·10·11, UD-08, CORP-08·10
- 상태: 자체 자동 테스트까지. **Windows 실기와 통합 검수는 미검증**

## 1. 무엇이 바뀌었나

**기업의 영구 번호.** 새 칸을 만들지 않고, 이미 저장되던 `corp_id`를 쓴다. 시나리오가 정하고 저장 파일에 들어 있으며, 게임 안에서 바꾸는 코드가 없다(테스트가 감시한다). 지금까지는 시설 소유자를 줄 번호로 적어, 줄이 바뀌면 다른 기업을 가리킬 수 있었다.

- `game/core/owners.py`: `owner_ref`(줄 번호 → `corp:1`, `country:<번호>`, `pop:<번호>`)와 `entity_id_of`(반대 방향). 번호가 겹치거나 음수이면 아무도 가리키지 않는다고 답하고 추측하지 않는다.
- `game/core/semantic_hash.py`: 검증용 의미 해시가 기업 소유자를 번호로 적는다. 기존 시나리오·저장은 번호와 줄이 같아 값이 그대로다. 공식 해시(`compute_state_hash`)는 건드리지 않았다.
- `game/core/layout.py`: 기업 줄을 옮기는 검증 도구 `permute_corporations`. 게임은 부르지 않는다.

**권리 분리 조회.** `game/politics/facility_rights.py`(읽기 전용)

| 답 | 어디서 읽나 | 없을 때 |
|---|---|---|
| 소유자 | 시설의 소유자 기록 | 잘못된 참조로 표시 |
| 소유자의 본국 | 소유 국가 / 주민이 사는 곳의 나라 / 기업 본사국 | 모름 |
| 운영자 | **기록 없음** | 항상 "자료 없음". 소유자로 채우지 않는다 |
| 관할 | 그 지역을 다스리는 나라 | "없음"과 "잘못된 참조"를 구분 |
| 주권 | **기록 없음** | 항상 "자료 없음" |
| 위임 | 기존 지역 법 예외 표 | 없음 / 유효 / 끝남 / 시작 전. 위임자와 수임자는 기록이 없어 "자료 없음" |

**화면.** 기존 미리보기(`ETS_M5C_POLITY_FOUNDATION=1`, 기본 OFF)에만 반영했다. 기업 쪽에 영구 번호와 소유 시설이 있는 곳을 다스리는 나라, 정착지 쪽에 "통치 위임"이 나온다. 정의 파일의 기업 설명도 맞췄다. 새 스위치는 없다.

기업 자본과 소유 시설은 그대로다: 2035 미국 300,000 / 중국 250,000, M1 100,000, 소유 시설 모두 0곳.

## 2. 어떻게 확인했나

| 확인 | 결과 |
|---|---|
| 새 테스트 `tests/test_m5c_corp_owner_identity.py` | 17개 통과 |
| 빠른 테스트 전체 2,546개 | 통과 2,447, 건너뜀 93, **실패 6**. 6개 모두 main에서도 똑같이 실패한다(이 컨테이너에 실제 화면 장치가 없음): `test_device_pixels` 2, `test_engine1_app` 1, `test_engine1_dated_app` 1, `test_m5d_giants_runtime` 1, `test_windows_closeout` 1 |
| 느린 테스트 7개 파일 | 통과 10, 건너뜀 1 |
| main과 비교: 매주 공식 해시·의미 해시, 저장 파일 바이트 | 16개 실행 모두 같음. 1836·1957·2035·M1 60주, 1957 260주(시드 42), 2035 400주(시드 42·777·1000), 각각 AI 켬/끔 |
| 기업 줄을 맞바꾼 2035 400주, 시드 42·777·1000, AI 켬/끔 | 6개 모두 매주 기업별 자본이 같고, 되돌리면 전체 상태가 비트까지 같음. 중간에 저장·재개 포함 |
| `run_headless --assert` 2035 400주, 1957 260주, 시드 1000 | 통과 |
| 미리보기 끔/켬 비교 `tools/m5c_polity_check.py` 3개 시나리오 60주 | 6개 통과. 거점별 인구 유지 포함 |
| `reference_hashes.py --quick --check` | main과 같은 결과(OK 1, CANDIDATE 2, MISMATCH 1). MISMATCH는 main에 이미 있던 것 |

반례 테스트가 확인하는 것:

- 줄 재배치: 배당, 운송 중 화물 대금, 저장·재개, 1836 인구 모델의 소득 원장(시험용 기업 2개)에서 실제로 받은 기업이 같다.
- 이름 없는 닮은 기업 둘(같은 본사국, 같은 자본)은 번호로만 구분된다. 기업 이름은 저장되지 않으므로 이름으로 찾는 길은 없다.
- 번호가 겹치거나 음수인 저장도 전처럼 열리되, 어느 기업인지 답하지 않는다.
- 외국 정부·외국 주민·외국 기업 소유, 다스리는 나라가 없는 곳, 없는 소유자.
- 위임 없음·유효·끝남·시작 전·깨진 기록. 한 지역의 위임은 다른 지역에 나타나지 않는다.
- 기지 시설 전부를 외국 기업이 소유해도 관할, 법, 위임, 종속 관계, 허가 판정이 바뀌지 않는다.

원자료: `docs/m5c_corp_owner_identity_r1/evidence.json`

## 3. 보류한 것 (승인된 규약이 없음)

1. **양수 전용 `corp_uid` 칸과 새 기업의 번호 발급.** 저장 형식 승인이 필요하다. 플레이 중 기업을 만드는 기능은 이 규칙이 먼저 있어야 한다. 지금 번호는 0부터 시작하며 한 게임 안에서만 유일하다(2035의 0번과 M1의 0번은 다른 기업).
2. **운영자·주권·위임자·수임자의 기록.** 담을 칸과 규칙이 없다. 그래서 "운영권 위임"은 아직 표현할 수 없다.
3. **기업 이름, 기업 특허령과 기업의 연결, 채굴·개발 허가.** 자료가 없다.
4. **1836 구호 조달 시험판**(`relief_pilot.py`)은 판매자가 기업이면 줄 번호를 저장한다. 1836에는 기업이 없어 지금은 일어나지 않는다. 1836에 기업을 넣기 전에 `owner_ref`로 바꿔야 한다. 경제 코드라서 이번에는 손대지 않았다.
5. **시나리오 파일의 기업 소유자**는 `index`(줄 번호)로 적게 되어 있다. 쓰는 시나리오는 없다. 쓰기 전에 번호로 적는 형식을 정해야 한다.
6. **주간 소득 원장**은 그 주의 줄 번호로 기업을 적는다. 매주 새로 만들고 저장하지 않으므로, 그 주에 `owner_ref`로 바꿔 읽으면 된다.

기획서 R2D-APP-10은 최종 저장 방식(인코딩)을 실측 뒤 확정하라고 한다. 이번 작업은 저장된 값을 바꾸지 않는 조회일 뿐이며 그 결정을 대신하지 않는다.

## 4. 통합과 미검증

- 진행 중인 M5-B 전력 후보(`review/m5b-arcadia-power-final-win`)와 겹치는 파일이 없다. 다른 후보와는 `docs/HANDOFF.md` 맨 위가 겹치며 양쪽 문단을 모두 남기면 된다. 아직 main에 들어가지 않은 `m5c/polity-foundation-r1`의 문서 정리 커밋 `0fb0d55`는 `semantic_hash.py`의 같은 주석 한 줄을 고치므로, 합칠 때 이 브랜치의 코드를 남긴다.
- 미검증: Windows 화면·EXE, 1,000주 장기, 다른 후보와 합친 상태.
- 배포 시나리오에는 기업이 소유한 시설이 없다. 지급 확인은 시험용으로 소유자를 넣은 결과다.

## 5. Windows 검수 절차 (PowerShell, 저장소 루트)

```powershell
git fetch origin m5c/corp-owner-identity-r1
```

```powershell
git switch --detach origin/m5c/corp-owner-identity-r1
```

```powershell
.venv\Scripts\python -m pytest tests/test_m5c_corp_owner_identity.py tests/test_m5c_polity_foundation.py tests/test_m5c_polity_ui.py tests/test_b2_uids.py
```

```powershell
.venv\Scripts\python tools/m5c_corp_identity_check.py --swap --weeks 400 --seeds 42 777 1000
```

main과 비교(main 체크아웃이 `..\ets_main`에 있을 때):

```powershell
.venv\Scripts\python tools/m5c_corp_identity_check.py --json here.json
```

```powershell
.venv\Scripts\python tools/m5c_corp_identity_check.py --root ..\ets_main --json main.json
```

```powershell
.venv\Scripts\python tools/m5c_corp_identity_check.py --compare here.json main.json
```

화면: `$env:ETS_M5C_POLITY_FOUNDATION="1"`로 `build/m2_app.py`의 2035를 열고 정치 → "기업·연방·노동권"을 본다. 기업 쪽은 영구 번호 `corp:0`·`corp:1`, 소유 시설 0곳, 운영하는 시설 "자료 없음"이어야 한다. 정착지 쪽은 "통치 위임: 지금 유효한 위임 없음"이어야 한다. 스위치를 지우면 탭이 없어야 한다.
