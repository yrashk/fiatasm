//! L3 queries (docs/QUERY.md): what a program's rules do, as canonical text, mirroring
//! `ports/python/fiat/query.py`.
//!
//! Layer: port L3, over the engine (L2) and the model dump (L1), whose token printing and
//! identities it reuses. Queries:
//!
//! | query | answer |
//! |---|---|
//! | `encode TEXT` | TEXT appended as a new last line: its bytes and its expansion tree |
//! | `line FILE:LINE` | the expansion trees of the top-level statements at FILE:LINE |
//! | `rules HEAD` | the rules for HEAD in the order `apply` tries them |
//! | `class NAME` | the rules with a capture of class NAME, in model order |
//! | `show ID` | the model of the rules and shapes whose identity is ID |
//!
//! Recording is free when no query runs: `World::trace` is `None`, and `exec`, `apply_shape`
//! and the arm choice in `apply` each check it once. With a [`Trace`], statements and shape
//! applications push frames, and `apply` names the rule and arm on the innermost one.
//! Invariant: trees describe the final round, the one whose bytes are the image; a root
//! frame (pushed with an empty stack) carries its top-level statement's location.

use crate::error::{Error, Result};
use crate::ids::{NodeId, RuleId, ShapeId};
use crate::model::{node, place, rule_key, shape_key, toks, Line};
use crate::token::{Tok, Where};
use crate::world::{read_file, NodeKind, Pat, Reader, World};
use crate::{parse_program, settle_program};

const VERSION: &[u8] = b"fiat-query 1";

/// What a frame records: a statement as instantiated, or a shape and how many statements it took.
pub(crate) enum Step {
    /// A statement's instantiated tokens.
    Stmt(Vec<Tok>),
    /// A shape and the statements its window covers.
    Shape(ShapeId, usize),
}

/// One statement or shape application in the expansion tree.
pub(crate) struct Frame {
    pub(crate) step: Step,
    /// `$` when it began.
    at: i64,
    /// Its bytes: `out[out0..out1]`.
    pub(crate) out0: usize,
    pub(crate) out1: usize,
    /// The rule that took a statement and the arm's index in it.
    pub(crate) rule: Option<(RuleId, usize)>,
    /// Indexes of the frames it ran, in order.
    pub(crate) kids: Vec<usize>,
    /// A root's top-level statement location.
    pub(crate) place: Option<Where>,
}

/// The expansion tree of the round that runs; a new round's first root drops the last.
#[derive(Default)]
pub(crate) struct Trace {
    pub(crate) frames: Vec<Frame>,
    stack: Vec<usize>,
    pub(crate) roots: Vec<usize>,
    round: i64,
}

impl Trace {
    /// The innermost statement was taken by arm `arm` (index within the rule) of rule `r`.
    pub(crate) fn rule(&mut self, r: RuleId, arm: usize) {
        if let Some(&f) = self.stack.last() {
            self.frames[f].rule = Some((r, arm));
        }
    }
}

impl World {
    /// Run `f` inside a new frame for `step` (only called with a trace).
    pub(crate) fn traced(&mut self, step: Step, f: impl FnOnce(&mut World) -> Result<()>) -> Result<()> {
        let (round, at, out0) = (self.round, self.pos, self.out.len());
        let place = self.at.clone();
        let tr = self.trace.as_deref_mut().expect("traced without a trace");
        let root = tr.stack.is_empty();
        if root && tr.round != round {
            // A new round: the last round's tree is not the image's.
            tr.round = round;
            tr.frames.clear();
            tr.roots.clear();
        }
        let i = tr.frames.len();
        match tr.stack.last() {
            Some(&p) => tr.frames[p].kids.push(i),
            None => tr.roots.push(i),
        }
        let place = root.then_some(place);
        tr.frames.push(Frame { step, at, out0, out1: out0, rule: None, kids: Vec::new(), place });
        tr.stack.push(i);
        let r = f(self);
        let end = self.out.len();
        let tr = self.trace.as_deref_mut().expect("traced without a trace");
        if let Some(i) = tr.stack.pop() {
            tr.frames[i].out1 = end;
        }
        r
    }
}

/// Settle the program with a trace: the world, its trace and the image.
fn run_traced(path: &[u8], args: Vec<Vec<u8>>, overs: Vec<Vec<u8>>, read: Option<Reader>) -> Result<(World, Trace, Vec<u8>)> {
    let (mut w, top, _, last) = parse_program(path, args, overs, read)?;
    w.trace = Some(Box::default());
    let image = settle_program(&mut w, &top, last)?;
    let tr = *w.trace.take().expect("the trace");
    Ok((w, tr, image))
}

