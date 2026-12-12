//! Shapes (SPEC 7, fiat0 `window`, `fit`, `allowed`, `apply_shape`): fitting a statement
//! window to the newest shape that takes it, then running the shape's body instead.
//!
//! Layer: L2. Invariants: overlay shapes are tried before program shapes, newest first; a
//! window's statements are instantiated at most once per window (the line cache, a speed
//! deviation from fiat0 in docs/PORTS.md: nothing executes while a window fits); a shape
//! whose first line starts with a literal word other than the window's is skipped before
//! `fit` (the first-word skip, the other documented deviation). Neither changes a result.

use crate::error::Result;
use crate::ids::ShapeId;
use crate::pattern::{Bound, Caps};
use crate::token::{same, Op, Tok};
use crate::world::{Item, Not, Pat, ShapeLine, World};
use std::rc::Rc;

/// A fitted window: the shape, its captures, and how many items it takes.
pub(crate) type Fit = (ShapeId, Caps, usize);

impl World {
    /// The instantiated tokens of a statement item; `None` for other nodes.
    fn line(&mut self, it: &Item) -> Option<Vec<Tok>> {
        let t = self.nodes[it.n].stmt()?.clone();
        Some(self.inst(&t, &it.caps, it.d, &it.path))
    }

    /// `line(&it[i])`, cached for the current window.
    fn line_at(&mut self, it: &[Item], i: usize) -> Option<Rc<[Tok]>> {
        let gen = self.lc.gen;
        if i >= self.lc.lines.len() {
            self.lc.lines.resize(i + 1, (0, None));
        }
        if self.lc.lines[i].0 == gen {
            return self.lc.lines[i].1.clone();
        }
        let r: Option<Rc<[Tok]>> = self.line(&it[i]).map(Rc::from);
        self.lc.lines[i] = (gen, r.clone());
        r
    }

    /// Match a statement line against a shape line's pattern.
    fn hit(&self, p: &[Pat], t: Option<&[Tok]>) -> Option<Caps> {
        match t {
            Some(t) if !t.is_empty() => self.match_pattern(p, t, Caps::default()),
            _ => None,
        }
    }

    /// True when every capture in `m` that `caps` also binds holds the same tokens.
    fn agree(&self, caps: &Caps, m: &Caps, exclude: Option<Op>) -> bool {
        m.iter().all(|x| match caps.get(x.name) {
            None => true,
            Some(h) => match (h.toks(), x.toks()) {
                (Some(a), Some(b)) => same(a, b, exclude),
                _ => false,
            },
        })
    }

    /// True when `t` contains `w`, at any group depth; a one-name `w` also matches a name
    /// with the same class and value (an alias of the same register).
    fn mentions(&self, t: &[Tok], w: &[Tok]) -> bool {
        for i in 0..t.len() {
            if let Tok::Grp(g) = &t[i] {
                if self.mentions(g, w) {
                    return true;
                }
            }
            if i + w.len() <= t.len() && same(&t[i..i + w.len()], w, None) {
                return true;
            }
            if let ([Tok::Id(b, _)], Tok::Id(a, _)) = (w, &t[i]) {
                if let (Some(a), Some(b)) = (self.name_int(*a), self.name_int(*b)) {
                    if a.cls.is_some() && a.cls == b.cls && a.v == b.v {
                        return true;
                    }
                }
            }
        }
        false
    }

    /// The gaps' exclusions and the guard of shape `s` admit `caps`.
    fn allowed(&mut self, s: ShapeId, caps: &Caps) -> bool {
        let lines = self.shapes[s].lines.clone();
        for l in lines.iter() {
            let ShapeLine::Gap { name, nots, .. } = l else { continue };
            if nots.is_empty() {
                continue;
            }
            let Some(r) = caps.get(*name) else { continue };
            let items = match &r.bound {
                Bound::Items(i) => i.clone(),
                Bound::Toks(_) => Rc::from([]),
            };
            for it in items.iter() {
                let t = self.line(it).unwrap_or_default();
                for q in nots {
                    let hit = match q {
                        Not::Has(h) => caps.get(*h).and_then(|c| c.toks()).is_some_and(|c| self.mentions(&t, c)),
                        Not::Pat(p) => {
                            !t.is_empty()
                                && self.match_pattern(p, &t, Caps::default()).is_some_and(|m| self.agree(caps, &m, None))
                        }
                    };
                    if hit {
                        return false;
                    }
                }
            }
        }
        let g = self.shapes[s].guard.clone();
        if g.is_empty() {
            return true;
        }
        let e = self.inst(&g, caps, Some(self.pos), "");
        matches!(self.eval(&e).as_i64(), Some(v) if v != 0)
    }

