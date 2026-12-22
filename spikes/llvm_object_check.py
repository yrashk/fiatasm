"""Exercise the optional LLVM 23 object backend without third-party source trees."""

import os
from pathlib import Path
import platform
import random
import re
import shutil
import subprocess as sp
import tempfile

CAST_JOIN = """
define i64 @cast_join(i64 %x, i64 %k) {
entry:
  %ptr = inttoptr i64 %x to ptr
  %low = ptrtoint ptr %ptr to i8
  %mid = zext i8 %low to i32
  %wide = zext i32 %mid to i64
  %bits = ptrtoint ptr %ptr to i64
  %flag = trunc i64 %k to i1
  br i1 %flag, label %left, label %right
left:
  %a = call i64 @barrier(i64 %k)
  br label %join
right:
  %b = sub i64 %k, 1
  br label %join
join:
  %seed = phi i64 [ %wide, %left ], [ %bits, %right ]
  %extra = phi i64 [ %a, %left ], [ %b, %right ]
  br label %loop
loop:
  %i = phi i64 [ 0, %join ], [ %next, %loop ]
  %acc = phi i64 [ %seed, %join ], [ %again, %loop ]
  %sum = add i64 %acc, %extra
  %tmp = inttoptr i64 %sum to ptr
  %again = ptrtoint ptr %tmp to i64
  %next = add i64 %i, 1
  %test = icmp ult i64 %i, 2
  br i1 %test, label %loop, label %exit
exit:
  %signed = sext i8 %low to i64
  %shift = lshr i64 %again, %k
  %count = trunc i64 %k to i32
  %amount = and i32 %count, 31
  %small = lshr i32 %mid, %amount
  %zero = zext i32 %small to i64
  %mix = xor i64 %shift, %signed
  %r = add i64 %mix, %zero
  ret i64 %r
}
"""
SHIFT_COUNTS = """
define i64 @counts(i64 %x, i64 %n) {
  %k = and i64 %n, 63
  %a = shl i64 %x, %k
  %b = lshr i64 %x, %k
  %c = ashr i64 %x, %k
  %d = shl i64 %k, %k
  %ab = xor i64 %a, %b
  %cd = add i64 %c, %d
  %r = add i64 %ab, %cd
  ret i64 %r
}
define i64 @conflict(i64 %x, i64 %n) {
  %k = and i64 %n, 63
  %other = xor i64 %k, 63
  %a = lshr i64 %x, %k
  %b = shl i64 %a, %other
  %r = shl i64 %b, %k
  ret i64 %r
}
define i64 @crosscall(i64 %x, i64 %n) {
  %k = and i64 %n, 63
  %a = shl i64 %x, %k
  %safe = and i64 %a, 2147483647
  %b = call i64 @barrier(i64 %safe)
  %r = lshr i64 %b, %k
  ret i64 %r
}
define i64 @arms(i64 %x, i64 %n) {
  %k = and i64 %n, 63
  %c = trunc i64 %x to i1
  br i1 %c, label %yes, label %no
yes:
  %a = shl i64 %x, %k
  br label %join
no:
  %b = lshr i64 %x, %k
  br label %join
join:
  %r = phi i64 [ %a, %yes ], [ %b, %no ]
  ret i64 %r
}
"""
# The multiply can change destination, but the destructive shift must
# follow it to preserve the existing tie. Keep the loop result live.
CHAIN = """
define i64 @region(i64 %x, i64 %n) {
entry:
  br label %loop
loop:
  %v = phi i64 [ %x, %entry ], [ %out, %loop ]
  %i = phi i64 [ 0, %entry ], [ %next, %loop ]
  %t0 = xor i64 %i, %x
  %mask = xor i64 %t0, 19
  %diff = sub i64 %mask, %t0
  %product = mul i64 %diff, 9
  %shifted = lshr i64 %product, 11
  %out = xor i64 %v, %shifted
  %next = add i64 %i, 1
  %more = icmp ult i64 %next, %n
  br i1 %more, label %loop, label %exit
exit:
  ret i64 %out
}
"""
# Verify the value and the neighboring bytes after each access size.
ORDERED = ""
order_calls = ""
for bits in (8, 16, 32, 64):
    ty = f"i{bits}"
    size = bits // 8
    narrow = f"%v = trunc i64 %x to {ty}" if bits < 64 else "%v = add i64 %x, 0"
    widen = f"%r = zext {ty} %b to i64" if bits < 64 else "%r = add i64 %b, 0"
    ORDERED += f"""
define i64 @ordered{bits}(ptr %p, i64 %x) {{
  {narrow}
  store volatile {ty} %v, ptr %p, align {size}
  %a = load volatile {ty}, ptr %p, align {size}
  %inc = add {ty} %a, 1
  store atomic volatile {ty} %inc, ptr %p monotonic, align {size}
  %b = load atomic {ty}, ptr %p monotonic, align {size}
  {widen}
  ret i64 %r
}}
"""
    order_calls += f"""
    {{
      extern U ordered{bits}(U*,U);
      U cell = ~0UL, mask = {2**bits-1}UL, value = (a+1)&mask;
      if (ordered{bits}(&cell,a)!=value || cell!=(value|~mask)) return 116;
    }}
"""
IR = ORDERED + CAST_JOIN + SHIFT_COUNTS + CHAIN + """
define i64 @narrow(i64 %x, i64 %y) {
  %a = trunc i64 %x to i32
  %b = trunc i64 %y to i32
  %c = mul i32 %a, -2147483648
  %d = add i32 %c, %b
  %e = sub i32 %d, 129
  %f = icmp slt i32 %e, -17
  %g = sext i32 %e to i64
  %h = mul i64 %x, -129
  %i = sub i64 %h, -2147483648
  %r = select i1 %f, i64 %g, i64 %i
  ret i64 %r
}
declare void @llvm.prefetch.p0(ptr, i32 immarg, i32 immarg, i32 immarg)
declare i16 @llvm.fshr.i16(i16, i16, i16)
declare i64 @llvm.fshr.i64(i64, i64, i64)
declare i32 @llvm.fshl.i32(i32, i32, i32)
define i64 @dynamic_funnel(i64 %x, i64 %y, i64 %k) {
  call void @llvm.prefetch.p0(ptr null, i32 0, i32 1, i32 1)
  %a = trunc i64 %x to i16
  %b = trunc i64 %y to i16
  %n = trunc i64 %k to i16
  %lo = call i16 @llvm.fshr.i16(i16 %a, i16 %b, i16 %n)
  %c = trunc i64 %x to i32
  %d = trunc i64 %y to i32
  %m = trunc i64 %k to i32
  %hi = call i32 @llvm.fshl.i32(i32 %c, i32 %d, i32 %m)
  %s = zext i16 %lo to i64
  %t = zext i32 %hi to i64
  %u = shl i64 %t, 16
  %v = or i64 %s, %u
  %w = call i64 @llvm.fshr.i64(i64 %x, i64 %y, i64 %k)
  %z = call i64 @llvm.fshr.i64(i64 %y, i64 %w, i64 64)
  %out = xor i64 %v, %z
  ret i64 %out
}
declare i16 @llvm.fshl.i16(i16, i16, i16)
define i64 @funnel(i64 %x, i64 %y) {
  %a = trunc i64 %x to i16
  %b = trunc i64 %y to i16
  %c = call i16 @llvm.fshl.i16(i16 %a, i16 %b, i16 24)
  %d = call i16 @llvm.fshl.i16(i16 %c, i16 %b, i16 16)
  %e = sext i16 %d to i64
  %f = trunc i64 %y to i32
  %g = call i32 @llvm.fshl.i32(i32 %f, i32 %f, i32 1)
  %h = sext i32 %g to i64
  %r = add i64 %e, %h
  ret i64 %r
}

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
extern U region(U,U);
extern U counts(U,U), conflict(U,U), crosscall(U,U), arms(U,U);
extern U cast_join(U,U);
extern U narrow(U,U);
extern U funnel(U,U);
extern U dynamic_funnel(U,U,U);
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
""" + order_calls + """
    U acc = a;
    for (U j=0;j<=k;j++) {
      U bits = j^a;
      acc ^= ((bits^19)-bits)*9 >> 11;
    }
    if(region(a,k+1)!=acc)return 115;
    U left = a<<k, right = a>>k;
    if(counts(a,k)!=(left^right)+(U)(x>>k)+(k<<k))return 111;
    if(conflict(a,k)!=((right<<(63-k))<<k))return 112;
    if(crosscall(a,k)!=(((left&2147483647)+7)>>k))return 113;
    if(arms(a,k)!=(a&1 ? left : right))return 114;
    U seed = k&1 ? a&255 : a;
    U cast_sum = seed + 3*(k&1 ? k+7 : k-1);
    U mixed = (cast_sum>>k) ^ (U)(signed char)a;
    if(cast_join(a,k)!=mixed+((a&255)>>(k&31)))return 110;
    long diff = (int)(a*0x80000000UL+b-129);
    if(narrow(a,b)!=(diff < -17 ? (U)diff : a*(-129UL)+0x80000000UL))return 96;
    U lo = ((a<<16)|(b&65535))>>(i%16);
    U hi = ((a<<32)|(unsigned)b)>>(32-i%32);
    U wide = k ? (b>>k)|(a<<(64-k)) : b;
    if(dynamic_funnel(a,b,i)!=(((lo&65535)|((U)(unsigned)hi<<16))^wide))return 109;
    U splice = (short)((a<<8)|((b>>8)&255));
    U rotate = (int)((b<<1)|((b>>31)&1));
    if(funnel(a,b)!=splice+rotate)return 95;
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


for bits, ty in [(32, "unsigned"), (64, "U")]:
    for op, sign in [("xor", "^"), ("sub", "-")]:
        name = f"delta{bits}{op}"
        pred, targets = (
            ("eq", "%same, label %diff") if op == "sub" else ("ne", "%diff, label %same")
        )
        IR += f"""
define i{bits} @{name}(ptr %p, ptr %q){{
  %a = load i{bits}, ptr %p
  %b = load i{bits}, ptr %q
  %c = icmp {pred} i{bits} %b, %a
  br i1 %c, label {targets}
diff:
  %d = {op} i{bits} %a, %b
  ret i{bits} %d
same:
  ret i{bits} 0
}}
"""
        DRIVER = DRIVER.replace(
            "    U base=(U)buf;",
            f"""
    {{
       extern {ty} {name}({ty}*,{ty}*);
       {ty} l=x,r=y;
       if({name}(&l,&r)!=(l{sign}r) || {name}(&l,&l)!=0)return 35;
    }}
    U base=(U)buf;""",
        )


def scan_ir(name, count, proof="", loop=False, effect=False):
    out = [f"define i64 @{name}(ptr {proof} %p, ptr {proof} %q) {{", "entry:"]
    if loop:
        out += [
            "br label %l0",
            "l0:",
            "%a = phi ptr [%p,%entry],[%a7,%l7]",
            "%b = phi ptr [%q,%entry],[%b7,%l7]",
            "%i = phi i64 [0,%entry],[%next,%l7]",
        ]
    for j in range(count):
        if j:
            out.append(f"l{j}:")
        for v, p in (("a", "p"), ("b", "q")):
            out += [
                f"%{v}{j} = getelementptr i8, ptr %{v if loop else p}, i64 {j+int(loop)}",
                f"%{v}v{j} = load i8, ptr %{v}{j}",
            ]
        if effect and not j:
            out.append("store i8 99, ptr %p")
        out.append(f"%c{j} = icmp eq i8 %av{j}, %bv{j}")
        if loop and j == 7:
            out += [
                "%next = add i64 %i, 8",
                "%more = icmp ult i64 %next, 24",
                "%go = select i1 %c7, i1 %more, i1 false",
                "br i1 %go, label %l0, label %exit",
            ]
        else:
            out.append(f"br i1 %c{j}, label %l{j+1}, label %exit{j}")
    if loop:
        out += ["exit:", "%end = sub i64 %next, 1", "ret i64 %end"]
    else:
        out += [f"l{count}:", f"ret i64 {count}"]
    for j in range(count - int(loop)):
        out.append(f"exit{j}:")
        if name == "scanptr":
            out += [f"%hit{j} = getelementptr i8, ptr %a, i64 {j+1}", "br label %join"]
        elif loop:
            out += [f"%at{j} = add i64 %i, {j}", f"ret i64 %at{j}"]
        else:
            out.append(f"ret i64 {j}")
    if name == "scanptr":
        out += [
            "join:",
            "%hit = phi ptr " + ", ".join(f"[%hit{j},%exit{j}]" for j in range(7)),
            "%address = ptrtoint ptr %hit to i64",
            "%base = ptrtoint ptr %p to i64",
            "%distance = sub i64 %address, %base",
            "%index = sub i64 %distance, 1",
            "ret i64 %index",
        ]
    return "\n".join(out + ["}", ""])


# Interprocedural scans have no extent annotations of their own.
def private_scan(name, loop=False):
    return scan_ir(name, 8, loop=loop).replace("define i64", "define internal i64")


IR += (
    private_scan("via", True)
    + private_scan("mixed")
    + private_scan("aftercall")
    + private_scan("onsite")
    + private_scan("escaped")
)
IR += """
@escape = global ptr @escaped
define i64 @escape_caller(ptr dereferenceable(8) %a, ptr dereferenceable(8) %b) {
  %v = call i64 @escaped(ptr %a, ptr %b)
  ret i64 %v
}
define internal i64 @relay(ptr %a, ptr %b) {
  %start = getelementptr i8, ptr %a, i64 3
  %v = call i64 @via(ptr %start, ptr %b)
  ret i64 %v
}
define i64 @caller(ptr dereferenceable(28) %a, ptr dereferenceable(25) %b) {
  %v = call i64 @relay(ptr %a, ptr %b)
  ret i64 %v
}
define i64 @longcaller(ptr dereferenceable(8) %a, ptr dereferenceable(8) %b) {
  %v = call i64 @mixed(ptr %a, ptr %b)
  ret i64 %v
}
define i64 @shortcaller(ptr dereferenceable(8) %a, ptr dereferenceable(1) %b) {
  %v = call i64 @mixed(ptr %a, ptr %b)
  ret i64 %v
}
define i64 @invalidated(ptr dereferenceable(8) %a, ptr dereferenceable(8) %b) {
  %ignore = call i64 @barrier(i64 0)
  %v = call i64 @aftercall(ptr %a, ptr %b)
  ret i64 %v
}
define i64 @site(ptr %a, ptr %b) {
  %v = call i64 @onsite(ptr dereferenceable(8) %a, ptr dereferenceable(8) %b)
  ret i64 %v
}
"""

for length in (2, 4, 7, 8):
    IR += scan_ir(f"safe{length}", length, "dereferenceable(8)")
IR += scan_ir("bounded", 8) + scan_ir("writes", 8, "dereferenceable(8)", effect=True)
IR += scan_ir("scanloop", 8, loop=True) + scan_ir("scanptr", 8, loop=True)
# The last full iteration starts at byte 17. The guarded variant
# admits a runtime limit only on its unique bounded entry edge.
bounded_loop = scan_ir("proved", 8, "dereferenceable(25)", loop=True)
IR += bounded_loop
IR += (
    bounded_loop.replace("@proved", "@dynamic")
    .replace("%q) {", "%q, i64 noundef %limit) {")
    .replace(
        "entry:",
        """entry:
%fits = icmp ule i64 %limit, 24
br i1 %fits, label %pre, label %fail
fail:
ret i64 99
pre:""",
    )
    .replace(",%entry]", ",%pre]")
    .replace("%next, 24", "%next, %limit")
)
IR += bounded_loop.replace("@proved", "@shorter").replace(
    "dereferenceable(25) %q", "dereferenceable(18) %q"
)
IR += bounded_loop.replace("@proved", "@wrapscan").replace("[0,%entry]", "[-8,%entry]")
IR += bounded_loop.replace("@proved", "@skew").replace("ptr %b, i64 8", "ptr %b, i64 9")
# Pressure at a join. Pointers start at constant offsets, while their
# common base must remain available in the loop.
IR += """define i64 @addresses(ptr %input) {
entry:
  br label %pre
pre:
  %base = phi ptr [%input,%entry]
"""
for j in range(18):
    IR += f"%start{j} = getelementptr i8, ptr %base, i64 {j-9}\n"
IR += "br label %loop\nloop:\n%i = phi i64 [0,%pre],[%next,%loop]\n"
for j in range(18):
    IR += f"%p{j} = phi ptr [%start{j},%pre],[%base,%loop]\n"
IR += "%s0 = phi i64 [0,%pre],[%s18,%loop]\n"
for j in range(18):
    IR += f"""%x{j} = load i8, ptr %p{j}
%y{j} = zext i8 %x{j} to i64
%s{j+1} = add i64 %s{j}, %y{j}
"""
IR += """%next = add i64 %i, 1
%more = icmp ult i64 %next, 2
br i1 %more, label %loop, label %exit
exit:
ret i64 %s18
}
"""

# Spilled inputs feeding dependent reads must not add to bank's 16
# XMM homes. A write keeps the reads inside the loop.
IR += "define i64 @loads(" + ", ".join(f"ptr %p{j}" for j in range(18)) + """) {
entry:
br label %loop
loop:
%i = phi i64 [0,%entry],[%next,%loop]
%s0 = phi i64 [0,%entry],[%s18,%loop]
"""
for j in range(18):
    IR += f"""%x{j} = load i8, ptr %p{j}
%y{j} = zext i8 %x{j} to i64
%s{j+1} = add i64 %s{j}, %y{j}
"""
IR += """store i8 0, ptr %p0
%next = add i64 %i, 1
%more = icmp ult i64 %next, 2
br i1 %more, label %loop, label %exit
exit:
ret i64 %s18
}
"""

# Carry a table load back through a chain of loop-invariant operands.
# The second loop needs RAX for division. Its entries are all nonzero.
for name, step in (("depwalk", "xor"), ("dividewalk", "udiv")):
    IR += f"""
define i64 @{name}(ptr %table, {", ".join(f"i64 %a{k}" for k in range(18))}) {{
entry:
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %loop]
  %x0 = phi i64 [11, %entry], [%value, %loop]
"""
    for k in range(18):
        op = step if k == 0 else "xor"
        IR += f"  %x{k+1} = {op} i64 %x{k}, %a{k}\n"
    IR += """
  %index = and i64 %x18, 63
  %addr = getelementptr i64, ptr %table, i64 %index
  %value = load i64, ptr %addr
  %next = add i64 %i, 1
  %again = icmp ult i64 %next, 49
  br i1 %again, label %loop, label %exit
exit:
  %answer = xor i64 %value, %a17
  ret i64 %answer
}
"""
    DRIVER = DRIVER.replace(
        "int main(void) {",
        f"""extern U {name}(U*{",U"*18});
