# RE-A 주 분할·이름 변경 핵심 로직 (M4-1-REGION-EDIT-01)

## 목표
`game/geo/region_edit.py`의 계약(뼈대)을 구현하고, 엔진이 `SplitRegionCommand`·`RenameRegionCommand`를
결정론적 명령 큐로 처리하게 한다. 계약의 함수 이름·인자·반환 형태·사유 코드는 바꾸지 않는다
(꼭 필요하면 멈추고 질문).

## 고칠 파일
- `game/geo/region_edit.py` (계약 구현)
- `game/geo/regions.py` (`split_region`)
- `game/core/engine.py` (명령 처리, 플레이어 국가)
- `game/core/snapshot.py` (`region_display_names` 튜플 추가, UI 읽기용)
- `game/ui/worker.py`는 **딱 한 줄 범위만**: SimWorker가 매 틱 `self._core`에 현재 플레이어 국가를 알려 주는 호출
  (아래 2번). 그 외 UI 파일은 건드리지 말 것.
- 새 테스트: `tests/test_region_edit_core.py`

## 구현 결정
1. **split_region 원자화**: 현재 `split_region`은 검사 일부(`unknown` 필드 검사 등)를 상태 변경 뒤에 한다.
   모든 검사를 변경 전에 끝내거나, 복사본에 준비(stage)한 뒤 한 번에 반영(commit)하게 바꾼다.
   거절되면 상태가 바이트 단위로 같아야 하고 UID(`next_region_uid`, `next_pop_uid`)도 소모하지 않는다.
   **성공 경로의 결과는 기존과 바이트 단위로 같아야 한다** (기존 해방 경로·기존 테스트·공식 해시 불변).
2. **플레이어 국가**: 엔진은 플레이어를 모른다. `SimulationCore`에 `player_country_id`(기본 -1, SimState 밖,
   해시·저장 대상 아님)와 `set_player_country(cid)`를 둔다. SimWorker(`game/ui/worker.py`)는 틱마다
   `self._core.set_player_country(p_cid)`를 부른다. 분할·이름 변경 명령은 `cmd.country_id == player_country_id`
   일 때만 처리(-1이면 모두 `NOT_PLAYER` 거절). AI는 이 명령을 만들지 않는다.
3. **가짜 LAND_RAIL 금지 (플레이어 분할 경로)**: `split_region`에 연결 방식을 고르는 인자를 추가한다.
   - 기존 해방 경로(`independence.py`, `regions.py`의 `release_provinces` 계열)는 **지금 동작 그대로**
     (기존 부모-자식 LAND_RAIL 링크 포함). 해방 경로는 이번 작업 범위가 아니다.
   - 플레이어 분할은 실제 지도 인접(`game/geo/schema.py`의 `neighbor_ptr/neighbor_idx`, 해역 노드 규칙은
     `game/geo/transport.py`와 같은 규칙)에서 나온 연결만 만든다. 새 주와 실제로 맞닿은 지역에만 링크.
   - 분할로 기존 간선의 실제 근거(맞닿음)가 사라지면 `CONNECTION_LOSS`로 거절(간선 삭제·재번호 금지).
   - 새 주와 남는 주는 각각 실제 육상 인접으로 이어져 있어야 한다. 아니면 `DISCONNECTED`.
   - 지도 인접 데이터를 런타임에 얻을 수 없는 시나리오(1957, 2035: 프로빈스 없음)는 `NO_GEOGRAPHY`.
4. **보존이 불확실하면 전체 거절**: SimState의 모든 필드 중 region 번호·region uid·province를 참조하는 것을
   전수 조사해 목록을 만든다(테스트에 목록을 고정해 새 필드가 생기면 테스트가 실패하게). 각 항목을
   (a) 기존 규칙으로 정확히 보존·승계됨 또는 (b) 불확실 → `UNCERTAIN_STATE`(어떤 항목인지 한국어 detail)
   로 분류한다. 최소 후보: 운송 중 화물/에스크로(목적지·출발지), 건설 대기열, 교역로(origin/dest region),
   리스 조약, 독립 위기, 진행 중 미션 발사장, 지역 법 예외, 앵커 없는 건물(부모에 남는 규칙이 확실한지),
   POP 분할, 정치 권리, 재고, 현금. 해당 항목이 실제로 있을 때만 거절하고 없으면 통과.
5. **ID**: 기존 region uid·내부 코드(`region_idx_to_code`)·모든 province uid 유지. 새 주만 새 uid.
   소유국·시장 유지.
6. **이름**: `normalize_region_name` = `strip()` → `unicodedata.normalize("NFC")` → 검사
   (빈 문자열, `MAX_NAME_LEN` 초과, 제어문자·줄바꿈·탭, 서로게이트, 비문자(Cn), 양방향 제어문자
   U+202A~202E·U+2066~2069, 0폭 문자 U+200B~200D·U+FEFF 거절). 한글·한자·라틴 등 일반 문자는 허용.
   같은 나라의 다른 주와 정규화 후 이름이 같으면 `DUPLICATE_NAME`. 이름은 `region_display_names`만 바꾼다
   (`region_idx_to_code`, 시나리오/역사 데이터 불변). 분할 시 이름이 비면 기존 `"{부모} (분할)"` 규칙.
7. **엔진**: `engine.py`의 명령 처리부에 두 명령을 추가. 거절은 기존 `_reject(cmd, f"REGION_EDIT_{code}")`.
   성공 시 `last_week_events`에 이벤트(dict) 추가. 같은 주에 같은 명령이 두 번 오면 두 번째는
   `STALE_SELECTION` 또는 `FOREIGN_PROVINCE`로 거절되어야 한다.
8. 이름 변경은 해시에 넣지 않는다(기존 `compute_state_hash` 불변). 이 사실을 보고에 적어라.

## 건드리지 말 것
`data/` 전체(시나리오·역사·지도), `game/politics/independence.py`의 동작, `ReleaseRegionCommand`,
`compute_state_hash`, `tools/reference_hashes.py`와 기존 공식 해시, 정치 활성화 게이트,
`game/ui/` (worker.py 한 줄 제외), `game/renderer/`, `tests/`의 기존 파일.

## 완료 확인
- `tests/test_region_edit_core.py`: 1836에서 연결된 실제 지역 분할 성공(인구·현금·재고 합 보존, 기존 uid 유지,
  새 uid 1개), 각 사유 코드별 거절과 거절 시 상태 해시·`next_*_uid` 불변, 가짜 LAND_RAIL 없음(새 간선이 모두
  실제 인접에 근거), 이름 정규화(한글, NFC 결합형→완성형, 공백 trim, 금지 문자), 1957/2035 `NO_GEOGRAPHY`와
  이름 변경 성공, 플레이어 아닌 국가 거절, 중복 실행 거절.
- 기존 split 테스트(`tests/test_m4_2_fix_split.py`, `tests/test_m4_1_geography.py`, `tests/test_a03_geo_save.py`)
  그대로 통과.
- 빠른 테스트 전체 통과.
