# 천체 자료 설치본 인수 검사표 (Windows 실기용 준비)

이 문서는 나중에 독립 검수자(Codex)가 **설치된 EXE**로 돌릴 검사 순서와 기대값을 정리한 것이다.
- 클라우드에서는 Windows 실기를 돌리지 않았다. Windows 실기 결과는 **NOT_RUN**이다.
- 같은 경우를 리눅스 패키지와 실제 공식 커널로 미리 돌린 결과는 `docs/installer_celestial_acceptance_r1_report.md`에 있다.
- 지켜야 할 것:
  - 게임은 커널을 내려받지도, 설치본에 넣지도, 스스로 켜지도 않는다.
  - GLB 모델은 넣지 않는다.
  - 모든 작업은 **D: 드라이브에서만** 한다. 다른 드라이브로 대신하지 않는다.

## 1. 외부 파일 (필수 9개, 합계 4,367,286,448 B)

| 묶음 | 파일 | 크기(B) | 확인 값 |
|---|---|---:|---|
| 기본(base, 4개, 132,814,000 B) | `de440.bsp` | 119,799,808 | SHA-256 `a4ce9bf9…` |
| | `pck00011.tpc` | 131,226 | SHA-256 `3dff7b1d…` |
| | `moon_pa_de440_200625.bpc` | 12,863,488 | SHA-256 `60cd55aa…` |
| | `moon_de440_250416.tf` | 19,478 | SHA-256 `a47c71e9…` |
| 위성(satellite, 5개, 4,234,472,448 B) | `mar099.bsp` (포보스·데이모스) | 1,227,574,272 | MD5 `46f5740f…` |
| | `jup365.bsp` (갈릴레이 위성 4개) | 1,136,581,632 | MD5 `9dcee11a…` |
| | `sat441.bsp` (토성 위성 7개) | 661,592,064 | MD5 `0d081d7e…` |
| | `ura184_part-3.bsp` (천왕성 위성 5개) | 386,885,632 | MD5 `cf24471f…` |
| | `nep098_part-1.bsp` (트리톤) | 821,838,848 | MD5 `e83c4bf7…` |

- 해시 전체 값과 공식 링크는 도구로 본다: `python tools/sky_external_files_check.py`(폴더를 주지 않으면 목록만 출력).
- 기본 4개는 `assets/sky/kernel_manifest.json`에 SHA-256이 고정되어 있다.
- 위성 5개는 NAIF가 공개하는 MD5를 쓴다. 이 값은 설치본에 든 `assets/sky/s32_ext_manifest.json`에 있다.
- 파일은 직접 받아서 두 폴더에 둔다.
  - 이름과 내용을 바꾸지 않는다.
  - 설치 폴더 **밖**에 두기를 권한다. 예: `D:\ETS-kernels\base`, `D:\ETS-kernels\satellites`
  - 설치 폴더 안에 두어도 제거 프로그램(`unins000.exe`)은 자기가 설치한 파일만 지운다(`installer_stable1.iss`에 `[UninstallDelete]` 없음).

## 2. 플레이어가 파일을 연결하는 방법 (환경 변수만 지원)

게임에는 폴더를 고르는 설정 화면이 없다. 지원하는 연결 방법은 **환경 변수뿐**이다. 내려받기도, 기본 켜짐도 없다.

| 변수 | 뜻 | 기본 |
|---|---|---|
| `EARTHTOSPACE_SKY_KERNEL_DIR` | 기본 4개가 든 폴더 | 없음 → 기존 도식 하늘 |
| `EARTHTOSPACE_SKY_SATELLITE_DIR` | 위성 커널 5개가 든 폴더 | 없음 |
| `EARTHTOSPACE_SKY_SATELLITES` | `1`이면 위성 19개를 켬 | 꺼짐(폴더만 지정해서는 켜지지 않음) |

사용자 환경 변수로 지정하는 예(PowerShell, 관리자 권한 불필요). 지정한 뒤 게임을 다시 시작한다.

```powershell
[Environment]::SetEnvironmentVariable("EARTHTOSPACE_SKY_KERNEL_DIR", "D:\ETS-kernels\base", "User")
[Environment]::SetEnvironmentVariable("EARTHTOSPACE_SKY_SATELLITE_DIR", "D:\ETS-kernels\satellites", "User")
[Environment]::SetEnvironmentVariable("EARTHTOSPACE_SKY_SATELLITES", "1", "User")
```

