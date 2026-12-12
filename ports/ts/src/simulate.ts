// simulate.ts – simulate one statement on its meaning, and the `--meanings` request loop (docs/SIMULATE.md).
//
// Layer: port L5. Mirrors ports/python/fiat/simulate.py. Runs a bound IR (meanings.ts) over a machine state
// with exact 64-bit semantics, in the order tools/fm/vm.c runs it: expressions depth first, left to right,
// every argument before its operation; `if` runs one arm; `trap` records its reason and execution goes on
// (binding already moved what follows a trap into the arms); without a pc write the next pc is pc + size.
//
// `undefined` reads as a fixed value, stops the run (`stop`), or is tracked bit by bit (`track`): every value
// is a pair [v, u], u the mask of undefined bits and v & u == 0 (docs/SIMULATE.md 4.3).
//
//   new Machine(lib)                         registers, scalars, Memory
//   run(lib, ir, mach, here, size, undef)    -> Result; throws Fault, or MeansError for unknown state
//   request(lib, line)                       one request line -> the answer lines
// The command line and stdin loop are in meanrun.ts.
import { Lib, M, MeansError, binop as mbinop, call as mcall, irRepr, ones, unop as munop } from './meanings.ts';
import type { Ex, St } from './meanings.ts';
import { bitLength } from './ieee754.ts';
import { exportSmt } from './smt.ts';

export class Fault extends Error {}
/** A malformed request (BAD). */
class BadRequest extends Error {}

type VU = readonly [bigint, bigint];
type Undef = 'track' | 'stop' | bigint;

/** The seeded content of memory never written (splitmix64 of the address). */
export function fillByte(seed: bigint, a: bigint): bigint {
  let z = (a + seed * 0x9E3779B97F4A7C15n) & M;
  z = ((z ^ (z >> 30n)) * 0xBF58476D1CE4E5B9n) & M;
  z = ((z ^ (z >> 27n)) * 0x94D049BB133111EBn) & M;
  return (z ^ (z >> 31n)) & 0xFFn;
}

/** Byte memory: explicit bytes, else the fill function (null: zero). Bytes written carry an undefined mask. */
export class Memory {
  seed: bigint | null = null;
  readonly b = new Map<bigint, VU>();

  byte(a: bigint): VU {
    const x = this.b.get(a);
    if (x) return x;
    return [this.seed === null ? 0n : fillByte(this.seed, a), 0n];
  }

  load(n: bigint, a: bigint): VU {
    let v = 0n, u = 0n;
    for (let k = 0n; k < n && k < 8n; k++) {     // bytes past the eighth are read but never kept
      const [x, y] = this.byte((a + k) & M);
      v |= x << (8n * k); u |= y << (8n * k);
    }
    return [v, u];
  }

  store(n: bigint, a: bigint, v: bigint, u: bigint): void {
    for (let k = 0n; k < n; k++)
      this.b.set((a + k) & M, k < 8n ? [(v >> (8n * k)) & 255n, (u >> (8n * k)) & 255n] : [0n, 0n]);
  }
}

export class Machine {
  readonly R = new Map<string, VU[]>();
  readonly S = new Map<string, VU>();
  readonly mem = new Memory();
  R0 = new Map<string, VU[]>();
  S0 = new Map<string, VU>();
  readonly lib: Lib;
  constructor(lib: Lib) {
    this.lib = lib;
    for (const [f, [n]] of lib.files) this.R.set(f, Array.from({ length: Number(n) }, (): VU => [0n, 0n]));
    for (const n of lib.scalars.keys()) this.S.set(n, [0n, 0n]);
  }
}

export interface Result { npc: VU; trap: string | null; stores: [bigint, bigint, bigint, bigint][]; loads: [bigint, bigint][] }

const BOOL = new Set(['==', '!=', '<', '<=', '>', '>=', '!', 'ult', 'ule', 'fits', 'feq', 'flt', 'fle', 'fisnan', 'fissnan']);
const BINS = new Set(['+', '-', '*', '&', '|', '^', '<<', '>>', '==', '!=', '<', '<=', '>', '>=', '/', '%']);

