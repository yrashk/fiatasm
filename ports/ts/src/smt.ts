// smt.ts – SMT-LIB2 export of a statement's meaning (docs/SIMULATE.md section 6).
//
// Layer: port L5. Mirrors ports/python/fiat/smt.py term for term, so the text is byte-identical. The bound IR
// runs symbolically: inputs are declared constants, every compound term gets a name (`(define-fun t.N () SORT
// TERM)`, the same sort and text always the same name, numbered in the order terms are built). Terms whose
// operands are all constants fold with the interpreter's operations (meanings.ts). `if` runs both arms and
// merges the state with `ite`. A value is a bigint (a constant) or the name of a (_ BitVec 64) term; a Bool
// is 'true', 'false' or a name. Arguments are evaluated left to right, as in the Python reference, since the
// order terms are built in is the order they are numbered in.
//
// Names: in.r.FILE.N and in.s.NAME (registers and scalars read), in.mem, undef.N (free), out.pc, out.trap
// (0, or K for the K-th trap reason in the header), out.r.FILE.N and out.s.NAME (each register and scalar
// the meaning may write), out.mem (if it may store). The logic is QF_ABVFP with floating point, else QF_ABV.
import * as ieee from './ieee754.ts';
import { M, MeansError, binop as mbinop, call as mcall, unop as munop } from './meanings.ts';
import type { Ex, Lib, St } from './meanings.ts';

type V = bigint | string;
const BV = '(_ BitVec 64)';
const B8 = '(_ BitVec 8)';
const MEM = '(Array (_ BitVec 64) (_ BitVec 8))';
const RMS = ['RNE', 'RTZ', 'RTN', 'RTP', 'RNA'];
const FPF: ReadonlyMap<bigint, readonly [number, number]> = new Map([[32n, [8, 24]], [64n, [11, 53]]]);

export function bv(v: bigint, w = 64): string {
  const x = v & ((1n << BigInt(w)) - 1n);
  return w % 4 === 0 ? '#x' + x.toString(16).padStart(w / 4, '0') : '#b' + x.toString(2).padStart(w, '0');
}

/** An operation the interpreter faults on: it exports as a fresh undef.N. */
class SmtFault extends Error {}

/** The script: declarations and named definitions in order. */
class Out {
  readonly lines: string[] = [];
  private readonly names = new Map<string, string>();
  private n = 0;
  private undefs = 0;
  fp = false;

  name(sort: string, term: string): string {
    const key = sort + '\u0000' + term;
    let nm = this.names.get(key);
    if (nm === undefined) {
      nm = `t.${++this.n}`;
      this.lines.push(`(define-fun ${nm} () ${sort} ${term})`);
      this.names.set(key, nm);
    }
    return nm;
  }

  declare(nm: string, sort: string): string {
    this.lines.push(`(declare-const ${nm} ${sort})`);
    return nm;
  }

  undef(): string { return this.declare(`undef.${++this.undefs}`, BV); }
}

const rkey = (f: string, i: bigint): string => `${f}\t${i}`;
const unkey = (k: string): [string, bigint] => { const t = k.indexOf('\t'); return [k.slice(0, t), BigInt(k.slice(t + 1))]; };

/** Registers, scalars, temporaries, memory, next pc and trap code of one path. */
class State {
  R = new Map<string, V>();
  S = new Map<string, V>();
  T = new Map<string, V>();
  mem: string | null = null;
  npc: V | null = null;
  trap: V = 0n;

  copy(): State {
    const c = new State();
    c.R = new Map(this.R); c.S = new Map(this.S); c.T = new Map(this.T);
    c.mem = this.mem; c.npc = this.npc; c.trap = this.trap;
    return c;
  }
}

const isInt = (v: V): v is bigint => typeof v === 'bigint';

export class Exporter {
  readonly o = new Out();
  private readonly inputs = new Map<string, string>();
  readonly traps: string[] = [];
  private readonly wroteR = new Set<string>();
  private readonly wroteS = new Set<string>();
  private stored = false;
  private readonly fileOrder = new Map<string, number>();
  private readonly scalarOrder = new Map<string, number>();
  readonly here: bigint;
  readonly lib: Lib;
  readonly size: bigint;

  constructor(lib: Lib, here: bigint, size: bigint) {
    this.lib = lib; this.size = size;
    this.here = here & M;
    [...lib.files.keys()].forEach((f, k) => this.fileOrder.set(f, k));
    [...lib.scalars.keys()].forEach((n, k) => this.scalarOrder.set(n, k));
  }

  // ---- terms

  t(v: V): string { return isInt(v) ? bv(v) : v; }
  mk(term: string): string { return this.o.name(BV, term); }
  /** A Bool term, named. */
  mkb(term: string): string { return this.o.name('Bool', term); }

  b2v(c: string): V {
    if (c === 'true') return 1n;
    if (c === 'false') return 0n;
    return this.mk(`(ite ${c} ${bv(1n)} ${bv(0n)})`);
  }

  /** c a Bool term; a, b values. */
  ite(c: string, a: V, b: V): V {
    if (a === b) return a;
    if (c === 'true') return a;
    if (c === 'false') return b;
    return this.mk(`(ite ${c} ${this.t(a)} ${this.t(b)})`);
  }

  /** The Bool `v != 0`. */
  nz(v: V): string {
    if (isInt(v)) return v ? 'true' : 'false';
    return this.mkb(`(distinct ${v} ${bv(0n)})`);
  }

  eqb(a: V, b: V): string {
    if (isInt(a) && isInt(b)) return a === b ? 'true' : 'false';
    return this.mkb(`(= ${this.t(a)} ${this.t(b)})`);
  }