int main(void) {{
  {{
    U cells[64], v=11;
    for(U j=0;j<64;j++) cells[j]=j*7+1;
    for(U j=0;j<49;j++) {{
      v {"^" if step == "xor" else "/"}= 3;
      for(U k=1;k<18;k++) v^=3+k*13;
      v=cells[v&63];
    }}
    if({name}(cells,{",".join(str(3+k*13) for k in range(18))})!=(v^(3+17*13)))return 97;
  }}""",
    )

# A four-link sum, an odd XOR chain and a short high-latency product.
# Skip subtraction, the sum of serial differences and a shared intermediate.
FEEDBACK = """
define i64 @feedback(i64 %a, i64 %b, i64 %c, i64 %d) {
entry:
  br label %loop
loop:
  %i = phi i32 [0, %entry], [%next, %loop]
  %s = phi i64 [%a, %entry], [%s4, %loop]
  %t = phi i64 [0, %entry], [%t4, %loop]
  %x = phi i32 [17, %entry], [%x5, %loop]
  %p = phi i64 [%b, %entry], [%p2, %loop]
  %q = phi i64 [%c, %entry], [%q4, %loop]
  %r = phi i64 [%d, %entry], [%r4, %loop]
  %s1 = add i64 %s, %a
  %s2 = add i64 %b, %s1
  %s3 = add i64 %s2, %c
  %s4 = add i64 %d, %s3
  %lo = trunc i64 %s4 to i32
  %x1 = xor i32 %x, %lo
  %x2 = xor i32 %i, %x1
  %x3 = xor i32 %x2, %lo
  %x4 = xor i32 %x3, %i
  %x5 = xor i32 %lo, %x4
  %p1 = mul i64 %a, %p
  %p2 = mul i64 %p1, %b
  %q1 = sub i64 %q, %a
  %q2 = sub i64 %b, %q1
  %q3 = sub i64 %q2, %c
  %q4 = sub i64 %d, %q3
  %t1 = add i64 %t, %q1
  %t2 = add i64 %t1, %q2
  %t3 = add i64 %t2, %q3
  %t4 = add i64 %t3, %q4
  %r1 = add i64 %r, %a
  %r2 = add i64 %r1, %b
  %r3 = add i64 %r2, %c
  %r4 = add i64 %r3, %d
  %next = add i32 %i, 1
  %again = icmp ult i32 %next, 7
  br i1 %again, label %loop, label %exit
exit:
  %ext = zext i32 %x5 to i64
  %u = add i64 %s4, %ext
  %v = xor i64 %u, %p2
  %w = add i64 %v, %q4
  %last = xor i64 %w, %r2
  %out = add i64 %last, %t4
  ret i64 %out
}
"""
# Matching and mismatching streams can start at unrelated addresses.
# The first mismatch exits before either pointer advances. The bound
# exit needs the updated secondary pointer even when its copy coalesces.
STREAMS = ""
for name, step, stride in (
    ("forwards", 1, 1), ("backwards", -1, -1), ("skewstream", 1, 2), ("middleexit", 1, 1)
):
    target, extra = "back", ""
    if name == "middleexit":
        target, extra = "mid", """mid:
  %stop = icmp eq i8 %l, 127
  br i1 %stop, label %miss, label %back
"""
    STREAMS += f"""
define ptr @{name}(ptr %a, ptr %b, ptr %end) {{
entry:
  %empty = icmp eq ptr %a, %end
  br i1 %empty, label %done, label %head
head:
  %x = phi ptr [%a,%entry], [%xn,%back]
  %y = phi ptr [%b,%entry], [%yn,%back]
  %l = load i8, ptr %x
  %r = load i8, ptr %y
  %eq = icmp eq i8 %l, %r
  br i1 %eq, label %{target}, label %miss
{extra}miss:
  ret ptr %x
back:
  %xn = getelementptr i8, ptr %x, i64 {step}
  %yn = getelementptr i8, ptr %y, i64 {stride}
  %again = icmp ne ptr %xn, %end
  br i1 %again, label %head, label %done
done:
  %out = phi ptr [%b,%entry], [%yn,%back]
  ret ptr %out
}}
"""
IR += STREAMS

# Both output phis escape. An exposed intermediate and a loop with
# too many live arguments must retain their original schedules.
for name, op, lanes in [
    ("sums", "add", 4),
    ("oddinputs", "add", 7),
    ("bits", "or", 8),
    ("parities", "xor", 4),
    ("masks", "and", 8),
    ("longsum", "add", 16),
    ("exposed", "add", 4),
    ("crowded", "add", 24),
]:
    count = lanes if name == "crowded" else 2
    args = ", ".join(f"i64 %v{i}" for i in range(count))
    FEEDBACK += f"""
define i64 @{name}(i64 %n, {args}) {{
entry:
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %loop]
  %s0 = phi i64 [13, %entry], [%s{lanes}, %loop]
  %t0 = phi i64 [37, %entry], [%t{lanes}, %loop]
"""
    for j in range(lanes):
        FEEDBACK += f"""  %s{j+1} = {op} i64 %s{j}, %v{j%count}
  %t{j+1} = {op} i64 %s{j+1}, %t{j}
"""
    FEEDBACK += f"""  %next = add i64 %i, 1
  %again = icmp ult i64 %next, %n
  br i1 %again, label %loop, label %exit
exit:
  %prod = mul i64 %s{lanes}, 17
  %mix = xor i64 %t{lanes}, %prod
  %out = add i64 %mix, {"%s1" if name == "exposed" else "0"}
  ret i64 %out
}}
"""
    assign = {"add": "+=", "or": "|=", "and": "&=", "xor": "^="}[op]
    DRIVER = DRIVER.replace(
        "int main(void) {",
        f"extern U {name}(U{',U'*count});\nint main(void) {{",
    ).replace(
        "U got=0, n=i%3;",
        f"""U got=0, n=i%3;
    {{
      U v[{count}],s=13,t=37,first=0,rounds=1+i%7;
      for(int k=0;k<{count};k++) v[k]=(U)x+(U)y*k;
      for(U r=0;r<rounds;r++)
        for(int k=0;k<{lanes};k++) {{
          s{assign}v[k%{count}];
          t{assign}s;
          if(!k)first=s;
        }}
      if({name}(rounds,{','.join(f'v[{j}]' for j in range(count))})
         !=((s*17)^t)+{"first" if name == "exposed" else "0"})return 100;
    }}""",
    )

# Nonuniform fan-out. The backedge for b has a negative multiplicity
# of a. The last output needs both an intermediate and the new b.
FEEDBACK += """
define i64 @fanout(i64 %x, i64 %y, i64 %z) {
entry:
  br label %loop
loop:
  %c = phi i64 [%z,%entry], [%c4,%loop]
  %a = phi i64 [%x,%entry], [%a1,%loop]
  %b = phi i64 [%y,%entry], [%b3,%loop]
  %i = phi i32 [0,%entry], [%next,%loop]
  %v = zext i32 %i to i64
  %a1 = add i64 %a, %v
  %b1 = sub i64 %b, %a1
  %b2 = sub i64 %b1, %a1
  %b3 = sub i64 %b2, %a1
  %c1 = add i64 %c, %b1
  %c2 = add i64 %c1, %b3
  %c3 = sub i64 %c2, %a1
  %tmp = add i64 %v, %v
  %c4 = add i64 %c3, %tmp
  %next = add i32 %i, 1
  %again = icmp ult i32 %next, 13
  br i1 %again, label %loop, label %exit
exit:
  %mix = xor i64 %a1, %b3
  %out = xor i64 %mix, %c4
  ret i64 %out
}
"""
DRIVER = DRIVER.replace(
    "int main(void) {", "extern U fanout(U,U,U);\nint main(void) {"
).replace(
    "U got=0, n=i%3;",
    """U got=0, n=i%3;
    {
      U a=x,b=y,c=a*b;
      for(U j=0;j<13;j++) {
        a+=j;
        c+=b-a;
        b-=3*a;
        c+=b-a+2*j;
      }
      if(fanout(x,y,(U)x*(U)y)!=(a^b^c))return 101;
    }""",
)

# The product starts behind four independent instructions. Its second
# operand is produced locally and must stay ahead of the second multiply.
SCHEDULE = """
define i64 @schedule(i64 %a, i64 %b) {
entry:
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %loop]
  %v = phi i64 [%a, %entry], [%out, %loop]
  %u = xor i64 %v, %b
  %s = add i64 %u, %i
  %r = or i64 %s, %b
  %t = sub i64 %r, %a
  %p = mul i64 %v, %a
  %q = mul i64 %p, %u
  %out = xor i64 %t, %q
  %next = add i64 %i, 1
  %again = icmp ult i64 %next, 9
  br i1 %again, label %loop, label %exit
exit:
  ret i64 %out
}
"""
# A late load supplies the loop test. Pulling it earlier would break
# the load/compare fold. Keep the original order for this variant.
SCHEDULE += SCHEDULE.replace("@schedule(", "@sentinel(ptr %base, ").replace(
    "%again = icmp ult i64 %next, 9",
    """%ptr = getelementptr i8, ptr %base, i64 %i
  %flag = load i8, ptr %ptr
  %again = icmp ne i8 %flag, 0""",
)
# A small pressure-only candidate in a class with insufficient speedup.
LOW_GAIN = """
define i64 @lowgain(i64 %a, i64 %b) {
entry: br label %body
body:
  %i = phi i64 [0, %entry], [%next, %body]
  %x = phi i64 [%a, %entry], [%out, %body]
  %u = or i64 %x, %a
  %v = xor i64 %x, %b
  %w = sub i64 %x, %i
  %r = sub i64 %w, %v
  %out = add i64 %r, %u
  %next = add i64 %i, 1
  %more = icmp ult i64 %next, 7
  br i1 %more, label %body, label %exit
exit: ret i64 %out
}
"""
IR += SCHEDULE
DRIVER = DRIVER.replace(
    "int main(void) {",
    "extern U schedule(U,U), sentinel(unsigned char*,U,U);\nint main(void) {",
)
IR += """
define i64 @joint(i64 %a, i64 %b) {
  %p = mul i64 %a, 9
  %q = shl i64 %b, 1
  %s = add i64 %q, %p
  %t = xor i64 %s, %b
  %x = trunc i64 %t to i32
  %y = mul i32 %x, 5
  %z = add i32 %y, %x
  %w = mul i32 %z, 3
  %ext = zext i32 %w to i64
  %r = xor i64 %t, %ext
  ret i64 %r
}
"""
DRIVER = DRIVER.replace("int main(void) {", "extern U joint(U,U);\nint main(void) {")
# Exercise total and poison-permitted modes separately. The C oracle
# operates on unsigned lanes, including the most negative signed input.
unary_decls, unary_checks = [], []
for bits, ty, suffix in [(32, "unsigned", ""), (64, "U", "ll")]:
    lane = f"i{bits}"
    for op, answer in [
        ("cttz", f"v ? __builtin_ctz{suffix}(v) : {bits}"),
        ("ctlz", f"v ? __builtin_clz{suffix}(v) : {bits}"),
        ("ctpop", f"__builtin_popcount{suffix}(v)"),
        ("abs", f"v >> {bits-1} ? -v : v"),
        ("bswap", f"__builtin_bswap{bits}(v)"),
    ]:
        flag = op in ("cttz", "ctlz", "abs")
        extra = ", i1 immarg" if flag else ""
        IR += f"declare {lane} @llvm.{op}.{lane}({lane}{extra})\n"
        for poison in range(1 + flag):
            name = f"test_{op}_{bits}_{poison}"
            arg = f", i1 {poison}" if flag else ""
            IR += f"""
