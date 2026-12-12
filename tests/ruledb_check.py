#!/usr/bin/env python3
"""Rule databases are right: what a form predicts, the engine builds (docs/RULEDB.md).

usage: tests/ruledb_check.py [--fiat EXE] [--samples N] [--lib LIB.fi] PORT...
       tests/ruledb_check.py [--fiat EXE] [--samples N] --lib LIB.fi --db DB...

Each PORT writes the database of LIB.fi (default tests/ruledb/mini.fi) with `--rule-db`; --db reads
databases already written.
1. Every database is the same text (ports agree).
2. For each linear form, N operand samples (registers from its `regs`, numbers from its learned bits and
   negative range, drawn by a generator seeded with the form's identity) are encoded from the database
   and assembled alone after LIB.fi by EXE (default build/fiat0). The bytes must be identical.
"""
import hashlib, os, random, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
M64 = (1 << 64) - 1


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
    if lines[0] != 'fiat-ruledb 1': sys.exit('not a fiat-ruledb 1 file')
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
        elif w[0] == 'bytes': f['bytes'] = hx(w[1])
        elif w[0] == 'pc': f['pc'] = True
        elif w[0] == 'op':
            f['ops'].append({'name': w[1], 'cls': None if w[2] == 'num' else w[2], 'base': w[4], 'cols': {},
                             'regs': [], 'neg': None, 'sign': None})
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


def encode(f, vals, regval):
    """The bytes the form predicts for operand values (register names or numbers)."""
    out = f['bytes']
    for o, v in zip(f['ops'], vals):
        if o['cls'] is not None:
            d = regval[(o['cls'], v)] ^ regval[(o['cls'], o['base'])]
            sign = None
        else:
            base = parse_num(o['base'])
            mask = sum(1 << b for b in o['cols'])
            d = (v ^ base) & M64
            sign = None
            if d & ~mask and v < 0:   # outside the learned bits: the negative range
                d &= mask; sign = o['sign']
        b = 0
        while d:
            if d & 1: out = xor(out, o['cols'][b])
            d >>= 1; b += 1
        if sign is not None: out = xor(out, sign)
    return out


def sample(f, rng):
    vals = []
    for o in f['ops']:
        if o['cls'] is not None:
            vals.append(rng.choice(o['regs']))
            continue
        base = parse_num(o['base'])
        if o['neg'] is not None and rng.random() < 0.3:
            vals.append(rng.randint(o['neg'], -1))
            continue
        v = base
        for b in sorted(o['cols']):
            if b < 63 and rng.random() < 0.5: v ^= 1 << b
        vals.append(v)
    return vals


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
            for _ in range(n):
                vals = sample(f, rng)
                t = text(pats[f['id']], f, vals)
                want = encode(f, vals, regval)
                open(src, 'w').write(f'include "{lib}"\norg 0x10000\n{t}\n')
                r = subprocess.run([fiat, src, out], capture_output=True)
                got = open(out, 'rb').read()[len(pre):] if r.returncode == 0 else None
                checked += 1
                if got != want:
                    bad += 1
                    if bad <= 10: print(f"FAIL {f['id']} form {f['k']}: {t}: engine {got.hex() if got is not None else 'error'}, database {want.hex()}")
    n_lin = sum(1 for f in forms if f['linear'] and not f['pc'])
    print(f'ruledb: {os.path.relpath(lib, ROOT)}: {len(dbs)} databases agree; {len(forms)} forms, {n_lin} linear; {checked - bad}/{checked} samples encode as the engine does')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
