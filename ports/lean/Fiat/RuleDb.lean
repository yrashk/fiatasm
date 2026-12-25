import Std.Data.HashMap
import Fiat.World
import Fiat.Engine
import Fiat.Settle
import Fiat.Model
import Fiat.Sha256
import Fiat.Query

/-!
Rule database (`docs/RULEDB.md`): a library's model plus the encoding forms learned from its
rules, mirroring `ports/rust/src/ruledb.rs` and `ports/python/fiat/ruledb.py`.

Layer: port L3, over the engine (L2), the model dump (L1) and the query trace. A form is
one way a rule encodes: the rules and arms that ran (its path), the bytes of a base
statement, and per operand the bits it moves when one bit of the operand flips (columns).
Everything is learned by assembling probes: LIB.fi's text with `org AT` and one statement
appended as new last lines, each its own build, so no probe sees another's ghosts or errors.

Invariants: the output is a function of LIB.fi alone, never of `FIAT_JOBS`, thread timing,
hash order or addresses. Registers are sorted by value (unsigned), then name (bytewise);
operands are learned in pattern order, bits from 0 up; forms of a generation are added in
`(parent form, probe)` order, the first seed of each path winning, at most `maxForms` per rule.
-/

namespace Fiat.RuleDb

private def version : ByteArray := "fiat-ruledb 2".toUTF8
/-- Where probes sit; the second tells pc-relative forms. -/
private def AT  : Int64 := 0x10000
private def AT2 : Int64 := 0x11000
/-- Where relative forms are checked again: not page aligned. -/
private def AT3 : Int64 := 0x12344
/-- Number operands at base: the first the library accepts. -/
private def SEEDS : Array Int64 := #[0, 1, 2, 4, 8]
/-- Forms learned per rule. -/
private def maxForms : Nat := 32
/-- Bits of a number operand probed per step. -/
private def BITS : Nat := 8

/-- A 64-bit value as a Fiat number: hex, negative with a minus (2^63 stays positive). -/
private def num (v : Int64) : ByteArray :=
  let u := v.toUInt64
  if (u >>> 63) == 1 && u != ((1 : UInt64) <<< 63) then
    ("-0x" ++ Query.u64Hex (0 - u)).toUTF8
  else
    ("0x" ++ Query.u64Hex u).toUTF8

private def hexb (b : ByteArray) : ByteArray := Id.run do
  if b.isEmpty then return "-".toUTF8
  let mut s := ""
  for i in [:b.size] do
    s := s ++ Sha256.hexByte (b.get! i)
  return s.toUTF8

private def xorBytes (a b : ByteArray) : ByteArray := Id.run do
  let n := min a.size b.size
  let mut o := ByteArray.emptyWithCapacity n
  for i in [:n] do
    o := o.push (a.get! i ^^^ b.get! i)
  return o

private def latin1 (b : ByteArray) : String := Id.run do
  let mut cs : List Char := []
  for i in [:b.size] do
    cs := Char.ofNat (b.get! (b.size - 1 - i)).toNat :: cs
  return String.ofList cs

private def joinSpace (parts : Array ByteArray) : ByteArray := Id.run do
  let mut o := ByteArray.empty
  for i in [:parts.size] do
    if i > 0 then o := o.push 32
    o := o ++ parts[i]!
  return o

private def popcount64 (x0 : UInt64) : Nat := Id.run do
  let mut x := x0
  let mut c : Nat := 0
  while x != 0 do
    x := x &&& (x - 1)
    c := c + 1
  return c

private def ctz64 (x0 : UInt64) : Nat := Id.run do
  let mut x := x0
  let mut i : Nat := 0
  while i < 64 && (x &&& 1) == 0 do
    x := x >>> 1
    i := i + 1
  return i

/-- A rule's place, comparable across builds: each probe parses afresh, so rules match by place. -/
private abbrev Place := Option ByteArray × Int64

private def placeOf (loc : Where) : Place :=
  (loc.file, loc.line)

/-- What one probe built: its bytes, the library rule at the root of its path (if any),
    and the path's text (`RULE-ID ARM / shape SHAPE-ID / ...`). -/
private structure Got where
  bytes : ByteArray
  root  : Option Nat
  sig   : String
  deriving Inhabited

private abbrev Answer := Option Got

/-- What every probe needs, shared across worker tasks. -/
private structure Shared where
  path : ByteArray
  text : ByteArray
  /-- The statement's line: one past the `org` line. -/
  line : Int64
  /-- Library rules by place (the last rule at a place wins) and their identities. -/
  atMap : Std.HashMap Place Nat
  ids   : Array String

namespace Shared

/-- The frames of a probe in preorder: `RULE-ID ARM` or `shape SHAPE-ID`. -/
private partial def pathOf
    (sh : Shared)
    (w : World)
    (tr : Trace)
    (fi : Nat)
    (root0 : Option Nat)
    (out0 : Array String)
    : Option Nat × Array String := Id.run do
  let fr := tr.frames[fi]!
  let mut root := root0
  let mut out := out0
  match fr.step, fr.rule with
  | .shape s _, _ =>
    out := out.push s!"shape {latin1 (Model.shapeKey w s)}"
  | .stmt _, some (r, arm) =>
    let mine := sh.atMap[placeOf w.rules[r.idx]!.loc]?
    if out.isEmpty then
      root := mine
    let id :=
      match mine with
      | some i => sh.ids[i]!
      | none   => Model.ruleId w r
    out := out.push s!"{id} {arm}"
  | .stmt _, none => pure ()
  for k in fr.kids do
    let (root', out') := pathOf sh w tr k root out
    root := root'
    out := out'
  return (root, out)

