"""ctypes binding to the C FFT in csrc/fft.c.

The shared library is compiled with GCC on first use (or by ``python -m fourier.c_fft``)
and placed next to this file. Set the CC environment variable to use another compiler.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Sequence

_HERE = Path(__file__).resolve().parent
SOURCE = _HERE.parents[1] / "csrc" / "fft.c"
LIBRARY = _HERE / ("libfft.dll" if sys.platform == "win32" else "libfft.so")
CFLAGS = ["-O2", "-shared", "-fPIC", "-std=c11"]

_DoubleArray = ctypes.POINTER(ctypes.c_double)
_lib: ctypes.CDLL | None = None


class CBackendError(RuntimeError):
    pass


def build(force: bool = False) -> Path:
    """Compile csrc/fft.c into a shared library if it is missing or out of date."""
    if not force and LIBRARY.exists() and LIBRARY.stat().st_mtime >= SOURCE.stat().st_mtime:
        return LIBRARY
    cc = os.environ.get("CC") or shutil.which("gcc") or shutil.which("cc")
    if cc is None:
        raise CBackendError("no C compiler found; install gcc or set CC")
    cmd = [cc, *CFLAGS, str(SOURCE), "-o", str(LIBRARY), "-lm"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise CBackendError(f"compiling {SOURCE.name} failed:\n{result.stderr}")
    return LIBRARY


def _load() -> ctypes.CDLL:
    global _lib
    if _lib is None:
        lib = ctypes.CDLL(str(build()))
        lib.fft_radix2.argtypes = [_DoubleArray, _DoubleArray, ctypes.c_int, ctypes.c_int]
        lib.fft_radix2.restype = ctypes.c_int
        lib.fft_bench.argtypes = [_DoubleArray, _DoubleArray, ctypes.c_int, ctypes.c_int]
        lib.fft_bench.restype = ctypes.c_double
        _lib = lib
    return _lib


def _split(x: Sequence[complex]):
    n = len(x)
    re = (ctypes.c_double * n)(*(complex(v).real for v in x))
    im = (ctypes.c_double * n)(*(complex(v).imag for v in x))
    return n, re, im


def _transform(x: Sequence[complex], inverse: bool) -> list[complex]:
    n, re, im = _split(x)
    status = _load().fft_radix2(re, im, n, int(inverse))
    if status == -1:
        raise ValueError(f"radix-2 FFT needs a power-of-two length, got {n}")
    if status != 0:
        raise CBackendError(f"fft_radix2 failed with status {status}")
    return [complex(r, i) for r, i in zip(re, im)]


def fft(x: Sequence[complex]) -> list[complex]:
    return _transform(x, inverse=False)


def ifft(X: Sequence[complex]) -> list[complex]:
    return _transform(X, inverse=True)


def bench(x: Sequence[complex], reps: int) -> float:
    """Seconds per forward FFT, timed inside C (no Python or ctypes overhead)."""
    n, re, im = _split(x)
    seconds = _load().fft_bench(re, im, n, reps)
    if seconds < 0:
        raise ValueError(f"fft_bench rejected n={n}, reps={reps}")
    return seconds


if __name__ == "__main__":
    print(f"built {build(force=True)}")
