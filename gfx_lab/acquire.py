"""Fetch pinned GFX-PREP model sources or distributable textures, outside the game.

Run with --lock pointing to the reviewed celestial.json. Model downloads are
opt-in and kept outside the asset tree. New upstream versions need a new
rights/format review, never silent replacement of the recorded hashes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

from PIL import Image

HOSTS = {
    "assets.science.nasa.gov",
    "science.nasa.gov",
    "svs.gsfc.nasa.gov",
    "naif.jpl.nasa.gov",
    "echo.jpl.nasa.gov",
    "spiftp.esac.esa.int",
    "damit.cuni.cz",
    "data.darts.isas.jaxa.jp",
    "play.solarsystemscope.com",
}
PRIORITY = frozenset(
    "earth moon mars venus jupiter saturn bennu phobos ceres pluto".split()
)


def validate(path: Path, record: dict) -> None:
    if path.stat().st_size != record["size_bytes"]:
        raise ValueError(f"{path}: size mismatch")
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != record["original_sha256"]:
            raise ValueError(f"{path}: SHA-256 mismatch")
        src.seek(0)
        kind = record["original_format"]
        if kind == "JPEG":
            with Image.open(src) as image:
                if (
                    image.format != kind
                    or image.size != (2048, 1024)
                    or image.mode != "RGB"
                ):
                    raise ValueError(f"{path}: unexpected texture")
                image.load()
        elif kind == "GLB":
            magic, version, size, length, tag = struct.unpack("<4sIII4s", src.read(20))
            if (magic, version, size, tag) != (
                b"glTF",
                2,
                path.stat().st_size,
                b"JSON",
            ):
                raise ValueError(f"{path}: invalid GLB header")
            gltf = json.loads(src.read(length))
            if not gltf["meshes"] or any(
                "uri" in item
                for key in ("buffers", "images")
                for item in gltf.get(key, [])
            ):
                raise ValueError(f"{path}: expected embedded geometry and resources")
        elif kind == "DSK":
            if src.read(7) != b"DAS/DSK":
                raise ValueError(f"{path}: invalid DSK")
        elif kind in ("OBJ", "DAMIT"):
            header = src.readline().split()
            if kind == "OBJ" and header[0] != b"v":
                raise ValueError(f"{path}: expected vertex")
            if kind == "DAMIT" and len(header) != 2:
                raise ValueError(f"{path}: expected counts")
        else:
            raise ValueError(f"{path}: unsupported format {kind}")


def acquire(row: dict, dest: Path, offline: bool) -> str:
    if dest.exists() or offline:
        validate(dest, row)
        return "verified"
    url = urlsplit(row["download_url"])
    if (
        url.scheme != "https"
        or url.netloc not in HOSTS
        or not 0 < row["size_bytes"] <= 100_000_000
    ):
        raise ValueError("unapproved source or size")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        path = Path(tmp) / "payload"
        with urlopen(url.geturl(), timeout=90) as src, path.open("xb") as out:
            while chunk := src.read(1 << 20):
                out.write(chunk)
                if out.tell() > row["size_bytes"]:
                    raise ValueError(f"{dest}: upstream payload too large")
        validate(path, row)
        path.rename(dest)
    return "downloaded"


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--lock", type=Path, required=True)
    cli.add_argument(
        "--scope",
        choices=["textures", "representative", "models", "all"],
        default="textures",
    )
    cli.add_argument("--assets", type=Path, default=Path("../assets"))
    cli.add_argument("--raw", type=Path, default=Path("../raw"))
    cli.add_argument(
        "--offline", action="store_true", help="verify only, never download"
    )
    args = cli.parse_args()
    raw, assets = args.raw.resolve(), args.assets.resolve()
    if raw.is_relative_to(assets) or assets.is_relative_to(raw):
        cli.error("keep research inputs and redistributable assets in separate trees")
    records = json.loads(args.lock.read_text(encoding="utf-8"))
    count = failures = 0
    expected = {"textures": 9, "representative": len(PRIORITY), "models": 38, "all": 47}
    targets = set()
    for row in records:
        texture = row["original_format"] == "JPEG"
        body = row["body_id"]
        if args.scope != "all" and texture != (args.scope == "textures"):
            continue
        if args.scope == "representative" and body not in PRIORITY:
            continue
        if not re.fullmatch("[a-z]+", body):
            cli.error("invalid body ID")
        if texture:
            if (
                row["license"] != "CC-BY-4.0"
                or row["redistribution_status"] != "ATTRIBUTION_REQUIRED"
            ):
                cli.error("unexpected texture terms")
            dest = assets / "textures" / (body + ".jpg")
            if not dest.resolve().is_relative_to(assets):
                cli.error("unexpected texture path")
        else:
            ext = {"GLB": "glb", "DSK": "bds", "OBJ": "obj", "DAMIT": "txt"}[
                row["original_format"]
            ]
            dest = raw / f"{body}.{ext}"
        if dest in targets:
            cli.error(f"duplicate target in lock: {dest}")
        targets.add(dest)
        count += 1
        try:
            print(dest, acquire(row, dest, args.offline), flush=True)
        except (OSError, ValueError, KeyError, struct.error) as exc:
            print(dest, exc, flush=True)
            failures += 1
    if count != expected[args.scope]:
        cli.error(f"expected {expected[args.scope]} matching assets, found {count}")
    print(f"{count - failures}/{count} verified")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
