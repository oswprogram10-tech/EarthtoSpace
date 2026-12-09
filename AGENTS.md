# EarthtoSpace Workspace Rules

## 단계 완료 시 GitHub 자동 커밋·푸시
- 하나의 마일스톤, 작업 단계, 또는 독립된 기능·수정 작업을 마치고 관련 테스트 검증을 통과하면 **즉시** 변경 사항을 스테이징·커밋하고 `origin` 원격 브랜치(현재 브랜치, 기본 `main`)에 `git push`한다.
- 커밋 전 `git status -s`를 확인하여 캐시/임시 산출물(`.numba_cache`, `.pytest_cache`, `dist/` 등)이 포함되지 않도록 한다.
- 테스트 실패 상태이거나 사용자가 푸시 보류를 명시한 경우에는 푸시하지 않고 먼저 보고한다.
