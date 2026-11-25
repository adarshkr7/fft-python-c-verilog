import random

import numpy as np
import pytest

from fourier import c_fft
from fourier.fft import fft as py_fft


def random_signal(n: int, seed: int) -> list[complex]:
    rng = random.Random(seed)
    return [complex(rng.uniform(-1, 1), rng.uniform(-1, 1)) for _ in range(n)]


@pytest.fixture(scope="module", autouse=True)
def compiled():
    try:
        c_fft.build()
    except c_fft.CBackendError as err:
        pytest.skip(str(err))


@pytest.mark.parametrize("n", [1, 2, 8, 64, 1024, 8192])
def test_matches_numpy(n):
    x = random_signal(n, seed=n)
    np.testing.assert_allclose(c_fft.fft(x), np.fft.fft(x), rtol=0, atol=1e-9 * max(1, np.log2(n)))


@pytest.mark.parametrize("n", [16, 512])
def test_agrees_with_python_version(n):
    x = random_signal(n, seed=42)
    np.testing.assert_allclose(c_fft.fft(x), py_fft(x), rtol=0, atol=1e-12)


def test_round_trip():
    x = random_signal(256, seed=5)
    np.testing.assert_allclose(c_fft.ifft(c_fft.fft(x)), x, rtol=0, atol=1e-12)


def test_rejects_non_power_of_two():
    with pytest.raises(ValueError):
        c_fft.fft([0j] * 12)


def test_bench_returns_positive_time():
    assert c_fft.bench(random_signal(64, seed=1), reps=10) > 0
