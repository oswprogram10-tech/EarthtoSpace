# ETS-M4-SPLIT-STATE-01-FIX-01 보고서 (저장 복원 시 지도·레이어 교체, 표본 결정적 생성)

- 기준 후보: `e8e71367a4eee001dc8800a11d6a7f2824e37c8f` (브랜치 `claude/ets-m4-split-state-01`)
- 구현: OpenCode 워커(xingchi)가 계속 응답하지 않아("gpt-6.1-sol is not supported") Claude Code가 직접 구현했다.
- 원격 푸시, PR, 병합, 배포는 하지 않았다.

## 무엇이 바뀌었나

### P1: 불러온 게임의 지도로 화면을 바꾸거나, 바꿀 수 없으면 거절한다
- **지도 식별(`game/ui/map_identity.py`, 새 파일).** 저장 안에 든 지도 정보(map_id와 지도 표의 지문 `geo_static_hash`)를 다시 계산해 확인한다. 그 값을 **등록된 자산**과만 맞춘다. 저장 파일 이름이나 저장 안의 경로로 디스크 자산을 열지 않는다.
  - 공식 지구 지도는 항상 등록돼 있다.
  - 합성 표본 지도는 후보 스위치(`ETS_SPLIT_STATE_CANDIDATE=1`)가 켜져 있을 때만 등록된다.
  - 지도가 없는 게임(1957, 2035)은 "지도 없음"으로 본다.
- **교체 전에 거절(`game/ui/worker.py`).** 불러오기 검사 단계에서 지도를 식별한다. 다음 경우에는 현재 게임을 바꾸기 전에 이유와 함께 거절하고, 현재 게임(코어 객체, 상태 해시, 주차)은 그대로 둔다.
  - 스위치가 꺼진 상태의 합성 저장
  - 등록되지 않은 지도의 저장
  - 지도 지문이 맞지 않는 저장
- **지도와 레이어를 따로 판단(`game/ui/main_window.py`).**
  - 지도 키는 (종류, 지도 지문)이다. 이 키가 바뀌면 지구본을 새로 만들고, 이전 지구본의 GL 자원(`release_gpu`)을 같은 전환 안에서 해제한다. 지구본을 보던 중이면 새 지도로 다시 보여 준다.
  - 레이어 키는 (등록된 레이어 파일, 시나리오)이다. 지도가 같아도 레이어 키가 바뀌면 인스펙터 레이어만 바꾼다.
  - 같은 지도를 다시 불러오면 지구본 객체와 카메라를 그대로 두고, 선택한 지역을 **영구 UID**로 다시 찾아 유지한다(번호가 달라져도 따라간다). 없으면 첫 지역으로 돌아가고 강조를 지운다.
  - 국가 독립은 기존대로 `scenario_meta_changed`만 보낸다. 지도 식별 신호는 보내지 않으므로 지구본, 카메라, 선택이 바뀌지 않는다(회귀 시험 추가).
  - 열려 있던 분할·이름 변경 대화상자는 다른 게임이 들어오면 닫는다.
- **경로 기반 함수 제거(`game/ui/split_state_candidate.py`).** `layer_path_for`, `globe_geo_dir`, `load_layer_for`를 없애고 `layer_key_for_identity`, `load_layer_for_identity`로 바꿨다. 레이어는 저장소에 등록된 파일만 연다.

### P2: 합성 표본을 플랫폼과 무관하게 같은 바이트로 생성
- 표본 PNG를 Pillow 없이 무압축(stored) deflate 블록으로 직접 쓴다. 그래서 Pillow 버전(예: Windows 12.1.1)이 바뀌어도 바이트가 같다. 픽셀은 이전과 같다.
- JSON은 모두 `newline="\n"`으로 쓴다. `.gitattributes`에 `data/candidates/** -text`를 추가해 체크아웃할 때 줄바꿈이 바뀌지 않게 했다.
- PNG 파일 해시를 기록한 `earth_geo.json`의 sha 줄만 바뀌었다. 공식 지도·도형·해시는 건드리지 않았다(`git diff e8e7136 -- assets data/scenario_*.json game/core game/geo` 결과 비어 있음).

