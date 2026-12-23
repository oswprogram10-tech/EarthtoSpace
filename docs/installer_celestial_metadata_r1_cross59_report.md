# 설치 프로그램 천체 자료 R1 — R3 cross59 위 교차본

브랜치 `build/installer-celestial-metadata-r1-cross59`
- R3만 담은 교차본 `build/installer-report-guard-r3-cross59`(`189bc61`, main #59 + R3 `f728234`)에 천체 자료 R1 `97d0690`을 보통 병합했다.
- main 병합·PR·RC·배포 없음.
- 원래 R1 브랜치(`build/installer-celestial-metadata-r1`, cross57 위)와 R3 cross59 브랜치는 바꾸지 않았다.

## 1. 바뀐 것

- 병합 커밋 `860141e874710d9fcb20a2aaa098bc896547938e`, tree `203bbe2100118d31f50c168a150cca9066a06ae8`.
- R1이 바꾼 경로 15개 중 13개는 `97d0690`의 blob과 같다.
- 그 밖의 경로 1583개는 cross59의 blob과 같다.
- 충돌은 두 곳이었고, 양쪽을 모두 남겼다.
  - `.gitattributes`: #59와 R1이 같은 자리에 규칙을 한 줄씩 더했다(`tests/asset_credit_check_r3_dfc5e47.py -text`, `build/body_glb_release_manifest.json -text`).
  - `docs/HANDOFF.md`: R1 줄을 위에 두었다.
- 지킨 것: GLB 0개, 커널 0개, 내려받기 없음, 기본 켜짐 없음, 권리 결정 없음.

## 2. 확인

- 집중 시험(설치 프로그램 전체, 하늘 자료, 위성, 천체 자산, #59 권리 고지 사전 검사): 852 통과 / 6 건너뜀.
- 실제 공식 커널 시험(천체 자료 R1 + 위성 커널): 35 통과.
- 빠른 시험 전체는 이 브랜치 위의 인수 검사 브랜치에서 돌렸다. 그 트리는 이 트리를 모두 담는다(`docs/installer_celestial_acceptance_r1_report.md`).
- CI 결과는 최종 보고에 적는다(이 문서 커밋이 SHA를 바꾸므로).

## 3. 남은 문제

- R1 보고서의 남은 문제(GLB 실제 바이트 NOT_RUN, Windows 독립 검수, 카탈로그 설명문의 옛 문장)는 그대로다.
