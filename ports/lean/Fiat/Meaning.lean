/-
  Structured Meaning Builder API for constructing, inspecting, editing,
  rendering, evaluating, and directly compiling `.meaning` programs.
  See `docs/MEANING_API.md`, `ports/rust/src/meaning.rs`, and `ports/cpp/include/fiat/meaning.hpp`.
-/
import Fiat.Function

namespace Fiat.Meaning

/-- One argument of a scalar operation: a variable name or 64-bit unsigned constant. -/
inductive Atom where
  | name (n : String)
  | lit (v : UInt64)
  deriving Repr, BEq, DecidableEq

instance : Coe String Atom where
  coe := Atom.name

instance : Coe UInt64 Atom where
  coe := Atom.lit

/-- A single expression in the meaning language. -/
inductive Expr where
  | val (a : Atom)
  | binary (a : Atom) (op : String) (b : Atom)
  deriving Repr, BEq, DecidableEq

instance : Coe Atom Expr where
  coe := Expr.val

instance : Coe String Expr where
  coe s := Expr.val (.name s)

instance : Coe UInt64 Expr where
  coe v := Expr.val (.lit v)

/-- Build a binary expression. Shifts require a literal count. -/
def bin (a : Atom) (op : String) (b : Atom) : Expr :=
  .binary a op b

/-- Parameter or result type. -/
inductive Ty where
  | u64
  | bytes
  deriving Repr, BEq, DecidableEq, Inhabited

/-- Render a `Ty` to its source spelling. -/
def Ty.text : Ty → String
  | .u64   => "u64"
  | .bytes => "bytes"

mutual
  /-- One structured statement in a meaning function body. -/
  inductive Stmt where
    | assign (dst : String) (val : Expr)
    | ret (val : Expr)
    | ifElse (cond : Expr) (yes : Block) (no : Option Block)
    | whileDo (cond : Expr) (body : Block)
    | call (dst : String) (callee : String) (args : Array String)
    | load (dst : String) (bits : UInt8) (cursor : String) (off : UInt64)
    | store (bits : UInt8) (cursor : String) (off : UInt64) (val : Atom)
    | advance (cursor : String) (amount : UInt64)
    | map (dst : String) (src : String) (op : String) (disjoint : Bool)

  /-- Ordered statements, including nested control flow. -/
  inductive Block where
    | mk (statements : Array Stmt)
end

/-- Extract the underlying statement array of a `Block`. -/
def Block.statements : Block → Array Stmt
  | .mk ss => ss

/-- Empty block builder. -/
def Block.empty : Block := .mk #[]

/-- Start an empty block builder (alias for `Block.empty`). -/
def Block.new : Block := .mk #[]

instance : Inhabited Block := ⟨Block.empty⟩

instance : Inhabited Stmt := ⟨Stmt.ret (.val (.lit 0))⟩

/-- Append a statement and return the extended block. -/
def Block.push (b : Block) (s : Stmt) : Block :=
  .mk (b.statements.push s)

/-- Create or update a local binding. -/
def Block.assign (b : Block) (d : String) (v : Expr) : Block :=
  b.push (.assign d v)

/-- Return a scalar value. -/
def Block.ret (b : Block) (v : Expr) : Block :=
  b.push (.ret v)

/-- Append a conditional with an optional else block. -/
def Block.ifElse (b : Block) (c : Expr) (yes : Block) (no : Option Block := none) : Block :=
  b.push (.ifElse c yes no)

/-- Repeat the body while the condition is nonzero. -/
def Block.whileDo (b : Block) (c : Expr) (body : Block) : Block :=
  b.push (.whileDo c body)

/-- Invoke an earlier definition with named arguments. -/
def Block.call (b : Block) (d : String) (callee : String) (args : List String) : Block :=
  b.push (.call d callee args.toArray)

/-- Read 8, 32, or 64 bits at a byte offset. -/
def Block.load (b : Block) (d : String) (bits : UInt8) (p : String) (off : UInt64) : Block :=
  b.push (.load d bits p off)

/-- Store 8, 32, or 64 bits at a byte offset. -/
def Block.store (b : Block) (bits : UInt8) (p : String) (off : UInt64) (v : Atom) : Block :=
  b.push (.store bits p off v)

/-- Consume bytes from the cursor and its length. -/
def Block.advance (b : Block) (p : String) (n : UInt64) : Block :=
  b.push (.advance p n)

/-- Map two ranges. Use `""` as operator for copy. -/
def Block.map (b : Block) (d : String) (s : String) (op : String := "") (disjoint : Bool := false) : Block :=
  b.push (.map d s op disjoint)

/-- A named function with its signature and body. -/
structure Meaning where
  name : String
  params : Array (String × Ty)
  body : Block
  result : Ty := .u64
  deriving Inhabited

/-- Build a function with scalar (`u64`) parameters and a `u64` result. -/
def Meaning.new (name : String) (params : List String) (body : Block) : Meaning :=
  { name, params := (params.map (·, Ty.u64)).toArray, body, result := .u64 }

