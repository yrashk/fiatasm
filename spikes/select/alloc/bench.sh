#!/bin/sh
# Run from the repository root. Set XX, ZS, LZ and SQL as in ../README.md.
set -eu
D=spikes/select/alloc
S=build/alloc
mkdir -p "$S"
make build/fiat build/fiatm
c++ -O3 -Wall -Wextra -std=c++20 "$D/cover.cpp" -o build/cover
for pair in rv64:riscv64 a64:aarch64 x64:x86_64; do
    a=${pair%:*}
    t=${pair#*:}
    d=$S/$a
    mkdir -p "$d/train" "$d/orig"
    ir() {
        clang --target="$t-linux-gnu" -O2 -S -emit-llvm -fno-vectorize -fno-slp-vectorize "$1" -o "$2"
    }
    for f in "$SQL/sqlite3.c" "$LZ/lib/lz4.c"; do
        ir "$f" "$d/train/$(basename "$f").ll"
    done
    python3 "$D/mine.py" "$a" "$d/train/"*.ll > "$S/$a.db"
    python3 "$D/check.py" "$a" "$S/$a.db"
    for f in "$XX/xxhash.c" "$ZS/lib/common/entropy_common.c" examples/bf/bf2ssa.c seed/fiat0.c; do
        ir "$f" "$d/input.ll"
        # Change features after frontend optimization, equally in all four arms.
        sed 's/,-zba,/,+zba,/g;s/,-zbb,/,+zbb,/g;s/,-zbs,/,+zbs,/g;s/"target-features"="+cmov/"target-features"="+bmi,+cmov/g' \
            "$d/input.ll" > "$d/orig/$(basename "$f").ll"
    done
    python3 "$D/apply.py" "$a" "$S/$a.db" "$d" "$d/orig/"*.ll
    for mode in orig fixed free fused; do
        for f in "$d/$mode/"*.ll; do
            clang --target="$t-linux-gnu" -O2 -c "$f" -o "$f.o"
        done
    done
    for mode in fixed free; do
        sh spikes/select/xxhash.sh "$t" "$d/orig/xxhash.c.ll" "$d/$mode/xxhash.c.ll"
    done
done
python3 "$D/measure.py" "$S" > "$S/stats.csv"
