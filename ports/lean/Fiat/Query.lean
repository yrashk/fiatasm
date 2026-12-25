import Fiat.World
import Fiat.Engine
import Fiat.Settle
import Fiat.Model
import Fiat.Sha256

/-!
L3 queries (`docs/QUERY.md`): what a program's rules do, as canonical text, mirroring
`ports/rust/src/query.rs` and `ports/python/fiat/query.py`.

Layer: port L3, over the engine (L2) and the model dump (L1), whose token printing and
identities it reuses. Queries:
- `encode TEXT`   : TEXT appended as a new last line: its bytes and its expansion tree
- `line FILE:LINE`: the expansion trees of the top-level statements at FILE:LINE
- `rules HEAD`    : the rules for HEAD in the order `apply` tries them
- `class NAME`    : the rules with a capture of class NAME, in model order
- `show ID`       : the model of the rules and shapes whose identity is ID
- `means ID`      : the meanings of the rules and standalone meanings with identity ID, as trees
- `notes @WORD`   : the rules and shapes annotated @WORD, with those annotations
-/

namespace Fiat.Query

private def version : ByteArray := "fiat-query 1".toUTF8

private def spaces (ind : Nat) : ByteArray := Id.run do
  let n := 2 * ind
  let mut b := ByteArray.emptyWithCapacity n
  for _ in [:n] do
    b := b.push 32
  return b

/-- Strip trailing ASCII spaces (0x20). -/
private def rstripSpaces (l : ByteArray) : ByteArray := Id.run do
  let mut e := l.size
  while e > 0 && l.get! (e - 1) == 32 do
    e := e - 1
  if e == l.size then return l
  return l.extract 0 e

/-- Strip leading and trailing ASCII spaces (0x20). -/
private def trimSpaces (s : ByteArray) : ByteArray := Id.run do
  let mut a : Nat := 0
  while a < s.size && s.get! a == 32 do
    a := a + 1
  let mut b : Nat := s.size
  while b > a && s.get! (b - 1) == 32 do
    b := b - 1
  return s.extract a b

/-- Format a `UInt64` as lowercase hexadecimal without `0x` prefix. -/
def u64Hex (v : UInt64) : String := Id.run do
  if v == 0 then return "0"
  let mut x := v
  let mut cs : List Char := []
  while x != 0 do
    let d := (x &&& 0xf).toNat
    let c := if d < 10 then Char.ofNat (48 + d) else Char.ofNat (87 + d)
    cs := c :: cs
    x := x >>> 4
  return String.ofList cs

/-- Check whether `b` starts with `pfx`. -/
private def startsWith (b pfx : ByteArray) : Bool := Id.run do
  if b.size < pfx.size then return false
  for i in [:pfx.size] do
    if b.get! i != pfx.get! i then return false
  return true

/-- Find the first index of byte `c` in `b`, if any. -/
private def findByte? (b : ByteArray) (c : UInt8) : Option Nat := Id.run do
  for i in [:b.size] do
    if b.get! i == c then return some i
  return none

/-- Find the last index of byte `c` in `b`, if any. -/
private def rfindByte? (b : ByteArray) (c : UInt8) : Option Nat := Id.run do
  let mut i := b.size
  while i > 0 do
    i := i - 1
    if b.get! i == c then return some i
  return none

/-- Parse an ASCII decimal non-negative integer into `Int64`. -/
private def parseDecimal? (b : ByteArray) : Option Int64 := Id.run do
  if b.isEmpty then return none
  let mut v : Nat := 0
  for i in [:b.size] do
    let c := b.get! i
    if c < 48 || c > 57 then return none
    v := v * 10 + (c.toNat - 48)
  return some (Int64.ofNat v)

private def die (msg : ByteArray) : Error :=
  Error.mkFatal {} msg

private def dieStr (msg : String) : Error :=
  Error.mkFatalStr {} msg

/-- Settle the program with a trace: the world, its trace and the image. -/
private def runTraced
    (path : ByteArray)
    (args : Array ByteArray)
    (overlays : Array ByteArray)
    (read : Option Reader)
    : IO (Except Error (World × Trace × ByteArray)) := do
  match ← parseProgram path args overlays read with
  | .error e => return .error e
  | .ok p =>
    let w0 := { p.world with trace := some {} }
    match ← settleProgram w0 p.top p.lastover with
    | .error e => return .error e
    | .ok (image, w1) =>
      let tr := w1.trace.getD {}
      return .ok ({ w1 with trace := none }, tr, image)

