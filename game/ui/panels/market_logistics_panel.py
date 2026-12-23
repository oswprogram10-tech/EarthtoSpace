"""Panel 3: Global 15 Goods Market, Orbital Logistics, Synodic Windows & Stockpiles."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QObject, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import CloseTradeRouteCommand, OpenTradeRouteCommand
from game.core.state_diff import StateDiff
from game.ui.column_fit import keep_headers_fitted


# ETS-M5-C-CIVIL-FREIGHT-UI-R1: what these numbers are. The reference index and the propulsion stage are computed for the
# screen only (state_diff); the freight that is actually paid is the cargo ledger's and does not use them. The technology
# descriptions already say "실제 운송비 절감은 미구현". Wording only: no value, rule or layout rule changes.
REF_INDEX_HEADER = "추진 단계 참고 지수"
REF_INDEX_TIP = (
    "화면용 참고 값입니다. 노선의 Δv, 추진제 가격, 현재 추진 기술 단계, 회합 위상으로 계산해 보여 줍니다. "
    "실제로 결제되는 운임에는 쓰이지 않으며, 추진 기술을 얻어도 실제 운임은 줄지 않습니다(운임 절감은 미구현)."
)
PROP_TIER_PREFIX = "추진 기술 단계 · 실제 운임 미반영: "
PROP_TIER_TIP = (
    "보유한 추진 기술로 정한 단계 이름이며, 위의 참고 지수에만 쓰입니다. 실제 화물 운임·결제액은 바뀌지 않습니다."
)
ROUTE_UNIT_HEADER = "대표 경로 예상 단가"
ROUTE_UNIT_TIP = (
    "이 무역로의 대표 경로를 구간별로 더한 재화 1단위당 예상 운송 단가입니다. 실제 화물의 결제 운임·총액과는 다를 수 있고, "
    "실제 결제액은 운송 중 화물 원장(EscrowLedger)이 정합니다."
)


_PAREN = re.compile(r"\([^()]*\)")
NBSP = "\u00a0"


def keep_parentheticals_together(text: str) -> str:
    """The text as DISPLAYED: the spaces inside every "(...)" are no-break spaces, so a wrapped line can only break before the
    "(", never inside it ("(Era 6+)" moves down whole instead of leaving "6+)" alone on the last line). Same letters, same
    meaning; only the break opportunities inside the parenthetical are removed."""
    return _PAREN.sub(lambda m: m.group(0).replace(" ", NBSP), text)


class _ContiguousParenLabel(QLabel):
    """ETS-M5C-FREIGHT-UI-R3: a wrapped label that never splits a parenthetical across lines.

    ``text()`` and the accessible name stay the plain text (normal spaces) that callers set and read; only what is drawn has no-break
    spaces inside parentheses (the ElidedLabel pattern: the shown text may differ from the stored one). Display only."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self._plain = ""
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt name)
        self._plain = str(text)
        QLabel.setText(self, keep_parentheticals_together(self._plain))
        self.setAccessibleName(self._plain)

    def text(self) -> str:  # noqa: D102 - the plain text, as set
        return self._plain

    def displayed_text(self) -> str:
        return QLabel.text(self)


class _WrappedLabelHeight(QObject):
    """ETS-M5C-FREIGHT-UI-R2: a word-wrapped label keeps the height its text needs at the width it is given.

    Inside a tab page a wrapped QLabel can be laid out at one line while its text needs two (height-for-width is not passed up
    through the tab widget). The label's minimum height is pinned to ``heightForWidth(width)`` on every resize and text change,
    so the layout makes room (the tables below give way) and no line is cut. Display only."""

    def __init__(self, label: QLabel) -> None:
        super().__init__(label)
        self._label, self._busy = label, False
        label.installEventFilter(self)

    def fit(self) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            lb = self._label
            lb.setMinimumHeight(0)
            lb.setMinimumHeight(max(0, lb.heightForWidth(max(1, lb.width()))) if lb.text() else 0)
        finally:
            self._busy = False

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 (Qt)
        if obj is self._label and ev.type() in (QEvent.Type.Resize, QEvent.Type.FontChange, QEvent.Type.Show):
            self.fit()
        return False


