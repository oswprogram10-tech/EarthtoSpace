# EarthtoSpace 그래픽 실험실

Python 3.12 x64와 OpenGL 3.3 Core가 필요합니다. 검수용 viewer ZIP과 assets_part01 ZIP을 같은 폴더에 풀어서 `gfx_lab`, `gfx_assets`, `game`, `assets` 네 폴더와 세 BAT 파일이 나란히 있게 두세요. Windows에서는 Python Launcher와 함께 설치한 뒤 `install_gfx.bat`를 한 번 실행하고 `run_gfx.bat`를 엽니다. 설치 시에만 인터넷 연결이 필요합니다.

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

## 07–09 검수

* 신규 ZIP 두 개는 이전 제출본과 분리된 빈 경로에 풉니다. 이 버전은 세 개의 BAT 파일을 제공합니다. Python 3.12용 원본 실행 패키지입니다. 설치 과정에서 지구 텍스처 세 단계를 로컬 디스크에 미리 준비합니다. 검수 중 수정한 자산은 먼저 아래 catalog 명령으로 등록합니다.
* **Terrain sites**에서 Korea, Himalaya, Alps, Andes, Visayas를 선택하고 Mid/High로 확대합니다. Tile edges로 지역·타일 경계와 세밀도를 표시합니다. 내부 보조선은 4×4 최하위 격자를 가리킵니다. 빨강은 부모, 청록은 세부 자료입니다. 해안과 정치 경계는 4K 판정 격자를 따릅니다.
* **Compare 01–06**은 같은 카메라에서 동기 로딩을 쓰는 종전 패스로 전환합니다. 실제 이전 동작을 재현해 첫 전환과 품질 변경 시 멈출 수 있습니다. 추가된 Haumea·Ryugu의 이전 모습은 비교용 공용 구체입니다. 기존 주제 4개와 렌즈는 상단에서 선택합니다.
* **READY**는 현재 보이는 페이지의 전환이 끝난 상태입니다. 오류는 FALLBACK으로 따로 표시합니다. 오른쪽 위 GL est. 값은 가변 GPU 캐시와 타일 배열의 비용 추정치입니다. 장치 전체 VRAM과 구별합니다. UP은 해당 프레임의 업로드 API 소요 시간입니다.
* Atmosphere, Reflection, Rings, Shadows로 표현을 비교합니다. Clouds는 지구용입니다. Ryugu는 배포본에서 공용 구를 사용합니다. Phobos와 Bennu는 자체 생성한 대체 형상이며 Haumea는 문헌 축 비율로 구성했습니다. 관측 형상 검토 시 본인이 사용 권한을 가진 변환 NPZ가 있는 디렉터리를 GFX_RESEARCH_MODELS로 지정할 수 있습니다. 렌더러는 ryugu.obj_0.npz, phobos.bds_0.npz 및 동일 형식의 단계 1, 2를 읽습니다.
* **benchmark_gfx.bat**는 두 버전의 비교와 실제 Qt 이벤트 시험을 실행합니다. 수 분이 걸릴 수 있습니다. gfx_results_숫자 폴더의 환경 파일에서 GPU 이름을 확인하세요. GL 드라이버가 소프트웨어인 경우 그 결과는 하드웨어 성능으로 쓸 수 없습니다.

신규 지역 생성과 색인 작성은 기존 자산을 모두 만든 뒤 실행합니다.

```
python -m gfx_lab.tiles --raw ../raw79 --assets gfx_assets --report ../report79
python -m gfx_lab.stream gfx_assets
python -m gfx_lab.prime gfx_assets
```
