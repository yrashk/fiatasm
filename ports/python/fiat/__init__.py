"""Fiat in Python: a pure-Python port of the Fiat engine (see docs/PORTS.md).

    import fiat
    image = fiat.assemble("prog.fi", args=[], overlays=["tuning.fi"])
    image = fiat.assemble("prog.fi", backend="build/fiat0")   # opt-in, runs the executable

Layer: port L0-L4. Output is byte-identical to build/fiat0; tests/run.py and
`make portcheck` are the gate. The API is fiat.engine (parse_program,
link_program, run_program); the parsed model (Rule, Arm, Pat, Shape, Node) is
in fiat.nodes and re-exported there.

Modules, by layer:
  tokens      L0  token kinds, Tok, Sym, Val tuples, errors, operator tables
  lexer       L0  one line to tokens
  nodes       L1  the model classes
  loader      L1  files to lines: include, use, annotations, meanings
  parser      L1  lines to nodes, rules and shapes
  world       L2  World (symbols and round state, built from the four mixins below) and Ctx
  evaluation  L2  names, ghosts, expressions, compiled postfix programs
  patterns    L2  match and inst
  shapes      L2  window, fit, apply_shape
  settle      L2  execute, apply, settle
  units       L2  `use` units
  engine      API parse_program, link_program, run_program, assemble
  model       L1  canonical dump and rule identity (docs/MODEL.md)
  codegen     L4  --emit-code; built: the Builder generated code calls; genrun: fiat-py-gen
  backend         opt-in fiat0-compatible executable; cli, __main__: the command line

Where fiat0's functions live (seed/fiat0.c -> this package):
  lex        lexer.lex
  load       loader.Loader.load
  parse      parser.Parser.parse (rules: _parse_rule, shapes: _parse_shape)
  match      patterns.Matcher.match
  inst       patterns.Matcher.inst
  eval       evaluation.Evaluator.evaluate (expr, atom, binary: _expr, _atom, _binary)
  window     shapes.ShapeFitter.window
  fit        shapes.ShapeFitter.fit
  apply      settle.Executor.apply (a shape's body: shapes.ShapeFitter.apply_shape)
  exec       settle.Executor.execute
  settle     settle.Executor.settle
  load_unit  units.load_unit
"""
from .backend import assemble_with
from .engine import Ctx, FiatDie, FiatErrors, World, assemble

__all__ = ['assemble', 'assemble_with', 'FiatDie', 'FiatErrors', 'World', 'Ctx']
