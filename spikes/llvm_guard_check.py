"""Test conditional edges, both phi repairs and the boundaries of load motion."""

from pathlib import Path
import re
import subprocess as sp
import tempfile


def check(root):
    module = ['target triple = "x86_64-unknown-linux-gnu"']
    funcs = []
    for op in ("and", "or", "mul", "xor"):
        for reverse in range(2):
            for right in ("eq", "ne", "ult", "slt", "sge"):
                name = f"join_{op}_{reverse}_{right}"
                funcs.append(name)
                inputs = "%r, %l" if reverse else "%l, %r"
                module.append(f"""
define i64 @{name}(i64 %x, i64 %y, ptr %p) {{
entry:
  %l = icmp ugt i64 %x, %y
  %go = icmp ne i64 %x, 0
  br i1 %go, label %test, label %skip
test:
  %q = getelementptr i64, ptr %p, i64 1
  %a = load i64, ptr %p
  %b = load i64, ptr %q
  %r = icmp {right} i64 %a, %b
  %v = {op} i1 {inputs}
  br i1 %v, label %yes, label %no
skip:
  %alt = icmp eq i64 %y, 0
  br i1 %alt, label %yes, label %no
yes:
  %out = phi i64 [ 99, %skip ], [ 42, %test ]
  ret i64 %out
no:
  %other = phi i64 [ 17, %skip ], [ 11, %test ]
  ret i64 %other
}}
""")
    # The atom on the left also feeds a phi. The old value of %p must
    # reach the comparison even when the intervening store aliases it.
    funcs.append("shared")
    module.append("""
define i64 @shared(i64 %x, i64 %y, ptr %p) {
entry:
  %l = icmp eq i64 %x, %y
  %a = load i64, ptr %p
  store i64 %x, ptr %p
  %r = icmp ne i64 %a, %x
  %v = and i1 %l, %r
  br i1 %v, label %yes, label %no
yes:
  ret i64 2
no:
  %b = phi i1 [ %l, %entry ]
  %out = zext i1 %b to i64
  ret i64 %out
}
""")
    decl = "".join(f"extern U {f}(U,U,U*);\n" for f in funcs)
    driver = """#include <stdint.h>
#include <stdio.h>
typedef uint64_t U;
""" + decl + """
static U (*const functions[])(U,U,U*) = {""" + ",".join(funcs) + """};
int main(void) {
  U a = 1;
  for (int i = 0; i < 2048; i++) {
    a = a * 6364136223846793005ULL + 1;
    U x = i % 9 ? a : 0;
    U y = i % 5 ? ~a : x;
    for (unsigned j = 0; j < sizeof functions / sizeof functions[0]; ++j) {
      U pair[] = {a+1, i%3 ? (a<<1) : a+1};
      U value = functions[j](x, y, pair);
      fwrite(&value, sizeof value, 1, stdout);
    }
  }
}
"""
    bc, source, obj, exe = [root/name for name in ("test.bc", "main.c", "test.o", "test")]
    sp.run(["llvm-as", "-o", bc], input="\n".join(module), text=True, check=True)
    source.write_text(driver)
    sp.run(["clang", "-O2", "-c", bc, "-o", obj], check=True)

    def execute():
        sp.run(["clang", "-static", "-O2", "-fuse-ld=lld", source, obj, "-o", exe], check=True)
        return sp.check_output(["qemu-x86_64", exe])

    expected = execute()
    for flags in ([], ["--split-guards"]):
        log = sp.check_output(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                              text=True, stderr=sp.STDOUT)
        count = tuple(map(int, re.search(r"(\d+) split guards, (\d+) guarded loads", log).groups()))
        if count != ((31, 60) if flags else (0, 0)):
            raise ValueError(count)
        if execute() != expected or len(expected) != 2048*len(funcs)*8:
            raise ValueError(flags)
    print(f"{2048*len(funcs)} compound predicates matched Clang")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
