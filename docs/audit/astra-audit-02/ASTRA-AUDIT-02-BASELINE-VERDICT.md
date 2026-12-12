# ASTRA-AUDIT-02 — 수정 전 독립 검수 판정 (BASELINE VERDICT, 봉인본)

- 검수자: Claude Code (Anthropic). Google Antigravity(Gemini)와 다른 모델·다른 실행 환경에서 수행한 **독립 검수**이다.
- 이 문서는 Claude가 도구를 **수정하기 전**에 작성·커밋·푸시하여 봉인한다. 이후의 수정과 재검증은 `ASTRA-AUDIT-02-RETEST.md`에 따로 적고, 그것은 **Claude 자체 검증**(제3자 독립 검수 아님)이다.
- 기준 main: `9255a5451b233e8f633078e772fcbb16e6fd13db`
- 검수 대상(고정 SHA, 원격 브랜치가 이 SHA인 것을 `git ls-remote`로 확인):

| 항목 | 브랜치 | SHA |
|---|---|---|
| BE-01 CI | `antigravity-audit-be01-fixes` | `9129770f58d66f66582081a2a086de02a75e9c46` |
| BE-02 참조 검사 | `antigravity-audit-be02-fixes` | `003d5082586e8ae0ef1d55cdb62d715285e6e192` |
| BE-03 장기 진단 | `antigravity-audit-be03-fixes` | `173a1318fd5d56af5a0737e382b4b1628fc872ca` |
| 임시 통합본 | `antigravity-audit-integration-tmp` | `518b1cd290332328a8c1409c7a8062ceeecd4995` |

- 환경: Linux 6.18 (Ubuntu 24.04 계열 컨테이너, x86_64, 4코어), Python 3.12.3, NumPy 2.2.6, Numba 0.68.1(llvmlite 0.50.0), PySide6 6.12.1, ModernGL 5.13.0, pytest 9.2.0, pytest-benchmark 5.3.1, msgpack 1.2.4, zstandard 0.26.0. Qt/GL 시스템 라이브러리는 `ci.yml` ui-tests와 같은 apt 목록(+libfontconfig1, libxkbcommon-x11-0, libxcb-cursor0) 설치, UI는 `xvfb-run` + `QT_QPA_PLATFORM=offscreen` + `LIBGL_ALWAYS_SOFTWARE=1`.
- Gemini 검수는 Windows 11에서 했다. 이번 검수는 Linux에서 했으므로 **Windows 전용 시험(windows 3건·windows-gpu 2건)은 이 환경에서 NOT_RUN**이다.
- Gemini의 PASS 보고는 근거로 쓰지 않았다. 모든 수치는 이 환경에서 다시 실행한 값이다.

## 0. 판정 요약 (수정 전, 고정 SHA 기준)

| 도구 | 기존 결함 재검증 | 신규 결함 | 수정 전 독립 판정 |
|---|---|---|---|
| BE-01 CI | D01~D03 해소 확인(오판정 탐침 12종 중 10종 정확, 2종은 설계상 관찰) | **BE01-N01 (MEDIUM)**: GL 마커 시험 1건이 어떤 CI 작업에서도 실행되지 않으며, 건너뜀이 초록 작업 안에 묻힘 | **CONDITIONAL_GO** |
| BE-02 참조 검사 | D01~D05 해소 확인(로더 대조 38+12 사례) | **BE02-N01 (MEDIUM)**: `map_markers` 참조 4종 미탐 / **BE02-N02 (LOW)**: 로더가 받는 숫자 문자열 ID 오탐 2종 | **CONDITIONAL_GO** |
| BE-03 장기 진단 | D01~D05 해소 확인(탐침 9종, 1,000주 항등식) | **BE03-N01 (LOW~MEDIUM)**: AI `idle_weeks` 사건의 심각도가 `"UNKNOWN"`으로 기록되어 경고 필터에서 빠짐 | **CONDITIONAL_GO** |
| 원격 GitHub Actions | - | - | **NOT_RUN** (아래 A1-6) |

세 도구 모두 **거짓 PASS(실패를 통과로 판정)나 게임 상태 오염은 발견되지 않았다.** 신규 결함은 "검사 누락·표시 오류" 성격이며, 수정 범위는 도구 파일 한정이다.

## A1. BE-01 — CI (`tools/ci_tests.py`, `.github/workflows/ci.yml`)

### A1-1. 분할 검사 (`--verify-partitions`)
- 결과: `ok=true`, 전체 not slow **737** = headless **630** + ui **107**, 겹침 0, 누락 0, 초과 0, 세 수집 모두 rc=0.
- 독립 확인: 실패 시험 2건(headless 1·ui 1)을 넣은 복사본에서도 739 = 631 + 108로 새 파일·새 함수가 자동 수집됨. → `headless ∪ ui = not slow`, `headless ∩ ui = ∅` 성립.
- 참고: Qt 시스템 라이브러리가 없으면 수집이 rc=2로 실패하고 `ok=false`가 된다(숨겨지지 않음, 이 환경에서 실제로 1회 관측).

