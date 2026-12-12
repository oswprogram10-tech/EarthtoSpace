"""Optional installer stage. No GL or simulation imports are required."""

import argparse
from pathlib import Path
import numpy as np
from PIL import Image
from .stream import Decoder, cache_dir


def prime(root):
    with Image.open(root / "earth/height.png") as im:
        heights = np.asarray(im, "i4") - 32768
    decoder = Decoder(root, heights, cache_dir())
    for q in range(3):
        blocks, costs = decoder.decode(("earth", "earth", q, decoder.version))
        print(1024 << q, sum(map(len, blocks)), dict(costs))
        del blocks


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    prime(p.parse_args().root)
