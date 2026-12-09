"""Aerospace Telemetry Dark Navy / Cyan / Amber QSS theme (Master Plan Ch. 9.4)."""

AEROSPACE_TELEMETRY_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #080E1A;
    color: #E2E8F0;
    font-family: "Malgun Gothic", "Segoe UI", sans-serif;
    font-size: 12px;
}

QFrame#TopBar, QFrame#LeftRail, QFrame#RightOutliner, QFrame#PanelHost, QFrame#LensOverlay {
    background-color: #0F172A;
    border: 1px solid #1E293B;
    border-radius: 6px;
}

QLabel#TitleAccent {
    color: #38BDF8;
    font-weight: 700;
    font-size: 13px;
}

QLabel#AlertCritical {
    background-color: #7F1D1D;
    color: #FECACA;
    border: 1px solid #EF4444;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 700;
}

QLabel#AlertNominal {
    background-color: #064E3B;
    color: #A7F3D0;
    border: 1px solid #10B981;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
}

QPushButton {
    background-color: #1E293B;
    color: #E2E8F0;
    border: 1px solid #334155;
    border-radius: 4px;
    padding: 5px 10px;
}

QPushButton:hover {
    background-color: #1E3A5F;
    border-color: #38BDF8;
}

QPushButton:checked, QPushButton#PrimaryAction {
    background-color: #0284C7;
    color: #F8FAFC;
    border-color: #38BDF8;
    font-weight: 700;
}

QPushButton:disabled, QPushButton#PrimaryAction:disabled {
    background-color: #0F172A;
    color: #475569;
    border-color: #1E293B;
}

QTabWidget::pane {
    border: 1px solid #1E293B;
    background-color: #0B1324;
    border-radius: 4px;
}

QTabBar::tab {
    background-color: #1E293B;
    color: #94A3B8;
    padding: 6px 12px;
    margin-right: 2px;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
}

QTabBar::tab:selected {
    background-color: #0284C7;
    color: #F8FAFC;
    font-weight: 700;
}

QTableWidget, QListWidget {
    background-color: #0B1324;
    alternate-background-color: #0F172A;
    gridline-color: #1E293B;
    border: 1px solid #1E293B;
    border-radius: 4px;
}

QHeaderView::section {
    background-color: #1E293B;
    color: #38BDF8;
    padding: 4px;
    border: 1px solid #0F172A;
    font-weight: 700;
}

QComboBox, QSpinBox {
    background-color: #1E293B;
    color: #F1F5F9;
    border: 1px solid #334155;
    border-radius: 4px;
    padding: 4px 8px;
}

QProgressBar {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 4px;
    text-align: center;
    color: #F8FAFC;
    min-height: 16px;
}

QProgressBar::chunk {
    background-color: #38BDF8;
    border-radius: 3px;
}

QProgressBar#AlertWarn::chunk {
    background-color: #F59E0B;
}

QProgressBar#AlertDanger::chunk {
    background-color: #EF4444;
}

QGroupBox {
    border: 1px solid #1E293B;
    border-radius: 5px;
    margin-top: 8px;
    padding-top: 8px;
    font-weight: 700;
    color: #38BDF8;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 4px;
}
"""
