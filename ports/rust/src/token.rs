//! Tokens (SPEC 2) and source locations: the lexer's output and every later stage's input.
//!
//! Layer: L0. Invariants: `Op::ALL` lists every operator in a fixed order (two-character
//! operators, one-character ones, then NUL); generated code stores an operator as its index
//! there. `Tok::Id` carries an interned symbol and whether `inst` already scoped it.

use crate::ids::SymId;
use std::fmt;
use std::rc::Rc;

/// Shared immutable bytes: file names, string tokens, unit images.
pub type Bytes = Rc<[u8]>;

macro_rules! ops {
    ($($name:ident = $text:literal,)*) => {
        /// An operator token (SPEC 2).
        #[derive(Clone, Copy, PartialEq, Eq, Hash, Debug)]
        pub enum Op { $(#[doc = concat!("`", $text, "`")] $name,)* }
        impl Op {
            /// Every operator, in index order.
            pub const ALL: &'static [Op] = &[$(Op::$name,)*];
            /// The operator as written.
            pub fn as_str(self) -> &'static str {
                match self { $(Op::$name => $text,)* }
            }
        }
    };
}

ops! {
    Arrow = "=>", Shl = "<<", Shr = ">>", EqEq = "==", Ne = "!=", Le = "<=", Ge = ">=",
    Minus = "-", Plus = "+", Star = "*", Slash = "/", Percent = "%", Amp = "&", Pipe = "|",
    Caret = "^", Tilde = "~", Bang = "!", Lt = "<", Gt = ">", Assign = "=", LParen = "(",
    RParen = ")", LBracket = "[", RBracket = "]", Comma = ",", Colon = ":", Dollar = "$",
    At = "@", Hash = "#", LBrace = "{", RBrace = "}", Question = "?", Nul = "\0",
}

impl Op {
    /// Position in `Op::ALL`.
    pub fn index(self) -> usize {
        self as usize
    }
    /// The operator at `i` in `Op::ALL`.
    pub fn from_index(i: usize) -> Option<Op> {
        Op::ALL.get(i).copied()
    }
    /// The two-character operator `a b`, if any.
    pub fn two(a: u8, b: u8) -> Option<Op> {
        Some(match (a, b) {
            (b'=', b'>') => Op::Arrow,
            (b'<', b'<') => Op::Shl,
            (b'>', b'>') => Op::Shr,
            (b'=', b'=') => Op::EqEq,
            (b'!', b'=') => Op::Ne,
            (b'<', b'=') => Op::Le,
            (b'>', b'=') => Op::Ge,
            _ => return None,
        })
    }
    /// The one-character operator `c` (NUL included), if any.
    pub fn one(c: u8) -> Option<Op> {
        Op::ALL[7..].iter().copied().find(|o| o.as_str().as_bytes()[0] == c)
    }
    /// Binding power in expressions: 0 for operators that do not combine two values.
    pub fn prec(self) -> i32 {
        match self {
            Op::EqEq | Op::Ne | Op::Lt | Op::Le | Op::Gt | Op::Ge => 1,
            Op::Pipe => 2,
            Op::Caret => 3,
            Op::Amp => 4,
            Op::Shl | Op::Shr => 5,
            Op::Plus | Op::Minus => 6,
            Op::Star | Op::Slash | Op::Percent => 7,
            _ => 0,
        }
    }
}

impl fmt::Display for Op {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// A token.
#[derive(Clone, Debug)]
pub enum Tok {
    /// A number; literals wrap to 64 bits.
    Num(i64),
    /// A string literal's bytes.
    Str(Bytes),
    /// A name; the flag is true for a `.local` already given its scope by `inst`.
    Id(SymId, bool),
    /// An operator.
    Op(Op),
    /// A position (`$` put in by `inst`).
    Pos(i64),
    /// A multi-token capture put in by `inst`, evaluated as if parenthesised.
    Grp(Rc<[Tok]>),
}

impl Tok {
    /// The symbol of a name token.
    #[inline]
    pub fn sym(&self) -> Option<SymId> {
        match *self {
            Tok::Id(s, _) => Some(s),
            _ => None,
        }
    }
    /// True for the name `s`.
    #[inline]
    pub fn is_sym(&self, s: SymId) -> bool {
        matches!(*self, Tok::Id(x, _) if x == s)
    }
    /// True for the operator `o`.
    #[inline]
    pub fn is_op(&self, o: Op) -> bool {
        matches!(*self, Tok::Op(x) if x == o)
    }
    /// True for `,`, `[` and `]`: where a group may be spliced in bare.
    pub fn is_edge(&self) -> bool {
        matches!(self, Tok::Op(Op::Comma | Op::LBracket | Op::RBracket))
    }
    /// Token equality, ignoring the scoped flag; the operator `exclude` never matches.
    pub fn same(&self, other: &Tok, exclude: Option<Op>) -> bool {
        match (self, other) {
            (Tok::Num(p), Tok::Num(q)) | (Tok::Pos(p), Tok::Pos(q)) => p == q,
            (Tok::Id(p, _), Tok::Id(q, _)) => p == q,
            (Tok::Op(p), Tok::Op(q)) => p == q && Some(*p) != exclude,
            (Tok::Str(p), Tok::Str(q)) => p == q,
            (Tok::Grp(p), Tok::Grp(q)) => same(p, q, exclude),
            _ => false,
        }
    }
}

/// Token-list equality (`Tok::same` pairwise).
pub fn same(a: &[Tok], b: &[Tok], exclude: Option<Op>) -> bool {
    a.len() == b.len() && a.iter().zip(b).all(|(x, y)| x.same(y, exclude))
}

/// A source location: file and 1-based line; no file for synthesised places.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Where {
    /// The file, as named when loaded.
    pub file: Option<Bytes>,
    /// The line, from 1.
    pub line: i64,
}

impl Where {
    /// Line `line` of `file`.
    pub fn new(file: Option<Bytes>, line: i64) -> Where {
        Where { file, line }
    }
}

#[cfg(test)]
mod tests {
    use super::Op;

    #[test]
    fn op_table_round_trips() {
        for (i, &o) in Op::ALL.iter().enumerate() {
            assert_eq!(o.index(), i);
            assert_eq!(Op::from_index(i), Some(o));
            let b = o.as_str().as_bytes();
            let back = if b.len() == 2 { Op::two(b[0], b[1]) } else { Op::one(b[0]) };
            assert_eq!(back, Some(o));
        }
        assert_eq!(Op::from_index(Op::ALL.len()), None);
    }
}
