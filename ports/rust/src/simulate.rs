//! Simulate one statement on its meaning, and the `--meanings` request loop
//! (docs/SIMULATE.md), mirroring `ports/python/fiat/simulate.py`.
//!
//! Layer: port L5. Runs a bound IR ([`crate::meanings`]) over a machine state with exact 64-bit
//! semantics in the order `tools/fm/vm.c` runs it: expressions depth first, left to right,
//! every argument before its operation; `if` runs one arm; `trap` records its reason and
//! execution goes on; a statement that does not write pc falls through to pc + size.
//! `undefined` reads as a fixed value, stops the run (`stop`), or is tracked bit by bit
//! (`track`): every value is a pair (v, u), u the mask of undefined bits, v & u == 0.
//! Invariants: no output depends on hash order; registers and scalars print in declaration
//! order.

use crate::meanings::{binop as mbinop, call as mcall, ir_repr, ones, unop as munop, Ex, Lib, MeansError, St, M};
use crate::smt;
use std::collections::HashMap;
use std::io::{BufRead, Write};

/// Why a run stopped.
struct Fault(String);

/// A request that failed: `ERR` (the reader, binder or compile step) or `BAD` (malformed).
enum Fail {
    Means(String),
    Bad(String),
}

impl From<MeansError> for Fail {
    fn from(e: MeansError) -> Fail {
        Fail::Means(e.0)
    }
}

/// A value and its undefined bits.
type Vu = (u64, u64);

/// The seeded content of memory never written (splitmix64 of the address).
fn fill_byte(seed: u64, a: u64) -> u64 {
    let mut z = a.wrapping_add(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15));
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    (z ^ (z >> 31)) & 0xFF
}

/// Byte memory: explicit bytes, else the fill (None: zero); bytes carry an undefined mask.
#[derive(Default)]
struct Memory {
    seed: Option<u64>,
    b: HashMap<u64, (u64, u64)>,
}

impl Memory {
    fn byte(&self, a: u64) -> (u64, u64) {
        if let Some(&x) = self.b.get(&a) {
            return x;
        }
        (self.seed.map_or(0, |s| fill_byte(s, a)), 0)
    }

    fn load(&self, n: u64, a: u64) -> Vu {
        let (mut v, mut u) = (0, 0);
        for k in 0..n.min(8) {
            let (x, y) = self.byte(a.wrapping_add(k));
            v |= x << (8 * k);
            u |= y << (8 * k);
        }
        (v, u)
    }

    fn store(&mut self, n: u64, a: u64, v: u64, u: u64) {
        for k in 0..n {
            let b = if k < 8 { ((v >> (8 * k)) & 255, (u >> (8 * k)) & 255) } else { (0, 0) };
            self.b.insert(a.wrapping_add(k), b);
        }
    }
}

/// Registers per file and scalars, in the library's declaration order.
struct Machine {
    r: Vec<Vec<Vu>>,
    s: Vec<Vu>,
    mem: Memory,
}

impl Machine {
    fn new(lib: &Lib) -> Machine {
        Machine {
            r: lib.files.iter().map(|(_, (n, _))| vec![(0, 0); *n as usize]).collect(),
            s: vec![(0, 0); lib.scalars.len()],
            mem: Memory::default(),
        }
    }
}

const BOOL: [&str; 15] =
    ["==", "!=", "<", "<=", ">", ">=", "!", "ult", "ule", "fits", "feq", "flt", "fle", "fisnan", "fissnan"];
const BINS: [&str; 16] = ["+", "-", "*", "&", "|", "^", "<<", ">>", "==", "!=", "<", "<=", ">", ">=", "/", "%"];

fn cannot() -> MeansError {
    MeansError("cannot compile ? (unknown register or state)".into())
}

