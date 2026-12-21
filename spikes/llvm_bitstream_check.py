"""Exercise the x86 feature gate, both outputs, high count bits and table guards."""
from pathlib import Path
import re
import subprocess as sp
import tempfile


def module(features):
    masks = ", ".join(f"i32 {(1<<i)-1}" for i in range(32))
    bad = masks.replace("i32 127,", "i32 126,")
    text = f'''target triple = "x86_64-pc-linux-gnu"
@table = internal constant [32 x i32] [{masks}]
@bad = internal constant [32 x i32] [{bad}]
@writable = internal global [32 x i32] [{masks}]
'''
    for w in (32, 64):
        # Retain the narrow stores and observe the high halves separately.
        wide = ""
        if w == 32:
            for i, name in enumerate(("low", "tail", "left", "sign")):
                wide += f"  %wide{i} = zext i32 %{name} to i64\n"
                wide += f"  %addr{i} = getelementptr i64, ptr %extra, i64 {i}\n"
                wide += f"  store i64 %wide{i}, ptr %addr{i}\n"
        text += f'''define void @split{w}(i{w} %v, i{w} %k, ptr %out{", ptr %extra" if w == 32 else ""}) #0 {{
  %n = and i{w} %k, {w-1}
  %s = shl i{w} -1, %n
  %m = xor i{w} %s, -1
  %low = and i{w} {"%m, %v" if w == 32 else "%v, %m"}
  %tail = lshr i{w} %v, %n
  %left = shl i{w} %v, %n
  %sign = ashr i{w} %v, %n
  %p = getelementptr i{w}, ptr %out, i64 1
  %q = getelementptr i{w}, ptr %out, i64 2
  %r = getelementptr i{w}, ptr %out, i64 3
  store i{w} %low, ptr %out
  store i{w} %tail, ptr %p
  store i{w} %left, ptr %q
  store i{w} %sign, ptr %r
{wide}  ret void
}}
'''
    for name in ("table", "bad", "writable", "unbounded", "left"):
        attr = "" if name == "unbounded" else "inbounds "
        base = "table" if name in ("unbounded", "left") else name
        text += f'''define i64 @read_{name}(i64 %v, i64 %k) #0 {{
  %p = getelementptr {attr}[4 x i8], ptr @{base}, i64 %k
  %m = load i32, ptr %p
  %wide = zext i32 %m to i64
  %lo = and i64 {"%wide, %v" if name != "table" else "%v, %wide"}
  %rest = lshr i64 %v, %k
  %sum = add i64 %rest, %lo
  ret i64 %sum
}}
'''
    text += '''define void @counts(i64 %x, i32 %n, ptr %out) #0 {
  %a = sub i32 64, %n
  %b = and i32 %a, 63
  %c = zext i32 %b to i64
  %v0 = lshr i64 %x, %c
  %lo = trunc i64 %x to i32
  %d = add i32 %n, 31
  %e = and i32 %d, 31
  %v1 = shl i32 %lo, %e
  %f = xor i32 %n, 63
  %g = zext i32 %f to i64
  %h = and i64 %g, 63
  %v2 = ashr i64 %x, %h
  %i = and i32 %n, 31
  %j = add i32 %i, 1
  %k = sub i32 32, %j
  %m = shl i32 1, %k
  %mask = sub i32 %m, 1
  %v3 = and i32 %lo, %mask
  %r = sub i32 0, %n
  %wide = zext i32 %r to i64
  %s = and i64 %wide, 63
  %v4 = lshr i64 %x, %s
  %p1 = getelementptr i64, ptr %out, i64 1
  %p2 = getelementptr i64, ptr %out, i64 2
  %p3 = getelementptr i64, ptr %out, i64 3
  %p4 = getelementptr i64, ptr %out, i64 4
  %p5 = getelementptr i64, ptr %out, i64 5
  %w1 = zext i32 %v1 to i64
  %w3 = zext i32 %v3 to i64
  store i64 %v0, ptr %out
  store i64 %w1, ptr %p1
  store i64 %v2, ptr %p2
  store i64 %w3, ptr %p3
  store i64 %v4, ptr %p4
  store i64 %wide, ptr %p5
  ret void
}
'''
    return text + f'attributes #0 = {{ "target-features"="{features}" }}\n'


DRIVER = """
#include <stdio.h>
#include <stdint.h>
typedef uint64_t U;
extern void counts(U,unsigned,U*);
extern void split32(unsigned,unsigned,unsigned*,U*);
extern void split64(U,U,U*);
extern U read_left(U,U), read_table(U,U), read_bad(U,U), read_writable(U,U), read_unbounded(U,U);
int main(void) {
  U v = 1;
  for (unsigned i=0; i<4096; ++i) {
    v = v*6364136223846793005ULL+1;
    U x = i<64 ? 0 : i<128 ? ~0ULL : v;
    U k = (v & ~63ULL) | (i & 63);
    unsigned a[4];
    U extra[4], b[4], n = k & 31;
    split32(x,k,a,extra);
    split64(x,k,b);
    U c[] = {read_table(x,n), read_bad(x,n), read_writable(x,n), read_unbounded(x,n), read_left(x,n)};
    U d[6];
    counts(x,k,d);
    fwrite(d,1,sizeof d,stdout);
    fwrite(a,1,sizeof a,stdout);
    fwrite(extra,1,sizeof extra,stdout);
    fwrite(b,1,sizeof b,stdout);
    fwrite(c,1,sizeof c,stdout);
  }
}
"""


