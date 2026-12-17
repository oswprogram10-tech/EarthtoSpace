"""Compare actual GL hits with independent reference answers from the five original pickers."""

import json
from pathlib import Path

import moderngl
from game.renderer.globe.camera import CameraSnapshot
from game.renderer.asteroids.render import Renderer
from game.surface_hub.ellipsoid import EllipsoidRenderer
from game.surface_hub.regional import Region


def main():
    base = Path(__file__).resolve().parents[1]
    rows = json.loads((base / "assets/maps/provinces/catalog.json").read_bytes())
    checks = json.loads((base / "tests/data/surfaces/center-picks.json").read_bytes())
    assert rows.keys() == checks.keys() and len(rows) == 27
    ctx = moderngl.create_standalone_context(require=330)
    print(ctx.info["GL_RENDERER"])
    # Odd dimensions place the centre fragment exactly on the requested ray.
    target = ctx.simple_framebuffer((33, 33))
    failures = []
    total = 0
    for key, row in rows.items():
        surface = Region(key, row, base)
        renderer = (Renderer if surface.mesh else EllipsoidRenderer)(ctx)
        renderer.bind(surface)
        for lat, lon, expected in checks[key]:
            renderer.render(target, CameraSnapshot(lon, lat, 2.9, 35))
            hit = renderer.pick(16, 16)
            got = None if hit is None else hit["province_id"]
            if got != f"{key}:{expected}":
                failures.append((key, lat, lon, expected, got))
            total += 1
            assert renderer.pick(0, 0) is None
        print(key, len(checks[key]), "samples", len(failures), "cumulative errors")
        renderer.close()
    target.release()
    ctx.release()
    print("RESULT", total, "checks", len(failures), "failures")
    assert not failures, failures


if __name__ == "__main__":
    main()
