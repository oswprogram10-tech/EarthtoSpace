"""Panel 4: Politics, 4 Interest Groups, Tax Policy, and 3 Core Laws Panel."""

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
    QVBoxLayout,
    QWidget,
)

from game.core.commands import SetTaxRateCommand, StartLawCommand
from game.core.state_diff import StateDiff


class PoliticsPanel(QWidget):
    """Display 4 IGs, fiscal tax policy, and 3 enactable M2 law categories."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        # IG Clout section
        ig_box = QGroupBox("4대 이해집단 (IG) 세력 비중 · 승인도")
        ig_l = QVBoxLayout(ig_box)
        self._ig_rows: list[tuple[QLabel, QProgressBar]] = []
        for _ in range(4):
            lbl = QLabel("-")
            bar = QProgressBar()
            bar.setRange(0, 100)
            ig_l.addWidget(lbl)
            ig_l.addWidget(bar)
            self._ig_rows.append((lbl, bar))
        self._rev_lbl = QLabel("혁명 위험도: 0%")
        ig_l.addWidget(self._rev_lbl)
        root.addWidget(ig_box)

        # Fiscal Policy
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
        root.addWidget(tax_box)

        # Laws section
        law_box = QGroupBox("핵심 3대 법률 제정")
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
        root.addWidget(law_box, 1)

    def update_state(self, diff: StateDiff) -> None:
        self._diff = diff

        for idx, ig in enumerate(diff.politics.igs):
            lbl, bar = self._ig_rows[idx]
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
