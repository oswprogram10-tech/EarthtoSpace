# ETS-P0-MAP-PILOT-01 보고서 — 시대별 지도 연결 첫 격리 파일럿 (1836, R03 라인란트·팔츠)

- 기준: origin/main `915bbc4af63083e5cdf0d5d6c2ed50415294f953`
- 후보 브랜치: `claude/ets-p0-map-pilot-01` (로컬 전용. 원격 푸시·main 병합·정치 개방·패키징·배포 없음)
- 후보 SHA: 이 문서를 담은 커밋 (`git log -1 claude/ets-p0-map-pilot-01`)
- 구현: xingchi(OpenCode) 장애로 워커를 쓰지 못해 Claude Code가 직접 작성했다.

## 1. 결론: 비활성 파일럿
표본의 기존 province_uid 3개(818 노르트라인베스트팔렌, 826 라인란트팔츠, 827 자를란트)는 1836-01-01 기준으로 모두 여러 정치체가 섞인 현대 행정구역이다.
- 어느 것도 근거로 한 나라·한 플레이 주에 통째로 연결할 수 없다.
- 승인된 R03 A안 17개 구획(A01~A17)은 기존 도형이 하나도 없다.
- 좌표·UID 신설이 금지되어 있으므로, **게임에 적용할 수 있는 근거 있는 연결이 없다.**

그래서 지시대로 공식 지도에 반영하지 않았다. 대신 다음 세 가지를 남겼다.
- **비활성 파일럿 층**: UID별 1836 정치체 "포함" 기록, 귀속·통제·주장은 미상.
- **A01~A17 대응표**: 각 구획이 어느 기존 UID 안에 있는지만 적었다(도형 없음).
- **부족 자료 목록**: MD01~MD06.

## 2. 무엇이 바뀌었나 (추가만, 기존 파일 수정 없음)
| 파일 | 내용 |
|---|---|
| `data/history/1836/map_pilot/ets_p0_map_pilot_01.json` | 파일럿 데이터. `status: inactive`, 출처 10건, 정치체 6개, UID 4개(818·826·827 + 연결 안 된 820 헤센, 베츨라어용), A01~A17, 부족 자료 6건. 좌표·도형 없음 |
| `game/geo/era_map_pilot.py` | 읽기 전용 로더. 실제 지도(`assets/maps/earth`)와 실제 `scenario_1836.json`에 대조해 검증하고, 적용 불가 사유를 돌려준다 |
| `tests/test_ets_p0_map_pilot_01.py` | 최소 계약 테스트 12건 |
| `docs/ets_p0_map_pilot_01_report.md`, `docs/HANDOFF.md` | 보고서와 인계 |

로더의 검증 항목:
- UID가 지도에 있는지, 지상인지, 코드·이름이 일치하는지
- 기록한 1836 플레이 주가 시나리오의 실제 소속과 같은지
- 귀속·통제·주장 값은 UNKNOWN/UNKNOWN_MIXED만 허용
- 좌표·도형 키는 거부, 구획 도형은 NONE만 허용
- 정책 플래그(새 좌표·새 UID·플레이 주/소유권/시장·인구·저장 변경)는 모두 false여야 함
- 출처와 정치체 참조가 실제로 있는지
- 1836만 허용(1957·2035 거부)

바꾸지 않은 것:
- 엔진·로더·UI·AI·저장은 이 모듈을 가져오지 않는다(테스트로 확인). 따라서 상태 해시, 저장, 시장, 인구, 소유권, 다른 시나리오 동작은 그대로다.
- `assets/`, `data/scenario_*.json`, `game/core`, `history.py`, `regions.py`의 diff는 0이다.

## 3. 확인 결과와 발견 사항
- 빠른 테스트 전체(`-m "not slow"`): **864 통과, 3 건너뜀, 0 실패**(Linux, offscreen). 기준 main에서는 852였고, 새 테스트 12건이 늘었다.
- 실제 1836 시나리오의 소속:
  - 826·827 → `hist1836.PRU_RHINELAND`
  - 818 → `hist1836.PRU_WESTPHALIA`
  - 820 → 연결 없음
