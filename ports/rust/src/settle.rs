//! Execution and settling (SPEC 3-6, fiat0 `exec`, `apply`, `run`, `seq`, `settle`).
//!
//! Layer: L2. Invariants: a round runs the whole program from position 0; settling repeats
//! rounds until nothing decreed, no ghost and no ratchet floor changed, and dies after 64
//! quiet rounds that still change (counterfeit decrees). The ratchet (SPEC 4.4): an
//! invocation never again picks an arm before the one it picked last round. Rules link
//! newest first each round; overlay rules (SPEC 12) sit above the program's.

use crate::error::{Error, Result};
use crate::eval::items;
use crate::ids::{NodeId, RuleId, ShapeId, SymId};
use crate::pattern::Caps;
use crate::query::Step;
use crate::token::{Op, Tok, Where};
use crate::world::{kw, Int, Item, NodeKind, Val, World};
use std::rc::Rc;

/// Deepest rule and shape nesting.
const MAX_DEPTH: i32 = 256;

impl World {
    /// Fail when rules nest too deep.
    pub(crate) fn check_depth(&self, depth: i32) -> Result<()> {
        if depth > MAX_DEPTH {
            return Err(Error::fatal(&self.at, "rules nest too deep"));
        }
        Ok(())
    }

    /// The invocation path `p.n`.
    pub(crate) fn sub(&self, p: &str, n: i64) -> Result<Rc<str>> {
        let r = format!("{}.{}", p, n);
        if r.len() >= 4096 {
            return Err(Error::fatal(&self.at, "rules nest too deep"));
        }
        Ok(Rc::from(r))
    }

    /// Decree `s` (a label or `let`); twice in a round is a diagnostic.
    fn decree(&mut self, s: SymId, v: Int) {
        let n = Val::Int(v);
        if self.syms[s].round == self.round {
            let m = [&self.syms[s].name[..], b" decreed twice"].concat();
            self.err(m);
            self.syms[s].val = n;
            return;
        }
        let round = self.round;
        let sym = &mut self.syms[s];
        sym.old = if sym.round == round - 1 { std::mem::take(&mut sym.val) } else { Val::Unknown };
        sym.val = n;
        sym.round = round;
        self.ndecreed += 1;
    }

    /// Run body nodes with captures, `$` = `d` and invocation `path`.
    pub(crate) fn seq(&mut self, v: &[NodeId], caps: &Caps, d: i64, path: &Rc<str>, depth: i32) -> Result<()> {
        let it = v.iter().map(|&n| Item { n, caps: caps.clone(), d: Some(d), path: path.clone() }).collect();
        self.run(it, depth)
    }

    /// Run items in order, a fitting shape window taking several at once (fiat0 `run`).
    fn run(&mut self, mut it: Vec<Item>, depth: i32) -> Result<()> {
        let mut i = 0;
        while i < it.len() {
            let x = it[i].n;
            // A lone `NAME...` statement splices in the statements its run captured.
            if let Some([Tok::Id(s, _)]) = self.nodes[x].stmt().map(|t| &t[..]) {
                let s = *s;
                if self.many(s) {
                    if let Some(c) = it[i].caps.get(s) {
                        let items: Rc<[Item]> = match &c.bound {
                            crate::pattern::Bound::Items(v) => v.clone(),
                            crate::pattern::Bound::Toks(_) => Rc::from([]),
                        };
                        it.splice(i..i + 1, items.iter().cloned());
                        continue;
                    }
                }
            }
            if let Some((s, caps, used)) = self.window(&it[i..]) {
                self.apply_shape(s, &caps, depth, used)?;
                i += used;
            } else {
                let Item { caps, d, path, .. } = it[i].clone();
                self.exec(x, &caps, d.unwrap_or(self.pos), &path, depth)?;
                i += 1;
            }
        }
        Ok(())
    }

    /// The newest rule for head `h` this round.
    pub(crate) fn first(&self, h: SymId) -> Option<RuleId> {
        let y = &self.syms[h];
        y.over.or(if y.rules_round == self.round { y.rules } else { None })
    }
    /// The rule below `r` for head `h`: older ones, then from overlays down to the program's.
    pub(crate) fn below(&self, r: RuleId, h: SymId) -> Option<RuleId> {
        let x = &self.rules[r];
        x.older.or(if x.over && self.syms[h].rules_round == self.round { self.syms[h].rules } else { None })
    }

