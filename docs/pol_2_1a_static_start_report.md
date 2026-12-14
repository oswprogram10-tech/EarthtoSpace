# ETS-POL-2.1A-STATIC-START 보고서 (Codex 인계용)

작성일: 2026-12-14. 기획서 v4.4 §11.8.6, §8.3.42, §0.3.1 기준. 아래 1~6절은 최초 구현 후보의 기록이다.

## 독립 검수 후 저장 계약 수정 (POL-A-01, POL-A-02)

후보 `210fa9eb8691a3ceb0af7eca17710e4ccadc34ea`의 A군 r6 오프라인 범위에만 적용한다.
`write_static_bundle`과 CLI `--write`는 `saves` 폴더 밖의 `.etspol` 경로만 허용한다.
같은 폴더의 임시 파일을 기록·동기화하고 닫은 뒤 다시 읽어 생성 바이트와 대조하고 정적 묶음 검증을 수행한다.
검증 후 Windows에서는 이름 변경, 그 외 환경에서는 하드 링크로 새 파일을 게시한다. 이미 동일한 바이트의 일반 파일이 있으면 그대로 두고 성공한다.
다른 내용은 덮어쓰지 않으므로 새 경로를 지정한다. 검증 또는 쓰기 실패 시 기존 파일을 보존하고 임시 파일을 정리한다.
Windows 외 환경은 하드 링크를 지원하는 파일 시스템이 필요하며 CLI 계약·입출력 오류의 종료 코드는 1이다.

## 1. 위치

| 항목 | 값 |
|---|---|
| 작업 경로 | `C:\Users\oswtv\ets-m2fix\.claude\worktrees\ets-pol-2-1a-static-start-3fffe3` |
| 로컬 브랜치 | `claude/ets-pol-2-1a-static-start-3fffe3` (원격 푸시 안 함) |
| 기준 SHA | `ee6f61d` (origin/main, 2026-12-14 fetch) |
| 후보 SHA | 이 문서가 들어간 커밋 (`git log -1` 로 확인) |

## 2. 중복 대조 결과 (이미 있던 것)

origin/main에 M4-2.1A 정적 구현이 이미 있다. 다시 만들지 않고 그대로 재사용했다.

- `3850203` 승인 r6 릴리스 파일 5개 바이트 그대로 반입(`data/politics/r2a_dplus/`)
- `57c6876` 이념 등록부(36이념·10축·8계열·IG/직업 친화도) `game/politics/ideology_registry.py`
- `a9f2ad1` D+ 컴파일러 36×46 `game/politics/ideology_compiler.py`, `1504b52` 소비 계약 R1~R4
- `a180e94`·`a0c6560`·`0f7bfdf` 축 int8×2·유효 마스크·axis_basis 계약

**없던 것(이번 구현):** 컴파일 결과의 저장 경계. 기존 코드 주석 그대로 "nothing of this is saved yet". 반입 파일의 승인 SHA 대조도 시험(`tests/test_m4_2_1a_dplus_release_copy.py`)에만 있고 제품 코드 경로에는 없었다.

## 3. 바뀐 것

| 파일 | 내용 |
|---|---|
| `game/politics/static_bundle.py` (신규) | `verify_r6_sources()`로 반입 목록과 승인 SHA를 대조하고 `compile_static()`과 `build_static_bundle()`로 기존 컴파일러를 실행한다. `write_static_bundle()`의 최종 동작은 위 저장 계약을 따른다. 읽기·비교는 `read_static_bundle()`, `decode_bundle()`, `compare_with_live()`가 담당한다. |
| `tools/politics_static_bundle.py` (신규) | `--verify-sources`, `--write OUT`, `--check IN` (종료 코드 0/1/2) |
| `tests/test_pol_2_1a_static_bundle.py` (신규) | 최소 자체 스모크 16개 |
| `docs/pol_2_1a_static_start_report.md`, `docs/HANDOFF.md` | 이 보고서와 한 줄 기록 |

