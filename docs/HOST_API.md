# Assembling from C, C++, Rust, Python, TypeScript and Lean

Each [engine port](PORTS.md) exposes three ways to assemble code from a host language:

| Approach | Generator command | Runtime dependency | Use when |
|---|---|---|---|
| Engine API | none | Port library | You serve `.fi` source from memory or disk and need full settling, labels, shapes, ghosts, `lib/types.fi`, `lib/flow.fi`, or overlays. |
| Generated model | `fiat-<lang> --emit-code LIB.fi OUT` | Port library | You want to ship a pre-parsed `.fi` library (ISA rules, types, macros) and append dynamic blocks and instructions with `append_source`. |
| Generated encoder | `fiat-<lang> --emit-encoder LIB.db OUT` | None (stdlib only) | You want native register types and zero-dependency instruction functions, and will manage blocks, labels, and higher-level builders in the host language. |

All three produce the same bytes as `build/fiat0`. Complete runnable programs for all six languages live in [tests/host_api](../tests/host_api) and are checked by `make host-api-check`.

## Shared library and target program

The examples below share [tests/host_api/isa.fi](../tests/host_api/isa.fi). It defines one register class (`gpr`: `r0` to `r6`, `sp`), primitive encodings (`mov`, `add`, `push`, `ldi`, `jr`, `bz`, `ret`), an explicit refusal (`push "sp"`), and three higher-level rules:

```fiat
rule prolog => push r6
rule add_imm d:gpr, tmp:gpr, v
    ldi tmp, v
    add d, tmp
end
rule epilog => ret
```

Generate the rule database once with the C port, then emit the model and encoder in your host language:

```sh
ports/c/fiat-c --rule-db tests/host_api/isa.fi isa.db
ports/<lang>/fiat-<lang> --emit-code tests/host_api/isa.fi isa_model.<ext>
ports/<lang>/fiat-<lang> --emit-encoder isa.db isa_enc.<ext>
```

### How generated encoder names work

`--emit-encoder` derives every symbol deterministically from the rule database (see [Encoders](ENCODERS.md)). Each function name is the rule head followed by one word per operand (its register class, or `n` for a number), joined by `_`. Characters outside `[A-Za-z0-9_]` become `_`, and duplicate names take `_2`, `_3`, and so on in rule order. For `isa.fi`, this gives `mov_gpr_gpr`, `add_gpr_gpr`, `push_gpr`, `ldi_gpr_n`, `jr_n`, `bz_gpr_n`, `ret`, `prolog`, and `epilog`.

Any rule whose linear form reads `$` (`jr_n`, `bz_gpr_n`) takes the statement's 64-bit signed byte address `at` (`at_` in Lean 4, where `at` is a keyword) as its first argument. Python and TypeScript list those rule identities in `TAKES_AT` (Lean provides `takesAt`), and every generated function's doc comment records its pattern and parameters.

Single-arm unconditional rules (`prolog`, `epilog`) are inlined into generated functions. Multi-arm helpers (`add_imm`, which calls two-arm `ldi`) are left to the engine, to `--emit-code`, or to a host builder composed from `ldi_gpr_n` and `add_gpr_gpr`.

When no learned linear form covers the operands (for example `push sp`, an out-of-range immediate, or a non-linear rule such as AArch64 `adrp`), the encoder returns `None`, `none`, `null`, `std::nullopt`, or `-1`. Query the reason with `why` (or `_fiat_why_<fn>` in C), or fall back to the engine API or `--query "encode ..."` for that statement.

Each example below assembles three registered blocks (`entry`, `loop`, `done`) with a forward branch (`bz r0, done`), a backward branch (`jr loop`), and higher-level instructions (`prolog`, `add_imm`, `epilog`), then inspects the refusal reason for `push sp`.

## Python

Run with `PYTHONPATH=ports/python:<gen_dir> python3 app.py`. An encoder-only program needs only `<gen_dir>` on `PYTHONPATH`. [Complete example](../tests/host_api/example.py).

### Engine API and generated model

Pass an in-memory `read` callback to `fiat.assemble` to serve generated blocks while reading `include`d libraries from disk. Pass `overlays=["lib/opt-x64.fi"]` to apply optimization overlays. With `--emit-code`, call `isa_model.program()`, append your blocks with `append_source`, and settle. Errors raise `fiat.FiatErrors` (diagnostics) or `fiat.FiatDie` (fatal):

