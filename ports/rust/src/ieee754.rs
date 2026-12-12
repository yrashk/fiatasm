//! IEEE 754 binary32 and binary64 for meanings (SPEC 15): exact, never the host FPU,
//! mirroring `ports/python/fiat/ieee754.py` and `tools/fm/ieee.c` operation for operation:
//! the same value and flags for every 64-bit argument, garbage above the format width
//! included, and the same errors (docs/SIMULATE.md section 5).
//!
//! Layer: port L5. A positive magnitude is exact ([`Mag`]): `Q` is N * 2^E with N a bignum
//! (sums, products, fma, conversions), `D` is A / B * 2^E (division), `S` is sqrt(A * 2^E).
//! `round_to` rounds it once in RISC-V mode RM (0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM), detecting
//! tininess after rounding. Flags are RISC-V's: NV 16, DZ 8, OF 4, UF 2, NX 1. `D` and `S`
//! stay within `u128` at the scales `round_to` asks for (bounds as in ieee.c).

use crate::meanings::{MeansError, R};
use std::cmp::Ordering;

const NV: u64 = 16;
const DZ: u64 = 8;
const OF: u64 = 4;
const UF: u64 = 2;
const NX: u64 = 1;

/// A format: width, exponent bits, precision, bias.
#[derive(Clone, Copy)]
struct Fmt {
    f: u64,
    e: u64,
    p: u64,
    bias: i64,
}

const F32: Fmt = Fmt { f: 32, e: 8, p: 24, bias: 127 };
const F64: Fmt = Fmt { f: 64, e: 11, p: 53, bias: 1023 };

fn fmt(f: u64) -> Option<Fmt> {
    match f {
        32 => Some(F32),
        64 => Some(F64),
        _ => None,
    }
}

fn getfmt(f: u64) -> R<Fmt> {
    fmt(f).ok_or_else(|| MeansError(format!("ieee: format {f}")))
}

/// 2^n mod 2^64.
fn pw(n: u64) -> u64 {
    if n < 64 {
        1 << n
    } else {
        0
    }
}

/// The canonical NaN of format width `f` (binary64's for any width but 32).
pub(crate) fn canon(f: u64) -> u64 {
    if f == 32 {
        0x7FC0_0000
    } else {
        0x7FF8_0000_0000_0000
    }
}

fn pack(f: Fmt, s: u64, ex: u64, fr: u64) -> u64 {
    (s << (f.f - 1)) | (ex << (f.p - 1)) | fr
}

fn inf(f: Fmt, s: u64) -> u64 {
    pack(f, s, pw(f.e) - 1, 0)
}

/// The largest finite value of format width `w` (32 or 64), positive.
pub(crate) fn max_finite(w: u64) -> u64 {
    inf(fmt(w).unwrap(), 0) - 1
}

fn zero(f: Fmt, s: u64) -> u64 {
    pack(f, s, 0, 0)
}

fn fields(f: Fmt, x: u64) -> (u64, u64, u64) {
    let x = if f.f == 64 { x } else { x & 0xFFFF_FFFF };
    (x >> (f.f - 1), (x >> (f.p - 1)) & (pw(f.e) - 1), x & (pw(f.p - 1) - 1))
}

fn isnan(f: Fmt, x: u64) -> bool {
    let (_, ex, fr) = fields(f, x);
    ex == pw(f.e) - 1 && fr != 0
}

fn issnan(f: Fmt, x: u64) -> bool {
    let (_, ex, fr) = fields(f, x);
    ex == pw(f.e) - 1 && fr != 0 && (fr >> (f.p - 2)) & 1 == 0
}

/// An unpacked float: NaN (signalling), infinity (sign), or (-1)^s M 2^E.
#[derive(Clone, Copy)]
enum Unp {
    Nan(bool),
    Inf(u64),
    Num(u64, u64, i64),
}

