//! The parser (fiat0 `parse`, `pattern`): lexed lines to nodes, rules and shapes.
//!
//! Layer: L1. Invariants: nodes enter the arena children first (post-order), as generated
//! code replays them; a `ghost NAME` statement declares NAME a ghost unless NAME is a capture
//! of the rule being parsed (SPEC 5.2); `with "path"` is a directive only at top level of
//! the program, not inside blocks or overlays.

use crate::error::{Error, Result};
use crate::ids::NodeId;
use crate::loader::resolve;
use crate::token::{Op, Tok, Where};
use crate::world::{kw, Arm, Node, NodeKind, Not, Notes, Pat, Rule, Shape, ShapeLine, SrcLine, World};
use std::rc::Rc;

impl World {
    /// Add `n` to the arena and to `v`, noting a ghost declaration.
    fn add(&mut self, v: &mut Vec<NodeId>, n: Node) {
        if let NodeKind::Stmt(t) = &n.kind {
            if let [g, Tok::Id(s, _), ..] = &t[..] {
                if g.is_sym(kw::GHOST) && !self.syms[*s].captured {
                    self.syms[*s].ghost = true;
                }
            }
        }
        v.push(self.nodes.push(n));
    }

    fn add_stmt(&mut self, v: &mut Vec<NodeId>, t: &[Tok], at: &Where) {
        self.add(v, Node { kind: NodeKind::Stmt(Rc::from(t)), at: at.clone() });
    }

    /// A rule or shape-line pattern: the head, captures (`NAME`, `NAME:CLASS`), literals.
    pub(crate) fn pattern(&mut self, t: &[Tok], at: &Where) -> Result<Vec<Pat>> {
        let Some(head @ Tok::Id(..)) = t.first() else {
            return Err(Error::fatal(at, "a rule begins with a word"));
        };
        let mut p = vec![Pat::Lit(head.clone())];
        let mut i = 1;
        while i < t.len() {
            match &t[i] {
                &Tok::Id(name, _) => {
                    let mut cls = None;
                    if let (Some(c), Some(Tok::Id(k, _))) = (t.get(i + 1), t.get(i + 2)) {
                        if c.is_op(Op::Colon) {
                            cls = Some(*k);
                            i += 2;
                        }
                    }
                    p.push(Pat::Cap { name, cls });
                }
                Tok::Str(s) => {
                    let s = s.clone();
                    p.push(Pat::Lit(Tok::Id(self.sy(&s), false)));
                }
                x => p.push(Pat::Lit(x.clone())),
            }
            i += 1;
        }
        Ok(p)
    }

    /// Mark (or unmark) the captures of `p` and the run name `many` as capture names.
    fn capmark(&mut self, p: &[Pat], many: Option<crate::ids::SymId>, on: bool) {
        for q in p {
            if let Pat::Cap { name, .. } = *q {
                self.syms[name].captured = on;
            }
        }
        if let Some(m) = many {
            self.syms[m].captured = on;
        }
    }

    fn at_end(&self, p: usize) -> bool {
        matches!(self.lines.get(p), Some(l) if l.toks.len() == 1 && l.toks[0].is_sym(kw::END))
    }
    fn begins_sym(&self, p: usize, s: crate::ids::SymId) -> bool {
        self.lines.get(p).is_some_and(|l| l.toks[0].is_sym(s))
    }
    fn begins_op(&self, p: usize, o: Op) -> bool {
        self.lines.get(p).is_some_and(|l| l.toks[0].is_op(o))
    }
    /// The annotations stacked above line `p` (SPEC 13).
    fn notes_at(&self, p: usize) -> Notes {
        self.notes.get(&p).cloned().unwrap_or_else(|| Rc::from([]))
    }
    fn expect_end(&self, p: usize, at: &Where) -> Result<usize> {
        if !self.at_end(p) {
            return Err(Error::fatal(at, "block has no end"));
        }
        Ok(p + 1)
    }