- 끄거나 연결을 끊으려면 같은 명령에서 값 자리에 `$null`을 넣는다.
- 파일이 없거나 틀리면 게임은 멈추지 않는다.
  - 기본 파일에 문제가 있으면 날짜 정보 창에 기존 도식 하늘과 이유(어느 파일이 없거나 손상되었는지)가 나온다.
  - 연결 안내문도 함께 나온다: "…`EARTHTOSPACE_SKY_KERNEL_DIR`로 지정하고 게임을 다시 시작하세요. 게임은 이 파일을 포함하거나 내려받지 않습니다."
  - 위성 파일 하나에 문제가 있으면 그 파일의 위성만 이유와 함께 빠진다.

## 3. 검사 환경 (깨끗한 D: 프로필)

1. 저장소 밖에서 한다. 개발용 `.venv`나 PATH를 물려받지 않은 새 PowerShell을 쓴다.
   - 검사 전에 `Get-ChildItem Env:EARTHTOSPACE_*`로 확인한다. 아무것도 없어야 한다.
2. 설치, 사용자 데이터, 출력, 커널은 모두 D: 아래 새 폴더에 둔다. 예:
   - 설치: `D:\ETS-accept\install`
   - 사용자 데이터: `D:\ETS-accept\ud`
   - 출력: `D:\ETS-accept\out`
   - 커널: `D:\ETS-kernels\…`
3. 설치는 조용히, 사용자 단위로 한다(관리자 권한 불필요):
   `EarthtoSpace_Setup_1.0.0-candidate.0.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /CURRENTUSER /DIR=D:\ETS-accept\install`
4. 경우 하나는 새 PowerShell 창 하나에서 돌린다. 그 창에서만 환경 변수를 설정한다(`$env:...`). 사용자 전체 설정은 바꾸지 않는다.

자가 시험 한 번의 공통 변수:

```powershell
$env:EARTHTOSPACE_SELFTEST = "1"
$env:EARTHTOSPACE_USER_DATA = "D:\ETS-accept\ud"
$env:EARTHTOSPACE_SELFTEST_OUT = "D:\ETS-accept\out\<경우>.json"
$env:EARTHTOSPACE_SELFTEST_SKY_CASE = "<경우>"
$env:EARTHTOSPACE_SELFTEST_NONCE = [guid]::NewGuid().ToString("N")   # R2: 이번 실행의 표식(보고서에 그대로 적힘)
Remove-Item -ErrorAction SilentlyContinue "D:\ETS-accept\out\<경우>.json"   # R2: 옛 보고서를 지우고 시작
& "D:\ETS-accept\install\EarthtoSpace.exe"; $LASTEXITCODE   # 0 = 그 경우의 기대대로
```

### 3-1. 보고서 판정 (인수 검사 R2: 종료 코드만 보지 않는다)

종료 코드 0과 `passed: true`만으로는 통과가 아니다. 보고서가 그 경우를 실제로 증명하는지 저장소 도구로 다시 판정한다:

```powershell
$exe = (Get-FileHash D:\ETS-accept\install\EarthtoSpace.exe -Algorithm SHA256).Hash.ToLower()
python tools/ci_celestial_acceptance.py --replay D:\ETS-accept\out\<경우>.json --case <경우> `
  --commit <후보 SHA> --exe-sha256 $exe --nonce $env:EARTHTOSPACE_SELFTEST_NONCE
