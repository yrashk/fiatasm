//! Encoder generator (docs/ENCODERS.md): a rule database in, one self-contained Rust source file out.
//!
//! Layer: port L4 generator, mirroring `ports/python/fiat/encoder.py` (the reference). It reads
//! only the database text (docs/RULEDB.md, `fiat-ruledb 2`): no engine, no library. The file it
//! writes is a library crate root that needs nothing but `std`, and encodes each learned rule as
//! the engine does, for the operands its linear forms cover.
//!
//! Generated crate:
//!   `CLASSES`          every register class, `(class, [(register, value)])`, in database order
//!   `enum Class`       one per register class (`#[repr(i64)]`, variants are the registers), with
//!                      `from_name`, `from_value`, `from_arg`, `name` and `value`
//!   `fn rule(...)`     one per rule with a linear form that is not plain pc: operands in pattern
//!                      order, registers as the class's enum, numbers as `i64`, after the statement's
//!                      address `at: i64` when a form has a relative operand; `Some(bytes)`, or `None`
//!                      when no form covers the operands (the caller assembles with the engine)
//!   `BY_ID`            `(rule id, entry)` sorted by id; an entry takes the statement's address
//!                      (dropped where unused) and the operands as strings (a register by name or
//!                      value, a number in decimal)
//!   `why(id, at, args)` why the rule's encoder refuses the operands (as `BY_ID` takes them), or
//!                      `None` when it gives bytes (docs/ENCODERS.md, "Reasons")
//! Inside, each rule is `_fiat_r_<fn>` returning `Result<Vec<u8>, &'static str>`; a form with
//! carried conditions calls `_fiat_c_<fn>_<k>`, `Err` with the first failing one's reason.
//!
//! Names follow the spec: head and one word per operand (class or `n`), characters outside
//! `[A-Za-z0-9_]` as `_`, a part with a leading digit prefixed with `_` (as the reference does),
//! a Rust keyword suffixed with `_`, repeats `_2`, `_3`, ... in rule order. Class enums are the
//! class name in CamelCase. Generated code's own names begin with `_fiat_`.
//!
//! Encoding: forms in database order; a form takes the operands when every register is in its
//! `regs` and every number differs from its base only in learned bits (as 64-bit values) or is
//! negative, at least its `neg` and the base's in its gaps; a relative operand is its offset
//! `v - at - K` throughout. Bytes are the base bytes XOR the columns of the operand bits
//! that differ from the base (XOR `sign` in the negative range), kept as little-endian `u64`
//! words (forms run to ~32 bytes). Runs of single-bit columns (operand and output bits both
//! counting up by one, as `runs()` in the reference finds them) are one shift and mask, split
//! over two words when they straddle one; other columns are one test and XOR per bit.
//!
//! Carried conditions (as `carried()` in the reference): earlier arms' guards negated, the arm's
//! guard, its asserts up to the first `let` or `if`, when they read only operands, numbers, SPEC 4
//! operators, parens and `fits`. Evaluation is SPEC 4's: `wrapping_*`, signed compares as 0/1,
//! arithmetic `>>`, and helpers that err (`shift out of range`, `division by zero`) through `?`.
//! A literal that does not fit `i64` is not carried (the reference has none in any library).
//!
//! Invariants: the output depends only on the database text (no path, time or hash order);
//! generating twice gives the same bytes. The output compiles with `-D warnings -W missing_docs`.

use crate::error::{Error, Result};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::fmt::Write;

/// One operand of a form.
struct Op {
    name: String,
    /// `None` for a number.
    cls: Option<String>,
    base: String,
    cols: BTreeMap<u32, Vec<u8>>,
    regs: Vec<String>,
    /// `neg` and `sign`, for a number with a negative range.
    neg: Option<(i64, Vec<u8>)>,
    /// The bias K of a relative operand.
    rel: Option<i64>,
}

/// One learned form of a rule.
struct Form {
    id: String,
    k: String,
    /// The arm of the rule the form encodes (the first `RULE-ID ARM` of its `path`).
    arm: usize,
    bytes: Vec<u8>,
    pc: bool,
    ops: Vec<Op>,
    linear: bool,
}

/// A rule of the model: identity, head, pattern tokens, place.
struct Rule {
    id: String,
    head: String,
    pat: Vec<String>,
    place: String,
}

/// An arm of a model rule: its guard's tokens, and its top-level body statements as tokens (a
/// four-space line other than `stmt`, such as `if`, as `["if"]`: a stop marker).
type Arm = (Vec<String>, Vec<Vec<String>>);

/// A parsed rule database.
struct Db {
    rules: Vec<Rule>,
    classes: Vec<(String, Vec<(String, i64)>)>,
    forms: Vec<Form>,
    /// Rule id to the arms of its top-level model rule.
    arms: HashMap<String, Vec<Arm>>,
}

fn bad(msg: &str) -> Error {
    Error::Fatal(format!("rule database: {}", msg).into_bytes())
}

/// A database number (`0xHEX` or `-0xHEX`) as a signed 64-bit value.
fn parse_num(s: &str) -> Result<i64> {
    let (neg, h) = match s.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, s),
    };
    let h = h.strip_prefix("0x").or_else(|| h.strip_prefix("0X")).unwrap_or(h);
    let v = u64::from_str_radix(h, 16).map_err(|_| bad(&format!("bad number {}", s)))?;
    Ok(if neg { v.wrapping_neg() as i64 } else { v as i64 })
}

/// Hex bytes, `-` for none.
fn hx(s: &str) -> Result<Vec<u8>> {
    if s == "-" {
        return Ok(Vec::new());
    }
    if !s.len().is_multiple_of(2) {
        return Err(bad(&format!("bad bytes {}", s)));
    }
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).map_err(|_| bad(&format!("bad bytes {}", s))))
        .collect()
}

/// The form's last operand, for the operand lines (`regs`, `col`, `neg`) that follow it.
fn last_op<'a>(f: &'a mut Form, k: &str) -> Result<&'a mut Op> {
    f.ops.last_mut().ok_or_else(|| bad(&format!("{} outside an op", k)))
}

