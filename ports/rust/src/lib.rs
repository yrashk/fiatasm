//! Fiat engine in Rust: a port of `seed/fiat0.c` (SPEC.md sections 1-6, 10.2 and 12).
//!
//! Layer: port L0 (tokens), L1 (model) and L2 (execution), see `docs/PORTS.md`.
//! Invariants: output is byte-identical to `build/fiat0`; every value is a wrapping `i64`;
//! no hash-map iteration order reaches output. Function names follow `fiat0.c` so the two
//! can be read side by side. Rules, shapes and nodes live in arenas indexed by id; file
//! access goes through `Ctx::read`, so embedders can serve virtual files.

use std::cell::RefCell;
use std::collections::HashMap as StdHashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::rc::Rc;

pub mod built;
pub mod codegen;
pub mod genrun;
mod model;
pub use model::{dump_model, render, rule_id};

/// A fast multiplicative hasher for the symbol and ghost tables. Only lookups
/// go through it; nothing iterates these maps in an order that reaches output.
#[derive(Default)]
struct FastHasher(u64);
impl Hasher for FastHasher {
    fn finish(&self) -> u64 {
        self.0
    }
    fn write(&mut self, b: &[u8]) {
        for c in b.chunks(8) {
            let mut w = [0u8; 8];
            w[..c.len()].copy_from_slice(c);
            self.write_u64(u64::from_le_bytes(w));
        }
    }
    fn write_u64(&mut self, x: u64) {
        self.0 = (self.0.rotate_left(5) ^ x).wrapping_mul(0x51_7c_c1_b7_27_22_0a_95);
    }
    fn write_usize(&mut self, x: usize) {
        self.write_u64(x as u64);
    }
    fn write_i64(&mut self, x: i64) {
        self.write_u64(x as u64);
    }
}
type HashMap<K, V> = StdHashMap<K, V, BuildHasherDefault<FastHasher>>;

pub type SymId = usize;
pub type NodeId = usize;
pub type RuleId = usize;
pub type ShapeId = usize;
pub type Bytes = Rc<[u8]>;
pub type Where = (Option<Bytes>, i64);
/// Serves a file's contents by path, or `None` if it cannot be read.
pub type Reader = Box<dyn Fn(&[u8]) -> Option<Vec<u8>>>;

/// A token. `Id(sym, rewritten)`: rewritten is true for a local name already given its scope.
#[derive(Clone, Debug)]
pub enum Tok {
    Num(i64),
    Str(Bytes),
    Id(SymId, bool),
    Op(&'static str),
    Pos(i64),
    Grp(Rc<[Tok]>),
}

pub const UNK: u8 = 0;
pub const INT: u8 = 1;
pub const BYTES: u8 = 2;

/// A value: unknown, an integer with kind k (0 number, 1 position) and class, or a byte string.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Val {
    pub st: u8,
    pub k: i64,
    pub v: i64,
    pub b: Option<Bytes>,
    pub cls: Option<SymId>,
}

fn int(v: i64, k: i64) -> Val {
    Val { st: INT, k, v, b: None, cls: None }
}
fn bytes_val(b: Bytes) -> Val {
    Val { st: BYTES, k: 0, v: b.len() as i64, b: Some(b), cls: None }
}

#[derive(Default)]
pub struct Sym {
    pub name: Vec<u8>,
    pub val: Val,
    pub old: Val,
    pub round: i64,
    pub rules: Option<RuleId>,
    pub over: Option<RuleId>,
    pub rround: i64,
    pub ghost: bool,
    pub capd: bool,
    pub gval: Val,
    pub glast: Val,
    pub ground: i64,
    pub gflow: i64,
    pub floor: i64,
    pub ubytes: Option<Bytes>,
}

#[derive(Clone)]
pub struct Pat {
    pub lit: bool,
    pub t: Tok,
    pub cap: SymId,
    pub cls: Option<SymId>,
}

pub struct Arm {
    pub guard: Rc<[Tok]>,
    pub body: Rc<[NodeId]>,
}

pub struct Rule {
    pub pat: Rc<[Pat]>,
    pub arms: Rc<[Arm]>,
    pub older: Option<RuleId>,
    pub over: bool,
    pub w: Where,
    /// Its attached meaning (SPEC 15), an index into `World::meanings`; never runs.
    pub means: Option<usize>,
}

/// A meaning (SPEC 15): what a statement does, for tools; the engine never runs it.
/// `pat` is the pattern of a standalone meaning, `None` when attached to its rule;
/// `lines` are the token lines of its body, nested if/else/end included.
pub struct Meaning {
    pub pat: Option<Vec<Pat>>,
    pub lines: Vec<Rc<[Tok]>>,
    pub w: Where,
}

/// What load records for tools besides the program, in load order.
pub enum Extra {
    /// A `state` or `slice` declaration: its keyword, the tokens after it, where.
    Decl(SymId, Rc<[Tok]>, Where),
    /// A standalone or unattached meaning, an index into `World::meanings`.
    Means(usize),
}

pub struct Not {
    pub has: Option<SymId>,
    pub pat: Vec<Pat>,
}

pub struct SLine {
    pub many: Option<SymId>,
    pub lo: i64,
    pub hi: i64,
    pub nots: Vec<Not>,
    pub pat: Vec<Pat>,
}

pub struct Shape {
    pub l: Rc<[SLine]>,
    pub guard: Rc<[Tok]>,
    pub body: Rc<[NodeId]>,
    pub older: Option<ShapeId>,
    pub w: Where,
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Kind {
    Stmt,
    If,
    Rule(RuleId),
    Shape(ShapeId),
}

pub struct Node {
    pub k: Kind,
    pub t: Rc<[Tok]>,
    pub a: Rc<[NodeId]>,
    pub b: Rc<[NodeId]>,
    pub w: Where,
}

pub type Caps = Option<Rc<Cap>>;
pub struct Cap {
    pub name: SymId,
    pub t: Rc<[Tok]>,
    pub items: Option<Rc<[Item]>>,
    pub next: Caps,
}

#[derive(Clone)]
pub struct Item {
    pub n: NodeId,
    pub caps: Caps,
    pub hasd: bool,
    pub d: i64,
    pub path: Rc<str>,
}

fn lookup(mut c: &Caps, s: SymId) -> Option<Rc<Cap>> {
    while let Some(x) = c {
        if x.name == s {
            return Some(x.clone());
        }
        c = &x.next;
    }
    None
}
fn bind(c: &Caps, s: SymId, t: Rc<[Tok]>, items: Option<Rc<[Item]>>) -> Caps {
    Some(Rc::new(Cap { name: s, t, items, next: c.clone() }))
}

#[derive(Default)]
struct G {
    v: Val,
    last: Val,
    round: i64,
}

/// A fatal error: fiat0 prints `fiat: MESSAGE` and exits 1.
pub struct Die(pub Vec<u8>);

/// How a build failed.
#[derive(Debug)]
pub enum Error {
    /// Diagnostics, one `path:line: message` per entry.
    Diagnostics(Vec<Vec<u8>>),
    /// A fatal error.
    Fatal(Vec<u8>),
}

fn die(w: &Where, m: &str) -> ! {
    let mut s = Vec::new();
    if let Some(f) = &w.0 {
        s.extend_from_slice(f);
        s.extend_from_slice(format!(":{}: ", w.1).as_bytes());
    }
    s.extend_from_slice(m.as_bytes());
    std::panic::panic_any(Die(s))
}

/// What a world shares with the units it loads: arguments, source overlays and the file device.
pub struct Ctx {
    pub args: Vec<Vec<u8>>,
    pub src_overs: Vec<Vec<u8>>,
    pub loading_overlay: bool,
    pub read: Reader,
}

pub fn read_file(p: &[u8]) -> Option<Vec<u8>> {
    use std::os::unix::ffi::OsStrExt;
    std::fs::read(std::ffi::OsStr::from_bytes(p)).ok()
}

struct Kw {
    end: SymId, else_: SymId, if_: SymId, rule: SymId, let_: SymId, emit: SymId, fill: SymId, org: SymId,
    assert: SymId, ghost: SymId, next: SymId, include: SymId, with: SymId, use_: SymId, as_: SymId,
    bytes: SymId, known: SymId, has: SymId, last: SymId, fits: SymId, len: SymId, file: SymId, arg: SymId,
    means: SymId, state: SymId, slice: SymId,
}

const TWO: [&str; 7] = ["=>", "<<", ">>", "==", "!=", "<=", ">="];
const ONE: &str = "-+*/%&|^~!<>=()[],:$@#{}?";

fn op_str(s: &[u8]) -> &'static str {
    for o in TWO {
        if o.as_bytes() == s {
            return o;
        }
    }
    if s == [0] {
        return "\0";
    }
    let i = ONE.as_bytes().iter().position(|&c| c == s[0]).unwrap();
    &ONE[i..i + 1]
}
fn idc(c: u8) -> bool {
    c.is_ascii_alphanumeric() || c == b'_' || c == b'.'
}
fn hexv(c: u8) -> u32 {
    (c as char).to_digit(16).unwrap_or(99)
}
fn is_op(t: &Tok, o: &str) -> bool {
    matches!(t, Tok::Op(x) if *x == o)
}
fn edge(t: &Tok) -> bool {
    matches!(t, Tok::Op(",") | Tok::Op("[") | Tok::Op("]"))
}
fn same_t(a: &[Tok], b: &[Tok], exclude: Option<&str>) -> bool {
    if a.len() != b.len() {
        return false;
    }
    for (x, y) in a.iter().zip(b) {
        let ok = match (x, y) {
            (Tok::Num(p), Tok::Num(q)) | (Tok::Pos(p), Tok::Pos(q)) => p == q,
            (Tok::Id(p, _), Tok::Id(q, _)) => p == q,
            (Tok::Op(p), Tok::Op(q)) => p == q && Some(*p) != exclude,
            (Tok::Str(p), Tok::Str(q)) => p == q,
            (Tok::Grp(p), Tok::Grp(q)) => same_t(p, q, exclude),
            _ => false,
        };
        if !ok {
            return false;
        }
    }
    true
}

