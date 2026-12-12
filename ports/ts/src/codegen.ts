// codegen.ts – emit a loaded program as TypeScript that builds its model (built.ts).
//
// Layer: port L4, mirroring ports/python/fiat/codegen.py (docs/CODEGEN.md). `fiat-ts --emit-code
// IN GEN.ts` writes a module with no imports: tables SYMS, GHOSTS, UNITS, F and build(b), which
// returns the top-level nodes, overlay nodes and extras (meanings, state/slice declarations) that
// loading IN gives, without lexing or parsing. Since it imports nothing, it runs from any directory;
// program(gen, read) and run(gen, args, read) in built.ts supply the engine.
// Each distinct word, operator, number or string token is one shared constant ($0, $1, ...): the
// engine never mutates a token (inst shares them too), and it halves Node's type-stripping time.
// Invariants: output is pure ASCII and depends only on the loaded model (no paths of this checkout,
// no Map order beyond the symbol table's insertion order, which loading fixes). Node lists are
// split into closures of about CHUNK characters each, so V8 never compiles one huge function.
// Oracles (tests/codegen_check.py): the built model dumps as the source does, and assembles the same.
import { NUM, ID, OP, POS, GRP, STMT, IF, RULE, Decl, parseProgram } from './engine.ts';
import type { Tok, Pat, Node, Meaning, Sym, Where, World, Reader } from './engine.ts';

const CHUNK = 1 << 16;

/** A latin-1 string as an ASCII TypeScript string literal. */
function lit(s: string): string {
  return JSON.stringify(s).replace(/[\x7f-￿]/g, (c) => '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0'));
}

class Emitter {
  private readonly ix = new Map<Sym, number>();
  readonly files = new Map<string | null, number>();
  readonly pool = new Map<string, string>();   // a token's constructor call -> its shared constant

  constructor(w: World) {
    let i = 0;
    for (const s of w.tab.values()) this.ix.set(s, i++);
  }

  sym(s: Sym | null): string { return s === null ? '-1' : String(this.ix.get(s)!); }

  where(w: Where): string {
    let f = this.files.get(w[0]);
    if (f === undefined) { f = this.files.size; this.files.set(w[0], f); }
    return `at(${f}, ${w[1]})`;
  }

  /** A token: a shared constant for each distinct word, operator, number or string. */
  tok(x: Tok): string {
    if (x.k === GRP) return `g(${x.g.map((y) => this.tok(y)).join(', ')})`;
    const c = this.call(x);
    let v = this.pool.get(c);
    if (v === undefined) { v = '$' + this.pool.size.toString(36); this.pool.set(c, v); }
    return v;
  }

  private call(x: Exclude<Tok, { k: 5 }>): string {
    switch (x.k) {
      case ID: return `${x.local ? 'l' : 'i'}(${this.sym(x.s)})`;
      case OP: return `o(${lit(x.s)})`;
      case NUM: return `n(${x.v}n)`;
      case POS: return `p(${x.v}n)`;
      default: return `s(${lit(x.s)})`;
    }
  }

  toks(t: Tok[]): string { return '[' + t.map((x) => this.tok(x)).join(', ') + ']'; }

  pat(p: Pat[]): string {
    return '[' + p.map((q) => `q(${q.lit ? 1 : 0}, ${this.tok(q.t)}, ${this.sym(q.cap)}, ${this.sym(q.cls)})`).join(', ') + ']';
  }

  body(nodes: Node[], ind: number): string {
    if (!nodes.length) return '[]';
    const sp = '  '.repeat(ind);
    return '[\n' + nodes.map((n) => `${sp}  ${this.node(n, ind + 1)},\n`).join('') + sp + ']';
  }

  meaning(m: Meaning): string {
    const pat = m.pat !== null ? this.pat(m.pat) : 'null';
    return `meaning(${this.where(m.w)}, ${pat}, [${m.lines.map((t) => this.toks(t)).join(', ')}])`;
  }

  node(n: Node, ind: number): string {
    const w = this.where(n.w);
    if (n.k === STMT) return `stmt(${this.toks(n.t)}, ${w})`;
    if (n.k === IF) return `if_(${this.toks(n.t)}, ${this.body(n.a, ind)}, ${this.body(n.b, ind)}, ${w})`;
    if (n.k === RULE) {
      const r = n.r!;
      const arms = '[' + r.arms.map((m) => `[${this.toks(m.guard)}, ${this.body(m.body, ind + 1)}]`).join(', ') + ']';
      const means = r.means !== null ? `, ${this.meaning(r.means)}` : '';
      return `rule(${w}, ${this.pat(r.pat)}, ${arms}${means})`;
    }
    const s = n.sh!;
    const lines = s.l.map((l) => {
      const nots = '[' + l.nots.map((q) => `[${this.sym(q.has)}, ${q.has === null ? this.pat(q.pat) : 'null'}]`).join(', ') + ']';
      return `[${this.sym(l.many)}, ${l.lo}, ${l.hi}, ${nots}, ${this.pat(l.pat)}]`;
    });
    return `shape(${w}, [${lines.join(', ')}], ${this.toks(s.guard)}, ${this.body(s.body, ind)})`;
  }