impl Db {
    fn parse(text: &str) -> Result<Db> {
        let lines: Vec<&str> = text.split('\n').collect();
        if lines[0] != "fiat-ruledb 2" {
            return Err(bad("not a fiat-ruledb 2 file"));
        }
        let at = |i: usize| lines.get(i).copied().ok_or_else(|| bad("truncated"));
        let mut db = Db { rules: Vec::new(), classes: Vec::new(), forms: Vec::new(), arms: HashMap::new() };
        // the rule whose arms the lines below add to
        let mut arms: Option<String> = None;
        let mut i = 1;
        while at(i)? != "forms" {
            let l = at(i)?;
            let s = l.trim();
            if let Some(c) = l.strip_prefix("class ") {
                db.classes.push((c.to_string(), Vec::new()));
            } else if l.starts_with("  reg ") && !db.classes.is_empty() {
                let w: Vec<&str> = s.split(' ').collect();
                if w.len() != 3 {
                    return Err(bad(&format!("bad line {}", l)));
                }
                let v = parse_num(w[1])?;
                db.classes.last_mut().unwrap().1.push((w[2].to_string(), v));
            } else if s.starts_with("rule ") && lines.get(i + 1).is_some_and(|n| n.trim().starts_with("pat ")) {
                let w: Vec<&str> = s.split(' ').collect();
                let pat: Vec<String> = lines[i + 1].trim()[4..].split(' ').map(str::to_string).collect();
                db.rules.push(Rule {
                    id: w[1].to_string(),
                    head: pat[0].clone(),
                    pat,
                    place: w.get(2).copied().unwrap_or("").to_string(),
                });
                arms = if l.starts_with(' ') {
                    None
                } else {
                    db.arms.entry(w[1].to_string()).or_default();
                    Some(w[1].to_string())
                };
            } else if let (Some(r), Some(g)) = (&arms, l.strip_prefix("  arm")) {
                if g.is_empty() || g.starts_with(' ') {
                    db.arms.get_mut(r).unwrap().push((toks(g), Vec::new()));
                }
            } else if let (Some(r), true) = (&arms, l.len() > 4 && l.starts_with("    ") && !l[4..].starts_with(' ')) {
                if let Some(a) = db.arms.get_mut(r).unwrap().last_mut() {
                    a.1.push(match l.strip_prefix("    stmt ") {
                        Some(t) => toks(t),
                        None => vec!["if".to_string()],
                    });
                }
            } else if !l.starts_with(' ') {
                arms = None;
            }
            i += 1;
        }
        i += 1;
        let mut safe = false;
        while at(i)? != "end" {
            let l = at(i)?;
            let w: Vec<&str> = l.split_whitespace().collect();
            i += 1;
            let Some(&k) = w.first() else { continue };
            let arg = |j: usize| w.get(j).copied().ok_or_else(|| bad(&format!("bad line {}", l)));
            if k == "form" {
                db.forms.push(Form {
                    id: arg(1)?.to_string(),
                    k: arg(2)?.to_string(),
                    bytes: Vec::new(),
                    pc: false,
                    ops: Vec::new(),
                    linear: false,
                    arm: 0,
                });
                continue;
            }
            let f = match db.forms.last_mut() {
                Some(f) => f,
                None if matches!(k, "bytes" | "pc" | "op" | "regs" | "col" | "neg" | "linear") => {
                    return Err(bad(&format!("{} outside a form", k)))
                }
                None => continue,
            };
            match k {
                "bytes" => f.bytes = hx(arg(1)?)?,
                "pc" => f.pc = true,
                "path" => {
                    f.arm = arg(2)?.parse().map_err(|_| bad(&format!("bad line {}", l)))?;
                    safe = w.iter().skip(4).step_by(3).all(|id| {
                        let Some([arm]) = db.arms.get(*id).map(Vec::as_slice) else { return false };
                        arm.0.is_empty() && !arm.1.iter().any(|st| matches!(st.first().map(String::as_str), Some("assert" | "if")))
                    });
                }
                "op" => {
                    let cls = arg(2)?;
                    let rel = if cls == "num" && arg(3)? == "rel" {
                        Some(arg(4)?.parse().map_err(|_| bad(&format!("bad line {}", l)))?)
                    } else {
                        None
                    };
                    f.ops.push(Op {
                        name: arg(1)?.to_string(),
                        cls: if cls == "num" { None } else { Some(cls.to_string()) },
                        base: arg(if rel.is_some() { 6 } else { 4 })?.to_string(),
                        cols: BTreeMap::new(),
                        regs: Vec::new(),
                        neg: None,
                        rel,
                    })
                }
                "regs" => last_op(f, k)?.regs = w[1..].iter().map(|s| s.to_string()).collect(),
                "col" => {
                    let b: u32 = arg(1)?.parse().map_err(|_| bad(&format!("bad line {}", l)))?;
                    if b >= 64 {
                        return Err(bad(&format!("bad line {}", l)));
                    }
                    let c = hx(arg(2)?)?;
                    last_op(f, k)?.cols.insert(b, c);
                }
                "neg" => {
                    let (n, s) = (parse_num(arg(1)?)?, hx(arg(3)?)?);
                    last_op(f, k)?.neg = Some((n, s));
                }
                "linear" => f.linear = safe && arg(1)? == "1",
                _ => {}
            }
        }
        Ok(db)
    }
}

/// Whitespace as Python's `\s` reads a latin-1 line.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

/// A model line's tokens, strings kept whole: `"(?:\\.|[^"\\])*"|\S+`.
fn toks(l: &str) -> Vec<String> {
    let c: Vec<char> = l.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < c.len() {
        if space(c[i]) {
            i += 1;
            continue;
        }
        let mut j = i + 1;
        let mut closed = false;
        if c[i] == '"' {
            while j < c.len() {
                match c[j] {
                    '\\' if j + 1 < c.len() && c[j + 1] != '\n' => j += 2,
                    '\\' => break,
                    '"' => {
                        closed = true;
                        j += 1;
                        break;
                    }
                    _ => j += 1,
                }
            }
        }
        if !closed {
            j = i + 1;
            while j < c.len() && !space(c[j]) {
                j += 1;
            }
        }
        out.push(c[i..j].iter().collect());
        i = j;
    }
    out
}

/// Text from latin-1 chars (one per byte of the database): the bytes as UTF-8 where they are, else
/// the chars as they are.
fn text(chars: &str) -> String {
    let b: Vec<u8> = chars.chars().map(|c| c as u32 as u8).collect();
    String::from_utf8(b).unwrap_or_else(|_| chars.to_string())
}

/// A model string token's text: `\xHH` a byte, `\c` the char c.
fn unquote(t: &str) -> String {
    let c: Vec<char> = t.chars().collect();
    let c = if c.len() < 2 { &[][..] } else { &c[1..c.len() - 1] };
    let mut o = String::new();
    let mut i = 0;
    while i < c.len() {
        if c[i] == '\\' && i + 1 < c.len() {
            let h: String = c[i + 2..(i + 4).min(c.len())].iter().collect();
            if c[i + 1] == 'x' && h.len() == 2 && h.chars().all(|d| d.is_ascii_hexdigit()) {
                o.push(u8::from_str_radix(&h, 16).unwrap() as char);
                i += 4;
            } else {
                o.push(c[i + 1]);
                i += 2;
            }
        } else {
            o.push(c[i]);
            i += 1;
        }
    }
    text(&o)
}

// Carried conditions (docs/ENCODERS.md): guards and asserts of the model, compiled to Rust with
// Fiat's 64-bit semantics (SPEC 4). Wrapping `+ - *` and unary `-` are `wrapping_*` methods;
// shifts, `/` and `%` are helpers that return `Err` with the engine's error, through `?`.

