"""One language contract for fiatm, each enabled host port, and all three selectors."""

from pathlib import Path
import subprocess
import sys
import tempfile

mask = (1 << 64) - 1
examples = Path("examples/meaning")
cases = []


def add(source, args=(), result=None, valid=None):
    cases.append(
        (source, list(map(str, args)), result, result is not None if valid is None else valid)
    )


for name, args, result in [
    ("gcd", (48, 18), 6),
    ("gcd", (0, 0), 0),
    ("gcd", (mask, 0), mask),
    ("sum", (mask, 3), 5),
    ("clamp", (4, 5, 1), 5),
    ("minimum", (mask, 0), 0),
    ("maximum", (mask, 0), mask),
    ("choose", (mask, mask, 9, 0), 9),
    ("pick", (0, mask, 9, 0), 9),
    ("mac", (mask, 2, 2), 0),
    ("msub", (mask, 2, 2), 4),
    ("unfused", (mask, 2, 2), mask - 3),
    ("sum63", (mask, mask), 2015),
    ("subtract", (0, mask), (-2016) & mask),
    ("stride", (0, mask, mask), (-63) & mask),
    ("toggle", (1, 62, mask), 1),
    ("fallback", (3, 4), 72),
    ("scale", (mask, 6), 1),
    ("parallel", (1, 2, 3), 17),
    ("rolling", (1, 2, 1), 73),
    ("clamp", (4, 5, 9), 5),
    ("clamp", (7, 5, 9), 7),
    ("clamp", (11, 5, 9), 9),
    ("mix", (0, 1), 0x9E3779B97F4A7C15),
]:
    add((examples / (name + ".meaning")).read_text(), args, result)


def program(body, params="x:u64"):
    return f"meaning f({params})->u64\n{body}\nend\n"


