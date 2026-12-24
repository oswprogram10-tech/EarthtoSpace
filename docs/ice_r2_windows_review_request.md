# 얼음 고갈 비교 실험 R2: 독립 Windows 검수 요청서

작성 2026-12-24. 검수자(Codex Windows)가 이 문서만 보고 확인할 수 있게 썼다. 검수 결과가 나와도 제품 채택은 사용자가 따로 정한다.

## 검수 대상(고정)

| | 커밋 |
|---|---|
| 후보 `m5b/ice-r2-comparison` | `3e20e9d9d5bafbd84b71ec500e44f93ec47153d7` |
| 대조군(R1 + main #75) | `21acfedfebec08a811b281174f91acf6374a7349` |
| main #75 | `4c975d6bad2c2970c332f4bc872cbb59f2b944b7` |

보고서는 후보의 `docs/ice_depletion_r2_report.md`. **검수가 끝날 때까지 후보 브랜치에는 아무것도 더하지 않는다.** 이 문서와 장기 원인 조사는 다른 브랜치에 있다.

## 준비 (새 폴더 두 개)

```powershell
git worktree add ..\ets-cand 3e20e9d9d5bafbd84b71ec500e44f93ec47153d7
git worktree add ..\ets-ctl 21acfedfebec08a811b281174f91acf6374a7349
```

두 폴더 각각에서 다음을 실행한다. 따로 말이 없으면 아래 명령은 모두 `..\ets-cand`에서 실행한다.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

## 1. 꺼짐이면 대조군과 같은가 (가장 중요)

두 폴더에서 각각 실행한 뒤 7건의 `hash`를 비교한다. **7건이 모두 같아야 한다.**

```powershell
.venv\Scripts\python tools/reference_hashes.py --json here.json
```

- Linux에서는 7건이 모두 같았다.
- CI의 "Reference state hashes unchanged vs base"는 Linux와 Windows 모두 **실패로 나온다.** CI는 main #75와 비교하고, 후보에는 main에 아직 없는 A·C 변경(사용자 승인, `5f80240`·`f8d1f11`)이 들어 있기 때문이다. 다른 것은 2035의 4건이고 1957·M1의 3건은 같다. 기준값과 CI 설정은 바꾸지 않았다.

## 2. 시험

```powershell
.venv\Scripts\python -m pytest tests/test_m5b_ice_trial.py
.venv\Scripts\python -m pytest -m "not slow"
```

- 첫 명령: 25개 통과.
- 둘째 명령: Linux에서는 화면 시험 7개가 바꾸지 않은 main에서도 실패했다. Windows에서 실패가 있으면 `..\ets-ctl`에서도 같은 시험이 실패하는지 본다.

## 3. 알려 주신 붕괴의 재현과 I + G

한 판이 3,000주다. 두 판을 동시에 돌려도 된다.

```powershell
.venv\Scripts\python tools/ice_r2_probe.py --mode 0 --seed 777 --player 0 --weeks 3000 --out runs\0_0_777.npz
.venv\Scripts\python tools/ice_r2_probe.py --mode I+G --seed 777 --player 0 --weeks 3000 --out runs\I+G_0_777.npz
.venv\Scripts\python tools/ice_r2_report.py runs --modes 0 I+G --csv runs.csv
.venv\Scripts\python tools/ice_r2_cases.py runs\0_0_777.npz
```

| Linux 값 | 꺼짐 | I + G |
|---|---:|---:|
| 세 거점 붕괴 / 얼음 정확히 0 | 3 / 2 | 1 / 1 |
| 세 거점 얼음 도착 | 464,313.60 | 287,288 |
| 그중 소실 | 211,846.31 | 30,181 |

- 꺼짐의 두 수치는 Windows 검수에서 보고된 값과 같으므로 Windows에서도 같아야 한다.
- I + G는 Windows에서 끝자리나 붕괴 시점이 다를 수 있다(삼각함수 마지막 자리 차이). 소실이 꺼짐의 절반보다 크면 이상이다.
- I + G의 붕괴 1건은 알려진 것이다(프시케 W2948).

가능하면 48판도 돌린다. `--player 0~5` × `--jitter 1~8`, 시드는 `jitter`를 3으로 나눈 나머지 0·1·2에 42·777·1000이다. Linux 결과는 꺼짐 32건(얼음 0 25건), I + G 2건(1건)이다. 판별 값은 `docs/ice_depletion_r2/runs_48.csv`에 있다.

## 4. 저장과 화면

1. `$env:ETS_M5B_ICE_TRIAL="I+G"`로 2035를 시작하고 20주쯤 진행해 저장한다. 다시 열어 이어지는지 본다.
2. 변수를 지우고(`Remove-Item Env:ETS_M5B_ICE_TRIAL`) 새로 시작한 게임에서 그 저장을 연다. **"[시험 전용 저장]"으로 거부**되고 진행 중인 게임과 파일이 그대로여야 한다.
3. 변수를 지운 상태에서 2035·1957 일반 게임을 시작해 저장하고 연다. 평소와 같아야 한다.
4. 변수를 켠 채 1957을 시작하면 실험이 무시되고 일반 게임으로 시작해야 한다.

## 5. 알려진 결함 (검수 전에 제가 찾은 것)

- **긴 게임에서 느려진다.** 화물 표가 1,000줄을 넘으면 I가 켜진 게임의 한 주 계산이 9 ms에서 수백 ms로 늘어난다(Linux, 조작국 0·흔들기 3·시드 42의 마지막 1,000주 평균 434 ms, 최악 2.8초). 꺼짐은 3,226줄에서도 9 ms다.
- 원인은 붐비는 구간으로 짐을 보낼 때마다 `market.py`가 `foresee`로 표 전체를 다시 계산하는 것이다. 후보를 고정하기 위해 고치지 않았다. 3,000주 검수에서는 잘 보이지 않을 수 있다.
- 채택하려면 이 결함을 고친 새 후보가 필요하다.

## 6. 판정에 참고할 점

- 9,000주에서는 I + G도 세 거점을 지키지 못한다. 원인은 `docs/ice_long_run_report.md`에 따로 조사했다.
- 여기서 확인할 것은 "꺼짐이 안전한가"와 "3,000주 효과가 Windows에서도 같은가"다.