```python
import fiat
from fiat.engine import append_source, link_program, read_file, run_program
import isa_model

body = """
entry:
    prolog
    ldi r0, 10
    ldi r1, 0
loop:
    bz r0, done
    add_imm r1, r2, 3
    add_imm r0, r2, -1
    jr loop
done:
    mov r0, r1
    epilog
"""

# 1. Normal engine API with a virtual file.
src = 'include "tests/host_api/isa.fi"\n' + body
img_api = fiat.assemble("main.fi", read=lambda p: src if p == "main.fi" else read_file(p))

# 2. Pre-parsed generated model + append_source (no re-lexing of isa.fi).
world, top, over = isa_model.program()
append_source(world, top, "main.fi", body)
img_model = run_program(world, top, link_program(world, over))
```

### Generated encoder, registered blocks, and higher-level builders

Generated encoders expose `CLASSES` (`{class: {name: value}}`), one function per rule returning `bytes | None`, `BY_ID`, `TAKES_AT`, and `why(rule_id, *args)`:

```python
import isa_enc

class BlockBuilder:
    def __init__(self, ops: list[tuple]) -> None:
        self.ops = ops
    def prolog(self): self.ops.append(("prolog",)); return self
    def epilog(self): self.ops.append(("epilog",)); return self
    def ldi(self, dst: str, imm: int): self.ops.append(("ldi", dst, imm)); return self
    def mov(self, dst: str, src: str): self.ops.append(("mov", dst, src)); return self
    def add_imm(self, dst: str, tmp: str, imm: int): self.ops.append(("add_imm", dst, tmp, imm)); return self
    def bz(self, src: str, target: str): self.ops.append(("bz", src, target)); return self
    def jr(self, target: str): self.ops.append(("jr", target)); return self

class TypedBlockAssembler:
    def __init__(self) -> None:
        self.blocks: dict[str, list[tuple]] = {}
        self.order: list[str] = []

    def block(self, name: str) -> BlockBuilder:
        if name not in self.blocks:
            self.blocks[name] = []
            self.order.append(name)
        return BlockBuilder(self.blocks[name])

    @staticmethod
    def _encode(op: tuple, at: int, labels: dict[str, int]) -> bytes:
        kind = op[0]
        if kind == "prolog": return isa_enc.prolog()
        if kind == "epilog": return isa_enc.epilog()
        if kind == "ldi": return isa_enc.ldi_gpr_n(op[1], op[2])
        if kind == "mov": return isa_enc.mov_gpr_gpr(op[1], op[2])
        if kind == "add_imm": return isa_enc.ldi_gpr_n(op[2], op[3]) + isa_enc.add_gpr_gpr(op[1], op[2])
        if kind == "bz": return isa_enc.bz_gpr_n(at, op[1], labels[op[2]])
        return isa_enc.jr_n(at, labels[op[1]])

    def assemble(self) -> bytes:
        labels = {name: 0 for name in self.order}
        for _ in range(16):
            next_labels, out = {}, bytearray()
            for name in self.order:
                next_labels[name] = len(out)
                for op in self.blocks[name]:
                    out.extend(self._encode(op, len(out), labels))
            if next_labels == labels:
                return bytes(out)
            labels = next_labels
        raise RuntimeError("block layout did not settle")

a = TypedBlockAssembler()
a.block("entry").prolog().ldi("r0", 10).ldi("r1", 0)
a.block("loop").bz("r0", "done").add_imm("r1", "r2", 3).add_imm("r0", "r2", -1).jr("loop")
a.block("done").mov("r0", "r1").epilog()
img_enc = a.assemble()

push_id = next(rid for rid, fn in isa_enc.BY_ID.items() if fn is isa_enc.push_gpr)
reason = isa_enc.why(push_id, "sp")  # "no form takes the operands"
```

## TypeScript

Run directly with Node (`node --experimental-strip-types app.ts`). Generated files use erasable TypeScript and import nothing; an encoder-only program needs no files from `ports/ts`. [Complete example](../tests/host_api/example.ts).

### Engine API and generated model

Errors throw `FiatErrors` or `FiatDie` (exported from `ports/ts/src/engine.ts`).