const compileError = (): MeansError => new MeansError('cannot compile ? (unknown register or state)');

/** An IR fiatm cannot compile (a register, scalar or node the library lacks) throws before it runs, as `MK`. */
function checkIr(lib: Lib, body: readonly St[]): void {
  const reg = (f: string, i: bigint): void => {
    const F = lib.files.get(f);
    if (!F || i >= F[0]) throw compileError();
  };
  const ex = (x: Ex): void => {
    switch (x[0]) {
      case 'reg': reg(x[1], x[2]); break;
      case 'st': if (!lib.scalars.has(x[1])) throw compileError(); break;
      case 'un': ex(x[2]); break;
      case 'bin': ex(x[2]); ex(x[3]); if (!BINS.has(x[1])) throw compileError(); break;
      case 'call': if (x[2].length > 8) throw compileError(); x[2].forEach(ex); break;
      case 'k': case 'pc': case 'pcn': case 'tmp': case 'undef': break;
      default: throw compileError();
    }
  };
  for (const st of body) {
    switch (st[0]) {
      case 'store': ex(st[1]); ex(st[2]); ex(st[3]); break;
      case 'if': ex(st[1]); checkIr(lib, st[2]); checkIr(lib, st[3]); break;
      case 'wpc': ex(st[1]); break;
      case 'wtmp': ex(st[2]); break;
      case 'wst': ex(st[2]); if (!lib.scalars.has(st[1])) throw compileError(); break;
      case 'wreg': ex(st[6]); reg(st[1], st[2]); break;
      case 'trap': break;
      default: throw compileError();
    }
  }
}

const ctz = (x: bigint): number => bitLength(x & -x) - 1;
const sg = (x: bigint): bigint => (x >> 63n ? x - (1n << 64n) : x);
const sar = (x: bigint, n: bigint): bigint => (sg(x) >> n) & M;
function sext(n: bigint, x: bigint): bigint {
  x &= (1n << n) - 1n;
  return x >> (n - 1n) ? (x - (1n << n)) & M : x;
}
/** Bits a carry from the lowest undefined bit can reach. */
const wrapUp = (u: bigint): bigint => (u ? (M << BigInt(ctz(u))) & M : 0n);

class Run {
  readonly tmp = new Map<string, VU>();
  npc: VU | null = null;
  trap: string | null = null;
  readonly stores: [bigint, bigint, bigint, bigint][] = [];
  readonly loads: [bigint, bigint][] = [];
  readonly here: bigint;
  readonly lib: Lib;
  readonly m: Machine;
  readonly size: bigint;
  readonly undef: Undef;
  constructor(lib: Lib, m: Machine, here: bigint, size: bigint, undef: Undef) {
    this.lib = lib; this.m = m; this.size = size; this.undef = undef;
    this.here = here & M;
  }

  undefined(): VU {
    if (this.undef === 'track') return [0n, M];
    if (this.undef === 'stop') throw new Fault('an undefined value was used');
    return [this.undef & M, 0n];
  }

  // ---- expressions: [v, u]

  ex(x: Ex): VU {
    switch (x[0]) {
      case 'k': return [x[1] & M, 0n];
      case 'pc': return [this.here, 0n];
      case 'pcn': return [(this.here + this.size) & M, 0n];
      case 'tmp': return this.tmp.get(x[1]) ?? [0n, 0n];
      case 'st': {
        const s = this.m.S.get(x[1]);
        if (!s) throw compileError();
        return s;
      }
      case 'reg': {
        const [v, u] = this.reg(x[1], x[2]);
        const lo = x[3], bits = x[4];
        if (lo === 0n && bits === 64n) return [v, u];
        const mk = ones(bits);
        return [(v >> lo) & mk, (u >> lo) & mk];
      }
      case 'undef': return this.undefined();
      case 'un': return this.un(x[1], this.ex(x[2]));
      case 'bin': { const a = this.ex(x[2]); return this.bin(x[1], a, this.ex(x[3])); }
      case 'call': return this.call(x[1], x[2].map((a) => this.ex(a)));
      default: throw compileError();
    }
  }

