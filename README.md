# One FFT, three levels of the stack: Python vs C vs Verilog

The radix-2 Cooley–Tukey FFT built three times: as interpreted software, as
compiled software and as a hardware circuit for an FPGA. Every version is
checked for correctness, then compared on speed and cost.

| Level | Implementation | Checked against |
|---|---|---|
| Interpreted | [`src/fourier/fft.py`](src/fourier/fft.py): pure Python, recursive and iterative | NumPy |
| Compiled | [`csrc/fft.c`](csrc/fft.c): the same iterative algorithm in C, called via `ctypes` | NumPy, the Python version |
| Hardware | [`hdl/`](hdl): fixed-point Verilog FFT core (block RAM, twiddle ROM, butterfly units), in five variants: base, pipelined, and banked with 1, 2 or 4 butterfly units | [`fixed_point.py`](src/fourier/fixed_point.py), **bit for bit** |

## Results

Produced by `python -m fourier.bench`. Python and C are timed on this machine.
The FPGA time is the simulated cycle count divided by the **measured maximum clock**.
That clock comes from placing and routing the design with nextpnr on a Lattice
LFE5U-25F (speed grade 6, the part on a ULX3S-25F board), best of 3 seeds.

Time per FFT, compute phase only (the data is already in the core's memory):

| N | Python | C (-O2) | FPGA base | FPGA pipelined | FPGA banked ×1 | FPGA banked ×2 | FPGA banked ×4 | C vs Python | best FPGA vs C |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 36.0 µs | 0.45 µs | 10.3 µs @ 37.4 MHz | 10.0 µs @ 57.6 MHz | 1.81 µs @ 106.4 MHz | 0.93 µs @ 103.9 MHz | **0.63 µs @ 94.8 MHz** | 79× faster | 1.4× slower |
| 256 | 174 µs | 2.84 µs | 55.7 µs @ 36.8 MHz | 53.7 µs @ 57.2 MHz | 9.66 µs @ 106.1 MHz | 5.24 µs @ 97.9 MHz | **2.93 µs @ 87.6 MHz** | 61× faster | 1.03× slower |
| 1024 | 909 µs | 11.3 µs | 277 µs @ 37.0 MHz | 274 µs @ 56.0 MHz | 49.8 µs @ 102.8 MHz | 26.4 µs @ 97.0 MHz | **15.4 µs @ 83.0 MHz** | 80× faster | 1.4× slower |
| 4096 | 4.42 ms | 56.2 µs | 1.35 ms @ 36.5 MHz | 1.28 ms @ 57.7 MHz | 240 µs @ 102.3 MHz | 127 µs @ 96.5 MHz | **72.3 µs @ 85.0 MHz** | 79× faster | 1.3× slower |

* **Base** core: 2 clocks per butterfly. Its critical path is block RAM → 18×18
  multiplier → adders → rounding/saturation → block RAM, all in one clock.
* **Pipelined** core: a register after the multipliers splits that path. That makes
  3 clocks per butterfly, but at a clock about 57% faster.
* **Banked** cores: 2P memory banks and a 5-stage pipeline, so a group of P = 1, 2 or 4
  butterflies starts **every clock** (see [below](#the-banked-cores-hdlfft_core_bankedv)).

The C column depends on this laptop's power management. Noise only ever makes C slower,
so the benchmark reports the best of 10 rounds, taken before any FPGA tool runs. This run
gives 2.0–2.8 ns per butterfly. The fastest C times seen on this machine were lower
still: 8.3 µs at N=1024 and 40.5 µs at N=4096, or 1.6–2.0 ns per butterfly. Against
those, the 4-unit core is about **1.8× slower than C**. The FPGA numbers come from
simulation and place-and-route, so they don't depend on the machine.

**Full frame.** Every core takes one sample in and gives one out per clock, so loading
and unloading cost 2N + 1 clocks whatever the core. Counting them:

| N | C (-O2) | FPGA banked ×1 | FPGA banked ×2 | FPGA banked ×4 |
|---:|---:|---:|---:|---:|
| 256 | 2.84 µs | 14.5 µs (67% compute) | 10.5 µs (50% compute) | 8.79 µs (33% compute) |
| 1024 | 11.3 µs | 69.8 µs (71% compute) | 47.5 µs (56% compute) | 40.1 µs (38% compute) |
| 4096 | 56.2 µs | 320 µs (75% compute) | 212 µs (60% compute) | 169 µs (43% compute) |

C's time is the FFT alone, with the data already in memory, as in the first table.

FPGA cost (Yosys synthesis for a Lattice ECP5; an LFE5U-25F has 24,288 LUTs,
56 block RAMs and 28 multipliers), base / pipelined / banked ×1 / ×2 / ×4:

| N | LUTs | flip-flops | block RAM (18 Kbit) | DSP multipliers |
|---:|---:|---:|---:|---:|
| 64 | 746 / 733 / 1146 / 2342 / 6053 | 52 / 181 / 617 / 1223 / 2538 | 2 / 2 / 0 / 0 / 0 | 4 / 4 / 4 / 8 / 16 |
| 1024 | 746 / 730 / 909 / 2214 / 5975 | 29 / 158 / 591 / 1161 / 2392 | 3 / 3 / 3 / 6 / 12 | 4 / 4 / 4 / 8 / 16 |
| 4096 | 783 / 768 / 952 / 2304 / 6260 | 33 / 162 / 625 / 1225 / 2510 | 12 / 12 / 12 / 16 / 24 | 4 / 4 / 4 / 8 / 16 |

At N=64 the banked cores' small memories go into LUT RAM instead of block RAM.
Those LUTs are included in their counts. Each butterfly unit has its own copy of the
twiddle ROM: at N=4096, the 4-unit core's ROMs take 16 of its 24 block RAMs.

Fixed-point accuracy (16-bit, random full-scale complex input), as signal-to-noise
ratio against the float FFT of the same input. All five cores give identical
results, bit for bit:

| N | 64 | 256 | 1024 | 4096 |
|---:|---:|---:|---:|---:|
| SNR | 67.9 dB | 61.3 dB | 55.2 dB | 49.2 dB |

The full tables, including cycle counts and time per butterfly for every size, are in
[`results/benchmark.md`](results/benchmark.md).

## What the numbers say

1. **Compiling is worth about 65–115×.** C and Python run identical code. The gap is
   interpreter overhead: every Python `a[top] + t` allocates a complex object
   and dispatches through the interpreter, while C does it in a few instructions.
2. **One butterfly at a time does not beat a CPU.** C does a butterfly every 1.6–2.7 ns.
   The base and pipelined cores take **about 52–55 ns per butterfly**, because each
   butterfly waits for the previous one to be written back.
3. **Pipelining alone barely helps.** The multiplier register raised the clock from
   about 37 to about 58 MHz (+57%). But each butterfly then takes 3 clocks instead of
   2 (+50%), so the net gain is only **3–5%**, for about 130 extra flip-flops.
4. **Keeping the pipeline full is what pays.** The 1-unit banked core gives each butterfly's
   two operands their own RAM, so a new butterfly starts every clock, at about 103 MHz.
   That's **9.7 ns per butterfly, 5.6× faster than the base core**, for about 160 more
   LUTs and 560 more flip-flops. It closes the gap to C from about 25× to about 4–6×.
   Its clock is limited by the final add-and-saturate step (about 10 ns), with the
   block RAM's clock-to-out time (about 8 ns with routing) close behind. Deeper
   pipelining has little left to give.
5. **More butterfly units scale, but not for free.** Two units bring the time per
   butterfly from 9.7 to about 5.2 ns, and four to about 2.9 ns, against C's 2.0–2.8 ns
   in this run. The 4-unit core ties C at N=256 and is 1.3–1.4× slower from N=1024 up
   (about 1.8× slower than the fastest C seen). Each doubling costs clock speed: about
   103 MHz with one unit, 97 with two, 83–95 with four. The logic grows faster than P,
   about 900 → 2,200 → 6,000 LUTs, because every unit picks its operands from all 2P
   banks and every bank picks its result from all 2P outputs. The 2-unit core's slowest
   path is block RAM → that operand mux. The 4-unit core's is the add-and-saturate step
   again, now at about 12 ns, mostly routing across a bigger design. The old projection
   that 4–6 units would match C assumed the clock stayed at 103 MHz. At 83–88 MHz it
   takes about 6–8 units. Eight units need 32 multipliers, and the LFE5U-25F has 28.
6. **Now the I/O is the bottleneck.** Every core takes one sample in and one out per
   clock, so loading and unloading cost 2N + 1 clocks whatever P is. With four units,
   compute is only 33–43% of a full frame. Going from one unit to four makes the compute
   about 3.3× faster but the full frame only 1.6–1.9× faster. More units only pay with wider
   I/O (2P samples per clock) or by loading the next frame while computing this one.
   A streaming (R2SDF) design is the usual answer: it takes one new sample every clock
   and never stops, the job FPGAs do in radios and radar.
7. **Hardware trades precision for area.** 16-bit fixed point with halving at each
   stage loses about 3 dB of SNR every time N doubles: each stage adds rounding
   noise while the signal is scaled down. That's 49–68 dB here. The 64-bit float
   versions agree with NumPy to about 1e-12, which is roughly 240 dB. Fine for audio
   and radio, not for scientific computing.
8. **The bit-reversal is free in hardware.** The software versions spend a pass
   permuting the input. The Verilog writes each incoming sample to its
   bit-reversed address, which only means wiring the address bits in reverse order.

## How the hardware works

The base and pipelined cores ([`hdl/fft_core.v`](hdl/fft_core.v)):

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

### The banked cores ([`hdl/fft_core_banked.v`](hdl/fft_core_banked.v))

The base core can't start a butterfly before the previous one is written back, because
its one dual-port RAM needs both ports to read two operands and both to write two
results. The banked core splits the samples over **several RAMs** and starts a group of
**P butterflies every clock** (P = 1, 2 or 4 here, the parameter `LOGP`).

With P butterflies per clock, it needs 2P operands read and 2P results written per clock.
So there are B = 2P banks, each with one read port and one write port:

```
bank  = XOR of the address's (log₂P + 1)-bit digits        index = address >> (log₂P + 1)
```

For P = 1 that is plain address parity. In stage s, a group is P butterflies whose
addresses differ only in log₂P + 1 consecutive bits that include bit s (bit s is the
one separating each butterfly's two operands). Folding maps those bits one-to-one onto
the bank bits, so **a group's 2P operands always sit in 2P different banks**. Every
clock, each bank hands over one operand of a new group and takes one result of an older
group. [`banked_schedule()`](src/fourier/hardware.py) is the same schedule in Python.
The tests check that it is conflict-free and covers every butterfly exactly once,
for every N up to 4096 and every P up to 8.

Each of the P butterfly units has its own copy of the twiddle ROM, and runs the same
pipeline:

```
 gen ─► issue ─► fetch ─► multiply ─► round t=b·w ─► a ± t, halve, saturate ─► write back
 (addresses,     (B:1 bank   (4 DSPs)                                         (route back
  banks)          → unit)                                                       to banks)
```

* **P butterflies per clock**, so compute is N/(2P)·log₂N cycles, plus one idle clock
  before the unload.
* **Routing is one-hot.** Exactly one operand matches each bank, so every routing mux is
  an AND-OR of one-hot selects rather than a priority chain. The masks and shifts that
  depend only on the stage are registers that step with the stage counter. Both keep
  the address path short; together they cut the 4-unit core from about 7,200 to about
  6,000 LUTs and moved its critical path out of address generation.
* **Hazards.** A result lands 5 clocks after its group issues, so a read must never
  reach an address whose write is still in flight. Within a stage that can't happen,
  because every address is used once. Across a stage boundary,
  [`banked_drain()`](src/fourier/hardware.py) works out from the schedule how many
  idle clocks are needed: 5, 4 and 2 for the three smallest sizes of each core
  (N = 4P, 8P, 16P), and **none from N = 32P up**. The next stage starts by reading
  results that were written early in the previous one.
* **Checked, not assumed.** In simulation, one checker stops with `HAZARD` if any read
  meets an in-flight write, and another stops with `BANK CONFLICT` if two operands of a
  group share a bank. The tests show the first fires as soon as the drain is one clock
  too short, and the second as soon as the bank mapping is broken.

Number format: Q1.15. Each butterfly halves its outputs, so the core computes
FFT(x)/N and can never overflow as long as the inputs have magnitude ≤ 1.
Products are exact, and both shifts round half up. Outputs saturate.
[`fixed_point.py`](src/fourier/fixed_point.py) is the executable specification,
and the tests require the simulated Verilog to match it exactly.

## Layout

```
csrc/fft.c                    C FFT + in-C benchmark loop
hdl/butterfly.v               fixed-point butterfly, optional product / t registers (PIPELINE)
hdl/memories.v                dual-port RAM and ROM in block-RAM-inferable form
hdl/fft_core.v                control FSM + datapath (PIPELINE = 0 or 1)
hdl/fft_core_banked.v         2P banks, P butterflies per clock, hazard + bank checkers
hdl/tb_fft.v                  testbench: streams frames, counts cycles
src/fourier/dft.py            O(n²) DFT, the ground truth
src/fourier/fft.py            Python FFT (recursive + iterative)
src/fourier/c_fft.py          builds csrc/fft.c with GCC, ctypes binding
src/fourier/fixed_point.py    bit-exact model of the hardware
src/fourier/hardware.py       runs Icarus Verilog, Yosys and nextpnr from Python
src/fourier/bench.py          the benchmark that produced the tables above
tests/                        185 tests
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
  FPGA family or a different seed gives a different number. Between seeds, expect about
  1 MHz of variation for the base core and up to about 9 MHz for the banked ones
  (at N=1024: 95–104 MHz with one unit, 93–97 with two, 80–83 with four). The tables
  report the best of three seeds.
* **No physical board.** Nothing here has run on silicon. Cycle counts come from
  simulation, and the clock from static timing analysis after place-and-route.
* **Bit-exactness is proven for the Verilog source (RTL), not the synthesized netlist.**
  The synthesized netlist was not simulated, so this project relies on Yosys producing
  the same behaviour. That includes the `no_rw_check` block-RAM assumption explained
  in `hdl/memories.v`. The banked cores' checkers also run only in simulation.
  The hazard checker shows the schedule never reads an in-flight write. The RAM's own read-during-write
  behaviour is then irrelevant, but it is not modelled.
* **C is plain `-O2` scalar code**, written to match the other two versions. FFTW or
  NumPy (pocketfft) use SIMD and better algorithms, and are faster still.
* **CPU timings are noisy on this laptop.** Power management slows C by up to about 1.5×
  in some runs, even on mains power. The noise only ever adds time, so the benchmark
  reports the best of 10 rounds, taken before any FPGA tool heats the machine up. Even so,
  the fastest C seen was about 25% below this table at large N (see Results).
* **At most 4 butterfly units on this chip.** Each unit needs 4 multipliers; eight
  units would need 32, and the LFE5U-25F has 28.
* **Radix-2 only**: N must be a power of two (N ≥ 4, and N ≥ 4P for the banked cores).

## Next steps

* Eight butterfly units, the likely way past this C code. Either compute each complex
  product with 3 multipliers instead of 4 (24 for eight units, which fits), or use a
  larger ECP5.
* Wider I/O, or a second buffer so the next frame loads while this one computes. With
  four units, loading and unloading already take more than half of every frame.
* Split the add-and-saturate step, now the 4-unit core's critical path.
* Share each twiddle ROM between two units through its second port, halving the ROM
  block RAMs.
* A streaming R2SDF core that accepts one new sample every clock, to compare with the
  memory-based designs.
* Simulate the synthesized netlist against the same bit-exact tests.
* Run it on a real ECP5 board (for example a ULX3S or OrangeCrab).
