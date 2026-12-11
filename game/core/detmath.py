"""Deterministic cosine for the DETERMINISTIC_B_COS numeric contract (B2-DET-02, design 11.8.7 B2-U01).

``det_cos`` is candidate B of B2-DET-01 carried into the product unchanged: a fixed algorithm built only from
IEEE-754 binary64 +, -, *, one round-to-nearest trick and comparisons, in a fixed order, with no call into the
platform math library. It must be compiled with fastmath OFF (no FMA contraction, no reassociation); every
function in this module is ``@njit(fastmath=False)``.

Algorithm (specification, not a copy of a binary): FreeBSD msun ``e_rem_pio2.c`` "medium" Cody-Waite reduction
(up to 3 rounds, pi/2 split into 33 + 33 + 33 + 53 bits) followed by the ``k_cos.c`` / ``k_sin.c`` polynomials.
It always takes the medium path, also for small |x| (FreeBSD takes faster paths there, so FreeBSD's own cos can
differ from this kernel in the last bit). Error < 1 ulp; NOT correctly rounded. The 19 constants below were
compared bit for bit with the hex words in the FreeBSD sources (B2-DET-02 NUMERIC_CONTRACT.md).
``x * INVPIO2 + TOINT - TOINT`` is the ``rnint`` of FreeBSD's math_private.h (1.5 * 2^52, ties to even).

Supported domain: finite |x| < 2^20 * pi/2 (MEDIUM_LIMIT, about 1.647e6 rad). Outside it (and for NaN or
+-Inf) ``det_cos`` returns NaN; callers must reject such inputs before they reach the kernel
(game.core.numeric_contract.phase_domain_errors) and must never fall back to the platform cos.

Licence of the algorithm and constants (FreeBSD msun, from Sun fdlibm):
  Copyright (C) 1993 by Sun Microsystems, Inc. All rights reserved.
  Developed at SunSoft, a Sun Microsystems, Inc. business.
  Permission to use, copy, modify, and distribute this software is freely granted, provided that this notice
  is preserved.
"""

from __future__ import annotations

import math
import struct

import numpy as np
from numba import njit

INVPIO2 = 6.36619772367581382433e-01  # 0x3FE45F30 0x6DC9C883  53 bits of 2/pi
PIO2_1 = 1.57079632673412561417e00  # 0x3FF921FB 0x54400000  first 33 bits of pi/2
PIO2_1T = 6.07710050650619224932e-11  # 0x3DD0B461 0x1A626331  pi/2 - PIO2_1
PIO2_2 = 6.07710050630396597660e-11  # 0x3DD0B461 0x1A600000  second 33 bits of pi/2
PIO2_2T = 2.02226624879595063154e-21  # 0x3BA3198A 0x2E037073  pi/2 - (PIO2_1 + PIO2_2)
PIO2_3 = 2.02226624871116645580e-21  # 0x3BA3198A 0x2E000000  third 33 bits of pi/2
PIO2_3T = 8.47842766036889956997e-32  # 0x397B839A 0x252049C1  pi/2 - (PIO2_1 + PIO2_2 + PIO2_3)
TOINT = 6755399441055744.0  # 1.5 * 2^52
MEDIUM_LIMIT = 1647099.3291652855  # 2^20 * pi/2 (rounded down); |x| must be strictly below it

C1 = 4.16666666666666019037e-02  # 0x3FA55555 0x5555554C
C2 = -1.38888888888741095749e-03  # 0xBF56C16C 0x16C15177
C3 = 2.48015872894767294178e-05  # 0x3EFA01A0 0x19CB1590
C4 = -2.75573143513906633035e-07  # 0xBE927E4F 0x809C52AD
C5 = 2.08757232129817482790e-09  # 0x3E21EE9E 0xBDB4B1C4
C6 = -1.13596475577881948265e-11  # 0xBDA8FAE9 0xBE8838D4
S1 = -1.66666666666666324348e-01  # 0xBFC55555 0x55555549
S2 = 8.33333333332248946124e-03  # 0x3F811111 0x1110F8A6
S3 = -1.98412698298579493134e-04  # 0xBF2A01A0 0x19C161D5
S4 = 2.75573137070700676789e-06  # 0x3EC71DE3 0x57B1FE7D
S5 = -2.50507602534068634195e-08  # 0xBE5AE5E6 0x8A2B9CEB
S6 = 1.58969099521155010221e-10  # 0x3DE5D93A 0x5ACFD57C

# Hex words of the constants as written in the FreeBSD sources (checked by tests/test_b2_det02_numeric_contract.py).
FREEBSD_HEX: dict[str, str] = {
    "INVPIO2": "3FE45F306DC9C883", "PIO2_1": "3FF921FB54400000", "PIO2_1T": "3DD0B4611A626331",
    "PIO2_2": "3DD0B4611A600000", "PIO2_2T": "3BA3198A2E037073", "PIO2_3": "3BA3198A2E000000",
    "PIO2_3T": "397B839A252049C1", "C1": "3FA555555555554C", "C2": "BF56C16C16C15177",
    "C3": "3EFA01A019CB1590", "C4": "BE927E4F809C52AD", "C5": "3E21EE9EBDB4B1C4", "C6": "BDA8FAE9BE8838D4",
    "S1": "BFC5555555555549", "S2": "3F8111111110F8A6", "S3": "BF2A01A019C161D5", "S4": "3EC71DE357B1FE7D",
    "S5": "BE5AE5E68A2B9CEB", "S6": "3DE5D93A5ACFD57C",
}