```ts
import { appendSource, assemble, linkProgram, runProgram } from './ports/ts/src/engine.ts';
import { program } from './ports/ts/src/built.ts';
import * as isaModel from './isa_model.ts';

const apiSrc = `include "tests/host_api/isa.fi"\n${body}`;
const imgApi = assemble('main.fi', [], [], (p) => (p === 'main.fi' ? apiSrc : readDisk(p)));

const prog = appendSource(program(isaModel, readDisk), 'main.fi', body);
const imgModel = runProgram(prog.world, prog.top, linkProgram(prog.world, prog.over));
```

### Generated encoder, register types, and builders

`--emit-encoder` exports a `const` map and string-union type `CLASS_<name>` per register class (`CLASS_gpr`), `bigint` immediates and addresses, `Uint8Array | null` returns, `BY_ID`, `TAKES_AT`, and `why(id, at, args)`:

```ts
import * as isaEnc from './isa_enc.ts';

type Gpr = isaEnc.CLASS_gpr;

// Inside TypedBlockAssembler.encode(op, at, labels):
//   case 'add_imm': return concat(must(isaEnc.ldi_gpr_n(op.tmp, op.imm)), must(isaEnc.add_gpr_gpr(op.d, op.tmp)));
//   case 'bz':      return must(isaEnc.bz_gpr_n(at, op.s, labels.get(op.target)!));
//   case 'jr':      return must(isaEnc.jr_n(at, labels.get(op.target)!));

const a = new TypedBlockAssembler();
a.block('entry').prolog().ldi('r0', 10n).ldi('r1', 0n);
a.block('loop').bz('r0', 'done').addImm('r1', 'r2', 3n).addImm('r0', 'r2', -1n).jr('loop');
a.block('done').mov('r0', 'r1').epilog();
const imgEnc = a.assemble();

const pushId = [...isaEnc.BY_ID.keys()].find((id) => id.startsWith('push@'))!;
const reason = isaEnc.why(pushId, 0n, ['sp']); // "no form takes the operands"
```

## Rust

Build the `fiat` crate once, then link against `libfiat.rlib` (an encoder-only crate needs only `isa_enc.rs` and `std`):

```sh
cargo build --release --offline --manifest-path ports/rust/Cargo.toml
rustc --edition=2021 -O --extern fiat=ports/rust/target/release/libfiat.rlib \
  -L dependency=ports/rust/target/release/deps app.rs -o app
```

[Complete example](../tests/host_api/example.rs).

### Engine API and generated model

Every fallible engine function returns `fiat::Result<T>` (`Error::Diagnostics(Vec<Vec<u8>>)` or `Error::Fatal`).

```rust
#[path = "isa_model.rs"]
mod isa_model;

let api_src = format!("include \"tests/host_api/isa.fi\"\n{body}");
let img_api = fiat::assemble(
    b"main.fi",
    vec![],
    vec![],
    Some(Box::new(move |p: &[u8]| {
        if p == b"main.fi" { Some(api_src.as_bytes().to_vec()) } else { fiat::read_file(p) }
    })),
)?;

let (mut w, mut top, over) = fiat::built::program(&isa_model::PROGRAM, None);
fiat::append_source(&mut w, &mut top, b"main.fi", body.as_bytes())?;
let lastover = fiat::link_program(&mut w, &over)?;
let img_model = fiat::run_program(w, &top, lastover)?;
```

### Generated encoder, typed enums, and builders

`--emit-encoder` writes a standalone Rust module with a `#[repr(i64)]` enum per register class (`Gpr`, with `from_name`, `from_value`, `name`, `value`), functions returning `Option<Vec<u8>>`, `BY_ID`, and `why(id, at, args)`. Mark the module `#[allow(dead_code)]` if your program uses a subset of its instructions:

