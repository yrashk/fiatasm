# Wasm x86-64 measurements

These are exploratory results from a shared Intel Xeon Platinum 8573C
running Linux. Other repository checks were active. Scheduling and CPU
frequency varied, so compare engines within each run. Each section links the
raw samples for that experiment. Fiat uses the default C99 `-O2` build.
Wasmtime 36.0.0 uses Cranelift's speed setting.

## Clang workloads and the Wasm assembler

[The Clang measurements](clang-x64-7186acf.json) compare `1d236b0` with
`7186acf` and Wasmtime 36.0.0 (Cranelift speed). Keeping integer operands
in registers within basic blocks improved the geometric mean across
the first five rows by **2.68×**. The new build still took **1.84×**
Wasmtime's time on those workloads. The largest remaining relative gaps
were on short functions, where the call and loop overhead weigh heavily.

The table gives median thread CPU ns per call over 21 timed batches
on CPU 2. Ratios divide the medians. The raw file also reports medians
of the paired ratios, median absolute deviations and wall times.

| Clang export | Previous Fiat | New Fiat | Wasmtime | Previous / new | New / Wasmtime |
|---|---:|---:|---:|---:|---:|
| `string_search` | 2,726.83 | 942.73 | 483.87 | 2.89× | 1.95× |
| `sort` | 5,974.85 | 2,076.46 | 1,220.29 | 2.88× | 1.70× |
| `djb2` | 4,634.24 | 1,829.05 | 616.71 | 2.53× | 2.97× |
| `adler32` | 4,772.81 | 1,194.02 | 737.87 | 4.00× | 1.62× |
| `interpreter` | 5,945.85 | 3,642.36 | 2,742.45 | 1.63× | 1.33× |
| `mul_add64` | 44.34 | 22.00 | 2.93 | 2.02× | 7.51× |
| `gcd` | 513.73 | 378.67 | 271.04 | 1.36× | 1.40× |
| `sum` | 52.46 | 19.73 | 7.13 | 2.66× | 2.77× |
| `popcnt` | 36.14 | 27.99 | 2.41 | 1.29× | 11.60× |
| `quotient` | 68.98 | 38.64 | 5.50 | 1.79× | 7.02× |
| `minimum64` | 70.31 | 45.10 | 5.43 | 1.56× | 8.31× |

Clang 18.1.8 compiled the C sources for wasm32 at `-O2`. A second
translation unit loops over 10,000 seeded inputs. The driver checks that
the original Wasm function bodies are byte-identical after linking the
wrapper. The six scalar functions repeat the batch 16 times. Each engine
runs three warmups before timing. The first engine rotates after each
sample. Every batch checks all output words against Node 24.22.3.
Timing includes one call from the host and the guest loop, calls and
buffer accesses. Compilation, instantiation, input setup and verification
are outside the timer. There was concurrent work elsewhere on the host.

The assembler's standalone `_start` entry shrank from 27,417 to 9,216
bytes. Its 46-way dispatch now uses a checked jump table. The original
five standalone Clang entries shrank from 2,831 to 993 bytes for string
search, 6,144 to 1,770 for sort, 3,149 to 1,215 for djb2, 4,804 to
1,504 for Adler-32 and 3,052 to 1,101 for the interpreter. The benchmark
JSON reports sizes for the batch entries including callees.

### Assembling the x64 compiler with fiat.wasm

The [sequential comparison](selfhost-paired.json) ran the same
`build/fiat.wasm` under each JIT on logical CPU 3. Each run read
`src/fiat-x64.fi` through the same Python device implementation. All
nine outputs matched the native assembler's 32,472 bytes. The order
rotated over three rounds. The execution timer includes guest startup,
device callbacks and source reads. It excludes compilation, instantiation,
verification and teardown.

| Engine | Execution CPU seconds by round | Median CPU s | Median wall s | Median compile CPU s |
|---|---|---:|---:|---:|
| Previous Fiat | 144.20, 101.24, 145.81 | 144.20 | 147.56 | 0.977 |
| New Fiat | 41.25, 40.60, 79.54 | 41.25 | 42.42 | 0.420 |
| Wasmtime | 24.43, 25.33, 23.79 | 24.43 | 24.82 | 0.007 |

