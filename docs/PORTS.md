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
| Python (`ports/python`) | L2 | `import fiat; fiat.assemble(path, args, overlays, read=...)`. Model classes in `fiat.engine`. Opt-in fast backend: `backend="build/fiat0"` (or `--backend EXE`) runs any fiat0-compatible executable as a subprocess instead; no native code enters the Python process. |
| Rust (`ports/rust`) | L2 | `fiat::assemble(path, args, overlays, read)` returns the image or `Error::{Diagnostics, Fatal}`. Model in arenas (`World::{nodes, rules, shapes, syms}`). Built by `ports/rust/fiat-rust` with `cargo --offline`. |
| C (`ports/c`) | L2 | `include/fiatport.h`: the model as public structs and `fp_assemble(path, args, overlays, read, user)`. No global state (one `World` per program and unit, `longjmp` for fatal errors), so one process can run many builds. Clean under ASan and UBSan. |
| C++20 (`ports/cpp`) | L2 | Header-only `include/fiat/engine.hpp`: `fiat::assemble(path, args, overlays, read)` returns the image or throws `fiat::Diagnostics` / `fiat::Die`. Tokens are a `std::variant`; ids are strong types (`Ident<Tag>`); `Reader` and `TokenKind` are concepts. Builds clean with g++ and clang++ at `-Wall -Wextra`. |
| TypeScript (`ports/ts`) | L2 | `assemble(path, args, overlays, read)` in `src/engine.ts` returns a `Uint8Array` or throws `FiatErrors` / `FiatDie`. Erasable TypeScript only: Node 22.18+ runs it directly, `tsc -p ports/ts` typechecks it under `strict`. Values are `BigInt`. |

## Speed

Wall time to build each self-hosted core, one run on the development container (2026-12-12):

| | x64 | a64 | rv64 |
|---|---|---|---|
| `build/fiat0` | 0.40 s | 0.17 s | 2.5 s |
| C | 0.27 s | 0.11 s | 0.57 s |
| Rust | 0.28 s | 0.11 s | 0.90 s |
| C++20 | 0.37 s | 0.13 s | 1.28 s |
| TypeScript | 0.92 s | 0.46 s | 2.4 s |
| Python (CPython 3.13) | 3.3 s | 0.94 s | 9.3 s |
| Python (PyPy 7.3) | 2.6 s | 1.7 s | 4.2 s |
| Python, `backend="build/fiat"` | 0.50 s | 0.17 s | 1.6 s |

Two deviations from `fiat0.c` make most of the difference, both in `window`. Neither changes a result.

- **Lines cached per window.** Fitting shapes instantiates the same items again and again. Nothing executes while a window fits, so an item's instantiated line cannot change during it. Each port caches it by item for the duration of one window.
- **First-word skip.** A shape whose first line starts with a literal word cannot fit a statement that does not start with it. Such shapes are skipped before `fit`.

Python adds three more: shape candidates indexed per round by first token, `exec` reusing the line its window already instantiated, and expressions compiled once per token shape into postfix programs (shapes that would report a parse error or call a builtin still go through the parser, so diagnostics are unchanged). CPython is now interpreter-bound with a flat profile; the next step would be compiling rule bodies to Python closures, which belongs with the generators (#142).
