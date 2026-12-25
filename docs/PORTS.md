# Ports

Fiat's rule database is meant to be used from compilers, optimizers, verifiers and simulators written in other languages. The database holds encodings with `@from`, checked meanings, proved lowerings and overlays. Each language gets its own engine under `ports/<lang>/` (epic `#135`). Every port is an independent implementation of `SPEC.md`, so each is an oracle for the others and for `fiat0` (AGENTS rule 2).

This guide has two parts: **using a port** and **building or changing a port**.

- [Assembling from C, C++, Rust, Python, TypeScript and Lean](HOST_API.md) – complete examples for engine APIs, generated models with `append_source`, and generated encoders with typed block and instruction builders.
- [Canonical model dump](MODEL.md) and location-free rule identity.
- [Queries](QUERY.md) – rule chains, single-statement encoding, and lookups.
- [Generated code from `.fi`](CODEGEN.md) – pre-parsed host models (`--emit-code`).
- [Rule database](RULEDB.md) and [generated encoders](ENCODERS.md) (`--rule-db`, `--emit-encoder`).
- [Construct and inspect meaning programs](MEANING_API.md) in all six host languages.
- [Whole-function meanings](FUNCTIONS.md) and the shared `--eval-meaning` command.

---

# Part 1 – Using a port

## Pick a port

| Port | Where | Entry point | Errors |
|---|---|---|---|
| Python | `ports/python` | `fiat.assemble(path, args, overlays, read=None, backend=None)` | `FiatErrors` (diagnostics), `FiatDie` (fatal) |
| C | `ports/c` | `fp_assemble(path, nargs, args, nover, overs, read, user)` in `include/fiat/fiat.h` | `fp_result` with `ok`, diagnostics |
| C++20 | `ports/cpp` | `fiat::assemble(path, args, overlays, read)` in `include/fiat/engine.hpp` (header-only) | throws `fiat::Diagnostics` / `fiat::Die` |
| Rust | `ports/rust` | `fiat::assemble(path, args, overlays, read)` | `Error::{Diagnostics, Fatal}` |
| TypeScript | `ports/ts` | `assemble(path, args, overlays, read)` in `src/engine.ts` (Node 22.18+, no build step) | throws `FiatErrors` / `FiatDie` |
| Lean 4 | `ports/lean` | `Fiat.assemble path args overlays read` in `Fiat/Engine.lean` (Lake, Lean 4.37+) | `Except Error ByteArray` (`Error.diagnostics` / `Error.fatal`) |

Each port depends only on its language's standard library.

- Nothing is published to a package registry. Use the ports from the repository.
- All six produce output byte-identical to `build/fiat0`. Choose by host language, then by speed (see Speed below).

## Command line

Every port ships `ports/<lang>/fiat-<lang>` with `fiat0`'s contract plus model and generator tools:

    fiat-<lang> [--with RULES.fi]... IN.fi OUT [ARG...]      # assemble, like fiat0
    fiat-<lang> --dump-model [--with RULES.fi]... IN.fi OUT  # canonical model (docs/MODEL.md)
    fiat-<lang> --emit-code [--with RULES.fi]... IN.fi GEN   # generated model (docs/CODEGEN.md)
    fiat-<lang>-gen GEN OUT [ARG...]                         # build GEN's model and assemble
    fiat-<lang> --rule-db LIB.fi DB                          # learn encoding forms (docs/RULEDB.md)
    fiat-<lang> --emit-encoder DB OUT                        # standalone encoder (docs/ENCODERS.md)
    fiat-<lang> --query 'Q' [--with RULES.fi]... IN.fi OUT   # rule chains, encode, lookup, meanings (docs/QUERY.md)
    fiat-<lang> --meanings LIB[,LIB...]                      # simulate and export meanings (docs/SIMULATE.md)

On success the command writes OUT and exits 0. On failure it prints `fiat: ` followed by the diagnostics and exits nonzero.

## Assemble from a program

