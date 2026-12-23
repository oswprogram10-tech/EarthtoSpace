#!/usr/bin/env python3
"""Audit the exact files that go into the installer, right before it is compiled (installer foundation r3).

Reads the real bytes of every file under the payload folder (the folder Inno Setup packs: ``dist/stable_app``) and refuses it when
it holds
  * a build-time Numba cache file (``*.nbc``, ``*.nbi``) or a ``numba_cache`` folder: they record the builder's absolute source
    paths and are never reused on another machine;
  * a 3D model or ephemeris kernel: any path matching a ``never`` rule of build/release_assets_policy.json (the stage contract:
    ``*.glb``, ``*.tf``, ``*.tm``, ``*/kernels/*`` ...), read from that file so the audit and the stager always refuse the same
    names; the packaged self-test carries a copy that a test keeps equal;
  * S32 sky metadata that does not agree with itself: when ``assets/sky/s32_ext_manifest.json`` is in the payload, the
    catalogue ``s32_source_catalog.json`` must sit next to it with exactly the SHA-256 the manifest names (celestial
    metadata R1: both ship, the dated sky refuses a mismatch at run time, so a mismatch here is refused before packing);
  * a developer-only Python package (the pyproject [dev] extra: PyYAML, pytest, pyshp), as a file or folder of the package
    (``_internal/yaml/``, ``_yaml.*.pyd``, ``PyYAML-*.dist-info``) or as a frozen module in the EXE (where PyInstaller is
    importable). A library that imports one only optionally makes PyInstaller bundle it whenever it is installed in the build
    environment (installer report guard R3: PyYAML through numba.core.config and numpy.__config__);
  * any of THIS BUILD MACHINE's own paths or names inside any file, compressed Python archives included where PyInstaller is
    importable: the project checkout, the user profile folder, ``Users\\<name>`` / ``home/<name>``, the Python installation and the
    virtual environment. They are searched as UTF-8 and UTF-16 text, with both slash styles, JSON-doubled backslashes and ignoring
    case. The report names the file and the KIND of token, never the text itself.
Other text that merely looks like an absolute path (third-party libraries have their own build paths) is only counted per file
(advisory); it is never edited.

Output: a JSON report and a ``sha256  bytes  path`` list of every payload file (sorted), so the same list can be compared later with
what the installer really installed. Exit 0 = clean, 1 = refused, 2 = bad arguments. Nothing is modified or deleted."""

from __future__ import annotations

import argparse
import fnmatch
import getpass
import hashlib
import json
import os
import re
import sys
from pathlib import Path

POLICY_PATH = Path(__file__).resolve().parents[1] / "build" / "release_assets_policy.json"
BUILD_CACHE_SUFFIXES = (".nbc", ".nbi")


def never_patterns(policy: dict | None = None) -> tuple[str, ...]:
    """Every pattern of the stage contract's ``never`` rules (lower case, policy order): models and kernels."""
    policy = policy if policy is not None else json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    return tuple(p.lower() for rule in policy["never"] for p in rule["patterns"])


NEVER_PATTERNS = never_patterns()
FORBIDDEN_SUFFIXES = BUILD_CACHE_SUFFIXES + tuple(p[1:] for p in NEVER_PATTERNS if p.startswith("*.") and "/" not in p)


def never_match(rel: str, patterns: tuple[str, ...] = NEVER_PATTERNS) -> str | None:
    """The first ``never`` pattern a payload path matches, with the stager's own rule (file name or whole path, any case)."""
    low = rel.lower()
    base = low.rsplit("/", 1)[-1]
    for pat in patterns:
        if fnmatch.fnmatchcase(base, pat) or fnmatch.fnmatchcase(low, pat):
            return pat
    return None
