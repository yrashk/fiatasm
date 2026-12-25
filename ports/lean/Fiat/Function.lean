/-
  Standalone `.meaning` parser and interpreter for `--eval-meaning`.
  See `docs/FUNCTIONS.md` and `ports/rust/src/function.rs`.

  Limits enforced:
  - Input: ASCII without NUL, at most 65,536 bytes
  - Line: at most 1,024 bytes (excluding LF)
  - Tokens: at most 32 per line, at most 63 bytes per token
  - Parameters: at most 6
  - Bindings: at most 32 simultaneous (12 in functions that make calls)
  - Nesting: at most 32 blocks
  - Records: at most 256 per function
  - Module: 1 to 16 uniquely named scalar functions
  - Execution: 100,000-record budget shared across all frames
  - Byte buffers / maps: at most 32,768 bytes
-/

namespace Fiat.Function

/-- Operand value: register slot index or 64-bit unsigned immediate. -/
inductive Value where
  | reg (idx : Nat)
  | imm (val : UInt64)
  deriving Repr, BEq, Inhabited

/-- Evaluate a `Value` against a register file. -/
@[inline]
def Value.get (v : Value) (regs : Array UInt64) : UInt64 :=
  match v with
  | .reg i => regs[i]!
  | .imm n => n

/-- Scalar binary (or copy) operation. -/
inductive Op where
  | copy | add | sub | mul | band | bor | bxor | div | mod
  | shl | shr | eq | ne | lt | le | gt | ge
  deriving Repr, BEq, Inhabited

/-- Parse a binary operator token. -/
def parseBinOp (s : String) : Option Op :=
  match s with
  | "+"  => some .add
  | "-"  => some .sub
  | "*"  => some .mul
  | "&"  => some .band
  | "|"  => some .bor
  | "^"  => some .bxor
  | "/"  => some .div
  | "%"  => some .mod
  | "<<" => some .shl
  | ">>" => some .shr
  | "==" => some .eq
  | "!=" => some .ne
  | "<"  => some .lt
  | "<=" => some .le
  | ">"  => some .gt
  | ">=" => some .ge
  | _    => none

/-- Lowered interpreter instruction record. -/
inductive Inst where
  | set (op : Op) (dst : Nat) (a : Value) (b : Value)
  | test (cond : Value) (target : Nat)
  | jump (target : Nat)
  | ret (val : Value)
  | call (dst : Nat) (callee : Nat) (args : Array Nat)
  | load (dst : Nat) (off : Nat) (width : Nat)
  | store (val : Value) (off : Nat) (width : Nat)
  | advance (amount : Nat)
  | map (op : UInt8)
  deriving Repr, Inhabited

/-- Parsed function unit. -/
structure Unit where
  name : String
  argc : Nat
  code : Array Inst
  isBuffer : Bool
  deriving Repr, Inhabited

@[inline]
private def isAsciiAlpha (b : UInt8) : Bool :=
  (b >= 65 && b <= 90) || (b >= 97 && b <= 122)

@[inline]
private def isAsciiDigit (b : UInt8) : Bool :=
  b >= 48 && b <= 57

@[inline]
private def isAsciiAlnum (b : UInt8) : Bool :=
  isAsciiAlpha b || isAsciiDigit b

@[inline]
private def hexDigitVal (b : UInt8) : Option Nat :=
  if b >= 48 && b <= 57 then some (b.toNat - 48)
  else if b >= 97 && b <= 102 then some (b.toNat - 87)
  else if b >= 65 && b <= 70 then some (b.toNat - 55)
  else none

private def u64Limit : Nat := 18446744073709551616 -- 2^64

