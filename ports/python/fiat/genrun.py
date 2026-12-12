"""Runner for generated modules (docs/CODEGEN.md):
  fiat-py-gen --ext                      print the generated file's extension
  fiat-py-gen GEN.py --dump-model OUT    write the model GEN builds, as --dump-model would
  fiat-py-gen GEN.py OUT [ARG...]        assemble GEN with ARGs, as fiat0 IN OUT ARG... would

Layer: port L4 CLI. GEN is imported from its path, not from sys.path.
"""
from __future__ import annotations

import importlib.util
import sys

from .cli import report, run_main
from .tokens import FiatDie, FiatErrors


def main(argv: list[str]) -> int:
    if argv[1:] == ['--ext']:
        print('.py'); return 0
    if len(argv) < 3:
        sys.stderr.write(__doc__ + '\n'); return 2
    spec = importlib.util.spec_from_file_location('fiat_generated', argv[1])
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    try:
        if argv[2] == '--dump-model':
            from .model import render
            out, data = argv[3], render(*m.program()).encode('latin-1')
        else:
            out, data = argv[2], m.run(argv[3:])
    except (FiatErrors, FiatDie) as e:
        return report(e)
    with open(out, 'wb') as f: f.write(data)
    return 0


if __name__ == '__main__':
    run_main(main)
