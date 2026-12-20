import numpy as np
import pytest

from game.renderer.globe.camera import (
    OrbitCamera, latlon_of_unit, mvp_matrix, ndc_of_pixel, ray_from_ndc, ray_sphere,
)
from game.renderer.globe.surface_feedback import Feedback


@pytest.mark.parametrize("x,y", [(391, 361), (391, 417), (67, 401)])
def test_zoom_preserves_site_across_wheel_burst(x, y):
    cam = OrbitCamera(86.925, 27.985, .12)
    cam.mesh_enabled = True
    drawn = cam.snapshot()
    nx, ny = ndc_of_pixel(x, y, 783, 876)
    aspect = 783 / 876
    o, d = ray_from_ndc(drawn, nx, ny, aspect)
    height = .0017
    point = o + d * ray_sphere(o, d, 1 + height)
    for steps in (-1, -1, 1, 1):
        cam.zoom_at(steps, nx, ny, aspect, point, drawn)
        now = cam.snapshot()
        loc = point / (1 + height) * (1 + height*now.lift)
        clip = mvp_matrix(now, aspect) @ np.r_[loc, 1.]
        err = (clip[:2]/clip[3] - (nx, ny)) * (391.5, 438)
        assert np.linalg.norm(err) < .1
        assert abs(latlon_of_unit(loc)[0] - latlon_of_unit(point)[0]) < 1e-8


def test_old_result_does_not_clear_or_replace_new_feedback():
    from unittest.mock import Mock

    stream = Feedback.__new__(Feedback)
    stream.key = ("old",)
    stream.query = Mock()
    stream.buffer = Mock()
    stream.query.ready.side_effect = [False, True, True]
    assert stream.take(("new",)) is None
    assert stream.key == ("old",)
    assert stream.take(("new",)) is None
    stream.buffer.read.assert_not_called()
    assert stream.key is None
    stream.key = ("new",)
    stream.buffer.read.return_value = np.array([0., 0., 1., 11945.], "f4").tobytes()
    assert stream.take(("new",))[0, 3] == 11945
    assert stream.key is None
