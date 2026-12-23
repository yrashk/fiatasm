"""Compare emitted functions with an independent Python evaluator and Clang -O2 on Linux."""

import argparse, os, random, shutil, struct, subprocess, sys, tempfile, platform, time
from pathlib import Path
from statistics import median

sys.path.insert(0, "ports/python")
from fiat.function import evaluate

here = Path(__file__).resolve().parent
examples = dict(
    gcd=2,
    clamp=3,
    mix=2,
    sum=2,
    pressure=6,
    minimum=2,
    maximum=2,
    choose=4,
    pick=4,
    mac=3,
    msub=3,
    unfused=3,
    sum63=2,
    subtract=2,
    stride=3,
    toggle=3,
    fallback=2,
    scale=2,
    parallel=3,
    rolling=3,
)
parser = argparse.ArgumentParser()
parser.add_argument("--count", type=int, default=1000)
parser.add_argument("--repeat", type=int, default=100000)
modes = ["speed", "size", "balanced", "latency", "throughput"]
parser.add_argument("--rank", choices=modes, default="speed")
parser.add_argument("--partitions", action="store_true")
suite = parser.add_mutually_exclusive_group()
suite.add_argument("--heldout", action="store_true")
suite.add_argument("--coupled", action="store_true")
parser.add_argument("--native-x64", action="store_true")
opts = parser.parse_args()
rng = random.Random(150)


def rand():
    return rng.choice([0, 1, 2048, 2**63, 2**64 - 1, rng.getrandbits(64), rng.getrandbits(64)])


def generated(k):
    names = list("abcdef")
    lines = ["meaning f(" + ",".join(x + ":u64" for x in names) + ")->u64"]

    def val():
        return rng.choice(names) if rng.randrange(3) else str(rand())

    for i in range(1 + k % 26):
        op = rng.choice("+ - * & | ^ / % << >> == != < <= > >=".split())
        b = str(rng.choice([0, 1, 31, 32, 63, 64, 65, rand()])) if op in ("<<", ">>") else val()
        d = f"t{i}"
        lines.append(f"{d}={val()} {op} {b}")
        names.append(d)
        if k % 3 and i == k % 4:
            lines.extend([f"if {val()} < {val()}", f"{d}={d}+a", "else", f"{d}={d}^b", "end"])
        elif k % 3 and i == 6:
            lines.extend(["f=f&3", "while f", f"{d}={d}+c", "f=f-1", "end"])
    lines.extend([f"return {d}", "end"])
    return "\n".join(lines)


def batch(src, n, name):
    data = "".join(s.strip().replace("\n", "@") + "\n" for s in src)
    return subprocess.check_output(
        [td / "compile", str(idx), str(n), td / name, str(modes.index(opts.rank))],
        text=True,
        input=data,
    ).splitlines()


def run(*cmd):
    subprocess.run(cmd, check=True)


def write_driver():
    decl = ["#define N " + str(len(examples))]
    calls = []
    for i, (name, n) in enumerate(examples.items()):
        params = ",".join(["U"] * n)
        args = ",".join(f"p[{j}]" for j in range(n))
        decl.append(f"extern U ref_{name}({params}),gen_{name}({params});")
        # Both sides must execute the same dispatch. A ternary between direct
        # calls gave one side an extra taken branch in the timed loop.
        decl.append(f"static U (*const pair_{name}[2])({params})={{gen_{name},ref_{name}}};")
        calls.append(f"case {i}:return pair_{name}[side]({args});")
    decl.append(
        "static U call(int i,int side,const U*p){switch(i){"
        + "".join(calls)
        + "default:return 0;}}"
    )
    (td / "decl.h").write_text("\n".join(decl) + "\n")


def assembly(lengths, sizes):
    lines = [".text"]
    for name, seq in [("gen", sizes), ("test", lengths)]:
        offset = 0
        for i, n in enumerate(seq):
            label = "gen_" + list(examples)[i] if name == "gen" else f"t{i}"
            lines.extend(
                [
                    ".balign 32" if name == "gen" else ".balign 4",
                    ".global " + label,
                    label + ":",
                    f'.incbin "{td/name}",{offset},{n}',
                ]
            )
            offset += n
    lines.extend(
        [
            ".section .rodata",
            ".balign 8",
            ".global functions,count,vectors",
            "count:",
            f".quad {len(lengths)}",
            "functions:",
        ]
    )
    lines.extend(f".quad t{i}" for i in range(len(lengths)))
    lines.extend(["vectors:", f'.incbin "{td}/vectors"'])
    (td / "code.s").write_text("\n".join(lines) + "\n")


