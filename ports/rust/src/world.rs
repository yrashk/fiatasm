//! The world: interned symbols, the parsed model and the state settling mutates.
//!
//! Layer: L1 data (rules, shapes, nodes, meanings, extras) and L2 state (decrees, ghosts,
//! output, diagnostics). Invariants: keywords are the first symbols every world interns, in
//! `kw::NAMES` order, so the `kw` constants hold in every world (units and generated
//! programs included); every value is a wrapping `i64`; hash maps are only looked up, never
//! iterated into output (AGENTS rule 5).

use crate::ids::{Arena, MeaningId, NodeId, RuleId, ShapeId, SymId};
use crate::pattern::Caps;
use crate::token::{Bytes, Tok, Where};
use std::cell::RefCell;
use std::collections::HashMap as StdHashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::rc::Rc;

/// A fast multiplicative hasher for the symbol, ghost and file tables. Only lookups go
/// through it; nothing iterates these maps in an order that reaches output.
#[derive(Default)]
pub(crate) struct FastHasher(u64);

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
    fn write_u32(&mut self, x: u32) {
        self.write_u64(x as u64);
    }
    fn write_usize(&mut self, x: usize) {
        self.write_u64(x as u64);
    }
    fn write_i64(&mut self, x: i64) {
        self.write_u64(x as u64);
    }
}

pub(crate) type HashMap<K, V> = StdHashMap<K, V, BuildHasherDefault<FastHasher>>;

/// Keyword symbols: the same ids in every world.
pub mod kw {
    use crate::ids::SymId;
    macro_rules! keywords {
        ($($name:ident = $text:literal,)*) => {
            /// Keyword spellings, in id order; a world interns them first.
            pub const NAMES: &[&str] = &[$($text,)*];
            keywords!(@ids 0, $($name = $text,)*);
        };
        (@ids $n:expr, $name:ident = $text:literal, $($rest:ident = $rt:literal,)*) => {
            #[doc = concat!("`", $text, "`")]
            pub const $name: SymId = SymId($n);
            keywords!(@ids $n + 1, $($rest = $rt,)*);
        };
        (@ids $n:expr,) => {
            /// The empty name, the scope outside any label.
            pub const EMPTY: SymId = SymId($n);
        };
    }
    keywords! {
        END = "end", ELSE = "else", IF = "if", RULE = "rule", LET = "let", EMIT = "emit",
        FILL = "fill", ORG = "org", ASSERT = "assert", GHOST = "ghost", NEXT = "next",
        INCLUDE = "include", WITH = "with", USE = "use", AS = "as", BYTES = "bytes",
        KNOWN = "known", HAS = "has", LAST = "last", FITS = "fits", LEN = "len", FILE = "file",
        ARG = "arg", MEANS = "means", STATE = "state", SLICE = "slice",
    }
}

/// A known integer: its value, whether it is a position (SPEC 6) and its class.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Int {
    /// The value.
    pub v: i64,
    /// True for a position (`$`, a label, position arithmetic).
    pub pos: bool,
    /// The class a `let NAME : CLASS` gave it.
    pub cls: Option<SymId>,
}

/// A value: unknown, an integer, or a byte string.
#[derive(Clone, Debug, PartialEq, Default)]
pub enum Val {
    /// Not known this round.
    #[default]
    Unknown,
    /// An integer.
    Int(Int),
    /// A byte string.
    Bytes(Bytes),
}

impl Val {
    /// A plain number.
    pub fn num(v: i64) -> Val {
        Val::Int(Int { v, pos: false, cls: None })
    }
    /// 1 or 0.
    pub fn flag(b: bool) -> Val {
        Val::num(b as i64)
    }
    /// The integer, if known.
    #[inline]
    pub fn int(&self) -> Option<Int> {
        match *self {
            Val::Int(i) => Some(i),
            _ => None,
        }
    }
    /// The integer's value, if known.
    #[inline]
    pub fn as_i64(&self) -> Option<i64> {
        self.int().map(|i| i.v)
    }
    /// The value without its class, as a name reads in an expression.
    pub fn unclassed(self) -> Val {
        match self {
            Val::Int(i) => Val::Int(Int { cls: None, ..i }),
            v => v,
        }
    }
}

