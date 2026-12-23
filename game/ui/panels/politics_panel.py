"""Panel 4: Politics, 4/7 IGs, Tax Policy, 3/5 Law Groups & 2-Axis Colony Independence."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import (
    AckJournalCommand,
    CustomsUnionActionCommand,
    ProposeBillCommand,
    ProposeCustomsUnionCommand,
    ProposeTreatyCommand,
    ReleaseRegionCommand,
    ResolveIndependenceCommand,
    RespondMovementCommand,
    SetTaxRateCommand,
    StartLawCommand,
    TreatyActionCommand,
    WithdrawBillCommand,
)
from game.politics.independence import crisis_scope
from game.core.state_diff import StateDiff
from game.diplomacy import customs_union as _cu
from game.diplomacy import treaties as _treaties
from game.politics import civil_transition as _civil
from game.politics import polity_foundation as _polity


def _measured_text(tv, p: int, q: int) -> str:
    """Export duty on last week's actually departed cargo between the player and one partner (never planned volumes)."""
    if not tv.measured:
        return "미측정 — 한 주가 지나 실제 출발 화물이 정산되면 표시합니다"
    code = tv.country_codes[q]
    parts = []
    for e, i, name in ((p, q, f"우리→{code}"), (q, p, f"{code}→우리")):
        ch, wv = tv.measured_duty.get((e, i), (0.0, 0.0))
        parts.append(f"{name}: 부과 {ch:,.2f}" + (f", 조약 면제 {wv:,.2f}" if wv > 0.0 else ""))
    return f"{tv.measured_week}주 정산 기준 — " + " / ".join(parts)


def _ideology_text(title: str, rec) -> str:
    """ETS-M44 ideology diplomacy: one preference record exactly as the AI reads it (inputs and reasons)."""
    if rec is None:
        return ""
    return f"<b>{title}</b><br>" + rec.text()


def _peace_text(row, pv) -> str:
    """ETS-M44 peace agreement: contracts, then per region legal sovereignty / de facto control / civil
    administration as three separate lines, then the agreement ledger (read-only)."""
    lines = [f"<b>평화협정 {row.treaty_id} 민간 이행</b> ({' ↔ '.join(row.party_codes)}, {row.status_ko})",
             f"배상 지급 {row.paid_total:,.1f} · 미지급 채무 {row.arrears_total:,.1f} · 복구 지원 {row.grant_total:,.1f}"]
    lines.extend(row.lines)
    for g in row.regions:
        lines.append(f"{g.region_name}: 법적 주권 {g.legal_sovereign} · 사실상 통제 {g.de_facto_control} · "
                     f"임시 민간 행정 {g.civil_admin}")
    # ETS-M44-INTEGRATION-REVIEW-FIX (B): the integer treaty id of each line, exact match (a text match put the
    # lines of agreement 10, 11, 100... under agreement 1). Display only: payments and the ledger are not touched.
    tail = [x for x, tid in zip(pv.ledger_tail, pv.ledger_tail_treaty) if tid == int(row.treaty_id)]
    lines.append("<b>최근 이행 장부</b><br>" + ("<br>".join(tail) or "없음"))
    return "<br>".join(lines)


MSG_JOURNAL_PENDING = "확인 요청함 — 다음 주 진행 때 반영됩니다"


def _wrap_label(text: str) -> QLabel:
    """A form label that wraps, so a long label never sets the tab's minimum width."""
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    return lbl


def _civil_agreement_lines(agreements, p: int) -> list[str]:
    """Agreements of country p: those in force, and those a block-1 save restored as already expired (their real
    expiry week and the old ledger entry, or that the old save has none; no new expiry record exists for them)."""
    out = []
    for g in agreements:
        if int(g["country"]) != p:
            continue
        if g["in_force"]:
            out.append(f"한시 합의 #{g['id']}(운동 #{g['movement_id']}): {'·'.join(g['categories'])} 동결, "
                       f"{g['until']}주 만료 — 운동이 쇠퇴·해소돼도 만료 주까지 유지")
        elif g.get("restored_expiry"):
            re_ = g["restored_expiry"]
            src = (f"구형 원장 #{re_['record_seq']} 만료 재검토 기록" if int(re_["record_seq"]) > 0
                   else "구형 저장에 만료 기록 없음, 합의의 만료 주")
            out.append(f"한시 합의 #{g['id']}(운동 #{g['movement_id']}): {re_['week']}주에 이미 만료 — 구형 저장에서 "
                       f"만료로 복원({src}), 새 만료 기록 없음")
    return out


def _civil_late_expiry_lines(late, p: int) -> list[str]:
    """ETS-M44 local integration, inactive warning candidate (only with ETS_M44_CIVIL_EXPIRY_AUDIT=1): a ledger
    expiry row the save's own records show was written after the agreement's expiry week. Shown, never changed."""
    out = []
    for x in late:
        if int(x["country"]) != p:
            continue
        rev = (f", 그 주의 만료 재검토 기록 원장 #{x['review_seq']}" if int(x["review_seq"]) >= 0 else "")
        out.append(f"⚠ 기록 불일치(경고 후보): 한시 합의 #{x['agreement_id']}(운동 #{x['movement_id']})는 합의 기록상 "
                   f"{x['until']}주 만료{rev}인데, 원장 #{x['ledger_seq']}에는 {x['ledger_week']}주 만료로 적혀 있음 — "
                   f"이런 기록을 남기는 알려진 경로는 구형 후보 ebf4da7의 판 1 전환뿐. 원장·저장 파일은 바꾸지 않음")
    return out


def _civil_ig_text(proj: dict | None, m: dict) -> str:
    """Interest groups by stance: for / against / no position are shown apart ('all against' is not 'no stance')."""
    if proj is None or not proj.get("rows"):
        names = ", ".join(f"{g.replace('ig_', '')} {w:.0%}" for g, w in m["participating_igs"])
        return "찬성 이해집단: " + (names or "없음")

    def part(rows) -> str:
        return ", ".join(f"{r['ig'].replace('ig_', '')} {r['w']:.0%}" for r in rows) or "없음"

    rows = proj["rows"]
    return ("이해집단 — 찬성: " + part([r for r in rows if r["s"] is not None and r["s"] > 0])
            + " / 반대: " + part([r for r in rows if r["s"] is not None and r["s"] < 0])
            + " / 입장 없음·찬반 상쇄: " + part([r for r in rows if r["s"] is None or r["s"] == 0]))


def _civil_friction_text(fr: dict | None) -> str:
    if not fr:
        return " (긴장도 미측정: 아직 4주 갱신 전)"
    src = "이념 거리" if fr["d_source"] == "ideology_distance" else "미정→미해결 비율"
    return f" (마찰 {fr['friction']:.3f}, d {fr['d']:.2f} {src})"


_UID_ROLE = 257  # Qt.UserRole + 1 on the colony table's first column: the region's permanent uid
_CRISIS_HINT_NONE = "협상 위기 중인 거점을 표에서 하나 고르세요"


