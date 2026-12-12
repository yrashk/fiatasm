// engine.ts – TypeScript engine port of Fiat (docs/PORTS.md, #141).
//
// Layer: port L0 (tokens), L1 (model) and L2 (execution) of SPEC.md sections 1-6, 10.2 and 12.
// Invariants: output is byte-identical to build/fiat0 (make portcheck). Every value is a BigInt
// wrapped to signed 64 bits; Map iteration order never reaches output. Source and strings are
// latin-1 strings, one char per byte. Function names follow seed/fiat0.c. Uses only erasable
// TypeScript, so Node runs it directly; `tsc --noEmit` typechecks it. No dependencies.

export const NUM = 0, STR = 1, ID = 2, OP = 3, POS = 4, GRP = 5;
export type Tok =
  | { k: 0; v: bigint }
  | { k: 1; s: string }
  | { k: 2; s: Sym; local: boolean }
  | { k: 3; s: string }
  | { k: 4; v: bigint }
  | { k: 5; g: Tok[] };

export const UNK = 0, INT = 1, BYTES = 2;
export interface Val { st: 0 | 1 | 2; k: bigint; v: bigint; b: string | null; cls: Sym | null }
const UNKV: Val = { st: UNK, k: 0n, v: 0n, b: null, cls: null };
const int = (v: bigint, k = 0n): Val => ({ st: INT, k, v, b: null, cls: null });
const bytesVal = (b: string): Val => ({ st: BYTES, k: 0n, v: BigInt(b.length), b, cls: null });
const nocls = (a: Val): Val => (a.cls === null ? a : { ...a, cls: null });
const w64 = (x: bigint): bigint => BigInt.asIntN(64, x);
const sameV = (a: Val, b: Val): boolean => a.st === b.st && a.k === b.k && a.v === b.v && a.cls === b.cls && a.b === b.b;

export class Sym {
  val: Val = UNKV; old: Val = UNKV; round = 0; rules: Rule | null = null; over: Rule | null = null; rround = 0;
  ghost = false; capd = false; gval: Val = UNKV; glast: Val = UNKV; ground = 0; gflow = 0; floor = 0;
  ubytes: string | null = null;
  readonly name: string;
  constructor(name: string) { this.name = name; }
}

/** A fatal error: fiat0 prints `fiat: MESSAGE` and exits 1. */
export class FiatDie extends Error {}
/** The build finished with diagnostics, one `path:line: message` per line. */
export class FiatErrors extends Error {
  readonly lines: string[];
  constructor(lines: string[]) { super(lines.join('\n')); this.lines = lines; }
}
export type Where = [string | null, number];
function die(w: Where | null, m: string): never {
  throw new FiatDie(w && w[0] !== null ? `${w[0]}:${w[1]}: ${m}` : m);
}

// ------------------------------------------------------------------ model (L1)
export interface Pat { lit: boolean; t: Tok; cap: Sym | null; cls: Sym | null }
export interface Arm { guard: Tok[]; body: Node[] }
export class Rule {
  pat: Pat[] = []; arms: Arm[] = []; older: Rule | null = null; over = false;
  means: Meaning | null = null;   // its attached Meaning, for tools; never runs
  readonly w: Where;
  constructor(w: Where) { this.w = w; }
  get head(): string { return (this.pat[0].t as { s: Sym }).s.name; }
}
/** A meaning (SPEC 15): what a statement does, for tools; the engine never runs it.
 * pat: the pattern of a standalone meaning, null when attached to its rule.
 * lines: the token lines of its body, nested if/else/end included. */
export class Meaning {
  pat: Pat[] | null = null; lines: Tok[][] = [];
  readonly w: Where;
  constructor(w: Where) { this.w = w; }
}
/** A `state` or `slice` declaration (SPEC 15): kind, the tokens after it, where. */
export class Decl {
  readonly kind: string; readonly t: Tok[]; readonly w: Where;
  constructor(kind: string, t: Tok[], w: Where) { this.kind = kind; this.t = t; this.w = w; }
}
export interface Not { has: Sym | null; pat: Pat[] }
export interface SLine { many: Sym | null; lo: number; hi: number; nots: Not[]; pat: Pat[] }
export class Shape {
  l: SLine[] = []; guard: Tok[] = []; body: Node[] = []; older: Shape | null = null;
  readonly w: Where;
  constructor(w: Where) { this.w = w; }
}
export const STMT = 0, IF = 1, RULE = 2, SHAPE = 3;
export class Node {
  a: Node[] = []; b: Node[] = []; r: Rule | null = null; sh: Shape | null = null;
  k: number; t: Tok[]; w: Where;
  constructor(k: number, t: Tok[], w: Where) { this.k = k; this.t = t; this.w = w; }
}
interface Cap { name: Sym; t: Tok[]; items: Item[] | null; next: Cap | null }
// lc: the instantiated line, cached for window lg (nothing runs inside a window)
interface Item { n: Node; caps: Cap | null; hasd: boolean; d: bigint; path: string; lc: Tok[] | null; lg: number }
interface G { v: Val; last: Val; round: number }
interface Win { s: Shape; caps: Cap | null; used: number }

function lookup(c: Cap | null, s: Sym | null): Cap | null {
  for (; c; c = c.next) if (c.name === s) return c;
  return null;
}
const bind = (c: Cap | null, s: Sym, t: Tok[], items: Item[] | null = null): Cap => ({ name: s, t, items, next: c });
const many = (s: Sym): boolean => s.name.length > 3 && s.name.endsWith('...');
const isOp = (t: Tok, o: string): boolean => t.k === OP && t.s === o;
const isId = (t: Tok, s: string): boolean => t.k === ID && t.s.name === s;
const edge = (t: Tok): boolean => t.k === OP && (t.s === ',' || t.s === '[' || t.s === ']');

function sameT(a: Tok[], b: Tok[], exclude: string | null = null): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    const x = a[i], y = b[i];
    if (x.k !== y.k) return false;
    switch (x.k) {
      case NUM: case POS: if (x.v !== (y as { v: bigint }).v) return false; break;
      case ID: if (x.s !== (y as { s: Sym }).s) return false; break;
      case OP: if (x.s !== (y as { s: string }).s || x.s === exclude) return false; break;
      case STR: if (x.s !== (y as { s: string }).s) return false; break;
      case GRP: if (!sameT(x.g, (y as { g: Tok[] }).g, exclude)) return false; break;
    }
  }
  return true;
}

