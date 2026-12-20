"""Verify exact-cover field reads and private snapshots over byte arrays.

Run from the repository root with PYTHONPATH=tools. The two arrays model
disjoint source and private storage. No claim about alias analysis here.
"""
import z3

from llvm_memory import BASE, MEM, cost, load, means, prove, pure_reads, run


def layouts(n):
    if not n:
        yield ()
    for width in (1, 2, 4):
        if width <= n:
            for rest in layouts(n - width):
                yield (width, *rest)


def check(lib, n):
    # Only read forms that touch exactly n bytes may cover the fields.
    choices = [(cost(lib, stmt), stmt, value)
               for value, stmt, size in pure_reads(lib, "rax", "rbx")
               if size == n and prove(value != z3.ZeroExt(64 - 8*n, load(n)), "QF_ABV")]
    price, stmt, word = min(choices, key=lambda entry: entry[:2])
    store = ("mov" if n == 8 else "mov4") + " [rbx + 8], rax"
    [(guard, state, pc, trap)] = run(lib, store)
    if (guard or trap or state.scalars or state.undef_when or pc != 4 or
            any(value != f"init_r{index}" or bank != "reg"
                for (bank, index), value in state.regs.items())):
        raise ValueError(store)
    private = z3.Array("private", BASE.sort(), z3.BitVecSort(8))
    address = z3.BitVec("address", 64)
    reg = z3.BitVec("word", 64)
    decls = {"init_mem": private, "init_r3": address, "init_r0": reg}
    term = state.term(state.mem)
    after = z3.parse_smt2_string(f"(assert (= {term} init_mem))", decls=decls)[0].arg(0)
    after = z3.substitute(after, (reg, word))
    expected = private
    for i in range(n):
        expected = z3.Store(expected, address + 8 + i, MEM[BASE + 8 + i])
    if not prove(after != expected, "QF_ABV"):
        raise ValueError("snapshot frame")

    # Prove both representations for each distinct field in any eligible
    # partition. The field may start at an unaligned byte.
    offsets = set()
    count = 0
    for parts in layouts(n):
        if len(parts) < 3:
            continue
        count += 1
        offset = 0
        for width in parts:
            offsets.add((offset, width))
            offset += width
    for offset, width in sorted(offsets):
        field = load(width)
        source = z3.substitute(field, (BASE, BASE + offset))
        bits = z3.Extract(8*(offset + width) - 1, 8*offset, word)
        copy = z3.substitute(field, (BASE, address + offset), (MEM, after))
        if not prove(z3.Or(source != bits, source != copy), "QF_ABV"):
            raise ValueError((n, offset, width))
    print(stmt, price, store, cost(lib, store), count, "layouts,", len(offsets), "fields")


if __name__ == "__main__":
    lib = means.Lib("lib/x64.fi")
    for n in (4, 8):
        check(lib, n)
