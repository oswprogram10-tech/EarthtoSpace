#!/usr/bin/env bash
# 오픈코드 워커 한 개를 별도 git worktree에서 실행한다. (클라우드/리눅스용)
#
# 사용법:
#   tools/opencode_worker.sh <작업ID> <지시문 파일>
#
# - 저장소 옆 폴더 ../wt-<작업ID> 에 브랜치 task/<작업ID>-opencode 로 worktree를 만든다
#   (이미 있으면 그대로 쓴다). 기준은 지금 체크아웃된 커밋이다.
# - 공통 규칙 + 지시문을 합쳐 `opencode run` 으로 넘긴다.
# - 기록은 ../opencode_runs/<작업ID>.log, 종료 코드는 <작업ID>.rc 에 남는다.
# 여러 워커를 병렬로 돌릴 때는 이 스크립트를 백그라운드로 여러 번 실행한다.
set -euo pipefail

if [ $# -ne 2 ]; then
  echo "사용법: $0 <작업ID> <지시문 파일>" >&2
  exit 2
fi

ID="$1"
PROMPT_FILE="$(realpath "$2")"
MODEL="${OPENCODE_MODEL:-xingchi/gpt-6.1-sol}"
REPO="$(git -C "$(dirname "$0")/.." rev-parse --show-toplevel)"
WT="$(dirname "$REPO")/wt-$ID"
BRANCH="task/$ID-opencode"
RUNS="$(dirname "$REPO")/opencode_runs"
PY="$REPO/.venv/bin/python"

mkdir -p "$RUNS"
if [ ! -d "$WT" ]; then
  git -C "$REPO" worktree add -q -b "$BRANCH" "$WT" HEAD
fi

RULES="너는 git worktree 폴더 $WT (브랜치 $BRANCH) 안에 있다. 이 폴더 안에서만 작업해.
- 먼저 AGENTS.md, CLAUDE.md 를 읽고 '절대 깨면 안 되는 규칙'을 지켜.
- 파이썬은 $PY 를 쓰고, 명령은 이 worktree 루트에서 실행해. 패키지를 새로 설치하지 마.
- tools/ 스크립트는 기존 도구처럼 맨 위에서 sys.path.insert(0, 저장소 루트)를 해서 이 worktree의 game 패키지를 쓰게 해.
- 테스트: QT_QPA_PLATFORM=offscreen LIBGL_ALWAYS_SOFTWARE=1 xvfb-run -a $PY -m pytest -m \"not slow\" (지시문이 더 좁은 범위를 정하면 그것을 먼저 돌려).
- 지시문의 '건드리지 말 것'에 적힌 파일은 고치지 마. 지시문에 없는 파일을 크게 바꾸지 마.
- 의미 있는 단위로 커밋해. 푸시, 병합, 다른 브랜치 체크아웃은 절대 하지 마. 다른 worktree나 원래 저장소 폴더($REPO)는 고치지 마.
- 명세가 모호하면 추측하지 말고 멈추고, 질문을 최종 답변에 적어.
- 끝나면 한국어로 보고해: 커밋 목록, 테스트 결과(통과/실패 수), 지시문 '완료 확인' 항목별 결과, 측정값, 남은 문제."

cd "$WT"
set +e
NUMBA_CACHE_DIR="$WT/.numba_cache" QT_QPA_PLATFORM=offscreen \
  opencode run -m "$MODEL" "$RULES

=== 지시문 ===
$(cat "$PROMPT_FILE")" > "$RUNS/$ID.log" 2>&1
RC=$?
set -e
echo "$RC" > "$RUNS/$ID.rc"
echo "[$ID] 종료 코드 $RC, 기록: $RUNS/$ID.log"
exit "$RC"