# 기대: "REPLAY <경우>: PASS (official-kernels)"  (A1·D1의 커널 없는 실행은 no-kernels)
```

이 판정은 다음을 모두 확인한다.
- 새 보고서인지(이번 실행의 표식), 보고서 형식 `ets-installer-selftest/2`.
- 요청한 경우와 보고서의 경우가 같은지.
- 실행한 EXE가 그 EXE인지(SHA-256), 빌드 커밋이 후보 SHA인지(`STAGE_MANIFEST`).
- 모든 하위 검사 통과, 그 경우에 꼭 필요한 검사가 이름으로 있는지.
- 네 날짜 모두, 날짜마다 기대 천체 수, 그린 위성 수, 위성마다의 근거 단어:
  - 1836: `fitted_unsplit` 13, `predicted` 6
  - 1957: `fitted_unsplit` 19
  - 2035·2100: `predicted` 19
- 위성 상태와 그 이유 글, 파일 상태, 거절이라면 정확한 거절 이유.
- 보고서가 실제 공식 커널 증거(`official-kernels`)인지, 커널 없는 실행(`no-kernels`)인지도 알려 준다.

**인수 검사 R3**: 보고서의 칸들이 서로 맞는지도 본다. 실제로 맞는 보고서에서 칸 하나만 고쳐도 FAIL이고, `--replay`는 종료 코드 1이다.
- 하늘 경우 칸이 정확히 다 있어야 한다. 빠진 칸도, 모르는 칸도 안 된다. 칸마다 형식(참/거짓, 글, 표)도 맞아야 한다.
- 경우마다 정해진 값:
  - 커널 폴더 지정, 위성 폴더 지정, 위성 스위치.
  - 커널 상태 코드: `none`=`DIR_NOT_SET`, `base`·`full`·위성 경우=`READY`, `base-missing`=`FILE_MISSING`, `base-bad`=`SIZE`/`HASH`.
- 상태 코드와 기본 파일 4개의 상태가 같은 이야기를 해야 한다. 예: `READY`이면 4개 모두 `OK`.
- 다시 계산해서 같아야 하는 값:
  - 기본 천체력 이유 글: 게임의 `game/sky/status.reason`으로 다시 만든다.
  - 위성 상태와 그 글: 스위치 → 기본 자료 → 위성 폴더 순서의 게임 규칙으로 다시 정한다.
- 위성 파일 표: OPEN이면 위성 커널 5개와 `pck00011.tpc`가 정확히 있어야 한다. OPEN이 아니면 비어 있어야 한다.
- 날짜마다:
  - 근거 합계(`evidence`)는 위성마다의 단어를 다시 센 값이어야 한다. `observed`는 나올 수 없다.
  - 그린 위성 + 거절된 위성 = 19개.
  - 날짜별 천체 수 = 기본 10개(자료가 있을 때) + 그린 위성 수.
- `sky_metadata`는 정확히 정책 고정값의 짝이어야 한다. `pair-mismatch`에서는 정확히 `ManifestError` 거절이어야 한다.

**인수 검사 R4**: 칸의 모양만 보지 않고, 보고서 없이 따로 계산한 값과 정확히 같은지 본다.
- 형식까지 같아야 한다. JSON `false`는 `0`이 아니고 `true`는 `1`이 아니다(R3까지는 Python 비교라 `false`가 0으로 통과했다).
- 따로 계산하는 값(보고서에서 베끼지 않는다):
  - 설치 폴더의 실제 EXE 이름·SHA-256, EXE 옆 `STAGE_MANIFEST.json`의 SHA-256·커밋·파일 수·tree 해시(파일 목록으로 다시 계산).
  - 소스 트리: 저장소 git의 `<후보 SHA>^{tree}`. git에 그 커밋이 없으면 **NOT_VERIFIED**(통과로 치지 않음).
  - 설치 폴더 파일을 검사 도구가 직접 `STAGE_MANIFEST.json`과 비교(EXE 자체 검사 결과를 믿지 않음).
  - 하늘 경우 전체(보고서 글 SHA-256 포함): 같은 커밋의 소스 코드가 별도 프로세스에서, 같은 `EARTHTOSPACE_SKY_*` 변수로 다시 계산한다.
- 그래서 `--replay`에는 설치 폴더(`--package`)나 그 폴더로 미리 만든 증거 파일(`--expected`)이 필요하다. 둘 다 없으면 결과는 PASS가 아니라 **NOT_VERIFIED, 종료 코드 3**이다.

```powershell
# EXE를 실행했던 것과 같은 창(같은 EARTHTOSPACE_SKY_* 변수)에서
python tools/ci_celestial_acceptance.py --replay D:\ETS-accept\out\<경우>.json --case <경우> `
  --commit <후보 SHA> --nonce $env:EARTHTOSPACE_SELFTEST_NONCE --package D:\ETS-accept\install
# 기대: "REPLAY <경우>: PASS (official-kernels)". 0 = PASS, 1 = FAIL, 3 = NOT_VERIFIED
# 증거 파일을 먼저 만들어 두려면: --make-expected D:\ETS-accept\out\<경우>.expected.json --case <경우> --commit <SHA> --package <설치 폴더>
```
- 저장소의 venv(EXE를 빌드한 것과 같은 판)로 실행한다. 다시 계산한 하늘 값이 다르면 FAIL이고, 다른 칸 이름이 그대로 나온다.

