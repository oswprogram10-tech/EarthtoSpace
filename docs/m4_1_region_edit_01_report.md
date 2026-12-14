# M4-1-REGION-EDIT-01 보고서: 플레이 중 자국 주 분할·이름 변경

- 브랜치: `claude/m4-1-region-edit-01` (기준 `origin/main` `05748f54c185fe432c515a96c29bb082a790c2df`)
- 작성: 2026-12-14, Claude Code 분석·분할·검수, 구현은 워커 3개(xingchi 장애로 이번만 Claude Sonnet 하위 에이전트)
- main 병합·배포·강제 푸시 없음. Codex 독립 검수 대기.

## 1. 무엇이 바뀌었나

| 영역 | 파일 | 내용 |
|---|---|---|
| 명령 | `game/core/commands.py` | `SplitRegionCommand`(type 12), `RenameRegionCommand`(type 13). 영구 uid만 쓴다. `ReleaseRegionCommand`와 분리 |
| 규칙 | `game/geo/region_edit.py` | 판정(`check_split`, `check_rename`, `split_support`, `rename_support`)과 적용(`apply_split`, `apply_rename`), 사유 코드 14개와 한국어 문구, 이름 정규화 |
| 분할 | `game/geo/regions.py` | `split_region`의 모든 검사를 첫 변경 앞으로 이동. `links=`(실제 인접 연결 목록), `new_name=` 인자 추가. `links=None`(해방 경로)은 기존과 바이트 동일 |
| 엔진 | `game/core/engine.py` | `SimulationCore.player_country_id`(기본 -1, SimState 밖, 해시·저장 대상 아님), `set_player_country()`, 두 명령 처리. 거절은 `REGION_EDIT_<코드>` |
| 스냅샷 | `game/core/snapshot.py` | `region_display_names`, `region_layers`, `region_node_types` (읽기 전용) |
| UI | `game/ui/panels/region_edit_dialog.py`(새), `region_inspector.py`, `main_window.py`, `worker.py` | 분할 대화상자(프로빈스 체크리스트 + 지도 클릭 토글, 원래 주·새 주 이름), 이름 변경 대화상자, 불가 사유 표시. `SimWorker.read_snapshot()`(코어 잠금), 거절 사유 한국어 상태바 표시 |
| CI | `.github/workflows/ci.yml` | ui-tests 목록에 새 UI 테스트 2개 추가 |
| 테스트 | `tests/test_region_edit_core.py`(35), `test_region_edit_e2e.py`(21, 매개변수 포함 27건), `test_region_edit_ui.py`(11), `test_region_edit_ui_integration.py`(5) | 아래 2절 |

SimState에 새 배열은 없다(규칙 4 해당 없음). 데이터 파일(`data/`, `assets/maps/`), `compute_state_hash`, `tools/reference_hashes.py`, 정치 활성화 게이트, 해방 경로는 바꾸지 않았다.

### 규칙 요약
- 실행 시점에 다시 검사: 실제 플레이어 국가, 소유주, 지상 주·지도 매핑, 지금 실제 소속인 비어 있지 않은 진부분집합, 선택 당시 프로빈스 목록과 일치(낡은 선택), 이름.
- 모든 검사 후에만 변경. 거절 시 상태·`next_region_uid`·`next_pop_uid` 불변(UID 소모 없음). 예상 못 한 예외는 백업으로 복원.
- 기존 region uid·내부 코드·모든 province uid·소유국·시장 유지. 새 주만 새 uid 1개.
- 연결: 새 주의 프로빈스와 지도에서 실제로 맞닿은 지역에만 LAND_RAIL(같은 나라 1,000,000 / 다른 나라 200,000, 거리/600km 주). 가짜 부모 링크 없음. 새 해상 간선은 만들지 않음. 기존 간선은 삭제·재번호 없음. 실제 근거가 사라지면 `CONNECTION_LOSS`. 떼는 쪽·남는 쪽이 육지로 한 덩어리가 아니면 `DISCONNECTED`.
- 보존이 불확실하면 전체 거절(`UNCERTAIN_STATE`, 구체 항목 표시): 이 주의 운송 중 화물(출발·도착), 건설 대기열, 활성 교역로, 리스, 독립 위기, 미션, 발사·궤도 연결. 인구·현금·재고·건물·지역 법 예외는 기존 분할 규칙으로 보존·승계.
- 이름: `strip` → NFC → 빈 이름·40자 초과·제어/줄바꿈/탭·서로게이트·미정의·방향 제어·0폭 문자 거절, 같은 나라 중복 거절. `region_display_names`만 바뀐다. 이름은 해시에 들어가지 않고 저장 파일에는 들어간다.
- 1957/2035: 프로빈스 지도가 없어 분할은 `NO_GEOGRAPHY`(화면에 사유 표시), 자국 지상 주 이름 변경은 지원.

## 2. 어떻게 확인했나

