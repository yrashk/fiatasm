# Decisions

Newest first. Date, what, why, what would change it.

- 2026-12-10. Execute every cell when libfiat has a public trace callback (`#71`). The callback needs nested rule events with current locations and can answer floor queries. Ordinary sessions still reuse cells. Revisit when the memo can replay the full trace tree and validate callback-dependent decisions.
- 2026-12-10. Wake the daemon's main poll loop through a pipe on shutdown (`#70`). Shutting down the listening socket from a worker can leave macOS blocked in `accept`. Revisit when the daemon has a shared event loop for other wakeups.
- 2026-12-10. Restrict daemon cutoffs to source-only builds (`#64`). The cutoff follows literal `include`, `with` and `use` paths and shares overlay lookup with libfiat. A possible `file()` read takes the build path because the filename can come from an expression. Revisit when the engine reports actual input reads to the daemon.
- 2026-12-10. Keep memo entries that refer to invocation-private names at their originating cell index (`#56`). Those names encode their cell index. Recording their reads and decrees lets forward references settle and preserves reuse at the same index. Revisit if private names can be stored relative to an invocation.
- 2026-12-10. Track the translated x86 `test` zero flag in AArch64 NZCV.Z (`#63`). Later loads can reuse the scratch register that previously held the claim. Only `cmp` certifies the comparison flags needed for ordered branches. Revisit when the translator can represent more x86 flags.
- 2026-12-10. Give AIR structured forward guards with a shared void exit (`#39`). This lets kernels bounds-check overdispatch while previously defined SSA values still dominate the continuation. Add explicit blocks and phi values when a kernel needs joins or loops.
- 2026-12-10. Place REPL compile scratch after the shared context layout and use the cold core in the REPL (`#51`). Each inspection and submission starts from a fresh child, so the persistent memo arena belongs to the resident CLI.
- 2026-12-10. Enable Darwin feature declarations for the libfiat executable mapping and select cold parsing in the block-dump harness (`#51`). Both gates now build against the memo-enabled core layout.
- 2026-12-10. Save both overlay loop pointers across `DEV_TRACE` (`#51`). The C ABI lets devices clobber temporary registers. `make search` caught the failure with tracing enabled.
- 2026-12-10. Recheck the committed image before REPL inspection, and reject a malformed bracketed paste as one unit (`#51`). A cold build from changed includes can disagree with live memory, and a partially staged paste can run instructions the user did not submit separately.
- 2026-12-10. Implement SPEC §10.1 incremental cell memo in self-hosted portable Lira (`src/memo.fi`, enabled via `HAS_MEMO = 1` in `src/libfiat-{x64,a64}.fi`, `HAS_MEMO = 0` in standalone `src/fiat-*.fi`) and retire `tools/fiat_session.c` (`#38`). Each `MemoEntry` is stored as a single self-contained block with relative internal offsets in a host-provided persistent `mmap` half-space so LRU eviction compacts surviving entries with a single `mem_copy` per entry and zero `malloc`/`free` inside Lira, keeping `build/fiat-x64` <= 32 KB and passing all M7/settle/LSP gates on both x86-64 and AArch64.
- 2026-12-10. Move observability (`--trace`, `--why`, `--listing`, `--provenance`, `--provenance-note`, `--dwarf`, `--coverage`, `--stats`, `--names`, `--probe`) onto self-hosted Fiat (`DEV_TRACE` in `src/` + `src/fiat_cli.c` linked with `build/libfiat.a`), split standalone `--session` into `tools/fiat_session.c` (tracked in `#38`), and shrink `seed/fiat0.c` back to <= 700 lines of pure C99 bootstrap (`#22`). Keeps the C bootstrap small and auditable while making self-hosted Fiat the engine behind all observability and tooling. Would change only if `--session` is ported into self-hosted Lira (`#38`), at which point `tools/fiat_session.c` is retired too.
- 2026-12-10. Emit AIR 2.5 / Metal 3.0 directly from `lib/air.fi`. Typed-pointer LLVM bitcode and compute metadata give us a binary target for macOS 13+ with Apple tooling as the oracle. Add deployment targets when a kernel needs newer features.
- 2026-12-10. Run a static Fiat REPL inside QEMU user mode for foreign execution (`#46`). The guest owns its source, address space, and register snapshots, so the host can use the same terminal without translating guest addresses or duplicating the debugger. A private QEMU GDB socket probe read the RV64 guest's registers and ELF header. Revisit that transport if the host needs to attach to an existing guest or share its memory panes.
- 2026-12-10. Reserve a terminal scroll region below the bordered REPL panes (`#50`). SGR mouse events select, scroll, and resize panes. Poll terminal dimensions while editing so the command cursor survives resizing. Revisit a full-screen transcript only if the scroll region becomes limiting.

- 2026-12-10. Build the native REPL as a Fiat assembly host over the self-hosted core. Child processes settle prospective cells and run native code. The parent commits code only after a byte-prefix check, and commits register and writable-memory changes only at the expected stop trap. The Darwin adapter uses signal contexts so the REPL can restore flags and SIMD state without reserving a user register. Revisit the execution adapter for additional hosts and guest ISAs (`#46`).

