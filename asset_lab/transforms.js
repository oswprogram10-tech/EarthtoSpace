import { Euler, Quaternion, Matrix4 } from "three";
import { V, space } from "./kit.js";
const deg = Math.PI / 180;
export function orientation(n) {
  return new Quaternion().setFromEuler(
    new Euler((n.pitch ?? 0) * deg, n.yaw * deg, (n.roll ?? 0) * deg, "YXZ"),
  );
}
function setOrientation(n, q) {
  const e = new Euler().setFromQuaternion(q.normalize(), "YXZ");
  [n.pitch, n.yaw, n.roll] = [e.x, e.y, e.z].map((a) => +(a / deg).toFixed(9));
}
export function socket(n, id) {
  const s = space[n?.id]?.sockets.find((p) => p.id === id);
  if (!s) return null;
  const q = orientation(n);
  return {
    ...s,
    point: V(...s.position)
      .multiply(V(...n.scale))
      .applyQuaternion(q)
      .add(V(...n.pos)),
    dir: V(...s.direction)
      .normalize()
      .applyQuaternion(q),
    up: V(...(s.up || [0, 1, 0])).applyQuaternion(q),
  };
}
function basis(z, up) {
  const x = up.clone().cross(z).normalize();
  if (x.lengthSq() < 0.99) throw Error("Invalid socket frame");
  return new Quaternion().setFromRotationMatrix(
    new Matrix4().makeBasis(x, z.clone().cross(x), z),
  );
}
function solve(parent, a, child, b, twist) {
  const target = socket(parent, a);
  const local = socket({ ...child, pitch: 0, yaw: 0, roll: 0 }, b);
  if (!target || !local || !Number.isFinite(twist))
    throw Error("Invalid socket");
  const q = new Quaternion()
    .setFromAxisAngle(target.dir, twist * deg)
    .multiply(basis(target.dir.clone().negate(), target.up))
    .multiply(basis(local.dir, local.up).invert());
  const pos = target.point.clone().sub(
    V(...local.position)
      .multiply(V(...child.scale))
      .applyQuaternion(q),
  );
  return { q, pos };
}
// Stored link order is parent → child. Apply the rigid delta once to each reachable node.
export function moveBranch(s, n, change, linked = true) {
  const original = V(...n.pos),
    q = orientation(n);
  const dest = { ...n, ...change };
  const rotation = orientation(dest).multiply(q.invert()),
    offset = V(...dest.pos);
  if (linked) {
    const pending = [n.key],
      keys = new Set();
    while (pending.length) {
      const key = pending.pop();
      if (keys.has(key)) throw Error("Cycle or multiple parents");
      keys.add(key);
      for (let [[a], [b]] of s.links) if (a === key) pending.push(b);
    }
    for (let child of s.nodes)
      if (child !== n && keys.has(child.key)) {
        child.pos = V(...child.pos)
          .sub(original)
          .applyQuaternion(rotation)
          .add(offset)
          .toArray();
        setOrientation(child, rotation.clone().multiply(orientation(child)));
      }
  }
  Object.assign(n, change);
}
export function align(s, parent, a, child, b, twist = 0) {
  const { q, pos } = solve(parent, a, child, b, twist);
  const angles = {};
  setOrientation(angles, q);
  moveBranch(s, child, {
    ...angles,
    pos: pos.toArray().map((x) => +x.toFixed(9)),
  });
}
export function rejoin(s, n, twist = 0) {
  const link = s.links.find(([, child]) => child[0] === n.key);
  if (!link) throw Error("상위 연결이 없습니다");
  const [[key, a], [, b]] = link;
  align(
    s,
    s.nodes.find((m) => m.key === key),
    a,
    n,
    b,
    twist,
  );
}

// A free component may join only the component reachable from the scene root.
// Never steal an occupied socket or reparent part of the connected assembly.
export function snapNearest(s, child, twist = 0) {
  const root = s.nodes[0].key,
    used = new Set(),
    edges = new Map();
  for (const [[a, p], [b, q]] of s.links) {
    if (b === child.key) throw Error("상위 연결이 이미 있습니다");
    used.add(JSON.stringify([a, p]));
    used.add(JSON.stringify([b, q]));
    if (!edges.has(a)) edges.set(a, []);
    edges.get(a).push(b);
  }
  const connected = new Set([root]);
  for (const key of connected)
    for (const k of edges.get(key) || []) connected.add(k);
  if (connected.has(child.key)) throw Error("분리된 모듈을 선택하세요");
  const open = (n) =>
    space[n.id].sockets
      .filter((a) => !used.has(JSON.stringify([n.key, a.id])))
      .map((a) => socket(n, a.id));
  const mates = open(child);
  let best;
  for (const parent of s.nodes)
    if (connected.has(parent.key))
      for (const a of open(parent))
        for (const b of mates) {
          if (
            !a.accepts.includes(b.type) ||
            !b.accepts.includes(a.type) ||
            !a.families.includes(space[child.id].group)
          )
            continue;
          const distance = a.point.distanceToSquared(b.point);
          if (!best || distance < best.distance)
            best = { parent, a, b, distance };
        }
  if (!best) throw Error("호환되는 빈 소켓이 없습니다");
  const { parent, a, b } = best;
  align(s, parent, a.id, child, b.id, twist);
  s.links.push([
    [parent.key, a.id],
    [child.key, b.id],
  ]);
}
