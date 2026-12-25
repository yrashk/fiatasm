import Std.Data.HashMap
import Fiat.Ids
import Fiat.Token
import Fiat.Error

/-!
The world: interned symbols, the parsed model and the state settling mutates.

Layer: L1 data (rules, shapes, nodes, meanings, extras) and L2 state (decrees, ghosts,
output, diagnostics). Invariants: keywords are the first symbols every world interns, in
`kw.names` order, so the `kw` constants hold in every world (units and generated programs
included); every value is a wrapping `Int64`; hash maps are only looked up, never iterated
into output (AGENTS rule 5).
-/

namespace Fiat

-- Keyword symbols: the same ids in every world.
namespace kw

/-- Keyword spellings, in id order; a world interns them first. -/
def names : Array String := #[
  "end", "else", "if", "rule", "let", "emit",
  "fill", "org", "assert", "ghost", "next",
  "include", "with", "use", "as", "bytes",
  "known", "has", "last", "fits", "len", "file",
  "arg", "means", "state", "slice"
]

def end_     : SymId := ⟨0⟩
def else_    : SymId := ⟨1⟩
def if_      : SymId := ⟨2⟩
def rule     : SymId := ⟨3⟩
def let_     : SymId := ⟨4⟩
def emit     : SymId := ⟨5⟩
def fill     : SymId := ⟨6⟩
def org      : SymId := ⟨7⟩
def assert   : SymId := ⟨8⟩
def ghost    : SymId := ⟨9⟩
def next     : SymId := ⟨10⟩
def include_ : SymId := ⟨11⟩
def with_   : SymId := ⟨12⟩
def use     : SymId := ⟨13⟩
def as_     : SymId := ⟨14⟩
def bytes   : SymId := ⟨15⟩
def known   : SymId := ⟨16⟩
def has     : SymId := ⟨17⟩
def last    : SymId := ⟨18⟩
def fits    : SymId := ⟨19⟩
def len     : SymId := ⟨20⟩
def file    : SymId := ⟨21⟩
def arg     : SymId := ⟨22⟩
def means   : SymId := ⟨23⟩
def state   : SymId := ⟨24⟩
def slice   : SymId := ⟨25⟩
/-- The empty name, the scope outside any label. -/
def empty   : SymId := ⟨26⟩

end kw

/-- A known integer: its value, whether it is a position (SPEC 6) and its class. -/
structure IntVal where
  v   : Int64
  pos : Bool := false
  cls : Option SymId := none
  deriving BEq, Inhabited

/-- A value: unknown, an integer, or a byte string. -/
inductive Val where
  /-- Not known this round. -/
  | unknown
  /-- An integer. -/
  | int (i : IntVal)
  /-- A byte string. -/
  | bytes (b : ByteArray)
  deriving BEq, Inhabited

namespace Val

@[inline] def num (v : Int64) : Val :=
  .int { v := v, pos := false, cls := none }

@[inline] def flag (b : Bool) : Val :=
  num (if b then 1 else 0)

@[inline] def asInt? : Val → Option IntVal
  | .int i => some i
  | _      => none

@[inline] def asInt64? : Val → Option Int64
  | .int i => some i.v
  | _      => none

@[inline] def unclassed : Val → Val
  | .int i => .int { i with cls := none }
  | v      => v

end Val

/-- One element of a rule or shape pattern. -/
inductive Pat where
  /-- A token that must be there. -/
  | lit (tok : Tok)
  /-- A capture, optionally of a class. -/
  | cap (name : SymId) (cls : Option SymId)
  deriving Inhabited

/-- Annotations (SPEC 13) in source order, each a token list starting with `@`. -/
abbrev Notes := Array (Array Tok)

/-- One arm of a rule: a guard (empty for none) and its body. -/
structure Arm where
  /-- Guard tokens; empty for an unguarded arm. -/
  guard : Array Tok := #[]
  /-- Body nodes. -/
  body  : Array NodeId := #[]
  /-- Annotations on the arm's `|` line, inert (SPEC 13). -/
  notes : Notes := #[]
  deriving Inhabited

/-- A rule (SPEC 3). -/
structure Rule where
  /-- The pattern; its first element is the literal head. -/
  pat   : Array Pat
  /-- Arms in source order. -/
  arms  : Array Arm
  /-- The next older rule with the same head (rebuilt each round). -/
  older : Option RuleId := none
  /-- True for an overlay rule (SPEC 12). -/
  over  : Bool := false
  /-- Where the rule begins. -/
  loc   : Where := {}
  /-- Its attached meaning (SPEC 15); never runs. -/
  means : Option MeaningId := none
  /-- Annotations on the rule's header line, inert (SPEC 13). -/
  notes : Notes := #[]
  deriving Inhabited

