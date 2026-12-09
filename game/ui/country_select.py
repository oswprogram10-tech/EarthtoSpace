"""Country selection dialog for M2 2035 Great Powers."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)


class CountrySelectDialog(QDialog):
    """Select one of the 6 Great Powers from data/scenario_2035.json."""

    def __init__(self, scenario_path: str | Path = "data/scenario_2035.json", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SOLARIS 2035 — 플레이 국가 선택")
        self.resize(560, 420)
        self.selected_country_id: int = 0

        raw = json.loads(Path(scenario_path).read_text(encoding="utf-8"))
        self._countries = raw.get("countries", [])

        layout = QVBoxLayout(self)
        title = QLabel("2035년 태양계 우주 개척: 지휘할 강대국을 선택하십시오 (나머지 5개국은 계층형 AI 구동)")
        title.setObjectName("TitleAccent")
        title.setWordWrap(True)
        layout.addWidget(title)

        self._list = QListWidget()
        for idx, c in enumerate(self._countries):
            tag = c.get("tag", c.get("code", f"C{idx}"))
            name = c.get("name", tag)
            lp = c.get("launchpad_name", "")
            lat = c.get("launchpad_latitude", 0.0)
            mult = c.get("latitude_mult", 1.0)
            treas = float(c.get("treasury", 0.0))
            innov = float(c.get("innovation_per_week", 0.0))
            txt = (
                f"[{tag}] {name}  |  발사장: {lp} (위도 {lat:+.1f}°, 배율 {mult:.2f}x)\n"
                f"     초기 국고: ${treas:,.0f}   |   주간 연구력: {innov:.0f} pt/wk"
            )
            item = QListWidgetItem(txt)
            item.setData(256, idx)
            self._list.addItem(item)
        self._list.setCurrentRow(0)
        self._list.itemDoubleClicked.connect(self._accept_selected)
        layout.addWidget(self._list)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        start_btn = QPushButton("캠페인 시작")
        start_btn.setObjectName("PrimaryAction")
        start_btn.clicked.connect(self._accept_selected)
        btn_row.addWidget(start_btn)
        layout.addLayout(btn_row)

    def _accept_selected(self) -> None:
        item = self._list.currentItem()
        if item is not None:
            self.selected_country_id = int(item.data(256))
        self.accept()
