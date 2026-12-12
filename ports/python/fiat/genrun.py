"""Runner for generated modules (docs/CODEGEN.md):
  fiat-py-gen --ext                      print the generated file's extension
  fiat-py-gen GEN.py --dump-model OUT    write the model GEN builds, as --dump-model would
  fiat-py-gen GEN.py OUT [ARG...]        assemble GEN with ARGs, as fiat0 IN OUT ARG... would"""
import importlib.util, os, sys, threading
from .engine import FiatDie, FiatErrors


def main(argv):
    if argv[1:] == ['--ext']: print('.py'); return 0
    if len(argv) < 3: sys.stderr.write(__doc__ + '\n'); return 2
    spec = importlib.util.spec_from_file_location('fiat_generated', argv[1])
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    try:
        if argv[2] == '--dump-model':
            from .model import render
            out, data = argv[3], render(*m.program()).encode('latin-1')
        else:
            out, data = argv[2], m.run(argv[3:])
    except FiatErrors as e:
        sys.stderr.write('fiat: ' + ''.join(l + '\n' for l in e.lines)); return 1
    except FiatDie as e:
        sys.stderr.write(f'fiat: {e}\n'); return 1
    with open(out, 'wb') as f: f.write(data)
    return 0


if __name__ == '__main__':
    sys.setrecursionlimit(1 << 20)
    threading.stack_size(1 << 29)
    rc = []
    t = threading.Thread(target=lambda: rc.append(main(sys.argv)))
    t.start(); t.join()
    sys.exit(rc[0] if rc else 70)
