"""Verilog FFT vs the bit-exact Python model. Skipped when Icarus Verilog / Yosys are missing."""

import cmath
import random
import shutil

import pytest

from fourier import fixed_point as fx
from fourier import hardware

needs_iverilog = pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog not installed")
needs_yosys = pytest.mark.skipif(shutil.which("yosys") is None, reason="yosys not installed")


def random_frame(n: int, seed: int) -> list[fx.Fixed]:
    rng = random.Random(seed)
    return fx.to_fixed(cmath.rect(rng.random(), rng.uniform(-cmath.pi, cmath.pi)) for _ in range(n))


pipelines = pytest.mark.parametrize("pipeline", [False, True], ids=["base", "pipelined"])


@needs_iverilog
@pipelines
@pytest.mark.parametrize("log_n", [2, 3, 5, 8, 10])
def test_verilog_is_bit_exact_with_python_model(log_n, pipeline):
    frame = random_frame(1 << log_n, seed=log_n)
    result = hardware.simulate([frame], log_n, pipeline=pipeline)
    assert result.frames[0] == fx.fft_fixed(frame)


@needs_iverilog
@pipelines
def test_back_to_back_frames_do_not_leak_state(pipeline):
    log_n = 6
    frames = [random_frame(64, seed=s) for s in range(3)]
    frames.append([(32767, 0)] * 64)  # full-scale DC: exercises saturation
    result = hardware.simulate(frames, log_n, pipeline=pipeline)
    assert result.frames == [fx.fft_fixed(f) for f in frames]


@needs_iverilog
@pipelines
@pytest.mark.parametrize("log_n", [4, 9])
def test_cycle_count_matches_closed_form(log_n, pipeline):
    result = hardware.simulate([random_frame(1 << log_n, seed=0)], log_n, pipeline=pipeline)
    assert result.cycles_per_frame == hardware.expected_cycles(log_n, pipeline)


def test_pipelined_core_costs_one_extra_clock_per_butterfly():
    base, piped = hardware.expected_cycles(10), hardware.expected_cycles(10, pipeline=True)
    assert piped.compute - base.compute == 512 * 10


@needs_iverilog
def test_impulse_gives_flat_spectrum_in_hardware():
    frame = [(16384, 0)] + [(0, 0)] * 15
    assert hardware.simulate([frame], 4).frames[0] == [(1024, 0)] * 16


@needs_yosys
@pytest.mark.skipif(shutil.which("nextpnr-ecp5") is None, reason="nextpnr-ecp5 not installed")
def test_place_and_route_reports_a_clock_and_fits_the_chip():
    timing = hardware.place_and_route(4)
    assert 5 < timing.fmax_mhz < 500
    used, available = timing.utilisation["MULT18X18D"]
    assert used == 4 and available > used


@needs_yosys
@pipelines
def test_synthesis_uses_block_ram_and_dsp(pipeline):
    res = hardware.synthesize(6, family="ecp5", pipeline=pipeline).summary()
    assert res["block RAM"] >= 1
    assert res["DSP multipliers"] == 4  # one per real multiply in the complex product
    # The sample memory must not be built from flip-flops (64 x 32 bits would be 2048).
    # The pipelined core adds 4 x 32 product registers.
    assert res["flip-flops"] < 300
