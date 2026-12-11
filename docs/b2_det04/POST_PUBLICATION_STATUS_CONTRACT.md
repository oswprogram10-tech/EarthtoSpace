# 게시 전 실패와 게시 후 오류의 반환 계약 (POST_PUBLICATION_STATUS_CONTRACT) — B2-DET-04

관련: B2-U18, B2-A07-D04.
감사07 반례: 게시 직후 원본이 이동되면 DET-03은 ConversionError를 냈다. 그러나 대상에는 검증된 변환본이 이미 있었다. 호출자는 실패로 오해하고 재시도할 수 있었다.

## 1. 네 가지 상태

| 상태 | 함수 결과 | `published` | CLI 종료 코드 | CLI JSON `status` |
|---|---|---|---|---|
| 변환 실패, 게시되지 않음 | `ConversionError` 발생 | `False`(예외 속성) | 1 | `not_published` |
| 변환·게시 성공 | 기록 dict 반환, `status="published"` | `True` | 0 | `published` |
| 게시 성공, 사후 진단·정리 문제 | 기록 dict 반환, `status="published_with_warnings"`, `post_publication_problems=[…]` | `True` | 4 | `published_with_warnings` |
| 게시 상태를 확정할 수 없음 | `PublicationUncertainError`(ConversionError의 하위 클래스) 발생 | `None` | 5 | `unknown` |

- 인자 오류는 argparse가 종료 코드 2로 처리한다(변경 없음).
- **사후 문제 예시**
  - 원본이 게시 뒤 바뀌었거나 읽히지 않는다. 대상은 처음 읽어 둔 원본 바이트로 만들었다.
  - 게시 직후 다른 프로그램이 대상을 바꿨다.
  - 핸들 닫기에 실패했다.
  - 폴더 fsync에 실패했다(Linux).
  - 게시 호출은 오류를 냈지만 대상은 우리 파일이다.
- **게시 후에는 아무것도 되돌리지 않는다.**
  - 게시된 정상 파일을 롤백하거나 지우지 않는다.
  - 다른 프로세스의 파일도 지우지 않는다.

## 2. 기록 dict의 필드

| 필드 | 뜻 |
|---|---|
| `status`, `published`, `post_publication_problems` | DET-04에서 새로 생겼다 |
| `target` | 대상 파일 이름 |
| `target_sha256` | 검증한 바이트의 SHA-256 = 게시된 파일의 내용 |
| `source_sha256` | 처음 읽은 원본 바이트의 해시 |
| `source_sha256_after` | 게시 뒤 다시 읽은 원본의 해시. 읽지 못하면 `None` |
| `week`, `utc`, `from`, `to`, 상태 해시 4종 | DET-03과 같다 |

- DET-03에 있던 `temp_cleanup_problem` 필드는 없어졌다. 경로 기반 임시 파일 정리 문제가 더는 생기지 않는다. 폐기 문제는 실패 사유에 붙고, 게시 후 문제는 `post_publication_problems`에 들어간다.

## 3. 호환성

- 예외를 잡는 기존 호출자(`except ConversionError`)
  - 게시되지 않은 경우: 이전처럼 실패로 처리한다.
  - 상태를 확정할 수 없는 경우: 실패로 잡히지만, 사유가 "대상을 직접 확인하라"고 알린다.
- 반환값만 보는 기존 호출자
  - 게시 성공은 이전처럼 dict를 받는다.
  - 경고가 있는 게시도 dict를 받는다. 대상은 검증된 변환본이므로 성공으로 봐도 틀리지 않다.
  - 경고를 보려면 `status`를 확인한다.
- CLI 종료 코드
  - 4의 뜻이 바뀌었다. DET-03에서는 "변환은 됐고 임시 파일을 못 지움"이었다. 이제는 "게시 성공, 사후 경고"다. 두 경우 모두 "대상은 만들어졌으니 재시도하지 말 것"이라는 점은 같다.
  - 5는 새로 생겼다.
- 제품 UI는 이 변환 함수를 호출하지 않는다(도구 전용). 저장소 안 호출자는 `tools/b2_det02/convert_numeric_contract.py`뿐이다.

## 4. 시험

`tests/test_b2_det04_file_identity.py`에 아래 시험이 있다.

- 게시 전 일반 오류: 생성 실패, 부분 쓰기, 다시 읽기 불일치, 검증 실패, 늦게 생긴 대상, 미지원 환경
- 게시 성공 후 원본 이동: CLI 종료 코드 4
- 게시 성공 후 원본 변경
- 게시 성공 후 대상 교체 감지
- 게시 성공 후 닫기 실패
- 게시 호출은 오류를 냈지만 대상은 우리 파일인 경우
- 상태 확정 불가: `PublicationUncertainError`, CLI 종료 코드 5
- 같은 대상 재시도: 거부되고 기존 대상 유지
- CLI 종료 코드와 JSON 해석
