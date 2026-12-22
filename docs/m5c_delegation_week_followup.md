# 후속 과제 기록: 지역 "통치 위임" 줄의 주 번호 (수정하지 않음)

이 문서는 원인과 시험만 기록한다. 고치는 일은 이후 새 브랜치에서 한다. D04 PR(#40, `m5c/d04-lifesupport-effects-r1`)에서는 고치지 않는다.

## 어디서 보이나
- 정치 → 우주 정체 미리보기(기본 OFF, `ETS_M5C_POLITY_FOUNDATION=1`)의 우주 거점 행, "통치 위임" 칸.
- 예: `연방 위임(우주 식민지 통치, 근거 헌장, 10주부터, 53주 전까지) — 누가 누구에게 맡겼는지는 기록 없음`

## 원인
- `game/politics/polity_foundation.py` `_delegation_fact` 416~418행이 위임 기록의 `since_week`, `until_week`를 그대로 글자로 쓴다: `f"{d.since_week}주부터"`, `f"{d.until_week}주 전까지"`.
- 이 값은 게임 내부의 주 번호(0부터, 연도 없이 계속 셈)다.
- 화면 위쪽 날짜는 `game/core/state_diff.py` `_format_week_date(week, start_year)`로 1부터, 연도별로 센다. 내부 0주 = `2035년 W01`, 내부 52주 = `2036년 W01`.
- 위임이 유효한 주: `game/politics/facility_rights.py` `delegations()`에서 `since ≤ 현재 주 < until`(`until`이 되는 주에 끝남, `until < 0`은 기한 없음).
- 그래서 내부 10주에 시작해 53주에 끝나는 위임은 실제로 `2035년 W11`부터 `2036년 W01`까지 유효하다. 그런데 화면에는 "10주부터, 53주 전까지"라고 나온다. 시작이 1주 이르게 읽히고, 끝은 연도 없이 나온다.
- D04 생명유지 창(같은 원인)은 `life_support_account.py`에서 `_format_week_date`를 함께 써서 고쳤다(보고서 `docs/m5c_d04_life_support_r1_report.md` 6절). 같은 방법을 쓰면 된다.

## 정확한 시험 (고친 뒤 통과해야 하는 것)
현재 코드에서는 첫 번째 새 문구 확인에서 실패한다(확인함, main `8ba1a35`과 #40 병합 트리).

```python
from game.core.constants import LAW_SLOT_COLONY
from game.core.engine import SimulationCore
from game.core.state_diff import _format_week_date
from game.politics import polity_foundation as pf
from game.politics.registry import set_region_law


def test_delegation_weeks_are_the_top_bar_dates():
    st = SimulationCore.load_scenario(ROOT / "data" / "scenario_2035.json", seed=42).state
    r = st.region_code_to_idx["luna_shackleton"]

    def said() -> str:
        row = next(x for x in pf.view(st, 0).settlements if x.ref == f"region:{int(st.region_uid[r])}")
        return next(f for f in row.facts if f.label == "통치 위임").text

    st.current_week = 10  # top bar: 2035 W11
    set_region_law(st, r, LAW_SLOT_COLONY, 3, "federal_delegation", "charter")  # since tick 10
    st.lawovr_until_week[:] = 53  # in force for ticks 10..52; tick 52 = 2036 W01 is its last week
    assert _format_week_date(10, 2035) == "2035년 W11" and _format_week_date(52, 2035) == "2036년 W01"
    text = said()
    assert "2035년 W11부터" in text and "2036년 W01까지" in text, text
    assert "10주부터" not in text and "53주 전까지" not in text, text
    st.current_week = 52  # 2036 W01: still in force, the line names this very week as the last
    assert "2036년 W01까지" in said()
    st.current_week = 53  # 2036 W02: ended
    assert said() == "지금 유효한 위임 없음, 끝난 기록 1건"
```

- 넣을 곳: `tests/test_m5c_corp_owner_identity.py`(이미 `_core`, `pf`, `set_region_law`, `LAW_SLOT_COLONY`를 가져온다. `test_the_settlement_page_says_none_active_and_ended_delegations` 다음).
- 끝 주 표시는 "마지막으로 유효한 주까지"(`until - 1`의 날짜 + "까지")로 정했다. 원래 "N주 전까지"(N주가 되기 전까지)와 같은 뜻을 위쪽 날짜로 옮긴 것이다. 다른 문구를 고르면 시험의 기대 문구도 함께 정한다.
- 시작 연도 1957·1836과 W52→다음 해 경계도 같은 방식으로 더 시험할 수 있다(D04 시험 `_end_at_year_boundary` 참고).
- 기존 시험 중 위임의 내부 주 번호 문구를 기대하는 것은 없다(`tests/`에서 "주 전까지", "주부터," 검색 결과 없음).

## 범위
- 문구만 바꾸면 된다. 위임 판정(`facility_rights.delegations`), 법 적용(`registry.effective_law`), 저장은 바꿀 필요가 없다.
