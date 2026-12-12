//! CLI with fiat0's contract: fiat-rust [--with RULES.fi]... IN.fi OUT [ARG...]
//! Writes OUT and exits 0, or prints `fiat: ` and the diagnostics on stderr and exits 1.
use std::io::Write;
use std::os::unix::ffi::{OsStrExt, OsStringExt};

fn main() {
    // Rules nest 256 deep and each level is several frames: run on a large stack.
    std::panic::set_hook(Box::new(|i| {
        if i.payload().downcast_ref::<fiat::Die>().is_none() && i.payload().downcast_ref::<fiat::Error>().is_none() {
            eprintln!("{}", i);
        }
    }));
    let h = std::thread::Builder::new().stack_size(1 << 30).spawn(run).unwrap();
    std::process::exit(h.join().unwrap_or(70));
}

fn run() -> i32 {
    let argv: Vec<Vec<u8>> = std::env::args_os().map(|a| a.into_vec()).collect();
    let (mut a, mut overs) = (1, Vec::new());
    while a + 1 < argv.len() && argv[a] == b"--with" {
        overs.push(argv[a + 1].clone());
        a += 2;
    }
    if argv.len() < a + 2 {
        eprintln!("usage: fiat-rust [--with RULES.fi]... IN.fi OUT [ARG...]");
        return 2;
    }
    let mut err = std::io::stderr();
    match fiat::assemble(&argv[a], argv[a + 2..].to_vec(), overs, None) {
        Ok(image) => {
            let p = std::ffi::OsStr::from_bytes(&argv[a + 1]);
            if std::fs::write(p, &image).is_err() {
                let _ = err.write_all(b"fiat: cannot write output\n");
                return 1;
            }
            use std::os::unix::fs::PermissionsExt;
            let _ = std::fs::set_permissions(p, std::fs::Permissions::from_mode(0o755));
            0
        }
        Err(fiat::Error::Diagnostics(lines)) => {
            let _ = err.write_all(b"fiat: ");
            for l in lines {
                let _ = err.write_all(&l);
                let _ = err.write_all(b"\n");
            }
            1
        }
        Err(fiat::Error::Fatal(m)) => {
            let _ = err.write_all(b"fiat: ");
            let _ = err.write_all(&m);
            let _ = err.write_all(b"\n");
            1
        }
    }
}
