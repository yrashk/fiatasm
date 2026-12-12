// built.ts – builders for generated models (codegen.ts): a program as TypeScript code, no parser.
//
// Layer: port L4, mirroring ports/python/fiat/built.py. A module written by
// `fiat-ts --emit-code IN GEN.ts` imports nothing; it exports the tables SYMS, GHOSTS, UNITS, F
// and build(b), which calls a Builder's token and node constructors to return the same top-level
// nodes, overlay nodes and extras that loading IN gives. program(gen, read) wraps that into
// (world, top, over) as parseProgram gives it before linking; run(gen, args, read) assembles it.
// Invariant: the Builder interns SYMS in order into a fresh World, so the symbol table, and with
// it every later lookup, is the one loading IN builds. Symbols in the module are indexes into
// SYMS; -1 stands for none.
import { NUM, STR, ID, OP, POS, GRP, STMT, IF, RULE, SHAPE, World, Ctx, Node, Rule, Shape, Meaning, Decl, linkProgram, runProgram } from './engine.ts';
import type { Tok, Pat, Arm, SLine, Not, Sym, Where, Reader } from './engine.ts';

/** A generated module, as imported. */
export interface Generated {
  readonly SYMS: readonly string[];
  readonly GHOSTS: readonly number[];
  readonly UNITS: readonly (readonly [number, string])[];   // (symbol, bytes of its `use` unit, latin-1)
  readonly F: readonly (string | null)[];                    // file names, by index
  build(b: Builder): [Node[], Node[], (Decl | Meaning)[]];
}

type NotSpec = [number, Pat[] | null];
type LineSpec = [number, number, number, NotSpec[], Pat[]];

/** Constructors the generated build(b) calls. All are arrow fields, so the module can destructure them. */
export class Builder {
  readonly w: World;
  readonly y: Sym[];   // the symbol table, in the original order
  readonly f: readonly (string | null)[];

  constructor(read: Reader, gen: Generated) {
    this.w = new World(new Ctx(read));
    this.y = gen.SYMS.map((n) => this.w.sy(n));
    for (const i of gen.GHOSTS) this.y[i].ghost = true;
    for (const [i, b] of gen.UNITS) this.y[i].ubytes = b;
    this.f = gen.F;
  }

  private sym(i: number): Sym | null { return i < 0 ? null : this.y[i]; }

  // tokens: word, local word, operator, number, position, string, group
  i = (s: number): Tok => ({ k: ID, s: this.y[s], local: false });
  l = (s: number): Tok => ({ k: ID, s: this.y[s], local: true });
  o = (s: string): Tok => ({ k: OP, s });
  n = (v: bigint): Tok => ({ k: NUM, v });
  p = (v: bigint): Tok => ({ k: POS, v });
  s = (s: string): Tok => ({ k: STR, s });
  g = (...g: Tok[]): Tok => ({ k: GRP, g });
  /** where: file index and line. */
  at = (f: number, line: number): Where => [this.f[f], line];
  /** a pattern item: literal?, token, capture, class. */
  q = (lit: number, t: Tok, cap: number, cls: number): Pat => ({ lit: lit !== 0, t, cap: this.sym(cap), cls: this.sym(cls) });

  stmt = (t: Tok[], w: Where): Node => new Node(STMT, t, w);
  if_ = (t: Tok[], a: Node[], b: Node[], w: Where): Node => {
    const n = new Node(IF, t, w); n.a = a; n.b = b;
    return n;
  };
  meaning = (w: Where, pat: Pat[] | null, lines: Tok[][]): Meaning => {
    const m = new Meaning(w); m.pat = pat; m.lines = lines;
    return m;
  };
  rule = (w: Where, pat: Pat[], arms: [Tok[], Node[]][], means: Meaning | null = null): Node => {
    const n = new Node(RULE, [], w), r = (n.r = new Rule(w));
    r.pat = pat;
    r.arms = arms.map(([guard, body]): Arm => ({ guard, body }));
    r.means = means;
    return n;
  };
  shape = (w: Where, lines: LineSpec[], guard: Tok[], body: Node[]): Node => {
    const n = new Node(SHAPE, [], w), s = (n.sh = new Shape(w));
    s.l = lines.map(([many, lo, hi, nots, pat]): SLine => ({
      many: this.sym(many), lo, hi, pat,
      nots: nots.map(([has, p]): Not => ({ has: this.sym(has), pat: p ?? [] })),
    }));
    s.guard = guard; s.body = body;
    return n;
  };
  decl = (kind: string, t: Tok[], w: Where): Decl => new Decl(kind, t, w);
}

/** The model a generated module builds: (world, top-level nodes, overlay nodes), before linking. */
export function program(gen: Generated, read: Reader): [World, Node[], Node[]] {
  const b = new Builder(read, gen);
  const [top, over, extras] = gen.build(b);
  b.w.extras = extras;
  return [b.w, top, over];
}

/** Assemble a generated program with ARGs (as fiat0's ARG...): the image; throws FiatErrors or FiatDie. */
export function run(gen: Generated, args: string[], read: Reader): Uint8Array {
  const [w, top, over] = program(gen, read);
  w.ctx.args = args;
  return runProgram(w, top, linkProgram(w, over));
}