  notb(c: string): string { return c === 'true' ? 'false' : c === 'false' ? 'true' : this.mkb(`(not ${c})`); }

  andb(...cs0: string[]): string {
    const cs = cs0.filter((c) => c !== 'true');
    if (cs.includes('false')) return 'false';
    if (!cs.length) return 'true';
    return cs.length === 1 ? cs[0] : this.mkb(`(and ${cs.join(' ')})`);
  }

  orb(...cs0: string[]): string {
    const cs = cs0.filter((c) => c !== 'false');
    if (cs.includes('true')) return 'true';
    if (!cs.length) return 'false';
    return cs.length === 1 ? cs[0] : this.mkb(`(or ${cs.join(' ')})`);
  }

  private input(key: string, nm: string, sort = BV): string {
    let s = this.inputs.get(key);
    if (s === undefined) { s = this.o.declare(nm, sort); this.inputs.set(key, s); }
    return s;
  }

  reg(st: State, f: string, i: bigint): V {
    const k = rkey(f, i);
    if (!st.R.has(k)) {
      const F = this.lib.files.get(f);
      if (!F || i >= F[0]) throw new MeansError('cannot compile ? (unknown register or state)');
      st.R.set(k, this.input('r' + k, `in.r.${f}.${i}`));
    }
    return st.R.get(k)!;
  }

  scalar(st: State, n: string): V {
    if (!st.S.has(n)) {
      if (!this.lib.scalars.has(n)) throw new MeansError('cannot compile ? (unknown register or state)');
      st.S.set(n, this.input('s' + n, `in.s.${n}`));
    }
    return st.S.get(n)!;
  }

  memory(st: State): string {
    if (st.mem === null) st.mem = this.input('mem', 'in.mem', MEM);
    return st.mem;
  }

  // ---- integer operations

  binop(o: string, a: V, b: V): V {
    if (isInt(a) && isInt(b)) {
      const v = mbinop(o, a, b);
      return v === null ? this.o.undef() : v;
    }
    const A = this.t(a), B = this.t(b);
    const ops: Record<string, string> = { '+': 'bvadd', '-': 'bvsub', '*': 'bvmul', '&': 'bvand', '|': 'bvor', '^': 'bvxor', '<<': 'bvshl', '>>': 'bvashr' };
    if (o in ops) return this.mk(`(${ops[o]} ${A} ${B})`);
    const cmp: Record<string, string> = { '==': '=', '!=': 'distinct', '<': 'bvslt', '<=': 'bvsle', '>': 'bvsgt', '>=': 'bvsge' };
    if (o in cmp) return this.b2v(this.mkb(`(${cmp[o]} ${A} ${B})`));
    if (o === '/' || o === '%') {
      const q = this.mk(`(${o === '/' ? 'bvsdiv' : 'bvsrem'} ${A} ${B})`);
      return this.ite(this.eqb(b, 0n), this.o.undef(), q);
    }
    throw new MeansError(`bad operator ${o}`);
  }

  unop(o: string, a: V): V {
    if (isInt(a)) return munop(o, a);
    if (o === '-') return this.mk(`(bvneg ${a})`);
    if (o === '~') return this.mk(`(bvnot ${a})`);
    return this.b2v(this.mkb(`(= ${a} ${bv(0n)})`));
  }

  const(v: V, what: string): bigint {
    if (!isInt(v)) throw new MeansError(`SMT: ${what} must be a constant`);
    return v;
  }

  /** sext/zext of the low n bits, n a constant 1..64 (0 for zext). */
  ext(f: string, n: bigint, x: V): V {
    if (n === 64n) return x;
    if (n === 0n) return 0n;
    return this.mk(`((_ ${f === 'sext' ? 'sign' : 'zero'}_extend ${64n - n}) ((_ extract ${n - 1n} 0) ${this.t(x)}))`);
  }

