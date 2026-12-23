"""Exercise count selection and per-function x86 feature boundaries."""
from pathlib import Path
import re
import subprocess as sp
import tempfile


def module():
    features = ["+bmi2", "+bmi", "+lzcnt", "+popcnt", "+bmi,+lzcnt,+popcnt",
                "+bmi,-bmi,+lzcnt,-lzcnt,+popcnt,-popcnt", ""]
    names = []
    lines = ['target triple = "x86_64-pc-linux-gnu"']
    for w in (32, 64):
        t = f"i{w}"
        for op in ("ctlz", "cttz", "ctpop"):
            count = op != "ctpop"
            fun = f"@llvm.{op}.{t}"
            lines.append(f"declare {t} {fun}({t}{', i1 immarg' if count else ''})")
            for poison in range(2 if count else 1):
                for j, feature in enumerate(features):
                    name = f"test{len(names)}"
                    names.append(name)
                    attr = f' "target-features"="{feature}"' if feature else ""
                    lines.append(f"define i64 @{name}(i64 %x){attr} {{")
                    src = "%x"
                    if w == 32:
                        lines.append("  %narrow = trunc i64 %x to i32")
                        src = "%narrow"
                    if poison:
                        lines.append(f"  %z = icmp eq {t} {src}, 0")
                        lines.append(f"  %v = select i1 %z, {t} 1, {t} {src}")
                        src = "%v"
                    arg = f", i1 {poison}" if count else ""
                    lines.append(f"  %n = call {t} {fun}({t} {src}{arg})")
                    out = "%n"
                    if w == 32:
                        lines.append("  %wide = zext i32 %n to i64")
                        out = "%wide"
                    lines.extend([f"  ret i64 {out}", "}"])
    # Truncated 64-bit counts can share their input home with a word use.
    # Keep the non-feature scan result separate when its truncation escapes.
    for op, feature in (("ctlz", "+lzcnt"), ("cttz", "+bmi"), ("ctpop", "+popcnt")):
        for use in ("shift", "add", "escape"):
            for direct in (False, True):
                name = f"view{len(names)}"
                names.append(name)
                attr = f' "target-features"="{feature}"' if direct else ""
                lines.append(f"define i64 @{name}(i64 %x){attr} {{")
                lines.append("  %input = or i64 %x, 4294967296")
                arg = ", i1 true" if op != "ctpop" else ""
                lines.append(f"  %v = call i64 @llvm.{op}.i64(i64 %input{arg})")
                lines.append("  %word = trunc i64 %v to i32")
                out = "%word"
                if use == "add":
                    lines.append("  %other = trunc i64 %x to i32")
                    lines.append("  %sum = add i32 %word, %other")
                    out = "%sum"
                elif use == "shift":
                    lines.append("  %shift = lshr i32 %word, 3")
                    out = "%shift"
                lines.extend([f"  %wide = zext i32 {out} to i64", "  ret i64 %wide", "}"])
    return "\n".join(lines) + "\n", names


def driver(names):
    text = "#include <stdint.h>\n#include <stdio.h>\ntypedef uint64_t fn(uint64_t);\n"
    text += "".join(f"extern fn {name};\n" for name in names)
    return text + "fn *tests[] = {" + ", ".join(names) + "};\n" + """
int main(void) {
    uint64_t x = 0;
    for (unsigned i = 0; i < 4096; i++) {
        uint64_t v = i == 0 ? 0 : i < 65 ? (UINT64_C(1) << (i-1)) :
                     i < 129 ? ~(UINT64_C(1) << (i-65)) : x;
        for (unsigned j = 0; j < sizeof tests / sizeof *tests; j++) {
            uint64_t y = tests[j](v);
            if (fwrite(&y, sizeof y, 1, stdout) != 1) return 1;
        }
        x = x * 6364136223846793005ULL + 1;
    }
}
"""


def check(root):
    ir, names = module()
    bc, obj, src, exe = (root / f"case.{ext}" for ext in ("bc", "o", "c", "exe"))
    src.write_text(driver(names))
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    for mode in ("clang", "fallback", "direct"):
        if mode == "clang":
            sp.run(["clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc,
                    "-o", obj], check=True)
        else:
            flags = ["--bitstream"] if mode == "direct" else []
            log = sp.check_output(["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj],
                                  stderr=sp.STDOUT, text=True)
            if int(re.search(r"(\d+) direct counts", log)[1]) != (27 if flags else 0):
                raise ValueError(log)
            if int(re.search(r"(\d+) count views", log)[1]) != (13 if flags else 0):
                raise ValueError(log)
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", src, obj, "-o", exe], check=True)
        data = sp.check_output(["qemu-x86_64", "-cpu", "max", exe], timeout=30)
        if len(data) != 4096 * len(names) * 8:
            raise ValueError("short result")
        if mode == "clang":
            expected = data
        elif data != expected:
            i = next(i for i, (a, b) in enumerate(zip(data, expected)) if a != b)
            raise ValueError((mode, divmod(i // 8, len(names))))
    print(len(names) * 4096, "count cases matched Clang in both modes")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
