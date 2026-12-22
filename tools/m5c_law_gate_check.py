"""ETS-M5C-APPROVED-ERA-COMMAND-GATE-R1: does the screen, the AI, the command and the enactment agree about the
terraforming law? (read-only check, for Windows review and for the #43 coexistence check)

For each start (1836, 1957, 2035) and each country:
  list      the law appears in that country's law list on the screen data (StateDiff)
  panel     the real politics panel offers it in its law combo box (Qt offscreen; skipped without PySide6)
  gate      the validator's answer (None = may start)
  ai        the AI's snapshot gets the same answer
  command   a StartLawCommand for it is accepted (fresh game, one week); rejection is that first week's refusal code
            (its Korean text as the player reads it, and the design basis kept for diagnostics), recorded right
            after the week, before any later week clears the list
  enacted   slots 5 and 36 are (1, 2) three weeks later
Exit code 0 when, in every row, list == panel == ai-allowed == command == enacted == (gate is None), and the expected
answer per start holds (1836 refused, 1957 and 2035 allowed).

    .venv\\Scripts\\python tools/m5c_law_gate_check.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from game.core.commands import StartLawCommand  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.state_diff import build_state_diff  # noqa: E402
from game.politics import law_gate  # noqa: E402

TERRA = "law.env_terraforming"
EXPECT = {"scenario_1836": False, "scenario_1957": True, "scenario_2035": True}


def _panel():
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        from game.ui.panels.politics_panel import PoliticsPanel

        return PoliticsPanel()
    except Exception:  # noqa: BLE001 - no Qt here: the panel column is left out
        return None


def rows(name: str, panel) -> list[dict]:
    out = []
    base = SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)
    for c in range(int(base.state.country_id.shape[0])):
        diff = build_state_diff(base, player_country_id=c)
        listed = any(o.option_id == TERRA for g in diff.politics.law_groups for o in g.options)
        shown = None
        if panel is not None:
            panel.update_state(diff)
            box = panel._law_option_combo
            shown = any(box.itemData(i) == TERRA for i in range(box.count()))
        gate = law_gate.start_block(base.state, c, TERRA)
        ai = law_gate.start_block(base.create_snapshot(), c, TERRA)
        core = SimulationCore.load_scenario(ROOT / "data" / f"{name}.json", seed=42)
        core.enqueue_commands([StartLawCommand(country_id=c, law_id=TERRA)])
        core.step_week()
        first = [(type(cmd).__name__, str(code)) for cmd, code in core.last_command_rejections]  # week 1, as refused
        accepted = not first
        for _ in range(3):
            core.step_week()
        enacted = (int(core.state.country_laws[c, 5]), int(core.state.country_laws[c, 36])) == (1, 2)
        allowed = gate is None
        ok = (listed == accepted == enacted == allowed == (ai is None) == EXPECT[name]) and shown in (None, allowed) \
            and first == ([] if allowed else [("StartLawCommand", gate)])
        out.append({"start": name, "country": c, "list": listed, "panel": shown, "gate": gate, "ai": ai,
                    "command": accepted, "rejection": [code for _, code in first],
                    "rejection_ko": [law_gate.reason_text(code) for _, code in first],
                    "basis": [law_gate.BASIS.get(code, "") for _, code in first],
                    "enacted": enacted, "ok": ok})
    return out


def main() -> int:
    panel = _panel()
    allrows = [r for name in EXPECT for r in rows(name, panel)]
    for r in allrows:
        print(json.dumps(r, ensure_ascii=False))
    ok = all(r["ok"] for r in allrows)
    print("ALL OK" if ok else "FAILED", f"({len(allrows)} rows, panel {'checked' if panel is not None else 'skipped'})")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
