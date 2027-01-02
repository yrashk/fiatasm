import Fiat.World
import Fiat.Pattern

/-!
Expressions (SPEC 6, fiat0 `eval`, `atom`, `binary`, `expr`) and reading names and ghosts.

Layer: L2. Invariants: arithmetic wraps at 64 bits; `/` and `%` truncate toward zero;
`>>` is arithmetic; a value read this round is the one decreed this or last round (the
ratchet, SPEC 4); errors become diagnostics and an unknown value, never a fatal error.
-/

namespace Fiat

/-- Comma-separated items at bracket depth 0 (fiat0 `item`). Always yields at least one,
    and an empty last item after a trailing comma. -/
def splitItems (t : Array Tok) : Array (Array Tok) := Id.run do
  let mut res : Array (Array Tok) := #[]
  let mut i : Nat := 0
  let n := t.size
  while true do
    let a := i
    let mut d : Int := 0
    while i < n do
      match t[i]! with
      | .op .lParen | .op .lBracket => d := d + 1
      | .op .rParen | .op .rBracket => d := d - 1
      | .op .comma => if d == 0 then break
      | _ => pure ()
      i := i + 1
    res := res.push (t.extract a i)
    if i >= n then
      break
    i := i + 1
  return res

/-- `n`-bit signed range check (`fits(n, v)`). -/
@[inline] private def fitsSigned (n v : Int64) : Bool :=
  if n >= 64 then true
  else if n > 0 then
    let lim := Int64.shiftLeft 1 (n - 1)
    v >= -lim && v < lim
  else false

/-- Ensure ghost cell `(s, idx)` exists and return it. -/
def getCell (s : SymId) (idx : Int64) : EngineM Cell := do
  let w ← get
  match w.cells[(s, idx)]? with
  | some c => return c
  | none =>
    let c : Cell := {}
    modify fun w => { w with cells := w.cells.insert (s, idx) c, cellKeys := w.cellKeys.push (s, idx) }
    return c

/-- Update ghost cell `(s, idx)` in place. -/
def setCell (s : SymId) (idx : Int64) (f : Cell → Cell) : EngineM Unit := do
  modify fun w =>
    match w.cells[(s, idx)]? with
    | some c => { w with cells := w.cells.insert (s, idx) (f c) }
    | none   => { w with cells := w.cells.insert (s, idx) (f {}), cellKeys := w.cellKeys.push (s, idx) }

/-- The ghost register `s`, if set this round in this flow. -/
@[inline] def readGreg (w : World) (s : SymId) : Val :=
  let y := w.syms[s.idx]!
  if y.ground == w.round && y.gflow == w.flow then y.gval else .unknown

/-- The ghost memory cell `s[i]`, if set this round. -/
def readGmem (s : SymId) (i : Int64) : EngineM Val := do
  let c ← getCell s i
  let round := (← get).round
  return if c.round == round then c.v else .unknown

/-- The value of the name `s` this round. -/
@[inline] def readName (w : World) (s : SymId) : Val :=
  let y := w.syms[s.idx]!
  if y.ghost then
    readGreg w s
  else if y.round != 0 && y.round >= w.round - 1 then
    y.val
  else
    .unknown

/-- `file(PATH)`: the file's bytes, read once per world. -/
def readFileCached (f : ByteArray) : EngineM Val := do
  let _ ← sy f
  let cached := (← get).files[f]?
  let data ←
    match cached with
    | some d => pure d
    | none =>
      let ctx ← (← get).ctx.get
      let d ← liftM (ctx.read f)
      modify fun w => { w with files := w.files.insert f d }
      pure d
  match data with
  | some d => return .bytes d
  | none =>
    recordErr ("cannot read ".toUTF8 ++ f)
    return .unknown

@[inline] private def peekOp (t : Array Tok) (p : Nat) (o : Op) : Bool :=
  match t[p]? with
  | some tok => tok.isOp o
  | none     => false

