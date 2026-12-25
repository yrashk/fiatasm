import Std.Data.HashMap
import Fiat.World
import Fiat.Engine
import Fiat.Built

/-!
Emit a loaded program as Lean 4 code that builds its model (`Fiat.Built`).

Layer: port L4, mirroring `ports/rust/src/codegen.rs`. `fiat-lean --emit-code IN OUT`
writes a pure-ASCII Lean 4 module holding a compact base64 varint-encoded `Program`
table whose `program read` returns the `Loaded` world, top-level nodes and overlay nodes
that loading `IN` gives (meanings, state/slice declarations and annotations included),
without lexing or parsing. Encoding the static tables as a single pure-ASCII string
keeps `lean` elaboration and `leanc` compilation fast even on large cores.
-/

namespace Fiat.Codegen

private def b64Chars : ByteArray :=
  "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/".toUTF8

/-- Encode raw bytes as standard base64 ASCII. -/
def encodeBase64 (bs : ByteArray) : String := Id.run do
  let n := bs.size
  let mut out := ByteArray.emptyWithCapacity (((n + 2) / 3) * 4)
  let mut i : Nat := 0
  while i + 3 <= n do
    let a := (bs.get! i).toUInt32
    let b := (bs.get! (i + 1)).toUInt32
    let c := (bs.get! (i + 2)).toUInt32
    let v := (a <<< 16) ||| (b <<< 8) ||| c
    out := out.push (b64Chars.get! ((v >>> 18) &&& 63).toNat)
    out := out.push (b64Chars.get! ((v >>> 12) &&& 63).toNat)
    out := out.push (b64Chars.get! ((v >>> 6) &&& 63).toNat)
    out := out.push (b64Chars.get! (v &&& 63).toNat)
    i := i + 3
  let rem := n - i
  if rem == 1 then
    let a := (bs.get! i).toUInt32
    let v := a <<< 16
    out := out.push (b64Chars.get! ((v >>> 18) &&& 63).toNat)
    out := out.push (b64Chars.get! ((v >>> 12) &&& 63).toNat)
    out := out.push 61 -- '='
    out := out.push 61 -- '='
  else if rem == 2 then
    let a := (bs.get! i).toUInt32
    let b := (bs.get! (i + 1)).toUInt32
    let v := (a <<< 16) ||| (b <<< 8)
    out := out.push (b64Chars.get! ((v >>> 18) &&& 63).toNat)
    out := out.push (b64Chars.get! ((v >>> 12) &&& 63).toNat)
    out := out.push (b64Chars.get! ((v >>> 6) &&& 63).toNat)
    out := out.push 61 -- '='
  return String.fromUTF8! out

private def putVarUInt (out0 : ByteArray) (v0 : UInt64) : ByteArray := Id.run do
  let mut out := out0
  let mut v := v0
  while v >= 0x80 do
    out := out.push ((v &&& 0x7f) ||| 0x80).toUInt8
    v := v >>> 7
  out := out.push v.toUInt8
  return out

@[inline] private def putVarNat (out : ByteArray) (v : Nat) : ByteArray :=
  putVarUInt out (UInt64.ofNat v)

@[inline] private def putZigZag (out : ByteArray) (v : Int64) : ByteArray :=
  let u := v.toUInt64
  let zz : UInt64 := (u <<< 1) ^^^ (Int64.shiftRight v 63).toUInt64
  putVarUInt out zz

private def putBytes (out : ByteArray) (bs : ByteArray) : ByteArray :=
  putVarNat out bs.size ++ bs

private def putBytesArray (out0 : ByteArray) (arr : Array ByteArray) : ByteArray := Id.run do
  let mut out := putVarNat out0 arr.size
  for b in arr do
    out := putBytes out b
  return out

/-- Encode a `Built.Program` into the pure-ASCII base64 blob accepted by `Built.decodeProgram`. -/
def encodeProgram (p : Built.Program) : String := Id.run do
  let mut out := ByteArray.emptyWithCapacity (p.code.size * 2 + 1024)
  out := putBytesArray out p.syms
  out := putVarNat out p.ghosts.size
  for g in p.ghosts do
    out := putVarNat out g
  out := putVarNat out p.units.size
  for (id, img) in p.units do
    out := putVarNat out id
    out := putBytes out img
  out := putBytesArray out p.files
  out := putBytesArray out p.strs
  out := putVarNat out p.code.size
  for v in p.code do
    out := putZigZag out v
  return encodeBase64 out