### A1-2. 실제 실행 (이 환경, 고정 SHA `9129770f`)
| 스위트 | 판정 | 합계 | 통과 | 실패 | 오류 | 건너뜀 | xfail | 시간 |
|---|---|---:|---:|---:|---:|---:|---:|---|
| headless | PASS | 630 | 630 | 0 | 0 | 0 | 0 | 2분 3초 |
| ui (xvfb) | PASS_WITH_SKIPS | 107 | 104 | 0 | 0 | 3 | 0 | 31초 |
| windows / windows-gpu | NOT_RUN (Linux) | - | - | - | - | - | - | - |

- Gemini 기록(BE-01 단독 630 + UI 106/1 SKIP, Windows)과 대조: headless 630 동일. UI는 Linux에서 Windows 전용 실제 창 시험 2건이 추가로 건너뛰어져 104/3이 됨(환경 차이, 정상).
- UI 건너뜀 3건: `test_d04_real_window_uses_gpu_path`, `test_real_window_globe_image_and_picking_agree`(둘 다 Windows 전용), `test_m4_2_ui_1836::test_markers_are_painted_on_the_globe`(GL 없음).

### A1-3. 실제 실패 감지 (주입 시험)
- headless에 실패 시험 1건 주입 → `verdict=FAIL exit=1` (631 중 630 통과·1 실패).
- ui의 `test_m3_ui.py`에 실패 시험 1건 주입 → `verdict=FAIL exit=1`.

### A1-4. 판정 무결성 탐침 (`run_suite`를 임시 루트에서 직접 실행, 12종)
| 사례 | 종료 코드 | 판정 | 평가 |
|---|---:|---|---|
| 0건 수집(`-k` 불일치) | 5 | NOT_RUN | 정확 (Gemini 시험과 동일) |
| 전원 skip(모듈 수준) | 5 | NOT_RUN | 정확 |
| 전원 xfail(`run=False`) | 6 | NOT_RUN | 정확 |
| 전원 XPASS(strict) | 1 | FAIL | 정확 |
| teardown 오류(본문 통과) | 1 | ERROR | 정확 |
| setup 오류 | 1 | ERROR | 정확 |
| `os._exit(0)` 중도 종료(JUnit 없음) | 2 | ERROR | 정확 (오래된 JUnit 재사용 없음) |
| 세그폴트(-11) | -11(→245) | ERROR | 정확 |
| import 오류 | 2 | ERROR | 정확 |
| 시험 안 `sys.exit(0)` | 1 | FAIL | 정확 |
| KeyboardInterrupt | 2 | ERROR | 정확 |
| **전원 XPASS(non-strict)** | 0 | PASS | 관찰: pytest JUnit이 non-strict XPASS를 통과로 기록하므로 구분 불가. 단언은 실제로 실행됨. 저장소에 xfail 표시 시험 없음 → LOW 관찰 |
| **1 통과 + 50 skip** | 0 | PASS_WITH_SKIPS | 관찰: 설계상 초록. 요약 JSON에는 기록되나 GitHub 화면에는 안 보임 → BE01-N01에 포함 |

### A1-5. 신규 결함 BE01-N01 (MEDIUM) — 환경 차이가 검증 공백을 숨김
- `tests/test_m4_2_ui_1836.py::test_markers_are_painted_on_the_globe`는 GPU 지구본이 없으면 skip한다. Linux ui 작업(offscreen)에서는 항상 skip되고, Windows 작업은 ui 스위트를 실행하지 않으며, `windows-gpu` 스위트 목록에도 이 노드가 없다. → **어떤 CI 작업도 이 단언을 실행하지 않는다.**
- 그런데 ui 작업은 `PASS_WITH_SKIPS` 종료 코드 0으로 초록이 되고, 건너뜀 목록은 아티팩트 JSON 안에만 있다(작업 요약에 없음).
- 재현: `ci_tests.SUITES["windows-gpu"]`에 해당 노드 없음 + 위 ui 실행 skip 목록. 회귀 시험 2건을 만들어 고정 SHA에서 **2/2 FAIL** 확인(`new_tests_on_audited_sha.junit.xml`).
- 수정 방향(봉인 후 별도 브랜치): 노드를 `windows-gpu`에 추가, `$GITHUB_STEP_SUMMARY`에 판정·건너뜀·실패 목록을 기록.

