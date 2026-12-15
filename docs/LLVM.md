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