private structure Pool where
  items : Array ByteArray := #[]
  index : Std.HashMap ByteArray Int64 := {}

private def Pool.intern (p : Pool) (s : ByteArray) : Int64 × Pool :=
  match p.index[s]? with
  | some i => (i, p)
  | none =>
    let i := Int64.ofNat p.items.size
    (i, { items := p.items.push s, index := p.index.insert s i })

private structure EmitState where
  code  : Array Int64 := #[]
  files : Pool := {}
  strs  : Pool := {}

private abbrev EmitM := StateM EmitState

@[inline] private def put (v : Int64) : EmitM Unit :=
  modify fun s => { s with code := s.code.push v }

@[inline] private def putNat (v : Nat) : EmitM Unit :=
  put (Int64.ofNat v)

@[inline] private def putSym (s : SymId) : EmitM Unit :=
  putNat s.idx

@[inline] private def putOptSym (s : Option SymId) : EmitM Unit :=
  match s with
  | some id => putSym id
  | none    => put (-1)

private def putPlace (loc : Where) : EmitM Unit := do
  let f ← match loc.file with
    | none => pure (-1 : Int64)
    | some fb =>
      modifyGet fun s =>
        let (i, files') := s.files.intern fb
        (i, { s with files := files' })
  put f
  put loc.line

mutual
  private partial def putTok (x : Tok) : EmitM Unit := do
    match x with
    | .id s l =>
      put 0; putSym s; put (if l then 1 else 0)
    | .op o =>
      put 1; putNat o.toIndex
    | .num v =>
      put 2; put v
    | .str bs =>
      let idx ← modifyGet fun s =>
        let (i, strs') := s.strs.intern bs
        (i, { s with strs := strs' })
      put 3; put idx
    | .pos v =>
      put 4; put v
    | .grp g =>
      put 5; putToks g

  private partial def putToks (ts : Array Tok) : EmitM Unit := do
    putNat ts.size
    for x in ts do
      putTok x
end

private def putNotes (notes : Notes) : EmitM Unit := do
  putNat notes.size
  for t in notes do
    putToks t

private def putPat (p : Array Pat) : EmitM Unit := do
  putNat p.size
  for q in p do
    match q with
    | .lit t => put 0; putTok t
    | .cap name cls => put 1; putSym name; putOptSym cls

private def putMeaning (m : Meaning) : EmitM Unit := do
  putPlace m.loc
  match m.pat with
  | some p => put 1; putPat p
  | none   => put 0
  putNat m.lines.size
  for t in m.lines do
    putToks t

mutual
  private partial def putBody (w : World) (nodes : Array NodeId) : EmitM Unit := do
    putNat nodes.size
    for n in nodes do
      putNode w n

  private partial def putNode (w : World) (n : NodeId) : EmitM Unit := do
    let nd := w.nodes[n.idx]!
    match nd.kind with
    | .stmt t =>
      put 0; putPlace nd.loc; putToks t
    | .if_ cond thenB elseB =>
      put 1; putPlace nd.loc; putToks cond; putBody w thenB; putBody w elseB
    | .rule r =>
      let rl := w.rules[r.idx]!
      put 2; putPlace nd.loc; putPat rl.pat
      putNat rl.arms.size
      for a in rl.arms do
        putToks a.guard; putBody w a.body; putNotes a.notes
      match rl.means with
      | some m => put 1; putMeaning w.meanings[m.idx]!
      | none   => put 0
      putNotes rl.notes
    | .shape s =>
      let sh := w.shapes[s.idx]!
      put 3; putPlace nd.loc; putNat sh.lines.size
      for l in sh.lines do
        match l with
        | .stmt p => put 0; putPat p
        | .gap name lo hi nots =>
          put 1; putSym name; put lo; put hi; putNat nots.size
          for q in nots do
            match q with
            | .has h => put 0; putSym h
            | .pat p => put 1; putPat p
        | .block name => put 2; putSym name
      putToks sh.guard; putBody w sh.body; putNotes sh.notes
end

private def putExtra (w : World) (e : Extra) : EmitM Unit := do
  match e with
  | .decl k t loc => put 0; putSym k; putToks t; putPlace loc
  | .means m      => put 1; putMeaning w.meanings[m.idx]!

/-- Sanitize a source path for a pure-ASCII doc comment. -/
private def asciiPath (s : ByteArray) : String := Id.run do
  let mut out := ByteArray.emptyWithCapacity s.size
  for i in [:s.size] do
    let c := s.get! i
    if 0x20 <= c && c <= 0x7e && c != 45 && c != 47 then -- printable ASCII, avoid -/
      out := out.push c
    else if c == 45 || c == 47 then
      out := out.push c
    else
      out := out.push 63 -- '?'
  return String.fromUTF8! out

/-- Wrap a base64 string into 100-column Lean 4 multiline string lines using `\`. -/
private def wrapBase64 (b64 : String) : String := Id.run do
  let bs := b64.toUTF8
  let mut out := ByteArray.emptyWithCapacity (bs.size + (bs.size / 100) * 3 + 4)
  let mut i : Nat := 0
  while i < bs.size do
    let stop := min (i + 100) bs.size
    out := out ++ bs.extract i stop
    if stop < bs.size then
      out := out.push 92 -- '\\'
      out := out.push 10 -- '\n'
    i := stop
  return String.fromUTF8! out

/-- Build the `Built.Program` table from a loaded `World`. -/
def buildProgramData (w : World) (top over : Array NodeId) : Built.Program := Id.run do
  let act : EmitM Unit := do
    putBody w top
    putBody w over
    putNat w.extras.size
    for x in w.extras do
      putExtra w x
  let (_, st) := act.run {}
  let syms := w.syms.map (·.name)
  let mut ghosts : Array Nat := #[]
  let mut units : Array (Nat × ByteArray) := #[]
  for i in [:w.syms.size] do
    let s := w.syms[i]!
    if s.ghost then
      ghosts := ghosts.push i
    if let some b := s.unitBytes then
      units := units.push (i, b)
  return {
    syms := syms
    ghosts := ghosts
    units := units
    files := st.files.items
    strs := st.strs.items
    code := st.code
  }

/-- Lean 4 source for a loaded world, its top-level and overlay nodes; `src` names the source. -/
def emitWorld (w : World) (top over : Array NodeId) (src : ByteArray) : String :=
  let prog := buildProgramData w top over
  let blob := wrapBase64 (encodeProgram prog)
  let srcStr := asciiPath src
  "import Fiat\n\n" ++
  s!"/-!\nThe model of {srcStr}, generated by `fiat-lean --emit-code`. Do not edit.\n\n" ++
  "`program read` -> `Fiat.Loaded` (`world`, `top`, `over`), as loading the source would give\n" ++
  "them; `run args read` assembles it. Encoding: `Fiat.Built`.\n-/\n\n" ++
  "namespace Generated\n\n" ++
  "def programData : Fiat.Built.Program := Fiat.Built.decodeProgram \"\\\n" ++
  blob ++
  "\"\n\n" ++
  "def program (read : Option Fiat.Reader := none) : IO Fiat.Loaded :=\n" ++
  "  Fiat.Built.program programData read\n\n" ++
  "def run (args : Array ByteArray := #[]) (read : Option Fiat.Reader := none) : IO (Except Fiat.Error ByteArray) :=\n" ++
  "  Fiat.Built.run programData args read\n\n" ++
  "end Generated\n"

/-- Lean 4 source that builds the model of the program at `path` and its overlays. -/
def emitCode
    (path : ByteArray)
    (overlays : Array ByteArray := #[])
    (read : Option Reader := none)
    : IO (Except Error ByteArray) := do
  match ← parseProgram path #[] overlays read with
  | .error e => return .error e
  | .ok p    => return .ok (emitWorld p.world p.top p.over path).toUTF8

end Fiat.Codegen