/// An interned name and everything keyed by it.
#[derive(Default, Debug)]
pub struct Sym {
    /// The spelling.
    pub name: Vec<u8>,
    /// The decreed value.
    pub val: Val,
    /// The value decreed in the previous round, to detect change.
    pub old: Val,
    /// The round of the last decree; 0 for never.
    pub round: i64,
    /// Newest program rule with this head (valid in round `rules_round`).
    pub rules: Option<RuleId>,
    /// Newest overlay rule with this head.
    pub over: Option<RuleId>,
    /// The round `rules` was linked in.
    pub rules_round: i64,
    /// Declared a ghost (SPEC 5.2).
    pub ghost: bool,
    /// Currently a capture name of the rule being parsed (so `ghost NAME` is no declaration).
    pub captured: bool,
    /// The ghost register's value.
    pub gval: Val,
    /// The ghost register's value at the end of the previous round.
    pub glast: Val,
    /// The round `gval` was set in.
    pub ground: i64,
    /// The flow (label region) `gval` was set in.
    pub gflow: i64,
    /// Ratchet floor (SPEC 4.4) when this symbol names an invocation (`^CELL.PATH`).
    pub floor: i64,
    /// The image of the `use` unit this name stands for.
    pub unit_bytes: Option<Bytes>,
}

/// One element of a rule or shape pattern.
#[derive(Clone, Debug)]
pub enum Pat {
    /// A token that must be there.
    Lit(Tok),
    /// A capture, optionally of a class.
    Cap {
        /// The capture name.
        name: SymId,
        /// The class the captured name must have.
        cls: Option<SymId>,
    },
}

/// One arm of a rule: a guard (empty for none) and its body.
#[derive(Debug)]
pub struct Arm {
    /// Guard tokens; empty for an unguarded arm.
    pub guard: Rc<[Tok]>,
    /// Body nodes.
    pub body: Rc<[NodeId]>,
    /// Annotations on the arm's `|` line, inert (SPEC 13).
    pub notes: Notes,
}

/// Annotations (SPEC 13) in source order, each a token list starting with `@`.
pub type Notes = Rc<[Rc<[Tok]>]>;

/// A rule (SPEC 3).
#[derive(Debug)]
pub struct Rule {
    /// The pattern; its first element is the literal head.
    pub pat: Rc<[Pat]>,
    /// Arms in source order.
    pub arms: Rc<[Arm]>,
    /// The next older rule with the same head (rebuilt each round).
    pub older: Option<RuleId>,
    /// True for an overlay rule (SPEC 12).
    pub over: bool,
    /// Where the rule begins.
    pub at: Where,
    /// Its attached meaning (SPEC 15); never runs.
    pub means: Option<MeaningId>,
    /// Annotations on the rule's header line, inert (SPEC 13).
    pub notes: Notes,
}

/// The head symbol of a pattern (a literal name, as `pattern` guarantees).
pub fn head(p: &[Pat]) -> SymId {
    match p.first() {
        Some(Pat::Lit(Tok::Id(h, _))) => *h,
        _ => unreachable!("a pattern begins with a word"),
    }
}

impl Rule {
    /// The head symbol.
    pub fn head(&self) -> SymId {
        head(&self.pat)
    }
}

/// A meaning (SPEC 15): what a statement does, for tools; the engine never runs it.
#[derive(Debug)]
pub struct Meaning {
    /// The pattern of a standalone meaning; `None` when attached to its rule.
    pub pat: Option<Vec<Pat>>,
    /// Token lines of its body, nested `if`/`else`/`end` included.
    pub lines: Vec<Rc<[Tok]>>,
    /// Where it begins.
    pub at: Where,
}

/// What loading records for tools besides the program, in load order.
#[derive(Debug)]
pub enum Extra {
    /// A `state` or `slice` declaration: its keyword, the tokens after it, where.
    Decl(SymId, Rc<[Tok]>, Where),
    /// A standalone or unattached meaning.
    Means(MeaningId),
}

/// An exclusion on a gap (SPEC 7): no gap line may match it.
#[derive(Debug)]
pub enum Not {
    /// `! has NAME`: no gap line mentions the capture NAME.
    Has(SymId),
    /// `! PATTERN`: no gap line matches PATTERN consistently with the captures.
    Pat(Vec<Pat>),
}

/// One line of a shape.
#[derive(Debug)]
pub enum ShapeLine {
    /// A statement matching a pattern.
    Stmt(Vec<Pat>),
    /// `NAME... LO, HI`: between LO and HI statements, with exclusions in model order.
    Gap {
        /// The gap's capture name.
        name: SymId,
        /// Fewest statements.
        lo: i64,
        /// Most statements.
        hi: i64,
        /// Exclusions, in reverse source order.
        nots: Vec<Not>,
    },
    /// `NAME...`: an open block up to the next line's match, nesting on the first line's.
    Block(SymId),
}

