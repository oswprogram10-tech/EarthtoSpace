# 천체 자료 설치본 인수 검사 준비 R1 (Windows 실기 전 준비)

브랜치 `build/installer-celestial-metadata-acceptance-r1`
- 천체 자료 R1 cross59(`build/installer-celestial-metadata-r1-cross59`, `c9b2abf`) 위에 만든 별도 후보다.
- R3 교차본(`build/installer-report-guard-r3-cross59`)과 분리되어 있다.
- main 병합·PR·RC·배포 없음.
- 바꾸지 않은 것: 게임 코드, 자료, 자산, 날짜, 행성 모델, 과학 값, 기본값, 게임 진행.
- 넣지 않은 것: GLB, 커널, 내려받기, 기본 켜짐, 권리 결정.
- Windows 검사표: `docs/installer_celestial_acceptance_matrix.md`.

## 1. 바뀐 것

1. **패키지 자가 시험에 검사표 경우를 넣었다** (`build/installer_selftest.py`)
   - `EARTHTOSPACE_SELFTEST_SKY_CASE`로 경우 하나를 고른다.
   - 게임 자신의 입구(`dated_sky.load_source()`, 게임이 읽는 환경 변수 그대로)와 게임의 DatedScene·날짜 정보 창 글로 판정한다.
   - 경우: `none`, `base`, `full`, `sat-missing:<파일>`, `sat-rejected:<파일>`, `base-missing:<파일>`, `base-bad:<파일>`, `pair-mismatch`.
   - 위성 묶음(파일 → 위성)은 설치본에 든 카탈로그의 NAIF 번호와 외부 목록의 `used_pairs`에서 읽는다. 하드코딩하지 않았다.
   - 이 변수가 없으면 예전 자가 시험과 같다.
2. **`tools/installed_metadata_pair_check.py`**
   - 설치·스테이징된 자료 짝의 원본 바이트를 다음 넷과 비교한다:
     - 그 커밋의 git blob(`git cat-file`)
     - 정책 고정 SHA-256
     - `STAGE_MANIFEST.json` 기록(그 `source_commit`도 같은 커밋이어야 함)
     - 외부 목록 안의 카탈로그 SHA
   - JSON을 다시 쓰지 않는다. CRLF, BOM, 내용은 같지만 다시 쓴 JSON은 모두 "다름"으로 나온다.
3. **`tools/sky_external_files_check.py`**: 외부 파일 9개(기본 4개 SHA-256, 위성 5개 MD5)를 네트워크 없이 검사한다. 합계는 4,367,286,448 B다.
4. **`tools/ci_celestial_acceptance.py`와 설치 프로그램 CI 두 단계**
   - 패키지 단계:
     - 원본 복사본의 짝 = 커밋된 blob.
     - 깨끗한 환경의 `none`.
     - 버릴 복사본의 `pair-mismatch`.
   - 설치 단계:
     - 실제 설치 폴더의 짝 = 커밋된 blob.
     - 설치본의 `none`.
     - 가짜 외부 폴더 두 개(설치 폴더 밖 하나, 안 하나)를 만든다. 진짜 커널이 아니라 이름만 같은 파일 9개씩이다. 제거 뒤에도 바이트가 그대로인지 본다.
5. **연결 방법 문서**
   - 게임에는 폴더 설정 화면이 없다. 지원하는 연결은 환경 변수 3개뿐이다.
   - 사용자 환경 변수로 지정하는 방법, 끄는 방법, 문제가 있을 때 화면에 나오는 이유와 안내문을 검사표 문서 2절에 적었다.

## 2. 확인 (숫자)

### 실제 공식 커널로 돌린 리눅스 패키지

- 이 브랜치 커밋 `2338634`에서 스테이징하고 PyInstaller 6.22.3으로 빌드했다.
- 감사 OK. 파일 631개, EXE 안 모듈 1545개 검사, 거절 0.

| 경우 | 종료 코드 | 날짜 있는 천체(네 날짜) | 위성 상태 |
|---|---|---|---|
| none | 0 | 0, 0, 0, 0 | OFF |
| base (위성 폴더만 지정, 스위치 없음) | 0 | 10, 10, 10, 10 | OFF |
| full | 0 | 29, 29, 29, 29 | OPEN |
| full 다시 열기 | 0 | 29 ×4, 날짜 정보 글 해시 같음 | OPEN |
| sat-missing:jup365.bsp | 0 | 25 ×4(목성 위성 4개만 빠짐) | OPEN |
| sat-rejected:ura184_part-3.bsp (1바이트 손상) | 0 | 24 ×4(천왕성 위성 5개만 빠짐) | OPEN |
| full 복구 | 0 | 29 ×4 | OPEN |
| base-missing:moon_pa_de440_200625.bpc | 0 | 0 ×4, 이유에 그 파일 하나만 | NO_BASE |
| base-bad:pck00011.tpc | 0 | 0 ×4, "손상되거나 다른 파일 1개: pck00011.tpc" | OFF |
| pair-mismatch (버릴 복사본) | 0 | 10 ×4, 짝 거절(ManifestError) | FAILED |

