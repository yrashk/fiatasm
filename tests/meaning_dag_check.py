"""Compile every advertised projection and execute on native Linux or QEMU."""

import ctypes as c
from dataclasses import replace
import platform
import random
import shutil
import subprocess as sp
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "tools")
from function_dag import ARCH, discover, source_regs, means


class Node(c.Structure):
    _fields_ = [("op", c.c_int), ("a", c.c_uint), ("b", c.c_uint), ("literal", c.c_uint64)]


backend = c.CDLL("./build/libmeaning.so")
emit = backend.fp_dag_emit
emit.restype = c.c_size_t
emit.argtypes = [c.POINTER(Node), c.c_size_t, c.c_int, c.c_void_p, c.c_size_t]
backend.fp_dag_find.argtypes = [c.c_char_p]
ops, inv = discover()
rows = sp.check_output(["build/fiatm", "synth", "--dag", "--list"], text=True).splitlines()
assert len(rows) == len(ops)
entries = {}
for i, (row, op) in enumerate(zip(rows, ops), 1):
    name, arity, *steps = row.split()
    assert (
        name == op.key
        and int(arity) == (1 if op.domain else op.arity)
        and backend.fp_dag_find(name.encode()) == i
    )
    assert backend.fp_dag_domain(i) == op.domain
    entries[name] = (i, list(map(int, steps)))
# Keep the fixed inventory separate from the added parameterized keys.
portable = [o for o in ops if all(entries[o.key][1])]
assert len({o.index for o in portable if not o.domain}) >= 215
assert sum(bool(o.domain) for o in portable) >= 17
libs = {a: means.Lib(f"lib/{a}.fi") for a in ARCH}
mask = (1 << 64) - 1
rng = random.Random(27)
samples = [
    (0, 0, 0),
    (1, 1, 1),
    (mask, 0, 2),
    (mask, 63, 7),
    (1 << 63, 64, 31),
    (1 << 63, 65, 32),
    (1 << 32, mask, mask),
    (0x123456789ABCDEF0, 31, 63),
    (mask - 1, 32, 1),
]
samples += [tuple(rng.getrandbits(64) for _ in range(3)) for _ in range(7)]


def reference(op, x, y):
    lib = libs[op.arch]
    m = means.Machine(lib)
    for r, v in zip(op.inputs, (x, y)):
        m.R["reg"][r] = v
    _, trap = m.run(lib.bind(*lib.find(op.source)), 0, op.size)
    assert not trap
    return m.R["reg"][source_regs(op.arch)[0]]


