import Fiat.World

/-!
Captures, pattern matching and instantiation (fiat0 `match`, `inst`, `lookup`, `bind`).

Layer: L2. Invariants: captures are a persistent list shared by the frames that extend it,
newest first, so a lookup finds the innermost binding; matching tries the shortest token
run first for an untyped capture and never splits a bracketed group or crosses a top-level
comma; a capture of more than one token is put in as a group (SPEC 4).
-/

namespace Fiat

namespace Bound

@[inline] def toks? : Bound → Option (Array Tok)
  | .toks ts => some ts
  | .items _ => none

@[inline] def items? : Bound → Option (Array Item)
  | .items its => some its
  | .toks _    => none

end Bound

namespace Caps

/-- The innermost capture named `s`. -/
def get? : Caps → SymId → Option Bound
  | .nil, _ => none
  | .cons name bound next, s => if name == s then some bound else next.get? s

/-- These captures with `s` bound to `b` in front. -/
@[inline] def bind (caps : Caps) (s : SymId) (b : Bound) : Caps :=
  .cons s b caps

end Caps

/-- The integer value of `s` this round, if it has one. -/
@[inline] def nameInt (w : World) (s : SymId) : Option IntVal :=
  let y := w.syms[s.idx]!
  if y.ghost then
    if y.ground == w.round && y.gflow == w.flow then y.gval.asInt? else none
  else
    if y.round != 0 && y.round >= w.round - 1 then y.val.asInt? else none

mutual
  /-- Match `t[ti..]` against `p[pi..]`, extending `caps`. -/
  partial def matchPatternAux (w : World) (p : Array Pat) (pi : Nat) (t : Array Tok) (ti : Nat) (caps : Caps) : Option Caps :=
    if pi >= p.size then
      if ti >= t.size then some caps else none
    else if ti >= t.size then
      none
    else
      let first := t[ti]!
      match p[pi]! with
      | .lit l =>
        if Tok.same first l none then
          matchPatternAux w p (pi + 1) t (ti + 1) caps
        else
          none
      | .cap name (some cls) =>
        match first.sym? with
        | none => none
        | some s =>
          match nameInt w s with
          | none => none
          | some iv =>
            if iv.cls == some cls then
              let caps' := caps.bind name (.toks #[first])
              matchPatternAux w p (pi + 1) t (ti + 1) caps'
            else
              none
      | .cap name none =>
        matchRunAux w name p (pi + 1) t ti caps

  /-- An untyped capture: the shortest balanced run of `t[ti..]` after which `p[pi..]` matches. -/
  partial def matchRunAux (w : World) (name : SymId) (p : Array Pat) (pi : Nat) (t : Array Tok) (ti : Nat) (caps : Caps) : Option Caps := Id.run do
    let mut d : Int := 0
    for e in [ti:t.size] do
      match t[e]! with
      | .op .lParen | .op .lBracket => d := d + 1
      | .op .rParen | .op .rBracket =>
        if d == 0 then return none
        d := d - 1
      | .op .comma =>
        if d == 0 then return none
      | _ => pure ()
      if d == 0 then
        let held := caps.bind name (.toks (t.extract ti (e + 1)))
        match matchPatternAux w p pi t (e + 1) held with
        | some r => return some r
        | none => pure ()
    return none
end

/-- Match `t` against the pattern `p`, extending `caps` (fiat0 `match`). -/
@[inline] def matchPattern (w : World) (p : Array Pat) (t : Array Tok) (caps : Caps) : Option Caps :=
  matchPatternAux w p 0 t 0 caps

/-- The scoped name of the local `s`: per invocation inside rules, per label outside. -/
def localSym (s : SymId) (path : String) : EngineM SymId := do
  let w ← get
  let sname := w.syms[s.idx]!.name
  let nm :=
    if !path.isEmpty then
      (s!"~{w.cellIdx}{path}").toUTF8 ++ sname
    else
      w.syms[w.scope.idx]!.name ++ sname
  sy nm

/-- A statement with its captures, `$` (when `d` is given) and `.locals` put in (fiat0 `inst`).
    `path` names the invocation for locals; empty, they take the current label's scope. -/
def inst (t : Array Tok) (caps : Caps) (d : Option Int64) (path : String) : EngineM (Array Tok) := do
  let mut o : Array Tok := Array.mkEmpty t.size
  let mut grouped := false
  for x in t do
    match x with
    | .id s _ =>
      let w ← get
      let isMany := w.many s
      match if isMany then none else caps.get? s >>= Bound.toks? with
      | some c =>
        if c.size == 1 then
          o := o.push c[0]!
        else
          grouped := true
          o := o.push (.grp c)
      | none =>
        let nm := w.syms[s.idx]!.name
        if nm.size > 0 && nm.get! 0 == 46 then -- '.'
          let loc ← localSym s path
          o := o.push (.id loc true)
        else
          o := o.push x
    | .op .dollar =>
      match d with
      | some dv => o := o.push (.pos dv)
      | none    => o := o.push x
    | _ =>
      o := o.push x
  if !grouped then
    return o
  -- A group standing alone between edges (`,`, `[`, `]`, the ends, or after the head)
  -- needs no parentheses: splice it in.
  let n := o.size
  let mut r : Array Tok := Array.mkEmpty n
  for i in [:n] do
    match o[i]! with
    | .grp g =>
      if (i < 2 || o[i - 1]!.isEdge) && (i + 1 == n || o[i + 1]!.isEdge) then
        r := r ++ g
      else
        r := r.push (.grp g)
    | y =>
      r := r.push y
  return r

end Fiat
