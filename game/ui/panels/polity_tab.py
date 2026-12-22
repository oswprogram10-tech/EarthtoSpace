"""ETS-M5C-POLITY-FOUNDATION-R1: the "기업·연방·노동권" tab of the politics screen.

Read-only: it shows ``StateDiff.polity`` (game.politics.polity_foundation.PolityView) and has no button and no command.
The politics screen creates it only when the preview is switched on (ETS_M5C_POLITY_FOUNDATION=1).
"""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QLabel, QTextBrowser, QVBoxLayout, QWidget

from game.politics import polity_foundation as _polity


class PolityTab(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._view = None
        self._shown = ("", "")  # (page, html) on screen: an unchanged week must not move the reader's scroll position
        lay = QVBoxLayout(self)
        self.banner_lbl = QLabel(_polity.BANNER)
        self.banner_lbl.setObjectName("PolityBanner")
        self.banner_lbl.setWordWrap(True)
        self.page_combo = QComboBox()
        self.page_combo.setObjectName("PolityPage")
        for key, title in _polity.PAGES:
            self.page_combo.addItem(title, key)
        self.page_combo.currentIndexChanged.connect(lambda _i: self._render())
        self.body = QTextBrowser()
        self.body.setObjectName("PolityBody")
        self.body.setOpenLinks(False)
        lay.addWidget(self.banner_lbl)
        lay.addWidget(self.page_combo)
        lay.addWidget(self.body, 1)

    def update_view(self, view) -> None:
        self._view = view
        self._render()

    def _render(self) -> None:
        page = str(self.page_combo.currentData())
        try:
            text = _polity.page_html(self._view, page)
        except Exception as exc:  # noqa: BLE001 - a preview must never take the politics screen down
            text = f"<p>화면을 만들지 못했습니다 ({type(exc).__name__}). 게임 진행에는 영향이 없습니다.</p>"
        if (page, text) == self._shown:
            return
        bar = self.body.verticalScrollBar()
        pos = bar.value() if page == self._shown[0] else 0
        self._shown = (page, text)
        self.body.setHtml(text)
        bar.setValue(pos)
