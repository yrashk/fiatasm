// query.ts – L3 queries (docs/QUERY.md): what a program's rules do, as canonical text.
//
// Layer: port L3, over the engine (L2) and the model dump (L1); mirrors ports/python/fiat/query.py.
// Every port answers the same query with the same text; tests/query_check.py compares them on
// shared goldens. Queries:
//   encode TEXT     TEXT appended as a new last line of the program: its bytes and expansion tree
//   line FILE:LINE  the expansion trees of the top-level statements at FILE:LINE
//   rules HEAD      the rules for HEAD in the order apply() tries them
//   class NAME      the rules with a capture of class NAME, in model order
//   show ID         the model of the rules and shapes whose identity is ID
//   means ID        the meanings of the rules and standalone meanings with identity ID, as trees
//   notes @WORD     the rules and shapes annotated @WORD, with those annotations
// Recording: a Trace is the World's `trace` (world.ts Tracer) on the one world that answers the
// query; exec(), applyShape() and apply() call it only when it is not null, so a normal build pays
// one null check per statement, shape and rule application. Trees are the final round's: roots
// (frames pushed with an empty stack) are reset when a new round starts. Tokens, rule and shape
// identities and `show` come from model.ts.
import { die } from './diag.ts';
import type { Where } from './diag.ts';
import type { Toks } from './tokens.ts';
import { headSym } from './nodes.ts';
import type { Arm, Meaning, Node, Notes, Pattern, Rule, Shape } from './nodes.ts';
import { PREC } from './eval.ts';
import { linkProgram, parseProgram, runProgram } from './engine.ts';
import { below, first } from './exec.ts';
import { digest, node as modelNode, noteLines, pattern, quote, ruleId, shapeId, toks, where as whereText } from './model.ts';
import type { Reader, Tracer, World } from './world.ts';

export const VERSION = 'fiat-query 1';

/** One statement or shape application in the expansion tree. */
export class Frame {
  shape: Shape | null = null;
  covers = 0;
  toks: Toks = [];
  readonly at: bigint;
  readonly out0: number;
  out1: number;
  rule: Rule | null = null;
  arm = -1;
  readonly kids: Frame[] = [];
  where: Where | null = null;   // a root's top-level statement
  constructor(at: bigint, out0: number) { this.at = at; this.out0 = out0; this.out1 = out0; }
}

/** Records the expansion tree of the round that runs, keeping the last round's roots. */
export class Trace implements Tracer {
  private readonly stack: Frame[] = [];
  roots: Frame[] = [];
  private round = -1;

  private push(w: World): Frame {
    const f = new Frame(w.pos, w.out.length);
    const top = this.stack.at(-1);
    if (top) top.kids.push(f);
    else {
      if (w.round !== this.round) { this.round = w.round; this.roots = []; }
      f.where = w.at;
      this.roots.push(f);
    }
    this.stack.push(f);
    return f;
  }

  stmt(w: World, t: Toks): void { this.push(w).toks = t; }

  shape(w: World, s: Shape, covers: number): void {
    const f = this.push(w);
    f.shape = s; f.covers = covers;
  }

  pop(w: World): void {
    const f = this.stack.pop();
    if (f) f.out1 = w.out.length;
  }

  rule(r: Rule, k: number): void {
    const f = this.stack.at(-1);
    if (f) { f.rule = r; f.arm = k; }
  }
}

const hex64 = (x: bigint): string => '0x' + BigInt.asUintN(64, x).toString(16);

function frameLines(f: Frame, ind: number, out: string[]): void {
  const sp = '  '.repeat(ind);
  const at = `${hex64(f.at)} +${f.out1 - f.out0}`;
  if (f.shape !== null) {
    out.push(`${sp}shape ${shapeId(f.shape)} ${at} covers ${f.covers}`);
    for (const k of f.kids) frameLines(k, ind + 1, out);
    return;
  }
  out.push(`${sp}stmt ${at} ${toks(f.toks)}`.replace(/ +$/, ''));
  if (f.rule !== null) {
    out.push(`${sp}  rule ${ruleId(f.rule)} arm ${f.arm}`);
    for (const k of f.kids) frameLines(k, ind + 2, out);
  } else for (const k of f.kids) frameLines(k, ind + 1, out);
}

/** The selected roots' bytes, then their trees. */
function trees(roots: readonly Frame[], image: Uint8Array, out: string[]): void {
  const b: string[] = [];
  for (const f of roots)
    for (let i = f.out0; i < f.out1; i++) b.push(image[i].toString(16).padStart(2, '0'));
  out.push(b.length ? 'bytes ' + b.join(' ') : 'bytes');
  for (const f of roots) frameLines(f, 0, out);
}

