# EarthtoSpace 그래픽 실험실 · GFX-PREP-10

## Windows 빠른 실행

1. 64비트 Python 3.12와 Python Launcher, OpenGL 3.3 Core를 지원하는 드라이버를 준비합니다.
2. 빈 폴더에 `gfx_prep_10_viewer.zip`과 `gfx_prep_10_assets_part01.zip`을 함께 풉니다. `gfx_lab`, `gfx_assets`, `game`, `assets`와 BAT 네 개가 같은 위치에 있어야 합니다.
3. **run_gfx.bat**를 더블클릭합니다. 첫 실행은 가상환경과 패키지를 설치하고 ZIP 내부 파일의 해시를 대조한 뒤 지구 캐시를 만듭니다. 이때 인터넷 연결이 필요합니다. 설치만 다시 하려면 **install_gfx.bat**를 사용합니다.
4. **run_responsive.bat**는 같은 해상도에서 입력 처리를 렌더링 프로세스와 분리합니다. 화면 전체와 선택 정보를 복사하므로 메모리와 표시 지연에 비용이 발생합니다. 최신 입력을 한 건씩 전달해 대기 중인 중간 카메라 자세를 건너뛸 수 있습니다. 화면의 RSS는 렌더 프로세스 값입니다.
5. **benchmark_gfx.bat**는 별도 창들을 순서대로 실행하고 시간별 결과 폴더와 ZIP을 만듭니다. 창을 가리지 말고 시험이 끝날 때까지 기다립니다. 결과는 이 컴퓨터에만 저장됩니다.

## Windows 벤치마크

* 명령 프롬프트에서 `benchmark_gfx.bat --quick`은 실행 경로를 짧게 검사합니다. 기본 실행은 장면당 48프레임과 카메라 2,000프레임, 품질 9회 전환, 지형 샘플링 비교를 포함합니다. `benchmark_gfx.bat --soak`은 창을 반복해서 만드는 1,840초 이동 시험도 실행합니다.
* `result.json`에서 suite와 단계별 상태, OpenGL 렌더러명 및 50ms 결과를 확인합니다. PASS는 프로그램 실행 성공을 뜻합니다. `RUN_CHECK_RENDERER`가 표시되면 장치 관리자에서 실제 사용한 GPU와 대조합니다. 미실행·소프트웨어·판단 불가는 NOT_RUN입니다. 이 검수판은 Windows 실기 시험 전입니다.
* `reference_01_06`은 동기 비교 패스이며 `current_10`은 이번 패스입니다. `direct_ui`와 `isolated_ui`의 switch.csv에서 전체 전환 시간 wall_ms와 최대 이벤트 간격 max_gap_ms를 구분합니다. startup에는 창 생성도 포함합니다. `process.csv`는 프로세스별 RSS를 250ms마다 표본화합니다. 가능한 경우 Windows GPU Process Memory의 전용·공유 사용량을 어댑터별로 기록합니다. 카운터가 없으면 비워 둡니다.
* 실험 결과 ZIP에는 장치명·플랫폼 정보, 프로그램 로그와 렌더 이미지가 담깁니다. 외부로 자동 전송하지 않습니다.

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

## 지형과 천체 검수

* 신규 ZIP 두 개는 이전 제출본과 분리된 빈 경로에 풉니다. Python 3.12용 원본 실행 패키지입니다. 설치 과정에서 지구 텍스처 세 단계를 로컬 디스크에 미리 준비합니다. 검수 중 수정한 자산은 먼저 아래 catalog 명령으로 등록합니다.
* **Terrain sites**에서 Korea, Himalaya, Alps, Andes, Visayas, Svalbard, Bering를 선택하고 Mid/High로 확대합니다. Tile edges로 지역·타일 경계와 세밀도를 표시합니다. 내부 보조선은 4×4 최하위 격자를 가리킵니다. 빨강은 부모, 청록은 세부 자료입니다. 일곱 지역의 해안은 Natural Earth 폴리곤을 더 세밀하게 그립니다. 판정은 기존 4K 격자에 고정해 작은 섬이나 해안에서 시각 경계와 클릭 결과가 다를 수 있습니다.
* **Compare 01–06**은 같은 카메라에서 동기 로딩을 쓰는 종전 패스로 전환합니다. 실제 이전 동작을 재현해 첫 전환과 품질 변경 시 멈출 수 있습니다. 추가된 Haumea·Ryugu의 이전 모습은 비교용 공용 구체입니다. 기존 주제 4개와 렌즈는 상단에서 선택합니다.
* **READY**는 현재 보이는 페이지의 전환이 끝난 상태입니다. 오류는 FALLBACK으로 따로 표시합니다. 오른쪽 위 GL est. 값은 가변 GPU 캐시와 타일 배열의 비용 추정치입니다. 장치 전체 VRAM과 구별합니다. UP은 해당 프레임의 업로드 API 소요 시간입니다.
* Atmosphere, Reflection, Rings, Shadows로 표현을 비교합니다. Clouds는 지구용입니다. Ryugu는 배포본에서 공용 구를 사용합니다. Phobos와 Bennu는 자체 생성한 대체 형상이며 Haumea는 문헌 축 비율로 구성했습니다. 관측 형상 검토 시 본인이 사용 권한을 가진 변환 NPZ가 있는 디렉터리를 GFX_RESEARCH_MODELS로 지정할 수 있습니다. 렌더러는 ryugu.obj_0.npz, phobos.bds_0.npz 및 동일 형식의 단계 1, 2를 읽습니다.
* **J2000**은 지구 외 천체의 정적 IAU 자세와 북극·본초자오선·동쪽 방향을 표시합니다. NO PCK는 미확정 자세입니다. 지구의 지리 좌표와 비교 패스는 기존 방식을 따릅니다. MODEL UV는 시각화 모델의 좌표이며 본초자오선 정합을 보증하지 않습니다.

신규 지역 생성과 색인 작성은 기존 자산을 모두 만든 뒤 실행합니다.

```
python -m gfx_lab.tiles --raw ../raw10 --assets gfx_assets --report ../report10
python -m gfx_lab.shore --raw ../raw10 --assets gfx_assets --report ../report10
python -m gfx_lab.stream gfx_assets
python -m gfx_lab.prime gfx_assets
```
