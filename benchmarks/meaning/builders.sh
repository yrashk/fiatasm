#!/bin/sh
# Linux. Run from repository root after make meaning-compile-check.
set -eu
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
export LD_LIBRARY_PATH="$PWD/build:${LD_LIBRARY_PATH:-}"
b=benchmarks/meaning
"${CC:-cc}" -std=c99 -O3 -Iports/c/include "$b/builders.c" -Lbuild -lmeaning -o "$dir/c"
"${CXX:-c++}" -std=c++20 -O3 -Iports/cpp/include -x c++ "$b/builders.c" -Lbuild -lmeaning -o "$dir/cpp"
rustc -O --edition=2021 --extern fiat=ports/rust/target/release/libfiat.rlib "$b/builders.rs" -Lbuild -Clink-arg=-lmeaning -o "$dir/rust"
for lang in c cpp rust; do
  "$dir/$lang" > "$dir/$lang.csv"
done
node --experimental-strip-types "$b/builders.ts" > "$dir/ts.csv"
PYTHONPATH=ports/python python3 "$b/builders.py" > "$dir/python.csv"
python3 - "$dir" <<'PY'
import csv, pathlib, sys
from statistics import median
seen = {}
print("host,target,path,median_ns")
for path in sorted(pathlib.Path(sys.argv[1]).glob("*.csv")):
    timings = {}
    for r, arch, mode, ns, total in csv.reader(path.open()):
        count = 10000 if path.stem in ("ts", "python") else 100000
        key = (arch, int(mode) > 1, count)
        assert seen.setdefault(key, total) == total
        timings.setdefault((int(arch), int(mode)), []).append(float(ns))
    for (a, m), samples in sorted(timings.items()):
        assert len(samples) == 9
        print(path.stem, ("x64","a64","rv64im")[a],
              ("prepared","tree","fresh","borrowed")[m],round(median(samples),1),sep=",")
PY
