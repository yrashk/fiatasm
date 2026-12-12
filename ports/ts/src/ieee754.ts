// ieee754.ts – IEEE 754 binary32 and binary64 for meanings (SPEC 15): exact, never the host FPU.
//
// Layer: port L5. Mirrors ports/python/fiat/ieee754.py (itself a mirror of tools/fm/ieee.c), operation for
// operation: the same value and flags for every 64-bit argument, garbage above the format width included,
// and the same errors (docs/SIMULATE.md section 5). Values are bigints in [0, 2^64); exponents are numbers.
//
// A positive magnitude is exact: q is N * 2^E, d is A / B * 2^E, s is sqrt(A * 2^E). roundTo rounds it once,
// in RISC-V mode RM (0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM), detecting tininess after rounding. Flags are
// RISC-V's: NV 16, DZ 8, OF 4, UF 2, NX 1.

export const M = (1n << 64n) - 1n;
export const NV = 16n, DZ = 8n, OF = 4n, UF = 2n, NX = 1n;

/** An error with fiatm's message (fm_error()). Shared by meanings.ts, simulate.ts and smt.ts. */
export class MeansError extends Error {}

/** A format: width, exponent bits, precision, bias. */
export interface Fmt { readonly w: number; readonly e: number; readonly p: number; readonly bias: number }
export const FMT: ReadonlyMap<bigint, Fmt> = new Map([[32n, { w: 32, e: 8, p: 24, bias: 127 }], [64n, { w: 64, e: 11, p: 53, bias: 1023 }]]);

/** 2^n mod 2^64. */
export const pw = (n: number | bigint): bigint => (BigInt(n) < 64n ? 1n << BigInt(n) : 0n);

export function bitLength(x: bigint): number {
  if (x < 0n) x = -x;
  return x === 0n ? 0 : x.toString(2).length;
}

export function isqrt(n: bigint): bigint {
  if (n < 2n) return n;
  let x = 1n << BigInt((bitLength(n) + 1) >> 1);
  for (;;) {
    const y = (x + n / x) >> 1n;
    if (y >= x) return x;
    x = y;
  }
}

const cmp = (a: bigint, b: bigint): number => (a > b ? 1 : a < b ? -1 : 0);
const B = (x: boolean): bigint => (x ? 1n : 0n);

export const canon = (w: bigint | number): bigint => (BigInt(w) === 32n ? 0x7FC00000n : 0x7FF8000000000000n);

const pack = (F: Fmt, s: bigint, ex: bigint, fr: bigint): bigint => ((s << BigInt(F.w - 1)) | (ex << BigInt(F.p - 1)) | fr) & M;
export const inf = (F: Fmt, s: bigint): bigint => pack(F, s, pw(F.e) - 1n, 0n);
export const zero = (F: Fmt, s: bigint): bigint => pack(F, s, 0n, 0n);

function fields(F: Fmt, x: bigint): [bigint, bigint, bigint] {
  x &= F.w === 64 ? M : 0xFFFFFFFFn;
  return [x >> BigInt(F.w - 1), (x >> BigInt(F.p - 1)) & (pw(F.e) - 1n), x & (pw(F.p - 1) - 1n)];
}

export function isnan(F: Fmt, x: bigint): boolean {
  const [, ex, fr] = fields(F, x);
  return ex === pw(F.e) - 1n && fr !== 0n;
}

export function issnan(F: Fmt, x: bigint): boolean {
  const [, ex, fr] = fields(F, x);
  return ex === pw(F.e) - 1n && fr !== 0n && ((fr >> BigInt(F.p - 2)) & 1n) === 0n;
}

/** nan (s: signalling), inf (s: sign), or num: (-1)^s m 2^e. */
type Unpacked = { k: 'nan'; s: bigint } | { k: 'inf'; s: bigint } | { k: 'num'; s: bigint; m: bigint; e: number };