/// Binding levels of SPEC 4's binary operators (higher binds tighter); all left-associative.
fn level(t: &str) -> Option<u8> {
    Some(match t {
        "==" | "!=" | "<" | "<=" | ">" | ">=" => 1,
        "|" => 2,
        "^" => 3,
        "&" => 4,
        "<<" | ">>" => 5,
        "+" | "-" => 6,
        "*" | "/" | "%" => 7,
        _ => return None,
    })
}

/// A compiled expression.
enum Ex {
    /// An `i64`. `prec`: 2 safe anywhere (a name, call, method chain or non-negative literal), 1 a
    /// prefix expression (safe as a binary operand), 0 a binary expression. `lit`: an unsuffixed
    /// literal, whose type comes from its context.
    Int { s: String, prec: u8, lit: bool },
    /// The comparison `a op b`, 0 or 1 as an `i64`; operands are already safe as binary operands.
    Cmp { a: String, op: &'static str, b: String },
    /// A `bool` call, negated when `neg`.
    Bool { s: String, neg: bool },
}

/// The comparison that holds exactly when `op` does not.
fn invert(op: &str) -> &'static str {
    match op {
        "==" => "!=",
        "!=" => "==",
        "<" => ">=",
        ">=" => "<",
        ">" => "<=",
        _ => ">",
    }
}

impl Ex {
    /// As an `i64` expression.
    fn int(self) -> Ex {
        match self {
            Ex::Int { .. } => self,
            Ex::Cmp { a, op, b } => Ex::Int { s: format!("i64::from({} {} {})", a, op, b), prec: 2, lit: false },
            Ex::Bool { s, neg } => Ex::Int { s: format!("i64::from({}{})", if neg { "!" } else { "" }, s), prec: 2, lit: false },
        }
    }
    fn is_lit(&self) -> bool {
        matches!(self, Ex::Int { lit: true, .. })
    }
    /// As a binary operand; `typed` suffixes a literal with `i64`.
    fn operand(self, typed: bool) -> String {
        match self.int() {
            Ex::Int { s, lit: true, .. } if typed && s.starts_with('-') => format!("({}i64)", s),
            Ex::Int { s, lit: true, .. } if typed => format!("{}i64", s),
            Ex::Int { s, prec: 0, .. } => format!("({})", s),
            Ex::Int { s, .. } => s,
            _ => unreachable!(),
        }
    }
    /// As a method receiver.
    fn recv(self) -> String {
        match self.int() {
            Ex::Int { s, lit: true, .. } if s.starts_with('-') => format!("({}i64)", s),
            Ex::Int { s, lit: true, .. } => format!("{}i64", s),
            Ex::Int { s, prec: 2, .. } => s,
            Ex::Int { s, .. } => format!("({})", s),
            _ => unreachable!(),
        }
    }
    /// As an argument of an `i64` parameter.
    fn arg(self) -> String {
        match self.int() {
            Ex::Int { s, .. } => s,
            _ => unreachable!(),
        }
    }
    /// A `bool` expression that holds when the value is nonzero (`nonzero`) or zero.
    fn test(self, nonzero: bool) -> String {
        match self {
            Ex::Cmp { a, op, b } => format!("{} {} {}", a, if nonzero { op } else { invert(op) }, b),
            Ex::Bool { s, neg } => format!("{}{}", if neg == nonzero { "!" } else { "" }, s),
            e => {
                let lit = e.is_lit();
                format!("{} {} 0", e.operand(lit), if nonzero { "!=" } else { "==" })
            }
        }
    }
}

/// Precedence climbing over model tokens, as fiat0 parses (binary left-associative, unary on an
/// atom). `var` maps an operand's name to its Rust name and index; `used` marks the ones read,
/// `helpers` the helpers called.
struct Expr<'a> {
    t: &'a [String],
    p: usize,
    var: &'a HashMap<String, (String, usize)>,
    used: Vec<usize>,
    helpers: &'a mut HashSet<&'static str>,
}

impl Expr<'_> {
    fn take(&mut self, want: Option<&str>) -> Option<String> {
        let t = self.t.get(self.p)?;
        if want.is_some_and(|w| w != t) {
            return None;
        }
        self.p += 1;
        Some(t.clone())
    }

    fn call(&mut self, h: &'static str, a: Ex, b: Ex) -> Ex {
        self.helpers.insert(h);
        Ex::Int { s: format!("{}({}, {})?", h, a.arg(), b.arg()), prec: 2, lit: false }
    }

    fn atom(&mut self) -> Option<Ex> {
        let t = self.take(None)?;
        let num = t.strip_prefix('-').unwrap_or(&t);
        if !num.is_empty() && num.bytes().all(|c| c.is_ascii_digit()) {
            let v: i64 = t.parse().ok()?;
            return Some(Ex::Int { s: lit(v), prec: if v < 0 { 1 } else { 2 }, lit: v != i64::MIN });
        }
        if let Some((n, j)) = self.var.get(&t) {
            self.used.push(*j);
            return Some(Ex::Int { s: n.clone(), prec: 2, lit: false });
        }
        Some(match &t[..] {
            "(" => {
                let e = self.expr(1)?;
                self.take(Some(")"))?;
                e
            }
            "-" => match self.atom()? {
                Ex::Int { s, lit: true, .. } => {
                    let v = s.parse::<i64>().unwrap().wrapping_neg();
                    Ex::Int { s: lit(v), prec: if v < 0 { 1 } else { 2 }, lit: v != i64::MIN }
                }
                e => Ex::Int { s: format!("{}.wrapping_neg()", e.recv()), prec: 2, lit: false },
            },
            "~" => match self.atom()?.int() {
                Ex::Int { s, lit: true, .. } => {
                    let v = !s.parse::<i64>().unwrap();
                    Ex::Int { s: lit(v), prec: if v < 0 { 1 } else { 2 }, lit: v != i64::MIN }
                }
                Ex::Int { s, prec, .. } => {
                    Ex::Int { s: if prec == 0 { format!("!({})", s) } else { format!("!{}", s) }, prec: 1, lit: false }
                }
                _ => unreachable!(),
            },
            "!" => match self.atom()? {
                Ex::Cmp { a, op, b } => Ex::Cmp { a, op: invert(op), b },
                Ex::Bool { s, neg } => Ex::Bool { s, neg: !neg },
                e => {
                    let lit = e.is_lit();
                    Ex::Cmp { a: e.operand(lit), op: "==", b: "0".to_string() }
                }
            },
            "fits" => {
                self.take(Some("("))?;
                let n = self.expr(1)?;
                self.take(Some(","))?;
                let v = self.expr(1)?;
                self.take(Some(")"))?;
                self.helpers.insert("_fiat_fits");
                Ex::Bool { s: format!("_fiat_fits({}, {})", n.arg(), v.arg()), neg: false }
            }
            _ => return None,
        })
    }

    fn expr(&mut self, lv: u8) -> Option<Ex> {
        let mut a = self.atom()?;
        while let Some(l) = self.t.get(self.p).and_then(|t| level(t)).filter(|&l| l >= lv) {
            let t = self.take(None)?;
            let b = self.expr(l + 1)?;
            let typed = a.is_lit() && b.is_lit();
            a = match &t[..] {
                "+" => Ex::Int { s: format!("{}.wrapping_add({})", a.recv(), b.arg()), prec: 2, lit: false },
                "-" => Ex::Int { s: format!("{}.wrapping_sub({})", a.recv(), b.arg()), prec: 2, lit: false },
                "*" => Ex::Int { s: format!("{}.wrapping_mul({})", a.recv(), b.arg()), prec: 2, lit: false },
                "/" => self.call("_fiat_div", a, b),
                "%" => self.call("_fiat_rem", a, b),
                "<<" => self.call("_fiat_shl", a, b),
                ">>" => self.call("_fiat_sar", a, b),
                "&" | "|" | "^" => {
                    Ex::Int { s: format!("{} {} {}", a.operand(typed), t, b.operand(false)), prec: 0, lit: false }
                }
                _ => {
                    let op = ["==", "!=", "<", "<=", ">", ">="].into_iter().find(|o| *o == t).unwrap();
                    Ex::Cmp { a: a.operand(typed), op, b: b.operand(false) }
                }
            };
        }
        Some(a)
    }
}

