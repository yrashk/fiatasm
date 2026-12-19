"""Run only with trusted local bases. Exercise each encoding and composed windows."""
from pathlib import Path
import random
import subprocess
import sys
import tempfile

import unicorn as u
from unicorn.arm64_const import UC_ARM64_REG_X0
from unicorn.x86_const import UC_X86_REG_RAX

from basis import read_basis
from blocks import blocks

M = (1 << 64) - 1
CPU = {
    "a64": (u.UC_ARCH_ARM64, u.UC_MODE_ARM, UC_ARM64_REG_X0),
    "x64": (u.UC_ARCH_X86, u.UC_MODE_64, UC_X86_REG_RAX),
}


def run(x, window):
    for part in window:
        op, arg = part.lstrip(",").split(":")
        k = int(arg)
        if op == "shl":
            x <<= k
        elif op == "lshr":
            x >>= k
        elif op == "ashr":
            x = (x if x < 1 << 63 else x - (1 << 64)) >> k
        elif op == "and":
            x &= k
        elif op == "or":
            x |= k
        elif op == "xor":
            x ^= k
        else:
            raise ValueError(op)
        x &= M
    return x


def rvcheck(cases, tests):
    # Unicorn lacks the Zba/Zbs forms found by direct synthesis.
    lib = Path("lib").resolve()
    src = [f'include "{lib}/rv64.fi"', "let ELF_MACHINE = 243",
           f'include "{lib}/elf.fi"', "start:"]
    data = []
    for i, (window, code) in enumerate(sorted(cases)):
        src += [f"li x12, data{i}", f"li x13, {len(tests)}", f"again{i}:",
                "ld x10, [x12 + 0]", "ld x11, [x12 + 8]"]
        if code:
            src.append("emit 1, " + ", ".join(map(str, bytes.fromhex(code))))
        src += [f"beq x10, x11, good{i}", "li x10, 1", "li x17, 93", "ecall",
                f"good{i}:", "addi x12, x12, 16", "addi x13, x13, -1",
                f"bne x13, x0, again{i}"]
        data.append(f"data{i}:")
        data.extend(f"emit 8, {x}, {run(x, window)}" for x in tests)
    src += ["li x10, 0", "li x17, 93", "ecall", "fill (0-$) & 7", *data, "image_end:", "bss_end:"]
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "test.fi"
        path.write_text("\n".join(src) + "\n")
        out = path.with_suffix(".elf")
        subprocess.run(["build/fiat", path, out], check=True)
        out.chmod(0o700)
        subprocess.run(["qemu-riscv64", out], check=True, timeout=30)


def check(arch, basis, files):
    cases = set()
    direct = set()
    forms = read_basis(basis, arch)
    for op, k, code, _ in forms:
        token = op.removeprefix("direct.") + ":" + k
        direct.add(token)
        cases.add(((token,), code))

    rows = [["and:4294967295"], ["and:9218868437227405312"],
            ["or:1023"], ["or:-9218868437227405313"], ["shl:9", "/", "lshr:9"], ["shl:9", ",shl:9"]]
    for f in files:
        for row in blocks(Path(f).read_text().splitlines()):
            if any(t != "/" for _, t in row):
                rows.append([t for _, t in row])
    data = "".join(" ".join(row) + "\n" for row in rows)
    cmd = ["build/select", basis]
    output = subprocess.check_output(cmd, input=data, text=True)
    plans = output.splitlines()
    assert output == subprocess.check_output(cmd, input=data, text=True), "nondeterministic plans"
    if not any(op.startswith("direct.") for op, *_ in forms):
        for depth, plan in enumerate(plans[:4], 2):
            assert plan.startswith(f" 1:{depth}:"), plan
    assert " / " in plans[4] and len(plans[4].split()) == 3
    assert plans[5].startswith(" 2:"), plans[5]
    direct_total = sum(t.lstrip(",") in direct for row in rows[6:] for t in row)
    covered = shared = cost = 0
    for num, (row, plan) in enumerate(zip(rows, plans, strict=True)):
        i = 0
        for part in plan.split():
            if part == "/":
                i += 1
                continue
            length, depth, code = part.split(":")
            j = i + int(length)
            assert j <= len(row) and all(t.startswith(",") for t in row[i+1:j])
            if num >= 6:
                hits = sum(t.lstrip(",") in direct for t in row[i:j])
                covered += hits
                if hits == j-i:
                    shared += hits
                    cost += int(depth)
            cases.add((tuple(row[i:j]), code))
            i = j
        assert i == len(row)
    for bad in ["shl:64", ",shl:1", "/ ,and:7"]:
        assert subprocess.run(cmd, input=bad, text=True, stderr=subprocess.PIPE).returncode != 0
    rng = random.Random(7)
    tests = [0, M, M - 1, M >> 1] + [1 << i for i in range(64)] + [rng.getrandbits(64) for _ in range(16)]
    if arch == "rv64":
        rvcheck(cases, tests)
    else:
        emulate(arch, cases, tests)
    assert covered == direct_total
    print("direct hits in selected windows", covered, "fully direct ops", shared, "selected cost", cost)
    print(arch, len(cases), "distinct window/byte pairs,", len(cases)*len(tests), "checks")


def emulate(arch, cases, tests):
    isa, mode, reg = CPU[arch]
    vm = u.Uc(isa, mode)
    addr = 0x10000
    vm.mem_map(addr, 1 << 20)
    for window, code in sorted(cases):
        raw = bytes.fromhex(code)
        if raw:
            vm.mem_write(addr, raw)
        for x in tests:
            vm.reg_write(reg, x)
            if raw:
                vm.emu_start(addr, addr + len(raw), count=6)
            got = vm.reg_read(reg) & M
            want = run(x, window)
            if got != want:
                raise ValueError((arch, window, code, x, got, want))
        addr += 64


if __name__ == "__main__":
    check(sys.argv[1], sys.argv[2], sys.argv[3:])