const TWO = new Set(['=>', '<<', '>>', '==', '!=', '<=', '>=']);
const ONE = new Set('-+*/%&|^~!<>=()[],:$@#{}?\0');
const isIdc = (c: string): boolean => /[A-Za-z0-9_.]/.test(c);
const hexv = (c: string): number => { const v = parseInt(c, 16); return /[0-9a-fA-F]/.test(c) ? v : 99; };

export type Reader = (path: string) => string | null;
export class Ctx {
  args: string[] = [];
  srcOvers: string[] = [];
  loadingOverlay = false;
  readonly read: Reader;
  constructor(read: Reader) { this.read = read; }
}

export class World {
  tab = new Map<string, Sym>();
  L: [Tok[], Where][] = [];
  extras: (Decl | Meaning)[] = [];   // state, slice and standalone or unattached meanings, in load order
  meant = new Map<[Tok[], Where], Meaning>();   // rule header line (by identity) -> attached Meaning
  files = new Map<string, string | null>();
  gtab = new Map<Sym, Map<bigint, G>>();
  out: number[] = [];
  errs: string[] = [];
  at: Where = [null, 0];
  round = 0; changed = false; moved = false; ndecreed = 0; flow = 0; lastNdecreed = 0;
  pos = 0n; org = 0n; hasOrg = false;
  shapes: Shape | null = null; overshapes: Shape | null = null;
  lgen = 0; inwin = false;
  scope: Sym; cell = 0; count = 0; dyn = ''; under: Rule | null = null;

  readonly ctx: Ctx;
  constructor(ctx: Ctx) { this.ctx = ctx; this.scope = this.sy(''); }

  sy(name: string): Sym {
    let s = this.tab.get(name);
    if (!s) { s = new Sym(name); this.tab.set(name, s); }
    return s;
  }
  err(m: string): void { this.errs.push(`${this.at[0]}:${this.at[1]}: ${m}`); }

  // ---------------------------------------------------------------- source (L0)
  lex(s: string, w: Where): Tok[] {
    const o: Tok[] = [];
    let i = 0;
    const e = s.length;
    while (i < e) {
      const c = s[i];
      if (c === ' ' || c === '\t' || c === '\r') { i++; continue; }
      if (c === ';') break;
      if (c >= '0' && c <= '9') {
        let base = 10, d = i;
        if (c === '0' && i + 2 < e && (s[i + 1] === 'x' || s[i + 1] === 'X') && (hexv(s[i + 2]) < 16 || s[i + 2] === '_')) { base = 16; d = i + 2; }
        else if (c === '0' && i + 2 < e && (s[i + 1] === 'b' || s[i + 1] === 'B') && '01_'.includes(s[i + 2])) { base = 2; d = i + 2; }
        let v = 0n;
        const bb = BigInt(base);
        for (; d < e && (s[d] === '_' || hexv(s[d]) < base); d++) if (s[d] !== '_') v = BigInt.asUintN(64, v * bb + BigInt(hexv(s[d])));
        o.push({ k: NUM, v: w64(v) }); i = d;
      } else if (isIdc(c)) {
        const b = i;
        while (i < e && isIdc(s[i])) i++;
        o.push({ k: ID, s: this.sy(s.slice(b, i)), local: false });
      } else if (c === '"') {
        const j = s.indexOf('"', i + 1);
        if (j < 0) die(w, "bad character '\"'");
        o.push({ k: STR, s: s.slice(i + 1, j) }); i = j + 1;
      } else if (c === "'" && i + 2 < e && s[i + 1] !== "'" && s[i + 2] === "'") {
        o.push({ k: NUM, v: BigInt(s.charCodeAt(i + 1)) }); i += 3;
      } else {
        const l = i + 1 < e && TWO.has(s.slice(i, i + 2)) ? 2 : ONE.has(c) ? 1 : 0;
        if (!l) die(w, 'bad character');
        o.push({ k: OP, s: s.slice(i, i + l) }); i += l;
      }
    }
    return o;
  }
  static resolve(base: string | null, rel: string): string {
    const sl = base ? base.lastIndexOf('/') : -1;
    return rel.startsWith('/') || sl < 0 ? rel : base!.slice(0, sl + 1) + rel;
  }
  load(path: string, depth: number): void {
    const d = this.ctx.read(path);
    if (d === null) die(null, `cannot read ${path}`);
    if (depth > 64) die([path, 1], 'include cycle');
    this.sy(path);
    let md = 0, line = 0;
    // Meanings (SPEC 15) never run, but are kept for tools: last is the rule
    // header line an attached meaning would follow, rd the depth of its block.
    let last: [Tok[], Where] | null = null, rd = 0, m: Meaning | null = null;
    for (const raw of d.split('\n')) {
      line++;
      const w: Where = [path, line];
      const t = this.lex(raw, w);
      if (!t.length) continue;
      const h = t[0].k === ID ? t[0].s.name : '';
      if (md) {
        md += Number(isId(t[0], 'if')) - Number(isId(t[0], 'end'));
        if (md) m!.lines.push(t);
        continue;
      }
      if ((h === 'means' || h === 'state' || h === 'slice') && !(t.length === 2 && isOp(t[1], ':'))) {
        md = Number(h === 'means' && (t.length === 1 || isOp(t[t.length - 1], '=>')));
        if (h !== 'means') { this.extras.push(new Decl(h, t.slice(1), w)); continue; }
        m = new Meaning(w);
        const a = t.findIndex((x) => isOp(x, '=>'));
        if (a >= 0) {
          if (a + 1 < t.length) m.lines.push(t.slice(a + 1));
          if (a > 1 && t[1].k === ID) {   // fiat0 skips meanings unread: a malformed pattern is dropped, no error
            m.pat = this.pattern(t.slice(1, a), w);
            this.extras.push(m);
          }
        } else {
          if (t.length > 1) m.lines.push(t.slice(1));
          if (last !== null && !this.meant.has(last)) this.meant.set(last, m);
          else this.extras.push(m);   // follows no rule, or a rule that has one
        }
        last = null;
        continue;
      }
      if (isOp(t[0], '@')) { if (t.length < 2 || t[1].k !== ID) die(w, 'an annotation is @word ...'); continue; }
      if (rd) {
        if (h === 'if' || (h === 'rule' && !t.some((x) => isOp(x, '=>')))) rd++;
        else if (h === 'end') rd--;
      } else if (h === 'rule' && t.length > 1) {
        last = [t, w]; rd = Number(!t.some((x) => isOp(x, '=>')));
      } else last = null;
      if (h === 'include') {
        const a = t[1];
        if (t.length !== 2 || a.k !== STR) die(w, 'include "path"');
        this.load(World.resolve(path, a.s), depth + 1); continue;
      }
      const u = t[1];
      if (h === 'use' && t.length >= 2 && u.k === STR) {
        const p = t[3];
        if (t.length !== 4 || !isId(t[2], 'as') || p.k !== ID) die(w, 'use "path" as NAME');
        this.loadUnit(World.resolve(path, u.s), p.s, depth + 1, w); continue;
      }
      this.L.push(last !== null && last[0] === t ? last : [t, w]);
    }
    if (md) die([path, line], 'means without end');
  }

