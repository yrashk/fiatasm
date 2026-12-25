import Std.Data.HashMap
import Fiat.Ieee754
import Fiat.Meanings

/-!
Simulate one statement on its meaning (`docs/SIMULATE.md` §4).

Layer: port L5. Mirrors `tools/fm/vm.c` and `ports/python/fiat/simulate.py`:
runs a bound IR over a machine state with exact 64-bit semantics, depth-first
left-to-right expression evaluation, and `0`/`-1`/`stop`/`track` undefined
modes.
-/

namespace Fiat.Simulate

open Fiat.Meanings

inductive UndefMode where
  | track
  | stop
  | fixed (v : UInt64)
  deriving Repr, BEq

inductive SimError where
  | means (msg : String)
  | fault (msg : String)
  deriving Repr

def fillByte (seed a : UInt64) : UInt8 :=
  let z := a + seed * 0x9E3779B97F4A7C15
  let z := (z ^^^ (z >>> 30)) * 0xBF58476D1CE4E5B9
  let z := (z ^^^ (z >>> 27)) * 0x94D049BB133111EB
  UInt8.ofNat ((z ^^^ (z >>> 31)) &&& 0xFF).toNat

structure Memory where
  seed : Option UInt64 := none
  bytes : Std.HashMap UInt64 (UInt8 × UInt8) := {}

def Memory.getByte (mem : Memory) (a : UInt64) : UInt8 × UInt8 :=
  match mem.bytes.get? a with
  | some p => p
  | none =>
    match mem.seed with
    | none => (0, 0)
    | some s => (fillByte s a, 0)

def Memory.load (mem : Memory) (n a : UInt64) : UInt64 × UInt64 := Id.run do
  let lim := min n.toNat 8
  let mut v : UInt64 := 0
  let mut u : UInt64 := 0
  for k in [:lim] do
    let (x, y) := mem.getByte (a + UInt64.ofNat k)
    let sh := UInt64.ofNat (8 * k)
    v := v ||| (UInt64.ofNat x.toNat <<< sh)
    u := u ||| (UInt64.ofNat y.toNat <<< sh)
  return (v, u)

def Memory.store (mem : Memory) (n a v u : UInt64) : Memory := Id.run do
  let mut b := mem.bytes
  for k in [:n.toNat] do
    let bv : UInt8 := if k < 8 then UInt8.ofNat ((v >>> UInt64.ofNat (8 * k)) &&& 255).toNat else 0
    let bu : UInt8 := if k < 8 then UInt8.ofNat ((u >>> UInt64.ofNat (8 * k)) &&& 255).toNat else 0
    b := b.insert (a + UInt64.ofNat k) (bv, bu)
  return { mem with bytes := b }

structure Machine where
  R : Std.HashMap String (Array (UInt64 × UInt64)) := {}
  S : Std.HashMap String (UInt64 × UInt64) := {}
  mem : Memory := {}

def Machine.init (lib : Lib) (mem : Memory := {}) : Machine := Id.run do
  let mut r : Std.HashMap String (Array (UInt64 × UInt64)) := {}
  for f in lib.fileOrder do
    match lib.files.get? f with
    | some (cnt, _) => r := r.insert f (Array.replicate cnt.toNat (0, 0))
    | none => pure ()
  let mut s : Std.HashMap String (UInt64 × UInt64) := {}
  for nm in lib.scalarOrder do
    s := s.insert nm (0, 0)
  return { R := r, S := s, mem := mem }

structure Result where
  npc : UInt64 × UInt64
  trap : Option String
  stores : Array (UInt64 × UInt64 × UInt64 × UInt64)
  loads : Array (UInt64 × UInt64)

private def isBoolOp (o : String) : Bool :=
  match o with
  | "==" | "!=" | "<" | "<=" | ">" | ">=" | "!"
  | "ult" | "ule" | "fits" | "feq" | "flt" | "fle"
  | "fisnan" | "fissnan" => true
  | _ => false

private def isValidBinOp (o : String) : Bool :=
  match o with
  | "+" | "-" | "*" | "&" | "|" | "^" | "<<" | ">>"
  | "==" | "!=" | "<" | "<=" | ">" | ">=" | "/" | "%" => true
  | _ => false

private def badCompileErr : String := "cannot compile ? (unknown register or state)"

