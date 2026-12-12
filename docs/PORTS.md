# Ports

Fiat's rule database (encodings with `@from`, checked meanings, proved lowerings, overlays) is meant to be used from compilers, optimizers, verifiers and simulators written in other languages. Two things serve that, tracked in `#135`:

1. **Engine ports.** Each language has its own reimplementation of `seed/fiat0.c` under `ports/<lang>/`. They are independent implementations of `SPEC.md`, so each is an oracle for the others (AGENTS rule 2).
2. **Rule database and generators** (planned). The engine materialises a frozen, versioned rule database; one generator per language turns it into plain host code (register enums, encoders, meaning interpreters) with no engine at run time.

## Levels

A port climbs in order. A level is done when its gate passes.

| Level | What | Gate |
|---|---|---|
| L0 tokens | SPEC 2 lexer | through L2 |
| L1 model | `.fi` -> rules, arms, patterns, shapes, ghosts, as host data structures | through L2; canonical model dump identical across ports (planned) |
| L2 execute | SPEC 1–6, 10.2, 12: settling, ratchet, shapes, ghosts, units, overlays | `tests/run.py` passes all cases; `src/fiat-{x64,a64,rv64}.fi` byte-identical to `build/fiat0` |
| L3 query | statement -> rule chain and arm; encode one statement; rules by head or class; meanings; annotations | goldens shared across ports (planned) |
| L4 codegen | frozen rule database -> host source | generated code re-encodes the ISA corpus identically (planned) |

## Contract for every engine port

- **CLI:** `ports/<lang>/fiat-<lang> [--with RULES.fi]... IN.fi OUT [ARG...]`, the same as `fiat0`: write OUT and exit 0, or print `fiat: ` and the diagnostics and exit nonzero.
- **Two steps.** First a faithful mirror of `fiat0.c`, byte-identical. Then an idiomatic refactor in the language's own style, kept byte-identical by the same gate.
- **Structure follows `seed/fiat0.c`** in step one. Same names for the same functions (`lex`, `load`, `parse`, `match`, `inst`, `fit`, `apply`, `exec`, `settle`, `load_unit`), so a reader can compare them side by side. A deviation needs a comment.
- **64-bit.** Every value is a wrapped two's-complement 64-bit integer. Python masks; JavaScript uses `BigInt`; C and Rust use wrapping arithmetic. Division truncates toward zero; `>>` is arithmetic.
- **No order leaks.** Hash-map iteration never reaches output or diagnostics order (rule 5). Where `fiat0.c` walks a hash table, the result must not depend on the walk order; sort when it might.
- **Files through a device.** `include`, `use`, `with` and `file()` read through one injectable function, so embedders can serve virtual files.
- **No dependencies** beyond the language's standard library.
- **Disagreement** with `fiat0` or another port: decide which is wrong against `SPEC.md`, fix every implementation, add a case to `tests/cases.txt`.

## Running

    make portcheck            # every port whose toolchain is present
    python3 tests/run.py ports/python/fiat-py

## Ports

| Port | Level | Notes |
|---|---|---|
| Python (`ports/python`) | L2 | `import fiat; fiat.assemble(path, args, overlays, read=...)`. Model classes in `fiat.engine`. About 40x slower than `fiat0`. |
| Rust (`ports/rust`) | L2 | `fiat::assemble(path, args, overlays, read)` returns the image or `Error::{Diagnostics, Fatal}`. Model in arenas (`World::{nodes, rules, shapes, syms}`). About 1.5x `fiat0`. Built by `ports/rust/fiat-rust` with `cargo --offline`. |
| C (`ports/c`) | L2 | `include/fiatport.h`: the model as public structs and `fp_assemble(path, args, overlays, read, user)`. No global state (one `World` per program and unit, `longjmp` for fatal errors), so one process can run many builds. About `fiat0`'s speed. Clean under ASan and UBSan. |
| C++20 (`ports/cpp`) | L2 | Header-only `include/fiat/engine.hpp`: `fiat::assemble(path, args, overlays, read)` returns the image or throws `fiat::Diagnostics` / `fiat::Die`. Tokens are a `std::variant`; ids are strong types (`Ident<Tag>`); `Reader` and `TokenKind` are concepts. About 3x `fiat0`. Builds clean with g++ and clang++ at `-Wall -Wextra`. |
| TypeScript (`ports/ts`) | L2 | `assemble(path, args, overlays, read)` in `src/engine.ts` returns a `Uint8Array` or throws `FiatErrors` / `FiatDie`. Erasable TypeScript only: Node 22.18+ runs it directly, `tsc -p ports/ts` typechecks it under `strict`. Values are `BigInt`. About 3x `fiat0`. |
