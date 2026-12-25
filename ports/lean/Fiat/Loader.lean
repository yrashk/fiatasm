import Fiat.World
import Fiat.Lexer
import Fiat.Parser

/-!
Loading (fiat0 `load`): a file and its includes to lexed lines, `use` units delegated.

Layer: L1. Invariants: every read goes through `Ctx.read`; `include` and `use` lines never
reach `lines`; meanings and `state`/`slice` lines (SPEC 15) are recorded for tools but never
reach `lines` either. A meaning attaches to the closest preceding `rule NAME` header line
(annotations, declarations and the rule's own block may come between). Annotations stack
onto the next line pushed to `lines` (`notes`); those above a `means`, `state`, `slice`,
`include` or `use` line are dropped, as the model keeps them on rules, arms and shapes only.
-/

namespace Fiat

/-- Split raw bytes on `\n` (0x0a), matching Rust `data.split(|&c| c == b'\n')`. -/
private def splitLines (data : ByteArray) : Array ByteArray := Id.run do
  let mut out : Array ByteArray := #[]
  let mut start : Nat := 0
  for i in [:data.size] do
    if data.get! i == 10 then
      out := out.push (data.extract start i)
      start := i + 1
  out := out.push (data.extract start data.size)
  return out

/-- Handle a `means`, `state` or `slice` line: record it, opening a meaning block if it has one. -/
private def meaningOrDecl
    (t : Array Tok) (loc : Where)
    (last : Option Nat)
    : EngineM (Option Nat × Int64 × Option MeaningId) := do
  let h := t[0]!.sym?.getD kw.empty
  let meansDepth : Int64 :=
    if h == kw.means && (t.size == 1 || t[t.size - 1]!.isOp .arrow) then 1 else 0
  if h != kw.means then
    modify fun w => { w with extras := w.extras.push (.decl h (t.extract 1 t.size) loc) }
    return (last, meansDepth, none)
  let mut arrow? : Option Nat := none
  for i in [:t.size] do
    if t[i]!.isOp .arrow then
      arrow? := some i
      break
  let mut mnLines : Array (Array Tok) := #[]
  let mut mnPat : Option (Array Pat) := none
  match arrow? with
  | some a =>
    if a + 1 < t.size then
      mnLines := mnLines.push (t.extract (a + 1) t.size)
    -- fiat0 skips meanings unread: a malformed pattern is dropped, no error
    if a > 1 && t[1]!.sym?.isSome then
      mnPat := some (← parsePattern (t.extract 1 a) loc)
  | none =>
    if t.size > 1 then
      mnLines := mnLines.push (t.extract 1 t.size)
  let standalone := mnPat.isSome
  let mn : Meaning := { pat := mnPat, lines := mnLines, loc := loc }
  let m ← modifyGet fun w =>
    let id : MeaningId := ⟨w.meanings.size⟩
    (id, { w with meanings := w.meanings.push mn })
  if standalone then
    modify fun w => { w with extras := w.extras.push (.means m) }
  else if arrow?.isNone then
    modify fun w =>
      match last with
      | some l =>
        if !w.meant.contains l then
          { w with meant := w.meant.insert l m }
        else
          { w with extras := w.extras.push (.means m) }
      | none =>
        { w with extras := w.extras.push (.means m) }
  return (none, meansDepth, some m)

/-- Load `path` and its includes into the line buffer; `depth` counts include nesting.
    `onUnit` handles `use "path" as NAME`. -/
partial def loadWith
    (onUnit : ByteArray → SymId → Nat → Where → EngineM Unit)
    (path : ByteArray) (depth : Nat) : EngineM Unit := do
  let ctx ← (← get).ctx.get
  let some data ← liftM (ctx.read path)
    | throw (Error.mkFatal {} ("cannot read ".toUTF8 ++ path))
  if depth > 64 then
    throw (Error.mkFatalStr { file := some path, line := 1 } "include cycle")
  let _ ← sy path
  let mut meansDepth : Int64 := 0
  let mut line : Int64 := 0
  let mut last : Option Nat := none
  let mut ruleDepth : Int64 := 0
  let mut meaning : Option MeaningId := none
  let mut pending : Array (Array Tok) := #[]
  let rawLines := splitLines data
  for raw in rawLines do
    line := line + 1
    let loc : Where := { file := some path, line := line }
    let t ← lexLine raw loc
    if t.isEmpty then
      continue
    let h := t[0]!.sym?
    if meansDepth != 0 then
      let inc : Int64 := if h == some kw.if_ then 1 else 0
      let dec : Int64 := if h == some kw.end_ then 1 else 0
      meansDepth := meansDepth + inc - dec
      if meansDepth != 0 then
        if let some m := meaning then
          modify fun w =>
            { w with meanings := w.meanings.modify m.idx fun mn => { mn with lines := mn.lines.push t } }
      continue
    if (h == some kw.means || h == some kw.state || h == some kw.slice) &&
        !(t.size == 2 && t[1]!.isOp .colon) then
      pending := #[]
      let (last', md', mn') ← meaningOrDecl t loc last
      last := last'
      meansDepth := md'
      meaning := mn'
      continue
    if t[0]!.isOp .atSign then
      if t.size < 2 || t[1]!.sym?.isNone then
        throw (Error.mkFatalStr loc "an annotation is @word ...")
      pending := pending.push t
      continue
    let arrow := t.any fun x => x.isOp .arrow
    if ruleDepth != 0 then
      if h == some kw.if_ || (h == some kw.rule && !arrow) then
        ruleDepth := ruleDepth + 1
      else if h == some kw.end_ then
        ruleDepth := ruleDepth - 1
    else if h == some kw.rule && t.size > 1 then
      last := some (← get).lines.size
      ruleDepth := if arrow then 0 else 1
    else
      last := none
    if h == some kw.include_ || h == some kw.use then
      pending := #[]
    if h == some kw.include_ then
      if t.size == 2 then
        match t[1]! with
        | .str s =>
          loadWith onUnit (resolvePath path s) (depth + 1)
          continue
        | _ => pure ()
      throw (Error.mkFatalStr loc "include \"path\"")
    if h == some kw.use && t.size >= 2 then
      match t[1]! with
      | .str s =>
        if t.size == 4 && t[2]!.isSym kw.as_ then
          match t[3]! with
          | .id name _ =>
            onUnit (resolvePath path s) name (depth + 1) loc
            continue
          | _ => pure ()
        throw (Error.mkFatalStr loc "use \"path\" as NAME")
      | _ => pure ()
    if !pending.isEmpty then
      let notes := pending
      pending := #[]
      modify fun w => { w with notes := w.notes.insert w.lines.size notes }
    modify fun w => { w with lines := w.lines.push { toks := t, loc := loc } }
  if meansDepth != 0 then
    throw (Error.mkFatalStr { file := some path, line := line } "means without end")

end Fiat
