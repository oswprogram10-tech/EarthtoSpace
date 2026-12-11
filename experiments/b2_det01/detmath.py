"""B2-DET-01 EXPERIMENT ONLY - not connected to the product. Candidate deterministic kernels for the orbital
phase penalty 0.5 * (1 - cos(2*pi*(week - offset) / synodic)) and the launch latitude multiplier
1 + 0.4 * sin(|lat|)^2.

Candidate B, ``det_cos`` / ``det_sin``: a fixed algorithm built only from IEEE-754 binary64 +, -, *, a
round-to-nearest trick and comparisons, in a fixed order, with no call into the platform math library. With
fastmath off (no contraction into FMA, no reassociation) an IEEE-754 machine is expected to give the same bits;
this was measured only on one x86-64 machine with several ISA settings (B2-DET-01 REPORT 3.3). The
algorithm is the FreeBSD msun one: the "medium" Cody-Waite reduction of e_rem_pio2.c (3 rounds, pi/2 split
into 33 + 33 + 33 + 53 bits) followed by the k_cos.c / k_sin.c polynomials (error < 1 ulp, NOT correctly
rounded). It is used here as a specification, always through the medium path (FreeBSD itself takes faster
paths for small |x|, so its bits may differ from this kernel). Domain: finite |x| < 2^20 * pi/2 (about
1.6e6 rad, a million weeks at synodic 4); outside it the kernel returns NaN (the caller must not get there).

The constants below were transcribed for this experiment and checked only through the accuracy comparison
(88,506 inputs, max 1 ulp); before any adoption they must be compared digit by digit with the FreeBSD sources
(lib/msun/src/e_rem_pio2.c, k_cos.c, k_sin.c).

Licence of the algorithm and constants (FreeBSD msun, from Sun fdlibm):
  Copyright (C) 1993 by Sun Microsystems, Inc. All rights reserved.
  Developed at SunSoft, a Sun Microsystems, Inc. business.
  Permission to use, copy, modify, and distribute this software is freely granted, provided that this notice
  is preserved.

Candidate D, ``phase_table``: phase per (synodic, k = (week - offset) mod synodic) from the exact rational
angle 2*pi*k/synodic, correctly rounded once (generated offline with Decimal). A new numeric contract: its bits
are not the current product's bits even where the platform cos is correct, because the current angle is
rounded before cos is taken.

Candidate E, ``cordic_phase``: integer CORDIC on an exact integer fraction of a turn; only int64 operations,
converted to binary64 at the end (one exact division by 2^41). Deterministic on any two's-complement machine;
tables generated with Decimal. Max error 4.6e-12 on the real synodics (measured), far above 1 ulp: a different
accuracy class.
Domain: synodic < 2^33.

The same Python source is compiled by Numba (``*_nb``) and run as plain Python (``*_py``): both use the same
IEEE double operations, which is one of the bit-reproducibility checks.
"""
from __future__ import annotations

import math
import struct
from decimal import Decimal, getcontext

import numpy as np
from numba import njit, prange

# --- candidate B: rem_pio2 medium path + kernels (FreeBSD msun constants) -------------------------------------
INVPIO2 = 6.36619772367581382433e-01  # 53 bits of 2/pi
PIO2_1 = 1.57079632673412561417e+00  # first 33 bits of pi/2
PIO2_1T = 6.07710050650619224932e-11  # pi/2 - PIO2_1
PIO2_2 = 6.07710050630396597660e-11  # second 33 bits of pi/2
PIO2_2T = 2.02226624879595063154e-21  # pi/2 - (PIO2_1 + PIO2_2)
PIO2_3 = 2.02226624871116645580e-21  # third 33 bits of pi/2
PIO2_3T = 8.47842766036889956997e-32  # pi/2 - (PIO2_1 + PIO2_2 + PIO2_3)
TOINT = 6755399441055744.0  # 1.5 * 2^52: x + TOINT - TOINT rounds x to the nearest integer (ties to even)
MEDIUM_LIMIT = 1647099.3291652855  # 2^20 * pi/2 (rounded down)

C1 = 4.16666666666666019037e-02
C2 = -1.38888888888741095749e-03
C3 = 2.48015872894767294178e-05
C4 = -2.75573143513906633035e-07
C5 = 2.08757232129817482790e-09
C6 = -1.13596475577881948265e-11
S1 = -1.66666666666666324348e-01
S2 = 8.33333333332248946124e-03
S3 = -1.98412698298579493134e-04
S4 = 2.75573137070700676789e-06
S5 = -2.50507602534068634195e-08
S6 = 1.58969099521155010221e-10