묶음 파일 형식(형식 1): zstd(msgpack{kind, content_sha256, content=msgpack 바이트}). 내용: 종류, 형식, `POLITICS_MODEL_VERSION`(1, 변경 없음), 범위 문구, 승인 ZIP·파일 해시, 등록부 원본 5개 파일 해시, ID 목록(축·이념·IG·직업·법률·범주), 배열 7개:
`vectors_x2 int8[36,10]`, `vector_valid bool[36,10]`, `ig_affinity f32[18,36]`, `prof_affinity f32[13,36]`, `dplus_score f32[36,46]`, `dplus_tier int8[36,46]`(출처 표시만), `dplus_valid bool[36,46]`.

**명시적 0과 입장 없음 구별:** 축은 null→(코드 0, valid False), 명시 0→(코드 0, valid True). D+는 NO_STANCE→(점수 0, valid False, tier none), 유효 중립→(점수 0, valid True). 읽기에서 NO_STANCE 칸에 점수·tier가 있거나, 유효 칸 tier가 none이거나, null 축에 코드가 있으면 거부. 친화도 표는 승인 데이터에 "입장 없음" 개념이 없어(미등재=0, §8.3.26) 마스크를 만들지 않았다.

**넣지 않은 것:** IG6 조건부 친화도(비활성 데이터), `a_job`(TODO(balance) 실험값), B/C/D군, 통합 5,652셀(정적 검증 산출물이지 탑재 승인 아님), 엔진·AI·SimState·스냅숏·`compute_state_hash`·게임 저장(`persistence.py`) 연결 없음.

## 4. 확인한 것 (수치)

- 반입 r6 5개 파일 승인 SHA 일치.
- 묶음: 1,656칸, 유효 1,077(그중 명시 0 190), NO_STANCE 579 — §8.3.42 문구와 일치. 축 null/명시 0 둘 다 존재하고 등록부와 칸별 일치.
- 기존 `ideology_registry()`·`dplus_matrix()` 배열과 dtype·shape·값 동일. 같은 입력으로 두 번 쓰면 바이트 동일.
- 묶음 내용 SHA-256 `660df23fb5d310773c8324b2a81212b1153ab8505f7f4ea67e64933eac764429` (Windows, Python 3.12.9). 압축 파일 SHA는 zstd 판에 따라 달라질 수 있어 기준으로 쓰지 않는다.
- 거부 확인: 잘린 파일, 내용 1바이트 변조, 해시를 다시 맞춘 위조(NO_STANCE에 점수, null 축에 코드), 다른 정치 모델·묶음 형식·승인 해시, 실패한 쓰기는 기존 파일을 그대로 둠. 유효 0을 NO_STANCE로 바꾼 일관된 위조는 읽기는 되지만 `compare_with_live`가 차이로 보고(승인 데이터 대조는 이 단계에서 함).
- `pytest -m "not slow"` 전체: 750 passed, 1 skipped, 10 deselected (301초, Windows 11, Python 3.12.9). 새 시험 16개 포함.

## 5. 로컬 실행법 (PowerShell, 작업 경로에서)

```powershell
..\..\..\.venv\Scripts\python -m pytest tests/test_pol_2_1a_static_bundle.py -q
..\..\..\.venv\Scripts\python tools/politics_static_bundle.py --verify-sources
..\..\..\.venv\Scripts\python tools/politics_static_bundle.py --write $env:TEMP\a_r6.etspol
..\..\..\.venv\Scripts\python tools/politics_static_bundle.py --check $env:TEMP\a_r6.etspol
```

빠른 시험 전체: `..\..\..\.venv\Scripts\python -m pytest -m "not slow"` (작업 경로에 `.venv`가 없어 원래 저장소의 `.venv`를 씀. 작업 경로의 `game`이 import됨을 확인).

## 6. 미검증·막힌 것

- 원본 ZIP(`a8b2ff89…`) 자체 대조 미실행: ZIP이 저장소에 없다. 파일별 해시만 대조했고 ZIP 해시는 출처 기록으로만 저장.
- Linux·다른 NumPy/msgpack/zstd 판에서 내용 SHA 동일성 미검증.
- 독립 검수·벤치마크(Codex 몫) 미실행. UI·패키징 영향 없음(연결 안 함), 실행 확인 안 함.
- 묶음을 누가 언제 읽을지(게임 시작 시 캐시인지, 저장 파일 지문인지)는 2.1B/2.1C 승인 후 결정 사항이라 정하지 않았다.
