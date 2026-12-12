#!/usr/bin/env python3
"""Generated encoders encode as the engine does (docs/ENCODERS.md).

usage: tests/encoder_check.py [--fiat EXE] [--samples N] [--lib LIB.fi --db DB] PORT...

The database is DB, or the one the first PORT writes for LIB.fi (default tests/ruledb/mini.fi). Each PORT
generates its encoder with `--emit-encoder DB OUT` and runs it with `PORT-encrun OUT` (requests on stdin,
answers on stdout). Requests are N samples of every linear form (as tests/ruledb_check.py draws them, a
form with a relative operand at several addresses), per number operand its edges (every learned bit
flipped, its neg; for a relative form at four addresses) and the constants of its rule's guards and asserts
with their neighbours (for a relative operand also as offsets), and per form operands just outside it: a
register it does not take, a number one bit too wide, one step below its neg. Every answer must be the
bytes EXE (default build/fiat0) assembles for the statement alone after LIB.fi at its address (`org`); for
a request outside every form `-` (none) is also right, and must be when EXE refuses the statement. `-` carries a reason (docs/ENCODERS.md, "Reasons") of a known shape; an assert's why must be the one
EXE reports. All ports answer alike.
"""
import hashlib, os, random, re, subprocess, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ruledb_check as rc  # noqa: E402

ROOT = rc.ROOT


TOK = re.compile(r'"(?:\\.|[^"\\])*"|\S+')
FOLD = {'+', '-', '*', '<<', '>>', '|', '&', '^'}
ERRS = {'no form takes the operands', 'shift out of range', 'division by zero'}


def model_rules(text):
    """{rule id: [(guard tokens, [top-level body statement tokens])]} from the database's model section."""
    out, arms = {}, None
    for l in text.split('\n'):
        if l == 'forms': break
        if l.startswith('rule '): arms = out.setdefault(l.split(' ')[1], [])
        elif arms is not None and l.startswith('  arm'): arms.append((TOK.findall(l[5:]), []))
        elif arms is not None and l.startswith('    stmt ') and arms: arms[-1][1].append(TOK.findall(l[9:]))
        elif arms and l.startswith('    ') and l[4:5] != ' ': arms[-1][1].append(['if'])
        elif not l.startswith(' '): arms = None
    return out


def conditions(arms):
    """Token lists of every guard and top-level assert of a rule."""
    out = [g for g, _ in arms if g]
    for _, body in arms:
        out += [s[1:] for s in body if s and s[0] == 'assert']
    return out


def constants(toks):
    """Number literals, and runs of literals and foldable operators evaluated, of a token list."""
    num = lambda t: re.fullmatch(r'-?\d+', t) is not None
    out, i = set(), 0
    while i < len(toks):
        if not num(toks[i]): i += 1; continue
        j = i + 1
        while j + 1 < len(toks) and toks[j] in FOLD and num(toks[j + 1]): j += 2
        out.add(int(toks[i]))
        if j > i + 1:
            try: out.add(rc.parse_num(hex(eval(' '.join(toks[i:j])) & ((1 << 64) - 1))))
            except Exception: pass
        i = j
    return out


def whys(arms):
    """The whys of a rule's asserts, escaped as the check protocol writes them."""
    out = set()
    for _, body in arms:
        for s in body:
            if s and s[0] == 'assert' and len(s) > 2 and s[-2] == ',' and s[-1].startswith('"'):
                out.add(s[-1][1:-1].replace('\\"', '"'))
    return out