/-- The head symbol of a pattern (a literal name, as `parsePattern` guarantees). -/
def patHead (p : Array Pat) : SymId :=
  match p[0]? with
  | some (Pat.lit (Tok.id h _)) => h
  | _ => kw.empty

def Rule.head (r : Rule) : SymId :=
  patHead r.pat

/-- A meaning (SPEC 15): what a statement does, for tools; the engine never runs it. -/
structure Meaning where
  /-- The pattern of a standalone meaning; `none` when attached to its rule. -/
  pat   : Option (Array Pat) := none
  /-- Token lines of its body, nested `if`/`else`/`end` included. -/
  lines : Array (Array Tok) := #[]
  /-- Where it begins. -/
  loc   : Where := {}
  deriving Inhabited

/-- What loading records for tools besides the program, in load order. -/
inductive Extra where
  /-- A `state` or `slice` declaration: its keyword, the tokens after it, where. -/
  | decl (kw : SymId) (toks : Array Tok) (loc : Where)
  /-- A standalone or unattached meaning. -/
  | means (id : MeaningId)
  deriving Inhabited

/-- An exclusion on a gap (SPEC 7): no gap line may match it. -/
inductive NotPat where
  /-- `! has NAME`: no gap line mentions the capture NAME. -/
  | has (sym : SymId)
  /-- `! PATTERN`: no gap line matches PATTERN consistently with the captures. -/
  | pat (p : Array Pat)
  deriving Inhabited

/-- One line of a shape. -/
inductive ShapeLine where
  /-- A statement matching a pattern. -/
  | stmt (p : Array Pat)
  /-- `NAME... LO, HI`: between LO and HI statements, with exclusions in reverse source order. -/
  | gap (name : SymId) (lo : Int64) (hi : Int64) (nots : Array NotPat)
  /-- `NAME...`: an open block up to the next line's match, nesting on the first line's. -/
  | block (name : SymId)
  deriving Inhabited

namespace ShapeLine

def pats : ShapeLine → Array Pat
  | .stmt p => p
  | _       => #[]

def many? : ShapeLine → Option SymId
  | .stmt _        => none
  | .gap n _ _ _   => some n
  | .block n       => some n

end ShapeLine

/-- A shape (SPEC 7): a statement window rewritten as a whole. -/
structure Shape where
  /-- Lines; the first and last are statements. -/
  lines : Array ShapeLine
  /-- Guard tokens; empty for none. -/
  guard : Array Tok := #[]
  /-- Body nodes. -/
  body  : Array NodeId := #[]
  /-- The next older shape to try (rebuilt each round). -/
  older : Option ShapeId := none
  /-- Where it begins. -/
  loc   : Where := {}
  /-- Annotations on the shape's `rule` line, inert (SPEC 13). -/
  notes : Notes := #[]
  deriving Inhabited

def Shape.head (s : Shape) : SymId :=
  match s.lines[0]? with
  | some l => patHead l.pats
  | none   => kw.empty

/-- What a node is. -/
inductive NodeKind where
  /-- A statement. -/
  | stmt (toks : Array Tok)
  /-- `if COND` ... `else` ... `end`. -/
  | if_ (cond : Array Tok) (thenBody : Array NodeId) (elseBody : Array NodeId)
  /-- A rule definition. -/
  | rule (id : RuleId)
  /-- A shape definition. -/
  | shape (id : ShapeId)
  deriving Inhabited

/-- A parsed node and where it came from. -/
structure Node where
  kind : NodeKind
  loc  : Where := {}
  deriving Inhabited

@[inline] def Node.stmt? (n : Node) : Option (Array Tok) :=
  match n.kind with
  | .stmt t => some t
  | _       => none

/-- Serves a file's contents by path, or `none` if it cannot be read. -/
abbrev Reader := ByteArray → IO (Option ByteArray)

/-- Reads `p` from the file system. -/
def readFile (p : ByteArray) : IO (Option ByteArray) := do
  match String.fromUTF8? p with
  | none => return none
  | some s =>
    try
      let data ← IO.FS.readBinFile (System.FilePath.mk s)
      return some data
    catch _ =>
      return none

/-- What a world shares with the units it loads: arguments, source overlays and the file device. -/
structure Ctx where
  /-- `arg(i)` values. -/
  args           : Array ByteArray := #[]
  /-- Overlays named by `with "path"` in the source, in order. -/
  srcOvers       : Array ByteArray := #[]
  /-- True while overlays load (`with` is then an ordinary word). -/
  loadingOverlay : Bool := false
  /-- The file device. -/
  read           : Reader := readFile