def check(idx, arch, cpu, d):
    pool = []
    bound = []
    for o in ops:
        if not entries[o.key][1][idx]:
            continue
        if not o.domain:
            pool.append(o)
            continue
        lo = -(1 << (-o.domain - 1)) if o.domain < 0 else 0
        hi = lo + (1 << abs(o.domain)) - 1
        for k in (lo - 1, hi + 1):
            bad = Node(entries[o.key][0], 0, 0, k)
            assert not emit(c.byref(bad), 1, idx, c.create_string_buffer(4160), 4160)
        boundaries = {-33, -32, -31, 31, 32, 33, 63, 64}
        probes = {lo, lo + 1, 0, 13, hi - 1, hi, rng.randint(lo, hi)}
        probes.update(range(max(-32, lo), min(hi + 1, 32 if lo < 0 else 64)))
        for k in sorted(probes | {k for k in boundaries if lo <= k <= hi}):
            bound.append(replace(o, arity=1, source=o.source.format(k)))
    assert len(bound) >= 50
    assert pool
    target = ("x64", "a64", "rv64im")[idx]
    # These gates would fail if cross-ISA search degenerated to direct forms.
    assert entries["rv64.andn.reg.reg.reg"][1][idx] == (2, 1, 2)[idx]
    assert entries["rv64.slt.reg.reg.reg"][1][idx] == (3, 2, 1)[idx]
    assert entries["a64.ctz.reg.reg"][1][1] == 2
    if idx != 2:
        for name in ("rv64.max.reg.reg.reg", "a64.umin.reg.reg.reg"):
            assert entries[name][1][idx] == 2
    path = d / "check.dag"
    cli = ["build/fiatm", "synth", "--dag", target, path]
    for invalid in [
        "",
        "const 18446744073709551616",
        "rv64.add.reg.reg.reg 0 3",
        "rv64.add.reg.reg.reg 0",
        "unknown 1",
        "rv64.addi.reg.reg.imm 0",
        "rv64.addi.reg.reg.imm 0 -2049",
        "rv64.addi.reg.reg.imm 0 2048",
        "rv64.slli.reg.reg.imm 0 64",
        "const 1\n" * 65,
        "rv64.clmul.reg.reg.reg 0 1",
    ]:
        path.write_text(invalid + "\n")
        failed = sp.run(cli, capture_output=True)
        assert failed.returncode == 1 and not failed.stdout
    tests = [[(o, 0, 1)] for o in pool]
    tests.extend([(o, 0, 1)] for o in bound)
    pool += bound
    # Keep more than four values live, then use all of them. Shared inputs
    # and nontrivial constants exercise register reuse and stack addressing.
    add = next(o for o in pool if o.key == "rv64.add.reg.reg.reg")
    # Keep the third incoming argument live across the implicit x64 pair.
    for key in ("rv64.divu.reg.reg.reg", "a64.udiv.reg.reg.reg", "rv64.remu.reg.reg.reg"):
        division = next(o for o in pool if o.key == key)
        tests.append([(division, 0, 1), (add, 3, 2)])
    for size in [5, 26, 32]:
        tests.append(
            [(None, rng.getrandbits(64), 0) for _ in range(size)]
            + [(add, 2 if j == 0 else 2 + size + j, 3 + j) for j in range(size)]
        )
    rotate = next(o for o in pool if o.key == "rv64.rol.reg.reg.reg")
    for key in (
        "rv64.min.reg.reg.reg",
        "rv64.cpop.reg.reg",
        "rv64.clz.reg.reg",
        "rv64.ctz.reg.reg",
        "x64.bzhi.reg.reg.reg",
    ):
        assert entries[key][1][idx]
    count = next(o for o in pool if o.key == "rv64.clzw.reg.reg")
    tests.append([(count, 2 + i, 0) for i in range(64)])
    tests.append([(rotate, 2 + i, 1) for i in range(64)])
    for _ in range(24):
        tests.append(
            [(rng.choice(pool), rng.randrange(i + 3), rng.randrange(i + 3)) for i in range(12)]
        )
    asm = [".text"]
    outputs = []
    code = c.create_string_buffer(64 * 96 * 64 + 128)
    # A direct shift should use fewer bytes than materializing a register count.
    small = Node(entries["rv64.slli.reg.reg.imm"][0], 0, 0, 13)
    size = emit(c.byref(small), 1, idx, code, len(code))
    fixed = Node(entries["rv64.slli.reg.reg.7"][0], 0, 0, 0)
    assert size == emit(c.byref(fixed), 1, idx, code, len(code)) > 0
    assert not emit(None, 0, idx, code, len(code))
    for bad in [Node(-1, 0, 0), Node(entries[add.key][0], 3, 0), Node(entries[add.key][0], 1, 3)]:
        assert not emit(c.byref(bad), 1, idx, code, len(code))
    for j, program in enumerate(tests):
        nodes = (Node * len(program))(
            *(
                (
                    Node(entries[o.key][0], a, b, int(o.source.split()[-1]) if o.domain else 0)
                    if o
                    else Node(0, 0, 0, a)
                )
                for o, a, b in program
            )
        )
        n = emit(nodes, len(nodes), idx, code, len(code))
        assert 0 < n <= len(code)
        raw = code.raw[:n]
        # Exercise every field through the C entry point. Sample the CLI
        # for single nodes and compare every composed input byte for byte.
        if j >= len(pool) or (j >= len(pool) - len(bound) and j % 17 == 0):
            path.write_text(
                "".join(
                    (
                        f"{o.key} {a}"
                        + (f" {o.source.split()[-1]}" if o.domain else "")
                        + (f" {b}" if o.arity == 2 else "")
                        + "\n"
                        if o
                        else f"const {a}\n"
                    )
                    for o, a, b in program
                )
            )
            assert bytes.fromhex(sp.check_output(cli, text=True)) == raw
        assert not emit(nodes, len(nodes), idx, code, 1)
        asm.extend(
            [".balign 16", f".global gen{j}", f"gen{j}:", ".byte " + ",".join(map(str, raw))]
        )
        row = []
        for sample in samples:
            v = list(sample)
            for o, a, b in program:
                v.append(reference(o, v[a], v[b]) if o else a)
            row.append(v[-1])
        outputs.append(row)
    names = [f"gen{i}" for i in range(len(tests))]

    def array(data):
        return (
            "{" + ",".join("{" + ",".join(str(x) + "UL" for x in row) + "}" for row in data) + "}"
        )

    (d / "gen.s").write_text("\n".join(asm) + "\n")
    (d / "run.c").write_text(f"""
typedef unsigned long U;
#include "linux.h"
typedef U Fn(U,U,U);
extern Fn {','.join(names)};
static Fn *const table[]={{ {','.join(names)} }};
static const U inputs[][3]={array(samples)};
static const U want[][{len(samples)}]={array(outputs)};
int main(void) {{
 for(int i=0;i<{len(tests)};i++)for(int k=0;k<{len(samples)};k++) {{
  const U *v=inputs[k];
  U got=table[i](v[0],v[1],v[2]);
  if(got!=want[i][k]){{output(i);output(k);output(got);return 1;}}
 }}
 return 0;
}}
""")
    cc = ["clang", f"--target={cpu}-linux-gnu", "-c"]
    if idx == 2:
        cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
    sp.check_call([*cc, d / "gen.s", "-o", d / "gen.o"])
    sp.check_call(
        [
            *cc,
            "-Ibenchmarks/meaning",
            "-ffreestanding",
            "-fno-pic",
            "-fno-stack-protector",
            "-O2",
            d / "run.c",
            "-o",
            d / "run.o",
        ]
    )
    sp.check_call(["ld.lld", "-static", "--no-relax", d / "gen.o", d / "run.o", "-o", d / "run"])
    runner = (
        []
        if cpu == platform.machine()
        else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
    )
    p = sp.run([*runner, d / "run"], capture_output=True)
    if p.returncode:
        if p.stdout:
            j, k, got = map(int, p.stdout.split())
            raise AssertionError(
                (
                    arch,
                    [o.key if o else "const" for o, a, b in tests[j]],
                    samples[k],
                    got,
                    outputs[j][k],
                )
            )
        raise AssertionError((arch, p.returncode, p.stderr))
    print(
        arch, len(pool), "projections", len(tests) * len(samples), "comparisons passed", flush=True
    )


with tempfile.TemporaryDirectory() as root:
    for i, (arch, cpu) in enumerate(zip(ARCH, ("x86_64", "aarch64", "riscv64"))):
        check(i, arch, cpu, Path(root))
