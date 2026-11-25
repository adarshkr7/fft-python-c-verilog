# One FFT, three levels of the stack: Python vs C vs Verilog

The radix-2 Cooley–Tukey FFT built three times: as interpreted software, as
compiled software and as a hardware circuit for an FPGA. Every version is
checked for correctness, then compared on speed and cost.

| Level | Implementation | Checked against |
|---|---|---|
| Interpreted | [`src/fourier/fft.py`](src/fourier/fft.py): pure Python, recursive and iterative | NumPy |
| Compiled | [`csrc/fft.c`](csrc/fft.c): the same iterative algorithm in C, called via `ctypes` | NumPy, the Python version |
| Hardware | [`hdl/`](hdl): fixed-point Verilog FFT core (block RAM, twiddle ROM, one butterfly unit), in two variants: base and pipelined | [`fixed_point.py`](src/fourier/fixed_point.py), **bit for bit** |

## Results

Produced by `python -m fourier.bench`. Python and C are timed on this machine.
The FPGA time is the simulated cycle count divided by the **measured maximum clock**.
That clock comes from placing and routing the design with nextpnr on a Lattice
LFE5U-25F (speed grade 6, the part on a ULX3S-25F board), best of 3 seeds.

| N | Python | C (-O2) | FPGA base | FPGA pipelined | C vs Python | best FPGA vs C |
|---:|---:|---:|---:|---:|---:|---:|
| 64 | 36.8 µs | 0.47 µs | 10.0 µs @ 38.3 MHz | 9.9 µs @ 58.0 MHz | 79× faster | 21× slower |
| 256 | 175 µs | 1.92 µs | 55.4 µs @ 37.0 MHz | 53.6 µs @ 57.4 MHz | 91× faster | 28× slower |
| 1024 | 939 µs | 8.32 µs | 284 µs @ 36.1 MHz | 269 µs @ 57.1 MHz | 113× faster | 32× slower |
| 4096 | 4.64 ms | 40.5 µs | 1.35 ms @ 36.4 MHz | 1.28 ms @ 57.8 MHz | 115× faster | 32× slower |

* **Base** core: 2 clocks per butterfly. Its critical path is block RAM → 18×18
  multiplier → adders → rounding/saturation → block RAM, all in one clock.
* **Pipelined** core: a register after the multipliers splits that path. That makes
  3 clocks per butterfly, but at a clock about 57% faster.

FPGA cost (Yosys synthesis for a Lattice ECP5; an LFE5U-25F has 24,288 LUTs,
56 block RAMs and 28 multipliers), base / pipelined:

| N | LUTs | flip-flops | block RAM (18 Kbit) | DSP multipliers |
|---:|---:|---:|---:|---:|
| 64 | 746 / 734 | 52 / 181 | 2 / 2 | 4 / 4 |
| 1024 | 715 / 744 | 29 / 158 | 3 / 3 | 4 / 4 |
| 4096 | 764 / 782 | 33 / 162 | 12 / 12 | 4 / 4 |

Fixed-point accuracy (16-bit, random full-scale complex input), as signal-to-noise
ratio against the float FFT of the same input:

| N | 64 | 256 | 1024 | 4096 |
|---:|---:|---:|---:|---:|
| SNR | 67.9 dB | 61.3 dB | 55.2 dB | 49.2 dB |

The full tables, including cycle breakdowns for every size, are in
[`results/benchmark.md`](results/benchmark.md).

## What the numbers say

1. **Compiling is worth about 100×.** C and Python run identical code. The gap is
   interpreter overhead: every Python `a[top] + t` allocates a complex object
   and dispatches through the interpreter, while C does it in a few instructions.
2. **One hardware butterfly does not beat a CPU.** At N=1024 the C version does
   5,120 butterflies in 8.32 µs, about **one every 1.6 ns**. The FPGA cores take
   **about 52–55 ns per butterfly**. Hardware wins through **parallelism**, not
   clock speed, and this core is deliberately the minimal, sequential design.
3. **Pipelining only pays when the pipeline stays full.** The multiplier register
   raised the clock from about 37 to about 58 MHz (+57%). But each butterfly still
   waits for the previous one to finish, and now takes 3 clocks instead of 2 (+50%),
   so the net gain is only **3–5%**, for about 130 extra flip-flops.
   The clock is now limited by the block RAM itself: 5.8 ns just to get data out,
   then the adders and saturation, then back into the RAM. Real speed would come
   from starting a new butterfly *every* clock while earlier ones are still in the
   pipeline. This core can't do that, because its one dual-port RAM is busy reading
   or writing on every clock.
4. **The circuit is tiny, which is the opening.** About 730 LUTs and 4 multipliers
   for any N, plus block RAM that grows with N. That's 3% of the logic on the small
   LFE5U-25F, so several butterfly units would fit.
   Using them needs a different memory architecture, though. The usual answers are
   banked memories or a streaming (R2SDF) design that accepts one new sample every
   clock. Neither is built or measured here. That streaming design is the job FPGAs
   do in radios and radar: a fixed, predictable latency at low power.
5. **Hardware trades precision for area.** 16-bit fixed point with halving at each
   stage loses about 3 dB of SNR every time N doubles: each stage adds rounding
   noise while the signal is scaled down. That's 49–68 dB here. The 64-bit float
   versions agree with NumPy to about 1e-12, which is roughly 240 dB. Fine for audio
   and radio, not for scientific computing.
