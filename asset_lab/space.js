import { space, register, rad } from "./kit.js";
const sign = [-1, 1];
function set(group, rows) {
  for (const [id, label, len, build, building, era = 4] of rows) {
    register(space, group, [[id, label, era, (p) => build(p, len), building]]);
    const m = space[id],
      surface = group === "표면",
      hub = ["hub", "frame", "habitat", "mine", "dome"].includes(id);
    m.length = len;
    m.surface = surface;
    m.sockets = [];
    if (id === "hub" || id === "frame")
      for (let y of [-1, 1]) {
        m.sockets.push({
          id: y > 0 ? "zenith" : "nadir",
          position: [0, y * (id === "hub" ? 1.68 : 0.8), 0],
          direction: [0, y, 0],
          up: [0, 0, 1],
          type: "mount",
          accepts: ["axial"],
          families: ["구조", "거주·작업", "추진", "전력·열", "접근"],
        });
      }
    for (let [k, x, z] of [
      ["bow", 1, 0],
      ["aft", -1, 0],
      ["port", 0, -1],
      ["starboard", 0, 1],
    ]) {
      if (
        (z && !hub) ||
        (x === 1 &&
          [
            "dock",
            "engine",
            "bell",
            "antenna",
            "arm",
            "capsule",
            "array",
            "radiator",
            "sensor",
          ].includes(id))
      )
        continue;
      const type = surface ? "surface" : z ? "mount" : "axial";
      m.sockets.push({
        id: k,
        position: [(x * len) / 2, surface ? 1 : 0, (z * len) / 2],
        direction: [x, 0, z],
        type,
        accepts: surface ? ["surface"] : z ? ["axial"] : ["axial", "mount"],
        families: surface
          ? ["표면"]
          : ["구조", "거주·작업", "추진", "전력·열", "접근"],
      });
    }
  }
}
function hull(p, l, r = 1.45, m = 0) {
  const { cyl, box, fine } = p;
  cyl(m, 0, 0, 0, r, r, l - 0.54, rad);
  if (p.lod === 2) {
    for (let s of sign)
      cyl(2, s * (l / 2 - 0.135), 0, 0, r * 0.82, r * 0.82, 0.27, rad);
    return;
  }
  for (let s of sign) {
    cyl(2, s * (l / 2 - 0.135), 0, 0, r * 0.73, r * 0.73, 0.27, rad);
    cyl(7, s * (l / 2 - 0.34), 0, 0, r * 1.04, r * 1.04, 0.15, rad);
    if (fine) {
      cyl(4, s * (l / 2 - 0.58), 0, 0, r * 1.012, r * 1.012, 0.13, rad);
      for (let i = 0; i < 8; i++) {
        let a = (i * rad) / 2;
        box(
          7,
          s * (l / 2 - 0.85),
          r * Math.cos(a),
          r * Math.sin(a),
          0.27,
          0.085,
          0.29,
          a,
        );
      }
    }
  }
}
function lattice({ box, rod, lod }, l) {
  for (let s of sign)
    for (let t of sign) box(7, 0, s * 0.64, t * 0.64, l, 0.12, 0.12);
  for (let s of sign) {
    box(2, s * (l / 2 - 0.09), 0, 0, 0.18, 1.6, 1.6);
    if (lod < 2)
      for (let i = 0; i < 6; i++) {
        let x = (l - 0.24) * (i / 6 - 0.5),
          a = i % 2 ? 0.64 : -0.64;
        rod(0, [x, a, s * 0.64], [x + (l - 0.24) / 6, -a, s * 0.64]);
        rod(0, [x, s * 0.64, a], [x + (l - 0.24) / 6, s * 0.64, -a]);
      }
  }
}
function hub(p, l) {
  hull(p, l, 1.6);
  p.cyl(0, 0, 0, 0, 1.17, 1.17, l - 0.4, 0, 16, rad);
  for (let s of sign)
    p.cyl(2, 0, 0, s * (l / 2 - 0.1), 1.23, 1.23, 0.2, 0, 16, rad);
}
function living(p, l, m = 0) {
  hull(p, l, 1.56, m);
  if (p.lod === 2) return;
  for (let s of sign)
    for (let i = -1; i <= 1; i++) {
      p.cyl(2, i * 1.06, 0.1, s * 1.52, 0.36, 0.36, 0.17, 0, 12, rad);
      if (p.fine)
        p.cyl(8, i * 1.06, 0.1, s * 1.61, 0.26, 0.26, 0.06, 0, 12, rad);
    }
}
function wing(p, l, m = 3) {
  p.box(7, 0, 0, 0, l, 0.23, 0.3);
  for (let s of sign) {
    if (p.lod === 2) {
      p.box(m, 0.36, 0, s * 1.37, l - 0.9, 0.16, 2.41);
      continue;
    }
    p.box(2, 0.36, 0, s * 1.37, l - 0.9, 0.12, 2.41);
    let n = p.lod ? 1 : 6;
    for (let i = 0; i < n; i++) {
      let w = (l - 1.1) / n,
        x = 0.36 + (i + 0.5 - n / 2) * w;
      p.box(m, x, 0, s * 1.37, w - 0.07, 0.16, 2.24);
      if (p.fine)
        for (let j = 1; j <= 3; j++)
          p.box(
            m === 3 ? 6 : 2,
            x,
            0,
            s * (0.23 + j * 0.56),
            w - 0.09,
            0.17,
            0.03,
          );
    }
    p.box(4, -l / 2 + 0.39, 0, s * 0.28, 0.38, 0.48, 0.32);
  }
}
function bell(p, l, x = 0, y = 0, z = 0, r = 1.24) {
  p.cyl(2, x, y, z, r * 0.4, r, l, rad);
  p.cyl(1, x + l * 0.49, y, z, r * 0.83, r * 0.83, 0.02, rad);
}
function cargo(p, l) {
  p.box(2, 0, 0, 0, l, 2, 2);
  for (let s of sign)
    for (let t of sign) {
      p.box(0, 0, s * 0.84, t * 0.84, l - 0.5, 1.53, 1.53);
      for (let k of sign)
        p.box(4, k * l * 0.32, s * 0.84, t * 0.84, 0.18, 1.6, 1.6);
    }
}
function dome(p, l) {
  p.cyl(2, 0, 0.42, 0, l * 0.48, l * 0.48, 0.84);
  p.ball(6, 0, 0.83, 0, l * 0.43, 0.83, l * 0.43);
  for (let s of sign) {
    p.box(0, s * (l / 2 - 0.58), 0.78, 0, 1.16, 1.56, 1.8);
    p.box(0, 0, 0.78, s * (l / 2 - 0.58), 1.8, 1.56, 1.16);
  }
  if (p.fine)
    for (let a = 0; a < 8; a++) {
      const b = (a * Math.PI) / 4;
      p.rod(
        0,
        [0, 1.72, 0],
        [l * 0.43 * Math.sin(b), 0.86, l * 0.43 * Math.cos(b)],
      );
    }
}
set("구조", [
  ["hull", "기본 선체", 5, (p, l) => hull(p, l)],
  [
    "vessel",
    "압력 용기",
    5,
    (p, l) => {
      p.ball(0, 0, 0, 0, l / 2, 1.5, 1.5);
      p.cyl(2, 0, 0, 0, 1.54, 1.54, 0.31, rad);
    },
  ],
  [
    "sphere",
    "구형 모듈",
    3,
    (p) => {
      p.ball(0, 0, 0, 0, 1.5);
      p.ring(4, 0, 0, 0, 1.49, 0.06);
    },
  ],
  ["truss", "연결 트러스", 8, lattice],
  [
    "frame",
    "외부 프레임",
    4,
    (p, l) => {
      lattice(p, l);
      p.box(7, 0, 0, 0, 0.48, 0.5, 4);
    },
  ],
  ["hub", "사방 결합 허브", 4, hub],
  ["adapter", "결합 어댑터", 2, (p, l) => p.cyl(7, 0, 0, 0, 1.5, 0.82, l, rad)],
  [
    "wheel",
    "회전 거주 링",
    4,
    (p, l) => {
      hull(p, l);
      for (let s of sign) {
        p.ring(0, s * 0.83, 0, 0, 8, 0.91);
        p.ring(2, s * 1.64, 0, 0, 8, 0.21);
      }
      for (let i = 0; i < 12; i++) {
        let a = (i * Math.PI) / 6,
          y = 8 * Math.sin(a),
          z = 8 * Math.cos(a);
        p.rod(7, [0, 0, 0], [0, y, z], 0.24);
        p.box(4, 0, y, z, 3.85, 1.1, 1.96, -a);
      }
    },
    "space_hab_module",
    5,
  ],
]);
set("거주·작업", [
  ["hab", "거주 모듈", 6, (p, l) => living(p, l), "space_hab_module"],
  [
    "research",
    "연구 모듈",
    6,
    (p, l) => {
      living(p, l, 7);
      p.box(0, 0, 1.54, 0, 3, 0.66, 1.6);
    },
  ],
  [
    "labPod",
    "실험실",
    5,
    (p, l) => {
      hull(p, l, 1.48);
      for (let s of sign) p.box(6, 0, 0, s * 1.47, 2.9, 1.2, 0.48);
    },
  ],
  [
    "sensor",
    "관측실",
    4,
    (p, l) => {
      hull(p, l, 1.21);
      p.ball(3, 1, 0, 0, 1, 1.31, 1.31);
    },
  ],
  ["cargo", "화물 모듈", 5, cargo],
  ["store", "보급 창고", 3, cargo],
  [
    "green",
    "재배실",
    6,
    (p, l) => {
      hull(p, l, 1.6, 5);
      for (let i = -2; i <= 2; i++) p.ring(0, i, 0, 0, 1.6, 0.09);
    },
    "hydroponic_farm",
    5,
  ],
  [
    "shop",
    "정비동",
    7,
    (p, l) => {
      cargo(p, l);
      p.box(7, 0, 1.7, 0, l - 1, 0.56, 2.6);
    },
    "orbital_shipyard",
    5,
  ],
  [
    "capsule",
    "유인 캡슐",
    4,
    (p) => {
      p.cyl(0, 0, 0, 0, 1.87, 0.67, 4, rad);
      p.cyl(2, -1.8, 0, 0, 1.91, 1.91, 0.4, rad);
      p.cyl(3, 0.91, 0, 0, 1.13, 0.91, 0.54, rad);
    },
  ],
  [
    "command",
    "지휘 통신실",
    5,
    (p, l) => {
      living(p, l);
      p.box(2, 0, 1.55, 0, 2, 0.55, 1.3);
      p.rod(4, [0, 1.7, 0], [0, 3, 0]);
    },
  ],
]);
set("추진", [
  [
    "engine",
    "추진부 외형",
    3,
    (p) => {
      p.cyl(7, -0.95, 0, 0, 1.3, 1.3, 1.1, rad);
      for (let s of sign)
        for (let t of sign) bell(p, 1.9, 0.55, s * 0.66, t * 0.66, 0.64);
    },
  ],
  ["bell", "노즐 외피", 2, (p, l) => bell(p, l)],
  [
    "reservoir",
    "연료 탱크",
    5,
    (p) => {
      p.ball(4, 0, 0, 0, 2.5, 1.69, 1.69);
      p.ring(2, 0, 0, 0, 1.69, 0.11);
    },
  ],
  [
    "depotPod",
    "저장 모듈",
    6,
    (p) => {
      p.box(2, 0, 0, 0, 6, 1, 1);
      for (let s of sign)
        for (let t of sign) p.ball(7, 0, s * 0.94, t * 0.94, 2.9, 0.9, 0.9);
    },
  ],
  ["tail", "후미 프레임", 3, lattice],
  [
    "rcs",
    "자세 제어부 외형",
    2,
    (p) => {
      p.box(0, 0, 0, 0, 2, 1, 1);
      for (let s of sign) p.cyl(2, 0, s * 0.69, 0, 0.36, 0.25, 0.46);
    },
  ],
  ["mount", "추진부 장착대", 2, (p, l) => hull(p, l, 1.81, 2)],
]);
set("전력·열", [
  ["array", "태양전지 날개", 12, (p, l) => wing(p, l)],
  ["boom", "패널 지지대", 4, lattice],
  [
    "reactor",
    "전력 모듈",
    5,
    (p, l) => {
      hull(p, l, 1.7, 2);
      for (let i = -3; i <= 3; i++) p.ring(7, i * 0.48, 0, 0, 1.72, 0.14);
    },
    "space_reactor",
    5,
  ],
  ["radiator", "방열판", 8, (p, l) => wing(p, l, 0), "radiator_array"],
  [
    "thermal",
    "열 교환부",
    3,
    (p, l) => {
      hull(p, l, 1);
      for (let i = -3; i <= 3; i++)
        p.cyl(7, i * 0.34, 0, 0, 1.5, 1.5, 0.12, rad);
    },
  ],
  [
    "bus",
    "전력 연결부",
    3,
    (p) => {
      for (let s of sign) p.box(4, 0, 0, 0.23 * s, 3, 0.31, 0.31);
    },
  ],
]);
set("접근", [
  [
    "dock",
    "도킹 포트",
    2,
    (p) => {
      p.cyl(2, -0.34, 0, 0, 1, 1, 1.32, rad);
      p.ring(7, 0.57, 0, 0, 0.96, 0.31);
      p.ring(4, 0.89, 0, 0, 0.94, 0.1);
    },
  ],
  ["lock", "에어록", 3, (p, l) => hull(p, l, 1.08)],
  ["berth", "접안 프레임", 6, lattice],
  ["coupler", "화물 결합부", 2, (p) => p.box(7, 0, 0, 0, 2, 2.3, 2.3)],
  ["passage", "연결 통로", 4, (p, l) => hull(p, l, 0.86)],
  [
    "arm",
    "로봇팔",
    5,
    (p) => {
      p.rod(4, [-2.35, 0, 0], [0, 2, 0], 0.18);
      p.rod(0, [0, 2, 0], [2.35, 1, 0], 0.16);
      p.ball(2, 0, 2, 0, 0.39);
    },
  ],
  [
    "antenna",
    "통신 안테나",
    4,
    (p) => {
      p.rod(7, [-2, 0, 0], [2, 0, 0]);
      p.cyl(0, 0, 0, 0, 0.25, 1.76, 1.13, rad);
      p.ball(4, 1.87, 0, 0, 0.13);
    },
  ],
]);
set("표면", [
  [
    "habitat",
    "표면 거주지",
    6,
    (p) => {
      p.box(0, 0, 0.82, 0, 6, 1.64, 6);
      p.box(3, 0, 2, 0, 6, 0.72, 6);
      p.box(0, 0, 2.78, 0, 6, 0.84, 6);
      for (let i of sign)
        for (let j of sign)
          p.box(7, 2.75 * i, 1.64, 2.75 * j, 0.46, 3.28, 0.46);
      p.cyl(7, 0, 3.6, 0, 1.4, 2.5, 0.8);
    },
    "space_hab_module",
  ],
  ["dome", "거주 돔", 10, dome, "radiation_shield_dome", 5],
  [
    "hatch",
    "지하 입구",
    4,
    (p) => {
      p.box(7, 0, 0.8, 0, 4, 1.6, 3);
      p.cyl(2, 0, 1.65, 0, 1, 1, 0.22);
    },
  ],
  [
    "pad",
    "표면 착륙장",
    10,
    (p) => {
      p.cyl(7, 0, 0.24, 0, 5, 5, 0.48);
      p.ring(4, 0, 0.5, 0, 4, 0.12, "y");
    },
  ],
  [
    "surfaceCargo",
    "표면 화물동",
    5,
    (p) => {
      p.box(0, 0, 1.5, 0, 5, 3, 4);
      for (let s of sign) p.box(4, s * 1.7, 1.55, 0, 0.28, 3.1, 4.1);
    },
  ],
  [
    "mine",
    "채굴 거점",
    8,
    (p) => {
      p.box(2, 0, 1, 0, 8, 2, 8);
      for (let s of sign) {
        p.rod(4, [3 * s, 2, 0], [0, 9, 0], 0.34);
        p.cyl(7, 2 * s, 3, 2, 1, 1, 2);
      }
      p.box(0, 0, 8, 0, 4, 1, 1);
    },
    "space_isru_plant",
    5,
  ],
  [
    "solarBase",
    "표면 전력동",
    8,
    (p) => {
      p.box(2, 0, 0.6, 0, 8, 1.2, 2);
      for (let s of sign) p.box(3, 0, 1.37, s * 1.5, 7, 0.23, 2.9, 0, 0, 0.21);
    },
  ],
  [
    "relay",
    "표면 통신소",
    4,
    (p) => {
      p.box(0, 0, 1, 0, 4, 2, 3);
      p.cyl(7, 0, 3, 0, 0.2, 0.38, 2);
      p.cyl(0, 0, 4, 0, 1.8, 0.4, 0.85, 0, 16, 0.53);
    },
  ],
  [
    "works",
    "산업 기지",
    7,
    (p) => {
      p.box(7, 0, 1.5, 0, 7, 3, 4);
      for (let s of sign) p.cyl(0, s * 1.6, 3.4, 0, 1.4, 1.4, 2);
    },
    "space_isru_plant",
    5,
  ],
]);
