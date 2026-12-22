"""Exercise both paths through a grouped x64 loop and exclusions."""
from pathlib import Path
import re
import subprocess as sp
import tempfile


def loop(name, mode):
    weight = ", !prof !0" if mode == "weighted" else ""
    other = "%v" if mode != "phi" else "%join"
    phi = "  %join = phi i32 [ %v, %head ], [ %next, %side ]" if mode == "phi" else ""
    return f"""
define i32 @{name}(i32 %x, i32 %n) {{
entry:
  %bad = icmp eq i32 %n, 0
  br i1 %bad, label %empty, label %pre
empty:
  ret i32 0
pre:
  br label %head
head:
  %v = phi i32 [ %x, %pre ], [ %mix, %latch ]
  %i = phi i32 [ %n, %pre ], [ %dec, %latch ]
  %bit = and i32 %v, 1
  %odd = icmp ne i32 %bit, 0
  br i1 %odd, label %side, label %latch{weight}
side:
  %next = add i32 %v, %i
  %quit = icmp ult i32 %next, 23
  br i1 %quit, label %stop, label %latch
stop:
  ret i32 %next
latch:
{phi}
  %shift = lshr i32 {other}, 1
  %mix = xor i32 %shift, %i
  %dec = sub i32 %i, 1
  %again = icmp ne i32 %dec, 0
  br i1 %again, label %head, label %exit, !prof !0
exit:
  ret i32 %mix
}}
"""


def check(root):
    bc = root / "loops.bc"
    obj = root / "loops.o"
    c = root / "driver.c"
    exe = root / "test"
    ir = 'target triple = "x86_64-pc-linux-gnu"\n'
    for mode in ["plain", "weighted", "phi"]:
        ir += loop(mode, mode)
    ir += '!0 = !{!"branch_weights", i32 9, i32 1}\n'
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    c.write_text("""
#include <stdint.h>
#include <stdio.h>
extern uint32_t plain(uint32_t, uint32_t), weighted(uint32_t, uint32_t);
extern uint32_t phi(uint32_t, uint32_t);
int main(void) {
    for (uint32_t n=0; n<64; ++n)
        for (uint32_t i=0; i<256; ++i) {
            uint32_t x = i < 64 ? i : i * 2654435761u;
            uint32_t a[] = {plain(x,n), weighted(x,n), phi(x,n)};
            if (fwrite(a,sizeof a,1,stdout) != 1) return 1;
        }
}
""")
    for mode in [None, False, True]:
        if mode is None:
            sp.run(["clang", "-O2", "-Xclang", "-disable-llvm-passes",
                    "-c", bc, "-o", obj], check=True)
        else:
            args = ["--chain-blocks"] if mode else []
            log = sp.check_output(["build/llvm-object", *args, "tools/llvm_covers.json",
                                   bc, obj], text=True, stderr=sp.STDOUT)
            if int(re.search(r"(\d+) grouped loops", log)[1]) != int(mode):
                raise ValueError(log)
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", c, obj, "-o", exe], check=True)
        data = sp.check_output(["qemu-x86_64", exe], timeout=20)
        if mode is None:
            reference = data
        elif data != reference or len(data) != 49152 * 4:
            raise ValueError(mode)
    print("49152 loop path results per mode matched Clang")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
