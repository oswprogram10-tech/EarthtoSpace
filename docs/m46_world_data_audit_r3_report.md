# ETS-M46-AUDIT-R3-NARROW — 검사 도구의 0 처리와 줄바꿈 규칙만 좁게 보완

작성일: 2026-12-21. 브랜치 `m46/world-state-data-audit-r3`(R2 `221ad927732be504132d9d848660d3c07d135109`에서 분기).
독립 Codex 검수에서 R2 자료와 결합표는 GO였다. 이번에는 검사 도구만 고쳤다. 자료, 결합표, 시범판, 게임 코드, 활성 기본값, 실제 적용은 바꾸지 않았다. PR·main 병합도 없다.

## 1. 무엇이 바뀌었나

1. **명시적 0은 검증될 때만 허용**(`tools/m46_world_data_audit.py`)
   - R2에서는 `pop_r3_errors()`가 값 0을 만나면 `historical_zero`만 보고 `continue`했다. 그래서 출처·판정·범위 검사를 건너뛰었다.
   - 이제는 `pop_zero_errors()`가 아래 조건을 **모두** 요구한다. 하나라도 빠지면 감사가 실패한다.
     - 근거: `historical_zero = established`
     - 출처: URL
     - 주 전체 범위의 날짜 있는 기록 분류: 1836-01-01 기록, 1836년 기록, 승인 연말 대용, 다른 날짜 기록(창·이전·이후·보간). 보류·미상·부분·격자는 안 된다.
     - 대상 범위: `source_geography`
     - 시점: `observation_date`
     - 신뢰도 판정: `unknown`·`n/a`·빈칸은 안 된다
     - 판정: `retain`/`replace`/`fill`. `hold`는 안 된다.
   - `_pop_bucket()`도 검증되지 않은 0이면 `evidenced_zero`로 바꾸지 않고 오류를 낸다.
   - 보류 행이나 양수 행에 `historical_zero = established`가 붙어 있으면 거부한다. 보류와 양수는 0으로 바뀌지 않는다.
2. **`.gitattributes`를 좁힘**
   - R2의 `data/history/1836/world_audit/** -text`를 지웠다.
   - 기존 감사 폴더의 루트 JSON 규칙(`world_audit/*.json -text`, R1)은 유지했다.
   - 원본 바이트 보존이 필요한 입력 11개만 경로를 하나씩 지정했다: TSV 10개 + `inputs/resource_r2/resource_deposits.r2.json`.
   - `inputs/archives.json`은 파싱한 JSON으로 비교하므로 규칙이 필요 없다(일반 파일처럼 CRLF로 바뀌어도 됨).
   - `git add --renormalize .` 결과 바뀐 파일이 없다.

## 2. 어떻게 확인했나

- **Benevento 조합**(`hist1836.EUR.IT_PAP_BENEVENTO`): 실제 행은 값 없음·`unstable_hold`·`hold`다. 테스트에서는 0·`established`·`unstable_hold`·`hold`·URL 없음으로 바꿔 넣었다.
  - 감사가 실패한다(출처 URL, 분류, decision 세 가지 사유).
  - `build_join`도 거부한다. `evidenced_zero`가 되지 않는다.
- **양성**: 실제 1836년 기록 행(`hist1836.EUR.CH_NW`, year_proxy)을 근거를 모두 갖춘 0으로 바꾸면 통과한다.
  - `evidenced_zero` 1, 1836년 기록 9, 보류 42가 된다.
  - 나머지 1,294행은 커밋된 결합표와 같다.