pub struct World {
    pub ctx: Rc<RefCell<Ctx>>,
    pub syms: Vec<Sym>,
    tab: HashMap<Vec<u8>, SymId>,
    kw: Kw,
    lines: Vec<(Rc<[Tok]>, Where)>,
    pub nodes: Vec<Node>,
    pub rules: Vec<Rule>,
    pub shapes: Vec<Shape>,
    pub meanings: Vec<Meaning>,
    /// State, slice and standalone or unattached meanings, in load order.
    pub extras: Vec<Extra>,
    /// Index of a rule header line in `lines` -> its attached meaning; cleared with `lines`.
    meant: HashMap<usize, usize>,
    files: HashMap<Vec<u8>, Option<Bytes>>,
    gtab: HashMap<(SymId, i64), G>,
    pub out: Vec<u8>,
    pub errs: Vec<Vec<u8>>,
    at: Where,
    round: i64,
    changed: bool,
    moved: bool,
    ndecreed: i64,
    flow: i64,
    last_ndecreed: i64,
    pos: i64,
    org: i64,
    has_org: bool,
    shapes_head: Option<ShapeId>,
    overshapes: Option<ShapeId>,
    /// Instantiated lines of the items a window is fitting, by index; nothing runs inside a window.
    lc: Vec<(u64, Option<Rc<[Tok]>>)>,
    lgen: u64,
    scope: SymId,
    cell: usize,
    count: i64,
    dyn_: Rc<str>,
    under: Option<RuleId>,
}

struct Ex<'a> {
    t: &'a [Tok],
    p: usize,
}

impl World {
    pub fn new(ctx: Rc<RefCell<Ctx>>) -> World {
        let mut syms = Vec::new();
        let mut tab = HashMap::default();
        let mut sy = |s: &str| -> SymId {
            syms.push(Sym { name: s.as_bytes().to_vec(), ..Default::default() });
            tab.insert(s.as_bytes().to_vec(), syms.len() - 1);
            syms.len() - 1
        };
        let kw = Kw {
            end: sy("end"), else_: sy("else"), if_: sy("if"), rule: sy("rule"), let_: sy("let"), emit: sy("emit"),
            fill: sy("fill"), org: sy("org"), assert: sy("assert"), ghost: sy("ghost"), next: sy("next"),
            include: sy("include"), with: sy("with"), use_: sy("use"), as_: sy("as"), bytes: sy("bytes"),
            known: sy("known"), has: sy("has"), last: sy("last"), fits: sy("fits"), len: sy("len"), file: sy("file"),
            arg: sy("arg"), means: sy("means"), state: sy("state"), slice: sy("slice"),
        };
        let scope = sy("");
        World {
            ctx, syms, tab, kw, lines: Vec::new(), nodes: Vec::new(), rules: Vec::new(), shapes: Vec::new(),
            meanings: Vec::new(), extras: Vec::new(), meant: HashMap::default(),
            files: HashMap::default(), gtab: HashMap::default(), out: Vec::new(), errs: Vec::new(), at: (None, 0),
            round: 0, changed: false, moved: false, ndecreed: 0, flow: 0, last_ndecreed: 0, pos: 0, org: 0,
            has_org: false, shapes_head: None, overshapes: None, lc: Vec::new(), lgen: 0, scope, cell: 0, count: 0, dyn_: Rc::from(""),
            under: None,
        }
    }

    pub fn sy(&mut self, s: &[u8]) -> SymId {
        if let Some(&i) = self.tab.get(s) {
            return i;
        }
        self.syms.push(Sym { name: s.to_vec(), ..Default::default() });
        self.tab.insert(s.to_vec(), self.syms.len() - 1);
        self.syms.len() - 1
    }

    fn many(&self, s: SymId) -> bool {
        let n = &self.syms[s].name;
        n.len() > 3 && n.ends_with(b"...")
    }
    fn is_id(&self, t: &Tok, s: SymId) -> bool {
        matches!(t, Tok::Id(x, _) if *x == s)
    }
    fn err(&mut self, m: &[u8]) {
        let mut s = Vec::new();
        if let Some(f) = &self.at.0 {
            s.extend_from_slice(f);
        }
        s.extend_from_slice(format!(":{}: ", self.at.1).as_bytes());
        s.extend_from_slice(m);
        self.errs.push(s);
    }
    fn errs(&mut self, m: &str) {
        self.err(m.as_bytes())
    }

    // ------------------------------------------------------------------ source (L0)
    pub fn lex(&mut self, s: &[u8], w: &Where) -> Vec<Tok> {
        let mut o = Vec::new();
        let (mut i, e) = (0, s.len());
        while i < e {
            let c = s[i];
            if c == b' ' || c == b'\t' || c == b'\r' {
                i += 1;
                continue;
            }
            if c == b';' {
                break;
            }
            if c.is_ascii_digit() {
                let (mut base, mut d) = (10u32, i);
                if c == b'0' && i + 2 < e && s[i + 1] | 32 == b'x' && (hexv(s[i + 2]) < 16 || s[i + 2] == b'_') {
                    base = 16;
                    d = i + 2;
                } else if c == b'0' && i + 2 < e && s[i + 1] | 32 == b'b' && matches!(s[i + 2], b'0' | b'1' | b'_') {
                    base = 2;
                    d = i + 2;
                }
                let mut v: u64 = 0;
                while d < e && (s[d] == b'_' || hexv(s[d]) < base) {
                    if s[d] != b'_' {
                        v = v.wrapping_mul(base as u64).wrapping_add(hexv(s[d]) as u64);
                    }
                    d += 1;
                }
                o.push(Tok::Num(v as i64));
                i = d;
            } else if idc(c) {
                let b = i;
                while i < e && idc(s[i]) {
                    i += 1;
                }
                o.push(Tok::Id(self.sy(&s[b..i]), false));
            } else if c == b'"' {
                let j = match s[i + 1..].iter().position(|&x| x == b'"') {
                    Some(j) => i + 1 + j,
                    None => die(w, "bad character '\"'"),
                };
                o.push(Tok::Str(Rc::from(&s[i + 1..j])));
                i = j + 1;
            } else if c == b'\'' && i + 2 < e && s[i + 1] != b'\'' && s[i + 2] == b'\'' {
                o.push(Tok::Num(s[i + 1] as i64));
                i += 3;
            } else {
                let mut l = 0;
                if i + 1 < e && TWO.iter().any(|t| t.as_bytes() == &s[i..i + 2]) {
                    l = 2;
                } else if c == 0 || ONE.as_bytes().contains(&c) {
                    l = 1;
                }
                if l == 0 {
                    die(w, "bad character");
                }
                o.push(Tok::Op(op_str(&s[i..i + l])));
                i += l;
            }
        }
        o
    }

    fn resolve(base: &[u8], rel: &[u8]) -> Vec<u8> {
        match base.iter().rposition(|&c| c == b'/') {
            Some(sl) if !rel.starts_with(b"/") => [&base[..=sl], rel].concat(),
            _ => rel.to_vec(),
        }
    }

