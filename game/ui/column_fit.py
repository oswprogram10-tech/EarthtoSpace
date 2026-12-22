"""Table columns that are never cut, by the table's own font metrics (UI-ACC R3).

``QHeaderView.ResizeToContents`` asked the style for a size hint that, for a multi-line or just-filled cell, came out at 65 x 50
logical pixels on Windows while the text needed 100 (the efficiency cell) or 160 (the technology progress cell). The width is
therefore computed here from the widest line of every cell of the column and of its header, in the font the table really
uses, plus the cell padding. The column keeps that width (the header mode is Fixed, so a user drag cannot cut the text again);
a window too small for all columns scrolls the table sideways (the table's own scroll bar, as needed): nothing is hidden and
nobody has to enlarge a panel. A floor in logical pixels can be given for a column whose text may come later.

Display only. It reads item texts and fonts; it changes no game value."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QHeaderView, QStyle, QTableWidget

CELL_PAD = 20  # logical px: the style's left/right cell margins and the focus frame, with room to spare
ROW_PAD = 8


def column_width(table: QTableWidget, col: int, floor: int = 0) -> int:
    fm = QFontMetrics(table.font())
    hm = QFontMetrics(table.horizontalHeader().font())
    need = 0
    for row in range(table.rowCount()):
        it = table.item(row, col)
        if it is not None:
            need = max(need, max((fm.horizontalAdvance(line) for line in it.text().split("\n")), default=0))
    hdr = table.horizontalHeaderItem(col)
    if hdr is not None:
        need = max(need, hm.horizontalAdvance(hdr.text()) + 8)  # the sort/indicator room
    style = table.style()
    pad = max(CELL_PAD, 2 * style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin) + 2 * style.pixelMetric(QStyle.PixelMetric.PM_HeaderMargin) + 8)
    return max(int(floor), need + pad)


def fit_column(table: QTableWidget, col: int, floor: int = 0) -> int:
    """Give ``col`` the width its widest line needs (at least ``floor``) and the rows the height of their most lines."""
    w = column_width(table, col, floor)
    hdr = table.horizontalHeader()
    hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
    hdr.resizeSection(col, w)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    fm = QFontMetrics(table.font())
    for row in range(table.rowCount()):
        it = table.item(row, col)
        lines = it.text().count("\n") + 1 if it is not None else 1
        need = lines * fm.lineSpacing() + ROW_PAD
        if table.rowHeight(row) < need:
            table.setRowHeight(row, need)
    return w


class _Refit(QObject):
    """Fits again when the table's font or style changes, or when it is shown (a different DPI or font scale)."""

    def __init__(self, table: QTableWidget, cols: dict[int, int]) -> None:
        super().__init__(table)
        self._table, self._cols, self._busy = table, cols, False
        table.installEventFilter(self)

    def refit(self) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            for col, floor in self._cols.items():
                fit_column(self._table, col, floor)
        finally:
            self._busy = False

    def eventFilter(self, obj, ev) -> bool:  # noqa: N802 (Qt)
        if ev.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange, QEvent.Type.Show, QEvent.Type.PolishRequest):
            self.refit()
        return False


def keep_columns_fitted(table: QTableWidget, cols: dict[int, int]) -> _Refit:
    """``cols``: column -> floor in logical px. Returns the refit helper; call ``.refit()`` after the table is filled."""
    r = _Refit(table, cols)
    table._column_fit = r  # kept alive with the table
    return r
