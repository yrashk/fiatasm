"""Time the generated induction suite with all results consumed on native x86-64."""

import argparse
from pathlib import Path
import re
import subprocess as sp
import sys

sys.path.insert(0, "spikes")
from llvm_object_check import carry_check
from cfg_runtime import measure


def build(root, previous):
    root.mkdir(exist_ok=True, parents=True)
    cc = ["clang", "-ffreestanding", "-fno-stack-protector", "-fno-pic"]
    meta = sp.check_output([*cc, "-S", "-emit-llvm", "-xc", "-", "-o", "-"], input="", text=True)
    header = "".join(s+"\n" for s in meta.splitlines() if s.startswith("target "))
    carry_check(cc, [], header, root)
    bc = root/"demand.bc"
    names = re.findall(r" T (demandCarry\d+)", sp.check_output(["llvm-nm", bc], text=True))
    assert names
    driver = ["#include <stdio.h>", "typedef unsigned long U;", "typedef U Fn(U,U*);"]
    driver.extend(f"extern Fn {name};" for name in names)
    driver.append("static Fn *const table[] = {" + ",".join(names) + "};")
    driver.append("""
    int main(void) {
        U s = 1;
        for (U i=0; i<16384; ++i)
            for (U j=0; j<sizeof(table)/sizeof(*table); ++j) {
                U p[] = {s, i*17+j};
                U v = table[j](i, p);
                s = (s*33+p[0]) ^ (v+p[1]);
            }
        printf("%lu\\n", s);
        return 0;
    }""")
    for label in ("0", "1", "clang"):
        obj = root/(label+".o")
        if label == "clang":
            sp.run([*cc, "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj], check=True)
        else:
            cmd = [previous] if label == "0" else ["build/llvm-object", "--carry"]
            sp.run([*cmd, "tools/llvm_covers.json", bc, obj], capture_output=True, check=True)
        sp.run([*cc, "-O2", "-static", "-fuse-ld=lld", obj, "-xc", "-", "-o", root/label],
               input="\n".join(driver), text=True, check=True)
    print(len(names), "functions")
    measure("carry", lambda k: sp.check_output([root/k], timeout=30))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("previous", type=Path)
    args = parser.parse_args()
    build(args.root.resolve(), args.previous)
