//! CLI with fiat0's contract: fiat-rust [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]
//!
//! Layer: port front end. Writes OUT and exits 0, or prints `fiat: ` and the diagnostics on
//! stderr and exits 1. `--dump-model` writes the canonical model (docs/MODEL.md) to OUT
//! instead of assembling; `--emit-code` writes Rust source that builds the model directly
//! (docs/CODEGEN.md); `--rule-db` writes the rule database of the library IN.fi
//! (docs/RULEDB.md); `--emit-encoder` reads the rule database IN and writes a Rust encoder
//! crate (docs/ENCODERS.md); `--query Q` writes the answer to query Q (docs/QUERY.md).
//! `--meanings LIB[,LIB...]` answers simulation and SMT requests (docs/SIMULATE.md).

/// What the command does.
enum Mode {
    Assemble,
    DumpModel,
    EmitCode,
    RuleDb,
    EmitEncoder,
    Query(Vec<u8>),
}

mod function;

fn main() {
    fiat::genrun::on_big_stack(run)
}

fn run() -> i32 {
    let argv = fiat::genrun::args();
    if argv.len() > 1 && argv[1] == b"--eval-meaning" {
        let args: Vec<_> = argv[2..].iter().map(|a| String::from_utf8_lossy(a).into_owned()).collect();
        return function::main(&args);
    }
    if argv.len() > 1 && argv[1] == b"--meanings" {
        let rest: Vec<String> = argv[2..].iter().map(|a| String::from_utf8_lossy(a).into_owned()).collect();
        return fiat::simulate::main(&rest);
    }
    let (mut a, mut overs, mut mode) = (1, Vec::new(), Mode::Assemble);
    while a + 1 < argv.len() {
        match &argv[a][..] {
            b"--with" => {
                overs.push(argv[a + 1].clone());
                a += 2;
                continue;
            }
            b"--dump-model" => mode = Mode::DumpModel,
            b"--emit-code" => mode = Mode::EmitCode,
            b"--rule-db" => mode = Mode::RuleDb,
            b"--emit-encoder" => mode = Mode::EmitEncoder,
            b"--query" => {
                mode = Mode::Query(argv[a + 1].clone());
                a += 2;
                continue;
            }
            _ => break,
        }
        a += 1;
    }
    if argv.len() < a + 2 {
        eprintln!("usage: fiat-rust [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]");
        return 2;
    }
    let (input, out) = (&argv[a], &argv[a + 1]);
    let image = match mode {
        Mode::DumpModel => fiat::dump_model(input, overs, None),
        Mode::EmitCode => fiat::codegen::emit_code(input, overs, None),
        Mode::RuleDb => fiat::ruledb::rule_db(input),
        Mode::EmitEncoder => fiat::encoder::emit_encoder(input),
        Mode::Query(q) => fiat::query(input, &q, argv[a + 2..].to_vec(), overs, None),
        Mode::Assemble => fiat::assemble(input, argv[a + 2..].to_vec(), overs, None),
    };
    fiat::genrun::finish(image, out)
}
