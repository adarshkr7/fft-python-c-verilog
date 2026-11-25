### Latency per FFT

FPGA clock = measured maximum after place-and-route with nextpnr (Lattice LFE5U-25F, speed grade 6, best of 3 seeds). FPGA times are the compute phase only (data already in block RAM).

| N | Python | C (-O2) | FPGA base | FPGA pipelined | C vs Python | best FPGA vs C |
|---:|---:|---:|---:|---:|---:|---:|
| 64 | 36.80 µs | 0.47 µs | 10.01 µs @ 38.3 MHz | 9.92 µs @ 58.0 MHz | 79× faster | 21.2× slower |
| 128 | 82.50 µs | 0.94 µs | 24.07 µs @ 37.2 MHz | 23.11 µs @ 58.2 MHz | 88× faster | 24.6× slower |
| 256 | 175.00 µs | 1.92 µs | 55.38 µs @ 37.0 MHz | 53.55 µs @ 57.4 MHz | 91× faster | 28.0× slower |
| 512 | 409.30 µs | 3.98 µs | 123.38 µs @ 37.3 MHz | 119.05 µs @ 58.1 MHz | 103× faster | 29.9× slower |
| 1024 | 939.40 µs | 8.32 µs | 283.60 µs @ 36.1 MHz | 268.83 µs @ 57.1 MHz | 113× faster | 32.3× slower |
| 2048 | 2.04 ms | 17.88 µs | 601.20 µs @ 37.5 MHz | 578.99 µs @ 58.4 MHz | 114× faster | 32.4× slower |
| 4096 | 4.64 ms | 40.52 µs | 1.35 ms @ 36.4 MHz | 1.28 ms @ 57.8 MHz | 115× faster | 31.5× slower |

### Time per butterfly

| N | C | FPGA base (2 clocks) | FPGA pipelined (3 clocks) |
|---:|---:|---:|---:|
| 64 | 2.44 ns | 52.2 ns | 51.7 ns |
| 128 | 2.10 ns | 53.7 ns | 51.6 ns |
| 256 | 1.87 ns | 54.1 ns | 52.3 ns |
| 512 | 1.73 ns | 53.5 ns | 51.7 ns |
| 1024 | 1.63 ns | 55.4 ns | 52.5 ns |
| 2048 | 1.59 ns | 53.4 ns | 51.4 ns |
| 4096 | 1.65 ns | 54.9 ns | 51.9 ns |

### FPGA clock cycles (from Icarus Verilog simulation)

| N | load | compute (base) | compute (pipelined) | unload |
|---:|---:|---:|---:|---:|
| 64 | 64 | 384 | 576 | 65 |
| 128 | 128 | 896 | 1344 | 129 |
| 256 | 256 | 2048 | 3072 | 257 |
| 512 | 512 | 4608 | 6912 | 513 |
| 1024 | 1024 | 10240 | 15360 | 1025 |
| 2048 | 2048 | 22528 | 33792 | 2049 |
| 4096 | 4096 | 49152 | 73728 | 4097 |

### FPGA resources (Yosys, Lattice ECP5): base / pipelined

| N | LUTs | flip-flops | block RAM (18 Kbit) | DSP multipliers |
|---:|---:|---:|---:|---:|
| 64 | 746 / 734 | 52 / 181 | 2 / 2 | 4 / 4 |
| 128 | 804 / 803 | 54 / 183 | 2 / 2 | 4 / 4 |
| 256 | 700 / 701 | 25 / 154 | 3 / 3 | 4 / 4 |
| 512 | 735 / 723 | 27 / 156 | 3 / 3 | 4 / 4 |
| 1024 | 715 / 744 | 29 / 158 | 3 / 3 | 4 / 4 |
| 2048 | 752 / 767 | 31 / 160 | 6 / 6 | 4 / 4 |
| 4096 | 764 / 782 | 33 / 162 | 12 / 12 | 4 / 4 |