```rust
#[allow(dead_code)]
#[path = "isa_enc.rs"]
mod isa_enc;

use isa_enc::Gpr;

// Lower each Op inside TypedBlockAssembler::assemble():
//   Op::AddImm(d, tmp, v) => {
//       let mut b = isa_enc::ldi_gpr_n(tmp, v).unwrap();
//       b.extend(isa_enc::add_gpr_gpr(d, tmp).unwrap());
//       b
//   }
//   Op::Bz(s, t) => isa_enc::bz_gpr_n(at, s, labels[t]).unwrap(),
//   Op::Jr(t)    => isa_enc::jr_n(at, labels[t]).unwrap(),

let mut a = TypedBlockAssembler::new();
a.block("entry").extend([Op::Prolog, Op::Ldi(Gpr::r0, 10), Op::Ldi(Gpr::r1, 0)]);
a.block("loop").extend([
    Op::Bz(Gpr::r0, "done"),
    Op::AddImm(Gpr::r1, Gpr::r2, 3),
    Op::AddImm(Gpr::r0, Gpr::r2, -1),
    Op::Jr("loop"),
]);
a.block("done").extend([Op::Mov(Gpr::r0, Gpr::r1), Op::Epilog]);
let img_enc = a.assemble();

let push_id = isa_enc::BY_ID.iter().find(|(id, _)| id.starts_with("push@")).unwrap().0;
let reason = isa_enc::why(push_id, 0, &["sp"]); // Some("no form takes the operands")
```

## C++20

The C++20 port is header-only. Compile with `-std=c++20 -Iports/cpp/include` and link `isa_model.cpp` when using `--emit-code` (an encoder-only program needs only `#include "isa_enc.hpp"`):

```sh
c++ -std=c++20 -O2 -Iports/cpp/include -I<gen_dir> app.cpp <gen_dir>/isa_model.cpp -o app -lpthread
```

[Complete example](../tests/host_api/example.cpp).

### Engine API and generated model

Errors throw `fiat::Diagnostics` (vector of diagnostic lines) or `fiat::Die`.

```cpp
#include <fiat/built.hpp>
#include <fiat/engine.hpp>

namespace fiat::generated { extern const fiat::built::Image image; }

auto api_src = std::string("include \"tests/host_api/isa.fi\"\n") + body;
auto img_api = fiat::assemble("main.fi", {}, {}, [&](const std::string &p) -> std::optional<std::string> {
  return p == "main.fi" ? std::optional<std::string>(api_src) : fiat::read_file(p);
});

auto prog = fiat::built::program(fiat::generated::image);
fiat::append_source(prog, "main.fi", body);
auto lastover = fiat::link_program(*prog.w, prog.over);
auto img_model = fiat::run_program(*prog.w, prog.top, lastover);
```

### Generated encoder, enum classes, and builders

`--emit-encoder` writes a self-contained C++20 header (`namespace fiat_encoder`) with `enum class` register types under `fiat_encoder::regs` (plus `regs::from_name<E>` and `regs::from_value<E>`), `std::optional<fiat_encoder::bytes>` functions, `by_id`, and `why(id, at, args)`:

```cpp
#include "isa_enc.hpp"

using fiat_encoder::regs::gpr;

// Inside TypedBlockAssembler::encode_op (std::variant ops lowered with fiat_encoder::*):
//   AddImm -> ldi_gpr_n(x.tmp, x.imm) + add_gpr_gpr(x.d, x.tmp)
//   Bz     -> bz_gpr_n(at, x.s, labels.at(x.target))
//   Jr     -> jr_n(at, labels.at(x.target))

TypedBlockAssembler a;
a.block("entry").prolog().ldi(gpr::r0, 10).ldi(gpr::r1, 0);
a.block("loop")
    .bz(gpr::r0, "done")
    .add_imm(gpr::r1, gpr::r2, 3)
    .add_imm(gpr::r0, gpr::r2, -1)
    .jr("loop");
a.block("done").mov(gpr::r0, gpr::r1).epilog();
auto img_enc = a.assemble();

std::string_view args[] = {"sp"};
auto reason = fiat_encoder::why(push_id, 0, args); // "no form takes the operands"
```

## C99

Compile the C port sources (all `ports/c/src/*.c` except `main.c` and `genrun.c`) into a static archive once, then link your program and `isa_model.c` against it. Pass `-DFIAT_GEN_NAME=...` when compiling multiple generated models into one binary. An encoder-only program needs only `isa_enc.c` and no port library:

```sh
cc -std=c99 -O2 -Iports/c/include -I<gen_dir> app.c <gen_dir>/isa_model.c libfiat-c.a -o app -lpthread
```

[Complete example](../tests/host_api/example.c).

### Engine API and generated model

Check `res.ok` on `fp_result` (diagnostics live in `res.diag`, freed by `fp_result_free`). `fp_append_source` returns `1` on success and `0` on failure with a `malloc`'d diagnostic string in `*diag`.