# --- compiled kernels (fastmath OFF) -------------------------------------------------------------------------
@njit(fastmath=False, nogil=True, cache=True)
def _exp_field(v: float) -> int:
    """Biased binary exponent field of v (0 for zero): a bit read (LLVM bitcast), no rounding, no call."""
    return (np.float64(v).view(np.int64) >> 52) & 0x7FF


@njit(fastmath=False, nogil=True, cache=True)
def _rem_pio2(x: float):
    """x = n*pi/2 + (y0 + y1) with |y0 + y1| <~ pi/4; medium path of e_rem_pio2.c."""
    fn = x * INVPIO2 + TOINT
    fn = fn - TOINT
    n = int(fn)
    r = x - fn * PIO2_1
    w = fn * PIO2_1T  # first round, good to 85 bits
    y0 = r - w
    j = _exp_field(x)
    if j - _exp_field(y0) > 16:  # second round, good to 118 bits
        t = r
        w = fn * PIO2_2
        r = t - w
        w = fn * PIO2_2T - ((t - r) - w)
        y0 = r - w
        if j - _exp_field(y0) > 49:  # third round, 151 bits
            t = r
            w = fn * PIO2_3
            r = t - w
            w = fn * PIO2_3T - ((t - r) - w)
            y0 = r - w
    y1 = (r - y0) - w
    return n, y0, y1


@njit(fastmath=False, nogil=True, cache=True)
def _k_cos(x: float, y: float) -> float:
    z = x * x
    w = z * z
    r = z * (C1 + z * (C2 + z * C3)) + w * w * (C4 + z * (C5 + z * C6))
    hz = 0.5 * z
    w = 1.0 - hz
    return w + (((1.0 - w) - hz) + (z * r - x * y))


@njit(fastmath=False, nogil=True, cache=True)
def _k_sin(x: float, y: float) -> float:
    z = x * x
    w = z * z
    r = S2 + z * (S3 + z * S4) + z * w * (S5 + z * S6)
    v = z * x
    return x - ((z * (0.5 * y - v * r) - y) - v * S1)


@njit(fastmath=False, nogil=True, cache=True)
def det_cos(x: float) -> float:
    """Deterministic cos(x) for finite |x| < MEDIUM_LIMIT; NaN outside (callers reject such x first)."""
    if not (abs(x) < MEDIUM_LIMIT):  # NaN, +-Inf or outside the supported domain
        return math.nan
    n, y0, y1 = _rem_pio2(x)
    q = n & 3
    if q == 0:
        return _k_cos(y0, y1)
    if q == 1:
        return -_k_sin(y0, y1)
    if q == 2:
        return -_k_cos(y0, y1)
    return _k_sin(y0, y1)


@njit(fastmath=False, nogil=True, cache=True)
def det_cos_array(xs: np.ndarray) -> np.ndarray:
    """det_cos over a float64 array, in index order (golden-vector checks)."""
    out = np.empty(xs.shape[0], dtype=np.float64)
    for i in range(xs.shape[0]):
        out[i] = det_cos(xs[i])
    return out


# --- the same algorithm in plain Python (UI / tools; same IEEE operations, checked bit for bit) ---------------
def _exp_field_py(v: float) -> int:
    return (struct.unpack("<q", struct.pack("<d", v))[0] >> 52) & 0x7FF


def det_cos_py(x: float) -> float:
    """Plain-Python det_cos: the same operations in the same order (bit-identical by test)."""
    x = float(x)
    if not (abs(x) < MEDIUM_LIMIT):
        return math.nan
    fn = x * INVPIO2 + TOINT
    fn = fn - TOINT
    n = int(fn)
    r = x - fn * PIO2_1
    w = fn * PIO2_1T
    y0 = r - w
    j = _exp_field_py(x)
    if j - _exp_field_py(y0) > 16:
        t = r
        w = fn * PIO2_2
        r = t - w
        w = fn * PIO2_2T - ((t - r) - w)
        y0 = r - w
        if j - _exp_field_py(y0) > 49:
            t = r
            w = fn * PIO2_3
            r = t - w
            w = fn * PIO2_3T - ((t - r) - w)
            y0 = r - w
    y1 = (r - y0) - w
    q = n & 3
    if q == 0 or q == 2:
        z = y0 * y0
        w = z * z
        rr = z * (C1 + z * (C2 + z * C3)) + w * w * (C4 + z * (C5 + z * C6))
        hz = 0.5 * z
        w = 1.0 - hz
        c = w + (((1.0 - w) - hz) + (z * rr - y0 * y1))
        return c if q == 0 else -c
    z = y0 * y0
    w = z * z
    rr = S2 + z * (S3 + z * S4) + z * w * (S5 + z * S6)
    v = z * y0
    s = y0 - ((z * (0.5 * y1 - v * rr) - y1) - v * S1)
    return -s if q == 1 else s