    /// Parse lines from `p` into `out`; `inner` stops at `end`, `else` or `|`. Returns the
    /// index of the line it stopped at.
    pub fn parse(&mut self, out: &mut Vec<NodeId>, mut p: usize, inner: bool) -> Result<usize> {
        while let Some(SrcLine { toks: t, at }) = self.lines.get(p).cloned() {
            let h = &t[0];
            if inner && (h.is_sym(kw::END) || h.is_sym(kw::ELSE) || h.is_op(Op::Pipe)) {
                return Ok(p);
            }
            if !inner && h.is_sym(kw::WITH) && !self.ctx.borrow().loading_overlay {
                let [_, Tok::Str(s)] = &t[..] else {
                    return Err(Error::fatal(&at, "with \"path\""));
                };
                let f = resolve(at.file.as_deref().unwrap_or(b""), s);
                self.ctx.borrow_mut().src_overs.push(f);
                p += 1;
            } else if h.is_sym(kw::IF) {
                let (mut then, mut otherwise) = (Vec::new(), Vec::new());
                p = self.parse(&mut then, p + 1, true)?;
                if self.begins_sym(p, kw::ELSE) {
                    p = self.parse(&mut otherwise, p + 1, true)?;
                }
                p = self.expect_end(p, &at)?;
                let kind = NodeKind::If { cond: Rc::from(&t[1..]), then: then.into(), otherwise: otherwise.into() };
                self.add(out, Node { kind, at });
            } else if h.is_sym(kw::RULE) {
                p = if t.len() == 1 { self.parse_shape(out, p, &at)? } else { self.parse_rule(out, p, &t, at)? };
            } else if h.is_sym(kw::END) {
                return Err(Error::fatal(&at, "stray end"));
            } else if h.is_sym(kw::ELSE) {
                return Err(Error::fatal(&at, "stray else"));
            } else {
                self.add_stmt(out, &t, &at);
                p += 1;
            }
        }
        Ok(p)
    }

    /// A `rule PATTERN` at line `p`: one-line (`=> STMT`), block, or guarded arms (`| G`).
    fn parse_rule(&mut self, out: &mut Vec<NodeId>, mut p: usize, t: &[Tok], at: Where) -> Result<usize> {
        let p0 = p;
        let pat;
        let mut arms = Vec::new();
        if let Some(a) = t.iter().position(|x| x.is_op(Op::Arrow)) {
            pat = self.pattern(&t[1..a], &at)?;
            self.capmark(&pat, None, true);
            let mut body = Vec::new();
            self.add_stmt(&mut body, &t[a + 1..], &at);
            arms.push(Arm { guard: Rc::from([]), body: body.into(), notes: Rc::from([]) });
            p += 1;
        } else {
            pat = self.pattern(&t[1..], &at)?;
            p += 1;
            self.capmark(&pat, None, true);
            if !self.begins_op(p, Op::Pipe) {
                let mut body = Vec::new();
                p = self.parse(&mut body, p, true)?;
                arms.push(Arm { guard: Rc::from([]), body: body.into(), notes: Rc::from([]) });
            } else {
                while self.begins_op(p, Op::Pipe) {
                    let SrcLine { toks: x, at: xw } = self.lines[p].clone();
                    let notes = self.notes_at(p);
                    let mut body = Vec::new();
                    let guard;
                    if let Some(b) = x.iter().position(|y| y.is_op(Op::Arrow)) {
                        guard = Rc::from(&x[1..b]);
                        self.add_stmt(&mut body, &x[b + 1..], &xw);
                        p += 1;
                    } else {
                        guard = Rc::from(&x[1..]);
                        p = self.parse(&mut body, p + 1, true)?;
                    }
                    arms.push(Arm { guard, body: body.into(), notes });
                }
            }
            p = self.expect_end(p, &at)?;
        }
        self.capmark(&pat, None, false);
        let (means, notes) = (self.meant.get(&p0).copied(), self.notes_at(p0));
        let rule = Rule { pat: pat.into(), arms: arms.into(), older: None, over: false, at: at.clone(), means, notes };
        let r = self.rules.push(rule);
        self.add(out, Node { kind: NodeKind::Rule(r), at });
        Ok(p)
    }