  // ---------------------------------------------------------------- blocks (L1)
  add(v: Node[], n: Node): void {
    const t = n.t;
    if (n.k === STMT && t.length > 1 && isId(t[0], 'ghost')) { const g = t[1]; if (g.k === ID && !g.s.capd) g.s.ghost = true; }
    v.push(n);
  }
  pattern(t: Tok[], w: Where): Pat[] {
    if (!t.length || t[0].k !== ID) die(w, 'a rule begins with a word');
    const p: Pat[] = [{ lit: true, t: t[0], cap: null, cls: null }];
    for (let i = 1; i < t.length; i++) {
      const x = t[i];
      if (x.k === ID) {
        const q: Pat = { lit: false, t: x, cap: x.s, cls: null };
        const c = t[i + 2];
        if (i + 2 < t.length && isOp(t[i + 1], ':') && c.k === ID) { q.cls = c.s; i += 2; }
        p.push(q);
      } else if (x.k === STR) p.push({ lit: true, t: { k: ID, s: this.sy(x.s), local: false }, cap: null, cls: null });
      else p.push({ lit: true, t: x, cap: null, cls: null });
    }
    return p;
  }
  static capmark(p: Pat[], mny: Sym | null, on: boolean): void {
    for (const q of p) if (!q.lit) q.cap!.capd = on;
    if (mny) mny.capd = on;
  }
  atEnd(p: number): boolean { return p < this.L.length && this.L[p][0].length === 1 && isId(this.L[p][0][0], 'end'); }
  beginsId(p: number, s: string): boolean { return p < this.L.length && isId(this.L[p][0][0], s); }
  beginsOp(p: number, o: string): boolean { return p < this.L.length && isOp(this.L[p][0][0], o); }

  parse(out: Node[], p: number, inner: boolean): number {
    const L = this.L;
    while (p < L.length) {
      const [t, w] = L[p];
      const h = t[0];
      if (inner && (isId(h, 'end') || isId(h, 'else') || isOp(h, '|'))) return p;
      if (!inner && !this.ctx.loadingOverlay && isId(h, 'with')) {
        const a = t[1];
        if (t.length !== 2 || a.k !== STR) die(w, 'with "path"');
        this.ctx.srcOvers.push(World.resolve(w[0], a.s)); p++; continue;
      }
      if (isId(h, 'if')) {
        const n = new Node(IF, t.slice(1), w);
        p = this.parse(n.a, p + 1, true);
        if (this.beginsId(p, 'else')) p = this.parse(n.b, p + 1, true);
        if (!this.atEnd(p)) die(w, 'block has no end');
        p++; this.add(out, n);
      } else if (isId(h, 'rule')) {
        if (t.length === 1) { p = this.parseShape(out, p, w); continue; }
        const a = t.findIndex((x) => isOp(x, '=>'));
        const n = new Node(RULE, [], w), r = (n.r = new Rule(w));
        const mt = this.meant.get(L[p]);
        if (mt !== undefined) r.means = mt;
        if (a >= 0) {
          r.pat = this.pattern(t.slice(1, a), w);
          const m: Arm = { guard: [], body: [] }; r.arms.push(m); World.capmark(r.pat, null, true);
          this.add(m.body, new Node(STMT, t.slice(a + 1), w)); p++;
        } else {
          r.pat = this.pattern(t.slice(1), w); p++; World.capmark(r.pat, null, true);
          if (!this.beginsOp(p, '|')) { const m: Arm = { guard: [], body: [] }; r.arms.push(m); p = this.parse(m.body, p, true); }
          else while (this.beginsOp(p, '|')) {
            const m: Arm = { guard: [], body: [] }; r.arms.push(m);
            const [x, xw] = L[p];
            const b = x.findIndex((y) => isOp(y, '=>'));
            if (b >= 0) { m.guard = x.slice(1, b); this.add(m.body, new Node(STMT, x.slice(b + 1), xw)); p++; }
            else { m.guard = x.slice(1); p = this.parse(m.body, p + 1, true); }
          }
          if (!this.atEnd(p)) die(w, 'block has no end');
          p++;
        }
        World.capmark(r.pat, null, false); this.add(out, n);
      } else if (isId(h, 'end') || isId(h, 'else')) die(w, isId(h, 'end') ? 'stray end' : 'stray else');
      else { this.add(out, new Node(STMT, t, w)); p++; }
    }
    return p;
  }
  parseShape(out: Node[], p: number, w: Where): number {
    const L = this.L;
    let q = p + 1;
    while (q < L.length && !this.beginsOp(q, '=>')) q++;
    if (q === L.length) die(w, 'shape has no =>');
    const s = new Shape(w);
    for (let i = p + 1; i < q; i++) {
      const [x, xw] = L[i];
      const pv = s.l.length ? s.l[s.l.length - 1] : null;
      const l: SLine = { many: null, lo: 0, hi: 0, nots: [], pat: [] };
      const x0 = x[0], x1 = x[1], x2 = x[2], x3 = x[3];
      if (x0.k === ID && many(x0.s)) {
        l.many = x0.s; l.hi = -1;
        if (x.length === 4 && x1.k === NUM && isOp(x2, ',') && x3.k === NUM && x1.v >= 0n && x1.v <= x3.v) {
          l.lo = Number(x1.v); l.hi = Number(x3.v > 1n << 24n ? 1n << 24n : x3.v);
        } else if (x.length !== 1) die(xw, 'a gap is NAME... MIN, MAX');
      } else if (isOp(x0, '!')) {
        if (!pv || !pv.many || pv.hi < 0) die(xw, '! follows a gap');
        const nq: Not = { has: null, pat: [] };
        if (x.length === 3 && isId(x1, 'has') && x2.k === ID) nq.has = x2.s;
        else if (x.length === 3 && x1.k === ID && isOp(x2, ':')) nq.pat = [{ lit: false, t: x1, cap: x1.s, cls: null }, { lit: true, t: x2, cap: null, cls: null }];
        else nq.pat = this.pattern(x.slice(1), xw);
        pv.nots.unshift(nq);
        continue;
      } else if (x.length === 2 && x0.k === ID && isOp(x1, ':')) l.pat = [{ lit: false, t: x0, cap: x0.s, cls: null }, { lit: true, t: x1, cap: null, cls: null }];
      else l.pat = this.pattern(x, xw);
      if (pv && l.many && pv.many) die(xw, 'two open runs in a row');
      s.l.push(l);
    }
    if (!s.l.length || s.l[0].many || s.l[s.l.length - 1].many) die(w, 'a shape begins and ends with a statement');
    const g = L[q][0];
    if (g.length > 1) {
      if (!isId(g[1], 'if')) die(w, 'expected => or => if E');
      s.guard = g.slice(2);
    }
    for (const l of s.l) World.capmark(l.pat, l.many, true);
    p = this.parse(s.body, q + 1, true);
    if (!this.atEnd(p)) die(w, 'block has no end');
    for (const l of s.l) World.capmark(l.pat, l.many, false);
    const n = new Node(SHAPE, [], w); n.sh = s; this.add(out, n);
    return p + 1;
  }