private partial def checkExpr (lib : Lib) (x : Expr) : Except String Unit := do
  match x with
  | .reg f i _ _ _ =>
    match lib.files.get? f with
    | some (cnt, _) => if i >= cnt then throw badCompileErr
    | none => throw badCompileErr
  | .st nm =>
    if !lib.scalars.contains nm then throw badCompileErr
  | .un _ a => checkExpr lib a
  | .bin o a b =>
    checkExpr lib a
    checkExpr lib b
    if !isValidBinOp o then throw badCompileErr
  | .call _ args =>
    if args.size > 8 then throw badCompileErr
    for a in args do
      checkExpr lib a
  | .k _ | .pc | .pcn | .tmp _ | .undef => pure ()
  | _ => throw badCompileErr

partial def checkIr (lib : Lib) (body : Array Stmt) : Except String Unit := do
  for st in body do
    match st with
    | .store n a v =>
      checkExpr lib n
      checkExpr lib a
      checkExpr lib v
    | .ifStmt c th el =>
      checkExpr lib c
      checkIr lib th
      checkIr lib el
    | .wpc e => checkExpr lib e
    | .wtmp _ e => checkExpr lib e
    | .wst nm e =>
      checkExpr lib e
      if !lib.scalars.contains nm then throw badCompileErr
    | .wreg f i _ _ _ e =>
      checkExpr lib e
      match lib.files.get? f with
      | some (cnt, _) => if i >= cnt then throw badCompileErr
      | none => throw badCompileErr
    | .trap _ => pure ()
    | _ => throw badCompileErr

private def ctzNonZero (x : UInt64) : Nat :=
  let lowbit := x &&& ((0 : UInt64) - x)
  Ieee754.bitLength lowbit.toNat - 1

private def wrapUp (u : UInt64) : UInt64 :=
  if u == 0 then 0 else M <<< UInt64.ofNat (ctzNonZero u)

private def sextBits (n : UInt64) (x : UInt64) : UInt64 :=
  if n >= 64 then x
  else
    let m := ((1 : UInt64) <<< n) - 1
    let v := x &&& m
    if (v >>> (n - 1)) != 0 then v - ((1 : UInt64) <<< n) else v

private structure RunState where
  mach : Machine
  tmp : Std.HashMap String (UInt64 × UInt64) := {}
  npc : Option (UInt64 × UInt64) := none
  trap : Option String := none
  stores : Array (UInt64 × UInt64 × UInt64 × UInt64) := #[]
  loads : Array (UInt64 × UInt64) := #[]

private abbrev RunM := StateT RunState (Except SimError)

private def evalUndef (undef : UndefMode) : RunM (UInt64 × UInt64) :=
  match undef with
  | .track => return (0, M)
  | .stop => throw (.fault "an undefined value was used")
  | .fixed v => return (v, 0)

private def readReg (f : String) (i : UInt64) : RunM (UInt64 × UInt64) := do
  let st ← get
  match st.mach.R.get? f with
  | some arr =>
    if i.toNat >= arr.size then throw (.means badCompileErr)
    return arr[i.toNat]!
  | none => throw (.means badCompileErr)

private def evalUn (o : String) (a : UInt64 × UInt64) : UInt64 × UInt64 :=
  let (v, u) := a
  if u == 0 then (unop o v, 0)
  else if o == "~" then ((~~~v) &&& (~~~u), u)
  else if o == "-" then
    let U := wrapUp u
    (((0 : UInt64) - v) &&& (~~~U), U)
  else
    if v != 0 then (0, 0) else (0, 1)

private def evalBin (undef : UndefMode) (o : String) (a b : UInt64 × UInt64) : RunM (UInt64 × UInt64) := do
  let (va, ua) := a
  let (vb, ub) := b
  if ua == 0 && ub == 0 then
    match binop o va vb with
    | .error e => throw (.means e)
    | .ok none => return (← evalUndef undef)
    | .ok (some r) => return (r, 0)
  if o == "&" then
    let u := (ua ||| ub) &&& (~~~((~~~va) &&& (~~~ua))) &&& (~~~((~~~vb) &&& (~~~ub)))
    return (va &&& vb &&& (~~~u), u)
  if o == "|" then
    let u := (ua ||| ub) &&& (~~~(va &&& (~~~ua))) &&& (~~~(vb &&& (~~~ub)))
    return ((va ||| vb) &&& (~~~u), u)
  if o == "^" then
    let u := ua ||| ub
    return ((va ^^^ vb) &&& (~~~u), u)
  if o == "+" || o == "-" || o == "*" then
    let U := wrapUp (ua ||| ub)
    match binop o va vb with
    | .error e => throw (.means e)
    | .ok (some r) => return (r &&& (~~~U), U)
    | .ok none => return (0, U)
  if o == "<<" || o == ">>" then
    if ub != 0 then return (0, M)
    if o == "<<" then
      let u := if vb < 64 then ua <<< vb else 0
      let v := if vb < 64 then (va <<< vb) &&& (~~~u) else 0
      return (v, u)
    else
      let u := sarU64 ua vb.toNat
      let v := sarU64 va vb.toNat &&& (~~~u)
      return (v, u)
  if isBoolOp o then return (0, 1)
  return (0, M)

