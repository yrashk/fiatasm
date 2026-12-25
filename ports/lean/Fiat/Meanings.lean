import Std.Data.HashMap
import Std.Data.HashSet
import Fiat.Ieee754

/-!
Meanings (SPEC 15): read a library's state, rules and meanings, find the meaning
of a statement as written, and bind it to a closed IR (`docs/SIMULATE.md` §3).

Layer: port L5. Mirrors `tools/fm/means.c` and `ports/python/fiat/meanings.py`,
function for function, producing identical bound IR (`irRepr`) and error messages.
-/

namespace Fiat.Meanings

def M : UInt64 := 0xFFFFFFFFFFFFFFFF

def intToU64 (x : Int) : UInt64 :=
  UInt64.ofNat (Int.emod x (Int.ofNat (1 <<< 64))).toNat

def sg (v : UInt64) : Int :=
  if (v >>> 63) != 0 then Int.ofNat v.toNat - Int.ofNat (1 <<< 64)
  else Int.ofNat v.toNat

def ones (bits : UInt64) : UInt64 :=
  if bits >= 64 then M else ((1 : UInt64) <<< bits) - 1

def sarU64 (a : UInt64) (n : Nat) : UInt64 :=
  let sh := min n 63
  if (a >>> 63) == 0 || sh == 0 then a >>> UInt64.ofNat sh
  else (a >>> UInt64.ofNat sh) ||| (M <<< UInt64.ofNat (64 - sh))

-- ============================================================================
-- Tokens (SPEC 2, means.c lex)
-- ============================================================================

inductive Tok where
  | n (v : UInt64)
  | w (s : String)
  | s (s : String)
  | o (s : String)
  deriving Repr, BEq, Inhabited

def tokIsOp (t : Tok) (op : String) : Bool :=
  match t with | .o s => s == op | _ => false

def tokIsWord (t : Tok) (wd : String) : Bool :=
  match t with | .w s => s == wd | _ => false

def tokValStr (t : Tok) : String :=
  match t with
  | .n v => toString v
  | .w s => s
  | .s s => s
  | .o s => s

def toksText (toks : Array Tok) : String :=
  String.intercalate " " (toks.toList.map fun t =>
    match t with
    | .n v => toString v
    | .s s => s!"\"{s}\""
    | .w s => s
    | .o s => s)

private def isAlpha (c : Char) : Bool :=
  ('A' <= c && c <= 'Z') || ('a' <= c && c <= 'z') || c == '_'

private def isDigit (c : Char) : Bool :=
  '0' <= c && c <= '9'

private def hexDigit? (c : Char) : Option UInt64 :=
  if '0' <= c && c <= '9' then some (UInt64.ofNat (c.toNat - '0'.toNat))
  else if 'a' <= c && c <= 'f' then some (UInt64.ofNat (c.toNat - 'a'.toNat + 10))
  else if 'A' <= c && c <= 'F' then some (UInt64.ofNat (c.toNat - 'A'.toNat + 10))
  else none

private def isWs (c : Char) : Bool :=
  c == ' ' || c == '\t' || c == '\r' || c == '\n' || c.toNat == 12 || c.toNat == 11

private def isTwoOp (a b : Char) : Option String :=
  match a, b with
  | '=', '>' => some "=>"
  | '<', '<' => some "<<"
  | '>', '>' => some ">>"
  | '=', '=' => some "=="
  | '!', '=' => some "!="
  | '<', '=' => some "<="
  | '>', '=' => some ">="
  | _, _ => none

private def isOneOp (c : Char) : Bool :=
  match c with
  | '-' | '+' | '*' | '/' | '%' | '&' | '|' | '^' | '~' | '!'
  | '<' | '>' | '=' | '(' | ')' | '[' | ']' | ',' | ':' | '$'
  | '@' | '#' | '{' | '}' | '?' => true
  | _ => false

def lex (line : String) (where_ : String) : Except String (Array Tok) := do
  let cs := line.toList.toArray
  let n := cs.size
  let mut out : Array Tok := #[]
  let mut i : Nat := 0
  while i < n do
    let c := cs[i]!
    if c == ';' then
      break
    if isWs c then
      while i < n && isWs cs[i]! do
        i := i + 1
      continue
    if c == '0' && i + 2 < n && (cs[i + 1]! == 'x' || cs[i + 1]! == 'X') &&
       ((hexDigit? cs[i + 2]!).isSome || cs[i + 2]! == '_') then
      let mut j := i + 2
      let mut v : UInt64 := 0
      while j < n do
        let ch := cs[j]!
        if ch == '_' then
          j := j + 1
        else match hexDigit? ch with
          | some d => v := v * 16 + d; j := j + 1
          | none => break
      out := out.push (.n v)
      i := j
    else if c == '0' && i + 2 < n && (cs[i + 1]! == 'b' || cs[i + 1]! == 'B') &&
            (cs[i + 2]! == '0' || cs[i + 2]! == '1' || cs[i + 2]! == '_') then
      let mut j := i + 2
      let mut v : UInt64 := 0
      while j < n do
        let ch := cs[j]!
        if ch == '_' then j := j + 1
        else if ch == '0' then v := v * 2; j := j + 1
        else if ch == '1' then v := v * 2 + 1; j := j + 1
        else break
      out := out.push (.n v)
      i := j
    else if isDigit c then
      let mut j := i
      let mut v : UInt64 := 0
      while j < n do
        let ch := cs[j]!
        if ch == '_' then j := j + 1
        else if isDigit ch then
          v := v * 10 + UInt64.ofNat (ch.toNat - '0'.toNat)
          j := j + 1
        else break
      out := out.push (.n v)
      i := j
    else if c == '\'' && i + 2 < n && cs[i + 1]! != '\n' && cs[i + 2]! == '\'' then
      out := out.push (.n (UInt64.ofNat (cs[i + 1]!.toNat &&& 0xFF)))
      i := i + 3
    else if isAlpha c || c == '.' then
      let mut j := i
      while j < n && (isAlpha cs[j]! || isDigit cs[j]! || cs[j]! == '.') do
        j := j + 1
      let s := String.ofList (cs.extract i j).toList
      out := out.push (.w s)
      i := j
    else if c == '"' then
      let mut e : Option Nat := none
      let mut j := i + 1
      while j < n do
        if cs[j]! == '"' then
          e := some j
          break
        j := j + 1
      match e with
      | some endIdx =>
        let s := String.ofList (cs.extract (i + 1) endIdx).toList
        out := out.push (.s s)
        i := endIdx + 1
      | none =>
        throw s!"{where_}: bad character '{c}'"
    else
      let mut handled := false
      if i + 1 < n then
        match isTwoOp c cs[i + 1]! with
        | some op =>
          out := out.push (.o op)
          i := i + 2
          handled := true
        | none => pure ()
      if !handled then
        if isOneOp c then
          out := out.push (.o (String.singleton c))
          i := i + 1
        else
          throw s!"{where_}: bad character '{c}'"
  return out

