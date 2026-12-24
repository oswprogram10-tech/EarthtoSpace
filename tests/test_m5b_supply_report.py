"""tools/m5b_supply_report.py: a table cut at an earlier week never carries the hash of the game's last week."""

from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import m5b_supply_report as R  # noqa: E402

END, BARE = "e" * 64, "b" * 64
SPACE = ("earth_leo_hub", "luna_shackleton", "luna_tranquillitatis", "neo_bennu")
FACILITIES = ("building.space_reactor", "building.life_support_plant", "building.space_isru_plant", "building.radiator_array")


def game(path: Path, weeks: int = 9000, **more) -> Path:
    """A raw file with the arrays of m5b_supply_runs.py; people grow by one a week, so every week has numbers of its own."""
    n = len(SPACE)
    grow = np.arange(1, weeks + 1, dtype=np.float32)
    one = np.ones((weeks, n), np.float32)
    data = dict(space=np.array(SPACE), facilities=np.array(FACILITIES), hash=END, bare_hash=BARE, table_rows=1024,
                people=2000 + grow[:, None] * one, need=np.ones((weeks, n, 3), np.float32), residents=one, made=9 * one,
                shown=np.stack([9 * one, 4 * one, 0 * one], axis=2), levels=np.ones((weeks, n, 4), np.float32), efficiency=one, ice_made=grow,
                treasury=grow, ms=grow, table=np.zeros(weeks, np.float32))
    np.savez_compressed(path, **(data | more))
    return path


@pytest.mark.parametrize("weeks", (3380, 3432, 8999))
def test_an_earlier_week_without_its_own_hash_is_not_run(tmp_path, weeks):
    row = R.one(game(tmp_path / "long-P-all-777-0.npz"), weeks)
    assert row["weeks"] == weeks and row["hash"] == row["bare_hash"] == R.NOT_RUN
    assert row["people_end"] == len(SPACE) * (2000 + weeks) and row["treasury_end"] == weeks  # the numbers are those of that week


def test_the_last_week_has_the_hash_of_the_file(tmp_path):
    p = game(tmp_path / "long-P-all-777-0.npz")
    assert [R.one(p, 9000)[k] for k in ("hash", "bare_hash")] == [END[:16], BARE[:16]]
    short = game(tmp_path / "long-0-all-777-0.npz", 3380)  # a game that was only played to 3,380: that is its last week
    assert R.one(short, 3380)["hash"] == END[:16]
    ended = R.one(short, 9000)  # asked for more than was played: the row says how many weeks it holds
    assert ended["weeks"] == 3380 and ended["hash"] == END[:16]


def test_only_a_hash_written_down_at_that_week_is_shown(tmp_path):
    p = game(tmp_path / "long-P-all-777-0.npz", hash_weeks=np.array([3380, 9000]), hashes=np.array(["a" * 64, END]),
             bare_hashes=np.array(["c" * 64, BARE]))
    assert [R.one(p, 3380)[k] for k in ("hash", "bare_hash")] == ["a" * 16, "c" * 16]
    assert R.one(p, 3432)["hash"] == R.NOT_RUN  # 52 weeks later is another state
    assert R.one(p, 9000)["hash"] == END[:16]


@pytest.mark.parametrize("more", (
    dict(hash_weeks=np.array([3380]), hashes=np.array(["a" * 64, "a" * 64]), bare_hashes=np.array(["c" * 64])),
    dict(hash_weeks=np.array([3380, 3380]), hashes=np.array(["a" * 64, "d" * 64]), bare_hashes=np.array(["c" * 64, "c" * 64])),
    dict(hash_weeks=np.array([9000]), hashes=np.array(["a" * 64]), bare_hashes=np.array([BARE])),
))
def test_marks_that_contradict_each_other_are_an_error(tmp_path, more):
    with pytest.raises(ValueError):
        R.one(game(tmp_path / "long-P-all-777-0.npz", **more), 3380)


def test_the_csv_says_not_run_and_the_raw_file_stays(tmp_path):
    p = game(tmp_path / "long-0-all-777-0.npz")
    before, out = p.read_bytes(), tmp_path / "games.csv"
    done = subprocess.run([sys.executable, str(ROOT / "tools/m5b_supply_report.py"), str(tmp_path), "--weeks", "3380", "3432", "9000", "--csv", str(out)],
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    with open(out, encoding="utf-8") as f:
        assert [(r["weeks"], r["hash"]) for r in csv.DictReader(f)] == [("3380", R.NOT_RUN), ("3432", R.NOT_RUN), ("9000", END[:16])]
    assert p.read_bytes() == before


# R2: what is written down must be whole weeks and whole hashes
A, C = "a" * 64, "c" * 64


def marks(weeks, full=(A,), bare=(C,)) -> dict:
    return dict(hash_weeks=np.array(weeks), hashes=np.array(full), bare_hashes=np.array(bare))


@pytest.mark.parametrize("weeks", ([3380.5], [3380.0], [float("nan")], [float("inf")], ["3380"], [True], [[3380]], [0], [-1], [9001]))
def test_a_week_that_is_no_whole_played_week_is_an_error(tmp_path, weeks):
    p = game(tmp_path / "long-P-all-777-0.npz", **marks(weeks))
    for asked in (3380, 9000):  # also when the damaged mark is not the week asked for
        with pytest.raises(ValueError):
            R.one(p, asked)


@pytest.mark.parametrize("bad", ("", "nan", "INVALID", "NOT_RUN", "a" * 63, "a" * 65, "A" * 64, "g" * 64, " " + "a" * 63, "a" * 64 + "\n"))
def test_a_hash_that_is_none_is_an_error(tmp_path, bad):
    p = tmp_path / "long-P-all-777-0.npz"
    for more in (marks([3380], full=(bad,)), marks([3380], bare=(bad,)), dict(hash=bad), dict(bare_hash=bad)):
        with pytest.raises(ValueError):
            R.one(game(p, **more), 3380)


def test_numbers_and_missing_lists_are_no_marks(tmp_path):
    p = tmp_path / "long-P-all-777-0.npz"
    for more in (marks([3380], full=(float("nan"),)), marks([3380], full=(1,)), dict(hash_weeks=np.array([3380])),
                 dict(hashes=np.array([A]), bare_hashes=np.array([C]))):
        with pytest.raises(ValueError):
            R.one(game(p, **more), 3380)


@pytest.mark.parametrize("kind", (np.int16, np.int64, np.uint32))
def test_whole_weeks_of_any_integer_type_are_read(tmp_path, kind):
    p = game(tmp_path / "long-P-all-777-0.npz", **marks(np.array([100, 3380, 3432], kind), (A, A, "d" * 64), (C, C, C)))
    assert [R.one(p, w)["hash"] for w in (100, 3380, 3432, 3433)] == [A[:16], A[:16], "d" * 16, R.NOT_RUN]
