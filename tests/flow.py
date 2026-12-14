"""Check structured Lira against explicit branches and execute on four targets."""

from pathlib import Path
import subprocess
import sys
import tempfile

LIB = Path("lib").resolve()
ENGINES = ("build/fiat0", "build/fiat-x64")
STRUCTURED = """
for r1, 0, 5
    if.eq r1, 2
        continue
    endif
    add r0, r1
done
"""
EXPLICIT = """
set r1, 0
test:
    jge r1, 5, finish
    jne r1, 2, take
    jmp step
take:
    add r0, r1
step:
    add r1, 1
    jmp test
finish:
"""
BODY = """
set r0, 0
""" + STRUCTURED + """
jne r0, 8, fail
for r1, 3, 3
    jmp fail
done
set r2, 0
while r2
    jmp fail
done
set r3, 3
for r1, 0, r3
    set r2, 4
    while r2
        sub r2, 1
        if.eq r2, 3
            continue
        otherwise
            if.lt r2, 2
                break
            endif
        endif
        add r0, 1
    done
done
jne r0, 11, fail
repeat
    add r0, 1
    cset.eq r1, r0, 13
    continue
    jmp fail
until r1
jne r0, 13, fail
for r1, 0, 4
    switch r1
    case 0
        add r0, 1
        continue
    case 1
        switch r0
        case 14
            add r0, 2
        default
            jmp fail
        endswitch
        break
        jmp fail
    case 2
        add r0, 3
    default
        add r0, 4
    endswitch
    add r0, 10
done
jne r0, 53, fail
switch r0
case 0
    jmp fail
endswitch
"""
GHOSTS = """
set r1, 2
ghost cond = r1
while cond
    assert !known(cond)
    sub r1, 1
done
jne r1, 0, fail
repeat
    add r1, 1
    cset.eq r2, r1, 2
    ghost flag = r2
until flag
jne r1, 2, fail
ghost counter = r3
ghost limit = r1
for counter, 0, limit
    sub r1, 1
done
jne r3, 1, fail
ghost bound = 3
for r2, 0, bound + 1
done
jne r2, 4, fail
ghost selector = r2
switch selector
case 0
    jmp fail
    ghost chosen = r2
case chosen
    add r2, 1
default
    jmp fail
endswitch
jne r2, 5, fail
switch r2
case 0
    jmp fail
    ghost match = 5
case match
    add r2, 1
default
    jmp fail
endswitch
jne r2, 6, fail
switch r2
default
    add r2, 1
endswitch
jne r2, 7, fail
"""
NEGATIVE = {
    "done": "done needs",
    "case 1": "expected switch",
    "default": "expected switch",
    "endswitch": "endswitch needs",
    "until r0": "until needs",
    "otherwise": "otherwise needs",
    "endif": "expected an if",
    "while r0": "unclosed block",
    "if.eq r0, 1": "unclosed block",
    "switch r0\ncase 1": "unclosed block",
    "switch r0\nadd r1, 1\ncase 2\nendswitch": "switch must start",
    "switch r0\nbreak\ndefault\nendswitch": "switch must start",
    "switch r0\ndefault\ndefault\nendswitch": "expected switch",
    "for r1, 0, 1\nendif\ndone": "expected an if",
    "break": "break outside",
    "switch r1\ncase 1\ncontinue\nendswitch": "continue outside",
    "if.eq r0, 1\notherwise\notherwise\nendif": "otherwise needs",
    "while r1\nendif": "expected an if",
    "repeat\ndone": "done needs",
    "switch r1\ndefault\ncase 1\nendswitch": "expected switch",
    "switch r1\nendswitch": "empty switch",
    "repeat": "unclosed block",
}


def program(arch):
    if arch == "wasm":
        header = "wasm.module.begin\norg WASM_BASE\ndata_start:\nstart:\n"
    else:
        header = f'include "{LIB}/std.fi"\ninclude "{LIB}/elf.fi"\ninclude "{LIB}/linux.fi"\n'
    source = header + "main:\n    begin\n" + BODY + GHOSTS
    # Comparing -1 with 1 distinguishes signed and unsigned branches.
    source += "set r2, 1\n"
    for op, expected in {
        "eq": (False, False, True, False), "ne": (True, True, False, True),
        "lt": (True, True, False, False), "le": (True, True, True, False),
        "gt": (False, False, False, True), "ge": (False, False, True, True),
        "b": (False, True, False, False), "ae": (True, False, True, True),
    }.items():
        for x, take in zip((-1, 0, 1, 2), expected):
            check = "otherwise\njmp fail" if take else "jmp fail"
            source += f"set r1, {x}\nif.{op} r1, r2\n{check}\nendif\n"
    return source + """
    set r0, 0
    dev DEV_EXIT
fail:
    set r0, 1
    dev DEV_EXIT
image_end:
let bss_end = image_end + 0x10000
"""


def check(tmp, arch, runner):
    src, binary = tmp / "test.fi", tmp / "out"
    prefix = f'include "{LIB}/lira-{arch}.fi"\ninclude "{LIB}/flow.fi"\n'

    def assemble(body):
        src.write_text(prefix + body)
        results = []
        for engine in ENGINES:
            subprocess.run([engine, src, binary], check=True)
            results.append(binary.read_bytes())
        assert results[0] == results[1], f"{arch}: assembler disagreement"
        return results[0]

    assert assemble(STRUCTURED) == assemble(EXPLICIT), arch
    assemble(program(arch))
    binary.chmod(0o755)
    subprocess.run([*runner, binary], timeout=10, check=True)
    for body, message in NEGATIVE.items():
        src.write_text(prefix + body + "\n")
        for engine in ENGINES:
            result = subprocess.run([engine, src, binary], capture_output=True, text=True)
            errors = result.stderr.strip().splitlines()
            assert result.returncode and len(errors) == 1 and f"flow: {message}" in errors[0], (
                engine, body, result.stderr)
    print(f"flow {arch}: bytes, execution and diagnostics passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="build") as folder:
        for target, command in (("x64", []), ("a64", [sys.argv[1]]),
                                ("rv64", [sys.argv[2]]), ("wasm", ["node", "tools/fiat-wasm.js"])):
            check(Path(folder), target, command)
