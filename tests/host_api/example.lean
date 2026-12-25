import Fiat
import isa_model
import isa_enc

/-!
Host API and generator example in Lean 4 (`docs/HOST_API.md`).

Demonstrates:
  1. Normal engine API (`Fiat.assemble`) with an in-memory `Fiat.Reader`.
  2. Generated model (`--emit-code`) with `Fiat.appendSource`.
  3. Generated encoder (`--emit-encoder`) with typed registers (`Gpr`), registered blocks,
     higher-level instruction builders, and refusal reason inspection (`why`).
-/

private structure SourceBuilder where
  blocks : Array (String × Array String) := #[]

private def SourceBuilder.addStmts (b : SourceBuilder) (name : String) (stmts : Array String) : SourceBuilder := Id.run do
  for i in [:b.blocks.size] do
    if b.blocks[i]!.1 == name then
      let (n, existing) := b.blocks[i]!
      return { blocks := b.blocks.set! i (n, existing ++ stmts) }
  return { blocks := b.blocks.push (name, stmts) }

private def SourceBuilder.render (b : SourceBuilder) (header : String) : String := Id.run do
  let mut out := ""
  if !header.isEmpty then
    out := out ++ header ++ "\n"
  for (name, stmts) in b.blocks do
    out := out ++ name ++ ":\n"
    for s in stmts do
      out := out ++ "    " ++ s ++ "\n"
  return out

private def buildSource : SourceBuilder :=
  ({} : SourceBuilder)
    |>.addStmts "entry" #["prolog", "ldi r0, 10", "ldi r1, 0"]
    |>.addStmts "loop"  #["bz r0, done", "add_imm r1, r2, 3", "add_imm r0, r2, -1", "jr loop"]
    |>.addStmts "done"  #["mov r0, r1", "epilog"]

private inductive Inst where
  | prolog
  | epilog
  | ldi (d : Gpr) (v : Int64)
  | mov (d s : Gpr)
  | addImm (d tmp : Gpr) (v : Int64)
  | bz (s : Gpr) (target : String)
  | jr (target : String)

private def assembleTypedBlocks (blocks : Array (String × Array Inst)) : IO ByteArray := do
  let mut labels : Std.HashMap String Int64 := {}
  for (name, _) in blocks do
    labels := labels.insert name 0
  for _ in [:16] do
    let mut next : Std.HashMap String Int64 := {}
    let mut out := ByteArray.empty
    for (name, ops) in blocks do
      next := next.insert name (Int64.ofNat out.size)
      for op in ops do
        let atPos := Int64.ofNat out.size
        let bytes? : Option ByteArray :=
          match op with
          | .prolog          => prolog
          | .epilog          => epilog
          | .ldi d v         => ldi_gpr_n d v
          | .mov d s         => mov_gpr_gpr d s
          | .addImm d tmp v  =>
            match ldi_gpr_n tmp v, add_gpr_gpr d tmp with
            | some b1, some b2 => some (b1 ++ b2)
            | _, _             => none
          | .bz s t          => bz_gpr_n atPos s (labels.getD t 0)
          | .jr t            => jr_n atPos (labels.getD t 0)
        match bytes? with
        | some bs => out := out ++ bs
        | none    => throw (IO.userError "failed to encode instruction")
    let mut settled := true
    for (name, _) in blocks do
      if next.getD name 0 != labels.getD name 0 then
        settled := false
    if settled then
      return out
    labels := next
  throw (IO.userError "block layout did not settle")

private def bytesToHex (bs : ByteArray) : String := Id.run do
  let mut s := ""
  for i in [:bs.size] do
    s := s ++ Fiat.Sha256.hexByte (bs.get! i)
  return s

def main (args : List String) : IO UInt32 := do
  let isaPath ← match args with
    | p :: _ => pure p
    | []     => throw (IO.userError "usage: example <isa.fi>")
  let builder := buildSource

  -- 1. Normal engine API with an in-memory Reader.
  let apiSrc := (builder.render s!"include \"{isaPath}\"").toUTF8
  let memReader : Fiat.Reader := fun p => do
    if p == "main.fi".toUTF8 then return some apiSrc
    else Fiat.readFile p
  let apiBytes ← match ← Fiat.assemble "main.fi".toUTF8 #[] #[] (some memReader) with
    | .ok bs   => pure bs
    | .error e => throw (IO.userError (String.fromUTF8! e.report))

  -- 2. Generated model (--emit-code) with Fiat.appendSource.
  let loaded ← Generated.program none
  let (top', w1) ← match ← Fiat.appendSource loaded.world loaded.top "main.fi".toUTF8 (builder.render "").toUTF8 with
    | .ok r    => pure r
    | .error e => throw (IO.userError (String.fromUTF8! e.report))
  let (lastover, w2) ← match ← Fiat.linkWorld w1 loaded.over with
    | .ok r    => pure r
    | .error e => throw (IO.userError (String.fromUTF8! e.report))
  let modelBytes ← match ← Fiat.runProgram w2 top' lastover with
    | .ok bs   => pure bs
    | .error e => throw (IO.userError (String.fromUTF8! e.report))

  -- 3. Generated encoder (--emit-encoder) with typed registers, blocks, and refusal reason.
  let encBytes ← assembleTypedBlocks #[
    ("entry", #[.prolog, .ldi .r0 10, .ldi .r1 0]),
    ("loop",  #[.bz .r0 "done", .addImm .r1 .r2 3, .addImm .r0 .r2 (-1), .jr "loop"]),
    ("done",  #[.mov .r0 .r1, .epilog])
  ]

  let mut whyStr := ""
  for i in [:loaded.world.rules.size] do
    let rid := Fiat.Model.ruleId loaded.world ⟨i⟩
    if rid.startsWith "push@" then
      if let some reason := why rid 0 #["sp"] then
        whyStr := reason
        break

  IO.println s!"api:{bytesToHex apiBytes}"
  IO.println s!"model:{bytesToHex modelBytes}"
  IO.println s!"encoder:{bytesToHex encBytes}"
  IO.println s!"why:{whyStr}"
  return 0
