# Selecting multi-instruction programs (#150)

Can we find and reuse sequences of instructions without writing target-specific
identities? The search found 2,722 register-parameterized sequences. A simple
estimate of register pressure left 198 matches on held-out code. Only eight
replaced three source operations with two target instructions. The native
runtime results give no evidence of a consistent speedup.

## Discovery

The inputs are numbered Clang i64 operations and the existing Fiat libraries.
The source grammar, search depth and costs are supplied. The learner has no
algebraic rewrite rules, target idioms or hand-picked constants for these
workloads.

1. Train the [single-instruction miner](../README.md) on SQLite, huf_compress.c
   and zstd_double_fast.c. LZ4 moved out of training for this experiment.
   Keep the individual SMT-checked accumulator or three-address forms,
   including their operand ties. These form a vocabulary of 34 RV64, 34 A64
   and 38 x64 instructions.
2. Collect cuts of two through five operations and at most three external
   register occurrences. In cuts of at most three operations, vary one literal
   over the literals in the vocabulary. Register arguments are free. Each
   resulting immediate is concrete and separately checked.
3. In discover.py enumerate ordered pairs from the vocabulary. Operands can
   reuse any input or the preceding result. Introduce inputs in order of first
   use, indexing source signatures under all input permutations. Join results
   on one probe, reject mismatches on six more, and keep a program only on
   Z3 UNSAT for the 64-bit equality miter. Extend pairs that improved a match
   by one more instruction, allowing earlier results as inputs. The search
   favors fewer instructions, then fewer external destructive ties, then
   enumeration order. This restricted frontier misses some triples.
4. The cover pass indexes a rule by root and both operand heads, with a
   small hash for literals. It rechecks every operand and literal on lookup.
   Dynamic programming compares each match with the best cover of its
   children. A shared definition ends a cut. LLVM handles the remaining IR.
5. Each step becomes an inline assembly expression with an independent SSA
   result. LLVM allocates registers and may insert copies, reschedule or
   delete unused operations. We compare the result with LLVM compiling the
   same input and features without any injected instructions.

For example, a held-out x64 deflate.c expression added 4 to a value and
then added two registers. Search found two LEAs with displacement 2 each.
The two displacements were discovered by composition. Whether this improves
the code depends on LLVM's own address selection.

The neutral policy charges four units per source operation and per target
instruction. The priced policy also charges one per already available value
needed after a step, two for destructive use of an input needed again, and
two for each distinct tied external argument without a private producer.
Equal scores favor more covered nodes. These are estimates. They omit measured
spill or latency costs. Both policies use the same rules, with no forced
single-instruction replacements.

## Held-out results

Each target compiled 27 translation units from xxHash, LZ4, zlib, Lua,
bzip2, Zstandard and Fiat. Three Zstandard files are held out by file within
a training project. Other projects are held out by project. Results include
unchanged modules. An eligible block contains a supported i64 operation.

| Target | Rules, two / three steps | Eligible / all blocks | Priced sites / neutral sites | Priced source ops / eligible | Warm ns per eligible block |
|---|---:|---:|---:|---:|---:|
| RV64 | 635 / 264 | 2750 / 13713 | 54 / 717 | 112 / 8071 | 143 |
| A64 | 601 / 253 | 2787 / 13790 | 76 / 243 | 157 / 6605 | 58 |
| x64 | 723 / 246 | 3416 / 15620 | 68 / 277 | 140 / 7583 | 115 |

Warm timing covers about a million C++ selections per target on
parsed forests, excluding mining, IR ingestion, preparing cuts, rendering,
register allocation and machine-code emission.

| Target | LLVM .text bytes | Neutral | Priced | Priced vs LLVM |
|---|---:|---:|---:|---:|
| RV64 | 387572 | 388332 | 387634 | +0.016% |
| A64 | 371388 | 370152 | 370980 | -0.110% |
| x64 | 456839 | 458284 | 457127 | +0.063% |

The priced selector touched 409 of 22,259 eligible source operations.
It reduced the size regression on RV64 and x64. It also lost most of the
neutral policy's size advantage on A64. The comparison measures an LLVM
backend with a sparse set of overrides. It does not establish standalone
backend parity.

## Execution

The table gives median paired percentage changes in process CPU time versus
LLVM. Positive values mean slower. Each row used 12 pairs, except for the
six bootstrap pairs. Each group cycled through all six variant orders. The
machine was a shared Xeon 8573C. The timing driver and children used one
logical CPU. The library harness warms the workload and times batches on a
deterministic 64 KiB buffer. It compares digests and checks decompression.
QEMU user-mode CPU time includes emulator work and cannot predict hardware
performance.

| Workload | Native x64 neutral / priced | QEMU RV64 neutral / priced | QEMU A64 neutral / priced |
|---|---:|---:|---:|
| XXH64 | -1.35% / +0.70% | -5.94% / +0.67% | -7.19% / -5.96% |
| LZ4 round trip | +1.07% / +1.41% | -7.22% / +0.69% | -1.96% / -2.67% |
| zlib level 1 round trip | +0.54% / +1.02% | -22.62% / -4.20% | -15.41% / -3.14% |
| fiat0 builds fiat-x64 | -5.08% / +0.63% | | |

The priced policy left the XXH64 function unchanged on all three targets.
The RV64 and A64 xxhash objects were byte-identical to LLVM's. This is a
control for timing noise and linked layout. The neutral policy inserted
chains in XXH64. A whole module changing does not guarantee a hot path used
a selected instruction.

Each bootstrap variant assembled src/fiat-x64.fi to the same 32,472 bytes.
The resulting self-host rebuilt itself in a median 611 ms. Since that
executable is identical, there is no distinct R7 self-host to race. The
bootstrap row measures the transformed C compiler, with a 546 ms LLVM median.

## Checks and reproduction

Use the tools and source roots in the [allocation experiment](../README.md).
Additionally set ZL to the zlib 1.3.1 root, LUA to Lua 5.4.7 and BZ to
bzip2 1.0.8. Install the Python z3-solver package, Clang/LLVM 19 and Linux
target development headers, cross GCC and static libc archives. Use a fresh
build/r7 directory. Run from the checkout root on x86-64 Linux.

```sh
bash spikes/select/alloc/multi/bench.sh
```

The run used GCC 14.2, Clang 19.1.7, Z3 5.5.0 and QEMU user 10.0.13.
This workstation used LLD with target startup objects for static cross links.
The script uses cross GCC drivers for installed toolchains. Link layout,
machine load and emulator versions can change timings. To pin timing alone,
run time_runs.py under taskset with the experiment directory as argument.

Every accepted equality concerns the composition of source meanings for
the individual Fiat witnesses. The assembler, register substitution and
final code rely on separate tests. verify.py ran each rule on four edge
inputs and 28 random tuples under QEMU, passing 87,104 comparisons. A digest
ties the rule file to the exact basis used during discovery. Only use trusted
tables. The scope excludes memory, control flow, floating point and explicit
live flags. No whole-program equivalence claim follows from these checks.