```python
import fiat
image = fiat.assemble("prog.fi", args=[], overlays=["lib/opt-x64.fi"])
```

The `read` argument, in every port, is the one function that `include`, `use`, `with` and `file()` read files through. Pass your own to serve virtual files, for example from memory, a database or an editor buffer. For full examples in C, C++, Rust, Python, TypeScript and Lean, see [Assembling from C, C++, Rust, Python, TypeScript and Lean](HOST_API.md).

## Look at the model

The parsed model is plain host data. Use these entry points:

- Python: `fiat.engine.parse_program` / `append_source`; the module map by layer is in `fiat/__init__.py`.
- C: `include/fiat/fiat.h` structs, `fp_parse` / `fp_build` / `fp_append_source` / `fp_run` / `fp_render`; the module map is in `src/fp_internal.h`.
- C++: `fiat::parse_program` / `append_source`; `Node` is a `std::variant`, the canonical dump is `fiat/dump.hpp`.
- Rust: `parse_program` / `append_source` (returns `Result`) and `World::{nodes, rules, shapes, syms}`, arenas indexed by typed ids; `Error` implements `std::error::Error`.
- TypeScript: `parseProgram` returns an unlinked `Program {world, top, over}`; `appendSource`, `linkProgram` and `runProgram` extend and finish it.
- Lean 4: `Fiat.loadProgram` / `Fiat.parseProgram` / `Fiat.appendSource` / `Fiat.linkWorld` / `Fiat.runProgram` (`IO (Except Error ...)`); `World` holds arenas indexed by typed ids (`SymId`, `NodeId`, `RuleId`, `ShapeId`, `MeaningId`); the module map is in `Fiat.lean`.

The model holds rules with patterns, arms and guards; shapes with lines, gaps, blocks and exclusions; meanings; `state` and `slice` declarations; ghosts; and `use` units.

The text form is the same in every port:

    ports/c/fiat-c --dump-model lib/a64.fi a64.model

Every rule and shape has a location-free identity such as `add@22bfe92c`. It is the head plus a hash of the canonical text. Moving, re-annotating or re-spacing a rule keeps its identity. Changing its body, guard or pattern changes it.

`build/fiat` reports the same identities in `--trace`, `--why`, `--coverage` and `--provenance`. Provenance records also say `"kind": "rule"` or `"kind": "shape"`. Use identities to pin overlays (`@for`), to cache, and to diff rule databases.

Meanings travel with the model. A meaning attached to a rule is dumped inside that rule. A standalone meaning is dumped with its pattern, so a simulator or verifier can be built on the dump alone.

## Generate code from `.fi`

Generated code builds the model directly, with no lexer or parser at run time:

    ports/python/fiat-py --emit-code src/fiat-a64.fi a64_model.py

```python
import a64_model                             # needs ports/python on sys.path
world, top, overlays = a64_model.program()   # the model, as parsing would give it
image = a64_model.run(args=[])               # the same bytes fiat0 writes
```

The model is ordinary data, so walk it to drive your own tools:

- find rules by head;
- instantiate shapes;
- read meanings;
- emit an encoder table.

The C, C++, Rust, TypeScript and Lean generators follow the same contract and write data tables in their own language (`docs/CODEGEN.md`, `#142`).

## Fast execution from Python and TypeScript

Pure CPython is about 10x slower than C (see Speed below), and PyPy narrows that gap.

When speed matters, Python can run any fiat0-compatible executable as a subprocess:

```python
image = fiat.assemble("prog.fi", backend="build/fiat")   # or build/fiat0
```

The command-line equivalent is `fiat-py --backend EXE`. The wrapper `ports/python/fiat-py-backend` uses `FIAT_BACKEND`, and defaults to `build/fiat0`. Native code never enters the Python process; the backend is opt-in.

TypeScript runs at about 2x C, so it needs no backend.

## Speed

Wall time to build each self-hosted core, one run on the development container (2026-12-12):