function unpack(F: Fmt, x: bigint): Unpacked {
  const [s, ex, fr] = fields(F, x);
  if (ex === pw(F.e) - 1n) return fr ? { k: 'nan', s: B(((fr >> BigInt(F.p - 2)) & 1n) === 0n) } : { k: 'inf', s };
  if (ex === 0n) return { k: 'num', s, m: fr, e: 1 - F.bias - (F.p - 1) };
  return { k: 'num', s, m: fr | pw(F.p - 1), e: Number(ex) - F.bias - (F.p - 1) };
}

// ---------------------------------------------------------------- exact magnitudes

type Mag = { k: 'q'; n: bigint; e: number } | { k: 'd'; a: bigint; b: bigint; e: number } | { k: 's'; a: bigint; e: number };

function log2floor(x: Mag): number {
  if (x.k === 'q') return bitLength(x.n) - 1 + x.e;
  if (x.k === 's') return Math.floor((bitLength(x.a) - 1 + x.e) / 2);
  let t = bitLength(x.a) - bitLength(x.b);
  if (t >= 0 ? x.a < x.b << BigInt(t) : x.a << BigInt(-t) < x.b) t -= 1;
  return t + x.e;
}

/** x / 2^k as [floor mod 2^64, sign of (fraction - 1/2), exact]. */
function scaled(x: Mag, k: number): [bigint, number, boolean] {
  if (x.k === 'q') {
    const N = x.n, s = x.e - k;
    if (s >= 0) return [(N << BigInt(s)) & M, -1, true];
    const half = (N >> BigInt(-s - 1)) & 1n;
    const st = (N & ((1n << BigInt(-s - 1)) - 1n)) !== 0n ? 1 : 0;
    return [(N >> BigInt(-s)) & M, half ? st : -1, !half && !st];
  }
  if (x.k === 'd') {
    const s = x.e - k;
    let num: bigint, den: bigint;
    if (s >= 0) { num = x.a << BigInt(s); den = x.b; }
    else if (-s >= 64) return [0n, -1, false];
    else { num = x.a; den = x.b << BigInt(-s); }
    const q = num / den, r = num % den;
    return [q & M, cmp(r << 1n, den), r === 0n];
  }
  const A = x.a, s = x.e - 2 * k, t = -s;
  let T: bigint, frac: bigint;
  if (s >= 0) { T = A << BigInt(s); frac = 0n; }
  else {
    T = t < 64 ? A >> BigInt(t) : 0n;
    frac = t < 64 ? A & (pw(t) - 1n) : A;
  }
  const r = isqrt(T);
  const exact = !frac && T === r * r;
  const rhs = (2n * r + 1n) * (2n * r + 1n);
  let h: number;
  if (s >= 0) h = cmp(T << 2n, rhs);
  else if (t >= 60) h = -1;
  else h = cmp(A << 2n, rhs << BigInt(t));
  return [r & M, h, exact];
}

function rnd(fl: bigint, h: number, exact: boolean, s: bigint, rm: bigint): bigint {
  if (exact) return 0n;
  if (rm === 0n) return B(h > 0 || (h === 0 && (fl & 1n) !== 0n));
  if (rm === 1n) return 0n;
  if (rm === 2n) return s;
  if (rm === 3n) return 1n - s;
  if (rm === 4n) return B(h >= 0);
  throw new MeansError(`ieee: rounding mode ${rm}`);
}

/** Round sign s and exact positive magnitude x to format F: [value, flags]. */
function roundTo(F: Fmt, s: bigint, x: Mag, rm: bigint): [bigint, bigint] {
  const p = F.p, emin = 1 - F.bias, emax = F.bias, P = BigInt(p);
  const lg = log2floor(x);
  let [fl, h, exact] = scaled(x, lg - (p - 1));
  let m = fl + rnd(fl, h, exact, s, rm);
  const tiny = lg + Number(m >> P) < emin;
  let k = Math.max(lg, emin) - (p - 1);
  [fl, h, exact] = scaled(x, k);
  m = fl + rnd(fl, h, exact, s, rm);
  let flags = exact ? 0n : NX;
  if (tiny && !exact) flags |= UF;
  if (m >> P) { m >>= 1n; k += 1; }
  if (m === 0n) return [zero(F, s), flags];
  if (m >> (P - 1n)) {
    const ue = k + p - 1;
    if (ue > emax) {
      const big = rm === 0n || rm === 4n || (rm === 2n && s !== 0n) || (rm === 3n && s === 0n);
      return [big ? inf(F, s) : pack(F, s, pw(F.e) - 2n, pw(p - 1) - 1n), OF | NX];
    }
    return [pack(F, s, BigInt(ue + F.bias), m - pw(p - 1)), flags];
  }
  return [pack(F, s, 0n, m), flags];
}

