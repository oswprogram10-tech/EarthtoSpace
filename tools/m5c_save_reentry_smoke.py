"""ETS-M5C-POST76-SAVE-REENTRY: the player's own entry point, build/m2_app.py, through saving and opening every kind of save.

launch_m2_app() runs unchanged; only the two file dialogs answer with a path. Message boxes are the real ones and are answered
by a click. One start (--era) and one pair of settings (--set) per run:

  --set both   D04 and 2100 on: (2035: two contracts signed on the real window and paid) save -> open a normal save -> its explanation ->
               try to save over the normal file: refused, new file -> back to the window's own save: same hash, same payer, same
               next week -> a contract save without a record -> a D04 save of another start is refused.
  --set d04 / 2100 / off   the four kinds after a normal save: exactly those this window may open; refusals name the settings.

Every file is hashed before and after. Writes <out>/<era>_<set>.json and screenshots; exit code 0 = every check passed.
    Linux/cloud: QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1600x1000x24" .venv/bin/python tools/m5c_save_reentry_smoke.py --out OUT --era 2035
    Windows:     .venv\\Scripts\\python tools/m5c_save_reentry_smoke.py --out OUT --era 2035 --set both
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
D04, REC = "ETS_M5C_DELIVERY_SETTLEMENT", "EARTHTOSPACE_ENDGAME_SETTLEMENT"
SETS = {"off": (False, False), "2100": (False, True), "d04": (True, False), "both": (True, True)}
PLAYER = {"1836": "PRU", "1957": "USA", "2035": "EUR"}


def sha(p) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--era", choices=("1836", "1957", "2035"), default="2035")
    ap.add_argument("--set", choices=tuple(SETS), default="both")
    a = ap.parse_args()
    a.out = a.out.resolve()
    a.out.mkdir(parents=True, exist_ok=True)
    os.chdir(ROOT)
    on = SETS[a.set]
    for name, v in zip((D04, REC), on):
        os.environ.pop(name, None)
        if v:
            os.environ[name] = "1"
    from PySide6.QtCore import QPoint, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QPushButton

    from build.numba_cache import configure_numba_cache

    configure_numba_cache()
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation
    from game.economy import delivery_settlement as D

    folder = Path(tempfile.mkdtemp(prefix="save_reentry_"))
    files = {}
    other = "1957" if a.era != "1957" else "2035"
    for key, era, (d, e) in [(k, a.era, v) for k, v in SETS.items()] + [("other", other, (True, False))]:
        core = SimulationCore.load_scenario(ROOT / f"data/scenario_{era}.json", m5c_delivery=d, endgame_settlement=e)
        core.set_player_country(int(core.state.country_code_to_idx[PLAYER[era]]))
        core.step_week()
        files[key] = save_simulation(core, folder / f"{era}_{key}.sgs")
    hashes = {k: sha(p) for k, p in files.items()}
    rep: dict = {"era": a.era, "set": a.set, "checks": [], "messages": [], "files": hashes}
    pick = {"path": "", "title": ""}

    def choose(_parent, title, *_x, **_k):
        pick["title"] = title
        return str(pick["path"]), ""

    QFileDialog.getSaveFileName = staticmethod(choose)
    QFileDialog.getOpenFileName = staticmethod(choose)
    app = QApplication.instance() or QApplication(sys.argv)
    state = {"gen": None, "deadline": 0.0, "pred": None, "answer": "OK", "rival": None}

    def check(name, ok, detail="") -> None:
        rep["checks"].append({"check": name, "ok": bool(ok), "detail": detail})

    def find(cls_name):
        return next((w for w in app.topLevelWidgets() if type(w).__name__ == cls_name and w.isVisible()), None)

    def click(w) -> None:
        QTest.mouseClick(w, Qt.MouseButton.LeftButton)

    def modal_step():
        """The player's answer to a box that waits: the named button, by a mouse click."""
        box = app.activeModalWidget()
        if isinstance(box, QMessageBox) and box.isVisible():
            rep["messages"].append([box.windowTitle(), box.text()])
            box.grab().save(str(a.out / f"{a.era}_{a.set}_box{len(rep['messages'])}.png"))
            if state["rival"] is not None:  # R2: another program saves under the offered name while the box is open
                name = folder / box.text().split("새 파일: ")[1].strip()
                name.write_bytes(files["both"].read_bytes())
                state["rival"].append(name)
                taken, state["rival"] = state["rival"], None
                rep["taken"] = [str(x) for x in taken]
            click(next((b for b in box.buttons() if b.text() == state["answer"]), box.buttons()[0]))
        QTimer.singleShot(60, modal_step)

    def dialog_step():
        dlg = find("CountrySelectDialog")
        if dlg is None:
            QTimer.singleShot(200, dialog_step)
            return
        dlg._scen_combo.setCurrentIndex(next(i for i in range(dlg._scen_combo.count()) if Path(
            str(dlg._scen_combo.itemData(i))).name == f"scenario_{a.era}.json"))
        app.processEvents()
        dlg._list.setCurrentRow(next(i for i in range(dlg._list.count()) if dlg._list.item(i).text().startswith(f"[{PLAYER[a.era]}]")))
        dlg._accept_selected()
        QTimer.singleShot(1000, window_step)

    def finish():
        w = find("MainWindow")
        if w is not None:
            w.close()
        app.quit()

    def drive():
        try:
            # a player reads and answers a box before the next step; the generator never moves on under an open one
            if app.activeModalWidget() is not None or (state["pred"] is not None and not state["pred"]()):
                if time.time() > state["deadline"]:
                    raise TimeoutError("기다리던 조건이 시간 안에 오지 않음")
                QTimer.singleShot(20, drive)
                return
            state["pred"] = next(state["gen"])
            state["deadline"] = time.time() + 120
            QTimer.singleShot(5, drive)
        except StopIteration:
            finish()
        except Exception:
            rep["error"] = traceback.format_exc()
            finish()

    def window_step():
        w = find("MainWindow")
        if w is None or w.current_diff is None:
            QTimer.singleShot(300, window_step)
            return
        w.worker.set_paused(True)
        state["gen"] = flow(w)
        modal_step()
        drive()

    def flow(w):
        said, failed = [], []
        w.worker.status_message.connect(said.append)
        w.worker.load_failed.connect(failed.append)
        buttons = {b.text(): b for b in w.findChildren(QPushButton) if b.text() in ("저장", "불러오기")}

        def core():
            return w.worker._core

        def step():
            n = int(core().current_week)
            w.worker.request_step_once()
            return lambda: int(core().current_week) == n + 1 and int(w.current_diff.tick.week) == n + 1

        def ask(button, path):
            pick["path"] = path
            said.clear()
            click(buttons[button])
            return lambda: any(s.startswith((f"{button} 완료", f"{button} 실패")) for s in said)

        def book():
            return D.encode(core().state) if core().state.m5c_delivery else {}

        def opened():
            return said[-1].startswith("불러오기 완료") if said else False

        # ------------------------------------------------ the four kinds, each after a normal save
        for key, (d, e) in SETS.items():
            yield ask("불러오기", files["off"])
            check(f"일반 저장 열기({key} 앞): D04는 켜지지 않음", opened() and not core().state.m5c_delivery)
            running, h, n = core(), core().get_state_hash(), len(failed)
            yield ask("불러오기", files[key])
            may = d <= on[0] and e <= on[1]
            if may:
                check(f"일반 저장 뒤 {key} 저장: 열림", opened() and bool(core().state.m5c_delivery) == d, said[-1:])
            else:
                want = [f"{f}=1" for f, v in zip((D04, REC), (d, e)) if v]
                check(f"일반 저장 뒤 {key} 저장: 거절, 필요한 설정 표시, 게임 그대로", len(failed) == n + 1 and core() is running
                      and core().get_state_hash() == h and all(x in failed[-1] for x in want), failed[-1:])
        refused = sum(d > on[0] or e > on[1] for d, e in SETS.values())
        check("거절마다 실제 알림창 하나", len(rep["messages"]) == refused == len(failed), len(rep["messages"]))
        if on[0]:
            n = len(failed)
            yield ask("불러오기", files["other"])
            check("다른 시작의 D04 저장: 거절, 시작 연도 표시", len(failed) == n + 1 and f"{other}년 시나리오" in failed[-1], failed[-1:])
        if a.set != "both":
            return
        # ------------------------------------------------ the window's own game
        yield ask("불러오기", files["both"])
        if a.era == "2035":
            r = int(core().state.region_code_to_idx["mars_arcadia"])
            insp, vp = w.region_inspector, w.viewport
            click(w._btn_layer_solar)
            yield lambda: any(x.region_idx == r for x in vp._screen_nodes)
            node = next(x for x in vp._screen_nodes if x.region_idx == r)
            QTest.mouseClick(vp, Qt.MouseButton.LeftButton, pos=QPoint(round(node.px), round(node.py)))
            yield lambda: insp._get_selected() is not None and insp._get_selected().region_id == r
            click(insp._btn_delivery)
            dlg = insp.delivery_dialog
            yield lambda: dlg.isVisible()
            for good in D.GOODS:
                dlg.plant.setCurrentIndex(next(k for k in range(dlg.plant.count()) if dlg.plant.itemData(k)[1] == good))
                for box, v in ((dlg.price, "11"), (dlg.qty, "1000000"), (dlg.budget, "60000"), (dlg.weeks, "40")):
                    box.clear()
                    QTest.keyClicks(box, v)
                click(dlg.sign_button)
            dlg.close()
            for _ in range(16):
                yield step()
            check("계약 2건이 실제로 지급됨", len(core().state.m5c_delivery["contracts"]) == 2
                  and all(c["paid"] > 0 for c in core().state.m5c_delivery["contracts"]))
        else:
            yield step()
        own = folder / "own.sgs"
        yield ask("저장", own)
        check("저장: 형식과 필요한 설정 표시", "2100 결산 + 실인도 정산 형식" in said[-1] and D04 in said[-1] and "형식" in pick["title"],
              [pick["title"], said[-1]])
        want, own_sha, player = (core().get_state_hash(), book(), core().endgame), sha(own), int(w.worker.player_country_id)
        yield step()
        after = (core().get_state_hash(), book())
        yield ask("불러오기", files["off"])
        note = w._load_note
        check("일반 저장: 꺼진 D04와 새 2100 기록을 설명", note is not None and note.isVisible() and "꺼져 있습니다" in note.text()
              and "지금 주부터 기록" in note.text() and core().endgame.weeks == (), note.text() if note else "")
        note.grab().save(str(a.out / f"{a.era}_{a.set}_note.png"))
        w.grab().save(str(a.out / f"{a.era}_{a.set}_window.png"))
        state["answer"] = "취소"
        n = len(rep["messages"])
        pick["path"] = files["off"]
        click(buttons["저장"])
        yield lambda: len(rep["messages"]) == n + 1
        check("다른 형식 위에 저장 → 취소: 아무 파일도 쓰지 않음", sha(files["off"]) == hashes["off"] and len(list(folder.iterdir())) == 6)
        state["answer"] = "새 파일로 저장"
        yield ask("저장", files["off"])
        new = next(p for p in folder.iterdir() if p not in (own, *files.values()))
        check("새 파일로 저장: 옛 파일 그대로, 새 파일 하나", sha(files["off"]) == hashes["off"] and "저장 완료" in said[-1]
              and len(list(folder.iterdir())) == 7, new.name)
        # ------------------------------------------------ R2: the offered name is taken while the box is open; an unreadable file
        state["rival"], n, before = [], len(rep["messages"]), set(folder.iterdir())
        yield ask("저장", files["off"])
        yield lambda: any(s.startswith("저장 완료") for s in said)
        rival = Path(rep["taken"][0])
        second = [p for p in folder.iterdir() if p not in before | {rival}]
        check("물음이 떠 있는 동안 다른 저장이 그 이름을 씀: 그 파일 그대로, 다시 물은 뒤 다른 새 파일", sha(rival) == hashes["both"]
              and sha(files["off"]) == hashes["off"] and len(second) == 1 and len(rep["messages"]) == n + 2
              and "방금 다른 곳에서" in rep["messages"][-1][1], [rival.name, [p.name for p in second]])
        from game.core import save_kind

        real, n = Path.read_bytes, len(rep["messages"])

        def locked(self):
            if self == files["d04"]:
                raise PermissionError(13, "Permission denied")
            return real(self)

        state["answer"], Path.read_bytes = "취소", locked
        try:
            pick["path"] = files["d04"]
            click(buttons["저장"])
            yield lambda: len(rep["messages"]) == n + 1
        finally:
            Path.read_bytes = real
        # ------------------------------------------------ R3: the right marks, but the loader refuses the file
        import msgpack
        import zstandard as zstd

        env = msgpack.unpackb(zstd.ZstdDecompressor().decompress(second[0].read_bytes()), raw=False)
        bad = folder / "bad.sgs"
        bad.write_bytes(zstd.compress(msgpack.packb(env | {"record_sha256": "0" * 64}, use_bin_type=True)))
        digest, state["answer"], pick["path"], m = sha(bad), "취소", bad, len(rep["messages"])
        click(buttons["저장"])
        yield lambda: len(rep["messages"]) == m + 1
        check("같은 형식이지만 불러오기가 거절하는 파일 위에 저장: 쓰지 않고 새 이름을 물음", sha(bad) == digest
              and "읽을 수 없습니다" in rep["messages"][-1][1] and "새 파일: " in rep["messages"][-1][1], rep["messages"][-1][1])
        rep["messages"].pop()
        check("읽을 수 없는 파일 위에 저장: 이유를 말하고 쓰지 않음", "지금 읽을 수 없어" in rep["messages"][-1][1]
              and sha(files["d04"]) == hashes["d04"] and save_kind.look(files["d04"]).state == save_kind.SAVE)
        state["answer"] = "OK"
        yield ask("불러오기", own)
        check("원래 D04 계약 저장으로 돌아옴: 해시·계약·지급·결산 기록·조작국 같음", opened() and w._load_note is None and (
            core().get_state_hash(), book(), core().endgame) == want and int(w.worker.player_country_id) == player
            and not D.errors(core().state))
        yield step()
        check("이어 한 주 = 떠나기 전 이어 한 주 (두 번 지급 없음)", (core().get_state_hash(), book()) == after)
        yield ask("불러오기", new)
        check("새 파일도 이 창에서 열림, D04는 꺼진 채", opened() and not core().state.m5c_delivery and core().endgame is not None)
        check("돌아온 저장 파일 그대로", sha(own) == own_sha)

    QTimer.singleShot(200, dialog_step)
    from build.m2_app import launch_m2_app

    rep["exit_code"] = launch_m2_app()
    check("연 파일은 모두 바이트 그대로", {k: sha(p) for k, p in files.items()} == hashes)
    rep["passed"] = "error" not in rep and all(c["ok"] for c in rep["checks"])
    (a.out / f"{a.era}_{a.set}.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"{a.era} {a.set}: {'PASS' if rep['passed'] else 'FAIL'} {sum(c['ok'] for c in rep['checks'])}/{len(rep['checks'])}")
    for c in rep["checks"]:
        if not c["ok"]:
            print("  FAIL", c["check"], c["detail"])
    if "error" in rep:
        print(rep["error"])
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
