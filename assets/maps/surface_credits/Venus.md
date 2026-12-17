## 원자료와 한계

이전 금성 패키지의 전역·마아트산 고도와 오차 자료를 바이트 그대로 보존했다. [NASA PDS JPL Imaging Node](https://pds-imaging.jpl.nasa.gov/data/magellan/mg_3002/), Peter G. Ford (MIT) 및 Magellan Team. MGN-V-RDRS-5-GDR-TOPOGRAPHIC-V1.0, MG_3002, GTDR-SINUS.3;1 및 GTDR-ERROR.3;1, 1993-04-01. [NASA Open Data](https://data.nasa.gov/dataset/mgn-v-rdrs-5-global-data-record-topographic-v1-0)가 이 데이터셋에 표시한 미국 퍼블릭 도메인 us-pd에 근거해 변경·재배포할 수 있는 수치를 채택했다. 재투영·색상·명암과 게임 경계는 자체 제작이다. 출처와 가공 사실을 유지한다. 기관 보증이나 로고, 별도 권리가 불분명한 영상·글꼴은 포함하지 않았다.

원본 좌표는 IAU 1985 행성 고정 동경, 고도는 중심 반경에서 6,051,800 m를 뺀 값이다. 전역 고도는 0..360°E, 2048×1024, 약 18.56 km이며 172,956개 결측 셀을 사선으로 표시한다. 마아트산은 186.06445..202.93945°E, −4.921875..6.328125°, 384×256, 약 4.64 km이며 결측 0개다. 자료를 바꿀 때 0..360° 동경과 게임 −180..180°의 차이를 변환한다. 관측 폭은 약 10~30 km로 달라진다. ID 격자 해상도는 관측 해상도와 독립적이다. `terrain/manifest.json`과 `terrain/source-lock.json`에 제품과 원본 해시 71개가 있다. 자료가 없는 곳에도 선택용 프로빈스가 있으며 권리나 점유를 판단하지 않는다.