## 4. 검사표

"날짜 있는 천체"는 1836-01-01, 1957-10-04, 2035-01-01, 2100-12-31 네 날짜 각각에서 실제 위치가 있는 천체 수다. 결과 JSON의 `sky_case.dates[].dated_bodies`를 본다.

| # | 경우(`EARTHTOSPACE_SELFTEST_SKY_CASE`) | 추가 환경 변수 | 기대 |
|---|---|---|---|
| A1 | `none` | 없음 | 종료 코드 0. 네 날짜 모두 0개. 위성 `OFF`. 이유 "폴더가 지정되지 않음", 연결 안내문 있음 |
| A2 | `base` | `KERNEL_DIR`=기본, `SATELLITE_DIR`=위성(스위치는 설정 안 함) | 네 날짜 모두 **10**개. 위성 `OFF`(폴더만으로는 켜지지 않음) |
| A3 | `full` | A2 + `EARTHTOSPACE_SKY_SATELLITES=1` | 네 날짜 모두 **29**개. 위성 파일 6개 `ok`. 근거 단어는 `fitted_unsplit`/`predicted`뿐(`observed` 0) |
| A4 | `full` (다시 열기) | A3과 같음 | A3과 같은 `report_text_sha256`, 같은 숫자 |
| B1 | `sat-missing:jup365.bsp` | A3인데 위성 폴더에서 `jup365.bsp`를 뺀 **복사 폴더** | 25개. 빠진 것은 이오·유로파·가니메데·칼리스토, 이유 "위성 커널 파일 없음" |
| B2 | `sat-rejected:ura184_part-3.bsp` | A3인데 그 파일만 같은 크기로 1바이트 바꾼 **복사본** | 24개. 천왕성 위성 5개만 "위성 커널 파일 검사 실패" |
| B3 | `sat-missing:<다른 파일>` | 위와 같은 방식 | 29 − 그 파일의 위성 수(mar099 2, sat441 7, nep098 1) |
| C1 | `base-missing:moon_pa_de440_200625.bpc` | 그 파일만 뺀 기본 **복사 폴더** + 위성 켬 | 0개. 이유에 그 파일 이름 **하나만**. 위성 `NO_BASE`. 연결 안내문 있음 |
| C2 | `base-bad:pck00011.tpc` | 그 파일만 1바이트 바꾼 **복사본** | 0개. 이유 "손상되거나 다른 파일 1개: pck00011.tpc" |
| D1 | `pair-mismatch` | **버릴 설치본 복사본**에서 `_internal\assets\sky\s32_source_catalog.json` 끝에 줄바꿈 한 바이트를 더함 + A3 변수 | 종료 코드 0. 짝 거절됨(`sky_metadata.refused`). 묶음 검사의 차이는 그 파일 하나. 위성 `FAILED`, 날짜 있는 천체는 기본 **10**개 |
| E1 | 복구 | B1·B2·C1·C2 뒤에 원래 폴더로 A3 다시 | 다시 29개 |
| F1 | 제거 | `D:\ETS-accept\install\unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART` | 설치 폴더의 EXE와 두 자료 파일은 없어짐. 외부 커널 폴더 9개 파일은 그대로(아래 G1) |
| G1 | 외부 파일 보존 | 설치 전, 제거 후, 복구 후 | `python tools/sky_external_files_check.py --base D:\ETS-kernels\base --satellites D:\ETS-kernels\satellites` → 정상 9/9개, 4,367,286,448 B. 세 번 모두 같음 |

- 원본 커널 폴더는 절대 바꾸지 않는다. B·C 경우는 복사 폴더에서만 만든다.
- 폴더를 복사할 때 큰 파일은 하드 링크로 이어도 된다. 바꿀 파일 하나만 실제로 복사한다.
- 기대와 다른 경우를 넣으면 실패해야 한다(검사가 아무 경우나 통과시키지 않는지 확인).
  - 예: `jup365.bsp`를 뺀 폴더에 `sat-missing:mar099.bsp`를 넣으면 종료 코드 1이어야 한다.
- `EARTHTOSPACE_SELFTEST_SKY_CASE`를 주지 않으면 예전 자가 시험 그대로다. 커널 폴더 둘이 모두 있을 때만 위성 단계를 돌린다.

### 4-1. 명왕성·카론 행 (Pluto/Charon P1 R2, 따로 있는 행)

