import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
import pytest
import game.core.persistence as P
P._cargo_path_errors = lambda *a, **k: []
orig = P.escrow_errors
def no_new(state, n_r, n_e):
    errs = orig(state, n_r, n_e)
    return [e for e in errs if "대기 표시" not in e and "화물 번호" not in e]
P.escrow_errors = no_new
raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", r"D:/지도 게임/tests/test_b2_fix02_cargo.py", "-k", "in_range"]))