fn unpack(f: Fmt, x: u64) -> Unp {
    let (s, ex, fr) = fields(f, x);
    if ex == pw(f.e) - 1 {
        return if fr != 0 { Unp::Nan((fr >> (f.p - 2)) & 1 == 0) } else { Unp::Inf(s) };
    }
    if ex == 0 {
        return Unp::Num(s, fr, 1 - f.bias - (f.p as i64 - 1));
    }
    Unp::Num(s, fr | pw(f.p - 1), ex as i64 - f.bias - (f.p as i64 - 1))
}

fn is_nan(u: Unp) -> bool {
    matches!(u, Unp::Nan(_))
}

fn is_snan(u: Unp) -> bool {
    matches!(u, Unp::Nan(true))
}

// ---------------------------------------------------------------- bignum: little-endian limbs, normalized

#[derive(Clone, Debug, Default)]
struct Big(Vec<u64>);

impl Big {
    fn norm(mut self) -> Big {
        while self.0.last() == Some(&0) {
            self.0.pop();
        }
        self
    }

    /// x << sh.
    fn shl(x: u128, sh: u64) -> Big {
        let (q, b) = ((sh / 64) as usize, sh % 64);
        let (lo, hi) = (x as u64, (x >> 64) as u64);
        let mut w = vec![0u64; q + 3];
        w[q] = lo << b;
        w[q + 1] = if b != 0 { (hi << b) | (lo >> (64 - b)) } else { hi };
        w[q + 2] = if b != 0 { hi >> (64 - b) } else { 0 };
        Big(w).norm()
    }

    fn is_zero(&self) -> bool {
        self.0.is_empty()
    }

    fn cmp(&self, o: &Big) -> Ordering {
        self.0.len().cmp(&o.0.len()).then_with(|| self.0.iter().rev().cmp(o.0.iter().rev()))
    }

    fn add(&self, o: &Big) -> Big {
        let n = self.0.len().max(o.0.len());
        let mut r = Vec::with_capacity(n + 1);
        let mut c = 0u64;
        for i in 0..n {
            let (x, y) = (self.0.get(i).copied().unwrap_or(0), o.0.get(i).copied().unwrap_or(0));
            let (t, c1) = x.overflowing_add(y);
            let (t, c2) = t.overflowing_add(c);
            r.push(t);
            c = (c1 as u64) + (c2 as u64);
        }
        if c != 0 {
            r.push(c);
        }
        Big(r)
    }

    /// self - o, self >= o.
    fn sub(&self, o: &Big) -> Big {
        let mut r = Vec::with_capacity(self.0.len());
        let mut c = 0u64;
        for (i, &x) in self.0.iter().enumerate() {
            let y = o.0.get(i).copied().unwrap_or(0);
            let (t, b1) = x.overflowing_sub(y);
            let (t, b2) = t.overflowing_sub(c);
            r.push(t);
            c = (b1 || b2) as u64;
        }
        Big(r).norm()
    }

    fn inc(&mut self) {
        for w in self.0.iter_mut() {
            *w = w.wrapping_add(1);
            if *w != 0 {
                return;
            }
        }
        self.0.push(1);
    }

    fn bitlen(&self) -> u64 {
        match self.0.last() {
            Some(&l) => 64 * (self.0.len() as u64 - 1) + (64 - l.leading_zeros() as u64),
            None => 0,
        }
    }

    fn bit(&self, i: u64) -> u64 {
        self.0.get((i / 64) as usize).map_or(0, |w| (w >> (i % 64)) & 1)
    }

    /// Any bit below i set.
    fn below(&self, i: u64) -> bool {
        let q = (i / 64) as usize;
        if self.0.iter().take(q).any(|&w| w != 0) {
            return true;
        }
        q < self.0.len() && !i.is_multiple_of(64) && self.0[q] & (pw(i % 64) - 1) != 0
    }

    /// (self >> r) mod 2^64.
    fn get64(&self, r: u64) -> u64 {
        let (q, b) = ((r / 64) as usize, r % 64);
        let lo = self.0.get(q).copied().unwrap_or(0);
        let hi = self.0.get(q + 1).copied().unwrap_or(0);
        if b != 0 {
            (lo >> b) | (hi << (64 - b))
        } else {
            lo
        }
    }
}

