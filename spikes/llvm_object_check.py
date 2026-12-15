"""Exercise the optional LLVM 23 object backend without third-party source trees."""

import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import tempfile

IR = """
@table = internal constant [3 x i64] [i64 17, i64 23, i64 29]
@entry = internal global ptr @combine
define internal i64 @combine(i64 %a, i64 %b, i64 %c, i64 %d, i64 %e, i64 %f, i64 %g, i64 %h, i64 %i) {
  %q = sdiv i64 %a, %b
  %r = srem i64 %a, %b
  %t = xor i64 %q, %r
  %u = add i64 %t, %i
  ret i64 %u
}
define i64 @pair(i64 %x, i64 %y, i64 %k, ptr %buf, i64 %n) {
  %q = udiv i64 %x, %y
  %a = shl i64 %q, %k
  %b = ashr i64 %x, %k
  %r = urem i64 %x, %y
  %c = lshr i64 %r, %k
  %idx = trunc i64 %n to i32
  %ptr = getelementptr i64, ptr %buf, i32 %idx
  store i64 %r, ptr %ptr
  %u = add i64 %a, %b
  %v = xor i64 %u, %c
  %lt = icmp ult i64 %x, %y
  %eq = icmp eq i64 %k, 7
  %test = select i1 %lt, i1 true, i1 %eq
  br i1 %test, label %yes, label %no
yes:
  ret i64 %v
no:
  ret i64 %q
}
define i64 @probe(i64 %x, i64 %y, ptr %out, i64 %n) {
start:
  %p = getelementptr [3 x i64], ptr @table, i64 0, i64 %n
  %k = load i64, ptr %p
  %f = load ptr, ptr @entry
  %v = call i64 %f(i64 %x, i64 %y, i64 2, i64 3, i64 4, i64 5, i64 6, i64 7, i64 %k)
  store i64 %v, ptr %out
  br label %loop
loop:
  %a = phi i64 [ %x, %start ], [ %b, %again ]
  %b = phi i64 [ %y, %start ], [ %a, %again ]
  %count = phi i64 [ %n, %start ], [ %next, %again ]
  %done = icmp eq i64 %count, 0
  br i1 %done, label %exit, label %again
again:
  %next = sub i64 %count, 1
  br label %loop
exit:
  ret i64 %a
}
"""
DRIVER = """
typedef unsigned long U;
#include "linux.h"
extern U pair(U,U,U,U*,U);
extern U probe(long,long,U*,U);
int main(void) {
  const U table[3] = {17,23,29};
  for(int i=0;i<4096;i++) {
    long x = i < 4 ? (-9223372036854775807L-1) : (long)random64();
    long y = i < 4 ? i+1 : (long)random64();
    if(!y || y==-1)y=3;
    U got=0, n=i%3;
    U k=i%64, a=x, b=y, buf[3]={0};
    U expected=a<b || k==7 ? (((a/b)<<k)+(x>>k))^((a%b)>>k) : a/b;
    if(pair(a,b,k,buf,n)!=expected || buf[n]!=a%b)return 4;
    U v=probe(x,y,&got,n);
    if(got!=(((U)(x/y)^(U)(x%y))+table[n]) || v!=(U)(n&1?y:x))return 1;
  }
  return 0;
}
"""


# Delay the branch across a clobbering call. Its operands must stay live.
PREDICATES = "eq ne ugt uge ult ule sgt sge slt sle".split()
IR += "declare i64 @barrier(i64)\n"
DRIVER += "long barrier(long x) { return x+7; }\n"
for pred, op in zip(PREDICATES, ["==", "!=", ">", ">=", "<", "<="] + [">", ">=", "<", "<="]):
    IR += f"""
define i64 @test_{pred}(i32 %a, i32 %b, i64 %seed) {{
  %cond = icmp {pred} i32 %a, %b
  %v = call i64 @barrier(i64 %seed)
  br i1 %cond, label %yes, label %no
yes:
  %t = add i64 %v, 1
  ret i64 %t
no:
  ret i64 %v
}}
"""
    ty = "int" if pred.startswith("s") else "unsigned"
    DRIVER = DRIVER.replace(
        "    U got=",
        f"""    extern U test_{pred}(int,int,U);
    if(test_{pred}(x,y,i)!=i+7+(({ty})x {op} ({ty})y))return 2;
    if(test_{pred}(x,x,i)!=i+7+({int('=' in op and op != '!=')}))return 3;
    U got=""",
    )


