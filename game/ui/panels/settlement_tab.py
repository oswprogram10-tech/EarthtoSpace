"""ETS-M5B-SHACKLETON-FIRST-SETTLEMENT-R1: the "섀클턴 정착 (시험)" tab of the space agency panel.

Shown only when the 2035 Shackleton settlement test start is running (``StateDiff.settlement`` is not None). Reads only
the StateDiff view (game.space.settlement.SettlementView) and changes the game only through commands: the existing
``BuildModuleCommand`` for the habitation module and ``SettlementCommand`` for passenger groups. The engine applies the
same rule the screen shows; a refusal is reported in the status bar with its reason.
"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import BuildModuleCommand, SettlementCommand
from game.space.settlement import reason_text
from game.ui.construction_press import ConstructionPressGuard
from game.ui.stale_input import ReplacedViewGate

PROF_CHOICES = ((2, "노동자"), (3, "광부"), (4, "기계 기술자"), (6, "엔지니어"))
HAB_KEY = "building.space_hab_module"


def _label(text: str = "", name: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setWordWrap(True)
    if name:
        lbl.setObjectName(name)
    return lbl


def _wrapping_form(parent=None) -> QFormLayout:
    """Label + control rows that put the label above its control when the tab is narrow (no horizontal scrolling)."""
    f = QFormLayout(parent) if parent is not None else QFormLayout()
    f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return f


def _shrinkable(combo: QComboBox) -> QComboBox:
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(10)
    return combo


NARROW_PX = 480  # below this width the outer left/right margins go (the content needs every pixel; a wide tab keeps the style's)


class SettlementTab(QWidget):
    command_emitted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._view = None
        self._player = -1
        self._clicks = 0
        self._pending: tuple[int, int] | None = None  # (week, next voyage id) of a click waiting for the next diff
        self._timeline: int | None = None  # R2: load generation of the game the form was filled on
        outer = self._outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        lay = self._body_lay = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        self.title_lbl = _label("", "SettlementTitle")
        self.start_lbl = _label()
        self.status_lbl = _label("", "SettlementStatus")
        self.owner_lbl = _label("", "SettlementOwner")
        for w in (self.title_lbl, self.start_lbl, self.status_lbl, self.owner_lbl):
            lay.addWidget(w)

        hab_box = QGroupBox("1. 거주 모듈")
        hab_l = QVBoxLayout(hab_box)
        hab_l.addWidget(_label("기존 건설·화물 규칙을 따릅니다"))
        self.hab_lbl = _label("", "SettlementHab")
        self.hab_btn = QPushButton("거주 모듈 건설 주문")
        self.hab_btn.setObjectName("SettlementBuildHab")
        # R5/R6: the load generation of the button's physical press, kept until release
        self._hab_guard = ConstructionPressGuard(
            self.hab_btn, lambda: None if self._view is None else int(self._view.timeline))
        # ETS-M5C-CONSTRUCTION-VIEW-SAFETY-R1: a click that waited while a load replaced the game orders no module there
        self._hab_gate = ReplacedViewGate(
            self, (self.hab_btn,), lambda: None if self._view is None else int(self._view.timeline))
        self.hab_btn.pressed.connect(self._on_build_hab_pressed)
        self.hab_btn.clicked.connect(self._on_build_hab)
        hab_l.addWidget(self.hab_lbl)
        hab_l.addWidget(self.hab_btn)
        lay.addWidget(hab_box)

        gate_box = self.gate_box = QGroupBox("2. 지원 조건")
        gate_l = QVBoxLayout(gate_box)
        self.gate_hint = _label("섀클턴: 주민 + 이동 중 인원 기준")  # the base name lives in wrapping text, never in the title
        gate_l.addWidget(self.gate_hint)
        self.gate_lbls = {k: _label("", f"SettlementGate{k}") for k in ("HAB", "POWER", "LIFE", "FOOD", "FUNDS")}
        for w in self.gate_lbls.values():
            gate_l.addWidget(w)
        self.headroom_lbl = _label("", "SettlementHeadroom")
        gate_l.addWidget(self.headroom_lbl)
        self.warn_lbl = _label("", "SettlementStaffWarning")
        gate_l.addWidget(self.warn_lbl)
        lay.addWidget(gate_box)

        send_box = QGroupBox("3. 정착민 보내기")
        send_l = QVBoxLayout(send_box)
        send_l.addWidget(_label("실제 주민 · 실제 수송 경로"))
        row = _wrapping_form()
        self.origin_combo = QComboBox()
        self.prof_combo = QComboBox()
        for q, name in PROF_CHOICES:
            self.prof_combo.addItem(name, q)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 500)
        self.count_spin.setValue(200)
        row.addRow("출발지", _shrinkable(self.origin_combo))
        row.addRow("직업", _shrinkable(self.prof_combo))
        row.addRow("인원", self.count_spin)
        send_l.addLayout(row)
        self.route_lbl = _label("", "SettlementRoute")
        self.preview_lbl = _label("", "SettlementPreview")
        self.send_btn = QPushButton("정착민 보내기")
        self.send_btn.setObjectName("SettlementDispatch")
        self.send_btn.clicked.connect(self._on_dispatch)
        send_l.addWidget(self.route_lbl)
        send_l.addWidget(self.preview_lbl)
        send_l.addWidget(self.send_btn)
        lay.addWidget(send_box)
        for w in (self.origin_combo, self.prof_combo):
            w.currentIndexChanged.connect(self._refresh_preview)
        self.count_spin.valueChanged.connect(self._refresh_preview)

        voy_box = QGroupBox("4. 이동 기록")
        voy_l = QVBoxLayout(voy_box)
        voy_l.addWidget(_label("최근 20건"))
        self.voy_table = QTableWidget(0, 6)
        self.voy_table.setObjectName("SettlementVoyages")
        self.voy_table.setHorizontalHeaderLabels(["번호", "종류", "직업", "인원", "경로", "상태"])
        self.voy_table.setMinimumWidth(0)  # a narrow tab scrolls the table itself, never the whole tab
        self.voy_table.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.voy_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.voy_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)  # one movement at a time
        self.cancel_btn = QPushButton("선택 이동 취소 (출발 전) / 회항 (환승 대기 중)")
        self.cancel_btn.setObjectName("SettlementCancel")
        self.cancel_btn.setToolTip(self.cancel_btn.text())
        self.cancel_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)  # long label: shrink, never widen the tab
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.voy_table.currentCellChanged.connect(lambda *_a: self._refresh_cancel())
        self.voy_table.itemSelectionChanged.connect(self._refresh_cancel)  # also Ctrl+click off / clear: the current cell stays
        voy_l.addWidget(self.voy_table)
        voy_l.addWidget(self.cancel_btn)
        lay.addWidget(voy_box)

        back_box = self.back_box = QGroupBox("5. 귀환 · 철수")
        back_l = _wrapping_form(back_box)
        self.back_hint = _label("섀클턴 주민 → 소유국 지구 지역")  # the base name lives in wrapping text, not in the title
        back_l.addRow(self.back_hint)
        self.home_combo = QComboBox()
        self.back_prof_combo = QComboBox()
        for q, name in PROF_CHOICES:
            self.back_prof_combo.addItem(name, q)
        self.back_spin = QSpinBox()
        self.back_spin.setRange(1, 500)
        self.back_btn = QPushButton("귀환시키기")
        self.back_btn.setObjectName("SettlementWithdraw")
        self.back_btn.clicked.connect(self._on_withdraw)
        back_l.addRow("도착지", _shrinkable(self.home_combo))
        back_l.addRow("직업", _shrinkable(self.back_prof_combo))
        back_l.addRow("인원", self.back_spin)
        back_l.addRow(self.back_btn)
        lay.addWidget(back_box)
        for box in (hab_box, gate_box, send_box, voy_box, back_box):  # a group title is never wrapped: it must not set the tab's minimum width
            box.setMinimumWidth(0)
        self.back_lbl = _label("", "SettlementWithdrawPreview")
        lay.addWidget(self.back_lbl)
        for w in (self.home_combo, self.back_prof_combo):
            w.currentIndexChanged.connect(self._refresh_preview)
        self.back_spin.valueChanged.connect(self._refresh_preview)

        # ETS-M5C-PASSENGER-STALE-VIEW-R1: both passenger buttons as the build button: a press keeps the load generation it
        # began on until its release, and input that waited while a load replaced the game is dropped
        def shown() -> int | None:
            return None if self._view is None else int(self._view.timeline)

        self._send_guard = ConstructionPressGuard(self.send_btn, shown)
        self._back_guard = ConstructionPressGuard(self.back_btn, shown)
        self.send_btn.pressed.connect(self._send_guard.on_pressed)
        self.back_btn.pressed.connect(self._back_guard.on_pressed)
        self._passenger_gate = ReplacedViewGate(self, (self.send_btn, self.back_btn), shown)
        # ETS-M5C-VOYAGE-CANCEL-STALE-VIEW-R1: the same for choosing a movement and cancelling it (the table's clicks go to its
        # viewport, its keys to itself)
        self._cancel_guard = ConstructionPressGuard(self.cancel_btn, shown)
        self.cancel_btn.pressed.connect(self._cancel_guard.on_pressed)
        self._cancel_gate = ReplacedViewGate(self, (self.voy_table, self.voy_table.viewport(), self.cancel_btn), shown)

        self.rule_lbl = _label("", "SettlementRule")
        lay.addWidget(self.rule_lbl)
        lay.addStretch(1)

    # -------------------------------------------------------------------------------------------- view
    def update_view(self, view, player: int) -> None:
        self._view = view
        self._player = int(player)
        if view is None:
            return
        if self._timeline is not None and int(view.timeline) != self._timeline:
            self._reset_form()  # R2: another save was loaded: nothing filled or clicked on the old game carries over
            self._hab_gate.expect(int(view.timeline))
            self._passenger_gate.expect(int(view.timeline))
            self._cancel_gate.expect(int(view.timeline))
        self._timeline = int(view.timeline)
        if self._pending is not None and self._pending != (int(view.week), int(view.next_id)):
            self._pending = None
        self.title_lbl.setText(f"{view.title} — {view.site_name}")
        self.start_lbl.setText(view.start_text)
        self.gate_hint.setText(f"{view.site_ko}: 주민 + 이동 중 인원 기준")
        self.back_hint.setText(f"{view.site_ko} 주민 → 소유국 지구 지역")
        prof = ", ".join(f"{n} {c:,}" for n, c in view.residents_by_prof)
        self.status_lbl.setText(
            f"주민 {view.residents:,}명 ({prof}) · 고용 {view.employed:,}명 · 오는 중(출발 대기 포함) {view.inbound:,}명 · "
            f"이동 중 {view.in_transit:,}명 · 누적 도착 {view.arrived_total:,}명 · 누적 귀환 {view.returned_total:,}명")
        self.owner_lbl.setText("" if view.is_owner else
                               f"{view.site_ko} 소유국({view.owner_code})만 정착 명령을 내릴 수 있습니다. 조작국은 보기만 가능합니다")
        self.hab_lbl.setText(view.hab_text)
        self.hab_btn.setEnabled(bool(view.is_owner and view.hab_orderable and self._pending is None))
        for g in view.gates:
            lbl = self.gate_lbls.get(g.key)
            if lbl is not None:
                lbl.setText(("충족 ✓ " if g.ok else "부족 ✗ ") + f"[{g.title}] {g.text}")
        self.headroom_lbl.setText(f"지금 추가로 받을 수 있는 인원: 최대 {view.headroom:,}명")
        self.warn_lbl.setText("\n".join(view.warnings))
        self._sync_combo(self.origin_combo, view.origins)
        self._sync_combo(self.home_combo, view.origins)
        keep = self._selected_uid()  # the movement selected now (None when nothing is): remembered by UID, never by row number
        self.voy_table.blockSignals(True)
        self.voy_table.clearSelection()
        self.voy_table.setCurrentCell(-1, -1)
        self.voy_table.setRowCount(len(view.voyages))
        for i, v in enumerate(view.voyages):
            for j, val in enumerate((str(v.voyage_id), v.kind, v.profession, f"{v.n:,}", v.route_text, v.where_text)):
                item = QTableWidgetItem(val)
                if j == 0:
                    item.setData(256, int(v.voyage_id))
                    item.setData(257, bool(v.cancellable))
                self.voy_table.setItem(i, j, item)
        if keep is not None:  # the same UID, still listed and still eligible: select it again; otherwise nothing is selected
            row = next((i for i, v in enumerate(view.voyages) if int(v.voyage_id) == keep and bool(v.cancellable)), -1)
            if row >= 0:
                self.voy_table.selectRow(row)
        self.voy_table.blockSignals(False)
        self.rule_lbl.setText(view.rule_text)
        self._refresh_cancel()
        self._refresh_preview()
        self._hab_gate.arrived()
        self._passenger_gate.arrived()
        self._cancel_gate.arrived()

    def _reset_form(self) -> None:
        """R2: a successful load replaced the game: forget the waiting click, the chosen voyage and the typed values.
        R5: a press of the build button (M5C: and of the passenger and cancel buttons) still held from the old game is
        cancelled (its release clicks nothing).
        R6: it stays cancelled until released, even if the mouse moves off and back onto the button."""
        self._pending = None
        for guard in (self._hab_guard, self._send_guard, self._back_guard, self._cancel_guard):
            guard.cancel_held_press()
        self.voy_table.clearSelection()
        self.voy_table.setCurrentCell(-1, -1)
        self.voy_table.setRowCount(0)
        for combo in (self.origin_combo, self.home_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        for combo in (self.prof_combo, self.back_prof_combo):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.count_spin.blockSignals(True)
        self.count_spin.setValue(200)
        self.count_spin.blockSignals(False)
        self.back_spin.blockSignals(True)
        self.back_spin.setValue(1)
        self.back_spin.blockSignals(False)

    def _route_ok(self, region, back: bool) -> bool:
        v = self._view
        row = next((x for x in v.routes if int(x[0]) == int(region)), None)
        return bool(row is not None and (row[2] if back else row[1]))

    @staticmethod
    def _sync_combo(combo: QComboBox, items) -> None:
        cur = [(combo.itemData(i), combo.itemText(i)) for i in range(combo.count())]
        if cur == [(int(r), str(n)) for r, n in items]:
            return
        keep = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for r, n in items:
            combo.addItem(str(n), int(r))
        if keep is not None:
            idx = combo.findData(keep)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def preview_text(self) -> tuple[bool, str]:
        """(may send, why not) for the chosen origin, profession and count, from the view only."""
        v = self._view
        if v is None:
            return False, ""
        if not v.is_owner:
            return False, f"{v.site_ko} 소유국({v.owner_code})만 보낼 수 있습니다"
        if self._pending is not None:
            return False, "요청을 보냈습니다 — 다음 주 처리 결과를 기다리는 중"
        if v.send_block:  # the engine's own refusal of a NEW group (unexplored base); returns and cancels are not held back
            return False, f"보낼 수 없음 — {reason_text(v.send_block, v.site_ko)}"
        origin, prof, n = self.origin_combo.currentData(), self.prof_combo.currentData(), int(self.count_spin.value())
        if origin is None:
            return False, "출발할 소유국 지구 지역이 없습니다"
        if not self._route_ok(origin, back=False):  # the engine's M5B_NO_ROUTE, from the same route rule
            return False, f"보낼 수 없음 — 경로 없음: {reason_text('M5B_NO_ROUTE', v.site_ko)}"
        free = next((c for r, q, c in v.origin_people if r == int(origin) and q == int(prof)), 0)
        if free < n:
            return False, f"출발지 인원 부족: 보낼 수 있는 {self.prof_combo.currentText()} {free:,}명"
        bad = [g.text for g in v.gates if not g.ok]
        if bad:
            return False, "지원 조건 부족: " + " / ".join(bad)
        if n > v.headroom:
            return False, f"지원 조건 부족: 지금 추가로 받을 수 있는 인원은 최대 {v.headroom:,}명입니다(위 조건 참조)"
        return True, f"보낼 수 있음: {n:,}명 — 각 구간은 발사 창이 열리고 남은 수송량이 있을 때 출발합니다"

    def withdraw_text(self) -> tuple[bool, str]:
        """(may send home, why not) for the chosen home region, profession and count: withdraw_check's order."""
        v = self._view
        if v is None:
            return False, ""
        if not v.is_owner:
            return False, f"{v.site_ko} 소유국({v.owner_code})만 귀환시킬 수 있습니다"
        if self._pending is not None:
            return False, "요청을 보냈습니다 — 다음 주 처리 결과를 기다리는 중"
        home, prof, n = self.home_combo.currentData(), self.back_prof_combo.currentData(), int(self.back_spin.value())
        if home is None:
            return False, "돌아갈 소유국 지구 지역이 없습니다"
        if not self._route_ok(home, back=True):
            return False, f"귀환시킬 수 없음 — 경로 없음: {reason_text('M5B_NO_ROUTE', v.site_ko)}"
        free = next((c for q, c in v.site_people if q == int(prof)), 0)
        if free < n:
            return False, f"귀환시킬 수 없음 — {v.site_ko} {self.back_prof_combo.currentText()} 귀환 가능 {free:,}명"
        when = next((t for r, t in v.back_by_home if int(r) == int(home)), "")
        return True, f"귀환시킬 수 있음: {n:,}명" + (f" — {when}" if when else "")

    def _fit_margins(self) -> None:
        """Responsive margins: narrow tab (large font / small window) -> no side margins, so the body keeps its viewport."""
        for lay in (self._outer, self._body_lay):
            if not hasattr(lay, "_wide_margins"):
                lay._wide_margins = lay.contentsMargins()
            w = lay._wide_margins
            side = 0 if self.width() < NARROW_PX else None
            lay.setContentsMargins(w.left() if side is None else 0, w.top(), w.right() if side is None else 0, w.bottom())

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self._fit_margins()

    def _selected_uid(self) -> int | None:
        """UID of the one movement that is selected right now, else None (a current cell without a selection is not one)."""
        sm = self.voy_table.selectionModel()
        rows = sorted({i.row() for i in sm.selectedRows()}) if sm else []
        item = self.voy_table.item(rows[0], 0) if len(rows) == 1 else None
        return int(item.data(256)) if item is not None and item.data(256) is not None else None

    def _selected_cancellable(self) -> int | None:
        """UID of the ONE movement that is selected now and that the current view says may be cancelled or turned round, else
        None. The button and the command both read this, so no selection (cleared, Ctrl+click off) can never cancel anything."""
        v = self._view
        if v is None or not v.is_owner or self._pending is not None:
            return None
        uid = self._selected_uid()
        if uid is None:
            return None
        row = next((x for x in v.voyages if int(x.voyage_id) == uid), None)
        return uid if row is not None and bool(row.cancellable) else None

    def _refresh_cancel(self) -> None:
        """On only for a selected movement that can really be cancelled or turned round."""
        self.cancel_btn.setEnabled(self._selected_cancellable() is not None)

    def _refresh_preview(self) -> None:
        v = self._view
        if v is not None:
            origin = self.origin_combo.currentData()
            line = next((t for r, t in v.route_by_origin if origin is not None and r == int(origin)), "")
            self.route_lbl.setText("경로: " + (line or "없음"))
        ok, text = self.preview_text()
        self.preview_lbl.setText(text)
        self.send_btn.setEnabled(ok)
        ok_b, text_b = self.withdraw_text()
        self.back_lbl.setText(text_b)
        self.back_btn.setEnabled(ok_b)

    # ------------------------------------------------------------------------------------------ commands
    def _request_id(self) -> str:
        self._clicks += 1
        v = self._view
        return f"ui:w{int(v.week)}:v{int(v.next_id)}:{self._clicks}"

    def _mark_pending(self) -> None:
        v = self._view
        self._pending = (int(v.week), int(v.next_id))
        self.send_btn.setEnabled(False)
        self.back_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        self.hab_btn.setEnabled(False)
        self._refresh_preview()  # both forms now show "waiting" and keep their buttons off

    def _on_build_hab_pressed(self) -> None:
        # Space key or click(): the generation shown now. A mouse press keeps its press event's generation (R6)
        self._hab_guard.on_pressed()

    def _on_build_hab(self) -> None:
        press = self._hab_guard.take()
        v = self._view
        if v is None or not v.is_owner or not v.hab_orderable or self._pending is not None:
            return
        if press is not None and press != int(v.timeline):
            return  # R5: pressed on the game before a successful load, released on the loaded one: no order
        self.command_emitted.emit(BuildModuleCommand(country_id=self._player, site_id=int(v.site_region),
                                                     module_type_id=HAB_KEY, timeline=int(v.timeline)))
        self._mark_pending()

    def _pressed_on_another_game(self, guard: ConstructionPressGuard) -> bool:
        """M5C: the press this click ends began on a game that a successful load has since replaced."""
        press = guard.take()
        return press is not None and (self._view is None or press != int(self._view.timeline))

    def _on_dispatch(self) -> None:
        ok, _ = self.preview_text()
        if self._pressed_on_another_game(self._send_guard) or not ok:
            return
        self.command_emitted.emit(SettlementCommand(
            country_id=self._player, action="dispatch", region_id=int(self.origin_combo.currentData()),
            profession=int(self.prof_combo.currentData()), count=int(self.count_spin.value()),
            request_id=self._request_id(), timeline=int(self._view.timeline)))
        self._mark_pending()

    def _on_withdraw(self) -> None:
        ok, _ = self.withdraw_text()
        if self._pressed_on_another_game(self._back_guard) or not ok:
            return
        self.command_emitted.emit(SettlementCommand(
            country_id=self._player, action="withdraw", region_id=int(self.home_combo.currentData()),
            profession=int(self.back_prof_combo.currentData()), count=int(self.back_spin.value()),
            request_id=self._request_id(), timeline=int(self._view.timeline)))
        self._mark_pending()

    def _on_cancel(self) -> None:
        v = self._view
        uid = self._selected_cancellable()  # re-checked at the click: nothing selected, nothing sent
        if self._pressed_on_another_game(self._cancel_guard) or v is None or uid is None:
            return
        self.command_emitted.emit(SettlementCommand(country_id=self._player, action="cancel",
                                                    voyage_id=uid, request_id=self._request_id(),
                                                    timeline=int(v.timeline)))
        self._mark_pending()
