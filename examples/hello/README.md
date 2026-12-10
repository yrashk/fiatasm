# Hello world – one source, five targets

One portable Lira program ([`hello.fi`](hello.fi)) assembled into standalone
executables for five targets with zero external assembler or linker.

| Wrapper | Target | Format |
|---|---|---|
| [`hello-x64.fi`](hello-x64.fi) | Linux x86-64 | ELF64 |
| [`hello-a64.fi`](hello-a64.fi) | Linux AArch64 | ELF64 |
| [`hello-rv64.fi`](hello-rv64.fi) | Linux RISC-V 64 | ELF64 |
| [`hello-macos-arm64.fi`](hello-macos-arm64.fi) | macOS arm64 | Mach-O (PIE) |
| [`hello-wasm.fi`](hello-wasm.fi) | WebAssembly 2.0 | `.wasm` |

## Build and run

```sh
make fiat0

# Linux x86-64
build/fiat0 examples/hello/hello-x64.fi build/hello-x64
./build/hello-x64

# Linux AArch64 / RISC-V 64 (under QEMU user mode)
build/fiat0 examples/hello/hello-a64.fi build/hello-a64
qemu-aarch64-static build/hello-a64

build/fiat0 examples/hello/hello-rv64.fi build/hello-rv64
qemu-riscv64-static build/hello-rv64

# WebAssembly (Node.js)
build/fiat0 examples/hello/hello-wasm.fi build/hello.wasm
node tools/fiat-wasm.js build/hello.wasm

# macOS arm64
build/fiat0 examples/hello/hello-macos-arm64.fi build/hello-macos
chmod 755 build/hello-macos
codesign --force --sign - --timestamp=none --identifier fiat-hello build/hello-macos
./build/hello-macos
```

## Inspect every byte

Build `build/fiat` (`make build/fiat`) to inspect how Lira lowers to native
instructions and raw bytes:

```sh
build/fiat --listing examples/hello/hello-x64.fi build/hello-x64
build/fiat --why main examples/hello/hello-x64.fi build/hello-x64
build/fiat --provenance build/hello.prov.json examples/hello/hello-x64.fi build/hello-x64
```
