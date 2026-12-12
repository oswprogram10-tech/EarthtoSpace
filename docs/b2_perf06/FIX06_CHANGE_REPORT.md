# FIX06_CHANGE_REPORT — B2-PERF-06 (브랜치 `b2-perf-06-contract-stability`)

브랜치는 PERF-05 브랜치 끝 `ffa17c4`에서 갈라졌다. `ffa17c4`의 제품 코드는 검수 대상 `b70cf8a`와 같다.

| 커밋 | 종류 | 내용 |
|---|---|---|
| `305723f` | 제품 + 시험 | FIX06-01: 확장 유형의 발급 기록이 실제 필드를 모두 포함한다. 바뀐 곳은 `game/core/snapshot.py` 한 줄과 설명이고, 새 시험 15개 `tests/test_b2_perf06_snapshot_extension.py`를 더했다 |
| `c7e0518` | 문서 | FIX06-02 측정 계획과 판정 기준. 측정 전에 커밋했다 |
| `5c4301b` | 문서 | 측정 계획 변경: 주별 문맥 전환은 별도 시리즈로 분리했다. 이것도 측정 전이고, 판정 기준은 그대로다 |
| (마지막 문서 커밋) | 문서 | 보고서와 HANDOFF |

## FIX06-01
SNAPSHOT_EXTENSION_CONTRACT.md에 자세히 적었다. 바뀐 줄은 하나다.
```python
names = _SNAPSHOT_FIELD_NAMES if type(snap) is StateSnapshot else tuple(f.name for f in fields(snap))
```

## FIX06-02
**제품 코드는 바꾸지 않았다.** 측정 계획에 따라 원인을 계측만 했고, 결과는 M02_01_CAUSAL_ANALYSIS.md에 있다. 실패의 원인은 특정 병목 하나가 아니었다. PERF-05/06의 주당 추가 작업(계약상의 확인 비용) 위에 시스템 부하가 겹친 것이다. 그래서 지시("원인 확인 전 추가 최적화 금지, 병목이 확인되면 최소 수정만 검토")에 따라 최적화를 시작하지 않았다. 다음 최적화 여부는 사용자 결정으로 남겼다.

## 바뀌지 않은 것
- 기존 시험 파일과 한도(`test_ai_tick_overhead` 포함)
- AI 판단(후보·주기·국가별 규칙·정보 범위)
- 엔진, 저장 형식 6, A0
- DET-04, B_cos, R2D, SPACE-FUTURE-01, 공식 기획서
