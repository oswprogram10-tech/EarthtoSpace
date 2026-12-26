# 구조: 엔진과 콘텐츠의 경계

2.0-E-01에서 나눈 구조와 앞으로 지킬 규칙이다. 새 기능을 만드는 법은 [MODULES.md](MODULES.md), 바꾼 내용과 확인 결과는 [보고서](../stable2_e01_report.md)에 있다.

## 층

아래층은 위층을 모른다. 시험(`tests/test_e01_boundaries.py`)이 이 방향을 지킨다. 예외 15개는 시험 안에 이유와 함께 적혀 있고, 늘어나면 시험이 실패한다.

| 층 (아래에서 위로) | 위치 | 책임 | 써도 되는 것 |
|---|---|---|---|
| 엔진 핵심 | `game/kernel/` | 주간 단계 실행, 명령 접수, 난수, 저장 봉투, 기록 버전 이관, 모듈 등록·검사, 작업 그래프, 시간 측정 | 파이썬 표준, NumPy, Numba, msgpack, zstandard뿐. 게임 이름·연도·자료 파일을 모른다 |
| 기초 | `game/core/constants.py`, `rng.py`, `errors.py`, `eras.py` 등 | 게임 전체가 쓰는 상수와 오류 | 엔진 핵심 |
| 자료 모델 | `game/core/state.py`, `commands.py`, `buildings.py`, `owners.py` 등 | 상태 배열, 명령의 모양, 영구 번호, 해시 | 위 두 층 |
| 규칙 | `game/economy`, `politics`, `population`, `space`, `diplomacy`, `history`, `geo`, `endgame` | 게임 규칙의 계산 | 자료 모델까지 |
| 조립 | `game/content/`, `game/core/engine.py`, `loader.py`, `persistence.py`, `snapshot.py` | 규칙을 엔진 핵심에 등록하고 게임 하나를 돌린다 | 규칙까지 |
| AI | `game/ai/` | 화면과 같은 `StateSnapshot`을 읽고 명령을 돌려준다 | 상태, 엔진, 저장, 조립에 닿을 수 없다(시험이 확인) |
| 그리기 | `game/renderer`, `engine1`, `surface_*` 등 | 지도와 천체 | 읽기 전용 자료 |
| 화면 | `game/ui/` | 창과 명령 보내기 | 스냅샷과 명령. 엔진을 부르는 곳은 `game/ui/worker.py` 하나(시험이 확인) |
| 시작 | `build/` | 실행 진입점과 설치판 | 전부 |

`game/engine1`은 천체 화면의 이름("엔진 1.0")이고 여기서 말하는 엔진 핵심이 아니다.

## 조립표: 어디에 무엇을 등록하나

예전에는 `engine.py`와 `persistence.py`에 손으로 쓴 분기로 흩어져 있던 것이다. 이제 한 종류에 표가 하나씩 있다.

| 표 | 파일 | 담는 것 |
|---|---|---|
| `STAGES` | `game/content/week.py` | 한 주의 단계 60개와 순서 |
| `DESK` | `game/content/orders/__init__.py` | 명령 종류마다 처리 함수 하나 |
| `BLOCKS` | `game/content/blocks.py` | 상태에 붙는 선택 기록과 해시 순서 |
| `DESK` | `game/content/saves.py` | 저장 봉투와 판정 순서 |
| `STARTS` | `game/content/starts.py` | 새 게임을 시작할 때 켜는 설정과 순서 |
| `SCENARIOS` | `game/content/scenarios.py` | 시작 화면의 시나리오 목록 |
| `facts()` | `game/content/host.py` | 모듈에게 허락하는 것(단계, 권한, 쓸 수 없는 원장, 정의 목록) |

순서가 곧 게임의 동작인 표가 많다. 순서를 바꾸면 해시가 바뀐다.

## 누가 무엇을 쓰나 (작성 원장)

규칙은 하나다. **돈, 물자, 사람은 정해진 단계만 쓴다.** 실제로 재어 만든 전체 표는 [writer_ledger.md](../e01/writer_ledger.md)에 있다(시나리오와 시험 설정 26가지를 40주씩 돌려 단계마다 앞뒤를 비교). `python tools/writer_ledger.py`로 다시 만들 수 있다.

명령이 지나가는 길도 하나다.

```
화면(플레이어) ─┐
AI ────────────┼→ 명령 목록 → 나라 순서로 정렬 → DESK가 종류별 함수 호출 → 검사 → 적용 / 거부(이유 코드)
모듈 명령 ──────┘      (game/core/engine.py)        (game/content/orders/)
```

모듈은 원장 배열에 직접 쓸 수 없다. 실행하는 동안 배열이 잠기고(`game/kernel/guard.py`), 이동은 `game/content/ledger.py`의 `pay`·`ship`·`use`로만 한다. 셋 다 새로 만들어 내는 기능은 없다.