- **발견 1**: R03 A01~A05(쾰른·뒤셀도르프·아헨 관구, 1836년 프로이센 라인주)는 UID 818 안에 있다. 그런데 현재 플레이 주는 "베스트팔렌"이다. 현재 "라인란트" 주(826+827)에는 라인주 북부가 빠지고, 바이에른 팔츠·라인헤센·비르켄펠트·마이젠하임이 들어가 있다. 기존 근사치(`docs/m4_2_1836_mapping.md`)의 결과이며, 이번 범위에서 고치지 않았다.
- **발견 2**: 4096×2048 지도 래스터에서는 경계 근처 지명이 이웃 UID에 떨어진다. 아헨→리에주(벨기에), 클레베→헬데를란트, 츠바이브뤼켄·비르켄펠트→자를란트. 그래서 거점 좌표로 구획을 자동 배정하면 안 된다. host_uids는 현대 행정구역 소속으로만 적었다. 좌표는 제품에 넣지 않았고, 확인에 쓴 근사 좌표는 작업 노트에만 있다.
- **발견 3**: A03(아이펜·말메디)은 벨기에 리에주(UID 287)에도 걸친다. A15는 826과 827에 걸친다.

## 4. 출처
- **이번 작업에서 직접 열람한 것**:
  - R03 비교안 Google 문서와 출시 로드맵(R02 규칙, R03 사용자 결정)
  - 미병합 검토 자료 `origin/hist-map-prep-02@7a17b70`의 `entities.psv`·`probes.psv`·`conflicts.psv`. 검토 전용이며 정본 승인이 아니다.
  - `docs/m4_2_1836_mapping.md`
- **R03 문서가 인용한 외부 사료**(원문 재열람 안 함, `rechecked_in_this_task: false`): 1836 프로이센 국가편람, 바이에른 역사사전 '팔츠', 팔츠 행정구역도, HGIS Germany 1834·1836, LVR 베츨라어.
- 라인헤센(헤센 대공국)이 826에 있다는 근거는 hist-map-prep-02의 검토 기록뿐이다.

## 5. Codex 인계 (독립 검수·테스트 도구 담당)
재현:
```bash
git worktree add ../wt-pilot claude/ets-p0-map-pilot-01   # 이 브랜치는 로컬 전용이라 번들/패치로 전달 필요
python -m pytest -q tests/test_ets_p0_map_pilot_01.py
python -m pytest -q -m "not slow"
python -c "import json; from game.geo.schema import load_geo; from game.geo.era_map_pilot import load_map_pilot, activation_verdict; g=load_geo('assets/maps/earth', check_pixels=False)[0]; s=json.load(open('data/scenario_1836.json', encoding='utf-8')); p=load_map_pilot('data/history/1836/map_pilot/ets_p0_map_pilot_01.json', g, s); print(activation_verdict(p))"
git diff --stat 915bbc4 -- assets data/scenario_1836.json data/scenario_1957.json data/scenario_2035.json game/core   # 비어 있어야 함
```

검수 요청 사항:
- (a) 데이터 사실관계: 정치체 포함 기록과 A 구획의 호스트 UID
- (b) 모듈이 게임 경로에 연결되지 않았는지
- (c) 공식 해시 불변(`tools/reference_hashes.py --check`, 이번에는 미실행)
- (d) CI 목록 등록 여부 판단: CI는 명시 목록만 돌므로 새 테스트는 CI에 들어가 있지 않다. ci.yml은 바꾸지 않았다.

## 6. 미지원·미검증
- **미지원(의도)**:
  - 구획 도형, 새 좌표·UID
  - 플레이 주 소속·소유권 변경
  - 1957·2035 연결
  - 프로빈스 수 확정
  - 엔진·UI 표시 연결
  - 활성화 경로(로더는 항상 "적용 불가"를 낸다)
- **미검증**:
  - 외부 사료 원문(MD06)
  - 정치체별 면적과 경계(MD02)
  - 실효 통제·주장(MD03)
  - R03 범위 밖 정치체(MD04)
  - 비르켄펠트의 827 걸침(MD05)
  - Windows 실행
  - 공식 해시 재계산
  - 장기 실행(게임 동작을 바꾸지 않아 필요성은 낮음)
- 브랜치가 로컬에만 있어서, 클라우드 컨테이너가 회수되면 사라진다. 보존하려면 사용자 승인 아래 푸시하거나 번들로 전달해야 한다.
