# OpenCode 워커 사용 설명서

Claude Code(Opus)가 작업 카드를 쓰고 검수하고, OpenCode 워커가 구현하는 방식(방식 B)의 로컬 환경이다.
2026-12-18에 만들었다.

## 한눈에 보기

| 항목 | 값 |
|---|---|
| 모델 | `omni/gpt-6.1-sol` (Omni AI). 바꾸려면 `-Model xingchi/gpt-6.1-sol` |
| 동시 실행 | 최대 3개. 같은 공급자로 도는 `opencode run`이 3개면 새 실행을 거부한다. 스크립트 밖에서 띄운 것도 센다 |
| 작업 폴더 | `D:\e2s-workers\wt\<이름>` (워커마다 git worktree 하나) |
| 브랜치 | `worker/<이름>` (기본은 `main`에서 갈라짐, `-Base`로 변경) |
| 기록 | `D:\e2s-workers\logs\<이름>-<시각>.log` (답변), `.err.log` (진행 과정), `.prompt.md` (보낸 지시) |
| 파이썬 | 본 저장소의 `.venv`를 같이 쓴다. 작업 폴더 안에서 실행하면 작업 폴더의 `game` 코드를 읽는다 |

## 명령 (PowerShell, 저장소 루트에서)

```powershell
.\tools\workers\worker.ps1 new -Name m4-geo
.\tools\workers\worker.ps1 run -Name m4-geo -Task docs\cards\m4-geo.md
.\tools\workers\worker.ps1 status
.\tools\workers\worker.ps1 log -Name m4-geo
.\tools\workers\worker.ps1 remove -Name m4-geo
```

- `new`: 작업 폴더와 브랜치를 만든다. 처음 한 번은 아래 "안전장치"도 설치한다.
- `run`: 공통 규칙(`tools/workers/WORKER_RULES.md`)과 작업 지시 파일을 합쳐 작업 폴더의 `.worker/prompt.md`에 넣고, 워커를 창 없이 뒤에서 실행한다. 바로 돌아오므로 다른 일을 해도 된다.
- `status`: 워커별 상태(실행 중/멈춤/대기), `main` 대비 새 커밋 수, 커밋 안 된 파일 수.
- `log`: 마지막 실행의 진행 과정과 마지막 답변. 워커는 끝날 때 정해진 형식(결과·커밋·바뀐 파일·돌린 테스트·못 한 것)으로 답한다.
- `remove`: 커밋 안 된 변경이 없을 때만 작업 폴더를 지운다. 브랜치는 남긴다. 병합이 끝난 브랜치까지 지우려면 `-DeleteBranch`(병합 안 된 브랜치는 지우지 않는다).

## 흐름

1. Claude Code가 작업 카드(지시 파일)를 쓴다 (`plan-handoff`).
2. `new` → `run`. 3개까지 동시에.
3. 끝나면 `log`로 보고를 보고, Claude Code가 `worker/<이름>` 브랜치를 검수한다 (`review-task`).
4. 통과하면 Claude Code가 `main`에 하나씩 병합하고 푸시한다. 그다음 `remove -DeleteBranch`.

## 안전장치

AGENTS.md에는 "작업이 끝나면 자동 커밋·푸시" 규칙이 있다. 워커가 이를 따르면 검수 전에 원격에 올라가므로 세 겹으로 막는다.

1. **공통 규칙**: `WORKER_RULES.md`가 "이 규칙이 AGENTS.md보다 우선, push·merge·rebase·브랜치 전환 금지, 작업 폴더 밖 수정 금지, pip 설치 금지"를 지시한다.
2. **OpenCode 설정**: 작업 폴더마다 `opencode.json`을 두어 `git push`, `git merge`, `git checkout`, `pip install`, `--no-verify` 같은 명령을 거부한다. 규칙은 명령 도구 이름 `shell`(Windows)과 `bash`(그 밖) 둘 다에 건다.
3. **git pre-push hook**: `.git/hooks/pre-push`가 `e2s-workers/wt/` 아래 작업 폴더에서 하는 push를 거부한다. 이 PC에만 있고 저장소 내용에는 들어가지 않는다. 본 저장소(`D:\지도 게임`)와 다른 작업 폴더의 push에는 영향이 없다.

`opencode.json`과 `.worker/`는 `.git/info/exclude`에 등록되어 커밋되지 않는다.

## 시험 기록 (2026-12-18)

- 한 단어 응답 5초. 파일을 읽고 새 파일을 쓰는 작업 76초.
- 5개 동시: 5개 모두 결과는 맞았지만 4개가 "Too many pending requests", "Concurrency limit exceeded for account", "Upstream HTTP/2 stream failed"로 재시도. 95~264초.
- 3개 동시: 3개 모두 성공, 재시도 1번. 152초.
- 사용자 결정: 동시 3개.
- OpenCode는 작업마다 제목을 만들기 위해 요청을 하나 더 보낼 수 있다. `run`은 `--title`을 넘겨 이 요청을 줄인다(효과는 실측 안 함).
- 워커 1개만 돌릴 때도 "Concurrency limit exceeded for account" 재시도가 두 번 나왔다. Omni 계정 한도가 이 PC 밖의 사용까지 세는지, 순간적으로 흔들리는지는 모른다. OpenCode가 알아서 다시 시도해 작업은 끝났다.
- 시험 워커(`smoke`) 점검 결과:
  - 작업 폴더에서 본 저장소 `.venv` 파이썬을 실행하면 작업 폴더의 `game`(`D:\e2s-workers\wt\smoke\game\__init__.py`, Python 3.12.9)을 읽었다.
  - 지시대로 파일 하나를 만들어 자기 브랜치에 커밋했고, 정해진 형식으로 보고했다.
  - `git push`는 처음에 pre-push hook에서 막혔다. 이때 OpenCode 설정 규칙이 듣지 않는 것을 발견했다. Windows에서는 명령 도구 이름이 `bash`가 아니라 `shell`이었기 때문이다. 두 이름 모두에 규칙을 넣은 뒤에는 OpenCode가 "Permission denied: shell"로 먼저 거부했고, 평범한 명령(`git log`)은 그대로 실행됐다.
  - `remove -DeleteBranch`는 병합된 브랜치만 지우고, 병합 안 된 브랜치는 남겼다.
- 실측하지 않은 것: 동시 3개 한도에서 4번째 `run`이 실제로 거부되는지(세는 부분은 1개 실행 중에 1/3으로 맞게 셌다).

## 알아 둘 점

- 한도 3개는 `worker.ps1`의 `-MaxParallel` 기본값이다(`TODO(balance)`).
- PowerShell 스크립트에서 `Start-Process opencode`는 "올바른 Win32 응용 프로그램이 아닙니다" 오류가 난다. 스크립트는 `%APPDATA%\npm\node_modules\@opencode\cli\bin\opencode.exe`를 직접 부른다.
- 모든 `opencode run`은 뒤에서 도는 OpenCode 서비스(`opencode serve --service`) 하나를 같이 쓴다.
- 워커 여러 개가 동시에 Numba 컴파일과 테스트를 돌리면 이 PC가 느려지고 성능 측정값도 흐려진다. 성능 측정은 워커가 1개일 때 한다.
