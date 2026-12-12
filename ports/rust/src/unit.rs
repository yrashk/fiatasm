//! Isolated units (SPEC 10.2, fiat0 `load_unit`): `use "path" as NAME` builds the file as a
//! separate program and exposes its bytes and its exported names.
//!
//! Layer: L1, run at load time. Invariants: a unit shares only the context (arguments,
//! file device) with its user; exports are the unit's decreed integer names without `.` or
//! `~`, added as `let NAME.EXPORT = V` lines in bytewise name order (docs/MODEL.md), never
//! symbol or hash order (AGENTS rule 5); a unit's diagnostics fail the whole build.

use crate::error::{Error, Result};
use crate::ids::SymId;
use crate::token::{Op, Tok, Where};
use crate::world::{kw, SrcLine, Val, World};
use std::rc::Rc;

impl World {
    /// Build the unit at `path` and bind it to `prefix`; its exports become lines at `at`.
    pub(crate) fn load_unit(&mut self, path: &[u8], prefix: SymId, depth: i32, at: &Where) -> Result<()> {
        let mut u = World::new(self.ctx.clone());
        u.load(path, depth)?;
        let mut top = Vec::new();
        u.parse(&mut top, 0, false)?;
        u.settle(&top, None)?;
        if !u.errs.is_empty() {
            return Err(Error::Diagnostics(u.errs));
        }
        self.syms[prefix].unit_bytes = Some(Rc::from(&u.out[..]));
        let mut exports: Vec<_> = u
            .syms
            .iter()
            .filter(|s| s.round == u.round && !s.name.contains(&b'.') && !s.name.contains(&b'~'))
            .filter_map(|s| match s.val {
                Val::Int(i) => Some((&s.name, i)),
                _ => None,
            })
            .collect();
        exports.sort_by(|a, b| a.0.cmp(b.0));
        for (name, v) in exports {
            let q = [&self.syms[prefix].name[..], b".", name].concat();
            let mut ts = vec![Tok::Id(kw::LET, false), Tok::Id(self.sy(&q), false)];
            if let Some(c) = v.cls {
                ts.extend([Tok::Op(Op::Colon), Tok::Id(self.sy(&u.syms[c].name), false)]);
            }
            ts.extend([Tok::Op(Op::Assign), Tok::Num(v.v)]);
            self.lines.push(SrcLine { toks: ts.into(), at: at.clone() });
        }
        Ok(())
    }
}
