# LLVM bitcode

Fiat reads and writes raw LLVM bitcode. The [ISA catalog](isa/llvm.json)
counts serialized instructions. A wire rule encodes one record. A typed rule
also has an executable `means` clause. The expression importer accepts a subset
of those rules.

## Assemble a function

Save this as `min.fi` in the repository root.

```fi
include "lib/llvm.fi"
llvm.function "minimum"
    llvm.icmp.ult v2, v0, v1
    llvm.select v3, v2, v0, v1
    llvm.ret v3
llvm.end
```

```sh
make build/fiat
build/fiat min.fi min.bc
opt -passes=verify -disable-output min.bc
llvm-dis min.bc -o -
```

A module holds one straight-line C function returning i64. Arguments `v0` and
`v1` are i64. Define results in order from `v2` through `v31`. Comparisons
produce i1. Select takes an i1 predicate and two i64 values. Trunc narrows
i64 to i32. Zext and sext widen i32 back to i64. Freeze preserves a defined
i64 value. A return writes the `result` scalar in the Fiat model.

All 13 unflagged integer binary operations have i64 meanings. They describe
values on defined inputs. For a shift count above 63, division or remainder
by zero, or signed division or remainder of the minimum integer by −1,
the local model yields `undefined`. This loses LLVM’s distinction between
poison and undefined behavior. Never use these equations to move an
operation across a guard, prove poison propagation or freeze poison.

## Resolved meanings

The catalog contains 67 serializable instruction IDs in LLVM 23.1.8.
It covers 66 LangRef headings because LLVM splits `br` into two IDs.
Intrinsics use call records. Types, metadata, attributes, constants and
abbreviations have their own records outside this count.

Every ID has an executable Fiat meaning for at least one operand profile.
The generator checks the ID set against Instruction.def. Of the 119
patterns, 29 attach to typed assembly rules. The other 90 are standalone
`means` declarations for decoded operations, like the portable Lira
meanings. A raw relative value ID cannot stand in for an SSA value.
Resolve types, references, block addresses and layout before binding a
meaning. For example, after resolving the operands of a 64-bit load,
run this from the repository root.

```sh
PYTHONPATH=tools python3 - <<'PY'
import means
lib = means.Lib("lib/llvm.fi")
m = means.Machine(lib, fill=0)
m.R["reg"][0] = 16
m.mem.store(8, 16, 42)
ir = lib.bind(*lib.find("llvm.load v2, v0"))
m.run(ir, 100, 1)
assert m.R["reg"][2] == 42
PY
```

These profiles define individual steps. They do not implement an LLVM
runtime or validate arbitrary modules. The expression importer below rejects
steps it cannot lower.

| Family | Operand and execution contract |
|---|---|
| Integer | Defined, unflagged i64 operands. An i1 is 0 or 1. Narrow values occupy the low bits. Use fresh SSA destinations. |
| Floating point | Binary64 bits, round to nearest with ties to even. All 16 fcmp predicates. Fptrunc and fpext convert between binary64 and binary32. Float-to-integer converts toward zero and yields undefined on invalid conversion. Arithmetic uses canonical NaNs. Fneg flips the sign bit. No fast-math flags or constrained intrinsics. |
| Vectors and aggregates | Two i32 lanes or two packed i32 fields, low lane first. Shuffle takes two mask indices in 0 through 3. No scalable vectors, padding or per-lane poison. |
| Addresses | Flat integral 64-bit pointers with valid lifetimes, little-endian memory and valid alignment. Casts preserve bits between equivalent address spaces. GEP takes a signed index, byte stride and field offset supplied by the layout engine. Alloca moves a descending stack pointer with power-of-two alignment. The driver reserves fresh storage and restores the frame on exit. |
| Memory and atomics | Loads and stores of 8, 16, 32 and 64 bits. A single-thread trace orders fences, strong cmpxchg and all 23 atomicrmw operations with a serial counter and ordering code. Cmpxchg returns the old word and a success bit. The model cannot justify concurrent reordering, weak spurious failure, volatile I/O or races. |
| Control flow | Block IDs are executable addresses. Branches save the incoming ID. Switch handles one case and a default. Indirectbr checks two destinations. Phi reads one of two predecessor values. Supply a snapshot for simultaneous phis. Unreachable traps diagnostically. |
| Calls | One word of argument and one word of result. Call and invoke transfer control to the callee, saving continuation and unwind state as appropriate. Ret publishes the result. The driver manages frames, return dispatch and callee effects. Callbr consumes the exit index from the external operation. Vaarg uses a cursor over eight-byte slots. |
| Exceptions | The driver supplies the exception object, selector, personality match and funclet tokens. Landingpad and resume transfer exception state. Catchswitch dispatches one handler. Catchpad and cleanuppad enter a funclet. Catchret and cleanupret check the token and leave it. Nested activations require the driver to save and restore parent state. |

The runtime inputs above are preconditions. In particular, an operation that
uses an unresolved external call or an unknown memory layout cannot be
certified by evaluating a local equation alone.

## Inspect an existing module

```sh
python3 tools/llvm_bc.py min.bc -o recovered.fi
build/fiat recovered.fi recovered.bc
cmp min.bc recovered.bc
```

The field listing keeps block lengths, abbreviation definitions, record
IDs, encoded operands, alignment and blobs. It accepts raw BC streams,
including Clang metadata. It excludes wrapper headers and object files.
Edits that change lengths or offsets require updating the dependent fields.
Use LLVM to verify edited files. The listing is for inspection and can be
much larger than the input.

For hand-written records, `llvm.module` and `llvm.endmodule` supply the magic.
Use the shared `air.bc.block` and `air.bc.end` writer for nested blocks with
eight-bit abbreviation IDs. In a function block, `llvm.inst.add 2, 1` writes
an unflagged binary instruction with two relative references. Casts take a
relative reference and a type ID. The two branch forms take block IDs and
an optional relative condition. Variable records such as `llvm.inst.call n`
take an operand count followed by exactly n `llvm.operand value` statements.
The caller supplies types, flags, attributes, ordering and value numbering.
Wire rules alone cannot check those invariants. Use `opt -passes=verify`.

## Compile an expression

```sh
make build/fiatm
echo 'unsigned long mix(unsigned long x,unsigned long y){return ((x+y)^y)*x;}' > mix.c
clang -O2 -emit-llvm -c mix.c -o mix.bc
python3 tools/llvm_lower.py mix.bc dag -o mix.dag
python3 tools/llvm_lower.py mix.bc x64 -o mix.bin
```

