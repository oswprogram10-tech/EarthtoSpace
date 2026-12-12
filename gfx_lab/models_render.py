"""Offline GL 3.3 shape checks. Only self-authored dwarf imagery is saved."""

import argparse
import csv
import json
from pathlib import Path

import moderngl
import numpy as np
import trimesh
from PIL import Image, ImageDraw, ImageFont

from .models import ring
from .models_convert import load_npz

VS = """
#version 330
in vec3 p, n;
in vec2 uv;
uniform float zoom;
out vec3 normal;
out vec2 atlas;
void main(){
    mat3 tilt = mat3(1,0,0, 0,.939693,.34202, 0,-.34202,.939693);
    vec3 xyz = tilt * p;
    normal = tilt * n;
    atlas = uv;
    gl_Position = vec4(xyz.xy*zoom, -xyz.z*.32, 1);
}
"""
FS = """
#version 330
in vec3 normal;
in vec2 atlas;
out vec4 result;
uniform sampler2D albedo;
uniform vec3 tint;
void main(){
    vec3 n = normalize(normal);
    float light = max(dot(n, normalize(vec3(-.68,.56,.47))),0.);
    float edge = pow(1.-abs(n.z),3.);
    vec3 linearRGB = texture(albedo,atlas).rgb*tint;
    result = vec4(linearRGB*(.12+.92*sqrt(light)) + vec3(.05,.065,.085)*edge, 1.);
}
"""


class Renderer:
    def __init__(self, backend):
        ctx = self.ctx = moderngl.create_standalone_context(
            require=330, **({"backend": backend} if backend else {})
        )
        self.program = ctx.program(vertex_shader=VS, fragment_shader=FS)
        self.fbo = ctx.simple_framebuffer((512, 512), components=4)
        self.fbo.use()
        ctx.enable(moderngl.DEPTH_TEST)
        print(ctx.info["GL_RENDERER"], ctx.info["GL_VERSION"])

    def frame(self, meshes, zoom=0.91, image=None):
        self.fbo.clear(0.035, 0.055, 0.09, 0)
        self.program["zoom"].value = zoom
        image = image or Image.new("RGB", (1, 1), "white")
        tex = self.ctx.texture(image.size, 3, image.convert("RGB").tobytes())
        tex.build_mipmaps()
        tex.use(0)
        for (vertices, faces), tint in meshes:
            self.program["tint"].value = tuple(tint)
            vb = self.ctx.buffer(vertices.tobytes())
            ib = self.ctx.buffer(faces.tobytes())
            vao = self.ctx.vertex_array(
                self.program, [(vb, "3f 3f 2f", "p", "n", "uv")], ib
            )
            vao.render()
            vao.release()
            vb.release()
            ib.release()
        pixels = self.fbo.read(components=4)
        tex.release()
        return np.frombuffer(pixels, dtype=np.uint8).reshape(512, 512, 4)[::-1]


def study(renderer, raw, private, report):
    # Paired LOD0 and LOD2 views use the same source UV and base-colour image.
    # Saturn is geometry-only because the rings have independent materials.
    rows = []
    for name in "earth moon mars venus jupiter saturn bennu phobos ceres pluto".split():
        path = raw / (name + (".bds" if name == "phobos" else ".glb"))
        image = None
        if name not in ("phobos", "saturn"):
            (part,) = trimesh.load_scene(path, process=False).dump()
            image = part.visual.material.baseColorTexture
        frames = [
            renderer.frame(
                [(load_npz(private / f"{path.name}_{j}.npz"), (1, 1, 1))], image=image
            )
            for j in range(3)
        ]
        for j, frame in enumerate(frames):
            mask = frame[:, :, 3] > 0
            base = frames[0][:, :, 3] > 0
            overlap = mask & base
            if overlap.sum() < 1000:
                raise ValueError(f"Empty or tiny render for {name}")
            difference = np.abs(
                frames[0][overlap, :3].astype(float) - frame[overlap, :3]
            )
            rows.append(
                dict(
                    body_id=name,
                    lod=j,
                    source_albedo=image is not None,
                    covered_px=int(mask.sum()),
                    silhouette_IoU=round(float(overlap.sum() / (mask | base).sum()), 6),
                    common_rgb_mae_255=round(float(difference.mean()), 4),
                )
            )
    with (report / "SOURCE_RENDER_CHECK.csv").open(
        "w", newline="", encoding="utf8"
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def sheet(renderer, assets, report):
    models = assets / "models"
    definitions = json.loads((models / "dwarfs.json").read_text(encoding="utf8"))
    canvas = Image.new("RGB", (1500, 630), (9, 14, 23))
    draw = ImageDraw.Draw(canvas)

    def label(x, y, text, size=17, color="#9cb2cc", face="DejaVuSans.ttf"):
        try:
            font = ImageFont.truetype(face, size)
        except OSError:
            font = ImageFont.load_default(size)
        draw.text((x, y), text, fill=color, font=font)

    label(
        54,
        35,
        "EARTHTOSPACE    /    SHAPE STUDIES",
        17,
        "#92c8cf",
        "DejaVuSans-Bold.ttf",
    )
    label(1158, 35, "GFX-PREP  04      •      LOD 0", 17)
    draw.line((54, 84, 1446, 84), fill="#283849")
    for j, (name, spec) in enumerate(definitions.items()):
        x = 54 + j * 475
        meshes = [(load_npz(models / (spec["mesh"] + "_0.npz")), spec["tint"])]
        scale = 0.77
        if "ring_radius_km" in spec:
            mid = spec["ring_radius_km"] / spec["axes_km"][0]
            half = spec["ring_width_km"] / (2 * spec["axes_km"][0])
            meshes.append((ring(mid - half, mid + half), (0.68, 0.73, 0.81)))
            scale = 0.47
        img = Image.fromarray(renderer.frame(meshes, scale)).convert("RGB")
        canvas.paste(
            img.resize((430, 430), Image.Resampling.LANCZOS).crop((0, 40, 430, 400)),
            (x, 98),
        )
        label(x, 454, name.capitalize(), 31, "#e7eef4", "DejaVuSerif.ttf")
        axes = spec["axes_km"]
        length = " × ".join(map(str, axes)) if len(set(axes)) > 1 else str(axes[0])
        label(x, 507, ("Semi-axes  " if j == 0 else "Radius  ") + length + " km")
    draw.line((54, 557, 1446, 557), fill="#283849")
    label(
        54,
        578,
        "Generated geometry     /     Illustrative colour     /     Independent framing     /     No measured surface detail",
        16,
    )
    canvas.save(report / "DWARFS.png")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--backend", default="egl")
    cli.add_argument("--assets", type=Path, default=Path("../assets"))
    cli.add_argument("--raw", type=Path, default=Path("../raw"))
    cli.add_argument("--private", type=Path, default=Path("../private_models"))
    cli.add_argument("--report", type=Path, default=Path("../review"))
    cli.add_argument(
        "--research", action="store_true", help="compare local research geometry too"
    )
    args = cli.parse_args()
    args.report.mkdir(exist_ok=True, parents=True)
    renderer = Renderer(args.backend)
    sheet(renderer, args.assets, args.report)
    if args.research:
        study(renderer, args.raw, args.private, args.report)
