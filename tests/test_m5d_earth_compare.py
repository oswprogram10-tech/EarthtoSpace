"""M5-D comparison tool: pure helpers and the capture-to-capture comparison (no GL, no game window)."""

from __future__ import annotations

import json
import math

import numpy as np

from tools.m5d_earth_compare import coast_edges, compare, level_after, main, threshold_pairs, zoom_distances


def test_coast_edges_mark_both_sides_and_skip_off_globe():
    water = np.array([False, True])  # dense 0 land, 1 water
    ids = np.array([[0, 0, 1],
                    [0, -1, 1]])
    e = coast_edges(ids, water)
    assert e.tolist() == [[False, True, True],
                          [False, False, False]]  # off-globe (-1) never makes a coast


def test_threshold_pairs_sit_on_both_sides_of_every_lod_switch():
    from game.renderer.globe.lod import LodTracker
    from game.themes.style import DEFAULT_STYLE

    pairs = threshold_pairs((0.05,))
    assert len(pairs) == 2 * len(DEFAULT_STYLE.lod.enter) + 1
    for label, a, b, start in pairs:
        assert b == math.nextafter(a, 0.0)  # one float step closer to the surface
        if label.endswith("_enter"):  # zooming in: the closer camera is one level deeper
            assert (level_after(start, a), level_after(start, b)) == (start, start + 1)
        elif label.endswith("_leave"):  # zooming out past the hysteresis band: one level up
            assert (level_after(start, a), level_after(start, b)) == (start - 1, start)
        else:
            assert start == -1
    lv = LodTracker(DEFAULT_STYLE.lod)
    assert level_after(-1, 6.0) == lv.level_without_memory(6.0) == 0


def test_zoom_distances_span_the_camera_range():
    from game.renderer.globe.camera import DIST_MAX, DIST_MIN

    d = zoom_distances()
    assert math.isclose(d[0], DIST_MAX) and math.isclose(d[-1], DIST_MIN)
    assert all(x > y for x, y in zip(d, d[1:]))


def _fake_capture(root, ids, picks, rgb=None):
    (root / "1836").mkdir(parents=True)
    np.savez_compressed(root / "1836" / "cam_id.npz", ids=ids.astype(np.int32))
    from PIL import Image

    Image.fromarray(np.zeros((*ids.shape, 3), np.uint8) if rgb is None else rgb).save(root / "1836" / "cam.png")
    metrics = {"scenarios": {"1836": {"scene": {"variant": "world1836", "gl_renderer": "x"},
                                      "coast": {"cam": {"picks": picks, "holes_px": 0, "id_mismatch_px": 0,
                                                        "coast_edge_symdiff": 0, "polar_id_mismatch_px": 0}},
                                      "zoom": {}}}}
    (root / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")


def test_compare_reports_changed_ids_and_picks(tmp_path, capsys):
    ids = np.arange(12).reshape(3, 4)
    pick = [{"px": [1, 1], "dense": 5}]
    _fake_capture(tmp_path / "a", ids, pick)
    moved = ids.copy()
    moved[2, 3] = -1  # a crack in the candidate
    _fake_capture(tmp_path / "b", moved, [{"px": [1, 1], "dense": 6}])
    assert main(["compare", str(tmp_path / "a"), str(tmp_path / "b")]) == 0
    out = json.loads((tmp_path / "b" / "compare.json").read_text(encoding="utf-8"))
    cam = out["scenarios"]["1836"]["cameras"]["cam"]
    assert cam["id_px_changed"] == 1 and cam["picks_changed"] == pick and cam["rgb_only_px_changed"] == 0
    assert (tmp_path / "b" / "1836" / "cam_diff.png").is_file()
    assert callable(compare)


def test_compare_identical_captures_change_nothing(tmp_path):
    ids = np.arange(12).reshape(3, 4)
    _fake_capture(tmp_path / "a", ids, [])
    _fake_capture(tmp_path / "b", ids, [])
    main(["compare", str(tmp_path / "a"), str(tmp_path / "b")])
    out = json.loads((tmp_path / "b" / "compare.json").read_text(encoding="utf-8"))
    assert out["scenarios"]["1836"]["cameras"]["cam"] == {"id_px_changed": 0, "rgb_only_px_changed": 0, "picks_changed": []}
    assert not (tmp_path / "b" / "1836" / "cam_diff.png").exists()


def test_compare_catches_a_seam_that_only_changes_colours(tmp_path):
    """A coast line drawn in the wrong place keeps every pick but changes the picture: still reported."""
    ids = np.arange(12).reshape(3, 4)
    _fake_capture(tmp_path / "a", ids, [])
    rgb = np.zeros((3, 4, 3), np.uint8)
    rgb[0, :] = 90
    _fake_capture(tmp_path / "b", ids, [], rgb)
    main(["compare", str(tmp_path / "a"), str(tmp_path / "b")])
    cam = json.loads((tmp_path / "b" / "compare.json").read_text(encoding="utf-8"))["scenarios"]["1836"]["cameras"]["cam"]
    assert cam["id_px_changed"] == 0 and cam["rgb_only_px_changed"] == 4
    assert (tmp_path / "b" / "1836" / "cam_diff.png").is_file()
