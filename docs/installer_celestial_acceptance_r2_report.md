# 천체 자료 설치본 인수 검사 R2: 보고서가 그 경우를 실제로 증명해야 통과

- 브랜치: `build/installer-celestial-acceptance-r2`. R3 전용, 시험용 천체 묶음과는 따로 둔다.
- 바탕: 천체 자료 강화 `67161c3`과 R3 cross61 `a17e243`을 합친 `07457f0`. 충돌은 HANDOFF에서만 났다.
  - blob 비교: 1,593개는 cross61과 같고, 23개는 천체 자료 후보와 같다. 그 밖의 파일은 0개다.
- 커밋:
  - `8215aa9`: 코드.
  - `a95d291`: 시험, 실제 보고서, 문서, 평가기 수정 1건.
  - 이 문서 커밋.
- 게임 동작은 바꾸지 않았다.
  - 바꾼 것은 진단 도구의 정확성뿐이다.
  - 126개 PENDING은 그대로다. 등록기, 권리, 묶음 활성화도 바꾸지 않았다.
  - 공식 커널은 새로 받지 않았다. 캐시된 정확한 파일 9개(4,367,286,448 B)를 썼다.
- 강화 `5fab1b1`(.tf/.tm 확장자, GLB 기록의 엄격한 필드)을 먼저 확인했다. 그것과 겹치는 일은 하지 않았다.

## 1. 무엇이 바뀌었나

### 1-1. 인수 판정 (`tools/ci_celestial_acceptance.py`)

이전에는 종료 코드 0과 `passed: true`만 봤다. 그래서 다음이 통과했다:
- 옛 `f8286ec`의 `no-kernel.json`(`sky_case`가 없음)이 N1/M1/N2를 통과했다.
- 가짜 full29 보고서가 통과했다. 날짜가 하나뿐이고, OPEN이며, 하위 검사 하나가 실패했고, 거절 이유가 없는 보고서였다.

이제 `evaluate(report, case, nonce, exe_sha256, commit)`가 다음을 **모두** 확인한다.
- **새 보고서인가.**
  - 실행 전에 옛 보고서를 지운다.
  - 이번 실행의 표식(`EARTHTOSPACE_SELFTEST_NONCE`)이 보고서에 그대로 있어야 한다.
  - 보고서 형식은 `ets-installer-selftest/2`여야 한다.
- **요청한 경우**와 보고서의 `requested_sky_case`, `sky_case.case`가 같은가.
- **실행 파일과 빌드**가 맞는가.
  - `frozen`, EXE SHA-256.
  - `STAGE_MANIFEST`의 `source_commit` = 후보 커밋.
- **하위 검사**: 모두 통과했고, 그 경우에 필요한 검사가 이름으로 있는가.
- **네 날짜**:
  - 정확히 1836-01-01 / 1957-10-04 / 2035-01-01 / 2100-12-31인가.
  - 날짜마다 천체 수와 그린 위성 수가 맞는가.
  - 위성마다 근거 단어가 고정표와 같은가:
    - 1836: fitted 13, predicted 6 (포보스, 데이모스, 미란다, 아리엘, 움브리엘, 트리톤)
    - 1957: fitted 19
    - 2035·2100: predicted 19
- **위성 상태와 이유**를 확인한다:
  - 상태와 이유 글의 앞부분
  - 파일 상태
  - 빠진 묶음의 위성별 정확한 이유
  - 기본 파일 이유
  - 짝 거절이면 `ManifestError`와 정확한 거절 이유("is not that of the catalogue read")
- **증거 종류**를 구분한다: `official-kernels`, `no-kernels`, `official-kernels (one base file withheld on purpose)`.
- 저장된 보고서를 다시 판정하는 명령: `--replay <보고서> --case --commit --exe-sha256 --nonce`. 종료 코드 0이면 통과, 1이면 실패, 2면 사용법 오류다.

### 1-2. 자가 시험 (`build/installer_selftest.py`)

- 보고서에 다음을 적는다: nonce, 요청 경우, 빌드 정보.
  - 빌드 정보: frozen, EXE 이름과 SHA, `STAGE_MANIFEST`의 커밋·tree·파일 수, 그 SHA.
- 짝 거절 단계의 판정을 좁혔다.
  - 이전에는 전혀 다른 OSError도 "기대한 거절"로 통과했다(185–192행).
  - 이제는 정확한 거절 이유가 있는 `ManifestError`만 통과한다.
- 위성 판정도 고쳤다.
  - 이전에는 위성 19개가 모두 predicted여도 통과했다(482–498행). 실제 1957은 fitted 19다.
  - 이제는 날짜별 고정 근거표, 네 날짜, 경우별 상태를 강제한다.