## 시험 변경
- `tests/test_ets_m4_split_state_01.py::test_candidate_is_off_by_default`: 경로 기반 레이어 API가 지도 식별 기반으로 바뀌어, 같은 내용(스위치를 끄면 레이어도 합성 지도도 없음)을 새 API로 확인하도록 고쳤다. 기대 내용은 느슨해지지 않았다.
- `tests/test_ets_m4_split_state_01_fix01.py`(새 파일, 16개): 모든 시험이 실제 Worker 복원 입구(`SimWorker._try_load`)를 거친다.
  - 1836 ↔ 합성(ON): 지구본 재생성(4755 ↔ 36 프로빈스), 이전 렌더러 해제, 피킹 표가 새 지도와 일치, UID 4 [분쟁], 1836 복귀 시 "다국 혼합 도형"
  - OFF 합성 거절: 현재 게임(코어 id, 상태 해시, 주차), 지구본, 레이어 불변
  - 미등록 지도 거절(ON/OFF)
  - 같은 지도 복원: 지구본, 카메라, 레이어 유지, 선택을 UID로 유지
  - 지도 없는 게임(1957/2035)은 공식 지구 지도를 그리므로, 지구본 객체는 유지하고 표지·지구본 보기만 정리한다. 이것은 기존 계약(`tests/test_m4_2_fix_load_meta.py`)이다. 지구본 재생성은 "실제로 그리는 지도(`drawn_map_key`)"로 판단하고, 선택 유지는 "게임 지도(`map_key`)"로 판단한다.
  - 독립(메타만 갱신): 지구본, 카메라, 선택, 식별, 레이어 유지
  - 같은 지도에 레이어만 바뀌는 경우: 지구본·카메라는 유지, 레이어만 교체·복귀
  - 합성 UID 4: 같은 줄에 "[분쟁]"과 "플레이 주 없음", 요약 "플레이 주 없음 — 분쟁 1"이 함께 표시된다. 공식 1836으로 돌아온 뒤에는 레이어와 라인란트 표시에 SYN_, C000, C001, [분쟁]이 없다.
  - 1957/2035 복원(ON/OFF)과 1836 복귀
  - 스위치를 끈 채 합성 시나리오로 시작하면 지구본을 만들지 않는다
  - 바이트 재현(Pillow 인코딩 금지 상태에서 4개 파일 바이트 일치)
  - PNG 무결성(청크 CRC, JSON에 기록된 sha256, `load_geo(check_pixels=True)`, 픽셀 일치)
  - JSON 무결성(CR 없음, 파싱, 엄격 지도 파서 통과)
- 거절 경고창(QMessageBox)은 시험에서만 무력화했다. 이유는 load_failed 신호로 확인한다.

## 어떻게 확인했나 (클라우드 Linux, Python 3.12.3, NumPy 2.2.6, Numba 0.68.1)
- FIX-01 시험: `pytest tests/test_ets_m4_split_state_01_fix01.py`에서 16개 통과. 기존 후보 시험 11개와 M4-2 불러오기 메타 시험도 통과.
- 빠른 전체 시험(`-m "not slow"`, 단독 실행): 891 통과, 3 건너뜀, 실패 0.
  - 첫 실행에서 실패 2건이 나왔다.
    - (a) M1 앱 틱 시간 검사: 해시 실행과 동시에 돌린 CPU 경합 때문이다. 단독 실행에서 통과했다.
    - (b) `test_cross_scenario_load_replaces_the_map_meta`: 지도 없는 게임을 불러올 때 지구본을 지운 FIX-01 회귀였다. "실제로 그리는 지도" 기준으로 고쳐 통과했다.
- 바이트 재현: 새 폴더에 표본을 다시 만들어 4개 파일 sha256을 비교했다. png `16f34c9e78ba8b57…`, earth_geo.json `b6b83c75dcd2dbbe…`, scenario.json `db49c4c7c9b41d50…`, layer.json `4c5fa4d468e170fd…`가 모두 같다.
- PNG·JSON 무결성은 각각 별도 시험(`test_fixture_png_integrity`, `test_fixture_json_integrity`)으로 확인했다.
- 공식 해시 7종(`tools/reference_hashes.py --check`)이 기준(8593d10, e8e7136)과 모두 같다.
  - CANDIDATE a0cffb8e300e, MISMATCH 70b928fbc8ef, CANDIDATE 69da1b5f41da, OK 6d866c1541f8, MISMATCH b56922822535, CANDIDATE 50439d53a1f5, MISMATCH b337d0047014
  - MISMATCH 3건은 이전부터 있던 Linux 수치 환경 차이이며, 기준선에서도 같다.
- 1836 52주(seed 42, all-ai) 상태 해시 `8583612fdd8e…`가 기존 후보와 같다.
- 공식 자산·코어·지리 코드의 diff는 비어 있다.
- OFF 부하(측정만): 불러오기 1회당 지도 식별 49 ms(첫 회, 자산 지문 계산 포함), 이후 캐시 0 ms. 틱마다 드는 비용은 없다.

## TODO(balance)
없음. 밸런스 수치는 바꾸지 않았다.

## 남은 문제·미검증
- 실제 Windows GPU에서 GL 자원 해제: 클라우드는 offscreen 2D 대체 경로라 `release_gpu`의 GPU 분기를 실행하지 못했다(미검증).
- 패키징, Windows Pillow 12.1.1 실기 재생성은 미검증이다. Pillow를 쓰지 않으므로 같은 바이트가 나올 것으로 예상한다.
- 1,000주 장기 실행은 이번 범위가 아니어서 돌리지 않았다.
- OFF 부하는 측정만 했고 최적화하지 않았다.
