#!/usr/bin/env python3
"""Generated encoders encode as the engine does (docs/ENCODERS.md).

usage: tests/encoder_check.py [--fiat EXE] [--samples N] [--lib LIB.fi --db DB] PORT...

The database is DB, or the one the first PORT writes for LIB.fi (default tests/ruledb/mini.fi). Each PORT
generates its encoder with `--emit-encoder DB OUT` and runs it with `PORT-encrun OUT` (requests on stdin,
answers on stdout). Requests are N samples of every linear form (as tests/ruledb_check.py draws them) and,
per form, operands just outside it: a register it does not take, a number one bit too wide. Every answer
must be the bytes EXE (default build/fiat0) assembles for the statement alone after LIB.fi; for a sample
outside every form `-` (none) is also right, and must be when EXE refuses the statement.
"""
import hashlib, os, random, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ruledb_check as rc  # noqa: E402

ROOT = rc.ROOT


def requests(text, n):
    """(rule id, values, statement, inside) for every linear form: samples inside it, probes outside."""
    pats, forms, regval = rc.load(text)
    out = []
    classes = {}
    for (c, name), v in regval.items(): classes.setdefault(c, []).append(name)
    for f in forms:
        if f['pc'] or not f['linear']: continue
        rng = random.Random(hashlib.sha256(f"{f['id']} {f['k']} enc".encode()).digest())
        for _ in range(n):
            vals = rc.sample(f, rng)
            out.append((f['id'], vals, rc.text(pats[f['id']], f, vals), True))
        base = rc.sample(f, rng)
        # the edges each number operand claims: every learned bit flipped, and the lowest negative value
        for j, o in enumerate(f['ops']):
            if o['cls'] is not None or not o['cols']: continue
            b0 = rc.parse_num(o['base'])
            edges = [b0 ^ sum(1 << b for b in o['cols'] if b < 63)]
            if o['neg'] is not None: edges.append(o['neg'])
            for e in edges:
                vals = list(base); vals[j] = e
                out.append((f['id'], vals, rc.text(pats[f['id']], f, vals), True))
        for j, o in enumerate(f['ops']):
            vals = list(base)
            if o['cls'] is not None:
                other = [r for r in classes.get(o['cls'], []) if r not in o['regs']]
                if not other: continue
                vals[j] = other[0]
            else:
                top = max(o['cols']) if o['cols'] else -1
                if top >= 62: continue
                vals[j] = rc.parse_num(o['base']) ^ (1 << (top + 1))
            out.append((f['id'], vals, rc.text(pats[f['id']], f, vals), False))
    return out


def main():
    a = sys.argv[1:]
    fiat, n, lib, db = os.path.join(ROOT, 'build/fiat0'), 4, os.path.join(ROOT, 'tests/ruledb/mini.fi'), None
    while a and a[0].startswith('--'):
        if a[0] == '--fiat': fiat = a[1]
        elif a[0] == '--samples': n = int(a[1])
        elif a[0] == '--lib': lib = os.path.abspath(a[1])
        elif a[0] == '--db': db = os.path.abspath(a[1])
        a = a[2:]
    if not a: sys.exit(__doc__)
    ports = a
    with tempfile.TemporaryDirectory() as d:
        if db is None:
            db = os.path.join(d, 'db')
            r = subprocess.run([*ports[0].split(), '--rule-db', lib, db], capture_output=True, text=True, cwd=ROOT)
            if r.returncode: sys.exit(f'FAIL {ports[0]} --rule-db: {r.stderr.strip()}')
        text = open(db, encoding='latin-1').read()
        reqs = requests(text, n)
        # what the engine says, each statement alone after the library
        src, out = os.path.join(d, 'p.fi'), os.path.join(d, 'p.out')
        open(src, 'w').write(f'include "{lib}"\n')
        subprocess.run([fiat, src, out], check=True)
        pre = len(open(out, 'rb').read())
        want = []
        for _, _, t, _ in reqs:
            open(src, 'w').write(f'include "{lib}"\norg 0x10000\n{t}\n')
            r = subprocess.run([fiat, src, out], capture_output=True)
            want.append(open(out, 'rb').read()[pre:].hex() if r.returncode == 0 else None)
        lines = ''.join('\t'.join([rid] + [v if isinstance(v, str) else str(v) for v in vals]) + '\n'
                        for rid, vals, _, _ in reqs)
        bad = 0
        for port in ports:
            gen = os.path.join(d, 'enc')
            r = subprocess.run([*port.split(), '--emit-encoder', db, gen], capture_output=True, text=True, cwd=ROOT)
            if r.returncode: sys.exit(f'FAIL {port} --emit-encoder: {r.stderr.strip()}')
            r = subprocess.run([*(port.split()[:-1]), port.split()[-1] + '-encrun', gen], input=lines,
                               capture_output=True, text=True, cwd=ROOT)
            if r.returncode: sys.exit(f'FAIL {port}-encrun: {r.stderr.strip()}')
            got = r.stdout.split('\n')[:-1]
            if len(got) != len(reqs): sys.exit(f'FAIL {port}-encrun: {len(got)} answers to {len(reqs)} requests')
            pb = 0
            for (rid, vals, t, inside), g, w in zip(reqs, got, want):
                ok = g == w or (g == '-' and not inside)
                if not ok:
                    pb += 1
                    if pb <= 10: print(f'FAIL {port}: {t}: encoder {g}, engine {w if w is not None else "error"}')
            inside = sum(1 for x in reqs if x[3])
            print(f'encoders: {port}: {len(reqs) - pb}/{len(reqs)} answers right '
                  f'({inside} inside a form, {len(reqs) - inside} outside)')
            bad += pb
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