def _exp2(v):
    """Biased binary exponent field of v (0 for zero), as e_rem_pio2.c reads it from the high word; a bit read,
    no rounding and no library call."""
    return (struct.unpack("<q", struct.pack("<d", v))[0] >> 52) & 0x7FF


def _rem_pio2(x):
    """x = n*pi/2 + (y0 + y1), |y0 + y1| <= ~pi/4; returns (n, y0, y1). Medium path of e_rem_pio2.c."""
    fn = x * INVPIO2 + TOINT
    fn = fn - TOINT
    n = int(fn)
    r = x - fn * PIO2_1
    w = fn * PIO2_1T  # first round, good to 85 bits
    y0 = r - w
    j = _exp2(x)
    if j - _exp2(y0) > 16:  # cancellation: second round, good to 118 bits
        t = r
        w = fn * PIO2_2
        r = t - w
        w = fn * PIO2_2T - ((t - r) - w)
        y0 = r - w
        if j - _exp2(y0) > 49:  # third round, 151 bits
            t = r
            w = fn * PIO2_3
            r = t - w
            w = fn * PIO2_3T - ((t - r) - w)
            y0 = r - w
    y1 = (r - y0) - w
    return n, y0, y1


def _k_cos(x, y):
    z = x * x
    w = z * z
    r = z * (C1 + z * (C2 + z * C3)) + w * w * (C4 + z * (C5 + z * C6))
    hz = 0.5 * z
    w = 1.0 - hz
    return w + (((1.0 - w) - hz) + (z * r - x * y))


def _k_sin(x, y):
    z = x * x
    w = z * z
    r = S2 + z * (S3 + z * S4) + z * w * (S5 + z * S6)
    v = z * x
    return x - ((z * (0.5 * y - v * r) - y) - v * S1)


def _det_cos(x):
    if not (abs(x) < MEDIUM_LIMIT):  # NaN, +-Inf or outside the specified domain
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


def _det_sin(x):
    if not (abs(x) < MEDIUM_LIMIT):
        return math.nan
    n, y0, y1 = _rem_pio2(x)
    q = n & 3
    if q == 0:
        return _k_sin(y0, y1)
    if q == 1:
        return _k_cos(y0, y1)
    if q == 2:
        return -_k_sin(y0, y1)
    return -_k_cos(y0, y1)


def _det_phase(week, offset, synodic):
    if synodic <= 1:
        return 0.0
    return 0.5 * (1.0 - _det_cos(2.0 * math.pi * float(week - offset) / float(synodic)))


def _det_latitude_multiplier(latitude_rad):
    s = _det_sin(abs(latitude_rad))
    return 1.0 + 0.4 * s * s


det_cos_py, det_sin_py, det_phase_py = _det_cos, _det_sin, _det_phase


@njit(fastmath=False, nogil=True, cache=False)
def platform_phase_nb(week, offset, synodic):
    """The product formula (game/economy/market.py compute_phase_penalty) with the platform cos."""
    if synodic <= 1:
        return 0.0
    return 0.5 * (1.0 - np.cos(2.0 * np.pi * float(week - offset) / float(synodic)))

def _build(fastmath: bool):
    """Compile the candidate-B kernels with the given fastmath flag (False = the candidate; True = negative control)."""
    jit = njit(fastmath=fastmath, nogil=True, cache=False)

    @jit
    def exp2(v):
        return (np.float64(v).view(np.int64) >> 52) & 0x7FF  # LLVM bitcast, no call

    @jit
    def rem_pio2(x):
        fn = x * INVPIO2 + TOINT
        fn = fn - TOINT
        n = int(fn)
        r = x - fn * PIO2_1
        w = fn * PIO2_1T
        y0 = r - w
        j = exp2(x)
        if j - exp2(y0) > 16:
            t = r
            w = fn * PIO2_2
            r = t - w
            w = fn * PIO2_2T - ((t - r) - w)
            y0 = r - w
            if j - exp2(y0) > 49:
                t = r
                w = fn * PIO2_3
                r = t - w
                w = fn * PIO2_3T - ((t - r) - w)
                y0 = r - w
        y1 = (r - y0) - w
        return n, y0, y1

    kc = jit(_k_cos)
    ks = jit(_k_sin)

    @jit
    def dcos(x):
        if not (abs(x) < MEDIUM_LIMIT):
            return math.nan
        n, y0, y1 = rem_pio2(x)
        q = n & 3
        if q == 0:
            return kc(y0, y1)
        if q == 1:
            return -ks(y0, y1)
        if q == 2:
            return -kc(y0, y1)
        return ks(y0, y1)

    @jit
    def dsin(x):
        if not (abs(x) < MEDIUM_LIMIT):
            return math.nan
        n, y0, y1 = rem_pio2(x)
        q = n & 3
        if q == 0:
            return ks(y0, y1)
        if q == 1:
            return kc(y0, y1)
        if q == 2:
            return -ks(y0, y1)
        return -kc(y0, y1)

    @jit
    def cos_array(xs):
        out = np.empty(xs.shape[0])
        for i in range(xs.shape[0]):
            out[i] = dcos(xs[i])
        return out

    return dcos, dsin, cos_array


