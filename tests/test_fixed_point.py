import cmath
import random

import numpy as np
import pytest

from fourier import fixed_point as fx


def random_signal(n: int, seed: int, magnitude: float = 1.0) -> list[complex]:
    """Random complex samples with |z| <= magnitude (the hardware's input contract)."""
    rng = random.Random(seed)
    return [cmath.rect(magnitude * rng.random(), rng.uniform(-np.pi, np.pi)) for _ in range(n)]


def test_quantize_rounds_and_saturates():
    assert fx.quantize(0.0) == 0
    assert fx.quantize(0.5) == 16384
    assert fx.quantize(-1.0) == -32768
    assert fx.quantize(1.0) == 32767  # +1.0 is not representable
    assert fx.quantize(1 / 65536) == 1  # exactly half an LSB rounds up


def test_twiddles_are_unit_circle_points():
    for wr, wi in fx.twiddle_table(64):
        assert abs(complex(wr, wi) / fx.ONE) == pytest.approx(1.0, abs=1e-4)
    assert fx.twiddle_table(8)[0] == (32767, 0)
    assert fx.twiddle_table(8)[2] == (0, -32768)  # W_8^2 = -i


def test_butterfly_with_unit_twiddle_is_sum_and_difference_halved():
    a, b, one = (1000, -200), (600, 50), (32767, 0)
    x, y = fx.butterfly(a, b, one)
    assert x == (800, -75)
    assert y == (200, -125)


def test_butterfly_saturates_instead_of_wrapping():
    full = (32767, 0)
    x, _ = fx.butterfly(full, full, (32767, 0))
    assert x == (32767, 0)


def test_schedule_covers_each_pair_once_per_stage():
    n = 16
    seen = {}
    for stage, top, bot, k in fx.butterfly_schedule(n):
        assert bot - top == 1 << stage
        assert 0 <= k < n // 2
        seen.setdefault(stage, set()).update((top, bot))
    assert all(s == set(range(n)) for s in seen.values())


@pytest.mark.parametrize("n", [2, 8, 64, 1024])
def test_tracks_float_fft_within_rounding_error(n):
    signal = random_signal(n, seed=n)
    got = np.array(fx.from_fixed(fx.fft_fixed(fx.to_fixed(signal))))
    expected = np.fft.fft(np.array(fx.from_fixed(fx.to_fixed(signal)))) / n
    # Each of log2(n) stages adds at most ~1 LSB of rounding error per component.
    max_error_lsb = np.max(np.abs(got - expected)) * fx.ONE
    assert max_error_lsb <= 2 * np.log2(n) + 1


def test_snr_is_high_for_full_scale_signal():
    assert fx.snr_db(random_signal(1024, seed=1)) > 50


def test_impulse_gives_flat_spectrum():
    n = 32
    x = [(16384, 0)] + [(0, 0)] * (n - 1)  # 0.5 at t = 0
    out = fx.fft_fixed(x)
    assert all(v == (16384 // n, 0) for v in out)


def test_hex_round_trip(tmp_path):
    values = [(0, 0), (-1, 1), (32767, -32768), (-12345, 6789)]
    path = tmp_path / "v.hex"
    fx.write_hex(path, values)
    assert fx.read_hex(path) == values


def test_rejects_input_with_magnitude_above_one():
    with pytest.raises(ValueError):
        fx.to_fixed([1 + 1j])