/// An IR fiatm cannot compile (a register, scalar or node the library lacks) fails before
/// it runs, as `MK` does.
fn check_ir(lib: &Lib, body: &[St]) -> Result<(), MeansError> {
    let reg = |f: &str, i: u64| match lib.files.get(f) {
        Some((n, _)) if i < *n => Ok(()),
        _ => Err(cannot()),
    };
    fn ex(lib: &Lib, x: &Ex, reg: &dyn Fn(&str, u64) -> Result<(), MeansError>) -> Result<(), MeansError> {
        match x {
            Ex::Reg(r) => reg(&r.file, r.idx),
            Ex::St(n) => lib.scalars.get(n).map(|_| ()).ok_or_else(cannot),
            Ex::Un(_, a) => ex(lib, a, reg),
            Ex::Bin(o, a, b) => {
                ex(lib, a, reg)?;
                ex(lib, b, reg)?;
                if BINS.contains(o) {
                    Ok(())
                } else {
                    Err(cannot())
                }
            }
            Ex::Call(_, a) => {
                if a.len() > 8 {
                    return Err(cannot());
                }
                a.iter().try_for_each(|x| ex(lib, x, reg))
            }
            Ex::K(_) | Ex::Pc | Ex::Pcn | Ex::Tmp(_) | Ex::Undef => Ok(()),
            _ => Err(cannot()),
        }
    }
    for st in body {
        match st {
            St::Store(n, a, v) => {
                ex(lib, n, &reg)?;
                ex(lib, a, &reg)?;
                ex(lib, v, &reg)?;
            }
            St::If(c, a, b) => {
                ex(lib, c, &reg)?;
                check_ir(lib, a)?;
                check_ir(lib, b)?;
            }
            St::WPc(e) | St::WTmp(_, e) => ex(lib, e, &reg)?,
            St::WSt(n, e) => {
                ex(lib, e, &reg)?;
                if !lib.scalars.contains(n) {
                    return Err(cannot());
                }
            }
            St::WReg(r, e) => {
                ex(lib, e, &reg)?;
                reg(&r.file, r.idx)?;
            }
            St::Trap(_) => {}
            _ => return Err(cannot()),
        }
    }
    Ok(())
}

fn sar(x: u64, n: u64) -> u64 {
    ((x as i64) >> n.min(63)) as u64
}

fn shr(x: u64, n: i128) -> u64 {
    if (0..64).contains(&n) {
        x >> n
    } else {
        0
    }
}

fn shl(x: u64, n: i128) -> u64 {
    if (0..64).contains(&n) {
        x << n
    } else {
        0
    }
}

fn sext(n: i128, x: u64) -> u64 {
    if n >= 64 {
        return x;
    }
    let x = x & ones(n);
    if n > 0 && (x >> (n - 1)) & 1 != 0 {
        x.wrapping_sub(1 << n)
    } else {
        x
    }
}

/// Bits a carry from the lowest undefined bit can reach.
fn wrap_up(u: u64) -> u64 {
    if u != 0 {
        M << u.trailing_zeros()
    } else {
        0
    }
}

/// `undefined`: tracked, a fault, or a fixed value.
#[derive(Clone, Copy)]
enum Undef {
    Track,
    Stop,
    Value(u64),
}

struct Run<'a> {
    lib: &'a Lib,
    m: &'a mut Machine,
    here: u64,
    size: u64,
    undef: Undef,
    tmp: HashMap<String, Vu>,
    npc: Option<Vu>,
    trap: Option<String>,
    stores: Vec<(u64, u64, u64, u64)>,
    loads: Vec<(u64, u64)>,
}

/// A run's failure: a fault, or an IR naming state the library lacks.
enum Stop {
    Fault(Fault),
    Means(MeansError),
}

impl From<MeansError> for Stop {
    fn from(e: MeansError) -> Stop {
        Stop::Means(e)
    }
}

fn fault<T>(m: impl Into<String>) -> Result<T, Stop> {
    Err(Stop::Fault(Fault(m.into())))
}

