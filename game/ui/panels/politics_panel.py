"""Panel 4: Politics, 4/7 IGs, Tax Policy, 3/5 Law Groups & 2-Axis Colony Independence."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import (
    ProposeBillCommand,
    ReleaseRegionCommand,
    ResolveIndependenceCommand,
    SetTaxRateCommand,
    StartLawCommand,
    WithdrawBillCommand,
)
from game.core.state_diff import StateDiff


class PoliticsPanel(QWidget):
    """Display 4/7 IGs, fiscal policy, 3/5 law categories, and M3 2-axis colony independence."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None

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
        ind_l.addWidget(self._colony_table)

        crisis_box = QGroupBox("26주 독립 협상 위기 대응")
        crisis_l = QHBoxLayout(crisis_box)
        for text, choice in (
            ("자치권 확대", "GRANT_AUTONOMY"),
            ("행성 연방 협정", "FEDERAL_COMPACT"),
            ("평화 독립 승인", "PEACEFUL_INDEPENDENCE"),
            ("무력 진압", "CRACKDOWN"),
        ):
            b = QPushButton(text)
            b.clicked.connect(lambda _c, ch=choice: self._on_resolve_crisis(ch))
            crisis_l.addWidget(b)
        ind_l.addWidget(crisis_box)

        rel_box = QGroupBox("자치 정부 해방 (Release Subject)")
        rel_l = QVBoxLayout(rel_box)
        r1 = QHBoxLayout()
        self._rel_region_combo = QComboBox()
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
        r2.addWidget(self._play_as_chk)
        r2.addStretch(1)
        r2.addWidget(rel_btn)
        rel_l.addLayout(r2)
        ind_l.addWidget(rel_box)
        tabs.addTab(ind_w, "식민지 독립 2축 · 해방")

        root.addWidget(tabs)

    def update_state(self, diff: StateDiff) -> None:
        self._diff = diff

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
                lines.append(
                    f"{mark}{opt.name} (통과확률 {opt.pass_chance*100:.0f}%) — {opt.effect_summary}"
                )
                if not opt.is_enacted:
                    self._law_option_combo.addItem(
                        f"[{grp.name}] {opt.name} ({opt.pass_chance*100:.0f}%)",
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

        # Colony 2-Axis Independence Table
        cols = diff.politics.colonies
        self._colony_table.setRowCount(len(cols))
        for row, col_ent in enumerate(cols):
            it0 = QTableWidgetItem(col_ent.region_name)
            it0.setData(256, col_ent.region_id)
            self._colony_table.setItem(row, 0, it0)
            self._colony_table.setItem(row, 1, QTableWidgetItem(f"{col_ent.will_w:.0f} (A={col_ent.autonomy_a:.0f})"))
            self._colony_table.setItem(row, 2, QTableWidgetItem(f"{col_ent.capability_k:.0f} (S={col_ent.self_suff_s:.0f})"))
            self._colony_table.setItem(row, 3, QTableWidgetItem(f"{col_ent.identity_c:.1f}"))
            self._colony_table.setItem(row, 4, QTableWidgetItem(col_ent.quadrant_name))
            cr_txt = f"{col_ent.crisis_weeks}/26주" + (" [협상!]" if col_ent.has_active_crisis else "")
            self._colony_table.setItem(row, 5, QTableWidgetItem(cr_txt))

        rels = diff.politics.releasable_regions
        if self._rel_region_combo.count() != len(rels):
            self._rel_region_combo.clear()
            for rid, rname in rels:
                self._rel_region_combo.addItem(rname, rid)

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

    def _on_resolve_crisis(self, choice: str) -> None:
        if self._diff is None:
            return
        row = self._colony_table.currentRow()
        if row < 0 and self._colony_table.rowCount() > 0:
            row = 0
        if row < 0:
            return
        rid = int(self._colony_table.item(row, 0).data(256))
        self.command_emitted.emit(
            ResolveIndependenceCommand(
                country_id=self._diff.tick.player_country_id,
                region_id=rid,
                choice=choice,
            )
        )

    def _on_release_subject(self) -> None:
        if self._diff is None or self._rel_region_combo.count() == 0:
            return
        rid = int(self._rel_region_combo.currentData())
        rtype = str(self._rel_type_combo.currentData() or "DOMINION")
        self.command_emitted.emit(
            ReleaseRegionCommand(
                country_id=self._diff.tick.player_country_id,
                region_ids=(rid,),
                release_type=rtype,
                custom_name="",
                play_as=bool(self._play_as_chk.isChecked()),
            )
        )