  // ---------------------------------------------------------------- the world
  sub(p: string, n: number): string {
    const r = `${p}.${n}`;
    if (r.length >= 4096) die(this.at, 'rules nest too deep');
    return r;
  }
  decree(s: Sym, v: bigint, k: bigint, cls: Sym | null): void {
    const n: Val = { st: INT, k, v, b: null, cls };
    if (s.round === this.round) { this.err(`${s.name} decreed twice`); s.val = n; return; }
    s.old = s.round === this.round - 1 ? s.val : UNKV;
    s.val = n; s.round = this.round; this.ndecreed++;
  }
  cellof(s: Sym, i: bigint): G {
    let m = this.gtab.get(s);
    if (!m) { m = new Map(); this.gtab.set(s, m); }
    let g = m.get(i);
    if (!g) { g = { v: UNKV, last: UNKV, round: 0 }; m.set(i, g); }
    return g;
  }
  greg(s: Sym): Val { return s.ground === this.round && s.gflow === this.flow ? s.gval : UNKV; }
  gmem(s: Sym, i: bigint): Val { const g = this.cellof(s, i); return g.round === this.round ? g.v : UNKV; }
  name(s: Sym): Val {
    if (s.ghost) return this.greg(s);
    return s.round && s.round >= this.round - 1 ? s.val : UNKV;
  }