| 확인 | 결과 |
|---|---|
| 빠른 테스트 전체 (`pytest -m "not slow"`, offscreen + xvfb, Linux 클라우드) | 851 통과, 3 건너뜀(실제 창/GPU 전용), 0 실패. 기준(`163c244`, main + 계약) 754 통과 → 새 테스트 97건. `docs/m4_1_region_edit_01/fast_tests_summary.txt` |
| 공식 해시 7건 (`tools/reference_hashes.py --check`) | main `05748f5`와 이 브랜치가 7건 모두 같은 해시. `docs/m4_1_region_edit_01/reference_hashes_*.json`. 그중 MISMATCH 3건은 main에서도 같음(기존 Linux 해시 차이, 이번 작업과 무관) |
| 1836 분할 성공 (동프로이센 프로빈스 2301 등) | 인구(국가별·전체)·인구 현금·재고·`total_system_money`·건물 수 보존, uid·코드·소유·시장 유지, 새 간선이 모두 실제 지도 인접에 근거 |
| 거절 14종 | 모든 사유 코드별 시험, 거절 시 SimState 전체 필드 지문·해시·UID 카운터 불변 |
| 한글 이름 저장→불러오기→다음 주 | 이름(NFC)·uid·프로빈스 매핑·해시 동일, 다음 틱 정상 |
| 타국/전부/없음/미지원/낡은 명령/같은 명령 두 번/플레이어 아님 | 모두 거절, 상태 불변 |
| 되돌리기 | 분할 도중 예외를 일부러 내도 상태·UID·이름·기록 복원, 이어서 정상 분할 가능 |
| 재처리·결정론 | 거절 뒤 올바른 명령 정상 처리, 같은 시드·같은 명령 열 해시 동일 |
| 해방 경로 | 1836 시드 42에서 해방 분할 3회 후 상태 지문·해시가 변경 전 코드와 같음 |
| 실제 UI(offscreen) | 실제 규칙으로 1836 GBR 노섬브리아 프로빈스 1237 분할 → 틱 → 스냅샷·인스펙터에 한글 이름 반영. 세인트헬레나 떨어진 선택은 엔진 거절 + 한국어 사유. 1957/2035 분할 버튼 비활성 + 사유, 이름 변경 반영 |
| 1836 전체 단일 프로빈스 분할 | 프로빈스 2개 이상 79개 주, 742건: 허용 455, DISCONNECTED 272, CONNECTION_LOSS 15 |

## 3. 검수에서 고친 것
- RE-B: UI 스레드가 `worker._core`를 잠금 없이 읽던 것 → `SimWorker.read_snapshot()`(코어 잠금, 순서 `_core_lock` → `_control_lock`).
- RE-A: 되돌리기 안전망 시험 추가, 복원 시 백업과 배열 공유 제거, 지도 폴더 탐색을 시나리오 로더와 같은 함수로.
- RE-C: 바다 프로빈스(-1)를 마지막 주로 읽던 테스트 장부 버그 수정(Claude Code 직접, `b4034a2`. 검사 기준은 그대로).
- 병합: `worker.py`에서 잠금 구조와 `set_player_country` 줄 충돌을 수동 해결.
- 실제 규칙과 UI를 함께 도는 통합 테스트가 없어 추가 작업(RE-B2)으로 보강.

## 4. 남은 문제 · 미검증
1. **미검증**: 실제 창(Windows)에서의 화면 배치·지도 클릭 느낌, 패키징(EXE), 1,000주 장기 실행과 분할 후 장기 안정성. 이 환경은 Linux offscreen.
2. ~~지도 클릭 선택이 직전 hover 프로빈스를 써서 어긋날 수 있음~~ → **해결(후속 커밋)**: 지구본이 클릭 지점의 프로빈스를 `province_clicked` 신호로 직접 알리고, 분할 대화상자가 열려 있으면 그 프로빈스만 토글한다(선택된 주는 바뀌지 않음). 회귀 테스트 `tests/test_globe_widget.py::test_click_reports_the_province_under_the_click_not_the_hovered_one`(옛 코드에서 실패 확인), `tests/test_region_edit_ui.py::test_map_picking_toggles_provinces`(hover와 클릭이 다른 경우 포함). 빠른 테스트 852 통과·3 건너뜀·0 실패. 실제 Windows 창 클릭은 미검증.
3. 분할 대화상자는 `DISCONNECTED`·`CONNECTION_LOSS`·`UNCERTAIN_STATE`를 미리 알려 주지 않고, 실행 후 엔진 거절 사유로 보여 준다(사전 검사는 빈 선택·전부 선택·이름만).
4. 보수적 거절: 교역로·운송 중 화물·건설 대기열 등이 걸린 주는 분할할 수 없다. 실제 보존 규칙을 만들면 완화할 수 있다.
5. 지도 폴더는 출하 기본값(`assets/maps/earth`, 시나리오 폴더 `data/`)을 가정한다. 다른 `geo_dir`을 쓰는 사용자 시나리오는 uid·map_id 불일치로 `NO_GEOGRAPHY`가 된다(잘못된 지도를 쓰지는 않음).
6. 이름은 `compute_state_hash`에 들어가지 않는다(공식 해시 불변을 위해). 이름만 다른 두 상태의 해시는 같다.
7. 면적 비례로 나눈 인구 코호트는 내림으로 새 주 쪽이 0명인 코호트가 생길 수 있다(총합 보존, 해방 경로와 같은 기존 규칙).
8. 새 주에는 해상 간선을 만들지 않는다(남는 주와 육지로 이어져 접근성 유지). 항구를 새 주에 따로 두려면 별도 작업.

### TODO(balance)
- `game/geo/region_edit.py` `MAX_NAME_LEN = 40` (주 이름 최대 글자 수)

## 5. 독립 검수(Codex)용 안내
- 검수 대상: 브랜치 `claude/m4-1-region-edit-01`, 이 보고서와 함께 커밋된 SHA(푸시 후 `git log -1`).
- 기준 비교: `git diff 05748f54c185fe432c515a96c29bb082a790c2df..HEAD`
- 재현 명령(저장소 루트, Linux):
  - `QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a python -m pytest -m "not slow"`
  - `python -m pytest tests/test_region_edit_core.py tests/test_region_edit_e2e.py tests/test_region_edit_ui.py tests/test_region_edit_ui_integration.py`
  - `python tools/reference_hashes.py --check` (main과 같은 출력이어야 함)
- 작업 카드: `docs/tasks/RE-A_core.md`, `RE-B_ui.md`, `RE-C_verify.md`
- 미검증 항목은 4절 1번.
