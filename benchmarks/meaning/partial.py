"""RV64 partial-DAG comparison on generated regions with three observable outputs."""

import argparse
from pathlib import Path
import re
from statistics import median
import subprocess as sp
from time import perf_counter_ns

from regional import CC, corpus, disassemble, discover, mca


def generate(root, seed):
    # Choose boundaries by position only, independent of the production table.
    _, _, sources = discover()
    regions = list(corpus(sources, 64, seed))
    ir = ['target triple = "riscv64-unknown-linux-gnu"']
    for i, region in enumerate(regions):
        w = (32, 64)[i % 2]
        ir += [f"define i64 @r{i}(i64 %x, ptr %p) {{", "%y = load i64, ptr %p",
               "%q = getelementptr i64, ptr %p, i64 1"]
        v = ["%x", "%y"]
        if w == 32:
            ir += ["%a = trunc i64 %x to i32", "%b = trunc i64 %y to i32"]
            v = ["%a", "%b"]
        for j, (op, a, b) in enumerate(region, 1):
            value = f"%v{j}"
            ir.append(f"{value} = {op} i{w} {v[a]}, {v[b]}")
            v.append(value)
            if j in (len(region)//3, 2*len(region)//3, len(region)):
                if w == 32:
                    ir.append(f"%z{j} = zext i32 {value} to i64")
                    value = f"%z{j}"
                if j == len(region):
                    ir += [f"ret i64 {value}", "}"]
                else:
                    dest = "%p" if j == len(region)//3 else "%q"
                    ir.append(f"store i64 {value}, ptr {dest}")
    sp.run(["llvm-as", "-o", root/"raw.bc"], input="\n".join(ir), text=True, check=True)
    sp.check_call(["opt", "-O2", root/"raw.bc", "-o", root/"opt.bc"])
    driver = ['typedef unsigned long U;', '#include "linux.h"', "typedef U Fn(U,U*);"]
    driver.append("void *memset(void *p,int b,U n) { unsigned char *s=p; while(n--) *s++=b; return p; }")
    driver += [f"extern Fn r{i};" for i in range(len(regions))]
    driver += ["static Fn *const f[] = {" + ",".join(f"r{i}" for i in range(len(regions))) + "};",
               """int main(void) {
    for (U i=0; i<sizeof(f)/sizeof(*f); ++i) {
      U values[128][3];
      for (U j=0; j<128; ++j) {
        U x = j<64 ? 1UL<<j : random64();
        values[j][0] = j<64 ? ~x : random64();
        values[j][1] = 0;
        values[j][2] = f[i](x,values[j]);
      }
      if (invoke(WRITE,1,(long)values,sizeof(values))!=sizeof(values)) return 1;
    }
    return 0;
}"""]
    sp.run([*CC, "-Ibenchmarks/meaning", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    return len(regions)


def measure(root, src, trials, modes):
    samples = {k: [] for k in modes}
    for i in range(trials):
        for mode in list(modes)[::1 if i % 2 else -1]:
            start = perf_counter_ns()
            sp.run(["build/llvm-object", *modes[mode], "tools/llvm_covers.json", src,
                    root/"again.o"], stderr=sp.DEVNULL, check=True)
            samples[mode].append((perf_counter_ns()-start)/1e6)
            assert (root/"again.o").read_bytes() == (root/f"{mode}.o").read_bytes()
    previous, current = samples.values()
    print(src.name, "ms", *(round(median(v), 3) for v in samples.values()),
          "paired", round(median(a/b for a, b in zip(current, previous)), 3))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--mixed", action="store_true", help="compare typed covers with R90")
    parser.add_argument("--seed", type=int, default=91)
    parser.add_argument("--trials", type=int, default=0)
    parser.add_argument("--extra", type=Path, nargs="*", default=[])
    args = parser.parse_args()
    current = "mixed" if args.mixed else "partial"
    modes = {"previous": ["--no-" + current], current: []}
    root = args.root
    root.mkdir(parents=True, exist_ok=True)
    count = generate(root, args.seed)
    raw, opt = root/"raw.bc", root/"opt.bc"
    sp.check_call(["llc", "-O2", "-mattr=+m,+f,+d", "-target-abi=lp64d", "-filetype=obj",
                   opt, "-o", root/"llvm.o"])
    reference = None
    for src in [raw, opt, *args.extra]:
        for mode, flags in modes.items():
            log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", src,
                          root/f"{mode}.o"], text=True, capture_output=True, check=True).stderr
            print(src.name, mode, *re.findall(
                r"\d+ (?:regional cuts|regional savings|multi-output cuts|live outputs|shared results|mixed \w+)", log))
        if src in (raw, opt):
            for mode in (["llvm"] if reference is None else []) + list(modes):
                obj = root/f"{mode}.o"
                sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", obj,
                               "-o", root/"test"])
                data = sp.check_output(["qemu-riscv64", root/"test"])
                if reference is None:
                    reference = data
                assert len(data) == 128*24*count and data == reference
                bodies = disassemble(obj)
                assert len(bodies) == count
                # An external callee is absent from this object. Do not model
                # the call as a substitute for executing the callee.
                straight = [bodies[i] for i in range(count) if not any(
                    s.startswith(("jal", "b")) for s in bodies[i])]
                print(mode, "instructions", sum(map(len, bodies.values())), "modeled cycles",
                      sum(mca(straight)), "over", len(straight), "straight-line bodies")
        if args.trials:
            measure(root, src, args.trials, modes)


if __name__ == "__main__":
    main()
