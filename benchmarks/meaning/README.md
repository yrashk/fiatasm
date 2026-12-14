# Whole-function measurements

[Language, tooling and reproducibility](../../docs/FUNCTIONS.md) ·
[Source programs](../../examples/meaning) · [Clang inputs](reference.c)

Run from the root after building `build/fiatm`.

```sh
python3 benchmarks/meaning/run.py --count 10000 --repeat 250000
python3 benchmarks/meaning/ports.py
```

The 2026-12-14 run used an Intel Xeon Platinum 8573C Linux VM,
GCC 14.2, Clang 19.1.7 -O2, QEMU user 10.0.13, Rust 1.85.1,
Node 24.22.3 and Python 3.12.14. The benchmark and its children were
pinned to one logical CPU. Other checks ran on separate logical CPUs.

## R12. Immediate and control-flow selection

The table compares R11 (813e740) with R12 on the same five functions.
Each revision ran three times on logical CPU 4 with 250,000 compilations
per function. Each cell for compilation time is the median across the
five per-function medians. The execution column is the geometric mean
of five ratios of per-function median call times to the corresponding
Clang times. Higher ratios mean slower execution. Only x64 ran natively.

| Target | Bytes R11 → R12 | Clang bytes | Emit R11 → R12 | R12 parse + emit | Time vs Clang R11 → R12 |
|---|---:|---:|---:|---:|---:|
| x64 | 334 → 204 | 218 | 93 → 89 ns | 1.11 µs | 1.61× → 1.56× |
| AArch64 | 208 → 172 | 172 | 114 → 100 ns | 1.13 µs | 1.17× → 1.17× |
| RV64IM | 216 → 180 | 204 | 118 → 89 ns | 1.18 µs | 1.00× → 1.02× |

The size reduction did not translate into a consistent runtime gain.
For example, x64 sum shrank from 65 to 22 bytes but took 10.17 ns per
call versus Clang's 3.30 ns. Timing varies between runs on this VM.
The historical R11 sample below used a single run.

R12 executed 10,000 random functions plus 463 directed cases per ISA.
The directed cases cover every immediate index, the first out-of-range
value, destructive register overlap, all six unsigned predicates,
distant edges, a zero divisor reached on a backedge and a jump with
a second predecessor. Each ISA also passed 5,120 Clang comparisons.
The harness rejects a total size at or above the R11 baseline.

## R11. Code generation and execution

The following sample covers GCD, unsigned clamp, a multiply and XOR mix,
a bounded summation loop and a six-argument expression under register
pressure. Each compiled without a fallback. The five examples are small
and selected by hand. They provide no estimate of replacement coverage
on a general compiler workload.

| Target | Median emission | Median parse + emission | Total bytes Fiat / Clang | Execution time Fiat / Clang |
|---|---:|---:|---:|---:|
| x64 native | 101 ns | 1.36 µs | 334 / 218 | 1.20× |
| AArch64 QEMU | 119 ns | 1.24 µs | 208 / 172 | 1.49× |
| RV64IM QEMU | 117 ns | 1.22 µs | 216 / 204 | 1.10× |

Emission includes assignment of physical registers, stack layout and
branch fixups. Each compilation figure is the median across the five
per-function averages from a repeated in-process C loop. Parsing includes
tokenization and validation of source in memory. File I/O, process
startup and offline pattern generation are excluded. Clang compiled all
five C functions in one process per ISA, taking 47, 56 and 115 ms
respectively including startup. Those totals do not measure LLVM's
in-process selection time.

Execution ratios are geometric means over five ratios of per-function
medians. Each median covers seven rounds of 65,536 calls, alternating
which implementation runs first. Both include the harness and use the
same inputs. Higher ratios mean slower Fiat execution. The two emulated
ratios cannot predict performance on real hardware. Clang optimizes the
sum loop and can use conditional moves for clamp. The current compiler
preserves the source control structure.

The differential runner executes one vector on each of 10,000 generated
functions and four boundary cases against the Python evaluator. It
separately compares 1,024 calls per named function against Clang. All
passed on each target. These tests cannot establish semantic equivalence
on all inputs.

## Interpreter costs

| Host | Parse + evaluate | Relative to C | CLI including startup |
|---|---:|---:|---:|
| C | 1.11 µs | 1.00× | 10.69 ms |
| C++ | 1.07 µs | 0.97× | 13.30 ms |
| Rust | 1.48 µs | 1.33× | 10.23 ms |
| TypeScript | 11.56 µs | 10.45× | 198.89 ms |
| Python | 47.55 µs | 43.01× | 70.14 ms |

Each column takes the median across the same five functions. The
in-process harness takes five samples per function, each with 10,000
iterations (1,000 in Python). It checks the result each iteration.
The CLI harness takes seven samples per function after a warmup, including
launcher and file overhead. C and C++ compile the same code. Small
differences between them are within the noise of this measurement.
Only the C compiler emits native instructions. The five rows compare
interpreters.

The Rust host here used Debian rustc 1.85.1 with the
`unsigned_is_multiple_of` library feature enabled for the existing Fiat
library. The standalone Rust timing harness runs on stable 1.85.1.
Use a Rust release with stable `is_multiple_of` (1.87 or newer) for
ordinary port builds.
