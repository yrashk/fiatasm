"""Time integer vector IR against scalar expansion at four matched placements."""

from itertools import permutations
from pathlib import Path
from statistics import median
import tempfile

from placement import bodies, plan, run, symbols


def ir(bits, feature):
    t = f"<{bits//8} x i8>"
    return f"""target triple = "x86_64-unknown-linux-gnu"
define void @addbytes(ptr %a, ptr %b, ptr %d) #0 {{
entry:
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %loop]
  %pa = getelementptr i8, ptr %a, i64 %i
  %pb = getelementptr i8, ptr %b, i64 %i
  %pd = getelementptr i8, ptr %d, i64 %i
  %x = load {t}, ptr %pa, align 1
  %y = load {t}, ptr %pb, align 1
  %v = add {t} %x, %y
  store {t} %v, ptr %pd, align 1
  %next = add i64 %i, {bits//8}
  %again = icmp ult i64 %next, 4096
  br i1 %again, label %loop, label %end
end:
  ret void
}}
attributes #0 = {{ "target-features"="{feature}" }}
"""


DRIVER = """
#include <stdio.h>
#include <time.h>
extern void addbytes(const unsigned char *, const unsigned char *, unsigned char *);
static unsigned char a[4097], b[4097], d[4097];
int main(void) {
  for (int i = 1; i <= 4096; i++) {
    a[i] = i * 13;
    b[i] = i * 37;
  }
  clock_t start = clock();
  for (int k = 0; k < 10000; ++k)
    addbytes(a+1, b+1, d+1);
  double ns = 1e9 * (clock() - start) / CLOCKS_PER_SEC / 10000;
  for (int i = 1; i <= 4096; i++)
    if (d[i] != (unsigned char)(a[i] + b[i])) return 1;
  printf("%.2f\\n", ns);
}
"""


def bench(root, bits, feature):
    driver = root / "driver.c"
    driver.write_text(DRIVER)
    link = ["clang", "-static", "-O2", "-fuse-ld=lld", driver]
    reference = root / "clang"
    tables, raw = [], []
    for mode, attr in enumerate(("-sse2", feature)):
        bc = root / f"{mode}.bc"
        run("llvm-as", "-o", bc, input=ir(bits, attr).encode())
        obj = bc.with_suffix(".o")
        run("build/llvm-object", "tools/llvm_covers.json", bc, obj)
        tables.append(symbols(obj))
        raw.append(bodies(obj, tables[-1]))
    if raw[0] == raw[1]:
        raise ValueError("no packed code")
    run(*link, bc, "-o", reference)
    for phase in (0, 16, 32, 48):
        binaries = []
        offsets = plan(tables, phase)
        for mode in range(2):
            exe = root / f"add{mode}"
            obj = exe.with_suffix(".o")
            run("build/llvm-placement", "tools/llvm_covers.json", root / f"{mode}.bc", obj,
                input=f"{offsets['addbytes']}\n".encode())
            if bodies(obj, symbols(obj)) != raw[mode]:
                raise ValueError("body changed")
            run(*link, obj, "-o", exe)
            addr = symbols(exe, offsets)["addbytes"][0]
            if phase == 0 and not mode:
                base = addr
            if addr != base + phase:
                raise ValueError("entry moved")
            binaries.append(exe)
        binaries.append(reference)
        samples = [[], [], []]
        for order in list(permutations(range(3))) * 2:
            for i in order:
                samples[i].append(float(run(binaries[i])))
        print(feature, phase, "scalar, packed, clang ns", *map(median, samples),
              "speedup", median(a/b for a, b in zip(*samples[:2])), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        bench(Path(d), 128, "+sse2")
        if "avx2" in Path("/proc/cpuinfo").read_text().split():
            bench(Path(d), 256, "+avx2")
