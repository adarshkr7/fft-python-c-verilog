"""Radix-2 Cooley-Tukey FFT in pure Python.

Two versions of the same algorithm:

* ``fft_recursive`` - the textbook divide and conquer: split into even and odd
  samples, transform each half, combine with one butterfly per output pair.
* ``fft`` - the iterative, in-place form that real implementations use (and the
  one mirrored line for line by the C and Verilog versions in this project):
  bit-reverse the input order, then run log2(n) stages of butterflies.

Both are O(n log n) and need n to be a power of two.
"""

from __future__ import annotations

import cmath
import math
from typing import Sequence


def is_power_of_two(n: int) -> bool:
    return n > 0 and n & (n - 1) == 0


def _require_power_of_two(n: int) -> None:
    if not is_power_of_two(n):
        raise ValueError(f"radix-2 FFT needs a power-of-two length, got {n}")


def fft_recursive(x: Sequence[complex]) -> list[complex]:
    n = len(x)
    _require_power_of_two(n)
    if n == 1:
        return [complex(x[0])]
    even = fft_recursive(x[0::2])
    odd = fft_recursive(x[1::2])
    half = n // 2
    out = [0j] * n
    for k in range(half):
        t = cmath.exp(-2j * math.pi * k / n) * odd[k]
        out[k] = even[k] + t
        out[k + half] = even[k] - t
    return out


def bit_reverse(i: int, bits: int) -> int:
    """Reverse the lowest ``bits`` bits of ``i`` (e.g. 0b001 -> 0b100 for bits=3)."""
    r = 0
    for _ in range(bits):
        r = (r << 1) | (i & 1)
        i >>= 1
    return r


def bit_reverse_permute(a: list) -> None:
    """Reorder ``a`` in place so a[i] and a[bit_reverse(i)] swap."""
    n = len(a)
    bits = n.bit_length() - 1
    for i in range(n):
        j = bit_reverse(i, bits)
        if i < j:
            a[i], a[j] = a[j], a[i]


def twiddles(n: int, inverse: bool = False) -> list[complex]:
    """W_n^k = exp(-+2*pi*i*k/n) for k in [0, n/2).

    One table for the whole transform: the stage with butterfly span ``length``
    uses every (n // length)-th entry. Each entry is computed directly rather than
    by repeated multiplication, so rounding error does not accumulate.
    """
    sign = 1.0 if inverse else -1.0
    return [cmath.exp(sign * 2j * math.pi * k / n) for k in range(n // 2)]


def _fft_in_place(a: list[complex], inverse: bool) -> None:
    n = len(a)
    _require_power_of_two(n)
    bit_reverse_permute(a)
    w = twiddles(n, inverse)
    length = 2
    while length <= n:
        half = length // 2
        stride = n // length
        for start in range(0, n, length):
            for k in range(half):
                top = start + k
                bot = top + half
                t = a[bot] * w[k * stride]
                a[bot] = a[top] - t
                a[top] = a[top] + t
        length *= 2


def fft(x: Sequence[complex]) -> list[complex]:
    a = [complex(v) for v in x]
    _fft_in_place(a, inverse=False)
    return a


def ifft(X: Sequence[complex]) -> list[complex]:
    a = [complex(v) for v in X]
    _fft_in_place(a, inverse=True)
    n = len(a)
    return [v / n for v in a]
