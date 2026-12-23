//! Fiat engine in Rust: a port of `seed/fiat0.c` (SPEC.md sections 1-6, 10.2, 12 and 15).
//!
//! Layer: port L0 (tokens) to L4 (generated code), see `docs/PORTS.md`. Invariants: output
//! is byte-identical to `build/fiat0`; every value is a wrapping `i64`; no hash-map iteration
//! order reaches output; every file read goes through one injectable `Reader`; user errors
//! are `Error` values, never panics.
//!
//! Load, link and run are separate: [`parse_program`] (or [`load_program`] and
//! [`link_program`]) builds the model, [`run_program`] settles it, [`assemble`] does both.
//!
//! Modules, in pipeline order:
//!
//! | module | what |
//! |---|---|
//! | `token`, `lexer` | SPEC 2 tokens, operators, locations; one line to tokens |
//! | `loader`, `unit` | files, includes, meanings and declarations; `use` units |
//! | `parser` | lines to nodes, rules and shapes |
//! | `world`, `ids` | the model's data and the settling state; typed arena ids |
//! | `eval` | expressions, names and ghosts |
//! | `pattern` | captures, matching, instantiation |
//! | `shapes` | shape windows |
//! | `settle` | statements, rules, rounds |
//! | `model`, `codegen`, `built`, `genrun` | model dump (L1), generated code (L4) |
//! | `query` | queries (L3): expansion trees, rule lookup |
//! | `ruledb` | rule database (L3): forms learned by probing a library |
//! | `encoder` | encoders generated from a rule database (L4, docs/ENCODERS.md) |
//! | `meanings`, `ieee754`, `simulate`, `smt` | meanings read, bound, run and exported to SMT-LIB2 (L5, docs/SIMULATE.md) |
//!
//! Where `fiat0.c`'s functions went:
//!
//! | fiat0 | here |
//! |---|---|
//! | `lex` | `World::lex` (lexer) |
//! | `load` | `World::load` (loader) |
//! | `parse`, `pattern` | `World::parse`, `parse_rule`, `parse_shape`, `pattern` (parser) |
//! | `match`, `inst` | `World::match_pattern`, `World::inst` (pattern) |
//! | `eval`, `atom`, `binary` | `World::eval`, `atom`, `atom_name`, `binary` (eval) |
//! | `window`, `fit`, `allowed`, `apply_shape` | `World::window`, `fit`, `allowed`, `apply_shape` (shapes) |
//! | `run`, `exec`, `apply`, `set_ghost` | `World::run`, `exec`, `apply`, `set_ghost` (settle) |
//! | `settle_nodes` | `World::settle`, `round_once`, `note_changes` (settle) |
//! | `load_unit` | `World::load_unit` (unit) |
//! | `die`, `ERR` | `Error::fatal`, `World::err` (error, world) |

#![warn(missing_docs)]

pub mod built;
pub mod codegen;
pub mod encoder;
mod error;
mod eval;
pub mod function;
pub mod genrun;
mod ids;
mod ieee754;
mod lexer;
mod loader;
pub mod meaning;
mod meanings;
mod model;
mod parser;
mod pattern;
mod query;
pub mod ruledb;
mod settle;
mod shapes;
pub mod simulate;
mod smt;
mod token;
mod unit;
mod world;

pub use error::{Error, Result};
pub use ids::{Arena, Id, MeaningId, NodeId, RuleId, ShapeId, SymId};
pub use model::{dump_model, render, rule_id};
pub use query::query;
pub use token::{Bytes, Op, Tok, Where};
pub use world::{
    head, kw, read_file, Arm, Ctx, Extra, Int, Meaning, Node, NodeKind, Not, Pat, Reader, Rule, Shape, ShapeLine,
    Notes, Sym, Val, World,
};

use std::cell::RefCell;
use std::rc::Rc;

/// A parsed program: the world, its top-level nodes, its overlay nodes and the oldest overlay
/// shape (`None` without overlay shapes), linked and ready to run.
pub type Parsed = (World, Vec<NodeId>, Vec<NodeId>, Option<ShapeId>);

