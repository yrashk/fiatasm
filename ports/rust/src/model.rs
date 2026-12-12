//! Canonical model dump and rule identity (docs/MODEL.md), mirroring `ports/python/fiat/model.py`.
//!
//! Layer: port L1. The dump renders what the engine parsed, the same in every port. Rule
//! identity is `head@hash`, the first 8 hex digits of SHA-256 over the canonical text of the
//! rule's pattern, guards and bodies, without locations or annotations (SPEC 11). Meanings and
//! state declarations (SPEC 15) are dumped too, outside identity, and so are annotations
//! (SPEC 13) on rule headers, arms and shapes, as `note` lines. Text is
//! built as bytes; `rule_id` gives a `String` with one char per byte (latin-1).

use crate::{head, parse_program, Arm, Extra, Meaning, NodeId, NodeKind, Op, Pat, Reader, Result, RuleId, ShapeId, ShapeLine, Not, SymId, Tok, Where, World};
use std::rc::Rc;

const VERSION: &str = "fiat-model 2";

pub(crate) type Line = Vec<u8>;

fn cat(parts: &[&[u8]]) -> Line {
    parts.concat()
}

fn name(w: &World, s: SymId) -> &[u8] {
    w.name_of(s)
}

/// `s` in double quotes; `"` and `\` escaped, other non-printables as `\xHH`.
pub(crate) fn quote(s: &[u8]) -> Line {
    let mut o = vec![b'"'];
    for &c in s {
        if c == b'"' || c == b'\\' {
            o.extend_from_slice(&[b'\\', c]);
        } else if (0x20..0x7f).contains(&c) {
            o.push(c);
        } else {
            o.extend_from_slice(format!("\\x{:02x}", c).as_bytes());
        }
    }
    o.push(b'"');
    o
}

/// One token, canonically.
fn tok(w: &World, x: &Tok) -> Line {
    match x {
        Tok::Num(v) => v.to_string().into_bytes(),
        Tok::Id(s, _) => name(w, *s).to_vec(),
        Tok::Op(Op::Nul) => b"\\x00".to_vec(),
        Tok::Op(o) => o.as_str().as_bytes().to_vec(),
        Tok::Str(s) => quote(s),
        Tok::Pos(v) => format!("${}", v).into_bytes(),
        Tok::Grp(g) if g.is_empty() => b"( )".to_vec(),
        Tok::Grp(g) => cat(&[b"( ", &toks(w, g), b" )"]),
    }
}

pub(crate) fn toks(w: &World, t: &[Tok]) -> Line {
    t.iter().map(|x| tok(w, x)).collect::<Vec<_>>().join(&b' ')
}

/// A pattern: the head bare, captures as NAME or NAME:CLASS, literal words quoted.
pub(crate) fn pattern(w: &World, p: &[Pat]) -> Line {
    let one = |(i, q): (usize, &Pat)| match q {
        Pat::Cap { name: c, cls: Some(k) } => cat(&[name(w, *c), b":", name(w, *k)]),
        Pat::Cap { name: c, cls: None } => name(w, *c).to_vec(),
        Pat::Lit(Tok::Id(s, _)) if i > 0 => quote(name(w, *s)),
        Pat::Lit(t) => tok(w, t),
    };
    p.iter().enumerate().map(one).collect::<Vec<_>>().join(&b' ')
}

/// A line without trailing whitespace (Python's `rstrip()`).
fn rstrip(mut l: Line) -> Line {
    while l.last().is_some_and(|c| c.is_ascii_whitespace()) {
        l.pop();
    }
    l
}

fn body(w: &World, nodes: &[NodeId], ind: usize, out: &mut Vec<Line>) {
    for &n in nodes {
        node(w, n, ind, out);
    }
}

pub(crate) fn node(w: &World, n: NodeId, ind: usize, out: &mut Vec<Line>) {
    let sp = vec![b' '; 2 * ind];
    let nd = &w.nodes[n];
    let at = place(&nd.at);
    match nd.kind {
        NodeKind::Stmt(ref t) => out.push(rstrip(cat(&[&sp, b"stmt ", &toks(w, t)]))),
        NodeKind::If { ref cond, ref then, ref otherwise } => {
            out.push(rstrip(cat(&[&sp, b"if ", &toks(w, cond)])));
            body(w, then, ind + 1, out);
            if !otherwise.is_empty() {
                out.push(cat(&[&sp, b"else"]));
                body(w, otherwise, ind + 1, out);
            }
            out.push(cat(&[&sp, b"end"]));
        }
        NodeKind::Rule(r) => {
            let text = rule_text(w, r);
            out.push(cat(&[&sp, b"rule ", &ident(w, w.rules[r].head(), &text), b" ", &at]));
            out.extend(text.iter().map(|l| cat(&[&sp, l])));
            let r = &w.rules[r];
            note_lines(w, &r.notes, &r.arms, ind + 1, out);
            if let Some(m) = r.means {
                // Outside identity: the meaning is not the rule.
                let m = &w.meanings[m];
                out.push(cat(&[&sp, b"  means ", &place(&m.at)]));
                meaning_lines(w, m, ind as i64 + 2, out);
            }
            out.push(cat(&[&sp, b"end"]));
        }
        NodeKind::Shape(s) => {
            let text = shape_text(w, s);
            out.push(cat(&[&sp, b"shape ", &ident(w, w.shapes[s].head(), &text), b" ", &at]));
            out.extend(text.iter().map(|l| cat(&[&sp, l])));
            note_lines(w, &w.shapes[s].notes, &[], ind + 1, out);
            out.push(cat(&[&sp, b"end"]));
        }
    }
}