/** (-1)^sx X 2^ex + (-1)^sy Y 2^ey: [sign, magnitude], n == 0 when the sum is zero. */
function dsum(sx: bigint, X: bigint, ex: number, sy: bigint, Y: bigint, ey: number): [bigint, { k: 'q'; n: bigint; e: number }] {
  const e0 = Math.min(ex, ey);
  const a = X << BigInt(ex - e0), b = Y << BigInt(ey - e0);
  if (sx === sy) return [sx, { k: 'q', n: a + b, e: e0 }];
  if (a >= b) return [sx, { k: 'q', n: a - b, e: e0 }];
  return [sy, { k: 'q', n: b - a, e: e0 }];
}

/** A float magnitude M 2^E at 2^0: [floor, half sign, exact]. */
function scaled0(Mn: bigint, E: number): [bigint, number, boolean] {
  if (E >= 0) return [Mn << BigInt(E), -1, true];
  const r = -E;
  const fl = r < 64 ? Mn >> BigInt(r) : 0n;
  const half = r - 1 < 64 ? (Mn >> BigInt(r - 1)) & 1n : 0n;
  const st = r - 1 >= 64 ? Mn !== 0n : (Mn & (pw(r - 1) - 1n)) !== 0n;
  return [fl, half ? (st ? 1 : 0) : -1, !half && !st];
}

// ---------------------------------------------------------------- operations: [value, flags]

type VF = [bigint, bigint];
const sigNan = (...xs: Unpacked[]): boolean => xs.some((x) => x.k === 'nan' && x.s !== 0n);

function add(F: Fmt, a: bigint, b: bigint, rm: bigint): VF {
  const A = unpack(F, a), Bu = unpack(F, b);
  if (A.k === 'nan' || Bu.k === 'nan') return [canon(F.w), sigNan(A, Bu) ? NV : 0n];
  if (A.k === 'inf' && Bu.k === 'inf') return A.s === Bu.s ? [inf(F, A.s), 0n] : [canon(F.w), NV];
  if (A.k === 'inf') return [inf(F, A.s), 0n];
  if (Bu.k === 'inf') return [inf(F, Bu.s), 0n];
  const [sg, m] = dsum(A.s, A.m, A.e, Bu.s, Bu.m, Bu.e);
  if (m.n === 0n) return [zero(F, A.s === Bu.s && A.m === 0n && Bu.m === 0n ? A.s : B(rm === 2n)), 0n];
  return roundTo(F, sg, m, rm);
}

function mul(F: Fmt, a: bigint, b: bigint, rm: bigint): VF {
  const A = unpack(F, a), Bu = unpack(F, b);
  if (A.k === 'nan' || Bu.k === 'nan') return [canon(F.w), sigNan(A, Bu) ? NV : 0n];
  const s = A.s ^ Bu.s;
  if (A.k === 'inf' || Bu.k === 'inf') {
    if ((A.k === 'num' && A.m === 0n) || (Bu.k === 'num' && Bu.m === 0n)) return [canon(F.w), NV];
    return [inf(F, s), 0n];
  }
  if (A.m === 0n || Bu.m === 0n) return [zero(F, s), 0n];
  return roundTo(F, s, { k: 'q', n: A.m * Bu.m, e: A.e + Bu.e }, rm);
}