/-- A ghost memory cell (SPEC 5.2). -/
structure Cell where
  v     : Val := .unknown
  last  : Val := .unknown
  round : Int64 := 0
  deriving Inhabited

/-- A lexed source line awaiting parsing. -/
structure SrcLine where
  toks : Array Tok
  loc  : Where
  deriving Inhabited

mutual
  /-- What a capture holds. -/
  inductive Bound where
    /-- Tokens of a statement. -/
    | toks (ts : Array Tok)
    /-- Statements of a shape's gap or block. -/
    | items (its : Array Item)

  /-- A persistent list of captures, newest first. -/
  inductive Caps where
    | nil
    | cons (name : SymId) (bound : Bound) (next : Caps)

  /-- A statement queued for execution: its node, captures, `$` and invocation path. -/
  inductive Item where
    | mk (node : NodeId) (caps : Caps) (d : Option Int64) (path : String)
end

instance : Inhabited Bound := ⟨.toks #[]⟩
instance : Inhabited Caps := ⟨.nil⟩
instance : Inhabited Item := ⟨.mk ⟨0⟩ .nil none ""⟩

@[inline] def Item.node : Item → NodeId | .mk n _ _ _ => n
@[inline] def Item.caps : Item → Caps | .mk _ c _ _ => c
@[inline] def Item.d : Item → Option Int64 | .mk _ _ d _ => d
@[inline] def Item.path : Item → String | .mk _ _ _ p => p

/-- Instantiated lines of the items a window is fitting, by index (docs/PORTS.md speed deviation). -/
structure LineCache where
  lines : Array (UInt64 × Option (Array Tok)) := #[]
  gen   : UInt64 := 0
  deriving Inhabited

/-- What a trace frame records: a statement as instantiated, or a shape and how many statements it took. -/
inductive TraceStep where
  | stmt (toks : Array Tok)
  | shape (id : ShapeId) (covers : Nat)
  deriving Inhabited

/-- One statement or shape application in the expansion tree (L3 query hook). -/
structure TraceFrame where
  step  : TraceStep
  atPos : Int64
  out0  : Nat
  out1  : Nat
  rule  : Option (RuleId × Nat) := none
  kids  : Array Nat := #[]
  place : Option Where := none
  deriving Inhabited

/-- The expansion tree of the round that runs; a new round's first root drops the last. -/
structure Trace where
  frames : Array TraceFrame := #[]
  stack  : Array Nat := #[]
  roots  : Array Nat := #[]
  round  : Int64 := 0
  deriving Inhabited

/-- An interned name and everything keyed by it. -/
structure Sym where
  /-- The spelling. -/
  name       : ByteArray := ByteArray.empty
  /-- The decreed value. -/
  val        : Val := .unknown
  /-- The value decreed in the previous round, to detect change. -/
  old        : Val := .unknown
  /-- The round of the last decree; 0 for never. -/
  round      : Int64 := 0
  /-- Newest program rule with this head (valid in round `rulesRound`). -/
  rules      : Option RuleId := none
  /-- Newest overlay rule with this head. -/
  over       : Option RuleId := none
  /-- The round `rules` was linked in. -/
  rulesRound : Int64 := 0
  /-- Declared a ghost (SPEC 5.2). -/
  ghost      : Bool := false
  /-- Currently a capture name of the rule being parsed. -/
  captured   : Bool := false
  /-- The ghost register's value. -/
  gval       : Val := .unknown
  /-- The ghost register's value at the end of the previous round. -/
  glast      : Val := .unknown
  /-- The round `gval` was set in. -/
  ground     : Int64 := 0
  /-- The flow (label region) `gval` was set in. -/
  gflow      : Int64 := 0
  /-- Ratchet floor (SPEC 4.4) when this symbol names an invocation (`^CELL.PATH`). -/
  floor      : Int64 := 0
  /-- The image of the `use` unit this name stands for. -/
  unitBytes  : Option ByteArray := none
  deriving Inhabited