  // ---------------------------------------------------------------- expressions
  eval(t: Tok[]): Val {
    const x = { t, p: 0 };
    const v = this.expr(x, 1);
    if (x.p !== t.length) this.err('trailing tokens');
    return v;
  }
  static prec(t: Tok): number {
    if (t.k !== OP) return 0;
    const s = t.s, c = s[0], two = s.length > 1;
    if (c === '=') return two && s[1] === '=' ? 1 : 0;
    if (c === '!') return two ? 1 : 0;
    if (c === '<' || c === '>') return two && s[1] !== '=' ? 5 : 1;
    return ({ '|': 2, '^': 3, '&': 4, '+': 6, '-': 6, '*': 7, '/': 7, '%': 7 } as Record<string, number>)[c] ?? 0;
  }
  static peek(x: { t: Tok[]; p: number }, o: string): boolean { return x.p < x.t.length && isOp(x.t[x.p], o); }
  close(x: { t: Tok[]; p: number }, o: string): void { if (!World.peek(x, o)) this.err(`missing ${o}`); x.p++; }
  atom(x: { t: Tok[]; p: number }): Val {
    const toks = x.t;
    if (x.p >= toks.length) { this.err('expression ends early'); return UNKV; }
    const t = toks[x.p++];
    switch (t.k) {
      case NUM: return int(t.v);
      case STR: return bytesVal(t.s);
      case POS: return int(t.v, 1n);
      case GRP: return this.eval(t.g);
      case OP: {
        if (t.s === '(') { const a = this.expr(x, 1); this.close(x, ')'); return a; }
        if (t.s === '-' || t.s === '~' || t.s === '!') {
          const a = this.atom(x);
          if (a.st !== INT) return UNKV;
          return int(t.s === '-' ? w64(-a.v) : t.s === '~' ? ~a.v : a.v === 0n ? 1n : 0n);
        }
        this.err(`unexpected ${t.s}`); return UNKV;
      }
    }
    const s = t.s, nm = s.name;
    if ((nm === 'known' || nm === 'last') && World.peek(x, '(')) {
      x.p++;
      const q = x.p < toks.length ? toks[x.p] : t;
      x.p++;
      const known = nm === 'known', zero = known ? int(0n) : UNKV;
      if (q.k !== ID || !q.s.ghost) {
        while (x.p < toks.length && !World.peek(x, ')')) x.p++;
        x.p++;
        return zero;
      }
      let a: Val;
      if (World.peek(x, '[')) {
        x.p++; const i = this.expr(x, 1); x.p += 2;
        if (i.st !== INT) return zero;
        a = known ? this.gmem(q.s, i.v) : this.cellof(q.s, i.v).last;
      } else { x.p++; a = known ? this.greg(q.s) : q.s.glast; }
      if (known) return int(a.st !== UNK ? 1n : 0n);
      return nocls(a);
    }
    if (nm === 'bytes' && World.peek(x, '(')) {
      x.p++;
      const q = x.p < toks.length ? toks[x.p] : t;
      x.p++; this.close(x, ')');
      if (q.k !== ID || q.s.ubytes === null) return UNKV;
      return bytesVal(q.s.ubytes);
    }
    if ((nm === 'fits' || nm === 'len' || nm === 'file' || nm === 'arg') && World.peek(x, '(')) {
      x.p++;
      const a = this.expr(x, 1);
      let b = UNKV;
      if (World.peek(x, ',')) { x.p++; b = this.expr(x, 1); }
      this.close(x, ')');
      if (nm === 'fits') {
        if (a.st !== INT || b.st !== INT) return UNKV;
        const n = a.v, v = b.v;
        return int(n >= 64n || (n > 0n && v >= -(1n << (n - 1n)) && v < 1n << (n - 1n)) ? 1n : 0n);
      }
      if (nm === 'len') return a.st === BYTES ? int(a.v) : UNKV;
      if (nm === 'arg') {
        if (a.st !== INT) return UNKV;
        const args = this.ctx.args;
        return bytesVal(a.v >= 0n && a.v < BigInt(args.length) ? args[Number(a.v)] : '');
      }
      if (a.st !== BYTES) return UNKV;
      const fn = a.b!;
      this.sy(fn);
      if (!this.files.has(fn)) this.files.set(fn, this.ctx.read(fn));
      const f = this.files.get(fn)!;
      if (f === null) { this.err(`cannot read ${fn}`); return UNKV; }
      return bytesVal(f);
    }
    let a: Val;
    if (s.ghost && World.peek(x, '[')) {
      x.p++; const i = this.expr(x, 1); x.p++;
      a = i.st === INT ? this.gmem(s, i.v) : UNKV;
    } else a = this.name(s);
    return nocls(a);
  }
  binary(op: string, pr: number, a: Val, b: Val): Val {
    if (a.st !== INT || b.st !== INT) return UNKV;
    const x = a.v, y = b.v, c = op[0];
    if (c === '+' && a.k + b.k <= 1n) return int(w64(x + y), a.k + b.k);
    if (c === '-' && a.k >= b.k) return int(w64(x - y), a.k - b.k);
    if (pr === 1) {
      const two = op.length > 1;
      const r = c === '=' ? x === y : c === '!' ? x !== y : c === '<' ? (two ? x <= y : x < y) : two ? x >= y : x > y;
      return int(r ? 1n : 0n);
    }
    if (pr === 2) return int(x | y);
    if (pr === 3) return int(x ^ y);
    if (pr === 4) return int(x & y);
    if (pr === 5) {
      if (y < 0n || y > 63n) { this.err('shift out of range'); return UNKV; }
      return int(c === '<' ? w64(x << y) : x >> y);
    }
    if (pr === 6) return int(w64(c === '+' ? x + y : x - y));
    if (c === '*') return int(w64(x * y));
    if (y === 0n) { this.err('division by zero'); return UNKV; }
    if (y === -1n) return int(c === '/' ? w64(-x) : 0n);
    return int(c === '/' ? x / y : x % y);
  }
  expr(x: { t: Tok[]; p: number }, lv: number): Val {
    let a = this.atom(x);
    const toks = x.t;
    while (x.p < toks.length) {
      const t = toks[x.p], p = World.prec(t);
      if (!p || p < lv) break;
      x.p++;
      const b = this.expr(x, p + 1);
      a = this.binary((t as { s: string }).s, p, a, b);
    }
    return a;
  }
  /** One comma-separated item from index i: the item, and the index past the comma. */
  static item(t: Tok[], i: number): [Tok[], number] {
    const a = i;
    let d = 0;
    for (; i < t.length; i++) {
      const x = t[i];
      if (x.k !== OP) continue;
      if (x.s === '(' || x.s === '[') d++;
      else if (x.s === ')' || x.s === ']') d--;
      else if (x.s === ',' && !d) break;
    }
    return [t.slice(a, i), i + 1];
  }

  // ---------------------------------------------------------------- patterns
  match(p: Pat[], pi: number, t: Tok[], ti: number, caps: Cap | null): Cap | null | false {
    const np = p.length - pi, nt = t.length - ti;
    if (!np) return nt ? false : caps;
    if (!nt) return false;
    const q = p[pi];
    if (q.lit) return sameT([t[ti]], [q.t]) ? this.match(p, pi + 1, t, ti + 1, caps) : false;
    if (q.cls) {
      const x = t[ti];
      if (x.k !== ID) return false;
      const v = this.name(x.s);
      if (v.st === UNK || v.cls !== q.cls) return false;
      return this.match(p, pi + 1, t, ti + 1, bind(caps, q.cap!, [x]));
    }
    let d = 0;
    for (let e = ti; e < t.length; e++) {
      const x = t[e];
      if (x.k === OP) {
        if (x.s === '(' || x.s === '[') d++;
        else if (x.s === ')' || x.s === ']') { if (!d) return false; d--; }
        else if (x.s === ',' && !d) return false;
      }
      if (!d) {
        const r = this.match(p, pi + 1, t, e + 1, bind(caps, q.cap!, t.slice(ti, e + 1)));
        if (r !== false) return r;
      }
    }
    return false;
  }
  /** A statement with its captures, $ and .locals put in. */
  inst(t: Tok[], caps: Cap | null, hasd: boolean, d: bigint, path: string): Tok[] {
    const o: Tok[] = [];
    let extra = false;
    for (const x of t) {
      if (x.k === ID) {
        const c = caps ? lookup(caps, x.s) : null;
        if (c && c.items === null && !many(x.s)) {
          if (c.t.length === 1) o.push(c.t[0]);
          else { o.push({ k: GRP, g: c.t }); extra = true; }
          continue;
        }
        if (x.s.name.startsWith('.')) {
          const nm = path ? `~${this.cell}${path}${x.s.name}` : this.scope.name + x.s.name;
          o.push({ k: ID, s: this.sy(nm), local: true });
          continue;
        }
      } else if (x.k === OP && x.s === '$' && hasd) { o.push({ k: POS, v: d }); continue; }
      o.push(x);
    }
    if (!extra) return o;
    const r: Tok[] = [], n = o.length;
    for (let i = 0; i < n; i++) {
      const x = o[i];
      if (x.k === GRP && (i < 2 || edge(o[i - 1])) && (i + 1 === n || edge(o[i + 1]))) r.push(...x.g);
      else r.push(x);
    }
    return r;
  }

