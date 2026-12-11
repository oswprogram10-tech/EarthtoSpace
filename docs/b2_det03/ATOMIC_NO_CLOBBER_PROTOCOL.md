# 원자적 덮어쓰기 금지 게시 절차 (ATOMIC_NO_CLOBBER_PROTOCOL) — B2-DET-03 / B2-A06-D01

대상: `game/core/numeric_contract_migration.py convert_save_numeric_contract(src, dst, target)`

## 절차
1. 원본 검증과 변환은 메모리에서 한다(DET-02와 같음). 저장 바이트는 `persistence.serialize_simulation(core)`로 만든다. `save_simulation`과 같은 바이트이며, 시험 `test_serialize_matches_save`로 확인한다.
2. 임시 파일
   - 이름: `.<dst 이름>.e2s-convert-<pid>-<임의 16진수 16자>.tmp`, dst와 같은 폴더.
   - `os.open(O_WRONLY|O_CREAT|O_EXCL|O_BINARY|O_NOFOLLOW)`로 연다. 같은 이름이 이미 있으면(링크 포함) 열지 않고 실패한다.
   - 전부 쓴 뒤 `fsync`하고 닫는다. 실패하면 이 임시 파일만 지운다.
3. 임시 파일을 `load_simulation`으로 다시 읽어 검증한다(시험 1주 포함). 상태 해시와 파일 SHA-256이 쓴 내용과 같은지도 확인한다.
4. 게시: 운영체제 호출 한 번으로 한다. 이름 dst가 있으면(정규 파일, 폴더, 심볼릭 링크, 끊어진 링크, 하드 링크 무엇이든) 실패한다.

   | 플랫폼 | 호출 | dst가 있을 때 |
   |---|---|---|
   | Linux/POSIX | `link(tmp, dst)` 후 `unlink(tmp)` | `EEXIST`. `link`는 dst를 바꾸지 않고 dst의 링크도 따라가지 않는다 |
   | Windows | `os.rename(tmp, dst)` = `MoveFileExW`(REPLACE 플래그 없음) | `FileExistsError`(폴더면 `PermissionError`도 가능, 이 경우도 거부로 처리) |

   존재 확인과 생성이 파일 시스템 안에서 한 단계로 일어난다. 그래서 변환 시작 뒤에 다른 프로그램이 dst를 만들어도 덮어쓰지 않는다. 두 변환이 같은 dst로 경쟁하면 하나만 성공한다. dst는 완성된 파일로만 나타나고, 중간 상태로 보이지 않는다.
5. 게시 뒤 dst SHA-256을 다시 확인한다. 다르면 오류로 보고하고, dst는 지우지 않는다(다른 프로그램의 파일일 수 있다). 원본 SHA-256이 그대로인지도 확인한다.

앞단의 `os.path.lexists(dst)` 검사는 빠른 안내용이다. dst를 지키는 것은 4단계다.

## 지원 범위
| 환경 | 상태 |
|---|---|
| Windows 11, NTFS 로컬 디스크 | 이 PC에서 시험(실제 별도 프로세스 경쟁 포함). 심볼릭 링크 시험 2개는 권한이 없어 건너뜀(LIMITED) |
| Linux, ext4·tmpfs 등 하드 링크 지원 로컬 파일 시스템 | 코드 경로 있음, **이 작업에서 실행하지 않음(NOT RUN)** → Codex 재검 요청 |
| FAT/exFAT 등 하드 링크 없는 POSIX 파일 시스템 | `link` 실패(EPERM 등) → **변환을 거부**. 덮어쓰는 이름 변경으로 바꿔 진행하지 않는다 |
| 네트워크 파일 시스템(SMB, NFS) | 검증하지 않음. 지원한다고 주장하지 않는다 |

## 오류와 복구 (B2-A06-D03)
- 처리할 수 있는 모든 실패는 `ConversionError`로 낸다(한국어 사유, `__cause__`에 원래 예외). 대상: 폴더 없음, 권한, 디스크 가득 참, 쓰기·fsync 실패, 게시 실패, dst 있음.
- 실패하면 이 실행의 임시 파일을 지운다. 지우지 못하면 사유에 그 파일 이름을 덧붙인다.
- 예상하지 못한 프로그래밍 오류는 잡지 않는다.
- CLI(`tools/b2_det02/convert_numeric_contract.py`) 종료 코드: 0 성공, 1 거부·실패(JSON 사유), 4 변환은 완료됐으나 임시 파일 정리 실패, 2 명령줄 오류.
- 강제 종료된 변환은 임시 파일 하나를 남길 수 있다. dst는 남기지 않는다.
  - `--list-temps DIR`로 목록을 본다.
  - `--remove-stale-temps DIR [--min-age 600]`은 아래 조건을 모두 만족하는 파일만 지운다: 패턴과 일치, 정규 파일, 소유 프로세스가 더 이상 실행 중이 아님, 최소 나이 이상, 이 프로세스의 것이 아님.
  - 실행 중인 다른 변환의 임시 파일은 지우지 않는다(시험 `test_running_converter_temp_is_not_removed`).
  - 게시된 dst는 이름이 다르므로 지우지 않는다. POSIX에서 link 뒤에 남은 임시 이름은 dst의 두 번째 이름일 뿐이라 지워도 dst는 남는다.
- 프로세스 강제 종료 시험과 전원 장애 내구성은 다르다. `fsync`는 호출하지만 전원 장애 내구성은 시험하지 않았고, 보장한다고 주장하지 않는다.