    /// Apply the newest rule matching `t` (head `h`) whose arm admits it (fiat0 `apply`);
    /// `skip` starts below that rule (`next`).
    fn apply(&mut self, h: SymId, t: &[Tok], depth: i32, skip: Option<RuleId>) -> Result<()> {
        let mut r = self.first(h);
        if let Some(skip) = skip {
            while let Some(x) = r.filter(|&x| x != skip) {
                r = self.below(x, h);
            }
            r = match r {
                Some(x) => self.below(x, h),
                None => self.first(h),
            };
        }
        let me = self.sub(&self.dyn_.clone(), self.count)?;
        let fl = self.sy(format!("^{}{}", self.cell, me).as_bytes());
        let floor = self.syms[fl].floor;
        let (mut idx, mut hits, here) = (-1i64, 0, self.pos);
        while let Some(ri) = r {
            r = self.below(ri, h);
            let pat = self.rules[ri].pat.clone();
            let Some(caps) = self.match_pattern(&pat, t, Caps::default()) else { continue };
            if hits == 0 {
                self.count += 1;
            }
            hits += 1;
            let arms = self.rules[ri].arms.clone();
            for (k, m) in arms.iter().enumerate() {
                idx += 1;
                if idx < floor {
                    continue;
                }
                if !m.guard.is_empty() {
                    let g = self.inst(&m.guard, &caps, Some(here), &me);
                    match self.eval(&g).as_i64() {
                        Some(0) => continue,
                        Some(_) => {}
                        None => self.err("guard: unknown value"),
                    }
                }
                if idx != self.syms[fl].floor && idx != 0 {
                    self.syms[fl].floor = idx;
                    self.changed = true;
                    self.moved = true;
                }
                if let Some(tr) = self.trace.as_deref_mut() {
                    tr.rule(ri, k);
                }
                let (was, save, held) = (self.dyn_.clone(), self.count, self.under);
                self.count = 0;
                self.dyn_ = self.sub(&me, idx)?;
                self.under = Some(ri);
                let dy = self.dyn_.clone();
                self.seq(&m.body, &caps, here, &dy, depth + 1)?;
                self.count = save;
                self.dyn_ = was;
                self.under = held;
                return Ok(());
            }
        }
        let m = [if hits > 0 { &b"no arm applies: "[..] } else { &b"no rule: "[..] }, &self.syms[h].name].concat();
        self.err(m);
        Ok(())
    }

    fn emit(&mut self, v: i64, w: i64) {
        self.out.extend_from_slice(&v.to_le_bytes()[..w as usize]);
        self.pos += w;
    }

    /// `ghost NAME = E`, `ghost NAME[I] = E`; `?` for E forgets.
    fn set_ghost(&mut self, t: &[Tok]) {
        let n = t.len();
        let (mut i, mut ix) = (2usize, None);
        if n > 2 && t[2].is_op(Op::LBracket) {
            let j = t.iter().position(|x| x.is_op(Op::Assign)).unwrap_or(n);
            let e: &[Tok] = if j > 4 { &t[3..j - 1] } else { &[] };
            let Some(v) = self.eval(e).as_i64() else {
                self.err("ghost: unknown index");
                return;
            };
            ix = Some(v);
            i = j;
        }
        let s = match t.get(1) {
            Some(&Tok::Id(s, _)) if i < n && t[i].is_op(Op::Assign) => s,
            _ => {
                self.err("ghost NAME = E, or ghost NAME[E] = E");
                return;
            }
        };
        if !self.syms[s].ghost {
            let m = [&b"ghost: "[..], &self.syms[s].name, b" is not a ghost"].concat();
            self.err(m);
            return;
        }
        let e = &t[i + 1..];
        let mut v = Val::Unknown;
        if !matches!(e, [q] if q.is_op(Op::Question)) {
            v = self.eval(e);
            match (&mut v, e) {
                (Val::Unknown, _) => self.err("ghost: unknown value"),
                // A ghost set from one name keeps that name's class.
                (Val::Int(x), [Tok::Id(y, _)]) => x.cls = self.name_int(*y).and_then(|i| i.cls),
                _ => {}
            }
        }
        let (round, flow) = (self.round, self.flow);
        match ix {
            Some(ix) => {
                let g = self.cell(s, ix);
                g.v = v;
                g.round = round;
            }
            None => {
                let y = &mut self.syms[s];
                y.gval = v;
                y.ground = round;
                y.gflow = flow;
            }
        }
    }

