import Fiat.World
import Fiat.Engine
import Fiat.Model

/-!
Builder for generated models (`Fiat.Codegen`): a program as compact static data, no parser.

Layer: port L4, mirroring `ports/rust/src/built.rs`. A module written by
`fiat-lean --emit-code IN OUT` holds a `Program` (decoded from a pure-ASCII base64
varint blob via `decodeProgram`): symbol names, ghost and unit symbols, file names,
string tokens and one `code` table. `program` walks it and builds the `Loaded` world,
top-level nodes and overlay nodes before overlay linking; `run` links and settles it as
`fiat0 IN OUT ARG...` would; `dump` renders the canonical model.

`code` is prefix-encoded `Int64`s; `-1` is "none", symbols index `syms`:
- program: BODY(top) BODY(over) n EXTRA*n
- BODY: n NODE*n; TOKS: n TOK*n; WHERE: file line; PAT: n (0 TOK | 1 cap cls)*n
- TOK: 0 sym local | 1 op | 2 num | 3 str | 4 pos | 5 TOKS (group); `op` indexes `Op.all`
- NODE: 0 WHERE TOKS (stmt) | 1 WHERE TOKS BODY BODY (if)
  | 2 WHERE PAT n (TOKS BODY NOTES)*n has MEANING? NOTES (rule)
  | 3 WHERE n LINE*n TOKS BODY NOTES (shape)
- NOTES: n TOKS*n, annotations (SPEC 13), each from its `@`; `0` for none
- LINE: 0 PAT (statement) | 1 name lo hi m (0 sym | 1 PAT)*m (gap) | 2 name (block)
- MEANING: WHERE haspat PAT? n TOKS*n; EXTRA: 0 kind TOKS WHERE (state/slice) | 1 MEANING
-/

namespace Fiat.Built

/-- A generated program: the tables `fiat-lean --emit-code` writes. -/
structure Program where
  /-- Symbol names, by id. -/
  syms   : Array ByteArray
  /-- Ghost symbols. -/
  ghosts : Array Nat
  /-- `use` unit symbols and their images. -/
  units  : Array (Nat × ByteArray)
  /-- File names, by index. -/
  files  : Array ByteArray
  /-- String tokens, by index. -/
  strs   : Array ByteArray
  /-- Top-level nodes, overlay nodes and extras. -/
  code   : Array Int64
  deriving Inhabited

@[inline] private def b64Val (c : UInt8) : UInt32 :=
  if 65 <= c && c <= 90 then (c - 65).toUInt32         -- A-Z
  else if 97 <= c && c <= 122 then (c - 71).toUInt32   -- a-z
  else if 48 <= c && c <= 57 then (c + 4).toUInt32     -- 0-9
  else if c == 43 then 62                              -- +
  else if c == 47 then 63                              -- /
  else 255

/-- Decode standard base64 ASCII string into raw bytes. -/
def decodeBase64 (s : String) : ByteArray := Id.run do
  let bs := s.toUTF8
  let mut out := ByteArray.emptyWithCapacity ((bs.size * 3) / 4 + 4)
  let mut acc : UInt32 := 0
  let mut bits : UInt32 := 0
  for i in [:bs.size] do
    let c := bs.get! i
    if c == 61 then -- '='
      break
    let v := b64Val c
    if v < 64 then
      acc := (acc <<< 6) ||| v
      bits := bits + 6
      if bits >= 8 then
        bits := bits - 8
        out := out.push ((acc >>> bits) &&& 0xff).toUInt8
  return out

private def readVarUInt (bs : ByteArray) (p0 : Nat) : UInt64 × Nat := Id.run do
  let mut p := p0
  let mut v : UInt64 := 0
  let mut shift : UInt64 := 0
  while p < bs.size do
    let b := bs.get! p
    p := p + 1
    v := v ||| ((b &&& 0x7f).toUInt64 <<< shift)
    if (b &&& 0x80) == 0 then
      break
    shift := shift + 7
  return (v, p)