// ---------------------------------------------------------------- exact magnitudes

/// A positive magnitude: N 2^E, A / B 2^E, or sqrt(A 2^E).
enum Mag {
    Q(Big, i64),
    D(u64, u64, i64),
    S(u64, i64),
}

fn bitlen64(x: u64) -> i64 {
    64 - x.leading_zeros() as i64
}

fn bitlen128(x: u128) -> u32 {
    128 - x.leading_zeros()
}

fn log2floor(x: &Mag) -> i64 {
    match x {
        Mag::Q(n, e) => n.bitlen() as i64 - 1 + e,
        Mag::S(a, e) => (bitlen64(*a) - 1 + e).div_euclid(2),
        Mag::D(a, b, e) => {
            let mut t = bitlen64(*a) - bitlen64(*b);
            let below = if t >= 0 { (*a as u128) < (*b as u128) << t } else { (*a as u128) << -t < *b as u128 };
            if below {
                t -= 1;
            }
            t + e
        }
    }
}

fn ord(o: Ordering) -> i32 {
    match o {
        Ordering::Less => -1,
        Ordering::Equal => 0,
        Ordering::Greater => 1,
    }
}

fn isqrt(t: u128) -> u128 {
    let mut bit: u128 = if t == 0 { 0 } else { 1u128 << (bitlen128(t).div_ceil(2) * 2).min(126) };
    while bit > t {
        bit >>= 2;
    }
    let (mut n, mut r) = (t, 0u128);
    while bit != 0 {
        if n >= r + bit {
            n -= r + bit;
            r = (r >> 1) + bit;
        } else {
            r >>= 1;
        }
        bit >>= 2;
    }
    r
}

/// x / 2^k as (floor mod 2^64, sign of (fraction - 1/2), exact).
fn scaled(x: &Mag, k: i64) -> (u64, i32, bool) {
    match x {
        Mag::Q(n, e) => {
            let s = e - k;
            if s >= 0 {
                return (if s < 64 { n.get64(0) << s } else { 0 }, -1, true);
            }
            let r = (-s) as u64;
            let half = n.bit(r - 1);
            let st = n.below(r - 1);
            (n.get64(r), if half != 0 { st as i32 } else { -1 }, half == 0 && !st)
        }
        Mag::D(a, b, e) => {
            let s = e - k;
            let (num, den) = if s >= 0 {
                ((*a as u128) << s, *b as u128)
            } else if -s >= 64 {
                return (0, -1, false);
            } else {
                (*a as u128, (*b as u128) << -s)
            };
            let (q, r) = (num / den, num % den);
            (q as u64, ord((r << 1).cmp(&den)), r == 0)
        }
        Mag::S(a, e) => {
            let s = e - 2 * k;
            let t = -s;
            let (tt, frac) = if s >= 0 {
                ((*a as u128) << s, 0)
            } else if t < 64 {
                ((a >> t) as u128, a & (pw(t as u64) - 1))
            } else {
                (0, *a)
            };
            let r = isqrt(tt);
            let exact = frac == 0 && tt == r * r;
            let rhs = (2 * r + 1) * (2 * r + 1);
            let h = if s >= 0 {
                ord((tt << 2).cmp(&rhs))
            } else if t >= 60 {
                -1
            } else {
                ord(((*a as u128) << 2).cmp(&(rhs << t)))
            };
            (r as u64, h, exact)
        }
    }
}

fn rnd(fl: u64, h: i32, exact: bool, s: u64, rm: u64) -> R<u64> {
    if exact {
        return Ok(0);
    }
    Ok(match rm {
        0 => (h > 0 || (h == 0 && fl & 1 != 0)) as u64,
        1 => 0,
        2 => s,
        3 => 1 - s,
        4 => (h >= 0) as u64,
        _ => return Err(MeansError(format!("ieee: rounding mode {rm}"))),
    })
}

