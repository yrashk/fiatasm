#!/bin/bash
# Use a fresh build/r10 after generating R7 corpus and R9 frozen tables.
set -euo pipefail
D=spikes/select/alloc
P=$D/emit
F=$D/fused
W=build/r10
: "${FROZEN:?set FROZEN to the R9 evidence directory}"
R=${CORPUS:-build/r7}
export PYTHONPATH="$P:$D/dag:$D/multi:$D:tools${PYTHONPATH:+:$PYTHONPATH}"
for pair in x64:x86_64 rv64:riscv64 a64:aarch64; do
    a=${pair%:*}
    t=${pair#*:}
    d=$W/$a
    b=$FROZEN/$a
    mkdir -p "$d"
    cp "$b"/{stock,code}.hpp "$d"
    python3 "$F/prepare.py" "$a" "$b" "$R/$a/orig/"*.ll > "$d/input"
    for policy in size cost hybrid; do
        python3 "$F/prepare.py" "$a" "$b" --policy "$policy" > "$d/$policy.table"
    done
    c++ -std=c++20 -O3 -I"$d" "$P/emit.cpp" -o "$d/old"
    c++ -std=c++20 -O3 -I"$d" "$F/fused.cpp" -o "$d/gen"
    for policy in size cost hybrid; do
        printf '2\n2 9 0 -1 2\n15 0 2 1 3\n' | "$d/gen" --emit "$d/$policy.table" > "$d/$policy.demo"
    done
    "$d/old" < "$b/hybrid.input" > "$d/slot"
    "$d/gen" < "$d/input" > "$d/joint"
    "$d/gen" fixed < "$d/input" > "$d/fixed"
    "$d/gen" cached < "$d/input" > "$d/cached"
    python3 "$F/compare.py" "$a" "$d" "$R/$a/orig/"*.ll
    cc=gcc
    runner=()
    loops=(100 500 500)
    if [[ $a != x64 ]]; then
        cc="$t-linux-gnu-gcc"
        runner=(qemu-"$t")
        loops=(8 24 24)
    fi
    "$cc" -O2 -static -I"$d" "$F/run.c" "$d"/{reference,code}.o -o "$d/run"
    for i in 0 1 2; do
        "${runner[@]}" "$d/run" "${loops[$i]}" > "$d/runtime$i.csv"
    done
done
python3 "$F/measure.py" "$W"
python3 "$F/replay.py" "$W"
