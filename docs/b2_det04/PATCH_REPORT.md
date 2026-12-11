# PATCH_REPORT — B2-DET-04 (파일 정체성 기반 저장 변환)

- 브랜치: `b2-det-04-file-identity-safety`
- 기반: DET-03 `4d9b294`, 기준 main `9255a54`
- 커밋: `f0a4b3d`(수정 + DET-03 시험 기대값 변경), `0ea975c`(신규 시험), `f280adf`(도구), 이후 문서 커밋
- PERF 후보 코드는 섞이지 않았다.

## 1. 바뀐 제품 파일

| 파일 | 바뀐 것 | 이유 |
|---|---|---|
| `game/core/numeric_contract_migration.py` | 임시 파일의 생성·쓰기·다시 읽기·게시·폐기를 모두 **핸들**로 한다. `_OwnedTemp`(공통), `_LinuxOwnedTemp`(O_TMPFILE + linkat), `_WinOwnedTemp`(CreateFileW CREATE_NEW + DELETE_ON_CLOSE, 공유=읽기만, 핸들 rename). 원본은 한 번 읽어 그 바이트를 변환·검증한다. 게시 후 (장치, inode)를 비교한다. 반환 4상태를 둔다(`status`, `published`, `post_publication_problems`, `PublicationUncertainError`). `remove_stale_conversion_temps`를 제거했고 `stale_conversion_temps`는 목록만 준다. 지원하지 않는 환경은 명시적으로 실패한다 | 감사07 D01: 만들지 않은 경로를 지웠다. D02: 경로가 바뀌면 다른 파일을 지우거나 검증하지 않은 바이트를 게시했다. D03: 목록과 unlink 사이에 경쟁이 있었다. D04: 게시 후 오류를 일반 실패로 반환했다 |
| `game/core/persistence.py` | `load_simulation_bytes(compressed)`를 추가했다. 기존 `load_simulation`의 본문을 그대로 옮겼고, `load_simulation`은 파일을 읽어 이 함수를 부른다 | 변환이 "핸들로 다시 읽은 바로 그 바이트"를 검증하려면 경로가 아닌 바이트를 받는 진입점이 필요했다. 검증 규칙은 바꾸지 않았다 |
| `tools/b2_det02/convert_numeric_contract.py` | 종료 코드 0 게시 / 4 게시+경고 / 1 미게시 / 5 상태 불명. JSON에 `status`, `published`를 넣었다. `--remove-stale-temps`는 지우지 않고 목록을 보인 뒤 1 | B2-U17·U18 |

## 2. 시험

| 파일 | 내용 |
|---|---|
| `tests/test_b2_det04_file_identity.py` (신규) | 26개 + 심볼릭 링크 1개(권한 부족으로 SKIP) |
| `tests/test_b2_det03_save_safety.py` | 기대값 6곳을 바꿨다. 이유는 커밋 `f0a4b3d` 메시지에 적었다. 요약: 옛 기대값은 결함 자체(이름 있는 임시 파일이 남음, 경로 unlink, 자동 정리)를 기대하고 있었다. 나머지 시험은 그대로다 |

## 3. 도구

| 파일 | 용도 |
|---|---|
| `tools/b2_det04/repro_a07.py` | 감사07 D01~D04를 어떤 트리에서든 재현한다. 심어 둔 다른 파일이 그대로 있는지까지 확인한다 |
| `tools/b2_det04/stress_race.py` | 실제 프로세스 2개 + barrier로 같은 대상에 동시에 게시한다. 200회 |

## 4. 바뀌지 않은 것
- A0·B_cos 수치 계약, cos 커널, 저장 형식 6/7, 기본값 A0, B_cos 명시 선택, 기존 저장 자동 변환 금지
- 경제 계산, 난수, AI 명령, 공식 기준 해시
- 주차 범위 검증(SaveLoadError), SoL 검증, 로드 실패 시 기존 게임 객체 보존
- 변환 결과 바이트: 고정 UTC에서 8/8이 DET-02·DET-03과 같다
