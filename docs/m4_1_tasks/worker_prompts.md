# M4-1 워커 실행 안내

작업 폴더(git worktree)와 브랜치는 이미 만들어 두었습니다.

| 갈래 | 폴더 | 브랜치 | 카드 |
|---|---|---|---|
| B 지구 지도 생성 도구 | `D:\earthtospace-M41B-opencode` | `task/M41B-opencode` | `docs/m4_1_tasks/M41B_earth_map_tool.md` |
| C 3D 지구본·카메라·피킹 | `D:\earthtospace-M41C-opencode` | `task/M41C-opencode` | `docs/m4_1_tasks/M41C_globe_renderer.md` |
| D 테마 애드온 | `D:\earthtospace-M41D-opencode` | `task/M41D-opencode` | `docs/m4_1_tasks/M41D_theme_addons.md` |

각 폴더에서 PowerShell 창을 하나씩 열고 `opencode`(모델 `xingchi/gpt-6.1-sol`)를 실행한 다음, 아래 프롬프트에서 `<ID>`와 `<카드>`를 갈래에 맞게 바꿔 붙여 넣으세요.

```
너는 지금 git worktree 폴더 D:/earthtospace-<ID>-opencode (브랜치 task/<ID>-opencode) 안에 있다. 이 폴더 안에서만 작업해.
작업 카드 <카드> 를 끝까지 수행해 줘. 먼저 AGENTS.md, CLAUDE.md, docs/m4_1_plan.md, 카드를 읽어.
- 카드의 '구현 결정'과 '건드리지 말 것'을 지켜. CLAUDE.md의 '절대 깨면 안 되는 규칙'도 지켜.
- 파이썬은 D:/지도 게임/.venv/Scripts/python.exe 를 쓰고, 명령은 이 worktree 루트에서 실행해. 패키지를 새로 설치하지 마.
- tools/ 스크립트는 기존 도구처럼 맨 위에서 sys.path.insert(0, 저장소 루트)를 해서 이 worktree의 game 패키지를 쓰게 해.
- 테스트: "D:/지도 게임/.venv/Scripts/python.exe" -m pytest -m "not slow"
- 의미 있는 단위로 커밋해(작성자 정보는 저장소 설정 그대로). 푸시나 main 병합은 절대 하지 마. 다른 worktree나 D:/지도 게임 폴더는 고치지 마.
- 명세가 모호하거나 계약(game/geo/schema.py, game/themes/style.py)이 부족하면 추측하지 말고, 거기서 멈추고 질문을 최종 답변에 적어.
- 끝나면 한국어로 보고해: 커밋 목록, pytest 결과(통과/실패 수), 카드 '완료 확인' 항목별 체크 결과, 측정값, 남은 문제.
```

갈래별로 바꿔 넣을 값:
- B: `<ID>` = `M41B`, `<카드>` = `docs/m4_1_tasks/M41B_earth_map_tool.md`
- C: `<ID>` = `M41C`, `<카드>` = `docs/m4_1_tasks/M41C_globe_renderer.md`
- D: `<ID>` = `M41D`, `<카드>` = `docs/m4_1_tasks/M41D_theme_addons.md`

워커가 "끝났다"고 하면 Claude Code에 "M41B 다했대"처럼 알려 주세요. 검수(`/review-task`)한 뒤 하나씩 `main`에 합칩니다.
