"""Fiat in Python: a pure-Python port of the Fiat engine (see docs/PORTS.md).

    import fiat
    image = fiat.assemble("prog.fi", args=[], overlays=["tuning.fi"])
    image = fiat.assemble("prog.fi", backend="build/fiat0")   # opt-in, runs the executable

Layer: port L0-L2. Output is byte-identical to build/fiat0; tests/run.py and
`make portcheck` are the gate. The parsed model (Rule, Arm, Pat, Shape, Node)
lives in fiat.engine.
"""
from .engine import assemble, FiatDie, FiatErrors, World, Ctx
from .backend import assemble_with

__all__ = ['assemble', 'assemble_with', 'FiatDie', 'FiatErrors', 'World', 'Ctx']
