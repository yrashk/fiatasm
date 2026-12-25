import Fiat.World
import Fiat.Parser
import Fiat.Loader
import Fiat.Settle

/-!
Isolated units (SPEC 10.2, fiat0 `load_unit`): `use "path" as NAME` builds the file as a
separate program and exposes its bytes and its exported names.

Layer: L1, run at load time. Invariants: a unit shares only the context (arguments,
file device) with its user; exports are the unit's decreed integer names without `.` or
`~`, added as `let NAME.EXPORT = V` lines in bytewise name order (docs/MODEL.md), never
symbol or hash order (AGENTS rule 5); a unit's diagnostics fail the whole build.
-/

namespace Fiat

mutual
  /-- Load `path` and its includes/units into the current `World`. -/
  partial def load (path : ByteArray) (depth : Nat) : EngineM Unit :=
    loadWith loadUnit path depth

  /-- Build the unit at `path` and bind it to `prefixSym`; its exports become lines at `loc`. -/
  partial def loadUnit (path : ByteArray) (prefixSym : SymId) (depth : Nat) (loc : Where) : EngineM Unit := do
    let ctxRef := (← get).ctx
    let first := (← ctxRef.get).srcOvers.size
    let outer := (← ctxRef.get).loadingOverlay
    ctxRef.modify fun c => { c with loadingOverlay := false }
    let u0 := World.new ctxRef
    let runUnit : EngineM Unit := do
      load path depth
      let (top, _) ← parseLines #[] 0 false
      -- the unit's own `with` overlays apply inside it only (SPEC 10.2)
      let files ← ctxRef.modifyGet fun c =>
        let fs := c.srcOvers.extract first c.srcOvers.size
        (fs, { c with srcOvers := c.srcOvers.extract 0 first, loadingOverlay := true })
      let mut over : Array NodeId := #[]
      for p in files do
        modify fun w => { w with lines := #[], meant := {}, notes := {} }
        load p 0
        let (over', _) ← parseLines over 0 false
        over := over'
      ctxRef.modify fun c => { c with loadingOverlay := outer }
      let lastover ← linkProgram over
      settle top lastover
    let res ← liftM (runUnit.run u0).run
    match res with
    | .error e =>
      ctxRef.modify fun c => { c with loadingOverlay := outer }
      throw e
    | .ok ((), u) =>
      if !u.errs.isEmpty then
        throw (.diagnostics u.errs)
      modify fun w =>
        { w with syms := w.syms.modify prefixSym.idx fun sym => { sym with unitBytes := some u.out } }
      let mut exports : Array (ByteArray × IntVal) := #[]
      for s in u.syms do
        if s.round == u.round && !bytesContains s.name 46 && !bytesContains s.name 126 then -- '.' and '~'
          match s.val with
          | .int iv => exports := exports.push (s.name, iv)
          | _       => pure ()
      exports := exports.qsort fun a b => bytesCompare a.1 b.1 == .lt
      let prefixName := (← get).syms[prefixSym.idx]!.name
      let dot : ByteArray := ByteArray.mk #[46]
      for (name, iv) in exports do
        let q := prefixName ++ dot ++ name
        let qSym ← sy q
        let mut ts : Array Tok := #[.id kw.let_ false, .id qSym false]
        if let some c := iv.cls then
          let cSym ← sy u.syms[c.idx]!.name
          ts := ts.push (.op .colon)
          ts := ts.push (.id cSym false)
        ts := ts.push (.op .assign)
        ts := ts.push (.num iv.v)
        modify fun w => { w with lines := w.lines.push { toks := ts, loc := loc } }
end

end Fiat