/-- A standalone function or ordered module (entry point is last). -/
structure Program where
  functions : Array Meaning := #[]
  deriving Inhabited

/-- Start an empty program builder. -/
def Program.new : Program := { functions := #[] }

/-- Append a function. The last definition is the entry point. -/
def Program.add (p : Program) (f : Meaning) : Program :=
  { functions := p.functions.push f }

/-- Alias for `Program.add` (matching Rust `Program::with`). -/
def Program.withFunc (p : Program) (f : Meaning) : Program :=
  p.add f

private def validId (s : String) : Option String := Id.run do
  let bs := s.toUTF8
  if bs.size == 0 then
    return none
  let b0 := bs[0]!
  let isAlpha (b : UInt8) := (b >= 65 && b <= 90) || (b >= 97 && b <= 122)
  let isDigit (b : UInt8) := b >= 48 && b <= 57
  if !(isAlpha b0 || b0 == 95) then
    return none
  for i in [1:bs.size] do
    let b := bs[i]!
    if !(isAlpha b || isDigit b || b == 95) then
      return none
  return some s

private def renderAtom (a : Atom) : Option String :=
  match a with
  | .name n => validId n
  | .lit x  => some (toString x)

private def isValidBinOp (op : String) : Bool :=
  op == "+"  || op == "-"  || op == "*"  || op == "/"  || op == "%"  ||
  op == "&"  || op == "|"  || op == "^"  || op == "<<" || op == ">>" ||
  op == "==" || op == "!=" || op == "<"  || op == "<=" || op == ">"  || op == ">="

private def renderExpr (e : Expr) : Option String :=
  match e with
  | .val a => renderAtom a
  | .binary a op b =>
    if isValidBinOp op then do
      let sa ← renderAtom a
      let sb ← renderAtom b
      pure s!"{sa} {op} {sb}"
    else
      none

private partial def renderBlock (b : Block) (out : String) (depth : Nat) : Option String := do
  if depth > 32 then
    none
  let mut acc := out
  for s in b.statements do
    match s with
    | .assign d e =>
      let sd ← validId d
      let se ← renderExpr e
      acc := acc ++ s!"{sd} = {se}\n"
    | .ret e =>
      let se ← renderExpr e
      acc := acc ++ s!"return {se}\n"
    | .ifElse e yes no =>
      let se ← renderExpr e
      acc := acc ++ s!"if {se}\n"
      acc ← renderBlock yes acc (depth + 1)
      match no with
      | some other =>
        acc := acc ++ "else\n"
        acc ← renderBlock other acc (depth + 1)
      | none => pure ()
      acc := acc ++ "end\n"
    | .whileDo e body =>
      let se ← renderExpr e
      acc := acc ++ s!"while {se}\n"
      acc ← renderBlock body acc (depth + 1)
      acc := acc ++ "end\n"
    | .call d f args =>
      let sd ← validId d
      let sf ← validId f
      let mut argList : List String := []
      for v in args do
        let sv ← validId v
        argList := argList ++ [sv]
      acc := acc ++ s!"{sd} = call {sf}({", ".intercalate argList})\n"
    | .load d w p o =>
      let sd ← validId d
      let sp ← validId p
      acc := acc ++ s!"{sd} = load{w} {sp} {o}\n"
    | .store w p o v =>
      let sp ← validId p
      let sv ← renderAtom v
      acc := acc ++ s!"store{w} {sp} {o} {sv}\n"
    | .advance p n =>
      let sp ← validId p
      acc := acc ++ s!"advance {sp} {n}\n"
    | .map d s op disjoint =>
      if !(op == "" || op == "&" || op == "|" || op == "^") then
        none
      let sd ← validId d
      let ss ← validId s
      let mid := if op.isEmpty then "" else s!"{sd} {op} "
      let suf := if disjoint then " disjoint" else ""
      acc := acc ++ s!"map {sd} = {mid}{ss}{suf}\n"
    if acc.utf8ByteSize > 65536 then
      none
  return acc

/-- Render and validate the program source. Returns `none` on invalid input. -/
def Program.source (p : Program) : Option String := do
  let n := p.functions.size
  if n == 0 || n > 16 then
    none
  let mut out := if n > 1 then "module\n" else ""
  for i in [:n] do
    let f := p.functions[i]!
    if i > 0 then
      out := out ++ "---\n"
    let fname ← validId f.name
    out := out ++ s!"meaning {fname}("
    for j in [:f.params.size] do
      let (pname, pty) := f.params[j]!
      if j > 0 then
        out := out ++ ", "
      let sp ← validId pname
      out := out ++ s!"{sp}: {pty.text}"
    out := out ++ s!") -> {f.result.text}\n"
    out ← renderBlock f.body out 0
    out := out ++ "end\n"
  if Fiat.Function.valid out then some out else none

/-- Render, validate, and evaluate the program with CLI argument spelling. -/
def Program.evaluate (p : Program) (args : List String) : Option String := do
  let src ← p.source
  Fiat.Function.run src args

/-- Target architecture of the optional native meaning compiler (`libmeaning.so`). -/
inductive Target where
  | x64
  | a64
  | rv64im
  deriving Repr, BEq, DecidableEq

/-- Integer target ID matching `enum fp_target` in `ports/c/include/fiat/compile.h`. -/
def Target.toUInt32 : Target → UInt32
  | .x64    => 0
  | .a64    => 1
  | .rv64im => 2

private def pushU16LE (buf : ByteArray) (v : Nat) : ByteArray :=
  buf.push (v &&& 0xff).toUInt8
     |>.push ((v >>> 8) &&& 0xff).toUInt8

private def pushU64LE (buf : ByteArray) (v : UInt64) : ByteArray :=
  Id.run do
    let mut b := buf
    for i in [:8] do
      b := b.push ((v >>> (i * 8).toUInt64) &&& 0xff).toUInt8
    return b

private def pushCString (buf : ByteArray) (s : String) : Option ByteArray := Id.run do
  let bs := s.toUTF8
  if bs.size > 63 then
    return none
  for i in [:bs.size] do
    if bs[i]! == 0 then
      return none
  return some ((buf ++ bs).push 0)

private def encodeAtom (buf : ByteArray) (a : Atom) : Option ByteArray :=
  match a with
  | .name n => do
    let sn ← validId n
    pushCString (buf.push 1) sn
  | .lit v =>
    some (pushU64LE (buf.push 0) v)

private def encodeExpr (buf : ByteArray) (e : Expr) : Option ByteArray :=
  match e with
  | .val v => do
    let b ← encodeAtom buf v
    pure (b.push 0)
  | .binary a op b => do
    let b1 ← encodeAtom buf a
    let b2 ← pushCString (b1.push 1) op
    encodeAtom b2 b

private partial def encodeBlock (buf : ByteArray) (blk : Block) (depth : Nat) : Option ByteArray := do
  if depth > 32 || blk.statements.size > 256 then
    none
  let mut out := pushU16LE buf blk.statements.size
  for s in blk.statements do
    match s with
    | .assign d e =>
      out ← pushCString (out.push 0) d
      out ← encodeExpr out e
    | .ret e =>
      out ← encodeExpr (out.push 1) e
    | .ifElse e yes no =>
      out ← encodeExpr (out.push 2) e
      out ← encodeBlock out yes (depth + 1)
      match no with
      | some other => out ← encodeBlock out other (depth + 1)
      | none       => out := (out.push 0).push 0
    | .whileDo e body =>
      out ← encodeExpr (out.push 3) e
      out ← encodeBlock out body (depth + 1)
    | .call d f args =>
      if args.size > 255 then none
      out ← pushCString (out.push 4) d
      out ← pushCString out f
      out := out.push args.size.toUInt8
      for arg in args do
        out ← pushCString out arg
    | .load d w p o =>
      out ← pushCString (out.push 5) d
      out ← pushCString out p
      out := pushU64LE (out.push w) o
    | .store w p o v =>
      out ← pushCString (out.push 6) p
      out := pushU64LE (out.push w) o
      out ← encodeAtom out v
    | .advance p n =>
      out ← pushCString (out.push 7) p
      out := pushU64LE out n
    | .map d s op disjoint =>
      out ← pushCString (out.push 8) d
      out ← pushCString out s
      out ← pushCString out op
      out := out.push (if disjoint then 1 else 0)
    if out.size > 1048576 then
      none
  return out

/-- Encode the program into version-1 binary records for `fp_compile_records`. -/
def Program.toRecords (p : Program) : Option ByteArray := do
  let n := p.functions.size
  if n == 0 || n > 16 then
    none
  let mut out := (ByteArray.emptyWithCapacity 128).push 1 |>.push n.toUInt8
  for f in p.functions do
    out ← pushCString out f.name
    if f.params.size > 255 then none
    out := out.push f.params.size.toUInt8
    for (pname, pty) in f.params do
      out ← pushCString out pname
      out := out.push (match pty with | .bytes => 1 | .u64 => 0)
    out := out.push (match f.result with | .bytes => 1 | .u64 => 0)
    out ← encodeBlock out f.body 0
  return out

/-- Low-level FFI hook to `ports/lean/c/compile_shim.c` (`dlopen` on `libmeaning.so`). -/
@[extern "fiat_lean_compile_records"]
opaque compileRecordsRaw (records : @& ByteArray) (target : UInt32) : IO (Option ByteArray)

/-- Compile the program directly to native machine bytes via `libmeaning.so`.
    Set `FIAT_MEANING_LIB` to override the shared library path (defaults to `build/libmeaning.so`).
    Returns `none` if `libmeaning.so` is unavailable or compilation fails. -/
def Program.compile (p : Program) (target : Target) : IO (Option ByteArray) := do
  let some recs := p.toRecords | return none
  compileRecordsRaw recs target.toUInt32

end Fiat.Meaning