fn cat(parts: &[&[u8]]) -> Line {
    parts.concat()
}

/// `l` without trailing spaces.
fn rstrip(mut l: Line) -> Line {
    while l.last() == Some(&b' ') {
        l.pop();
    }
    l
}

fn frame_lines(w: &World, tr: &Trace, f: usize, ind: usize, out: &mut Vec<Line>) {
    let f = &tr.frames[f];
    let sp = vec![b' '; 2 * ind];
    let at = format!("0x{:x} +{}", f.at as u64, f.out1 - f.out0);
    let deeper = match &f.step {
        Step::Shape(s, covers) => {
            out.push(cat(&[&sp, b"shape ", &shape_key(w, *s), b" ", at.as_bytes(), format!(" covers {}", covers).as_bytes()]));
            ind + 1
        }
        Step::Stmt(t) => {
            out.push(rstrip(cat(&[&sp, b"stmt ", at.as_bytes(), b" ", &toks(w, t)])));
            match f.rule {
                Some((r, arm)) => {
                    out.push(cat(&[&sp, b"  rule ", &rule_key(w, r), format!(" arm {}", arm).as_bytes()]));
                    ind + 2
                }
                None => ind + 1,
            }
        }
    };
    for &k in &f.kids {
        frame_lines(w, tr, k, deeper, out);
    }
}

/// The bytes and trees of the roots at `file:line`.
fn trees(w: &World, tr: &Trace, image: &[u8], file: &[u8], line: i64, out: &mut Vec<Line>) {
    let roots: Vec<usize> = tr
        .roots
        .iter()
        .copied()
        .filter(|&f| tr.frames[f].place.as_ref().is_some_and(|p| p.line == line && p.file.as_deref() == Some(file)))
        .collect();
    let mut l = b"bytes".to_vec();
    for &f in &roots {
        for b in &image[tr.frames[f].out0..tr.frames[f].out1] {
            l.extend_from_slice(format!(" {:02x}", b).as_bytes());
        }
    }
    out.push(l);
    for f in roots {
        frame_lines(w, tr, f, 0, out);
    }
}

/// Every rule and shape node, nested ones included, in model order.
pub(crate) fn walk(w: &World, nodes: &[NodeId], out: &mut Vec<NodeId>) {
    for &n in nodes {
        match &w.nodes[n].kind {
            NodeKind::Rule(_) | NodeKind::Shape(_) => out.push(n),
            NodeKind::If { then, otherwise, .. } => {
                walk(w, then, out);
                walk(w, otherwise, out);
            }
            NodeKind::Stmt(_) => {}
        }
    }
}

/// The rule and shape nodes of a parsed (not run) program and its overlays.
fn model_nodes(path: &[u8], args: Vec<Vec<u8>>, overs: Vec<Vec<u8>>, read: Option<Reader>) -> Result<(World, Vec<NodeId>)> {
    let (w, top, over, _) = parse_program(path, args, overs, read)?;
    let mut ns = Vec::new();
    walk(&w, &top, &mut ns);
    walk(&w, &over, &mut ns);
    Ok((w, ns))
}

fn die(msg: impl AsRef<[u8]>) -> Error {
    Error::fatal(&Where::default(), msg)
}

fn trim(s: &[u8]) -> &[u8] {
    let a = s.iter().position(|&c| c != b' ').unwrap_or(s.len());
    let b = s.iter().rposition(|&c| c != b' ').map_or(a, |i| i + 1);
    &s[a..b]
}

