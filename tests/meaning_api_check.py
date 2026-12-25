"""Compile the native examples and compare their source and execution with fiatm."""

import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys
import tempfile

direct = bool(os.getenv("FP_COMPILE"))
examples = Path("tests/meaning_api")
cases = [
    (["18446744073709551615", "3"], "8"),
    ([], "18446744073709551615"),
    (["0x0102", "2"], "0"),
    (["0xff0f", "0x0f01", "2"], "0xf00e"),
]


def example(port, tmp):
    lang = port.parent.name
    exe = tmp / lang
    if lang == "python":
        return sp.check_output(
            [sys.executable, examples / "example.py"],
            env={**os.environ, "PYTHONPATH": "ports/python"},
        )
    if lang == "ts":
        return sp.check_output(["node", "--experimental-strip-types", examples / "example.ts"])
    if lang == "rust":
        # The wrapper rebuilds the crate if any of its sources changed.
        sp.check_output([port, "--eval-meaning", "examples/meaning/gcd.meaning", "8", "2"])
        lib = port.parent / "target/release/libfiat.rlib"
        sp.check_call(
            [
                "rustc",
                "--edition=2021",
                "--extern",
                f"fiat={lib}",
                examples / "example.rs",
                *(["--cfg", "fp_compile", "-Lbuild", "-Clink-arg=-lmeaning"] if direct else []),
                "-o",
                exe,
            ]
        )
    elif lang == "lean":
        import shutil

        elan_bin = str(Path.home() / ".elan" / "bin")
        search_path = elan_bin + os.pathsep + os.environ.get("PATH", "")
        lean = shutil.which("lean", path=search_path)
        leanc = shutil.which("leanc", path=search_path)
        if not lean or not leanc:
            raise SystemExit("lean/leanc not found in PATH or ~/.elan/bin")
        build_dir = tmp / "lean-build"
        (build_dir / "Fiat").mkdir(parents=True, exist_ok=True)
        lean_env = {**os.environ, "PATH": search_path, "LEAN_PATH": str(build_dir)}
        lean_root = port.parent
        sp.check_call(
            [
                lean,
                "-R",
                str(lean_root),
                "-o",
                build_dir / "Fiat" / "Function.olean",
                "-c",
                build_dir / "Fiat" / "Function.c",
                lean_root / "Fiat" / "Function.lean",
            ],
            env=lean_env,
        )
        sp.check_call(
            [
                lean,
                "-R",
                str(lean_root),
                "-o",
                build_dir / "Fiat" / "Meaning.olean",
                "-c",
                build_dir / "Fiat" / "Meaning.c",
                lean_root / "Fiat" / "Meaning.lean",
            ],
            env=lean_env,
        )
        sp.check_call(
            [
                lean,
                "-R",
                str(examples),
                "-o",
                build_dir / "example.olean",
                "-c",
                build_dir / "example.c",
                examples / "example.lean",
            ],
            env=lean_env,
        )
        sp.check_call(
            [
                leanc,
                "-O2",
                build_dir / "Fiat" / "Function.c",
                build_dir / "Fiat" / "Meaning.c",
                build_dir / "example.c",
                lean_root / "c" / "compile_shim.c",
                "-o",
                exe,
            ],
            env=lean_env,
        )
    else:
        cc = shlex.split(
            os.environ.get("CXX", "c++") if lang == "cpp" else os.environ.get("CC", "cc")
        )
        standard = "c++20" if lang == "cpp" else "c99"
        sp.check_call(
            [
                *cc,
                "-std=" + standard,
                "-I" + str(port.parent / "include"),
                examples / ("example." + lang),
                *(["-DFP_COMPILE", "-Lbuild", "-lmeaning"] if direct else []),
                "-o",
                exe,
            ]
        )
    env = os.environ.copy()
    if direct:
        env["LD_LIBRARY_PATH"] = "build:" + env.get("LD_LIBRARY_PATH", "")
    return sp.check_output([exe], env=env)


