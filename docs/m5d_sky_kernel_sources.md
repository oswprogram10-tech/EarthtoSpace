# 천체력 파일 4개의 공식 출처, 재사용 조건, 지원 기간

확인한 날: 2026-12-22. 아래 링크를 이날 직접 열어 읽었다. 법률 검토가 아니라 공식 페이지에 적힌 내용의 기록이다.

**현재 상태: 재배포 보류. `assets/sky/kernel_manifest.json`의 `redistribution`은 `NOT_APPROVED` 그대로다.** 파일은 저장소와 설치본에 없고, 게임은 파일을 내려받지 않는다. 이 문서는 승인이 아니다.

## 1. 파일

| 파일 | 공식 위치 | 만든 곳 | 바이트 | 서버의 수정일 |
|---|---|---|---:|---|
| `de440.bsp` | https://ssd.jpl.nasa.gov/ftp/eph/planets/bsp/de440.bsp | JPL Solar System Dynamics(SSD) | 119,799,808 | 2020-12-22 |
| `pck00011.tpc` | https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/pck00011.tpc | NAIF | 131,226 | 2022-12-27 |
| `moon_pa_de440_200625.bpc` | https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/moon_pa_de440_200625.bpc | NAIF(원자료 DE440) | 12,863,488 | 2021-06-26 |
| `moon_de440_250416.tf` | https://naif.jpl.nasa.gov/pub/naif/generic_kernels/fk/satellites/moon_de440_250416.tf | NAIF | 19,478 | 2025-04-16 |

- 합계 132,814,000바이트(126.66 MiB). 네 파일 모두 서버가 알려 준 크기와 목록의 크기가 같다.
- `de440.bsp`는 NAIF가 공개한 MD5 `c9d581bfd84209dbeee8b1583939b148`(https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/aa_checksums.txt)와 우리가 검증에 쓴 파일의 MD5가 같다.
- 나머지 세 파일은 공식 체크섬을 찾지 못했다. 목록의 SHA-256은 공식 주소에서 받은 파일로 우리가 계산한 값이며, NASA/NAIF가 발표한 값이 아니다.

## 2. 지원 기간

| 자료 | 공식 표기 | 출처 |
|---|---|---|
| `de440.bsp` | 1549-12-31 ~ 2650-01-25 (ET) | https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/aa_summaries.txt |
| DE440 논문 소개 | 1550 ~ 2650년 | https://ssd.jpl.nasa.gov/doc/de440_de441.html |
| `moon_pa_de440_200625.bpc` | 1549-12-31 ~ 2650-01-25 (ET) | https://naif.jpl.nasa.gov/pub/naif/generic_kernels/pck/moon_pa_de440_200625.cmt |
| `pck00011.tpc` | 전체에 대한 유효 기간 표기를 찾지 못함(계산식) | 파일 본문 |
| `moon_de440_250416.tf` | 유효 기간 표기를 찾지 못함(좌표계 정의) | 파일 본문 |

게임이 쓰는 기간은 이보다 좁은 1836-01-01 ~ 2100-12-31(TDB)이다. 이것은 게임의 범위이지 파일의 한계가 아니다. ET는 이 게임이 쓰는 TDB와 같은 시각 척도다.

## 3. 공식 페이지에 적힌 재사용 조건

**NAIF 규칙** — https://naif.jpl.nasa.gov/naif/rules.html

| 항목 | 내용 |
|---|---|
| Kernels Distribution | NAIF 서버의 커널은 같은 페이지의 다른 규칙을 지키면 누구나 받아 쓸 수 있다 |
| Kernels Redistribution | "Redistribution of SPICE kernels distributed by NAIF is permitted as long as they have not been modified." 고쳤다면 원제작자 표기를 마지막으로 고친 사람의 이름과 소속으로 바꿔야 한다. 다른 기관이 배포한 커널은 그 기관의 규칙을 따른다 |
| Modifications | 고친 커널은 설명을 달고 검증하며 파일 이름도 바꿔야 한다 |
| Commercial Use | SPICE 구성 요소를 상용 제품에 쓸 수 있고 요금이나 라이선스가 필요 없다. NAIF의 지원은 제한된다 |
| Acknowledgement | 출처 표시를 권장한다(의무라고 적혀 있지 않다). 방법: https://naif.jpl.nasa.gov/naif/credit.html |

**JPL SSD 안내** — https://ssd.jpl.nasa.gov/faq.html ("I'd like to publish information from your site on my site" 항목)

- "No permissions are needed. The data provided on this site are considered public domain."
- 사용이 NASA/Caltech/JPL의 보증을 뜻하지 않는다. 출처 표시를 권하며, 자료를 고쳤으면 그 사실을 밝혀야 한다.

## 4. 보류한 이유

위 문구만 보면 고치지 않은 파일의 재배포가 허용되는 방향이다. 그래도 다음이 정해지지 않아 승인으로 적지 않았다.

1. SSD의 문구는 사이트 자료 전반에 대한 안내다. `de440.bsp` 파일 자체를 가리켜 설치본 동봉을 허락한다는 문장은 찾지 못했다.
2. NAIF에서도 같은 이름의 `de440.bsp`를 배포한다. NAIF 규칙을 적용하려면 NAIF에서 받은 것을 기준으로 삼을지 정해야 한다. 지금 목록의 주소는 SSD다.
3. `pck00011.tpc`는 IAU 작업반 보고서의 값을 주로 담고 있다. NAIF 규칙 외의 조건이 있는지 확인하지 않았다.
4. 미국 밖에서 파는 상용 게임에 넣을 때의 효력은 법률 판단이라 여기서 결론 내지 않는다.

지금 방식(플레이어가 공식 주소에서 직접 받아 폴더를 지정)은 이 결정이 없어도 된다. 나중에 동봉을 검토한다면 NAIF에 문의한 답을 이 문서에 남기고 나서 사용자가 결정해야 한다.
