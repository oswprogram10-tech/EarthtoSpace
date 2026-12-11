"""B2-FIX-03 B202-05: the ideology axis decoder checks the stored pair before converting anything.

Codex: decode_axis_value ran int() on its input, so True, 1.9 and "2" decoded. The stored form is the int8 x 2
code with a bool validity mask (design 8.3.24); a Python int or a NumPy signed integer code in -4..4 and a
bool / np.bool_ mask are accepted, every other type is refused, and no position is code 0.
"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pytest

from game.politics.ideology_registry import (
    AXES,
    IdeologyRegistryError,
    axis_code_error,
    decode_axis_value,
    encode_axis_value,
    ideology_registry,
)


@pytest.mark.parametrize("code", [True, False, np.True_, 1.9, 2.0, np.float64(2.0), np.float32(1.0), "2", None,
                                  Decimal(2), np.uint8(2), float("nan"), float("inf"), [2], 2 + 0j],
                         ids=lambda c: f"{type(c).__name__}:{c!r}")
def test_decoder_refuses_codes_of_other_types(code):
    for valid in (True, False):
        assert axis_code_error(code, valid) is not None
        with pytest.raises(IdeologyRegistryError):
            decode_axis_value(code, valid)


@pytest.mark.parametrize("code", [5, -5, 127, np.int8(-128), np.int64(9)])
def test_decoder_refuses_codes_outside_minus4_to_4(code):
    with pytest.raises(IdeologyRegistryError, match="범위"):
        decode_axis_value(code, True)


@pytest.mark.parametrize("valid", [1, 0, "True", None, 1.0, np.int8(1)], ids=repr)
def test_decoder_refuses_masks_that_are_not_bool(valid):
    with pytest.raises(IdeologyRegistryError, match="유효 표시"):
        decode_axis_value(2, valid)


def test_no_position_is_code_zero_only():
    assert decode_axis_value(0, False) is None and decode_axis_value(np.int8(0), np.False_) is None
    for c in (1, -4, np.int8(2)):
        with pytest.raises(IdeologyRegistryError, match="부호는 0"):
            decode_axis_value(c, False)


@pytest.mark.parametrize("code,want", [(4, 2), (-3, -1.5), (0, 0), (np.int8(1), 0.5), (np.int16(-2), -1),
                                       (np.int32(3), 1.5), (np.int64(-4), -2)], ids=repr)
def test_accepted_integer_codes(code, want):
    got = decode_axis_value(code, True)
    assert got == want and type(got) is type(want)
    assert decode_axis_value(code, np.True_) == want


def test_every_stored_registry_cell_decodes_with_its_own_numpy_types():
    reg = ideology_registry()
    for r, i in enumerate(reg.ideologies):
        for a in range(len(AXES)):
            code, valid = reg.vectors_x2[r, a], reg.vector_valid[r, a]
            assert type(code) is np.int8 and type(valid) is np.bool_
            assert decode_axis_value(code, valid) == i.vector[a]
    null = int((~reg.vector_valid).sum())
    zero = int((reg.vector_valid & (reg.vectors_x2 == 0)).sum())
    assert null > 0 and zero > 0, "the data has both null and valid-0 axes; they stay apart"


def test_encode_and_decode_are_inverse_on_the_whole_grid():
    for x2 in range(-4, 5):
        v = x2 // 2 if x2 % 2 == 0 else x2 / 2
        assert encode_axis_value(v) == (x2, True)
        assert decode_axis_value(np.int8(x2), np.True_) == v
    assert encode_axis_value(None) == (0, False)