FORBIDDEN_NAMES: tuple[str, ...] = ()  # celestial metadata R1: the S32 catalogue and external manifest ship (policy groups)
SKY_MANIFEST = "assets/sky/s32_ext_manifest.json"
SKY_CATALOG = "assets/sky/s32_source_catalog.json"
FORBIDDEN_DIRS = ("numba_cache",)
# Top-level import names and distribution names of the developer-only packages (pyproject [project.optional-dependencies] dev).
# The game never imports them; tests do. build/build_windows.ps1 excludes yaml/_yaml explicitly; this list refuses any of them.
DEV_ONLY_MODULES = ("yaml", "_yaml", "pytest", "_pytest", "pytest_benchmark", "shapefile")
DEV_ONLY_DISTS = ("pyyaml", "pytest", "pytest_benchmark", "pyshp")
# Profile names of PUBLIC, disposable build services. A third-party wheel built on such a service records that service's profile
# folder in its own build metadata (numpy's DELVEWHEEL file, for one); on that same service our own build has the same name, so a
# hit is not a person's data. They are only tolerated inside third-party package metadata and third-party frozen modules; anywhere
# else (our data, assets, EXE, game/build/tools modules) they are refused like any other name.
PUBLIC_CI_NAMES = ("runneradmin",)
# The only two places NumPy 2.2.x's published Windows wheel records its builder's profile (checked against the wheel itself:
# numpy/__config__.py (5 occurrences: four cibuildwheel temp folders ...\\Temp\\cibw-run-... and the builder's Python at
# ...\\Temp\\build-env-...\\Scripts\\python.exe) and numpy-<version>.dist-info/DELVEWHEEL (3, all cibw-run). Nothing else is
# excused, and even these only while EVERY occurrence of the name is one of those two kinds of temp folder.
PUBLIC_CI_EXEMPT_FILES = ("_internal/numpy-*.dist-info/DELVEWHEEL",)
PUBLIC_CI_EXEMPT_MODULES = ("numpy.__config__",)
PUBLIC_CI_EVIDENCE = re.compile(r"runneradmin(?:[\\/]+)AppData(?:[\\/]+)Local(?:[\\/]+)Temp(?:[\\/]+)(?:cibw-run-|build-env-)", re.I)
PUBLIC_CI_ANY = re.compile(r"runneradmin", re.I)
CHUNK = 8 * 1024 * 1024
MIN_TOKEN = 6
ADVISORY = re.compile(rb"(?<![A-Za-z0-9])[A-Za-z]:\\(?:Users|Documents and Settings)\\[^\\\"'<>|\x00-\x1f]{2,40}\\|/(?:home|Users)/[A-Za-z0-9._-]{2,32}/")


def machine_tokens(root: Path | None = None, extra: list[str] | None = None) -> dict[str, list[str]]:
    """Kind -> list of text values to search for. Values only live in memory; reports carry the kind."""
    raw: dict[str, set[str]] = {"project-checkout": set(), "user-profile": set(), "user-name": set(), "python-install": set(), "virtual-env": set(), "extra": set()}
    if root is not None:
        raw["project-checkout"].add(str(Path(root).resolve()))
        raw["project-checkout"].add(str(Path(root).absolute()))
    homes = {str(Path.home())}
    for var in ("USERPROFILE", "HOME"):
        if os.environ.get(var):
            homes.add(os.environ[var])
    raw["user-profile"] |= homes
    raw["user-name-public-ci"] = set()
    raw["user-profile-public-ci"] = set()
    names = set()
    try:
        names.add(getpass.getuser())
    except Exception:  # noqa: BLE001
        pass
    for h in homes:
        names.add(Path(h).name)
    for n in names:
        if len(n) >= 3:
            raw["user-name-public-ci" if n.lower() in PUBLIC_CI_NAMES else "user-name"] |= {f"Users\\{n}", f"Users/{n}", f"home/{n}"}
    for h in list(raw["user-profile"]):
        if Path(h).name.lower() in PUBLIC_CI_NAMES:
            raw["user-profile"].discard(h)
            raw["user-profile-public-ci"].add(h)
    for p in {sys.prefix, sys.base_prefix, str(Path(sys.executable).resolve().parent)}:
        raw["python-install" if p == sys.base_prefix else "virtual-env"].add(p)
    for e in extra or []:
        raw["extra"].add(e)
    out: dict[str, list[str]] = {}
    for kind, vals in raw.items():
        forms: set[str] = set()
        for v in vals:
            if len(v) < MIN_TOKEN or v in ("/", "\\"):
                continue
            if kind in ("python-install", "virtual-env") and len([c for c in re.split(r"[\\/]+", v) if c]) < 3:
                continue  # '/usr/local' and 'C:\\Python312' occur in generic documentation text; only a specific location is a leak
            slash, back = v.replace("\\", "/"), v.replace("/", "\\")
            forms |= {v, slash, back, back.replace("\\", "\\\\")}
        out[kind] = sorted(f for f in forms if len(f) >= MIN_TOKEN)
    return out


