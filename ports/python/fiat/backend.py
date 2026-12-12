"""Optional fast backend: run a fiat0-compatible executable instead of the Python engine.

Layer: port L2, opt-in. The default stays the pure-Python engine; nothing native
is loaded into this process. A backend is any command with fiat0's CLI contract
(`EXE [--with RULES.fi]... IN.fi OUT [ARG...]`), such as build/fiat0 or build/fiat
(the libfiat CLI). It runs as a subprocess, so a crash there cannot corrupt Python.

Differences from the native engine:
- `read` is not supported: the executable reads files itself.
- every failure raises FiatErrors with the executable's diagnostic lines; the
  executable does not say whether a failure was fatal (FiatDie) or not.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from typing import Iterable

from .tokens import FiatErrors


def assemble_with(exe: str, path: str, args: Iterable[str] = (), overlays: Iterable[str] = ()) -> bytes:
    """Assemble with the executable exe. Returns the image as bytes; raises FiatErrors."""
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, 'out')
        cmd = [exe]
        for o in overlays: cmd += ['--with', o]
        cmd += [path, out, *args]
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode == 0:
            with open(out, 'rb') as f: return f.read()
        text = r.stderr.decode('latin-1')
        if text.startswith('fiat: '): text = text[len('fiat: '):]
        lines = [l for l in text.split('\n') if l]
        raise FiatErrors(lines or [f'{exe}: exit {r.returncode}'])
