# Custom DSL – Brainfuck-to-native compiler in 60 lines

[`bf.fi`](bf.fi) defines a Brainfuck instruction set from scratch using pure
Fiat rules and compile-time ghost memory (`bf_sp`, `bf_stk`, `bf_open`,
`bf_close`) to match nested `bf.loop` / `bf.end` pairs.

Because it lowers to portable Lira, [`hi.fi`](hi.fi) compiles straight to
standalone native executables for Linux x86-64, AArch64, RISC-V 64, and macOS
arm64.

## Build and run

```sh
make build/fiat
build/fiat examples/custom-isa/hi-x64.fi build/hi-x64
./build/hi-x64
# HI!
```