  call(st: State | null, f: string, a: V[]): V {
    if (f !== 'load' && a.every(isInt)) {
      let v: bigint | null;
      try { v = mcall(f, a as bigint[]); } catch (e) {
        if (e instanceof MeansError) return this.o.undef();   // the interpreter faults: the export says nothing
        throw e;
      }
      return v === null ? this.o.undef() : v & M;
    }
    const T = a.map((x) => this.t(x));
    if (f === 'sext' || f === 'zext') {
      const n = a[0];
      if (isInt(n)) {
        if ((f === 'sext' && !(1n <= n && n <= 64n)) || n > 64n) return this.o.undef();
        return this.ext(f, n, a[1]);
      }
      if (f === 'zext')
        return this.ite(this.mkb(`(bvuge ${T[0]} ${bv(64n)})`), a[1], this.binop('&', a[1], this.binop('-', this.binop('<<', 1n, n), 1n)));
      const sh = this.binop('-', 64n, n);
      return this.binop('>>', this.binop('<<', a[1], sh), sh);
    }
    if (f === 'ult' || f === 'ule') return this.b2v(this.mkb(`(bv${f} ${T[0]} ${T[1]})`));
    if (f === 'lshr') return this.mk(`(bvlshr ${T[0]} ${T[1]})`);
    if (f === 'udiv' || f === 'urem') {
      const q = this.mk(`(bv${f} ${T[0]} ${T[1]})`);
      return this.ite(this.eqb(a[1], 0n), this.o.undef(), q);
    }
    if (f === 'mulh' || f === 'mulhu' || f === 'mulhsu') {
      const x = f === 'mulh' || f === 'mulhsu' ? 'sign' : 'zero';
      const y = f === 'mulh' ? 'sign' : 'zero';
      return this.mk(`((_ extract 127 64) (bvmul ((_ ${x}_extend 64) ${T[0]}) ((_ ${y}_extend 64) ${T[1]})))`);
    }
    if (f === 'udiv128' || f === 'urem128' || f === 'sdiv128' || f === 'srem128') {
      const op = { udiv128: 'bvudiv', urem128: 'bvurem', sdiv128: 'bvsdiv', srem128: 'bvsrem' }[f];
      const x = f[0] === 's' ? 'sign' : 'zero';
      const q = this.mk(`((_ extract 63 0) (${op} (concat ${T[0]} ${T[1]}) ((_ ${x}_extend 64) ${T[2]})))`);
      return this.ite(this.eqb(a[2], 0n), this.o.undef(), q);
    }
    if (f === 'load') {
      const n = this.const(a[0], 'the width of load');
      const mem = this.memory(st!);
      const parts: string[] = [];
      for (let k = 0n; k < n && k < 8n; k++) parts.push(this.o.name(B8, `(select ${mem} ${this.t(this.binop('+', a[1], k))})`));
      if (!parts.length) return 0n;
      const v = parts.length === 1 ? parts[0] : this.o.name(`(_ BitVec ${8 * parts.length})`, `(concat ${[...parts].reverse().join(' ')})`);
      return parts.length === 8 ? v : this.mk(`((_ zero_extend ${64 - 8 * parts.length}) ${v})`);
    }
    if (f === 'clz' || f === 'ctz') {
      let v: V = 64n;
      for (let k = 63; k >= 0; k--) {
        const i = f === 'clz' ? 63 - k : k;
        v = this.ite(this.mkb(`(= ((_ extract ${i} ${i}) ${T[0]}) #b1)`), BigInt(k), v);
      }
      return v;
    }
    if (f === 'cpop') {
      const xs: string[] = [];
      for (let i = 0; i < 64; i++) xs.push(`((_ zero_extend 63) ((_ extract ${i} ${i}) ${T[0]}))`);
      return this.mk('(bvadd ' + xs.join(' ') + ')');
    }
    if (f === 'clmul' || f === 'clmulh' || f === 'clmulr') {
      const w = this.o.name('(_ BitVec 128)', `((_ zero_extend 64) ${T[0]})`);
      let acc = '(_ bv0 128)';
      for (let i = 0; i < 64; i++)
        acc = this.o.name('(_ BitVec 128)', `(bvxor ${acc} (ite (= ((_ extract ${i} ${i}) ${T[1]}) #b1) (bvshl ${w} (_ bv${i} 128)) (_ bv0 128)))`);
      const [hi, lo] = { clmul: [63, 0], clmulh: [127, 64], clmulr: [126, 63] }[f];
      return this.mk(`((_ extract ${hi} ${lo}) ${acc})`);
    }
    if (f === 'crc32') {
      const nb = this.const(a[3], 'the byte count of crc32');
      if (nb > 1n << 20n) return this.o.undef();
      let acc = this.binop('&', a[1], 0xFFFFFFFFn);
      const n = 8 * Number(nb);
      for (let k = 0; k < n; k++) {
        if (k < 64) acc = this.binop('^', acc, this.binop('&', this.call(st, 'lshr', [a[2], BigInt(k)]), 1n));
        acc = this.binop('^', this.call(st, 'lshr', [acc, 1n]), this.ite(this.nz(this.binop('&', acc, 1n)), a[0], 0n));
      }
      return acc;
    }
    if (f === 'fits') {
      const n = this.const(a[0], 'the width of fits');
      if (n === 0n) return this.o.undef();
      if (n >= 64n) return 1n;
      return this.b2v(this.eqb(this.ext('sext', n, a[1]), a[1]));
    }
    if (f === 'decodebitmasks') return this.bitmasks(a);
    const exc = f.startsWith('fexc.');
    if (exc || ieee.arity(f) >= 0) {
      try {
        return new FP(this, exc ? f.slice(5) : f, a).compute()[exc ? 1 : 0];
      } catch (e) {
        if (e instanceof SmtFault) return this.o.undef();
        throw e;
      }
    }
    throw new MeansError(f);
  }

  /** decodebitmasks(N, immr, imms), not all constant: a case per element size. Reserved encodings and N above
   * 1 (a fault in the interpreter) give a fresh undef. */
  bitmasks(a: V[]): V {
    const [N, immr, imms] = a;
    const bad = this.o.undef();
    const cases: V[] = [];
    for (let L = 1n; L <= 6n; L++) {
      const levels = (1n << L) - 1n, esize = 1n << L;
      const S = this.binop('&', imms, levels);
      const R = this.binop('&', immr, levels);
      const welem = this.binop('-', this.binop('<<', 1n, this.binop('+', S, 1n)), 1n);
      const emask = esize === 64n ? M : (1n << esize) - 1n;
      const rot = this.binop('&', this.binop('|', this.call(null, 'lshr', [welem, R]), this.binop('<<', welem, this.binop('-', esize, R))), emask);
      let rep = 0n;
      for (let k = 0n; k < 64n; k += esize) rep += 1n << k;
      rep &= M;
      cases.push(this.ite(this.eqb(S, levels), bad, this.binop('*', rot, rep)));
    }
    let v: V = bad;                 // N = 0: the highest clear bit of imms (5..1) picks the size
    for (let L = 1n; L <= 5n; L++) v = this.ite(this.nz(this.binop('&', this.unop('~', imms), 1n << L)), cases[Number(L) - 1], v);
    return this.ite(this.eqb(N, 1n), cases[5], this.ite(this.eqb(N, 0n), v, bad));
  }

