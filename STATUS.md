# Status

Single source of truth for what is true of the codebase right now. Update this file whenever a milestone, gate or known limitation changes.

## Milestones

| Milestone | Status | Evidence |
|---|---|---|
| M0. Intake | **done** | `make check` ends `ALL GREEN`; Linux CI runs `check-core`, `check-proofs`, `check-models`, `check-ssa`, `check-means` and `check-ports` in parallel. Run one with `make check-core` or all with `make -j3 check`. macOS runs `make check`. See [agent checks](AGENTS.md#fast-two-loop-testing) for the local loop. |
| M1. Core in Lira (`src/`) | **done** | `src/{state,mem,lex,block,name,expr,match,exec,settle,main,fiat-x64,fiat-a64}.fi`; 106/106 conformance pass on x64 and a64; 30,000+ differential fuzz programs with 0 differences |
| M2. Self-hosting (`A = B = C`) | **done** | `stage0(src/fiat-x64.fi)` = `A` = `B` = `C` byte-for-byte (`make selfhost`); 31,476 bytes (<= 64 KB budget; originally 26,912 bytes at M2) |
| M3. Both CPUs (`{x64, a64}` × `{x64, a64}`) | **done** | All four cross-build routes `{x64, a64} × {x64, a64}` byte-identical (`make cross`); 106/106 conformance pass on both CPUs; real AArch64 hardware verified on Apple silicon (`macos-15` CI runs native conformance, signed `A = B = C` self-hosting, and Linux ELF cross-builds); bare-metal AArch64 Linux still tracked in `#1` |
| Post-M2. Fold `lab.py` into `fiat0.c` | **done** | `--trace`, `--why`, `--listing`, `--provenance`, `--coverage`, `--stats`, `@` annotations, `--names`, `--probe`, and `--session` cell memo folded into `seed/fiat0.c`; `seed/lab.py` retired |
| M4. Real instruction sets | **done** | `tools/lint.py` enforces `@from` on `lib/{x64,a64,wasm}.fi`; `spikes/isa_diff.py` verifies 108 x86-64 forms and 73 AArch64 forms against `as`/`aarch64-linux-gnu-as` (0 diffs), invalid-operand rejection, and disassembler round-trip |
| M5. Formats (ELF segments/reloc, DWARF, Mach-O) | **done** | `lib/elf-seg.fi` (R/RX/RW `PT_LOAD` + real `.bss`), `lib/elf-obj.fi` (`ET_REL` `.o` linked with `gcc`/`aarch64-linux-gnu-gcc`), `--provenance-note`, `--dwarf` (DWARF v4 `.debug_line`/`.debug_info`/`.debug_abbrev` verified with `readelf` and `addr2line`); native signed arm64 Mach-O (`#5`) verified with `otool -l` and `codesign --verify --strict` |
| M6a. Overlays & search | **done** | `--with` byte-identical across `fiat0`, `fiat-x64`, `fiat-a64`; `tools/search.py` finds planted improvements with `@for`/`@tested` and rejects broken/worse candidates (`spikes/search_check.py`) |
| M6b. Translation & disassembly | **done** | `lib/x64-on-a64.fi` expanded (32/16/8-bit ops, unsigned/signed branches, `test`/bit ops, `push`/`pop`/`call`/`ret`, strict flag refusals), `docs/TRANSLATE.md` design note, 10,000 random inputs with 0 diffs (`spikes/translate.py`), disassembler round-trip verified (`spikes/isa_diff.py`, `spikes/reverse.py`) |
| M6. Library (`libfiat`) | **done** | `src/libfiat-{x64,a64}.fi` (position-independent Lira blobs) + `src/libfiat.c` (`include/fiat.h`, `DEV_DIR`, `DEV_TRACE`); `spikes/libfiat_test.c` builds `src/fiat-x64.fi` purely from memory (byte-identical to `build/fiat-x64`), runs 10,000 builds with ~8 KiB RSS delta, and passes on x86-64 and AArch64 |
| M7. Resident engine & live trace | **done** | SPEC §10.1 cell memo + half-space compacting LRU eviction in self-hosted portable Lira (`src/memo.fi`, exposed via `build/fiat --session`). `make m7` runs 106 session conformance cases and 2,000 edit comparisons against ordinary builds. A one-line edit to `src/fiat-x64.fi` executes 0.013% of cells. Live trace host `tools/trace.py` provides `tree`, `hist` and `watch`. |
| M8. Network (`use`, `fiatd`) | **done** | `use "path" as P` + `bytes(P)` isolated unit worlds in both `seed/fiat0.c` and self-hosted `src/` (106/106 conformance across all 4 assemblers); `src/fiatd.c` (Unix socket 0600, framed binary protocol SPEC §10.4, multi-threaded per-client `libfiat` isolation, comment-insensitive early cutoff) + `src/fiatc.c` (in-process fallback), verified by `spikes/m8_check.py` |
| Wave 1. RISC-V 64 (`rv64`) | **done** | `lib/rv64.fi` (all rules `@from`), `lib/lira-rv64.fi`, `src/fiat-rv64.fi` (35,072 bytes); 106/106 conformance pass under `qemu-riscv64-static`; 6,696 semantics cases pass; all 9 routes `{x64, a64, rv64} × {x64, a64, rv64}` byte-identical |
| Wave 3. WebAssembly 2.0 & eBPF | **done** | `lib/wasm.fi` (full i32/i64/memory/table/import/conversion ops, validated & executed in Node.js) and `lib/ebpf.fi` (RFC 9669 ALU64/ALU32/LDDW/LDX/STX/JMP/CALL/EXIT, `EM_BPF` ELF64 `.o` + RFC 9669 VM), all rules `@from`, verified by `spikes/wave3_check.py` |
| Wave 4. WebAssembly host (`lib/lira-wasm.fi`) | **done** | `lib/lira-wasm.fi` (`br_table` dispatch loop over 46 compact Lira ops + Data section at `0x10000`), `src/fiat-wasm.fi` (45,314 bytes, core unchanged), `tools/fiat-wasm.js`; `build/fiat.wasm` running in Node.js assembles `src/fiat-x64.fi` to the exact same bytes as native M2 and self-hosts `src/fiat-wasm.fi` byte-for-byte (`make wave4`) |
| Wave 6. Editor service (LSP) & lifter | **done** | `tools/fiat_lsp.py` (LSP 3.17 over `build/fiat --session`, ~12.8 ms edit-to-bytes latency < 20 ms, live diagnostics, hover `@says`/`@from`, go-to-definition) and `fiatm lift` (`tools/fm/lift.c`, `#128`, `#148`: native code to portable Lira from meanings, no instruction table; a window of up to 12 statements lifts to the first Lira statement that agrees on sampled states, equal-operand states included, windows are chosen for the fewest Lira statements, and a window may leave dead flags, scratch registers and bytes below the stack pointer changed (within the x86-64 red zone only when shown unread); `dev N` and `sys.*` lift by their bytes. `tools/lift_check.py` proves every lifted statement with Z3. All 60 SPEC 7 forms lowered for x86-64, AArch64 and RISC-V 64 lift back and are proved, alone and all in one program; small programs of each lift, are proved and re-emitted for all three: 100/100 inputs agree. Candidate code and bound IR are freed: a 1.8 KB image lifts in 28 MB, not 2.6 GB: `#148`, `#102`), verified by `spikes/lsp_check.py` |
| Wave 7. SMT proofs & proof-gated search | **done, wider coverage in #79** | See [Lira lowering verification](#lira-lowering-verification). |
| SSA intermediate language (`#111`) | **done** | `lib/ssa.fi` lowers `docs/SSA.md` to portable Lira: `i8`–`i64`/`ptr` types with conversions, functions with up to 6 arguments, block arguments, `switch`, calls, `callr`, devices, 1/2/4/8-byte memory, total division, linear-scan allocation with spilling, parallel moves. `make ssacheck`: 51 programs and 40 random high-pressure programs give `tools/ssa_interp.py`'s output on x86-64, AArch64, RISC-V 64 and WebAssembly, with `fiat-x64` matching `fiat0` byte for byte; `spikes/prove_ssa.py` proves about 1700 cases (with the SPEC 7 `cset.*`, `shlv`, `shrv` and `sarv` statements on their own) against `tools/ssa_means.py` and fires every rule in `lib/ssa.fi`. `examples/bf/` compiles Brainfuck to SSA end to end; `examples/ssa-native/` mixes SSA with native x86-64, AArch64 and RISC-V 64 functions (`docs/SSA.md` §9). SSA on ISAs without a Lira lowering, and native code inside SSA functions, are #124 |

## Rule properties

The [Property Browser](https://fiatasm.org/properties/) links rule overloads to generated cases and replay commands (#243). It displays per-case results from the latest complete default-branch snapshot when the commit and inputs match (#244).

The operand sweeps (#234–#238) cover all register equality patterns for 18 native arithmetic forms, scratch conflicts, immediate endpoints, register classes, dependent instructions and native round trips. AArch64 bitfield guards avoid signed overflow (#239). RV64 upper immediates reject discarded bits (#240).

The disassembler can learn rules that need distinct registers (#232). It starts one register at 3 when register zero in every position fails, then flips individual bits and reassembles each result.

[Operand checks](docs/PROPERTIES.md#check-invalid-operands) pair 1,450 valid controls with invalid inputs across all eight ISAs (#226). The checks cover register coercion (#144, #228), AArch64 shift selectors and register overlap (#227, #229), and WebAssembly memory arguments and shuffle lanes (#230, #231). These pairs are separate from the positive coverage totals below.

[`make propertycheck`](docs/PROPERTIES.md) checks all 6,645 public encoding forms across eight targets (#211). Execution properties cover 3,602 forms. The other 3,043 have encoding checks only. There are 11,312 variants including 5,504 byte checks, 5,153 native instruction checks, 188 optimizer checks and 467 runtime checks on other targets. Of these, 1,971 compare symbolic and concrete meanings. Another 235 compare concrete meanings on samples. Z3 also checks 786 whole-vector models against lane specifications for NEON, AVX, SVE and RVV (#222). CI uses a checksum-verified QEMU 10.0.13 for RVV properties to avoid incorrect zero-length reductions in Ubuntu’s 8.2.2 update (#265). All 375 RVV forms run at 128 and 256 bits (#262, #263). The sole RV64 encoding-only form is `ecall`. Fault-only-first loads use valid addresses. Unordered floating-point reductions use exactly representable sums. AArch64 runs 1,952 of 3,453 forms, including binary16 arithmetic, NEON comparison masks and SVE predicate results at two vector lengths (#266). Predicate checks observe every bit of P1, excluding NZCV and floating-point status. Short NEON properties check that writes clear the upper 64 bits. Variable shifts use the signed low byte of each count (#260). The NEON fixture tests widening, narrowing, permutations and destination overlap (#220). Native memory checks include displacement limits and unmapped access (#221). Node runs 283 Wasm variants, a single-step interpreter checks 138 eBPF forms and a Vulkan CPU device runs 46 SPIR-V properties. LLVM 18 runs an additional 416 AIR integer checks on the host (#223). AVX-512 execution and hardware GPU tests remain open. The standalone lexer fixtures accept up to 4 MiB and reject oversized inputs (#212).

The optimizer suite now checks 42 conditional exits and 21 memory operations in addition to the original 83 properties (#216). It exposed a P1 AArch64 assembly failure when constant folding replaced the branch mnemonic with a captured register. Four regression cases cover the fix (#217).

Memory, branch, operand, carry and divide-trap properties cover 369 explicit memory forms and 40 conditional branches (#206). Generated integer properties cover carry, conditional moves, word operations and bit manipulation (#202). The floating-point properties check register transfers, sign bits, NaN payloads and RISC-V single-precision boxing (#201). The Linux proof suite runs the checker and its planted failures (#191). Packed choice streams support generation, reduction and replay (#196). Simple bounds and alignment assumptions guide generation and shrinking (#205). The audit challenges assumptions and checks whether assertions detect mutated outputs (#207). The generated ISA checks vary operands and decode records across all eight targets (#195). Native differential cases cover register aliases, shift counts and addressing boundaries (#200).

## Lira lowering verification

Z3 compares Fiat's emitted instruction bytes, interpreted by a CPU model, with Lira semantics. For each assembled operand case, it searches for a difference over symbolic initial register values and memory. An `unsat` result rules out a difference under that case's assumptions.

| Evidence | Original Wave 7 gate | Expanded gate in #79 |
|---|---|---|
| Assembled operand cases | 171 total, 57 per CPU, with fixed register operands and selected constants | 71,215 total across x86-64, AArch64 and RISC-V 64. Enumerates portable register pairs including aliases and shift counts from 1 to 63. Samples other constants, offsets and targets. |
| Rule-arm coverage | The fixed cases exercised a subset of encoding paths | 351 required lowering and encoder arms covered in Fiat's final-round traces. The inventory includes every arm in the three native libraries reached by the portable proof corpus. The gate fails for an arm with no proved case or a missing required operand case. |
| Symbolic instruction operands | Register and memory **values** were symbolic. The encoded operands were fixed per case. | Source-level proofs cover every 64-bit numeric operand for `set`, `add`, `sub`, `and`, `or`, `xor` and `mul` on all three CPUs, including 28 RV64 constant materialization paths. Direct jump, call and native conditional encoders are checked for symbolic target displacements and out-of-range rejection. |
| Memory, addresses and compare-and-branch operands | Sampled displacements and fixed register pairs | All six portable load/store operations are checked for symbolic registers and full-width offsets. PC-relative `lea` has symbolic target proofs, with a full-width fallback on RV64. All eight compare-and-branch relations are checked with register or 64-bit immediate operands and symbolic targets, including far paths and invalid-target rejection. |
| CPU model validation | Separate execution tests covered emitted code | Unicorn independently checks the prover's CPU models. The recorded run compared 118,467 x86-64, 117,462 AArch64 and 117,540 RISC-V 64 instruction sequences. It separately checked eight AArch64 far compare-with-zero paths. |

The gate checks the six named Linux syscall shims at kernel entry and on their returning paths, and the x86-64 and AArch64 `l.sys` wrappers for symbolic syscall numbers. It proves `dev` address encodings for all indices with a representable byte offset, plus the call boundary for nine ABI slots and 13 boundary cases per target. Wide x86-64 device calls now use a full-width address.

The coverage gate requires all portable operand tuples for 48 native arms covering selected register arithmetic, move, shift, stack and indirect-call forms. On all three CPUs the gate rejects a missing target register in the native encoding of `callr`. Shared helpers such as `x.rr`, `a.rrr`, `rv.r` and `rv.i` must appear in the proved traces for their listed portable callers. Direct call encoders require traced evidence and have separate symbolic displacement proofs. On each target, the gate detects an omitted shift family and a missing register/count pair within it.

For each portable load and store width, the gate requires every base and data register pair at offsets `0`, `-1` and `40000`, plus `1 << 40` on x86-64. The proved traces must reach 30 native access and address arms for those paths. AArch64 exercises the scaled, unscaled and materialized-address arms. The separate symbolic displacement proofs cover the full offset domain.

Each of the eight portable comparison relations requires every register pair at a short forward target and at far targets in both directions. Selected immediate cases exercise the native comparison and branch paths too, spanning 37 native arms. The far paths require the x86-64 near conditional encoding, the AArch64 inverted skip and unconditional branch, or the RV64 B-type skip and JAL. The separate symbolic comparison proofs cover the operand and displacement ranges.

Compare to value and register shifts (SPEC 7, `#137`) are proved for every equality pattern of `d`, `a` and `x` over all register pairs, plus seven constants, and every register pair of `shlv`, `shrv` and `sarv`: 5,915 cases per CPU. The gate requires those operand sets at the native `setcc`/`movzx`/`shl cl` (x86-64), `cset`/`lslv` (AArch64) and `slt`/`sltu`/`sltiu`/`xori`/`xor`/`sll` (RV64) arms; dropping one aliased case fails there. The x86-64 shifts park `r3` (`rcx`) in `t0` unless the count is `r3`. WebAssembly runs them as bytecode ops 35–45, proved through `spikes/prove_ssa.py`. `spikes/semantics.py` runs them on Unicorn, and the SSA lowering uses them, so `tests/ssa` runs them on all four targets.

The gate also requires 18 native arms for PC-relative addresses, immediate arithmetic and logic, x86-64 division, direct jumps and returns. It requires every portable destination at selected address and immediate boundaries, all x86-64 division and remainder register pairs, and both x86-64 direct jump forms. Omitting `lea r6, origin + 32` fails the gate at x86-64 `lea`, AArch64 `adr` and RV64 `auipc`.

The emulator-backed meanings check catches 13 displacement bit flips across three address rules, four direct-jump forms and six conditional-branch arms. A false comparison at a fixed far target exercises the inverted skip on AArch64 and RV64. Three more mutations turn direct calls into jumps to the same target. Unicorn and Z3 catch the missing return address on the x86-64 stack, in AArch64 X30 or in RV64 X1.

Three indirect-call mutations flip a bit in the target register of `callr r6`. Unicorn and Z3 catch all three. Z3 also proves that each altered call still saves the correct return address.

Six stack mutations change the source of `push r0` or the destination of `pop r0` to `r1`. Unicorn catches each change. Z3 proves that the altered bytes implement the same operation on `r1`, including the stack pointer and memory effects.

Six `mov` mutations change the destination in `mov r0, r2` or the source in `mov r2, r0`. Unicorn catches both errors on each CPU. Z3 proves that the altered bytes substitute `r1` for `r0` and keep `r2` in its original role.

Six arithmetic mutations swap `add r0, r2` and `sub r0, r2` in both directions on all three CPUs. Unicorn catches each swap. Z3 proves that the altered bytes perform the opposite operation on the same registers.

Nine bitwise mutations replace `and` with `or`, `or` with `xor` and `xor` with `and` on all three CPUs. Unicorn catches each substitution. Z3 proves which operation the altered bytes perform on `r0` and `r2`.

For all 46 mutations, Wave 7 checks the native arm in the final-round trace, proves the original bytes and requires a Z3 counterexample for the altered bytes.

Adjacent store forwarding is proved over symbolic offsets, with 8,788 assembled store/load pairs and seven refusal cases per target. Store forwarding across one register move also has a symbolic offset proof for all 52 register alias patterns. The move must preserve the address base and stored value. The gate proves 108 assembled folds and checks 110 byte-identical refusal cases per target. Unbound `$` in a repeated capture prevents a shape match because each statement has its own address.

The translator checks cover 10,732 x86-64-to-AArch64 branch cases, 4,830 narrow memory cases, and 315 32-bit register and immediate moves. The branch checks include 3,094 immediate `add`, `sub` and `cmp` cases, 1,824 word-sized `add`/`sub` cases, and every encodable immediate count for each 64-bit shift at a fixed destination. A 32-bit result records the full register for zero-flag branches. Unicorn checks narrow loads, arithmetic and shifts on both CPUs. Far translated compare-with-zero branches use an inverted skip over an unconditional branch, and native `CBZ` and `CBNZ` reject targets outside their range or alignment.

The x86 ALU encoder and the corresponding translation checks enforce `r11`'s scratch reservation for wide immediates. Z3 checks the signed-32 acceptance boundary for an `r11` operand, including ratcheted encodings. The native and translated libraries pass 24 out-of-range checks covering both register spellings and both sides of the boundary.

The stack gate proves 225 balanced push/pop register pairs and two nested direct-call layouts on each CPU. It checks exact writes to private slots, stack-pointer restoration, both return continuations, and restoration of AArch64's link register. The AArch64 call wrapper also has a symbolic displacement proof. Unicorn independently checks both nested layouts on both CPUs.

Full lowering verification remains open. Run `make wave7` with Z3 and Unicorn to reproduce the checks. See the [coverage limits](STATUS.md#known-limitations-deferred-follow-ups) and [issue #79](https://github.com/yrashk/fiatasm/issues/79).

## Implementations

- **`src/fiat-{x64,a64,rv64}.fi`** (self-hosted core, portable Lira): implements `SPEC.md` §§1–6, §10.2 (`use "path" as P` / `bytes(P)`), `--with` and source-level `with "path"`, and full `DEV_TRACE` (slot 8: rounds, relocs, names, cell/rule enter/leave, rules, `@` annotations, probe floor overrides). 106/106 conformance tests pass on x86-64, AArch64, and RISC-V 64; self-hosts `A = B = C` (31,476 bytes <= 64 KiB on x64); all 9 cross-build routes `{x64, a64, rv64} × {x64, a64, rv64}` byte-identical.
- **`src/fiat-macos-arm64.fi`** (same core, Apple silicon): native conformance tests pass and signed stages `A = B = C`. Linux ELF output from macOS matches the C bootstrap. Unsigned Mach-O matches across Linux x64, AArch64 and RISC-V 64 cross-builds. `make check` selects the native gate on Apple silicon.
- **`build/fiat` (`src/fiat_cli.c` + `build/libfiat.a`)** (self-hosted observability & resident CLI): runs the self-hosted Lira engine over `libfiat.a` + `DEV_TRACE` + `src/memo.fi`, providing `--with`, `--trace`, `--why`, `--listing`, `--provenance`, `--provenance-note`, `--dwarf`, `--coverage`, `--stats`, `--names`, `--probe`, and `--session` (`observe`, `reverse`, `elfcheck`, `semantics`, `search`, `dis`, `wave7`, `m7`, `settle`, `wave6`).
- **`build/libfiat.a` (`src/libfiat.c` + `src/libfiat-{x64,a64}.fi` + `src/memo.fi`)** (embeddable C library): implements `include/fiat.h` (`SPEC.md` §§8–9) and SPEC §10.1 incremental cell memo over the position-independent Lira blob (x64 on Linux, a64 on Apple silicon) with zero syscalls, virtual overlays, JSON provenance for long and quoted root names, `DEV_DIR`, `DEV_TRACE`, `longjmp` error recovery, slab reuse, and per-build memory reclamation. Builds with a public trace callback execute every cell to expose the full rule tree (`#71`).
- **`build/fiat-repl`** (Fiat assembly): native on macOS arm64 and Linux arm64/x86-64. Switches rulesets among arm64, x86-64 and RV64. `:qemu` starts a persistent Linux guest for any of those three ISAs and returns to the host session on exit. Interactive startup reports guest and backend availability. macOS prefers Blink for x86-64 and supports Docker QEMU for all three ISAs. Linux uses QEMU user mode. The dashboard has mouse focus, scrolling, draggable pane borders and responsive memory rows. `make replcheck` verifies native state, byte identity, guided examples and pseudo-terminal interaction. `make replqemucheck` verifies guest state, faults and host restoration.
- **`build/fiatd` & `build/fiat-client` (`src/fiatd.c`, `src/fiatc.c`)**: multi-threaded Unix-socket resident daemon (`SPEC.md` §10.4) with comment-insensitive early cutoff for source-only trees (including transitive `include`, `with` and `use` targets), per-client isolation, and transparent in-process fallback. `make m8` checks dependency edits, socket ownership, stale socket recovery, and fallback when the client and daemon work in different directories (#177, #181). It also checks overlay precedence, long argument lists and output failures (#176, #178, #179). The conformance suite includes failed reads through `include` and `file()` (#180).
- **`ports/python`** (engine port, `docs/PORTS.md`, `#136`): pure-Python reimplementation of `seed/fiat0.c` at level L2. Passes all of `tests/cases.txt` and rebuilds `src/fiat-{x64,a64,rv64}.fi` byte-identical to `build/fiat0` (`make portcheck`). **`ports/rust`** (`#138`), **`ports/c`** (`#139`, no global state), **`ports/cpp`** (`#140`, C++20, header-only), **`ports/ts`** (`#141`, TypeScript run directly by Node 22) and **`ports/lean`** (Lean 4, Lake, zero external dependencies) do the same at level L2. C and Rust now build `src/fiat-rv64.fi` 3–4x faster than `fiat0`, through a per-window line cache and a first-word shape skip; timings are in `docs/PORTS.md`. All six write the same canonical model dump (`--dump-model`, `docs/MODEL.md`) with meanings and state declarations, and agree on location-free rule identity, which `build/fiat` now reports in traces, `--why` and `--coverage` (`#143`, through the C port's parser; `tests/model_check.py` in `make portcheck`). Provenance rule records carry `"kind": "rule"|"shape"`. All six ports generate code from `.fi` (`--emit-code` and `fiat-<lang>-gen`, `docs/CODEGEN.md`, `#142`): the generated source builds the port's model directly, and `tests/codegen_check.py` checks its dump and bytes against the source for `tests/model/{kinds,linked}.fi` and `src/fiat-{x64,a64,rv64}.fi`. Unit exports appear in the model in bytewise name order. All six answer L3 queries (`--query`: `encode`, `line`, `rules`, `class`, `show`, `means`, `notes`; `docs/QUERY.md`) identically, checked against 31 shared goldens and, for `encode`, against `fiat0` (`tests/query_check.py`); recording costs 0.15–0.5% instructions in normal runs. All six keep annotations in the model (`fiat-model 2`: `note` lines on rules, arms and shapes). All six write the same rule database (`--rule-db`, `docs/RULEDB.md`, format `fiat-ruledb 2`, `#142`): register classes and the encoding forms learned by flipping operand bits, each probe its own build; `tests/ruledb_check.py` (in `make portcheck`, on `tests/ruledb/mini.fi`) makes them agree and re-encodes samples of every linear form through `fiat0`. On the cores' libraries every port writes the reference's database (x64 998 forms, a64 715, rv64 305; all samples identical). Learning is slow because every probe reloads the library: rv64 takes about a minute in the compiled ports and 11 in Python. All six generate encoders from a database (`--emit-encoder DB OUT`, `docs/ENCODERS.md`): register classes and one function per rule, fields as shifts and masks, no engine at run time; `tests/encoder_check.py` checks every answer against `fiat0`, including each number operand's edges and operands just outside each form (rv64 1997, x64 4947, a64 3589 answers per port, all right). All six also carry operand-only guards and asserts into each form and return a reason on refusal, identical across ports. Operands relative to the statement's address are learned over their offset and encoded from `at` (`at_` in Lean 4; rv64 15 relative forms, 13 linear; a64 36, 34; x64 41, 41); `adrp` and the other non-linear forms fall back to the engine. The Python port learns only the fixture database; ISA databases come from the C port (owner's call). All six are at L5 (`--meanings`, `docs/SIMULATE.md`): they read meanings, bind and simulate statements with undefined bits tracked, and export SMT-LIB2; `tests/means_check.py` (in `make portcheck`) checks binding and runs against `fiatm`, every port's runs and exports against the Python port's byte for byte, and each export with Z3, on a sample of every library plus `tests/means/fixture.fi` in full (`--full`: 1362 meanings, 0 failures in every port). All six have had the idiomatic pass (step two): each is split into modules in its language's style, with a map from `fiat0`'s functions in its top-level header, byte-identical, and no slower than before (interleaved A/B against the previous build; `make portperf`, `tools/port_perf.py --against`). All six expose `append_source` (`fp_append_source` in C, `appendSource` in TypeScript and Lean) for extending parsed or generated (`--emit-code`) models at run time; `make host-api-check` (`tests/host_api_check.py`, `docs/HOST_API.md`, in `make portcheck`) verifies the engine API, `--emit-code` + `append_source`, and `--emit-encoder` block/instruction builders byte for byte against `fiat0`.
- **`seed/fiat0.c`** (stage 0 pure bootstrap, C99, <= 1000 lines enforced in `Makefile`): minimal C99 implementation of `SPEC.md` §§1–6, §10.2 (`use`/`bytes`), and `--with` / `with "path"`. 106/106 conformance tests pass. ASan/UBSan and `spikes/twins.py` pass in the macOS check. Reproduces `A == B == C` byte-for-byte.

## Instruction meanings

[R300 Quantify the remaining codec gap and test sensitivity](benchmarks/meaning/README.md#r300-quantify-the-remaining-codec-gap-and-test-sensitivity)
(#150) The R223 to R292 runtime gain survives dropping any one input, placement or codec. The paired ratio against Clang remains above one in every omission. Backend compilation remains over twelve times faster.

[R299 Separate decoder effects from ordinary link placement](benchmarks/meaning/README.md#r299-separate-decoder-effects-from-ordinary-link-placement)
(#150) LZ4 encoding improved 9.24% at equal function addresses. Its apparent 8.23% decoder regression on one static link did not repeat. Zlib decode still took 1.1361 times Clang.

[R298 Measure the marginal runtime of five option groups](benchmarks/meaning/README.md#r298-measure-the-marginal-runtime-of-five-option-groups)
(#150) Disabling loop spill handling slowed Zstd by 8.16%. Disabling chaining and pairing together slowed LZ4 by 4.15% but sped up zlib by 1.67%.

[R297 Measure the cost of enabling the complete codec configuration](benchmarks/meaning/README.md#r297-measure-the-cost-of-enabling-the-complete-codec-configuration)
(#150) The full x64 configuration ran in 0.9157 times the runtime of --bitstream alone. The largest change was on Zstd at 0.8482. The paired build ratio was 1.0037.

[R296 Time ordinary links and separate encoding from decoding](benchmarks/meaning/README.md#r296-time-ordinary-links-and-separate-encoding-from-decoding)
(#150) Across 18 inputs the sum of encode and decode took 1.0467 times plain Clang with ordinary static linking. LZ4 encode improved against R223 but decode took 1.0823 times as long.

[R295 Compare the starting and integrated compilers in the same trials](benchmarks/meaning/README.md#r295-compare-the-starting-and-integrated-compilers-in-the-same-trials)
(#150) Runtime fell from 1.0824 to 1.0506 times Clang across 36 comparisons at matching addresses. R292 took 0.9717 times R223 in direct pairs and improved 32 of 36 cells.

[R294 Measure frozen codec binaries on disjoint Silesia ranges](benchmarks/meaning/README.md#r294-measure-frozen-codec-binaries-on-disjoint-silesia-ranges)
(#150) On twelve unused ranges of known files the R292 runtime was 1.0575 times Clang at matching function addresses. Zstd took 1.0823 times Clang.

[R293 Compare integrated code with Clang at matching function addresses](benchmarks/meaning/README.md#r293-compare-integrated-code-with-clang-at-matching-function-addresses)
(#150) Across two releases, three codecs and six inputs the R292 runtime ratio was 1.0543 against Clang. Bitcode to ELF was 12.67 to 12.73 times faster. Function bodies occupied about 39% more bytes.

[R292 Select loop memory updates and share narrow count results](benchmarks/meaning/README.md#r292-select-loop-memory-updates-and-share-narrow-count-results)
(#150) The x64 backend can select indexed unary memory updates with --loop-updates. It retains disjoint frame facts through signed loads and reuses guarded count results under --bitstream. The combined build took 0.9936, 0.9899 and 1.0013 times control runtime for Zstd, LZ4 and zlib.

[R291 Discover low word arithmetic across destructive operands](benchmarks/meaning/README.md#r291-discover-low-word-arithmetic-across-destructive-operands)
(#150) Z3 found six x64 binary operations whose complete register results match projected LLVM arithmetic. The new 32-bit IMUL rule passed tied and distinct operand tests.

[R290 Measure interactions between address selection and reuse](benchmarks/meaning/README.md#r290-measure-interactions-between-address-selection-and-reuse)
(#150) Five combinations lowered matched Zstd time by 0.50% to 0.97%. The indexed updates helped PDF and sometimes hurt periodic data.

[R289 Test guard specialization with shared loop exits](benchmarks/meaning/README.md#r289-test-guard-specialization-with-shared-loop-exits)
(#150) Moving an invariant branch out of twelve Zstd loops increased executed stack traffic. The fastest duplicated layout took 1.0106 times the control runtime.

[R288 Rank ready instructions by peak live values and dependency stalls](benchmarks/meaning/README.md#r288-rank-ready-instructions-by-peak-live-values-and-dependency-stalls)
(#150) finds all eight schedules increase Zstd stack traffic despite accepting only lower scores with no higher estimated peak. The most favorable time ratio is 1.0021.

[R287 Discover six ways to share successively shifted values](benchmarks/meaning/README.md#r287-discover-six-ways-to-share-successively-shifted-values)
(#150) derives six dependency graphs with the same three-cycle sum. MiddleB reduces matched Zstd time by 1.28% relative to Control. Index alone saves 0.61%.

[R286 Schedule complete read-only regions by output and operand order](benchmarks/meaning/README.md#r286-schedule-complete-read-only-regions-by-output-and-operand-order)
(#150) tests twelve orders in 39 regions. Each raises matched Zstd time, by 0.46% to 2.70%. Forward saves 543,688 stack operands at the cost of 605,895 extra copies.

[R285 Preserve a frame slot across disjoint signed reads](benchmarks/meaning/README.md#r285-preserve-a-frame-slot-across-disjoint-signed-reads)
(#150) removes 240,870 stack operands and 1,926,752 executed instruction bytes from Zstd. The matched mean is 0.9999 times Control.

[R284 Derive updates for projected distances with a shared input](benchmarks/meaning/README.md#r284-derive-updates-for-projected-distances-with-a-shared-input)
(#150) proves four displacement updates from 72 candidate relations. Computing the first distance in 32 bits takes 0.9945 times the matched LZ4 control.

[R283 Compare memory destinations and backward coalescing across three codecs](benchmarks/meaning/README.md#r283-compare-memory-destinations-and-backward-coalescing-across-three-codecs)
(#150) measures a 1.65% Zstd improvement for indexed unary updates, including 5.23% on PDF. Zstd executes 2,628,411 fewer instructions. LZ4 and zlib means move by less than 0.4% each.

[R282 Repeat count and byte updates across twelve Silesia inputs](benchmarks/meaning/README.md#r282-repeat-count-and-byte-updates-across-twelve-silesia-inputs)
(#150) finds CountLow improves matched LZ4 time by 0.76%, down from 1.62% in R280. With natural placement the mean goes from 1.0424 to 1.0341 times Clang.

[R281 Compare early reads with conditional memory tests](benchmarks/meaning/README.md#r281-compare-early-reads-with-conditional-memory-tests)
(#150) finds that keeping the original Boolean operation costs 1.61% in Zstd. Putting the loaded data first saves 258,314 branches and 258,314 stack operands but takes 1.0006 times Control.

[R280 Cross count projection and composed addresses with byte updates](benchmarks/meaning/README.md#r280-cross-count-projection-and-composed-addresses-with-byte-updates)
(#150) measures a 1.62% reduction in LZ4 time at matching addresses when count projections and byte updates run together. This pair removes 443,466 executed instructions.

[R279 Cross loop allocation with argument and frame policies](benchmarks/meaning/README.md#r279-cross-loop-allocation-with-argument-and-frame-policies)
(#150) finds 21 successful local repairs but 1,459,094 more executed stack operands on Zstd. Repairs cost 1.68% in matched Zstd time and 1.38% with backward coalescing.

[R278 Compare peeling and pairing on seven block loops](benchmarks/meaning/README.md#r278-compare-peeling-and-pairing-on-seven-block-loops)
(#150) measures the cost of carrying results out of loops with several exits. Preparing the exits alone adds 1.52 million instructions and slows Zstd by 1.79%.

[R277 Combine private index and displacement operations](benchmarks/meaning/README.md#r277-combine-private-index-and-displacement-operations)
(#150) tests six address combinations. Combining a trailing displacement before a phi removes 97,837 executed LEAs and saves 0.76% on the matched LZ4 mean.

[R276 Derive byte stores and updates from x64 meanings](benchmarks/meaning/README.md#r276-derive-byte-stores-and-updates-from-x64-meanings)
(#150) adds three memory destination forms and a solver search for byte updates. All 186 query comparisons agree across five ports and the reference.

[R275 Measure byte memory updates within one block](benchmarks/meaning/README.md#r275-measure-byte-memory-updates-within-one-block)
(#150) cuts 368,766 LZ4 instructions by using the low byte of an existing register. The matched mean falls by 0.44%.

[R274 Check LZ4 block boundaries and trial byte updates](benchmarks/meaning/README.md#r274-check-lz4-block-boundaries-and-trial-byte-updates)
(#150) adds 272 LZ4 comparisons per object per input, including constrained destinations and continuation blocks. The timed input takes none of the 30 cross-block updates.

[R273 Rebuild addresses from live indices at pointer choices](benchmarks/meaning/README.md#r273-rebuild-addresses-from-live-indices-at-pointer-choices)
(#150) tests removing four address phis and sinking eight address computations. The best Zstd mean saves 0.09% at matched addresses.

[R272 Measure the compiler effect of keeping prefetch hints](benchmarks/meaning/README.md#r272-measure-the-compiler-effect-of-keeping-prefetch-hints)
(#150) finds no clear Zstd gain from keeping the data prefetch instructions. All 24 matched intervals include one.

[R271 Combine condition bytes after allocation](benchmarks/meaning/README.md#r271-combine-condition-bytes-after-allocation)
(#150) finds that capturing both condition bytes still slows Zstd. Testing the pointer first takes 2.01% longer across all sites and testing the data first takes 2.51% longer.

[R270 Combine paired pointer and data equalities before allocation](benchmarks/meaning/README.md#r270-combine-paired-pointer-and-data-equalities-before-allocation)
(#150) measures two ways to replace pairs of branches. Applying either to all eight sites slows Zstd by 1.33% to 3.31%.

[R269 Move a product and a shift across the loop backedge](benchmarks/meaning/README.md#r269-move-a-product-and-a-shift-across-the-loop-backedge)
(#150) tests six ways to carry a derived value. The best matched Zstd mean is 0.9996 times Control and the slowest is 1.0232.

[R268 Repeat narrow reads at a successor comparison](benchmarks/meaning/README.md#r268-repeat-narrow-reads-at-a-successor-comparison)
(#150) cuts 438,728 stack operands in the late read experiment. None of the 24 matched Zstd intervals excludes one.

[R267 Fold memory and narrow inputs into compound guards](benchmarks/meaning/README.md#r267-fold-memory-and-narrow-inputs-into-compound-guards)
(#150) adds thirteen memory operands and one low word view in a trial. Folding reads alone changes matched Zstd time by less than 0.1%.

[R266 Split guarded memory choices into control flow](benchmarks/meaning/README.md#r266-split-guarded-memory-choices-into-control-flow)
(#150) finds an 18.11% Zstd slowdown despite removing 1.61 million instructions. PDF takes 1.86 times as long when both guarded reads use branches.

[R265 Reverse a multiply to fold a read beside a large literal](benchmarks/meaning/README.md#r265-reverse-a-multiply-to-fold-a-read-beside-a-large-literal)
(#150) tests 443 multiply inputs from memory and 11 from spill slots. Folding both removes 210,417 executed LZ4 instructions without improving matched LZ4 time.

[R264 Change the physical roles of scratch registers](benchmarks/meaning/README.md#r264-change-the-physical-roles-of-scratch-registers)
(#150) checks temporary lifetimes with flexible scratch registers. Swapping input roles saves 365,534 stack operands but improves matched Zstd time by just 0.45%.

[R263 Profile the paired compiler on the newer release](benchmarks/meaning/README.md#r263-profile-the-paired-compiler-on-the-newer-release)
(#150) uses 495,767 native samples to locate the remaining gaps on the 1.6.0 module. Double-fast compression accounts for an estimated 3.25 percentage points and sequence encoding for 2.14.

[R262 Test four ways to branch on a live counter](benchmarks/meaning/README.md#r262-test-four-ways-to-branch-on-a-live-counter)
(#150) compares DEC and SUB on either side of another exit test. The best matched zlib mean is 0.9996 times Control.

[R261 Compare the paired loop compiler with Clang on both releases](benchmarks/meaning/README.md#r261-compare-the-paired-loop-compiler-with-clang-on-both-releases)
(#150) measures 1.057 times Clang execution across the two releases with pairing enabled. Bitcode to ELF compilation runs 12.83 to 13.11 times as fast as Clang.

[R260 Schedule the inputs of related variable shifts](benchmarks/meaning/README.md#r260-schedule-the-inputs-of-related-variable-shifts)
(#150) finds that moving shift counts early increases stack traffic by 2.89 million operands and slows Zstd by 1.74%. Delaying byte inputs has little effect.

[R259 Compare two, three and four loop visits](benchmarks/meaning/README.md#r259-compare-two-three-and-four-loop-visits)
(#150) finds two visits give the best matched mean of the three lengths. All three improve PDF and make little difference on the other five inputs.

[R258 Pair two loop visits while preserving early exits](benchmarks/meaning/README.md#r258-pair-two-loop-visits-while-preserving-early-exits)
(#150) adds an optional x64 two-iteration layout. On the Silesia prefixes it reduces matched LZ4 time by 2.30% and increases the xml time by 2.66%.

[R257 Repeat indexed low byte reads on twelve inputs](benchmarks/meaning/README.md#r257-repeat-indexed-low-byte-reads-on-twelve-inputs)
(#150) measures a 0.74% reduction in matched zlib time for a separate low byte address, about half the reduction in R253.

[R256 Schedule reads around a selected pointer](benchmarks/meaning/README.md#r256-schedule-reads-around-a-selected-pointer)
(#150) measures seven combinations of pointer and read scheduling. The fastest cuts matched Zstd time by 0.51% across six inputs.

[R255 Separate loop alignment from invariant residency](benchmarks/meaning/README.md#r255-separate-loop-alignment-from-invariant-residency)
(#150) finds a 0.51% reduction in matched zlib time for keeping a mask in RAX. Moving or dropping the header alignment does not strengthen it.

[R254 Repeat the two-iteration cycle on Silesia](benchmarks/meaning/README.md#r254-repeat-the-two-iteration-cycle-on-silesia)
(#150) measures 3.74% lower matched LZ4 time with adjacent copies on the Silesia center set. The largest change is a 24.6% reduction on x-ray.

[R253 Separate scaled addresses for two consumers of a table entry](benchmarks/meaning/README.md#r253-separate-scaled-addresses-for-two-consumers-of-a-table-entry)
(#150) finds 56 shared addresses with a high byte read followed by a low byte read. Giving the low byte its own address reduces the zlib mean by 1.49% in the first trial.

[R252 Discover exact-width reads with related shift counts](benchmarks/meaning/README.md#r252-discover-exact-width-reads-with-related-shift-counts)
(#150) adds the x64 word read with zero extension and finds 16 proved ways to combine reads feeding a shifted accumulator. Neither placement improves measured zlib time.

[R251 Cross carried computations with loop grouping](benchmarks/meaning/README.md#r251-cross-carried-computations-with-loop-grouping)
(#150) repeats the R247 placement on 12 unseen Silesia suffixes. Adding it to R245 saves about 1% in direct matched pairs but raises natural time.

[R250 Duplicate a short loop cycle while retaining both exits](benchmarks/meaning/README.md#r250-duplicate-a-short-loop-cycle-while-retaining-both-exits)
(#150) tests executing two iterations per backedge without speculating memory. The fastest order reduces matched LZ4 time by 2.66%, mostly on PDF.

[R249 Check matched execution on unseen Silesia prefixes](benchmarks/meaning/README.md#r249-check-matched-execution-on-unseen-silesia-prefixes)
(#150) measures LZ4 at 1.079, zlib at 1.045 and Zstd at 1.072 times Clang on 12 new 256 KiB samples.

[R248 Measure the integrated compiler at matched addresses](benchmarks/meaning/README.md#r248-measure-the-integrated-compiler-at-matched-addresses)
(#150) puts the three codec means between 1.045 and 1.085 times Clang. Building the two modules takes about one thirteenth of Clang backend time.

[R247 Carry an intermediate from a load across a backedge](benchmarks/meaning/README.md#r247-carry-an-intermediate-from-a-load-across-a-backedge)
(#150) tests six ways to place the operations after a carried load. Computing the full two-operation chain at the end of the header saves 1.12% on the matched LZ4 mean.

[R246 Test the carried address on twelve Silesia files](benchmarks/meaning/README.md#r246-test-the-carried-address-on-twelve-silesia-files)
(#150) measures the R239 zlib change on a second input set. Matched time falls by 2.28%. Eleven of twelve individual intervals favor carrying the address.

[R245 Group conditional loop paths in the x64 chain layout](benchmarks/meaning/README.md#r245-group-conditional-loop-paths-in-the-x64-chain-layout)
(#150) reduces LZ4 time by 2.6% in the Silesia repeat. The chain layout now keeps three-block loops together when the two paths have no explicit branch weights.

[R244 Schedule table reads and bit merges together](benchmarks/meaning/README.md#r244-schedule-table-reads-and-bit-merges-together)
(#150) tests delaying table reads and moving bit merges forward. The combined schedule cuts 361,264 stack operands but adds 482,996 register copies.

[R243 Change the order of equally scaled address inputs](benchmarks/meaning/README.md#r243-change-the-order-of-equally-scaled-address-inputs)
(#150) removes 241,296 executed instructions by adding indices before scaling. Matched Zstd time stays within 0.2% of control for every policy on the six-input mean.

[R242 Skip unused register-only CPU queries](benchmarks/meaning/README.md#r242-skip-unused-register-only-cpu-queries)
(#150) removes an unused x64 CPUID from each of six functions and cuts Zstd time by 1.37% on this VM at matched addresses.

[R241 Reserve a register on a short loop cycle](benchmarks/meaning/README.md#r241-reserve-a-register-on-a-short-loop-cycle)
(#150) tests holding an invariant in RAX across a header and latch. Removing 7.13 million stack operands costs 10.37 million additional instructions in the measured zlib workload.

[R240 Repeat the loop layout comparison across Silesia](benchmarks/meaning/README.md#r240-repeat-the-loop-layout-comparison-across-silesia)
(#150) finds 2.7% lower LZ4 time with Header and 3.1% with Side across 12 fresh Silesia inputs.

[R239 Carry an invariant base plus changing offset through loop joins](benchmarks/meaning/README.md#r239-carry-an-invariant-base-plus-changing-offset-through-loop-joins)
(#150) reduces matched zlib time by 1.5% in a repeat trial. The x64 loop emitter now carries the address when both loop spills and bitstream selection are enabled.

[R238 Sample native time at matching function addresses](benchmarks/meaning/README.md#r238-sample-native-time-at-matching-function-addresses)
(#150) profiles Linux x86-64 codec execution at the four R225 placements. The 430,067 samples separate functions that spend extra time from those that simply execute more instructions.

[R237 Project word operations through register boundaries](benchmarks/meaning/README.md#r237-project-word-operations-through-register-boundaries)
(#150) uses the x64 and LLVM meanings to identify full-register results that need neither input normalization nor a separate output truncation.

[R236 Move padding off backedges and repeat branch shortening](benchmarks/meaning/README.md#r236-move-padding-off-backedges-and-repeat-branch-shortening)
(#150) separates the effects of moving loop alignment and shortening branches after nearby branches shrink.

[R235 Place conditional loop paths as a unit](benchmarks/meaning/README.md#r235-place-conditional-loop-paths-as-a-unit)
(#150) tests four block orders in a loop with an optional side path. Two reduce the geometric mean time for LZ4 by about 1.8%. The effect varies by input.

[R234 Compare pointer and constant residency in RAX](benchmarks/meaning/README.md#r234-compare-pointer-and-constant-residency-in-rax)
(#150) tests two competing uses for the spare accumulator in x64 loops. Removing materializations and reloads from the LZ4 path gave little improvement at matched function addresses.

[R233 Delay residual addresses in loop-carried views](benchmarks/meaning/README.md#r233-delay-residual-addresses-in-loop-carried-views)
(#150) moves both remaining address calculations off a frequent loop path. This reduces matched zlib time by 1.3% on the six-input mean.

[R232 Check free scratch registers in the final code](benchmarks/meaning/README.md#r232-check-free-scratch-registers-in-the-final-code)
(#150) looks for scratch registers unused throughout a closed loop in the final executable. One LZ4 loop contains two frequent reads of a single stack slot and a repeated wide immediate.

[R231 Carry partial computations across unchanged recurrence arms](benchmarks/meaning/README.md#r231-carry-partial-computations-across-unchanged-recurrence-arms)
(#150) compares four ways to carry a derived value through control flow. Two improve zlib on Source, but none gives a consistent advantage across all six inputs.

[R230 Repeat memory updates on the current compiler](benchmarks/meaning/README.md#r230-repeat-memory-updates-on-the-current-compiler)
(#150) compares two ways of emitting the R151 memory forms. Folding the two-use address reduces Zstd time on PDF, with little change in the other codecs.

[R229 Attribute dynamic work to functions across three codecs](benchmarks/meaning/README.md#r229-attribute-dynamic-work-to-functions-across-three-codecs)
(#150) adds a streaming QEMU comparison for two codec objects. It counts executed x64 instructions by symbol, verifies round trips and requires equal compressed bytes.

[R228 Measure direct counts under matched feature contracts](benchmarks/meaning/README.md#r228-measure-direct-counts-under-matched-feature-contracts)
(#150) compares the R227 count selector with R223 on linked inputs explicitly enabling all three count features. It reports both compiler time and native runtime.

[R227 Emit register count forms under explicit feature contracts](benchmarks/meaning/README.md#r227-emit-register-count-forms-under-explicit-feature-contracts)
(#150) selects the R226 forms in x64 bitstream mode and checks the target contract separately in each function. Both compiler builds produced identical natural objects.

[R226 Discover feature gated direct count forms](benchmarks/meaning/README.md#r226-discover-feature-gated-direct-count-forms)
(#150) derives five total count implementations from x64 meanings. It checks the encodings of all 256 register pairs for each form, including high and identical registers.

[R225 Establish the matched baseline for the parity run](benchmarks/meaning/README.md#r225-establish-the-matched-baseline-for-the-parity-run)
(#150) rechecks R223 and Clang 23 with function entry addresses matched across compilers for two Zstd versions and six inputs.

[R224 Measure dependencies on overwritten registers](benchmarks/meaning/README.md#r224-measure-dependencies-on-overwritten-registers)
(#150) finds 15 x86 register forms whose output is independent of the old destination on the tested domain. Two bit scans still carry a strong timing dependency on this host.

[R223 Summarize the native codec comparison](benchmarks/meaning/README.md#r223-summarize-the-native-codec-comparison)
(#150) records a 15.6% reduction in native Zstd time and 13.2% fewer function bytes versus R130. The integrated compiler took 0.9904 times the baseline compile time over 512 pairs.

[R222 Reproduce the original baseline at every placement](benchmarks/meaning/README.md#r222-reproduce-the-original-baseline-at-every-placement)
(#150) rebuilds the placement compiler from the R130 source archive. The natural object and all four matched baseline objects agree byte for byte.

[R221 Isolate an old destination dependency in bit scans](benchmarks/meaning/README.md#r221-isolate-an-old-destination-dependency-in-bit-scans)
(#150) checks the extra dependency introduced when scan projection changes register assignment. Matched relocatable objects differ only at the three bytes before each selected scan.

[R220 Separate compression and decompression by level](benchmarks/meaning/README.md#r220-separate-compression-and-decompression-by-level)
(#150) compares R216 and R130 on native Zstd compression and decompression with matched function entry addresses.

[R219 Repeat compilation with the integrated executable](benchmarks/meaning/README.md#r219-repeat-compilation-with-the-integrated-executable)
(#150) checks the integrated R216 tool against the R130 compiler in a two-way paired run, including object emission.

[R218 Compare the combined selector to Clang across releases](benchmarks/meaning/README.md#r218-compare-the-combined-selector-to-clang-across-releases)
(#150) matches function entry addresses against Clang 23 for Zstd 1.5.7 and 1.6.0 with BMI2 enabled during C compilation.

[R217 Measure the combined selector against both releases](benchmarks/meaning/README.md#r217-measure-the-combined-selector-against-both-releases)
(#150) compares R216 with R207 and the original R130 compiler on the same bitcode, feature set, inputs and entry placements.

[R216 Combine optional SIMD regions with bitstream selection](benchmarks/meaning/README.md#r216-combine-optional-simd-regions-with-bitstream-selection)
(#150) tests the existing SIMD selectors together with R207. Function bodies shrink 9.3% on the original fixture. Both SQLite checks and 7,500 cross-level Zstd comparisons passed.

[R215 Stress scan results and flag lifetimes in generated loops](benchmarks/meaning/README.md#r215-stress-scan-results-and-flag-lifetimes-in-generated-loops)
(#150) checks 6,291,456 native loop executions across four compiler configurations. Generated tests exercise XOR flag reuse as well as AND and OR.

[R214 Reuse flag outputs in compound branches](benchmarks/meaning/README.md#r214-reuse-flag-outputs-in-compound-branches)
(#150) extends the R213 experiment to logical tests in branch chains and to addressing with folded indices. The combined level 9 trace runs 8.9% fewer instructions than R207.

[R213 Project scan results and carry live condition flags](benchmarks/meaning/README.md#r213-project-scan-results-and-carry-live-condition-flags)
(#150) checks scalar scan width and logic outputs from Fiat meanings, then tests their interaction with loop padding on the R212 inputs.

[R212 Trace the change in compression strategy](benchmarks/meaning/README.md#r212-trace-the-change-in-compression-strategy)
(#150) attributes 76% of the level 9 instruction gap on source data to a row search. In this loop, the compiler also executes alignment padding on a frequently taken backedge.

[R211 Measure native performance on three other releases](benchmarks/meaning/README.md#r211-measure-native-performance-on-three-other-releases)
(#150) tests whether the Zstd result transfers to upstream versions 1.4.8, 1.5.4 and 1.6.0 without changing the compiler.

[R210 Check three other Zstd releases](benchmarks/meaning/README.md#r210-check-three-other-zstd-releases)
(#150) checks 13,500 frames from the candidate across Zstd 1.4.8, 1.5.4 and 1.6.0. The candidate compiled every module in the three feature configurations.

[R209 Exercise register reservations after scalar optimization](benchmarks/meaning/README.md#r209-exercise-register-reservations-after-scalar-optimization)
(#150) checks 7,077,888 loop executions under three LLVM scalar optimization configurations and two Fiat option sets. All return values and buffers matched Clang.

[R208 Repeat on the baseline x86 feature set](benchmarks/meaning/README.md#r208-repeat-on-the-baseline-x86-feature-set)
(#150) measures the R207 changes on the unmodified R126 x86-64 module without BMI2. This isolates improvements available without the newer shift and extraction instructions.

[R207 Sequence floating point and wide comparison lowering](benchmarks/meaning/README.md#r207-sequence-floating-point-and-wide-comparison-lowering)
(#150) fixes further host-dependent construction order and checks byte-for-byte compiler agreement on both SQLite modules, the R130 fixture and four independently built codec inputs.

[R206 Repeat the integrated compiler comparison](benchmarks/meaning/README.md#r206-repeat-the-integrated-compiler-comparison)
(#150) compares the full R205 object to R130, R154 and R199 across six native codec inputs and 160 rounds of compilation.

[R205 Make vector fallback construction order explicit](benchmarks/meaning/README.md#r205-make-vector-fallback-construction-order-explicit)
(#150) finds two host-dependent orders in vector scalarization. Explicitly sequencing the operations makes optimized GCC and Clang agree on all four directly targeted codec inputs.

[R204 Match Clang and Fiat function entry addresses](benchmarks/meaning/README.md#r204-match-clang-and-fiat-function-entry-addresses)
(#150) adds an x86-64 benchmark that checks the exact linked address and size of every function for both compilers. It compares native performance on directly targeted BMI2 bitcode.

[R203 Return flat pointer pairs and expand larger lane masks](benchmarks/meaning/README.md#r203-return-flat-pointer-pairs-and-expand-larger-lane-masks)
(#150) supports x86-64 pointer and length results plus scalar fallback for up to 64 fixed lanes. All four directly targeted Zstd builds passed 6,000 frame checks in total.

[R202 Select explicit BMI2 low field intrinsics](benchmarks/meaning/README.md#r202-select-explicit-bmi2-low-field-intrinsics)
(#150) supports LLVM's two x86 BZHI intrinsics using the register forms selected from Fiat meanings. It checks all eight count bits including counts beyond the lane width.

[R201 Combine SIMD grouping and register allocation](benchmarks/meaning/README.md#r201-combine-simd-grouping-and-register-allocation)
(#150) tests the interaction of the earlier SIMD options with the bitstream selector and R199 register choices. It measures whether fewer executed instructions translate into whole-codec gains.

[R200 Discover word operations that tolerate unnormalized inputs](benchmarks/meaning/README.md#r200-discover-word-operations-that-tolerate-unnormalized-inputs)
(#150) projects LLVM and x86 meanings to find consumers that can accept a low word without an explicit preceding truncation. It distinguishes complete register results from low-word results.

[R199 Allocate the operands of an inline pointer choice](benchmarks/meaning/README.md#r199-allocate-the-operands-of-an-inline-pointer-choice)
(#150) uses the register choices of R191 in the existing x86 pointer selection template and tests ties, constants, aliases and unsupported assembly contracts.

[R198 Reconstruct address phis from invariant components](benchmarks/meaning/README.md#r198-reconstruct-address-phis-from-invariant-components)
(#150) checks relations between two incoming edges for 52 combinations of a projection and an operation. Rebuilding six addresses in loops increased the executed instruction count.

[R197 Check indexed memory updates with flexible pointer selection](benchmarks/meaning/README.md#r197-check-indexed-memory-updates-with-flexible-pointer-selection)
(#150) repeats the R189 memory experiment on the R192 allocator. It compares native timings with guest counts and checks 3,000 additional compressed streams.

[R196 Compare compression strategies at fixed input](benchmarks/meaning/README.md#r196-compare-compression-strategies-at-fixed-input)
(#150) adds a Zstd level option to the codec driver and measures the R192 changes on four compression levels of the same source sample.

[R195 Cross check compression levels and block boundaries](benchmarks/meaning/README.md#r195-cross-check-compression-levels-and-block-boundaries)
(#150) adds a native Zstd differential driver covering 25 levels and ten sizes per input. Five Fiat variants agree with Clang on 7,500 compressed streams and decompressions.

[R194 Measure register barriers for inline alignment](benchmarks/meaning/README.md#r194-measure-register-barriers-for-inline-alignment)
(#150) checks which other accepted inline assembly templates have no GPR writes and whether treating them as transparent to allocation reduces executed work.

[R193 Check final scratch register reservations](benchmarks/meaning/README.md#r193-check-final-scratch-register-reservations)
(#150) integrates the R190 allocation and tests it alongside chain ordering, guard splitting and delayed reads. It records 2,788 physical ranges in 24 object comparisons.

[R192 Combine register choices with temporary ranges](benchmarks/meaning/README.md#r192-combine-register-choices-with-temporary-ranges)
(#150) tests the interaction of register-only pointer selection, temporary register reservations and bitstream word results on four inputs.

[R191 Identify the exact outputs of an inline register choice](benchmarks/meaning/README.md#r191-identify-the-exact-outputs-of-an-inline-register-choice)
(#150) separates the effects of call barriers and fixed register assignment for one supported inline assembly operation. Removing both cuts 437,557 executed instructions on source.

[R190 Measure temporary registers and word writes together](benchmarks/meaning/README.md#r190-measure-temporary-registers-and-word-writes-together)
(#150) compares a clean combined build to both earlier compilers on six inputs and checks the resulting objects against the measurement builds.

[R189 Repeat memory updates on a histogram heavy input](benchmarks/meaning/README.md#r189-repeat-memory-updates-on-a-histogram-heavy-input)
(#150) checks whether unary memory operations that removed little time on source become useful on an input with more histogram work.

[R188 Compare instruction gaps across six inputs](benchmarks/meaning/README.md#r188-compare-instruction-gaps-across-six-inputs)
(#150) checks how the distribution of executed work changes with the input and identifies the largest remaining gaps after the width and temporary register experiments.

[R187 Split scaled address computations by consumer block](benchmarks/meaning/README.md#r187-split-scaled-address-computations-by-consumer-block)
(#150) tests whether rematerializing a pure address at distant uses shortens the decoder's dependence cycle enough to offset higher stack traffic.

[R186 Locate split record reads after scheduling](benchmarks/meaning/README.md#r186-locate-split-record-reads-after-scheduling)
(#150) traces field consumers through private load motion to explain why longer same-block folding missed the decoder.

[R185 Vary the distance for grouped address folding](benchmarks/meaning/README.md#r185-vary-the-distance-for-grouped-address-folding)
(#150) measures the effect of extending same-block address folding to forty instructions.

[R184 Stress narrow memory operations under pressure](benchmarks/meaning/README.md#r184-stress-narrow-memory-operations-under-pressure)
(#150) extends the bitstream differential generator to challenge temporary registers with unaligned narrow accesses, irregular strides, immediate arithmetic and fixed shifts.

[R183 Price clean temporary register implementations](benchmarks/meaning/README.md#r183-price-clean-temporary-register-implementations)
(#150) times two independent release builds of the R180 policies and verifies the complete object on every trial.

[R182 Combine word results and temporary registers](benchmarks/meaning/README.md#r182-combine-word-results-and-temporary-registers)
(#150) measures how R179's inferred widths and R155's word results interact with R180 temporary register allocation.

[R181 Audit physical temporary lifetimes](benchmarks/meaning/README.md#r181-audit-physical-temporary-lifetimes)
(#150) checks 44,878 temporary ranges against final x86-64 instruction boundaries and compares over three million native executions with Clang.

[R180 Tighten temporary register reservations](benchmarks/meaning/README.md#r180-tighten-temporary-register-reservations)
(#150) repeats the R169 temporary register experiment with stricter scratch checks, separating result, base and right operand registers.

[R179 Certify the tightest unsigned width buckets](benchmarks/meaning/README.md#r179-certify-the-tightest-unsigned-width-buckets)
(#150) adds an exact mode to the offline R162 search. It certifies 2,820 transfers, tightens 12 multiplication bounds and leaves the codec and SQLite objects unchanged.

[R178 Swap five functions across five inputs](benchmarks/meaning/README.md#r178-swap-five-functions-across-five-inputs)
(#150) extends the fixed-address comparison to the R154 option sequence and three additional inputs. The match finder and sequence encoder show the strongest repeatable substitution effects.

[R177 Follow feedback paths through outer loops](benchmarks/meaning/README.md#r177-follow-feedback-paths-through-outer-loops)
(#150) extends R176 across nested loops and tests whether faster modeled recurrences improve the entire round trip.

[R176 Price scalar feedback paths at allocation](benchmarks/meaning/README.md#r176-price-scalar-feedback-paths-at-allocation)
(#150) tests how much priority to give values on loop-carried dependency paths inferred from the SSA graph and generated operation costs.

[R175 Follow dependence cycles through stack slots](benchmarks/meaning/README.md#r175-follow-dependence-cycles-through-stack-slots)
(#150) adds a path recurrence diagnostic with per-input latency, byte-level stack dependencies and a witness for the maximum modeled cycle mean. The decoder has two stack transfers on its longest modeled cycle.

[R174 Split live values at block entries](benchmarks/meaning/README.md#r174-split-live-values-at-block-entries)
(#150) tests whether giving an input a fresh home at a loop block boundary reduces pressure enough to pay for the incoming copies.

[R173 Discover operand regroupings for shorter live ranges](benchmarks/meaning/README.md#r173-discover-operand-regroupings-for-shorter-live-ranges)
(#150) adds an offline search for equal or cheaper pairs of connected operations. It finds 26 regroupings and checks both word and full-width results.

[R172 Repeat width inference and word selection](benchmarks/meaning/README.md#r172-repeat-width-inference-and-word-selection)
(#150) repeats R162 Short and Word on three inputs with the original object and placement controls. The measurements isolate the combined width change from scheduling and memory updates.

[R171 Separate compilation costs from execution time](benchmarks/meaning/README.md#r171-separate-compilation-costs-from-execution-time)
(#150) profiles the frozen compiler by stage and tests reusing folding decisions during live-range construction. The matched compiler comparison checks every object byte for byte.

[R170 Stress temporary registers in bitstream loops](benchmarks/meaning/README.md#r170-stress-temporary-registers-in-bitstream-loops)
(#150) adds a defined BMI2 loop generator and tests the R169 scratch assignments on 12,288 functions with simultaneous register and memory outputs.

[R169 Assign short local ranges to temporary registers](benchmarks/meaning/README.md#r169-assign-short-local-ranges-to-temporary-registers)
(#150) tests three temporary register roles independently and together inside loops. Combining all three removes over 400,000 executed instructions on the source sample.

[R168 Combine the independent loop experiments](benchmarks/meaning/README.md#r168-combine-the-independent-loop-experiments)
(#150) compares memory updates, width inference, instruction ordering, group reassignment and edge layout in one emitter against R154. The lowest guest count removes 661,322 instructions from a source round trip.

[R167 Model frequently executed paths](benchmarks/meaning/README.md#r167-model-frequently-executed-paths)
(#150) extracts repeated paths from executed translations and compares their modeled issue pressure with llvm-mca.

[R166 Hold out three binary inputs](benchmarks/meaning/README.md#r166-hold-out-three-binary-inputs)
(#150) extends the frozen R154 versus R130 comparison to data from a TeX document, x86 machine code and a PDF. All three codecs must reproduce the reference streams on every placement.

[R165 Schedule load chains within a loop](benchmarks/meaning/README.md#r165-schedule-load-chains-within-a-loop)
(#150) compares four ways to schedule independent reads and their consumers against R154 on two inputs. The simplest traversal removed 17.5% of the encoder's stack references but increased executed instructions.

[R164 Reassign multiple neighbors for one register](benchmarks/meaning/README.md#r164-reassign-multiple-neighbors-for-one-register)
(#150) compares post-allocation reassignment of single and multiple intervals to keep a loop value in a register.

[R163 Follow spill slots through branches](benchmarks/meaning/README.md#r163-follow-spill-slots-through-branches)
(#150) counts single-read spill slots and their distance across QEMU translations with the new `codec_spills.py --lifetimes` diagnostic.

[R162 Infer register width bounds from meanings](benchmarks/meaning/README.md#r162-infer-register-width-bounds-from-meanings)
(#150) derives 2,820 abstract transfer entries for i64 expressions and tests sharing a physical home across truncations, selectors and join points.

[R161 Derive shared literal count expressions](benchmarks/meaning/README.md#r161-derive-shared-literal-count-expressions)
(#150) uses the projected count widths from bitstream selection to prove 565 replacements for two-operation count expressions.

[R160 Keep short circuit paths adjacent](benchmarks/meaning/README.md#r160-keep-short-circuit-paths-adjacent)
(#150) tests whether placing the two branches of a split guard together reduces taken jumps and measures native time separately.

[R159 Repeat the release comparison by placement](benchmarks/meaning/README.md#r159-repeat-the-release-comparison-by-placement)
(#150) checks the R154 allocator against R130 on three inputs, reports uncertainty per placement and adds 512 new differential seeds.

[R158 Price register residency with generated operation costs](benchmarks/meaning/README.md#r158-price-register-residency-with-generated-operation-costs)
(#150) compares the R154 event counts with explicit prices for spill writes, address uses and bitstream operations.

[R157 Combine spill priorities and register forwarding](benchmarks/meaning/README.md#r157-combine-spill-priorities-and-register-forwarding)
(#150) checks whether the R153, R155 and R156 experiments reinforce the allocator change in R154.

[R156 Reuse stack copies across machine instructions](benchmarks/meaning/README.md#r156-reuse-stack-copies-across-machine-instructions)
(#150) measures exact-register reload reuse, forwarding from other registers and redundant stores against the fixed R148 control.

[R155 Check the whole result of word bit operations](benchmarks/meaning/README.md#r155-check-the-whole-result-of-word-bit-operations)
(#150) verifies zero high halves for BMI2 word results with SMT and wider differential outputs. Skipping extension saved 2,115 bytes but gave no clear runtime gain.

[R154 Reprice spilled definitions and address dependencies](benchmarks/meaning/README.md#r154-reprice-spilled-definitions-and-address-dependencies)
(#150) tests register allocation policies for long loop values against the R148 checkpoint.

[R153 Verify both orientations of a register select](benchmarks/meaning/README.md#r153-verify-both-orientations-of-a-register-select)
(#150) checks both select orientations for ten comparison predicates. Giving pointer selects the same treatment as integer selects removed 105,904 executed instructions from the sequence encoder.

[R152 Repeat the checkpoint on three inputs](benchmarks/meaning/README.md#r152-repeat-the-checkpoint-on-three-inputs)
(#150) adds paired compile timings and differential tests for generated loops. The longer R148 runs confirm the periodic win. More work remains on source.

[R151 Discover unary memory updates](benchmarks/meaning/README.md#r151-discover-unary-memory-updates)
(#150) checks 24 memory effects with SMT and 32,768 native examples. A shorter histogram loop did not translate into a consistent whole-codec improvement.

[R150 Reprice branches after allocation](benchmarks/meaning/README.md#r150-reprice-branches-after-allocation)
(#150) tests layout and speculative copies after allocation. No variant gave a clear Zstd gain across both inputs.

[R149 Recheck encoder and decoder headroom after block chaining](benchmarks/meaning/README.md#r149-recheck-encoder-and-decoder-headroom-after-block-chaining)
(#150) adds a chained control to the codec swap harness. Replacing the sequence encoder alone cut total time 8–9% on periodic data and 4–6% on source in the split build.

[R148 Share loop spill slots and keep early reads in registers](benchmarks/meaning/README.md#r148-share-loop-spill-slots-and-keep-early-reads-in-registers)
(#150) adds optional x86-64 loop spill handling. Zstd took 0.859× R130 on periodic data and 0.916× on source. Paired compilation took 1.037×.

[R147 Coalesce spill slots at joins](benchmarks/meaning/README.md#r147-coalesce-spill-slots-at-joins)
(#150) tested shared stack homes for loop-carried values.
The joint prototype removed 337,934 instructions on source.

[R146 Retain early consumers of shared bases](benchmarks/meaning/README.md#r146-retain-early-consumers-of-shared-bases)
(#150) compares two ways to avoid dependent reloads. A
short second home removed 208,110 source instructions while leaving
later uses in their original stack slots.

[R145 Chain loop blocks by edge weight](benchmarks/meaning/README.md#r145-chain-loop-blocks-by-edge-weight)
(#150) adds x86-64 `--chain-blocks`. Matched native Zstd
time fell 12.5% on periodic data and 7.5% on source versus R130.
`vector_trace.py --hot-pc` reports the executed footprint.

[R144 Account for allocated scale operands](benchmarks/meaning/README.md#r144-account-for-allocated-scale-operands)
(#150) recovered 353,200 instructions on the source
round trip by combining two local changes to spill handling.

[R143 Borrow RSI for short live ranges](benchmarks/meaning/README.md#r143-borrow-rsi-for-short-live-ranges)
(#150) tested three points at which to borrow RSI in loops.
Early assignments displaced useful register homes. Late
assignments rarely covered hot values.

[R142 Track reloads by register](benchmarks/meaning/README.md#r142-track-reloads-by-register)
(#150) removed 188,633 executed instructions in a local
prototype. The paired timings leave the benefit uncertain.

[R141 scratch register opportunities](benchmarks/meaning/README.md#r141-scratch-register-opportunities)
(#150) found 355,429 potentially redundant same-register reloads
on source. The sequence encoder and decoder frequently leave RSI
untouched between spill accesses.

[R140 shift counts](benchmarks/meaning/README.md#r140-project-shift-counts)
(#150) derives count widths and unary producers from Fiat meanings.
The opt-in BMI2 pass removed 109,868 source Zstd instructions.
Its incremental runtime effect was within measurement variation.

[R139 packed reads](benchmarks/meaning/README.md#r139-packed-record-reads)
(#150) checks 58 exact byte layouts against x64 load and store
meanings. Neither representation improved both inputs reliably.
The compiler remains at R138.

[R138 field operands](benchmarks/meaning/README.md#r138-match-both-field-operands)
(#150) recognizes low masks on either side of AND. The R138 options
measured 0.904× and 0.948× R130 on the two Zstd inputs in the repeat.
The source gap remains.

[R137 block schedules](benchmarks/meaning/README.md#r137-delay-work-inside-a-block)
(#150) reduced encoder stack references by 12.8% on source text.
Runtime stayed within measurement variation. Both schedules remain
in the placement harness.

[R136 split guards](benchmarks/meaning/README.md#r136-split-guards)
(#150) derives short-circuit branches from Boolean meanings and x64
costs. The optional pass saved 582 thousand executed instructions on
the source input over R134. The sequence encoder remains a priority.

[R135 codec function swaps](benchmarks/meaning/README.md#r135-codec-function-swaps)
(#150) isolated the match finder and sequence encoder as the largest
compression opportunities on two inputs. The harness compares both
directions of substitution at fixed addresses.

[R134 delayed reads](benchmarks/meaning/README.md#r134-delayed-reads)
(#150) moves ordinary reads through private writes after checking
all paths. On repeat it saved 5.8–7.6% on periodic data and 1.4–3.3%
on source across controlled placements. It remains [opt-in](docs/LLVM.md#delay-reads-across-private-writes).

[R133 private fields](benchmarks/meaning/README.md#r133-unread-private-fields)
(#150) removes stores to unread bytes of private stack objects with
[an x86-64 option](docs/LLVM.md#eliminate-unread-private-fields).
It saved 107,737 instructions on a Zstd round trip. Native timing
still depends on placement and input.

[R132 backedge reservations](benchmarks/meaning/README.md#r132-backedge-reservations-on-two-inputs)
(#150) adds file input and corrects split Zstd timings. The allocation
gain on periodic data disappeared on compiler source.

[R131 spill attribution](benchmarks/meaning/README.md#r131-decoder-spill-attribution)
(#150) identified 798,692 decoder spill accesses. Prioritizing loop
temporaries removed 16% of them but the repeat saved only 1.5–5.6%
on whole Zstd at controlled placements. The default stays unchanged.

[R130 bitstream regions](benchmarks/meaning/README.md#r130-bitstream-regions)
(#150) selects eight x86-64 BMI2 forms offline. The
[opt-in pass](docs/LLVM.md#select-bmi2-bitstream-operations)
reduced native Zstd time by 3.4–5.8% across placements. Baseline
x86-64 codec output matched R129 byte for byte.

[R129 executed vector coverage](benchmarks/meaning/README.md#r129-executed-vector-coverage)
(#150) adds 63 SSE2 schedules and x86-64 leading-zero scans. The
default scan path reduced Zstd round-trip time by 14–19% across
controlled placements. [Vector grouping](docs/LLVM.md#select-x86-64-vector-blocks-and-bit-scans)
remains opt-in.

[R128 saturating arithmetic](benchmarks/meaning/README.md#r128-saturating-arithmetic)
(#150) adds eight SSE2 lane meanings and modeled costs. The direct
selector covers 150 operation and width matches across SSE2, AVX2
and NEON. With `--simd-regions`, the 16-bit subtraction plan now
uses one instruction per output. The 32-bit plan retains R127's
synthesized arithmetic.

[R127 SSE2 regions](docs/LLVM.md#select-sse2-subtraction-regions)
(#150) allocates shared vector expressions offline. Six regions
matched in LZ4 and zlib. The [placement runs](benchmarks/meaning/README.md#r127-sse2-subtraction-regions)
show faster zlib round trips on 256 KiB inputs. The
option remains experimental.

[R126 fixed integer vectors](docs/LLVM.md#select-fixed-integer-vectors)
(#150) adds 142 packed operation and width matches, scalar expansion
and 164 modeled SSE and NEON costs. All 38 vectorized codec modules
compiled. The [measurements](benchmarks/meaning/README.md#r126-fixed-integer-vectors)
show no direct arithmetic matches in those codecs. Packed copies
remain opt-in.

[R125 paired iterations](benchmarks/meaning/README.md#r125-paired-iterations-across-placements)
(#150) finds 16 conditional exits from x64 meanings and costs. The
scan speedup depended on placement. Pairing stays in the benchmark.

[R124 placement controls](benchmarks/meaning/README.md#r124-function-placement-controls)
(#150) match linked function addresses across x86-64 builds. Moving
one LZ4 function affected runtime. SQLite showed no reliable gain.
The ordinary compiler excludes the placement hook.

[R123 argument homes and early returns](docs/LLVM.md#delay-frame-setup-on-early-returns)
(#150) adds three x86-64 controls and the combined `--joint=abi`.
[SQLite measurements](benchmarks/meaning/README.md#r123-argument-homes-and-early-returns)
showed fewer instructions and no native speedup. The modes remain opt-in.

[R122 SQLite group swaps](benchmarks/meaning/README.md#r122-sqlite-call-graph-swaps)
(#150) compares all 1,479 remaining functions in eight groups. The
largest instruction excess was in a group containing index lookup
and integer record comparison. The timings showed no single dominant
group. This is an offline diagnostic.

[R121 executed interpreter regions](benchmarks/meaning/README.md#r121-executed-interpreter-regions)
(#150) compares 17 Fiat modes on SQLite. Picking the cheapest one
for every dispatch visit could remove 1.17% of interpreter instructions
with free transitions. This offline experiment leaves emission unchanged.

[R120 incremental allocation](docs/LLVM.md#repair-short-loop-intervals)
(#150) adds x86-64 `--joint=hot` and a spill-only control.
[SQLite traces](benchmarks/meaning/README.md#r120-incremental-loop-allocation)
showed fewer register copies but unchanged stack traffic in ten
functions. Both options remain experimental.

[R119 allocation replay](docs/LLVM.md#check-loop-plans-against-allocation)
(#150) adds `--joint=priced` and `--joint=budget` on x86-64.
The [native comparison](benchmarks/meaning/README.md#r119-allocation-replay)
recovered R118's excess stack traffic in ten SQLite functions with
full replay. Both experiments remain opt-in.

[R118 multi-block loop planning](docs/LLVM.md#plan-across-multi-block-loop-edges)
(#150) is available with `--joint=paths` on x86-64. The
[SQLite trial](benchmarks/meaning/README.md#r118-multi-block-loops)
reached 10.693% of executed instructions by block, with more stack
accesses in the ten profiled functions.

[R117 whole-loop planning](docs/LLVM.md#plan-instruction-forms-registers-and-loop-order-together)
(#150) is available with `--joint=loops` for bounded x86-64
single-block loops. [Native measurements](benchmarks/meaning/README.md#r117-whole-loop-plans)
found that selected blocks accounted for 0.388% of SQLite instructions.

[R116 dependency paths](docs/LLVM.md#compare-dependency-paths-after-allocation)
(#150) adds `--timed-values` on x86-64. It reconstructs private
reloads from surviving register expressions. The
[measurements](benchmarks/meaning/README.md#r116-dependency-paths)
showed little change over R115.

[R115 block value numbering](docs/LLVM.md#reuse-physical-values-within-blocks)
(#150) is available with `--block-values` on x86-64. We kept it
opt-in because [native trials](benchmarks/meaning/README.md#r115-block-value-numbering)
showed opposite effects on SQLite and LZ4.

[R114 physical register chains](docs/LLVM.md#fold-physical-register-chains)
(#150) combines copies, extensions and private reloads in the x86-64
emitter. [Native trials](benchmarks/meaning/README.md#r114-physical-register-chains)
found a repeatable improvement on LZ4 and little change on SQLite,
Zstandard or zlib.

[R113 scalar calls and selects](docs/LLVM.md#allocate-across-scalar-calls)
(#150) splits x86-64 call intervals and forwards flags into conditional
moves. In [balanced native trials](benchmarks/meaning/README.md#r113-native-runtime)
SQLite took 1.262 times Clang's time, down from 1.309. The three
codecs showed no consistent improvement.

[R112 indexed addresses](docs/LLVM.md#select-indexed-address-plans)
(#150) uses generated stride tables in the whole-function ELF emitter.
The [application comparison](benchmarks/meaning/README.md#r112-indexed-addresses)
found 9,856 fewer AArch64 SQLite text bytes and no consistent native
x86-64 runtime change.

[R111 constant parameters and field addresses](docs/LLVM.md#fuse-constant-parameters-and-field-addresses)
(#150) adds immediate composition and constant displacements to the
eBPF and RV64 leaf emitters. Three SQLite accessors now run on both
targets. The [measurements](benchmarks/meaning/README.md#r111-constant-parameters-and-field-addresses)
distinguish local matches from complete function coverage.

[R110 sparse graphs and chains](docs/LLVM.md#index-sparse-graphs-and-compose-chains)
(#150) reduces the graph index and follows up to 32 adjacent operations.
The [coverage census](benchmarks/meaning/README.md#r110-sparse-graphs-and-chains)
separates whole functions accepted by the leaf emitter from local
opportunities in larger functions.

[R109 connected register graphs](docs/LLVM.md#enumerate-connected-register-graphs)
(#150) enumerates 60 ordered wirings, handles one intervening binary
instruction and prices the return copy. The [comparison](benchmarks/meaning/README.md#r109-connected-register-graphs)
includes a run with alternate return destinations disabled.

[R108 shared register graphs](docs/LLVM.md#select-shared-register-graphs)
(#150) selects up to two instructions for three adjacent scalar operations
in the eBPF and RV64 leaf emitters. The [256-function comparison](benchmarks/meaning/README.md#r108-shared-register-graphs)
records smaller code on both targets and a lowering slowdown on eBPF.

[R107 operand partitions and prefix depth](docs/LLVM.md#discover-operand-partitions-and-prefix-depth)
(#150) derives live bit masks, signed or unsigned ranges and variable
prefix lengths. The [measurements](benchmarks/meaning/README.md#r107-operand-partitions-and-prefix-depth)
include two restricted RV64 runs.

[R106 inverse discovery](docs/LLVM.md#infer-inverse-circuits-from-forward-meanings)
(#150) derives immediate and predecessor circuits from SMT models.
The [tests](benchmarks/meaning/README.md#r106-inverse-discovery)
cover composed operations, carry propagation and rotated fields.

[R105 variable shifts and wider seeds](docs/LLVM.md#use-wider-seeds-and-variable-shifts)
(#150) bounds generated RV64 constant returns at nine instructions.
The [comparison](benchmarks/meaning/README.md#r105-variable-shifts-and-wider-seeds)
covers 384 RV64 functions.

[R104 wide constants](docs/LLVM.md#construct-wide-constants)
(#150) constructs any i64 literal in a free register on eBPF and RV64.
The [measurements](benchmarks/meaning/README.md#r104-wide-constants)
compare code size and verified-IR lowering time.

[R103 leaf immediate ranges](docs/LLVM.md#derive-leaf-immediate-ranges)
(#150) derives operand spellings, the zero register and signed immediate
widths from the libraries. The [leaf tests](benchmarks/meaning/README.md#r103-leaf-immediate-ranges)
cover all selected direct forms on eBPF and RV64.

[R102 register constraints and encoding fields](docs/LLVM.md#discover-register-constraints-and-encoding-fields)
(#150) derives operand ties, input reuse plans and masked encoders
for eBPF and RV64. The [measurements](benchmarks/meaning/README.md#r102-register-constraints-and-encoding-fields)
cover 21,420 operand bindings and a six-register RV64 regression.

[R101 generated eBPF and RV64 leaves](docs/LLVM.md#generated-memory-and-branch-forms)
(#150) adds small literals, aligned i64 memory operations and one
conditional split. Both emitters use the same source. The
[results](benchmarks/meaning/README.md#r101-one-generator-for-ebpf-and-rv64)
include a C conditional store with a shared return.

[R100 inductive transitions](docs/LLVM.md#carry-a-loop-result) (#150)
proves 25 x64 loop rules. The [application runs](benchmarks/meaning/README.md#r100-inductive-loop-transitions)
produced identical objects to R99. A separate [eBPF leaf compiler](docs/LLVM.md#generate-a-register-only-leaf-backend)
generates a selector from ten register meanings and the volatile ABI.
Run `make llvm-leaf-check` for the bitcode and VM tests.

[R99 connected loop joins](docs/LLVM.md#connected-loop-joins) (#150)
adds an x86-64 experiment under `--cfg-regions`. It shrank SQLite
and Zstd text by 0.22% and 0.16%. The [native results](benchmarks/meaning/README.md#r99-connected-loop-joins)
missed the 10% threshold. Default compilation skips the search.

[R98 joint block oracle](docs/LLVM.md#joint-block-oracle) (#150)
compares 93 scalar blocks against R97, Clang and a greedy control.
The [native results](benchmarks/meaning/README.md#r98-joint-block-oracle)
fell short of the 10% threshold for production integration.

[R97 shared parameter graphs](docs/LLVM.md#share-parameterized-results-across-consumers)
(#150) pairs two i64 results with independent parameters on x86-64.
Use `--no-observers` for the previous compiler behavior.
See the [measurements](benchmarks/meaning/README.md#r97-shared-parameter-graphs).

[R96 address graphs](docs/LLVM.md#discover-address-graphs)
(#150) derives bounded producer wiring and tracks shared address uses
on x86-64. Use `--no-graphs` for the R95 control. See the
[measurements](benchmarks/meaning/README.md#r96-discovered-address-graphs).

[R95 x86-64 fusion](docs/LLVM.md#fuse-addresses-and-memory-predicates)
(#150) folds nested addresses and selects memory predicates through
extensions. Use `--no-fusion` to isolate both changes. The
[measurements](benchmarks/meaning/README.md#r95-address-and-predicate-fusion)
separate synthetic coverage from application use.

[R94 machine representation selection](docs/LLVM.md#select-representations-during-machine-emission)
(#150) selects result width in the emitter by default. Use `--ssa-reps`
for the R93 control. The [measurements](benchmarks/meaning/README.md#r94-direct-representation-selection)
compare text against R93 and compilation against R91.

[R93 two-input representations](docs/LLVM.md#prove-two-input-representations-across-loop-feedback)
(#150) uses SMT transfer tables for narrow arithmetic and loop feedback.
The [measurements](benchmarks/meaning/README.md#r93-two-input-representations)
compare compilation directly to R91 and isolate the new planner.

[R92 shared representations](docs/LLVM.md#share-signed-representations-across-joins)
(#150) propagates signed homes through proved consumers and bounded
joins on x86-64, AArch64 and RV64. The [measurements](benchmarks/meaning/README.md#r92-shared-representations)
separate shared regions, joins and AArch64 signed reads.

[R91 mixed domains](docs/LLVM.md#select-mixed-domain-rv64-regions)
(#150) selects RV64 arithmetic, shifts, comparisons, casts and reads
by demanded representation. The [measurements](benchmarks/meaning/README.md#r91-mixed-domains)
include SQLite and Zstd object size and paired compilation times.

[R90 partial DAGs](docs/LLVM.md#rewrite-partial-dags-with-several-live-outputs)
(#150) uses proved RV64 transitions across nonadjacent i32 and i64
operations with multiple escaping results. The [measurements](benchmarks/meaning/README.md#r90-partial-dags)
separate joint reuse from other simplifications in multi-output regions.

[R89 regional grammar](docs/LLVM.md#generalize-regional-proofs-into-a-rewrite-grammar)
(#150) generates 3,108 RV64 transitions and a leaf allocation path.
The [three-seed comparison](benchmarks/meaning/README.md#r89-regional-grammar)
separates allocation savings from rewriting. The measured SQLite and
Zstd inputs had no matches.

[R88 regional oracle](docs/LLVM.md#bound-regional-synthesis-offline)
(#150) searches RV64 two-input DAGs through annotated price four.
The [two-seed comparison](benchmarks/meaning/README.md#r88-bounded-regional-oracle)
certified 115 of 256 minima within that grammar. Optimized LLVM retained
the lower aggregate body cost on both seeds.

[R87 joint outputs](docs/LLVM.md#select-a-register-result-and-several-predicates-together)
(#150) derives 360 x64 predicate entries for 18 register forms.
The [joint output checks](benchmarks/meaning/README.md#r87-joint-outputs)
exercise up to four predicates sharing one live i32 or i64 result.

[R86 final layout](docs/LLVM.md#choose-machine-decompositions-during-final-layout)
(#150) weighs dependency latency, fetch boundaries and padding for
x64 shift alternatives. The [layout checks](benchmarks/meaning/README.md#r86-final-layout)
verify executed results and final loop targets after branch shortening.

[R85 machine plans](docs/LLVM.md#select-machine-plans-after-allocation)
(#150) derives 197 x64 literal choices for tied and distinct registers.
The [application runs](benchmarks/meaning/README.md#r85-machine-plans)
reduced optimized SQLite and zlib text with unchanged IR counts.

[R84 integer widths](docs/LLVM.md#project-the-grammar-across-integer-widths)
(#150) extends x64 selection to i8, i16 and i32 and folds private
extensions. The [width experiment](benchmarks/meaning/README.md#r84-integer-widths)
found 97 cuts on raw SQLite and zlib and zero on their O2 builds.

[R83.1 unoptimized bitcode](benchmarks/meaning/README.md#r831-unoptimized-bitcode)
(#150) measures the frozen R81 and R82 passes separately. Raw x64
SQLite and zlib used 20 parameter cuts in total. Neither optimized
library used either pass in this experiment.

[R83 machine operands](docs/LLVM.md#discover-machine-operand-representations)
(#150) derives 160 x64 comparison choices over registers, slices
and memory. The [checks](benchmarks/meaning/README.md#r83-machine-operands)
cover signed and unsigned predicates at four widths.

[R82 parameter discovery](docs/LLVM.md#discover-parameter-relationships-across-a-graph)
(#150) adds 50 unconditional rules and eight guarded chains. The
[directed and random tests](benchmarks/meaning/README.md#r82-parameter-relationships)
matched Clang under LLVM 18 and 23. SQLite and Zstd had no matches.

[R81 grammar discovery](docs/LLVM.md#discover-a-decomposition-grammar)
(#150) learns 40 states and 1,379 productions from Fiat meanings
and costs. The [generated checks](benchmarks/meaning/README.md#r81-discovering-the-grammar)
show smaller code on synthetic graphs. The new pass found no cuts
on the SQLite or Zstd builds tested.

[R80 two live outputs](docs/LLVM.md#search-larger-graphs-with-two-live-outputs)
(#150) selects x64 integer producers and predicates together. The
[generated tests](benchmarks/meaning/README.md#r80-two-live-outputs)
exercise paths through six operations. SQLite and Zstd matched only
direct producer and comparison pairs.

[R79 offline predicate discovery](docs/LLVM.md#discover-predicate-covers-without-a-corpus)
(#150) derives 161 x64 cases from Fiat meanings and costs. In
[SQLite](benchmarks/meaning/README.md#r79-offline-predicate-discovery)
the combined changes saved 1.65% of executed instructions with no
clear native speedup.

[R78 shared field addresses](docs/LLVM.md#fold-shared-field-addresses)
(#150) removed 246,514 local load → LEA → load dependencies in
[ten SQLite functions](benchmarks/meaning/README.md#r78-shared-field-addresses).
The profiler now separates indexed, displaced and RIP-relative addresses.

[R77 x86-64 comparisons and logical immediates](docs/LLVM.md#shorten-register-dependencies-on-x86-64)
(#150) cut local MOVSX to CMP dependencies from 155,436 to 4,801 in
[ten SQLite functions](benchmarks/meaning/README.md#r77-local-register-dependencies).
The full trace executed 633,466 fewer instructions.

[R76 register selection for signed division and branch edges](docs/LLVM.md#choose-registers-for-signed-division-and-branch-edges)
(#150) cut 64-bit register copies by 18.0% across ten SQLite functions.
The [trace and native trials](benchmarks/meaning/README.md#r76-signed-division-and-branch-transfers)
show where the savings occurred. The x86-64 emitter uses generated
plans for 62 signed divisors and shares general divides with remainders.

[R75 operand forwarding](docs/LLVM.md#forward-address-and-predicate-operands) (#150)
cut 1.34 million register copies in SQLite's ten hottest matched
functions. [Native SQLite trials](benchmarks/meaning/README.md#r75-operand-forwarding)
took 1.36× profiled Clang's time. The x86-64 backend took 735 ms
for the trained module.

[R74 allocator controls](docs/LLVM.md#compare-register-assignments) (#150)
found that ranking by use frequency saved 1.51 million spill moves
in ten SQLite functions. [Native trials](benchmarks/meaning/README.md#r74-sqlite-allocation-controls)
showed no repeatable speedup. Production keeps the R73 allocator.

[R73 memory operand selection](docs/LLVM.md#fold-memory-operands-and-narrow-results) (#150)
reduced SQLite interpreter instructions by 4.4% and module text by
1.9%. The [native trials](benchmarks/meaning/README.md#r73-memory-operands-and-narrow-results)
show no clear speedup over R72. SQLite took 1.37–1.40× profiled
Clang's time.

[R72 dispatch state sharing](docs/LLVM.md#share-dispatch-loop-state) (#150)
eliminated repeated transfers of four unchanged fields in SQLite.
The [opcode measurements](benchmarks/meaning/README.md#r72-sqlite-dispatch)
show 6.8% fewer interpreter instructions and about 3% lower median
paired runtime than R71. Native SQLite still took 1.38–1.39× profiled
Clang's time.

[R71 edge repairs](docs/LLVM.md#split-spills-at-hot-joins) (#150)
allow each predecessor to supply its own register or reload on the
incoming edge. [Profiled SQLite](benchmarks/meaning/README.md#r71-edge-repairs)
used 58 carries, up from 35. Native runtime stayed within measurement
variation of R70 at 1.41–1.43× equally profiled Clang.

[R70 register residency at joins](docs/LLVM.md#split-spills-at-hot-joins) (#150)
carried 35 spilled values through profiled SQLite joins and filled 44
locally. The [native results](benchmarks/meaning/README.md#r70-register-residency-at-joins)
show no clear runtime change from R69. SQLite still took 1.45× the time
of equally profiled Clang on x86-64.

[R69 profile-guided layout](docs/LLVM.md#separate-hot-and-cold-blocks) (#150)
uses branch weights for trace placement and register allocation. The
[SQLite benchmark](benchmarks/meaning/README.md#r69-profile-guided-block-layout)
measured 10–15% less native runtime than R68 using the same training
profile. R69 still took 1.35–1.45× Clang's time. Without branch profiles,
smaller x86-64 instructions reduced text by 4% with no clear speedup.

[R68 SQLite function swaps](benchmarks/meaning/README.md#r68-sqlite-function-swaps) (#150)
identified sqlite3VdbeExec as the largest of seven tested contributors.
Replacing its body with Clang's reduced median paired time by 10.5–13.2%
in the split build. The benchmark also checks two placements of the same
body and optionally simulates instruction caches.

[R67 dispatch allocation](docs/LLVM.md#keep-dispatch-inputs-in-registers) (#150)
keeps SQLite's opcode and instruction counter in registers across dispatch.
The [x86-64 trace](benchmarks/meaning/README.md#r67-sqlite-dispatch-profile)
estimates 20.9% fewer stack accesses in sqlite3VdbeExec than R66.
The interpreter still uses nearly three times as many as Clang.

[R66 memory operands](docs/LLVM.md#fold-memory-comparisons-and-carry-spills) (#150)
folds x86-64 comparisons against byte literals and keeps private spills
in registers across pairs of blocks on all three targets. The
[SQLite comparison](benchmarks/meaning/README.md#r66-sqlite-memory-operands)
shows 2.2% less x86-64 text. Native runtime remained about 1.47× Clang's.

[R65 scalar FP selection](docs/LLVM.md#derive-binary-fp-forms) (#150)
derives 24 arithmetic forms from Fiat meanings. All three targets still
emit every function in the binary64 SQLite build. The [paired comparison](benchmarks/meaning/README.md#r65-sqlite-comparison)
measured 8.7% less x86-64 text and a median runtime ratio of 0.97
against R64. Native runtime was 1.44× Clang's.

[R64 standalone SQLite](benchmarks/meaning/README.md#r64-standalone-sqlite) (#150)
emits every SQLite function from a binary64 build of 3.46.1 on x86-64,
AArch64 and RV64 LP64D. The same in-memory SQL workload passed on each.
On x86-64 the backend took 722 ms against Clang's 12.76 s. Native execution
took 1.30× Clang's time and object text occupied 1.93× as many bytes.

[R63 mixed SQLite](benchmarks/meaning/README.md#r63-mixed-sqlite) (#150) runs
SQLite 3.46.1 on x86-64, AArch64 and RV64. Fiat emits 92.7–93.0% of the
functions. Clang supplies the rest, including the SQL interpreter. On
x86-64 the mixed build took 5.67 s including partitioning against 10.74 s
for Clang from bitcode. The longer native run took 1.35× Clang's time.

[R62 destructive chains](docs/LLVM.md#reuse-a-result-register-across-a-chain) (#150) adds the opt-in `--joint=chains` mode. It assigns single-use producers to the final result register and loads missing operands directly there when safe. In the three [Zstandard matchers](benchmarks/meaning/README.md#r62-destructive-chains), register MOVQs fell from 299 to 236 with 276 stack references in both builds. Timings favor keeping the existing default.

[R61 shift counts](docs/LLVM.md#keep-repeated-shift-counts-in-a-fixed-register) (#150) derives the x86-64 count register from shift meanings and allocates repeated counts there across compatible live ranges. The three [Zstandard matchers](benchmarks/meaning/README.md#r61-fixed-register-shift-counts) dropped from 1722 to 1673 instructions. Register MOVQs rose by one.

[R60 scalar storage](docs/LLVM.md#share-scalar-storage-across-casts) (#150) traces lossless casts through calls and phi edges. The [three x86-64 Zstandard matchers](benchmarks/meaning/README.md#r60-shared-scalar-storage) dropped from 1811 to 1722 instructions and from 350 to 329 stack references.

[R59 prefetch cleanup](docs/LLVM.md#discard-private-prefetch-inputs) (#150) removes dead address chains and sends full-width arguments and select results directly to their assigned locations. The three x86-64 Zstandard row matchers [shrank from 1946 to 1811 instructions](benchmarks/meaning/README.md#r59-prefetch-inputs-and-register-transfers). Clang emits 1199.

[R58 mask allocation](docs/LLVM.md#allocate-registers-across-byte-masks) (#150) keeps scalar values in registers across inline masks and non-emitting intrinsics. The [Zstandard profile](benchmarks/meaning/README.md#r58-register-allocation-across-byte-masks) shows fewer stack references and 60 reused broadcasts across 105 x86-64 mask sites. Runtime improvements vary by row width.

[R57 SIMD byte masks](docs/LLVM.md#lower-simd-byte-masks) (#150) raises Zstandard 1.5.7 coverage with the original R55 flags to 84 of 84 objects. [The benchmark](benchmarks/meaning/README.md#r57-simd-byte-masks) also forces 16-, 32- and 64-byte row matching and compares the compressed frames with Clang. General SIMD operations remain unsupported.

[R56 Zstandard](benchmarks/meaning/README.md#r56-zstandard) (#150) compiles the scalar library and both simple examples on x86-64, AArch64 and RV64. All 21 input and target combinations matched Clang and cross-decoded byte for byte. [Aggregate ABI support](docs/LLVM.md#pass-integer-aggregates-between-functions) covers a limited Linux subset.

[R55 whole-program CoreMark](benchmarks/meaning/README.md#r55-whole-program-coremark) (#150) validates both standard seed sets on x86-64, AArch64 and RV64 with all six translation units emitted by Fiat. [Scalar intrinsic support](docs/LLVM.md#lower-scalar-llvm-intrinsics) raises Zstd object coverage to 58 of 84 target-module pairs.

[R54 joint selection and allocation](docs/LLVM.md#learn-instruction-and-register-choices-together) (#150) adds an opt-in x86-64 policy trained on 1,190 compiler-generated expressions. The [evaluation](benchmarks/meaning/README.md#r54-joint-selection-and-allocation) checks 635 held-out SQLite expressions and full codec modules.

[R53 offline calibration](docs/LLVM.md#calibrate-schedule-selection-offline) (#150) adds an opt-in x86-64 schedule filter. The [held-out measurements](benchmarks/meaning/README.md#r53-offline-schedule-calibration) favored the default scheduler by 0.16% on generated loops.

[R52 loop scheduling](docs/LLVM.md#schedule-integer-operations-inside-loops) (#150) compares dependency and pressure priorities before x86-64 allocation. Six windows changed across three codec functions. The [measurements](benchmarks/meaning/README.md#r52-loop-scheduling) include a dictionary and stored-block driver.

[R51 synchronized pointer advances](docs/LLVM.md#share-synchronized-pointer-advances) (#150) shares one update across two input streams on x86-64 and AArch64. Guard-page tests exercise early exits on all three targets. The [codec report](benchmarks/meaning/README.md#r51-synchronized-pointer-advances) separates the LZ4 loop trace from native timings.

[R50 loop decomposition](docs/LLVM.md#combine-interacting-loop-recurrences) (#150) discovers two to four interacting values in a single-block loop from generated arithmetic laws. It replaces R49's fixed shapes. The [timings](benchmarks/meaning/README.md#r50-loop-decomposition-grammar) include compression and decompression separately.

[R49 interacting recurrences](docs/LLVM.md#combine-interacting-loop-recurrences) (#150) uses solver-checked block summaries and a register pressure estimate on x86-64, AArch64 and RV64. The [codec report](benchmarks/meaning/README.md#r49-interacting-recurrences) separates Adler-32 from whole zlib round trips.

[R48 loop-carried arithmetic](docs/LLVM.md#shorten-loop-carried-arithmetic) (#150) uses proven operand regroupings and x86-64 costs to shorten accumulator dependencies. The [codec report](benchmarks/meaning/README.md#r48-loop-carried-arithmetic) includes an isolated Adler-32 benchmark.

[R47 local register reuse](docs/LLVM.md#reuse-registers-inside-loop-blocks) (#150) derives legal x86-64 operand ties offline and reuses registers for short intervals inside loops. [Codec traces](benchmarks/meaning/README.md#r47-local-register-reuse) show fewer copies, with no consistent native speedup over R46.

[R46 loop residency](docs/LLVM.md#split-a-live-range-around-a-dependent-load) (#150) keeps selected x86-64 inputs in RAX across loop iterations. The [codec results](benchmarks/meaning/README.md#r46-loop-residency) include the remaining stack traffic. Other ISAs retain their existing allocation policy.

[R45 scalar code generation](docs/LLVM.md#lower-scalar-funnel-shifts-and-x86-operands) (#150) adds constant-count funnel shifts and x86-64 operand forms. All seven bzip2 1.0.8 library modules build with `BZ_NO_STDIO`. [Measurements](benchmarks/meaning/README.md#r45-scalar-code-generation-and-bzip2) cover three codecs. Stack traffic and bzip2 code size remain high. Native AArch64 timing is open.

[R44 caller bounds](docs/LLVM.md#infer-bounds-from-callers) (#150) propagates readable extents to local helpers for up to four call edges. The x86-64 allocator scores dependencies before choosing XMM or stack storage. [Results](benchmarks/meaning/README.md#r44-caller-bounds-and-spill-costs) include the GPR priority experiment.

[R43 loop bounds and register pressure](docs/LLVM.md#bound-a-loop-scan) (#150) checks both pointer recurrences against known extents. On x86-64 the allocator can keep invariant spills in spare XMM registers and compare stack operands directly. [Codec measurements](benchmarks/meaning/README.md#r43-loop-bounds-and-register-pressure) cover the default contract.

[R42 wide comparisons](docs/LLVM.md#compare-byte-sequences) (#150) uses generated word tests for bounded byte sequences and reuses x86-64 mismatch arithmetic. Widening loops without object bounds requires the explicit `--page-reads` memory contract. [Codec results](benchmarks/meaning/README.md#r42-wide-comparisons) separate the two modes.

[R41 loop tests and register pairs](docs/LLVM.md#decompose-loop-tests) (#150) generates four Boolean branch plans and six guarded counter tests. [Codec results](benchmarks/meaning/README.md#r41-loop-tests-and-register-pairs) show 52.9–71.9 ms batches. Pinned native LZ4 and zlib improved by 5.2% and 7.1% over R40. Both missed 1.10× Clang and both regressed under RV64 QEMU.

[R40 loop allocation and layout](docs/LLVM.md#allocate-and-lay-out-loops) (#150) reduces stack traffic and taken branches in two [traced loop regions](benchmarks/meaning/README.md#r40-loop-allocation-and-layout). All three batch medians stayed below 100 ms. The longer pinned native run took 1.34× Clang on LZ4 and 1.24× on zlib. The short run showed an LZ4 regression on all targets.

[R39 memory operands](docs/LLVM.md#select-memory-operands) (#150) selects 11 proved operand orders and shares a bounded batch queue between two workers. [Codec medians](benchmarks/meaning/README.md#r39-memory-operands) were 48.5–73.4 ms per batch. Both native codecs missed the 1.20× Clang target. Native LZ4 took 6% less time than R38 and zlib took 1.1% longer.

[R38 loop and memory rewrites](docs/LLVM.md#reuse-addresses-and-memory) (#150) run before scalar ELF allocation. [Paired native medians](benchmarks/meaning/README.md#r38-loop-and-memory-rewrites) fell 2.7% on LZ4 and 1.6% on zlib. Both still exceed 1.30× Clang. RV64 missed the 100 ms batch target.

[R37 strength reduction](docs/LLVM.md#discover-strength-reductions) (#150) generates 109 unsigned quotient programs and four index forms offline. [Codec measurements](benchmarks/meaning/README.md#r37-constant-division-and-addresses) show sub-100 ms median batches with two concurrent modules. The paired native run improved LZ4 by 32% and slowed zlib by 1.7%. Both missed the 1.30× Clang runtime target.

[R36 scalar ELF emission](docs/LLVM.md#compile-a-scalar-module-to-elf) (#150) uses block-level liveness, weighted register allocation and parallel phi moves. [LZ4 and zlib measurements](benchmarks/meaning/README.md#r36-loop-aware-allocation) cover x86-64, AArch64 and RV64. All three targets compiled the 14-module batch in under 100 ms at the median. Both native codecs missed the 1.30× Clang runtime target.

[LLVM 23.1.8 bitcode](docs/LLVM.md) (#150) has generated record forms for all 67 serialized instruction IDs. R32 checks 29 typed rules, 11 portable binary covers and byte-exact module round-trips with `make llvmcheck`. R33 adds [resolved meanings](docs/LLVM.md#resolved-meanings) for the remaining 47 IDs. Each ID has at least one execution profile. Full LLVM type, memory and runtime semantics remain outside this profile.

[Register result graphs](docs/FUNCTIONS.md#compiling-register-results-across-isas) (#150) compile through `fiatm synth --dag` and the C library. [R31](benchmarks/meaning/README.md#r31-guarded-results) found a common result binding on all three targets for 215 of 231 extracted forms (937 in the integer inventory). Seventeen families accept late-bound immediates. Flags, memory and traps remain outside the graph contract.

[Native meaning builders](docs/MEANING_API.md) (#150) let callers compose and inspect programs in C, C++, Python, Rust, TypeScript and Lean. All six can [compile in process](docs/MEANING_API.md#direct-machine-code) through the optional C backend. Evaluation still goes through the text interpreter.

[Induced rules](docs/FUNCTIONS.md#discovering-rules-for-conditional-steps) (#150) cover literal chains and conditional steps that stabilize after one update. [R25](benchmarks/meaning/README.md#r25-induced-rules) measured 1.033× Clang on three new x64 programs and 1.312× on the R24 holdouts. Zig regressed despite a shorter encoding.

[Recurrence factoring](docs/FUNCTIONS.md#factoring-a-recurrence) (#150) moves a conditional inside a shared operation and can pair steps in bounded loops. [R24](benchmarks/meaning/README.md#r24-factoring-and-pairing) measured 1.046× Clang on three earlier x64 loops and 1.298× on three fresh loops. The largest new gap is bounce.

[Pure helper inlining](docs/FUNCTIONS.md#pure-helpers-and-countdown-loops) (#150) covers unary diamonds and independent countdowns. The [R23 measurements](benchmarks/meaning/README.md#r23-pure-helpers-in-loops) put native x64 at 1.015× Clang on the R22 holdouts and 1.366× on three new loops. General CFG inlining remains open.

[Bounded call expansion](docs/FUNCTIONS.md#call-optimization) (#150) uses target costs, live intervals and actual encoded sizes. The [R22 comparison](benchmarks/meaning/README.md#r22-bounded-inlining) measures all four policy combinations. Native x64 speed mode took 1.051× Clang on the original four kernels and 1.949× on three held-out programs. Branching helpers inside loops were the largest R22 gap.

[Direct scalar calls](docs/FUNCTIONS.md#direct-scalar-calls) (#150) work in closed modules on x64, AArch64 and RV64IM. The interpreter and five ports share the syntax and execution limits. The C tool emits a linked code image. [R21 measurements](benchmarks/meaning/README.md#r21-direct-scalar-calls) cover nested calls, live values, argument permutations, long displacements and four kernels. External and buffer calls remain open.

[Two-buffer maps](docs/FUNCTIONS.md#two-buffer-maps) (#150) implement copy, overlap-safe move and bitwise updates over equal-length byte ranges. The reference and all five host interpreters support the new return form. [Native x64 measurements](benchmarks/meaning/README.md#r20-two-buffer-maps) cover 415 size and address combinations against freestanding Clang loops. Independent lengths and arbitrary pointer arithmetic remain unsupported.

[Ordered updates](docs/FUNCTIONS.md#ordered-coupled-updates) (#150) now handle eight coupled recurrences on three targets. The [fresh 24-program suite](benchmarks/meaning/README.md#r19-ordered-recurrence-discovery) improved from 3.068× to 1.256× Clang time on x64. The 1.05× target remains open on that set.

[Partitioned updates](docs/FUNCTIONS.md#partitioning-two-updates) (#150) use a generated table of legal exchanges. Nine of 16 held-out loops changed on all targets. [Measured native x64 runtime](benchmarks/meaning/README.md#r18-learning-which-loop-updates-can-be-separated) fell from 2.255× to 1.081× Clang on the 24 held-out programs, missing 1.05×.

[Bounded reductions](docs/FUNCTIONS.md#bounded-reductions) (#150) replace five types of terminal countdown loops. The [20-function measurements](benchmarks/meaning/README.md#r17-text-to-bytes-and-bounded-reductions) include parsing. Median warm compilation took 426–463 ns per scalar function across the three targets. Large streaming functions still take microseconds.

[Bounded ranking](benchmarks/meaning/README.md#r16-bounded-ranking-and-scalar-emission) (#150) selects verified alternatives using precomputed rank tables and a dependency scan. Median emission from parsed input fell below 100 ns for each target on the 20-function suite. Compiling from text and native scalar runtime remain separate costs.

[Function ranking](docs/FUNCTIONS.md#ranking-a-function) (#150) uses generated latency and micro-op weights after allocation. The first alternatives cover small constant multiplications. The [measurements](benchmarks/meaning/README.md) include code size, emission time and native runtime limitations.

[Byte buffers](docs/FUNCTIONS.md#byte-buffers) (#150) compile through `fiatm synth --target` on x64, AArch64 and RV64IM. The reference and five ports accept the same guarded cursor operations. [XXH64 and in-place XOR](benchmarks/meaning/README.md) run directly on native x64 and under QEMU for AArch64 and RV64IM. The caller supplies a valid range. Unaligned accesses require target support. The scalar cursor form still supports a single range.

[Register selection and fusion](docs/FUNCTIONS.md#register-selection-and-fusion) (#150) adds terminal conditional choices on x64 and AArch64, AArch64 arithmetic fusion and paired x64 shifts. The [benchmark](benchmarks/meaning/README.md) executes 17 functions per target plus a native fixed-key XXH64 comparison. The x64 pressure example no longer spills. Loop elimination and general memory-using functions remain outside this selector.

[Immediate and branch selection](benchmarks/meaning/README.md) (#150) uses 827 checked operator/constant matches and 18 comparison branches in `fiatm synth --target`. Across five examples, x64 shrank from 334 to 204 bytes, AArch64 from 208 to 172, and RV64IM from 216 to 180. Emission took 89–100 ns per function by target median. The native x64 code still took 1.56× Clang's time.

[Whole-function synthesis](docs/FUNCTIONS.md) (#150) compiles bounded-source unsigned integer leaves with branches and loops through `fiatm synth --target`. All five host ports interpret the language. The reference and ports passed 82 shared cases. On x64, AArch64 and RV64IM, emitted functions passed 10,000 seeded programs, four boundary programs and 5,120 comparisons with Clang per ISA. The [benchmark](benchmarks/meaning/run.py) covers five named examples. Calls, user memory and whole-function proofs remain open.

[Direct register allocation](spikes/select/alloc/fused/README.md) (#150) emitted all 8,953 i64 slices at 291–339 ns per slice on first traversal, including allocation. Functions still write every SSA slot. The [next experiments](spikes/select/alloc/fused/ROADMAP.md) start with the whole-function ABI.

[First-use emission](spikes/select/alloc/emit/README.md) (#150) emits executable i64 slices for all 22,259 R8 operations. Size, cost and hybrid modes average 127–193 ns/block on first traversal. LLVM allocation is measured separately. Cost-only selection added 448 bytes on x64 compared with the unpriced control.

[Immediate and DAG experiment](spikes/select/alloc/dag/README.md) (#150) covers 22,259 numbered i64 operations with late constant binding. Warm planning averages 107–180 ns per eligible block. Checking new constants still costs 0.42–1.38 seconds per target on the benchmark corpus.

[Multi-instruction selection](spikes/select/alloc/multi/README.md) (#150) discovers and checks two- and three-instruction sequences for i64 trees. It leaves uncovered operations to LLVM.

The [allocation experiment](spikes/select/alloc/README.md) (#150) learns register templates for arithmetic and bitwise trees. It compares code after LLVM register allocation on three targets.

[Selection by meaning](spikes/select/README.md) (#150) now has a block experiment for RV64, A64 and x64. It handles adjacent i64 shifts and bitwise operations with literal operands. LLVM handles the rest.

AArch64 ADD, SUB and CMP preserve an x17 source for shifted immediates. Other constants requiring x17 as scratch are rejected when x17 is the source (#197). Explicit `lsl 12` immediate forms let the decoder recover these instructions (#199). Wide memory accesses reject x16 bases and integer stores from x16 before materializing the address (#198).

The mutation checks stage deliberately broken libraries under `build/` so parallel site builds cannot publish them in the rule catalog or playground (#192).

Rules carry meanings (SPEC 15, `#108`). RV64IM, RV64 F/D/A/Zb*, AArch64 integer and scalar FP, and x86-64 core rules (`lib/x64.fi`: integer, flags, SSE2 scalar and packed FP, MXCSR) have them (AArch64: 475/479 generated rules, all core rules; `mrs`, `msr`, `sys`, `sysl` have none). `lib/gen/x64-ext.fi` has them for its scalar integer, flag and MXCSR rules; VEX/AVX has none. `tools/mcheck.py` runs each statement as assembled on Unicorn and QEMU 8.2 user mode, including trapping states, and catches every planted mistake (`--plant`); `make means` runs a short pass. AArch64 checks 429/438 instructions; FEAT_CSSC and FEAT_WFxT have no oracle. x86-64 checks 109/110 (`syscall` has no oracle). `tools/prove.py` has no hand-written CPU model: it proves RV64, AArch64 and x86-64 from rules and meanings. `fiatm sim` runs Fiat's own RV64, AArch64 and x86-64 binaries from rules and meanings alone, and each assembles `src/fiat-x64.fi` to the native bytes (x86-64: 3.8e9 statements at 24.6 M/s, identical with undefined flags read as 0 and as all ones). The meanings reader, decoder, IEEE 754 arithmetic and simulator are C99 in `tools/fm` (`build/fiatm`, `#122`); `tools/means.py` is a client of `fiatm serve` that keeps only the SMT backend; provers fetch a whole decoded and bound run per request (`X`), and Z3, SSA proofs and `make means` use one process per CPU (`PROVE_JOBS`, `#132`). See [Meanings](docs/MEANINGS.md) and [Simulator](docs/SIMULATOR.md). Lifting is from meanings too (`fiatm lift`, see Wave 6). Tier 1 and Tier 2 synthesis from meanings lives in `fiatm synth` (`tools/fm/smt.c`, `tools/fm/synth.c`, `#150`): concrete VM filtering, bottom-up observational-equivalence pruning for length 2–3 sequences, `fiat --probe` encodability verification, `@cost <lat> [uops=<U>]` ranking (absent = undetermined, `--rank latency|throughput|size` with `cost` alias), and deterministic `rlimit`-bounded Z3 CEGIS proofs (`make synthcheck`: 31/31 across RV64, AArch64 and x86-64; `make costcheck` validates latency and 4-way parallel throughput on the host CPU and `llvm-mca` across 1,512 costed / 253 multi-uop rules). Still to come: translation through lift and lower (`#129`; `lib/x64-on-a64.fi` has its own rules today), a JIT (`#130`), and Tier 3 longer/CFG/FP synthesis (`#150`).

## Libraries

- `lib/x64.fi` (+ `lib/gen/x64-ext.fi`, opt-in `lib/gen/x64-sse.fi`, `lib/gen/x64-avx512.fi`): 64/32/16/8-bit GPRs + `xmm0`–`xmm15` + `ymm0`–`ymm15` + opt-in `zmm0`–`zmm31` / `k0`–`k7`, SIB `[base + index*scale + disp]`, RIP-relative memory, shifts/rotates/bit ops, `cmovcc`/`setcc`, atomics (`xchg`, `lock.cmpxchg`, `lock.xadd`) & fences, SSE2 scalar/packed FP, with 111 core rules (zero-op, unary, `movzx`/`movsx`, `imul`, `test`, shifts/rotates, bit ops, `cmovcc`/`setcc`/`jcc`, `xchg`/`lock.*`, `movsd`/`movss`/`movq`, `push`/`pop`, `jmp.{short,near}`, SSE2 reg-reg) plus usable & privileged 64-bit base/OS/bitmanip/CRC32/VEX BMI1/2/AVX/AVX2/FMA3 (537 mnemonics, 885 forms), opt-in SSE–SSE4.2 (198 mnemonics, 211 forms), and opt-in AVX-512F EVEX (128 mnemonics, 135 forms) generated from vendored Intel XED via `tools/gen_isa_rules.py` (857/999 = 85.8% formal spec coverage). Every rule carries `@from` (`tools/lint.py`).
- `lib/a64.fi` (+ `lib/gen/a64-ext.fi`, opt-in `lib/gen/a64-simd.fi`): 64/32-bit GPRs + `d0`–`d31` / `f0`–`f31` FP regs + opt-in NEON/SVE registers (`v0.8b`–`v31.1q`, `z0.b`–`z31.q`, `p0`–`p15`, `p0.m`/`p0.z`), `ldp`/`stp`, pre/post-index and sign-extending loads, `adrp`/`add.lo12`, logical bitmask immediates, `csel`/`cset`, bitfield (`ubfx`/`sbfx`/`bfi`), LSE atomics (`ldaddal`/`swpal`/`casal`/`casp*`, `dmb.ish`), 100% scalar FP, with 97 core rules (logic, shifts, bitfield, `neg`/`mvn`/`tst`/`mul`, div, `madd`/`msub`, bit ops, `csel.*`/`cset.*`/`b.*`, `ldp`/`stp`, `add.lo12`, `dmb.ish`, LSE atomics, scalar FP, `b`/`bl`/`br`/`blr`/`ret`/`cbz`/`cbnz`/`adr`/`adrp`/`svc`/`nop`) plus ARMv8.0–8.7 base/PAuth/LRCPC/CSSC/CRC32/LSE/FP/system (`mrs`/`msr`/`sys`/`sysl`/`isb`/`clrex`/`hint`: 419 mnemonics, 576 forms) and opt-in NEON AdvSIMD + SVE/SVE2 (562 mnemonics, 2,840 forms incl. `ld1`–`st4`, NEON immediate shifts, SVE `brk*` and predicated loads/stores) generated from vendored Arm MRA XML via `tools/gen_isa_rules.py` (857/1,462 = 58.6% formal spec coverage). Every rule carries `@from` (`tools/lint.py`).
- `lib/rv64.fi` (+ `lib/gen/rv64-ext.fi`, opt-in `lib/gen/rv64-vec.fi`): thin architectural layer (`x0`–`x31`, `f0`–`f31`, opt-in `v0`–`v31`, base format encoders `rv.{r,i,s,u,jal,b,bcc}`, exact 64-bit `li`, and `nop`), with all RV64IMAFDC/Zicsr/Zifencei/Zba/Zbb/Zbc/Zbs encodings (231 mnemonics, 268 forms) and opt-in RVV 1.0 (375 mnemonics, 375 forms) generated from vendored `riscv/riscv-opcodes` via `tools/gen_isa_rules.py` (606/606 = 100.0% formal spec coverage). Every rule carries `@from` (`tools/lint.py`). All 5,290 generated native forms across `x64`, `a64`, `rv64` (base + opt-in extensions) are verified offline against `clang` (LLVM MC) with 0 diffs (`spikes/gen_isa_diff.py`).
- `lib/lira-x64.fi`, `lib/lira-a64.fi`, `lib/lira-rv64.fi`: Lira lowering + Linux syscalls (`read`, `write`, `open` mode 0755, `close`, `exit`, `mmap`), verified by 6,696 emulated cases per CPU (`spikes/semantics.py`).
- `lib/lira-wasm.fi`: WebAssembly 2.0 host lowering via 46-opcode `br_table` dispatch loop (`src/fiat-wasm.fi` self-hosts and matches native M2 byte-for-byte in Node.js).
- `lib/dev.fi`, `lib/linux.fi`, `lib/std.fi`: Linux startup and device slots 0–8.
- `lib/macos.fi`, `lib/macho.fi`: Apple arm64 startup and device slots 0–6 via libSystem, in a PIE Mach-O with RX/RW/R segments. Make ad hoc signs Mach-O executables on macOS. The Linux cross-build artifact is unsigned.
- `lib/elf.fi`, `lib/elf-seg.fi`, `lib/elf-obj.fi`: minimal single-segment static ELF64 (`lib/elf.fi`, used by the <= 64 KB self-hosted binary), multi-segment W^X static ELF64 with R/RX/RW `PT_LOAD` + real `.bss` + section headers (`lib/elf-seg.fi`), and relocatable `ET_REL` `.o` objects using ghost memory tables (`lib/elf-obj.fi`).
- [Wasm as input](docs/WASM.md) (#106). The experimental [Fiat rules](lib/wasm-binary.fi) compile raw numeric modules through Lira on x64, AArch64 and RV64, including typed function imports, integer globals and memory. On x64 the rules compile `fiat.wasm` and the JIT and linked AOT images both assemble `src/fiat-x64.fi` byte-for-byte. See the [rules-only checks](docs/WASM.md#reproduce-the-rules-only-checks). The following results cover the earlier mixed compiler. Linux x64, AArch64 and RV64 support JIT and linked AOT through the [C ABI](tools/fm/wasm.h). The strict x64 run accounted for all 52,230 pinned Core 2.0 assertions, with zero failed scripts and zero unsupported assertions. Fiat rejected 719 malformed binaries and 2,146 invalid modules. WABT rejected 1,091 malformed text inputs. Both modes passed 23,939 scalar and 24,335 SIMD runtime assertions. Both also ran `build/fiat.wasm` and reproduced the native 32,472-byte assembler from `src/fiat-x64.fi`. The [linked assembler](tests/wasm_selfhost_cross.py) reproduced those bytes under QEMU on AArch64 and RV64. Each additional target passed 12,559 linked scalar assertions across 13 scripts and 24,335 linked SIMD assertions. The three targets matched Node on 60,600 inputs across six scalar Clang exports and another 50,000 across [five memory-dependent workloads](tests/wasm_workloads.c). The [x64 rules](benchmarks/wasm/README.md#scalar-maps-and-full-inputs) retain up to eight i32 locals across loops and calls and specialize loops over pure functions. Fiat beat Wasmtime 36 by median execution CPU time on six scalar batches (536/540 pairs), five Clang workloads (436/450) and four upstream kernels (272/360). On larger inputs jsmn used 27.7% less CPU and QOI used 2.5% less. The scalar results measure guest loop throughput. The separate direct selector improves two pure integer functions.
- `lib/wasm.fi` (+ `lib/gen/wasm-ext.fi`): thin WebAssembly 2.0/GC module container layer (`wasm.module`/`wasm.section`/LEB128/type & export helpers), with 455 auto-generated WebAssembly 2.0/GC/SIMD opcodes (92 core + 363 extended) from vendored `WebAssembly/spec` via `tools/gen_isa_rules.py` (461/461 = 100.0% formal spec coverage), all rules `@from`, verified in Node.js (`spikes/wasm.fi`, `spikes/wave3_check.py`, `spikes/gen_isa_diff.py`).
- `lib/ebpf.fi` (+ `lib/gen/ebpf-ext.fi`): thin Linux eBPF (RFC 9669) register/encoding helper layer (`r0`–`r10`, `w0`–`w10`, `bpf.insn`, `lddw`), with 88 mnemonics / 138 forms (56 core + 82 v4 extended) generated from vendored `third_party/isa-specs/ebpf/rfc9669.json` via `tools/gen_isa_rules.py` (89/89 = 100.0% formal spec coverage), all rules `@from`, verified against `clang --target=bpf -mcpu=v4` with 0 diffs (`spikes/gen_isa_diff.py`) and as `EM_BPF` ELF64 `.o` + RFC 9669 VM (`spikes/wave3_check.py`).
- `lib/air.fi` (+ opt-in `lib/gen/air-ext.fi`): supported Metal AIR 2.5 target for macOS 13+, with typed scalar buffers, indexed loads/stores, arithmetic, bitwise operations, integer predicates, scalar selects, forward guards, explicit basic blocks (`air.block`), unconditional/conditional branches (`air.br`, `air.cbr`), two-incoming SSA `air.phi` nodes, plus 27 auto-generated GPU-relevant LLVM 13.0.1 bitcode ops (`air.fneg`, `air.fcmp`, 13 casts, vector/aggregate/GEP/alloca/fence/freeze/atomicrmw/cmpxchg/unreachable) from vendored `Instruction.def` & `LLVMBitCodes.h` via `tools/gen_isa_rules.py` (52/65 = 80.0% formal spec coverage; remaining 13 are CPU C++/EH/vararg ops). `make aircheck` and `spikes/gen_isa_diff.py` check encoding, ABI, CFG/phi loops, rejection and byte identity, with LLVM 18 differential checks on Ubuntu CI. `make air-gpu` dispatches [vector add, AXPY and bounds-checked threshold](examples/air/) against expected results; [`examples/tensor/`](examples/tensor/) lowers a dynamic `M x K x N` matmul to AIR, SPIR-V, x86-64 SSE2, and AArch64 FP.
- `lib/spirv.fi` (+ opt-in `lib/gen/spirv-ext.fi`): Vulkan 1.1 / SPIR-V 1.3 GLCompute target with typed storage buffers (`spv.u32`, `spv.f32`), scalar arithmetic, comparisons, `OpSelect`, structured control flow (`OpSelectionMerge`, `OpLoopMerge`), two-incoming `OpPhi`, plus 470 auto-generated Khronos core SPIR-V instructions from vendored `spirv.core.grammar.json` via `tools/gen_isa_rules.py` (473/714 = 66.2% total / 89.9% of core non-vendor spec coverage). `make spirvcheck` and `spikes/gen_isa_diff.py` check byte identity, 0 diffs against Khronos grammar, 12 negative rejections, and `spirv-val --target-env vulkan1.1` / `spirv-dis` on CI.
- `lib/x64-on-a64.fi`: x86-64-to-AArch64 static translation with ghost flags, 32/16/8-bit ops, and stack/call conventions (`spikes/translate.py`, 10,000 random inputs).
- `lib/tileir.fi` (+ `lib/gen/tileir-ext.fi`): all 108 public CUDA Tile IR mnemonics through 13.5 and 3 opt-in SIMT preview mnemonics (111/111). `make tileircheck` checks all catalog entries against structural and NVIDIA byte fixtures, and compiles the real multi-block vector-add kernel [`spikes/tileir_vadd.fi`](spikes/tileir_vadd.fi) and the full 13.1 op corpus to `sm_100` ELF `.cubin` binaries with NVIDIA `tileiras` 13.5 on Linux CI (and locally when installed). See [Tile IR bytecode](docs/TILEIR.md) for version and metadata contracts.
- `lib/opt-x64.fi`, `lib/opt-a64.fi`, `lib/opt-rv64.fi` (+ `lib/opt-ghost.fi`): per-target opt-in optimization rulesets (pure overlays of rules, multi-statement shapes, leaf-function `begin`/`return` elision, direct `lib/types.fi` specialization, AArch64 post-increment loops, and O(1) ghost-register intra-block constant/copy propagation), checked by `make optcheck` (224 Z3 cases per ISA in both modes, inline QEMU examples for 303 definitions including one diagnostic check, and leaf and ghost-state tests), measured under QEMU (`tools/bench_opt.py` / `make bench-opt`: up to -27.90% dynamic instructions on AArch64 and -18.42% on RV64), and fully traceable per byte via `--provenance`, `--provenance-note`, `--why`, `--trace`, and `--coverage`. See `docs/OPTIMIZE.md`.
- `lib/ssa.fi`: portable SSA language (`docs/SSA.md`) as rules over portable Lira; `tools/ssa_means.py` holds its meanings, `tools/ssa_interp.py` is its reference interpreter and `spikes/prove_ssa.py` its proof.
- `lib/flow.fi` adds runtime comparisons, loops, switches and nested `break` and `continue` to Lira. See [the guide](docs/FLOW.md). `make flow` checks x86-64, AArch64, RV64 and WebAssembly.
- `lib/types.fi`: pure-library higher-level programming layer over portable Lira (zero core changes, idempotent and self-contained; see `docs/TYPES.md`) – basic & compound types (`t.void`, `t.bool`, `t.u8`–`t.u64`, `t.i8`–`t.i64`, `t.ptr`, `*T`, `T[N]`), `struct`/`enum`/`bitfield` + `init`/`pack.*`, function `sig`/`fn`/`call.t`/`callr.t` with flow-sensitive ghost register types (TAL, forgotten at labels), `trait`/`impl` vtables (embedded `vcall` and fat-pointer `vcall.fat`), and first-class `:op` combinators (`apply`/`reduce`). Adopted across the entire self-hosted core (`src/state.fi` 18 core structs + `src/{mem,name,lex,expr,match,block,exec,settle}.fi` TAL `as`/`get`/`set`/`lea.f`), binary formats (`lib/elf-types.fi`, `lib/elf{,-seg,-obj}.fi`, `lib/macho.fi`), and ISAs (`lib/ebpf.fi`, `lib/rv64.fi`); verified by `spikes/types_check.py` (x64/a64/rv64 byte-identical across `fiat0` and `fiat-x64`, x64 native execution, and 10 compile-time negative rejection tests).

## Writing and website

The homepage follows `add r0, r1` from Lira to x86-64 bytes. The interactive encoder opens on the same registers. Guides group related topics into reading paths and support filename search. The ISA browser links to rules across generated libraries.

`AGENTS.md` calls for a Humanizer pass on repository prose. The first pass revised the README, published guides and fiatasm.org page copy (#154).

## Known limitations & deferred follow-ups

- Encoder learning uses finite probes. Regenerate older rule databases to pick up the inverted-address check and the rejection of overlapping output columns (#167, #168). Generated encoders now defer conditional helper calls to the engine (#169). The shared fixture covers signed addresses and operand names that collide after normalization (#170, #171).

- SSA (`#118`): no floats or vectors; at most 6 call arguments, 4 device arguments and 10 block parameters; values live across a call always spill; no per-target overlays, so signed division is slow.
- Bare-metal AArch64 Linux verification (`#1`) is still pending (Apple silicon AArch64 hardware runs in CI).
- Wave 7 coverage gaps (`#79`) include additional translated control-flow and flag lifetimes, broader peephole coverage, remaining sampled operands and per-arm encoding mutation checks. The memory proofs cover effective addresses and the specified byte transfers on completed accesses. AArch64 `rem` checks `a - (a /u b) * b` for nonzero `b` and uses Euclidean division to relate it to remainder. The x86-64 `div`/`rem` memory comparison excludes the two eight-byte spill slots immediately below the incoming stack pointer.
- The REPL has a 1 MiB image and a byte-oriented terminal editor. Source overlays and full excerpts across include boundaries are deferred to `#48`.
- Optional compile-time effect / capability bitmasks on `sig`/`fn` in `lib/types.fi` are tracked in `#25`.
- AIR supports one compute kernel per file with explicit blocks, branches, 2-incoming phis, and forward guards. Multi-way phis, vector values, Metal builtins, and wider GPU operations remain in `#39`.
- The macOS self-hosted assembler can crash on scalar `last(G)` reads in nested rules (`#52`). AIR's forward references use indexed ghost memory.
- Tile IR callers supply tables, typed SSA indices and prepared compound attributes. Kernel-entry hints and argument metadata use the empty 13.5 form. Real NVIDIA GPU execution remains tracked in `#16` (`tileiras` cubin compilation is verified in `make tileircheck` and CI).