### A1-6. 원격 GitHub Actions — NOT_RUN
- 공개 API 조회(인증 없음): 고정 SHA `9129770f`·`518b1cd2`에 대한 워크플로 실행 **0건**. main `9255a545`에는 push 실행 1건(success, run 48784922514).
- 이유: 수정본 `ci.yml`의 이벤트는 `push`(main/master), `pull_request`(main/master 대상), `workflow_dispatch`뿐이다. 이 세션의 `GH_TOKEN`은 무효라 `workflow_dispatch`를 호출할 수 없고, PR 생성은 사용자 지시 범위 밖이다. 따라서 **원격 Ubuntu 실행을 했다고 주장하지 않는다(NOT_RUN).**

### A1-7. slow 10건 / 승인 ZIP
- `-m slow` 수집 10건 확인. 이 중 `test_b2_fix02_pkg.py::test_real_approved_zips`는 `E2S_APPROVED_A_ZIP`·`E2S_APPROVED_B_ZIP`가 없으면 skip한다. **승인 ZIP은 이 환경에 없다(입력 없음 → 해당 1건 NOT_RUN).** 나머지 9건의 실제 실행 결과는 RETEST 문서에 적는다(CPU 경합을 피하려고 봉인 뒤 유휴 상태에서 실행).
- 관찰(LOW): 승인 ZIP 없는 slow 실행은 `PASS_WITH_SKIPS`(종료 0)로 끝난다. 승인 입력 부재가 초록 작업으로 보일 수 있다.

## A2. BE-02 — 시나리오 참조 검사기 (`tools/check_scenario_refs.py`, 고정 SHA `003d5082`)

### A2-1. 기존 시나리오
| 시나리오 | 결과 |
|---|---|
| `data/m1_scenario.json` | PASS |
| `data/scenario_1836.json` | PASS |
| `data/scenario_1957.json` | PASS |
| `data/scenario_2035.json` | PASS |
- 단위 시험 `tests/test_check_scenario_refs.py` **38/38 통과**(`unit.junit.xml`).

### A2-2. 로더와의 차등 비교(독립 작성 `be02_diff.py`, 38건)
각 사례마다 원본 시나리오를 한 곳만 망가뜨린 뒤 (1) 검사기 결과와 (2) 실제 `game.core.loader`의 결과(정상 적재 / 예외)를 비교했다. "기대"는 Claude가 로더 동작과 UI 소비 코드를 읽고 독립적으로 정한 값이다.

| 분류 | 건수 | 사례 |
|---|---:|---|
| 일치(OK) | 31 | 지역 소유자 -1·미지 코드·외부 ID, subject_of 미지·전방 참조·후방 참조, 법인 본사, 시장 소유자, 지역 시장 코드·범위 밖 정수, 빈 markets(M1), 건물 소유자(국가·POP·법인 범위 밖·인코딩 종류 오류·음수), POP ID 중복, 지역 역순·기본 POP ID, 교통 간선, law_override 미지 지역, 리스 lessee·지역, geography map_id(null·불일치)·미지 지역, 앵커의 다른 지역 프로빈스 |
| **거짓 음성(검사기 PASS, 실제 결함)** | 4 | `map_markers` 의 region 미지 / owner 미지 / 지도에 없는 province / 다른 지역의 province → **BE02-N01** |
| **거짓 양성(검사기 FAIL, 로더 정상)** | 2 | 국가 `id: "10"`, POP 소유자 `pop_id: "90"`(숫자 문자열, 로더는 `int()`로 받아들임) → **BE02-N02** |
| 범위 밖(결함 아님) | 1 | `law_overrides`의 미지 법 범주 → 로더 KeyError, 검사기 PASS. 검사기 문서가 "전체 스키마 검사가 아님"이라 명시하고 법 범주는 레지스트리 참조라 BE-02 범위 밖으로 본다(OPEN-ISSUES에 기록). |

- 2차 비교(`be02_diff_v2.py`, 12건): 지역 정렬·명시적 UID 유무·POP ID 조합에서 검사기가 해석한 행 번호와 로더의 실제 행이 **12/12 일치**.
- **ENGINE-LOADER-01** 재확인: `region owner -1`, `markets: []`가 로더에서 경고 없이 적재된다. 검사기는 둘 다 FAIL로 잡는다(검사기가 로더 공백을 메움). 지시대로 로더는 수정하지 않았다.