  // ---- expressions and statements

  ex(st: State, x: Ex): V {
    switch (x[0]) {
      case 'k': return x[1];
      case 'pc': return this.here;
      case 'pcn': return (this.here + this.size) & M;
      case 'tmp': return st.T.get(x[1]) ?? 0n;
      case 'st': return this.scalar(st, x[1]);
      case 'reg': {
        const v = this.reg(st, x[1], x[2]);
        const lo = x[3], bits = x[4];
        if (lo === 0n && bits === 64n) return v;
        return this.binop('&', this.call(st, 'lshr', [v, lo]), (1n << bits) - 1n);
      }
      case 'undef': return this.o.undef();
      case 'un': return this.unop(x[1], this.ex(st, x[2]));
      case 'bin': { const a = this.ex(st, x[2]); return this.binop(x[1], a, this.ex(st, x[3])); }
      case 'call': return this.call(st, x[1], x[2].map((a) => this.ex(st, a)));
      default: throw new MeansError('cannot compile ? (unknown register or state)');
    }
  }

  store(st: State, n0: V, a: V, v: V): void {
    const n = this.const(n0, 'the width of store');
    let mem = this.memory(st);
    for (let k = 0n; k < n; k++) {
      const byte = k < 8n ? this.o.name(B8, `((_ extract ${8n * k + 7n} ${8n * k}) ${this.t(v)})`) : bv(0n, 8);
      mem = this.o.name(MEM, `(store ${mem} ${this.t(this.binop('+', a, k))} ${byte})`);
    }
    st.mem = mem;
    this.stored = true;
  }

  body(st: State, b: readonly St[]): void {
    for (const x of b) {
      switch (x[0]) {
        case 'trap':
          if (!this.traps.includes(x[1])) this.traps.push(x[1]);
          st.trap = BigInt(this.traps.indexOf(x[1]) + 1);
          break;
        case 'store': {
          const n = this.ex(st, x[1]), a = this.ex(st, x[2]), v = this.ex(st, x[3]);
          this.store(st, n, a, v);
          break;
        }
        case 'if': {
          const c = this.nz(this.ex(st, x[1]));
          if (c === 'true') this.body(st, x[2]);
          else if (c === 'false') this.body(st, x[3]);
          else {
            const th = st.copy(), el = st.copy();
            this.body(th, x[2]);
            this.body(el, x[3]);
            this.merge(st, c, th, el);
          }
          break;
        }
        case 'wpc': st.npc = this.ex(st, x[1]); break;
        case 'wtmp': st.T.set(x[1], this.ex(st, x[2])); break;
        case 'wst': {
          const v = this.ex(st, x[2]);
          if (!this.lib.scalars.has(x[1])) throw new MeansError('cannot compile ? (unknown register or state)');
          st.S.set(x[1], this.binop('&', v, (1n << this.lib.scalars.get(x[1])!) - 1n));
          this.wroteS.add(x[1]);
          break;
        }
        case 'wreg': {
          const [, f, i, lo, bits, mode, e] = x;
          const v = this.ex(st, e);
          const F = this.lib.files.get(f);
          if (!F || i >= F[0]) throw new MeansError('cannot compile ? (unknown register or state)');
          const mask = (1n << bits) - 1n;
          let nv: V;
          if (lo === 0n && bits === 64n) nv = v;
          else if (mode === 'zext') nv = this.binop('<<', this.binop('&', v, mask), lo);
          else if (mode === 'sext') nv = this.ext('sext', bits, v);
          else {
            const mk = (mask << lo) & M;
            nv = this.binop('|', this.binop('&', this.reg(st, f, i), M ^ mk), this.binop('&', this.binop('<<', v, lo), mk));
          }
          st.R.set(rkey(f, i), nv);
          this.wroteR.add(rkey(f, i));
          break;
        }
        default: throw new MeansError('cannot compile ? (unknown register or state)');
      }
    }
  }

  private regOrder = (x: string, y: string): number => {
    const [fx, ix] = unkey(x), [fy, iy] = unkey(y);
    const d = this.fileOrder.get(fx)! - this.fileOrder.get(fy)!;
    return d || (ix < iy ? -1 : ix > iy ? 1 : 0);
  };
  private scalarCmp = (x: string, y: string): number => this.scalarOrder.get(x)! - this.scalarOrder.get(y)!;

  /** st = ite(c, th, el), field by field in a fixed order: pc, trap, registers (file, index), scalars
   * (declaration order), temporaries (by name), memory. */
  merge(st: State, c: string, th: State, el: State): void {
    const pcn = (this.here + this.size) & M;
    const a = th.npc ?? pcn, b = el.npc ?? pcn;
    st.npc = th.npc === null && el.npc === null ? null : this.ite(c, a, b);
    st.trap = this.ite(c, th.trap, el.trap);
    for (const key of [...new Set([...th.R.keys(), ...el.R.keys()])].sort(this.regOrder)) {
      const [f, i] = unkey(key);
      st.R.set(key, this.ite(c, this.reg(th, f, i), this.reg(el, f, i)));
    }
    for (const n of [...new Set([...th.S.keys(), ...el.S.keys()])].sort(this.scalarCmp))
      st.S.set(n, this.ite(c, this.scalar(th, n), this.scalar(el, n)));
    for (const n of [...new Set([...th.T.keys(), ...el.T.keys()])].sort(byCode))
      st.T.set(n, this.ite(c, th.T.get(n) ?? 0n, el.T.get(n) ?? 0n));
    if (th.mem !== el.mem) st.mem = this.o.name(MEM, `(ite ${c} ${this.memory(th)} ${this.memory(el)})`);
    else st.mem = th.mem; // both arms may store the same term: the store still happened
  }

