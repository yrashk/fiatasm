# Compiling a meaning function

Use a standalone `.meaning` file to describe a function once and compile it for
several machines. For example, [gcd.meaning](../examples/meaning/gcd.meaning)
is a complete program.

```text
meaning gcd(a: u64, b: u64) -> u64
    while b != 0
        t = a % b
        a = b
        b = t
    end
    return a
end
```

From the repository root, run

```sh
make build/fiatm
build/fiatm eval-meaning examples/meaning/gcd.meaning 1071 462
build/fiatm synth --target x64 examples/meaning/gcd.meaning --trace
build/fiatm synth --target a64 examples/meaning/gcd.meaning -o build/gcd.a64.bin
build/fiatm synth --target rv64im examples/meaning/gcd.meaning -o build/gcd.rv64.bin
make build/fiat
build/fiatm dis lib/rv64.fi build/gcd.rv64.bin
```

The last command disassembles the RISC-V bytes with the project library.
The interpreter prints `21`. The compiler writes lowercase hex on stdout or
raw bytes with `-o`. The bytes begin at function entry and contain no object
header, symbol table, relocations or external references. Use a four-byte
aligned entry on AArch64 and RISC-V. The example has the C signature
`uint64_t gcd(uint64_t, uint64_t)`. Calling conventions are System V AMD64,
AAPCS64 and the RV64 integer psABI respectively. `rv64` also means RV64IM
here. The caller must support the M extension. The trace on stderr shows
frame size, local homes, source lines, record indices, offsets in hex and
branch targets. Register numbers use the target's encoding order. Slot 32
holds a transient condition or return expression. A fused comparison and
branch share an offset.

This language belongs to `fiatm` and the [host ports](PORTS.md).
It does not change how Fiat assembles `.fi` files. Use
`fiatm synth LIB MEANING` for an instruction sequence with a register
frame and proof obligations. Function synthesis uses the native calling
convention as its frame and **makes no whole-function proof claim**.

## Ranking a function

```sh
build/fiatm synth --target x64 examples/meaning/scale.meaning --rank size --trace
build/fiatm synth --target x64 examples/meaning/scale.meaning --rank speed --trace
build/fiatm synth --target x64 examples/meaning/parallel.meaning --rank speed --trace
```

The first two commands compile the same multiply by five. Size picks a
five-byte indexed address calculation. Speed picks a shift and an add
because the current x64 library charges three cycles for that indexed
form. In `parallel` another multiply chain determines the estimated finish
time. A tied four-byte multiply then wins on bytes.

| `--rank` | Local objective |
|---|---|
| `speed` (default) | Latency on the critical path, micro-ops elsewhere |
| `size` | Encoded bytes |
| `balanced` | Bytes plus eight times latency on the critical path, bytes plus twice the micro-ops elsewhere |
| `latency` or `cost` | Instruction sequence latency |
| `throughput` | Micro-op count |

Ties prefer fewer bytes, then less work, then lower latency. Size and
balanced also omit the extra grouped x64 cursor loop.

[The generator](../tools/function_costs.py) enumerates shifts and shifted
adds with optional register operations, and indexed x64 addresses. It
observes concrete outputs, then checks the candidate result against
64-bit multiplication in Z3. The input library supplies the semantics
and `@cost` weights. The generator retains one chain per matched constant
from 2 through 63 and a separate indexed alternative where available.
It checks register layouts against Fiat probes. The ABI allows condition
flags to change. The proof covers the local value expression. Allocation,
register substitution, control flow and final bytes rely on differential
tests.

Offline ranking includes the copies needed for a destructive destination
and one independent literal setup operation for a small register multiply
on AArch64 and RV64IM. Each target, multiplier and destination tie has a
packed row of two-bit choices. Traces show the record, tie, rank index and
choice. Indices 0 through 4 follow the table above. Indices 5 and 6 are
the independent cases for speed and balanced.

Parsing records predecessor counts, last uses and operand facts once
per function. This analysis is included in parse-plus-emit measurements.
Each emission still allocates registers, selects instructions, writes
bytes and fixes branches. It skips spilled operands and unsafe scratch
aliases. The first 32 eligible records get a bit each, in source order.
Remaining records use ordinary lowering. Unmatched functions skip planning.

Only speed and balanced compute arrival times. One forward scan propagates
the later operand time plus operation latency. Equal arrivals intersect
the two masks because shortening just one arm cannot shorten the join.
The trace reports the final path length, work and mask. When estimated
work reaches four micro-ops per critical-path cycle, all choices use the
independent objective. A backward edge replays its body once, without
recursively unrolling nested loops. There is no per-candidate traversal.

This is a static approximation. It uses the original graph, scans forward
arms in source order and does not update downstream slack after selection.
Shifts share the left-shift weight. Comparisons, loads and divides use
unit estimates. Branches, stores, spill traffic, flag dependencies and
execution ports have no separate model.

Scalar functions of at most 32 records with register homes and no division
use a compact emission loop. The traced path always uses the general loop.
The batch harness compares both outputs before timing. No emitted bytes
are cached across calls.

## Language contract

