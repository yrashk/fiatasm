"""Compare SSE2 regions and fallback on shared inputs and overlapping stores."""
from pathlib import Path
import re
import subprocess as sp
import tempfile


def region(n, count, name, barrier=False):
    narrow = n == 8
    t = f"<{n} x i32>"
    u = "<8 x i16>" if narrow else t
    lines = [f"define void @{name}(ptr %x, ptr %d, i32 %y) {{",
             f"%i = insertelement {t} poison, i32 %y, i32 0",
             f"%s = shufflevector {t} %i, {t} poison, {t} zeroinitializer",
             "%x0 = getelementptr i8, ptr %x, i64 0",
             "%x1 = getelementptr i8, ptr %x, i64 16",
             "%d0 = getelementptr i8, ptr %d, i64 0",
             "%d1 = getelementptr i8, ptr %d, i64 16"]
    for k in range(count):
        lines.append(f"%v{k} = load {u}, ptr %x{k}, align 1")
    if barrier:
        lines.append("store i8 42, ptr %x, align 1")
    for k in range(count):
        if narrow:
            lines.append(f"%z{k} = zext {u} %v{k} to {t}")
        src = "z" if narrow else "v"
        lines.append(f"%a{k} = call {t} @llvm.usub.sat.v{n}i32({t} %{src}{k}, {t} %s)")
        if narrow:
            lines.append(f"%r{k} = trunc {t} %a{k} to {u}")
    for k in range(count):
        src = "r" if narrow else "a"
        lines.append(f"store {u} %{src}{k}, ptr %d{k}, align 1")
    return "\n".join(lines + ["ret void", "}"])


def check(root):
    names = [f"sub{n}{k}" for n in (4, 8) for k in (1, 2)]
    text = 'target triple = "x86_64-pc-linux-gnu"\n'
    for n in (4, 8):
        t = f"<{n} x i32>"
        text += f"declare {t} @llvm.usub.sat.v{n}i32({t}, {t})\n"
        for k in (1, 2):
            text += region(n, k, f"sub{n}{k}") + "\n"
    names.append("barrier")
    text += region(4, 1, "barrier", True)
    bc, obj, exe = root / "a.bc", root / "a.o", root / "a"
    sp.run(["llvm-as", "-o", bc], input=text, text=True, check=True)
    driver = """#include <stdio.h>
typedef void fn(unsigned char *, unsigned char *, unsigned);
extern fn """ + ", ".join(names) + """;
int main(void) {
  fn *tests[] = {""" + ", ".join(names) + """};
  unsigned edges[] = {0,1,32767,32768,65534,65535,65536,0x7fffffff,0x80000000,~0u};
  unsigned seed = 1;
  for (unsigned k = 0; k < sizeof tests / sizeof *tests; ++k)
    for (unsigned i = 0; i < 256; ++i) {
      unsigned char data[96];
      for (int j = 0; j < 96; ++j) {
        seed = seed*1664525u+1013904223u;
        data[j] = seed >> 24;
      }
      tests[k](data+17, data+(i%4 == 0 ? 1 : i%4 == 1 ? 17 : i%4 == 2 ? 33 : 57),
               i < 200 ? edges[i%10] : seed);
      fwrite(data, 1, sizeof data, stdout);
    }
}
"""
    (root / "driver.c").write_text(driver)
    for mode in ("clang", "control", "regions", "both"):
        if mode == "clang":
            sp.run(["clang", "-O2", "-c", bc, "-o", obj], check=True)
        else:
            flags = ["--simd-regions"] if mode == "regions" else []
            if mode == "both":
                flags = ["--loop-spills", "--simd-regions", "--vector-blocks", "--bitstream"]
            log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                         check=True, text=True, stderr=sp.PIPE).stderr
            if int(re.search(r"(\d+) SIMD regions", log)[1]) != (4 if flags else 0):
                raise ValueError(log)
        sp.run(["clang", root / "driver.c", obj, "-o", exe, "-static", "-fuse-ld=lld"], check=True)
        data = sp.check_output([exe])
        if mode == "clang":
            expected = data
        elif data != expected or len(data) != 96*256*len(names):
            raise ValueError(mode)
    print("SSE2 regions: 1280 cases matched Clang and scalar fallback")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