with tempfile.TemporaryDirectory() as tmp:
    td = Path(tmp)
    run(
        os.environ.get("CC", "cc"),
        "-O2",
        "-std=c99",
        "-Itools/fm",
        here / "compile.c",
        "tools/fm/function.c",
        "-o",
        td / "compile",
    )
    write_driver()
    corpus = [generated(i) for i in range(opts.count)]
    # Exercise forward displacements beyond RV branch range and a full frame on an early exit.
    params = "meaning edge(a:u64,b:u64,c:u64,d:u64,e:u64,f:u64)->u64\n"
    corpus.extend(
        [
            params
            + "if 0\n"
            + "a=0x123456789abcdef0+0x76543210abcdef01\n" * 240
            + "end\nreturn a\nend",
            params
            + "".join(f"v{i}=a+{i}\n" for i in range(26))
            + "if 1\nreturn v25\nend\nreturn b\nend",
            params + "while a\nreturn 17\nend\nreturn 19\nend",
            params + "a=b/a\nb=c%b\nc=a+b\nreturn c\nend",
        ]
    )
    # Exercise every table index and the first miss, with high destination
    # registers, destructive ties and nontrivial signed/unsigned bit patterns.
    for op in "+-*&|^":
        for k in range(65):
            corpus.append(params + f"c=0xfedcba9876543210\nc=c{op}{k}\nreturn c\nend")
        corpus.append(params + f"b=a{op}b\nreturn b\nend")
    for op in ("==", "!=", "<", "<=", ">", ">="):
        for x, y in [(0, 0), (0, 1), (1, 0), (1, 1 << 63), (2**64 - 1, 2)]:
            for padding in (0, 32):
                corpus.append(
                    params
                    + f"a={x}\nb={y}\nif a {op} b\n"
                    + "f=f+1\n" * padding
                    + "return 1\nend\nreturn 0\nend"
                )
    corpus.extend(
        [
            # A loop backedge invalidates the initial nonzero fact about b.
            params + "b=3\na=5\nif b\nwhile a%b\nb=0\na=0\nend\nend\nreturn b\nend",
            params + "b=0\nif b==0\nreturn a/b\nend\nreturn 1\nend",
            # The jump after the inner return has another predecessor.
            params + "if 1\nif 0\nreturn 1\nend\nelse\nreturn 2\nend\nreturn 3\nend",
        ]
    )
    # Alias the physical inputs, exercise high registers and every count.
    for op in ("==", "!=", "<", "<=", ">", ">="):
        for yes, no in [("f", "a"), ("e", "e"), ("d", "f")]:
            corpus.append(params + f"if f {op} e\nf={yes}\nelse\nf={no}\nend\nreturn f\nend")
    for expr in ["a+b", "b+a", "b-a", "a-a", "a+a", "a-b"]:
        corpus.append(params + f"a=b*a\nreturn {expr}\nend")
    for k in range(65):
        for suffix in ["return f", "return f + d", "return f ^ e"]:
            corpus.append(params + f"d=f<<{k}\ne=f>>{64-k}\nf=d|e\n{suffix}\nend")
    for k in range(64):
        for expr in [f"f=f*{k}", f"f=a*{k}", f"t=f*{k}\nf=t+f", f"t=f+a\nf=t*{k}"]:
            corpus.append(params + expr + "\nreturn f\nend")
    if opts.partitions:
        # Cover every opcode pair on disjoint and shared destinations,
        # read-after-write in both directions, and a live counter exit.
        for left in "+-*&|^":
            for right in "+-*&|^":
                for x, y, z, result in [
                    ("b", "d", "e", "a^d"),
                    ("b", "a", "e", "a"),
                    ("d", "d", "e", "a^d"),
                    ("b", "d", "a", "a^d"),
                    ("f", "d", "f", "a^d"),
                    ("b", "d", "e", "f"),
                ]:
                    corpus.append(
                        params
                        + f"f=f&63\nwhile f\na=a{left}{x}\n{y}={y}{right}{z}\nf=f-1\nend\nreturn {result}\nend"
                    )
        # Exercise both update orders and all signs with high register homes.
        for count in range(64):
            for left in "+-":
                for right in "+-":
                    x, y = f"e=e{left}d", f"d=d{right}c"
                    for first, second in [(x, y), (y, x)]:
                        corpus.append(
                            params
                            + f"f={count}\nf=f&63\nwhile f\n{first}\n{second}\nf=f-1\nend\nreturn e^d\nend"
                        )
    for k in range(64):
        for op, r in [("+", "f"), ("-", "f"), ("+", "d"), ("-", "d"), ("^", "d")]:
            # A prefix changes the shape, so set the argument in the vector below.
            corpus.append(params + f"f=f&63\nwhile f\ne=e{op}{r}\nf=f-1\nend\nreturn e\nend")
    counts_start = len(corpus) - 320
    with (td / "vectors").open("wb") as f:
        for ix, s in enumerate(corpus):
            args = [rand() for _ in range(6)]
            if ix >= counts_start:
                args[5] = (ix - counts_start) // 5
            f.write(struct.pack("<7Q", *args, evaluate(s, list(map(str, args)))))
    directory = Path("examples/meaning")
    reference = here / "reference.c"
    if opts.heldout or opts.coupled:
        if opts.coupled:
            from coupled import corpus as heldout
        else:
            from heldout import corpus as heldout

        directory = td
        reference = td / "held.c"
        examples = {}
        with reference.open("w") as out:
            print("typedef unsigned long U;", file=out)
            for name, src, c in heldout():
                examples[name] = 5
                (td / (name + ".meaning")).write_text(src)
                print(c, file=out)
        write_driver()
    sources = [(directory / (name + ".meaning")).read_text() for name in examples]
    for idx, (arch, triple) in enumerate(
        [("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")]
    ):
        if opts.native_x64 and idx:
            break
        lengths = list(map(int, batch(corpus, 0, "test")))
        rows = [row.split() for row in batch(sources, opts.repeat, "gen")]
        sizes = [int(row[0]) for row in rows]
        # R11 baseline. Each target must retain a net size improvement.
        if not (opts.heldout or opts.coupled) and sum(sizes[:5]) >= (334, 208, 216)[idx]:
            raise SystemExit(f"{arch} no aggregate improvement on R11: {sizes}")
        for name in examples:
            out = subprocess.check_output(
                [
                    "build/fiatm",
                    "synth",
                    "--target",
                    arch,
                    directory / (name + ".meaning"),
                    "--rank",
                    opts.rank,
                ]
            )
            off = sum(sizes[: list(examples).index(name)])
            assert (
                bytes.fromhex(out.decode())
                == (td / "gen").read_bytes()[off : off + sizes[list(examples).index(name)]]
            )
        assembly(lengths, sizes)
        cc = [
            "clang",
            "--target=" + triple + "-linux-gnu",
            "-O2",
            "-ffreestanding",
            "-fno-stack-protector",
            "-fno-pic",
            "-c",
        ]
        if idx == 2:
            cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
        run(*cc, "-I", td, here / "run.c", "-o", td / "run.o")
        start = time.perf_counter()
        run(*cc, reference, "-o", td / "ref.o")
        elapsed = (time.perf_counter() - start) * 1000
        run(*cc, "-Qunused-arguments", td / "code.s", "-o", td / "code.o")
        run(
            "ld.lld",
            "-static",
            "--no-relax",
            td / "code.o",
            td / "ref.o",
            td / "run.o",
            "-o",
            td / "run",
        )
        syms = subprocess.check_output(["llvm-nm", "-S", td / "ref.o"], text=True)
        llvm = {t[3]: int(t[1], 16) for line in syms.splitlines() if len(t := line.split()) == 4}
        runner = []
        if triple != platform.machine():
            runner = [shutil.which("qemu-" + triple) or "qemu-" + triple + "-static"]
        r = subprocess.run([*runner, td / "run"], capture_output=True, text=True, timeout=120)
        values = list(map(int, r.stdout.split()))
        if r.returncode or len(values) != 14 * len(examples):
            if len(values) == 3 and values[0] < len(corpus):
                print(corpus[values[0]])
            raise SystemExit(f"{arch} failed {r.returncode} {r.stdout} {r.stderr}")
        print(
            arch,
            len(corpus),
            "generated and boundary cases and",
            1024 * len(examples),
            "Clang comparisons passed. clang process ms",
            round(elapsed, 2),
        )
        print("name emit_ns parse_emit_ns bytes clang_bytes ns/call clang_ns/call")
        if not opts.repeat:
            continue
        for j, name in enumerate(examples):
            samples = values[j * 14 : j * 14 + 14]
            print(
                name,
                *rows[j][1:],
                sizes[j],
                llvm["ref_" + name],
                *[round(median(samples[k::2]) / 65536, 2) for k in range(2)],
                flush=True,
            )
