import random

import numpy as np
import pytest

from fourier.dft import dft, idft
from fourier.fft import bit_reverse, fft, fft_recursive, ifft


def random_signal(n: int, seed: int) -> list[complex]:
    rng = random.Random(seed)
    return [complex(rng.uniform(-1, 1), rng.uniform(-1, 1)) for _ in range(n)]


def assert_close(actual, expected, tol=1e-9):
    np.testing.assert_allclose(np.asarray(actual), np.asarray(expected), rtol=0, atol=tol)


@pytest.mark.parametrize("n", [1, 2, 4, 8, 16, 64, 256, 1024, 4096])
@pytest.mark.parametrize("transform", [fft, fft_recursive], ids=["iterative", "recursive"])
def test_matches_numpy(transform, n):
    x = random_signal(n, seed=n)
    assert_close(transform(x), np.fft.fft(x), tol=1e-9 * max(1, np.log2(n)))


@pytest.mark.parametrize("n", [1, 3, 7, 16, 30])
def test_naive_dft_matches_numpy(n):
    x = random_signal(n, seed=100 + n)
    assert_close(dft(x), np.fft.fft(x))
    assert_close(idft(np.fft.fft(x)), x)


@pytest.mark.parametrize("n", [2, 32, 2048])
def test_round_trip(n):
    x = random_signal(n, seed=7)
    assert_close(ifft(fft(x)), x)


def test_parseval_energy_is_preserved():
    x = random_signal(512, seed=3)
    X = fft(x)
    time_energy = sum(abs(v) ** 2 for v in x)
    freq_energy = sum(abs(v) ** 2 for v in X) / len(x)
    assert freq_energy == pytest.approx(time_energy, rel=1e-12)


def test_pure_tone_lands_in_one_bin():
    n, k = 64, 5
    x = [np.exp(2j * np.pi * k * t / n) for t in range(n)]
    X = fft(x)
    assert abs(X[k]) == pytest.approx(n)
    assert max(abs(v) for i, v in enumerate(X) if i != k) < 1e-9


def test_real_input_has_conjugate_symmetric_spectrum():
    rng = random.Random(1)
    x = [rng.uniform(-1, 1) for _ in range(128)]
    X = fft(x)
    for k in range(1, 128):
        assert X[128 - k] == pytest.approx(X[k].conjugate(), abs=1e-9)


def test_bit_reverse():
    assert [bit_reverse(i, 3) for i in range(8)] == [0, 4, 2, 6, 1, 5, 3, 7]


@pytest.mark.parametrize("n", [0, 3, 6, 100])
def test_rejects_non_power_of_two(n):
    with pytest.raises(ValueError):
        fft([0j] * n)
