# RE-C 주 분할·이름 변경 독립 검증 테스트 (M4-1-REGION-EDIT-01)

## 목표
구현(RE-A)과 따로, 계약만 보고 끝에서 끝까지(엔진 수준) 검증 테스트를 쓴다. 구현은 하지 않는다.

## 계약
- 명령: `game/core/commands.py`의 `SplitRegionCommand`, `RenameRegionCommand`.
- `game/geo/region_edit.py`의 사유 코드와 함수 서명. 엔진 거절 사유 문자열은 `REGION_EDIT_<코드>`.
- 엔진: `SimulationCore`에 `set_player_country(cid)`가 생긴다(기본 -1 = 플레이어 없음, 이때 두 명령은 모두
  `REGION_EDIT_NOT_PLAYER`로 거절). 명령은 `core.enqueue_commands([...])` 후 `core.step_week()`로 처리.
  거절 기록을 읽는 방법은 `engine.py`의 `_reject`를 읽고 맞춰라.
- 지금 `region_edit.py`는 `NotImplementedError`다. 테스트는 구현이 병합되면 통과해야 하고, 지금은 그 이유로만
  실패해야 한다. 지금 실행해서 **수집 오류 없이** 실패 이유가 `NotImplementedError` 또는 미구현 엔진 처리인지 확인.

## 고칠 파일
- 새 파일 `tests/test_region_edit_e2e.py` 하나만. (헬퍼가 필요하면 같은 파일 안에)

## 시험할 것
1. 1836(`data/scenario_1836.json`)에서 플레이어 자국의, 프로빈스가 2개 이상이고 실제로 이어진 지상 주를 골라
   (선택 로직은 결정론적으로: 정렬된 uid 기준) 연결된 진부분집합을 분할.
   - 성공: 기존 region uid·내부 코드·모든 province uid 유지, 새 주만 새 uid 1개, 소유국·시장 동일,
     국가별·전체 인구 합, `total_system_money`, 재고 합 보존.
   - 새 간선이 모두 실제 지도 인접에 근거(`game/geo` 데이터의 neighbor로 검사). 가짜 LAND_RAIL 없음.
2. 한글 이름(예: "새 경기", 결합형 자모로 쓴 이름은 NFC 완성형으로 저장)으로 분할 → `save_simulation` →
   `load_simulation` → 이름·uid·province 매핑 동일 → 다음 1주 진행 성공, 저장 전후 `compute_state_hash` 같은 흐름.
3. 거절(모두 상태 해시·`next_region_uid`·`next_pop_uid` 불변, UID 소모 없음):
   타국 소유 주, 전부 선택, 0개 선택, 이 주가 아닌 프로빈스, 낡은 선택(expected 목록 불일치),
   같은 명령 두 번(두 번째 거절), 플레이어가 아닌 국가의 명령, 이어지지 않는(떨어진) 선택,
   1957(`data/scenario_1957.json`)과 2035(`data/scenario_2035.json`)의 분할(`NO_GEOGRAPHY`).
4. 이름 변경: 1836·1957·2035 자국 주 성공(한글), 타국 주 거절, 빈 이름·제어문자·너무 긴 이름 거절,
   같은 나라 중복 이름 거절. 이름 변경은 `region_idx_to_code`와 데이터 파일을 바꾸지 않음(파일 해시 비교).
5. 되돌리기/재처리: 거절된 주 다음에 올바른 명령을 보내면 정상 처리. 같은 시드·같은 명령 열을 두 번 돌리면
   `compute_state_hash` 같음.
6. 회귀: 분할·이름 변경 명령을 하나도 보내지 않은 1836/1957/2035 실행의 해시가 `tools/reference_hashes.py`의
   공식 값(있다면)과 같음 — 그 파일과 사용법을 읽고 맞춰라. 기존 해방(`ReleaseRegionCommand`) 경로의 기존 테스트는
   건드리지 않는다.

## 건드리지 말 것
`tests/` 안 이 파일 외 모든 파일, `game/` 전체, `data/` 전체, `tools/`.

## 완료 확인
- `pytest tests/test_region_edit_e2e.py --collect-only`가 오류 없이 수집.
- 지금 실행 시 실패 이유가 미구현뿐임을 보고(테스트별 표).
- 각 테스트가 위 1~6 중 무엇을 덮는지 표로 보고.