    pub fn load(&mut self, path: &[u8], depth: i32) {
        let d = (self.ctx.borrow().read)(path);
        let d = match d {
            Some(d) => d,
            None => die(&(None, 0), &format!("cannot read {}", String::from_utf8_lossy(path))),
        };
        let own: Bytes = Rc::from(path);
        if depth > 64 {
            die(&(Some(own), 1), "include cycle");
        }
        self.sy(path);
        let (mut md, mut line) = (0i64, 0i64);
        let kw = (self.kw.if_, self.kw.end, self.kw.means, self.kw.state, self.kw.slice, self.kw.include, self.kw.use_, self.kw.as_);
        // Meanings (SPEC 15) never run, but are kept for tools: last is the index in `lines`
        // of the rule header an attached meaning would follow, rd the depth of its block.
        let (mut last, mut rd, mut m): (Option<usize>, i64, usize) = (None, 0, 0);
        for raw in d.split(|&c| c == b'\n') {
            line += 1;
            let w: Where = (Some(own.clone()), line);
            let t: Rc<[Tok]> = Rc::from(self.lex(raw, &w));
            if t.is_empty() {
                continue;
            }
            let h = if let Tok::Id(s, _) = t[0] { Some(s) } else { None };
            if md != 0 {
                md += self.is_id(&t[0], kw.0) as i64 - self.is_id(&t[0], kw.1) as i64;
                if md != 0 {
                    self.meanings[m].lines.push(t);
                }
                continue;
            }
            if (h == Some(kw.2) || h == Some(kw.3) || h == Some(kw.4)) && !(t.len() == 2 && is_op(&t[1], ":")) {
                md = (h == Some(kw.2) && (t.len() == 1 || is_op(&t[t.len() - 1], "=>"))) as i64;
                if h != Some(kw.2) {
                    self.extras.push(Extra::Decl(h.unwrap(), Rc::from(&t[1..]), w));
                    continue;
                }
                let mut mn = Meaning { pat: None, lines: Vec::new(), w: w.clone() };
                m = self.meanings.len();
                if let Some(a) = t.iter().position(|x| is_op(x, "=>")) {
                    if a + 1 < t.len() {
                        mn.lines.push(Rc::from(&t[a + 1..]));
                    }
                    // fiat0 skips meanings unread: a malformed pattern is dropped, no error
                    if a > 1 && matches!(t[1], Tok::Id(..)) {
                        mn.pat = Some(self.pattern(&t[1..a], &w));
                        self.extras.push(Extra::Means(m));
                    }
                } else {
                    if t.len() > 1 {
                        mn.lines.push(Rc::from(&t[1..]));
                    }
                    match last {
                        Some(l) if !self.meant.contains_key(&l) => {
                            self.meant.insert(l, m);
                        }
                        _ => self.extras.push(Extra::Means(m)), // follows no rule, or a rule that has one
                    }
                }
                self.meanings.push(mn);
                last = None;
                continue;
            }
            if is_op(&t[0], "@") {
                if t.len() < 2 || !matches!(t[1], Tok::Id(..)) {
                    die(&w, "an annotation is @word ...");
                }
                continue;
            }
            let arrow = t.iter().any(|x| is_op(x, "=>"));
            if rd != 0 {
                if h == Some(kw.0) || (h == Some(self.kw.rule) && !arrow) {
                    rd += 1;
                } else if h == Some(kw.1) {
                    rd -= 1;
                }
            } else if h == Some(self.kw.rule) && t.len() > 1 {
                // A rule line is never an include or use: it is pushed at this index below.
                last = Some(self.lines.len());
                rd = !arrow as i64;
            } else {
                last = None;
            }
            if h == Some(kw.5) {
                match (t.len(), &t[1..]) {
                    (2, [Tok::Str(s)]) => {
                        let p = Self::resolve(path, s);
                        self.load(&p, depth + 1);
                    }
                    _ => die(&w, "include \"path\""),
                }
                continue;
            }
            if h == Some(kw.6) && t.len() >= 2 {
                if let Tok::Str(s) = &t[1] {
                    let p = Self::resolve(path, s);
                    match (t.len(), &t[2..]) {
                        (4, [a, Tok::Id(nm, _)]) if self.is_id(a, kw.7) => {
                            let nm = *nm;
                            self.load_unit(&p, nm, depth + 1, &w)
                        }
                        _ => die(&w, "use \"path\" as NAME"),
                    }
                    continue;
                }
            }
            self.lines.push((t, w));
        }
        if md != 0 {
            die(&(Some(own), line), "means without end");
        }
    }

    // ------------------------------------------------------------------ blocks (L1)
    fn add(&mut self, v: &mut Vec<NodeId>, n: Node) {
        if n.k == Kind::Stmt && n.t.len() > 1 && self.is_id(&n.t[0], self.kw.ghost) {
            if let Tok::Id(s, _) = n.t[1] {
                if !self.syms[s].capd {
                    self.syms[s].ghost = true;
                }
            }
        }
        self.nodes.push(n);
        v.push(self.nodes.len() - 1);
    }

    fn stmt(t: &[Tok], w: &Where) -> Node {
        Node { k: Kind::Stmt, t: Rc::from(t), a: Rc::from([]), b: Rc::from([]), w: w.clone() }
    }

    fn pattern(&mut self, t: &[Tok], w: &Where) -> Vec<Pat> {
        if t.is_empty() || !matches!(t[0], Tok::Id(..)) {
            die(w, "a rule begins with a word");
        }
        let mut p = vec![Pat { lit: true, t: t[0].clone(), cap: 0, cls: None }];
        let mut i = 1;
        while i < t.len() {
            match &t[i] {
                Tok::Id(s, _) => {
                    let mut q = Pat { lit: false, t: t[i].clone(), cap: *s, cls: None };
                    if i + 2 < t.len() && is_op(&t[i + 1], ":") {
                        if let Tok::Id(c, _) = t[i + 2] {
                            q.cls = Some(c);
                            i += 2;
                        }
                    }
                    p.push(q);
                }
                Tok::Str(s) => {
                    let s = s.clone();
                    let id = self.sy(&s);
                    p.push(Pat { lit: true, t: Tok::Id(id, false), cap: 0, cls: None });
                }
                x => p.push(Pat { lit: true, t: x.clone(), cap: 0, cls: None }),
            }
            i += 1;
        }
        p
    }

    fn capmark(&mut self, p: &[Pat], many: Option<SymId>, on: bool) {
        for q in p {
            if !q.lit {
                self.syms[q.cap].capd = on;
            }
        }
        if let Some(m) = many {
            self.syms[m].capd = on;
        }
    }
    fn at_end(&self, p: usize) -> bool {
        p < self.lines.len() && self.lines[p].0.len() == 1 && self.is_id(&self.lines[p].0[0], self.kw.end)
    }
    fn begins_id(&self, p: usize, s: SymId) -> bool {
        p < self.lines.len() && self.is_id(&self.lines[p].0[0], s)
    }
    fn begins_op(&self, p: usize, o: &str) -> bool {
        p < self.lines.len() && is_op(&self.lines[p].0[0], o)
    }

    pub fn parse(&mut self, out: &mut Vec<NodeId>, mut p: usize, inner: bool) -> usize {
        while p < self.lines.len() {
            let (t, w) = self.lines[p].clone();
            let h = &t[0];
            if inner && (self.is_id(h, self.kw.end) || self.is_id(h, self.kw.else_) || is_op(h, "|")) {
                return p;
            }
            if !inner && !self.ctx.borrow().loading_overlay && self.is_id(h, self.kw.with) {
                match (t.len(), &t[1..]) {
                    (2, [Tok::Str(s)]) => {
                        let f = Self::resolve(w.0.as_deref().unwrap_or(b""), s);
                        self.ctx.borrow_mut().src_overs.push(f);
                    }
                    _ => die(&w, "with \"path\""),
                }
                p += 1;
                continue;
            }
            if self.is_id(h, self.kw.if_) {
                let (mut a, mut b) = (Vec::new(), Vec::new());
                p = self.parse(&mut a, p + 1, true);
                if self.begins_id(p, self.kw.else_) {
                    p = self.parse(&mut b, p + 1, true);
                }
                if !self.at_end(p) {
                    die(&w, "block has no end");
                }
                p += 1;
                let n = Node { k: Kind::If, t: Rc::from(&t[1..]), a: Rc::from(a), b: Rc::from(b), w };
                self.add(out, n);
            } else if self.is_id(h, self.kw.rule) {
                if t.len() == 1 {
                    p = self.parse_shape(out, p, &w);
                    continue;
                }
                let p0 = p;
                let a = t.iter().position(|x| is_op(x, "=>"));
                let pat;
                let mut arms = Vec::new();
                if let Some(a) = a {
                    pat = self.pattern(&t[1..a], &w);
                    self.capmark(&pat, None, true);
                    let mut body = Vec::new();
                    self.add(&mut body, Self::stmt(&t[a + 1..], &w));
                    arms.push(Arm { guard: Rc::from([]), body: Rc::from(body) });
                    p += 1;
                } else {
                    pat = self.pattern(&t[1..], &w);
                    p += 1;
                    self.capmark(&pat, None, true);
                    if !self.begins_op(p, "|") {
                        let mut body = Vec::new();
                        p = self.parse(&mut body, p, true);
                        arms.push(Arm { guard: Rc::from([]), body: Rc::from(body) });
                    } else {
                        while self.begins_op(p, "|") {
                            let (x, xw) = self.lines[p].clone();
                            let mut body = Vec::new();
                            let guard;
                            if let Some(b) = x.iter().position(|y| is_op(y, "=>")) {
                                guard = Rc::from(&x[1..b]);
                                self.add(&mut body, Self::stmt(&x[b + 1..], &xw));
                                p += 1;
                            } else {
                                guard = Rc::from(&x[1..]);
                                p = self.parse(&mut body, p + 1, true);
                            }
                            arms.push(Arm { guard, body: Rc::from(body) });
                        }
                    }
                    if !self.at_end(p) {
                        die(&w, "block has no end");
                    }
                    p += 1;
                }
                self.capmark(&pat, None, false);
                let means = self.meant.get(&p0).copied();
                self.rules.push(Rule { pat: Rc::from(pat), arms: Rc::from(arms), older: None, over: false, w: w.clone(), means });
                let r = self.rules.len() - 1;
                let n = Node { k: Kind::Rule(r), t: Rc::from([]), a: Rc::from([]), b: Rc::from([]), w };
                self.add(out, n);
            } else if self.is_id(h, self.kw.end) || self.is_id(h, self.kw.else_) {
                die(&w, if self.is_id(h, self.kw.end) { "stray end" } else { "stray else" });
            } else {
                self.add(out, Self::stmt(&t, &w));
                p += 1;
            }
        }
        p
    }

