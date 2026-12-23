"""Panel 2: Space Agency Launch, Exploration, Milestones, Leases & 20-Tech Research."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.ui.column_fit import keep_columns_fitted
from game.core.commands import (
    LaunchMissionCommand,
    NegotiateLeaseCommand,
    SafetyMode,
    SelectTechCommand,
)
from game.core.state_diff import StateDiff
from game.space.missions import MISSION_SPECS


TECH_PROGRESS_COL_FLOOR = 160  # logical px: the least width Windows needed for "완료 · 당시 비용 미기록" and "완료 · 당시 36,000"


def tech_cost_text(t) -> str:
    """UI-ACC-R1 (D): the "진척도" cell. A tech not owned: progress / this week's quote (as before). An owned tech: the
    target cost recorded when it was completed, or that it was not recorded; never this week's quote, which keeps
    falling as other countries own the tech and is not what was paid."""
    if not t.owned:
        return f"{t.progress:.0f}/{t.cost:.0f}"
    done = float(getattr(t, "cost_at_completion", -1.0))
    return f"완료 · 당시 {done:,.0f}" if done >= 0.0 else "완료 · 당시 비용 미기록"


def tech_cost_tip(t) -> str:
    if not t.owned:
        return f"진척 {t.progress:,.0f} / 이번 주 견적 {t.cost:,.0f} (다른 나라가 이 기술을 가질수록 견적이 내려갑니다)"
    done = float(getattr(t, "cost_at_completion", -1.0))
    head = (f"완료 당시 목표 비용: {done:,.0f} (연구를 마친 주에 엔진이 기록한 값. 독립으로 생긴 나라는 원래 나라의 기록)"
            if done >= 0.0 else "완료 당시 목표 비용: 기록되지 않음 (시작할 때부터 가진 기술 등)")
    return f"{head}\n현재 견적: {t.cost:,.0f} (지금 연구한다면의 값. 이미 완료되어 다시 내지 않습니다)"


class SpaceAgencyPanel(QWidget):
    """Launch preview/execution, mission countdowns, milestones, leases & Era 4-5 20-tech tree."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None
        self._last_mission_ids: tuple[str, ...] = ()

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        tabs = QTabWidget()

        # Tab 0: Launch & Exploration + Milestones
        l_w = QWidget()
        l_l = QVBoxLayout(l_w)

        self._exp_banner = QLabel("누적 발사 경험: 0회 | 우주 예산 정상")
        l_l.addWidget(self._exp_banner)

        cfg_box = QGroupBox("로켓 발사 · 심우주 탐사 지휘")
        cfg_l = QVBoxLayout(cfg_box)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("발사장:"))
        self._site_combo = QComboBox()
        row1.addWidget(self._site_combo, 1)
        cfg_l.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("미션:"))
        self._mission_combo = QComboBox()
        for mid, spec in MISSION_SPECS.items():
            self._mission_combo.addItem(spec.name, mid)
        self._mission_combo.currentIndexChanged.connect(self._refresh_preview)
        row2.addWidget(self._mission_combo, 1)
        cfg_l.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("안전 모드:"))
        self._mode_combo = QComboBox()
        self._mode_combo.addItem("정밀 검증 (Safety First)", SafetyMode.SAFETY_FIRST)
        self._mode_combo.addItem("표준 (Standard)", SafetyMode.STANDARD)
        self._mode_combo.addItem("긴급 강행 (Rush)", SafetyMode.RUSH)
        self._mode_combo.setCurrentIndex(1)
        self._mode_combo.currentIndexChanged.connect(self._refresh_preview)
        row3.addWidget(self._mode_combo, 1)
        cfg_l.addLayout(row3)

        self._preview_lbl = QLabel("신뢰도·비용 계산 중...")
        self._preview_lbl.setWordWrap(True)
        cfg_l.addWidget(self._preview_lbl)

        self._launch_btn = QPushButton("발사 실행 (Launch)")
        self._launch_btn.setObjectName("PrimaryAction")
        self._launch_btn.clicked.connect(self._on_launch)
        cfg_l.addWidget(self._launch_btn)
        l_l.addWidget(cfg_box)

        l_l.addWidget(QLabel("진행 중 발사 카운트다운"))
        self._active_table = QTableWidget(0, 4)
        self._active_table.setHorizontalHeaderLabels(["국가", "미션", "남은 주", "신뢰도"])
        l_l.addWidget(self._active_table)

        l_l.addWidget(QLabel("글로벌 우주 경쟁 마일스톤 (1~3위)"))
        self._ms_table = QTableWidget(0, 2)
        self._ms_table.setHorizontalHeaderLabels(["마일스톤", "달성 국가 (1~3위)"])
        l_l.addWidget(self._ms_table)
        tabs.addTab(l_w, "발사·탐사·마일스톤")

        # Tab 1: 20-Tech Tree
        t_w = QWidget()
        t_l = QVBoxLayout(t_w)
        self._tech_status_lbl = QLabel("현재 연구: -")
        t_l.addWidget(self._tech_status_lbl)

        self._tech_table = QTableWidget(0, 5)
        self._tech_table.setHorizontalHeaderLabels(["기술명", "시대", "상태", "진척도", "효과"])
        self._tech_table.horizontalHeader().setStretchLastSection(True)  # the effect column takes the width that is left
        self._tech_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tech_table.itemSelectionChanged.connect(self._update_tech_button)
        # "진척도": never cut (UI-ACC R3): width from the font metrics of its widest line, at least 160 logical px; narrow: scroll
        self._tech_fit = keep_columns_fitted(self._tech_table, {3: TECH_PROGRESS_COL_FLOOR})
        t_l.addWidget(self._tech_table)

        self._tech_lock_lbl = QLabel("")
        t_l.addWidget(self._tech_lock_lbl)
        self._tech_btn = QPushButton("선택 기술 연구 착수")
        self._tech_btn.setObjectName("PrimaryAction")
        self._tech_btn.setEnabled(False)
        self._tech_btn.clicked.connect(self._on_select_tech)
        t_l.addWidget(self._tech_btn)
        tabs.addTab(t_w, "기술 트리 (20종)")

        # Tab 2 (M3): Equatorial Launchpad Lease Treaties
        ls_w = QWidget()
        ls_l = QVBoxLayout(ls_w)
        lease_box = QGroupBox("적도 발사장 조차 조약 체결")
        lease_l = QHBoxLayout(lease_box)
        self._lease_host_combo = QComboBox()
        sign_btn = QPushButton("조차 조약 체결 ($1,500/주)")
        sign_btn.setObjectName("PrimaryAction")
        sign_btn.clicked.connect(self._on_sign_lease)
        lease_l.addWidget(self._lease_host_combo, 1)
        lease_l.addWidget(sign_btn)
        ls_l.addWidget(lease_box)

        ls_l.addWidget(QLabel("활성 적도 발사장 조차 계약"))
        self._lease_table = QTableWidget(0, 5)
        self._lease_table.setHorizontalHeaderLabels(["임차국", "임대국", "적도 발사장", "배율", "주간 임차료"])
        self._lease_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        ls_l.addWidget(self._lease_table)

        cancel_btn = QPushButton("선택 조차 계약 해지")
        cancel_btn.clicked.connect(self._on_cancel_lease)
        ls_l.addWidget(cancel_btn)
        tabs.addTab(ls_w, "적도 발사장 조차")

        # Tab 3 (ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1, 2035 Shackleton test start only): shown only when it runs
        from game.ui.panels.settlement_tab import SettlementTab

        self._tabs = tabs
        self.settlement_tab = SettlementTab()
        self.settlement_tab.command_emitted.connect(self.command_emitted)
        self._settlement_tab_index = tabs.addTab(self.settlement_tab, "섀클턴 정착 (시험)")
        tabs.setTabVisible(self._settlement_tab_index, False)

        root.addWidget(tabs)

    def select_neo_exploration_preset(self) -> None:
        """Convenience helper when clicking unexplored NEO Bennu in viewport."""
        for i in range(self._mission_combo.count()):
            if self._mission_combo.itemData(i) == "mission.neo_survey_probe":
                self._mission_combo.setCurrentIndex(i)
                break

    def update_state(self, diff: StateDiff) -> None:
        self._diff = diff
        sv = getattr(diff, "settlement", None)  # ETS-M5B settlement test (None = OFF: the tab stays hidden)
        self._tabs.setTabVisible(self._settlement_tab_index, sv is not None)
        if sv is not None and self._tabs.tabText(self._settlement_tab_index) != sv.tab_title:
            self._tabs.setTabText(self._settlement_tab_index, sv.tab_title)
        if sv is not None:
            self.settlement_tab.update_view(sv, int(diff.tick.player_country_id))

        # Sync mission pool dynamically (M2 2035 vs M3 1957 Space Race)
        seen_ids: list[str] = []
        seen_names: dict[str, str] = {}
        for pv in diff.space_agency.mission_previews:
            if pv.mission_id not in seen_names:
                seen_ids.append(pv.mission_id)
                seen_names[pv.mission_id] = pv.mission_name
        mission_tuple = tuple(seen_ids)
        if mission_tuple and mission_tuple != self._last_mission_ids:
            self._last_mission_ids = mission_tuple
            self._mission_combo.blockSignals(True)
            self._mission_combo.clear()
            for mid in mission_tuple:
                self._mission_combo.addItem(seen_names[mid], mid)
            self._mission_combo.blockSignals(False)

        if self._site_combo.count() != len(diff.space_agency.launch_sites):
            self._site_combo.clear()
            for s in diff.space_agency.launch_sites:
                self._site_combo.addItem(f"{s.name} ({s.latitude_deg:+.1f}°, {s.launch_mult:.2f}x)", s.region_id)

        exp = diff.space_agency.launch_experience
        cut_w = diff.space_agency.budget_cut_weeks
        cut_txt = f"우주 예산 삭감 중 ({cut_w}주, 발사비 +20%)" if cut_w > 0 else "우주 예산 정상"
        self._exp_banner.setText(f"누적 발사 경험: {exp}회  |  {cut_txt}")

        self._refresh_preview()
        self._launch_btn.setEnabled(diff.player.launchpad_slots > 0)
        self._launch_btn.setText(f"발사 실행 (잔여 슬롯 {diff.player.launchpad_slots})")

        missions = diff.space_agency.active_missions
        self._active_table.setRowCount(len(missions))
        for row, m in enumerate(missions):
            self._active_table.setItem(row, 0, QTableWidgetItem(m.country_tag))
            self._active_table.setItem(row, 1, QTableWidgetItem(m.mission_name))
            self._active_table.setItem(row, 2, QTableWidgetItem(f"{m.remaining_weeks}/{m.total_weeks}주"))
            self._active_table.setItem(row, 3, QTableWidgetItem(f"{m.reliability*100:.1f}%"))

        mss = diff.space_agency.milestones
        self._ms_table.setRowCount(len(mss))
        for row, ms in enumerate(mss):
            holders_txt = " · ".join(f"{i+1}위 {h}" for i, h in enumerate(ms.holders)) if ms.holders else "미달성"
            self._ms_table.setItem(row, 0, QTableWidgetItem(ms.name))
            self._ms_table.setItem(row, 1, QTableWidgetItem(holders_txt))

        # Tech table
        self._tech_status_lbl.setText(
            f"현재 연구: <b>{diff.player.active_tech_name}</b> "
            f"({diff.player.tech_progress:.0f} / {diff.player.tech_cost:.0f} pt)"
        )
        techs = diff.space_agency.techs
        self._tech_table.setRowCount(len(techs))
        for row, t in enumerate(techs):
            st_txt = "완료" if t.owned else ("연구 중" if t.active else ("가능" if t.available else "잠김"))
            it0 = QTableWidgetItem(t.name)
            it0.setData(256, t.tech_id)
            it0.setData(257, bool(t.available))
            it0.setData(258, str(t.lock_reason))
            if t.lock_reason and not t.owned:
                it0.setToolTip(t.lock_reason)
            self._tech_table.setItem(row, 0, it0)
            self._tech_table.setItem(row, 1, QTableWidgetItem(f"Era {t.era}"))
            self._tech_table.setItem(row, 2, QTableWidgetItem(st_txt))
            prog = QTableWidgetItem(tech_cost_text(t))
            prog.setToolTip(tech_cost_tip(t))
            self._tech_table.setItem(row, 3, prog)
            it4 = QTableWidgetItem(t.effect_summary)
            it4.setToolTip(t.effect_summary)  # the cell cuts a long text off
            self._tech_table.setItem(row, 4, it4)
        self._tech_fit.refit()
        self._update_tech_button()

        # Lease hosts & active leases
        hosts = diff.space_agency.lease_hosts
        if self._lease_host_combo.count() != len(hosts):
            self._lease_host_combo.clear()
            for h in hosts:
                self._lease_host_combo.addItem(
                    f"[{h.host_tag}] {h.region_name} ({h.latitude_deg:+.1f}°, {h.launch_mult:.2f}x)",
                    (h.host_country_id, h.host_region_id),
                )

        leases = diff.space_agency.leases
        self._lease_table.setRowCount(len(leases))
        for row, lt in enumerate(leases):
            it0 = QTableWidgetItem(lt.lessee_tag)
            it0.setData(256, lt.host_region_id)
            self._lease_table.setItem(row, 0, it0)
            self._lease_table.setItem(row, 1, QTableWidgetItem(lt.host_tag))
            self._lease_table.setItem(row, 2, QTableWidgetItem(lt.host_region_name))
            self._lease_table.setItem(row, 3, QTableWidgetItem(f"{lt.launch_mult:.2f}x"))
            self._lease_table.setItem(row, 4, QTableWidgetItem(f"${lt.weekly_fee:,.0f}"))

    def _refresh_preview(self) -> None:
        if self._diff is None:
            return
        mid = str(self._mission_combo.currentData() or "")
        mode = str(self._mode_combo.currentData() or SafetyMode.STANDARD)
        for pv in self._diff.space_agency.mission_previews:
            if pv.mission_id == mid and pv.safety_mode == mode:
                manned_txt = "유인" if pv.is_manned else "무인"
                self._preview_lbl.setText(
                    f"[{manned_txt}] 예상 신뢰도: <b>{pv.reliability*100:.1f}%</b>  |  "
                    f"소요 예산: <b>${pv.cash_cost:,.0f}</b>  |  추진제: {pv.propellant_cost:.0f}t  |  "
                    f"소요 기간: {pv.duration_weeks}주  |  위신 보상: +{pv.prestige_reward:.0f}"
                )
                return

    def _on_launch(self) -> None:
        if self._diff is None:
            return
        mid = str(self._mission_combo.currentData() or "mission.geo_comms_sat")
        mode = str(self._mode_combo.currentData() or SafetyMode.STANDARD)
        site_id = int(self._site_combo.currentData() if self._site_combo.currentData() is not None else -1)
        self.command_emitted.emit(
            LaunchMissionCommand(
                country_id=self._diff.tick.player_country_id,
                mission_id=mid,
                safety_mode=mode,
                launch_site_id=site_id,
            )
        )

    def _selected_tech_item(self):
        row = self._tech_table.currentRow()
        if row < 0:
            return None
        return self._tech_table.item(row, 0)

    def _update_tech_button(self) -> None:
        """Only a tech the player can start now enables the button (D01); otherwise say why not."""
        item = self._selected_tech_item()
        available = bool(item.data(257)) if item is not None else False
        self._tech_btn.setEnabled(available)
        reason = str(item.data(258) or "") if item is not None else ""
        self._tech_lock_lbl.setText("" if available or not reason else f"연구 불가: {reason}")

    def _on_select_tech(self) -> None:
        if self._diff is None:
            return
        item = self._selected_tech_item()
        if item is None:
            return
        if not bool(item.data(257)):
            # Locked techs never become commands; the engine would refuse them anyway.
            self._update_tech_button()
            return
        tech_id = str(item.data(256))
        self.command_emitted.emit(
            SelectTechCommand(
                country_id=self._diff.tick.player_country_id,
                tech_id=tech_id,
            )
        )

    def _on_sign_lease(self) -> None:
        if self._diff is None or self._lease_host_combo.count() == 0:
            return
        host_cid, host_rid = self._lease_host_combo.currentData()
        self.command_emitted.emit(
            NegotiateLeaseCommand(
                country_id=self._diff.tick.player_country_id,
                host_country_id=int(host_cid),
                host_region_id=int(host_rid),
                weekly_fee=1500.0,
                action="SIGN",
            )
        )

    def _on_cancel_lease(self) -> None:
        if self._diff is None:
            return
        row = self._lease_table.currentRow()
        if row < 0:
            return
        rid = int(self._lease_table.item(row, 0).data(256))
        self.command_emitted.emit(
            NegotiateLeaseCommand(
                country_id=self._diff.tick.player_country_id,
                host_country_id=0,
                host_region_id=rid,
                action="CANCEL",
            )
        )
