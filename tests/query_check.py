#!/usr/bin/env python3
"""L3 query oracle (docs/QUERY.md): every port answers every query in tests/query/cases.txt
with the golden text, and each `encode` agrees with fiat0.

Usage: tests/query_check.py PORT...            check the ports against the goldens
       tests/query_check.py --record PORT      rewrite the goldens from PORT (the reference)

cases.txt holds entries:
  === NAME
  program PATH
  with OVERLAY            (any number)
  arg VALUE               (any number)
  query QUERY
  ---
  golden answer, up to the next === or the end
For `encode TEXT`, fiat0 must assemble PATH with TEXT appended to the image of PATH
followed by exactly the golden's `bytes`.
"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASES = os.path.join(ROOT, 'tests', 'query', 'cases.txt')
FIAT0 = 'build/fiat0'


def parse():
    cases, cur, golden = [], None, None
    for line in open(CASES, encoding='latin-1'):
        line = line.rstrip('\n')
        if line.startswith('=== '):
            cur = {'name': line[4:], 'with': [], 'arg': [], 'golden': []}; golden = False; cases.append(cur)
        elif cur is None or (not golden and not line.strip()) or (not golden and line.startswith(';')): continue
        elif golden: cur['golden'].append(line)
        elif line == '---': golden = True
        else:
            k, _, v = line.partition(' ')
            if k in ('with', 'arg'): cur[k].append(v)
            else: cur[k] = v
    for c in cases:
        while c['golden'] and not c['golden'][-1]: c['golden'].pop()
    return cases


def ask(port, c, out):
    cmd = [port, '--query', c['query']]
    for w in c['with']: cmd += ['--with', w]
    r = subprocess.run(cmd + [c['program'], out] + c['arg'], cwd=ROOT, capture_output=True)
    if r.returncode: return None, r.stderr.decode('latin-1').strip()[:400]
    return open(out, encoding='latin-1').read().rstrip('\n').split('\n'), ''


def fiat0_encode(c, tmp):
    """The bytes fiat0 adds when the encoded statement is appended, or None if it disagrees."""
    src = os.path.join(ROOT, c['program'])
    text = open(src, encoding='latin-1').read()
    if text and not text.endswith('\n'): text += '\n'
    app = os.path.join(os.path.dirname(src), '.query_check_' + os.path.basename(src))
    with open(app, 'w', encoding='latin-1') as f: f.write(text + c['query'][len('encode '):] + '\n')
    try:
        ws = [x for w in c['with'] for x in ('--with', w)]
        a, b = os.path.join(tmp, 'a'), os.path.join(tmp, 'b')
        r1 = subprocess.run([FIAT0] + ws + [c['program'], a] + c['arg'], cwd=ROOT, capture_output=True)
        r2 = subprocess.run([FIAT0] + ws + [os.path.relpath(app, ROOT), b] + c['arg'], cwd=ROOT, capture_output=True)
    finally: os.remove(app)
    if r1.returncode or r2.returncode: return None
    x, y = open(a, 'rb').read(), open(b, 'rb').read()
    return y[len(x):] if y[:len(x)] == x else None


def main():
    args = sys.argv[1:]
    record = args[:1] == ['--record']
    ports = args[1:] if record else args
    if not ports: sys.exit(__doc__)
    cases = parse()
    bad = total = 0
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'q')
        if record:
            text = []
            for c in cases:
                got, err = ask(ports[0], c, out)
                if got is None: sys.exit(f'record {c["name"]}: {err}')
                text.append(f'=== {c["name"]}\nprogram {c["program"]}\n' + ''.join(f'with {w}\n' for w in c['with'])
                            + ''.join(f'arg {a}\n' for a in c['arg']) + f'query {c["query"]}\n---\n' + '\n'.join(got) + '\n')
            head = open(CASES, encoding='latin-1').read().split('=== ')[0]
            open(CASES, 'w', encoding='latin-1').write(head + '\n'.join(text))
            print(f'query: recorded {len(cases)} goldens from {ports[0]}'); return 0
        for c in cases:
            if c['query'].startswith('encode '):
                total += 1
                ref = fiat0_encode(c, tmp)
                want = [l for l in c['golden'] if l.startswith('bytes')]
                gb = bytes.fromhex(want[0][6:].replace(' ', '')) if want else None
                ok = ref is not None and ref == gb
                bad += not ok
                if not ok: print(f'FAIL fiat0 {c["name"]}: fiat0 adds {ref.hex(" ") if ref is not None else "?"}, golden says {gb.hex(" ") if gb is not None else "?"}')
            for port in ports:
                total += 1
                got, err = ask(port, c, out)
                ok = got == c['golden']
                bad += not ok
                if not ok:
                    print(f'FAIL {os.path.basename(port)} {c["name"]}: ' + (err or 'answer differs'))
                    if got is not None:
                        for i, (g, w) in enumerate(zip(got + [''] * len(c['golden']), c['golden'] + [''] * len(got))):
                            if g != w: print(f'  line {i + 1}: got  {g!r}\n  line {i + 1}: want {w!r}'); break
    print(f'query: {total - bad}/{total} answers agree ({len(cases)} cases)')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
