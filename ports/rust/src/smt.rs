//! SMT-LIB2 export of a statement's meaning (docs/SIMULATE.md section 6), mirroring
//! `ports/python/fiat/smt.py` term for term so the text is byte-identical.
//!
//! Layer: port L5. The bound IR runs symbolically: inputs are declared constants, every
//! compound term gets a name (`(define-fun t.N () SORT TERM)`, the same sort and text always
//! the same name, numbered in the order terms are built). Terms whose operands are all
//! constants fold with the interpreter's operations ([`crate::meanings`]). `if` runs both arms
//! and merges the state with `ite`. Invariant: Rust evaluates in the order Python does (each
//! argument bound with `let` before the call that uses it), since the numbering follows it.
//!
//! Names: `in.r.FILE.N`, `in.s.NAME`, `in.mem`; `undef.N` (free); `out.pc`, `out.trap`,
//! `out.r.FILE.N`, `out.s.NAME`, `out.mem`. Floating point uses the FloatingPoint theory and
//! Z3's `fp.to_ieee_bv`: the logic is QF_ABVFP, else QF_ABV.

use crate::ieee754;
use crate::meanings::{binop as mbinop, call as mcall, ones, unop as munop, Ex, Lib, MeansError, St, M, R};
use std::collections::{HashMap, HashSet};

const BV: &str = "(_ BitVec 64)";
const B8: &str = "(_ BitVec 8)";
const MEM: &str = "(Array (_ BitVec 64) (_ BitVec 8))";
const RMS: [&str; 5] = ["RNE", "RTZ", "RTN", "RTP", "RNA"];

/// Exponent bits and precision of format width `w`.
fn fpf(w: u64) -> Option<(u64, u64)> {
    match w {
        32 => Some((8, 24)),
        64 => Some((11, 53)),
        _ => None,
    }
}

/// A `w`-bit literal: hex when `w` is a multiple of 4, else binary.
fn bv(v: u64, w: u64) -> String {
    let v = v & ones(w as i128);
    if w.is_multiple_of(4) {
        format!("#x{:0width$x}", v, width = (w / 4) as usize)
    } else {
        format!("#b{:0width$b}", v, width = w as usize)
    }
}

/// A value: a constant or the name of a `(_ BitVec 64)` term.
#[derive(Clone, Debug, PartialEq)]
enum V {
    K(u64),
    T(String),
}

use V::K;

/// The script: declarations and named definitions in order.
#[derive(Default)]
struct Out {
    lines: Vec<String>,
    names: HashMap<(String, String), String>,
    n: usize,
    undefs: usize,
    fp: bool,
}

impl Out {
    fn name(&mut self, sort: &str, term: String) -> String {
        let key = (sort.to_string(), term);
        if let Some(n) = self.names.get(&key) {
            return n.clone();
        }
        self.n += 1;
        let nm = format!("t.{}", self.n);
        self.lines.push(format!("(define-fun {nm} () {sort} {})", key.1));
        self.names.insert(key, nm.clone());
        nm
    }

    fn declare(&mut self, nm: String, sort: &str) -> String {
        self.lines.push(format!("(declare-const {nm} {sort})"));
        nm
    }

    fn undef(&mut self) -> V {
        self.undefs += 1;
        V::T(self.declare(format!("undef.{}", self.undefs), BV))
    }
}

/// Registers, scalars, temporaries, memory, next pc and trap code of one path.
#[derive(Clone)]
struct State {
    r: HashMap<(String, u64), V>,
    s: HashMap<String, V>,
    t: HashMap<String, V>,
    mem: Option<String>,
    npc: Option<V>,
    trap: V,
}

impl State {
    fn new() -> State {
        State { r: HashMap::new(), s: HashMap::new(), t: HashMap::new(), mem: None, npc: None, trap: K(0) }
    }
}

/// Why a floating-point builtin did not export: the interpreter faults (a fresh undef), or
/// the export cannot express it (an error).
enum FpErr {
    Fault,
    Means(MeansError),
}

impl From<MeansError> for FpErr {
    fn from(e: MeansError) -> FpErr {
        FpErr::Means(e)
    }
}

type F<T> = std::result::Result<T, FpErr>;

fn cannot() -> MeansError {
    MeansError("cannot compile ? (unknown register or state)".into())
}

struct Exporter<'a> {
    lib: &'a Lib,
    here: u64,
    size: u64,
    o: Out,
    inputs: HashMap<String, String>,
    traps: Vec<String>,
    wrote_r: HashSet<(String, u64)>,
    wrote_s: HashSet<String>,
    stored: bool,
}

const TRUE: &str = "true";
const FALSE: &str = "false";

