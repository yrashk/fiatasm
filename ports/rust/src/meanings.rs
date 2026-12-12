//! Meanings (SPEC 15): read a library's state, rules and meanings, find the meaning of a
//! statement as written, and bind it to a closed IR (docs/SIMULATE.md section 3), mirroring
//! `ports/python/fiat/meanings.py` (itself a mirror of `tools/fm/means.c`).
//!
//! Layer: port L5. The reader is its own flat line reader, not the L1 parser: it reads only
//! `include`, `let`, `state`, `slice`, `rule` heads and `means` blocks, as fiatm does.
//! Invariants: every value is a `u64` and wraps; maps that reach output keep declaration order
//! ([`Ordered`]); errors carry fiatm's messages ([`MeansError`]).
//!
//! | item | what |
//! |---|---|
//! | [`Lib::new`] | read libraries, includes followed |
//! | [`Lib::find`] | the meaning that applies to a statement and its captures |
//! | [`Lib::bind`] | the bound IR: names resolved, constants folded |
//! | [`ir_repr`] | the IR in Python literal notation, as `fiatm serve` prints it |
//! | [`unop`], [`binop`], [`call`] | concrete 64-bit operations |

use crate::ieee754;
use std::collections::{HashMap, HashSet};

/// All ones.
pub(crate) const M: u64 = u64::MAX;

/// An error with fiatm's message.
#[derive(Debug, Clone)]
pub(crate) struct MeansError(pub(crate) String);

/// Results with a [`MeansError`].
pub(crate) type R<T> = std::result::Result<T, MeansError>;

fn err<T>(m: impl Into<String>) -> R<T> {
    Err(MeansError(m.into()))
}

/// A map that keeps first-insertion order; a later insert replaces in place.
#[derive(Clone, Debug)]
pub(crate) struct Ordered<V> {
    keys: Vec<String>,
    vals: Vec<V>,
    ix: HashMap<String, usize>,
}

impl<V> Default for Ordered<V> {
    fn default() -> Self {
        Ordered { keys: Vec::new(), vals: Vec::new(), ix: HashMap::new() }
    }
}

impl<V> Ordered<V> {
    pub(crate) fn insert(&mut self, k: &str, v: V) {
        match self.ix.get(k) {
            Some(&i) => self.vals[i] = v,
            None => {
                self.ix.insert(k.to_string(), self.keys.len());
                self.keys.push(k.to_string());
                self.vals.push(v);
            }
        }
    }
    pub(crate) fn get(&self, k: &str) -> Option<&V> {
        self.ix.get(k).map(|&i| &self.vals[i])
    }
    pub(crate) fn index(&self, k: &str) -> Option<usize> {
        self.ix.get(k).copied()
    }
    pub(crate) fn contains(&self, k: &str) -> bool {
        self.ix.contains_key(k)
    }
    pub(crate) fn len(&self) -> usize {
        self.keys.len()
    }
    pub(crate) fn iter(&self) -> impl Iterator<Item = (&String, &V)> {
        self.keys.iter().zip(self.vals.iter())
    }
}

// ------------------------------------------------------------------ SPEC 2 tokens

/// A token: a number, a word, a string's contents or an operator.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Tok {
    N(u64),
    W(String),
    S(String),
    O(&'static str),
}

const TWO: [&str; 7] = ["=>", "<<", ">>", "==", "!=", "<=", ">="];
const ONE: [&str; 25] = [
    "-", "+", "*", "/", "%", "&", "|", "^", "~", "!", "<", ">", "=", "(", ")", "[", "]", ",", ":", "$", "@", "#", "{", "}",
    "?",
];

fn alpha(c: char) -> bool {
    c.is_ascii_alphabetic() || c == '_'
}

fn digit(c: char) -> bool {
    c.is_ascii_digit()
}

fn hexd(c: char) -> bool {
    c.is_ascii_hexdigit()
}

/// The tokens of one line, the comment removed.
pub(crate) fn lex(line: &str, wh: &str) -> R<Vec<Tok>> {
    let l: Vec<char> = line.chars().collect();
    let (mut out, mut i, n) = (Vec::new(), 0, l.len());
    while i < n {
        let c = l[i];
        if c == ';' {
            break;
        }
        if " \t\r\n\x0c\x0b".contains(c) {
            while i < n && " \t\r\n\x0c\x0b".contains(l[i]) {
                i += 1;
            }
            continue;
        }
        if c == '0' && i + 2 < n && (l[i + 1] == 'x' || l[i + 1] == 'X') && (hexd(l[i + 2]) || l[i + 2] == '_') {
            let (mut j, mut v) = (i + 2, 0u64);
            while j < n && (hexd(l[j]) || l[j] == '_') {
                if l[j] != '_' {
                    v = v.wrapping_mul(16).wrapping_add(l[j].to_digit(16).unwrap() as u64);
                }
                j += 1;
            }
            out.push(Tok::N(v));
            i = j;
        } else if c == '0' && i + 2 < n && (l[i + 1] == 'b' || l[i + 1] == 'B') && "01_".contains(l[i + 2]) {
            let (mut j, mut v) = (i + 2, 0u64);
            while j < n && "01_".contains(l[j]) {
                if l[j] != '_' {
                    v = v.wrapping_mul(2).wrapping_add(l[j] as u64 - '0' as u64);
                }
                j += 1;
            }
            out.push(Tok::N(v));
            i = j;
        } else if digit(c) {
            let (mut j, mut v) = (i, 0u64);
            while j < n && (digit(l[j]) || l[j] == '_') {
                if l[j] != '_' {
                    v = v.wrapping_mul(10).wrapping_add(l[j] as u64 - '0' as u64);
                }
                j += 1;
            }
            out.push(Tok::N(v));
            i = j;
        } else if c == '\'' && i + 2 < n && l[i + 1] != '\n' && l[i + 2] == '\'' {
            out.push(Tok::N(l[i + 1] as u64 & 0xFF));
            i += 3;
        } else if alpha(c) || c == '.' {
            let mut j = i;
            while j < n && (alpha(l[j]) || digit(l[j]) || l[j] == '.') {
                j += 1;
            }
            out.push(Tok::W(l[i..j].iter().collect()));
            i = j;
        } else if c == '"' && l[i + 1..].contains(&'"') {
            let e = i + 1 + l[i + 1..].iter().position(|&x| x == '"').unwrap();
            out.push(Tok::S(l[i + 1..e].iter().collect()));
            i = e + 1;
        } else {
            let two: String = l[i..n.min(i + 2)].iter().collect();
            if let Some(t) = TWO.iter().find(|&&t| t == two) {
                out.push(Tok::O(t));
                i += 2;
            } else if let Some(t) = ONE.iter().find(|&&t| t.starts_with(c)) {
                out.push(Tok::O(t));
                i += 1;
            } else {
                return err(format!("{wh}: bad character '{c}'"));
            }
        }
    }
    Ok(out)
}

