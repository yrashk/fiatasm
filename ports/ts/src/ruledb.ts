// ruledb.ts – rule database (docs/RULEDB.md): a library's model plus the encoding forms learned from its rules.
//
// Layer: port L3, over the engine (L2), the model dump (L1) and the query trace (query.ts); mirrors
// ports/python/fiat/ruledb.py. Every port writes the same text for the same library;
// tests/ruledb_check.py compares them and checks the forms against the engine.
//
// A form is one way a rule encodes: the rules and arms that ran (its path), the bytes of a base statement,
// and per operand the bits it moves when one bit of the operand flips (columns). Each probe is its own build:
// LIB.fi's text with `org AT` and a statement appended (probe()). Probes are independent, so a Runner may run
// a batch in any order or in parallel (cli.ts spreads them over worker threads); the learner only sees the
// answers in probe order, so the database does not depend on scheduling.
//
// Invariants: no hash order or addresses reach the output; registers are sorted by value, then name
// (bytewise); operands are learned in pattern order, bits from 0 up. Operand values are unbounded BigInts,
// as Python's ints are (a seed may be -(1 << b), its flips leave 64 bits); text and output wrap them to 64.
// A probe's rules are matched to the library's by place (file and line), as the reference does.
import { die, FiatDie, FiatErrors } from './diag.ts';
import type { Where } from './diag.ts';
import type { Rule } from './nodes.ts';
import { linkProgram, parseProgram, runProgram } from './engine.ts';
import { below, first } from './exec.ts';
import { render, ruleId, shapeId, toks as modelToks } from './model.ts';
import { Trace, walk } from './query.ts';
import type { Frame } from './query.ts';
import { isMany } from './tokens.ts';
import type { Reader } from './world.ts';

export const VERSION = 'fiat-ruledb 2';
const AT = 0x10000n, AT2 = 0x11000n;   // where probes sit; the second tells pc-relative forms
const AT3 = 0x12344n;                  // where relative forms are checked again: not page aligned, so `$ & -4096` shows
const SEEDS = [0n, 1n, 2n, 4n, 8n];     // number operands at base: the first the library accepts
const MAX_FORMS = 32;                   // forms learned per rule
const BITS = 8;                         // bits of a number operand probed per step
const M64 = (1n << 64n) - 1n;

/** The biases K a relative operand of a form of nb bytes is tried with, in order: 0, nb (counting from the
 * statement's end), then 1 .. nb-1 by their lowest set bit, highest first (4 2 6 1 3 5 7 for 8 bytes). */
function biases(nb: number): bigint[] {
  const out = [0n];
  if (nb) out.push(BigInt(nb));
  let low = 1;
  while (low * 2 < nb) low *= 2;
  for (; low; low >>= 1) for (let c = low; c < nb; c += 2 * low) out.push(BigInt(c));
  return out;
}

/** v wrapped to a signed 64-bit value. */
const s64 = (v: bigint): bigint => BigInt.asIntN(64, v);

/** A 64-bit value as a Fiat number: hex, negative with a minus. */
export function num(v: bigint): string {
  v &= M64;
  if (v >> 63n && v !== 1n << 63n) return '-0x' + ((1n << 64n) - v).toString(16);
  return '0x' + v.toString(16);
}

const hexb = (b: Uint8Array): string => (b.length ? Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('') : '-');
const whereKey = (w: Where): string => `${w[0] === null ? '' : 'f' + w[0]}\0${w[1]}`;

/** What a probe needs besides its statement; plain data, so it crosses to worker threads. */
export interface Job {
  readonly path: string;
  readonly text: string;          // LIB.fi's text, ending in a newline
  readonly first: number;         // the line of the appended `org`
  readonly known: readonly string[];   // the places of the library's learned-from rules
}
export interface Probe { readonly text: string; readonly at: bigint }
/** A frame of a probe's path: a shape by identity, or a rule by place (id '' when the place is a library rule's) and arm. */
export type WireStep = { readonly s: string } | { readonly w: string; readonly id: string; readonly a: number };
export interface Wire { readonly bytes: Uint8Array; readonly path: readonly WireStep[] }
/** Runs a batch of probes; answers in probe order, null where a probe fails. */
export type Runner = (probes: readonly Probe[]) => Promise<(Wire | null)[]>;

