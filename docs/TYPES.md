# High-Level Assembly (`lib/types.fi`)

`lib/types.fi` defines types and layouts for portable Lira (`r0`–`r6`, `s0`–`s4`, `ctx`) using library rules. Type metadata, field offsets, signatures and vtable slots live in compile-time ghosts (`SPEC.md` §5.2). This bookkeeping requires no new core statements and adds no runtime bytes.

Use `include "types.fi"` even if another library already includes it. The file works on its own without `lib/std.fi`.

## 1. Scalar & Compound Types

Built-in scalar types are namespaced with `t.` so they never collide with target libraries (such as `lib/wasm.fi`'s `i32`/`i64`/`void`):

| Type | Size | Align | Signed | Notes |
|---|---:|---:|---|---|
| `t.void` | 0 | 1 | no | Return type / unit variant only |
| `t.bool`, `t.u8`, `t.i8` | 1 | 1 | no / no / yes | `ld1` / `st1` (+ sign-extend for `t.i8`) |
| `t.u16`, `t.i16` | 2 | 2 | no / yes | Portable 2-byte LE load/store (+ sign-extend) |
| `t.u32`, `t.i32` | 4 | 4 | no / yes | `ld4` / `st4` (+ sign-extend for `t.i32`) |
| `t.u64`, `t.i64` | 8 | 8 | no / yes | `ld` / `st` |
| `t.ptr` | 8 | 8 | no | Untyped pointer; accepts any `*T` |

Compound type syntax (matched directly by rules):
- `*T`, `**T` – pointer to `T` (`T + 0x10000`, `T + 0x20000`; size 8, align 8). `*t.void` and `t.ptr` accept any `*T`.
- `T [ N ]` – fixed array of `N` elements inside a `struct` (`N * ty_size[T]`, align `ty_align[T]`).
- `Sig` – function pointer of signature `Sig` (`0x100000 + Sig`; size 8, align 8).

Compile-time metadata queries (ghost memory): `ty_size[T]`, `ty_align[T]`, `ty_signed[T]`, `fld_off[Struct.field]`, `fld_size[Struct.field]`, `fld_owner[Struct.field]`.

## 2. Structs, Enums, Bitfields & Static Initializers

> Type annotations always use `::` (two colons), never single `:`, because `x : y` in a Fiat rule pattern is parsed identically to `x:y` (capture `x` of class `y`).

### Structs (`struct ... struct.end`)
```fiat
struct Point
    field Point.x    :: t.i32
    field Point.y    :: t.i32
    field Point.next :: *Point
    field Point.tags :: t.u8 [ 8 ]
struct.end
```
Natural alignment and tail padding are computed automatically. Nested structs (`field Node.a :: Buf`) align to the inner struct's alignment and advance by `ty_size[Buf]`. See `src/state.fi` for 18 real examples.

### Static Initializers (`init ... init.end`)
```fiat
; Labeled form: aligns to ty_align[Circle] BEFORE placing `my_circle:`
init my_circle :: Circle
    init.set Circle.vtab, vtab_circle
    init.set Circle.r,    7
init.end

; Unlabeled form: emits exactly ty_size[Elf64_Ehdr] bytes at cursor (no leading pad)
init Elf64_Ehdr
    init.set Elf64_Ehdr.mag0, 0x7F
    ...
init.end
```
Skipped fields (e.g. padding arrays or trailing fields) are zero-filled automatically. Out-of-order, duplicate, or wrong-owner fields fail with `assert`. See `lib/elf.fi`, `lib/elf-seg.fi`, `lib/elf-obj.fi`, and `lib/macho.fi`.

### Tagged Unions (`enum ... enum.end`)
Layout: `t.u64` discriminant at offset 0; 8-byte-aligned payload at offset 8.
```fiat
enum Value
    tag Value.None
    tag Value.Small :: t.i16
    tag Value.Big   :: t.i64
enum.end

enum.set_unit s1, Value.None
enum.set      s1, Value.Small, r2
enum.tag      r0, s1, Value
enum.get      r0, s1, Value.Small
```

### Bitfields (`bitfield ... bitfield.end`)
Backed by `t.u8`, `t.u16`, `t.u32`, or `t.u64`. Checks total width <= backing width and checks every packed value fits its unsigned bit width at assembly time.
```fiat
bitfield RvR :: t.u32
    bits RvR.op  :: 7
    bits RvR.rd  :: 5
    bits RvR.f3  :: 3
    bits RvR.rs1 :: 5
    bits RvR.rs2 :: 5
    bits RvR.f7  :: 7
bitfield.end

pack.start RvR
pack.set   RvR.op,  0x33
pack.set   RvR.rd,  d
...
pack.emit                 ; or `pack.into r1` + `bf.get r0, r1, RvR.rd`
```
See `lib/ebpf.fi` (`BpfRegs`) and `lib/rv64.fi` (`RvR`/`RvI`/`RvS`/`RvU`).

## 3. Flow-Sensitive Typed Assembly (TAL)

Twelve ghost registers (`rt_r0`–`rt_r6`, `rt_s0`–`rt_s4`) track what type each Lira register currently holds. Because the Fiat core **forgets all ghost registers at every label**, type claims never leak unsoundly across control-flow merges.

- `as r, T` – establish a type claim on `r` (required after a label or on raw registers).
- `mov.t d, s` – move register and propagate its ghost type.
- `lea.t d, lbl, T` / `set.t d, val, T` – load address or constant with a type claim.
- `get d, b, Struct.f` – checks `b` is `*Struct`, emits width/sign-correct load, sets `d` to field's type.
- `set b, Struct.f, s` – checks `b` is `*Struct` and `s` matches field's type, emits width-correct store.
- `lea.f d, b, Struct.f` – checks `b` is `*Struct`, computes `b + fld_off[Struct.f]`, sets `d` to `*FieldType`.
- `idx.ptr p, i` – checks `p` is `*T`, advances `p` by `i * ty_size[T]` without clobbering `i`.

See `src/mem.fi`, `src/name.fi`, and `src/lex.fi` for production TAL examples that emit byte-identical code to raw `ld`/`st`.

## 4. Function Types (`sig`, `fn`, `call.t`, `callr.t`)

```fiat
sig AddFn ( t.i64, t.i64 ) -> t.i64

fn add_two :: AddFn
    add r0, r1
    return
fn.end

set.t r0, 19, t.i64
set.t r1, 23, t.i64
call.t add_two            ; checks r0, r1 against AddFn; forgets r1..r6; types r0 as t.i64
callr.t r4, AddFn         ; indirect call via typed fn-ptr register r4
```
Supports 0–4 Lira arguments (`r0`–`r3`). Forward calls work via `last(fn_sig[f])`.

## 5. Traits & Vtables (`trait`, `impl`, `vcall`, `vcall.fat`)

```fiat
trait Shape
    method Shape.area  :: AreaFn
    method Shape.scale :: ScaleFn
trait.end

; Named static vtable (for embedded `[obj + 0]` dispatch):
impl Shape for Circle, vtab_circle
    bind Shape.scale = circle_scale
    bind Shape.area  = circle_area
impl.end

; Anonymous static vtable (for fat-pointer dispatch via `lea.vtab`):
impl Shape for Rect
    bind Shape.area  = rect_area
    bind Shape.scale = rect_scale
impl.end

; Embedded vtable call (`[r0 + 0]` holds vtable pointer):
vcall r0, Shape.area

; Fat-pointer vtable call (`r0` = data, `r4` = vtable):
lea.vtab r4, Shape, Rect
vcall.fat r0, r4, Shape.area
```
`impl` verifies at assembly time that every trait method is bound exactly once with a matching `fn_sig`, and emits slots in trait order regardless of `bind` order.

## 6. First-Class `:op` Combinators

`op.add`, `op.sub`, `op.mul`, `op.and`, `op.or`, `op.xor`, `op.min`, `op.max` carry identity elements in `op_ident[op]`:

```fiat
apply  op.add, r0, r1           ; r0 = r0 + r1
reduce op.min, r0, r1, r2       ; r0 = min of r2 i64s at r1 (dst/base/count != r4..r6)
```

## 7. When to Use Raw Primitives vs `lib/types.fi`

- **Use `lib/types.fi` by default** for struct/header layouts (`struct`, `init`), bit-packed words (`bitfield`, `pack.*`), struct field access (`as`/`get`/`set`/`lea.f`), function contracts (`sig`/`fn`/`call.t`), vtables (`trait`/`impl`/`vcall`), and generic reductions (`apply`/`reduce`).
- **Keep raw `ld`/`st`/`emit`** only for untyped byte streams, `ctx` scratch slots, or performance-critical instruction encoders where a single expression is clearer than a bitfield (e.g. scattered immediates like RISC-V J/B-type).
- **Verify byte identity** when refactoring existing code: `lib/types.fi` is zero-cost, so refactors of existing Lira or format libraries should reproduce the exact same bytes.
