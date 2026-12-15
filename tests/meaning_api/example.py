from fiat.meaning import Block, Expr, Function, Program


def show(p, *args):
    import os

    if os.getenv("FP_COMPILE"):
        from fiat.meaning import Compiler

        compiler = Compiler("build/libmeaning.so")
        for target in ("x64", "a64", "rv64im"):
            print(p.compile(target, compiler).hex())
    print(p.source(), end="")
    print("=" + str(p.evaluate(*args)))


yes = Block().assign("x", 6)
step = Function(
    "step",
    ["x"],
    Block().if_(Expr("x", "==", 0), yes, Block().assign("x", Expr("x", "+", 1))).ret("x"),
)
loop = Block().call("x", step, "x").assign("n", Expr("n", "-", 1))
run = Function("run", ["x", "n"], Block().while_("n", loop).ret("x"))
program = Program().add(step).add(run)
branch = program.functions[0].body.statements[0]
assert branch.kind == "if" and branch.body.statements[0].value == 6
branch.body.statements[0].value = 7
show(program, 2**64 - 1, 3)
show(Program().add(Function("limit", [], Block().ret(2**64 - 1))))
body = Block().load("v", 8, "p", 0).store(8, "p", 0, "v").advance("p", 1)
show(
    Program().add(
        Function(
            "consume", [("p", "bytes"), "n"], Block().while_(Expr("n", ">=", 1), body).ret("n")
        )
    ),
    "0x0102",
    2,
)
show(
    Program().add(
        Function(
            "apply",
            [("d", "bytes"), ("s", "bytes"), "n"],
            Block().map("d", "s", "^", True),
            "bytes",
        )
    ),
    "0xff0f",
    "0x0f01",
    2,
)

for f in [
    run,
    Function("bad\nend", [], Block().ret(0)),
    Function("bad", [], Block().ret(2**64)),
    Function("bad", [], Block().ret(Expr(0, "+ 1\nreturn", 3))),
]:
    try:
        Program().add(f).source()
    except ValueError:
        pass
    else:
        raise AssertionError("invalid builder accepted")