  // ---------------------------------------------------------------- execution
  seq(v: Node[], caps: Cap | null, d: bigint, path: string, depth: number): void {
    this.run(v.map((n) => ({ n, caps, hasd: true, d, path, lc: null, lg: 0 })), depth);
  }
  line(it: Item): Tok[] | null {
    if (it.n.k !== STMT) return null;
    if (!this.inwin) return this.inst(it.n.t, it.caps, it.hasd, it.d, it.path);
    if (it.lg !== this.lgen) { it.lc = this.inst(it.n.t, it.caps, it.hasd, it.d, it.path); it.lg = this.lgen; }
    return it.lc;
  }
  hit(l: SLine, t: Tok[] | null): Cap | null | false { return t && t.length ? this.match(l.pat, 0, t, 0, null) : false; }
  agree(caps: Cap | null, m: Cap | null, exclude: string | null): boolean {
    for (; m; m = m.next) {
      const h = lookup(caps, m.name);
      if (h && (h.items !== null || !sameT(h.t, m.t, exclude))) return false;
    }
    return true;
  }
  mentions(t: Tok[], w: Tok[]): boolean {
    const nw = w.length;
    for (let i = 0; i < t.length; i++) {
      const x = t[i];
      if (x.k === GRP && this.mentions(x.g, w)) return true;
      if (i + nw <= t.length && sameT(t.slice(i, i + nw), w)) return true;
      const y = w[0];
      if (nw === 1 && x.k === ID && y.k === ID) {   // two spellings of one register
        const a = this.name(x.s), b = this.name(y.s);
        if (a.st === INT && b.st === INT && a.cls !== null && a.cls === b.cls && a.v === b.v) return true;
      }
    }
    return false;
  }
  allowed(s: Shape, caps: Cap | null): boolean {
    for (const l of s.l) {
      const r = l.nots.length ? lookup(caps, l.many) : null;
      if (!r) continue;
      for (const it of r.items!) {
        const t = this.line(it);
        for (const q of l.nots) {
          if (q.has) {
            const c = lookup(caps, q.has);
            if (c && c.items === null && t && this.mentions(t, c.t)) return false;
          } else if (t && t.length) {
            const m = this.match(q.pat, 0, t, 0, null);
            if (m !== false && this.agree(caps, m, null)) return false;
          }
        }
      }
    }
    if (!s.guard.length) return true;
    const v = this.eval(this.inst(s.guard, caps, true, this.pos, ''));   // a fact: unknown counts as false
    return v.st === INT && v.v !== 0n;
  }
  fit(s: Shape, k: number, it: Item[], i: number, caps: Cap | null): Win | null {
    const n = it.length;
    if (k === s.l.length) return this.allowed(s, caps) ? { s, caps, used: i } : null;
    const l = s.l[k];
    if (!l.many) {
      if (i >= n) return null;
      let m = this.hit(l, this.line(it[i]));
      if (m === false || !this.agree(caps, m, '$')) return null;
      for (; m; m = m.next) if (!lookup(caps, m.name)) caps = bind(caps, m.name, m.t);
      return this.fit(s, k + 1, it, i + 1, caps);
    }
    const mny = l.many;
    if (l.hi >= 0) {   // a gap: MIN to MAX plain statements, shortest first
      for (let j = i; j < n && j <= i + l.hi; j++) {
        if (j > i && it[j - 1].n.k !== STMT) return null;
        if (j - i >= l.lo) { const r = this.fit(s, k + 1, it, j, bind(caps, mny, [], it.slice(i, j))); if (r) return r; }
      }
      return null;
    }
    let d = 0;   // a block: nested openers need their own closers
    for (let j = i; j < n; j++) {
      const t = this.line(it[j]);
      if (this.hit(s.l[k + 1], t) !== false) {
        if (d) d--;
        else { const r = this.fit(s, k + 1, it, j, bind(caps, mny, [], it.slice(i, j))); if (r) return r; }
      } else if (this.hit(s.l[0], t) !== false) d++;
    }
    return null;
  }
  window(it: Item[]): Win | null {
    let s = this.overshapes ?? this.shapes;
    if (!s || !it.length) return null;
    this.lgen++; this.inwin = true;   // a fresh window: every cached line is stale
    try {
      const t = this.line(it[0]);
      if (!t || !t.length) return null;
      for (; s; s = s.older) {
        const l0 = s.l[0];   // a shape whose first word is not there cannot fit
        if (l0.many === null && l0.pat.length && l0.pat[0].lit && !sameT([t[0]], [l0.pat[0].t])) continue;
        const w = this.fit(s, 0, it, 0, null); if (w) return w;
      }
      return null;
    } finally { this.inwin = false; }
  }
  applyShape(w: Win, depth: number): void {
    if (depth > 256) die(this.at, 'rules nest too deep');
    const was = this.dyn, me = this.sub(this.dyn, this.count++), save = this.count;
    this.count = 0; this.dyn = me;
    this.seq(w.s.body, w.caps, this.pos, me, depth + 1);
    this.count = save; this.dyn = was;
  }
  run(it: Item[], depth: number): void {
    for (let i = 0; i < it.length;) {
      const x = it[i].n, h = x.t[0];
      if (x.k === STMT && x.t.length === 1 && h.k === ID && many(h.s)) {
        const c = lookup(it[i].caps, h.s);
        if (c) { it = [...it.slice(0, i), ...(c.items ?? []), ...it.slice(i + 1)]; continue; }
      }
      const w = this.window(it.slice(i));
      if (w) { this.applyShape(w, depth); i += w.used; }
      else { this.exec(x, it[i].caps, it[i].hasd ? it[i].d : this.pos, it[i].path, depth); i++; }
    }
  }
  first(h: Sym): Rule | null { return h.over ?? (h.rround === this.round ? h.rules : null); }
  below(r: Rule, h: Sym): Rule | null { return r.older ?? (r.over && h.rround === this.round ? h.rules : null); }
  apply(t: Tok[], depth: number, skip: Rule | null): void {
    const h = (t[0] as { s: Sym }).s;
    let r = this.first(h);
    if (skip) {
      while (r && r !== skip) r = this.below(r, h);
      r = r ? this.below(r, h) : this.first(h);
    }
    const me = this.sub(this.dyn, this.count);
    const fl = this.sy(`^${this.cell}${me}`);
    const f = fl.floor, here = this.pos;
    let idx = -1, hits = 0;
    for (; r; r = this.below(r, h)) {
      const caps = this.match(r.pat, 0, t, 0, null);
      if (caps === false) continue;
      if (!hits++) this.count++;
      for (const m of r.arms) {
        if (++idx < f) continue;
        if (m.guard.length) {
          const v = this.eval(this.inst(m.guard, caps, true, here, me));
          if (v.st === INT) { if (v.v === 0n) continue; }
          else this.err('guard: unknown value');   // true for now; fatal if it never resolves
        }
        if (idx !== fl.floor && idx) { fl.floor = idx; this.changed = this.moved = true; }
        const was = this.dyn, save = this.count, held = this.under;
        this.count = 0; this.dyn = this.sub(me, idx); this.under = r;
        this.seq(m.body, caps, here, this.dyn, depth + 1);
        this.count = save; this.dyn = was; this.under = held;
        return;
      }
    }
    this.err(`${hits ? 'no arm applies' : 'no rule'}: ${h.name}`);
  }
  emit(v: bigint, w: number): void {
    let u = BigInt.asUintN(64, v);
    for (let i = 0; i < w; i++) { this.out.push(Number(u & 255n)); u >>= 8n; }
    this.pos += BigInt(w);
  }
  setGhost(t: Tok[]): void {
    let i = 2, mem = false, ix = 0n;
    const n = t.length;
    if (n > 2 && isOp(t[2], '[')) {
      let j = t.findIndex((x) => isOp(x, '='));
      if (j < 0) j = n;
      mem = true;
      const v = this.eval(j - 1 > 3 ? t.slice(3, j - 1) : []);
      if (v.st !== INT) { this.err('ghost: unknown index'); return; }
      ix = v.v; i = j;
    }
    const s = t[1];
    if (i >= n || s.k !== ID || !isOp(t[i], '=')) { this.err('ghost NAME = E, or ghost NAME[E] = E'); return; }
    if (!s.s.ghost) { this.err(`ghost: ${s.s.name} is not a ghost`); return; }
    const e = t.slice(i + 1);
    let v = UNKV;
    if (!(e.length === 1 && isOp(e[0], '?'))) {
      v = this.eval(e);
      if (v.st === UNK) this.err('ghost: unknown value');
      const e0 = e[0];
      if (v.st === INT && e.length === 1 && e0.k === ID) v = { ...v, cls: this.name(e0.s).cls };
    }
    if (mem) { const g = this.cellof(s.s, ix); g.v = v; g.round = this.round; }
    else { s.s.gval = v; s.s.ground = this.round; s.s.gflow = this.flow; }
  }
  exec(n: Node, caps: Cap | null, d: bigint, path: string, depth: number): void {
    if (depth > 256) die(this.at, 'rules nest too deep');
    if (n.k === IF) {
      let v = this.eval(this.inst(n.t, caps, true, d, path));
      if (v.st !== INT) { this.err('if: condition is unknown'); v = UNKV; }
      this.seq(v.v !== 0n ? n.a : n.b, caps, d, path, depth);
      return;
    }
    if (n.k !== STMT) die(n.w, 'rule inside a block');
    const t = this.inst(n.t, caps, true, d, path);
    const t0 = t[0];
    if (!t.length || t0.k !== ID) { this.err('statement begins with a word'); return; }
    const h = t0.s, hn = h.name, r = t.slice(1);
    if (t.length === 2 && isOp(t[1], ':')) {
      this.decree(h, this.pos, 1n, null); this.flow++;
      if (!path && !t0.local) this.scope = h;
    } else if (hn === 'let') {
      let cls: Sym | null = null, i = 2;
      const t1 = t[1], t3 = t[3];
      if (t.length > 3 && isOp(t[2], ':')) { cls = t3.k === ID ? t3.s : null; i = 4; }
      if (i >= t.length || !isOp(t[i], '=') || t1.k !== ID) { this.err('let NAME [: CLASS] = EXPR'); return; }
      const a = this.eval(t.slice(i + 1));
      if (a.st === BYTES) this.err('a name holds a number');
      else if (a.st === UNK) this.err('let: unknown value');
      else this.decree(t1.s, a.v, a.k, cls);
    } else if (hn === 'emit') {
      let [e, i] = World.item(r, 0);
      const x = this.eval(e);
      if (x.st !== INT || ![1n, 2n, 4n, 8n].includes(x.v)) { this.err('emit: width is 1, 2, 4 or 8'); return; }
      const w = Number(x.v);
      while (i <= r.length) {
        [e, i] = World.item(r, i);
        const a = this.eval(e);
        if (a.st === BYTES) for (let j = 0; j < a.b!.length; j++) this.emit(BigInt(a.b!.charCodeAt(j)), w);
        else {
          let v = a.v;
          if (a.st === UNK) { this.err('emit: unknown value'); v = 0n; }
          else if (w < 8 && (v < -(1n << BigInt(8 * w - 1)) || v >= 1n << BigInt(8 * w))) this.err(`emit: ${v} does not fit ${w} bytes`);
          this.emit(v, w);
        }
      }
    } else if (hn === 'fill') {
      const [e, i] = World.item(r, 0);
      const v = this.eval(e);
      let cnt = 0;
      if (v.st !== INT || v.v < 0n || v.v > 1n << 26n) this.err('fill: bad count');
      else cnt = Number(v.v);
      let x = 0n;
      if (i <= r.length) {
        const b = this.eval(World.item(r, i)[0]);
        if (b.st !== INT) this.err('fill: unknown byte');
        else x = b.v;
      }
      this.pos += BigInt(cnt);
      const byte = Number(BigInt.asUintN(8, x));
      for (let j = 0; j < cnt; j++) this.out.push(byte);
    } else if (hn === 'org') {
      const v = this.eval(r);
      if (v.st === INT) { this.org = v.v; this.hasOrg = true; } else this.err('org: unknown');
    } else if (hn === 'assert') {
      const v = this.eval(World.item(r, 0)[0]);
      if (v.st !== INT) this.err('assert: unknown');
      else if (v.v === 0n) this.err('assert failed');
    } else if (hn === 'ghost') this.setGhost(t);
    else if (hn === 'next' && t.length > 1 && this.under && t[1].k === ID) this.apply(r, depth, this.under);
    else this.apply(t, depth, null);
  }

