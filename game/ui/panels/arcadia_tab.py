"""ETS-M5B-ARCADIA-R1: the "화성 보급(시험)" tab of the region window (opt-in, ETS_M5B_ARCADIA_FLOW=1).

Read-only: it shows ``StateDiff.arcadia`` (game.space.arcadia_flow.ArcadiaView) while the 2035 Arcadia base is the
selected region and sends no command. The region window owns the tab; OFF, ``attach`` returns None and no tab exists.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QScrollArea, QTabWidget, QVBoxLayout, QWidget

from game.space import arcadia_flow as _flow


class ArcadiaTab(QScrollArea):
    def __init__(self, tabs: QTabWidget) -> None:
        super().__init__()
        self.setObjectName("ArcadiaScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        self._lbl = QLabel("")
        self._lbl.setObjectName("ArcadiaFlow")
        self._lbl.setTextFormat(Qt.TextFormat.RichText)
        self._lbl.setWordWrap(True)
        self._lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._lbl)
        lay.addStretch(1)
        self.setWidget(inner)
        self._tabs = tabs
        self._index = tabs.addTab(self, _flow.TAB_TITLE)
        tabs.setTabVisible(self._index, False)

    def render(self, diff, region_code: str) -> None:
        """Show the base's view while the base is selected; hidden and emptied everywhere else."""
        view = getattr(diff, "arcadia", None) if diff is not None else None
        show = view is not None and region_code == _flow.BASE_CODE
        self._tabs.setTabVisible(self._index, show)
        self._lbl.setText(_flow.panel_html(view) if show else "")

    def hide_tab(self) -> None:
        self._tabs.setTabVisible(self._index, False)

    @property
    def shown(self) -> bool:
        return self._tabs.isTabVisible(self._index)

    def text(self) -> str:
        return self._lbl.text()

    def bring_to_front(self) -> bool:
        if not self.shown:
            return False
        self._tabs.setCurrentIndex(self._index)
        return True


def attach(tabs: QTabWidget) -> ArcadiaTab | None:
    return ArcadiaTab(tabs) if _flow.enabled() else None