/// Annotations (SPEC 13), outside identity: the header's, then each arm's, in source order.
pub(crate) fn note_lines(w: &World, notes: &[Rc<[Tok]>], arms: &[Arm], ind: usize, out: &mut Vec<Line>) {
    let sp = vec![b' '; 2 * ind];
    for t in notes {
        out.push(rstrip(cat(&[&sp, b"note @", &toks(w, &t[1..])])));
    }
    for (k, m) in arms.iter().enumerate() {
        for t in m.notes.iter() {
            out.push(rstrip(cat(&[&sp, format!("note arm {} @", k).as_bytes(), &toks(w, &t[1..])])));
        }
    }
}

/// `FILE:LINE`.
pub(crate) fn place(at: &Where) -> Line {
    cat(&[at.file.as_deref().unwrap_or(b"None"), format!(":{}", at.line).as_bytes()])
}

/// A meaning's body, one line per statement, nested by if/else/end.
fn meaning_lines(w: &World, m: &Meaning, ind: i64, out: &mut Vec<Line>) {
    let mut d = ind;
    for t in &m.lines {
        let h: &[u8] = t[0].sym().map_or(b"", |s| name(w, s));
        if h == b"end" {
            d -= 1;
        }
        let n = (d - (h == b"else") as i64).max(0) as usize;
        out.push(cat(&[&vec![b' '; 2 * n], &toks(w, t)]));
        if h == b"if" {
            d += 1;
        }
    }
}

/// A state or slice declaration, or a meaning not attached to a rule.
fn extra(w: &World, e: &Extra, out: &mut Vec<Line>) {
    match e {
        Extra::Decl(k, t, at) => out.push(rstrip(cat(&[name(w, *k), b" ", &place(at), b" ", &toks(w, t)]))),
        Extra::Means(m) => {
            let m = &w.meanings[*m];
            let mut l = cat(&[b"means ", &place(&m.at)]);
            if let Some(p) = &m.pat {
                l = cat(&[&l, b" ", &pattern(w, p)]);
            }
            out.push(l);
            meaning_lines(w, m, 1, out);
            out.push(b"end".to_vec());
        }
    }
}

/// The lines identity hashes: pattern, then each arm's guard and body.
fn rule_text(w: &World, r: RuleId) -> Vec<Line> {
    let r = &w.rules[r];
    let mut out = vec![cat(&[b"  pat ", &pattern(w, &r.pat)])];
    for m in r.arms.iter() {
        out.push(rstrip(cat(&[b"  arm ", &toks(w, &m.guard)])));
        body(w, &m.body, 2, &mut out);
    }
    out
}

fn shape_text(w: &World, s: ShapeId) -> Vec<Line> {
    let s = &w.shapes[s];
    let mut out = Vec::new();
    for l in s.lines.iter() {
        match l {
            ShapeLine::Stmt(p) => out.push(cat(&[b"  line ", &pattern(w, p)])),
            ShapeLine::Block(m) => out.push(cat(&[b"  block ", name(w, *m)])),
            ShapeLine::Gap { name: m, lo, hi, nots } => {
                out.push(cat(&[b"  gap ", name(w, *m), format!(" {} {}", lo, hi).as_bytes()]));
                for q in nots {
                    out.push(match q {
                        Not::Has(h) => cat(&[b"    not has ", name(w, *h)]),
                        Not::Pat(p) => cat(&[b"    not ", &pattern(w, p)]),
                    });
                }
            }
        }
    }
    if !s.guard.is_empty() {
        out.push(cat(&[b"  guard ", &toks(w, &s.guard)]));
    }
    out.push(b"  body".to_vec());
    body(w, &s.body, 2, &mut out);
    out
}