  extra(e: Decl | Meaning): string {
    return e instanceof Decl ? `decl(${lit(e.kind)}, ${this.toks(e.t)}, ${this.where(e.w)})` : this.meaning(e);
  }
}

/** Items as closures of about CHUNK characters: [closure definitions, the expression joining them]. */
function chunked(name: string, items: string[]): [string, string] {
  if (!items.length) return ['', '[]'];
  const defs: string[] = [], calls: string[] = [];
  let cur: string[] = [], size = 0;
  const flush = (): void => {
    const f = `${name}${calls.length}`;
    defs.push(`  const ${f} = () => [\n${cur.map((x) => `    ${x},\n`).join('')}  ];\n`);
    calls.push(`...${f}()`);
    cur = []; size = 0;
  };
  for (const x of items) {
    cur.push(x); size += x.length;
    if (size >= CHUNK) flush();
  }
  if (cur.length) flush();
  return [defs.join(''), `[${calls.join(', ')}]`];
}

/** A comma-separated list wrapped at about 100 columns. */
function wrapped(items: string[]): string {
  if (!items.length) return '[]';
  const lines: string[] = [];
  let cur = '';
  for (const x of items) {
    if (cur && cur.length + x.length > 98) { lines.push(cur); cur = ''; }
    cur += x + ', ';
  }
  lines.push(cur);
  return '[\n' + lines.map((l) => '  ' + l.trimEnd() + '\n').join('') + ']';
}

/** One `const` statement declaring the shared tokens, wrapped like wrapped(). */
function constants(decls: string[]): string {
  if (!decls.length) return '';
  const w = wrapped(decls);
  return '  const ' + w.slice(4, -3).replace(/\n {2}/g, '\n    ') + ';\n';
}

/** TypeScript source that builds the model of the program at path and its overlays. */
export function emit(path: string, overlays: string[], read: Reader): string {
  const [w, top, over] = parseProgram(path, [], overlays, read);
  return emitWorld(w, top, over, path);
}

export function emitWorld(w: World, top: Node[], over: Node[], src: string): string {
  const e = new Emitter(w);
  const [tdefs, texpr] = chunked('t', top.map((n) => e.node(n, 2)));
  const [odefs, oexpr] = chunked('o_', over.map((n) => e.node(n, 2)));
  const [xdefs, xexpr] = chunked('x', w.extras.map((x) => e.extra(x)));
  const syms = [...w.tab.keys()];
  const ghosts: number[] = [], units: string[] = [];
  syms.forEach((name, i) => {
    const s = w.tab.get(name)!;
    if (s.ghost) ghosts.push(i);
    if (s.ubytes !== null) units.push(`[${i}, ${lit(s.ubytes)}]`);
  });
  const pool = [...e.pool].map(([c, v]) => `${v} = ${c}`);
  const files = [...e.files.keys()].map((f) => (f === null ? 'null' : lit(f)));
  return `// The model of ${lit(src).slice(1, -1)}, generated by \`fiat-ts --emit-code\`. Do not edit.
//
// build(b) -> [top-level nodes, overlay nodes, extras], as loading the source gives them, built
// with b, a Builder from ports/ts/src/built.ts. This module imports nothing: program(gen, read)
// and run(gen, args, read) in built.ts take it as gen. Symbols are indexes into SYMS, -1 none.

export const SYMS: readonly string[] = ${wrapped(syms.map(lit))};
export const GHOSTS: readonly number[] = ${wrapped(ghosts.map(String))};
export const UNITS: readonly (readonly [number, string])[] = ${wrapped(units)};
export const F: readonly (string | null)[] = ${wrapped(files)};

// b: a Builder (ports/ts/src/built.ts); untyped here so the module needs no import.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function build(b: any): [unknown[], unknown[], unknown[]] {
  const { i, l, o, n, p, s, g, at, q, stmt, if_, meaning, rule, shape, decl } = b;
${constants(pool)}${tdefs}${odefs}${xdefs}  return [${texpr}, ${oexpr}, ${xexpr}];
}
`;
}
