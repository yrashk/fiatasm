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

## R13. Conditional choices, fused arithmetic and register allocation

Local base 357e146 includes the cost annotations. The rebased R12 tree
matches 97cdbaf. R13 keeps the five original functions and adds four
conditional choices, three arithmetic expressions and five countdown loops.
No source loop was replaced by a formula. These are small hand-written
functions. The separate XXH64 run below measures a complete fixed-key workload.

Run `python3 benchmarks/meaning/run.py --count 100 --repeat 100000` three
times per revision. For the baseline, copy the R13 benchmark and example
directories into the R12 checkout, retaining R12's compiler. The table uses
the CPU 4 setup above and the median for each function across three runs.
Emit and parse-plus-emit are medians of the 17 function medians. Code size
is the sum of symbol lengths excluding padding. Runtime is the geometric
mean of the 17 individual median-time ratios. The dispatch now indexes a
pair of typed function pointers on both sides. A conditional between two
direct calls had introduced an extra taken branch on one side. Generated
functions start at 32-byte boundaries. Compare the two rows of a target
within this experiment, since the historical five-function harness differs.

| Target | Revision | Emit ns | Parse + emit µs | Bytes / Clang | All 17 | Original 5 | Original except sum |
|---|---|---:|---:|---:|---:|---:|---:|
| x64 native | R12 | 90.8 | 1.138 | 433 / 643 | 1.991× | 1.333× | 1.095× |
| x64 native | R13 | 108.5 | 1.167 | 338 / 643 | 1.684× | 1.124× | 0.862× |
| AArch64 QEMU | R12 | 85.4 | 1.113 | 424 / 540 | 1.175× | 1.108× | 1.040× |
| AArch64 QEMU | R13 | 104.0 | 1.141 | 380 / 540 | 1.104× | 1.055× | 1.031× |
| RV64IM QEMU | R12 | 87.3 | 1.172 | 416 / 480 | 1.195× | 1.012× | 0.941× |
| RV64IM QEMU | R13 | 90.4 | 1.174 | 416 / 480 | 1.177× | 1.034× | 0.994× |

A sensitivity check alternated R13 and R12 five times on CPU 3, running
only x64 while other checks ran. The four-function ratio was 0.999×
versus R12's 1.074×. With sum it was 1.169× versus 1.260×. On all 17 it
was 1.735× versus 1.967×. Dropping only sum from all 17 left 1.710×
(1.617× in the main run). The added loops dominate that gap. On the
alternating runs clamp measured 0.91× and mix 1.08×. Treat the original
four as close to parity given the variation on this VM. Median x64
emission rose to 163.6 ns on CPU 3. Even on CPU 4, pressure took 228.5 ns.
The 150 ns target holds for the main medians only.

On x64 clamp uses two conditional moves and shrinks from 24 to 18 bytes.
Mix removes four copies and shrinks from 40 to 28. Pressure uses r10 and
loses its frame, shrinking from 87 to 51. GCD still divides at 64 bits.
The 22-byte sum loop is unchanged. AArch64 mac and msub each use eight
bytes including the return. RV64IM keeps its existing branches.

The larger correctness run used `--count 10000 --repeat 0`. Each target
passed 11,002 Python comparisons and 17,408 Clang comparisons. Flipping
the x64 equality select to inequality in a disposable copy caused the
aliasing diamond test to fail. These execution checks leave whole-compiler equivalence unproved.

### Fixed-key XXH64 on native x64

Run `python3 benchmarks/meaning/xxh64.py` on Linux with GCC, Clang, GNU
nm and libxxhash.so.0 installed. Three directly emitted functions take
a seed and one to three little-endian words. Each computes the complete
XXH64 result including the final avalanche. A GCC driver passes already
loaded words, compares each function and its Clang counterpart with
libxxhash on 4,096 inputs, then times batches of three independent hashes.
LLVM compiles only the competing functions. The benchmark excludes
variable-length input handling, streaming, and arbitrary memory access.

| Key | R13 bytes | Clang bytes | Emit ns | Parse + emit µs |
|---|---:|---:|---:|---:|
| 8 bytes | 121 | 135 | 772 | 5.43 |
| 16 bytes | 150 | 171 | 872 | 8.39 |
| 24 bytes | 219 | 207 | 1037 | 11.91 |

The three-run median was 11.45 ns per batch versus 13.16 ns for Clang
-O2. The individual R13 medians were 10.85, 11.45 and 13.49 ns. The
Clang medians were 13.16, 12.72 and 15.05 ns. Each run alternated order
over 11 trials of 524,288 batches. The CLI took 6.49 ms for three fiatm
processes producing raw code versus 57.51 ms for one Clang process
producing an object. Both include startup. The output formats and
front ends differ. In-process emission still exceeds 150 ns on these
longer functions. Paired shift selection cut the aggregate from 921 to
657 bytes. Reusing constants and targeting shift destinations directly
reduced it to 490 bytes versus Clang's 513.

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
