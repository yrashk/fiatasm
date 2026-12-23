"""CLI with fiat0's contract: python3 -m fiat [--backend EXE] [--with RULES.fi]... IN.fi OUT [ARG...]

Layer: port CLI. Writes OUT and exits 0, or prints 'fiat: ' and the diagnostics
on stderr and exits 1.
--backend EXE runs the fiat0-compatible executable EXE instead of the Python engine.
--dump-model writes the canonical model (docs/MODEL.md) to OUT instead of assembling.
--emit-code writes a Python module that builds the model directly (docs/CODEGEN.md).
--rule-db writes the rule database (docs/RULEDB.md) of the library IN.fi to OUT.
--emit-encoder writes a Python encoder module (docs/ENCODERS.md) generated from the rule database IN.
--query Q writes the answer to query Q (docs/QUERY.md) to OUT instead of assembling.
--meanings LIB[,LIB...] answers simulation and SMT requests on stdin (docs/SIMULATE.md).
"""
from __future__ import annotations

import os
import sys

from .cli import report, run_main
from .engine import assemble
from .tokens import FiatDie, FiatErrors

USAGE = 'usage: fiat [--backend EXE | --dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]\n'


def main(argv: list[str]) -> int:
    if len(argv) > 1 and argv[1] == "--eval-meaning":
        from .function import main as evaluate
        return evaluate(argv[2:])
    if len(argv) > 1 and argv[1] == '--meanings':
        from .simulate import main as meanings_main
        return meanings_main(argv[2:])
    a, overlays, backend, mode, q = 1, [], None, None, None
    while a + 1 < len(argv) and argv[a] in ('--with', '--backend', '--dump-model', '--emit-code', '--rule-db', '--emit-encoder', '--query'):
        if argv[a] in ('--dump-model', '--emit-code', '--rule-db', '--emit-encoder'):
            mode = argv[a]; a += 1; continue
        if argv[a] == '--with': overlays.append(argv[a + 1])
        elif argv[a] == '--query': q = argv[a + 1]
        else: backend = argv[a + 1]
        a += 2
    if len(argv) - a < 2:
        sys.stderr.write(USAGE); return 2
    src, out = argv[a], argv[a + 1]
    try:
        if q is not None:
            from .query import query
            image = query(src, q, argv[a + 2:], overlays).encode('latin-1')
        elif mode == '--dump-model':
            from .model import dump
            image = dump(src, overlays).encode('latin-1')
        elif mode == '--emit-encoder':
            from .encoder import emit as emit_encoder
            with open(src, encoding='latin-1') as f:
                image = emit_encoder(f.read(), os.path.basename(src)).encode('latin-1')
        elif mode == '--rule-db':
            from .ruledb import build
            image = build(src).encode('latin-1')
        elif mode == '--emit-code':
            from .codegen import emit
            image = emit(src, overlays).encode('ascii')
        else:
            image = assemble(src, argv[a + 2:], overlays, backend=backend)
    except (FiatErrors, FiatDie) as e:
        return report(e)
    try:
        with open(out, 'wb') as f:
            f.write(image)
        os.chmod(out, 0o755)
    except OSError:
        sys.stderr.write('fiat: cannot write output\n'); return 1
    return 0


if __name__ == '__main__':
    run_main(main)