The last command emits function bytes for the target C ABI. Targets are
`x64`, `a64` and `rv64im`. The importer uses LLVM to verify and print one
i64(i64, i64) definition. It accepts constants, unflagged add, sub, mul,
and, or, xor, shl, lshr, ashr, udiv and urem with a final return. It rejects
other statements including memory, calls and control flow. The existing
[graph limits](FUNCTIONS.md#compiling-register-results-across-isas) apply.
Python and LLVM process startup are outside the native selector timings.

## Compile a scalar module to ELF

The optional C++20 tool reads a verified Linux bitcode module and writes a
relocatable object. Put the matching LLVM tools on PATH, including
`llvm-config`, Clang and LLD. Install the LLVM development
headers and shared library. The object tests run with LLVM 23.1.8 and the
LLVM 18 reader used by Linux CI. Use the newer reader for newer bitcode.

```sh
make build/llvm-object
clang -O2 -fno-vectorize -fno-slp-vectorize -emit-llvm -c mix.c -o mix.bc
build/llvm-object tools/llvm_covers.json mix.bc mix.o
llvm-objdump -dr mix.o
make llvm-object-check
```

To amortize process startup, pass more independent input/output pairs
after the first pair. Use distinct output paths and keep them separate
from all inputs. Threaded LLVM builds compile up to two modules at once.
Each has a private LLVM context and symbol tables. Either worker can
take the next module in a window of eight results. The command writes
files in argument order through the last success before the first error.

Use a target-specific Clang triple and sysroot when compiling C for a
different machine. The module data layout determines field offsets. Link
the output with the matching Linux C ABI and static runtime. This path
supports x86-64 System V, AArch64 and RV64 Linux LP64D. The RISC-V test
uses an LP64D sysroot. Scalar floating point requires F and D.

LLVM reads and verifies the module. Fiat selects code using the eleven
portable covers in `tools/llvm_covers.json`. Add, subtract, multiply, AND,
OR and XOR use the generated register and small-immediate forms from
`fiatm`. A single-use integer comparison can feed a branch directly.
Equality and unsigned branches reuse the generated false-edge table.
Signed conditions, constant shifts, memory, addresses and ABI transfers
use explicit target encodings. Variable shifts rebind the registers of
one-instruction DAG covers. x86-64 reserves CL at the shift and RDX at
unsigned division. LLVM excludes division by zero on defined executions.
A matching unsigned remainder later in the same block can reuse the
second result of x86-64 DIV. Signed division and some intrinsics still
use fixed-register graph recipes.

On x86-64 the backend can fold a scaled index plus displacement into
a memory operand. On x86-64 and AArch64 it can also place min, max and
nonzero trailing-zero counts in allocated registers. Short nonvolatile
`llvm.memcpy` calls of at most 32 bytes use scalar accesses covering
exactly the requested bytes. The Linux targets must support unaligned
accesses for unaligned inputs. Variable-length copies and `memmove`
continue to call the C library.

The compiler writes Linux ELF64 objects in process. It patches local
branches and emits relocations for the linker. No assembler or LLVM code
generator runs. The existing [Fiat object library](../lib/elf-obj.fi)
serves assembly programs with text and text relocations. The bitcode
backend also needs writable data, data relocations, local symbols and
RV64 LP64D flags. Its native writer uses Linux `<elf.h>` on little-endian
hosts. Out-of-range local branches fail compilation.

The allocator walks backward from uses to definitions, accounting for
phi inputs on incoming edges. Folded comparisons and constant address
offsets keep their inputs live through the consuming instruction.
The allocator records live segments per block. It ranks values by
weighted uses per live span, with extra weight in nested natural loops.
The weighting only affects preference. Liveness and clobber masks decide
which registers are legal. Phi sources and destinations prefer a shared
register. At each edge, moves that preserve all pending inputs go first.
One reserved register breaks cycles. Globals can hold pointers to other symbols,
including function pointers. Calls pass integer and pointer
arguments in registers and on the stack, and up to eight scalar floating
arguments in registers. The benchmark links libc for
allocation, byte copies, I/O and other external functions.

Use this backend on the tested scalar C subset. It assumes defined
executions, integral pointers, static stack allocations aligned to at most
16 bytes, ordinary Linux calling conventions and non-PIC code. It has no
general lowering for poison, custom calling conventions, exception
handling, TLS, synchronization, arbitrary vectors or strict floating
point. It cannot compile arbitrary bitcode. The compiler rejects unsupported
opcodes, but the verifier cannot check every profile assumption for you.
The [codec benchmark](../benchmarks/meaning/README.md#r41-loop-tests-and-register-pairs)
checks complete upstream programs and measures the costs of these choices.

## Lower scalar floating point and variadic calls

The [standalone SQLite build](../benchmarks/meaning/README.md#r64-standalone-sqlite)
passes a complete bitcode module to `llvm-object`. The backend uses the
Linux FP argument and result registers. It tracks the first two lanes
inside a basic block and forgets their contents at calls and block
boundaries. An immediate single consumer in the same lane can use the
value without a copy through an integer register. Other values retain
their normal register or stack location.

### Derive binary FP forms

`tools/llvm_fp_forms.py` binds the resolved add, subtract, multiply and
divide meanings in `lib/llvm.fi`. It uses the same primitives at width 32
for float. For each target it enumerates native register rules, binds the
two scratch lanes and checks the candidate's executable meaning. The
instruction names come from those rules. The ABI lane assignment,
transfers, conversions and comparisons are still handwritten.

Z3 checks the surrounding logic with an uninterpreted function for the
shared arithmetic primitive. The function takes both operands and the
rounding mode. NaN inputs yield NaN, and the check compares results after
canonicalizing NaNs. It checks all paths for traps, control flow, memory,
source preservation, rounding controls and RV64 single-precision boxing.
The destination's upper lanes and exception status can change. This
checks the mapping under the stated assumptions. It does not prove the
IEEE primitive, the encoding or the hardware implementation.

The generator also runs 121 operand pairs per form through the concrete
VM, including signed zeros, subnormals, infinities and both kinds of NaN.
Fiat assembles the accepted statements offline. `make llvmcheck` checks
the generated header byte for byte. At compile time each selection reads
one four-byte entry. See the [SQLite comparison](../benchmarks/meaning/README.md#r65-sqlite-comparison).

### Floating-point and call limits

The profile assumes the default FP environment, round-to-nearest-even,
gradual underflow and unobserved exception flags. It covers add, subtract,
multiply, divide, all 16 comparisons, sign negation, absolute value,
binary32/binary64 conversion and integer conversions through binary64.
Sign operations preserve NaN payloads. Arithmetic follows the target's NaN
behavior. `llvm.fmuladd` can round twice. `llvm.fma`, constrained operations,
extended formats and arbitrary FP intrinsics remain unsupported.

Variadic definitions require a fixed prefix of integers and flat pointers
that fits the argument registers. The prologue saves unnamed arguments
before assigning parameter locations. SysV uses AL for the vector count,
AArch64 keeps separate general and vector register areas, and RV64 places
unnamed double arguments in the integer sequence, contiguous with stack
arguments. The test links callers and callees in both directions with
Clang and also links two Fiat objects together.

For switches with at least eight cases, at most 4,096 table entries and
at least half the entries occupied, the emitter subtracts the lowest
unsigned key and checks the index before reading a relative displacement.
Holes use the default edge. Targets that need phi copies use edge stubs.
Sparse switches keep the comparison chain.

## Emit aligned scalar accesses

For ordinary coherent Linux memory in address space zero, the emitter
accepts naturally aligned volatile loads and stores of integers, flat
pointers, float and double. System-scope monotonic atomics, including
volatile atomics, support integers and flat pointers. Each uses one
native access of 8, 16, 32 or 64 bits. The LLVM instructions retain their
ordering markers so optimizations that require simple accesses skip them.
Other atomic orderings, fences, read-modify-write operations and device
memory remain outside this profile.

The [SQLite benchmark](../benchmarks/meaning/README.md#r63-mixed-sqlite)
exercises these access rules in a single-threaded build. Its output checks
do not establish concurrent correctness.

## Select fixed integer vectors

R126 accepts a private pair of plain loads, one operation and a plain
store in the same block. Integer lanes may be 8, 16, 32 or 64 bits.
The default targets are SSE2 and NEON at 128 bits. A 256-bit x86
operation requires an explicit `+avx2` function feature. The caller
must run the object on compatible hardware. No runtime dispatch is
inserted. The emitter checks disabled features and declines strict
alignment and `noimplicitfloat` functions for these packed forms.

SSE2 also covers `llvm.{uadd,usub,sadd,ssub}.sat` on 8- and 16-bit
lanes. The scalar fallback supports these widths on all three targets.
NEON saturation affects FPSR.QC, so it needs an additional state
contract before it can enter this table.

The selector recognizes modular arithmetic, bitwise operations,
sign-extended comparison masks, min/max intrinsics and compare/select
pairs, plus zip, unzip and transpose permutations. The available subset
depends on the target and lane width. Both inputs must be private to
the operation. The emitter sinks the two reads through a bounded list
of pure instructions and performs both before the write. It allows
unaligned and overlapping buffers in ordinary address-space-zero memory.

The register allocator sees three integer pointers. Registers 1 and 2
of the SIMD bank hold the inputs and register 1 holds the result.
The emitter reserves both against x86 spill allocation and invalidates
the byte-mask broadcast. Memory transfers and AVX upper-lane cleanup
use the backend's encoding code. The packed arithmetic instruction
comes from the generated table.

`--no-packed` disables the new selector. `--packed-copies` additionally
tries single and paired vector copies. The latter is experimental.
Neither option disables the existing SIMD byte masks.

When no form matches, the backend expands supported operations into
scalar lanes. These include simple transfers, phis, integer arithmetic,
comparisons, selects, integer casts, constant shuffles and broadcasts,
fixed inserts and extracts, and add, and, or, xor and unsigned maximum
reductions. Scalar expansion keeps loads at their original positions.
The limit is 64 lanes. Scalable vectors, vector calling conventions,
arbitrary intrinsics, masked memory operations and ordered vector
accesses remain outside this profile. Unsupported cases fail compilation.

### Refresh SIMD costs and proofs

`tools/simd_costs.tsv` records scheduling estimates for the generated
SSE and NEON rules with `@prove lanes`. The source is LLVM 23.1.8's
Skylake and Neoverse N1 models. The refresh script assembles the
fixture with Fiat, disassembles its bytes with llvm-mc and asks
llvm-mca for latency and micro-ops. These are model estimates. Other
cores can differ. The ISA generator consumes the snapshot offline.
An absent cost excludes a candidate. AVX2 uses the existing x64-ext
annotations. From the repository root with the LLVM tools on PATH:

```sh
make build/fiat
python3 tools/simd_costs.py > build/simd_costs.tsv
diff -u tools/simd_costs.tsv build/simd_costs.tsv
python3 tools/llvm_simd.py > build/llvm_simd.h
cmp tools/llvm_simd.h build/llvm_simd.h
```

Review changes to the snapshot before replacing it. Regenerate the
x64 and a64 libraries with tools/gen_isa_rules.py after changing costs.
For direct forms the miner interprets the SSE and NEON two-half
meanings. AVX2 uses the generated rule's `@prove words` transfer and
lane width. Signatures filter candidates. Z3 checks equality on all
input bits. The table retains the lowest latency, then fewest micro-ops,
then lexicographically first statement among proved candidates.
The proof covers the register operation. Allocation, addressing,
instruction bytes and feature selection rely on differential tests.
See the [R126 results](../benchmarks/meaning/README.md#r126-fixed-integer-vectors).

## Loop spills

On x86-64 put `--loop-spills` before other options. For example,
on a BMI2 target run

```sh
build/llvm-object --loop-spills --chain-blocks --split-guards --delay-reads --bitstream tools/llvm_covers.json input.bc output.o
```

For a non-phi value defined in a loop, the allocator counts the
definition as well as the uses when estimating spill traffic.
It counts an in-loop use twice if the consumer after folding is a
load or an address calculation. A reload there can delay the next
memory access. The `weighted addresses` counter records these uses.
Like a phi, a loop definition pays a length penalty of at most
eight positions. This cap affects the ranking only. The register
must still be available throughout the live range.

The allocator tries to give a spilled phi and its spilled loop
input the same stack slot. It takes high-frequency edges first
and checks the inclusive live segments of every pair of members
before joining two groups. It stops trying merges after 16 segment
comparisons per program position across the function. Slot assignment
checks 64 slots together. If four banks fill up, the whole function
returns to ordinary interval coloring. The `joined slots` counter
counts successful merges.

For spilled address calculations and integer casts in loops, the
allocator also looks for a spare register from the definition through
one or more early uses. It scans at most 48 positions in the same
block, excluding the terminator. The stack store stays in place.
Only scheduled uses after emission of the definition see the register.
Calls, phi edges and later uses still read the canonical home.
The `prefix reads` counter counts operand substitutions.

With `--loop-spills --bitstream` the x86-64 emitter can also carry
a byte address across a loop. For an address of the form
`base + index + extend(state)`, a header probe can read through
`(base + extend(state)) + index`. Only the entry and one changing
latch input need to compute the parenthesized address. Other
inputs reuse it. The base must be loop invariant. The remaining
address calculations must each have a dominating use outside
the header where the compiler can place them. This transformation
does not speculate loads. It supports sign and zero extension
from i32 and uses no additional CPU features. The log reports
`carried addresses`. The alternative SSA representation mode skips it.

When combined with `--bitstream`, the allocator also considers
RAX, RDI and RSI for a spilled scalar defined and consumed within
one loop block. It allows a distance of up to 80 positions from the first read
of the definition through the final use. A temporary is eligible
only if every intervening operation leaves that scratch role free.
For example, a folded memory index may need RAX for reloading or
extension. An unknown use, a call without a recognized register
form or an overlapping reservation excludes the register.
The value stays in its chosen register for the entire interval.
The `temporary ranges` counter counts these allocations.

This mode also uses the proven zero upper half of BMI2 word
results directly. The existing target-feature check still applies
to BMI2 instructions. The scalar register reservations themselves
do not require BMI2.

## Chain loop blocks

Use `--chain-blocks` to try a different emission order for
x86-64 functions with loops and at least eight blocks. For example,
on a BMI2 target run

```sh
build/llvm-object --chain-blocks --split-guards --delay-reads --bitstream tools/llvm_covers.json input.bc output.o
```

The emitter ranks edges from blocks with one or two successors.
It takes the lower endpoint frequency and doubles it when both
blocks have the same innermost loop, including two blocks outside
loops. A single successor triples the weight since fallthrough
can remove the jump. The pass uses profile estimates when available and
otherwise weights each nesting level by four up to depth five.
These weights are layout heuristics.

After building the chains, the emitter groups three-block
innermost loops with a preheader. The header can go directly
to the latch or visit a private side block first. When all three
blocks branch conditionally and only the header can have phis,
the order becomes header, side, latch. The first position of the
three in the chain order determines where this group begins.
Explicit branch weights on the header or the side block disable
grouping. The log reports the number of `grouped loops`.

On x86-64, pass `--pair-cycles` immediately after `--chain-blocks`
to try two iterations per backedge before allocation. The second
iteration starts only when the first latch would jump back. Each
copy still has both exit tests. The emitter places the two groups
of three blocks next to each other. This option increases code
size and can slow down some inputs. It is off by default.

The matcher requires an innermost triangle with a preheader, a
private side exit and at most 48 instructions. Any values exported
from the body must leave through the side exit. A phi on the other
exit may take a loop-invariant value from the latch. Calls, volatile
or atomic accesses and weights on the first two branches exclude
the loop. The pass skips size-optimized functions and SSA
representation mode. It copies at most eight loops per function.
The log reports the number of `paired cycles`.

Before grouping, each chain connects a tail to another chain's head.
The entry stays first. Allocation uses the graph after any pairing,
and branches that need phi copies still emit them. The diagnostic
`chain edges` counts joins. Use the [R145 trace
report](../benchmarks/meaning/README.md#r145-chain-loop-blocks-by-edge-weight)
to check executed jumps and the hot code footprint.

## Fold loop memory updates

On x86-64, place `--loop-updates` before `--split-guards`
and after any block layout options. It also works on its own.
Inside a loop, the selector looks for three adjacent operations.
An ordinary load feeds a binary operation with a constant, then
a store writes the result to the same pointer. Both intermediate
values must have a single use. Only i32 and i64 in address
space zero qualify. Ordered, volatile and atomic accesses stay
separate. The resulting read-modify-write has no LOCK prefix.
It provides no synchronization.

The offline [unary search](../tools/llvm_unary.py) solves for
literals under the LLVM and x64 register meanings. It allows
a memory destination only for a matching BASE read/write
alternative with the same opcode and ModRM extension in the
vendored Intel XED data. The [memory check](../benchmarks/meaning/memory_updates.py)
verifies the projected array effect under that correspondence.
Run it with `PYTHONPATH=tools` and `--native` on Linux x86-64
to compare against register sequences. The compiler counts
`memory updates` and can use a scaled index when both pointer
uses collapse into one access.

## Split compound guards

Prefix the x64 options with `--split-guards` to try two conditional
branches for a pair of integer comparisons. For example, use
`--split-guards --delay-reads --bitstream` on a BMI2 machine.
`tools/llvm_guards.py` checks the x64 condition codes against LLVM
predicates. It then searches for a stopping value on canonical i1
operands and compares the extra jump with the saved Boolean work.
Regenerate `tools/llvm_guards.h` by redirecting the script's stdout.

Only a single-use operation immediately before a branch qualifies.
The second comparison must immediately precede that operation and
have no other use. The pass also moves adjacent single-use ordinary
loads into the second block if that comparison consumes them. It
leaves stores, volatile and atomic accesses in place, repairs both
successors' phi inputs and drops the old branch weights. The solver
checks the predicate identities. It does not prove the CFG edits,
instruction scheduling or a runtime gain.

## Delay reads across private writes

For x86-64, `--delay-reads` enables [private field removal](#eliminate-unread-private-fields)
and tries to shorten live ranges. Use it before the normal option.

```sh
build/llvm-object --delay-reads --bitstream tools/llvm_covers.json input.bc output.o
```

R134 (#150) moves an ordinary integer load to its first consumer
when all consumers use it in one other block. It can move a constant
address offset and single-use zero extensions with the load. The
address must trace back to an argument, global or loaded pointer.
The pass checks all paths back to the original load. It can cross
writes through private stack pointers whose addresses never escape.
Calls, ordered accesses, other side effects and cycles back to the
destination without the original load block the move.

The pass considers loads with up to four uses. It follows up to
16 address calculations, 256 instructions and 256 predecessor edges
per candidate. A failed check leaves the read in place.
See [the measurements](../benchmarks/meaning/README.md#r134-delayed-reads).

## Eliminate unread private fields

On x86-64, place `--private-fields` before the usual option to try
R133 (#150) on fixed stack objects up to 4 KiB. For example:

```sh
build/llvm-object --private-fields --bitstream tools/llvm_covers.json input.bc output.o
```

The pass runs before loop optimization. It follows at most 256 uses
per object, accepting ordinary loads, stores through the pointer,
lifetime markers and inbounds address calculations. An escape,
atomic access or volatile access stops analysis of the whole object.
The pass removes a store only when every possible byte it writes
lies outside every possible read, regardless of control flow.
The `dead stores` count reports static removals.

Constant offsets must advance or preserve the current lower bound.
With LLVM 19 or later, an unsigned no-wrap dynamic GEP can address
any byte from that bound to the end of the object. Inbounds alone
allows negative indices. Older LLVM versions skip objects with
dynamic GEPs. See the [two-input results](../benchmarks/meaning/README.md#r133-unread-private-fields).

## Select bitstream operations on x86-64

Use `build/llvm-object --bitstream tools/llvm_covers.json in.bc out.o`
to try the x86-64 bitstream selector. The caller must supply compatible
hardware. The emitter does no runtime dispatch.

Direct counts use independent per-function `target-features`.
The selector accepts `+bmi` for trailing zeros, `+lzcnt` for
leading zeros and `+popcnt` for population count. Both zero
counts cover i32 and i64, population count covers i64. All
include zero inputs. A missing feature or its explicit negative
keeps the existing lowering. For example, `+bmi2` alone enables
none of these forms. The log records static `direct counts`.
Regenerate the table with `python3 tools/llvm_count_forms.py`
and compare stdout to `tools/llvm_count_forms.h`.

In the same mode a truncation of a register count from i64 to
i32 can share the original home. The total forms produce at
most 64. For a scan that allows poison on zero, require one
consumer that discards the high half itself. The current
consumers are a word addition with a variable second operand
and a constant logical right shift by 1 through 31. The log
counts these aliases as `count views`.

For the BMI2 operations below, the function must explicitly
list `+bmi2` in `target-features`. An absent feature or any
`-bmi2` keeps the ordinary lowering.

The pass recognizes variable shifts of i32 and i64, removes redundant
count masks and extracts low fields from shift-based masks or private
constant tables. Either operand of `and` can supply the mask. If
both match, the selector prefers the right operand to preserve
existing pairings. It schedules a low field and logical right shift
together when they share both inputs in one basic block. The register
allocator may reuse a dying source after its final read. The log counts
static operations. A bit home means a marked output and its two inputs
have register assignments at that operation.

Field selection also accepts `llvm.x86.bmi.bzhi.32` and
`llvm.x86.bmi.bzhi.64` when Clang emits them directly. These
intrinsics use the low eight count bits. Counts at or above
the operand width retain the whole input. Use `--bit-fields`,
`--bit-priority` or `--bitstream` with an explicit `+bmi2`.
Compilation rejects these intrinsics without both gates.

In `--bitstream` mode the generator also finds how many low count
bits determine each result. A single-use integer operation feeding
only that count can use a unary x64 form. A single-use zero extension
between them is allowed. For instance, a 64-bit shift observes only
six bits of `64 - n`, so the count producer can use NEG. BZHI observes
eight bits and rejects that substitution. The normal data path still
requires the full result.

For comparisons, `--bit-shifts` enables shifts alone, `--bit-fields`
adds field extraction and `--bit-priority` raises the allocation
priority of operations sharing input pairs instead of grouping them.
Each option selects a complete mode. See the
[R130 results](../benchmarks/meaning/README.md#r130-bitstream-regions).
Regenerate the offline plans after building Fiat with
`python3 tools/llvm_bitstream.py > build/bitstream.h` and compare
against `tools/llvm_bitstream.h`. Regenerate the companion table with
`python3 tools/llvm_unary.py > build/unary.h` and compare it with
`tools/llvm_unary.h`.

## Select x86-64 vector blocks and bit scans

The default x86-64 path lowers `llvm.ctlz.i32` and `llvm.ctlz.i64`
with an immediate true zero-poison argument to BSR and XOR. For
i32, it clears the upper half before the 64-bit scan. Total counts,
other widths and other targets keep their previous lowering.
`--no-scan` disables the optimization.

`--vector-blocks` additionally tries SSE2 blocks and the experimental
packed copies. `--vector-only` tries both vector changes with the scan
disabled. To enable the saturating subtraction regions as well,
use `--simd-regions` before `--vector-blocks`. Each of these two
options is optional. A bitstream selector may follow them.
For example, to try all three on x86-64, use

```sh
build/llvm-object --loop-spills --chain-blocks --split-guards --delay-reads \
  --simd-regions --vector-blocks --bitstream tools/llvm_covers.json in.bc out.o
```

The function still needs `+bmi2` for BMI2 instructions. Keep
`--vector-only` and `--no-scan` as separate experiments.

A block contains two applications of the same integer operation to
128-bit vectors. It can store two independent results, reuse the same
right input or feed the first result to the left input of the second.
Inputs must be private plain loads in the same block. Only address
calculations and matched operations may separate the first load from
the first store. Two output stores must be adjacent. The emitter
loads all inputs before writing either output and preserves store
order even if buffers overlap.

Run `python3 tools/llvm_simd_blocks.py > build/blocks.h` and compare
with `tools/llvm_simd_blocks.h` to check the offline search. The
[R129 experiment](../benchmarks/meaning/README.md#r129-executed-vector-coverage)
measures the scan and vector options separately.

## Select SSE2 subtraction regions

Use `build/llvm-object --simd-regions tools/llvm_covers.json in.bc out.o`
to try unsigned saturating subtraction on x86-64. The right input
must broadcast lane zero of an inserted i32. Each left input comes
from a private 128-bit load. The result goes to a plain store. The
selector accepts four i32 lanes or eight i16 lanes widened to i32
and truncated after subtraction. Two adjacent stores can share a
broadcast. Both loads finish before either store, even if buffers
overlap. An intervening write blocks the match.

Direct register forms compete with synthesized expressions. The
16-bit winner uses one instruction per output and skips the bias
broadcast. The 32-bit plan still needs a bias and a signed comparison.
See the [R128 measurements](../benchmarks/meaning/README.md#r128-saturating-arithmetic).

Regenerate the plans with `python3 tools/llvm_simd_regions.py > build/regions.h`
after building `build/fiat`. Compare the result with
`tools/llvm_simd_regions.h`. The generator checks the allocated
register expressions and scalar projection with Z3. The native
test in `make llvm-object-check` covers the surrounding loads,
broadcasts, stores and fallback. See the
[R127 measurements](../benchmarks/meaning/README.md#r127-sse2-subtraction-regions).

## Lower SIMD byte masks

The Linux object backend accepts a limited class of fixed vector expressions
whose result is a scalar mask. The x86-64 path uses SSE2 and the AArch64
path uses NEON. RV64 still uses scalar code.

For each output bit, `tools/llvm_vector.h` traces the selected lane back
through casts, shifts, inserts and shuffles to a byte comparison against
a broadcast scalar. It checks that every bit comes from the required
address and the same comparison byte. On x86-64 each group of 16 bits
describes one 16-byte load. A 32-bit result can combine two such loads.
On AArch64 a 64-bit mask describes 16, 32 or 64 bytes with each predicate
repeated four, two or one times respectively. The trace accounts for
the order of bytes in LD2 halfwords and LD4 byte streams.

The scalar must dominate the memory access. The emitter places the
replacement at the load, preserving the original address and read extent.
An independently used extracted byte gets a scalar read at that point.
An internal marker exposes the two inputs and the result to allocation.
The emitter writes the sequence inline.
Volatile or atomic reads, unsupported permutations and other escaping
intermediates fail compilation.

### Allocate registers across byte masks

The allocator recognizes individual markers created by the mask pass.
It reads the allocated pointer and byte registers directly and writes the
scalar mask to its assigned destination. A spilled operand still uses
a reserved scratch register. Ordinary ABI calls retain their clobbers.
The allocator and emitter share a list of LLVM intrinsics that produce
no code. Assume and lifetime declarations stay in the IR for memory
analysis.

The generator inspects both halves of the comparison's symbolic output
state. It rejects a candidate that changes registers outside its
destination, touches scalar state or changes memory. For SSE2 it combines
that write set with the fixed load and broadcast destinations. XMM0 and
XMM1 are therefore unavailable as spill locations in functions with
masks. AArch64 checks the packed instruction destinations against V0–V3,
leaving V4 intact. These checks rely on the emitter's instruction formats
for the surrounding operations. Only the comparison itself has a Fiat
value proof.

Within one block, a later mask using the same SSA byte can read the
broadcast left by a previous mask. Another byte replaces it. A block
boundary or a non-mask call that can emit code clears the recorded value.
The `SIMD masks` and `reused broadcasts` diagnostics count static sites.
The [R58 profile](../benchmarks/meaning/README.md#r58-register-allocation-across-byte-masks)
compares these counts and native runtime with R57.

### Discard private prefetch inputs

The object writer drops direct, unbundled `llvm.prefetch` calls before
loop analysis. As each operand loses its last use, the writer can also
discard a simple load, address calculation, binary operation, cast,
integer comparison, select or freeze. The walk stops at any other
producer. An ordered load survives for the normal access checks.
A shared value survives as long as any remaining instruction reads it.

A 64-bit scalar arriving in an argument register already has the required
representation. The prologue moves it directly to its assigned location.
Narrow arguments still go through extension. Each arm of a scalar select
can write its result register directly. A spilled result still uses a
temporary. The [R59 measurements](../benchmarks/meaning/README.md#r59-prefetch-inputs-and-register-transfers)
separate these changes from prefetch cleanup.

### Generate and check mask recipes

`tools/llvm_masks.py` scans register forms with attached meanings from
the opt-in Intel SSE and Arm SIMD libraries. It filters by concrete
execution, asks Z3 to disprove inequality on both halves of arbitrary
128-bit inputs and probes Fiat for the selected comparison encoding.

For NEON packing, the generator represents each bit of the comparison
result by the input byte that produced it. It searches a bounded grammar
of pairwise shift inserts, self inserts and narrowing shifts. Each step
copies labels according to its bit semantics. Matching all 64 labels
checks every assignment of the equality predicates within that model.
The search minimizes instruction count in this grammar and can choose
different shifts from those in the source IR. For instance, the 32-byte
case uses two SHRN shifts by two and an SRI by four.

The packing model and its encodings are specified separately in the
generator. The Z3 comparison proof does not cover those encodings,
the loads, the SSE2 broadcast and extraction sequence or the surrounding
allocation. `make llvmcheck` regenerates the recipes. `make llvm-object-check`
compares emitted code with a scalar oracle on unaligned inputs and checks
that unsupported variants fail. The [Zstandard benchmark](../benchmarks/meaning/README.md#r57-simd-byte-masks)
exercises the full library.

## Pass integer aggregates between functions

The direct Linux object backend reads Clang's ABI attributes. For a leading
`sret` pointer, AArch64 uses x8 and the first ordinary argument uses x0.
RV64 and x86-64 use the first argument register for the pointer. SysV
x86-64 also returns that pointer in RAX. Fiat saves it across nested calls.

SysV `byval` parameters have a separate stack cursor. The caller copies
exactly the allocation size and rounds the next offset up to eight bytes.
The callee sees a pointer to the incoming copy. The implementation accepts
nonempty fixed sizes up to 64 KiB with alignment at most eight. It rejects
unsupported alignments and other targets' `byval` attributes.

For `[2 x i64]` and `{ i64, i64 }` returns the allocator owns the first
lane and a private stack slot holds the second. The emitter handles
insertion, extraction and calls. On x86-64 it also accepts
`{ ptr, i64 }` results when the pointer occupies 64 bits in
address space zero. The pointer is returned in RAX and the integer
in RDX. AArch64 and RV64 can pass the integer pairs
in two available integer registers. Clang splits the corresponding
SysV arguments before this stage. General aggregate phis and partially
stack-passed pairs remain unsupported.

Clang may generate fixed vector transfers for struct copies even with
loop and SLP vectorization off. The backend splits simple loads, phis
and stores of up to 64 integer or flat pointer lanes, keeping reads at
the original load site so overlapping copies preserve the original
bytes. See [fixed integer vectors](#select-fixed-integer-vectors) for
packed operations, scalar expansion and limits.

The emitter accepts a small set of inline assembly templates with exact
constraints. These cover empty barriers, a tied integer identity and
specific x86-64 alignment, nop, conditional move and CPUID forms. The
three-output CPUID forms support only extraction of the second output.
After validating the signature, the x86-64 emitter can omit an
unused CPUID query marked `nounwind memory(none)`. The inline
assembly must have no `sideeffect` or unwinding flag. The call
must have no operand bundles, `noreturn` or `convergent` marker.
Mark a serializing barrier `sideeffect` even if no register
result is used. The log counts omitted calls as `dead queries`.
Other templates fail compilation. LLVM noalias scope declarations carry
metadata and emit no instructions.

With `--loop-spills --bitstream` the supported x86-64 AT&T
`cmp` and `cmova` template can read the two 32-bit inputs and
the true pointer directly from their allocated registers. The
false pointer initializes the tied output. The allocator leaves
R10 free for a pointer reload and respects the declared flag
clobbers. The `direct asm` counter reports these selections.
The optimization requires the C calling convention and excludes
operand bundles, mandatory tail calls and stack realignment.
Other inline assembly keeps its existing allocation barrier.

The [Zstandard benchmark](../benchmarks/meaning/README.md#r56-zstandard)
checks upstream binaries. `make llvm-object-check` also links Clang
callers against Fiat callees and vice versa.

## Lower scalar funnel shifts and x86 operands

Before loop analysis, the object backend expands a scalar `llvm.fshl`
with a constant count. For a lane of width `w` up to 64 bits, reduce
the count modulo `w`. Zero returns the first operand. Otherwise shift
the first operand left by the reduced count and the second right
logically by its complement in `w`, then OR the results. Neither shift
can reach the lane width. See [scalar intrinsics](#lower-scalar-llvm-intrinsics) for variable counts and right shifts.

For x86-64 arithmetic the offline generator binds two displacements
or multipliers in `lib/x64.fi` and replaces the changing operand with
a symbolic register. Z3 checks the destination against LLVM arithmetic
for both signs of the LEA displacement and for an IMUL multiplier.
Only the destination is live. The native emitter checks the signed
32-bit immediate range. A separate register can receive a sum via
LEA without a destructive copy. An i32 result keeps the low word,
which is independent of the high input bits for these operations.
The solver checks the value identity. Execution tests check the
encodings, register assignments and narrow writes.

## Discover strength reductions

`tools/llvm_strength.py` reads the generated LLVM meanings and checks
the unsigned primitives and their guards against Z3 bitvectors. The
search space is explicit. For division it enumerates widened add or
multiply with an unknown operand, followed by a logical right shift.
It probes the meaning near output transitions and binary-searches the
parameter of each monotone candidate. No multiplier or reciprocal
formula is supplied. The search may miss a valid sequence.

For each surviving candidate, the generator asks Z3 for an input on
which the quotient differs. The solver uses linear integer arithmetic
with constant factors and divisors. Both operands are unsigned and fit
in the source width, so a double-width intermediate is exact. The
generator rejects low-half products that could overflow 64 bits and
uses the high half for shifts of 64 or more. Only an unsatisfiable
counterexample query admits a row. A separate bitvector search derives
the remainder expression using the original operands and quotient.
The proofs cover the value expressions. Execution tests cover register
placement and emitted bytes.

For addresses the generator enumerates scale and displacement fields
and proves equalities modulo 2^64 for all defined inputs. The reader
combines a matching single-use i64 index with the byte stride of a
one-index GEP. It can also read a zero-extended index directly from
its narrow home. Narrow arithmetic retains its original wrapping point.

The generated header covers widths 8, 16, 32 and 64 for a bounded
divisor set. The set includes 1 through 32 plus the positive literals
in `tools/llvm_divisors.txt`, collected from scalar codec bitcode.
Unmatched operations keep the existing lowering. To extend the set,
scan additional modules, merge the resulting literals into that file
and regenerate from the repository root.

```sh
python3 tools/llvm_strength.py --scan *.bc
python3 tools/llvm_strength.py > tools/llvm_strength.h
make llvmcheck llvm-object-check
```

The generator requires the same meaning reader and Z3 environment as
`llvmcheck`. Compilation uses the checked-in table and runs no solver.

## Reuse addresses and memory

Before register allocation, `tools/llvm_loops.h` uses LLVM dominance
and natural loop information. It leaves the control-flow graph intact.
The offline generator searches combinations of add, subtract and
multiply from LLVM meanings. It checks whether updating the index and
then computing the address gives the same 64-bit result as updating the
previous address. It also tries moving either index operand into the
base. Z3 found two updates and three ways to split an index. These
proofs cover the identities. The compiler checks applicability separately.

* Process inner loops first. Require a preheader to move an invariant
  address or part of a single-use index out of the loop. A two-input
  i64 header phi with a constant latch step can become a pointer phi.
  Keep the index when other uses need it. Skip an extra pointer for
  a single-use address with a stride of eight bytes or less in that case.
* Move invariant reads only from the unconditionally entered header
  of a loop without writes, calls, fences or non-simple loads.
* Track eight recent integer accesses along consecutive blocks with
  a single predecessor. Reuse exact matches. The generator checks which
  byte survives a store at an equal or distinct address using SMT arrays.
  Across a store, retain only provably disjoint ranges on the same base.
  Unknown aliases and partial overlaps invalidate earlier values.
  Calls, fences and unsupported memory accesses clear the table.

The emitter can fold a shared constant offset if every use accepts it.
It tracks the base through the last use on each path. On x86-64 it can
also combine an adjacent single-use load, comparison and branch into
a memory comparison and branch. The emitted object tests exercise the
guards with overlapping writes, descending indices and zero-trip loops.

## Select memory operands

`tools/llvm_strength.py` composes LLVM integer meanings with a
little-endian byte-array read. It tries both operand orders against
six register/memory primitives. Z3 checks the low 32 bits and all 64
bits. Eleven orders work. For example, subtraction accepts a memory
subtrahend only. The generator also searches shifts for byte strides
0 through 8 and checks which bytes a narrow store can take directly
from the original value.

`build/llvm-object` consults those results at two points.

* Before allocation, x86-64 can delay a simple 32- or 64-bit load to
  the adjacent arithmetic instruction if that instruction is its only
  user. The memory width stays the same. After allocation, an operand
  in a spill slot can supply the memory input directly. Other cases
  keep the register lowering.
* The address planner checks the shift and displacement against the
  target. AArch64 accepts an unscaled index or one scaled by the
  access size, with no displacement. Two uses can share an indexed
  address within six instructions of its definition in the same
  block, with no intervening call. Both must be legal. RV64 keeps its
  separate index calculation. All three targets can fold a single-use
  truncation into a byte, halfword or word store.

The allocator counts the incoming stores a spilled phi would need.
It caps the span penalty for phis at eight positions. On x86-64 a simple
scaled LEA also leaves both auxiliary registers available. These are
allocation heuristics. The proofs cover the value identities. The
test suite checks the handwritten encodings and allocator decisions
by executing both operand orders and a 32-argument pressure test.

## Allocate and lay out loops

The ELF compiler reuses the natural loops identified before allocation.
It weights uses and phi inputs by nesting depth and favors an available
register already used by the incoming backedge value. Loads, scalar
casts and selected x86-64 address calculations and immediate operations
get a separate write position. This allows reuse of a source register
after its last read. Interfering values still need separate locations.

The x86-64 pool has twelve registers, including RBX, RBP and R12–R15.
RAX, RDI and RSI serve as result and input temporaries. RSP holds the
stack pointer. Calls exclude volatile registers from crossing values.
If an innermost loop has a preheader and a register free through entry
and every loop block, the preheader can reload a spilled invariant once.
The stack copy stays valid on exit. This split applies to immutable
inputs only.

Layout follows an unplaced successor within the loop, preferring
single-predecessor blocks and then source order. The emitter inverts
conditions for fallthrough, omits edge copies when the locations agree
and moves remaining taken-edge copies out of line. The x86-64 emitter
pads loop headers to 16 bytes before shortening branches. A final pass
shrinks jumps whose signed byte displacements already fit. It adjusts
labels, relocations and switch tables together. Shortening can move a
header off its original alignment. The compiler does not consume profiles
or recognize codec names.

Callee saves use pushes and reverse-order pops on x86-64. AArch64 pairs
adjacent registers when the stack displacement fits. AArch64 and RV64
leaf functions can leave the link register untouched. Incoming stack
arguments still use the full distance to the caller's stack pointer.

### Keep loop inputs in spare registers

On SysV x86-64 the scalar backend can move up to sixteen spilled values
into otherwise unused XMM registers with MOVQ. A candidate must be
defined outside loops and used in a loop. Keep the stack home if an
arithmetic, equality or unsigned comparison can use a memory operand,
or if a preheader already reloads the value. Each XMM location has a
distinct identity during parallel copies. The original frame allocation
remains conservative.

Skip this allocation for functions that can call out, request
`noimplicitfloat` or explicitly disable SSE. It relies on scalar recipes
leaving XMM registers untouched. A future vector backend must account
for interference with those recipes. A transfer to a GPR still costs an
instruction. The x86-64 emitter can also compare a canonical stack
value directly with a register on either side of an unsigned or equality
test. Signed i32 comparisons can use the low word of the same slot.
Other signed widths retain sign extension. An x86-64 sign extension
from an 8-, 16- or 32-bit register can write the destination directly.

### Split a live range around a dependent load

On x86-64 the compiler follows each header phi's latch input backwards
through the block that returns to the header. It stops at another phi,
a call, or a definition in a different block. Each loop gets at most
64 visits. Once the walk reaches a load it scores that load and the
operations producing its address with the generated load, address
and ALU costs. Invariant pointers receive their highest path cost
in the allocator's priority scale. An integer input to a matching
consumer can instead keep its stack slot and occupy RAX inside the loop.

The generator in `tools/llvm_strength.py` runs the Fiat meanings of a
stack reload into RAX and six register operations. For arbitrary data
and stack contents it asks Z3 whether the operation can change RAX
or disagree with an LLVM operation in either operand order. Eleven
orders pass. A subtraction can take the cached value on the right.
The register result can also be projected to 32 bits for these
operations. The proof covers the value and its preservation across
one consumer. The allocator checks intervening instructions separately.

After allocation, choose the highest-scored eligible stack input.
Check every block including nested loops. Require register destinations
for all materialized results, including phis. Reject calls, division,
unfolded comparisons and selects, and memory indices that need RAX
as scratch. A containing loop has first choice. On the preheader
edge, finish the parallel copies before filling RAX. The stack home
remains authoritative for other users, edge copies and exits. This
reuses an SSA value and never repeats or moves a source memory read.

Wide probes also need RAX. A split excludes probes in its region,
and `--page-reads` disables these splits. The object report counts
`resident splits` (preheader fills) and `resident uses` (static consumers).
The [codec traces](../benchmarks/meaning/README.md#r46-loop-residency)
show how to distinguish a shorter dependency chain from a drop in
total instructions.

### Schedule integer operations inside loops

On x86-64 the object backend compares three instruction orders before
allocation. One keeps the input order. One starts the longest remaining
dependency chain first. One first frees as many local results as it can.
Each alternative uses the other priority to break ties, then source
order. The scheduler visits innermost loops with a preheader and skips
loops already split into coupled accumulators.

Each window contains 5 to 16 instructions in one basic block. Integer
arithmetic with a known cost, immediate shifts, casts, address calculations
and simple loads can enter a window. All other operations end it. The
scheduler keeps every SSA dependency and the order of all loads. It
preserves adjacent loads and adjacent load/consumer pairs so the emitter
can still fold a memory operand. Stores, volatile accesses, calls and
branches stay in place. The pass changes only instruction order.

`tools/llvm_strength.py` reads representative x86-64 latency and micro-op
counts from `@cost`. The model assumes four micro-ops dispatched per
cycle, two load ports and one pipelined integer multiplier. It estimates
the earliest completion of each operation from dispatch, operand
readiness and resource availability. It counts live results produced
inside the window, keeping any result with outside users live through
the end. This estimate omits incoming pressure, cache misses, competing
work outside the window and allocation decisions.

A candidate must improve estimated completion or peak live results
without worsening either. Earlier completion wins, then lower peak.
Source order wins an exact tie. The object log reports changed windows
and how many lowered the estimated peak. AArch64 and RV64 keep the
original order because the resource assumptions are specific to x86-64.

### Lower scalar LLVM intrinsics

For 32- and 64-bit `cttz`, `ctlz`, `ctpop`, `abs` and `bswap`,
`tools/llvm_strength.py` enumerates unary meanings with recipes on all
three targets. It zero-extends the input lane to a GPR, groups the
low result lanes by sample signature and asks Z3 whether any input
distinguishes a candidate from the LLVM operation. Only an unsatisfiable
query qualifies. The first matching key in sorted order names a meaning
that the existing DAG emitter can lower on each target. Regeneration
fails if any of the ten cases lacks a match. The generated dispatch
performs no search at compile time.

Counts return the lane width on zero and absolute value wraps at the
signed minimum. These results also refine the variants permitting poison
there. The proof covers the value function. Object execution tests check
the surrounding register handling and target recipes.

The emitter expands integer `fshl` and `fshr` before liveness analysis.
For variable counts on 8-, 16-, 32- and 64-bit lanes, it reduces both
shift amounts modulo the width. At a multiple of the width it selects
the high input for a left funnel and the low input for a right funnel.
LLVM prefetch hints can be omitted even for invalid addresses. They
never authorize a speculative load.

### Learn instruction and register choices together

Run `build/llvm-object --joint=learned tools/llvm_covers.json input.bc output.o`
to try joint selection on x86-64. The default stays unchanged. AArch64
and RV64 ignore the policy. Choose one command-line mode per run.

The backend groups 2 to 16 consecutive integer operations of one width
inside a basic block. It stops at a memory operation, a change of width,
a variable shift or another unsupported operation. Each eligible region
gets one lookup before allocation. The key records four facts, starting
at bit zero.

- The values are 64 bits wide. Otherwise they are 32 bits wide.
- The region has at least six operations.
- A literal operation matches a generated scaled address.
- A result has a use count other than one.

Two bits in `tools/llvm_joint.h` choose the default or one of three
alternatives. To compare all four, omit the option for the default
and use the following modes for the others.

| Mode | Change |
|---|---|
| `--joint=forms` | Try a scaled LEA with the same register in both address fields. Use a destructive add when the output already holds the right operand and exchanging inputs is legal. |
| `--joint=ties` | Separate the final read from the destination write for eligible operations so a dying operand can donate its register. |
| `--joint=both` | Apply both changes. The register assignment determines which forms fit. |

`tools/llvm_strength.py` tries all four x86 index scales against shift
and multiply literals from 0 through 63. Z3 checks the LLVM and Fiat
meanings for arbitrary input bits. This recovered a left shift by one
and multiplication by 2, 3, 5 and 9. The 32-bit form keeps the low
word and clears the upper half. The tie policy uses the existing
operand and shift masks. It excludes register pairs with direct load
inputs because a folded memory access may still need its address.

The trainer reads numeric SSA names in Clang text IR or uses
`llvm-dis` for bitcode. It takes a backward slice from each eligible
root in a block. Earlier definitions outside the slice become inputs.
Only the extracted arithmetic executes. The harness drops overflow
and exactness flags and tests the underlying wrapping operations.
This checks values on defined inputs. It does not prove equivalence
of the original functions or validate their memory behavior.

The [R54 measurements](../benchmarks/meaning/README.md#r54-joint-selection-and-allocation)
explain how to collect, replay and verify the choices. The frozen
table uses integer comparisons and needs no timing or solver at
compile time.

### Calibrate schedule selection offline

The default is the [local scheduler](#schedule-integer-operations-inside-loops).
Use `build/llvm-object --schedule-learned tools/llvm_covers.json input.bc output.o`
to apply the experimental x86-64 profitability filter. It can decline a
schedule that passed the usual dependency, pressure and adjacency checks.
It cannot introduce a new order. AArch64 and RV64 are unchanged.

The lookup key uses four bits, starting at the low bit. They indicate
a load, a multiply, at least four simultaneously live local results in
source order, and a reduction in that peak. The checked-in 16-bit mask
selects classes. Unseen classes keep source order. There is no runtime
profiling, disassembly or training.

Two modes support calibration. `--schedule-source` disables just the
local scheduler. `--schedule-candidates` applies the default policy and
logs `schedule <function ordinal> <key>` for each changed window.
Ordinals count definitions from one within a module. These options
and `--page-reads` are mutually exclusive.

On Linux x86-64, `tools/llvm_schedule.py --collect` generates its own
loops and executes the two emitted versions. It needs the object backend,
Clang, llvm-as, llvm-objcopy, nm and objdump. Each line records the loop
ID, class, then function size in bytes, stack references and register
copies for each binary, followed by the median candidate/source time
ratio in parts per million. The counts include the prologue and epilogue.
Stack references count explicit stack-pointer operands, so they include
more than spills.

A class needs 16 samples and a median reduction of at least 2%.
Across that class, stack references may not increase, code growth
may not exceed 5%, and extra register copies may average at most
one per function. These thresholds are engineering choices. Native
timings determine which classes pass. `make llvmcheck` regenerates
the mask from the frozen measurements. See the
[calibration report](../benchmarks/meaning/README.md#r53-offline-schedule-calibration)
for training, validation and codec results.

### Share synchronized pointer advances

Consider a scan that reads two pointers, exits on mismatch and advances
both by the same number of bytes on a match. On x86-64 and AArch64
one indexed load can address the second stream with the first pointer
and a constant register. Only the first pointer needs an update.

`tools/llvm_strength.py` searches pairs of binary operations from the
LLVM meanings for an encoding D and a decoder A. For arbitrary 64-bit
addresses x, y and byte step s, Z3 checks all three equalities modulo
2^64 with d = D(y, x).

- A(d, x) = y
- A(d, x + s) = y + s
- A(d, x) = x + d, the effective address of the indexed load

The generated operations are subtraction and addition. The second
equality establishes the step for any number of iterations. This proof
covers address arithmetic. It does not prove the register allocator
or justify reading a byte across an exit.

After allocation, `planStreams` looks for one pair in each innermost
loop of two to six blocks with one predecessor outside the loop and
one latch. Each header phi must share a register with its constant
address update in the latch. The two registers must differ. The second
pointer may feed only its update and a simple header load that the
emitter can index. The updated value can also feed exit phis on the
latch edge.

The emitter computes the difference after the entry copies, leaves
both reads in place and restores the second address before any exit
copies that need it. An earlier exit cannot observe the difference.
The IR keeps its original pointers. Unequal strides and spills retain
independent updates. RV64 can reuse the input register for a short
immediate advance but lacks the indexed load used here.

### Combine interacting loop recurrences

The compiler discovers a decomposition from the loop's actual SSA
graph. It walks backwards from a header phi's incoming value on the
backedge. Each additional phi reached during this walk contributes
another input and another result to reconstruct. Shared subexpressions
stay shared. There is no list of supported loop bodies or unroll counts.

Offline, `tools/llvm_strength.py` takes six binary operations from
`lib/llvm.fi`. It searches for associative and commutative ways to
combine independent contributions, tests candidate identities and
looks for a second operation that cancels a contribution. Z3 must
prove each law for arbitrary 64-bit inputs. The generated
`splitLaws` table determines the grammar available to the graph walk.

| Combine | Identity | Repeated contribution | Other accepted operation |
|---|---|---|---|
| Add | 0 | Signed count | Subtract |
| XOR | 0 | Parity | |
| AND | All ones | Presence | |
| OR | 0 | Presence | |

For example, a node in the addition grammar has a local value and a
row of counts, one per incoming state. An incoming state starts with
a unit row and zero local value. A data input starts with a zero row
and keeps its value. Every add or subtract applies to both parts.
The compiler can therefore run the local computation independently
and combine it with the incoming state at the end. It uses a shift
for a positive power of two and a multiply for other counts besides
zero and one. The generator checks those operations against their
meanings too.

In Adler-32, the second sum includes the first incoming sum once
per byte. After 16 steps its row contains 16 copies of the first
input and one copy of the second. The emitter rediscovers the
shift by four in the [R49 schedule](../benchmarks/meaning/README.md#r49-interacting-recurrences).
A seven-step loop uses the same analysis and produces a multiplier
of seven.

The search space has explicit limits. The generator supplies the
kinds of laws to try and a small vocabulary of operations. The
compiler accepts one connected group of two to four i64 states per
single-block loop, at most 64 arithmetic nodes, and counts with
magnitude at most 64. Each group needs at least three nodes per
state. The pass leaves other operations such as loads in place and
rejects calls, exposed intermediates and uses that would need the
merged result earlier. It drops poison-generating flags on regrouped
operations. The proofs cover the algebra. The graph rewrite and
allocation are tested by execution.

The register estimate counts phis, distinct external inputs and
other values used outside the loop. It counts the new outputs in
place of their incoming phis, then allows one local result per
state and two merge temporaries. The estimate can miss interference.
Normal allocation still handles spills. The [R50 measurements](../benchmarks/meaning/README.md#r50-loop-decomposition-grammar)
include a case where a change in loop indexing affects eligibility.

### Shorten loop-carried arithmetic

The x86-64 emitter looks for a header phi whose next value comes
from a chain of up to 16 binary operations in the latch. It walks
backwards from that value. Each intermediate must have exactly one
use. A constant input, an ambiguous path that fails to reach the phi
or a change of opcode stops the rewrite.

For example, four successive updates of `s` with `a`, `b`, `c` and
`d` can become the following schedule when the operation allows it.

```text
p = a + b
s = s + p
q = c + d
s = s + q
```

Only two additions now depend directly on the previous sum. Each
temporary lives until the next instruction. An odd final update stays
in place. The pass moves only arithmetic, leaving memory accesses in
their original order. It drops poison-generating flags because the
new intermediate values can overflow even on defined inputs.

Offline, `tools/llvm_strength.py` reads the LLVM meanings of six
integer operations. It asks Z3 to check totality, commutativity and
associativity for the low 32 and full 64 bits. Five operations pass.
Subtraction fails. The generated table prices each accepted operation
using the corresponding x86-64 register form's `@cost`. The scheduler
requires at least two cycles of estimated savings along the feedback
path. If each successive input directly uses its predecessor in
the latch, another serial chain remains. The scheduler skips that
case. It does not model indirect dependencies, ports or spills.
The [Adler-32 measurements](../benchmarks/meaning/README.md#r48-loop-carried-arithmetic)
show why that distinction matters.

### Reuse a result register across a chain

Run `build/llvm-object --joint=chains tools/llvm_covers.json input.bc output.o`
to try this x86-64 size optimization. The default allocator stays
unchanged because smaller code slowed several workloads. AArch64 and
RV64 ignore this option. It runs independently of the learned policy.

A multiply by an immediate can write any free register. A following
x86-64 shift overwrites its input. If an XOR consumes that shift,
the allocator can sometimes place both earlier results in the XOR
destination. Moving only the shift would move the copy to the multiply.

In x86-64 functions with loops, the allocator works backwards from
an assigned 32-bit or 64-bit result after local input reuse. It tries
the operand sides allowed by the generated ties and the shift lowering.
Each candidate stays within one block and spans at most six single-use
producers and 24 allocator positions. The final register must be free
throughout. The walk stops at fixed assignments and skips folded load
operands. It changes no existing spill decision and retains old
reservations. This can rule out a later reuse.

When both sides qualify, the allocator prefers the larger sum of
generated producer latencies, breaking ties in operand order. This
heuristic estimates dependence along that chain. It cannot predict
the full block's critical path. The emitter also loads a missing left
operand directly into the destination when doing so preserves the
right input. A shift can use the same shortcut.

The `chains` and `chain values` counters report accepted paths and
producer assignments. The [R62 measurements](../benchmarks/meaning/README.md#r62-destructive-chains)
separate direct loads from chain allocation.

### Keep repeated shift counts in a fixed register

For the x86-64 variable forms of SHL, SHR and SAR, `tools/llvm_strength.py`
binds RBX as the destination and tries each remaining GPR as the count.
It checks that the native paths cover all inputs and preserve memory and
the other GPRs. On each defined LLVM input, Z3 must prove that the
destination agrees with the corresponding 64-bit LLVM shift. Flags are
dead. RCX is the only common match. The encoder independently requires
CL. This proof covers the representative forms, not register allocation
or the complete emitted program.

The allocator groups counts by their shared scalar storage before
assigning ordinary registers. It considers values with at least two
static shift uses in priority order. A reservation for that value's own
shift is compatible. A competing count, a call that clobbers RCX or an
overlapping allocation rules out the whole live range. A count used as
the shifted value too still needs a separate destination. The ordinary
copy path remains available at every shift.

The `resident shift counts` diagnostic counts emitted shift sites that
already have the count in place. [R61 measurements](../benchmarks/meaning/README.md#r61-fixed-register-shift-counts)
include the effects of reallocating other values.

### Share scalar storage across casts

The object writer stores narrow integers with all higher bits clear.
A zero extension therefore needs no new register or stack slot. The
same rule covers a flat pointer converted to a 64-bit integer and a
scalar integer converted to a flat pointer without losing bits.
Constants still use the materialization path. Narrowing a pointer
or sign-extending a negative integer can change the stored bits.

Before allocation, the writer follows each such cast to its users.
All names contribute to the original value's live range. A phi reads
on its incoming edge, so a call on that edge can force the value into
a preserved register or a spill slot. Each name inherits the final
location after spill placement. This keeps the original LLVM operands
available to address and memory analysis. The `shared homes` diagnostic
counts casts that share storage, including chains. It excludes casts
already folded into addressing modes.

A logical right shift preserves the zeroes above a narrow integer.
The writer can omit a second extension after a variable logical right
shift. See the [R60 measurements](../benchmarks/meaning/README.md#r60-shared-scalar-storage)
for the effect on x86-64.

### Reuse registers inside loop blocks

A destructive instruction can overwrite an input on its last read.
For each of six x86-64 binary forms, `tools/llvm_strength.py` tries
both operand orders against the LLVM meaning. It requires a single
defined, nontrapping path and checks that the other 15 GPRs survive.
Z3 accepts either side for add, multiply, AND, OR and XOR. Subtraction
can overwrite only the left input. Separate masks record the valid
immediate counts for logical shifts in either direction.

The offline check uses representative distinct 64-bit registers and
assumes dead flags. It proves the operand identities. The emitter handles
physical register names, 32-bit writes and liveness. The pressure test
in `spikes/llvm_object_check.py` checks the resulting code.

In functions with loops, the x86-64 emitter looks for a single live
segment spanning at most 16 allocator positions in one block. Binary
operations qualify outside the loop too. Variable logical shifts can
reuse their left input because the emitter copies the count to reserved
RCX before writing the result.
The input must die at the read and the register must stay available
through the last use of the result. The pass preserves existing copy
pairs, respects fixed register reservations and skips folded reads
that might still need the address. Casts and indexed loads can continue
the chain when they read the input before writing the result. Old
reservations remain in place, so the pass can miss opportunities.

A spilled cast can also write directly to the next binary operation's
destination if that register is free early enough. With one use the
spill disappears. With more uses the cast still writes its stack slot.
Only the adjacent consumer can use the additional register copy.
The [codec measurements](../benchmarks/meaning/README.md#r47-local-register-reuse)
show how often this helped.

### Price dependencies before spilling

The offline generator binds two pairs of x86-64 moves from
`lib/x64.fi`. It symbolically executes a store followed by a load
and a GPR-to-XMM transfer followed by its inverse. Z3 checks each
pair recovers every input bit with the allocated slot or XMM register
reserved. The generated table uses the corresponding `@cost` weights.
The stack pair costs 1 + 5 and the XMM pair costs 1 + 2. These weights
describe a model. Actual transfer latency varies with the processor.

After ordinary GPR allocation, eligible x86-64 leaf functions with
spills get one backward walk per loop block. Loads and conditional
branches seed a score. Propagate the largest downstream cost through
SSA operands, charging representative ALU and indexed address costs.
Calls and phis end a chain. This bounded heuristic can miss dependencies
across blocks. It does not attempt instruction scheduling.

Keep a candidate on the stack when its XMM round trip plus that score
reaches the stack round-trip cost. An independent reload may overlap
other work. Existing folded memory operands and preheader reloads
keep their original homes.

A remaining candidate can be a single-use constant address feeding a
loop phi. The generator lifts two LEA displacements to a symbolic
operand and proves the resulting base-plus-offset formula. Recompute
the address on the incoming edge when the displacement fits signed
32 bits and LEA costs less than both transfers together. Both base
and destination need GPRs. The base must be live across the join so
parallel copies cannot overwrite it. The emitter omits the original
calculation. The [R44 benchmark](../benchmarks/meaning/README.md#r44-caller-bounds-and-spill-costs)
also measures a policy that changed GPR priorities.

## Decompose loop tests

`tools/llvm_strength.py` reads the LLVM select, comparison and arithmetic
meanings. It searches a fixed grammar offline. The ELF compiler uses
the resulting tables in `tools/llvm_strength.h` without running Z3.

* For a Boolean select with one literal arm, enumerate the first test,
  its immediate outcome and the polarity of the remaining predicate.
  Preserve the guard order so an unchosen poison value cannot control
  the branch. The emitter counts single-use inputs that delayed
  comparisons would keep live and temporaries they remove. If the
  count grows across a gap before the branch, keep the ordinary select.
* For a two-input i64 loop counter, try comparing its next value
  against a transformed constant. Search for an invariant containing
  the initial value. For each candidate, prove that the old and new tests
  agree throughout the range and that a true test preserves the range.
  A taken backedge must imply the test. The compiler requires a unique
  preheader and latch, a constant seed, step and limit, and the update
  before the comparison. Drop overflow flags on the now observable
  final update. Equality and inequality support full-width add and
  subtract. The discovered unsigned less-than and less-or-equal forms
  accept addition when all three constants fit 62 unsigned bits.
* Reuse a pointer recurrence for a latch access indexed by that same
  counter update. The base, element type and single index must agree.

The allocator tries to give a loop-header phi and its incoming latch
definition the same register. It checks every live segment for overlap
and intersects the available register masks, including call and fixed
register exclusions. If this fails, allocate independently and retain
the edge copies. The reported coalescing count measures pairs assigned
together. R40 already eliminated some copies by preference alone.

The proofs cover local value identities within these guards. Execution
tests check the compiler's matching, allocation and target encodings.
The [R41 measurements](../benchmarks/meaning/README.md#r41-loop-tests-and-register-pairs)
show where this matters on the codecs.

## Compare byte sequences

The offline search tries word widths of 2, 4 and 8 bytes for chains of
two to eight byte comparisons. It uses the equality meaning from
`lib/llvm.fi` and one symbolic byte array for both inputs, including
overlapping addresses. For each prefix, Z3 must rule out equal words
with any unequal byte in the prefix. Seven comparisons can therefore
use an eight-byte test. If only the eighth bytes differ, execution
repeats the scalar tests. Scalar replay preserves distinct
early exits.

The compiler matches adjacent constant offsets on two register bases
after allocation. It requires simple loads, local single-use results
and a single incoming edge with no phis at each skipped destination.
By default both arguments need `dereferenceable(N)` at function entry
covering the entire word including any offset. RV64 checks natural
alignment before issuing the loads.

### Infer bounds from callers

Before rewriting any function, the ELF compiler considers each
pointer parameter of a private or internal definition. Every use of
the function must be a direct call through the same function type.
An address stored in a global, for example, disqualifies the function.

A call can supply its own `dereferenceable(N)` guarantee. At the first
call in the entry block, the compiler can also use a static alloca or
an argument with a known extent. It subtracts one nonnegative constant
GEP displacement after checking that it fits. An earlier call, even a
lifetime intrinsic, blocks propagation from entry. A pointer loaded
from a structure needs separate evidence about the pointee.

The compiler takes the minimum across sites, keeping any stronger
guarantee in the definition. It publishes changes simultaneously in
up to four rounds, so module order cannot affect the depth limit.
Unknown bounds contribute zero. The `inherited bounds` counter counts
strengthened parameters. A scan still needs proof for both inputs.
For example, a caller can supply 28 bytes on the first side and 25
on the second. A helper advancing the first pointer by three leaves
25 bytes on both sides for the next callee.

### Bound a loop scan

An innermost loop may also use a word test under the default memory
contract. The compiler checks each input independently. It accepts a
static alloca or a `dereferenceable(N)` argument with an optional
nonnegative constant starting offset. It rejects functions with calls,
including lifetime intrinsics, so entry facts survive to the scan.

The loop needs a unique preheader and latch. The true backedge must
imply an unsigned `next < limit` test on a 64-bit counter. The limit
can be constant or a `noundef` argument checked against a constant
upper bound on the unique incoming edge to the preheader. Both pointer
phis must advance by the counter's positive constant step in bytes.

For initial counter `a`, step `s` and limit upper bound `b`, the
largest byte displacement is zero if `b <= a`. Otherwise it is
`((b - a - 1) / s) * s` with unsigned integer division. The first
iteration executes even for a zero limit. Reject the proof if the next
increment could wrap. Subtract the displacement and initial offset
from each extent before choosing a word. Include the entire word,
even when only a prefix of its bytes matters. A smaller proved prefix
can still qualify. The scalar path remains available for short inputs,
mismatches and failed alignment checks.

For example, a scan starting at offset one with a counter running
through 0, 8 and 16 needs 25 readable bytes on each side for eight-byte
loads. A limit of 24 by itself provides no evidence of readable storage.
The [R43 results](../benchmarks/meaning/README.md#r43-loop-bounds-and-register-pressure)
show the consequences for zlib.

### Optional page reads

`build/llvm-object --page-reads tools/llvm_covers.json input.bc output.o`
also tries runs of at least four comparisons at entry or an innermost
loop header when the bounds proof fails. **This changes the memory
contract.** For either first byte the caller must permit ordinary
speculative reads anywhere in its aligned 4 KiB region, including
past the logical end of the object. Use only with stable mappings and
lifetimes, ordinary RAM and no conflicting writes. Exclude MMIO,
finer protection boundaries, memory tags and instrumentation that
observes extra reads. A page check alone cannot establish object bounds.

The generator tries binary operators on the two addresses and proves
that the low 12 bits of their OR give a sufficient upper bound for
the page test. AArch64 uses this combined check. On x86-64
the compiler checks both effective addresses separately to avoid
rejecting safe pairs. Natural alignment
implies containment on RV64. A failed guard runs the scalar code.

If a spare byte covers the final equality in a loop latch, the fast
path can perform the original pointer and counter updates and branch
on the remaining limit alone. The matcher requires a unique latch,
the same next byte on each side and a Boolean select that exits on
mismatch. The compiler retains the allocated locations and edge copies.

### Compute the first mismatch

For unequal 64-bit words the generator tries binary operations, a
least-set-bit scan and shifts. Z3 checks the result against the first
unequal pair of bytes and checks zero on equal inputs. It finds
`ctz(left - right) >> 3` with wrapping subtraction. The x86-64
emitter executes BSF only on a nonzero result. This shortcut needs
seven early exits that each compute the corresponding pointer on
the first input and feed a single common phi. A mismatch in the
eighth byte still executes the original latch. Other shapes retain
the scalar fallback.

### Reuse the mismatch result

For two adjacent 32- or 64-bit reads, the generator also searches
arithmetic meanings for a result that is zero exactly on equality.
It finds subtraction and XOR. When the mismatch successor starts
with that operation, x86-64 can compute it once, fold the second load
and branch on its zero flag. This works in both modes without extra
reads. The compiler drops poison-generating flags on the moved operation.

These proofs check the value and guard formulas within a fixed search
grammar. The CFG matcher and machine code are execution-tested.
See the [R42 codec results](../benchmarks/meaning/README.md#r42-wide-comparisons).

### Fold memory comparisons and carry spills

Run `python3 tools/llvm_memory.py > tools/llvm_memory.h` to regenerate
the tables. `make llvmcheck` compares them with a fresh run.

The x86-64 library supplies branch meanings. The private extension
`tools/fm/x64_memory.fi` supplies four memory comparisons with a signed
byte literal. The generator binds every possible literal and checks that
one symbolic expression describes them all. For each width it tries the
branch meanings against ten LLVM integer predicates. Z3 must rule out a
different result for arbitrary bytes and base address at displacement
eight. Fiat's encoder supplies the opcode and ModRM extension.

The emitter can delay a simple load through an adjacent comparison to
its sole branch user. It can also compare a private stack slot directly,
including when the predicate produces a Boolean. Both paths use the low
bytes of the original value. Register allocation, effective address
encoding and the substitution of other displacements remain outside the
solver check. The object tests execute signed boundaries and a literal
that needs the old fallback.

On all three targets the generator finds full-width reloads that preserve
memory and the base register and reads their latency from `@cost`. The
allocator looks for a spilled integer or pointer read in two blocks. The
second block must have only the first as predecessor. Both must have the
same register free throughout, including calls and fixed operands. The
first reloads at entry. Other successors and deferred phi copies can still
use the original stack home. Phi values, rebuilt addresses and vector
homes stay out of this pass.

The ranking counts first-block reads after the initial reload and gives
half credit for reads behind a conditional edge. It reserves three simple
operations for setup and possible lost folds. This is a heuristic. No
branch profile or solver runs during compilation. The object report counts
accepted pairs per value as `carried spills`. The x86-64 report also
counts `literal loads` and `literal spills` within memory comparisons
and spill operations respectively.

### Keep dispatch inputs in registers

A loop that starts with a large switch visits its header before every
case. Counting uses at loop depth alone can give a temporary in one case
the same weight as an update on every iteration. For eight or more cases,
the allocator adds the case count to the priority of each header computation
in units of one full-weight use. Phi nodes already get credit for incoming
edges. The allocator also caps the live range penalty for reused pointers
at 32 instruction positions. These are static estimates. Neither changes
liveness, register reservations or the set of legal locations.

On x86-64 a zero-based dense switch can use the key's register directly
as a scaled index. Subtracting a nonzero lower bound still needs a copy.
The emitter compares the full unsigned index with the table length
before loading the signed relative offset. Tables of 128 entries or more
need a positive 32-bit immediate since the CPU sign extends a byte.

The emitter remembers the register and offset of the last full-width
stack access. If the next access reads the same slot without any
intervening code, it can copy the register or omit a self-copy. The
original store stays in place. Binding a label invalidates the fact even
when no bytes were emitted, since another path can reach that label.
The object report counts these substitutions as `stack bypasses`.

After coloring, x86-64 gives the most frequently referenced slots the
lowest available offsets. Each displacement that moves from 32 bits to
eight saves three bytes. Values that share a slot move together. The
allocator leaves space for outgoing call arguments unchanged.

### Separate hot and cold blocks

The LLVM object backend reads branch profiles from bitcode. A meaning
describes what a branch does. How often it takes each edge depends on
the inputs. In functions with at least eight blocks and terminator
profile metadata, LLVM's branch probability and block frequency analyses
estimate relative execution counts. The emitter keeps the entry first
and starts each new trace at the hottest remaining block. It follows
the most probable unplaced successor within the same temperature group.
Ties favor source adjacency, then successor order.

Non-entry blocks below one sixty-fourth of the peak frequency go last
within the function. The x86-64 emitter skips loop alignment there.
Counts also weight register uses and incoming phi copies on a scale
from 1 to 64. Even a zero-count edge retains its code, live values and
required copies. The object report counts all blocks handled by this
pass as `placed` and the cold subset as `deferred`. Smaller functions
and functions without branch profiles retain the loop-based policy.

### Select compact arithmetic forms

Run `python3 tools/llvm_compact.py > tools/llvm_compact.h` to regenerate
the x86-64 choices. The generator searches Fiat register forms for a
zero result and a product by a signed byte. Z3 checks the bound meanings
on symbolic input, including all 256 byte literals for multiplication.
The encoder checks register fields separately across register pairs.
The emitter uses the low product for a 32-bit destination. A larger
literal retains the existing fallback.

Both replacements require dead arithmetic flags. For example,
`sub eax, eax` clears the whole register and changes flags. The emitter
materializes constants before the flag-producing comparison. These
checks cover the candidate forms. They do not verify the allocator or
prove a whole compiled function equivalent. The report exposes the
choices as `clears` and `short products`.

## Split spills at hot joins

For a spilled scalar the allocator visits hot joins in descending
frequency. It compares stack reads, one local reload and carrying a
register across the join. It tries each free destination register at
joins with two to eight predecessor edges. The destination must stay
free through the block, including calls and fixed operands.

An ordinary use in the join establishes liveness on every incoming edge.
Each path can supply the destination in one of three ways.

* Keep a predecessor's existing register if it matches.
* Copy a different register after the PHI copies.
* Reload the canonical stack slot on that edge.

The allocator can open a register window in a predecessor that reads
the value. It can also reuse a window chosen for another join of the
same value. It keeps the stack home valid and excludes PHI definitions.
This is a greedy search over a value's uses. It does not recolor the
whole function.

For frequency F and U eligible reads a local window scores
`F * ((U - 1) * reloadCost - aluCost)`. The ALU charge estimates a lost
memory fold. Carrying adds back the join's local fill cost. Each new
predecessor window contributes its own local score, including visits
that take another exit. Edge repairs subtract the reload cost or one
ALU cost for a move, weighted by the estimated edge frequency plus
one for code size. Repeated switch destinations share a plan. The
reload and ALU costs come from the Fiat meaning checks in
`llvm_memory.py` and `llvm_strength.py`. The move estimate and region
selection are heuristics.

Even zero-count paths must supply the value. A repair forces edge code
where a branch would otherwise jump straight to the join. Register
sources must survive PHI writes and earlier repairs. Each later choice
excludes earlier destinations from its sources, avoiding repair cycles.
The compiler reports `join splits`, `join reloads`, `edge moves` and
`edge loads`. Tests run both arms of a diamond with a call or a divide
on one side.

## Share dispatch loop state

A large switch can carry several fields through one shared loop tail.
For example, an opcode may change the program counter and leave every
other field alone. If the header PHI lives on the stack and the latch
PHI lives in a register, the unchanged field still takes a load on the
way into the latch and a store on the way out.

The allocator looks at hot profiled switch headers with at least eight
cases. A latch PHI must forward the header value on at least one input,
feed only that header PHI and have a movable register assignment. The
latch must branch directly back to the header. If the old header value
is live within the latch, the allocator keeps the two locations separate.

Otherwise it extends the header's spill interval through the latch
before coloring stack slots. Both PHIs then use the final stack offset.
The parallel copy pass skips unchanged fields and still resolves cycles
when several fields change together. The compiler reports the number
of shared locations as `dispatch homes`. The object test runs a
32-way switch with a call in every arm and a default exit.

## Fold memory operands and narrow results

`tools/llvm_memory.py` searches the scalar meanings offline. The selector
uses the resulting `llvm_memory.h` tables during allocation and emission.
The search covers these cases.

* For each x86-64 signed load width, compare candidate reads with sign
  extension of the corresponding little-endian byte sequence. Require
  exactly one load of the right width. Reading extra bytes can cross a
  page boundary even when those bytes never affect the result. Choose
  the lowest-cost matching instruction and probe its opcode with Fiat.
  A simple load whose only user sign-extends to i64 keeps its original
  read point. The cast shares the result, even across an intervening
  store. The emitter also uses the signed form when reading the low
  bytes of a private scalar spill.
* For x86-64 memory predicates, bind immediate samples and check the
  symbolic template over the encoded immediate width. Try the branch
  meanings against equality and inequality of a masked read with zero.
  The selector requires consecutive load, AND, comparison and branch
  instructions with one use per intermediate. Ordered or shared reads
  keep their original path. A 64-bit mask must fit a sign-extended
  32-bit immediate. Undefined flags cannot justify the chosen branch.
* For each of six LLVM integer operations, ask Z3 whether a bit that
  is zero in both inputs can become one in the result. AND, OR and
  XOR preserve all such bits. Scalar homes already contain zeroes above
  their width, so results below 32 bits can skip the final extension
  on all three targets.
* For x86-64 address formation, compose two single-use 64-bit index
  operations using the coefficient and offset pairs discovered by
  `llvm_strength.py`. For example, a shift followed by an addition can
  become the scale and displacement of one memory operand. Composition
  stops at narrower arithmetic, where wrapping can change the address.
  The normal encoding checks still decide whether the result fits.

The proofs cover symbolic values at a representative base and
displacement. The encoder, allocation and surrounding control flow
remain subject to execution tests. The object report counts these
choices as `signed loads`, `signed spills`, `memory masks`, `clean results`
and `composed indices`.

## Compare register assignments

The [SQLite allocation study](../benchmarks/meaning/README.md#r74-sqlite-allocation-controls)
uses a separate executable, `build/llvm-allocation`. The usual
`build/llvm-object` uses Fiat's register allocator and emitter. Its LLVM
dependencies for bitcode input and analysis stay the same.

The experiment substitutes LLVM 23's PBQP solver for the greedy
assignment step in ten functions. Fiat supplies the ranges, fixed
registers, call restrictions and spill priorities. Each node can spill or
take a register free throughout its live segments. Overlapping ranges
pay infinite cost for sharing a register. The affinity variant adds
128 times the sum of (1 + edge heat) for each phi pair assigned different
registers or spilled, skipping pairs with a hard conflict edge. The
adapter checks the solution against occupied registers before Fiat
assigns spill slots and emits code. This tests a particular cost model
on Fiat's ranges. Clang's own backend can also change the ranges and
instructions.

A separate Fiat-only control drops the live span penalty in functions
with profile data. It retains the header bonuses and join preferences.
Neither experimental path is compiled into the usual tool.

## Forward address and predicate operands

On x86-64 a static stack object has a fixed address relative to RSP.
When its only users are loads, stores, pointer calculations or calls,
compare the generated simple address cost with the reload cost. If
forming the address is cheaper, omit the pointer's register or spill
home. The object keeps its own storage. Fold the frame offset into
memory operands when the combined displacement fits signed 32 bits.
Otherwise form the pointer in the consumer's input register. Integer
aliases and phi operands retain the usual allocation.

For one non-power-of-two index with a signed 32-bit scale and displacement,
multiply the original index by the immediate in the reserved temporary.
Add the base and displacement together. This keeps the base live until
the final write. The short product uses the form checked by
`tools/llvm_compact.py` against x64 meanings for all signed byte literals.
Larger scales reuse the existing immediate multiply encoder.

A constant logical shift may reuse its dying input when the generated
tie mask allows the count. For a materialized integer comparison,
both register and memory comparisons set AL and zero-extend it directly
into the result register. The object log counts scaled products,
frame operands and predicate homes.

These are compiler rules using generated forms and costs. The compiler
supplies frame stability, use restrictions and liveness. The
[allocation study](../benchmarks/meaning/README.md#r75-operand-forwarding)
measures the choices without adding a trace to the production build.

## Choose registers for signed division and branch edges

Run `python3 tools/llvm_flexible.py > tools/llvm_flexible.h` to regenerate
the x86-64 plans. `make llvmcheck` checks the table byte for byte.
The emitter indexes it by divisor exponent and fills in registers.
Search and Z3 run during regeneration.

The generator checks immediate shifts and six binary register operations
against `lib/x64.fi`. It searches one or two right shifts of a copy,
a binary operation with the original dividend and a final right shift.
It extends the quotient with a left shift and a binary operation for the
remainder. Nine probes filter candidates. Z3 checks the full 64-bit
results against the defined paths in `lib/llvm.fi`. Within this grammar
the generator ranks candidates by summed latency, micro-ops and length
using the native rules' `@cost` annotations.

All positive powers of two from 2 through 2^62 have entries. For example,
division by two uses a logical shift by 63, addition of the dividend and
an arithmetic shift by one. This rounds negative odd inputs toward zero.
Narrow inputs are sign extended before the computation and results
return to zero-extended homes. The result must remain distinct from the
dividend while the program still reads it.

For other divisors Fiat keeps its existing unsigned magnitude decomposition.
The generator finds two destructive operations that conditionally negate
a value given a zero or all-ones mask. The emitter reserves RDX at DIV
and uses the existing reserved result and input registers. It can keep
unrelated caller-saved values live. A matching later remainder in the
same block shares the divide and reserves one more temporary for the
dividend sign. This reasoning applies to defined LLVM inputs. It gives
no totalized result for zero divisors or signed overflow.

At a join the allocator breaks ties among legal register assignments by
the estimated work of copies avoided on incoming edges. For an isolated
two-register cycle the generator searches rules that exchange both
values while preserving memory, flags and other registers. It checks
the register fields across non-accumulator pairs. A single exchange
must fit the three moves' micro-op budget and lower the sum of latency
and encoded bytes. Longer cycles and stack transfers keep the temporary.

## Shorten register dependencies on x86-64

`tools/llvm_memory.py` tries CMP and TEST at immediate and sign
boundaries, then runs conditional jumps on the flags from each
candidate. Z3 checks four predicates on a zero-extended i8 or i16
register against the signed LLVM value. A candidate has to beat the
combined `@cost` latency of MOVSX and CMP. The current meanings select
an unsigned comparison with 127 or 32767. For example, a negative i8
in a zero-extended register is above 127. Memory operands and spills
keep their existing paths.

`tools/llvm_compact.py` matches logical operations on a register and a
literal. It checks all 256 signed-byte immediates against the 64-bit
result with dead flags and probes the register fields separately.
It ranks the immediate form against materializing a register constant
and applying the register operation. The i32 emitter takes the low
32 bits with a 32-bit write. Both searches run during regeneration.
The backend reads two guard rows and three opcode pairs.

The [SQLite measurements](../benchmarks/meaning/README.md#r77-local-register-dependencies)
include executed bytes and simulated instruction cache misses.

## Fold shared field addresses

On x86-64, two nearby loads may use the same indexed pointer with
different offsets. The emitter can put the original base and index in
both memory operands. A B-tree lookup in SQLite, for example, reads
two bytes from `base + index` and `base + index + 1`. Both loads keep
their own width and position. Neither waits for a separate LEA result.

`tools/llvm_memory.py` extracts the effective address from the x64 LEA,
load and store meanings. It requires all three to agree. For each scale
Z3 checks the address with a symbolic field offset modulo 2⁶⁴. The
generator compares the LEA latency with the extra `@cost` of up to four
indexed accesses. The four booleans in `fieldModes` gate indexed folds.
The proof covers address arithmetic. Access width, ordering and register
allocation remain the emitter's responsibility.

The emitter considers two to four uses within the next twelve IR
instructions in one block. It accepts direct accesses and one level of
single-use constant-offset GEPs. Every combined displacement must fit
a signed 32-bit field. A call, escaping pointer or ineligible use keeps
the original address. Allocation follows the base and index through
each child to its memory consumer. This can extend their live ranges.

See the [SQLite address breakdown](../benchmarks/meaning/README.md#r78-shared-field-addresses).

## Discover predicate covers without a corpus

A cover here replaces a binary instruction and a comparison with one
instruction that produces flags. The consumer still needs a conditional
jump or SETcc. Run `make llvmcheck` to regenerate the tables and compare
them with the checked-in headers. To inspect one search after building
the tools, run

```sh
python3 tools/llvm_memory.py > /tmp/memory.h
cmp tools/llvm_memory.h /tmp/memory.h
grep 'case guardKey' /tmp/memory.h
```

**What went into the search.** Earlier SQLite traces influenced our
decision to investigate short producer and consumer chains. We also
looked at SQLite IR during the initial manual experiments. SQLite is
therefore a regression benchmark, not a blind holdout. The generator
takes no application IR, traces, execution counts, Clang output or
timings. A person chose the search grammar, cost comparison, encoder
shapes, canonical register representation and resource limits. Neither
a person nor a language model supplies a list of successful rewrites.

1. `tools/llvm_predicates.py` reads total three-register meanings from
   `lib/llvm.fi`. It matches the computed value against x86-64 register
   meanings to price the existing lowering. This gives add, sub, mul,
   and, or and xor and ten integer predicates. Division and shifts have
   domain restrictions and stay outside this search.
2. `tools/llvm_memory.py` enumerates register pairs and register plus
   literal forms from the x64 library and private Fiat extensions.
   It lifts a literal from bindings at 97 and 98 and checks other
   bindings and register fields with assembler probes. Probe checks
   sample the immediate domain. The symbolic proof assumes the lifted
   model and the emitter's encoding contract.
3. Run each flags-only candidate and conditional jump symbolically.
   Reject traps, memory effects, changed registers, conditions that
   depend on undefined flags and condition pairs that cannot be proved
   complementary. The emitter can invert a branch for fallthrough.
   Other flags are dead. Require a strictly cheaper lexicographic
   `@cost` pair (latency, work) than the register operation followed
   by a zero test or register comparison. This is a local estimate.
4. For a zero comparison, Z3 chooses the instruction, condition code
   and, for a literal K, an encoding of the form `a*K+b` modulo 2^64.
   Both coefficients are signed two-bit values. K is zero extended
   for i8/i16, sign extended for i32 and unchanged for i64. Ten fixed
   input pairs seed the search. Minimize the unsigned bit patterns
   of b and a, then the candidate index ordered by cost and encoding.
   Ask a separate QF_BV solver for inputs where the selected condition
   differs from the source predicate and the new immediate fits signed
   32 bits. Feed each witness back to the chooser. Stop after 32 rounds
   or on unknown. The chooser and verifier have resource limits of
   1,000,000 and 200,000 respectively. Only UNSAT admits a cover.
5. For a comparison against either input, try all four wirings of the
   two register operands, including repeated registers. Group the
   conditions by their answers on a six-by-six grid of boundary values.
   Skip constant signatures and prove each surviving match over the
   full width with a resource limit of 1,000,000. A missed match costs
   coverage. A matching signature alone can never admit a rule.

The generator emits `tools/llvm_memory.h`. Modes 0 and 1 test against
zero with register and literal inputs. Modes 2 and 3 test against the
first and second input. In those modes the two coefficient fields
select input registers. The C++ emitter checks adjacency, single use
of the binary result, operand shape and literal range. Existing memory
folds take priority. Compilation uses a switch and no solver. The proof
covers local predicates on zero-extended integer homes. It does not
verify allocation, linking or the whole function.

For example, Z3 found that `(x | K) == 0` on i8 or i16 can use
`cmp x, -2*K` and JE. When K is nonzero the right side is negative
and the zero-extended x cannot equal it. When K is zero this tests x
directly. The second search found that unsigned `(x - y) > x` at
the source width can test the borrow from comparing x with y. Neither
identity appears in the generator.

### Separate x86-64 extensions

We specified the search for 32-bit arithmetic shifts separately. The
generator checks each count from 1 through 31 against sign extension,
64-bit shift and truncation, using the extra meaning in
`tools/fm/x64_scalar.fi`. The scalar form search also checks logical
immediates against materializing the constant in a register.

For direct 64-bit symbol accesses the generator compares the Fiat
memory effects at the same symbolic address and checks cost and bytes.
The emitter preserves the PC32 relocation and subtracts four from the
symbol addend for the trailing displacement. RIP-relative addressing
cannot also take a scaled index. Indexed dispatch tables keep their
original lowering. These extensions have their own hand-chosen shapes
and are excluded from the predicate search counts.

### Search larger graphs with two live outputs

R80 uses the offline R79 experiment in the x86-64 emitter. Run
`python3 tools/llvm_regions.py > /tmp/regions.h` to regenerate the table.
`make llvmcheck` checks it against `tools/llvm_regions.h`. The generator
reads Fiat meanings, costs and encoding probes. No application,
benchmark profile or Clang output enters the search.

We chose the following grammar. The two inputs are distinct i64 SSA
values. The first operation produces z. A path of zero to four more
operations feeds the integer comparison. The first result stays live.

```text
z = A(x,y)
w = z
repeat 0..4 times
    w = B(w,arg)             arg in {x,y}, B may vary by step
p = icmp pred w,bound       bound in {0,x,y,z}
return (z,p)
```

The generator matches total LLVM binary meanings to register producers
with the same result. It runs the machine instruction and conditional
jumps symbolically, rejecting unmodeled effects, incoming flags and
undefined conditions. It checks the opcode and operand fields across
register pairs. It prices the producer with and without a copy against
the first operation plus a comparison. That conservative threshold
gives no credit for removing intervening operations.

For each producer, 16 states represent z, zero, x, y and each of the
six binary operations on z and either input. For each next operation,
six sample pairs narrow the possible destination states. Z3 must prove
that the operation on the current expression equals the destination
for all inputs. An unknown result omits that edge. At each state, 64
sample pairs narrow the possible predicates. A second proof checks
that neither z nor the Boolean answer can differ. Complementary
conditions must also agree under branch inversion. A swap requires
proof for the value and every selected condition.

This gives a simple inductive proof. State zero represents z before
any step. Each accepted edge preserves the meaning of w. The final
test therefore applies to every path reaching its state. The proof
assumes wrapping arithmetic on defined inputs and dead unrelated
flags. It covers these local expressions only.

For example, the search found that after computing `z = x & y`, the
unsigned test `(z ^ x) < x` can read the nonzero condition of that
AND. The bits in z are a subset of the set bits in x. Clearing them
decreases x exactly when z is nonzero. This explanation came after
discovery.

The emitter walks the table after allocation. Both inputs and z must
have register homes. It rejects a destructive overlap unless a proved
swap resolves it. Every intermediate must have one use by the next
instruction. The final consumer uses SETcc or an adjacent conditional
branch with no intervening reloads. A failed guard leaves the original
sequence intact. This pass cannot move effects, allocate more registers
or discover graphs outside the chosen grammar.

See the [path counts and application results](../benchmarks/meaning/README.md#r80-two-live-outputs).

## Discover a decomposition grammar

R81 starts with two symbolic i64 inputs. It learns which expressions
deserve a state, which pairs of states combine and how to reconstruct
each result. An expression can use a result twice, combine two computed
branches or stop at an earlier value. Unlike the R80 flag path, there
is no distinguished first operation or required final comparison.

Run the following commands from the repository root after building the
meaning tools. The third command changes temporary copies of the model
and can take about a minute.

```sh
python3 tools/llvm_grammar.py > /tmp/grammar.h
cmp tools/llvm_grammar.h /tmp/grammar.h
python3 spikes/llvm_grammar_check.py
```

### What the generator learns

1. Read the total binary integer meanings in `lib/llvm.fi`. Match each
   value effect to a register instruction in `lib/x64.fi` using Z3 and
   take the cheapest matching `@cost`. Unsupported operations drop out.
   Flags are dead in this search.
2. Start with x and y. Whenever a state enters the grammar, try every
   operator on all pairs involving that state, in both orders and
   including the state itself. Rank these proposals by longest input
   latency plus operator latency, then by total work. A bit mask of
   dependencies charges a shared node just once. Ties prefer fewer
   dependencies, then earlier inputs and stable operator and input IDs.
3. Evaluate the proposed expression on six fixed input pairs. Only
   states with the same answers need a solver query. To merge with
   one, ask whether any pair of 64-bit inputs distinguishes the two.
   Only UNSAT creates a transition to an existing state. A new state
   denotes its defining expression by construction. An inconclusive
   proof can waste a slot or lose a transition.
4. Stop admitting new states at 40. Keep testing combinations of
   existing states. Store the first representative of each class and
   the proved transitions in `tools/llvm_grammar.h`. This is a bounded
   search. Keeping one representative can miss a cheaper composition
   when a different representative would share more work.

### What the compiler decides

Before loop analysis the x64 emitter considers cuts containing up to
six operations from the same block. It tries at most 16 cuts per root
in reverse instruction order. An instruction can join the cut only
when every user is inside it. Values that still have outside users can
serve as inputs. Either input can be a literal. The compiler tries both
orders for two inputs and looks up the state of each operation.

A replacement must have fewer operations, lower modeled work and no
longer modeled critical path. The emitter chooses the largest work
saving and emits each shared dependency once. It rejects additional
uses of an input that might carry LLVM undef. It rebuilds wrapping
operations without poison-generating flags and leaves adjacent
comparison paths to the flag selector. Use `build/llvm-object
--no-grammar` with the usual arguments for a control run.

The two inputs, one result, i64 width, register-effect model, budgets
and acceptance criteria are engineering choices. The solver establishes
local bitvector identities. It does not prove LLVM's whole poison model,
allocation or a speedup. Load results can be boundary values. Memory
effects stay outside the grammar. No benchmark, profile or target
compiler output enters discovery. See the
[experiments and limits](../benchmarks/meaning/README.md#r81-discovering-the-grammar).

## Discover parameter relationships across a graph

R82 lets the x64 selector carry one literal through a subtree and
combine it with another literal when the subtrees meet. A rule can
also factor a common runtime operand. The generator reads the total
binary i64 meanings in `lib/llvm.fi`, matches register effects and
prices in `lib/x64.fi`, and writes a C++ table. No program IR,
profiles or timings enter the search.

```sh
python3 tools/llvm_parameters.py > /tmp/parameters.h
cmp tools/llvm_parameters.h /tmp/parameters.h
python3 spikes/llvm_grammar_check.py
```

### Search space and proof

We chose the following ways to connect operations. The generator
chooses the operators, the expression for the combined literal, and
the condition under which a replacement works. In the table x and y
are arbitrary values, K and L are symbolic 64-bit literals, and v can
be a runtime value. The letters F, G, H, B, C and T range over matched
operations. An output may omit an operation when the proof allows it.

| Input expression | Candidate replacement | Family |
|---|---|---|
| H(F(x,K),L) | C(x,T(K,L)) | chain |
| H(F(x,K),y) or H(x,F(y,K)) | C(B(x,y),K) | carry |
| H(F(x,K),G(y,L)) | C(B(x,y),T(K,L)) | pair |
| H(F(x,v),G(y,v)) | C(B(x,y),v) or B(x,y) | shared |

Five fixed probes filter candidates. Prefer the lowest sum of register
latencies, breaking ties by work and then by operation IDs. Computing
T at compile time adds no target instruction. Moving a literal can
preserve cost if the whole expression later shrinks. For each rule
Z3 must find the inequality between source and candidate UNSAT.

For chains with no unconditional match the generator tries guards
of the form `T(K,L) == q`, with q drawn from zero, K, L and all ones.
It groups guards by their answers on a fixed grid of 20 values and
keeps those with at least six matching ordered pairs of distinct
values. It tries broader sample coverage first. The result can be
either literal or a binary operation on x and one literal. Z3 checks
`guard AND (source != result)` over all x, K and L. The grid only
limits coverage. A solver limit of 300,000 or an inconclusive result
can leave a rule out. The generator also proves which unsigned C++
primitive implements each literal operation.

For example, the search found that `(x + K) * L` reduces to `x * L`
when the low 64 bits of `K * L` are zero. K = 2 and L = 2^63 satisfy
this guard. Changing K to 3 invalidates it. The generator has no
special case for this identity.

### Combining proofs at compile time

The matcher represents a subtree by its remaining expression and
an optional outer operation with a literal. Each table lookup preserves
that meaning for arbitrary values of the children. This lets a single
rule apply at different depths. For instance, four successive lookups
can move K across four other inputs before combining it with L.
One test uses five independent register inputs and two literals.

The compiler visits up to six binary operations per attempt in a
single block. It treats an interior node with an outside use as a
boundary. The shared-operand rule requires the same right operand on
both branches. The matcher keeps a plan until it knows the replacement
removes operations and satisfies the cost checks. It checks critical
path latency separately from the offline cost sum. A new wide literal
cannot replace only signed 32-bit literals in the parameter plan.
The estimates omit register pressure and exact encoded size.

The proof covers wrapping values on defined inputs. The matcher emits
fresh operations without poison-generating flags. Memory effects,
shifts, division and floating point remain outside this grammar. Use
`--no-parameters` to isolate R82 in `build/llvm-object`. The existing
`--no-grammar` disables both R81 and R82. See the
[tests and results](../benchmarks/meaning/README.md#r82-parameter-relationships).

The [unoptimized bitcode experiment](../benchmarks/meaning/README.md#r831-unoptimized-bitcode)
compares raw Clang output, stack promotion alone and optimized bitcode
while keeping the machine selector fixed.

## Discover machine operand representations

R83 asks which physical inputs can feed a flag-producing instruction
and still answer a source predicate. Run
`python3 tools/llvm_representations.py > tools/llvm_representations.h`
after building `build/fiat`. The generator reads LLVM predicates from
`lib/llvm.fi`, flag producers and branches from `lib/x64.fi` and six
private comparison forms from `tools/fm/x64_operands.fi`. Their costs
assume one cycle for a register comparison and five for a memory
comparison. The latter includes the read.

The search fixes four input contracts and learns the legal instruction
width, opcode and condition under each. These contracts cover two
zero-extended homes, two low slices with unconstrained upper bits,
and either operand in memory with the other in a raw register.
A stack slot uses the same low bytes as a little-endian memory operand.
The search rejects register writes and requires a single exact-width
read for memory forms. It checks the emitter's ModRM convention on all
register pairs with displacement 8 for memory. This check covers
representative addressing forms. The existing address emitter still
handles arbitrary displacement and index encoding.

Sampled signs and equalities only prune. Z3 must prove that the machine
condition agrees with the LLVM predicate on sign-extended inputs and
that the inverse edge complements it. Sign extension preserves both
signed and unsigned order between equal-width inputs. Memory proofs
use a symbolic byte array. Rank valid candidates by latency, micro-ops,
the extra 16-bit prefix, width and encoding. All 160 cells must have
a proof for generation to succeed. For example, the unsigned 16-bit
comparison can drop its prefix by comparing 32 bits in canonical homes.
That choice fails for arbitrary upper bits.

At emission the table serves nonconstant pairs. A single-use truncation
or simple load immediately before its comparison can disappear. The
extra folds exclude selects and branches separated from the comparison. The proof covers
the value and flags under these contracts. Instruction scheduling,
liveness and address construction remain compiler obligations.
Use `--no-representations` for the previous path. See the
[measurement notes](../benchmarks/meaning/README.md#r83-machine-operands).

## Project the grammar across integer widths

R84 extends the x64 expression and literal passes to i8, i16 and i32.
Run `python3 tools/llvm_parameters.py > tools/llvm_parameters.h` to
regenerate the proofs and extension masks. No additional search runs
during compilation.

For each total operator F selected from the Fiat meanings, let P take
the low w bits and Z restore a 64-bit word with zeros above bit w−1.
The generator asks Z3 to refute

```
P(F(x,y)) = P(F(Z(P(x)), Z(P(y))))
```

for arbitrary 64-bit x and y. Once every operator passes, projection
commutes with the entire expression by induction. Each unconditional
i64 equality therefore holds on projected inputs. The compiler can
share all states, transitions and parameter recipes across widths.
It truncates computed literals and guard tests at the operation width.
Projection can make a previously false guard true. Each guarded
implication needs its own proof at each width. Missing proofs stop
generation.

There are two cast patterns. When the output truncates back to the
input width, projection permits either input to be sign- or zero-extended
independently. When the output stays wide, the search tests whether
a single extension of the narrow result agrees with the operation on
two equally extended inputs. It intersects successful operators over
all six width pairs for each extension kind. An unknown result excludes
the operator. The generated masks admit AND, OR and XOR for both kinds.
The selector consumes private extensions and requires a private binary
result when removing a truncation. It creates fresh unflagged operations.

The search fixes the cast patterns and uses LLVM integer cast semantics.
Fiat supplies the binary meanings and the original register costs. The
costs rank same-width rewrites. The cast filter counts removed operations
and assumes the same operator cost at each width. Normalization and
register transfers can change actual machine cost. The proofs cover
local values on defined inputs. They do not certify allocation, scheduling
or all LLVM poison behavior.

Use `--i64-grammar` to restore R83's widths and disable cast folding.
`--no-grammar` disables all three passes. `--no-parameters` leaves
cast folding and the expression grammar active. See the
[width experiment](../benchmarks/meaning/README.md#r84-integer-widths).

## Select machine plans after allocation

R85 keeps the LLVM graph intact. For a scalar x64 binary operation
with a literal on the right, the emitter knows the physical source
and destination. The same expression can warrant different code
depending on whether they coincide. Use `--no-machine-plans` for the
previous lowering with every earlier pass still active.

Regenerate with `python3 tools/llvm_machine.py > tools/llvm_machine.h`
after building `build/fiat`. The offline search proceeds as follows.

1. Read the total binary operations from `lib/llvm.fi` that have a
   matching register effect in `lib/x64.fi`. Reuse the six proven
   primitive spellings for concrete filtering.
2. Inventory scalar register forms with one REX prefix, an optional
   0F escape, ModRM and an optional C1 count from 1 through 63.
   Symbolically execute their Fiat meanings. Reject memory, traps,
   extra writes and results that depend on undefined values or hidden
   inputs. Arithmetic flags may change. Check the encoder's register
   fields against `build/fiat --probe` for every legal register binding
   of each retained template.
3. Enumerate the identity, single steps and bounded pairs. Start a
   pair with a transfer, a constant self-operation or a counted
   instruction. The second step reads the destination. Two count
   operands must agree. A distinct output register needs a first
   step independent of its old value.
4. For each source operation F(x,k), find a probe x where Z3 proves
   the result equals k or its negation for every k. Evaluate the
   machine sequence there to recover the literal. Reject disagreements
   on the remaining probes. Require Z3 to prove equality for every
   input satisfying the home contract. An i32 home has zero high bits
   on entry and must have zero high bits on exit. An i64 home is
   unconstrained. Unknown proof results cannot authorize a plan.
5. Compare latency plus micro-ops using Fiat `@cost`. Require a strict
   decrease and no increase in modeled latency. Break ties by latency,
   estimated bytes and spelling. The baseline models direct displacement
   and multiply forms, otherwise the register operator plus any copy and
   wide literal load. Copies and literal loads can overlap. The estimate
   uses register prices for immediate logic and 64-bit costs for
   corresponding word operations. It omits alignment, execution frequency
   and scheduling context.

The generated switch uses the operation, width, literal and register
tie. A miss follows the existing path. For example, a fresh output for
`x & 65535` can use a single zero-extending register read. A tied
destination already has a one-instruction immediate alternative, so
that case keeps its original code. A tied multiplication by −2³² can
use a shift followed by negation. The same two steps would overwrite
a live source in a different destination assignment.

This is a local value proof under dead flags. The emitter still owns
register allocation, placement and the legality of eliding copies.
See the [measurements](../benchmarks/meaning/README.md#r85-machine-plans).

## Choose machine decompositions during final layout

R86 adds a late x64 pass over register shifts and hot loop headers.
Run `python3 tools/llvm_layout.py > tools/llvm_layout.h` after building
`build/fiat`. Use `--no-layout` for the R85 emitter, including its
original padding before branch shortening.

The offline search reads the three scalar i64 shift meanings in
`lib/llvm.fi`. For counts 1 through 63 it considers the existing copy
and shift against x64 register-register-immediate forms with signed
byte literals. Two probes index the candidate results. Z3 must prove
the source operation defined at that count and prove both machine
results for arbitrary input bits. The direct form must be independent
of the previous destination. The generator checks the four-byte
encoder against Fiat for all 256 register bindings. With the current
models, shifts left by one through six have a direct multiply
alternative. Arithmetic flags must be dead. Tied registers retain their
existing one-instruction shifts.

For alignment, the generator considers operand-free fallthrough
meanings with no register, flag or memory effects. Eight private Intel
NOP forms in `tools/fm/x64_padding.fi` supplement the one-byte form.
For each gap from zero through 15 bytes, dynamic programming minimizes
total Fiat latency plus micro-ops, then instruction count and byte
order. The private forms each have an estimated cost of one and one
micro-op. They use Intel's recommended encodings and have no memory
access despite their ModRM fields.

### Layout algorithm

The emitter reserves seven bytes for each competing shift sequence
and 15 for each hot header. It shortens branches conservatively and
remaps these sites. This order matters because shortening an earlier
branch can move an already padded header off its boundary.

A second dynamic program keeps one minimum score per number of bytes
removed modulo 16. At each site it knows the actual start residue,
including all fixed code between sites. A shift can keep seven bytes
or use four. A header must end its padding on a 16-byte boundary.
Each transition adds its byte count and the following costs.

- A shift adds four per micro-op, four per instruction straddling
  a 16-byte boundary, and the serial latency times a dependency weight.
  The weight is six if a use occurs in the next two IR instructions,
  a phi or another block. Otherwise it is two.
- Padding adds four times its offline cost. This treats each gap as
  executable on entry. Jumps and backedges target the aligned label.

These weights, templates and 16-byte window are engineering choices.
The dependency test is a proximity heuristic on SSA uses after register
assignment. It does not simulate hardware scheduling. A shorter
sequence can still win at a dependent site if it avoids enough padding.

Backtracking fixes the choices. The emitter only shrinks reserved
spans, so no previously fitting branch can overflow. It remaps labels,
branch patch positions, relocation offsets and switch entries and
bases before resolving displacements. Some near-limit branches could
fit after this pass and remain long. Runtime work for selection is
bounded by 16 states per site with no solver or assembler calls.
See the [measurements](../benchmarks/meaning/README.md#r86-final-layout).

## Select a register result and several predicates together

R87 extends the x64 object emitter. Run
`python3 tools/llvm_outputs.py > tools/llvm_outputs.h` with the same
dependencies as the region generator. Use `--no-outputs` for the R86
control. The older path transducer still handles single dependent i64
comparisons and paths through intermediate expressions.

The generator takes total binary operations and ten comparison meanings
from `lib/llvm.fi`. It executes register pairs and conditional branches
from `lib/x64.fi` symbolically. Only straight-line, defined producers
with one register destination, an unchanged source, no memory changes
and no scalar writes outside flags qualify. Both condition polarities
must agree under inversion. The encoder checks every register pair
against the Fiat assembler, including the explicit REX prefix on i32.

For each width, producer and input order, form the four nodes zero,
left, right and result. Compare every ordered pair of distinct nodes.
A 36-input signature filters impossible and apparently constant matches.
Z3 must then find the disjunction of a wrong register result and a wrong
predicate unsatisfiable. At i32 the register result must be zero extended
even with arbitrary incoming high halves. Sign extending the low halves
of both comparison inputs preserves signed and unsigned ordering.
Unknown proofs yield no entry. Predicates proved for one producer and
order can be combined by conjunction without enumerating subsets.

The price is the lexicographic pair of latency and uops. Require strict
improvement over the register operation plus one compare, charging
a move when the destination is fresh. The baseline operation uses the
existing i64 register cost model for both widths. Each additional
comparison shares the producer. Materializing a bit still costs SETcc
and MOVZX. No latency credit is assigned for eliminating later tests.

After allocation, index by width, operation and whether the destination
ties the right input. Require distinct resident inputs and a register
result. Consume consecutive covered comparisons in program order.
Only flag-preserving materializations and home stores may intervene.
A final folded comparison can feed an adjacent branch when there is no
block reload. Stop at the first miss. No flag liveness crosses a block.
This reuses the backend's SETcc/Jcc correspondence and register allocator.
The proof covers the selected value and conditions, not the entire emitter.

## Bound regional synthesis offline

R88 adds an offline oracle in `tools/llvm_oracle.py`. It has no path into
the online emitter. The first target is RV64 with two i64 inputs in x10
and x11, one live result in x10, caller-saved temporaries and no memory,
control flow or traps. A register result may feed multiple consumers.

The search grammar admits a flat 64-bit SMT addition, subtraction,
bitwise AND, OR, XOR or multiplication of two register inputs. The
primitive interpreter is fixed. Instruction spellings, costs, matches
to total LLVM meanings and legal operand symmetries come from the
libraries and proofs. Projection rejects other register effects.
The grammar has no free zero input, shifts, internal moves, immediates
or extensions. Identity on x10 costs zero. Returning x11 alone costs
the annotated move. Every other root writes x10 directly. The objective
is the sum of the first `@cost` components, including each shared node
once. It is a serial work estimate.

Enumerate topologically ordered programs by increasing total price.
An unconsumed node must eventually feed the root. One more binary
operation can reduce the number of unconsumed roots by at most one.
Reject prefixes that cannot connect within the remaining budget and
omit reversed operands only after proving symmetry. Any minimum program
in this grammar can drop dead computations because prices are positive.
Equivalent topological orders can still be visited separately.

Six concrete pairs filter candidates against every source node. Z3
refutations add goal-specific counterexamples. Only an unsatisfiable
64-bit mismatch admits a replacement. The first unresolved price caps
the reported lower bound. Stop attempting proofs for a goal after four
unknowns at 500,000 solver resource units each. A more expensive search
candidate cannot tighten that lower bound. The search shares no
observational equivalence classes across programs.

For longer regions keep the cheapest of the original subtree, composition
of the two retained child plans and a proved whole-node replacement.
This is greedy above the search budget. Substitution preserves equality
by congruence. Recheck the actual allocated register operands, including
aliases, against the symbolic operation and encode with Fiat probes.
The physical register pool suffices for the generated regions.
Matching lower and upper prices certify optimality only within this
grammar. LLVM and Fiat can emit instructions outside it.

See the [R88 comparison](../benchmarks/meaning/README.md#r88-bounded-regional-oracle)
for the reproduction command and the limits of the cycle model.

## Generalize regional proofs into a rewrite grammar

R89 adds an RV64 matcher to `llvm-object`. Regenerate with
`python3 tools/llvm_regional.py > tools/llvm_regional.h`. The generator
uses R88's projected register operations, annotated prices and total LLVM
matches. It never reads input bitcode, oracle results or a profile.

1. Treat two arbitrary i64 values as free parameters. Enumerate all
   connected expressions through price two. Keep the first representative
   of each class in price order. Concrete signatures find possible matches.
   Only an UNSAT mismatch permits merging. Unknown can retain an extra
   state or omit a transition.
2. Compose every pair of representatives with each matched source
   operation. Prove that the resulting expression equals a retained
   representative for every pair of 64-bit inputs. Record its index or
   255 for a miss. A result of price two or less can summarize a much
   more expensive program. Repeated transitions have no fixed tree depth.
3. Derive the RV register encodings from Fiat probes and check changing
   fields and aliases. The online table has 73 states, 3,108 proved
   transitions and 26,645 bytes of transition storage. It contains
   add, subtract, AND, OR and XOR. Multiply costs three and falls outside
   this grammar.

During a forward scan each SSA value can carry six facts. A fact records
a pair of earlier SSA values and the state that expresses the current
value in terms of them. Try both immediate operands as a new boundary.
Also try boundaries inherited from either child if both children can be
expressed there. Treating arbitrary intermediate values as parameters
lets one proof cover many surrounding computations. The cap can lose
opportunities. No runtime solver or fingerprint participates.

A region spans at most 24 consecutive eligible operations and eight
inputs. A 64-bit mask counts the union of the operations required by
each plan. A local rewrite must reduce this cost. Since local choices
can duplicate shared work, compare the final root against the original
region too. Inside a larger function require a strict reduction, closed
intermediate uses and no increase in boundary uses. Preserve unrelated
users and refuse constants. These are wrapping integer identities on
defined inputs. The matcher never introduces overflow promises.

For eligible single-block integer leaves, keep arguments in ABI homes
and reuse seven caller-saved temporaries after their last uses. Write
the final operation directly to x10. Retry the original plan on growth
or allocation failure, then fall back to ordinary lowering. Keep the
ordinary backend for other functions. The option `--leaf-only` isolates
allocation and direct emission. `--no-regional` restores the R88 control.

See [R89 results](../benchmarks/meaning/README.md#r89-regional-grammar)
for separate measurements of rewriting and allocation.

## Rewrite partial DAGs with several live outputs

R90 extends the RV64 path in `llvm-object`. Use `--no-partial` for
R89's contiguous single-result control. The fast leaf allocator is
unchanged. Regenerate with `python3 tools/llvm_regional.py`.

For parameters x and y, suppose an earlier live output implements
state S(x,y). For each proved transition producing T with S as an
operand and x, y or S as the other operand, record the operation and
ordered operand indices. Equal states allow direct forwarding. Both
results are preserved by construction. The extra 73 by 73 byte table
contains 71 forwarding entries and 249 one-operation witnesses.
The generator requires unit price and checks that projecting each
operation to 32 bits commutes with evaluation. By induction the
identities transfer to i32. Costs use the RV64 register model even
when narrow lowering needs extra normalization.

The emitter scans each basic block separately at each width. Take up
to 24 eligible nodes and eight boundary values at a time. A boundary
can be any earlier matching-width SSA definition or an integer
constant. An intervening comparison, load, store, call or other
unsupported operation keeps its original position. It can use one
result and produce an input for another. No memory equivalence is
assumed. Arithmetic rewrites stay inside one block. Uses outside it,
including loop feedback through phi nodes, count as live outputs.

Count internal uses to identify escaping definitions. Visit them in
source order. Compare the standalone plan with ways to reuse each
earlier output on the same parameter pair. Charge only operations
outside the union of plans already selected. Accept a region only
when the complete union costs less than the original. The search is
greedy and bounded by the fact and plan storage limits.

Before changing IR, check that each result's new boundary dependencies
are a subset of its original dependencies and that total boundary
references do not increase. Reject direct forwarding of a boundary
to a root with multiple uses. These guards limit poison propagation
and duplication of undef choices. Materialize each operation once at
the first escaping definition that needs it. Redirect users and erase
the original arithmetic in reverse order. SMT proves the arithmetic
identities. Correct scheduling and SSA updates remain obligations of
the implementation.

The counters distinguish accepted regions with multiple outputs,
all outputs in accepted regions, and results explicitly reusing an
earlier output. A multi-output region can simplify just one output
while preserving the others. See the [R90 measurements](../benchmarks/meaning/README.md#r90-partial-dags).

## Select mixed-domain RV64 regions

R91 adds a typed grammar to the ordinary RV64 emitter after the
partial-DAG pass. Run `python3 tools/llvm_mixed.py > tools/llvm_mixed.h`
to regenerate it. Use `--no-mixed` to isolate the change. Earlier
ablation switches leave this stage enabled.

### Discovery protocol

The offline generator takes no program, trace or frequency profile.
It uses the existing RV64IM inventory, `lib/llvm.fi`, `lib/rv64.fi`,
the Fiat encoder and the target's `@cost` annotations. The search
space is supplied explicitly. Its variables are the source operation,
width, operand class and required high bits. The generator discovers
which instruction, operand order and immediate relationship satisfies
each combination. It ranks matches by latency, then micro-ops, with
stable lexical tie breaking. It does not infer a cost model.

* Start with a register holding a zero-extended i8, i16, i32 or a full
  i64. A truncation instead accepts arbitrary upper bits. Project the
  LLVM meaning at the operand width and demand the entire 64-bit
  result, including sign or zero extension. Extending both comparison
  inputs by sign preserves both signed and unsigned order at equal
  width. Restrict shift counts to the defined range.
* Try both register orders, literal n, -n and n+1, and a bounded set
  of constant fields for unary and zero cases. Non-shift literal
  families cover 0 through min(2046, signed maximum). Reject an
  unencodable field anywhere in the family. Check encoding examples
  including endpoint fields, high registers and ties. For immediate
  semantics check two bindings and symbolize the captured literal.
* Bucket by concrete results. Accept only UNSAT for a guarded mismatch
  in Z3. For a single simple read use byte arrays, require a single
  read of the same width at base plus displacement, and prove the
  sign-extended result at a representative displacement with arbitrary
  base and memory. The address syntax check ensures changing the
  displacement translates that same read.

For example, the search found `srai` by 31 for a zero-extended i32
compared signed-less-than zero. It found `addw` for i32 addition
followed by i64 sign extension and `lw` for an equally demanded i32
read. None of those target mnemonics is specified as the answer.

### Composition and limits

The online key selects one of 108 scalar productions or three reads.
A missing entry falls back to ordinary emission. Canonical results can
feed the next production directly. A signed producer needs a sole
i64 sign-extension user. Alias the cast during allocation so the
original home remains live across calls and joins. A second observer
of the narrow value prevents this substitution. Keep the read at its
original instruction even across an intervening store. An explicit
signed register demand, including a signed i32 address index, can also
consume a canonical home without changing it.

The table covers local producer/consumer regions and their composition.
It does not optimize arbitrary mixed DAGs jointly, move memory accesses,
or cover FP, SIMD or other targets. SMT proves value equalities under
the stated input contracts. The encoding probes, LLVM width projection,
allocator, placement and alias handling remain trusted implementation
boundaries. A table hit may replace an equally cheap sequence.
See the [R91 measurements](../benchmarks/meaning/README.md#r91-mixed-domains).

## Share signed representations across joins

The optional R92 pass runs in `llvm-object` on x86-64, AArch64 and RV64 before loop
planning and register allocation. Use `--no-demand` to restore the
R91 path. Regenerate with
`python3 tools/llvm_demand.py > tools/llvm_demand.h`.
The offline search takes no application or trace input.

### Derive transfer permissions

For each width w in 8, 16 and 32, take two symbolic w-bit values X
and Y. Let S and Z extend them to signed and unsigned 64-bit homes.
For each operation from the R91 source vocabulary ask whether

    op64(S(X), E(Y)) = S(op_w(X, Y))

on all defined narrow inputs, trying E = S and E = Z in order.
For comparisons the right side is the predicate bit. The generator
uses the LLVM Fiat meanings with width projection, excludes undefined
shift counts and also checks definedness on the widened side.
Only UNSAT on the mismatch enables a bit in the generated table.

Z3 admitted 42 width/operation combinations. AND, OR, XOR, arithmetic
right shift and all ten predicates preserved the result at each width.
In particular sign extension preserves unsigned order among values of
the same width. Addition can overflow the narrow range and logical
right shift can expose the new high bits. Neither transferred.

Independently, enumerate pure single-read meanings, match byte-array
results to the demanded sign extension at the original width, then
rank by annotated latency and micro-ops. The emitter reuses the x86
and RV signed reads. For AArch64, probe the scaled immediate layout
at representative registers and displacement endpoints. Emit directly
only at scaled offsets. An indexed read keeps its existing address
calculation and explicitly extends the loaded register.

### Bound online work

Consider a simple read, an RV producer with a signed R91 cover, or a
phi with up to eight incoming constants or single-use producers.
The phi needs at least one producer. Grow at most 16 nodes, including
the root, through proved operations with a constant right operand.
The restriction gives each consumer one variable predecessor.
Stop and decline the whole region on an unsupported use.

Compare a canonical zero-extended home against one signed home.
Credit avoided extensions at explicit signed casts, signed address
indices and qualifying signed comparisons. Charge for each restoration
at a zero-extended observer. For reads, add the difference between
the target's existing reload latency estimate and the signed form.
The conversion costs price the existing emitter sequences with
`@cost`. Accept only positive estimated savings. Protect already
fused x86 memory comparisons. This local heuristic ignores frequency,
constant materialization, indexed fallback costs and spill changes.

Keep each producer in place. Widen the phi on the original predecessor
edges and emit lifted operators at the old definitions. Preserve low
slices with truncations, including at stores. Reconstruct a canonical
home at each explicit zero extension. Incoming constants are extended
on their own edges. No read moves through a store or branch.

SMT establishes the local transfer identities and sampled-address
read identities. The width model, scaled field interpolation, SSA
rewrite and allocation remain implementation obligations. The pass
does not solve arbitrary loop-carried representation cycles or
multiple interacting variable inputs. Only the shared transfer
grammar and signed loads cover all three targets. R91's arithmetic
producer table remains RV64-specific.

See the [R92 measurements](../benchmarks/meaning/README.md#r92-shared-representations).

## Prove two-input representations across loop feedback

R93 adds an offline table and a bounded SSA planner for integer values.
Select this planner with `--ssa-reps` since R94.
Use `--no-compat` to keep the single-input pass and disable the new
graph rewrites. `--no-demand` disables both. Regenerate with
`python3 tools/llvm_compat.py > tools/llvm_compat.h`.

### Independent input contracts

For each of the nine R91 binary operations and each width 8, 16 and
32, vary the two inputs independently. Each register may hold just
the correct low bits (L), a zero extension (Z), or a sign extension
(S). For L, quantify arbitrary upper bits. Build the narrow reference
from the LLVM Fiat meaning with the same width projections as R91.
Restrict shifts to defined counts and require definedness of the wide
operation. For each candidate output contract, ask Z3 for a mismatch.
Only UNSAT permits a transfer. A zero row entry stops propagation.

For example, multiplication can consume two L inputs and produce L.
AND with a Z input can recover Z even when the other input is L.
Logical right shift of L can reveal unwanted high bits. These facts
come from the solver. The representation vocabulary, operation set
and bounds are supplied. Target costs use R92's Fiat-derived conversion
prices and existing native producer covers.

### Selection and induction

Collect observers while scanning for shared memory accesses. After
forwarding, walk back from signed demands to R92 producers, queuing
each at most once. Weak handles cover deletion by earlier plans.
For the new pass start at simple stores or extensions to i64. Grow
backward through binary definitions and phis with at most four inputs,
up to 16 definitions total. Require at least one two-variable operation,
an external variable and no outside observer except the original sink.
Keep x86 i32 on its existing native path.

Choose S for a signed exit, otherwise Z. Normalize external inputs to
that contract. Initially propose that all internal definitions also
preserve it. Intersect guarantees at phis and look up both operands
at other definitions. Weaken a failed exact guarantee to L if proved,
otherwise reject. Iterate until stable. Each definition can weaken
only once. A stable assignment establishes the invariant on initial
edges and preserves it on backedges. A signed exit requires S. For a
Z exit charge a final truncation when only L survives. A narrow store
already observes only the low bits.

Estimate the benefit from the normalizations removed, excluding existing
clean producers and mixed covers. Charge signed boundary conversions
unless a sole simple read can supply them. Only accept a positive score.
The estimate ignores register pressure, dynamic frequency and potential
changes in immediate encoding. Build wide definitions in the original
blocks, wire their dependencies in a second pass and preserve phi edge
identity. Widened arithmetic carries no new overflow promises. Keep
memory operations in place. The proof covers local value transfers.
Graph construction, target costs, allocation and encoding remain separate
implementation responsibilities.

The feedback counter counts a phi only when it is reachable from itself
along selected data dependencies. It excludes joins without cycles.
See the [R93 measurements](../benchmarks/meaning/README.md#r93-two-input-representations).

## Select representations during machine emission

R94 is the default in `llvm-object`. It chooses result width while
writing allocated machine instructions. It skips the R92/R93 observer
list, region cloning, phi reconstruction and representation casts.
The direct path retains the R91 producer table and R92 single-use
signed reads. Some joint signed choices remain specific to the SSA path.

| Mode | Representation policy |
|---|---|
| default | Direct emission and single-use signed reads |
| `--no-emission` | Single-use signed reads without R94 width selection |
| `--ssa-reps` | R93 SSA planner including R92 signed demands |
| `--no-compat` | R92 signed demands alone |
| `--no-demand` | R91 control |

### Offline evidence

Run `python3 tools/llvm_emit_reps.py > tools/llvm_emit_reps.h` and
`python3 tools/llvm_mixed.py > tools/llvm_mixed.h`. The generator
takes no workload, trace or profile. It searches three-register Fiat
meanings with a single assignment. For AArch64 it asks whether a
W-register instruction produces the complete zero-extended low 32
bits of the LLVM operation on two arbitrary X registers. Compare the
annotated latency and micro-ops against the cheapest matching full
register form plus extraction. Probe register fields at zero, high
and tied register numbers. No matching W multiply was available.
Use the selected word forms only on the register path, after giving
the immediate encoder its usual opportunity.

For each selected RV64 non-shift binary recipe, remove the high-bit
preconditions on register inputs and retain the literal constraint.
The extra table field records no proof (0), equality of the low bits
(1), or equality of the entire register (2). A logical shift right
cannot in general consume arbitrary upper bits. A missing proof
therefore blocks the omission. When an exact projection is still
needed, compare the existing unary immediate rule's conversion price
to the cost of the two shifts in the ordinary RV cleanup.

### Online decision

Resolve the input cover names to integer operation indices once per
module. During emission, ask whether an 8-, 16- or 32-bit binary or
truncation result can keep arbitrary upper bits. Visit at most 12
definitions and 24 use edges. Check every use, including uses in
other blocks. Stores at the original width, smaller truncations and
explicit sign extensions that read the low bits can end the walk.
Follow phis and operations that can pass upper bits along. A visited
definition has the same low-bit obligation on every incoming path.

Require R93's low-input transfer for both operands independently.
An ordinary arithmetic consumer that restores the result width is
a boundary. If that cleanup is also omitted, the consumer must
independently discharge the obligation at all of its uses. An RV
mixed instruction needs its own transfer proof. A consumer with a
constant mask may establish exact high bits. Reject unsupported
operations, folded x86 consumers and budget exhaustion. High-bit
observers such as zero extensions retain the ordinary cleanup.

The solver establishes local identities under the width model.
Correctness still depends on the encoding templates, use traversal
and emitter implementing the checked operations. The cost comparison
is local. It omits scheduling, cache effects and branch alignment.
See the [R94 measurements](../benchmarks/meaning/README.md#r94-direct-representation-selection).

## Fuse addresses and memory predicates

R95 (#150) extends x86-64 machine selection in two independent places.
Use `--no-fusion` to disable both while retaining R94. Neither choice
rewrites the source module. There is no online solver or profile input.

* A scaled GEP with one constant-offset GEP child can supply the base,
  index, scale and displacement directly to the final memory operand.
  Reuse the `fieldModes` proofs in `tools/llvm_memory.py`. They check
  effective address equality for symbolic base, index and offsets using
  the bound Fiat LEA, read and write expressions. Indexed access cost
  must pass the existing conservative four-access test. Require the
  combined displacement to fit signed 32 bits, 64-bit default addressing,
  and a local memory consumer within twelve instructions without a call.
  Allocation follows the deferred uses through both pointers.
* For a simple integer load, extension, literal comparison and flag
  consumer, compose the existing memory-to-branch proofs with a new
  operand search. The memory proof checks one read of the original
  width, unchanged registers and memory, and a defined branch condition.
  For each input width (8, 16, 32), each embedding (zero or sign), and
  each of ten integer predicates, try all ten proved memory relations.
  Ask Z3 for a counterexample over arbitrary data and an arbitrary
  encoded byte, for every wider result width through 64 among 16, 32
  and 64. Keep only equivalent choices cheaper than the separate
  reference load and register comparison under lexicographic
  `@cost` latency and micro-op count. This reference is a proxy,
  using the full-register read and charging no extension.

For example, `icmp slt (zext i8 %v to i64), 128` becomes a byte comparison
with encoded byte 0x80 and an unsigned condition. On a 16-bit load the
same byte decodes to 0xff80. Zero extension would yield 65408, so that
match fails. The emitter checks the exact literal round trip before
deferring either definition. Require adjacent single-use load and
extension. Emit the comparison at its original position for a boolean
result or at an immediately following branch, accounting for inversion.
Reject deferred select consumers. The flags die after Jcc or SETcc.

The grammar boundaries and online legality checks are explicit C++.
The solver discovers the condition mappings within those boundaries.
The proofs cover value relations and the modeled address expressions.
Encoding, liveness, and the composition of the emitter paths also rely
on differential testing. See the [R95 measurements](../benchmarks/meaning/README.md#r95-address-and-predicate-fusion).

## Pair short loop iterations

[R125](../benchmarks/meaning/README.md#r125-paired-iterations-across-placements)
adds an experiment to `build/llvm-placement` only. Set `FIAT_PAIR=1`
to duplicate eligible iterations and `FIAT_PAIR_LOG=1` to list their
offsets and sizes before shortening. Set `FIAT_NATURAL=1` to skip
the placement manifest. The benchmark checks branch inverses offline
and compares the emitted programs with Clang.

## Compare function placement

The [R124 experiment](../benchmarks/meaning/README.md#r124-function-placement-controls)
uses a separate `build/llvm-placement` executable. For one module per
process it reads one aligned decimal text offset per function from
standard input in emission order. It rejects missing, overlapping and
misaligned offsets. The ordinary `build/llvm-object` omits this code.
Use placement.py to generate offsets and check linked addresses.

## Delay frame setup on early returns

R123 (#150) adds four opt-in modes to the x86-64 ELF emitter.
The [measurements](../benchmarks/meaning/README.md#r123-argument-homes-and-early-returns)
compare them on unmodified SQLite bitcode.

* `--joint=bind` reserves the incoming RDX, RCX, R8 or R9 for a
  scalar argument whose entire live range fits within the first 24
  allocator steps in the entry block. Calls, fixed uses and earlier
  reservations can veto the binding. RDI and RSI remain available
  for scratch operands during ordinary emission.
* `--joint=entry` writes the zero extension of an 8-, 16- or 32-bit
  register argument directly to its assigned register and skips
  unused scalar register inputs. Spilled arguments still use the
  ordinary transfer.
* `--joint=wrap` delays the whole frame until after an entry guard.
  The fast path uses incoming registers. The framed edge runs the
  original prologue and parallel copies. A shared return remains
  available to framed predecessors.
* `--joint=abi` combines the three options. Other targets keep their
  usual allocation and emission.

The guard must occupy the whole entry block. It compares an argument
or a single-use simple load from an argument plus constant displacement
against a signed byte literal or null. Use the generated memory
comparison table for width, opcode, extension and branch polarity.
The return edge can return void, a constant integer, null or an
argument, including through an exit phi. Reject other computations,
escaping loads, variadics, stack parameters, by-value aggregates and
hidden result pointers. This handles a single early exit. It does
not place individual register saves in arbitrary successor blocks.

`reserved inputs` counts bindings before ordinary ranking. `direct
arguments` and `unused arguments` count transfers changed or skipped.
`guarded frames` counts eligible functions and `guarded saves` sums
the number of registers saved on their framed paths. These static
counts do not predict the number of early returns.

## Compare groups of functions

The [R122 call graph experiment](../benchmarks/meaning/README.md#r122-sqlite-call-graph-swaps)
takes the R121 directory after `--cross`. It groups functions by call
frequency, links Fiat and Clang copies together, and verifies that
symbol addresses stay fixed when a group changes compiler. Use
`--traffic` to repeat with functions ranked by executed register
copies and pushes and pops. This changes whole functions. It cannot
isolate the cost of an individual instruction.

## Compare executed interpreter regions

The [R121 oracle](../benchmarks/meaning/README.md#r121-executed-interpreter-regions)
builds SQLite with 17 Fiat configurations and one Clang control.
It checks dispatch order, reports the cheapest measured implementation
of each opcode and times the best whole function by instruction count.
Use `--inspect 94` for Column's instruction mix and `--cross 4` to
vary the compiler for the rest of SQLite independently. The per-opcode
minima ignore register transfers across boundaries. Only whole
functions are linked and timed.

## Repair short loop intervals

R120 (#150) adds three x86-64 options to `build/llvm-object`.
`--joint=hot-spills` tries to place short spills after global coloring.
`--joint=hot` also runs the backward operand-chain pass in eligible
blocks. `--joint=hot-ranges` reports those blocks with a successful
repair or chain in the same format as `--joint=priced-ranges`.

Use the existing loop forest. When trace layout supplies block
frequencies, require a score of at least four on the allocator's
1–64 scale. Otherwise consider every loop block. The input profile
guides eligibility only. A missing profile requires no training step.

Consider a spilled instruction with a single live segment spanning
at most 24 allocator steps. Check the occupancy masks over the whole
segment. If no register is free, try moving one nearby short interval.
Skip pinned ranges, arguments, phis and paired ranges. Charge one
register transfer at the displaced definition and one per direct use.
Require the sum to cost less than a stack round trip using the generated
Fiat costs. This estimates lost ties. A later folded load or promotion
can erase the predicted saving.

The new register must be free throughout the neighbor's lifetime.
Its old register must be free everywhere else the spill needs it.
Keep the same callee-save prefix. Update only the affected intervals,
before local reuse allows two owners at a read/write boundary. The
backward pass then tries to move a single-use producer chain into
its consumer's register, subject to the existing operand constraints.
Neither pass changes the schedule or reruns the allocator.

`hot trials` counts eligible spills, `hot moves` counts displaced
neighbors, and `hot rescues` counts new register assignments before
ordinary recovery. The [measurements](../benchmarks/meaning/README.md#r120-incremental-loop-allocation)
compare executed traffic with these static counts.

## Check loop plans against allocation

R119 (#150) adds two x86-64 experiments to `build/llvm-object`.
Both use the [R118 planner](#plan-across-multi-block-loop-edges)
and leave the default unchanged. See the [measurements](../benchmarks/meaning/README.md#r119-allocation-replay).

* `--joint=priced` compares the proposed windows of a function as a
  group against its ordinary order and register assignments.
* `--joint=budget` limits replay to functions of up to 512 IR
  instructions. The module allowance is one eighth of its instruction
  count before per-function lowering, with a floor of 64. In module
  order, charge each function once at its post-rewrite size if it
  produces a proposal. This bounds input size, not elapsed time.

The emitter records both instruction orders and runs the allocator
through local spill recovery on the proposed order. It then restores
the original order and clears the proposed ties and homes. Both runs
use the actual live intervals, call constraints, fixed registers and
interference masks. A rejected proposal continues in the ordinary
allocator. A winner runs allocation once more to commit its assignments.

For each spilled value, charge reads at the use and writes at the
definition. Phi writes use incoming edges. Each cost has weight one
plus the allocator's frequency estimate. The score also charges
register transfers at joins, untied binary operations and extra
address latency for an untied add. Costs come from the generated
Fiat tables. Reject increases in weighted spill cost, spilled value
count or the callee-save register prefix. Otherwise require a strict
decrease in total estimated cost.

The comparison precedes stack-slot numbering, promotion, reload
folding and final layout. It does not guarantee fewer dynamic accesses.
`priced functions` counts comparisons, `spill vetoes` counts rejections
by the three limits and `accepted functions` counts committed winners.
`path plans` still counts proposals. Use `--joint=priced-ranges` for
block ranges of committed plans in the unrestricted experiment.

## Plan across multi-block loop edges

`build/llvm-object --joint=paths` enables R118 (#150) on x86-64.
It targets blocks whose innermost natural loop has multiple blocks.
Use `--joint=loops` separately for R117 single-block planning. The
[measurements](../benchmarks/meaning/README.md#r118-multi-block-loops)
explain why both remain opt-in.

Two reverse sweeps propagate an estimate of downstream latency along
SSA operands, including backedges. Competing users contribute their
maximum, capped at 64 cycles. Phi nodes request a common register
for their incoming values. The first request wins a conflict. Only
preferences and cost estimates cross edges within the same loop.

Inside each block, unsupported operations and the 32-node limit split
the instruction stream into windows. Each window compares up to six
[R117 plans](#plan-instruction-forms-registers-and-loop-order-together).
A path plan scores one trip through the window, adding downstream
latency at boundary values and charging for missed phi preferences.
A value used on a side exit stays live. The scheduler keeps memory
order and never moves an instruction across a branch. The global
allocator still checks legal colors. It can override local preferences.

`path windows` counts eligible windows, `path plans` counts accepted
alternatives and `path edges` counts producers receiving a phi
preference. The last count includes preferences that do not survive
allocation. `--joint=local-paths` disables both cross-block signals.
`--joint=path-ranges` emits the same code as `--joint=paths` and adds
R117 block ranges. A selected block contains at least one accepted
window with a register preference. Coverage includes the whole block,
including instructions outside the window.

## Plan instruction forms, registers and loop order together

`build/llvm-object --joint=loops` enables R117 (#150) on x86-64.
The [native trials](../benchmarks/meaning/README.md#r117-whole-loop-plans)
found little overlap between the selected loops and executed SQLite code.

After the ordinary window scheduler and before interval construction,
the emitter examines natural loops whose header is also the only block
and latch. It accepts up to 32 instructions including phis and excluding
the conditional branch. Scalar integer operations, simple memory
accesses, address arithmetic, comparisons and casts need a timing model.
A call, volatile access or unsupported instruction excludes the loop.
The search uses loop structure as a proxy for frequency. It consumes
no application profile.

The planner compares the current order, a longest-path-first order and
an order that prefers freeing registers. Each runs with and without
extra operand ties. All six plans keep SSA dependencies, memory order
and a final latch compare in place. Generated Fiat tables supply legal
source ties, instruction costs and the work of a copy. A dying input
can donate its register to a destructive operation. For example, an
add can overwrite either input instead of using an indexed LEA.

Each trial assigns local register numbers, prefers matching a backedge
to its phi, and estimates completion over two trips with four-wide
dispatch. Plans rank by completion plus a peak spill penalty, then
estimated work and peak register demand. Equal scores keep the earlier
plan. The model omits live-ins from outside the block and some costs
of folding and spills. The global allocator checks local preferences
against interference, fixed registers, ABI constraints and existing
affinities. A different final assignment can change the emitted form.

`whole loops` counts trials of complete loop bodies, `loop plans`
counts accepted alternatives, `loop orders` counts reordered bodies,
and `loop homes` counts legal preferred registers selected. Use
`--joint=loop-ranges` on a single module for the same code with extra
stderr records. Each `BLOCK` record gives a symbol, half-open byte
offsets after branch relaxation, innermost loop block count and a
selection bit. Deferred edge stubs lie outside the block ranges.

## Compare dependency paths after allocation

On x86-64, `build/llvm-object --timed-values` enables R115 value
tracking and R116 path selection (#150). The default remains R114.
See the [native measurements](../benchmarks/meaning/README.md#r116-dependency-paths).

The emitter starts each new value at distance zero. A copy, extension
or address calculation adds its latency to the distance of its source.
Only paths from the same origin compete. An intervening opaque write
ends tracking. The estimate ignores scheduling and can overcount steps
that the adjacent instruction combiner removes.

When several registers hold the same expression, the emitter prefers
the earliest one and keeps the destination on ties. A later result can
lose to recomputing the address or reloading a private slot. If no
usable copy survives, the emitter searches up to 16 registers for
another view of the slot's origin. It tries a signed 32-bit displacement
or a register transformation from the generated composition table.
Reconstruction must beat the estimated reload latency and stay within
its micro-op budget. The generator takes both costs from Fiat offline.

The report counts changed register choices as `earlier names`, rejected
aliases as `late names` and reconstructed reloads as `rebuilt loads`.
The first two counters cover address and slot lookups.

## Reuse physical values within blocks

`build/llvm-object --block-values` enables R115 (#150) on x86-64.
The default keeps the adjacent folds from R114. [Native trials](../benchmarks/meaning/README.md#r115-block-value-numbering)
found that broader reuse helped SQLite and slowed LZ4 despite reducing
text size in both.

The emitter assigns a number to each register value after allocation.
A number combines a fresh origin, one of seven register views and a
wrapping displacement. Copies preserve the number. An extension can
reuse a view when the generated table proves that the value already
has the requested high bits. A base plus a constant offset can reuse a
register holding the same address, even if the two computations reached
it through different offsets. The lookup checks at most 16 registers.

The private spill cache holds 16 aligned eight-byte slots. A lookup
must match the full offset and find a register with the same number.
A collision evicts the old slot. An unaligned stack write or arbitrary
store clears every slot. Application loads still execute. The emitter
tracks typed writes through intervening copies, immediates, scalar
loads, simple ALU forms and constant shifts. A new label, function,
stack pointer change or unrecognized byte sequence ends the interval.
This can split one basic block into several intervals.

The report counts four actions. `value skips` omit redundant writes,
`value copies` replace extensions with copies, `value slots` forward
private reloads and `value addresses` reuse computed addresses.
`tools/llvm_post.py` regenerates the rules offline. No solver runs
while compiling an object.

## Fold physical register chains

R114 (#150) runs as the x86-64 ELF emitter writes instructions, after
register allocation and before branch shortening. `tools/llvm_post.py`
uses the meanings and costs in `lib/x64.fi`, `tools/fm/x64_memory.fi`
and `tools/fm/x64_scalar.fi`. The input alphabet covers a full copy
and the three sign and three zero extensions that Native emits.

For each ordered pair, substitute the first result into the second
meaning. The second instruction must overwrite the same physical
destination. Search the alphabet for a replacement with fewer µops
and no higher latency. Z3 must rule out a different result for every
source value. The generator rejects changes to other registers, flags
or memory. A missing proof leaves the original pair intact.

The generator also searches single-read memory forms for private
reloads followed by extensions. It checks their values against the
original full read on an arbitrary byte array. The compiler owns all
eight bytes of the slot. A narrower read here cannot cross a new page.
The rule never narrows application memory. Forwarding an existing slot
value through an independent register write or read requires the saved
register and stack pointer to remain intact.

The emitter keeps the last physical write and the last available slot
in fixed space. An unknown byte ends the match. Binding a label or
starting a function resets both facts. A replacement can supply the
next register operation. No pass walks the finished machine code.
The report counts `post pairs`, `post reloads` and `post copies`
(removed reverse copies). See the [native trials](../benchmarks/meaning/README.md#r114-physical-register-chains).

## Allocate across scalar calls

R113 (#150) divides direct x86-64 SysV calls with up to six integer
or pointer arguments into three positions in the live intervals.

1. Read the arguments. Reserve any earlier destination that could
   overwrite a later input. The allocator already excludes RDI and RSI.
2. Block every caller-saved register. A value live across the call
   still needs a preserved register or a spill.
3. Assign the result. It can reuse a caller-saved register here.

Indirect calls, intrinsics, by-value copies and floating arguments keep
their previous constraints. At entry to a nonvariadic scalar function,
protect unread arguments in ABI order even when allocation visits them
in a different order. Prefer the incoming register when it is legal.

The emitter reports `split calls` and `flag selects`. An adjacent
single-use integer comparison can supply flags directly to CMOV.
The arms must already be values or integer literals. A zero literal
needs MOV here because clearing a register with SUB changes the flags.
Other scalar selects can test the materialized predicate. Both paths
read only SSA values and their private homes. No application load moves.

Unprofiled x86-64 dispatch loops can also reuse the stack home of a
header phi for its single-use latch phi when the old value dies before
the copy. See the [native measurements](../benchmarks/meaning/README.md#r113-native-runtime).

## Select indexed address plans

R112 (#150) runs in the default whole-function `build/llvm-object`
backend. It handles a single variable index, a constant stride and an
optional constant field offset. The earlier direct indexed memory
forms still get first choice.

`tools/llvm_strides.py` searches bounded families of instructions already
encodable by the backend. On x86-64 it pairs a short immediate product
with a scaled LEA. On AArch64 it composes two shifted additions. On
RV64 it tries a shift, addition or subtraction and final base addition.
The generator reads their effects and costs from Fiat. It evaluates a
candidate at base zero and index one to propose the stride. It then
asks Z3 whether the result can differ from the LLVM Fiat multiply and
add for any 64-bit base and index. Only a proof admits the candidate.

The generator ranks plans by summed latency, then micro-ops. On x86-64
a tie is useful when the product immediate shrinks from 32 to 8 bits.
The other targets must beat the multiply and add even before charging
for materializing the stride. The resulting table occupies 3,078 bytes
for three targets and strides zero through 512. A zero entry selects
the existing path. The emitter reserves its ordinary GEP scratch and
reads both inputs before overwriting either one.

On AArch64 and RV64 the backend may keep just the variable component
in the GEP's allocated register or spill slot. Up to eight simple scalar
accesses in the same block can use that register and encode the field
offset separately. The generator checks load and store address slots
and costs at representative offsets for each width. The emitter checks
every displacement against the target encoding limits. A pointer
escape, incompatible width or unsupported use keeps the complete
address. No memory operation changes position.

Run `make llvmcheck` to check regeneration. The [R112 experiments](../benchmarks/meaning/README.md#r112-indexed-addresses)
cover all table positions and the first larger stride.

## Discover address graphs

R96 (#150) searches for the producer wiring that can disappear into
an x86-64 effective address. `--no-graphs` restores R95. The search
domain is one i64 value, one arbitrary i64 literal and up to three
binary operations. The destination is a base, scaled index and signed
displacement. Within those bounds, no chain, fork or join template
is supplied.

1. `tools/llvm_address_graphs.py` reads six total binary operations
   from `lib/llvm.fi`. It numbers the two inputs and enumerates pairs
   of distinct earlier wires for each successive operation. The first
   pair is ordered value then literal. An intermediate can feed several
   successors. Keep a graph only when every node reaches the result.
2. Evaluate the meanings on seven input pairs. Prune duplicate sample
   vectors within a graph. The origin and two unit probes infer a bias,
   index scale and literal coefficient. Require zero bias, a scale in
   1, 2, 4, 8 and a coefficient in the range −8 through 8. Probe pruning
   can miss solutions. Every accepted row also requires an unsatisfiable
   64-bit counterexample query with both inputs symbolic.
3. Check the scaled LEA cost against the scale-one form from
   `lib/x64.fi`. At emission, check the actual stride against the
   existing `byteShifts` and `fieldModes` tables. These require the
   indexed address proof and a conservative load/store cost bound.
   The price test is local. It cannot predict alignment, register
   pressure or the time of an entire function.
4. Bind rows backwards, largest first. Check wire identity and exact
   internal use counts. Require one to four same-block GEP consumers,
   each with a single index in the default 64-bit address space. Every
   combined scale must fit and every displacement must round trip
   through a signed 32-bit field. Reserve single-node matches for
   shared results. Commit all disappearing nodes together.
5. The allocator follows uses of the original leaf to the consuming
   addresses, including delayed memory operands. Pure producers may
   be nonadjacent. The pass never moves a memory operation. Existing
   memory selection determines whether to emit a LEA or consume its
   fields directly.

The generator proves the modular value equation. Differential tests
cover graph binding, allocation and encoding. The source operations
and target field family are explicit search bounds. This search
does not discover new address encodings or arbitrary multi-input
arithmetic. See [R96 measurements](../benchmarks/meaning/README.md#r96-discovered-address-graphs).

## Share parameterized results across consumers

R97 (#150) adds a bounded x86-64 search for two i64 results that
can share one register computation. Use `--no-observers` to disable
it. It runs before the private parameter and grammar cuts. The
generator has no program, profile or benchmark input.

`tools/llvm_observers.py` matches total binary operations from
`lib/llvm.fi` to register effects and costs in `lib/x64.fi`. A source
result combines two independent values. Either side can first combine
its value with a literal, in either order. At least one side must
supply a literal. The learned projection has the form

```
base = B(x, y)
out  = T(base, C(k, l))
```

The search tries both base orders, every matched operation for the
tail, and both orders for combining two parameters. With one literal
the field is that literal. Five evaluations filter the candidates.
A row requires an unsatisfiable counterexample query with both values
and all applicable parameters symbolic. Rank by summed register
latency and stable operation IDs. Reject a row if its dependency path
is longer than the original. The emitter evaluates the parameter
operation using the unsigned primitives checked by
`tools/llvm_parameters.py`. No runtime multiplication or addition
is emitted just to combine two compile-time literals.

In each block, retain the last eight eligible results. Match the
newest compatible pair first. Require identical ordered SSA inputs,
identical proved base operation and two distinct signed-32-bit
encodable fields. The two proofs may use independent literal bindings,
so a pair can involve four distinct constants. Count work over the
union of the old nodes. A producer used twice inside the pair saves
its cost once. A producer with an outside use stays live and saves
nothing. Require a strict reduction in work and instruction count.

Insert the common computation at the first result and the tails at
the original result positions. Both inputs already dominate that
first position. Preserve loads, stores and other effects. Reset the
window after each rewrite so an erased node cannot be matched again.
Downstream allocation and encoding remain responsible for registers,
spills and target immediates. The proofs cover the two modular value
equations. The cost check uses register forms as estimates and cannot
guarantee a speedup or smaller code.

The source and result grammars, window and field bounds are explicit.
The operations, operand orders, field functions and profitable sharing
decisions are discovered. See [R97 measurements](../benchmarks/meaning/README.md#r97-shared-parameter-graphs).

## Joint block oracle

R98 (#150) adds an offline x86-64 experiment. Nothing in the production
compiler links this search or calls a solver. Run from the repository
root on x86-64 Linux with LLVM 23, Clang, Z3 Python bindings and the
usual Fiat build dependencies.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config block-oracle-check
python3 benchmarks/meaning/replay_blocks.py --verify benchmarks/meaning/blocks-r98-*.csv
taskset -c 2 python3 benchmarks/meaning/blocks.py build/sqlite98 sqlite.bc
taskset -c 2 python3 benchmarks/meaning/blocks.py build/zstd98 zstd/*.bc
```

The first command builds the extractor and runs twelve generated
cases. The second replays the selected programs and proof searches
from the checked-in tables without application sources. The last
two require optimized bitcode. Set the CPU number to an available
physical core. Keep input file order stable. Each run writes the
sample, common LLVM module, objects, disassembly, llvm-mca reports,
timing samples and measured CSV in the selected directory.
Use `--retime` with that directory to rerun just the native benchmark.

### Block contract

`benchmarks/meaning/blocks.cpp` visits each block once. PHIs and
definitions outside the block supply live-ins. The entire non-PHI
body must fit, with two through nine instructions, at most four
incoming values and a single final observable result. A conditional
branch exposes its decision, a return exposes its value, and an
unconditional branch can expose a value passed on to another block.
The wrapper returns the result zero-extended to 64 bits. It does not
execute the successor or measure the original branch prediction.
The extractor rejects extra outgoing values. The Python reader also
rejects disconnected instructions.

Supported values are i8, i32 and i64 integers, terminal predicates
and default-address-space pointers. A block can contain one simple
integer read at a fixed byte offset within ±1024 of a pointer input.
Require those bytes readable. There are no stores, volatile or atomic
accesses, calls, variable shifts, division or exception edges. Normalize
constant GEP offsets using the module data layout. Strip arithmetic
flags and inbounds restrictions for the common wrapping test module.
The comparison is on this normalized contract. It cannot certify a
transformation of the original function, including LLVM poison behavior.

### Search and verification

`tools/llvm_block_oracle.py` matches six total LLVM binary meanings
against destructive x64 register effects and matches ten predicates
against comparison and SETcc meanings. Other candidates use explicit
encoding families, including LEA, extensions, constant shifts, literal
forms and fixed-width memory comparisons. Fiat checks the selected
instruction meanings and supplies their encodings. A supported family
does not imply coverage of every legal x86-64 instruction.

For each cover, schedule ready nodes and bind physical registers
together. Retain shared values through their last use. Try commuted
destructive operands where proved, narrow writes or low-bit results,
separate or folded addresses, scaled LEA, and register or memory
comparisons. For a repeated literal, try keeping the first repeated
field live or materializing it at each use. The allocator can reuse a
dying source, RAX or one representative free temporary among seven
caller-saved registers. R11 serves as literal scratch. No stack spills,
callee saves, general rematerialization or inter-block allocation.

Rank by critical path plus total work, then work, length and lexical
order. Each node starts at the latest input arrival and charges the
sum of its recipe's Fiat latencies. Work sums annotated micro-ops.
This model serializes instructions inside each recipe and ignores
port pressure and false physical dependencies. Retain at most 32
states per depth per cover and try the top eight completed plans.
The greedy control uses the same registers and local forms with
source order, one state and the original graph.

Execute the selected Fiat meanings symbolically. Compare RAX,
callee-saved registers, stack pointer, memory, read width and address,
path coverage and absence of modeled traps before the common return.
Flags and other caller-saved registers are dead. A QF_ABV query must
return UNSAT within 3,000,000 resource units. This proves the modeled
result of an accepted plan. It gives no lower bound on every possible
implementation. All reported plans are best found. Native tests check
the encoded bytes separately against both compilers and the greedy
control. See [R98 measurements](../benchmarks/meaning/README.md#r98-joint-block-oracle).

## Connected loop joins

R99 (#150) tests register assignments in the original x86-64 function.
Pass `--cfg-regions` to `build/llvm-object` before the covers file.
The default allocator skips this pass. AArch64 and RV64 serve as controls.

After global coloring, index register-to-register phi transfers by
both endpoints. For each join inside a natural loop, start with at least
two resident phi results. Add their definitions in immediate predecessors,
giving loop members priority over preheader inputs. A header can have
several latches. A join inside the loop can also feed a header. Include
transfers to other joins when scoring an assignment.

Search at most eight live ranges, 512 live points summed across ranges,
64 incident transfer endpoints and 512 search steps per join. Each step
tries one register for one range, original first. Try the registers
already in the group and those of immediate transfer neighbors. Keep
other ranges, spills, call barriers and pinned registers fixed. Test
interference over every live segment, including uses beyond the join.
A selected range changes home everywhere it occurs. The emitter still
resolves parallel copies. No instruction moves across a branch.

For unequal registers charge `edgeMoveWork * (1 + edge weight)`.
`tools/llvm_flexible.py` finds register transfers from x64 meanings and
takes their cost from the ISA. The weight comes from the existing branch
frequency estimate or the source loop depth. Accept a strict decrease
only if neither total unequal pairs nor weighted backedge work increases.
The search uses no training data or application profiles.

This tests one part of regional synthesis. It leaves instruction forms
and spill decisions alone. It estimates independent transfers before
local recoloring, so exchanges, copy cycles and downstream register
choices can change actual cost. The compiler checks live-range conflicts
on commit. Differential execution tests the result, with no whole-region
SMT equivalence claim. See the [native measurements](../benchmarks/meaning/README.md#r99-connected-loop-joins).

## Carry a loop result

R100 (#150) adds `build/llvm-object --carry` for x86-64. It changes
the values carried between iterations before allocation. R99 changed
only their register assignments. The two experiments run separately.

Suppose a loop computes `x * b`, updates `x` by adding `a` and has
no other use for `x`. Here `a` and `b` are invariant. The generated
table lets the emitter initialize `z = x0 * b`, compute `a * b` once
and replace the multiply and update with `z += a * b`. Another row
carries the difference of two changing values. The second value can
still feed other uses, including a branch or an exit.

`tools/llvm_carry.py` gets total binary operations from LLVM meanings
and prices equivalent register operations from x64 meanings and
`@cost`. It enumerates two updates and an observer, allowing the second
input to stay fixed. A candidate combines the invariant inputs at most
once in the preheader and applies one binary operation on the latch.
Five concrete probes discard mismatches. Z3 must refute the following
64-bit formula for each surviving rule.

```text
z = observe(x, y)
and update(z, prepare(a, b)) != observe(first(x, a), second(y, b))
```

For an invariant second input, use `b` on both sides in place of
`y` and its update. Initialization uses the observer itself, so the
relation holds on entry by construction. The step proof covers
arbitrary iteration counts. It also covers uses of the unchanged
second recurrence. The cost filter requires less steady-state work
and no longer first recurrence latency. Setup, register pressure and
actual trip counts can still erase the saving.

The matcher requires a preheader, a single latch and an innermost loop.
It rewrites at most one observer per loop. An escaping first update
or a separate use of the first state blocks replacement. The emitter
drops the second recurrence only when it has no remaining consumers.
It preserves the CFG and memory operations. This proves the arithmetic
transition within a bounded grammar. It does not verify the compiler
or synthesize arbitrary control flow. [Measurements](../benchmarks/meaning/README.md#r100-inductive-loop-transitions)
explain why the default skips it.

## Generate a register-only leaf backend

The fourth-target experiment uses eBPF. Build and run from the root
with the same LLVM tools and Python dependencies as `llvmcheck`.

```sh
make llvm-leaf-check
clang -target bpfel -O2 -emit-llvm -c mix.c -o mix.bc
build/llvm-leaf mix.bc > mix.bin
```

The Makefile supplies the target library, the return instruction
and the register order. In this ABI r0 holds the result and r1
through r5 hold arguments. All six are volatile. The ten register
meanings added to `lib/ebpf.fi` count one eight-byte slot each.
That unit says nothing about a host JIT's latency.

`tools/llvm_leaf.py` enumerates register forms, checks their effects
and matches the result to LLVM meanings on defined inputs. For each
selected operation it checks every ordered register pair, including
aliases, and probes Fiat for the exact bytes. It chooses the cheapest
matching form and proves when swapping the inputs preserves the result.
The generated table includes the transfer used to preserve live inputs.
The C++ compiler consumes bitcode with LLVM's reader and verifier.
It uses remaining use counts to reuse dead inputs. Emission needs
neither an assembler nor a solver.

The original R100 experiment accepted one single-block i64 function
with register operands. R101 extends that subset below. The
output is a raw instruction stream for the project VM. It has no ELF
wrapper, kernel verifier contract or loader. The selector assumes a
destructive two-register ISA with fixed-size instructions. The ABI,
operand model, register allocator and exit convention are supplied.
See [the eBPF results](../benchmarks/meaning/README.md#r100-fourth-target).

## Generated memory and branch forms

R101 (#150) builds two binaries from `tools/llvm_leaf.cpp`. The
Makefile supplies the library, ordered register pool, first argument
index and return statement. R101 and R102 also supplied the RV64 zero register.
The generator reads the instruction size from the encoded return.
The eBPF pool is r0 through r5 with arguments starting at r1. RV64
uses x10 through x15 and starts arguments at x10, also the result.

Run from the root with LLVM tools on PATH, Python Z3 and a RISC-V
Linux user emulator on non-RISC-V hosts.

```sh
make llvm-leaf-check
clang -target bpfel -O2 -emit-llvm -c benchmarks/meaning/leaf.c -o build/filter.bc
build/llvm-leaf build/filter.bc > build/filter.bin
clang -target riscv64-linux-gnu -march=rv64im -mabi=lp64 -O2 -emit-llvm \
  -c benchmarks/meaning/leaf.c -o build/update.bc
build/llvm-leaf-rv64 build/update.bc > build/update.bin
```

The R101 generator tried two-register operations and tied the destination
to the first input of three-register forms. A zero literal can expose
a copy. Z3 checks register effects against LLVM on defined inputs.
For direct arithmetic immediates the generator lifts the literal to
a symbolic input, proves the binary expression and checks every bound
tree against that substitution. Only total operations compete for
this shortcut. It compares the form's cost with materializing the
literal and executing a register operation. Costs on eBPF count VM
slots. RV64 uses its existing annotations.

Loads and stores must match the exact bound eight-byte memory operation.
For a conditional jump, the generator compares its taken condition with
LLVM integer predicates in both operand orders. It checks every register
pair and requires the same guard and a single PC write for every target.
Fiat encodes each accepted binding offline. A branch skips the false
arm and lands at the start of the true arm. The compiler copies live
homes at the split, then allocates each arm independently. A terminal
phi becomes the corresponding return value on each incoming edge.

The input contract is one plain-ABI i64 function. Arguments are i64
or ordinary address-space-zero pointers. Callers supply valid aligned
memory. Supported memory operations are simple aligned i64 accesses
through those pointers. The compiler preserves source order. It accepts
straight-line code or one conditional split with returns, optionally
through a shared final phi. Literals range from −16 through 31 and
branch targets from 2 through 16 instruction slots ahead of the branch.
These are table bounds. The compiler rejects unsupported bodies,
excess register pressure, atomic or volatile accesses and out-of-table
operands before emitting bytes. There are no calls, spills, loop
backedges or arbitrary joins. The raw output needs a caller or VM.
No kernel validation or ELF packaging is included.

Use `--bench` before the bitcode path to time 100,000 iterations of
lowering and byte comparison on already verified IR. See
[the measurements](../benchmarks/meaning/README.md#r101-one-generator-for-ebpf-and-rv64).

## Discover register constraints and encoding fields

R102 (#150) replaces the R101 byte arrays with generated functions
and a small register assignment table. It keeps the same leaf ABI,
control-flow limits and literal bounds. The generator takes no program
profile or benchmark input.

For a candidate register operation, bind distinct registers and ask
whether the result can be expressed using only the two independent
inputs. A read of the old destination introduces a third symbol.
Retry with the first input in the destination. The generator checks
the resulting expression against the LLVM meaning on defined inputs
and tests commutativity separately. A direct immediate uses the source
register from the bound expression. Every admitted alias combination
must pass the effect check. Forms with additional state changes or
unaccounted inputs fail.

The generator tries both input homes and a fresh home for each of
four input liveness masks. A live register cannot hold the output.
A destructive operation may need a copy into a free register, or a
proved operand exchange may avoid it. The generator prices the
operation and any copy from the library, then prefers a dying input
on ties. At emission the compiler computes the liveness mask and
indexes the plan. If the plan needs a fresh register and none is
free, the compiler refuses the function.

For each form, Fiat assembles the full supported operand grid offline.
Vary one operand at a time, collect changed bits and group the bits
by common shift. A field can use several slices. The fit tries zero
bias and minus one, so a jump distance can count from the current or
next instruction. Each output bit belongs to at most one operand.
Replay the combined expression over every tuple. An incomplete grid,
overlap, unsupported field or byte mismatch stops generation.

The generated functions take physical register numbers from the
supplied pool. Constant bits may reflect that particular pool. The
checks cover the enumerated domains only. Changing the ABI or
extending a range requires regenerating the tables. R102 still takes register order,
the zero register, return convention and candidate operand shapes
as inputs. No spill insertion or new CFG shapes are included.
See [the R102 tests and timings](../benchmarks/meaning/README.md#r102-register-constraints-and-encoding-fields).

## Derive leaf immediate ranges

R103 (#150) removes the shared −16 through 31 cutoff. The eBPF
emitter accepts signed 32-bit literals and RV64 accepts signed
12-bit literals. Each direct arithmetic form must support the same
range as its target's literal form.

The generator renders punctuation and captures from the rule model.
It assigns register roles in capture order and tries both zero and
a variable for an untyped capture. If the library declares a zero
register, it can replace the second register. This matters on RV64.
The variable-length `li` rule has no fixed cost. The generator finds
`addi` with a zero source and checks the identity in Z3.

For the selected forms the generator follows an unchanged argument
through a two-line wrapper to an encoding helper. It reads the signed
`fits` guard and checks that the argument occupies the last bytes
or the high field of a packed word. The meaning must use the argument
directly or sign-extend it from the same width. At every register
binding, Fiat supplies bytes for zero, individual bits, signed edges
and combinations of bits. The inferred mask and shift must agree
with the declared field. A mismatch stops generation.

This check recognizes a restricted source layout. It does not prove
arbitrary assembler implementations or enumerate all 2³² constants.
Split immediate fields, alternative widths per operation and multiword
materialization need separate checks. Branch reach, ABI inputs and
the leaf control-flow limits stay unchanged. See the
[R103 measurements](../benchmarks/meaning/README.md#r103-leaf-immediate-ranges).

## Construct wide constants

R104 (#150) extends the generated leaf compilers to any i64 literal.
A direct immediate still has to pass the R103 guard. A larger value
needs a free register. The compiler constructs it there and uses the
register form. Branch layout counts each emitted slot, including the
second slot of a wide load.

The generator searches a bounded grammar. It tries fixed operands
from 1 through the signed field width on in-place operations. If
input one yields a power of two, its bit position suggests a shift
width. Z3 checks the operation on arbitrary register contents and
the generator checks the winning form in each register.

For a width b, take d as the sign-extended low b bits of x. Try
arithmetic right shift by b after XOR, subtraction or addition of d.
Pair each proposed remainder q with the available direct forms.
Require the following for every 64-bit input.

- Combining the shifted q with d reconstructs x.
- Combining with zero leaves the register unchanged.
- After at most `ceil((64 - literal_width) / b)` steps, the remainder
  fits the signed literal field.

Only an unsatisfiable counterexample query passes. Rank candidates
by worst-case cost and micro-ops with a deterministic tie break.
The generated routine saves digits in a fixed array and emits them
in reverse order, skipping zero combines. These grammar choices are
shared across targets. The search cannot discover an arbitrary
inverse or guarantee the shortest sequence.

A second recognizer accepts a literal assignment whose raw encoding
ends each of two slots with one half of the input. The generator
checks the source slices and compares bytes against Fiat for each
register, individual bits and sign boundaries. This is a structural
encoding check. The SMT proofs cover the arithmetic recurrence.
The compiler uses the two-slot form when its cost fits the selected
sequence's budget.

See [R104 measurements](../benchmarks/meaning/README.md#r104-wide-constants)
for the selected forms and the LLVM comparison.

## Use wider seeds and variable shifts

R105 (#150) lets the leaf generator stop a constant expansion early.
It looks for an assignment that masks out the low digit and sign
extends the remaining bits from the instruction width. It checks
the alignment guard, helper call and packed field against the meaning.
The producer must cost at most as much as the original literal.
The generated code passes the aligned bits as an unsigned operand.

For each input, peel a signed digit as in R104. Call the value
before the right shift the residual. Z3 checks that combining this
residual with the digit recovers the input. If the input fits the
larger seed, the generator proves that the producer returns exactly
the residual. The emitter can then finish with that producer and an
optional combine.

Otherwise the residual must be nonzero with at least one digit of
low zeros. The emitter counts those zeros and shifts by that amount.
Every discarded bit is zero, so the reverse left shift restores the
residual. The generator checks every usable shift in every register
and replays the inferred fields against Fiat. For each buffer position
Z3 checks that even the minimum shift reduces the signed width enough
to fit the next position. Extra arithmetic right shifts preserve that
bound. A zero residual would give a shift of 64, which the proof
excludes on this path.

On RV64 the search selects `lui`, `slli` and `xori`. The 32-bit seed
and three saved digits bound the sequence at eight instructions
plus return. eBPF keeps its two-slot load. The grammar assumes a
contiguous upper field and uses a greedy shift choice. It does not
guarantee a shortest sequence. See the
[R105 corpus and timings](../benchmarks/meaning/README.md#r105-variable-shifts-and-wider-seeds).

## Infer inverse circuits from forward meanings

R106 (#150) replaces the list of inverse operators in R104.
The offline generator builds productions of the form
`target = direct(prefix(parent), immediate)`. The prefix contains
one or two fixed in-place operations. Their parameters range from
0 through 63. The direct forms come from the existing meaning and
cost checks. No benchmark or LLVM-generated machine code enters
this search.

The immediate has the signed width w established by the encoder.
The parent gets the remaining 64 − w signed bits. The generator
asks Z3 whether the prefix ignores the discarded input bits and
whether two distinct legal parents can collide. It also checks
that a direct operation with immediate zero preserves its input.
This permits the emitter to omit that operation.

For each surviving pair, solve for both inputs at output zero and
each of the 64 single-bit outputs. For each input, the model at zero
gives a constant. XORing each other model with that constant gives
the output mask controlled by one bit. These masks describe a
candidate bit-affine circuit. If the parent circuit fails, retry it
after applying an available binary register operation to the target
and the inferred immediate, trying both argument orders. This lets
the circuit handle some carries.

A candidate must reproduce every output and obey both input bounds.
The generator checks the negation with Z3. Only UNSAT passes.
It also proves a decreasing sequence of signed widths leading to a
legal seed within the fixed buffer. A separate search tries to replace
the inferred circuits with a field extraction and a cheaper register
expression. These replacements require equivalence proofs. R105's
variable-shift path still requires its own seed and progress checks.

Search visits at most 4,096 prefixes. The ranking uses worst-case
target cost and micro-ops, then the length of the generated host
expressions. A cheaper prefix can replace an earlier one with the
same simplified effect. The search still assumes one register, a
signed partition, a bounded prefix and a final immediate. Circuits
outside the available expression family can go undiscovered.

See [R106 results](../benchmarks/meaning/README.md#r106-inverse-discovery).

## Discover operand partitions and prefix depth

R107 (#150) asks which bits of a parent value reach the result of
an instruction sequence. The generator gives each input bit a
distinct symbol, simplifies the bound expression and collects the
symbols that remain. The resulting mask is a hypothesis. Z3 must
prove both that clearing bits outside it leaves the result unchanged
and that two different assignments inside it cannot collide.

If the prefix preserves p independent bits, the recursive production
needs another 64 − p bits to cover all outputs. The generator checks
that this many bits fit the direct instruction's guard. It tries
filling unused parent positions with zero or the highest live bit.
A narrow immediate can also use either fill. At the full signed
encoding width, only sign extension is legal. R106's inverse check
still has to recover both operands for every target value.

The generator now proves a sequence of ranges for the parent. At
each reduction it tries signed and unsigned bounds, searching for
the smallest width that Z3 can establish. Each step must decrease
the width. The final range must fit the literal instruction. A
zero-filled value may need one more bit to fit that signed field.
The number of reductions sets the buffer size and worst-case cost.

A priority queue merges prefix extensions with candidate partitions.
It keeps one pending sibling per expanded prefix. The cost bound uses
the cheapest ending and the minimum number of digits needed to cover
the bits beyond the seed. Equal-cost choices prefer wider digits and
then shorter host expressions. The 4,096-prefix budget limits work
independently of sequence length. The emitter only sees the winner.

The search still assumes one register and a final immediate operation.
It can miss equivalent masks that simplification leaves hidden, useful
representations outside the two fill choices and sequences that need
a nondecreasing intermediate range. See the
[R107 tests and measurements](../benchmarks/meaning/README.md#r107-operand-partitions-and-prefix-depth).

## Select shared register graphs

The leaf generator searches for cheaper implementations of three adjacent
operations with a shared value (#150).

```
p = f(x, y)
q = g(p, z)
r = h(p, q)
```

Either operand order is legal for the last two nodes. The search treats
each order separately. The third input can reuse x or y. The value p may
have later users, while q must have just one use. For example, when
p = x + y, q = p XOR z and r = q XOR p, the emitter can reuse z for r
and keep p for a later addition.

`tools/llvm_leaf_graph.py` takes the verified register forms and their
costs from the leaf generator. It requires total operations, then explores
zero to two steps including copies, with up to two scratch registers.
A tied destination overwrites its first input. Each state records the
symbolic value in every register. Five concrete probes group possible
matches. Merging two different expressions requires Z3 to prove that
they cannot differ on any input.

A plan must leave each live input in place and give each live result a
distinct register. Its summed cost must beat the three source forms even
before charging the source for copies. The search breaks ties by length,
scratch count, output placement and instruction order. R108 omitted
the final ABI return move.

At emission, LLVM opcode numbers index the forms for the linked LLVM
version. Operand order, aliases and remaining uses select a plan. The
emitter checks input homes and scratch availability before committing.
A miss leaves the ordinary single-operation path available. No solver
runs during lowering. See the [R108 measurements](../benchmarks/meaning/README.md#r108-shared-register-graphs).

## Enumerate connected register graphs

R109 extends the shared graph search above (#150). The generator fixes
the first node p to consume distinct inputs x and y. It draws two
different operands for q from x, y, z and p, then two for r from those
values and q. Every retained graph connects both earlier nodes to r,
directly or through q. This gives 60 ordered wirings including chains,
two independent producers and shared results. The topology bounds come
from the search. Equivalence and price come from the verified forms.

The emitter encodes the four operand positions as an integer and looks
up the generated shape index. It counts actual uses along the edges
before testing which inputs and intermediate values must survive. As
before, q must have a single use. The consumer r may follow q directly
or after one binary instruction. In the latter case, the emitter computes
r early and marks it to skip later. The intervening operation still
runs with its operands live. If r needs its result, the required input
has no register yet and the match fails.

For a direct return with no other live graph values, the generator also
prices the default plan plus the final copy. It records any cheaper
alternative for each possible return home. The emitter can bind the
first scratch to register zero in the ABI table when free, or use an
input already there. It checks scratch capacity before switching plans.
See the [R109 comparison](../benchmarks/meaning/README.md#r109-connected-register-graphs).

## Index sparse graphs and compose chains

For each opcode triple the generator writes a 64-bit mask of occupied
shapes and a starting offset. A clear bit rejects a match. Counting set
bits below the selected bit gives the offset within the packed rows.
Generation checks every lookup against the full table before emitting
the index. This reduces executable size. The offline search still
enumerates every three-operation case.

For longer chains, the generator gives each distinct two-input value
reachable in at most two target instructions a state number. A transition
combines that value with either original input in either operand order.
It uses the same symbolic equality checks as the three-node search.
Only results with a known state get a transition. Every admitted step
therefore preserves the meaning of the prefix. The state count stays
fixed as the chain grows.

The emitter scans up to 32 adjacent operations. Each intermediate must
have a single use in the next instruction. After at least four operations
the terminal state and remaining input uses select a plan. Its cost must
beat four times the cheapest source operation. As with ordinary graph
plans, the emitter checks registers before writing any bytes. A missing
transition ends the scan. A short prefix or unavailable plan leaves
the ordinary graph and scalar selectors available. Chain plans can still
need a final return move.

The [R110 measurements](../benchmarks/meaning/README.md#r110-sparse-graphs-and-chains)
include a separate scanner for optimized application bitcode. It measures
potential local matches even in functions outside the leaf ABI.

## Fuse constant parameters and field addresses

The generator tries to express `g(f(x,k),j)` as one direct instruction
`h(x,t(k,j))`. It builds t from the target's verified total binary
operations, both operand orders, projections and a zero operand. It
first proves that the unsigned C++ operator used to evaluate each
candidate matches the source expression. Three probes filter the
candidates. Z3 must then rule out a counterexample for all 64-bit x,
k and j. The output must cost less than the two source forms.
The same search can remap one operation that lacks a direct immediate
form, saving the literal materialization.

The emitter looks up a transform for consecutive instructions with one
use of the intermediate. It computes the parameter with unsigned wrap,
checks the signed field range, and uses the ordinary destination planner.
A miss leaves the individual operations available.

A separate path handles a single-use constant `getelementptr` and a
simple aligned i64 load or store in the same block. LLVM DataLayout
accounts for field padding, element sizes and negative indices.
The leaf ABI requires little-endian memory, address space zero and
64-bit pointers and indices. The generator checks unbound load and
store meanings, recognizes signed displacement helpers and derives
encoding slices from the register and offset grid. This includes split
store fields. The base stays live until the memory instruction. No
memory access moves. Dynamic, shared or out-of-range addresses fall
outside the supported leaf subset.

See the [application and synthetic checks](../benchmarks/meaning/README.md#r111-constant-parameters-and-field-addresses)
for coverage and the four-input lower bound.

## Regenerate and test

LLVM 23.1.8 supplies Instruction.def, LLVMBitCodes.h, InstrTypes.h and
LangRef.md under `third_party/isa-specs/llvm`. The two internal UserOp slots
have no wire form. CondBr and UncondBr share the LangRef br instruction.
The generator reads names, record codes, subopcodes, predicates and source
locations from the pinned files. Fiat supplies the operand templates and
value equations. Each `@cost 1` counts one virtual instruction record.
Hardware latency and size depend on the selected machine instructions.

```sh
python3 tools/extract_isa_spec.py llvm
python3 tools/gen_isa_rules.py llvm
python3 tools/llvm_covers.py > tools/llvm_covers.json
make llvmcheck
```

The offline solver compares LLVM meanings with portable register graphs
under the defined-input guards. It admits a mapping only when Z3 finds
the inequality unsatisfiable. The check needs the synthesis toolchain,
LLVM tools, Clang, LLD and QEMU user emulation on Linux x86-64. It tests
emission of each record head, verifies typed modules, compares compiled
functions with the meaning interpreter and executes the mix example on
all three targets. Metal AIR keeps its separate LLVM 13 catalog.