| | x64 | a64 | rv64 |
|---|---|---|---|
| `build/fiat0` | 0.40 s | 0.17 s | 2.5 s |
| C | 0.27 s | 0.11 s | 0.57 s |
| Rust | 0.28 s | 0.11 s | 0.90 s |
| C++20 | 0.37 s | 0.13 s | 1.28 s |
| TypeScript | 0.92 s | 0.46 s | 2.4 s |
| Lean 4* | 2.26 s | 0.64 s | 7.11 s |
| Python (CPython 3.13) | 3.3 s | 0.94 s | 9.3 s |
| Python (PyPy 7.3, `PYTHON=pypy3 fiat-py`) | 2.6 s | 1.7 s | 4.2 s |
| Python, `backend="build/fiat"` | 0.50 s | 0.17 s | 1.6 s |

\* Lean 4 was measured on the development container on 2026-12-25 against `build/fiat0` in the same run (0.84 s / 0.33 s / 4.74 s), giving 2.69x / 1.97x / 1.50x `fiat0`.

For the Python generator, `src/fiat-a64.fi` gives a 1.5 MB module that imports in 0.7 s and builds its model in 0.06 s.

---

# Part 2 – Building or changing a port

## Levels

A port climbs in order. A level is done when its gate passes, not when its code exists.

| Level | What | Gate |
|---|---|---|
| L0 tokens | SPEC 2 lexer | through L2 |
| L1 model | `.fi` -> rules, arms, patterns, shapes, ghosts, meanings, declarations as host data | `tests/model_check.py`: dump identical to the Python reference |
| L2 execute | SPEC 1–6, 10.2, 12: settling, ratchet, shapes, ghosts, units, overlays | `tests/run.py` passes every case; `src/fiat-{x64,a64,rv64}.fi` byte-identical to `build/fiat0` |
| L3 query | `--query`: statement -> rule chain and arm; encode one statement; rules by head, class or id (`docs/QUERY.md`) | `tests/query_check.py`: goldens shared across ports; `encode` agrees with `fiat0` |
| L3 rule database | `--rule-db LIB.fi OUT`: model, register classes, learned encoding forms (`docs/RULEDB.md`) | `tests/ruledb_check.py`: databases agree; samples of every linear form encode as `fiat0` does |
| L4 encoders | `--emit-encoder DB OUT`: plain source with register classes and one encoding function per rule, no engine at run time (`docs/ENCODERS.md`) | `tests/encoder_check.py`: every answer equals `fiat0`, inside and just outside each form |
| L4 codegen | `.fi` -> host source that builds the model | `tests/codegen_check.py`: generated model dumps the same, assembles the same bytes |
| L5 meanings | `--meanings LIB`: bind a statement's meaning, simulate it from a state (undefined bits marked), export it to SMT-LIB2 (`docs/SIMULATE.md`) | `tests/means_check.py`: binding and runs equal `fiatm`, Z3 finds no other end state |

All six ports are at L5, with L3 queries (`--query`) between them.

## The contract

- **CLI.** `fiat-<lang>` as in Part 1, with `--dump-model` at L1. At L4 the port also provides `--emit-code` and a runner `fiat-<lang>-gen` (`docs/CODEGEN.md`).
- **Two steps.**
  - First, a faithful mirror of `seed/fiat0.c`. Use the same function names (`lex`, `load`, `parse`, `match`, `inst`, `fit`, `apply`, `exec`, `settle`, `load_unit`), so a reader can compare them side by side. Step two may rename and split freely, but each port keeps a map from these names to its modules in its top-level header (all six have done step two).
  - Then, an idiomatic refactor in the language's own style.
  - The same gates keep both steps honest: bytes for execution, the model dump for structure. A deviation from `fiat0.c` in step one needs a comment.
- **Load, link and run are separate.** Each port provides three steps:
  - `parse_program` loads and parses: the world, the top-level nodes and the overlay nodes;
  - `link_program` puts overlays above the program's rules (SPEC 12);
  - `run_program` settles.

  The dump renders an already-built world. Generated code feeds the same link and run steps.
