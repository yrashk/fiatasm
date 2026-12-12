# Plan

Order in one line: M0 intake → M1 core in Lira → M2 self-hosting → M3 both CPUs → M4, M5, M6a, M6b, M6 in parallel → M7 resident → M8 network.

## 1. Goal

`fiat` assembles `src/fiat.fi`, its own source in Lira, into a native x86-64 or AArch64 binary that can do the same. Then it becomes a library, then a resident network.

## 2. What is already proven

Run `make check`. Everything below is reproduced by it.

| Claim | Evidence | Status |
|---|---|---|
| The language of SPEC 1–6 is implementable and small | `seed/fiat0.c`: under 600 lines of C, needs only a C compiler; 90 conformance cases | holds |
| The language is unambiguous enough to implement twice | `spikes/twins.py`: C against Python on 3,000 mutated programs, under address and undefined-behaviour sanitizers | 0 differences, 0 crashes. It found one real ambiguity, now settled in SPEC 3 |
| One Lira source runs on both CPUs | `spikes/lux.fi`, `spikes/lexer.fi` | holds. x86-64 native; AArch64 **under qemu only** |
| Lira can parse its own source | a tokeniser in Lira hashes the tokens of every `.fi` file, itself included; both CPUs agree with Python | holds for the lexer; parser and engine not written |
| Lira lowering is correct | 6,696 cases per CPU (ops x register pairs x edge values), emulated, against a model | 0 failures |
| Incremental equals cold | 480 random edits with jumps, alignment and absolute addresses | 0 mismatches |
| Distances make shifts free | one `nop` inserted before 6,001 cells: 1 cell executed | holds |
| Relaxation worst case is affordable | 400 chained jumps: 23 rounds, 2,824 cell executions of 36,869 visits | holds. Every round still *visits* all cells |
| The core works as a library over virtual files | `spikes/embed.c`: no system calls, both CPUs | holds for the tokeniser |
| Everything can be explained | `spikes/observe.py`: trace, listing, `--why` and provenance change no byte; provenance covers every output byte exactly once, both CPUs | holds in stage 0 |
| Tuning is just rules | `spikes/observe.py`: overlays give 1,337 and 1,307 bytes from 1,319, with the same output; C and Python agree | holds on one program |
| Rules can match several statements and pass state | shapes, gaps and ghosts: 29 conformance cases; edit fuzz includes them, 0 mismatches | holds |
| Rules can translate one assembly to another | `spikes/translate.py`: an x86-64 program as AArch64, same answers; flags carried by ghosts; four unsafe programs refused | holds for simple integer code |
| Rules run backwards | `spikes/reverse.py`: 100% of code bytes decoded and reassembled, both CPUs | holds for the rules we have |
| WebAssembly needs no core change | `spikes/wasm.fi` runs in node | holds. Tile IR not started |

### What the spikes overturned

The first sketch claimed more than survived. Do not reintroduce these:

1. **"No passes."** Rounds are the semantics; skipping unchanged cells is an implementation. Anything else makes output depend on edit history.
2. **Guards as conditionals.** A ratcheted `|` gives silently wrong results when it decides meaning rather than encoding. Hence `if`.
3. **"No macro interpreter."** Top-level statements run once, so an evaluator exists anyway. Compiling rule bodies to native code is an optional optimisation (M9), and awkward where executable memory is restricted.
4. **"Under 8 KB."** The tokeniser costs 5.8 bytes per Lira statement on both CPUs. Better evidence: the C bootstrap compiles to 22 KB with `gcc -Os`. Plain Lira will not beat that. **Budget: 64 KB** (raised from 32 KB after M2), excluding libraries.
5. **"Four primitives, 16 ops."** It is eleven core statements and 38 Lira statements.
6. **A tuning language.** Tuning files are ordinary rules. What was missing was fall-through, now in SPEC 5.

## 3. Design of `src/fiat.fi`

**`seed/fiat0.c` is the blueprint.** It uses the structures below and no others; M1 is largely its translation, function by function.

Write a plain, whole-world assembler first: no memo. It is simpler, and becomes the cold oracle for the memo.

| File | Holds | Approx. statements |
|---|---|---|
| `main.fi` | arguments, build, write output | 60 |
| `mem.fi` | arena, mark/release, growable byte buffer, copy, compare | 120 |
| `lex.fi` | start from `spikes/lexer.fi`; interning; includes | 250 |
| `block.fi` | lines to nodes: rule, arms, if | 200 |
| `name.fi` | symbols, rounds, locals, scope | 150 |
| `expr.fi` | evaluator with k and unknown | 350 |
| `match.fi` | patterns, captures, substitution, shapes | 450 |
| `exec.fi` | statements, rule application, floors, ghosts | 450 |
| `settle.fi` | rounds, convergence, diagnostics | 150 |
| `trace.fi` | trace records through slot 8 | 100 |