function div(F: Fmt, a: bigint, b: bigint, rm: bigint): VF {
  const A = unpack(F, a), Bu = unpack(F, b);
  if (A.k === 'nan' || Bu.k === 'nan') return [canon(F.w), sigNan(A, Bu) ? NV : 0n];
  const s = A.s ^ Bu.s;
  if (A.k === 'inf') return Bu.k === 'inf' ? [canon(F.w), NV] : [inf(F, s), 0n];
  if (Bu.k === 'inf') return [zero(F, s), 0n];
  if (Bu.m === 0n) return A.m === 0n ? [canon(F.w), NV] : [inf(F, s), DZ];
  if (A.m === 0n) return [zero(F, s), 0n];
  return roundTo(F, s, { k: 'd', a: A.m, b: Bu.m, e: A.e - Bu.e }, rm);
}

function sqrt(F: Fmt, a: bigint, rm: bigint): VF {
  const A = unpack(F, a);
  if (A.k === 'nan') return [canon(F.w), A.s ? NV : 0n];
  if (A.k === 'inf') return A.s ? [canon(F.w), NV] : [a, 0n];   // the operand as given, unmasked
  if (A.m === 0n) return [a, 0n];
  if (A.s) return [canon(F.w), NV];
  return roundTo(F, 0n, { k: 's', a: A.m, e: A.e }, rm);
}

function fma(F: Fmt, a: bigint, b: bigint, c: bigint, rm: bigint): VF {
  const A = unpack(F, a), Bu = unpack(F, b), C = unpack(F, c);
  const zi = (A.k === 'inf' && Bu.k === 'num' && Bu.m === 0n) || (Bu.k === 'inf' && A.k === 'num' && A.m === 0n);
  if (A.k === 'nan' || Bu.k === 'nan' || C.k === 'nan') return [canon(F.w), sigNan(A, Bu, C) || zi ? NV : 0n];
  if (zi) return [canon(F.w), NV];
  const ps = A.s ^ Bu.s;
  if (A.k === 'inf' || Bu.k === 'inf') {
    if (C.k === 'inf' && C.s !== ps) return [canon(F.w), NV];
    return [inf(F, ps), 0n];
  }
  if (C.k === 'inf') return [inf(F, C.s), 0n];
  const prod = A.m * Bu.m;
  const [sg, m] = dsum(ps, prod, A.e + Bu.e, C.s, C.m, C.e);
  if (m.n === 0n) return [zero(F, ps === C.s && prod === 0n && C.m === 0n ? ps : B(rm === 2n)), 0n];
  return roundTo(F, sg, m, rm);
}

function toInt(F: Fmt, a: bigint, bits: bigint, sgn: bigint, rm: bigint): VF {
  if (sgn && bits === 0n) throw new MeansError('ieee: negative shift count');
  const mask = (pw(bits) - 1n) & M;
  const lo = sgn ? (-pw(bits - 1n)) & M : 0n;
  const hi = sgn ? (pw(bits - 1n) - 1n) & M : mask;
  const A = unpack(F, a);
  if (A.k === 'nan') return [hi & mask, NV];
  if (A.k === 'inf') return [(A.s ? lo : hi) & mask, NV];
  let [m, h, exact] = scaled0(A.m, A.e);
  m += rnd(m & M, h, exact, A.s, rm);
  if (A.s && m) {
    const bl = BigInt(bitLength(m));
    if (!sgn || bl > bits || (bl === bits && (m & ((1n << (bits - 1n)) - 1n)) !== 0n)) return [lo & mask, NV];
  } else if (BigInt(bitLength(m)) > (sgn ? bits - 1n : bits)) return [hi & mask, NV];
  const low = m & M;
  return [((A.s ? -low : low) & M) & mask, exact ? 0n : NX];
}

