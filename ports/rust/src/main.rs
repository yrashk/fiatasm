//! CLI with fiat0's contract: fiat-rust [--dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]
//! Writes OUT and exits 0, or prints `fiat: ` and the diagnostics on stderr and exits 1.
//! `--dump-model` writes the canonical model (docs/MODEL.md) to OUT instead of assembling;
//! `--emit-code` writes Rust source that builds the model directly (docs/CODEGEN.md).
use std::os::unix::ffi::OsStringExt;

fn main() {
    fiat::genrun::on_big_stack(run)
}

fn run() -> i32 {
    let argv: Vec<Vec<u8>> = std::env::args_os().map(|a| a.into_vec()).collect();
    let (mut a, mut overs, mut mode) = (1, Vec::new(), None);
    while a + 1 < argv.len() && (argv[a] == b"--with" || argv[a] == b"--dump-model" || argv[a] == b"--emit-code") {
        if argv[a] != b"--with" {
            mode = Some(argv[a].clone());
            a += 1;
            continue;
        }
        overs.push(argv[a + 1].clone());
        a += 2;
    }
    if argv.len() < a + 2 {
        eprintln!("usage: fiat-rust [--dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]");
        return 2;
    }
    let image = match mode.as_deref() {
        // One char per byte: back to latin-1 bytes.
        Some(b"--dump-model") => fiat::dump_model(&argv[a], overs, None).map(|s| s.chars().map(|c| c as u8).collect()),
        Some(_) => fiat::codegen::emit_code(&argv[a], overs, None),
        None => fiat::assemble(&argv[a], argv[a + 2..].to_vec(), overs, None),
    };
    fiat::genrun::finish(image, &argv[a + 1])
}