```c
#include <fiat/fiat.h>
#include <string.h>

fp_program *fiat_gen_program(fp_read_fn read, void *user, char **diag);

// 1. Normal engine API with a virtual read callback:
fp_result api = fp_assemble("main.fi", 0, NULL, 0, NULL, read_virtual, &mem);
if (!api.ok) { fprintf(stderr, "%s\n", api.diag); return 1; }
// ... use api.data[0..api.size) ...
fp_result_free(&api);

// 2. Generated model + fp_append_source:
char *diag = NULL;
fp_program *p = fiat_gen_program(NULL, NULL, &diag);
if (!p || !fp_append_source(p, "main.fi", body, (int64_t)strlen(body), &diag)) {
  fprintf(stderr, "%s\n", diag ? diag : "failed");
  free(diag);
  return 1;
}
fp_result model = fp_run(p, 0, NULL);
fp_program_free(p);
// ... use model.data[0..model.size) ...
fp_result_free(&model);
```

### Generated encoder, register enums, and builders

`--emit-encoder` writes a standalone C99 file needing only `<stdint.h>` and `<string.h>`: an `enum` per register class (`enum gpr` with `gpr_r0`..`gpr_sp`), `_fiat_max_bytes` for output buffer sizing, one encoding function per rule returning byte count or `-1`, `_fiat_why_<fn>` for refusal reasons, and `_fiat_encode` / `_fiat_encode_why` for lookup by rule identity:

```c
#include "isa_enc.c"

// Inside assemble_blocks():
//   OP_ADD_IMM: n1 = ldi_gpr_n(op->s, op->imm, tmp); n2 = add_gpr_gpr(op->d, op->s, tmp + n1);
//   OP_BZ:      n = bz_gpr_n(pos, op->d, labels[op->target], tmp);
//   OP_JR:      n = jr_n(pos, labels[op->target], tmp);

BlockAssembler a = {0};
int entry = add_block(&a, "entry");
int loop  = add_block(&a, "loop");
int done  = add_block(&a, "done");
emit_op(&a, entry, (Op){OP_PROLOG, 0, 0, 0, 0});
emit_op(&a, entry, (Op){OP_LDI, gpr_r0, 0, 10, 0});
emit_op(&a, entry, (Op){OP_LDI, gpr_r1, 0, 0, 0});
emit_op(&a, loop,  (Op){OP_BZ, gpr_r0, 0, 0, done});
emit_op(&a, loop,  (Op){OP_ADD_IMM, gpr_r1, gpr_r2, 3, 0});
emit_op(&a, loop,  (Op){OP_ADD_IMM, gpr_r0, gpr_r2, -1, 0});
emit_op(&a, loop,  (Op){OP_JR, 0, 0, 0, loop});
emit_op(&a, done,  (Op){OP_MOV, gpr_r0, gpr_r1, 0, 0});
emit_op(&a, done,  (Op){OP_EPILOG, 0, 0, 0, 0});

uint8_t enc[256];
int enc_len = assemble_blocks(&a, enc, (int)sizeof enc);

uint8_t buf[_fiat_max_bytes];
const char *why = NULL;
int n = _fiat_why_push_gpr(gpr_sp, buf, &why); // n == -1, why == "no form takes the operands"
```

## Lean

Build the `Fiat` library and static archive once with Lake, then compile your Lean modules and link with `leanc` (an encoder-only program needs only `isa_enc.lean` and the Lean 4 standard library):

```sh
(cd ports/lean && lake build Fiat Fiat:static libcompile_shim)
LEAN_PATH=ports/lean/.lake/build/lib/lean:<gen_dir> \
  lean -R <gen_dir> -o <gen_dir>/isa_model.olean -c <gen_dir>/isa_model.c <gen_dir>/isa_model.lean
LEAN_PATH=ports/lean/.lake/build/lib/lean:<gen_dir> \
  lean -R <gen_dir> -o <gen_dir>/isa_enc.olean -c <gen_dir>/isa_enc.c <gen_dir>/isa_enc.lean
LEAN_PATH=ports/lean/.lake/build/lib/lean:<gen_dir> \
  lean -R <gen_dir> -c app.c app.lean
leanc -O1 -o app app.c <gen_dir>/isa_model.c <gen_dir>/isa_enc.c \
  ports/lean/.lake/build/lib/libfiat_Fiat.a ports/lean/.lake/build/lib/libcompile_shim.a
```

