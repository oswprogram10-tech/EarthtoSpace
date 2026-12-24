"""What the 2100 settlement window says, in Korean and English (ETS-M5C-ENDGAME-2100-A).

Built only from the immutable ``EndgameLedger`` of a StateSnapshot, the current week and the player's permanent UID. The
stored points, totals and ranks are shown; nothing is computed again. Two different totals never look the same
(``score_a.distinct_labels``). For other countries only the settled totals are shown: no site is named and an unknown base is
not placed, so the window tells nothing about a site the player has not explored. While a settlement is on HOLD, no
other country's space figures or GDP are shown.
"""

from __future__ import annotations

import html
from dataclasses import dataclass
from fractions import Fraction

from endgame.calendar import year_and_week
from endgame.settlement import CONFIRMED, EndgameLedger, gdp_mean, self_sufficient_population
from endgame.score_a import distinct_labels

LANGS = ("ko", "en")

# English names of the countries the stock scenarios have. A country founded in play keeps its own stored name.
NAMES_EN = {
    (1836, "BRZ"): "Empire of Brazil", (1836, "DEI"): "Dutch East Indies", (1836, "FRA"): "Kingdom of France",
    (1836, "GBR"): "United Kingdom of Great Britain and Ireland", (1836, "PRU"): "Kingdom of Prussia",
    (1836, "USA"): "United States of America", (1836, "BEL"): "Kingdom of Belgium",
    (1957, "USA"): "United States of America", (1957, "SOV"): "Soviet Union",
    (1957, "EUR"): "Western European Space Union", (1957, "CHI"): "People's Republic of China",
    (1957, "BRZ"): "Republic of Brazil", (1957, "IDN"): "Indonesia",
    (2035, "USA"): "United States of America", (2035, "CHI"): "People's Republic of China",
    (2035, "EUR"): "European Union", (2035, "INI"): "Republic of India",
    (2035, "BRZ"): "Federative Republic of Brazil", (2035, "IDN"): "Republic of Indonesia",
}