/// Round sign s and exact positive magnitude x to format f: (value, flags).
fn round_to(f: Fmt, s: u64, x: &Mag, rm: u64) -> R<(u64, u64)> {
    let (p, emin, emax) = (f.p as i64, 1 - f.bias, f.bias);
    let lg = log2floor(x);
    let (fl, h, exact) = scaled(x, lg - (p - 1));
    let m = fl.wrapping_add(rnd(fl, h, exact, s, rm)?);
    let tiny = lg + ((m >> p) as i64) < emin;
    let mut k = lg.max(emin) - (p - 1);
    let (fl, h, exact) = scaled(x, k);
    let mut m = fl.wrapping_add(rnd(fl, h, exact, s, rm)?);
    let mut flags = if exact { 0 } else { NX };
    if tiny && !exact {
        flags |= UF;
    }
    if m >> p != 0 {
        m >>= 1;
        k += 1;
    }
    if m == 0 {
        return Ok((zero(f, s), flags));
    }
    if m >> (p - 1) != 0 {
        let ue = k + p - 1;
        if ue > emax {
            let big = rm == 0 || rm == 4 || (rm == 2 && s != 0) || (rm == 3 && s == 0);
            let v = if big { inf(f, s) } else { pack(f, s, pw(f.e) - 2, pw(f.p - 1) - 1) };
            return Ok((v, OF | NX));
        }
        return Ok((pack(f, s, (ue + f.bias) as u64, m - pw(f.p - 1)), flags));
    }
    Ok((pack(f, s, 0, m), flags))
}

/// (-1)^sx X 2^ex + (-1)^sy Y 2^ey: (sign, N 2^e0), N zero when the sum is zero.
fn dsum(sx: u64, x: u128, ex: i64, sy: u64, y: u128, ey: i64) -> (u64, Mag) {
    let e0 = ex.min(ey);
    let (a, b) = (Big::shl(x, (ex - e0) as u64), Big::shl(y, (ey - e0) as u64));
    if sx == sy {
        return (sx, Mag::Q(a.add(&b), e0));
    }
    if a.cmp(&b) != Ordering::Less {
        return (sx, Mag::Q(a.sub(&b), e0));
    }
    (sy, Mag::Q(b.sub(&a), e0))
}

/// A float magnitude M 2^E at 2^0: (floor, half sign, exact).
fn scaled0(mn: u64, e: i64) -> (Big, i32, bool) {
    if e >= 0 {
        return (Big::shl(mn as u128, e as u64), -1, true);
    }
    let r = (-e) as u64;
    let fl = if r < 64 { mn >> r } else { 0 };
    let half = if r - 1 < 64 { (mn >> (r - 1)) & 1 } else { 0 };
    let st = if r > 64 { mn != 0 } else { mn & (pw(r - 1) - 1) != 0 };
    (Big::shl(fl as u128, 0), if half != 0 { st as i32 } else { -1 }, half == 0 && !st)
}

// ---------------------------------------------------------------- operations: (value, flags)

fn nan_in(a: Unp, b: Unp) -> Option<(u64, u64)> {
    if is_nan(a) || is_nan(b) {
        return Some((0, if is_snan(a) || is_snan(b) { NV } else { 0 }));
    }
    None
}

fn add(f: Fmt, a: u64, b: u64, rm: u64) -> R<(u64, u64)> {
    let (ua, ub) = (unpack(f, a), unpack(f, b));
    if let Some((_, fl)) = nan_in(ua, ub) {
        return Ok((canon(f.f), fl));
    }
    match (ua, ub) {
        (Unp::Inf(sa), Unp::Inf(sb)) => Ok(if sa == sb { (inf(f, sa), 0) } else { (canon(f.f), NV) }),
        (Unp::Inf(s), _) | (_, Unp::Inf(s)) => Ok((inf(f, s), 0)),
        (Unp::Num(sa, ma, ea), Unp::Num(sb, mb, eb)) => {
            let (sg, m) = dsum(sa, ma as u128, ea, sb, mb as u128, eb);
            if matches!(&m, Mag::Q(n, _) if n.is_zero()) {
                let s = if sa == sb && ma == 0 && mb == 0 { sa } else { (rm == 2) as u64 };
                return Ok((zero(f, s), 0));
            }
            round_to(f, sg, &m, rm)
        }
        _ => unreachable!(),
    }
}

