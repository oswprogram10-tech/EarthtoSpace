# ETS-M46-RESOURCE-DISCOVERY-R2-DATA — 출처 있는 1836 광상 12행 연결 (기본 OFF)

작성일: 2026-12-20.
- 브랜치: `m46/resource-discovery-r2-data`. R1 브랜치의 `1c691b8`에서 시작했고, R1 브랜치에는 커밋을 더하지 않았습니다.
- 하지 않은 것: main 병합, PR, 기본 활성화, 배포, 원본 사료 업로드, 외부 산출물.
- 보류한 것: 자원 색 렌즈, 자원 분류 체계, 다른 시대.

## 0. 한 줄 요약

R1에서 0행이던 정식 자료 파일에 **출처가 있는 12행**을 넣었습니다. 그리고 검사기, 불러오기, 저장, 화면이 모두 **1836 승인 주 편성**(1,295개 주)의 영구 UID와 코드를 기준으로 확인하게 바꿨습니다.

- 시작할 때 **11행**이 보입니다. 이 중 6행은 플레이 주, 5행은 읽기 전용 역사 주에 있습니다.
- **우아니(Oignies)** 1행은 숨김 상태이고, 1년에 한 번 판정합니다.
- **마르게리타(Margherita)**는 HOLD라 넣지 않았습니다.

## 1. 무엇이 바뀌었나

### 1.1 R1에서 막혀 있던 것

R1 검사기는 시뮬레이션 주 178개만 기준으로 봤습니다. 그래서 읽기 전용 역사 주에 있는 5행을 거부했습니다. 이 5행은 바덴 2행, 사천성, 뉴질랜드, 나마콸랜드입니다. Codex 사전 점검에서 찾은 불일치와 같습니다.

이제는 아래 기준을 씁니다.

- **기준 자료**: `assets/maps/history/bindings/<팀>/state_binding_1836.json` 5개 파일입니다.
  - 파일마다 `data/review/sb05_bindings_manifest.json`의 승인 내용 해시와 맞아야 합니다.
  - 상태 구역(area)은 주가 아니라서 제외합니다.
  - 남는 주는 1,295개이고, 플레이 주(`game`) 178개와 읽기 전용 주(`readonly`) 1,117개로 나뉩니다.
- **플레이 주**는 실행 중인 게임의 주와 UID·코드가 정확히 같아야 합니다(현재 178개 모두 일치).
- **읽기 전용 주**가 게임에서 플레이 주이면 거부합니다.
- 이 기준을 검사기(`tools/m46_resource_check.py`), 불러오기(`load_data`), 저장 블록 검증(`errors`), 화면 보기(`view`)가 똑같이 씁니다.
- 읽기 전용 주에는 시장, 소유, 인력, 시설을 만들지 않습니다. 보기 화면에만 나옵니다.

### 1.2 자료 규격 추가 (출처 자료 행에만 해당)

R1 합성 fixture와 R1 저장은 그대로 유효합니다. fixture 해시도 `bbaea4034a01…`로 바뀌지 않았습니다.

- **`production_basis`**: `producing` 행에만 씁니다. 값은 `historical_production`(역사 기록상 생산) 또는 `inferred_continuation`(추정 지속)입니다.
  - 출처 자료의 생산 행에는 꼭 있어야 합니다.
  - 화면에는 "생산 중(추정 지속 · 현재 산출량 보장 없음)"처럼 나옵니다.
- **`evidence.ref`**: 문자열, 문자열 목록, null 중 하나입니다.
  - 출처 자료 행은 http/https URL이 하나 이상 있어야 합니다.
  - 출처가 둘인 카롤루스베르크와 베츠는 목록으로 넣었습니다.
- **저장 블록**: 출처 자료 행만 정의에 `production_basis`와 `source`(직접 쓴 한국어 요약)를 함께 담습니다. 합성 행의 정의는 R1과 똑같습니다.

### 1.3 넣은 12행

공통 사항:
- `share=1`, `amount=null`, `amount_unit=null`, `evidence.status=sourced`입니다.
- 표시 이름은 한국어입니다.
- 근거 요약은 직접 쓴 문장이고, 출처 원문은 옮기지 않았습니다.