    fn parse_shape(&mut self, out: &mut Vec<NodeId>, p: usize, w: &Where) -> usize {
        let mut q = p + 1;
        while q < self.lines.len() && !self.begins_op(q, "=>") {
            q += 1;
        }
        if q == self.lines.len() {
            die(w, "shape has no =>");
        }
        let mut l: Vec<SLine> = Vec::new();
        for i in p + 1..q {
            let (x, xw) = self.lines[i].clone();
            let mut sl = SLine { many: None, lo: 0, hi: 0, nots: Vec::new(), pat: Vec::new() };
            let first_many = matches!(x[0], Tok::Id(s, _) if self.many(s));
            if first_many {
                if let Tok::Id(s, _) = x[0] {
                    sl.many = Some(s);
                }
                sl.hi = -1;
                match &x[..] {
                    [_, Tok::Num(lo), Tok::Op(","), Tok::Num(hi)] if *lo >= 0 && lo <= hi => {
                        sl.lo = *lo;
                        sl.hi = (*hi).min(1 << 24);
                    }
                    _ if x.len() != 1 => die(&xw, "a gap is NAME... MIN, MAX"),
                    _ => {}
                }
            } else if is_op(&x[0], "!") {
                let pv_ok = matches!(l.last(), Some(pv) if pv.many.is_some() && pv.hi >= 0);
                if !pv_ok {
                    die(&xw, "! follows a gap");
                }
                let mut nq = Not { has: None, pat: Vec::new() };
                match &x[..] {
                    [_, Tok::Id(h, _), Tok::Id(s, _)] if *h == self.kw.has => nq.has = Some(*s),
                    [_, Tok::Id(s, _), c @ Tok::Op(":")] => {
                        nq.pat = vec![
                            Pat { lit: false, t: x[1].clone(), cap: *s, cls: None },
                            Pat { lit: true, t: c.clone(), cap: 0, cls: None },
                        ]
                    }
                    _ => nq.pat = self.pattern(&x[1..], &xw),
                }
                l.last_mut().unwrap().nots.insert(0, nq);
                continue;
            } else if let [Tok::Id(s, _), c @ Tok::Op(":")] = &x[..] {
                sl.pat = vec![
                    Pat { lit: false, t: x[0].clone(), cap: *s, cls: None },
                    Pat { lit: true, t: c.clone(), cap: 0, cls: None },
                ];
            } else {
                sl.pat = self.pattern(&x, &xw);
            }
            if let Some(pv) = l.last() {
                if sl.many.is_some() && pv.many.is_some() {
                    die(&xw, "two open runs in a row");
                }
            }
            l.push(sl);
        }
        if l.is_empty() || l[0].many.is_some() || l[l.len() - 1].many.is_some() {
            die(w, "a shape begins and ends with a statement");
        }
        let g = self.lines[q].0.clone();
        let mut guard: Rc<[Tok]> = Rc::from([]);
        if g.len() > 1 {
            if !self.is_id(&g[1], self.kw.if_) {
                die(w, "expected => or => if E");
            }
            guard = Rc::from(&g[2..]);
        }
        for sl in &l {
            self.capmark(&sl.pat, sl.many, true);
        }
        let mut body = Vec::new();
        let p = self.parse(&mut body, q + 1, true);
        if !self.at_end(p) {
            die(w, "block has no end");
        }
        for sl in &l {
            self.capmark(&sl.pat, sl.many, false);
        }
        self.shapes.push(Shape { l: Rc::from(l), guard, body: Rc::from(body), older: None, w: w.clone() });
        let n = Node { k: Kind::Shape(self.shapes.len() - 1), t: Rc::from([]), a: Rc::from([]), b: Rc::from([]), w: w.clone() };
        self.add(out, n);
        p + 1
    }

    // ------------------------------------------------------------------ the world
    fn sub(&self, p: &str, n: i64) -> Rc<str> {
        let r = format!("{}.{}", p, n);
        if r.len() >= 4096 {
            die(&self.at, "rules nest too deep");
        }
        Rc::from(r)
    }

    fn decree(&mut self, s: SymId, v: i64, k: i64, cls: Option<SymId>) {
        let n = Val { st: INT, k, v, b: None, cls };
        if self.syms[s].round == self.round {
            let m = [&self.syms[s].name[..], b" decreed twice"].concat();
            self.err(&m);
            self.syms[s].val = n;
            return;
        }
        let round = self.round;
        let sym = &mut self.syms[s];
        sym.old = if sym.round == round - 1 { sym.val.clone() } else { Val::default() };
        sym.val = n;
        sym.round = round;
        self.ndecreed += 1;
    }

    fn cellof(&mut self, s: SymId, i: i64) -> &mut G {
        self.gtab.entry((s, i)).or_default()
    }
    fn greg(&self, s: SymId) -> Val {
        let y = &self.syms[s];
        if y.ground == self.round && y.gflow == self.flow { y.gval.clone() } else { Val::default() }
    }
    fn gmem(&mut self, s: SymId, i: i64) -> Val {
        let round = self.round;
        let g = self.cellof(s, i);
        if g.round == round { g.v.clone() } else { Val::default() }
    }
    fn name(&self, s: SymId) -> Val {
        let y = &self.syms[s];
        if y.ghost {
            return self.greg(s);
        }
        if y.round != 0 && y.round >= self.round - 1 { y.val.clone() } else { Val::default() }
    }