def check(root):
    source, bc, obj, exe = (root/s for s in ("test.c", "test.bc", "test.o", "test"))
    source.write_text(DRIVER)
    expected = None
    for features in ("-bmi2", "+bmi2"):
        sp.run(["llvm-as", "-o", bc], input=module(features), text=True, check=True)
        for mode in ("clang", "default", "bit-shifts", "bit-fields", "bit-priority", "bitstream", "spills"):
            if mode == "clang":
                sp.run(["clang", "-O2", "-c", bc, "-o", obj], check=True)
            else:
                flags = [] if mode == "default" else ["--"+mode]
                if mode == "spills":
                    flags = ["--loop-spills", "--bitstream"]
                log = sp.check_output(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                                      stderr=sp.STDOUT, text=True)
                enabled = features == "+bmi2" and bool(flags)
                fields = enabled and mode != "bit-shifts"
                unary = int(re.search(r"(\d+) unary counts", log)[1])
                if unary != (3 if enabled and mode in ("bitstream", "spills") else 0):
                    raise ValueError((features, mode, unary))
                hits = [int(re.search(r"(\d+) bit "+key, log)[1])
                        for key in ("shifts", "fields", "tables", "pairs")]
                if (bool(hits[0]) != enabled or hits[1:3] != ([5,2] if fields else [0,0]) or
                        bool(hits[3]) != (fields and mode in ("bitstream", "bit-priority", "spills"))):
                    raise ValueError(hits)
            sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", source, obj, "-o", exe], check=True)
            data = sp.check_output(["qemu-x86_64", "-cpu", "max", exe])
            if expected is None:
                expected = data
            if data != expected or len(data) != 4096*168:
                raise ValueError((features, mode))
    print("4096 bitstream inputs matched Clang in all modes with and without BMI2")


def check_intrinsic(root):
    """The explicit BMI2 intrinsic uses an eight-bit index, including out-of-range counts."""
    bc, obj, exe = (root/s for s in ("intrinsic.bc", "intrinsic.o", "intrinsic"))
    ir = '''target triple = "x86_64-pc-linux-gnu"
declare i64 @llvm.x86.bmi.bzhi.64(i64, i64)
declare i32 @llvm.x86.bmi.bzhi.32(i32, i32)
define i64 @field64(i64 %x, i64 %n) #0 {
    %y = call i64 @llvm.x86.bmi.bzhi.64(i64 %x, i64 %n)
    ret i64 %y
}
define i64 @field32(i32 %x, i32 %n) #0 {
    %y = call i32 @llvm.x86.bmi.bzhi.32(i32 %x, i32 %n)
    %z = zext i32 %y to i64
    ret i64 %z
}
attributes #0 = { "target-features"="+bmi2" }
'''
    source = root / "intrinsic.c"
    source.write_text("""
#include <stdint.h>
extern uint64_t field64(uint64_t, uint64_t);
extern uint64_t field32(uint32_t, uint32_t);
int main(void) {
    uint64_t x = 0;
    for (unsigned i = 0; i < 4096; i++) {
        x = x * UINT64_C(6364136223846793005) + 1;
        unsigned n = i & 255;
        uint64_t k = (i < 256 ? 0 : (~x & ~UINT64_C(255))) | n;
        uint64_t want = n >= 64 ? x : (x & ((UINT64_C(1) << n) - 1));
        if (field64(x, k) != want || field32(x, k) != (uint32_t)want)
            return 1;
    }
    return 0;
}
""")
    for features in ("-bmi2", "+bmi2,-bmi2", "+bmi2"):
        sp.run(["llvm-as", "-o", bc], input=ir.replace("+bmi2", features), text=True, check=True)
        for flags in ([], ["--bit-shifts"], ["--bit-fields"], ["--bit-priority"],
                      ["--bitstream"], ["--loop-spills", "--bitstream"]):
            job = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                         capture_output=True, text=True)
            if features != "+bmi2" or not flags or "--bit-shifts" in flags:
                if job.returncode == 0 or "unsupported intrinsic" not in job.stderr:
                    raise ValueError((features, flags, job.stderr))
                continue
            if job.returncode or " 2 bit fields," not in job.stderr:
                raise ValueError(job.stderr)
            sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", source, obj, "-o", exe], check=True)
            sp.run(["qemu-x86_64", "-cpu", "max", exe], check=True, timeout=30)
    print("4096 explicit BZHI inputs matched at both widths")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
        check_intrinsic(Path(tmp))