- 일부러 틀린 기대를 넣은 경우 3가지는 모두 종료 코드 1이었다.
  - `jup365.bsp`를 뺀 폴더에 `sat-missing:mar099.bsp`.
  - 스위치를 켠 채 `base`.
  - 위성 폴더 없이 `full`.
- "관측"으로 잘못 표시된 위치는 0개다. 근거 단어는 `fitted_unsplit`, `predicted`뿐이다.
- 외부 파일 검사: 정상 9/9개, 4,367,286,448/4,367,286,448 B.
- 설치본 복사의 짝 검사: `RESULT OK`(설치된 원본 바이트 = 커밋 `2338634`의 blob = 정책 고정값 = STAGE_MANIFEST).
- CI 도구의 `--dist` 3행(P1, N1, M1)을 리눅스 패키지에서 돌렸고 모두 PASS였다.

### 스테이징이 커밋된 blob에서 바이트까지 같은지

- 스테이징 결과의 `tree_sha256`은 `26de7e5592ba16b481b114be841722d6e19754ecadd0cd680a8a468977b82134`다.
- 이 값은 세 커밋에서 같았다: 천체 자료 R1 `8c8ce5b`, 시험용 중간 커밋, 이 브랜치 `2338634`.
- 즉 R1 이후 스테이징되는 205개 파일의 바이트는 바뀌지 않았다.

### 시험

- 새 시험 `tests/test_installer_celestial_acceptance.py`: 커널 없이 30 통과 / 6 건너뜀. 실제 커널을 주면 천체 자료 R1 시험과 합쳐 60개 모두 통과.
- 설치 프로그램 시험 전체: 345 통과 / 7 건너뜀.
- 빠른 시험 전체(새 venv, `-m "not slow"`, 시험 파일 253개를 하나씩): **4820 통과 / 1 실패 / 131 건너뜀**.
  - 실패 1개는 `test_build_m1_app`의 속도 기준(주 계산 평균 10 ms 이하)이다. 패키지 빌드·커널 시험과 동시에 돌린 때 측정값은 37 ms였다.
    - 결정론, 파산 0, 생활수준 변화 등 나머지 기준은 그때도 통과했다.
    - 기계가 한가할 때 이 파일만 다시 돌리자 세 번 모두 통과했다.
- CI(코드 커밋 `2338634`):
  - 설치 프로그램 CI 성공: 리눅스 11단계, Windows 27단계.
  - Windows payload는 486개다. 두 자료 파일이 고정 SHA 그대로이고 커널·GLB·yaml은 0개다. 감사 OK, 설치 경로 3가지와 이동식 모두 PASS.
  - Windows 러너에서 인수 6행 모두 PASS:
    - P1: 복사본의 짝 = `2338634`의 blob.
    - N1: 깨끗한 환경의 `none`.
    - M1: 버릴 복사본의 `pair-mismatch`.
    - I1: 실제 설치 폴더의 짝 = blob.
    - N2: 설치본의 `none`.
    - U1: 제거 뒤 밖·안 가짜 외부 폴더의 9개씩 파일이 바이트 그대로, 설치된 짝은 사라짐.
- 최종 커밋의 CI 결과는 최종 보고에 적는다(이 문서 커밋이 SHA를 바꾸므로).

## 3. 실행하지 못한 것 (NOT_RUN / 미검증)

- **Windows 실기 검사표: NOT_RUN.** 독립 Codex가 D:에서 돌릴 몫이다. 이 결과를 Windows 독립 GO로 부르지 않는다.
- CI에는 커널이 없다. 그래서 base, full, 위성·기본 파일 문제, 복구, 외부 파일 9개 보존은 CI에서 NOT_RUN이다.
  - 이 경우들은 리눅스 패키지에서만 실제 커널로 확인했다.
  - CI는 가짜 외부 파일로 제거 뒤 보존만 확인한다.
- **GLB 실제 바이트: NOT_RUN.** 42개 실제 모델 준비는 별도 작업이다.
- 로컬 D: Windows 작업은 하지 않았다. 모두 클라우드에서 했다.

## 4. 남은 문제

- 폴더를 고르는 설정 화면은 없다. 지금은 환경 변수가 유일한 연결 방법이다. 화면을 만들지는 별도 결정이다.
- 카탈로그 설명문의 옛 문장은 그대로다(R1 보고서 5절).
