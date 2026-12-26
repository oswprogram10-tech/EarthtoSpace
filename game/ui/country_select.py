"""Country and scenario selection dialog: 2035, 1957 space race and the M4-2 1836 earth-map scenario."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from game.content.scenarios import DEFAULT_FILE, offered


class CountrySelectDialog(QDialog):
    """Select scenario (2035 / 1957) and one of the 6 Great Powers."""

    def __init__(self, scenario_path: str | Path = DEFAULT_FILE, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("SOLARIS — 시나리오 · 플레이 국가 선택")
        self.resize(580, 480)
        self.selected_country_id: int = 0
        self.selected_scenario_path: Path = Path(scenario_path)
        self.enable_m3: bool = False
        # ETS-M5B: "" for every normal start; the settlement test start ("m5b_settlement_uncrewed") only when it is
        # offered (ETS_M5B_SETTLEMENT=1) and chosen. It loads the normal 2035 file and changes Shackleton at load time.
        # "m5b_arcadia_passengers" (same flag): the unchanged 2035 start plus Arcadia passenger orders.
        self.selected_start_variant: str = ""

        layout = QVBoxLayout(self)
        title = QLabel("시작 시나리오와 지휘할 강대국을 선택하십시오 (나머지 국가는 계층형 AI 구동)")
        title.setObjectName("TitleAccent")
        title.setWordWrap(True)
        layout.addWidget(title)

        scen_row = QHBoxLayout()
        scen_row.addWidget(QLabel("시나리오:"))
        self._scen_combo = QComboBox()
        for choice in offered(Path(scenario_path).parent):
            self._scen_combo.addItem(choice.label, str(choice.path))
            if choice.variant:
                self._scen_combo.setItemData(self._scen_combo.count() - 1, choice.variant, 257)
        if self._scen_combo.count() == 0:
            self._scen_combo.addItem(str(scenario_path), str(scenario_path))
        self._scen_combo.currentIndexChanged.connect(self._on_scenario_changed)
        scen_row.addWidget(self._scen_combo, 1)
        layout.addLayout(scen_row)

        self._m3_chk = QCheckBox("M3 확장 규칙 활성화 (7대 이해집단 · 5대 법률 · 식민지 독립 2축 · 적도 조차)")
        self._m3_chk.toggled.connect(self._on_m3_toggled)
        layout.addWidget(self._m3_chk)

        self._list = QListWidget()
        self._list.itemDoubleClicked.connect(self._accept_selected)
        layout.addWidget(self._list)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        start_btn = QPushButton("캠페인 시작")
        start_btn.setObjectName("PrimaryAction")
        start_btn.clicked.connect(self._accept_selected)
        btn_row.addWidget(start_btn)
        layout.addLayout(btn_row)

        # Match initial passed path
        for i in range(self._scen_combo.count()):
            if Path(self._scen_combo.itemData(i)).name == Path(scenario_path).name:
                self._scen_combo.setCurrentIndex(i)
                break
        self._load_country_list()

    def _on_m3_toggled(self, checked: bool) -> None:
        self.enable_m3 = bool(checked)

    def _on_scenario_changed(self) -> None:
        self.selected_scenario_path = Path(str(self._scen_combo.currentData()))
        variant = self._scen_combo.itemData(self._scen_combo.currentIndex(), 257)
        self.selected_start_variant = str(variant) if variant else ""
        self._load_country_list()

    def _load_country_list(self) -> None:
        raw = json.loads(self.selected_scenario_path.read_text(encoding="utf-8"))
        countries = raw.get("countries", [])
        m3_default = bool(
            raw.get("m3_mode", False)
            or raw.get("m3_politics_enabled", False)
            or raw.get("m3_independence_enabled", False)
        )
        self._m3_chk.setChecked(m3_default)
        self.enable_m3 = m3_default

        self._list.clear()
        only = None
        if self.selected_start_variant:
            # M5-B settlement test start: only Shackleton's owner can play it (the other countries keep their AI)
            from game.space.settlement import site_of_variant  # Shackleton's (or Arcadia's) owner

            code = site_of_variant(self.selected_start_variant).code
            only = next((r.get("owner_country") for r in raw.get("regions", []) if r.get("code") == code), None)
        for idx, c in enumerate(countries):
            if only is not None and c.get("code", c.get("tag")) != only:
                continue
            tag = c.get("tag", c.get("code", f"C{idx}"))
            name = c.get("name", tag)
            lp = c.get("launchpad_name", "")
            lat = c.get("launchpad_latitude", 0.0)
            mult = c.get("latitude_mult", 1.0)
            treas = float(c.get("treasury", 0.0))
            innov = float(c.get("innovation_per_week", 0.0))
            rel = float(c.get("rocket_reliability", 0.85)) * 100.0
            if lp:
                txt = (
                    f"[{tag}] {name}  |  발사장: {lp} (위도 {lat:+.1f}°, 배율 {mult:.2f}x)\n"
                    f"     초기 국고: ${treas:,.0f}   |   연구력: {innov:.0f} pt/wk   |   기본 신뢰도: {rel:.0f}%"
                )
            else:  # pre-space scenarios (1836): no launch pad yet
                n_states = sum(1 for r in raw.get("regions", []) if r.get("owner_country") == c.get("code"))
                txt = f"[{tag}] {name}  |  주 {n_states}개\n     초기 국고: ${treas:,.0f}   |   연구력: {innov:.0f} pt/wk"
            item = QListWidgetItem(txt)
            item.setData(256, idx)
            self._list.addItem(item)
        if self._list.count() > 0:
            self._list.setCurrentRow(0)

    def _accept_selected(self) -> None:
        item = self._list.currentItem()
        if item is not None:
            self.selected_country_id = int(item.data(256))
        self.accept()