/** One probe, alone: LIB.fi's text with `org AT` and the statement appended. null when it has diagnostics. */
export function probe(job: Job, known: ReadonlySet<string>, read: Reader, p: Probe): Wire | null {
  const text = `${job.text}org ${num(p.at)}\n${p.text}\n`;
  const { world, top, over } = parseProgram(job.path, [], [], (q) => (q === job.path ? text : read(q)));
  const last = linkProgram(world, over);
  const tr = new Trace();
  world.trace = tr;
  let image: Uint8Array;
  try {
    image = runProgram(world, top, last);
  } catch (e) {
    if (e instanceof FiatErrors || e instanceof FiatDie) return null;
    throw e;
  }
  for (const f of tr.roots)
    if (f.where !== null && f.where[0] === job.path && f.where[1] === job.first + 1) {
      const path: WireStep[] = [];
      const go = (g: Frame): void => {
        if (g.shape !== null) path.push({ s: shapeId(g.shape) });
        else if (g.rule !== null) {
          const k = whereKey(g.rule.at);
          path.push({ w: k, id: known.has(k) ? '' : ruleId(g.rule), a: g.arm });
        }
        for (const c of g.kids) go(c);
      };
      go(f);
      return { bytes: image.slice(f.out0, f.out1), path };
    }
  return null;
}

/** A frame of a path: a library rule (or one by identity alone) and its arm, or a shape. */
type Step = { readonly shape: string } | { readonly shape: null; readonly rule: Rule | null; readonly id: string; readonly arm: number };
interface Answer { readonly bytes: Uint8Array; readonly path: readonly Step[] }

/** The library, its register classes and a probe runner. */
class Lib {
  readonly job: Job;
  readonly rendered: string;
  readonly classes = new Map<string, [bigint, string][]>();
  readonly rules: Rule[];
  private readonly at = new Map<string, Rule>();
  private readonly ids = new Map<Rule, string>();
  private run1: Runner | null = null;

  constructor(path: string, read: Reader) {
    let text = read(path);
    if (text === null) die(null, `cannot read ${path}`);
    if (text && !text.endsWith('\n')) text += '\n';
    const prog = parseProgram(path, [], [], read);
    const { world: w, top, over } = prog;
    runProgram(w, top, linkProgram(w, over));
    this.rendered = render(prog);
    for (const s of w.syms.values()) {
      const v = s.val;
      if (v.kind === 'int' && v.cls !== null && v.rel === 0n) {
        let c = this.classes.get(v.cls.name);
        if (!c) { c = []; this.classes.set(v.cls.name, c); }
        c.push([v.v, s.name]);
      }
    }
    for (const c of this.classes.values()) c.sort((x, y) => (x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : x[1] < y[1] ? -1 : x[1] > y[1] ? 1 : 0));
    const live = new Set<Rule>();
    for (const s of w.syms.values())
      if (s.rules || s.over) for (let r = first(w, s); r; r = below(w, r, s)) live.add(r);
    this.rules = [];
    for (const n of walk([...top, ...over])) if (n.kind === 'rule' && live.has(n)) this.rules.push(n);
    for (const r of this.rules) this.at.set(whereKey(r.at), r);   // each probe parses afresh: rules are matched by place
    this.job = { path, text, first: text.split('\n').length, known: [...this.at.keys()] };
  }

  rid(r: Rule): string {
    let k = this.ids.get(r);
    if (k === undefined) { k = ruleId(r); this.ids.set(r, k); }
    return k;
  }

  setRunner(run: Runner): void { this.run1 = run; }

  async run(probes: readonly Probe[]): Promise<(Answer | null)[]> {
    if (!this.run1) throw new Error('no runner');
    return (await this.run1(probes)).map((x) => (x === null ? null : {
      bytes: x.bytes,
      path: x.path.map((p): Step => ('s' in p ? { shape: p.s }
        : { shape: null, rule: p.id === '' ? this.at.get(p.w) ?? null : null, id: p.id, arm: p.a })),
    }));
  }