define {lane} @{name}({lane} %v) {{
  %out = call {lane} @llvm.{op}.{lane}({lane} %v{arg})
  ret {lane} %out
}}
"""
            unary_decls.append(f"extern {ty} {name}({ty});")
            invalid = f"(({ty})1 << {bits-1})" if op == "abs" else "0"
            guard = f"v != {invalid} && " if poison else ""
            unary_checks.append(
                f"{{ {ty} v=sample; if({guard}{name}(v)!=({ty})({answer})) return 108; }}"
            )
DRIVER = DRIVER.replace("int main(void) {", "\n".join(unary_decls) + "\nint main(void) {")
unary_anchor = "U k=i%64, a=x, b=y, buf[3]={0};"
assert DRIVER.count(unary_anchor) == 1
DRIVER = DRIVER.replace(
    unary_anchor,
    unary_anchor + "\nU sample=i<64 ? (1UL<<i) : i==64 ? 0 : i==65 ? ~0UL : a;\n"
    + "\n".join(unary_checks),
)
IR += FEEDBACK
DRIVER = DRIVER.replace("int main(void) {", "extern U feedback(U,U,U,U);\nint main(void) {")
DRIVER = DRIVER.replace(
    "U got=0, n=i%3;",
    """U got=0, n=i%3;
    {
      U a=x,b=y,c=a*b,d=a^b,s=a,p=b,q=c,r=d,mid=0,t=0;
      U mix=(a*9+b*2)^b;
      if(joint(a,b)!=(mix^(unsigned)(mix*18)))return 107;
      U v=a;
      for(U j=0;j<9;j++) {
        U u=v^b;
        v=(((u+j)|b)-a)^(v*a*u);
      }
      unsigned char flags[9]={1,1,1,1,1,1,1,1,0};
      if(schedule(a,b)!=v || sentinel(flags,a,b)!=v)return 106;
      unsigned h=17;
      for(int j=0;j<7;j++) {
        s+=a+b+c+d;
        h^=(unsigned)s;
        p*=a*b;
        U q1=q-a,q2=b-q1,q3=q2-c;
        q=d-q3;
        t+=q1+q2+q3+q;
        mid=r+a+b;
        r=mid+c+d;
      }
      if(feedback(a,b,c,d)!=(((((s+h)^p)+q)^mid)+t))return 99;
    }""",
)

# Each truncated value feeds the next subtraction and a later sum.
# Register pressure forces a second home for some of the casts.
IR += f"""
define i64 @shortregions({params}) noimplicitfloat {{
entry:
  br label %loop
loop:
  %i = phi i32 [0,%entry], [%next,%loop]
  %r0 = phi i32 [7,%entry], [%r60,%loop]
"""
for j in range(30):
    IR += f"""  %c{j} = trunc i64 %x{j} to i32
  %d{j} = sub i32 %c{j}, %r{j}
  %s{j} = lshr i32 %d{j}, {j+1}
  %r{j+1} = xor i32 %r{j}, %s{j}
"""
for j in range(30):
    IR += f"  %r{31+j} = add i32 %r{30+j}, %c{j}\n"
IR += """  %next = add i32 %i, 1
  %again = icmp ult i32 %next, 11
  br i1 %again, label %loop, label %exit
exit:
  %out = zext i32 %r60 to i64
  ret i64 %out
}
"""
DRIVER = DRIVER.replace(
    "int main(void) {",
    f"""extern U shortregions({", ".join(["U"]*30)});
int main(void) {{
  {{
    U inputs[30];
    for(unsigned j=0;j<30;j++) inputs[j]=0xfedcba9876543210UL*(1+j)+j;
    unsigned v=7;
    for(int i=0;i<11;i++) {{
      for(unsigned j=0;j<30;j++) v^=((unsigned)inputs[j]-v)>>(j+1);
      for(unsigned j=0;j<30;j++) v+=(unsigned)inputs[j];
    }}
    if(shortregions({",".join(f"inputs[{j}]" for j in range(30))})!=v)return 98;
  }}""",
)

# More invariant inputs than GPRs. Force high XMM encodings and check
# every reloaded value through a loop-carried sum.
IR += f"""
define i64 @bank({params}) {{
entry:
  br label %loop
loop:
  %i = phi i64 [0,%entry],[%next,%loop]
  %v0 = phi i64 [0,%entry],[%v30,%loop]
"""
for j in range(30):
    IR += f"""  %low{j} = trunc i64 %x{j} to i32
  %ext{j} = zext i32 %low{j} to i64
  %t{j} = icmp ult i64 %ext{j}, %i
  %b{j} = zext i1 %t{j} to i64
  %v{j+1} = add i64 %v{j}, %b{j}
"""
IR += """  %next = add i64 %i, 1
  %again = icmp ult i64 %next, 32
  br i1 %again, label %loop, label %done
done:
  ret i64 %v30
}
"""
# Check the same ABI pressure case when using XMM is forbidden.
bank_body = IR[IR.index("define i64 @bank(") :]
IR += bank_body.replace("@bank(", "@integerbank(").replace(") {", ") noimplicitfloat {")
# The local buffer has a known extent. Initialize the first byte to
# differ and check that the scalar mismatch path reports that lane.
IR += (
    bounded_loop.replace("@proved", "@localbuf")
    .replace("ptr dereferenceable(25) %p, ", "")
    .replace(
        "entry:",
        """entry:
%p = alloca i8, i64 25, align 8
%first = getelementptr i8, ptr %p, i64 1
store i8 77, ptr %first""",
    )
)
DRIVER = DRIVER.replace(
    "int main(void) {",
    f"""extern U bank({", ".join(["U"]*30)});
extern U integerbank({", ".join(["U"]*30)});
int main(void) {{
  if(integerbank({", ".join(str(j) for j in range(30))})!=495)return 40;
  if(bank({", ".join(str(j) for j in range(30))})!=495)return 39;""",
)
DRIVER = DRIVER.replace(
    "int main(void) {",
    """
typedef unsigned char B;
extern B *middleexit(B*,B*,B*);
extern B *forwards(B*,B*,B*), *backwards(B*,B*,B*), *skewstream(B*,B*,B*);
extern U safe2(B*,B*),safe4(B*,B*),safe7(B*,B*),safe8(B*,B*);
extern U bounded(B*,B*), writes(B*,B*), scanloop(B*,B*), scanptr(B*,B*);
extern U localbuf(B*), proved(B*,B*), dynamic(B*,B*,U), shorter(B*,B*);
extern U caller(B*,B*), longcaller(B*,B*), shortcaller(B*,B*), invalidated(B*,B*), site(B*,B*);
extern U addresses(B*);
extern U loads(B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*,B*);
static B pages[131072] __attribute__((aligned(65536)));
int main(void) {
#ifdef __x86_64__
  long protect=10;
#else
  long protect=226;
#endif
  if(invoke(protect,(long)(pages+65536),65536,0))return 30;
  B *p=pages, *q=pages+128;
  for (int n=0;n<=32;n++) {
    B *edge=pages+65536-n;
    for (int j=0;j<=n;j++) {
      for (int k=0;k<n;k++) edge[k]=q[k]=k+1;
      if (j<n) q[j]^=1;
      if (forwards(edge,q,edge+n)!=(j<n?edge+j:q+n) ||
          forwards(q,edge,q+n)!=(j<n?q+j:edge+n) ||
          forwards(edge,edge,edge+n)!=edge+n) return 102;
      if (n && backwards(edge+n-1,q+n-1,edge-1)!=(j<n?edge+j:q-1)) return 103;
      for (int k=0;k<n;k++) q[2*k]=k+1;
      if (j<n) q[2*j]^=1;
      if (skewstream(edge,q,edge+n)!=(j<n?edge+j:q+2*n)) return 104;
    }
    if (n) {
      for (int k=0;k<n;k++) q[k]=edge[k];
      edge[n-1]=q[n-1]=127;
      if (middleexit(q,edge,q+n+1)!=q+n-1) return 105;
    }
  }
  for(int j=0;j<18;j++)p[j]=j+1;
  if(addresses(p+9)!=351)return 44;
  if(loads(p+0,p+1,p+2,p+3,p+4,p+5,p+6,p+7,p+8,p+9,p+10,p+11,p+12,p+13,p+14,p+15,p+16,p+17)!=341)return 45;
  for(int offset=0;offset<8;offset++){
    for(int j=0;j<=24;j++){
      for(int k=0;k<32;k++) p[k]=q[k]=k+1;
      q[offset+j]^=1;
      if(safe2(p+offset,q+offset)!=(j<2?j:2) ||
         safe4(p+offset,q+offset)!=(j<4?j:4) ||
         safe7(p+offset,q+offset)!=(j<7?j:7) ||
         safe8(p+offset,q+offset)!=(j<8?j:8) ||
         bounded(p+offset,q+offset)!=(j<8?j:8)) return 31;
      if(proved(p+offset,q+offset)!=(j<1?23:j-1) || proved(p,p)!=23 ||
         dynamic(p+offset,q+offset,24)!=(j<1?23:j-1) ||
         dynamic(p+offset,q+offset,25)!=99 ||
         dynamic(p,p,9)!=15 || dynamic(p,p,0)!=7)return 37;
      if(scanptr(p+offset,q+offset)!=(j<1?23:j-1) ||
         scanptr(q+offset,p+offset)!=(j<1?23:j-1))return 36;
      if(scanloop(p+offset,q+offset)!=(j<1?23:j-1))return 32;
    }
  }
  for(int j=1;j<=25;j++){
    for(int k=0;k<26;k++)p[k+3]=q[k]=k;
    q[j]^=128;
    if(caller(p,q)!=(j<25?j-1:23) || site(p+3,q)!=(j<8?j:8) ||
       invalidated(p+3,q)!=(j<8?j:8) || longcaller(p+3,q)!=(j<8?j:8))return 42;
  }
  if(localbuf(p)!=0)return 41;
  B *last=pages+65536-18;
  for(int k=0;k<18;k++)last[k]=p[k];
  last[17]^=1;
  if(shorter(p,last)!=16)return 38;
  if(writes(p,p)!=8 || p[0]!=99)return 33;
  for(int j=1;j<8;j++){
    B *edge=pages+65536-j;
    for(int k=0;k<j;k++) edge[k]=q[k]=k;
    edge[j-1]^=1;
    if(shortcaller(q,edge)!=j-1)return 43;
    if(bounded(edge,q)!=j-1 || bounded(q,edge)!=j-1 ||
       scanloop(edge-1,q-1)!=j-1)return 34;
  }
""",
)


def recurrence_cases(count):
    """Generate shared SSA graphs and evaluate them independently in Python."""
    rng = random.Random(50)
    ir, decls, checks = [], [], []
    for i in range(count):
        n = 2 + i % 3
        family = [("add", "sub"), ("xor",), ("or",), ("and",), ("add", "sub")][i % 5]
        initial = [rng.getrandbits(64) for _ in range(n)]
        states = [f"%p{j}" for j in range(n)]
        names = states + ["%v"]
        ops, roots = [], []
        for j in range(n):
            prev = states[j]
            for k in range(rng.randrange(4, 9)):
                # Connect the states in a ring, then allow arbitrary fan-out.
                a = prev
                b = states[(j + 1) % n] if not k else rng.choice(names)
                if rng.randrange(2):
                    a, b = b, a
                prev = f"%u{len(ops)}"
                ops.append((prev, rng.choice(family), a, b))
                names.append(prev)
            roots.append(prev)
        ir.extend([f"define i64 @graph{i}() {{", "entry: br label %loop", "loop:"])
        for state, seed, root in zip(states, initial, roots, strict=True):
            ir.append(f"  {state} = phi i64 [{seed},%entry],[{root},%loop]")
        ir.extend(["  %i = phi i32 [1,%entry],[%next,%loop]", "  %v = zext i32 %i to i64"])
        ir.extend(f"  {r} = {op} i64 {a}, {b}" for r, op, a, b in ops)
        ir.extend([
            "  %next = add i32 %i, 1",
            "  %more = icmp ult i32 %next, 18",
            "  br i1 %more, label %loop, label %exit",
            "exit:",
        ])
        values = initial
        for step in range(1, 18):
            data = dict(zip(states, values, strict=True))
            data["%v"] = step
            for r, op, a, b in ops:
                x, y = data[a], data[b]
                data[r] = {"add": x+y, "sub": x-y, "xor": x^y, "and": x&y, "or": x|y}[op] % (1 << 64)
            values = [data[r] for r in roots]
        out, expected = roots[0], values[0]
        for k in range(1, n):
            ir.append(f"  %t{k} = mul i64 {out}, 53")
            out = f"%out{k}"
            ir.append(f"  {out} = xor i64 %t{k}, {roots[k]}")
            expected = ((expected * 53) ^ values[k]) % (1 << 64)
        ir.extend([f"  ret i64 {out}", "}"])
        decls.append(f"extern U graph{i}(void);")
        checks.append(f"if(graph{i}()!={expected}UL){{output({i});return 1;}}")
    driver = ["typedef unsigned long U;", '#include "linux.h"', *decls, "int main(void){",
              *checks, "return 0;}"]
    return "\n".join(ir) + "\n", "\n".join(driver) + "\n"


def mask_ir(cpu, blocks):
    """Independent fixtures for the SSE comparison and NEON interleaved loads."""
    vec, half, small = "<16 x i8>", "<8 x i16>", "<8 x i8>"
    lines = [f"define i64 @mask{blocks}(ptr %p, i8 %b) {{",
             f"%one = insertelement {vec} poison, i8 %b, i64 0",
             f"%s = shufflevector {vec} %one, {vec} poison, <16 x i32> zeroinitializer"]
    decls = []
    if blocks == 1:
        lines.append(f"%x0 = load {vec}, ptr %p, align 1")
    else:
        ty = half if blocks == 2 else vec
        group = "{ " + ", ".join([ty] * blocks) + " }"
        op = "@llvm.aarch64.neon." + ("ld2.v8i16.p0" if blocks == 2 else "ld4.v16i8.p0")
        decls.append(f"declare {group} {op}(ptr)")
        lines.append(f"%load = call {group} {op}(ptr %p)")
        for i in range(blocks):
            lines.append(f"%r{i} = extractvalue {group} %load, {i}")
            lines.append(f"%x{i} = bitcast {ty} %r{i} to {vec}")
    for i in range(blocks):
        lines.append(f"%eq{i} = icmp eq {vec} %s, %x{i}")
        lines.append(f"%m{i} = sext <16 x i1> %eq{i} to {vec}")
    if cpu == "x86_64":
        lines.pop()
        lines += ["%bits = bitcast <16 x i1> %eq0 to i16", "%out = zext i16 %bits to i64"]
    else:
        if blocks == 4:
            op = "@llvm.aarch64.neon.vsri.v16i8"
            decls.append(f"declare {vec} {op}({vec}, {vec}, i32)")
            for j, (d, s, k) in enumerate([(1, 0, 1), (3, 2, 1), (5, 4, 2), (6, 6, 4)], 4):
                lines.append(f"%m{j} = call {vec} {op}({vec} %m{d}, {vec} %m{s}, i32 {k})")
        shifts = ", ".join(["i16 6" if blocks == 2 else "i16 4"] * 8)
        for i in range(2 if blocks == 2 else 1):
            lines += [f"%h{i} = bitcast {vec} %m{7 if blocks == 4 else i} to {half}",
                      f"%q{i} = lshr {half} %h{i}, <{shifts}>",
                      f"%t{i} = trunc {half} %q{i} to {small}"]
        if blocks == 2:
            op = "@llvm.aarch64.neon.vsli.v8i8"
            decls.append(f"declare {small} {op}({small}, {small}, i32)")
            lines.append(f"%t2 = call {small} {op}({small} %t0, {small} %t1, i32 4)")
        lines.append(f"%out = bitcast {small} %t{2 if blocks == 2 else 0} to i64")
    return "\n".join(decls + lines + ["ret i64 %out", "}", ""])


def repeated_masks(cpu):
    # Only the second mask can reuse the broadcast. A real call destroys it,
    # a new needle replaces it, and a block boundary ends its lifetime.
    body = mask_ir(cpu, 1).splitlines()[1:-2]
    lines = ["declare void @smash()", "declare void @llvm.prefetch.p0(ptr, i32, i32, i32)",
             "define i64 @repeated(ptr %base, i8 %a, i8 %other) {"]
    for j, needle in enumerate(["%a", "%a", "%a", "%other", "%other"]):
        if j == 1:
            lines.append("call void @llvm.prefetch.p0(ptr %base, i32 0, i32 1, i32 1)")
        if j == 2:
            lines.append("call void @smash()")
        if j == 4:
            lines.extend(["br label %next", "next:"])
        lines.append(f"%p{j} = getelementptr i8, ptr %base, i64 {j * 11}")
        for line in body:
            lines.append(re.sub(r"%\w+", lambda m: needle if m[0] == "%b" else m[0] + str(j), line))
    for j in range(1, 5):
        prev = "%out0" if j == 1 else f"%sum{j-1}"
        lines.extend([f"%rot{j} = mul i64 {prev}, 13", f"%sum{j} = add i64 %rot{j}, %out{j}"])
    return "\n".join(lines + ["ret i64 %sum4", "}", ""])


def mask_pressure():
    # Keep thirty loop-invariant arguments live across each mask. XMM0/1
    # are scratch and every remaining XMM register should be usable.
    body = "\n".join(mask_ir("x86_64", 1).splitlines()[1:-2])
    body = body.replace("%x0", "%bytes")
    return (bank_body.replace("@bank(", "@pressure_mask(ptr %p, ")
            .replace("%low0 =", "%b = trunc i64 %i to i8\n" + body + "\n%low0 =")
            .replace("[%v30,%loop]", "[%sum,%loop]")
            .replace("%next =", "%sum = add i64 %v30, %out\n%next =")
            .replace("ret i64 %v30", "ret i64 %sum"))


def mask_check(cpu, cc, runner, root, header):
    if cpu == "riscv64":
        return
    sizes = (1,) if cpu == "x86_64" else (1, 2, 4)
    ir = header + "".join(mask_ir(cpu, n) for n in sizes) + repeated_masks(cpu)
    if cpu == "x86_64":
        ir += mask_pressure()
    bc = root / "mask.bc"
    for i, test in enumerate([ir, ir.replace("icmp eq", "icmp ne"),
                              ir.replace("load <16", "load volatile <16"),
                              ir.replace("zeroinitializer", "poison")]):
        sp.run(["llvm-as", "-o", bc], input=test, text=True, check=True)
        obj = root / f"mask{i}.o"
        result = sp.run(["build/llvm-object", "tools/llvm_covers.json", bc, obj],
                        capture_output=True, text=True)
        assert result.returncode == int(i != 0) and obj.exists() == (i == 0), result.stderr
        if not i:
            count = 5 + len(sizes) + (cpu == "x86_64")
            assert f" {count} SIMD masks, 1 reused broadcasts," in result.stderr, result.stderr
            if cpu == "x86_64":
                assert " 14 vector homes," in result.stderr, result.stderr
    driver = ['typedef unsigned long U;', '#include "linux.h"',
              'extern U repeated(unsigned char *, unsigned char, unsigned char);',
              'void smash(void) {',
              '#ifdef __x86_64__',
              '__asm__ volatile("pxor %%xmm1, %%xmm1" ::: "xmm1");',
              '#else',
              '__asm__ volatile("movi v4.16b, #0" ::: "v4");',
              '#endif',
              '}']
    for n in sizes:
        driver.append(f"extern U mask{n}(unsigned char *, unsigned char);")
    driver += ["int main(void) {", "unsigned char buf[65], *p=buf+1;",
               "for(int i=0;i<4096;++i) {", "unsigned char b=i;",
               "for(int j=0;j<64;++j) p[j]=(i<64 ? j==i : random64()&1) ? b : b^1;"]
    for n in sizes:
        k = 1 if cpu == "x86_64" else 4 // n
        driver += ["{ U expected=0;",
                   f"for(int j=0;j<{16*n};++j) if(p[j]==b) expected|={2**k-1}UL<<(j*{k});",
                   f"if(mask{n}(p,b)!=expected) return {90+n}; }}"]
    k = 1 if cpu == "x86_64" else 4
    driver += ["U sum=0;", "for(int j=0;j<5;++j) { U mask=0;",
               f"for(int t=0;t<16;++t) if(p[j*11+t]==(b^(j>=3))) mask|={2**k-1}UL<<(t*{k});",
               "sum=sum*13+mask; }", "if(repeated(p,b,b^1)!=sum) return 96;"]
    if cpu == "x86_64":
        driver += [f"extern U pressure_mask(unsigned char *, {','.join(['U'] * 30)});",
                   "if(i<32) { U result=0; for(unsigned j=0;j<32;++j) {",
                   "for(unsigned t=0;t<16;++t) if(p[t]==j) result+=1UL<<t;",
                   "for(unsigned t=0;t<30;++t) result+=(t<j); }",
                   f"if(pressure_mask(p,{','.join(map(str,range(30)))})!=result) return 97; }}"]
    driver.append("} return 0; }")
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root / "mask.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "mask.o", root / "mask0.o",
                   "-o", root / "mask"])
    sp.check_call([*runner, root / "mask"], timeout=30)
    print(cpu, "4096 byte masks matched per width")


COPY = """
define void @slide(ptr %p, i32 %n) {
entry:
  %q = getelementptr i32, ptr %p, i64 1
  %flag = icmp eq i32 %n, 0
  br i1 %flag, label %a, label %b
a:
  %x = load <5 x i32>, ptr %p, align 4
  br label %done
b:
  %y = load <5 x i32>, ptr %q, align 4
  br label %done
done:
  %v = phi <5 x i32> [ %x, %a ], [ %y, %b ]
  store i32 99, ptr %p
  store <5 x i32> %v, ptr %q, align 4
  ret void
}
"""


def ordered_check(header, root):
    cases = [ORDERED,
             ORDERED.replace("monotonic", "seq_cst"),
             ORDERED.replace("%p monotonic, align 8", "%p monotonic, align 1"),
             ORDERED.replace("%p monotonic", '%p syncscope("singlethread") monotonic'),
             ORDERED.replace("load volatile i64, ptr %p, align 8",
                             "load volatile i64, ptr %p, align 1"),
             ORDERED.replace("load atomic i32, ptr %p monotonic",
                             "load atomic i32, ptr %p acquire"),
             ORDERED.replace("store atomic volatile i32 %inc, ptr %p monotonic",
                             "store atomic volatile i32 %inc, ptr %p release")]
    for j, case in enumerate(cases):
        bc, obj = root / "ordered.bc", root / f"ordered{j}.o"
        sp.run(["llvm-as", "-o", bc], input=header + case, text=True, check=True)
        result = sp.run(["build/llvm-object", "tools/llvm_covers.json", bc, obj],
                        capture_output=True, text=True)
        if not j:
            assert result.returncode == 0, result.stderr
            assert " 0 shared loads, 0 forwarded," in result.stderr, result.stderr
        else:
            assert result.returncode == 1 and not obj.exists(), result.stderr
            assert "unsupported ordered" in result.stderr, result.stderr


def prefetch_check(header, root):
    # Two hints share a private chain. The index also feeds the return.
    prefix = """declare void @llvm.prefetch.p0(ptr, i32, i32, i32)
define i64 @probe(ptr %base, i64 %x) {
  %i = add i64 %x, 7
"""
    hints = """  %p = load ptr, ptr %base, align 8
  %twice = add i64 %i, %i
  %q = getelementptr i8, ptr %p, i64 %twice
  %r = getelementptr i8, ptr %q, i64 64
  call void @llvm.prefetch.p0(ptr %q, i32 0, i32 1, i32 1)
  call void @llvm.prefetch.p0(ptr %r, i32 0, i32 1, i32 1)
"""
    objects = []
    for j, body in enumerate(["", hints, hints.replace("load ptr", "load volatile ptr"),
                              hints.replace("load ptr, ptr %base", "load atomic ptr, ptr %base monotonic")]):
        bc, obj = root / "hint.bc", root / f"hint{j}.o"
        ir = header + prefix + body + "  ret i64 %i\n}\n"
        sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
        result = sp.run(["build/llvm-object", "tools/llvm_covers.json", bc, obj],
                        capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        objects.append(obj.read_bytes())
    assert all(obj != objects[0] for obj in objects[2:]), "ordered load disappeared"
    assert objects[0] == objects[1], "dead prefetch computation survived"


def transfer_check(header, root):
    bc = root / "transfer.bc"
    for i, ir in enumerate([
        COPY,
        COPY.replace("load <", "load volatile <"),
        COPY.replace("store <", "store volatile <"),
        'define void @unknown() { call void asm sideeffect "unknown", ""() ret void }',
    ]):
        obj = root / f"transfer{i}.o"
        sp.run(["llvm-as", "-o", bc], input=header + ir, text=True, check=True)
        result = sp.run(["build/llvm-object", "tools/llvm_covers.json", bc, obj],
                        capture_output=True, text=True)
        assert result.returncode == int(i != 0) and obj.exists() == (i == 0), result.stderr


# Exercise both directions of the Linux C ABI. Clang emits byval on SysV
# and uses x8 for the hidden result address on AArch64.
TYPES = """
typedef unsigned long U;
typedef struct { U a,b,c; } Large;
typedef struct { U a,b; } Pair;
typedef struct { U *data; U n; } Span;
"""
CALLEE = TYPES + """
double sumArgs(int count, ...) {
    __builtin_va_list ap;
    __builtin_va_start(ap, count);
    double sum = 0;
    for (int i=0; i<count; i++) {
        U n = __builtin_va_arg(ap, U);
        sum += n * __builtin_va_arg(ap, double);
    }
    __builtin_va_end(ap);
    return sum;
}
double scalar(double x, U n, float y) {
    volatile double z = x + (double)y;
    return (z - 0.5) / (double)n;
}
U convert(double x) { return (U)x; }
double unsignedFP(U x) { return (double)x; }
float negate(float x) { return -x; }
Large adjust(U n, Large v, U b, U c, U d, U e, U f, U g, U h, U i) {
    v.a += n + c + f;
    v.b ^= b + d + g;
    v.c += e + h + i;
    return v;
}
Pair bounds(U x, U y) { return (Pair){x + y, x ^ y}; }
#ifdef __x86_64__
Span skip(U *p, U n) { return (Span){p + 1, n - 1}; }
#endif
"""
CALLER = TYPES + """
extern double sumArgs(int, ...);
extern double scalar(double, U, float);
extern float negate(float);
int fpCheck(void) {
    return sumArgs(8, 1UL, 1., 2UL, 2., 3UL, 3., 4UL, 4.,
                   5UL, 5., 6UL, 6., 7UL, 7., 8UL, 8.) == 204. &&
           scalar(8., 2, 1.5f) == 4.5 && negate(1.5f) == -1.5f;
}
extern Large adjust(U, Large, U, U, U, U, U, U, U, U);
extern Pair bounds(U, U);
#ifdef __x86_64__
extern Span skip(U *, U);
#endif
U check(U n) {
#ifdef __x86_64__
    U data[2] = {n, n + 1};
    Span s = skip(data, n);
    if (s.data != data + 1 || s.n != n - 1) return 0;
#endif
    Large v = { n, n + 1, n + 2 };
    Large w = adjust(n, v, 2, 3, 4, 5, 6, 7, 8, 9);
    Pair p = bounds(w.a, w.b);
    return (p.a * 17 + p.b) ^ w.c ^ v.a;
}
"""
ABI_MAIN = TYPES + """
#include "linux.h"
extern U check(U);
extern int fpCheck(void);
extern U convert(double);
extern double unsignedFP(U);
extern void slide(unsigned *, unsigned);
int main(void) {
    if (!fpCheck()) return 96;
    for (unsigned n=0; n<2; ++n) {
        unsigned a[6] = {1,2,3,4,5,6};
        slide(a, n);
        if (a[0] != 99) return 98;
        for (unsigned j=1; j<=5; ++j)
            if (a[j] != j+n) return 97;
    }
    for (int i=0; i<512; ++i) {
        U n=random64(), a=n+n+9, b=(n+1)^13, c=n+24;
        if (unsignedFP(n) != (double)n || convert((double)(n >> 12)) != (n >> 12)
            || convert(0x1.8p63) != (3UL << 62)) return 95;
        if (check(n) != (((a+b)*17 + (a^b)) ^ c ^ n)) return 99;
    }
    return 0;
}
"""


def flexible_check(cc, header, root):
    """All inferred divisors, negative operands and a register swap at a loop join."""
    ir = [header, """define i64 @exchange(i64 %a, i64 %b, i64 %steps) {
entry:
  br label %head
head:
  %x = phi i64 [ %a, %entry ], [ %y, %back ]
  %y = phi i64 [ %b, %entry ], [ %x, %back ]
  %n = phi i64 [ %steps, %entry ], [ %next, %back ]
  %done = icmp eq i64 %n, 0
  br i1 %done, label %exit, label %back
back:
  %next = sub i64 %n, 1
  br label %head
exit:
  %r = sub i64 %x, %y
  ret i64 %r
}"""]
    driver = [TYPES, '#include "linux.h"', 'extern U exchange(U,U,U);',
              'int main(void) {', 'for(U i=0;i<8;i++)',
              'if(exchange(123,17,i)!=(i%2?-106UL:106UL))return 1;',
              'long values[]={0,1,-1,2,-2,3,-3,127,-128,32767,-32768,',
              '2147483647,-2147483648L,0x7fffffffffffffffL,(-0x7fffffffffffffffL-1)};']
    for bits, ty in [(8, "signed char"), (16, "short"), (32, "int"), (64, "long")]:
        t = f"i{bits}"
        for op in ("sdiv", "srem"):
            ir += [f"define {t} @{op}{bits}({t} %a, {t} %b) {{",
                   f"%r = {op} {t} %a, %b", f"ret {t} %r", "}"]
            driver.append(f"extern {ty} {op}{bits}({ty},{ty});")
        for k in range(bits - 1):
            name = f"flex{bits}_{k}"
            d = str(1 << k) if k else "%b"
            ir += [f"define void @{name}({t} %a, {t} %b, ptr %out) {{",
                   f"%q = sdiv {t} %a, {d}", f"%r = srem {t} %a, {d}",
                   f"store {t} %q, ptr %out", f"%p = getelementptr {t}, ptr %out, i64 1",
                   f"store {t} %r, ptr %p", "ret void", "}"]
            arg = f"{1 << k}L" if k else "values[j]"
            driver += [f"extern void {name}({ty},{ty},{ty}*);",
                       "for(U i=0;i<sizeof(values)/sizeof(long);++i)",
                       "for(U j=0;j<" + ("1" if k else "15") + ";++j){",
                       f"{ty} a=values[i], b={arg}, result[2];",
                       f"if(!b || (b==-1 && (U)(long)a==(-1UL<<{bits-1})))continue;",
                       f"{name}(a,b,result);",
                       "if(result[0]!=a/b || result[1]!=a%b)return 2;",
                       f"if(sdiv{bits}(a,b)!=a/b || srem{bits}(a,b)!=a%b)return 3;}}"]
    driver += ["return 0;}"]
    sp.run(["llvm-as", "-o", root / "flex.bc"], input="\n".join(ir), text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "flex.bc", root / "flex.o"],
                 text=True, capture_output=True, check=True).stderr
    for metric in ("112 flexible divisions", "112 flexible remainders", "12 signed divides",
                   "4 paired divisions", "1 edge exchanges"):
        assert f" {metric}," in log, log
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "flex.o",
                   "-o", root / "flex"])
    sp.check_call([root / "flex"], timeout=30)


def demand_check(cc, runner, header, root):
    """Compare competing observers of both incoming paths with Clang."""
    ir = [header]
    names = []
    for w in (8, 16, 32):
        for op in ("and", "or", "xor", "ashr", "add", "lshr"):
            name = f"demand{w}{op}"
            names.append(name)
            ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
              %bit = trunc i64 %x to i1
              br i1 %bit, label %a, label %b
            a:
              %first = load i{w}, ptr %p, align 1
              store i64 0, ptr %p
              br label %join
            b:
              %q = getelementptr i8, ptr %p, i64 8
              %second = load i{w}, ptr %q, align 1
              br label %join
            join:
              %v = phi i{w} [ %first, %a ], [ %second, %b ]
              %u = {op} i{w} %v, {3 if op.endswith("shr") else -7}
              %s = sext i{w} %u to i64
              %z = zext i{w} %v to i64
              %neg = icmp slt i{w} %v, -3
              %test = icmp ult i{w} %u, -5
              %addr = getelementptr i8, ptr %p, i{w} %v
              %bits = ptrtoint ptr %addr to i64
              store i{w} %u, ptr %p, align 1
              %one = select i1 %neg, i64 %bits, i64 %z
              %two = select i1 %test, i64 %s, i64 %x
              %out = xor i64 %one, %two
              ret i64 %out
            }}""")
    # A dirty backedge can feed wrapping arithmetic. An unsigned mask
    # restores exact high bits. A right shift of a dirty input must fail.
    for w in (8, 16, 32):
        for mode, first, last in (("wrap", "add", "mul"), ("mask", "sub", "and"),
                                  ("signed", "xor", "or"), ("reject", "add", "lshr")):
            name = f"demandLoop{mode}{w}"
            names.append(name)
            rhs = "1" if mode == "reject" else "%b" if mode == "mask" else "%acc"
            extend = "sext" if mode == "signed" else "zext"
            ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
            entry:
              %a = load i{w}, ptr %p, align 1
              %q = getelementptr i8, ptr %p, i64 8
              %b = load i{w}, ptr %q, align 1
              %limit = and i64 %x, 31
              br label %loop
            loop:
              %acc = phi i{w} [%a, %entry], [%v, %loop]
              %i = phi i64 [0, %entry], [%next, %loop]
              %u = {first} i{w} %acc, %b
              %v = {last} i{w} %u, {rhs}
              %next = add i64 %i, 1
              %more = icmp ult i64 %i, %limit
              br i1 %more, label %loop, label %exit
            exit:
              %result = {extend} i{w} %v to i64
              ret i64 %result
            }}""")
    # A value stored at its own width may still need all upper bits
    # cleared at another use. Exercise the veto with a logical shift.
    for w in (8, 16, 32):
        for op in ("add", "sub", "mul", "and", "or", "xor"):
            name = f"demandFan{w}{op}"
            names.append(name)
            ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
              %a = load i{w}, ptr %p, align 1
              %q = getelementptr i8, ptr %p, i64 8
              %b = load i{w}, ptr %q, align 1
              %sum = add i{w} %a, %b
              %u = {op} i{w} %sum, %b
              %v = mul i{w} %u, %a
              store i{w} %v, ptr %p, align 1
              %hi = lshr i{w} %u, 1
              %check = zext i{w} %hi to i64
              %wide = zext i{w} %v to i64
              %result = xor i64 %wide, %check
              ret i64 %result
            }}""")
    # Neither observer reads high bits. Carry the low slice through
    # both the phi and a logical operation on every iteration.
    names.append("demandCycle")
    ir.append("""define i64 @demandCycle(i64 %x, ptr %p) {
    entry:
      %a = load i8, ptr %p
      %q = getelementptr i8, ptr %p, i64 8
      %b = load i8, ptr %q
      br label %loop
    loop:
      %v = phi i8 [%a, %entry], [%next, %loop]
      %i = phi i64 [0, %entry], [%inc, %loop]
      %mask = xor i8 %v, %b
      %next = add i8 %mask, %a
      store i8 %next, ptr %p
      %inc = add i64 %i, 1
      %more = icmp ult i64 %i, %x
      br i1 %more, label %loop, label %exit
    exit:
      store i8 %next, ptr %q
      ret i64 %inc
    }""")
    if "x86_64" in header:
        # Two independent runtime inputs and up to four literals. Observe
        # the first output before computing the second, including memory.
        table = Path("tools/llvm_observers.h").read_text()
        rules = re.findall(r"t.rule\[(\d+)\]\[(\d+)\]\[(\d+)\]", table)
        assert len(rules) >= 70
        ops = "add and mul or sub xor".split()
        for j, row in enumerate(rules):
            op, a, b = map(int, row)
            name = f"demandObserver{j}"
            names.append(name)
            ir.append(f"define i64 @{name}(i64 %x, ptr %p) {{")
            ir.append("%y = load i64, ptr %p")
            for side, constants in enumerate(((7, 11), (-13, 29))):
                args = []
                for i, code in enumerate((a, b)):
                    arg = ("%x", "%y")[i]
                    if code:
                        value = f"%part{side}_{i}"
                        pair = [arg, str(constants[i])]
                        if code > 6:
                            pair.reverse()
                        ir.append(f"{value} = {ops[(code-1)%6]} i64 {', '.join(pair)}")
                        arg = value
                    args.append(arg)
                ir.append(f"%result{side} = {ops[op-1]} i64 {', '.join(args)}")
                if not side:
                    ir.append("store i64 %result0, ptr %p")
            ir.append("ret i64 %result1\n}")
        # Share one producer, keep it when it escapes, or reject the
        # whole pair when preserving outside uses consumes the saving.
        for j, extra in enumerate(("", "store i64 %a, ptr %p",
                                   "store i64 %a, ptr %p\nstore i64 %b, ptr %p")):
            name = f"demandFork{j}"
            names.append(name)
            ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
              %y = load i64, ptr %p
              %a = add i64 %x, 11
              %b = add i64 %y, 21
              %r = add i64 %a, %b
              store i64 %r, ptr %p
              %c = sub i64 %y, 42
              %s = add i64 %a, %c
              {extra}
              ret i64 %s
            }}""")
        # Instantiate each generated wire graph. Keep a store between
        # definitions and consumers and exercise two different strides.
        rows = Path("tools/llvm_address_graphs.h").read_text().splitlines()
        graphs = [re.findall(r"Instruction::(\w+),(\d),(\d)", row)
                  for row in rows if row.startswith("  {")]
        assert len(graphs) >= 60
        for j, steps in enumerate(graphs):
            name = f"demandGraph{j}"
            names.append(name)
            ir.append(f"define i64 @{name}(i64 %x, ptr %p) {{")
            ir.append("%data = load i64, ptr %p")
            wires = ["%data", "-17" if j % 2 else "123"]
            for op, a, b in steps:
                value = f"%v{len(wires)}"
                ir.append(f"{value} = {op.lower()} i64 {wires[int(a)]}, {wires[int(b)]}")
                wires.append(value)
            ir.append(f"""store i64 %x, ptr %p
              %a = getelementptr i8, ptr %p, i64 {wires[-1]}
              %ra = ptrtoint ptr %a to i64
              %b = getelementptr i16, ptr %p, i64 {wires[-1]}
              %rb = ptrtoint ptr %b to i64
              %out = xor i64 %ra, %rb
              ret i64 %out
            }}""")
        names.append("demandGraphLoad")
        ir.append("""define i64 @demandGraphLoad(i64 %x, ptr %p) {
          %i = and i64 %x, 7
          %l = and i64 %i, 3
          %r = or i64 %i, 3
          %idx = add i64 %l, %r
          %a = getelementptr i8, ptr %p, i64 %idx
          %v = load i8, ptr %a
          %out = zext i8 %v to i64
          ret i64 %out
        }""")
        for j, (literal, escape) in enumerate([(3, "%l"), (4294967296, "%x")]):
            name = f"demandGraphReject{j}"
            names.append(name)
            ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
              %l = and i64 %x, {literal}
              %r = or i64 %x, {literal}
              %idx = add i64 %l, %r
              %a = getelementptr i8, ptr %p, i64 %idx
              %v = ptrtoint ptr %a to i64
              %out = xor i64 %v, {escape}
              ret i64 %out
            }}""")
        # R95. Compose two GEPs with a read, extension and flag consumer.
        for w in (8, 16, 32):
            for ext in ("sext", "zext"):
                for j, pred in enumerate("eq ne ugt uge ult ule sgt sge slt sle".split()):
                    name = f"demandFlags{w}{ext}{j}"
                    names.append(name)
                    k = -128 if ext == "sext" else (1 << w) - 128
                    end = """br i1 %test, label %yes, label %no
                    yes:
                      ret i64 17
                    no:
                      ret i64 9""" if j % 2 else """%r = zext i1 %test to i64
                      ret i64 %r"""
                    ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
                      %idx = and i64 %x, 1
                      %base = getelementptr i{w}, ptr %p, i64 %idx
                      %field = getelementptr i8, ptr %base, i64 1
                      %v = load i{w}, ptr %field, align 1
                      %wide = {ext} i{w} %v to i64
                      %test = icmp {pred} i64 %wide, {k}
                      {end}
                    }}""")
        for j, (literal, gap) in enumerate([
            (65536, ""), (-1, ""), (128, ""),
            (7, "store i16 0, ptr %p, align 1"),
        ]):
            name = f"demandReject{j}"
            names.append(name)
            ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
              %v = load i16, ptr %p, align 1
              %wide = zext i16 %v to i64
              %test = icmp slt i64 %wide, {literal}
              {gap}
              br i1 %test, label %yes, label %no
            yes:
              ret i64 1
            no:
              ret i64 0
            }}""")
    build_demand_driver(cc, root, names, ir)
    for flags in ([], ["--no-observers"], ["--no-grammar"], ["--no-graphs"], ["--no-fusion"], ["--no-emission"], ["--ssa-reps"], ["--no-compat"], ["--no-demand"]):
        log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", root/"demand.bc",
                      root/"demand.o"], check=True, text=True, capture_output=True).stderr
        counts = list(map(int, re.findall(r"(\d+) demand \w+", log)))
        machine = list(map(int, re.findall(r"(\d+) (?:word results|omitted extensions|short extensions|low joins|low transfers)", log)))
        assert len(machine) == 5, log
        fused = 60 if "x86_64" in header and "--no-fusion" not in flags else 0
        assert f" {fused} fused fields, {fused} fused flags," in log, log
        if "x86_64" in header and flags in (["--no-grammar"], ["--no-graphs"]):
            shared = len(graphs) if "--no-grammar" in flags else 0
            assert f" {shared + int(bool(shared))} address graphs, {shared} shared graphs," in log, log
        if flags in ([], ["--no-observers"]):
            enabled = "x86_64" in header and not flags
            pairs = len(rules) + 2 if enabled else 0
            assert f" {pairs} observer pairs," in log and f" {int(enabled)} observer forks," in log, log
        if flags and flags not in (["--no-observers"], ["--no-fusion"], ["--no-graphs"], ["--no-grammar"]):
            assert not any(machine), log
        else:
            assert machine[1] and machine[3] and machine[4] >= 2, log
            assert bool(machine[0]) == ("aarch64" in header), log
            assert bool(machine[2]) == ("riscv64" in header), log
        disabled = flags not in (["--ssa-reps"], ["--no-compat"])
        assert len(counts) == 5 and (not any(counts) if disabled else counts[1:4] == [12]*3), log
        stats = list(map(int, re.findall(r"(\d+) compatible \w+", log)))
        widths = 2 if "x86_64" in header else 3
        legacy = "--ssa-reps" in flags
        assert f" {3*widths if legacy else 0} feedback phis," in log, log
        assert len(stats) == 5 and (not any(stats) if not legacy else
                                    stats[2:] == [3*widths, widths, widths]), log
        sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/"ref.o",
                       root/"demand.o", "-o", root/"test"])
        sp.check_call([*runner, root/"test"], timeout=30)