| ID | 주 UID | 주 코드 | 자원 | 상태 | 주 종류 | 출처 URL |
|---|---|---|---|---|---|---|
| ets36_coalcliff | 389492401 | hist1836.GBR_NEW_SOUTH_WALES | 석탄 | 알려짐·미개발 | 플레이 | https://www.wollongong.nsw.gov.au/library/explore-our-past/your-suburb/suburbs/coalcliff |
| ets36_oignies | 1182737656 | hist1836.FRA_FLANDERS | 석탄 | 숨김 | 플레이 | https://www.oignies.fr/notre-histoire |
| ets36_newcastle_a | 389492401 | hist1836.GBR_NEW_SOUTH_WALES | 석탄 | 생산 중(추정 지속) | 플레이 | https://archives.anu.edu.au/exhibitions/200-years-australian-agricultural-company/newcastle |
| ets36_plunkett | 421416898 | hist1836.GBR_VAN_DIEMENS_LAND | 석탄 | 생산 중(추정 지속) | 플레이 | https://coalmines.org.au/history/ |
| ets36_rappenau | 1104741332 | hist1836.EUR.ONE_BADEN | 소금 | 생산 중(추정 지속) | 읽기 전용 | https://badrappenau.de/tourismus/entdecken-erleben/sehenswertes/61bb9e74-7c98-4597-b9d8-bd181e96d2c3 |
| ets36_duerrheim | 1104741332 | hist1836.EUR.ONE_BADEN | 소금 | 생산 중(추정 지속) | 읽기 전용 | https://www.badduerrheim.de/Stadt-Buerger/Leben-Lernen/Stadtportrait/Geschichte-Bad-Duerrheims |
| ets36_shenhai | 1316175024 | hist1836.ASI.QING_SICHUAN | 소금 | 생산 중(추정 지속) | 읽기 전용 | https://www.gwytb.gov.cn/local/201706/t20170612_11798675.htm |
| ets36_te_waimate | 327226401 | hist1836.NAO.UK_NEW_ZEALAND | 밀 | 생산 중(추정 지속) | 읽기 전용 | https://darwin-online.org.uk/content/contentblock?basepage=1&hitpage=525&itemID=EH88202366&viewtype=text |
| ets36_gersweiler | 2108941743 | hist1836.PRU_RHINELAND | 석탄 | 생산 중(추정 지속) | 플레이 | https://libarch.nmu.org.ua/bitstream/handle/GenofondUA/3320/1bd731f64f284fa045af8c4149f782a3.pdf?isAllowed=y&sequence=1#page=129 |
| ets36_gerhard | 2108941743 | hist1836.PRU_RHINELAND | 석탄 | 생산 중(추정 지속) | 플레이 | (위와 같은 문서, 129쪽) |
| ets36_carolusberg | 203945676 | hist1836.AFR.BRITISH_CAPE_NAMAQUALAND | 구리 | 알려짐·미개발 | 읽기 전용 | https://www.namakwa-dm.gov.za/wp-content/uploads/2017/07/Experience-Namibia-Map.pdf#page=1 , https://sahistory.org.za/place/namaqualand-flower-route |
| ets36_betts | 1388439106 | hist1836.USA_MASSACHUSETTS | 망간 | 알려짐·미개발 | 플레이 | https://publications.gc.ca/collections/collection_2017/rncan-nrcan/M41-8-36-eng.pdf#page=70 , https://mrdata.usgs.gov/mrds/show-mrds.php?dep_id=10067329 |

- **생산 근거**: 생산 중 8행은 모두 `inferred_continuation`(추정 지속)으로 표시했습니다. 주신 표의 근거 메모가 8행 모두 "inferred"였기 때문입니다.
- **우아니 확률**: `annual_probability = 0.10`입니다.
  - 근거란에 "밸런스 가정(TODO(balance)): 기본 OFF 시험판에서만 쓰는 되돌릴 수 있는 임시값. 역사 자료가 아니며 확정된 최종값도 아님"이라고 적었습니다.
  - 연도 제한과 기술 제한은 null입니다. 출처의 1842-06-07은 발견 조건으로 쓰지 않습니다.

## 2. 어떻게 확인했나 (수치)

### 2.1 자료 검사

`python tools/m46_resource_check.py data/history/1836/resource_deposits.json --official` 결과는 "결과: 통과"입니다.

- 12행: 생산 중 8, 알려짐·미개발 3, 숨김 1, 미상 0
- 주 조각: 플레이 주 7, 읽기 전용 역사 주 5
- 시작 표시 11행(생산 근거 inferred_continuation 8)
- 자료 해시 `2474656a4fb802819ac4f796568d56e97dc46def491a7fa114e411d581d9a91a`

플레이 주 178개만으로 검사하면 읽기 전용 5행이 정확히 5건 오류로 나옵니다(R1의 막힘을 재현). 승인 주 편성 1,295개로 검사하면 오류가 0입니다.

### 2.2 시험 (`tests/test_m46_resource_discovery_r2_data.py`, 21개)