/// Load, parse and link a program and its overlays without running it.
pub fn parse_program(path: &[u8], args: Vec<Vec<u8>>, overlays: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Parsed> {
    let (mut w, top, over) = load_program(path, args, overlays, read)?;
    let lastover = link_program(&mut w, &over)?;
    Ok((w, top, over, lastover))
}

/// The model before linking: the world, top-level nodes and overlay nodes, as loading
/// gives them (what `fiat-rust --emit-code` writes and `built::program` rebuilds).
pub fn load_program(
    path: &[u8],
    args: Vec<Vec<u8>>,
    overlays: Vec<Vec<u8>>,
    read: Option<Reader>,
) -> Result<(World, Vec<NodeId>, Vec<NodeId>)> {
    let ctx = Rc::new(RefCell::new(Ctx::new(read)));
    let mut w = World::new(ctx.clone());
    w.load(path, 0)?;
    let mut top = Vec::new();
    w.parse(&mut top, 0, false)?;
    ctx.borrow_mut().args = args;
    ctx.borrow_mut().loading_overlay = true;
    let mut over = Vec::new();
    let files: Vec<Vec<u8>> = ctx.borrow().src_overs.iter().cloned().chain(overlays).collect();
    for p in files {
        w.lines.clear();
        w.meant.clear();
        w.notes.clear();
        w.load(&p, 0)?;
        w.parse(&mut over, 0, false)?;
    }
    ctx.borrow_mut().loading_overlay = false;
    Ok((w, top, over))
}

/// Put overlay rules and shapes above the program's (SPEC 12). Returns the oldest overlay
/// shape, which `settle` links to the program's newest shape each round.
pub fn link_program(w: &mut World, over: &[NodeId]) -> Result<Option<ShapeId>> {
    for &n in over {
        match w.nodes[n].kind {
            NodeKind::Rule(r) => {
                let h = w.rules[r].head();
                w.rules[r].over = true;
                w.rules[r].older = w.syms[h].over;
                w.syms[h].over = Some(r);
            }
            NodeKind::Shape(s) => {
                w.shapes[s].older = w.overshapes;
                w.overshapes = Some(s);
            }
            _ => return Err(Error::fatal(&w.nodes[n].at, "an overlay holds only rules")),
        }
    }
    let mut lastover = w.overshapes;
    while let Some(o) = lastover.and_then(|l| w.shapes[l].older) {
        lastover = Some(o);
    }
    Ok(lastover)
}

/// Settle a linked program: the image, or its diagnostics.
pub fn run_program(mut w: World, top: &[NodeId], lastover: Option<ShapeId>) -> Result<Vec<u8>> {
    settle_program(&mut w, top, lastover)
}

/// Settle a linked program in place: the image, or its diagnostics; the world stays for queries.
pub(crate) fn settle_program(w: &mut World, top: &[NodeId], lastover: Option<ShapeId>) -> Result<Vec<u8>> {
    w.settle(top, lastover)?;
    if !w.errs.is_empty() {
        return Err(Error::Diagnostics(std::mem::take(&mut w.errs)));
    }
    Ok(std::mem::take(&mut w.out))
}

/// Parse Fiat source `src` under virtual filename `name` and append its top-level nodes to `top`
/// (on a program from [`parse_program`], [`load_program`] or [`built::program`]).
/// Any `include` or `use` resolves through `w`'s existing reader.
pub fn append_source(w: &mut World, top: &mut Vec<NodeId>, name: &[u8], src: &[u8]) -> Result<()> {
    let prev = std::mem::replace(&mut w.ctx.borrow_mut().read, Box::new(|_| None));
    let prev_cell: Rc<RefCell<Option<Reader>>> = Rc::new(RefCell::new(Some(prev)));
    let prev_use = prev_cell.clone();
    let target = name.to_vec();
    let body = src.to_vec();
    w.ctx.borrow_mut().read = Box::new(move |p: &[u8]| {
        if p == target.as_slice() {
            Some(body.clone())
        } else {
            prev_use.borrow().as_ref().and_then(|r| r(p))
        }
    });
    w.lines.clear();
    w.meant.clear();
    w.notes.clear();
    let res = w.load(name, 0).and_then(|()| w.parse(top, 0, false)).map(|_| ());
    if let Some(orig) = prev_cell.borrow_mut().take() {
        w.ctx.borrow_mut().read = orig;
    }
    res
}

/// Assemble the file at `path` with extra arguments and overlay files. Returns the image.
/// `read` serves file contents; `None` reads the file system.
pub fn assemble(path: &[u8], args: Vec<Vec<u8>>, overlays: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>> {
    let (w, top, _, lastover) = parse_program(path, args, overlays, read)?;
    run_program(w, &top, lastover)
}

#[cfg(test)]
mod tests {
    use super::{assemble, Error, Reader};

    fn files(fs: &'static [(&'static str, &'static str)]) -> Option<Reader> {
        Some(Box::new(move |p: &[u8]| fs.iter().find(|f| f.0.as_bytes() == p).map(|f| f.1.as_bytes().to_vec())))
    }

    #[test]
    fn assembles_from_a_virtual_file() {
        // `n` is a forward reference: it settles in the second round.
        let src = "rule twice x => emit 1, x, x\nstart:\ntwice 7\nemit 1, n\nstop:\nlet n = stop - start\n";
        let r = assemble(b"m.fi", vec![], vec![], files(Box::leak(Box::new([("m.fi", src)]))));
        assert_eq!(r, Ok(vec![7, 7, 3]));
    }

    #[test]
    fn errors_are_values() {
        let r = assemble(b"m.fi", vec![], vec![], files(&[("m.fi", "frob 1\n")]));
        assert_eq!(r, Err(Error::Diagnostics(vec![b"m.fi:1: no rule: frob".to_vec()])));
        let r = assemble(b"m.fi", vec![], vec![], files(&[("m.fi", "end\n")]));
        assert_eq!(r.unwrap_err().to_string(), "m.fi:1: stray end");
        let r = assemble(b"none.fi", vec![], vec![], files(&[]));
        assert_eq!(r.unwrap_err().report(), b"fiat: cannot read none.fi\n");
    }
}
