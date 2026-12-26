# 새 콘텐츠 모듈 만드는 법

이 문서는 2.0에서 기능을 더하는 사람(또는 AI 작업 세션)이 처음 읽는 안내서다. 구조 전체와 담당 구역은 [ARCHITECTURE.md](ARCHITECTURE.md)에 있다.

## 한눈에

| 하고 싶은 일 | 쓰는 것 | 코드가 필요한가 |
|---|---|---|
| 글자, 테마, 시나리오 목록, 일지 항목을 더한다 | 자료 묶음(JSON) | 아니오 |
| 새 규칙, 새 기록, 새 명령, 새 사건을 더한다 | 모듈(`ModuleSpec`) | 예 |
| 재화, 건물, 기술, 법, 임무를 더한다 | 아직 닫혀 있음([아래](#닫힌-종류-재화건물기술법임무)) | 담당 구역에서 표를 먼저 넓힌다 |
| 기존 규칙의 계산을 바꾼다 | 모듈이 아니라 그 규칙 파일 | 해당 구역의 일반 작업 |

제품에는 지금 켜져 있는 모듈이 **하나도 없다**. 모듈을 켜는 자리는 `SimulationCore.load_scenario(..., modules=...)`, `SimWorker(..., modules=...)`, `MainWindow(..., modules=...)`이고 시작 화면은 아무것도 넘기지 않는다. 새 모듈을 본편에서 켜는 것은 별도 승인이 필요한 결정이다.

## 가장 작은 예제

나라가 돈을 따로 떼어 두었다가 한 해가 끝나면 돌려받는 모듈이다. 실제 파일은 `tests/e01_modules/example.py`이고, 이 문서와 글자 하나까지 같은지 시험이 확인한다.

```python
"""The smallest useful content module: a country puts money aside and gets it back. Printed in docs/dev/MODULES.md."""

from game.kernel.modules import EventSpec, ModuleSpec, OrderSpec, StepSpec

FUND = ("own", "fund")


def check_save(ctx, country, args):
    if args["amount"] <= 0.0:
        return "NOTHING_TO_SAVE"
    return None if ctx.ledger.money(("treasury", country)) >= args["amount"] else "TREASURY_TOO_SMALL"


def save(ctx, country, args):
    code = str(ctx.state.country_idx_to_code[country])  # a permanent code is stored, never the row
    ctx.ledger.pay(("treasury", country), FUND, args["amount"])
    ctx.data["saved"][code] = ctx.data["saved"].get(code, 0.0) + args["amount"]


def pay_back(ctx):
    for code, amount in sorted(ctx.data["saved"].items()):
        ctx.ledger.pay(FUND, ("treasury", ctx.state.country_code_to_idx[code]), amount)
    ctx.data["saved"] = {}


def yearly(ctx):
    if ctx.week % 52 == 51 and ctx.data["saved"]:
        ctx.report("EXAMPLE_SAVINGS_PAID", countries=len(ctx.data["saved"]))
        pay_back(ctx)


SAVINGS = ModuleSpec(
    id="example.savings", version=1, title="저축 상자(예제)",
    start=lambda ctx: {"saved": {}},
    stop=pay_back,
    orders=(OrderSpec("save", {"amount": float}, check_save, save),),
    steps=(StepSpec("yearly", "country.balance", yearly),),
    events=(EventSpec("EXAMPLE_SAVINGS_PAID", {"countries": int}),),
    reasons={"NOTHING_TO_SAVE": "0보다 큰 금액이어야 합니다", "TREASURY_TOO_SMALL": "국고가 모자랍니다"},
)
```

켜고 쓰는 법:

```python
from game.content.host import module_set
from game.core.commands import ModuleCommand
from game.core.engine import SimulationCore
from tests.e01_modules.example import SAVINGS

core = SimulationCore.load_scenario("data/scenario_2035.json", seed=42, modules=module_set(SAVINGS))
core.enqueue_commands([ModuleCommand.of(0, "example.savings", "save", amount=100.0)])
core.step_week()
print(core.state.module_blocks["example.savings"]["data"])  # {'saved': {'USA': 100.0}} 같은 모양
core.close()
```

이 모듈이 공짜로 얻는 것:

- 실패하면 아무 일도 없던 것이 된다. 한 명령이나 한 주 단계가 중간에 오류를 내면 돈, 물자, 기록이 모두 원래대로 돌아간다.
- 돈이 새로 생기지 않는다. `ctx.ledger`에는 돈을 만드는 기능이 없고, 국고 배열에 직접 쓰면 `WriteDenied`로 멈춘다.
- 저장하고 이어 해도 같다. 기록은 상태 해시와 저장 파일에 들어간다.
- 플레이어와 AI가 같은 검사를 거친다. 둘 다 `ModuleCommand`이고 같은 `check` 함수가 판정한다.

## 모듈이 적는 것 (`ModuleSpec`)

| 칸 | 뜻 | 지켜야 할 것 |
|---|---|---|
| `id` | `구역.이름` | 한 번 정하면 바꾸지 않는다. 저장 파일에 적힌다 |
| `version`, `migrations` | 기록의 버전과 옛 기록을 옮기는 함수 | 기록 모양을 바꾸면 버전을 올리고 `{옛 버전: 함수}`를 더한다. 빠진 단계가 있으면 등록이 거부된다 |
| `requires`, `conflicts` | 먼저 있어야 하는 모듈, 함께 켤 수 없는 모듈 | 필요한 것이 없거나 서로 돌면 등록이 거부된다 |
| `needs` | 참조하는 정의(`"tech:tech.multistage_rockets"`) | 없는 이름이면 등록이 거부된다 |
| `kinds`, `provides` | 새로 여는 정의 종류, 가져오는 정의 | 닫힌 종류에는 더할 수 없다 |
| `writes` | 모듈이 직접 써도 되는 게임 상태 칸 | 돈, 물자, 인구, 시간, 영구 번호는 적을 수 없다 |
| `start`, `stop` | 켤 때 처음 기록, 끌 때 돌려줄 것 | `stop` 뒤에 돈이나 물자가 남으면 끄기가 거부된다 |
| `check` | 불러온 기록의 검사 | 문제를 사람이 읽을 문장으로 돌려준다 |
| `steps` | 주간 단계 하나 뒤에 붙는 일 | `after`는 `game/content/week.py`의 단계 이름 |
| `orders` | 받는 명령 | `check`는 읽기만 하고, 거부할 때 코드를 돌려준다 |
| `events` | 알리는 사건 | 이름은 모듈 이름으로 시작한다 |
| `open`, `close` | 상태 밖에 두는 것(색인 등)을 만들고 치우기 | 게임 하나에 하나씩. 저장되지 않는다([자원 규칙](#자원을-열고-닫기)) |
| `reasons` | 거부 코드를 읽을 문장 | 화면이 그대로 보여 준다 |

실행 중에 받는 `ctx`(`Context`)에는 `state`(읽기), `data`(자기 기록), `ledger`(돈·물자 이동), `week`, `random(*열쇠)`, `catalogs`(정의), `other(id)`(필요로 한 모듈의 기록, 읽기 전용), `events(종류)`(이번 주 사건), `report(...)`, `holds(조건, 나라)`가 있다.

## 꼭 지킬 것

1. **번호가 아니라 영구 이름을 적는다.** 나라는 `country_idx_to_code`, 지역은 `region_idx_to_code`, POP·건물·기업은 `game/core/owners.py`의 영구 번호를 쓴다. 행 번호는 인구가 합쳐지거나 나라가 생기면 바뀐다.
2. **주사위는 `ctx.random(...)`만 쓴다.** 같은 시드, 같은 주, 같은 열쇠면 늘 같은 값이고, 게임의 원래 난수 순서를 건드리지 않는다. 다른 모듈을 켜고 꺼도 값이 바뀌지 않는다.
3. **순서를 정렬한다.** 사전을 돌 때는 `sorted(...)`를 쓴다. 저장했다가 불러오면 순서가 달라질 수 있다.
4. **기록에는 숫자, 글자, 참·거짓, 목록, 사전만 넣는다.** NumPy 배열이나 객체는 거부된다.
5. **날짜만으로 일어나는 사건은 만들지 않는다.** `date_alone(...)`이 그런 조건을 찾아 준다. 일지 표본은 이것으로 거부한다.
6. **AI에게 지름길을 주지 않는다.** AI는 `StateSnapshot`만 읽고 `ModuleCommand`를 돌려주는 보통 함수로 만든다. 표본은 `tests/e01_modules/cooperative.py`에 있다.
7. **균형 숫자에는 `TODO(balance)`를 단다.**

## 자원을 열고 닫기

`open`은 게임 하나마다 한 번 불린다. 저장을 열 때는 **두 번**이다(불러온 게임, 그리고 한 주를 시험해 보는 사본).

- 여는 순서는 필요한 모듈이 먼저, 닫는 순서는 그 반대다. 같은 것을 두 번 닫지 않는다.
- 뒤의 모듈이나 그다음 초기화가 실패하면 이미 열린 모듈은 게임이 닫아 준다. 처음 난 오류가 그대로 알려지고, 닫다가 난 오류는 거기에 메모로 붙는다.
- 한 모듈이 `close`에서 실패해도 나머지는 닫힌다.
- **모듈이 챙길 것:** `open` 안에서 여러 개를 열다가 중간에 실패하면, 앞에서 연 것은 그 `open`이 닫고 나서 오류를 내야 한다. 게임은 돌려받지 못한 것을 알 수 없다. `close`는 오류를 내더라도 자원은 놓아야 한다.

## 자료 묶음 (코드 없는 모드)

`tests/e01_modules/pack_example.json`이 예제다. 글자, 테마, 시나리오 목록, 일지 항목을 한 파일로 더한다.

```python
from game.kernel.packs import read_pack
modules = module_set(TEXTS, CHRONICLE, read_pack("내_묶음.json"))
```

묶음은 코드를 부르거나 파일을 실행할 수 없다. 모르는 칸, 겹친 이름, 없는 기술 이름이 있으면 게임이 시작되기 전에 거부된다. 사용자가 묶음을 고르는 화면은 아직 없다(2.0-E 후속).

## 닫힌 종류: 재화·건물·기술·법·임무

이 다섯 가지는 규칙이 **크기가 정해진 표**로 들고 있다. 이름만 등록하면 아무 일도 하지 않는 재화가 생기므로, 지금은 등록 자체가 거부된다. 여는 순서는 다음과 같다.

1. 그 종류의 고정 크기를 쓰는 곳을 모두 찾는다. 재화는 `GOOD_COUNT`와 `game/core/constants.py`, 건물은 `game/core/buildings.py`, 기술은 `game/space/tech.py`, 법은 `game/politics/laws.py`와 `data/politics/laws.json`, 임무는 `game/space/missions.py`에서 시작한다.
2. 규칙과 저장이 표의 크기를 자료에서 읽게 바꾼다. 옛 저장은 새 칸을 기본값으로 채워 연다.
3. 새 항목이 실제로 만들어지고 팔리고 쓰이는 시험을 쓴다.
4. `game/content/host.py`의 `CLOSED`에서 그 종류를 뺀다.

건물 이름의 별칭은 `BUILDING_KEY_ALIASES` 한 곳에만 둔다. 법 칸은 `LAW_SLOT_*`만 쓴다.

## 아직 없는 자리

모듈로 만들려고 할 때 지금은 막히는 것들이다. 필요한 구역이 먼저 만든다.

| 없는 것 | 누가 | 이유 |
|---|---|---|
| 인구를 옮기거나 만드는 서비스 | A | 이동 기록(`game/population/movement_ledger.py`)과 함께 만들어야 인구가 보존된다 |
| 재화를 생산하는 서비스 | B | 생산은 규칙 단계(`stage5`)만의 권한이다 |
| 기업·지분의 원장 | B | 기업은 번호, 본사 국가, 자본금만 있다. `cooperative.py`는 모양만 보여 주는 표본이다 |
| 기존 시험 설정과 함께 켜기 | E | 농업·구호·조약 같은 시험 설정이 켜진 게임에는 모듈을 붙일 수 없다 |
| 화면에 새 칸을 붙이기 | E | 모듈은 `snapshot.modules`로 읽히기만 한다. 그리는 것은 UI 파일의 일이다 |

## 저장

- 모듈이 켜진 게임은 형식 번호 **9001**의 별도 저장으로 쓰인다. 보통 게임의 저장은 1.0과 바이트까지 같다.
- 같은 모듈을 켠 창에서만 열린다. 모듈이 없거나 버전이 더 새것이면 무엇이 필요한지 말하고 거부한다. 옛 버전 기록은 메모리에서 옮겨지고 파일은 그대로다.
- 1.0은 이 저장을 거부한다. 다만 1.0이 보여 주는 문장은 "M4-2.1B/C 실험 저장"이라고 잘못 말한다. 1.0은 고칠 수 없으므로 알고 있어야 한다.

## 확인하는 법

```bash
.venv\Scripts\python -m pytest tests/test_e01_kernel.py tests/test_e01_boundaries.py tests/test_e01_saves.py tests/test_e01_orders.py tests/test_e01_week.py tests/test_e01_scenarios.py tests/test_e01_modules.py tests/test_e01_window.py
```

새 모듈에는 적어도 이 시험을 쓴다. `tests/test_e01_modules.py`에 같은 모양의 시험이 있으니 표본만 바꾸면 된다.

- 켜지 않은 게임은 전과 같다(상태 해시).
- 켠 게임에서 저장하고 이어 하면 쭉 한 것과 같다.
- 거부된 명령은 아무것도 바꾸지 않는다.
- 돈의 합계가 그대로다.
- 모듈을 끄면 돌려줄 것을 모두 돌려준다.
- 기록 버전을 올렸다면 옛 기록이 열린다.

동작을 바꾸지 않는 정리 작업이라면 `tools/e01_compare.py`로 앞뒤를 비교한다. PR 제목에 `[동작 동일]`을 넣으면 CI가 Linux와 Windows에서 같은 비교를 한다.
