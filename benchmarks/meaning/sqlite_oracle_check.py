"""Small deterministic checks for the dispatch filter and retrospective minima."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

import sqlite_oracle as oracle


def check_filter(root):
    exe = root/"dispatch"
    sp.check_call(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                   "benchmarks/meaning/sqlite_dispatch.cpp", "-o", exe])
    for width in (4, 8):
        # Fiat reads the table before the jump. Clang does both at the jump.
        first = " L 2004,4\nI 1010,2" if width == 4 else "I 1010,2\n L 2008,8"
        trace = f"I 1000,2\n{first}\nI 1020,2\nI 5000,2\nI 1020,2\n" * 2
        path = root/"test.events"
        args = [exe, "1000", "100", "1010", "2000", str(width)]
        result = sp.run([*args, path], input=trace, text=True, capture_output=True, check=True)
        assert result.stdout == "2 1 4 2\n"
        assert path.read_text() == "1 2\n1 2\n"
        assert (root/"test.events.pcs").read_text() == "1 4128 4\n"
        # Legacy attribution includes the next entry and jump.
        old = sp.run(args, input=trace, text=True, capture_output=True, check=True)
        assert old.stdout == "2 1 6 6\n"


def check_minima(root):
    for mode in oracle.MODES:
        # Clang is cheaper everywhere. It must never enter the Fiat minima.
        a, b, c = {"cfg-regions": (5, 1, 2), "clang": (1, 1, 1)}.get(mode, (2, 4, 3))
        (root/f"{mode}.events").write_text(f"1 {a}\n2 {b}\n1 {c}\n")
        (root/f"{mode}.txt").write_text(f"2 1 {a+c} 0\n1 2 {b} 0\n")
        (root/f"{mode}.total").write_text(f"Interpreter instructions {a+b+c+10}, bytes 0\n")
    out = StringIO()
    with redirect_stdout(out):
        assert oracle.report(root) == "cfg-regions"
    assert "opcode 16\nprevious 15\nvisit 15\n" in out.getvalue()
    # Equal visit counts and totals must not hide a sequence mismatch.
    (root/"forms.events").write_text("1 2\n1 3\n2 4\n")
    try:
        with redirect_stdout(StringIO()):
            oracle.report(root)
    except ValueError as error:
        assert "opcode sequence differs" in str(error)
    else:
        raise AssertionError("accepted a different dispatch sequence")


if __name__ == "__main__":
    with TemporaryDirectory() as name:
        check_filter(Path(name))
        check_minima(Path(name))
    print("Dispatch events and regional minima checked")
