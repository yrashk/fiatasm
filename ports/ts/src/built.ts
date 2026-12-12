// built.ts – builders for generated models (codegen.ts): a program as TypeScript code, no parser.
//
// Layer: port L4, mirroring ports/python/fiat/built.py. A module written by
// `fiat-ts --emit-code IN GEN.ts` imports nothing; it exports the tables SYMS, GHOSTS, UNITS, F
// and build(b), which calls a Builder's token and node constructors to return the same top-level
// nodes, overlay nodes and extras that loading IN gives. program(gen, read) wraps that into
// a Program as parseProgram gives it before linking; run(gen, args, read) assembles it.
// Invariant: the Builder interns SYMS in order into a fresh World, so the symbol table, and with
// it every later lookup, is the one loading IN builds. Symbols in the module are indexes into
// SYMS; -1 stands for none.
import { Rule, Shape, Meaning, Session, World, linkProgram, runProgram } from './engine.ts';
import type { Body, Decl, Extra, Node, Not, Pat, Pattern, Program, Reader, SLine, Sym, Tok, Toks, Where } from './engine.ts';
import { NO_NOTES, capPat, litPat, stmt } from './nodes.ts';
import type { Notes } from './nodes.ts';

/** A generated module, as imported. */
export interface Generated {
  readonly SYMS: readonly string[];
  readonly GHOSTS: readonly number[];
  readonly UNITS: readonly (readonly [number, string])[];   // (symbol, bytes of its `use` unit, latin-1)
  readonly F: readonly (string | null)[];                    // file names, by index
  build(b: Builder): [Node[], Node[], Extra[]];
}

/** An exclusion as emitted: (has symbol or -1, pattern or null). */
type NotSpec = readonly [number, Pattern | null];
/** A shape line as emitted: (gap or block symbol or -1, lo, hi (-1: a block), exclusions, pattern). */
type LineSpec = readonly [number, number, number, readonly NotSpec[], Pattern];
/** A rule arm as emitted: guard, body and, when it has some, its annotations. */
type ArmSpec = readonly [Toks, Body, Notes?];

/** Constructors the generated build(b) calls. All are arrow fields, so the module can destructure them. */
export class Builder {
  readonly w: World;
  readonly y: readonly Sym[];   // the symbol table, in the original order
  readonly f: readonly (string | null)[];

  constructor(read: Reader, gen: Generated) {
    const w = new World(new Session(read));
    this.w = w;
    this.y = gen.SYMS.map((n) => w.intern(n));
    for (const i of gen.GHOSTS) this.y[i].ghost = true;
    for (const [i, b] of gen.UNITS) this.y[i].ubytes = b;
    this.f = gen.F;
  }

  private sym(i: number): Sym | null { return i < 0 ? null : this.y[i]; }
  private need(i: number): Sym {
    const s = this.sym(i);
    if (s === null) throw new Error('generated model: a symbol is missing');
    return s;
  }

  // tokens: word, local word, operator, number, position, string, group
  i = (s: number): Tok => ({ kind: 'id', sym: this.y[s], local: false });
  l = (s: number): Tok => ({ kind: 'id', sym: this.y[s], local: true });
  o = (s: string): Tok => ({ kind: 'op', op: s });
  n = (v: bigint): Tok => ({ kind: 'num', v });
  p = (v: bigint): Tok => ({ kind: 'pos', v });
  s = (s: string): Tok => ({ kind: 'str', s });
  g = (...g: Tok[]): Tok => ({ kind: 'grp', toks: g });
  /** where: file index and line. */
  at = (f: number, line: number): Where => [this.f[f], line];
  /** a pattern item: literal?, token, capture, class. */
  q = (lit: number, t: Tok, cap: number, cls: number): Pat => (lit ? litPat(t) : capPat(t, this.need(cap), this.sym(cls)));

  stmt = (t: Toks, w: Where): Node => stmt(t, w);
  if_ = (t: Toks, a: Body, b: Body, w: Where): Node => ({ kind: 'if', cond: t, then: a, else: b, at: w });
  meaning = (w: Where, pat: Pattern | null, lines: Toks[]): Meaning => new Meaning(w, pat, lines);
  /** arms: [guard, body] or [guard, body, notes]; notes: annotations, each token list from `@`. */
  rule = (w: Where, pat: Pattern, arms: readonly ArmSpec[], means: Meaning | null = null, notes: Notes = NO_NOTES): Node =>
    new Rule(w, pat, arms.map(([guard, body, an]) => ({ guard, body, notes: an ?? NO_NOTES })), means, notes);
  shape = (w: Where, lines: readonly LineSpec[], guard: Toks, body: Body, notes: Notes = NO_NOTES): Node =>
    new Shape(w, lines.map(([many, lo, hi, nots, pat]): SLine =>
      many < 0 ? { kind: 'line', pat }
        : hi < 0 ? { kind: 'block', name: this.need(many) }
          : { kind: 'gap', name: this.need(many), lo, hi, nots: nots.map(([has, p]): Not => (has >= 0 ? { kind: 'has', name: this.need(has) } : { kind: 'pat', pat: p ?? [] })) }), guard, body, notes);
  decl = (kind: string, t: Toks, w: Where): Decl => {
    if (kind !== 'state' && kind !== 'slice') throw new Error(`generated model: bad declaration ${kind}`);
    return { kind, toks: t, at: w };
  };
}

/** The model a generated module builds, as parseProgram gives it before linking. */
export function program(gen: Generated, read: Reader): Program {
  const b = new Builder(read, gen);
  const [top, over, extras] = gen.build(b);
  b.w.extras = extras;
  return { world: b.w, top, over };
}

/** Assemble a generated program with ARGs (as fiat0's ARG...): the image; throws FiatErrors or FiatDie. */
export function run(gen: Generated, args: readonly string[], read: Reader): Uint8Array {
  const { world, top, over } = program(gen, read);
  world.session.args = args;
  return runProgram(world, top, linkProgram(world, over));
}