/// Tokens joined by spaces (fm_toks_text).
pub(crate) fn text(t: &[Tok]) -> String {
    t.iter()
        .map(|x| match x {
            Tok::N(v) => v.to_string(),
            Tok::S(s) => format!("\"{s}\""),
            Tok::W(s) => s.clone(),
            Tok::O(o) => o.to_string(),
        })
        .collect::<Vec<_>>()
        .join(" ")
}

fn is_op(t: &Tok, o: &str) -> bool {
    matches!(t, Tok::O(x) if *x == o)
}

fn is_word(t: &Tok, w: &str) -> bool {
    matches!(t, Tok::W(x) if x == w)
}

fn word(t: &Tok) -> Option<&str> {
    match t {
        Tok::W(w) => Some(w),
        _ => None,
    }
}

fn num_tok(t: &Tok) -> Option<u64> {
    match t {
        Tok::N(v) => Some(*v),
        _ => None,
    }
}

/// A token's text as a dictionary key (a word, string or operator; numbers never match a name).
fn key_text(t: &Tok) -> Option<String> {
    match t {
        Tok::W(s) | Tok::S(s) => Some(s.clone()),
        Tok::O(o) => Some(o.to_string()),
        Tok::N(_) => None,
    }
}

// ------------------------------------------------------------------ expressions and statements

/// A register reference: file, index, and the slice it reads and writes.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct Reg {
    pub(crate) file: String,
    pub(crate) idx: u64,
    pub(crate) lo: i128,
    pub(crate) bits: i128,
    pub(crate) mode: String,
}

/// An expression, unbound (`V`, `File`) or bound.
#[derive(Clone, Debug, PartialEq)]
pub(crate) enum Ex {
    K(u64),
    V(String),
    File(String, Box<Ex>),
    Un(&'static str, Box<Ex>),
    Bin(&'static str, Box<Ex>, Box<Ex>),
    Call(String, Vec<Ex>),
    Reg(Reg),
    St(String),
    Tmp(String),
    Pc,
    Pcn,
    Undef,
}

/// A statement, unbound (`Set`, `SetF`) or bound; the names follow the reference's IR.
#[derive(Clone, Debug)]
#[allow(clippy::enum_variant_names)]
pub(crate) enum St {
    Trap(String),
    Store(Ex, Ex, Ex),
    Set(String, Ex),
    SetF(String, Ex, Ex),
    If(Ex, Vec<St>, Vec<St>),
    WReg(Reg, Ex),
    WSt(String, Ex),
    WTmp(String, Ex),
    WPc(Ex),
}

fn prec(t: &Tok) -> u32 {
    match t {
        Tok::O(o) => match *o {
            "==" | "!=" | "<" | "<=" | ">" | ">=" => 1,
            "|" => 2,
            "^" => 3,
            "&" => 4,
            "<<" | ">>" => 5,
            "+" | "-" => 6,
            "*" | "/" | "%" => 7,
            _ => 0,
        },
        _ => 0,
    }
}

const FUNCS: [(&str, i32); 28] = [
    ("sext", 2),
    ("zext", 2),
    ("ult", 2),
    ("ule", 2),
    ("lshr", 2),
    ("udiv", 2),
    ("urem", 2),
    ("mulh", 2),
    ("mulhu", 2),
    ("mulhsu", 2),
    ("load", 2),
    ("clz", 1),
    ("ctz", 1),
    ("cpop", 1),
    ("clmul", 2),
    ("clmulh", 2),
    ("clmulr", 2),
    ("undefined", 0),
    ("fexc", 1),
    ("idx", 1),
    ("fits", 2),
    ("decodebitmasks", 3),
    ("crc32", 4),
    ("udiv128", 3),
    ("urem128", 3),
    ("sdiv128", 3),
    ("srem128", 3),
    ("", -1),
];

/// The number of arguments builtin `f` takes, or -1.
pub(crate) fn func_arity(f: &str) -> i32 {
    match FUNCS.iter().find(|x| x.0 == f && !f.is_empty()) {
        Some(x) => x.1,
        None => ieee754::arity(f),
    }
}

/// The expression parser of means.c: the first error wins.
struct Px<'a> {
    t: &'a [Tok],
    p: usize,
    wh: &'a str,
    msg: Option<String>,
}

struct Bad;

impl Px<'_> {
    fn fail<T>(&mut self, what: &str) -> Result<T, Bad> {
        if self.msg.is_none() {
            self.msg = Some(format!("{}: {} in {}", self.wh, what, text(self.t)));
        }
        Err(Bad)
    }

    fn expect(&mut self, o: &str) -> Result<(), Bad> {
        if self.p >= self.t.len() || !is_op(&self.t[self.p], o) {
            return self.fail(&format!("expected '{o}'"));
        }
        self.p += 1;
        Ok(())
    }

    fn atom(&mut self) -> Result<Ex, Bad> {
        let n = self.t.len();
        if self.p >= n {
            return self.fail("expression ends early:");
        }
        let t = self.t[self.p].clone();
        self.p += 1;
        match &t {
            Tok::N(v) => return Ok(Ex::K(*v)),
            Tok::O("(") => {
                let e = self.ex(1)?;
                self.expect(")")?;
                return Ok(e);
            }
            Tok::O(o @ ("-" | "~" | "!")) => return Ok(Ex::Un(o, Box::new(self.atom()?))),
            Tok::O("$") => return Ok(Ex::V("$".into())),
            Tok::W(w) => {
                if self.p < n && is_op(&self.t[self.p], "(") {
                    self.p += 1;
                    let mut args = Vec::new();
                    if self.p < n && !is_op(&self.t[self.p], ")") {
                        loop {
                            args.push(self.ex(1)?);
                            if self.p < n && is_op(&self.t[self.p], ",") {
                                self.p += 1;
                                continue;
                            }
                            break;
                        }
                    } else if self.p >= n {
                        return self.fail("expression ends early:");
                    }
                    self.expect(")")?;
                    if func_arity(w) != args.len() as i32 {
                        if self.msg.is_none() {
                            self.msg = Some(format!("{}: unknown function {}/{}", self.wh, w, args.len()));
                        }
                        return Err(Bad);
                    }
                    return Ok(Ex::Call(w.clone(), args));
                }
                if w == "undefined" {
                    return Ok(Ex::Call("undefined".into(), vec![]));
                }
                if self.p < n && is_op(&self.t[self.p], "[") {
                    self.p += 1;
                    let e = self.ex(1)?;
                    self.expect("]")?;
                    return Ok(Ex::File(w.clone(), Box::new(e)));
                }
                return Ok(Ex::V(w.clone()));
            }
            _ => {}
        }
        let s = match &t {
            Tok::S(s) => s.clone(),
            Tok::O(o) => o.to_string(),
            _ => String::new(),
        };
        self.fail(&format!("unexpected '{s}'"))
    }

