//! Expressions (SPEC 6, fiat0 `eval`, `atom`, `binary`, `expr`) and reading names and ghosts.
//!
//! Layer: L2. Invariants: arithmetic wraps at 64 bits; `/` and `%` truncate toward zero;
//! `>>` is arithmetic; a value read this round is the one decreed this or last round (the
//! ratchet, SPEC 4); errors become diagnostics and an unknown value, never a fatal error.

use crate::ids::SymId;
use crate::token::{Op, Tok};
use crate::world::{kw, Cell, Int, Val, World};
use std::rc::Rc;

/// A cursor over an expression's tokens.
struct Cursor<'a> {
    t: &'a [Tok],
    p: usize,
}

impl Cursor<'_> {
    fn peek(&self, o: Op) -> bool {
        self.t.get(self.p).is_some_and(|x| x.is_op(o))
    }
}

/// Comma-separated items at bracket depth 0 (fiat0 `item`). Always yields at least one,
/// and an empty last item after a trailing comma.
pub(crate) fn items(t: &[Tok]) -> impl Iterator<Item = &[Tok]> {
    let mut i = 0;
    std::iter::from_fn(move || {
        if i > t.len() {
            return None;
        }
        let (a, mut d) = (i, 0);
        while i < t.len() {
            match t[i] {
                Tok::Op(Op::LParen | Op::LBracket) => d += 1,
                Tok::Op(Op::RParen | Op::RBracket) => d -= 1,
                Tok::Op(Op::Comma) if d == 0 => break,
                _ => {}
            }
            i += 1;
        }
        let r = &t[a..i];
        i += 1;
        Some(r)
    })
}

/// `n`-bit signed range check (`fits(n, v)`).
fn fits(n: i64, v: i64) -> bool {
    n >= 64 || (n > 0 && v >= -(1i64 << (n - 1)) && v < (1i64 << (n - 1)))
}

impl World {
    /// The ghost memory cell `s[i]`, created on first use.
    pub(crate) fn cell(&mut self, s: SymId, i: i64) -> &mut Cell {
        self.cells.entry((s, i)).or_default()
    }
    /// The ghost register `s`, if set this round in this flow.
    pub(crate) fn greg(&self, s: SymId) -> Val {
        let y = &self.syms[s];
        if y.ground == self.round && y.gflow == self.flow { y.gval.clone() } else { Val::Unknown }
    }
    /// The ghost memory cell `s[i]`, if set this round.
    pub(crate) fn gmem(&mut self, s: SymId, i: i64) -> Val {
        let round = self.round;
        let g = self.cell(s, i);
        if g.round == round { g.v.clone() } else { Val::Unknown }
    }
    /// The value of the name `s` this round.
    pub(crate) fn name(&self, s: SymId) -> Val {
        let y = &self.syms[s];
        if y.ghost {
            return self.greg(s);
        }
        if y.round != 0 && y.round >= self.round - 1 { y.val.clone() } else { Val::Unknown }
    }
    /// The integer value of `s` this round, if it has one.
    pub(crate) fn name_int(&self, s: SymId) -> Option<Int> {
        let y = &self.syms[s];
        if y.ghost {
            return if y.ground == self.round && y.gflow == self.flow { y.gval.int() } else { None };
        }
        if y.round != 0 && y.round >= self.round - 1 { y.val.int() } else { None }
    }

    /// Evaluate a whole token list.
    pub(crate) fn eval(&mut self, t: &[Tok]) -> Val {
        let mut x = Cursor { t, p: 0 };
        let v = self.expr(&mut x, 1);
        if x.p != t.len() {
            self.err("trailing tokens");
        }
        v
    }

    fn close(&mut self, x: &mut Cursor, o: Op) {
        if !x.peek(o) {
            self.err(format!("missing {}", o));
        }
        x.p += 1;
    }

