//! Captures, pattern matching and instantiation (fiat0 `match`, `inst`, `lookup`, `bind`).
//!
//! Layer: L2. Invariants: captures are a persistent list shared by the frames that extend
//! it, newest first, so a lookup finds the innermost binding; matching tries the shortest
//! token run first for an untyped capture and never splits a bracketed group or crosses a
//! top-level comma; a capture of more than one token is put in as a group (SPEC 4).

use crate::ids::SymId;
use crate::token::{Op, Tok};
use crate::world::{Item, Pat, World};
use std::rc::Rc;

/// What a capture holds.
#[derive(Clone)]
pub(crate) enum Bound {
    /// Tokens of a statement.
    Toks(Rc<[Tok]>),
    /// Statements of a shape's gap or block.
    Items(Rc<[Item]>),
}

/// One capture and the ones bound before it.
pub(crate) struct Cap {
    pub name: SymId,
    pub bound: Bound,
    next: Caps,
}

impl Cap {
    /// The tokens, for a token capture.
    #[inline]
    pub fn toks(&self) -> Option<&Rc<[Tok]>> {
        match &self.bound {
            Bound::Toks(t) => Some(t),
            Bound::Items(_) => None,
        }
    }
}

/// A persistent list of captures, newest first.
#[derive(Clone, Default)]
pub(crate) struct Caps(Option<Rc<Cap>>);

impl Caps {
    /// The innermost capture named `s`.
    #[inline]
    pub(crate) fn get(&self, s: SymId) -> Option<&Cap> {
        self.iter().find(|c| c.name == s)
    }
    /// These captures with `s` bound to `b` in front.
    pub(crate) fn bind(&self, s: SymId, b: Bound) -> Caps {
        Caps(Some(Rc::new(Cap { name: s, bound: b, next: self.clone() })))
    }
    /// Captures, newest first.
    pub(crate) fn iter(&self) -> impl Iterator<Item = &Cap> {
        std::iter::successors(self.0.as_deref(), |c| c.next.0.as_deref())
    }
}

impl World {
    /// Match `t` against the pattern `p`, extending `caps` (fiat0 `match`).
    pub(crate) fn match_pattern(&self, mut p: &[Pat], mut t: &[Tok], mut caps: Caps) -> Option<Caps> {
        loop {
            let Some((q, rest)) = p.split_first() else {
                return t.is_empty().then_some(caps);
            };
            let (first, tail) = t.split_first()?;
            match *q {
                Pat::Lit(ref l) => {
                    if !first.same(l, None) {
                        return None;
                    }
                }
                Pat::Cap { name, cls: Some(cls) } => {
                    let s = first.sym()?;
                    if self.name_int(s)?.cls != Some(cls) {
                        return None;
                    }
                    caps = caps.bind(name, Bound::Toks(Rc::from(&t[..1])));
                }
                Pat::Cap { name, cls: None } => return self.match_run(name, rest, t, caps),
            }
            p = rest;
            t = tail;
        }
    }

    /// An untyped capture: the shortest balanced run of `t` after which `rest` matches.
    fn match_run(&self, name: SymId, rest: &[Pat], t: &[Tok], caps: Caps) -> Option<Caps> {
        let mut d = 0;
        for (e, x) in t.iter().enumerate() {
            match x {
                Tok::Op(Op::LParen | Op::LBracket) => d += 1,
                Tok::Op(Op::RParen | Op::RBracket) => {
                    if d == 0 {
                        return None;
                    }
                    d -= 1;
                }
                Tok::Op(Op::Comma) if d == 0 => return None,
                _ => {}
            }
            if d == 0 {
                let held = caps.bind(name, Bound::Toks(Rc::from(&t[..=e])));
                if let Some(r) = self.match_pattern(rest, &t[e + 1..], held) {
                    return Some(r);
                }
            }
        }
        None
    }

    /// A statement with its captures, `$` (when `d` is given) and `.locals` put in (fiat0 `inst`).
    /// `path` names the invocation for locals; empty, they take the current label's scope.
    pub(crate) fn inst(&mut self, t: &[Tok], caps: &Caps, d: Option<i64>, path: &str) -> Vec<Tok> {
        let mut o = Vec::with_capacity(t.len());
        let mut grouped = false;
        for x in t {
            let y = match *x {
                Tok::Id(s, _) => match caps.get(s).and_then(Cap::toks).filter(|_| !self.many(s)) {
                    Some(c) if c.len() == 1 => c[0].clone(),
                    Some(c) => {
                        grouped = true;
                        Tok::Grp(c.clone())
                    }
                    None if self.syms[s].name.first() == Some(&b'.') => Tok::Id(self.local(s, path), true),
                    None => x.clone(),
                },
                Tok::Op(Op::Dollar) => match d {
                    Some(d) => Tok::Pos(d),
                    None => x.clone(),
                },
                _ => x.clone(),
            };
            o.push(y);
        }
        if !grouped {
            return o;
        }
        // A group standing alone between edges (`,`, `[`, `]`, the ends, or after the head)
        // needs no parentheses: splice it in.
        let n = o.len();
        let mut r = Vec::with_capacity(n);
        for (i, x) in o.iter().enumerate() {
            if let Tok::Grp(g) = x {
                if (i < 2 || o[i - 1].is_edge()) && (i + 1 == n || o[i + 1].is_edge()) {
                    r.extend(g.iter().cloned());
                    continue;
                }
            }
            r.push(x.clone());
        }
        r
    }

    /// The scoped name of the local `s`: per invocation inside rules, per label outside.
    fn local(&mut self, s: SymId, path: &str) -> SymId {
        let nm = if !path.is_empty() {
            [format!("~{}{}", self.cell, path).as_bytes(), &self.syms[s].name].concat()
        } else {
            [&self.syms[self.scope].name[..], &self.syms[s].name].concat()
        };
        self.sy(&nm)
    }
}