## 권한

| 무엇을 | 누가 정하나 | 위치 |
|---|---|---|
| 경제 권한 16개(신규 건설 등) | B01 경제 체제법 | `game/politics/permissions.py`, `data/politics/economic_permissions.json` |
| 법 변경 | 법안 4단계(시험 설정) 또는 즉시 제정 | `game/content/orders/politics.py`, `game/politics/bills.py` |
| 조약 행동 | `action_block` 한 함수 | `game/diplomacy/treaties.py` |
| 플레이어만 하는 명령 | `player_only` | 각 명령 함수, 모듈은 `OrderSpec.player_only` |
| 모듈 명령 | `OrderSpec.permission`으로 위 16개 중 하나를 먼저 묻는다 | `game/content/modules.py` |

## 2.0 구역별 자리

"표본"은 시험 폴더에만 있고 제품에는 없다.

| 구역 | 지금 쓸 수 있는 계약 | 확인한 표본 | 그 구역이 먼저 만들 것 |
|---|---|---|---|
| A 인구·사회 | 지역·코호트 기록, 버전 이관, 매주 실제 인구와 합계 맞추기, 영구 POP 번호 | `households.py`: 연령 코호트 3개의 합이 매주 실제 인구와 같음. 옛 버전 기록이 새 모양으로 열림 | 인구를 옮기는 서비스(이동 기록과 함께). 문화·종교는 칸만 있고 세 시나리오의 자료가 모두 비어 있음 |
| B 경제·산업 | 돈·물자를 보존하는 이동, 모듈 자기 계좌, 권한 묻기, 플레이어·AI 같은 명령 | `cooperative.py`: 출자·배당·해산 뒤 돈 합계가 그대로 | 기업·지분·대출 원장, 생산 서비스, 재화·건물 표의 크기를 자료에서 읽기 |
| C 정치·외교·역사 | 자료로 적는 조건, 날짜만으로 생기는 사건 거부, 사건 알림, 국가별 일지 기록 | `chronicle.py`: 상태로 열리는 일지. 자료 묶음이 항목을 더함 | 선거·정당·정부 기록, 외교 관계 상태. 전쟁은 별도 모듈로 추상 상태와 비용만 |
| D 태양계 | 천체 정의(부모·크기·중력·하루 길이), 위치·소유·운영·주권을 나눈 기록, 물자 보관·소비 | `outposts.py`: 거점의 네 권리가 따로 저장되고 물자 합계가 보존. 정의 5,002개에서도 저장 크기가 늘지 않음 | 지역·천체 표에 새 거점을 실제로 넣는 일, 항로와 운항 시간 |
| E 화면·모드 | 글자·테마 정의와 옛 모양 이관, 자료 묶음 읽기·검사, 작업 그래프(순서와 상관없이 같은 결과) | `texts.py`, `pack_example.json` | 묶음을 고르는 화면, 다국어 실제 적용, 렌더러가 읽는 자료의 분리 |

### 작업 그래프의 입력과 결과

`game/kernel/jobs.py`의 `run_jobs`는 시제품이다. 제품의 주간 단계는 그대로 순서대로 실행하며 이 풀을 쓰지 않는다.

- 같은 작업 안에서는 이름과 중첩 경로가 달라도 같은 객체는 한 번만 만든다. 목록·사전·집합은 작업마다 분리한다. 배열도 작업마다 별도 헤더를 받아 `shape`, `dtype`, 중첩 레코드의 필드명을 바꿔도 다른 작업이나 저장소에 전달되지 않는다.
- 가변 원본에 대한 읽기 전용 `memoryview`는 `.obj`로 소유자를 드러낸다. 쓰기 금지 표시만 한 배열도 원본 보호에 충분하지 않다. 따라서 같은 묶음에서 읽는 **서로 다른 배열 객체마다 한 번** 불변 `bytes`에 값을 저장하고 모든 작업이 그 바이트를 공유한다. C 또는 Fortran 순서로 연속이고 최종 소유자가 내장 `bytes`이며 버퍼 전체를 쓰면 기존 바이트를 그대로 쓴다. 여러 묶음이 큰 고정 자료를 반복해서 읽는 경우 호출자가 미리 `np.frombuffer(x.tobytes(), dtype=x.dtype).reshape(x.shape)`로 만들 수 있다. 최초 변환 비용은 호출자에게 든다.
- 배열의 값·형상·자료형을 보존한다. 역방향, 간격이 있는 뷰와 겹치는 뷰는 원소 순서대로 담는다. 브로드캐스트 축은 한 번만 담아 다시 펼친다. 임의의 스트라이드, 서로 다른 뷰 사이의 물리적 공유, 원본 버퍼의 여분 영역은 계약에 포함하지 않는다. 출력이 읽기 전용이거나 원본 입력 또는 먼저 받은 출력과 메모리 범위가 겹치면 복사한다. 별도 메모리를 가진 새 쓰기 가능 배열은 그대로 넘긴다.
- 내장 컨테이너와 값의 목록은 파일 머리글에 있다. 배열은 `ndarray` 자체와 고정 폭 NumPy 자료형을 받는다. Python 객체를 담을 수 있는 객체 배열, 자료형의 `metadata`, 문자열 이외의 필드 제목, 사용자 정의 자료형과 배열의 하위 클래스는 중첩되어도 `UnsupportedValue`로 거부한다. 입력은 묶음 실행 전, 반환값은 묶음 반영 전에 검사한다. 실패한 묶음의 결과는 반영하지 않고 앞서 완료한 묶음은 유지한다.
- 호출자는 유효한 메모리 범위를 가진 배열을 주고 실행 중 저장소를 따로 수정하지 않는다. 작업은 전달받은 값만 쓰고 넘긴 출력의 소유권을 포기한다. 외부 참조, 임의 코드나 포인터 쓰기를 막는 보안 경계는 제공하지 않는다.

