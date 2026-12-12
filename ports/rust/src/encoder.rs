//! Encoder generator (docs/ENCODERS.md): a rule database in, one self-contained Rust source file out.
//!
//! Layer: port L4 generator, mirroring `ports/python/fiat/encoder.py` (the reference). It reads
//! only the database text (docs/RULEDB.md, `fiat-ruledb 1`): no engine, no library. The file it
//! writes is a library crate root that needs nothing but `std`, and encodes each learned rule as
//! the engine does, for the operands its linear forms cover.
//!
//! Generated crate:
//!   `CLASSES`          every register class, `(class, [(register, value)])`, in database order
//!   `enum Class`       one per register class (`#[repr(i64)]`, variants are the registers), with
//!                      `from_name`, `from_value`, `from_arg`, `name` and `value`
//!   `fn rule(...)`     one per rule with a linear form that is not pc: operands in pattern order,
//!                      registers as the class's enum, numbers as `i64`; `Some(bytes)`, or `None`
//!                      when no form covers the operands (the caller assembles with the engine)
//!   `BY_ID`            `(rule id, entry)` sorted by id; an entry takes the operands as strings
//!                      (a register by name or value, a number in decimal)
//!
//! Names follow the spec: head and one word per operand (class or `n`), characters outside
//! `[A-Za-z0-9_]` as `_`, a part with a leading digit prefixed with `_` (as the reference does),
//! a Rust keyword suffixed with `_`, repeats `_2`, `_3`, ... in rule order. Class enums are the
//! class name in CamelCase. Generated code's own names begin with `_fiat_`.
//!
//! Encoding: forms in database order; a form takes the operands when every register is in its
//! `regs` and every number differs from its base only in learned bits (as 64-bit values) or is
//! negative and at least its `neg`. Bytes are the base bytes XOR the columns of the operand bits
//! that differ from the base (XOR `sign` in the negative range), kept as little-endian `u64`
//! words (forms run to ~32 bytes). Runs of single-bit columns (operand and output bits both
//! counting up by one, as `runs()` in the reference finds them) are one shift and mask, split
//! over two words when they straddle one; other columns are one test and XOR per bit.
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
}

