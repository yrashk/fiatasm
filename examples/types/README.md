# High-level assembly (`lib/types.fi`)

[`shapes.fi`](shapes.fi) demonstrates Fiat's pure-library type system
([`docs/TYPES.md`](../../docs/TYPES.md)):

- `struct` and `init` for aligned static records (`Circle`, `Rect`)
- `enum` for tagged unions (`Measure`)
- `bitfield`, `pack.*`, and `bf.get` for width-checked bit packing (`Rgba`)
- `sig`, `fn`, and flow-sensitive TAL (`as`, `get`, `lea.t`)
- `trait` and `impl` for embedded vtable (`vcall`) and fat-pointer (`vcall.fat`) dispatch
- `:op` combinators (`reduce op.add`)

All type information lives in compile-time ghosts and emits zero extra runtime
bytes.

## Build and run

```sh
make build/fiat

# Linux x86-64
build/fiat examples/types/shapes-x64.fi build/shapes-x64
./build/shapes-x64

# Linux AArch64 / RISC-V 64
build/fiat examples/types/shapes-a64.fi build/shapes-a64
build/fiat examples/types/shapes-rv64.fi build/shapes-rv64
```

Static vtables emitted by `impl` store fixed link-time code addresses, so this
example targets non-PIE ELF executables (`lib/elf.fi`).