impl Run<'_> {
    fn undefined(&self) -> Result<Vu, Stop> {
        match self.undef {
            Undef::Track => Ok((0, M)),
            Undef::Stop => fault("an undefined value was used"),
            Undef::Value(v) => Ok((v, 0)),
        }
    }

    fn ex(&mut self, x: &Ex) -> Result<Vu, Stop> {
        Ok(match x {
            Ex::K(v) => (*v, 0),
            Ex::Pc => (self.here, 0),
            Ex::Pcn => (self.here.wrapping_add(self.size), 0),
            Ex::Tmp(n) => self.tmp.get(n).copied().unwrap_or((0, 0)),
            Ex::St(n) => match self.lib.scalars.index(n) {
                Some(i) => self.m.s[i],
                None => return Err(cannot().into()),
            },
            Ex::Reg(r) => {
                let (v, u) = self.reg(&r.file, r.idx)?;
                if r.lo == 0 && r.bits == 64 {
                    return Ok((v, u));
                }
                let mk = ones(r.bits);
                (shr(v, r.lo) & mk, shr(u, r.lo) & mk)
            }
            Ex::Undef => self.undefined()?,
            Ex::Un(o, a) => {
                let a = self.ex(a)?;
                self.un(o, a)
            }
            Ex::Bin(o, a, b) => {
                let a = self.ex(a)?;
                let b = self.ex(b)?;
                self.bin(o, a, b)?
            }
            Ex::Call(f, a) => {
                let args = a.iter().map(|x| self.ex(x)).collect::<Result<Vec<_>, _>>()?;
                self.call(f, &args)?
            }
            _ => return Err(cannot().into()),
        })
    }

    fn reg(&self, f: &str, i: u64) -> Result<Vu, Stop> {
        match self.lib.files.index(f) {
            Some(k) if (i as usize) < self.m.r[k].len() => Ok(self.m.r[k][i as usize]),
            _ => Err(cannot().into()),
        }
    }

    fn un(&self, o: &str, (v, u): Vu) -> Vu {
        if u == 0 {
            return (munop(o, v), 0);
        }
        match o {
            "~" => (!v & !u, u),
            "-" => {
                let w = wrap_up(u);
                (v.wrapping_neg() & !w, w)
            }
            _ => (0, (v == 0) as u64),
        }
    }

    fn bin(&self, o: &str, (va, ua): Vu, (vb, ub): Vu) -> Result<Vu, Stop> {
        if ua == 0 && ub == 0 {
            return match mbinop(o, va, vb)? {
                None => self.undefined(),
                Some(r) => Ok((r, 0)),
            };
        }
        Ok(match o {
            "&" => {
                let u = (ua | ub) & !(!va & !ua) & !(!vb & !ub);
                (va & vb & !u, u)
            }
            "|" => {
                let u = (ua | ub) & !(va & !ua) & !(vb & !ub);
                ((va | vb) & !u, u)
            }
            "^" => {
                let u = ua | ub;
                ((va ^ vb) & !u, u)
            }
            "+" | "-" | "*" => {
                let w = wrap_up(ua | ub);
                (mbinop(o, va, vb)?.unwrap_or(0) & !w, w)
            }
            "<<" | ">>" => {
                if ub != 0 {
                    return Ok((0, M));
                }
                if o == "<<" {
                    if vb < 64 {
                        let u = ua << vb;
                        ((va << vb) & !u, u)
                    } else {
                        (0, 0)
                    }
                } else {
                    let u = sar(ua, vb);
                    (sar(va, vb) & !u, u)
                }
            }
            _ if BOOL.contains(&o) => (0, 1),
            _ => (0, M),
        })
    }

    fn call(&mut self, f: &str, args: &[Vu]) -> Result<Vu, Stop> {
        if f == "load" {
            let ((n, un), (a, ua)) = (args[0], args[1]);
            if un != 0 || ua != 0 {
                return fault("an undefined address was used");
            }
            let v = self.m.mem.load(n, a);
            self.loads.push((n, a));
            return Ok(v);
        }
        if args.iter().all(|x| x.1 == 0) {
            let vs: Vec<u64> = args.iter().map(|x| x.0).collect();
            return match mcall(f, &vs) {
                Err(e) => fault(format!("{f}: {}", e.0)),
                Ok(None) => self.undefined(),
                Ok(Some(r)) => Ok((r, 0)),
            };
        }
        if (f == "sext" || f == "zext") && args[0].1 == 0 {
            let (w, (v, u)) = (args[0].0, args[1]);
            let r = mcall(f, &[w, v]).and_then(|a| Ok((a, mcall(f, &[w, u])?)));
            return match r {
                Ok((Some(a), Some(b))) => Ok((a, b)),
                Ok(_) => Ok((0, 0)),
                Err(e) => fault(format!("{f}: {}", e.0)),
            };
        }
        if f == "lshr" && args[1].1 == 0 {
            let ((v, u), n) = (args[0], args[1].0);
            return Ok(if n < 64 { (v >> n, u >> n) } else { (0, 0) });
        }
        if BOOL.contains(&f) {
            return Ok((0, 1));
        }
        Ok((0, M))
    }

    fn body(&mut self, b: &[St]) -> Result<(), Stop> {
        for st in b {
            match st {
                St::Trap(w) => self.trap = Some(w.clone()),
                St::Store(n, a, v) => {
                    let (n, un) = self.ex(n)?;
                    let (a, ua) = self.ex(a)?;
                    let (v, uv) = self.ex(v)?;
                    if un != 0 || ua != 0 {
                        return fault("an undefined address was used");
                    }
                    let mk = if n >= 8 { M } else { (1u64 << (8 * n)) - 1 };
                    self.stores.push((n, a, v & mk, uv & mk));
                    self.m.mem.store(n, a, v, uv);
                }
                St::If(c, th, el) => {
                    let (v, u) = self.ex(c)?;
                    if v != 0 {
                        self.body(th)?;
                    } else if u == 0 {
                        self.body(el)?;
                    } else {
                        return fault("an undefined condition was used");
                    }
                }
                St::WPc(e) => self.npc = Some(self.ex(e)?),
                St::WTmp(n, e) => {
                    let v = self.ex(e)?;
                    self.tmp.insert(n.clone(), v);
                }
                St::WSt(n, e) => {
                    let (v, u) = self.ex(e)?;
                    let Some(i) = self.lib.scalars.index(n) else { return Err(cannot().into()) };
                    let mk = ones(*self.lib.scalars.get(n).unwrap() as i128);
                    self.m.s[i] = (v & mk, u & mk);
                }
                St::WReg(r, e) => {
                    let (v, u) = self.ex(e)?;
                    let (ov, ou) = self.reg(&r.file, r.idx)?;
                    let (nv, nu) = if r.lo == 0 && r.bits == 64 {
                        (v, u)
                    } else if r.mode == "zext" {
                        let mk = ones(r.bits);
                        (shl(v & mk, r.lo), shl(u & mk, r.lo))
                    } else if r.mode == "sext" {
                        (sext(r.bits, v), sext(r.bits, u))
                    } else {
                        let mk = shl(ones(r.bits), r.lo);
                        ((ov & !mk) | (shl(v, r.lo) & mk), (ou & !mk) | (shl(u, r.lo) & mk))
                    };
                    let k = self.lib.files.index(&r.file).unwrap();
                    self.m.r[k][r.idx as usize] = (nv & !nu, nu);
                }
                _ => return Err(cannot().into()),
            }
        }
        Ok(())
    }
}