    fn expr(&mut self, x: &mut Cursor, lv: i32) -> Val {
        let mut a = self.atom(x);
        while let Some(&Tok::Op(op)) = x.t.get(x.p) {
            let p = op.prec();
            if p == 0 || p < lv {
                break;
            }
            x.p += 1;
            let b = self.expr(x, p + 1);
            a = self.binary(op, a, b);
        }
        a
    }

    fn atom(&mut self, x: &mut Cursor) -> Val {
        let Some(t) = x.t.get(x.p) else {
            self.err("expression ends early");
            return Val::Unknown;
        };
        x.p += 1;
        match t {
            Tok::Num(v) => Val::num(*v),
            Tok::Str(s) => Val::Bytes(s.clone()),
            Tok::Pos(v) => Val::Int(Int { v: *v, pos: true, cls: None }),
            Tok::Grp(g) => self.eval(g),
            Tok::Op(Op::LParen) => {
                let a = self.expr(x, 1);
                self.close(x, Op::RParen);
                a
            }
            Tok::Op(o @ (Op::Minus | Op::Tilde | Op::Bang)) => {
                let o = *o;
                let Some(a) = self.atom(x).as_i64() else { return Val::Unknown };
                Val::num(match o {
                    Op::Minus => a.wrapping_neg(),
                    Op::Tilde => !a,
                    _ => (a == 0) as i64,
                })
            }
            Tok::Op(o) => {
                self.err(format!("unexpected {}", o));
                Val::Unknown
            }
            Tok::Id(s, _) => self.atom_name(x, *s, t),
        }
    }

    /// A name in an expression: a builtin call (`known`, `last`, `bytes`, `fits`, `len`,
    /// `file`, `arg`, `byteat`), a ghost cell, or a name's value. `t` is the name's own token.
    fn atom_name(&mut self, x: &mut Cursor, s: SymId, t: &Tok) -> Val {
        let call = x.peek(Op::LParen);
        match s {
            kw::KNOWN | kw::LAST if call => self.ghost_query(x, s == kw::KNOWN, t),
            kw::BYTES if call => {
                x.p += 1;
                let nm = x.t.get(x.p).unwrap_or(t).sym();
                x.p += 1;
                self.close(x, Op::RParen);
                match nm.and_then(|u| self.syms[u].unit_bytes.clone()) {
                    Some(b) => Val::Bytes(b),
                    None => Val::Unknown,
                }
            }
            kw::FITS | kw::LEN | kw::FILE | kw::ARG | kw::BYTEAT if call => {
                x.p += 1;
                let a = self.expr(x, 1);
                let mut b = Val::Unknown;
                if x.peek(Op::Comma) {
                    x.p += 1;
                    b = self.expr(x, 1);
                }
                self.close(x, Op::RParen);
                match s {
                    kw::FITS => match (a.as_i64(), b.as_i64()) {
                        (Some(n), Some(v)) => Val::flag(fits(n, v)),
                        _ => Val::Unknown,
                    },
                    kw::BYTEAT => match (a, b.as_i64()) {
                        (Val::Bytes(bytes), Some(i)) => usize::try_from(i)
                            .ok()
                            .and_then(|i| bytes.get(i))
                            .map_or(Val::Unknown, |&byte| Val::num(i64::from(byte))),
                        _ => Val::Unknown,
                    },
                    kw::LEN => match a {
                        Val::Bytes(b) => Val::num(b.len() as i64),
                        _ => Val::Unknown,
                    },
                    kw::ARG => match a.as_i64() {
                        Some(i) => {
                            let c = self.ctx.borrow();
                            let r = usize::try_from(i).ok().and_then(|i| c.args.get(i)).map_or(&[][..], |a| &a[..]);
                            Val::Bytes(Rc::from(r))
                        }
                        None => Val::Unknown,
                    },
                    _ => match a {
                        Val::Bytes(f) => self.file(&f),
                        _ => Val::Unknown,
                    },
                }
            }
            _ => {
                let a = if self.syms[s].ghost && x.peek(Op::LBracket) {
                    x.p += 1;
                    let i = self.expr(x, 1);
                    x.p += 1;
                    match i.as_i64() {
                        Some(i) => self.gmem(s, i),
                        None => Val::Unknown,
                    }
                } else {
                    self.name(s)
                };
                a.unclassed()
            }
        }
    }

