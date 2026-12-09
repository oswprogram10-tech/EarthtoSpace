"""Fast binary save/load persistence using msgpack + zstandard with exact SoA fidelity."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from typing import Any

import msgpack
import numpy as np
import zstandard as zstd

from game.core.engine import SimulationCore
from game.core.state import SimState


def _encode_state(state: SimState) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for f in fields(SimState):
        val = getattr(state, f.name)
        if isinstance(val, np.ndarray):
            payload[f.name] = {
                "__ndarray__": True,
                "dtype": str(val.dtype),
                "shape": list(val.shape),
                "data": val.tobytes(),
            }
        elif isinstance(val, dict):
            # bldg_code_to_idx uses tuple(int, str) keys which are serialized as [int, str] pairs
            if f.name == "bldg_code_to_idx":
                payload[f.name] = {"__bldg_map__": [[int(k[0]), str(k[1]), int(v)] for k, v in val.items()]}
            else:
                payload[f.name] = val
        else:
            payload[f.name] = val
    return payload


def _decode_state(payload: dict[str, Any]) -> SimState:
    kwargs: dict[str, Any] = {}
    for f in fields(SimState):
        if f.name not in payload:
            continue
        raw = payload[f.name]
        if isinstance(raw, dict) and raw.get("__ndarray__"):
            arr = np.frombuffer(raw["data"], dtype=np.dtype(raw["dtype"])).reshape(tuple(raw["shape"])).copy()
            kwargs[f.name] = arr
        elif isinstance(raw, dict) and "__bldg_map__" in raw:
            kwargs[f.name] = {(int(r), str(k)): int(v) for r, k, v in raw["__bldg_map__"]}
        else:
            kwargs[f.name] = raw
    return SimState(**kwargs)


def save_simulation(core: SimulationCore, path: str | Path) -> Path:
    """Serialize SimulationCore state via msgpack + zstandard compressed binary."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_bytes = msgpack.packb(_encode_state(core.state), use_bin_type=True)
    compressed = zstd.ZstdCompressor(level=3).compress(raw_bytes)
    out_path.write_bytes(compressed)
    return out_path


def load_simulation(path: str | Path) -> SimulationCore:
    """Restore SimulationCore from a msgpack + zstandard save file."""
    compressed = Path(path).read_bytes()
    raw_bytes = zstd.ZstdDecompressor().decompress(compressed)
    payload = msgpack.unpackb(raw_bytes, raw=False)
    state = _decode_state(payload)
    return SimulationCore(state)