det_cos_nb, det_sin_nb, det_cos_array_nb = _build(False)
det_cos_fastmath_nb, _unused_sin_fm, det_cos_fastmath_array_nb = _build(True)


@njit(fastmath=False, nogil=True, parallel=True, cache=False)
def det_cos_parallel_nb(xs):
    out = np.empty(xs.shape[0])
    for i in prange(xs.shape[0]):
        out[i] = det_cos_nb(xs[i])
    return out


@njit(fastmath=False, nogil=True, cache=False)
def det_phase_nb(week, offset, synodic):
    if synodic <= 1:
        return 0.0
    return 0.5 * (1.0 - det_cos_nb(2.0 * np.pi * float(week - offset) / float(synodic)))


@njit(fastmath=False, nogil=True, cache=False)
def det_sin_array_nb(xs):
    out = np.empty(xs.shape[0])
    for i in range(xs.shape[0]):
        out[i] = det_sin_nb(xs[i])
    return out


@njit(fastmath=False, nogil=True, cache=False)
def platform_cos_array_nb(xs):
    out = np.empty(xs.shape[0])
    for i in range(xs.shape[0]):
        out[i] = np.cos(xs[i])
    return out


# --- candidate D: exact-angle phase table ---------------------------------------------------------------------
PI_120 = Decimal("3.14159265358979323846264338327950288419716939937510582097494459230781640628620899862803482534211706798214808651")


def _dcos(d: Decimal, prec: int) -> Decimal:
    getcontext().prec = prec
    tp = 2 * PI_120
    d = d - tp * (d / tp).to_integral_value(rounding="ROUND_FLOOR")
    term, total, k = Decimal(1), Decimal(1), 0
    while True:
        k += 2
        term = -term * d * d / (k * (k - 1))
        total += term
        if abs(term) < Decimal(10) ** (-(prec - 3)):
            return total


def exact_phase(k: int, synodic: int) -> float:
    """Correctly rounded 0.5 * (1 - cos(2*pi*k/synodic)) for the exact rational angle."""
    getcontext().prec = 80
    ang = 2 * PI_120 * Decimal(k) / Decimal(synodic)
    a = (1 - _dcos(ang, 80)) / 2
    b = (1 - _dcos(2 * PI_120 * Decimal(k) / Decimal(synodic), 100)) / 2
    fa, fb = float(a), float(b)
    assert fa == fb, (k, synodic)
    return fa


def exact_phase_decimal(k: int, synodic: int) -> Decimal:
    """0.5 * (1 - cos(2*pi*k/synodic)) for the exact rational angle, 60 significant digits."""
    getcontext().prec = 100
    v = (1 - _dcos(2 * PI_120 * Decimal(k) / Decimal(synodic), 100)) / 2
    getcontext().prec = 60
    return +v


