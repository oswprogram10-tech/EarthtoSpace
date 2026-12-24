"""ETS-M5C-D04-SETTLEMENT-A: the window to sign or end oxygen / water supply contracts (opt-in test setting).

It only collects what the player types and sends a command (-> SimWorker.enqueue_command); the engine decides. No field
has a preset or suggested value: price, quantity, budget and weeks have no approved default.

R2: a press orders only what was on screen when it began. The base, the load generation and the contract (or the plant and
the typed values) are kept with the press; if any of them changes before the release, the press is cancelled for good. A
chosen contract or plant that leaves the list is never replaced by another one: the player chooses again.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
                               QWidget)

from game.core.commands import DeliveryContractCommand
from game.economy.delivery_settlement import OK, R_VALUES, REASON_KO, BaseView, _values_ok
from game.ui.construction_press import ConstructionPressGuard


def _number(text: str) -> float | None:
    try:
        return float(text.strip().replace(",", ""))
    except ValueError:
        return None


class _TargetPress(ConstructionPressGuard):
    """The guard of the construction buttons with the whole target of the press in place of its load generation."""

    def changed(self) -> bool:
        """The target is not the one of the press that is held now: cancel that press until its physical release."""
        held = (self.mouse_held and not self.cancelled) or self._button.isDown()
        if not held or self._press_generation == self._current():
            return False
        self.cancel_held_press()
        return True

    def on_its_target(self) -> bool:
        """This click began on what is on screen now (asked once a click)."""
        began = self.take()
        return began is not None and began == self._current()


class DeliveryContractDialog(QDialog):
    command_ready = Signal(object)

    def __init__(self, country_id: int, region_name: str, view: BaseView, parent: QWidget | None = None,
                 timeline: int = -1) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"공급 계약 — {region_name}")
        self.setModal(False)
        self._country_id, self._timeline, self._view = int(country_id), int(timeline), view
        self._notice = ""  # why a press was cancelled or a choice is gone; until the player's next own change

        root = QVBoxLayout(self)
        intro = QLabel("산소·정제수를 주민이 실제로 받은 만큼만, 계약 단가로 국고에서 설비에 지급합니다. "
                       "값은 모두 직접 정합니다. 지정 예산은 지급 한도이며 국고에서 미리 빠지지 않습니다.")
        intro.setWordWrap(True)
        root.addWidget(intro)
        form = QFormLayout()
        self.plant = QComboBox()
        self.plant.setPlaceholderText("설비를 고르세요")
        self.price, self.qty, self.budget, self.weeks = (QLineEdit() for _ in range(4))
        form.addRow("재화와 설비", self.plant)
        form.addRow("계약 단가 (1단위)", self.price)
        form.addRow("계약 수량 한도 (단위)", self.qty)
        form.addRow("지정 예산", self.budget)
        form.addRow("기간 (주)", self.weeks)
        root.addLayout(form)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.message.setFixedHeight(self.message.fontMetrics().lineSpacing() * 3 + 4)  # longer texts move no button
        root.addWidget(self.message)
        self.sign_button = QPushButton("계약 맺기")
        self.sign_button.setObjectName("PrimaryAction")
        self.sign_button.clicked.connect(self._on_sign)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.sign_button)
        root.addLayout(row)

        self.contract = QComboBox()
        self.contract.setPlaceholderText("끝낼 계약을 고르세요")
        self.end_button = QPushButton("계약 끝내기")
        self.end_button.clicked.connect(self._on_end)
        row = QHBoxLayout()
        row.addWidget(self.contract, 1)
        row.addWidget(self.end_button)
        root.addLayout(row)
        close = QPushButton("닫기")
        close.clicked.connect(self.reject)
        root.addWidget(close)

        for w in (self.price, self.qty, self.budget, self.weeks):
            w.textChanged.connect(lambda _t: self._on_own_change())
        self._lost = {self.plant: False, self.contract: False}  # its chosen row left the list; not chosen again yet
        for box in self._lost:
            box.currentIndexChanged.connect(lambda _i, b=box: self._on_own_change(b))
        self._sign_press = _TargetPress(self.sign_button, self._sign_target)
        self._end_press = _TargetPress(self.end_button, self._end_target)
        self.sign_button.pressed.connect(self._sign_press.on_pressed)
        self.end_button.pressed.connect(self._end_press.on_pressed)
        self.update_view(view)

    @property
    def region_uid(self) -> int:
        return self._view.region_uid

    def _sign_target(self) -> tuple:
        return (self._timeline, self._view.region_uid, self.plant.currentData(), self._values())

    def _end_target(self) -> tuple:
        return (self._timeline, self._view.region_uid, self.contract.currentData())

    def _on_own_change(self, box: QComboBox | None = None) -> None:
        self._notice = ""
        if box is not None:
            self._lost[box] = False
        self._refresh()

    def update_view(self, view: BaseView) -> None:
        """Take the new week's facts; what the player typed and chose stays. A chosen row that is gone leaves no choice."""
        self._view = view
        for box, rows in ((self.plant, [(o.label, (o.plant_uid, o.good)) for o in view.options]),
                          (self.contract, [(c.title, c.id) for c in view.contracts if c.can_end])):
            if [box.itemData(i) for i in range(box.count())] == [d for _t, d in rows]:
                continue
            keep, gone, first = box.currentData(), box.currentText(), box.count() == 0 and not self._lost[box]
            box.hidePopup()  # an open list would take the click for the row that is there now
            box.blockSignals(True)
            box.clear()
            for text, data in rows:
                box.addItem(text, data)
            at = next((i for i, (_t, d) in enumerate(rows) if d == keep), 0 if rows and first else -1)
            box.setCurrentIndex(at)
            box.blockSignals(False)
            if keep is not None and at < 0:
                self._lost[box] = True
                self._notice = (f"고른 {'설비' if box is self.plant else '계약'}({gone})이(가) 목록에서 빠졌습니다. "
                                "다른 것으로 대신 고르지 않습니다. 필요하면 다시 고르세요.")
        self._refresh()

    def _values(self) -> tuple | None:
        price, qty, budget, weeks = (_number(w.text()) for w in (self.price, self.qty, self.budget, self.weeks))
        if None in (price, qty, budget, weeks) or weeks != weeks or weeks in (float("inf"), float("-inf")) \
                or weeks != int(weeks) or not _values_ok(price, qty, budget, int(weeks)):
            return None
        return price, qty, budget, int(weeks)

    def _refresh(self) -> None:
        if (self._sign_press.changed() | self._end_press.changed()) and not self._notice:
            self._notice = "누르는 동안 대상이나 값이 바뀌어 취소했습니다. 확인하고 다시 누르세요."
        i = self.plant.currentIndex()
        block = self._view.options[i].block if 0 <= i < len(self._view.options) else "M5C_PLANT"
        values = self._values()
        typed = any(w.text().strip() for w in (self.price, self.qty, self.budget, self.weeks))
        if block != OK:
            self.message.setText(REASON_KO[block])
        elif values is None:
            self.message.setText(REASON_KO[R_VALUES] if typed else "네 값을 모두 입력하세요. 정해진 기본값은 없습니다.")
        else:
            self.message.setText(f"최대 지급액: {min(values[0] * values[1], values[2]):,.2f}")
        if self._notice:
            self.message.setText(self._notice)
        self.sign_button.setEnabled(block == OK and values is not None)
        self.end_button.setEnabled(self.contract.currentData() is not None)

    def cancel_for_load(self) -> None:
        """Another save replaced the game: nothing pressed or typed here goes on, and the window closes."""
        self._sign_press.cancel_held_press()
        self._end_press.cancel_held_press()
        self.sign_button.setEnabled(False)
        self.end_button.setEnabled(False)
        self.close()

    def _on_sign(self) -> None:
        values, data = self._values(), self.plant.currentData()
        if not self._sign_press.on_its_target() or values is None or data is None:
            return
        self.command_ready.emit(DeliveryContractCommand(
            country_id=self._country_id, action="sign", region_uid=self._view.region_uid, plant_uid=int(data[0]),
            good_id=int(data[1]), unit_price=values[0], qty_limit=values[1], budget=values[2], weeks=values[3],
            timeline=self._timeline))
        self.sign_button.setEnabled(False)  # until the next week answers: one press is one order
        self._notice = ""
        self.message.setText("보냈습니다. 다음 주에 적용됩니다.")

    def _on_end(self) -> None:
        if not self._end_press.on_its_target() or self.contract.currentData() is None:
            return
        self.command_ready.emit(DeliveryContractCommand(
            country_id=self._country_id, action="end", region_uid=self._view.region_uid,
            contract_id=int(self.contract.currentData()), timeline=self._timeline))
        self.end_button.setEnabled(False)
        self._notice = ""
        self.message.setText("보냈습니다. 다음 주에 적용됩니다.")