/// A model expression compiled to Rust, with the operands it reads; `None` when it is not carried.
fn compile(
    toks: &[String],
    var: &HashMap<String, (String, usize)>,
    helpers: &mut HashSet<&'static str>,
) -> Option<(Ex, Vec<usize>)> {
    let mut h = HashSet::new();
    let mut x = Expr { t: toks, p: 0, var, used: Vec::new(), helpers: &mut h };
    let e = x.expr(1)?;
    if x.p != toks.len() {
        return None;
    }
    let used = x.used;
    helpers.extend(h);
    Some((e, used))
}

/// One carried condition: a `bool` Rust expression that holds when the form must refuse, the
/// reason, and the operands it reads.
struct Carry {
    fails: String,
    why: String,
    used: Vec<usize>,
}

/// The conditions carried into form `f`, in checking order (docs/ENCODERS.md).
fn carried(
    db: &Db,
    f: &Form,
    var: &HashMap<String, (String, usize)>,
    helpers: &mut HashSet<&'static str>,
) -> Vec<Carry> {
    let no = Vec::new();
    let arms = db.arms.get(&f.id).unwrap_or(&no);
    let mut out = Vec::new();
    for (g, _) in arms.iter().take(f.arm) {
        if g.is_empty() {
            continue;
        }
        if let Some((e, used)) = compile(g, var, helpers) {
            out.push(Carry { fails: e.test(true), why: text(&format!("condition fails: ! ( {} )", g.join(" "))), used });
        }
    }
    if let Some((g, body)) = arms.get(f.arm) {
        if !g.is_empty() {
            if let Some((e, used)) = compile(g, var, helpers) {
                out.push(Carry { fails: e.test(false), why: text(&format!("condition fails: {}", g.join(" "))), used });
            }
        }
        for st in body {
            match st.first().map(|s| &s[..]) {
                Some("if" | "let") => break,
                Some("assert") => {}
                _ => continue,
            }
            let mut x = &st[1..];
            let mut why = None;
            if x.len() > 2 && x[x.len() - 2] == "," && x[x.len() - 1].starts_with('"') {
                why = Some(unquote(&x[x.len() - 1]));
                x = &x[..x.len() - 2];
            }
            if let Some((e, used)) = compile(x, var, helpers) {
                let why = why.unwrap_or_else(|| text(&format!("condition fails: {}", x.join(" "))));
                out.push(Carry { fails: e.test(false), why, used });
            }
        }
    }
    out
}

/// Rust's keywords, strict and reserved (2015 to 2024), and `_`.
const KEYWORDS: &[&str] = &[
    "_", "abstract", "as", "async", "await", "become", "box", "break", "const", "continue", "crate", "do", "dyn",
    "else", "enum", "extern", "false", "final", "fn", "for", "gen", "if", "impl", "in", "let", "loop", "macro",
    "match", "mod", "move", "mut", "override", "priv", "pub", "ref", "return", "self", "Self", "static", "struct",
    "super", "trait", "true", "try", "type", "typeof", "unsafe", "unsized", "use", "virtual", "where", "while",
    "yield",
];

/// Characters outside `[A-Za-z0-9_]` as `_`, a leading digit (or nothing) prefixed with `_`.
fn clean(s: &str) -> String {
    let s: String = s.chars().map(|c| if c.is_ascii_alphanumeric() || c == '_' { c } else { '_' }).collect();
    if s.is_empty() || s.as_bytes()[0].is_ascii_digit() {
        format!("_{}", s)
    } else {
        s
    }
}

/// A Rust identifier for `s`: `clean`, then a keyword suffixed with `_`.
fn ident(s: &str) -> String {
    keyword(clean(s))
}

fn keyword(s: String) -> String {
    if KEYWORDS.contains(&&s[..]) {
        s + "_"
    } else {
        s
    }
}

/// `name`, or `name_2`, `name_3`, ... : the first not in `used`, then marked used.
fn fresh(name: String, used: &mut HashSet<String>) -> String {
    let mut n = name.clone();
    let mut k = 1;
    while used.contains(&n) {
        k += 1;
        n = format!("{}_{}", name, k);
    }
    used.insert(n.clone());
    n
}

/// Function name per rule id, for the rules with a usable form (linear, not pc), in rule order.
fn names(db: &Db) -> Vec<(String, String)> {
    let usable: HashSet<&str> = db.forms.iter().filter(|f| f.linear && !f.pc).map(|f| &f.id[..]).collect();
    let mut last: HashMap<&str, &Form> = HashMap::new();
    for f in &db.forms {
        last.insert(&f.id, f);
    }
    let mut seen: HashMap<String, usize> = HashMap::new();
    // the generated crate's own public names
    let mut used: HashSet<String> = ["CLASSES", "BY_ID", "why"].iter().map(|s| s.to_string()).collect();
    let mut out: Vec<(String, String)> = Vec::new();
    let mut done: HashSet<&str> = HashSet::new();
    for r in &db.rules {
        if !usable.contains(&r.id[..]) || !done.insert(&r.id) {
            continue;
        }
        let mut n = clean(&r.head);
        for o in &last[&r.id[..]].ops {
            n.push('_');
            n.push_str(&o.cls.as_deref().map_or_else(|| "n".to_string(), clean));
        }
        let n = keyword(n);
        let c = seen.entry(n.clone()).or_insert(0);
        *c += 1;
        let want = if *c == 1 { n } else { format!("{}_{}", n, c) };
        out.push((r.id.clone(), fresh(want, &mut used)));
    }
    out
}

