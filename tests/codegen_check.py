#!/usr/bin/env python3
"""Generator oracle (docs/CODEGEN.md): `.fi` to host-language code must keep the model.

Usage: tests/codegen_check.py PORT...   e.g. ports/python/fiat-py ports/c/fiat-c
A port takes part when PORT-gen exists. For each source:
  PORT --emit-code SRC GEN            writes the generated code (extension from PORT-gen --ext);
  PORT-gen GEN --dump-model OUT       must equal fiat-py --dump-model SRC (the reference dump);
  PORT-gen GEN OUT ARG...             must equal fiat0's bytes for SRC ARG....
"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Source -> ARGs. linked.fi covers a unit, a source overlay, ghosts, args and awkward string bytes.
SOURCES = {'tests/model/kinds.fi': [], 'tests/model/linked.fi': ['xyz'],
           'src/fiat-x64.fi': [], 'src/fiat-a64.fi': [], 'src/fiat-rv64.fi': []}
FIAT0 = 'build/fiat0'
REF = 'ports/python/fiat-py'


def run(cmd):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True)


def read(p):
    with open(p, 'rb') as f: return f.read()


def main():
    ports = [p for p in sys.argv[1:] if os.path.exists(os.path.join(ROOT, p + '-gen'))]
    if not ports: print('codegen: no port has a generator'); return 1
    bad = total = 0
    with tempfile.TemporaryDirectory() as tmp:
        ref = {}
        for src in SOURCES:
            stem = os.path.join(tmp, src.replace('/', '_').replace('.', '_').replace('-', '_'))
            r1, r2 = run([REF, '--dump-model', src, stem + '.dump']), run([FIAT0, src, stem + '.bin'] + SOURCES[src])
            if r1.returncode or r2.returncode: print(f'FAIL {src}: reference did not build'); return 1
            ref[src] = (read(stem + '.dump'), read(stem + '.bin'))
        for port in ports:
            name = os.path.basename(port)
            ext = run([port + '-gen', '--ext']).stdout.decode().strip()
            for src in SOURCES:
                total += 1
                stem = os.path.join(tmp, name + '_' + src.replace('/', '_').replace('.', '_').replace('-', '_'))
                gen = stem + ext
                r = run([port, '--emit-code', src, gen])
                if r.returncode:
                    bad += 1; print(f'FAIL {name} {src}: --emit-code: {r.stderr.decode().strip()[:300]}'); continue
                r1, r2 = run([port + '-gen', gen, '--dump-model', stem + '.dump']), run([port + '-gen', gen, stem + '.bin'] + SOURCES[src])
                same_model = not r1.returncode and read(stem + '.dump') == ref[src][0]
                same_bytes = not r2.returncode and read(stem + '.bin') == ref[src][1]
                ok = same_model and same_bytes
                bad += not ok
                why = '' if ok else ' ' + (r1.stderr + r2.stderr).decode().strip()[:300]
                print(f"{'ok  ' if ok else 'FAIL'} {name} {src}: model {'same' if same_model else 'DIFFERS'}, "
                      f"bytes {'same' if same_bytes else 'DIFFER'}{why}")
    print(f'codegen: {total - bad}/{total} generated programs round-trip')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
