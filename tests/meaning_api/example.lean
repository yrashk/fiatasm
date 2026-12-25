import Fiat.Meaning

open Fiat.Meaning

private def hexBytes (bs : ByteArray) : String := Id.run do
  let mut out := ByteArray.emptyWithCapacity (bs.size * 2)
  for i in [:bs.size] do
    let b := bs[i]!.toNat
    let hi := b / 16
    let lo := b % 16
    out := out.push (if hi < 10 then (48 + hi).toUInt8 else (87 + hi).toUInt8)
    out := out.push (if lo < 10 then (48 + lo).toUInt8 else (87 + lo).toUInt8)
  return String.fromUTF8! out

private def showCase (p : Program) (args : List String) (direct : Bool) : IO Unit := do
  if direct then
    for t in [Target.x64, Target.a64, Target.rv64im] do
      match ← p.compile t with
      | some bs => IO.println (hexBytes bs)
      | none => throw (IO.userError "compile failed")
  match p.source, p.evaluate args with
  | some src, some res => IO.print s!"{src}={res}\n"
  | _, _ => throw (IO.userError "source or evaluate failed")

def main : IO UInt32 := do
  let direct := match ← IO.getEnv "FP_COMPILE" with
    | some v => !v.isEmpty
    | none => false
  let yes := Block.new.assign "x" (6 : UInt64)
  let step := Meaning.new "step" ["x"]
    (Block.new
      |>.ifElse (bin "x" "==" (0 : UInt64)) yes
          (some (Block.new.assign "x" (bin "x" "+" (1 : UInt64))))
      |>.ret "x")
  let body := Block.new
    |>.call "x" step.name ["x"]
    |>.assign "n" (bin "n" "-" (1 : UInt64))
  let run := Meaning.new "run" ["x", "n"]
    (Block.new.whileDo "n" body |>.ret "x")
  let mut program := Program.new.add step |>.add run
  let f0 := program.functions[0]!
  let stmts0 := f0.body.statements
  match stmts0[0]! with
  | .ifElse cond (.mk yesStmts) no =>
    match yesStmts[0]! with
    | .assign d (.val (.lit 6)) =>
      let newYes := Block.mk (yesStmts.set! 0 (.assign d (.val (.lit 7))))
      let newStmts0 := stmts0.set! 0 (.ifElse cond newYes no)
      program := { functions := program.functions.set! 0 { f0 with body := Block.mk newStmts0 } }
    | _ => throw (IO.userError "expected assign 6")
  | _ => throw (IO.userError "expected ifElse")
  showCase program ["18446744073709551615", "3"] direct
  showCase
    (Program.new.add (Meaning.new "limit" [] (Block.new.ret (0xffffffffffffffff : UInt64))))
    [] direct
  let cBody := Block.new
    |>.load "v" 8 "p" 0
    |>.store 8 "p" 0 "v"
    |>.advance "p" 1
  showCase
    (Program.new.add {
      name := "consume"
      params := #[("p", .bytes), ("n", .u64)]
      body := Block.new.whileDo (bin "n" ">=" (1 : UInt64)) cBody |>.ret "n"
      result := .u64
    })
    ["0x0102", "2"] direct
  showCase
    (Program.new.add {
      name := "apply"
      params := #[("d", .bytes), ("s", .bytes), ("n", .u64)]
      body := Block.new.map "d" "s" "^" true
      result := .bytes
    })
    ["0xff0f", "0x0f01", "2"] direct
  for bad in [
    run,
    Meaning.new "bad\nend" [] (Block.new.ret (0 : UInt64)),
    Meaning.new "bad" [] (Block.new.ret (bin (0 : UInt64) "+ 1\nreturn" (3 : UInt64)))
  ] do
    if (Program.new.add bad).source.isSome then
      throw (IO.userError "expected invalid program to be rejected")
  return 0
