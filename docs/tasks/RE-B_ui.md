# RE-B 주 분할·이름 변경 화면 (M4-1-REGION-EDIT-01)

## 목표
플레이 중 플레이어가 자국 지상 주를 (1) 프로빈스 체크리스트 또는 (2) 지도에서 프로빈스를 찍어 골라
분할하고, 원래 주·새 주의 표시 이름을 정하거나 나중에 바꾸는 화면을 만든다.

## 계약 (다른 워커가 동시에 구현 중, 바꾸지 말 것)
- 명령: `game/core/commands.py`의 `SplitRegionCommand`, `RenameRegionCommand` (필드 그대로 사용).
  `region_uid`, `province_uids`, `expected_province_uids`는 영구 uid(snapshot의 `region_uids`, `province_uids`).
- 가능 여부·사유: `game/geo/region_edit.py`의 `split_support(view, country_id, region_uid)`,
  `rename_support(...)`, `normalize_region_name(raw)`, `REASON_TEXT_KO`. 지금은 `NotImplementedError`이므로
  테스트에서는 이 함수들을 monkeypatch해서 쓴다. 실제 구현은 병합 후 연결된다.
- 명령 전송: 반드시 `SimWorker.enqueue_command(cmd)` (UI→SimWorker→결정론적 명령 큐). UI가 상태를 직접 고치면 안 된다.
- 거절 결과: 기존 `_report_player_rejections` 경로로 `REGION_EDIT_<코드>` 사유가 온다. 사용자에게
  `REASON_TEXT_KO[코드]`로 보여 준다.

## 고칠 파일
- 새 파일 `game/ui/panels/region_edit_dialog.py` (분할 대화상자: 프로빈스 체크리스트, 원래 주/새 주 이름 입력,
  실행 버튼; 이름 변경 대화상자)
- `game/ui/panels/region_inspector.py` (선택한 주에 "주 분할"·"이름 변경" 버튼; 불가하면 버튼 비활성 + 사유 표시)
- `game/ui/main_window.py` (지도 선택 모드: 분할 대화상자가 열려 있을 때 지도에서 찍은 프로빈스가 체크리스트에
  토글되도록 연결. 기존 지도 피킹 신호를 재사용)
- `game/ui/worker.py`의 사유 한국어 표시 부분만 (필요하면). 다른 워커가 같은 파일에 한 줄
  (`self._core.set_player_country(...)`)을 넣으니 그 근처는 건드리지 말 것.
- 새 테스트 `tests/test_region_edit_ui.py` (그리고 `tools/ci_tests.py`의 `UI` 목록에 이 파일 추가)

## 구현 결정
1. 체크리스트에는 그 주가 **지금** 가진 프로빈스만 보인다. 선택 0개 또는 전부 선택이면 실행 버튼 비활성과 이유.
2. 대화상자를 연 시점의 프로빈스 전체 목록을 `expected_province_uids`로 넣는다.
3. 1957/2035(프로빈스 지도 없음)에서는 "주 분할" 버튼을 비활성화하고 `REASON_TEXT_KO["NO_GEOGRAPHY"]`를 툴팁과
   라벨로 보여 준다. 이름 변경은 자국 지상 주면 가능.
4. 이름 입력은 `normalize_region_name`으로 미리 검사해 문제를 표시하되, 최종 판단은 엔진이 한다.
5. 다른 나라 주·우주 거점에서는 두 버튼 모두 비활성 + 사유.
6. 분할 성공 후 지도와 패널이 새 주를 보여 주도록 기존 스냅샷 갱신 흐름을 따른다(새 경로를 만들지 말 것).

## 건드리지 말 것
`game/core/`, `game/geo/`, `game/politics/`, `data/`, `game/renderer/`의 지도 데이터·셰이더,
`ReleaseRegionCommand`를 쓰는 정치 패널의 해방 흐름, 기존 테스트 파일.

## 완료 확인
- `tests/test_region_edit_ui.py` (offscreen Qt): 체크리스트 선택→`enqueue_command`에 정확한 `SplitRegionCommand`
  (영구 uid, expected 목록, 한글 이름) 전달, 0개/전부 선택 시 비활성, 1957/2035 사유 표시, 이름 변경 명령 전달,
  타국 주 비활성, 지도 피킹 토글.
- UI 테스트: `QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a <py> tools/ci_tests.py ui` 통과.
- 실제 창에서의 확인은 이 환경에서 불가하면 "미검증"으로 보고.
