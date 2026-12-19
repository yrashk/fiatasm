"""Build the slot ABI once. Feed dense SSA nodes to C++ and execute the exact bytes."""

from pathlib import Path
import argparse, random, re, struct, subprocess, tempfile
from mine import REGS, forests
from render import encode
from bind import shape
from live import keyed, later_uses
from apply import TRIPLE
from check import evaluate, MASK


def harness(arch):
    # These are fixed ABI stubs, independent of the training and test modules.
    start, load, store = {
        "x64": ("movq %rdi,%r8", "movq {}(%r8),%{}", "movq %{},{}(%r8)"),
        "rv64": ("mv t0,a0", "ld {1},{0}(t0)", "sd {},{}(t0)"),
        "a64": ("mov x9,x0", "ldr {1},[x9,#{0}]", "str {},[x9,#{}]"),
    }[arch]
    regs = REGS[arch].split()[:3]
    asm = [start, "ret"]
    for offset in range(0, 2048, 8):
        asm.extend(load.format(offset, r) for r in regs)
        asm.append(store.format(regs[0], offset))
    result = subprocess.check_output(
        ["llvm-mc", "-triple=" + TRIPLE[arch], "--show-encoding"],
        input="\n".join(asm) + "\n",
        text=True,
    )
    parts = re.findall(r"encoding: \[([^\]]+)\]", result)
    assert len(parts) == len(asm)
    return (
        ["".join(b.strip()[2:] for b in s.split(",")) for s in parts[:2]]
        + ["256"]
        + [bytes(int(b, 16) for b in s.split(",")).hex() for s in parts[2:]]
    )


def fixture(arch, files, hybrid=False):
    rng = random.Random(945)
    blocks = []
    vectors = bytearray()
    for f in files:
        lines = Path(f).read_text().splitlines()
        later = later_uses(lines) if hybrid else {}
        for b in forests(lines):
            if not b:
                continue
            ids = {}

            def slot(x):
                return ids.setdefault(x, len(ids)) if x.startswith("%") else -1

            nodes = [
                (*keyed(b[d], later), slot(x), slot(y), slot(d)) for d, (op, x, y, *_) in b.items()
            ]
            n = len(ids)
            if n > 256:
                raise ValueError(n)
            blocks.append(str(len(nodes)) + "\n" + "\n".join(" ".join(map(str, t)) for t in nodes))
            vectors.extend(struct.pack("<Q", n))
            for case in range(12):
                state = [
                    (0, MASK, 1, 1 << 63)[case] if case < 4 else rng.getrandbits(64) for _ in ids
                ]
                vectors.extend(struct.pack("<%dQ" % n, *state))
                for d, (op, x, y, *_) in b.items():
                    state[ids[d]] = evaluate(
                        shape(op, x, y), [state[ids[t]] for t in (x, y) if t in ids]
                    )
                vectors.extend(struct.pack("<%dQ" % n, *state))
    if not blocks:
        raise ValueError("no eligible blocks")
    return blocks, vectors


def run(arch, code, vectors):
    target = TRIPLE[arch]
    entry = {
        "rv64": "call test; li a7,93; ecall",
        "a64": "bl test; mov x8,#93; svc #0",
        "x64": "call test; mov %eax,%edi; mov $60,%eax; syscall",
    }[arch]
    asm = [".text", ".globl _start", "_start: " + entry]
    for i, s in enumerate(code):
        asm.append(
            f".balign 4\nf{i}: .byte " + ",".join("0x" + s[j : j + 2] for j in range(0, len(s), 2))
        )
    asm += [".section .rodata", ".balign 8", ".globl funcs", "funcs:"]
    asm.extend(f".quad f{i}" for i in range(len(code)))
    asm += [".globl rows", 'rows: .incbin "vectors"']
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        (path / "vectors").write_bytes(vectors)
        (path / "code.s").write_text("\n".join(asm) + "\n")
        (path / "test.c").write_text("""
typedef unsigned long U;
extern void (*const funcs[])(U*);
extern const U rows[];
int test(void){
 const U* p=rows;
 U state[256];
 for(unsigned i=0;i<N;i++){
  U n=*p++;
  for(int j=0;j<12;j++){
   for(U k=0;k<n;k++) state[k]=*p++;
   funcs[i](state);
   for(U k=0;k<n;k++) if(state[k]!=*p++)return 1;
  }
 }
 return 0;
}
""")

        def check(*args):
            subprocess.run(args, check=True, cwd=path, timeout=120)

        for f in ("code.s", "test.c"):
            flags = ["-O1", "-ffreestanding", "-DN=" + str(len(code))] if f == "test.c" else []
            check("clang", "--target=" + target + "-linux-gnu", *flags, "-c", f)
        check("ld.lld", "-static", "code.o", "test.o")
        check("qemu-" + target, "./a.out")


def bench(arch, root, files, mode_name=None, output=None):
    blocks, vectors = fixture(arch, files)
    abi = harness(arch)
    previous = None
    modes = {"control": "neutral", "size": "size", "cost": "priced", "hybrid": "hybrid"}
    for mode in ([modes[mode_name]] if mode_name else modes.values()):
        table = Path(root) / (mode + ".db")
        if mode == "hybrid":
            blocks, vectors = fixture(arch, files, True)
        rules = []
        for line in Path(table).read_text().splitlines():
            a, k, tie, raw, _ = line.split(maxsplit=4)
            assert a == arch
            if "," in k:
                rules.append("%d %d %s %s" % (*encode(k.split(",")), tie, raw))
        if mode == "hybrid":
            for line in (Path(root) / "live.db").read_text().splitlines():
                a, k, tie, raw, _ = line.split(maxsplit=4)
                if "," in k and k.split(",").count("r") == 1:
                    kind, n = encode(k.split(","))
                    rules.append("%d %d %s %s" % (kind + 30, n, tie, raw))
        data = "\n".join([*abi, str(len(rules)), *rules, str(len(blocks)), *blocks]) + "\n"
        path = Path(root)
        if not mode_name:
            (path / (mode + ".input")).write_text(data)
        code = subprocess.check_output([path / "gen"], input=data, text=True).splitlines()
        assert len(code) == len(blocks)
        print(arch, mode, len(code), "slices", len(code) * 12, "executions", flush=True)
        if previous is not None:
            print("changed", sum(a != b for a, b in zip(code, previous, strict=True)), flush=True)
        run(arch, code, vectors)
        print("passed", flush=True)
        if output:
            Path(output).write_text("\n".join(code) + "\n")
        if previous is None:
            previous = code


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch", choices=["a64", "x64", "rv64"])
    parser.add_argument("root")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--mode", dest="mode_name", choices=["control", "size", "cost", "hybrid"])
    parser.add_argument("--output")
    args = parser.parse_args()
    if args.output and not args.mode_name:
        parser.error("--output requires --mode")
    bench(**vars(args))
