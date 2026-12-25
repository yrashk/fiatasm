import Std.Data.HashMap
import Std.Data.HashSet

/-!
Encoder generator (`docs/ENCODERS.md`): a `fiat-ruledb 2` rule database in, one self-contained
Lean 4 module out.

Layer: port L4 generator, over the rule database text (`docs/RULEDB.md`) only — no engine,
no dependency on `Fiat.World` or `Fiat.Model`, Lean 4 standard library only.

Generated module:
  `classes`        every register class `#[(class, #[(register, value)])]`, in database order
  `inductive Cls`  one per register class, with `fromName`, `fromValue`, `fromArg`, `name`, `value`
  `def <rule>`     one per rule with a linear non-pc form: operands in pattern order (taking
                   `at_ : Int64` first when a form has a relative operand), returning
                   `Option ByteArray`
  `byId`           `(id : String) (at_ : Int64) (args : Array String) : Option ByteArray`
  `takesAt`        `(id : String) : Bool`
  `why`            `(id : String) (at_ : Int64) (args : Array String) : Option String`

Invariants:
  - Output depends only on the database bytes (deterministic, no hash-order dependence).
  - Generated module compiles standalone with `lean -DwarningAsError=true` (zero warnings, stdlib only).
-/

namespace Fiat.Encoder

private structure Op where
  name : String
  cls : Option String
  base : String
  cols : Array (Nat × ByteArray)
  regs : Array String
  neg : Option (Int64 × ByteArray)
  rel : Option Int64
  deriving Inhabited

private structure Form where
  id : String
  k : String
  arm : Nat
  bytes : ByteArray
  pc : Bool
  ops : Array Op
  linear : Bool
  deriving Inhabited

private structure Rule where
  id : String
  head : String
  pat : Array String
  place : String
  deriving Inhabited

private structure Arm where
  guard : Array String
  stmts : Array (Array String)
  deriving Inhabited

private structure Db where
  rules : Array Rule
  classes : Array (String × Array (String × Int64))
  forms : Array Form
  arms : Std.HashMap String (Array Arm)

private def bad (msg : String) : Except String α :=
  .error s!"rule database: {msg}"

private def bytesToLatin1 (bs : ByteArray) : String := Id.run do
  let mut s := ""
  for i in [:bs.size] do
    s := s.push (Char.ofNat (bs.get! i).toNat)
  return s

private def latin1ToText (s : String) : String := Id.run do
  let mut bs := ByteArray.emptyWithCapacity s.length
  for c in s.toList do
    bs := bs.push (UInt8.ofNat (c.toNat % 256))
  match String.fromUTF8? bs with
  | some u => u
  | none => s

