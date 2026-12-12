"""CLI with fiat0's contract: python3 -m fiat [--backend EXE] [--with RULES.fi]... IN.fi OUT [ARG...]
Writes OUT and exits 0, or prints 'fiat: ' and the diagnostics on stderr and exits 1.
--backend EXE runs the fiat0-compatible executable EXE instead of the Python engine.
--dump-model writes the canonical model (docs/MODEL.md) to OUT instead of assembling.
--emit-code writes a Python module that builds the model directly (docs/CODEGEN.md)."""
import os, sys, threading
from .engine import assemble, FiatDie, FiatErrors


def main(argv):
    a, overs, backend, model = 1, [], None, None
    while a + 1 < len(argv) and argv[a] in ('--with', '--backend', '--dump-model', '--emit-code'):
        if argv[a] in ('--dump-model', '--emit-code'): model = argv[a]; a += 1; continue
        if argv[a] == '--with': overs.append(argv[a + 1])
        else: backend = argv[a + 1]
        a += 2
    if len(argv) - a < 2:
        sys.stderr.write('usage: fiat [--backend EXE | --dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]\n'); return 2
    try:
        if model == '--dump-model':
            from .model import dump
            image = dump(argv[a], overs).encode('latin-1')
        elif model:
            from .codegen import emit
            image = emit(argv[a], overs).encode('ascii')
        else:
            image = assemble(argv[a], argv[a + 2:], overs, backend=backend)
    except FiatErrors as e:
        sys.stderr.write('fiat: ' + ''.join(l + '\n' for l in e.lines)); return 1
    except FiatDie as e:
        sys.stderr.write(f'fiat: {e}\n'); return 1
    try:
        with open(argv[a + 1], 'wb') as f:
            f.write(image)
        os.chmod(argv[a + 1], 0o755)
    except OSError:
        sys.stderr.write('fiat: cannot write output\n'); return 1
    return 0


if __name__ == '__main__':
    # Rules nest 256 deep and each level is several Python frames.
    sys.setrecursionlimit(1 << 20)
    threading.stack_size(1 << 29)
    rc = []
    t = threading.Thread(target=lambda: rc.append(main(sys.argv)))
    t.start(); t.join()
    sys.exit(rc[0] if rc else 70)
