# CUDA Tile IR bytecode

`lib/tileir.fi` emits native Tile IR records for the 108 public mnemonics in
the vendored 13.5 catalog, including fields introduced after 13.1. The library
also exposes the three 13.5 SIMT preview mnemonics under `tileir.preview.*`.
Coverage counts the mnemonic once when the library exposes a checked encoding.
Some forms use prepared typed attributes or table entries supplied by the caller.

## Public bytecode

Use `tileir.module 13, minor, 0` and finish with `tileir.module.end`. Supply
the function, type and string sections inside the module. Add the constant,
global, debug, and producer sections when used. `tileir.header` by itself
selects 13.1. The chosen version controls operation fields and accepted enums.
Generate the opcodes with `python3 tools/gen_isa_rules.py tileir`.

- `tileir.entry` writes a kernel's Function table record and accepts its exact
  body length. The 13.5 form writes empty entry optimization and argument
  metadata. `tileir.global` writes the Global table record with visibility and
  constness fields in 13.3 and later.
- Variable-length lists use square brackets with one parenthesized expression
  per item, such as `tileir.return [(0) (3)]`. Empty lists use `[]`. The module
  author supplies zero-based type and SSA indices.
- After a structured instruction, use `tileir.region` for the block count and
  `tileir.block` for the argument types and operation count. Emit the nested
  operations after the block header. `tileir.if` writes two regions. An absent
  else branch uses `tileir.region 0`.
- Optional SSA indices and enums use `-1` for absence. Attribute byte lists
  carry their documented inline or self-contained representation. For example,
  the `identities` list passed to `tileir.reduce` contains one self-contained
  attribute per input. `tileir.field.inbounds` checks the list against the index
  count on versions that carry it.

## Public-preview SIMT

Use `tileir.module 13, 5, 1` or `tileir.header 13, 5, 1` to opt in explicitly.
`tileir.preview.call`, `tileir.preview.func` and `tileir.preview.extern_impl`
require that exact header. Pass `--preview=simt` to NVIDIA's 13.5 tools. Preview
bytecode has exact-version compatibility and is outside the public stability
contract. NVIDIA 13.5 requires ahead-of-time `tileiras` compilation for preview
modules. The 13.5 programming model describes `func` and `extern_impl` as
library metadata and limits user-authored SIMT programs to calls to library
functions. [Stability §11.3](https://docs.nvidia.com/cuda/tile-ir/13.5/sections/stability.html#preview-features)
[SIMT programming model §3.7](https://docs.nvidia.com/cuda/tile-ir/13.5/sections/prog_model.html)

`tileir.preview.call` writes opcode `0x4002`, a counted result list and a
counted operand list, plus the callee string index and constant/attribute
payloads. The `func` and `extern_impl` declarations have catalog assignments
`0x4003` and `0x4004`. A module stores them as bodiless Function table entries
whose encodings are selected by the record flags. Their metadata parameters
are encoded attribute bytes. For `func`, use complete tagged attributes. For
`extern_impl`, use the inline payload of each declared field. An empty list
omits the optional field. The byte-level examples are in the verification
fixture. [`spikes/tileir_records.py`](../spikes/tileir_records.py)

Run `make tileircheck` for mnemonic coverage, NVIDIA byte fixtures, negative
version checks, and the real multi-block vector-add kernel
[`spikes/tileir_vadd.fi`](../spikes/tileir_vadd.fi). When `tileiras` is on
`PATH` (or installed via `pip install nvidia-cuda-tileiras nvidia-cuda-nvcc
nvidia-nvvm`), the gate compiles both `spikes/tileir_vadd.fi` and the full
13.1 op corpus to `sm_100` ELF `.cubin` binaries and checks their kernel
sections. If `cuda-tile-translate` is on `PATH`, it also decodes Fiat's 13.1
public, `vadd`, and 13.5 SIMT preview modules with NVIDIA's reader.