[Complete example](../tests/host_api/example.lean).

### Engine API and generated model

Fallible engine entry points return `IO (Except Fiat.Error α)` (`Error.diagnostics` or `Error.fatal`).

```lean
import Fiat
import isa_model

-- 1. Normal engine API with an in-memory Reader.
let apiSrc := s!"include \"tests/host_api/isa.fi\"\n{body}".toUTF8
let memReader : Fiat.Reader := fun p => do
  if p == "main.fi".toUTF8 then return some apiSrc
  else Fiat.readFile p
let apiBytes ← match ← Fiat.assemble "main.fi".toUTF8 #[] #[] (some memReader) with
  | .ok bs   => pure bs
  | .error e => throw (IO.userError (String.fromUTF8! e.report))

-- 2. Generated model (--emit-code) with Fiat.appendSource.
let loaded ← Generated.program none
let (top', w1) ← match ← Fiat.appendSource loaded.world loaded.top "main.fi".toUTF8 body.toUTF8 with
  | .ok r    => pure r
  | .error e => throw (IO.userError (String.fromUTF8! e.report))
let (lastover, w2) ← match ← Fiat.linkWorld w1 loaded.over with
  | .ok r    => pure r
  | .error e => throw (IO.userError (String.fromUTF8! e.report))
let modelBytes ← match ← Fiat.runProgram w2 top' lastover with
  | .ok bs   => pure bs
  | .error e => throw (IO.userError (String.fromUTF8! e.report))
```

### Generated encoder, inductive registers, and builders

`--emit-encoder` writes a standalone Lean 4 module (standard library only, compiling cleanly under `-DwarningAsError=true`) with an `inductive` register type per class (`Gpr`, with `fromName`, `fromValue`, `fromArg`, `name`, `value`), functions returning `Option ByteArray`, `byId`, `takesAt`, and `why id at_ args`:

```lean
import isa_enc

-- Inside assembleTypedBlocks (lowering Inst constructors):
--   | .addImm d tmp v =>
--     match ldi_gpr_n tmp v, add_gpr_gpr d tmp with
--     | some b1, some b2 => some (b1 ++ b2)
--     | _, _             => none
--   | .bz s t => bz_gpr_n atPos s (labels.getD t 0)
--   | .jr t   => jr_n atPos (labels.getD t 0)

let encBytes ← assembleTypedBlocks #[
  ("entry", #[.prolog, .ldi .r0 10, .ldi .r1 0]),
  ("loop",  #[.bz .r0 "done", .addImm .r1 .r2 3, .addImm .r0 .r2 (-1), .jr "loop"]),
  ("done",  #[.mov .r0 .r1, .epilog])
]

let reason := why pushId 0 #["sp"] -- some "no form takes the operands"
```

## Scaling to full ISAs and high-level libraries

The same workflow applies to the built-in target libraries (`lib/x64.fi`, `lib/a64.fi`, `lib/rv64.fi`) and high-level libraries ([lib/types.fi](TYPES.md), [lib/flow.fi](FLOW.md), [lib/ssa.fi](SSA.md)).

For full-ISA generated encoders, print or build the cached rule database with `make port-db ARCH=x64` (or `a64`, `rv64`), then run `ports/<lang>/fiat-<lang> --emit-encoder DB OUT`. When an instruction uses a non-linear form such as AArch64 `adrp` and the generated encoder returns `None`, `none`, `null`, `std::nullopt`, or `-1`, fall back to the engine API or `--query "encode ..."` for that statement.

For pre-compiled high-level libraries, write a small `.fi` header that includes your target ISA plus `lib/types.fi` and `lib/flow.fi` (or your own rules and shapes), run `fiat-<lang> --emit-code`, and call `append_source` at run time with your generated `struct` layouts, typed register blocks, and instructions. Pass optimization overlays such as `lib/opt-x64.fi` via `--with` when generating the model or via the `overlays` parameter of `assemble` / `parse_program`.

Run `make host-api-check` (also part of `make portcheck`) to compile and run all six examples and verify that all three modes match `build/fiat0` byte for byte.
