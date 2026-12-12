// Keep the full instance pool and persisted nodes intact. Only change the draw prefix.
import { noise } from "./kit.js";
export function priority(n) {
  if (
    ![
      "housing",
      "commerce",
      "outskirts",
      "agriculture",
      "harbor-side",
    ].includes(n.zone)
  )
    return 0;
  let key = 0;
  for (let ch of n.key) key = (key * 31 + ch.charCodeAt(0)) | 0;
  return noise(27, key, 51);
}
export function visibleDensity(m, camera, viewportHeight, enabled = true) {
  let visible = 0,
    total = 0;
  for (const batch of m.root.children) {
    const ranks = batch.userData.ranks;
    if (!ranks) continue;
    total += ranks.length;
    const size = batch.geometry.boundingBox
      .getSize(camera.position.clone())
      .length();
    const distance = Math.max(
      1,
      camera.position.distanceTo(m.bounds.getCenter(camera.position.clone())),
    );
    const diameter =
      (size * viewportHeight) /
      (2 * distance * Math.tan((camera.fov * Math.PI) / 360));
    const threshold = enabled ? Math.min(1, Math.max(0.11, diameter / 33)) : 1;
    let k = ranks.length;
    while (k > 0 && ranks[k - 1] > threshold) k--;
    batch.count = k;
    visible += k;
  }
  return { visible, total };
}