function roundInt(F: Fmt, a: bigint, rm: bigint): VF {
  const A = unpack(F, a);
  if (A.k === 'nan') return [a | pw(F.p - 2), A.s ? NV : 0n];   // not masked
  if (A.k === 'inf' || A.m === 0n) return [a, 0n];
  let [m, h, exact] = scaled0(A.m, A.e);
  m += rnd(m & M, h, exact, A.s, rm);
  const fl = exact ? 0n : NX;
  if (m === 0n) return [zero(F, A.s), fl];
  return [roundTo(F, A.s, { k: 'q', n: m, e: 0 }, 0n)[0], fl];
}

function jcvt(a: bigint): VF {
  const A = unpack(FMT.get(64n)!, a);
  if (A.k !== 'num') return [0n, NV];
  const s = A.s, Mn = A.m;
  const [m, , exact] = scaled0(Mn, A.e);
  const bl = bitLength(m), low = m & M;
  const ok = exact && (s ? bl <= 31 || (bl === 32 && low === 1n << 31n) : bl <= 31)
    && !(m === 0n && s && Mn !== 0n) && !(s && Mn === 0n);
  return [((s ? -low : low) & 0xFFFFFFFFn) | (B(ok) << 32n), ok ? 0n : NX];
}

function fromInt(F: Fmt, v: bigint, bits: bigint, sgn: bigint, rm: bigint): VF {
  v &= (pw(bits) - 1n) & M;
  let neg = 0n;
  if (sgn) {
    if (bits === 0n) throw new MeansError('ieee: negative shift count');
    if (bits <= 64n && v >> (bits - 1n)) { neg = 1n; v = (pw(bits) - v) & M; }
  }
  if (v === 0n) return [zero(F, 0n), 0n];
  return roundTo(F, neg, { k: 'q', n: v, e: 0 }, rm);
}

function getfmt(f: bigint): Fmt {
  const F = FMT.get(f);
  if (!F) throw new MeansError(`ieee: format ${f}`);
  return F;
}

function convert(to: bigint, frm: bigint, a: bigint, rm: bigint): VF {
  const R = getfmt(frm);
  const A = unpack(R, a);
  if (A.k === 'nan') return [canon(to), A.s ? NV : 0n];
  const T = getfmt(to);
  if (A.k === 'inf') return [inf(T, A.s), 0n];
  if (A.m === 0n) return [zero(T, A.s), 0n];
  return roundTo(T, A.s, { k: 'q', n: A.m, e: A.e }, rm);
}

/** -1, 0, 1, or 2 when unordered. */
export function compare(F: Fmt, a: bigint, b: bigint): number {
  if (isnan(F, a) || isnan(F, b)) return 2;
  const [sa, ea, fa] = fields(F, a), [sb, eb, fb] = fields(F, b);
  let x = (ea << BigInt(F.p - 1)) | fa, y = (eb << BigInt(F.p - 1)) | fb;
  if (sa) x = -x;
  if (sb) y = -y;
  return cmp(x, y);
}

function minmax(F: Fmt, a: bigint, b: bigint, wantMax: boolean): VF {
  const na = isnan(F, a), nb = isnan(F, b);
  const fl = issnan(F, a) || issnan(F, b) ? NV : 0n;
  if (na && nb) return [canon(F.w), fl];
  if (na || nb) return [na ? b : a, fl];
  const c = compare(F, a, b);
  if (c === 0) {
    const sa = (a >> BigInt(F.w - 1)) & 1n, sb = (b >> BigInt(F.w - 1)) & 1n;
    return [(wantMax ? sa <= sb : sa >= sb) ? a : b, fl];
  }
  return [(c > 0) === wantMax ? a : b, fl];
}

function classify(F: Fmt, a: bigint): bigint {
  const A = unpack(F, a);
  const [s, ex] = fields(F, a);
  if (A.k === 'nan') return A.s ? 1n << 8n : 1n << 9n;
  if (A.k === 'inf') return s ? 1n << 0n : 1n << 7n;
  if (A.m === 0n) return s ? 1n << 3n : 1n << 4n;
  if (ex === 0n) return s ? 1n << 2n : 1n << 5n;
  return s ? 1n << 1n : 1n << 6n;
}

