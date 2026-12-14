"""Build from the frozen bundle and verify all direct outputs without LLVM."""

from pathlib import Path
import hashlib, csv, subprocess, sys, tempfile

src = Path(__file__).resolve().parent
root = Path(sys.argv[1]).resolve()
with (root / "compile.csv").open() as f:
    rows = list(csv.DictReader(f))
with tempfile.TemporaryDirectory() as td:
    exe = Path(td) / "selector"
    for a in ("x64", "rv64", "a64"):
        d = root / a
        subprocess.run(
            ["c++", "-std=c++20", "-O3", "-I", d, src / "fused.cpp", "-o", exe], check=True
        )
        data = (d / "input").read_bytes()
        for mode in ("fixed", "cached", "joint"):
            cmd = [exe] + ([] if mode == "joint" else [mode])
            result = subprocess.check_output(cmd, input=data)
            digest = hashlib.sha256(result).hexdigest()
            if {r["sha256"] for r in rows if r["arch"] == a and r["mode"] == mode} != {digest}:
                raise ValueError((a, mode))
            if mode == "joint":
                first = result.splitlines()[0]
                table = (d / "hybrid.table").read_bytes()
                if not data.startswith(table):
                    raise ValueError("table changed")
                text = data[len(table) :].splitlines()
                block = b"\n".join(text[1 : 2 + int(text[1])]) + b"\n"
                standalone = subprocess.check_output(
                    [exe, "--emit", d / "hybrid.table"], input=block
                )
                if standalone.hex() != first.decode():
                    raise ValueError("standalone mismatch")
        for policy in ("size", "cost", "hybrid"):
            cmd = [exe, "--emit", d / (policy + ".table")]
            demo = subprocess.check_output(cmd, input=b"2\n2 9 0 -1 2\n15 0 2 1 3\n")
            if demo != (d / (policy + ".demo")).read_bytes():
                raise ValueError("demo changed")
            for bad in (b"1\n0 0 0 1 0\n", b"1\n20 64 0 -1 1\n", b"1\n2 1 0 -1 256\n"):
                p = subprocess.run(cmd, input=bad, capture_output=True)
                if p.returncode != 1 or p.stdout:
                    raise ValueError("invalid input accepted")
        print(a, "matched all three paths and standalone output")
