"""Make the built-in antique theme's paper texture (deterministic, self-made, CC0).

    .venv/Scripts/python tools/make_paper_texture.py

Tileable 512x512 PNG: band-limited noise (FFT, periodic) for fibres and blotches around a warm paper
tone. Same output on every run (fixed seed, no timestamps).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

OUT = ROOT / "game" / "themes" / "builtin" / "antique" / "textures" / "paper.png"
SIZE = 512
SEED = 1836


def periodic_noise(rng: np.random.Generator, size: int, lo: float, hi: float) -> np.ndarray:
    """Noise keeping spatial frequencies between lo and hi cycles per tile; normalised to -1..1."""
    f = np.fft.fftfreq(size) * size
    fx, fy = np.meshgrid(f, f)
    r = np.hypot(fx, fy)
    band = ((r >= lo) & (r <= hi)).astype(np.float64)
    spec = (rng.standard_normal((size, size)) + 1j * rng.standard_normal((size, size))) * band
    n = np.fft.ifft2(spec).real
    return n / max(1e-9, float(np.abs(n).max()))


def make() -> np.ndarray:
    rng = np.random.default_rng(SEED)
    blotch = periodic_noise(rng, SIZE, 1, 6)
    grain = periodic_noise(rng, SIZE, 40, 160)
    fibre = periodic_noise(rng, SIZE, 12, 40)
    base = np.array([232.0, 217.0, 182.0])
    shade = 1.0 + 0.045 * blotch + 0.018 * fibre + 0.012 * grain
    img = base[None, None, :] * shade[:, :, None]
    img[..., 2] *= 1.0 - 0.02 * (blotch + 1.0)  # older (yellower) where darker
    return np.clip(np.round(img), 0, 255).astype(np.uint8)


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(make(), mode="RGB").save(OUT, format="PNG", compress_level=9, optimize=False)
    print(OUT, OUT.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