private def closeOp (t : Array Tok) (p : Nat) (o : Op) : EngineM Nat := do
  if !peekOp t p o then
    recordErrStr s!"missing {o.asStr}"
  return p + 1

private def evalBinary (op : Op) (a b : Val) : EngineM Val := do
  match a, b with
  | .int ia, .int ib =>
    let x := ia.v
    let y := ib.v
    -- Position arithmetic (SPEC 6): pos + num, pos - num, pos - pos.
    if op == .plus && !(ia.pos && ib.pos) then
      return .int { v := x + y, pos := ia.pos || ib.pos, cls := none }
    if op == .minus && (ia.pos || !ib.pos) then
      return .int { v := x - y, pos := ia.pos && !ib.pos, cls := none }
    match op with
    | .eqEq    => return Val.flag (x == y)
    | .ne      => return Val.flag (x != y)
    | .lt      => return Val.flag (x < y)
    | .le      => return Val.flag (x <= y)
    | .gt      => return Val.flag (x > y)
    | .ge      => return Val.flag (x >= y)
    | .pipe    => return Val.num (x ||| y)
    | .caret   => return Val.num (x ^^^ y)
    | .amp     => return Val.num (x &&& y)
    | .shl     =>
      if y < 0 || y > 63 then
        recordErrStr "shift out of range"
        return .unknown
      return Val.num (Int64.shiftLeft x y)
    | .shr     =>
      if y < 0 || y > 63 then
        recordErrStr "shift out of range"
        return .unknown
      return Val.num (Int64.shiftRight x y)
    | .plus    => return Val.num (x + y)
    | .minus   => return Val.num (x - y)
    | .star    => return Val.num (x * y)
    | .slash   =>
      if y == 0 then
        recordErrStr "division by zero"
        return .unknown
      return Val.num (x / y)
    | _        =>
      if y == 0 then
        recordErrStr "division by zero"
        return .unknown
      return Val.num (x % y)
  | _, _ => return .unknown

