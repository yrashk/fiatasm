//! Builder for generated models (`codegen`): a program as static Rust tables, no parser.
//!
//! Layer: port L4, mirroring `ports/python/fiat/built.py`. A module written by
//! `fiat-rust --emit-code IN OUT` holds a `Program`: symbol names, ghost and unit
//! symbols, file names, string tokens and one `code` table. `program` walks it and
//! builds the world, top-level nodes and overlay nodes that loading IN gives, before
//! overlay linking; `run` links and settles it as `fiat0 IN OUT ARG...` would.
//!
//! `code` is prefix-encoded `i64`s; `-1` is "none", symbols index `syms`:
//! - program: BODY(top) BODY(over) n EXTRA*n
//! - BODY: n NODE*n; TOKS: n TOK*n; WHERE: file line; PAT: n (0 TOK | 1 cap cls)*n
//! - TOK: 0 sym local | 1 op | 2 num | 3 str | 4 pos | 5 TOKS (a group); `op` indexes `Op::ALL`
//! - NODE: 0 WHERE TOKS (stmt) | 1 WHERE TOKS BODY BODY (if)
//!   | 2 WHERE PAT n (TOKS BODY NOTES)*n has MEANING? NOTES (rule)
//!   | 3 WHERE n LINE*n TOKS BODY NOTES (shape)
//! - NOTES: n TOKS*n, annotations (SPEC 13), each from its `@`; `0` for none
//! - LINE: 0 PAT (statement) | 1 name lo hi m (0 sym | 1 PAT)*m (gap) | 2 name (block)
//! - MEANING: WHERE haspat PAT? n TOKS*n; EXTRA: 0 kind TOKS WHERE (state/slice) | 1 MEANING
//!
//! Invariant: nodes, rules and shapes enter their arenas in post-order, as the parser adds
//! them. The tables come from `codegen`; a malformed table is a bug there and panics.

use crate::ids::{MeaningId, NodeId, SymId};
use crate::token::{Bytes, Op, Tok, Where};
use crate::world::{Arm, Ctx, Extra, Meaning, Node, NodeKind, Not, Notes, Pat, Reader, Rule, Shape, ShapeLine, World};
use crate::{link_program, render, run_program, Result};
use std::cell::RefCell;
use std::rc::Rc;

/// A generated program: the tables `fiat-rust --emit-code` writes.
pub struct Program<'a> {
    /// Symbol names, by id.
    pub syms: &'a [&'a [u8]],
    /// Ghost symbols.
    pub ghosts: &'a [u32],
    /// `use` unit symbols and their images.
    pub units: &'a [(u32, &'a [u8])],
    /// File names, by index.
    pub files: &'a [&'a [u8]],
    /// String tokens, by index.
    pub strs: &'a [&'a [u8]],
    /// Top-level nodes, overlay nodes and extras.
    pub code: &'a [i64],
}

struct Builder<'a> {
    w: World,
    y: Vec<SymId>,
    files: Vec<Bytes>,
    strs: Vec<Bytes>,
    code: std::slice::Iter<'a, i64>,
}

