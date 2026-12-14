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
