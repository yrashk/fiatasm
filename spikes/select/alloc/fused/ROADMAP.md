# R11 and beyond. From slices to whole functions

The next milestone is a callable function with a return value and no
mandatory slot-array traffic. Use [Fiat SSA](../../../../docs/SSA.md)
as the input contract. It already defines typed, block-local values,
simultaneous edge arguments, calls, and returns. Use lib/ssa.fi as the
portable baseline and tools/ssa_interp.py as an independent oracle.
Keep the LLVM adapter solely for comparison. The deployment test is
compilation with no LLVM, Fiat engine or SMT solver installed.

The numbers below are proposed acceptance targets. Track failures and
software fallback separately. Freeze the denominator of each corpus
before tuning. Retain the R10 suite as a regression test.

## R11. Whole integer leaf functions

* Parse one func through endf. Validate definitions, use order, types and
  return arity. Start with the R10 i64 subset, a maximum of six arguments,
  constants, and one return. Translate to dense IDs with typed operands.
* Describe the Lira calling convention separately from the three native
  test ABIs. Pin live arguments and return values to their required
  locations. Derive ties and alias constraints from checked templates.
  Permit dead input reuse. Store only spills and required effects.
* Replace the assumption that every intermediate has a backing slot with
  explicit dirty values. On eviction, spill once to an aligned private
  frame or rematerialize from a checked recipe. Preserve used callee-saves.
  Test pressure beyond the pool and a return that aliases a source.
* Deliver a standalone function-to-bytes CLI and C++ API. Compare
  generated calls against the interpreter, current SSA lowering and
  Clang on the same functions. Check stack balance and preserved registers
  with canaries. Include zero, one and six arguments and 32 live values.
* Gate on zero discrepancies in 10,000 generated functions per target,
  full declared-subset coverage, and mean under 1 µs for already parsed
  leaves of up to 15 operations. Publish parsing time separately.

## R12. Acyclic control flow

* Add typed comparisons, br, brif, joins and multiple returns. Reuse the
  block-parameter conventions and parallel move cases in lib/ssa.fi.
  Split critical edges when a move belongs to only one successor. Break
  cycles using an available temporary or reserved frame location.
* Select comparison and branch together when the only consumer is a
  terminator. Model flag liveness and reject clobbering edge moves. Keep
  branchless alternatives only when both arms are safe to speculate.
* Emit labels and fixups. Start with conservative legal branches and
  shrink in deterministic order. Validate actual displacements, alignment,
  forward references and out-of-range veneers with Fiat offline.
* Gate on 10,000 diamonds per ISA including block-argument swaps and
  trap-sensitive selects. Exercise every reachable edge and compare
  terminal state and traps. Target under 1 µs per block including layout.

## R13. Loops and switches

* Add backedges, loop-carried block arguments and switch. First assign
  stable parameter homes, then try coalescing across hot edges. Compare
  against fixed homes. Keep a deterministic worklist and finite layout
  relaxation. Include branch spans at every encoding boundary.
* Use counted loops, reductions, nested loops, duplicate switch targets
  and zero-trip loops. Add docs/SSA.md's GCD example once urem has a
  checked lowering. Check simultaneous assignment on every backedge.
* Gate on 1,000 bounded CFGs per ISA, matched results and branch traces,
  and a mean under 1.5 µs/block. Treat interpreter fuel exhaustion as
  inconclusive. Prove block transfer and edge moves separately.

## R14. Calls, frames and memory

* Add direct calls first, then recursion, callr, relocations, private stack
  storage and typed loads/stores. Keep call clobbers, stack alignment,
  saved registers, return registers and pointer width explicit in the ABI.
* Use conservative memory order. Allow movement or forwarding only with
  checked disjointness and fault conditions. Exercise overlap, endian
  conversion, unaligned access and exact fault behavior.
* Gate on 10,000 randomized call and memory scenarios per ISA with
  register, stack, frame, byte and trap checks. Track frame size and
  spill bytes as well as time. Target under 2 µs/block including fixups.

## R15. Standalone program evaluation

Run the existing SSA tests, examples/bf and eligible functions from
XXH64, LZ4, zlib and the Fiat bootstrap. Add narrow integers according to
SSA sign-extension rules before counting narrow operations as supported.
Compare the same inputs and observable effects across implementations.
Keep unsupported functions in the denominator. Report emitted function
coverage, dynamic coverage, cold initialization, median and p95 compile
time, text and stack size, register copies and paired execution time.
Require identical digests and bootstrap output. Obtain physical AArch64
and RV64 timings before drawing cross-machine latency conclusions.

At every stage keep size, cost and hybrid policies separate. Admit a new
optimization when changing only that decision gives repeatable gains
without a correctness or compilation-speed regression. Do not infer a
benefit from identical binaries with different measurements.