/** Every rule and shape node, nested ones included, in model order. */
export function* walk(nodes: readonly Node[]): Generator<Rule | Shape> {
  for (const n of nodes) {
    if (n.kind === 'rule' || n.kind === 'shape') yield n;
    else if (n.kind === 'if') { yield* walk(n.then); yield* walk(n.else); }
  }
}

const UNARY: ReadonlyMap<string, string> = new Map([['-', 'neg'], ['~', 'not'], ['!', 'lnot']]);

/** A meaning statement (SPEC 15) as a fully bracketed tree; expressions by SPEC 4 precedence. */
class MeaningTree {
  private i = 0;
  private readonly t: Toks;
  private readonly at: Where;
  constructor(t: Toks, at: Where) { this.t = t; this.at = at; }

  bad(): never { die(this.at, 'not a meaning statement: ' + toks(this.t)); }

  private op(o: string): boolean {
    const x = this.t[this.i];
    if (x !== undefined && x.kind === 'op' && x.op === o) { this.i++; return true; }
    return false;
  }
  private need(o: string): void { if (!this.op(o)) this.bad(); }
  private end(s: string): string { if (this.i !== this.t.length) this.bad(); return s; }

  /** Comma-separated expressions after '(' up to its ')'. */
  private args(): string[] {
    const a: string[] = [];
    if (this.op(')')) return a;
    for (;;) {
      a.push(this.expr(1));
      if (this.op(')')) return a;
      this.need(',');
    }
  }
  private atom(): string {
    const x = this.t[this.i++];
    if (x === undefined) this.bad();
    switch (x.kind) {
      case 'num': return BigInt.asIntN(64, x.v).toString();
      case 'str': return quote(x.s);
      case 'op': {
        if (x.op === '(') { const e = this.expr(1); this.need(')'); return e; }
        const u = UNARY.get(x.op);
        if (u !== undefined) return `(${u} ${this.atom()})`;
        if (x.op === '$') return '$';
        return this.bad();
      }
      case 'id': {
        const n = x.sym.name;
        if (this.op('(')) return '(' + [n, ...this.args()].join(' ') + ')';
        if (this.op('[')) { const e = this.expr(1); this.need(']'); return `(index ${n} ${e})`; }
        return n;
      }
      default: return this.bad();
    }
  }
  private expr(lv: number): string {
    let a = this.atom();
    for (;;) {
      const x = this.t[this.i];
      const p = x !== undefined && x.kind === 'op' ? PREC.get(x.op) ?? 0 : 0;
      if (!p || p < lv || x === undefined || x.kind !== 'op') break;
      this.i++;
      a = `(${x.op} ${a} ${this.expr(p + 1)})`;
    }
    return a;
  }
  /** One statement, without its if/else/end structure. */
  stmt(): string {
    const t = this.t;
    if (!t.length || t[0].kind !== 'id') this.bad();
    const h = t[0].kind === 'id' ? t[0].sym.name : '';
    this.i = 1;
    if (h === 'if') return this.end('if ' + this.expr(1));
    if (h === 'else' || h === 'end') return this.end(h);
    if (h === 'trap') {
      const s = t[1];
      if (t.length !== 2 || s.kind !== 'str') this.bad();
      return 'trap ' + quote(s.s);
    }
    if (h === 'store' && this.op('(')) {
      const a = this.args();
      if (a.length !== 3) this.bad();
      return this.end('store ' + a.join(' '));
    }
    let dest = h;
    if (this.op('[')) { const e = this.expr(1); this.need(']'); dest = `(index ${h} ${e})`; }
    this.need('=');
    const e = this.expr(1);
    return this.end(dest === 'pc' ? `pc ${e}` : `set ${dest} ${e}`);
  }
}

/** A meaning's statements as trees, two spaces per level under its header. */
function meansLines(m: Meaning, out: string[]): void {
  let d = 1;
  for (const t of m.lines) {
    const x = new MeaningTree(t, m.at);
    const s = x.stmt();
    if (s === 'else' || s === 'end') d--;
    if (d < 1) x.bad();
    out.push('  '.repeat(d) + s);
    if (s.startsWith('if ') || s === 'else') d++;
  }
  if (d !== 1) die(m.at, 'means without end');
}

/** A standalone meaning's identity: its head and the digest of its pattern line. */
function meansId(p: Pattern): string {
  return `${headSym(p).name}@${digest(['  pat ' + pattern(p)])}`;
}

/** Run the program with a Trace on its world: the trace and the image. */
function traced(path: string, args: readonly string[], overlays: readonly string[], read: Reader): [Trace, Uint8Array] {
  const { world, top, over } = parseProgram(path, args, overlays, read);
  const last = linkProgram(world, over);
  const tr = new Trace();
  world.trace = tr;
  return [tr, runProgram(world, top, last)];
}