pub(crate) fn digest(lines: &[Line]) -> String {
    let mut m = Vec::new();
    for l in lines {
        m.extend_from_slice(l);
        m.push(b'\n');
    }
    sha256(&m)[..4].iter().map(|b| format!("{:02x}", b)).collect()
}

/// `head@hash`: a rule's or shape's identity from its head and identity lines.
fn ident(w: &World, h: SymId, text: &[Line]) -> Line {
    cat(&[name(w, h), b"@", digest(text).as_bytes()])
}

/// `head@hash` for a parsed rule (SPEC 11), as bytes.
pub(crate) fn rule_key(w: &World, r: RuleId) -> Line {
    ident(w, head(&w.rules[r].pat), &rule_text(w, r))
}

/// `head@hash` for a parsed shape, as bytes.
pub(crate) fn shape_key(w: &World, s: ShapeId) -> Line {
    ident(w, w.shapes[s].head(), &shape_text(w, s))
}

/// `head@hash` for a parsed rule (SPEC 11).
pub fn rule_id(w: &World, r: RuleId) -> String {
    latin1(&rule_key(w, r))
}

fn latin1(b: &[u8]) -> String {
    b.iter().map(|&c| c as char).collect()
}

/// The canonical model of the program at `path` and its overlays (docs/MODEL.md).
/// `read` serves file contents; `None` reads the file system.
pub fn dump_model(path: &[u8], overlays: Vec<Vec<u8>>, read: Option<Reader>) -> Result<Vec<u8>> {
    let (w, top, over, _) = parse_program(path, Vec::new(), overlays, read)?;
    Ok(render(&w, &top, &over))
}

/// The canonical model of a loaded program: its world, top-level and overlay nodes, as bytes.
pub fn render(w: &World, top: &[NodeId], over: &[NodeId]) -> Vec<u8> {
    let mut out = vec![VERSION.as_bytes().to_vec()];
    body(w, top, 0, &mut out);
    if !over.is_empty() {
        out.push(b"overlays".to_vec());
        body(w, over, 1, &mut out);
        out.push(b"end".to_vec());
    }
    for e in &w.extras {
        extra(w, e, &mut out);
    }
    let mut s = Vec::new();
    for l in out {
        s.extend_from_slice(&l);
        s.push(b'\n');
    }
    s
}

/// SHA-256 (FIPS 180-4).
fn sha256(msg: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
    ];
    let mut h: [u32; 8] =
        [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
    let mut m = msg.to_vec();
    m.push(0x80);
    while m.len() % 64 != 56 {
        m.push(0);
    }
    m.extend_from_slice(&((msg.len() as u64) * 8).to_be_bytes());
    for c in m.chunks(64) {
        let mut s = [0u32; 64];
        for i in 0..16 {
            s[i] = u32::from_be_bytes([c[4 * i], c[4 * i + 1], c[4 * i + 2], c[4 * i + 3]]);
        }
        for i in 16..64 {
            let s0 = s[i - 15].rotate_right(7) ^ s[i - 15].rotate_right(18) ^ (s[i - 15] >> 3);
            let s1 = s[i - 2].rotate_right(17) ^ s[i - 2].rotate_right(19) ^ (s[i - 2] >> 10);
            s[i] = s[i - 16].wrapping_add(s0).wrapping_add(s[i - 7]).wrapping_add(s1);
        }
        let mut v = h;
        for i in 0..64 {
            let s1 = v[4].rotate_right(6) ^ v[4].rotate_right(11) ^ v[4].rotate_right(25);
            let ch = (v[4] & v[5]) ^ (!v[4] & v[6]);
            let t1 = v[7].wrapping_add(s1).wrapping_add(ch).wrapping_add(K[i]).wrapping_add(s[i]);
            let s0 = v[0].rotate_right(2) ^ v[0].rotate_right(13) ^ v[0].rotate_right(22);
            let maj = (v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]);
            let t2 = s0.wrapping_add(maj);
            v = [t1.wrapping_add(t2), v[0], v[1], v[2], v[3].wrapping_add(t1), v[4], v[5], v[6]];
        }
        for (a, b) in h.iter_mut().zip(v) {
            *a = a.wrapping_add(b);
        }
    }
    let mut o = [0u8; 32];
    for (i, x) in h.iter().enumerate() {
        o[4 * i..4 * i + 4].copy_from_slice(&x.to_be_bytes());
    }
    o
}

#[cfg(test)]
mod tests {
    #[test]
    fn sha256_vectors() {
        let hex = |b: [u8; 32]| b.iter().map(|x| format!("{:02x}", x)).collect::<String>();
        assert_eq!(hex(super::sha256(b"")), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        assert_eq!(hex(super::sha256(b"abc")), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
        let long = vec![b'a'; 1000];
        assert_eq!(hex(super::sha256(&long)), "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3");
    }
}
