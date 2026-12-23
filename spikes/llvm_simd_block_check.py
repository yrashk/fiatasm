"""Execute every SSE2 arithmetic block shape with unaligned overlapping buffers."""
from pathlib import Path
import subprocess as sp
import tempfile


def kernel(op, width, shape, name):
    ty = f"<{128//width} x i{width}>"
    args = ", ".join("ptr %"+v for v in "abcdef")
    lines = [f"define void @{name}({args}) {{"]
    for v in ("abcd" if shape == 0 else "abc"):
        lines.append(f"%{v}1 = load {ty}, ptr %{v}, align 1")
    if shape == 3:
        lines.append("store i8 42, ptr %a, align 1")
    lines.append(f"%x = {op} {ty} %a1, %b1")
    inputs = ["%c1, %d1", "%c1, %b1", "%x, %c1", "%x, %c1"][shape]
    lines.append(f"%y = {op} {ty} {inputs}")
    if shape < 2:
        lines.append(f"store {ty} %x, ptr %e, align 1")
    lines.append(f"store {ty} %y, ptr %f, align 1")
    return "\n".join(lines+["ret void", "}"])


def check(root):
    names = []
    ir = 'target triple = "x86_64-pc-linux-gnu"\n'
    for op in ("add", "sub", "mul", "and", "or", "xor"):
        for w in (8, 16, 32, 64):
            for s in range(4):
                names.append(f"test_{op}_{w}_{s}")
                ir += kernel(op, w, s, names[-1])+"\n"
    driver = """#include <stdio.h>
typedef void fn(void*,void*,void*,void*,void*,void*);
extern fn """ + ", ".join(names) + """;
int main(void) {
  fn *tests[] = {""" + ", ".join(names) + """};
  unsigned seed = 9;
  for (unsigned i=0; i<sizeof tests/sizeof *tests; ++i)
    for (int j=0; j<32; ++j) {
      unsigned char a[128];
      for (int k=0; k<128; ++k) {
        seed = 1664525u*seed + 1013904223u;
        a[k] = seed >> 24;
      }
      tests[i](a+1,a+18,a+35,a+52,a+(j%2 ? 40 : 80),a+(j%3 ? 44 : 100));
      fwrite(a,1,128,stdout);
    }
}
"""
    bc, obj, exe = root/"test.bc", root/"test.o", root/"test"
    (root/"driver.c").write_text(driver)
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    for mode in ("clang", "blocks", "control", "both"):
        if mode == "clang":
            sp.run(["clang", "-O2", "-c", bc, "-o", obj], check=True)
        else:
            flags = ["--vector-blocks"] if mode == "blocks" else []
            if mode == "both":
                flags = ["--loop-spills", "--simd-regions", "--vector-blocks", "--bitstream"]
            log = sp.check_output(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                                  stderr=sp.STDOUT, text=True)
            if f" {63 if flags else 0} SIMD blocks," not in log:
                raise ValueError(log)
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", root/"driver.c", obj, "-o", exe], check=True)
        data = sp.check_output([exe])
        if mode == "clang":
            expected = data
        elif data != expected or len(data) != len(names)*32*128:
            raise ValueError(mode)
    print("3072 vector block cases matched Clang and fallback")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
