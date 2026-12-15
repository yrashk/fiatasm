"""Run from repo root with PYTHONPATH=ports/python after make build/libmeaning.so."""

from time import perf_counter_ns
from fiat.meaning import Program, Function, Block, Expr, Compiler


def build(n):
    return Program().add(
        Function("mix", ["x"], Block().assign("x", Expr("x", "*", 9)).ret(Expr("x", "+", n)))
    )


emit = Compiler("build/libmeaning.so")
p = build(11)
for r in range(10):
    for a, t in enumerate(("x64", "a64", "rv64im")):
        for k in (1, 2):
            total = 0
            start = perf_counter_ns()
            for i in range(10000):
                total += len((p if k == 1 else build(i & 127)).compile(t, emit))
            ns = (perf_counter_ns() - start) / 10000
            if r:
                print(r, a, k, ns, total, sep=",")
