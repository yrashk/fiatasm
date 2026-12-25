import Fiat.World

/-!
The parser (fiat0 `parse`, `pattern`): lexed lines to nodes, rules and shapes.

Layer: L1. Invariants: nodes enter the arena children first (post-order), as generated
code replays them; a `ghost NAME` statement declares NAME a ghost unless NAME is a capture
of the rule being parsed (SPEC 5.2); `with "path"` is a directive only at top level of
the program, not inside blocks or overlays.
-/

namespace Fiat

/-- `rel` relative to the directory of `base`, unless absolute. -/
def resolvePath (base rel : ByteArray) : ByteArray := Id.run do
  if rel.size > 0 && rel.get! 0 == 47 then -- '/'
    return rel
  let mut lastSlash : Option Nat := none
  for i in [:base.size] do
    if base.get! i == 47 then
      lastSlash := some i
  match lastSlash with
  | some sl => return base.extract 0 (sl + 1) ++ rel
  | none    => return rel

/-- Add `n` to the arena and to `v`, noting a ghost declaration. -/
private def addNode (v : Array NodeId) (n : Node) : EngineM (Array NodeId) := do
  match n.kind with
  | .stmt t =>
    if t.size >= 2 && t[0]!.isSym kw.ghost then
      match t[1]! with
      | .id s _ =>
        modify fun w =>
          if !w.syms[s.idx]!.captured then
            { w with syms := w.syms.modify s.idx fun sym => { sym with ghost := true } }
          else w
      | _ => pure ()
  | _ => pure ()
  let id ← modifyGet fun w =>
    let id : NodeId := ⟨w.nodes.size⟩
    (id, { w with nodes := w.nodes.push n })
  return v.push id

private def addStmt (v : Array NodeId) (t : Array Tok) (loc : Where) : EngineM (Array NodeId) :=
  addNode v { kind := .stmt t, loc := loc }

/-- A rule or shape-line pattern: the head, captures (`NAME`, `NAME:CLASS`), literals. -/
def parsePattern (t : Array Tok) (loc : Where) : EngineM (Array Pat) := do
  let some (Tok.id hs hsc) := t[0]?
    | throw (Error.mkFatalStr loc "a rule begins with a word")
  let mut p : Array Pat := #[.lit (.id hs hsc)]
  let mut i : Nat := 1
  while i < t.size do
    match t[i]! with
    | .id name _ =>
      let mut cls : Option SymId := none
      if i + 2 < t.size && t[i + 1]!.isOp .colon then
        match t[i + 2]! with
        | .id k _ =>
          cls := some k
          i := i + 2
        | _ => pure ()
      p := p.push (.cap name cls)
    | .str s =>
      let sym ← sy s
      p := p.push (.lit (.id sym false))
    | x =>
      p := p.push (.lit x)
    i := i + 1
  return p

/-- Mark (or unmark) the captures of `p` and the run name `many` as capture names. -/
private def capmark (p : Array Pat) (many : Option SymId) (on : Bool) : EngineM Unit := do
  modify fun w => Id.run do
    let mut syms := w.syms
    for q in p do
      match q with
      | .cap name _ => syms := syms.modify name.idx fun sym => { sym with captured := on }
      | .lit _      => pure ()
    match many with
    | some m => syms := syms.modify m.idx fun sym => { sym with captured := on }
    | none   => pure ()
    return { w with syms := syms }

@[inline] private def atEnd (w : World) (p : Nat) : Bool :=
  match w.lines[p]? with
  | some l => l.toks.size == 1 && l.toks[0]!.isSym kw.end_
  | none   => false

@[inline] private def beginsSym (w : World) (p : Nat) (s : SymId) : Bool :=
  match w.lines[p]? with
  | some l => l.toks.size > 0 && l.toks[0]!.isSym s
  | none   => false

@[inline] private def beginsOp (w : World) (p : Nat) (o : Op) : Bool :=
  match w.lines[p]? with
  | some l => l.toks.size > 0 && l.toks[0]!.isOp o
  | none   => false

@[inline] private def notesAt (w : World) (p : Nat) : Notes :=
  w.notes[p]?.getD #[]

private def expectEnd (p : Nat) (loc : Where) : EngineM Nat := do
  if !atEnd (← get) p then
    throw (Error.mkFatalStr loc "block has no end")
  return p + 1

