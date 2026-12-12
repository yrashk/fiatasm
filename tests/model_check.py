#!/usr/bin/env python3
"""Canonical model dumps agree across ports, and rule identity is location-free.

usage: tests/model_check.py PORT...   (each PORT takes --dump-model IN OUT)

1. Every port's dump of src/fiat-{x64,a64,rv64}.fi and of the libraries with
   meanings (SPEC 15) equals the first port's.
2. Identity (SPEC 11, docs/MODEL.md): moving a rule or annotating it keeps its
   id; editing its pattern, guard or body changes it. Checked in every port.
"""
import os, re, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# every model form (tests/model/kinds.fi), then libraries with state and meanings
MEANT = ['tests/model/kinds.fi', 'tests/model/linked.fi', 'lib/x64.fi', 'lib/a64.fi', 'lib/rv64.fi', 'lib/lira-means.fi']

BASE = 'rule twice x\n| x > 0 => emit 1, x * 2\n| 1 => emit 1, 0\nend\ntwice 3\n'
SAME = {
    'moved': '\n\n; a comment\n\n' + BASE,
    'annotated': '@from "nowhere" 1.2\n' + BASE.replace('rule twice x\n', 'rule twice x\n@says "doubles"\n'),
    'respaced': BASE.replace('x * 2', 'x*2').replace('emit 1,', 'emit   1 ,'),
}
DIFF = {
    'body': BASE.replace('x * 2', 'x * 3'),
    'guard': BASE.replace('x > 0', 'x > 1'),
    'pattern': BASE.replace('rule twice x', 'rule twice x, y').replace('twice 3', 'twice 3, 4'),
}


def dump(port, src, out):
    r = subprocess.run([*port.split(), '--dump-model', src, out], capture_output=True, text=True, cwd=ROOT)
    if r.returncode:
        sys.exit(f'{port} --dump-model {src}: {r.stderr.strip()}')
    with open(out, encoding='latin-1') as f:
        return f.read()


def rule_id(text):
    m = re.search(r'^rule (\S+@[0-9a-f]{8}) ', text, re.M)
    if not m: sys.exit('no rule in dump:\n' + text)
    return m.group(1)


def main(ports):
    if not ports: sys.exit(__doc__)
    bad = 0
    with tempfile.TemporaryDirectory() as d:
        for src in [f'src/fiat-{t}.fi' for t in ('x64', 'a64', 'rv64')] + MEANT:
            ref = dump(ports[0], src, os.path.join(d, 'ref'))
            for p in ports[1:]:
                got = dump(p, src, os.path.join(d, 'got'))
                if got != ref:
                    a, b = ref.split('\n'), got.split('\n')
                    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
                    print(f'FAIL {p}: {src} dump differs at line {i + 1}:\n  {ports[0]}: {a[i:i+1]}\n  {p}: {b[i:i+1]}')
                    bad += 1
            print(f'model: {src} dumps agree across {len(ports)} ports')
        for p in ports:
            ids = {}
            for name, text in [('base', BASE), *SAME.items(), *DIFF.items()]:
                src = os.path.join(d, name + '.fi')
                with open(src, 'w') as f: f.write(text)
                ids[name] = rule_id(dump(p, src, os.path.join(d, name + '.out')))
            for name in SAME:
                if ids[name] != ids['base']:
                    print(f'FAIL {p}: {name} rule changed id {ids["base"]} -> {ids[name]}'); bad += 1
            for name in DIFF:
                if ids[name] == ids['base']:
                    print(f'FAIL {p}: {name} edit kept id {ids["base"]}'); bad += 1
            print(f'model: {p}: identity {ids["base"]} survives moves and annotations, changes on edits')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main(sys.argv[1:])