    // ------------------------------------------------------------------ expressions
    fn eval(&mut self, t: &[Tok]) -> Val {
        let mut x = Ex { t, p: 0 };
        let v = self.expr(&mut x, 1);
        if x.p != t.len() {
            self.errs("trailing tokens");
        }
        v
    }
    fn prec(t: &Tok) -> i32 {
        let s = match t {
            Tok::Op(s) => s.as_bytes(),
            _ => return 0,
        };
        let two = s.len() > 1;
        match s[0] {
            b'=' => (two && s[1] == b'=') as i32,
            b'!' => two as i32,
            b'<' | b'>' => if two && s[1] != b'=' { 5 } else { 1 },
            b'|' => 2,
            b'^' => 3,
            b'&' => 4,
            b'+' | b'-' => 6,
            b'*' | b'/' | b'%' => 7,
            _ => 0,
        }
    }
    fn peek(x: &Ex, o: &str) -> bool {
        x.p < x.t.len() && is_op(&x.t[x.p], o)
    }
    fn close(&mut self, x: &mut Ex, o: &str) {
        if !Self::peek(x, o) {
            self.errs(&format!("missing {}", o));
        }
        x.p += 1;
    }
    fn atom(&mut self, x: &mut Ex) -> Val {
        if x.p >= x.t.len() {
            self.errs("expression ends early");
            return Val::default();
        }
        let t = x.t[x.p].clone();
        x.p += 1;
        match t {
            Tok::Num(v) => int(v, 0),
            Tok::Str(s) => bytes_val(s),
            Tok::Pos(v) => int(v, 1),
            Tok::Grp(g) => self.eval(&g),
            Tok::Op("(") => {
                let a = self.expr(x, 1);
                self.close(x, ")");
                a
            }
            Tok::Op(o @ ("-" | "~" | "!")) => {
                let a = self.atom(x);
                if a.st != INT {
                    return Val::default();
                }
                int(match o { "-" => a.v.wrapping_neg(), "~" => !a.v, _ => (a.v == 0) as i64 }, 0)
            }
            Tok::Op(o) => {
                self.errs(&format!("unexpected {}", o));
                Val::default()
            }
            Tok::Id(s, _) => self.atom_id(x, s, &t),
        }
    }
    fn atom_id(&mut self, x: &mut Ex, s: SymId, t: &Tok) -> Val {
        let kw = &self.kw;
        let (known, last, bytes, fits, len, file, arg) = (kw.known, kw.last, kw.bytes, kw.fits, kw.len, kw.file, kw.arg);
        if (s == known || s == last) && Self::peek(x, "(") {
            x.p += 1;
            let nm = if x.p < x.t.len() { x.t[x.p].clone() } else { t.clone() };
            x.p += 1;
            let zero = if s == known { int(0, 0) } else { Val::default() };
            let g = match nm {
                Tok::Id(g, _) if self.syms[g].ghost => g,
                _ => {
                    while x.p < x.t.len() && !Self::peek(x, ")") {
                        x.p += 1;
                    }
                    x.p += 1;
                    return zero;
                }
            };
            let a = if Self::peek(x, "[") {
                x.p += 1;
                let i = self.expr(x, 1);
                x.p += 2;
                if i.st != INT {
                    return zero;
                }
                if s == known { self.gmem(g, i.v) } else { self.cellof(g, i.v).last.clone() }
            } else {
                x.p += 1;
                if s == known { self.greg(g) } else { self.syms[g].glast.clone() }
            };
            if s == known {
                return int((a.st != UNK) as i64, 0);
            }
            return Val { cls: None, ..a };
        }
        if s == bytes && Self::peek(x, "(") {
            x.p += 1;
            let nm = if x.p < x.t.len() { x.t[x.p].clone() } else { t.clone() };
            x.p += 1;
            self.close(x, ")");
            if let Tok::Id(u, _) = nm {
                if let Some(b) = &self.syms[u].ubytes {
                    return bytes_val(b.clone());
                }
            }
            return Val::default();
        }
        if (s == fits || s == len || s == file || s == arg) && Self::peek(x, "(") {
            x.p += 1;
            let a = self.expr(x, 1);
            let mut b = Val::default();
            if Self::peek(x, ",") {
                x.p += 1;
                b = self.expr(x, 1);
            }
            self.close(x, ")");
            if s == fits {
                if a.st != INT || b.st != INT {
                    return Val::default();
                }
                let (n, v) = (a.v, b.v);
                return int((n >= 64 || (n > 0 && v >= -(1i64 << (n - 1)) && v < (1i64 << (n - 1)))) as i64, 0);
            }
            if s == len {
                return if a.st == BYTES { int(a.v, 0) } else { Val::default() };
            }
            if s == arg {
                if a.st != INT {
                    return Val::default();
                }
                let r: Vec<u8> = {
                    let c = self.ctx.borrow();
                    if a.v >= 0 && (a.v as usize) < c.args.len() { c.args[a.v as usize].clone() } else { Vec::new() }
                };
                return bytes_val(Rc::from(r));
            }
            if a.st != BYTES {
                return Val::default();
            }
            let f = a.b.unwrap();
            self.sy(&f);
            if !self.files.contains_key(&f[..]) {
                let d = (self.ctx.borrow().read)(&f).map(Rc::from);
                self.files.insert(f.to_vec(), d);
            }
            return match self.files[&f[..]].clone() {
                Some(d) => bytes_val(d),
                None => {
                    let m = [&b"cannot read "[..], &f].concat();
                    self.err(&m);
                    Val::default()
                }
            };
        }
        let a = if self.syms[s].ghost && Self::peek(x, "[") {
            x.p += 1;
            let i = self.expr(x, 1);
            x.p += 1;
            if i.st == INT { self.gmem(s, i.v) } else { Val::default() }
        } else {
            self.name(s)
        };
        Val { cls: None, ..a }
    }

    fn binary(&mut self, op: &str, pr: i32, a: Val, b: Val) -> Val {
        if a.st != INT || b.st != INT {
            return Val::default();
        }
        let (x, y) = (a.v, b.v);
        let o = op.as_bytes();
        let c = o[0];
        if c == b'+' && a.k + b.k <= 1 {
            return int(x.wrapping_add(y), a.k + b.k);
        }
        if c == b'-' && a.k >= b.k {
            return int(x.wrapping_sub(y), a.k - b.k);
        }
        let two = o.len() > 1;
        match pr {
            1 => {
                let r = match c {
                    b'=' => x == y,
                    b'!' => x != y,
                    b'<' => if two { x <= y } else { x < y },
                    _ => if two { x >= y } else { x > y },
                };
                return int(r as i64, 0);
            }
            2 => return int(x | y, 0),
            3 => return int(x ^ y, 0),
            4 => return int(x & y, 0),
            5 => {
                if !(0..=63).contains(&y) {
                    self.errs("shift out of range");
                    return Val::default();
                }
                return int(if c == b'<' { x.wrapping_shl(y as u32) } else { x >> y }, 0);
            }
            6 => return int(if c == b'+' { x.wrapping_add(y) } else { x.wrapping_sub(y) }, 0),
            _ => {}
        }
        if c == b'*' {
            return int(x.wrapping_mul(y), 0);
        }
        if y == 0 {
            self.errs("division by zero");
            return Val::default();
        }
        if y == -1 {
            return int(if c == b'/' { x.wrapping_neg() } else { 0 }, 0);
        }
        int(if c == b'/' { x / y } else { x % y }, 0)
    }

    fn expr(&mut self, x: &mut Ex, lv: i32) -> Val {
        let mut a = self.atom(x);
        while x.p < x.t.len() {
            let t = x.t[x.p].clone();
            let p = Self::prec(&t);
            if p == 0 || p < lv {
                break;
            }
            x.p += 1;
            let b = self.expr(x, p + 1);
            if let Tok::Op(o) = t {
                a = self.binary(o, p, a, b);
            }
        }
        a
    }

    /// One comma-separated item from index i: (range, index past the comma).
    fn item(t: &[Tok], mut i: usize) -> (std::ops::Range<usize>, usize) {
        let (a, mut d) = (i, 0);
        while i < t.len() {
            match t[i] {
                Tok::Op("(") | Tok::Op("[") => d += 1,
                Tok::Op(")") | Tok::Op("]") => d -= 1,
                Tok::Op(",") if d == 0 => break,
                _ => {}
            }
            i += 1;
        }
        (a..i, i + 1)
    }

    // ------------------------------------------------------------------ patterns
    fn matches(&self, p: &[Pat], t: &[Tok], caps: Caps) -> Option<Caps> {
        if p.is_empty() {
            return if t.is_empty() { Some(caps) } else { None };
        }
        if t.is_empty() {
            return None;
        }
        let q = &p[0];
        if q.lit {
            if !same_t(&t[..1], std::slice::from_ref(&q.t), None) {
                return None;
            }
            return self.matches(&p[1..], &t[1..], caps);
        }
        if let Some(cls) = q.cls {
            let s = match t[0] {
                Tok::Id(s, _) => s,
                _ => return None,
            };
            let v = self.name(s);
            if v.st == UNK || v.cls != Some(cls) {
                return None;
            }
            return self.matches(&p[1..], &t[1..], bind(&caps, q.cap, Rc::from(&t[..1]), None));
        }
        let mut d = 0;
        for e in 0..t.len() {
            match t[e] {
                Tok::Op("(") | Tok::Op("[") => d += 1,
                Tok::Op(")") | Tok::Op("]") => {
                    if d == 0 {
                        return None;
                    }
                    d -= 1;
                }
                Tok::Op(",") if d == 0 => return None,
                _ => {}
            }
            if d == 0 {
                if let Some(r) = self.matches(&p[1..], &t[e + 1..], bind(&caps, q.cap, Rc::from(&t[..e + 1]), None)) {
                    return Some(r);
                }
            }
        }
        None
    }