def requests(text, n):
    """(rule id, address, values, statement, inside) for every linear form: samples inside it, probes
    outside."""
    pats, forms, regval = rc.load(text)
    rules = model_rules(text)
    out = []
    classes = {}
    for (c, name), v in regval.items(): classes.setdefault(c, []).append(name)
    def unconditional(rid):
        arms = rules.get(rid, [])
        return len(arms) == 1 and not arms[0][0] and all(t[0] not in ('if', 'assert') for t in arms[0][1])

    linear = [f for f in forms if not f['pc'] and f['linear']]
    available = {f['id'] for f in linear if all(map(unconditional, f['helpers']))}
    for f in linear:
        rng = random.Random(hashlib.sha256(f"{f['id']} {f['k']} enc".encode()).digest())
        add = lambda at, vals, inside: out.append((f['id'], at, vals, rc.text(pats[f['id']], f, vals), inside))
        if not all(map(unconditional, f['helpers'])):
            # A different, unconditional form may still encode the statement.
            expected = False if f['id'] in available else None
            add(rc.AT, rc.sample(f, rng, rc.AT), expected)
            if pats[f['id']] == ['wrap', 'v']: add(rc.AT, [85], expected)
            continue
        for _ in range(n):
            at = rc.address(f, rng)
            add(at, rc.sample(f, rng, at), True)
        for at, vals in (rc.edges(f, rng) if any(o['rel'] is not None for o in f['ops']) else []):
            add(at, vals, True)
        at = rc.AT
        base = rc.sample(f, rng, at)
        # the edges each number operand claims: every learned bit flipped, and the lowest negative value
        for j, o in enumerate(f['ops']):
            if o['cls'] is not None or not o['cols']: continue
            b0 = rc.parse_num(o['base'])
            g = rc.gaps(o)
            edges = [b0 ^ sum(1 << b for b in o['cols'] if b < 63)]
            if o['neg'] is not None: edges.append(o['neg'] & ~g | b0 & g)
            for e in edges:
                vals = list(base); vals[j] = rc.place(f, [e if i == j else 0 for i in range(len(base))], at)[j]
                add(at, vals, True)
        # the constants of the rule's guards and asserts and their neighbours: values bit flips never reach
        consts = sorted({c + d for t in conditions(rules.get(f['id'], [])) for c in constants(t) for d in (-1, 0, 1)
                         if -(1 << 63) <= c + d < 1 << 63})
        for j, o in enumerate(f['ops']):
            if o['cls'] is not None or not o['cols']: continue
            for c in consts:
                vals = list(base); vals[j] = c
                add(at, vals, False)
                if o['rel'] is not None:
                    vals = list(base); vals[j] = rc.s64(at + c)
                    add(at, vals, False)
        for j, o in enumerate(f['ops']):
            vals = list(base)
            if o['cls'] is not None:
                other = [r for r in classes.get(o['cls'], []) if r not in o['regs']]
                if not other: continue
                vals[j] = other[0]
            else:
                b0 = rc.parse_num(o['base'])
                if o['neg'] is not None:   # one step below the negative range
                    e = o['neg'] - (1 << min(o['cols'], default=0))
                    if e >= -(1 << 63):
                        v2 = list(vals); v2[j] = rc.place(f, [e if i == j else 0 for i in range(len(vals))], at)[j]
                        add(at, v2, False)
                top = max(o['cols']) if o['cols'] else -1
                if top >= 62: continue
                vals[j] = rc.place(f, [b0 ^ (1 << (top + 1)) if i == j else 0 for i in range(len(vals))], at)[j]
            add(at, vals, False)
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
        want, said = [], []
        for _, at, _, t, _ in reqs:
            open(src, 'w').write(f'include "{lib}"\norg {at:#x}\n{t}\n')
            r = subprocess.run([fiat, src, out], capture_output=True)
            want.append(open(out, 'rb').read()[pre:].hex() if r.returncode == 0 else None)
            said.append(''.join('\\\\' if c == 92 else chr(c) if 32 <= c < 127 or c == 10 else f'\\x{c:02x}'
                                for c in r.stderr))
        lines = ''.join('\t'.join([rid, f'@{at}'] + [v if isinstance(v, str) else str(v) for v in vals]) + '\n'
                        for rid, at, vals, _, _ in reqs)
        rules = model_rules(text)
        bad, first = 0, None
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
            for i, ((rid, at, vals, t, inside), g, w) in enumerate(zip(reqs, got, want)):
                why = g[2:] if g.startswith('-\t') else None
                ok = g == w or (why is not None and (w is None or not inside)
                                and (why in ERRS or why.startswith('condition fails: ')
                                     or (why in whys(rules.get(rid, [])) and f'assert failed: {why}\n' in said[i])))
                if inside is None: ok = g == '?'
                if ok and first is not None and g != first[i]:
                    ok, w = False, f'{w}; {ports[0]} answers {first[i]}'
                if not ok:
                    pb += 1
                    if pb <= 10: print(f'FAIL {port}: org {at:#x}: {t}: encoder {g}, engine {w if w is not None else "error"}')
            inside = sum(1 for x in reqs if x[4])
            print(f'encoders: {port}: {len(reqs) - pb}/{len(reqs)} answers right '
                  f'({inside} inside a form, {len(reqs) - inside} outside)')
            bad += pb
            if first is None: first = got
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