  sig(path: readonly Step[]): string {
    return path.map((p) => (p.shape !== null ? `shape ${p.shape}` : `${p.rule ? this.rid(p.rule) : p.id} ${p.arm}`)).join(' / ');
  }
}

/** One operand of a rule's pattern: a register of class cls, or a number (cls null). */
interface Op { readonly name: string; readonly pos: number; readonly cls: string | null }

class Form {
  pc = false;
  cols: Map<number, Uint8Array>[] = [];
  regs: string[][] = [];
  neg: (bigint | null)[] = [];
  sign: (Uint8Array | null)[] = [];
  linear = true;
  rel = -1;                       // the relative operand of a pc form, or -1
  bias = 0n;                      // K: its offset counts from the statement's address + K
  off = 0n;                       // its base offset: its base value - (AT + K)
  readonly rule: Rule; readonly k: number; readonly sig: string; base: bigint[]; bytes: Uint8Array;
  readonly ops: readonly Op[];
  constructor(rule: Rule, k: number, sig: string, base: bigint[], bytes: Uint8Array, ops: readonly Op[]) {
    this.rule = rule; this.k = k; this.sig = sig; this.base = base; this.bytes = bytes; this.ops = ops;
  }

  /** Operand j's base in the space it is learned in: the offset for the relative operand. */
  b0(j: number): bigint { return j === this.rel ? this.off : this.base[j]; }

  /** The value operand j takes for x in its learned space, in a statement at at. */
  at(j: number, x: bigint, at: bigint = AT): bigint { return j === this.rel ? s64(at + this.bias + x) : x; }
}

/** A probe that kept its form's path: kind, operand, the value or bit, its bytes. */
type Hit = readonly [kind: string, j: number, x: bigint, bytes: Uint8Array];
/** A probe taken by the same rule on another path: (form index in generation, probe number), and what to add. */
type Seed = readonly [n: number, seq: number, rule: Rule, ops: readonly Op[], v: bigint[], got: Answer];

function xor(a: Uint8Array, b: Uint8Array): Uint8Array {   // as Python's zip: the shorter length
  const n = Math.min(a.length, b.length), o = new Uint8Array(n);
  for (let i = 0; i < n; i++) o[i] = a[i] ^ b[i];
  return o;
}
function same(a: Uint8Array | null, b: Uint8Array | null): boolean {
  if (a === null || b === null) return a === b;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}
const put = (base: readonly bigint[], j: number, v: bigint): bigint[] => { const x = [...base]; x[j] = v; return x; };
const ones = (x: bigint): number => { let n = 0; for (const c of (x < 0n ? -x : x).toString(2)) if (c === '1') n++; return n; };
function mask(cols: ReadonlyMap<number, Uint8Array>): bigint {
  let m = 0n;
  for (const i of cols.keys()) m |= 1n << BigInt(i);
  return m;
}
/** The bits below the highest learned bit that are not learned: a negative value must keep the base's. */
function gaps(cols: ReadonlyMap<number, Uint8Array>): bigint {
  if (!cols.size) return 0n;
  return ((1n << BigInt(Math.max(...cols.keys()))) - 1n) & ~mask(cols);
}
/** Base bytes with the columns of the set bits of d; null when a bit has no column. */
function pred(f: Form, cols: ReadonlyMap<number, Uint8Array>, d: bigint): Uint8Array | null {
  let out = f.bytes;
  d &= M64;
  for (let i = 0; d; d >>= 1n, i++)
    if (d & 1n) {
      const c = cols.get(i);
      if (!c) return null;
      out = xor(out, c);
    }
  return out;
}

type Plan = readonly [kind: string, j: number, x: bigint, vals: bigint[], at: bigint];
type Steps = Generator<Probe[], void, (Answer | null)[]>;