// ---------------------------------------------------------------- the request loop

/// Python's int(t, base) on a stripped string, reduced mod 2^64.
fn pyint(t: &str, base: u32) -> Option<u64> {
    let t = t.trim();
    let (neg, mut d) = match t.as_bytes().first() {
        Some(b'-') => (true, &t[1..]),
        Some(b'+') => (false, &t[1..]),
        _ => (false, t),
    };
    if base == 16 && (d.starts_with("0x") || d.starts_with("0X")) {
        d = &d[2..];
        d = d.strip_prefix('_').unwrap_or(d);
    }
    if d.is_empty() || d.starts_with('_') || d.ends_with('_') || d.contains("__") {
        return None;
    }
    let mut v = 0u64;
    for c in d.chars() {
        if c == '_' {
            continue;
        }
        v = v.wrapping_mul(base as u64).wrapping_add(c.to_digit(base)? as u64);
    }
    Some(if neg { v.wrapping_neg() } else { v })
}

/// A request number: decimal or `0x` hex, a leading `-` negating modulo 2^64.
fn num(t: &str) -> Result<u64, Fail> {
    let t = t.trim();
    if let Some(r) = t.strip_prefix('-') {
        return Ok(num(r)?.wrapping_neg());
    }
    let base = if t.starts_with("0x") || t.starts_with("0X") { 16 } else { 10 };
    pyint(t, base).ok_or_else(|| Fail::Bad(format!("invalid literal for int() with base {base}: '{t}'")))
}

/// A value, `/MASK` when it has undefined bits.
fn hx((v, u): Vu) -> String {
    if u != 0 {
        format!("{v:#x}/{u:#x}")
    } else {
        format!("{v:#x}")
    }
}

fn items(field: &str) -> Vec<&str> {
    if field.is_empty() || field == "-" {
        vec![]
    } else {
        field.split(',').collect()
    }
}

