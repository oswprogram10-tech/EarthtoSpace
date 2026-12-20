"""Read-only lunar camera and optional external civilian art inspection."""

import argparse
import hashlib
import json
import struct
from pathlib import Path
from zipfile import ZipFile

import moderngl
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from game.moon_runtime.render import STYLE, MoonRenderer, state_arrays
from game.moon_runtime.surface import MoonSurface
from game.renderer.globe.camera import CameraSnapshot
from game.renderer.globe.lod import LodTracker


def check(condition, message):
    if not condition:
        raise ValueError(message)


def lunar_frames():
    moon = MoonSurface()
    ctx = moderngl.create_standalone_context(require=330)
    print(ctx.info["GL_RENDERER"])
    target = ctx.simple_framebuffer((481, 481))
    renderer = MoonRenderer(ctx, moon)
    try:
        renderer.set_geo(moon.geo, moon.dense_map)
        renderer.set_province_state(*state_arrays(moon.geo.n_provinces))
        renderer.set_paper(STYLE.paper_texture)
        lod = LodTracker(STYLE.lod)
        lat, lon = moon.marker["lat"], moon.marker["lon"]
        uid = moon.uid(moon.locate(lat, lon))
        frames = []
        for distance in (0.001, 0.12, 3.2):
            camera = CameraSnapshot(lon, lat, distance)
            level = lod.update(distance)
            check(moon.select_ray(camera, 0, 0, 1) == uid, "lunar centre drift")
            renderer.render(target, (0, 0, *target.size), camera, STYLE, level)
            check(renderer.prog["u_near"].value == int(distance < 0.035), "terrain LOD")
            image = Image.frombytes("RGB", target.size, target.read()).transpose(
                Image.Transpose.FLIP_TOP_BOTTOM
            )
            check(np.asarray(image).std(axis=(0, 1)).max() > 1, "blank frame")
            label = f"{uid}   /   {distance * moon.radius_km:,.2f} km   /   LOD {level}"
            print(label)
            frames.append((label, image))
        return frames
    finally:
        renderer.release()
        target.release()
        ctx.release()


def transform(node):
    check("matrix" not in node and node.get("scale", [1] * 3) == [1] * 3, "unexpected scale or matrix")
    x, y, z, w = node["rotation"]
    check(np.isclose(np.linalg.norm(node["rotation"]), 1), "rotation")
    skew = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    matrix = np.eye(4)
    matrix[:3, :3] += 2 * (w * skew + skew @ skew)
    matrix[:3, 3] = node["translation"]
    return matrix


def station_frame(raw, level):
    # Specific to Pilot C's embedded, tightly packed GLB export.
    magic, version, size, length, kind = struct.unpack_from("<4sIII4s", raw)
    check((magic, version, size, kind) == (b"glTF", 2, len(raw), b"JSON"), "GLB header")
    g = json.loads(raw[20 : 20 + length])
    check(g["extras"]["unit"] == "m" and g["extras"]["lod"] == level, "units or level")
    nodes = g["nodes"]
    by_name = {n["name"]: n for n in nodes}
    root = by_name["Station"]
    check(not {"scale", "matrix", "rotation", "translation"}.intersection(root), "station pivot")
    core = by_name["Core"]
    for name in ("Dock", "Habitat", "Solar_R", "Solar_L"):
        part = by_name[name]
        mount, base = by_name["TO_" + name], by_name["BASE_" + name]
        check(nodes.index(mount) in core["children"] and nodes.index(base) in part["children"], name)
        check(
            mount["extras"] == {"socket": "mount", "accepts": part["extras"]["role"]}
            and base["extras"] == {"socket": "base", "accepts": "Core"},
            name,
        )
        a = transform(core) @ transform(mount)
        b = transform(part) @ transform(base)
        check(np.allclose(a @ np.diag([-1, 1, -1, 1]), b, atol=1e-6, rtol=0), name + " misaligned")

    def positions(index):
        acc = g["accessors"][index]
        view = g["bufferViews"][acc["bufferView"]]
        check(
            acc["type"] == "VEC3" and acc["componentType"] == 5126 and view.get("byteStride", 12) == 12,
            "position format",
        )
        start = 28 + length + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return np.frombuffer(raw, "<f4", acc["count"] * 3, start).reshape(-1, 3)

    triangles = 0
    clouds = []
    faces = []
    for i in root["children"]:
        node = nodes[i]
        matrix = transform(node)
        for primitive in g["meshes"][node["mesh"]]["primitives"]:
            triangles += g["accessors"][primitive["indices"]]["count"] // 3
            points = positions(primitive["attributes"]["POSITION"])
            world = points @ matrix[:3, :3].T + matrix[:3, 3]
            clouds.append(world)
            acc = g["accessors"][primitive["indices"]]
            view = g["bufferViews"][acc["bufferView"]]
            start = 28 + length + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
            dtype = {5123: "<u2", 5125: "<u4"}[acc["componentType"]]
            indices = np.frombuffer(raw, dtype, acc["count"], start).reshape(-1, 3)
            faces.append((node["name"], world[indices]))
    span = np.ptp(np.vstack(clouds), axis=0)
    print(level, triangles, span, "m")
    check(triangles == (33352, 10976, 1688)[level], "triangle count")
    check(np.allclose(span, [26, 5.56, 14.2], atol=0.15, rtol=0), "station bounds")
    image = Image.new("RGB", (481, 320), "#081422")
    draw = ImageDraw.Draw(image)
    # Orthographic diagnostic, common scale across LODs. Paint back to front.
    palette = {"Dock": (255, 181, 96), "Solar": (89, 175, 218)}
    polygons = []
    for name, tris in faces:
        rgb = np.array(palette.get(name.split("_")[0], (218, 232, 242)))
        normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
        colors = ((0.42 + 0.58 * np.clip(normals @ [-0.45, 0.75, -0.48], 0, 1))[:, None] * rgb).astype(int)
        screen = tris[:, :, [0, 2]] * 16 + [240, 200]
        polygons.extend(zip(tris[:, :, 1].mean(axis=1), screen.reshape(-1, 6).tolist(), colors.tolist()))
    for _, polygon, color in sorted(polygons, key=lambda item: item[0]):
        draw.polygon(polygon, tuple(color))
    draw.line((20, 290, 100, 290), "#ffc078", 3)
    draw.text((110, 282), "5 m", fill="#ffc078", font=ImageFont.load_default(size=15))
    return f"LOD {level}   /   {triangles:,} triangles", image