비용 예시로 Windows 11, Python 3.12.9, NumPy 2.2.6에서 작업자 한 명이 길이만 돌려주는 작업 8개를 실행했다. 예열 뒤 14회 중앙값과 별도로 측정한 `tracemalloc` 최고 증가량이다. `float64` 100만 개를 담은 가변 배열 하나는 R2의 0.034 ms에서 1.897 ms로 늘었고 8.008 MB를 썼다. 같은 크기의 불변 버퍼는 0.074 ms, 0.008 MB였다. 작은 배열 2,000개는 작업마다 헤더를 준비하는 비용까지 들어 18.777 ms에서 71.994 ms로 늘었다. 반복해서 읽을 자료는 가능하면 큰 불변 배열로 모은다. 이 수치를 주간 게임 처리 시간으로 해석할 수 없다.

## 파일 소유권과 동시에 할 수 있는 일

| 구역 | 혼자 고치는 곳 | 먼저 알려야 하는 곳(공용) |
|---|---|---|
| A | `game/population/`, 새 파일 `game/content/orders/people.py` | `game/core/state.py`, `game/content/week.py` |
| B | `game/economy/`, `game/content/orders/economy.py` | `game/core/constants.py`, `game/core/buildings.py`, `game/content/ledger.py` |
| C | `game/politics/`, `game/diplomacy/`, `game/history/`, `endgame/`, `game/content/orders/politics.py`, `diplomacy.py` | `game/content/readers.py`, `data/politics/` |
| D | `game/space/`, `game/geo/`, `game/content/orders/space.py`, 천체 자료 | `game/core/loader.py`, 렌더러의 천체 목록 |
| E | `game/kernel/`, `game/content/host.py`·`modules.py`·`saves.py`, `game/renderer`, `game/ui`, `build/`, CI | 모든 표 |

- **동시에 해도 되는 것:** A~D 각자의 새 모듈과 그 시험, 자료 조사, 3D 자산, 글자 묶음. 서로 다른 파일이고 모듈끼리는 상대 기록을 읽기만 한다.
- **한 번에 한 사람만:** `state.py`의 배열 추가, `week.py`의 순서, `saves.py`, 닫힌 종류를 여는 일(재화·건물·기술·법·임무). 저장 형식과 해시가 걸려 있다.
- **먼저 끝나야 하는 것:** B의 기업 원장 → C의 기업 규제법, D의 기업 우주 사업. A의 인구 이동 서비스 → D의 정착, C의 이민법.

## 남아 있는 빚

지금 동작을 바꾸지 않으려고 그대로 둔 것이다.

- 위쪽을 부르는 예외 15개(위 시험의 목록).
- 함수 안에서 늦게 부르는 것까지 세면 모듈 67개가 한 덩어리로 서로 돈다(전에는 83개). 불러올 때의 순환은 35개에서 0개가 됐다.
- 시험 설정들이 "다른 설정이 켜져 있으면 거부"하려고 이름을 손으로 적은 목록이 아홉 파일에 있다: `power_rules.py`, `delivery_settlement.py`, `settlement.py`, `settlement_power.py`, `resource_discovery.py`, `belgium_pilot.py`, `civil_journal.py`, `relief_pilot.py`, `save_kind.py`.
- 새 배열을 더할 때 손으로 고칠 곳이 아직 있다: `snapshot.py`, `independence.py`(새 나라), `state_diff.py`(화면).
- 거부된 긴급 교역로 명령이 긴급 표시를 남기는 1.0의 동작(`tools/repro/f04_emergency_flag.py`).
