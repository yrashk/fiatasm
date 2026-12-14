#!/bin/bash
# Run from the checkout root after multi/bench.sh. Use a fresh build/r9.
set -euo pipefail
D=spikes/select/alloc
G=$D/dag
P=$D/emit
R=${CORPUS:-build/r7}
N=build/r9
export PYTHONPATH="tools:$G:$D/multi:$D${PYTHONPATH:+:$PYTHONPATH}"
make build/fiat build/fiatm
mkdir -p "$N"
c++ -std=c++20 -O3 "$G/plan.cpp" -o build/dag
python3 spikes/prove_immediates.py
python3 spikes/prove_rv_literals.py
for pair in rv64:riscv64 a64:aarch64 x64:x86_64; do
    a=${pair%:*}
    t=${pair#*:}
    d=$N/$a
    mkdir -p "$d"
    ln -sfn "$(realpath "$R/$a/orig")" "$d/orig"
    if [[ -n ${FROZEN:-} ]]; then
        cp "$FROZEN/$a/"{basis.db,seed,isa.db} "$d/"
    else
        cp "$R/$a.db" "$d/basis.db"
        python3 "$G/train.py" "$a" > "$d/seed"
        ports/c/fiat-c --rule-db "lib/$a.fi" "$d/isa.db"
    fi
    ports/cpp/fiat-cpp --emit-encoder "$d/isa.db" "$d/stock.hpp"
    python3 "$P/compile.py" "$a" "$d/seed" "$d/isa.db" "$d/stock.hpp" > "$d/code.hpp"
    c++ -std=c++20 -O3 -I"$d" "$P/emit.cpp" -o "$d/gen"
    python3 "$P/rank.py" "$a" "$d/basis.db" "$d/seed" "$d/isa.db" "$d" > "$d/neutral.db"
    python3 "$P/differential.py" "$a" "$d" "$d/seed"
    python3 "$P/slices.py" "$a" "$d" "$d/orig/"*.ll
    python3 "$P/allocated.py" "$a" "$d" "$d/basis.db" "$d/seed" "$d/orig/"*.ll
    cc="$t-linux-gnu-gcc"
    if [[ $a == x64 ]]; then cc=gcc; fi
    for mode in neutral priced size hybrid; do
        dir=$d/$mode
        for f in "$dir/"*.ll; do
            clang --target="$t-linux-gnu" -O2 -c "$f" -o "$f.o"
        done
        "$cc" -static "$R/$a/runtime.o" "$dir"/{xxhash,lz4,adler32,crc32,compress,deflate,infback,inffast,inflate,inftrees,trees,uncompr,zutil}.c.ll.o -o "$dir/run"
        if [[ $a == x64 ]]; then "$cc" -static "$dir/fiat0.c.ll.o" -o "$dir/fiat0"; fi
    done
done
python3 "$P/timing.py" "$N"
python3 "$D/measure.py" "$N" > "$N/stats.csv"
python3 "$P/measure_modes.py" "$N"
