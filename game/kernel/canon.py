"""One byte form for one value, on every machine: what hashes and saved records are made of."""

from __future__ import annotations

import json
import math
from typing import Any


def canonical_json(value: Any) -> bytes:
    """Sorted keys, no spaces, UTF-8. NaN and infinity are refused: they have no one form and never belong in a record."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def plain_data_error(value: Any, path: str = "data", depth: int = 0) -> str:
    """Why ``value`` cannot be part of a saved record ("" = it can). Only str-keyed dicts, lists, str, int, float, bool, None:
    what comes back from a save is then exactly what was written (no tuple turned list, no int key turned text)."""
    if depth > 32:
        return f"{path}: 너무 깊은 자료입니다"
    if value is None or type(value) in (str, bool):
        return ""
    if type(value) is int:
        return "" if -(2**63) <= value < 2**63 else f"{path}: 64비트를 넘는 정수입니다"
    if type(value) is float:
        return "" if math.isfinite(value) else f"{path}: 숫자가 아닌 값(NaN/무한)입니다"
    if type(value) is list:
        for i, v in enumerate(value):
            why = plain_data_error(v, f"{path}[{i}]", depth + 1)
            if why:
                return why
        return ""
    if type(value) is dict:
        for k, v in value.items():
            if type(k) is not str:
                return f"{path}: 문자열이 아닌 키 {k!r}"
            why = plain_data_error(v, f"{path}.{k}", depth + 1)
            if why:
                return why
        return ""
    return f"{path}: 저장할 수 없는 형식 {type(value).__name__}"