fn unpack2(s: &str, sep: char, right: bool) -> Result<(&str, &str), Fail> {
    let r = if right { s.rsplit_once(sep) } else { s.split_once(sep) };
    r.ok_or_else(|| Fail::Bad("not enough values to unpack (expected 2, got 1)".into()))
}

fn parse_state(lib: &Lib, regs: &str, scalars: &str, mem: &str) -> Result<Machine, Fail> {
    let mut m = Machine::new(lib);
    for it in items(regs) {
        let (fi, v) = unpack2(it, '=', false)?;
        let (f, i) = unpack2(fi, ':', true)?;
        let i = num(i)?;
        match lib.files.index(f) {
            Some(k) if (i as usize) < m.r[k].len() && i <= usize::MAX as u64 => m.r[k][i as usize] = (num(v)?, 0),
            _ => return Err(Fail::Bad(format!("no register {f}:{i}"))),
        }
    }
    for it in items(scalars) {
        let (n, v) = unpack2(it, '=', false)?;
        let Some(k) = lib.scalars.index(n) else { return Err(Fail::Bad(format!("no scalar {n}"))) };
        m.s[k] = (num(v)? & ones(*lib.scalars.get(n).unwrap() as i128), 0);
    }
    for it in items(mem) {
        if it == "zero" {
            m.mem.seed = None;
        } else if let Some(s) = it.strip_prefix("fill:") {
            m.mem.seed = Some(num(s)?);
        } else {
            let (a, b) = unpack2(it, ':', false)?;
            let a = num(a)?;
            let cs: Vec<char> = b.chars().collect();
            for k in 0..cs.len() / 2 {
                let h: String = cs[2 * k..2 * k + 2].iter().collect();
                let v = pyint(&h, 16)
                    .ok_or_else(|| Fail::Bad(format!("invalid literal for int() with base 16: '{}'", h.trim())))?;
                m.mem.b.insert(a.wrapping_add(k as u64), (v & M, 0));
            }
        }
    }
    Ok(m)
}

fn bound(lib: &Lib, kind: &str, pc: u64, stmt: &str) -> Result<Option<(String, Vec<St>)>, Fail> {
    let Some((m, f)) = lib.find(stmt, kind == "p") else { return Ok(None) };
    let ir = lib.bind(m, &f, &[("$", pc)])?;
    Ok(Some((m.wh.clone(), ir)))
}

fn run_request(lib: &Lib, f: &[&str]) -> Result<Vec<String>, Fail> {
    let (kind, pc, size, undef, regs, scalars, mem, stmt) = (f[1], f[2], f[3], f[4], f[5], f[6], f[7], f[8]);
    let (pc, size) = (num(pc)?, num(size)?);
    let undef = match undef {
        "track" => Undef::Track,
        "stop" => Undef::Stop,
        u => Undef::Value(num(u)?),
    };
    let mut mach = parse_state(lib, regs, scalars, mem)?;
    let Some((_, ir)) = bound(lib, kind, pc, stmt)? else { return Ok(vec!["NONE".into()]) };
    let (r0, s0) = (mach.r.clone(), mach.s.clone());
    check_ir(lib, &ir)?;
    let mut r = Run {
        lib,
        m: &mut mach,
        here: pc,
        size,
        undef,
        tmp: HashMap::new(),
        npc: None,
        trap: None,
        stores: Vec::new(),
        loads: Vec::new(),
    };
    match r.body(&ir) {
        Ok(()) => {}
        Err(Stop::Fault(Fault(e))) => return Ok(vec![format!("FAULT\t{e}")]),
        Err(Stop::Means(e)) => return Err(e.into()),
    }
    let npc = r.npc.unwrap_or((pc.wrapping_add(size), 0));
    let trap = r.trap.take().unwrap_or_else(|| "-".into());
    let stores: Vec<String> = r.stores.iter().map(|&(n, a, v, u)| format!("{n}@{a:#x}={}", hx((v, u)))).collect();
    let loads: Vec<String> = r.loads.iter().map(|&(n, a)| format!("{n}@{a:#x}")).collect();
    let mut rs = Vec::new();
    for (k, (fname, _)) in lib.files.iter().enumerate() {
        for (i, x) in mach.r[k].iter().enumerate() {
            if *x != r0[k][i] {
                rs.push(format!("{fname}:{i}={}", hx(*x)));
            }
        }
    }
    let ss: Vec<String> = lib
        .scalars
        .iter()
        .enumerate()
        .filter(|(k, _)| mach.s[*k] != s0[*k])
        .map(|(k, (n, _))| format!("{n}={}", hx(mach.s[k])))
        .collect();
    let or_dash = |v: Vec<String>| if v.is_empty() { "-".to_string() } else { v.join(",") };
    Ok(vec![["OK".into(), hx(npc), trap, or_dash(rs), or_dash(ss), or_dash(stores), or_dash(loads)].join("\t")])
}

