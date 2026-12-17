# 천체 지표

게임 루트에서 `python -m build.m2_app`을 실행하고 2035 시나리오의 국가를 선택한다. 메뉴 **천체 지표** 또는 F8로 연다. 드래그로 회전하고 휠로 확대한다. 클릭 또는 Space로 선택하고 Ctrl+Tab으로 천체를 바꾼다. Esc는 원래 화면으로 돌아간다. 태양계 해금과 주 분할 편집 여부를 먼저 검사한다. 화성은 기존 아르카디아 탐사 조건도 만족해야 한다.

지표 조회만 제공한다. 천체별 영구 ID는 `body_id:1`부터 시작한다. 지구의 UID, 게임 내 주, 소유권, 저장, 물류와 분리되어 있다. 아폴로 11은 역사 표식이다. 구획 면적 설계 상수 149,078,979.4 / 79,974 km²는 지도 세대와 무관하게 고정했다. 1836 지구의 육지 UID 79,988개와 별개의 값이다.

## 지형 9곳

`assets/maps/surfaces.json`에 달·수성·금성·화성·베스타·프시케·베누·류구·아포피스 385,378개 구획이 있다. 원본 9천체 팩에서 달·화성·금성 데이터와 목록을 기존 빌드의 assets 경로로 이동하고 달의 셰이더 연결을 지구 해안 마스크와 호환되게 바꿨다. 측정값과 구획 데이터 바이트는 유지했다. `assets/maps/surface_credits/terrain9.json`에 원본 묶음과 개별 파일 해시를 기록했다.

고도·좌표계·원본과 가공 이력은 각 폴더의 `surface_runtime_manifest.json`과 [출처 및 이용 조건](../assets/maps/surface_credits)에 있다. 제3자 제공자의 추천이나 보증을 뜻하지 않는다. 지형의 결측과 지도 구획은 독립적이다. 현지 세부 지형은 각 자료 범위에서만 표시한다.

## 검사

편집 가능 설치 환경에서 프로젝트 루트를 기준으로 실행한다. 메뉴 검사는 OpenGL 3.3을 지원하는 그래픽 세션과 테스트 계정을 사용한다. 저장 검사는 임시 폴더 안에서 진행한다.

```sh
python -m tools.check_surface_data
python -m tools.check_surface_menu 1836
python -m tools.check_surface_menu 1957
python -m tools.check_surface_menu 2035
python tools/check_public_maps.py
```