def carry_check(cc, runner, header, root):
    """Exercise every generated induction law, both exit states and an escaping step."""
    ir, names = [header], []
    paired = 0
    rows = Path("tools/llvm_carry.h").read_text().splitlines()[5:-1]
    for row in rows:
        first, second, observe, *_ = row.strip(" {},").replace("Instruction::", "").lower().split(", ")
        paired += second != "0"
        for mode in ("collapse", "escape", "retain") if second != "0" else ("collapse", "escape"):
            name = f"demandCarry{len(names)}"
            names.append(name)
            other = "%y" if second != "0" else "%hi"
            q = "%y = phi i64 [ %hi, %entry ], [ %dy, %body ]" if second != "0" else ""
            step = f"%dy = {second} i64 %y, %lo" if second != "0" else ""
            output = {"escape": "%dx", "retain": "%y", "collapse": "%i"}[mode]
            ir.append(f"""define i64 @{name}(i64 %a, ptr %p) {{
            entry:
              %q = getelementptr i64, ptr %p, i64 1
              %lo = load i64, ptr %p
              %hi = load i64, ptr %q
              %count = and i64 %a, 15
              br label %body
            body:
              %x = phi i64 [ %lo, %entry ], [ %dx, %body ]
              {q}
              %i = phi i64 [ %count, %entry ], [ %next, %body ]
              %v = {observe} i64 %x, {other}
              %dx = {first} i64 %x, %a
              {step}
              %next = sub i64 %i, 1
              %done = icmp eq i64 %i, 0
              br i1 %done, label %exit, label %body
            exit:
              store i64 %v, ptr %p
              store i64 {output}, ptr %q
              ret i64 %v
            }}""")
    assert paired and len(rows) > paired
    build_demand_driver(cc, root, names, ir)
    log = sp.run(["build/llvm-object", "--carry", "tools/llvm_covers.json", root/"demand.bc",
                  root/"demand.o"], check=True, text=True, capture_output=True).stderr
    assert list(map(int, re.findall(r"(\d+) (?:carried|paired|retained) views,", log))) == [
        len(rows) + paired, 2 * paired, paired], log
    sp.check_call(["ld.lld", "-static", root/"driver.o", root/"ref.o",
                   root/"demand.o", "-o", root/"test"])
    sp.check_call([*runner, root/"test"], timeout=30)


