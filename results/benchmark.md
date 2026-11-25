### Latency per FFT

FPGA clock = measured maximum after place-and-route with nextpnr (Lattice LFE5U-25F, speed grade 6, best of 3 seeds). FPGA times are the compute phase only (data already in the core's memory).

| N | Python | C (-O2) | FPGA base | FPGA pipelined | FPGA banked ×1 | FPGA banked ×2 | FPGA banked ×4 | C vs Python | best FPGA vs C |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 36.00 µs | 0.45 µs | 10.27 µs @ 37.4 MHz | 10.00 µs @ 57.6 MHz | 1.81 µs @ 106.4 MHz | 0.93 µs @ 103.9 MHz | 0.63 µs @ 94.8 MHz | 79× faster | 1.4× slower |
| 128 | 78.20 µs | 0.91 µs | 24.40 µs @ 36.7 MHz | 23.42 µs @ 57.4 MHz | 4.33 µs @ 103.7 MHz | 2.22 µs @ 101.2 MHz | 1.20 µs @ 94.4 MHz | 86× faster | 1.3× slower |
| 256 | 173.80 µs | 2.84 µs | 55.67 µs @ 36.8 MHz | 53.68 µs @ 57.2 MHz | 9.66 µs @ 106.1 MHz | 5.24 µs @ 97.9 MHz | 2.93 µs @ 87.6 MHz | 61× faster | 1.0× slower |
| 512 | 396.20 µs | 5.75 µs | 124.70 µs @ 37.0 MHz | 121.84 µs @ 56.7 MHz | 21.76 µs @ 105.9 MHz | 11.91 µs @ 96.8 MHz | 6.41 µs @ 90.0 MHz | 69× faster | 1.1× slower |
| 1024 | 909.30 µs | 11.32 µs | 276.54 µs @ 37.0 MHz | 274.30 µs @ 56.0 MHz | 49.83 µs @ 102.8 MHz | 26.40 µs @ 97.0 MHz | 15.43 µs @ 83.0 MHz | 80× faster | 1.4× slower |
| 2048 | 2.02 ms | 22.68 µs | 616.64 µs @ 36.5 MHz | 596.53 µs @ 56.6 MHz | 110.10 µs @ 102.3 MHz | 59.40 µs @ 94.8 MHz | 32.98 µs @ 85.4 MHz | 89× faster | 1.5× slower |
| 4096 | 4.42 ms | 56.16 µs | 1.35 ms @ 36.5 MHz | 1.28 ms @ 57.7 MHz | 240.29 µs @ 102.3 MHz | 127.34 µs @ 96.5 MHz | 72.32 µs @ 85.0 MHz | 79× faster | 1.3× slower |

### Full frame: load + compute + unload

Every core takes one sample in and gives one out per clock, so loading and unloading
cost 2N + 1 clocks whatever the core. C's time is the FFT alone, as above.

| N | C (-O2) | FPGA base | FPGA pipelined | FPGA banked ×1 | FPGA banked ×2 | FPGA banked ×4 |
|---:|---:|---:|---:|---:|---:|---:|
| 64 | 0.45 µs | 13.72 µs (75% compute) | 12.24 µs (82% compute) | 3.03 µs (60% compute) | 2.18 µs (43% compute) | 1.99 µs (32% compute) |
| 128 | 0.91 µs | 31.40 µs (78% compute) | 27.90 µs (84% compute) | 6.81 µs (64% compute) | 4.76 µs (47% compute) | 3.92 µs (31% compute) |
| 256 | 2.84 µs | 69.61 µs (80% compute) | 62.64 µs (86% compute) | 14.50 µs (67% compute) | 10.48 µs (50% compute) | 8.79 µs (33% compute) |
| 512 | 5.75 µs | 152.43 µs (82% compute) | 139.91 µs (87% compute) | 31.43 µs (69% compute) | 22.50 µs (53% compute) | 17.81 µs (36% compute) |
| 1024 | 11.32 µs | 331.88 µs (83% compute) | 310.89 µs (88% compute) | 69.77 µs (71% compute) | 47.52 µs (56% compute) | 40.11 µs (38% compute) |
| 2048 | 22.68 µs | 728.78 µs (85% compute) | 668.85 µs (89% compute) | 150.15 µs (73% compute) | 102.60 µs (58% compute) | 80.94 µs (41% compute) |
| 4096 | 56.16 µs | 1.57 ms (86% compute) | 1.42 ms (90% compute) | 320.39 µs (75% compute) | 212.23 µs (60% compute) | 168.74 µs (43% compute) |

### Time per butterfly

| N | C | FPGA base (2 clocks) | FPGA pipelined (3 clocks) | FPGA banked ×1 (1 clock) | FPGA banked ×2 (1/2 clock) | FPGA banked ×4 (1/4 clock) |
|---:|---:|---:|---:|---:|---:|---:|
| 64 | 2.36 ns | 53.5 ns | 52.1 ns | 9.4 ns | 4.9 ns | 3.3 ns |
| 128 | 2.04 ns | 54.5 ns | 52.3 ns | 9.7 ns | 5.0 ns | 2.7 ns |
| 256 | 2.77 ns | 54.4 ns | 52.4 ns | 9.4 ns | 5.1 ns | 2.9 ns |
| 512 | 2.50 ns | 54.1 ns | 52.9 ns | 9.4 ns | 5.2 ns | 2.8 ns |
| 1024 | 2.21 ns | 54.0 ns | 53.6 ns | 9.7 ns | 5.2 ns | 3.0 ns |
| 2048 | 2.01 ns | 54.7 ns | 53.0 ns | 9.8 ns | 5.3 ns | 2.9 ns |
| 4096 | 2.28 ns | 54.8 ns | 52.0 ns | 9.8 ns | 5.2 ns | 2.9 ns |

### FPGA clock cycles (from Icarus Verilog simulation)

| N | load | compute (base) | compute (pipelined) | compute (banked ×1) | compute (banked ×2) | compute (banked ×4) | unload |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 64 | 384 | 576 | 193 | 97 | 60 | 65 |
| 128 | 128 | 896 | 1344 | 449 | 225 | 113 | 129 |
| 256 | 256 | 2048 | 3072 | 1025 | 513 | 257 | 257 |
| 512 | 512 | 4608 | 6912 | 2305 | 1153 | 577 | 513 |
| 1024 | 1024 | 10240 | 15360 | 5121 | 2561 | 1281 | 1025 |
| 2048 | 2048 | 22528 | 33792 | 11265 | 5633 | 2817 | 2049 |
| 4096 | 4096 | 49152 | 73728 | 24577 | 12289 | 6145 | 4097 |

### FPGA resources (Yosys, Lattice ECP5)

An LFE5U-25F has 24,288 LUTs, 24,288 flip-flops, 56 block RAMs and 28 multipliers.

| N | core | LUTs | flip-flops | block RAM (18 Kbit) | DSP multipliers |
|---:|---|---:|---:|---:|---:|
| 64 | base | 746 | 52 | 2 | 4 |
| 64 | pipelined | 733 | 181 | 2 | 4 |
| 64 | banked ×1 | 1146 | 617 | 0 | 4 |
| 64 | banked ×2 | 2342 | 1223 | 0 | 8 |
| 64 | banked ×4 | 6053 | 2538 | 0 | 16 |
| 128 | base | 807 | 54 | 2 | 4 |
| 128 | pipelined | 790 | 183 | 2 | 4 |
| 128 | banked ×1 | 950 | 570 | 2 | 4 |
| 128 | banked ×2 | 2807 | 1255 | 0 | 8 |
| 128 | banked ×4 | 6397 | 2597 | 0 | 16 |
| 256 | base | 700 | 25 | 3 | 4 |
| 256 | pipelined | 700 | 154 | 3 | 4 |
| 256 | banked ×1 | 862 | 557 | 3 | 4 |
| 256 | banked ×2 | 2120 | 1097 | 6 | 8 |
| 256 | banked ×4 | 6760 | 2530 | 4 | 16 |
| 512 | base | 733 | 27 | 3 | 4 |
| 512 | pipelined | 706 | 156 | 3 | 4 |
| 512 | banked ×1 | 886 | 574 | 3 | 4 |
| 512 | banked ×2 | 2162 | 1129 | 6 | 8 |
| 512 | banked ×4 | 5850 | 2333 | 12 | 16 |
| 1024 | base | 746 | 29 | 3 | 4 |
| 1024 | pipelined | 730 | 158 | 3 | 4 |
| 1024 | banked ×1 | 909 | 591 | 3 | 4 |
| 1024 | banked ×2 | 2214 | 1161 | 6 | 8 |
| 1024 | banked ×4 | 5975 | 2392 | 12 | 16 |
| 2048 | base | 766 | 31 | 6 | 4 |
| 2048 | pipelined | 750 | 160 | 6 | 4 |
| 2048 | banked ×1 | 928 | 608 | 6 | 4 |
| 2048 | banked ×2 | 2263 | 1193 | 8 | 8 |
| 2048 | banked ×4 | 6121 | 2451 | 16 | 16 |
| 4096 | base | 783 | 33 | 12 | 4 |
| 4096 | pipelined | 768 | 162 | 12 | 4 |
| 4096 | banked ×1 | 952 | 625 | 12 | 4 |
| 4096 | banked ×2 | 2304 | 1225 | 16 | 8 |
| 4096 | banked ×4 | 6260 | 2510 | 24 | 16 |