/// Answer query `q` about the program at `path` with `args` and overlay files: the canonical
/// text (docs/QUERY.md), or the errors assembling it would report. `read` serves file
/// contents; `None` reads the file system.
pub fn query(path: &[u8], q: &[u8], args: Vec<Vec<u8>>, overs: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>> {
    let q = trim(q);
    let (verb, arg) = match q.iter().position(|&c| c == b' ') {
        Some(i) => (&q[..i], trim(&q[i + 1..])),
        None => (q, &b""[..]),
    };
    let mut out = vec![VERSION.to_vec(), rstrip(cat(&[verb, b" ", arg]))];
    match verb {
        b"encode" => {
            let base: Reader = read.unwrap_or_else(|| Box::new(read_file));
            let Some(mut text) = base(path) else {
                return Err(die(format!("cannot read {}", String::from_utf8_lossy(path))));
            };
            if text.last().is_some_and(|&c| c != b'\n') {
                text.push(b'\n');
            }
            text.extend_from_slice(arg);
            text.push(b'\n');
            let line = text.iter().filter(|&&c| c == b'\n').count() as i64;
            let own = path.to_vec();
            let read: Reader = Box::new(move |p: &[u8]| if p == own { Some(text.clone()) } else { base(p) });
            let (w, tr, image) = run_traced(path, args, overs, Some(read))?;
            trees(&w, &tr, &image, path, line, &mut out);
        }
        b"line" => {
            let colon = arg.iter().rposition(|&c| c == b':');
            let (file, n) = colon.map_or((&b""[..], arg), |i| (&arg[..i], &arg[i + 1..]));
            if file.is_empty() || n.is_empty() || !n.iter().all(u8::is_ascii_digit) {
                return Err(die("query: line FILE:LINE"));
            }
            let line = std::str::from_utf8(n).ok().and_then(|n| n.parse().ok()).unwrap_or(-1);
            let (w, tr, image) = run_traced(path, args, overs, read)?;
            trees(&w, &tr, &image, file, line, &mut out);
        }
        b"rules" => {
            let (mut w, top, _, last) = parse_program(path, args, overs, read)?;
            settle_program(&mut w, &top, last)?;
            let h = w.tab.get(arg).copied();
            let mut r = h.and_then(|h| w.first(h));
            while let (Some(ri), Some(h)) = (r, h) {
                let x = &w.rules[ri];
                out.push(cat(&[b"rule ", &rule_key(&w, ri), b" ", &place(&x.at), if x.over { b" overlay" } else { b"" }]));
                r = w.below(ri, h);
            }
        }
        b"class" => {
            let (w, ns) = model_nodes(path, args, overs, read)?;
            for n in ns {
                let NodeKind::Rule(r) = w.nodes[n].kind else { continue };
                let has = |p: &Pat| matches!(p, Pat::Cap { cls: Some(k), .. } if w.name_of(*k) == arg);
                if w.rules[r].pat.iter().any(has) {
                    out.push(cat(&[b"rule ", &rule_key(&w, r), b" ", &place(&w.nodes[n].at)]));
                }
            }
        }
        b"show" => {
            let (w, ns) = model_nodes(path, args, overs, read)?;
            let key = |n: NodeId| match w.nodes[n].kind {
                NodeKind::Rule(r) => rule_key(&w, r),
                NodeKind::Shape(s) => shape_key(&w, s),
                _ => Vec::new(),
            };
            let hits: Vec<NodeId> = ns.into_iter().filter(|&n| key(n) == arg).collect();
            if hits.is_empty() {
                return Err(die(cat(&[b"query: no rule or shape ", arg])));
            }
            for n in hits {
                node(&w, n, 0, &mut out);
            }
        }
        _ => return Err(die("query: encode TEXT, line FILE:LINE, rules HEAD, class NAME or show ID")),
    }
    let mut s = Vec::new();
    for l in out {
        s.extend_from_slice(&l);
        s.push(b'\n');
    }
    Ok(s)
}

#[cfg(test)]
mod tests {
    use super::query;
    use crate::Reader;

    fn file(src: &'static str) -> Option<Reader> {
        Some(Box::new(move |p: &[u8]| (p == b"m.fi").then(|| src.as_bytes().to_vec())))
    }

    #[test]
    fn encode_names_rule_and_arm() {
        let src = "rule out x\n| x > 9 => emit 2, x\n| 1 => emit 1, x\nend\n";
        let a = query(b"m.fi", b" encode  out 3 ", vec![], vec![], file(src)).unwrap();
        let text = String::from_utf8(a).unwrap();
        let lines: Vec<&str> = text.lines().collect();
        assert_eq!(lines[..3], ["fiat-query 1", "encode out 3", "bytes 03"]);
        assert_eq!(lines[3], "stmt 0x0 +1 out 3");
        assert!(lines[4].starts_with("  rule out@") && lines[4].ends_with(" arm 1"), "{}", lines[4]);
        assert_eq!(lines[5], "    stmt 0x0 +1 emit 1 , 3");
    }

    #[test]
    fn unknown_query_is_an_error() {
        let e = query(b"m.fi", b"frob", vec![], vec![], file("")).unwrap_err();
        assert_eq!(e.report(), b"fiat: query: encode TEXT, line FILE:LINE, rules HEAD, class NAME or show ID\n");
    }
}
