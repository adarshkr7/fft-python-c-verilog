"""Drive the Verilog FFT in hdl/ with open-source FPGA tools.

    simulate(frames, log_n)   -> outputs + cycle counts (Icarus Verilog)
    synthesize(log_n)         -> resource usage: LUTs, flip-flops, block RAM, DSP multipliers (Yosys)
    place_and_route(log_n)    -> maximum clock frequency on a real ECP5 part (Yosys + nextpnr)

Each takes ``variant``, one of VARIANTS:
    "base"       fft_core, 2 clocks per butterfly
    "pipelined"  fft_core with a register after the multipliers, 3 clocks per butterfly
    "banked"     fft_core_banked, two memory banks, a new butterfly every clock
    "banked-2x"  fft_core_banked with 2 butterfly units and 4 banks: 2 butterflies per clock
    "banked-4x"  fft_core_banked with 4 butterfly units and 8 banks: 4 butterflies per clock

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
CORE_SOURCES = ["butterfly.v", "memories.v", "fft_core.v", "fft_core_banked.v"]
TESTBENCH = "tb_fft.v"


VARIANTS = ("base", "pipelined", "banked", "banked-2x", "banked-4x")
BANKED_LOGP = {"banked": 0, "banked-2x": 1, "banked-4x": 2}  # P = 2**LOGP butterfly units
BANKED_LATENCY = 5      # fft_core_banked: clocks from issuing a group to writing it back
BANKED_ISSUE_DELAY = 1  # the gen register: a group issues one clock after its FSM slot


def bank_of(address: int, log_p: int) -> int:
    """fft_core_banked's bank for an address: XOR of its (log_p + 1)-bit digits."""
    bw = log_p + 1
    bank = 0
    while address:
        bank ^= address & ((1 << bw) - 1)
        address >>= bw
    return bank