def _encodings(tokens: dict[str, list[str]]) -> list[tuple[str, bytes]]:
    seen, res = set(), []
    for kind, vals in tokens.items():
        for v in vals:
            for enc in ("utf-8", "utf-16-le"):
                b = v.lower().encode(enc)
                if (kind, b) not in seen:
                    seen.add((kind, b))
                    res.append((kind, b))
    return res


def scan_file(path: Path, needles: list[tuple[str, bytes]]) -> tuple[dict[str, int], int, str, int]:
    """(hits per kind, advisory count, sha256, bytes) from one pass over the file."""
    h = hashlib.sha256()
    hits: dict[str, int] = {}
    adv, size = 0, 0
    keep = max([len(b) for _, b in needles] + [64]) + 8
    tail = b""
    with path.open("rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
            size += len(block)
            low = (tail + block).lower()
            for kind, b in needles:
                n, i = 0, low.find(b)
                while i >= 0:
                    if i + len(b) > len(tail):  # a match lying wholly inside the overlap was already counted in the previous block
                        n += 1
                    i = low.find(b, i + 1)
                if n:
                    hits[kind] = hits.get(kind, 0) + n
            adv += sum(1 for m in ADVISORY.finditer(tail + block) if m.end() > len(tail))
            tail = (tail + block)[-keep:]  # may span several short blocks
    return hits, adv, h.hexdigest(), size


def inspect_pyz(payload: Path, needles: list[tuple[str, bytes]]) -> dict:
    """Best effort: decompress the frozen Python modules in the EXE and look at their file names and string constants.
    Returns {"status": ..., "modules": n, "hits": {kind: n}}."""
    try:
        import marshal
        import zlib

        from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader  # type: ignore
    except Exception as exc:  # noqa: BLE001
        return {"status": f"not inspected ({type(exc).__name__}: PyInstaller not importable)", "modules": 0, "hits": {}, "by_module": {}}
    exes = sorted(p for p in payload.glob("*.exe")) or [p for p in sorted(payload.iterdir()) if p.is_file() and os.access(p, os.X_OK) and p.suffix == ""]
    if not exes:
        return {"status": "not inspected (no EXE)", "modules": 0, "hits": {}, "by_module": {}}
    hits: dict[str, int] = {}
    by_module: dict[str, dict[str, int]] = {}
    modules = 0
    names: list[str] = []
    current = [""]

    def look(text: str) -> None:
        low = text.lower()
        for kind, b in needles:
            try:
                tok = b.decode("utf-8") if b[1:2] != b"\x00" else b.decode("utf-16-le")
            except UnicodeDecodeError:
                continue
            if tok in low:
                if kind.endswith("-public-ci") and not _public_ci_unexplained(text):
                    kind = kind + "-explained"  # still reported, but only as a named, explained record
                hits[kind] = hits.get(kind, 0) + 1
                bm = by_module.setdefault(current[0], {})
                bm[kind] = bm.get(kind, 0) + 1

    def walk(code) -> None:
        look(code.co_filename)
        look(code.co_name)
        for c in code.co_consts:
            if isinstance(c, str):
                look(c)
            elif hasattr(c, "co_consts"):
                walk(c)

    try:
        carch = CArchiveReader(str(exes[0]))
        for name in carch.toc:
            if name.lower().endswith(".pyz"):
                data = carch.extract(name)
                tmp = payload.parent / "_pyz_audit_tmp.pyz"
                tmp.write_bytes(data)
                try:
                    z = ZlibArchiveReader(str(tmp), check_pymagic=False)
                    for modname in z.toc:
                        names.append(str(modname))
                        try:
                            code = z.extract(modname)
                        except Exception:  # noqa: BLE001
                            continue
                        if code is not None and hasattr(code, "co_consts"):
                            modules += 1
                            current[0] = str(modname)
                            walk(code)
                finally:
                    tmp.unlink(missing_ok=True)
    except Exception as exc:  # noqa: BLE001
        return {"status": f"partly inspected ({type(exc).__name__}: {exc})"[:160], "modules": modules, "hits": hits, "by_module": by_module,
                "names": names}
    return {"status": "inspected", "modules": modules, "hits": hits, "by_module": by_module, "names": names}


def sky_metadata_problems(payload: Path) -> list[dict]:
    """The external manifest pins the catalogue's SHA-256; a payload holding one without the matching other is refused.
    Looked for at the top of the payload and under _internal (PyInstaller's data folder)."""
    out = []
    for base in (payload, payload / "_internal"):
        man, cat = base / SKY_MANIFEST, base / SKY_CATALOG
        rel = "" if base == payload else "_internal/"
        if not man.is_file():
            if cat.is_file():
                out.append({"path": rel + SKY_CATALOG, "why": "S32 catalogue without its external manifest (the dated sky needs both)"})
            continue
        try:
            want = json.loads(man.read_text(encoding="utf-8"))["catalogue"]["sha256"]
        except Exception as exc:  # noqa: BLE001
            out.append({"path": rel + SKY_MANIFEST, "why": f"S32 external manifest unreadable ({type(exc).__name__})"})
            continue
        if not cat.is_file():
            out.append({"path": rel + SKY_MANIFEST, "why": "S32 external manifest without the catalogue it pins"})
        elif hashlib.sha256(cat.read_bytes()).hexdigest() != want:
            out.append({"path": rel + SKY_CATALOG, "why": "S32 catalogue bytes differ from the SHA-256 its external manifest pins"})
    return out


def dev_only_file(rel: str) -> str | None:
    """The developer-only package a payload path belongs to (top level of the package or of _internal), else None."""
    parts = rel.split("/")
    if parts and parts[0] == "_internal":
        parts = parts[1:]
    if not parts or not parts[0]:
        return None
    top = parts[0]
    low = top.lower()
    if low.endswith(".dist-info") or low.endswith(".egg-info"):
        dist = re.sub(r"[-_.]+", "_", low.split("-", 1)[0])  # "<name>-<version>.dist-info"; the name itself never has a "-"
        return dist if dist in {d.replace("-", "_") for d in DEV_ONLY_DISTS} else None
    mod = top.split(".")[0] if len(parts) == 1 else top  # a module file (``_yaml.cp312-win_amd64.pyd``) or a package folder
    return mod if mod in DEV_ONLY_MODULES else None


def dev_only_modules(names: list[str]) -> dict[str, int]:
    """Top-level developer-only packages among frozen module names, with how many modules each has."""
    out: dict[str, int] = {}
    for n in names:
        top = n.split(".")[0]
        if top in DEV_ONLY_MODULES:
            out[top] = out.get(top, 0) + 1
    return out


def _public_ci_unexplained(text: str) -> bool:
    """True when the text names the public runner profile anywhere other than as its cibuildwheel temp folder."""
    return len(PUBLIC_CI_ANY.findall(text)) != len(PUBLIC_CI_EVIDENCE.findall(text))


def _exempt_file(rel: str, path: Path) -> bool:
    if not any(fnmatch.fnmatchcase(rel, pat) for pat in PUBLIC_CI_EXEMPT_FILES):
        return False
    return not _public_ci_unexplained(path.read_text(encoding="utf-8", errors="replace"))


def audit(payload: Path, root: Path | None = None, extra: list[str] | None = None, inspect: bool = True) -> dict:
    payload = Path(payload)
    tokens = machine_tokens(root, extra)
    needles = _encodings(tokens)
    files, forbidden, token_hits, advisory, public_ci = [], [], [], [], []
    total = 0
    # sort by the forward-slash text: sorting Path objects is case-insensitive on Windows and case-sensitive on Linux, which would
    # give the same payload a different list (and list hash) on each OS
    for p in sorted(payload.rglob("*"), key=lambda q: q.relative_to(payload).as_posix()):
        rel = p.relative_to(payload).as_posix()
        if p.is_dir():
            if p.name in FORBIDDEN_DIRS:
                forbidden.append({"path": rel + "/", "why": "build-time cache folder"})
            continue
        if p.suffix.lower() in BUILD_CACHE_SUFFIXES:
            forbidden.append({"path": rel, "why": "build-time Numba cache file"})
        elif never_match(rel) or p.name in FORBIDDEN_NAMES:
            forbidden.append({"path": rel, "why": f"not approved for the package (stage contract never-rule {never_match(rel) or p.name})"})
        dev = dev_only_file(rel)
        if dev:
            forbidden.append({"path": rel, "why": f"developer-only Python package ({dev}): a test dependency, never part of the game"})
        hits, adv, sha, size = scan_file(p, needles)
        total += size
        files.append({"path": rel, "sha256": sha, "bytes": size})
        for kind, n in sorted(hits.items()):
            if kind.endswith("-public-ci") and _exempt_file(rel, p):
                public_ci.append({"path": rel, "kind": kind, "count": n})
            else:
                token_hits.append({"path": rel, "kind": kind, "count": n})
        if adv:
            advisory.append({"path": rel, "count": adv})
    forbidden.extend(sky_metadata_problems(payload))
    pyz = inspect_pyz(payload, needles) if inspect else {"status": "skipped", "modules": 0, "hits": {}, "by_module": {}}
    for top, n in sorted(dev_only_modules(pyz.get("names", [])).items()):
        forbidden.append({"path": f"(frozen module) {top}", "why": f"developer-only Python package ({top}, {n} frozen module(s)) in the EXE"})
    for mod, kinds in sorted(pyz.get("by_module", {}).items()):
        for kind, n in sorted(kinds.items()):
            entry = {"path": f"(frozen module) {mod}", "kind": kind.replace("-explained", ""), "count": n}
            excused = kind.endswith("-public-ci-explained") and mod in PUBLIC_CI_EXEMPT_MODULES
            (public_ci if excused else token_hits).append(entry)
    listing = "".join(f"{f['sha256']}  {f['bytes']}  {f['path']}\n" for f in files)  # LF only, written byte for byte below
    return {"audit": "ets-release-payload/1", "payload_files": len(files), "payload_bytes": total,
            "list_sha256": hashlib.sha256(listing.encode("utf-8")).hexdigest(),
            "token_kinds_searched": {k: len(v) for k, v in tokens.items()}, "forbidden": forbidden, "machine_path_hits": token_hits,
            "third_party_public_ci_records": public_ci,
            "frozen_modules": {k: pyz[k] for k in ("status", "modules")}, "advisory_third_party_paths": {"files": len(advisory), "total": sum(a["count"] for a in advisory), "top": sorted(advisory, key=lambda a: -a["count"])[:10]},
            "ok": not forbidden and not token_hits, "_listing": listing}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--payload", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="the project checkout of this build (its path must not appear in the payload)")
    ap.add_argument("--report", type=Path)
    ap.add_argument("--list", type=Path, dest="listing")
    ap.add_argument("--extra-token", action="append", default=[])
    ap.add_argument("--no-pyz", action="store_true")
    a = ap.parse_args(argv)
    if not a.payload.is_dir():
        print(f"not a folder: {a.payload}", file=sys.stderr)
        return 2
    rep = audit(a.payload, a.root, a.extra_token, inspect=not a.no_pyz)
    listing = rep.pop("_listing")
    print(f"payload {rep['payload_files']} files, {rep['payload_bytes']:,} bytes, list sha256 {rep['list_sha256']}")
    print("machine-specific tokens searched (kind: forms):", ", ".join(f"{k}:{n}" for k, n in rep["token_kinds_searched"].items()))
    print(f"frozen Python modules: {rep['frozen_modules']['status']} ({rep['frozen_modules']['modules']} modules)")
    print(f"forbidden files: {len(rep['forbidden'])}")
    for f in rep["forbidden"][:20]:
        print(f"  FORBIDDEN {f['path']}  ({f['why']})")
    print(f"build-machine path hits: {len(rep['machine_path_hits'])}")
    for h in rep["machine_path_hits"][:30]:
        print(f"  HIT kind={h['kind']} x{h['count']}  {h['path']}")
    pub = rep["third_party_public_ci_records"]
    print(f"third-party records of a public build service's own profile (tolerated only in third-party metadata/modules): {len(pub)}")
    for h in pub[:20]:
        print(f"  TOLERATED kind={h['kind']} x{h['count']}  {h['path']}")
    adv = rep["advisory_third_party_paths"]
    print(f"advisory (path-like text in third-party files, reported only): {adv['files']} file(s), {adv['total']} occurrence(s)")
    print("RESULT", "OK" if rep["ok"] else "REFUSED")
    if a.report:
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_bytes((json.dumps(rep, indent=1, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    if a.listing:
        a.listing.parent.mkdir(parents=True, exist_ok=True)
        a.listing.write_bytes(listing.encode("utf-8"))  # not write_text: Windows would turn LF into CRLF and the recorded hash would not match the file
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
