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
    # Both arms update a private slot. An external write on either path
    # prevents motion, as does a load from the slot itself.
    for name, base, write in (("delay", "%p", ""), ("local", "%obj", ""),
                              ("alias", "%p", "store i32 99, ptr %addr, align 4")):
        ir += f'''define i64 @{name}(ptr %p, i64 %x) {{
entry:
  %obj = alloca i64, align 8
  store i64 %x, ptr %obj
  %addr = getelementptr inbounds i8, ptr {base}, i64 4
  %v = load i32, ptr %addr, align 4
  %w = zext i32 %v to i64
  %k = icmp ult i64 %x, 9223372036854775808
  br i1 %k, label %a, label %b
a:
  store i64 11, ptr %obj
  br label %join
b:
  {write}
  store i64 23, ptr %obj
  br label %join
join:
  %other = load i64, ptr %obj
  %out = add i64 %w, %other
  ret i64 %out
}}
'''
    ir += '''define i64 @repeat(ptr %p, i64 %n) {
entry:
  %obj = alloca i64
  store i64 0, ptr %obj
  %v = load i64, ptr %p
  br label %loop
loop:
  %i = phi i64 [ %n, %entry ], [ %next, %loop ]
  %old = load i64, ptr %obj
  %sum = add i64 %old, %v
  store i64 %sum, ptr %obj
  %next = sub i64 %i, 1
  %again = icmp ne i64 %next, 0
  br i1 %again, label %loop, label %exit
exit:
  ret i64 %sum
}
'''
    driver = '''
#include <stdint.h>
#include <stdio.h>
typedef uint64_t U;
extern U fields(U,U), backwards(U,U), overlap(U);
extern U delay(U*,U), local(U*,U), alias(U*,U), repeat(U*,U);
int main(void) {
  U x = 123;
  for (int i = 0; i < 4096; ++i) {
    x = x * 6364136223846793005ULL + 1;
    U p = x;
    U a[] = {fields(x, i&1), backwards(x, -(i&1)), overlap(x),
             delay(&p,x), local(&p,x), repeat(&p,(i&3)+1), 0};
    a[6] = alias(&p,x);
    fwrite(a, 1, sizeof a, stdout);
  }
}
'''
    source, bc, obj, exe = (root/s for s in ("test.c", "test.bc", "test.o", "test"))
    source.write_text(driver)
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    expected = None
    for mode in ("clang", "default", "private-fields", "delay-reads"):
        if mode == "clang":
            sp.run(["clang", "-O2", "-c", bc, "-o", obj], check=True)
        else:
            flags = [] if mode == "default" else ["--"+mode]
            log = sp.check_output(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                                  stderr=sp.STDOUT, text=True)
            removed = int(re.search(r"(\d+) dead stores", log)[1])
            delayed = int(re.search(r"(\d+) delayed reads", log)[1])
            if delayed != int(mode == "delay-reads"):
                raise ValueError(f"{mode} delayed {delayed} reads")
            if removed != (1 + bool(advance) if flags else 0):
                raise ValueError(f"{mode} removed {removed} stores")
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", source, obj, "-o", exe], check=True)
        data = sp.check_output(["qemu-x86_64", exe])
        if expected is None:
            expected = data
        if data != expected or len(data) != 4096*56:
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