    /// A statement with its captures, `$` and `.locals` put in.
    fn inst(&mut self, t: &[Tok], caps: &Caps, hasd: bool, d: i64, path: &str) -> Vec<Tok> {
        let mut o = Vec::with_capacity(t.len());
        let mut extra = false;
        for x in t {
            let y = match x {
                Tok::Id(s, _) => {
                    let c = lookup(caps, *s);
                    match c {
                        Some(c) if c.items.is_none() && !self.many(*s) => {
                            if c.t.len() == 1 {
                                c.t[0].clone()
                            } else {
                                extra = true;
                                Tok::Grp(c.t.clone())
                            }
                        }
                        _ if self.syms[*s].name.first() == Some(&b'.') => {
                            let nm = if !path.is_empty() {
                                [format!("~{}{}", self.cell, path).as_bytes(), &self.syms[*s].name].concat()
                            } else {
                                [&self.syms[self.scope].name[..], &self.syms[*s].name].concat()
                            };
                            Tok::Id(self.sy(&nm), true)
                        }
                        _ => x.clone(),
                    }
                }
                Tok::Op("$") if hasd => Tok::Pos(d),
                _ => x.clone(),
            };
            o.push(y);
        }
        if !extra {
            return o;
        }
        let n = o.len();
        let mut r = Vec::with_capacity(n);
        for i in 0..n {
            if let Tok::Grp(g) = &o[i] {
                if (i < 2 || edge(&o[i - 1])) && (i + 1 == n || edge(&o[i + 1])) {
                    r.extend(g.iter().cloned());
                    continue;
                }
            }
            r.push(o[i].clone());
        }
        r
    }

