# Fiat

Fiat is a small, self-hosted macro assembler. Its core handles bytes, names, rules and guards. Libraries define instruction sets and file formats.

Fiat is written in Lira, a portable assembly language defined by rules. A target library maps a Lira instruction to a native instruction, and an encoding rule emits its bytes.

    Lira            ld  r0, [s0 + 8]          portable: what Fiat is written in
      -> native     ldr x0, [x19 + 8]         x64.fi / a64.fi: real instructions, usable directly
        -> bytes    60 06 40 f9               emit

Run `make` with a C compiler to build `build/fiat`. Fiat runs all three layers itself, so you can emit a binary without an external assembler or linker.

`build/fiat --listing IN OUT` prints each layer. Use `--why 0x400389` to trace an address to the rules that emitted it, or pass a symbol name. `--provenance FILE` records the source and available manual citations for each output byte.

Try an example in the [browser playground](https://fiatasm.org/try/). Before contributing, read `AGENTS.md` and run `make check`. See `STATUS.md` for current support, `SPEC.md` for the language, and `PLAN.md` and `GROWTH.md` for project plans.

## Lira verification

`make wave7` uses Z3 to check the native code Fiat emits for Lira on x86-64, AArch64 and RISC-V 64. Unicorn checks the CPU models used by the proofs. See the [coverage, results and limitations](STATUS.md#lira-lowering-verification).

## Apple silicon macOS

```sh
make build/fiat-macos-arm64
./build/fiat-macos-arm64 input.fi output.bin
make selfhost
```

The first build uses the C bootstrap. `make selfhost` then rebuilds Fiat twice with the native assembler and compares all three signed binaries byte for byte. The build uses macOS `codesign` for ad hoc signing. `make check` runs the native gate and compares Linux ELF output with the bootstrap.

To assemble a Mach-O source directly, sign the output before running it. For example, the native assembler can rebuild itself with these commands.

```sh
./build/fiat-macos-arm64 src/fiat-macos-arm64.fi build/fiat-local
codesign --force --sign - --timestamp=none --identifier fiatasm build/fiat-local
```

## Metal compute

Fiat emits binary AIR 2.5 for macOS 13+. The [Metal compute examples](examples/air/) include vector add, AXPY and bounds-checked thresholding.

```sh
make fiat0
build/fiat0 examples/air/vector_add.fi build/vector_add.air
xcrun --sdk macosx metal -target air64-apple-macosx13.0 build/vector_add.air -o build/vector_add.metallib
```

Include `lib/air.fi` and declare an `air.kernel` with ordered `air.buffer` bindings. Each buffer has an `air.i32` or `air.f32` element type and `air.read`, `air.write` or `air.read_write` access. Put `air.const.i32` and `air.const.f32` declarations after `air.constants` and instructions after `air.body`. Operands are SSA values. Index buffers with `air.tid` or a computed i32 value. Finish with `air.ret` and `air.finish`. Use `air.guard` before indexed accesses if the dispatch can exceed the element count.

Run `python3 tools/isa_coverage.py --detail air` for coverage against the LLVM IR instruction catalog. `make aircheck` runs the portable gate. With LLVM 18 installed, add `AIR_LLVM_BIN=/usr/lib/llvm-18/bin` to compare the kernels with LLVM as CI does.

Use the Metal toolchain to package AIR and run `make air-metal`. On a Mac with a Metal device, run `make air-gpu` to test the examples on hardware.

## REPL

```sh
make repl
./build/fiat-repl
```

The REPL is written in Fiat assembly and built by the self-hosted assembler. It runs natively on macOS arm64 and Linux arm64 or x86-64. Enter assembles and runs one cell on the native target. Registers, flags, the stack, and writable data persist after a successful run. Fault rollback covers the session's register and memory state.

```text
set r0, 40
add r0, 2
:p $r0
:x @stack, 16
:rule mov*
```

- Terminals at least 68 columns wide and 13 rows tall show a dashboard with register and hex/ASCII memory panes. Click to focus, scroll with the wheel or Page Up and Page Down, and drag the center or bottom border to resize. The memory view fits its bytes to the available width and height. Ctrl-T toggles the dashboard.
- Tab completes commands, instruction names, operands, labels, and rule names. Press Tab after `:x ` for the available memory aliases. `:maps` shows the actual address ranges, and `:help x` explains address syntax.
- Use `:begin` to collect a block. Finish with `:run` to execute it, `:code` to keep callable code, `:data` to store writable bytes, or `:cancel` to discard it. Pasted assembly is staged for review with `:show`.
- `:offset Type.field` shows layout, and `:field label, Type.field` reads the field. `:rule mov*` shows every matching rule or shape. `:tutorial ?` lists topics, and `:tutorial next` walks through them.

### Cross-ISA work

Use `:target arm64`, `:target x86-64`, or `:target rv64` in an empty session to switch the active rules and completion. Other targets assemble into readable bytes without executing on the host. `:rule add*` inspects the active rules, and `:x @code` shows the result. `:reset` clears a session before switching, and `:target native` selects the host ISA.

`make repl` includes the three static Linux guest binaries. At interactive startup the REPL checks the guest executables and reports the available backend for each ISA.

- On macOS, install Blink with `brew install blink` for x86-64 execution without a Linux VM. The launcher uses Docker QEMU for arm64 and RV64, and for x86-64 when Blink is unavailable. Run `make repl-qemu-image` to prepare the Docker image. Set `FIAT_QEMU_BACKEND=docker` to select Docker even when Blink is installed.
- On Linux, install QEMU user mode. The launcher looks for `qemu-aarch64`, `qemu-x86_64`, or `qemu-riscv64`, then looks for the matching `-static` executable.

Run `:qemu rv64`, `:qemu x86-64`, or `:qemu arm64` to open a separate guest. Bare `:qemu` uses the selected ISA. Each guest has its own source, registers and memory. `:quit` returns to the host session. `FIAT_QEMU` can override the launcher with a compatible executable.

## Repository

| Path | What |
|---|---|
| `SPEC.md` | The language, Lira, the devices, the library, the resident engine |
| `STATUS.md` | Single source of truth for what is true of the codebase right now |
| `PLAN.md` | What exists, what is proven, milestones with gates, open decisions |
| `GROWTH.md` | Beyond the plan: more CPUs, WebAssembly, GPUs, depth |
| `AGENTS.md` | Working rules |
| `docs/ISA_PROTOCOL.md` | How to submit instruction coverage or add an ISA |
| `docs/SPECIALIZATION.md` | Interleaving portable Lira with native assembly specialization (patterns & caveats) |
| `docs/OPTIMIZE.md` | Per-target optimization rulesets (`lib/opt-*.fi`), Z3 SMT proofs, QEMU benchmarks & provenance |
| `docs/isa/*.json` | Formal Schema v2 ISA manifests & official manual refs (`tools/extract_isa_spec.py`, `tools/isa_coverage.py`) |
| `src/` | **Self-hosted Fiat core in portable Lira** (`fiat-{x64,a64,rv64,macos-arm64}`), embeddable `libfiat` + `build/fiat` CLI (`--trace`, `--why`, `--listing`, `--provenance`, `--coverage`, `--probe`, `--session`) |
| `seed/fiat0.c` | C99 bootstrap (1,000-line limit in the Makefile). Implements SPEC 1–6, `use`/`bytes`, and `--with` |
| `lib/x64.fi` `lib/a64.fi` | Native instruction subsets |
| `lib/lira-x64.fi` `lib/lira-a64.fi` | Lira lowered to native |
| `lib/opt-x64.fi` `lib/opt-a64.fi` `lib/opt-rv64.fi` | Opt-in per-target optimization overlays (`with` / `--with`), proved with Z3 and measured under QEMU |
| `lib/dev.fi` `lib/linux.fi` `lib/elf.fi` `lib/std.fi` | Device slots, Linux startup, static ELF, helpers |
| `lib/macos.fi` `lib/macho.fi` | Apple arm64 startup and devices, dynamic Mach-O executable format |
| `lib/wasm.fi` | WebAssembly seed |
| `lib/air.fi` | Apple Metal AIR compute bytecode |
| `lib/llvm.fi` | [LLVM 23 bitcode](docs/LLVM.md), SSA meanings and [scalar ELF object emission](docs/LLVM.md#compile-a-scalar-module-to-elf) |
| `lib/tileir.fi` | [NVIDIA CUDA Tile IR bytecode](docs/TILEIR.md), public 13.1–13.5 and opt-in 13.5 SIMT preview |
| `include/fiat.h` | Library ABI |
| `tools/fm/` | `fiatm`: disassembler (the same rules, run backwards), meanings and a simulator made of them, in C99, plus [whole-function synthesis](docs/FUNCTIONS.md) |
| `lib/x64-on-a64.fi` | Translation sketch: x86-64 source to AArch64 bytes |
| `examples/` | Runnable examples across targets, `lib/types.fi`, custom DSLs, C interop, JIT, overlays, and multi-unit builds (`make examples-check`) |
| `tests/` | Conformance suite, runnable against any Fiat binary |
| `spikes/` | Experiments behind the claims in PLAN 2 |
