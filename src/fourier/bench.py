"""Benchmark the same radix-2 FFT in Python, C and Verilog (FPGA).

    python -m fourier.bench                      # N = 64 .. 4096, measured FPGA clock
    python -m fourier.bench --clock-mhz 50       # use a fixed clock instead (no nextpnr needed)
    python -m fourier.bench --out results/benchmark.md

* Python and C are timed on this machine (C is timed inside C, without call overhead),
  best of a few rounds, before any FPGA tool runs.
* Five FPGA variants of the core are measured (see fourier.hardware.VARIANTS):
  "base" (2 clocks per butterfly), "pipelined" (a register after the multipliers:
  3 clocks per butterfly, faster clock), and "banked", "banked-2x", "banked-4x"
  (2P memory banks and a pipeline that starts P = 1, 2 or 4 butterflies every clock).
* FPGA latency = clock cycles / clock frequency.
  - Cycles come from simulating the Verilog in Icarus Verilog (checked against the closed form).
  - The clock is the maximum frequency nextpnr achieves after placing and routing the design
    on a Lattice ECP5-25 (speed grade 6), best of a few seeds. --clock-mhz overrides it.
* FPGA resources come from Yosys synthesis for ECP5.
"""

from __future__ import annotations

import argparse
import cmath
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import c_fft, hardware
from . import fixed_point as fx
from .fft import fft as py_fft

PNR_SEEDS = (1, 2, 3)
VARIANTS = hardware.VARIANTS


def _signal(n: int) -> list[complex]:
    rng = random.Random(n)
    return [cmath.rect(rng.random(), rng.uniform(-cmath.pi, cmath.pi)) for _ in range(n)]


def time_python(x: list[complex], budget: float = 0.3) -> float:
    """Best-of-several wall time per call, in seconds."""
    best = float("inf")
    spent = 0.0
    runs = 0
    while spent < budget or runs < 3:
        start = time.perf_counter()
        py_fft(x)
        elapsed = time.perf_counter() - start
        best = min(best, elapsed)
        spent += elapsed
        runs += 1
    return best


def time_c(x: list[complex], budget: float = 0.2) -> float:
    reps = 1
    while True:
        per_call = c_fft.bench(x, reps)
        if per_call * reps >= budget or reps >= 1 << 20:
            # Best of three at the calibrated rep count, to dodge scheduler noise.
            return min(per_call, c_fft.bench(x, reps), c_fft.bench(x, reps))
        reps *= 4


def measured_fmax(log_n: int, variant: str) -> float:
    return max(hardware.place_and_route(log_n, seed=s, variant=variant).fmax_mhz for s in PNR_SEEDS)


def _format_time(seconds: float) -> str:
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.2f} ms"
    return f"{seconds * 1e6:.2f} µs"


def _vs(t_c: float, t_fpga: float) -> str:
    ratio = t_c / t_fpga
    return f"{ratio:.1f}× faster" if ratio >= 1 else f"{1 / ratio:.1f}× slower"


