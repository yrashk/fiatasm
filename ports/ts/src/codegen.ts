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
import { unreachable } from './diag.ts';
import type { Where } from './diag.ts';
import type { Tok, Toks } from './tokens.ts';
import type { Body, Extra, Meaning, Node, Notes, Pattern, SLine } from './nodes.ts';
import { parseProgram } from './engine.ts';
import type { Program } from './engine.ts';
import type { Reader, Sym, World } from './world.ts';

const CHUNK = 1 << 16;

/** A latin-1 string as an ASCII TypeScript string literal. */
function lit(s: string): string {
  return JSON.stringify(s).replace(/[\x7f-\uffff]/g, (c) => '\\x' + c.charCodeAt(0).toString(16).padStart(2, '0'));
}

class Emitter {
  private readonly ix = new Map<Sym, number>();
  readonly files = new Map<string | null, number>();
  readonly pool = new Map<string, string>();   // a token's constructor call -> its shared constant

  constructor(w: World) {
    let i = 0;
    for (const s of w.syms.values()) this.ix.set(s, i++);
  }

  sym(s: Sym | null): string { return s === null ? '-1' : String(this.ix.get(s)); }

  where(w: Where): string {
    let f = this.files.get(w[0]);
    if (f === undefined) { f = this.files.size; this.files.set(w[0], f); }
    return `at(${f}, ${w[1]})`;
  }

  /** A token: a shared constant for each distinct word, operator, number or string. */
  tok(x: Tok): string {
    if (x.kind === 'grp') return `g(${x.toks.map((y) => this.tok(y)).join(', ')})`;
    const c = this.call(x);
    let v = this.pool.get(c);
    if (v === undefined) { v = '$' + this.pool.size.toString(36); this.pool.set(c, v); }
    return v;
  }

  private call(x: Exclude<Tok, { kind: 'grp' }>): string {
    switch (x.kind) {
      case 'id': return `${x.local ? 'l' : 'i'}(${this.sym(x.sym)})`;
      case 'op': return `o(${lit(x.op)})`;
      case 'num': return `n(${x.v}n)`;
      case 'pos': return `p(${x.v}n)`;
      case 'str': return `s(${lit(x.s)})`;
      default: return unreachable(x);
    }
  }

  toks(t: Toks): string { return '[' + t.map((x) => this.tok(x)).join(', ') + ']'; }

  pat(p: Pattern): string {
    return '[' + p.map((q) => `q(${q.lit ? 1 : 0}, ${this.tok(q.tok)}, ${this.sym(q.cap)}, ${this.sym(q.cls)})`).join(', ') + ']';
  }

  body(nodes: Body, ind: number): string {
    if (!nodes.length) return '[]';
    const sp = '  '.repeat(ind);
    return '[\n' + nodes.map((n) => `${sp}  ${this.node(n, ind + 1)},\n`).join('') + sp + ']';
  }

  meaning(m: Meaning): string {
    const pat = m.pat !== null ? this.pat(m.pat) : 'null';
    return `meaning(${this.where(m.at)}, ${pat}, [${m.lines.map((t) => this.toks(t)).join(', ')}])`;
  }

  /** Annotations (SPEC 13): token lists, each starting with `@`. Emitted only when there are some. */
  notes(ns: Notes): string { return '[' + ns.map((t) => this.toks(t)).join(', ') + ']'; }

  /** A shape line as built.ts's LineSpec: [gap/block symbol, lo, hi, exclusions, pattern]. */
  line(l: SLine): string {
    switch (l.kind) {
      case 'line': return `[-1, 0, 0, [], ${this.pat(l.pat)}]`;
      case 'block': return `[${this.sym(l.name)}, 0, -1, [], []]`;
      case 'gap': {
        const nots = l.nots.map((q) => (q.kind === 'has' ? `[${this.sym(q.name)}, null]` : `[-1, ${this.pat(q.pat)}]`));
        return `[${this.sym(l.name)}, ${l.lo}, ${l.hi}, [${nots.join(', ')}], []]`;
      }
      default: return unreachable(l);
    }
  }

  node(n: Node, ind: number): string {
    const w = this.where(n.at);
    switch (n.kind) {
      case 'stmt': return `stmt(${this.toks(n.toks)}, ${w})`;
      case 'if': return `if_(${this.toks(n.cond)}, ${this.body(n.then, ind)}, ${this.body(n.else, ind)}, ${w})`;
      case 'rule': {
        const arms = '[' + n.arms.map((m) => `[${this.toks(m.guard)}, ${this.body(m.body, ind + 1)}${m.notes.length ? ', ' + this.notes(m.notes) : ''}]`).join(', ') + ']';
        const means = n.means !== null ? this.meaning(n.means) : 'null';
        const tail = n.notes.length ? `, ${means}, ${this.notes(n.notes)}` : n.means !== null ? `, ${means}` : '';
        return `rule(${w}, ${this.pat(n.pat)}, ${arms}${tail})`;
      }
      case 'shape': {
        const notes = n.notes.length ? ', ' + this.notes(n.notes) : '';
        return `shape(${w}, [${n.lines.map((l) => this.line(l)).join(', ')}], ${this.toks(n.guard)}, ${this.body(n.body, ind)}${notes})`;
      }
      default: return unreachable(n);
    }
  }

  extra(e: Extra): string {
    return e.kind === 'means' ? this.meaning(e) : `decl(${lit(e.kind)}, ${this.toks(e.toks)}, ${this.where(e.at)})`;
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
export function emit(path: string, overlays: readonly string[], read: Reader): string {
  return emitProgram(parseProgram(path, [], overlays, read), path);
}

/** TypeScript source that builds a loaded program; src names it in the header comment. */
export function emitProgram({ world: w, top, over }: Program, src: string): string {
  const e = new Emitter(w);
  const [tdefs, texpr] = chunked('t', top.map((n) => e.node(n, 2)));
  const [odefs, oexpr] = chunked('o_', over.map((n) => e.node(n, 2)));
  const [xdefs, xexpr] = chunked('x', w.extras.map((x) => e.extra(x)));
  const syms = [...w.syms.values()];
  const ghosts: number[] = [], units: string[] = [];
  syms.forEach((s, i) => {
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

export const SYMS: readonly string[] = ${wrapped(syms.map((s) => lit(s.name)))};
export const GHOSTS: readonly number[] = ${wrapped(ghosts.map(String))};
export const UNITS: readonly (readonly [number, string])[] = ${wrapped(units)};
export const F: readonly (string | null)[] = ${wrapped(files)};

// b: a Builder (ports/ts/src/built.ts), typed structurally so the module needs no import.
export function build(b: Record<string, (...a: unknown[]) => unknown>): [unknown[], unknown[], unknown[]] {
  const { i, l, o, n, p, s, g, at, q, stmt, if_, meaning, rule, shape, decl } = b;
${constants(pool)}${tdefs}${odefs}${xdefs}  return [${texpr}, ${oexpr}, ${xexpr}];
}
`;
}
