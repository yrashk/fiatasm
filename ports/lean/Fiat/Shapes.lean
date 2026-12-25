import Fiat.World
import Fiat.Pattern
import Fiat.Eval

/-!
Shapes (SPEC 7, fiat0 `window`, `fit`, `allowed`): fitting a statement window to the
newest shape that takes it.

Layer: L2. Invariants: overlay shapes are tried before program shapes, newest first; a
window's statements are instantiated at most once per window (the line cache, a speed
deviation from fiat0 in docs/PORTS.md: nothing executes while a window fits); a shape
whose first line starts with a literal word other than the window's is skipped before
`fit` (the first-word skip, the other documented deviation). Neither changes a result.
-/

namespace Fiat

/-- The instantiated tokens of a statement item; `none` for other nodes. -/
def itemLine (it : Item) : EngineM (Option (Array Tok)) := do
  let w ← get
  match w.nodes[it.node.idx]!.stmt? with
  | none => return none
  | some t =>
    let ts ← inst t it.caps it.d it.path
    return some ts

/-- `itemLine its[base + i]`, cached for the current window. -/
def lineAt (its : Array Item) (base : Nat) (i : Nat) : EngineM (Option (Array Tok)) := do
  let w ← get
  let gen := w.lc.gen
  if i < w.lc.lines.size then
    let entry := w.lc.lines[i]!
    if entry.1 == gen then
      return entry.2
  let r ← itemLine its[base + i]!
  modify fun w => Id.run do
    let mut lines := w.lc.lines
    while lines.size <= i do
      lines := lines.push (0, none)
    lines := lines.set! i (gen, r)
    return { w with lc := { w.lc with lines := lines } }
  return r

/-- Match a statement line against a shape line's pattern. -/
@[inline] private def hitPat (w : World) (p : Array Pat) (t : Option (Array Tok)) : Option Caps :=
  match t with
  | some ts => if ts.isEmpty then none else matchPattern w p ts .nil
  | none    => none

/-- True when every capture in `m` that `caps` also binds holds the same tokens. -/
private def capsAgree (caps m : Caps) (exclude : Option Op := none) : Bool :=
  match m with
  | .nil => true
  | .cons name bound next =>
    let ok :=
      match caps.get? name with
      | none => true
      | some h =>
        match h.toks?, bound.toks? with
        | some a, some b => toksSame a b exclude
        | _, _           => false
    ok && capsAgree caps next exclude

/-- Merge captures from `m` that are not already in `caps`. -/
private def capsMergeNew (caps m : Caps) : Caps :=
  match m with
  | .nil => caps
  | .cons name bound next =>
    let caps' := match caps.get? name with
      | none   => caps.bind name bound
      | some _ => caps
    capsMergeNew caps' next

/-- True when `t` contains `ws`, at any group depth; a one-name `ws` also matches a name
    with the same class and value (an alias of the same register). -/
private partial def mentions (w : World) (t ws : Array Tok) : Bool := Id.run do
  let singleSym : Option SymId :=
    if ws.size == 1 then ws[0]!.sym? else none
  for i in [:t.size] do
    match t[i]! with
    | .grp g =>
      if mentions w g ws then return true
    | _ => pure ()
    if toksSameAt t i ws none then
      return true
    match singleSym, t[i]!.sym? with
    | some b, some a =>
      match nameInt w a, nameInt w b with
      | some ia, some ib =>
        if ia.cls.isSome && ia.cls == ib.cls && ia.v == ib.v then
          return true
      | _, _ => pure ()
    | _, _ => pure ()
  return false