-- ============================================================================
-- Expressions & Statements
-- ============================================================================

inductive Expr where
  | k (v : UInt64)
  | reg (file : String) (idx : UInt64) (lo : UInt64) (bits : UInt64) (mode : String)
  | st (name : String)
  | tmp (name : String)
  | pc
  | pcn
  | undef
  | v (name : String)
  | file (name : String) (idx : Expr)
  | un (op : String) (a : Expr)
  | bin (op : String) (a : Expr) (b : Expr)
  | call (fn : String) (args : Array Expr)
  deriving Repr, BEq, Inhabited

inductive Stmt where
  | trap (why : String)
  | store (n : Expr) (addr : Expr) (val : Expr)
  | wreg (file : String) (idx : UInt64) (lo : UInt64) (bits : UInt64) (mode : String) (e : Expr)
  | wst (name : String) (e : Expr)
  | wtmp (name : String) (e : Expr)
  | wpc (e : Expr)
  | set (name : String) (e : Expr)
  | setf (file : String) (idx : Expr) (e : Expr)
  | ifStmt (cond : Expr) (th : Array Stmt) (el : Array Stmt)
  deriving Repr, BEq, Inhabited

def precOf (t : Tok) : Nat :=
  match t with
  | .o "==" | .o "!=" | .o "<" | .o "<=" | .o ">" | .o ">=" => 1
  | .o "|" => 2
  | .o "^" => 3
  | .o "&" => 4
  | .o "<<" | .o ">>" => 5
  | .o "+" | .o "-" => 6
  | .o "*" | .o "/" | .o "%" => 7
  | _ => 0

def funcArity (f : String) : Int :=
  match f with
  | "sext" | "zext" | "ult" | "ule" | "lshr" | "udiv" | "urem"
  | "mulh" | "mulhu" | "mulhsu" | "load"
  | "clmul" | "clmulh" | "clmulr" | "fits" => 2
  | "clz" | "ctz" | "cpop" | "fexc" | "idx" => 1
  | "undefined" => 0
  | "decodebitmasks" | "udiv128" | "urem128" | "sdiv128" | "srem128" => 3
  | "crc32" => 4
  | _ => Ieee754.arity f

private abbrev PxM := StateT Nat (Except String)

private def pxFail (toks : Array Tok) (where_ : String) (what : String) : PxM α :=
  throw s!"{where_}: {what} in {toksText toks}"

private def pxExpect (toks : Array Tok) (where_ : String) (op : String) : PxM Unit := do
  let p ← get
  if p >= toks.size || !tokIsOp toks[p]! op then
    pxFail toks where_ s!"expected '{op}'"
  set (p + 1)

mutual
private partial def pxAtom (toks : Array Tok) (where_ : String) : PxM Expr := do
  let p ← get
  if p >= toks.size then
    pxFail toks where_ "expression ends early:"
  let t := toks[p]!
  set (p + 1)
  match t with
  | .n v => return .k v
  | .o "(" =>
    let e ← pxEx toks where_ 1
    pxExpect toks where_ ")"
    return e
  | .o "-" | .o "~" | .o "!" =>
    let a ← pxAtom toks where_
    return .un (tokValStr t) a
  | .o "$" => return .v "$"
  | .w name =>
    let p2 ← get
    if p2 < toks.size && tokIsOp toks[p2]! "(" then
      set (p2 + 1)
      let mut args : Array Expr := #[]
      let p3 ← get
      if p3 < toks.size && !tokIsOp toks[p3]! ")" then
        let mut looping := true
        while looping do
          let arg ← pxEx toks where_ 1
          args := args.push arg
          let pc ← get
          if pc < toks.size && tokIsOp toks[pc]! "," then
            set (pc + 1)
          else
            looping := false
      else if p3 >= toks.size then
        pxFail toks where_ "expression ends early:"
      pxExpect toks where_ ")"
      if funcArity name != Int.ofNat args.size then
        throw s!"{where_}: unknown function {name}/{args.size}"
      return .call name args
    if name == "undefined" then
      return .call "undefined" #[]
    if p2 < toks.size && tokIsOp toks[p2]! "[" then
      set (p2 + 1)
      let e ← pxEx toks where_ 1
      pxExpect toks where_ "]"
      return .file name e
    return .v name
  | _ => pxFail toks where_ s!"unexpected '{tokValStr t}'"

private partial def pxEx (toks : Array Tok) (where_ : String) (level : Nat) : PxM Expr := do
  let mut a ← pxAtom toks where_
  let mut looping := true
  while looping do
    let p ← get
    if p < toks.size then
      let pl := precOf toks[p]!
      if pl >= level then
        let op := tokValStr toks[p]!
        set (p + 1)
        let b ← pxEx toks where_ (pl + 1)
        a := .bin op a b
      else
        looping := false
    else
      looping := false
  return a
end

def parseExpr (toks : Array Tok) (where_ : String) : Except String Expr := do
  let (e, p) ← (pxEx toks where_ 1).run 0
  if p != toks.size then
    throw s!"{where_}: trailing tokens in {toksText toks}"
  return e

private def splitArgs (toks : Array Tok) : Array (Array Tok) := Id.run do
  let mut parts : Array (Array Tok) := #[]
  let mut d : Int := 0
  let mut start : Nat := 0
  for i in [:toks.size] do
    let x := toks[i]!
    if tokIsOp x "(" || tokIsOp x "[" then d := d + 1
    if tokIsOp x ")" || tokIsOp x "]" then d := d - 1
    if tokIsOp x "," && d == 0 then
      parts := parts.push (toks.extract start i)
      start := i + 1
  parts := parts.push (toks.extract start toks.size)
  return parts