### A2-3. 신규 결함
- **BE02-N01 (MEDIUM)** `map_markers` 미검사. `game/ui/scenario_meta.py`(71-77행)와 지구본 위젯이 이 값을 읽는데, 끊어진 참조면 UI가 조용히 수도 표시를 버리거나 엉뚱한 지역을 가리킨다. 검사기는 이 블록을 전혀 보지 않는다.
- **BE02-N02 (LOW)** 숫자 문자열 ID 거짓 양성. 로더는 `int("10")`을 받아들이지만 검사기는 `invalid_identifier`/`unknown_pop`으로 실패 처리한다. 현재 저장소 시나리오에는 해당 형태가 없어 실제 피해는 없다.
- 회귀 시험 6건(마커 4 매개변수 + 다른 지역 프로빈스 1 + 숫자 문자열 1)을 고정 SHA에서 실행: **6/6 FAIL** (`new_tests_on_audited_sha.junit.xml`).

## A3. BE-03 — 장기 실행 진단 (`tools/diagnose_longrun.py`, `tools/longrun_rules.py`, `tools/compare_longrun.py`, 고정 SHA `173a1318`)

### A3-1. 관찰 중립성 (도구가 게임 상태를 바꾸지 않는가)
방법(독립 작성 `be03_neutrality.py`): 같은 시나리오·시드·AI 설정으로
(1) 도구 없이 `SimulationCore`만 돌린 대조 실행과 (2) `tools.diagnose_longrun.run()` 실행을 각각 하고,
최종 `state`/`semantic`/`order` 해시와 중간 점검 주(1·13·26·52 / 250·500·750·1000)의 해시를 비교했다.
동시에 도구 내부의 매주 인구 항등식(이전 인구 + 출생 − 사망 + 유입 − 유출 = 현재 인구)을 지역별로 다시 계산했다.

| 조건 | 해시·체크포인트 일치 | 최종 인구 | 사건 | CRIT | WARN | INFO | 'UNKNOWN' 심각도 | 인구 항등식 검사 | 위반 | 이주 미상 | tick ms | AI ms | 관측 ms | CRITICAL 내역 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 1836-52-off-42 | PASS | 21,787,054 | 146 | 0 | 0 | 146 | 0 | 9,078 | 0 | 0 | 152.91 | 0.00 | 5.65 | - |
| 1836-52-on-42 | PASS | 21,787,056 | 166 | 0 | 20 | 146 | 0 | 9,078 | 0 | 0 | 194.24 | 19.30 | 6.73 | - |
| 1957-52-off-42 | PASS | 4,653,974 | 15 | 0 | 2 | 13 | 0 | 510 | 0 | 0 | 84.67 | 0.00 | 1.12 | - |
| 1957-52-on-42 | PASS | 4,653,953 | 49 | 0 | 36 | 13 | 0 | 510 | 0 | 0 | 61.59 | 1.73 | 1.03 | - |
| 2035-52-off-42 | PASS | 4,698,415 | 94 | 0 | 17 | 77 | 0 | 714 | 0 | 0 | 69.54 | 0.00 | 1.39 | - |
| 2035-52-on-42 | PASS | 4,698,426 | 106 | 0 | 29 | 77 | 0 | 714 | 0 | 0 | 84.47 | 6.61 | 1.52 | - |
| 1836-1000-off-42 | PASS | 27,531,316 | 420 | 0 | 108 | 312 | 0 | 177,822 | 0 | 0 | 85.81 | 0.00 | 3.78 | - |
| 1836-1000-on-42 | PASS | 27,540,782 | 610 | 0 | 175 | 424 | 11 | 177,822 | 0 | 0 | 84.34 | 11.51 | 4.89 | - |
| 1957-1000-off-42 | PASS | 5,988,615 | 139 | 0 | 20 | 119 | 0 | 9,990 | 0 | 0 | 126.64 | 0.00 | 0.79 | - |
| 1957-1000-on-42 | PASS | 5,988,640 | 233 | 0 | 104 | 54 | 75 | 9,990 | 0 | 0 | 119.05 | 1.50 | 0.94 | - |
| 2035-1000-off-42 | PASS | 6,045,709 | 1420 | 0 | 123 | 1297 | 0 | 13,986 | 0 | 0 | 116.65 | 0.00 | 1.25 | - |
| 2035-1000-on-42 | PASS | 6,045,731 | 1570 | 1 | 349 | 1176 | 44 | 13,986 | 0 | 0 | 83.52 | 6.21 | 1.53 | w998:neo_bennu:deaths_with_deficit=83 |
| 1836-52-off-777 | PASS | 21,787,054 | 146 | 0 | 0 | 146 | 0 | 9,078 | 0 | 0 | 72.65 | 0.00 | 3.71 | - |
| 1836-52-on-777 | PASS | 21,787,056 | 166 | 0 | 20 | 146 | 0 | 9,078 | 0 | 0 | 91.48 | 8.26 | 5.23 | - |
| 1957-52-off-777 | PASS | 4,653,974 | 16 | 0 | 3 | 13 | 0 | 510 | 0 | 0 | 14.11 | 0.00 | 0.58 | - |
| 1957-52-on-777 | PASS | 4,653,953 | 56 | 0 | 43 | 13 | 0 | 510 | 0 | 0 | 78.65 | 1.63 | 1.01 | - |
| 2035-52-off-777 | PASS | 4,698,415 | 91 | 0 | 14 | 77 | 0 | 714 | 0 | 0 | 74.01 | 0.00 | 1.20 | - |
| 2035-52-on-777 | PASS | 4,698,425 | 107 | 0 | 29 | 78 | 0 | 714 | 0 | 0 | 100.19 | 6.45 | 1.62 | - |
| 1836-1000-off-777 | PASS | 27,531,316 | 418 | 0 | 106 | 312 | 0 | 177,822 | 0 | 0 | 87.29 | 0.00 | 3.38 | - |
| 1836-1000-on-777 | PASS | 27,540,782 | 625 | 0 | 190 | 424 | 11 | 177,822 | 0 | 0 | 87.45 | 10.31 | 4.74 | - |
| 1957-1000-off-777 | PASS | 5,988,615 | 143 | 0 | 24 | 119 | 0 | 9,990 | 0 | 0 | 94.94 | 0.00 | 0.93 | - |
| 1957-1000-on-777 | PASS | 5,988,640 | 279 | 0 | 150 | 54 | 75 | 9,990 | 0 | 0 | 100.22 | 1.86 | 1.08 | - |
| 2035-1000-off-777 | PASS | 6,045,709 | 1419 | 0 | 122 | 1297 | 0 | 13,986 | 0 | 0 | 98.05 | 0.00 | 1.51 | - |
| 2035-1000-on-777 | PASS | 6,045,832 | 1476 | 0 | 314 | 1115 | 47 | 13,986 | 0 | 0 | 85.75 | 6.29 | 1.47 | - |