def cfg_check(cc, runner, header, root):
    """Observe both stored outputs and the counter-dependent return after a diamond."""
    ir, names = [header], []
    for j in range(64):
        name = f"demandCfg{j}"
        names.append(name)
        u, v = ("%b", "%a") if j & 1 else ("%a", "%b")
        m, n = ("%d", "%c") if j & 2 else ("%c", "%d")
        ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
        entry:
          %q = getelementptr i64, ptr %p, i64 1
          %lo = load i64, ptr %p
          %hi = load i64, ptr %q
          %count = and i64 %x, 15
          br label %loop
        loop:
          %a = phi i64 [ {"%lo" if j & 16 else "%hi"}, %entry ], [ %w, %join ]
          %b = phi i64 [ %hi, %entry ], [ {"%extra" if j & 4 else n}, %join ]
          %i = phi i64 [ %count, %entry ], [ %next, %join ]
          %t = and i64 %a, {1 << (j // 4)}
          %cond = icmp eq i64 %t, 0
          br i1 %cond, label %left, label %right
        left:
          %l = add i64 %a, %b
          %r = xor i64 %b, %i
          br label %join
        right:
          %s = sub i64 {u}, %i
          %z = xor i64 {v}, %x
          br label %join
        join:
          %c = phi i64 [ {"%l" if j & 32 else "%a"}, %left ], [ {"%s" if j & 4 else v}, %right ]
          %d = phi i64 [ {"%r" if j & 16 else "%b"}, %left ], [ {"%z" if j & 8 else u}, %right ]
          %w = add i64 {m}, %i
          %extra = xor i64 {n}, %w
          %next = sub i64 %i, 1
          %stop = icmp eq i64 %i, 0
          br i1 %stop, label %exit, label %loop
        exit:
          store i64 %c, ptr %p
          store i64 %d, ptr %q
          %ret = xor i64 %c, %d
          ret i64 %ret
        }}""")
        name = f"demandMulti{j}"
        names.append(name)
        pick = random.Random(j).choice
        left = ("%l", "%r", "%ll", "%a", "%b", "%c")
        right = ("%s", "%z", "%rr", "%a", "%b", "%c")
        ir.append(f"""define i64 @{name}(i64 %x, ptr %p) {{
        entry:
          %q = getelementptr i64, ptr %p, i64 1
          %lo = load i64, ptr %p
          %hi = load i64, ptr %q
          %seed = add i64 %hi, %lo
          %count = and i64 %x, 15
          br label %loop
        loop:
          %a = phi i64 [ %lo, %entry ], [ {pick(left)}, %left ], [ {pick(right)}, %right ]
          %b = phi i64 [ %hi, %entry ], [ {pick(left)}, %left ], [ {pick(right)}, %right ]
          %c = phi i64 [ %seed, %entry ], [ {pick(left)}, %left ], [ {pick(right)}, %right ]
          %i = phi i64 [ %count, %entry ], [ %next, %left ], [ %next, %right ]
          %next = sub i64 %i, 1
          %stop = icmp eq i64 %i, 0
          br i1 %stop, label %exit, label %body
        body:
          %cond = icmp ult i64 %a, %b
          br i1 %cond, label %left, label %right
        left:
          %l = add i64 %a, %b
          %r = xor i64 %b, %c
          %ll = sub i64 %c, %i
          br label %loop
        right:
          %s = sub i64 {u}, %i
          %z = xor i64 {v}, %c
          %rr = add i64 %c, %x
          br label %loop
        exit:
          store i64 %a, ptr %p
          store i64 %b, ptr %q
          ret i64 %c
        }}""")
    build_demand_driver(cc, root, names, ir)
    for flags in ([], ["--cfg-regions"]):
        log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", root/"demand.bc",
                      root/"demand.o"], check=True, text=True, capture_output=True).stderr
        counts = list(map(int, re.findall(r"(\d+) cfg \w+", log)))
        assert len(counts) == 5 and (all(counts) if flags else not any(counts)), log
        sp.check_call(["ld.lld", "-static", root/"driver.o", root/"ref.o",
                       root/"demand.o", "-o", root/"test"])
        sp.check_call([*runner, root/"test"], timeout=30)


def build_demand_driver(cc, root, names, ir):
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root/"demand.bc"], input=text, text=True, check=True)
    sp.run([*cc, "-O1", "-xir", "-c", "-", "-o", root/"ref.o"],
           input=text.replace("@demand", "@refdemand"), text=True, check=True)
    driver = ['typedef unsigned long U;', '#include "linux.h"', "typedef U Fn(U,U*);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"] + [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
      for(U i=0;i<sizeof(f)/sizeof(*f);++i)
        for(U j=0;j<256;++j) {
          U x=j<128 ? 1UL<<(j/2) : random64(), y=j<128 ? ~x : random64(), data[2]={x,y};
          U a=f[i][0](j,data), lo=data[0], hi=data[1];
          data[0]=x; data[1]=y;
          if(a!=f[i][1](j,data) || lo!=data[0] || hi!=data[1])return i+1;
        }
      return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)


def mixed_check(cc, runner, header, root):
    """Instantiate the typed table, including endpoint literals and escaping values."""
    table = Path("tools/llvm_mixed.h").read_text()
    rows = re.findall(r"t.entry\[(\d)\]\[\d+\]\[(\d)\]\[(\d)\].*?// ([\w.]+) ->", table)
    assert len(rows) >= 100
    ir, names = [header], []

    def function(body):
        name = f"mixed{len(names)}"
        names.append(name)
        ir.extend([f"define i64 @{name}(i64 %x, i64 %y, ptr %p) {{", *body, "ret i64 %z", "}"])

    for j, sign, mode, op in rows:
        w = 8 << int(j)
        shift = op in ("shl", "lshr", "ashr")
        limit = w-1 if shift else min(2046, (1 << (w-1))-1)
        for n in ([1, limit] if mode == "1" else [0]):
            t = f"i{w}"
            body = []
            a, b = "%x", "%y"
            if w < 64:
                body += [f"%a = trunc i64 %x to {t}", f"%b = trunc i64 %y to {t}"]
                a, b = "%a", "%b"
            if mode != "0":
                b = str(n)
            elif shift:
                body.append(f"%count = and {t} {b}, {w-1}")
                b = "%count"
            if op != "cast":
                body.append(f"%v = {op.replace('.', ' ')} {t} {a}, {b}")
                a = "%v"
            if op.startswith("icmp"):
                t = "i1"
            body.append(f"%z = {'sext' if int(sign) else 'zext'} {t} {a} to i64")
            function(body)
    for w in (8, 16, 32):
        function(["%q = getelementptr i8, ptr %p, i64 -1",
                  f"%v = load i{w}, ptr %q, align 1", "store i8 0, ptr %q",
                  f"%z = sext i{w} %v to i64"])
    function(["%i = trunc i64 %x to i32", "%q = getelementptr i8, ptr %p, i32 %i",
              "%z = ptrtoint ptr %q to i64"])
    function(["%a = trunc i64 %x to i32", "%b = add i32 %a, 2047",
              "%c = sext i32 %b to i64", "%d = zext i32 %b to i64", "%z = xor i64 %c, %d"])
    function(["%a = trunc i64 %x to i32", "%c = icmp slt i32 %a, 0",
              "br i1 %c, label %neg, label %pos", "neg:", "ret i64 %y",
              "pos:", "%z = add i64 %x, 1"])
    function(["%a = trunc i64 %x to i32", "%b = add i32 %a, 1",
              "%neg = icmp slt i32 %a, 0", "br i1 %neg, label %l, label %r",
              "l:", "store i64 %y, ptr %p", "br label %r", "r:", "%z = sext i32 %b to i64"])
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root/"mixed.bc"], input=text, text=True, check=True)
    sp.run([*cc, "-O1", "-xir", "-c", "-", "-o", root/"ref.o"],
           input=text.replace("@mixed", "@refmixed"), text=True, check=True)
    driver = ['typedef unsigned long U;', '#include "linux.h"', "typedef U Fn(U,U,U*);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"] + [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
      for(U i=0;i<sizeof(f)/sizeof(*f);++i)
        for(U j=0;j<128;++j) {
          U x=j<64 ? 1UL<<j : random64(), y=j<64 ? ~x : random64(), data[2]={x,y};
          U a=f[i][0](x,y,data+1), lo=data[0], hi=data[1];
          data[0]=x; data[1]=y;
          if(a!=f[i][1](x,y,data+1) || lo!=data[0] || hi!=data[1])return 1;
        }
      return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    for flags in ([], ["--no-mixed"]):
        log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", root/"mixed.bc",
                      root/"mixed.o"], check=True, text=True, capture_output=True).stderr
        counts = list(map(int, re.findall(r"(\d+) mixed \w+", log)))
        assert len(counts) == 4 and (not any(counts) if flags else all(counts)), log
        sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/"ref.o",
                       root/"mixed.o", "-o", root/"test"])
        sp.check_call([*runner, root/"test"], timeout=30)
    print("RV64", len(names), "mixed regions")


def partial_check(cc, runner, header, root):
    """Observe one result through a clobbering call and another at return."""
    table = Path("tools/llvm_regional.h").read_text()
    ops = [s.lower() for s in re.findall(r"\{Instruction::(\w+), 0x", table)]
    plans = [tuple(map(int, p)) for p in re.findall(r"\{(\d+), (\d+), (\d+)\}", table)]
    rows = re.findall(r"^  \{([\d,]+)\},", table.split("regionalPair[]")[1], re.M)
    assert len(rows) == len(plans)
    ir = [header, "declare void @observe(ptr, i64)"]
    names = []
    for w in (32, 64):
        for first, row in enumerate(rows):
            for second, rule in enumerate(map(int, row.split(","))):
                if not rule:
                    continue
                name = f"pair{len(names)}"
                names.append(name)
                ir += [f"define i64 @{name}(i64 %a, ptr %p) {{", "%b = load i64, ptr %p"]
                if w == 32:
                    ir += ["%x = trunc i64 %a to i32", "%y = trunc i64 %b to i32"]
                for prefix, state in (("l", first), ("r", second)):
                    values = {0: "%x", 1: "%y"} if w == 32 else {0: "%a", 1: "%b"}

                    def build(k):
                        if k not in values:
                            code, l, r = plans[k]
                            ir.append(f"%{prefix}{k} = {ops[code]} i{w} {build(l)}, {build(r)}")
                            values[k] = f"%{prefix}{k}"
                        return values[k]

                    result = build(state)
                    if w == 32:
                        ir.append(f"%{prefix}z = zext i32 {result} to i64")
                        result = f"%{prefix}z"
                    if prefix == "l":
                        ir.append(f"call void @observe(ptr %p, i64 {result})")
                    else:
                        ir += [f"ret i64 {result}", "}"]
    assert len(names) > 500
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root/"pairs.bc"], input=text, text=True, check=True)
    sp.run([*cc, "-O1", "-xir", "-c", "-", "-o", root/"ref.o"],
           input=text.replace("@pair", "@refpair"), text=True, check=True)
    driver = ['typedef unsigned long U;', '#include "linux.h"', "typedef U Fn(U,U*);",
              "void observe(U *p, U x) { *p=x; }"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"]
    driver += [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
      for(U i=0;i<sizeof(f)/sizeof(*f);++i)
        for(U j=0;j<128;++j) {
          U x=j<64 ? 1UL<<j : random64(), a=j<64 ? ~x : random64(), b=a;
          U first=f[i][0](x,&a), second=f[i][1](x,&b);
          if(first!=second || a!=b)return 1;
        }
      return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    for flags in ([], ["--no-partial"]):
        log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", root/"pairs.bc",
                      root/"pairs.o"], check=True, text=True, capture_output=True).stderr
        match = re.search(r"(\d+) multi-output cuts, (\d+) live outputs, (\d+) shared results", log)
        assert match, log
        count, live, shared = map(int, match.groups())
        if flags:
            assert count == live == shared == 0
        else:
            assert count > 0 and live == 2*count and shared == count, log
            print("RV64", len(names), "pairs,", count, "joint reductions")
        sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/"ref.o",
                       root/"pairs.o", "-o", root/"test"])
        sp.check_call([*runner, root/"test"], timeout=30)


def regional_check(cc, runner, header, root):
    """Expose every retained transition and exercise interior cuts and escapes."""
    # An apparently cheap expression can duplicate a shared node. Reject
    # growth at the complete root, including in the leaf fast path.
    shared = header + """define i64 @shared(i64 %x, i64 %y) {
      %a = or i64 %x, %y
      %b = or i64 %a, %y
      %c = add i64 %b, %a
      %d = and i64 %c, %a
      %e = xor i64 %b, %d
      ret i64 %e
    }"""
    sp.run(["llvm-as", "-o", root/"shared.bc"], input=shared, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root/"shared.bc",
                  root/"shared.o"], check=True, text=True, capture_output=True).stderr
    assert " 1 regional leaves, 0 regional cuts, 0 regional savings," in log, log
    size = sp.check_output(["llvm-size", root/"shared.o"], text=True)
    assert int(size.splitlines()[-1].split()[0]) <= 24
    table = Path("tools/llvm_regional.h").read_text()
    ops = [s.lower() for s in re.findall(r"\{Instruction::(\w+), 0x", table)]
    plans = [tuple(map(int, p)) for p in re.findall(r"\{(\d+), (\d+), (\d+)\}", table)]
    rows = re.findall(r"^    \{([\d,]+)\},", table, re.M)
    assert len(rows) == len(ops)*len(plans)
    ir = [header]
    names = []

    def start():
        names.append(f"case{len(names)}")
        ir.append(f"define i64 @{names[-1]}(i64 %x, i64 %y, i64 %z) {{")

    for j, row in enumerate(rows):
        op, a = divmod(j, len(plans))
        for b, target in enumerate(map(int, row.split(","))):
            if target == 255:
                continue
            start()
            values = {0: "%x", 1: "%y"}

            def build(k):
                if k not in values:
                    code, l, r = plans[k]
                    ir.append(f"%v{k} = {ops[code]} i64 {build(l)}, {build(r)}")
                    values[k] = f"%v{k}"
                return values[k]

            ir += [f"%v = {ops[op]} i64 {build(a)}, {build(b)}",
                   "%r = xor i64 %v, %z", "ret i64 %r", "}"]
    assert len(names) > 3000
    for escape in (False, True):
        start()
        ir += ["%a = add i64 %x, %y", "%b = sub i64 %a, %x", "%s = shl i64 %b, 3",
               "%r = xor i64 %s, " + ("%a" if escape else "%z"), "ret i64 %r", "}"]
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root/"regional.bc"], input=text, text=True, check=True)
    sp.run([*cc, "-O1", "-xir", "-c", "-", "-o", root/"ref.o"],
           input=text.replace("@case", "@refcase"), text=True, check=True)
    driver = ['typedef unsigned long U;', '#include "linux.h"', "typedef U Fn(U,U,U);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"]
    driver += [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
      for(U i=0;i<sizeof(f)/sizeof(*f);++i)
        for(U j=0;j<64;++j) {
          U x=j<4 ? j : random64(), y=j<4 ? ~j : random64(), z=random64();
          if(f[i][0](x,y,z)!=f[i][1](x,y,z))return 1;
        }
      return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    for flags in ([], ["--leaf-only"]):
        log = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", root/"regional.bc",
                      root/"regional.o"], check=True, text=True, capture_output=True).stderr
        assert f" {len(names)-2} regional leaves," in log, log
        assert f" {int(not flags)} regional cuts," in log, log
        sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/"ref.o",
                       root/"regional.o", "-o", root/"test"])
        sp.check_call([*runner, root/"test"], timeout=30)
    print("RV64", len(names), "regional functions matched Clang in both modes")


def output_check(cc, header, root):
    """Observe the arithmetic result, a materialized bit and a second decision."""
    ir, names = [header], []
    for line in Path("tools/llvm_outputs.h").read_text().splitlines():
        form = re.search(r"t.forms\[(\d)\]\[regionOp\(Instruction::(\w+)\)\]\[(\d)\]", line)
        if form:
            wide, op, flip = form.groups()
        entry = re.search(r"f.cc\[(\d)\]\[(\d)\]\[CmpInst::ICMP_(\w+)", line)
        if not entry or flip == "1":
            continue
        i, j, pred = entry.groups()
        name = f"plan{len(names)}"
        names.append(name)
        ir += [f"define i64 @{name}(i64 %x, i64 %y) {{", "entry:"]
        w, a, b = "i64", "%x", "%y"
        if wide == "0":
            ir += ["%a = trunc i64 %x to i32", "%b = trunc i64 %y to i32"]
            w, a, b = "i32", "%a", "%b"
        nodes = ["0", a, b, "%z"]
        ir += [f"%z = {op.lower()} {w} {a}, {b}",
               f"%p = icmp {pred.lower()} {w} {nodes[int(i)]}, {nodes[int(j)]}",
               f"%q = icmp slt {w} %z, 0"]
        if len(names) % 2:
            ir += ["br i1 %q, label %yes, label %no", "yes:", "br label %end",
                   "no:", "br label %end", "end:", "%v = phi i64 [17, %yes], [0, %no]"]
        else:
            # Half these runs must stop at the nonzero literal. A later
            # eligible comparison must not read flags across the fallback.
            bound = 7 if len(names) % 4 else 0
            ir += [f"%c = icmp eq {w} %z, {bound}", f"%d = icmp ne {w} %z, 0",
                   "%m = zext i1 %q to i64", "%n = zext i1 %c to i64",
                   "%o = zext i1 %d to i64", "%h = shl i64 %n, 2",
                   "%l = shl i64 %o, 3", "%g = add i64 %h, %l", "%v = add i64 %m, %g"]
        if wide == "0":
            ir.append("%r = zext i32 %z to i64")
        value = "%z" if wide == "1" else "%r"
        ir += ["%u = zext i1 %p to i64", "%t = shl i64 %u, 5",
               f"%s = xor i64 {value}, %t", "%res = add i64 %s, %v", "ret i64 %res", "}"]
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "outputs.bc"], input=text, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "outputs.bc",
                  root / "machine.o"], text=True, capture_output=True, check=True).stderr
    assert "output bundles" in log, log
    bundles, tests, branches = map(int, re.search(
        r"(\d+) output bundles, (\d+) output tests, (\d+) output branches", log).groups())
    assert bundles == len(names) and branches == bundles // 2, log
    assert tests == 2 * bundles + 2 * (bundles // 4), log
    check_literal_driver(cc, root, names, text)
    print(f"x86_64 {len(names)} functions matched Clang, {bundles} bundles, {tests} tests, {branches} branches")


def layout_check(cc, header, root):
    """Vary distance to first use and entry size around a hot backedge."""
    ir, names = [header], []
    for count in range(1, 7):
        for gap in range(16):
            name = f"plan{len(names)}"
            names.append(name)
            ir += [f"define i64 @{name}(i64 %x, i64 %y) {{", "entry:",
                   "%skip = icmp eq i64 %y, 0",
                   "br i1 %skip, label %exit, label %start", "start:",
                   f"%s = shl i64 %x, {count}"]
            v = "%y"
            for j in range(gap):
                ir.append(f"%t{j} = lshr i64 {v}, {j+1}")
                v = f"%t{j}"
            ir += [f"%initial = add i64 %s, {v}", "br label %loop", "loop:",
                   "%i = phi i64 [0, %start], [%next, %loop]",
                   "%p = phi i64 [%initial, %start], [%q, %loop]",
                   "%q = xor i64 %p, %x", "%next = add i64 %i, 1",
                   "%more = icmp ult i64 %next, 7",
                   "br i1 %more, label %loop, label %exit", "exit:",
                   "%r = phi i64 [%x, %entry], [%q, %loop]", "ret i64 %r", "}"]
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "layout.bc"], input=text, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "layout.bc",
                  root / "machine.o"], text=True, capture_output=True, check=True).stderr
    assert f" {len(names)} aligned loops," in log, log
    hits, deps, short = map(int, re.search(
        r"(\d+) layout choices, (\d+) dependent choices, (\d+) compact choices", log).groups())
    assert 0 < short < hits and 0 < deps < hits, log
    assembly = sp.check_output(["llvm-objdump", "-d", "--no-show-raw-insn", root / "machine.o"],
                               text=True)
    backedges = re.findall(r"\bjb\s+0x([0-9a-f]+)", assembly)
    assert len(backedges) == len(names) and all(int(pc, 16) % 16 == 0 for pc in backedges)
    check_literal_driver(cc, root, names, text)
    print(f"x86_64 {len(names)} aligned loop functions matched Clang, {short}/{hits} compact")


def chain_check(cc, header, root):
    """Vary the order of a switch, a join with a critical edge and an inner loop."""
    ir, names = [header], []
    for profile in ("", ", !prof !0"):
        blocks = [
            """outer:
              %a = phi i64 [%x, %entry], [%b, %latch]
              %b = phi i64 [%y, %entry], [%out, %latch]
              %i = phi i64 [0, %entry], [%next, %latch]
              %op = and i64 %b, 3
              switch i64 %op, label %inner [i64 0, label %left i64 1, label %join]""",
            "left: %v = add i64 %a, %b\n br label %join",
            """inner:
              %k = phi i64 [3, %outer], [%dec, %inner]
              %p = phi i64 [%a, %outer], [%q, %inner]
              %dec = sub i64 %k, 1
              %q = xor i64 %p, %b
              %again = icmp ne i64 %dec, 0
              br i1 %again, label %inner, label %join""" + profile,
            """join:
              %out = phi i64 [%b, %outer], [%v, %left], [%q, %inner]
              %done = icmp eq i64 %out, 0
              br i1 %done, label %stop, label %latch""",
            "stop: ret i64 %a",
            """latch:
              %next = add i64 %i, 1
              %more = icmp ult i64 %next, 17
              br i1 %more, label %outer, label %exit""",
            "exit: ret i64 %out",
        ]
        for j in range(len(blocks)):
            name = f"plan{len(names)}"
            names.append(name)
            ir += [f"define i64 @{name}(i64 %x, i64 %y) {{", "entry: br label %outer",
                   *blocks[j:], *blocks[:j], "}"]
    text = "\n".join([*ir, '!0 = !{!"branch_weights", i32 90, i32 10}'])
    bc = root / "chain.bc"
    sp.run(["llvm-as", "-o", bc], input=text, text=True, check=True)
    for option in ([], ["--chain-blocks"]):
        log = sp.run(["build/llvm-object", *option, "tools/llvm_covers.json", bc,
                      root / "machine.o"], stderr=sp.PIPE, text=True, check=True).stderr
        edges = int(re.search(r"(\d+) chain edges", log)[1])
        assert edges >= len(names) if option else edges == 0
        check_literal_driver(cc, root, names, text)
    print(f"x86_64 {len(names)} nested loops matched Clang, {edges} chain edges")


def loop_spill_check(cc, header, root):
    """Permuted phi inputs, aliasing addresses and a second bank of spill slots."""
    ir, names = [header], []
    rng = random.Random(148)
    for size in (10, 14, 18, 24, 32, 84):
        for trial in range(4):
            name = f"plan{len(names)}"
            names.append(name)
            ir += [f"define i64 @{name}(i64 %x, i64 %y) {{", "entry:",
                   "%base = alloca [64 x i64], align 8"]
            for i in range(size):
                ir.append(f"%v{i} = add i64 %x, {rng.getrandbits(32)}")
            ir += ["br label %loop", "loop:", "%iter = phi i64 [0, %entry], [%next, %join]"]
            for i, j in enumerate(rng.sample(range(size), size)):
                ir.append(f"%p{i} = phi i64 [%v{i}, %entry], [%out{j}, %join]")
            ir += ["%idx = and i64 %p0, 63", "%a = getelementptr i64, ptr %base, i64 %idx",
                   "store i64 %p1, ptr %a", "%old = load i64, ptr %a",
                   "%flag = trunc i64 %old to i1", "br i1 %flag, label %left, label %right",
                   "left:", "store i64 %y, ptr %a", "br label %join",
                   "right:", "br label %via", "via:", "br label %tail",
                   "tail:", "br label %join", "join:",
                   "%z = phi i64 [%p1, %left], [%p2, %tail]", "%new = load i64, ptr %a"]
            # A second use after the chain keeps the narrow values live
            # beyond the point where an early register copy is useful.
            v = "%new"
            widths = []
            for i in range(size):
                op = rng.choice(("add", "sub", "xor", "mul"))
                w = rng.choice((8, 16, 32))
                widths.append(w)
                ir += [f"%small{i} = trunc i64 %p{i} to i{w}",
                       f"%wide{i} = sext i{w} %small{i} to i64",
                       f"%mix{i} = {op} i64 %wide{i}, {v}",
                       f"%out{i} = add i64 %mix{i}, %z"]
                v = f"%out{i}"
            ir += ["%next = add i64 %iter, 1", "%again = icmp ult i64 %next, 9",
                   "br i1 %again, label %loop, label %exit", "exit:"]
            for i, w in enumerate(widths):
                ir += [f"%last{i} = zext i{w} %small{i} to i64",
                       f"%sum{i} = add i64 %last{i}, {v}"]
                v = f"%sum{i}"
            ir += [f"ret i64 {v}", "}"]
    # Several short-lived integer values compete with loop-carried
    # variables. Read the result across the next iteration as well.
    for count in (12, 16, 22):
        name = f"plan{len(names)}"
        names.append(name)
        ir += [f"define i64 @{name}(i64 %x, i64 %y) {{", "entry:"]
        for i in range(count):
            ir.append(f"%start{i} = xor i64 %x, {i+33}")
        ir += ["br label %loop", "loop:", "%k = phi i64 [0, %entry], [%next, %loop]"]
        for i in range(count):
            ir.append(f"%p{i} = phi i64 [%start{i}, %entry], [%v{(i+3)%count}, %loop]")
        for i in range(count):
            ir += [f"%diff{i} = sub i64 %p{i}, %p{(i+1)%count}",
                   f"%shift{i} = lshr i64 %diff{i}, {i+1}",
                   f"%v{i} = xor i64 %shift{i}, %p{(i+7)%count}"]
        ir += ["%next = add i64 %k, 1", "%again = icmp ult i64 %next, 11",
               "br i1 %again, label %loop, label %end", "end:"]
        value = "%y"
        for i in range(count):
            ir.append(f"%r{i} = add i64 %v{i}, {value}")
            value = f"%r{i}"
        ir += [f"ret i64 {value}", "}"]
    text = "\n".join(ir)
    bc = root / "spill.bc"
    sp.run(["llvm-as", "-o", bc], input=text, text=True, check=True)
    for options in ([], ["--loop-spills"], ["--loop-spills", "--chain-blocks"],
                    ["--loop-spills", "--chain-blocks", "--bitstream"]):
        log = sp.run(["build/llvm-object", *options, "tools/llvm_covers.json", bc,
                      root / "machine.o"], stderr=sp.PIPE, text=True, check=True).stderr
        for counter in ("joined slots", "prefix reads", "weighted addresses"):
            assert bool(re.search(r"[1-9]\d* " + counter, log)) == bool(options), log[:500]
        assert bool(re.search(r"[1-9]\d* temporary ranges", log)) == ("--bitstream" in options), log[:500]
        if "--chain-blocks" in options:
            assert re.search(r"[1-9]\d* chain edges", log)
        check_literal_driver(cc, root, names, text)
    print(f"x86_64 {len(names)} loop spill tests matched Clang")


def inline_choice_check(cc, header, root):
    """Compare tied pointer outputs under pressure, including aliased inputs."""
    asm = (r'asm "cmp $1, $2\0Acmova $3, $0\0A", '
           '"=r,r,r,r,0,~{dirflag},~{fpsr},~{flags}"')
    names, ir = [], [header]
    for rhs in ("%r", "%l", "0", "-2147483648"):
        for yes, no in (("%a", "%b"), ("%b", "%a"), ("%a", "%a"), ("%a", "null")):
            name = f"plan{len(names)}"
            names.append(name)
            ir += [f"define i64 @{name}(i64 %x, i64 %y) {{",
                   "%l = trunc i64 %x to i32", "%r = trunc i64 %y to i32",
                   "%a = inttoptr i64 %x to ptr", "%b = inttoptr i64 %y to ptr"]
            for i in range(15):
                ir.append(f"%v{i} = add i64 %x, {i+1}")
            ir += [f"%p = call ptr {asm}(i32 %l, i32 {rhs}, ptr {yes}, ptr {no})",
                   "%w = ptrtoint ptr %p to i64", "%z = add i64 %w, %y"]
            value = "%z"
            for i in range(15):
                ir.append(f"%s{i} = xor i64 %v{i}, {value}")
                value = f"%s{i}"
            ir += [f"ret i64 {value}", "}"]
    bc = root / "choice.bc"
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", bc], input=text, text=True, check=True)
    flags = ["--loop-spills", "--bitstream"]
    for options in ([], flags[:1], flags[1:], flags):
        log = sp.run(["build/llvm-object", *options, "tools/llvm_covers.json", bc,
                      root / "machine.o"], stderr=sp.PIPE, text=True, check=True).stderr
        count = len(names) if options == flags else 0
        assert f", {count} direct asm," in log, log[:600]
        check_literal_driver(cc, root, names, text)

    # A superficially similar operation must not bypass the assembly contract.
    for alt in ("asm alignstack", "asm inteldialect", "asm sideeffect alignstack"):
        sp.run(["llvm-as", "-o", bc], input=text.replace("asm \"", alt+' "'),
               text=True, check=True)
        job = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", bc,
                      root / "unsupported.o"], capture_output=True, text=True)
        assert job.returncode and "unsupported asm contract" in job.stderr, job.stderr
    print(f"x86_64 {len(names)} inline pointer choices matched Clang")


def large_mask_check(cc, header, root):
    """Exercise both a partial word and a complete 64-bit lane mask."""
    ir, names = [header], []
    for w in (48, 64):
        name = f"plan{w}"
        names.append(name)
        vector = f"<{w} x i16>"
        constants = ", ".join(f"i16 {(j * 1009) % 65536}" for j in range(w))
        ir += [f"define i64 @{name}(i64 %x, i64 %y) {{",
               "%n = trunc i64 %x to i16",
               f"%seed = insertelement {vector} poison, i16 %n, i32 0",
               f"%v = shufflevector {vector} %seed, {vector} poison, <{w} x i32> zeroinitializer",
               f"%cmp = icmp ult {vector} %v, <{constants}>",
               f"%bits = bitcast <{w} x i1> %cmp to i{w}"]
        if w < 64:
            ir.append(f"%out = zext i{w} %bits to i64")
        ir += ["ret i64 " + ("%bits" if w == 64 else "%out"), "}"]
    text = "\n".join(ir)
    bc = root / "lanes.bc"
    sp.run(["llvm-as", "-o", bc], input=text, text=True, check=True)
    sp.check_call(["build/llvm-object", "tools/llvm_covers.json", bc, root / "machine.o"])
    check_literal_driver(cc, root, names, text)


def check_literal_driver(cc, root, names, text):
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root / "oracle.o"],
           input=text.replace("@plan", "@refplan"), text=True, check=True)
    driver = [TYPES, '#include "linux.h"', "typedef U Fn(U,U);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"]
    driver += [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
        U s=0;
        for(U k=0;k<sizeof(f)/sizeof(*f);++k)
          for(U i=0;i<512;++i){
            U x=i<64 ? 1UL<<i : s;
            s=s*6364136223846793005UL+1;
            U y=i<64 ? 0 : s;
            if(f[k][0](x,y)!=f[k][1](x,y))return 1;
          }
        return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O1", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "machine.o",
                   root / "oracle.o", "-o", root / "machine"])
    sp.check_call([root / "machine"], timeout=30)


def machine_check(cc, header, root):
    """Exercise each generated key with a dying and a live source."""
    table = Path("tools/llvm_machine.h").read_text()
    ir, names = [header], []
    for line in table.splitlines():
        if match := re.search(r"case Instruction::(\w+) \* 64 \+ (\d+)", line):
            op, w = match[1].lower(), int(match[2])
        if not (match := re.search(r"case (\d+)ULL:", line)):
            continue
        for keep in (False, True):
            name = f"plan{len(names)}"
            names.append(name)
            ir.append(f"define i64 @{name}(i64 %x, i64 %y) {{")
            if w == 32:
                ir.extend(["%l = trunc i64 %x to i32", "%r = trunc i64 %y to i32"])
            args = "%l, %r" if w == 32 else "%x, %y"
            ir.append(f"%a = xor i{w} {args}")
            ir.append(f"%b = {op} i{w} %a, {match[1]}")
            if keep:
                ir.append(f"%c = add i{w} %a, %b")
            value = "%c" if keep else "%b"
            if w == 32:
                ir.append(f"%z = zext i32 {value} to i64")
                value = "%z"
            ir.extend([f"ret i64 {value}", "}"])
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "machine.bc"], input=text, text=True, check=True)
    stats = []
    for options in (["--no-machine-plans"], []):
        log = sp.run(["build/llvm-object", *options, "tools/llvm_covers.json", root / "machine.bc",
                      root / "machine.o"], text=True, capture_output=True, check=True).stderr
        stats.append(tuple(map(int, re.search(
            r"(\d+) machine plans, (\d+) two-step plans, (\d+) estimated savings", log).groups())))
    expected = len(re.findall(r"MachinePlan\{\d+,\d+,[1-9]", table))
    assert stats[0] == (0, 0, 0) and stats[1][0] == expected and min(stats[1]), stats
    check_literal_driver(cc, root, names, text)
    print(f"x86_64 {len(names)} literal functions matched Clang, {stats[1]}")


def representation_check(cc, header, root):
    """Differentially execute each predicate, including arbitrary upper bits."""
    names, ir = [], [header]
    for w in (8, 16, 32, 64):
        for pred in "eq ne ugt uge ult ule sgt sge slt sle".split():
            for mode in ("canonical", "slice", "left", "right", "nonadjacent"):
                if mode == "slice" and w == 64:
                    continue
                name = f"operand{len(names)}"
                names.append(name)
                ir.append(f"define i64 @{name}(i64 %x,i64 %y,ptr %p) {{")
                a, b = "%x", "%y"
                if w < 64:
                    ir.append(f"%a = trunc i64 %x to i{w}")
                    a = "%a"
                    if mode in ("canonical", "slice"):
                        ir.append(f"%b = trunc i64 %y to i{w}")
                        b = "%b"
                if mode == "canonical":
                    ir.append("%gap = add i64 %x, 1")
                elif mode != "slice":
                    ir.append(f"%m = load i{w}, ptr %p, align 1")
                    if mode == "nonadjacent":
                        ir.append("%gap = add i64 %x, 1")
                    b = "%m"
                    if mode == "left":
                        a, b = b, a
                ir.extend([f"%c = icmp {pred} i{w} {a}, {b}",
                           "%r = zext i1 %c to i64", "ret i64 %r", "}"])
    names.append("operandDelayed")
    ir.append("""define i64 @operandDelayed(i64 %x,i64 %y,ptr %p) {
        %m = load i64, ptr %p
        %c = icmp eq i64 %m, %x
        store i64 %x, ptr %p
        br i1 %c, label %yes, label %no
    yes:
        ret i64 1
    no:
        ret i64 0
    }""")
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "operand.bc"], input=text, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "operand.bc",
                  root / "operand.o"], text=True, capture_output=True, check=True).stderr
    assert " 30 low slices," in log and " 80 operand loads," in log, log
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root / "oracle.o"],
           input=text.replace("@operand", "@refoperand"), text=True, check=True)
    driver = [TYPES, '#include "linux.h"', "typedef U Fn(U,U,U*);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"]
    driver += [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
        U s=0;
        for(U k=0;k<sizeof(f)/sizeof(*f);++k)
          for(U i=0;i<512;++i){
            U a=s;
            s=s*6364136223846793005UL+1;
            U b=i%3 ? s : a^(1UL<<(i%64));
            U u=b, v=b;
            if(f[k][0](a,b,&u)!=f[k][1](a,b,&v) || u!=v)return 1;
          }
        return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O1", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "operand.o",
                   root / "oracle.o", "-o", root / "operand"])
    sp.check_call([root / "operand"], timeout=30)
    print(f"x86_64 {len(names)} operand functions matched Clang")


def parameter_check(cc, header, root):
    """Exercise every rule, both sides of every guard and longer compositions."""
    import operator
    table = Path("tools/llvm_parameters.h").read_text()
    ops = [""] + [s.lower() for s in re.findall(r"== Instruction::(\w+)", table)]
    evaluate = dict(add=operator.add, sub=operator.sub, mul=operator.mul,
                    xor=operator.xor, **{"and": operator.and_, "or": operator.or_})
    mask = (1 << 64) - 1
    names, ir = [], [header]
    hits = guards = 0

    def case(body, accepted=True):
        nonlocal hits
        name = f"parameter{len(names)}"
        names.append(name)
        hits += accepted
        ir.append(f"define i64 @{name}(i64 %x,i64 %y,i64 %z,i64 %u,i64 %v) {{")
        ir.extend(body)
        ir.append("ret i64 %out\n}")

    rows = re.findall(r"t\.(\w+)((?:\[\d+\])+) = \{([0-9, ]+)\};", table)
    assert rows and len(rows) == table.count("  t.")
    for family, key, fields in rows:
        op, f, *extra = map(int, re.findall(r"\d+", key))
        recipe = list(map(int, fields.split(",")))
        if family == "guard":
            test, match, _, _ = recipe
            grid = [1, 2, 3, 5, 8, 15, mask - 1, mask - 2, 1 << 63, 1 << 62]
            for want in (False, True):
                k, l = next((a, b) for a in grid for b in grid if a != b and
                            (evaluate[ops[test]](a, b) & mask == (0, a, b, mask)[match]) == want)
                case([f"%t = {ops[f]} i64 %x, {k}", f"%out = {ops[op]} i64 %t, {l}"], want)
                guards += want
        elif family == "chain":
            for k, l in [(13, 7), (mask - 3, 1 << 63)]:
                case([f"%t = {ops[f]} i64 %x, {k}", f"%out = {ops[op]} i64 %t, {l}"])
        elif family == "carry":
            args = "%x, %t" if extra[0] else "%t, %y"
            var = "%y" if extra[0] else "%x"
            case([f"%t = {ops[f]} i64 {var}, 13", f"%s = {ops[op]} i64 {args}",
                  f"%out = {ops[recipe[1]]} i64 %s, 7"])
        else:
            assert family in ("pair", "shared")
            k, l = ("%z", "%z") if family == "shared" else ("13", "7")
            case([f"%a = {ops[f]} i64 %x, {k}", f"%b = {ops[extra[0]]} i64 %y, {l}",
                  f"%out = {ops[op]} i64 %a, %b"])
    case(["%a = add i64 %x, 13", "%b = add i64 %a, %y", "%c = add i64 %b, %z",
          "%d = add i64 %c, %u", "%e = add i64 %d, %v", "%out = add i64 %e, 7"])
    case(["%a = add i64 %x, 2147483647", "%out = add i64 %a, 1"], False)
    case(["%a = xor i64 %x, 13", "%b = xor i64 %a, 7", "%out = add i64 %a, %b"], False)
    def compile_cases():
        text = "\n".join(ir)
        sp.run(["llvm-as", "-o", root / "parameters.bc"], input=text, text=True, check=True)
        log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "parameters.bc",
                      root / "parameters.o"], text=True, capture_output=True, check=True).stderr
        return text, log

    _, log = compile_cases()
    assert f" {hits} parameter cuts," in log and f" {guards} parameter guards," in log, log
    directed = len(names)

    # Stress mixed operator paths, repeated operands and escaping values.
    rand = random.Random(82)
    for _ in range(1024):
        values = ["%x", "%y", "%z", "%u", "%v"]
        body = []
        key = rand.choice(ops[1:])
        count = rand.randrange(3, 13)
        for i in range(count):
            op = rand.choice(ops[1:]) if rand.randrange(4) == 0 else key
            a = values[-1] if rand.randrange(4) else rand.choice(values)
            b = (rand.choice(values) if rand.randrange(2) else
                 str(rand.choice([rand.randrange(1 << 64), rand.randrange(65536), -1, 0, 1])))
            name = "%out" if i == count - 1 else f"%r{i}"
            body.append(f"{name} = {op} i64 {a}, {b}")
            values.append(name)
        case(body, False)
    text, log = compile_cases()
    stats = re.search(r"\d+ parameter cuts, \d+ parameter removals, \d+ parameter guards", log)
    assert stats, log
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root / "oracle.o"],
           input=text.replace("@parameter", "@refparameter"), text=True, check=True)
    driver = [TYPES, '#include "linux.h"', "typedef U Fn(U,U,U,U,U);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"]
    driver += [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
        U s=0;
        for(U k=0;k<sizeof(f)/sizeof(*f);++k)
          for(U i=0;i<512;++i){
            U a=i<2 ? 0-i : s;
            U b=(s=s*6364136223846793005UL+1);
            U c=(s=s*6364136223846793005UL+1);
            U d=(s=s*6364136223846793005UL+1);
            U e=(s=s*6364136223846793005UL+1);
            if(f[k][0](a,b,c,d,e)!=f[k][1](a,b,c,d,e))return 1;
            s=s*6364136223846793005UL+1;
          }
        return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O1", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "parameters.o",
                   root / "oracle.o", "-o", root / "parameters"])
    sp.check_call([root / "parameters"], timeout=30)
    print(f"x86_64 {directed} directed and {len(names) - directed} random functions matched Clang, {stats[0]}")


def grammar_check(cc, header, root):
    """Build a witness DAG from every grammar edge, including shared children."""
    table = Path("tools/llvm_grammar.h").read_text()
    ops = [x.lower() for x in re.findall(r"\{Instruction::(\w+),", table)]
    states = [tuple(map(int, r)) for r in re.findall(
        r"\{(-?\d+), (\d+), (\d+), \d+, \d+, (\d+)ULL\}", table)]
    edges = re.findall(r"t.next\[(\d+)\]\[(\d+)\]\[(\d+)\]", table)
    assert len(edges) == table.count("t.next[") and states and edges
    ir, names = [header], []
    for row in edges:
        op, l, r = map(int, row)
        name = f"dag{len(names)}"
        names.append(name)
        ir.append(f"define i64 @{name}(i64 %x, i64 %y) {{")
        mask = states[l][-1] | states[r][-1]
        values = {0: "%x", 1: "%y"}
        for i, (k, a, b, _) in enumerate(states):
            if mask & (1 << i):
                ir.append(f"%v{i} = {ops[k]} i64 {values[a]}, {values[b]}")
                values[i] = f"%v{i}"
        ir += [f"%out = {ops[op]} i64 {values[l]}, {values[r]}", "ret i64 %out", "}"]
    # Keep a shared result live outside the cut and pass an arbitrary literal.
    names.append("dagShared")
    ir.append("""define i64 @dagShared(i64 %x, i64 %y) {
        %a = xor i64 %x, 123456789
        %b = sub i64 %y, %a
        %c = add i64 %b, %a
        %d = xor i64 %c, %a
        ret i64 %d
    }""")
    # Exercise every width pair, including rejected full-width extensions,
    # mixed signs and wrapping literals. Keep the driver ABI at i64.
    for w in (8, 16, 32):
        def narrow(body, bits):
            name = f"dag{len(names)}"
            names.append(name)
            ir.extend([f"define i64 @{name}(i64 %x, i64 %y) {{",
                       f"%a = trunc i64 %x to i{w}", f"%b = trunc i64 %y to i{w}", *body])
            if bits == 64:
                ir.append("ret i64 %out")
            else:
                ir.extend([f"%z = zext i{bits} %out to i64", "ret i64 %z"])
            ir.append("}")

        for op in ops:
            for second in ops:
                for k in (1, (1 << w) - 1, 1 << (w - 1)):
                    narrow([f"%p = {op} i{w} %a, {k}", f"%out = {second} i{w} %p, 1"], w)
            for wide in (16, 32, 64):
                if wide <= w:
                    continue
                for left in ("zext", "sext"):
                    for right in ("zext", "sext"):
                        pair = [f"%l = {left} i{w} %a to i{wide}",
                                f"%r = {right} i{w} %b to i{wide}"]
                        narrow(pair + [f"%out = {op} i{wide} %l, %r"], wide)
                        narrow(pair + [f"%t = {op} i{wide} %l, %r",
                                       f"%out = trunc i{wide} %t to i{w}"], w)
        narrow([f"%p = add i{w} %a, %b", f"%out = sub i{w} %p, %b"], w)
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "grammar.bc"], input=text, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "grammar.bc",
                  root / "grammar.o"], text=True, capture_output=True, check=True).stderr
    hits = re.search(r"(\d+) grammar cuts, (\d+) grammar removals", log)
    assert hits and int(hits[1]) > len(edges) // 4, log
    assert " 180 cast cuts, 468 cast removals," in log, log
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root / "oracle.o"],
           input=text.replace("@dag", "@refdag"), text=True, check=True)
    driver = [TYPES, '#include "linux.h"', "typedef U Fn(U,U);"]
    driver += [f"extern Fn {n}, ref{n};" for n in names]
    driver += ["static Fn *const f[][2] = {"]
    driver += [f"{{{n}, ref{n}}}," for n in names]
    driver += ["""};
    int main(void) {
        static const U v[]={0,1,2,3,7,~0UL,~1UL,1UL<<63,(1UL<<63)-1,
                            0xaaaaaaaaaaaaaaaaUL,0x5555555555555555UL,0xabcd1234fe56789UL};
        for(U k=0;k<sizeof(f)/sizeof(*f);++k)
          for(U i=0;i<sizeof(v)/sizeof(U);++i)
            for(U j=0;j<sizeof(v)/sizeof(U);++j)
              if(f[k][0](v[i],v[j])!=f[k][1](v[i],v[j]))return 1;
        return 0;
    }"""]
    sp.run([*cc, "-Ibenchmarks/meaning", "-O1", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "grammar.o",
                   root / "oracle.o", "-o", root / "grammar"])
    sp.check_call([root / "grammar"], timeout=30)
    print(f"x86_64 {len(names)} grammar DAGs matched Clang, {hits[0]}")


def region_check(cc, header, root):
    """Reach each terminal at each feasible depth. Expose both live outputs."""
    table = Path("tools/llvm_regions.h").read_text()
    ops = {int(n): name.lower() for name, n in re.findall(
        r"case Instruction::(\w+): return (\d+);", table)}
    edges = {}
    for row in re.findall(r"t.next\[(\d+)\]\[(\d+)\]\[(\d+)\]\[(\d+)\] = (\d+);", table):
        first, state, op, arg, dest = map(int, row)
        edges.setdefault((first, state), []).append((op, arg, dest - 1))
    tests = re.findall(r"t.cc\[(\d+)\]\[(\d+)\]\[(\d+)\]\[CmpInst::ICMP_(\w+)", table)
    assert len(tests) == table.count("t.cc[") and tests
    ir = [header]
    driver = [TYPES, '#include "linux.h"', "int main(void) {",
              "static const U v[]={0,1,2,3,7,12345,~0UL,~1UL,1UL<<63,(1UL<<63)-1,",
              "0xaaaaaaaaaaaaaaaaUL,0x5555555555555555UL,0xabcd1234fe56789UL};",
              "U a,b;"]
    count = 0
    steps = 0
    # Count all syntactic paths, but execute just one representative
    # per reachable terminal, predicate and depth.
    paths = {(i, 0): [] for i in ops}
    ways = {key: 1 for key in paths}
    counts = []
    for depth in range(5):
        if depth:
            new, totals = {}, {}
            for key, path in paths.items():
                for op, arg, dest in edges.get(key, []):
                    node = (key[0], dest)
                    new.setdefault(node, path + [(op, arg)])
                    totals[node] = totals.get(node, 0) + ways[key]
            paths, ways = new, totals
        counts.append(0)
        for first, state, bound, pred in tests:
            key = (int(first), int(state))
            if key not in paths:
                continue
            path = paths[key]
            counts[-1] += ways[key]
            name = f"region{count}"
            ir += [f"define i64 @{name}(i64 %x, i64 %y, ptr %p) {{",
                   f"%z = {ops[int(first)]} i64 %x, %y"]
            last = "%z"
            for j, (op, arg) in enumerate(path):
                ir.append(f"%w{j} = {ops[op]} i64 {last}, %{('x','y')[arg]}")
                last = f"%w{j}"
            rhs = ("0", "%x", "%y", "%z")[int(bound)]
            ir.append(f"%c = icmp {pred.lower()} i64 {last}, {rhs}")
            if count % 2:
                ir += ["br i1 %c, label %yes, label %no",
                       "yes: store i64 %z, ptr %p", "ret i64 1",
                       "no: store i64 %z, ptr %p", "ret i64 0", "}"]
            else:
                ir += ["store i64 %z, ptr %p", "%r = zext i1 %c to i64", "ret i64 %r", "}"]
            driver += [f"extern U {name}(U,U,U*), ref{name}(U,U,U*);",
                       "for(U i=0;i<sizeof(v)/sizeof(U);++i)",
                       "for(U j=0;j<sizeof(v)/sizeof(U);++j)",
                       f"if({name}(v[i],v[j],&a)!=ref{name}(v[i],v[j],&b)||a!=b)return 1;"]
            count += 1
            steps += depth
    # A second live result on the path, an unrelated intervening effect,
    # or a fifth transition must force ordinary lowering.
    for j in range(3):
        name = f"escape{j}"
        ir += [f"define i64 @{name}(i64 %x, i64 %y, ptr %p) {{",
               "%z = and i64 %x, %y", "%w = xor i64 %z, %x"]
        last = "%w"
        if j == 1:
            ir.append("store volatile i64 %z, ptr %p")
        if j == 2:
            for i in range(4):
                ir.append(f"%e{i} = xor i64 {last}, %x")
                last = f"%e{i}"
        ir += [f"%c = icmp ult i64 {last}, %x", "%r = zext i1 %c to i64",
               "store i64 %z, ptr %p"]
        if j == 0:
            ir += ["%extra = add i64 %w, %r", "ret i64 %extra"]
        else:
            ir.append("ret i64 %r")
        ir.append("}")
        driver += [f"extern U {name}(U,U,U*), ref{name}(U,U,U*);",
                   f"if({name}(13,7,&a)!=ref{name}(13,7,&b)||a!=b)return 2;"]
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "regions.bc"], input=text, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "regions.bc",
                  root / "regions.o"], text=True, capture_output=True, check=True).stderr
    assert f" {count} regions, {steps} region steps," in log, log
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root / "oracle.o"],
           input=text.replace("@region", "@refregion").replace("@escape", "@refescape"), text=True, check=True)
    driver.append("return 0;}")
    sp.run([*cc, "-Ibenchmarks/meaning", "-O1", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "regions.o",
                   root / "oracle.o", "-o", root / "regions"])
    sp.check_call([root / "regions"], timeout=30)
    assert all(counts), counts
    print(f"x86_64 {count} two-output regions matched Clang, paths by depth {counts}")


def predicate_check(cc, header, root):
    """Execute every selected cover against Clang's lowering of the same IR."""
    covers = Path("tools/llvm_memory.h").read_text()
    rows = re.findall(r"case guardKey\(Instruction::(\w+), (\d+), CmpInst::ICMP_(\w+), ([0-3])\)", covers)
    assert rows and len(rows) == covers.count("case guardKey(")
    ir = [header]
    driver = [TYPES, '#include "linux.h"', "int main(void) {",
              "static const U vals[]={0,1,2,3,5,127,128,255,256,32767,32768,65535,~0UL,~1UL,",
              "2147483647,2147483648UL,1UL<<63,(1UL<<63)-1,0xaaaaaaaaaaaaaaaaUL};"]
    count = 0
    for op, width, pred, mode in rows:
        t = "i" + width
        for literal in ((0, 5, -1) if mode == "1" else (None,)):
            name = f"case{count}"
            rhs = "%y" if literal is None else str(literal)
            ir.append(f"define i64 @{name}(i64 %a, i64 %b) {{")
            x = "%a"
            if width != "64":
                ir += [f"%x = trunc i64 %a to {t}", f"%y = trunc i64 %b to {t}"]
                x = "%x"
            elif rhs == "%y":
                rhs = "%b"
            test = ("0", "0", x, rhs)[int(mode)]
            ir += [f"%v = {op.lower()} {t} {x}, {rhs}",
                   f"%c = icmp {pred.lower()} {t} %v, {test}"]
            if count % 2:
                ir += ["br i1 %c, label %yes, label %no", "yes: ret i64 1", "no: ret i64 0", "}"]
            else:
                ir += ["%r = zext i1 %c to i64", "ret i64 %r", "}"]
            driver += [f"extern U {name}(U,U), ref{name}(U,U);",
                       "for(U i=0;i<sizeof(vals)/sizeof(U);++i)",
                       "for(U j=0;j<sizeof(vals)/sizeof(U);++j)",
                       f"if({name}(vals[i],vals[j])!=ref{name}(vals[i],vals[j]))return 1;"]
            count += 1
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root / "flags.bc"], input=text, text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "flags.bc", root / "flags.o"],
                 text=True, capture_output=True, check=True).stderr
    assert f" {count} covered tests," in log, log
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root / "oracle.o"],
           input=text.replace("@case", "@refcase"), text=True, check=True)
    driver.append("return 0;}")
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "flags.o",
                   root / "oracle.o", "-o", root / "flags"])
    sp.check_call([root / "flags"], timeout=30)
    print(f"x86_64 {len(rows)} predicate covers, {count} functions matched Clang")


