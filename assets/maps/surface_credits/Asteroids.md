## 형상 출처와 사용 조건

원본 해시, 개별 제품·저자·좌표계·해상도·결측 한계·권리 링크는 각 manifest의 source에 보존했다. 그 안의 mesh_sha256과 가상 핀은 입력 R1 기준이다. 새 데이터는 최상위 payload_sha256과 assignment_sha256으로 검증한다. precision은 원본 고유 모서리 길이의 10분위·중앙·90분위 km이며 관측 정확도를 나타내지 않는다.

베누는 OSIRIS-REx OLA 고도 관측, 류구는 Hayabusa2 SfM 영상 복원, 베스타는 Dawn SPC 영상 복원이다. 베스타 북부 등 영상과 조명 제약이 있는 곳의 정확도는 균일하지 않다. 프시케와 아포피스는 지상 관측 추정 모델이다. 위 5개 모두 닫힌 전역 형상이나 관측 여부를 구분할 면별 마스크는 없다. R1 확대 화면도 같은 형상을 사용했으므로 추가 고해상도 패치 자료는 없었다. 실제 관측 이상의 지형을 생성하지 않았다.

[NASA/JPL NAIF SPICE 사용 규칙](https://naif.jpl.nasa.gov/naif/rules.html)의 커널 배포·수정과 상업적 사용 조항을 따른다. [ORX](https://naif.jpl.nasa.gov/pub/naif/ORX/kernels/dsk/), [DAWN](https://naif.jpl.nasa.gov/pub/naif/DAWN/kernels/dsk/), [PSYCHE](https://naif.jpl.nasa.gov/pub/naif/PSYCHE/kernels/dsk/)의 수치 형상을 독립 NPZ 메시로 변환했다. 원본 또는 수정된 SPICE 커널과 툴킷은 배포하지 않는다. 류구는 Naru Hirata 및 Hayabusa2 Shape Model Team, Murakami et al., [DARTS / C-SODA / ISAS / JAXA, Hayabusa2 SPICE Kernel Archive Bundle v1.0](https://darts.isas.jaxa.jp/doi/hyb2/hyb2-00600.html), 2025, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)을 따른다. 출처와 라이선스 및 변경 표기를 유지한다. EarthtoSpace 독립 제작본에서 정점 용접, 삼각형 분할, 조명과 가상 구역을 추가했다. 기관의 추천·공인을 뜻하지 않는다. 출처가 불명확한 별도 영상·자산은 들어 있지 않다.
