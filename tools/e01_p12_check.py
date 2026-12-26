r"""ETS-20-E01 review findings P1 and P2, shown with real files and real saves in the tree of the current folder.

    python tools/e01_p12_check.py                      # this tree: every line OK, exit code 0
    cd <tree of fc4deb7> & python <this file>          # the reviewed commit: the leaks and the changed inputs, exit code 1

P1: two modules, B needs A, each opens a real file for its game (2035, seed 42). One thing fails; three times in a row the files left
open are counted. P2: a job changes its input and then fails. Writes only into a temporary folder; needs no window.
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

import numpy as np  # noqa: E402

import endgame.settlement as settlement  # noqa: E402
import game.core.engine as engine  # noqa: E402
from game.content.host import module_set  # noqa: E402
from game.core.engine import SimulationCore  # noqa: E402
from game.core.experiment_save import context_of  # noqa: E402
from game.core.persistence import load_simulation, save_simulation  # noqa: E402
from game.kernel.jobs import Job, run_jobs  # noqa: E402
from game.kernel.modules import ModuleSpec  # noqa: E402

bad = 0


def line(ok: bool, text: str) -> None:
    global bad
    bad += not ok
    print(f"{'OK ' if ok else 'BAD'} {text}", flush=True)


def open_files(folder: Path) -> None:
    resource = folder / "resource.bin"
    resource.write_bytes(b"x")
    files: list = []  # kept, so nothing but ``close`` closes one
    plan = {"open": 0, "close": False}  # which opening of B fails (0 = none), and whether B fails to close

    def open_a(_catalogs):
        files.append(resource.open("rb"))
        return files[-1]

    def open_b(catalogs):
        plan["open"] -= 1
        if plan["open"] == 0:
            raise OSError("B cannot open")
        return open_a(catalogs)

    def close_b(f):
        f.close()
        if plan["close"]:
            raise OSError("B cannot close")

    a = ModuleSpec("test.a", 1, "A", start=lambda ctx: {}, open=open_a, close=lambda f: f.close())
    b = ModuleSpec("test.b", 1, "B", start=lambda ctx: {}, requires=("test.a",), open=open_b, close=close_b)
    modules = module_set(a, b)

    def new(**kw):
        return SimulationCore.load_scenario("data/scenario_2035.json", seed=42, modules=modules, **kw)

    def later(owner, name, act):
        def broken(*_a, **_k):
            raise OSError("a later step fails")
        real = getattr(owner, name)
        setattr(owner, name, broken)
        try:
            act()
        finally:
            setattr(owner, name, real)

    running = new()
    save = save_simulation(running, folder / "a.sgs")
    session, sha, state = context_of(running), hashlib.sha256(save.read_bytes()).hexdigest(), running.get_state_hash()

    def restore():
        load_simulation(save, experiment=session).close()

    cases = (  # what, failing opening of B, B fails to close, act, expected error
        ("new game, close", 0, False, lambda: new().close(), None),
        ("restore, close", 0, False, restore, None),
        ("new game, B cannot open", 1, False, new, "OSError"),
        ("restore, B cannot open for the game", 1, False, restore, "SaveLoadError"),
        ("restore, B cannot open for the trial copy", 2, False, restore, "SaveLoadError"),
        ("new game, B cannot close", 0, True, lambda: new().close(), "OSError"),
        ("restore, B cannot close after the trial week", 0, True, restore, "SaveLoadError"),
        ("restore, a step after the modules fails", 0, False, lambda: later(engine, "week_plan", restore), "SaveLoadError"),
        ("new game, a step after the modules fails", 0, False,
         lambda: later(settlement, "attach", lambda: new(endgame_settlement=True)), "OSError"))
    for what, opening, closing, act, want in cases:
        before, left, got = sum(not f.closed for f in files), [], set()
        for _ in range(3):
            plan.update(open=opening, close=closing)
            try:
                act()
                got.add(None)
            except Exception as exc:  # noqa: BLE001 - its type is what is checked
                got.add(type(exc).__name__)
            left.append(sum(not f.closed for f in files) - before)
        line(left == [0, 0, 0] and got == {want}, f"P1 {what:46s} left open after 1/2/3: {left[0]}/{left[1]}/{left[2]}  {got}")
        for f in files[2:]:  # the next line starts clean; the first two belong to the running game
            f.close()
    plan.update(open=0, close=False)
    line(hashlib.sha256(save.read_bytes()).hexdigest() == sha and running.get_state_hash() == state, "P1 the save file and the running game are unchanged")
    running.close()
    line(all(f.closed for f in files), "P1 the running game closed its own files")


def inputs() -> None:
    def unlock(x):
        x.flags.writeable = True
        x[0] = 9

    for workers in (1, 2):
        for what, x, act in (("list", [1], lambda x: x.append(2)), ("list in a dict", {"a": [1]}, lambda x: x["a"].append(2)),
                             ("array in a list", [np.zeros(1)], lambda x: x[0].__setitem__(0, 9)), ("array, unlocked", np.zeros(1), unlock)):
            def work(got, act=act):
                act(got["x"])
                raise ValueError("after the change")

            store, before = {"x": x}, repr(x)
            try:
                run_jobs([Job("j", frozenset({"x"}), frozenset({"y"}), work)], store, workers=workers)
                error = "none"
            except Exception as exc:  # noqa: BLE001
                error = type(exc).__name__
            line(repr(x) == before and store == {"x": x} and error == "ValueError", f"P2 workers={workers} {what:16s} {before} -> {x!r}  {error}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        open_files(Path(tmp))
    inputs()
    print("all OK" if not bad else f"{bad} BAD")
    sys.exit(bool(bad))