# Exercise every generated row, including high-half products, and an
# unseen divisor that must continue to use the ordinary lowering.
forms = re.findall(r"\{(\d+), (\d+)ULL,", Path("tools/llvm_strength.h").read_text())
assert forms
checks = []
for width, divisor in forms + [("64", "997")]:
    name = f"div_{width}_{divisor}"
    ty = "i" + width
    start = "%a = trunc i64 %input to " + ty if width != "64" else "%a = add i64 %input, 0"
    extend = "zext " + ty + " %{} to i64" if width != "64" else "add i64 %{}, 0"
    IR += f"""
define i64 @{name}(i64 %input, ptr %out) {{
  {start}
  %q = udiv {ty} %a, {divisor}
  %wide = {extend.format("q")}
  %r = urem {ty} %a, {divisor}
  %rest = {extend.format("r")}
  store i64 %rest, ptr %out
  ret i64 %wide
}}
"""
    checks.append(f"""
    extern U {name}(U,U*);
    if(!verify({name},{divisor},~0UL >> (64-{width}))) return 5;
""")
IR += """
declare void @llvm.memcpy.p0.p0.i64(ptr, ptr, i64, i1 immarg)
define void @copy31(ptr %dst, ptr %src) {
  call void @llvm.memcpy.p0.p0.i64(ptr %dst, ptr %src, i64 31, i1 false)
  ret void
}
define i64 @address(ptr %base,i64 %x) {
  %a = add i64 %x, 7
  %b = sub i64 %x, 9
  %c = mul i64 %x, 4
  %d = shl i64 %x, 1
  %p = getelementptr i32, ptr %base, i64 %a
  %q = getelementptr i8, ptr %base, i64 %b
  %r = getelementptr i16, ptr %base, i64 %c
  %s = getelementptr i64, ptr %base, i64 %d
  %v0 = ptrtoint ptr %p to i64
  %v1 = ptrtoint ptr %q to i64
  %v2 = ptrtoint ptr %r to i64
  %v3 = ptrtoint ptr %s to i64
  %m = xor i64 %v0,%v1
  %n = xor i64 %v2,%v3
  %z = xor i64 %m,%n
  ret i64 %z
}
"""
DRIVER = DRIVER.replace(
    "int main(void) {",
    """
extern U address(U*,U);
extern void copy31(unsigned char*, unsigned char*);
static int verify(U (*fn)(U,U*),U d,U mask){
  U inputs[]={0,1,d-1,d,d+1,mask-1,mask,mask-mask%d,mask-mask%d-1};
  for(unsigned i=0;i<512;i++){
    U x=(i<9?inputs[i]:i<265?i-9:random64())&mask,r=0;
    if(fn(x,&r)!=x/d || r!=x%d)return 0;
  }
  return 1;
}
int main(void) {
  unsigned char src[34], dst[34];
  for(int i=0;i<34;i++){src[i]=(unsigned char)(i+1);dst[i]=0;}
  copy31(dst+1,src+2);
  for(int i=0;i<34;i++)if(dst[i]!=(i>0 && i<=31?i+2:0))return 7;
""" + "".join(checks),
).replace(
    "    U v=probe",
    """
    U base=(U)buf;
    if(address(buf,a)!=((base+4*(a+7))^(base+a-9)^(base+8*a)^(base+16*a)))return 6;
    U v=probe""",
)