    fn ex(&mut self, level: u32) -> Result<Ex, Bad> {
        let mut a = self.atom()?;
        while self.p < self.t.len() && matches!(self.t[self.p], Tok::O(_)) && prec(&self.t[self.p]) >= level {
            let Tok::O(o) = self.t[self.p] else { unreachable!() };
            let pl = prec(&self.t[self.p]);
            self.p += 1;
            a = Ex::Bin(o, Box::new(a), Box::new(self.ex(pl + 1)?));
        }
        Ok(a)
    }
}

/// Parse one expression.
pub(crate) fn parse_expr(t: &[Tok], wh: &str) -> R<Ex> {
    let mut p = Px { t, p: 0, wh, msg: None };
    let r = p.ex(1).and_then(|e| if p.p != t.len() { p.fail("trailing tokens") } else { Ok(e) });
    r.map_err(|_| MeansError(p.msg.unwrap_or_default()))
}

fn split_args(t: &[Tok]) -> Vec<&[Tok]> {
    let (mut parts, mut d, mut start) = (Vec::new(), 0i64, 0);
    for (i, x) in t.iter().enumerate() {
        if is_op(x, "(") || is_op(x, "[") {
            d += 1;
        }
        if is_op(x, ")") || is_op(x, "]") {
            d -= 1;
        }
        if is_op(x, ",") && d == 0 {
            parts.push(&t[start..i]);
            start = i + 1;
        }
    }
    parts.push(&t[start..]);
    parts
}

fn parse_stmt(t: &[Tok], wh: &str) -> R<St> {
    let n = t.len();
    if n > 0 && is_word(&t[0], "trap") {
        return match t.get(1) {
            Some(Tok::S(s)) if n == 2 => Ok(St::Trap(s.clone())),
            _ => err(format!("{wh}: trap \"why\"")),
        };
    }
    if n > 2 && is_word(&t[0], "store") && is_op(&t[1], "(") && is_op(&t[n - 1], ")") {
        let a = split_args(&t[2..n - 1]);
        if a.len() != 3 {
            return err(format!("{wh}: store(n, address, value)"));
        }
        return Ok(St::Store(parse_expr(a[0], wh)?, parse_expr(a[1], wh)?, parse_expr(a[2], wh)?));
    }
    if n >= 3 && word(&t[0]).is_some() && is_op(&t[1], "=") {
        return Ok(St::Set(word(&t[0]).unwrap().into(), parse_expr(&t[2..], wh)?));
    }
    if n >= 5 && word(&t[0]).is_some() && is_op(&t[1], "[") {
        if let Some(j) = t.iter().position(|x| is_op(x, "=")) {
            if is_op(&t[j - 1], "]") {
                let i = if j >= 3 { parse_expr(&t[2..j - 1], wh)? } else { parse_expr(&[], wh)? };
                return Ok(St::SetF(word(&t[0]).unwrap().into(), i, parse_expr(&t[j + 1..], wh)?));
            }
        }
    }
    err(format!("{wh}: not a meaning statement: {}", text(t)))
}

type Line = (Vec<Tok>, String);

fn line_is(l: &Line, w: &str) -> bool {
    l.0.len() == 1 && is_word(&l.0[0], w)
}

/// Statements from line `i` up to `else` or `end` into `body`; returns that line's index.
fn parse_block(lines: &[Line], mut i: usize, where_end: &str, body: &mut Vec<St>) -> R<usize> {
    loop {
        if i >= lines.len() {
            return err(format!("{where_end}: means without end"));
        }
        let (t, wh) = &lines[i];
        if line_is(&lines[i], "end") || line_is(&lines[i], "else") {
            return Ok(i);
        }
        if is_word(&t[0], "if") {
            let c = parse_expr(&t[1..], wh)?;
            let (mut th, mut el) = (Vec::new(), Vec::new());
            i = parse_block(lines, i + 1, where_end, &mut th)?;
            if line_is(&lines[i], "else") {
                i = parse_block(lines, i + 1, where_end, &mut el)?;
            }
            body.push(St::If(c, th, el));
        } else {
            body.push(parse_stmt(t, wh)?);
        }
        i += 1;
    }
}

// ------------------------------------------------------------------ SPEC 5 patterns

/// A pattern item: a literal token, or a capture with an optional register class.
#[derive(Clone, Debug)]
pub(crate) enum Pat {
    Lit(Tok),
    Cap(String, Option<String>),
}

fn pattern(t: &[Tok]) -> Vec<Pat> {
    let mut p = vec![Pat::Lit(t[0].clone())];
    let mut i = 1;
    while i < t.len() {
        match &t[i] {
            Tok::W(x) => {
                if i + 2 < t.len() && is_op(&t[i + 1], ":") {
                    if let Tok::W(c) = &t[i + 2] {
                        p.push(Pat::Cap(x.clone(), Some(c.clone())));
                        i += 3;
                        continue;
                    }
                }
                p.push(Pat::Cap(x.clone(), None));
            }
            Tok::S(s) => p.push(Pat::Lit(Tok::W(s.clone()))),
            x => p.push(Pat::Lit(x.clone())),
        }
        i += 1;
    }
    p
}

fn head_key(t: &Tok) -> String {
    match t {
        Tok::N(v) => v.to_string(),
        Tok::W(s) | Tok::S(s) => s.clone(),
        Tok::O(o) => o.to_string(),
    }
}

// ------------------------------------------------------------------ libraries

/// A meaning: its pattern, body and `FILE:LINE`.
#[derive(Clone, Debug)]
pub(crate) struct Meaning {
    pat: Vec<Pat>,
    body: Vec<St>,
    pub(crate) wh: String,
}

struct Rule {
    file: String,
    pat: Vec<Pat>,
    wh: String,
    meaning: Option<Meaning>,
}

/// What a pattern matched: the statement's tokens and the captures (name, lo, hi).
pub(crate) struct Found {
    t: Vec<Tok>,
    caps: Vec<(String, usize, usize)>,
}

/// From a block opener at `i`, the index of its matching `end` (if/rule nesting).
fn skip(lines: &[Line], mut i: usize) -> usize {
    let mut d = 1;
    while d > 0 {
        i += 1;
        if i >= lines.len() {
            return lines.len() - 1;
        }
        let t = &lines[i].0;
        let arrow = t.iter().any(|x| is_op(x, "=>"));
        if is_word(&t[0], "if") || (is_word(&t[0], "rule") && !arrow) {
            d += 1;
        } else if line_is(&lines[i], "end") {
            d -= 1;
        }
    }
    i
}

/// `os.path.normpath`, as means.c spells it.
pub(crate) fn normpath(p: &str) -> String {
    let ab = p.starts_with('/');
    let mut parts: Vec<&str> = Vec::new();
    for x in p.split('/') {
        if x.is_empty() || x == "." {
            continue;
        }
        if x == ".." {
            if parts.last().is_some_and(|l| *l != "..") {
                parts.pop();
            } else if !ab {
                parts.push(x);
            }
        } else {
            parts.push(x);
        }
    }
    let s = format!("{}{}", if ab { "/" } else { "" }, parts.join("/"));
    if s.is_empty() {
        ".".into()
    } else {
        s
    }
}