  reg(f: string, i: bigint): VU {
    const r = this.m.R.get(f);
    if (!r || i >= BigInt(r.length)) throw compileError();
    return r[Number(i)];
  }

  un(o: string, [v, u]: VU): VU {
    if (!u) return [munop(o, v), 0n];
    if (o === '~') return [~v & ~u & M, u];
    if (o === '-') { const U = wrapUp(u); return [-v & ~U & M, U]; }
    return v ? [0n, 0n] : [0n, 1n];
  }

  bin(o: string, [va, ua]: VU, [vb, ub]: VU): VU {
    if (!ua && !ub) {
      const r = mbinop(o, va, vb);
      return r === null ? this.undefined() : [r, 0n];
    }
    if (o === '&') {
      const u = (ua | ub) & ~(~va & ~ua & M) & ~(~vb & ~ub & M) & M;
      return [va & vb & ~u & M, u];
    }
    if (o === '|') {
      const u = (ua | ub) & ~(va & ~ua) & ~(vb & ~ub) & M;
      return [(va | vb) & ~u & M, u];
    }
    if (o === '^') { const u = ua | ub; return [(va ^ vb) & ~u & M, u]; }
    if (o === '+' || o === '-' || o === '*') {
      const U = wrapUp(ua | ub);
      return [mbinop(o, va, vb)! & ~U & M, U];
    }
    if (o === '<<' || o === '>>') {
      if (ub) return [0n, M];
      if (o === '<<') {
        const u = vb < 64n ? (ua << vb) & M : 0n;
        return [vb < 64n ? (va << vb) & M & ~u : 0n, u];
      }
      const n = vb < 63n ? vb : 63n;
      const u = sar(ua, n);
      return [sar(va, n) & ~u & M, u];
    }
    if (BOOL.has(o)) return [0n, 1n];
    return [0n, M];
  }

  call(f: string, args: VU[]): VU {
    if (f === 'load') {
      const [[n, un], [a, ua]] = args;
      if (un || ua) throw new Fault('an undefined address was used');
      const r = this.m.mem.load(n, a);
      this.loads.push([n, a]);
      return r;
    }
    const builtin = (g: () => bigint | null): bigint | null => {
      try { return g(); } catch (e) {
        if (e instanceof MeansError) throw new Fault(`${f}: ${e.message}`);
        throw e;
      }
    };
    if (!args.some(([, u]) => u)) {
      const r = builtin(() => mcall(f, args.map(([v]) => v)));
      return r === null ? this.undefined() : [r & M, 0n];
    }
    if ((f === 'sext' || f === 'zext') && !args[0][1]) {
      const w = args[0][0], [v, u] = args[1];
      return [builtin(() => mcall(f, [w, v]))!, builtin(() => mcall(f, [w, u]))!];
    }
    if (f === 'lshr' && !args[1][1]) {
      const [v, u] = args[0], n = args[1][0];
      return [n < 64n ? v >> n : 0n, n < 64n ? u >> n : 0n];
    }
    if (BOOL.has(f)) return [0n, 1n];
    return [0n, M];
  }

  // ---- statements