def entry_check(cc, runner, header, root):
    # The driver supplies arbitrary high bits for narrow parameters.
    # The slow edge calls out and needs both its frame and live inputs.
    ir = [header, "declare i64 @callee(i64)"]
    driver = [TYPES, '#include "linux.h"', """
    U callee(U v) { return v * 31 + 7; }
    int main(void) {
      for (U j=0; j<64; ++j) {
        U a=random64(), b=random64(), c=random64(), d=random64(), e=random64();
        U x = j < 4 ? j-2 : random64();
        U data[2] = {a,x};
    """]
    for i in range(80):
        w = (8, 16, 32, 64)[i // 20]
        pred = "eq ne ugt uge ult ule sgt sge slt sle".split()[i % 10]
        yes, no = ("out", "slow") if i % 2 else ("slow", "out")
        test = "%x"
        pre = ""
        if i % 20 >= 10:
            test = "%val"
            pre = f"""%ptr = getelementptr i8, ptr %p, i64 8
              %val = load i{w}, ptr %ptr, align 1"""
        ir.append(f"""define i64 @gate{i}(ptr %p,i8 %a,i16 %b,i32 %c,i64 %d,i{w} %x) {{
            entry:
              {pre}
              %cmp = icmp {pred} i{w} {test}, 1
              br i1 %cmp, label %{yes}, label %{no}
            slow:
              %aa = zext i8 %a to i64
              %bb = zext i16 %b to i64
              %cc = zext i32 %c to i64
              %call = call i64 @callee(i64 %aa)
              %sum = add i64 %bb,%cc
              %mix = xor i64 %sum,%call
              %v = add i64 %mix,%d
              br label %out
            out:
              %r = phi i64 [ %d, %entry ], [ %v, %slow ]
              ret i64 %r
        }}""")
        driver.append(f"""extern U gate{i}(U*,U,U,U,U,U), ref{i}(U*,U,U,U,U,U);
            if (gate{i}(data,a,b,c,d,x) != ref{i}(data,a,b,c,d,x)) return {i+1};""")
    driver.append("} return 0; }")
    text = "\n".join(ir)
    sp.run(["llvm-as", "-o", root/"gate.bc"], input=text, text=True, check=True)
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root/"gate-ref.o"],
           input=text.replace("@gate", "@ref"), text=True, check=True)
    sp.run([*cc, "-O2", "-Ibenchmarks/meaning", "-xc", "-c", "-", "-o", root/"gate-main.o"],
           input="\n".join(driver), text=True, check=True)
    for mode in ("bind", "entry", "wrap", "abi"):
        report = sp.check_output(["build/llvm-object", "--joint=" + mode, "tools/llvm_covers.json",
                                  root/"gate.bc", root/"gate.o"], stderr=sp.STDOUT, text=True)
        assert int(re.search(r"(\d+) guarded frames", report)[1]) == (80 if mode in ("abi", "wrap") else 0)
        assert bool(re.search(r"[1-9]\d* direct arguments", report)) == (mode in ("abi", "entry"))
        assert bool(re.search(r"[1-9]\d* reserved inputs", report)) == (mode in ("abi", "bind"))
        sp.check_call(["ld.lld", "-static", root/"gate-main.o", root/"gate-ref.o",
                       root/"gate.o", "-o", root/"gate"])
        sp.check_call([*runner, root/"gate"], timeout=30)
    # Guard hoisting must reject observable memory effects and a value
    # still needed by the framed path. Compare to the ordinary object.
    blocked = header + """
    declare i64 @callee(i64)
    define i64 @blocked(ptr %p, i64 %v) {
    entry:
      %x = load i64, ptr %p, align 1
      %test = icmp eq i64 %x, 0
      br i1 %test, label %exit, label %call
    call:
      %r = call i64 @callee(i64 %x)
      br label %exit
    exit:
      %y = phi i64 [ %v, %entry ], [ %r, %call ]
      ret i64 %y
    }
    """
    store = blocked.replace("%test =", "store i64 %v, ptr %p, align 1\n      %test =")
    for rejected in (blocked, store.replace("@callee(i64 %x)", "@callee(i64 %v)")):
        sp.run(["llvm-as", "-o", root/"gate.bc"], input=rejected, text=True, check=True)
        files = ["tools/llvm_covers.json", root/"gate.bc", root/"gate.o"]
        sp.check_output(["build/llvm-object", *files], stderr=sp.STDOUT)
        original = (root/"gate.o").read_bytes()
        log = sp.check_output(["build/llvm-object", "--joint=wrap", *files],
                              stderr=sp.STDOUT, text=True)
        assert " 0 guarded frames," in log and (root/"gate.o").read_bytes() == original
    print("5120 entry checks per mode matched Clang")


def sysv_check(cc, runner, header, root):
    # Read later incoming registers first, then permute outgoing registers.
    # The first argument stays live across the call. The helper is compiled
    # independently so matching mistakes at two boundaries cannot cancel.
    ir = [header, "declare i64 @mix6(i64,i64,i64,i64,i64,i64)"]
    driver = [TYPES, '#include "linux.h"', """
    U mix6(U a,U b,U c,U d,U e,U f) {
        return a+3*b+5*c+7*d+11*e+13*f;
    }
    int main(void) {
      for (U x=0; x<256; ++x) {
        U a=random64(), b=random64(), c=random64(), d=random64(), e=random64();
    """]
    for i, (pred, op) in enumerate(zip("eq ne ugt uge ult ule sgt sge slt sle".split(),
                                       ("==", "!=", ">", ">=", "<", "<=", ">", ">=", "<", "<="))):
        names = "xedcba"
        order = names[i % 6:] + names[:i % 6]
        actual = ", ".join("i64 %" + n for n in order)
        first, second = ("0", "%r") if i % 2 else ("%r", "0")
        ir.append(f"""define i64 @perm{i}(i64 %a,i64 %b,i64 %c,i64 %d,i64 %e,i64 %x) {{
          %r = call i64 @mix6({actual})
          %v = trunc i64 %x to i8
          %p = icmp {pred} i8 %v, -7
          %s = select i1 %p, i64 {first}, i64 {second}
          %out = xor i64 %s, %a
          ret i64 %out
        }}""")
        cast = "signed char" if i >= 6 else "unsigned char"
        driver.append(f"""extern U perm{i}(U,U,U,U,U,U);
        U r{i}=mix6({','.join(order)});
        if (perm{i}(a,b,c,d,e,x) !=
            (a ^ ((({cast})x {op} ({cast})249) != {i % 2} ? r{i} : 0))) return {i+1};""")
    driver.append("} return 0; }")
    sp.run(["llvm-as", "-o", root/"sysv.bc"], input="\n".join(ir), text=True, check=True)
    report = sp.run(["build/llvm-object", "tools/llvm_covers.json", root/"sysv.bc",
                     root/"sysv.o"], check=True, capture_output=True, text=True)
    assert " 10 flag selects, 10 split calls," in report.stderr, report.stderr
    sp.run([*cc, "-O2", "-Ibenchmarks/meaning", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/"sysv.o",
                   "-o", root/"test"])
    sp.check_call([*runner, root/"test"], timeout=30)


def stride_check(cc, runner, header, root):
    # Include every table slot, the first fallback beyond it, wrapping
    # products and a signed narrow index. The reference uses unsigned C.
    ir = [header]
    driver = [TYPES, '#include "linux.h"', 'typedef U Fn(U,U);']
    names = []
    for n in range(1, 514):
        name = f"stride{n}"
        names.append(name)
        driver.append(f"extern Fn {name};")
        ir.append(f"""define i64 @{name}(ptr %p, i64 %i) {{
            %q = getelementptr [{n} x i8], ptr %p, i64 %i
            %v = ptrtoint ptr %q to i64
            ret i64 %v
        }}""")
    ir.append("""define i8 @shared(ptr %p, i32 %i) {
        %q = getelementptr [9 x i8], ptr %p, i32 %i, i64 7
        %v = load i8, ptr %q
        %w = add i8 %v, 1
        store i8 %w, ptr %q
        ret i8 %v
    }
    define i64 @escape(ptr %p, i64 %i, ptr %dst) {
        %q = getelementptr [9 x i8], ptr %p, i64 %i, i64 7
        store ptr %q, ptr %dst
        %v = load i8, ptr %q
        %t = zext i8 %v to i64
        ret i64 %t
    }""")
    driver += ["static Fn *f[] = {" + ",".join(names) + "};",
               """extern unsigned char shared(unsigned char *, int);
               extern U escape(unsigned char *, U, unsigned char **);
               int main(void) {
                 for (U j=0; j<513; ++j)
                   for (int i=0; i<32; ++i) {
                     U p=random64(), k=random64();
                     if (f[j](p,k)!=p+(j+1)*k) return 1;
                   }
                 unsigned char buf[128], *result;
                 buf[30]=41;
                 if (shared(buf+32,-1)!=41 || buf[30]!=42) return 2;
                 if (escape(buf+32,~0UL,&result)!=42 || result!=buf+30) return 3;
                 return 0;
               }"""]
    sp.run(["llvm-as", "-o", root/"stride.bc"], input="\n".join(ir), text=True, check=True)
    report = sp.run(["build/llvm-object", "tools/llvm_covers.json", root/"stride.bc",
                     root/"stride.o"], check=True, capture_output=True, text=True)
    assert re.search(r"[1-9]\d* stride plans", report.stderr), report.stderr
    if "x86_64" not in header:
        assert " 1 shared splits," in report.stderr, report.stderr
    sp.run([*cc, "-O2", "-Ibenchmarks/meaning", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/"stride.o",
                   "-o", root/"test"])
    sp.check_call([*runner, root/"test"], timeout=30)