위 A1~G1은 숫자(0·10·29·25 등)와 검사를 **그대로** 둔다. 대신 이 행들은 이제 `EARTHTOSPACE_SKY_PLUTO`가 꺼져 있어야 한다.
켜진 채 A2·A3 등을 돌리면 종료 코드 1이고, "pluto-<경우> 행을 쓰라"는 이유가 나온다(29를 31로 몰래 바꾸지 않는다).

명왕성 행 공통 변수: `EARTHTOSPACE_SKY_PLUTO=1`, `EARTHTOSPACE_SKY_PLUTO_DIR`=공식 `plu060.bsp`가 든 폴더(135,207,936 B, 게임이 내려받지 않음).

| # | 경우 | 추가 환경 변수 | 기대 |
|---|---|---|---|
| P1 | `pluto-base` | A2 + 명왕성 변수(위성 스위치 없음) | 네 날짜 모두 **12**개. 위성 `OFF`. 명왕성 원본 `OPEN`, `plu060.bsp` `ok` |
| P2 | `pluto-full` | A3 + 명왕성 변수 | 네 날짜 모두 **31**개. 개요의 궤도선 9개(각 2점 이상), 목표 9개(명왕성 포함) |
| P3 | `pluto-sat-missing:jup365.bsp` | B1 + 명왕성 변수 | **27**개(31 − 갈릴레이 위성 4개) |
| P4 | `pluto-sat-rejected:<파일>` | B2 방식 + 명왕성 변수 | 31 − 그 파일의 위성 수 |
| P5 | `pluto-missing` | A3 + 명왕성 스위치, 명왕성 폴더는 `plu060.bsp`가 **없는** 빈 복사 폴더 | **29**개. 명왕성·카론 이유 "plu060 파일 없음". 개요 궤도선 **8**개(빈 선 없음), 명왕성 목표·표시 없음. 창이 닫히지 않음 |
| P6 | `pluto-rejected` | P5인데 `plu060.bsp`를 같은 크기로 1바이트 바꾼 **복사본** | 29개. 이유 "plu060 파일 검사 실패(손상되었거나 다른 파일)" |

- 네 날짜(1836-01-01, 1957-10-04, 2035-01-01, 2100-12-31)마다 명왕성·카론의 근거 단어는 `predicted`다. 화면 문구는
  1836·1957은 "과거 방향 역산(궤도 해의 관측 구간 1978-01-01 이전…)", 2035·2100은 "예측(궤도 해 작성 이후)"이어야 한다
  (`pluto.dates[].wording`이 backward·backward·forecast·forecast).
- 판정은 3-1과 같다: `python tools\ci_celestial_acceptance.py --replay <보고서> --case pluto-full ...`. 명왕성 행은
  보고서에 `pluto` 칸이 하나 더 있고, 옛 행에는 없다.
- 소스 실행으로 공식 파일에서 만든 여섯 행의 기록: `tests/data/pluto_r2_sky_cases.json`(EXE 기록 아님, 개수·상태·문구만).

## 5. 설치된 자료 짝이 커밋된 바이트와 같은지 (원본 바이트 그대로 비교)

JSON을 다시 쓰지 않고, 줄바꿈도 바꾸지 않은 원본 바이트로 비교한다.

- 저장소 도구:
  `python tools/installed_metadata_pair_check.py D:\ETS-accept\install --commit <후보 SHA>`
  - `RESULT OK`가 나와야 한다. 다음이 모두 같다는 뜻이다:
    - 설치된 원본 바이트의 git blob id = 그 커밋의 blob id
    - SHA-256 = 정책 고정값 = `STAGE_MANIFEST.json` 기록값
    - `STAGE_MANIFEST.json`의 `source_commit` = 그 커밋
  - CRLF나 BOM이 섞인 복사본, 내용은 같지만 다시 쓴 JSON은 모두 "DIFFERENT"가 나온다.
  - R2부터는 다음도 "DIFFERENT"다:
    - `STAGE_MANIFEST.json`에 같은 경로가 두 번 있음(앞의 틀린 줄을 뒤의 맞는 줄이 가리지 못함).
    - `source_tree`가 그 커밋의 tree가 아님.
    - 파일 목록이 그 커밋을 스테이징한 205개와 다름.
    - 설치 폴더 맨 위(`assets\sky\…`)에 둘째 사본이 있음(맞는 사본이든 깨진 사본이든).
  - R3부터 `STAGE_MANIFEST.json`은 **EXE 옆의 정확한 이름 하나만** 인정한다. 자가 시험의 묶음 검사, 빌드 신원, 이 도구가 모두 같은 규칙을 쓴다. 다음은 모두 "DIFFERENT"이고, 설치본 자가 시험도 묶음 검사에서 실패한다:
    - `_internal\STAGE_MANIFEST.json` 같은 둘째 사본(바이트가 같아도).
    - 다른 대소문자(`stage_manifest.json`), 다른 구분자(`STAGE-MANIFEST.json`), 덧붙은 이름(`STAGE_MANIFEST.json.bak`), 같은 이름의 폴더.
    - EXE 옆에 없음(다른 곳에만 있음).