/// One learned form of a rule.
struct Form {
    id: String,
    k: String,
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

/// A parsed rule database.
struct Db {
    rules: Vec<Rule>,
    classes: Vec<(String, Vec<(String, i64)>)>,
    forms: Vec<Form>,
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
        if lines[0] != "fiat-ruledb 1" {
            return Err(bad("not a fiat-ruledb 1 file"));
        }
        let at = |i: usize| lines.get(i).copied().ok_or_else(|| bad("truncated"));
        let mut db = Db { rules: Vec::new(), classes: Vec::new(), forms: Vec::new() };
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
            }
            i += 1;
        }
        i += 1;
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
                "op" => {
                    let cls = arg(2)?;
                    f.ops.push(Op {
                        name: arg(1)?.to_string(),
                        cls: if cls == "num" { None } else { Some(cls.to_string()) },
                        base: arg(4)?.to_string(),
                        cols: BTreeMap::new(),
                        regs: Vec::new(),
                        neg: None,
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
                "linear" => f.linear = arg(1)? == "1",
                _ => {}
            }
        }
        Ok(db)
    }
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
    let mut used: HashSet<String> = HashSet::new();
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
    let mut out = o;
    let rules: HashMap<&str, &Rule> = db.rules.iter().rev().map(|r| (&r.id[..], r)).collect();
    for (rid, fname) in &fns {
        let r = rules[&rid[..]];
        let forms = &by[&rid[..]];
        let mut pused: HashSet<String> = HashSet::new();
        let args: Vec<String> = forms[0].ops.iter().map(|op| fresh(ident(&op.name), &mut pused)).collect();
        // the body first: a parameter no form reads is written `_name`
        let mut used = vec![false; args.len()];
        let mut o = String::new();
        let mut tail = false;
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
            for (j, (a, op)) in args.iter().zip(&f.ops).enumerate() {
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
                        let base = parse_num(&op.base)?;
                        let mask = op.cols.keys().fold(0u64, |m, &i| m | 1 << i);
                        let x = if base == 0 { a.clone() } else { format!("({} ^ {})", a, lit(base)) };
                        let d = format!("{} as u64", x);
                        let within = if mask == 0 {
                            format!("{} == {}", a, lit(base))
                        } else {
                            format!("({} as u64 & {:#x}) == 0", x, !mask)
                        };
                        if !mask != 0 {
                            match &op.neg {
                                Some((neg, sign)) => {
                                    let _ = writeln!(pre, "    let _fiat_in_{} = {};", a, within);
                                    conds.push(format!("_fiat_in_{} || ({}..0).contains(&{})", a, lit(*neg), a));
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
            let init: Vec<String> = words(&f.bytes, nw).iter().map(|w| format!("{:#x}", w)).collect();
            let m = if body.is_empty() { "" } else { "mut " };
            let _ = writeln!(o, "    // form {}", f.k);
            o.push_str(&pre);
            if conds.is_empty() {
                let _ = writeln!(o, "    let {}_fiat_acc: [u64; {}] = [{}];", m, nw, init.join(", "));
                for l in body.lines() {
                    let _ = writeln!(o, "    {}", l);
                }
                let _ = writeln!(o, "    Some(_fiat_bytes(&_fiat_acc, {}))", n);
                tail = true;
                break;
            }
            let cond = if conds.len() == 1 {
                conds[0].clone()
            } else {
                let c: Vec<String> =
                    conds.iter().map(|c| if c.contains("||") { format!("({})", c) } else { c.clone() }).collect();
                c.join(" && ")
            };
            let _ = writeln!(o, "    if {} {{", cond);
            let _ = writeln!(o, "        let {}_fiat_acc: [u64; {}] = [{}];", m, nw, init.join(", "));
            for l in body.lines() {
                let _ = writeln!(o, "        {}", l);
            }
            let _ = writeln!(o, "        return Some(_fiat_bytes(&_fiat_acc, {}));", n);
            o.push_str("    }\n");
        }
        if !tail {
            o.push_str("    None\n");
        }
        o.push_str("}\n");
        let params: Vec<String> = forms[0]
            .ops
            .iter()
            .zip(&args)
            .zip(&used)
            .map(|((op, a), &u)| {
                let a = if u { a.clone() } else { format!("_{}", a) };
                match &op.cls {
                    Some(c) => format!("{}: {}", a, cls[cix[&c[..]]].ty),
                    None => format!("{}: i64", a),
                }
            })
            .collect();
        let _ = writeln!(
            out,
            "\n/// `{}` ({}, {}). The bytes, or `None`.\npub fn {}({}) -> Option<Vec<u8>> {{",
            r.pat.join(" "),
            rid,
            r.place,
            fname,
            params.join(", ")
        );
        out.push_str(&o);
    }
    let mut o = out;
    if any_num {
        o.push_str(
            "\n/// A number operand as a tool writes it: decimal.\nfn _fiat_num(s: &str) -> Option<i64> {\n    s.parse().ok()\n}\n",
        );
    }
    // entries for tools
    let mut ids: Vec<(usize, &String)> = fns.iter().enumerate().map(|(i, (rid, _))| (i, rid)).collect();
    ids.sort_by(|a, b| a.1.cmp(b.1));
    for (i, (rid, fname)) in fns.iter().enumerate() {
        let f = by[&rid[..]][0];
        let pats: Vec<String> = (0..f.ops.len()).map(|j| format!("_fiat_a{}", j)).collect();
        let calls: Vec<String> = f
            .ops
            .iter()
            .enumerate()
            .map(|(j, op)| match &op.cls {
                Some(c) => format!("{}::from_arg(_fiat_a{})?", cls[cix[&c[..]]].ty, j),
                None => format!("_fiat_num(_fiat_a{})?", j),
            })
            .collect();
        let _ = writeln!(
            o,
            "\nfn _fiat_e{}(a: &[&str]) -> Option<Vec<u8>> {{\n    match a {{\n        [{}] => {}({}),\n        _ => None,\n    }}\n}}",
            i,
            pats.join(", "),
            fname,
            calls.join(", ")
        );
    }
    o.push_str(
        "\n/// An entry of `BY_ID`: the operands as strings in, the bytes or `None` out.\npub type _fiat_Entry = fn(&[&str]) -> Option<Vec<u8>>;\n",
    );
    o.push_str(
        "\n/// Rule identity to entry, sorted by identity (binary-searchable). An entry takes the operands as\n\
         /// strings (a register by name or decimal value, a number in decimal) and returns the bytes, or\n\
         /// `None` when the operands are malformed or no form covers them.\n",
    );
    let _ = writeln!(o, "pub static BY_ID: [(&str, _fiat_Entry); {}] = [", ids.len());
    for (i, rid) in ids {
        let _ = writeln!(o, "    ({}, _fiat_e{}),", strlit(rid), i);
    }
    o.push_str("];\n");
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