T = {
    "ko": {
        "menu": "2100 결산(시험)", "close": "닫기", "go_on": "계속 플레이", "open": "결산 보기", "other": "English",
        "date": "{y}년 {w}주차", "now": "지금: {d}",
        "waiting": "아직 결산 전입니다",
        "waiting_text": "2100년 1주차부터 52주차까지 나라마다 매주 GDP를 기록하고, 52주차가 끝나면 한 번 확정합니다. "
                        "그 전에는 확정된 점수와 순위가 없습니다.",
        "recording": "2100년 기록 중: {n}/52주",
        "confirmed": "2100년 결산 확정", "hold": "2100년 결산 보류(HOLD)",
        "at": "기준: 2100년 52주차가 끝난 때. 한 번 저장된 결산이며 다시 계산하지 않습니다.",
        "winner": "1위: {n} ({t}점)", "winners": "공동 1위: {n} ({t}점)",
        "hold_text": "확인할 수 없는 값이 있어 점수, 순위, 1위를 정하지 않았습니다. 모르는 값을 0으로 채우지 않습니다.",
        "why": "보류 이유",
        "sandbox": "게임은 끝나지 않습니다. 결산과 상관없이 원하는 만큼 계속 플레이할 수 있습니다.",
        "ranks": "나라별 점수", "values": "나라별 확인된 값", "rank": "{r}위", "shared": "공동 {r}위", "me": "나",
        "points": "{t}점", "not_counted": "계산하지 않음",
        "parts": "위신 {0} · GDP {1} · 우주 자급 인구 {2} · 마일스톤 {3}",
        "raw": "위신 {p}, 연평균 GDP {g}, 우주 자급 인구 {s}명, 마일스톤 {m}/11", "raw_hold": "위신 {p}, 마일스톤 {m}/11",
        "founded": "2100년에 생긴 나라: 생기기 전 {n}주의 GDP는 0입니다.",
        "subject": "종속국",
        "disputed": "보상 기록에만 있고 이 나라의 달성 기록에는 없는 마일스톤 {n}개는 세지 않았습니다.",
        "odd": "중복되거나 목록에 없는 마일스톤 기록 {n}개는 세지 않았습니다.",
        "sites": "내 우주 거점", "site": "{n}: 거주 {p}명 × 자급률 {s}% = {q}명", "site_empty": "{n}: 거주 인구 없음",
        "site_unknown": "{n}: 거주 {p}명, 자급률 기록 없음",
        "excluded": "결산에서 뺀 나라(다스리는 지역 없음): {n}",
        "rule": "계산 방법",
        "rules": ("종합점수 = 위신 30% + GDP 30% + 우주 자급 인구 25% + 마일스톤 15%.",
                  "위신, GDP, 우주 자급 인구는 가장 큰 나라를 1000점으로 하고 나머지는 비례합니다. 모두 0이면 모두 0점입니다.",
                  "GDP는 2100년 52주 GDP의 평균입니다. 우주 자급 인구는 지구 밖 거주 인구 × 저장된 자급률입니다.",
                  "마일스톤은 11개 가운데 스스로 달성한 수입니다. 마일스톤 보상은 위신에도 이미 들어 있어 일부 겹칩니다.",
                  "점수가 정확히 같을 때만 공동 순위입니다."),
        "sol": "태양계 통합 연방 조기 승리: 보류(HOLD)",
        "sol_text": "이 게임에는 연방의 법적 구성, 회원국과 권한, 지구부터 외곽까지의 권역, 승리 조건을 확인할 근거가 "
                    "아직 없어 판정하지 않습니다.",
        "reasons": {
            "weeks_missing": "2100년 GDP 기록이 {d}/52주뿐입니다(기록을 켜지 않은 주가 있음).",
            "year_passed": "2100년이 지난 뒤에 기록을 켰습니다. 2100년 당시의 값이 없습니다.",
            "gdp_unknown": "{n}: 2100년 GDP 가운데 확인할 수 없는 주가 있습니다.",
            "creation_unproven": "{n}: 2100년에 새로 생겼다는 것을 확인할 수 없어 그 전 GDP를 알 수 없습니다.",
            "prestige_unknown": "{n}: 위신 값을 확인할 수 없습니다.",
            "self_sufficiency_unknown": "{n}: 사람이 사는 우주 거점의 자급률 기록이 없습니다.",
            "population_duplicate": "인구 기록이 겹쳐 우주 인구를 셀 수 없습니다.",
            "no_country": "결산할 나라가 없습니다.",
        },
        "notice_ok": "2100년 결산이 확정되었습니다. {w}. 게임은 끝나지 않고 계속됩니다.",
        "notice_hold": "2100년 결산을 보류했습니다. 확인할 수 없는 값이 있어 점수와 1위를 정하지 않았습니다. 게임은 계속됩니다.",
        "preview": "이 창은 확정 결산이 아니라 지금 값의 미리보기입니다. 아래의 '미정', '정하지 않음'은 이 미리보기가 점수를 계산하지 "
                   "않는다는 뜻입니다. 확정된 점수는 '2100 결산(시험)' 창에만 나옵니다.",
    },
    "en": {
        "menu": "2100 settlement (test)", "close": "Close", "go_on": "Keep playing", "open": "View settlement",
        "other": "한국어",
        "date": "{y}, week {w}", "now": "Now: {d}",
        "waiting": "Not settled yet",
        "waiting_text": "Each country's GDP is recorded every week from week 1 to week 52 of 2100, and the result is settled once "
                        "when week 52 ends. Until then there is no confirmed score or rank.",
        "recording": "Recording 2100: {n}/52 weeks",
        "confirmed": "2100 settlement confirmed", "hold": "2100 settlement on HOLD",
        "at": "As of the end of week 52 of 2100. Stored once and never calculated again.",
        "winner": "First: {n} ({t} points)", "winners": "Shared first: {n} ({t} points)",
        "hold_text": "Some values cannot be verified, so no score, rank or first place was set. Unknown values are never "
                     "filled in as 0.",
        "why": "Why it is on hold",
        "sandbox": "The game does not end. You can keep playing as long as you like, whatever the result.",
        "ranks": "Scores by country", "values": "Verified values by country", "rank": "#{r}", "shared": "Shared #{r}",
        "me": "you",
        "points": "{t} points", "not_counted": "not calculated",
        "parts": "Prestige {0} · GDP {1} · Self-sufficient space population {2} · Milestones {3}",
        "raw": "Prestige {p}, average GDP {g}, self-sufficient space population {s}, milestones {m}/11",
        "raw_hold": "Prestige {p}, milestones {m}/11",
        "founded": "Founded in 2100: GDP is 0 for the {n} weeks before it existed.",
        "subject": "subject",
        "disputed": "Not counted: {n} milestone(s) found only in the reward list, not in this country's own record.",
        "odd": "Not counted: {n} repeated or unlisted milestone record(s).",
        "sites": "Your space bases", "site": "{n}: {p} residents × {s}% self-sufficiency = {q}",
        "site_empty": "{n}: no residents", "site_unknown": "{n}: {p} residents, no self-sufficiency record",
        "excluded": "Left out (governs no region): {n}",
        "rule": "How it is calculated",
        "rules": ("Score = prestige 30% + GDP 30% + self-sufficient space population 25% + milestones 15%.",
                  "For prestige, GDP and self-sufficient space population, the largest country gets 1000 and the others are in "
                  "proportion. If all are 0, all get 0.",
                  "GDP is the average of the 52 weeks of 2100. Self-sufficient space population is residents off Earth × stored "
                  "self-sufficiency.",
                  "Milestones are those a country achieved itself, out of 11. Milestone rewards are also part of prestige, so "
                  "the two partly overlap.",
                  "Countries share a rank only when their scores are exactly equal."),
        "sol": "Solar Union early victory: HOLD",
        "sol_text": "The game has no verifiable record yet of the union's legal formation, its members and powers, its zones "
                    "from Earth to the outer system, or the victory condition, so it is not judged.",
        "reasons": {
            "weeks_missing": "Only {d} of 52 weeks of 2100 GDP were recorded (recording was off for some weeks).",
            "year_passed": "Recording was switched on after 2100. The values of 2100 are not known.",
            "gdp_unknown": "{n}: the GDP of some week of 2100 cannot be verified.",
            "creation_unproven": "{n}: its founding in 2100 cannot be verified, so its earlier GDP is unknown.",
            "prestige_unknown": "{n}: its prestige cannot be verified.",
            "self_sufficiency_unknown": "{n}: an inhabited space base has no self-sufficiency record.",
            "population_duplicate": "Population records overlap, so space population cannot be counted.",
            "no_country": "There is no country to settle.",
        },
        "notice_ok": "The 2100 settlement is confirmed. {w}. The game does not end; it goes on.",
        "notice_hold": "The 2100 settlement is on hold. Some values cannot be verified, so no score or first place was set. "
                       "The game goes on.",
    },
}


