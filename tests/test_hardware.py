"""Verilog FFT vs the bit-exact Python model. Skipped when Icarus Verilog / Yosys are missing."""

import cmath
import random
import shutil

import pytest

from fourier import fixed_point as fx
from fourier import hardware

needs_iverilog = pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog not installed")
needs_yosys = pytest.mark.skipif(shutil.which("yosys") is None, reason="yosys not installed")
needs_nextpnr = pytest.mark.skipif(shutil.which("nextpnr-ecp5") is None, reason="nextpnr-ecp5 not installed")


def random_frame(n: int, seed: int) -> list[fx.Fixed]:
    rng = random.Random(seed)
    return fx.to_fixed(cmath.rect(rng.random(), rng.uniform(-cmath.pi, cmath.pi)) for _ in range(n))


variants = pytest.mark.parametrize("variant", hardware.VARIANTS)
banked = pytest.mark.parametrize("variant", list(hardware.BANKED_LOGP))


def smallest_log_n(variant: str) -> int:
    """fft_core needs N >= 4; fft_core_banked with P units needs N >= 4P."""
    return 2 + hardware.BANKED_LOGP.get(variant, 0)


@needs_iverilog
@variants
@pytest.mark.parametrize("extra", [0, 1, 2, 3, 6, 8])
def test_verilog_is_bit_exact_with_python_model(extra, variant):
    log_n = min(smallest_log_n(variant) + extra, 10)
    frame = random_frame(1 << log_n, seed=log_n)
    result = hardware.simulate([frame], log_n, variant)
    assert result.frames[0] == fx.fft_fixed(frame)


@needs_iverilog
@variants
@pytest.mark.parametrize("extra", [0, 4])
def test_back_to_back_frames_do_not_leak_state(extra, variant):
    log_n = smallest_log_n(variant) + extra
    n = 1 << log_n
    frames = [random_frame(n, seed=s) for s in range(3)]
    frames.append([(32767, 0)] * n)  # full-scale DC: exercises saturation
    result = hardware.simulate(frames, log_n, variant)
    assert result.frames == [fx.fft_fixed(f) for f in frames]


@needs_iverilog
@variants
@pytest.mark.parametrize("extra", [1, 2, 7])
def test_cycle_count_matches_closed_form(extra, variant):
    log_n = smallest_log_n(variant) + extra
    result = hardware.simulate([random_frame(1 << log_n, seed=0)], log_n, variant)
    assert result.cycles_per_frame == hardware.expected_cycles(log_n, variant)


def test_cycles_per_butterfly():
    log_n = 10
    butterflies = 512 * log_n
    assert hardware.expected_cycles(log_n, "base").compute == 2 * butterflies
    assert hardware.expected_cycles(log_n, "pipelined").compute == 3 * butterflies
    # No drain is needed at this size; the +1 is the idle clock before the unload.
    assert hardware.expected_cycles(log_n, "banked").compute == butterflies + 1
    assert hardware.expected_cycles(log_n, "banked-2x").compute == butterflies // 2 + 1
    assert hardware.expected_cycles(log_n, "banked-4x").compute == butterflies // 4 + 1


@pytest.mark.parametrize("log_p", [0, 1, 2])
def test_banked_core_only_drains_for_small_ffts(log_p):
    drains = [hardware.banked_drain(log_n, log_p) for log_n in range(log_p + 2, 13)]
    assert drains == [5, 4, 2] + [0] * (len(drains) - 3)


