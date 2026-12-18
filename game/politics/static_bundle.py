"""ETS-POL-2.1A-STATIC-START: read / compile / store boundary for the static politics data (A group r6 only).

Scope (design v4.4 8.3.42, 11.8.6, 0.3.1): the approved Round 2A D+ release r6 (A01-A11, 46 options x 36 ideologies,
1,656 cells) together with the static ideology registry and its offline affinity tables. Nothing here is wired into
the engine, AI, snapshot, SimState, compute_state_hash or the game save (persistence.py); M4-2.1B/2.1C stay locked.
B/C/D groups and the integrated 5,652 cells are not included: the integrated set is a static validation output,
not an adopted or loaded dataset.

Three steps:

1. read   verify_r6_sources(): the vendored release copy (data/politics/r2a_dplus/) must list and hash to exactly
          the approved per-file SHA-256 of the r6 release zip (APPROVED_R6_FILE_SHA256). Any extra, missing or
          changed file is refused; nothing is repaired or picked silently.
2. compile build_static_bundle(): after step 1, the existing registry (ideology_registry.build_ideology_registry)
          and D+ compiler (ideology_compiler.compile_dplus) are run on the verified bytes. No new numbers are made.
3. store  write_static_bundle() / read_static_bundle(): one msgpack + zstandard file. The content is msgpack bytes
          hashed with SHA-256 (content_sha256); the reader checks the hash, the kind/format/model version, the pinned
          release hashes, every dtype and shape, and the null/0 invariants before it returns read-only arrays.

Explicit 0 and "no stance" (null / NO_STANCE) are never merged; each table carries its own mask:
- ideology axes: vectors_x2 int8 code (2 x value) + vector_valid. null -> (0, False); explicit 0 -> (0, True).
- D+ cells: dplus_score float32 + dplus_valid. NO_STANCE -> (0, False, tier none); valid neutral -> (0, True).
- ig_affinity / prof_affinity: the approved affinity data has no "no stance" concept (unlisted = 0, design 8.3.26),
  so no mask is invented for it. The IG6 conditional affinity is inactive data and is not stored; a_job is an
  experimental balance value (TODO(balance) in profession_politics.json) and is not stored either.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import msgpack
import numpy as np
import zstandard as zstd

from game.politics.ideology_compiler import (
    N_IDEO,
    N_LAW,
    TIER_CODE,
    TIER_NAMES,
    DplusMatrix,
    compile_dplus,
)
from game.politics.ideology_registry import (
    AXES,
    DPLUS_DIR,
    POLITICS_MODEL_VERSION,
    IdeologyRegistry,
    axis_code_error,
    build_ideology_registry,
)
from game.politics.registry import DATA_DIR, PoliticsRegistryError

BUNDLE_KIND = "ets.politics.static.a_r6"
BUNDLE_FORMAT_VERSION = 1

# Design 8.3.42: approved release r2a_dplus_final_release.zip. The zip itself is not in the repository; its hash is
# recorded as provenance only. The per-file hashes are the zip's own SHA256SUMS.txt (as vendored in 3850203).
APPROVED_R6_ZIP_SHA256 = "a8b2ff897525f5481004d83d43234c16f752decefd994775d2ce988fe35e7b6c"
APPROVED_R6_FILE_SHA256: dict[str, str] = {
    "alaw_dplus_source.json": "6b88924b2ac26dc05878a3bd8314815a314fbeb0df292aa62b404a8c6e1f0ddb",
    "vector_fallback_exceptions.json": "0a59e325b5bd09a2ccf0a3918c0b10b12d4535781c74d4b93c70c76a3680b240",
    "ranking_constraints.json": "0e428feebe5622c4e7e2f411d57fd1c9d6f07398f7de3d6735a3400570613efe",
    "release_changes.json": "c9f997b9a54a8e4fca79bd62174ca66bb683493d1806900f926ae2a687819483",
    "alaw_dplus_matrix_long.csv": "c7e4d95a1f828d01f8a611c5bd36c342ad9cca6d2035848561e84bb9a2fd9afd",
}
SUMS_NAME = "SHA256SUMS.txt"
# Registry inputs outside the release (not hash-pinned by the release; their hashes are recorded in the bundle).
REGISTRY_FILES: tuple[str, ...] = ("ideologies.json", "ig_ideology_affinity.json", "profession_politics.json",
                                   "interest_groups.json", "laws.json")

# array name -> little-endian numpy dtype string (shapes are checked against the id lists)
_ARRAYS: dict[str, str] = {
    "vectors_x2": "|i1",
    "vector_valid": "|b1",
    "ig_affinity": "<f4",
    "prof_affinity": "<f4",
    "dplus_score": "<f4",
    "dplus_tier": "|i1",
    "dplus_valid": "|b1",
}
_ID_LISTS = ("axes", "ideology_ids", "ig_ids", "profession_names", "law_ids", "law_category")
_CONTENT_KEYS = ("kind", "bundle_format", "politics_model_version", "scope", "approved_release", "registry_sha256",
                 *_ID_LISTS, "arrays")


class StaticBundleError(PoliticsRegistryError):
    """The r6 sources or a stored static politics bundle break the contract; str(exc) lists every reason."""


@dataclass(frozen=True)
class StaticPoliticsBundle:
    content_sha256: str
    politics_model_version: int
    approved_release: dict[str, Any]  # {"zip_sha256": str, "files": {name: sha256}}
    registry_sha256: dict[str, str]
    axes: tuple[str, ...]
    ideology_ids: tuple[str, ...]
    ig_ids: tuple[str, ...]
    profession_names: tuple[str, ...]
    law_ids: tuple[str, ...]
    law_category: tuple[str, ...]
    vectors_x2: np.ndarray  # int8[36, 10]
    vector_valid: np.ndarray  # bool[36, 10]
    ig_affinity: np.ndarray  # float32[18, 36]
    prof_affinity: np.ndarray  # float32[13, 36]
    dplus_score: np.ndarray  # float32[36, 46]
    dplus_tier: np.ndarray  # int8[36, 46], provenance only
    dplus_valid: np.ndarray  # bool[36, 46]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# --- 1. read -------------------------------------------------------------------------------------------------------

def verify_r6_sources(d: Path = DPLUS_DIR) -> dict[str, bytes]:
    """Check the vendored r6 copy against the pinned approved hashes; returns {file name: verified bytes}."""
    errors: list[str] = []
    d = Path(d)
    listed: dict[str, str] = {}
    sums = d / SUMS_NAME
    if not sums.is_file():
        raise StaticBundleError(f"{SUMS_NAME}이 없습니다: {sums}")
    for n, line in enumerate(sums.read_bytes().decode("ascii", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        digest, sep, name = line.partition("  ")
        if not sep or name in listed:
            errors.append(f"{SUMS_NAME} {n}행 형식 오류 또는 중복: {line!r}")
            continue
        listed[name] = digest
    if listed != APPROVED_R6_FILE_SHA256:
        errors.append(f"{SUMS_NAME} 목록이 승인 r6 해시와 다릅니다: {sorted(set(listed.items()) ^ set(APPROVED_R6_FILE_SHA256.items()))}")
    present = sorted(p.name for p in d.iterdir())
    extra = sorted(set(present) - set(APPROVED_R6_FILE_SHA256) - {SUMS_NAME})
    if extra:
        errors.append(f"승인 r6에 없는 파일: {extra}")
    out: dict[str, bytes] = {}
    for name, want in APPROVED_R6_FILE_SHA256.items():
        p = d / name
        if not p.is_file():
            errors.append(f"승인 r6 파일 없음: {name}")
            continue
        b = p.read_bytes()
        if _sha(b) != want:
            errors.append(f"승인 r6 해시 불일치: {name} {_sha(b)} (승인 {want})")
        out[name] = b
    if errors:
        raise StaticBundleError("; ".join(errors))
    return out


# --- 2. compile ----------------------------------------------------------------------------------------------------

def compile_static(dplus_dir: Path = DPLUS_DIR) -> tuple[IdeologyRegistry, DplusMatrix, dict[str, str]]:
    """Verify the r6 bytes, then run the existing registry and D+ compiler on exactly those bytes.

    The registry inputs are always data/politics/ (the D+ compiler checks law ids against the shared laws.json
    registry); only the release folder can be pointed elsewhere (tests, a reviewer's copy)."""
    r6 = verify_r6_sources(dplus_dir)
    reg_bytes = {n: (DATA_DIR / n).read_bytes() for n in REGISTRY_FILES}
    doc = {n: json.loads(b.decode("utf-8")) for n, b in reg_bytes.items()}
    source = json.loads(r6["alaw_dplus_source.json"].decode("utf-8"))
    reg = build_ideology_registry(doc["ideologies.json"], doc["ig_ideology_affinity.json"],
                                  doc["profession_politics.json"], doc["interest_groups.json"], source)
    changes = json.loads(r6["release_changes.json"].decode("utf-8"))
    matrix = compile_dplus(source, json.loads(r6["vector_fallback_exceptions.json"].decode("utf-8"))["exceptions"],
                           json.loads(r6["ranking_constraints.json"].decode("utf-8")), changes.get("expected_counts"))
    if tuple(i.id for i in reg.ideologies) != matrix.ideology_ids:
        raise StaticBundleError("등록부와 D+ 행렬의 이념 순서가 다릅니다")
    return reg, matrix, {n: _sha(b) for n, b in reg_bytes.items()}


def _arr(a: np.ndarray, dtype: str) -> dict[str, Any]:
    c = np.ascontiguousarray(a, dtype=np.dtype(dtype))
    return {"dtype": dtype, "shape": list(c.shape), "data": c.tobytes()}


def build_static_bundle(dplus_dir: Path = DPLUS_DIR) -> dict[str, Any]:
    """The bundle content (plain msgpack-able dict, fixed key order)."""
    reg, m, reg_sha = compile_static(dplus_dir)
    arrays = {"vectors_x2": reg.vectors_x2, "vector_valid": reg.vector_valid, "ig_affinity": reg.ig_affinity,
              "prof_affinity": reg.prof_affinity, "dplus_score": m.score, "dplus_tier": m.tier,
              "dplus_valid": m.valid}
    return {
        "kind": BUNDLE_KIND,
        "bundle_format": BUNDLE_FORMAT_VERSION,
        "politics_model_version": int(POLITICS_MODEL_VERSION),
        "scope": "A01-A11 46 options x 36 ideologies (Round 2A r6, design 8.3.42); B-D and the integrated "
                 "5,652 cells are not included; static only, not wired into the runtime",
        "approved_release": {"zip_sha256": APPROVED_R6_ZIP_SHA256, "files": dict(APPROVED_R6_FILE_SHA256)},
        "registry_sha256": reg_sha,
        "axes": list(reg.axes),
        "ideology_ids": [i.id for i in reg.ideologies],
        "ig_ids": list(reg.ig_ids),
        "profession_names": list(reg.profession_names),
        "law_ids": list(m.law_ids),
        "law_category": list(m.law_category),
        "arrays": {k: _arr(arrays[k], dt) for k, dt in _ARRAYS.items()},
    }


# --- 3. store ------------------------------------------------------------------------------------------------------

def encode_bundle(content: dict[str, Any]) -> bytes:
    body = msgpack.packb(content, use_bin_type=True)
    outer = msgpack.packb({"kind": BUNDLE_KIND, "content_sha256": _sha(body), "content": body}, use_bin_type=True)
    return zstd.ZstdCompressor(level=19).compress(outer)


def write_static_bundle(path: str | Path, content: dict[str, Any] | None = None) -> str:
    """Publish a verified .etspol outside campaign saves and return its content SHA-256.

    Never replace an existing file. Repeating the same write is a no-op for an identical bundle.
    Different output requires a new path. Non-Windows filesystems must support hard links.
    """
    return publish_bundle_bytes(path, lambda: encode_bundle(content if content is not None else build_static_bundle()),
                                lambda b: decode_bundle(b).content_sha256)


def publish_bundle_bytes(path: str | Path, make_bytes, check_readback) -> str:
    """The shared publication contract of every static politics bundle (A r6 and the 2E bundle of r2e_static):
    a .etspol outside saves/, temp file + fsync + read back + full decode before it is published, never replace an
    existing different file. ``make_bytes()`` builds the encoded bytes (after the path check, so a refused path does
    no work); ``check_readback(bytes)`` decodes the read-back bytes, raises on any contract break and returns the
    content SHA-256."""
    out = Path(path)
    if out.suffix.lower() != ".etspol" or any(p.casefold() == "saves" for p in out.parent.resolve().parts):
        raise StaticBundleError("정적 묶음은 saves 폴더 밖의 .etspol 경로에만 쓸 수 있습니다")
    data = make_bytes()
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=out.name + ".", suffix=".tmp", dir=out.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        written = tmp.read_bytes()
        if written != data:
            raise StaticBundleError("임시 파일에 기록된 내용이 생성한 묶음과 다릅니다")
        content_sha = check_readback(written)
        try:
            # Create only if absent, even if another writer published while we were compiling.
            if os.name == "nt":
                os.rename(tmp, out)  # Windows rename refuses an existing destination.
            else:
                os.link(tmp, out)  # POSIX rename would replace the destination.
        except FileExistsError:
            if (out.is_symlink() or not out.is_file() or out.stat().st_size != len(written)
                    or out.read_bytes() != written):
                raise StaticBundleError(f"기존 파일을 덮어쓸 수 없습니다. 새 .etspol 경로를 지정하세요: {out}") from None
        return content_sha
    finally:
        tmp.unlink(missing_ok=True)


def read_static_bundle(path: str | Path) -> StaticPoliticsBundle:
    return decode_bundle(Path(path).read_bytes())


def _decode_array(name: str, rec: Any, errors: list[str]) -> np.ndarray | None:
    want = _ARRAYS[name]
    if not isinstance(rec, dict) or set(rec) != {"dtype", "shape", "data"}:
        errors.append(f"배열 {name} 형식 오류")
        return None
    if rec["dtype"] != want:
        errors.append(f"배열 {name} dtype {rec['dtype']} (계약 {want})")
        return None
    shape = rec["shape"]
    if not (isinstance(shape, list) and len(shape) == 2 and all(isinstance(x, int) and x >= 0 for x in shape)):
        errors.append(f"배열 {name} shape {shape}")
        return None
    dt = np.dtype(want)
    if not isinstance(rec["data"], bytes) or len(rec["data"]) != shape[0] * shape[1] * dt.itemsize:
        errors.append(f"배열 {name} 데이터 길이가 shape와 다릅니다")
        return None
    a = np.frombuffer(rec["data"], dtype=dt).reshape(shape).copy()
    if dt == np.bool_ and not np.isin(np.frombuffer(rec["data"], dtype=np.uint8), (0, 1)).all():
        errors.append(f"배열 {name}에 0/1이 아닌 bool 바이트가 있습니다")
    a.setflags(write=False)
    return a


def _check_content(c: dict[str, Any], errors: list[str]) -> dict[str, np.ndarray]:
    if list(c) != list(_CONTENT_KEYS):
        errors.append(f"항목 구성이 계약과 다릅니다: {list(c)}")
        return {}
    if c["kind"] != BUNDLE_KIND:
        errors.append(f"종류 {c['kind']!r} (계약 {BUNDLE_KIND!r})")
    if c["bundle_format"] != BUNDLE_FORMAT_VERSION:
        errors.append(f"묶음 형식 {c['bundle_format']} (지원 {BUNDLE_FORMAT_VERSION})")
    if c["politics_model_version"] != POLITICS_MODEL_VERSION:
        errors.append(f"정치 모델 {c['politics_model_version']} (지원 {POLITICS_MODEL_VERSION})")
    if c["approved_release"] != {"zip_sha256": APPROVED_R6_ZIP_SHA256, "files": APPROVED_R6_FILE_SHA256}:
        errors.append("승인 r6 해시 기록이 다릅니다(다른 판본의 데이터)")
    if not (isinstance(c["registry_sha256"], dict) and sorted(c["registry_sha256"]) == sorted(REGISTRY_FILES)):
        errors.append("등록부 원본 해시 기록이 없거나 다릅니다")
    for k in _ID_LISTS:
        v = c[k]
        if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            errors.append(f"{k}는 문자열 목록이어야 합니다")
        elif k not in ("law_category",) and len(set(v)) != len(v):
            errors.append(f"{k}에 중복이 있습니다")
    if errors:
        return {}
    if tuple(c["axes"]) != AXES:
        errors.append(f"축 순서 {c['axes']}")
    n_i, n_l, n_g, n_p = len(c["ideology_ids"]), len(c["law_ids"]), len(c["ig_ids"]), len(c["profession_names"])
    if n_i != N_IDEO or n_l != N_LAW or len(c["law_category"]) != n_l:
        errors.append(f"이념 {n_i} / 법률 {n_l} / 범주 {len(c['law_category'])} (계약 {N_IDEO} / {N_LAW})")
    if not isinstance(c["arrays"], dict) or list(c["arrays"]) != list(_ARRAYS):
        errors.append("배열 구성이 계약과 다릅니다")
        return {}
    a = {k: _decode_array(k, c["arrays"][k], errors) for k in _ARRAYS}
    if errors:
        return {}
    shapes = {"vectors_x2": (n_i, len(AXES)), "vector_valid": (n_i, len(AXES)), "ig_affinity": (n_g, n_i),
              "prof_affinity": (n_p, n_i), "dplus_score": (n_i, n_l), "dplus_tier": (n_i, n_l),
              "dplus_valid": (n_i, n_l)}
    for k, s in shapes.items():
        if a[k].shape != s:
            errors.append(f"배열 {k} shape {a[k].shape} (계약 {s})")
    if errors:
        return {}
    # null / explicit 0 invariants
    for r in range(n_i):
        for x in range(len(AXES)):
            e = axis_code_error(int(a["vectors_x2"][r, x]), bool(a["vector_valid"][r, x]))
            if e is not None:
                errors.append(f"축 {c['ideology_ids'][r]} {AXES[x]}: {e}")
    sc, ti, va = a["dplus_score"], a["dplus_tier"], a["dplus_valid"]
    none = TIER_CODE["none"]
    if not np.isfinite(sc).all() or (np.abs(sc) > 2.0).any():
        errors.append("D+ 점수가 유한한 -2..2 범위를 벗어납니다")
    if ((ti < 0) | (ti >= len(TIER_NAMES))).any():
        errors.append("D+ tier 코드 범위 오류")
    if ((~va) & ((sc != 0.0) | (ti != none))).any():
        errors.append("NO_STANCE 칸에 점수 또는 출처 tier가 있습니다(입장 없음과 0이 섞임)")
    if (va & (ti == none)).any():
        errors.append("유효 칸의 출처 tier가 none입니다")
    if ((ti == TIER_CODE["core"]) & (np.abs(sc) != 2.0)).any():
        errors.append("core 칸 점수가 ±2가 아닙니다")
    for k in ("ig_affinity", "prof_affinity"):
        if not np.isfinite(a[k]).all() or (a[k] < 0).any():
            errors.append(f"{k}에 유한하지 않거나 음수인 값이 있습니다")
    return a


def decode_bundle(data: bytes) -> StaticPoliticsBundle:
    try:
        outer = msgpack.unpackb(zstd.ZstdDecompressor().decompress(data), raw=False)
    except (zstd.ZstdError, ValueError, msgpack.UnpackException) as exc:
        raise StaticBundleError(f"정치 정적 묶음을 풀 수 없습니다(손상): {exc}") from exc
    if not isinstance(outer, dict) or set(outer) != {"kind", "content_sha256", "content"}:
        raise StaticBundleError("정치 정적 묶음의 겉 구조가 계약과 다릅니다")
    if outer["kind"] != BUNDLE_KIND:
        raise StaticBundleError(f"정치 정적 묶음이 아닙니다: {outer['kind']!r}")
    body = outer["content"]
    if not isinstance(body, bytes) or _sha(body) != outer["content_sha256"]:
        raise StaticBundleError("내용 SHA-256이 기록과 다릅니다(손상 또는 변조)")
    try:
        c = msgpack.unpackb(body, raw=False)
    except (ValueError, msgpack.UnpackException) as exc:
        raise StaticBundleError(f"내용을 풀 수 없습니다: {exc}") from exc
    if not isinstance(c, dict):
        raise StaticBundleError("내용이 사전 형식이 아닙니다")
    errors: list[str] = []
    a = _check_content(c, errors)
    if errors:
        raise StaticBundleError("; ".join(errors))
    return StaticPoliticsBundle(
        content_sha256=outer["content_sha256"], politics_model_version=c["politics_model_version"],
        approved_release=c["approved_release"], registry_sha256=dict(c["registry_sha256"]),
        axes=tuple(c["axes"]), ideology_ids=tuple(c["ideology_ids"]), ig_ids=tuple(c["ig_ids"]),
        profession_names=tuple(c["profession_names"]), law_ids=tuple(c["law_ids"]),
        law_category=tuple(c["law_category"]), **a)


def compare_with_live(bundle: StaticPoliticsBundle, dplus_dir: Path = DPLUS_DIR) -> list[str]:
    """Differences between a stored bundle and a fresh verified compile of the repository data ([] = same)."""
    live = decode_bundle(encode_bundle(build_static_bundle(dplus_dir)))
    out = []
    for f in ("registry_sha256", "axes", "ideology_ids", "ig_ids", "profession_names", "law_ids", "law_category"):
        if getattr(bundle, f) != getattr(live, f):
            out.append(f"{f} 다름")
    for f in _ARRAYS:
        x, y = getattr(bundle, f), getattr(live, f)
        if x.dtype != y.dtype or x.shape != y.shape or x.tobytes() != y.tobytes():
            out.append(f"배열 {f} 다름")
    return out