private def evalCall (undef : UndefMode) (f : String) (args : Array (UInt64 × UInt64))
    : RunM (UInt64 × UInt64) := do
  if f == "load" then
    let (n, un) := args[0]!
    let (a, ua) := args[1]!
    if un != 0 || ua != 0 then
      throw (.fault "an undefined address was used")
    let st ← get
    let (v, u) := st.mach.mem.load n a
    set { st with loads := st.loads.push (n, a) }
    return (v, u)
  if !args.any (fun p => p.2 != 0) then
    let vals := args.map (·.1)
    match call f vals with
    | .error e => throw (.fault s!"{f}: {e}")
    | .ok none => return (← evalUndef undef)
    | .ok (some r) => return (r, 0)
  if (f == "sext" || f == "zext") && args[0]!.2 == 0 then
    let w := args[0]!.1
    let (v, u) := args[1]!
    match call f #[w, v], call f #[w, u] with
    | .ok (some rv), .ok (some ru) => return (rv, ru)
    | .error e, _ => throw (.fault s!"{f}: {e}")
    | _, .error e => throw (.fault s!"{f}: {e}")
    | _, _ => return (0, M)
  if f == "lshr" && args[1]!.2 == 0 then
    let (v, u) := args[0]!
    let n := args[1]!.1
    return (if n < 64 then v >>> n else 0, if n < 64 then u >>> n else 0)
  if isBoolOp f then return (0, 1)
  return (0, M)

private partial def evalExpr (here size : UInt64) (undef : UndefMode) (x : Expr)
    : RunM (UInt64 × UInt64) := do
  match x with
  | .k v => return (v, 0)
  | .pc => return (here, 0)
  | .pcn => return (here + size, 0)
  | .tmp nm =>
    let st ← get
    return st.tmp.getD nm (0, 0)
  | .st nm =>
    let st ← get
    match st.mach.S.get? nm with
    | some p => return p
    | none => throw (.means badCompileErr)
  | .reg f i lo bits _ =>
    let (v, u) ← readReg f i
    if lo == 0 && bits == 64 then return (v, u)
    let mk := ones bits
    return ((v >>> lo) &&& mk, (u >>> lo) &&& mk)
  | .undef => evalUndef undef
  | .un o a => return evalUn o (← evalExpr here size undef a)
  | .bin o a b =>
    let av ← evalExpr here size undef a
    let bv ← evalExpr here size undef b
    evalBin undef o av bv
  | .call f args =>
    let mut evArgs : Array (UInt64 × UInt64) := #[]
    for a in args do
      evArgs := evArgs.push (← evalExpr here size undef a)
    evalCall undef f evArgs
  | _ => throw (.means badCompileErr)