def banked_schedule(log_n: int, log_p: int = 0) -> list[list[list[tuple[int, int, int]]]]:
    """The order fft_core_banked runs the butterflies in: stage -> group -> P x (top, bot, twiddle).

    Every clock the core issues one group of P butterflies from the same stage. In stage s
    a group varies the log_p + 1 consecutive address bits starting at
    w0 = min(s, log_n - 1 - log_p), which include bit s. bank_of() folds those bits onto
    all bank bits, so a group's 2P operands always sit in 2P different banks.
    """
    n, p = 1 << log_n, 1 << log_p
    if n < 4 * p:
        raise ValueError(f"fft_core_banked with P={p} needs N >= {4 * p}")
    stages = []
    for s in range(log_n):
        w0 = min(s, log_n - 1 - log_p)
        half = 1 << s
        groups = []
        for g in range(n // (2 * p)):
            group = []
            for u in range(p):
                bf = ((g >> w0) << (w0 + log_p)) | (u << w0) | (g & ((1 << w0) - 1))
                k = bf & (half - 1)
                top = ((bf & ~(half - 1)) << 1) | k
                group.append((top, top | half, k << (log_n - 1 - s)))
            groups.append(group)
        stages.append(groups)
    return stages


def banked_drain(log_n: int, log_p: int = 0) -> int:
    """Idle clocks fft_core_banked needs after each stage so no read meets an in-flight write.

    Times are in FSM slots (one group per slot, G = N/2P slots per stage). A group issues
    BANKED_ISSUE_DELAY slots after its slot and writes BANKED_LATENCY clocks after that,
    and a read must happen on a later clock edge than the write it depends on. For every
    address, compare when one stage writes it with when the next stage reads it, and the
    last stage with the unload (which reads address a at slot a, without the issue delay).
    """
    n = 1 << log_n
    g = n // (2 << log_p)
    stages = banked_schedule(log_n, log_p)
    slots = [{a: i for i, group in enumerate(st) for top, bot, _ in group for a in (top, bot)}
             for st in stages]
    need = 0
    for writes, reads in zip(slots, slots[1:]):
        # read issue - write landing = (G + drain + r + delay) - (w + delay + latency) >= 1
        need = max(need, *(BANKED_LATENCY + 1 - g - (reads[a] - writes[a]) for a in range(n)))
    last = slots[-1]
    # unload read - write landing = (G + drain + a) - (w + delay + latency) >= 1
    need = max(need, *(BANKED_LATENCY + BANKED_ISSUE_DELAY + 1 - g - (a - last[a]) for a in range(n)))
    return need


def _top_and_params(variant: str, log_n: int) -> tuple[str, dict[str, int]]:
    """Top-level module and parameters for a variant."""
    if variant == "base":
        return "fft_core", {"LOGN": log_n, "PIPELINE": 0}
    if variant == "pipelined":
        return "fft_core", {"LOGN": log_n, "PIPELINE": 1}
    if variant in BANKED_LOGP:
        log_p = BANKED_LOGP[variant]
        return "fft_core_banked", {"LOGN": log_n, "LOGP": log_p, "DRAIN": banked_drain(log_n, log_p)}
    raise ValueError(f"unknown variant {variant!r}; expected one of {VARIANTS}")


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


def expected_cycles(log_n: int, variant: str = "base") -> Cycles:
    """Closed form: N to load, the butterflies, N+1 to unload.

    base / pipelined: 2 / 3 clocks for each of the N/2 x log2(N) butterflies.
    banked: P butterflies issued per clock, plus banked_drain() idle clocks after every
    stage; at least one after the last.
    """
    _, params = _top_and_params(variant, log_n)
    n = 1 << log_n
    if variant in BANKED_LOGP:
        drain = params["DRAIN"]
        compute = log_n * (n // (2 << params["LOGP"]) + drain) + max(drain, 1) - drain
    else:
        compute = (3 if variant == "pipelined" else 2) * (n // 2) * log_n
    return Cycles(load=n, compute=compute, unload=n + 1)


def _read_sources_and_elaborate(log_n: int, variant: str) -> tuple[str, str]:
    """Yosys commands that read the core and fix its parameters, plus the top module name."""
    top, params = _top_and_params(variant, log_n)
    sources = " ".join(f'"{(HDL_DIR / s).as_posix()}"' for s in CORE_SOURCES)
    chparams = "".join(f" -chparam {k} {v}" for k, v in params.items())
    return f"read_verilog {sources}; hierarchy -top {top}{chparams}; ", top


def simulate(frames: Sequence[Sequence[fx.Fixed]], log_n: int, variant: str = "base") -> SimResult:
    """Run one or more frames through the FFT core in Icarus Verilog."""
    _, params = _top_and_params(variant, log_n)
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
             f"-Ptb_fft.PIPELINE={params.get('PIPELINE', 0)}", f"-Ptb_fft.DRAIN={params.get('DRAIN', 0)}",
             f"-Ptb_fft.LOGP={params.get('LOGP', 0)}",
             *(["-DBANKED"] if variant in BANKED_LOGP else []), *sources],
            work,
        )
        log = _run([vvp, "-n", "sim.vvp"], work)
        if "HAZARD" in log or "BANK CONFLICT" in log:
            raise RuntimeError(f"memory hazard in {variant} core:\n{log}")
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

    # Cells that use no LUT, flip-flop, block RAM or multiplier of their own:
    # wide-function muxes built into the logic slices, and Yosys bookkeeping.
    FREE_CELLS = frozenset({"PFUMX", "L6MUX21", "SB_CARRY", "$scopeinfo"})

    GROUPS = {
        # 4-input LUT sites. An ECP5 carry cell (CCU2C) holds two LUTs. A 16x4 LUT RAM
        # (TRELLIS_DPR16X4) occupies about six: four store the data, and its write-port
        # slice takes two more. Approximate: checked against nextpnr's TRELLIS_COMB
        # count for one design (the banked core at N=64).
        "LUTs": {"LUT4": 1, "SB_LUT4": 1, "CCU2C": 2, "TRELLIS_DPR16X4": 6},
        "flip-flops": {"TRELLIS_FF": 1, "SB_DFF": 1, "SB_DFFE": 1, "SB_DFFR": 1,
                       "SB_DFFER": 1, "SB_DFFSR": 1, "SB_DFFESR": 1, "SB_DFFS": 1, "SB_DFFES": 1},
        "block RAM": {"DP16KD": 1, "PDPW16KD": 1, "SB_RAM40_4K": 1, "SB_SPRAM256KA": 1},
        "DSP multipliers": {"MULT18X18D": 1, "SB_MAC16": 1},
    }

    def uncounted(self) -> set[str]:
        """Cell types that summary() would silently drop."""
        known = set(self.FREE_CELLS).union(*self.GROUPS.values())
        return set(self.cells) - known

    def summary(self) -> dict[str, int]:
        """Group vendor cell names into the four numbers people compare FPGA designs by."""
        return {
            name: sum(self.cells.get(cell, 0) * weight for cell, weight in members.items())
            for name, members in self.GROUPS.items()
        }


def synthesize(log_n: int, family: str = "ecp5", variant: str = "base") -> Resources:
    """Synthesize the FFT core for a Lattice FPGA with Yosys and count the cells it needs.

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
        elaborate, top = _read_sources_and_elaborate(log_n, variant)
        script = (
            elaborate
            + f"{synth} -top {top}; "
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
                    speed: int = 6, seed: int = 1, variant: str = "base") -> Timing:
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
        elaborate, top = _read_sources_and_elaborate(log_n, variant)
        _run([yosys, "-q", "-p", elaborate + f"synth_ecp5 -top {top} -json fft.json"], work)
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
    for variant in VARIANTS:
        result = simulate([frame], log_n, variant)
        status = "bit-exact" if result.frames[0] == fx.fft_fixed(frame) else "MISMATCH"
        print(f"{variant:>9} N={1 << log_n}: {status}, cycles {result.cycles_per_frame}")
        print(f"{'':>9} ECP5: {synthesize(log_n, variant=variant).summary()}")