const at = (f: Frame, file: string, line: number): boolean => f.where !== null && f.where[0] === file && f.where[1] === line;

/** Answer query q about the program at path: the canonical text. Throws FiatErrors or FiatDie. */
export function query(path: string, q: string, args: readonly string[], overlays: readonly string[], read: Reader): string {
  const s = q.replace(/^ +| +$/g, '');
  const sp = s.indexOf(' ');
  const verb = sp < 0 ? s : s.slice(0, sp);
  const arg = sp < 0 ? '' : s.slice(sp + 1).replace(/^ +| +$/g, '');
  const out = [VERSION, `${verb} ${arg}`.replace(/ +$/, '')];
  switch (verb) {
    case 'encode': {
      let text = read(path);
      if (text === null) die(null, `cannot read ${path}`);
      if (text && !text.endsWith('\n')) text += '\n';
      text += arg + '\n';
      const line = text.split('\n').length - 1;
      const src = text;
      const [tr, image] = traced(path, args, overlays, (p) => (p === path ? src : read(p)));
      trees(tr.roots.filter((f) => at(f, path, line)), image, out);
      break;
    }
    case 'line': {
      const c = arg.lastIndexOf(':');
      const file = c < 0 ? '' : arg.slice(0, c), n = arg.slice(c + 1);
      if (!file || !/^[0-9]+$/.test(n)) die(null, 'query: line FILE:LINE');
      const [tr, image] = traced(path, args, overlays, read);
      trees(tr.roots.filter((f) => at(f, file, Number(n))), image, out);
      break;
    }
    case 'rules': {
      const { world, top, over } = parseProgram(path, args, overlays, read);
      runProgram(world, top, linkProgram(world, over));
      const h = world.syms.get(arg);
      if (h) for (let r = first(world, h); r; r = below(world, r, h))
        out.push(`rule ${ruleId(r)} ${whereText(r.at)}` + (r.overlay ? ' overlay' : ''));
      break;
    }
    case 'class': {
      const { world, top, over } = parseProgram(path, args, overlays, read);
      linkProgram(world, over);
      for (const n of walk([...top, ...over]))
        if (n.kind === 'rule' && n.pat.some((p) => p.cls !== null && p.cls.name === arg))
          out.push(`rule ${ruleId(n)} ${whereText(n.at)}`);
      break;
    }
    case 'show': {
      const { world, top, over } = parseProgram(path, args, overlays, read);
      linkProgram(world, over);
      const hits = [...walk([...top, ...over])].filter((n) => (n.kind === 'rule' ? ruleId(n) : shapeId(n)) === arg);
      if (!hits.length) die(null, `query: no rule or shape ${arg}`);
      for (const n of hits) modelNode(n, 0, out);
      break;
    }
    case 'means': {
      const { world, top, over } = parseProgram(path, args, overlays, read);
      linkProgram(world, over);
      let hits = 0;
      for (const n of walk([...top, ...over])) {
        if (n.kind !== 'rule' || ruleId(n) !== arg) continue;
        hits++;
        out.push(`means ${arg} ` + (n.means !== null ? whereText(n.means.at) : 'none'));
        if (n.means !== null) meansLines(n.means, out);
      }
      for (const e of world.extras) {
        if (e.kind !== 'means' || e.pat === null || meansId(e.pat) !== arg) continue;
        hits++;
        out.push(`means ${arg} ${whereText(e.at)}`);
        meansLines(e, out);
      }
      if (!hits) die(null, `query: no rule or meaning ${arg}`);
      break;
    }
    case 'notes': {
      if (arg.length < 2 || arg[0] !== '@') die(null, 'query: notes @WORD');
      const word = arg.slice(1);
      const { world, top, over } = parseProgram(path, args, overlays, read);
      linkProgram(world, over);
      const has = (ns: Notes): Notes => ns.filter((t) => t[1] !== undefined && t[1].kind === 'id' && t[1].sym.name === word);
      for (const n of walk([...top, ...over])) {
        const notes = has(n.notes);
        const arms: Arm[] = n.kind === 'rule' ? n.arms.map((a) => ({ guard: a.guard, body: a.body, notes: has(a.notes) })) : [];
        if (!notes.length && arms.every((a) => !a.notes.length)) continue;
        out.push(`${n.kind} ${n.kind === 'rule' ? ruleId(n) : shapeId(n)} ${whereText(n.at)}`);
        noteLines(notes, arms, 1, out);
      }
      break;
    }
    default: die(null, 'query: encode TEXT, line FILE:LINE, rules HEAD, class NAME, show ID, means ID or notes @WORD');
  }
  return out.map((l) => l + '\n').join('');
}