- **12행 확인**: ID·UID·코드·자원·상태가 표와 정확히 같습니다. share 1, 수량·단위 null, 한국어 이름, 출처 URL을 확인했습니다. 마르게리타는 없습니다.
- **규격 위반 6종은 거부**: 코드 불일치, 상태 구역 UID, URL 없음, 생산 근거 없음, 생산 행이 아닌데 근거 있음, 잘못된 근거 값.
- **주 편성 파일이 바뀌면 거부**: 승인 해시가 다르면 켜지지 않습니다. 읽기 전용 주가 플레이 주가 되어도 거부합니다.
- **시작 보기**: 11행이 보입니다.
  - 읽기 전용 UID 4개(바덴, 사천성, 뉴질랜드, 나마콸랜드)에 5행이 있습니다.
  - 플랑드르에는 아무것도 없습니다.
  - 보기 객체 어디에도 우아니 ID나 이름이 없습니다. 화면에서 숨은 행을 찾아볼 길이 없습니다.
- **켬과 끔 비교**: 시드 1000, 프로이센 외 전원 AI로 105주를 돌렸습니다. 매주 자원 블록을 뺀 해시가 끈 게임과 같았고, `rng_state`도 같았습니다. 주·국가·건물·인구 배열 크기도 같았습니다. 읽기 전용 UID는 게임 주에 없습니다.
- **연 1회 판정**:
  - 시드 1000은 1837년·1838년에 판정 2회, 발견되지 않았습니다.
  - 시드 42는 1837년(주 52)에 1회 판정으로 발견됐습니다.
  - 발견 알림 기록에는 주 UID `[1182737656]`, 플랑드르, 소유국 FRA가 들어 있습니다.
  - 발견 뒤 플랑드르에 "발견됨 (1837년 발견)"과 근거 E034가 나옵니다.
- **저장**:
  - 51주에 저장하고 두 번 불러와 이어 간 결과가 끊김 없는 진행과 같았습니다.
  - 53주에 저장하고 불러온 뒤의 보기도 원래와 같았습니다(읽기 전용 행 포함).
  - 손상 4종은 거부되고 실행 중인 게임은 그대로입니다: 읽기 전용 행을 다른 주로 옮김, 읽기 전용 코드 변경, 우아니 위조 발견, 근거 문장 변경.
- **R1 fixture**: 그대로 돌아가고, 읽기 전용 행은 없습니다.
- **창 화면(offscreen)**:
  - 라인 주에 두 탄광, "추정 지속", "현재 산출량 보장 없음", "근거: E008"이 나옵니다.
  - 플랑드르에는 우아니가 없습니다.
  - 바덴(읽기 전용 지도 상세)에 두 제염소와 "읽기 전용 역사 주" 안내가 나옵니다.
  - 수면을 고르면 자원 줄이 나오지 않습니다.

R1 시험 2개는 기대값을 바꿨습니다.
- "정식 자료 0행" 시험: R2에서 출처 행이 들어갔으므로 "합성 행 없음, 모두 출처 자료"로 바꿨습니다.
- `--list-states` 시험: 출력이 승인 주 1,295개와 link 열로 바뀌었습니다.

### 2.3 실제 게임 창 (`build/m2_app.py`, Linux Xvfb + 소프트웨어 OpenGL, 시나리오 기본 시드 183601)

환경 변수는 `ETS_M46_RESOURCE_DISCOVERY=1` 하나만 줬고, 정식 자료 경로를 그대로 썼습니다. 1836·프로이센으로 시작했고, 3D 지구본과 주 편성이 실제로 생성됐습니다.

1. **주 0, 플레이 주**: 라인 주 [PRU]에 게르하르트·프린츠 빌헬름 탄광이 "생산 중(추정 지속 · 현재 산출량 보장 없음) · 매장량 미상"으로 나오고, 근거 E008이 붙습니다.
2. **주 0, 읽기 전용 주**: 바덴을 지도 클릭 처리 경로(`_on_province_clicked`, 조각 58549)로 열었습니다.
   - 제목은 "바덴 [바덴 대공국]"입니다.
   - 뒤르하임·라펜아우 제염소와 근거 W052, "읽기 전용 역사 주: 시장·소유·인력·시설 계산에 들어가지 않습니다."가 나옵니다.
3. **주 0, 숨김 행**: 플랑드르·아르투아 [FRA]는 "이 주에 표시할 자원이 없습니다."입니다(우아니 숨김).
4. **연 1회 판정 결과**: 5배속으로 주 54까지 진행했습니다.
   - 판정은 "1837년까지 끝남"입니다.
   - 우아니 기록은 `{last_judged_year 1837, rolls 1, revealed_year -1}`입니다. 이 시드의 1837년 값 0.382가 0.10 이상이라 발견되지 않았습니다.
   - 플랑드르는 여전히 비어 있습니다.
5. **저장과 불러오기**: 저장 버튼으로 저장(298,186바이트)하고 3주 진행한 뒤 불러오기 버튼으로 다시 열었습니다.
   - 주 54, 조작국 프로이센으로 돌아왔습니다.
   - 우아니 기록이 저장 때와 같습니다(재추첨 없음).
   - 바덴 읽기 전용 상세가 그대로 열려 있고, 라인 주 표시도 같습니다.

