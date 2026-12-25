import Fiat.World
import Fiat.Parser
import Fiat.Loader
import Fiat.Unit
import Fiat.Settle

/-!
High-level engine entry points: load, parse, link, append, settle, assemble.

Layer: L1–L2 facade. Load, link and run are separate (`loadProgram` / `linkWorld` /
`parseProgram` / `settleProgram` / `runProgram` / `appendSource` / `assemble`), matching
`ports/rust/src/lib.rs` and `docs/PORTS.md`.
-/

namespace Fiat

/-- A loaded (unlinked) program: world, top-level nodes, overlay nodes. -/
structure Loaded where
  world : World
  top   : Array NodeId
  over  : Array NodeId

/-- A parsed and linked program, ready to settle or inspect. -/
structure Parsed where
  world    : World
  top      : Array NodeId
  over     : Array NodeId
  lastover : Option ShapeId

/-- Load and parse a program and its overlays without linking or running. -/
def loadProgram
    (path : ByteArray)
    (args : Array ByteArray := #[])
    (overlays : Array ByteArray := #[])
    (read : Option Reader := none)
    : IO (Except Error Loaded) := do
  let ctxRef ← IO.mkRef ({ read := read.getD readFile } : Ctx)
  let w0 := World.new ctxRef
  let act : EngineM (Array NodeId × Array NodeId) := do
    load path 0
    let (top, _) ← parseLines #[] 0 false
    ctxRef.modify fun c => { c with args := args, loadingOverlay := true }
    let srcOvers := (← ctxRef.get).srcOvers
    let files := srcOvers ++ overlays
    let mut over : Array NodeId := #[]
    for p in files do
      modify fun w => { w with lines := #[], meant := {}, notes := {} }
      load p 0
      let (over', _) ← parseLines over 0 false
      over := over'
    ctxRef.modify fun c => { c with loadingOverlay := false }
    return (top, over)
  match ← (act.run w0).run with
  | .error e => return .error e
  | .ok ((top, over), w) => return .ok { world := w, top := top, over := over }

/-- Put overlay rules and shapes above the program's (SPEC 12). Returns `(lastover, world')`. -/
def linkWorld (w : World) (over : Array NodeId) : IO (Except Error (Option ShapeId × World)) :=
  ((linkProgram over).run w).run

/-- Load, parse and link a program and its overlays without running it. -/
def parseProgram
    (path : ByteArray)
    (args : Array ByteArray := #[])
    (overlays : Array ByteArray := #[])
    (read : Option Reader := none)
    : IO (Except Error Parsed) := do
  match ← loadProgram path args overlays read with
  | .error e => return .error e
  | .ok loaded =>
    match ← linkWorld loaded.world loaded.over with
    | .error e => return .error e
    | .ok (lastover, w) =>
      return .ok { world := w, top := loaded.top, over := loaded.over, lastover := lastover }

/-- Settle a linked program, returning both the output image and the final `World`
    (retaining `w.trace`, `w.syms`, etc. for L3 queries). -/
def settleProgram
    (w : World)
    (top : Array NodeId)
    (lastover : Option ShapeId)
    : IO (Except Error (ByteArray × World)) := do
  match ← ((settle top lastover).run w).run with
  | .error e => return .error e
  | .ok ((), w') =>
    if !w'.errs.isEmpty then
      return .error (.diagnostics w'.errs)
    return .ok (w'.out, w')

/-- Settle a linked program and return its output image. -/
def runProgram
    (w : World)
    (top : Array NodeId)
    (lastover : Option ShapeId)
    : IO (Except Error ByteArray) := do
  match ← settleProgram w top lastover with
  | .error e       => return .error e
  | .ok (out, _)   => return .ok out

/-- Parse Fiat source `src` under virtual filename `name` and append its top-level nodes
    to `top`. Any `include` or `use` resolves through `w`'s existing reader. -/
def appendSource
    (w : World)
    (top : Array NodeId)
    (name : ByteArray)
    (src : ByteArray)
    : IO (Except Error (Array NodeId × World)) := do
  let prevRead := (← w.ctx.get).read
  let wrappedRead : Reader := fun p => do
    if p == name then return some src
    else prevRead p
  w.ctx.modify fun c => { c with read := wrappedRead }
  let w1 := { w with lines := #[], meant := {}, notes := {} }
  let act : EngineM (Array NodeId) := do
    load name 0
    let (top', _) ← parseLines top 0 false
    return top'
  let res ← (act.run w1).run
  w.ctx.modify fun c => { c with read := prevRead }
  return res

/-- Assemble the file at `path` with extra arguments and overlay files. Returns the image. -/
def assemble
    (path : ByteArray)
    (args : Array ByteArray := #[])
    (overlays : Array ByteArray := #[])
    (read : Option Reader := none)
    : IO (Except Error ByteArray) := do
  match ← parseProgram path args overlays read with
  | .error e => return .error e
  | .ok p    => runProgram p.world p.top p.lastover

end Fiat