fn mul(f: Fmt, a: u64, b: u64, rm: u64) -> R<(u64, u64)> {
    let (ua, ub) = (unpack(f, a), unpack(f, b));
    if let Some((_, fl)) = nan_in(ua, ub) {
        return Ok((canon(f.f), fl));
    }
    let sign = |u: Unp| match u {
        Unp::Inf(s) | Unp::Num(s, _, _) => s,
        Unp::Nan(_) => 0,
    };
    let s = sign(ua) ^ sign(ub);
    let zero_num = |u: Unp| matches!(u, Unp::Num(_, 0, _));
    match (ua, ub) {
        (Unp::Inf(_), _) | (_, Unp::Inf(_)) => {
            Ok(if zero_num(ua) || zero_num(ub) { (canon(f.f), NV) } else { (inf(f, s), 0) })
        }
        (Unp::Num(_, ma, ea), Unp::Num(_, mb, eb)) => {
            if ma == 0 || mb == 0 {
                return Ok((zero(f, s), 0));
            }
            round_to(f, s, &Mag::Q(Big::shl(ma as u128 * mb as u128, 0), ea + eb), rm)
        }
        _ => unreachable!(),
    }
}

fn div(f: Fmt, a: u64, b: u64, rm: u64) -> R<(u64, u64)> {
    let (ua, ub) = (unpack(f, a), unpack(f, b));
    if let Some((_, fl)) = nan_in(ua, ub) {
        return Ok((canon(f.f), fl));
    }
    let sign = |u: Unp| match u {
        Unp::Inf(s) | Unp::Num(s, _, _) => s,
        Unp::Nan(_) => 0,
    };
    let s = sign(ua) ^ sign(ub);
    match (ua, ub) {
        (Unp::Inf(_), Unp::Inf(_)) => Ok((canon(f.f), NV)),
        (Unp::Inf(_), _) => Ok((inf(f, s), 0)),
        (_, Unp::Inf(_)) => Ok((zero(f, s), 0)),
        (Unp::Num(_, ma, ea), Unp::Num(_, mb, eb)) => {
            if mb == 0 {
                return Ok(if ma == 0 { (canon(f.f), NV) } else { (inf(f, s), DZ) });
            }
            if ma == 0 {
                return Ok((zero(f, s), 0));
            }
            round_to(f, s, &Mag::D(ma, mb, ea - eb), rm)
        }
        _ => unreachable!(),
    }
}

fn sqrt(f: Fmt, a: u64, rm: u64) -> R<(u64, u64)> {
    match unpack(f, a) {
        Unp::Nan(sig) => Ok((canon(f.f), if sig { NV } else { 0 })),
        Unp::Inf(s) => Ok(if s != 0 { (canon(f.f), NV) } else { (a, 0) }),
        Unp::Num(_, 0, _) => Ok((a, 0)),
        Unp::Num(1, _, _) => Ok((canon(f.f), NV)),
        Unp::Num(_, m, e) => round_to(f, 0, &Mag::S(m, e), rm),
    }
}

