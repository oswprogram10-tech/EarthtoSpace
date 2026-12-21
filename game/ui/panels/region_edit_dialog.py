"""M4-1-REGION-EDIT-01: dialogs to split one of the player's land regions and to rename a region.

The dialogs only collect the player's choice and build a command. They never touch the simulation: the
command goes out through ``command_ready`` (-> SimWorker.enqueue_command), and the engine decides.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from game.core.commands import RenameRegionCommand, SplitRegionCommand
from game.geo import region_edit

_UID_ROLE = int(Qt.ItemDataRole.UserRole)


def reason_text(code: str, detail: str = "") -> str:
    """Korean text for a refusal code (the engine rejects with ``REGION_EDIT_<code>``)."""
    code = code[len("REGION_EDIT_"):] if code.startswith("REGION_EDIT_") else code
    base = region_edit.REASON_TEXT_KO.get(code, code)
    return f"{base} ({detail})" if detail else base


def _name_problem(raw: str) -> str:
    """Pre-check of a typed name with the shared rule. Empty input is fine for split (= default name)."""
    if not raw.strip():
        return ""
    try:
        _, verdict = region_edit.normalize_region_name(raw)
    except NotImplementedError:
        return ""
    return "" if verdict.ok else reason_text(verdict.code, verdict.detail)


class SplitRegionDialog(QDialog):
    """Pick provinces to split off (checklist or map click) and name the two regions. Non-modal so the map
    stays clickable."""

    command_ready = Signal(object)

    def __init__(
        self,
        country_id: int,
        region_uid: int,
        region_name: str,
        provinces: Sequence[tuple[int, str]],
        parent: QWidget | None = None,
        timeline: int = -1,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"주 분할 — {region_name}")
        self._timeline = int(timeline)  # ETS-M45-R7-LOAD-BOUNDARY: the screen's load generation, put into the command
        self.setModal(False)
        self._country_id = int(country_id)
        self._region_uid = int(region_uid)
        # Everything the region held when this dialog opened (stale-selection check, decision 2).
        self._expected = tuple(int(u) for u, _ in provinces)

        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"'{region_name}'에서 떼어 낼 프로빈스를 고르세요. 지도에서 프로빈스를 눌러도 선택됩니다."))
        self._list = QListWidget()
        for uid, name in provinces:
            it = QListWidgetItem(f"{name} (#{int(uid)})")
            it.setData(_UID_ROLE, int(uid))
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked)
            self._list.addItem(it)
        self._list.itemChanged.connect(lambda _it: self._refresh())
        root.addWidget(self._list, 1)

        form = QFormLayout()
        self._parent_name = QLineEdit()
        self._parent_name.setPlaceholderText("비우면 지금 이름 유지")
        self._new_name = QLineEdit()
        self._new_name.setPlaceholderText("비우면 자동 이름")
        self._parent_name.textChanged.connect(lambda _t: self._refresh())
        self._new_name.textChanged.connect(lambda _t: self._refresh())
        form.addRow("원래 주 이름", self._parent_name)
        form.addRow("새 주 이름", self._new_name)
        root.addLayout(form)

        self._msg = QLabel("")
        self._msg.setWordWrap(True)
        root.addWidget(self._msg)

        row = QHBoxLayout()
        self._run = QPushButton("분할 실행")
        self._run.setObjectName("PrimaryAction")
        self._run.clicked.connect(self._on_run)
        cancel = QPushButton("취소")
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self._run)
        row.addWidget(cancel)
        root.addLayout(row)
        self._refresh()

    # --- selection -----------------------------------------------------------------------------
    @property
    def region_uid(self) -> int:
        return self._region_uid

    @property
    def expected_province_uids(self) -> tuple[int, ...]:
        return self._expected

    def selected_uids(self) -> tuple[int, ...]:
        out = []
        for i in range(self._list.count()):
            it = self._list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                out.append(int(it.data(_UID_ROLE)))
        return tuple(out)

    def _item_of(self, uid: int) -> QListWidgetItem | None:
        for i in range(self._list.count()):
            it = self._list.item(i)
            if int(it.data(_UID_ROLE)) == int(uid):
                return it
        return None

    def toggle_province(self, uid: int) -> bool:
        """Map picking: flip one province. False if the province is not in this region's list."""
        it = self._item_of(uid)
        if it is None:
            return False
        it.setCheckState(
            Qt.CheckState.Unchecked if it.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked
        )
        return True

    def set_names(self, parent_name: str = "", new_name: str = "") -> None:
        self._parent_name.setText(parent_name)
        self._new_name.setText(new_name)

    # --- state ---------------------------------------------------------------------------------
    def block_reason(self) -> str:
        n, total = len(self.selected_uids()), len(self._expected)
        if n == 0:
            return region_edit.REASON_TEXT_KO[region_edit.EMPTY_SELECTION]
        if n >= total:
            return region_edit.REASON_TEXT_KO[region_edit.WHOLE_REGION]
        return ""

    def _refresh(self) -> None:
        reason = self.block_reason()
        warn = _name_problem(self._parent_name.text()) or _name_problem(self._new_name.text())
        n = len(self.selected_uids())
        info = f"선택 {n} / 전체 {len(self._expected)}"
        self._run.setEnabled(not reason)
        self._msg.setText(" · ".join(x for x in (info, reason, warn) if x))

    @property
    def message(self) -> str:
        return self._msg.text()

    @property
    def run_enabled(self) -> bool:
        return self._run.isEnabled()

    def build_command(self) -> SplitRegionCommand:
        return SplitRegionCommand(
            country_id=self._country_id,
            region_uid=self._region_uid,
            province_uids=self.selected_uids(),
            expected_province_uids=self._expected,
            new_region_name=self._new_name.text(),
            parent_region_name=self._parent_name.text(),
            timeline=self._timeline,
        )

    def _on_run(self) -> None:
        if self.block_reason():
            return
        self.command_ready.emit(self.build_command())
        self.accept()


