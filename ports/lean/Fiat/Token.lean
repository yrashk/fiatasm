import Fiat.Ids

/-!
Tokens (SPEC 2) and source locations: the lexer's output and every later stage's input.

Layer: L0. Invariants: `Op.all` lists every operator in a fixed order (two-character
operators, one-character ones, then NUL); generated code stores an operator as its index
there. `Tok.id` carries an interned symbol and whether `inst` already scoped it.
-/

namespace Fiat

/-- An operator token (SPEC 2), in fixed index order. -/
inductive Op where
  | arrow    -- =>
  | shl      -- <<
  | shr      -- >>
  | eqEq     -- ==
  | ne       -- !=
  | le       -- <=
  | ge       -- >=
  | minus    -- -
  | plus     -- +
  | star     -- *
  | slash    -- /
  | percent  -- %
  | amp      -- &
  | pipe     -- |
  | caret    -- ^
  | tilde    -- ~
  | bang     -- !
  | lt       -- <
  | gt       -- >
  | assign   -- =
  | lParen   -- (
  | rParen   -- )
  | lBracket -- [
  | rBracket -- ]
  | comma    -- ,
  | colon    -- :
  | dollar   -- $
  | atSign   -- @
  | hash     -- #
  | lBrace   -- {
  | rBrace   -- }
  | question -- ?
  | nul      -- \0
  deriving BEq, Hashable, Ord, Repr, Inhabited, DecidableEq

namespace Op

/-- Every operator, in index order. -/
def all : Array Op := #[
  .arrow, .shl, .shr, .eqEq, .ne, .le, .ge,
  .minus, .plus, .star, .slash, .percent, .amp, .pipe,
  .caret, .tilde, .bang, .lt, .gt, .assign, .lParen,
  .rParen, .lBracket, .rBracket, .comma, .colon, .dollar,
  .atSign, .hash, .lBrace, .rBrace, .question, .nul
]

/-- Position in `Op.all`. -/
def toIndex : Op → Nat
  | .arrow    => 0
  | .shl      => 1
  | .shr      => 2
  | .eqEq     => 3
  | .ne       => 4
  | .le       => 5
  | .ge       => 6
  | .minus    => 7
  | .plus     => 8
  | .star     => 9
  | .slash    => 10
  | .percent  => 11
  | .amp      => 12
  | .pipe     => 13
  | .caret    => 14
  | .tilde    => 15
  | .bang     => 16
  | .lt       => 17
  | .gt       => 18
  | .assign   => 19
  | .lParen   => 20
  | .rParen   => 21
  | .lBracket => 22
  | .rBracket => 23
  | .comma    => 24
  | .colon    => 25
  | .dollar   => 26
  | .atSign   => 27
  | .hash     => 28
  | .lBrace   => 29
  | .rBrace   => 30
  | .question => 31
  | .nul      => 32

/-- The operator at `i` in `Op.all`. -/
def fromIndex? (i : Nat) : Option Op :=
  all[i]?

/-- The operator as written. -/
def asStr : Op → String
  | .arrow    => "=>"
  | .shl      => "<<"
  | .shr      => ">>"
  | .eqEq     => "=="
  | .ne       => "!="
  | .le       => "<="
  | .ge       => ">="
  | .minus    => "-"
  | .plus     => "+"
  | .star     => "*"
  | .slash    => "/"
  | .percent  => "%"
  | .amp      => "&"
  | .pipe     => "|"
  | .caret    => "^"
  | .tilde    => "~"
  | .bang     => "!"
  | .lt       => "<"
  | .gt       => ">"
  | .assign   => "="
  | .lParen   => "("
  | .rParen   => ")"
  | .lBracket => "["
  | .rBracket => "]"
  | .comma    => ","
  | .colon    => ":"
  | .dollar   => "$"
  | .atSign   => "@"
  | .hash     => "#"
  | .lBrace   => "{"
  | .rBrace   => "}"
  | .question => "?"
  | .nul      => "\x00"

/-- The operator as raw bytes (handles NUL cleanly). -/
def asBytes : Op → ByteArray
  | .nul => ByteArray.mk #[0]
  | o    => o.asStr.toUTF8

/-- The two-character operator `a b`, if any. -/
def two? (a b : UInt8) : Option Op :=
  match a, b with
  | 61, 62 => some .arrow -- =>
  | 60, 60 => some .shl   -- <<
  | 62, 62 => some .shr   -- >>
  | 61, 61 => some .eqEq  -- ==
  | 33, 61 => some .ne    -- !=
  | 60, 61 => some .le    -- <=
  | 62, 61 => some .ge    -- >=
  | _, _   => none