- 도구 없이 PowerShell과 git만으로 확인할 때(저장소 사본 `D:\ETS-repo`):

```powershell
git -C D:\ETS-repo rev-parse <후보 SHA>:assets/sky/s32_source_catalog.json
git hash-object --no-filters D:\ETS-accept\install\_internal\assets\sky\s32_source_catalog.json
(Get-FileHash D:\ETS-accept\install\_internal\assets\sky\s32_source_catalog.json -Algorithm SHA256).Hash.ToLower()
# 기대: 앞의 두 줄이 같은 blob id. 마지막 줄은 640ad727568d716d6a3af7ed80bde1d04c95b33b09b971db8bd4f1d72ff37fdf
# s32_ext_manifest.json도 같은 방법. SHA-256 300c8e1f809cb7177f20e63ba89d9c5fcfd9beeb7e26a94470db7c89ee2db61d
```

## 6. CI가 대신 확인하는 것 (커널 없이)

`installer-foundation.yml`에 두 단계가 있다.

1. **패키지 단계**: `tools/installed_metadata_pair_check.py dist/stable_app`, `tools/ci_celestial_acceptance.py --dist`
   - 원본 복사본의 짝 = 커밋된 blob.
   - 깨끗한 환경의 `none` 경우 통과.
   - 버릴 복사본에서 `pair-mismatch` 경우 통과.
   - (R3) M2: `_internal`에 같은 `STAGE_MANIFEST.json`을 하나 더 둔 복사본은 실제 EXE가 거절한다. 종료 코드 1이고, 묶음 검사만 실패하며, 둘째 사본의 이름이 나온다.
   - (R3) M3: `STAGE_MANIFEST.json`이 `_internal`에만 있는 복사본도 거절한다. 빌드 신원에 커밋이 없다.
   - (R4) EXE 실행마다 새 빈 폴더 묶음(작업 폴더, 사용자 자료, LOCALAPPDATA, HOME, XDG 캐시, TEMP)을 쓴다. 실행 전후에 이 폴더들과 설치 폴더를 파일 단위로 비교한다.
     - 통과하는 실행은 자기 사용자 자료와 캐시 폴더만 바뀌어야 한다(작업 폴더·HOME·XDG·TEMP·설치 폴더는 그대로).
     - 거절되는 실행은 **아무것도** 바뀌면 안 된다.
   - (R4) M2~M6: 같은 사본 둘, `_internal`에만, 다른 빌드의 사본을 `_internal`에(또는 EXE 옆에), 소문자 이름만. 모두 종료 코드 1이다. 보고서에는 정확히 묶음 검사(실패)와 "배치에서 멈춤" 검사 두 개만 있다. Numba와 게임 모듈은 불러오지 않았고, 빌드 신원은 폴더에서 따로 계산한 값과 같다.
   - (R4) N1·M1·N2는 위의 따로 계산한 증거와도 같아야 PASS다.
2. **설치 단계**: `tools/ci_celestial_acceptance.py --setup` (Inno Setup이 있을 때)
   - 실제 설치 폴더의 짝 = 커밋된 blob.
   - 설치본에서 `none` 경우 통과.
   - 가짜 외부 폴더 두 개(설치 폴더 밖 하나, 안 하나)를 만든다. 진짜 커널이 아니라 이름만 같은 파일 9개씩이다. 제거 뒤에도 바이트가 그대로이고, 설치된 짝은 사라진다.

CI에는 커널이 없으므로 A2·A3·A4·B·C·E·G는 CI에서 **NOT_RUN**이다. 이 경우들은 Windows 실기에서 확인한다.
