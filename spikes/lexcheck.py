import re, sys, subprocess, glob, tempfile
LEX = re.compile(r'''(?P<ws>[ \t\r]+|;.*)|(?P<num>0[xX][0-9a-fA-F_]+|0[bB][01_]+|[0-9][0-9_]*)
|(?P<id>[A-Za-z_.][A-Za-z0-9_.]*)|(?P<str>"[^"]*")|(?P<chr>'[^']')
|(?P<op>=>|<<|>>|==|!=|<=|>=|[-+*/%&|^~!<>=()\[\],:$@#{}?])''', re.X)
def ref(p):
    h, n = 0xcbf29ce484222325, 0
    for l in open(p, encoding='latin-1'):   # Fiat lexes bytes: one char per byte
        i = 0
        l = l.rstrip('\n')
        while i < len(l):
            m = LEX.match(l, i); i = m.end()
            if m.lastgroup == 'ws': continue
            n += 1
            for b in m.group().encode('latin-1') + b'\n': h = ((h ^ b) * 0x100000001b3) % 2**64
    return f'{h:016x} {n:016x}'
bad = 0
for p in sorted(glob.glob('**/*.fi', recursive=True)):
    if p.startswith("build/"):  # generated scratch files can change during parallel checks
        continue
    a = subprocess.run(['build/lexer-x64', p], capture_output=True, text=True).stdout.strip()
    b = subprocess.run(['qemu-aarch64-static', 'build/lexer-a64', p], capture_output=True, text=True).stdout.strip()
    expected = ref(p)
    ok = expected == a == b; bad += not ok
    print('ok ' if ok else 'BAD', p, expected, a if not ok else '', b if not ok else '')
# A failed read or an oversized source must never produce a partial hash.
with tempfile.NamedTemporaryFile() as src:
    for size in (4 << 20, (4 << 20) + 1):
        src.seek(0)
        src.write(b' ' * size)
        src.flush()
        for cmd in (['build/lexer-x64'], ['qemu-aarch64-static', 'build/lexer-a64']):
            run = subprocess.run([*cmd, src.name], capture_output=True)
            if size == 4 << 20:
                assert run.returncode == 0 and run.stdout.strip() == b'cbf29ce484222325 0000000000000000'
            else:
                assert run.returncode == 1 and not run.stdout
        src.truncate(0)
sys.exit(bad)