The ratio of median execution times was **3.50×** in favor of the new
Fiat compiler. It still used **1.69×** Wasmtime's CPU time. Each round
had the same ranking, but the third optimized run took nearly twice
as long as the first. The magnitude of the speedup is less certain
than the ordering. Earlier overlapping pilot runs for [previous Fiat](selfhost-baseline.json),
[new Fiat](selfhost-optimized.json) and [Wasmtime](selfhost-wasmtime.json)
are included separately. They do not contribute to this table.

### Reproduce the program measurements

Use Linux x86-64, Clang and wasm-ld 18, Node and Python package
`wasmtime==36.0.0`. Choose an available logical CPU if 2 or 3 is unavailable.

```sh
base=$(mktemp -d)
git archive 1d236b0 Makefile tools src include lib seed | tar -x -C "$base"
make -C "$base" build/libfiatwasm.so
make build/libfiatwasm.so build/fiat.wasm build/fiat-x64
python3 spikes/wasm_clang_bench.py --baseline "$base/build/libfiatwasm.so" \
    --cpu 2 --samples 21 --output build/clang-bench.json
taskset -c 3 python3 spikes/wasm_selfhost_bench.py \
    --baseline "$base/build/libfiatwasm.so" --library build/libfiatwasm.so \
    --revision "$(git rev-parse HEAD)" --samples 3 --output build/selfhost-bench.json
```

## Register-resident loops

[The three-way run](x64-register-loops.json) compares the previous
compiler (`2a5f417`), the register rules (`000dde2`) and Wasmtime 36.0.0.
Each workload had 30 samples of five million iterations per engine on
logical CPU 4. Each sample rotated the execution order and checked every
result. The table gives medians except for the sample standard deviation.
Times are thread CPU times in this table. The JSON also records all wall
times and cold-start measurements.

| Workload | Runtime | Compile ms | Warm ns/iteration | Warm SD ns | Function bytes |
|---|---|---:|---:|---:|---:|
| Sum | Previous Fiat | 72.59 | 5.819 | 3.679 | 416 |
| Sum | Register Fiat | 53.33 | 1.634 | 0.859 | 105 |
| Sum | Wasmtime | 1.33 | 0.859 | 0.304 | 35 |
| Memory | Previous Fiat | 100.34 | 14.503 | 5.395 | 856 |
| Memory | Register Fiat | 56.67 | 4.298 | 2.554 | 264 |
| Memory | Wasmtime | 2.75 | 5.809 | 2.399 | 85 |

Keeping seven or fewer i32 values in registers cut median iteration time
by a factor of 3.56 for sum and 3.37 for memory. Wasmtime won 25 of
30 paired sum samples. Fiat won 23 of 30 memory samples. Dispersion was
high and other tests were running on this machine. These numbers describe
two small loops. Functions with calls, more live slots or unsupported
operations still use the ordinary stack rules. Fiat sizes include the
slot adapter. Wasmtime sizes exclude 177 bytes of trampolines per module.

To reproduce the three-way run, build the baseline in a separate
directory and pass its shared library to the current benchmark.

```sh
base=$(mktemp -d)
git archive 2a5f417 Makefile tools src include lib seed | tar -x -C "$base"
make -C "$base" build/libfiatwasm.so
make build/libfiatwasm.so
taskset -c 4 python3 spikes/wasm_runtime_bench.py --iterations 5000000 --samples 30 \
    --baseline "$base/build/libfiatwasm.so" --output build/register-loops.json
```

## Two JITs

[First runtime run](x64-runtime.json) at revision `05c088b`.

Both runtimes compiled the same validated Wasm bytes for each workload.
Each sample used a fresh module and instance. A checked call ran a million
iterations of a sum or a sum through a 16,384-word ring. The order
alternated over 16 paired samples. Cold time includes compilation,
instantiation and the first call. Warm time follows one more untimed call.
The engine and shared library were already loaded.

