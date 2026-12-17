"""ETS-M4-1-HOLDS-APPLY-01: approved single-cell corrections of the 1836 world layer (display only).

The 1836 overlay changes display and picking only. The loader validates it against
the shared grid, scenario bindings and approved coordinate digest:

- redirects: a cell is shown and picked as another piece of the layer, e.g. a one-cell hold as the
  neighbouring piece of its game-approximation country, or an Aral cell as the historical Aral water.
  A redirect never touches a province of a game state: nothing becomes playable or owned by it.
- Aral default water (ARAL-WATER-DEFAULT-01): exactly the listed held Aral cells are shown and picked as
  the Aral water piece with the same parent province (a play approximation; the audit keeps it apart from
  historically evidenced water). Accepted only for the manifest's uids, targets and coordinate-list hash;
  the general reach check of water redirects is not relaxed for anything else.
- coast masks: a 16x16 land mask for a cell (bit set = land; row 0 north, bit 0 west). The unmasked part
  is drawn as sea; ownership and picking of the cell stay as they are.

The rules and the source hashes are in data/review/1836_holds_corrections_manifest.json.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from game.geo.schema import KIND_CODE

OVERLAY_SCHEMA = "ets_1836_holds_overlay/1"
OVERLAY_FILE = "holds_overlay_1836.json"
MANIFEST_PATH = Path(__file__).resolve().parents[2] / "data" / "review" / "1836_holds_corrections_manifest.json"
BUILD_HINT = "python tools/check_public_maps.py"
MASK_N = 16
MAX_WATER_REACH = 8  # cells: a water redirect points to the lake piece it lies in, not to a far one
REDIRECT_KINDS = ("owner", "water", "aral_default")


def coords_sha256(cells) -> str:
    """Hash of a coordinate list: the sorted 'row,col' lines joined by newline."""
    return hashlib.sha256("\n".join(f"{r},{c}" for r, c in sorted(cells)).encode("utf-8")).hexdigest()


def _manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


class HoldsOverlayError(Exception):
    """The overlay is missing, damaged or made for another layer."""


@dataclass
class HoldsOverlay:
    redirects: tuple[tuple[int, int, int], ...]  # (row, col, dense shown and picked there)
    coast_masks: tuple[tuple[int, int, tuple[int, ...]], ...]  # (row, col, 16 row bit masks)
    meta: dict

    @property
    def counts(self) -> dict:
        return dict(self.meta.get("counts", {}))


def content_sha(b: dict) -> str:
    body = {k: v for k, v in b.items() if k != "content_sha256"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def seal(b: dict) -> dict:
    b["content_sha256"] = content_sha(b)
    return b


def _touches(uid_map: np.ndarray, r: int, c: int, target: int) -> bool:
    h, w = uid_map.shape
    return any(int(uid_map[min(max(r + dy, 0), h - 1), (c + dx) % w]) == target
               for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)))


def _near(uid_map: np.ndarray, r: int, c: int, target: int, reach: int) -> bool:
    h, w = uid_map.shape
    rows = slice(max(r - reach, 0), min(r + reach + 1, h))
    cols = [(c + dx) % w for dx in range(-reach, reach + 1)]
    return bool(np.any(uid_map[rows][:, cols] == target))


def load_holds_overlay(layer, folder: Path | None = None, game_bound_base_uids: set[int] | None = None,
                       readonly_state_of_dense: np.ndarray | None = None, manifest: dict | None = None) -> HoldsOverlay:
    """Load and check the overlay for this world layer. game_bound_base_uids: base provinces of the
    running game's states (no redirect may start or end on one); readonly_state_of_dense: read-only
    states per layer piece (an owner redirect may not move a cell into or out of one)."""
    folder = Path(folder) if folder is not None else layer.folder
    if folder is None:
        raise HoldsOverlayError("the world layer has no folder")
    path = folder / OVERLAY_FILE
    if not path.is_file():
        raise HoldsOverlayError(f"not built ({OVERLAY_FILE} missing in {folder})")
    b = json.loads(path.read_bytes().decode("utf-8"))
    if b.get("schema") != OVERLAY_SCHEMA:
        raise HoldsOverlayError(f"unknown overlay schema {b.get('schema')!r}")
    wl = b.get("world_layer", {})
    if wl.get("uid_grid_sha256") != layer.meta.get("uid_grid_sha256") or (
            layer.meta.get("geo_json_sha256") and wl.get("geo_json_sha256") != layer.meta.get("geo_json_sha256")):
        raise HoldsOverlayError("made for another 1836 world layer")
    if b.get("content_sha256") != content_sha(b):
        raise HoldsOverlayError("overlay content differs from its own hash (damaged or edited)")
    man = manifest if manifest is not None else _manifest()
    adw = man.get("aral_water_default")
    if adw is not None and b.get("aral_water_default_sha256") != adw["coords_sha256"]:
        raise HoldsOverlayError("built before the current Aral water rule (rebuild the overlay)")
    geo, umap = layer.geo, layer.uid_map
    h, w = umap.shape
    pos = {int(u): i for i, u in enumerate(geo.province_uid.tolist())}
    bound = game_bound_base_uids or set()
    ro = readonly_state_of_dense
    land, seen = KIND_CODE["land"], set()

    def cell_of(e: dict) -> tuple[int, int, int]:
        r, c = int(e["row"]), int(e["col"])
        if not (0 <= r < h and 0 <= c < w) or int(umap[r, c]) != int(e["layer_uid"]):
            raise HoldsOverlayError(f"cell ({r},{c}) does not hold uid {e.get('layer_uid')}")
        if (r, c) in seen:
            raise HoldsOverlayError(f"cell ({r},{c}) is corrected twice")
        seen.add((r, c))
        return r, c, pos[int(e["layer_uid"])]

    redirects, aral_cells = [], []
    for e in b.get("redirects", []):
        r, c, own = cell_of(e)
        kind = e.get("kind")
        t = pos.get(int(e["target_uid"]), -1)
        if kind not in REDIRECT_KINDS or t < 0:
            raise HoldsOverlayError(f"cell ({r},{c}): bad redirect")
        if int(geo.province_kind[own]) != land:
            raise HoldsOverlayError(f"cell ({r},{c}): only land cells are redirected")
        for d in (own, t):
            if int(layer.parent_uid[d]) in bound:
                raise HoldsOverlayError(f"cell ({r},{c}): touches a province of a game state")
            if ro is not None and int(ro[d]) >= 0:
                raise HoldsOverlayError(f"cell ({r},{c}): touches a read-only state")
        if kind == "owner":
            if int(geo.province_kind[t]) != land or not _touches(umap, r, c, int(e["target_uid"])):
                raise HoldsOverlayError(f"cell ({r},{c}): the owner donor is not neighbouring land")
        elif kind == "aral_default":
            want = (adw or {}).get("uids", {}).get(str(int(e["layer_uid"])))
            if want is None or int(e["target_uid"]) != int(want) or int(geo.province_kind[t]) != KIND_CODE["lake"] \
                    or int(layer.parent_uid[t]) != int(layer.parent_uid[own]):
                raise HoldsOverlayError(f"cell ({r},{c}): not an approved Aral water cell")
            aral_cells.append((r, c))
        elif int(geo.province_kind[t]) == land or not _near(umap, r, c, int(e["target_uid"]), MAX_WATER_REACH):
            raise HoldsOverlayError(f"cell ({r},{c}): the water target is not nearby water")
        redirects.append((r, c, t))
    if (aral_cells and adw is None) or (adw is not None and (len(aral_cells) != int(adw["cells"])
                                                          or coords_sha256(aral_cells) != adw["coords_sha256"])):
        raise HoldsOverlayError("Aral water cells differ from the approved coordinate list")
    masks = []
    for e in b.get("coast_masks", []):
        r, c, own = cell_of(e)
        rows = tuple(int(x) for x in e["mask_rows"])
        if len(rows) != MASK_N or any(not 0 <= x < (1 << MASK_N) for x in rows):
            raise HoldsOverlayError(f"cell ({r},{c}): mask is not {MASK_N}x{MASK_N}")
        if int(geo.province_kind[own]) != land:
            raise HoldsOverlayError(f"cell ({r},{c}): coast mask on a non-land cell")
        masks.append((r, c, rows))
    if len(masks) > 255:
        raise HoldsOverlayError("more than 255 coast masks")
    return HoldsOverlay(tuple(redirects), tuple(masks), b)


def try_load_holds_overlay(layer, folder: Path | None = None, **kw) -> tuple[HoldsOverlay | None, str]:
    """Never raises: (overlay, "") or (None, reason)."""
    try:
        return load_holds_overlay(layer, folder, **kw), ""
    except HoldsOverlayError as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - unreadable file etc.: reported, the map stays uncorrected
        return None, f"{type(exc).__name__}: {exc}"


def mask_textures(overlay: HoldsOverlay | None, shape: tuple[int, int]) -> tuple[np.ndarray, np.ndarray] | None:
    """(index map uint8 [H, W], 0 = no mask / k = row k-1 of the table; mask table int32 [N, 16]) or None."""
    if overlay is None or not overlay.coast_masks:
        return None
    idx = np.zeros(shape, dtype=np.uint8)
    table = np.zeros((len(overlay.coast_masks), MASK_N), dtype=np.int32)
    for k, (r, c, rows) in enumerate(overlay.coast_masks):
        idx[r, c] = k + 1
        table[k] = rows
    return idx, table


def mask_is_land(overlay: HoldsOverlay, row: int, col: int, fy: float, fx: float) -> bool | None:
    """Whether the point (fy, fx in [0, 1) inside the cell, from its north-west corner) of a masked cell is
    drawn as land; None when the cell has no mask. Same rule as the shader."""
    for r, c, rows in overlay.coast_masks:
        if (r, c) == (row, col):
            sy, sx = min(int(fy * MASK_N), MASK_N - 1), min(int(fx * MASK_N), MASK_N - 1)
            return bool((rows[sy] >> sx) & 1)
    return None
