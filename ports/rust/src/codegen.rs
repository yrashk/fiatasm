//! Emit a loaded program as Rust code that builds its model (`built`).
//!
//! Layer: port L4, mirroring `ports/python/fiat/codegen.py`. `fiat-rust --emit-code IN OUT`
//! writes a module of static tables (encoding: `built`) whose `program(read)` returns the
//! world, top-level nodes and overlay nodes that loading IN gives, meanings and state
//! declarations included, without lexing or parsing. Tables, not expression trees, keep
//! rustc fast on large models. Output is pure ASCII and depends only on the model.
//! Oracles (tests/codegen_check.py): the built model dumps the same, and assembles the same.

use crate::built::op_code;
use crate::{guarded, parse_program, Error, Extra, Kind, Meaning, NodeId, Pat, Reader, Tok, World, Where};
use std::collections::HashMap;

/// `b"..."`: a byte string literal in pure ASCII.
fn lit(s: &[u8]) -> String {
    let mut o = String::from("b\"");
    for &c in s {
        match c {
            b'"' | b'\\' => {
                o.push('\\');
                o.push(c as char);
            }
            0x20..=0x7e => o.push(c as char),
            _ => o.push_str(&format!("\\x{:02x}", c)),
        }
    }
    o.push('"');
    o
}

struct Emitter<'a> {
    w: &'a World,
    code: Vec<i64>,
    /// Indexes in `code` where a top-level node starts: line breaks in the output.
    brk: Vec<usize>,
    files: Vec<Vec<u8>>,
    fix: HashMap<Vec<u8>, i64>,
    strs: Vec<Vec<u8>>,
    six: HashMap<Vec<u8>, i64>,
}

fn intern(v: &mut Vec<Vec<u8>>, ix: &mut HashMap<Vec<u8>, i64>, s: &[u8]) -> i64 {
    *ix.entry(s.to_vec()).or_insert_with(|| {
        v.push(s.to_vec());
        v.len() as i64 - 1
    })
}

impl Emitter<'_> {
    fn put(&mut self, v: i64) {
        self.code.push(v);
    }
    fn opt(&mut self, s: Option<usize>) {
        self.put(s.map_or(-1, |s| s as i64));
    }
    fn where_(&mut self, at: &Where) {
        let f = match &at.0 {
            Some(f) => intern(&mut self.files, &mut self.fix, f),
            None => -1,
        };
        self.put(f);
        self.put(at.1);
    }
    fn tok(&mut self, x: &Tok) {
        match x {
            Tok::Id(s, l) => self.code.extend([0, *s as i64, *l as i64]),
            Tok::Op(o) => self.code.extend([1, op_code(o)]),
            Tok::Num(v) => self.code.extend([2, *v]),
            Tok::Str(s) => {
                let i = intern(&mut self.strs, &mut self.six, s);
                self.code.extend([3, i]);
            }
            Tok::Pos(v) => self.code.extend([4, *v]),
            Tok::Grp(g) => {
                self.put(5);
                self.toks(g);
            }
        }
    }
    fn toks(&mut self, t: &[Tok]) {
        self.put(t.len() as i64);
        for x in t {
            self.tok(x);
        }
    }
    fn pat(&mut self, p: &[Pat]) {
        self.put(p.len() as i64);
        for q in p {
            self.put(q.lit as i64);
            self.tok(&q.t);
            self.put(q.cap as i64);
            self.opt(q.cls);
        }
    }
    fn body(&mut self, nodes: &[NodeId], top: bool) {
        self.put(nodes.len() as i64);
        for &n in nodes {
            if top {
                self.brk.push(self.code.len());
            }
            self.node(n);
        }
    }
    fn meaning(&mut self, m: &Meaning) {
        self.where_(&m.w);
        self.put(m.pat.is_some() as i64);
        if let Some(p) = &m.pat {
            self.pat(p);
        }
        self.put(m.lines.len() as i64);
        for t in &m.lines {
            self.toks(t);
        }
    }
    fn node(&mut self, n: NodeId) {
        let w = self.w;
        let nd = &w.nodes[n];
        match nd.k {
            Kind::Stmt => {
                self.put(0);
                self.where_(&nd.w);
                self.toks(&nd.t);
            }
            Kind::If => {
                self.put(1);
                self.where_(&nd.w);
                self.toks(&nd.t);
                self.body(&nd.a, false);
                self.body(&nd.b, false);
            }
            Kind::Rule(r) => {
                let r = &w.rules[r];
                self.put(2);
                self.where_(&nd.w);
                self.pat(&r.pat);
                self.put(r.arms.len() as i64);
                for a in r.arms.iter() {
                    self.toks(&a.guard);
                    self.body(&a.body, false);
                }
                self.put(r.means.is_some() as i64);
                if let Some(m) = r.means {
                    self.meaning(&w.meanings[m]);
                }
            }
            Kind::Shape(s) => {
                let s = &w.shapes[s];
                self.put(3);
                self.where_(&nd.w);
                self.put(s.l.len() as i64);
                for l in s.l.iter() {
                    self.opt(l.many);
                    self.code.extend([l.lo, l.hi, l.nots.len() as i64]);
                    for q in &l.nots {
                        self.opt(q.has);
                        if q.has.is_none() {
                            self.pat(&q.pat);
                        }
                    }
                    self.pat(&l.pat);
                }
                self.toks(&s.guard);
                self.body(&s.body, false);
            }
        }
    }
    fn extra(&mut self, e: &Extra) {
        self.brk.push(self.code.len());
        match e {
            Extra::Decl(k, t, at) => {
                self.code.extend([0, *k as i64]);
                self.toks(t);
                self.where_(at);
            }
            Extra::Means(m) => {
                let w = self.w;
                self.put(1);
                self.meaning(&w.meanings[*m]);
            }
        }
    }
}