def build_phase_table(synodics: list[int]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(syn_values, start index per synodic, flat table). table[start[i] + k] = phase(k, syn_values[i])."""
    syns = np.array(sorted(set(int(s) for s in synodics if s > 1)), dtype=np.int64)
    starts = np.zeros(syns.shape[0], dtype=np.int64)
    flat = []
    for i, s in enumerate(syns.tolist()):
        starts[i] = len(flat)
        flat += [exact_phase(k, s) for k in range(s)]
    return syns, starts, np.array(flat, dtype=np.float64)


@njit(fastmath=False, nogil=True, cache=False)
def table_phase_nb(week, offset, synodic, syns, starts, flat):
    if synodic <= 1:
        return 0.0
    for i in range(syns.shape[0]):
        if syns[i] == synodic:
            k = (week - offset) % synodic  # Python/Numba modulo: result in [0, synodic) for negative week - offset
            return flat[starts[i] + k]
    return math.nan  # a synodic period that is not in the table: the caller must refuse, not fall back


# --- candidate E: integer CORDIC phase ------------------------------------------------------------------------
CORDIC_N = 40
_Q = 62  # angle scale: 2^62 = one full turn
_F = 1 << 40  # value scale for x, y


def _datan(x: Decimal) -> Decimal:
    """atan(x) for 0 < x <= 1/2 by the alternating series (offline, exact decimal arithmetic)."""
    term, total, n = x, x, 1
    while True:
        term = -term * x * x
        n += 2
        if abs(term / n) < Decimal(10) ** -70:
            return total
        total += term / n


def _cordic_tables():
    """Generated with Decimal only (no platform math), so the int64 tables are the same on every machine."""
    getcontext().prec = 80
    turn = 2 * PI_120
    atans = []
    for i in range(CORDIC_N):
        a = PI_120 / 4 if i == 0 else _datan(Decimal(1) / (Decimal(2) ** i))
        atans.append(int((a / turn * (Decimal(2) ** _Q)).to_integral_value()))
    k = Decimal(1)
    for i in range(CORDIC_N):
        k /= (1 + Decimal(2) ** (-2 * i)).sqrt()
    return np.array(atans, dtype=np.int64), int((k * _F).to_integral_value())


CORDIC_ATAN, CORDIC_K = _cordic_tables()


@njit(fastmath=False, nogil=True, cache=False)
def cordic_cos_turns_nb(k, synodic, atans, gain):
    """cos(2*pi*k/synodic) with the angle as an exact integer fraction of a turn; int64 only, result / 2^40."""
    kk = k % synodic
    # reduce to [0, 1/8] turn using symmetry, exactly in integers (angle a = kk/synodic turn, scaled by 8*synodic)
    num = 8 * kk  # angle in units of 1/(8*synodic) turn, 0 <= num < 8*synodic
    octant = num // synodic
    rem = num - octant * synodic  # angle within the octant, in units of 1/(8*synodic) turn
    if octant % 2 == 1:
        rem = synodic - rem
    # z = rem * 2^59 // synodic (angle in turns, Q62; 1/8 turn = 2^59) without int64 overflow, in two exact steps
    hi = rem << 30
    q1 = hi // synodic
    r1 = hi - q1 * synodic
    z = (q1 << 29) + ((r1 << 29) // synodic)
    x = gain
    y = 0
    for i in range(atans.shape[0]):
        if z >= 0:
            x, y, z = x - (y >> i), y + (x >> i), z - atans[i]
        else:
            x, y, z = x + (y >> i), y - (x >> i), z + atans[i]
    c, s = x, y  # cos, sin of the octant angle, Q40
    o = octant
    if o == 0:
        r = c
    elif o == 1:
        r = s
    elif o == 2:
        r = -s
    elif o == 3:
        r = -c
    elif o == 4:
        r = -c
    elif o == 5:
        r = -s
    elif o == 6:
        r = s
    else:
        r = c
    return r


@njit(fastmath=False, nogil=True, cache=False)
def cordic_phase_nb(week, offset, synodic, atans, gain):
    if synodic <= 1:
        return 0.0
    c = cordic_cos_turns_nb(week - offset, synodic, atans, gain)
    return float((1 << 40) - c) / float(1 << 41)


# --- loops used by the timing comparison (offset 0) --------------------------------------------------------
@njit(fastmath=False, nogil=True, cache=False)
def phase_loop_platform_nb(weeks, syns):
    acc = 0.0
    for i in range(weeks.shape[0]):
        acc += platform_phase_nb(weeks[i], 0, syns[i])
    return acc


@njit(fastmath=False, nogil=True, cache=False)
def phase_loop_det_nb(weeks, syns):
    acc = 0.0
    for i in range(weeks.shape[0]):
        acc += det_phase_nb(weeks[i], 0, syns[i])
    return acc


@njit(fastmath=False, nogil=True, cache=False)
def phase_loop_table_nb(weeks, syns, tsyn, tstart, tflat):
    acc = 0.0
    for i in range(weeks.shape[0]):
        acc += table_phase_nb(weeks[i], 0, syns[i], tsyn, tstart, tflat)
    return acc


@njit(fastmath=False, nogil=True, cache=False)
def phase_loop_cordic_nb(weeks, syns, atans, gain):
    acc = 0.0
    for i in range(weeks.shape[0]):
        acc += cordic_phase_nb(weeks[i], 0, syns[i], atans, gain)
    return acc
