"""Cross-check packed stores and scalar lane fallback with Clang."""

import argparse
from pathlib import Path
import re
import subprocess as sp
import tempfile


def kernel(op, w, bits, name):
    n = bits // w
    t = f"<{n} x i{w}>"
    b = f"<{n} x i1>"
    body = f"""define void @{name}(ptr %a, ptr %b, ptr %d) #0 {{
  %x = load {t}, ptr %a, align 1
  %y = load {t}, ptr %b, align 1
"""
    if op.endswith("sat"):
        fn = f"llvm.{op[:4]}.sat.v{n}i{w}"
        return (f"declare {t} @{fn}({t}, {t})\n" + body +
                f"  %v = call {t} @{fn}({t} %x, {t} %y)\n  store {t} %v, ptr %d, align 1\n  ret void\n}}")
    if op[:3] in ("zip", "uzp", "trn"):
        j = int(op[-1]) - 1
        masks = {"zip": [i//2 + (i%2)*n + j*(n//2) for i in range(n)],
                 "uzp": list(range(j, n*2, 2)),
                 "trn": [i//2*2 + j + (i%2)*n for i in range(n)]}
        mask = ", ".join(f"i32 {i}" for i in masks[op[:3]])
        body += f"  %v = shufflevector {t} %x, {t} %y, <{n} x i32> <{mask}>\n"
    elif op == "broadcast":
        body += f"  %v = shufflevector {t} %x, {t} %y, <{n} x i32> zeroinitializer\n"
    elif op == "reduce":
        fn = f"llvm.vector.reduce.add.v{n}i{w}"
        return (f"declare i{w} @{fn}({t})\n" + body +
                f"  %r = call i{w} @{fn}({t} %x)\n  store i{w} %r, ptr %d, align 1\n  ret void\n}}")
    elif op in ("eq", "sgt", "ugt", "smin", "smax", "umin", "umax"):
        pred = op if len(op) < 4 else op[0] + ("lt" if op.endswith("min") else "gt")
        body += f"  %c = icmp {pred} {t} %x, %y\n"
        if len(op) < 4:
            body += f"  %v = sext {b} %c to {t}\n"
        else:
            body += f"  %v = select {b} %c, {t} %x, {t} %y\n"
    else:
        body += f"  %v = {op} {t} %x, %y\n"
    return body + f"  store {t} %v, ptr %d, align 1\n  ret void\n}}"


def check(cpu, feature, bits, root, cross):
    target = cpu + "-unknown-linux-gnu"
    ops = "add sub mul and or xor eq sgt ugt smin smax umin umax zip1 zip2 trn1 trn2 uzp1 uzp2 broadcast reduce"
    cases = [(op, w) for op in ops.split() for w in (8, 16, 32, 64)]
    cases.extend((op, w) for op in ("uaddsat", "usubsat", "saddsat", "ssubsat") for w in (8, 16))
    names = [f"test_{op}_{w}" for op, w in cases]
    text = f'target triple = "{target}"\n' + "\n".join(
        kernel(op, w, bits, name) for (op, w), name in zip(cases, names))
    names.append("overlap")
    ty = f"<{bits // 8} x i8>"
    text += f"""
define void @overlap(ptr %a, ptr %b, ptr %d) #0 {{
  %x = load {ty}, ptr %a, align 1
  %y = load {ty}, ptr %b, align 1
  store {ty} %x, ptr %b, align 1
  store {ty} %y, ptr %d, align 1
  ret void
}}
"""
    driver = "".join(f"void {name}(void*,void*,void*);\n" for name in names)
    driver += "void (*tests[])(void*,void*,void*) = {" + ",".join(names) + "};\n"
    driver += """
#include <stdio.h>
int main(void) {
  unsigned char data[160];
  unsigned seed = 123;
  for (unsigned k = 0; k < sizeof tests / sizeof tests[0]; ++k)
    for (int i = 0; i < 64; ++i) {
      for (int j = 0; j < 160; ++j) {
        seed = 1664525u * seed + 1013904223u;
        data[j] = i == 0 ? 0 : i == 1 ? 255 : seed >> 24;
      }
      tests[k](data+1, data+49, data+(i%3 == 0 ? 2 : i%3 == 1 ? 49 : 99));
      fwrite(data, 160, 1, stdout);
    }
}
"""
    (root / "driver.c").write_text(driver)
    cc = ["clang", "--target=" + target, "-fuse-ld=lld", "-static", "-O2"]
    if cross and cpu != "x86_64":
        cc += ["--sysroot=" + str(cross / (cpu + "-linux-gnu")), "--gcc-toolchain=" + str(cross)]
    runner = [] if cpu == "x86_64" else ["qemu-" + cpu]
    for mode in ("clang", "packed", "scalar"):
        attrs = feature if mode != "scalar" else ("-sse2" if cpu == "x86_64" else "-neon")
        ir = text + f'\nattributes #0 = {{ "target-features"="{attrs}" }}\n'
        bc, obj, exe = root / "input.bc", root / "test.o", root / "test"
        sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
        if mode == "clang":
            sp.run(["clang", "--target=" + target, "-O2", "-c", bc, "-o", obj], check=True)
        else:
            flags = ["--packed-copies"] if mode == "packed" else []
            result = sp.run(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                            capture_output=True, text=True)
            if result.returncode:
                raise ValueError(result.stderr)
            log = result.stderr
            copies = int(re.search(r"(\d+) packed copies", log)[1])
            if copies != (2 if mode == "packed" else 0):
                raise ValueError("unexpected copy coverage")
            hits = int(re.search(r"(\d+) packed stores", log)[1])
            print(cpu, attrs, hits, "packed of", len(cases), "copies", copies, flush=True)
            if hits != ({"sse2": 39, "avx2": 40, "neon": 71}[feature[1:]] if mode == "packed" else 0):
                raise ValueError("unexpected SIMD coverage")
        sp.run([*cc, root / "driver.c", obj, "-o", exe], check=True)
        actual = sp.check_output([*runner, exe])
        if mode == "clang":
            expected = actual
        elif len(expected) != len(actual):
            raise ValueError("short output")
        elif expected != actual:
            k = next(i for i, (a, b) in enumerate(zip(expected, actual)) if a != b)
            raise ValueError((cpu, mode, names[k//(160*64)], k//160%64))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cross", type=Path)
    parser.add_argument("--arm", action="store_true")
    parser.add_argument("--avx", action="store_true")
    opts = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check("x86_64", "+sse2", 128, Path(tmp), None)
        if opts.avx:
            check("x86_64", "+avx2", 256, Path(tmp), None)
        if opts.arm:
            check("aarch64", "+neon", 128, Path(tmp), opts.cross)