for op, v in zip(
    "+ - * & | ^ / % == != < <= > >=".split(),
    [1, mask - 2, mask - 1, 2, mask, mask - 2, mask // 2, 1, 0, 1, 0, 0, 1, 1],
):
    add(program(f"return x {op} 2"), [mask], v)
for expr, v in [
    ("x/0", mask),
    ("x%0", 3),
    ("x<<63", 1 << 63),
    ("x>>0", 3),
    ("x>>64", 0),
    ("x<<0xffffffffffffffff", 0),
    ("0xFF", 255),
    ("0009", 9),
]:
    add(program("return " + expr), [3], v)
add(program("return 42", ""), [], 42)
add(program("if x\n y=7\n x=y\nelse\n z=8\n x=z\nend\nreturn x"), [0], 8)
add(program("while x\n if x==2\n return x\n end\n x=x-1\nend\nreturn 0"), [4], 2)
add(program("x=x+1; comment\r\nreturn x"), [7], 8)
add(program("return f", "a:u64,b:u64,c:u64,d:u64,e:u64,f:u64"), range(6), 5)
add(program("while 1\nend\nreturn 0"), [0], None, True)
add(program("return x"), [], None, True)
add(program("return x"), [1 << 64], None, True)
for body in [
    "return y",
    "if x\ny=1\nend\nreturn y",
    "while 0\ny=2\nend\nreturn y",
    "return x\nx=0",
    "if x\nreturn 1\nend",
    "if x\nelse\nelse\nend\nreturn x",
    "while x\nelse\nend\nreturn x",
    "x=y+1\nreturn x",
    "return x<<x",
    "return x ** 1",
    "return 18446744073709551616",
    "return 0x",
    "return -1",
    "return x + 1 + 2",
    "if x\nreturn 0",
    "else\nreturn 0",
    "return x\nend",
    "x=2",
    "return x\0",
    ";π\nreturn x",
    "return 0" + "0" * 63,
    "if 1\n" * 33 + "end\n" * 33 + "return x",
    "x=1\n" * 256 + "return x",
    "".join(f"v{i}=x\n" for i in range(32)) + "return x",
]:
    add(program(body), [1])
for p in ["a:u64,", "a:u64,a:u64", "if:u64", "a:i64", "x:u64,b:u64,c:u64,d:u64,e:u64,f:u64,g:u64"]:
    add(program("return 0", p), [1])


# Cross-check several nontrivial paths and reuse the same lexical slot in each arm.
for x in (0, 1, mask, 1 << 63, 0x123456789ABCDEF0):
    for y in (0, 13):
        value = (x * y if x < y else x ^ y) & mask
        expected = (value + sum(range((y & 7) + 1))) & mask
        add(
            program(
                """if x < y
  v=x*y
  x=v
else
  w=x^y
  x=w
end
y=y&7
while y
  x=x+y
  y=y-1
end
return x""",
                "x:u64,y:u64",
            ),
            [x, y],
            expected,
        )
add(program("return a + 1", "a:u64"), ["0xffffffffffffffff"], 0)
add(program("return x copy 0"), [1])
add(program("return x\nincomplete"), [0])
add(program("return 0", "") + ";" + "a" * 1024)
add(program("return x", "x:u64") + ";" + ("a" * 1000 + "\n;") * 66, [3])


# Upstream XXH64 seed 17 on bytes 0..n-1. Include both sides of the stripe boundary.
for length, digest in [
    (0, 3633977153420339851),
    (1, 4026714380544137180),
    (31, 1095319446240600706),
    (32, 4516711770057914323),
    (33, 14042589509119484115),
    (253, 18317682187233946275),
]:
    add(
        (examples / "xxh64.meaning").read_text(),
        ["0x" + bytes(range(length)).hex(), length, 17],
        digest,
    )
add((examples / "xor_words.meaning").read_text(), ["0x" + "aa" * 19, 19, mask], 0)


def buffer(body):
    return program(body + "\nreturn 0", "p:bytes,n:u64")


for bits in (8, 32, 64):
    for off in (0, 8, 16, 24):
        width = bits // 8
        args = ["0x" + bytes(range(32)).hex(), 32]
        add(
            buffer(f"if n >= 32\nx=load{bits} p {off}\nreturn x\nend"),
            args,
            int.from_bytes(bytes(range(off, off + width)), "little"),
        )
        add(
            buffer(f"if n >= 32\nstore{bits} p {off} {mask}\nx=load{bits} p {off}\nreturn x\nend"),
            args,
            (1 << bits) - 1,
        )
add(
    buffer("if n>=8\nstore64 p 0 0x1020304050607080\nadvance p 1\nx=load32 p 0\nreturn x\nend"),
    ["0x" + "00" * 8, 8],
    0x40506070,
)
for body in [
    "x=load8 p 0",
    "if n>=7\nx=load64 p 0\nend",
    "if n>=1\nadvance p 0\nend",
    "if n>=8\nadvance p 1\nx=load64 p 0\nend",
    "if n>=8\nelse\nx=load8 p 0\nend",
    "if n>=8\nend\nstore8 p 0 1",
    "if n>=8\nx=load8 p 1\nend",
    "if n>=8\nx=load8 p n\nend",
    "if n>=8\nstore8 p 0 p\nend",
    "if n>=8\np=load64 p 0\nend",
    "if n>=8\nn=load8 p 0\nend",
    "if n>=8\nadvance p n\nend",
    "p=n",
    "n=n-1",
    "x=p",
    "if p\nend",
    "if n>=8\nif n\nend\nadvance p 8\nend",
]:
    add(buffer(body), ["0x" + "00" * 8, 8])
for bad in ["0x0", "0xGG", "0x", "0xff00", "42"]:
    add(buffer("if n>=1\nadvance p 1\nend"), [bad, 1], valid=True)
for params in ["p:bytes", "n:u64,p:bytes", "p:bytes,n:bytes"]:
    add(program("return 0", params), ["0x", 0])


def mapped(body, params="d:bytes,s:bytes,n:u64"):
    return f"meaning m({params})->bytes\n{body}\nend\n"


inputs = ["0x12FF00", "0xAB017f", 3]
add(mapped("map d=disjoint", "d:bytes,disjoint:bytes,n:u64"), inputs, "0xab017f")
for expr, expected in [
    ("s", "0xab017f"),
    ("d^s", "0xb9fe7f"),
    ("d&s", "0x020100"),
    ("d|s", "0xbbff7f"),
]:
    for suffix in ("", " disjoint"):
        add(mapped("map d=" + expr + suffix), inputs, expected)
add(mapped("map d=s"), ["0x", "0x", 0], "0x")
for bad in [
    "map s=d",
    "map d=d",
    "map d=d+s",
    "map d=s^d",
    "map d=d^d",
    "map d=s\nmap d=s",
    "map d=s\nreturn d",
    "map d=s foo",
    "disjoint",
    "map d=s disjoint disjoint",
]:
    add(mapped(bad), inputs)
for params in [
    "d:bytes,s:u64,n:u64",
    "d:bytes,s:bytes",
    "d:u64,s:bytes,n:u64",
    "d:bytes,s:bytes,n:bytes",
    "d:bytes,d:bytes,n:u64",
]:
    add(mapped("map d=s", params), inputs)
for args in [
    ["0x1", "0xff", 1],
    ["0x11", "0xGG", 1],
    ["0x00", "0x", 1],
    ["0xff", "0x11", 2],
    ["0x", "0x", 32769],
]:
    add(mapped("map d=s"), args, valid=True)


# Closed modules. Cross-check argument shuffles, snapshot semantics, nesting and shared fuel.
calls = Path("benchmarks/meaning/calls")
add((calls / "lcm.meaning").read_text(), (35, 4), 420)
add((calls / "murmur.meaning").read_text(), (0, 0), 0)
add((calls / "splitmix.meaning").read_text(), (0, 0), 0xE220A8397B1DCDAF)
add((calls / "abi.meaning").read_text(), (1, 2, 3, 4, 5, 6), 15277541)
add((calls / "xxh8.meaning").read_text(), (0, 0), 3803688792395291579)
module = "module\nmeaning one() -> u64\nreturn 1\nend\n---\n"
main = "meaning run() -> u64\nx = call one()\nreturn x\nend\n"
add(module + main, (), 1)
for bad in ("run()", "unknown()", "one(x)", "one(1)", "one(,)", "one(", "one() + 1"):
    add(module + main.replace("one()", bad))
add(module + main.replace("run", "one"))
add(module + main.replace("return x", "".join(f"v{k} = x\n" for k in range(12)) + "return x"))
add(module + (examples / "gcd.meaning").read_text().replace("a: u64", "a: bytes"))
add(module + main.replace("return x", "while x != 0\nx = call one()\nend\nreturn x"), valid=True)


# A helper may overwrite aliased parameters. Its caller keeps both originals.
snapshot = """module
meaning combine(a:u64,b:u64) -> u64
a = a + 1
b = a ^ b
return b
end
---
meaning run(x:u64) -> u64
t = call combine(x,x)
return t + x
end
"""
add(snapshot, (7,), 22)
add(snapshot.replace("return b", "return 7"), (7,), 14)
add(snapshot.replace("a = a + 1", "a = a / 0"), (7,), mask)
add((calls / "fnv4.meaning").read_text(), (0, 0), 0)
add((calls / "cantor.meaning").read_text(), (4, 5), 50)
add((calls / "collatz.meaning").read_text(), (7, 4), 17)


add((calls / "crcsteps.meaning").read_text(), (1, 1), 40961)
add((calls / "xtime.meaning").read_text(), (128, 1), 27)
add((calls / "tent.meaning").read_text(), (129, 1), 252)
add((calls / "collatz.meaning").read_text(), (mask, 0), mask)
add((calls / "collatz.meaning").read_text(), (mask, 1), mask - 1)


for name, x, n, result in [
    ("scramble", 8, 1, 37),
    ("bounce", 1025, 1, 128),
    ("zig", 36, 1, 127),
    ("crcsteps", 1, 2, 61441),
    ("crcsteps", 0, 31, 0),
    ("bounce", 1024, 0, 1024),
    ("tent", 128, 2, 2),
]:
    add((calls / (name + ".meaning")).read_text(), (x, n), result)


for name, x, n, want in [
    ("drift", 3000, 1, 611),
    ("stridepick", 7, 1, (-298) & mask),
    ("foldbits", 65536, 1, 65536 ^ 1365 ^ 255),
]:
    add((calls / (name + ".meaning")).read_text(), (x, n), want)

stable = (
    (calls / "zig.meaning")
    .read_text()
    .replace("x < 37", "x == 37")
    .replace("return x >> 1", "return x")
)
for n in range(8):
    add(stable, (37, n), 128 if n else 37)


def chain(n):
    return module + "---\n".join(
        f"meaning f{i}() -> u64\nx = call {('one' if i==0 else 'f'+str(i-1))}()\nreturn x\nend\n"
        for i in range(n)
    )


add(chain(15), (), 1)
add(chain(16))


def run(cmd):
    return subprocess.run(cmd, capture_output=True, timeout=180)


with tempfile.TemporaryDirectory() as td:
    source = Path(td) / "test.meaning"
    for host in ["build/fiatm", *sys.argv[1:]]:
        for j, (src, args, result, valid) in enumerate(cases):
            source.write_bytes(src.encode())
            r = run(
                [host, "eval-meaning" if host == "build/fiatm" else "--eval-meaning", source, *args]
            )
            expected = (1, b"") if result is None else (0, f"{result}\n".encode())
            if (r.returncode, r.stdout) != expected:
                raise SystemExit(f"{host} case {j} {src!r} {args} expected {expected}, got {r}")
            if host != "build/fiatm":
                continue
            for target in ("a64", "rv64im", "x64"):
                cmd = [host, "synth", "--target", target, source]
                r = run(cmd)
                if r.returncode != int(not valid) or bool(r.stdout) != valid:
                    raise SystemExit(str(r))
                if valid:
                    out = Path(td) / "out"
                    out.write_bytes(b"")
                    r2 = run([*cmd, "--trace", "-o", out])
                    if (
                        r2.returncode
                        or not r2.stderr
                        or r.stdout.strip() != out.read_bytes().hex().encode()
                    ):
                        raise SystemExit(f"non-deterministic emission {cmd}")
        print(f"{host}: {len(cases)} function cases passed", flush=True)

    # Check expansion, dead definitions, bounded fallback and size selection.
    for target in ("x64", "a64", "rv64im"):

        def module_code(text, mode="speed"):
            source.write_text(text)
            result = run(
                ["build/fiatm", "synth", "--target", target, source, "--rank", mode, "--trace"]
            )
            if result.returncode:
                raise SystemExit(result)
            return bytes.fromhex(result.stdout.decode()), result.stderr

        raw, trace = module_code(snapshot)
        assert b"inline 1 calls" in trace and b"frame 0" in trace
        dead = "meaning unused() -> u64\nreturn 123\nend\n---\n"
        assert module_code(snapshot.replace("module\n", "module\n" + dead))[0] == raw
        branch = (calls / "collatz.meaning").read_text()
        raw, trace = module_code(branch)
        assert b"inline diamond select latch" in trace and b" call\n" not in trace
        for change in (
            branch.replace("n * 3", "n / 3"),
            branch.replace("step(n)", "step(count)"),
            branch.replace("count - 1", "count - 2"),
            branch.replace("odd = n & 1", "odd = n & 1\n    if n\n        return 1\n    end"),
        ):
            assert b" call\n" in module_code(change)[1]
        for name in ("tent", "xtime", "crcsteps"):
            assert (
                b"inline diamond select latch"
                in module_code((calls / (name + ".meaning")).read_text())[1]
            )
        assert b"stable after first step" in module_code(stable)[1]
        assert b"stable after first step" not in module_code(stable.replace("==", "!="))[1]
        if target == "x64":
            short = (calls / "zig.meaning").read_text()
            for bound in (1, 5, 7, 8, 15):
                bounded = short.replace("n & 7", f"n & {bound}")
                trace = module_code(bounded)[1]
                assert (b"bounded copies" in trace) == (bound <= 7)
                assert b"bounded copies" not in module_code(bounded, "size")[1]
            for name, width in [("drift", 1), ("stridepick", 2), ("foldbits", 2)]:
                assert (
                    f"nodes {width}".encode()
                    in module_code((calls / (name + ".meaning")).read_text())[1]
                )
            for k in [127, 128, 129, 2**31 - 1, 2**31, 2**31 + 1, mask]:
                source_text = stable.replace("x + 91", f"x - {k}")
                assert (b"induced row" in module_code(source_text)[1]) == (k <= 2**31 or k == mask)
        for name, kind, lanes in [
            ("crcsteps", 1, 2),
            ("xtime", 1, 1),
            ("tent", 4, 1),
            ("scramble", 1, 1),
            ("bounce", 2, 2),
            ("zig", 0, 1),
        ]:
            text = (calls / (name + ".meaning")).read_text()
            assert f"factor {kind} lanes {lanes}".encode() in module_code(text)[1]
            assert b"lanes 2" not in module_code(text, "size")[1]
        crc = (calls / "crcsteps.meaning").read_text()
        assert b"factor 0" in module_code(crc.replace("return x >> 1", "return x >> 2"))[1]
        assert b"lanes 1" in module_code(crc.replace("n & 31", "n & 29"))[1]
        assert module_code(branch.replace("module\n", "module\n" + dead))[0] == raw
        assert b"inline " not in module_code(snapshot.replace("a = a + 1\n", "a = a + 1\n" * 70))[1]
        assert b"inline 2 calls" in module_code((calls / "cantor.meaning").read_text())[1]
        for name in ("splitmix", "murmur", "xxh8", "fnv4"):
            text = (calls / (name + ".meaning")).read_text()
            assert len(module_code(text, "size")[0]) <= len(module_code(text)[0])

    # Check that the optimized paths fire, and that the nearby misses stay
    # on the ordinary emitter. Differential execution is in functioncheck.
    for target in ("x64", "a64", "rv64im"):
        for name, marker, enabled in [
            ("clamp", "conditional selection", target != "rv64im"),
            ("pick", "conditional selection", target != "rv64im"),
            ("mac", "fused arithmetic", target == "a64"),
            ("msub", "fused arithmetic", target == "a64"),
            ("unfused", "fused arithmetic", False),
            ("pressure", "frame 0 bytes", True),
            ("sum", "reduction op", True),
            ("sum63", "reduction op", True),
            ("subtract", "reduction op", True),
            ("stride", "reduction op", True),
            ("toggle", "reduction op", True),
            ("rolling", "reduction op", False),
            ("fallback", "reduction op", False),
        ]:
            path = examples / (name + ".meaning")
            r = run(["build/fiatm", "synth", "--target", target, path, "--trace"])
            if r.returncode or (marker in r.stderr.decode()) != enabled:
                raise SystemExit(f"{target} {name} expected {marker}={enabled}: {r}")
            if name == "clamp" and target == "x64" and len(bytes.fromhex(r.stdout.decode())) > 18:
                raise SystemExit("x64 nested select grew")
        loop = (examples / "stride.meaning").read_text()
        for old, new in [
            ("63", "127"),
            ("x + y", "x + x"),
            ("n - 1", "n - 2"),
            ("return x", "return n"),
            ("while n", "while y"),
            ("x = x + y", "n = n + y"),
        ]:
            source.write_text(loop.replace(old, new))
            r = run(["build/fiatm", "synth", "--target", target, source, "--trace"])
            if r.returncode or b"reduction op" in r.stderr:
                raise SystemExit(f"unsafe reduction {target} {new}: {r}")
        for first, second, result, enabled in [
            ("x=x+y", "z=z-n", "x^z", True),
            ("x=x+y", "x=x-n", "x", True),
            ("x=x+y", "x=x^n", "x", False),
            ("x=x^y", "x=x+z", "x", False),
            ("x=x+z", "z=z+y", "x", False),
            ("x=x+y", "z=z+x", "z", False),
            ("x=x+y", "z=z-n", "x+n", False),
        ]:
            source.write_text(
                program(
                    f"n=n&31\nwhile n\n{first}\n{second}\nn=n-1\nend\nreturn {result}",
                    "x:u64,n:u64,y:u64,z:u64",
                )
            )
            for mode in ("size", "speed"):
                r = run(
                    ["build/fiatm", "synth", "--target", target, source, "--rank", mode, "--trace"]
                )
                if r.returncode or (b"partition " in r.stderr) != (enabled and mode == "speed"):
                    raise SystemExit(f"partition {target} {mode} {first} {second} {result}: {r}")
        for first, second, result, marker in [
            ("x=x+y", "y=y+z", "x", b"coupled old producer live 0"),
            ("y=y-z", "x=x+y", "x^y", b"coupled new producer live 1"),
            ("x=x-y", "y=y+z", "y", b"coupled old producer live 1"),
            ("x=x+y", "y=y+x", "x", None),
            ("x=x+y", "y=y+n", "x", None),
            ("x=x+y", "y=y+y", "x", None),
            ("x=x^y", "y=y+z", "x", None),
            ("x=x+y", "y=y+z", "n+x", None),
        ]:
            source.write_text(
                program(
                    f"n=n&31\nwhile n\n{first}\n{second}\nn=n-1\nend\nreturn {result}",
                    "x:u64,n:u64,y:u64,z:u64",
                )
            )
            for mode in ("size", "speed"):
                r = run(
                    ["build/fiatm", "synth", "--target", target, source, "--rank", mode, "--trace"]
                )
                expected = marker if mode == "speed" else None
                if r.returncode or (
                    expected not in r.stderr if expected else b"coupled " in r.stderr
                ):
                    raise SystemExit(f"coupled {target} {mode} {first} {second} {result}: {r}")
    for result, enabled in [("d", True), ("a", False), ("b", False)]:
        source.write_text(program(f"a=x<<7\nb=x>>57\nd=a|b\nreturn {result}"))
        r = run(["build/fiatm", "synth", "--target", "x64", source, "--trace"])
        if r.returncode or (b"fused paired shifts" in r.stderr) != enabled:
            raise SystemExit(f"paired shifts with live {result}: {r}")

    def ranked(name, mode, arch="x64"):
        path = examples / (name + ".meaning")
        r = run(["build/fiatm", "synth", "--target", arch, path, "--trace", "--rank", mode])
        if r.returncode:
            raise SystemExit(r)
        return bytes.fromhex(r.stdout.decode()), r.stderr

    for arch in ("x64", "a64", "rv64im"):
        assert b"reduction op" not in ranked("stride", "size", arch)[1]
        assert b"use chain" in ranked("scale", "speed", arch)[1]
        assert ranked("scale", "latency", arch) == ranked("scale", "cost", arch)
    assert b"skip chain" in ranked("parallel", "speed")[1]
    assert b"folded immediate 5" in ranked("parallel", "speed")[1]
    assert b"use lea" in ranked("scale", "size")[1]
    assert len(ranked("rolling", "size")[0]) < len(ranked("rolling", "speed")[0])
    assert len(ranked("xor_words", "size")[0]) < len(ranked("xor_words", "speed")[0])
    assert (
        run(["build/fiatm", "synth", "--target", "x64", source, "--rank", "invalid"]).returncode
        == 2
    )

    # Both arms arrive together. Shortening only one cannot shorten their join.
    source.write_text(program("a=x*5\nb=y*5\nreturn a+b", "x:u64,y:u64"))
    cmd = ["build/fiatm", "synth", "--target", "x64", source, "--trace", "--rank"]
    equal = run([*cmd, "speed"])
    assert not equal.returncode and b"critical mask 00000000" in equal.stderr
    assert equal.stderr.count(b"use chain") == 0
    for mode in ("size", "latency", "throughput"):
        direct = run([*cmd, mode])
        assert not direct.returncode and b"critical mask" not in direct.stderr
    # A fixed-width mask must handle the final bit, then fall back safely.
    source.write_text(program("x=x*5\n" * 33 + "return x"))
    many = run([*cmd, "speed"])
    assert not many.returncode and b"critical mask ffffffff" in many.stderr
    assert b"budget exhausted at record 32" in many.stderr
    assert many.stderr.count(b"use chain") == 32
