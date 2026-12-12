//! Runner for generated modules (docs/CODEGEN.md), mirroring `ports/python/fiat/genrun.py`,
//! and the CLI plumbing it shares with `fiat-rust`.
//!
//! Layer: port L4. `fiat-rust-gen` compiles GEN.rs into a binary whose `main` calls `main`:
//!   BIN --dump-model OUT     write the model GEN builds, as `fiat-rust --dump-model` would
//!   BIN OUT [ARG...]         assemble GEN with ARGs, as `fiat0 IN OUT ARG...` would
//! Exit codes and messages follow fiat0: 0, or `fiat: ` and the diagnostics and 1.

use crate::built::{dump, run, Program};
use crate::Result;
use std::io::Write;
use std::os::unix::ffi::{OsStrExt, OsStringExt};

/// Run `f` on a large stack (rules nest 256 deep, several frames each) and exit with its code;
/// 70 if it panicked (a bug, never a user error).
pub fn on_big_stack(f: fn() -> i32) -> ! {
    let h = std::thread::Builder::new().stack_size(1 << 30).spawn(f).expect("spawn the worker thread");
    std::process::exit(h.join().unwrap_or(70));
}

/// Write `image` to `out` (mode 0755) and return 0, or print its errors as fiat0 does and return 1.
pub fn finish(image: Result<Vec<u8>>, out: &[u8]) -> i32 {
    let report = match image {
        Ok(image) => {
            use std::os::unix::fs::PermissionsExt;
            let p = std::ffi::OsStr::from_bytes(out);
            if std::fs::write(p, &image).is_ok() {
                let _ = std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755));
                return 0;
            }
            b"fiat: cannot write output\n".to_vec()
        }
        Err(e) => e.report(),
    };
    let _ = std::io::stderr().write_all(&report);
    1
}

/// The command line, as bytes.
pub fn args() -> Vec<Vec<u8>> {
    std::env::args_os().map(|a| a.into_vec()).collect()
}

/// The runner's command line for the generated program `g`; returns the exit code.
pub fn main(g: &Program) -> i32 {
    let argv = args();
    match argv.get(1).map(|a| &a[..]) {
        Some(b"--dump-model") if argv.len() == 3 => finish(dump(g), &argv[2]),
        Some(_) => finish(run(g, argv[2..].to_vec(), None), &argv[1]),
        None => {
            eprintln!("usage: fiat-rust-gen GEN.rs (--dump-model OUT | OUT [ARG...])");
            2
        }
    }
}