    /// One line of a shape. `prev` is the line before it, which a `!` exclusion attaches to
    /// (returning `None`).
    fn shape_line(&mut self, x: &[Tok], at: &Where, prev: Option<&mut ShapeLine>) -> Result<Option<ShapeLine>> {
        if let Some(s) = x[0].sym().filter(|&s| self.many(s)) {
            return Ok(Some(match x {
                [_, Tok::Num(lo), Tok::Op(Op::Comma), Tok::Num(hi)] if *lo >= 0 && lo <= hi => {
                    ShapeLine::Gap { name: s, lo: *lo, hi: (*hi).min(1 << 24), nots: Vec::new() }
                }
                [_] => ShapeLine::Block(s),
                _ => return Err(Error::fatal(at, "a gap is NAME... MIN, MAX")),
            }));
        }
        if x[0].is_op(Op::Bang) {
            let Some(ShapeLine::Gap { nots, .. }) = prev else {
                return Err(Error::fatal(at, "! follows a gap"));
            };
            let not = match x {
                [_, h, Tok::Id(s, _)] if h.is_sym(kw::HAS) => Not::Has(*s),
                [_, Tok::Id(s, _), c @ Tok::Op(Op::Colon)] => Not::Pat(vec![Pat::Cap { name: *s, cls: None }, Pat::Lit(c.clone())]),
                _ => Not::Pat(self.pattern(&x[1..], at)?),
            };
            nots.insert(0, not);
            return Ok(None);
        }
        Ok(Some(ShapeLine::Stmt(match x {
            [Tok::Id(s, _), c @ Tok::Op(Op::Colon)] => vec![Pat::Cap { name: *s, cls: None }, Pat::Lit(c.clone())],
            _ => self.pattern(x, at)?,
        })))
    }

    /// A shape (`rule` alone on line `p`): lines up to `=> [if GUARD]`, then the body.
    fn parse_shape(&mut self, out: &mut Vec<NodeId>, p: usize, at: &Where) -> Result<usize> {
        let p0 = p;
        let Some(q) = (p + 1..self.lines.len()).find(|&q| self.begins_op(q, Op::Arrow)) else {
            return Err(Error::fatal(at, "shape has no =>"));
        };
        let mut lines: Vec<ShapeLine> = Vec::new();
        for i in p + 1..q {
            let SrcLine { toks: x, at: xw } = self.lines[i].clone();
            let Some(l) = self.shape_line(&x, &xw, lines.last_mut())? else { continue };
            if l.many().is_some() && lines.last().is_some_and(|pv| pv.many().is_some()) {
                return Err(Error::fatal(&xw, "two open runs in a row"));
            }
            lines.push(l);
        }
        if !matches!((lines.first(), lines.last()), (Some(ShapeLine::Stmt(_)), Some(ShapeLine::Stmt(_)))) {
            return Err(Error::fatal(at, "a shape begins and ends with a statement"));
        }
        let g = self.lines[q].toks.clone();
        let guard: Rc<[Tok]> = match &g[..] {
            [_] => Rc::from([]),
            [_, i, rest @ ..] if i.is_sym(kw::IF) => Rc::from(rest),
            _ => return Err(Error::fatal(at, "expected => or => if E")),
        };
        for l in &lines {
            self.capmark(l.pats(), l.many(), true);
        }
        let mut body = Vec::new();
        let p = self.parse(&mut body, q + 1, true)?;
        let p = self.expect_end(p, at)?;
        for l in &lines {
            self.capmark(l.pats(), l.many(), false);
        }
        let notes = self.notes_at(p0);
        let s = self.shapes.push(Shape { lines: lines.into(), guard, body: body.into(), older: None, at: at.clone(), notes });
        self.add(out, Node { kind: NodeKind::Shape(s), at: at.clone() });
        Ok(p)
    }
}
