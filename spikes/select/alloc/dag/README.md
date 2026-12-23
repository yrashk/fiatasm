# R8. Immediate parameters and shared values on LLVM blocks

Can a selector trained without the evaluation literals cover at least 95% of
the eligible operations in the [R7 corpus](../multi/README.md) in under one
microsecond of warm planning per nonempty block? Yes, with late binding.
Validating the resulting bindings is still too slow for a compiler hot path.

## Coverage

The denominator is 22,259 numbered i64 operations in 8,953 nonempty blocks
from 27 modules per target. The extractor accepts add, sub, mul, and, or,
xor and three constant shifts by 0 through 63. LLVM still optimizes the
input, selects everything outside this subset, allocates registers and
assembles the final code. The unit of coverage is a source operation
assigned a plan before optimization of the rewritten IR. A plan may cost
several machine instructions. R7 counted only multi-instruction wins. Its
409 operations are not a comparable baseline.

| Cumulative experiment | Operations | Share |
|---|---:|---:|
| Exact one-node keys from the R7 basis | 15,942 | 71.62% |
| Also use the extra training witnesses | 16,105 | 72.35% |
| Instantiate and match immediate slots in the frozen table | 19,405 | 87.18% |
| Also compose known constants and register operations | 19,512 | 87.66% |
| Also allow a learned constant template with a late parameter | 22,259 | 100% |

The frozen table was built without reading the evaluation modules. The
experiment uses the same corpus throughout development. It is not an
independent replication on new programs. The open variant uses that table
plus a parameter slot. The specialized variant sees the test literals
during table construction and serves as a comparison.

| Open variant | Eligible | Direct | Constant + op | Shared loads avoided | Warm ns/block | Distinct late values | Binding seconds |
|---|---:|---:|---:|---:|---:|---:|---:|
| RV64 | 8,071 | 6,981 | 1,090 | 207 | 180 | 117 | 1.378 |
| A64 | 6,605 | 5,719 | 886 | 124 | 136 | 105 | 0.420 |
| x64 | 7,583 | 6,705 | 878 | 144 | 107 | 117 | 0.602 |

The C++20 timer repeats at least a million block visits per target. It
includes rule lookup, fallback choice, searches of previous loads and
writing the plan. It excludes IR parsing, table construction, binding,
verification, rendering and LLVM. The backward scan is quadratic in the
worst case. Most eligible blocks are small. The binding column measures
batch assembly, checking and disassembly of distinct late constants, before
the QEMU harness. Even amortized across this corpus it costs about 268 µs
per eligible block. A sub-microsecond end-to-end backend remains open.

## What was learned

1. train.py requests single-step witnesses from Fiat using the R7 frame.
   Five shift probes supplement the previous basis. bind.py takes a
   numeric field in each resulting statement as a hole. It varies one
   field at a time, using a fixed range of −64 through 64 for the frozen
   experiment. The specialized experiment also tries module literals and
   outputs of the learned binary operations on probe inputs.
2. Fiat's encoder rejects illegal instances. Four evaluations of the bound
   Fiat meaning suggest source operations. Z3 checks the proposed equality
   over a symbolic 64-bit input. Failed or unknown checks cannot add a
   rule. The search can match a different operation, for example an x64
   multiply by 32 for a shift left by five. No rewrite for that identity
   appears in the selector.
3. late.py finds literal positions that track the source value across
   repeated constant witnesses. It recovered li on RV64 and mov on both
   other targets. The libraries supply their expansion algorithms. R8
   discovers how to invoke them and checks each selected value. It does
   not derive the bit-splitting algorithms or prove an entire encoding
   family from a handful of examples. Failed late validation stops the run.
4. plan.cpp looks up the operation and literal. On a miss it composes
   a materializer with a register form in the original operand order.
   Earlier definitions in the same block dominate later uses. Existing SSA
   operands stay shared, including 1,010 producers with multiple eligible
   users. Those are excluded from newly discovered savings. The open
   planner independently found 475 reusable materializations, removing
   2,031 instructions before allocation. General factoring of arbitrary
   variable-dependent sibling expressions remains open.
5. For constants known during indexing, render.py interprets every learned
   unary rule on each constant. When the output is another constant that
   would take several instructions, the planner can derive it from the
   earlier value. The specialized table gives 20,044 direct matches, 446
   exact reuses and 16 such derivations (11 RV64, 5 A64). Its 34–62 second
   per-target build makes this an offline experiment.

## Allocated code

Total .text bytes from the same 81 LLVM inputs. The unshared variant
re-emits each introduced constant. LLVM can still merge identical calls.

| Target | LLVM | Open unshared | Open shared | Change vs LLVM | Specialized shared |
|---|---:|---:|---:|---:|---:|
| RV64 | 387,572 | 404,438 | 402,498 | +3.85% | 402,084 |
| A64 | 371,388 | 364,024 | 363,000 | −2.26% | 361,480 |
| x64 | 456,839 | 464,503 | 462,993 | +1.35% | 461,693 |

Paired median CPU time changes for the shared open variant relative to
LLVM, with discovery stopped. Negative values mean less time. The R7
harness cycles through all six execution orders twice, compares digests
on every run and uses six rounds for the bootstrap.

| Target | XXH64 | LZ4 | zlib | C bootstrap |
|---|---:|---:|---:|---:|
| Native x64 | −3.00% | +2.92% | +3.24% | +2.16% |
| RV64 under QEMU | −14.18% | −0.37% | −26.36% | — |
| A64 under QEMU | −15.51% | −1.25% | −13.75% | — |

An earlier run with concurrent discovery reversed the signs for native
XXH64 and LZ4. There is no consistent native speedup. QEMU measures
emulator behavior. The transformed bootstrap generated the identical
fiat-x64 executable in all rounds.

## Checks and reproduction

Follow the [R7 setup](../multi/README.md#checks-and-reproduction), including
the corpus generation step. Use a fresh build/r8 directory. From the repo
root run the following command.

```sh
bash spikes/select/alloc/dag/bench.sh
```

The modes are blind (frozen table), open (frozen plus late binding) and
specialized (module literals available offline). Only the latter two run
the full module benchmarks. Files called neutral disable sharing and
priced enable it, for compatibility with the R7 timing driver. The
measurements used LLD with static cross startup objects as in R7, with
timing pinned to CPU 1. The script uses installed cross GCC drivers.

The open variant passed 97,664 QEMU comparisons across 3,052 bound entries.
These tests exercise allocated code. They supplement the SMT checks of
individual Fiat meanings. They do not prove pseudo-expansions, assembly
round trips, full LLVM poison semantics or whole programs. Only use the
tested ISA features and trusted tables. The focused tests also reject a
wrong parameter and an out-of-frame write. A second run reproduced the
three specialized tables and all 324 transformed IR files byte for byte.

The next experiment should move parameter checking off the critical path.
Prove a parameterized meaning with its encoding guard once, generate a
native field encoder and check the resulting bytes against Fiat on unseen
constants. Measure first-use selection through emission, including misses.