/** Learns the forms of every rule of a library, generation by generation (see ruledb.py's Learner). */
class Learner {
  readonly forms: Form[] = [];
  private readonly known = new Map<Rule, Map<string, Form>>();
  readonly lib: Lib;
  constructor(lib: Lib) { this.lib = lib; }

  /** The operands of r, or null when r cannot be learned (a gap, or a class without registers). */
  ops(r: Rule): Op[] | null {
    const o: Op[] = [];
    for (let i = 0; i < r.pat.length; i++) {
      const p = r.pat[i];
      if (p.lit) continue;
      if (isMany(p.cap)) return null;
      const c = p.cls !== null ? p.cls.name : null;
      if (c !== null && !this.lib.classes.has(c)) return null;
      o.push({ name: p.cap.name, pos: i, cls: c });
    }
    return o;
  }

  /** The statement r matches with operand values vals: registers by name, numbers as numbers. */
  text(r: Rule, ops: readonly Op[], vals: readonly bigint[]): string {
    const by = new Map<number, [Op, bigint]>();
    ops.forEach((o, i) => by.set(o.pos, [o, vals[i]]));
    return r.pat.map((p, i) => {
      const b = by.get(i);
      if (b) return b[0].cls !== null ? this.reg(b[0].cls, b[1]) : num(b[1]);
      return p.tok.kind === 'id' ? p.tok.sym.name : modelToks([p.tok]);
    }).join(' ');
  }

  cls(c: string): [bigint, string][] {
    const x = this.lib.classes.get(c);
    if (!x) throw new Error(`no class ${c}`);
    return x;
  }

  reg(c: string, v: bigint): string {
    for (const [x, n] of this.cls(c)) if (x === v) return n;
    throw new Error(`no register ${v} in ${c}`);
  }

  order(c: string, n: string): number { return this.cls(c).findIndex((x) => x[1] === n); }

  async learn(): Promise<Form[]> {
    const lib = this.lib;
    const todo: [Rule, Op[], bigint[][]][] = [];
    for (const r of lib.rules) {
      const ops = this.ops(r);
      if (ops === null) continue;
      todo.push([r, ops, SEEDS.map((s) => ops.map((o) => (o.cls !== null ? this.cls(o.cls)[0][0] : s)))]);
    }
    const res = await lib.run(todo.flatMap(([r, ops, seeds]) => seeds.map((v) => ({ text: this.text(r, ops, v), at: AT }))));
    let gen: Form[] = [];
    let i = 0;
    for (const [r, ops, seeds] of todo) {
      for (let k = 0; k < seeds.length; k++) {
        const got = res[i + k];
        const p0 = got?.path[0];
        if (got && p0 && p0.shape === null && p0.rule === r) { this.add(r, ops, seeds[k], got, gen); break; }
      }
      i += seeds.length;
    }
    while (gen.length) {
      const seedsOf: Seed[] = [];
      let steps: Steps[] = gen.map((f, n) => this.steps(f, n, seedsOf));
      let asks: Probe[][] = steps.map((g) => { const x = g.next(); if (x.done) throw new Error('no first step'); return x.value; });
      while (steps.length) {
        const all = await lib.run(asks.flat());
        const nsteps: Steps[] = [], nasks: Probe[][] = [];
        let k = 0;
        steps.forEach((g, m) => {
          const part = all.slice(k, k + asks[m].length);
          k += asks[m].length;
          const x = g.next(part);
          if (!x.done) { nsteps.push(g); nasks.push(x.value); }
        });
        steps = nsteps; asks = nasks;
      }
      seedsOf.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
      gen = [];
      for (const [, , r, ops, v, got] of seedsOf) this.add(r, ops, v, got, gen);
    }
    const idx = new Map<Rule, number>(lib.rules.map((r, n): [Rule, number] => [r, n]));
    this.forms.sort((a, b) => (idx.get(a.rule) ?? 0) - (idx.get(b.rule) ?? 0) || a.k - b.k);
    return this.forms;
  }