/-- Assemble `stmt` alone after the library at `org`: `none` when the build has diagnostics
    or no top-level statement at the probe's line. -/
def one (sh : Shared) (stmt : ByteArray) (org : Int64) : IO Answer := do
  let text := sh.text ++ "org ".toUTF8 ++ num org ++ "\n".toUTF8 ++ stmt ++ "\n".toUTF8
  let wrappedRead : Reader := fun p => do
    if p == sh.path then return some text
    else readFile p
  match ← parseProgram sh.path #[] #[] (some wrappedRead) with
  | .error _ => return none
  | .ok p =>
    let w0 := { p.world with trace := some {} }
    match ← settleProgram w0 p.top p.lastover with
    | .error _ => return none
    | .ok (image, w1) =>
      match w1.trace with
      | none => return none
      | some tr =>
        let mut found : Option Nat := none
        for f in tr.roots do
          match tr.frames[f]!.place with
          | some pl =>
            if pl.line == sh.line && pl.file == some sh.path then
              found := some f
              break
          | none => pure ()
        match found with
        | none => return none
        | some f =>
          let (root, sigParts) := sh.pathOf w1 tr f none #[]
          let fr := tr.frames[f]!
          let bytes := image.extract fr.out0 fr.out1
          let sig := String.intercalate " / " sigParts.toList
          return some { bytes := bytes, root := root, sig := sig }

end Shared

/-- The library run alone: its world, register classes, learnable rules and probe memo. -/
private structure Lib where
  w          : World
  top        : Array NodeId
  over       : Array NodeId
  /-- Class names in bytewise sorted order. -/
  classNames : Array ByteArray
  /-- Register classes by name: `(value, name)` sorted by unsigned value then name. -/
  classes    : Std.HashMap ByteArray (Array (Int64 × ByteArray))
  /-- Live rules in model order. -/
  rules      : Array RuleId
  shared     : Shared
  memo       : Std.HashMap (ByteArray × Int64) Answer
  jobs       : Nat

namespace Lib