    /// Execute one node (fiat0 `exec`).
    fn exec(&mut self, n: NodeId, caps: &Caps, d: i64, path: &Rc<str>, depth: i32) -> Result<()> {
        self.check_depth(depth)?;
        let nt = match &self.nodes[n].kind {
            NodeKind::If { cond, then, otherwise } => {
                let (cond, then, otherwise) = (cond.clone(), then.clone(), otherwise.clone());
                let e = self.inst(&cond, caps, Some(d), path);
                let v = self.eval(&e).as_i64().unwrap_or_else(|| {
                    self.err("if: condition is unknown");
                    0
                });
                return self.seq(if v != 0 { &then } else { &otherwise }, caps, d, path, depth);
            }
            NodeKind::Stmt(t) => t.clone(),
            NodeKind::Rule(_) | NodeKind::Shape(_) => return Err(Error::fatal(&self.nodes[n].at, "rule inside a block")),
        };
        let t = self.inst(&nt, caps, Some(d), path);
        if self.trace.is_some() {
            return self.traced(Step::Stmt(t.clone()), |w| w.exec_stmt(&t, path, depth));
        }
        self.exec_stmt(&t, path, depth)
    }

    /// Execute an instantiated statement: a label, a built-in or a rule application.
    fn exec_stmt(&mut self, t: &[Tok], path: &Rc<str>, depth: i32) -> Result<()> {
        let Some(&Tok::Id(h, local)) = t.first() else {
            self.err("statement begins with a word");
            return Ok(());
        };
        let r = &t[1..];
        if let [Tok::Op(Op::Colon)] = r {
            let pos = self.pos;
            self.decree(h, Int { v: pos, pos: true, cls: None });
            self.flow += 1;
            if path.is_empty() && !local {
                self.scope = h;
            }
            return Ok(());
        }
        match h {
            kw::LET => self.exec_let(t),
            kw::EMIT => self.exec_emit(r),
            kw::FILL => self.exec_fill(r),
            kw::ORG => match self.eval(r).as_i64() {
                Some(v) => self.org = Some(v),
                None => self.err("org: unknown"),
            },
            kw::ASSERT => {
                let mut it = items(r);
                let e = it.next().unwrap_or_default();
                match self.eval(e).as_i64() {
                    None => self.err("assert: unknown"),
                    // a why that is one string token after the comma joins the message
                    Some(0) => match (it.next(), it.next()) {
                        (Some([Tok::Str(why)]), None) => {
                            let mut m = b"assert failed: ".to_vec();
                            m.extend_from_slice(why);
                            self.err(m)
                        }
                        _ => self.err("assert failed"),
                    },
                    Some(_) => {}
                }
            }
            kw::GHOST => self.set_ghost(t),
            kw::NEXT if self.under.is_some() => match r.first() {
                Some(&Tok::Id(h2, _)) => return self.apply(h2, r, depth, self.under),
                _ => return self.apply(h, t, depth, None),
            },
            _ => return self.apply(h, t, depth, None),
        }
        Ok(())
    }

    /// `let NAME [: CLASS] = EXPR`.
    fn exec_let(&mut self, t: &[Tok]) {
        let (mut cls, mut i) = (None, 2);
        if t.len() > 3 && t[2].is_op(Op::Colon) {
            cls = t[3].sym();
            i = 4;
        }
        let name = match t[1..] {
            [Tok::Id(s, _), ..] if i < t.len() && t[i].is_op(Op::Assign) => s,
            _ => {
                self.err("let NAME [: CLASS] = EXPR");
                return;
            }
        };
        match self.eval(&t[i + 1..]) {
            Val::Bytes(_) => self.err("a name holds a number"),
            Val::Unknown => self.err("let: unknown value"),
            Val::Int(a) => self.decree(name, Int { cls, ..a }),
        }
    }