def check(data, tmp):
    parts = re.split(rb"^=([^\n]+)\n", data, flags=re.M)
    assert len(parts) == 2 * len(cases) + 1 and parts[-1] == b""
    for index, (args, want) in enumerate(cases):
        path = tmp / f"case{index}.meaning"
        text = parts[2 * index]
        if direct:
            *codes, text = text.split(b"\n", 3)
        path.write_bytes(text)
        result = sp.check_output(["build/fiatm", "eval-meaning", path, *args]).decode().strip()
        assert result == want == parts[2 * index + 1].decode(), (index, result, want)
        for j, target in enumerate(("x64", "a64", "rv64im")):
            code = sp.check_output(["build/fiatm", "synth", "--target", target, path])
            raw = bytes.fromhex(code.decode())
            assert raw
            if direct:
                assert bytes.fromhex(codes[j].decode()) == raw, (index, target)
                (tmp / f"{target}-{index}").write_bytes(bytes.fromhex(codes[j].decode()))


def xxh8():
    # Compose an eight-byte XXH64 hash directly, including two helper calls.
    sys.path.insert(0, "ports/python")
    from fiat.meaning import Block, Compiler, Expr, Function, Program

    p1, p2 = 11400714785074694791, 14029467366897019727
    lane = Block().assign("x", Expr("x", "*", p2))
    lane.assign("a", Expr("x", "<<", 31)).assign("b", Expr("x", ">>", 33))
    lane.assign("x", Expr("a", "|", "b")).ret(Expr("x", "*", p1))
    avalanche = Block()
    for shift, multiplier in [(33, p2), (29, 1609587929392839161)]:
        avalanche.assign("t", Expr("h", ">>", shift)).assign("h", Expr("h", "^", "t"))
        avalanche.assign("h", Expr("h", "*", multiplier))
    avalanche.assign("t", Expr("h", ">>", 32)).ret(Expr("h", "^", "t"))
    body = Block().assign("h", Expr("seed", "+", 2870177450012600261))
    body.assign("h", Expr("h", "+", 8)).call("x", "lane", "word").assign("h", Expr("h", "^", "x"))
    body.assign("a", Expr("h", "<<", 27)).assign("b", Expr("h", ">>", 37))
    body.assign("h", Expr("a", "|", "b")).assign("h", Expr("h", "*", p1))
    body.assign("h", Expr("h", "+", 9650029242287828579)).call("h", "avalanche", "h").ret("h")
    program = Program().add(Function("lane", ["x"], lane))
    program.add(Function("avalanche", ["h"], avalanche)).add(
        Function("xxh8", ["word", "seed"], body)
    )
    return program, Compiler("build/libmeaning.so")


def execute(tmp):
    import platform
    import shutil

    program, compiler = xxh8()
    for arch, cpu in [("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")]:
        code = program.compile(arch, compiler)
        oracle = sp.check_output(
            ["build/fiatm", "synth", "--target", arch, "benchmarks/meaning/calls/xxh8.meaning"]
        )
        assert code == bytes.fromhex(oracle.decode())
        (tmp / f"{arch}-4").write_bytes(code)
        asm = [".text"]
        for i, name in enumerate(["loop", "limit", "consume", "apply", "hash8"]):
            asm += [".balign 32", f".global {name}", f"{name}:", f'.incbin "{tmp}/{arch}-{i}"']
        (tmp / "gen.s").write_text("\n".join(asm) + "\n")
        cc = ["clang", f"--target={cpu}-linux-gnu", "-c"]
        if arch == "rv64im":
            cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
        sp.check_call([*cc, tmp / "gen.s", "-o", tmp / "gen.o"])
        sp.check_call(
            [
                *cc,
                "-ffreestanding",
                "-fno-pic",
                "-O2",
                "-fno-stack-protector",
                examples / "run.c",
                "-o",
                tmp / "run.o",
            ]
        )
        sp.check_call(
            ["ld.lld", "-static", "--no-relax", tmp / "gen.o", tmp / "run.o", "-o", tmp / "run"]
        )
        runner = (
            []
            if cpu == platform.machine()
            else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
        )
        sp.check_call([*runner, tmp / "run"])
        print(arch, "direct emission and execution passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        ref = example(Path("ports/python/fiat-py"), tmp)
        check(ref, tmp)
        for port in map(Path, sys.argv[1:]):
            if port.parent.name != "python":
                assert example(port, tmp) == ref, port
            print(port, "builder source and results match fiatm")
        if direct:
            execute(tmp)
