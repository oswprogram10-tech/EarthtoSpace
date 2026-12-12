import { ground, register, rad, styles, noise } from "./kit.js";
const set = (family, rows) => register(ground, family, rows),
  sign = [-1, 1];
function roof(p, y, w, d, m = 1, x = 0, z = 0) {
  const { box, style } = p,
    [rise, lip] = styles[style],
    r = ((rise * d) / 6) * (0.89 + 0.21 * noise(p.seed, 4, 7));
  if (!r) {
    box(m, x, y + 0.16, z, w + 0.3, 0.32, d + 0.3);
    if (p.fine)
      for (const s of sign)
        box(0, x + (s * w) / 2, y + 0.44, z, 0.21, 0.37, d + 0.25);
    return;
  }
  for (const s of sign)
    box(
      m,
      x,
      y + r / 2,
      z + s * (d / 4 + lip / 2),
      w + lip * 2,
      0.23,
      Math.hypot(d / 2 + lip, r) + 0.12,
      s * Math.atan2(r, d / 2 + lip),
    );
  if (p.lod < 2) box(2, x, y + r, z, w + lip * 2 + 0.14, 0.25, 0.25);
  p.gable(0, x, y, z, w, r, d + 2 * lip);
}
function floor(p, y, w, d, m = 0) {
  const { box, fine, era } = p;
  box(m, 0, y + 1.4, 0, w, 2.8, d);
  box(2, 0, y + 2.86, 0, w + 0.25, 0.28, d + 0.25);
  if (p.lod === 2) return;
  for (const s of sign) {
    for (let k = -1; k <= 1; k++)
      box(
        3,
        k * w * 0.315,
        y + 1.59,
        (s * d) / 2,
        w * (era < 3 ? 0.16 : 0.284),
        1.36,
        0.09,
      );
    if (fine) {
      for (const k of sign)
        box(3, (s * w) / 2, y + 1.59, k * d * 0.235, 0.1, 1.36, d * 0.29);
      if (styles[p.style][2] || era >= 5)
        box(4, 0, y + 0.72, s * (d / 2 + 0.32), w * 0.88, 0.12, 0.72);
      else box(0, 0, y + 0.84, s * (d / 2 + 0.09), w, 0.12, 0.28);
    }
  }
}
function house(p, tower = false) {
  const { box, era, seed, fine } = p,
    n =
      p.floors ||
      (tower ? [0, 2, 3, 4, 6, 8, 11] : [0, 1, 2, 2, 3, 4, 5])[era] +
        (noise(seed, 1, 1) > 0.62 ? 1 : 0);
  const w = tower ? 7.6 : 6.6,
    d = 5.4;
  const wall = era === 2 ? 1 : era >= 4 ? 0 : noise(seed, 1, 3) < 0.42 ? 7 : 0;
  if (p.lod === 2) {
    const setback = era >= 5 && n > 2 ? 2 : 0;
    box(wall, 0, 1.5 * (n - setback), 0, w, 3 * (n - setback), d);
    if (setback) box(7, 0, 3 * n - 3, 0, w - 1, 6, d);
  } else {
    for (let i = 0; i < n; i++)
      floor(p, i * 3, w - (era >= 5 && i >= n - 2 ? 1 : 0), d, wall);
    box(2, 0, 1.1, d / 2 + 0.1, 1.32, 2.2, 0.24);
    box(4, 0, 2.3, d / 2 + 0.4, 1.9, 0.14, 0.9);
    if (fine) {
      for (const side of sign)
        box(7, side * 0.74, 1.1, d / 2 + 0.2, 0.16, 2.2, 0.24);
      box(3, 0, 1.53, d / 2 + 0.23, 0.92, 0.66, 0.08);
      box(7, 0, 0.1, d / 2 + 0.57, 1.9, 0.2, 0.7);
      for (const side of sign)
        for (let i = 0; i < n; i++) {
          for (let k = -1; k <= 1; k++)
            box(
              7,
              k * w * 0.315,
              3 * i + 1.59,
              side * (d / 2 + 0.06),
              0.075,
              1.39,
              0.06,
            );
          if (styles[p.style][2])
            box(7, 0, 3 * i + 2.41, side * (d / 2 + 0.35), w, 0.16, 0.88);
          else if (era <= 2)
            for (let j of sign)
              box(
                2,
                j * (w / 2 - 0.19),
                3 * i + 1.5,
                side * (d / 2 + 0.04),
                0.17,
                2.98,
                0.16,
              );
        }
    }
  }
  if (era < 4) {
    roof(p, n * 3, w, d, era === 2 ? 2 : 1);
    box(1, 1.7, n * 3 + 1.25, -1, 0.73, 2.8, 0.8);
  } else {
    box(7, 0, n * 3 + 0.52, 0, w * 0.57, 1, d * 0.68);
    if (fine)
      for (const s of sign) box(4, (s * w) / 2, 1.5 * n, 0, 0.16, 3 * n, 0.5);
  }
}
function stack({ cyl, fine }, x = 0, z = 0, h = 11) {
  cyl(1, x, h / 2, z, 0.49, 0.91, h);
  cyl(2, x, h - 0.12, z, 0.62, 0.62, 0.36);
  if (fine)
    for (let i = 1; i < 4; i++) cyl(0, x, h - i * 0.84, z, 0.63, 0.65, 0.25);
}
function shed(p, x = 0, z = 0, w = 6, d = 6, h = 4) {
  p.box(p.era < 3 ? 1 : 7, x, h / 2, z, w, h, d);
  roof(p, h, w, d, 2, x, z);
  if (p.lod < 2) {
    if (p.fine)
      for (let i = 1; i < 6; i++)
        p.box(7, x, i * h * 0.116, z + d / 2 + 0.09, w * 0.55, 0.06, 0.04);
    p.box(3, x, h * 0.36, z + d / 2, w * 0.56, h * 0.72, 0.14);
    if (p.fine)
      for (let i = -1; i <= 1; i++)
        p.box(
          2,
          x + w / 2,
          h * 0.67,
          z + i * d * 0.3,
          0.13,
          h * 0.31,
          d * 0.22,
        );
  }
}
function tank({ cyl, ring, fine }, x = 0, z = 0, h = 5, r = 1.45) {
  cyl(7, x, h / 2, z, r, r, h);
  cyl(0, x, h + 0.36, z, 0.3, r, 0.72);
  if (fine)
    for (const k of [0.13, 0.78, 0.91]) ring(2, x, k * h, z, r, 0.07, "y");
}
function crane({ box, rod, fine }, x = 0, z = 0) {
  for (const s of sign) {
    box(4, x + s * 0.51, 3.7, z, 0.21, 7.4, 0.34);
    if (fine)
      for (let i = 1; i < 7; i++)
        rod(4, [x + s * 0.51, i, z], [x - s * 0.51, i + 1, z], 0.055);
  }
  box(4, x + 0.6, 6.2, z, 6.4, 0.33, 0.45);
  box(2, x - 2, 6, z, 1.2, 0.84, 1);
  rod(2, [x, 7.4, z], [x + 3.6, 6.35, z]);
  rod(2, [x + 3, 6.1, z], [x + 3, 3.8, z], 0.045);
  box(2, x + 3, 3.7, z, 0.38, 0.31, 0.4);
}
function dish({ cyl, rod, ball }, x = 0, y = 0, z = 0) {
  cyl(2, x, y + 1.4, z, 0.19, 0.46, 2.8);
  cyl(0, x, y + 3, z, 2, 0.4, 1, 0, 16, 0.42);
  rod(4, [x, y + 3, z], [x, y + 4.9, z + 0.9]);
  ball(2, x, y + 4.9, z + 0.9, 0.22);
}
function power(p, x = 0, z = 0) {
  for (let k = -1; k <= 1; k++) {
    p.cyl(2, x + k * 2, 1, z, 0.09, 0.16, 2);
    p.box(3, x + k * 2, 2, z, 1.91, 0.2, 5, 0.0, 0, 0.35);
  }
}
set("주거", [
  ["base", "석조 기초", 1, (p) => p.box(7, 0, 0.22, 0, 8, 0.44, 7)],
  [
    "wall",
    "벽체와 창호",
    1,
    (p) => {
      p.box(0, 0, 1.5, 0, 6, 3, 0.3);
      for (let x of sign) p.box(3, x * 1.45, 1.6, 0.15, 1.3, 1.6, 0.13);
    },
  ],
  ["roof", "지역 지붕", 1, (p) => roof(p, 0.14, 6, 5)],
  ["floor", "반복 층", 1, (p) => floor(p, 0, 7, 6)],
  [
    "steps",
    "현관 계단",
    1,
    (p) => {
      for (let i = 1; i <= 5; i++)
        p.box(7, 0, i * 0.11, -i * 0.45, 3, i * 0.22, 0.45);
    },
  ],
  ["house", "시대별 주택", 1, (p) => house(p)],
  ["tower", "도심 업무동", 1, (p) => house(p, true)],
]);
set("산업", [
  ["warehouse", "창고", 1, (p) => shed(p)],
  ["stack", "산업 굴뚝", 1, (p) => stack(p)],
  ["tank", "저장 탱크", 2, (p) => tank(p)],
  [
    "factory",
    "공장동",
    1,
    (p) => {
      shed(p, -1.6, 0, 5.3, 7, p.era < 3 ? 4 : 5.5);
      if (p.era < 4) stack(p, 2.9, -2, 8 + p.era);
      else tank(p, 2.8, -2, 5);
      if (p.era > 1) tank(p, 2.8, 1.9, 3);
      if (p.era >= 5)
        for (let i = -1; i <= 1; i++) p.box(4, -1.6, 4 + i, 3.55, 5, 0.2, 0.18);
    },
    "earth_steel_mill",
  ],
  ["crane", "산업 크레인", 1, (p) => crane(p)],
  [
    "pipe",
    "배관 랙",
    2,
    (p) => {
      for (let i of sign) {
        p.box(7, 3 * i, 1, 0, 0.25, 2, 2);
        p.rod(2, [-5, 2, i * 0.5], [5, 2, i * 0.5], 0.35);
      }
    },
  ],
  [
    "conveyor",
    "경사 컨베이어",
    2,
    (p) => {
      p.box(2, 0, 2, 0, 9, 0.4, 1.5, 0, 0, 0.35);
      p.box(4, 3, 1.5, 0, 0.5, 3, 1);
    },
  ],
  [
    "cooler",
    "냉각탑",
    3,
    (p) => {
      p.cyl(7, 0, 3, 0, 1.6, 3, 6);
      p.cyl(0, 0, 7.5, 0, 2, 1.6, 3);
      p.cyl(2, 0, 9, 0, 1.83, 1.83, 0.1);
    },
    "earth_power_plant",
  ],
]);
set("농업", [
  [
    "barn",
    "헛간과 곡물 사일로",
    1,
    (p) => {
      shed(p, -1.5, 0, 5, 5, 3);
      tank(p, 2.7, -1);
    },
    "earth_farm",
  ],
  [
    "field",
    "경작지",
    1,
    (p) => {
      p.box(5, 0, 0.08, 0, 9, 0.16, 9);
      if (p.lod < 2)
        for (let i = -4; i <= 4; i++) p.box(4, i, 0.22, 0, 0.6, 0.2, 9);
    },
    "earth_farm",
  ],
  [
    "glass",
    "온실",
    2,
    (p) => {
      for (let x of sign) {
        p.box(5, x * 2, 1, 0, 3.7, 2, 7);
        roof(p, 2, 3.1, 7, 6, x * 2);
        if (p.fine)
          for (let i = -3; i <= 3; i++) p.box(0, x * 3.85, 1, i, 0.1, 2, 0.1);
      }
    },
  ],
  [
    "ranch",
    "울타리 목장",
    1,
    (p) => {
      shed(p, 0, -1, 4, 3, 2.3);
      for (let s of sign) {
        p.box(1, 4 * s, 0.7, 0, 0.2, 1, 8);
        p.box(1, 0, 0.7, 4 * s, 8, 1, 0.2);
      }
    },
  ],
]);
function road(p, kind) {
  let { box, lod } = p;
  box(2, 0, 0.1, 0, 12, 0.2, 4);
  if (kind === "cross") for (let s of sign) box(2, 0, 0.1, s * 4, 4, 0.2, 4);
  if (kind === "bridge")
    for (let s of sign) box(0, 0, 0.43, 1.9 * s, 12, 0.46, 0.2);
  if (kind === "tunnel") {
    for (let s of sign) box(7, 0, 1.8, 2.18 * s, 3, 3.6, 0.5);
    box(7, 0, 3.7, 0, 3, 0.5, 5);
  }
  if (lod === 0)
    for (let x = -5; x <= 5; x += 2) box(0, x, 0.214, 0, 1, 0.022, 0.11);
}
function rail(p) {
  p.box(7, 0, 0.07, 0, 12, 0.14, 3);
  for (let s of sign) p.box(2, 0, 0.24, 0.76 * s, 12, 0.2, 0.17);
  if (p.fine)
    for (let i = -5; i <= 5; i++) p.box(1, i, 0.17, 0, 0.28, 0.08, 2.7);
}
function platform(p, z = 0) {
  p.box(7, 0, 0.44, z, 11, 0.88, 2.6);
  for (let s of sign) p.box(2, s * 4.5, 2, z, 0.22, 3, 0.24);
  p.box(1, 0, 3.6, z, 10, 0.3, 2.8);
}
set("교통", [
  ["road", "직선 도로", 1, (p) => road(p)],
  ["cross", "교차로", 1, (p) => road(p, "cross")],
  ["bridge", "교량", 1, (p) => road(p, "bridge")],
  ["tunnel", "터널 입구", 1, (p) => road(p, "tunnel")],
  [
    "curve",
    "곡선 도로",
    1,
    (p) => {
      const n = p.fine ? 16 : 6;
      for (let i = 0; i < n; i++) {
        const a = (rad * (i + 0.5)) / n;
        p.box(
          2,
          -6 + 6 * Math.sin(a),
          0.1,
          6 - 6 * Math.cos(a),
          (8.1 * rad) / n,
          0.2,
          4,
          0,
          -a,
        );
      }
    },
  ],
  ["rail", "선로", 1, rail],
  ["platform", "승강장", 1, (p) => platform(p)],
  [
    "station",
    "철도역",
    1,
    (p) => {
      platform(p, 4.6);
      shed(p, 0, -0.8, 8, 4.8);
      p.box(4, 0, 4.1, 1.8, 1.3, 1.3, 0.2);
    },
  ],
  [
    "depot",
    "차고와 차량기지",
    2,
    (p) => {
      for (let s of sign) shed(p, s * 2.45, 0, 4.3, 7, 3);
    },
  ],
  [
    "port",
    "하역 부두",
    1,
    (p) => {
      p.box(7, 0, 0.32, 0, 10, 0.64, 11);
      crane(p, 0, -2);
      for (let i = -1; i <= 1; i++) p.box(i + 2, i * 2.6, 1.53, 2, 2.3, 1.8, 4);
    },
  ],
  ["hangar", "격납고", 3, (p) => shed(p, 0, 0, 8, 8, 5)],
  [
    "terminal",
    "공항 터미널",
    3,
    (p) => {
      p.box(7, 0, 1.6, 0, 10, 3.2, 5);
      p.box(3, 0, 2, 0, 10.1, 1.7, 5.1);
      p.cyl(0, 3, 4, 0, 0.58, 0.87, 8);
      p.cyl(3, 3, 8, 0, 1.7, 1.28, 1.9);
    },
  ],
]);
set("전력·연구", [
  ["solar", "태양광", 4, (p) => power(p)],
  ["dish", "추적 전파망원경", 3, (p) => dish(p)],
  [
    "wind",
    "풍력 터빈",
    4,
    (p) => {
      p.cyl(0, 0, 5, 0, 0.2, 0.49, 10);
      for (let i = 0; i < 3; i++) {
        let a = (i * Math.PI * 2) / 3;
        p.box(
          0,
          2.3 * Math.sin(a),
          10 + 2.3 * Math.cos(a),
          0.42,
          0.42,
          4.6,
          0.16,
          0,
          0,
          -a,
        );
      }
      p.ball(4, 0, 10, 0.42, 0.5);
    },
  ],
  [
    "grid",
    "송전탑",
    2,
    (p) => {
      for (let s of sign) {
        p.rod(2, [s * 2, 0.06, 0], [0, 8, 0], 0.22);
        p.box(2, 0, 6 + s, 0, 6, 0.21, 0.4);
        p.cyl(4, s * 2.7, 6.56, 0, 0.18, 0.18, 1);
      }
    },
  ],
  [
    "lab",
    "연구소",
    3,
    (p) => {
      floor(p, 0, 8, 7);
      dish(p, 0, 3, 0);
    },
  ],
]);
function pad(p) {
  p.cyl(2, 0, 0.21, 0, 4.8, 4.8, 0.42);
  p.ring(4, 0, 0.42, 0, 3.8, 0.11, "y");
}
set("발사 지원", [
  ["landing", "착륙장", 4, pad],
  [
    "launch",
    "발사대와 지원탑",
    3,
    (p) => {
      pad(p);
      crane(p, -2, 0);
      p.cyl(0, 1, 5, 0, 1, 1, 9);
      p.cyl(4, 1, 10.5, 0, 0.15, 1, 2);
      p.cyl(2, 1, 3, 0, 1.04, 1.04, 0.76);
    },
    "spaceport",
  ],
  ["assembly", "조립동", 3, (p) => shed(p, 0, 0, 8, 7, 12), "spaceport"],
  [
    "fuel",
    "연료 저장소",
    3,
    (p) => {
      for (let s of sign) tank(p, s * 2, 0, 6, 1.9);
    },
  ],
  [
    "control",
    "관제동",
    3,
    (p) => {
      floor(p, 0, 6, 5);
      floor(p, 3, 8, 6);
      dish(p, 0, 6, 0);
    },
  ],
]);
set("지형", [
  ["land", "지형 셀", 1, (p) => p.box(5, 0, -0.5, 0, 12, 1, 12)],
  ["water", "수면 셀", 1, (p) => p.box(6, 0, -0.5, 0, 12, 1, 12)],
]);
set("교통", [
  [
    "crossing",
    "건널목",
    1,
    (p) => {
      rail(p);
      for (let s of sign) p.box(2, 0, 0.1, s * 3.75, 4, 0.2, 4.5);
    },
  ],
  [
    "viaduct",
    "철도 교량",
    1,
    (p) => {
      rail(p);
      for (let s of sign) p.box(0, 0, 0.31, 1.52 * s, 12, 0.5, 0.16);
    },
  ],
]);
