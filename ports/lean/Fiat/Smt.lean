import Std.Data.HashMap
import Std.Data.HashSet
import Fiat.Ieee754
import Fiat.Meanings
import Fiat.Simulate

/-!
SMT-LIB2 export of a statement's meaning and `--meanings` CLI (`docs/SIMULATE.md` §2, §6).

Layer: port L5. Mirrors `ports/python/fiat/smt.py` term for term and evaluation
order for evaluation order so the SMT-LIB2 output is byte-identical. Also provides
the `--meanings` interactive request loop and `--smt` CLI entry point
`Fiat.Smt.runMeaningsCli`.
-/

namespace Fiat.Smt

open Fiat.Meanings
open Fiat.Simulate

def BV : String := "(_ BitVec 64)"
def B8 : String := "(_ BitVec 8)"
def MEM : String := "(Array (_ BitVec 64) (_ BitVec 8))"

private def rmName (k : Nat) : String :=
  match k with
  | 0 => "RNE"
  | 1 => "RTZ"
  | 2 => "RTN"
  | 3 => "RTP"
  | _ => "RNA"

private def fpParams? (W : UInt64) : Option (Nat × Nat) :=
  if W == 32 then some (8, 24)
  else if W == 64 then some (11, 53)
  else none

private def hexDigitChar (d : Nat) : Char :=
  if d < 10 then Char.ofNat ('0'.toNat + d)
  else Char.ofNat ('a'.toNat + d - 10)

def bvNat (v : Nat) (w : Nat := 64) : String := Id.run do
  let masked := v &&& ((1 <<< w) - 1)
  if w % 4 == 0 then
    let digits := w / 4
    let mut cs : List Char := []
    let mut x := masked
    for _ in [:digits] do
      cs := hexDigitChar (x &&& 0xF) :: cs
      x := x >>> 4
    return "#x" ++ String.ofList cs
  else
    let mut cs : List Char := []
    let mut x := masked
    for _ in [:w] do
      cs := (if (x &&& 1) != 0 then '1' else '0') :: cs
      x := x >>> 1
    return "#b" ++ String.ofList cs

def bv (v : UInt64) (w : Nat := 64) : String :=
  bvNat v.toNat w

inductive SVal where
  | const (v : UInt64)
  | sym (name : String)
  deriving Repr, BEq, Inhabited

private inductive SmtErr where
  | means (msg : String)
  | fault

private structure SymState where
  R : Std.HashMap (String × UInt64) SVal := {}
  S : Std.HashMap String SVal := {}
  T : Std.HashMap String SVal := {}
  mem : Option String := none
  npc : Option SVal := none
  trap : SVal := .const 0

private structure SmtState where
  lib : Lib
  here : UInt64
  size : UInt64
  lines : Array String := #[]
  names : Std.HashMap (String × String) String := {}
  n : Nat := 0
  undefs : Nat := 0
  fp : Bool := false
  inputs : Std.HashMap String String := {}
  traps : Array String := #[]
  wroteR : Std.HashSet (String × UInt64) := {}
  wroteS : Std.HashSet String := {}
  stored : Bool := false
  fileOrder : Std.HashMap String Nat := {}
  scalarOrder : Std.HashMap String Nat := {}

private abbrev SmtM := StateT SmtState (Except SmtErr)

private def badCompileErr : String := "cannot compile ? (unknown register or state)"

private def termStr (v : SVal) : String :=
  match v with
  | .const n => bv n
  | .sym s => s