- **64-bit.** Every value is a wrapped two's-complement 64-bit integer.
  - Python masks, JavaScript uses `BigInt`, and C, Rust and Lean use wrapping arithmetic.
  - Division truncates toward zero, and `>>` is arithmetic.
  - The lexer wraps literals: `-9223372036854775808` is `-` applied to a wrapped literal.
- **No order leaks.** Hash-map iteration order never reaches output, diagnostics or the dump (rule 5).
- **Files through a device.** All file reads go through one injectable function.
- **Meanings are skipped as fiat0 skips them, but recorded.**
  - A meaning attaches to the closest preceding `rule NAME` header.
  - A malformed standalone `means` pattern is dropped without error (case `means-malformed-pattern-is-skipped`).
- **No dependencies** beyond the standard library. No network at build time.
- **Disagreement** with `fiat0` or another port: decide which is wrong against `SPEC.md`, fix every implementation, and add a case to `tests/cases.txt`.

## Adding a language

1. Create `ports/<lang>/` with a `fiat-<lang>` wrapper script that builds on demand (cached) and then runs.
2. Mirror `seed/fiat0.c` up to L2. `fiat-<lang>` is a wrapper script that builds the real binary on first use; to compare speed, save that binary (or the whole port tree, for script ports) before a change. Run `python3 tests/run.py ports/<lang>/fiat-<lang>` until it passes, then compare the three cores byte for byte with `build/fiat0`.
3. Add `--dump-model` (`docs/MODEL.md`). Implement SHA-256 yourself if the standard library lacks it. Pass `python3 tests/model_check.py ports/python/fiat-py ports/<lang>/fiat-<lang>`.
4. Add `--emit-code` and `fiat-<lang>-gen`, and pass `python3 tests/codegen_check.py ports/python/fiat-py ports/<lang>/fiat-<lang>`.
5. Add the port to `PORTS` in the `Makefile`, guarded on its toolchain, and add a row to the tables above.
6. Make the two speed deviations below, then measure them.
7. Break each new gate once before trusting it (rule 4). For example, plant a stale cache entry, a wrong hash byte or a perturbed emitted number.

## Changing a port

- The inner loop is `python3 tests/run.py ports/<lang>/fiat-<lang>` plus the model check.
- **Speed is a gate too.** `make portperf` (`tools/port_perf.py`) times every port on the three cores against `tests/port_perf.json`, as a ratio to `fiat0` in the same run, and fails at more than 1.3x the baseline. Run it on an idle machine before committing a refactor. On a busy machine, save the pre-change binary and compare interleaved: `tools/port_perf.py --against OLD PORT`. Re-record (`--record`) only for a deliberate, explained change.
- The gate is `make portcheck`. It runs every port whose toolchain is present, the Python backend wrapper, the model check and the codegen check. Run `make check` before pushing.
- A change to shared behaviour lands in all six ports and `fiat0` at once, with a case.
- When several agents work on ports in parallel, first commit the reference, the fixture and the checker. Then brief each agent once (`docs/LESSONS.md`).

## Speed: allowed deviations

Two deviations from `fiat0.c` give most of the speed difference. Both are in `window`, and neither changes a result.

- **Lines are cached per window.** Fitting shapes instantiates the same items again and again. Nothing executes while a window fits, so an item's instantiated line cannot change during it. Cache it by item for that window only.
- **First-word skip.** A shape whose first line starts with a literal word cannot fit a statement that starts with another word, so skip it before `fit`.

Python adds three more:

- shape candidates indexed per round by first token;
- `exec` reusing the line its window already instantiated;
- expressions compiled once per token shape into postfix programs. Shapes that would report a parse error or call a builtin still go through the parser, so diagnostics are unchanged.

CPython is now interpreter-bound with a flat profile. Further speed comes from generated code (L4), not from the interpreter.
