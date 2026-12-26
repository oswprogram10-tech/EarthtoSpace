# 2.0-E-01 원본 증거

1.0은 `7f7f2ba`, 후보는 `3b35c32`(8/n)다. 그 뒤 커밋은 시험, CI, 도구, 문서만 바꿨고 `game/` 코드는 같다. 모두 Linux 클라우드 컨테이너(Python 3.12.3, NumPy 2.2.6, Numba 0.68.1, 4코어)에서 얻었다. **Windows 결과가 아니다.**

| 파일 | 내용 | 만든 방법 |
|---|---|---|
| `same_as_1.0.txt` | 30가지 진행과 540번 저장 열기의 비교 결과 | `tools/e01_compare.py trace / saves / open / diff` |
| `trace_1.0.json.xz` | 1.0의 진행 기록(비교의 기준값) | 같은 도구의 `trace`를 1.0 폴더에서 |
| `long_runs.csv` | `CLAUDE.md`의 장기 점검 24회, 거점·나라별 최저 배율 | `tools/run_headless.py … --assert`를 두 폴더에서 |
| `reference_hashes_*.json` | 기준 해시 7개, 두 판 | `tools/reference_hashes.py --check --json` |
| `quick_tests.csv`, `quick_tests_diff.txt` | 빠른 시험의 파일별 결과와 1.0과의 차이 | `python -m pytest -m "not slow"`. 화면 서버가 필요 없는 파일은 서버 없이 다시 돌린 결과를 씀 |
| `skips_and_slow.txt` | 건너뛴 이유와 느린 시험 | 위와 같음, `-m slow` |
| `headless.txt` | 화면 코드를 막은 단독 실행, `build/m1_app.py` 검증 | 보고서 1절 |
| `performance.csv`, `performance_800w.csv` | 엔진·AI·한 주의 평균, p95, p99, 최대, 메모리 | `tools/bench_scale.py`를 두 폴더에서 번갈아 |
| `entry_play.json`, `entry_play.csv`, `entry_*.png` | 정상 진입점으로 켠 게임의 해시, 화면 시간, 마지막 화면 | `tools/e01_entry_play.py` |
| `entry_1836_window_time.csv` | 1836 게임 창이 뜨는 시간, 6번씩 번갈아 | 같은 도구 |

`p1p2/`는 P1·P2 수정(`90a05ff`)의 증거다. `check_before_fc4deb7.txt`와 `check_after.txt`는 `tools/e01_p12_check.py`를 두 판에서 돌린 출력, `new_tests_on_old_code.txt`는 새 시험이 고치기 전 코드에서 실패함을 보인 기록, 나머지는 위와 같은 도구의 결과다.