    /// `emit WIDTH, V...`: each value little-endian in WIDTH bytes; strings byte by byte.
    fn exec_emit(&mut self, r: &[Tok]) {
        let mut parts = items(r);
        let w = self.eval(parts.next().unwrap_or_default()).as_i64();
        let Some(w) = w.filter(|w| [1, 2, 4, 8].contains(w)) else {
            self.err("emit: width is 1, 2, 4 or 8");
            return;
        };
        for e in parts {
            match self.eval(e) {
                Val::Bytes(b) => {
                    for &c in b.iter() {
                        self.emit(c as i64, w);
                    }
                }
                Val::Unknown => {
                    self.err("emit: unknown value");
                    self.emit(0, w);
                }
                Val::Int(Int { v, .. }) => {
                    if w < 8 && (v < -(1i64 << (8 * w - 1)) || v >= 1i64 << (8 * w)) {
                        self.err(format!("emit: {} does not fit {} bytes", v, w));
                    }
                    self.emit(v, w);
                }
            }
        }
    }

    /// `fill COUNT [, BYTE]`.
    fn exec_fill(&mut self, r: &[Tok]) {
        let mut parts = items(r);
        let count = match self.eval(parts.next().unwrap_or_default()).as_i64() {
            Some(v) if (0..=1 << 26).contains(&v) => v,
            _ => {
                self.err("fill: bad count");
                0
            }
        };
        let mut x = 0;
        if let Some(e) = parts.next() {
            match self.eval(e).as_i64() {
                Some(b) => x = b,
                None => self.err("fill: unknown byte"),
            }
        }
        self.pos += count;
        self.out.extend(std::iter::repeat_n(x as u8, count as usize));
    }

    /// Settle the program: rounds until nothing changes (fiat0 `settle`). `lastover` is the
    /// oldest overlay shape, which links to the program's newest shape each round.
    pub fn settle(&mut self, top: &[NodeId], lastover: Option<ShapeId>) -> Result<()> {
        let it: Vec<Item> =
            top.iter().map(|&n| Item { n, caps: Caps::default(), d: None, path: Rc::from("") }).collect();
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
            self.scope = kw::EMPTY;
            self.shapes_head = None;
            if let Some(l) = lastover {
                self.shapes[l].older = None;
            }
            self.round_once(top, &it, lastover)?;
            self.note_changes();
            if !self.changed {
                return Ok(());
            }
            quiet = if self.moved { 0 } else { quiet + 1 };
            if quiet > 64 {
                return Err(Error::fatal(&Where::default(), "counterfeit: these decrees never settle"));
            }
        }
    }

    /// One round over the top-level nodes: link rules and shapes, run statements.
    fn round_once(&mut self, top: &[NodeId], it: &[Item], lastover: Option<ShapeId>) -> Result<()> {
        let mut i = 0;
        while let Some(&n) = top.get(i) {
            match self.nodes[n].kind {
                NodeKind::Rule(r) => {
                    let h = self.rules[r].head();
                    self.rules[r].older = if self.syms[h].rules_round == self.round { self.syms[h].rules } else { None };
                    self.syms[h].rules = Some(r);
                    self.syms[h].rules_round = self.round;
                    i += 1;
                    continue;
                }
                NodeKind::Shape(s) => {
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
            self.org = None;
            self.at = self.nodes[n].at.clone();
            if let Some((s, caps, used)) = self.window(&it[i..]) {
                self.apply_shape(s, &caps, 0, used)?;
                i += used;
            } else {
                let (pos, empty) = (self.pos, Rc::from(""));
                self.exec(n, &Caps::default(), pos, &empty, 0)?;
                i += 1;
            }
            if let Some(org) = self.org {
                self.pos = org;
            }
        }
        Ok(())
    }

    /// End of round: did any decree, ghost register or ghost cell change?
    fn note_changes(&mut self) {
        if self.ndecreed != self.last_ndecreed {
            self.changed = true;
        }
        self.last_ndecreed = self.ndecreed;
        let (round, flow) = (self.round, self.flow);
        let mut changed = false;
        for g in self.cells.values_mut() {
            let v = if g.round == round { g.v.clone() } else { Val::Unknown };
            changed |= v != g.last;
            g.last = v;
        }
        for y in self.syms.iter_mut() {
            if y.round == round && y.val != y.old {
                changed = true;
            } else if y.ghost {
                let v = if y.ground == round && y.gflow == flow { y.gval.clone() } else { Val::Unknown };
                changed |= v != y.glast;
                y.glast = v;
            }
        }
        self.changed |= changed;
    }
}
