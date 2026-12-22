"""Compare indexed memory updates and exclusion cases with Clang on x86-64."""
from pathlib import Path
import re
import subprocess as sp
import tempfile


LOOP = """
define i32 @NAME(ptr %p, i32 %n) {
entry:
  br label %loop
loop:
  %i = phi i32 [ %n, %entry ], [ %next, %loop ]
  %j = and i32 %i, 7
  %index = zext i32 %j to i64
  %at = getelementptr TYPE, ptr %p, i64 %index
  %old = load TYPE, ptr %at, align 1
  %v = OP
  store TYPE %v, ptr %at, align 1
  %next = sub i32 %i, 1
  %again = icmp ne i32 %next, 0
  br i1 %again, label %loop, label %exit
exit:
  ret i32 %j
}
"""


def cases():
    for bits in (32, 64):
        for name, op in (("inc", "add TYPE %old, 1"), ("dec", "add TYPE -1, %old"),
                         ("neg", "sub TYPE 0, %old"), ("inv", "xor TYPE %old, -1")):
            yield f"{name}{bits}", LOOP.replace("OP", op).replace("TYPE", f"i{bits}")
    body = LOOP.replace("OP", "add TYPE %old, 1").replace("TYPE", "i32")
    yield "ordered", body.replace("load i32", "load volatile i32").replace("align 1", "align 4")
    yield "ordered_store", body.replace("store i32", "store volatile i32").replace("align 1", "align 4")
    yield "other", body.replace("store i32 %v, ptr %at", "store i32 %v, ptr %p")
    yield "escape", body.replace("ret i32 %j", "ret i32 %v")
    yield "oldvalue", body.replace("ret i32 %j", "ret i32 %old")
    yield "gap", body.replace("  %v =", "  store i32 %i, ptr %p, align 1\n  %v =")
    yield "two", body.replace("%old, 1", "%old, 2")


def check(root):
    bc, obj, src, exe = (root / name for name in ("fn.bc", "fn.o", "main.c", "test"))
    variants = dict(cases())
    ir = 'target triple = "x86_64-pc-linux-gnu"\n'
    ir += "".join(body.replace("NAME", name) for name, body in variants.items())
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    decls = "".join(f"extern fn {name};\n" for name in variants)
    src.write_text("""
#include <stdio.h>
#include <stdint.h>
typedef uint32_t fn(void *, uint32_t);
DECLS
static fn *tests[] = {NAMES};
int main(void) {
    _Alignas(8) unsigned char mem[68];
    for (unsigned n = 1; n <= 128; ++n) {
        for (unsigned j = 0; j < sizeof tests / sizeof *tests; ++j) {
            for (unsigned k = 0; k < sizeof mem; ++k)
                mem[k] = n == 1 ? 0xff : n == 2 ? 0 : (k + 19) * n;
            uint32_t v = tests[j](mem + ((tests[j] == ordered || tests[j] == ordered_store) ? 0 : (n & 3)), n);
            if (fwrite(mem, sizeof mem, 1, stdout) != 1 ||
                fwrite(&v, sizeof v, 1, stdout) != 1) return 1;
        }
    }
}
""".replace("DECLS", decls).replace("NAMES", ", ".join(variants)))
    for mode in ("clang", "normal", "update"):
        if mode == "clang":
            sp.run(["clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj],
                   check=True)
        else:
            opts = ["--loop-updates"] if mode == "update" else []
            log = sp.check_output(["build/llvm-object", *opts, "tools/llvm_covers.json", bc, obj],
                                  text=True, stderr=sp.STDOUT)
            if int(re.search(r"(\d+) memory updates", log)[1]) != (8 if opts else 0):
                raise ValueError(log)
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", src, obj, "-o", exe], check=True)
        result = sp.check_output(["qemu-x86_64", exe], timeout=20)
        if len(result) != 72 * 128 * len(variants):
            raise ValueError("short result")
        if mode == "clang":
            reference = result
        elif result != reference:
            raise ValueError(mode)
    print(len(variants) * 128, "loop update results and buffers matched Clang in both modes")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