  run(ir: readonly St[]): string[] {
    const st = new State();
    this.body(st, ir);
    const out = [`(define-fun out.pc () ${BV} ${this.t(st.npc ?? (this.here + this.size) & M)})`,
      `(define-fun out.trap () ${BV} ${this.t(st.trap)})`];
    for (const k of [...this.wroteR].sort(this.regOrder)) {
      const [f, i] = unkey(k);
      out.push(`(define-fun out.r.${f}.${i} () ${BV} ${this.t(this.reg(st, f, i))})`);
    }
    for (const n of [...this.wroteS].sort(this.scalarCmp)) out.push(`(define-fun out.s.${n} () ${BV} ${this.t(this.scalar(st, n))})`);
    if (this.stored) out.push(`(define-fun out.mem () ${MEM} ${this.memory(st)})`);
    return [...this.o.lines, ...out];
  }
}

/** Python's string order: by code point. */
const byCode = (x: string, y: string): number => {
  const a = [...x].map((c) => c.codePointAt(0)!), b = [...y].map((c) => c.codePointAt(0)!);
  for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return a[i] - b[i];
  return a.length - b.length;
};

/** One IEEE 754 builtin over the FloatingPoint theory (docs/SIMULATE.md 6). a: its arguments (constants or BV
 * terms); the format and the integer widths must be constants. */
class FP {
  readonly W: bigint = 0n;
  readonly X: Exporter;
  readonly f: string;
  readonly a: V[];
  constructor(X: Exporter, f: string, a: V[]) {
    this.X = X; this.f = f; this.a = a;
    X.o.fp = true;
    const n = ieee.arity(f);
    if (a.length !== n) throw new MeansError(`ieee: ${f} takes ${n} arguments`);
    if (f !== 'f2f') {
      this.W = X.const(a[0], `the format of ${f}`);
      if (!FPF.has(this.W)) throw new SmtFault();
    }
  }

  // ---- helpers

  /** Format W, or its precision with ew exponent bits. */
  sort(W: bigint, ew?: number): string {
    const [e, p] = FPF.get(W)!;
    return `(_ FloatingPoint ${ew || e} ${p})`;
  }

  name(sort: string, term: string): string { return this.X.o.name(sort, term); }

  /** The low W bits of a value, a (_ BitVec W) term. */
  low(W: bigint, x: V): string {
    if (W === 64n) return this.X.t(x);
    if (isInt(x)) return bv(x, 32);
    return this.name('(_ BitVec 32)', `((_ extract 31 0) ${x})`);
  }

  fp(W: bigint, x: V): string {
    const [e, p] = FPF.get(W)!;
    return this.name(this.sort(W), `((_ to_fp ${e} ${p}) ${this.low(W, x)})`);
  }

  widen(W: bigint, x: string): string {
    const [e, p] = FPF.get(W)!;
    return this.name(this.sort(W, e + 2), `((_ to_fp ${e + 2} ${p}) RNE ${x})`);
  }

  rm(r: V): string {
    if (isInt(r)) return r < 5n ? RMS[Number(r)] : 'RNA';
    let t = 'RNA';
    for (const k of [3, 2, 1, 0]) t = this.name('RoundingMode', `(ite ${this.X.eqb(r, BigInt(k))} ${RMS[k]} ${t})`);
    return t;
  }

  /** A non-NaN float as a zero-extended value. */
  bits(W: bigint, F: string): string {
    const b = this.name(`(_ BitVec ${W})`, `(fp.to_ieee_bv ${F})`);
    return W === 64n ? b : this.X.mk(`((_ zero_extend 32) ${b})`);
  }

  pred(p: string, F: string): string { return this.X.mkb(`(${p} ${F})`); }

  isnanBv(W: bigint, x: V): string {
    const [e, p] = FPF.get(W)!;
    const L = this.low(W, x);
    const ex = this.name(`(_ BitVec ${e})`, `((_ extract ${W - 2n} ${p - 1}) ${L})`);
    const fr = this.name(`(_ BitVec ${p - 1})`, `((_ extract ${p - 2} 0) ${L})`);
    return this.X.andb(this.X.mkb(`(= ${ex} ${bv((1n << BigInt(e)) - 1n, e)})`), this.X.mkb(`(distinct ${fr} ${bv(0n, p - 1)})`));
  }

  issnanBv(W: bigint, x: V): string {
    const [, p] = FPF.get(W)!;
    const L = this.low(W, x);
    const q = this.name('(_ BitVec 1)', `((_ extract ${p - 2} ${p - 2}) ${L})`);
    return this.X.andb(this.isnanBv(W, x), this.X.mkb(`(= ${q} #b0)`));
  }

  /** Bit W-1 of the 64-bit value (unmasked, as fmin/fmax read it). */
  signBv(W: bigint, x: V): string { return this.X.mkb(`(= ((_ extract ${W - 1n} ${W - 1n}) ${this.X.t(x)}) #b1)`); }

  fl(c: { nv?: string; dz?: string; of?: string; uf?: string; nx?: string }): V {
    const X = this.X;
    let v: V = 0n;
    for (const [k, bit] of [['nv', 16n], ['dz', 8n], ['of', 4n], ['uf', 2n], ['nx', 1n]] as const) {
      const f = c[k] ?? 'false';
      if (f !== 'false') v = X.binop('|', v, X.ite(f, bit, 0n));
    }
    return v;
  }