def civilian(directory):
    def archive(name, digest):
        path = directory / name
        with path.open("rb") as f:
            check(hashlib.file_digest(f, "sha256").hexdigest() == digest, name)
        return ZipFile(path)

    prefix = "ETS-GFX-S10-41-ASSEMBLY-01/"
    with archive(
        "ETS-GFX-S10-41-ASSEMBLY-01-ALL.zip",
        "3acc1756ef6a1f2b6d45366a3fea77baf53139980f98b299be95c6d3408aa76d",
    ) as atlas:
        rows = json.loads(atlas.read(prefix + "manifest.json"))["scope_41"]
        maps = Path(__file__).resolve().parents[1] / "assets/maps"
        terrain = json.loads((maps / "surfaces.json").read_bytes())
        regions = json.loads((maps / "provinces/catalog.json").read_bytes())
        solids = set(terrain) | set(regions)
        excluded = {"earth", "jupiter", "saturn", "uranus", "neptune"}
        check(len(solids) == 36 and solids.isdisjoint(excluded), "province scope")
        check(len(rows) == 41 and {r["en"].lower() for r in rows} == solids | excluded, "name coverage")
        for row in rows:
            name = row["en"]
            check(row["body_id"] is None and row["credit"] and atlas.read(prefix + row["rights"]), name)
            check(row["km_per_unit"] == {"S": 0.001, "P": 1000, "M": 1000}[row["group"]], name)
            check([x["lod"] for x in row["lod"]] == [0, 1, 2], name)
            for asset in row["lod"]:
                check(hashlib.sha256(atlas.read(prefix + asset["file"])).hexdigest() == asset["sha256"], name)
        print("41 visual names, 123 LOD hashes, 36 off-world solid maps")

    with archive(
        "ETS-Structure-Crosscheck-v1.zip", "ed055f3695804e1d909673828be860293460dee22d2cf8def6360faae3d47a8a"
    ) as cross:
        for source in json.loads(cross.read("sources.json")).values():
            if source["domain"] == "orbit":
                with archive(source["filename"], source["sha256"]) as kit:
                    check(source["manifest"] in kit.namelist(), source["filename"])
        fit = json.loads(cross.read("review/fit_orbit.json"))
        check(
            fit["domain"] == "orbit" and len(fit["parts"]) == 19 and len(fit["links"]) == 18, "orbit fixture"
        )

    prefix = "ETS-GFX-STATION-TEXTURE-01"
    with archive(prefix + ".zip", "7de357d1b2db40591337619f233554d534c7547a52d43b40dd1e78c4448d5e63") as kit:
        info = json.loads(kit.read(prefix + "/manifest.json"))
        frames = {}
        with archive(info["source"] + ".zip", info["source_zip_sha256"]) as pilot:
            for row in info["outputs"]:
                for package, folder, key in (
                    (pilot, info["source"], "source_sha256"),
                    (kit, prefix, "output_sha256"),
                ):
                    raw = package.read(folder + "/" + row["file"])
                    check(hashlib.sha256(raw).hexdigest() == row[key], row["file"])
                if row["model"] == "Station":
                    frames[row["level"]] = station_frame(raw, row["level"])
        return [frames[i] for i in range(3)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--kits", type=Path)
    args = parser.parse_args()
    rows = [("01    LUNAR CAMERA    /    Height above reference sphere", lunar_frames())]
    if args.kits:
        rows.append(
            ("02    CIVILIAN STATION    /    Mesh plan    +Z down    /    Dock in amber", civilian(args.kits))
        )
    sheet = Image.new("RGB", (1539, 1120 if args.kits else 660), "#101e30")
    draw = ImageDraw.Draw(sheet)
    for y, (title, frames) in zip((26, 650), rows):
        draw.text((32, y), title, "#83dae3", font=ImageFont.load_default(size=22))
        for i, (label, frame) in enumerate(frames):
            x = 32 + i * 497
            sheet.paste(frame, (x, y + 45))
            draw.text((x, y + frame.height + 58), label, "#edf3fc", font=ImageFont.load_default(size=18))
    draw.text(
        (32, 604),
        "NASA GSFC LOLA / SVS, Ernie Wright   +   LROC PDS, ASU / IM    |    See assets/maps/surface_credits/Moon.md",
        "#a1b6ce",
        font=ImageFont.load_default(size=16),
    )
    with args.output.open("xb") as f:
        sheet.save(f, format="PNG")


if __name__ == "__main__":
    main()