/// Register names, constants, state declarations, rules and meanings of a set of libraries.
pub(crate) struct Lib {
    regs: HashMap<String, (String, u64)>,
    lets: HashMap<String, u64>,
    rules: Vec<Rule>,
    standalone: Vec<Meaning>,
    /// File name -> (count, zero register).
    pub(crate) files: Ordered<(u64, Option<u64>)>,
    /// Scalar name -> bits.
    pub(crate) scalars: Ordered<u64>,
    slices: HashMap<String, (String, i128, i128, String)>,
    seen: HashSet<String>,
    by_head: HashMap<String, Vec<usize>>,
    stand_head: HashMap<String, Vec<usize>>,
}

impl Lib {
    /// Read the libraries at `paths`, includes followed.
    pub(crate) fn new(paths: &[String]) -> R<Lib> {
        let mut l = Lib {
            regs: HashMap::new(),
            lets: HashMap::new(),
            rules: Vec::new(),
            standalone: Vec::new(),
            files: Ordered::default(),
            scalars: Ordered::default(),
            slices: HashMap::new(),
            seen: HashSet::new(),
            by_head: HashMap::new(),
            stand_head: HashMap::new(),
        };
        for p in paths {
            l.load(p)?;
        }
        for (i, r) in l.rules.iter().enumerate() {
            let Pat::Lit(h) = &r.pat[0] else { unreachable!() };
            l.by_head.entry(head_key(h)).or_default().push(i);
        }
        for (i, m) in l.standalone.iter().enumerate() {
            let Pat::Lit(h) = &m.pat[0] else { unreachable!() };
            l.stand_head.entry(head_key(h)).or_default().push(i);
        }
        Ok(l)
    }

    // ---- reading

    fn konst(&self, e: &Ex) -> Option<u64> {
        match e {
            Ex::K(v) => Some(*v),
            Ex::V(n) => match self.regs.get(n) {
                Some(r) => Some(r.1),
                None => self.lets.get(n).copied(),
            },
            Ex::Un(o, a) => Some(unop(o, self.konst(a)?)),
            Ex::Bin(o, a, b) => {
                let (a, b) = (self.konst(a)?, self.konst(b)?);
                binop(o, a, b).ok().flatten()
            }
            _ => None,
        }
    }

    fn let_(&mut self, t: &[Tok], wh: &str) {
        let n = t.len();
        if n >= 6 && is_op(&t[2], ":") && word(&t[3]).is_some() && is_op(&t[4], "=") {
            if let Ok(e) = parse_expr(&t[5..], wh) {
                if let (Some(v), Some(k)) = (self.konst(&e), key_text(&t[1])) {
                    self.regs.insert(k, (word(&t[3]).unwrap().into(), v));
                }
            }
        } else if n >= 4 && is_op(&t[2], "=") {
            if let Ok(e) = parse_expr(&t[3..], wh) {
                if let (Some(v), Some(k)) = (self.konst(&e), key_text(&t[1])) {
                    self.lets.insert(k, v);
                }
            }
        }
    }

    fn state(&mut self, t0: &[Tok], wh: &str) -> R<()> {
        let t = &t0[1..];
        let n = t.len();
        if is_word(&t0[0], "slice") {
            if n == 10
                && is_op(&t[1], "=")
                && is_op(&t[3], "[")
                && num_tok(&t[4]).is_some()
                && is_op(&t[5], ":")
                && num_tok(&t[6]).is_some()
                && is_op(&t[7], "]")
                && is_word(&t[8], "write")
                && matches!(word(&t[9]), Some("zext" | "merge" | "sext"))
                && word(&t[0]).is_some()
                && word(&t[2]).is_some()
            {
                let (lo, hi) = (num_tok(&t[4]).unwrap() as i128, num_tok(&t[6]).unwrap() as i128);
                self.slices.insert(
                    word(&t[0]).unwrap().into(),
                    (word(&t[2]).unwrap().into(), lo, hi - lo, word(&t[9]).unwrap().into()),
                );
                return Ok(());
            }
            return err(format!("{wh}: slice CLASS = FILE[LO:HI] write zext|merge|sext"));
        }
        if (n == 4 || n == 6)
            && word(&t[0]).is_some()
            && is_op(&t[1], "[")
            && num_tok(&t[2]).is_some()
            && is_op(&t[3], "]")
            && (n == 4 || (is_word(&t[4], "zero") && num_tok(&t[5]).is_some()))
        {
            let z = if n == 6 { num_tok(&t[5]) } else { None };
            self.files.insert(word(&t[0]).unwrap(), (num_tok(&t[2]).unwrap(), z));
            return Ok(());
        }
        let mut ok = n >= 3 && num_tok(&t[n - 1]).is_some() && is_op(&t[n - 2], ":");
        if ok {
            for (i, x) in t[..n - 2].iter().enumerate() {
                ok = if i % 2 == 0 { word(x).is_some() } else { is_op(x, ",") };
                if !ok {
                    break;
                }
            }
        }
        if ok && (n - 2) % 2 == 1 {
            let bits = num_tok(&t[n - 1]).unwrap();
            for x in t[..n - 2].iter().step_by(2) {
                self.scalars.insert(word(x).unwrap(), bits);
            }
            return Ok(());
        }
        err(format!("{wh}: state FILE[N] [zero K]  or  state NAME, ... : BITS"))
    }

    fn means(&mut self, lines: &[Line], mut i: usize, last: Option<usize>) -> R<usize> {
        let (t, wh) = &lines[i];
        if let Some(k) = t.iter().position(|x| is_op(x, "=>")) {
            let pat = pattern(if k > 1 { &t[1..k] } else { &t[k..k + 1] });
            let mut body = Vec::new();
            if k == t.len() - 1 {
                i = parse_block(lines, i + 1, wh, &mut body)?;
            } else {
                body.push(parse_stmt(&t[k + 1..], wh)?);
            }
            self.standalone.push(Meaning { pat, body, wh: wh.clone() });
            return Ok(i);
        }
        let Some(last) = last else {
            return err(format!("{wh}: an attached meaning must follow its rule (or write means PATTERN => ...)"));
        };
        let mut body = Vec::new();
        if t.len() == 1 {
            i = parse_block(lines, i + 1, wh, &mut body)?;
        } else {
            body.push(parse_stmt(&t[1..], wh)?);
        }
        let r = &mut self.rules[last];
        if r.meaning.is_some() {
            return err(format!("{wh}: rule {} already has a meaning", r.wh));
        }
        r.meaning = Some(Meaning { pat: r.pat.clone(), body, wh: wh.clone() });
        Ok(i)
    }

