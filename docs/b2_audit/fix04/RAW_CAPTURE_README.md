# b2_fix_04_windows_raw_capture — 내용과 실행 방법

B2-FIX-04 B203-HASH01. Codex `WINDOWS_CAPTURE_REQUEST.md`에 따른 Windows 원시 배열 캡처 3건과 Linux 대조 결과.
분석 결론은 `WINDOWS_LINUX_RAW_COMPARISON.md`.

## 폴더

| 폴더 | 내용 |
|---|---|
| `win-2035-off-777-103/` | 2035 AI 끔 시드 777, 보이는 103주(연산 중 102주). before_tick, stage1~stage8 각 함수 뒤, after_tick의 NPZ 13개(배열 218개씩, 생략 없음), `route-operands.json`, `stages.json` |
| `win-2035-on-42-103/` | 2035 AI 켬 시드 42, 103주. 같은 구성 |
| `win-1957-on-1000-156/` | 1957 AI 켬 시드 1000, 156주(연산 중 155주). 같은 구성 |
| `win-capture-meta/` | `run_header.txt`(날짜, 스레드, 트리 커밋, 실행 전후 변경 0, 스크립트 SHA-256), `*.command.txt`(실제 명령), `*.stdout.log`/`*.stderr.log`, `exit_codes.txt`, `environment.json`(Python·NumPy·Numba·llvmlite·CPU 기능), `windows_os_crt_cpu.json`(OS 빌드, ucrtbase.dll 버전, CPU 이름), `source_tracked_index.txt`(git 인덱스), `source_sha256_worktree*.txt`(실행 전후 game/·data/ 파일 SHA-256), `*.sha256.before_probe`(계측 전 캡처 파일 해시) |
| `compare/` | `compare_raw_capture.py` 결과: Linux 캡처와 stage별·배열별 dtype·shape·바이트 대조, 차이 칸의 값·hex·ULP. `explain-*.json`: `explain_divergence.py` 결과 |
| `probe/` | `trig_probe.py` 결과: Windows에서 제품 경로가 실제로 부르는 cos 값, LLVM IR·기계어, cos 기호가 가리키는 DLL |
| `runner/` | 세 캡처를 실행한 스크립트 |
| `audit_script/` | 감사 ZIP의 `capture_first_divergence.py` 사본(SHA-256 `b7b32283…87fc3`, 바꾸지 않음) |
| `tools/` | 대조·계측 도구 사본(저장소 `tools/b2_fix04/`와 같음) |

NPZ에 들어 있는 `numba_num_threads` 같은 헤더 값과 엔진 실제 스레드(`EARTHTOSPACE_SIM_THREADS=4`)는 다르다.

## 실행한 명령 (Git Bash, 저장소 밖)

```
export EARTHTOSPACE_SIM_THREADS=4
python -I D:/audit03/scripts/capture_first_divergence.py --repo D:/e2s-fix03-trace --out D:/audit03/win-2035-off-777-103 --scenario scenario_2035 --seed 777 --week 103
python -I D:/audit03/scripts/capture_first_divergence.py --repo D:/e2s-fix03-trace --out D:/audit03/win-2035-on-42-103 --scenario scenario_2035 --seed 42 --week 103 --ai
python -I D:/audit03/scripts/capture_first_divergence.py --repo D:/e2s-fix03-trace --out D:/audit03/win-1957-on-1000-156 --scenario scenario_1957 --seed 1000 --week 156 --ai
```

`python`은 앞선 Windows 추적과 같은 저장소 `.venv`(Python 3.12.9, NumPy 2.2.6, Numba 0.68.1, llvmlite 0.50.0). `D:/e2s-fix03-trace`는 `519e4e4709c4a6714f442d38a1035e6fd57b3eed`의 깨끗한 worktree.

대조와 계측:

```
python -I tools/b2_fix04/compare_raw_capture.py --a D:/audit03/win-<조건> --b <감사 ZIP>/evidence/<Linux 캡처> --label <조건> --out compare/<조건>.json
NUMBA_CACHE_DIR=<빈 임시 폴더> python -I tools/b2_fix04/trig_probe.py --repo D:/e2s-fix03-trace --capture D:/audit03/win-<조건> --edges <16 또는 11> --out probe/win-<조건>.json
python -I tools/b2_fix04/explain_divergence.py --win D:/audit03/win-<조건> --lin <Linux 캡처> --probe probe/win-<조건>.json --edge <16 또는 11> --out compare/explain-<조건>.json
```

Linux 캡처(감사 ZIP `b2_audit_03_review.zip`, SHA-256 `96bdba63…271b`): 2035 끔 777은 `evidence/portable-capture-selfcheck`(같은 스크립트)와 `evidence/stage-scenario_2035-777-False-103`, 2035 켬 42는 `evidence/stage-scenario_2035-42-True-103`, 1957 켬 1000은 `evidence/stage-scenario_1957-1000-True-156`.

## 남은 불확실성

1. Linux에서 제품이 링크한 cos를 직접 부른 값이 없다. Linux 쪽 cos는 그 위상과 맞는 값의 범위로만 말한다(2035 간선 16은 한 값으로 정해짐, 1957 간선 11은 1~8 ULP 범위). Linux에서 `trig_probe.py`를 실행하면 닫을 수 있다.
2. Linux 쪽 LLVM IR·기계어와 CPU(EPYC 9V74) 영향은 확인하지 않았다(미검증).
3. 2035 AI 끔 446번 화물 금액은 발송 순간 단가가 캡처에 없어 비트 재구성이 아니라 일관성 확인이다.
4. 이 캡처는 성능 측정이 아니다.
