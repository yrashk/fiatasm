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
//! - BODY: n NODE*n; TOKS: n TOK*n; WHERE: file line; PAT: n (lit TOK cap cls)*n
//! - TOK: 0 sym local | 1 op | 2 num | 3 str | 4 pos | 5 TOKS (a group); `op` indexes `op_of`
//! - NODE: 0 WHERE TOKS (stmt) | 1 WHERE TOKS BODY BODY (if)
//!   | 2 WHERE PAT n (TOKS BODY)*n has MEANING? (rule)
//!   | 3 WHERE n (many lo hi m (has PAT?)*m PAT)*n TOKS BODY (shape; PAT? only when has is -1)
//! - MEANING: WHERE haspat PAT? n TOKS*n; EXTRA: 0 kind TOKS WHERE (state/slice) | 1 MEANING
//!
//! Nodes, rules and shapes enter their arenas in post-order, as the parser adds them.

use crate::{
    guarded, link_program, run_program, Arm, Bytes, Ctx, Error, Extra, Kind, Meaning, Node, NodeId, Not, Pat,
    Reader, Rule, SLine, Shape, Tok, World, ONE, TWO,
};
use std::cell::RefCell;
use std::rc::Rc;

/// A generated program: the tables `fiat-rust --emit-code` writes.
pub struct Program<'a> {
    pub syms: &'a [&'a [u8]],
    pub ghosts: &'a [u32],
    pub units: &'a [(u32, &'a [u8])],
    pub files: &'a [&'a [u8]],
    pub strs: &'a [&'a [u8]],
    pub code: &'a [i64],
}

/// Operator `i`: the two-character operators, then the one-character ones, then `\0`.
pub fn op_of(i: i64) -> &'static str {
    let i = i as usize;
    if i < TWO.len() {
        TWO[i]
    } else if i < TWO.len() + ONE.len() {
        &ONE[i - TWO.len()..i - TWO.len() + 1]
    } else {
        "\0"
    }
}

/// The index `op_of` maps back to `o`.
pub fn op_code(o: &str) -> i64 {
    if let Some(i) = TWO.iter().position(|x| *x == o) {
        return i as i64;
    }
    match ONE.find(o) {
        Some(i) if o.len() == 1 => (TWO.len() + i) as i64,
        _ => (TWO.len() + ONE.len()) as i64,
    }
}

struct Builder<'a> {
    w: World,
    y: Vec<usize>,
    files: Vec<Bytes>,
    strs: Vec<Bytes>,
    code: &'a [i64],
    p: usize,
}

impl Builder<'_> {
    fn next(&mut self) -> i64 {
        self.p += 1;
        self.code[self.p - 1]
    }
    fn sym(&mut self) -> usize {
        let i = self.next() as usize;
        self.y[i]
    }
    fn sym_opt(&mut self) -> Option<usize> {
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
            1 => Tok::Op(op_of(self.next())),
            2 => Tok::Num(self.next()),
            3 => {
                let i = self.next() as usize;
                Tok::Str(self.strs[i].clone())
            }
            4 => Tok::Pos(self.next()),
            _ => Tok::Grp(Rc::from(self.toks())),
        }
    }
    fn toks(&mut self) -> Vec<Tok> {
        let n = self.next();
        (0..n).map(|_| self.tok()).collect()
    }
    fn where_(&mut self) -> crate::Where {
        let f = self.next();
        let file = if f < 0 { None } else { Some(self.files[f as usize].clone()) };
        (file, self.next())
    }
    fn pat(&mut self) -> Vec<Pat> {
        let n = self.next();
        (0..n)
            .map(|_| {
                let lit = self.next() != 0;
                let t = self.tok();
                let cap = self.sym();
                Pat { lit, t, cap, cls: self.sym_opt() }
            })
            .collect()
    }
    fn body(&mut self) -> Rc<[NodeId]> {
        let n = self.next();
        let v: Vec<NodeId> = (0..n).map(|_| self.node()).collect();
        Rc::from(v)
    }
    fn push(&mut self, k: Kind, t: Vec<Tok>, a: Rc<[NodeId]>, b: Rc<[NodeId]>, w: crate::Where) -> NodeId {
        self.w.nodes.push(Node { k, t: Rc::from(t), a, b, w });
        self.w.nodes.len() - 1
    }
    fn node(&mut self) -> NodeId {
        let k = self.next();
        let w = self.where_();
        let none = || -> Rc<[NodeId]> { Rc::from([]) };
        match k {
            0 => {
                let t = self.toks();
                self.push(Kind::Stmt, t, none(), none(), w)
            }
            1 => {
                let t = self.toks();
                let (a, b) = (self.body(), self.body());
                self.push(Kind::If, t, a, b, w)
            }
            2 => {
                let pat = self.pat();
                let n = self.next();
                let arms: Vec<Arm> = (0..n).map(|_| Arm { guard: Rc::from(self.toks()), body: self.body() }).collect();
                let means = if self.next() != 0 { Some(self.meaning()) } else { None };
                self.w.rules.push(Rule { pat: Rc::from(pat), arms: Rc::from(arms), older: None, over: false, w: w.clone(), means });
                let r = self.w.rules.len() - 1;
                self.push(Kind::Rule(r), Vec::new(), none(), none(), w)
            }
            _ => {
                let n = self.next();
                let mut l = Vec::new();
                for _ in 0..n {
                    let (many, lo, hi) = (self.sym_opt(), self.next(), self.next());
                    let m = self.next();
                    let mut nots = Vec::new();
                    for _ in 0..m {
                        let has = self.sym_opt();
                        let pat = if has.is_none() { self.pat() } else { Vec::new() };
                        nots.push(Not { has, pat });
                    }
                    l.push(SLine { many, lo, hi, nots, pat: self.pat() });
                }
                let guard = Rc::from(self.toks());
                let body = self.body();
                self.w.shapes.push(Shape { l: Rc::from(l), guard, body, older: None, w: w.clone() });
                let s = self.w.shapes.len() - 1;
                self.push(Kind::Shape(s), Vec::new(), none(), none(), w)
            }
        }
    }
    fn meaning(&mut self) -> usize {
        let w = self.where_();
        let pat = if self.next() != 0 { Some(self.pat()) } else { None };
        let n = self.next();
        let lines = (0..n).map(|_| Rc::from(self.toks())).collect();
        self.w.meanings.push(Meaning { pat, lines, w });
        self.w.meanings.len() - 1
    }
}