    fn load(&mut self, path0: &str) -> R<()> {
        let ip = normpath(path0);
        if self.seen.contains(&ip) {
            return Ok(());
        }
        self.seen.insert(ip.clone());
        let Ok(bytes) = std::fs::read(&ip) else {
            return err(format!("{ip}: cannot open"));
        };
        // latin-1, universal newlines, as Python's open() reads it
        let src: String = bytes.iter().map(|&b| b as char).collect();
        let src = src.replace("\r\n", "\n").replace('\r', "\n");
        let mut lines: Vec<Line> = Vec::new();
        for (no, line) in src.split('\n').enumerate() {
            let wh = format!("{ip}:{}", no + 1);
            let t = lex(line, &wh)?;
            if !t.is_empty() {
                lines.push((t, wh));
            }
        }
        let (mut i, mut last): (usize, Option<usize>) = (0, None);
        while i < lines.len() {
            let t = &lines[i].0;
            let h = &t[0];
            if is_op(h, "@") {
                i += 1;
                continue;
            }
            let label = t.len() == 2 && is_op(&t[1], ":");
            let arrow = t.iter().position(|x| is_op(x, "=>"));
            if is_word(h, "include") && t.len() == 2 && matches!(t[1], Tok::S(_)) {
                let Tok::S(inc) = &t[1] else { unreachable!() };
                let mut inc = inc.clone();
                if !inc.starts_with('/') {
                    if let Some(d) = ip.rfind('/').filter(|&d| d > 0) {
                        inc = format!("{}/{}", &ip[..d], inc);
                    }
                }
                self.load(&inc)?;
                last = None;
            } else if is_word(h, "let") && t.len() >= 4 {
                let (t, wh) = lines[i].clone();
                self.let_(&t, &wh);
                last = None;
            } else if (is_word(h, "state") || is_word(h, "slice")) && !label {
                let (t, wh) = lines[i].clone();
                self.state(&t, &wh)?;
            } else if is_word(h, "means") && !label {
                i = self.means(&lines, i, last)?;
                last = None;
            } else if is_word(h, "rule") {
                if t.len() == 1 {
                    i = skip(&lines, i);
                    last = None;
                } else {
                    let a = arrow.unwrap_or(t.len());
                    if a > 1 {
                        let wh = lines[i].1.clone();
                        self.rules.push(Rule { file: ip.clone(), pat: pattern(&t[1..a]), wh, meaning: None });
                        last = Some(self.rules.len() - 1);
                    } else {
                        last = None;
                    }
                    if arrow.is_none() {
                        i = skip(&lines, i);
                    }
                }
            } else {
                last = None;
            }
            i += 1;
        }
        Ok(())
    }

    // ---- finding

    fn match_pat(&self, pat: &[Pat], t: &[Tok]) -> Option<Found> {
        if pat.len() > 32 {
            return None;
        }
        let mut caps = Vec::new();
        if self.go(pat, t, 0, 0, &mut caps) {
            Some(Found { t: t.to_vec(), caps })
        } else {
            None
        }
    }

    fn go(&self, pat: &[Pat], t: &[Tok], pi: usize, ti: usize, caps: &mut Vec<(String, usize, usize)>) -> bool {
        let nt = t.len();
        if pi == pat.len() {
            return ti == nt;
        }
        match &pat[pi] {
            Pat::Lit(k) => ti < nt && t[ti] == *k && self.go(pat, t, pi + 1, ti + 1, caps),
            Pat::Cap(name, Some(cls)) => {
                if let Some(Tok::W(w)) = t.get(ti) {
                    if self.regs.get(w).is_some_and(|r| r.0 == *cls) {
                        caps.push((name.clone(), ti, ti + 1));
                        if self.go(pat, t, pi + 1, ti + 1, caps) {
                            return true;
                        }
                        caps.pop();
                    }
                }
                false
            }
            Pat::Cap(name, None) => {
                let mut d = 0i64;
                for e in ti..nt {
                    let x = &t[e];
                    if is_op(x, "(") || is_op(x, "[") {
                        d += 1;
                    }
                    if is_op(x, ")") || is_op(x, "]") {
                        d -= 1;
                    }
                    if d < 0 || (is_op(x, ",") && d == 0) {
                        return false;
                    }
                    if d == 0 {
                        caps.push((name.clone(), ti, e + 1));
                        if self.go(pat, t, pi + 1, e + 1, caps) {
                            return true;
                        }
                        caps.pop();
                    }
                }
                false
            }
        }
    }

    /// The meaning of a statement as written and what it matched, or None (fm_find).
    pub(crate) fn find(&self, stmt: &str, portable: bool) -> Option<(&Meaning, Found)> {
        let t = lex(stmt, "?").ok()?;
        let Some(Tok::W(h)) = t.first() else { return None };
        let none = Vec::new();
        let bs = self.stand_head.get(h).unwrap_or(&none);
        let br = self.by_head.get(h).unwrap_or(&none);
        if portable {
            for &j in bs.iter().rev() {
                if let Some(f) = self.match_pat(&self.standalone[j].pat, &t) {
                    return Some((&self.standalone[j], f));
                }
            }
            for &j in br.iter().rev() {
                let r = &self.rules[j];
                if let Some(f) = self.match_pat(&r.pat, &t) {
                    let base = r.file.rsplit('/').next().unwrap_or("");
                    if let Some(m) = &r.meaning {
                        if base.starts_with("lira-") {
                            return Some((m, f));
                        }
                    }
                }
            }
            return None;
        }
        for &j in br.iter().rev() {
            let r = &self.rules[j];
            if let Some(f) = self.match_pat(&r.pat, &t) {
                if let Some(m) = &r.meaning {
                    return Some((m, f));
                }
                break;
            }
        }
        for &j in bs.iter().rev() {
            if let Some(f) = self.match_pat(&self.standalone[j].pat, &t) {
                return Some((&self.standalone[j], f));
            }
        }
        None
    }

    /// The meaning with captures and names resolved and constants folded (fm_bind). `labels`:
    /// (name, value) in order, the first of a name counting; `$` is the statement's address.
    pub(crate) fn bind(&self, m: &Meaning, f: &Found, labels: &[(&str, u64)]) -> R<Vec<St>> {
        let mut b = Binder { l: self, m, f, labels, temps: Vec::new(), capx: HashMap::new() };
        let mut out = Vec::new();
        b.stmts(&m.body, &mut out)?;
        Ok(ends_at_trap(out))
    }
}

/// `bits` ones (all of them from 64 up).
pub(crate) fn ones(bits: i128) -> u64 {
    if bits >= 64 {
        M
    } else if bits <= 0 {
        0
    } else {
        (1u64 << bits) - 1
    }
}

struct Binder<'a> {
    l: &'a Lib,
    m: &'a Meaning,
    f: &'a Found,
    labels: &'a [(&'a str, u64)],
    temps: Vec<String>,
    capx: HashMap<usize, Ex>,
}

