"""Fiat in Python: a pure-Python port of the Fiat engine (see docs/PORTS.md).

    import fiat
    image = fiat.assemble("prog.fi", args=[], overlays=["tuning.fi"])

Layer: port L0-L2. Output is byte-identical to build/fiat0; tests/run.py and
`make portcheck` are the gate. The parsed model (Rule, Arm, Pat, Shape, Node)
lives in fiat.engine.
"""
from .engine import assemble, FiatDie, FiatErrors, World, Ctx

__all__ = ['assemble', 'FiatDie', 'FiatErrors', 'World', 'Ctx']
