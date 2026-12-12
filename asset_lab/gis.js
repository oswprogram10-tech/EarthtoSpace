import { CatmullRomCurve3 } from "three";
import { V, noise } from "./kit.js";
import coast from "./terrain/coast.json" with { type: "json" };
import river from "./terrain/river.json" with { type: "json" };
import mountain from "./terrain/mountain.json" with { type: "json" };
import plain from "./terrain/plain.json" with { type: "json" };
export const sites = { coast, river, mountain, plain };
export const labels = {
  coast: "해안 · 샌프란시스코",
  river: "하천 · 포틀랜드",
  mountain: "산악 · 볼더",
  plain: "평야 · 캔자스",
};
// Coordinates below are fractions of the DEM extent. The transport sketches are interpretive.
const paths = {
  coast: [
    ["port", [0.245, 0.5], [0.44, 0.5], [0.64, 0.42], [0.99, 0.48]],
    ["road", [0.4, 0.01], [0.42, 0.47], [0.52, 0.83], [0.51, 0.99]],
    ["road", [0.75, 0.01], [0.72, 0.42], [0.79, 0.99]],
    ["rail", [0.55, 0.01], [0.57, 0.34], [0.66, 0.65], [0.65, 0.99]],
  ],
  river: [
    ["road", [0.01, 0.38], [0.33, 0.34], [0.68, 0.41], [0.99, 0.32]],
    ["road", [0.01, 0.81], [0.38, 0.73], [0.76, 0.78], [0.99, 0.91]],
    ["road", [0.22, 0.01], [0.25, 0.43], [0.15, 0.99]],
    ["road", [0.76, 0.01], [0.69, 0.55], [0.81, 0.99]],
    ["rail", [0.01, 0.17], [0.47, 0.13], [0.76, 0.14], [0.99, 0.21]],
  ],
  mountain: [
    [
      "tunnel",
      [0.36, 0.44],
      [0.45, 0.36],
      [0.62, 0.28],
      [0.87, 0.31],
      [0.95, 0.07],
    ],
    [
      "road",
      [0.66, 0.99],
      [0.74, 0.73],
      [0.65, 0.51],
      [0.71, 0.26],
      [0.56, 0.09],
      [0.32, 0.07],
    ],
    [
      "rail",
      [0.01, 0.048],
      [0.32, 0.045],
      [0.65, 0.13],
      [0.85, 0.28],
      [0.91, 0.62],
      [0.96, 0.99],
    ],
  ],
  plain: [
    ["road", [0.01, 0.51], [0.42, 0.47], [0.99, 0.5]],
    ["road", [0.5, 0.01], [0.48, 0.48], [0.54, 0.99]],
    ["road", [0.01, 0.76], [0.5, 0.72], [0.99, 0.74]],
    ["road", [0.24, 0.01], [0.22, 0.63], [0.27, 0.99]],
    ["rail", [0.01, 0.05], [0.31, 0.15], [0.74, 0.31], [0.99, 0.32]],
  ],
};
export function projection(d) {
  const { nw, se, heights: h } = d;
  if (
    d.crs !== "EPSG:4326" ||
    nw?.length !== 2 ||
    se?.length !== 2 ||
    ![...nw, ...se].every(Number.isFinite) ||
    nw[0] >= se[0] ||
    nw[1] <= se[1] ||
    nw[1] > 85 ||
    se[1] < -85 ||
    nw[0] < -180 ||
    se[0] > 180
  )
    throw Error("Invalid WGS84 bounds");
  const r = h.length - 1,
    c = h[0].length - 1;
  if (
    r < 2 ||
    c < 2 ||
    r > 256 ||
    c > 256 ||
    h.some(
      (row) =>
        row.length !== c + 1 ||
        !row.every((v) => Number.isFinite(v) && v >= -12000 && v <= 9000),
    )
  )
    throw Error("Invalid DEM");
  const width =
      111320 * Math.cos(((nw[1] + se[1]) * Math.PI) / 360) * (se[0] - nw[0]),
    depth = 111320 * (nw[1] - se[1]);
  if (
    Math.min(width, depth) < 200 ||
    Math.max(width, depth) > 50000 ||
    width / depth > 4 ||
    depth / width > 4
  )
    throw Error("Use a local DEM, aspect 1:4 to 4:1");
  const scale = 240 / Math.max(width, depth),
    w = width * scale,
    l = depth * scale;
  const sea = d.waterLevel ?? { coast: 1, river: 5.65 }[d.name] ?? null;
  if (sea !== null && !Number.isFinite(sea)) throw Error("Invalid water level");
  const floor = Math.min(...h.map((row) => Math.min(...row))),
    base = sea ?? floor;
  const pos = ([u, v]) => [(u - 0.5) * w, (v - 0.5) * l];
  const project = ([x, y]) =>
    pos([(x - nw[0]) / (se[0] - nw[0]), (nw[1] - y) / (nw[1] - se[1])]);
  // Piecewise-linear interpolation on the same diagonal as the rendered triangles.
  function raw(x, z) {
    const u = Math.max(0, Math.min(c, (x / w + 0.5) * c)),
      v = Math.max(0, Math.min(r, (z / l + 0.5) * r));
    const i = Math.min(c - 1, Math.floor(u)),
      j = Math.min(r - 1, Math.floor(v)),
      a = u - i,
      b = v - j;
    return a + b <= 1
      ? h[j][i] * (1 - a - b) + h[j][i + 1] * a + h[j + 1][i] * b
      : h[j + 1][i + 1] * (a + b - 1) +
          h[j + 1][i] * (1 - a) +
          h[j][i + 1] * (1 - b);
  }
  const height = (x, z) => (raw(x, z) - base) * scale;
  const wet = (x, z) => sea !== null && raw(x, z) <= sea;
  return { r, c, scale, w, l, sea, pos, project, raw, height, wet };
}
function routePoints(d, geo) {
  if (!d.routes)
    return (paths[d.name] || []).map(([kind, ...coords]) => ({
      kind,
      points: coords.map(geo.pos),
    }));
  if (
    d.routes.type !== "FeatureCollection" ||
    !Array.isArray(d.routes.features) ||
    d.routes.features.length > 50
  )
    throw Error("Invalid GeoJSON");
  return d.routes.features.map(({ geometry, properties }) => {
    const kind = properties?.kind,
      coords = geometry?.coordinates;
    if (
      !["road", "rail", "tunnel", "port"].includes(kind) ||
      geometry.type !== "LineString" ||
      coords.length < 2 ||
      coords.length > 512
    )
      throw Error("Invalid transport LineString");
    const points = coords.map((pair) => {
      if (pair.length < 2 || !pair.every(Number.isFinite))
        throw Error("Invalid coordinate");
      const [x, z] = geo.project(pair);
      if (Math.abs(x) > geo.w / 2 + 0.001 || Math.abs(z) > geo.l / 2 + 0.001)
        throw Error("Route outside DEM");
      return [x, z];
    });
    return { kind, points };
  });
}
function corridor({ kind, points }, g) {
  const curve = new CatmullRomCurve3(points.map(([x, z]) => V(x, 0, z)));
  if (curve.getLength() < 1 || curve.getLength() > 2500)
    throw Error("Route length out of range");
  const count = Math.ceil(curve.getLength() / 1.6);
  const chain = curve.getSpacedPoints(count).map(({ x, z }) => {
    const wet = g.wet(x, z);
    const y = Math.max(
      ...[-1.6, 0, 1.6].flatMap((a) =>
        [-1.6, 0, 1.6].map((b) => g.height(x + a, z + b)),
      ),
    );
    return {
      x,
      z,
      wet,
      y:
        Math.max(y, g.sea === null ? -Infinity : kind === "port" ? 0.65 : 1.5) +
        (kind === "rail" ? 0.26 : 0.14),
    };
  });
  // Bound the visual approach grade from both sides, including bridge abutments.
  for (let dir of [1, -1])
    for (let i = dir === 1 ? 1 : count - 1; i >= 0 && i <= count; i += dir) {
      const a = chain[i - dir],
        b = chain[i];
      b.y = Math.max(b.y, a.y - Math.hypot(a.x - b.x, a.z - b.z) * 0.16);
    }
  return { kind, chain };
}
export function footprint(g, x, z, r) {
  let min = Infinity,
    max = -Infinity,
    wet = false;
  for (let a of [-1, -0.5, 0, 0.5, 1])
    for (let b of [-1, -0.5, 0, 0.5, 1]) {
      const h = g.height(x + a * r, z + b * r);
      min = Math.min(h, min);
      max = Math.max(h, max);
      wet ||= g.wet(x + a * r, z + b * r);
    }
  return { min, max, wet, slope: (max - min) / (r * 2) };
}
export function populate(s, d, node) {
  const g = projection(d),
    c = s.c,
    rand = (i, k) => noise(c.seed, i, k, 19);
  s.gis = d;
  s.network = routePoints(d, g)
    .filter(({ kind }) => (kind === "rail" ? c.rail : c.road))
    .map((line) => corridor(line, g));
  s.junctions = junctions(s.network, g);
  s.nodes.push(node("site", "scape"));
  s.rejected = { water: 0, slope: 0 };
  const used = [];
  for (const { kind, chain } of s.network) {
    if (kind === "port" && c.port) {
      const p = chain[0],
        n = node("quay", "port", p.x, p.y - 0.64, p.z);
      n.key += "-" + s.nodes.length;
      n.zone = "harbor";
      s.nodes.push(n);
      used.push([p.x, p.z, 8]);
    }
  }
  const scale = Math.min(g.w, g.l) / 240;
  const attempts = Math.round(
    2200 * c.density * Math.min(1, Math.log10(1 + c.population) / 5.5) * scale,
  );
  const center =
    d.name === "mountain"
      ? [0.78, 0.25]
      : d.name === "coast"
        ? [0.6, 0.46]
        : [0.5, 0.5];
  for (let i = 0; i < attempts; i++) {
    const [x, z] = g.pos([0.04 + 0.92 * rand(i, 1), 0.04 + 0.92 * rand(i, 2)]);
    if (Math.abs(x) > g.w / 2 - 6 || Math.abs(z) > g.l / 2 - 6) continue;
    const dist = Math.hypot(
      x / g.w + 0.5 - center[0],
      z / g.l + 0.5 - center[1],
    );
    let closest = null,
      delta = Infinity;
    for (let line of s.network)
      for (let j = 0; j < line.chain.length; j++) {
        const a = line.chain[j],
          dd = (a.x - x) ** 2 + (a.z - z) ** 2;
        if (dd < delta) {
          closest = [line, j];
          delta = dd;
        }
      }
    const roadDist = Math.sqrt(delta);
    if (
      roadDist < 6.6 ||
      (roadDist > 30 && rand(i, 7) > 0.18) ||
      rand(i, 4) > 0.96 - dist * 0.62
    )
      continue;
    if (used.some(([a, b, r]) => Math.hypot(x - a, z - b) < r + 5.1)) continue;
    const site = footprint(g, x, z, 4.8);
    if (site.wet) {
      s.rejected.water++;
      continue;
    }
    if (site.slope > Math.min(c.slopeLimit, 0.18)) {
      s.rejected.slope++;
      continue;
    }
    const industrial =
      closest?.[0].kind === "rail" && roadDist < 22 && rand(i, 6) < c.industry;
    let id = industrial
      ? "factory"
      : dist < 0.21
        ? "tower"
        : d.name === "plain" && dist > 0.37
          ? "field"
          : "house";
    let yaw = 0;
    if (closest) {
      const [{ chain }, j] = closest,
        a = chain[Math.max(j - 1, 0)],
        b = chain[Math.min(j + 1, chain.length - 1)];
      yaw = (-Math.atan2(b.z - a.z, b.x - a.x) * 180) / Math.PI;
    }
    let n = node("lot" + i, id, x, site.max + 0.035, z, yaw);
    n.zone = industrial ? "industry" : id === "tower" ? "center" : "housing";
    n.variant = i % 5;
    n.scale = [0.74, 0.72 + rand(i, 5) * 0.29, 0.74];
    n.pad = site.min - 0.15;
    s.nodes.push(n);
    used.push([x, z, 5.1]);
  }
  return s;
}
// A shared triangulated surface, water plane and route deck. No per-cell meshes.
export function landscape(s, p) {
  const g = projection(s.gis),
    { w, l, c, r } = g,
    positions = [],
    indices = [],
    tones = [];
  for (let j = 0; j <= r; j++)
    for (let i = 0; i <= c; i++) {
      const [x, z] = g.pos([i / c, j / r]),
        y = g.height(x, z),
        id = j * (c + 1) + i;
      positions.push(x, y, z);
      tones.push(Math.min(1, Math.max(0, y / 36)));
      if (j < r && i < c)
        indices.push(id, id + c + 1, id + 1, id + 1, id + c + 1, id + c + 2);
    }
  p.surface(5, positions, indices, tones);
  if (g.sea !== null) p.box(6, 0, -0.09, 0, w, 0.18, l);
  for (let n of s.nodes)
    if (n.pad !== undefined) {
      const top = n.pos[1],
        depth = top - n.pad;
      if (depth > 0)
        p.box(
          7,
          n.pos[0],
          top - depth / 2,
          n.pos[2],
          6.1,
          depth,
          5.6,
          0,
          (n.yaw * Math.PI) / 180,
        );
    }
  for (const line of s.network) drawRoute(p, line, g);
  for (const { i, j, x, y, z } of s.junctions) {
    if (s.network[i].kind !== "rail" && s.network[j].kind !== "rail")
      p.cyl(2, x, y + 0.014, z, 1.9, 1.9, 0.06, 0, 10);
  }
}
function drawRoute(p, { kind, chain }, g) {
  const rail = kind === "rail",
    width = rail ? 1.18 : 1.75;
  const profile = chain.map((a, i) => {
    const prev = chain[Math.max(i - 1, 0)],
      next = chain[Math.min(i + 1, chain.length - 1)];
    const angle = Math.atan2(next.z - prev.z, next.x - prev.x);
    return { ...a, angle, ux: -Math.sin(angle), uz: Math.cos(angle) };
  });
  function ribbon(offset, half, height, slot, active = () => true) {
    const pos = [],
      idx = [];
    profile.forEach((a, i) => {
      for (let k of [offset - half, offset + half])
        pos.push(a.x + a.ux * k, a.y + height, a.z + a.uz * k);
      const j = i * 2;
      if (i && active(a, i)) idx.push(j - 2, j - 1, j, j, j - 1, j + 1);
    });
    if (idx.length) p.surface(slot, pos, idx);
  }
  ribbon(0, width, 0, rail ? 7 : 2);
  if (rail) for (let side of [-0.64, 0.64]) ribbon(side, 0.1, 0.12, 2);
  else ribbon(0, 0.065, 0.035, 0, (a, i) => i % 3 !== 0);
  for (let k of [-1, 1])
    ribbon(
      k * (width - 0.12),
      0.1,
      0.13,
      0,
      (a, i) => a.wet || profile[i - 1].wet,
    );
  // Join side walls and soffit below the carriageway, with clearance above the pier caps.
  const walls = [],
    faces = [];
  for (let i = 1; i < profile.length; i++) {
    const a = profile[i - 1],
      b = profile[i];
    if (!a.wet && !b.wet) continue;
    const pt = (v, side, dy) => [
      v.x + side * width * v.ux,
      v.y + dy,
      v.z + side * width * v.uz,
    ];
    function quad(a, b, c, d) {
      const j = walls.length / 3;
      walls.push(...a, ...b, ...c, ...d);
      faces.push(j, j + 1, j + 2, j, j + 2, j + 3);
    }
    for (const k of [-1, 1]) {
      const [u, v] = k === 1 ? [a, b] : [b, a];
      quad(pt(u, k, 0), pt(u, k, -0.38), pt(v, k, -0.38), pt(v, k, 0));
    }
    quad(pt(a, -1, -0.38), pt(b, -1, -0.38), pt(b, 1, -0.38), pt(a, 1, -0.38));
  }
  if (faces.length) p.surface(7, walls, faces);
  profile.forEach((a, i) => {
    if (rail && p.lod === 0 && i % 2 === 0)
      p.box(1, a.x, a.y + 0.05, a.z, 0.22, 0.08, 2.28, 0, -a.angle);
    if (a.wet && i % 6 === 0)
      p.box(
        7,
        a.x,
        a.y / 2 - 0.24,
        a.z,
        1,
        a.y - 0.08,
        width * 1.6,
        0,
        -a.angle,
      );
  });
  if (kind === "tunnel") {
    const a = profile[0],
      point = (d, y) => [a.x + d * a.ux, a.y + y, a.z + d * a.uz];
    for (let k of [-1, 1])
      p.box(7, ...point(k * 2.12, 1.32), 1.8, 2.64, 0.68, 0, -a.angle);
    for (let i = 0; i < 10; i++) {
      const u = (Math.PI * i) / 10,
        v = (Math.PI * (i + 1)) / 10;
      p.rod(
        7,
        point(2.12 * Math.cos(u), 2.6 + 2.12 * Math.sin(u)),
        point(2.12 * Math.cos(v), 2.6 + 2.12 * Math.sin(v)),
        0.46,
      );
    }
    p.box(3, a.x, a.y + 1.3, a.z, 0.32, 2.6, 3.7, 0, -a.angle);
    // Recessed arched face, with terraced retaining walls behind the portal.
    p.rod(
      3,
      [
        a.x - 0.16 * Math.cos(a.angle),
        a.y + 2.6,
        a.z - 0.16 * Math.sin(a.angle),
      ],
      [
        a.x + 0.16 * Math.cos(a.angle),
        a.y + 2.6,
        a.z + 0.16 * Math.sin(a.angle),
      ],
      1.91,
    );
    for (let j = 0; j < 3; j++) {
      const h = 5.6 - j * 0.8,
        depth = 1.6 * j + 1.1;
      p.box(
        7,
        a.x - depth * Math.cos(a.angle),
        a.y + h / 2 - 0.6,
        a.z - depth * Math.sin(a.angle),
        1.65,
        h,
        6.1 + j * 0.6,
        0,
        -a.angle,
      );
    }
  }
}
// Split both strips at each 2D intersection. The two polylines share a 3D centre.
function junctions(lines, g) {
  const events = [];
  const cross = (x, z, u, v) => x * v - z * u;
  for (let i = 0; i < lines.length; i++)
    for (let j = i + 1; j < lines.length; j++) {
      const a = lines[i].chain,
        b = lines[j].chain;
      for (let u = 1; u < a.length; u++)
        for (let v = 1; v < b.length; v++) {
          const p = a[u - 1],
            q = b[v - 1];
          const dx = a[u].x - p.x,
            dz = a[u].z - p.z,
            ex = b[v].x - q.x,
            ez = b[v].z - q.z;
          const det = cross(dx, dz, ex, ez);
          if (Math.abs(det) < 1e-8) continue;
          const s = cross(q.x - p.x, q.z - p.z, ex, ez) / det,
            t = cross(q.x - p.x, q.z - p.z, dx, dz) / det;
          if (s < 0 || s > 1 || t < 0 || t > 1) continue;
          const x = p.x + s * dx,
            z = p.z + s * dz;
          if (
            events.some(
              (e) =>
                Math.hypot(x - e.x, z - e.z) < 0.00001 &&
                e.i === i &&
                e.j === j,
            )
          )
            continue;
          events.push({
            i,
            j,
            x,
            z,
            y: Math.max(p.y, q.y, a[u].y, b[v].y),
            wet: g.wet(x, z),
            u,
            v,
            s,
            t,
          });
        }
    }
  for (const [i, line] of lines.entries()) {
    const edits = events
      .filter((e) => e.i === i || e.j === i)
      .map((e) => ({
        index: e.i === i ? e.u : e.v,
        t: e.i === i ? e.s : e.t,
        e,
      }));
    edits.sort((a, b) => b.index - a.index || b.t - a.t);
    for (const { index, t, e } of edits) {
      const joint = { x: e.x, z: e.z, y: e.y, wet: e.wet, junction: true };
      if (t < 1e-6) line.chain[index - 1] = joint;
      else if (t > 1 - 1e-6) line.chain[index] = joint;
      else line.chain.splice(index, 0, joint);
      for (const p of line.chain) {
        const dist = Math.hypot(p.x - e.x, p.z - e.z);
        if (dist < 4 && !p.junction) p.y += (e.y - p.y) * (1 - dist / 4);
      }
    }
  }
  return events.map(({ i, j, x, y, z }) => ({ i, j, x, y, z }));
}