impl Exporter<'_> {
    // ---- terms

    fn t(&self, v: &V) -> String {
        match v {
            K(k) => bv(*k, 64),
            V::T(s) => s.clone(),
        }
    }

    fn mk(&mut self, term: String) -> V {
        V::T(self.o.name(BV, term))
    }

    /// A Bool term, named.
    fn mkb(&mut self, term: String) -> String {
        self.o.name("Bool", term)
    }

    fn b2v(&mut self, c: &str) -> V {
        match c {
            TRUE => K(1),
            FALSE => K(0),
            _ => self.mk(format!("(ite {c} {} {})", bv(1, 64), bv(0, 64))),
        }
    }

    /// `c` a Bool term; `a`, `b` values.
    fn ite(&mut self, c: &str, a: V, b: V) -> V {
        if a == b {
            return a;
        }
        match c {
            TRUE => a,
            FALSE => b,
            _ => {
                let (ta, tb) = (self.t(&a), self.t(&b));
                self.mk(format!("(ite {c} {ta} {tb})"))
            }
        }
    }

    /// The Bool `v != 0`.
    fn nz(&mut self, v: &V) -> String {
        match v {
            K(k) => (if *k != 0 { TRUE } else { FALSE }).into(),
            V::T(s) => self.mkb(format!("(distinct {s} {})", bv(0, 64))),
        }
    }

    fn eqb(&mut self, a: &V, b: &V) -> String {
        if let (K(x), K(y)) = (a, b) {
            return (if x == y { TRUE } else { FALSE }).into();
        }
        let (ta, tb) = (self.t(a), self.t(b));
        self.mkb(format!("(= {ta} {tb})"))
    }

    fn notb(&mut self, c: &str) -> String {
        match c {
            TRUE => FALSE.into(),
            FALSE => TRUE.into(),
            _ => self.mkb(format!("(not {c})")),
        }
    }

    fn andb(&mut self, cs: &[&str]) -> String {
        let cs: Vec<&str> = cs.iter().copied().filter(|c| *c != TRUE).collect();
        if cs.contains(&FALSE) {
            return FALSE.into();
        }
        match cs.len() {
            0 => TRUE.into(),
            1 => cs[0].into(),
            _ => self.mkb(format!("(and {})", cs.join(" "))),
        }
    }

    fn orb(&mut self, cs: &[&str]) -> String {
        let cs: Vec<&str> = cs.iter().copied().filter(|c| *c != FALSE).collect();
        if cs.contains(&TRUE) {
            return TRUE.into();
        }
        match cs.len() {
            0 => FALSE.into(),
            1 => cs[0].into(),
            _ => self.mkb(format!("(or {})", cs.join(" "))),
        }
    }

    fn input(&mut self, key: String, nm: String, sort: &str) -> String {
        if let Some(s) = self.inputs.get(&key) {
            return s.clone();
        }
        let s = self.o.declare(nm, sort);
        self.inputs.insert(key, s.clone());
        s
    }

    fn reg(&mut self, st: &mut State, f: &str, i: u64) -> R<V> {
        let key = (f.to_string(), i);
        if let Some(v) = st.r.get(&key) {
            return Ok(v.clone());
        }
        match self.lib.files.get(f) {
            Some((n, _)) if i < *n => {}
            _ => return Err(cannot()),
        }
        let v = V::T(self.input(format!("r\0{f}\0{i}"), format!("in.r.{f}.{i}"), BV));
        st.r.insert(key, v.clone());
        Ok(v)
    }

    fn scalar(&mut self, st: &mut State, n: &str) -> R<V> {
        if let Some(v) = st.s.get(n) {
            return Ok(v.clone());
        }
        if !self.lib.scalars.contains(n) {
            return Err(cannot());
        }
        let v = V::T(self.input(format!("s\0{n}"), format!("in.s.{n}"), BV));
        st.s.insert(n.to_string(), v.clone());
        Ok(v)
    }

    fn memory(&mut self, st: &mut State) -> String {
        if st.mem.is_none() {
            st.mem = Some(self.input("mem".into(), "in.mem".into(), MEM));
        }
        st.mem.clone().unwrap()
    }

    // ---- integer operations

    fn binop(&mut self, o: &str, a: V, b: V) -> V {
        if let (K(x), K(y)) = (&a, &b) {
            return match mbinop(o, *x, *y).expect("an operator of the IR") {
                None => self.o.undef(),
                Some(v) => K(v),
            };
        }
        let (ta, tb) = (self.t(&a), self.t(&b));
        let op = match o {
            "+" => "bvadd",
            "-" => "bvsub",
            "*" => "bvmul",
            "&" => "bvand",
            "|" => "bvor",
            "^" => "bvxor",
            "<<" => "bvshl",
            ">>" => "bvashr",
            _ => "",
        };
        if !op.is_empty() {
            return self.mk(format!("({op} {ta} {tb})"));
        }
        let cmp = match o {
            "==" => "=",
            "!=" => "distinct",
            "<" => "bvslt",
            "<=" => "bvsle",
            ">" => "bvsgt",
            ">=" => "bvsge",
            _ => "",
        };
        if !cmp.is_empty() {
            let c = self.mkb(format!("({cmp} {ta} {tb})"));
            return self.b2v(&c);
        }
        // `/` and `%`
        let q = self.mk(format!("({} {ta} {tb})", if o == "/" { "bvsdiv" } else { "bvsrem" }));
        let z = self.eqb(&b, &K(0));
        let u = self.o.undef();
        self.ite(&z, u, q)
    }

    fn unop(&mut self, o: &str, a: V) -> V {
        let a = match a {
            K(k) => return K(munop(o, k)),
            V::T(s) => s,
        };
        match o {
            "-" => self.mk(format!("(bvneg {a})")),
            "~" => self.mk(format!("(bvnot {a})")),
            _ => {
                let c = self.mkb(format!("(= {a} {})", bv(0, 64)));
                self.b2v(&c)
            }
        }
    }

    fn bin(&mut self, o: &str, a: V, b: u64) -> V {
        self.binop(o, a, K(b))
    }

    fn konst(&self, v: &V, what: &str) -> R<u64> {
        match v {
            K(k) => Ok(*k),
            _ => Err(MeansError(format!("SMT: {what} must be a constant"))),
        }
    }

    /// sext/zext of the low n bits, n a constant 1..64 (0 for zext).
    fn ext(&mut self, f: &str, n: i128, x: V) -> V {
        if n == 64 {
            return x;
        }
        if n == 0 {
            return K(0);
        }
        let tx = self.t(&x);
        let kind = if f == "sext" { "sign" } else { "zero" };
        self.mk(format!("((_ {kind}_extend {}) ((_ extract {} 0) {tx}))", 64 - n, n - 1))
    }

    /// `lshr(a, b)` (the export's `call(None, 'lshr', ...)`).
    fn lshr(&mut self, a: V, b: V) -> V {
        if let (K(x), K(y)) = (&a, &b) {
            return K(if *y < 64 { x >> y } else { 0 });
        }
        let (ta, tb) = (self.t(&a), self.t(&b));
        self.mk(format!("(bvlshr {ta} {tb})"))
    }

    fn call(&mut self, st: &mut State, f: &str, a: Vec<V>) -> R<V> {
        if f != "load" && a.iter().all(|x| matches!(x, K(_))) {
            let ks: Vec<u64> = a.iter().map(|x| if let K(k) = x { *k } else { 0 }).collect();
            return Ok(match mcall(f, &ks) {
                Ok(Some(v)) => K(v),
                _ => self.o.undef(),
            });
        }
        let tt: Vec<String> = a.iter().map(|x| self.t(x)).collect();
        match f {
            "sext" | "zext" => {
                if let K(n) = a[0] {
                    if (f == "sext" && !(1..=64).contains(&n)) || n > 64 {
                        return Ok(self.o.undef());
                    }
                    return Ok(self.ext(f, n as i128, a[1].clone()));
                }
                if f == "zext" {
                    let c = self.mkb(format!("(bvuge {} {})", tt[0], bv(64, 64)));
                    let s = self.binop("<<", K(1), a[0].clone());
                    let s = self.bin("-", s, 1);
                    let m = self.binop("&", a[1].clone(), s);
                    return Ok(self.ite(&c, a[1].clone(), m));
                }
                let sh = self.binop("-", K(64), a[0].clone());
                let l = self.binop("<<", a[1].clone(), sh.clone());
                Ok(self.binop(">>", l, sh))
            }
            "ult" | "ule" => {
                let c = self.mkb(format!("(bv{f} {} {})", tt[0], tt[1]));
                Ok(self.b2v(&c))
            }
            "lshr" => Ok(self.mk(format!("(bvlshr {} {})", tt[0], tt[1]))),
            "udiv" | "urem" => {
                let q = self.mk(format!("(bv{f} {} {})", tt[0], tt[1]));
                let z = self.eqb(&a[1], &K(0));
                let u = self.o.undef();
                Ok(self.ite(&z, u, q))
            }
            "mulh" | "mulhu" | "mulhsu" => {
                let x = if f == "mulhu" { "zero" } else { "sign" };
                let y = if f == "mulh" { "sign" } else { "zero" };
                Ok(self.mk(format!(
                    "((_ extract 127 64) (bvmul ((_ {x}_extend 64) {}) ((_ {y}_extend 64) {})))",
                    tt[0], tt[1]
                )))
            }
            "udiv128" | "urem128" | "sdiv128" | "srem128" => {
                let op = match f {
                    "udiv128" => "bvudiv",
                    "urem128" => "bvurem",
                    "sdiv128" => "bvsdiv",
                    _ => "bvsrem",
                };
                let x = if f.starts_with('s') { "sign" } else { "zero" };
                let q = self.mk(format!(
                    "((_ extract 63 0) ({op} (concat {} {}) ((_ {x}_extend 64) {})))",
                    tt[0], tt[1], tt[2]
                ));
                let z = self.eqb(&a[2], &K(0));
                let u = self.o.undef();
                Ok(self.ite(&z, u, q))
            }
            "load" => {
                let n = self.konst(&a[0], "the width of load")?;
                let mem = self.memory(st);
                let mut parts = Vec::new();
                for k in 0..n.min(8) {
                    let ad = self.bin("+", a[1].clone(), k);
                    let ad = self.t(&ad);
                    parts.push(self.o.name(B8, format!("(select {mem} {ad})")));
                }
                if parts.is_empty() {
                    return Ok(K(0));
                }
                let v = if parts.len() == 1 {
                    parts[0].clone()
                } else {
                    let rev: Vec<&str> = parts.iter().rev().map(|s| s.as_str()).collect();
                    self.o.name(&format!("(_ BitVec {})", 8 * parts.len()), format!("(concat {})", rev.join(" ")))
                };
                if parts.len() == 8 {
                    return Ok(V::T(v));
                }
                Ok(self.mk(format!("((_ zero_extend {}) {v})", 64 - 8 * parts.len())))
            }
            "clz" | "ctz" => {
                let mut v = K(64);
                for k in (0..64u64).rev() {
                    let i = if f == "clz" { 63 - k } else { k };
                    let c = self.mkb(format!("(= ((_ extract {i} {i}) {}) #b1)", tt[0]));
                    v = self.ite(&c, K(k), v);
                }
                Ok(v)
            }
            "cpop" => {
                let xs: Vec<String> =
                    (0..64).map(|i| format!("((_ zero_extend 63) ((_ extract {i} {i}) {}))", tt[0])).collect();
                Ok(self.mk(format!("(bvadd {})", xs.join(" "))))
            }
            "clmul" | "clmulh" | "clmulr" => {
                let w = self.o.name("(_ BitVec 128)", format!("((_ zero_extend 64) {})", tt[0]));
                let mut acc = "(_ bv0 128)".to_string();
                for i in 0..64 {
                    acc = self.o.name(
                        "(_ BitVec 128)",
                        format!(
                            "(bvxor {acc} (ite (= ((_ extract {i} {i}) {}) #b1) (bvshl {w} (_ bv{i} 128)) (_ bv0 128)))",
                            tt[1]
                        ),
                    );
                }
                let (hi, lo) = match f {
                    "clmul" => (63, 0),
                    "clmulh" => (127, 64),
                    _ => (126, 63),
                };
                Ok(self.mk(format!("((_ extract {hi} {lo}) {acc})")))
            }
            "crc32" => {
                let nb = self.konst(&a[3], "the byte count of crc32")?;
                if nb > 1 << 20 {
                    return Ok(self.o.undef());
                }
                let mut acc = self.bin("&", a[1].clone(), 0xFFFF_FFFF);
                for k in 0..8 * nb {
                    if k < 64 {
                        let b = self.lshr(a[2].clone(), K(k));
                        let b = self.bin("&", b, 1);
                        acc = self.binop("^", acc, b);
                    }
                    let l = self.lshr(acc.clone(), K(1));
                    let lo = self.bin("&", acc.clone(), 1);
                    let c = self.nz(&lo);
                    let p = self.ite(&c, a[0].clone(), K(0));
                    acc = self.binop("^", l, p);
                }
                Ok(acc)
            }
            "fits" => {
                let n = self.konst(&a[0], "the width of fits")?;
                if n == 0 {
                    return Ok(self.o.undef());
                }
                if n >= 64 {
                    return Ok(K(1));
                }
                let e = self.ext("sext", n as i128, a[1].clone());
                let c = self.eqb(&e, &a[1]);
                Ok(self.b2v(&c))
            }
            "decodebitmasks" => Ok(self.bitmasks(&a)),
            _ => {
                let (g, exc) = match f.strip_prefix("fexc.") {
                    Some(g) => (g, true),
                    None => (f, false),
                };
                if !exc && ieee754::arity(f) < 0 {
                    return Err(MeansError(f.into()));
                }
                match self.fp_call(g, &a) {
                    Ok((v, fl)) => Ok(if exc { fl } else { v }),
                    Err(FpErr::Fault) => Ok(self.o.undef()),
                    Err(FpErr::Means(e)) => Err(e),
                }
            }
        }
    }

    /// decodebitmasks(N, immr, imms), not all constant: a case per element size. Reserved
    /// encodings and N above 1 (a fault in the interpreter) give a fresh undef.
    fn bitmasks(&mut self, a: &[V]) -> V {
        let (n, immr, imms) = (&a[0], &a[1], &a[2]);
        let bad = self.o.undef();
        let mut cases = Vec::new();
        for l in 1..7u64 {
            let (levels, esize) = ((1u64 << l) - 1, 1u64 << l);
            let s = self.bin("&", imms.clone(), levels);
            let r = self.bin("&", immr.clone(), levels);
            let s1 = self.bin("+", s.clone(), 1);
            let sh = self.binop("<<", K(1), s1);
            let welem = self.bin("-", sh, 1);
            let emask = ones(esize as i128);
            let x = self.lshr(welem.clone(), r.clone());
            let d = self.binop("-", K(esize), r);
            let y = self.binop("<<", welem, d);
            let o = self.binop("|", x, y);
            let rot = self.bin("&", o, emask);
            let mut rep = 0u64;
            let mut k = 0;
            while k < 64 {
                rep |= 1 << k;
                k += esize;
            }
            let c = self.eqb(&s, &K(levels));
            let m = self.bin("*", rot, rep);
            cases.push(self.ite(&c, bad.clone(), m));
        }
        let mut v = bad.clone();
        for l in 1..6usize {
            let ni = self.unop("~", imms.clone());
            let b = self.bin("&", ni, 1 << l);
            let c = self.nz(&b);
            v = self.ite(&c, cases[l - 1].clone(), v);
        }
        let c1 = self.eqb(n, &K(1));
        let c0 = self.eqb(n, &K(0));
        let inner = self.ite(&c0, v, bad);
        self.ite(&c1, cases[5].clone(), inner)
    }

    // ---- expressions and statements

    fn ex(&mut self, st: &mut State, x: &Ex) -> R<V> {
        Ok(match x {
            Ex::K(k) => K(*k),
            Ex::Pc => K(self.here),
            Ex::Pcn => K(self.here.wrapping_add(self.size)),
            Ex::Tmp(n) => st.t.get(n).cloned().unwrap_or(K(0)),
            Ex::St(n) => self.scalar(st, n)?,
            Ex::Reg(r) => {
                let v = self.reg(st, &r.file, r.idx)?;
                if r.lo == 0 && r.bits == 64 {
                    return Ok(v);
                }
                let s = self.call(st, "lshr", vec![v, K(r.lo as u64)])?;
                self.bin("&", s, ones(r.bits))
            }
            Ex::Undef => self.o.undef(),
            Ex::Un(o, a) => {
                let a = self.ex(st, a)?;
                self.unop(o, a)
            }
            Ex::Bin(o, a, b) => {
                let a = self.ex(st, a)?;
                let b = self.ex(st, b)?;
                self.binop(o, a, b)
            }
            Ex::Call(f, a) => {
                let mut xs = Vec::new();
                for e in a {
                    xs.push(self.ex(st, e)?);
                }
                self.call(st, f, xs)?
            }
            _ => return Err(cannot()),
        })
    }

    fn store(&mut self, st: &mut State, n: V, a: V, v: V) -> R<()> {
        let n = self.konst(&n, "the width of store")?;
        let mut mem = self.memory(st);
        for k in 0..n {
            let byte = if k < 8 {
                let tv = self.t(&v);
                self.o.name(B8, format!("((_ extract {} {}) {tv})", 8 * k + 7, 8 * k))
            } else {
                bv(0, 8)
            };
            let ad = self.bin("+", a.clone(), k);
            let ad = self.t(&ad);
            mem = self.o.name(MEM, format!("(store {mem} {ad} {byte})"));
        }
        st.mem = Some(mem);
        self.stored = true;
        Ok(())
    }

    fn body(&mut self, st: &mut State, b: &[St]) -> R<()> {
        for x in b {
            match x {
                St::Trap(why) => {
                    if !self.traps.contains(why) {
                        self.traps.push(why.clone());
                    }
                    st.trap = K(self.traps.iter().position(|w| w == why).unwrap() as u64 + 1);
                }
                St::Store(n, a, v) => {
                    let n = self.ex(st, n)?;
                    let a = self.ex(st, a)?;
                    let v = self.ex(st, v)?;
                    self.store(st, n, a, v)?;
                }
                St::If(c, th, el) => {
                    let v = self.ex(st, c)?;
                    let c = self.nz(&v);
                    match c.as_str() {
                        TRUE => self.body(st, th)?,
                        FALSE => self.body(st, el)?,
                        _ => {
                            let (mut t, mut e) = (st.clone(), st.clone());
                            self.body(&mut t, th)?;
                            self.body(&mut e, el)?;
                            self.merge(st, &c, t, e)?;
                        }
                    }
                }
                St::WPc(e) => st.npc = Some(self.ex(st, e)?),
                St::WTmp(n, e) => {
                    let v = self.ex(st, e)?;
                    st.t.insert(n.clone(), v);
                }
                St::WSt(n, e) => {
                    let v = self.ex(st, e)?;
                    let Some(&bits) = self.lib.scalars.get(n) else { return Err(cannot()) };
                    let v = self.bin("&", v, ones(bits as i128));
                    st.s.insert(n.clone(), v);
                    self.wrote_s.insert(n.clone());
                }
                St::WReg(r, e) => {
                    let v = self.ex(st, e)?;
                    let mask = ones(r.bits);
                    let sh = |x: u64| if (0..64).contains(&r.lo) { x << r.lo } else { 0 };
                    let nv = if r.lo == 0 && r.bits == 64 {
                        v
                    } else if r.mode == "zext" {
                        let m = self.bin("&", v, mask);
                        self.bin("<<", m, r.lo as u64)
                    } else if r.mode == "sext" {
                        self.ext("sext", r.bits, v)
                    } else {
                        let mk = sh(mask);
                        let old = self.reg(st, &r.file, r.idx)?;
                        let keep = self.bin("&", old, M ^ mk);
                        let s = self.bin("<<", v, r.lo as u64);
                        let put = self.bin("&", s, mk);
                        self.binop("|", keep, put)
                    };
                    st.r.insert((r.file.clone(), r.idx), nv);
                    self.wrote_r.insert((r.file.clone(), r.idx));
                }
                _ => return Err(cannot()),
            }
        }
        Ok(())
    }

    fn file_order(&self, f: &str) -> usize {
        self.lib.files.index(f).unwrap_or(usize::MAX)
    }

    /// st = ite(c, th, el), field by field: pc, trap, registers (file, index), scalars
    /// (declaration order), temporaries (by name), memory.
    fn merge(&mut self, st: &mut State, c: &str, mut th: State, mut el: State) -> R<()> {
        let pcn = K(self.here.wrapping_add(self.size));
        let a = th.npc.clone().unwrap_or(pcn.clone());
        let b = el.npc.clone().unwrap_or(pcn);
        let npc = self.ite(c, a, b);
        st.npc = if th.npc.is_none() && el.npc.is_none() { None } else { Some(npc) };
        st.trap = self.ite(c, th.trap.clone(), el.trap.clone());
        let mut keys: Vec<(String, u64)> = th.r.keys().chain(el.r.keys()).cloned().collect();
        keys.sort_by_key(|x| (self.file_order(&x.0), x.1));
        keys.dedup();
        for (f, i) in keys {
            let a = self.reg(&mut th, &f, i)?;
            let b = self.reg(&mut el, &f, i)?;
            let v = self.ite(c, a, b);
            st.r.insert((f, i), v);
        }
        let mut ns: Vec<String> = th.s.keys().chain(el.s.keys()).cloned().collect();
        ns.sort_by_key(|n| self.lib.scalars.index(n));
        ns.dedup();
        for n in ns {
            let a = self.scalar(&mut th, &n)?;
            let b = self.scalar(&mut el, &n)?;
            let v = self.ite(c, a, b);
            st.s.insert(n, v);
        }
        let mut ts: Vec<String> = th.t.keys().chain(el.t.keys()).cloned().collect();
        ts.sort();
        ts.dedup();
        for n in ts {
            let a = th.t.get(&n).cloned().unwrap_or(K(0));
            let b = el.t.get(&n).cloned().unwrap_or(K(0));
            let v = self.ite(c, a, b);
            st.t.insert(n, v);
        }
        if th.mem != el.mem {
            let a = self.memory(&mut th);
            let b = self.memory(&mut el);
            st.mem = Some(self.o.name(MEM, format!("(ite {c} {a} {b})")));
        } else {
            // Both arms may store the same term: the store still happened.
            st.mem = th.mem.clone();
        }
        Ok(())
    }

    fn run(&mut self, ir: &[St]) -> R<Vec<String>> {
        let mut st = State::new();
        self.body(&mut st, ir)?;
        let pc = st.npc.clone().unwrap_or(K(self.here.wrapping_add(self.size)));
        let mut out = vec![
            format!("(define-fun out.pc () {BV} {})", self.t(&pc)),
            format!("(define-fun out.trap () {BV} {})", self.t(&st.trap)),
        ];
        let mut rs: Vec<(String, u64)> = self.wrote_r.iter().cloned().collect();
        if rs.iter().any(|r| self.lib.files.index(&r.0).is_none()) {
            return Err(cannot());
        }
        rs.sort_by_key(|r| (self.file_order(&r.0), r.1));
        for (f, i) in rs {
            let v = self.reg(&mut st, &f, i)?;
            out.push(format!("(define-fun out.r.{f}.{i} () {BV} {})", self.t(&v)));
        }
        let mut ss: Vec<String> = self.wrote_s.iter().cloned().collect();
        ss.sort_by_key(|n| self.lib.scalars.index(n));
        for n in ss {
            let v = self.scalar(&mut st, &n)?;
            out.push(format!("(define-fun out.s.{n} () {BV} {})", self.t(&v)));
        }
        if self.stored {
            let m = self.memory(&mut st);
            out.push(format!("(define-fun out.mem () {MEM} {m})"));
        }
        let mut lines = std::mem::take(&mut self.o.lines);
        lines.extend(out);
        Ok(lines)
    }

    // ---- floating point (docs/SIMULATE.md 6): one builtin over the FloatingPoint theory

    fn sort(w: u64, ew: Option<u64>) -> String {
        let (e, p) = fpf(w).unwrap();
        format!("(_ FloatingPoint {} {p})", ew.unwrap_or(e))
    }

    /// The low w bits of a value, a `(_ BitVec w)` term.
    fn low(&mut self, w: u64, x: &V) -> String {
        if w == 64 {
            return self.t(x);
        }
        match x {
            K(k) => bv(*k, 32),
            V::T(s) => self.o.name("(_ BitVec 32)", format!("((_ extract 31 0) {s})")),
        }
    }

    fn fp(&mut self, w: u64, x: &V) -> String {
        let (e, p) = fpf(w).unwrap();
        let l = self.low(w, x);
        self.o.name(&Self::sort(w, None), format!("((_ to_fp {e} {p}) {l})"))
    }

    fn widen(&mut self, w: u64, x: &str) -> String {
        let (e, p) = fpf(w).unwrap();
        self.o.name(&Self::sort(w, Some(e + 2)), format!("((_ to_fp {} {p}) RNE {x})", e + 2))
    }

    fn rm(&mut self, r: &V) -> String {
        if let K(k) = r {
            return (if *k < 5 { RMS[*k as usize] } else { "RNA" }).into();
        }
        let mut t = "RNA".to_string();
        for k in [3u64, 2, 1, 0] {
            let c = self.eqb(r, &K(k));
            t = self.o.name("RoundingMode", format!("(ite {c} {} {t})", RMS[k as usize]));
        }
        t
    }

    /// A non-NaN float as a zero-extended value.
    fn bits(&mut self, w: u64, f: &str) -> V {
        let b = self.o.name(&format!("(_ BitVec {w})"), format!("(fp.to_ieee_bv {f})"));
        if w == 64 {
            V::T(b)
        } else {
            self.mk(format!("((_ zero_extend 32) {b})"))
        }
    }

    fn pred(&mut self, p: &str, f: &str) -> String {
        self.mkb(format!("({p} {f})"))
    }

    fn isnan_bv(&mut self, w: u64, x: &V) -> String {
        let (e, p) = fpf(w).unwrap();
        let l = self.low(w, x);
        let ex = self.o.name(&format!("(_ BitVec {e})"), format!("((_ extract {} {}) {l})", w - 2, p - 1));
        let fr = self.o.name(&format!("(_ BitVec {})", p - 1), format!("((_ extract {} 0) {l})", p - 2));
        let a = self.mkb(format!("(= {ex} {})", bv((1 << e) - 1, e)));
        let b = self.mkb(format!("(distinct {fr} {})", bv(0, p - 1)));
        self.andb(&[&a, &b])
    }

    fn issnan_bv(&mut self, w: u64, x: &V) -> String {
        let (_, p) = fpf(w).unwrap();
        let l = self.low(w, x);
        let q = self.o.name("(_ BitVec 1)", format!("((_ extract {} {}) {l})", p - 2, p - 2));
        let n = self.isnan_bv(w, x);
        let z = self.mkb(format!("(= {q} #b0)"));
        self.andb(&[&n, &z])
    }

    /// Bit w-1 of the 64-bit value (unmasked, as fmin/fmax read it).
    fn sign_bv(&mut self, w: u64, x: &V) -> String {
        let t = self.t(x);
        self.mkb(format!("(= ((_ extract {} {}) {t}) #b1)", w - 1, w - 1))
    }

    fn fl(&mut self, nv: &str, dz: &str, of: &str, uf: &str, nx: &str) -> V {
        let mut v = K(0);
        for (c, bit) in [(nv, 16), (dz, 8), (of, 4), (uf, 2), (nx, 1)] {
            if c != FALSE {
                let x = self.ite(c, K(bit), K(0));
                v = self.binop("|", v, x);
            }
        }
        v
    }

    /// OF, UF, NX of a rounded result: `rw` the result at format w's precision with `ew`
    /// exponent bits (rounding with an unbounded exponent).
    fn rounding_flags(&mut self, w: u64, r_rtn: &str, r_rtp: &str, rw: &str, ew: u64) -> (String, String, String) {
        let (e, p) = fpf(w).unwrap();
        let s = Self::sort(w, Some(ew));
        let maxw =
            self.o.name(&s, format!("((_ to_fp {ew} {p}) RNE ((_ to_fp {e} {p}) {}))", bv(ieee754::max_finite(w), w)));
        let minw = self.o.name(&s, format!("((_ to_fp {ew} {p}) RNE ((_ to_fp {e} {p}) {}))", bv(1 << (p - 1), w)));
        let absw = self.o.name(&s, format!("(fp.abs {rw})"));
        let a = self.pred("fp.isNaN", rw);
        let b = self.pred("fp.isInfinite", rw);
        let c = self.pred("fp.isZero", rw);
        let o = self.orb(&[&a, &b, &c]);
        let fin = self.notb(&o);
        let g = self.mkb(format!("(fp.gt {absw} {maxw})"));
        let of = self.andb(&[&fin, &g]);
        let n = self.pred("fp.isNaN", r_rtn);
        let n = self.notb(&n);
        let q = self.mkb(format!("(fp.eq {r_rtn} {r_rtp})"));
        let q = self.notb(&q);
        let nx = self.andb(&[&n, &q]);
        let l = self.mkb(format!("(fp.lt {absw} {minw})"));
        let tiny = self.andb(&[&fin, &l]);
        let nof = self.notb(&of);
        let uf = self.andb(&[&tiny, &nx, &nof]);
        (of, uf, nx)
    }

    /// One floating-point builtin: (value, flags) terms.
    fn fp_call(&mut self, f: &str, a: &[V]) -> F<(V, V)> {
        self.o.fp = true;
        let n = ieee754::arity(f);
        if a.len() as i32 != n {
            return Err(MeansError(format!("ieee: {f} takes {n} arguments")).into());
        }
        let mut w = 0;
        if f != "f2f" {
            w = self.konst(&a[0], &format!("the format of {f}"))?;
            if fpf(w).is_none() {
                return Err(FpErr::Fault);
            }
        }
        match f {
            "fadd" | "fsub" | "fmul" | "fdiv" | "fsqrt" | "fma" => return Ok(self.arith(f, a, w)),
            "f2i" => return self.f2i(a, w),
            "i2f" => return self.i2f(a, w),
            "f2f" => return self.f2f(a),
            _ => {}
        }
        let (e, p) = fpf(w).unwrap();
        Ok(match f {
            "feq" | "flt" | "fle" => {
                let fa = self.fp(w, &a[1]);
                let fb = self.fp(w, &a[2]);
                let op = match f {
                    "feq" => "fp.eq",
                    "flt" => "fp.lt",
                    _ => "fp.leq",
                };
                let c = self.mkb(format!("({op} {fa} {fb})"));
                let v = self.b2v(&c);
                let (x, y) = if f == "feq" {
                    (self.issnan_bv(w, &a[1]), self.issnan_bv(w, &a[2]))
                } else {
                    (self.isnan_bv(w, &a[1]), self.isnan_bv(w, &a[2]))
                };
                let nv = self.orb(&[&x, &y]);
                (v, self.fl(&nv, FALSE, FALSE, FALSE, FALSE))
            }
            "fmin" | "fmax" => {
                let fa = self.fp(w, &a[1]);
                let fb = self.fp(w, &a[2]);
                let na = self.isnan_bv(w, &a[1]);
                let nb = self.isnan_bv(w, &a[2]);
                let sa_ = self.issnan_bv(w, &a[1]);
                let sb_ = self.issnan_bv(w, &a[2]);
                let nv = self.orb(&[&sa_, &sb_]);
                let sa = self.sign_bv(w, &a[1]);
                let sb = self.sign_bv(w, &a[2]);
                let (eqpick, gt) = if f == "fmax" {
                    let n = self.notb(&sa);
                    let e = self.orb(&[&n, &sb]);
                    (e, self.mkb(format!("(fp.gt {fa} {fb})")))
                } else {
                    let n = self.notb(&sb);
                    let e = self.orb(&[&sa, &n]);
                    (e, self.mkb(format!("(fp.lt {fa} {fb})")))
                };
                let eq = self.mkb(format!("(fp.eq {fa} {fb})"));
                let i1 = self.ite(&eqpick, a[1].clone(), a[2].clone());
                let i2 = self.ite(&gt, a[1].clone(), a[2].clone());
                let ordered = self.ite(&eq, i1, i2);
                let both = self.andb(&[&na, &nb]);
                let x = self.ite(&nb, a[1].clone(), ordered);
                let x = self.ite(&na, a[2].clone(), x);
                let v = self.ite(&both, K(ieee754::canon(w)), x);
                (v, self.fl(&nv, FALSE, FALSE, FALSE, FALSE))
            }
            "fclass" => {
                let l = self.low(w, &a[1]);
                let sgn = self.mkb(format!("(= ((_ extract {} {}) {l}) #b1)", w - 1, w - 1));
                let ex = self.o.name(&format!("(_ BitVec {e})"), format!("((_ extract {} {}) {l})", w - 2, p - 1));
                let fr = self.o.name(&format!("(_ BitVec {})", p - 1), format!("((_ extract {} 0) {l})", p - 2));
                let ex1 = self.mkb(format!("(= {ex} {})", bv((1 << e) - 1, e)));
                let ex0 = self.mkb(format!("(= {ex} {})", bv(0, e)));
                let fr0 = self.mkb(format!("(= {fr} {})", bv(0, p - 1)));
                let mut v = self.ite(&sgn, K(1 << 1), K(1 << 6));
                let x = self.ite(&sgn, K(1 << 2), K(1 << 5));
                v = self.ite(&ex0, x, v);
                let c = self.andb(&[&ex0, &fr0]);
                let x = self.ite(&sgn, K(1 << 3), K(1 << 4));
                v = self.ite(&c, x, v);
                let c = self.andb(&[&ex1, &fr0]);
                let x = self.ite(&sgn, K(1), K(1 << 7));
                v = self.ite(&c, x, v);
                let c = self.isnan_bv(w, &a[1]);
                let s = self.issnan_bv(w, &a[1]);
                let x = self.ite(&s, K(1 << 8), K(1 << 9));
                v = self.ite(&c, x, v);
                (v, K(0))
            }
            "fprop" => {
                let m = ones(w as i128);
                let q = 1u64 << (p - 2);
                let qa = self.bin("|", a[1].clone(), q);
                let qa = self.bin("&", qa, m);
                let qb = self.bin("|", a[2].clone(), q);
                let qb = self.bin("&", qb, m);
                let c = self.isnan_bv(w, &a[2]);
                let x = self.bin("&", a[2].clone(), m);
                let mut v = self.ite(&c, x, K(ieee754::canon(w)));
                let c = self.isnan_bv(w, &a[1]);
                let x = self.bin("&", a[1].clone(), m);
                v = self.ite(&c, x, v);
                let c = self.issnan_bv(w, &a[2]);
                v = self.ite(&c, qb, v);
                let c = self.issnan_bv(w, &a[1]);
                v = self.ite(&c, qa, v);
                let x = self.issnan_bv(w, &a[1]);
                let y = self.issnan_bv(w, &a[2]);
                let nv = self.orb(&[&x, &y]);
                (v, self.fl(&nv, FALSE, FALSE, FALSE, FALSE))
            }
            "fisnan" => {
                let c = self.isnan_bv(w, &a[1]);
                (self.b2v(&c), K(0))
            }
            "fissnan" => {
                let c = self.issnan_bv(w, &a[1]);
                (self.b2v(&c), K(0))
            }
            "frint" => {
                let fa = self.fp(w, &a[1]);
                let rm = self.rm(&a[2]);
                let i = self.o.name(&Self::sort(w, None), format!("(fp.roundToIntegral {rm} {fa})"));
                let nan = self.isnan_bv(w, &a[1]);
                let x = self.pred("fp.isInfinite", &fa);
                let y = self.pred("fp.isZero", &fa);
                let keep = self.orb(&[&x, &y]);
                let q = self.bin("|", a[1].clone(), 1 << (p - 2));
                let b = self.bits(w, &i);
                let k = self.ite(&keep, a[1].clone(), b);
                let v = self.ite(&nan, q, k);
                let n1 = self.notb(&nan);
                let n2 = self.notb(&keep);
                let eq = self.mkb(format!("(fp.eq {i} {fa})"));
                let n3 = self.notb(&eq);
                let nx = self.andb(&[&n1, &n2, &n3]);
                let nv = self.issnan_bv(w, &a[1]);
                (v, self.fl(&nv, FALSE, FALSE, FALSE, &nx))
            }
            "fjcvt" => self.jcvt(a),
            "fbox" => {
                if w == 32 {
                    let x = self.bin("&", a[1].clone(), 0xFFFF_FFFF);
                    (self.bin("|", x, 0xFFFF_FFFF_0000_0000), K(0))
                } else {
                    (a[1].clone(), K(0))
                }
            }
            "funbox" => {
                if w == 64 {
                    (a[1].clone(), K(0))
                } else {
                    let s = self.lshr(a[1].clone(), K(32));
                    let boxed = self.eqb(&s, &K(0xFFFF_FFFF));
                    let x = self.bin("&", a[1].clone(), 0xFFFF_FFFF);
                    (self.ite(&boxed, x, K(0x7FC0_0000)), K(0))
                }
            }
            _ => return Err(MeansError(format!("ieee: unknown operation {f}")).into()),
        })
    }

    fn arith(&mut self, f: &str, a: &[V], w: u64) -> (V, V) {
        let (e, _) = fpf(w).unwrap();
        let (s, sw) = (Self::sort(w, None), Self::sort(w, Some(e + 2)));
        let mut args: Vec<V> = a[1..a.len() - 1].to_vec();
        if f == "fsub" {
            args[1] = self.bin("^", args[1].clone(), 1 << (w - 1));
        }
        let rmv = &a[a.len() - 1];
        let fs: Vec<String> = args.iter().map(|x| self.fp(w, x)).collect();
        let wd: Vec<String> = fs.iter().map(|x| self.widen(w, x)).collect();
        let op = match f {
            "fadd" | "fsub" => "fp.add",
            "fmul" => "fp.mul",
            "fdiv" => "fp.div",
            "fsqrt" => "fp.sqrt",
            _ => "fp.fma",
        };
        let at = |x: &mut Self, r: &str, xs: &[String], sort: &str| x.o.name(sort, format!("({op} {r} {})", xs.join(" ")));
        let rm = self.rm(rmv);
        let r = at(self, &rm, &fs, &s);
        let r_rtn = at(self, "RTN", &fs, &s);
        let r_rtp = at(self, "RTP", &fs, &s);
        let rm = self.rm(rmv);
        let rw = at(self, &rm, &wd, &sw);
        let ns: Vec<String> = args.iter().map(|x| self.isnan_bv(w, x)).collect();
        let nan_in = self.orb(&ns.iter().map(|s| s.as_str()).collect::<Vec<_>>());
        let ss: Vec<String> = args.iter().map(|x| self.issnan_bv(w, x)).collect();
        let snan = self.orb(&ss.iter().map(|s| s.as_str()).collect::<Vec<_>>());
        let rnan = self.pred("fp.isNaN", &r);
        let ni = self.notb(&nan_in);
        let x = self.andb(&[&rnan, &ni]);
        let mut nv = self.orb(&[&snan, &x]);
        if f == "fma" {
            let a1 = self.pred("fp.isInfinite", &fs[0]);
            let b1 = self.pred("fp.isZero", &fs[1]);
            let c1 = self.andb(&[&a1, &b1]);
            let a2 = self.pred("fp.isInfinite", &fs[1]);
            let b2 = self.pred("fp.isZero", &fs[0]);
            let c2 = self.andb(&[&a2, &b2]);
            let zi = self.orb(&[&c1, &c2]);
            nv = self.orb(&[&nv, &zi]);
        }
        let mut dz = FALSE.to_string();
        if f == "fdiv" {
            let z = self.pred("fp.isZero", &fs[1]);
            let x = self.pred("fp.isNaN", &fs[0]);
            let y = self.pred("fp.isInfinite", &fs[0]);
            let q = self.pred("fp.isZero", &fs[0]);
            let o = self.orb(&[&x, &y, &q]);
            let n = self.notb(&o);
            dz = self.andb(&[&z, &n]);
        }
        let (of, uf, nx) = self.rounding_flags(w, &r_rtn, &r_rtp, &rw, e + 2);
        let b = self.bits(w, &r);
        let mut v = self.ite(&rnan, K(ieee754::canon(w)), b);
        if f == "fsqrt" {
            let x = self.pred("fp.isInfinite", &fs[0]);
            let y = self.pred("fp.isPositive", &fs[0]);
            let ip = self.andb(&[&x, &y]);
            let z = self.pred("fp.isZero", &fs[0]);
            let keep = self.orb(&[&ip, &z]);
            v = self.ite(&keep, args[0].clone(), v);
        }
        let flags = self.fl(&nv, &dz, &of, &uf, &nx);
        (v, flags)
    }

    fn f2i(&mut self, a: &[V], w: u64) -> F<(V, V)> {
        let n = self.konst(&a[2], "the width of f2i")?;
        let sgn = self.konst(&a[3], "the signedness of f2i")?;
        if !(1..=64).contains(&n) {
            return Err(FpErr::Fault);
        }
        let mask = ones(n as i128);
        let lo = if sgn != 0 { (1u64 << (n - 1)).wrapping_neg() } else { 0 };
        let hi = if sgn != 0 { (1u64 << (n - 1)) - 1 } else { mask };
        let fa = self.fp(w, &a[1]);
        let rm = self.rm(&a[4]);
        let i = self.o.name(&Self::sort(w, None), format!("(fp.roundToIntegral {rm} {fa})"));
        let (e, p) = fpf(w).unwrap();
        let lit = |v: i128| {
            let r = if v < 0 { format!("(- {}.0)", -v) } else { format!("{v}.0") };
            format!("((_ to_fp {e} {p}) RNE {r})")
        };
        let (inr, conv) = if sgn != 0 {
            let x = self.mkb(format!("(fp.lt {i} {})", lit(1i128 << (n - 1))));
            let y = self.mkb(format!("(fp.geq {i} {})", lit(-(1i128 << (n - 1)))));
            let inr = self.andb(&[&x, &y]);
            (inr, self.o.name(&format!("(_ BitVec {n})"), format!("((_ fp.to_sbv {n}) RTZ {i})")))
        } else {
            let x = self.mkb(format!("(fp.lt {i} {})", lit(1i128 << n)));
            let y = self.mkb(format!("(fp.geq {i} {})", lit(0)));
            let inr = self.andb(&[&x, &y]);
            (inr, self.o.name(&format!("(_ BitVec {n})"), format!("((_ fp.to_ubv {n}) RTZ {i})")))
        };
        let val = if n == 64 { V::T(conv) } else { self.mk(format!("((_ zero_extend {}) {conv})", 64 - n)) };
        let nan = self.pred("fp.isNaN", &fa);
        let neg = self.pred("fp.isNegative", &fa);
        let nn = self.notb(&nan);
        let inf = self.pred("fp.isInfinite", &fa);
        let ni = self.notb(&inf);
        let fin = self.andb(&[&nn, &ni]);
        let ok = self.andb(&[&fin, &inr]);
        let nn = self.notb(&nan);
        let c = self.andb(&[&neg, &nn]);
        let sat = self.ite(&c, K(lo & mask), K(hi & mask));
        let v = self.ite(&ok, val, sat);
        let eq = self.mkb(format!("(fp.eq {i} {fa})"));
        let ne = self.notb(&eq);
        let nx = self.andb(&[&ok, &ne]);
        let nv = self.notb(&ok);
        let flags = self.fl(&nv, FALSE, FALSE, FALSE, &nx);
        Ok((v, flags))
    }

    fn i2f(&mut self, a: &[V], w: u64) -> F<(V, V)> {
        let n = self.konst(&a[2], "the width of i2f")?;
        let sgn = self.konst(&a[3], "the signedness of i2f")?;
        if (sgn != 0 && n == 0) || n > 64 {
            return Err(FpErr::Fault);
        }
        if n == 0 {
            return Ok((K(0), K(0)));
        }
        let (e, p) = fpf(w).unwrap();
        let x = if n == 64 {
            self.t(&a[1])
        } else {
            let t = self.t(&a[1]);
            self.o.name(&format!("(_ BitVec {n})"), format!("((_ extract {} 0) {t})", n - 1))
        };
        let conv = if sgn != 0 { "to_fp" } else { "to_fp_unsigned" };
        let s = Self::sort(w, None);
        let at = |me: &mut Self, r: &str| me.o.name(&s, format!("((_ {conv} {e} {p}) {r} {x})"));
        let rm = self.rm(&a[4]);
        let r = at(self, &rm);
        let r1 = at(self, "RTN");
        let r2 = at(self, "RTP");
        let eq = self.mkb(format!("(fp.eq {r1} {r2})"));
        let nx = self.notb(&eq);
        let v = self.bits(w, &r);
        let flags = self.fl(FALSE, FALSE, FALSE, FALSE, &nx);
        Ok((v, flags))
    }

    fn f2f(&mut self, a: &[V]) -> F<(V, V)> {
        let to = self.konst(&a[0], "the format of f2f")?;
        let frm = self.konst(&a[1], "the format of f2f")?;
        let Some((fe, _)) = fpf(frm) else { return Err(FpErr::Fault) };
        let fa = self.fp(frm, &a[2]);
        let nan = self.pred("fp.isNaN", &fa);
        let snan = self.issnan_bv(frm, &a[2]);
        let Some((e, p)) = fpf(to) else { return Err(FpErr::Fault) };
        let ew = e.max(fe) + 2;
        let at = |me: &mut Self, r: &str, wide: bool| {
            let x = if wide { ew } else { e };
            me.o.name(&Self::sort(to, Some(x)), format!("((_ to_fp {x} {p}) {r} {fa})"))
        };
        let rm = self.rm(&a[3]);
        let r = at(self, &rm, false);
        let r1 = at(self, "RTN", false);
        let r2 = at(self, "RTP", false);
        let rm = self.rm(&a[3]);
        let rw = at(self, &rm, true);
        let (of, uf, nx) = self.rounding_flags(to, &r1, &r2, &rw, ew);
        let b = self.bits(to, &r);
        let v = self.ite(&nan, K(ieee754::canon(to)), b);
        let flags = self.fl(&snan, FALSE, &of, &uf, &nx);
        Ok((v, flags))
    }

    fn jcvt(&mut self, a: &[V]) -> (V, V) {
        let x = self.t(&a[1]);
        let ex = self.mk(format!("((_ zero_extend 53) ((_ extract 62 52) {x}))"));
        let fr = self.mk(format!("((_ zero_extend 12) ((_ extract 51 0) {x}))"));
        let neg = self.mkb(format!("(= ((_ extract 63 63) {x}) #b1)"));
        let special = self.eqb(&ex, &K(0x7FF));
        let sub = self.eqb(&ex, &K(0));
        let h = self.bin("|", fr.clone(), 1 << 52);
        let mn = self.ite(&sub, fr, h);
        let i = self.ite(&sub, K(1), ex);
        let e = self.bin("-", i, 1075);
        let te = self.t(&e);
        let pos = self.mkb(format!("(bvsge {te} {})", bv(0, 64)));
        let t = self.unop("-", e.clone());
        let m = self.lshr(mn.clone(), t.clone());
        let back = self.binop("<<", m.clone(), t);
        let exact = self.eqb(&back, &mn);
        let up = self.binop("<<", mn.clone(), e);
        let m = self.ite(&pos, up, m);
        let tm = self.t(&m);
        let c = self.mkb(format!("(bvule {tm} {})", bv(1 << 31, 64)));
        let x1 = self.b2v(&c);
        let c = self.mkb(format!("(bvult {tm} {})", bv(1 << 31, 64)));
        let x2 = self.b2v(&c);
        let small = self.ite(&neg, x1, x2);
        let np = self.notb(&pos);
        let sm = self.nz(&small);
        let m0 = self.eqb(&m, &K(0));
        let z = self.eqb(&mn, &K(0));
        let nz = self.notb(&z);
        let c1 = self.andb(&[&m0, &neg, &nz]);
        let n1 = self.notb(&c1);
        let z = self.eqb(&mn, &K(0));
        let c2 = self.andb(&[&neg, &z]);
        let n2 = self.notb(&c2);
        let ok = self.andb(&[&np, &exact, &sm, &n1, &n2]);
        let nm = self.unop("-", m.clone());
        let sv = self.ite(&neg, nm, m);
        let low = self.bin("&", sv, 0xFFFF_FFFF);
        let bit = self.ite(&ok, K(1 << 32), K(0));
        let o = self.binop("|", low, bit);
        let v = self.ite(&special, K(0), o);
        let f = self.ite(&ok, K(0), K(1));
        let fl = self.ite(&special, K(16), f);
        (v, fl)
    }
}

/// The SMT-LIB2 script of a bound meaning at address `here`, `size` bytes long.
pub(crate) fn export(lib: &Lib, ir: &[St], here: u64, size: u64, stmt: &str, wh: &str) -> R<String> {
    let mut x = Exporter {
        lib,
        here,
        size,
        o: Out::default(),
        inputs: HashMap::new(),
        traps: Vec::new(),
        wrote_r: HashSet::new(),
        wrote_s: HashSet::new(),
        stored: false,
    };
    let body = x.run(ir)?;
    let mut head = vec![format!("; fiat meaning: {stmt}"), format!("; where {wh}"), format!("; pc {here:#x} size {size}")];
    for (k, why) in x.traps.iter().enumerate() {
        head.push(format!("; trap {} {why}", k + 1));
    }
    head.push(format!("(set-logic {})", if x.o.fp { "QF_ABVFP" } else { "QF_ABV" }));
    head.extend(body);
    Ok(head.join("\n"))
}
