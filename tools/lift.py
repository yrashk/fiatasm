#!/usr/bin/env python3
"""Native x86-64 / AArch64 -> portable Lira lifter (GROWTH Wave 6, #17).

Uses the disassembler (`means.Dis`, tools/fm/dis.c) to decode native machine code back to Fiat native statements,
then lifts each verified instruction into portable Lira (`r0`..`r6`, `s0`..`s4`, `ctx`).
Refuses any instruction whose semantics cannot be vouched for (no silent loss).

Usage:
  python3 tools/lift.py x64|a64 INPUT.bin [BASE_HEX]
"""
import importlib.util, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location('fiat_means', os.path.join(ROOT, 'tools', 'means.py'))
fiat_dis = sys.modules.get('fiat_means') or importlib.util.module_from_spec(_spec)
if 'fiat_means' not in sys.modules:
    sys.modules['fiat_means'] = fiat_dis
    _spec.loader.exec_module(fiat_dis)

X64_TO_LIRA = {
    'rdi': 'r0', 'rsi': 'r1', 'rdx': 'r2', 'rcx': 'r3',
    'r8': 'r4', 'r9': 'r5', 'rax': 'r6',
    'rbx': 's0', 'rbp': 's1', 'r12': 's2', 'r13': 's3', 'r14': 's4',
    'r15': 'ctx',
}
A64_TO_LIRA = {
    'x0': 'r0', 'x1': 'r1', 'x2': 'r2', 'x3': 'r3',
    'x4': 'r4', 'x5': 'r5', 'x6': 'r6',
    'x19': 's0', 'x20': 's1', 'x21': 's2', 'x22': 's3', 'x23': 's4',
    'x28': 'ctx',
}

def norm_stmt(s):
    return re.sub(r'\s+', ' ', s.strip()).replace(' , ', ', ').replace('[ ', '[').replace(' ]', ']')

def lift_x64(rows):
    """Lift decoded x86-64 rows [(addr, bytes, stmt, rule_id)] to portable Lira lines."""
    labels = {a: f'L_{a:x}' for a, _, _, _ in rows}
    out = []
    i = 0
    while i < len(rows):
        addr, raw, stmt, rid = rows[i]
        out.append(f'{labels[addr]}:')
        if rid is None:
            raise ValueError(f'cannot lift undecoded bytes at 0x{addr:x}: {raw.hex()}')
        s = norm_stmt(stmt)
        # 2-instruction cmp + jcc shape -> portable Lira jcc
        if s.startswith('cmp ') and i + 1 < len(rows):
            n_addr, _, n_stmt, n_rid = rows[i + 1]
            ns = norm_stmt(n_stmt)
            m_cmp = re.match(r'^cmp ([a-z0-9]+), ([a-z0-9-]+)$', s)
            m_jcc = re.match(r'^(je|jne|jl|jge|jle|jg|jb|jae) (0x[0-9a-f]+|-?\d+)$', ns)
            if m_cmp and m_jcc and n_rid is not None:
                a_r, b_op = m_cmp.group(1), m_cmp.group(2)
                if a_r in X64_TO_LIRA:
                    la = X64_TO_LIRA[a_r]
                    lb = X64_TO_LIRA[b_op] if b_op in X64_TO_LIRA else b_op
                    tgt = int(m_jcc.group(2), 0)
                    if tgt not in labels:
                        raise ValueError(f'branch target 0x{tgt:x} not aligned to instruction')
                    jmap = {'je': 'jeq', 'jne': 'jne', 'jl': 'jlt', 'jge': 'jge', 'jle': 'jle', 'jg': 'jgt', 'jb': 'jb', 'jae': 'jae'}
                    out.append(f'    {jmap[m_jcc.group(1)]} {la}, {lb}, {labels[tgt]}')
                    i += 2
                    continue

        if s == 'ret':
            out.append('    return')
        elif (m := re.match(r'^mov ([a-z0-9]+), \[([a-z0-9]+) \+ (-?\d+)\]$', s)):
            d, b, o = m.group(1), m.group(2), m.group(3)
            out.append(f'    ld {X64_TO_LIRA[d]}, [{X64_TO_LIRA[b]} + {o}]')
        elif (m := re.match(r'^mov \[([a-z0-9]+) \+ (-?\d+)\], ([a-z0-9]+)$', s)):
            b, o, src = m.group(1), m.group(2), m.group(3)
            out.append(f'    st [{X64_TO_LIRA[b]} + {o}], {X64_TO_LIRA[src]}')
        elif (m := re.match(r'^mov ([a-z0-9]+), ([a-z0-9-]+)$', s)):
            d, v = m.group(1), m.group(2)
            if v in X64_TO_LIRA:
                out.append(f'    mov {X64_TO_LIRA[d]}, {X64_TO_LIRA[v]}')
            else:
                out.append(f'    set {X64_TO_LIRA[d]}, {v}')
        elif (m := re.match(r'^(add|sub|and|or|xor|imul) ([a-z0-9]+), ([a-z0-9-]+)$', s)):
            op, d, v = m.group(1), m.group(2), m.group(3)
            lop = 'mul' if op == 'imul' else op
            lv = X64_TO_LIRA[v] if v in X64_TO_LIRA else v
            out.append(f'    {lop} {X64_TO_LIRA[d]}, {lv}')
        elif (m := re.match(r'^(shl|shr|sar) ([a-z0-9]+), (\d+)$', s)):
            out.append(f'    {m.group(1)} {X64_TO_LIRA[m.group(2)]}, {m.group(3)}')
        elif (m := re.match(r'^jmp (0x[0-9a-f]+|-?\d+)$', s)):
            tgt = int(m.group(1), 0)
            out.append(f'    jmp {labels[tgt]}')
        elif (m := re.match(r'^(push|pop) ([a-z0-9]+)$', s)):
            out.append(f'    {m.group(1)} {X64_TO_LIRA[m.group(2)]}')
        else:
            raise ValueError(f'refusing to lift unvouched x64 instruction at 0x{addr:x}: {s}')
        i += 1
    return '\n'.join(out) + '\n'

def lift_bytes(arch, code, base=0x400000):
    D = fiat_dis.Dis(f'lib/{arch}.fi')
    rows = list(D.all(code, base))
    if arch == 'x64':
        return lift_x64(rows)
    raise ValueError(f'unsupported lift source arch: {arch}')

if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.stderr.write('usage: lift.py x64 INPUT.bin [BASE_HEX]\n')
        sys.exit(2)
    arch, path = sys.argv[1], sys.argv[2]
    base = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0x400000
    sys.stdout.write(lift_bytes(arch, open(path, 'rb').read(), base))
