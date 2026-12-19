# R10. Selecting instructions during register allocation

The standalone C++20 emitter covers the 22,259 numbered i64 operations
from [R9](../emit/README.md). It emitted and ran 8,953 slices from 27
modules per architecture. LLVM compiled the same slices independently.
Both sides were required to write every intermediate to its own slot.
This contract permits exact comparisons and limits optimization. A
standalone slice is a callable function over an array. It does not
implement the original program's control flow, memory or calling
convention. See the [whole-function roadmap](ROADMAP.md).

## Results

First and repeat times are arithmetic means across seven fresh processes
in ns per eligible slice. Every process emitted identical bytes. The
timer includes SSA slot checks, last-use computation, register assignment,
template selection, literal construction, all loads and stores, and the
return. It starts with dense nodes and a loaded target table. Parsing,
offline table construction, process startup and executable memory
management are excluded. The repeated pass visits at least one million
slices per process. These are throughput measurements on one shared host.

| Target | Slices | Operations | First ns | Repeat ns | R9 bytes | R10 bytes | LLVM bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| RV64 | 2,750 | 8,071 | 339 | 396 | 159,776 | 124,488 | 108,432 |
| AArch64 | 2,787 | 6,605 | 330 | 292 | 123,136 | 98,752 | 84,648 |
| x86-64 | 3,416 | 7,583 | 291 | 259 | 125,941 | 101,003 | 88,047 |

Total function bytes exclude alignment padding. R10 shrank the R9 slot
emitter's code by 19.8–22.1%. It still exceeded LLVM by 14.7–16.7%.
R9's separate LLVM-allocated whole-module numbers use a different
denominator and cannot be compared to this table.

### Where the savings came from

The experiment keeps a fixed bank of four caller-saved registers and
reserves the ABI argument register for the slot pointer. Every value
has a backing slot, so dropping a register never needs a spill store.
A later use can reload it. The allocator first reclaims dead registers,
then cached literals, then the value with the latest last use. It
protects both inputs until the operation executes.

| Target | Fixed choices with allocation | Also retain literals | Also select during allocation |
|---|---:|---:|---:|
| RV64 | 129,196 | 124,488 | 124,488 |
| AArch64 | 99,872 | 98,752 | 98,752 |
| x86-64 | 102,196 | 101,099 | 101,003 |

Register residency explains most of the improvement. The final step
changed 24 x64 slices and saved another 96 bytes. It produced identical
bytes to the literal-cache variant on both other ISAs. The corpus does
not establish a general advantage for joint selection.

The training input is the frozen R9 database. Offline, prepare.py uses
the checked register roles and destructive ties, enumerates all bindings
in this bank, and asks Z3 whether exchanging the two inputs preserves
the symbolic expression. Only UNSAT enables a swap. LLVM MC assembles
the template variants and ABI stubs offline. The bank and ABI are explicit
target choices. The allocator is a hand-written policy over these
semantics-derived choices. It does not infer an ABI from instructions.

Online, the allocator asks whether a tied source already resides in a
register and remains live. If it does, it tries to consume a dead
commutable operand or use the alternate R9 template. Cached literals can
directly satisfy an input. A missing immediate form invokes R9's native
literal constructor and a register form. There is no assembler, solver
or LLVM dependency at runtime.

## Execution under the same contract

The harness embeds exact emitted bytes using incbin and links them with
Clang 19 -O2 functions compiled from equivalent LLVM IR, with loop and
SLP vectorization disabled. The LLVM reference may optimize scalar
instructions freely. RV64 uses G, Zba, Zbb and Zbs without compressed
instructions. x64 enables BMI. All live-ins are initialized in the slot
array. Every output and unchanged input is compared against an independent
source evaluator on four edge patterns and eight seeded random inputs.

All 537,180 function checks per validation run passed across LLVM,
the R9 slot path and the three R10 variants. The five variants execute
in rotating and reversed order. Timings cover indirect calls, memory
traffic and the emitted code, with setup and checking outside the timer.
The statistic is the median paired change in process CPU time across
90 pairs per architecture. Each of three runs contributes 30 pairs.
The first run uses 100 sweeps per native sample and eight under QEMU.
The others use 500 and 24 respectively.

| Target | R9 | Fixed | Cached | Joint | Joint faster than LLVM |
|---|---:|---:|---:|---:|---:|
| Native x64 | +4.55% | −2.48% | +1.98% | −1.21% | 51/90 |
| QEMU A64 | −1.46% | −11.70% | −13.90% | −15.58% | 68/90 |
| QEMU RV64 | −3.40% | −12.13% | −14.17% | −13.72% | 59/90 |

Native joint medians were −6.8%, +0.8% and −0.6%. There is no reliable
native speedup. Identical cached and joint bytes on RV64 and A64 gave
different timings. Layout and emulator effects matter. These results
do not estimate physical RV64 or AArch64 latency.

## Standalone use

From the unpacked R10 bundle on Linux with a C++20 compiler, run

```sh
F=spikes/select/alloc/fused
c++ -std=c++20 -O3 -Ievidence/x64 "$F/fused.cpp" -o selector
printf '2\n2 9 0 -1 2\n15 0 2 1 3\n' | ./selector --emit evidence/x64/hybrid.table > example.bin
python3 "$F/replay.py" evidence
```

The example computes slot 2 as slot 0 plus 9, then slot 3 as slot 2 XOR
slot 1. Output is a raw function body for void(uint64_t *slots), with
the platform's first integer argument register. Use only trusted tables
and allocate all referenced slots. Select size.table, cost.table or
hybrid.table for the matching target. The main benchmark uses hybrid.
To embed in a single C++ translation unit, include backend.hpp, construct
Compiler once from the table stream, and call emit with a Buf and a span
of Node values. The caller owns the buffer and its bytes.

The input is a node count followed by kind, signed literal, left slot,
right slot, destination slot. Kinds equal 3 times the zero-based index
in add, sub, mul, and, or, xor, shl, lshr, ashr plus 0 for two slots, 1 for
a left literal or 2 for a right literal. Use −1 at the literal position.
Use literal zero for two slots. Shifts require a right literal in 0–63.
Each destination must be new. Slots are numbered 0–255.

## Full experiment

Use the [R9 setup](../emit/README.md#reproduce) and R7 corpus. Set FROZEN
to the R9 evidence directory, then run bash spikes/select/alloc/fused/bench.sh
from the checkout root with a fresh build/r10. The recorded run used LLD
and static cross startup objects and pinned measurement to CPU 1. The
script uses the installed cross GCC drivers. The R10 bundle includes the
precomputed requests, exact byte streams, reference IR, vectors, output
hashes and raw execution timings. replay.py needs only Python and a C++20
compiler to verify emission. Executing the cross-target code also requires
the target libraries and QEMU.