/-- The one-character operator `c` (NUL included), if any. -/
def one? (c : UInt8) : Option Op :=
  match c with
  | 45  => some .minus    -- -
  | 43  => some .plus     -- +
  | 42  => some .star     -- *
  | 47  => some .slash    -- /
  | 37  => some .percent  -- %
  | 38  => some .amp      -- &
  | 124 => some .pipe     -- |
  | 94  => some .caret    -- ^
  | 126 => some .tilde    -- ~
  | 33  => some .bang     -- !
  | 60  => some .lt       -- <
  | 62  => some .gt       -- >
  | 61  => some .assign   -- =
  | 40  => some .lParen   -- (
  | 41  => some .rParen   -- )
  | 91  => some .lBracket -- [
  | 93  => some .rBracket -- ]
  | 44  => some .comma    -- ,
  | 58  => some .colon    -- :
  | 36  => some .dollar   -- $
  | 64  => some .atSign   -- @
  | 35  => some .hash     -- #
  | 123 => some .lBrace   -- {
  | 125 => some .rBrace   -- }
  | 63  => some .question -- ?
  | 0   => some .nul      -- \0
  | _   => none

/-- Binding power in expressions: 0 for operators that do not combine two values. -/
def prec : Op → Int32
  | .eqEq | .ne | .lt | .le | .gt | .ge => 1
  | .pipe                               => 2
  | .caret                              => 3
  | .amp                                => 4
  | .shl | .shr                         => 5
  | .plus | .minus                      => 6
  | .star | .slash | .percent           => 7
  | _                                   => 0

end Op

/-- A token. -/
inductive Tok where
  /-- A number; literals wrap to 64 bits. -/
  | num (v : Int64)
  /-- A string literal's raw bytes. -/
  | str (b : ByteArray)
  /-- A name; `isScoped` is true for a `.local` already given its scope by `inst`. -/
  | id (sym : SymId) (isScoped : Bool)
  /-- An operator. -/
  | op (o : Op)
  /-- A position (`$` put in by `inst`). -/
  | pos (v : Int64)
  /-- A multi-token capture put in by `inst`, evaluated as if parenthesised. -/
  | grp (toks : Array Tok)
  deriving Inhabited

namespace Tok

/-- The symbol of a name token. -/
@[inline] def sym? : Tok → Option SymId
  | .id s _ => some s
  | _       => none

/-- True for the name `s`. -/
@[inline] def isSym (t : Tok) (s : SymId) : Bool :=
  match t with
  | .id x _ => x == s
  | _       => false

/-- True for the operator `o`. -/
@[inline] def isOp (t : Tok) (o : Op) : Bool :=
  match t with
  | .op x => x == o
  | _     => false

/-- True for `,`, `[` and `]`: where a group may be spliced in bare. -/
@[inline] def isEdge : Tok → Bool
  | .op .comma | .op .lBracket | .op .rBracket => true
  | _ => false

/-- Token equality, ignoring the scoped flag; the operator `exclude` never matches. -/
partial def same (a b : Tok) (exclude : Option Op := none) : Bool :=
  match a, b with
  | .num p, .num q       => p == q
  | .pos p, .pos q       => p == q
  | .id p _, .id q _     => p == q
  | .op p, .op q         => p == q && some p != exclude
  | .str p, .str q       => p == q
  | .grp p, .grp q       =>
    if p.size != q.size then false
    else Id.run do
      for i in [:p.size] do
        if !same p[i]! q[i]! exclude then
          return false
      return true
  | _, _                 => false

end Tok

/-- Token-array equality (`Tok.same` pairwise). -/
def toksSame (a b : Array Tok) (exclude : Option Op := none) : Bool :=
  if a.size != b.size then false
  else Id.run do
    for i in [:a.size] do
      if !Tok.same a[i]! b[i]! exclude then
        return false
    return true

/-- Token slice equality (`a[off .. off + b.size]` vs `b`). -/
def toksSameAt (a : Array Tok) (off : Nat) (b : Array Tok) (exclude : Option Op := none) : Bool :=
  if off + b.size > a.size then false
  else Id.run do
    for i in [:b.size] do
      if !Tok.same a[off + i]! b[i]! exclude then
        return false
    return true

/-- A source location: file and 1-based line; `none` for synthesised places. -/
structure Where where
  /-- The file, as named when loaded. -/
  file : Option ByteArray := none
  /-- The line, from 1. -/
  line : Int64 := 0
  deriving BEq, Inhabited

end Fiat