/-- Render one trace frame and its children. -/
private partial def frameLines
    (w : World)
    (tr : Trace)
    (fi : Nat)
    (ind : Nat)
    (out0 : Array ByteArray)
    : Array ByteArray := Id.run do
  let f := tr.frames[fi]!
  let sp := spaces ind
  let atStr := s!"0x{u64Hex f.atPos.toUInt64} +{f.out1 - f.out0}"
  let mut out := out0
  let deeper ←
    match f.step with
    | .shape s covers =>
      out := out.push (sp ++ "shape ".toUTF8 ++ Model.shapeKey w s ++ " ".toUTF8 ++
        atStr.toUTF8 ++ (s!" covers {covers}").toUTF8)
      pure (ind + 1)
    | .stmt t =>
      out := out.push (rstripSpaces (sp ++ "stmt ".toUTF8 ++ atStr.toUTF8 ++ " ".toUTF8 ++
        Model.renderToks w t))
      match f.rule with
      | some (r, arm) =>
        out := out.push (sp ++ "  rule ".toUTF8 ++ Model.ruleKey w r ++ (s!" arm {arm}").toUTF8)
        pure (ind + 2)
      | none =>
        pure (ind + 1)
  for k in f.kids do
    out := frameLines w tr k deeper out
  return out

/-- The bytes and trees of the roots at `file:line`. -/
private def trees
    (w : World)
    (tr : Trace)
    (image : ByteArray)
    (file : ByteArray)
    (line : Int64)
    (out0 : Array ByteArray)
    : Array ByteArray := Id.run do
  let mut roots : Array Nat := #[]
  for f in tr.roots do
    match tr.frames[f]!.place with
    | some p =>
      if p.line == line && p.file == some file then
        roots := roots.push f
    | none => pure ()
  let mut l := "bytes".toUTF8
  for f in roots do
    let fr := tr.frames[f]!
    for i in [fr.out0 : fr.out1] do
      l := l ++ (" " ++ Sha256.hexByte (image.get! i)).toUTF8
  let mut out := out0.push l
  for f in roots do
    out := frameLines w tr f 0 out
  return out

/-- Every rule and shape node, nested ones included, in model order. -/
partial def walk (w : World) (nodes : Array NodeId) (out0 : Array NodeId) : Array NodeId := Id.run do
  let mut out := out0
  for n in nodes do
    match w.nodes[n.idx]!.kind with
    | .rule _ | .shape _ => out := out.push n
    | .if_ _ thenBody elseBody =>
      out := walk w thenBody out
      out := walk w elseBody out
    | .stmt _ => pure ()
  return out

