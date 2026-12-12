"""Shared command-line plumbing for `python3 -m fiat` and `fiat.genrun`.

Layer: port CLI. Rules nest 256 deep and each level is several Python frames,
so commands run on a thread with a large stack and a high recursion limit.
Diagnostics are printed as fiat0 prints them: 'fiat: ' and then the lines.
"""
from __future__ import annotations

import sys
import threading
from typing import Callable

from .tokens import FiatDie, FiatErrors


def report(e: Exception) -> int:
    """Print a FiatErrors or FiatDie as fiat0 does. The exit status, 1."""
    if isinstance(e, FiatErrors): sys.stderr.write('fiat: ' + ''.join(l + '\n' for l in e.lines))
    else: sys.stderr.write(f'fiat: {e}\n')
    return 1


def run_main(main: Callable[[list[str]], int]) -> None:
    """Run main(sys.argv) on a big-stack thread and exit with its status (70 if it raised)."""
    sys.setrecursionlimit(1 << 20)
    threading.stack_size(1 << 29)
    rc: list[int] = []
    t = threading.Thread(target=lambda: rc.append(main(sys.argv)))
    t.start(); t.join()
    sys.exit(rc[0] if rc else 70)
