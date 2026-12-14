@AGENTS.md

# EarthtoSpace (solaris-grand-strategy)

빅토리아 3 방식의 우주 개척 대전략 게임이다. 1인 개발자가 AI 코딩 도구로 만들고 있다.
사용자는 전문 프로그래머가 아니다. 보고와 질문은 쉬운 한국어로 하고, 결정이 필요하면 선택지와 추천안을 함께 제시한다.

## 먼저 읽을 것
- 현재 상태, 남은 문제, 검증 기준선: `docs/HANDOFF.md`
- 기획서: `docs/design/` (구글 문서 원본을 내보낸 사본). 기획서와 코드가 다르면 임의로 맞추지 말고 사용자에게 보고한다.
- 최근 안정화 보고서: `docs/m36_simulation_stabilization_report.md`

## 기술 스택
Python 3.12, NumPy SoA 상태, Numba `@njit` 커널, PySide6 UI, ModernGL 뷰포트, msgpack + zstandard 저장 파일.
개발 환경은 Windows 11, 저장소 루트의 `.venv`. CI는 GitHub Actions(`.github/workflows/ci.yml`: headless-tests, ui-tests, windows-packaging).

## 명령 (PowerShell, 저장소 루트에서)
- 설치: `python -m venv .venv` 후 `.venv\Scripts\python -m pip install -e ".[dev]"`
- 빠른 테스트(커밋 전 필수): `.venv\Scripts\python -m pytest -m "not slow"`
- 전체 테스트(1,000주 장기 포함, 느림): `.venv\Scripts\python -m pytest`
- 헤드리스 점검:
  - `.venv\Scripts\python tools/run_headless.py --scenario data/scenario_2035.json --weeks 400 --all-ai --seed 1000 --assert`
  - `.venv\Scripts\python tools/run_headless.py --scenario data/scenario_1957.json --weeks 260 --all-ai --seed 1000 --assert`
- 게임 실행 진입점: `build/m2_app.py`(2035·1957 시나리오), `build/m1_app.py`(M1)

## 구조
- `game/core/`: `engine.py`(SimulationCore, 주간 틱), `state.py`(SimState SoA 배열, `total_system_money`, `compute_state_hash`), `snapshot.py`(읽기 전용 StateSnapshot), `commands.py`, `loader.py`(시나리오 JSON 로드), `persistence.py`(저장/불러오기), `constants.py`, `buildings.py`(건물 건설 비용·기간·자재), `rng.py`(SplitMix64), `state_diff.py`(UI용)
- `game/economy/`: `market.py`(시장 청산·교역로·관세), `logistics.py`(경로·회합 주기), `escrow.py`(운송 중 화물), `infrastructure.py`(전력·방열·생명유지 4단계), `orders.py`, `production.py`, `accounting.py`
- `game/space/`: `missions.py`(발사·신뢰도·마일스톤), `leases.py`(적도 발사장 리스), `tech.py`
- `game/politics/`: `laws.py`, `interest_groups.py`, `independence.py`(독립 2축과 위기)
- `game/population/`: `lifecycle.py`(출생·사망·세대), `baskets.py`, `qualifications.py`
- `game/ai/`: `controller.py`(계층별 실행 주기), `layers.py`(L1~L4 판단), `profiles.py`, `l5_hook.py`
- `game/ui/`, `game/renderer/`: PySide6 화면과 ModernGL 뷰포트
- `data/`: `m1_scenario.json`, `scenario_2035.json`, `scenario_1957.json`
- `tools/run_headless.py`: AI 전용 헤드리스 실행과 지표 출력

주간 틱 8단계(`engine.py` step_week): 1 화물 도착·에스크로 정산 → 2 전력·방열·생명유지 인프라 → 3 주문 집계(건물·인구·건설 자재) → 4 시장 청산·전략 재주문·교역로 → 5 생산 확정과 건설 능력 갱신 → 6 생명유지 판정·건설 진행 → 7 손익·임금·세금·배당 → 8 인구 생활수준·인구 변동·고용.

## 절대 깨면 안 되는 규칙
1. Numba: `@njit` 함수 안에서는 NumPy 배열과 스칼라만 쓴다. dict, list, str, 객체는 금지.
2. 결정론: 같은 시드면 `compute_state_hash()`가 같아야 한다. 순회는 정렬된 인덱스로 하고, 난수는 `game/core/rng.py` 스트림만 쓴다.
3. 보존: 돈(`total_system_money`)과 재화는 닫힌 회계다. 생성·소멸은 생산, 세금, 미션 소모처럼 명시된 원천/싱크에서만 일어난다.
4. SimState에 배열을 추가하면 `snapshot.py`, `persistence.py`(저장/불러오기), `compute_state_hash`, `independence.py`의 새 국가 추가 경로를 함께 갱신한다.
5. UI와 AI는 StateSnapshot만 읽고, 상태 변경은 Command로만 한다.
6. 법 슬롯은 `LAW_SLOT_*` 상수만 쓴다. `country_laws[c, 3]` 같은 숫자 인덱스 금지.
7. 건물 키는 데이터의 정식 키(`building.*`)를 쓰고, 별칭은 한 곳에서만 관리한다.

