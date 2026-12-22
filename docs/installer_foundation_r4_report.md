# ETS-INSTALLER-FOUNDATION-R4 보고서 (2026-12-22)

R3(`release/installer-foundation-r3`)를 보존하고 그 끝에서 새 브랜치 `release/installer-foundation-r4`를 만들어, 독립 Windows 검수가 R3(`f9c0650`/`297ab43`)에서 찾은 **캐시 위치 문제**를 고쳤습니다. 최신 main `622a0b8`(#49)을 일반 병합했습니다.
**공개 배포, 자산 활성화, 정책 변경, main 병합, PR은 하지 않았습니다. `release_rights_signoff`는 `NOT_GIVEN`입니다.** 보고서와 커밋에 개인 경로 원문은 없습니다.

## 1. 검수 결과 (R3 native)와 이번 대응

| R3 native 결과 | 대응 |
|---|---|
| 빌드 캐시 제거 GO(86→0), payload 480개, 자산 203개 동일, direct_url·개발 경로 0, 사용자 파일 7/7 동일 | 그대로 유지 |
| **실제 EXE P1/P2/P3(바깥 cwd, EXE 폴더 cwd, 한글 cwd)에서 지정한 캐시 폴더에는 0개, 각 cwd의 `numba/Cache`에 `.nbc` 45 + `.nbi` 43개 생성, P2에서는 프로그램 폴더가 88개로 오염, 시작마다 약 93초** | **원인을 확인하고 수정(2절)** |
| audit의 `list_sha256`은 LF 기준 계산인데 Windows에서 파일은 CRLF | 목록과 보고서를 바이트(LF)로 기록하고, 해시는 그 바이트의 해시(4절) |
| 공개 runner 경로 예외를 정확한 NumPy 근거와 파일로 한정 | 정확한 두 곳만(5절) |

## 2. 원인 (R3의 수정이 절반이었던 이유)

R3는 캐시 폴더를 **언제** 정하는지(Numba를 import하기 전)를 고쳤지만, Numba가 그 폴더를 **어떤 방식으로** 쓰는지는 검증하지 못했습니다. 검수가 짚은 대로 Numba 0.68.1 `core/caching.py`를 읽고 같은 상황을 실제 Numba로 재현했습니다.

1. `UserProvidedCacheLocator`(`NUMBA_CACHE_DIR`를 따르는 쪽)는 함수의 **Python 소스 파일이 없으면 `None`을 반환**합니다. 패키지된 EXE에는 소스 파일이 없습니다.
2. 다음 `UserWideCacheLocator`는 frozen 프로그램을 받아 주지만 **자기 폴더를 `appdirs`로 직접 정합니다.** 격리했거나 비어 있는 Windows 프로필에서는 이것이 상대 경로 `numba/Cache`가 되어 **현재 작업 폴더 아래**에 생깁니다. 그래서 지정한 폴더는 0개, 시작한 폴더에는 88개였습니다.
3. 재현 시험(`test_diagnosis_numbas_own_locators_ignore_the_chosen_folder…`): 소스 파일이 없는 함수에서 Numba 기본 locator들은 지정 폴더를 **비워 둔 채** 다른 곳에 캐시를 썼습니다.

R3의 자체 점검에도 결함이 있었습니다. "캐시 시간"을 저장 단계가 커널을 이미 컴파일한 **뒤에** 재서 0.01~0.04초로 나왔습니다(같은 프로세스). 이번에는 시작 때 **가장 먼저** 재도록 순서를 바꿨습니다.

## 3. 수정

- **`build/numba_cache.py`:** `PackagedCacheLocator`와 `install_packaged_locator()`.
  - 스테이블 후보 패키지에서는 이 locator가 **유일한** locator입니다. Numba의 다른 locator(작업 폴더·AppDirs·소스 옆)가 목록에서 빠지므로 폴백이 존재하지 않습니다.
  - 루트는 `choose_cache_dir()`가 고른 **절대 경로**(환경변수 `NUMBA_CACHE_DIR` 명시 지정이 우선, 기본은 `%LOCALAPPDATA%\EarthtoSpace\cache\numba`)입니다. 상대 경로는 거부합니다.
  - 폴더 이름은 모듈 이름(`game.core.engine` 등)이라 어떤 PC의 경로도 들어가지 않습니다.
  - 신선도 표식은 **프로그램 파일 자체의 SHA-256**입니다. 같은 빌드는 캐시를 재사용하고, 새 빌드는 이전 컴파일 결과를 쓰지 않습니다.
  - 쓸 수 없으면 Numba가 오류로 멈춥니다(조용히 다른 곳에 쓰지 않음). 지정한 D: 폴더가 안 되면 C:로 가지 않고 종료 코드 2입니다. Numba 내부 인터페이스가 다르면 프로그램이 시작을 거부합니다.
  - 기존 M2 패키지와 소스 실행은 바꾸지 않았습니다(0.68의 `CacheImpl`과 이전 이름 `_CacheImpl` 둘 다 처리).
- **자체 점검(매 시작, 가장 먼저):** locator가 유일한지, 캐시 폴더가 설치 폴더 밖 절대 경로인지, 설치 폴더와 **작업 폴더**에 `.nbc/.nbi`나 `numba` 폴더가 없는지, **새 프로세스의 첫 커널 사용 시간**, 캐시 파일 이름·크기·**수정 시각**을 보고합니다.
- **프로브(두 번째 이후 시작은 새 프로세스):** 앞 시작과 비교해 캐시 파일이 **수정 시각까지 동일**해야 하고(다시 컴파일하거나 다시 쓰면 FAIL), 첫 사용 시간이 절반 이하로 줄어야 합니다(앞 시작이 3초 이상일 때). 시작한 작업 폴더에 캐시 파일이 생기면 FAIL입니다. 원본 자체 점검 JSON을 `reports`에 남깁니다.

**CI가 잡은 결함 (같은 날, 두 번째 실행):** 처음 시작(P1)은 캐시를 86개로 보고했는데 다음 시작(P2)은 88개로 시작했습니다. 저장·스냅샷 단계가 첫 사용 목록을 뜬 **뒤에** 커널 2개(`snapshot._pop_aggregates`)를 더 컴파일해서, "재사용"이 "새 파일 2개"로 보였습니다(프로브가 FAIL로 정확히 잡음). 보고하는 목록을 **시작의 맨 끝**에서 뜨도록 고쳤습니다(시험 포함). 같은 실행에서 P1은 냉간 53.4초였습니다(CI 러너, 새 프로세스).

## 4. audit 목록 해시

`write_text`가 Windows에서 LF를 CRLF로 바꿔 기록해 목록 파일의 실제 바이트와 기록된 `list_sha256`이 어긋났습니다. 이제 목록과 JSON 보고서를 **바이트(LF)로 직접** 쓰고 `list_sha256`은 그 바이트의 해시입니다. 시험: 파일에 CR이 없고 해시가 파일과 같으며, CR을 붙이는 `write_text`로 바뀌어도 영향이 없습니다.

## 5. 공개 runner 경로 예외 (정확한 근거와 파일만)

GitHub가 호스트하는 runner의 프로필 이름(`runneradmin`)은 공개된 일회용 이름이고, NumPy가 공식 Windows wheel을 같은 서비스에서 빌드해 그 흔적이 wheel 안에 남아 있습니다. **wheel 자체를 받아 확인한 결과(numpy 2.2.6, win_amd64) 그 이름이 나오는 곳은 두 곳뿐입니다:** `numpy/__config__.py`(5회)와 `numpy-2.2.6.dist-info/DELVEWHEEL`(3회). 형태는 두 가지뿐입니다: cibuildwheel 임시 폴더(`…\AppData\Local\Temp\cibw-run-…`, 7회)와 빌더 Python의 pip 빌드 환경 임시 폴더(`…\AppData\Local\Temp\build-env-…\Scripts\python.exe`, `__config__.py`의 1회). 처음에는 앞의 형태만 인정했다가 CI의 감사가 뒤의 1회를 "설명 안 됨"으로 거부해서(frozen `numpy.__config__`의 2건), wheel을 다시 읽어 확인한 뒤 두 번째 형태를 명시했습니다.

그래서 예외는 정확히 `_internal/numpy-*.dist-info/DELVEWHEEL` 파일과 frozen 모듈 `numpy.__config__` 둘이고, **그 안의 모든 출현이 위 두 가지 임시 폴더일 때만** 허용합니다. 같은 텍스트가 다른 파일·다른 모듈에 있거나, 출현 중 하나라도 다른 용도이면 거부합니다(EXE, 데이터, 자산, 테마, `STAGE_MANIFEST.json`, 다른 dist-info, `game/build/tools` 모듈 각각 시험). 실제 사람 이름은 어디서도 허용하지 않습니다. 허용된 항목은 보고서에 이름으로 남습니다.

## 6. 확인 (로컬, 리눅스 샌드박스)

- **Numba 0.68.1 + 소스 없는 함수 재현:** 기본 locator는 지정 폴더를 비우고 다른 곳에 씀 → 새 locator는 모든 파일이 지정 폴더의 모듈별 하위 폴더에만 생김(작업 폴더와 홈 비어 있음).
- **실제 게임 커널, 새 프로세스 3번:** 53.5초 → 0.78초 → 0.68초. 캐시 파일 86개가 **크기와 수정 시각까지 동일**, 상태 해시 동일, 작업 폴더에 `numba` 없음.
- **새 테스트:** 캐시 18, audit 41, 프로브/수명주기 35, 자체 점검 18 포함 설치 관련 통과(CI에서 Windows 포함 재확인).
- 승인 자산 스테이징: 203개, 306,110,427바이트, `tree_sha256 816da4c6…` 그대로. #49 병합 후에도 동일.

## 7. CI와 미검증

이 문서는 CI 실행 **전에** 커밋하므로 실행 결과는 담지 않습니다. 정확한 SHA의 main CI 8개, 설치 CI 2개, 포터블 냉간/온간(새 프로세스 3번), 설치·제거·재설치 시험, Setup SHA와 목록 검증은 최종 보고(대화)에 실행 ID와 함께 적습니다. Windows에서 실제 EXE로 직접 확인한 것은 이 보고 시점에 **없습니다**(CI와 독립 Windows 검수가 확인할 항목). 사람이 창을 눌러 하는 시험, Program Files 설치, 실제 사용자 PC, 백신·SmartScreen도 미검증입니다. 제거해도 캐시 폴더(`%LOCALAPPDATA%\EarthtoSpace\cache`)는 남습니다(저장·모드와 별개이며 언제든 다시 만들어짐).