private def isHexDigit (c : Char) : Bool :=
  (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')

private def hexVal (c : Char) : Nat :=
  if c >= '0' && c <= '9' then c.toNat - '0'.toNat
  else if c >= 'a' && c <= 'f' then 10 + (c.toNat - 'a'.toNat)
  else 10 + (c.toNat - 'A'.toNat)

private def hexDigitLower (n : Nat) : Char :=
  if n < 10 then Char.ofNat ('0'.toNat + n)
  else Char.ofNat ('a'.toNat + (n - 10))

private def u64ToHex (v : UInt64) : String := Id.run do
  if v == 0 then return "0x0"
  let mut x := v
  let mut digits : Array Char := #[]
  while x != 0 do
    digits := digits.push (hexDigitLower (x &&& 0xf).toNat)
    x := x >>> 4
  let mut out := "0x"
  for i in [:digits.size] do
    out := out.push digits[digits.size - 1 - i]!
  return out

private def parseHexU64 (s : String) : Except String UInt64 := do
  if s.isEmpty then bad s!"bad number {s}"
  let mut acc : UInt64 := 0
  for c in s.toList do
    if !isHexDigit c then
      return ← bad s!"bad number {s}"
    acc := (acc <<< 4) ||| UInt64.ofNat (hexVal c)
  return acc

private def dropStr (s : String) (n : Nat) : String :=
  (s.drop n).toString

private def trimStr (s : String) : String :=
  s.trimAscii.toString

/-- A database number (`0xHEX` or `-0xHEX`) as a signed 64-bit value. -/
private def parseNum (s : String) : Except String Int64 := do
  let (neg, rest) :=
    if s.startsWith "-" then (true, dropStr s 1) else (false, s)
  let h :=
    if rest.startsWith "0x" || rest.startsWith "0X" then dropStr rest 2 else rest
  let v ← parseHexU64 h
  let u := if neg then (0 : UInt64) - v else v
  return u.toInt64

private def parseDecI64 (s : String) : Except String Int64 := do
  match s.toInt? with
  | some n =>
    if n >= -9223372036854775808 && n <= 9223372036854775807 then
      return Int64.ofInt n
    else
      bad s!"bad number {s}"
  | none => bad s!"bad number {s}"

private def parseHx (s : String) : Except String ByteArray := do
  if s == "-" then return ByteArray.empty
  let cs := s.toList.toArray
  if cs.size % 2 != 0 then
    return ← bad s!"bad bytes {s}"
  let mut out := ByteArray.emptyWithCapacity (cs.size / 2)
  for i in [:cs.size / 2] do
    let hi := cs[2 * i]!
    let lo := cs[2 * i + 1]!
    if !isHexDigit hi || !isHexDigit lo then
      return ← bad s!"bad bytes {s}"
    out := out.push (UInt8.ofNat (hexVal hi * 16 + hexVal lo))
  return out

private def isPySpace (c : Char) : Bool :=
  c == ' ' || c == '\t' || c == '\n' || c == '\r' ||
  c.toNat == 0x0b || c.toNat == 0x0c || (c.toNat >= 0x1c && c.toNat <= 0x1f) ||
  c.toNat == 0x85 || c.toNat == 0xa0

/-- A model line's tokens, keeping quoted strings whole: `"(?:\\.|[^"\\])*"|\S+`. -/
private def tokenize (l : String) : Array String := Id.run do
  let c := l.toList.toArray
  let mut out : Array String := #[]
  let mut i : Nat := 0
  while i < c.size do
    if isPySpace c[i]! then
      i := i + 1
      continue
    let mut j := i + 1
    let mut closed := false
    if c[i]! == '"' then
      while j < c.size do
        if c[j]! == '\\' then
          if j + 1 < c.size && c[j + 1]! != '\n' then
            j := j + 2
          else
            break
        else if c[j]! == '"' then
          closed := true
          j := j + 1
          break
        else
          j := j + 1
    if !closed then
      j := i + 1
      while j < c.size && !isPySpace c[j]! do
        j := j + 1
    let mut tok := ""
    for k in [i:j] do
      tok := tok.push c[k]!
    out := out.push tok
    i := j
  return out

private def splitWhitespace (l : String) : Array String := Id.run do
  let c := l.toList.toArray
  let mut out : Array String := #[]
  let mut i : Nat := 0
  while i < c.size do
    while i < c.size && isPySpace c[i]! do
      i := i + 1
    if i >= c.size then break
    let mut tok := ""
    while i < c.size && !isPySpace c[i]! do
      tok := tok.push c[i]!
      i := i + 1
    out := out.push tok
  return out

private def unquote (t : String) : String := Id.run do
  let c := t.toList.toArray
  if c.size < 2 then return ""
  let mut o := ""
  let mut i : Nat := 1
  let lim := c.size - 1
  while i < lim do
    if c[i]! == '\\' && i + 1 < lim then
      if c[i + 1]! == 'x' && i + 3 < lim && isHexDigit c[i + 2]! && isHexDigit c[i + 3]! then
        let b := hexVal c[i + 2]! * 16 + hexVal c[i + 3]!
        o := o.push (Char.ofNat b)
        i := i + 4
      else
        o := o.push c[i + 1]!
        i := i + 2
    else
      o := o.push c[i]!
      i := i + 1
  return latin1ToText o

private def strLit (s : String) : String := Id.run do
  let mut out := "\""
  for c in s.toList do
    if c == '\\' then out := out ++ "\\\\"
    else if c == '"' then out := out ++ "\\\""
    else if c == '\n' then out := out ++ "\\n"
    else if c == '\r' then out := out ++ "\\r"
    else if c == '\t' then out := out ++ "\\t"
    else if c.toNat < 32 || c.toNat == 127 then
      let n := c.toNat
      out := out ++ "\\x"
      out := out.push (hexDigitLower (n / 16))
      out := out.push (hexDigitLower (n % 16))
    else
      out := out.push c
  return out ++ "\""

private def parseDb (text : String) : Except String Db := do
  let lines := (text.splitOn "\n").toArray
  if lines.size == 0 || lines[0]! != "fiat-ruledb 2" then
    return ← bad "not a fiat-ruledb 2 file"
  let mut rules : Array Rule := #[]
  let mut classes : Array (String × Array (String × Int64)) := #[]
  let mut forms : Array Form := #[]
  let mut arms : Std.HashMap String (Array Arm) := {}
  let mut curArmRule : Option String := none
  let mut i : Nat := 1
  while i < lines.size && lines[i]! != "forms" do
    let l := lines[i]!
    let s := trimStr l
    if l.startsWith "class " then
      classes := classes.push (dropStr l 6, #[])
    else if l.startsWith "  reg " && !classes.isEmpty then
      let w := (s.splitOn " ").toArray
      if w.size != 3 then
        return ← bad s!"bad line {l}"
      let v ← parseNum w[1]!
      let idx := classes.size - 1
      let (cn, rs) := classes[idx]!
      classes := classes.set! idx (cn, rs.push (w[2]!, v))
    else if s.startsWith "rule " && i + 1 < lines.size && (trimStr lines[i + 1]!).startsWith "pat " then
      let w := (s.splitOn " ").toArray
      if w.size < 2 then return ← bad s!"bad line {l}"
      let pat := ((dropStr (trimStr lines[i + 1]!) 4).splitOn " ").toArray
      if pat.isEmpty then return ← bad s!"bad line {l}"
      let rid := w[1]!
      let place := if w.size > 2 then w[2]! else ""
      rules := rules.push { id := rid, head := pat[0]!, pat := pat, place := place }
      if l.startsWith " " then
        curArmRule := none
      else
        if !arms.contains rid then
          arms := arms.insert rid #[]
        curArmRule := some rid
    else if curArmRule.isSome && l.startsWith "  arm" && (l.length == 5 || (dropStr l 5).startsWith " ") then
      let rid := curArmRule.get!
      let arr := arms.getD rid #[]
      arms := arms.insert rid (arr.push { guard := tokenize (dropStr l 5), stmts := #[] })
    else if curArmRule.isSome && l.length > 4 && l.startsWith "    " && !(dropStr l 4).startsWith " " then
      let rid := curArmRule.get!
      let arr := arms.getD rid #[]
      if !arr.isEmpty then
        let lastIdx := arr.size - 1
        let a := arr[lastIdx]!
        let st := if l.startsWith "    stmt " then tokenize (dropStr l 9) else #["if"]
        arms := arms.insert rid (arr.set! lastIdx { a with stmts := a.stmts.push st })
    else if !l.startsWith " " then
      curArmRule := none
    i := i + 1
  if i >= lines.size then return ← bad "truncated"
  i := i + 1
  let mut safe := false
  while i < lines.size && lines[i]! != "end" do
    let l := lines[i]!
    let w := splitWhitespace l
    i := i + 1
    if w.isEmpty then continue
    let k := w[0]!
    if k == "form" then
      if w.size < 3 then return ← bad s!"bad line {l}"
      forms := forms.push {
        id := w[1]!, k := w[2]!, arm := 0, bytes := ByteArray.empty,
        pc := false, ops := #[], linear := false
      }
      continue
    if forms.isEmpty then
      if k == "bytes" || k == "pc" || k == "op" || k == "regs" || k == "col" || k == "neg" || k == "linear" then
        return ← bad s!"{k} outside a form"
      continue
    let fi := forms.size - 1
    let f := forms[fi]!
    if k == "bytes" then
      if w.size < 2 then return ← bad s!"bad line {l}"
      let bs ← parseHx w[1]!
      forms := forms.set! fi { f with bytes := bs }
    else if k == "pc" then
      forms := forms.set! fi { f with pc := true }
    else if k == "path" then
      if w.size < 3 then return ← bad s!"bad line {l}"
      let armNat ← match w[2]!.toNat? with
        | some n => pure n
        | none => bad s!"bad line {l}"
      let mut isSafe := true
      let mut j := 4
      while j < w.size do
        match arms.get? w[j]! with
        | some a =>
          if a.size != 1 || !a[0]!.guard.isEmpty ||
             a[0]!.stmts.any (fun st => st.size > 0 && (st[0]! == "assert" || st[0]! == "if")) then
            isSafe := false
        | none =>
          isSafe := false
        j := j + 3
      safe := isSafe
      forms := forms.set! fi { f with arm := armNat }
    else if k == "op" then
      if w.size < 5 then return ← bad s!"bad line {l}"
      let clsStr := w[2]!
      let rel ← if clsStr == "num" && w[3]! == "rel" then
        if w.size < 7 then return ← bad s!"bad line {l}"
        pure (some (← parseDecI64 w[4]!))
      else
        pure none
      let baseIdx := if rel.isSome then 6 else 4
      let op : Op := {
        name := w[1]!,
        cls := if clsStr == "num" then none else some clsStr,
        base := w[baseIdx]!,
        cols := #[],
        regs := #[],
        neg := none,
        rel := rel
      }
      forms := forms.set! fi { f with ops := f.ops.push op }
    else if k == "regs" then
      if f.ops.isEmpty then return ← bad "regs outside an op"
      let oi := f.ops.size - 1
      let op := f.ops[oi]!
      forms := forms.set! fi { f with ops := f.ops.set! oi { op with regs := w.extract 1 w.size } }
    else if k == "col" then
      if f.ops.isEmpty then return ← bad "col outside an op"
      if w.size < 3 then return ← bad s!"bad line {l}"
      let b ← match w[1]!.toNat? with
        | some n => if n < 64 then pure n else bad s!"bad line {l}"
        | none => bad s!"bad line {l}"
      let c ← parseHx w[2]!
      let oi := f.ops.size - 1
      let op := f.ops[oi]!
      -- replace if duplicate bit key, else append
      let mut cols := op.cols.filter (fun p => p.1 != b)
      cols := cols.push (b, c)
      forms := forms.set! fi { f with ops := f.ops.set! oi { op with cols := cols } }
    else if k == "neg" then
      if f.ops.isEmpty then return ← bad "neg outside an op"
      if w.size < 4 then return ← bad s!"bad line {l}"
      let n ← parseNum w[1]!
      let s ← parseHx w[3]!
      let oi := f.ops.size - 1
      let op := f.ops[oi]!
      forms := forms.set! fi { f with ops := f.ops.set! oi { op with neg := some (n, s) } }
    else if k == "linear" then
      if w.size < 2 then return ← bad s!"bad line {l}"
      forms := forms.set! fi { f with linear := safe && w[1]! == "1" }
  if i >= lines.size then return ← bad "truncated"
  return { rules := rules, classes := classes, forms := forms, arms := arms }

-- Identifier sanitization and Lean 4 keyword handling

private def leanKeywords : Std.HashSet String :=
  Std.HashSet.ofList [
    "_", "abbrev", "at", "attribute", "axiom", "begin", "by", "calc", "catch", "class",
    "coinductive", "command", "compile_inductive", "declare_syntax_cat", "decreasing_by",
    "def", "deriving", "do", "elab", "elab_rules", "else", "end", "example", "exists",
    "export", "extends", "false", "finally", "for", "forall", "from", "fun", "have",
    "hiding", "if", "import", "in", "inductive", "infix", "infixl", "infixr", "init",
    "initialize", "instance", "lemma", "let", "local", "macro", "macro_rules", "match",
    "matching", "meta", "module", "mut", "mutual", "namespace", "nomatch", "noncomputable",
    "notation", "opaque", "open", "partial", "postfix", "precedence", "prefix", "private",
    "protected", "public", "rec", "register_simp_attr", "renaming", "return", "run_cmd",
    "scoped", "section", "set_option", "show", "sorry", "structure", "suffices", "syntax",
    "termination_by", "then", "theorem", "true", "try", "unif_hint", "universe", "universes",
    "unless", "unsafe", "using", "variable", "where", "while", "with", "without_modifying"
  ]

private def takenTypes : Std.HashSet String :=
  Std.HashSet.ofList [
    "Option", "Some", "None", "Array", "String", "ByteArray", "Int", "Int64", "UInt64",
    "UInt8", "Nat", "Bool", "Unit", "List", "Except", "Result", "Char", "Float", "IO",
    "Type", "Prop", "Sort", "Id", "Fin", "Subtype", "Prod", "Sum"
  ]

private def classMethods : Std.HashSet String :=
  Std.HashSet.ofList [
    "fromName", "fromValue", "fromArg", "name", "value", "rec", "casesOn", "noConfusion",
    "noConfusionType", "ctorIdx", "toCtorIdx", "beq", "repr", "hash"
  ]

private def isAsciiAlnum (c : Char) : Bool :=
  (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')

private def isAsciiDigit (c : Char) : Bool :=
  c >= '0' && c <= '9'

private def toUpperAscii (c : Char) : Char :=
  if c >= 'a' && c <= 'z' then Char.ofNat (c.toNat - 32) else c

private def clean (s : String) : String := Id.run do
  let mut out := ""
  for c in s.toList do
    if isAsciiAlnum c || c == '_' then out := out.push c
    else out := out.push '_'
  if out.isEmpty || isAsciiDigit (out.toList.head!) then
    out := "_" ++ out
  return out

private def keyword (s : String) : String :=
  if leanKeywords.contains s then s ++ "_" else s

private def ident (s : String) : String :=
  keyword (clean s)

private def camel (s : String) : String := Id.run do
  let c := clean s
  let mut out := ""
  let mut up := true
  for ch in c.toList do
    if ch == '_' then
      up := true
    else
      out := out.push (if up then toUpperAscii ch else ch)
      up := false
  if out.isEmpty || isAsciiDigit (out.toList.head!) then
    out := "C" ++ out
  return keyword out

private def fresh (name : String) (used : Std.HashSet String) : String × Std.HashSet String := Id.run do
  let mut n := name
  let mut k : Nat := 1
  while used.contains n do
    k := k + 1
    n := s!"{name}_{k}"
  return (n, used.insert n)

private structure ClassInfo where
  name : String
  ty : String
  /-- `(regName, some variantName | none if alias, value)` in database order. -/
  regs : Array (String × Option String × Int64)
  deriving Inhabited

private def buildClasses (db : Db) : Array ClassInfo := Id.run do
  let mut tys := takenTypes
  let mut out : Array ClassInfo := #[]
  for (cname, regs) in db.classes do
    let (ty, tys') := fresh (camel cname) tys
    tys := tys'
    let mut used := classMethods
    let mut vals : Std.HashSet Int64 := {}
    let mut rinfo : Array (String × Option String × Int64) := #[]
    for (rname, v) in regs do
      if !vals.contains v then
        vals := vals.insert v
        let (vname, used') := fresh (ident rname) used
        used := used'
        rinfo := rinfo.push (rname, some vname, v)
      else
        rinfo := rinfo.push (rname, none, v)
    out := out.push { name := cname, ty := ty, regs := rinfo }
  return out

private def buildNames (db : Db) (cls : Array ClassInfo) : Array (String × String) := Id.run do
  let mut usable : Std.HashSet String := {}
  let mut lastForm : Std.HashMap String Form := {}
  for f in db.forms do
    lastForm := lastForm.insert f.id f
    if f.linear && !f.pc then
      usable := usable.insert f.id
  let mut used : Std.HashSet String := Std.HashSet.ofList ["classes", "byId", "takesAt", "why"]
  for c in cls do
    used := used.insert c.ty
  let mut seen : Std.HashMap String Nat := {}
  let mut done : Std.HashSet String := {}
  let mut out : Array (String × String) := #[]
  for r in db.rules do
    if !usable.contains r.id || done.contains r.id then continue
    done := done.insert r.id
    let f := lastForm.get! r.id
    let mut n := clean r.head
    for o in f.ops do
      n := n ++ "_" ++ (match o.cls with | some c => clean c | none => "n")
    let n1 := keyword n
    let cnt := (seen.getD n1 0) + 1
    seen := seen.insert n1 cnt
    let want := if cnt == 1 then n1 else s!"{n1}_{cnt}"
    let (fnName, used') := fresh want used
    used := used'
    out := out.push (r.id, fnName)
  return out

-- Carried condition compiler (SPEC 4)

private def opLevel (t : String) : Option Nat :=
  match t with
  | "==" | "!=" | "<" | "<=" | ">" | ">=" => some 1
  | "|" => some 2
  | "^" => some 3
  | "&" => some 4
  | "<<" | ">>" => some 5
  | "+" | "-" => some 6
  | "*" | "/" | "%" => some 7
  | _ => none

private def isDecIntToken (t : String) : Bool :=
  let s := if t.startsWith "-" then dropStr t 1 else t
  !s.isEmpty && s.toList.all isAsciiDigit

private structure ExprState where
  t : Array String
  p : Nat
  var : Std.HashMap String (String × Nat)
  used : Array Nat
  helpers : Std.HashSet String

private def takeTok (want : Option String) (st : ExprState) : Option (String × ExprState) :=
  if h : st.p < st.t.size then
    let tok := st.t[st.p]
    match want with
    | some w => if tok == w then some (tok, { st with p := st.p + 1 }) else none
    | none => some (tok, { st with p := st.p + 1 })
  else
    none

private def i64Lit (v : Int64) : String :=
  s!"({v.toInt} : Int64)"

mutual
  private partial def parseAtom (st : ExprState) : Option (String × ExprState) := do
    let (tok, st) ← takeTok none st
    if isDecIntToken tok then
      let n ← tok.toInt?
      if n >= -9223372036854775808 && n <= 9223372036854775807 then
        return (i64Lit (Int64.ofInt n), st)
      else
        none
    else if let some (vname, idx) := st.var.get? tok then
      return (vname, { st with used := st.used.push idx })
    else if tok == "(" then
      let (e, st) ← parseExpr 1 st
      let (_, st) ← takeTok (some ")") st
      return (e, st)
    else if tok == "-" then
      let (e, st) ← parseAtom st
      return (s!"(-{e})", st)
    else if tok == "~" then
      let (e, st) ← parseAtom st
      return (s!"(~~~{e})", st)
    else if tok == "!" then
      let (e, st) ← parseAtom st
      return (s!"(if {e} == 0 then (1 : Int64) else (0 : Int64))", st)
    else if tok == "fits" then
      let (_, st) ← takeTok (some "(") st
      let (n, st) ← parseExpr 1 st
      let (_, st) ← takeTok (some ",") st
      let (v, st) ← parseExpr 1 st
      let (_, st) ← takeTok (some ")") st
      let st := { st with helpers := st.helpers.insert "_fiat_fits" }
      return (s!"(if _fiat_fits {n} {v} then (1 : Int64) else (0 : Int64))", st)
    else
      none

  private partial def parseExpr (lv : Nat) (st : ExprState) : Option (String × ExprState) := do
    let (a0, st0) ← parseAtom st
    let mut a := a0
    let mut cur := st0
    while cur.p < cur.t.size do
      let tok := cur.t[cur.p]!
      match opLevel tok with
      | some l =>
        if l < lv then break
        let (_, cur1) ← takeTok none cur
        let (b, cur2) ← parseExpr (l + 1) cur1
        cur := cur2
        match tok with
        | "+" => a := s!"({a} + {b})"
        | "-" => a := s!"({a} - {b})"
        | "*" => a := s!"({a} * {b})"
        | "/" =>
          cur := { cur with helpers := cur.helpers.insert "_fiat_div" }
          a := s!"(← _fiat_div {a} {b})"
        | "%" =>
          cur := { cur with helpers := cur.helpers.insert "_fiat_mod" }
          a := s!"(← _fiat_mod {a} {b})"
        | "<<" =>
          cur := { cur with helpers := cur.helpers.insert "_fiat_shl" }
          a := s!"(← _fiat_shl {a} {b})"
        | ">>" =>
          cur := { cur with helpers := cur.helpers.insert "_fiat_sar" }
          a := s!"(← _fiat_sar {a} {b})"
        | "&" => a := s!"({a} &&& {b})"
        | "|" => a := s!"({a} ||| {b})"
        | "^" => a := s!"({a} ^^^ {b})"
        | "==" | "!=" | "<" | "<=" | ">" | ">=" =>
          a := s!"(if {a} {tok} {b} then (1 : Int64) else (0 : Int64))"
        | _ => return ← none
      | none => break
    return (a, cur)
end

private def compileExpr (toks : Array String) (var : Std.HashMap String (String × Nat))
    : Option (String × Array Nat × Std.HashSet String) := do
  let st0 : ExprState := { t := toks, p := 0, var := var, used := #[], helpers := {} }
  let (e, st1) ← parseExpr 1 st0
  if st1.p != toks.size then none
  else some (e, st1.used, st1.helpers)

private structure Carry where
  /-- Lean `Bool` condition that holds when the form must refuse. -/
  fails : String
  why : String
  used : Array Nat

private def joinSpace (xs : Array String) : String :=
  String.intercalate " " xs.toList

private def buildCarried (db : Db) (f : Form) (var : Std.HashMap String (String × Nat))
    (helpers : Std.HashSet String) : Array Carry × Std.HashSet String := Id.run do
  let arms := db.arms.getD f.id #[]
  let mut out : Array Carry := #[]
  let mut hs := helpers
  let lim := Nat.min f.arm arms.size
  for idx in [:lim] do
    let g := arms[idx]!.guard
    if g.isEmpty then continue
    if let some (e, used, h) := compileExpr g var then
      for k in h do hs := hs.insert k
      let msg := latin1ToText s!"condition fails: ! ( {joinSpace g} )"
      out := out.push { fails := s!"({e}) != 0", why := msg, used := used }
  if f.arm < arms.size then
    let arm := arms[f.arm]!
    if !arm.guard.isEmpty then
      if let some (e, used, h) := compileExpr arm.guard var then
        for k in h do hs := hs.insert k
        let msg := latin1ToText s!"condition fails: {joinSpace arm.guard}"
        out := out.push { fails := s!"({e}) == 0", why := msg, used := used }
    for st in arm.stmts do
      if st.isEmpty then continue
      if st[0]! == "if" || st[0]! == "let" then break
      if st[0]! != "assert" then continue
      let mut x := st.extract 1 st.size
      let mut whyOpt : Option String := none
      if x.size > 2 && x[x.size - 2]! == "," && x[x.size - 1]!.startsWith "\"" then
        whyOpt := some (unquote x[x.size - 1]!)
        x := x.extract 0 (x.size - 2)
      if let some (e, used, h) := compileExpr x var then
        for k in h do hs := hs.insert k
        let msg := whyOpt.getD (latin1ToText s!"condition fails: {joinSpace x}")
        out := out.push { fails := s!"({e}) == 0", why := msg, used := used }
  return (out, hs)

-- Bit-field runs and word spreading

private def bytesToWords (b : ByteArray) (nw : Nat) : Array UInt64 := Id.run do
  let mut w := Array.replicate nw (0 : UInt64)
  for i in [:b.size] do
    let wi := i / 8
    if wi < nw then
      let sh := UInt64.ofNat (8 * (i % 8))
      w := w.set! wi (w[wi]! ||| ((b.get! i).toUInt64 <<< sh))
  return w

private def computeRuns (cols : Array (Nat × ByteArray)) : Array (Nat × Nat × Nat) × Array (Nat × ByteArray) := Id.run do
  let sorted := cols.qsort (fun a b => a.1 < b.1)
  let mut out : Array (Nat × Nat × Nat) := #[]
  let mut rest : Array (Nat × ByteArray) := #[]
  for (i, c) in sorted do
    let mut setBits : Array Nat := #[]
    for bi in [:c.size * 8] do
      let byte := c.get! (bi / 8)
      if ((byte >>> UInt8.ofNat (bi % 8)) &&& 1) == 1 then
        setBits := setBits.push bi
    if setBits.size == 1 then
      let p := setBits[0]!
      if !out.isEmpty then
        let last := out[out.size - 1]!
        if last.1 + last.2.1 == i && last.2.2 + last.2.1 == p then
          out := out.set! (out.size - 1) (last.1, last.2.1 + 1, last.2.2)
          continue
      out := out.push (i, 1, p)
    else
      rest := rest.push (i, c)
  return (out, rest)

private def emitSpread (cols : Array (Nat × ByteArray)) (nw : Nat)
    : Array String × Array Bool := Id.run do
  let (fields, rest) := computeRuns cols
  let mut lines : Array String := #[]
  let mut mutated := Array.replicate nw false
  for (i, len, p) in fields do
    let x := if i == 0 then "_fiat_d" else s!"(_fiat_d >>> {i})"
    let masked :=
      if len == 64 then x
      else
        let maskVal : UInt64 := ((1 : UInt64) <<< UInt64.ofNat len) - 1
        s!"({x} &&& {u64ToHex maskVal})"
    let w := p / 64
    let off := p % 64
    if w < nw then
      mutated := mutated.set! w true
      let rhs := if off == 0 then masked else s!"({masked} <<< {off})"
      lines := lines.push s!"_fiat_w{w} := _fiat_w{w} ^^^ {rhs}"
    if off + len > 64 && w + 1 < nw then
      mutated := mutated.set! (w + 1) true
      lines := lines.push s!"_fiat_w{w + 1} := _fiat_w{w + 1} ^^^ ({masked} >>> {64 - off})"
  for (i, c) in rest do
    let cw := bytesToWords c nw
    let mut xs : Array String := #[]
    for j in [:nw] do
      if cw[j]! != 0 then
        mutated := mutated.set! j true
        xs := xs.push s!"_fiat_w{j} := _fiat_w{j} ^^^ {u64ToHex cw[j]!}"
    if !xs.isEmpty then
      let bit := if i == 0 then "(_fiat_d &&& 1)" else s!"((_fiat_d >>> {i}) &&& 1)"
      lines := lines.push s!"if {bit} != 0 then"
      for s in xs do
        lines := lines.push s!"  {s}"
  return (lines, mutated)

private def regRangesCond (varExpr : String) (vals : Array Int64) : String := Id.run do
  if vals.isEmpty then return "false"
  let sorted := vals.qsort (fun a b => a < b)
  let mut dedup : Array Int64 := #[]
  for v in sorted do
    if dedup.isEmpty || dedup[dedup.size - 1]! != v then
      dedup := dedup.push v
  let mut parts : Array String := #[]
  let mut i : Nat := 0
  while i < dedup.size do
    let mut j := i
    while j + 1 < dedup.size && dedup[j]! != Int64.maxValue && dedup[j + 1]! == dedup[j]! + 1 do
      j := j + 1
    if j == i then
      parts := parts.push s!"({varExpr} == {i64Lit dedup[i]!})"
    else
      parts := parts.push s!"({varExpr} >= {i64Lit dedup[i]!} && {varExpr} <= {i64Lit dedup[j]!})"
    i := j + 1
  if parts.size == 1 then return parts[0]!
  return "(" ++ String.intercalate " || " parts.toList ++ ")"

private def padUnused (name : String) (used : Bool) : String :=
  if used || name.startsWith "_" then name else "_" ++ name

private structure FormPlan where
  form : Form
  nw : Nat
  pre : Array String
  conds : Array String
  body : Array String
  mutated : Array Bool
  carry : Array Carry
  deriving Inhabited

/-- Generate the standalone Lean 4 encoder module from `fiat-ruledb 2` text. -/
private def emitModule (text : String) : Except String String := do
  let db ← parseDb text
  let cls := buildClasses db
  let fns := buildNames db cls
  let mut byIdForms : Std.HashMap String (Array Form) := {}
  for f in db.forms do
    if f.linear && !f.pc then
      let arr := byIdForms.getD f.id #[]
      byIdForms := byIdForms.insert f.id (arr.push f)
  let mut cix : Std.HashMap String Nat := {}
  for idx in [:cls.size] do
    cix := cix.insert cls[idx]!.name idx
  let mut ruleMap : Std.HashMap String Rule := {}
  for idx in [:db.rules.size] do
    let r := db.rules[db.rules.size - 1 - idx]!
    ruleMap := ruleMap.insert r.id r

  let mut out : Array String := #[
    "/-!",
    "Encoders generated by `fiat-lean --emit-encoder` from a rule database (`docs/ENCODERS.md`).",
    "Do not edit: generate again.",
    "Standalone Lean 4 module (standard library only): one inductive enum per register class,",
    "one encoding function per rule (`some bytes`, or `none` when no learned form covers the",
    "operands), `byId`, `takesAt`, and `why`.",
    "-/",
    "",
    "/-- Every register class: `(class, #[(register, value)])`, in database order. -/",
    "def classes : Array (String × Array (String × Int64)) := #["
  ]
  for c in cls do
    let rs := c.regs.map (fun (rn, _, v) => s!"({strLit rn}, {i64Lit v})")
    out := out.push s!"  ({strLit c.name}, #[{String.intercalate ", " rs.toList}]),"
  out := out.push "]"

  -- Helper for decimal Int64 parsing (used by class fromArg and _fiat_num)
  out := out.push ""
  out := out.push "private def _fiat_parseI64 (s : String) : Option Int64 := do"
  out := out.push "  let n ← s.toInt?"
  out := out.push "  if n >= -9223372036854775808 && n <= 9223372036854775807 then"
  out := out.push "    some (Int64.ofInt n)"
  out := out.push "  else none"

  -- Register class enums
  for c in cls do
    let vars : Array (String × String × Int64) :=
      c.regs.filterMap (fun (rn, vn, v) => vn.map (fun s => (rn, s, v)))
    let ty := c.ty
    out := out.push ""
    out := out.push s!"/-- Register class `{c.name}`. -/"
    out := out.push s!"inductive {ty} where"
    for (rn, vn, _) in vars do
      out := out.push s!"  /-- `{rn}` -/"
      out := out.push s!"  | {vn}"
    out := out.push "  deriving DecidableEq, Repr"
    out := out.push ""
    out := out.push s!"namespace {ty}"
    -- fromName
    out := out.push "/-- The register of this name. -/"
    if c.regs.isEmpty then
      out := out.push s!"def fromName (_s : String) : Option {ty} := none"
    else
      out := out.push s!"def fromName : String → Option {ty}"
      for (rn, vnOpt, v) in c.regs do
        let vn := match vnOpt with
          | some s => s
          | none => (vars.find? (fun (p : String × String × Int64) => p.2.2 == v)).get!.2.1
        out := out.push s!"  | {strLit rn} => some .{vn}"
      out := out.push "  | _ => none"
    -- fromValue
    out := out.push "/-- The register of this value. -/"
    if vars.isEmpty then
      out := out.push s!"def fromValue (_v : Int64) : Option {ty} := none"
    else
      out := out.push s!"def fromValue (v : Int64) : Option {ty} :="
      for (_, vn, v) in vars do
        out := out.push s!"  if v == {i64Lit v} then some .{vn}"
        out := out.push "  else"
      out := out.push "  none"
    -- fromArg
    out := out.push "/-- An operand as a tool writes it: a decimal value (leading digit or `-`), else a name. -/"
    out := out.push s!"def fromArg (s : String) : Option {ty} :="
    out := out.push "  match s.toList with"
    out := out.push "  | c :: _ =>"
    out := out.push "    if (c >= '0' && c <= '9') || c == '-' then"
    out := out.push "      _fiat_parseI64 s >>= fromValue"
    out := out.push "    else fromName s"
    out := out.push "  | [] => none"
    -- name
    out := out.push "/-- Its name (the first, for a value with aliases). -/"
    if vars.isEmpty then
      out := out.push s!"def name (r : {ty}) : String := nomatch r"
    else
      out := out.push s!"def name : {ty} → String"
      for (rn, vn, _) in vars do
        out := out.push s!"  | .{vn} => {strLit rn}"
    -- value
    out := out.push "/-- Its value. -/"
    if vars.isEmpty then
      out := out.push s!"def value (r : {ty}) : Int64 := nomatch r"
    else
      out := out.push s!"def value : {ty} → Int64"
      for (_, vn, v) in vars do
        out := out.push s!"  | .{vn} => {i64Lit v}"
    out := out.push s!"end {ty}"

  -- Shared runtime helpers
  out := out.push ""
  out := out.push "private def _fiat_none : String := \"no form takes the operands\""
  if !fns.isEmpty then
    out := out.push ""
    out := out.push "private def _fiat_bytes (w : Array UInt64) (n : Nat) : ByteArray := Id.run do"
    out := out.push "  let mut out := ByteArray.emptyWithCapacity n"
    out := out.push "  for i in [:n] do"
    out := out.push "    let word := w.getD (i / 8) 0"
    out := out.push "    let shift : UInt64 := UInt64.ofNat ((i % 8) * 8)"
    out := out.push "    out := out.push ((word >>> shift).toUInt8)"
    out := out.push "  return out"

  -- Emit carried-condition helpers if needed (we collect them while generating rule functions,
  -- then splice them before rule functions so Lean sees them in declaration order).
  let mut helpers : Std.HashSet String := {}
  let mut anyNum := false
  let mut ruleLines : Array String := #[]
  let mut takesAtIds : Array String := #[]

  for (rid, fname) in fns do
    let r := ruleMap.get! rid
    let forms := byIdForms.get! rid
    let hasAt := forms.any (fun f => f.ops.any (fun o => o.rel.isSome))
    if hasAt then
      takesAtIds := takesAtIds.push rid
    let mut pused : Std.HashSet String := if hasAt then Std.HashSet.ofList ["at_"] else {}
    let mut args : Array String := #[]
    for op in forms[0]!.ops do
      let x0 := ident op.name
      let x1 := if hasAt && (x0 == "at" || x0 == "at_") then "at__" else x0
      let (aname, pused') := fresh x1 pused
      pused := pused'
      args := args.push aname
    let mut used := Array.replicate args.size false
    let mut atUsed := false
    let mut plans : Array FormPlan := #[]

    for f in forms do
      let n := f.bytes.size
      let mut nw := Nat.max 1 ((n + 7) / 8)
      for op in f.ops do
        for (_, c) in op.cols do
          nw := Nat.max nw ((c.size + 7) / 8)
        if let some (_, s) := op.neg then
          nw := Nat.max nw ((s.size + 7) / 8)
      let mut pre : Array String := #[]
      let mut conds : Array String := #[]
      let mut body : Array String := #[]
      let mut mutated := Array.replicate nw false
      let mut var : Std.HashMap String (String × Nat) := {}
      if hasAt then
        var := var.insert "$" ("at_", args.size)
      for j in [:args.size] do
        let a := args[j]!
        let op := f.ops[j]!
        var := var.insert op.name (a, j)
        let condsBefore := conds.size
        if op.cls.isNone then anyNum := true
        let dexpr ← match op.cls with
          | some c =>
            let ci := cls[cix.get! c]!
            let findVal (rn : String) : Option Int64 :=
              (ci.regs.find? (fun (rn', _, _) => rn' == rn)).map (fun (_, _, v) => v)
            let base ← match findVal op.base with
              | some v => pure v
              | none => bad s!"no register {op.base} in {c}"
            let allowed := op.regs.filterMap findVal
            conds := conds.push (regRangesCond s!"{a}.value" allowed)
            if base == 0 then pure s!"{a}.value.toUInt64"
            else pure s!"({a}.value ^^^ {i64Lit base}).toUInt64"
          | none =>
            let v := match op.rel with
              | some 0 => s!"({a} - at_)"
              | some k => s!"({a} - at_ - {i64Lit k})"
              | none => a
            let base ← parseNum op.base
            let mut mask : UInt64 := 0
            let mut maxBit : Option Nat := none
            for (b, _) in op.cols do
              mask := mask ||| ((1 : UInt64) <<< UInt64.ofNat b)
              maxBit := some (match maxBit with | some m => Nat.max m b | none => b)
            let invMask : UInt64 := ~~~mask
            let gaps : UInt64 := match maxBit with
              | some t =>
                let below : UInt64 := ((1 : UInt64) <<< UInt64.ofNat t) - 1
                below &&& invMask
              | none => 0
            let x := if base == 0 then v else s!"({v} ^^^ {i64Lit base})"
            let d := s!"{x}.toUInt64"
            let within :=
              if mask == 0 then s!"({v} == {i64Lit base})"
              else s!"(({x}.toUInt64 &&& {u64ToHex invMask}) == 0)"
            if op.rel.isSome && (invMask != 0 || !op.cols.isEmpty) then
              atUsed := true
            if invMask != 0 then
              match op.neg with
              | some (negVal, sign) =>
                pre := pre.push s!"  let _fiat_in_{a} : Bool := {within}"
                let gPart :=
                  if gaps == 0 then ""
                  else s!" && (({x}.toUInt64 &&& {u64ToHex gaps}) == 0)"
                conds := conds.push s!"(_fiat_in_{a} || ({v} >= {i64Lit negVal} && {v} < 0{gPart}))"
                let sw := bytesToWords sign nw
                let mut xs : Array String := #[]
                for wi in [:nw] do
                  if sw[wi]! != 0 then
                    mutated := mutated.set! wi true
                    xs := xs.push s!"_fiat_w{wi} := _fiat_w{wi} ^^^ {u64ToHex sw[wi]!}"
                if !xs.isEmpty then
                  body := body.push s!"if !_fiat_in_{a} then"
                  for s in xs do
                    body := body.push s!"  {s}"
              | none =>
                conds := conds.push within
            pure d
        let (slines, smut) := emitSpread op.cols nw
        if !slines.isEmpty then
          body := body.push s!"let _fiat_d : UInt64 := {dexpr}"
          for s in slines do body := body.push s
          for wi in [:nw] do
            if smut[wi]! then mutated := mutated.set! wi true
          used := used.set! j true
        if conds.size > condsBefore then
          used := used.set! j true
      let (carry, helpers') := buildCarried db f var helpers
      helpers := helpers'
      let isLast := conds.isEmpty && carry.isEmpty
      plans := plans.push {
        form := f, nw := nw, pre := pre, conds := conds,
        body := body, mutated := mutated, carry := carry
      }
      if isLast then break

    let tail := !plans.isEmpty && plans[plans.size - 1]!.conds.isEmpty && plans[plans.size - 1]!.carry.isEmpty
    let track := !tail && plans.any (fun p => !p.carry.isEmpty)

    let mut checksLines : Array String := #[]
    let mut bodyLines : Array String := #[]
    if track then
      bodyLines := bodyLines.push "  let mut _fiat_no : Option String := none"

    for p in plans do
      let f := p.form
      let n := f.bytes.size
      let initW := bytesToWords f.bytes p.nw
      let emitEnc (ind : String) : Array String := Id.run do
        let mut es : Array String := #[]
        for wi in [:p.nw] do
          let mutKw := if p.mutated[wi]! then "mut " else ""
          es := es.push s!"{ind}let {mutKw}_fiat_w{wi} : UInt64 := {u64ToHex initW[wi]!}"
        for bl in p.body do
          es := es.push s!"{ind}{bl}"
        let wargs := (Array.range p.nw).map (fun wi => s!"_fiat_w{wi}")
        es := es.push s!"{ind}return .ok (_fiat_bytes #[{String.intercalate ", " wargs.toList}] {n})"
        return es

      bodyLines := bodyLines.push s!"  -- form {f.k}"
      for pl in p.pre do
        bodyLines := bodyLines.push pl
      if p.conds.isEmpty && p.carry.isEmpty then
        for el in emitEnc "  " do bodyLines := bodyLines.push el
        break
      let ind := if p.conds.isEmpty then "  " else "    "
      if !p.conds.isEmpty then
        let condExpr := String.intercalate " && " p.conds.toList
        bodyLines := bodyLines.push s!"  if {condExpr} then"
      if p.carry.isEmpty then
        for el in emitEnc ind do bodyLines := bodyLines.push el
      else
        -- Collect unique used parameter indices in ascending order
        let mut cuSet : Std.HashSet Nat := {}
        for c in p.carry do
          for j in c.used do cuSet := cuSet.insert j
        let cu := cuSet.toArray.qsort (fun a b => a < b)
        let kClean := clean f.k
        let cname := s!"_fiat_c_{fname}_{kClean}"
        let pName (j : Nat) : String :=
          if j == args.size then "at_" else args[j]!
        let ps := cu.map (fun j => s!"({pName j} : Int64)")
        let cs := cu.map (fun j =>
          if j < args.size && f.ops[j]!.cls.isSome then s!"{args[j]!}.value"
          else pName j)
        for j in cu do
          if j < args.size then used := used.set! j true
          else atUsed := true
        let psStr := if ps.isEmpty then " (_u : Unit)" else " " ++ String.intercalate " " ps.toList
        let csStr := if cs.isEmpty then " ()" else " " ++ String.intercalate " " cs.toList
        checksLines := checksLines.push ""
        checksLines := checksLines.push s!"private def {cname}{psStr} : Except String Unit := do"
        for c in p.carry do
          checksLines := checksLines.push s!"  if {c.fails} then throw {strLit c.why}"
        checksLines := checksLines.push "  return ()"
        let call := s!"{cname}{csStr}"
        if track then
          bodyLines := bodyLines.push s!"{ind}match {call} with"
          bodyLines := bodyLines.push s!"{ind}| .error w =>"
          bodyLines := bodyLines.push s!"{ind}  if _fiat_no.isNone && !w.isEmpty then _fiat_no := some w"
          bodyLines := bodyLines.push s!"{ind}| .ok () =>"
          for el in emitEnc (ind ++ "  ") do bodyLines := bodyLines.push el
        else
          bodyLines := bodyLines.push s!"{ind}match {call} with"
          bodyLines := bodyLines.push s!"{ind}| .error _ => pure ()"
          bodyLines := bodyLines.push s!"{ind}| .ok () =>"
          for el in emitEnc (ind ++ "  ") do bodyLines := bodyLines.push el

    if !tail then
      bodyLines := bodyLines.push (if track then "  return .error (_fiat_no.getD _fiat_none)" else "  return .error _fiat_none")

    let atParam := padUnused "at_" atUsed
    let mut paramDecls : Array String := #[]
    let mut passArgs : Array String := #[]
    if hasAt then
      paramDecls := paramDecls.push s!"({atParam} : Int64)"
      passArgs := passArgs.push atParam
    for j in [:args.size] do
      let pname := padUnused args[j]! used[j]!
      let ty := match forms[0]!.ops[j]!.cls with
        | some c => cls[cix.get! c]!.ty
        | none => "Int64"
      paramDecls := paramDecls.push s!"({pname} : {ty})"
      passArgs := passArgs.push pname
    let paramStr := if paramDecls.isEmpty then "" else " " ++ String.intercalate " " paramDecls.toList
    let passStr := if passArgs.isEmpty then "" else " " ++ String.intercalate " " passArgs.toList

    -- Emit carried checks BEFORE _fiat_r_<fname> so Lean sees them in declaration order!
    for cl in checksLines do
      ruleLines := ruleLines.push cl
    ruleLines := ruleLines.push ""
    ruleLines := ruleLines.push s!"private def _fiat_r_{fname}{paramStr} : Except String ByteArray := Id.run do"
    for bl in bodyLines do
      ruleLines := ruleLines.push bl
    ruleLines := ruleLines.push ""
    ruleLines := ruleLines.push s!"/-- `{joinSpace r.pat}` (`{rid}`, `{r.place}`). The bytes, or `none`. -/"
    ruleLines := ruleLines.push s!"def {fname}{paramStr} : Option ByteArray :="
    ruleLines := ruleLines.push s!"  (_fiat_r_{fname}{passStr}).toOption"

  -- Splice carried-condition helpers before rule definitions
  let helperDefs : Array (String × Array String) := #[
    ("_fiat_shl", #[
      "private def _fiat_shl (a b : Int64) : Except String Int64 :=",
      "  if b >= 0 && b < 64 then .ok (a <<< b) else .error \"shift out of range\""
    ]),
    ("_fiat_sar", #[
      "private def _fiat_sar (a b : Int64) : Except String Int64 :=",
      "  if b >= 0 && b < 64 then .ok (a >>> b) else .error \"shift out of range\""
    ]),
    ("_fiat_div", #[
      "private def _fiat_div (a b : Int64) : Except String Int64 :=",
      "  if b == 0 then .error \"division by zero\" else .ok (a / b)"
    ]),
    ("_fiat_mod", #[
      "private def _fiat_mod (a b : Int64) : Except String Int64 :=",
      "  if b == 0 then .error \"division by zero\" else .ok (a % b)"
    ]),
    ("_fiat_fits", #[
      "private def _fiat_fits (n v : Int64) : Bool :=",
      "  if n >= 64 then true",
      "  else if n > 0 then",
      "    let lim : Int64 := (1 : Int64) <<< (n - 1)",
      "    v >= (-lim) && v < lim",
      "  else false"
    ])
  ]
  for (hname, hlines) in helperDefs do
    if helpers.contains hname then
      out := out.push ""
      for l in hlines do out := out.push l

  if anyNum then
    out := out.push ""
    out := out.push "private def _fiat_num (s : String) : Except String Int64 :="
    out := out.push "  match _fiat_parseI64 s with"
    out := out.push "  | some v => .ok v"
    out := out.push "  | none => .error _fiat_none"

  for l in ruleLines do
    out := out.push l

  -- Per-rule string-argument entry wrappers
  for idx in [:fns.size] do
    let (rid, fname) := fns[idx]!
    let forms := byIdForms.get! rid
    let f := forms[0]!
    let hasAt := forms.any (fun fm => fm.ops.any (fun o => o.rel.isSome))
    let atArg := if hasAt then "at_" else "_at"
    let nops := f.ops.size
    let aArg := if nops == 0 then "a" else "a"
    out := out.push ""
    out := out.push s!"private def _fiat_e{idx} ({atArg} : Int64) ({aArg} : Array String) : Except String ByteArray := do"
    out := out.push s!"  if a.size != {nops} then throw _fiat_none"
    let mut callArgs : Array String := if hasAt then #["at_"] else #[]
    for j in [:nops] do
      let op := f.ops[j]!
      match op.cls with
      | some c =>
        let ty := cls[cix.get! c]!.ty
        out := out.push s!"  let _fiat_a{j} ← match {ty}.fromArg a[{j}]! with | some v => .ok v | none => .error _fiat_none"
        callArgs := callArgs.push s!"_fiat_a{j}"
      | none =>
        out := out.push s!"  let _fiat_a{j} ← _fiat_num a[{j}]!"
        callArgs := callArgs.push s!"_fiat_a{j}"
    let callStr := if callArgs.isEmpty then "" else " " ++ String.intercalate " " callArgs.toList
    out := out.push s!"  _fiat_r_{fname}{callStr}"

  -- Sorted lookup tables + binary search
  let sortedIds := (Array.range fns.size).map (fun i => (i, fns[i]!.1)) |>.qsort (fun a b => a.2 < b.2)
  out := out.push ""
  out := out.push "private def _fiat_entries : Array (String × (Int64 → Array String → Except String ByteArray)) := #["
  for (i, rid) in sortedIds do
    out := out.push s!"  ({strLit rid}, _fiat_e{i}),"
  out := out.push "]"

  out := out.push ""
  out := out.push "private def _fiat_findEntry (id : String) : Option (Int64 → Array String → Except String ByteArray) := Id.run do"
  out := out.push "  let mut lo : Nat := 0"
  out := out.push "  let mut hi : Nat := _fiat_entries.size"
  out := out.push "  while lo < hi do"
  out := out.push "    let mid := (lo + hi) / 2"
  out := out.push "    let (k, fn) := _fiat_entries[mid]!"
  out := out.push "    if k == id then return some fn"
  out := out.push "    else if k < id then lo := mid + 1"
  out := out.push "    else hi := mid"
  out := out.push "  return none"

  let sortedAt := takesAtIds.qsort (fun a b => a < b)
  out := out.push ""
  out := out.push "private def _fiat_takesAtIds : Array String := #["
  for rid in sortedAt do
    out := out.push s!"  {strLit rid},"
  out := out.push "]"

  out := out.push ""
  out := out.push "/-- Whether the rule's function takes the statement's address `at_` first. -/"
  out := out.push "def takesAt (id : String) : Bool := Id.run do"
  out := out.push "  let mut lo : Nat := 0"
  out := out.push "  let mut hi : Nat := _fiat_takesAtIds.size"
  out := out.push "  while lo < hi do"
  out := out.push "    let mid := (lo + hi) / 2"
  out := out.push "    let k := _fiat_takesAtIds[mid]!"
  out := out.push "    if k == id then return true"
  out := out.push "    else if k < id then lo := mid + 1"
  out := out.push "    else hi := mid"
  out := out.push "  return false"

  out := out.push ""
  out := out.push "/-- Look up a rule by identity and encode operands given as strings. -/"
  out := out.push "def byId (id : String) (at_ : Int64) (args : Array String) : Option ByteArray :="
  out := out.push "  match _fiat_findEntry id with"
  out := out.push "  | some fn => (fn at_ args).toOption"
  out := out.push "  | none => none"

  out := out.push ""
  out := out.push "/-- Why the rule's encoder refuses the operands, or `none` when it gives bytes or the rule is unknown. -/"
  out := out.push "def why (id : String) (at_ : Int64) (args : Array String) : Option String :="
  out := out.push "  match _fiat_findEntry id with"
  out := out.push "  | some fn => match fn at_ args with | .ok _ => none | .error msg => some msg"
  out := out.push "  | none => none"

  return String.intercalate "\n" out.toList ++ "\n"

/-- Generate a standalone Lean 4 encoder module from `fiat-ruledb 2` database bytes. -/
def emitEncoder (dbBytes : ByteArray) : Except String ByteArray := do
  let text := bytesToLatin1 dbBytes
  let code ← emitModule text
  return code.toUTF8

/-- CLI entry point for `--emit-encoder DB OUT`. -/
def runEmitEncoderCli (dbPath outPath : String) : IO UInt32 := do
  let dbBytes ← try
    IO.FS.readBinFile dbPath
  catch _ =>
    IO.eprintln s!"cannot read {dbPath}"
    return 1
  match emitEncoder dbBytes with
  | .error msg =>
    IO.eprintln msg
    return 1
  | .ok outBytes =>
    try
      IO.FS.writeBinFile outPath outBytes
      return 0
    catch _ =>
      IO.eprintln s!"cannot write {outPath}"
      return 1

end Fiat.Encoder