private def findArrow (t : Array Tok) : Option Nat := Id.run do
  for i in [:t.size] do
    if t[i]!.isOp .arrow then return some i
  return none

/-- Parse one line of a shape; `!` exclusions attach to the previous gap line. -/
private def parseShapeLine (x : Array Tok) (loc : Where) (lines : Array ShapeLine) : EngineM (Array ShapeLine) := do
  let w ← get
  match x[0]!.sym?.filter (fun s => w.many s) with
  | some s =>
    let l ←
      if x.size == 4 then
        match x[1]!, x[2]!, x[3]! with
        | .num lo, .op .comma, .num hi =>
          if lo >= 0 && lo <= hi then
            let cap := Int64.shiftLeft 1 24
            let hi' := if hi < cap then hi else cap
            pure (ShapeLine.gap s lo hi' #[])
          else
            throw (Error.mkFatalStr loc "a gap is NAME... MIN, MAX")
        | _, _, _ => throw (Error.mkFatalStr loc "a gap is NAME... MIN, MAX")
      else if x.size == 1 then
        pure (ShapeLine.block s)
      else
        throw (Error.mkFatalStr loc "a gap is NAME... MIN, MAX")
    if let some pv := lines.back? then
      if pv.many?.isSome then
        throw (Error.mkFatalStr loc "two open runs in a row")
    return lines.push l
  | none =>
    if x[0]!.isOp .bang then
      if lines.isEmpty then
        throw (Error.mkFatalStr loc "! follows a gap")
      match lines.back! with
      | .gap name lo hi nots =>
        let notPat ←
          if x.size == 3 && x[1]!.isSym kw.has then
            match x[2]! with
            | .id s _ => pure (NotPat.has s)
            | _       => pure (NotPat.pat (← parsePattern (x.extract 1 x.size) loc))
          else if x.size == 3 && x[2]!.isOp .colon then
            match x[1]! with
            | .id s _ => pure (NotPat.pat #[.cap s none, .lit x[2]!])
            | _       => pure (NotPat.pat (← parsePattern (x.extract 1 x.size) loc))
          else
            pure (NotPat.pat (← parsePattern (x.extract 1 x.size) loc))
        let nots' := #[notPat] ++ nots
        return lines.set! (lines.size - 1) (.gap name lo hi nots')
      | _ =>
        throw (Error.mkFatalStr loc "! follows a gap")
    let pat ←
      if x.size == 2 && x[1]!.isOp .colon then
        match x[0]! with
        | .id s _ => pure #[.cap s none, .lit x[1]!]
        | _       => parsePattern x loc
      else
        parsePattern x loc
    return lines.push (.stmt pat)

mutual
  /-- Parse lines from `p` appending into `out`; `inner` stops at `end`, `else` or `|`.
      Returns `(out', nextLine)`. -/
  partial def parseLines (out0 : Array NodeId) (p0 : Nat) (inner : Bool) : EngineM (Array NodeId × Nat) := do
    let mut out := out0
    let mut p := p0
    while true do
      let w ← get
      let some line := w.lines[p]?
        | break
      let t := line.toks
      let loc := line.loc
      let h := t[0]!
      if inner && (h.isSym kw.end_ || h.isSym kw.else_ || h.isOp .pipe) then
        return (out, p)
      let loadingOverlay := (← w.ctx.get).loadingOverlay
      if !inner && h.isSym kw.with_ && !loadingOverlay then
        if t.size == 2 then
          match t[1]! with
          | .str s =>
            let base := loc.file.getD ByteArray.empty
            let f := resolvePath base s
            w.ctx.modify fun c => { c with srcOvers := c.srcOvers.push f }
            p := p + 1
            continue
          | _ => pure ()
        throw (Error.mkFatalStr loc "with \"path\"")
      else if h.isSym kw.if_ then
        let (thenBody, p1) ← parseLines #[] (p + 1) true
        let (elseBody, p2) ←
          if beginsSym (← get) p1 kw.else_ then
            parseLines #[] (p1 + 1) true
          else
            pure (#[], p1)
        p ← expectEnd p2 loc
        let kind := NodeKind.if_ (t.extract 1 t.size) thenBody elseBody
        out ← addNode out { kind := kind, loc := loc }
      else if h.isSym kw.rule then
        if t.size == 1 then
          let (out', p') ← parseShape out p loc
          out := out'
          p := p'
        else
          let (out', p') ← parseRule out p t loc
          out := out'
          p := p'
      else if h.isSym kw.end_ then
        throw (Error.mkFatalStr loc "stray end")
      else if h.isSym kw.else_ then
        throw (Error.mkFatalStr loc "stray else")
      else
        out ← addStmt out t loc
        p := p + 1
    return (out, p)

  /-- A `rule PATTERN` at line `p0`: one-line (`=> STMT`), block, or guarded arms (`| G`). -/
  partial def parseRule (out : Array NodeId) (p0 : Nat) (t : Array Tok) (loc : Where) : EngineM (Array NodeId × Nat) := do
    let mut p := p0
    let mut arms : Array Arm := #[]
    let pat : Array Pat ←
      match findArrow t with
      | some a =>
        let pat ← parsePattern (t.extract 1 a) loc
        capmark pat none true
        let body ← addStmt #[] (t.extract (a + 1) t.size) loc
        arms := arms.push { guard := #[], body := body, notes := #[] }
        p := p + 1
        pure pat
      | none =>
        let pat ← parsePattern (t.extract 1 t.size) loc
        p := p + 1
        capmark pat none true
        if !beginsOp (← get) p .pipe then
          let (body, p') ← parseLines #[] p true
          p := p'
          arms := arms.push { guard := #[], body := body, notes := #[] }
        else
          while beginsOp (← get) p .pipe do
            let w ← get
            let xline := w.lines[p]!
            let x := xline.toks
            let xw := xline.loc
            let notes := notesAt w p
            match findArrow x with
            | some b =>
              let guard := x.extract 1 b
              let body ← addStmt #[] (x.extract (b + 1) x.size) xw
              arms := arms.push { guard := guard, body := body, notes := notes }
              p := p + 1
            | none =>
              let guard := x.extract 1 x.size
              let (body, p') ← parseLines #[] (p + 1) true
              arms := arms.push { guard := guard, body := body, notes := notes }
              p := p'
        p ← expectEnd p loc
        pure pat
    capmark pat none false
    let w ← get
    let means := w.meant[p0]?
    let notes := notesAt w p0
    let rule : Rule := { pat := pat, arms := arms, older := none, over := false, loc := loc, means := means, notes := notes }
    let r ← modifyGet fun w =>
      let id : RuleId := ⟨w.rules.size⟩
      (id, { w with rules := w.rules.push rule })
    let out' ← addNode out { kind := .rule r, loc := loc }
    return (out', p)

  /-- A shape (`rule` alone on line `p0`): lines up to `=> [if GUARD]`, then the body. -/
  partial def parseShape (out : Array NodeId) (p0 : Nat) (loc : Where) : EngineM (Array NodeId × Nat) := do
    let w ← get
    let mut q? : Option Nat := none
    for q in [p0 + 1 : w.lines.size] do
      if beginsOp w q .arrow then
        q? := some q
        break
    let some q := q?
      | throw (Error.mkFatalStr loc "shape has no =>")
    let mut lines : Array ShapeLine := #[]
    for i in [p0 + 1 : q] do
      let xl := (← get).lines[i]!
      lines ← parseShapeLine xl.toks xl.loc lines
    let validEnds :=
      match lines[0]?, lines.back? with
      | some (.stmt _), some (.stmt _) => true
      | _, _ => false
    if !validEnds then
      throw (Error.mkFatalStr loc "a shape begins and ends with a statement")
    let g := (← get).lines[q]!.toks
    let guard : Array Tok ←
      if g.size == 1 then
        pure #[]
      else if g.size >= 2 && g[1]!.isSym kw.if_ then
        pure (g.extract 2 g.size)
      else
        throw (Error.mkFatalStr loc "expected => or => if E")
    for l in lines do
      capmark l.pats l.many? true
    let (body, p1) ← parseLines #[] (q + 1) true
    let p2 ← expectEnd p1 loc
    for l in lines do
      capmark l.pats l.many? false
    let notes := notesAt (← get) p0
    let shape : Shape := { lines := lines, guard := guard, body := body, older := none, loc := loc, notes := notes }
    let s ← modifyGet fun w =>
      let id : ShapeId := ⟨w.shapes.size⟩
      (id, { w with shapes := w.shapes.push shape })
    let out' ← addNode out { kind := .shape s, loc := loc }
    return (out', p2)
end

end Fiat