  body(b: readonly St[]): void {
    for (const st of b) {
      switch (st[0]) {
        case 'trap': this.trap = st[1]; break;
        case 'store': {
          const [n, un] = this.ex(st[1]);
          const [a, ua] = this.ex(st[2]);
          const [v, uv] = this.ex(st[3]);
          if (un || ua) throw new Fault('an undefined address was used');
          const mk = n >= 8n ? M : (1n << (8n * n)) - 1n;
          this.stores.push([n, a, v & mk, uv & mk]);
          this.m.mem.store(n, a, v, uv);
          break;
        }
        case 'if': {
          const [v, u] = this.ex(st[1]);
          if (v) this.body(st[2]);
          else if (!u) this.body(st[3]);
          else throw new Fault('an undefined condition was used');
          break;
        }
        case 'wpc': this.npc = this.ex(st[1]); break;
        case 'wtmp': this.tmp.set(st[1], this.ex(st[2])); break;
        case 'wst': {
          const [v, u] = this.ex(st[2]);
          if (!this.m.S.has(st[1])) throw compileError();
          const mk = ones(this.lib.scalars.get(st[1])!);
          this.m.S.set(st[1], [v & mk, u & mk]);
          break;
        }
        case 'wreg': {
          const [, f, i, lo, bits, mode, e] = st;
          const [v, u] = this.ex(e);
          const [ov, ou] = this.reg(f, i);
          let nv: bigint, nu: bigint;
          if (lo === 0n && bits === 64n) { nv = v; nu = u; }
          else if (mode === 'zext') { const mk = ones(bits); nv = ((v & mk) << lo) & M; nu = ((u & mk) << lo) & M; }
          else if (mode === 'sext') { nv = sext(bits, v); nu = sext(bits, u); }
          else {
            const mk = (ones(bits) << lo) & M;
            nv = (ov & ~mk) | ((v << lo) & mk); nu = (ou & ~mk) | ((u << lo) & mk);
          }
          this.m.R.get(f)![Number(i)] = [nv & ~nu & M, nu];
          break;
        }
        default: throw compileError();
      }
    }
  }
}

/** Run a bound meaning over mach (changed in place). Throws Fault, or MeansError for an IR naming state the
 * library does not declare. */
export function run(lib: Lib, ir: readonly St[], mach: Machine, here: bigint, size: bigint, undef: Undef = 'track'): Result {
  checkIr(lib, ir);
  const r = new Run(lib, mach, here, size, undef);
  r.body(ir);
  return { npc: r.npc ?? [(here + size) & M, 0n], trap: r.trap, stores: r.stores, loads: r.loads };
}

// ---------------------------------------------------------------- the request loop

/** A request number: decimal or 0x hex; a leading `-` negates modulo 2^64. */
export function num(t0: string): bigint {
  const t = t0.trim();
  if (t.startsWith('-')) return -num(t.slice(1)) & M;
  const hex = t.startsWith('0x') || t.startsWith('0X');
  const body = (hex ? t.slice(2) : t).replace(/(?<=[0-9a-fA-F])_(?=[0-9a-fA-F])/g, '');
  if (!(hex ? /^[0-9a-fA-F]+$/ : /^[0-9]+$/).test(body)) throw new BadRequest(`invalid literal for int() with base ${hex ? 16 : 10}: '${t}'`);
  return BigInt(hex ? '0x' + body : body) & M;
}

const hx = (v: bigint, u = 0n): string => (u ? `0x${v.toString(16)}/0x${u.toString(16)}` : `0x${v.toString(16)}`);
const items = (field: string): string[] => (field === '' || field === '-' ? [] : field.split(','));

function split2(s: string, sep: string, last = false): [string, string] {
  const k = last ? s.lastIndexOf(sep) : s.indexOf(sep);
  if (k < 0) throw new BadRequest('not enough values to unpack (expected 2, got 1)');
  return [s.slice(0, k), s.slice(k + sep.length)];
}

function parseState(lib: Lib, regs: string, scalars: string, mem: string): Machine {
  const mach = new Machine(lib);
  for (const it of items(regs)) {
    const [fi, v] = split2(it, '=');
    const [f, is] = split2(fi, ':', true);
    const i = num(is);
    const r = mach.R.get(f);
    if (!r || i >= BigInt(r.length)) throw new BadRequest(`no register ${f}:${i}`);
    r[Number(i)] = [num(v), 0n];
  }
  for (const it of items(scalars)) {
    const [n, v] = split2(it, '=');
    if (!mach.S.has(n)) throw new BadRequest(`no scalar ${n}`);
    mach.S.set(n, [num(v) & ones(lib.scalars.get(n)!), 0n]);
  }
  for (const it of items(mem)) {
    if (it === 'zero') mach.mem.seed = null;
    else if (it.startsWith('fill:')) mach.mem.seed = num(it.slice(5));
    else {
      const [as, b] = split2(it, ':');
      const a = num(as);
      for (let k = 0; k < b.length >> 1; k++) {
        const h = b.slice(2 * k, 2 * k + 2);
        if (!/^[0-9a-fA-F]+$/.test(h.trim())) throw new BadRequest(`invalid literal for int() with base 16: '${h}'`);
        mach.mem.b.set((a + BigInt(k)) & M, [BigInt('0x' + h.trim()), 0n]);
      }
    }
  }
  return mach;
}