/-- Parse a decimal or `0x`-prefixed hexadecimal 64-bit unsigned integer (max 63 bytes). -/
def parseNumber (s : String) : Option UInt64 := Id.run do
  let bs := s.toUTF8
  if bs.size == 0 || bs.size > 63 then
    return none
  if bs.size >= 2 && bs[0]! == 48 && bs[1]! == 120 then -- "0x"
    if bs.size == 2 then
      return none
    let mut acc : Nat := 0
    for i in [2:bs.size] do
      match hexDigitVal bs[i]! with
      | none => return none
      | some d =>
        acc := acc * 16 + d
        if acc >= u64Limit then
          return none
    return some acc.toUInt64
  else
    let mut acc : Nat := 0
    for i in [:bs.size] do
      let b := bs[i]!
      if !isAsciiDigit b then
        return none
      acc := acc * 10 + (b.toNat - 48)
      if acc >= u64Limit then
        return none
    return some acc.toUInt64

/-- Check whether `s` is a valid non-keyword identifier. -/
def isName (s : String) : Bool :=
  if s == "if" || s == "else" || s == "while" || s == "end" ||
     s == "return" || s == "meaning" || s == "u64" then
    false
  else
    let bs := s.toUTF8
    if bs.size == 0 then
      false
    else
      let b0 := bs[0]!
      if !(isAsciiAlpha b0 || b0 == 95) then
        false
      else
        Id.run do
          for i in [1:bs.size] do
            let b := bs[i]!
            if !(isAsciiAlnum b || b == 95) then
              return false
          return true

@[inline]
private def isTwoCharOp (a b : UInt8) : Bool :=
  (a == 45 && b == 62) || -- ->
  (a == 60 && b == 60) || -- <<
  (a == 62 && b == 62) || -- >>
  (a == 61 && b == 61) || -- ==
  (a == 33 && b == 61) || -- !=
  (a == 60 && b == 61) || -- <=
  (a == 62 && b == 61)    -- >=

/-- Tokenize a single ASCII line (excluding LF). Enforces 1024B line, 63B token, 32 tokens. -/
private def tokenizeLine (line : String) : Option (Array String) := Id.run do
  let bs := line.toUTF8
  if bs.size > 1024 then
    return none
  let mut toks : Array String := #[]
  let mut i : Nat := 0
  while i < bs.size do
    let c := bs[i]!
    if c == 59 then -- ';'
      break
    if c == 32 || c == 9 || c == 13 then -- ' ', '\t', '\r'
      i := i + 1
      continue
    let n : Nat :=
      if i + 1 < bs.size && isTwoCharOp c bs[i + 1]! then
        2
      else
        Id.run do
          let mut k : Nat := 0
          while i + k < bs.size do
            let ch := bs[i + k]!
            if isAsciiAlnum ch || ch == 95 then
              k := k + 1
            else
              break
          return if k == 0 then 1 else k
    if n > 63 || toks.size == 32 then
      return none
    let slice := bs.extract i (i + n)
    toks := toks.push (String.fromUTF8! slice)
    i := i + n
  return some toks

/-- Check that `bs` is pure ASCII without NUL and at most 65,536 bytes. -/
private def isValidAsciiBytes (bs : ByteArray) : Bool := Id.run do
  if bs.size > 65536 then
    return false
  for i in [:bs.size] do
    let b := bs[i]!
    if b == 0 || b >= 128 then
      return false
  return true

/-- Split `s` on every occurrence of non-empty ASCII separator `sep`. -/
private def splitBySubstr (s sep : String) : Array String := Id.run do
  let bs := s.toUTF8
  let sb := sep.toUTF8
  if sb.size == 0 then
    return #[s]
  let mut out : Array String := #[]
  let mut start : Nat := 0
  let mut i : Nat := 0
  while i + sb.size <= bs.size do
    let mut matched := true
    for j in [:sb.size] do
      if bs[i + j]! != sb[j]! then
        matched := false
        break
    if matched then
      out := out.push (String.fromUTF8! (bs.extract start i))
      i := i + sb.size
      start := i
    else
      i := i + 1
  out := out.push (String.fromUTF8! (bs.extract start bs.size))
  return out

private def findIndex (arr : Array String) (target : String) : Option Nat := Id.run do
  for i in [:arr.size] do
    if arr[i]! == target then
      return some i
  return none

private def findUnitIndex (arr : Array Unit) (target : String) : Option Nat := Id.run do
  for i in [:arr.size] do
    if arr[i]!.name == target then
      return some i
  return none