def memory_check(cc, runner, header, root):
    # A call forces private homes. One branch reuses the inputs.
    # The final comparisons must still read the original stack slots.
    ir = [header, "declare void @barrier()", "define i64 @pair(ptr %p, i64 %flag) {"]
    for j in range(32):
        ir += [f"%p{j} = getelementptr i64, ptr %p, i64 {j}",
               f"%v{j} = load volatile i64, ptr %p{j}",
               f"store volatile i64 %v{j}, ptr %p{j}"]
    ir += ["call void @barrier()"]
    total = "0"
    for op in ("add", "xor", "test"):
        if op == "xor":
            ir += ["%take = icmp ne i64 %flag, 0", "br i1 %take, label %xor, label %test",
                   "xor:"]
        elif op == "test":
            ir += ["br label %test", "test:", "%join = phi i64 [%add31, %add], [%mix31, %xor]"]
            total = "%join"
        else:
            ir += ["br label %add", "add:"]
        for j in range(32):
            value = f"%v{j}"
            if op == "test":
                ir += [f"%cmp{j} = icmp slt i64 {value}, -7",
                       f"%bit{j} = zext i1 %cmp{j} to i64"]
                value = f"%bit{j}"
            out = f"%{op}{j}"
            ir += [f"{out} = {'xor' if op == 'xor' else 'add'} i64 {total}, {value}"]
            total = out
            if op == "xor":
                ir += [f"%mix{j} = add i64 {out}, {value}"]
                total = f"%mix{j}"
    ir += [f"ret i64 {total}", "}"]
    driver = [TYPES, '#include "linux.h"', "void barrier(void) {}",
              "extern U pair(U *, U);", "int main(void) { U a[33], s = 0;",
              "for (int j=0; j<32; ++j) { a[j]=j-16; s+=a[j]; }",
              "if (pair(a,0)!=s+9) return 3;",
              "for (int j=0; j<32; ++j) s=(s^a[j])+a[j];",
              "if (pair(a,1)!=s+9) return 1;"]
    # Reuse the pressure case with one zero-weight incoming edge.
    # Read the same spills on both arms and after the phi. Execute
    # the untrained edge as well as the profiled one.
    split = ir[2:-2].copy()
    split[0] = split[0].replace("@pair(", "@split(")
    branch = split.index("br i1 %take, label %xor, label %test")
    split[branch] += ", !prof !1"
    start = split.index("br label %add")
    split[start:start] = [line for j in range(4)
                          for line in (f"br label %s{j}", f"s{j}:")]
    for j in range(32):
        split.append(f"%end{j} = add i64 {total}, %v{j}")
        total = f"%end{j}"
    ir += split + [f"ret i64 {total}", "}", '!1 = !{!"branch_weights", i32 100, i32 0}']
    # The x86 divide reserves fixed registers on just one arm.
    # Keep the quotient observable without changing any input.
    repair = split.copy()
    repair[0] = repair[0].replace("@split(", "@repair(")
    at = repair.index("xor:") + 1
    repair[at:at] = ["%d = udiv i64 %v3, %v6",
                     "%out = getelementptr i64, ptr %p, i64 32",
                     "store volatile i64 %d, ptr %out"]
    ir += repair + [f"ret i64 {total}", "}"]
    driver += ["extern U repair(U *, U);", "U sum=0;",
               "for (int j=0; j<32; ++j) sum+=a[j];", "a[32]=42;",
               "if (repair(a,1)!=s+9+sum || a[32]!=a[3]/a[6]) return 8;",
               "a[32]=42; if (repair(a,0)!=sum+9+sum || a[32]!=42) return 9;"]
    # A call on one arm clobbers the common register. Repeated
    # post-join reads can still share a single local fill.
    split[0] = split[0].replace("@split(", "@refill(")
    split.insert(split.index("br label %test"), "call void @barrier()")
    for j in range(32):
        split.append(f"%last{j} = add i64 {total}, %v{j}")
        total = f"%last{j}"
    ir += split + [f"ret i64 {total}", "}"]
    driver += ["extern U split(U *, U), refill(U *, U);",
               "if (split(a,0)!=sum+9+sum || split(a,1)!=s+9+sum) return 6;",
               "if (refill(a,0)!=sum+9+sum+sum || refill(a,1)!=s+9+sum+sum) return 7;"]
    # Carry more state than fits across a call. Every arm changes
    # one field while forwarding all others through the latch.
    ir += ["define i64 @dispatch(ptr %p, ptr %keys) {", "entry:"]
    for j in range(32):
        ir += [f"%a{j} = getelementptr i64, ptr %p, i64 {j}",
               f"%in{j} = load volatile i64, ptr %a{j}"]
    ir += ["br label %head", "head:",
           "%pc = phi ptr [%keys, %entry], [%next, %back]"]
    for j in range(32):
        ir += [f"%h{j} = phi i64 [%in{j}, %entry], [%b{j}, %back]"]
    ir += ["%key = load i8, ptr %pc", "switch i8 %key, label %done ["]
    ir += [f"i8 {j}, label %op{j}" for j in range(32)]
    ir += ["], !prof !2"]
    for j in range(32):
        ir += [f"op{j}:", "call void @barrier()",
               f"%t{j} = add i64 %h{j}, {j+1}", "br label %back"]
    ir += ["back:"]
    for j in range(32):
        ir += [f"%b{j} = phi i64 " + ", ".join(
            f"[%{'t' if j == k else 'h'}{j}, %op{k}]" for k in range(32))]
    ir += ["%next = getelementptr i8, ptr %pc, i64 1", "br label %head", "done:"]
    total = "0"
    for j in range(32):
        ir += [f"%s{j} = add i64 {total}, %h{j}"]
        total = f"%s{j}"
    ir += [f"ret i64 {total}", "}", '!2 = !{!"branch_weights", i32 1' + ", i32 32"*32 + "}"]
    driver += ["extern U dispatch(U *, unsigned char *); unsigned char keys[129];",
               "for (int j=0; j<128; ++j) keys[j]=(j*17)%32;",
               "keys[128]=255; if (dispatch(a,keys)!=sum+4*528) return 10;"]
    for n in (8, 16, 32, 64):
        for k, limit in enumerate((-128, 127, 128)):
            if n == 8 and k == 2:
                continue
            name = f"cmp{n}_{k}"
            ir += [f"define i32 @{name}(ptr %p) {{", f"%v = load i{n}, ptr %p",
                   f"%c = icmp sle i{n} %v, {limit}", "br i1 %c, label %yes, label %no",
                   "yes: ret i32 1", "no: ret i32 0", "}"]
            driver += [f"extern int {name}(U *);",
                       f"for (long j=-128; j<={min(129, (1 << (n-1))-1)}; ++j) {{",
                       f"U t=j; if ({name}(&t)!=(j<={limit})) return 2; }}"]
    # Exercise signed loads at their original read point, including a
    # subsequent store to the same address before the extension.
    for bits in (8, 16, 32):
        ty = f"i{bits}"
        ir += [f"define i64 @signed{bits}(ptr %p, i64 %idx) {{",
               "%double = shl i64 %idx, 1", "%offset = add i64 %double, 3",
               f"%at = getelementptr {ty}, ptr %p, i64 %offset",
               f"%old = load {ty}, ptr %at", f"store {ty} 0, ptr %at",
               f"%wide = sext {ty} %old to i64", "ret i64 %wide", "}"]
        ctype = {8: "signed char", 16: "short", 32: "int"}[bits]
        driver += [f"extern U signed{bits}({ctype} *, U);",
                   f"{{ {ctype} vals[10]={{0}};",
                   "for(int i=0;i<4;++i){",
                   f"long v=i==0?-(1L<<{bits-1}):i==1?(1L<<{bits-1})-1:i-3;",
                   "vals[2*i+3]=v;",
                   f"if(signed{bits}(vals,i)!=(U)v || vals[2*i+3]) return 11;",
                   "} }"]
    for bits, mask in ((8, -128), (16, 257), (32, -2147483648), (64, -256)):
        for ordered in ("", "volatile "):
            name = f"mask{bits}" + ("v" if ordered else "")
            pred = "ne" if bits <= 16 else "eq"
            ir += [f"define i32 @{name}(ptr %p) {{",
                   f"%v = load {ordered}i{bits}, ptr %p",
                   f"%m = and i{bits} %v, {mask}", f"%c = icmp {pred} i{bits} %m, 0",
                   "br i1 %c, label %yes, label %no", "yes: ret i32 1", "no: ret i32 0", "}"]
            literal = mask % (1 << bits)
            driver += [f"extern int {name}(U *);",
                       "for(int i=0;i<64;++i){ U v=1UL<<i;",
                       f"if({name}(&v)!=((v&{literal}UL){'!=' if pred=='ne' else '=='}0)) return 12; }}"]
    # The narrow add must wrap before zero extension.
    ir += ["define i64 @bits(ptr %a, ptr %b) {", "%x = load i16, ptr %a",
           "%y = load i16, ptr %b", "%s = add i16 %x, %y", "%z = xor i16 %s, %x",
           "%r = zext i16 %z to i64", "ret i64 %r", "}"]
    driver += ["extern U bits(U *,U *); U u=65535,v=2;",
               "if(bits(&u,&v)!=65534) return 13;"]
    # Execute every edge, including default and all zero-count cases.
    # The shared result needs distinct phi copies after reordering.
    factors = [-129, -128, -7, -1, 3, 7, 127, 128]
    ir += ["define i64 @weighted(i64 %key, i64 %x) {",
           "switch i64 %key, label %miss ["]
    ir += [f"i64 {i}, label %b{i}" for i in range(len(factors))]
    ir += ["], !prof !0", "miss: ret i64 0"]
    for i, factor in enumerate(factors):
        ir += [f"b{i}: %t{i} = mul i64 %x, {factor}", "br label %join"]
    ir += ["join: %r = phi i64 " + ", ".join(f"[%t{i}, %b{i}]" for i in range(8)),
           "ret i64 %r", "}",
           '!0 = !{!"branch_weights", i32 0, i32 0, i32 1, i32 0, i32 2, '
           'i32 0, i32 10000, i32 0, i32 0}']
    driver += ["extern U weighted(U,U);", "U x=0x87654321abcdef01UL;",
               "U factors[]={" + ",".join(map(str, factors)) + "};",
               "for (U i=0; i<8; ++i) if (weighted(i,x)!=x*factors[i]) return 4;",
               "if (weighted(~0UL,x)) return 5;"]
    # Non-SIB strides, signed indices, folded frame offsets and both
    # forms of SETcc (register compare and literal memory compare).
    for stride in (24, 257):
        ir += [f"define i64 @scale{stride}(ptr %p, i64 %n, i64 %x) {{",
               f"%q = getelementptr [{stride} x i8], ptr %p, i64 %n, i64 5",
               "%a = ptrtoint ptr %q to i64",
               "%b = ptrtoint ptr %p to i64",
               "%diff = sub i64 %a, %b",
               "%buf = alloca [3 x i64], align 8",
               "%field = getelementptr i64, ptr %buf, i64 2",
               "store i64 %x, ptr %field",
               "%word = load i64, ptr %field",
               "%lit = icmp eq i64 %word, 7",
               "%reg = icmp ult i64 %x, %n",
               "%u = zext i1 %lit to i64",
               "%v = zext i1 %reg to i64",
               "%shift = shl i64 %v, 4",
               "%both = or i64 %shift, %u",
               "%r = add i64 %diff, %both", "ret i64 %r", "}"]
        driver += [f"extern U scale{stride}(U*,U,U);",
                   "for (U k=0;k<32;++k) for(U n=0;n<16;++n){",
                   f"if(scale{stride}(a,n-4,k)!=(n-4)*{stride}+5+(k==7)+16*(k<n-4))return 91;",
                   "}"]
    # Shared address with a nested negative displacement, then a store
    # through another field. Exercise both signs of the i32 index.
    driver += ["unsigned char buf[256];"]
    for scale in (1, 2, 4, 8):
        name = f"fields{scale}"
        ir += [f"define i64 @{name}(ptr %p, i32 %i) {{",
               f"%q = getelementptr [{scale} x i8], ptr %p, i32 %i, i64 3",
               "%a = load volatile i8, ptr %q",
               "%l = getelementptr i8, ptr %q, i64 -5",
               "%b = load i8, ptr %l",
               "%h = getelementptr i8, ptr %q, i64 7",
               "store volatile i8 %b, ptr %h",
               "%x = zext i8 %a to i64", "%y = zext i8 %b to i64",
               "%t = shl i64 %x, 8", "%r = or i64 %t, %y", "ret i64 %r", "}"]
        driver += [f"extern U {name}(unsigned char *,int);",
                   "for(int i=-10;i<=10;++i){",
                   "for(int j=0;j<256;++j)buf[j]=j;",
                   f"int k=131+i*{scale};",
                   f"if({name}(buf+128,i)!=256*k+k-5 || buf[k+7]!=k-5)return 94;", "}"]
    # Two offsets on the same base. The second use is a field of the first.
    ir += ["define i64 @fixedFields(ptr %p) {",
           "%q = getelementptr i8, ptr %p, i64 130",
           "%a = load i8, ptr %q",
           "%l = getelementptr i8, ptr %q, i64 -129",
           "store i8 %a, ptr %l", "%v = zext i8 %a to i64", "ret i64 %v", "}"]
    driver += ["extern U fixedFields(unsigned char *);",
               "if(fixedFields(buf)!=130 || buf[1]!=130)return 96;"]
    # A pointer escaping through a store must still have its own value.
    ir += ["define i64 @escapeField(ptr %p, i64 %i, ptr %out) {",
           "%q = getelementptr i8, ptr %p, i64 %i",
           "%l = getelementptr i8, ptr %q, i64 1",
           "%a = load i8, ptr %l", "store ptr %q, ptr %out",
           "%v = zext i8 %a to i64", "ret i64 %v", "}"]
    driver += ["extern U escapeField(unsigned char *,U,unsigned char **);",
               "unsigned char *escaped;",
               "if(escapeField(buf,6,&escaped)!=buf[7] || escaped!=buf+6)return 95;"]
    # Check all narrow bit patterns with unrelated high bits in the caller.
    for bits in (8, 16):
        for pred, bound, negative in (("sgt", -1, 0), ("sge", 0, 0),
                                      ("slt", 0, 1), ("sle", -1, 1)):
            name = f"sign{bits}{pred}"
            ir += [f"define i64 @{name}(i64 %x) {{", f"%a = trunc i64 %x to i{bits}",
                   f"%p = icmp {pred} i{bits} %a, {bound}",
                   "%r = zext i1 %p to i64", "ret i64 %r", "}"]
            driver += [f"extern U {name}(U);",
                       f"for(U i=0;i<{1<<bits};++i)",
                       f"if({name}(i|0xdeadbeef00000000UL)!=((i>>{bits-1})=={negative}))return 92;"]
    for bits in (32, 64):
        for op, symbol in (("and", "&"), ("or", "|"), ("xor", "^")):
            for j, value in enumerate((-129, -128, -1, 64, 127, 128)):
                name = f"logic{bits}{op}{j}"
                ir += [f"define i{bits} @{name}(i{bits} %x) {{",
                       f"%r = {op} i{bits} %x, {value}", f"ret i{bits} %r", "}"]
                ty = "unsigned" if bits == 32 else "U"
                driver += [f"extern {ty} {name}({ty});",
                           f"if({name}(({ty})x)!=({ty})(x{symbol}({value})))return 93;"]
    # Symbol plus nonzero addend. The two volatile accesses must use
    # the same cell, not the first element or the end of the relocation.
    cell = "getelementptr ([2 x i64], ptr @cells, i64 0, i64 1)"
    ir += ["@cells = global [2 x i64] [i64 23, i64 91]",
           "define i64 @updateCell(i64 %x) {", f"%old = load volatile i64, ptr {cell}",
           f"store volatile i64 %x, ptr {cell}", "ret i64 %old", "}"]
    driver += ["extern U updateCell(U), cells[2];",
               "if(updateCell(x)!=91 || updateCell(32)!=x || cells[0]!=23 || cells[1]!=32)return 97;"]
    # The add uses the inverse of its literal. Include out-of-range
    # operands that must fall back and a negative i32 mask.
    for j, (op, symbol, bits, imm) in enumerate((
            ("add", "+", 64, 2147483648), ("sub", "-", 64, -129),
            ("and", "&", 32, -2147483648), ("and", "&", 64, -1),
            ("xor", "^", 64, 12345), ("add", "+", 64, -2147483648),
            ("xor", "^", 64, 4294967296), ("or", "|", 64, 256))):
        name = f"guard{j}"
        ty = "unsigned" if bits == 32 else "U"
        pred = "ne" if j % 2 else "eq"
        ir += [f"define i64 @{name}(i{bits} %x) {{", f"%a = {op} i{bits} %x, {imm}",
               f"%c = icmp {pred} i{bits} %a, 0"]
        if j % 2:
            ir += ["br i1 %c, label %yes, label %no", "yes: ret i64 1", "no: ret i64 0", "}"]
        else:
            ir += ["%r = zext i1 %c to i64", "ret i64 %r", "}"]
        driver += [f"extern U {name}({ty});", "{",
                   f"U tests[]={{0,1,x,~0UL,(U)({imm}LL),-(U)({imm}LL)}};",
                   "for(int t=0;t<6;++t){ U n=tests[t];",
                   f"if({name}(({ty})n)!=(({ty})(n{symbol}({imm}LL)){'!=' if j%2 else '=='}0))return 98;",
                   "} }"]
    # Check both register orders, aliased operands and both zero polarities.
    for bits in (32, 64):
        ty = "unsigned" if bits == 32 else "U"
        for op, symbol in (("and", "&"), ("xor", "^"), ("sub", "-")):
            name = f"regtest{bits}{op}"
            ir += [f"define i64 @{name}(i{bits} %a, i{bits} %b) {{",
                   f"%v = {op} i{bits} %a, %b", f"%c = icmp ne i{bits} %v, 0",
                   "%r = zext i1 %c to i64", "ret i64 %r", "}"]
            driver += [f"extern U {name}({ty},{ty});",
                       "for(int j=0;j<64;++j){U b=1UL<<j;",
                       "U values[]={b,~b,x,0}; for(int k=0;k<4;++k){U a=values[k];",
                       f"if({name}(a,b)!=(({ty})(a{symbol}b)!=0))return 99;", "} }"]
    for n in range(1, 32):
        ir += [f"define i64 @shr{n}(i32 %a) {{", f"%v = ashr i32 %a, {n}",
               "%r = zext i32 %v to i64", "ret i64 %r", "}"]
        driver += [f"extern U shr{n}(unsigned);",
                   "for(int j=0;j<32;++j){unsigned b=1U<<j;",
                   f"if(shr{n}(b)!=(unsigned)((int)b>>{n}) ||",
                   f"shr{n}(~b)!=(unsigned)((int)~b>>{n}))return 100;", "}"]
    driver += ["return 0; }"]
    sp.run(["llvm-as", "-o", root / "pair.bc"], input="\n".join(ir), text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "pair.bc", root / "pair.o"],
                 check=True, stderr=sp.PIPE, text=True).stderr
    assert re.search(r"[1-9]\d* clean results", log), log
    if "x86_64" in header:
        assert " 4 memory masks," in log and " 3 signed loads," in log, log
        # The four volatile masks above also use register flags.
        assert " 31 word shifts, 15 covered tests, 2 relative accesses," in log, log
        assert re.search(r"[1-9]\d* wide logicals", log), log
        assert " 5 field groups," in log, log
        # Both AND -1 identities now avoid the immediate. Keep the
        # original encoding count as an independent fallback check.
        assert " 8 narrow tests," in log and " 22 logical bytes," in log, log
        baseline = sp.run(["build/llvm-object", "--no-machine-plans", "tools/llvm_covers.json",
                           root / "pair.bc", root / "pair-base.o"],
                          check=True, stderr=sp.PIPE, text=True).stderr
        assert " 24 logical bytes," in baseline, baseline
        assert " 3 composed indices," in log, log
        for metric in ("scaled products", "frame operands", "predicate homes"):
            assert re.search(r"[1-9]\d* " + metric, log), log
    assert re.search(r"[1-9]\d* dispatch homes", log), log
    assert re.search(r"[1-9]\d* edge loads", log), log
    if "x86_64" in header:
        assert re.search(r"[1-9]\d* edge moves", log), log
    assert re.search(r"[1-9]\d* join splits", log), log
    assert re.search(r"[1-9]\d* join reloads", log), log
    assert re.search(r"[1-9]\d* carried spills", log), log
    assert re.search(r"[1-9]\d* stack bypasses", log), log
    assert re.search(r"[1-9]\d* placed, [1-9]\d* deferred", log), log
    if "x86_64" in header:
        assert re.search(r"[1-9]\d* clears, [1-9]\d* short products", log), log
        assert " 8 literal loads," in log and re.search(r"[1-9]\d* literal spills", log), log
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root / "ref.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "pair.o",
                   "-o", root / "pair"])
    sp.check_call([*runner, root / "pair"], timeout=30)


def floating_check(cc, runner, header, root):
    # LLVM predicate numbers are four-bit masks for unordered, less,
    # greater and equal. Test every mask, including both NaN positions.
    preds = "false oeq ogt oge olt ole one ord uno ueq ugt uge ult ule une true".split()
    ir = [header, "define i32 @relations(double %x, double %y) {"]
    total = "0"
    for j, pred in enumerate(preds):
        ir.extend([f"  %c{j} = fcmp {pred} double %x, %y",
                   f"  %b{j} = select i1 %c{j}, i32 {1 << j}, i32 0",
                   f"  %m{j} = or i32 {total}, %b{j}"])
        total = f"%m{j}"
    ir += [f"  ret i32 {total}", "}", """
define i32 @dispatch(i64 %n) {
entry:
  switch i64 %n, label %default [
    i64 10, label %a
    i64 11, label %b
    i64 12, label %join
    i64 13, label %a
    i64 15, label %b
    i64 16, label %a
    i64 17, label %b
    i64 18, label %a
  ]
a:
  br label %join
b:
  ret i32 20
default:
  ret i32 0
join:
  %result = phi i32 [10, %a], [30, %entry]
  ret i32 %result
}
declare double @clobber(double, double)
define double @cross_call(double %x, double %y, i32 %n) {
  %sum = fadd double %x, %y
  %flag = icmp eq i32 %n, 0
  br i1 %flag, label %early, label %late
early:
  ret double %sum
late:
  %tmp = call double @clobber(double %y, double %x)
  %scaled = fmul double %sum, %y
  %result = fsub double %scaled, %tmp
  ret double %result
}
declare double @llvm.fabs.f64(double)
define double @magnitude(double %x) {
  %d = call double @llvm.fabs.f64(double %x)
  ret double %d
}
define float @narrow(double %x) {
  %f = fptrunc double %x to float
  ret float %f
}
define float @calculate(float %x, float %y) {
  %a = fmul float %x, %y
  %b = fadd float %a, %y
  %c = fsub float %b, %x
  %d = fdiv float %c, %y
  ret float %d
}
"""]
    # The first table size requiring a positive imm32 bound on x86.
    # Return the original key to catch destructive index updates.
    ir += ["define i64 @wide_table(i64 %key) {",
           "switch i64 %key, label %miss ["]
    ir += [f"i64 {n}, label %hit" for n in range(128)]
    ir += ["]", "hit: ret i64 %key", "miss: ret i64 -1", "}"]
    driver = TYPES + """
#include "linux.h"
extern U wide_table(U);
extern int dispatch(U);
extern unsigned relations(double, double);
extern double magnitude(double);
extern double cross_call(double, double, int);
double clobber(double x, double y) { return x / y; }
extern float narrow(double);
extern float calculate(float, float);
typedef union { U bits; double d; } D;
int main(void) {
    for (U i=0; i<128; ++i)
        if (wide_table(i) != i) return 95;
    if (wide_table(128) != ~0UL || wide_table(1UL<<32) != ~0UL) return 96;
    int expected[] = {0,10,20,30,10,0,20,10,20,10,0};
    for (U i=0; i<11; ++i)
        if (dispatch(9+i) != expected[i]) return 90;
    if (dispatch(~0UL) != 0) return 91;
    if (cross_call(2., 3., 0) != 5. || cross_call(2., 3., 1) != 13.5) return 94;
    U inputs[] = {0, 1UL<<63, 1, (1UL<<63)+1, 0x7ff0000000000000UL,
                  0xfff0000000000000UL, 0xfff80000000000abUL, 0x7ff0000000000001UL};
    for (int i=0; i<8; i++) {
        D x = {.bits=inputs[i]}, m = {.d=magnitude(x.d)};
        if (m.bits != (x.bits & ~(1UL<<63))) return 92;
        for (int j=0; j<8; j++) {
            D y = {.bits=inputs[j]};
            unsigned mask = i>=6 || j>=6 ? 0xff00 : x.d < y.d ? 0xf0f0 :
                            x.d > y.d ? 0xcccc : 0xaaaa;
            if (relations(x.d, y.d) != mask) return 93;
        }
    }
    return narrow(0x1.000001p0) != 1.f || calculate(3.f, 2.f) != 2.5f;
}
"""
    sp.run(["llvm-as", "-o", root / "fp.bc"], input="\n".join(ir), text=True, check=True)
    log = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "fp.bc", root / "fp.o"],
                 check=True, stderr=sp.PIPE, text=True).stderr
    for counter in ("FP hits", "FP bypasses"):
        assert re.search(r"[1-9]\d* " + counter, log), log
    if "x86_64" in header:
        assert re.search(r"[1-9]\d* short jumps", log), log
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root / "ref.o"],
           input=driver, text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root / "ref.o", root / "fp.o",
                   "-o", root / "fp"])
    sp.check_call([*runner, root / "fp"], timeout=30)