/** OK npc trap regs scalars stores loads, each changed item once (docs/SIMULATE.md 2.2). */
function answerRun(lib: Lib, mach: Machine, res: Result): string {
  const regs: string[] = [];
  for (const f of lib.files.keys()) {
    const r = mach.R.get(f)!, r0 = mach.R0.get(f)!;
    r.forEach(([v, u], i) => { if (v !== r0[i][0] || u !== r0[i][1]) regs.push(`${f}:${i}=${hx(v, u)}`); });
  }
  const sts: string[] = [];
  for (const n of lib.scalars.keys()) {
    const [v, u] = mach.S.get(n)!, [v0, u0] = mach.S0.get(n)!;
    if (v !== v0 || u !== u0) sts.push(`${n}=${hx(v, u)}`);
  }
  const stores = res.stores.map(([n, a, v, u]) => `${n}@${hx(a)}=${hx(v, u)}`);
  const loads = res.loads.map(([n, a]) => `${n}@${hx(a)}`);
  return ['OK', hx(...res.npc), res.trap ?? '-', regs.join(',') || '-', sts.join(',') || '-',
    stores.join(',') || '-', loads.join(',') || '-'].join('\t');
}

function bound(lib: Lib, kind: string, pc: bigint, stmt: string): [string, St[]] | null {
  const found = lib.find(stmt, kind === 'p');
  if (!found) return null;
  const [m, f] = found;
  return [m.where, lib.bind(m, f, [['$', pc]])];
}

/** One request line -> the answer lines. */
export function request(lib: Lib, line: string): string[] {
  const f = line.split('\t');
  try {
    if (f[0] === 'IR' && f.length === 4) {
      const b = bound(lib, f[1], num(f[2]), f[3]);
      return b === null ? ['NONE'] : [`OK\t${b[0]}\t${irRepr(b[1])}`];
    }
    if (f[0] === 'RUN' && f.length === 9) {
      const [, kind, pcs, sizes, us, regs, scalars, mem, stmt] = f;
      const pc = num(pcs), size = num(sizes);
      const undef: Undef = us === 'track' || us === 'stop' ? us : num(us);
      const mach = parseState(lib, regs, scalars, mem);
      const b = bound(lib, kind, pc, stmt);
      if (b === null) return ['NONE'];
      mach.R0 = new Map([...mach.R].map(([k, v]) => [k, [...v]]));
      mach.S0 = new Map(mach.S);
      let res: Result;
      try { res = run(lib, b[1], mach, pc, size, undef); } catch (e) {
        if (e instanceof Fault) return [`FAULT\t${e.message}`];
        throw e;
      }
      return [answerRun(lib, mach, res)];
    }
    if (f[0] === 'SMT' && f.length === 5) {
      const [, kind, pcs, size, stmt] = f;
      const pc = num(pcs);
      const b = bound(lib, kind, pc, stmt);
      if (b === null) return ['NONE'];
      const lines = exportSmt(lib, b[1], pc, num(size), stmt, b[0]).split('\n');
      return [`OK\t${lines.length}`, ...lines];
    }
  } catch (e) {
    if (e instanceof MeansError) return [`ERR\t${e.message}`];
    if (e instanceof BadRequest) return [`BAD\t${e.message}`];
    throw e;
  }
  return ['BAD\tunknown request'];
}

export const USAGE = 'usage: fiat --meanings LIB[,LIB...]                       requests on stdin (docs/SIMULATE.md)\n'
  + '       fiat --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   SMT-LIB2 on stdout\n';
