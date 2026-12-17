"""One optional command on the stock campaign window. No body imports at startup."""

from pathlib import Path

from game.renderer.picking import VIEW_LAYER_SOLAR
from game.ui.scenario_meta import FLAG_EXPLORED

ROOT = Path(__file__).resolve().parents[2]
CATALOG = ROOT / "assets/maps/surfaces.json"
BODIES = {
    "moon": "달",
    "mercury": "수성",
    "venus": "금성",
    "mars": "화성",
    "vesta": "베스타",
    "psyche": "프시케",
    "bennu": "베누",
    "ryugu": "류구",
    "apophis": "아포피스",
}


def allowed(w, key=None):
    if w.current_diff is None or not w.layer_unlocked(VIEW_LAYER_SOLAR):
        return False
    if w.region_inspector.split_dialog is not None:
        return False
    if key == "mars":
        f = w.current_diff.render_frame
        return "mars_arcadia" in f.node_codes and bool(
            int(f.node_flags[f.node_codes.index("mars_arcadia")]) & FLAG_EXPLORED
        )
    return True


def install(win):
    if hasattr(win, "surface_action"):
        return win.surface_action
    action = win.menuBar().addAction("천체 지표")
    action.setObjectName("surface_hub")
    action.setShortcut("F8")
    action.setToolTip("천체 지표 열기 · F8")
    win.surface_action = action

    def enter():
        if not allowed(win):
            win._lbl_status.setText("천체 지표는 태양계 해금 후 주 분할 편집을 닫고 열 수 있습니다.")
            return
        try:
            from .dialog import Atlas

            panel = win.findChild(Atlas)
            if panel is None:
                panel = Atlas(win)
                panel.open()
            else:
                panel.raise_()
                panel.activateWindow()
        except Exception as exc:
            win._lbl_status.setText("천체 지표 로드 오류 · " + str(exc))

    action.triggered.connect(enter)
    return action
