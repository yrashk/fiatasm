import Fiat.World
import Fiat.Pattern
import Fiat.Eval
import Fiat.Shapes

/-!
Execution and settling (SPEC 3-6, fiat0 `exec`, `apply`, `run`, `seq`, `settle`).

Layer: L2. Invariants: a round runs the whole program from position 0; settling repeats
rounds until nothing decreed, no ghost and no ratchet floor changed, and dies after 64
quiet rounds that still change (counterfeit decrees). The ratchet (SPEC 4.4): an
invocation never again picks an arm before the one it picked last round. Rules link
newest first each round; overlay rules (SPEC 12) sit above the program's.
-/

namespace Fiat

/-- Deepest rule and shape nesting. -/
private def maxDepth : Nat := 256

/-- Fail when rules nest too deep. -/
def checkDepth (depth : Nat) : EngineM Unit := do
  if depth > maxDepth then
    let loc := (← get).loc
    throw (Error.mkFatalStr loc "rules nest too deep")

/-- The invocation path `p.n`. -/
def subPath (p : String) (n : Int64) : EngineM String := do
  let r := s!"{p}.{n}"
  if r.utf8ByteSize >= 4096 then
    let loc := (← get).loc
    throw (Error.mkFatalStr loc "rules nest too deep")
  return r

/-- Record that the innermost traced statement was taken by arm `arm` of rule `r`. -/
@[inline] private def traceRule (r : RuleId) (arm : Nat) : EngineM Unit := do
  modify fun w =>
    match w.trace with
    | none => w
    | some tr =>
      match tr.stack.back? with
      | none => w
      | some f =>
        let frames := tr.frames.modify f fun fr => { fr with rule := some (r, arm) }
        { w with trace := some { tr with frames := frames } }