/// Columns as fields: runs (first operand bit, length, first output bit) of single-bit columns
/// whose operand bits and output bits both count up by one, and the operand bits of the others.
fn runs(cols: &BTreeMap<u32, Vec<u8>>) -> (Vec<(u32, u32, u32)>, Vec<u32>) {
    let mut out: Vec<(u32, u32, u32)> = Vec::new();
    let mut rest = Vec::new();
    for (&i, c) in cols {
        let set: Vec<u32> =
            (0..c.len() * 8).filter(|&b| c[b / 8] >> (b % 8) & 1 == 1).map(|b| b as u32).collect();
        if set.len() == 1 {
            let p = set[0];
            if let Some(l) = out.last_mut() {
                if l.0 + l.1 == i && l.2 + l.1 == p {
                    l.1 += 1;
                    continue;
                }
            }
            out.push((i, 1, p));
        } else {
            rest.push(i);
        }
    }
    (out, rest)
}

/// Little-endian bytes as `n` words (zero-padded).
fn words(b: &[u8], n: usize) -> Vec<u64> {
    let mut w = vec![0u64; n];
    for (i, &x) in b.iter().enumerate() {
        w[i / 8] |= (x as u64) << (8 * (i % 8));
    }
    w
}

/// An `i64` literal usable in expressions and patterns.
fn lit(v: i64) -> String {
    if v == i64::MIN {
        "i64::MIN".to_string()
    } else {
        v.to_string()
    }
}

/// `matches!` alternatives for a set of values: runs of consecutive values as ranges.
fn ranges(vals: &[i64]) -> String {
    let mut v = vals.to_vec();
    v.sort_unstable();
    v.dedup();
    let mut parts = Vec::new();
    let mut i = 0;
    while i < v.len() {
        let mut j = i;
        while j + 1 < v.len() && v[j] != i64::MAX && v[j + 1] == v[j] + 1 {
            j += 1;
        }
        parts.push(if j == i { lit(v[i]) } else { format!("{}..={}", lit(v[i]), lit(v[j])) });
        i = j + 1;
    }
    parts.join(" | ")
}

/// Statements XORing into `_fiat_acc` the columns of the set bits of `_fiat_d` (`ind` indents).
fn spread(cols: &BTreeMap<u32, Vec<u8>>, nw: usize, ind: &str, o: &mut String) {
    let (fields, rest) = runs(cols);
    for (i, n, p) in fields {
        let x = if i == 0 { "_fiat_d".to_string() } else { format!("(_fiat_d >> {})", i) };
        // `bare` stands alone on the right of `^=`; `x` is an operand of a shift
        let (bare, x) = if n == 64 { (x.clone(), x) } else {
            let m = format!("{} & {:#x}", x, (1u64 << n) - 1);
            (m.clone(), format!("({})", m))
        };
        let (w, off) = ((p / 64) as usize, p % 64);
        if off == 0 {
            let _ = writeln!(o, "{}_fiat_acc[{}] ^= {};", ind, w, bare);
        } else {
            let _ = writeln!(o, "{}_fiat_acc[{}] ^= {} << {};", ind, w, x, off);
        }
        if off + n > 64 && w + 1 < nw {
            let _ = writeln!(o, "{}_fiat_acc[{}] ^= {} >> {};", ind, w + 1, x, 64 - off);
        }
    }
    for i in rest {
        let c = words(&cols[&i], nw);
        let xs: Vec<String> = (0..nw)
            .filter(|&j| c[j] != 0)
            .map(|j| format!("_fiat_acc[{}] ^= {:#x};", j, c[j]))
            .collect();
        if !xs.is_empty() {
            let bit = if i == 0 { "_fiat_d & 1".to_string() } else { format!("(_fiat_d >> {}) & 1", i) };
            let _ = writeln!(o, "{}if {} != 0 {{ {} }}", ind, bit, xs.join(" "));
        }
    }
}

/// Docs and string literals: a Rust string literal for `s`.
fn strlit(s: &str) -> String {
    format!("{:?}", s)
}

/// CamelCase type name for a class.
fn camel(s: &str) -> String {
    let c = clean(s);
    let mut o = String::new();
    let mut up = true;
    for ch in c.chars() {
        if ch == '_' {
            up = true;
            continue;
        }
        if up {
            o.extend(ch.to_uppercase());
        } else {
            o.push(ch);
        }
        up = false;
    }
    if o.is_empty() || o.as_bytes()[0].is_ascii_digit() {
        o.insert(0, 'C');
    }
    o
}

/// Names the generated crate uses from the prelude, and `Self`: class types avoid them.
const TAKEN_TYPES: &[&str] = &["Self", "Option", "Some", "None", "Vec", "String", "Box", "Result", "Ok", "Err"];
/// Associated functions of a class enum: variants avoid them.
const METHODS: &[&str] = &["from_name", "from_value", "from_arg", "name", "value"];

/// One register class as the generated code names it.
struct Class<'a> {
    name: &'a str,
    ty: String,
    /// (register, variant, value), in database order; aliases of a value earlier in the class
    /// have no variant of their own (`None`) and name the earlier one's.
    regs: Vec<(&'a str, Option<String>, i64)>,
}

fn classes(db: &Db) -> Vec<Class<'_>> {
    let mut tys: HashSet<String> = TAKEN_TYPES.iter().map(|s| s.to_string()).collect();
    let mut out: Vec<Class> = Vec::new();
    for (c, regs) in &db.classes {
        let ty = fresh(camel(c), &mut tys);
        let mut used: HashSet<String> = METHODS.iter().map(|s| s.to_string()).collect();
        let mut vals: HashSet<i64> = HashSet::new();
        let regs = regs
            .iter()
            .map(|(n, v)| (&n[..], if vals.insert(*v) { Some(fresh(ident(n), &mut used)) } else { None }, *v))
            .collect();
        out.push(Class { name: c, ty, regs });
    }
    out
}