class MarketLogisticsPanel(QWidget):
    """Market prices/orders, trade routes, synodic launch windows, stockpiles & in-transit cargos."""

    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._diff: StateDiff | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        tabs = QTabWidget()

        # Tab 0: Market 15 goods
        m_w = QWidget()
        m_l = QVBoxLayout(m_w)
        self._goods_table = QTableWidget(0, 6)
        self._goods_table.setHorizontalHeaderLabels(["재화", "기준가", "현재가", "등락(%)", "매수 주문", "매도 주문"])
        m_l.addWidget(self._goods_table)
        self._tabs, self._goods_tab = tabs, tabs.addTab(m_w, "시장 가격")

        # Tab 1: Trade Routes & Orbital Logistics
        l_w = QWidget()
        l_l = QVBoxLayout(l_w)

        new_box = QGroupBox("신규 궤도·국제 무역로 개설")
        new_l = QHBoxLayout(new_box)
        self._export_combo = QComboBox()
        self._import_combo = QComboBox()
        self._good_combo = QComboBox()
        open_btn = QPushButton("개설")
        open_btn.setObjectName("PrimaryAction")
        open_btn.clicked.connect(self._on_open_route)
        new_l.addWidget(QLabel("수출:"))
        new_l.addWidget(self._export_combo)
        new_l.addWidget(QLabel("수입:"))
        new_l.addWidget(self._import_combo)
        new_l.addWidget(QLabel("품목:"))
        new_l.addWidget(self._good_combo, 1)
        new_l.addWidget(open_btn)
        l_l.addWidget(new_box)

        l_l.addWidget(QLabel("활성 무역로"))
        self._route_table = QTableWidget(0, 5)
        self._route_table.setHorizontalHeaderLabels(["품목", "수출국", "수입국", "물량", ROUTE_UNIT_HEADER])
        self._route_table.horizontalHeaderItem(4).setToolTip(ROUTE_UNIT_TIP)
        keep_headers_fitted(self._route_table, (4,))  # R2: the long heading is never cut (the user may still resize it)
        self._route_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        l_l.addWidget(self._route_table)

        close_btn = QPushButton("선택 무역로 폐쇄")
        close_btn.clicked.connect(self._on_close_route)
        l_l.addWidget(close_btn)

        l_l.addWidget(QLabel("거점 시장 접근성 및 궤도 델타-V 할증"))
        self._edge_table = QTableWidget(0, 5)
        self._edge_table.setHorizontalHeaderLabels(["노선", "Δv", "회합 위상", REF_INDEX_HEADER, "점유율"])
        self._edge_table.horizontalHeaderItem(3).setToolTip(REF_INDEX_TIP)
        keep_headers_fitted(self._edge_table, (3,))
        l_l.addWidget(self._edge_table)

        tabs.addTab(l_w, "궤도 물류 · 무역로")

        # Tab 2 (M3): Synodic Transfer Windows, Stockpiles & In-Transit Escrows
        w_w = QWidget()
        w_l = QVBoxLayout(w_w)
        self._prop_tier_lbl = _ContiguousParenLabel(PROP_TIER_PREFIX + "화학 로켓 (Era 4)")
        self._prop_tier_lbl.setObjectName("TitleAccent")
        self._prop_tier_lbl.setToolTip(PROP_TIER_TIP)
        self._prop_tier_lbl.setWordWrap(True)  # R2: the stage line wraps instead of being cut at 360 px, and keeps its height
        self._prop_tier_height = _WrappedLabelHeight(self._prop_tier_lbl)
        w_l.addWidget(self._prop_tier_lbl)

        w_l.addWidget(QLabel("회합 주기 발사 창 (Transfer Windows)"))
        self._win_table = QTableWidget(0, 5)
        self._win_table.setHorizontalHeaderLabels(["노선", "회합(주)", "발사 창 상태", "다음 창(주)", REF_INDEX_HEADER])
        self._win_table.horizontalHeaderItem(4).setToolTip(REF_INDEX_TIP)
        keep_headers_fitted(self._win_table, (4,))
        w_l.addWidget(self._win_table)

        w_l.addWidget(QLabel("실물 비축고 (50% 보충 / 20% 긴급 보호)"))
        self._stk_table = QTableWidget(0, 5)
        self._stk_table.setHorizontalHeaderLabels(["거점", "품목", "재고", "상한", "상태"])
        w_l.addWidget(self._stk_table)

        w_l.addWidget(QLabel("운송 중 화물 (EscrowLedger)"))
        self._cargo_table = QTableWidget(0, 5)
        self._cargo_table.setHorizontalHeaderLabels(["ID", "출발", "도착", "품목·수량", "지금 상태"])
        # the 420 px side panel leaves each column 100 px: the short status gets the width it needs (the table scrolls),
        # and the whole sentence is every cell's tooltip in that row
        self._cargo_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self._cargo_table.horizontalHeaderItem(4).setToolTip("도착 예정 또는 창 대기. 줄에 마우스를 올리면 자세한 설명")
        # The status column's width follows its text, so a new week can widen it. A table scrolled to its right end
        # keeps showing the right end; any other position is left as the user put it. Scrolling by pixels, a wider
        # column always widens the scroll range (scrolling by columns, the right end drifted with an unchanged value).
        self._cargo_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._cargo_at_right = False
        h_bar = self._cargo_table.horizontalScrollBar()
        h_bar.valueChanged.connect(self._note_cargo_scroll)
        h_bar.rangeChanged.connect(self._keep_cargo_right_end)
        w_l.addWidget(self._cargo_table)

        tabs.addTab(w_w, "발사 창 · 비축고 · 화물")
        root.addWidget(tabs)

    def update_state(self, diff: StateDiff) -> None:
        self._diff = diff

        if self._export_combo.count() != len(diff.markets.market_options):
            self._export_combo.clear()
            self._import_combo.clear()
            for mid, label in diff.markets.market_options:
                self._export_combo.addItem(label, mid)
                self._import_combo.addItem(label, mid)
            if self._export_combo.count() > 1:
                self._export_combo.setCurrentIndex(1)
                self._import_combo.setCurrentIndex(0)

        if [self._good_combo.itemData(i) for i in range(self._good_combo.count())] != [g.good_id for g in diff.markets.goods]:
            self._good_combo.clear()  # another game: its own list, not one that merely has as many goods
            for g in diff.markets.goods:
                self._good_combo.addItem(g.name, g.good_id)

        goods = diff.markets.goods
        self._goods_table.setRowCount(len(goods))
        self._tabs.setTabText(self._goods_tab, f"시장 가격 ({len(goods)}종)")
        for row, g in enumerate(goods):
            self._goods_table.setItem(row, 0, QTableWidgetItem(g.name))
            self._goods_table.setItem(row, 1, QTableWidgetItem(f"${g.base_price:.0f}"))
            self._goods_table.setItem(row, 2, QTableWidgetItem(f"${g.current_price:.1f}"))
            d_item = QTableWidgetItem(f"{g.delta_pct:+.1f}%")
            if g.delta_pct > 15.0:
                d_item.setForeground(QColor("#F87171"))
            elif g.delta_pct < -15.0:
                d_item.setForeground(QColor("#34D399"))
            self._goods_table.setItem(row, 3, d_item)
            self._goods_table.setItem(row, 4, QTableWidgetItem(f"{g.buy_orders:.0f}"))
            self._goods_table.setItem(row, 5, QTableWidgetItem(f"{g.sell_orders:.0f}"))

        routes = diff.markets.routes
        self._route_table.setRowCount(len(routes))
        for row, tr in enumerate(routes):
            it0 = QTableWidgetItem(tr.good_name)
            it0.setData(256, tr.route_id)
            self._route_table.setItem(row, 0, it0)
            self._route_table.setItem(row, 1, QTableWidgetItem(tr.exporter_tag))
            self._route_table.setItem(row, 2, QTableWidgetItem(tr.importer_tag))
            self._route_table.setItem(row, 3, QTableWidgetItem(f"{tr.volume:.1f}"))
            self._route_table.setItem(row, 4, QTableWidgetItem(f"${tr.transport_cost:.1f}"))

        edges = diff.markets.edges
        self._edge_table.setRowCount(len(edges))
        for row, e in enumerate(edges):
            self._edge_table.setItem(row, 0, QTableWidgetItem(f"{e.from_name} ↔ {e.to_name}"))
            self._edge_table.setItem(row, 1, QTableWidgetItem(f"{e.delta_v:.1f}"))
            self._edge_table.setItem(row, 2, QTableWidgetItem(f"{e.phase_penalty*100:.0f}%"))
            self._edge_table.setItem(row, 3, QTableWidgetItem(f"{e.effective_surcharge:.1f}"))
            self._edge_table.setItem(row, 4, QTableWidgetItem(f"{e.utilization*100:.0f}%"))

        # M3 Tab 2 update
        self._prop_tier_lbl.setText(PROP_TIER_PREFIX + f"{diff.markets.propulsion_tier}")
        self._prop_tier_height.fit()
        for _tbl in (self._route_table, self._edge_table, self._win_table):  # R2: headings keep their width (user drags are kept)
            _tbl._header_fit.refit()
        wins = diff.markets.windows
        self._win_table.setRowCount(len(wins))
        for row, w_ent in enumerate(wins):
            self._win_table.setItem(row, 0, QTableWidgetItem(w_ent.route_name))
            self._win_table.setItem(row, 1, QTableWidgetItem(str(w_ent.synodic_weeks)))
            st_item = QTableWidgetItem("OPEN (최적)" if w_ent.window_open else f"비수기 ({w_ent.phase_penalty*100:.0f}%)")
            st_item.setForeground(QColor("#34D399") if w_ent.window_open else QColor("#F59E0B"))
            self._win_table.setItem(row, 2, st_item)
            self._win_table.setItem(row, 3, QTableWidgetItem("열림" if w_ent.window_open else f"{w_ent.next_window_weeks}주 후"))
            self._win_table.setItem(row, 4, QTableWidgetItem(f"{w_ent.effective_surcharge:.2f}"))

        stks = diff.markets.stockpiles
        self._stk_table.setRowCount(len(stks))
        for row, s_ent in enumerate(stks):
            self._stk_table.setItem(row, 0, QTableWidgetItem(s_ent.region_name))
            self._stk_table.setItem(row, 1, QTableWidgetItem(s_ent.good_name))
            self._stk_table.setItem(row, 2, QTableWidgetItem(f"{s_ent.amount:.0f}"))
            self._stk_table.setItem(row, 3, QTableWidgetItem(f"{s_ent.max_capacity:.0f}"))
            s_it = QTableWidgetItem(f"{s_ent.status} ({s_ent.fill_pct:.0f}%)")
            if "긴급" in s_ent.status:
                s_it.setForeground(QColor("#EF4444"))
            elif "보충" in s_ent.status:
                s_it.setForeground(QColor("#F59E0B"))
            self._stk_table.setItem(row, 4, s_it)

        cargos = diff.markets.in_transit
        self._cargo_table.setRowCount(len(cargos))
        for row, c_ent in enumerate(cargos):
            # the stored week is only an ETA while the cargo moves; the status says which (state_diff/cargo_eta)
            cells = (f"#{c_ent.cargo_id}", c_ent.origin_name, c_ent.dest_name, f"{c_ent.good_name} x{c_ent.qty:.1f}",
                     c_ent.status_short or c_ent.status)
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(c_ent.status)
                self._cargo_table.setItem(row, col, item)

    def _note_cargo_scroll(self, value: int) -> None:
        maximum = self._cargo_table.horizontalScrollBar().maximum()
        if maximum > 0:  # nothing to scroll: keep what was known
            self._cargo_at_right = value >= maximum

    def _keep_cargo_right_end(self, _minimum: int, maximum: int) -> None:
        if self._cargo_at_right and maximum > 0:
            self._cargo_table.horizontalScrollBar().setValue(maximum)

    def _on_open_route(self) -> None:
        if self._diff is None:
            return
        src = int(self._export_combo.currentData())
        dst = int(self._import_combo.currentData())
        gid = int(self._good_combo.currentData())
        if src == dst:
            return
        self.command_emitted.emit(
            OpenTradeRouteCommand(
                country_id=self._diff.tick.player_country_id,
                source_market=src,
                target_market=dst,
                good_id=gid,
                is_import=True,
                is_emergency=False,
            )
        )

    def _on_close_route(self) -> None:
        if self._diff is None:
            return
        row = self._route_table.currentRow()
        if row < 0:
            return
        rid = int(self._route_table.item(row, 0).data(256))
        self.command_emitted.emit(
            CloseTradeRouteCommand(
                country_id=self._diff.tick.player_country_id,
                route_id=rid,
            )
        )
