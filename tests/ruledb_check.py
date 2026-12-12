#!/usr/bin/env python3
"""Rule databases are right: what a form predicts, the engine builds (docs/RULEDB.md).

usage: tests/ruledb_check.py [--fiat EXE] [--samples N] [--lib LIB.fi] PORT...
       tests/ruledb_check.py [--fiat EXE] [--samples N] --lib LIB.fi --db DB...

Each PORT writes the database of LIB.fi (default tests/ruledb/mini.fi) with `--rule-db`; --db reads
databases already written.
1. Every database is the same text (ports agree).
2. For each linear form, N operand samples (registers from its `regs`, numbers from its learned bits and
   negative range, drawn by a generator seeded with the form's identity) are encoded from the database
   and assembled alone after LIB.fi by EXE (default build/fiat0). The bytes must be identical. A form with
   a relative operand is sampled at several addresses (`org`): AT, AT2, AT3 and random ones, the operand
   being the address plus its bias plus a sampled offset; at each of four addresses it is also checked
   with every learned bit of the offset flipped and at the negative edge.
"""
import hashlib, os, random, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
M64 = (1 << 64) - 1
AT, AT2, AT3 = 0x10000, 0x11000, 0x12344    # docs/RULEDB.md


def s64(v):
    v &= M64
    return v - (1 << 64) if v >> 63 else v


def num(v):
    v &= M64
    if v >> 63 and v != 1 << 63: return '-0x%x' % ((1 << 64) - v)
    return '0x%x' % v


def parse_num(s):
    """A number as the database writes it, as a signed 64-bit value."""
    v = (-int(s[1:], 16) if s.startswith('-') else int(s, 16)) & M64
    return v - (1 << 64) if v >> 63 else v


def load(text):
    """(patterns by rule id, forms) from a database."""
    lines = text.split('\n')
    if lines[0] != 'fiat-ruledb 2': sys.exit('not a fiat-ruledb 2 file')
    pats, forms, regval, cls, i = {}, [], {}, None, 1
    while lines[i] != 'forms':
        s = lines[i].strip()
        if lines[i].startswith('class '): cls = lines[i][6:]
        elif lines[i].startswith('  reg ') and cls is not None:
            _, v, name = s.split(' ')
            regval[(cls, name)] = parse_num(v)
        if s.startswith('rule ') and lines[i + 1].strip().startswith('pat '):
            pats[s.split()[1]] = lines[i + 1].strip()[4:].split(' ')
        i += 1
    i += 1
    f = None
    while lines[i] != 'end':
        w = lines[i].split()
        if w[0] == 'form':
            f = {'id': w[1], 'k': int(w[2]), 'ops': [], 'pc': False, 'linear': False}
            forms.append(f)
        elif w[0] == 'path': f['helpers'] = w[4::3]
        elif w[0] == 'bytes': f['bytes'] = hx(w[1])
        elif w[0] == 'pc': f['pc'] = True
        elif w[0] == 'op':
            rel = int(w[4]) if w[2] == 'num' and w[3] == 'rel' else None
            f['ops'].append({'name': w[1], 'cls': None if w[2] == 'num' else w[2], 'base': w[-1], 'cols': {},
                             'regs': [], 'neg': None, 'sign': None, 'rel': rel})
        elif w[0] == 'regs': f['ops'][-1]['regs'] = w[1:]
        elif w[0] == 'col': f['ops'][-1]['cols'][int(w[1])] = hx(w[2])
        elif w[0] == 'neg': f['ops'][-1]['neg'], f['ops'][-1]['sign'] = parse_num(w[1]), hx(w[3])
        elif w[0] == 'linear': f['linear'] = w[1] == '1'
        i += 1
    return pats, forms, regval


def hx(s):
    return b'' if s == '-' else bytes.fromhex(s)


def xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def gaps(o):
    """The bits below a number operand's highest learned bit that it did not learn."""
    return ((1 << max(o['cols'])) - 1) & ~sum(1 << b for b in o['cols']) if o['cols'] else 0


def encode(f, vals, regval, at=AT):
    """The bytes the form predicts for operand values (register names or numbers) at address at, or None
    when the form does not take them."""
    out = f['bytes']
    for o, v in zip(f['ops'], vals):
        if o['cls'] is not None:
            if v not in o['regs']: return None
            d = regval[(o['cls'], v)] ^ regval[(o['cls'], o['base'])]
            sign = None
        else:
            if o['rel'] is not None: v = s64(v - at - o['rel'])   # a relative operand: its offset
            base = parse_num(o['base'])
            mask = sum(1 << b for b in o['cols'])
            d = (v ^ base) & M64
            sign = None
            if d & ~mask:   # outside the learned bits: the negative range
                if o['neg'] is None or not o['neg'] <= v < 0 or d & gaps(o): return None
                d &= mask; sign = o['sign']
        b = 0
        while d:
            if d & 1: out = xor(out, o['cols'][b])
            d >>= 1; b += 1
        if sign is not None: out = xor(out, sign)
    return out


def address(f, rng):
    """Where a sample of form f sits: AT, or for a relative form AT, AT2, AT3 or a random word address."""
    if all(o['rel'] is None for o in f['ops']): return AT
    return rng.choice([AT, AT2, AT3, rng.randrange(0x1000, 1 << 28, 4)])


def place(f, vals, at):
    """Operand values with each relative operand's offset turned into a value at address at."""
    return [s64(at + o['rel'] + v) if o['rel'] is not None else v for o, v in zip(f['ops'], vals)]