    /// `known(G)`, `known(G[I])`, `last(G)`, `last(G[I])`; the cursor is at `(`.
    fn ghost_query(&mut self, x: &mut Cursor, known: bool, t: &Tok) -> Val {
        x.p += 1;
        let nm = x.t.get(x.p).unwrap_or(t).sym();
        x.p += 1;
        let zero = if known { Val::num(0) } else { Val::Unknown };
        let Some(g) = nm.filter(|&g| self.syms[g].ghost) else {
            while x.p < x.t.len() && !x.peek(Op::RParen) {
                x.p += 1;
            }
            x.p += 1;
            return zero;
        };
        let a = if x.peek(Op::LBracket) {
            x.p += 1;
            let i = self.expr(x, 1);
            x.p += 2;
            let Some(i) = i.as_i64() else { return zero };
            if known { self.gmem(g, i) } else { self.cell(g, i).last.clone() }
        } else {
            x.p += 1;
            if known { self.greg(g) } else { self.syms[g].glast.clone() }
        };
        if known { Val::flag(a != Val::Unknown) } else { a.unclassed() }
    }

    /// `file(PATH)`: the file's bytes, read once per world.
    fn file(&mut self, f: &[u8]) -> Val {
        self.sy(f);
        if !self.files.contains_key(f) {
            let d = (self.ctx.borrow().read)(f).map(Rc::from);
            self.files.insert(f.to_vec(), d);
        }
        match self.files[f].clone() {
            Some(d) => Val::Bytes(d),
            None => {
                self.err([&b"cannot read "[..], f].concat());
                Val::Unknown
            }
        }
    }

    fn binary(&mut self, op: Op, a: Val, b: Val) -> Val {
        let (Val::Int(a), Val::Int(b)) = (a, b) else { return Val::Unknown };
        let (x, y) = (a.v, b.v);
        // Position arithmetic (SPEC 6): pos + num, pos - num, pos - pos.
        if op == Op::Plus && !(a.pos && b.pos) {
            return Val::Int(Int { v: x.wrapping_add(y), pos: a.pos || b.pos, cls: None });
        }
        if op == Op::Minus && (a.pos || !b.pos) {
            return Val::Int(Int { v: x.wrapping_sub(y), pos: a.pos && !b.pos, cls: None });
        }
        Val::num(match op {
            Op::EqEq => (x == y) as i64,
            Op::Ne => (x != y) as i64,
            Op::Lt => (x < y) as i64,
            Op::Le => (x <= y) as i64,
            Op::Gt => (x > y) as i64,
            Op::Ge => (x >= y) as i64,
            Op::Pipe => x | y,
            Op::Caret => x ^ y,
            Op::Amp => x & y,
            Op::Shl | Op::Shr => {
                if !(0..=63).contains(&y) {
                    self.err("shift out of range");
                    return Val::Unknown;
                }
                if op == Op::Shl { x.wrapping_shl(y as u32) } else { x >> y }
            }
            Op::Plus => x.wrapping_add(y),
            Op::Minus => x.wrapping_sub(y),
            Op::Star => x.wrapping_mul(y),
            _ if y == 0 => {
                self.err("division by zero");
                return Val::Unknown;
            }
            Op::Slash => x.wrapping_div(y),
            _ => x.wrapping_rem(y),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::items;
    use crate::token::{Op, Tok};

    #[test]
    fn items_split_at_depth_zero() {
        let c = Tok::Op(Op::Comma);
        let t = [Tok::Num(1), c.clone(), Tok::Op(Op::LParen), Tok::Num(2), c.clone(), Tok::Num(3), Tok::Op(Op::RParen), c];
        let lens: Vec<usize> = items(&t).map(|i| i.len()).collect();
        assert_eq!(lens, [1, 5, 0]);
        assert_eq!(items(&[]).count(), 1);
    }
}