- **음성 12개**: 조건을 하나씩 빼면 각각 거부된다(근거 표시, URL 없음, URL 아닌 글자, 보류·미상·부분·격자 분류, 범위, 시점, 신뢰도 unknown·n/a, decision hold).
- 보류와 양수에 0 표시를 붙이면 거부되고, 분류는 그대로다(hold_unknown, record_1836_year).
- 감사 테스트: 70 → **86 통과**(새 16개, 기존 기대값 변경 없음).
- 결합표: `--write`로 다시 만들었다. 바이트가 R2와 같다.
  - 파일 sha256 `b0a81ebfa02d40f5b3d339747e100d0772ba958767d0fdb9338c7a9f53e8982b`
  - join_sha256 `98764f57a6f6688c9872ed1bf30c9385ae0782a208fa31c369b8348b038be6cd`
  - 1,295행, 수치 1,253, 보류·미상 42, 근거 있는 0 0
  - 기존 상한 초과 169쌍
  - 시설 후보 837단계(GDP 대체 366 / 문헌 우선 보류 24 / 근거 없음 보류 447 / 거부 0)
- 원본 ZIP 4개의 sha256과 내부 파일 57개 해시를 업로드 원본에서 다시 계산했다. `archives.json`과 모두 같고, 저장소 입력 11개도 같다.
- 빠른 테스트와 OFF 지문: 4절 참고.

### 줄바꿈 확인 명령(재검수용)

속성 확인. 고정 11개는 `unset`, `archives.json`은 `unspecified`가 나와야 한다.
```bash
git check-attr text -- data/history/1836/world_audit/inputs/*/* data/history/1836/world_audit/inputs/archives.json data/history/1836/world_audit/*.json
```

Windows CRLF 체크아웃 재현. 아래 명령은 Linux에서 실행했고, Windows에서도 같은 명령으로 확인할 수 있다.
```bash
git clone --config core.autocrlf=true --single-branch --branch m46/world-state-data-audit-r3 https://github.com/oswprogram10-tech/EarthtoSpace ets-crlf
```

복제본 안에서 고정 입력 11개의 바이트 해시를 `archives.json`과 비교한다.
```bash
python -I -c "import json,hashlib;d=json.load(open('data/history/1836/world_audit/inputs/archives.json'));print(all(hashlib.sha256(open('data/history/1836/world_audit/inputs/%s/%s'%(p['id'],f),'rb').read()).hexdigest()==c['sha256'] for p in d['packages'] for f,c in p['committed'].items()))"
```

복제본 안에서 검사 도구를 실행한다. `OK: 1295 states, join_sha256=98764f57…`가 나와야 한다.
```bash
python tools/m46_world_data_audit.py
```

이번 실행 결과(`core.autocrlf=true` 복제본):
- 고정 11개는 CR 0줄이고 해시가 모두 같았다(True).
- `archives.json`(146줄), `resource_deposits.json`(282줄), `belgium_pilot.json`(406줄)은 CRLF로 바뀌었다. 그래도 검사기는 OK였고, 감사 테스트도 86 통과했다.
- 감사 폴더 루트 JSON 4개는 기존 규칙대로 LF 그대로였다.

## 3. 남은 문제

- 실제 Windows 11 환경의 체크아웃은 미검증이다(Linux에서 `core.autocrlf=true`로 재현).
- 지금 자료에는 근거 있는 0이 없다(R3 `historical_zero`는 `not_established` 1,294, `n/a` 1). 0 규칙은 앞으로 들어올 행을 위한 것이다.
- R2 보고서의 남은 문제(격자 추정 비중, 문서가 직접 준 시설 단계 0, FacilityLedger 미제공, 후보 적용 여부 결정)는 그대로다.

## 4. 빠른 테스트와 OFF

- 빠른 테스트 전체(`-m "not slow"`, 5묶음을 차례로 실행): **2,125 통과, 73 건너뜀, 0 실패**.
  - 묶음별: 476 / 424 / 411 / 304 / 510
  - R2 2,109에 새 테스트 16개가 더해진 수다.
- OFF 지문(1836·1957·2035, 시작·4주 뒤·저장·재저장)이 `origin/main` `076abb0`과 **모두 같다**.
  - 1836 저장 `4caab187c8baf8a8`
  - 1957 저장 `66e9849f51c2921a`
  - 2035 저장 `a388938e568c7eaf`