@[inline] private def readVarNat (bs : ByteArray) (p : Nat) : Nat × Nat :=
  let (v, p') := readVarUInt bs p
  (v.toNat, p')

@[inline] private def readZigZag (bs : ByteArray) (p : Nat) : Int64 × Nat :=
  let (zz, p') := readVarUInt bs p
  let u := (zz >>> 1) ^^^ (0 - (zz &&& 1))
  (u.toInt64, p')

private def readBytes (bs : ByteArray) (p0 : Nat) : ByteArray × Nat :=
  let (n, p1) := readVarNat bs p0
  (bs.extract p1 (p1 + n), p1 + n)

private def readBytesArray (bs : ByteArray) (p0 : Nat) : Array ByteArray × Nat := Id.run do
  let (n, p1) := readVarNat bs p0
  let mut p := p1
  let mut arr := Array.mkEmpty n
  for _ in [:n] do
    let (item, p') := readBytes bs p
    arr := arr.push item
    p := p'
  return (arr, p)

/-- Decode a `Program` from the pure-ASCII base64 varint blob written by `Fiat.Codegen`. -/
def decodeProgram (blob : String) : Program := Id.run do
  let bs := decodeBase64 blob
  let (syms, p0) := readBytesArray bs 0
  let (nGhosts, p1) := readVarNat bs p0
  let mut p := p1
  let mut ghosts := Array.mkEmpty nGhosts
  for _ in [:nGhosts] do
    let (g, p') := readVarNat bs p
    ghosts := ghosts.push g
    p := p'
  let (nUnits, p1) := readVarNat bs p
  p := p1
  let mut units := Array.mkEmpty nUnits
  for _ in [:nUnits] do
    let (id, p') := readVarNat bs p
    let (img, p'') := readBytes bs p'
    units := units.push (id, img)
    p := p''
  let (files, p2) := readBytesArray bs p
  let (strs, p3) := readBytesArray bs p2
  let (nCode, p4) := readVarNat bs p3
  p := p4
  let mut code := Array.mkEmpty nCode
  for _ in [:nCode] do
    let (v, p') := readZigZag bs p
    code := code.push v
    p := p'
  return { syms := syms, ghosts := ghosts, units := units, files := files, strs := strs, code := code }

private structure BState where
  w     : World
  y     : Array SymId
  files : Array ByteArray
  strs  : Array ByteArray
  code  : Array Int64
  pc    : Nat := 0

private abbrev BuildM := StateM BState

@[inline] private def nextWord : BuildM Int64 :=
  modifyGet fun s => (s.code[s.pc]!, { s with pc := s.pc + 1 })

@[inline] private def nextCount : BuildM Nat := do
  return (← nextWord).toUInt64.toNat

@[inline] private def nextSym : BuildM SymId := do
  let i ← nextCount
  return (← get).y[i]!

@[inline] private def nextSymOpt : BuildM (Option SymId) := do
  let v ← nextWord
  if v < 0 then return none
  return some (← get).y[v.toUInt64.toNat]!

mutual
  private partial def readTok : BuildM Tok := do
    match ← nextWord with
    | 0 =>
      let s ← nextSym
      let sc ← nextWord
      return .id s (sc != 0)
    | 1 =>
      let idx ← nextCount
      return .op (Op.fromIndex? idx).get!
    | 2 =>
      return .num (← nextWord)
    | 3 =>
      let idx ← nextCount
      return .str (← get).strs[idx]!
    | 4 =>
      return .pos (← nextWord)
    | _ =>
      return .grp (← readToks)

  private partial def readToks : BuildM (Array Tok) := do
    let n ← nextCount
    let mut ts := Array.mkEmpty n
    for _ in [:n] do
      ts := ts.push (← readTok)
    return ts
end

private def readNotes : BuildM Notes := do
  let n ← nextCount
  let mut ns := Array.mkEmpty n
  for _ in [:n] do
    ns := ns.push (← readToks)
  return ns

private def readPlace : BuildM Where := do
  let f ← nextWord
  let st ← get
  let file := if f < 0 then none else some st.files[f.toUInt64.toNat]!
  let line ← nextWord
  return { file := file, line := line }

private def readPat : BuildM (Array Pat) := do
  let n ← nextCount
  let mut ps := Array.mkEmpty n
  for _ in [:n] do
    if (← nextWord) == 0 then
      ps := ps.push (.lit (← readTok))
    else
      let name ← nextSym
      let cls ← nextSymOpt
      ps := ps.push (.cap name cls)
  return ps

private def readShapeLine : BuildM ShapeLine := do
  match ← nextWord with
  | 0 => return .stmt (← readPat)
  | 1 =>
    let name ← nextSym
    let lo ← nextWord
    let hi ← nextWord
    let m ← nextCount
    let mut nots := Array.mkEmpty m
    for _ in [:m] do
      if (← nextWord) == 0 then
        nots := nots.push (.has (← nextSym))
      else
        nots := nots.push (.pat (← readPat))
    return .gap name lo hi nots
  | _ => return .block (← nextSym)

private def readMeaning : BuildM MeaningId := do
  let loc ← readPlace
  let hasPat ← nextWord
  let pat ← if hasPat != 0 then pure (some (← readPat)) else pure none
  let n ← nextCount
  let mut lines := Array.mkEmpty n
  for _ in [:n] do
    lines := lines.push (← readToks)
  modifyGet fun s =>
    let id : MeaningId := ⟨s.w.meanings.size⟩
    let w := { s.w with meanings := s.w.meanings.push { pat := pat, lines := lines, loc := loc } }
    (id, { s with w := w })

mutual
  private partial def readBody : BuildM (Array NodeId) := do
    let n ← nextCount
    let mut ns := Array.mkEmpty n
    for _ in [:n] do
      ns := ns.push (← readNode)
    return ns

  private partial def readNode : BuildM NodeId := do
    let k ← nextWord
    let loc ← readPlace
    let kind ←
      match k with
      | 0 => pure (NodeKind.stmt (← readToks))
      | 1 =>
        let cond ← readToks
        let thenB ← readBody
        let elseB ← readBody
        pure (NodeKind.if_ cond thenB elseB)
      | 2 =>
        let pat ← readPat
        let n ← nextCount
        let mut arms := Array.mkEmpty n
        for _ in [:n] do
          let g ← readToks
          let b ← readBody
          let ns ← readNotes
          arms := arms.push { guard := g, body := b, notes := ns }
        let hasMeans ← nextWord
        let means ← if hasMeans != 0 then pure (some (← readMeaning)) else pure none
        let notes ← readNotes
        let rid ← modifyGet fun s =>
          let id : RuleId := ⟨s.w.rules.size⟩
          let rl : Rule := { pat := pat, arms := arms, older := none, over := false, loc := loc, means := means, notes := notes }
          (id, { s with w := { s.w with rules := s.w.rules.push rl } })
        pure (NodeKind.rule rid)
      | _ =>
        let n ← nextCount
        let mut lines := Array.mkEmpty n
        for _ in [:n] do
          lines := lines.push (← readShapeLine)
        let guard ← readToks
        let body ← readBody
        let notes ← readNotes
        let sid ← modifyGet fun s =>
          let id : ShapeId := ⟨s.w.shapes.size⟩
          let sh : Shape := { lines := lines, guard := guard, body := body, older := none, loc := loc, notes := notes }
          (id, { s with w := { s.w with shapes := s.w.shapes.push sh } })
        pure (NodeKind.shape sid)
    modifyGet fun s =>
      let id : NodeId := ⟨s.w.nodes.size⟩
      (id, { s with w := { s.w with nodes := s.w.nodes.push { kind := kind, loc := loc } } })
end

/-- Build a generated program's model: `Loaded` (`world`, `top`, `over`), as
    `loadProgram` gives them. `read` serves files for `file()`; `none` reads the file system. -/
def program (g : Program) (read : Option Reader := none) : IO Loaded := do
  let ctxRef ← IO.mkRef ({ read := read.getD readFile } : Ctx)
  let mut w := World.new ctxRef
  let mut y : Array SymId := Array.mkEmpty g.syms.size
  for s in g.syms do
    let (id, w') := w.intern s
    y := y.push id
    w := w'
  for gi in g.ghosts do
    let sid := y[gi]!
    w := { w with syms := w.syms.modify sid.idx fun sym => { sym with ghost := true } }
  for (ui, img) in g.units do
    let sid := y[ui]!
    w := { w with syms := w.syms.modify sid.idx fun sym => { sym with unitBytes := some img } }
  let buildAct : BuildM (Array NodeId × Array NodeId) := do
    let top ← readBody
    let over ← readBody
    let n ← nextCount
    for _ in [:n] do
      if (← nextWord) == 0 then
        let k ← nextSym
        let t ← readToks
        let loc ← readPlace
        modify fun s => { s with w := { s.w with extras := s.w.extras.push (.decl k t loc) } }
      else
        let m ← readMeaning
        modify fun s => { s with w := { s.w with extras := s.w.extras.push (.means m) } }
    return (top, over)
  let ((top, over), st) := buildAct.run { w := w, y := y, files := g.files, strs := g.strs, code := g.code }
  return { world := st.w, top := top, over := over }

/-- Assemble a generated program with ARGs (as `fiat0`'s `ARG...`): the image, or its errors. -/
def run (g : Program) (args : Array ByteArray := #[]) (read : Option Reader := none) : IO (Except Error ByteArray) := do
  let loaded ← program g read
  loaded.world.ctx.modify fun c => { c with args := args }
  match ← linkWorld loaded.world loaded.over with
  | .error e => return .error e
  | .ok (lastover, w) => runProgram w loaded.top lastover

/-- The canonical model dump (`docs/MODEL.md`) of a generated program. -/
def dump (g : Program) : IO (Except Error ByteArray) := do
  let loaded ← program g none
  return .ok (Fiat.Model.renderModel loaded.world loaded.top loaded.over)

end Fiat.Built
