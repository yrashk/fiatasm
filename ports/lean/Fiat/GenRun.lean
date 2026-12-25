import Fiat.Error
import Fiat.Built

/-!
Runner for generated modules (`docs/CODEGEN.md`), mirroring `ports/rust/src/genrun.rs`.

Layer: port L4. `fiat-lean-gen` compiles `GEN.lean` into a binary whose `main` calls
`Fiat.GenRun.runMain`:
  BIN --dump-model OUT     write the model GEN builds, as `fiat-lean --dump-model` would
  BIN OUT [ARG...]         assemble GEN with ARGs, as `fiat0 IN OUT ARG...` would
Exit codes and messages follow `fiat0`: 0, or `fiat: ` and the diagnostics and 1.
-/

namespace Fiat.GenRun

/-- Write `image` to `outPath` and return 0, or print errors as `fiat0` does and return 1. -/
def finish (res : Except Error ByteArray) (outPath : String) : IO UInt32 := do
  match res with
  | .ok image =>
    try
      IO.FS.writeBinFile (System.FilePath.mk outPath) image
      return 0
    catch _ =>
      let stderr ← IO.getStderr
      stderr.write ("fiat: cannot write ".toUTF8 ++ outPath.toUTF8 ++ "\n".toUTF8)
      return 1
  | .error err =>
    let stderr ← IO.getStderr
    stderr.write err.report
    return 1

/-- The runner's command line for the generated program `g`; returns the exit code. -/
def runMain (g : Built.Program) (args : List String) : IO UInt32 := do
  match args with
  | ["--dump-model", outPath] =>
    finish (← Built.dump g) outPath
  | outPath :: rest =>
    let extra := rest.toArray.map String.toUTF8
    finish (← Built.run g extra none) outPath
  | [] =>
    IO.eprintln "usage: fiat-lean-gen GEN.lean (--dump-model OUT | OUT [ARG...])"
    return 2

end Fiat.GenRun