/// `pub static NAME: TY = &[...];` with one item per line.
fn table(o: &mut String, doc: &str, name: &str, ty: &str, items: impl Iterator<Item = String>) {
    o.push_str(&format!("/// {}\npub static {}: {} = &[\n", doc, name, ty));
    for i in items {
        o.push_str("    ");
        o.push_str(&i);
        o.push_str(",\n");
    }
    o.push_str("];\n\n");
}

fn num(v: i64) -> String {
    if v == i64::MIN {
        "i64::MIN".into()
    } else {
        v.to_string()
    }
}

/// Rust source that builds the model of the program at `path` and its overlays.
pub fn emit_code(path: &[u8], overlays: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>, Error> {
    guarded(|| {
        let (w, top, over, _) = parse_program(path, Vec::new(), overlays, read);
        Ok(emit_world(&w, &top, &over, path).into_bytes())
    })
}

/// Rust source for a loaded world, its top-level and overlay nodes; `src` names the source.
pub fn emit_world(w: &World, top: &[NodeId], over: &[NodeId], src: &[u8]) -> String {
    let mut e = Emitter { w, code: Vec::new(), brk: Vec::new(), files: Vec::new(), fix: HashMap::new(), strs: Vec::new(), six: HashMap::new() };
    e.body(top, true);
    e.brk.push(e.code.len());
    e.body(over, true);
    e.brk.push(e.code.len());
    e.put(w.extras.len() as i64);
    for x in &w.extras {
        e.extra(x);
    }
    let src = lit(src);
    let src = &src[2..src.len() - 1];
    let mut o = format!(
        "//! The model of {src}, generated by `fiat-rust --emit-code`. Do not edit.\n\
         //!\n\
         //! `program(read)` -> (world, top-level nodes, overlay nodes), as loading the source\n\
         //! would give them; `run(args, read)` assembles it. Encoding: `fiat::built`.\n\n\
         #![allow(dead_code)]\n\n\
         use fiat::built::Program;\n\
         use fiat::{{Error, NodeId, Reader, World}};\n\n"
    );
    table(&mut o, "Symbol names, by id.", "SYMS", "&[&[u8]]", w.syms.iter().map(|s| lit(&s.name)));
    let ghosts = w.syms.iter().enumerate().filter(|(_, s)| s.ghost).map(|(i, _)| i.to_string());
    table(&mut o, "Ghost symbols.", "GHOSTS", "&[u32]", ghosts);
    let units = w.syms.iter().enumerate().filter_map(|(i, s)| s.ubytes.as_ref().map(|b| format!("({}, {})", i, lit(b))));
    table(&mut o, "`use` unit symbols and their built bytes.", "UNITS", "&[(u32, &[u8])]", units);
    table(&mut o, "File names, by index.", "FILES", "&[&[u8]]", e.files.iter().map(|f| lit(f)));
    table(&mut o, "String tokens, by index.", "STRS", "&[&[u8]]", e.strs.iter().map(|f| lit(f)));
    // CODE: one top-level node or extra per line, wrapped near 100 columns.
    o.push_str("/// Top-level nodes, overlay nodes and extras.\npub static CODE: &[i64] = &[\n");
    let (mut line, mut b) = (String::from("   "), 0);
    for (i, v) in e.code.iter().enumerate() {
        while b < e.brk.len() && e.brk[b] == i {
            b += 1;
            if line.len() > 3 {
                o.push_str(&line);
                o.push('\n');
                line = String::from("   ");
            }
        }
        let s = num(*v);
        if line.len() + s.len() + 2 > 100 {
            o.push_str(&line);
            o.push('\n');
            line = String::from("   ");
        }
        line.push(' ');
        line.push_str(&s);
        line.push(',');
    }
    if line.len() > 3 {
        o.push_str(&line);
        o.push('\n');
    }
    o.push_str(
        "];\n\n\
         pub static PROGRAM: Program = Program { syms: SYMS, ghosts: GHOSTS, units: UNITS, files: FILES, strs: STRS, code: CODE };\n\n\
         /// (world, top-level nodes, overlay nodes), before overlay linking.\n\
         pub fn program(read: Option<Reader>) -> (World, Vec<NodeId>, Vec<NodeId>) {\n    fiat::built::program(&PROGRAM, read)\n}\n\n\
         /// The image, as `fiat0 SOURCE OUT ARG...` writes it.\n\
         pub fn run(args: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>, Error> {\n    fiat::built::run(&PROGRAM, args, read)\n}\n",
    );
    o
}