private partial def execBody (lib : Lib) (here size : UInt64) (undef : UndefMode)
    (b : Array Stmt) : RunM Unit := do
  for stmt in b do
    match stmt with
    | .trap why => modify fun st => { st with trap := some why }
    | .store ne ae ve =>
      let (n, un) ← evalExpr here size undef ne
      let (a, ua) ← evalExpr here size undef ae
      let (v, uv) ← evalExpr here size undef ve
      if un != 0 || ua != 0 then
        throw (.fault "an undefined address was used")
      let mk : UInt64 := if n >= 8 then M else ((1 : UInt64) <<< (8 * n)) - 1
      modify fun st => {
        st with
        stores := st.stores.push (n, a, v &&& mk, uv &&& mk)
        mach := { st.mach with mem := st.mach.mem.store n a v uv }
      }
    | .ifStmt c th el =>
      let (v, u) ← evalExpr here size undef c
      if v != 0 then execBody lib here size undef th
      else if u == 0 then execBody lib here size undef el
      else throw (.fault "an undefined condition was used")
    | .wpc e =>
      let val ← evalExpr here size undef e
      modify fun st => { st with npc := some val }
    | .wtmp nm e =>
      let val ← evalExpr here size undef e
      modify fun st => { st with tmp := st.tmp.insert nm val }
    | .wst nm e =>
      let (v, u) ← evalExpr here size undef e
      let st ← get
      match lib.scalars.get? nm with
      | none => throw (.means badCompileErr)
      | some w =>
        if !st.mach.S.contains nm then throw (.means badCompileErr)
        let mk := ones w
        set { st with mach := { st.mach with S := st.mach.S.insert nm (v &&& mk, u &&& mk) } }
    | .wreg f i lo bits mode e =>
      let (v, u) ← evalExpr here size undef e
      let (ov, ou) ← readReg f i
      let (nv, nu) :=
        if lo == 0 && bits == 64 then (v, u)
        else if mode == "zext" then
          let mk := ones bits
          ((v &&& mk) <<< lo, (u &&& mk) <<< lo)
        else if mode == "sext" then
          (sextBits bits v, sextBits bits u)
        else
          let mk := ones bits <<< lo
          ((ov &&& (~~~mk)) ||| ((v <<< lo) &&& mk), (ou &&& (~~~mk)) ||| ((u <<< lo) &&& mk))
      let finalVal := (nv &&& (~~~nu), nu)
      modify fun st =>
        let arr := (st.mach.R.get! f).set! i.toNat finalVal
        { st with mach := { st.mach with R := st.mach.R.insert f arr } }
    | _ => pure ()

def run (lib : Lib) (ir : Array Stmt) (mach : Machine) (here size : UInt64)
    (undef : UndefMode := .track) : Except SimError (Result × Machine) := do
  match checkIr lib ir with
  | .error e => throw (.means e)
  | .ok () => pure ()
  let initSt : RunState := { mach := mach }
  let ((), st) ← (execBody lib here size undef ir).run initSt
  let npc := st.npc.getD (here + size, 0)
  return ({ npc := npc, trap := st.trap, stores := st.stores, loads := st.loads }, st.mach)

-- ============================================================================
-- Formatting & state parsing for the `--meanings` protocol
-- ============================================================================

private def hexDigitChar (d : Nat) : Char :=
  if d < 10 then Char.ofNat ('0'.toNat + d)
  else Char.ofNat ('a'.toNat + d - 10)

def hexStr (v : UInt64) : String := Id.run do
  if v == 0 then return "0x0"
  let mut x := v
  let mut cs : List Char := []
  while x != 0 do
    cs := hexDigitChar (x &&& 0xF).toNat :: cs
    x := x >>> 4
  return "0x" ++ String.ofList cs

def hx (v u : UInt64) : String :=
  if u != 0 then s!"{hexStr v}/{hexStr u}" else hexStr v

partial def parseNum (t0 : String) : Except String UInt64 := do
  let t := t0.trimAscii.toString
  if t.isEmpty then throw s!"invalid number '{t0}'"
  if t.startsWith "-" then
    let v ← parseNum (t.drop 1).toString
    return (0 : UInt64) - v
  if t.startsWith "0x" || t.startsWith "0X" then
    let body := (t.drop 2).toString
    if body.isEmpty then throw s!"invalid hex number '{t0}'"
    let mut v : UInt64 := 0
    for c in body.toList do
      let d ←
        if '0' <= c && c <= '9' then pure (c.toNat - '0'.toNat)
        else if 'a' <= c && c <= 'f' then pure (c.toNat - 'a'.toNat + 10)
        else if 'A' <= c && c <= 'F' then pure (c.toNat - 'A'.toNat + 10)
        else throw s!"invalid hex number '{t0}'"
      v := v * 16 + UInt64.ofNat d
    return v
  else
    let mut v : UInt64 := 0
    for c in t.toList do
      if '0' <= c && c <= '9' then
        v := v * 10 + UInt64.ofNat (c.toNat - '0'.toNat)
      else
        throw s!"invalid decimal number '{t0}'"
    return v

private def splitItems (field : String) : List String :=
  if field.isEmpty || field == "-" then [] else field.splitOn ","

private def splitOnce (s : String) (sep : Char) : Option (String × String) := Id.run do
  let cs := s.toList.toArray
  for i in [:cs.size] do
    if cs[i]! == sep then
      return some (String.ofList (cs.extract 0 i).toList, String.ofList (cs.extract (i + 1) cs.size).toList)
  return none