합계: 24개 조합, 전부 일치=True, 항등식 위반 합=0

- 주: `tick ms`·`AI ms`·`관측 ms`는 4코어에서 3개 실행을 동시에 돌린 값이라 **성능 판정에 쓰지 않는다**(CPU 경합, 부하 평균 약 10~12). 관측 비용의 상대 크기만 참고한다.
- seed 42와 777의 AI OFF 결과가 같은 것은 정상이다(이 시나리오들에서 시드는 AI 판단에만 쓰임). 2035-1000-ON-777에는 CRITICAL이 없다 → C01 사망은 시드 42의 가격 주기 위상에서 나온 사건이다.

- 모든 조합에서 해시 **완전 일치(ALL_MATCH)**, 인구 항등식 위반 **0**, 원인 불명 이동 **0**.
- 2035·1000주·AI ON·시드 42의 최종 총인구 6,045,731, AI OFF 6,045,709 — Gemini의 Windows 수치와 동일.

### A3-2. 판정 규칙 탐침 (`probes.json`)
| 사례 | 결과 | 평가 |
|---|---|---|
| 출생 = 사망(순변화 0) | cause UNKNOWN, WARNING | 정확 |
| 추세성 감소 | cause UNKNOWN | 정확(원인 추정을 꾸며내지 않음) |
| 사망 0 + 순유출 | NET_OUTFLOW | 정확 |
| 시나리오 경로 구분자 `\` vs `/` | 같은 시나리오로 인식 | 정확 |
| 같은 파일 상대 경로 vs 절대 경로 | compare가 "different scenario"로 거부 | 관찰(LOW, 거짓 PASS 아님 — 안전한 쪽으로 실패) |
| 지표에 NaN | ValueError로 중단 | 정확. 단, 부분 보고서가 남지 않음(관찰) |
| 교역로 기록 최댓값 | 14(제한됨) | 정확 |
| 방열 부족만 있음 | CRITICAL 0, 생명유지 WARNING 1 | 정확(방열은 직접 사망 원인이 아님) |
| O2 치명 부족 + 사망 | CRITICAL 1 | 정확 |
- 사망 모델 확인: `lifecycle.py`에서 생명유지 사망은 `0.15×O2 부족률 + 0.05×H2O 부족률`이며 대기가 없는 지역에만 적용된다. 도구의 CRITICAL 조건(O2/H2O 치명 부족 + 사망)과 일치한다.

### A3-3. 실제 장기 실행에서 보고한 사망 원인
- 2035·1000주·AI ON·시드 42: CRITICAL **1건** = 998주 `neo_bennu` `deaths_with_deficit` 83명(O2 부족률 0.18). Phase B에서 엔진 원인을 독립 재현했다(ENGINE-FIX-01-ROOT-CAUSE).

### A3-4. 신규 결함
- **BE03-N01 (LOW~MEDIUM)** `longrun_rules.py` 161행 `self.emit("ai", entity, "idle_weeks", idle, 0, r.idle, evidence, "UNKNOWN")` — 원인(cause) 자리에 넣을 `"UNKNOWN"`이 **심각도(severity) 자리**로 들어간다. 그래서 보고서에 CRITICAL/WARNING/INFO 이외의 심각도 `UNKNOWN`이 생기고, 심각도별 집계·필터에서 빠진다.
  - 실측: 2035-1000-ON-42 44건, 1836-1000-ON-42 11건, 1957-1000-ON-42 75건(seed 777도 같은 양상, 표 참고). AI OFF에서는 0건.
  - 원래 Astra 커밋 `c02f61b`부터 있던 결함이다(Gemini 수정에서 새로 생긴 것은 아님).
  - 게임 상태에는 영향 없음(중립성 ALL_MATCH).
  - 회귀 시험 2건을 고정 SHA에서 실행: **2/2 FAIL**.

## A4. 판정 근거 요약
- **BE-01 CONDITIONAL_GO**: 분할·실행·실패 감지가 모두 정확하다. 다만 BE01-N01 때문에 "UI 작업 초록 = 모든 UI 단언 실행"이 성립하지 않는다. 원격 Linux 실행과 Windows 작업은 이 검수에서 확인하지 못했다(NOT_RUN).
- **BE-02 CONDITIONAL_GO**: 저장소 시나리오 4종 PASS, 로더 대조에서 기존 결함 D01~D05는 해소되었다. 그러나 UI가 소비하는 `map_markers`의 끊어진 참조를 놓친다(BE02-N01).
- **BE-03 CONDITIONAL_GO**: 24개 조합(3 시나리오 × AI ON/OFF × 52/1,000주 × 시드 42/777)에서 게임 상태 오염 0, 인구 항등식 위반 0이다. 998주 Bennu 사망 원인(O2 부족)을 정확히 지목했다. 다만 심각도 필드 오류가 있다(BE03-N01).
- 세 신규 결함의 수정은 이 문서를 푸시한 **뒤에** 별도 브랜치 `claude-astra-review-be01/02/03`에 커밋한다. 원본 `antigravity-*` 브랜치는 건드리지 않는다.

## A5. 재현 명령 (Linux, 저장소 루트 = 각 고정 SHA 작업 트리)
```bash
python tools/ci_tests.py --verify-partitions
xvfb-run -a python tools/ci_tests.py headless
QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a python tools/ci_tests.py ui
python tools/check_scenario_refs.py data/scenario_2035.json
python audit_scripts/be02_diff.py <be02 작업 트리>
python audit_scripts/be03_neutrality.py <be03 작업 트리> data/scenario_2035.json 1000 42 on <출력 폴더>
```
검수 스크립트(`audit_scripts/*.py`)와 원본 로그는 `ENGINE-ASTRA-02-EVIDENCE.zip`에 함께 넣는다.

## A6. 증거 파일 SHA-256 (봉인 시점)
```
83da9641e217727497a4be60c67907e318d05a22defc1e20a92ec814da428244  ./be01/headless-junit.xml
d97196ee0daf81479490075cf582de77800e42a937b1b053b5e1063c97158662  ./be01/headless-summary.json
9e433c8aa307d1b138fcc3c98a499001b1812c47ce24a7a085ef6664bf7dff09  ./be01/headless.log
df1f1f2841467f652e509902be3e23476f5ffae9a47c2605e1e9217f9b1f254c  ./be01/inject_headless.log
9994b834368b9a4a2a25c93e20ff4245097218e0caa6019230f4f0fe73f60d9a  ./be01/inject_ui.log
cd9be690fca37581611409fcd0e9fc4b905146e22c43b66e3536976815e3889a  ./be01/new_tests_on_audited_sha.junit.xml
34a23ea189cb1bb3e98df18b535f759cf713361e67385a287051c8faecc50bb2  ./be01/partitions.json
42ce2ea8de5458b2df0a8e548de3c9f81b4c254bf04147cffaa6895089f27b26  ./be01/probes.json
bad9ae60cc4ce612662e41a5633da62ce2206f3bd2b4f260562b7d4fa08b3113  ./be01/ui-junit.xml
9849472e43eec449398a5d2a6523f39bf0318cfff592d8fd809fbbcb46719fdf  ./be01/ui-summary.json
47434ba6beadf0596137eebf5a8235a79c0228824872db47d925c242f8c749d0  ./be01/ui.log
b06dd5113718fe45344f8fc15cc83429cdf9688da7b5baa227cadfaec5976879  ./be02/differential.json
7b0af722b9641b252d16e3e04f0223a8d137638c844169ddd5a1081a116a4280  ./be02/differential_v2.json
04ec5b8e97d6378dc833fde440a182acf28c09e6ff69ba03bb38c47d76479c38  ./be02/new_tests_on_audited_sha.junit.xml
be2ed47a1110b012509b7aaa16604cb22e4a08464d415c149e62e90af0f0df96  ./be02/unit.junit.xml
092c63fa10d46a052baab3a0d25f4d74dbd7b227279bdf61864e9121c9c3a567  ./be03/matrix.log
209d3f6cae65ca2edcc808732f65e0f196e8386d13bc6fa5b77dbb32dd9470dc  ./be03/matrix/1836-1000-off-42.diag.json
3cab6051f084ccd8701d61124f4a91f80d1a3672d9c71191e656e83c3c2616b9  ./be03/matrix/1836-1000-off-42.summary.json
16172f02f628d66697fd7775697b530531df0af5acab2833171537cf6672f0e1  ./be03/matrix/1836-1000-off-777.diag.json
d751c3a220722301242c11bc2abc388c04818bb4f67ee5f30ba98aff57388157  ./be03/matrix/1836-1000-off-777.summary.json
4f201bfb0ed8ad56a9e1b74e6965bee2b86a80b8cd11482259db030f2175e94f  ./be03/matrix/1836-1000-on-42.diag.json
aa023a46229825c062269d41858e13fd48aea2084ded31ced2f8be6c7322c430  ./be03/matrix/1836-1000-on-42.summary.json
d6e5d5f6bddfa6146c8504436a010bdd65e1ee174860e586f91170912b062927  ./be03/matrix/1836-1000-on-777.diag.json
686fb1aee8b6578f2f0245961a0f1beeddc8eb9f1c39b00a6c078845a2f866b2  ./be03/matrix/1836-1000-on-777.summary.json
342b413278d787b3d33db23823d5da55e8f0c569f8f82c8f3e5984d10830fbdd  ./be03/matrix/1836-52-off-42.diag.json
dd45d2385ae30cd55e1b0c1a0c32e0e43a69534d7dc433ce111a0c2327558ff8  ./be03/matrix/1836-52-off-42.summary.json
e0f4ab992e6823964f35efd5d7ff69905c2714a6e56233099da9071afcdee657  ./be03/matrix/1836-52-off-777.diag.json
25df395b250e4af7bd203dedb7df590c76dc28e589038406c81bc71d485e88e7  ./be03/matrix/1836-52-off-777.summary.json
550c14210ed4cb232156c3031328d0a3873e0fc7f0ceb4b915775858f84fe2db  ./be03/matrix/1836-52-on-42.diag.json
f95f2515f9788d14f7aa51c50c2913b564e0571a4ab4ccbbac3965965db890a2  ./be03/matrix/1836-52-on-42.summary.json
fc5331ffb2991cbdb4bdfad4499e8345389243620f4f05f150a2f613ff252775  ./be03/matrix/1836-52-on-777.diag.json
ceee463270fc67a1824b99e489167370db35e55b51e97b7415766cd02838dcf3  ./be03/matrix/1836-52-on-777.summary.json
de0da4848fc12f94c05d56f56b221566004f2ec6ef707c1a562e8a970ec419a6  ./be03/matrix/1957-1000-off-42.diag.json
44bc01863dc4f706c2cfee101debd53641b6ff15f05f703aa00617e02cea8526  ./be03/matrix/1957-1000-off-42.summary.json
db6c9dc92c8a68f720f022ea92dd220934c72af675c9cdff0dfcb9c1d19ac549  ./be03/matrix/1957-1000-off-777.diag.json
4a7e1c4ac0b83e568cee7ec0e37cec1ba69c65884cc2fb352acbf6dcca58058c  ./be03/matrix/1957-1000-off-777.summary.json
390b52f58a8786e08a7dac1120b9caa15d6e4eb93c1773ea6be73001a0200410  ./be03/matrix/1957-1000-on-42.diag.json
916e66fe4c26359999554dd520029258fb4aca2c94a8850e960c10a5931bdf28  ./be03/matrix/1957-1000-on-42.summary.json
c51977b572034d6074b6e8b7169a275a3a2ccd3559d70b657ccf4393450c11e1  ./be03/matrix/1957-1000-on-777.diag.json
cd108f0393277a1307aba15271625ceef52088b5343a6f5f36b536e228f02aa6  ./be03/matrix/1957-1000-on-777.summary.json
650cbb36ff9515ea1ba23de39ab0ebaf06b6689251e547886a5867307c2b8501  ./be03/matrix/1957-52-off-42.diag.json
5a89673dc1a3ecf1cad85d8fe05368b0436e73661dd772c4dbcd0ec1aa99e606  ./be03/matrix/1957-52-off-42.summary.json
7153596da34d4dd1a6afb95b223fd6fcbc290dda8ccf4fa12b795ee0247cb218  ./be03/matrix/1957-52-off-777.diag.json
fdaa454ec378725c714cea4b5cadfe26a57c3b7740e0f876898ce8dfcf6ce2c6  ./be03/matrix/1957-52-off-777.summary.json
30efd28e29e8150d8fde9867b3296b0baac4bc3cbcd8162657615200af64caa7  ./be03/matrix/1957-52-on-42.diag.json
fec124a2b1db6ceba89163c44b9fa5a1cddf12e9174211abd01acf94f8431276  ./be03/matrix/1957-52-on-42.summary.json
084f6e6068d27b36e0c285f8a3f7ad2394857dae87ea21e7e627aee347b30618  ./be03/matrix/1957-52-on-777.diag.json
5c75e797e8b4852edaab93902830ffbeecf11ca91553b023dc856d12fdc7cadb  ./be03/matrix/1957-52-on-777.summary.json
b9a5075b7f0832b4011596c5289a1b5f57acbd343afaea791928cf35bc0c1bf5  ./be03/matrix/2035-1000-off-42.diag.json
ac1d9e71f719d4c43439f149ae84f0bba3d045f90125b24c25c695340f3b86f1  ./be03/matrix/2035-1000-off-42.summary.json
385b52e826b648f5f30917cc458aac25967cc80b0ed5aa6836a93b5860039441  ./be03/matrix/2035-1000-off-777.diag.json
4fec00f392d33822f84996629304eb2d551ffcd7622162fe424a5615ec99c31c  ./be03/matrix/2035-1000-off-777.summary.json
56eadf0b6c5f2f3619e673c295d9c7bfef4593719513933d35405f07f1f6e283  ./be03/matrix/2035-1000-on-42.diag.json
c330107574f966c57adb707ca2673c15eaebd435b4bc3507b2d6aea54a407b51  ./be03/matrix/2035-1000-on-42.summary.json
9efe5c26e0b4b7d459ec26b12d38e9e483f71d2bf224482fe431585b9f811adc  ./be03/matrix/2035-1000-on-777.diag.json
0c93f38f3418e90bbc931fb1ca0e198293d135453f451185e55f89f99e16dca0  ./be03/matrix/2035-1000-on-777.summary.json
ceec3fa0b438cb33108d6c97375819437059ba3de2f3bae6b1b0393acb1082e0  ./be03/matrix/2035-52-off-42.diag.json
925451ffeda4f07da0624c715ee2ea7447cf937168aa702f17776ee93a5252d9  ./be03/matrix/2035-52-off-42.summary.json
a62653e4f4dcbefbafe6968667c9da02f69d3009da60127a236eab941931a2e1  ./be03/matrix/2035-52-off-777.diag.json
3524b929be577be46e8f65bd51b209611611f21e6022c9fc109139ebf5279e8e  ./be03/matrix/2035-52-off-777.summary.json
a63a8febcfb5daabb098200be2f42802afd5fa619b63e8b8ab19bb43422db97d  ./be03/matrix/2035-52-on-42.diag.json
403ec4684ebb2651879db839eca150a6de25d404775eed258bfda710c7156c6c  ./be03/matrix/2035-52-on-42.summary.json
69f2fde137a04a96dad1135c8d05095ebcec0c54336b45ecce385aef5fafb783  ./be03/matrix/2035-52-on-777.diag.json
68d77f33fa75e28f2928ba7ad9b61b0cfe2b411450492a9c51c238075dcbe46b  ./be03/matrix/2035-52-on-777.summary.json
5bc5c5820cd9b1aaca50115c9c076d55b86ee12a0c8834cddf98b294ba2e0ddc  ./be03/new_tests_on_audited_sha.junit.xml
9e70fe50024b149469ffb687fdcb52e951fe7a59127279d4b29814f14fc58e2d  ./be03/probes.json
```

검수 스크립트:
```
be68c4019be3d91eac6260cb41442a6822e5ef6c453ea744da493d85abaaf809  be01_probes.py
7b754495594cb07f32f0be82651ca40b3d64f52da524ed5b707f3fa437488a96  be02_diff.py
99f50470cadcbeea604dc2f99e1f5ebf798f6120e1ac9936688163ee7f6da1ff  be02_diff_v2.py
05b740506b7c5a9aa7c3ef2a5ea47c671b30cd8ced3fa370f66367410d5ce63a  be03_neutrality.py
4ea464f99b667e796dce1dc6f1175191087cc5b643085fc33c1c37f68ed42398  be03_probes.py
0d0470c6057522db99ea7eade27ceec872786383cd2e402ad3bf11cb562397e9  matrix_table.py
```
