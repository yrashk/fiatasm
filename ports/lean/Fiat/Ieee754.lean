/-!
IEEE 754 binary32 and binary64 for meanings (SPEC 15): exact, never the host FPU.

Layer: port L5. Mirrors `tools/fm/ieee.c` and `ports/python/fiat/ieee754.py`,
operation for operation: the same value and flags for every 64-bit argument,
garbage above the format width included, and the same errors (`docs/SIMULATE.md` §5).
-/

namespace Fiat.Ieee754

def M : UInt64 := 0xFFFFFFFFFFFFFFFF
def NV : UInt64 := 16
def DZ : UInt64 := 8
def OF : UInt64 := 4
def UF : UInt64 := 2
def NX : UInt64 := 1

structure Fmt where
  width : Nat
  expBits : Nat
  prec : Nat
  bias : Nat
  deriving Repr, BEq

def fmt32 : Fmt := { width := 32, expBits := 8, prec := 24, bias := 127 }
def fmt64 : Fmt := { width := 64, expBits := 11, prec := 53, bias := 1023 }

def getFmt? (f : UInt64) : Option Fmt :=
  if f == 32 then some fmt32
  else if f == 64 then some fmt64
  else none

def pw (n : Nat) : UInt64 :=
  if n < 64 then (1 : UInt64) <<< UInt64.ofNat n else 0

def canon (f : UInt64) : UInt64 :=
  if f == 32 then 0x7FC00000 else 0x7FF8000000000000

def pack (F : Fmt) (s : UInt64) (ex : UInt64) (fr : UInt64) : UInt64 :=
  (s <<< UInt64.ofNat (F.width - 1)) ||| (ex <<< UInt64.ofNat (F.prec - 1)) ||| fr

def infVal (F : Fmt) (s : UInt64) : UInt64 :=
  pack F s (pw F.expBits - 1) 0

def zeroVal (F : Fmt) (s : UInt64) : UInt64 :=
  pack F s 0 0

