//! Host API and generator example in Rust (docs/HOST_API.md).
//!
//! Demonstrates:
//!   1. Normal engine API (`fiat::assemble`) with an in-memory reader.
//!   2. Generated model (`--emit-code`) with `fiat::append_source`.
//!   3. Generated encoder (`--emit-encoder`) with typed registers, registered blocks,
//!      higher-level instruction builders, and refusal reason inspection.

#[path = "isa_model.rs"]
mod isa_model;
#[allow(dead_code)]
#[path = "isa_enc.rs"]
mod isa_enc;

use isa_enc::Gpr;
use std::collections::BTreeMap;
use std::fmt::Write as _;

struct SourceBuilder {
    blocks: Vec<(String, Vec<String>)>,
}

impl SourceBuilder {
    fn new() -> Self {
        Self { blocks: Vec::new() }
    }
    fn block(&mut self, name: &str) -> &mut Vec<String> {
        if let Some(i) = self.blocks.iter().position(|(n, _)| n == name) {
            return &mut self.blocks[i].1;
        }
        self.blocks.push((name.to_string(), Vec::new()));
        &mut self.blocks.last_mut().unwrap().1
    }
    fn render(&self, header: &str) -> String {
        let mut out = String::new();
        if !header.is_empty() {
            let _ = writeln!(out, "{header}");
        }
        for (name, stmts) in &self.blocks {
            let _ = writeln!(out, "{name}:");
            for s in stmts {
                let _ = writeln!(out, "    {s}");
            }
        }
        out
    }
}

fn build_source() -> SourceBuilder {
    let mut b = SourceBuilder::new();
    for s in ["prolog", "ldi r0, 10", "ldi r1, 0"] {
        b.block("entry").push(s.to_string());
    }
    for s in ["bz r0, done", "add_imm r1, r2, 3", "add_imm r0, r2, -1", "jr loop"] {
        b.block("loop").push(s.to_string());
    }
    for s in ["mov r0, r1", "epilog"] {
        b.block("done").push(s.to_string());
    }
    b
}

enum Op {
    Prolog,
    Epilog,
    Ldi(Gpr, i64),
    Mov(Gpr, Gpr),
    AddImm(Gpr, Gpr, i64),
    Bz(Gpr, &'static str),
    Jr(&'static str),
}

struct TypedBlockAssembler {
    blocks: Vec<(&'static str, Vec<Op>)>,
}

impl TypedBlockAssembler {
    fn new() -> Self {
        Self { blocks: Vec::new() }
    }
    fn block(&mut self, name: &'static str) -> &mut Vec<Op> {
        if let Some(i) = self.blocks.iter().position(|(n, _)| *n == name) {
            return &mut self.blocks[i].1;
        }
        self.blocks.push((name, Vec::new()));
        &mut self.blocks.last_mut().unwrap().1
    }
    fn assemble(&self) -> Vec<u8> {
        let mut labels: BTreeMap<&str, i64> = self.blocks.iter().map(|(n, _)| (*n, 0)).collect();
        for _ in 0..16 {
            let mut next = BTreeMap::new();
            let mut out = Vec::new();
            for (name, ops) in &self.blocks {
                next.insert(*name, out.len() as i64);
                for op in ops {
                    let at = out.len() as i64;
                    let bytes = match *op {
                        Op::Prolog => isa_enc::prolog().unwrap(),
                        Op::Epilog => isa_enc::epilog().unwrap(),
                        Op::Ldi(d, v) => isa_enc::ldi_gpr_n(d, v).unwrap(),
                        Op::Mov(d, s) => isa_enc::mov_gpr_gpr(d, s).unwrap(),
                        Op::AddImm(d, tmp, v) => {
                            let mut b = isa_enc::ldi_gpr_n(tmp, v).unwrap();
                            b.extend(isa_enc::add_gpr_gpr(d, tmp).unwrap());
                            b
                        }
                        Op::Bz(s, t) => isa_enc::bz_gpr_n(at, s, labels[t]).unwrap(),
                        Op::Jr(t) => isa_enc::jr_n(at, labels[t]).unwrap(),
                    };
                    out.extend(bytes);
                }
            }
            if next == labels {
                return out;
            }
            labels = next;
        }
        panic!("block layout did not settle");
    }
}

fn hex(bytes: &[u8]) -> String {
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        let _ = write!(s, "{b:02x}");
    }
    s
}

fn main() {
    let isa_path = std::env::args().nth(1).expect("usage: example <isa.fi>");
    let builder = build_source();

    let api_src = builder.render(&format!("include \"{isa_path}\""));
    let api_bytes = fiat::assemble(
        b"main.fi",
        vec![],
        vec![],
        Some(Box::new(move |p: &[u8]| {
            if p == b"main.fi" {
                Some(api_src.as_bytes().to_vec())
            } else {
                fiat::read_file(p)
            }
        })),
    )
    .expect("assemble with API");

    let (mut w, mut top, over) = fiat::built::program(&isa_model::PROGRAM, None);
    fiat::append_source(&mut w, &mut top, b"main.fi", builder.render("").as_bytes())
        .expect("append_source");
    let lastover = fiat::link_program(&mut w, &over).expect("link_program");
    let model_bytes = fiat::run_program(w, &top, lastover).expect("run_program");

    let mut a = TypedBlockAssembler::new();
    a.block("entry").extend([Op::Prolog, Op::Ldi(Gpr::r0, 10), Op::Ldi(Gpr::r1, 0)]);
    a.block("loop").extend([
        Op::Bz(Gpr::r0, "done"),
        Op::AddImm(Gpr::r1, Gpr::r2, 3),
        Op::AddImm(Gpr::r0, Gpr::r2, -1),
        Op::Jr("loop"),
    ]);
    a.block("done").extend([Op::Mov(Gpr::r0, Gpr::r1), Op::Epilog]);
    let enc_bytes = a.assemble();

    let push_id = isa_enc::BY_ID
        .iter()
        .find(|(id, _)| id.starts_with("push@"))
        .map(|(id, _)| *id)
        .unwrap();
    let why = isa_enc::why(push_id, 0, &["sp"]).unwrap_or("");

    println!("api:{}", hex(&api_bytes));
    println!("model:{}", hex(&model_bytes));
    println!("encoder:{}", hex(&enc_bytes));
    println!("why:{why}");
}
