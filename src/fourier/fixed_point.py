"""Bit-exact model of the fixed-point FFT implemented in hdl/.

This module is the specification of the hardware: hdl/butterfly.v and
hdl/fft_core.v must produce exactly the integers computed here.

Number format
    Samples and twiddles are signed 16-bit Q1.15 integers (value = int / 2**15,
    range [-1, 1)). A complex sample is a (re, im) pair of such integers.

Scaling
    Every butterfly halves its outputs:
        x = (a + b*w) / 2,   y = (a - b*w) / 2
    so the transform computes FFT(x) / N and can never grow. If every input has
    complex magnitude <= 1, every intermediate does too (|a| + |b*w| <= 2 before
    the halving); saturation only catches the last-bit rounding overshoot.

Rounding (same as the Verilog)
    b*w product: exact 32-bit products, summed, then +2**14 and arithmetic >> 15
    halving:     +1 and arithmetic >> 1
    both are round-half-up; results are saturated to 16 bits.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

from .fft import _require_power_of_two, bit_reverse, fft

WIDTH = 16
FRAC_BITS = WIDTH - 1
ONE = 1 << FRAC_BITS  # 32768, i.e. 1.0 (not itself representable)
MAX_INT = ONE - 1
MIN_INT = -ONE

Fixed = tuple[int, int]


def saturate(v: int) -> int:
    return MAX_INT if v > MAX_INT else MIN_INT if v < MIN_INT else v


def quantize(v: float) -> int:
    """Float in [-1, 1] -> nearest Q1.15 integer (round half up, saturating at +1)."""
    return saturate(math.floor(v * ONE + 0.5))


def to_fixed(signal: Iterable[complex]) -> list[Fixed]:
    out = []
    for z in signal:
        z = complex(z)
        if abs(z) > 1.0 + 1e-12:
            raise ValueError(f"sample {z} has magnitude > 1; scale the input first")
        out.append((quantize(z.real), quantize(z.imag)))
    return out


def from_fixed(values: Iterable[Fixed]) -> list[complex]:
    return [complex(re, im) / ONE for re, im in values]


def twiddle_table(n: int) -> list[Fixed]:
    """W_n^k = exp(-2*pi*i*k/n) for k in [0, n/2), in Q1.15. Loaded into the hardware ROM."""
    _require_power_of_two(n)
    return [
        (quantize(math.cos(2 * math.pi * k / n)), quantize(-math.sin(2 * math.pi * k / n)))
        for k in range(n // 2)
    ]


def butterfly(a: Fixed, b: Fixed, w: Fixed) -> tuple[Fixed, Fixed]:
    """One radix-2 butterfly: returns ((a + b*w)/2, (a - b*w)/2)."""
    ar, ai = a
    br, bi = b
    wr, wi = w
    rounding = 1 << (FRAC_BITS - 1)
    tr = (br * wr - bi * wi + rounding) >> FRAC_BITS
    ti = (br * wi + bi * wr + rounding) >> FRAC_BITS
    x = (saturate((ar + tr + 1) >> 1), saturate((ai + ti + 1) >> 1))
    y = (saturate((ar - tr + 1) >> 1), saturate((ai - ti + 1) >> 1))
    return x, y


def butterfly_schedule(n: int):
    """Yield (stage, top, bottom, twiddle_index) in the order the hardware runs them."""
    log_n = n.bit_length() - 1
    for stage in range(log_n):
        half = 1 << stage
        mask = half - 1
        for b in range(n // 2):
            k = b & mask
            top = ((b & ~mask) << 1) | k
            yield stage, top, top | half, k << (log_n - 1 - stage)


def fft_fixed(x: Sequence[Fixed]) -> list[Fixed]:
    """Fixed-point radix-2 FFT. Returns round(FFT(x) / N) in Q1.15, bit-exact with the hardware."""
    n = len(x)
    _require_power_of_two(n)
    bits = n.bit_length() - 1
    a: list[Fixed] = [(0, 0)] * n
    for i, v in enumerate(x):
        a[bit_reverse(i, bits)] = (int(v[0]), int(v[1]))
    w = twiddle_table(n)
    for _, top, bot, k in butterfly_schedule(n):
        a[top], a[bot] = butterfly(a[top], a[bot], w[k])
    return a


def snr_db(signal: Sequence[complex]) -> float:
    """Signal-to-noise ratio of the fixed-point FFT against the float FFT of the same quantized input."""
    fixed_in = to_fixed(signal)
    n = len(fixed_in)
    reference = [v / n for v in fft(from_fixed(fixed_in))]
    got = from_fixed(fft_fixed(fixed_in))
    signal_power = sum(abs(r) ** 2 for r in reference)
    noise_power = sum(abs(r - g) ** 2 for r, g in zip(reference, got))
    if noise_power == 0:
        return math.inf
    return 10 * math.log10(signal_power / noise_power)


# --- hex files shared with the Verilog testbench ($readmemh format) ---


def pack(v: Fixed) -> int:
    """(re, im) -> 32-bit word {re[15:0], im[15:0]}, as stored in the hardware memory."""
    re, im = v
    return ((re & 0xFFFF) << 16) | (im & 0xFFFF)


def unpack(word: int) -> Fixed:
    def signed16(u: int) -> int:
        return u - 0x10000 if u & 0x8000 else u

    return signed16((word >> 16) & 0xFFFF), signed16(word & 0xFFFF)


def write_hex(path, values: Iterable[Fixed]) -> None:
    with open(path, "w", encoding="ascii") as f:
        for v in values:
            f.write(f"{pack(v):08x}\n")


def read_hex(path) -> list[Fixed]:
    with open(path, encoding="ascii") as f:
        return [unpack(int(line, 16)) for line in f if line.strip() and not line.startswith("//")]
