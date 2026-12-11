# 불러오기 원자성 검토 (LOAD_ATOMICITY_REVIEW)

## 경로
1. `game/core/persistence.load_simulation(path)`
   - 파일 읽기 → 압축 해제 → 해독 → 상태 복원 → `validate_loaded_state` → 시험 1주 진행(복사본).
   - 어느 단계든 실패하면 `SaveLoadError`를 던진다.
   - 새 SimulationCore를 만들 뿐, 실행 중인 게임 객체는 건드리지 않는다.
   - B204-01 검사(SoL 유한·양수)는 `validate_loaded_state` 안에서 크기 검사 뒤에 실행된다. 크기 검사가 먼저 끝나므로(오류가 있으면 바로 반환) `pop_uid[i]`의 색인은 항상 안전하다.
2. `game/ui/worker.SimWorker._try_load(path, p_cid, speed)`
   - 새 core 생성, 상태 차이(diff) 생성, 메타 생성을 모두 `try` 안에서 먼저 끝낸다.
   - 실패하면 `load_failed`와 `status_message`만 보내고 `None`을 돌려준다. `_core`, `_player_country_id`, `_paused`는 그대로다.
   - 성공했을 때만 `_control_lock` 안에서 한 번에 교체한다.

## 확인
| 확인 | 결과 |
|---|---|
| 손상 SoL 6종 + 길이 부족 (m1, 1836) | 모두 거부. 거부 뒤 같은 core 객체(`is`), 같은 해시, 같은 주, `_paused` False 유지, `load_failed` 사유에 `pop_sol` 포함 (`tests/test_b2_validation02_load_atomicity.py`) |
| 거부 뒤 실행 중인 게임 | 저장 → 다시 불러오기 해시 동일. 정상 저장은 `_try_load` 성공(0 반환) |
| main 코드에서 같은 테스트 | 실패(`zero.sgs`를 불러옴). main 코드를 가리키는 복사본으로 확인했으며, import 경로가 main인지 출력으로 확인했다 |
| 감사 저장 140개 | main과 브랜치의 판정이 다른 것은 B204-01 손상 fixture 3개(0, NaN, Inf)뿐이다. 둘 다 거부한 34개는 거부 메시지까지 같다. 브랜치에서 `SaveLoadError`가 아닌 예외는 0건 |

## 남은 점
- PySide6 화면(대화상자 표시)은 이 환경에서 눈으로 보지 않았다(미검증). 신호와 상태는 테스트로 확인했다.