Suggested structures (8-byte fields):

- **Token**: kind, payload, 2 fields. Payload: interned symbol, number, string pointer+length record, group (pointer to token span), or cell-relative position.
- **Symbol**: hash, next, text, length, rules (newest first), and value/k/class/round for `cur` and `prev`. A read takes `cur` if its round = now, else `prev` if its round = now − 1, else unknown. No tables are cleared between rounds.
- **Path node**: parent, ordinal, arm, floor, next sibling. Interned under each cell; holds the ratchet. A private name is a symbol interned under (path node, word).
- **Node**: kind, tokens, children, next, file, line.
- **Rule**: pattern, arms, next older rule with this head, serial. Visibility by source order: on each round, rebuild the heads' lists as rule nodes are met.
- **Capture**: name, token span, next. Lives in the arena, released after each cell.

Convergence: set a flag when a decree differs from `prev`, when a floor moves, or when the count of decrees changes. Errors and bytes go to buffers reset each round. Run the last-round check only on errors, never on output.

Give every file a dump mode (`--dump-tokens`, `--dump-nodes`, ...) and add the same one to `seed/lab.py`, so each piece is checked before the next is written. These may be dropped from the release build.

## 4. Milestones

Order: M0 → M1 → M2 → M3, then M4, M5, M6a, M6b and M6 in parallel, then M7 → M8. M9 is optional.

### M0. Intake
- Unpack, initialise git, install the Makefile's dependencies, add CI that runs `make check`.
- **Gate:** `make check` prints `ALL GREEN` locally and in CI.

### M1. The core in Lira
In this order, each with its own check against stage 0:
1. `mem.fi` and device slot 6 (`mmap`: Linux call 9 on x86-64, 222 on AArch64). Check: allocate, fill and verify across growth.
2. `lex.fi`. Check: token dump equals stage 0's on every `.fi` file and on `tests/cases.txt` sources.
3. `block.fi`. Check: node dump equal.
4. `name.fi`, `expr.fi`. Check: conformance cases that use no rules.
5. `match.fi`, `exec.fi`. Check: cases with rules, then shapes, then ghosts.
6. `settle.fi`. Check: all cases.
7. `trace.fi`, annotations. Trace hooks go in **as each file is written**, not afterwards: they are how the rest gets debugged. Check: records equal stage 0's trace, field by field, on every case; the lab is the reference.
8. Fuzz: `spikes/twins.py ./fiat 100000` already compares any Fiat binary with the lab. No crash, no hang over 1 s.
- **Gate:** `tests/run.py ./fiat` passes all; fuzz clean for 100,000 sources; x86-64.

### M2. Self-hosting
- `cc seed/fiat0.c` gives stage 0. `A = stage0(src/fiat.fi)`; `B = A(src/fiat.fi)`; `C = B(src/fiat.fi)`.
- **Gate:** A = B = C byte for byte. Note A = B is stronger than the usual B = C. Core code <= 64 KB (originally 32 KB at M2).
- Then publish B with its SHA-256 as the seed. The C file stays as the audit path: anyone with a C compiler can rebuild Fiat from source and compare. The Python lab is never needed to build.

### M3. Both CPUs
- **Gate:** all four routes give identical bytes: {x64, a64} host x {x64, a64} target. Conformance passes on real AArch64 Linux hardware, not only qemu. Run with an unaligned-access and instruction-cache check in mind: qemu forgives both.

### M4. Real instruction sets (parallel)
- Every rule carries `@from`; add `tools/lint.py` that fails if one does not.
Grow `x64.fi`, `a64.fi` into libraries worth using by hand.
- Order for x64: operand sizes 8/16/32/64; full addressing with index and scale; RIP-relative; integer ops, shifts, bit ops; `cmov`, `setcc`; string and atomic ops; SSE2; AVX2. Word literals in patterns (`"byte"`, `"qword"`) exist for this.
- Order for a64: full load/store forms; logical immediates (the bitmask encoding needs care); conditional select; bitfield; `adrp`/`add`; atomics (LSE); scalar FP; NEON.
- Generate operand tables, assemble with Fiat and with `as`/`llvm-mc`, compare **disassembly** (encodings may differ legitimately).
- Classes may need sets (`reg64` and `reg` at once). If so, propose a SPEC change.
- **Gate:** each family differentially clean; zero instructions silently mis-encoded: unsupported operands must fail with `no rule`.