fn fma(f: Fmt, a: u64, b: u64, c: u64, rm: u64) -> R<(u64, u64)> {
    let (ua, ub, uc) = (unpack(f, a), unpack(f, b), unpack(f, c));
    let zi = (matches!(ua, Unp::Inf(_)) && matches!(ub, Unp::Num(_, 0, _)))
        || (matches!(ub, Unp::Inf(_)) && matches!(ua, Unp::Num(_, 0, _)));
    if is_nan(ua) || is_nan(ub) || is_nan(uc) {
        let sig = is_snan(ua) || is_snan(ub) || is_snan(uc);
        return Ok((canon(f.f), if sig || zi { NV } else { 0 }));
    }
    if zi {
        return Ok((canon(f.f), NV));
    }
    let sign = |u: Unp| match u {
        Unp::Inf(s) | Unp::Num(s, _, _) => s,
        Unp::Nan(_) => 0,
    };
    let ps = sign(ua) ^ sign(ub);
    if matches!(ua, Unp::Inf(_)) || matches!(ub, Unp::Inf(_)) {
        if let Unp::Inf(sc) = uc {
            if sc != ps {
                return Ok((canon(f.f), NV));
            }
        }
        return Ok((inf(f, ps), 0));
    }
    if let Unp::Inf(sc) = uc {
        return Ok((inf(f, sc), 0));
    }
    let (Unp::Num(_, ma, ea), Unp::Num(_, mb, eb), Unp::Num(sc, mc, ec)) = (ua, ub, uc) else { unreachable!() };
    let prod = ma as u128 * mb as u128;
    let (sg, m) = dsum(ps, prod, ea + eb, sc, mc as u128, ec);
    if matches!(&m, Mag::Q(n, _) if n.is_zero()) {
        let s = if ps == sc && prod == 0 && mc == 0 { ps } else { (rm == 2) as u64 };
        return Ok((zero(f, s), 0));
    }
    round_to(f, sg, &m, rm)
}

fn to_int(f: Fmt, a: u64, bits: u64, sgn: u64, rm: u64) -> R<(u64, u64)> {
    if sgn != 0 && bits == 0 {
        return Err(MeansError("ieee: negative shift count".into()));
    }
    let mask = pw(bits).wrapping_sub(1);
    let lo = if sgn != 0 { pw(bits - 1).wrapping_neg() } else { 0 };
    let hi = if sgn != 0 { pw(bits - 1).wrapping_sub(1) } else { mask };
    let (s, mn, e) = match unpack(f, a) {
        Unp::Nan(_) => return Ok((hi & mask, NV)),
        Unp::Inf(s) => return Ok((if s != 0 { lo } else { hi } & mask, NV)),
        Unp::Num(s, m, e) => (s, m, e),
    };
    let (mut m, h, exact) = scaled0(mn, e);
    if rnd(m.get64(0), h, exact, s, rm)? != 0 {
        m.inc();
    }
    if s != 0 && !m.is_zero() {
        let bl = m.bitlen();
        if sgn == 0 || bl > bits || (bl == bits && m.below(bits - 1)) {
            return Ok((lo & mask, NV));
        }
    } else if m.bitlen() > (if sgn != 0 { bits - 1 } else { bits }) {
        return Ok((hi & mask, NV));
    }
    let low = m.get64(0);
    Ok((if s != 0 { low.wrapping_neg() } else { low } & mask, if exact { 0 } else { NX }))
}

fn round_int(f: Fmt, a: u64, rm: u64) -> R<(u64, u64)> {
    let (s, mn, e) = match unpack(f, a) {
        Unp::Nan(sig) => return Ok((a | pw(f.p - 2), if sig { NV } else { 0 })),
        Unp::Inf(_) | Unp::Num(_, 0, _) => return Ok((a, 0)),
        Unp::Num(s, m, e) => (s, m, e),
    };
    let (mut m, h, exact) = scaled0(mn, e);
    if rnd(m.get64(0), h, exact, s, rm)? != 0 {
        m.inc();
    }
    let fl = if exact { 0 } else { NX };
    if m.is_zero() {
        return Ok((zero(f, s), fl));
    }
    Ok((round_to(f, s, &Mag::Q(m, 0), 0)?.0, fl))
}

fn jcvt(a: u64) -> (u64, u64) {
    let Unp::Num(s, mn, e) = unpack(F64, a) else { return (0, NV) };
    let (m, _, exact) = scaled0(mn, e);
    let (bl, low) = (m.bitlen(), m.get64(0));
    let range = if s != 0 { bl <= 31 || (bl == 32 && low == 1 << 31) } else { bl <= 31 };
    let ok = exact && range && !(m.is_zero() && s != 0 && mn != 0) && !(s != 0 && mn == 0);
    let v = (if s != 0 { low.wrapping_neg() } else { low } & 0xFFFF_FFFF) | ((ok as u64) << 32);
    (v, if ok { 0 } else { NX })
}

