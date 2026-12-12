# ASTRA-BE-01 검증 실행

저장소 루트에서 Python 3.12로 `python -m pip install -e ".[dev]"`를 실행한다.
각 pytest 명령은 원래 종료 코드를 반환하며 `reports/<suite>-junit.xml`을 생성한다.
산출물은 커밋하지 않는다.

| 구분 | 실행 | 범위 |
| --- | --- | --- |
| Linux 일반 | `python tools/ci_tests.py headless` | UI 목록을 제외한 tests 자동 탐색, not slow |
| Linux UI | `QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a python tools/ci_tests.py ui` | Qt, worker, ModernGL 혼합 모듈 전체의 not slow |
| Windows | `python tools/ci_tests.py windows` | 기존 M1/M2 패키징 2건과 M1 캐시 및 100주 실행. CI는 별도로 세 진입점 파일을 py_compile 검사 |
| 장기 | `python tools/ci_tests.py slow` | 전체 tests 중 기존 slow 표시. 승인 ZIP이 없으면 해당 시험은 skip |
| Windows 실제 창 | `python tools/ci_tests.py windows-gpu` | 데스크톱 OpenGL이 필요한 렌더러 및 지구본 검사 |

일반, UI, Windows는 push 및 PR의 워크플로 분기 조건을 따른다.
새 Qt 의존 파일은 ci_tests.py의 UI에 추가한다. UI와 일반의 노드 합집합은
`python -m pytest -m "not slow" --collect-only`와 일치해야 한다.
Windows 전용 노드는 Linux에서 skip된다. JUnit의 skipped는 검증 성공으로 집계하지 않는다.
호스팅 러너에서 실제 창을 사용할 수 없으면 Windows 데스크톱에서 재검증한다.

수동 실행에서 extended를 켜면 장기, Windows 실제 창, 아래 표본 수집을 독립 작업으로 실행한다.
기본 브랜치에 입력이 아직 반영되지 않은 경우 로컬 명령을 사용한다.

```sh
mkdir -p reports
python tools/bench_scale.py --scenario data/scenario_2035.json --ai --weeks 35 --seed 42 --out reports/benchmark.json
```

측정치에 신규 합격선을 적용하지 않는다. 수집 명령 실패와 보고서 누락은 작업 오류로 남긴다.
기존 테스트 내부의 성능 단언과 별도 장기 검수 절차는 유지한다.
