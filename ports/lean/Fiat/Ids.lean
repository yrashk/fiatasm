/-!
Typed ids for the arenas in `World`.

Layer: shared by every stage. Rules, shapes, nodes, meanings and symbols live in
`Array` arenas inside `World` and refer to each other by typed id so a `RuleId`
cannot accidentally index shapes.
-/

namespace Fiat

/-- An interned symbol id (`World.syms`). -/
structure SymId where
  idx : Nat
  deriving BEq, Hashable, Ord, Repr, Inhabited, DecidableEq

/-- A parsed node id (`World.nodes`). -/
structure NodeId where
  idx : Nat
  deriving BEq, Hashable, Ord, Repr, Inhabited, DecidableEq

/-- A rule id (`World.rules`). -/
structure RuleId where
  idx : Nat
  deriving BEq, Hashable, Ord, Repr, Inhabited, DecidableEq

/-- A shape id (`World.shapes`). -/
structure ShapeId where
  idx : Nat
  deriving BEq, Hashable, Ord, Repr, Inhabited, DecidableEq

/-- A meaning id (`World.meanings`). -/
structure MeaningId where
  idx : Nat
  deriving BEq, Hashable, Ord, Repr, Inhabited, DecidableEq

end Fiat