def parseStmt (t : Array Tok) (where_ : String) : Except String Stmt := do
  let n := t.size
  if n > 0 && tokIsWord t[0]! "trap" then
    if n != 2 then
      throw s!"{where_}: trap \"why\""
    match t[1]! with
    | .s why => return .trap why
    | _ => throw s!"{where_}: trap \"why\""
  if n > 2 && tokIsWord t[0]! "store" && tokIsOp t[1]! "(" && tokIsOp t[n - 1]! ")" then
    let a := splitArgs (t.extract 2 (n - 1))
    if a.size != 3 then
      throw s!"{where_}: store(n, address, value)"
    let e0 ← parseExpr a[0]! where_
    let e1 ← parseExpr a[1]! where_
    let e2 ← parseExpr a[2]! where_
    return .store e0 e1 e2
  if n >= 3 then
    match t[0]! with
    | .w name =>
      if tokIsOp t[1]! "=" then
        let e ← parseExpr (t.extract 2 n) where_
        return .set name e
      if n >= 5 && tokIsOp t[1]! "[" then
        let mut eqIdx : Option Nat := none
        for i in [:n] do
          if tokIsOp t[i]! "=" then
            eqIdx := some i
            break
        match eqIdx with
        | some j =>
          if j >= 2 && tokIsOp t[j - 1]! "]" then
            let idxE ← parseExpr (t.extract 2 (j - 1)) where_
            let valE ← parseExpr (t.extract (j + 1) n) where_
            return .setf name idxE valE
        | none => pure ()
    | _ => pure ()
  throw s!"{where_}: not a meaning statement: {toksText t}"

private def lineIs (l : Array Tok × String) (w : String) : Bool :=
  l.1.size == 1 && tokIsWord l.1[0]! w