fn try_request(lib: &Lib, f: &[&str]) -> Result<Vec<String>, Fail> {
    match (f[0], f.len()) {
        ("IR", 4) => {
            let pc = num(f[2])?;
            Ok(match bound(lib, f[1], pc, f[3])? {
                None => vec!["NONE".into()],
                Some((wh, ir)) => vec![format!("OK\t{wh}\t{}", ir_repr(&ir))],
            })
        }
        ("RUN", 9) => run_request(lib, f),
        ("SMT", 5) => {
            let pc = num(f[2])?;
            let Some((wh, ir)) = bound(lib, f[1], pc, f[4])? else { return Ok(vec!["NONE".into()]) };
            let text = smt::export(lib, &ir, pc, num(f[3])?, f[4], &wh)?;
            let lines: Vec<String> = text.split('\n').map(String::from).collect();
            let mut out = vec![format!("OK\t{}", lines.len())];
            out.extend(lines);
            Ok(out)
        }
        _ => Ok(vec!["BAD\tunknown request".into()]),
    }
}

/// One request line -> the answer lines.
fn request(lib: &Lib, line: &str) -> Vec<String> {
    let f: Vec<&str> = line.split('\t').collect();
    match try_request(lib, &f) {
        Ok(a) => a,
        Err(Fail::Means(e)) => vec![format!("ERR\t{e}")],
        Err(Fail::Bad(e)) => vec![format!("BAD\t{e}")],
    }
}

const USAGE: &str = "usage: fiat --meanings LIB[,LIB...]                       requests on stdin (docs/SIMULATE.md)\n       fiat --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   SMT-LIB2 on stdout\n";

/// `--meanings`: `argv` holds the arguments after it. Returns the exit code.
pub fn main(argv: &[String]) -> i32 {
    let out = std::io::stdout();
    let mut out = out.lock();
    if argv.is_empty() {
        eprint!("{USAGE}");
        return 2;
    }
    let paths: Vec<String> = argv[0].split(',').map(String::from).collect();
    let lib = match Lib::new(&paths) {
        Ok(l) => l,
        Err(e) => {
            let _ = writeln!(out, "ERR\t{}", e.0);
            return 1;
        }
    };
    let rest = &argv[1..];
    if rest.is_empty() {
        let _ = writeln!(out, "READY");
        let _ = out.flush();
        let stdin = std::io::stdin();
        let mut inp = stdin.lock();
        let mut buf = Vec::new();
        loop {
            buf.clear();
            match inp.read_until(b'\n', &mut buf) {
                Ok(0) | Err(_) => break,
                Ok(_) => {}
            }
            let line = String::from_utf8_lossy(&buf);
            let line = line.strip_suffix('\n').unwrap_or(&line);
            if line.is_empty() {
                continue;
            }
            let _ = writeln!(out, "{}", request(&lib, line).join("\n"));
            let _ = out.flush();
        }
        return 0;
    }
    if rest[0] == "--smt" && rest.len() >= 2 {
        let kind = if rest.iter().any(|a| a == "--portable") { "p" } else { "n" };
        let pos: Vec<&str> = rest[2..].iter().filter(|a| *a != "--portable").map(|a| a.as_str()).collect();
        let pc = pos.first().copied().unwrap_or("0");
        let size = pos.get(1).copied().unwrap_or("4");
        let ans = request(&lib, &["SMT", kind, pc, size, &rest[1]].join("\t"));
        if ans[0].starts_with("OK") {
            let _ = writeln!(out, "{}", ans[1..].join("\n"));
            return 0;
        }
        eprintln!("fiat: {}", ans[0]);
        return 1;
    }
    eprint!("{USAGE}");
    2
}
