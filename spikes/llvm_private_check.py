"""Check private field removal, including byte overlap and a backwards index."""
from pathlib import Path
import re
import subprocess as sp
import tempfile


def test(root):
    version = int(sp.check_output(["llvm-as", "--version"], text=True).split("version ")[1].split(".")[0])
    advance = "nuw " if version >= 19 else ""
    ir = f'''target triple = "x86_64-unknown-linux-gnu"

define i64 @fields(i64 %x, i64 %i) {{
  %obj = alloca [24 x i8], align 8
  store i64 %x, ptr %obj
  %p = getelementptr inbounds i8, ptr %obj, i64 8
  store i64 42, ptr %p
  %q = getelementptr inbounds i8, ptr %p, i64 8
  store i64 %x, ptr %q
  %r = getelementptr inbounds {advance}i64, ptr %p, i64 %i
  %a = load i64, ptr %r
  ret i64 %a
}}

define i64 @backwards(i64 %x, i64 %i) {{
  %obj = alloca [16 x i8], align 8
  store i64 %x, ptr %obj
  %p = getelementptr inbounds i8, ptr %obj, i64 8
  store i64 42, ptr %p
  %r = getelementptr inbounds i64, ptr %p, i64 %i
  %a = load i64, ptr %r
  ret i64 %a
}}

define i64 @overlap(i64 %x) {{
  %obj = alloca [24 x i8], align 8
  store i64 %x, ptr %obj
  %p = getelementptr inbounds i8, ptr %obj, i64 8
  store i64 1234, ptr %p
  %q = getelementptr inbounds i8, ptr %p, i64 8
  store i64 %x, ptr %q
  %r = getelementptr inbounds i8, ptr %obj, i64 7
  %a = load i64, ptr %r, align 1
  ret i64 %a
}}

define void @escape(ptr %dst) {{
  %obj = alloca i64
  store i64 42, ptr %obj
  store ptr %obj, ptr %dst
  ret void
}}
'''
    volatile = ir.split('define i64')[0] + '''define void @visible() {
  %obj = alloca i64
  store volatile i64 7, ptr %obj
  ret void
}
'''
    driver = '''
#include <stdint.h>
#include <stdio.h>
typedef uint64_t U;
extern U fields(U,U), backwards(U,U), overlap(U);
int main(void) {
  U x = 123;
  for (int i = 0; i < 4096; ++i) {
    x = x * 6364136223846793005ULL + 1;
    U a[] = {fields(x, i&1), backwards(x, -(i&1)), overlap(x)};
    fwrite(a, 1, sizeof a, stdout);
  }
}
'''
    source, bc, obj, exe = (root/s for s in ("test.c", "test.bc", "test.o", "test"))
    source.write_text(driver)
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    expected = None
    for mode in ("clang", "default", "private-fields"):
        if mode == "clang":
            sp.run(["clang", "-O2", "-c", bc, "-o", obj], check=True)
        else:
            flags = [] if mode == "default" else ["--private-fields"]
            log = sp.check_output(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                                  stderr=sp.STDOUT, text=True)
            removed = int(re.search(r"(\d+) dead stores", log)[1])
            if removed != (1 + bool(advance) if flags else 0):
                raise ValueError(f"{mode} removed {removed} stores")
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", source, obj, "-o", exe], check=True)
        data = sp.check_output(["qemu-x86_64", exe])
        if expected is None:
            expected = data
        if data != expected or len(data) != 4096*24:
            raise ValueError(mode)
    sp.run(["llvm-as", "-o", bc], input=volatile, text=True, check=True)
    result = sp.run(["build/llvm-object", "--private-fields", "tools/llvm_covers.json", bc, obj],
                    capture_output=True, text=True)
    if result.returncode != 1 or "unsupported ordered store" not in result.stderr:
        raise ValueError("volatile store must still fail closed")
    print("4096 private field inputs matched Clang with and without store removal")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp))
