// engine.ts – the TypeScript port of Fiat (docs/PORTS.md, #141): public entry points.
//
// Layer: port L0-L2 (SPEC 1-6, 10.2, 12) behind four functions: parseProgram (load and parse),
// linkProgram (overlays above the program, SPEC 12), runProgram (settle) and assemble (all three).
// Invariants: output is byte-identical to build/fiat0 (make portcheck); every value is a BigInt
// wrapped to signed 64 bits; Map iteration order never reaches output. Source and strings are
// latin-1 strings, one char per byte. Erasable TypeScript only, so Node runs it directly and
// `tsc -p ports/ts` typechecks it. No dependencies.
//
// Modules, in layer order, and where fiat0's functions went:
//   diag.ts     Where, FiatDie, FiatErrors, die
//   tokens.ts   Tok, sameTok, sameToks               fiat0 sameT
//   lexer.ts    lex                                  fiat0 lex
//   world.ts    Sym, Val, Session, World: decree, ghost cells, names (fiat0 sameV: sameVal)
//   nodes.ts    Stmt, If, Rule, Shape, Meaning, Decl
//   loader.ts   load, resolve                        fiat0 load
//   parser.ts   parse, parseShape, pattern           fiat0 parse
//   eval.ts     evaluate, commaItem                  fiat0 eval, atom, expr, item
//   patterns.ts match, inst, Caps                    fiat0 match, inst
//   shapes.ts   lineOf, fit, window                  fiat0 line_, fit, window
//   exec.ts     run, exec, stmt, apply, applyShape, seq  fiat0 exec, apply
//   settle.ts   settle                               fiat0 settle
//   units.ts    loadUnit                             fiat0 load_unit
//   query.ts    query, Trace (L3, docs/QUERY.md)     (no fiat0 counterpart)
//   ruledb.ts   build, probe (L3, docs/RULEDB.md)    (no fiat0 counterpart)
import { die, FiatErrors } from './diag.ts';
import { load } from './loader.ts';
import { parse } from './parser.ts';
import { settle } from './settle.ts';
import { Session, World } from './world.ts';
import type { Reader } from './world.ts';
import type { Node, Shape } from './nodes.ts';

export { FiatDie, FiatErrors } from './diag.ts';
export type { Where } from './diag.ts';
export type { Tok, Toks } from './tokens.ts';
export { Sym, Session, World } from './world.ts';
export type { Reader, Val } from './world.ts';
export { Rule, Shape, Meaning } from './nodes.ts';
export type { Arm, Body, Decl, Extra, If, Node, Not, Pat, Pattern, SLine, Stmt } from './nodes.ts';

/** A loaded, unlinked program. */
export interface Program { readonly world: World; readonly top: readonly Node[]; readonly over: readonly Node[] }

/** Load and parse a program and its overlays without running it (Python parse_program).
 * Units named by `use` are built while loading (SPEC 10.2). */
export function parseProgram(path: string, args: readonly string[], overlays: readonly string[], read: Reader): Program {
  const session = new Session(read);
  const world = new World(session);
  load(world, path, 0);
  const top: Node[] = [];
  parse(world, top, 0, false);
  session.args = args;
  session.loadingOverlay = true;
  const over: Node[] = [];
  for (const p of [...session.srcOvers, ...overlays]) {
    world.lines = [];
    load(world, p, 0);
    parse(world, over, 0, false);
  }
  session.loadingOverlay = false;
  return { world, top, over };
}

/** Parse Fiat source text under virtual filename `name` and return a Program with its nodes appended to `top`. */
export function appendSource(prog: Program, name: string, src: string): Program {
  const prev = prog.world.session.read;
  prog.world.session.read = (p: string): string | null => (p === name ? src : prev(p));
  const top: Node[] = [...prog.top];
  try {
    prog.world.lines = [];
    prog.world.meant.clear();
    prog.world.notes.clear();
    load(prog.world, name, 0);
    parse(prog.world, top, 0, false);
  } finally {
    prog.world.session.read = prev;
  }
  return { world: prog.world, top, over: prog.over };
}

/** Put overlay rules and shapes above the program's (SPEC 12). Returns the oldest overlay shape. */
export function linkProgram(w: World, over: readonly Node[]): Shape | null {
  for (const n of over) {
    switch (n.kind) {
      case 'rule': { const h = n.head; n.overlay = true; n.older = h.over; h.over = n; break; }
      case 'shape': n.older = w.overshapes; w.overshapes = n; break;
      default: die(n.at, 'an overlay holds only rules');
    }
  }
  let lastover = w.overshapes;
  while (lastover && lastover.older) lastover = lastover.older;
  return lastover;
}

/** Settle a linked program. The image; throws FiatErrors. */
export function runProgram(w: World, top: readonly Node[], lastover: Shape | null): Uint8Array {
  settle(w, top, lastover);
  if (w.errs.length) throw new FiatErrors(w.errs);
  return Uint8Array.from(w.out);
}

/** Assemble the file at path. Returns the image; throws FiatErrors or FiatDie. */
export function assemble(path: string, args: readonly string[], overlays: readonly string[], read: Reader): Uint8Array {
  const { world, top, over } = parseProgram(path, args, overlays, read);
  return runProgram(world, top, linkProgram(world, over));
}
