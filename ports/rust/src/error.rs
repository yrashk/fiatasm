//! How a build fails: round diagnostics or one fatal error, as `fiat0` reports them.
//!
//! Layer: shared. Invariant: messages are bytes exactly as `fiat0` prints them after
//! `fiat: ` (file names and source text need not be UTF-8); `report` gives that output.

use crate::token::Where;
use std::fmt;

/// How a build failed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Error {
    /// Diagnostics of the last round, one `path:line: message` per entry.
    Diagnostics(Vec<Vec<u8>>),
    /// A fatal error (fiat0 `die`): `path:line: message`, or the message alone without a place.
    Fatal(Vec<u8>),
}

/// The result of a fallible stage.
pub type Result<T, E = Error> = std::result::Result<T, E>;

impl Error {
    /// A fatal error at `at` (fiat0 `die`).
    pub(crate) fn fatal(at: &Where, msg: impl AsRef<[u8]>) -> Error {
        let mut s = Vec::new();
        if let Some(f) = &at.file {
            s.extend_from_slice(f);
            s.extend_from_slice(format!(":{}: ", at.line).as_bytes());
        }
        s.extend_from_slice(msg.as_ref());
        Error::Fatal(s)
    }
    /// The message lines.
    pub fn lines(&self) -> &[Vec<u8>] {
        match self {
            Error::Diagnostics(l) => l,
            Error::Fatal(m) => std::slice::from_ref(m),
        }
    }
    /// What fiat0 writes to stderr: `fiat: ` and the lines, each ending in a newline.
    pub fn report(&self) -> Vec<u8> {
        let mut o = b"fiat: ".to_vec();
        for l in self.lines() {
            o.extend_from_slice(l);
            o.push(b'\n');
        }
        o
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        for (i, l) in self.lines().iter().enumerate() {
            if i > 0 {
                f.write_str("\n")?;
            }
            f.write_str(&String::from_utf8_lossy(l))?;
        }
        Ok(())
    }
}

impl std::error::Error for Error {}