def edges(f, rng):
    """(address, values) for a relative form: at fixed, random and signed boundary addresses, the relative operands
    with every learned bit flipped and at their neg, the other operands sampled."""
    out = []
    for at in (AT, AT2, AT3, rng.randrange(0x1000, 1 << 28, 4), -1, -(1 << 63), (1 << 63) - 1):
        for edge in ('all', 'neg'):
            vals = sample(f, rng, at)
            for j, o in enumerate(f['ops']):
                if o['rel'] is None: continue
                if edge == 'all': e = parse_num(o['base']) ^ sum(1 << b for b in o['cols'] if b < 63)
                elif o['neg'] is not None: g = gaps(o); e = o['neg'] & ~g | parse_num(o['base']) & g
                else: continue
                vals[j] = s64(at + o['rel'] + e)
            out.append((at, vals))
    return out


def sample(f, rng, at=AT):
    """Operand values the form takes, for a statement at address at."""
    vals = []
    for o in f['ops']:
        if o['cls'] is not None:
            vals.append(rng.choice(o['regs']))
            continue
        base = parse_num(o['base'])
        if o['neg'] is not None and rng.random() < 0.3:
            g = gaps(o)
            vals.append(rng.randint(o['neg'], -1) & ~g | base & g)
            continue
        v = base
        for b in sorted(o['cols']):
            if b < 63 and rng.random() < 0.5: v ^= 1 << b
        vals.append(v)
    return place(f, vals, at)


def text(pat, f, vals):
    out, k = [], 0
    for i, t in enumerate(pat):
        if i == 0: out.append(t)
        elif t.startswith('"'): out.append(t[1:-1])
        elif t[0].isalpha() or t[0] in '_.':   # a capture: NAME or NAME:CLASS
            v = vals[k]; k += 1
            out.append(v if isinstance(v, str) else num(v))
        else: out.append(t)
    return ' '.join(out)


def main():
    a = sys.argv[1:]
    fiat, n, lib, given = os.path.join(ROOT, 'build/fiat0'), 4, os.path.join(ROOT, 'tests/ruledb/mini.fi'), False
    while a and a[0].startswith('--'):
        if a[0] == '--db': given = True; a = a[1:]; continue
        if a[0] == '--fiat': fiat = a[1]
        elif a[0] == '--samples': n = int(a[1])
        elif a[0] == '--lib': lib = os.path.abspath(a[1])
        a = a[2:]
    if not a: sys.exit(__doc__)
    dbs = a
    if given: texts = [open(p, encoding='latin-1').read() for p in dbs]
    else:
        texts = []
        with tempfile.TemporaryDirectory() as d:
            for port in dbs:
                out = os.path.join(d, 'db')
                r = subprocess.run([*port.split(), '--rule-db', lib, out], capture_output=True, text=True, cwd=ROOT)
                if r.returncode: sys.exit(f'FAIL {port} --rule-db {lib}: {r.stderr.strip()}')
                texts.append(open(out, encoding='latin-1').read())
    for p, t in zip(dbs[1:], texts[1:]):
        if t != texts[0]:
            x, y = texts[0].split('\n'), t.split('\n')
            k = next(i for i in range(min(len(x), len(y)) + 1) if i >= len(x) or i >= len(y) or x[i] != y[i])
            sys.exit(f'FAIL {p} differs from {dbs[0]} at line {k + 1}')
    pats, forms, regval = load(texts[0])
    with tempfile.TemporaryDirectory() as d:
        src, out = os.path.join(d, 'p.fi'), os.path.join(d, 'p.out')
        open(src, 'w').write(f'include "{lib}"\n')
        subprocess.run([fiat, src, out], check=True)
        pre = open(out, 'rb').read()
        checked = bad = 0
        for f in forms:
            if f['pc'] or not f['linear']: continue
            rng = random.Random(hashlib.sha256(f"{f['id']} {f['k']}".encode()).digest())
            todo = [(at, sample(f, rng, at)) for at in (address(f, rng) for _ in range(n))]
            if any(o['rel'] is not None for o in f['ops']): todo += edges(f, rng)
            else: todo.append((0x12345, sample(f, rng, AT)))
            for at, vals in todo:
                t = text(pats[f['id']], f, vals)
                want = encode(f, vals, regval, at)
                open(src, 'w').write(f'include "{lib}"\norg {at:#x}\n{t}\n')
                r = subprocess.run([fiat, src, out], capture_output=True)
                got = open(out, 'rb').read()[len(pre):] if r.returncode == 0 else None
                checked += 1
                if got != want:
                    bad += 1
                    if bad <= 10: print(f"FAIL {f['id']} form {f['k']}: org {at:#x}: {t}: engine {got.hex() if got is not None else 'error'}, database {want.hex() if want is not None else 'none'}")
    n_lin = sum(1 for f in forms if f['linear'] and not f['pc'])
    n_rel = sum(1 for f in forms if any(o['rel'] is not None for o in f['ops']))
    n_rlin = sum(1 for f in forms if f['linear'] and any(o['rel'] is not None for o in f['ops']))
    n_pc = sum(1 for f in forms if f['pc'])
    print(f'ruledb: {os.path.relpath(lib, ROOT)}: {len(dbs)} databases agree; {len(forms)} forms, {n_lin} linear '
          f'({n_rlin} of them relative); {n_rel} relative, {n_pc} plain pc; {checked - bad}/{checked} samples encode as the engine does')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