@pytest.mark.parametrize("log_p", [0, 1, 2, 3])
@pytest.mark.parametrize("log_n", range(2, 13))
def test_bank_mapping_is_conflict_free_and_covers_every_butterfly(log_n, log_p):
    n, p = 1 << log_n, 1 << log_p
    if n < 4 * p:
        with pytest.raises(ValueError):
            hardware.banked_schedule(log_n, log_p)
        return
    banks = 2 * p
    # (bank, address >> (log_p + 1)) is a bijection: every bank holds exactly N / 2P samples.
    places = {(hardware.bank_of(a, log_p), a >> (log_p + 1)) for a in range(n)}
    assert len(places) == n and {b for b, _ in places} == set(range(banks))
    schedule = hardware.banked_schedule(log_n, log_p)
    for groups in schedule:
        assert len(groups) == n // (2 * p)
        for group in groups:
            operands = [a for top, bot, _ in group for a in (top, bot)]
            assert sorted(hardware.bank_of(a, log_p) for a in operands) == list(range(banks))
    flat = sorted((s, top, bot, tw) for s, groups in enumerate(schedule)
                  for group in groups for top, bot, tw in group)
    assert flat == sorted(fx.butterfly_schedule(n))


@needs_iverilog
@banked
@pytest.mark.parametrize("extra", [0, 1, 2])
def test_hazard_checker_catches_a_drain_one_clock_too_short(extra, variant, monkeypatch):
    # Guards the drain computation: one clock less must make a read meet an in-flight write.
    log_n = smallest_log_n(variant) + extra
    safe = hardware.banked_drain
    monkeypatch.setattr(hardware, "banked_drain", lambda k, p=0: safe(k, p) - 1)
    with pytest.raises(RuntimeError, match="hazard"):
        hardware.simulate([random_frame(1 << log_n, seed=0)], log_n, variant)


@needs_iverilog
def test_bank_conflict_checker_fires_on_a_broken_bank_mapping(tmp_path, monkeypatch):
    # Fold to address parity only: fine for P=1, but P=4 puts operands in the same bank.
    hdl = tmp_path / "hdl"
    shutil.copytree(hardware.HDL_DIR, hdl)
    core = hdl / "fft_core_banked.v"
    source = core.read_text()
    broken = source.replace("fold[q % BW] = fold[q % BW] ^ a[q];", "fold[0] = fold[0] ^ a[q];")
    assert broken != source
    core.write_text(broken)
    monkeypatch.setattr(hardware, "HDL_DIR", hdl)
    with pytest.raises(RuntimeError, match="BANK CONFLICT"):
        hardware.simulate([random_frame(64, seed=0)], 6, "banked-4x")


@needs_iverilog
def test_impulse_gives_flat_spectrum_in_hardware():
    frame = [(16384, 0)] + [(0, 0)] * 15
    for variant in hardware.VARIANTS:
        assert hardware.simulate([frame], 4, variant).frames[0] == [(1024, 0)] * 16


def test_unknown_variant_is_rejected():
    with pytest.raises(ValueError):
        hardware.expected_cycles(4, "turbo")


@needs_yosys
@needs_nextpnr
@pytest.mark.parametrize("variant", ["base", "banked-2x"])
def test_place_and_route_reports_a_clock_and_fits_the_chip(variant):
    timing = hardware.place_and_route(4, variant=variant)
    assert 5 < timing.fmax_mhz < 500
    used, available = timing.utilisation["MULT18X18D"]
    assert used == 4 * 2 ** hardware.BANKED_LOGP.get(variant, 0) and available > used


@needs_yosys
@variants
@pytest.mark.parametrize("log_n", [4, 10])
def test_synthesis_maps_memory_and_counts_every_cell(log_n, variant):
    res = hardware.synthesize(log_n, family="ecp5", variant=variant)
    assert res.uncounted() == set()
    summary = res.summary()
    units = 2 ** hardware.BANKED_LOGP.get(variant, 0)
    assert summary["DSP multipliers"] == 4 * units  # one per real multiply in a complex product
    # The samples must live in RAM (block RAM, or LUT RAM for small banks), not in
    # flip-flops: N x 32 bits would be 512 at N=16 and 32768 at N=1024. Each butterfly
    # unit adds a few hundred pipeline registers.
    assert summary["flip-flops"] < 700 * units
    if log_n == 10:
        assert summary["block RAM"] >= 3
