# EarthtoSpace · HIST-MAP-PREP-01

독립 검수 도구. 시나리오를 갱신하거나 UID를 할당하지 않는다. [공식 기획서](https://docs.google.com/document/d/1wpp8VMSuSr_tUDKqutdscMNmO8LaNcHCgOK940GllC0/edit) v4.3.8, 2026-12-12 열람. 기준 main 9255a5451b233e8f633078e772fcbb16e6fd13db. 연도만 지정되어 1836-01-01을 작업일로 채택했다.

## 재현

저장소 루트, Python 3.12.14, 별도 가상환경을 사용한다. 게임 환경과 NumPy 버전이 다르다. CLI의 원본은 아래 고정 버전을 한 번만 확보하면 된다. 이후 빌드는 오프라인이다. 출력은 기존 데이터가 없는 새 디렉터리를 지정한다. 검증이 비활성화되는 python -O는 사용하지 않는다.

```sh
python -m venv ../hist-venv
. ../hist-venv/bin/activate
T=tools/hist_map_prep_01
python -m pip install -r "$T/requirements.txt"
curl --fail --location https://raw.githubusercontent.com/Seshat-Global-History-Databank/cliopatria/04b4e06bb4cce4f4834a057efbd23d4453619256/cliopatria.geojson.zip -o ../clio.zip
python "$T/prepare.py" ../clio.zip ../atlas-a
python "$T/prepare.py" ../clio.zip ../atlas-b
python "$T/verify.py" ../atlas-a ../atlas-b
```

SHA-256 20d8e38baf8ea958d149883bc9b8e10f72c703bfdc79cb655b4fe16534c2f003 검사가 내장돼 있다. 저장소 바깥에 시험 산출물을 둔다. 재현 검사는 같은 환경의 두 디렉터리를 비교한다. 다른 GDAL·GEOS 버전 또는 OS 간의 바이트 동일성은 보장하지 않는다. Windows 가상환경 활성화는 ../hist-venv/Scripts/Activate.ps1 사용.

## 검수

atlas-a/index.html을 브라우저로 연다. 로컬 파일 접근을 제한하는 환경에서는 다음 명령을 실행하고 http://127.0.0.1:3179 를 연다.

```sh
python -m http.server 3179 --bind 127.0.0.1 --directory ../atlas-a
```

휠·드래그로 이동하고 육지를 클릭한다. 검색 예시는 826, 2126, 4382, H005, PRU. 검토 지점은 근사 좌표이다. 확대 시 겹친 지점이 분리된다. 메모는 원점별 브라우저 저장 공간에 보관되며 별도 JSON 저장을 권장한다. 저장이 차단된 환경은 탭을 닫기 전에 내보낸다. 정본 쓰기 기능은 없다.

선택 검사에는 Playwright 1.62.0과 Chromium이 필요하다. 브라우저 검사에서는 네트워크 없이 HTML을 로컬 요청에 연결한다. 게임 자체 테스트는 게임 의존성을 갖춘 **별도** 환경에서 실행한다.

```sh
python -m pip install playwright==1.62.0
python "$T/browser_test.py" ../atlas-a ../review/HISTORICAL_MAP_SCREENSHOTS
# 게임용 환경에서
python -m pytest tests/test_m4_1_geo_contract.py tests/test_m4_2_history_1836.py
```

## 다른 기준일

```sh
python "$T/overlay.py" ../extents.geojson ../other-review --date 1957-10-04 --crs EPSG:4326
```

FeatureCollection의 Polygon/MultiPolygon에 properties.historical_entity_id, source_ids(배열), valid_from, valid_to(YYYY-MM-DD, 양끝 포함), confidence(HIGH/MEDIUM/LOW/UNKNOWN), disputed(불리언), layer(extent)를 둔다. 다른 layer는 면적에서 제외한다. CRS는 x,y 순서로 명시한다. 하나의 ID에 여러 조각을 주면 속성이 같아야 하며 합집합으로 처리한다. 180°를 넘는 점프는 짧은 쪽으로 푼다. 극을 둘러싸는 고리는 입력에서 경도별로 절단한다. 준비 스크립트와 뷰어는 이번 기준일 전용이다. 다른 해는 근거와 상태를 새로 준비한다. 미래 진행 기록에는 실제 캠페인 스냅샷을 쓴다.

## 출처

James S. Bennett et al. (2025), [Cliopatria](https://doi.org/10.1038/s41597-025-04516-9), Seshat Global History Databank, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). 연도 선택, 명칭·관계 검토, 일부 도형 격리 및 재분류, UID 교차와 화면 렌더링을 수행했다. Made with Natural Earth. 다른 원문·지도는 참고 전용이다. 상세 URL은 HISTORICAL_SOURCE_LEDGER.csv 참조.
