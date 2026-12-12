//! The lexer (SPEC 2, fiat0 `lex`): one source line to tokens.
//!
//! Layer: L0. Invariants: number literals wrap to 64 bits (`-9223372036854775808` is `-`
//! applied to a wrapped literal); `;` starts a comment; names are interned as they are read.

use crate::error::{Error, Result};
use crate::token::{Op, Tok, Where};
use crate::world::World;
use std::rc::Rc;

/// A name character.
fn idc(c: u8) -> bool {
    c.is_ascii_alphanumeric() || c == b'_' || c == b'.'
}

/// The digit value of `c` in base 16, or 99.
fn digit(c: u8) -> u32 {
    (c as char).to_digit(16).unwrap_or(99)
}

impl World {
    /// The tokens of one source line; `at` places a fatal error.
    pub fn lex(&mut self, s: &[u8], at: &Where) -> Result<Vec<Tok>> {
        let mut o = Vec::new();
        let (mut i, e) = (0, s.len());
        while i < e {
            let c = s[i];
            if matches!(c, b' ' | b'\t' | b'\r') {
                i += 1;
                continue;
            }
            if c == b';' {
                break;
            }
            if c.is_ascii_digit() {
                let (mut base, mut d) = (10u32, i);
                if c == b'0' && i + 2 < e && s[i + 1] | 32 == b'x' && (digit(s[i + 2]) < 16 || s[i + 2] == b'_') {
                    (base, d) = (16, i + 2);
                } else if c == b'0' && i + 2 < e && s[i + 1] | 32 == b'b' && matches!(s[i + 2], b'0' | b'1' | b'_') {
                    (base, d) = (2, i + 2);
                }
                let mut v: u64 = 0;
                while d < e && (s[d] == b'_' || digit(s[d]) < base) {
                    if s[d] != b'_' {
                        v = v.wrapping_mul(base as u64).wrapping_add(digit(s[d]) as u64);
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
                let Some(j) = s[i + 1..].iter().position(|&x| x == b'"') else {
                    return Err(Error::fatal(at, "bad character '\"'"));
                };
                let j = i + 1 + j;
                o.push(Tok::Str(Rc::from(&s[i + 1..j])));
                i = j + 1;
            } else if c == b'\'' && i + 2 < e && s[i + 1] != b'\'' && s[i + 2] == b'\'' {
                o.push(Tok::Num(s[i + 1] as i64));
                i += 3;
            } else if let Some(op) = s.get(i + 1).and_then(|&d| Op::two(c, d)) {
                o.push(Tok::Op(op));
                i += 2;
            } else if let Some(op) = Op::one(c) {
                o.push(Tok::Op(op));
                i += 1;
            } else {
                return Err(Error::fatal(at, "bad character"));
            }
        }
        Ok(o)
    }
}

#[cfg(test)]
mod tests {
    use crate::token::{Op, Tok, Where};
    use crate::world::{Ctx, World};
    use std::cell::RefCell;
    use std::rc::Rc;

    #[test]
    fn literals_wrap_and_ops_split() {
        let mut w = World::new(Rc::new(RefCell::new(Ctx::new(None))));
        let t = w.lex(b"-9223372036854775808 0x_ff 'a' <<= ; x", &Where::default()).unwrap();
        assert!(matches!(t[0], Tok::Op(Op::Minus)));
        assert!(matches!(t[1], Tok::Num(i64::MIN)));
        assert!(matches!(t[2], Tok::Num(255)));
        assert!(matches!(t[3], Tok::Num(97)));
        assert!(matches!(t[4], Tok::Op(Op::Shl)));
        assert!(matches!(t[5], Tok::Op(Op::Assign)));
        assert_eq!(t.len(), 6);
        assert!(w.lex(b"`", &Where::default()).is_err());
    }
}