def create (path : ByteArray) : IO (Except Error Lib) := do
  let some text0 ← readFile path
    | return .error (Error.mkFatal {} ("cannot read ".toUTF8 ++ path))
  let text :=
    if text0.size > 0 && text0.get! (text0.size - 1) != 10 then text0.push 10 else text0
  let mut lineCount : Int64 := 0
  for i in [:text.size] do
    if text.get! i == 10 then
      lineCount := lineCount + 1
  let first := lineCount + 1
  match ← parseProgram path #[] #[] none with
  | .error e => return .error e
  | .ok p =>
    match ← settleProgram p.world p.top p.lastover with
    | .error e => return .error e
    | .ok (_, w) =>
      let mut classes : Std.HashMap ByteArray (Array (Int64 × ByteArray)) :=
        Std.HashMap.emptyWithCapacity 16
      let mut classNames : Array ByteArray := #[]
      for s in w.syms do
        match s.val with
        | .int iv =>
          match iv.cls, iv.pos with
          | some c, false =>
            let cname := w.nameOf c
            let cur ←
              match classes[cname]? with
              | some arr => pure arr
              | none =>
                classNames := classNames.push cname
                pure #[]
            classes := classes.insert cname (cur.push (iv.v, s.name))
          | _, _ => pure ()
        | _ => pure ()
      classNames := classNames.qsort fun a b => bytesCompare a b == .lt
      for cname in classNames do
        let arr := classes[cname]!.qsort fun a b =>
          if a.1.toUInt64 != b.1.toUInt64 then a.1.toUInt64 < b.1.toUInt64
          else bytesCompare a.2 b.2 == .lt
        classes := classes.insert cname arr
      let mut live : Array Bool := Array.replicate w.rules.size false
      for hIdx in [:w.syms.size] do
        let h : SymId := ⟨hIdx⟩
        let mut r := firstRule w h
        while true do
          match r with
          | none => break
          | some x =>
            live := live.set! x.idx true
            r := belowRule w x h
      let ns := Query.walk w p.over (Query.walk w p.top #[])
      let mut rules : Array RuleId := #[]
      for n in ns do
        match w.nodes[n.idx]!.kind with
        | .rule r =>
          if live[r.idx]! then
            rules := rules.push r
        | _ => pure ()
      let mut atMap : Std.HashMap Place Nat := Std.HashMap.emptyWithCapacity rules.size
      let mut ids : Array String := Array.mkEmpty rules.size
      for i in [:rules.size] do
        let r := rules[i]!
        atMap := atMap.insert (placeOf w.rules[r.idx]!.loc) i
        ids := ids.push (Model.ruleId w r)
      let shared : Shared := {
        path := path, text := text, line := first + 1, atMap := atMap, ids := ids
      }
      let jobs ← do
        match ← IO.getEnv "FIAT_JOBS" with
        | some s =>
          match s.toNat? with
          | some j => pure (if j > 0 then j else 4)
          | none => pure 4
        | none => pure 4
      return .ok {
        w := w, top := p.top, over := p.over,
        classNames := classNames, classes := classes,
        rules := rules, shared := shared,
        memo := Std.HashMap.emptyWithCapacity 256,
        jobs := jobs
      }

/-- Answer each `(statement, org)` as its own build, in order. New probes may run in parallel;
    answers land by index and never depend on scheduling. -/
def run (lib : Lib) (probes : Array (ByteArray × Int64)) : IO (Array Answer × Lib) := do
  let mut todo : Array (ByteArray × Int64) := #[]
  let mut queued : Std.HashMap (ByteArray × Int64) Unit := Std.HashMap.emptyWithCapacity probes.size
  for p in probes do
    if !lib.memo.contains p && !queued.contains p then
      queued := queued.insert p ()
      todo := todo.push p
  let mut memo := lib.memo
  if !todo.isEmpty then
    let nWorkers := min lib.jobs todo.size
    let sh := lib.shared
    if nWorkers <= 1 then
      for p in todo do
        let a ← sh.one p.1 p.2
        memo := memo.insert p a
    else
      let mut tasks : Array (Task (Except IO.Error (Array ((ByteArray × Int64) × Answer)))) :=
        Array.mkEmpty nWorkers
      for wIdx in [:nWorkers] do
        let task ← IO.asTask do
          let mut localRes : Array ((ByteArray × Int64) × Answer) := #[]
          let mut i := wIdx
          while i < todo.size do
            let p := todo[i]!
            let a ← sh.one p.1 p.2
            localRes := localRes.push (p, a)
            i := i + nWorkers
          return localRes
        tasks := tasks.push task
      for task in tasks do
        let res ← IO.wait task
        match res with
        | .ok pairs =>
          for (p, a) in pairs do
            memo := memo.insert p a
        | .error e => throw e
  let mut answers : Array Answer := Array.mkEmpty probes.size
  for p in probes do
    answers := answers.push (memo[p]!.bind some)
  return (answers, { lib with memo := memo })

@[inline] def rid (lib : Lib) (r : Nat) : String :=
  lib.shared.ids[r]!

/-- The first register of class `cls` with value `v`. -/
def reg (lib : Lib) (cls : ByteArray) (v : Int64) : ByteArray := Id.run do
  for x in lib.classes[cls]! do
    if x.1 == v then return x.2
  return ByteArray.empty

def order (lib : Lib) (cls : ByteArray) (n : ByteArray) : Nat := Id.run do
  let arr := lib.classes[cls]!
  for i in [:arr.size] do
    if arr[i]!.2 == n then return i
  return 0

end Lib

/-- One operand of a rule's pattern: a register of class `cls`, or a number. -/
private structure OpSpec where
  name : ByteArray
  pos  : Nat
  cls  : Option ByteArray
  deriving Inhabited

/-- Bit columns for one operand, indexed by bit `0..63`. -/
private abbrev Cols := Array (Option ByteArray)

private def emptyCols : Cols := Array.replicate 64 none

private def colsMask (cols : Cols) : UInt64 := Id.run do
  let mut m : UInt64 := 0
  for i in [:64] do
    if cols[i]!.isSome then
      m := m ||| ((1 : UInt64) <<< i.toUInt64)
  return m

private def colsLowest? (cols : Cols) : Option Nat := Id.run do
  for i in [:64] do
    if cols[i]!.isSome then return some i
  return none

private def colsHighest? (cols : Cols) : Option Nat := Id.run do
  let mut i : Nat := 64
  while i > 0 do
    i := i - 1
    if cols[i]!.isSome then return some i
  return none

/-- Base bytes with the columns of the set bits of `d`; `none` when a bit has no column. -/
private def pred (bytes : ByteArray) (cols : Cols) (d : UInt64) : Option ByteArray := Id.run do
  let mut out := bytes
  for i in [:64] do
    if ((d >>> i.toUInt64) &&& 1) == 1 then
      match cols[i]! with
      | some col => out := xorBytes out col
      | none => return none
  return some out

private structure Form where
  rule   : Nat
  k      : Nat
  sig    : String
  base   : Array Int64
  bytes  : ByteArray
  pc     : Bool := false
  cols   : Array Cols := #[]
  regs   : Array (Array ByteArray) := #[]
  neg    : Array (Option Int64) := #[]
  sign   : Array (Option ByteArray) := #[]
  linear : Bool := true
  ops    : Array OpSpec
  /-- The relative operand (`none` when not relative), its bias K and base offset: `base - (AT + K)`. -/
  rel    : Option Nat := none
  bias   : Int64 := 0
  off    : Int64 := 0
  deriving Inhabited

namespace Form

/-- Operand `j`'s base in the space it is learned in: the offset for the relative operand. -/
@[inline] def b0 (f : Form) (j : Nat) : Int64 :=
  if f.rel == some j then f.off else f.base[j]!

/-- The value operand `j` takes for `x` in its learned space, in a statement at `atPos`. -/
@[inline] def atVal (f : Form) (j : Nat) (x atPos : Int64) : Int64 :=
  if f.rel == some j then atPos + f.bias + x else x

end Form

private inductive Kind where
  | pc
  | shift
  | reg
  | bit
  | neg
  deriving BEq, Inhabited

private structure Plan where
  kind  : Kind
  j     : Nat
  x     : Int64
  vals  : Array Int64
  atPos : Int64
  deriving Inhabited

private structure Hit where
  kind  : Kind
  j     : Nat
  x     : Int64
  bytes : ByteArray
  deriving Inhabited

private structure Seed where
  parent : Nat
  seq    : Nat
  rule   : Nat
  ops    : Array OpSpec
  vals   : Array Int64
  got    : Got
  deriving Inhabited

private inductive Phase where
  | steps
  | rebase
  | full (want : ByteArray)
  | done
  deriving Inhabited

private structure Stepper where
  f      : Nat
  n      : Nat
  seq    : Nat := 0
  hits   : Array Hit := #[]
  bitLo  : Array (Option Nat)
  negLo  : Array (Option Nat)
  seen   : Array Bool
  plan   : Array Plan := #[]
  first  : Bool := true
  phase  : Phase := .steps
  moved  : Option Nat := none
  obase  : Array Int64
  obytes : ByteArray
  deriving Inhabited

/-- The bias to try after `k` for a form of `nb` bytes, or `none`: `0`, `nb`, then
    `1 .. nb-1` by their lowest set bit, highest first (`4, 2, 6, 1, 3, 5, 7` for 8 bytes). -/
private def nextBias (k nb : Int64) : Option Int64 := Id.run do
  if k == 0 then
    return if nb != 0 then some nb else none
  let mut after := k == nb
  let mut low : Int64 := 1
  while low * 2 < nb do
    low := low * 2
  while low != 0 do
    let mut c := low
    while c < nb do
      if after then return some c
      if c == k then after := true
      c := c + 2 * low
    low := (low.toUInt64 >>> 1).toInt64
  return none

@[inline] private def putVal (base : Array Int64) (j : Nat) (v : Int64) : Array Int64 :=
  base.set! j v

private structure Learner where
  lib   : Lib
  forms : Array Form := #[]
  known : Std.HashMap Nat (Array String) := Std.HashMap.emptyWithCapacity 64

namespace Learner

/-- The operands of rule `r`, or `none` when it cannot be learned (a gap, or a class without registers). -/
def opsOf (l : Learner) (r : RuleId) : Option (Array OpSpec) := Id.run do
  let w := l.lib.w
  let pat := w.rules[r.idx]!.pat
  let mut o : Array OpSpec := #[]
  for i in [:pat.size] do
    match pat[i]! with
    | .cap name cls =>
      if w.many name then return none
      let c := cls.map fun k => w.nameOf k
      if let some cn := c then
        if !l.lib.classes.contains cn then return none
      o := o.push { name := w.nameOf name, pos := i, cls := c }
    | .lit _ => pure ()
  return some o

/-- The statement rule `r` matches with operand values `vals`: registers by name, numbers as numbers. -/
def stmtText (l : Learner) (r : Nat) (ops : Array OpSpec) (vals : Array Int64) : ByteArray := Id.run do
  let w := l.lib.w
  let pat := w.rules[l.lib.rules[r]!.idx]!.pat
  let mut out : Array ByteArray := Array.mkEmpty pat.size
  for i in [:pat.size] do
    let mut matchedOp : Option Nat := none
    for j in [:ops.size] do
      if ops[j]!.pos == i then
        matchedOp := some j
        break
    match matchedOp with
    | some j =>
      match ops[j]!.cls with
      | some c => out := out.push (l.lib.reg c vals[j]!)
      | none   => out := out.push (num vals[j]!)
    | none =>
      match pat[i]! with
      | .lit (Tok.id s _) => out := out.push (w.nameOf s)
      | .lit t            => out := out.push (Model.renderTok w t)
      | .cap _ _          => pure ()
  return joinSpace out

def addForm
    (l : Learner)
    (r : Nat)
    (ops : Array OpSpec)
    (v : Array Int64)
    (got : Got)
    (gen : Array Nat)
    : Learner × Array Nat :=
  let formsForR := l.known[r]?.getD #[]
  if formsForR.contains got.sig || formsForR.size >= maxForms then
    (l, gen)
  else
    let k := formsForR.size
    let known := l.known.insert r (formsForR.push got.sig)
    let form : Form := {
      rule := r, k := k, sig := got.sig, base := v, bytes := got.bytes, ops := ops
    }
    let idx := l.forms.size
    ({ l with forms := l.forms.push form, known := known }, gen.push idx)

/-- Learning from scratch: no hits, every window at bit 0, and every other register of each register operand. -/
def restart (l : Learner) (s : Stepper) : Stepper := Id.run do
  let f := l.forms[s.f]!
  let nOps := f.ops.size
  let mut plan := s.plan
  let mut bitLo : Array (Option Nat) := Array.replicate nOps none
  let mut seen : Array Bool := Array.replicate nOps false
  for j in [:nOps] do
    match f.ops[j]!.cls with
    | some c =>
      for pair in l.lib.classes[c]! do
        if pair.1 != f.base[j]! then
          plan := plan.push { kind := .reg, j := j, x := pair.1, vals := putVal f.base j pair.1, atPos := AT }
    | none =>
      bitLo := bitLo.set! j (some 0)
      seen := seen.set! j false
  return {
    s with
    hits := #[],
    bitLo := bitLo,
    negLo := bitLo,
    seen := seen,
    plan := plan,
    phase := .steps
  }

/-- Step 1's plan: the base at AT2, the moved bases (each number operand plus AT2 - AT, at AT2),
    then learning from scratch. -/
def startStepper (l : Learner) (fi n : Nat) : Stepper := Id.run do
  let f := l.forms[fi]!
  let mut plan : Array Plan := #[{ kind := .pc, j := 0, x := 0, vals := f.base, atPos := AT2 }]
  for j in [:f.ops.size] do
    if f.ops[j]!.cls.isNone then
      plan := plan.push {
        kind := .shift, j := j, x := 0,
        vals := putVal f.base j (f.base[j]! + (AT2 - AT)),
        atPos := AT2
      }
  let s0 : Stepper := {
    f := fi, n := n,
    bitLo := Array.replicate f.ops.size none,
    negLo := Array.replicate f.ops.size none,
    seen := Array.replicate f.ops.size false,
    plan := plan,
    first := true,
    phase := .steps,
    moved := none,
    obase := f.base,
    obytes := f.bytes
  }
  return l.restart s0

/-- The first moved operand made relative with bias `k`, from the base as found: probe its base offset 0. -/
def relearn (l : Learner) (s : Stepper) (k : Int64) : Learner × Stepper :=
  let relJ := s.moved.getD 0
  let f0 := l.forms[s.f]!
  let f1 : Form := {
    f0 with
    base := s.obase,
    bytes := s.obytes,
    rel := some relJ,
    bias := k,
    cols := #[],
    regs := #[],
    neg := #[],
    sign := #[]
  }
  let p : Plan := {
    kind := .pc, j := relJ, x := 0,
    vals := putVal f1.base relJ (AT + k),
    atPos := AT
  }
  ({ l with forms := l.forms.set! s.f f1 }, { s with plan := s.plan.push p, phase := .rebase })

/-- Every operand set as far as the form allows, and the bytes the form predicts for it. -/
def fullPred (l : Learner) (f : Form) : Array Int64 × ByteArray := Id.run do
  let mut v := f.base
  let mut want := f.bytes
  for j in [:f.ops.size] do
    let base := f.b0 j
    let x : Int64 ←
      match f.ops[j]!.cls with
      | some c =>
        let cl := l.lib.classes[c]!
        let mut best : Option Int64 := none
        for regName in f.regs[j]! do
          let y := cl[l.lib.order c regName]!.1
          let yPop := popcount64 (y ^^^ base).toUInt64
          let better :=
            match best with
            | none => true
            | some b =>
              let bPop := popcount64 (b ^^^ base).toUInt64
              if yPop != bPop then yPop > bPop
              else y.toUInt64 < b.toUInt64
          if better then
            best := some y
        pure (best.getD base)
      | none =>
        pure (base.toUInt64 ^^^ colsMask f.cols[j]!).toInt64
    let p := (pred f.bytes f.cols[j]! (x ^^^ base).toUInt64).getD f.bytes
    want := xorBytes want (xorBytes p f.bytes)
    v := v.set! j (f.atVal j x AT)
  return (v, want)

/-- The probes of a stepper's current step: the next bit and negative windows join its plan. -/
def askStepper (l : Learner) (s : Stepper) : Stepper × Array (ByteArray × Int64) := Id.run do
  let f := l.forms[s.f]!
  match s.phase with
  | .steps =>
    let mut plan := s.plan
    for j in [:s.bitLo.size] do
      if let some lo := s.bitLo[j]! then
        let hi := min (lo + BITS) 64
        for b in [lo:hi] do
          let v := f.atVal j ((f.b0 j).toUInt64 ^^^ ((1 : UInt64) <<< b.toUInt64)).toInt64 AT
          plan := plan.push { kind := .bit, j := j, x := Int64.ofNat b, vals := putVal f.base j v, atPos := AT }
    for j in [:s.negLo.size] do
      if let some lo := s.negLo[j]! then
        let hi := min (lo + BITS) 64
        for b in [lo:hi] do
          let v := f.atVal j (0 - ((1 : UInt64) <<< b.toUInt64)).toInt64 AT
          plan := plan.push { kind := .neg, j := j, x := Int64.ofNat b, vals := putVal f.base j v, atPos := AT }
    let mut probes : Array (ByteArray × Int64) := Array.mkEmpty plan.size
    for p in plan do
      probes := probes.push (l.stmtText f.rule f.ops p.vals, p.atPos)
    return ({ s with plan := plan }, probes)
  | .rebase =>
    let mut probes : Array (ByteArray × Int64) := Array.mkEmpty s.plan.size
    for p in s.plan do
      probes := probes.push (l.stmtText f.rule f.ops p.vals, p.atPos)
    return (s, probes)
  | .full _ =>
    let (v, _) := l.fullPred f
    let mut out : Array (ByteArray × Int64) := #[(l.stmtText f.rule f.ops v, AT)]
    match f.rel with
    | some j =>
      let x := f.atVal j ((f.b0 j).toUInt64 ^^^ colsMask f.cols[j]!).toInt64 AT3
      out := out.push (l.stmtText f.rule f.ops (putVal v j x), AT3)
    | none =>
      out := out.push (l.stmtText f.rule f.ops v, (~~~AT.toUInt64).toInt64)
    return (s, out)
  | .done =>
    return (s, #[])

/-- Columns, registers and negative ranges of a form from the probes that kept its path. -/
def fitForm (l : Learner) (fi : Nat) (hits : Array Hit) : Learner := Id.run do
  let lib := l.lib
  let f := l.forms[fi]!
  let mut colsAll : Array Cols := Array.mkEmpty f.ops.size
  let mut regsAll : Array (Array ByteArray) := Array.mkEmpty f.ops.size
  let mut negAll  : Array (Option Int64) := Array.mkEmpty f.ops.size
  let mut signAll : Array (Option ByteArray) := Array.mkEmpty f.ops.size
  for j in [:f.ops.size] do
    let o := f.ops[j]!
    let mine := hits.filter fun h => h.j == j
    let mut cols := emptyCols
    let base := f.base[j]!
    match o.cls with
    | some c =>
      for h in mine do
        let d : UInt64 := (h.x ^^^ base).toUInt64
        if d != 0 && (d &&& (d - 1)) == 0 then
          let i := ctz64 d
          if cols[i]!.isNone then
            cols := cols.set! i (some (xorBytes h.bytes f.bytes))
      let mut ok : Array ByteArray := #[lib.reg c base]
      for h in mine do
        if pred f.bytes cols (h.x ^^^ base).toUInt64 == some h.bytes then
          ok := ok.push (lib.reg c h.x)
      ok := ok.qsort fun a b => lib.order c a < lib.order c b
      let mut dedup : Array ByteArray := Array.mkEmpty ok.size
      for x in ok do
        if dedup.isEmpty || dedup.back! != x then
          dedup := dedup.push x
      colsAll := colsAll.push cols
      regsAll := regsAll.push dedup
      negAll  := negAll.push none
      signAll := signAll.push none
    | none =>
      let mut negs : Cols := emptyCols
      for h in mine do
        if h.kind == .bit then
          cols := cols.set! h.x.toUInt64.toNat (some (xorBytes h.bytes f.bytes))
        else if h.kind == .neg then
          negs := negs.set! h.x.toUInt64.toNat (some h.bytes)
      let m := colsMask cols
      let bj := (f.b0 j).toUInt64
      let g : UInt64 :=
        match colsHighest? cols with
        | some t => (((1 : UInt64) <<< t.toUInt64) - 1) &&& (~~~m)
        | none   => 0
      let lo := (colsLowest? cols).getD 0
      let mut sign : Option ByteArray := none
      let mut low  : Option Int64 := none
      let p := pred f.bytes cols (((0 - ((1 : UInt64) <<< lo.toUInt64)) ^^^ bj) &&& m)
      match negs[lo]!, p with
      | some n0, some pBytes =>
        let sg := xorBytes pBytes n0
        for b in [lo:64] do
          match negs[b]! with
          | none => break
          | some nb =>
            let v : UInt64 := 0 - ((1 : UInt64) <<< b.toUInt64)
            if ((v ^^^ bj) &&& g) != 0 then break
            match pred f.bytes cols ((v ^^^ bj) &&& m) with
            | some q =>
              if xorBytes q sg == nb then
                low := some v.toInt64
              else
                break
            | none => break
        sign := some sg
      | _, _ => pure ()
      colsAll := colsAll.push cols
      regsAll := regsAll.push #[]
      negAll  := negAll.push low
      signAll := signAll.push (if low.isSome then sign else none)
  let f' : Form := { f with cols := colsAll, regs := regsAll, neg := negAll, sign := signAll }
  return { l with forms := l.forms.set! fi f' }

/-- Take a step's answers; returns `(continue?, learner', stepper', seedsOf')`. -/
def answerStepper
    (l : Learner)
    (s : Stepper)
    (res : Array Answer)
    (seedsOf0 : Array Seed)
    : Bool × Learner × Stepper × Array Seed := Id.run do
  match s.phase with
  | .full want =>
    let f0 := l.forms[s.f]!
    let mut linear := res.all fun g =>
      match g with
      | some g => g.bytes == want && g.sig == f0.sig
      | none   => false
    let mut seenBytes : ByteArray := ByteArray.mk (Array.replicate f0.bytes.size 0)
    for cols in f0.cols do
      for bit in [:64] do
        if let some col := cols[bit]! then
          for i in [:min seenBytes.size col.size] do
            let u := seenBytes.get! i
            let b := col.get! i
            if (u &&& b) != 0 then
              linear := false
            seenBytes := seenBytes.set! i (u ||| b)
    let f1 := { f0 with linear := linear }
    let l1 := { l with forms := l.forms.set! s.f f1 }
    let nextK :=
      if linear || f1.rel.isNone then none
      else nextBias f1.bias (Int64.ofNat f1.bytes.size)
    match nextK with
    | none =>
      return (false, l1, { s with phase := .done }, seedsOf0)
    | some k =>
      let (l2, s2) := l1.relearn s k
      return (true, l2, s2, seedsOf0)
  | .rebase =>
    let f0 := l.forms[s.f]!
    let mut f1 := f0
    if let some g := res[0]?.join then
      if g.bytes.size == f0.bytes.size && g.sig == f0.sig then
        f1 := { f1 with base := putVal f1.base (f1.rel.getD 0) (AT + f1.bias), bytes := g.bytes }
    let relJ := f1.rel.getD 0
    f1 := { f1 with off := f1.base[relJ]! - AT - f1.bias }
    let l1 := { l with forms := l.forms.set! s.f f1 }
    let s1 := l1.restart { s with plan := #[] }
    return (true, l1, s1, seedsOf0)
  | .done =>
    return (false, l, s, seedsOf0)
  | .steps =>
    let mut f := l.forms[s.f]!
    let nOps := f.ops.size
    let mut winBit : Array (Array (Int64 × Bool)) := Array.replicate nOps #[]
    let mut winNeg : Array (Array (Int64 × Bool)) := Array.replicate nOps #[]
    let mut hits := s.hits
    let mut seq := s.seq
    let mut moved := s.moved
    let mut seedsOf := seedsOf0
    for idx in [:s.plan.size] do
      let p := s.plan[idx]!
      let got := res[idx]!
      let keySeq := seq
      seq := seq + 1
      if p.kind == .pc then
        let kept :=
          match got with
          | some g => g.bytes == f.bytes && g.sig == f.sig
          | none   => false
        f := { f with pc := !kept }
      else if p.kind == .shift then
        if moved.isNone then
          match got with
          | some g =>
            if g.bytes == f.bytes && g.sig == f.sig then
              moved := some p.j
          | none => pure ()
      else
        let ok :=
          match got with
          | some g => if g.root == some f.rule then some g else none
          | none   => none
        let same :=
          match ok with
          | some g => g.bytes.size == f.bytes.size && g.sig == f.sig
          | none   => false
        match ok with
        | some g =>
          if same then
            hits := hits.push { kind := p.kind, j := p.j, x := p.x, bytes := g.bytes }
          else
            seedsOf := seedsOf.push {
              parent := s.n, seq := keySeq, rule := f.rule, ops := f.ops, vals := p.vals, got := g
            }
        | none => pure ()
        if p.kind == .bit then
          winBit := winBit.set! p.j (winBit[p.j]!.push (p.x, same))
        else if p.kind == .neg then
          winNeg := winNeg.set! p.j (winNeg[p.j]!.push (p.x, same))
    let l1 := { l with forms := l.forms.set! s.f f }
    let s1 : Stepper := { s with hits := hits, seq := seq, moved := moved, plan := #[] }
    if s1.first && f.pc then
      let s2 := { s1 with first := false }
      if s2.moved.isNone then
        return (false, l1, { s2 with phase := .done }, seedsOf)
      let (l2, s3) := l1.relearn s2 0
      return (true, l2, s3, seedsOf)
    let mut bitLo := s1.bitLo
    let mut negLo := s1.negLo
    let mut seen := s1.seen
    for j in [:nOps] do
      if let some lo := bitLo[j]! then
        let w := winBit[j]!
        let any := w.any fun pair => pair.2
        if any then
          seen := seen.set! j true
        if (seen[j]! && !any) || lo + BITS >= 64 then
          bitLo := bitLo.set! j none
        else
          bitLo := bitLo.set! j (some (lo + BITS))
    for j in [:nOps] do
      if let some lo := negLo[j]! then
        let mut lowOpt : Option Int64 := none
        for h in hits do
          if h.kind == .bit && h.j == j then
            match lowOpt with
            | none => lowOpt := some h.x
            | some cur => if h.x < cur then lowOpt := some h.x
        let low := lowOpt.getD 0
        let w := winNeg[j]!
        let allOk := w.all fun pair => pair.1 < low || pair.2
        if !allOk || lo + BITS >= 64 then
          negLo := negLo.set! j none
        else
          negLo := negLo.set! j (some (lo + BITS))
    let s2 := { s1 with first := false, bitLo := bitLo, negLo := negLo, seen := seen }
    let hasMore := bitLo.any Option.isSome || negLo.any Option.isSome
    if hasMore then
      return (true, l1, s2, seedsOf)
    let l2 := l1.fitForm s2.f s2.hits
    let (_, want) := l2.fullPred l2.forms[s2.f]!
    return (true, l2, { s2 with phase := .full want }, seedsOf)

def learn (l0 : Learner) : IO Learner := do
  let mut l := l0
  let mut todo : Array (Nat × Array OpSpec × Array (Array Int64)) := #[]
  for r in [:l.lib.rules.size] do
    if let some ops := l.opsOf l.lib.rules[r]! then
      let mut seeds : Array (Array Int64) := Array.mkEmpty SEEDS.size
      for s in SEEDS do
        let vals := ops.map fun o =>
          match o.cls with
          | some c => l.lib.classes[c]![0]!.1
          | none   => s
        seeds := seeds.push vals
      todo := todo.push (r, ops, seeds)
  let mut probes : Array (ByteArray × Int64) := #[]
  for (r, ops, seeds) in todo do
    for v in seeds do
      probes := probes.push (l.stmtText r ops v, AT)
  let (res0, lib1) ← l.lib.run probes
  l := { l with lib := lib1 }
  let mut gen : Array Nat := #[]
  let mut idx : Nat := 0
  for (r, ops, seeds) in todo do
    for k in [:seeds.size] do
      if let some got := res0[idx + k]! then
        if got.root == some r then
          let (l', gen') := l.addForm r ops seeds[k]! got gen
          l := l'
          gen := gen'
          break
    idx := idx + seeds.size
  while !gen.isEmpty do
    let mut seedsOf : Array Seed := #[]
    let mut steps : Array Stepper := Array.mkEmpty gen.size
    let mut asks : Array (Array (ByteArray × Int64)) := Array.mkEmpty gen.size
    for n in [:gen.size] do
      let s0 := l.startStepper gen[n]! n
      let (s1, a) := l.askStepper s0
      steps := steps.push s1
      asks := asks.push a
    while !steps.isEmpty do
      let mut all : Array (ByteArray × Int64) := #[]
      for a in asks do
        all := all ++ a
      let (res, lib') ← l.lib.run all
      l := { l with lib := lib' }
      let mut k : Nat := 0
      let mut nsteps : Array Stepper := #[]
      let mut nasks : Array (Array (ByteArray × Int64)) := #[]
      for i in [:steps.size] do
        let a := asks[i]!
        let part := res.extract k (k + a.size)
        k := k + a.size
        let (cont, l', s', seeds') := l.answerStepper steps[i]! part seedsOf
        l := l'
        seedsOf := seeds'
        if cont then
          let (s'', na) := l.askStepper s'
          nsteps := nsteps.push s''
          nasks := nasks.push na
      steps := nsteps
      asks := nasks
    seedsOf := seedsOf.qsort fun a b =>
      if a.parent != b.parent then a.parent < b.parent
      else a.seq < b.seq
    gen := #[]
    for sd in seedsOf do
      let (l', gen') := l.addForm sd.rule sd.ops sd.vals sd.got gen
      l := l'
      gen := gen'
  let sortedForms := l.forms.qsort fun a b =>
    if a.rule != b.rule then a.rule < b.rule
    else a.k < b.k
  return { l with forms := sortedForms }

end Learner

/-- The rule database of the library at `path`, as text (`docs/RULEDB.md`). -/
def ruleDb (path : ByteArray) : IO (Except Error ByteArray) := do
  match ← Lib.create path with
  | .error e => return .error e
  | .ok lib0 =>
    let l ← Learner.learn { lib := lib0 }
    let lib := l.lib
    let mut out := ByteArray.empty
    let pushLine (o : ByteArray) (b : ByteArray) : ByteArray :=
      (o ++ b).push 10
    out := pushLine out version
    let model := Model.renderModel lib.w lib.top lib.over
    let modelStripped :=
      if model.size > 0 && model.get! (model.size - 1) == 10 then
        model.extract 0 (model.size - 1)
      else model
    out := pushLine out modelStripped
    for c in lib.classNames do
      out := pushLine out ("class ".toUTF8 ++ c)
      for (v, n) in lib.classes[c]! do
        out := pushLine out ("  reg ".toUTF8 ++ num v ++ " ".toUTF8 ++ n)
    out := pushLine out "forms".toUTF8
    for f in l.forms do
      out := pushLine out ("form ".toUTF8 ++ (lib.rid f.rule).toUTF8 ++ (s!" {f.k}").toUTF8)
      out := pushLine out ("  path ".toUTF8 ++ f.sig.toUTF8)
      out := pushLine out ("  bytes ".toUTF8 ++ hexb f.bytes)
      if f.pc && f.rel.isNone then
        out := pushLine out "  pc".toUTF8
      else
        for j in [:f.ops.size] do
          let o := f.ops[j]!
          match o.cls with
          | some c =>
            out := pushLine out ("  op ".toUTF8 ++ o.name ++ " ".toUTF8 ++ c ++
              " base ".toUTF8 ++ lib.reg c f.base[j]!)
            out := pushLine out ("    regs ".toUTF8 ++ joinSpace f.regs[j]!)
          | none =>
            if f.rel == some j then
              out := pushLine out ("  op ".toUTF8 ++ o.name ++
                (s!" num rel {f.bias} base ").toUTF8 ++ num f.off)
            else
              out := pushLine out ("  op ".toUTF8 ++ o.name ++ " num base ".toUTF8 ++ num f.base[j]!)
          let cols := f.cols[j]!
          for bit in [:64] do
            if let some col := cols[bit]! then
              out := pushLine out ((s!"    col {bit} ").toUTF8 ++ hexb col)
          if o.cls.isNone then
            if let some n := f.neg[j]! then
              let sg := (f.sign[j]!).getD ByteArray.empty
              out := pushLine out ("    neg ".toUTF8 ++ num n ++ " sign ".toUTF8 ++ hexb sg)
        let linStr := if f.linear then "  linear 1" else "  linear 0"
        out := pushLine out linStr.toUTF8
    out := pushLine out "end".toUTF8
    return .ok out

/-- CLI entry point for `--rule-db LIB.fi OUT`. -/
def runRuleDbCli (input : ByteArray) (outPath : String) : IO UInt32 := do
  match ← ruleDb input with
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

end Fiat.RuleDb