  add(r: Rule, ops: readonly Op[], v: readonly bigint[], got: Answer, gen: Form[]): void {
    const sig = this.lib.sig(got.path);
    let forms = this.known.get(r);
    if (!forms) { forms = new Map(); this.known.set(r, forms); }
    if (forms.has(sig) || forms.size >= MAX_FORMS) return;
    const f = new Form(r, forms.size, sig, [...v], got.bytes, ops);
    forms.set(sig, f);
    this.forms.push(f);
    gen.push(f);
  }

  /** A form's probes, step by step: yields probe lists and is sent the answers (ruledb.py's steps: step 1
   * with the pc and moved-base probes; a pc form with a moved base learns again over its relative operand's
   * offset, with K = 0 and then the next of biases() while it is not linear). */
  *steps(f: Form, n: number, seedsOf: Seed[]): Steps {
    const lib = this.lib, ops = f.ops;
    let seq = 0;
    const nums: number[] = [];
    ops.forEach((o, j) => { if (o.cls === null) nums.push(j); });
    const orig: [bigint[], Uint8Array] = [[...f.base], f.bytes];
    const first: Plan[] = [['pc', -1, 0n, f.base, AT2]];
    for (const j of nums) first.push(['shift', j, 0n, put(f.base, j, s64(f.base[j] + AT2 - AT)), AT2]);
    const moved: number[] = [];
    for (const k of [null, ...biases(f.bytes.length)]) {
      if (k !== null) {
        f.base = [...orig[0]]; f.bytes = orig[1];
        f.rel = moved[0]; f.bias = k;
        const r0: (Answer | null)[] = yield [{ text: this.text(f.rule, ops, put(f.base, f.rel, s64(AT + k))), at: AT }];
        const g0 = r0[0];
        if (g0 !== null && g0.bytes.length === f.bytes.length && lib.sig(g0.path) === f.sig) {
          f.base[f.rel] = s64(AT + k); f.bytes = g0.bytes;
        }
        f.off = s64(f.base[f.rel] - AT - k);
        f.cols = []; f.regs = []; f.neg = []; f.sign = [];
      }
      const hits: Hit[] = [];
      const bitLo = new Map<number, number>(nums.map((j): [number, number] => [j, 0]));
      const negLo = new Map(bitLo);
      const seen = new Map<number, boolean>(nums.map((j): [number, boolean] => [j, false]));
      let plan: Plan[] = k === null ? first : [];
      ops.forEach((o, j) => {
        if (o.cls !== null) for (const [v] of this.cls(o.cls)) if (v !== f.base[j]) plan.push(['reg', j, v, put(f.base, j, v), AT]);
      });
      for (;;) {
        for (const j of [...bitLo.keys()].sort((a, b) => a - b)) {
          const lo = bitLo.get(j) ?? 0;
          for (let b = lo; b < Math.min(lo + BITS, 64); b++) plan.push(['bit', j, BigInt(b), put(f.base, j, f.at(j, f.b0(j) ^ (1n << BigInt(b)))), AT]);
        }
        for (const j of [...negLo.keys()].sort((a, b) => a - b)) {
          const lo = negLo.get(j) ?? 0;
          for (let b = lo; b < Math.min(lo + BITS, 64); b++) plan.push(['neg', j, BigInt(b), put(f.base, j, f.at(j, -(1n << BigInt(b)))), AT]);
        }
        const res: (Answer | null)[] = yield plan.map((p) => ({ text: this.text(f.rule, ops, p[3]), at: p[4] }));
        const win = new Map<string, [bigint, boolean][]>();
        plan.forEach((p, m) => {
          const got = res[m];
          const key = seq++;
          if (p[0] === 'pc') {
            f.pc = got === null || !same(got.bytes, f.bytes) || lib.sig(got.path) !== f.sig;
            return;
          }
          if (p[0] === 'shift') {
            if (got !== null && same(got.bytes, f.bytes) && lib.sig(got.path) === f.sig) moved.push(p[1]);
            return;
          }
          const p0 = got?.path[0];
          const ok = got !== null && p0 !== undefined && p0.shape === null && p0.rule === f.rule;
          const keeps = ok && got.bytes.length === f.bytes.length && lib.sig(got.path) === f.sig;
          if (keeps) hits.push([p[0], p[1], p[2], got.bytes]);
          else if (ok) seedsOf.push([n, key, f.rule, ops, p[3], got]);
          const wk = `${p[0]} ${p[1]}`;
          let w = win.get(wk);
          if (!w) { w = []; win.set(wk, w); }
          w.push([p[2], keeps]);
        });
        plan = [];
        if (k === null && f.pc) break;
        for (const j of [...bitLo.keys()]) {
          const w = (win.get(`bit ${j}`) ?? []).map((x) => x[1]);
          const lo = bitLo.get(j) ?? 0;
          if (w.some((x) => x)) seen.set(j, true);
          if ((seen.get(j) && !w.some((x) => x)) || lo + BITS >= 64) bitLo.delete(j);
          else bitLo.set(j, lo + BITS);
        }
        for (const j of [...negLo.keys()]) {
          let low: bigint | null = null;
          for (const h of hits) if (h[0] === 'bit' && h[1] === j && (low === null || h[2] < low)) low = h[2];
          const w = (win.get(`neg ${j}`) ?? []).filter((x) => x[0] >= (low ?? 0n)).map((x) => x[1]);
          const lo = negLo.get(j) ?? 0;
          if (!w.every((x) => x) || lo + BITS >= 64) negLo.delete(j);
          else negLo.set(j, lo + BITS);
        }
        if (!bitLo.size && !negLo.size) break;
      }
      if (k === null && f.pc) {
        if (!moved.length) return;
        continue;
      }
      this.fit(f, hits);
      const [v, want] = this.full(f);
      const asks: Probe[] = [{ text: this.text(f.rule, ops, v), at: AT }];
      if (f.rel >= 0) asks.push({ text: this.text(f.rule, ops, put(v, f.rel, f.at(f.rel, f.b0(f.rel) ^ mask(f.cols[f.rel]), AT3))), at: AT3 });
      else asks.push({ text: asks[0].text, at: ~AT });
      const res: (Answer | null)[] = yield asks;
      f.linear = res.every((got) => got !== null && same(got.bytes, want) && lib.sig(got.path) === f.sig);
      const used = new Uint8Array(f.bytes.length);
      for (const cols of f.cols) for (const column of cols.values()) {
        for (let i = 0; i < column.length; i++) {
          if (used[i] & column[i]) f.linear = false;
          used[i] |= column[i];
        }
      }
      if (f.linear || f.rel < 0) return;
    }
  }