| Loop | Engine | Compile ms | Instantiate µs | First call ms | Cold ms | Warm ns/iteration | Warm million iterations/s |
|---|---|---:|---:|---:|---:|---:|---:|
| Sum | Fiat | 110.15 | 30.6 | 10.79 | 121.10 | 11.35 | 88.1 |
| Sum | Wasmtime | 2.56 | 178.3 | 2.01 | 4.95 | 0.78 | 1,286.5 |
| Memory | Fiat | 174.07 | 42.4 | 30.46 | 209.33 | 29.85 | 33.5 |
| Memory | Wasmtime | 3.58 | 239.9 | 7.84 | 11.91 | 6.80 | 147.0 |

Each column reports its own wall-time median. The raw report also gives
thread CPU time, means, sample variances and standard deviations. For
example, warm sum standard deviations were 2.66 ns for Fiat and 1.07 ns
for Wasmtime. Wasmtime compiled and ran both loops faster. Its
instantiation measurement includes creating the Store and looking up the
export. Fiat compiles one named export and times instance creation alone.

Fiat emitted 408 and 848 bytes including the entry adapter. Wasmtime's
function symbols occupy 35 and 85 bytes respectively, with 177 bytes of
trampolines in each artifact. Serialized module size also includes
metadata and padding. These sizes measure different packaging choices.

## Native JIT revision

[Revision e2fc840](x64-runtime-e2fc840.json) used the same workloads,
configuration and sample count on logical CPU 2. The full repository
and Wasm checks were sharing the machine. These medians include both
wall time and thread CPU time for the warm loop. Compare engines
within this run. CPU contention differed between runs.

| Workload | Runtime | Compile ms | Instance µs | First call ms | Cold total ms | Warm wall ns/iteration | Warm CPU ns/iteration | Wall M iterations/s |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Sum | Fiat | 394.81 | 37.0 | 25.95 | 418.59 | 24.99 | 12.52 | 40.0 |
| Sum | Wasmtime | 7.25 | 213.9 | 0.88 | 10.95 | 2.47 | 1.45 | 404.5 |
| Memory | Fiat | 219.06 | 55.1 | 49.65 | 254.61 | 53.28 | 32.12 | 18.8 |
| Memory | Wasmtime | 3.95 | 397.7 | 8.65 | 14.89 | 7.82 | 6.08 | 128.0 |

Fiat emitted 416 and 856 bytes. Wasmtime's function and trampoline sizes
were unchanged. Compilation dominated Fiat's cold time. Median thread
CPU times for compilation were 158.65 and 161.27 ms for Fiat versus 3.26
and 3.53 ms for Wasmtime. Fiat still spent more CPU time per iteration
after amortizing compilation across calls.

## Direct x64 experiment

[Raw samples and synthesized expressions](x64-direct.txt) from `5691f38`
compare the same slot ABI on 10,081 Node-checked input pairs per function.
Each sample made 2,580,736 native calls. Times below are medians of 15
thread CPU measurements. The direct sizes include a 29-byte adapter.

| Function | Lira bytes | Direct bytes | Lira ns/call | Direct ns/call |
|---|---:|---:|---:|---:|
| mul_add64 | 151 | 41 | 13.02 | 8.59 |
| mix | 212 | 55 | 15.59 | 7.90 |

A [repeat with the e2fc840 engine](x64-direct-e2fc840.txt) kept the
same sizes. Median Lira and direct times were 11.73 and 7.82 ns for
mul_add64, then 17.62 and 8.53 ns for mix. Both direct functions were
smaller and faster in both runs. Neither exercises memory,
traps or control flow. Keep this selector separate until the proofs and
measurements cover those cases and account for synthesis cost.

## Reproduce

From the repository root, install Python package `wasmtime==36.0.0` and
use an available CPU in place of 2 if necessary.

```sh
make build/libfiatwasm.so build/fiat build/fiat0 build/fiatm
taskset -c 2 python3 spikes/wasm_runtime_bench.py --output build/runtime.json
python3 spikes/wasm_direct_proof.py
taskset -c 2 python3 spikes/wasm_direct_check.py --bench
```