def fields (F : Fmt) (x : UInt64) : UInt64 × UInt64 × UInt64 :=
  let x' := if F.width == 64 then x else x &&& 0xFFFFFFFF
  let s := x' >>> UInt64.ofNat (F.width - 1)
  let ex := (x' >>> UInt64.ofNat (F.prec - 1)) &&& (pw F.expBits - 1)
  let fr := x' &&& (pw (F.prec - 1) - 1)
  (s, ex, fr)

def isNan (F : Fmt) (x : UInt64) : Bool :=
  let (_, ex, fr) := fields F x
  ex == pw F.expBits - 1 && fr != 0

def isSNan (F : Fmt) (x : UInt64) : Bool :=
  let (_, ex, fr) := fields F x
  ex == pw F.expBits - 1 && fr != 0 && (((fr >>> UInt64.ofNat (F.prec - 2)) &&& 1) == 0)

inductive Unpacked where
  | nan (signalling : Bool)
  | inf (sign : UInt64)
  | num (sign : UInt64) (mant : Nat) (exp : Int)
  deriving Repr

def unpack (F : Fmt) (x : UInt64) : Unpacked :=
  let (s, ex, fr) := fields F x
  if ex == pw F.expBits - 1 then
    if fr != 0 then
      .nan (((fr >>> UInt64.ofNat (F.prec - 2)) &&& 1) == 0)
    else
      .inf s
  else if ex == 0 then
    .num s fr.toNat (1 - Int.ofNat F.bias - Int.ofNat (F.prec - 1))
  else
    let m := (fr ||| pw (F.prec - 1)).toNat
    .num s m (Int.ofNat ex.toNat - Int.ofNat F.bias - Int.ofNat (F.prec - 1))

inductive ExactMag where
  | q (n : Nat) (e : Int)
  | d (a : Nat) (b : Nat) (e : Int)
  | s (a : Nat) (e : Int)

def bitLength (n : Nat) : Nat :=
  if n == 0 then 0 else n.log2 + 1

def cmpNat (a b : Nat) : Int :=
  if a > b then 1 else if a < b then -1 else 0

def cmpInt (a b : Int) : Int :=
  if a > b then 1 else if a < b then -1 else 0

def log2Floor (x : ExactMag) : Int :=
  match x with
  | .q n e => Int.ofNat (bitLength n) - 1 + e
  | .s a e => Int.fdiv (Int.ofNat (bitLength a) - 1 + e) 2
  | .d a b e =>
    let t0 : Int := Int.ofNat (bitLength a) - Int.ofNat (bitLength b)
    let lt :=
      if t0 >= 0 then a < (b <<< t0.toNat)
      else (a <<< (-t0).toNat) < b
    let t := if lt then t0 - 1 else t0
    t + e

def scaled (x : ExactMag) (k : Int) : UInt64 × Int × Bool :=
  match x with
  | .q n e =>
    let s := e - k
    if s >= 0 then
      (UInt64.ofNat (n <<< s.toNat), -1, true)
    else
      let negS := (-s).toNat
      let shift := negS - 1
      let bl := bitLength n
      if shift >= bl then
        let st := n != 0
        (0, -1, !st)
      else
        let half := ((n >>> shift) &&& 1) != 0
        let st := (n &&& ((1 <<< shift) - 1)) != 0
        let fl := UInt64.ofNat (n >>> negS)
        let h : Int := if half then (if st then 1 else 0) else -1
        (fl, h, !half && !st)
  | .d a b e =>
    let s := e - k
    if s >= 0 then
      let num := a <<< s.toNat
      let q := num / b
      let r := num % b
      (UInt64.ofNat q, cmpNat (r <<< 1) b, r == 0)
    else if -s >= 64 then
      (0, -1, false)
    else
      let den := b <<< (-s).toNat
      let q := a / den
      let r := a % den
      (UInt64.ofNat q, cmpNat (r <<< 1) den, r == 0)
  | .s a e =>
    let s := e - 2 * k
    let t := -s
    let (T, frac) :=
      if s >= 0 then
        (a <<< s.toNat, 0)
      else
        let tn := t.toNat
        if tn < 64 then
          (a >>> tn, a &&& ((1 <<< tn) - 1))
        else
          (0, a)
    let r := Nat.sqrt T
    let exact := frac == 0 && T == r * r
    let rhs := (2 * r + 1) * (2 * r + 1)
    let h :=
      if s >= 0 then cmpNat (T <<< 2) rhs
      else if t >= 60 then -1
      else cmpNat (a <<< 2) (rhs <<< t.toNat)
    (UInt64.ofNat r, h, exact)

def rnd (fl : UInt64) (h : Int) (exact : Bool) (s : UInt64) (rm : UInt64) : Except String UInt64 := do
  if exact then return 0
  if rm == 0 then return if h > 0 || (h == 0 && (fl &&& 1) != 0) then 1 else 0
  if rm == 1 then return 0
  if rm == 2 then return s
  if rm == 3 then return 1 - s
  if rm == 4 then return if h >= 0 then 1 else 0
  throw s!"ieee: rounding mode {rm}"

def roundTo (F : Fmt) (s : UInt64) (x : ExactMag) (rm : UInt64) : Except String (UInt64 × UInt64) := do
  let p := F.prec
  let emin : Int := 1 - Int.ofNat F.bias
  let emax : Int := Int.ofNat F.bias
  let lg := log2Floor x
  let (fl1, h1, exact1) := scaled x (lg - Int.ofNat (p - 1))
  let inc1 ← rnd fl1 h1 exact1 s rm
  let m1 := fl1 + inc1
  let tiny := lg + Int.ofNat (m1 >>> UInt64.ofNat p).toNat < emin
  let mut k := max lg emin - Int.ofNat (p - 1)
  let (fl, h, exact) := scaled x k
  let inc ← rnd fl h exact s rm
  let mut m := fl + inc
  let mut flags : UInt64 := if exact then 0 else NX
  if tiny && !exact then
    flags := flags ||| UF
  if (m >>> UInt64.ofNat p) != 0 then
    m := m >>> 1
    k := k + 1
  if m == 0 then
    return (zeroVal F s, flags)
  if (m >>> UInt64.ofNat (p - 1)) != 0 then
    let ue := k + Int.ofNat (p - 1)
    if ue > emax then
      let big := rm == 0 || rm == 4 || (rm == 2 && s != 0) || (rm == 3 && s == 0)
      let v := if big then infVal F s else pack F s (pw F.expBits - 2) (pw (p - 1) - 1)
      return (v, OF ||| NX)
    return (pack F s (UInt64.ofNat (ue + Int.ofNat F.bias).toNat) (m - pw (p - 1)), flags)
  return (pack F s 0 m, flags)

def dsum (sx : UInt64) (X : Nat) (ex : Int) (sy : UInt64) (Y : Nat) (ey : Int) : UInt64 × Nat × Int :=
  let e0 := min ex ey
  let a := X <<< (ex - e0).toNat
  let b := Y <<< (ey - e0).toNat
  if sx == sy then
    (sx, a + b, e0)
  else if a >= b then
    (sx, a - b, e0)
  else
    (sy, b - a, e0)

def scaled0 (mn : Nat) (e : Int) : Nat × Int × Bool :=
  if e >= 0 then
    (mn <<< e.toNat, -1, true)
  else
    let r := (-e).toNat
    let fl := if r < 64 then mn >>> r else 0
    let half := if r - 1 < 64 then ((mn >>> (r - 1)) &&& 1) != 0 else false
    let st :=
      if r - 1 >= 64 then mn != 0
      else (mn &&& ((1 <<< (r - 1)) - 1)) != 0
    let h : Int := if half then (if st then 1 else 0) else -1
    (fl, h, !half && !st)

def opAdd (F : Fmt) (a b rm : UInt64) : Except String (UInt64 × UInt64) := do
  match unpack F a, unpack F b with
  | .nan sa, .nan sb =>
    return (canon (UInt64.ofNat F.width), if sa || sb then NV else 0)
  | .nan sa, _ =>
    return (canon (UInt64.ofNat F.width), if sa then NV else 0)
  | _, .nan sb =>
    return (canon (UInt64.ofNat F.width), if sb then NV else 0)
  | .inf sa, .inf sb =>
    if sa == sb then return (infVal F sa, 0)
    else return (canon (UInt64.ofNat F.width), NV)
  | .inf sa, _ => return (infVal F sa, 0)
  | _, .inf sb => return (infVal F sb, 0)
  | .num sa ma ea, .num sb mb eb =>
    let (sg, n, e) := dsum sa ma ea sb mb eb
    if n == 0 then
      let zs : UInt64 := if sa == sb && ma == 0 && mb == 0 then sa else (if rm == 2 then 1 else 0)
      return (zeroVal F zs, 0)
    roundTo F sg (.q n e) rm

def opMul (F : Fmt) (a b rm : UInt64) : Except String (UInt64 × UInt64) := do
  match unpack F a, unpack F b with
  | .nan sa, .nan sb =>
    return (canon (UInt64.ofNat F.width), if sa || sb then NV else 0)
  | .nan sa, _ =>
    return (canon (UInt64.ofNat F.width), if sa then NV else 0)
  | _, .nan sb =>
    return (canon (UInt64.ofNat F.width), if sb then NV else 0)
  | .inf sa, .inf sb => return (infVal F (sa ^^^ sb), 0)
  | .inf sa, .num sb mb _ =>
    if mb == 0 then return (canon (UInt64.ofNat F.width), NV)
    else return (infVal F (sa ^^^ sb), 0)
  | .num sa ma _, .inf sb =>
    if ma == 0 then return (canon (UInt64.ofNat F.width), NV)
    else return (infVal F (sa ^^^ sb), 0)
  | .num sa ma ea, .num sb mb eb =>
    let s := sa ^^^ sb
    if ma == 0 || mb == 0 then return (zeroVal F s, 0)
    roundTo F s (.q (ma * mb) (ea + eb)) rm

def opDiv (F : Fmt) (a b rm : UInt64) : Except String (UInt64 × UInt64) := do
  match unpack F a, unpack F b with
  | .nan sa, .nan sb =>
    return (canon (UInt64.ofNat F.width), if sa || sb then NV else 0)
  | .nan sa, _ =>
    return (canon (UInt64.ofNat F.width), if sa then NV else 0)
  | _, .nan sb =>
    return (canon (UInt64.ofNat F.width), if sb then NV else 0)
  | .inf _, .inf _ => return (canon (UInt64.ofNat F.width), NV)
  | .inf sa, .num sb _ _ => return (infVal F (sa ^^^ sb), 0)
  | .num sa _ _, .inf sb => return (zeroVal F (sa ^^^ sb), 0)
  | .num sa ma ea, .num sb mb eb =>
    let s := sa ^^^ sb
    if mb == 0 then
      if ma == 0 then return (canon (UInt64.ofNat F.width), NV)
      else return (infVal F s, DZ)
    if ma == 0 then return (zeroVal F s, 0)
    roundTo F s (.d ma mb (ea - eb)) rm

def opSqrt (F : Fmt) (a rm : UInt64) : Except String (UInt64 × UInt64) := do
  match unpack F a with
  | .nan sa => return (canon (UInt64.ofNat F.width), if sa then NV else 0)
  | .inf sa =>
    if sa != 0 then return (canon (UInt64.ofNat F.width), NV)
    else return (a, 0)
  | .num sa ma ea =>
    if ma == 0 then return (a, 0)
    if sa != 0 then return (canon (UInt64.ofNat F.width), NV)
    roundTo F 0 (.s ma ea) rm

def opFma (F : Fmt) (a b c rm : UInt64) : Except String (UInt64 × UInt64) := do
  let A := unpack F a
  let B := unpack F b
  let C := unpack F c
  let isZeroNum (u : Unpacked) : Bool :=
    match u with | .num _ m _ => m == 0 | _ => false
  let isInfU (u : Unpacked) : Bool :=
    match u with | .inf _ => true | _ => false
  let isNanU (u : Unpacked) : Bool :=
    match u with | .nan _ => true | _ => false
  let isSNanU (u : Unpacked) : Bool :=
    match u with | .nan true => true | _ => false
  let zi := (isInfU A && isZeroNum B) || (isInfU B && isZeroNum A)
  if isNanU A || isNanU B || isNanU C then
    let sig := isSNanU A || isSNanU B || isSNanU C
    return (canon (UInt64.ofNat F.width), if sig || zi then NV else 0)
  if zi then
    return (canon (UInt64.ofNat F.width), NV)
  let signOf (u : Unpacked) : UInt64 :=
    match u with | .inf s => s | .num s _ _ => s | .nan _ => 0
  let ps := signOf A ^^^ signOf B
  if isInfU A || isInfU B then
    match C with
    | .inf sc =>
      if sc != ps then return (canon (UInt64.ofNat F.width), NV)
      else return (infVal F ps, 0)
    | _ => return (infVal F ps, 0)
  match C with
  | .inf sc => return (infVal F sc, 0)
  | .num sc mc ec =>
    match A, B with
    | .num _ ma ea, .num _ mb eb =>
      let prod := ma * mb
      let (sg, n, e) := dsum ps prod (ea + eb) sc mc ec
      if n == 0 then
        let zs : UInt64 := if ps == sc && prod == 0 && mc == 0 then ps else (if rm == 2 then 1 else 0)
        return (zeroVal F zs, 0)
      roundTo F sg (.q n e) rm
    | _, _ => return (canon (UInt64.ofNat F.width), NV)
  | .nan _ => return (canon (UInt64.ofNat F.width), 0)

def opToInt (F : Fmt) (a : UInt64) (bitsU : UInt64) (sgnU : UInt64) (rm : UInt64) : Except String (UInt64 × UInt64) := do
  let sgn := sgnU != 0
  let bits := bitsU.toNat
  if sgn && bits == 0 then
    throw "ieee: negative shift count"
  let mask := pw bits - 1
  let lo : UInt64 := if sgn then (0 : UInt64) - pw (bits - 1) else 0
  let hi : UInt64 := if sgn then pw (bits - 1) - 1 else mask
  match unpack F a with
  | .nan _ => return (hi &&& mask, NV)
  | .inf s => return ((if s != 0 then lo else hi) &&& mask, NV)
  | .num s ma ea =>
    let (m0, h, exact) := scaled0 ma ea
    let inc ← rnd (UInt64.ofNat m0) h exact s rm
    let m := m0 + inc.toNat
    if s != 0 && m != 0 then
      let bl := bitLength m
      if !sgn || bl > bits || (bl == bits && (m &&& ((1 <<< (bits - 1)) - 1)) != 0) then
        return (lo &&& mask, NV)
    else
      let maxBl := if sgn then bits - 1 else bits
      if bitLength m > maxBl then
        return (hi &&& mask, NV)
    let low := UInt64.ofNat m
    let res := (if s != 0 then (0 : UInt64) - low else low) &&& mask
    return (res, if exact then 0 else NX)

def opRoundInt (F : Fmt) (a rm : UInt64) : Except String (UInt64 × UInt64) := do
  match unpack F a with
  | .nan sa => return (a ||| pw (F.prec - 2), if sa then NV else 0)
  | .inf _ => return (a, 0)
  | .num s ma ea =>
    if ma == 0 then return (a, 0)
    let (m0, h, exact) := scaled0 ma ea
    let inc ← rnd (UInt64.ofNat m0) h exact s rm
    let m := m0 + inc.toNat
    let fl : UInt64 := if exact then 0 else NX
    if m == 0 then return (zeroVal F s, fl)
    let (v, _) ← roundTo F s (.q m 0) 0
    return (v, fl)

def opJcvt (a : UInt64) : UInt64 × UInt64 :=
  match unpack fmt64 a with
  | .num s mn ea =>
    let (m, _, exact) := scaled0 mn ea
    let bl := bitLength m
    let low := UInt64.ofNat m
    let inRange :=
      if s != 0 then bl <= 31 || (bl == 32 && low == ((1 : UInt64) <<< 31))
      else bl <= 31
    let ok := exact && inRange && !(m == 0 && s != 0 && mn != 0) && !(s != 0 && mn == 0)
    let vLow := (if s != 0 then (0 : UInt64) - low else low) &&& 0xFFFFFFFF
    let v := vLow ||| (if ok then ((1 : UInt64) <<< 32) else 0)
    (v, if ok then 0 else NX)
  | _ => (0, NV)

def opFromInt (F : Fmt) (v0 : UInt64) (bitsU : UInt64) (sgnU : UInt64) (rm : UInt64) : Except String (UInt64 × UInt64) := do
  let bits := bitsU.toNat
  let sgn := sgnU != 0
  let mut v := v0 &&& (pw bits - 1)
  let mut neg : UInt64 := 0
  if sgn then
    if bits == 0 then
      throw "ieee: negative shift count"
    if bits <= 64 && (v >>> UInt64.ofNat (bits - 1)) != 0 then
      neg := 1
      v := pw bits - v
  if v == 0 then
    return (zeroVal F 0, 0)
  roundTo F neg (.q v.toNat 0) rm

def getFmtOrErr (f : UInt64) : Except String Fmt :=
  match getFmt? f with
  | some F => .ok F
  | none => .error s!"ieee: format {f}"

def opConvert (toF frmF a rm : UInt64) : Except String (UInt64 × UInt64) := do
  let R ← getFmtOrErr frmF
  let A := unpack R a
  match A with
  | .nan sa => return (canon toF, if sa then NV else 0)
  | .inf s =>
    let T ← getFmtOrErr toF
    return (infVal T s, 0)
  | .num s ma ea =>
    let T ← getFmtOrErr toF
    if ma == 0 then return (zeroVal T s, 0)
    roundTo T s (.q ma ea) rm

def compare (F : Fmt) (a b : UInt64) : Int :=
  if isNan F a || isNan F b then 2
  else
    let (sa, ea, fa) := fields F a
    let (sb, eb, fb) := fields F b
    let x0 : Int := Int.ofNat ((ea <<< UInt64.ofNat (F.prec - 1)) ||| fa).toNat
    let y0 : Int := Int.ofNat ((eb <<< UInt64.ofNat (F.prec - 1)) ||| fb).toNat
    let x := if sa != 0 then -x0 else x0
    let y := if sb != 0 then -y0 else y0
    cmpInt x y

def opMinMax (F : Fmt) (a b : UInt64) (wantMax : Bool) : UInt64 × UInt64 :=
  let na := isNan F a
  let nb := isNan F b
  let fl : UInt64 := if isSNan F a || isSNan F b then NV else 0
  if na && nb then
    (canon (UInt64.ofNat F.width), fl)
  else if na || nb then
    (if na then b else a, fl)
  else
    let c := compare F a b
    if c == 0 then
      let sa := (a >>> UInt64.ofNat (F.width - 1)) &&& 1
      let sb := (b >>> UInt64.ofNat (F.width - 1)) &&& 1
      let pickA := if wantMax then sa <= sb else sa >= sb
      (if pickA then a else b, fl)
    else
      (if (c > 0) == wantMax then a else b, fl)

def opClassify (F : Fmt) (a : UInt64) : UInt64 :=
  let A := unpack F a
  let (s, ex, _) := fields F a
  match A with
  | .nan sa => if sa then (1 : UInt64) <<< 8 else (1 : UInt64) <<< 9
  | .inf _ => if s != 0 then (1 : UInt64) <<< 0 else (1 : UInt64) <<< 7
  | .num _ ma _ =>
    if ma == 0 then if s != 0 then (1 : UInt64) <<< 3 else (1 : UInt64) <<< 4
    else if ex == 0 then if s != 0 then (1 : UInt64) <<< 2 else (1 : UInt64) <<< 5
    else if s != 0 then (1 : UInt64) <<< 1 else (1 : UInt64) <<< 6

def opProp (F : Fmt) (a b : UInt64) : UInt64 × UInt64 :=
  let m := pw F.width - 1
  let q := pw (F.prec - 2)
  if isSNan F a then ((a ||| q) &&& m, NV)
  else if isSNan F b then ((b ||| q) &&& m, NV)
  else if isNan F a then (a &&& m, 0)
  else if isNan F b then (b &&& m, 0)
  else (canon (UInt64.ofNat F.width), 0)

def arity (name : String) : Int :=
  match name with
  | "fadd" | "fsub" | "fmul" | "fdiv" | "f2f" => 4
  | "fsqrt" | "feq" | "flt" | "fle" | "fmin" | "fmax" | "fprop" | "frint" => 3
  | "fma" | "f2i" | "i2f" => 5
  | "fclass" | "fisnan" | "fissnan" | "fjcvt" | "fbox" | "funbox" => 2
  | _ => -1

def call (name : String) (exc : Bool) (x : Array UInt64) : Except String UInt64 := do
  let pre := if exc then "fexc." else ""
  let ar := arity name
  if ar < 0 then
    throw s!"ieee: unknown operation {pre}{name}"
  if x.size != ar.toNat then
    throw s!"ieee: {pre}{name} takes {ar} arguments"
  if name != "f2f" && x[0]! != 32 && x[0]! != 64 then
    throw s!"ieee: {pre}{name}: format {x[0]!}"
  let (v, fl) ←
    match name with
    | "f2f" => opConvert x[0]! x[1]! x[2]! x[3]!
    | _ =>
      let F := if x[0]! == 32 then fmt32 else fmt64
      match name with
      | "fadd" => opAdd F x[1]! x[2]! x[3]!
      | "fsub" => opAdd F x[1]! (x[2]! ^^^ pw (F.width - 1)) x[3]!
      | "fmul" => opMul F x[1]! x[2]! x[3]!
      | "fdiv" => opDiv F x[1]! x[2]! x[3]!
      | "fsqrt" => opSqrt F x[1]! x[2]!
      | "fma" => opFma F x[1]! x[2]! x[3]! x[4]!
      | "f2i" => opToInt F x[1]! x[2]! x[3]! x[4]!
      | "i2f" => opFromInt F x[1]! x[2]! x[3]! x[4]!
      | "feq" =>
        let c := compare F x[1]! x[2]!
        pure (if c == 0 then 1 else 0, if isSNan F x[1]! || isSNan F x[2]! then NV else 0)
      | "flt" =>
        let c := compare F x[1]! x[2]!
        pure (if c == -1 then 1 else 0, if c == 2 then NV else 0)
      | "fle" =>
        let c := compare F x[1]! x[2]!
        pure (if c != 2 && c <= 0 then 1 else 0, if c == 2 then NV else 0)
      | "fmin" => pure (opMinMax F x[1]! x[2]! false)
      | "fmax" => pure (opMinMax F x[1]! x[2]! true)
      | "fclass" => pure (opClassify F x[1]!, 0)
      | "fprop" => pure (opProp F x[1]! x[2]!)
      | "fisnan" => pure (if isNan F x[1]! then 1 else 0, 0)
      | "fissnan" => pure (if isSNan F x[1]! then 1 else 0, 0)
      | "frint" => opRoundInt F x[1]! x[2]!
      | "fjcvt" => pure (opJcvt x[1]!)
      | "fbox" =>
        let res := if F.width == 32 then (x[1]! &&& 0xFFFFFFFF) ||| 0xFFFFFFFF00000000 else x[1]!
        pure (res, 0)
      | "funbox" =>
        let res :=
          if F.width == 64 then x[1]!
          else if (x[1]! >>> 32) == 0xFFFFFFFF then x[1]! &&& 0xFFFFFFFF
          else 0x7FC00000
        pure (res, 0)
      | _ => throw s!"ieee: unknown operation {pre}{name}"
  return if exc then fl else v

end Fiat.Ieee754
