"""Check loop-carried byte addresses, both extension kinds and near misses."""

from pathlib import Path
import re
import subprocess as sp
import tempfile


def loop(name, signed, mode):
    convert = "sext" if signed else "zext"
    bias = 128 if signed else 0
    probe = "volatile " if mode == 1 else ""
    early = "%seed" if mode == 2 else "%state"
    init = "%base" if mode != 3 else "%dyn"
    # The four near misses exercise a volatile probe, two updates, a
    # varying base and an extra use of the address inside the header.
    guard = "  %keep = load volatile i8, ptr %outer" if mode == 4 else ""
    return f"""
define i32 @{name}(ptr %p, i32 %seed, i32 %n) {{
entry:
  %base = getelementptr i8, ptr %p, i64 {bias}
  br label %header
header:
  %state = phi i32 [ %seed, %entry ], [ %next, %join ]
  %count = phi i32 [ %n, %entry ], [ %dec, %join ]
  %acc = phi i32 [ 0, %entry ], [ %sum, %join ]
  %small = and i32 %count, 63
  %index = zext i32 %small to i64
  %dyn = getelementptr i8, ptr %base, i64 %index
  %inner = getelementptr i8, ptr {init}, i64 %index
  %ext = {convert} i32 %state to i64
  %outer = getelementptr i8, ptr %inner, i64 %ext
  %v = load {probe}i8, ptr %outer
  %a = zext i8 %v to i32
  %u = add i32 %acc, %a
{guard}
  %flag = icmp ult i8 %v, 128
  br i1 %flag, label %join, label %slow
slow:
  %ptr = getelementptr i8, ptr %outer, i64 1
  %x = load i8, ptr %ptr
  %y = load i8, ptr %inner
  %z = xor i8 %x, %y
  %upd = {convert} i8 %z to i32
  %late = add i32 %u, %upd
  br label %join
join:
  %next = phi i32 [ {early}, %header ], [ %upd, %slow ]
  %sum = phi i32 [ %u, %header ], [ %late, %slow ]
  %dec = sub i32 %count, 1
  %stop = icmp eq i32 %dec, 0
  br i1 %stop, label %exit, label %header
exit:
  %result = xor i32 %sum, %next
  ret i32 %result
}}
"""


def check(directory):
    root = Path(directory)
    bc, obj, driver, exe = (root / f"test.{s}" for s in ("bc", "o", "c", "exe"))
    functions = [(f"check{i}_{j}", i, j) for i in (0, 1) for j in range(5)]
    text = 'target triple = "x86_64-pc-linux-gnu"\n'
    text += "".join(loop(*row) for row in functions)
    sp.run(["llvm-as", "-o", bc], input=text, check=True, text=True)
    src = "#include <stdint.h>\n#include <stdio.h>\n"
    src += "typedef uint32_t fn(uint8_t *, int, int);\n"
    src += "".join(f"extern fn {name};\n" for name, _, _ in functions)
    src += "fn *tests[] = {" + ", ".join(name for name, _, _ in functions) + "};\n"
    driver.write_text(src + """
int main(void) {
  uint8_t data[512];
  uint32_t x = 1;
  for (int k = 0; k < 256; ++k) {
    for (int i = 0; i < 512; ++i) {
      x = 1664525 * x + 1013904223;
      data[i] = k == 0 ? 0 : k == 1 ? 255 : x >> 24;
    }
    for (unsigned j = 0; j < sizeof tests / sizeof *tests; ++j)
      for (int n = 1; n < 130; n += 8) {
        uint32_t v = tests[j](data, j < 5 ? k : k - 128, n);
        if (fwrite(&v, sizeof v, 1, stdout) != 1) return 1;
      }
  }
  return 0;
}
""")
    for enabled in (None, "0", "1"):
        if enabled is None:
            sp.run(["clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc,
                    "-o", obj], check=True)
        else:
            options = ["--loop-spills"]
            if enabled == "1":
                options.append("--bitstream")
            output = sp.check_output(["build/llvm-object", *options, "tools/llvm_covers.json",
                                      bc, obj], text=True, stderr=sp.STDOUT)
            if int(re.search(r"(\d+) carried addresses", output)[1]) != 2 * int(enabled):
                raise ValueError(output)
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld",
                driver, obj, "-o", exe], check=True)
        result = sp.check_output(["qemu-x86_64", exe], timeout=20)
        if enabled is None:
            expected = result
        elif len(result) != 43520 * 4 or expected != result:
            raise ValueError(enabled)
    print("43520 address cases matched Clang in both modes")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        check(directory)