6. **The bit-reversal is free in hardware.** The software versions spend a pass
   permuting the input. The Verilog writes each incoming sample to its
   bit-reversed address, which only means wiring the address bits in reverse order.

## How the hardware works

```
            in_re/in_im ──► addr = bitrev(count) ──┐
                                                   ▼
 ┌──────────────┐   tw_addr  ┌───────────┐   ┌─────────────────────┐
 │ control FSM  │──────────► │ twiddle   │   │ dual-port block RAM │
 │ LOAD ─► READ │            │ ROM (N/2) │   │ N × 32 bit (re,im)  │
 │   ▲     │    │ top, bot   └─────┬─────┘   └──┬───────────────▲──┘
 │   │     ▼    │──────────────────┼────────────┤ a, b          │ x, y
 │ UNLOAD◄WRITE │                  ▼            ▼               │
 └──────────────┘              ┌──────────────────────────┐     │
                               │ butterfly (4 DSP mults)  │─────┘
                               │ x = (a + b·w)/2          │
                               │ y = (a − b·w)/2          │
                               └──────────────────────────┘
```

* **LOAD** (N cycles): samples stream in and are stored at bit-reversed addresses.
* **COMPUTE**: for each of the log₂N stages, N/2 butterflies. In the READ clock,
  both RAM ports and the ROM fetch. In the WRITE clock, results go back to the same
  two addresses. With `PIPELINE=1`, a MUL clock in between registers the products.
  That's N·log₂N cycles for the base core and 1.5·N·log₂N for the pipelined one.
* **UNLOAD** (N+1 cycles): results stream out in natural order.

Number format: Q1.15. Each butterfly halves its outputs, so the core computes
FFT(x)/N and can never overflow as long as the inputs have magnitude ≤ 1.
Products are exact, and both shifts round half up. Outputs saturate.
[`fixed_point.py`](src/fourier/fixed_point.py) is the executable specification,
and the tests require the simulated Verilog to match it exactly.

## Layout

```
csrc/fft.c                    C FFT + in-C benchmark loop
hdl/butterfly.v               fixed-point butterfly, optional product register (PIPELINE)
hdl/memories.v                dual-port RAM and ROM in block-RAM-inferable form
hdl/fft_core.v                control FSM + datapath (PIPELINE = 0 or 1)
hdl/tb_fft.v                  testbench: streams frames, counts cycles
src/fourier/dft.py            O(n²) DFT, the ground truth
src/fourier/fft.py            Python FFT (recursive + iterative)
src/fourier/c_fft.py          builds csrc/fft.c with GCC, ctypes binding
src/fourier/fixed_point.py    bit-exact model of the hardware
src/fourier/hardware.py       runs Icarus Verilog, Yosys and nextpnr from Python
src/fourier/bench.py          the benchmark that produced the tables above
tests/                        79 tests
```

## Running it

You need Python 3.10+, GCC, [Icarus Verilog](https://steveicarus.github.io/iverilog/),
[Yosys](https://yosyshq.net/yosys/) and [nextpnr](https://github.com/YosysHQ/nextpnr) on `PATH`.
On Windows with MSYS2:

```powershell
C:\msys64\usr\bin\pacman.exe -S mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-iverilog mingw-w64-ucrt-x86_64-yosys mingw-w64-ucrt-x86_64-nextpnr
```

```powershell
pip install -e ".[dev]"
```

```powershell
python -m pytest
```

```powershell
python -m fourier.bench --out results/benchmark.md
```

```powershell
python -m fourier.hardware
```

`python -m fourier.bench --help` lists the options. `--clock-mhz 50` uses a fixed clock
instead of running nextpnr. Hardware tests skip themselves when a tool is missing.

## Limitations

* **The clock is nextpnr's timing estimate for one specific part**, the slowest speed
  grade of an ECP5-25, with I/O pins left unconstrained. A faster speed grade, another
  FPGA family or a different seed gives a different number. Expect variation of about
  1 MHz between seeds.
* **No physical board.** Nothing here has run on silicon. Cycle counts come from
  simulation, and the clock from static timing analysis after place-and-route.
* **Bit-exactness is proven for the Verilog source (RTL), not the synthesized netlist.**
  The synthesized netlist was not simulated, so this project relies on Yosys producing
  the same behaviour. That includes the `no_rw_check` block-RAM assumption explained
  in `hdl/memories.v`.
* **C is plain `-O2` scalar code**, written to match the other two versions. FFTW or
  NumPy (pocketfft) use SIMD and better algorithms, and are faster still.
* **Radix-2 only**: N must be a power of two (the core needs N ≥ 4).

## Next steps

* Overlap butterflies: start a new one every clock while earlier ones are still in the
  pipeline. This needs the memory split into banks, so reads and writes don't fight
  over the same RAM ports. It's the step that turns the 58 MHz clock into real speed.
* A streaming R2SDF core that accepts one sample per clock, plus a version with P parallel
  butterflies, to show how the hardware column scales.
* Simulate the synthesized netlist against the same bit-exact tests.
* Run it on a real ECP5 board (for example a ULX3S or OrangeCrab).
