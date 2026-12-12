"""S6: tracing, annotations and provenance change no byte; tuning changes bytes, not behaviour."""
import subprocess, sys, json, hashlib, re
F = ['build/fiat']; bad = 0
def fiat(*o, src='spikes/lexer-x64.fi', out='build/obs', ok=True):
    p = subprocess.run(F + [*o, src, out], capture_output=True, text=True)
    if ok and p.returncode: print(p.stderr); sys.exit(1)
    return p, open(out, 'rb').read()
def check(n, c, extra=''):
    global bad; bad += not c; print('ok ' if c else 'BAD', n, extra)
run = lambda: subprocess.run(['build/obs', 'spikes/lexer.fi'], capture_output=True, text=True).stdout
subprocess.run(['mkdir', '-p', 'build'])
for a in ('x64', 'a64'):
    s = f'spikes/lexer-{a}.fi'; base = fiat(src=s)[1]
    same = [fiat(*o, src=s)[1] == base for o in (['--trace', 'build/t.jsonl'], ['--listing'], ['--why', 'main'], ['--provenance', 'build/p.json'])]
    check(f'{a}: observing changes no byte', all(same))
    rec = json.load(open('build/p.json')); rows = sorted(rec['bytes'], key=lambda r: r['offset']); at = 0
    for r in rows:
        if r['offset'] != at: break
        at += r['size']
    check(f'{a}: provenance accounts for every byte once', at == len(base) == rec['output']['size'] and rec['output']['sha256'] == hashlib.sha256(base).hexdigest(), f'{len(rows)} ranges, {len(rec["inputs"])} inputs')
base = fiat('--trace', 'build/t.jsonl')[1]; want = run()
def over(text):
    open('build/x.fi', 'w').write(text); p, d = fiat('--with', 'build/x.fi', '--coverage')
    subprocess.run(['build/fiat-x64', '--with', 'build/x.fi', 'spikes/lexer-x64.fi', 'build/obs2'], check=True)
    if open('build/obs2', 'rb').read() != d: check('C and self-hosted Lira agree on the overlay', False)
    return p.stdout.strip(), d
c, d = over('rule jmp t => jmp.near t\n'); check('overlay, long jumps: bigger, same behaviour', len(d) > len(base) and run() == want, f'{len(base)} -> {len(d)}; {c}')
c, d = over('rule jmp t\n| ($ >= lex) & ($ < classes) => jmp.near t\nend\n'); check('overlay for one region', run() == want, f'{len(d)}; {c}')
c, d = over('rule set d:reg, v\n| v == 0 => xor d, d\nend\n'); check('overlay adds a better case, falls through otherwise: smaller, same behaviour', len(d) < len(base) and run() == want, f'{len(base)} -> {len(d)}; {c}')
c, d = over('@for "set@00000000"\nrule set d:reg, v\n| v == 0 => xor d, d\nend\n'); check('a stale overlay is reported', 'stale' in c, c)
# identity is location-free (SPEC 11): an overlay written for the rule the program has is current
ids = sorted({r['rule'] for r in map(json.loads, open('build/t.jsonl')) if r.get('rule', '').startswith('set@')})
c, d = over(f'@for "{ids[0]}"\nrule set d:reg, v\n| v == 0 => xor d, d\nend\n') if ids else ('no set rule traced', b'')
check('an overlay written for the current rule is not stale', ids and 'stale' not in c and '@unknown' not in c, c)
subprocess.run(['ports/python/fiat-py', '--dump-model', 'spikes/lexer-x64.fi', 'build/model'], check=True)
dumped = set(re.findall(r'^ *rule (\S+) ', open('build/model', encoding='latin-1').read(), re.M))
check('trace rule ids are the model dump identities (docs/MODEL.md)', ids and set(ids) <= dumped, f'{ids[:2]}')
sys.exit(bad)