A file holds one function or a [module](#direct-scalar-calls). Each header, statement, `else` and `end`
occupies its own line. Space, tab and carriage return separate tokens.
A semicolon starts a comment through the next LF. Empty lines are allowed.
Here brackets denote optional parts and braces denote repetition.

```text
module     = "module" function {"---" function}
function   = "meaning" name "(" [parameter {"," parameter}] ")" "->" "u64"
             {statement} "return" expr "end"
           | "meaning" name "(" name ": bytes," name ": bytes," name ": u64)" "->" "bytes"
             "map" name "=" [name ("&" | "|" | "^")] name ["disjoint"] "end"
parameter  = name ":" ("u64" | "bytes")
statement  = name "=" expr
           | name "=" "call" name "(" [name {"," name}] ")"  ; modules only
           | name "=" ("load8" | "load32" | "load64") name literal
           | ("store8" | "store32" | "store64") name literal atom
           | "advance" name literal
           | "if" expr {statement} ["else" {statement}] "end"
           | "while" expr {statement} "end"
           | "return" expr
literal    = decimal | hexadecimal
expr       = atom [operator atom]
atom       = name | decimal | hexadecimal
operator   = "+" | "-" | "*" | "/" | "%" | "&" | "|" | "^" | "<<" | ">>"
           | "==" | "!=" | "<" | "<=" | ">" | ">="
```

- Names match `[A-Za-z_][A-Za-z_0-9]*` and are case sensitive. Keywords
  and `u64` are reserved. Parameters must have distinct names. There is no
  implicit access to machine registers.
- Integers are decimal (including leading zeroes) or hexadecimal with the
  prefix `0x`. Values and arguments range from 0 through 18446744073709551615.
  Arithmetic wraps modulo 2^64. Division and remainder are unsigned. At
  divisor zero, the quotient is 18446744073709551615 and the remainder is
  the dividend. Both shifts take a **literal** count. Right shift fills
  with zeros. Both shifts give zero for counts at least 64.
- Comparisons use unsigned order and return 0 or 1. A condition is true for
  any nonzero value. A loop tests its condition before every iteration.
- The right side reads the old values. Assignment updates an existing
  binding or introduces a local in the current block. Each arm and each
  loop body has its own scope. A new local expires on exit. To carry a
  result out of a branch, initialize it before the branch. Reading an
  unbound name is an error even in unreachable code.
- A nested return exits the function immediately. The only top-level
  return must be the last statement, even when both arms return. Split
  larger expressions into assignments. There are no general pointers,
  implicit conversions, floating-point types or vector operations.

Inputs are ASCII without NUL, at most 65,536 bytes. Limits are 1,024 bytes
per line excluding LF, 32 tokens per line, 63 bytes per token, six arguments,
32 simultaneous named bindings, 32 nested blocks and 256 lowered records.
Assignments take one record. An `if`, `while` or `return` takes one plus an
extra record for a binary expression. An `else` and a loop backedge each
take one. The interpreter rejects an execution that needs more than
100,000 records. Native loops have no such bound. Compiling a function
does not run it or establish termination.

## Direct scalar calls

Use a closed module for helpers. The final definition is the public entry.
This example returns 43 for inputs 20 and 3.

```text
module
meaning twice(x: u64) -> u64
    return x + x
end
---
meaning combine(x: u64, y: u64) -> u64
    t = call twice(x)
    return t + y
end
```

Try the [nested LCM example](../benchmarks/meaning/calls/lcm.meaning).

```sh
build/fiatm eval-meaning benchmarks/meaning/calls/lcm.meaning 35 4
build/fiatm synth --target x64 benchmarks/meaning/calls/lcm.meaning --trace -o /tmp/lcm.bin
```

The first command prints 420. The second writes a position-independent
code image. Enter at byte zero using the final function's signature.
Keep the entire image together. It has no external references or object
file metadata. The trace reports offsets relative to each function.

- Use exactly `module` followed by LF at byte zero. Separate definitions
  with an unindented `---` line delimited by LF on both sides. These two
  delimiters are literal, including line endings. The file limit applies
  to the whole module. One to 16 uniquely named functions are allowed.
- In a module, `dst = call helper(a, b)` is a statement. A helper must be
  defined earlier and take exactly the supplied number of scalar arguments.
  Pass names already in scope. Bind constants and intermediate expressions
  before the call. An empty argument list uses `()`. Assignments may
  overwrite an argument. The callee receives copies of the old values.
  A return exits just that invocation. Calls work in either arm and in
  loops. The 100,000-record evaluation budget is shared across all frames.
- Only scalar signatures are accepted. No external, recursive, indirect,
  variadic or buffer calls are supported. Every caller is limited to 12
  simultaneous named bindings including parameters. Leaves retain 32.
  Record and block limits apply per function. Unused definitions are
  validated but omitted from the linked image.

| Linux ABI | Arguments in order | Result | Internal call |
|---|---|---|---|
| x64 System V | rdi, rsi, rdx, rcx, r8, r9 | rax | call rel32 |
| AArch64 AAPCS64 | x0 through x5 | x0 | bl |
| RV64IM LP64 | a0 through a5 | a0 | jal ra |

This common subset uses at most six arguments, all 64-bit integers. All
three maintain 16-byte stack alignment at the call site. On x64 the
return address accounts for eight bytes on entry. On AArch64 and RV64IM
non-leaves save the link register once and restore it on each return.
Fixed homes use volatile registers and stack slots. Linear callers use
backward liveness. At control-flow joins, take the union of successor live sets and
iterate backwards to a fixed point. If sixteen passes do not suffice,
preserve every register home except the result destination. Argument moves snapshot
sources that an earlier move would overwrite. Stack homes survive calls.

The reference tool resolves names while parsing, emits bodies in reverse
order and patches forward displacements once. The 12-binding cap keeps
x64 spill and save offsets below 128 bytes. A call record takes at most
six stores, six argument moves, the call, one result move and six restores
on x64. On the other targets it takes at most 32 four-byte instructions.
Thus the existing 128-byte record bound also covers calls. Sixteen full
function buffers fit inside RV64's positive JAL reach. The loader must
provide executable memory and perform any required instruction cache
synchronization. Only load code from trusted sources.

The call lowering and linker are handwritten and differentially tested.
Existing proofs of individual selection rules do not verify the ABI,
whole module or termination. See the [measurements](../benchmarks/meaning/README.md#r21-direct-scalar-calls).

### Call optimization

After validating the entire module, the emitter tries one bounded
expansion of the entry and its transitive calls. This pass operates on
parsed records. It never executes the input, invokes a solver or matches
function names. A successful expansion feeds the existing scalar
selector. The interpreter always runs the original definitions.

- Bind each parameter to the current value of its argument. Copying a
  name shares a value. Every computed assignment creates a new value,
  including writes to parameters. A return hands one value back to the
  caller. Repeated arguments and overwriting an input are safe.
- Stop at 64 visited records across all invocations or 32 values including
  entry parameters. Only straight-line copies, integer add, subtract,
  multiply, bitwise operations and literal shifts qualify. If any node
  needs control flow, division, remainder or comparison, stop straight-line expansion.
- Scan the resulting live intervals once. Prefer the left operand's
  register when that value dies at the instruction. Otherwise choose the
  first free home. If six x64 or thirteen AArch64 or RV64IM homes do
  not suffice, keep calls. No scalar leaf gets a new spill from expansion
  under the default policy.
- For speed, latency, throughput and balanced modes, charge each expanded
  operation its target latency plus micro-op count from the existing
  generated cost model. Shifts and copies use their corresponding rows.
  Add two units per peak home beyond four. Admit the expansion at or below
  `32 + 16 * min(eliminated_calls, 4)`. The fixed allowance represents
  removing a frame and the variable allowance credits calls. These are
  heuristic weights, not hardware cycle estimates. The local selector
  still applies the requested ranking mode.
- Size mode skips the work threshold and compares both actual encodings.
  Balanced mode allows an admitted expansion to grow by up to one eighth
  of direct size. Other modes emit only their chosen layout. A trace for
  an expanded entry starts with the call count and weighted work. Record
  lines refer to the original defining functions.

The bounded expansion is all-or-nothing. In the direct layout, start at
the entry and mark callees while emitting in reverse order. This skips
unreferenced helpers without a second graph walk. A reachable branch's
calls count even if its condition always evaluates to zero. For a final
call followed only by an unshared return of its result, leave that value
in the ABI result register. This retains the call and ordinary epilogue.

The [policy comparison](../benchmarks/meaning/README.md#r22-bounded-inlining)
uses the internal C switches `MF_INLINE` and `MF_ALLOCATE`. The latter
enables interval preferences after expansion and improved call saves
and return placement in direct code. The public command uses both.

### Pure helpers and countdown loops

When straight-line expansion fails, inspect the parsed control flow.
A unary helper may have one conditional with two returns or a shared
continuation. Trace both outcomes separately, following forward jumps
and giving each computed value a fresh register. Copies reuse an identity.
The two traces start with the same bindings. The carried input remains
available until both outcomes have been consumed. Admit at most 16 helper
records and five computed values in total. Reject nested calls, further
conditions, backedges, division and remainder. This restricts speculation
to total scalar operations. The interpreter still follows one path.

The entry can return the helper result directly or iterate it in a
two-argument countdown. Either parameter can carry the count. Require
a zero test, one update of the state by the helper, a unit decrement of
the independent count and a jump back to the test. Permit up to two
initial in-place literal ANDs and a final literal AND on the result.
Keep the entry test for zero iterations. After each update, branch on
the decremented count. Inductively each visit starts with exactly the
same state and remaining count as the original loop. No iteration
speculates past the exit. Other shapes retain ordinary calls.

Sum estimated latency and micro-ops for computed values, charging two
units for comparisons. At most 16 units allows speculative evaluation
and a select. Otherwise inline with branches. x64 and AArch64 use the
existing discovered conditional moves. RV64IM uses a mask in speed mode
and branches in size mode. Size and balanced modes require the complete
candidate to fit within the direct layout. The internal switches
`MF_DIAMOND`, `MF_SELECT` and `MF_LATCH` isolate these decisions.

`make functioncheck` searches a small target-specific set of arithmetic
updates and branch polarities for both counter locations. Z3 checks
the counter and successor on both paths against the Fiat meanings,
allowing x64 flag clobbers. The test compares the shortest result with
the emitted backedge on a probe loop. It also checks x64 LEA seeds
for every nonnegative disp8 bias. These are local checks. The region
grammar, register assignment, predicate lowering, branch relocation
and whole-loop transformation are handwritten and differentially tested.

### Factoring a recurrence

For a pure countdown, `--trace` reports `factor` and `lanes`. The first
number describes where the selector moved the choice. Zero keeps the
original step. The second number counts copies of the step in the loop.

| Factor | Matched data flow | Choice in the new step |
|---|---|---|
| 1 | Both arms compute the same value. One applies a binary operation with a literal. | Select the literal or a neutral operand. Compute the shared value once. |
| 2 | Both arms end in the same operation with the same literal. | Select the left input before the operation. |
| 4 | Both arms end in the same operation with two equal inputs. | Select one value and use it for both operands. |

The current matcher accepts one predicate definition, one arm with a
single definition and one with two. Either arm may come first. It checks
operand identities and literal equality. Factor 1 keeps both constants
in registers across iterations and requires a register form of the
operation. These restrictions keep the input, predicate and constants
in distinct homes. Other shapes can still use the original selection.

`tools/function_factor.py` tries five placements or constant choices for
each of three input shapes and eight bitvector operators. It checks both
predicate outcomes with Z3 for arbitrary 64-bit leaves. The predicate
only enters these formulas as a zero test. This lets the generator
substitute zero and one without restricting the values carried by the
leaves. Regeneration takes place in `make functioncheck`. Compilation
reads the generated table and runs no solver.

#### Pairing consecutive steps

The zero-trip guard stays in front of the loop. Odd counts start at
the second copy. The search tries 24 expressions for the new count
and finds `(n >> 1) + (n & 1)`. For nonzero n the count lies in
[1, 2^63]. After the first visit, twice the number of remaining pairs
equals the remaining scalar steps. The product fits in 64 bits. Each
subsequent visit executes two steps in order and consumes one pair.
Only branchless bodies qualify, so copying the bytes preserves the
sequence without relocating interior jumps.

The compiler estimates saved decrements and branches from a contiguous
low-bit mask on the count. It assumes uniform inputs and caps the mask
at 63 for costing. Compare `floor(mask / 4) * (sub_uops + 1)` against
the target micro-op counts for AND, shift and count combination plus
three setup units and a quarter of the original step's work rounded
down. Pair only for a strict win. Unknown or sparse masks keep one
copy. Size mode always keeps one copy. This heuristic cannot predict
input distributions or branch misses.

The ISA checks cover the emitted count setup for both argument orders
and the single-step latch. The proof covers the abstract transitions
and count arithmetic. The C matcher, cost policy, branch patching and
complete machine code still rely on differential tests.

### Discovering rules for conditional steps

The offline generator `tools/function_induce.py` has no benchmark inputs.
It enumerates unary chains of one or two operations over the carried
state and literal operands. Each of eight operations can occupy either
position. The search tries arbitrary literal pairs and specializes the
first literal to values from 1 through 9. That gives 648 source
expressions per ISA. The inventory of instruction templates and the
bounds on expression depth and register positions are handwritten.

The generator runs the bound Fiat meanings on six input tuples and
indexes the observations by result. It searches immediate bindings
including negation, arithmetic and bitwise combinations in both
orders. For each collision Z3 checks a 64-bit equality between the
source and the parameterized target term. Only an unsatisfiable
counterexample query admits a row. Cost annotations order the matches
by latency, micro-ops and short encoding length. Regenerate and compare
the header with `make functioncheck`.

Encoding checks cover both argument positions and five distinct result
homes. Fiat supplies the bytes for zero, single bits, signed boundaries
and other probes. The generator infers a contiguous field, checks its
width and shift, and keeps separate x64 bases for disp8 and disp32.
It lifts a literal in the bound symbolic result to a parameter and
checks that substitution at other literals in both length classes.
This validates the interpolation by sampling. The SMT proof covers the
lifted value formula. It does not prove the assembler or the encoder
for every possible operand. Flags are private to the generated step.
A condition using flags is materialized before the arms or tested
again just before selection.

The generated matcher uses the target and operator codes as a key.
It accepts a two-node chain only when the intermediate is dead after
its consumer and is neither predicate nor returned value. Failure
leaves the earlier selector available. With `--trace` the row, node
count and register slot identify an applied cover.

A second search enumerates 84 unary updates with a literal comparison,
a literal update and a pass-through arm. It considers both arm orders
and all scalar arithmetic and logic operators except multiply, division
and remainder. Concrete counterexamples reject candidates early.
For 34 cases Z3 establishes `step(step(x)) == step(x)` for all inputs
and both literals. Positive counts then need one step by induction.
The original zero-trip guard remains. The trace prints
`stable after first step` for this case. Nonlinear multiplication is
excluded here because symbolic composition made regeneration slow.

## Byte buffers

[XXH64](../examples/meaning/xxh64.meaning) accepts a byte range and seed.
[XOR words](../examples/meaning/xor_words.meaning) modifies a range in place.
For example, this function consumes eight bytes per iteration and returns
the number of remaining bytes.

```text
meaning update(p: bytes, n: u64, key: u64) -> u64
    while n >= 8
        x = load64 p 0
        x = x ^ key
        store64 p 0 x
        advance p 8
    end
    return n
end
```

A scalar-returning function may declare at most one `bytes` argument. It must be the first
parameter and must be followed by a `u64` length. The pair represents a
cursor and a remaining byte count. The cursor is opaque. It cannot appear
in arithmetic, comparisons, assignments, stored data or returns. Only
`advance` changes either member of the pair. The count is readable in
ordinary expressions. Extra parameters remain ordinary `u64` values.

- `x = load8 p 0`, `load32` and `load64` read 1, 4 or 8 bytes in
  little-endian order. Short reads zero-extend to 64 bits.
- `store8 p 0 x`, `store32` and `store64` write respectively the low
  1, 4 or 8 bytes of a scalar or literal, least significant byte first.
  The byte displacement from the current cursor is a literal 0, 8, 16 or 24.
  Accesses can overlap. Each read observes preceding writes in program
  order. For two ranges use a [map](#two-buffer-maps).
- `advance p K` moves the cursor forward by a literal 1 through 32
  and subtracts K from the count. Each memory operation and each advance
  consumes one interpreter record.

### Bounds and calling convention

The parser requires a local lower bound on the remaining count, established
by the true arm of `if n >= K` or `while n >= K` with a literal K.
The bound decreases on advance. Each load or store must fit entirely
within it, including the displacement. An advance cannot exceed it.
Entering another conditional or loop replaces the bound. An `else` or
block end clears it. Restate the guard after a join. All implementations
reject unguarded accesses, even in dead code. Equivalent tests such as
`n > 7` do not establish this fact. The native code uses the source
guard. It trusts the caller to supply a valid non-wrapping range of n
bytes of normal memory, writable for stores and disjoint from the
callee's frame. The range may start at any byte. The target execution
environment must support unaligned integer accesses, including on RV64.
A strict-alignment environment needs another lowering. No implicit
padding, volatile or atomic semantics are assumed.

The C signature of the example is
`uint64_t update(unsigned char *p, uint64_t n, uint64_t key)`.
The interpreter takes an exact-length hex byte string starting with
`0x` (empty is `0x`) and a separate numeric length, up to 32,768 bytes.
It mutates a private copy and prints the scalar return. For example,
these commands print the same digest and compile the function.

```sh
build/fiatm eval-meaning examples/meaning/xxh64.meaning 0x000102 3 17
ports/python/fiat-py --eval-meaning examples/meaning/xxh64.meaning 0x000102 3 17
build/fiatm synth --target a64 examples/meaning/xxh64.meaning --trace -o /tmp/xxh64.bin
```

### Memory selection and loops

`tools/function_memory.py` enumerates register and displacement forms
in the fixed Fiat libraries. It compares candidate memory arrays, data
registers and updated bases with the expected result using QF_ABV.
Fiat encoding probes check the data-register field for each retained
form. The table has 72 ordinary accesses and six AArch64 post-indexed
forms. A matching access at displacement zero can consume a following
advance of the same width when no other edge enters the advance. The
remaining count is still decremented. Emission uses the checked-in
table. The generator also checks cursor arithmetic and the comparison
identities for loop backedges with bitvectors.

Buffer functions preserve stable register assignments across branches.
Loop nesting weights reads and writes when registers run out. Repeated
wide literals can occupy spare registers across iterations. The x64
allocator solves liveness across backedges before reusing shift
intermediates. The emitter can repeat the size test at the bottom of
a loop after the initial zero-trip check. For short x64 bodies advancing
8 or 16 bytes, a 32-byte guard can cover multiple consecutive steps.
The body must preserve the step order, use only zero displacements and
avoid reading the changing count. The original loop handles the remainder.

`make functioncheck` checks table regeneration and runs guarded Linux
executables on all three targets. The [measurement guide](../benchmarks/meaning/README.md)
describes the cases. These checks cover concrete executions. The parser's
bound analysis, encoder field substitution, register allocation, grouping
and ABI preservation remain outside the local SMT proofs.

## Two-buffer maps

A separate function form maps two equally sized byte ranges. The first
range is the destination and the second is the source. The third
argument bounds both. Parameter names are arbitrary and distinct.

```text
meaning parity(d: bytes, s: bytes, n: u64) -> bytes
    map d = d ^ s
end
```

The one statement names the returned destination. For each byte index
from zero through n minus one, its right side reads the original bytes
of both ranges, even if the ranges overlap. Only destination bytes
change. Source addresses inside the destination see those changes after
the call. Zero length performs no memory access. Supported forms are

| Statement | Effect |
|---|---|
| `map d = s` | Overlap-safe copy, as in [move](../examples/meaning/move.meaning) |
| `map d = s disjoint` | Copy with a non-overlap precondition, as in [copy](../examples/meaning/copy.meaning) |
| `map d = d ^ s` | XOR into the destination, as in [parity](../examples/meaning/parity.meaning) |
| `map d = d & s` or `map d = d \| s` | Combine corresponding bytes with AND or OR |

An optional final `disjoint` on any form promises non-overlapping
ranges. The compiler omits the direction test in that case. Violating
the promise is outside the contract. Byte maps do not allow other
statements, arbitrary pointer arithmetic or independent lengths.

The native ABI is `unsigned char *f(unsigned char *d, const unsigned char *s, uint64_t n)`.
The caller supplies readable source bytes, writable destination bytes
and, for binary operations, readable destination bytes. Both ranges
must lie in ordinary memory with non-wrapping one-past addresses.
The machine returns the original destination pointer. Speed layouts
require support for unaligned 64-bit accesses. Use `--rank size` for
byte-only access on strict-alignment machines.

The interpreter takes two initial snapshots as exact-length hexadecimal
strings plus a numeric count up to 32,768. It prints the destination
as lowercase hex with the prefix `0x`. This interface describes values,
so it cannot check pointer identity or the non-overlap promise. The
native harness exercises actual aliases and checks the returned pointer.

```sh
build/fiatm eval-meaning examples/meaning/parity.meaning 0x1234 0x2244 2
build/fiatm synth --target x64 examples/meaning/move.meaning --trace
```

The first command prints `0x3070`. The C and C++ ports share the
reference parser. Python, Rust, TypeScript and Lean interpret the same form
independently.

### Selecting a map

[The generator](../tools/function_maps.py) tries source-only and
two-load components with the discovered register and memory families.
It symbolically executes actual Fiat meanings, comparing the final
array to bytewise snapshot stores on an arbitrary initial memory.
Wrong widths, operations or register effects fail the check. These
queries identify the old-destination dependency and legal chunk widths.

A second search tries both directions for each address relation.
Z3 checks for a destination write at i equal to a future source read
at j under the length and non-wrap preconditions. The accepted orders
are forward for d at or below s, backward for d above s, and forward
for promised disjoint ranges. Within a chunk all loads precede its
store. The largest contiguous set of verified word displacements
yields four word operations per 32-byte iteration, then an 8-byte
loop and a byte tail. Size mode uses only the byte loop. All other
rank modes share the wider layout.

The operation grammar, ABI homes, branch and induction templates,
address relations and candidate widths are supplied. No function
name participates in selection. The compiler indexes a generated
layout by target, operation, alias promise and rank class and copies
its bytes. Offline checks compare the assembled local components and
the complete emitted byte sequence. The SMT proofs cover local
memory effects and order safety. Bounds checks in loop control,
ABI glue and execution of the complete function are tested
differentially. See the [systems measurements](../benchmarks/meaning/README.md#r20-two-buffer-maps).

## Compiling register results across ISAs

Use `fiatm synth --dag` for a straight-line graph whose operations come
from ISA meanings. Each node computes the bits written to one general
register. For example, [shared.dag](../examples/meaning/shared.dag)
uses three instruction libraries in one graph.

```text
rv64.andn.reg.reg.reg 0 1
x64.add.reg.reg 3 2
a64.asrv.reg.reg.reg 4 1
rv64.mul.reg.reg.reg 5 3
```

Inputs 0, 1 and 2 are the three unsigned 64-bit arguments in the target
ABI. The first line defines value 3 as argument 0 AND the complement
of argument 1. Both the addition and the final multiplication read it.
The shift uses AArch64's arithmetic right shift with a masked count.
The last value is the return value. To compile the graph, run

```sh
build/fiatm synth --dag --list
build/fiatm synth --dag x64 examples/meaning/shared.dag
build/fiatm synth --dag a64 examples/meaning/shared.dag
build/fiatm synth --dag rv64im examples/meaning/shared.dag
```

The list gives the key, input count and target sequence lengths in
x64, AArch64, RV64IM order. Zero means no verified value implementation
on that target. The lengths exclude register moves, spills and return.
Keys retain the source mnemonic and operand classes. A number in a
key fixes an immediate. Inputs follow the order of the register
captures that the result reads. This includes the old destination for
a destructive operation or merge. An implicit CL input comes last.
The result follows the source's signedness and partial-write rules.
For example, `rv64.addw.reg.reg.reg` sign extends its low word.

One line defines one value. Use `const 0xff` or `const 255` for a literal.
Use earlier value numbers for inputs. Blank lines do not consume a
number. The limit is 64 nodes and 255 bytes per line. The command
writes hex and rejects invalid references and unsupported operations.

The C interface is in [fiat/dag.h](../ports/c/include/fiat/dag.h).
Link [libmeaning](MEANING_API.md#direct-machine-code) and use
`fp_dag_find` to resolve names once per build. A negative ID means
an unknown key, ID zero constructs a literal. Initialize unused fields
to zero. `fp_dag_emit` takes an array in definition order, a target
and a separate buffer of at least `FP_DAG_BYTES`. It returns the number
of bytes written or zero on failure. IDs are local to a build.
A graph that expands into several operations per node may need a
larger buffer. Use `FP_DAG_EXPANDED_BYTES` for the worst case. Discard
the contents on failure.

### Late-bound immediates

A key ending in `.imm` takes one value number and one literal.
For example, [immediate.dag](../examples/meaning/immediate.dag) uses a
negative offset, an integer multiplier and a word shift.

```text
rv64.addi.reg.reg.imm 0 -1234
x64.imul.reg.reg.imm 3 0x12345
rv64.srliw.reg.reg.imm 4 13
rv64.add.reg.reg.reg 3 5
```

In C, set `a` to the input number, `b` to zero and `literal` to the
64-bit value. `fp_dag_domain(id)` gives the field width, negative for
a signed field and zero for an ordinary key. Sign extend signed values.
The CLI accepts decimal and hexadecimal values, including a leading
minus for signed fields. Both interfaces reject out-of-range values.

| Source family | Range |
|---|---|
| RV64 addi, slti, sltiu, xori, ori, andi, addiw | −2048 to 2047 |
| AArch64 lsl, lsr, asr | 0 to 63 |
| RV64 slli, srli, srai | 0 to 63 |
| RV64 slliw, srliw, sraiw | 0 to 31 |
| x64 imul | −2147483648 to 2147483647 |

The generator tries direct encodings for unsigned fields up to 63
and signed values from −32 to 31, subject to the source range. Each
entry needs both bytes from Fiat and a matching register result.
When no entry exists the emitter loads the constant into a scratch
register. The reported length counts operations in the general
sequence, excluding loads of constants, moves and spills.

The graph uses the same ABI helpers as the function compiler. Its
input is separate from the structured function grammar. It discards
condition flags at each node boundary. It cannot represent traps,
memory effects, branches or multiple outputs. For a contract on
architectural state use `fiatm synth LIB MEANING`.

### Discovery and verification

[The generator](../tools/function_dag.py) reads the bound Fiat rules.
It probes distinct registers, collects dependencies from the symbolic
result and checks a second binding in a scratch register pair. It
excludes paths with other register writes, external effects, implicit
state dependencies or undefined results. A guarded division is eligible
only if the path and a zero divisor are jointly unsatisfiable. The
integer flag state can change within a sequence.

The offline search tries operand permutations, single components, pairs
that keep the second input alive and flag producers followed by a
conditional result and an optional unary operation. Concrete signatures
filter candidates. Acceptance requires identical simplified bitvectors
or an unsatisfiable disequality in Z3. Unknown rejects the candidate.
Fiat probes supply the bytes. The local proofs rely on the library
meanings. They do not establish encoder correctness, correctness of
register allocation or equivalence of a whole machine-code function.

For the listed families the generator reads the assignment expressions
before constant folding. It treats the immediate as a second symbolic
input and checks the result against ordinary bindings at sampled values.
The generator probes either side of positive and negative powers of
two. It accepts a signed or unsigned range only if every probe agrees.
This infers bounds for contiguous fields. It cannot establish that
there are no holes between probes. The graph specifies the register
value over that range and does not promise a source encoding.
The search can compose two operations with the same immediate before or
after a register operation. For narrow fields it also tries previously
verified unary results on both sides of a register operation and checks
the composition across the legal field. It never inserts sampled values
as assumptions in the equivalence check.

For uncovered values the generator walks the unfolded bitvector term.
It matches subexpressions to results already available on all targets,
shares repeated subexpressions and checks the whole composition against
the original result. It stops at 96 nodes per recipe. The emitter
uses recipes only where a target lacks a shorter cover.

For conditional values, the search enumerates Boolean functions of
a mask and two data bits to find a selector. It lowers comparisons
through portable register results. For shifts where a count can exceed
63 it tries a guarded version to preserve the IR's zero result.
Two structural transformations propose parallel pairwise reduction
of uniform bit lanes and balanced search through ordered bit tests.
These are explicit search strategies. No opcode name selects them.
Every successful composition must pass the same equivalence check.

For recipes under 20 nodes, allocation sees the temporary values and
the original graph together. Expansions over 256 total nodes use a
heap buffer. For longer recipes, regeneration compiles
[`dag_fragments.c`](../tools/fm/dag_fragments.c) with the host C
compiler. The helper runs the graph allocator once on each recipe.
The resulting straight-line code saves and restores the registers it
borrows and leaves the result in the accumulator. The emitter copies
these bytes inline. This reduces compilation time and can increase
code size. Fragment allocation and binary execution are tested against
the Fiat VM. The bitvector proof covers the expression before allocation.

The search also tries short guarded sequences. It obtains branch
displacements from the encoded lengths, checks the zero and nonzero
arms with the Fiat symbolic interpreter and rejects reachable traps.
On x64 it saves and restores the third argument around unsigned
division. The stack save and restore are ABI glue and require writable
stack space, just like spills. AArch64 can borrow caller-saved x15 for
a quotient. These branches live inside a result implementation.
The graph input remains straight-line.

The target instruction profiles, graph shape limits, scratch convention
and immediate sample are explicit policy in the generator. No solver
runs in the compiler. See [coverage and timings](../benchmarks/meaning/README.md#r31-guarded-results).

## Implementations and checks

[Native builders](MEANING_API.md) in all six ports construct editable
functions, compose helper calls and validate the resulting source in memory.
They also support [direct compilation](MEANING_API.md#direct-machine-code)
to machine bytes using the optional native backend.

All six host commands accept `--eval-meaning FILE [ARG ...]`. For example,

```sh
ports/python/fiat-py --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/c/fiat-c --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/cpp/fiat-cpp --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/rust/fiat-rust --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/ts/fiat-ts --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/lean/fiat-lean --eval-meaning examples/meaning/gcd.meaning 1071 462
```

They print an unsigned decimal scalar or hexadecimal map result and exit 1 on a rejected
program, argument list or execution. C and C++ share the reference parser
and interpreter. Rust, Python, TypeScript and Lean implement the contract
independently. Native emission lives in the C99 `fiatm` tool.

- `make synthcheck` checks both synthesis interfaces and deterministic
  hex/raw agreement. `make portcheck` includes the common language suite
  on the enabled ports. Pass the six paths above to
  `python3 tests/function_check.py` to require all ports explicitly.
- `make functioncheck` on Linux checks regeneration of the selection tables and executes
  native bytes against Python and Clang. It needs Z3, Clang, ld.lld,
  llvm-nm and QEMU user mode for foreign targets. No solver, target
  assembler, Python or LLVM installation is needed to compile a function
  with a built `fiatm`.
- `python3 benchmarks/meaning/run.py --count 10000` measures selection from
  parsed records, parsing plus selection, aggregate Clang process time,
  code bytes and median execution time. It uses freestanding Linux
  executables, one seeded input per generated function and 1,024 inputs
  for each of 17 hand-written C comparisons. Timings include harness
  dispatch. QEMU times only describe those emulator runs. Clang process
  time includes startup and is not an in-process compiler comparison.
- `python3 benchmarks/meaning/ports.py` compares in-process parse and
  evaluation with complete CLI time for the original five examples. Install the five host
  toolchains first. Timing never decides a test outcome or code choice.

## Where selection comes from

`tools/function_patterns.py` asks the existing single-instruction
synthesizer to implement six binary operations against each target library.
It probes the resulting Fiat assembly for the register fields, checks the
fit over register combinations and emits `tools/fm/function_patterns.h`.
Run it into a temporary file and compare before replacing the header.
On x64, the learner probes all register pairs with a tied destination.
The emitter checks whether the destination overlaps the right input. It
uses the accumulator if overwriting the destination would lose that input.

### Immediates and branches

`tools/function_folds.py` generates `tools/fm/function_folds.h`. It asks
the single-instruction synthesizer for examples with a literal operand
of 7, varies the last encoded operand and rejects illegal assemblies.
Two sample inputs narrow down which operator and source constant each
form might implement. The generator then runs the instruction meaning
symbolically and asks Z3 for a counterexample over the full 64-bit input.
It retains a match only after an unsatisfiable result. It also checks
register substitutions against the assembler. The table covers selected
right operands between 1 and 63. A membership mask guards every entry.
Other constants use the ordinary register path.

For instance, AArch64 can compute `x & 15` by extracting four low bits
into a 32-bit destination. The symbolic check includes the zero extension
of the write. No source rewrite for low masks appears in the selector.

For a comparison used only as a condition, the generator matches the
negation of the source predicate against branch meanings. It composes
a comparison with each candidate flag consumer on x64 and AArch64 and
tries both register orders on RV64. This produces 18 condition choices.
Native layout, branch ranges, test-against-zero forms, division, shifts
and ABI handling remain explicit C code. An immediate fallthrough test
can suppress a redundant zero-divisor check only if no other edge enters
the division. The trace reports these decisions.

The local SMT checks cover selected instruction results and predicates.
Allocation, register substitution and branch displacement encoding are
tested through execution. There is no end-to-end equivalence proof.

The allocator keeps stable homes across control-flow edges, uses volatile
registers and allocates a private frame for spills. When a straight-line
function exceeds its register bank, a last-use scan lets an output take a
dying input's home. The compiler reserves scratch registers so a spill,
a tied operand and an implicit division result cannot overwrite live
arguments. Branch distances fit by construction under the record limit.

## Register selection and fusion

Run `make functioncheck` after changing the integer libraries. It regenerates
`tools/fm/function_regions.h` with `tools/function_regions.py` and compares
the result byte for byte. The generator inspects register writes in the
bound meanings. It checks the supported register field layouts against Fiat
encodings and asks Z3 for a counterexample to each proposed result.

- For a two-way choice, compose a comparison with a conditional write.
  Try both comparison orders and match the merged result against the six
  source predicates. On x64 a move preserves flags and sets the false
  value before the conditional write. AArch64 reads both alternatives.
  RV64IM keeps branches.
- For AArch64 four-register writes, try both orders of a two-operation
  expression over the same operators. The selected rows implement
  `a*b+c`, `c+a*b` and `c-a*b`. The result must be returned directly.
- For x64 unary immediate forms, extract candidate shift counts from the
  symbolic result and compare with the OR of two shifts of the same input.
  The 63 matches each have their own checked count pair. The compiler
  requires a straight line and both intermediate values to be dead after
  the OR. A later read before redefinition prevents the fold.

Conditional selection covers terminal register copies, returns, diamonds
and a nested early return. The emitter checks branch targets and counts
incoming edges before skipping records. It never speculates an arm
containing division or a loop. In a nested choice the earlier return has
priority even when the two predicates are simultaneously true.

On x64 a value consumed immediately on the left can stay in the accumulator
if there is no competing use. A register-only straight line may borrow the
second scratch register. Allocation retries with that register reserved
if any spill would require it. Without division the third argument can stay
in its ABI register. On frameless straight lines without division the
compiler can retain repeated right-hand literals in unused caller-saved
registers. These choices preserve the original meaning language. The
offline proofs do not cover liveness, the allocator or complete functions.

Use `--trace` with `examples/meaning/clamp.meaning` on x64 or
`examples/meaning/msub.meaning` on AArch64 to see selected regions.
An unmatched shape uses the ordinary emitter.

## Bounded reductions

Run `build/fiatm synth --target x64 examples/meaning/stride.meaning --trace`
and look for `reduction op`. The following pattern describes the supported
terminal region. The names stand for distinct scalar variables.

```text
n = n & 63
while n
    x = x + y
    n = n - 1
end
return x
```

The compiler accepts a foldable mask below 64. The update may add or
subtract the counter or a loop invariant, or XOR an invariant. It checks
the decrement, back edge, exit, incoming jumps and returned value.
Functions with buffers, stack frames or division keep ordinary lowering.
Size mode keeps the loop. Other modes apply the replacement when it
matches, without predicting the trip count. The result can cost more
bytes or take longer for very small counts.

[The generator](../tools/function_recurrences.py) evaluates the loop
directly on samples for each of six binary operations and both sources.
It starts a temporary at the masked count, tries up to three arithmetic,
bitwise or single-bit shift steps, then combines the temporary with the
original accumulator. It retains the first sequence per sample vector.
This pruning can miss solutions. There are no supplied closed forms.

Z3 checks zero trips and the one-step recurrence for each count through
63 with symbolic 64-bit accumulator and invariant. The generator separately
composes the Fiat instruction meanings on representative register homes.
`make functioncheck` checks those bodies against emitted bytes between
the mask and ABI return and regenerates the table. These checks cover
the replacement expression and representative instructions. Register
assignment, region recognition and complete functions still depend on
differential tests.

The C and C++ parser reads tokens as slices of the caller's text. The
parsed program owns its name and records. Callers may release the text
after parsing. The language and the other ports' parser contracts are
unchanged.

### Partitioning two updates

A bounded loop can contain two updates followed by the decrement.
For example, the selector can replace both updates in this function.

```text
meaning pair(a:u64,n:u64,b:u64,k:u64)->u64
    n=n&31
    while n
        a=a+n
        b=b^k
        n=n-1
    end
    return a+b
end
```

[The grammar generator](../tools/function_grammar.py) reads scalar loops
in `examples/meaning` through the Python port. It abstracts register
names into update operators and operand roles, recombines those roles,
and keeps terminals for which the recurrence search finds a proved
implementation. The held-out programs are excluded.

For each ordered pair A,B the generator asks Z3 whether B at one
iteration can exchange places with A at another, preserving both
destinations for arbitrary 64-bit initial values and operands. It varies
destination equality and both directions of cross-reads. Distinct
symbolic inputs include equal input values. Starting with zero iterations,
an extra AB pair can be inserted into the partitioned sequence by
moving A across all preceding Bs. The exchange proof justifies each
move. Order within each group stays fixed, including the countdown
values. Each group then uses its own checked recurrence. This gives
25 separate-destination and 17 shared-destination productions.
For example, two additions to one accumulator can be separated.
An addition and an XOR on the same accumulator generally cannot.

`make functioncheck` rechecks the table and compares emitted bodies
with concatenated verified components under representative register
assignments on all three targets. Use `--trace` to see the partition
and the selected reductions. A terminal join can use one ordinary
binary ALU operation before returning. A live counter, unsupported
dependency or missing encoding keeps the ordinary loop. The two-update
search space and the stable partition strategy are supplied by the
implementation. The grammar's legal combinations are discovered.

### Ordered coupled updates

When a consumer reads a producer that changes in the same iteration,
swapping updates across iterations can change the result. For example,
with `n=1` the loop below adds the original `y` to `x`. Reversing the
two assignments adds the updated `y`.

```text
meaning chain(x:u64,n:u64,y:u64,z:u64)->u64
    n=n&63
    while n
        x=x+y
        y=y+z
        n=n-1
    end
    return x
end
```

[The offline search](../tools/function_coupled.py) takes candidate
operators from the existing training vocabulary. It runs both orders
on isolated unit inputs, recording the response of each output as a
function of the count. A breadth-first search indexes small temporary
programs by these responses. It starts at the count, applies up to
three steps, combines with an input and updates an accumulator. Search
supplies no closed form for either order.

The supplied decomposition tries three components, updating x from y,
then x from z, then y from z. This is a substantive restriction on
discovery. It favors separable responses. Keeping one candidate per
sample vector can also lose solutions. The generator tests mixed
inputs, then asks Z3 for a counterexample to the zero-trip case and
the one-step recurrence for both outputs at each count through 63.
Initial values of x, y and z are symbolic 64-bit words. The eight
accepted programs cover addition and subtraction in both orders.

The selector checks the alias relation, operator pair, order, region
boundaries and live counter. The producer must read an invariant distinct
from both destinations and the counter. A direct return that cannot
observe the producer omits its final update. A join keeps both results.
Size mode keeps the loop. Unmatched pairs continue through the existing
partition or ordinary emission paths. Look for `coupled old` or
`coupled new` in `--trace` to identify the version read by the consumer.

The component checks compose Fiat instruction meanings for representative
ABI registers. They check preserved inputs and private scratch use.
`make functioncheck` compares emitted body bytes for both a projection
and a join to the concatenated checked components on all three targets.
These local proofs rely on the existing region matcher, register
allocation, mask and return lowering. Differential tests cover those
parts of the compiler.