impl Binder<'_> {
    fn label(&self, n: &str) -> Option<u64> {
        self.labels.iter().find(|x| x.0 == n).map(|x| x.1)
    }

    fn cap_index(&self, n: &str) -> Option<usize> {
        self.f.caps.iter().rposition(|c| c.0 == n)
    }

    fn reg_of(&self, name: &str) -> R<Ex> {
        let (cls, v) = &self.l.regs[name];
        if let Some((f, lo, bits, mode)) = self.l.slices.get(cls) {
            return Ok(Ex::Reg(Reg { file: f.clone(), idx: *v, lo: *lo, bits: *bits, mode: mode.clone() }));
        }
        if !self.l.files.contains(cls) {
            return err(format!("no state for register class {cls} (write `state {cls}[N]`)"));
        }
        Ok(Ex::Reg(Reg { file: cls.clone(), idx: *v, lo: 0, bits: 64, mode: "zext".into() }))
    }

    fn name_free(&self, e: &Ex) -> R<Ex> {
        Ok(match e {
            Ex::V(n) => {
                if self.l.regs.contains_key(n) {
                    return self.reg_of(n);
                }
                if let Some(v) = self.label(n) {
                    return Ok(Ex::K(v));
                }
                if let Some(v) = self.l.lets.get(n) {
                    return Ok(Ex::K(*v));
                }
                return err(format!("{}: unknown name {} in operand", self.m.wh, n));
            }
            Ex::Un(o, a) => Ex::Un(o, Box::new(self.name_free(a)?)),
            Ex::Bin(o, a, b) => Ex::Bin(o, Box::new(self.name_free(a)?), Box::new(self.name_free(b)?)),
            Ex::Call(f, a) => Ex::Call(f.clone(), a.iter().map(|x| self.name_free(x)).collect::<R<_>>()?),
            _ => e.clone(),
        })
    }

    fn capture(&mut self, ci: usize) -> R<Ex> {
        if let Some(x) = self.capx.get(&ci) {
            return Ok(x.clone());
        }
        let (_, lo, hi) = self.f.caps[ci];
        let t = &self.f.t;
        let x = match &t[lo] {
            Tok::W(w) if hi - lo == 1 && self.l.regs.contains_key(w) => self.reg_of(w)?,
            _ => self.name_free(&parse_expr(&t[lo..hi], &self.m.wh)?)?,
        };
        self.capx.insert(ci, x.clone());
        Ok(x)
    }

    fn zero_reg(&self, r: &Reg) -> bool {
        matches!(self.l.files.get(&r.file), Some((_, Some(z))) if *z == r.idx)
    }

    fn fold(&self, e: Ex) -> R<Ex> {
        Ok(match e {
            Ex::Reg(r) if self.zero_reg(&r) => Ex::K(0),
            Ex::Un(o, a) if matches!(*a, Ex::K(_)) => {
                let Ex::K(v) = *a else { unreachable!() };
                Ex::K(unop(o, v))
            }
            Ex::Bin(o, a, b) if matches!((&*a, &*b), (Ex::K(_), Ex::K(_))) => {
                let (Ex::K(x), Ex::K(y)) = (*a, *b) else { unreachable!() };
                if (o == "/" || o == "%") && y == 0 {
                    Ex::Undef
                } else {
                    Ex::K(binop(o, x, y)?.unwrap_or(0))
                }
            }
            Ex::Call(f, a) if f != "load" && a.iter().all(|x| matches!(x, Ex::K(_))) => {
                let v: Vec<u64> = a.iter().map(|x| if let Ex::K(v) = x { *v } else { 0 }).collect();
                match call(&f, &v)? {
                    None => Ex::Undef,
                    Some(v) => Ex::K(v),
                }
            }
            e => e,
        })
    }

    fn fix(&self, e: Ex) -> R<Ex> {
        match e {
            Ex::Reg(_) => self.fold(e),
            Ex::Un(o, a) => {
                let a = self.fix(*a)?;
                self.fold(Ex::Un(o, Box::new(a)))
            }
            Ex::Bin(o, a, b) => {
                let a = self.fix(*a)?;
                let b = self.fix(*b)?;
                self.fold(Ex::Bin(o, Box::new(a), Box::new(b)))
            }
            Ex::Call(f, a) => {
                let a = a.into_iter().map(|x| self.fix(x)).collect::<R<Vec<_>>>()?;
                self.fold(Ex::Call(f, a))
            }
            e => Ok(e),
        }
    }

    fn expr(&mut self, e: &Ex) -> R<Ex> {
        match e {
            Ex::K(_) => Ok(e.clone()),
            Ex::V(n) => {
                if self.temps.contains(n) {
                    return Ok(Ex::Tmp(n.clone()));
                }
                if let Some(ci) = self.cap_index(n) {
                    return self.capture(ci);
                }
                if n == "pc" {
                    return Ok(Ex::Pc);
                }
                if n == "pc.next" {
                    return Ok(Ex::Pcn);
                }
                if self.l.scalars.contains(n) {
                    return Ok(Ex::St(n.clone()));
                }
                if self.l.regs.contains_key(n) {
                    return self.reg_of(n);
                }
                if let Some(v) = self.label(n) {
                    return Ok(Ex::K(v));
                }
                if let Some(v) = self.l.lets.get(n) {
                    return Ok(Ex::K(*v));
                }
                err(format!("{}: unknown name {}", self.m.wh, n))
            }
            Ex::File(f, ie) => {
                let r = self.filereg(f, ie)?;
                self.fold(r)
            }
            Ex::Un(o, a) => {
                let a = self.expr(a)?;
                self.fold(Ex::Un(o, Box::new(a)))
            }
            Ex::Bin(o, a, b) => {
                let a = self.expr(a)?;
                let b = self.expr(b)?;
                self.fold(Ex::Bin(o, Box::new(a), Box::new(b)))
            }
            Ex::Call(f, a) => {
                if f == "undefined" {
                    return Ok(Ex::Undef);
                }
                if f == "idx" {
                    let ci = match &a[..] {
                        [Ex::V(n)] => self.cap_index(n),
                        _ => None,
                    };
                    let Some(ci) = ci else {
                        return err(format!("{}: idx takes a register operand", self.m.wh));
                    };
                    return match self.capture(ci)? {
                        Ex::Reg(r) => Ok(Ex::K(r.idx)),
                        _ => {
                            let Ex::V(n) = &a[0] else { unreachable!() };
                            err(format!("{}: idx({}): not a register", self.m.wh, n))
                        }
                    };
                }
                if f == "fexc" {
                    return match &a[..] {
                        [Ex::Call(g, xs)] if ieee754::arity(g) >= 0 => {
                            let xs = xs.iter().map(|x| self.expr(x)).collect::<R<Vec<_>>>()?;
                            self.fold(Ex::Call(format!("fexc.{g}"), xs))
                        }
                        _ => err(format!("{}: fexc takes one floating-point operation", self.m.wh)),
                    };
                }
                let xs = a.iter().map(|x| self.expr(x)).collect::<R<Vec<_>>>()?;
                self.fold(Ex::Call(f.clone(), xs))
            }
            _ => err("bad expression"),
        }
    }

    fn filereg(&mut self, f: &str, ie: &Ex) -> R<Ex> {
        let Some(&(count, _)) = self.l.files.get(f) else {
            return err(format!("{}: {}[...]: no state file {}", self.m.wh, f, f));
        };
        let i = self.expr(ie)?;
        match self.fix(i)? {
            Ex::K(i) if i < count => Ok(Ex::Reg(Reg { file: f.into(), idx: i, lo: 0, bits: 64, mode: "zext".into() })),
            _ => err(format!("{}: {}[...]: the index must be a constant register number", self.m.wh, f)),
        }
    }

    fn wreg(&self, r: Reg, v: Ex) -> St {
        if self.zero_reg(&r) {
            return St::WTmp(".discard".into(), v);
        }
        St::WReg(r, v)
    }

    fn val(&mut self, e: &Ex) -> R<Ex> {
        let x = self.expr(e)?;
        self.fix(x)
    }

    fn stmts(&mut self, body: &[St], out: &mut Vec<St>) -> R<()> {
        for st in body {
            match st {
                St::Trap(_) => out.push(st.clone()),
                St::Store(n, a, v) => {
                    let n = self.val(n)?;
                    let a = self.val(a)?;
                    let v = self.val(v)?;
                    out.push(St::Store(n, a, v));
                }
                St::SetF(f, i, e) => {
                    let Ex::Reg(r) = self.filereg(f, i)? else { unreachable!() };
                    let v = self.val(e)?;
                    out.push(self.wreg(r, v));
                }
                St::If(c, th, el) => {
                    let c = self.val(c)?;
                    if let Ex::K(k) = c {
                        self.stmts(if k != 0 { th } else { el }, out)?;
                    } else {
                        let (mut t, mut e) = (Vec::new(), Vec::new());
                        self.stmts(th, &mut t)?;
                        self.stmts(el, &mut e)?;
                        out.push(St::If(c, t, e));
                    }
                }
                St::Set(n, e) => {
                    let v = self.val(e)?;
                    let ci = self.cap_index(n);
                    if n == "pc" {
                        out.push(St::WPc(v));
                    } else if let Some(ci) = ci {
                        match self.capture(ci)? {
                            Ex::Reg(r) => out.push(self.wreg(r, v)),
                            _ => {
                                return err(format!(
                                    "{}: cannot write operand {}: it is not a register",
                                    self.m.wh, n
                                ))
                            }
                        }
                    } else if self.l.scalars.contains(n) {
                        out.push(St::WSt(n.clone(), v));
                    } else if self.l.regs.contains_key(n) {
                        let Ex::Reg(r) = self.reg_of(n)? else { unreachable!() };
                        out.push(self.wreg(r, v));
                    } else {
                        if !self.temps.contains(n) {
                            if self.temps.len() == 256 {
                                return err("too many temporaries");
                            }
                            self.temps.push(n.clone());
                        }
                        out.push(St::WTmp(n.clone(), v));
                    }
                }
                _ => return err("bad statement"),
            }
        }
        Ok(())
    }
}