/-- Interned symbols, the parsed model, and the state of settling. -/
structure World where
  /-- Shared with units: arguments, overlays, file device. -/
  ctx          : IO.Ref Ctx
  /-- Symbols by id. -/
  syms         : Array Sym := #[]
  /-- Nodes by id, children before parents. -/
  nodes        : Array Node := #[]
  /-- Rules by id. -/
  rules        : Array Rule := #[]
  /-- Shapes by id. -/
  shapes       : Array Shape := #[]
  /-- Meanings by id. -/
  meanings     : Array Meaning := #[]
  /-- State, slice and standalone or unattached meanings, in load order. -/
  extras       : Array Extra := #[]
  /-- The image of the last round. -/
  out          : ByteArray := ByteArray.empty
  /-- Diagnostics of the last round. -/
  errs         : Array ByteArray := #[]
  tab          : Std.HashMap ByteArray SymId := Std.HashMap.emptyWithCapacity 256
  lines        : Array SrcLine := #[]
  /-- Index of a rule header line in `lines` -> its attached meaning; cleared with `lines`. -/
  meant        : Std.HashMap Nat MeaningId := Std.HashMap.emptyWithCapacity 64
  /-- Index of a line in `lines` -> the annotations stacked above it; cleared with `lines`. -/
  notes        : Std.HashMap Nat Notes := Std.HashMap.emptyWithCapacity 64
  files        : Std.HashMap ByteArray (Option ByteArray) := Std.HashMap.emptyWithCapacity 16
  cells        : Std.HashMap (SymId × Int64) Cell := Std.HashMap.emptyWithCapacity 32
  cellKeys     : Array (SymId × Int64) := #[]
  loc          : Where := {}
  round        : Int64 := 0
  changed      : Bool := false
  moved        : Bool := false
  ndecreed     : Int64 := 0
  flow         : Int64 := 0
  lastNdecreed : Int64 := 0
  pos          : Int64 := 0
  org          : Option Int64 := none
  shapesHead   : Option ShapeId := none
  overshapes   : Option ShapeId := none
  lc           : LineCache := {}
  scope        : SymId := kw.empty
  cellIdx      : Nat := 0
  count        : Int64 := 0
  dyn          : String := ""
  under        : Option RuleId := none
  /-- The expansion tree being recorded while answering a query (L3); `none` otherwise. -/
  trace        : Option Trace := none

/-- Engine monad: linear `World` state with fallible `Error` and `IO` for file reads. -/
abbrev EngineM := StateT World (ExceptT Error IO)

namespace World

/-- Intern `s` in `w`, returning `(id, w')`. -/
def intern (w : World) (s : ByteArray) : SymId × World :=
  match w.tab[s]? with
  | some id => (id, w)
  | none =>
    let id : SymId := ⟨w.syms.size⟩
    let syms := w.syms.push { name := s }
    let tab := w.tab.insert s id
    (id, { w with syms := syms, tab := tab })

/-- An empty world sharing `ctx`; keywords interned. -/
def new (ctx : IO.Ref Ctx) : World := Id.run do
  let mut w : World := { ctx := ctx }
  for k in kw.names do
    let (_, w') := w.intern k.toUTF8
    w := w'
  let (_, w') := w.intern ByteArray.empty
  return w'

/-- The spelling of `s`. -/
@[inline] def nameOf (w : World) (s : SymId) : ByteArray :=
  w.syms[s.idx]!.name

/-- True for a run name (`NAME...`). -/
@[inline] def many (w : World) (s : SymId) : Bool :=
  let n := w.syms[s.idx]!.name
  n.size > 3 &&
    n.get! (n.size - 3) == 46 &&
    n.get! (n.size - 2) == 46 &&
    n.get! (n.size - 1) == 46

/-- Record a diagnostic at the current statement (fiat0 `ERR`). -/
def addErr (w : World) (m : ByteArray) : World :=
  let f := w.loc.file.getD ByteArray.empty
  let msg := f ++ (s!":{w.loc.line}: ").toUTF8 ++ m
  { w with errs := w.errs.push msg }

end World

/-- Intern `s` in the current `World`. -/
@[inline] def sy (s : ByteArray) : EngineM SymId :=
  modifyGet fun w => w.intern s

/-- Record a diagnostic at the current statement. -/
@[inline] def recordErr (m : ByteArray) : EngineM Unit :=
  modify fun w => w.addErr m

/-- Record a string diagnostic at the current statement. -/
@[inline] def recordErrStr (m : String) : EngineM Unit :=
  modify fun w => w.addErr m.toUTF8

/-- ByteArray helpers. -/
def bytesContains (b : ByteArray) (c : UInt8) : Bool := Id.run do
  for i in [:b.size] do
    if b.get! i == c then return true
  return false

def bytesCompare (a b : ByteArray) : Ordering := Id.run do
  let n := min a.size b.size
  for i in [:n] do
    let x := a.get! i
    let y := b.get! i
    if x < y then return .lt
    if x > y then return .gt
  return compare a.size b.size

end Fiat