/-- The rule and shape nodes of a parsed (not run) program and its overlays. -/
private def modelNodes
    (path : ByteArray)
    (args : Array ByteArray)
    (overlays : Array ByteArray)
    (read : Option Reader)
    : IO (Except Error (World × Array NodeId)) := do
  match ← parseProgram path args overlays read with
  | .error e => return .error e
  | .ok p =>
    let ns := walk p.world p.over (walk p.world p.top #[])
    return .ok (p.world, ns)

-- Meaning statement (SPEC 15) parser into fully bracketed expression trees.

private def consumeOp (t : Array Tok) (i : Nat) (o : Op) : Option Nat :=
  match t[i]? with
  | some (.op x) => if x == o then some (i + 1) else none
  | _ => none

mutual
  private partial def parseArgs (w : World) (t : Array Tok) (i0 : Nat) : Option (Array ByteArray × Nat) := Id.run do
    if let some i1 := consumeOp t i0 .rParen then
      return some (#[], i1)
    let mut a : Array ByteArray := #[]
    let mut i := i0
    while true do
      match parseExpr w t 1 i with
      | none => return none
      | some (e, i1) =>
        a := a.push e
        if let some i2 := consumeOp t i1 .rParen then
          return some (a, i2)
        match consumeOp t i1 .comma with
        | some i2 => i := i2
        | none => return none
    return none

  private partial def parseAtom (w : World) (t : Array Tok) (i0 : Nat) : Option (ByteArray × Nat) :=
    match t[i0]? with
    | none => none
    | some x =>
      let i := i0 + 1
      match x with
      | .num v => some ((toString v).toUTF8, i)
      | .str s => some (Model.quoteBytes s, i)
      | .op .lParen =>
        match parseExpr w t 1 i with
        | none => none
        | some (e, i1) =>
          match consumeOp t i1 .rParen with
          | some i2 => some (e, i2)
          | none => none
      | .op .minus =>
        match parseAtom w t i with
        | some (e, i1) => some ("(neg ".toUTF8 ++ e ++ ")".toUTF8, i1)
        | none => none
      | .op .tilde =>
        match parseAtom w t i with
        | some (e, i1) => some ("(not ".toUTF8 ++ e ++ ")".toUTF8, i1)
        | none => none
      | .op .bang =>
        match parseAtom w t i with
        | some (e, i1) => some ("(lnot ".toUTF8 ++ e ++ ")".toUTF8, i1)
        | none => none
      | .op .dollar => some ("$".toUTF8, i)
      | .id s _ =>
        let n := w.nameOf s
        if let some i1 := consumeOp t i .lParen then
          match parseArgs w t i1 with
          | none => none
          | some (args, i2) =>
            let o := Id.run do
              let mut acc := "(".toUTF8 ++ n
              for a in args do
                acc := acc ++ " ".toUTF8 ++ a
              return acc.push 41 -- ')'
            some (o, i2)
        else if let some i1 := consumeOp t i .lBracket then
          match parseExpr w t 1 i1 with
          | none => none
          | some (e, i2) =>
            match consumeOp t i2 .rBracket with
            | some i3 => some ("(index ".toUTF8 ++ n ++ " ".toUTF8 ++ e ++ ")".toUTF8, i3)
            | none => none
        else
          some (n, i)
      | _ => none

  private partial def parseExpr (w : World) (t : Array Tok) (lv : Int32) (i0 : Nat) : Option (ByteArray × Nat) := Id.run do
    let some (a0, i1) := parseAtom w t i0 | return none
    let mut a := a0
    let mut i := i1
    while true do
      match t[i]? with
      | some (.op o) =>
        let p := o.prec
        if p == 0 || p < lv then break
        match parseExpr w t (p + 1) (i + 1) with
        | none => return none
        | some (b, i2) =>
          a := "(".toUTF8 ++ o.asBytes ++ " ".toUTF8 ++ a ++ " ".toUTF8 ++ b ++ ")".toUTF8
          i := i2
      | _ => break
    return some (a, i)
end

/-- Parse one meaning statement, without its `if`/`else`/`end` nesting. -/
private def parseMeaningStmt (w : World) (t : Array Tok) : Option ByteArray :=
  match t[0]? with
  | some (Tok.id hSym _) =>
    let h := w.nameOf hSym
    if h == "if".toUTF8 then
      match parseExpr w t 1 1 with
      | some (e, i) => if i == t.size then some ("if ".toUTF8 ++ e) else none
      | none => none
    else if h == "else".toUTF8 || h == "end".toUTF8 then
      if t.size == 1 then some h else none
    else if h == "trap".toUTF8 then
      if t.size == 2 then
        match t[1]! with
        | .str s => some ("trap ".toUTF8 ++ Model.quoteBytes s)
        | _ => none
      else none
    else if h == "store".toUTF8 && (consumeOp t 1 .lParen).isSome then
      match parseArgs w t 2 with
      | some (a, i) =>
        if a.size == 3 && i == t.size then
          some ("store ".toUTF8 ++ a[0]! ++ " ".toUTF8 ++ a[1]! ++ " ".toUTF8 ++ a[2]!)
        else none
      | none => none
    else
      let destAndIdx : Option (ByteArray × Nat) :=
        if let some i1 := consumeOp t 1 .lBracket then
          match parseExpr w t 1 i1 with
          | none => none
          | some (e, i2) =>
            match consumeOp t i2 .rBracket with
            | some i3 => some ("(index ".toUTF8 ++ h ++ " ".toUTF8 ++ e ++ ")".toUTF8, i3)
            | none => none
        else
          some (h, 1)
      match destAndIdx with
      | none => none
      | some (dest, i1) =>
        match consumeOp t i1 .assign with
        | none => none
        | some i2 =>
          match parseExpr w t 1 i2 with
          | none => none
          | some (e, i3) =>
            if i3 == t.size then
              if dest == "pc".toUTF8 then some ("pc ".toUTF8 ++ e)
              else some ("set ".toUTF8 ++ dest ++ " ".toUTF8 ++ e)
            else none
  | _ => none

/-- A meaning's statements as trees, two spaces per level under its header. -/
private def meansLines (w : World) (m : Meaning) (out0 : Array ByteArray) : Except Error (Array ByteArray) := do
  let mut out := out0
  let mut d : Nat := 1
  for t in m.lines do
    let bad := fun () => Error.mkFatal m.loc ("not a meaning statement: ".toUTF8 ++ Model.renderToks w t)
    let some s := parseMeaningStmt w t | throw (bad ())
    if s == "else".toUTF8 || s == "end".toUTF8 then
      if d == 1 then throw (bad ())
      d := d - 1
    let opens := startsWith s "if ".toUTF8 || s == "else".toUTF8
    out := out.push (spaces d ++ s)
    if opens then
      d := d + 1
  if d != 1 then
    throw (Error.mkFatalStr m.loc "means without end")
  return out

/-- A standalone meaning's identity: its head and the digest of its pattern line. -/
private def meansKey (w : World) (p : Array Pat) : ByteArray :=
  w.nameOf (patHead p) ++ "@".toUTF8 ++
    (Model.digestLines #["  pat ".toUTF8 ++ Model.renderPattern w p]).toUTF8

/-- Answer query `q` about the program at `path` with `args` and overlay files: the canonical
    text (`docs/QUERY.md`), or the errors assembling it would report. `read` serves file
    contents; `none` reads the file system. -/
def query
    (path : ByteArray)
    (q : ByteArray)
    (args : Array ByteArray := #[])
    (overlays : Array ByteArray := #[])
    (read : Option Reader := none)
    : IO (Except Error ByteArray) := do
  let qt := trimSpaces q
  let (verb, arg) :=
    match findByte? qt 32 with
    | some i => (qt.extract 0 i, trimSpaces (qt.extract (i + 1) qt.size))
    | none   => (qt, ByteArray.empty)
  let mut out : Array ByteArray := #[version, rstripSpaces (verb ++ " ".toUTF8 ++ arg)]
  if verb == "encode".toUTF8 then
    let base : Reader := read.getD readFile
    let some text0 ← base path | return .error (die ("cannot read ".toUTF8 ++ path))
    let mut text := text0
    if text.size > 0 && text.get! (text.size - 1) != 10 then
      text := text.push 10
    text := text ++ arg
    text := text.push 10
    let mut lineCount : Int64 := 0
    for i in [:text.size] do
      if text.get! i == 10 then
        lineCount := lineCount + 1
    let wrappedRead : Reader := fun p => do
      if p == path then return some text
      else base p
    match ← runTraced path args overlays (some wrappedRead) with
    | .error e => return .error e
    | .ok (w, tr, image) =>
      out := trees w tr image path lineCount out
  else if verb == "line".toUTF8 then
    let (file, nBytes) :=
      match rfindByte? arg 58 with -- ':'
      | some i => (arg.extract 0 i, arg.extract (i + 1) arg.size)
      | none   => (ByteArray.empty, arg)
    let some lineNum := (if file.isEmpty then none else parseDecimal? nBytes)
      | return .error (dieStr "query: line FILE:LINE")
    match ← runTraced path args overlays read with
    | .error e => return .error e
    | .ok (w, tr, image) =>
      out := trees w tr image file lineNum out
  else if verb == "rules".toUTF8 then
    match ← parseProgram path args overlays read with
    | .error e => return .error e
    | .ok p =>
      match ← settleProgram p.world p.top p.lastover with
      | .error e => return .error e
      | .ok (_, w) =>
        if let some h := w.tab[arg]? then
          let mut r := firstRule w h
          while true do
            match r with
            | none => break
            | some ri =>
              let x := w.rules[ri.idx]!
              let ov := if x.over then " overlay".toUTF8 else ByteArray.empty
              out := out.push ("rule ".toUTF8 ++ Model.ruleKey w ri ++ " ".toUTF8 ++
                Model.renderPlace x.loc ++ ov)
              r := belowRule w ri h
  else if verb == "class".toUTF8 then
    match ← modelNodes path args overlays read with
    | .error e => return .error e
    | .ok (w, ns) =>
      for n in ns do
        match w.nodes[n.idx]!.kind with
        | .rule r =>
          let has := w.rules[r.idx]!.pat.any fun p =>
            match p with
            | .cap _ (some k) => w.nameOf k == arg
            | _ => false
          if has then
            out := out.push ("rule ".toUTF8 ++ Model.ruleKey w r ++ " ".toUTF8 ++
              Model.renderPlace w.nodes[n.idx]!.loc)
        | _ => pure ()
  else if verb == "show".toUTF8 then
    match ← modelNodes path args overlays read with
    | .error e => return .error e
    | .ok (w, ns) =>
      let mut hits : Array NodeId := #[]
      for n in ns do
        let k :=
          match w.nodes[n.idx]!.kind with
          | .rule r => Model.ruleKey w r
          | .shape s => Model.shapeKey w s
          | _ => ByteArray.empty
        if k == arg then
          hits := hits.push n
      if hits.isEmpty then
        return .error (die ("query: no rule or shape ".toUTF8 ++ arg))
      for n in hits do
        out := Model.renderNode w n 0 out
  else if verb == "means".toUTF8 then
    match ← modelNodes path args overlays read with
    | .error e => return .error e
    | .ok (w, ns) =>
      let mut hits : Nat := 0
      for n in ns do
        match w.nodes[n.idx]!.kind with
        | .rule r =>
          if Model.ruleKey w r == arg then
            hits := hits + 1
            match w.rules[r.idx]!.means with
            | some mid =>
              let m := w.meanings[mid.idx]!
              out := out.push ("means ".toUTF8 ++ arg ++ " ".toUTF8 ++ Model.renderPlace m.loc)
              match meansLines w m out with
              | .error e => return .error e
              | .ok out' => out := out'
            | none =>
              out := out.push ("means ".toUTF8 ++ arg ++ " none".toUTF8)
        | _ => pure ()
      for e in w.extras do
        match e with
        | .means mid =>
          let m := w.meanings[mid.idx]!
          if let some p := m.pat then
            if meansKey w p == arg then
              hits := hits + 1
              out := out.push ("means ".toUTF8 ++ arg ++ " ".toUTF8 ++ Model.renderPlace m.loc)
              match meansLines w m out with
              | .error e => return .error e
              | .ok out' => out := out'
        | _ => pure ()
      if hits == 0 then
        return .error (die ("query: no rule or meaning ".toUTF8 ++ arg))
  else if verb == "notes".toUTF8 then
    if arg.size < 2 || arg.get! 0 != 64 then -- '@'
      return .error (dieStr "query: notes @WORD")
    let word := arg.extract 1 arg.size
    match ← modelNodes path args overlays read with
    | .error e => return .error e
    | .ok (w, ns) =>
      let filterNotes (notes : Notes) : Notes :=
        notes.filter fun t =>
          match t[1]? with
          | some (Tok.id s _) => w.nameOf s == word
          | _ => false
      for n in ns do
        match w.nodes[n.idx]!.kind with
        | .rule r =>
          let rl := w.rules[r.idx]!
          let rNotes := filterNotes rl.notes
          let arms := rl.arms.map fun a => { a with notes := filterNotes a.notes }
          if !rNotes.isEmpty || arms.any (fun a => !a.notes.isEmpty) then
            out := out.push ("rule ".toUTF8 ++ Model.ruleKey w r ++ " ".toUTF8 ++
              Model.renderPlace w.nodes[n.idx]!.loc)
            out := Model.renderNoteLines w rNotes arms 1 out
        | .shape s =>
          let sh := w.shapes[s.idx]!
          let sNotes := filterNotes sh.notes
          if !sNotes.isEmpty then
            out := out.push ("shape ".toUTF8 ++ Model.shapeKey w s ++ " ".toUTF8 ++
              Model.renderPlace w.nodes[n.idx]!.loc)
            out := Model.renderNoteLines w sNotes #[] 1 out
        | _ => pure ()
  else
    return .error (dieStr "query: encode TEXT, line FILE:LINE, rules HEAD, class NAME, show ID, means ID or notes @WORD")
  let mut s := ByteArray.empty
  for l in out do
    s := s ++ l
    s := s.push 10
  return .ok s

/-- CLI entry point for `--query Q [--with RULES.fi]... IN.fi OUT [ARG...]`. -/
def runQueryCli
    (q : ByteArray)
    (input : ByteArray)
    (outPath : String)
    (args : Array ByteArray := #[])
    (overlays : Array ByteArray := #[])
    : IO UInt32 := do
  match ← query input q args overlays none with
  | .ok result =>
    try
      IO.FS.writeBinFile (System.FilePath.mk outPath) result
      return 0
    catch _ =>
      let stderr ← IO.getStderr
      stderr.write ("fiat: cannot write ".toUTF8 ++ outPath.toUTF8 ++ "\n".toUTF8)
      return 1
  | .error err =>
    let stderr ← IO.getStderr
    stderr.write err.report
    return 1

end Fiat.Query
