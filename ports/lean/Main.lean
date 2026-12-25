import Fiat

/-!
CLI with fiat0's contract: `fiat-lean [--with RULES.fi]... IN.fi OUT [ARG...]`

Writes OUT and exits 0, or prints `fiat: ` and the diagnostics on stderr and exits 1.
-/

private inductive CliMode where
  | assemble
  | dumpModel
  | emitCode
  | ruleDb
  | emitEncoder
  | query (q : ByteArray)

def main (args : List String) : IO UInt32 := do
  match args with
  | "--eval-meaning" :: rest =>
    return ← Fiat.Function.runEvalMeaningCli rest
  | "--meanings" :: rest =>
    return ← Fiat.Smt.runMeaningsCli rest
  | _ => pure ()
  let argv := args.toArray
  let mut a : Nat := 0
  let mut overs : Array ByteArray := #[]
  let mut mode : CliMode := .assemble
  while a + 1 < argv.size do
    let arg := argv[a]!
    if arg == "--with" then
      overs := overs.push argv[a + 1]!.toUTF8
      a := a + 2
    else if arg == "--dump-model" then
      mode := .dumpModel
      a := a + 1
    else if arg == "--emit-code" then
      mode := .emitCode
      a := a + 1
    else if arg == "--rule-db" then
      mode := .ruleDb
      a := a + 1
    else if arg == "--emit-encoder" then
      mode := .emitEncoder
      a := a + 1
    else if arg == "--query" then
      mode := .query argv[a + 1]!.toUTF8
      a := a + 2
    else
      break
  if argv.size < a + 2 then
    IO.eprintln "usage: fiat-lean [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q | --meanings | --eval-meaning] [--with RULES.fi]... IN.fi OUT [ARG...]"
    return 2
  let inputStr := argv[a]!
  let input := inputStr.toUTF8
  let outPath := argv[a + 1]!
  let mut extraArgs : Array ByteArray := #[]
  for i in [a + 2 : argv.size] do
    extraArgs := extraArgs.push argv[i]!.toUTF8
  match mode with
  | .emitEncoder =>
    return ← Fiat.Encoder.runEmitEncoderCli inputStr outPath
  | _ =>
    let res ←
      match mode with
      | .dumpModel   => Fiat.Model.dumpModel input overs none
      | .emitCode    => Fiat.Codegen.emitCode input overs none
      | .ruleDb      => Fiat.RuleDb.ruleDb input
      | .query q     => Fiat.Query.query input q extraArgs overs none
      | .assemble    => Fiat.assemble input extraArgs overs none
      | .emitEncoder => unreachable!
    Fiat.GenRun.finish res outPath