/-- Parse one standalone or module function definition. -/
private def parseUnit (src : String) (prev : Array Unit) : Option Unit := Id.run do
  let bs := src.toUTF8
  if !isValidAsciiBytes bs then
    return none
  let mut label : Option String := none
  let mut hasCalls : Bool := false
  let mut slots : Nat := 0
  let mut code : Array Inst := #[]
  let mut isBuffer : Bool := false
  let mut isMapped : Bool := false
  let mut available : UInt64 := 0
  let mut names : Array String := #[]
  let mut blocks : Array (String × Nat × Nat × Nat) := #[]
  let mut argc : Option Nat := none
  let mut done : Bool := false
  let mut returned : Bool := false

  let lines := splitBySubstr src "\n"
  for line in lines do
    let some t := tokenizeLine line | return none
    if t.isEmpty then
      continue
    if done then
      return none
    let h := t[0]!
    if argc.isNone then
      -- Header: meaning <id> ( <params...> ) -> <result>
      if t.size < 6 || h != "meaning" || t[2]! != "(" ||
         t[t.size - 3]! != ")" || t[t.size - 2]! != "->" then
        return none
      let id := t[1]!
      let result := t[t.size - 1]!
      let params := t.extract 3 (t.size - 3)
      if !isName id || (!params.isEmpty && params.size % 4 != 3) then
        return none
      label := some id
      isMapped := result == "bytes"
      if (isMapped && params.size != 11) || (!isMapped && result != "u64") then
        return none
      isBuffer := params[2]? == some "bytes"
      let mut pi : Nat := 0
      while pi < params.size do
        let pName := params[pi]!
        let pColon := params[pi + 1]!
        let pType := params[pi + 2]!
        let expectedType :=
          if (isBuffer && names.isEmpty) || (isMapped && names.size < 2) then "bytes" else "u64"
        if !isName pName || names.contains pName || pColon != ":" || pType != expectedType then
          return none
        if pi + 3 < params.size && params[pi + 3]! != "," then
          return none
        names := names.push pName
        pi := pi + 4
      if names.size > 6 || (isBuffer && names.size < 2) then
        return none
      argc := some names.size
      continue

    if t.size == 1 && h == "end" && blocks.isEmpty then
      if !returned then
        return none
      done := true
      continue

    if returned then
      return none

    if isMapped then
      let body : Array String ←
        if t.size == 5 || t.size == 7 then
          if t[t.size - 1]! != "disjoint" then
            return none
          pure (t.extract 0 (t.size - 1))
        else
          pure t
      let opByte : UInt8 ←
        if body.size == 4 && body[0]! == "map" && body[2]! == "=" &&
           body[1]! == names[0]! && body[3]! == names[1]! then
          pure 61 -- '='
        else if body.size == 6 && body[0]! == "map" && body[2]! == "=" &&
                body[1]! == names[0]! && body[1]! == body[3]! && body[5]! == names[1]! &&
                (body[4]! == "^" || body[4]! == "&" || body[4]! == "|") then
          pure (body[4]!.toUTF8[0]!)
        else
          return none
      code := code.push (.map opByte)
      returned := true
      continue

    if t.size == 1 && (h == "end" || h == "else") then
      available := 0
      if blocks.isEmpty then
        return none
      let (kind, start, patch, count) := blocks.back!
      blocks := blocks.pop
      names := names.extract 0 count
      if h == "else" then
        if kind != "if" then
          return none
        blocks := blocks.push (h, start, code.size, count)
        code := code.push (.jump 0)
      else if kind == "while" then
        code := code.push (.jump start)
      let dest := code.size
      if patch >= code.size then
        return none
      match code[patch]! with
      | .test v _ => code := code.set! patch (.test v dest)
      | .jump _   => code := code.set! patch (.jump dest)
      | _         => return none
      continue

    let ctrl := h == "if" || h == "while" || h == "return"
    let exprStart := if ctrl then 1 else 2
    if t.size < exprStart then
      return none
    let expr := t.extract exprStart t.size
    let resolveVal (x : String) : Option Value :=
      match findIndex names x with
      | some idx => some (.reg idx)
      | none     => (parseNumber x).map .imm

    if isBuffer then
      if t.size == 3 && h == "advance" && t[1]! == names[0]! then
        let some k := parseNumber t[2]! | return none
        if k == 0 || k > 32 || k > available then
          return none
        available := available - k
        code := code.push (.advance k.toNat)
        continue
      let isLoad := t.size == 5 && t[1]! == "="
      let u := if isLoad then t.extract 2 t.size else t
      if (isLoad || t.size == 4) && u.size >= 2 && u[1]! == names[0]! then
        let w : Nat ←
          match (isLoad, u[0]!) with
          | (true, "load8")   | (false, "store8")  => pure 1
          | (true, "load32")  | (false, "store32") => pure 4
          | (true, "load64")  | (false, "store64") => pure 8
          | _ => return none
        let some off := parseNumber u[2]! | return none
        if off > 24 || off % 8 != 0 || off + w.toUInt64 > available then
          return none
        if isLoad then
          if !isName h || h == names[0]! || h == names[1]! then
            return none
          let d ←
            match findIndex names h with
            | some idx => pure idx
            | none =>
              let idx := names.size
              names := names.push h
              pure idx
          if d >= 32 then
            return none
          code := code.push (.load d off.toNat w)
        else
          if u[3]! == names[0]! then
            return none
          let some v := resolveVal u[3]! | return none
          code := code.push (.store v off.toNat w)
        continue
      if t.contains names[0]! || h == names[1]! then
        return none
      if ctrl then
        if t.size == 4 && t[1]! == names[1]! && t[2]! == ">=" && !names.contains t[3]! then
          let some k := parseNumber t[3]! | return none
          available := k
        else
          available := 0

    if !ctrl && !isBuffer && expr.size >= 4 && expr[0]! == "call" then
      if !isName h || t[1]! != "=" || expr[2]! != "(" || expr[expr.size - 1]! != ")" then
        return none
      let some target := findUnitIndex prev expr[1]! | return none
      let n := prev[target]!.argc
      let expectedLen := 4 + (if 2 * n > 0 then 2 * n - 1 else 0)
      if expr.size != expectedLen then
        return none
      let mut ids : Array Nat := #[]
      for j in [:n] do
        if j > 0 && expr[2 + 2 * j]! != "," then
          return none
        let some argIdx := findIndex names expr[3 + 2 * j]! | return none
        ids := ids.push argIdx
      let d ←
        match findIndex names h with
        | some idx => pure idx
        | none =>
          let idx := names.size
          names := names.push h
          pure idx
      if d >= 32 then
        return none
      slots := max slots (d + 1)
      hasCalls := true
      code := code.push (.call d target ids)
      continue

    if expr.isEmpty then
      return none
    let some a0 := resolveVal expr[0]! | return none
    let (op, b) ←
      if expr.size == 1 then
        pure (Op.copy, Value.imm 0)
      else if expr.size == 3 then
        let some parsedOp := parseBinOp expr[1]! | return none
        let some bVal := resolveVal expr[2]! | return none
        pure (parsedOp, bVal)
      else
        return none
    if op == .shl || op == .shr then
      match b with
      | .reg _ => return none
      | .imm _ => pure ()
    let start := code.size
    if ctrl then
      let mut a := a0
      if op != .copy then
        code := code.push (.set op 32 a b)
        a := .reg 32
      if h == "return" then
        returned := blocks.isEmpty
        code := code.push (.ret a)
      else
        if blocks.size == 32 then
          return none
        blocks := blocks.push (h, start, code.size, names.size)
        code := code.push (.test a 0)
    else
      if !isName h || t[1]! != "=" then
        return none
      let d ←
        match findIndex names h with
        | some idx => pure idx
        | none =>
          let idx := names.size
          names := names.push h
          pure idx
      if d >= 32 then
        return none
      slots := max slots (d + 1)
      code := code.push (.set op d a0 b)

  if !done || code.size > 256 then
    return none
  if hasCalls && slots > 12 then
    return none
  let some lbl := label | return none
  let some ac := argc | return none
  return some { name := lbl, argc := ac, code, isBuffer }