IR += """
define i64 @walk(ptr %p, i64 %n, i64 %stride) {
entry:
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %body]
  %left = phi i64 [%n, %entry], [%dec, %body]
  %sum = phi i64 [0, %entry], [%total, %body]
  %fixed = getelementptr i64, ptr %p, i64 %stride
  %bias = load i64, ptr %fixed
  %stop = icmp eq i64 %left, 0
  br i1 %stop, label %exit, label %body
body:
  %index = add i64 %stride, %i
  %a = getelementptr i64, ptr %p, i64 %index
  %v = load i64, ptr %a
  %t = add i64 %v, %bias
  %total = add i64 %sum, %t
  %next = add i64 %i, 2
  %dec = sub i64 %left, 1
  br label %loop
exit:
  ret i64 %sum
}
define i64 @reverse_walk(ptr %p, i64 %n) {
entry:
  br label %loop
loop:
  %i = phi i64 [6, %entry], [%next, %body]
  %left = phi i64 [%n, %entry], [%dec, %body]
  %sum = phi i64 [0, %entry], [%total, %body]
  %stop = icmp eq i64 %left, 0
  br i1 %stop, label %exit, label %body
body:
  %a = getelementptr i64, ptr %p, i64 %i
  %v = load i64, ptr %a
  %total = add i64 %sum, %v
  %next = sub i64 %i, 2
  %dec = sub i64 %left, 1
  br label %loop
exit:
  ret i64 %sum
}
define i64 @memory(ptr %p, ptr %q, i64 %x) {
  %a = load i64, ptr %p, align 1
  %adj = getelementptr i8, ptr %p, i64 8
  store i64 %x, ptr %adj, align 1
  br label %readback
readback:
  %b = load i64, ptr %p, align 1
  %c = load i64, ptr %adj, align 1
  store i64 7, ptr %q, align 1
  %d = load i64, ptr %p, align 1
  %e = load i64, ptr %adj, align 1
  %ab = add i64 %a, %b
  %abc = add i64 %ab, %c
  %abcd = add i64 %abc, %d
  %result = add i64 %abcd, %e
  ret i64 %result
}
define i64 @changing(ptr %p, ptr %q) {
entry:
  br label %loop
loop:
  %i = phi i64 [0,%entry], [%next,%loop]
  %v = load i64, ptr %p
  %next = add i64 %i, 1
  store i64 %next, ptr %q
  %stop = icmp eq i64 %next, 4
  br i1 %stop, label %exit, label %loop
exit:
  ret i64 %v
}
define i64 @test_byte(ptr %p, i64 %i, i8 %v) {
  %a = getelementptr i8, ptr %p, i64 %i
  %b = load i8, ptr %a
  %lt = icmp slt i8 %v, %b
  br i1 %lt, label %yes, label %no
yes:
  ret i64 1
no:
  ret i64 0
}
"""
DRIVER = DRIVER.replace(
    "    U base=(U)buf;",
    """
    extern U walk(U*,U,U), reverse_walk(U*,U), memory(U*,void*,U);
    extern U changing(U*,U*);
    extern U test_byte(void*,U,signed char);
    U data[8]={a,b,11,13,17,19,23,29};
    U f=0,r=0;
    for(U j=0;j<=4;j++){
      if(walk(data,j,1)!=f || reverse_walk(j?data:0,j)!=r)return 8;
      if(j<4){f+=data[j*2+1]+b;r+=data[6-j*2];}
    }
    if(test_byte(data,i%8,b)!=((signed char)b<((signed char*)data)[i%8]))return 9;
    U gotmem=memory(data,((unsigned char*)data)+(i%3)*4,b);
    if(gotmem!=a+a+b+data[0]+data[1])return 10;
    if(changing(data,data)!=3 || changing(data,data+1)!=4)return 11;
    U base=(U)buf;""",
)


# Test both operand orders, including a subtraction that must stay separate.
for bits, ctype in [(32, "unsigned"), (64, "U")]:
    for op, token in zip("add sub mul and or xor".split(), "+-*&|^"):
        for side in range(2):
            name = f"mem_{bits}_{op}_{side}"
            lhs, rhs = ("%v", "%x") if side == 0 else ("%x", "%v")
            a, b = ("m", "y0") if side == 0 else ("y0", "m")
            IR += f"""
define i{bits} @{name}(ptr %p, i64 %i, i{bits} %x) {{
  %addr = getelementptr i{bits}, ptr %p, i64 %i
  %v = load i{bits}, ptr %addr
  %r = {op} i{bits} {lhs}, {rhs}
  ret i{bits} %r
}}
"""
            DRIVER = DRIVER.replace(
                "    U base=(U)buf;",
                f"""
    {{
      extern {ctype} {name}({ctype}*,U,{ctype});
      {ctype} cells[3]={{a,b,~a}},m=cells[n],y0=b;
      if({name}(cells,n,y0)!=({a}{token}{b}))return 12;
    }}
    U base=(U)buf;""",
            )

# More live arguments than any register bank. Use one scaled address for
# a load and a narrowing store while the remaining arguments are live.
params = ", ".join(f"i64 %x{j}" for j in range(30))
IR += f"""
define i64 @pressure({params}, ptr %p, i64 %idx) {{
  %a = getelementptr i16, ptr %p, i64 %idx
  %val = load i16, ptr %a
  %lo = trunc i64 %x0 to i16
  store i16 %lo, ptr %a
  %s0 = zext i16 %val to i64
"""
for j in range(1, 30):
    IR += f"  %s{j} = add i64 %s{j-1}, %x{j}\n"
