#!/bin/bash
# From the repository root after multi/bench.sh, with the same environment.
set -euo pipefail
D=spikes/select/alloc
T=$D/multi
G=$D/dag
R=build/r7
E=build/r8
export PYTHONPATH="tools:$G:$T:$D${PYTHONPATH:+:$PYTHONPATH}"
mkdir -p "$E"
make build/fiat build/fiatm
c++ -std=c++20 -O3 -Wall -Wextra "$G/plan.cpp" -o build/dag
python3 "$G/test_dag.py"
for p in rv64:riscv64 a64:aarch64 x64:x86_64; do
    a=${p%:*}
    t=${p#*:}
    src=$R/$a/orig
    seed=$E/$a.seed
    python3 "$G/train.py" "$a" > "$seed"
    python3 "$G/bind.py" "$a" "$R/$a.db" "$seed" > "$E/$a.blind"
    for mode in blind open specialized; do
        d=$E/$mode/$a
        flags=()
        table=$E/$a.blind
        if [[ $mode == specialized ]]; then
            table=$E/$a.bound
            time python3 "$G/bind.py" "$a" "$R/$a.db" "$seed" "$src/"*.ll > "$table"
        elif [[ $mode == open ]]; then
            flags=(--late)
        fi
        python3 "$G/render.py" "${flags[@]}" "$a" "$R/$a.db" "$seed" "$table" "$d" "$src/"*.ll |
            tee "$E/$a.$mode.res"
        if [[ $mode == blind ]]; then continue; fi
        ln -sfn "$(realpath "$src")" "$d/orig"
        cc="$t-linux-gnu-gcc"
        if [[ $a == x64 ]]; then cc=gcc; fi
        for variant in neutral priced; do
            dir=$d/$variant
            for f in "$dir/"*.ll; do
                clang --target="$t-linux-gnu" -O2 -c "$f" -o "$f.o"
            done
            "$cc" -static "$R/$a/runtime.o" "$dir"/{xxhash,lz4,adler32,crc32,compress,deflate,infback,inffast,inflate,inftrees,trees,uncompr,zutil}.c.ll.o -o "$dir/run"
            if [[ $a == x64 ]]; then "$cc" -static "$dir/fiat0.c.ll.o" -o "$dir/fiat0"; fi
        done
    done
done
for mode in open specialized; do
    dir=$E/$mode
    python3 "$D/measure.py" "$dir" > "$dir/stats.csv"
    python3 "$T/time_runs.py" "$dir" > "$dir/runtime.csv"
    python3 "$G/report.py" "$dir"
done
