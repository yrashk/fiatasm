import Fiat.World
import Fiat.Engine
import Fiat.Sha256

/-!
Canonical model dump and rule identity (`docs/MODEL.md`), mirroring `ports/rust/src/model.rs`.

Layer: port L1. The dump renders what the engine parsed, the same in every port. Rule
identity is `head@hash`, the first 8 hex digits of SHA-256 over the canonical text of the
rule's pattern, guards and bodies, without locations or annotations (SPEC 11). Meanings and
state declarations (SPEC 15) are dumped too, outside identity, and so are annotations
(SPEC 13) on rule headers, arms and shapes, as `note` lines.
-/

namespace Fiat.Model

private def version : ByteArray := "fiat-model 2".toUTF8

@[inline] private def nameOf (w : World) (s : SymId) : ByteArray :=
  w.nameOf s

private def spaces (ind : Nat) : ByteArray := Id.run do
  let n := 2 * ind
  let mut b := ByteArray.emptyWithCapacity n
  for _ in [:n] do
    b := b.push 32
  return b

/-- Strip trailing ASCII whitespace (Python's `rstrip()`). -/
def rstrip (l : ByteArray) : ByteArray := Id.run do
  let mut e := l.size
  while e > 0 do
    let c := l.get! (e - 1)
    if c == 32 || c == 9 || c == 10 || c == 13 || c == 11 || c == 12 then
      e := e - 1
    else
      break
  if e == l.size then return l
  return l.extract 0 e

/-- Join `parts` with a single space byte (0x20). -/
private def joinSpace (parts : Array ByteArray) : ByteArray := Id.run do
  let mut o := ByteArray.empty
  for i in [:parts.size] do
    if i > 0 then o := o.push 32
    o := o ++ parts[i]!
  return o

/-- `s` in double quotes; `"` and `\` escaped, other non-printables as `\xHH`. -/
def quoteBytes (s : ByteArray) : ByteArray := Id.run do
  let mut o := ByteArray.emptyWithCapacity (s.size + 2)
  o := o.push 34 -- '"'
  for i in [:s.size] do
    let c := s.get! i
    if c == 34 || c == 92 then -- '"' or '\\'
      o := o.push 92
      o := o.push c
    else if 0x20 <= c && c < 0x7f then
      o := o.push c
    else
      o := o ++ ("\\x" ++ Sha256.hexByte c).toUTF8
  o := o.push 34
  return o

mutual
  /-- One token, canonically. -/
  partial def renderTok (w : World) (x : Tok) : ByteArray :=
    match x with
    | .num v      => (toString v).toUTF8
    | .id s _     => nameOf w s
    | .op .nul    => "\\x00".toUTF8
    | .op o       => o.asBytes
    | .str s      => quoteBytes s
    | .pos v      => (s!"${v}").toUTF8
    | .grp g      =>
      if g.isEmpty then "( )".toUTF8
      else "( ".toUTF8 ++ renderToks w g ++ " )".toUTF8

  /-- Token list separated by spaces. -/
  partial def renderToks (w : World) (t : Array Tok) : ByteArray := Id.run do
    let mut parts : Array ByteArray := Array.mkEmpty t.size
    for x in t do
      parts := parts.push (renderTok w x)
    return joinSpace parts
end

/-- A pattern: the head bare, captures as `NAME` or `NAME:CLASS`, literal words quoted. -/
def renderPattern (w : World) (p : Array Pat) : ByteArray := Id.run do
  let mut parts : Array ByteArray := Array.mkEmpty p.size
  for i in [:p.size] do
    let piece :=
      match p[i]! with
      | .cap c (some k) => nameOf w c ++ ":".toUTF8 ++ nameOf w k
      | .cap c none     => nameOf w c
      | .lit (.id s _)  => if i > 0 then quoteBytes (nameOf w s) else nameOf w s
      | .lit t          => renderTok w t
    parts := parts.push piece
  return joinSpace parts

/-- `FILE:LINE`. -/
def renderPlace (loc : Where) : ByteArray :=
  let f := loc.file.getD "None".toUTF8
  f ++ (s!":{loc.line}").toUTF8

/-- Annotations (SPEC 13), outside identity: the header's, then each arm's, in source order. -/
def renderNoteLines (w : World) (notes : Notes) (arms : Array Arm) (ind : Nat) (out0 : Array ByteArray) : Array ByteArray := Id.run do
  let sp := spaces ind
  let mut out := out0
  for t in notes do
    out := out.push (rstrip (sp ++ "note @".toUTF8 ++ renderToks w (t.extract 1 t.size)))
  for k in [:arms.size] do
    for t in arms[k]!.notes do
      out := out.push (rstrip (sp ++ (s!"note arm {k} @").toUTF8 ++ renderToks w (t.extract 1 t.size)))
  return out

/-- A meaning's body, one line per statement, nested by `if`/`else`/`end`. -/
private def renderMeaningLines (w : World) (m : Meaning) (ind : Int) (out0 : Array ByteArray) : Array ByteArray := Id.run do
  let mut out := out0
  let mut d := ind
  for t in m.lines do
    let h := match t[0]?.bind Tok.sym? with
      | some s => nameOf w s
      | none   => ByteArray.empty
    if h == "end".toUTF8 then
      d := d - 1
    let nInt := d - (if h == "else".toUTF8 then 1 else 0)
    let n : Nat := if nInt < 0 then 0 else nInt.toNat
    out := out.push (spaces n ++ renderToks w t)
    if h == "if".toUTF8 then
      d := d + 1
  return out

/-- First 8 hex digits of SHA-256 over `lines` joined with `\n`. -/
def digestLines (lines : Array ByteArray) : String := Id.run do
  let mut m := ByteArray.empty
  for l in lines do
    m := m ++ l
    m := m.push 10
  return Sha256.sha256Hex m 4

/-- `head@hash`: a rule's or shape's identity from its head and identity lines. -/
private def mkIdent (w : World) (h : SymId) (text : Array ByteArray) : ByteArray :=
  nameOf w h ++ "@".toUTF8 ++ (digestLines text).toUTF8

mutual
  private partial def renderBody (w : World) (nodes : Array NodeId) (ind : Nat) (out0 : Array ByteArray) : Array ByteArray := Id.run do
    let mut out := out0
    for n in nodes do
      out := renderNode w n ind out
    return out

  /-- The lines identity hashes for a rule: pattern, then each arm's guard and body. -/
  partial def ruleText (w : World) (r : RuleId) : Array ByteArray := Id.run do
    let rl := w.rules[r.idx]!
    let mut out : Array ByteArray := #["  pat ".toUTF8 ++ renderPattern w rl.pat]
    for m in rl.arms do
      out := out.push (rstrip ("  arm ".toUTF8 ++ renderToks w m.guard))
      out := renderBody w m.body 2 out
    return out

  /-- The lines identity hashes for a shape. -/
  partial def shapeText (w : World) (s : ShapeId) : Array ByteArray := Id.run do
    let sh := w.shapes[s.idx]!
    let mut out : Array ByteArray := #[]
    for l in sh.lines do
      match l with
      | .stmt p =>
        out := out.push ("  line ".toUTF8 ++ renderPattern w p)
      | .block m =>
        out := out.push ("  block ".toUTF8 ++ nameOf w m)
      | .gap m lo hi nots =>
        out := out.push ("  gap ".toUTF8 ++ nameOf w m ++ (s!" {lo} {hi}").toUTF8)
        for q in nots do
          match q with
          | .has h => out := out.push ("    not has ".toUTF8 ++ nameOf w h)
          | .pat p => out := out.push ("    not ".toUTF8 ++ renderPattern w p)
    if !sh.guard.isEmpty then
      out := out.push ("  guard ".toUTF8 ++ renderToks w sh.guard)
    out := out.push "  body".toUTF8
    out := renderBody w sh.body 2 out
    return out

  /-- Render one AST node at indentation level `ind`. -/
  partial def renderNode (w : World) (n : NodeId) (ind : Nat) (out0 : Array ByteArray) : Array ByteArray := Id.run do
    let sp := spaces ind
    let nd := w.nodes[n.idx]!
    let atBytes := renderPlace nd.loc
    let mut out := out0
    match nd.kind with
    | .stmt t =>
      out := out.push (rstrip (sp ++ "stmt ".toUTF8 ++ renderToks w t))
    | .if_ cond thenBody elseBody =>
      out := out.push (rstrip (sp ++ "if ".toUTF8 ++ renderToks w cond))
      out := renderBody w thenBody (ind + 1) out
      if !elseBody.isEmpty then
        out := out.push (sp ++ "else".toUTF8)
        out := renderBody w elseBody (ind + 1) out
      out := out.push (sp ++ "end".toUTF8)
    | .rule r =>
      let text := ruleText w r
      let rl := w.rules[r.idx]!
      out := out.push (sp ++ "rule ".toUTF8 ++ mkIdent w rl.head text ++ " ".toUTF8 ++ atBytes)
      for l in text do
        out := out.push (sp ++ l)
      out := renderNoteLines w rl.notes rl.arms (ind + 1) out
      if let some m := rl.means then
        let mn := w.meanings[m.idx]!
        out := out.push (sp ++ "  means ".toUTF8 ++ renderPlace mn.loc)
        out := renderMeaningLines w mn (Int.ofNat ind + 2) out
      out := out.push (sp ++ "end".toUTF8)
    | .shape s =>
      let text := shapeText w s
      let sh := w.shapes[s.idx]!
      out := out.push (sp ++ "shape ".toUTF8 ++ mkIdent w sh.head text ++ " ".toUTF8 ++ atBytes)
      for l in text do
        out := out.push (sp ++ l)
      out := renderNoteLines w sh.notes #[] (ind + 1) out
      out := out.push (sp ++ "end".toUTF8)
    return out
end

/-- `head@hash` for a parsed rule (SPEC 11), as raw bytes. -/
def ruleKey (w : World) (r : RuleId) : ByteArray :=
  mkIdent w w.rules[r.idx]!.head (ruleText w r)

/-- `head@hash` for a parsed shape, as raw bytes. -/
def shapeKey (w : World) (s : ShapeId) : ByteArray :=
  mkIdent w w.shapes[s.idx]!.head (shapeText w s)

private def latin1 (b : ByteArray) : String := Id.run do
  let mut cs : List Char := []
  for i in [:b.size] do
    cs := Char.ofNat (b.get! (b.size - 1 - i)).toNat :: cs
  return String.ofList cs

/-- `head@hash` for a parsed rule (SPEC 11), as latin-1 `String`. -/
def ruleId (w : World) (r : RuleId) : String :=
  latin1 (ruleKey w r)

/-- `head@hash` for a parsed shape, as latin-1 `String`. -/
def shapeId (w : World) (s : ShapeId) : String :=
  latin1 (shapeKey w s)

/-- Render a `state`/`slice` declaration or standalone/unattached meaning. -/
private def renderExtra (w : World) (e : Extra) (out0 : Array ByteArray) : Array ByteArray := Id.run do
  let mut out := out0
  match e with
  | .decl k t loc =>
    out := out.push (rstrip (nameOf w k ++ " ".toUTF8 ++ renderPlace loc ++ " ".toUTF8 ++ renderToks w t))
  | .means m =>
    let mn := w.meanings[m.idx]!
    let mut l := "means ".toUTF8 ++ renderPlace mn.loc
    if let some p := mn.pat then
      l := l ++ " ".toUTF8 ++ renderPattern w p
    out := out.push l
    out := renderMeaningLines w mn 1 out
    out := out.push "end".toUTF8
  return out

/-- The canonical model of a loaded program: its world, top-level and overlay nodes, as bytes. -/
def renderModel (w : World) (top : Array NodeId) (over : Array NodeId) : ByteArray := Id.run do
  let mut out : Array ByteArray := #[version]
  out := renderBody w top 0 out
  if !over.isEmpty then
    out := out.push "overlays".toUTF8
    out := renderBody w over 1 out
    out := out.push "end".toUTF8
  for e in w.extras do
    out := renderExtra w e out
  let mut s := ByteArray.empty
  for l in out do
    s := s ++ l
    s := s.push 10
  return s

/-- The canonical model of the program at `path` and its overlays (`docs/MODEL.md`). -/
def dumpModel
    (path : ByteArray)
    (overlays : Array ByteArray := #[])
    (read : Option Reader := none)
    : IO (Except Error ByteArray) := do
  match ← parseProgram path #[] overlays read with
  | .error e => return .error e
  | .ok p    => return .ok (renderModel p.world p.top p.over)

end Fiat.Model