impl Builder<'_> {
    fn next(&mut self) -> i64 {
        *self.code.next().expect("generated code table ends early")
    }
    fn count(&mut self) -> usize {
        self.next() as usize
    }
    fn sym(&mut self) -> SymId {
        let i = self.count();
        self.y[i]
    }
    fn sym_opt(&mut self) -> Option<SymId> {
        match self.next() {
            i if i < 0 => None,
            i => Some(self.y[i as usize]),
        }
    }
    fn tok(&mut self) -> Tok {
        match self.next() {
            0 => {
                let s = self.sym();
                Tok::Id(s, self.next() != 0)
            }
            1 => Tok::Op(Op::from_index(self.count()).expect("operator index")),
            2 => Tok::Num(self.next()),
            3 => {
                let i = self.count();
                Tok::Str(self.strs[i].clone())
            }
            4 => Tok::Pos(self.next()),
            _ => Tok::Grp(self.toks()),
        }
    }
    fn toks(&mut self) -> Rc<[Tok]> {
        let n = self.count();
        (0..n).map(|_| self.tok()).collect()
    }
    fn notes(&mut self) -> Notes {
        let n = self.count();
        (0..n).map(|_| self.toks()).collect()
    }
    fn place(&mut self) -> Where {
        let f = self.next();
        let file = usize::try_from(f).ok().map(|f| self.files[f].clone());
        Where::new(file, self.next())
    }
    fn pat(&mut self) -> Vec<Pat> {
        let n = self.count();
        (0..n)
            .map(|_| match self.next() {
                0 => Pat::Lit(self.tok()),
                _ => {
                    let name = self.sym();
                    Pat::Cap { name, cls: self.sym_opt() }
                }
            })
            .collect()
    }
    fn body(&mut self) -> Rc<[NodeId]> {
        let n = self.count();
        (0..n).map(|_| self.node()).collect()
    }
    fn line(&mut self) -> ShapeLine {
        match self.next() {
            0 => ShapeLine::Stmt(self.pat()),
            1 => {
                let (name, lo, hi, m) = (self.sym(), self.next(), self.next(), self.count());
                let nots = (0..m)
                    .map(|_| match self.next() {
                        0 => Not::Has(self.sym()),
                        _ => Not::Pat(self.pat()),
                    })
                    .collect();
                ShapeLine::Gap { name, lo, hi, nots }
            }
            _ => ShapeLine::Block(self.sym()),
        }
    }
    fn node(&mut self) -> NodeId {
        let k = self.next();
        let at = self.place();
        let kind = match k {
            0 => NodeKind::Stmt(self.toks()),
            1 => {
                let cond = self.toks();
                let (then, otherwise) = (self.body(), self.body());
                NodeKind::If { cond, then, otherwise }
            }
            2 => {
                let pat = self.pat().into();
                let n = self.count();
                let arms = (0..n).map(|_| Arm { guard: self.toks(), body: self.body(), notes: self.notes() }).collect();
                let means = if self.next() != 0 { Some(self.meaning()) } else { None };
                let notes = self.notes();
                NodeKind::Rule(self.w.rules.push(Rule { pat, arms, older: None, over: false, at: at.clone(), means, notes }))
            }
            _ => {
                let n = self.count();
                let lines = (0..n).map(|_| self.line()).collect();
                let (guard, body, notes) = (self.toks(), self.body(), self.notes());
                NodeKind::Shape(self.w.shapes.push(Shape { lines, guard, body, older: None, at: at.clone(), notes }))
            }
        };
        self.w.nodes.push(Node { kind, at })
    }
    fn meaning(&mut self) -> MeaningId {
        let at = self.place();
        let pat = if self.next() != 0 { Some(self.pat()) } else { None };
        let n = self.count();
        let lines = (0..n).map(|_| self.toks()).collect();
        self.w.meanings.push(Meaning { pat, lines, at })
    }
}

/// Build a generated program's model: (world, top-level nodes, overlay nodes), as
/// `load_program` gives them. `read` serves files for `file()`; `None` reads the file system.
pub fn program(g: &Program, read: Option<Reader>) -> (World, Vec<NodeId>, Vec<NodeId>) {
    let mut w = World::new(Rc::new(RefCell::new(Ctx::new(read))));
    let y: Vec<SymId> = g.syms.iter().map(|s| w.sy(s)).collect(); // the symbol table, in the original order
    for &i in g.ghosts {
        w.syms[y[i as usize]].ghost = true;
    }
    for &(i, b) in g.units {
        w.syms[y[i as usize]].unit_bytes = Some(Rc::from(b));
    }
    let files = g.files.iter().map(|&f| Rc::from(f)).collect();
    let strs = g.strs.iter().map(|&s| Rc::from(s)).collect();
    let mut b = Builder { w, y, files, strs, code: g.code.iter() };
    let top = b.body().to_vec();
    let over = b.body().to_vec();
    let n = b.count();
    for _ in 0..n {
        let e = if b.next() == 0 {
            let (k, t) = (b.sym(), b.toks());
            Extra::Decl(k, t, b.place())
        } else {
            Extra::Means(b.meaning())
        };
        b.w.extras.push(e);
    }
    assert!(b.code.next().is_none(), "generated code table has trailing data");
    (b.w, top, over)
}

/// Assemble a generated program with ARGs (as fiat0's ARG...): the image, or its errors.
pub fn run(g: &Program, args: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>> {
    let (mut w, top, over) = program(g, read);
    w.ctx.borrow_mut().args = args;
    let lastover = link_program(&mut w, &over)?;
    run_program(w, &top, lastover)
}

/// The canonical model dump (docs/MODEL.md) of a generated program.
pub fn dump(g: &Program) -> Result<Vec<u8>> {
    let (w, top, over) = program(g, None);
    Ok(render(&w, &top, &over))
}