impl ShapeLine {
    /// The statement pattern; empty for gaps and blocks.
    pub fn pats(&self) -> &[Pat] {
        match self {
            ShapeLine::Stmt(p) => p,
            _ => &[],
        }
    }
    /// The run name of a gap or block.
    pub fn many(&self) -> Option<SymId> {
        match *self {
            ShapeLine::Stmt(_) => None,
            ShapeLine::Gap { name, .. } | ShapeLine::Block(name) => Some(name),
        }
    }
}

/// A shape (SPEC 7): a statement window rewritten as a whole.
#[derive(Debug)]
pub struct Shape {
    /// Lines; the first and last are statements.
    pub lines: Rc<[ShapeLine]>,
    /// Guard tokens; empty for none.
    pub guard: Rc<[Tok]>,
    /// Body nodes.
    pub body: Rc<[NodeId]>,
    /// The next older shape to try (rebuilt each round).
    pub older: Option<ShapeId>,
    /// Where it begins.
    pub at: Where,
    /// Annotations on the shape's `rule` line, inert (SPEC 13).
    pub notes: Notes,
}

impl Shape {
    /// The head symbol of its first line.
    pub fn head(&self) -> SymId {
        head(self.lines[0].pats())
    }
}

/// What a node is.
#[derive(Debug)]
pub enum NodeKind {
    /// A statement.
    Stmt(Rc<[Tok]>),
    /// `if COND` ... `else` ... `end`.
    If {
        /// Condition tokens.
        cond: Rc<[Tok]>,
        /// Taken when the condition is nonzero.
        then: Rc<[NodeId]>,
        /// Taken otherwise.
        otherwise: Rc<[NodeId]>,
    },
    /// A rule definition.
    Rule(RuleId),
    /// A shape definition.
    Shape(ShapeId),
}

/// A parsed node and where it came from.
#[derive(Debug)]
pub struct Node {
    /// What it is.
    pub kind: NodeKind,
    /// Where it is.
    pub at: Where,
}

impl Node {
    /// The tokens of a statement.
    #[inline]
    pub fn stmt(&self) -> Option<&Rc<[Tok]>> {
        match &self.kind {
            NodeKind::Stmt(t) => Some(t),
            _ => None,
        }
    }
}

/// Serves a file's contents by path, or `None` if it cannot be read.
pub type Reader = Box<dyn Fn(&[u8]) -> Option<Vec<u8>>>;

/// Reads `p` from the file system.
pub fn read_file(p: &[u8]) -> Option<Vec<u8>> {
    use std::os::unix::ffi::OsStrExt;
    std::fs::read(std::ffi::OsStr::from_bytes(p)).ok()
}

/// What a world shares with the units it loads: arguments, source overlays and the file device.
pub struct Ctx {
    /// `arg(i)` values.
    pub args: Vec<Vec<u8>>,
    /// Overlays named by `with "path"` in the source, in order.
    pub src_overs: Vec<Vec<u8>>,
    /// True while overlays load (`with` is then an ordinary word).
    pub loading_overlay: bool,
    /// The file device.
    pub read: Reader,
}

impl Ctx {
    /// A context reading through `read`, or the file system.
    pub fn new(read: Option<Reader>) -> Ctx {
        Ctx { args: Vec::new(), src_overs: Vec::new(), loading_overlay: false, read: read.unwrap_or_else(|| Box::new(read_file)) }
    }
}

/// A ghost memory cell (SPEC 5.2).
#[derive(Default)]
pub(crate) struct Cell {
    pub v: Val,
    pub last: Val,
    pub round: i64,
}

/// A lexed source line awaiting parsing.
#[derive(Clone)]
pub(crate) struct SrcLine {
    pub toks: Rc<[Tok]>,
    pub at: Where,
}

/// A statement queued for execution: its node, captures, `$` and invocation path.
#[derive(Clone)]
pub(crate) struct Item {
    pub n: NodeId,
    pub caps: Caps,
    /// What `$` means; `None` at top level, where it is the current position.
    pub d: Option<i64>,
    pub path: Rc<str>,
}

/// Instantiated lines of the items a window is fitting, by index. Nothing executes while a
/// window fits, so an item's line cannot change during it (docs/PORTS.md speed deviation).
#[derive(Default)]
pub(crate) struct LineCache {
    pub lines: Vec<(u64, Option<Rc<[Tok]>>)>,
    pub gen: u64,
}