IR += "  ret i64 %s29\n}\n"
DRIVER = DRIVER.replace(
    "    U base=(U)buf;",
    f"""
    extern U pressure({"U," * 30}unsigned short*,U);
    unsigned short cells[3]={{a,b,~a}};
    U sum=cells[n]+29*b+435;
    if(pressure(a,{",".join(f"b+{j}" for j in range(1,30))},cells,n)!=sum ||
       cells[n]!=(unsigned short)a)return 13;
    U base=(U)buf;""",
)


# Twelve live inputs cross a call. Keep each original stack home usable
# after the loop, even when the loop reads a register copy.
IR += f"""
define i64 @carry({", ".join(f"i64 %x{j}" for j in range(12))}, i64 %n) {{
entry:
  %seed = call i64 @barrier(i64 0)
  br label %loop
exit:
  %result = xor i64 %v12, %x11
  ret i64 %result
loop:
  %count = phi i64 [%n,%entry], [%dec,%loop]
  %v0 = phi i64 [%seed,%entry], [%v12,%loop]
"""
for j in range(12):
    IR += f"  %v{j+1} = add i64 %v{j}, %x{j}\n"
IR += """
  %dec = sub i64 %count, 1
  %done = icmp eq i64 %dec, 0
  br i1 %done, label %exit, label %loop
}
"""
DRIVER = DRIVER.replace(
    "    U base=(U)buf;",
    f"""
    extern U carry({"U,"*12}U);
    if(carry({",".join(f"a+{j}" for j in range(12))},n+1)!=
       ((7+(n+1)*(12*a+66))^(a+11)))return 14;
    U base=(U)buf;""",
)


# Both outcomes and operand orders of a short-circuit latch.
for side in (0, 1):
    for bit in (0, 1):
        name = f"choice{side}{bit}"
        arms = f"{bit}, i1 %b" if side == 0 else f"%b, i1 {bit}"
        IR += f"""
define i64 @{name}(i64 %x,i64 %y) {{
entry:
  %a = icmp ult i64 %x, %y
  %b = icmp slt i64 %x, %y
  %s = select i1 %a, i1 {arms}
  br i1 %s, label %yes, label %no
no:
  ret i64 0
yes:
  ret i64 1
}}
"""
        DRIVER = DRIVER.replace(
            "    U base=(U)buf;",
            f"""
    extern U {name}(U,U);
    if({name}(a,b)!=((a<b)=={1-side}?{bit}:(x<y)))return 15;
    U base=(U)buf;""",
        )

IR += """
define i64 @advance(ptr %p, i64 %x) {
entry:
  br label %loop
loop:
  %i = phi i64 [0,%entry], [%next,%loop]
  %prev = phi i64 [%x,%entry], [%result,%loop]
  %addr = getelementptr i64, ptr %p, i64 %i
  %a = load i64, ptr %addr
  %adj = getelementptr i64, ptr %addr, i64 1
  %b = load i64, ptr %adj
  %next = add i64 %i, 2
  %end = getelementptr i64, ptr %p, i64 %next
  %c = load i64, ptr %end
  %ab = add i64 %a, %b
  %abc = add i64 %ab, %c
  %result = add i64 %prev, %abc
  %ok = icmp ne i64 %a, 0
  %limit = icmp ult i64 %i, 4
  %more = select i1 %ok, i1 %limit, i1 false
  br i1 %more, label %loop, label %exit
exit:
  ret i64 %result
}
"""
DRIVER = DRIVER.replace(
    "    U base=(U)buf;",
    """
    extern U advance(U*,U);
    U values[]={a,b,11,12,13,14,15};
    if(advance(values,b)!=b+a+b+11+(a?11+12+13+13+14+15:0))return 16;
    values[0]=0;
    if(advance(values,b)!=b+b+11)return 17;
    U base=(U)buf;""",
)
# Unsigned comparisons that would be wrong after an unchecked wrap,
# plus exact equality and inequality across the modular boundary.
for j, (pred, op, seed, step, bound, want) in enumerate(
    (
        ("ult", "add", -1, 1, 1, 0),
        ("ule", "add", 0, 2, 4, 8),
        ("ult", "add", 0, 2, 4, 6),
        ("eq", "add", -1, 1, -1, 1),
        ("ne", "add", -1, 1, 0, 1),
        ("eq", "sub", 0, 1, 0, -2),
        ("ne", "sub", 0, 1, -1, -2),
    )
):
    IR += f"""
define i64 @boundary{j}() {{
entry:
  br label %loop
loop:
  %i = phi i64 [{seed},%entry], [%next,%loop]
  %next = {op} i64 %i, {step}
  %more = icmp {pred} i64 %i, {bound}
  br i1 %more, label %loop, label %exit
exit:
  ret i64 %next
}}
"""
    DRIVER = DRIVER.replace(
        "    U base=(U)buf;",
        f"""
    extern U boundary{j}(void);
    if(boundary{j}()!=(U)({want}))return 18;
    U base=(U)buf;""",
    )