/-- Parse a standalone function or closed module. -/
def parseProgram (src : String) : Option (Array Unit) := Id.run do
  let bs := src.toUTF8
  if !isValidAsciiBytes bs then
    return none
  let mut all : Array Unit := #[]
  if bs.size >= 7 &&
     bs[0]! == 109 && bs[1]! == 111 && bs[2]! == 100 && bs[3]! == 117 &&
     bs[4]! == 108 && bs[5]! == 101 && bs[6]! == 10 then -- "module\n"
    let body := String.fromUTF8! (bs.extract 7 bs.size)
    let parts := splitBySubstr body "\n---\n"
    for text in parts do
      if all.size == 16 then
        return none
      let some u := parseUnit text all | return none
      if u.isBuffer || (findUnitIndex all u.name).isSome then
        return none
      all := all.push u
  else
    let some u := parseUnit src #[] | return none
    all := all.push u
  return some all

/-- Check a standalone function or module without running it. -/
def valid (src : String) : Bool :=
  (parseProgram src).isSome

private def decodeHexBuffer (arg : String) : Option ByteArray := Id.run do
  let bs := arg.toUTF8
  if bs.size < 2 || bs[0]! != 48 || bs[1]! != 120 then -- "0x"
    return none
  let hexLen := bs.size - 2
  if hexLen > 65536 || hexLen % 2 != 0 then
    return none
  let mut out := ByteArray.emptyWithCapacity (hexLen / 2)
  let mut i : Nat := 2
  while i < bs.size do
    let some hi := hexDigitVal bs[i]! | return none
    let some lo := hexDigitVal bs[i + 1]! | return none
    out := out.push (hi * 16 + lo).toUInt8
    i := i + 2
  return some out