  /** OF, UF, NX of a rounded result: RW the result at format W's precision with ew exponent bits, wide enough
   * that the exact result is in its normal range (rounding with an unbounded exponent). */
  roundingFlags(W: bigint, Rrtn: string, Rrtp: string, RW: string, ew: number): [string, string, string] {
    const X = this.X;
    const [e, p] = FPF.get(W)!;
    const S = this.sort(W, ew);
    const maxw = this.name(S, `((_ to_fp ${ew} ${p}) RNE ((_ to_fp ${e} ${p}) ${bv(ieee.inf(ieee.FMT.get(W)!, 0n) - 1n, Number(W))}))`);
    const minw = this.name(S, `((_ to_fp ${ew} ${p}) RNE ((_ to_fp ${e} ${p}) ${bv(1n << BigInt(p - 1), Number(W))}))`);
    const absw = this.name(S, `(fp.abs ${RW})`);
    const fin = X.notb(X.orb(this.pred('fp.isNaN', RW), this.pred('fp.isInfinite', RW), this.pred('fp.isZero', RW)));
    const of = X.andb(fin, X.mkb(`(fp.gt ${absw} ${maxw})`));
    const nx = X.andb(X.notb(this.pred('fp.isNaN', Rrtn)), X.notb(X.mkb(`(fp.eq ${Rrtn} ${Rrtp})`)));
    const tiny = X.andb(fin, X.mkb(`(fp.lt ${absw} ${minw})`));
    const uf = X.andb(tiny, nx, X.notb(of));
    return [of, uf, nx];
  }

  // ---- operations

  /** [value, flags]. */
  compute(): [V, V] {
    const X = this.X, f = this.f, a = this.a;
    if (['fadd', 'fsub', 'fmul', 'fdiv', 'fsqrt', 'fma'].includes(f)) return this.arith();
    if (f === 'f2i') return this.f2i();
    if (f === 'i2f') return this.i2f();
    if (f === 'f2f') return this.f2f();
    const W = this.W;
    if (f === 'feq' || f === 'flt' || f === 'fle') {
      const A = this.fp(W, a[1]), B = this.fp(W, a[2]);
      const op = { feq: 'fp.eq', flt: 'fp.lt', fle: 'fp.leq' }[f];
      const v = X.b2v(X.mkb(`(${op} ${A} ${B})`));
      const nv = f === 'feq' ? X.orb(this.issnanBv(W, a[1]), this.issnanBv(W, a[2])) : X.orb(this.isnanBv(W, a[1]), this.isnanBv(W, a[2]));
      return [v, this.fl({ nv })];
    }
    if (f === 'fmin' || f === 'fmax') {
      const A = this.fp(W, a[1]), B = this.fp(W, a[2]);
      const na = this.isnanBv(W, a[1]), nb = this.isnanBv(W, a[2]);
      const nv = X.orb(this.issnanBv(W, a[1]), this.issnanBv(W, a[2]));
      const sa = this.signBv(W, a[1]), sb = this.signBv(W, a[2]);
      let eqpick: string, gt: string;
      if (f === 'fmax') { eqpick = X.orb(X.notb(sa), sb); gt = X.mkb(`(fp.gt ${A} ${B})`); }
      else { eqpick = X.orb(sa, X.notb(sb)); gt = X.mkb(`(fp.lt ${A} ${B})`); }
      const ordered = X.ite(X.mkb(`(fp.eq ${A} ${B})`), X.ite(eqpick, a[1], a[2]), X.ite(gt, a[1], a[2]));
      const v = X.ite(X.andb(na, nb), ieee.canon(W), X.ite(na, a[2], X.ite(nb, a[1], ordered)));
      return [v, this.fl({ nv })];
    }
    if (f === 'fclass') {
      const [e, p] = FPF.get(W)!;
      const L = this.low(W, a[1]);
      const sgn = X.mkb(`(= ((_ extract ${W - 1n} ${W - 1n}) ${L}) #b1)`);
      const ex = this.name(`(_ BitVec ${e})`, `((_ extract ${W - 2n} ${p - 1}) ${L})`);
      const fr = this.name(`(_ BitVec ${p - 1})`, `((_ extract ${p - 2} 0) ${L})`);
      const ex1 = X.mkb(`(= ${ex} ${bv((1n << BigInt(e)) - 1n, e)})`);
      const ex0 = X.mkb(`(= ${ex} ${bv(0n, e)})`);
      const fr0 = X.mkb(`(= ${fr} ${bv(0n, p - 1)})`);
      let v = X.ite(sgn, 1n << 1n, 1n << 6n);
      v = X.ite(ex0, X.ite(sgn, 1n << 2n, 1n << 5n), v);
      v = X.ite(X.andb(ex0, fr0), X.ite(sgn, 1n << 3n, 1n << 4n), v);
      v = X.ite(X.andb(ex1, fr0), X.ite(sgn, 1n << 0n, 1n << 7n), v);
      v = X.ite(this.isnanBv(W, a[1]), X.ite(this.issnanBv(W, a[1]), 1n << 8n, 1n << 9n), v);
      return [v, 0n];
    }
    if (f === 'fprop') {
      const m = (1n << W) - 1n;
      const q = 1n << BigInt(FPF.get(W)![1] - 2);
      const qa = X.binop('&', X.binop('|', a[1], q), m);
      const qb = X.binop('&', X.binop('|', a[2], q), m);
      let v = X.ite(this.isnanBv(W, a[2]), X.binop('&', a[2], m), ieee.canon(W));
      v = X.ite(this.isnanBv(W, a[1]), X.binop('&', a[1], m), v);
      v = X.ite(this.issnanBv(W, a[2]), qb, v);
      v = X.ite(this.issnanBv(W, a[1]), qa, v);
      return [v, this.fl({ nv: X.orb(this.issnanBv(W, a[1]), this.issnanBv(W, a[2])) })];
    }
    if (f === 'fisnan') return [X.b2v(this.isnanBv(W, a[1])), 0n];
    if (f === 'fissnan') return [X.b2v(this.issnanBv(W, a[1])), 0n];
    if (f === 'frint') {
      const A = this.fp(W, a[1]);
      const rm = this.rm(a[2]);
      const I = this.name(this.sort(W), `(fp.roundToIntegral ${rm} ${A})`);
      const nan = this.isnanBv(W, a[1]);
      const keep = X.orb(this.pred('fp.isInfinite', A), this.pred('fp.isZero', A));
      const v = X.ite(nan, X.binop('|', a[1], 1n << BigInt(FPF.get(W)![1] - 2)), X.ite(keep, a[1], this.bits(W, I)));
      const nx = X.andb(X.notb(nan), X.notb(keep), X.notb(X.mkb(`(fp.eq ${I} ${A})`)));
      return [v, this.fl({ nv: this.issnanBv(W, a[1]), nx })];
    }
    if (f === 'fjcvt') return this.jcvt();
    if (f === 'fbox') return [W === 32n ? X.binop('|', X.binop('&', a[1], 0xFFFFFFFFn), 0xFFFFFFFF00000000n) : a[1], 0n];
    if (f === 'funbox') {
      if (W === 64n) return [a[1], 0n];
      const boxed = X.eqb(X.call(null, 'lshr', [a[1], 32n]), 0xFFFFFFFFn);
      return [X.ite(boxed, X.binop('&', a[1], 0xFFFFFFFFn), 0x7FC00000n), 0n];
    }
    throw new MeansError(`ieee: unknown operation ${f}`);
  }