private def rsplitOnce (s : String) (sep : Char) : Option (String × String) := Id.run do
  let cs := s.toList.toArray
  let mut idx : Option Nat := none
  for i in [:cs.size] do
    if cs[i]! == sep then idx := some i
  match idx with
  | some i => return some (String.ofList (cs.extract 0 i).toList, String.ofList (cs.extract (i + 1) cs.size).toList)
  | none => return none

private def parseHexByte (c1 c2 : Char) : Except String UInt8 := do
  let h (c : Char) : Except String Nat :=
    if '0' <= c && c <= '9' then pure (c.toNat - '0'.toNat)
    else if 'a' <= c && c <= 'f' then pure (c.toNat - 'a'.toNat + 10)
    else if 'A' <= c && c <= 'F' then pure (c.toNat - 'A'.toNat + 10)
    else throw s!"invalid hex byte '{c1}{c2}'"
  let hi ← h c1
  let lo ← h c2
  return UInt8.ofNat (hi * 16 + lo)

def parseState (lib : Lib) (regs scalars mem : String) : Except String Machine := do
  let mut mach := Machine.init lib
  for it in splitItems regs do
    let (fi, vs) ←
      match splitOnce it '=' with
      | some p => pure p
      | none => throw s!"bad register item '{it}'"
    let (f, is) ←
      match rsplitOnce fi ':' with
      | some p => pure p
      | none => throw s!"bad register '{fi}'"
    let idx ← parseNum is
    match mach.R.get? f with
    | none => throw s!"no register {f}:{idx}"
    | some arr =>
      if idx.toNat >= arr.size then throw s!"no register {f}:{idx}"
      let v ← parseNum vs
      mach := { mach with R := mach.R.insert f (arr.set! idx.toNat (v, 0)) }
  for it in splitItems scalars do
    let (nm, vs) ←
      match splitOnce it '=' with
      | some p => pure p
      | none => throw s!"bad scalar item '{it}'"
    match lib.scalars.get? nm with
    | none => throw s!"no scalar {nm}"
    | some w =>
      let v ← parseNum vs
      mach := { mach with S := mach.S.insert nm (v &&& ones w, 0) }
  for it in splitItems mem do
    if it == "zero" then
      mach := { mach with mem := { mach.mem with seed := none } }
    else if it.startsWith "fill:" then
      let s ← parseNum (it.drop 5).toString
      mach := { mach with mem := { mach.mem with seed := some s } }
    else
      let (as, bs) ←
        match splitOnce it ':' with
        | some p => pure p
        | none => throw s!"bad memory item '{it}'"
      let a ← parseNum as
      let bcs := bs.toList.toArray
      let mut bytes := mach.mem.bytes
      for k in [:bcs.size / 2] do
        let byteVal ← parseHexByte bcs[2 * k]! bcs[2 * k + 1]!
        bytes := bytes.insert (a + UInt64.ofNat k) (byteVal, 0)
      mach := { mach with mem := { mach.mem with bytes := bytes } }
  return mach

def answerRun (lib : Lib) (mach0 mach : Machine) (res : Result) : String := Id.run do
  let mut regs : Array String := #[]
  for f in lib.fileOrder do
    let arr := mach.R.get! f
    let arr0 := mach0.R.get! f
    for i in [:arr.size] do
      if arr[i]! != arr0[i]! then
        let (v, u) := arr[i]!
        regs := regs.push s!"{f}:{i}={hx v u}"
  let mut sts : Array String := #[]
  for nm in lib.scalarOrder do
    let cur := mach.S.get! nm
    let orig := mach0.S.get! nm
    if cur != orig then
      sts := sts.push s!"{nm}={hx cur.1 cur.2}"
  let stores := res.stores.map fun (n, a, v, u) => s!"{n}@{hexStr a}={hx v u}"
  let loads := res.loads.map fun (n, a) => s!"{n}@{hexStr a}"
  let joinOrDash (xs : Array String) : String :=
    if xs.isEmpty then "-" else String.intercalate "," xs.toList
  let trapStr := res.trap.getD "-"
  return String.intercalate "\t" [
    "OK",
    hx res.npc.1 res.npc.2,
    trapStr,
    joinOrDash regs,
    joinOrDash sts,
    joinOrDash stores,
    joinOrDash loads
  ]

end Fiat.Simulate