    // ------------------------------------------------------------------ execution
    fn seq(&mut self, v: &[NodeId], caps: &Caps, d: i64, path: &Rc<str>, depth: i32) {
        let it: Vec<Item> = v.iter().map(|&n| Item { n, caps: caps.clone(), hasd: true, d, path: path.clone() }).collect();
        self.run(it, depth);
    }
    fn line(&mut self, it: &Item) -> Option<Vec<Tok>> {
        let n = &self.nodes[it.n];
        if n.k != Kind::Stmt {
            return None;
        }
        let t = n.t.clone();
        Some(self.inst(&t, &it.caps, it.hasd, it.d, &it.path))
    }
    fn line_at(&mut self, it: &[Item], i: usize) -> Option<Rc<[Tok]>> {
        if i >= self.lc.len() {
            self.lc.resize(i + 1, (0, None));
        }
        if self.lc[i].0 == self.lgen {
            return self.lc[i].1.clone();
        }
        let r: Option<Rc<[Tok]>> = self.line(&it[i]).map(Rc::from);
        self.lc[i] = (self.lgen, r.clone());
        r
    }
    fn hit(&self, l: &SLine, t: Option<&[Tok]>) -> Option<Caps> {
        match t {
            Some(t) if !t.is_empty() => self.matches(&l.pat, t, None),
            _ => None,
        }
    }
    fn agree(&self, caps: &Caps, mut m: &Caps, exclude: Option<&str>) -> bool {
        while let Some(x) = m {
            if let Some(h) = lookup(caps, x.name) {
                if h.items.is_some() || !same_t(&h.t, &x.t, exclude) {
                    return false;
                }
            }
            m = &x.next;
        }
        true
    }
    fn mentions(&self, t: &[Tok], w: &[Tok]) -> bool {
        for i in 0..t.len() {
            if let Tok::Grp(g) = &t[i] {
                if self.mentions(g, w) {
                    return true;
                }
            }
            if i + w.len() <= t.len() && same_t(&t[i..i + w.len()], w, None) {
                return true;
            }
            if let (1, Tok::Id(a, _), Tok::Id(b, _)) = (w.len(), &t[i], &w[0]) {
                let (a, b) = (self.name(*a), self.name(*b));
                if a.st == INT && b.st == INT && a.cls.is_some() && a.cls == b.cls && a.v == b.v {
                    return true;
                }
            }
        }
        false
    }
    fn allowed(&mut self, s: ShapeId, caps: &Caps) -> bool {
        let lines = self.shapes[s].l.clone();
        for l in lines.iter() {
            if l.nots.is_empty() {
                continue;
            }
            let r = match lookup(caps, l.many.unwrap()) {
                Some(r) => r,
                None => continue,
            };
            for it in r.items.as_deref().unwrap_or(&[]) {
                let t = self.line(it);
                let t = t.as_deref().unwrap_or(&[]);
                for q in &l.nots {
                    if let Some(h) = q.has {
                        if let Some(c) = lookup(caps, h) {
                            if c.items.is_none() && self.mentions(t, &c.t) {
                                return false;
                            }
                        }
                    } else if !t.is_empty() {
                        if let Some(m) = self.matches(&q.pat, t, None) {
                            if self.agree(caps, &m, None) {
                                return false;
                            }
                        }
                    }
                }
            }
        }
        let g = self.shapes[s].guard.clone();
        if g.is_empty() {
            return true;
        }
        let e = self.inst(&g, caps, true, self.pos, "");
        let v = self.eval(&e);
        v.st == INT && v.v != 0
    }
    fn fit(&mut self, s: ShapeId, k: usize, it: &[Item], i: usize, caps: Caps) -> Option<(Caps, usize)> {
        let lines = self.shapes[s].l.clone();
        if k == lines.len() {
            return if self.allowed(s, &caps) { Some((caps, i)) } else { None };
        }
        let l = &lines[k];
        let n = it.len();
        match l.many {
            None => {
                if i >= n {
                    return None;
                }
                let t = self.line_at(it, i);
                let m = self.hit(l, t.as_deref())?;
                if !self.agree(&caps, &m, Some("$")) {
                    return None;
                }
                let mut caps = caps;
                let mut mm = &m;
                while let Some(x) = mm {
                    if lookup(&caps, x.name).is_none() {
                        caps = bind(&caps, x.name, x.t.clone(), None);
                    }
                    mm = &x.next;
                }
                self.fit(s, k + 1, it, i + 1, caps)
            }
            Some(many) if l.hi >= 0 => {
                let mut j = i;
                while j < n && (j as i64) <= i as i64 + l.hi {
                    if j > i && self.nodes[it[j - 1].n].k != Kind::Stmt {
                        return None;
                    }
                    if (j - i) as i64 >= l.lo {
                        let held = bind(&caps, many, Rc::from([]), Some(Rc::from(&it[i..j])));
                        if let Some(r) = self.fit(s, k + 1, it, j, held) {
                            return Some(r);
                        }
                    }
                    j += 1;
                }
                None
            }
            Some(many) => {
                let mut d = 0;
                for j in i..n {
                    let t = self.line_at(it, j);
                    if self.hit(&lines[k + 1], t.as_deref()).is_some() {
                        if d > 0 {
                            d -= 1;
                        } else {
                            let held = bind(&caps, many, Rc::from([]), Some(Rc::from(&it[i..j])));
                            if let Some(r) = self.fit(s, k + 1, it, j, held) {
                                return Some(r);
                            }
                        }
                    } else if self.hit(&lines[0], t.as_deref()).is_some() {
                        d += 1;
                    }
                }
                None
            }
        }
    }
    fn window(&mut self, it: &[Item]) -> Option<(ShapeId, Caps, usize)> {
        let s = self.overshapes.or(self.shapes_head)?;
        if it.is_empty() {
            return None;
        }
        self.lgen += 1; // a fresh window: every cached line is stale
        self.window_fit(s, it)
    }
    fn window_fit(&mut self, mut s: ShapeId, it: &[Item]) -> Option<(ShapeId, Caps, usize)> {
        let t0 = match self.line_at(it, 0) {
            Some(t) if !t.is_empty() => t,
            _ => return None,
        };
        loop {
            let l0 = &self.shapes[s].l[0];
            // a shape whose first word is not there cannot fit
            let skip = l0.many.is_none()
                && l0.pat.first().is_some_and(|p| p.lit && !same_t(&t0[..1], std::slice::from_ref(&p.t), None));
            if !skip {
                if let Some((c, used)) = self.fit(s, 0, it, 0, None) {
                    return Some((s, c, used));
                }
            }
            s = self.shapes[s].older?;
        }
    }
    fn apply_shape(&mut self, s: ShapeId, caps: &Caps, depth: i32) {
        if depth > 256 {
            die(&self.at, "rules nest too deep");
        }
        let was = self.dyn_.clone();
        let me = self.sub(&was, self.count);
        self.count += 1;
        let save = self.count;
        self.count = 0;
        self.dyn_ = me.clone();
        let body = self.shapes[s].body.clone();
        let pos = self.pos;
        self.seq(&body, caps, pos, &me, depth + 1);
        self.count = save;
        self.dyn_ = was;
    }
    fn run(&mut self, mut it: Vec<Item>, depth: i32) {
        let mut i = 0;
        while i < it.len() {
            let x = it[i].n;
            let node = &self.nodes[x];
            if node.k == Kind::Stmt && node.t.len() == 1 {
                if let Tok::Id(s, _) = node.t[0] {
                    if self.many(s) {
                        if let Some(c) = lookup(&it[i].caps, s) {
                            let items = c.items.clone().unwrap_or_else(|| Rc::from([]));
                            it.splice(i..i + 1, items.iter().cloned());
                            continue;
                        }
                    }
                }
            }
            if let Some((s, caps, used)) = self.window(&it[i..]) {
                self.apply_shape(s, &caps, depth);
                i += used;
            } else {
                let d = if it[i].hasd { it[i].d } else { self.pos };
                let (caps, path) = (it[i].caps.clone(), it[i].path.clone());
                self.exec(x, &caps, d, &path, depth);
                i += 1;
            }
        }
    }
    fn first(&self, h: SymId) -> Option<RuleId> {
        let y = &self.syms[h];
        y.over.or(if y.rround == self.round { y.rules } else { None })
    }
    fn below(&self, r: RuleId, h: SymId) -> Option<RuleId> {
        let x = &self.rules[r];
        x.older.or(if x.over && self.syms[h].rround == self.round { self.syms[h].rules } else { None })
    }
    fn apply(&mut self, t: &[Tok], depth: i32, skip: Option<RuleId>) {
        let h = match t[0] {
            Tok::Id(h, _) => h,
            _ => unreachable!(),
        };
        let mut r = self.first(h);
        if let Some(skip) = skip {
            while let Some(x) = r {
                if x == skip {
                    break;
                }
                r = self.below(x, h);
            }
            r = match r {
                Some(x) => self.below(x, h),
                None => self.first(h),
            };
        }
        let me = self.sub(&self.dyn_.clone(), self.count);
        let fl = self.sy(format!("^{}{}", self.cell, me).as_bytes());
        let f = self.syms[fl].floor;
        let (mut idx, mut hits, here) = (-1i64, 0, self.pos);
        while let Some(ri) = r {
            let pat = self.rules[ri].pat.clone();
            let caps = match self.matches(&pat, t, None) {
                Some(c) => c,
                None => {
                    r = self.below(ri, h);
                    continue;
                }
            };
            if hits == 0 {
                self.count += 1;
            }
            hits += 1;
            let arms = self.rules[ri].arms.clone();
            for m in arms.iter() {
                idx += 1;
                if idx < f {
                    continue;
                }
                if !m.guard.is_empty() {
                    let g = self.inst(&m.guard, &caps, true, here, &me);
                    let v = self.eval(&g);
                    if v.st == INT {
                        if v.v == 0 {
                            continue;
                        }
                    } else {
                        self.errs("guard: unknown value");
                    }
                }
                if idx != self.syms[fl].floor && idx != 0 {
                    self.syms[fl].floor = idx;
                    self.changed = true;
                    self.moved = true;
                }
                let (was, save, held) = (self.dyn_.clone(), self.count, self.under);
                self.count = 0;
                self.dyn_ = self.sub(&me, idx);
                self.under = Some(ri);
                let dy = self.dyn_.clone();
                self.seq(&m.body, &caps, here, &dy, depth + 1);
                self.count = save;
                self.dyn_ = was;
                self.under = held;
                return;
            }
            r = self.below(ri, h);
        }
        let m = [if hits > 0 { &b"no arm applies: "[..] } else { &b"no rule: "[..] }, &self.syms[h].name].concat();
        self.err(&m);
    }
    fn emit(&mut self, v: i64, w: i64) {
        self.out.extend_from_slice(&v.to_le_bytes()[..w as usize]);
        self.pos += w;
    }
    fn set_ghost(&mut self, t: &[Tok]) {
        let n = t.len();
        let (mut i, mut mem, mut ix) = (2usize, false, 0i64);
        if n > 2 && is_op(&t[2], "[") {
            let j = t.iter().position(|x| is_op(x, "=")).unwrap_or(n);
            mem = true;
            let e: &[Tok] = if j > 4 { &t[3..j - 1] } else { &[] };
            let v = self.eval(e);
            if v.st != INT {
                self.errs("ghost: unknown index");
                return;
            }
            ix = v.v;
            i = j;
        }
        let s = match t.get(1) {
            Some(Tok::Id(s, _)) if i < n && is_op(&t[i], "=") => *s,
            _ => {
                self.errs("ghost NAME = E, or ghost NAME[E] = E");
                return;
            }
        };
        if !self.syms[s].ghost {
            let m = [&b"ghost: "[..], &self.syms[s].name, b" is not a ghost"].concat();
            self.err(&m);
            return;
        }
        let e = &t[i + 1..];
        let mut v = Val::default();
        if !(e.len() == 1 && is_op(&e[0], "?")) {
            v = self.eval(e);
            if v.st == UNK {
                self.errs("ghost: unknown value");
            }
            if v.st == INT && e.len() == 1 {
                if let Tok::Id(x, _) = e[0] {
                    v.cls = self.name(x).cls;
                }
            }
        }
        if mem {
            let round = self.round;
            let g = self.cellof(s, ix);
            g.v = v;
            g.round = round;
        } else {
            let (round, flow) = (self.round, self.flow);
            let y = &mut self.syms[s];
            y.gval = v;
            y.ground = round;
            y.gflow = flow;
        }
    }
    fn exec(&mut self, n: NodeId, caps: &Caps, d: i64, path: &Rc<str>, depth: i32) {
        if depth > 256 {
            die(&self.at, "rules nest too deep");
        }
        let node = &self.nodes[n];
        let (k, nt) = (node.k, node.t.clone());
        if k == Kind::If {
            let (a, b) = (node.a.clone(), node.b.clone());
            let e = self.inst(&nt, caps, true, d, path);
            let mut v = self.eval(&e);
            if v.st != INT {
                self.errs("if: condition is unknown");
                v = Val::default();
            }
            self.seq(if v.v != 0 { &a } else { &b }, caps, d, path, depth);
            return;
        }
        if k != Kind::Stmt {
            die(&node.w.clone(), "rule inside a block");
        }
        let t = self.inst(&nt, caps, true, d, path);
        let (h, local) = match t.first() {
            Some(Tok::Id(h, l)) => (*h, *l),
            _ => {
                self.errs("statement begins with a word");
                return;
            }
        };
        let r = &t[1..];
        let kw = &self.kw;
        if t.len() == 2 && is_op(&t[1], ":") {
            let pos = self.pos;
            self.decree(h, pos, 1, None);
            self.flow += 1;
            if path.is_empty() && !local {
                self.scope = h;
            }
        } else if h == kw.let_ {
            let (mut cls, mut i) = (None, 2);
            if t.len() > 3 && is_op(&t[2], ":") {
                if let Tok::Id(c, _) = t[3] {
                    cls = Some(c);
                }
                i = 4;
            }
            let name = match t[1] {
                Tok::Id(s, _) if i < t.len() && is_op(&t[i], "=") => s,
                _ => {
                    self.errs("let NAME [: CLASS] = EXPR");
                    return;
                }
            };
            let a = self.eval(&t[i + 1..]);
            if a.st == BYTES {
                self.errs("a name holds a number");
            } else if a.st == UNK {
                self.errs("let: unknown value");
            } else {
                self.decree(name, a.v, a.k, cls);
            }
        } else if h == kw.emit {
            let (e, mut i) = Self::item(r, 0);
            let x = self.eval(&r[e]);
            if x.st != INT || ![1, 2, 4, 8].contains(&x.v) {
                self.errs("emit: width is 1, 2, 4 or 8");
                return;
            }
            let x = x.v;
            while i <= r.len() {
                let (e, j) = Self::item(r, i);
                i = j;
                let a = self.eval(&r[e]);
                if a.st == BYTES {
                    for &c in a.b.unwrap().iter() {
                        self.emit(c as i64, x);
                    }
                } else {
                    let mut v = a.v;
                    if a.st == UNK {
                        self.errs("emit: unknown value");
                        v = 0;
                    } else if x < 8 && (v < -(1i64 << (8 * x - 1)) || v >= 1i64 << (8 * x)) {
                        self.errs(&format!("emit: {} does not fit {} bytes", v, x));
                    }
                    self.emit(v, x);
                }
            }
        } else if h == kw.fill {
            let (e, i) = Self::item(r, 0);
            let v = self.eval(&r[e]);
            let count = if v.st != INT || v.v < 0 || v.v > 1 << 26 {
                self.errs("fill: bad count");
                0
            } else {
                v.v
            };
            let mut x = 0;
            if i <= r.len() {
                let (e, _) = Self::item(r, i);
                let b = self.eval(&r[e]);
                if b.st != INT {
                    self.errs("fill: unknown byte");
                } else {
                    x = b.v;
                }
            }
            self.pos += count;
            self.out.extend(std::iter::repeat(x as u8).take(count as usize));
        } else if h == kw.org {
            let v = self.eval(r);
            if v.st == INT {
                self.org = v.v;
                self.has_org = true;
            } else {
                self.errs("org: unknown");
            }
        } else if h == kw.assert {
            let (e, _) = Self::item(r, 0);
            let v = self.eval(&r[e]);
            if v.st != INT {
                self.errs("assert: unknown");
            } else if v.v == 0 {
                self.errs("assert failed");
            }
        } else if h == kw.ghost {
            self.set_ghost(&t);
        } else if h == kw.next && t.len() > 1 && self.under.is_some() && matches!(t[1], Tok::Id(..)) {
            let u = self.under;
            self.apply(r, depth, u);
        } else {
            self.apply(&t, depth, None);
        }
    }