class PoliticsPanel(QWidget):
    """Display 4/7 IGs, fiscal policy, 3/5 law categories, and M3 2-axis colony independence."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None
        # ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R2: the load generation announced last (None: no load yet) and whether the
        # loaded game's independence tab has still to be drawn once
        self._game_timeline: int | None = None
        self._unseen = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        tabs = QTabWidget()

        # Tab 0: IG & Laws
        pol_w = QWidget()
        pol_l = QVBoxLayout(pol_w)

        ig_box = QGroupBox("이해집단 (IG) 세력 비중 · 승인도")
        ig_l = QVBoxLayout(ig_box)
        self._ig_rows: list[tuple[QLabel, QProgressBar]] = []
        for _ in range(7):
            lbl = QLabel("-")
            bar = QProgressBar()
            bar.setRange(0, 100)
            ig_l.addWidget(lbl)
            ig_l.addWidget(bar)
            self._ig_rows.append((lbl, bar))
        self._rev_lbl = QLabel("혁명 위험도: 0%")
        ig_l.addWidget(self._rev_lbl)
        pol_l.addWidget(ig_box)

        tax_box = QGroupBox("세율 · 국가 건설 정책")
        tax_l = QHBoxLayout(tax_box)
        tax_l.addWidget(QLabel("세율 단계 (1~5):"))
        self._tax_spin = QSpinBox()
        self._tax_spin.setRange(1, 5)
        self._tax_spin.setValue(2)
        tax_l.addWidget(self._tax_spin)
        self._pause_chk = QCheckBox("건설 일시 중단")
        tax_l.addWidget(self._pause_chk)
        tax_btn = QPushButton("적용")
        tax_btn.clicked.connect(self._on_apply_tax)
        tax_l.addWidget(tax_btn)
        pol_l.addWidget(tax_box)

        # M4-2.1C (experimental, shown only when the isolated switch is on): bills of the 23 priority categories
        self._bill_box = QGroupBox("법안 발의 · 심의 · 승인 · 시행 (실험 2.1C)")
        bill_l = QVBoxLayout(self._bill_box)
        self._bill_info_lbl = QLabel("")
        self._bill_info_lbl.setWordWrap(True)
        bill_l.addWidget(self._bill_info_lbl)
        self._bill_combo = QComboBox()
        self._bill_combo.currentIndexChanged.connect(self._on_bill_selection)
        bill_l.addWidget(self._bill_combo)
        self._bill_reason_lbl = QLabel("")
        self._bill_reason_lbl.setWordWrap(True)
        bill_l.addWidget(self._bill_reason_lbl)
        bill_row = QHBoxLayout()
        self._bill_propose_btn = QPushButton("법안 발의")
        self._bill_propose_btn.setObjectName("PrimaryAction")
        self._bill_propose_btn.clicked.connect(self._on_propose_bill)
        self._bill_withdraw_btn = QPushButton("법안 철회")
        self._bill_withdraw_btn.clicked.connect(self._on_withdraw_bill)
        bill_row.addWidget(self._bill_propose_btn)
        bill_row.addWidget(self._bill_withdraw_btn)
        bill_l.addLayout(bill_row)
        self._bill_status_lbl = QLabel("")
        self._bill_status_lbl.setWordWrap(True)
        bill_l.addWidget(self._bill_status_lbl)
        self._bill_box.setVisible(False)
        self._bill_options: dict[str, object] = {}
        self._bill_active_id = -1
        pol_l.addWidget(self._bill_box)

        law_box = QGroupBox("핵심 법률 제정")
        law_l = QVBoxLayout(law_box)
        self._enacting_lbl = QLabel("제정 중인 법률: 없음")
        law_l.addWidget(self._enacting_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        law_inner = QWidget()
        self._law_inner_l = QVBoxLayout(law_inner)
        self._law_option_combo = QComboBox()
        self._law_summary_lbl = QLabel("")
        self._law_summary_lbl.setWordWrap(True)
        self._law_inner_l.addWidget(self._law_summary_lbl)
        scroll.setWidget(law_inner)
        law_l.addWidget(scroll)

        action_row = QHBoxLayout()
        action_row.addWidget(self._law_option_combo, 1)
        enact_btn = QPushButton("법률 제정 착수")
        enact_btn.setObjectName("PrimaryAction")
        enact_btn.clicked.connect(self._on_start_law)
        action_row.addWidget(enact_btn)
        law_l.addLayout(action_row)
        pol_l.addWidget(law_box, 1)
        tabs.addTab(pol_w, "이해집단 · 법률")

        # Tab 1 (M3): 2-Axis Independence (W x K) & Subject Release
        ind_w = QWidget()
        ind_l = QVBoxLayout(ind_w)
        ind_l.addWidget(QLabel("우주 식민지 독립 2축 (독립 의지 W × 독립 역량 K)"))
        self._colony_table = QTableWidget(0, 6)
        self._colony_table.setHorizontalHeaderLabels(["거점", "의지(W)", "역량(K)", "정체성(C)", "사분면 상태", "위기(26주)"])
        self._colony_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        # ETS-M5C-NEGOTIATION-SELECTION-GUARD-R1: a crisis answer goes to exactly one region the player really selected.
        # No fallback to the first or the "current" row: Ctrl-click deselection leaves a current row behind.
        self._colony_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self._crisis_key: tuple[int, int] | None = None  # (region_id, region_uid) of the row the player selected
        self._colony_table.itemSelectionChanged.connect(self._on_colony_selection)
        ind_l.addWidget(self._colony_table)

        crisis_box = QGroupBox("26주 독립 협상 위기 대응" + (
            " (자치·연방은 선택한 거점에만)" if crisis_scope() == "REGION" else ""))
        crisis_l = QGridLayout(crisis_box)  # two per row: four in one row were narrower than their words
        self._crisis_buttons: list[QPushButton] = []
        for i, (text, choice) in enumerate((
            ("자치권 확대", "GRANT_AUTONOMY"),
            ("행성 연방 협정", "FEDERAL_COMPACT"),
            ("평화 독립 승인", "PEACEFUL_INDEPENDENCE"),
            ("무력 진압", "CRACKDOWN"),
        )):
            b = QPushButton(text)
            b.clicked.connect(lambda _c, ch=choice: self._on_resolve_crisis(ch))
            b.setEnabled(False)
            self._crisis_buttons.append(b)
            crisis_l.addWidget(b, i // 2, i % 2)
        self._crisis_hint_lbl = QLabel(_CRISIS_HINT_NONE)
        self._crisis_hint_lbl.setWordWrap(True)
        crisis_l.addWidget(self._crisis_hint_lbl, 2, 0, 1, 2)
        ind_l.addWidget(crisis_box)

        rel_box = QGroupBox("자치 정부 해방 (Release Subject)")
        rel_l = QVBoxLayout(rel_box)
        r1 = QHBoxLayout()
        # ETS-M5C-INDEPENDENCE-COMMAND-SAFETY-R1: the list is always the shown game's own regions. Only the first list of a
        # new game starts on its first region; a chosen region that is gone (or belonged to the game before a load) leaves
        # nothing chosen, never a neighbour.
        self._rel_region_combo = QComboBox()
        self._rel_region_combo.setPlaceholderText("거점을 고르세요")
        self._rel_first_list = True
        self._rel_region_combo.currentIndexChanged.connect(self._on_release_choice)
        self._rel_type_combo = QComboBox()
        self._rel_type_combo.addItem("자치령 (DOMINION)", "DOMINION")
        self._rel_type_combo.addItem("괴뢰국 (PUPPET)", "PUPPET")
        self._rel_type_combo.addItem("기업 특허령 (CHARTER_CORP)", "CHARTER_CORP")
        self._rel_type_combo.addItem("완전 독립국 (INDEPENDENT)", "INDEPENDENT")
        r1.addWidget(QLabel("거점:"))
        r1.addWidget(self._rel_region_combo, 1)
        r1.addWidget(self._rel_type_combo)
        rel_l.addLayout(r1)

        r2 = QHBoxLayout()
        self._play_as_chk = QCheckBox("해방 후 신규 국가로 플레이 전환 (Play As)")
        rel_btn = QPushButton("해방 실행")
        rel_btn.setObjectName("PrimaryAction")
        rel_btn.clicked.connect(self._on_release_subject)
        rel_btn.setEnabled(False)
        self._rel_btn = rel_btn
        r2.addWidget(self._play_as_chk)
        r2.addStretch(1)
        r2.addWidget(rel_btn)
        rel_l.addLayout(r2)
        ind_l.addWidget(rel_box)
        for o in (self._colony_table, self._colony_table.viewport(), *self._crisis_buttons, self._rel_region_combo, rel_btn):
            o.installEventFilter(self)  # R2: input made on the replaced game's screen
        tabs.addTab(ind_w, "식민지 독립 2축 · 해방")

        # Tab 2 (ETS-M44-A, isolated test setting only): peacetime treaties in this same politics screen. Every
        # button is enabled by the code the engine applies the command with (game.diplomacy.treaties.action_block).
        self._tabs = tabs
        self._treaty_tab_index = tabs.addTab(self._build_treaty_tab(), "외교 · 조약 (시험)")
        tabs.setTabVisible(self._treaty_tab_index, False)
        # Tab 3 (ETS-M44-CIVIL-TRANSITION, isolated test setting only): the government's legal answers to its own
        # political movements. Every button is enabled by the code the engine applies the command with.
        self._civil_tab_index = tabs.addTab(self._build_civil_tab(), "정치운동 · 헌정 (시험)")
        tabs.setTabVisible(self._civil_tab_index, False)
        # Tab 4 (ETS-M5A-CIVIL-JOURNAL-R1, isolated 1957 test setting only): one civilian journal entry. Shown only when
        # the journal is on; the "확인" button is enabled by the rule the engine applies the command with.
        self._journal_tab_index = tabs.addTab(self._build_journal_tab(), "역사 저널 (시험)")
        tabs.setTabVisible(self._journal_tab_index, False)
        # ETS-M5C-POLITY-FOUNDATION-R1 (opt-in preview): read-only page, no commands. OFF: the tab does not exist.
        self._polity_tab = None
        if _polity.enabled():
            from game.ui.panels.polity_tab import PolityTab

            self._polity_tab = PolityTab()
            tabs.addTab(self._polity_tab, _polity.TAB_TITLE)

        root.addWidget(tabs)

    def _build_journal_tab(self) -> QWidget:
        outer = QScrollArea()
        outer.setWidgetResizable(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        self._journal_title_lbl = _wrap_label("")
        self._journal_status_lbl = _wrap_label("")
        self._journal_status_lbl.setObjectName("JournalStatus")
        self._journal_when_lbl = _wrap_label("")
        self._journal_cond_lbl = _wrap_label("")
        self._journal_ref_lbl = _wrap_label("")
        self._journal_effect_lbl = _wrap_label("")
        for lbl in (self._journal_title_lbl, self._journal_status_lbl, self._journal_when_lbl, self._journal_cond_lbl,
                    self._journal_ref_lbl, self._journal_effect_lbl):
            lay.addWidget(lbl)
        self._journal_pending: tuple[int, int] | None = None  # R2: (timeline, week) of a click still waiting
        self._journal_ack_btn = QPushButton("확인")
        self._journal_ack_btn.setObjectName("JournalAck")
        self._journal_ack_btn.clicked.connect(self._on_journal_ack)
        lay.addWidget(self._journal_ack_btn)
        self._journal_ack_lbl = _wrap_label("")
        lay.addWidget(self._journal_ack_lbl)
        lay.addStretch(1)
        outer.setWidget(w)
        return outer

    def _build_civil_tab(self) -> QWidget:
        # Same layout rules as the treaty tab: wrapped labels, one button per row, a two-column checkbox grid and the
        # whole tab scrolls, so the tab never sets the panel's minimum width.
        outer = QScrollArea()
        outer.setWidgetResizable(True)
        w = QWidget()
        lay = QVBoxLayout(w)
        info = _wrap_label(
            "<b>비폭력 문민 헌정 경로(시험)</b>: 조직된 요구 → 여러 조건이 쌓인 교착 → 정부의 합법적 대응"
            "(현행 유지 · 한시 합의 · 합법 개헌) → 권한 · 예산 · 정족수 검증 → 시행 또는 거부와 이유 → 기록. "
            "규칙 수치는 정본에 없어 시험값(TODO(balance))입니다. 실제 1836 이념 분포는 자료가 없어(미측정) "
            "운동은 합성 시험 프로필에서만 생깁니다.")
        lay.addWidget(info)
        self._civil_measure_lbl = _wrap_label("")
        lay.addWidget(self._civil_measure_lbl)
        box = QGroupBox("우리 나라의 정치운동")
        bl = QVBoxLayout(box)
        self._civil_combo = QComboBox()
        self._civil_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._civil_combo.setMinimumContentsLength(8)
        self._civil_combo.currentIndexChanged.connect(self._on_civil_selection)
        bl.addWidget(self._civil_combo)
        self._civil_detail_lbl = _wrap_label("")
        bl.addWidget(self._civil_detail_lbl)
        bl.addWidget(_wrap_label("개헌안에 넣을 미해결 요구 조항:"))
        self._civil_clause_grid = QGridLayout()
        bl.addLayout(self._civil_clause_grid)
        self._civil_clause_chks: list[QCheckBox] = []
        btns = QVBoxLayout()  # one button per row: two side by side overflow the 420 px panel at 18 px text
        self._civil_btns: dict[str, QPushButton] = {}
        for resp in _civil.RESPONSES:
            b = QPushButton(_civil.RESPONSE_KO[resp])
            b.clicked.connect(lambda _c, r=resp: self._on_civil_respond(r))
            btns.addWidget(b)
            self._civil_btns[resp] = b
        self._civil_btns[_civil.AMEND].setObjectName("PrimaryAction")
        bl.addLayout(btns)
        self._civil_reason_lbl = _wrap_label("")
        bl.addWidget(self._civil_reason_lbl)
        lay.addWidget(box)
        hist = QGroupBox("개헌안 · 기록")
        hl = QVBoxLayout(hist)
        self._civil_amend_lbl = _wrap_label("")
        hl.addWidget(self._civil_amend_lbl)
        self._civil_ledger_lbl = _wrap_label("")
        hl.addWidget(self._civil_ledger_lbl)
        lay.addWidget(hist)
        lay.addStretch(1)
        outer.setWidget(w)
        self._civil_scroll = outer
        self._civil_view = None
        self._civil_player = -1
        self._civil_pick_mem: dict[int, set] = {}  # the player's clause choice survives the weekly refresh
        return outer

    def _build_treaty_tab(self) -> QWidget:
        # The panel host is 420 px wide: every label, value and button gets its own row (labels above their fields)
        # and the whole tab scrolls, so nothing is squeezed below its own size at any width, height or DPI.
        w = QWidget()
        lay = QVBoxLayout(w)
        info = QLabel(
            f"<b>{_treaties.TYPE_NAMES[_treaties.TREATY_TYPE_TRADE]}</b> · "
            f"{_treaties.CLAUSE_NAMES[_treaties.CLAUSE_EXPORT_DUTY_WAIVER]}: "
            f"{_treaties.CLAUSE_SUMMARY[_treaties.CLAUSE_EXPORT_DUTY_WAIVER]}.<br>"
            "순서: 제안(우리 서명) → 상대 서명 → 양국 비준 → 예약한 주에 발효 → 이행 → 만료 또는 종료 통보 "
            f"({_treaties.TERMINATION_NOTICE_WEEKS}주 뒤 종료). 시험 설정에서만 보이는 격리 기능입니다.")
        info.setWordWrap(True)
        lay.addWidget(info)

        prop_box = QGroupBox("조약 제안")
        pl = QFormLayout(prop_box)
        pl.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        pl.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        keep = QSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)  # never narrower than its text
        self._treaty_partner_combo = QComboBox()
        self._treaty_partner_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._treaty_partner_combo.setSizePolicy(keep)
        self._treaty_partner_combo.currentIndexChanged.connect(self._on_treaty_partner)
        pl.addRow("상대국:", self._treaty_partner_combo)
        self._treaty_partner_info_lbl = QLabel("")
        self._treaty_partner_info_lbl.setWordWrap(True)
        pl.addRow("지난주 실제 출발 화물의 수출세:", self._treaty_partner_info_lbl)
        # ETS-M44 ideology diplomacy (only with the political experiment): the evaluation the partner's AI would make
        self._treaty_partner_ideo_lbl = QLabel("")
        self._treaty_partner_ideo_lbl.setWordWrap(True)
        self._treaty_partner_ideo_lbl.setVisible(False)
        pl.addRow(self._treaty_partner_ideo_lbl)
        self._treaty_delay_spin = QSpinBox()
        self._treaty_delay_spin.setRange(_treaties.ENTRY_DELAY_MIN, _treaties.ENTRY_DELAY_MAX)
        self._treaty_delay_spin.setValue(_treaties.ENTRY_DELAY_DEFAULT)
        self._treaty_delay_spin.setSuffix(" 주")
        self._treaty_delay_spin.setSizePolicy(keep)
        pl.addRow(f"비준 뒤 발효까지 ({_treaties.ENTRY_DELAY_MIN}~{_treaties.ENTRY_DELAY_MAX}주):",
                  self._treaty_delay_spin)
        self._treaty_duration_spin = QSpinBox()
        self._treaty_duration_spin.setRange(_treaties.DURATION_MIN, _treaties.DURATION_MAX)
        self._treaty_duration_spin.setValue(_treaties.DURATION_DEFAULT)
        self._treaty_duration_spin.setSuffix(" 주")
        self._treaty_duration_spin.setSizePolicy(keep)
        pl.addRow(f"기간 ({_treaties.DURATION_MIN}~{_treaties.DURATION_MAX}주):", self._treaty_duration_spin)
        self._treaty_propose_btn = QPushButton("조약 제안")
        self._treaty_propose_btn.setObjectName("PrimaryAction")
        self._treaty_propose_btn.setSizePolicy(keep)
        self._treaty_propose_btn.clicked.connect(self._on_propose_treaty)
        pl.addRow(self._treaty_propose_btn)
        lay.addWidget(prop_box)
        self._treaty_propose_lbl = QLabel("")
        self._treaty_propose_lbl.setWordWrap(True)
        lay.addWidget(self._treaty_propose_lbl)

        self._treaty_table = QTableWidget(0, 7)
        self._treaty_table.setHorizontalHeaderLabels(
            ["번호", "유형 · 조항", "당사국", "상태", "서명 / 비준", "발효 ~ 종료(주)", "이행: 면제된 수출세"])
        self._treaty_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._treaty_table.itemSelectionChanged.connect(self._on_treaty_selection)
        self._treaty_table.setMinimumHeight(160)
        lay.addWidget(self._treaty_table, 1)

        act_row = QGridLayout()  # three per row: each button keeps its own width
        self._treaty_buttons: dict[str, QPushButton] = {}
        for k, (action, text) in enumerate((("sign", "서명"), ("decline", "거절"), ("ratify", "비준"),
                                            ("withdraw", "철회"), ("terminate", "종료 통보"))):
            b = QPushButton(text)
            b.setEnabled(False)
            b.setSizePolicy(keep)
            b.clicked.connect(lambda _c, a=action: self._on_treaty_action(a))
            act_row.addWidget(b, k // 3, k % 3)
            self._treaty_buttons[action] = b
        lay.addLayout(act_row)
        self._treaty_reason_lbl = QLabel("")
        self._treaty_reason_lbl.setWordWrap(True)
        lay.addWidget(self._treaty_reason_lbl)
        self._treaty_ideo_lbl = QLabel("")
        self._treaty_ideo_lbl.setWordWrap(True)
        self._treaty_ideo_lbl.setVisible(False)
        lay.addWidget(self._treaty_ideo_lbl)
        self._treaty_ideo_info_lbl = QLabel("")
        self._treaty_ideo_info_lbl.setWordWrap(True)
        self._treaty_ideo_info_lbl.setVisible(False)
        lay.addWidget(self._treaty_ideo_info_lbl)
        # ETS-M44 peace agreement (civil implementation), read-only: contracts and the three separate region layers
        self._peace_lbl = QLabel("")
        self._peace_lbl.setWordWrap(True)
        self._peace_lbl.setVisible(False)
        lay.addWidget(self._peace_lbl)
        self._treaty_ledger_lbl = QLabel("")
        self._treaty_ledger_lbl.setWordWrap(True)
        lay.addWidget(self._treaty_ledger_lbl)
        self._cu_box = self._build_customs_box(keep)
        lay.addWidget(self._cu_box)
        self._treaty_view = None
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(w)
        self._treaty_scroll = scroll
        return scroll

    def _build_customs_box(self, keep: QSizePolicy) -> QGroupBox:
        """ETS-M44 multilateral customs union: same treaty tab, a trade-agreement type (no separate window)."""
        box = QGroupBox(_cu.TYPE_NAME)
        v = QVBoxLayout(box)
        info = QLabel(
            "여러 나라가 함께 맺는 통상 협정입니다. 발효된 회원의 적용 영토 시장에서만: 회원 사이 수출세 없음, "
            "역내 유통 물량(회원 영토 생산분)은 수입세 없음, 그 밖의 수입은 회원 자기 교역법 대신 공동 대외관세. "
            "화물마다 역내 유통분과 미통관 외부분을 따로 기록하고, 외부분은 실제로 팔리는(통관되는) 곳에서 "
            "한 번만 공동 대외관세를 냅니다(보세 경유·재수출 포함). 전략 물자(지역 비축)는 화물별 기록을 보존할 "
            "수 없어 기존 규칙 그대로입니다. 회원 시장·국고는 합치지 않으며 공동 세수 배분은 후속 설계입니다. "
            f"공동 대외관세는 <b>{_cu.CET_SYNTHETIC_LABEL}</b>입니다.")
        info.setWordWrap(True)
        v.addWidget(info)
        prop = QGroupBox("관세동맹 제안")
        form = QFormLayout(prop)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        inv = QWidget()
        self._cu_invitee_grid = QGridLayout(inv)
        self._cu_invitee_grid.setContentsMargins(0, 0, 0, 0)
        self._cu_invitees: dict[int, QCheckBox] = {}
        form.addRow(_wrap_label("초청국 (제안하면 우리 서명 포함):"), inv)
        self._cu_cet_spin = QDoubleSpinBox()
        self._cu_cet_spin.setRange(_cu.CET_MIN * 100.0, _cu.CET_MAX * 100.0)
        self._cu_cet_spin.setDecimals(1)
        self._cu_cet_spin.setSingleStep(0.5)
        self._cu_cet_spin.setValue(_cu.CET_DEFAULT * 100.0)
        self._cu_cet_spin.setSuffix(" %")
        self._cu_cet_spin.setSizePolicy(keep)
        form.addRow(_wrap_label(f"공동 대외관세 (종가 · {_cu.CET_SYNTHETIC_LABEL}):"), self._cu_cet_spin)
        self._cu_delay_spin = QSpinBox()
        self._cu_delay_spin.setRange(_cu.ENTRY_DELAY_MIN, _cu.ENTRY_DELAY_MAX)
        self._cu_delay_spin.setValue(_cu.ENTRY_DELAY_DEFAULT)
        self._cu_delay_spin.setSuffix(" 주")
        self._cu_delay_spin.setSizePolicy(keep)
        form.addRow(_wrap_label(f"두 나라 비준 뒤 발효까지 ({_cu.ENTRY_DELAY_MIN}~{_cu.ENTRY_DELAY_MAX}주):"),
                    self._cu_delay_spin)
        self._cu_duration_spin = QSpinBox()
        self._cu_duration_spin.setRange(_cu.DURATION_MIN, _cu.DURATION_MAX)
        self._cu_duration_spin.setValue(_cu.DURATION_DEFAULT)
        self._cu_duration_spin.setSuffix(" 주")
        self._cu_duration_spin.setSizePolicy(keep)
        form.addRow(_wrap_label(f"기간 ({_cu.DURATION_MIN}~{_cu.DURATION_MAX}주):"), self._cu_duration_spin)
        self._cu_propose_btn = QPushButton("관세동맹 제안")
        self._cu_propose_btn.setObjectName("PrimaryAction")
        self._cu_propose_btn.setSizePolicy(keep)
        self._cu_propose_btn.setEnabled(False)
        self._cu_propose_btn.clicked.connect(self._on_propose_customs)
        form.addRow(self._cu_propose_btn)
        v.addWidget(prop)
        self._cu_propose_lbl = QLabel("")
        self._cu_propose_lbl.setWordWrap(True)
        v.addWidget(self._cu_propose_lbl)
        self._cu_table = QTableWidget(0, 6)
        self._cu_table.setHorizontalHeaderLabels(
            ["번호", "회원(상태)", "동맹 상태", "공동 대외관세", "발효 ~ 종료(주)", "이행 누계"])
        self._cu_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._cu_table.itemSelectionChanged.connect(self._on_customs_selection)
        self._cu_table.setMinimumHeight(120)
        v.addWidget(self._cu_table)
        self._cu_detail_lbl = QLabel("")
        self._cu_detail_lbl.setWordWrap(True)
        v.addWidget(self._cu_detail_lbl)
        grid = QGridLayout()
        self._cu_buttons: dict[str, QPushButton] = {}
        for k, (action, text) in enumerate((("cu_sign", "서명"), ("cu_decline", "거절"), ("cu_ratify", "비준"),
                                            ("cu_withdraw", "발효 전 철회"), ("cu_leave", "탈퇴 통보"))):
            b = QPushButton(text)
            b.setEnabled(False)
            b.setSizePolicy(keep)
            b.clicked.connect(lambda _c, a=action: self._on_customs_action(a))
            grid.addWidget(b, k // 2, k % 2)  # two columns: the tab must not get wider for this box
            self._cu_buttons[action] = b
        v.addLayout(grid)
        self._cu_reason_lbl = QLabel("")
        self._cu_reason_lbl.setWordWrap(True)
        v.addWidget(self._cu_reason_lbl)
        self._cu_ledger_lbl = QLabel("")
        self._cu_ledger_lbl.setWordWrap(True)
        v.addWidget(self._cu_ledger_lbl)
        hist = QGroupBox("1836 역사 기록")
        hl = QVBoxLayout(hist)
        self._cu_history_lbl = QLabel("")
        self._cu_history_lbl.setWordWrap(True)
        hl.addWidget(self._cu_history_lbl)
        v.addWidget(hist)
        self._cu_view = None
        return box

    def expect_load_generation(self, timeline: int) -> None:
        """R2: another save replaced the game. Its first screen comes a moment later; until then the independence tab holds
        no region of the old game (no row, id, choice or button), and a screen of any other game is refused."""
        self._game_timeline = int(timeline)
        self._unseen = True
        self._rel_first_list = False
        self._update_release_list(())
        self._colony_table.setRowCount(0)
        self._on_colony_selection()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 - Qt API
        """R2: a click or key made before the loaded game's rows were drawn was meant for the old game's screen, also when
        it was still queued as the new rows arrived (Qt handles waiting input before it paints)."""
        if self._unseen:
            kind = event.type()
            if kind == QEvent.Type.Paint:
                if obj is self._colony_table.viewport() and self._shows_the_running_game():
                    self._unseen = False
            elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick, QEvent.Type.KeyPress,
                          QEvent.Type.Wheel):
                return True
        return super().eventFilter(obj, event)

    def _shows_the_running_game(self) -> bool:
        return self._diff is not None and self._game_timeline in (None, int(self._diff.timeline))

    def update_state(self, diff: StateDiff) -> None:
        if self._game_timeline is not None and int(diff.timeline) != self._game_timeline:
            return  # R2: a screen of a game that a load has since replaced
        self._diff = diff
        if self._polity_tab is not None:
            self._polity_tab.update_view(diff.polity)

        n_ig = len(diff.politics.igs)
        for idx in range(7):
            lbl, bar = self._ig_rows[idx]
            visible = idx < n_ig
            lbl.setVisible(visible)
            bar.setVisible(visible)
            if visible:
                ig = diff.politics.igs[idx]
                gov = "여당" if ig.in_government else "야당"
                lbl.setText(f"[{gov}] {ig.name}  |  정치력 {ig.clout*100:.1f}%  |  승인도 {ig.approval:+.1f}")
                bar.setValue(int(min(100.0, ig.clout * 100.0)))

        self._rev_lbl.setText(f"혁명 위험도: {diff.politics.revolution_risk*100:.1f}%")

        if not self._tax_spin.hasFocus():
            self._tax_spin.setValue(diff.player.tax_level)
        if not self._pause_chk.hasFocus():
            self._pause_chk.setChecked(diff.player.construction_paused)

        if diff.player.enacting_law_id >= 0:
            self._enacting_lbl.setText(
                f"진행 중: <b>{diff.player.enacting_law_name}</b> ({diff.player.law_progress:.0f}%)"
            )
        else:
            self._enacting_lbl.setText("진행 중인 법률 제정 없음")

        lines: list[str] = []
        current_selected = self._law_option_combo.currentData()
        self._law_option_combo.blockSignals(True)
        self._law_option_combo.clear()
        for grp in diff.politics.law_groups:
            lines.append(f"<b>[{grp.name}]</b> 현재: {grp.enacted_name}")
            for opt in grp.options:
                mark = "★ " if opt.is_enacted else "   "
                speed = "시행 중" if opt.is_enacted else f"제정 속도 주당 +{opt.weekly_step:.0f}%p"
                lines.append(f"{mark}{opt.name} ({speed}) — {opt.effect_summary}")
                if not opt.is_enacted:
                    self._law_option_combo.addItem(
                        f"[{grp.name}] {opt.name} (주당 +{opt.weekly_step:.0f}%p)",
                        opt.option_id,
                    )
        if current_selected:
            for i in range(self._law_option_combo.count()):
                if self._law_option_combo.itemData(i) == current_selected:
                    self._law_option_combo.setCurrentIndex(i)
                    break
        self._law_option_combo.blockSignals(False)
        self._law_summary_lbl.setText("<br>".join(lines))

        self._update_bills(diff)
        self._update_treaties(diff)
        self._update_civil(diff)
        self._update_journal(diff)

        # Colony 2-Axis Independence Table. The selection is dropped and put back only on the row of the same region
        # (id and uid): rows can move or be replaced, and a kept row index could point at another region.
        cols = diff.politics.colonies
        keep = self._crisis_key
        self._colony_table.setRowCount(len(cols))
        for row, col_ent in enumerate(cols):
            it0 = QTableWidgetItem(col_ent.region_name)
            it0.setData(256, col_ent.region_id)
            it0.setData(_UID_ROLE, int(getattr(col_ent, "region_uid", 0)))
            self._colony_table.setItem(row, 0, it0)
            self._colony_table.setItem(row, 1, QTableWidgetItem(f"{col_ent.will_w:.0f} (A={col_ent.autonomy_a:.0f})"))
            self._colony_table.setItem(row, 2, QTableWidgetItem(f"{col_ent.capability_k:.0f} (S={col_ent.self_suff_s:.0f})"))
            self._colony_table.setItem(row, 3, QTableWidgetItem(f"{col_ent.identity_c:.1f}"))
            self._colony_table.setItem(row, 4, QTableWidgetItem(col_ent.quadrant_name))
            cr_txt = f"{col_ent.crisis_weeks}/26주" + (" [협상!]" if col_ent.has_active_crisis else "")
            self._colony_table.setItem(row, 5, QTableWidgetItem(cr_txt))
        again = next((i for i, c in enumerate(cols)
                      if keep is not None and (c.region_id, int(getattr(c, "region_uid", 0))) == keep), None)
        self._colony_table.clearSelection()  # again: Qt selects a neighbour row itself when the current row goes away
        if again is not None:
            self._colony_table.selectRow(again)
        self._on_colony_selection()

        self._update_release_list(diff.politics.releasable_regions)

    def _on_apply_tax(self) -> None:
        if self._diff is None:
            return
        self.command_emitted.emit(
            SetTaxRateCommand(
                country_id=self._diff.tick.player_country_id,
                new_tax_level=int(self._tax_spin.value()),
                pause_construction=bool(self._pause_chk.isChecked()),
            )
        )

    def _on_start_law(self) -> None:
        if self._diff is None or self._law_option_combo.count() == 0:
            return
        law_id = str(self._law_option_combo.currentData())
        self.command_emitted.emit(
            StartLawCommand(
                country_id=self._diff.tick.player_country_id,
                law_id=law_id,
            )
        )

    # ------------------------------------------------------------------ M4-2.1C bills
    def _update_bills(self, diff: StateDiff) -> None:
        bs = getattr(diff.politics, "bills", None)
        self._bill_box.setVisible(bs is not None)
        if bs is None:
            return
        src = "승인 2E 정본" if bs.pref_source == "2E" else f"A군 r6만({bs.pref_missing})"
        gate = "통과" if not bs.gate_010 else "미통과: " + "; ".join(bs.gate_010)
        self._bill_info_lbl.setText(f"승인 구조: {bs.body}<br>선호 원천: {src}<br>010 관문: {gate}")
        self._bill_options = {o.law_id: o for o in bs.options}
        keep = self._bill_combo.currentData()
        self._bill_combo.blockSignals(True)
        self._bill_combo.clear()
        for o in bs.options:
            if o.is_current:
                continue
            mark = "" if o.code == "OK" else " [불가]"
            demand = (f" 이해집단 지지 {o.yes*100:.0f}%·반대 {o.no*100:.0f}% → {o.outcome}" if o.outcome else "")
            self._bill_combo.addItem(f"[{o.category} {o.category_name}] {o.name}{mark}{demand}", o.law_id)
        if keep:
            i = self._bill_combo.findData(keep)
            if i >= 0:
                self._bill_combo.setCurrentIndex(i)
        self._bill_combo.blockSignals(False)
        self._bill_active_id = int(bs.active_bill_id)
        self._bill_withdraw_btn.setEnabled(self._bill_active_id >= 0)
        self._bill_status_lbl.setText("<br>".join([bs.active_text, *bs.history]))
        self._on_bill_selection()

    def _on_bill_selection(self, *_a) -> None:
        o = self._bill_options.get(self._bill_combo.currentData())
        if o is None:
            self._bill_reason_lbl.setText("")
            self._bill_propose_btn.setEnabled(False)
            return
        self._bill_reason_lbl.setText(f"{o.code}: {o.reason}")
        self._bill_propose_btn.setEnabled(o.code == "OK")

    def _on_propose_bill(self) -> None:
        if self._diff is None or self._bill_combo.count() == 0:
            return
        self.command_emitted.emit(ProposeBillCommand(country_id=self._diff.tick.player_country_id,
                                                     law_id=str(self._bill_combo.currentData())))

    def _on_withdraw_bill(self) -> None:
        if self._diff is None or self._bill_active_id < 0:
            return
        self.command_emitted.emit(WithdrawBillCommand(country_id=self._diff.tick.player_country_id,
                                                      bill_id=self._bill_active_id))

    # ------------------------------------------------------------------ ETS-M5A-CIVIL-JOURNAL-R1
    def _update_journal(self, diff: StateDiff) -> None:
        jv = getattr(diff, "journal", None)
        self._tabs.setTabVisible(self._journal_tab_index, jv is not None)
        self._journal_view = jv
        if jv is None:
            self._journal_pending = None
            return
        from game.history.civil_journal import OK, REASON_KO

        # R2: a click waits for the engine; it is forgotten when the timeline changed (a save was loaded: the worker
        # drops such a click), when the entry can no longer be confirmed (done) or two weeks later (handled)
        pend = getattr(self, "_journal_pending", None)
        if pend is not None and (jv.timeline != pend[0] or jv.ack_code != OK or int(diff.tick.week) > pend[1] + 1):
            pend = self._journal_pending = None

        status = {"PENDING": "미발생", "OCCURRED": "발생", "MET_AT_START": "시작 시 이미 충족",
                  "NOT_TRACKED": "기록 대상 아님"}.get(jv.status, jv.status)
        self._journal_title_lbl.setText(f"<b>{jv.title}</b> — {jv.country_code} · 연구 '{jv.tech_name}'")
        self._journal_status_lbl.setText(f"상태: {status} — {jv.cause_text}")
        self._journal_when_lbl.setText(f"발생 시점(시뮬레이션): {jv.occurred_label}" if jv.occurred_week >= 0
                                       else "발생 시점(시뮬레이션): 아직 없음")
        self._journal_cond_lbl.setText(jv.condition_text)
        self._journal_ref_lbl.setText(jv.reference_text)
        self._journal_effect_lbl.setText(jv.effect_text)
        ok = jv.ack_code == OK and pend is None
        self._journal_ack_btn.setEnabled(ok)
        if pend is not None:
            self._journal_ack_btn.setToolTip(MSG_JOURNAL_PENDING)
            self._journal_ack_lbl.setText(MSG_JOURNAL_PENDING)
            return
        why = "" if ok else REASON_KO.get(jv.ack_code, jv.ack_code)
        self._journal_ack_btn.setToolTip(why)
        self._journal_ack_lbl.setText("" if ok else f"확인 불가: {why}")

    def _on_journal_ack(self) -> None:
        jv = getattr(self, "_journal_view", None)
        if self._diff is None or jv is None or not self._journal_ack_btn.isEnabled():
            return
        from game.history.civil_journal import ENTRY_ID

        # one request per opened entry and timeline: the button stays off while it waits (R2: also across the diffs of
        # a running game), and the click carries the timeline it was made on
        self._journal_pending = (int(jv.timeline), int(self._diff.tick.week))
        self._journal_ack_btn.setEnabled(False)
        self._journal_ack_btn.setToolTip(MSG_JOURNAL_PENDING)
        self._journal_ack_lbl.setText(MSG_JOURNAL_PENDING)
        self.command_emitted.emit(AckJournalCommand(country_id=self._diff.tick.player_country_id, entry_id=ENTRY_ID,
                                                    timeline=int(jv.timeline)))

    # ------------------------------------------------------------------ ETS-M44-CIVIL-TRANSITION
    def _update_civil(self, diff: StateDiff) -> None:
        cv = getattr(diff.politics, "civil", None)
        self._tabs.setTabVisible(self._civil_tab_index, cv is not None)
        self._civil_view = cv
        if cv is None:
            return
        p = int(diff.tick.player_country_id)
        self._civil_player = p
        self._civil_measure_lbl.setText(
            f"측정 상태: {cv.measure[p] if 0 <= p < len(cv.measure) else '-'}<br>"
            f"현행 헌정의 개헌 승인 규칙: {cv.rule[p] if 0 <= p < len(cv.rule) else '-'}")
        keep = self._civil_combo.currentData()
        self._civil_combo.blockSignals(True)
        self._civil_combo.clear()
        for m in cv.movements:
            if int(m["country"]) == p:
                self._civil_combo.addItem(
                    f"#{m['id']} {m['ideology'].split('.')[-1]} — {_civil.STATUS_KO[m['status']]}", int(m["id"]))
        if keep is not None:
            i = self._civil_combo.findData(keep)
            if i >= 0:
                self._civil_combo.setCurrentIndex(i)
        self._civil_combo.blockSignals(False)
        amend = [a for a in cv.amendments if int(a["country"]) == p]
        self._civil_amend_lbl.setText("<br>".join(
            _civil_agreement_lines(cv.agreements, p)
            + _civil_late_expiry_lines(getattr(cv, "late_expiry", ()), p)
            + [f"개헌안 #{a['id']} ({', '.join(cl['law_id'].split('.')[-1] for cl in a['clauses'])}): "
               f"{_civil.STAGE_KO[a['stage']]}" + (f" — {a['result']}" if a.get("result") else "")
               + (f" — 의결: {_civil.vote_text(a['vote'])}" if a.get("vote") and a["stage"] in (
                   _civil.APPROVED, _civil.IMPLEMENTED) else "")
               + (f" — 판정 멈춤: {a['paused']}" if a.get("paused") else "") for a in amend[-5:]])
            or "개헌안 없음")
        mids = {int(m["id"]) for m in cv.movements if int(m["country"]) == p}
        self._civil_ledger_lbl.setText("<br>".join(
            f"{e['week']}주 #{e['movement_id']}" + (f"/개헌 {e['amendment_id']}" if e["amendment_id"] else "")
            + f" {e['event']}" for e in [x for x in cv.ledger_tail if int(x["movement_id"]) in mids][-12:])
            or "기록 없음")
        self._on_civil_selection()

    def _selected_movement(self) -> dict | None:
        cv = self._civil_view
        mid = self._civil_combo.currentData()
        if cv is None or mid is None:
            return None
        return next((m for m in cv.movements if int(m["id"]) == int(mid)), None)

    def _civil_picked(self) -> tuple[str, ...]:
        return tuple(str(ch.property("cat")) for ch in self._civil_clause_chks if ch.isChecked())

    def _on_civil_selection(self, *_a) -> None:
        cv, m = self._civil_view, self._selected_movement()
        for ch in self._civil_clause_chks:
            self._civil_clause_grid.removeWidget(ch)
            ch.deleteLater()
        self._civil_clause_chks = []
        if cv is None or m is None:
            self._civil_detail_lbl.setText("이 나라에 기록된 정치운동이 없습니다")
            for b in self._civil_btns.values():
                b.setEnabled(False)
            self._civil_reason_lbl.setText("")
            return
        meas = m["measure"]
        fr = m.get("friction") or {}
        cond = m.get("conditions") or {}
        proj = cv.projected.get(int(m["id"]))
        lines = [
            f"상태: <b>{_civil.STATUS_KO[m['status']]}</b> (형성 {m['formed_week']}주"
            + (f", 조직 {m['organized_week']}주" if m["organized_week"] >= 0 else f", 조직화 {m['organization']:.0%}")
            + ")",
            f"지지자(실제 인구): {meas['supporters']:,}명 ({meas['supporter_share']:.1%}), 조직된 지지자 "
            f"{meas['organized']:,}명 ({meas['organized_share']:.1%}), 지역 {meas['regions_with_supporters']}곳",
            _civil_ig_text(proj, m),
            f"조직 자금·자원: 미구현(0) · 급진도(실측 인구 평균) {meas['radicalism']:.2f}",
            "요구: " + ", ".join(cl["law_id"].split(".")[-1] for cl in m["package"]),
            "미해결: " + (", ".join(m["unresolved"]) or "없음"),
            (f"긴장도 {m['tension']:.3f} / 기준 {cond.get('threshold', 0.75):.2f}, 연속 협상 실패 {m['failures']}/"
             f"{cond.get('failures_needed', 3)}" + _civil_friction_text(fr)),
        ]
        if m["status"] in (_civil.ORGANIZED, _civil.DEADLOCK):
            lines.append(f"응답 기한: {m['deadline_week']}주" if m["awaiting"] else "이번 차례 응답함(다음 차례 대기)")
        if m["status"] == _civil.AGREEMENT:
            lines.append(f"한시 합의 만료 재심: {m['agreement_until']}주")
        if proj is not None:
            lines.append(f"현재 대리 의결 예상(미해결 전 조항): {proj['text']} → "
                         f"{_civil.STAGE_KO.get(proj['outcome'], proj['outcome'])}")
        self._civil_detail_lbl.setText("<br>".join(lines))
        mem = self._civil_pick_mem.get(int(m["id"]))
        for k, cat in enumerate(m["unresolved"]):
            ch = QCheckBox(cat)
            ch.setProperty("cat", cat)
            ch.setChecked(mem is None or cat in mem)
            ch.toggled.connect(self._on_civil_clauses)
            self._civil_clause_grid.addWidget(ch, k // 2, k % 2)
            self._civil_clause_chks.append(ch)
        self._on_civil_clauses()

    def _on_civil_clauses(self, *_a) -> None:
        cv, m = self._civil_view, self._selected_movement()
        if cv is None or m is None:
            return
        mid = int(m["id"])
        if self._civil_clause_chks:
            self._civil_pick_mem[mid] = set(self._civil_picked())
        why: list[str] = []
        for resp, b in self._civil_btns.items():
            if resp == _civil.AMEND:
                pick = self._civil_picked()
                code = cv.subset_codes.get((mid, pick), "BAD_CLAUSES") if pick else "BAD_CLAUSES"
                if cv.codes.get((mid, resp)) == "NOT_AWAITING":
                    code = "NOT_AWAITING"
            else:
                code = cv.codes.get((mid, resp), "NO_SUCH_MOVEMENT")
            b.setEnabled(code == _civil.OK)
            if code != _civil.OK:
                why.append(f"{b.text()}: {_civil.REASON_KO.get(code, code)}")
        costs = ", ".join(f"{_civil.RESPONSE_KO[r]} {cv.costs[r]:,.0f}" for r in _civil.RESPONSES)
        self._civil_reason_lbl.setText(("<br>".join(why) + "<br>" if why else "") + f"행정 비용: {costs}")

    def _on_civil_respond(self, resp: str) -> None:
        m = self._selected_movement()
        if m is None or self._civil_player < 0:
            return
        cats = self._civil_picked() if resp == _civil.AMEND else ()
        self.command_emitted.emit(RespondMovementCommand(country_id=self._civil_player, movement_id=int(m["id"]),
                                                         response=resp, categories=tuple(cats)))

    # ------------------------------------------------------------------ ETS-M44-A treaties
    def _update_treaties(self, diff: StateDiff) -> None:
        tv = getattr(diff.politics, "treaties", None)
        self._tabs.setTabVisible(self._treaty_tab_index, tv is not None)
        self._treaty_view = tv
        if tv is None:
            return
        p = int(diff.tick.player_country_id)
        keep = self._treaty_partner_combo.currentData()
        self._treaty_partner_combo.blockSignals(True)
        self._treaty_partner_combo.clear()
        for q, code in enumerate(tv.country_codes):
            if q != p:
                self._treaty_partner_combo.addItem(code, q)
        if keep is not None:
            i = self._treaty_partner_combo.findData(keep)
            if i >= 0:
                self._treaty_partner_combo.setCurrentIndex(i)
        self._treaty_partner_combo.blockSignals(False)
        self._on_treaty_partner()

        keep_tid = self._selected_treaty_id()
        rows = tv.treaties
        self._treaty_table.blockSignals(True)
        self._treaty_table.setRowCount(len(rows) + len(tv.leases))
        for r, t in enumerate(rows):
            sched = (f"{t.entry_week} ~ {t.end_week}" if t.entry_week >= 0
                     else f"비준 후 {t.entry_delay}주 뒤 · {t.duration}주")
            vals = (str(t.treaty_id), f"{t.type_name} · {', '.join(t.clause_names)}", " ↔ ".join(t.party_codes),
                    t.status_ko + (" (종료 통보됨)" if t.end_reason == "TERMINATION" and t.status == "IN_FORCE" else ""),
                    f"서명 {','.join(t.signed_codes) or '-'} / 비준 {','.join(t.ratified_codes) or '-'}", sched,
                    f"{t.party_codes[0]}→{t.party_codes[1]} {t.waived_ab:,.1f}, "
                    f"{t.party_codes[1]}→{t.party_codes[0]} {t.waived_ba:,.1f} ({t.weeks_applied}주)")
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                it.setData(256, t.treaty_id)
                self._treaty_table.setItem(r, col, it)
        for k, ls in enumerate(tv.leases):  # the existing launch-site leases, read-only (managed in the space screen)
            r = len(rows) + k
            vals = ("조차", "발사장 조차 조약 (우주청 화면에서 관리)", f"{ls.lessee_code} ↔ {ls.host_code}", "유효",
                    f"{ls.signed_week}주 체결", f"~ {ls.expires_week}", f"{ls.region_name} · 주 {ls.weekly_fee:,.0f}")
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                it.setData(256, -1)
                self._treaty_table.setItem(r, col, it)
        if keep_tid is not None:
            for r in range(len(rows)):
                if self._treaty_table.item(r, 0).data(256) == keep_tid:
                    self._treaty_table.selectRow(r)
                    break
        self._treaty_table.blockSignals(False)
        self._on_treaty_selection()
        self._treaty_ledger_lbl.setText("<b>최근 조약 기록</b><br>" + ("<br>".join(tv.ledger_tail) or "없음"))
        iv = getattr(tv, "ideology", None)
        self._treaty_ideo_info_lbl.setVisible(iv is not None)
        if iv is not None:
            self._treaty_ideo_info_lbl.setText(
                "<b>행동별 이념 외교 (시험)</b><br>" + iv.source_ko + "<br>" + "<br>".join(iv.unconnected))
        self._update_customs(getattr(tv, "customs", None), p)

    # ------------------------------------------------------------------ ETS-M44 customs unions
    def _update_customs(self, cv, p: int) -> None:
        self._cu_view = cv
        self._cu_box.setVisible(cv is not None)
        if cv is None:
            return
        codes = self._treaty_view.country_codes
        want = [q for q in range(len(codes)) if q != p]
        if sorted(self._cu_invitees) != want:
            for b in self._cu_invitees.values():
                b.setParent(None)
            self._cu_invitees = {}
            for k, q in enumerate(want):
                b = QCheckBox(codes[q])
                b.toggled.connect(self._on_customs_invitees)
                self._cu_invitee_grid.addWidget(b, k // 2, k % 2)
                self._cu_invitees[q] = b
        for q, b in self._cu_invitees.items():
            code = cv.party.get(q, _treaties.OK)
            b.setToolTip("" if code == _treaties.OK else _treaties.REASON_KO.get(code, code))
            b.setText(codes[q] + ("" if code == _treaties.OK else " (불가)"))
        self._on_customs_invitees()

        keep_uid = self._selected_union_id()
        self._cu_table.blockSignals(True)
        self._cu_table.setRowCount(len(cv.unions))
        for r, u in enumerate(cv.unions):
            sched = (f"{u.entry_week} ~ {u.end_week}" if u.entry_week >= 0
                     else f"비준 후 {u.entry_delay}주 뒤 · {u.duration}주")
            vals = (str(u.union_id), ", ".join(f"{m.code}({m.status_ko})" for m in u.members), u.status_ko,
                    f"{u.cet_rate:.1%} · {u.cet_label}", sched, _cu.totals_text(u))
            for col, text in enumerate(vals):
                it = QTableWidgetItem(text)
                it.setData(256, u.union_id)
                self._cu_table.setItem(r, col, it)
        if keep_uid is not None:
            for r in range(len(cv.unions)):
                if self._cu_table.item(r, 0).data(256) == keep_uid:
                    self._cu_table.selectRow(r)
                    break
        self._cu_table.blockSignals(False)
        self._on_customs_selection()
        self._cu_ledger_lbl.setText("<b>최근 관세동맹 기록</b><br>" + ("<br>".join(cv.ledger_tail) or "없음"))
        self._cu_history_lbl.setText("<br>".join(cv.history_lines))

    def _chosen_invitees(self) -> list[int]:
        return [q for q, b in sorted(self._cu_invitees.items()) if b.isChecked()]

    def _on_customs_invitees(self, *_a) -> None:
        cv = self._cu_view
        if cv is None or self._diff is None:
            self._cu_propose_btn.setEnabled(False)
            return
        p = int(self._diff.tick.player_country_id)
        chosen = self._chosen_invitees()
        code = cv.propose_code(p, chosen)
        self._cu_propose_btn.setEnabled(code == _treaties.OK)
        own = cv.party.get(p, _treaties.OK)
        if own != _treaties.OK:
            self._cu_propose_lbl.setText(f"제안 불가: {_treaties.REASON_KO.get(own, own)}")
        elif not chosen:
            self._cu_propose_lbl.setText("초청할 나라를 하나 이상 고르세요")
        else:
            self._cu_propose_lbl.setText("제안할 수 있습니다" if code == _treaties.OK
                                         else f"제안 불가: {_treaties.REASON_KO.get(code, code)}")

    def _selected_union_id(self) -> int | None:
        row = self._cu_table.currentRow()
        if row < 0 or self._cu_table.item(row, 0) is None:
            return None
        return int(self._cu_table.item(row, 0).data(256))

    def _on_customs_selection(self) -> None:
        cv, uid = self._cu_view, self._selected_union_id()
        p = int(self._diff.tick.player_country_id) if self._diff is not None else -1
        why: list[str] = []
        for action, b in self._cu_buttons.items():
            code = cv.code(p, uid, action) if cv is not None and uid is not None else None
            b.setEnabled(code == _treaties.OK)
            if code not in (None, _treaties.OK) and code != "M44A_UNKNOWN_TREATY":
                why.append(f"{b.text()}: {_treaties.REASON_KO.get(code, code)}")
        self._cu_reason_lbl.setText("" if uid is None else "<br>".join(why))
        u = next((x for x in cv.unions if x.union_id == uid), None) if cv is not None and uid is not None else None
        if u is None:
            self._cu_detail_lbl.setText("")
            return
        lines = [f"<b>관세동맹 {u.union_id}</b> · {u.status_ko} · 제안 {u.proposer_code} ({u.proposed_week}주)",
                 f"공동 대외관세 {u.cet_rate:.1%} ({u.cet_label}) · 제외 품목: {', '.join(u.excluded_goods) or '없음'}"
                 f" · 제외 영토: {', '.join(u.excluded_regions) or '없음'} · 전략 물자: 기존 규칙(기술적 제외)"]
        for m in u.members:
            meas_t = " · " + _cu.member_measure_text(cv, u.union_id, m)
            dates = (f"서명 {m.signed_week if m.signed_week >= 0 else '-'} · 비준 "
                     f"{m.ratified_week if m.ratified_week >= 0 else '-'} · 발효 "
                     f"{m.entry_week if m.entry_week >= 0 else '-'}"
                     + (f" · 탈퇴 {m.leave_week}" if m.leave_week >= 0 else ""))
            cover = "시장 적용 중" if m.market_covered else f"시장 미적용({m.why_not_covered})"
            outside = f" · 영토 밖: {', '.join(m.excluded_own)}" if m.excluded_own else ""
            lines.append(f"{m.code}: {m.status_ko} · {dates} · 적용 영토 {m.territory_count}개 지역{outside}"
                         f" · {cover}{meas_t}")
        iv = getattr(self._treaty_view, "ideology", None) if self._treaty_view is not None else None
        rec = iv.union(p, uid) if iv is not None else None
        if rec is not None:
            lines.append(_ideology_text("우리의 서명 평가(AI와 같은 기록)", rec))
        self._cu_detail_lbl.setText("<br>".join(lines))

    def _on_propose_customs(self) -> None:
        if self._diff is None:
            return
        self.command_emitted.emit(ProposeCustomsUnionCommand(
            country_id=self._diff.tick.player_country_id, invitee_country_ids=tuple(self._chosen_invitees()),
            cet_rate=round(float(self._cu_cet_spin.value()) / 100.0, 6),
            entry_delay_weeks=int(self._cu_delay_spin.value()), duration_weeks=int(self._cu_duration_spin.value())))

    def _on_customs_action(self, action: str) -> None:
        uid = self._selected_union_id()
        if self._diff is None or uid is None:
            return
        self.command_emitted.emit(CustomsUnionActionCommand(country_id=self._diff.tick.player_country_id,
                                                            union_id=uid, action=action))

    def _selected_treaty_id(self) -> int | None:
        row = self._treaty_table.currentRow()
        if row < 0 or self._treaty_table.item(row, 0) is None:
            return None
        tid = int(self._treaty_table.item(row, 0).data(256))
        return tid if tid > 0 else None

    def _on_treaty_partner(self, *_a) -> None:
        tv, q = self._treaty_view, self._treaty_partner_combo.currentData()
        if tv is None or self._diff is None or q is None:
            self._treaty_propose_btn.setEnabled(False)
            return
        p = int(self._diff.tick.player_country_id)
        self._treaty_partner_info_lbl.setText(_measured_text(tv, p, int(q)))
        iv = getattr(tv, "ideology", None)
        self._treaty_partner_ideo_lbl.setVisible(iv is not None)
        if iv is not None:
            code = tv.country_codes[int(q)]
            self._treaty_partner_ideo_lbl.setText(
                _ideology_text(f"{code}가 이 제안을 받으면 쓰는 평가(AI와 같은 기록)", iv.proposal(int(q), p)))
        code = tv.propose.get((p, int(q)), "M44A_BAD_COUNTRY")
        self._treaty_propose_btn.setEnabled(code == _treaties.OK)
        self._treaty_propose_lbl.setText("제안할 수 있습니다" if code == _treaties.OK
                                         else f"제안 불가: {_treaties.REASON_KO.get(code, code)}")

    def _on_treaty_selection(self) -> None:
        tv, tid = self._treaty_view, self._selected_treaty_id()
        why: list[str] = []
        for action, b in self._treaty_buttons.items():
            code = (tv.code(int(self._diff.tick.player_country_id), tid, action)
                    if tv is not None and tid is not None and self._diff is not None else None)
            b.setEnabled(code == _treaties.OK)
            if code not in (None, _treaties.OK) and code != "M44A_UNKNOWN_TREATY":
                why.append(f"{b.text()}: {_treaties.REASON_KO.get(code, code)}")
        self._treaty_reason_lbl.setText("" if tid is None else ("<br>".join(why) if why else ""))
        iv = getattr(tv, "ideology", None) if tv is not None else None
        texts: list[str] = []
        if iv is not None and tid is not None:
            row = next((t for t in tv.treaties if t.treaty_id == tid), None)
            if row is not None:
                for c, code in zip(row.party_ids, row.party_codes):
                    rec = iv.treaty(c, tid)
                    if rec is not None:
                        texts.append(_ideology_text(f"{code}의 서명 평가(AI와 같은 기록)", rec))
        self._treaty_ideo_lbl.setVisible(bool(texts))
        self._treaty_ideo_lbl.setText("<br>".join(texts))
        pv = getattr(tv, "peace", None) if tv is not None else None
        prow = pv.row(tid) if pv is not None and tid is not None else None
        self._peace_lbl.setVisible(prow is not None)
        self._peace_lbl.setText(_peace_text(prow, pv) if prow is not None else "")

    def _on_propose_treaty(self) -> None:
        q = self._treaty_partner_combo.currentData()
        if self._diff is None or q is None:
            return
        self.command_emitted.emit(ProposeTreatyCommand(
            country_id=self._diff.tick.player_country_id, partner_country_id=int(q),
            clause_id=_treaties.CLAUSE_EXPORT_DUTY_WAIVER, entry_delay_weeks=int(self._treaty_delay_spin.value()),
            duration_weeks=int(self._treaty_duration_spin.value())))

    def _on_treaty_action(self, action: str) -> None:
        tid = self._selected_treaty_id()
        if self._diff is None or tid is None:
            return
        self.command_emitted.emit(TreatyActionCommand(country_id=self._diff.tick.player_country_id, treaty_id=tid,
                                                      action=action))

    def _selected_colony_key(self) -> tuple[int, int] | None:
        """(region_id, region_uid) of the one row the player selected, from the selection model; None otherwise."""
        sm = self._colony_table.selectionModel()
        rows = sm.selectedRows() if sm is not None else []
        if len(rows) != 1:
            return None
        it = self._colony_table.item(rows[0].row(), 0)
        if it is None or it.data(256) is None or not it.data(_UID_ROLE):
            return None
        return int(it.data(256)), int(it.data(_UID_ROLE))

    def _crisis_target(self) -> tuple[int | None, str]:
        """The region a crisis answer may go to now, and the hint shown. Exactly one genuinely selected row, still the
        same region (uid), one of the player's own colonies in the shown state, with an active crisis."""
        key = self._selected_colony_key()
        if not self._shows_the_running_game() or key is None or key != self._crisis_key:
            return None, _CRISIS_HINT_NONE
        col = next((c for c in self._diff.politics.colonies
                    if (c.region_id, int(getattr(c, "region_uid", 0))) == key), None)
        if col is None:
            return None, _CRISIS_HINT_NONE
        if not col.has_active_crisis:
            return None, f"{col.region_name}: 진행 중인 독립 협상 위기가 없습니다"
        return col.region_id, f"{col.region_name}의 위기에 대응합니다"

    def _on_colony_selection(self) -> None:
        self._crisis_key = self._selected_colony_key()
        rid, hint = self._crisis_target()
        for b in self._crisis_buttons:
            b.setEnabled(rid is not None)
        self._crisis_hint_lbl.setText(hint)

    def _on_resolve_crisis(self, choice: str) -> None:
        # Checked again here (not only through the buttons' enabled state): no selection, a deselected or stale row,
        # another region, or no active crisis sends nothing.
        rid, _hint = self._crisis_target()
        if rid is None or self._diff is None:
            return
        self.command_emitted.emit(
            ResolveIndependenceCommand(
                country_id=self._diff.tick.player_country_id,
                region_id=rid,
                choice=choice,
                scope=crisis_scope(),
                timeline=int(self._diff.timeline),  # R2: of the screen the answer was given on
            )
        )

    def _update_release_list(self, rels) -> None:
        """Show exactly these (region_id, name) pairs; the player's choice stays only on the same region."""
        combo = self._rel_region_combo
        if [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())] != list(rels):
            chosen = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for rid, rname in rels:
                combo.addItem(rname, rid)
            if self._rel_first_list:
                combo.setCurrentIndex(0)  # (Qt chooses nothing by itself in a list with a placeholder text)
            else:
                combo.setCurrentIndex(combo.findData(chosen) if chosen is not None else -1)
            combo.blockSignals(False)
        if rels:
            self._rel_first_list = False
        self._on_release_choice()

    def _release_target(self) -> int | None:
        """The chosen region, only while the shown game lists it as one the player can release."""
        rid = self._rel_region_combo.currentData()
        if not self._shows_the_running_game() or rid is None:
            return None
        chosen = (int(rid), self._rel_region_combo.currentText())
        return chosen[0] if chosen in self._diff.politics.releasable_regions else None

    def _on_release_choice(self, *_a) -> None:
        self._rel_btn.setEnabled(self._release_target() is not None)

    def _on_release_subject(self) -> None:
        rid = self._release_target()  # checked again at the click, not only through the button's enabled state
        if rid is None or self._diff is None:
            return
        rtype = str(self._rel_type_combo.currentData() or "DOMINION")
        self.command_emitted.emit(
            ReleaseRegionCommand(
                country_id=self._diff.tick.player_country_id,
                region_ids=(rid,),
                release_type=rtype,
                custom_name="",
                play_as=bool(self._play_as_chk.isChecked()),
                timeline=int(self._diff.timeline),  # R2: of the screen the order was given on
            )
        )