  /** Columns, registers and negative ranges of a form from the probes that kept its path. */
  fit(f: Form, hits: readonly Hit[]): void {
    f.ops.forEach((o, j) => {
      const mine = hits.filter((h) => h[1] === j);
      const cols = new Map<number, Uint8Array>();
      if (o.cls !== null) {
        const c = o.cls;
        for (const h of mine) {
          const d = h[2] ^ f.base[j];
          if ((d & (d - 1n)) === 0n) {
            const i = d.toString(2).length - 1;
            if (!cols.has(i)) cols.set(i, xor(h[3], f.bytes));
          }
        }
        const ok = [this.reg(c, f.base[j])];
        for (const h of mine) if (same(pred(f, cols, h[2] ^ f.base[j]), h[3])) ok.push(this.reg(c, h[2]));
        f.cols.push(cols);
        f.regs.push([...new Set(ok)].sort((a, b) => this.order(c, a) - this.order(c, b)));
        f.neg.push(null); f.sign.push(null);
        return;
      }
      for (const h of mine) if (h[0] === 'bit') cols.set(Number(h[2]), xor(h[3], f.bytes));
      f.cols.push(cols); f.regs.push([]);
      const negs = new Map<number, Uint8Array>();
      for (const h of mine) if (h[0] === 'neg') negs.set(Number(h[2]), h[3]);
      let sign: Uint8Array | null = null, low: bigint | null = null;
      const m = mask(cols), g = gaps(cols), lo = cols.size ? Math.min(...cols.keys()) : 0, b0 = f.b0(j);
      const p = pred(f, cols, (-(1n << BigInt(lo)) ^ b0) & m);
      const n0 = negs.get(lo);
      if (n0 && p !== null) {
        sign = xor(p, n0);
        for (let b = lo; b < 64; b++) {
          const nb = negs.get(b);
          if (!nb || ((-(1n << BigInt(b)) ^ b0) & g)) break;
          const q = pred(f, cols, (-(1n << BigInt(b)) ^ b0) & m);
          if (q === null || !same(xor(q, sign), nb)) break;
          low = -(1n << BigInt(b));
        }
      }
      f.neg.push(low); f.sign.push(low !== null ? sign : null);
    });
  }