def aggregate_check(cc, runner, root):
    main = root / "abi-main.o"
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", main],
           input=ABI_MAIN, text=True, check=True)
    for source, name in [(CALLEE, "callee"), (CALLER, "caller")]:
        bc = root / (name + ".bc")
        sp.run([*cc, "-O2", "-fno-vectorize", "-fno-slp-vectorize", "-xc",
                "-emit-llvm", "-c", "-", "-o", bc], input=source, text=True, check=True)
        sp.check_call([*cc, "-O2", "-c", bc, "-o", root / (name + ".clang.o")])
        sp.check_call(["build/llvm-object", "tools/llvm_covers.json", bc, root / (name + ".fiat.o")])
    for caller, callee in [("clang", "fiat"), ("fiat", "clang"), ("fiat", "fiat")]:
        sp.check_call(["ld.lld", "-static", "--no-relax", main, root / "transfer0.o",
                       root / f"caller.{caller}.o",
                       root / f"callee.{callee}.o", "-o", root / "abi"])
        sp.check_call([*runner, root / "abi"], timeout=30)


def loop_plan_check(cc, runner, header, root, paths=False):
    # Two carried values and potentially aliasing pointers. Check both
    # the return value and all externally visible writes against Clang.
    rng = random.Random(118 if paths else 117)
    ir = [header]
    driver = ['typedef unsigned long U;', '#include "linux.h"']
    calls = []
    for j in range(64):
        ops = [rng.choice(("add", "sub", "mul", "xor", "or")) for _ in range(6)]
        ir.append(f"""
define i64 @lp{j}(i64 %x, i64 %y, ptr %p, ptr %q, i64 %n) {{
entry:
  br label %loop
loop:
  %i = phi i64 [0, %entry], [%next, %loop]
  %a = phi i64 [%x, %entry], [%u, %loop]
  %b = phi i64 [%y, %entry], [%v, %loop]
  %old = load i64, ptr %p
  %t = {ops[0]} i64 %a, %i
  %r = {ops[1]} i64 %b, %old
  %z = lshr i64 %r, {1 + j % 63}
  %mix = {ops[2]} i64 %t, %z
  store i64 %mix, ptr %q
  %new = load i64, ptr %p
  %s = {ops[3]} i64 %new, %a
  %u = {ops[4]} i64 %mix, %b
  %v = {ops[5]} i64 %s, %u
  %next = add i64 %i, 1
  %more = icmp ult i64 %next, %n
  br i1 %more, label %loop, label %exit
exit:
  %result = xor i64 %u, %v
  ret i64 %result
}}
""")
        if paths:
            # A diamond with a side exit, a memory dependence through
            # the join, and two header feedback values from the latch.
            ir[-1] = ir[-1].replace(", %loop]", ", %latch]").replace(
                "  store i64 %mix, ptr %q", """
  %early = icmp eq i64 %mix, 0
  br i1 %early, label %break, label %fork
break:
  ret i64 %a
fork:
  %left = icmp ult i64 %a, %b
  br i1 %left, label %yes, label %no
yes:
  %one = add i64 %r, %mix
  %two = xor i64 %one, %z
  store i64 %two, ptr %q
  br label %latch
no:
  %three = xor i64 %r, %t
  %four = add i64 %three, %mix
  store i64 %four, ptr %q
  br label %latch
latch:
  %chosen = phi i64 [%two, %yes], [%four, %no]""").replace(
                "i64 %mix, %b", "i64 %chosen, %b")
        for prefix in ("lp", "ref"):
            driver.append(f"extern U {prefix}{j}(U,U,U*,U*,U);")
        calls.append(f"""
    a[0] = b[0] = x;
    a[1] = b[1] = y;
    if (lp{j}(x,y,a,a+k,n) != ref{j}(x,y,b,b+k,n) ||
        a[0] != b[0] || a[1] != b[1]) return {j+1};""")
    driver.append("""int main(void) {
  for (U i = 0; i < 64; ++i) {
    U x = random64(), y = random64(), k = i % 2, n = 1 + i / 2, a[2], b[2];""")
    driver.extend(calls)
    driver.append("  } return 0; }")
    text = "".join(ir)
    sp.run(["llvm-as", "-o", root/"lp.bc"], input=text, text=True, check=True)
    cmd = ["build/llvm-object", "--joint=loops", "tools/llvm_covers.json",
           root/"lp.bc", root/"lp.o"]
    if paths:
        cmd[1] = "--joint=paths"
    log = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
    keys = ("path plans", "path edges") if paths else ("loop plans",)
    for key in (*keys, "loop orders", "joint ties"):
        assert re.search(r"[1-9]\d* " + key, log), log
    obj = (root/"lp.o").read_bytes()
    cmd[1] = "--joint=path-ranges" if paths else "--joint=loop-ranges"
    ranges = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
    assert (root/"lp.o").read_bytes() == obj
    size = 5 if paths else 1
    if paths:
        cmd[1] = "--joint=local-paths"
        local = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
        assert " 0 path edges," in local
        assert (root/"lp.o").read_bytes() != obj
        (root/"lp.o").write_bytes(obj)
    assert re.search(rf"^BLOCK lp\d+ \d+ \d+ {size} 1$", ranges, re.M)
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root/"lp-ref.o"],
           input=text.replace("@lp", "@ref"), text=True, check=True)
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root/"lp-main.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root/"lp-main.o", root/"lp-ref.o",
                   root/"lp.o", "-o", root/"lp"])
    sp.check_call([*runner, root/"lp"], timeout=30)
    print("4096 joint", "path" if paths else "loop", "checks matched Clang")


def priced_check(cc, runner, header, root):
    # Fan out, then consume every intermediate. The longest cases cross
    # scheduling windows and keep more values live than fit in GPRs.
    rng = random.Random(119)
    text = header
    driver = ['typedef unsigned long U;', '#include "linux.h"']
    calls = []
    for j in range(96):
        text += f"""
define i64 @test{j}(i64 %x,i64 %y,i64 %n) {{
entry:
  br label %loop
loop:
  %a = phi i64 [%x,%entry],[%sum,%body]
  %i = phi i64 [0,%entry],[%next,%body]
  %cond = icmp ult i64 %i,%n
  br i1 %cond, label %body, label %end
body:
"""
        pool = ['%a', '%i', '%x', '%y']
        for k in range(4 + j % 22):
            a, b = rng.sample(pool, 2)
            pool.append(f'%v{k}')
            text += f'  %v{k} = {rng.choice(("xor","mul","add","sub","or"))} i64 {a}, {b}\n'
        a = pool[-1]
        for k, b in enumerate(pool[4:-1]):
            text += f'  %w{k} = {rng.choice(("xor","mul","add","or"))} i64 {a}, {b}\n'
            a = f'%w{k}'
        text += f"""  %sum = xor i64 {a}, %a
  %next = add i64 %i,1
  br label %loop
end:
  ret i64 %a
}}
"""
        driver.append(f"extern U test{j}(U,U,U), ref{j}(U,U,U);")
        calls.append(f"if (test{j}(x,y,n) != ref{j}(x,y,n)) return {j+1};")
    driver.append("int main(void) { for (U n=0; n<32; ++n) { U x=random64(), y=random64();")
    driver.extend(calls)
    driver.append("} return 0; }")
    sp.run(["llvm-as", "-o", root/"price.bc"], input=text, text=True, check=True)
    cmd = ["build/llvm-object", "--joint=priced", "tools/llvm_covers.json",
           root/"price.bc", root/"price.o"]
    log = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
    for key in ("accepted functions", "spill vetoes"):
        assert re.search(r"[1-9]\d* " + key, log), log
    obj = (root/"price.o").read_bytes()
    cmd[1] = "--joint=priced-ranges"
    sp.check_output(cmd, stderr=sp.STDOUT)
    assert (root/"price.o").read_bytes() == obj
    sp.run([*cc, "-O2", "-xir", "-c", "-", "-o", root/"price-ref.o"],
           input=text.replace("@test", "@ref"), text=True, check=True)
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-xc", "-c", "-", "-o", root/"price-main.o"],
           input="\n".join(driver), text=True, check=True)
    sp.check_call(["ld.lld", "-static", "--no-relax", root/"price-main.o",
                   root/"price-ref.o", root/"price.o", "-o", root/"price"])
    sp.check_call([*runner, root/"price"], timeout=30)
    cmd[1] = "--joint=budget"
    log = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
    assert re.search(r"[1-9]\d* budget skips", log), log
    assert re.search(r"[1-9]\d* accepted functions", log), log
    sp.check_call(["ld.lld", "-static", "--no-relax", root/"price-main.o",
                   root/"price-ref.o", root/"price.o", "-o", root/"price"])
    sp.check_call([*runner, root/"price"], timeout=30)
    print("3072 allocation replay checks matched Clang")
    cmd[1] = "--joint=hot"
    log = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
    for key in ("hot moves", "hot rescues", "chains"):
        assert re.search(r"[1-9]\d* " + key, log), log
    assert " 0 priced functions," in log
    obj = (root/"price.o").read_bytes()
    cmd[1] = "--joint=hot-ranges"
    sp.check_output(cmd, stderr=sp.STDOUT)
    assert (root/"price.o").read_bytes() == obj
    sp.check_call(["ld.lld", "-static", "--no-relax", root/"price-main.o",
                   root/"price-ref.o", root/"price.o", "-o", root/"price"])
    sp.check_call([*runner, root/"price"], timeout=30)
    print("3072 hot allocation checks matched Clang")

    # Keep the same pressure but put the loop on a cold profile edge.
    cold = text.replace("entry:\n  br label %loop", """entry:
  %rare = icmp eq i64 %x, 0
  br i1 %rare, label %loop, label %a1, !prof !0
a1:
  br label %a2
a2:
  br label %a3
a3:
  br label %a4
a4:
  ret i64 %y""")
    cold += '\n!0 = !{!"branch_weights", i32 1, i32 1000000}\n'
    sp.run(["llvm-as", "-o", root/"price.bc"], input=cold, text=True, check=True)
    log = sp.check_output(cmd, stderr=sp.STDOUT, text=True)
    assert " 0 hot trials," in log and " 0 chains," in log, log
    obj = (root/"price.o").read_bytes()
    sp.check_output(cmd[:1] + cmd[2:], stderr=sp.STDOUT)
    assert (root/"price.o").read_bytes() == obj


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
    # Count only the three zero extensions and four full-width pointer
    # conversions. Narrowing ptrtoint and sign extension must still run.
    sp.run(["llvm-as", "-o", root / "cast.bc"], check=True, text=True,
           input=header + CAST_JOIN + "declare i64 @barrier(i64)\n")
    report = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "cast.bc",
                     root / "cast.o"], capture_output=True, text=True, check=True)
    # Lifting the count mask and logical shift replaces the one output
    # extension with two aliased inputs. Check both sides of the rewrite.
    assert " 7 shared homes," in report.stderr and " 0 compatible graphs," in report.stderr
    report = sp.run([report.args[0], "--ssa-reps", *report.args[1:]],
                    capture_output=True, text=True, check=True)
    lifted = int(cpu == "aarch64")
    assert f" {lifted} compatible graphs," in report.stderr, report.stderr
    assert f" {7 + lifted} shared homes," in report.stderr, report.stderr
    control = sp.run([report.args[0], "--no-compat", *report.args[2:]], capture_output=True,
                     text=True, check=True)
    assert " 7 shared homes," in control.stderr, control.stderr
    # Four shifts in counts and two across the diamond. Neither a
    # competing count nor a call may be crossed in the other functions.
    sp.run(["llvm-as", "-o", root / "counts.bc"], check=True, text=True,
           input=header + SHIFT_COUNTS + "declare i64 @barrier(i64)\n")
    report = sp.run(["build/llvm-object", "tools/llvm_covers.json", root / "counts.bc",
                     root / "counts.o"], capture_output=True, text=True, check=True)
    expected = 6 if cpu == "x86_64" else 0
    assert f" {expected} resident shift counts," in report.stderr, report.stderr
    sp.run(["llvm-as", "-o", root / "chain.bc"], check=True, text=True,
           input=header + CHAIN)
    report = sp.run(["build/llvm-object", "--joint=chains", "tools/llvm_covers.json", root / "chain.bc",
                     root / "chain.o"], capture_output=True, text=True, check=True)
    expected = " 1 chains, 2 chain values," if cpu == "x86_64" else " 0 chains, 0 chain values,"
    assert expected in report.stderr, report.stderr
    ordered_check(header, root)
    prefetch_check(header, root)
    transfer_check(header, root)
    # Count just this fixture so unrelated allocation tests can change.
    sp.run(["llvm-as", "-o", root / "feedback.bc"], input=header + FEEDBACK, text=True, check=True)
    sample = sp.run(
        ["build/llvm-object", "tools/llvm_covers.json", root / "feedback.bc", root / "feedback.o"],
        stderr=sp.PIPE, text=True, check=True,
    )
    expected = 5 if cpu == "x86_64" else 0
    assert f" {expected} feedback pairs," in sample.stderr, sample.stderr
    # The mixed q/t graph in feedback fits the larger register files.
    blocks, skips = (7, 2) if cpu == "x86_64" else (8, 1)
    assert f" {blocks} coupled blocks, {skips} pressure skips," in sample.stderr, sample.stderr
    sp.run(["llvm-as", "-o", root / "schedule.bc"], input=header + SCHEDULE, text=True, check=True)
    sample = sp.run(
        ["build/llvm-object", "tools/llvm_covers.json", root / "schedule.bc", root / "schedule.o"],
        stderr=sp.PIPE, text=True, check=True,
    )
    expected = 1 if cpu == "x86_64" else 0
    assert f" {expected} scheduled windows," in sample.stderr, sample.stderr
    if cpu == "x86_64":
        assert " 1 memory compares," in sample.stderr, sample.stderr

        # Compare actual object bytes for an accepted and a rejected window.
        for ir, accepted in [(SCHEDULE, True), (LOW_GAIN, False)]:
            bc = root / "calibration.bc"
            sp.run(["llvm-as", "-o", bc], input=header + ir, text=True, check=True)
            objects = {}
            for policy in ("source", "candidates", "learned"):
                obj = root / (policy + ".o")
                log = sp.run(
                    ["build/llvm-object", "--schedule-" + policy,
                     "tools/llvm_covers.json", bc, obj],
                    stderr=sp.PIPE, text=True, check=True,
                ).stderr
                if policy == "candidates":
                    assert log.startswith("schedule 1 "), log
                if policy == "learned":
                    assert f" {int(not accepted)} declined schedules," in log, log
                objects[policy] = obj.read_bytes()
            assert objects["source"] != objects["candidates"]
            assert objects["learned"] == objects["candidates" if accepted else "source"]
    sp.run(["llvm-as", "-o", root / "streams.bc"], input=header + STREAMS, text=True, check=True)
    sample = sp.run(
        ["build/llvm-object", "tools/llvm_covers.json", root / "streams.bc", root / "streams.o"],
        stderr=sp.PIPE, text=True, check=True,
    )
    expected = 0 if cpu == "riscv64" else 3
    assert f" {expected} shared streams," in sample.stderr, sample.stderr
    for legal, body in [(False, "define fp128 @fp(fp128 %x) { ret fp128 %x }"), (True, IR)]:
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
                for kind in ("load ops", "spill ops", "promotions", "residues", "vector homes"):
                    assert re.search(r"[1-9]\d* " + kind, result.stderr), result.stderr
                for kind in ("post pairs", "post reloads", "post copies"):
                    assert re.search(r"[1-9]\d* " + kind, result.stderr), result.stderr
                for kind in ("local ties", "local spill recoveries", "early writes"):
                    assert re.search(r"[1-9]\d* " + kind, result.stderr), result.stderr
                assert " 1 resident splits, 1 resident uses" in result.stderr, result.stderr
                assert " 16 vector homes" in result.stderr, result.stderr
                assert re.search(r"[1-9]\d* rebuilt addresses", result.stderr), result.stderr
                assert re.search(r"[1-9]\d* memory compares", result.stderr), result.stderr
            if cpu != "riscv64":
                assert re.search(r"[1-9]\d* indexed", result.stderr), result.stderr
            assert " 9 wide, 0 guarded, 4 scan latches" in result.stderr, result.stderr
            assert " 8 inherited bounds" in result.stderr, result.stderr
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
    aggregate_check(cc, runner, root)
    if cpu == "x86_64":
        loop_plan_check(cc, runner, header, root)
        loop_plan_check(cc, runner, header, root, paths=True)
        priced_check(cc, runner, header, root)
        entry_check(cc, runner, header, root)
        sysv_check(cc, runner, header, root)
        carry_check(cc, runner, header, root)
        cfg_check(cc, runner, header, root)
        flexible_check(cc, header, root)
        predicate_check(cc, header, root)
        region_check(cc, header, root)
        grammar_check(cc, header, root)
        output_check(cc, header, root)
        layout_check(cc, header, root)
        chain_check(cc, header, root)
        loop_spill_check(cc, header, root)
        inline_choice_check(cc, header, root)
        large_mask_check(cc, header, root)
        machine_check(cc, header, root)
        representation_check(cc, header, root)
        parameter_check(cc, header, root)
    if cpu == "riscv64":
        regional_check(cc, runner, header, root)
        mixed_check(cc, runner, header, root)
        partial_check(cc, runner, header, root)
    demand_check(cc, runner, header, root)
    stride_check(cc, runner, header, root)
    memory_check(cc, runner, header, root)
    floating_check(cc, runner, header, root)
    mask_check(cpu, cc, runner, root, header)
    for mode in ("forms", "ties", "both", "learned", "chains", "loops"):
        joint = ["build/llvm-object", "--joint=" + mode, *cmd[1:]]
        log = sp.check_output(joint, env=env, stderr=sp.STDOUT, text=True)
        if cpu != "x86_64":
            assert obj.read_bytes() == first
            continue
        if mode == "loops":
            for key in ("whole loops", "loop plans", "loop homes", "loop orders", "joint forms"):
                assert re.search(r"[1-9]\d* " + key, log), log
        elif mode not in ("ties", "chains"):
            assert re.search(r"[1-9]\d* joint forms", log), log
        if mode not in ("forms", "chains"):
            assert re.search(r"[1-9]\d* joint ties", log), log
        sp.check_call(["ld.lld", "-static", "--no-relax", root / "main.o",
                       obj, "-o", root / "test"])
        sp.check_call([*runner, root / "test"], timeout=30)
    for option in ("--vector-blocks", "--block-values", "--timed-values", "--joint=paths", "--joint=priced", "--joint=abi"):
        values = ["build/llvm-object", option, *cmd[1:]]
        log = sp.check_output(values, env=env, stderr=sp.STDOUT, text=True)
        if cpu == "x86_64":
            for kind in (("scans",) if option == "--vector-blocks" else
                         ("direct arguments",) if option == "--joint=abi" else
                         ("path windows",) if option.startswith("--joint=") else
                         ("value skips", "value slots", "value addresses")):
                assert re.search(r"[1-9]\d* " + kind, log), log
            sp.check_call(["ld.lld", "-static", "--no-relax", root / "main.o",
                           obj, "-o", root / "test"])
            sp.check_call([*runner, root / "test"], timeout=30)
        else:
            assert obj.read_bytes() == first
    extra = ["build/llvm-object", "--page-reads", *cmd[1:]]
    report = sp.check_output(extra, env=env, stderr=sp.STDOUT, text=True)
    assert " 18 wide, 9 guarded, 8 scan latches" in report, report
    assert " 0 resident splits, 0 resident uses" in report, report
    if cpu == "x86_64":
        assert "1 first differences" in report, report
    sp.check_call(
        ["ld.lld", "-static", "--no-relax", root / "main.o", root / "probe.o", "-o", root / "test"]
    )
    sp.check_call([*runner, root / "test"], timeout=30)
    print(cpu, "4096 object checks passed in both memory modes")

    # Keep the generated graph corpus out of the nine-object batch test.
    count = 320
    graphs, driver = recurrence_cases(count)
    sp.run(["llvm-as", "-o", root / "graphs.bc"], input=header + graphs, text=True, check=True)
    sp.run([*cc, "-Ibenchmarks/meaning", "-O2", "-c", "-xc", "-", "-o", root / "oracle.o"],
           input=driver, text=True, check=True)
    # Simplifying a recurrence can disconnect its feedback graph. Keep
    # the original coupling gate on the unchanged IR and execute both.
    variants = {"x86_64": [[], ["--no-grammar"]],
                "riscv64": [[], ["--no-partial"]]}.get(cpu, [[]])
    for options in variants:
        result = sp.run(
            ["build/llvm-object", *options, "tools/llvm_covers.json",
             root / "graphs.bc", root / "graphs.o"],
            stderr=sp.PIPE, text=True, check=True,
        )
        if cpu == "riscv64" and not options:
            assert re.search(r" [1-9]\d* multi-output cuts,", result.stderr), result.stderr
            assert re.search(r" [1-9]\d* shared results,", result.stderr), result.stderr
        elif options or cpu != "x86_64":
            assert f" {count} coupled blocks," in result.stderr, result.stderr
            assert " 0 grammar cuts," in result.stderr, result.stderr
        else:
            assert re.search(r" [1-9]\d* grammar cuts,", result.stderr), result.stderr
        sp.check_call(
            ["ld.lld", "-static", "--no-relax", root / "oracle.o", root / "graphs.o", "-o", root / "test"]
        )
        sp.check_call([*runner, root / "test"], timeout=30)
    print(cpu, count, "recurrence graphs matched Python")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for cpu in ("x86_64", "aarch64", "riscv64"):
            check(cpu, Path(tmp))
