# Selecting short runs of i64 operations by meaning (#150)

This experiment asks how much of a compiler block we can select after paying
for synthesis once. It targets numbered Clang IR and leaves other work to LLVM.
No part of the assembler build depends on it.

## Reproduce

Run from the repository root on Linux with Python 3.10+, C++20, Z3 on PATH,
Unicorn 2.1.4 and QEMU user mode. Regenerate the tables locally after changing
the libraries, assembler or solver. The tables contain executable bytes.
Use only trusted inputs.

```sh
make build/fiat build/fiatm
c++ -O3 -std=c++20 -Wall -Wextra spikes/select/select.cpp -o build/select
for a in rv64 a64 x64; do
    python3 spikes/select/basis.py "$a" > "build/$a.basis"
    python3 spikes/select/check.py "$a" "build/$a.basis"
done
echo 'and:9218868437227405312 / shl:9 ,shl:9' | build/select build/rv64.basis
```

A row is a block. A comma joins an adjacent operation to its sole producer.
A slash marks an opaque instruction. Each output token gives the source count,
instruction count and hex bytes, separated by colons. A slash in the output
keeps the original instruction. Find the statements for a sequence in the
basis file. For example the RV64 mask above produced `slli 1`, `srli 53`,
`slli 52` on x10. It keeps bits 52 through 62.

## Where the decompositions come from

1. Give `fiatm synth --max 1` six source operations, shift counts 1 through 63
   and bitwise literals -3 through 3. The accumulator is x10, x0 or rax.
   Only x64 allows flag clobbers. Each successful query goes through the
   existing SMT check and the assembler. Read the bytes from `fiat --probe`.
   No opcode names or encodings enter the search.
2. Compose the resulting functions breadth first through depth three. Keep the
   first shortest path per function. In this grammar each result bit is a
   constant, an input bit or its inverse. Eight input words give those 130
   possibilities distinct columns. Comparing all eight words is exact. Adding
   arithmetic or variable shifts would invalidate that argument.
3. Learn which generators W restore the input when applied twice. On a miss
   for F, look up W(F(W(x))). If the index holds G for that key, W G W
   implements F in up to five instructions. This tests a general decomposition
   shape. The search finds its operands and inner program. We supply the
   grammar, exact representation and shape. The experiment does not infer
   these from scratch.
4. Work backwards through each eligible block. Minimize uncovered operations
   first and then instruction count, considering windows of up to eight
   adjacent operations. Keep the result of a shared producer. The adapter
   emits fixed-register inline assembly with tied inputs and outputs.
   LLVM handles transfers, other instructions, register allocation and layout.

The proof applies to the individual accumulator meanings under their frames.
The adapter and final binaries have execution tests only. The spike assumes
the library's extensions are available, including RV64 Zba and Zbs for some
direct forms. There is no CPU feature negotiation. It cannot replace a general
selector or estimate the moves LLVM inserts around fixed registers.

## Real blocks

Use the source roots of xxHash 0.8.3, LZ4 1.10.0, Zstandard 1.5.7 (Debian
+dfsg) and SQLite autoconf 3460100. Set XX, LZ, ZS and SQL to those directories.
The commands assume Clang/LLVM 19 with Linux target headers, LLD and
`qemu-riscv64`, `qemu-aarch64` and `qemu-x86_64` on PATH.

```sh
set -e
for pair in rv64:riscv64 a64:aarch64 x64:x86_64; do
    a=${pair%:*}
    t=${pair#*:}
    d=build/blocks-$a-ir
    mkdir -p "$d"
    for f in "$XX/xxhash.c" "$LZ/lib/lz4.c" "$ZS/lib/common/entropy_common.c" "$SQL/sqlite3.c"; do
        clang --target="$t-linux-gnu" -O2 -fno-vectorize -fno-slp-vectorize \
            -S -emit-llvm "$f" -o "$d/$(basename "$f").ll"
    done
    cp "build/$a.basis" "build/$a.all"
    python3 spikes/select/direct.py "$a" "$d"/*.ll >> "build/$a.all"
    for mode in basis all; do
        out=build/$a-$mode
        python3 spikes/select/check.py "$a" "build/$a.$mode" "$d"/*.ll
        python3 spikes/select/blocks.py "$a" "build/$a.$mode" "$out" "$d"/*.ll
    done
    for f in "build/$a-basis"/*.ll; do
        clang --target="$t-linux-gnu" -O2 -c "$f" -o "$f.o"
    done
    sh spikes/select/xxhash.sh "$t" "$d/xxhash.c.ll" "build/$a-basis/xxhash.c.ll"
done
```

With Clang 19.1.7, GCC 14.2 and Z3 5.5.0 on a shared Xeon 8573C, the
fixed basis gave the following results. An eligible block contains at least
one supported operation with a literal right operand. The time is the mean
of about a million warm C++ selections over those blocks. It includes
scanning barriers and choosing paths. It excludes table construction, parsing,
byte serialization, Python, LLVM and execution. Timings vary with host load.

| Target | All blocks | Eligible | Changed | Selected ops / eligible | ns per eligible block |
|---|---:|---:|---:|---:|---:|
| RV64 | 47235 | 1047 | 1011 | 2108 / 2273 | 273 |
| A64 | 47804 | 1064 | 1028 | 1585 / 1702 | 216 |
| x64 | 48709 | 1338 | 1297 | 1891 / 2007 | 202 |

The fixed basis gave x64 five four-instruction windows and five five-instruction
windows. To check whether they helped, `direct.py` gave one-instruction
synthesis every observed literal. We added those results only as final
choices, keeping the composition vocabulary fixed. All ten longer windows
then had cheaper implementations.

| Target | Direct ops | With composition | Two-insn windows | Three-insn windows | ns per eligible block |
|---|---:|---:|---:|---:|---:|
| RV64 | 1902 | 2125 | 111 | 112 | 320 |
| A64 | 1404 | 1585 | 44 | 137 | 120 |
| x64 | 1855 | 1932 | 26 | 51 | 104 |

Composition covered 481 more operations than direct selection. It saved
no instructions on windows where every operation already had a direct form.
This baseline measures the current synthesizer's reach. Native compilers
can also fold constants and combine instructions. A useful next test would
compare final machine code after allocation.

`check.py` compares repeated selections and checks the emitted bytes on
84 inputs per distinct window and encoding using QEMU for RV64 and Unicorn
for A64 and x64. It also exercises depth four and five on synthetic literals.
`xxhash.sh` compares original and rewritten XXH64 functions under QEMU for
513 lengths at eight offsets per target.