private partial def parseBlock (lines : Array (Array Tok × String)) (i0 : Nat) (whereEnd : String)
    : Except String (Array Stmt × Nat) := do
  let mut i := i0
  let mut body : Array Stmt := #[]
  while true do
    if i >= lines.size then
      throw s!"{whereEnd}: means without end"
    let l := lines[i]!
    if lineIs l "end" || lineIs l "else" then
      return (body, i)
    let (t, where_) := l
    if tokIsWord t[0]! "if" then
      let c ← parseExpr (t.extract 1 t.size) where_
      let (th, i1) ← parseBlock lines (i + 1) whereEnd
      let (el, i2) ←
        if lineIs lines[i1]! "else" then
          parseBlock lines (i1 + 1) whereEnd
        else
          pure (#[], i1)
      body := body.push (.ifStmt c th el)
      i := i2 + 1
    else
      let st ← parseStmt t where_
      body := body.push st
      i := i + 1
  return (body, i)

-- ============================================================================
-- Concrete operations (means.c)
-- ============================================================================

def unop (o : String) (a : UInt64) : UInt64 :=
  if o == "-" then (0 : UInt64) - a
  else if o == "~" then ~~~a
  else if a == 0 then 1 else 0

def binop (o : String) (a b : UInt64) : Except String (Option UInt64) := do
  match o with
  | "+" => return some (a + b)
  | "-" => return some (a - b)
  | "*" => return some (a * b)
  | "&" => return some (a &&& b)
  | "|" => return some (a ||| b)
  | "^" => return some (a ^^^ b)
  | "/" | "%" =>
    if b == 0 then return none
    let x := sg a
    let y := sg b
    let q0 := x.natAbs / y.natAbs
    let q : Int := if (x < 0) != (y < 0) then -Int.ofNat q0 else Int.ofNat q0
    let qU := intToU64 q
    if o == "/" then return some qU
    else return some (a - qU * b)
  | "<<" =>
    if b < 64 then return some (a <<< b) else return some 0
  | ">>" =>
    return some (sarU64 a b.toNat)
  | "<" => return some (if sg a < sg b then 1 else 0)
  | "<=" => return some (if sg a <= sg b then 1 else 0)
  | ">" => return some (if sg a > sg b then 1 else 0)
  | ">=" => return some (if sg a >= sg b then 1 else 0)
  | "==" => return some (if a == b then 1 else 0)
  | "!=" => return some (if a != b then 1 else 0)
  | _ => throw s!"bad operator {o}"

private def decodeBitMasks (N immr imms : UInt64) : Except String (Option UInt64) := do
  let combined : Nat := (N.toNat <<< 6) ||| ((~~~imms) &&& 0x3F).toNat
  if combined == 0 then return none
  let length := Ieee754.bitLength combined - 1
  if length < 1 then return none
  if length > 6 then
    throw s!"decodebitmasks: N {N}"
  let levels : UInt64 := ((1 : UInt64) <<< UInt64.ofNat length) - 1
  let S := imms &&& levels
  let R := immr &&& levels
  if S == levels then return none
  let esize : Nat := 1 <<< length
  let emask := ones (UInt64.ofNat esize)
  let mut welem : UInt64 := if S + 1 >= 64 then M else ((1 : UInt64) <<< (S + 1)) - 1
  if R != 0 then
    welem := ((welem >>> R) ||| (welem <<< UInt64.ofNat (esize - R.toNat))) &&& emask
  let mut o : UInt64 := 0
  let mut k : Nat := 0
  while k < 64 do
    o := o ||| (welem <<< UInt64.ofNat k)
    k := k + esize
  return some o

def call (f : String) (a : Array UInt64) : Except String (Option UInt64) := do
  match f with
  | "sext" =>
    let w := a[0]!
    let mut x := a[1]!
    if w < 1 || w > 64 then
      throw s!"sext width {w}"
    if w < 64 then
      x := x &&& (((1 : UInt64) <<< w) - 1)
      if (x >>> (w - 1)) != 0 then
        x := x - ((1 : UInt64) <<< w)
    return some x
  | "zext" =>
    let w := a[0]!
    if w > 64 then
      throw s!"zext width {w}"
    return some (if w == 64 then a[1]! else a[1]! &&& (((1 : UInt64) <<< w) - 1))
  | "ult" => return some (if a[0]! < a[1]! then 1 else 0)
  | "ule" => return some (if a[0]! <= a[1]! then 1 else 0)
  | "lshr" => return some (if a[1]! < 64 then a[0]! >>> a[1]! else 0)
  | "udiv" =>
    if a[1]! == 0 then return none
    return some (a[0]! / a[1]!)
  | "urem" =>
    if a[1]! == 0 then return none
    return some (a[0]! % a[1]!)
  | "mulhu" =>
    let p : Nat := a[0]!.toNat * a[1]!.toNat
    return some (UInt64.ofNat (p >>> 64))
  | "mulh" =>
    let p : Int := sg a[0]! * sg a[1]!
    return some (intToU64 (Int.fdiv p (Int.ofNat (1 <<< 64))))
  | "mulhsu" =>
    let p : Int := sg a[0]! * Int.ofNat a[1]!.toNat
    return some (intToU64 (Int.fdiv p (Int.ofNat (1 <<< 64))))
  | "udiv128" | "urem128" | "sdiv128" | "srem128" =>
    let num : Nat := (a[0]!.toNat <<< 64) ||| a[1]!.toNat
    let d := a[2]!
    if d == 0 then return none
    if f.startsWith "s" then
      let n : Int :=
        if (a[0]! >>> 63) != 0 then Int.ofNat num - Int.ofNat (1 <<< 128)
        else Int.ofNat num
      let sd := sg d
      let q0 := n.natAbs / sd.natAbs
      let r0 := n.natAbs % sd.natAbs
      let q : Int := if (n < 0) != (sd < 0) then -Int.ofNat q0 else Int.ofNat q0
      let r : Int := if n < 0 then -Int.ofNat r0 else Int.ofNat r0
      return some (intToU64 (if f == "sdiv128" then q else r))
    else
      let dn := d.toNat
      return some (UInt64.ofNat (if f == "udiv128" then num / dn else num % dn))
  | "clz" =>
    return some (UInt64.ofNat (64 - Ieee754.bitLength a[0]!.toNat))
  | "ctz" =>
    let x := a[0]!
    if x == 0 then return some 64
    let lowbit := x &&& ((0 : UInt64) - x)
    return some (UInt64.ofNat (Ieee754.bitLength lowbit.toNat - 1))
  | "cpop" =>
    let mut x := a[0]!
    let mut c : UInt64 := 0
    while x != 0 do
      c := c + (x &&& 1)
      x := x >>> 1
    return some c
  | "crc32" =>
    let poly := a[0]!
    let mut acc := a[1]! &&& 0xFFFFFFFF
    let v := a[2]!
    let nb := a[3]!
    if nb > ((1 : UInt64) <<< 20) then
      throw s!"crc32: {nb} bytes"
    let nbits := 8 * nb.toNat
    for k in [:nbits] do
      if k < 64 then
        acc := acc ^^^ ((v >>> UInt64.ofNat k) &&& 1)
      let odd := (acc &&& 1) != 0
      acc := (acc >>> 1) ^^^ (if odd then poly else 0)
    return some acc
  | "fits" =>
    let w := a[0]!
    let v := sg a[1]!
    if w == 0 then
      throw "fits width 0"
    if w >= 64 then return some 1
    let lim : Int := Int.ofNat (1 <<< (w.toNat - 1))
    return some (if -lim <= v && v < lim then 1 else 0)
  | "decodebitmasks" =>
    decodeBitMasks a[0]! a[1]! a[2]!
  | "clmul" | "clmulh" | "clmulr" =>
    let a0 := a[0]!.toNat
    let a1 := a[1]!
    let mut x : Nat := 0
    for i in [:64] do
      if ((a1 >>> UInt64.ofNat i) &&& 1) != 0 then
        x := x ^^^ (a0 <<< i)
    let res :=
      if f == "clmul" then x
      else if f == "clmulh" then x >>> 64
      else x >>> 63
    return some (UInt64.ofNat res)
  | _ =>
    if f.startsWith "fexc." then
      let sub := (f.drop 5).toString
      let v ← Ieee754.call sub true a
      return some v
    if Ieee754.arity f >= 0 then
      let v ← Ieee754.call f false a
      return some v
    throw f

-- ============================================================================
-- Patterns, Rules, Meanings, Library
-- ============================================================================

inductive PatItem where
  | lit (tok : Tok)
  | cap (name : String) (cls : Option String)
  deriving Repr, BEq, Inhabited

def makePattern (t : Array Tok) : Array PatItem := Id.run do
  let mut p : Array PatItem := #[.lit t[0]!]
  let mut i : Nat := 1
  while i < t.size do
    let x := t[i]!
    match x with
    | .w name =>
      if i + 2 < t.size && tokIsOp t[i + 1]! ":" then
        match t[i + 2]! with
        | .w cls =>
          p := p.push (.cap name (some cls))
          i := i + 3
          continue
        | _ => pure ()
      p := p.push (.cap name none)
    | .s s => p := p.push (.lit (.w s))
    | _ => p := p.push (.lit x)
    i := i + 1
  return p

def headKey (tok : Tok) : String :=
  tokValStr tok

structure Meaning where
  pat : Array PatItem
  body : Array Stmt
  where_ : String
  deriving Repr, Inhabited

structure Rule where
  toks : Array Tok
  where_ : String
  file : String
  head : String
  pat : Array PatItem
  meaning : Option Meaning
  deriving Repr, Inhabited

structure Found where
  t : Array Tok
  caps : Array (String × Nat × Nat)
  deriving Repr, Inhabited

structure SliceInfo where
  file : String
  lo : UInt64
  bits : UInt64
  mode : String
  deriving Repr, Inhabited

structure Lib where
  regs : Std.HashMap String (String × UInt64) := {}
  lets : Std.HashMap String UInt64 := {}
  rules : Array Rule := #[]
  standalone : Array Meaning := #[]
  files : Std.HashMap String (UInt64 × Option UInt64) := {}
  fileOrder : Array String := #[]
  scalars : Std.HashMap String UInt64 := {}
  scalarOrder : Array String := #[]
  slices : Std.HashMap String SliceInfo := {}
  seen : Std.HashSet String := {}
  byHead : Std.HashMap String (Array Nat) := {}
  standHead : Std.HashMap String (Array Nat) := {}

def normpath (p : String) : String := Id.run do
  let ab := p.startsWith "/"
  let rawParts := p.splitOn "/"
  let mut parts : Array String := #[]
  for x in rawParts do
    if x == "" || x == "." then
      continue
    if x == ".." then
      if !parts.isEmpty && parts.back! != ".." then
        parts := parts.pop
      else if !ab then
        parts := parts.push x
    else
      parts := parts.push x
  let joined := String.intercalate "/" parts.toList
  let res := (if ab then "/" else "") ++ joined
  if res.isEmpty then "." else res

private def basename (p : String) : String :=
  let parts := p.splitOn "/"
  match parts.reverse with
  | last :: _ => last
  | [] => p

private def dirnamePrefix (p : String) : Option String := Id.run do
  let cs := p.toList.toArray
  let mut lastSlash : Option Nat := none
  for i in [:cs.size] do
    if cs[i]! == '/' then lastSlash := some i
  match lastSlash with
  | some d => if d > 0 then return some (String.ofList (cs.extract 0 d).toList) else return none
  | none => return none

private def skipBlock (lines : Array (Array Tok × String)) (i0 : Nat) : Nat := Id.run do
  let mut i := i0
  let mut d : Nat := 1
  while d > 0 do
    i := i + 1
    if i >= lines.size then
      return lines.size - 1
    let t := lines[i]!.1
    let arrow := t.any (fun x => tokIsOp x "=>")
    if tokIsWord t[0]! "if" || (tokIsWord t[0]! "rule" && !arrow) then
      d := d + 1
    else if lineIs lines[i]! "end" then
      d := d - 1
  return i

private partial def evalConst (lib : Lib) (e : Expr) : Option UInt64 :=
  match e with
  | .k v => some v
  | .v name =>
    match lib.regs.get? name with
    | some (_, v) => some v
    | none => lib.lets.get? name
  | .un op a =>
    match evalConst lib a with
    | some av => some (unop op av)
    | none => none
  | .bin op a b =>
    match evalConst lib a, evalConst lib b with
    | some av, some bv =>
      match binop op av bv with
      | .ok (some r) => some r
      | _ => none
    | _, _ => none
  | _ => none

private def splitLinesLatin1 (bytes : ByteArray) : Array String := Id.run do
  let n := bytes.size
  let mut lines : Array String := #[]
  let mut cur : List Char := []
  let mut i : Nat := 0
  while i < n do
    let b := bytes.get! i
    if b == 13 then
      lines := lines.push (String.ofList cur.reverse)
      cur := []
      if i + 1 < n && bytes.get! (i + 1) == 10 then
        i := i + 2
      else
        i := i + 1
    else if b == 10 then
      lines := lines.push (String.ofList cur.reverse)
      cur := []
      i := i + 1
    else
      cur := Char.ofNat b.toNat :: cur
      i := i + 1
  lines := lines.push (String.ofList cur.reverse)
  return lines

private def handleLet (lib : Lib) (t : Array Tok) (where_ : String) : Lib :=
  let n := t.size
  if n >= 6 && tokIsOp t[2]! ":" && tokIsOp t[4]! "=" then
    match t[1]!, t[3]! with
    | .w name, .w cls =>
      match parseExpr (t.extract 5 n) where_ with
      | .ok e =>
        match evalConst lib e with
        | some v => { lib with regs := lib.regs.insert name (cls, v) }
        | none => lib
      | .error _ => lib
    | _, _ => lib
  else if n >= 4 && tokIsOp t[2]! "=" then
    match t[1]! with
    | .w name =>
      match parseExpr (t.extract 3 n) where_ with
      | .ok e =>
        match evalConst lib e with
        | some v => { lib with lets := lib.lets.insert name v }
        | none => lib
      | .error _ => lib
    | _ => lib
  else
    lib

private def handleState (lib : Lib) (t0 : Array Tok) (where_ : String) : Except String Lib := do
  let t := t0.extract 1 t0.size
  let n := t.size
  if tokIsWord t0[0]! "slice" then
    if n == 10 && tokIsOp t[1]! "=" && tokIsOp t[3]! "[" && tokIsOp t[5]! ":" &&
       tokIsOp t[7]! "]" && tokIsWord t[8]! "write" then
      match t[0]!, t[2]!, t[4]!, t[6]!, t[9]! with
      | .w cls, .w file, .n lo, .n hi, .w mode =>
        if mode == "zext" || mode == "merge" || mode == "sext" then
          return { lib with slices := lib.slices.insert cls { file := file, lo := lo, bits := hi - lo, mode := mode } }
      | _, _, _, _, _ => pure ()
    throw s!"{where_}: slice CLASS = FILE[LO:HI] write zext|merge|sext"
  if (n == 4 || n == 6) && tokIsOp t[1]! "[" && tokIsOp t[3]! "]" then
    match t[0]!, t[2]! with
    | .w fname, .n cnt =>
      if n == 4 then
        let fo := if lib.files.contains fname then lib.fileOrder else lib.fileOrder.push fname
        return { lib with files := lib.files.insert fname (cnt, none), fileOrder := fo }
      else if tokIsWord t[4]! "zero" then
        match t[5]! with
        | .n z =>
          let fo := if lib.files.contains fname then lib.fileOrder else lib.fileOrder.push fname
          return { lib with files := lib.files.insert fname (cnt, some z), fileOrder := fo }
        | _ => pure ()
    | _, _ => pure ()
  let mut ok := n >= 3 && tokIsOp t[n - 2]! ":"
  let bitsOpt : Option UInt64 :=
    if n >= 1 then match t[n - 1]! with | .n b => some b | _ => none
    else none
  if bitsOpt.isNone then ok := false
  if ok then
    for i in [:n - 2] do
      if !ok then break
      if i % 2 == 0 then
        match t[i]! with | .w _ => pure () | _ => ok := false
      else
        if !tokIsOp t[i]! "," then ok := false
  if ok && (n - 2) % 2 == 1 then
    let bits := bitsOpt.get!
    let mut sc := lib.scalars
    let mut so := lib.scalarOrder
    let mut i : Nat := 0
    while i < n - 2 do
      match t[i]! with
      | .w sname =>
        if !sc.contains sname then
          so := so.push sname
        sc := sc.insert sname bits
      | _ => pure ()
      i := i + 2
    return { lib with scalars := sc, scalarOrder := so }
  throw s!"{where_}: state FILE[N] [zero K]  or  state NAME, ... : BITS"

private def handleMeans (lib : Lib) (lines : Array (Array Tok × String)) (i : Nat) (last : Option Nat)
    : Except String (Lib × Nat) := do
  let (t, where_) := lines[i]!
  let mut kOpt : Option Nat := none
  for j in [:t.size] do
    if tokIsOp t[j]! "=>" then
      kOpt := some j
      break
  match kOpt with
  | some k =>
    let patToks := if k > 1 then t.extract 1 k else t.extract k (k + 1)
    let pat := makePattern patToks
    let (body, nextI) ←
      if k == t.size - 1 then
        parseBlock lines (i + 1) where_
      else
        let st ← parseStmt (t.extract (k + 1) t.size) where_
        pure (#[st], i)
    let m : Meaning := { pat := pat, body := body, where_ := where_ }
    return ({ lib with standalone := lib.standalone.push m }, nextI)
  | none =>
    match last with
    | none =>
      throw s!"{where_}: an attached meaning must follow its rule (or write means PATTERN => ...)"
    | some idx =>
      let (body, nextI) ←
        if t.size == 1 then
          parseBlock lines (i + 1) where_
        else
          let st ← parseStmt (t.extract 1 t.size) where_
          pure (#[st], i)
      let r := lib.rules[idx]!
      if r.meaning.isSome then
        throw s!"{where_}: rule {r.where_} already has a meaning"
      let m : Meaning := { pat := r.pat, body := body, where_ := where_ }
      let r' := { r with meaning := some m }
      return ({ lib with rules := lib.rules.set! idx r' }, nextI)

private partial def loadOne (lib0 : Lib) (path0 : String) : IO (Except String Lib) := do
  let ip := normpath path0
  if lib0.seen.contains ip then
    return .ok lib0
  let mut lib := { lib0 with seen := lib0.seen.insert ip }
  let bytes ←
    try
      let b ← IO.FS.readBinFile ip
      pure (some b)
    catch _ =>
      pure none
  match bytes with
  | none => return .error s!"{ip}: cannot open"
  | some raw =>
    let rawLines := splitLinesLatin1 raw
    let mut lines : Array (Array Tok × String) := #[]
    for idx in [:rawLines.size] do
      let no := idx + 1
      let where_ := s!"{ip}:{no}"
      match lex rawLines[idx]! where_ with
      | .error e => return .error e
      | .ok t =>
        if !t.isEmpty then
          lines := lines.push (t, where_)
    let mut i : Nat := 0
    let mut last : Option Nat := none
    while i < lines.size do
      let (t, where_) := lines[i]!
      let h := t[0]!
      if tokIsOp h "@" then
        i := i + 1
        continue
      let isLabel := t.size == 2 && tokIsOp t[1]! ":"
      let mut arrow : Option Nat := none
      for j in [:t.size] do
        if tokIsOp t[j]! "=>" then
          arrow := some j
          break
      if tokIsWord h "include" && t.size == 2 then
        match t[1]! with
        | .s inc0 =>
          let inc :=
            if inc0.startsWith "/" then inc0
            else match dirnamePrefix ip with
              | some d => d ++ "/" ++ inc0
              | none => inc0
          match (← loadOne lib inc) with
          | .error e => return .error e
          | .ok lib' => lib := lib'
          last := none
        | _ => last := none
      else if tokIsWord h "let" && t.size >= 4 then
        lib := handleLet lib t where_
        last := none
      else if (tokIsWord h "state" || tokIsWord h "slice") && !isLabel then
        match handleState lib t where_ with
        | .error e => return .error e
        | .ok lib' => lib := lib'
      else if tokIsWord h "means" && !isLabel then
        match handleMeans lib lines i last with
        | .error e => return .error e
        | .ok (lib', nextI) =>
          lib := lib'
          i := nextI
          last := none
      else if tokIsWord h "rule" then
        if t.size == 1 then
          i := skipBlock lines i
          last := none
        else
          let a := arrow.getD t.size
          if a > 1 then
            let rtoks := t.extract 1 a
            let r : Rule := {
              toks := rtoks
              where_ := where_
              file := ip
              head := headKey t[1]!
              pat := makePattern rtoks
              meaning := none
            }
            let rIdx := lib.rules.size
            lib := { lib with rules := lib.rules.push r }
            last := some rIdx
          else
            last := none
          if arrow.isNone then
            i := skipBlock lines i
      else
        last := none
      i := i + 1
    return .ok lib

def Lib.load (paths : List String) : IO (Except String Lib) := do
  let mut lib : Lib := {}
  for p in paths do
    match (← loadOne lib p) with
    | .error e => return .error e
    | .ok lib' => lib := lib'
  let mut byHead : Std.HashMap String (Array Nat) := {}
  for i in [:lib.rules.size] do
    let h := lib.rules[i]!.head
    let arr := (byHead.getD h #[]).push i
    byHead := byHead.insert h arr
  let mut standHead : Std.HashMap String (Array Nat) := {}
  for i in [:lib.standalone.size] do
    let m := lib.standalone[i]!
    match m.pat[0]! with
    | .lit tok =>
      let hk := headKey tok
      let arr := (standHead.getD hk #[]).push i
      standHead := standHead.insert hk arr
    | _ => pure ()
  return .ok { lib with byHead := byHead, standHead := standHead }

-- ============================================================================
-- Finding (fm_find)
-- ============================================================================

private partial def matchGo (lib : Lib) (pat : Array PatItem) (t : Array Tok)
    (pi ti : Nat) (caps : Array (String × Nat × Nat)) : Option (Array (String × Nat × Nat)) :=
  if pi == pat.size then
    if ti == t.size then some caps else none
  else
    match pat[pi]! with
    | .lit tok =>
      if ti < t.size && t[ti]! == tok then
        matchGo lib pat t (pi + 1) (ti + 1) caps
      else
        none
    | .cap name (some cls) =>
      if ti < t.size then
        match t[ti]! with
        | .w wname =>
          match lib.regs.get? wname with
          | some (rcls, _) =>
            if rcls == cls then
              matchGo lib pat t (pi + 1) (ti + 1) (caps.push (name, ti, ti + 1))
            else none
          | none => none
        | _ => none
      else none
    | .cap name none =>
      let rec loop (e : Nat) (d : Int) : Option (Array (String × Nat × Nat)) :=
        if e >= t.size then none
        else
          let x := t[e]!
          let d1 := if tokIsOp x "(" || tokIsOp x "[" then d + 1 else d
          let d2 := if tokIsOp x ")" || tokIsOp x "]" then d1 - 1 else d1
          if d2 < 0 || (tokIsOp x "," && d2 == 0) then none
          else if d2 == 0 then
            match matchGo lib pat t (pi + 1) (e + 1) (caps.push (name, ti, e + 1)) with
            | some res => some res
            | none => loop (e + 1) d2
          else
            loop (e + 1) d2
      loop ti 0

def Lib.matchPat (lib : Lib) (pat : Array PatItem) (t : Array Tok) : Option Found :=
  if pat.size > 32 then none
  else
    match matchGo lib pat t 0 0 #[] with
    | some caps => some { t := t, caps := caps }
    | none => none

def Lib.find (lib : Lib) (stmt : String) (portable : Bool := false) : Option (Meaning × Found) := Id.run do
  let t ←
    match lex stmt "?" with
    | .ok toks => pure toks
    | .error _ => return none
  if t.isEmpty then return none
  let h ←
    match t[0]! with
    | .w w => pure w
    | _ => return none
  let bs := lib.standHead.getD h #[]
  let br := lib.byHead.getD h #[]
  if portable then
    for idx in [:bs.size] do
      let j := bs[bs.size - 1 - idx]!
      let m := lib.standalone[j]!
      match lib.matchPat m.pat t with
      | some f => return some (m, f)
      | none => pure ()
    for idx in [:br.size] do
      let j := br[br.size - 1 - idx]!
      let r := lib.rules[j]!
      match lib.matchPat r.pat t with
      | some f =>
        match r.meaning with
        | some m =>
          if (basename r.file).startsWith "lira-" then
            return some (m, f)
        | none => pure ()
      | none => pure ()
    return none
  else
    for idx in [:br.size] do
      let j := br[br.size - 1 - idx]!
      let r := lib.rules[j]!
      match lib.matchPat r.pat t with
      | some f =>
        match r.meaning with
        | some m => return some (m, f)
        | none => break
      | none => pure ()
    for idx in [:bs.size] do
      let j := bs[bs.size - 1 - idx]!
      let m := lib.standalone[j]!
      match lib.matchPat m.pat t with
      | some f => return some (m, f)
      | none => pure ()
    return none

-- ============================================================================
-- Binding (fm_bind)
-- ============================================================================

private structure BindState where
  temps : Array String := #[]
  capx : Std.HashMap Nat Expr := {}

private abbrev BindM := StateT BindState (Except String)

private def lookupLabel (labels : List (String × UInt64)) (n : String) : Option UInt64 :=
  match labels with
  | [] => none
  | (k, v) :: rest => if k == n then some v else lookupLabel rest n

private def capIndex (f : Found) (n : String) : Option Nat := Id.run do
  for idx in [:f.caps.size] do
    let i := f.caps.size - 1 - idx
    if f.caps[i]!.1 == n then
      return some i
  return none

private def regOf (lib : Lib) (name : String) : Except String Expr := do
  let (cls, v) := lib.regs.get! name
  match lib.slices.get? cls with
  | some si => return .reg si.file v si.lo si.bits si.mode
  | none =>
    if !lib.files.contains cls then
      throw s!"no state for register class {cls} (write `state {cls}[N]`)"
    return .reg cls v 0 64 "zext"

private partial def nameFree (lib : Lib) (where_ : String) (labels : List (String × UInt64)) (e : Expr)
    : Except String Expr := do
  match e with
  | .v name =>
    if lib.regs.contains name then
      regOf lib name
    else match lookupLabel labels name with
    | some v => return .k v
    | none =>
      match lib.lets.get? name with
      | some v => return .k v
      | none => throw s!"{where_}: unknown name {name} in operand"
  | .un op a => return .un op (← nameFree lib where_ labels a)
  | .bin op a b =>
    let a' ← nameFree lib where_ labels a
    let b' ← nameFree lib where_ labels b
    return .bin op a' b'
  | .call fn args =>
    let mut out : Array Expr := #[]
    for a in args do
      out := out.push (← nameFree lib where_ labels a)
    return .call fn out
  | _ => return e

private def bindCapture (lib : Lib) (m : Meaning) (f : Found) (labels : List (String × UInt64)) (ci : Nat)
    : BindM Expr := do
  let st ← get
  match st.capx.get? ci with
  | some x => return x
  | none =>
    let (_, lo, hi) := f.caps[ci]!
    let t := f.t
    let x ←
      if hi - lo == 1 then
        match t[lo]! with
        | .w wname =>
          if lib.regs.contains wname then
            liftM (regOf lib wname)
          else
            let parsed ← liftM (parseExpr (t.extract lo hi) m.where_)
            liftM (nameFree lib m.where_ labels parsed)
        | _ =>
          let parsed ← liftM (parseExpr (t.extract lo hi) m.where_)
          liftM (nameFree lib m.where_ labels parsed)
      else
        let parsed ← liftM (parseExpr (t.extract lo hi) m.where_)
        liftM (nameFree lib m.where_ labels parsed)
    modify fun s => { s with capx := s.capx.insert ci x }
    return x

private def isZeroReg (lib : Lib) (file : String) (idx : UInt64) : Bool :=
  match lib.files.get? file with
  | some (_, some z) => idx == z
  | _ => false

private def foldExpr (lib : Lib) (e : Expr) : Except String Expr := do
  match e with
  | .reg file idx _ _ _ =>
    if isZeroReg lib file idx then return .k 0 else return e
  | .un op (.k a) => return .k (unop op a)
  | .bin op (.k a) (.k b) =>
    if (op == "/" || op == "%") && b == 0 then return .undef
    match ← binop op a b with
    | some v => return .k v
    | none => return .undef
  | .call fn args =>
    if fn != "load" && args.all (fun x => match x with | .k _ => true | _ => false) then
      let vals := args.map (fun x => match x with | .k v => v | _ => 0)
      match ← call fn vals with
      | none => return .undef
      | some v => return .k v
    else
      return e
  | _ => return e

private partial def fixExpr (lib : Lib) (e : Expr) : Except String Expr := do
  match e with
  | .reg _ _ _ _ _ => foldExpr lib e
  | .un op a => foldExpr lib (.un op (← fixExpr lib a))
  | .bin op a b =>
    let a' ← fixExpr lib a
    let b' ← fixExpr lib b
    foldExpr lib (.bin op a' b')
  | .call fn args =>
    let mut out : Array Expr := #[]
    for a in args do
      out := out.push (← fixExpr lib a)
    foldExpr lib (.call fn out)
  | _ => return e

mutual
private partial def bindExpr (lib : Lib) (m : Meaning) (f : Found) (labels : List (String × UInt64))
    (e : Expr) : BindM Expr := do
  match e with
  | .k _ => return e
  | .v n =>
    let st ← get
    if st.temps.contains n then return .tmp n
    match capIndex f n with
    | some ci => bindCapture lib m f labels ci
    | none =>
      if n == "pc" then return .pc
      if n == "pc.next" then return .pcn
      if lib.scalars.contains n then return .st n
      if lib.regs.contains n then return ← liftM (regOf lib n)
      match lookupLabel labels n with
      | some v => return .k v
      | none =>
        match lib.lets.get? n with
        | some v => return .k v
        | none => throw s!"{m.where_}: unknown name {n}"
  | .file fname ie =>
    let r ← bindFileReg lib m f labels fname ie
    liftM (foldExpr lib r)
  | .un op a =>
    let a' ← bindExpr lib m f labels a
    liftM (foldExpr lib (.un op a'))
  | .bin op a b =>
    let a' ← bindExpr lib m f labels a
    let b' ← bindExpr lib m f labels b
    liftM (foldExpr lib (.bin op a' b'))
  | .call fn args =>
    if fn == "undefined" then return .undef
    if fn == "idx" then
      let ciOpt :=
        if args.size == 1 then
          match args[0]! with | .v aname => capIndex f aname | _ => none
        else none
      match ciOpt with
      | none => throw s!"{m.where_}: idx takes a register operand"
      | some ci =>
        let r ← bindCapture lib m f labels ci
        match r with
        | .reg _ idx _ _ _ => return .k idx
        | _ =>
          let aname := match args[0]! with | .v s => s | _ => ""
          throw s!"{m.where_}: idx({aname}): not a register"
    if fn == "fexc" then
      if args.size != 1 then
        throw s!"{m.where_}: fexc takes one floating-point operation"
      match args[0]! with
      | .call innerFn innerArgs =>
        if Ieee754.arity innerFn < 0 then
          throw s!"{m.where_}: fexc takes one floating-point operation"
        let mut bargs : Array Expr := #[]
        for x in innerArgs do
          bargs := bargs.push (← bindExpr lib m f labels x)
        return (← liftM (foldExpr lib (.call ("fexc." ++ innerFn) bargs)))
      | _ => throw s!"{m.where_}: fexc takes one floating-point operation"
    let mut bargs : Array Expr := #[]
    for x in args do
      bargs := bargs.push (← bindExpr lib m f labels x)
    liftM (foldExpr lib (.call fn bargs))
  | _ => throw "bad expression"

private partial def bindFileReg (lib : Lib) (m : Meaning) (f : Found) (labels : List (String × UInt64))
    (fname : String) (ie : Expr) : BindM Expr := do
  match lib.files.get? fname with
  | none => throw s!"{m.where_}: {fname}[...]: no state file {fname}"
  | some (cnt, _) =>
    let e1 ← bindExpr lib m f labels ie
    let i ← liftM (fixExpr lib e1)
    match i with
    | .k idx =>
      if idx >= cnt then
        throw s!"{m.where_}: {fname}[...]: the index must be a constant register number"
      return .reg fname idx 0 64 "zext"
    | _ =>
      throw s!"{m.where_}: {fname}[...]: the index must be a constant register number"
end

private def mkWreg (lib : Lib) (r : Expr) (v : Expr) : Stmt :=
  match r with
  | .reg file idx lo bits mode =>
    if isZeroReg lib file idx then .wtmp ".discard" v
    else .wreg file idx lo bits mode v
  | _ => .wtmp ".discard" v

private partial def bindStmts (lib : Lib) (m : Meaning) (f : Found) (labels : List (String × UInt64))
    (body : Array Stmt) : BindM (Array Stmt) := do
  let mut out : Array Stmt := #[]
  for st in body do
    match st with
    | .trap _ => out := out.push st
    | .store n a v =>
      let n' ← liftM (fixExpr lib (← bindExpr lib m f labels n))
      let a' ← liftM (fixExpr lib (← bindExpr lib m f labels a))
      let v' ← liftM (fixExpr lib (← bindExpr lib m f labels v))
      out := out.push (.store n' a' v')
    | .setf fname ie ve =>
      let r ← bindFileReg lib m f labels fname ie
      let v' ← liftM (fixExpr lib (← bindExpr lib m f labels ve))
      out := out.push (mkWreg lib r v')
    | .ifStmt c th el =>
      let c' ← liftM (fixExpr lib (← bindExpr lib m f labels c))
      match c' with
      | .k cv =>
        let branch ← bindStmts lib m f labels (if cv != 0 then th else el)
        out := out ++ branch
      | _ =>
        let th' ← bindStmts lib m f labels th
        let el' ← bindStmts lib m f labels el
        out := out.push (.ifStmt c' th' el')
    | .set n ve =>
      let v' ← liftM (fixExpr lib (← bindExpr lib m f labels ve))
      if n == "pc" then
        out := out.push (.wpc v')
      else match capIndex f n with
      | some ci =>
        let r ← bindCapture lib m f labels ci
        match r with
        | .reg _ _ _ _ _ => out := out.push (mkWreg lib r v')
        | _ => throw s!"{m.where_}: cannot write operand {n}: it is not a register"
      | none =>
        if lib.scalars.contains n then
          out := out.push (.wst n v')
        else if lib.regs.contains n then
          let r ← liftM (regOf lib n)
          out := out.push (mkWreg lib r v')
        else
          let bst ← get
          if !bst.temps.contains n then
            if bst.temps.size == 256 then
              throw "too many temporaries"
            set { bst with temps := bst.temps.push n }
          out := out.push (.wtmp n v')
    | _ => pure ()
  return out

private partial def hasTraps (body : Array Stmt) : Bool :=
  body.any fun s =>
    match s with
    | .trap _ => true
    | .ifStmt _ th el => hasTraps th || hasTraps el
    | _ => false

private partial def endsAtTrap (b : Array Stmt) : Array Stmt := Id.run do
  let mut out : Array Stmt := #[]
  for j in [:b.size] do
    let x := b[j]!
    match x with
    | .trap _ =>
      out := out.push x
      return out
    | .ifStmt c th el =>
      if j + 1 < b.size && hasTraps #[x] then
        let rest := b.extract (j + 1) b.size
        out := out.push (.ifStmt c (endsAtTrap (th ++ rest)) (endsAtTrap (el ++ rest)))
        return out
      out := out.push x
    | _ => out := out.push x
  return out

def Lib.bind (lib : Lib) (m : Meaning) (f : Found) (labels : List (String × UInt64) := [])
    : Except String (Array Stmt) := do
  let (out, _) ← (bindStmts lib m f labels m.body).run {}
  return endsAtTrap out

-- ============================================================================
-- Python literal IR representation (fm_ir_repr)
-- ============================================================================

private def rstr (v : String) : String :=
  let hasSingle := v.any (· == '\'')
  let hasDouble := v.any (· == '"')
  let q : Char := if hasSingle && !hasDouble then '"' else '\''
  let body := v.foldl (fun acc c =>
    if c == '\\' then acc ++ "\\\\"
    else if c == q then acc ++ "\\" ++ String.singleton c
    else acc.push c) ""
  String.singleton q ++ body ++ String.singleton q

private partial def rx (x : Expr) : String :=
  match x with
  | .k v => s!"('k', {v})"
  | .reg f i lo bits mode => s!"('reg', {rstr f}, {i}, {lo}, {bits}, {rstr mode})"
  | .st n => s!"('st', {rstr n})"
  | .tmp n => s!"('tmp', {rstr n})"
  | .v n => s!"('v', {rstr n})"
  | .pc => "('pc',)"
  | .pcn => "('pcn',)"
  | .undef => "('undef',)"
  | .file f e => s!"('file', {rstr f}, {rx e})"
  | .un o a => s!"('un', {rstr o}, {rx a})"
  | .bin o a b => s!"('bin', {rstr o}, {rx a}, {rx b})"
  | .call f args =>
    let as := String.intercalate ", " (args.toList.map rx)
    s!"('call', {rstr f}, [{as}])"

mutual
private partial def rs (s : Stmt) : String :=
  match s with
  | .trap why => s!"('trap', {rstr why})"
  | .store n a v => s!"('store', {rx n}, {rx a}, {rx v})"
  | .wreg f i lo bits mode e => s!"('wreg', {rstr f}, {i}, {lo}, {bits}, {rstr mode}, {rx e})"
  | .wst n e => s!"('wst', {rstr n}, {rx e})"
  | .wtmp n e => s!"('wtmp', {rstr n}, {rx e})"
  | .set n e => s!"('set', {rstr n}, {rx e})"
  | .wpc e => s!"('wpc', {rx e})"
  | .setf f i e => s!"('setf', {rstr f}, {rx i}, {rx e})"
  | .ifStmt c th el => s!"('if', {rx c}, {irRepr th}, {irRepr el})"

partial def irRepr (body : Array Stmt) : String :=
  "[" ++ String.intercalate ", " (body.toList.map rs) ++ "]"
end

end Fiat.Meanings