def check(cpu, root):
    triple = cpu + "-unknown-linux-gnu"
    cc = ["clang", "--target=" + triple, "-ffreestanding", "-fno-stack-protector", "-fno-pic"]
    (root / "main.c").write_text(DRIVER)
    sp.check_call(
        [*cc, "-Ibenchmarks/meaning", "-O2", "-c", root / "main.c", "-o", root / "main.o"]
    )
    # Use the same target data layout as Clang.
    meta = sp.check_output([*cc, "-S", "-emit-llvm", "-xc", "-", "-o", "-"], input="", text=True)
    header = "".join(s + "\n" for s in meta.splitlines() if s.startswith("target "))
    for legal, body in [(False, "define double @fp(double %x) { ret double %x }"), (True, IR)]:
        sp.run(["llvm-as", "-o", root / "probe.bc"], input=header + body, text=True, check=True)
        obj = root / ("probe.o" if legal else "bad.o")
        cmd = ["build/llvm-object", "tools/llvm_covers.json", root / "probe.bc", obj]
        env = dict(os.environ, PATH="")
        result = sp.run(cmd, env=env, stderr=sp.PIPE, text=True)
        if legal:
            assert result.returncode == 0, result.stderr
            assert f" {2*len(forms)} reductions," in result.stderr, result.stderr
            for kind in (
                "hoists",
                "recurrences",
                "shared loads",
                "forwarded",
                "invariant loads",
                "split bases",
                "shared bases",
                "coalesced",
                "decisions",
                "latch tests",
                "shared steps",
                "narrow stores",
            ):
                assert re.search(r"[1-9]\d* " + kind, result.stderr), result.stderr
            if cpu == "x86_64":
                for kind in ("load ops", "spill ops", "promotions"):
                    assert re.search(r"[1-9]\d* " + kind, result.stderr), result.stderr
                assert "1 memory compares" in result.stderr, result.stderr
            if cpu != "riscv64":
                assert re.search(r"[1-9]\d* indexed", result.stderr), result.stderr
            first = obj.read_bytes()
            second = root / "again.o"
            sp.check_call([*cmd, root / "probe.bc", second], env=env)
            assert first == obj.read_bytes() == second.read_bytes()
            # Cross the eight-result window with one more job.
            paths = [root / f"window-{j}.o" for j in range(9)]
            batch = [arg for path in paths for arg in (cmd[2], path)]
            sp.check_call([*cmd[:2], *batch], env=env, stderr=sp.DEVNULL)
            assert all(path.read_bytes() == first for path in paths)
            # Failed siblings never publish a partial or later object.
            missing = root / "missing.bc"
            output = root / "after.o"
            prefix = root / "prefix.o"
            failed = sp.run([*cmd[:3], prefix, missing, output], env=env, capture_output=True)
            assert failed.returncode == 1 and prefix.read_bytes() == first and not output.exists()
            failed = sp.run(
                [*cmd[:2], missing, output, cmd[2], output], env=env, capture_output=True
            )
            assert failed.returncode == 1 and not output.exists()
        else:
            assert result.returncode == 1 and not obj.exists()
    sp.check_call(
        ["ld.lld", "-static", "--no-relax", root / "main.o", root / "probe.o", "-o", root / "test"]
    )
    runner = (
        []
        if cpu == platform.machine()
        else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
    )
    sp.check_call([*runner, root / "test"], timeout=30)
    print(cpu, "4096 object checks passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for cpu in ("x86_64", "aarch64", "riscv64"):
            check(cpu, Path(tmp))
