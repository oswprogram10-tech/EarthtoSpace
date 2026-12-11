# B203-HASH01 — Windows 원시 배열 캡처와 Linux 대조

판정(작성자 의견, 최종 판정은 Codex): **원인 범위 좁힘 완료, Linux 쪽 직접 계측은 미검증.**
게임 공식·데이터·반올림은 바꾸지 않았다. 공식 해시와 후보 해시도 그대로다.

## 1. 캡처 조건 (WINDOWS_CAPTURE_REQUEST.md 그대로)

| 항목 | 값 |
|---|---|
| 트리 | `519e4e4709c4a6714f442d38a1035e6fd57b3eed` 깨끗한 별도 worktree (`D:\e2s-fix03-trace`). 실행 전후 추적 파일 변경 0, 추적 밖 파일 0. FIX-03(`0f7bfdf`)으로 대체하지 않음 |
| 스크립트 | 감사 ZIP `scripts/capture_first_divergence.py`를 저장소 밖 `D:\audit03\scripts\`로 복사. SHA-256 `b7b322839ba173462dad86e412dcb566d3ce7046b1a93159dd9b04b45d287fc3`(ZIP 안 SHA256SUMS와 같음) |
| 출력 | 저장소 밖 `D:\audit03\win-2035-off-777-103`, `win-2035-on-42-103`, `win-1957-on-1000-156` |
| 환경 | Windows 11 Home 10.0.26300, AMD Ryzen 5 5625U(Family 25 Model 80, Zen 3, AVX-512 없음, LLVM 호스트 CPU `znver3`), Python 3.12.9(MSC v.1942), NumPy 2.2.6, Numba 0.68.1, llvmlite 0.50.0, `ucrtbase.dll` 10.0.26100.9711. 앞선 Windows 추적과 같은 `.venv` |
| 스레드 | `EARTHTOSPACE_SIM_THREADS=4` |
| 실행 | 세 조건 모두 종료 코드 0, 각 82초. 명령은 `win-capture-meta/*.command.txt` |
| 주차 | 보이는 완료 주차 103/156, 연산 중 `current_week` 102/155 (stages.json의 stage별 `current_week`로 확인: before_tick~stage8은 102, after_tick은 103) |

요청서의 파이썬 경로 `D:\EarthtoSpace\.venv`는 이 PC에서 `D:\지도 게임\.venv`다(경로만 다름, 같은 환경).

## 2. 원시 배열 대조 결과 (stage마다 218개 배열, dtype·shape·바이트 전체)

| 조건 | 대조한 Linux 캡처 | 처음 달라진 단계 | 달라진 배열 (나머지 216개는 바이트까지 같음) |
|---|---|---|---|
| 2035 AI 끔 777, 103주 | `portable-capture-selfcheck`(같은 스크립트), `stage-scenario_2035-777-False-103` | stage4 `clear_markets_and_trade` | `route_transport_cost` 4칸(행 37·39·50·51, 최대 2 ULP), `escrow_amount_money` 1칸(446번 칸, 1 ULP) |
| 2035 AI 켬 42, 103주 | `stage-scenario_2035-42-True-103` | stage4 | `route_transport_cost` 5칸(행 27·32·38·40·42, 1 ULP). 화물 금액 차이 없음 |
| 1957 AI 켬 1000, 156주 | `stage-scenario_1957-1000-True-156` | stage4 | `route_transport_cost` 5칸(행 0·2·4·18·31, 1 ULP), `escrow_amount_money` 1칸(937번 칸, 1 ULP) |

before_tick부터 stage3까지는 세 조건 모두 218개 배열이 바이트까지 같다. stage4에서 생긴 차이는 after_tick까지 그 칸들에만 남고 다른 배열로 번지지 않는다(이번 주 안에서).
두 Linux 캡처(같은 조건)는 Windows와 비교한 결과가 서로 같다.

## 3. 첫 차이: 위상 벌점의 cos 한 번

차이 나는 모든 운송비는 한 간선만 지난다: 2035는 간선 16, 1957은 간선 11. 그 간선의 다른 피연산자(delta_v, 추진제 가격, 위도 배수)는 두 환경에서 같고, **각도(angle)도 비트까지 같다.** 출발 지역에 대기가 없어 위도 배수는 1.0이므로 float32 위도는 이 차이에 관여하지 않는다(두 환경의 위도 값도 같음).

| | 2035 간선 16 (주 102) | 1957 간선 11 (주 155) |
|---|---|---|
| angle | `0x1.c9f971ff84fccp+2` (양쪽 같음) | `0x1.00b68725dcf13p+3` (양쪽 같음) |
| 정확한 cos (두 방법으로 40자리 일치) | 0.64278760968654029599… | −0.16750622330473653760… |
| 정확값의 위치 (아래 이웃→위 이웃) | 0.404 | 0.490 (거의 한가운데, 반올림이 어려운 경우) |
| 올바르게 반올림한 double | `0x1.491b7523c1625p-1` | `-0x1.570d80b7c3355p-3` |
| **Windows 실제 cos** (제품 경로) | `0x1.491b7523c1626p-1` (**+1 ULP**) | `-0x1.570d80b7c3355p-3` (올바름) |
| Linux 위상에 맞는 cos (±8 ULP 탐색) | `0x1.491b7523c1625p-1` 하나뿐 (올바름) | 올바른 값보다 1~8 ULP 0쪽 값만 맞음 (올바른 값은 안 맞음). Linux `np.cos` 기록 −1 ULP |
| phase = 0.5·(1−cos) | Win `0x1.6dc915b87d3b4p-3`, Linux `…3b6p-3` (2 ULP) | Win `0x1.2ae1b016f866bp-1`, Linux `…66ap-1` (1 ULP) |

즉 "Windows cos가 1~2 ULP 높다"는 가설은 2035 간선 16에서 **cos 1 ULP(위상 2 ULP)**로 실측 확인됐다. 하지만 1957 간선 11에서는 반대로 Windows가 올바르게 반올림했고 Linux 쪽 값이 1 ULP 이상 벗어났다. 한쪽이 늘 높은 것이 아니라, **두 cos 구현이 서로 다른 어려운 입력에서 1 ULP씩 틀리는 것**이다.

Linux 캡처의 `numba_cos` 필드는 제품의 cos를 직접 읽은 값이 아니라 `1 − 2·phase`로 거꾸로 계산한 값이다(스크립트 `stage_hash.py` 27행). 그래서 Linux 쪽 cos는 "그 위상을 만드는 값의 범위"로만 말한다.

## 4. Windows에서 제품이 실제로 부르는 cos (격리 계측)

`tools/b2_fix04/trig_probe.py`를 별도 프로세스로, 빈 임시 Numba 캐시(`NUMBA_CACHE_DIR`)로 실행했다. 제품 트리와 캡처를 바꾸지 않았다: 캡처 폴더 3개의 모든 파일 SHA-256이 계측 전후 같고, 트리의 추적·추적 밖 변경은 0이다.

- `compute_phase_penalty`(market.py:50)의 LLVM IR은 `@llvm.cos.f64`를 부르고, 기계어는 `cos` 기호의 주소를 불러 호출한다(`movabsq $cos, %rax`). LLVM이 cos를 직접 계산하지 않는다.
- 그 `cos` 기호를 따라가면: Numba `_helperlib.cp312-win_amd64.pyd`의 점프(E9) → 가져오기 표 점프(FF 25) → **`ucrtbase.dll`의 `cos`**(주소가 `ucrtbase.cos`와 같음).
- 같은 각도에서 그 기호를 직접 부른 값, 제품의 컴파일된 `compute_phase_penalty`, 그 파이썬 원본, 시장 반복문처럼 부르는 새 Numba 커널, `math.cos`, `np.cos`(스칼라·배열 1칸·16칸)가 세 조건 모두 비트까지 같다.
- 이 위상으로 계산한 운송비가 Windows 캡처 값과 비트까지 같다(차이 난 14개 경로 전부). Linux 캡처 값도 Linux 위상과 같은 피연산자로 비트까지 재현된다.

## 5. 새 화물 금액

- **1957 937번 칸**(화물 938, 이번 주 발송, 수량 6): 경로 행 2의 `수량 × (수출 가격 + 운송비)`로 두 환경 모두 비트까지 재현. 수량·수출 가격은 같고 운송비만 1 ULP 다르다.
- **2035 AI 끔 446번 칸**(화물 2358, 이번 주 발송): 경로 행이 아니라 전략 재주문 화물이고 경로가 간선 [4, 13, 16]이다. 발송 순간의 단가는 stage4 안에서 바뀌어 캡처에 없다. stage4 끝의 추진제 가격으로는 간선 16 부가금이 1 ULP 다르고, 간선 16 위상만 바꿨을 때 두 환경의 금액을 동시에 정확히 재현하는 단가가 2개 존재한다. **비트 재구성이 아니라 일관성 확인**이다.
- 2035 AI 켬 42: 이번 주 간선 16을 지난 새 화물이 없어 화물 금액 차이가 없다.

## 6. 원인 판단 (근거가 있는 만큼만)

| 후보 | 판단 | 근거 |
|---|---|---|
| 게임 공식·데이터·입력 | 원인 아님 | 각도·다른 피연산자가 비트까지 같고, stage3까지 218개 배열이 같음 |
| LLVM(코드 생성) | Windows에서는 원인 아님 | IR·기계어가 C 함수 `cos`를 호출할 뿐 직접 계산하지 않음. Linux 쪽 IR·기계어는 확인 못 함(**미검증**) |
| CPU 명령어(ISA) | Windows 안에서는 영향 없음 | Zen 3(AVX-512 없음)에서 NumPy SIMD 경로를 포함한 모든 경로가 같은 값. Linux EPYC 9V74 쪽 영향은 **미검증** |
| C 수학 라이브러리(libm)의 cos 구현 | **가장 강한 원인, Windows 쪽은 확정** | Windows 값은 `ucrtbase.dll` cos(UCRT 10.0.26100.9711)의 반환값으로 직접 확인. Linux 값은 다른 반올림 결과와 맞고, Codex 환경 기록에 `glibc2.41`이 있으나 Linux에서 링크된 cos를 직접 부른 값은 없음 → Linux 쪽 라이브러리 확정은 **미검증** |

Linux에서 같은 `trig_probe.py`(Windows 전용 DLL 추적 부분은 건너뜀)를 실행하면 Linux 쪽도 직접 값으로 닫을 수 있다.

## 7. 하지 않은 것

공식 수정, 반올림 추가, 공식·후보 해시 갱신, 제품 파일 수정 없음. 캡처는 성능 측정이 아니다.

## 8. 파일

- 원시 캡처 전체(모든 NPZ, route-operands.json, stages.json), 실행 명령·로그·환경·소스 무결성: `b2_fix_04_windows_raw_capture.zip`
- 대조 도구: `tools/b2_fix04/compare_raw_capture.py`(배열 대조), `tools/b2_fix04/trig_probe.py`(Windows cos 격리 계측), `tools/b2_fix04/explain_divergence.py`(정확한 cos, 위상 일관성, 운송비·화물 재현)