  /** Every operand set as far as the form allows, and the bytes the form predicts for it. */
  full(f: Form): [bigint[], Uint8Array] {
    const v = [...f.base];
    let want = f.bytes;
    f.ops.forEach((o, j) => {
      let x: bigint;
      if (o.cls !== null) {
        const c = o.cls;
        const vals = f.regs[j].map((r) => this.cls(c)[this.order(c, r)][0]);
        x = vals[0];
        for (const y of vals.slice(1)) {
          const a = ones(y ^ f.base[j]), b = ones(x ^ f.base[j]);
          if (a > b || (a === b && -y > -x)) x = y;
        }
      } else x = f.b0(j) ^ mask(f.cols[j]);
      const p = pred(f, f.cols[j], x ^ f.b0(j));
      if (p === null) throw new Error('full: no prediction');
      want = xor(want, xor(p, f.bytes));
      v[j] = f.at(j, x);
    });
    return [v, want];
  }
}

/** Runs probes one after another on this thread. */
export function inline(job: Job, read: Reader): Runner {
  const known = new Set(job.known);
  return (probes) => Promise.resolve(probes.map((p) => probe(job, known, read, p)));
}

/** The rule database of the library at path, as latin-1 text. runner(job) gives the batch runner; the default
 * runs every probe on this thread. */
export async function build(path: string, read: Reader, runner: (job: Job) => Runner = (job) => inline(job, read)): Promise<string> {
  const lib = new Lib(path, read);
  const many = runner(lib.job), one = inline(lib.job, read);
  lib.setRunner((probes) => (probes.length < 64 ? one(probes) : many(probes)));
  const forms = await new Learner(lib).learn();
  const out = [VERSION, ...lib.rendered.split('\n').slice(0, -1)];
  for (const c of [...lib.classes.keys()].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0))) {
    out.push(`class ${c}`);
    for (const [v, n] of lib.classes.get(c) ?? []) out.push(`  reg ${num(v)} ${n}`);
  }
  out.push('forms');
  for (const f of forms) {
    out.push(`form ${lib.rid(f.rule)} ${f.k}`);
    out.push(`  path ${f.sig}`);
    out.push(`  bytes ${hexb(f.bytes)}`);
    if (f.pc && f.rel < 0) { out.push('  pc'); continue; }
    f.ops.forEach((o, j) => {
      if (o.cls !== null) {
        const c = lib.classes.get(o.cls) ?? [];
        out.push(`  op ${o.name} ${o.cls} base ${c[c.findIndex((x) => x[0] === f.base[j])][1]}`);
        out.push('    regs ' + f.regs[j].join(' '));
      } else if (j === f.rel) out.push(`  op ${o.name} num rel ${f.bias} base ${num(f.off)}`);
      else out.push(`  op ${o.name} num base ${num(f.base[j])}`);
      for (const i of [...f.cols[j].keys()].sort((a, b) => a - b)) out.push(`    col ${i} ${hexb(f.cols[j].get(i) ?? new Uint8Array())}`);
      const neg = f.neg[j], sign = f.sign[j];
      if (o.cls === null && neg !== null && sign !== null) out.push(`    neg ${num(neg)} sign ${hexb(sign)}`);
    });
    out.push(`  linear ${f.linear ? 1 : 0}`);
  }
  out.push('end');
  return out.map((l) => l + '\n').join('');
}
