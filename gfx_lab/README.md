# EarthtoSpace 그래픽 실험실

Python 3.12 x64와 OpenGL 3.3 Core가 필요합니다. 검수용 viewer ZIP과 assets_part01 ZIP을 같은 폴더에 풀어서 `gfx_lab`, `gfx_assets`, `game`, `assets` 네 폴더와 두 BAT 파일이 나란히 있게 두세요. Windows에서는 Python Launcher와 함께 설치한 뒤 `install_gfx.bat`를 한 번 실행하고 `run_gfx.bat`를 엽니다. 설치 시에만 인터넷 연결이 필요합니다.

Linux에서는 루트에서 가상환경을 활성화한 뒤 아래처럼 실행합니다. 전체 Git 체크아웃은 프로젝트 기본 의존성도 설치합니다. 검수용 ZIP은 필요한 읽기 전용 모듈만 담아 엔진 설치가 필요 없습니다.

```
python -m pip install -r gfx_lab/requirements.txt
python -m gfx_lab.viewer
```

* 드래그로 회전하고 휠로 확대합니다. 하단 버튼은 근접, 전 지구, 궤도, 지구·달 규모, 태양계 이동입니다. Himalaya는 동경 85.6°, 북위 27.6°로 이동합니다. Mid 이상에서 상세 지형이 적용됩니다.
* 좌측 상단 천체 메뉴나 우주 지도 천체를 클릭합니다. 지구를 클릭하면 오른쪽 아래에 UID와 4K 고도 격자의 셀 중심 좌표 및 미터값이 나옵니다. DEM ×1/7/15는 화면 높이 배율입니다. 구름과 광원은 Clouds, Light + 로 조절합니다.
* Auto theme에서는 Era 1~6에 A/A/B/C/D/D가 적용됩니다. 개별 테마를 선택하면 고정됩니다. Political은 현대 지리 그룹의 가상 색 구분입니다. 렌즈 값은 시험용입니다. 천체 위치와 크기는 보정되며 실제 시각의 천체력과 무관합니다.
* OpenGL 문제가 있으면 `python -m gfx_lab.viewer --flat` 또는 `run_gfx.bat --flat`으로 2D 지표색을 확인합니다. 자산 위치는 환경 변수 `GFX_ASSETS`로 지정할 수 있습니다.

## 소스에서 재생성

검수본의 review/celestial.json은 해시가 고정된 입력 원장입니다. 이미 확보한 자료는 외부 연구용 원본과 구분하세요. 아래 명령은 저장소 루트에서 별도 디렉터리에 데이터를 만듭니다. 원본·권리 검토와 상세 절차는 검수본 REPRODUCE.md에 있습니다.

```
python -m pip install pyshp trimesh
python -m gfx_lab.terrain --out gfx_assets/earth
python -m gfx_lab.detail --assets gfx_assets
python -m gfx_lab.models --assets gfx_assets
python -m gfx_lab.acquire --lock ../review/celestial.json --scope textures --assets gfx_assets
```

기존 지도·정본·개발 게이트를 바꾸지 않는 독립 실험입니다. 지도에는 Natural Earth와 NOAA ETOPO2 및 ETOPO 2022가 사용됩니다. 행성 색상은 Solar System Scope (CC BY 4.0)의 자료에 조명과 셰이딩을 적용했습니다. 제출물의 THIRD_PARTY_ASSETS.md를 함께 보관하세요.