  // ---------------------------------------------------------------- settling & isolated units
  settle(top: Node[], lastover: Shape | null): void {
    const it: Item[] = top.map((n) => ({ n, caps: null, hasd: false, d: 0n, path: '', lc: null, lg: 0 }));
    let quiet = 0;
    for (;;) {
      this.round++; this.changed = this.round === 1; this.moved = false; this.ndecreed = 0; this.flow++;
      this.pos = 0n; this.out = []; this.errs = []; this.scope = this.sy(''); this.shapes = null;
      if (lastover) lastover.older = null;
      for (let i = 0; i < top.length;) {
        const n = top[i];
        if (n.k === RULE) {
          const r = n.r!, h = (r.pat[0].t as { s: Sym }).s;
          r.older = h.rround === this.round ? h.rules : null;
          h.rules = r; h.rround = this.round; i++; continue;
        }
        if (n.k === SHAPE) {
          n.sh!.older = this.shapes; this.shapes = n.sh;
          if (lastover) lastover.older = this.shapes;
          i++; continue;
        }
        this.cell = i; this.count = 0; this.dyn = ''; this.under = null; this.hasOrg = false; this.at = n.w;
        const w = this.window(it.slice(i));
        if (w) { this.applyShape(w, 0); i += w.used; }
        else { this.exec(n, null, this.pos, '', 0); i++; }
        if (this.hasOrg) this.pos = this.org;
      }
      if (this.ndecreed !== this.lastNdecreed) this.changed = true;
      this.lastNdecreed = this.ndecreed;
      for (const m of this.gtab.values())
        for (const g of m.values()) {
          const v = g.round === this.round ? g.v : UNKV;
          if (!sameV(v, g.last)) this.changed = true;
          g.last = v;
        }
      for (const s of this.tab.values()) {
        if (s.round === this.round && !sameV(s.val, s.old)) this.changed = true;
        else if (s.ghost) {
          const v = this.greg(s);
          if (!sameV(v, s.glast)) this.changed = true;
          s.glast = v;
        }
      }
      if (!this.changed) break;
      quiet = this.moved ? 0 : quiet + 1;
      if (quiet > 64) die(null, 'counterfeit: these decrees never settle');
    }
  }
  loadUnit(path: string, prefix: Sym, depth: number, w: Where): void {
    const u = new World(this.ctx);
    u.load(path, depth);
    const top: Node[] = [];
    u.parse(top, 0, false);
    u.settle(top, null);
    if (u.errs.length) throw new FiatErrors(u.errs);
    let ub = '';
    for (const c of u.out) ub += String.fromCharCode(c);
    prefix.ubytes = ub;
    // Exports in bytewise name order (docs/MODEL.md), not symbol order (AGENTS rule 5). Names hold one byte per char.
    const ex = [...u.tab.values()].filter(s => s.round === u.round && s.val.st === INT && !s.name.includes('.') && !s.name.includes('~'));
    ex.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
    for (const s of ex) {
      const ts: Tok[] = [{ k: ID, s: this.sy('let'), local: false }, { k: ID, s: this.sy(`${prefix.name}.${s.name}`), local: false }];
      if (s.val.cls) ts.push({ k: OP, s: ':' }, { k: ID, s: this.sy(s.val.cls.name), local: false });
      ts.push({ k: OP, s: '=' }, { k: NUM, v: s.val.v });
      this.L.push([ts, w]);
    }
  }
}

