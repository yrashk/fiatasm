"""Weight local x86-64 GPR dependencies by executed Callgrind PC counts."""

import argparse
from collections import Counter
from pathlib import Path

from capstone import (Cs, CS_ARCH_X86, CS_MODE_64, CS_OP_MEM, CS_OP_REG,
                      CS_GRP_CALL, CS_GRP_JUMP, CS_GRP_RET)


def bank(name):
    for root in ("ax", "bx", "cx", "dx", "si", "di", "bp"):
        low = root.rstrip("x") + "l"
        if name in ("r" + root, "e" + root, root, low) or (root.endswith("x") and name == root[0] + "h"):
            return root
    if name.startswith("r") and name[1:2].isdigit():
        return name.rstrip("dwb")
    return None


def report(exe, counts, segments, names, limit=None):
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    edges, paths = Counter(), Counter()
    modes = Counter()
    lines = set()
    static = dynamic = visits = 0
    for name in names:
        writers = {}
        end = weight = None
        if not counts.get(name):
            raise ValueError(f"no executed PCs for {name}")
        for pc, n in sorted(counts[name].items()):
            buf, offset = next((buf, pc - start) for start, buf in segments
                               if start <= pc < start + len(buf))
            ins = next(decoder.disasm(buf[offset:offset + 15], pc, 1))
            # No speculative edges across joins, control transfers or holes.
            if pc != end or weight != n:
                writers.clear()
            end, weight = pc + ins.size, n
            lines.update((pc // 64, (end - 1) // 64))
            static += ins.size
            dynamic += n * ins.size
            visits += n
            if any(ins.group(g) for g in (CS_GRP_CALL, CS_GRP_JUMP, CS_GRP_RET)):
                writers.clear()
                continue
            if ins.mnemonic.startswith(("nop", "endbr")):
                continue
            reads, writes = ins.regs_access()
            inputs = {bank(ins.reg_name(r)) for r in reads}
            kind = ins.mnemonic
            mode = None
            if kind == "lea":
                address = ins.operands[1].mem
                mode = ("relative" if ins.reg_name(address.base) == "rip" else
                        "indexed" if address.index else "displaced")
            if (kind.startswith("mov") and ins.operands[0].type == CS_OP_REG
                    and any(o.type == CS_OP_MEM for o in ins.operands)):
                kind = "load"
                # Check the actual address operands. A producer may also
                # have fed another load, or a non-memory instruction.
                regs = {bank(ins.reg_name(r)) for o in ins.operands if o.type == CS_OP_MEM
                        for r in (o.mem.base, o.mem.index) if r}
                sources = {writers[r] for r in regs if r in writers and writers[r][2]}
                for label, selected in (("lea", sources),
                                        ("load-lea", {s for s in sources if "load" in s[1]})):
                    if selected:
                        shapes = "+".join(sorted({s[2] for s in selected}))
                        modes[label, shapes] += n
            if (kind in ("sub", "xor") and len(ins.operands) == 2
                    and all(op.type == CS_OP_REG for op in ins.operands)
                    and ins.operands[0].reg == ins.operands[1].reg):
                inputs.clear()
            # Count each pattern once per consumer. A partial write breaks
            # the chain because we do not track dependencies per bit.
            parents = {writers[r] for r in inputs if r in writers}
            kinds = frozenset(prev for prev, _, _ in parents)
            for prev in kinds:
                edges[prev, kind] += n
            for path in {(a, p, kind) for p, ancestors, _ in parents for a in ancestors}:
                paths[path] += n
            for r in writes:
                reg = ins.reg_name(r)
                key = bank(reg)
                if key and reg.startswith(("e", "r")) and not reg.endswith(("b", "w")):
                    writers[key] = kind, kinds, mode
                elif key:
                    writers.pop(key, None)
    print(exe, "instructions", visits, "bytes", static, "lines", len(lines),
          "executed bytes", dynamic)
    for (label, shapes), count in sorted(modes.items()):
        print(count, label, shapes, "address uses")
    for table in (edges, paths):
        ranked = sorted(table.items(), key=lambda item: (-item[1], item[0]))
        for pattern, count in ranked[:limit]:
            print(count, *pattern)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("callgrind", type=Path)
    parser.add_argument("names")
    args = parser.parse_args()
    from sqlite_allocation import profile, text_segment

    report(args.exe, profile(args.callgrind), list(text_segment(args.exe)), args.names.split(","))