/// Interned symbols, the parsed model, and the state of settling.
pub struct World {
    /// Shared with units: arguments, overlays, file device.
    pub ctx: Rc<RefCell<Ctx>>,
    /// Symbols by id.
    pub syms: Arena<SymId, Sym>,
    /// Nodes by id, children before parents.
    pub nodes: Arena<NodeId, Node>,
    /// Rules by id.
    pub rules: Arena<RuleId, Rule>,
    /// Shapes by id.
    pub shapes: Arena<ShapeId, Shape>,
    /// Meanings by id.
    pub meanings: Arena<MeaningId, Meaning>,
    /// State, slice and standalone or unattached meanings, in load order.
    pub extras: Vec<Extra>,
    /// The image of the last round.
    pub out: Vec<u8>,
    /// Diagnostics of the last round.
    pub errs: Vec<Vec<u8>>,
    pub(crate) tab: HashMap<Vec<u8>, SymId>,
    pub(crate) lines: Vec<SrcLine>,
    /// Index of a rule header line in `lines` -> its attached meaning; cleared with `lines`.
    pub(crate) meant: HashMap<usize, MeaningId>,
    /// Index of a line in `lines` -> the annotations stacked above it; cleared with `lines`.
    pub(crate) notes: HashMap<usize, Notes>,
    pub(crate) files: HashMap<Vec<u8>, Option<Bytes>>,
    pub(crate) cells: HashMap<(SymId, i64), Cell>,
    pub(crate) at: Where,
    pub(crate) round: i64,
    pub(crate) changed: bool,
    pub(crate) moved: bool,
    pub(crate) ndecreed: i64,
    pub(crate) flow: i64,
    pub(crate) last_ndecreed: i64,
    pub(crate) pos: i64,
    pub(crate) org: Option<i64>,
    pub(crate) shapes_head: Option<ShapeId>,
    pub(crate) overshapes: Option<ShapeId>,
    pub(crate) lc: LineCache,
    pub(crate) scope: SymId,
    pub(crate) cell: usize,
    pub(crate) count: i64,
    pub(crate) dyn_: Rc<str>,
    pub(crate) under: Option<RuleId>,
    /// The expansion tree being recorded while answering a query (L3); `None` otherwise.
    pub(crate) trace: Option<Box<crate::query::Trace>>,
}

impl World {
    /// An empty world sharing `ctx`; keywords interned.
    pub fn new(ctx: Rc<RefCell<Ctx>>) -> World {
        let mut w = World {
            ctx,
            syms: Arena::default(),
            nodes: Arena::default(),
            rules: Arena::default(),
            shapes: Arena::default(),
            meanings: Arena::default(),
            extras: Vec::new(),
            out: Vec::new(),
            errs: Vec::new(),
            tab: HashMap::default(),
            lines: Vec::new(),
            meant: HashMap::default(),
            notes: HashMap::default(),
            files: HashMap::default(),
            cells: HashMap::default(),
            at: Where::default(),
            round: 0,
            changed: false,
            moved: false,
            ndecreed: 0,
            flow: 0,
            last_ndecreed: 0,
            pos: 0,
            org: None,
            shapes_head: None,
            overshapes: None,
            lc: LineCache::default(),
            scope: kw::EMPTY,
            cell: 0,
            count: 0,
            dyn_: Rc::from(""),
            under: None,
            trace: None,
        };
        for k in kw::NAMES {
            w.sy(k.as_bytes());
        }
        let empty = w.sy(b"");
        debug_assert_eq!(empty, kw::EMPTY);
        w
    }

    /// The symbol spelled `s`, interned on first use.
    pub fn sy(&mut self, s: &[u8]) -> SymId {
        if let Some(&i) = self.tab.get(s) {
            return i;
        }
        let id = self.syms.push(Sym { name: s.to_vec(), ..Default::default() });
        self.tab.insert(s.to_vec(), id);
        id
    }

    /// The spelling of `s`.
    pub fn name_of(&self, s: SymId) -> &[u8] {
        &self.syms[s].name
    }

    /// True for a run name (`NAME...`).
    #[inline]
    pub(crate) fn many(&self, s: SymId) -> bool {
        let n = &self.syms[s].name;
        n.len() > 3 && n.ends_with(b"...")
    }

    /// Record a diagnostic at the current statement (fiat0 `ERR`).
    pub(crate) fn err(&mut self, m: impl AsRef<[u8]>) {
        let mut s = Vec::new();
        if let Some(f) = &self.at.file {
            s.extend_from_slice(f);
        }
        s.extend_from_slice(format!(":{}: ", self.at.line).as_bytes());
        s.extend_from_slice(m.as_ref());
        self.errs.push(s);
    }
}