@dataclass
class Fpga:
    cycles: hardware.Cycles
    clock_mhz: float
    resources: dict[str, int] | None

    @property
    def t_compute(self) -> float:
        return self.cycles.compute / (self.clock_mhz * 1e6)

    @property
    def t_frame(self) -> float:
        """Load + compute + unload: one sample in and one out per clock."""
        return self.cycles.total / (self.clock_mhz * 1e6)

    @property
    def ns_per_butterfly(self) -> float:
        n = self.cycles.load
        return self.t_compute * 1e9 / ((n // 2) * (n.bit_length() - 1))


@dataclass
class Row:
    n: int
    t_python: float
    t_c: float
    fpga: dict[str, Fpga] = field(default_factory=dict)


CPU_ROUNDS = 10


def time_cpu(sizes: list[int]) -> dict[int, tuple[float, float]]:
    """Best Python and C time per size, over several interleaved rounds.

    Runs before any FPGA tool: minutes of place-and-route heat the machine up, and a
    throttled CPU would otherwise make the C column look slower than it is.
    """
    best = {n: (float("inf"), float("inf")) for n in sizes}
    for _ in range(CPU_ROUNDS):
        for n in sizes:
            x = _signal(n)
            t_py, t_c = best[n]
            best[n] = (min(t_py, time_python(x)), min(t_c, time_c(x)))
    return best


def run(min_log_n: int, max_log_n: int, clock_mhz: float | None, synth: bool) -> str:
    rows: list[Row] = []
    log_ns = range(min_log_n, max_log_n + 1)
    cpu = time_cpu([1 << log_n for log_n in log_ns])
    for log_n in log_ns:
        n = 1 << log_n
        x = _signal(n)
        row = Row(n, *cpu[n])
        for name in VARIANTS:
            sim = hardware.simulate([fx.to_fixed(x)], log_n, name)
            if sim.frames[0] != fx.fft_fixed(fx.to_fixed(x)):
                raise RuntimeError(f"N={n} {name}: simulation is not bit-exact")
            if sim.cycles_per_frame != hardware.expected_cycles(log_n, name):
                raise RuntimeError(f"N={n} {name}: simulated cycles {sim.cycles_per_frame} != closed form")
            clock = clock_mhz if clock_mhz is not None else measured_fmax(log_n, name)
            res = None
            if synth:
                synthesized = hardware.synthesize(log_n, variant=name)
                if synthesized.uncounted():
                    raise RuntimeError(f"N={n} {name}: uncounted cells {synthesized.uncounted()}")
                res = synthesized.summary()
            row.fpga[name] = Fpga(sim.cycles_per_frame, clock, res)
        rows.append(row)
        fpga = ", ".join(f"{k} {_format_time(v.t_compute)} @ {v.clock_mhz:.1f} MHz" for k, v in row.fpga.items())
        print(f"  N={n:>6}: python {_format_time(row.t_python)}, C {_format_time(row.t_c)}, FPGA {fpga}",
              flush=True)

    if clock_mhz is None:
        clock_note = ("FPGA clock = measured maximum after place-and-route with nextpnr "
                      f"(Lattice LFE5U-25F, speed grade 6, best of {len(PNR_SEEDS)} seeds)")
    else:
        clock_note = f"FPGA clock = assumed {clock_mhz:g} MHz"
    labels = {"base": "base", "pipelined": "pipelined", "banked": "banked ×1",
              "banked-2x": "banked ×2", "banked-4x": "banked ×4"}
    clocks = {"base": "2 clocks", "pipelined": "3 clocks", "banked": "1 clock",
              "banked-2x": "1/2 clock", "banked-4x": "1/4 clock"}
    names = list(VARIANTS)
    fpga_heads = " | ".join(f"FPGA {labels[k]}" for k in names)
    align = "|".join(["---:"] * len(names))

    lines = [
        "### Latency per FFT",
        "",
        clock_note + ". FPGA times are the compute phase only (data already in the core's memory).",
        "",
        f"| N | Python | C (-O2) | {fpga_heads} | C vs Python | best FPGA vs C |",
        f"|---:|---:|---:|{align}|---:|---:|",
    ]
    for r in rows:
        best = min(r.fpga.values(), key=lambda f: f.t_compute)
        cells = [f"{_format_time(f.t_compute)} @ {f.clock_mhz:.1f} MHz" for f in r.fpga.values()]
        lines.append(f"| {r.n} | {_format_time(r.t_python)} | {_format_time(r.t_c)} | {' | '.join(cells)} "
                     f"| {r.t_python / r.t_c:.0f}× faster | {_vs(r.t_c, best.t_compute)} |")

    lines += [
        "",
        "### Full frame: load + compute + unload",
        "",
        "Every core takes one sample in and gives one out per clock, so loading and unloading",
        "cost 2N + 1 clocks whatever the core. C's time is the FFT alone, as above.",
        "",
        f"| N | C (-O2) | {fpga_heads} |",
        f"|---:|---:|{align}|",
    ]
    for r in rows:
        cells = [f"{_format_time(f.t_frame)} ({100 * f.cycles.compute / f.cycles.total:.0f}% compute)"
                 for f in r.fpga.values()]
        lines.append(f"| {r.n} | {_format_time(r.t_c)} | {' | '.join(cells)} |")

    lines += [
        "",
        "### Time per butterfly",
        "",
        "| N | C | " + " | ".join(f"FPGA {labels[k]} ({clocks[k]})" for k in names) + " |",
        f"|---:|---:|{align}|",
    ]
    for r in rows:
        c_ns = r.t_c * 1e9 / ((r.n // 2) * (r.n.bit_length() - 1))
        fpga_ns = " | ".join(f"{f.ns_per_butterfly:.1f} ns" for f in r.fpga.values())
        lines.append(f"| {r.n} | {c_ns:.2f} ns | {fpga_ns} |")

    lines += [
        "",
        "### FPGA clock cycles (from Icarus Verilog simulation)",
        "",
        "| N | load | " + " | ".join(f"compute ({labels[k]})" for k in names) + " | unload |",
        f"|---:|---:|{align}|---:|",
    ]
    for r in rows:
        load, unload = r.fpga["base"].cycles.load, r.fpga["base"].cycles.unload
        compute = " | ".join(str(f.cycles.compute) for f in r.fpga.values())
        lines.append(f"| {r.n} | {load} | {compute} | {unload} |")

    if synth:
        lines += [
            "",
            "### FPGA resources (Yosys, Lattice ECP5)",
            "",
            "An LFE5U-25F has 24,288 LUTs, 24,288 flip-flops, 56 block RAMs and 28 multipliers.",
            "",
            "| N | core | LUTs | flip-flops | block RAM (18 Kbit) | DSP multipliers |",
            "|---:|---|---:|---:|---:|---:|",
        ]
        for r in rows:
            for name, f in r.fpga.items():
                res = f.resources
                lines.append(f"| {r.n} | {labels[name]} | {res['LUTs']} | {res['flip-flops']} "
                             f"| {res['block RAM']} | {res['DSP multipliers']} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--min-log-n", type=int, default=6)
    parser.add_argument("--max-log-n", type=int, default=12)
    parser.add_argument("--clock-mhz", type=float,
                        help="use this FPGA clock instead of measuring it with nextpnr")
    parser.add_argument("--no-synth", action="store_true", help="skip Yosys resource counts")
    parser.add_argument("--out", type=Path, help="also write the tables to this Markdown file")
    args = parser.parse_args(argv)

    report = run(args.min_log_n, args.max_log_n, args.clock_mhz, synth=not args.no_synth)
    print()
    print(report)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