private def encodeHexBuffer (data : ByteArray) : String := Id.run do
  let mut out := ByteArray.emptyWithCapacity (2 + data.size * 2)
  out := out.push 48 -- '0'
  out := out.push 120 -- 'x'
  for i in [:data.size] do
    let b := data[i]!.toNat
    let hi := b / 16
    let lo := b % 16
    out := out.push (if hi < 10 then (48 + hi).toUInt8 else (87 + hi).toUInt8)
    out := out.push (if lo < 10 then (48 + lo).toUInt8 else (87 + lo).toUInt8)
  return String.fromUTF8! out

private def evalOp (op : Op) (a b : UInt64) : UInt64 :=
  match op with
  | .copy => a
  | .add  => a + b
  | .sub  => a - b
  | .mul  => a * b
  | .band => a &&& b
  | .bor  => a ||| b
  | .bxor => a ^^^ b
  | .div  => if b == 0 then 0xffffffffffffffff else a / b
  | .mod  => if b == 0 then a else a % b
  | .shl  => if b >= 64 then 0 else a <<< b
  | .shr  => if b >= 64 then 0 else a >>> b
  | .eq   => if a == b then 1 else 0
  | .ne   => if a != b then 1 else 0
  | .lt   => if a < b then 1 else 0
  | .le   => if a <= b then 1 else 0
  | .gt   => if a > b then 1 else 0
  | .ge   => if a >= b then 1 else 0

/-- Evaluate meaning source text with CLI argument spelling.
    Returns `none` on invalid program, invalid arguments, or exhausted step budget. -/