fn traps(body: &[St]) -> bool {
    body.iter().any(|x| match x {
        St::Trap(_) => true,
        St::If(_, a, b) => traps(a) || traps(b),
        _ => false,
    })
}

/// Nothing runs after a trap: statements after an `if` that traps move into both arms.
fn ends_at_trap(b: Vec<St>) -> Vec<St> {
    let mut out = Vec::new();
    for (j, x) in b.iter().enumerate() {
        if let St::Trap(_) = x {
            out.push(x.clone());
            return out;
        }
        if let St::If(c, th, el) = x {
            if j + 1 < b.len() && traps(std::slice::from_ref(x)) {
                let rest = &b[j + 1..];
                let t: Vec<St> = th.iter().chain(rest).cloned().collect();
                let e: Vec<St> = el.iter().chain(rest).cloned().collect();
                out.push(St::If(c.clone(), ends_at_trap(t), ends_at_trap(e)));
                return out;
            }
        }
        out.push(x.clone());
    }
    out
}

// ------------------------------------------------------------------ Python notation (fm_ir_repr)

fn rstr(v: &str) -> String {
    let q = if v.contains('\'') && !v.contains('"') { '"' } else { '\'' };
    let mut s = String::from(q);
    for c in v.chars() {
        if c == '\\' {
            s.push_str("\\\\");
        } else if c == q {
            s.push('\\');
            s.push(c);
        } else {
            s.push(c);
        }
    }
    s.push(q);
    s
}

fn rx(x: &Ex) -> String {
    match x {
        Ex::K(v) => format!("('k', {v})"),
        Ex::Reg(r) => format!("('reg', {}, {}, {}, {}, {})", rstr(&r.file), r.idx, r.lo, r.bits, rstr(&r.mode)),
        Ex::St(n) => format!("('st', {})", rstr(n)),
        Ex::Tmp(n) => format!("('tmp', {})", rstr(n)),
        Ex::V(n) => format!("('v', {})", rstr(n)),
        Ex::Pc => "('pc',)".into(),
        Ex::Pcn => "('pcn',)".into(),
        Ex::Undef => "('undef',)".into(),
        Ex::File(f, e) => format!("('file', {}, {})", rstr(f), rx(e)),
        Ex::Un(o, a) => format!("('un', {}, {})", rstr(o), rx(a)),
        Ex::Bin(o, a, b) => format!("('bin', {}, {}, {})", rstr(o), rx(a), rx(b)),
        Ex::Call(f, a) => format!("('call', {}, [{}])", rstr(f), a.iter().map(rx).collect::<Vec<_>>().join(", ")),
    }
}

fn rs(s: &St) -> String {
    match s {
        St::Trap(w) => format!("('trap', {})", rstr(w)),
        St::Store(n, a, v) => format!("('store', {}, {}, {})", rx(n), rx(a), rx(v)),
        St::WReg(r, e) => format!(
            "('wreg', {}, {}, {}, {}, {}, {})",
            rstr(&r.file),
            r.idx,
            r.lo,
            r.bits,
            rstr(&r.mode),
            rx(e)
        ),
        St::WSt(n, e) => format!("('wst', {}, {})", rstr(n), rx(e)),
        St::WTmp(n, e) => format!("('wtmp', {}, {})", rstr(n), rx(e)),
        St::Set(n, e) => format!("('set', {}, {})", rstr(n), rx(e)),
        St::WPc(e) => format!("('wpc', {})", rx(e)),
        St::SetF(f, i, e) => format!("('setf', {}, {}, {})", rstr(f), rx(i), rx(e)),
        St::If(c, a, b) => format!("('if', {}, {}, {})", rx(c), ir_repr(a), ir_repr(b)),
    }
}

