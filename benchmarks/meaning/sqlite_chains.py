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
            if (kind.startswith("mov") and ins.operands[0].type == CS_OP_REG
                    and any(o.type == CS_OP_MEM for o in ins.operands)):
                kind = "load"
            if (kind in ("sub", "xor") and len(ins.operands) == 2
                    and all(op.type == CS_OP_REG for op in ins.operands)
                    and ins.operands[0].reg == ins.operands[1].reg):
                inputs.clear()
            # Count each pattern once per consumer. A partial write breaks
            # the chain because we do not track dependencies per bit.
            parents = {writers[r] for r in inputs if r in writers}
            kinds = frozenset(prev for prev, _ in parents)
            for prev in kinds:
                edges[prev, kind] += n
            for path in {(a, p, kind) for p, ancestors in parents for a in ancestors}:
                paths[path] += n
            for r in writes:
                reg = ins.reg_name(r)
                key = bank(reg)
                if key and reg.startswith(("e", "r")) and not reg.endswith(("b", "w")):
                    writers[key] = kind, kinds
                elif key:
                    writers.pop(key, None)
    print(exe, "instructions", visits, "bytes", static, "lines", len(lines),
          "executed bytes", dynamic)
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
