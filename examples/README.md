# Fiat examples

Small, runnable programs showing how Fiat's rule-based core targets multiple
CPUs, binary formats, GPUs, and custom languages without external assemblers or
linkers.

| Example | What it shows |
|---|---|
| [`hello/`](hello/) | One portable Lira source assembled to five targets (Linux x64/a64/rv64, macOS arm64, WebAssembly) + `--listing`/`--why`/`--provenance` |
| [`bf/`](bf/) | An external front end: a Brainfuck compiler in C that emits portable SSA ([`docs/SSA.md`](../docs/SSA.md)), lowered to four targets |
| [`ssa-native/`](ssa-native/) | Portable SSA calling a function written in native x86-64, AArch64 and RISC-V 64 instructions, in one build ([`docs/SSA.md`](../docs/SSA.md) §9) |
| [`types/`](types/) | Zero-cost high-level assembly (`lib/types.fi`): `struct`, `enum`, `bitfield`, TAL, `trait`/`impl` vtables, and `reduce` |
| [`custom-isa/`](custom-isa/) | Defining your own target in ~60 lines: a Brainfuck-to-native compiler using ghost stacks for nested loops |
| [`air/`](air/) | Apple Metal AIR 2.5 compute kernels (`vector_add`, `axpy`, bounds-checked `threshold`) + Metal GPU runner |
| [`wasm/`](wasm/) | WebAssembly 2.0 modules (`fib`, linear memory + host import) validated and run in Node.js |
| [`ebpf/`](ebpf/) | RFC 9669 Linux eBPF packet-length filter as `EM_BPF` ELF64 `.o` and raw bytecode + user-space VM |
| [`c-interop/`](c-interop/) | Native `ET_REL` `.o` objects (`lib/elf-obj.fi`) with exported symbols and external C callbacks linked with `cc` |
| [`embed-jit/`](embed-jit/) | In-process JIT compiling an in-memory Fiat string with `libfiat.a` (zero syscalls inside `libfiat`) |
| [`overlays/`](overlays/) | Non-invasive `--with` optimization overlays and multi-statement peephole shapes |
| [`translate/`](translate/) | Static x86-64 to AArch64 translation (`lib/x64-on-a64.fi`) from one shared x86-64 source |
| [`elf-dwarf/`](elf-dwarf/) | W^X multi-segment ELF64 (`lib/elf-seg.fi`) with `--dwarf` debug info and `--provenance-note` |
| [`multi-unit/`](multi-unit/) | Isolated unit worlds (`use ... as P` / `bytes(P)`): embedding a Wasm module inside a native x86-64 ELF |
| [`tensor/`](tensor/) | Portable fake tensor/matrix ISA (`axpy`, `matmul_4x4`) lowered by swappable rulesets to Metal AIR GPU, x86-64 SSE2, and AArch64 FP |

## Build and test

Each example directory has its own `Makefile` built on the shared
[`Makefile.include`](Makefile.include) foundation, and [`Makefile`](Makefile)
descends into all of them. All examples assemble with the real self-hosted Fiat
binary (`build/fiat-x64`, `build/fiat-a64`, or `build/fiat-macos-arm64`), not
the C bootstrap (`fiat0`):

```sh
make -C examples              # build all examples
make -C examples test         # build and run all host-supported examples
make -C examples/tensor test  # build and run one example directly
make examples-check           # full verification + seed byte-identity check
```