/-- Run `action` inside a new trace frame for `step` (only called when `w.trace.isSome`). -/
private def withTraced (step : TraceStep) (action : EngineM Unit) : EngineM Unit := do
  modify fun w =>
    match w.trace with
    | none => w
    | some tr =>
      let root := tr.stack.isEmpty
      let tr :=
        if root && tr.round != w.round then
          { tr with round := w.round, frames := #[], roots := #[] }
        else
          tr
      let i := tr.frames.size
      let tr :=
        match tr.stack.back? with
        | some p =>
          { tr with frames := tr.frames.modify p fun fr => { fr with kids := fr.kids.push i } }
        | none =>
          { tr with roots := tr.roots.push i }
      let place := if root then some w.loc else none
      let fr : TraceFrame := {
        step := step, atPos := w.pos, out0 := w.out.size, out1 := w.out.size,
        rule := none, kids := #[], place := place
      }
      { w with trace := some { tr with frames := tr.frames.push fr, stack := tr.stack.push i } }
  try
    action
  finally
    modify fun w =>
      match w.trace with
      | none => w
      | some tr =>
        match tr.stack.back? with
        | none => w
        | some i =>
          let stack := tr.stack.pop
          let frames := tr.frames.modify i fun fr => { fr with out1 := w.out.size }
          { w with trace := some { tr with frames := frames, stack := stack } }

/-- Put overlay rules and shapes above the program's (SPEC 12). Returns the oldest overlay
    shape, which `settle` links to the program's newest shape each round. -/
def linkProgram (over : Array NodeId) : EngineM (Option ShapeId) := do
  for n in over do
    let node := (← get).nodes[n.idx]!
    match node.kind with
    | .rule r =>
      modify fun w =>
        let h := w.rules[r.idx]!.head
        let prevOver := w.syms[h.idx]!.over
        let rules := w.rules.modify r.idx fun rl => { rl with over := true, older := prevOver }
        let syms := w.syms.modify h.idx fun sym => { sym with over := some r }
        { w with rules := rules, syms := syms }
    | .shape s =>
      modify fun w =>
        let prev := w.overshapes
        let shapes := w.shapes.modify s.idx fun sh => { sh with older := prev }
        { w with shapes := shapes, overshapes := some s }
    | _ =>
      throw (Error.mkFatalStr node.loc "an overlay holds only rules")
  let w ← get
  let mut lastover := w.overshapes
  while true do
    match lastover.bind fun l => w.shapes[l.idx]!.older with
    | some o => lastover := some o
    | none   => break
  return lastover

/-- Decree `s` (a label or `let`); twice in a round is a diagnostic. -/
private def decree (s : SymId) (v : IntVal) : EngineM Unit := do
  let w ← get
  let n := Val.int v
  if w.syms[s.idx]!.round == w.round then
    let m := w.syms[s.idx]!.name ++ " decreed twice".toUTF8
    recordErr m
    modify fun w => { w with syms := w.syms.modify s.idx fun sym => { sym with val := n } }
    return
  modify fun w =>
    let round := w.round
    let syms := w.syms.modify s.idx fun sym =>
      let oldVal := if sym.round == round - 1 then sym.val else .unknown
      { sym with old := oldVal, val := n, round := round }
    { w with syms := syms, ndecreed := w.ndecreed + 1 }

/-- Append `width` little-endian bytes of `v` to `out` and advance `pos`. -/
private def emitBytes (v : Int64) (width : Int64) : EngineM Unit := do
  let u := v.toUInt64
  let wn := width.toUInt64.toNat
  modify fun w => Id.run do
    let mut out := w.out
    for i in [:wn] do
      let shift : UInt64 := UInt64.ofNat (i * 8)
      out := out.push ((u >>> shift) &&& 0xff).toUInt8
    return { w with out := out, pos := w.pos + width }

/-- `let NAME [: CLASS] = EXPR`. -/
private def execLet (t : Array Tok) : EngineM Unit := do
  let mut cls : Option SymId := none
  let mut i : Nat := 2
  if t.size > 3 && t[2]!.isOp .colon then
    cls := t[3]!.sym?
    i := 4
  let name? : Option SymId :=
    match t[1]? with
    | some (Tok.id s _) => if i < t.size && t[i]!.isOp .assign then some s else none
    | _ => none
  let some name := name?
    | recordErrStr "let NAME [: CLASS] = EXPR"; return
  match ← evalToks (t.extract (i + 1) t.size) with
  | .bytes _ => recordErrStr "a name holds a number"
  | .unknown => recordErrStr "let: unknown value"
  | .int a   => decree name { a with cls := cls }

/-- `emit WIDTH, V...`: each value little-endian in WIDTH bytes; strings byte by byte. -/
private def execEmit (r : Array Tok) : EngineM Unit := do
  let parts := splitItems r
  let first := parts[0]?.getD #[]
  let w? := (← evalToks first).asInt64?.filter fun w => w == 1 || w == 2 || w == 4 || w == 8
  let some width := w?
    | recordErrStr "emit: width is 1, 2, 4 or 8"; return
  for idx in [1:parts.size] do
    match ← evalToks parts[idx]! with
    | .bytes bs =>
      for j in [:bs.size] do
        emitBytes (bs.get! j).toUInt64.toInt64 width
    | .unknown =>
      recordErrStr "emit: unknown value"
      emitBytes 0 width
    | .int iv =>
      let v := iv.v
      if width < 8 then
        let lo := -(Int64.shiftLeft 1 (8 * width - 1))
        let hi := Int64.shiftLeft 1 (8 * width)
        if v < lo || v >= hi then
          recordErrStr s!"emit: {v} does not fit {width} bytes"
      emitBytes v width

/-- `fill COUNT [, BYTE]`. -/
private def execFill (r : Array Tok) : EngineM Unit := do
  let parts := splitItems r
  let first := parts[0]?.getD #[]
  let lim := Int64.shiftLeft 1 26
  let count ←
    match (← evalToks first).asInt64? with
    | some v =>
      if 0 <= v && v <= lim then pure v
      else recordErrStr "fill: bad count"; pure 0
    | none => recordErrStr "fill: bad count"; pure 0
  let mut x : Int64 := 0
  if parts.size > 1 then
    match (← evalToks parts[1]!).asInt64? with
    | some b => x := b
    | none   => recordErrStr "fill: unknown byte"
  let byte := x.toUInt64.toUInt8
  let cnt := count.toUInt64.toNat
  modify fun w => Id.run do
    let mut out := w.out
    for _ in [:cnt] do
      out := out.push byte
    return { w with out := out, pos := w.pos + count }

/-- `ghost NAME = E`, `ghost NAME[I] = E`; `?` for E forgets. -/
private def setGhost (t : Array Tok) : EngineM Unit := do
  let n := t.size
  let mut i : Nat := 2
  let mut ix : Option Int64 := none
  if n > 2 && t[2]!.isOp .lBracket then
    let mut j := n
    for k in [:n] do
      if t[k]!.isOp .assign then
        j := k
        break
    let e := if j > 4 then t.extract 3 (j - 1) else #[]
    match (← evalToks e).asInt64? with
    | none =>
      recordErrStr "ghost: unknown index"
      return
    | some v =>
      ix := some v
      i := j
  let s? : Option SymId :=
    match t[1]? with
    | some (Tok.id s _) => if i < n && t[i]!.isOp .assign then some s else none
    | _ => none
  let some s := s?
    | recordErrStr "ghost NAME = E, or ghost NAME[E] = E"; return
  let w ← get
  if !w.syms[s.idx]!.ghost then
    recordErr ("ghost: ".toUTF8 ++ w.syms[s.idx]!.name ++ " is not a ghost".toUTF8)
    return
  let e := t.extract (i + 1) n
  let mut v : Val := .unknown
  if !(e.size == 1 && e[0]!.isOp .question) then
    v ← evalToks e
    match v with
    | .unknown => recordErrStr "ghost: unknown value"
    | .int x =>
      if e.size == 1 then
        match e[0]! with
        | .id y _ =>
          let w ← get
          let cls := (nameInt w y).bind (·.cls)
          v := .int { x with cls := cls }
        | _ => pure ()
    | .bytes _ => pure ()
  let w ← get
  let round := w.round
  let flow := w.flow
  match ix with
  | some idx =>
    setCell s idx fun c => { c with v := v, round := round }
  | none =>
    modify fun w =>
      { w with syms := w.syms.modify s.idx fun y => { y with gval := v, ground := round, gflow := flow } }

/-- The newest rule for head `h` this round. -/
@[inline] def firstRule (w : World) (h : SymId) : Option RuleId :=
  let y := w.syms[h.idx]!
  y.over.orElse fun _ => if y.rulesRound == w.round then y.rules else none

/-- The rule below `r` for head `h`: older ones, then from overlays down to the program's. -/
@[inline] def belowRule (w : World) (r : RuleId) (h : SymId) : Option RuleId :=
  let x := w.rules[r.idx]!
  x.older.orElse fun _ => if x.over && w.syms[h.idx]!.rulesRound == w.round then w.syms[h.idx]!.rules else none

mutual
  /-- Run body nodes with captures, `$` = `d` and invocation `path`. -/
  partial def seqNodes (v : Array NodeId) (caps : Caps) (d : Int64) (path : String) (depth : Nat) : EngineM Unit := do
    let its := v.map fun n => Item.mk n caps (some d) path
    runItems its depth

  /-- Run items in order, a fitting shape window taking several at once (fiat0 `run`). -/
  partial def runItems (its0 : Array Item) (depth : Nat) : EngineM Unit := do
    let mut its := its0
    let mut i : Nat := 0
    while i < its.size do
      let cur := its[i]!
      let x := cur.node
      let mut spliced := false
      -- A lone `NAME...` statement splices in the statements its run captured.
      let w ← get
      match w.nodes[x.idx]!.stmt? with
      | some ts =>
        if ts.size == 1 then
          match ts[0]! with
          | .id s _ =>
            if w.many s then
              match cur.caps.get? s with
              | some bound =>
                let items := bound.items?.getD #[]
                its := its.extract 0 i ++ items ++ its.extract (i + 1) its.size
                spliced := true
              | none => pure ()
          | _ => pure ()
      | none => pure ()
      if spliced then
        continue
      match ← window its i with
      | some (s, caps, used) =>
        applyShape s caps depth used
        i := i + used
      | none =>
        let d := cur.d.getD (← get).pos
        execNode x cur.caps d cur.path depth
        i := i + 1

  /-- Run the body of shape `s` with its captures, as one invocation. -/
  partial def applyShape (s : ShapeId) (caps : Caps) (depth : Nat) (covers : Nat) : EngineM Unit := do
    if (← get).trace.isSome then
      withTraced (.shape s covers) (shapeBody s caps depth)
    else
      shapeBody s caps depth

  partial def shapeBody (s : ShapeId) (caps : Caps) (depth : Nat) : EngineM Unit := do
    checkDepth depth
    let w ← get
    let was := w.dyn
    let me ← subPath was w.count
    let save := w.count + 1
    let body := w.shapes[s.idx]!.body
    let pos := w.pos
    modify fun w => { w with count := 0, dyn := me }
    seqNodes body caps pos me (depth + 1)
    modify fun w => { w with count := save, dyn := was }

  /-- Apply the newest rule matching `t` (head `h`) whose arm admits it (fiat0 `apply`);
      `skip` starts below that rule (`next`). -/
  partial def applyRule (h : SymId) (t : Array Tok) (depth : Nat) (skip : Option RuleId) : EngineM Unit := do
    let w ← get
    let mut r := firstRule w h
    match skip with
    | some sk =>
      while true do
        match r with
        | some x =>
          if x == sk then break
          r := belowRule w x h
        | none => break
      r := match r with
        | some x => belowRule w x h
        | none   => firstRule w h
    | none => pure ()
    let me ← subPath w.dyn w.count
    let fl ← sy (s!"^{w.cellIdx}{me}").toUTF8
    let floor := (← get).syms[fl.idx]!.floor
    let mut idx : Int64 := -1
    let mut hits : Nat := 0
    let here := (← get).pos
    while r.isSome do
      let ri := r.get!
      let w ← get
      r := belowRule w ri h
      let pat := w.rules[ri.idx]!.pat
      let some caps := matchPattern w pat t .nil
        | continue
      if hits == 0 then
        modify fun w => { w with count := w.count + 1 }
      hits := hits + 1
      let arms := (← get).rules[ri.idx]!.arms
      for k in [:arms.size] do
        let m := arms[k]!
        idx := idx + 1
        if idx < floor then
          continue
        if !m.guard.isEmpty then
          let g ← inst m.guard caps (some here) me
          match (← evalToks g).asInt64? with
          | some 0 => continue
          | some _ => pure ()
          | none   => recordErrStr "guard: unknown value"
        let curFloor := (← get).syms[fl.idx]!.floor
        if idx != curFloor && idx != 0 then
          modify fun w =>
            { w with
              syms := w.syms.modify fl.idx fun sym => { sym with floor := idx }
              changed := true
              moved := true }
        if (← get).trace.isSome then
          traceRule ri k
        let w ← get
        let was := w.dyn
        let save := w.count
        let held := w.under
        let dy ← subPath me idx
        modify fun w => { w with count := 0, dyn := dy, under := some ri }
        seqNodes m.body caps here dy (depth + 1)
        modify fun w => { w with count := save, dyn := was, under := held }
        return
    let name := (← get).syms[h.idx]!.name
    let pfx := if hits > 0 then "no arm applies: ".toUTF8 else "no rule: ".toUTF8
    recordErr (pfx ++ name)

  /-- Execute one node (fiat0 `exec`). -/
  partial def execNode (n : NodeId) (caps : Caps) (d : Int64) (path : String) (depth : Nat) : EngineM Unit := do
    checkDepth depth
    let node := (← get).nodes[n.idx]!
    match node.kind with
    | .if_ cond thenBody elseBody =>
      let e ← inst cond caps (some d) path
      let v ← match (← evalToks e).asInt64? with
        | some v => pure v
        | none   => recordErrStr "if: condition is unknown"; pure 0
      seqNodes (if v != 0 then thenBody else elseBody) caps d path depth
    | .stmt nt =>
      let t ← inst nt caps (some d) path
      if (← get).trace.isSome then
        withTraced (.stmt t) (execStmt t path depth)
      else
        execStmt t path depth
    | .rule _ | .shape _ =>
      throw (Error.mkFatalStr node.loc "rule inside a block")

  /-- Execute an instantiated statement: a label, a built-in or a rule application. -/
  partial def execStmt (t : Array Tok) (path : String) (depth : Nat) : EngineM Unit := do
    let some (Tok.id h isLocal) := t[0]?
      | recordErrStr "statement begins with a word"; return
    let r := t.extract 1 t.size
    if r.size == 1 && r[0]!.isOp .colon then
      let pos := (← get).pos
      decree h { v := pos, pos := true, cls := none }
      modify fun w =>
        let scope := if path.isEmpty && !isLocal then h else w.scope
        { w with flow := w.flow + 1, scope := scope }
      return
    if h == kw.let_ then
      execLet t
    else if h == kw.emit then
      execEmit r
    else if h == kw.fill then
      execFill r
    else if h == kw.org then
      match (← evalToks r).asInt64? with
      | some v => modify fun w => { w with org := some v }
      | none   => recordErrStr "org: unknown"
    else if h == kw.assert then
      let parts := splitItems r
      let e := parts[0]?.getD #[]
      match (← evalToks e).asInt64? with
      | none   => recordErrStr "assert: unknown"
      | some 0 =>
        if parts.size == 2 && parts[1]!.size == 1 then
          match parts[1]![0]! with
          | .str why => recordErr ("assert failed: ".toUTF8 ++ why)
          | _        => recordErrStr "assert failed"
        else
          recordErrStr "assert failed"
      | some _ => pure ()
    else if h == kw.ghost then
      setGhost t
    else if h == kw.next && (← get).under.isSome then
      match r[0]? with
      | some (Tok.id h2 _) => applyRule h2 r depth (← get).under
      | _                  => applyRule h t depth none
    else
      applyRule h t depth none
end

/-- One round over the top-level nodes: link rules and shapes, run statements. -/
private def roundOnce (top : Array NodeId) (its : Array Item) (lastover : Option ShapeId) : EngineM Unit := do
  let mut i : Nat := 0
  while i < top.size do
    let n := top[i]!
    let node := (← get).nodes[n.idx]!
    match node.kind with
    | .rule r =>
      modify fun w =>
        let h := w.rules[r.idx]!.head
        let older := if w.syms[h.idx]!.rulesRound == w.round then w.syms[h.idx]!.rules else none
        let rules := w.rules.modify r.idx fun rl => { rl with older := older }
        let syms := w.syms.modify h.idx fun sym => { sym with rules := some r, rulesRound := w.round }
        { w with rules := rules, syms := syms }
      i := i + 1
      continue
    | .shape s =>
      modify fun w =>
        let shapes := w.shapes.modify s.idx fun sh => { sh with older := w.shapesHead }
        let shapes :=
          match lastover with
          | some l => shapes.modify l.idx fun sh => { sh with older := some s }
          | none   => shapes
        { w with shapes := shapes, shapesHead := some s }
      i := i + 1
      continue
    | _ => pure ()
    modify fun w =>
      { w with cellIdx := i, count := 0, dyn := "", under := none, org := none, loc := node.loc }
    match ← window its i with
    | some (s, caps, used) =>
      applyShape s caps 0 used
      i := i + used
    | none =>
      let pos := (← get).pos
      execNode n .nil pos "" 0
      i := i + 1
    modify fun w =>
      match w.org with
      | some o => { w with pos := o }
      | none   => w

/-- End of round: did any decree, ghost register or ghost cell change? -/
private def noteChanges : EngineM Unit := do
  modify fun w => Id.run do
    let mut changed := w.changed || (w.ndecreed != w.lastNdecreed)
    let round := w.round
    let flow := w.flow
    let mut cells := w.cells
    for k in w.cellKeys do
      match cells[k]? with
      | some g =>
        let v := if g.round == round then g.v else .unknown
        if v != g.last then
          changed := true
        cells := cells.insert k { g with last := v }
      | none => pure ()
    let mut syms := w.syms
    for idx in [:syms.size] do
      let y := syms[idx]!
      if y.round == round && y.val != y.old then
        changed := true
      else if y.ghost then
        let v := if y.ground == round && y.gflow == flow then y.gval else .unknown
        if v != y.glast then
          changed := true
        syms := syms.modify idx fun sym => { sym with glast := v }
    return { w with changed := changed, lastNdecreed := w.ndecreed, cells := cells, syms := syms }

/-- Settle the program: rounds until nothing changes (fiat0 `settle`). `lastover` is the
    oldest overlay shape, which links to the program's newest shape each round. -/
def settle (top : Array NodeId) (lastover : Option ShapeId) : EngineM Unit := do
  let its := top.map fun n => Item.mk n .nil none ""
  let mut quiet : Nat := 0
  while true do
    modify fun w =>
      let round := w.round + 1
      let shapes :=
        match lastover with
        | some l => w.shapes.modify l.idx fun sh => { sh with older := none }
        | none   => w.shapes
      { w with
        round := round
        changed := round == 1
        moved := false
        ndecreed := 0
        flow := w.flow + 1
        pos := 0
        out := ByteArray.empty
        errs := #[]
        scope := kw.empty
        shapesHead := none
        shapes := shapes }
    roundOnce top its lastover
    noteChanges
    let w ← get
    if !w.changed then
      return
    quiet := if w.moved then 0 else quiet + 1
    if quiet > 64 then
      throw (Error.mkFatalStr {} "counterfeit: these decrees never settle")

end Fiat
