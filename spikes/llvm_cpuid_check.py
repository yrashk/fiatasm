"""Verify dead x64 register probes and ensure barriers and used results survive."""

from pathlib import Path
import re
import subprocess as sp
import tempfile

FORMS = (
    ("i32", "={ax},{ax},~{ebx},~{ecx},~{edx}", "i32 0"),
    ("{i32, i32, i32}", "={ax},={cx},={dx},{ax},~{ebx}", "i32 1"),
    ("{i32, i32, i32}", "={ax},={bx},={cx},{ax},{cx},~{edx}", "i32 7, i32 0"),
)


def module():
    ir = ['target triple = "x86_64-pc-linux-gnu"']
    expected = {}
    for index, (ty, spec, args) in enumerate(FORMS):
        for mode in ("used", "dead", "barrier", "memory", "convergent", "unknown"):
            name = f"query{index}_{mode}"
            expected[name] = int(mode != "dead")
            asm = "asm sideeffect" if mode == "barrier" else "asm"
            attrs = " nounwind" if mode != "unknown" else ""
            if mode != "memory":
                attrs += " memory(none)"
            if mode == "convergent":
                attrs += " convergent"
            ir.append(f"define i32 @{name}() {{")
            ir.append(f'  %r = call {ty} {asm} "cpuid", '
                      f'"{spec},~{{dirflag}},~{{fpsr}},~{{flags}}"({args}){attrs}')
            result = "42"
            if mode == "used":
                result = "%r"
                if index:
                    ir.append(f"  %v = extractvalue {ty} %r, 1")
                    result = "%v"
            ir.extend([f"  ret i32 {result}", "}"])
    return "\n".join(ir) + "\n", expected


def check(tmp):
    ir, expected = module()
    bc, obj = tmp / "input.bc", tmp / "query.o"
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    command = ["build/llvm-object", "tools/llvm_covers.json", bc, obj]
    log = sp.check_output(command, text=True, stderr=sp.STDOUT)
    if "3 dead queries," not in log:
        raise ValueError(log)
    asm = sp.check_output(["objdump", "-d", obj], text=True)
    observed = {}
    for line in asm.splitlines():
        if m := re.search(r"<(query\w+)>:$", line):
            current = m[1]
            observed[current] = 0
        elif re.search(r"\bcpuid\b", line):
            observed[current] += 1
    if observed != expected:
        raise ValueError((observed, log))
    # Unknown constraints must still fail even for an unused expression.
    single = ir.split("define i32 @query0_dead() {")[1].split("\n}")[0]
    invalid = ir.split("define ")[0] + "define i32 @bad() {" + single.replace(
        "={ax},{ax},~{ebx}", "={ax},{ax},~{esi}") + "\n}\n"
    sp.run(["llvm-as", "-o", bc], input=invalid, text=True, check=True)
    job = sp.run(command, capture_output=True, text=True)
    if not job.returncode or "unsupported cpuid signature" not in job.stderr:
        raise ValueError(job.stderr)
    print("18 CPUID cases and unsupported constraints checked")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
