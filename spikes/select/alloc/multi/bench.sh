#!/bin/bash
# Run from the checkout root. See README for source directories and tool versions.
set -euo pipefail
D=spikes/select/alloc
T=$D/multi
R=build/r7
mkdir -p "$R"
export PYTHONPATH="$D${PYTHONPATH:+:$PYTHONPATH}"
make build/fiat build/fiatm
c++ -std=c++20 -Wall -Wextra -O3 "$D/cover.cpp" -o build/cover
python3 "$D/test.py"
python3 "$T/test_multi.py"
for p in rv64:riscv64 a64:aarch64 x64:x86_64; do
    a=${p%:*}
    t=${p#*:}
    d=$R/$a
    mkdir -p "$d"/{train,orig}
    ir() {
        clang --target="$t-linux-gnu" -O2 -w -fno-vectorize -fno-slp-vectorize \
            -S -emit-llvm "$1" -o "$2"
    }
    for f in "$SQL/sqlite3.c" "$ZS"/lib/compress/{huf_compress,zstd_double_fast}.c; do
        ir "$f" "$d/train/$(basename "$f").ll"
    done
    python3 "$D/mine.py" "$a" "$d/train/"*.ll > "$R/$a.db"
    python3 "$T/discover.py" "$R/$a.db" "$d/train/"*.ll > "$R/$a.json"
    python3 "$T/verify.py" "$a" "$R/$a.db" "$R/$a.json"
    for f in "$XX/xxhash.c" "$ZS/lib/common/entropy_common.c" examples/bf/bf2ssa.c seed/fiat0.c \
        "$LZ"/lib/{lz4,lz4hc}.c "$ZL"/{adler32,crc32,compress,deflate,infback,inffast,inflate,inftrees,trees,uncompr,zutil}.c \
        "$LUA"/src/{lvm,lcode,ltable,lparser}.c "$BZ"/{blocksort,compress,decompress,huffman}.c \
        "$ZS"/lib/decompress/{zstd_decompress_block,huf_decompress}.c; do
        ir "$f" "$d/input.ll"
        name=$(basename "$f")
        if [[ $f == "$BZ/"* ]]; then name=bz-$name; fi
        sed 's/,-zba,/,+zba,/g;s/,-zbb,/,+zbb,/g;s/,-zbs,/,+zbs,/g;s/"target-features"="+cmov/"target-features"="+bmi,+cmov/g' \
            "$d/input.ll" > "$d/orig/$name.ll"
    done
    python3 "$T/lower.py" "$a" "$R/$a.db" "$R/$a.json" "$d" "$d/orig/"*.ll | tee "$R/$a.res"
    clang --target="$t-linux-gnu" -O2 -I"$XX" -I"$ZL" -I"$LZ/lib" -c "$T/runtime.c" -o "$d/runtime.o"
    cc="$t-linux-gnu-gcc"
    if [[ $a == x64 ]]; then cc=gcc; fi
    for m in orig neutral priced; do
        dir=$d/$m
        for f in "$dir/"*.ll; do
            clang --target="$t-linux-gnu" -O2 -c "$f" -o "$f.o"
        done
        "$cc" -static "$d/runtime.o" "$dir"/{xxhash,lz4,adler32,crc32,compress,deflate,infback,inffast,inflate,inftrees,trees,uncompr,zutil}.c.ll.o -o "$dir/run"
        if [[ $a == x64 ]]; then "$cc" -static "$dir/fiat0.c.ll.o" -o "$dir/fiat0"; fi
    done
done
python3 "$D/measure.py" "$R" > "$R/stats.csv"
python3 "$T/time_runs.py" "$R" > "$R/runtime.csv"
python3 "$T/report.py" "$R"