class RenameRegionDialog(QDialog):
    """Change the display name of one region."""

    command_ready = Signal(object)

    def __init__(
        self, country_id: int, region_uid: int, current_name: str, parent: QWidget | None = None,
        timeline: int = -1,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"이름 변경 — {current_name}")
        self._timeline = int(timeline)  # ETS-M45-R7-LOAD-BOUNDARY: the screen's load generation, put into the command
        self._country_id = int(country_id)
        self._region_uid = int(region_uid)
        self._current = str(current_name)
        root = QVBoxLayout(self)
        root.addWidget(QLabel(f"현재 이름: {current_name}"))
        self._edit = QLineEdit(current_name)
        self._edit.textChanged.connect(lambda _t: self._refresh())
        root.addWidget(self._edit)
        self._msg = QLabel("")
        self._msg.setWordWrap(True)
        root.addWidget(self._msg)
        row = QHBoxLayout()
        self._run = QPushButton("이름 변경")
        self._run.setObjectName("PrimaryAction")
        self._run.clicked.connect(self._on_run)
        cancel = QPushButton("취소")
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self._run)
        row.addWidget(cancel)
        root.addLayout(row)
        self._refresh()

    def set_name(self, text: str) -> None:
        self._edit.setText(text)

    @property
    def message(self) -> str:
        return self._msg.text()

    @property
    def run_enabled(self) -> bool:
        return self._run.isEnabled()

    def _refresh(self) -> None:
        raw = self._edit.text()
        if not raw.strip():
            self._run.setEnabled(False)
            self._msg.setText(region_edit.REASON_TEXT_KO[region_edit.BAD_NAME])
            return
        problem = _name_problem(raw)
        self._run.setEnabled(raw != self._current and not problem)
        self._msg.setText(problem or ("" if raw != self._current else "지금 이름과 같습니다."))

    def build_command(self) -> RenameRegionCommand:
        return RenameRegionCommand(
            country_id=self._country_id,
            region_uid=self._region_uid,
            new_name=self._edit.text(),
            expected_name=self._current,
            timeline=self._timeline,
        )

    def _on_run(self) -> None:
        if not self._run.isEnabled():
            return
        self.command_ready.emit(self.build_command())
        self.accept()


ProvinceNamer = Callable[[int], str]