function prop(F: Fmt, a: bigint, b: bigint): VF {
  const m = (pw(F.w) - 1n) & M, q = pw(F.p - 2);
  if (issnan(F, a)) return [(a | q) & m, NV];
  if (issnan(F, b)) return [(b | q) & m, NV];
  if (isnan(F, a)) return [a & m, 0n];
  if (isnan(F, b)) return [b & m, 0n];
  return [canon(F.w), 0n];
}

export const OPS: ReadonlyMap<string, number> = new Map([
  ['fadd', 4], ['fsub', 4], ['fmul', 4], ['fdiv', 4], ['fsqrt', 3], ['fma', 5], ['f2i', 5], ['i2f', 5], ['f2f', 4],
  ['feq', 3], ['flt', 3], ['fle', 3], ['fmin', 3], ['fmax', 3], ['fclass', 2], ['fprop', 3], ['fisnan', 2],
  ['fissnan', 2], ['frint', 3], ['fjcvt', 2], ['fbox', 2], ['funbox', 2]]);

export const arity = (name: string): number => OPS.get(name) ?? -1;

/** fm_ieee_call: the value, or the flags when exc; MeansError as fiatm. */
export function call(name: string, exc: boolean, x: bigint[]): bigint {
  const pre = exc ? 'fexc.' : '';
  const n = OPS.get(name);
  if (n === undefined) throw new MeansError(`ieee: unknown operation ${pre}${name}`);
  if (x.length !== n) throw new MeansError(`ieee: ${pre}${name} takes ${n} arguments`);
  if (name !== 'f2f' && x[0] !== 32n && x[0] !== 64n) throw new MeansError(`ieee: ${pre}${name}: format ${x[0]}`);
  const F = FMT.get(x[0])!;
  let r: VF;
  switch (name) {
    case 'fadd': r = add(F, x[1], x[2], x[3]); break;
    case 'fsub': r = add(F, x[1], x[2] ^ pw(F.w - 1), x[3]); break;
    case 'fmul': r = mul(F, x[1], x[2], x[3]); break;
    case 'fdiv': r = div(F, x[1], x[2], x[3]); break;
    case 'fsqrt': r = sqrt(F, x[1], x[2]); break;
    case 'fma': r = fma(F, x[1], x[2], x[3], x[4]); break;
    case 'f2i': r = toInt(F, x[1], x[2], x[3], x[4]); break;
    case 'i2f': r = fromInt(F, x[1], x[2], x[3], x[4]); break;
    case 'f2f': r = convert(x[0], x[1], x[2], x[3]); break;
    case 'feq': case 'flt': case 'fle': {
      const c = compare(F, x[1], x[2]);
      if (name === 'feq') r = [B(c === 0), issnan(F, x[1]) || issnan(F, x[2]) ? NV : 0n];
      else if (name === 'flt') r = [B(c === -1), c === 2 ? NV : 0n];
      else r = [B(c !== 2 && c <= 0), c === 2 ? NV : 0n];
      break;
    }
    case 'fmin': case 'fmax': r = minmax(F, x[1], x[2], name === 'fmax'); break;
    case 'fclass': r = [classify(F, x[1]), 0n]; break;
    case 'fprop': r = prop(F, x[1], x[2]); break;
    case 'fisnan': r = [B(isnan(F, x[1])), 0n]; break;
    case 'fissnan': r = [B(issnan(F, x[1])), 0n]; break;
    case 'frint': r = roundInt(F, x[1], x[2]); break;
    case 'fjcvt': r = jcvt(x[1]); break;
    case 'fbox': r = [F.w === 32 ? (x[1] & 0xFFFFFFFFn) | 0xFFFFFFFF00000000n : x[1], 0n]; break;
    default: r = [F.w === 64 ? x[1] : x[1] >> 32n === 0xFFFFFFFFn ? x[1] & 0xFFFFFFFFn : 0x7FC00000n, 0n];
  }
  return (exc ? r[1] : r[0]) & M;
}