- `verify_bundle`이 다음을 문제로 잡는다:
  - 같은 경로가 두 번 있음(대소문자, `\`, `_internal/`, `..` 포함)
  - `totals.files` 불일치
  - tree 해시 불일치
  - 앱 폴더 밖의 둘째 사본
- 판단은 첫 줄 기준이다. 뒤의 맞는 줄이 앞의 틀린 줄을 가리지 못한다.

### 1-3. 짝 검사 (`tools/installed_metadata_pair_check.py`)

- 중복 경로가 있어도 앞의 틀린 기록을 뒤의 맞는 기록이 덮지 못한다.
  - 이전에는 63행에서 덮었다.
  - 틀림→맞음 중복도, 맞음 두 번 중복도 거절한다.
- `source_tree`가 그 커밋의 tree인지 확인한다. 이전에는 확인하지 않았다.
- 파일 목록이 그 커밋을 스테이징한 205개와 정확히 같아야 한다.
- 정해진 자리는 하나다(`_internal`).
  - 맨 위 사본은 맞든 깨졌든 거절한다.
  - 이전 S32 검사는 맨 위 사본이 깨져 있어도 맞는 `_internal` 사본을 골라 통과시켰다.

### 1-4. GLB 허용 목록 (`tools/body_glb_release_allowlist.py`)

- 경로를 정규화한다(`\`, `%2F` 같은 퍼센트 인코딩, 대소문자).
  - 시험용 원본의 별칭을 거절한다. 예: `tests\pack\body.glb`가 통과하던 결함(45/114/158–160행).
- 허용 항목마다 페이로드에서 **정확히 한 번** 찾아야 한다.
  - 없으면 거절한다: 빈 페이로드가 승인 목록을 통과하던 결함.
  - 두 번 있으면 거절한다: `_internal`을 떼면 겹치던 결함.
- 정해진 자리가 아니면 거절한다.

## 2. 어떻게 확인했나 (수치)

### 실제 패키지 보고서 (Linux PyInstaller, `8215aa9`)

- 단계: 205개, `tree_sha256 26de7e5592ba…`. 강화 R1과 같다.
- 11경우를 공식 커널로 실제 실행했다. 11개 모두 엄격 판정을 통과했다.
- 기대를 틀리게 넣은 3경우는 종료 코드 1이었다(정상).

| 보고서 | 증거 | 날짜별 천체 / 위성 | 위성 상태 |
|---|---|---|---|
| 00-none | no-kernels | 0 / 0 | OFF |
| 01-base | official-kernels | 10 / 0 | OFF |
| 02·03·06-full | official-kernels | 29 / 19 | OPEN |
| 04-sat-missing jup365 | official-kernels | 25 / 15 | OPEN (갈릴레이 위성 4개 "위성 커널 파일 없음") |
| 05-sat-rejected ura184 | official-kernels | 24 / 14 | OPEN (천왕성 위성 5개 "검사 실패") |
| 07-base-missing moon_pa | 일부러 뺀 공식 커널 | 0 / 0 | NO_BASE |
| 08-base-bad pck00011 | 일부러 뺀 공식 커널 | 0 / 0 | OFF |
| 09-pair-mismatch | official-kernels | 10 / 0 | FAILED (정확한 거절 이유) |
| 10-pair-mismatch | no-kernels | 0 / 0 | NO_BASE |

- 이 11개 보고서를 시험 자료로 넣었다: `tests/data/acceptance_r2_reports`.
  - 폴더 경로만 가렸고, 판정에 쓰는 값은 그대로다.
  - 실행마다의 nonce, EXE SHA, 커밋도 함께 넣었다.
- 실제 full 보고서에서 평가기 결함 하나를 찾았다.
  - 위성 파일 표에 `pck00011.tpc`도 나온다(위성과 같이 읽음).
  - 고친 규칙: 위성 파일 5개는 정확히 비교하고, 그 밖의 파일은 `ok`여야 한다.

### 시험

- 새 `tests/test_installer_acceptance_evidence_r2.py`: 96개.
  - 처음 95개를 `8215aa9` 이전 코드(`07457f0`)에 돌리면 89개가 실패한다.
  - 내용:
    - 실제 보고서 재판정
    - 옛 보고서와 가짜 보고서 거절
    - 전체 보고서 변형 24종, 짝 거절 변형, 이유 변형
    - OSError는 기대한 거절이 아님
    - 고정 근거표 = 카탈로그
    - 묶음과 짝 중복, 맨 위 사본
    - GLB 별칭 14개와 정상 원본 4개
    - 정확히 한 번 규칙
    - 126 PENDING 그대로
  - 공식 커널이 있을 때만 도는 시험 1개: 모든 위성을 predicted로 바꾸면 자가 시험이 실패한다. CI에는 커널이 없으므로 건너뛴다.
- 기존 인수·천체 자료·강화 시험: 178 통과, 7 건너뜀(커널 없음).
  - 고친 것은 가짜 STAGE_MANIFEST 자료뿐이다(실제 stager로 만들기, `totals`·tree 해시 추가). assert는 느슨하게 하지 않았다.
- 빠른 시험 전체(`a95d291`, 파일 259개를 하나씩): 5,152 통과 / 0 실패 / 132 건너뜀.
- CI(`a95d291`):
  - CI 8/8 성공(run 51308359122).
  - 설치 기초 CI 성공(run 51304431938):
    - Linux 565 통과 / 8 건너뜀.
    - Windows 562 통과 / 12 건너뜀.
    - 단계 tree `26de7e55…`(Linux = Windows, 매니페스트 바이트 동일).
    - P1 원본 바이트 짝, N1 none, M1 짝 거절(ManifestError), N2 설치본 none: 모두 PASS. 증거는 no-kernels.

## 3. Windows 검증자에게

- `docs/installer_celestial_acceptance_matrix.md` 3-1절:
  - 경우마다 nonce를 정하고, 옛 보고서를 지운 뒤 실행한다.
  - `--replay`로 다시 판정한다. 기대 출력: `REPLAY <경우>: PASS (official-kernels)`.
- 5절: 짝 검사가 R2부터 중복, `source_tree`, 205개 목록, 맨 위 사본도 "DIFFERENT"로 낸다.
- 공식 커널 9개는 이미 있는 정확한 캐시를 그대로 쓴다. 새로 받지 않는다.

## 4. 남은 문제

- **Windows 실기 재검증: 미검증.** 이 문서는 준비다. "Windows GO"라고 쓰지 않는다.
- CI에는 커널이 없다. 그래서 A2–A4, B, C, E, G 경우는 CI에서 NOT_RUN이다.
- 실제 GLB 바이트, 승인, 권리는 이 브랜치 범위가 아니다. 승인 0, 126 PENDING 그대로다.
- PR과 병합은 하지 않는다. 독립 검증을 기다린다.
