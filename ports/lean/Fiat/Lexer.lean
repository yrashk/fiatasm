import Fiat.World

/-!
The lexer (SPEC 2, fiat0 `lex`): one source line to tokens.

Layer: L0. Invariants: number literals wrap to 64 bits (`-9223372036854775808` is `-`
applied to a wrapped literal); `;` starts a comment; names are interned as they are read.
-/

namespace Fiat

/-- A name character: ASCII alphanumeric, `_`, or `.`. -/
@[inline] private def isIdChar (c : UInt8) : Bool :=
  (48 <= c && c <= 57) || (65 <= c && c <= 90) || (97 <= c && c <= 122) || c == 95 || c == 46

/-- ASCII digit `0`..`9`. -/
@[inline] private def isDigit (c : UInt8) : Bool :=
  48 <= c && c <= 57

/-- The digit value of `c` in base 16, or 99. -/
@[inline] private def hexDigit (c : UInt8) : UInt32 :=
  if 48 <= c && c <= 57 then (c - 48).toUInt32
  else if 97 <= c && c <= 102 then (c - 87).toUInt32
  else if 65 <= c && c <= 70 then (c - 55).toUInt32
  else 99

/-- Lex one source line into tokens; `loc` places any fatal error. -/
def lexLine (s : ByteArray) (loc : Where) : EngineM (Array Tok) := do
  let mut out : Array Tok := #[]
  let mut i : Nat := 0
  let e : Nat := s.size
  while i < e do
    let c := s.get! i
    if c == 32 || c == 9 || c == 13 then -- ' ', '\t', '\r'
      i := i + 1
    else if c == 59 then -- ';'
      break
    else if isDigit c then
      let mut base : UInt32 := 10
      let mut d : Nat := i
      if c == 48 && i + 2 < e && (s.get! (i + 1) ||| 32) == 120 &&
          (hexDigit (s.get! (i + 2)) < 16 || s.get! (i + 2) == 95) then
        base := 16
        d := i + 2
      else if c == 48 && i + 2 < e && (s.get! (i + 1) ||| 32) == 98 &&
          (s.get! (i + 2) == 48 || s.get! (i + 2) == 49 || s.get! (i + 2) == 95) then
        base := 2
        d := i + 2
      let mut v : UInt64 := 0
      while d < e && (s.get! d == 95 || hexDigit (s.get! d) < base) do
        let ch := s.get! d
        if ch != 95 then
          v := v * base.toUInt64 + (hexDigit ch).toUInt64
        d := d + 1
      out := out.push (.num v.toInt64)
      i := d
    else if isIdChar c then
      let b := i
      while i < e && isIdChar (s.get! i) do
        i := i + 1
      let sym ← sy (s.extract b i)
      out := out.push (.id sym false)
    else if c == 34 then -- '"'
      let mut j := i + 1
      while j < e && s.get! j != 34 do
        j := j + 1
      if j >= e then
        throw (Error.mkFatalStr loc "bad character '\"'")
      out := out.push (.str (s.extract (i + 1) j))
      i := j + 1
    else if c == 39 && i + 2 < e && s.get! (i + 1) != 39 && s.get! (i + 2) == 39 then -- '\''
      out := out.push (.num (s.get! (i + 1)).toUInt64.toInt64)
      i := i + 3
    else
      let twoOp := if i + 1 < e then Op.two? c (s.get! (i + 1)) else none
      match twoOp with
      | some op =>
        out := out.push (.op op)
        i := i + 2
      | none =>
        match Op.one? c with
        | some op =>
          out := out.push (.op op)
          i := i + 1
        | none =>
          throw (Error.mkFatalStr loc "bad character")
  return out

end Fiat