## 검증 원칙 (지난 검토에서 놓쳤던 것들)
- 합계만 보고 통과시키지 않는다. 우주 거점이 죽어도 지구 인구가 늘면 전체 인구는 증가한다. 거점별, 국가별로 본다.
- "생존"은 인구가 1명 이상이라는 뜻이 아니다. 거점 인구가 시작 대비 크게 떨어지면 실패로 본다.
- 2035는 AI를 켠 경우와 끈 경우 모두 400주, 장기 안정성은 1,000주까지 거점별로 확인한다. 1957은 260주 이상. 시드는 여러 개(42, 777, 1000)로 돌린다.
- 플레이어 국가는 AI가 돌지 않는다. AI를 끈 실행에서도 거점이 유지되는지 반드시 확인한다.
- AI 결과가 국가 번호 순서를 따르지 않는지, 모든 나라가 같은 주에 같은 일을 하지 않는지 확인한다.
- assert를 느슨하게 하거나(`or True` 등) 테스트를 지워서 통과시키지 않는다. 기대값을 바꿀 때는 커밋 메시지에 이유를 적는다.
- 제 환경에서 확인하지 못한 것(UI, 패키징, 성능)은 "미검증"으로 명시한다.

## 작업 방식
- 여러 파일에 걸친 작업은 먼저 계획을 짧게 보여 주고 시작한다.
- 항목 하나에 커밋 하나. 커밋 전에 빠른 테스트를 돌린다.
- 밸런스 수치는 데이터 파일이나 상수에 두고 `TODO(balance)`로 표시한 뒤, 보고서에 목록으로 남긴다.
- 마일스톤이나 큰 수정이 끝나면 `docs/`에 보고서를 쓰고 `docs/HANDOFF.md`의 상태와 남은 문제를 갱신한다.
- 보고는 "무엇이 바뀌었나 → 어떻게 확인했나(수치) → 남은 문제" 순서로, 사용자가 이해할 수 있게 쓴다.

## 오픈코드 병렬 위임 (2026-12-14 사용자 지시)
코드·문서를 바꾸는 명령은 Claude Code가 직접 구현하지 않고, 나눠서 오픈코드 워커에게 병렬로 맡긴 뒤 검수한다.
1. **분석**: 명령을 읽고 관련 코드와 `docs/HANDOFF.md`를 확인한다. 기획서와 다르거나 모호하면 워커를 띄우기 전에 사용자에게 묻는다.
2. **분할**: 서로 파일이 겹치지 않는 작업으로 나눈다. 공통 파일(`state.py`, `snapshot.py`, `persistence.py`, `commands.py`, `engine.py`)과 주간 틱 통합은 한 작업에만 준다. 나눌 수 없으면 워커 1개에 맡긴다.
3. **지시문**: 작업마다 `docs/tasks/<작업ID>.md`를 쓴다. 목표, 고칠 파일, 건드리지 말 것, 구현 결정, 완료 확인(실행할 명령과 기대 수치)을 적는다.
4. **실행**: `tools/opencode_worker.sh <작업ID> docs/tasks/<작업ID>.md`를 작업마다 백그라운드로 띄운다. 워커마다 별도 worktree(`../wt-<작업ID>`)와 브랜치(`task/<작업ID>-opencode`)를 쓴다. 모델은 `xingchi/gpt-6.1-sol`, 동시 워커는 기본 4개, 최대 5개다.
5. **검수**: 끝난 워커마다 diff 전체를 읽고, 지시문의 완료 확인을 직접 다시 실행하고, 위 "절대 깨면 안 되는 규칙"과 "검증 원칙"으로 본다. 워커 보고만 믿고 통과시키지 않는다. 불합격이면 이유를 적어 같은 worktree에서 워커를 다시 돌린다(최대 2회). 그래도 안 되면 사용자에게 보고한다.
6. **병합**: 합격한 브랜치를 하나씩 작업 브랜치에 병합하고, 병합할 때마다 빠른 테스트를 돌린다. 끝나면 worktree를 지운다.
7. **보고**: 작업별로 "무엇이 바뀌었나 → 어떻게 확인했나(수치) → 남은 문제"를 쓴다.

- 질문에 답하기, 조사, 상태 확인은 Claude Code가 직접 한다. 검수 중 발견한 몇 줄짜리 수정도 직접 고칠 수 있지만, 보고에 그렇다고 적는다.
- 클라우드 세션의 테스트: `.venv`(Python 3.12)를 만들고 CI와 같은 시스템 라이브러리를 설치한 뒤 `QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a .venv/bin/python -m pytest -m "not slow"`로 돌린다.