/// Build a generated program's model: (world, top-level nodes, overlay nodes), as
/// `load_program` gives them. `read` serves files for `file()`; `None` reads the file system.
pub fn program(g: &Program, read: Option<Reader>) -> (World, Vec<NodeId>, Vec<NodeId>) {
    let ctx = Ctx { args: Vec::new(), src_overs: Vec::new(), loading_overlay: false, read: read.unwrap_or_else(|| Box::new(crate::read_file)) };
    let mut w = World::new(Rc::new(RefCell::new(ctx)));
    let y: Vec<usize> = g.syms.iter().map(|s| w.sy(s)).collect(); // the symbol table, in the original order
    for &i in g.ghosts {
        w.syms[y[i as usize]].ghost = true;
    }
    for &(i, b) in g.units {
        w.syms[y[i as usize]].ubytes = Some(Rc::from(b));
    }
    let files = g.files.iter().map(|f| Rc::from(*f)).collect();
    let strs = g.strs.iter().map(|f| Rc::from(*f)).collect();
    let mut b = Builder { w, y, files, strs, code: g.code, p: 0 };
    let top = b.body().to_vec();
    let over = b.body().to_vec();
    let n = b.next();
    for _ in 0..n {
        let e = if b.next() == 0 {
            let k = b.sym();
            let t = Rc::from(b.toks());
            Extra::Decl(k, t, b.where_())
        } else {
            Extra::Means(b.meaning())
        };
        b.w.extras.push(e);
    }
    assert_eq!(b.p, g.code.len(), "generated code table has trailing data");
    (b.w, top, over)
}

/// Assemble a generated program with ARGs (as fiat0's ARG...): the image, or its errors.
pub fn run(g: &Program, args: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>, Error> {
    guarded(|| {
        let (mut w, top, over) = program(g, read);
        w.ctx.borrow_mut().args = args;
        let lastover = link_program(&mut w, &over);
        run_program(w, &top, lastover)
    })
}

/// The canonical model dump (docs/MODEL.md) of a generated program.
pub fn dump(g: &Program) -> Result<Vec<u8>, Error> {
    guarded(|| {
        let (w, top, over) = program(g, None);
        Ok(crate::render(&w, &top, &over))
    })
}

#[cfg(test)]
mod tests {
    #[test]
    fn op_codes_round_trip() {
        for o in crate::TWO.iter().copied().chain((0..crate::ONE.len()).map(|i| &crate::ONE[i..i + 1])).chain(["\0"]) {
            assert_eq!(super::op_of(super::op_code(o)), o);
        }
    }
}