fn from_int(f: Fmt, v: u64, bits: u64, sgn: u64, rm: u64) -> R<(u64, u64)> {
    let mut v = v & pw(bits).wrapping_sub(1);
    let mut neg = 0;
    if sgn != 0 {
        if bits == 0 {
            return Err(MeansError("ieee: negative shift count".into()));
        }
        if bits <= 64 && v >> (bits - 1) != 0 {
            neg = 1;
            v = pw(bits).wrapping_sub(v);
        }
    }
    if v == 0 {
        return Ok((zero(f, 0), 0));
    }
    round_to(f, neg, &Mag::Q(Big::shl(v as u128, 0), 0), rm)
}

fn convert(to: u64, frm: u64, a: u64, rm: u64) -> R<(u64, u64)> {
    let r = getfmt(frm)?;
    let ua = unpack(r, a);
    if let Unp::Nan(sig) = ua {
        return Ok((canon(to), if sig { NV } else { 0 }));
    }
    let t = getfmt(to)?;
    match ua {
        Unp::Inf(s) => Ok((inf(t, s), 0)),
        Unp::Num(s, 0, _) => Ok((zero(t, s), 0)),
        Unp::Num(s, m, e) => round_to(t, s, &Mag::Q(Big::shl(m as u128, 0), e), rm),
        Unp::Nan(_) => unreachable!(),
    }
}

/// -1, 0, 1, or 2 when unordered.
fn compare(f: Fmt, a: u64, b: u64) -> i32 {
    if isnan(f, a) || isnan(f, b) {
        return 2;
    }
    let (sa, ea, fa) = fields(f, a);
    let (sb, eb, fb) = fields(f, b);
    let mut x = ((ea << (f.p - 1)) | fa) as i64;
    let mut y = ((eb << (f.p - 1)) | fb) as i64;
    if sa != 0 {
        x = -x;
    }
    if sb != 0 {
        y = -y;
    }
    ord(x.cmp(&y))
}

fn minmax(f: Fmt, a: u64, b: u64, want_max: bool) -> (u64, u64) {
    let (na, nb) = (isnan(f, a), isnan(f, b));
    let fl = if issnan(f, a) || issnan(f, b) { NV } else { 0 };
    if na && nb {
        return (canon(f.f), fl);
    }
    if na || nb {
        return (if na { b } else { a }, fl);
    }
    let c = compare(f, a, b);
    if c == 0 {
        let (sa, sb) = ((a >> (f.f - 1)) & 1, (b >> (f.f - 1)) & 1);
        let pick = if want_max { sa <= sb } else { sa >= sb };
        return (if pick { a } else { b }, fl);
    }
    (if (c > 0) == want_max { a } else { b }, fl)
}

fn classify(f: Fmt, a: u64) -> u64 {
    let (s, ex, _) = fields(f, a);
    match unpack(f, a) {
        Unp::Nan(sig) => {
            if sig {
                1 << 8
            } else {
                1 << 9
            }
        }
        Unp::Inf(_) => {
            if s != 0 {
                1
            } else {
                1 << 7
            }
        }
        Unp::Num(_, 0, _) => {
            if s != 0 {
                1 << 3
            } else {
                1 << 4
            }
        }
        _ if ex == 0 => {
            if s != 0 {
                1 << 2
            } else {
                1 << 5
            }
        }
        _ => {
            if s != 0 {
                1 << 1
            } else {
                1 << 6
            }
        }
    }
}