    // ------------------------------------------------------------------ settling & isolated units
    pub fn settle(&mut self, top: &[NodeId], lastover: Option<ShapeId>) {
        let it: Vec<Item> = top.iter().map(|&n| Item { n, caps: None, hasd: false, d: 0, path: Rc::from("") }).collect();
        let mut quiet = 0;
        loop {
            self.round += 1;
            self.changed = self.round == 1;
            self.moved = false;
            self.ndecreed = 0;
            self.flow += 1;
            self.pos = 0;
            self.out.clear();
            self.errs.clear();
            self.scope = self.sy(b"");
            self.shapes_head = None;
            if let Some(l) = lastover {
                self.shapes[l].older = None;
            }
            let mut i = 0;
            while i < top.len() {
                let n = top[i];
                match self.nodes[n].k {
                    Kind::Rule(r) => {
                        let h = match self.rules[r].pat[0].t {
                            Tok::Id(h, _) => h,
                            _ => unreachable!(),
                        };
                        self.rules[r].older = if self.syms[h].rround == self.round { self.syms[h].rules } else { None };
                        self.syms[h].rules = Some(r);
                        self.syms[h].rround = self.round;
                        i += 1;
                        continue;
                    }
                    Kind::Shape(s) => {
                        self.shapes[s].older = self.shapes_head;
                        self.shapes_head = Some(s);
                        if let Some(l) = lastover {
                            self.shapes[l].older = self.shapes_head;
                        }
                        i += 1;
                        continue;
                    }
                    _ => {}
                }
                self.cell = i;
                self.count = 0;
                self.dyn_ = Rc::from("");
                self.under = None;
                self.has_org = false;
                self.at = self.nodes[n].w.clone();
                if let Some((s, caps, used)) = self.window(&it[i..]) {
                    self.apply_shape(s, &caps, 0);
                    i += used;
                } else {
                    let (pos, empty) = (self.pos, Rc::from(""));
                    self.exec(n, &None, pos, &empty, 0);
                    i += 1;
                }
                if self.has_org {
                    self.pos = self.org;
                }
            }
            if self.ndecreed != self.last_ndecreed {
                self.changed = true;
            }
            self.last_ndecreed = self.ndecreed;
            let round = self.round;
            for g in self.gtab.values_mut() {
                let v = if g.round == round { g.v.clone() } else { Val::default() };
                if v != g.last {
                    self.changed = true;
                }
                g.last = v;
            }
            for s in 0..self.syms.len() {
                if self.syms[s].round == round && self.syms[s].val != self.syms[s].old {
                    self.changed = true;
                } else if self.syms[s].ghost {
                    let v = self.greg(s);
                    if v != self.syms[s].glast {
                        self.changed = true;
                    }
                    self.syms[s].glast = v;
                }
            }
            if !self.changed {
                break;
            }
            quiet = if self.moved { 0 } else { quiet + 1 };
            if quiet > 64 {
                die(&(None, 0), "counterfeit: these decrees never settle");
            }
        }
    }

    fn load_unit(&mut self, path: &[u8], prefix: SymId, depth: i32, w: &Where) {
        let mut u = World::new(self.ctx.clone());
        u.load(path, depth);
        let mut top = Vec::new();
        u.parse(&mut top, 0, false);
        u.settle(&top, None);
        if !u.errs.is_empty() {
            std::panic::panic_any(Error::Diagnostics(u.errs));
        }
        self.syms[prefix].ubytes = Some(Rc::from(&u.out[..]));
        // Exports in bytewise name order (docs/MODEL.md), not symbol order (AGENTS rule 5).
        let mut ex: Vec<_> = u
            .syms
            .iter()
            .filter(|s| s.round == u.round && s.val.st == INT && !s.name.contains(&b'.') && !s.name.contains(&b'~'))
            .collect();
        ex.sort_by(|a, b| a.name.cmp(&b.name));
        for s in ex {
            let mut ts = vec![Tok::Id(self.kw.let_, false)];
            let q = [&self.syms[prefix].name[..], b".", &s.name].concat();
            ts.push(Tok::Id(self.sy(&q), false));
            if let Some(c) = s.val.cls {
                ts.push(Tok::Op(":"));
                ts.push(Tok::Id(self.sy(&u.syms[c].name), false));
            }
            ts.push(Tok::Op("="));
            ts.push(Tok::Num(s.val.v));
            self.lines.push((Rc::from(ts), w.clone()));
        }
    }
}

/// Load and parse a program and its overlays without running it. Returns the
/// world, top-level nodes, overlay nodes and the last overlay shape. Dies on error.
pub fn parse_program(
    path: &[u8],
    args: Vec<Vec<u8>>,
    overlays: Vec<Vec<u8>>,
    read: Option<Reader>,
) -> (World, Vec<NodeId>, Vec<NodeId>, Option<ShapeId>) {
    let (mut w, top, over) = load_program(path, args, overlays, read);
    let lastover = link_program(&mut w, &over);
    (w, top, over, lastover)
}

/// The model before linking: the world, top-level nodes and overlay nodes, as loading
/// gives them (what `fiat-rust --emit-code` writes and `built::program` rebuilds).
pub fn load_program(
    path: &[u8],
    args: Vec<Vec<u8>>,
    overlays: Vec<Vec<u8>>,
    read: Option<Reader>,
) -> (World, Vec<NodeId>, Vec<NodeId>) {
    let ctx = Rc::new(RefCell::new(Ctx {
        args: Vec::new(),
        src_overs: Vec::new(),
        loading_overlay: false,
        read: read.unwrap_or_else(|| Box::new(read_file)),
    }));
    let mut w = World::new(ctx.clone());
    w.load(path, 0);
    let mut top = Vec::new();
    w.parse(&mut top, 0, false);
    ctx.borrow_mut().args = args;
    ctx.borrow_mut().loading_overlay = true;
    let mut over = Vec::new();
    let files: Vec<Vec<u8>> = ctx.borrow().src_overs.iter().cloned().chain(overlays).collect();
    for p in files {
        w.lines.clear();
        w.meant.clear();
        w.load(&p, 0);
        w.parse(&mut over, 0, false);
    }
    ctx.borrow_mut().loading_overlay = false;
    (w, top, over)
}

/// Put overlay rules and shapes above the program's (SPEC 12). Returns the last overlay shape.
pub fn link_program(w: &mut World, over: &[NodeId]) -> Option<ShapeId> {
    for &n in over {
        match w.nodes[n].k {
            Kind::Rule(r) => {
                let h = match w.rules[r].pat[0].t {
                    Tok::Id(h, _) => h,
                    _ => unreachable!(),
                };
                w.rules[r].over = true;
                w.rules[r].older = w.syms[h].over;
                w.syms[h].over = Some(r);
            }
            Kind::Shape(s) => {
                w.shapes[s].older = w.overshapes;
                w.overshapes = Some(s);
            }
            _ => die(&w.nodes[n].w.clone(), "an overlay holds only rules"),
        }
    }
    let mut lastover = w.overshapes;
    while let Some(l) = lastover {
        match w.shapes[l].older {
            Some(o) => lastover = Some(o),
            None => break,
        }
    }
    lastover
}

/// Settle a linked program: the image, or its diagnostics. Dies on a fatal error.
pub fn run_program(mut w: World, top: &[NodeId], lastover: Option<ShapeId>) -> Result<Vec<u8>, Error> {
    w.settle(top, lastover);
    if !w.errs.is_empty() {
        return Err(Error::Diagnostics(std::mem::take(&mut w.errs)));
    }
    Ok(std::mem::take(&mut w.out))
}

/// Run `f`, turning a fatal error or diagnostics raised as a panic into an `Error`.
pub(crate) fn guarded<T>(f: impl FnOnce() -> Result<T, Error>) -> Result<T, Error> {
    match std::panic::catch_unwind(std::panic::AssertUnwindSafe(f)) {
        Ok(r) => r,
        Err(e) => match e.downcast::<Die>() {
            Ok(d) => Err(Error::Fatal(d.0)),
            Err(e) => match e.downcast::<Error>() {
                Ok(d) => Err(*d),
                Err(e) => std::panic::resume_unwind(e),
            },
        },
    }
}

/// Assemble the file at `path` with extra arguments and overlay files. Returns the image.
/// `read` serves file contents; `None` reads the file system.
pub fn assemble(
    path: &[u8],
    args: Vec<Vec<u8>>,
    overlays: Vec<Vec<u8>>,
    read: Option<Reader>,
) -> Result<Vec<u8>, Error> {
    guarded(|| {
        let (w, top, _, lastover) = parse_program(path, args, overlays, read);
        run_program(w, &top, lastover)
    })
}