이 시드에서는 1837~1847년에 발견되지 않고, 계산상 1848년에 처음 발견됩니다. 발견 화면 전환은 시드 42 시험과 R1 실제 창 확인으로 보았습니다.

### 2.4 OFF와 빠른 시험

OFF는 `eccbb2c`와 해시·저장 바이트가 같습니다. 빠른 시험은 1,804개 통과, 실패 0입니다(6절).

## 3. 미검증과 남은 문제

- **미검증**: Windows 실제 창, 패키징, 1,000주 장기 실행.
- **TODO(balance)**: 우아니 연 확률 0.10은 되돌릴 수 있는 시험판 가정값이며, 역사 자료도 최종값도 아닙니다.
- **보류**: 자원 색 렌즈, 자원 분류 체계(지금은 coal·salt·wheat·copper·manganese 키만 있음), 다른 시대, 출시.
- **읽기 전용 주 판정**: 숨은 광상이 읽기 전용 주에만 있으면 기술 제한을 판정할 소유국이 없습니다. 지금 자료에는 그런 행이 없습니다(우아니는 플레이 주이고 기술 제한 null). 나중에 그런 행이 생기면 규칙을 정해야 합니다.
- **승인 주 편성 의존**: 주 편성 승인 해시가 바뀌면 이 시험판은 켜지지 않습니다(안전하게 멈춤). 바뀐 주 편성과 자원 자료를 함께 다시 확인해야 합니다.

## 4. 독립 검수 단계 (제안)

1. 범위 확인: `git diff 1c691b8...`
   - 자원 모듈, 상세창, 검사기, 정식 자료, 시험만 바뀌어야 합니다.
   - 지도, 주 편성, 시나리오, 밸런스 자료는 바뀌지 않아야 합니다.
2. `python tools/m46_resource_check.py data/history/1836/resource_deposits.json --official`이 12/12 통과해야 합니다.
3. 행마다 출처 URL을 열어, 근거 요약과 상태(특히 "추정 지속" 표시)가 출처와 맞는지 표본으로 대조합니다.
4. 시험을 돌립니다: `pytest tests/test_m46_resource_discovery_r2_data.py tests/test_m46_resource_discovery.py`
5. OFF 대조: 1836·1957·2035 해시와 저장 바이트가 `eccbb2c`(= R1 OFF 기준)와 같은지 봅니다.
6. Windows 실제 창에서 확인합니다. `$env:ETS_M46_RESOURCE_DISCOVERY = "1"`로 켜고 `build\m2_app.py`를 실행해 1836·프로이센을 고릅니다.
   1. 라인 주와 바덴(지도 클릭)의 "자원(시험)" 탭을 봅니다.
   2. 1837년까지 진행해 판정이 "1837년까지 끝남"으로 바뀌고 플랑드르가 비어 있는지 봅니다.
   3. 저장, 진행, 불러오기 순서로 같은 표시가 유지되는지 봅니다.

## 5. 자료 입력 규격 변경점 (R1 보고서 3절에 추가)

- **주**: 1836 승인 주 편성의 주 1,295개 중 하나입니다. `--list-states`가 UID, 코드, 이름, link, 소유를 1,295줄로 출력합니다.
  - 플레이 주는 게임 주와 같아야 하고, 읽기 전용 주는 화면 표시만 합니다.
  - 상태 구역은 쓸 수 없습니다.
- **출처 자료 행**: `evidence.ref`에 URL이 하나 이상 있어야 합니다(문자열 또는 목록).
- **출처 자료의 producing 행**: `production_basis`가 필수입니다. 다른 상태에는 쓸 수 없습니다.

## 6. 커밋과 빠른 시험 결과

- 구현 커밋: `6d47f5189aaf52f321ee7b52394dff540c72e122`(자원 모듈·상세창·검사기·정식 12행 자료·시험)
- 문서 커밋: 이 보고서와 `docs/HANDOFF.md`(구현 커밋 바로 다음)
- OFF 대조: 시드 1000, AI 켬, 1836·1957·2035 각각 52·26·26주로 돌렸습니다. 시작·끝 해시, 저장·재저장 SHA, 불러온 뒤 4주 해시가 `eccbb2c`와 **모두 같습니다**(R1 보고서 2.1절 표와 같은 값).
- 빠른 시험(`-m "not slow"`, Linux, 메모리 때문에 5묶음으로 나눠 순차 실행): **1,804 통과, 70 건너뜀, 실패 0**
  - 476 통과, 33 건너뜀
  - 424 통과, 1 건너뜀
  - 411 통과, 6 건너뜀
  - 304 통과, 19 건너뜀
  - 189 통과, 11 건너뜀 (R1 67개와 R2 21개 포함)