### M5. Formats (parallel)
- ELF with separate R, RX and RW segments and real bss (today: one RWX segment, bss faked by `bss_end`).
- ELF relocatable objects, from k = 1 emits. Symbol and string tables: ghost memory.
- Mach-O for Apple silicon. Emit a dynamic executable with a libSystem device adapter and an ad hoc code signature. Check native conformance, signed byte identity across three self-hosted generations, and unsigned byte identity across Linux and macOS builders.
- Provenance as an opt-in ELF note section; DWARF line tables from the same data.
- **Gate:** output runs on each target; `readelf`/`otool` read it without complaint.

### M6a. Overlays and search
- `--with` and `--coverage` (SPEC 12). Port `spikes/observe.py` to the Lira Fiat.
- **Search:** a tool that tries alternative rules, runs the owner's benchmark, keeps what wins and writes an overlay with evidence. Offline and opt-in; the result is ordinary rules, so builds stay deterministic.
- **Gate:** overlays match the C stage 0 byte for byte; search finds a planted improvement and reports none when there is none.

### M6b. Translation and disassembly
- `lib/x64-on-a64.fi`: carry and overflow, other sizes, stack, calls. Keep the rule that what cannot be vouched for does not assemble. System calls and memory ordering need a written design first.
- The disassembler (`build/fiatm dis`) against every M4 family as it lands: `disassemble, assemble, compare` is a free test.
- **Gate:** every M4 instruction form round-trips; translated programs agree with originals on 10,000 random inputs.

### M6. Library
- SPEC 9 and `include/fiat.h`; device slot 7.
- **Gate:** a C host builds `src/fiat.fi` from memory-only files and gets exactly M2's bytes; 10,000 builds in one process without growth after `fiat_free`; error paths return.

### M7. Resident
- SPEC 10.1 in Lira. Keep the plain engine as the oracle.
- The live side of tracing, as a host program: interactive tree (filter by `kind:`, `at:file:line`, rule, outcome), histogram by rule (count, bytes, re-runs), `--watch`, and `fiat ctl trace` on a running daemon.
- Port `spikes/settle.py`'s edit fuzz, adding edits to rules, shapes, classes, includes and local names, which the spike does **not** cover.
- **Gate:** 100,000 random edits with zero differences from cold. A one-line edit to `src/fiat.fi` executes under 1% of its cells. Memory is bounded: evict entries unused for N builds.

### M8. Network
- Spike `use` (SPEC 10.2) in stage 0 first. The doubtful part is rule hygiene across units. Then the daemon.
- **Gate:** editing a comment in `x64.fi` rebuilds no user of it; killing the daemon mid-build leaves the client working; two clients cannot observe each other's overlays unless they share a root.

### M9. Options
Native compilation of rule bodies. For everything else beyond M8 – more CPUs, WebAssembly, GPUs, proofs, tools – see `GROWTH.md`.

## 5. Decisions

| | Decision | Default taken | Would change if |
|---|---|---|---|
| D1 | Source extension | `.fi` | collides with something the owner cares about |
| D2 | Comparison precedence | above, C-like, but bit operators bind tighter than comparisons | – |
| D3 | Accumulation (string pools, import tables) | settled: ghost memory (SPEC 5.2) | – |
| D4 | Loops | recursion, depth 256 | a library needs more: add `rep N, i` |
| D5 | Seed trust | C stage 0 retained; Python lab as second opinion | – |
| D6 | Licence, hosting, name check | Apache 2.0 (`LICENSE`); hosting/name check pending | **Ask the owner** before publishing externally |
| D7 | Diagnostics location | top-level statement only | users complain: add an expansion trail |

## 6. Risks, worst first

1. **Rule matching cost.** Linear search of every rule under a head, with backtracking captures. Fine at tens of rules per head; x64 `mov` may reach hundreds. Measure in M4; index by arity and by class of first operand.
2. **Shape cost.** Every statement is tried against every shape, an open run scans to its closer, and k gaps of up to n statements cost up to n^k tries. Index shapes by first head before anyone writes a hundred.
3. **Wrong ghosts.** A rule that forgets to update a ghost gives silently wrong code. `x64-on-a64.fi` refuses by default; consider a lint that every rule touching a class also touches its ghosts.
4. **`use` hygiene** (M8). May force rules to carry environments.
5. **Mach-O signing** (M5).
6. **Absolute positions defeat the memo**: an image full of `emit 8, label` re-executes those cells on any shift. Correct, just slower. Relocation-based emission fixes it.
7. **Visit cost.** Each round checks each cell. At a million cells and 20 rounds, replace with a dirty list keyed by name. Output must not change.
