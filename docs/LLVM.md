# LLVM bitcode

Fiat reads and writes raw LLVM bitcode. The [ISA catalog](isa/llvm.json)
counts serialized instructions. A wire rule encodes one record. A typed rule
also has an executable `means` clause. The native importer accepts a subset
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
runtime or validate arbitrary modules. The native importer below rejects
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