private def nameTerm (sort term : String) : SmtM String := do
  let st ← get
  let key := (sort, term)
  match st.names.get? key with
  | some nm => return nm
  | none =>
    let n' := st.n + 1
    let nm := s!"t.{n'}"
    let line := s!"(define-fun {nm} () {sort} {term})"
    set { st with n := n', lines := st.lines.push line, names := st.names.insert key nm }
    return nm

private def declareConst (nm sort : String) : SmtM String := do
  modify fun st => { st with lines := st.lines.push s!"(declare-const {nm} {sort})" }
  return nm

private def freshUndef : SmtM SVal := do
  let st ← get
  let u' := st.undefs + 1
  set { st with undefs := u' }
  let nm ← declareConst s!"undef.{u'}" BV
  return .sym nm

private def mk (term : String) : SmtM SVal :=
  return .sym (← nameTerm BV term)

private def mkb (term : String) : SmtM String :=
  nameTerm "Bool" term

private def b2v (c : String) : SmtM SVal := do
  if c == "true" then return .const 1
  if c == "false" then return .const 0
  mk s!"(ite {c} {bv 1} {bv 0})"

private def iteVal (c : String) (a b : SVal) : SmtM SVal := do
  if a == b then return a
  if c == "true" then return a
  if c == "false" then return b
  mk s!"(ite {c} {termStr a} {termStr b})"

private def nz (v : SVal) : SmtM String := do
  match v with
  | .const n => return if n != 0 then "true" else "false"
  | .sym s => mkb s!"(distinct {s} {bv 0})"

private def eqb (a b : SVal) : SmtM String := do
  match a, b with
  | .const x, .const y => return if x == y then "true" else "false"
  | _, _ => mkb s!"(= {termStr a} {termStr b})"

private def notb (c : String) : SmtM String := do
  if c == "true" then return "false"
  if c == "false" then return "true"
  mkb s!"(not {c})"

private def andb (cs0 : List String) : SmtM String := do
  let cs := cs0.filter (· != "true")
  if cs.contains "false" then return "false"
  match cs with
  | [] => return "true"
  | [c] => return c
  | _ => mkb s!"(and {String.intercalate " " cs})"

private def orb (cs0 : List String) : SmtM String := do
  let cs := cs0.filter (· != "false")
  if cs.contains "true" then return "true"
  match cs with
  | [] => return "false"
  | [c] => return c
  | _ => mkb s!"(or {String.intercalate " " cs})"

private def getInput (key nm : String) (sort : String := BV) : SmtM String := do
  let st ← get
  match st.inputs.get? key with
  | some s => return s
  | none =>
    let s ← declareConst nm sort
    modify fun st' => { st' with inputs := st'.inputs.insert key s }
    return s

private def getReg (sst : SymState) (f : String) (i : UInt64) : SmtM (SVal × SymState) := do
  match sst.R.get? (f, i) with
  | some v => return (v, sst)
  | none =>
    let st ← get
    match st.lib.files.get? f with
    | none => throw (.means badCompileErr)
    | some (cnt, _) =>
      if i >= cnt then throw (.means badCompileErr)
      let nm ← getInput s!"r:{f}:{i}" s!"in.r.{f}.{i}" BV
      let v := SVal.sym nm
      return (v, { sst with R := sst.R.insert (f, i) v })

private def getScalar (sst : SymState) (nm : String) : SmtM (SVal × SymState) := do
  match sst.S.get? nm with
  | some v => return (v, sst)
  | none =>
    let st ← get
    if !st.lib.scalars.contains nm then
      throw (.means badCompileErr)
    let sym ← getInput s!"s:{nm}" s!"in.s.{nm}" BV
    let v := SVal.sym sym
    return (v, { sst with S := sst.S.insert nm v })

private def getMem (sst : SymState) : SmtM (String × SymState) := do
  match sst.mem with
  | some m => return (m, sst)
  | none =>
    let m ← getInput "mem" "in.mem" MEM
    return (m, { sst with mem := some m })

private def requireConst (v : SVal) (what : String) : SmtM UInt64 := do
  match v with
  | .const n => return n
  | .sym _ => throw (.means s!"SMT: {what} must be a constant")

private def smtUnop (o : String) (a : SVal) : SmtM SVal := do
  match a with
  | .const n => return .const (unop o n)
  | .sym s =>
    if o == "-" then mk s!"(bvneg {s})"
    else if o == "~" then mk s!"(bvnot {s})"
    else b2v (← mkb s!"(= {s} {bv 0})")

private def smtBinop (o : String) (a b : SVal) : SmtM SVal := do
  match a, b with
  | .const av, .const bv_ =>
    match binop o av bv_ with
    | .error e => throw (.means e)
    | .ok none => freshUndef
    | .ok (some r) => return .const r
  | _, _ =>
    let A := termStr a
    let B := termStr b
    match o with
    | "+" => mk s!"(bvadd {A} {B})"
    | "-" => mk s!"(bvsub {A} {B})"
    | "*" => mk s!"(bvmul {A} {B})"
    | "&" => mk s!"(bvand {A} {B})"
    | "|" => mk s!"(bvor {A} {B})"
    | "^" => mk s!"(bvxor {A} {B})"
    | "<<" => mk s!"(bvshl {A} {B})"
    | ">>" => mk s!"(bvashr {A} {B})"
    | "==" => b2v (← mkb s!"(= {A} {B})")
    | "!=" => b2v (← mkb s!"(distinct {A} {B})")
    | "<" => b2v (← mkb s!"(bvslt {A} {B})")
    | "<=" => b2v (← mkb s!"(bvsle {A} {B})")
    | ">" => b2v (← mkb s!"(bvsgt {A} {B})")
    | ">=" => b2v (← mkb s!"(bvsge {A} {B})" )
    | "/" | "%" =>
      let op := if o == "/" then "bvsdiv" else "bvsrem"
      let q ← mk s!"({op} {A} {B})"
      let eq ← eqb b (.const 0)
      let u ← freshUndef
      iteVal eq u q
    | _ => throw (.means s!"bad operator {o}")

private def smtExt (f : String) (n : UInt64) (x : SVal) : SmtM SVal := do
  if n == 64 then return x
  if n == 0 then return .const 0
  let kind := if f == "sext" then "sign" else "zero"
  mk s!"((_ {kind}_extend {64 - n.toNat}) ((_ extract {n.toNat - 1} 0) {termStr x}))"

-- ============================================================================
-- Floating-Point SMT-LIB2 export (mirrors smt.py class FP)
-- ============================================================================

private def fpSort (W : UInt64) (ewOpt : Option Nat := none) : String :=
  let (e, p) := (fpParams? W).get!
  s!"(_ FloatingPoint {ewOpt.getD e} {p})"

private def fpLow (W : UInt64) (x : SVal) : SmtM String := do
  if W == 64 then return termStr x
  match x with
  | .const n => return bv n 32
  | .sym s => nameTerm "(_ BitVec 32)" s!"((_ extract 31 0) {s})"

private def fpOf (W : UInt64) (x : SVal) : SmtM String := do
  let (e, p) := (fpParams? W).get!
  let lo ← fpLow W x
  nameTerm (fpSort W) s!"((_ to_fp {e} {p}) {lo})"

private def fpWiden (W : UInt64) (x : String) : SmtM String := do
  let (e, p) := (fpParams? W).get!
  nameTerm (fpSort W (some (e + 2))) s!"((_ to_fp {e + 2} {p}) RNE {x})"

private def fpRm (r : SVal) : SmtM String := do
  match r with
  | .const n => return if n < 5 then rmName n.toNat else "RNA"
  | .sym _ =>
    let mut t := "RNA"
    for k in [3, 2, 1, 0] do
      let c ← eqb r (.const (UInt64.ofNat k))
      t ← nameTerm "RoundingMode" s!"(ite {c} {rmName k} {t})"
    return t

private def fpBits (W : UInt64) (F : String) : SmtM SVal := do
  let b ← nameTerm s!"(_ BitVec {W})" s!"(fp.to_ieee_bv {F})"
  if W == 64 then return .sym b
  mk s!"((_ zero_extend 32) {b})"

private def fpPred (p F : String) : SmtM String :=
  mkb s!"({p} {F})"

private def fpIsNanBv (W : UInt64) (x : SVal) : SmtM String := do
  let (e, p) := (fpParams? W).get!
  let L ← fpLow W x
  let ex ← nameTerm s!"(_ BitVec {e})" s!"((_ extract {W.toNat - 2} {p - 1}) {L})"
  let fr ← nameTerm s!"(_ BitVec {p - 1})" s!"((_ extract {p - 2} 0) {L})"
  let c1 ← mkb s!"(= {ex} {bvNat ((1 <<< e) - 1) e})"
  let c2 ← mkb s!"(distinct {fr} {bvNat 0 (p - 1)})"
  andb [c1, c2]

private def fpIsSNanBv (W : UInt64) (x : SVal) : SmtM String := do
  let (_, p) := (fpParams? W).get!
  let L ← fpLow W x
  let q ← nameTerm "(_ BitVec 1)" s!"((_ extract {p - 2} {p - 2}) {L})"
  let c1 ← fpIsNanBv W x
  let c2 ← mkb s!"(= {q} #b0)"
  andb [c1, c2]

private def fpSignBv (W : UInt64) (x : SVal) : SmtM String :=
  mkb s!"(= ((_ extract {W.toNat - 1} {W.toNat - 1}) {termStr x}) #b1)"

private def fpFlags (nv : String := "false") (dz : String := "false")
    (of_ : String := "false") (uf : String := "false") (nx : String := "false") : SmtM SVal := do
  let mut v : SVal := .const 0
  for (c, bit) in [(nv, (16 : UInt64)), (dz, 8), (of_, 4), (uf, 2), (nx, 1)] do
    if c != "false" then
      let b ← iteVal c (.const bit) (.const 0)
      v ← smtBinop "|" v b
  return v

private def fpRoundingFlags (W : UInt64) (rRtn rRtp rW : String) (ew : Nat)
    : SmtM (String × String × String) := do
  let (e, p) := (fpParams? W).get!
  let S := fpSort W (some ew)
  let Fmt := if W == 32 then Ieee754.fmt32 else Ieee754.fmt64
  let maxBits := Ieee754.infVal Fmt 0 - 1
  let maxw ← nameTerm S s!"((_ to_fp {ew} {p}) RNE ((_ to_fp {e} {p}) {bv maxBits W.toNat}))"
  let minBits : UInt64 := (1 : UInt64) <<< UInt64.ofNat (p - 1)
  let minw ← nameTerm S s!"((_ to_fp {ew} {p}) RNE ((_ to_fp {e} {p}) {bv minBits W.toNat}))"
  let absw ← nameTerm S s!"(fp.abs {rW})"
  let pNan ← fpPred "fp.isNaN" rW
  let pInf ← fpPred "fp.isInfinite" rW
  let pZero ← fpPred "fp.isZero" rW
  let fin ← notb (← orb [pNan, pInf, pZero])
  let gtMax ← mkb s!"(fp.gt {absw} {maxw})"
  let of_ ← andb [fin, gtMax]
  let rtnNan ← fpPred "fp.isNaN" rRtn
  let notRtnNan ← notb rtnNan
  let eqRtnRtp ← mkb s!"(fp.eq {rRtn} {rRtp})"
  let notEq ← notb eqRtnRtp
  let nx ← andb [notRtnNan, notEq]
  let ltMin ← mkb s!"(fp.lt {absw} {minw})"
  let tiny ← andb [fin, ltMin]
  let notOf ← notb of_
  let uf ← andb [tiny, nx, notOf]
  return (of_, uf, nx)

private def fpArith (f : String) (W : UInt64) (a : Array SVal) : SmtM (SVal × SVal) := do
  let (e, _) := (fpParams? W).get!
  let S := fpSort W
  let SW := fpSort W (some (e + 2))
  let mut args := a.extract 1 (a.size - 1)
  if f == "fsub" then
    let flipped ← smtBinop "^" args[1]! (.const ((1 : UInt64) <<< UInt64.ofNat (W.toNat - 1)))
    args := args.set! 1 flipped
  let rmv := a[a.size - 1]!
  let mut F : Array String := #[]
  for x in args do
    F := F.push (← fpOf W x)
  let mut Wd : Array String := #[]
  for x in F do
    Wd := Wd.push (← fpWiden W x)
  let op :=
    match f with
    | "fadd" | "fsub" => "fp.add"
    | "fmul" => "fp.mul"
    | "fdiv" => "fp.div"
    | "fsqrt" => "fp.sqrt"
    | _ => "fp.fma"
  let atFn (r : String) (xs : Array String) (sort : String) : SmtM String :=
    nameTerm sort s!"({op} {r} {String.intercalate " " xs.toList})"
  let rm1 ← fpRm rmv
  let R ← atFn rm1 F S
  let rRtn ← atFn "RTN" F S
  let rRtp ← atFn "RTP" F S
  let rm2 ← fpRm rmv
  let RW ← atFn rm2 Wd SW
  let mut nanIns : List String := []
  for x in args do
    nanIns := nanIns ++ [← fpIsNanBv W x]
  let nanIn ← orb nanIns
  let mut snans : List String := []
  for x in args do
    snans := snans ++ [← fpIsSNanBv W x]
  let snan ← orb snans
  let rnan ← fpPred "fp.isNaN" R
  let notNanIn ← notb nanIn
  let newNan ← andb [rnan, notNanIn]
  let mut nv ← orb [snan, newNan]
  if f == "fma" then
    let i0 ← fpPred "fp.isInfinite" F[0]!
    let z1 ← fpPred "fp.isZero" F[1]!
    let c0 ← andb [i0, z1]
    let i1 ← fpPred "fp.isInfinite" F[1]!
    let z0 ← fpPred "fp.isZero" F[0]!
    let c1 ← andb [i1, z0]
    let zi ← orb [c0, c1]
    nv ← orb [nv, zi]
  let mut dz := "false"
  if f == "fdiv" then
    let z1 ← fpPred "fp.isZero" F[1]!
    let n0 ← fpPred "fp.isNaN" F[0]!
    let i0 ← fpPred "fp.isInfinite" F[0]!
    let z0 ← fpPred "fp.isZero" F[0]!
    let bad0 ← orb [n0, i0, z0]
    let ok0 ← notb bad0
    dz ← andb [z1, ok0]
  let (of_, uf, nx) ← fpRoundingFlags W rRtn rRtp RW (e + 2)
  let rBits ← fpBits W R
  let mut v ← iteVal rnan (.const (Ieee754.canon W)) rBits
  if f == "fsqrt" then
    let i0 ← fpPred "fp.isInfinite" F[0]!
    let p0 ← fpPred "fp.isPositive" F[0]!
    let posInf ← andb [i0, p0]
    let z0 ← fpPred "fp.isZero" F[0]!
    let keep ← orb [posInf, z0]
    v ← iteVal keep args[0]! v
  let fl ← fpFlags (nv := nv) (dz := dz) (of_ := of_) (uf := uf) (nx := nx)
  return (v, fl)

private def fpF2i (W : UInt64) (a : Array SVal) : SmtM (SVal × SVal) := do
  let N ← requireConst a[2]! "the width of f2i"
  let sgn ← requireConst a[3]! "the signedness of f2i"
  if N < 1 || N > 64 then throw .fault
  let mask := ones N
  let lo : UInt64 := if sgn != 0 then (0 : UInt64) - ((1 : UInt64) <<< (N - 1)) else 0
  let hi : UInt64 := if sgn != 0 then ((1 : UInt64) <<< (N - 1)) - 1 else mask
  let A ← fpOf W a[1]!
  let rm ← fpRm a[4]!
  let I ← nameTerm (fpSort W) s!"(fp.roundToIntegral {rm} {A})"
  let (e, p) := (fpParams? W).get!
  let lit (v : Int) : String :=
    let r := if v < 0 then s!"(- {-v}.0)" else s!"{v}.0"
    s!"((_ to_fp {e} {p}) RNE {r})"
  let (inr, conv) ←
    if sgn != 0 then
      let lim : Int := Int.ofNat (1 <<< (N.toNat - 1))
      let c1 ← mkb s!"(fp.lt {I} {lit lim})"
      let c2 ← mkb s!"(fp.geq {I} {lit (-lim)})"
      let inr ← andb [c1, c2]
      let conv ← nameTerm s!"(_ BitVec {N})" s!"((_ fp.to_sbv {N}) RTZ {I})"
      pure (inr, conv)
    else
      let lim : Int := Int.ofNat (1 <<< N.toNat)
      let c1 ← mkb s!"(fp.lt {I} {lit lim})"
      let c2 ← mkb s!"(fp.geq {I} {lit 0})"
      let inr ← andb [c1, c2]
      let conv ← nameTerm s!"(_ BitVec {N})" s!"((_ fp.to_ubv {N}) RTZ {I})"
      pure (inr, conv)
  let val ← if N == 64 then pure (.sym conv) else mk s!"((_ zero_extend {64 - N.toNat}) {conv})"
  let nan ← fpPred "fp.isNaN" A
  let neg ← fpPred "fp.isNegative" A
  let notNan ← notb nan
  let inf ← fpPred "fp.isInfinite" A
  let notInf ← notb inf
  let fin ← andb [notNan, notInf]
  let ok ← andb [fin, inr]
  let notNan2 ← notb nan
  let negNonNan ← andb [neg, notNan2]
  let sat ← iteVal negNonNan (.const (lo &&& mask)) (.const (hi &&& mask))
  let v ← iteVal ok val sat
  let eqIA ← mkb s!"(fp.eq {I} {A})"
  let notEqIA ← notb eqIA
  let nx ← andb [ok, notEqIA]
  let nv ← notb ok
  let fl ← fpFlags (nv := nv) (nx := nx)
  return (v, fl)

private def fpI2f (W : UInt64) (a : Array SVal) : SmtM (SVal × SVal) := do
  let N ← requireConst a[2]! "the width of i2f"
  let sgn ← requireConst a[3]! "the signedness of i2f"
  if sgn != 0 && N == 0 then throw .fault
  if N > 64 then throw .fault
  if N == 0 then
    let Fmt := if W == 32 then Ieee754.fmt32 else Ieee754.fmt64
    return (.const (Ieee754.zeroVal Fmt 0), .const 0)
  let (e, p) := (fpParams? W).get!
  let x ←
    if N == 64 then pure (termStr a[1]!)
    else nameTerm s!"(_ BitVec {N})" s!"((_ extract {N.toNat - 1} 0) {termStr a[1]!})"
  let conv := if sgn != 0 then "to_fp" else "to_fp_unsigned"
  let atFn (r : String) : SmtM String :=
    nameTerm (fpSort W) s!"((_ {conv} {e} {p}) {r} {x})"
  let rm ← fpRm a[4]!
  let R ← atFn rm
  let rRtn ← atFn "RTN"
  let rRtp ← atFn "RTP"
  let eqRR ← mkb s!"(fp.eq {rRtn} {rRtp})"
  let nx ← notb eqRR
  let v ← fpBits W R
  let fl ← fpFlags (nx := nx)
  return (v, fl)

private def fpF2f (a : Array SVal) : SmtM (SVal × SVal) := do
  let toF ← requireConst a[0]! "the format of f2f"
  let frmF ← requireConst a[1]! "the format of f2f"
  if (fpParams? frmF).isNone then throw .fault
  let A ← fpOf frmF a[2]!
  let nan ← fpPred "fp.isNaN" A
  let snan ← fpIsSNanBv frmF a[2]!
  if (fpParams? toF).isNone then throw .fault
  let (e, p) := (fpParams? toF).get!
  let (ef, _) := (fpParams? frmF).get!
  let ew := max e ef + 2
  let atFn (r : String) (wide : Bool := false) : SmtM String :=
    let eUse := if wide then ew else e
    nameTerm (fpSort toF (if wide then some ew else none)) s!"((_ to_fp {eUse} {p}) {r} {A})"
  let rm1 ← fpRm a[3]!
  let R ← atFn rm1
  let rRtn ← atFn "RTN"
  let rRtp ← atFn "RTP"
  let rm2 ← fpRm a[3]!
  let rWide ← atFn rm2 true
  let (of_, uf, nx) ← fpRoundingFlags toF rRtn rRtp rWide ew
  let rBits ← fpBits toF R
  let v ← iteVal nan (.const (Ieee754.canon toF)) rBits
  let fl ← fpFlags (nv := snan) (of_ := of_) (uf := uf) (nx := nx)
  return (v, fl)

mutual
private partial def smtCall (sst : SymState) (f : String) (a : Array SVal) : SmtM (SVal × SymState) := do
  if f != "load" && a.all (fun x => match x with | .const _ => true | _ => false) then
    let vals := a.map (fun x => match x with | .const v => v | _ => 0)
    match call f vals with
    | .error _ => return (← freshUndef, sst)
    | .ok none => return (← freshUndef, sst)
    | .ok (some v) => return (.const v, sst)
  let T := a.map termStr
  match f with
  | "sext" | "zext" =>
    match a[0]! with
    | .const n =>
      if (f == "sext" && (n < 1 || n > 64)) || n > 64 then
        return (← freshUndef, sst)
      return (← smtExt f n a[1]!, sst)
    | .sym _ =>
      if f == "zext" then
        let c ← mkb s!"(bvuge {T[0]!} {bv 64})"
        let shl ← smtBinop "<<" (.const 1) a[0]!
        let sub ← smtBinop "-" shl (.const 1)
        let masked ← smtBinop "&" a[1]! sub
        return (← iteVal c a[1]! masked, sst)
      else
        let sh ← smtBinop "-" (.const 64) a[0]!
        let shl ← smtBinop "<<" a[1]! sh
        return (← smtBinop ">>" shl sh, sst)
  | "ult" | "ule" =>
    return (← b2v (← mkb s!"(bv{f} {T[0]!} {T[1]!})"), sst)
  | "lshr" =>
    return (← mk s!"(bvlshr {T[0]!} {T[1]!})", sst)
  | "udiv" | "urem" =>
    let q ← mk s!"(bv{f} {T[0]!} {T[1]!})"
    let eq ← eqb a[1]! (.const 0)
    let u ← freshUndef
    return (← iteVal eq u q, sst)
  | "mulh" | "mulhu" | "mulhsu" =>
    let x := if f == "mulh" || f == "mulhsu" then "sign" else "zero"
    let y := if f == "mulh" then "sign" else "zero"
    return (← mk s!"((_ extract 127 64) (bvmul ((_ {x}_extend 64) {T[0]!}) ((_ {y}_extend 64) {T[1]!})))", sst)
  | "udiv128" | "urem128" | "sdiv128" | "srem128" =>
    let op :=
      match f with
      | "udiv128" => "bvudiv"
      | "urem128" => "bvurem"
      | "sdiv128" => "bvsdiv"
      | _ => "bvsrem"
    let x := if f.startsWith "s" then "sign" else "zero"
    let q ← mk s!"((_ extract 63 0) ({op} (concat {T[0]!} {T[1]!}) ((_ {x}_extend 64) {T[2]!})))"
    let eq ← eqb a[2]! (.const 0)
    let u ← freshUndef
    return (← iteVal eq u q, sst)
  | "load" =>
    let n ← requireConst a[0]! "the width of load"
    let (mem, sst') ← getMem sst
    let cnt := min n.toNat 8
    let mut parts : Array String := #[]
    for k in [:cnt] do
      let addr ← smtBinop "+" a[1]! (.const (UInt64.ofNat k))
      let b ← nameTerm B8 s!"(select {mem} {termStr addr})"
      parts := parts.push b
    if parts.isEmpty then
      return (.const 0, sst')
    let v ←
      if parts.size == 1 then pure parts[0]!
      else
        let rev := parts.toList.reverse
        nameTerm s!"(_ BitVec {8 * parts.size})" s!"(concat {String.intercalate " " rev})"
    if parts.size == 8 then
      return (.sym v, sst')
    else
      return (← mk s!"((_ zero_extend {64 - 8 * parts.size}) {v})", sst')
  | "clz" | "ctz" =>
    let mut v : SVal := .const 64
    for idx in [:64] do
      let k := 63 - idx
      let bitIdx := if f == "clz" then idx else k
      let c ← mkb s!"(= ((_ extract {bitIdx} {bitIdx}) {T[0]!}) #b1)"
      v ← iteVal c (.const (UInt64.ofNat k)) v
    return (v, sst)
  | "cpop" =>
    let mut parts : List String := []
    for i in [:64] do
      parts := parts ++ [s!"((_ zero_extend 63) ((_ extract {i} {i}) {T[0]!}))"]
    return (← mk ("(bvadd " ++ String.intercalate " " parts ++ ")"), sst)
  | "clmul" | "clmulh" | "clmulr" =>
    let w ← nameTerm "(_ BitVec 128)" s!"((_ zero_extend 64) {T[0]!})"
    let mut acc := "(_ bv0 128)"
    for i in [:64] do
      acc ← nameTerm "(_ BitVec 128)" s!"(bvxor {acc} (ite (= ((_ extract {i} {i}) {T[1]!}) #b1) (bvshl {w} (_ bv{i} 128)) (_ bv0 128)))"
    let (hi, lo) :=
      if f == "clmul" then (63, 0)
      else if f == "clmulh" then (127, 64)
      else (126, 63)
    return (← mk s!"((_ extract {hi} {lo}) {acc})", sst)
  | "crc32" =>
    let nb ← requireConst a[3]! "the byte count of crc32"
    if nb > ((1 : UInt64) <<< 20) then
      return (← freshUndef, sst)
    let mut acc ← smtBinop "&" a[1]! (.const 0xFFFFFFFF)
    let mut sst' := sst
    for k in [:8 * nb.toNat] do
      if k < 64 then
        let (sh, sst1) ← smtCall sst' "lshr" #[a[2]!, .const (UInt64.ofNat k)]
        sst' := sst1
        let bit ← smtBinop "&" sh (.const 1)
        acc ← smtBinop "^" acc bit
      let (shr, sst2) ← smtCall sst' "lshr" #[acc, .const 1]
      sst' := sst2
      let lsb ← smtBinop "&" acc (.const 1)
      let cond ← nz lsb
      let poly ← iteVal cond a[0]! (.const 0)
      acc ← smtBinop "^" shr poly
    return (acc, sst')
  | "fits" =>
    let n ← requireConst a[0]! "the width of fits"
    if n == 0 then return (← freshUndef, sst)
    if n >= 64 then return (.const 1, sst)
    let ex ← smtExt "sext" n a[1]!
    return (← b2v (← eqb ex a[1]!), sst)
  | "decodebitmasks" =>
    let res ← smtBitmasks a[0]! a[1]! a[2]!
    return (res, sst)
  | _ =>
    if f.startsWith "fexc." || Ieee754.arity f >= 0 then
      let exc := f.startsWith "fexc."
      let sub := if exc then (f.drop 5).toString else f
      let saved ← get
      match (fpCompute sub a).run saved with
      | .ok ((v, fl), st') =>
        set st'
        return (if exc then fl else v, sst)
      | .error .fault =>
        modify fun st => { st with fp := true }
        return (← freshUndef, sst)
      | .error (.means msg) =>
        throw (.means msg)
    else
      throw (.means f)

private partial def smtBitmasks (N immr imms : SVal) : SmtM SVal := do
  let bad ← freshUndef
  let mut cases : Array SVal := #[]
  for L in [1, 2, 3, 4, 5, 6] do
    let levels : UInt64 := ((1 : UInt64) <<< UInt64.ofNat L) - 1
    let esize : Nat := 1 <<< L
    let S ← smtBinop "&" imms (.const levels)
    let R ← smtBinop "&" immr (.const levels)
    let sp1 ← smtBinop "+" S (.const 1)
    let shl1 ← smtBinop "<<" (.const 1) sp1
    let welem ← smtBinop "-" shl1 (.const 1)
    let emask : UInt64 := if esize == 64 then M else ((1 : UInt64) <<< UInt64.ofNat esize) - 1
    let (r1, _) ← smtCall {} "lshr" #[welem, R]
    let subR ← smtBinop "-" (.const (UInt64.ofNat esize)) R
    let l1 ← smtBinop "<<" welem subR
    let or1 ← smtBinop "|" r1 l1
    let rot ← smtBinop "&" or1 (.const emask)
    let mut rep : UInt64 := 0
    let mut k : Nat := 0
    while k < 64 do
      rep := rep + ((1 : UInt64) <<< UInt64.ofNat k)
      k := k + esize
    let eqSL ← eqb S (.const levels)
    let mulRep ← smtBinop "*" rot (.const rep)
    let c ← iteVal eqSL bad mulRep
    cases := cases.push c
  let mut v := bad
  for L in [1, 2, 3, 4, 5] do
    let notImms ← smtUnop "~" imms
    let masked ← smtBinop "&" notImms (.const ((1 : UInt64) <<< UInt64.ofNat L))
    let cond ← nz masked
    v ← iteVal cond cases[L - 1]! v
  let eq1 ← eqb N (.const 1)
  let eq0 ← eqb N (.const 0)
  let inner ← iteVal eq0 v bad
  iteVal eq1 cases[5]! inner

private partial def fpCompute (f : String) (a : Array SVal) : SmtM (SVal × SVal) := do
  modify fun st => { st with fp := true }
  let ar := Ieee754.arity f
  if a.size != ar.toNat then
    throw (.means s!"ieee: {f} takes {ar} arguments")
  if f == "f2f" then
    return (← fpF2f a)
  let W ← requireConst a[0]! s!"the format of {f}"
  if (fpParams? W).isNone then throw .fault
  match f with
  | "fadd" | "fsub" | "fmul" | "fdiv" | "fsqrt" | "fma" => fpArith f W a
  | "f2i" => fpF2i W a
  | "i2f" => fpI2f W a
  | "feq" | "flt" | "fle" =>
    let A ← fpOf W a[1]!
    let B ← fpOf W a[2]!
    let op := if f == "feq" then "fp.eq" else if f == "flt" then "fp.lt" else "fp.leq"
    let cmp ← mkb s!"({op} {A} {B})"
    let v ← b2v cmp
    let nv ←
      if f == "feq" then
        let s1 ← fpIsSNanBv W a[1]!
        let s2 ← fpIsSNanBv W a[2]!
        orb [s1, s2]
      else
        let n1 ← fpIsNanBv W a[1]!
        let n2 ← fpIsNanBv W a[2]!
        orb [n1, n2]
    let fl ← fpFlags (nv := nv)
    return (v, fl)
  | "fmin" | "fmax" =>
    let A ← fpOf W a[1]!
    let B ← fpOf W a[2]!
    let na ← fpIsNanBv W a[1]!
    let nb ← fpIsNanBv W a[2]!
    let sa_sn ← fpIsSNanBv W a[1]!
    let sb_sn ← fpIsSNanBv W a[2]!
    let nv ← orb [sa_sn, sb_sn]
    let sa ← fpSignBv W a[1]!
    let sb ← fpSignBv W a[2]!
    let (eqpick, gt) ←
      if f == "fmax" then
        let nsa ← notb sa
        let ep ← orb [nsa, sb]
        let g ← mkb s!"(fp.gt {A} {B})"
        pure (ep, g)
      else
        let nsb ← notb sb
        let ep ← orb [sa, nsb]
        let g ← mkb s!"(fp.lt {A} {B})"
        pure (ep, g)
    let eqAB ← mkb s!"(fp.eq {A} {B})"
    let p1 ← iteVal eqpick a[1]! a[2]!
    let p2 ← iteVal gt a[1]! a[2]!
    let ordered ← iteVal eqAB p1 p2
    let bothNan ← andb [na, nb]
    let i1 ← iteVal nb a[1]! ordered
    let i2 ← iteVal na a[2]! i1
    let v ← iteVal bothNan (.const (Ieee754.canon W)) i2
    let fl ← fpFlags (nv := nv)
    return (v, fl)
  | "fclass" =>
    let (e, p) := (fpParams? W).get!
    let L ← fpLow W a[1]!
    let sgn ← mkb s!"(= ((_ extract {W.toNat - 1} {W.toNat - 1}) {L}) #b1)"
    let ex ← nameTerm s!"(_ BitVec {e})" s!"((_ extract {W.toNat - 2} {p - 1}) {L})"
    let fr ← nameTerm s!"(_ BitVec {p - 1})" s!"((_ extract {p - 2} 0) {L})"
    let ex1 ← mkb s!"(= {ex} {bvNat ((1 <<< e) - 1) e})"
    let ex0 ← mkb s!"(= {ex} {bvNat 0 e})"
    let fr0 ← mkb s!"(= {fr} {bvNat 0 (p - 1)})"
    let mut v ← iteVal sgn (.const ((1 : UInt64) <<< 1)) (.const ((1 : UInt64) <<< 6))
    let subVal ← iteVal sgn (.const ((1 : UInt64) <<< 2)) (.const ((1 : UInt64) <<< 5))
    v ← iteVal ex0 subVal v
    let cZero ← andb [ex0, fr0]
    let zeroVal ← iteVal sgn (.const ((1 : UInt64) <<< 3)) (.const ((1 : UInt64) <<< 4))
    v ← iteVal cZero zeroVal v
    let cInf ← andb [ex1, fr0]
    let infVal ← iteVal sgn (.const ((1 : UInt64) <<< 0)) (.const ((1 : UInt64) <<< 7))
    v ← iteVal cInf infVal v
    let isN ← fpIsNanBv W a[1]!
    let isSN ← fpIsSNanBv W a[1]!
    let nanVal ← iteVal isSN (.const ((1 : UInt64) <<< 8)) (.const ((1 : UInt64) <<< 9))
    v ← iteVal isN nanVal v
    return (v, .const 0)
  | "fprop" =>
    let (_, p) := (fpParams? W).get!
    let m := ones W
    let q : UInt64 := (1 : UInt64) <<< UInt64.ofNat (p - 2)
    let qa1 ← smtBinop "|" a[1]! (.const q)
    let qa ← smtBinop "&" qa1 (.const m)
    let qb1 ← smtBinop "|" a[2]! (.const q)
    let qb ← smtBinop "&" qb1 (.const m)
    let n2 ← fpIsNanBv W a[2]!
    let m2 ← smtBinop "&" a[2]! (.const m)
    let mut v ← iteVal n2 m2 (.const (Ieee754.canon W))
    let n1 ← fpIsNanBv W a[1]!
    let m1 ← smtBinop "&" a[1]! (.const m)
    v ← iteVal n1 m1 v
    let sn2 ← fpIsSNanBv W a[2]!
    v ← iteVal sn2 qb v
    let sn1 ← fpIsSNanBv W a[1]!
    v ← iteVal sn1 qa v
    let sn1b ← fpIsSNanBv W a[1]!
    let sn2b ← fpIsSNanBv W a[2]!
    let nv ← orb [sn1b, sn2b]
    let fl ← fpFlags (nv := nv)
    return (v, fl)
  | "fisnan" =>
    let n ← fpIsNanBv W a[1]!
    return (← b2v n, .const 0)
  | "fissnan" =>
    let sn ← fpIsSNanBv W a[1]!
    return (← b2v sn, .const 0)
  | "frint" =>
    let (_, p) := (fpParams? W).get!
    let A ← fpOf W a[1]!
    let rm ← fpRm a[2]!
    let I ← nameTerm (fpSort W) s!"(fp.roundToIntegral {rm} {A})"
    let nan ← fpIsNanBv W a[1]!
    let pInf ← fpPred "fp.isInfinite" A
    let pZero ← fpPred "fp.isZero" A
    let keep ← orb [pInf, pZero]
    let qNan ← smtBinop "|" a[1]! (.const ((1 : UInt64) <<< UInt64.ofNat (p - 2)))
    let iBits ← fpBits W I
    let inner ← iteVal keep a[1]! iBits
    let v ← iteVal nan qNan inner
    let notNan ← notb nan
    let notKeep ← notb keep
    let eqIA ← mkb s!"(fp.eq {I} {A})"
    let notEqIA ← notb eqIA
    let nx ← andb [notNan, notKeep, notEqIA]
    let nv ← fpIsSNanBv W a[1]!
    let fl ← fpFlags (nv := nv) (nx := nx)
    return (v, fl)
  | "fjcvt" =>
    let x := termStr a[1]!
    let ex ← mk s!"((_ zero_extend 53) ((_ extract 62 52) {x}))"
    let fr ← mk s!"((_ zero_extend 12) ((_ extract 51 0) {x}))"
    let neg ← mkb s!"(= ((_ extract 63 63) {x}) #b1)"
    let special ← eqb ex (.const 0x7FF)
    let sub ← eqb ex (.const 0)
    let frOr ← smtBinop "|" fr (.const ((1 : UInt64) <<< 52))
    let Mn ← iteVal sub fr frOr
    let exSel ← iteVal sub (.const 1) ex
    let E ← smtBinop "-" exSel (.const 1075)
    let pos ← mkb s!"(bvsge {termStr E} {bv 0})"
    let t ← smtUnop "-" E
    let (m0, _) ← smtCall {} "lshr" #[Mn, t]
    let mShl ← smtBinop "<<" m0 t
    let exact ← eqb mShl Mn
    let mnShl ← smtBinop "<<" Mn E
    let m ← iteVal pos mnShl m0
    let ule ← mkb s!"(bvule {termStr m} {bv ((1 : UInt64) <<< 31)})"
    let uleV ← b2v ule
    let ult ← mkb s!"(bvult {termStr m} {bv ((1 : UInt64) <<< 31)})"
    let ultV ← b2v ult
    let small ← iteVal neg uleV ultV
    let notPos ← notb pos
    let nzSmall ← nz small
    let eqM0 ← eqb m (.const 0)
    let eqMn0 ← eqb Mn (.const 0)
    let notEqMn0 ← notb eqMn0
    let bad1 ← andb [eqM0, neg, notEqMn0]
    let notBad1 ← notb bad1
    let eqMn0b ← eqb Mn (.const 0)
    let bad2 ← andb [neg, eqMn0b]
    let notBad2 ← notb bad2
    let ok ← andb [notPos, exact, nzSmall, notBad1, notBad2]
    let negM ← smtUnop "-" m
    let signedM ← iteVal neg negM m
    let low ← smtBinop "&" signedM (.const 0xFFFFFFFF)
    let okBit ← iteVal ok (.const ((1 : UInt64) <<< 32)) (.const 0)
    let withOk ← smtBinop "|" low okBit
    let v ← iteVal special (.const 0) withOk
    let flOk ← iteVal ok (.const 0) (.const 1)
    let fl ← iteVal special (.const 16) flOk
    return (v, fl)
  | "fbox" =>
    if W == 32 then
      let lo ← smtBinop "&" a[1]! (.const 0xFFFFFFFF)
      let boxed ← smtBinop "|" lo (.const 0xFFFFFFFF00000000)
      return (boxed, .const 0)
    else
      return (a[1]!, .const 0)
  | "funbox" =>
    if W == 64 then
      return (a[1]!, .const 0)
    let (hi, _) ← smtCall {} "lshr" #[a[1]!, .const 32]
    let boxed ← eqb hi (.const 0xFFFFFFFF)
    let lo ← smtBinop "&" a[1]! (.const 0xFFFFFFFF)
    let v ← iteVal boxed lo (.const 0x7FC00000)
    return (v, .const 0)
  | _ => throw (.means s!"ieee: unknown operation {f}")
end

-- ============================================================================
-- Symbolic execution of expressions, statements, and merging
-- ============================================================================

private partial def symExpr (sst : SymState) (x : Expr) : SmtM (SVal × SymState) := do
  let st ← get
  match x with
  | .k v => return (.const v, sst)
  | .pc => return (.const st.here, sst)
  | .pcn => return (.const (st.here + st.size), sst)
  | .tmp nm => return (sst.T.getD nm (.const 0), sst)
  | .st nm => getScalar sst nm
  | .reg f i lo bits _ =>
    let (v, sst') ← getReg sst f i
    if lo == 0 && bits == 64 then return (v, sst')
    let (sh, sst'') ← smtCall sst' "lshr" #[v, .const lo]
    let masked ← smtBinop "&" sh (.const (ones bits))
    return (masked, sst'')
  | .undef => return (← freshUndef, sst)
  | .un o a =>
    let (av, sst') ← symExpr sst a
    return (← smtUnop o av, sst')
  | .bin o a b =>
    let (av, sst1) ← symExpr sst a
    let (bv_, sst2) ← symExpr sst1 b
    return (← smtBinop o av bv_, sst2)
  | .call f args =>
    let mut sstCur := sst
    let mut vals : Array SVal := #[]
    for a in args do
      let (v, sstNext) ← symExpr sstCur a
      vals := vals.push v
      sstCur := sstNext
    smtCall sstCur f vals
  | _ => throw (.means badCompileErr)

private def symStore (sst : SymState) (nVal aVal vVal : SVal) : SmtM SymState := do
  let n ← requireConst nVal "the width of store"
  let (mem0, sst') ← getMem sst
  let mut mem := mem0
  for k in [:n.toNat] do
    let byte ←
      if k < 8 then
        nameTerm B8 s!"((_ extract {8 * k + 7} {8 * k}) {termStr vVal})"
      else
        pure (bv 0 8)
    let addr ← smtBinop "+" aVal (.const (UInt64.ofNat k))
    mem ← nameTerm MEM s!"(store {mem} {termStr addr} {byte})"
  modify fun st => { st with stored := true }
  return { sst' with mem := some mem }

private def mergeStates (c : String) (th0 el0 : SymState) : SmtM SymState := do
  let st ← get
  let pcn := SVal.const (st.here + st.size)
  let aNpc := th0.npc.getD pcn
  let bNpc := el0.npc.getD pcn
  let npc ←
    if th0.npc.isNone && el0.npc.isNone then pure none
    else pure (some (← iteVal c aNpc bNpc))
  let trap ← iteVal c th0.trap el0.trap
  let mut th := th0
  let mut el := el0
  -- Registers sorted by (fileOrder, idx)
  let mut rKeys : Array (String × UInt64) := #[]
  let mut rSeen : Std.HashSet (String × UInt64) := {}
  for (k, _) in th.R do
    if !rSeen.contains k then rSeen := rSeen.insert k; rKeys := rKeys.push k
  for (k, _) in el.R do
    if !rSeen.contains k then rSeen := rSeen.insert k; rKeys := rKeys.push k
  let rSorted := rKeys.qsort fun a b =>
    let oa := st.fileOrder.getD a.1 0
    let ob := st.fileOrder.getD b.1 0
    if oa != ob then oa < ob else a.2 < b.2
  let mut newR : Std.HashMap (String × UInt64) SVal := {}
  for (f, i) in rSorted do
    let (vt, th') ← getReg th f i
    th := th'
    let (ve, el') ← getReg el f i
    el := el'
    let merged ← iteVal c vt ve
    newR := newR.insert (f, i) merged
  -- Scalars sorted by scalarOrder
  let mut sKeys : Array String := #[]
  let mut sSeen : Std.HashSet String := {}
  for (k, _) in th.S do
    if !sSeen.contains k then sSeen := sSeen.insert k; sKeys := sKeys.push k
  for (k, _) in el.S do
    if !sSeen.contains k then sSeen := sSeen.insert k; sKeys := sKeys.push k
  let sSorted := sKeys.qsort fun a b =>
    st.scalarOrder.getD a 0 < st.scalarOrder.getD b 0
  let mut newS : Std.HashMap String SVal := {}
  for nm in sSorted do
    let (vt, th') ← getScalar th nm
    th := th'
    let (ve, el') ← getScalar el nm
    el := el'
    let merged ← iteVal c vt ve
    newS := newS.insert nm merged
  -- Temporaries sorted by name
  let mut tKeys : Array String := #[]
  let mut tSeen : Std.HashSet String := {}
  for (k, _) in th.T do
    if !tSeen.contains k then tSeen := tSeen.insert k; tKeys := tKeys.push k
  for (k, _) in el.T do
    if !tSeen.contains k then tSeen := tSeen.insert k; tKeys := tKeys.push k
  let tSorted := tKeys.qsort (· < ·)
  let mut newT : Std.HashMap String SVal := {}
  for nm in tSorted do
    let vt := th.T.getD nm (.const 0)
    let ve := el.T.getD nm (.const 0)
    let merged ← iteVal c vt ve
    newT := newT.insert nm merged
  -- Memory
  let newMem ←
    if th.mem != el.mem then
      let (mt, th') ← getMem th
      th := th'
      let (me, el') ← getMem el
      el := el'
      let merged ← nameTerm MEM s!"(ite {c} {mt} {me})"
      pure (some merged)
    else
      pure th.mem
  return { R := newR, S := newS, T := newT, mem := newMem, npc := npc, trap := trap }

private partial def symBody (sst0 : SymState) (b : Array Stmt) : SmtM SymState := do
  let mut sst := sst0
  for x in b do
    match x with
    | .trap why =>
      let st ← get
      let idx :=
        match st.traps.findIdx? (· == why) with
        | some i => i
        | none => st.traps.size
      if idx == st.traps.size then
        set { st with traps := st.traps.push why }
      sst := { sst with trap := .const (UInt64.ofNat (idx + 1)) }
    | .store ne ae ve =>
      let (n, sst1) ← symExpr sst ne
      let (a, sst2) ← symExpr sst1 ae
      let (v, sst3) ← symExpr sst2 ve
      sst ← symStore sst3 n a v
    | .ifStmt ce th el =>
      let (cv, sst1) ← symExpr sst ce
      let c ← nz cv
      if c == "true" then
        sst ← symBody sst1 th
      else if c == "false" then
        sst ← symBody sst1 el
      else
        let thSt ← symBody sst1 th
        let elSt ← symBody sst1 el
        sst ← mergeStates c thSt elSt
    | .wpc e =>
      let (v, sst1) ← symExpr sst e
      sst := { sst1 with npc := some v }
    | .wtmp nm e =>
      let (v, sst1) ← symExpr sst e
      sst := { sst1 with T := sst1.T.insert nm v }
    | .wst nm e =>
      let (v, sst1) ← symExpr sst e
      let st ← get
      match st.lib.scalars.get? nm with
      | none => throw (.means badCompileErr)
      | some w =>
        let masked ← smtBinop "&" v (.const (ones w))
        sst := { sst1 with S := sst1.S.insert nm masked }
        modify fun s => { s with wroteS := s.wroteS.insert nm }
    | .wreg f i lo bits mode e =>
      let (v, sst1) ← symExpr sst e
      let st ← get
      match st.lib.files.get? f with
      | none => throw (.means badCompileErr)
      | some (cnt, _) =>
        if i >= cnt then throw (.means badCompileErr)
        let mask := ones bits
        let (nv, sst2) ←
          if lo == 0 && bits == 64 then
            pure (v, sst1)
          else if mode == "zext" then
            let m ← smtBinop "&" v (.const mask)
            let sh ← smtBinop "<<" m (.const lo)
            pure (sh, sst1)
          else if mode == "sext" then
            pure (← smtExt "sext" bits v, sst1)
          else
            let mk_ := mask <<< lo
            let (oldV, sst1') ← getReg sst1 f i
            let keepOld ← smtBinop "&" oldV (.const (M ^^^ mk_))
            let shifted ← smtBinop "<<" v (.const lo)
            let insNew ← smtBinop "&" shifted (.const mk_)
            let merged ← smtBinop "|" keepOld insNew
            pure (merged, sst1')
        sst := { sst2 with R := sst2.R.insert (f, i) nv }
        modify fun s => { s with wroteR := s.wroteR.insert (f, i) }
    | _ => pure ()
  return sst

def exportSmt (lib : Lib) (ir : Array Stmt) (here size : UInt64)
    (stmt : String := "") (where_ : String := "") : Except String String := do
  let mut fo : Std.HashMap String Nat := {}
  for i in [:lib.fileOrder.size] do
    fo := fo.insert lib.fileOrder[i]! i
  let mut so : Std.HashMap String Nat := {}
  for i in [:lib.scalarOrder.size] do
    so := so.insert lib.scalarOrder[i]! i
  let initSt : SmtState := {
    lib := lib, here := here, size := size, fileOrder := fo, scalarOrder := so
  }
  let action : SmtM (Array String) := do
    let sst ← symBody {} ir
    let st ← get
    let mut out : Array String := #[]
    let npc := sst.npc.getD (.const (here + size))
    out := out.push s!"(define-fun out.pc () {BV} {termStr npc})"
    out := out.push s!"(define-fun out.trap () {BV} {termStr sst.trap})"
    let mut rArr : Array (String × UInt64) := #[]
    for k in st.wroteR do
      rArr := rArr.push k
    let rSorted := rArr.qsort fun a b =>
      let oa := st.fileOrder.getD a.1 0
      let ob := st.fileOrder.getD b.1 0
      if oa != ob then oa < ob else a.2 < b.2
    let mut sstCur := sst
    for (f, i) in rSorted do
      let (v, sstNext) ← getReg sstCur f i
      sstCur := sstNext
      out := out.push s!"(define-fun out.r.{f}.{i} () {BV} {termStr v})"
    let mut sArr : Array String := #[]
    for nm in st.wroteS do
      sArr := sArr.push nm
    let sSorted := sArr.qsort fun a b =>
      st.scalarOrder.getD a 0 < st.scalarOrder.getD b 0
    for nm in sSorted do
      let (v, sstNext) ← getScalar sstCur nm
      sstCur := sstNext
      out := out.push s!"(define-fun out.s.{nm} () {BV} {termStr v})"
    if st.stored then
      let (m, _) ← getMem sstCur
      out := out.push s!"(define-fun out.mem () {MEM} {m})"
    let stFinal ← get
    return stFinal.lines ++ out
  match action.run initSt with
  | .error (.means e) => throw e
  | .error .fault => throw "SMT: unexpected fault"
  | .ok (body, stFinal) =>
    let mut head : Array String := #[
      s!"; fiat meaning: {stmt}",
      s!"; where {where_}",
      s!"; pc {hexStr here} size {size}"
    ]
    for k in [:stFinal.traps.size] do
      head := head.push s!"; trap {k + 1} {stFinal.traps[k]!}"
    let logic := if stFinal.fp then "QF_ABVFP" else "QF_ABV"
    head := head.push s!"(set-logic {logic})"
    return String.intercalate "\n" (head ++ body).toList

-- ============================================================================
-- `--meanings` request loop & CLI
-- ============================================================================

private def bindStmt (lib : Lib) (kind : String) (pc : UInt64) (stmt : String)
    : Except String (Option (Meaning × Array Stmt)) := do
  match lib.find stmt (kind == "p") with
  | none => return none
  | some (m, f) =>
    let ir ← lib.bind m f [("$", pc)]
    return some (m, ir)

def handleRequest (lib : Lib) (line : String) : List String :=
  let fields := line.splitOn "\t"
  match fields with
  | ["IR", kind, pcStr, stmt] =>
    match parseNum pcStr with
    | .error e => [s!"BAD\t{e}"]
    | .ok pc =>
      match bindStmt lib kind pc stmt with
      | .error e => [s!"ERR\t{e}"]
      | .ok none => ["NONE"]
      | .ok (some (m, ir)) => [s!"OK\t{m.where_}\t{irRepr ir}"]
  | ["RUN", kind, pcStr, sizeStr, undefStr, regsStr, scalarsStr, memStr, stmt] =>
    let res : Except String (List String) := do
      let pc ← parseNum pcStr
      let size ← parseNum sizeStr
      let undef ←
        if undefStr == "track" then pure UndefMode.track
        else if undefStr == "stop" then pure UndefMode.stop
        else pure (UndefMode.fixed (← parseNum undefStr))
      let mach0 ← parseState lib regsStr scalarsStr memStr
      match bindStmt lib kind pc stmt with
      | .error e => return [s!"ERR\t{e}"]
      | .ok none => return ["NONE"]
      | .ok (some (_, ir)) =>
        match Simulate.run lib ir mach0 pc size undef with
        | .error (.means e) => return [s!"ERR\t{e}"]
        | .error (.fault e) => return [s!"FAULT\t{e}"]
        | .ok (r, mach1) => return [answerRun lib mach0 mach1 r]
    match res with
    | .ok lines => lines
    | .error e => [s!"BAD\t{e}"]
  | ["SMT", kind, pcStr, sizeStr, stmt] =>
    let res : Except String (List String) := do
      let pc ← parseNum pcStr
      let size ← parseNum sizeStr
      match bindStmt lib kind pc stmt with
      | .error e => return [s!"ERR\t{e}"]
      | .ok none => return ["NONE"]
      | .ok (some (m, ir)) =>
        match exportSmt lib ir pc size stmt m.where_ with
        | .error e => return [s!"ERR\t{e}"]
        | .ok txt =>
          let ls := txt.splitOn "\n"
          return s!"OK\t{ls.length}" :: ls
    match res with
    | .ok lines => lines
    | .error e => [s!"BAD\t{e}"]
  | _ => ["BAD\tunknown request"]

private def usageStr : String :=
  "usage: fiat --meanings LIB[,LIB...]                       requests on stdin (docs/SIMULATE.md)\n" ++
  "       fiat --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   SMT-LIB2 on stdout\n"

private def stripTrailingCR (s : String) : String :=
  if s.endsWith "\n" then
    let s1 := (s.dropEnd 1).toString
    if s1.endsWith "\r" then (s1.dropEnd 1).toString else s1
  else if s.endsWith "\r" then
    (s.dropEnd 1).toString
  else s

def serve (lib : Lib) : IO Unit := do
  let stdin ← IO.getStdin
  let stdout ← IO.getStdout
  while true do
    let raw ← stdin.getLine
    if raw.isEmpty then break
    let line := stripTrailingCR raw
    if line.isEmpty then continue
    let ans := handleRequest lib line
    stdout.putStr (String.intercalate "\n" ans ++ "\n")
    stdout.flush

/-- Entry point for `fiat --meanings ...`. `args` are the arguments after `--meanings`. -/
def runMeaningsCli (args : List String) : IO UInt32 := do
  let stdout ← IO.getStdout
  let stderr ← IO.getStderr
  match args with
  | [] =>
    stderr.putStr usageStr
    return 2
  | libArg :: rest =>
    let paths := libArg.splitOn ","
    let lib ←
      match ← Lib.load paths with
      | .error e =>
        stdout.putStr s!"ERR\t{e}\n"
        stdout.flush
        return 1
      | .ok l => pure l
    match rest with
    | [] =>
      stdout.putStr "READY\n"
      stdout.flush
      serve lib
      return 0
    | "--smt" :: stmt :: tail =>
      let portable := tail.contains "--portable"
      let kind := if portable then "p" else "n"
      let pos := tail.filter (· != "--portable")
      let pc := pos.getD 0 "0"
      let size := pos.getD 1 "4"
      let req := String.intercalate "\t" ["SMT", kind, pc, size, stmt]
      let ans := handleRequest lib req
      match ans with
      | first :: restLines =>
        if first.startsWith "OK" then
          stdout.putStr (String.intercalate "\n" restLines ++ "\n")
          stdout.flush
          return 0
        else
          stderr.putStr s!"fiat: {first}\n"
          return 1
      | [] =>
        stderr.putStr "fiat: BAD\tempty response\n"
        return 1
    | _ =>
      stderr.putStr usageStr
      return 2

end Fiat.Smt