/** Load and parse a program and its overlays without running it (Python parse_program).
 * Returns the world, top-level nodes, overlay nodes and the oldest overlay shape.
 * Units named by `use` are built while loading (SPEC 10.2). */
export function parseProgram(path: string, args: string[], overlays: string[], read: Reader): [World, Node[], Node[], Shape | null] {
  const ctx = new Ctx(read);
  const w = new World(ctx);
  w.load(path, 0);
  const top: Node[] = [];
  w.parse(top, 0, false);
  ctx.args = args;
  ctx.loadingOverlay = true;
  const over: Node[] = [];
  for (const p of [...ctx.srcOvers, ...overlays]) { w.L = []; w.load(p, 0); w.parse(over, 0, false); }
  ctx.loadingOverlay = false;
  return [w, top, over, linkProgram(w, over)];
}

/** Put overlay rules and shapes above the program's (SPEC 12). Returns the oldest overlay shape. */
export function linkProgram(w: World, over: Node[]): Shape | null {
  for (const n of over) {
    if (n.k === RULE) {
      const r = n.r!, h = (r.pat[0].t as { s: Sym }).s;
      r.over = true; r.older = h.over; h.over = r;
    } else if (n.k === SHAPE) { n.sh!.older = w.overshapes; w.overshapes = n.sh; }
    else die(n.w, 'an overlay holds only rules');
  }
  let lastover = w.overshapes;
  while (lastover && lastover.older) lastover = lastover.older;
  return lastover;
}

/** Settle a loaded program (from parseProgram or linkProgram). The image; throws FiatErrors. */
export function runProgram(w: World, top: Node[], lastover: Shape | null): Uint8Array {
  w.settle(top, lastover);
  if (w.errs.length) throw new FiatErrors(w.errs);
  return Uint8Array.from(w.out);
}

/** Assemble the file at path. Returns the image; throws FiatErrors or FiatDie. */
export function assemble(path: string, args: string[], overlays: string[], read: Reader): Uint8Array {
  const [w, top, , lastover] = parseProgram(path, args, overlays, read);
  return runProgram(w, top, lastover);
}