def run (src : String) (args : List String) : Option String := Id.run do
  let some all := parseProgram src | return none
  if all.isEmpty then
    return none
  let entryIdx := all.size - 1
  let entry := all[entryIdx]!
  let argArr := args.toArray
  if entry.argc != argArr.size then
    return none

  -- Two-buffer map fast path
  if entry.code.size == 1 then
    match entry.code[0]! with
    | .map opByte =>
      let some n := parseNumber argArr[2]! | return none
      if n > 32768 then
        return none
      let some dBuf := decodeHexBuffer argArr[0]! | return none
      let some sBuf := decodeHexBuffer argArr[1]! | return none
      if dBuf.size != n.toNat || sBuf.size != n.toNat then
        return none
      let mut out := ByteArray.emptyWithCapacity n.toNat
      for i in [:n.toNat] do
        let a := dBuf[i]!
        let b := sBuf[i]!
        let v : UInt8 :=
          if opByte == 94 then a ^^^ b       -- '^'
          else if opByte == 38 then a &&& b  -- '&'
          else if opByte == 124 then a ||| b -- '|'
          else b
        out := out.push v
      return some (encodeHexBuffer out)
    | _ => pure ()

  let mut r : Array UInt64 := Array.replicate 33 0
  let mut data : ByteArray := ByteArray.empty
  let mut pos : Nat := 0
  if entry.isBuffer then
    let some buf := decodeHexBuffer argArr[0]! | return none
    let some n := parseNumber argArr[1]! | return none
    if n != buf.size.toUInt64 then
      return none
    data := buf
  let startArg := if entry.isBuffer then 1 else 0
  for i in [startArg:argArr.size] do
    let some v := parseNumber argArr[i]! | return none
    r := r.set! i v

  let mut curUnit : Nat := entryIdx
  let mut pc : Nat := 0
  let mut frames : Array (Nat × Array UInt64 × Nat × Nat) := #[]

  for _ in [:100000] do
    let code := all[curUnit]!.code
    if pc >= code.size then
      return none
    let ins := code[pc]!
    pc := pc + 1
    match ins with
    | .advance k =>
      pos := pos + k
      let rem := r[1]!
      if rem < k.toUInt64 then
        return none
      r := r.set! 1 (rem - k.toUInt64)
    | .load d off w =>
      let base := pos + off
      if base + w > data.size then
        return none
      let mut acc : UInt64 := 0
      for j in [:w] do
        acc := acc ||| (data[base + j]!.toUInt64 <<< (j * 8).toUInt64)
      r := r.set! d acc
    | .store v off w =>
      let base := pos + off
      if base + w > data.size then
        return none
      let val := v.get r
      for j in [:w] do
        let b := ((val >>> (j * 8).toUInt64) &&& 0xff).toUInt8
        data := data.set! (base + j) b
    | .map _ =>
      return none
    | .call d target ids =>
      let mut next : Array UInt64 := Array.replicate 33 0
      for k in [:ids.size] do
        next := next.set! k r[ids[k]!]!
      frames := frames.push (curUnit, r, pc, d)
      curUnit := target
      r := next
      pc := 0
    | .ret v =>
      let x := v.get r
      if frames.isEmpty then
        return some (toString x)
      else
        let (callerUnit, savedR, resumePc, d) := frames.back!
        frames := frames.pop
        curUnit := callerUnit
        r := savedR.set! d x
        pc := resumePc
    | .jump d =>
      pc := d
    | .test v d =>
      if v.get r == 0 then
        pc := d
    | .set op d x y =>
      let res := evalOp op (x.get r) (y.get r)
      r := r.set! d res
  return none

/-- Evaluate raw file bytes (rejecting non-ASCII or NUL bytes before decoding). -/
def runBytes (raw : ByteArray) (args : List String) : Option String :=
  if !isValidAsciiBytes raw then none
  else run (String.fromUTF8! raw) args

/-- Run the `--eval-meaning FILE [ARG...]` CLI entry point. -/
def runEvalMeaningCli (args : List String) : IO UInt32 := do
  match args with
  | [] =>
    IO.eprintln "invalid meaning program, arguments or execution limit"
    return 1
  | path :: rest =>
    try
      let raw ← IO.FS.readBinFile path
      match runBytes raw rest with
      | some v =>
        IO.println v
        return 0
      | none =>
        IO.eprintln "invalid meaning program, arguments or execution limit"
        return 1
    catch _ =>
      IO.eprintln "invalid meaning program, arguments or execution limit"
      return 1

end Fiat.Function
