import Fiat.Token

/-!
How a build fails: round diagnostics or one fatal error, as `fiat0` reports them.

Layer: shared. Invariant: messages are raw `ByteArray`s exactly as `fiat0` prints them
after `fiat: ` (file names and source text need not be UTF-8); `report` gives that output.
-/

namespace Fiat

/-- How a build failed. -/
inductive Error where
  /-- Diagnostics of the last round, one `path:line: message` per entry. -/
  | diagnostics (lines : Array ByteArray)
  /-- A fatal error (fiat0 `die`): `path:line: message`, or the message alone without a place. -/
  | fatal (msg : ByteArray)
  deriving BEq, Inhabited

namespace Error

/-- A fatal error at `loc` (fiat0 `die`). -/
def mkFatal (loc : Where) (msg : ByteArray) : Error :=
  let prefixBytes :=
    match loc.file with
    | some f => f ++ (s!":{loc.line}: ").toUTF8
    | none   => ByteArray.empty
  .fatal (prefixBytes ++ msg)

/-- A fatal error at `loc` with an ASCII/UTF-8 string message. -/
def mkFatalStr (loc : Where) (msg : String) : Error :=
  mkFatal loc msg.toUTF8

/-- The message lines. -/
def lines : Error → Array ByteArray
  | .diagnostics ls => ls
  | .fatal m        => #[m]

/-- What `fiat0` writes to stderr: `fiat: ` and the lines, each ending in a newline. -/
def report (e : Error) : ByteArray := Id.run do
  let mut o := "fiat: ".toUTF8
  for l in e.lines do
    o := o ++ l
    o := o.push 10 -- '\n'
  return o

end Error

end Fiat
