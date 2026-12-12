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
        let first = self.ctx.borrow().src_overs.len();
        // a unit is a world of its own, wherever its `use` stands
        let outer = std::mem::replace(&mut self.ctx.borrow_mut().loading_overlay, false);
        u.load(path, depth)?;
        let mut top = Vec::new();
        u.parse(&mut top, 0, false)?;
        // the unit's own `with` overlays apply inside it only (SPEC 10.2)
        let files: Vec<Vec<u8>> = self.ctx.borrow_mut().src_overs.split_off(first);
        self.ctx.borrow_mut().loading_overlay = true;
        let mut over = Vec::new();
        for p in files {
            u.lines.clear();
            u.meant.clear();
            u.notes.clear();
            u.load(&p, 0)?;
            u.parse(&mut over, 0, false)?;
        }
        self.ctx.borrow_mut().loading_overlay = outer;
        let last = crate::link_program(&mut u, &over)?;
        u.settle(&top, last)?;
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