  arith(): [V, V] {
    const X = this.X, f = this.f, a = this.a, W = this.W;
    const [e] = FPF.get(W)!;
    const S = this.sort(W), SW = this.sort(W, e + 2);
    const args = a.slice(1, -1);
    if (f === 'fsub') args[1] = X.binop('^', args[1], 1n << (W - 1n));
    const rmv = a[a.length - 1];
    const F = args.map((x) => this.fp(W, x));
    const Wd = F.map((x) => this.widen(W, x));
    const op = { fadd: 'fp.add', fsub: 'fp.add', fmul: 'fp.mul', fdiv: 'fp.div', fsqrt: 'fp.sqrt', fma: 'fp.fma' }[f]!;
    const at = (r: string, xs: string[], sort: string): string => this.name(sort, `(${op} ${r} ${xs.join(' ')})`);
    const R = at(this.rm(rmv), F, S);
    const Rrtn = at('RTN', F, S), Rrtp = at('RTP', F, S);
    const RW = at(this.rm(rmv), Wd, SW);
    const nanIn = X.orb(...args.map((x) => this.isnanBv(W, x)));
    const snan = X.orb(...args.map((x) => this.issnanBv(W, x)));
    const rnan = this.pred('fp.isNaN', R);
    let nv = X.orb(snan, X.andb(rnan, X.notb(nanIn)));
    if (f === 'fma') {
      const zi = X.orb(X.andb(this.pred('fp.isInfinite', F[0]), this.pred('fp.isZero', F[1])),
        X.andb(this.pred('fp.isInfinite', F[1]), this.pred('fp.isZero', F[0])));
      nv = X.orb(nv, zi);
    }
    let dz = 'false';
    if (f === 'fdiv')
      dz = X.andb(this.pred('fp.isZero', F[1]),
        X.notb(X.orb(this.pred('fp.isNaN', F[0]), this.pred('fp.isInfinite', F[0]), this.pred('fp.isZero', F[0]))));
    const [of, uf, nx] = this.roundingFlags(W, Rrtn, Rrtp, RW, e + 2);
    let v = X.ite(rnan, ieee.canon(W), this.bits(W, R));
    if (f === 'fsqrt') {           // +inf and zeros: the operand as given, unmasked
      const keep = X.orb(X.andb(this.pred('fp.isInfinite', F[0]), this.pred('fp.isPositive', F[0])), this.pred('fp.isZero', F[0]));
      v = X.ite(keep, args[0], v);
    }
    return [v, this.fl({ nv, dz, of, uf, nx })];
  }

  f2i(): [V, V] {
    const X = this.X, a = this.a, W = this.W;
    const N = X.const(a[2], 'the width of f2i');
    const sgn = X.const(a[3], 'the signedness of f2i');
    if (!(1n <= N && N <= 64n)) throw new SmtFault();
    const mask = (1n << N) - 1n;
    const lo = sgn ? (-(1n << (N - 1n))) & M : 0n;
    const hi = sgn ? (1n << (N - 1n)) - 1n : mask;
    const A = this.fp(W, a[1]);
    const I = this.name(this.sort(W), `(fp.roundToIntegral ${this.rm(a[4])} ${A})`);
    const [e, p] = FPF.get(W)!;
    const lit = (v: bigint): string => `((_ to_fp ${e} ${p}) RNE ${v < 0n ? `(- ${-v}.0)` : `${v}.0`})`;
    let inr: string, conv: string;
    if (sgn) {
      inr = X.andb(X.mkb(`(fp.lt ${I} ${lit(1n << (N - 1n))})`), X.mkb(`(fp.geq ${I} ${lit(-(1n << (N - 1n)))})`));
      conv = this.name(`(_ BitVec ${N})`, `((_ fp.to_sbv ${N}) RTZ ${I})`);
    } else {
      inr = X.andb(X.mkb(`(fp.lt ${I} ${lit(1n << N)})`), X.mkb(`(fp.geq ${I} ${lit(0n)})`));
      conv = this.name(`(_ BitVec ${N})`, `((_ fp.to_ubv ${N}) RTZ ${I})`);
    }
    const val = N === 64n ? conv : X.mk(`((_ zero_extend ${64n - N}) ${conv})`);
    const nan = this.pred('fp.isNaN', A);
    const neg = this.pred('fp.isNegative', A);
    const fin = X.andb(X.notb(nan), X.notb(this.pred('fp.isInfinite', A)));
    const ok = X.andb(fin, inr);
    const sat = X.ite(X.andb(neg, X.notb(nan)), lo & mask, hi & mask);
    const v = X.ite(ok, val, sat);
    const nx = X.andb(ok, X.notb(X.mkb(`(fp.eq ${I} ${A})`)));
    return [v, this.fl({ nv: X.notb(ok), nx })];
  }