mutual
  /-- Evaluate a whole token list. -/
  partial def evalToks (t : Array Tok) : EngineM Val := do
    let (v, p) ← evalExpr t 0 1
    if p != t.size then
      recordErrStr "trailing tokens"
    return v

  partial def evalExpr (t : Array Tok) (p : Nat) (lv : Int32) : EngineM (Val × Nat) := do
    let (a0, p0) ← evalAtom t p
    let mut a := a0
    let mut p := p0
    while p < t.size do
      match t[p]! with
      | .op op =>
        let pr := op.prec
        if pr == 0 || pr < lv then
          break
        p := p + 1
        let (b, p') ← evalExpr t p (pr + 1)
        p := p'
        a ← evalBinary op a b
      | _ => break
    return (a, p)

  partial def evalAtom (t : Array Tok) (p : Nat) : EngineM (Val × Nat) := do
    if p >= t.size then
      recordErrStr "expression ends early"
      return (.unknown, p)
    let tok := t[p]!
    let p := p + 1
    match tok with
    | .num v => return (Val.num v, p)
    | .str s => return (.bytes s, p)
    | .pos v => return (.int { v := v, pos := true, cls := none }, p)
    | .grp g =>
      let v ← evalToks g
      return (v, p)
    | .op .lParen =>
      let (a, p) ← evalExpr t p 1
      let p ← closeOp t p .rParen
      return (a, p)
    | .op .minus =>
      let (a, p) ← evalAtom t p
      match a.asInt64? with
      | some v => return (Val.num (-v), p)
      | none   => return (.unknown, p)
    | .op .tilde =>
      let (a, p) ← evalAtom t p
      match a.asInt64? with
      | some v => return (Val.num (~~~v), p)
      | none   => return (.unknown, p)
    | .op .bang =>
      let (a, p) ← evalAtom t p
      match a.asInt64? with
      | some v => return (Val.flag (v == 0), p)
      | none   => return (.unknown, p)
    | .op o =>
      recordErrStr s!"unexpected {o.asStr}"
      return (.unknown, p)
    | .id s _ => evalAtomName t p s tok

  partial def evalAtomName (t : Array Tok) (p : Nat) (s : SymId) (tok : Tok) : EngineM (Val × Nat) := do
    let call := peekOp t p .lParen
    if call && (s == kw.known || s == kw.last) then
      return ← evalGhostQuery t p (s == kw.known) tok
    if call && s == kw.bytes then
      let p := p + 1
      let nm := (t[p]?.getD tok).sym?
      let p := p + 1
      let p ← closeOp t p .rParen
      let w ← get
      match nm.bind fun u => w.syms[u.idx]!.unitBytes with
      | some b => return (.bytes b, p)
      | none   => return (.unknown, p)
    if call && (s == kw.fits || s == kw.len || s == kw.file || s == kw.arg || s == kw.byteat) then
      let p := p + 1
      let (a, p1) ← evalExpr t p 1
      let mut p := p1
      let mut b : Val := .unknown
      if peekOp t p .comma then
        p := p + 1
        let (bv, p') ← evalExpr t p 1
        b := bv
        p := p'
      p ← closeOp t p .rParen
      if s == kw.fits then
        match a.asInt64?, b.asInt64? with
        | some n, some v => return (Val.flag (fitsSigned n v), p)
        | _, _           => return (.unknown, p)
      else if s == kw.byteat then
        match a, b.asInt64? with
        | .bytes bs, some idx =>
          if idx < 0 then return (.unknown, p)
          match bs[idx.toUInt64.toNat]? with
          | some byte => return (Val.num (Int64.ofNat byte.toNat), p)
          | none      => return (.unknown, p)
        | _, _ => return (.unknown, p)
      else if s == kw.len then
        match a with
        | .bytes bs => return (Val.num (Int64.ofNat bs.size), p)
        | _         => return (.unknown, p)
      else if s == kw.arg then
        match a.asInt64? with
        | some idx =>
          if idx < 0 then
            return (.bytes ByteArray.empty, p)
          let ctx ← (← get).ctx.get
          let i := idx.toUInt64.toNat
          let bs := ctx.args[i]?.getD ByteArray.empty
          return (.bytes bs, p)
        | none => return (.unknown, p)
      else -- kw.file
        match a with
        | .bytes f =>
          let v ← readFileCached f
          return (v, p)
        | _ => return (.unknown, p)
    let isGhost := (← get).syms[s.idx]!.ghost
    if isGhost && peekOp t p .lBracket then
      let p := p + 1
      let (iv, p) ← evalExpr t p 1
      let p := p + 1
      let v ← match iv.asInt64? with
        | some idx => readGmem s idx
        | none     => pure .unknown
      return (v.unclassed, p)
    else
      let w ← get
      return ((readName w s).unclassed, p)

  partial def evalGhostQuery (t : Array Tok) (p : Nat) (isKnown : Bool) (tok : Tok) : EngineM (Val × Nat) := do
    let p := p + 1
    let nm := (t[p]?.getD tok).sym?
    let mut p := p + 1
    let zero := if isKnown then Val.num 0 else .unknown
    let w ← get
    let g? := nm.filter fun g => w.syms[g.idx]!.ghost
    match g? with
    | none =>
      while p < t.size && !peekOp t p .rParen do
        p := p + 1
      return (zero, p + 1)
    | some g =>
      if peekOp t p .lBracket then
        p := p + 1
        let (iv, p1) ← evalExpr t p 1
        let p2 := p1 + 2
        match iv.asInt64? with
        | none => return (zero, p2)
        | some idx =>
          let a ← if isKnown then readGmem g idx else pure (← getCell g idx).last
          let res := if isKnown then Val.flag (a != .unknown) else a.unclassed
          return (res, p2)
      else
        let p1 := p + 1
        let w ← get
        let a := if isKnown then readGreg w g else w.syms[g.idx]!.glast
        let res := if isKnown then Val.flag (a != .unknown) else a.unclassed
        return (res, p1)
end

end Fiat
