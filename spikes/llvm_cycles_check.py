"""Compare paired cycles, side exits, memory and exclusions with Clang."""
from pathlib import Path
import re
import subprocess as sp
import tempfile

LOOP = """
define i32 @NAME(i32 %x, i32 %n, ptr %mem) {
entry:
  %zero = icmp eq i32 %n, 0
  br i1 %zero, label %exit, label %pre
pre:
  br label %head
head:
  %a = phi i32 [ %x, %pre ], [ %b, %latch ]
  %b = phi i32 [ 7, %pre ], [ %a, %latch ]
  %i = phi i32 [ %n, %pre ], [ %dec, %latch ]
  %old = load i32, ptr %mem
  %inc = add i32 %old, %a
  store i32 %inc, ptr %mem
  %bit = and i32 %inc, 1
  %odd = icmp ne i32 %bit, 0
  br i1 %odd, label %side, label %latch
side:
  %next = xor i32 %inc, %i
  %quit = icmp ult i32 %next, 65
  br i1 %quit, label %stop, label %latch
stop:
  %r = xor i32 %next, %b
  %sum = add i32 %r, %a
  ret i32 %sum
latch:
  %dec = sub i32 %i, 1
  %again = icmp ne i32 %dec, 0
  br i1 %again, label %head, label %exit, !prof !0
exit:
  %v = phi i32 [ 0, %entry ], [ %x, %latch ]
  ret i32 %v
}
"""


def check(root):
    bc = root / "loops.bc"
    obj = root / "loops.o"
    c = root / "driver.c"
    exe = root / "test"
    variants = {
        "plain": LOOP,
        "weighted": LOOP.replace("label %side, label %latch",
                                 "label %side, label %latch, !prof !0"),
        "small": LOOP.replace("%mem) {", "%mem) optsize {"),
        "volatile_read": LOOP.replace("load i32", "load volatile i32"),
        "escaping": LOOP.replace("[ %x, %latch ]", "[ %dec, %latch ]"),
        "joining": LOOP.replace("latch:\n", "latch:\n  %p = phi i32 [ %i, %head ], [ %inc, %side ]\n"),
    }
    ir = 'target triple = "x86_64-pc-linux-gnu"\n'
    ir += "".join(body.replace("NAME", name) for name, body in variants.items())
    ir += '!0 = !{!"branch_weights", i32 9, i32 1}\n'
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    c.write_text("""
#include <stdint.h>
#include <stdio.h>
typedef uint32_t op(uint32_t, uint32_t, uint32_t *);
extern op NAMES;
int main(void) {
    op *all[] = {NAMES};
    for (uint32_t n=0; n<64; ++n)
        for (uint32_t i=0; i<256; ++i)
            for (unsigned k=0; k<sizeof(all)/sizeof(*all); ++k) {
                uint32_t x = i < 128 ? i : i * 2654435761u;
                uint32_t a[2] = {0, i & 3};
                a[0] = all[k](x,n,&a[1]);
                if (fwrite(a,sizeof a,1,stdout) != 1) return 1;
            }
}
""".replace("NAMES", ", ".join(variants)))
    for mode in [None, False, True]:
        if mode is None:
            sp.run(["clang", "-O2", "-Xclang", "-disable-llvm-passes",
                    "-c", bc, "-o", obj], check=True)
        else:
            args = ["--chain-blocks"]
            if mode:
                args.append("--pair-cycles")
            log = sp.check_output(["build/llvm-object", *args, "tools/llvm_covers.json",
                                   bc, obj], text=True, stderr=sp.STDOUT)
            if int(re.search(r"(\d+) paired cycles", log)[1]) != int(mode):
                raise ValueError(log)
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", c, obj, "-o", exe], check=True)
        data = sp.check_output(["qemu-x86_64", exe], timeout=20)
        if mode is None:
            reference = data
        elif data != reference or len(data) != len(variants) * 16384 * 8:
            raise ValueError(mode)
    print("paired cycle results and memory matched Clang")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
