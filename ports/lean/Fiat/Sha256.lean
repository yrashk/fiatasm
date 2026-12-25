/-!
Pure Lean 4 SHA-256 (FIPS 180-4) over `ByteArray`.

Layer: shared utility for L1 canonical rule/shape identity (`Fiat.Model`) and L3 queries.
-/

namespace Fiat.Sha256

private def kTable : Array UInt32 := #[
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
]

@[inline] private def rotr (x n : UInt32) : UInt32 :=
  (x >>> n) ||| (x <<< (32 - n))

@[inline] private def hexNibble (n : UInt8) : Char :=
  if n < 10 then Char.ofNat (48 + n.toNat) else Char.ofNat (87 + n.toNat)

/-- Two lowercase hex characters for a single byte. -/
def hexByte (b : UInt8) : String :=
  String.ofList [hexNibble (b >>> 4), hexNibble (b &&& 0x0f)]

/-- Compute the 32-byte SHA-256 digest of `msg`. -/
def sha256 (msg : ByteArray) : ByteArray := Id.run do
  let mut h0 : UInt32 := 0x6a09e667
  let mut h1 : UInt32 := 0xbb67ae85
  let mut h2 : UInt32 := 0x3c6ef372
  let mut h3 : UInt32 := 0xa54ff53a
  let mut h4 : UInt32 := 0x510e527f
  let mut h5 : UInt32 := 0x9b05688c
  let mut h6 : UInt32 := 0x1f83d9ab
  let mut h7 : UInt32 := 0x5be0cd19
  let bitLen : UInt64 := UInt64.ofNat msg.size * 8
  let mut m := msg.push 0x80
  while m.size % 64 != 56 do
    m := m.push 0
  for i in [:8] do
    let shift : UInt64 := UInt64.ofNat ((7 - i) * 8)
    m := m.push ((bitLen >>> shift) &&& 0xff).toUInt8
  let nBlocks := m.size / 64
  let mut w : Array UInt32 := Array.replicate 64 0
  for blk in [:nBlocks] do
    let base := blk * 64
    for i in [:16] do
      let off := base + 4 * i
      let word : UInt32 :=
        ((m.get! off).toUInt32 <<< 24) |||
        ((m.get! (off + 1)).toUInt32 <<< 16) |||
        ((m.get! (off + 2)).toUInt32 <<< 8) |||
        (m.get! (off + 3)).toUInt32
      w := w.set! i word
    for i in [16:64] do
      let w15 := w[i - 15]!
      let w2 := w[i - 2]!
      let s0 := rotr w15 7 ^^^ rotr w15 18 ^^^ (w15 >>> 3)
      let s1 := rotr w2 17 ^^^ rotr w2 19 ^^^ (w2 >>> 10)
      w := w.set! i (w[i - 16]! + s0 + w[i - 7]! + s1)
    let mut a := h0
    let mut b := h1
    let mut c := h2
    let mut d := h3
    let mut e := h4
    let mut f := h5
    let mut g := h6
    let mut h := h7
    for i in [:64] do
      let s1 := rotr e 6 ^^^ rotr e 11 ^^^ rotr e 25
      let ch := (e &&& f) ^^^ ((~~~e) &&& g)
      let t1 := h + s1 + ch + kTable[i]! + w[i]!
      let s0 := rotr a 2 ^^^ rotr a 13 ^^^ rotr a 22
      let maj := (a &&& b) ^^^ (a &&& c) ^^^ (b &&& c)
      let t2 := s0 + maj
      h := g
      g := f
      f := e
      e := d + t1
      d := c
      c := b
      b := a
      a := t1 + t2
    h0 := h0 + a
    h1 := h1 + b
    h2 := h2 + c
    h3 := h3 + d
    h4 := h4 + e
    h5 := h5 + f
    h6 := h6 + g
    h7 := h7 + h
  let hs : Array UInt32 := #[h0, h1, h2, h3, h4, h5, h6, h7]
  let mut out := ByteArray.emptyWithCapacity 32
  for x in hs do
    out := out.push ((x >>> 24) &&& 0xff).toUInt8
    out := out.push ((x >>> 16) &&& 0xff).toUInt8
    out := out.push ((x >>> 8) &&& 0xff).toUInt8
    out := out.push (x &&& 0xff).toUInt8
  return out

/-- Lowercase hex string of SHA-256 digest (first `nBytes` bytes, default all 32). -/
def sha256Hex (msg : ByteArray) (nBytes : Nat := 32) : String := Id.run do
  let d := sha256 msg
  let n := min nBytes d.size
  let mut s := ""
  for i in [:n] do
    s := s ++ hexByte (d.get! i)
  return s

end Fiat.Sha256