/// The Rust encoder crate for a rule database's text.
pub fn emit(text: &str) -> Result<String> {
    let db = Db::parse(text)?;
    let fns = names(&db);
    let mut by: HashMap<&str, Vec<&Form>> = HashMap::new();
    for f in &db.forms {
        if f.linear && !f.pc {
            by.entry(&f.id).or_default().push(f);
        }
    }
    let cls = classes(&db);
    // the last class of a name wins, as in a dict
    let cix: HashMap<&str, usize> = cls.iter().enumerate().map(|(i, c)| (c.name, i)).collect();
    let mut o = String::new();
    o.push_str(
        "//! Encoders generated by fiat-rust --emit-encoder from a rule database (docs/ENCODERS.md).\n\
         //! Do not edit: generate again. A library crate over `std` alone: one enum per register\n\
         //! class, one function per rule (`Some(bytes)`, or `None` when no learned form covers the\n\
         //! operands: assemble with the engine then), and `BY_ID` for tools.\n\
         #![allow(non_camel_case_types, non_snake_case)]\n\n",
    );
    // classes
    o.push_str("/// Every register class: `(class, [(register, value)])`, in the database's order.\n");
    o.push_str("pub static CLASSES: &[(&str, &[(&str, i64)])] = &[\n");
    for c in &cls {
        let rs: Vec<String> = c.regs.iter().map(|(n, _, v)| format!("({}, {})", strlit(n), lit(*v))).collect();
        let _ = writeln!(o, "    ({}, &[{}]),", strlit(c.name), rs.join(", "));
    }
    o.push_str("];\n");
    for c in &cls {
        let vars: Vec<(&str, &String, i64)> =
            c.regs.iter().filter_map(|(n, v, x)| v.as_ref().map(|v| (*n, v, *x))).collect();
        let ty = &c.ty;
        let _ = writeln!(o, "\n/// Register class `{}`.", c.name);
        o.push_str("#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]\n");
        if !vars.is_empty() {
            o.push_str("#[repr(i64)]\n");
        }
        let _ = writeln!(o, "pub enum {} {{", ty);
        for (n, v, x) in &vars {
            let _ = writeln!(o, "    /// `{}`\n    {} = {},", n, v, lit(*x));
        }
        o.push_str("}\n\n");
        let _ = writeln!(o, "impl {} {{", ty);
        o.push_str("    /// The register of this name.\n    pub fn from_name(s: &str) -> Option<Self> {\n        match s {\n");
        for (n, v, x) in &c.regs {
            let var = v.clone().unwrap_or_else(|| vars.iter().find(|t| t.2 == *x).unwrap().1.clone());
            let _ = writeln!(o, "            {} => Some({}::{}),", strlit(n), ty, var);
        }
        o.push_str("            _ => None,\n        }\n    }\n");
        o.push_str("    /// The register of this value.\n    pub fn from_value(v: i64) -> Option<Self> {\n        match v {\n");
        for (_, v, x) in &vars {
            let _ = writeln!(o, "            {} => Some({}::{}),", lit(*x), ty, v);
        }
        o.push_str("            _ => None,\n        }\n    }\n");
        o.push_str(
            "    /// An operand as a tool writes it: a value in decimal (leading digit or `-`), else a name.\n    \
             pub fn from_arg(s: &str) -> Option<Self> {\n        \
             if s.starts_with(|c: char| c.is_ascii_digit() || c == '-') {\n            \
             s.parse().ok().and_then(Self::from_value)\n        } else {\n            Self::from_name(s)\n        }\n    }\n",
        );
        o.push_str("    /// Its name (the first, for a value with aliases).\n    pub fn name(self) -> &'static str {\n        match self {\n");
        for (n, v, _) in &vars {
            let _ = writeln!(o, "            {}::{} => {},", ty, v, strlit(n));
        }
        o.push_str("        }\n    }\n");
        if vars.is_empty() {
            o.push_str("    /// Its value.\n    pub fn value(self) -> i64 {\n        match self {}\n    }\n}\n");
        } else {
            o.push_str("    /// Its value.\n    pub fn value(self) -> i64 {\n        self as i64\n    }\n}\n");
        }
    }
    if !fns.is_empty() {
        o.push_str(
            "\n/// Little-endian words as `n` bytes.\nfn _fiat_bytes(w: &[u64], n: usize) -> Vec<u8> {\n    \
             w.iter().flat_map(|x| x.to_le_bytes()).take(n).collect()\n}\n",
        );
    }
    let mut any_num = false;
    let mut helpers: HashSet<&'static str> = HashSet::new();
    let mut out = o;
    let rules: HashMap<&str, &Rule> = db.rules.iter().rev().map(|r| (&r.id[..], r)).collect();
    for (rid, fname) in &fns {
        let r = rules[&rid[..]];
        let forms = &by[&rid[..]];
        let mut pused: HashSet<String> = HashSet::new();
        // a rule with a relative form takes the statement's address first; an operand `at` is then `at_`
        let at = forms.iter().any(|f| f.ops.iter().any(|o| o.rel.is_some()));
        let args: Vec<String> = forms[0]
            .ops
            .iter()
            .map(|op| {
                let x = ident(&op.name);
                fresh(if at && x == "at" { "at_".to_string() } else { x }, &mut pused)
            })
            .collect();
        // the body first: a parameter no form reads is written `_name`
        let mut used = vec![false; args.len()];
        let mut at_used = false;
        // per form: (k, nw, pre, conds, body, carried conditions)
        type Plan<'a> = (&'a Form, usize, String, Vec<String>, String, Vec<Carry>);
        let mut plans: Vec<Plan> = Vec::new();
        for f in forms {
            let n = f.bytes.len();
            let mut nw = n.div_ceil(8).max(1);
            for op in &f.ops {
                for c in op.cols.values() {
                    nw = nw.max(c.len().div_ceil(8));
                }
                if let Some((_, s)) = &op.neg {
                    nw = nw.max(s.len().div_ceil(8));
                }
            }
            let mut pre = String::new();
            let mut conds: Vec<String> = Vec::new();
            let mut body = String::new();
            let mut var: HashMap<String, (String, usize)> = HashMap::new();
            if at {
                var.insert("$".to_string(), ("at".to_string(), args.len()));
            }
            for (j, (a, op)) in args.iter().zip(&f.ops).enumerate() {
                var.insert(op.name.clone(), (a.clone(), j));
                let conds_before = conds.len();
                if op.cls.is_none() {
                    any_num = true;
                }
                let dexpr = match &op.cls {
                    Some(c) => {
                        let k = &cls[cix[&c[..]]];
                        let val = |r: &str| k.regs.iter().find(|t| t.0 == r).map(|t| t.2);
                        let base = val(&op.base).ok_or_else(|| bad(&format!("no register {} in {}", op.base, c)))?;
                        let allowed: Vec<i64> = op.regs.iter().filter_map(|r| val(r)).collect();
                        conds.push(if allowed.is_empty() {
                            "false".to_string()
                        } else {
                            format!("matches!({} as i64, {})", a, ranges(&allowed))
                        });
                        if base == 0 {
                            format!("{} as u64", a)
                        } else {
                            format!("({} as i64 ^ {}) as u64", a, lit(base))
                        }
                    }
                    None => {
                        // a relative operand: its offset from the address
                        let v = match op.rel {
                            Some(0) => format!("{}.wrapping_sub(at)", a),
                            Some(k) => format!("{}.wrapping_sub(at).wrapping_sub({})", a, lit(k)),
                            None => a.clone(),
                        };
                        let base = parse_num(&op.base)?;
                        let mask = op.cols.keys().fold(0u64, |m, &i| m | 1 << i);
                        let gaps = op.cols.keys().next_back().map_or(0, |&t| ((1u64 << t) - 1) & !mask);
                        let x = if base == 0 { v.clone() } else { format!("({} ^ {})", v, lit(base)) };
                        let d = format!("{} as u64", x);
                        let within = if mask == 0 {
                            format!("{} == {}", v, lit(base))
                        } else {
                            format!("({} as u64 & {:#x}) == 0", x, !mask)
                        };
                        if op.rel.is_some() && (!mask != 0 || !op.cols.is_empty()) {
                            at_used = true;
                        }
                        if !mask != 0 {
                            match &op.neg {
                                Some((neg, sign)) => {
                                    let _ = writeln!(pre, "    let _fiat_in_{} = {};", a, within);
                                    let g = if gaps == 0 { String::new() } else { format!(" && ({} as u64 & {:#x}) == 0", x, gaps) };
                                    conds.push(format!("_fiat_in_{} || (({}..0).contains(&{}){})", a, lit(*neg), v, g));
                                    let sw = words(sign, nw);
                                    let xs: Vec<String> = (0..nw)
                                        .filter(|&j| sw[j] != 0)
                                        .map(|j| format!("_fiat_acc[{}] ^= {:#x};", j, sw[j]))
                                        .collect();
                                    if !xs.is_empty() {
                                        let _ = writeln!(body, "if !_fiat_in_{} {{ {} }}", a, xs.join(" "));
                                    }
                                }
                                None => conds.push(within),
                            }
                        }
                        d
                    }
                };
                let mut s = String::new();
                spread(&op.cols, nw, "", &mut s);
                if !s.is_empty() {
                    let _ = writeln!(body, "let _fiat_d = {};", dexpr);
                    body.push_str(&s);
                    used[j] = true;
                }
                if conds.len() > conds_before {
                    used[j] = true;
                }
            }
            let carry = carried(&db, f, &var, &mut helpers);
            let last = conds.is_empty() && carry.is_empty();
            plans.push((f, nw, pre, conds, body, carry));
            if last {
                break;
            }
        }
        // forms after one that takes every operand are never tried
        let tail = plans.last().is_some_and(|p| p.3.is_empty() && p.5.is_empty());
        // the reason is kept only when some form can refuse with one and none takes every operand
        let track = !tail && plans.iter().any(|p| !p.5.is_empty());
        let mut o = String::new();
        let mut checks = String::new();
        if track {
            o.push_str("    let mut _fiat_no = None;\n");
        }
        for (f, nw, pre, conds, body, carry) in &plans {
            let n = f.bytes.len();
            let init: Vec<String> = words(&f.bytes, *nw).iter().map(|w| format!("{:#x}", w)).collect();
            let m = if body.is_empty() { "" } else { "mut " };
            let _ = writeln!(o, "    // form {}", f.k);
            o.push_str(pre);
            // the encoding, at `ind`
            let enc = |ind: &str, ret: bool| {
                let mut e = String::new();
                let _ = writeln!(e, "{}let {}_fiat_acc: [u64; {}] = [{}];", ind, m, nw, init.join(", "));
                for l in body.lines() {
                    let _ = writeln!(e, "{}{}", ind, l);
                }
                if ret {
                    let _ = writeln!(e, "{}return Ok(_fiat_bytes(&_fiat_acc, {}));", ind, n);
                } else {
                    let _ = writeln!(e, "{}Ok(_fiat_bytes(&_fiat_acc, {}))", ind, n);
                }
                e
            };
            if conds.is_empty() && carry.is_empty() {
                o.push_str(&enc("    ", false));
                break;
            }
            let ind = if conds.is_empty() { "    " } else { "        " };
            if !conds.is_empty() {
                let cond = if conds.len() == 1 {
                    conds[0].clone()
                } else {
                    let c: Vec<String> =
                        conds.iter().map(|c| if c.contains("||") { format!("({})", c) } else { c.clone() }).collect();
                    c.join(" && ")
                };
                let _ = writeln!(o, "    if {} {{", cond);
            }
            if carry.is_empty() {
                o.push_str(&enc(ind, true));
            } else {
                // the carried conditions: one function, the first failing one's reason
                let mut cu: Vec<usize> = carry.iter().flat_map(|c| c.used.iter().copied()).collect();
                cu.sort_unstable();
                cu.dedup();
                let k: String = f.k.chars().map(|c| if c.is_ascii_alphanumeric() { c } else { '_' }).collect();
                let cname = format!("_fiat_c_{}_{}", fname, k);
                // index args.len() is `$`, the address
                let pn = |j: usize| if j == args.len() { "at".to_string() } else { args[j].clone() };
                let ps: Vec<String> = cu.iter().map(|&j| format!("{}: i64", pn(j))).collect();
                let cs: Vec<String> = cu
                    .iter()
                    .map(|&j| if j < args.len() && f.ops[j].cls.is_some() { format!("{}.value()", args[j]) } else { pn(j) })
                    .collect();
                for &j in &cu {
                    if j < args.len() {
                        used[j] = true;
                    } else {
                        at_used = true;
                    }
                }
                let _ = writeln!(
                    checks,
                    "\n/// The conditions `{}` (form {}) carries from the model: `Err` with the first failing one's reason.\n\
                     fn {}({}) -> Result<(), &'static str> {{",
                    r.pat.join(" "),
                    f.k,
                    cname,
                    ps.join(", ")
                );
                for c in carry {
                    let _ = writeln!(checks, "    if {} {{\n        return Err({});\n    }}", c.fails, strlit(&c.why));
                }
                checks.push_str("    Ok(())\n}\n");
                let call = format!("{}({})", cname, cs.join(", "));
                if track {
                    let _ = writeln!(o, "{}match {} {{", ind, call);
                    let _ = writeln!(o, "{}    Err(w) => _fiat_no = _fiat_no.or(Some(w).filter(|w| !w.is_empty())),", ind);
                    let _ = writeln!(o, "{}    Ok(()) => {{", ind);
                    o.push_str(&enc(&format!("{}        ", ind), true));
                    let _ = writeln!(o, "{}    }}", ind);
                    let _ = writeln!(o, "{}}}", ind);
                } else {
                    let _ = writeln!(o, "{}if {}.is_ok() {{", ind, call);
                    o.push_str(&enc(&format!("{}    ", ind), true));
                    let _ = writeln!(o, "{}}}", ind);
                }
            }
            if !conds.is_empty() {
                o.push_str("    }\n");
            }
        }
        if !tail {
            o.push_str(if track { "    Err(_fiat_no.unwrap_or(_FIAT_NONE))\n" } else { "    Err(_FIAT_NONE)\n" });
        }
        o.push_str("}\n");
        let atp = if at_used { "at" } else { "_at" };
        let params: Vec<String> = at
            .then(|| format!("{}: i64", atp))
            .into_iter()
            .chain(forms[0].ops.iter().zip(&args).zip(&used).map(|((op, a), &u)| {
                let a = if u { a.clone() } else { format!("_{}", a) };
                match &op.cls {
                    Some(c) => format!("{}: {}", a, cls[cix[&c[..]]].ty),
                    None => format!("{}: i64", a),
                }
            }))
            .collect();
        let pass: Vec<String> = at
            .then(|| atp.to_string())
            .into_iter()
            .chain(args.iter().zip(&used).map(|(a, &u)| if u { a.clone() } else { format!("_{}", a) }))
            .collect();
        let _ = writeln!(
            out,
            "\n/// `{}` ({}, {}). The bytes, or `None`.\npub fn {}({}) -> Option<Vec<u8>> {{\n    _fiat_r_{}({}).ok()\n}}",
            r.pat.join(" "),
            rid,
            r.place,
            fname,
            params.join(", "),
            fname,
            pass.join(", ")
        );
        let _ = writeln!(
            out,
            "\n/// `{}`: the bytes, or why not (docs/ENCODERS.md, \"Reasons\").\nfn _fiat_r_{}({}) -> Result<Vec<u8>, &'static str> {{",
            r.pat.join(" "),
            fname,
            params.join(", ")
        );
        out.push_str(&o);
        out.push_str(&checks);
    }
    let mut o = out;
    if !fns.is_empty() {
        o.push_str("\n/// The reason when no form takes the operands.\nconst _FIAT_NONE: &str = \"no form takes the operands\";\n");
    }
    // SPEC 4's operators that can err, and fits, as the carried conditions call them
    for (h, def) in [
        ("_fiat_shl", "/// `a << b`, wrapping; a count outside 0..63 errs.\nfn _fiat_shl(a: i64, b: i64) -> Result<i64, &'static str> {\n    if (0..64).contains(&b) { Ok(a.wrapping_shl(b as u32)) } else { Err(\"shift out of range\") }\n}\n"),
        ("_fiat_sar", "/// `a >> b`, arithmetic; a count outside 0..63 errs.\nfn _fiat_sar(a: i64, b: i64) -> Result<i64, &'static str> {\n    if (0..64).contains(&b) { Ok(a >> b) } else { Err(\"shift out of range\") }\n}\n"),
        ("_fiat_div", "/// `a / b`, truncating and wrapping; a zero divisor errs.\nfn _fiat_div(a: i64, b: i64) -> Result<i64, &'static str> {\n    if b == 0 { Err(\"division by zero\") } else { Ok(a.wrapping_div(b)) }\n}\n"),
        ("_fiat_rem", "/// `a % b`, truncating (`x % -1` is 0); a zero divisor errs.\nfn _fiat_rem(a: i64, b: i64) -> Result<i64, &'static str> {\n    if b == 0 { Err(\"division by zero\") } else { Ok(a.wrapping_rem(b)) }\n}\n"),
        ("_fiat_fits", "/// SPEC 4's `fits(n, v)`: v is an n-bit signed value.\nfn _fiat_fits(n: i64, v: i64) -> bool {\n    n >= 64 || (n > 0 && (-(1i64 << (n - 1))..1i64 << (n - 1)).contains(&v))\n}\n"),
    ] {
        if helpers.contains(h) {
            o.push('\n');
            o.push_str(def);
        }
    }
    if any_num {
        o.push_str(
            "\n/// A number operand as a tool writes it: decimal.\nfn _fiat_num(s: &str) -> Result<i64, &'static str> {\n    s.parse().map_err(|_| _FIAT_NONE)\n}\n",
        );
    }
    // entries for tools
    let mut ids: Vec<(usize, &String)> = fns.iter().enumerate().map(|(i, (rid, _))| (i, rid)).collect();
    ids.sort_by(|a, b| a.1.cmp(b.1));
    for (i, (rid, fname)) in fns.iter().enumerate() {
        let forms = &by[&rid[..]];
        let f = forms[0];
        let at = forms.iter().any(|f| f.ops.iter().any(|o| o.rel.is_some()));
        let pats: Vec<String> = (0..f.ops.len()).map(|j| format!("_fiat_a{}", j)).collect();
        let calls: Vec<String> = at
            .then(|| "at".to_string())
            .into_iter()
            .chain(f.ops.iter().enumerate().map(|(j, op)| match &op.cls {
                Some(c) => format!("{}::from_arg(_fiat_a{}).ok_or(_FIAT_NONE)?", cls[cix[&c[..]]].ty, j),
                None => format!("_fiat_num(_fiat_a{})?", j),
            }))
            .collect();
        let _ = writeln!(
            o,
            "\nfn _fiat_e{}({}: i64, a: &[&str]) -> Result<Vec<u8>, &'static str> {{\n    match a {{\n        [{}] => _fiat_r_{}({}),\n        _ => Err(_FIAT_NONE),\n    }}\n}}",
            i,
            if at { "at" } else { "_at" },
            pats.join(", "),
            fname,
            calls.join(", ")
        );
    }
    o.push_str(
        "\n/// An entry of `BY_ID`: the statement's address and the operands as strings in, the bytes or `None` out.\npub type _fiat_Entry = fn(i64, &[&str]) -> Option<Vec<u8>>;\n",
    );
    o.push_str(
        "\n/// Rule identity to entry, sorted by identity (binary-searchable). An entry takes the statement's\n\
         /// address (dropped by a rule without a relative form) and the operands as strings (a register by\n\
         /// name or decimal value, a number in decimal) and returns the bytes, or `None` when the operands\n\
         /// are malformed or no form covers them.\n",
    );
    let _ = writeln!(o, "pub static BY_ID: [(&str, _fiat_Entry); {}] = [", ids.len());
    for (i, rid) in &ids {
        let _ = writeln!(o, "    ({}, |at, a| _fiat_e{}(at, a).ok()),", strlit(rid), i);
    }
    o.push_str("];\n");
    let _ = writeln!(
        o,
        "\n/// `BY_ID`'s entries, giving the reason for none.\nstatic _FIAT_WHY: [fn(i64, &[&str]) -> Result<Vec<u8>, &'static str>; {}] = [{}];",
        ids.len(),
        ids.iter().map(|(i, _)| format!("_fiat_e{}", i)).collect::<Vec<_>>().join(", ")
    );
    o.push_str(
        "\n/// Why the rule's encoder refuses the operands (as `BY_ID` takes them), or `None` when it gives\n\
         /// bytes or there is no such rule (docs/ENCODERS.md, \"Reasons\").\n\
         pub fn why(rule_id: &str, at: i64, args: &[&str]) -> Option<&'static str> {\n    \
         let i = BY_ID.binary_search_by(|e| e.0.cmp(rule_id)).ok()?;\n    _FIAT_WHY[i](at, args).err()\n}\n",
    );
    Ok(o)
}

/// `fiat-rust --emit-encoder DB OUT`: the encoder crate for the rule database at `path`.
pub fn emit_encoder(path: &[u8]) -> Result<Vec<u8>> {
    use std::os::unix::ffi::OsStrExt;
    let b = std::fs::read(std::ffi::OsStr::from_bytes(path)).map_err(|_| {
        let mut m = b"cannot read ".to_vec();
        m.extend_from_slice(path);
        Error::Fatal(m)
    })?;
    // latin-1, as the reference reads it: every byte is one char, so any file is text
    let text: String = b.iter().map(|&c| c as char).collect();
    Ok(emit(&text)?.into_bytes())
}