    /// Fit lines `k..` of shape `s` to items `i..` of `it` (fiat0 `fit`).
    fn fit(&mut self, s: ShapeId, k: usize, it: &[Item], i: usize, caps: Caps) -> Option<(Caps, usize)> {
        let lines = self.shapes[s].lines.clone();
        let Some(l) = lines.get(k) else {
            return self.allowed(s, &caps).then_some((caps, i));
        };
        let n = it.len();
        match *l {
            ShapeLine::Stmt(ref pat) => {
                if i >= n {
                    return None;
                }
                let t = self.line_at(it, i);
                let m = self.hit(pat, t.as_deref())?;
                // `$` differs between statements: it never makes two captures disagree.
                if !self.agree(&caps, &m, Some(Op::Dollar)) {
                    return None;
                }
                let mut caps = caps;
                for x in m.iter() {
                    if caps.get(x.name).is_none() {
                        caps = caps.bind(x.name, x.bound.clone());
                    }
                }
                self.fit(s, k + 1, it, i + 1, caps)
            }
            ShapeLine::Gap { name, lo, hi, .. } => {
                let mut j = i;
                while j < n && (j as i64) <= i as i64 + hi {
                    if j > i && self.nodes[it[j - 1].n].stmt().is_none() {
                        return None;
                    }
                    if (j - i) as i64 >= lo {
                        let held = caps.bind(name, Bound::Items(Rc::from(&it[i..j])));
                        if let Some(r) = self.fit(s, k + 1, it, j, held) {
                            return Some(r);
                        }
                    }
                    j += 1;
                }
                None
            }
            ShapeLine::Block(name) => {
                // Up to the next line's match, skipping nested matches of the first line.
                let mut d = 0;
                for j in i..n {
                    let t = self.line_at(it, j);
                    if self.hit(lines[k + 1].pats(), t.as_deref()).is_some() {
                        if d > 0 {
                            d -= 1;
                        } else {
                            let held = caps.bind(name, Bound::Items(Rc::from(&it[i..j])));
                            if let Some(r) = self.fit(s, k + 1, it, j, held) {
                                return Some(r);
                            }
                        }
                    } else if self.hit(lines[0].pats(), t.as_deref()).is_some() {
                        d += 1;
                    }
                }
                None
            }
        }
    }

    /// The newest shape that fits a window starting at `it[0]` (fiat0 `window`).
    pub(crate) fn window(&mut self, it: &[Item]) -> Option<Fit> {
        let mut s = self.overshapes.or(self.shapes_head)?;
        if it.is_empty() {
            return None;
        }
        self.lc.gen += 1; // a fresh window: every cached line is stale
        let t0 = self.line_at(it, 0).filter(|t| !t.is_empty())?;
        loop {
            // A shape whose first word is not there cannot fit.
            let skip = matches!(&self.shapes[s].lines[0], ShapeLine::Stmt(p)
                if matches!(p.first(), Some(Pat::Lit(l)) if !t0[0].same(l, None)));
            if !skip {
                if let Some((c, used)) = self.fit(s, 0, it, 0, Caps::default()) {
                    return Some((s, c, used));
                }
            }
            s = self.shapes[s].older?;
        }
    }

    /// Run the body of shape `s` with its captures, as one invocation; the window covers
    /// `covers` statements (recorded when a query traces).
    pub(crate) fn apply_shape(&mut self, s: ShapeId, caps: &Caps, depth: i32, covers: usize) -> Result<()> {
        if self.trace.is_some() {
            return self.traced(crate::query::Step::Shape(s, covers), |w| w.shape_body(s, caps, depth));
        }
        self.shape_body(s, caps, depth)
    }

    /// Run shape `s`'s body over the window's captures.
    fn shape_body(&mut self, s: ShapeId, caps: &Caps, depth: i32) -> Result<()> {
        self.check_depth(depth)?;
        let was = self.dyn_.clone();
        let me = self.sub(&was, self.count)?;
        self.count += 1;
        let save = std::mem::replace(&mut self.count, 0);
        self.dyn_ = me.clone();
        let body = self.shapes[s].body.clone();
        let pos = self.pos;
        self.seq(&body, caps, pos, &me, depth + 1)?;
        self.count = save;
        self.dyn_ = was;
        Ok(())
    }
}