@dataclass(frozen=True, slots=True)
class Row:
    head: str
    lines: tuple[str, ...]
    is_player: bool


@dataclass(frozen=True, slots=True)
class View:
    lang: str
    phase: str  # "waiting" | "recording" | "confirmed" | "hold"
    title: str
    now: str
    lead: tuple[str, ...]  # winner or hold text, basis, sandbox
    reasons: tuple[str, ...]
    rows: tuple[Row, ...]  # by rank, then permanent UID; by UID on HOLD
    sites: tuple[str, ...]
    excluded: str


def country_name(lang: str, start_year: int, tag: str, name: str) -> str:
    return NAMES_EN.get((start_year, tag), name) if lang == "en" else name


def date_text(lang: str, start_year: int, week: int) -> str:
    y, w = year_and_week(start_year, week)
    return T[lang]["date"].format(y=y, w=w)


def _int(v: Fraction) -> str:
    return f"{int(v):,}"  # people: whole persons, rounded down


def _labels(values: list, decimals: int) -> list[str]:
    """Labels of known values (None -> "")."""
    known = iter(distinct_labels([Fraction(v) for v in values if v is not None], decimals))
    return ["" if v is None else next(known) for v in values]


def _exact(row) -> Fraction:
    return Fraction(int(row.total_exact[0]), int(row.total_exact[1]))


def winner_text(led: EndgameLedger, lang: str) -> str:
    s, t = led.settlement, T[lang]
    totals = distinct_labels([_exact(r) for r in s.rows])
    names = [country_name(lang, led.start_year, r.tag, r.name) for r in s.winners]
    total = next(x for r, x in zip(s.rows, totals) if r.rank == 1)
    return t["winners" if len(names) > 1 else "winner"].format(n=", ".join(names), t=total)