  i2f(): [V, V] {
    const X = this.X, a = this.a, W = this.W;
    const N = X.const(a[2], 'the width of i2f');
    const sgn = X.const(a[3], 'the signedness of i2f');
    if (sgn && N === 0n) throw new SmtFault();
    if (!(0n <= N && N <= 64n)) throw new SmtFault();
    if (N === 0n) return [ieee.zero(ieee.FMT.get(W)!, 0n), 0n];
    const [e, p] = FPF.get(W)!;
    const x = N === 64n ? X.t(a[1]) : this.name(`(_ BitVec ${N})`, `((_ extract ${N - 1n} 0) ${X.t(a[1])})`);
    const conv = sgn ? 'to_fp' : 'to_fp_unsigned';
    const at = (r: string): string => this.name(this.sort(W), `((_ ${conv} ${e} ${p}) ${r} ${x})`);
    const R = at(this.rm(a[4]));
    const nx = X.notb(X.mkb(`(fp.eq ${at('RTN')} ${at('RTP')})`));
    return [this.bits(W, R), this.fl({ nx })];
  }

  f2f(): [V, V] {
    const X = this.X, a = this.a;
    const to = X.const(a[0], 'the format of f2f');
    const frm = X.const(a[1], 'the format of f2f');
    if (!FPF.has(frm)) throw new SmtFault();
    const A = this.fp(frm, a[2]);
    const nan = this.pred('fp.isNaN', A);
    const snan = this.issnanBv(frm, a[2]);
    if (!FPF.has(to)) throw new SmtFault();
    const [e, p] = FPF.get(to)!;
    const ew = Math.max(e, FPF.get(frm)![0]) + 2;
    const at = (r: string, wide = false): string =>
      this.name(this.sort(to, wide ? ew : e), `((_ to_fp ${wide ? ew : e} ${p}) ${r} ${A})`);
    const R = at(this.rm(a[3]));
    const [of, uf, nx] = this.roundingFlags(to, at('RTN'), at('RTP'), at(this.rm(a[3]), true), ew);
    const v = X.ite(nan, ieee.canon(to), this.bits(to, R));
    return [v, this.fl({ nv: snan, of, uf, nx })];
  }

  jcvt(): [V, V] {
    const X = this.X, a = this.a;
    const x = X.t(a[1]);
    const ex = X.mk(`((_ zero_extend 53) ((_ extract 62 52) ${x}))`);
    const fr = X.mk(`((_ zero_extend 12) ((_ extract 51 0) ${x}))`);
    const neg = X.mkb(`(= ((_ extract 63 63) ${x}) #b1)`);
    const special = X.eqb(ex, 0x7FFn);
    const sub = X.eqb(ex, 0n);
    const Mn = X.ite(sub, fr, X.binop('|', fr, 1n << 52n));
    const E = X.binop('-', X.ite(sub, 1n, ex), 1075n);
    const pos = X.mkb(`(bvsge ${X.t(E)} ${bv(0n)})`);
    const t = X.unop('-', E);
    let m = X.call(null, 'lshr', [Mn, t]);
    const exact = X.eqb(X.binop('<<', m, t), Mn);
    m = X.ite(pos, X.binop('<<', Mn, E), m);
    const small = X.ite(neg, X.b2v(X.mkb(`(bvule ${X.t(m)} ${bv(1n << 31n)})`)), X.b2v(X.mkb(`(bvult ${X.t(m)} ${bv(1n << 31n)})`)));
    const ok = X.andb(X.notb(pos), exact, X.nz(small),
      X.notb(X.andb(X.eqb(m, 0n), neg, X.notb(X.eqb(Mn, 0n)))), X.notb(X.andb(neg, X.eqb(Mn, 0n))));
    const low = X.binop('&', X.ite(neg, X.unop('-', m), m), 0xFFFFFFFFn);
    const v = X.ite(special, 0n, X.binop('|', low, X.ite(ok, 1n << 32n, 0n)));
    return [v, X.ite(special, 16n, X.ite(ok, 0n, 1n))];
  }
}

/** The SMT-LIB2 script of a bound meaning at address here, size bytes long. */
export function exportSmt(lib: Lib, ir: readonly St[], here: bigint, size: bigint, stmt = '', where = ''): string {
  const X = new Exporter(lib, here, size);
  const body = X.run(ir);
  const head = [`; fiat meaning: ${stmt}`, `; where ${where}`, `; pc 0x${(here & M).toString(16)} size ${size}`];
  X.traps.forEach((why, k) => head.push(`; trap ${k + 1} ${why}`));
  head.push(`(set-logic ${X.o.fp ? 'QF_ABVFP' : 'QF_ABV'})`);
  return [...head, ...body].join('\n');
}