/-- The gaps' exclusions and the guard of shape `s` admit `caps`. -/
private def shapeAllowed (s : ShapeId) (caps : Caps) : EngineM Bool := do
  let lines := (← get).shapes[s.idx]!.lines
  for l in lines do
    match l with
    | .gap name _ _ nots =>
      if !nots.isEmpty then
        match caps.get? name with
        | none => pure ()
        | some bound =>
          let items := bound.items?.getD #[]
          for it in items do
            let t := (← itemLine it).getD #[]
            let w ← get
            for q in nots do
              let hit :=
                match q with
                | .has h =>
                  match caps.get? h >>= Bound.toks? with
                  | some c => mentions w t c
                  | none   => false
                | .pat p =>
                  !t.isEmpty &&
                    match matchPattern w p t .nil with
                    | some m => capsAgree caps m none
                    | none   => false
              if hit then
                return false
    | _ => pure ()
  let g := (← get).shapes[s.idx]!.guard
  if g.isEmpty then
    return true
  let pos := (← get).pos
  let e ← inst g caps (some pos) ""
  let v ← evalToks e
  return match v.asInt64? with
    | some n => n != 0
    | none   => false

/-- Fit lines `k..` of shape `s` to items `base + i..` of `its` (fiat0 `fit`). -/
private partial def fitShape (s : ShapeId) (k : Nat) (its : Array Item) (base : Nat) (i : Nat) (caps : Caps) : EngineM (Option (Caps × Nat)) := do
  let lines := (← get).shapes[s.idx]!.lines
  if k >= lines.size then
    if ← shapeAllowed s caps then
      return some (caps, i)
    else
      return none
  let n := its.size - base
  match lines[k]! with
  | .stmt pat =>
    if i >= n then
      return none
    let t ← lineAt its base i
    let w ← get
    match hitPat w pat t with
    | none => return none
    | some m =>
      -- `$` differs between statements: it never makes two captures disagree.
      if !capsAgree caps m (some .dollar) then
        return none
      let caps' := capsMergeNew caps m
      fitShape s (k + 1) its base (i + 1) caps'
  | .gap name lo hi _ =>
    let mut j := i
    while j < n && Int64.ofNat j <= Int64.ofNat i + hi do
      if j > i then
        let w ← get
        if w.nodes[its[base + j - 1]!.node.idx]!.stmt?.isNone then
          return none
      if Int64.ofNat (j - i) >= lo then
        let held := caps.bind name (.items (its.extract (base + i) (base + j)))
        match ← fitShape s (k + 1) its base j held with
        | some r => return some r
        | none   => pure ()
      j := j + 1
    return none
  | .block name =>
    -- Up to the next line's match, skipping nested matches of the first line.
    let mut d : Nat := 0
    let nextPats := lines[k + 1]!.pats
    let firstPats := lines[0]!.pats
    for j in [i:n] do
      let t ← lineAt its base j
      let w ← get
      if (hitPat w nextPats t).isSome then
        if d > 0 then
          d := d - 1
        else
          let held := caps.bind name (.items (its.extract (base + i) (base + j)))
          match ← fitShape s (k + 1) its base j held with
          | some r => return some r
          | none   => pure ()
      else if (hitPat w firstPats t).isSome then
        d := d + 1
    return none

/-- The newest shape that fits a window starting at `its[base]` (fiat0 `window`). -/
def window (its : Array Item) (base : Nat) : EngineM (Option (ShapeId × Caps × Nat)) := do
  let w ← get
  let firstShape := w.overshapes.orElse fun _ => w.shapesHead
  match firstShape with
  | none => return none
  | some s0 =>
    if base >= its.size then
      return none
    -- Fresh window: every cached line is stale.
    modify fun w => { w with lc := { w.lc with gen := w.lc.gen + 1 } }
    let t0? ← lineAt its base 0
    let t0 ← match t0? with
      | some ts => if ts.isEmpty then return none else pure ts
      | none    => return none
    let headTok := t0[0]!
    let mut cur : Option ShapeId := some s0
    while cur.isSome do
      let s := cur.get!
      let shape := (← get).shapes[s.idx]!
      -- First-word skip: a shape whose first word is not there cannot fit.
      let skip :=
        match shape.lines[0]? with
        | some (ShapeLine.stmt p) =>
          match p[0]? with
          | some (Pat.lit l) => !Tok.same headTok l none
          | _                => false
        | _ => false
      if !skip then
        match ← fitShape s 0 its base 0 .nil with
        | some (c, used) => return some (s, c, used)
        | none           => pure ()
      cur := shape.older
    return none

end Fiat
