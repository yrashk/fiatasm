# Register templates for block selection (#150)

The question was whether a selector trained on instruction meanings can leave
register choice to LLVM, and how much that changes the code after allocation.

## Results

Clang 19.1.7 compiled four held-out translation units per target. The table sums
object .text bytes, including alignment, before linking. The last column is
the block-weighted mean time for the C++ cover pass on eligible blocks.

| Target | LLVM | Fixed | Free | Fusions only | Free vs LLVM | ns/block |
|---|---:|---:|---:|---:|---:|---:|
| RV64 | 112934 | 124340 | 113680 | 112920 | +0.66% | 547 |
| A64 | 63100 | 71996 | 62708 | 63100 | -0.62% | 287 |
| x64 | 70828 | 77149 | 71853 | 70839 | +1.45% | 271 |

LLVM compiles the original IR. Fixed and free use identical assembly templates
and cuts. Fixed pins each operand to the register that witnessed the synthesis
result. Free uses the allocator's general registers and keeps destructive
ties. The last experiment uses the free version only when a rule consumes
more than one IR node. All arms use the same target features.

| Target | Eligible blocks | Fixed moves | Free moves | LLVM moves | Fixed instructions | Free instructions | LLVM instructions |
|---|---:|---:|---:|---:|---:|---:|---:|
| RV64 | 422 | 5473 | 1040 | 1103 | 42075 | 37597 | 37536 |
| A64 | 410 | 3329 | 1025 | 1040 | 17999 | 15677 | 15775 |
| x64 | 436 | 3026 | 1308 | 1280 | 18180 | 16459 | 16145 |

The move count uses register-to-register mv and mov spellings in llvm-objdump.
It misses other ways to copy a register. The byte differences also include
changes to spills, instruction widths and surrounding optimizations. For
example, free A64 saved 1276 bytes on fiat0.c and added 1176 on xxhash.c.
Only 19 selected templates across all modules consumed multiple nodes.
These results support leaving registers flexible. They give little evidence
that forcing selected instructions through inline assembly beats LLVM.

## Discovery and scope

* mine.py counts single-use subtrees in optimized SQLite and LZ4 IR. Each
  register occurrence becomes an independent input. Literals stay exact.
  For each target, the miner asks fiatm synth for one instruction for the
  most frequent 32 one-node, 64 two-node and 48 three-node patterns.
  It tries distinct witnesses first and then each destructive tie on x64.
  The resulting database stores the source pattern, tie, bytes from Fiat
  and statement. No instruction idioms or algebraic identities are supplied.
* apply.py disassembles the successful witnesses with llvm-mc. It turns
  register roles into LLVM placeholders, preserving subregister widths.
  For instance, the learned A64 production for (x + 1) * y uses
  `madd $0, $1, $2, $2`. RV64 found a single addw for a sign-extended sum.
  x64 found scaled addressing with a displacement. Register allocation
  can coalesce an input and output, or use distinct registers as permitted.
* cover.cpp indexes productions by root operation. Bottom-up dynamic
  programming maximizes eliminated source nodes, breaking ties by coverage
  and then training order. Shared values and values from other blocks are
  cuts. The Python adapter replaces the chosen roots. LLVM deletes dead
  definitions and handles unsupported operations.
* The input grammar is supplied. The actual productions, cuts, opcodes and
  operand roles are learned within it. Only numbered Clang IR, nine pure
  i64 operators and at most three independent inputs are covered. There is
  no synthesized memory or control flow. SMT checks apply to the concrete
  Fiat witnesses. Renaming and the full program have execution tests only.
  Use only trusted local tables and IR.
* Time covers one million warm selections per module on decoded forests,
  including dynamic programming. It excludes training, parsing, preparation
  of single-use edges, rendering, LLVM optimization, allocation and encoding.
  The measurements came from a shared Xeon 8573C with other checks running.
  They are neither application runtime nor end-to-end compiler throughput.

## Reproduction

Use the source roots and dependencies in the [parent README](../README.md).
Install LLVM 19 tools and Linux target headers for each triple. The experiment
uses RV64GC with Zba, Zbb and Zbs, Armv8-A and x86-64 with BMI. The build
uses C++20 for selection, Python 3.10+ for experiments and the existing
C99 Fiat tools for synthesis. Run from the repository root.

```sh
sh spikes/select/alloc/bench.sh
python3 spikes/select/alloc/test.py
cat build/alloc/stats.csv
```

Training uses sqlite3.c and lz4.c. Evaluation uses xxhash.c, entropy_common.c,
examples/bf/bf2ssa.c and seed/fiat0.c. The script compiles all four variants,
executes the fixed and free XXH64 functions against LLVM under QEMU, and
tests every learned template in both modes on 256 inputs. A corrupted x64
displacement failed the test. The three runs passed 55,808 template cases
and 24,624 XXH64 comparisons.

For an additional bootstrap check, statically link each free fiat0.c.ll.o
with the target C library. Run it under qemu-TRIPLE on src/fiat-TARGET.fi
and compare the output with build/fiat-TARGET. The three native rebuilds
matched byte for byte. The selector operates on the bootstrap C compiler,
not on the Lira implementation inside those files. All four variants of
bf2ssa also produced the same SSA text for digits, hello and rev on all
three targets. These two checks require cross linkers and libc archives.
