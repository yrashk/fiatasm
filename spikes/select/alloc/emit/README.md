# R9. First-use emission and selection objectives

The immediate binder now runs without an assembler, solver or per-value
cache. The C++20 path emitted all 22,259 eligible operations in the
[R8 corpus](../dag/README.md), across 8,953 nonempty slices in 81 target
modules. Every mode passed 107,436 slice executions. This is a prototype
for the existing nine integer operations on numbered LLVM i64 values.
Memory, control flow, floating point and whole-function allocation remain
outside the direct emitter.

## What the clock measures

Each slice is a callable function over an array of 64-bit SSA slots. It
loads operands into witness registers, respects destructive ties, emits
the instruction or a constant construction plus a register operation,
and writes each result to its SSA slot. Shared SSA results remain
available. The direct emitter rematerializes literals. It uses prebuilt
load/store stubs and a caller-supplied scratch buffer. The slot ABI costs
several instructions per operation. Its code serves as an executable
correctness check, not a code quality baseline.

The timer starts with dense node IDs, the mode table, later-use bits and
ABI stubs ready. It includes lookup, selection, immediate binding, register
roles, prologue, loads, all emitted instruction bytes, stores and return.
It excludes process startup, reading tables, parsing LLVM, constructing
slots and later-use bits, executable memory management and QEMU.
No LLVM allocation or full compiler timing is implied.

Mean ns per eligible block across seven fresh processes pinned to one CPU.
Each cell gives the first traversal followed by the repeated mean over
at least one million visits per process. No measurements were discarded.

| Target | Size | Cost | Hybrid | Unpriced |
|---|---:|---:|---:|---:|
| RV64 | 147 / 139 | 166 / 148 | 169 / 152 | 154 / 149 |
| AArch64 | 161 / 129 | 140 / 134 | 127 / 127 | 121 / 120 |
| x86-64 | 193 / 120 | 148 / 123 | 135 / 127 | 309 / 130 |

All means met the 1 µs target. One x86-64 unpriced traversal averaged
1,363 ns/block. Timing is not a hard bound. Every output digest was
identical across the seven processes for its target and mode.

## Three policies on one candidate pool

The R8 basis and seed probes stay fixed. The offline binder now retains
proven alternatives for each scalar key. rank.py reads @cost from the
matching Fiat rule by source location. Costs are unknown when absent.
A known cost takes precedence in cost and hybrid ranking. Ties keep the
first witness. The control keeps the first witness regardless of score.

* **Size** minimizes encoded witness bytes.
* **Cost** minimizes the declared cost. This is a scalar estimate, not a
  scheduling model.
* **Hybrid** adds witness bytes and cost with equal weights. It adds four
  for a tied unary input with a later textual use, modeling a three-byte,
  one-unit copy. The weights are experimental. Later use is a local
  estimate and does not solve CFG liveness.

These are local choices. A direct witness still wins over materializing
a literal. No mode claims global optimality. The test corpus contributes
no new literals to the tables. It is the same evaluation set used in R8.

## Why the generator needed an extension

Of 339 distinct late bindings across targets, the stock generated
encoders handled 0/117 RV64, 39/105 A64 and 51/117 x64. The RV64
materializer had no callable function. The other two refused 66 operands
each. compile.py specializes the guarded rule bodies in fiat-ruledb 2.
It follows the materializer name inferred by R8, compiles helpers,
conditions, fields and byte emissions, and tries the stock C++ function
first where available. The extra code handles all 249 misses. No
handwritten constant-splitting identities were added. The ISA libraries
already contain those algorithms. The compiler covers the specific
literal-rule subset and trusts the pinned databases.

The repository proof scripts checked the guarded source families for
x64 and A64 and 28 symbolic RV64 set paths. These proofs do not certify
the Python generator or C++ translation. Separate differential tests
covered 886 edge and deterministic random values per target at each of
three register roles. All 7,974 matched Fiat and a corrupted byte was
rejected. QEMU executed the exact direct output on four edge and eight
random inputs per slice and mode, checking every slot. All 429,744
comparisons passed. Whole programs received workload and bootstrap checks.

## Allocated programs versus LLVM

A separate driver uses the same rule decisions with the R8 shared constants
and general-register templates. It disassembles the generated literal
bytes and lets LLVM allocate and assemble the surrounding program. It is
outside the emission timer. Total allocated .text bytes follow.

| Target | LLVM | Unpriced | Size | Cost | Hybrid |
|---|---:|---:|---:|---:|---:|
| RV64 | 387,572 | 402,498 | 402,498 | 402,498 | 402,498 |
| A64 | 371,388 | 363,000 | 363,000 | 363,000 | 363,000 |
| x64 | 456,839 | 462,993 | 462,993 | 463,441 | 462,993 |

On x64, cost ranking replaced 42 LEAs and 95 multiplies with destructive
shifts. The direct slices shrank by 42 bytes, but allocation added 120
register moves and 448 bytes over the control. Hybrid added three moves
and zero bytes. Size can still miss opportunities when allocation changes
the cost. On A64 and RV64 all four workload binaries per target had
identical hashes. Those targets need a richer alternative pool to test
the policies.

Paired median time changes versus LLVM. Lower is better. The harness
rotates five variants and reverses the order, measuring 20 pairs for
each workload and ten for bootstrap. All digests and bootstrap outputs
matched. Timings under QEMU reflect emulator behavior. Variations between
identical binaries demonstrate the noise in these measurements.

| Target and workload | Unpriced | Size | Cost | Hybrid |
|---|---:|---:|---:|---:|
| Native x64 XXH64 | −0.75% | +0.12% | −0.45% | +0.69% |
| Native x64 LZ4 | −1.05% | +2.20% | −1.14% | −0.94% |
| Native x64 zlib | −0.72% | +1.47% | −0.27% | +0.79% |
| Native x64 bootstrap | +1.30% | +2.72% | +5.53% | −1.19% |
| QEMU RV64 XXH64 | +8.22% | +14.37% | +11.38% | +13.20% |
| QEMU RV64 LZ4 | +2.05% | +1.67% | +1.33% | −0.54% |
| QEMU RV64 zlib | −20.74% | −20.17% | −21.77% | −23.31% |
| QEMU A64 XXH64 | −3.23% | −1.66% | +1.38% | −0.35% |
| QEMU A64 LZ4 | −0.27% | +1.00% | −1.95% | −2.94% |
| QEMU A64 zlib | −11.83% | −14.97% | −11.26% | −14.68% |

No policy shows a reliable native runtime win. Hybrid is a useful
starting point for the next allocation experiment.

## Reproduce

Use the [R7 setup](../multi/README.md#checks-and-reproduction) to create
build/r7. From the checkout root use a fresh build/r9. Set FROZEN to the
unpacked evidence directory to reuse the exact basis, seed and focused
databases. The focused learner restricted generation-zero roots to the
three literal materializers and retained the original libraries and
helpers. Without FROZEN the script regenerates using full databases and
the current synthesis tool, which can change the basis. The recorded
run used LLD for cross-links, as in R7. The script uses cross GCC.

```sh
bash spikes/select/alloc/emit/bench.sh
D=spikes/select/alloc
export PYTHONPATH="tools:$D/dag:$D/multi:$D:$PYTHONPATH"
python3 "$D/emit/slices.py" x64 build/r9/x64 build/r7/x64/orig/xxhash.c.ll \
    --mode hybrid --output build/r9/xxhash.hex
```

Select size, cost, hybrid or control. Each line of the output is one
slot-ABI function in hex. Without a mode the driver checks all four.
Evidence files use neutral for control and priced for cost. Only use
trusted SSA, tables and generation inputs.