fn prop(f: Fmt, a: u64, b: u64) -> (u64, u64) {
    let m = pw(f.f).wrapping_sub(1);
    let q = pw(f.p - 2);
    if issnan(f, a) {
        return ((a | q) & m, NV);
    }
    if issnan(f, b) {
        return ((b | q) & m, NV);
    }
    if isnan(f, a) {
        return (a & m, 0);
    }
    if isnan(f, b) {
        return (b & m, 0);
    }
    (canon(f.f), 0)
}

const OPS: [(&str, i32); 22] = [
    ("fadd", 4),
    ("fsub", 4),
    ("fmul", 4),
    ("fdiv", 4),
    ("fsqrt", 3),
    ("fma", 5),
    ("f2i", 5),
    ("i2f", 5),
    ("f2f", 4),
    ("feq", 3),
    ("flt", 3),
    ("fle", 3),
    ("fmin", 3),
    ("fmax", 3),
    ("fclass", 2),
    ("fprop", 3),
    ("fisnan", 2),
    ("fissnan", 2),
    ("frint", 3),
    ("fjcvt", 2),
    ("fbox", 2),
    ("funbox", 2),
];

/// The number of arguments of floating-point builtin `name`, or -1.
pub(crate) fn arity(name: &str) -> i32 {
    OPS.iter().find(|o| o.0 == name).map_or(-1, |o| o.1)
}

/// fm_ieee_call: the value, or the flags when `exc`; errors as fiatm.
pub(crate) fn call(name: &str, exc: bool, x: &[u64]) -> R<u64> {
    let pre = if exc { "fexc." } else { "" };
    let n = arity(name);
    if n < 0 {
        return Err(MeansError(format!("ieee: unknown operation {pre}{name}")));
    }
    if x.len() != n as usize {
        return Err(MeansError(format!("ieee: {pre}{name} takes {n} arguments")));
    }
    if name != "f2f" && x[0] != 32 && x[0] != 64 {
        return Err(MeansError(format!("ieee: {pre}{name}: format {}", x[0])));
    }
    let f = fmt(x[0]).unwrap_or(F64);
    let (v, fl) = match name {
        "fadd" => add(f, x[1], x[2], x[3])?,
        "fsub" => add(f, x[1], x[2] ^ pw(f.f - 1), x[3])?,
        "fmul" => mul(f, x[1], x[2], x[3])?,
        "fdiv" => div(f, x[1], x[2], x[3])?,
        "fsqrt" => sqrt(f, x[1], x[2])?,
        "fma" => fma(f, x[1], x[2], x[3], x[4])?,
        "f2i" => to_int(f, x[1], x[2], x[3], x[4])?,
        "i2f" => from_int(f, x[1], x[2], x[3], x[4])?,
        "f2f" => convert(x[0], x[1], x[2], x[3])?,
        "feq" | "flt" | "fle" => {
            let c = compare(f, x[1], x[2]);
            match name {
                "feq" => ((c == 0) as u64, if issnan(f, x[1]) || issnan(f, x[2]) { NV } else { 0 }),
                "flt" => ((c == -1) as u64, if c == 2 { NV } else { 0 }),
                _ => ((c != 2 && c <= 0) as u64, if c == 2 { NV } else { 0 }),
            }
        }
        "fmin" => minmax(f, x[1], x[2], false),
        "fmax" => minmax(f, x[1], x[2], true),
        "fclass" => (classify(f, x[1]), 0),
        "fprop" => prop(f, x[1], x[2]),
        "fisnan" => (isnan(f, x[1]) as u64, 0),
        "fissnan" => (issnan(f, x[1]) as u64, 0),
        "frint" => round_int(f, x[1], x[2])?,
        "fjcvt" => jcvt(x[1]),
        "fbox" => (if f.f == 32 { (x[1] & 0xFFFF_FFFF) | 0xFFFF_FFFF_0000_0000 } else { x[1] }, 0),
        _ => {
            let v = if f.f == 64 {
                x[1]
            } else if x[1] >> 32 == 0xFFFF_FFFF {
                x[1] & 0xFFFF_FFFF
            } else {
                0x7FC0_0000
            };
            (v, 0)
        }
    };
    Ok(if exc { fl } else { v })
}
