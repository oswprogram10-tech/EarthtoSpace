r"""ETS-20-E01: which module uses which, which layer it belongs to, and what is in the way of the layers.

Reads the source only; nothing of the game is imported. ``tests/test_e01_boundaries.py`` uses the same functions, so the map in
the report and the rule in the test cannot drift apart.

    python tools/module_map.py [--root <tree>] [--json out.json] [--md out.md]
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import dataclass
from pathlib import Path

PACKAGES = ("game", "endgame", "build")

# Layers from the bottom up. A module may use its own layer and every layer below it. The first prefix that fits counts.
LAYERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("kernel", ("game.kernel",)),
    ("base", ("game.atomic_io", "game.user_paths", "game.core.constants", "game.core.eras", "game.core.week_label",
              "game.core.display_names", "game.core.rng", "game.core.errors")),
    ("data model", ("game.core.state", "game.core.commands", "game.core.uids", "game.core.layout", "game.core.indexes",
                    "game.core.owners", "game.core.blocks", "game.core.buildings", "game.core.map_markers", "game.core.semantic_hash")),
    ("rules", ("game.economy", "game.politics", "game.population", "game.space", "game.diplomacy", "game.history", "game.geo",
               "endgame")),
    ("host", ("game.content", "game.core")),
    ("ai", ("game.ai",)),
    ("render", ("game.renderer", "game.engine1", "game.giants_view", "game.moon_runtime", "game.surface_hub", "game.surface_mercury",
                "game.surface_venus", "game.sky", "game.body_assets", "game.themes",
                "game.ui.elided_label")),  # one small Qt label the map views use too; it imports Qt only
    ("ui", ("game.ui",)),
    ("audit", ("game.tech_design_registry",)),  # compares the technology design with every layer; only tools and tests use it
    ("start", ("build",)),
)


@dataclass(frozen=True, order=True)
class Edge:
    user: str
    used: str
    lazy: bool  # written inside a function: runs only when the function does
    line: int


def modules(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for top in PACKAGES:
        for p in sorted((root / top).rglob("*.py")):
            name = ".".join(p.relative_to(root).with_suffix("").parts)
            out[name.removesuffix(".__init__")] = p
    return out


def _targets(name: str, path: Path, node: ast.stmt, known: dict[str, Path]) -> list[str]:
    if isinstance(node, ast.Import):
        found = [a.name for a in node.names]
    else:
        base = node.module or ""
        if node.level:
            pkg = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
            pkg = pkg[: len(pkg) - (node.level - 1)]
            base = ".".join(pkg + ([base] if base else []))
        found = [f"{base}.{a.name}" if f"{base}.{a.name}" in known else base for a in node.names]
    out = []
    for f in found:
        while f not in known and "." in f:
            f = f.rsplit(".", 1)[0]
        if f in known:
            out.append(f)
    return out


def _is_type_checking(node: ast.AST) -> bool:
    return isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test)


def edges(root: Path) -> list[Edge]:
    """Every import between modules of the game; those under ``if TYPE_CHECKING:`` never run and are left out."""
    known = modules(root)
    out: set[Edge] = set()

    def walk(name: str, path: Path, node: ast.AST, lazy: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                out.update(Edge(name, t, lazy, child.lineno) for t in _targets(name, path, child, known) if t != name)
            elif _is_type_checking(child):
                for other in child.orelse:
                    walk(name, path, ast.Module([other], []), lazy)
            else:
                walk(name, path, child, lazy or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)))

    for name, path in known.items():
        walk(name, path, ast.parse(path.read_text(encoding="utf-8")), False)
    return sorted(out)


def import_graph(root: Path, lazy: bool = False) -> dict[str, set[str]]:
    """What Python runs when a module is imported: the imports at its top, and the ``__init__`` of every package on the way."""
    known = modules(root)
    graph: dict[str, set[str]] = {m: set() for m in known}
    for e in edges(root):
        if e.lazy and not lazy:
            continue
        graph[e.user].add(e.used)
        parts = e.used.split(".")
        for i in range(1, len(parts)):
            pkg = ".".join(parts[:i])
            if pkg in known and not (e.user == pkg or e.user.startswith(pkg + ".")):
                graph[e.user].add(pkg)
    return graph


def cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Groups of modules that need each other (strongly connected components of more than one module)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on: set[str] = set()
    out: list[list[str]] = []
    for start in sorted(graph):
        if start in index:
            continue
        work = [(start, iter(sorted(graph[start])))]
        index[start] = low[start] = len(index)
        stack.append(start)
        on.add(start)
        while work:
            v, it = work[-1]
            for w in it:
                if w not in index:
                    index[w] = low[w] = len(index)
                    stack.append(w)
                    on.add(w)
                    work.append((w, iter(sorted(graph.get(w, ())))))
                    break
                if w in on:
                    low[v] = min(low[v], index[w])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[v])
                if low[v] == index[v]:
                    group = []
                    while True:
                        w = stack.pop()
                        on.discard(w)
                        group.append(w)
                        if w == v:
                            break
                    if len(group) > 1:
                        out.append(sorted(group))
    return out


def layer_of(module: str) -> str:
    for name, prefixes in LAYERS:
        if any(module == p or module.startswith(p + ".") for p in prefixes):
            return name
    return ""


def upward(root: Path) -> list[Edge]:
    """Imports from a layer to a higher one."""
    rank = {name: i for i, (name, _p) in enumerate(LAYERS)}
    return [e for e in edges(root)
            if layer_of(e.user) and layer_of(e.used) and rank[layer_of(e.used)] > rank[layer_of(e.user)]]


def report(root: Path) -> dict:
    known, all_edges = modules(root), edges(root)
    lines = {m: len(p.read_text(encoding="utf-8").splitlines()) for m, p in known.items()}
    names = [n for n, _p in LAYERS]
    per_layer = {n: {"modules": 0, "lines": 0} for n in names}
    for m in known:
        if layer_of(m):
            per_layer[layer_of(m)]["modules"] += 1
            per_layer[layer_of(m)]["lines"] += lines[m]
    matrix = {a: {b: 0 for b in names} for a in names}
    for e in all_edges:
        if layer_of(e.user) and layer_of(e.used):
            matrix[layer_of(e.user)][layer_of(e.used)] += 1
    up = upward(root)
    return {
        "modules": len(known), "lines": sum(lines.values()), "imports": len(all_edges),
        "layers": per_layer, "imports_between_layers": matrix,
        "import_cycles": cycles(import_graph(root)), "call_time_cycles": cycles(import_graph(root, lazy=True)),
        "upward": [{"user": e.user, "used": e.used, "line": e.line, "lazy": e.lazy} for e in up],
    }


def markdown(r: dict) -> str:
    names = list(r["layers"])
    up = {(u["user"], u["used"]) for u in r["upward"]}
    out = [f"모듈 {r['modules']}개, {r['lines']:,}줄, 모듈 사이 import {r['imports']}개", "",
           "| 층 (아래에서 위로) | 모듈 | 줄 |", "|---|---:|---:|"]
    out += [f"| {n} | {v['modules']} | {v['lines']:,} |" for n, v in r["layers"].items()]
    out += ["", "행이 열을 import한 횟수. 굵은 칸은 아래층이 위층을 부른 것이다.", "",
            "| | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    for i, a in enumerate(names):
        cells = [str(r["imports_between_layers"][a][b] or "") for b in names]
        out.append(f"| {a} | " + " | ".join(f"**{c}**" if c and j > i else c for j, c in enumerate(cells)) + " |")
    out += ["", f"- 불러올 때의 순환: {[len(c) for c in r['import_cycles']] or '없음'}",
            f"- 함수 안의 늦은 import까지 센 순환(모듈 수): {[len(c) for c in r['call_time_cycles']] or '없음'}",
            f"- 아래층이 위층을 부르는 모듈 쌍: {len(up)}", ""]
    out += [f"  - `{a}` → `{b}`" for a, b in sorted(up)]
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--json", type=Path)
    ap.add_argument("--md", type=Path)
    a = ap.parse_args()
    r = report(a.root)
    text = markdown(r)
    if a.json:
        a.json.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.md:
        a.md.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