def build_view(led: EndgameLedger, week: int, player_uid: int, lang: str) -> View:
    t = T[lang]
    now = t["now"].format(d=date_text(lang, led.start_year, week))
    s = led.settlement
    if s is None:
        recording = week >= led.first_week
        title = t["recording"].format(n=len(led.weeks)) if recording else t["waiting"]
        return View(lang, "recording" if recording else "waiting", title, now, (t["waiting_text"], t["sandbox"]), (), (), (), "")
    name = {r.uid: country_name(lang, led.start_year, r.tag, r.name) for r in s.rows}
    reasons = tuple(t["reasons"][code].format(n=name.get(uid, ""), d=d) for code, uid, d in s.reasons)
    excluded = t["excluded"].format(n=", ".join(country_name(lang, led.start_year, g, n) for _u, g, n in s.excluded)) \
        if s.excluded else ""
    ok = s.status == CONFIRMED
    prestige = _labels([r.prestige for r in s.rows], 0)
    totals = distinct_labels([_exact(r) for r in s.rows]) if ok else [""] * len(s.rows)
    parts = [_labels([r.points[k] for r in s.rows], 1) for k in range(4)] if ok else []
    gdps = _labels([gdp_mean(r.gdp_weeks) for r in s.rows], 0) if ok else []
    rows = []
    for i, r in enumerate(s.rows):
        lines = []
        tags = [x for x in (t["me"] if r.uid == player_uid else "", t["subject"] if r.subject_type else "") if x]
        head = name[r.uid] + (f" ({', '.join(tags)})" if tags else "")
        if ok:
            shared = sum(1 for x in s.rows if x.rank == r.rank) > 1
            head = f"{t['shared' if shared else 'rank'].format(r=r.rank)} {head}: {t['points'].format(t=totals[i])}"
            lines.append(t["parts"].format(*(p[i] for p in parts)))
            lines.append(t["raw"].format(p=prestige[i], g=gdps[i], s=_int(self_sufficient_population(r.sites)),
                                         m=len(r.milestones)))
            if r.gdp_weeks_before_creation:
                lines.append(t["founded"].format(n=r.gdp_weeks_before_creation))
        else:
            lines.append(t["raw_hold"].format(p=prestige[i] or t["not_counted"], m=len(r.milestones)))
        disputed = sum(1 for x in r.records_not_counted if x.startswith("no_own_record:"))
        odd = len(r.records_not_counted) - disputed
        if disputed:
            lines.append(t["disputed"].format(n=disputed))
        if odd:
            lines.append(t["odd"].format(n=odd))
        rows.append((r.rank or 0, r.uid, Row(head, tuple(lines), r.uid == player_uid)))
    rows.sort(key=lambda x: x[:2])
    sites = []
    for x in next((r.sites for r in s.rows if r.uid == player_uid), ()):
        if x.pop <= 0:
            sites.append(t["site_empty"].format(n=x.name))
        elif x.self_sufficiency is None:
            sites.append(t["site_unknown"].format(n=x.name, p=f"{x.pop:,}"))
        else:
            sites.append(t["site"].format(n=x.name, p=f"{x.pop:,}", s=f"{x.self_sufficiency:.1f}",
                                          q=_int(x.pop * Fraction(x.self_sufficiency) / 100)))
    lead = (winner_text(led, lang), t["at"], t["sandbox"]) if ok else (t["hold_text"], t["sandbox"])
    return View(lang, "confirmed" if ok else "hold", t["confirmed" if ok else "hold"], now, lead, reasons,
                tuple(x[2] for x in rows), tuple(sites), excluded)


def view_html(v: View) -> str:
    e, t = html.escape, T[v.lang]
    out = [f"<h3>{e(v.title)}</h3>", f"<p><b>{e(v.lead[0])}</b></p>"] + [f"<p>{e(x)}</p>" for x in v.lead[1:]]

    def section(title: str, items) -> None:
        out.append(f"<p><b>{e(title)}</b></p>" + "".join(f"<p>{x}</p>" for x in items))

    if v.reasons:
        section(t["why"], [e(x) for x in v.reasons])
    if v.rows:
        section(t["ranks" if v.phase == "confirmed" else "values"],
                [f"<b>{e(r.head)}</b>" + "".join(f"<br>{e(x)}" for x in r.lines) for r in v.rows])
    if v.excluded:
        out.append(f"<p>{e(v.excluded)}</p>")
    if v.sites:
        section(t["sites"], [e(x) for x in v.sites])
    section(t["rule"], [e(x) for x in t["rules"]])
    section(t["sol"], [e(t["sol_text"])])
    return "".join(out)



def settled_notice(led: EndgameLedger, lang: str) -> tuple[str, str]:
    t = T[lang]
    if led.settlement.status == CONFIRMED:
        return t["confirmed"], t["notice_ok"].format(w=winner_text(led, lang))
    return t["hold"], t["notice_hold"]
