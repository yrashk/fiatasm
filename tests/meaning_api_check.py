"""Compile the native examples and compare their source and execution with fiatm."""

import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys
import tempfile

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
                "-o",
                exe,
            ]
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
                "-o",
                exe,
            ]
        )
    return sp.check_output([exe])


def check(data, tmp):
    parts = re.split(rb"^=([^\n]+)\n", data, flags=re.M)
    assert len(parts) == 2 * len(cases) + 1 and parts[-1] == b""
    for index, (args, want) in enumerate(cases):
        path = tmp / f"case{index}.meaning"
        path.write_bytes(parts[2 * index])
        result = sp.check_output(["build/fiatm", "eval-meaning", path, *args]).decode().strip()
        assert result == want == parts[2 * index + 1].decode(), (index, result, want)
        for target in ("x64", "a64", "rv64im"):
            code = sp.check_output(["build/fiatm", "synth", "--target", target, path])
            assert bytes.fromhex(code.decode())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        ref = example(Path("ports/python/fiat-py"), tmp)
        check(ref, tmp)
        for port in map(Path, sys.argv[1:]):
            if port.parent.name != "python":
                assert example(port, tmp) == ref, port
            print(port, "builder source and results match fiatm")
