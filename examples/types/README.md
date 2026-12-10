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
make fiat0

# Linux x86-64
build/fiat0 examples/types/shapes-x64.fi build/shapes-x64
./build/shapes-x64

# Linux AArch64 / RISC-V 64
build/fiat0 examples/types/shapes-a64.fi build/shapes-a64
build/fiat0 examples/types/shapes-rv64.fi build/shapes-rv64

# macOS arm64
build/fiat0 examples/types/shapes-macos-arm64.fi build/shapes-macos
chmod 755 build/shapes-macos
codesign --force --sign - --timestamp=none --identifier fiat-shapes build/shapes-macos
./build/shapes-macos
```