/// The IR in Python literal notation.
pub(crate) fn ir_repr(body: &[St]) -> String {
    format!("[{}]", body.iter().map(rs).collect::<Vec<_>>().join(", "))
}

// ------------------------------------------------------------------ concrete operations (means.c)

/// A unary operator on a constant.
pub(crate) fn unop(o: &str, a: u64) -> u64 {
    match o {
        "-" => a.wrapping_neg(),
        "~" => !a,
        _ => (a == 0) as u64,
    }
}

/// A binary operator on constants; `None`: undefined (a zero divisor).
pub(crate) fn binop(o: &str, a: u64, b: u64) -> R<Option<u64>> {
    let (x, y) = (a as i64, b as i64);
    Ok(Some(match o {
        "+" => a.wrapping_add(b),
        "-" => a.wrapping_sub(b),
        "*" => a.wrapping_mul(b),
        "&" => a & b,
        "|" => a | b,
        "^" => a ^ b,
        "/" | "%" => {
            if b == 0 {
                return Ok(None);
            }
            let mut q = x.unsigned_abs() / y.unsigned_abs();
            if (x < 0) != (y < 0) {
                q = q.wrapping_neg();
            }
            if o == "/" {
                q
            } else {
                a.wrapping_sub(q.wrapping_mul(b))
            }
        }
        "<<" => {
            if b < 64 {
                a << b
            } else {
                0
            }
        }
        ">>" => (x >> b.min(63)) as u64,
        "<" => (x < y) as u64,
        "<=" => (x <= y) as u64,
        ">" => (x > y) as u64,
        ">=" => (x >= y) as u64,
        "==" => (a == b) as u64,
        "!=" => (a != b) as u64,
        _ => return err(format!("bad operator {o}")),
    }))
}

fn decode_bit_masks(n: u64, immr: u64, imms: u64) -> R<Option<u64>> {
    let combined = ((n as u128) << 6) | (!imms & 0x3F) as u128;
    if combined == 0 {
        return Ok(None);
    }
    let length = 127 - combined.leading_zeros() as i64;
    if length < 1 {
        return Ok(None);
    }
    if length > 6 {
        return err(format!("decodebitmasks: N {n}"));
    }
    let levels = (1u64 << length) - 1;
    let (s, r) = (imms & levels, immr & levels);
    if s == levels {
        return Ok(None);
    }
    let esize = 1u64 << length;
    let emask = ones(esize as i128) as u128;
    let mut welem: u128 = if s + 1 >= 64 { M as u128 } else { (1u128 << (s + 1)) - 1 };
    if r != 0 {
        welem = ((welem >> r) | (welem << (esize - r))) & emask;
    }
    let mut o: u128 = 0;
    let mut k = 0;
    while k < 64 {
        o |= welem << k;
        k += esize;
    }
    Ok(Some(o as u64))
}

/// A builtin on constants (fm_call): the value, `None` for undefined; an error on a bad width
/// or name.
pub(crate) fn call(f: &str, a: &[u64]) -> R<Option<u64>> {
    let sg = |v: u64| v as i64 as i128;
    Ok(Some(match f {
        "sext" => {
            let (w, mut x) = (a[0], a[1]);
            if !(1..=64).contains(&w) {
                return err(format!("sext width {w}"));
            }
            if w < 64 {
                x &= (1u64 << w) - 1;
                if x >> (w - 1) != 0 {
                    x = x.wrapping_sub(1u64 << w);
                }
            }
            x
        }
        "zext" => {
            let w = a[0];
            if w > 64 {
                return err(format!("zext width {w}"));
            }
            if w == 64 {
                a[1]
            } else {
                a[1] & ((1u64 << w) - 1)
            }
        }
        "ult" => (a[0] < a[1]) as u64,
        "ule" => (a[0] <= a[1]) as u64,
        "lshr" => {
            if a[1] < 64 {
                a[0] >> a[1]
            } else {
                0
            }
        }
        "udiv" | "urem" => {
            if a[1] == 0 {
                return Ok(None);
            }
            if f == "udiv" {
                a[0] / a[1]
            } else {
                a[0] % a[1]
            }
        }
        "mulhu" => ((a[0] as u128 * a[1] as u128) >> 64) as u64,
        "mulh" => ((sg(a[0]) * sg(a[1])) >> 64) as u64,
        "mulhsu" => ((sg(a[0]) * a[1] as i128) >> 64) as u64,
        "udiv128" | "urem128" | "sdiv128" | "srem128" => {
            let num = ((a[0] as u128) << 64) | a[1] as u128;
            let d = a[2];
            if d == 0 {
                return Ok(None);
            }
            let div = f.as_bytes()[1] == b'd';
            if f.starts_with('s') {
                let n = num as i128;
                let sd = d as i64;
                let (nm, dm) = (n.unsigned_abs(), sd.unsigned_abs() as u128);
                let (mut q, mut r) = ((nm / dm) as u64, (nm % dm) as u64);
                if (n < 0) != (sd < 0) {
                    q = q.wrapping_neg();
                }
                if n < 0 {
                    r = r.wrapping_neg();
                }
                if div {
                    q
                } else {
                    r
                }
            } else if div {
                (num / d as u128) as u64
            } else {
                (num % d as u128) as u64
            }
        }
        "clz" => a[0].leading_zeros() as u64,
        "ctz" => a[0].trailing_zeros() as u64,
        "cpop" => a[0].count_ones() as u64,
        "crc32" => {
            let (poly, mut acc, v, nb) = (a[0], a[1] & 0xFFFF_FFFF, a[2], a[3]);
            if nb > 1 << 20 {
                return err(format!("crc32: {nb} bytes"));
            }
            for k in 0..8 * nb {
                acc ^= if k < 64 { (v >> k) & 1 } else { 0 };
                acc = (acc >> 1) ^ if acc & 1 != 0 { poly } else { 0 };
            }
            acc
        }
        "fits" => {
            let (w, v) = (a[0], sg(a[1]));
            if w == 0 {
                return err("fits width 0");
            }
            if w >= 64 {
                1
            } else {
                let lim = 1i128 << (w - 1);
                (-lim <= v && v < lim) as u64
            }
        }
        "decodebitmasks" => return decode_bit_masks(a[0], a[1], a[2]),
        "clmul" | "clmulh" | "clmulr" => {
            let mut x: u128 = 0;
            for i in 0..64 {
                if (a[1] >> i) & 1 != 0 {
                    x ^= (a[0] as u128) << i;
                }
            }
            match f {
                "clmul" => x as u64,
                "clmulh" => (x >> 64) as u64,
                _ => (x >> 63) as u64,
            }
        }
        _ => {
            if let Some(g) = f.strip_prefix("fexc.") {
                return ieee754::call(g, true, a).map(Some);
            }
            if ieee754::arity(f) >= 0 {
                return ieee754::call(f, false, a).map(Some);
            }
            return err(f);
        }
    }))
}
