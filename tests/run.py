#!/usr/bin/env python3
"""usage: tests/run.py CMD...   e.g. tests/run.py build/fiat0  |  tests/run.py build/fiat-x64  |  tests/run.py qemu-aarch64-static build/fiat-a64
Pass build/fiat --session to use the resident BUILD protocol.
CMD IN OUT must write the image to OUT and exit 0, or exit nonzero with diagnostics on stderr."""
import sys, subprocess, tempfile, os
here = os.path.dirname(os.path.abspath(__file__)); cmd = sys.argv[1:] or [here + '/../build/fiat0']
text = [l for l in open(here + '/cases.txt').read().split('\n') if not l.startswith('# ')]
def assemble(path, output):
    if cmd[-1] == '--session':
        run = subprocess.run(cmd, input=f'BUILD {path}\n'.encode(), capture_output=True, check=True)
        header, _, payload = run.stdout.partition(b'\n')
        status, _, _, _, _, size = header.split()
        if len(payload) != int(size) or status not in (b'OK', b'ERR'):
            raise ValueError(f'invalid session reply {header!r}')
        return (payload.hex(), '') if status == b'OK' else (None, payload.decode())
    run = subprocess.run(cmd + [path, output], capture_output=True, text=True)
    if run.returncode == 0 and os.path.exists(output):
        with open(output, 'rb') as f:
            return f.read().hex(), run.stderr
    return None, run.stderr


bad = n = 0
for block in '\n'.join(text).split('\n=== ')[0:]:
    block = block.removeprefix('=== ')
    if not block.strip(): continue
    name, _, rest = block.partition('\n'); lines = rest.split('\n')
    k = next(i for i, l in enumerate(lines) if l.startswith('---'))
    src, mark, want = '\n'.join(lines[:k]) + '\n', lines[k][3:].strip(), ''.join(lines[k+1:]).replace(' ', '')
    with tempfile.TemporaryDirectory() as d:
        i, o = d + '/in.fi', d + '/out'
        cur_f, cur_lines = i, []
        for ln in src.splitlines():
            if ln.startswith('<<< '):
                open(cur_f, 'w').write('\n'.join(cur_lines) + '\n')
                cur_f, cur_lines = os.path.join(d, ln[4:].strip()), []
            else:
                cur_lines.append(ln)
        open(cur_f, 'w').write('\n'.join(cur_lines) + '\n')
        got, diag = assemble(i, o)
        n += 1
        if mark[:1] == '!': ok = got is None and mark[1:].strip() in diag and 'Traceback' not in diag
        elif mark[:1] == '*': ok = got is not None and got.startswith(mark[1:].replace(' ', ''))
        else: ok = got == want
        if not ok: bad += 1; print(f'FAIL {name}: want {mark or want!r} got {got!r} {diag.strip()[-200:]}')
print(f'{n - bad}/{n} pass'); sys.exit(bad > 0)
