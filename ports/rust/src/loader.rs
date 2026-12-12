//! Loading (fiat0 `load`): a file and its includes to lexed lines, `use` units built.
//!
//! Layer: L1. Invariants: every read goes through `Ctx::read`; `include` and `use` lines never
//! reach `lines`; meanings and `state`/`slice` lines (SPEC 15) are recorded for tools but never
//! reach `lines` either. A meaning attaches to the closest preceding `rule NAME` header line
//! (annotations, declarations and the rule's own block may come between). Annotations stack
//! onto the next line pushed to `lines` (`notes`); those above a `means`, `state`, `slice`,
//! `include` or `use` line are dropped, as the model keeps them on rules, arms and shapes only.

use crate::error::{Error, Result};
use crate::ids::MeaningId;
use crate::token::{Bytes, Op, Tok, Where};
use crate::world::{kw, Extra, Meaning, SrcLine, World};
use std::rc::Rc;

/// `rel` relative to the directory of `base`, unless absolute.
pub(crate) fn resolve(base: &[u8], rel: &[u8]) -> Vec<u8> {
    match base.iter().rposition(|&c| c == b'/') {
        Some(sl) if !rel.starts_with(b"/") => [&base[..=sl], rel].concat(),
        _ => rel.to_vec(),
    }
}

impl World {
    /// Load `path` and its includes into the line buffer; `depth` counts include nesting.
    pub fn load(&mut self, path: &[u8], depth: i32) -> Result<()> {
        let read = (self.ctx.borrow().read)(path);
        let Some(data) = read else {
            return Err(Error::fatal(&Where::default(), format!("cannot read {}", String::from_utf8_lossy(path))));
        };
        let own: Bytes = Rc::from(path);
        if depth > 64 {
            return Err(Error::fatal(&Where::new(Some(own), 1), "include cycle"));
        }
        self.sy(path);
        // `means_depth`: nesting inside a meaning's block (0 outside), whose lines go to `meaning`.
        // `last`: the index in `lines` of the rule header an attached meaning would follow;
        // `rule_depth`: nesting inside that rule's block.
        let (mut means_depth, mut line) = (0i64, 0i64);
        let (mut last, mut rule_depth, mut meaning): (Option<usize>, i64, Option<MeaningId>) = (None, 0, None);
        // `pending`: annotations waiting for the line they describe.
        let mut pending: Vec<Rc<[Tok]>> = Vec::new();
        for raw in data.split(|&c| c == b'\n') {
            line += 1;
            let at = Where::new(Some(own.clone()), line);
            let t: Rc<[Tok]> = Rc::from(self.lex(raw, &at)?);
            if t.is_empty() {
                continue;
            }
            let h = t[0].sym();
            if means_depth != 0 {
                means_depth += (h == Some(kw::IF)) as i64 - (h == Some(kw::END)) as i64;
                if let Some(m) = meaning.filter(|_| means_depth != 0) {
                    self.meanings[m].lines.push(t);
                }
                continue;
            }
            if matches!(h, Some(kw::MEANS | kw::STATE | kw::SLICE)) && !(t.len() == 2 && t[1].is_op(Op::Colon)) {
                pending.clear();
                self.meaning_or_decl(&t, at, &mut last, &mut means_depth, &mut meaning)?;
                continue;
            }
            if t[0].is_op(Op::At) {
                if t.len() < 2 || t[1].sym().is_none() {
                    return Err(Error::fatal(&at, "an annotation is @word ..."));
                }
                pending.push(t);
                continue;
            }
            let arrow = t.iter().any(|x| x.is_op(Op::Arrow));
            if rule_depth != 0 {
                if h == Some(kw::IF) || (h == Some(kw::RULE) && !arrow) {
                    rule_depth += 1;
                } else if h == Some(kw::END) {
                    rule_depth -= 1;
                }
            } else if h == Some(kw::RULE) && t.len() > 1 {
                // A rule line is never an include or use: it is pushed at this index below.
                last = Some(self.lines.len());
                rule_depth = !arrow as i64;
            } else {
                last = None;
            }
            if matches!(h, Some(kw::INCLUDE | kw::USE)) {
                pending.clear();
            }
            match h {
                Some(kw::INCLUDE) => {
                    let [_, Tok::Str(s)] = &t[..] else {
                        return Err(Error::fatal(&at, "include \"path\""));
                    };
                    self.load(&resolve(path, s), depth + 1)?;
                    continue;
                }
                Some(kw::USE) if t.len() >= 2 && matches!(t[1], Tok::Str(_)) => {
                    let [_, Tok::Str(s), a, Tok::Id(name, _)] = &t[..] else {
                        return Err(Error::fatal(&at, "use \"path\" as NAME"));
                    };
                    if !a.is_sym(kw::AS) {
                        return Err(Error::fatal(&at, "use \"path\" as NAME"));
                    }
                    self.load_unit(&resolve(path, s), *name, depth + 1, &at)?;
                    continue;
                }
                _ => {}
            }
            if !pending.is_empty() {
                self.notes.insert(self.lines.len(), std::mem::take(&mut pending).into());
            }
            self.lines.push(SrcLine { toks: t, at });
        }
        if means_depth != 0 {
            return Err(Error::fatal(&Where::new(Some(own), line), "means without end"));
        }
        Ok(())
    }

    /// A `means`, `state` or `slice` line: record it, opening a meaning block if it has one.
    fn meaning_or_decl(
        &mut self,
        t: &Rc<[Tok]>,
        at: Where,
        last: &mut Option<usize>,
        means_depth: &mut i64,
        meaning: &mut Option<MeaningId>,
    ) -> Result<()> {
        let h = t[0].sym().unwrap_or(kw::EMPTY);
        *means_depth = (h == kw::MEANS && (t.len() == 1 || t[t.len() - 1].is_op(Op::Arrow))) as i64;
        if h != kw::MEANS {
            self.extras.push(Extra::Decl(h, Rc::from(&t[1..]), at));
            return Ok(());
        }
        let arrow = t.iter().position(|x| x.is_op(Op::Arrow));
        let mut mn = Meaning { pat: None, lines: Vec::new(), at: at.clone() };
        match arrow {
            Some(a) => {
                if a + 1 < t.len() {
                    mn.lines.push(Rc::from(&t[a + 1..]));
                }
                // fiat0 skips meanings unread: a malformed pattern is dropped, no error
                if a > 1 && t[1].sym().is_some() {
                    mn.pat = Some(self.pattern(&t[1..a], &at)?);
                }
            }
            None if t.len() > 1 => mn.lines.push(Rc::from(&t[1..])),
            None => {}
        }
        let standalone = mn.pat.is_some();
        let m = self.meanings.push(mn);
        *meaning = Some(m);
        if standalone {
            self.extras.push(Extra::Means(m));
        } else if arrow.is_none() {
            match *last {
                Some(l) if !self.meant.contains_key(&l) => {
                    self.meant.insert(l, m);
                }
                _ => self.extras.push(Extra::Means(m)), // follows no rule, or a rule that has one
            }
        }
        *last = None;
        Ok(())
    }
}