- 2026-12-10. Add source-level `with "path"` overlay directive (`SPEC.md` §§3, 12). Lets a `.fi` file apply tuning/peephole overlays directly without requiring CLI `--with`; CLI `--with` still outranks source `with`, which outranks all normal program rules (including ones defined later). Reuses the existing overlay loader (`SYM_OVER`/`RULE_OVER`).
- 2026-12-10. Use one AArch64 Lira core on Linux and macOS. The Mach-O image binds libSystem at load time and the macOS adapter implements the existing device ABI. Use system `codesign` with a fixed identifier and no timestamp after assembly. Revisit an in-repo signer if a signed cross-build from Linux becomes a requirement.
- 2026-12-10. Keep `lib/elf.fi` (single minimal segment) for the <= 32 KB self-hosted core binary and add `lib/elf-seg.fi` (page-aligned R/RX/RW `PT_LOAD` + real `.bss` + section headers) and `lib/elf-obj.fi` (relocatable `ET_REL` `.o` using ghost memory tables). Page-aligning three segments adds ~8 KB of zero padding, which would push `build/fiat-x64` (26.9 KB) over the 32 KB M2 budget.
- 2026-12-10. Implement `--provenance-note` as an opt-in non-alloc `SHT_NOTE` (`.note.fiat.provenance`, owner `"FIAT"`, `n_type = 1`) appended after ELF64 assembly in `seed/fiat0.c`. Preserves all `PT_LOAD` segments and virtual addresses across `lib/elf.fi`, `lib/elf-seg.fi` and `lib/elf-obj.fi`.
- 2026-12-10. Finish M1 → M2 self-hosting first (using `seed/lab.py` as the differential fuzz oracle for `src/fiat.fi`), then fold `--trace`/`--why`/`--listing`/`--provenance`/`--coverage` into `seed/fiat0.c` and retire `seed/lab.py`. Owner confirmed. Keeps `fiat0.c` a clean 1-to-1 blueprint during M1/M2 and leaves only two implementations (C bootstrap + self-hosted Lira) to maintain once M2 lands.
- 2026-12-10. Apache 2.0 licence (`LICENSE`). Owner confirmed. Would change only by owner decision.
- 2026-12-10. Adopt agentic guidance principles from `yrashk/ycxx`: `docs/LESSONS.md`, `STATUS.md` as one-place-per-fact, anti-bureaucracy-loop rule, no lost follow-ups, fast two-loop testing. Keeps multi-session work recoverable without process drag.
- 2026-12-10. Document `.fi` files thoroughly: file headers with layer/ABI/register contracts, `@says` on non-obvious rules, `@from` on native encodings, register contracts on Lira functions. Owner's requirement; annotations are inert so bytes and rule identities do not change.
- 2026-12-10. Bounds-check `dev.arg(i)` against `argc` in `lib/linux.fi`. Without it, `i > argc` reads into `envp` instead of returning 0 as `SPEC.md` §8 requires.
- 2026-12-10. Bootstrap in C, not Python. Owner's decision: fewest dependencies. Python stays as the lab, where tracing is cheap to write and a second implementation catches mistakes.
- 2026-12-10. Tuning is ordinary rules laid over a program. Owner's insight. Cost: an overlay can be wrong where the old selection-only file could not. Gain: one concept fewer, and no second language.
- 2026-12-10. Shapes (rules over several statements) and ghosts (compile-time state). Owner's requirement. Ghost memory also settles accumulation and counters.
- 2026-12-10. Ghost registers are forgotten at labels, ghost memory is not. Machine facts do not survive control arriving from elsewhere; program facts do.
- 2026-12-10. A rule with no applicable arm falls through to the one it outranks. Needed for overlays, and better for libraries too.
- 2026-12-10. NVIDIA means Tile IR bytecode, not PTX. Owner's decision. Would change if tiles prove a poor fit for the kernels wanted.
- 2026-12-10. Trace, tuning and annotations as in ycxx, from the start. Owner's requirement: always understand what is going on.
- 2026-12-10. Annotations are inert and excluded from rule identity. Otherwise documenting a rule would invalidate caches and tuning.

- 2026-12-10. Three explicit layers: Lira → native → bytes. Owner's requirement. The native layer is usable by hand.
- 2026-12-10. `|` is preference with a ratchet, `if` is fact without one. One construct for both gave wrong results.
- 2026-12-10. Rounds restart from nothing on every build. Otherwise bytes depend on edit history.
- 2026-12-10. Devices are C-ABI function pointers. One mechanism serves standalone, library and daemon.

# Failed approaches

- Floating-point division and remainder with LLVM's unsigned integer binop IDs failed Apple bitcode decoding. AIR uses the signed integer IDs for these float operations.
- A separate tuning language (`prefer`, `supplement`). Rules already said it.
- One ratcheted guard for both encodings and conditions (`tests/cases.txt: ratchet-sticks`).
- A general rule written after a specific one: `mul d, v` after `mul d:reg, s:reg` recursed forever.
