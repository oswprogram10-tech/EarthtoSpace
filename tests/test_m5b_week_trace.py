"""tools/m5b_week_trace.py: the same game agrees with its own trace, and a value changed in one week is found in that week."""

import sys

from tools import m5b_week_trace as W


def _run(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["m5b_week_trace.py", *map(str, args)])
    assert W.main() == 0
    return capsys.readouterr().out


def test_the_first_different_week_and_both_values_are_found(monkeypatch, capsys, tmp_path):
    a, b, same = tmp_path / "a.json.gz", tmp_path / "b.json.gz", ("umbriel", "--weeks", 12, "--mode", "P1")
    _run(monkeypatch, capsys, "trace", *same, "--file", a)
    assert "NO DIFFERENCE in 12 weeks" in _run(monkeypatch, capsys, "find", *same, "--file", a, "--out", b)
    step = W.SimulationCore.step_week

    def odd(core):
        step(core)
        if int(core.state.current_week) == 7:
            core.state.country_treasury[2] += 0.25

    with monkeypatch.context() as m:
        m.setattr(W.SimulationCore, "step_week", odd)
        out = _run(m, capsys, "find", *same, "--file", a, "--out", b)
    assert "launch-window values that differ: 0 of" in out and "FIRST DIFFERENT WEEK 7 ['state hash', 'country_treasury']" in out
    assert "state hash different for good from week 7 " in out and "weeks with another state hash: 6 of 12" in out and out.count("OTHER") == 1
    lines = [x for x in _run(monkeypatch, capsys, "values", *same, "--file", b).splitlines() if x.startswith("VALUE")]
    assert len(lines) == 6 and lines[0].startswith("VALUE country_treasury [2] ") and lines[1].startswith("VALUES country_treasury 1 differ")
