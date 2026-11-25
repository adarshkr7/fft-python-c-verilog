"""The discrete Fourier transform, straight from its definition.

    X[k] = sum_{j=0}^{n-1} x[j] * exp(-2*pi*i * j*k / n)

O(n^2). Kept as the ground truth that every fast algorithm is tested against.
"""

from __future__ import annotations

import cmath
import math
from typing import Sequence


def dft(x: Sequence[complex]) -> list[complex]:
    n = len(x)
    # Precompute the n roots of unity once; the exponent j*k is reduced mod n so
    # the angle stays small and accurate even when j*k is large.
    roots = [cmath.exp(-2j * math.pi * m / n) for m in range(n)]
    return [sum(x[j] * roots[(j * k) % n] for j in range(n)) for k in range(n)]


def idft(X: Sequence[complex]) -> list[complex]:
    n = len(X)
    roots = [cmath.exp(2j * math.pi * m / n) for m in range(n)]
    return [sum(X[k] * roots[(j * k) % n] for k in range(n)) / n for j in range(n)]
