"""Drive the Verilog FFT in hdl/ with open-source FPGA tools.

    simulate(frames, log_n)   -> outputs + cycle counts (Icarus Verilog)
    synthesize(log_n)         -> resource usage: LUTs, flip-flops, block RAM, DSP multipliers (Yosys)
    place_and_route(log_n)    -> maximum clock frequency on a real ECP5 part (Yosys + nextpnr)

Run ``python -m fourier.hardware`` for a quick self-check.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from . import fixed_point as fx

HDL_DIR = Path(__file__).resolve().parents[2] / "hdl"
CORE_SOURCES = ["butterfly.v", "memories.v", "fft_core.v"]
TESTBENCH = "tb_fft.v"


class ToolMissing(RuntimeError):
    pass


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ToolMissing(f"{name} not found on PATH")
    return path


def _run(cmd: list[str], cwd: Path) -> str:
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{Path(cmd[0]).name} failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout


@dataclass
class Cycles:
    load: int
    compute: int
    unload: int

    @property
    def total(self) -> int:
        return self.load + self.compute + self.unload


@dataclass
class SimResult:
    frames: list[list[fx.Fixed]]
    cycles_per_frame: Cycles


def expected_cycles(log_n: int, pipeline: bool = False) -> Cycles:
    """Closed form for fft_core: N to load, (2 + pipeline) clocks x N/2 butterflies x log2(N)
    stages, N+1 to unload."""
    n = 1 << log_n
    return Cycles(load=n, compute=(2 + int(pipeline)) * (n // 2) * log_n, unload=n + 1)


def _read_sources_and_elaborate(log_n: int, pipeline: bool) -> str:
    """Yosys commands that read the core and fix its parameters."""
    sources = " ".join(f'"{(HDL_DIR / s).as_posix()}"' for s in CORE_SOURCES)
    return (f"read_verilog {sources}; "
            f"hierarchy -top fft_core -chparam LOGN {log_n} -chparam PIPELINE {int(pipeline)}; ")


def simulate(frames: Sequence[Sequence[fx.Fixed]], log_n: int, pipeline: bool = False) -> SimResult:
    """Run one or more frames through fft_core in Icarus Verilog."""
    n = 1 << log_n
    if log_n < 2:
        raise ValueError("fft_core needs N >= 4")
    if not frames or any(len(f) != n for f in frames):
        raise ValueError(f"every frame must have exactly {n} samples")
    iverilog, vvp = _tool("iverilog"), _tool("vvp")

    with tempfile.TemporaryDirectory(prefix="fft_sim_") as tmp:
        work = Path(tmp)
        fx.write_hex(work / "twiddle.hex", fx.twiddle_table(n))
        fx.write_hex(work / "input.hex", [v for frame in frames for v in frame])
        sources = [str(HDL_DIR / s) for s in [*CORE_SOURCES, TESTBENCH]]
        _run(
            [iverilog, "-g2012", "-Wall", "-s", "tb_fft", "-o", "sim.vvp",
             f"-Ptb_fft.LOGN={log_n}", f"-Ptb_fft.FRAMES={len(frames)}",
             f"-Ptb_fft.PIPELINE={int(pipeline)}", *sources],
            work,
        )
        log = _run([vvp, "-n", "sim.vvp"], work)
        match = re.search(r"CYCLES frames=(\d+) load=(\d+) compute=(\d+) unload=(\d+) done=(\d+)", log)
        if match is None:
            raise RuntimeError(f"simulation did not finish:\n{log}")
        count, load, compute, unload, done = map(int, match.groups())
        if done != count:
            raise RuntimeError(f"expected {count} done pulses, saw {done}")
        outputs = fx.read_hex(work / "output.hex")

    return SimResult(
        frames=[outputs[i * n:(i + 1) * n] for i in range(count)],
        cycles_per_frame=Cycles(load // count, compute // count, unload // count),
    )


@dataclass
class Resources:
    family: str
    log_n: int
    cells: dict[str, int]

    def summary(self) -> dict[str, int]:
        """Group vendor cell names into the four numbers people compare FPGA designs by.

        "LUTs" counts 4-input LUTs; an ECP5 carry cell (CCU2C) holds two of them.
        """
        groups = {
            "LUTs": {"LUT4": 1, "SB_LUT4": 1, "CCU2C": 2},
            "flip-flops": {"TRELLIS_FF": 1, "SB_DFF": 1, "SB_DFFE": 1, "SB_DFFR": 1,
                           "SB_DFFER": 1, "SB_DFFSR": 1, "SB_DFFESR": 1, "SB_DFFS": 1, "SB_DFFES": 1},
            "block RAM": {"DP16KD": 1, "PDPW16KD": 1, "SB_RAM40_4K": 1, "SB_SPRAM256KA": 1},
            "DSP multipliers": {"MULT18X18D": 1, "SB_MAC16": 1},
        }
        return {
            name: sum(self.cells.get(cell, 0) * weight for cell, weight in members.items())
            for name, members in groups.items()
        }


def synthesize(log_n: int, family: str = "ecp5", pipeline: bool = False) -> Resources:
    """Synthesize fft_core for a Lattice FPGA with Yosys and count the cells it needs.

    family: "ecp5" (has hard 18x18 multipliers) or "ice40" (iCE40 UltraPlus, uses SB_MAC16 DSPs).
    """
    synth = {"ecp5": "synth_ecp5", "ice40": "synth_ice40 -dsp"}.get(family)
    if synth is None:
        raise ValueError(f"unknown family {family!r}")
    yosys = _tool("yosys")
    n = 1 << log_n
    with tempfile.TemporaryDirectory(prefix="fft_synth_") as tmp:
        work = Path(tmp)
        fx.write_hex(work / "twiddle.hex", fx.twiddle_table(n))
        script = (
            _read_sources_and_elaborate(log_n, pipeline)
            + f"{synth} -top fft_core; "
            + "tee -q -o stat.json stat -json"
        )
        _run([yosys, "-q", "-p", script], work)
        stats = json.loads((work / "stat.json").read_text())
    design = stats.get("design", {})
    cells = design.get("num_cells_by_type", {})
    return Resources(family=family, log_n=log_n, cells={k: int(v) for k, v in cells.items()})


@dataclass
class Timing:
    log_n: int
    device: str
    fmax_mhz: float
    utilisation: dict[str, tuple[int, int]]  # cell type -> (used, available)


def place_and_route(log_n: int, device: str = "25k", package: str = "CABGA381",
                    speed: int = 6, seed: int = 1, pipeline: bool = False) -> Timing:
    """Synthesize for ECP5, then place and route with nextpnr to measure the maximum clock.

    The default part (LFE5U-25F, CABGA381, speed grade 6) is the one on a ULX3S-25F board.
    I/O pins are left unconstrained; their pad-to-register delays are reported by nextpnr
    separately and are not part of fmax. Results vary by a few MHz between seeds.
    """
    yosys, nextpnr = _tool("yosys"), _tool("nextpnr-ecp5")
    n = 1 << log_n
    with tempfile.TemporaryDirectory(prefix="fft_pnr_") as tmp:
        work = Path(tmp)
        fx.write_hex(work / "twiddle.hex", fx.twiddle_table(n))
        _run([yosys, "-q", "-p",
              _read_sources_and_elaborate(log_n, pipeline) + "synth_ecp5 -top fft_core -json fft.json"],
             work)
        _run([nextpnr, f"--{device}", "--package", package, "--speed", str(speed),
              "--json", "fft.json", "--lpf-allow-unconstrained", "--timing-allow-fail",
              "--seed", str(seed), "--report", "report.json", "--quiet"], work)
        report = json.loads((work / "report.json").read_text())
    fmax = min(clock["achieved"] for clock in report["fmax"].values())
    utilisation = {
        cell: (int(v["used"]), int(v["available"]))
        for cell, v in report.get("utilization", {}).items()
        if int(v["used"]) > 0
    }
    return Timing(log_n=log_n, device=f"LFE5U-{device.rstrip('k')}F-{speed} {package}",
                  fmax_mhz=fmax, utilisation=utilisation)


if __name__ == "__main__":
    import random

    log_n = 6
    rng = random.Random(0)
    frame = fx.to_fixed(complex(rng.uniform(-0.7, 0.7), rng.uniform(-0.7, 0.7)) for _ in range(1 << log_n))
    result = simulate([frame], log_n)
    status = "bit-exact" if result.frames[0] == fx.fft_fixed(frame) else "MISMATCH"
    print(f"N={1 << log_n}: {status}, cycles {result.cycles_per_frame}")
    print("ECP5:", synthesize(log_n).summary())
