# Lessons

Recurring pitfalls and their recoveries. Read before starting work; add an entry whenever a session burns time on a non-trivial trap. Keep entries short and concrete; promote recurring high-impact rules to `AGENTS.md` or `DECISIONS.md` and prune stale entries.

## Entries

- **Keep forward-dependent expansions after the stable path** (#106). A caller can read a later callee summary with `last`. In the first map prototype, inserting the selected instructions before an existing fallback shifted arm choices between assembly rounds. Put the original loop first and jump to a selector after it. Use separate facts for the enabled and disabled cases so the unknown round emits neither choice. Exercise both a recognized body and a different callee with the same signature.

- **Count transfers alongside frame traffic** (#106). Pinning more locals cut frame accesses in the jsmn batch from 547,878 to 246,620 but introduced 158,807 XMM transfers and 147,059 extra general-register copies. Time the generated code separately. The [instruction counter](../spikes/wasm_transfers.py) can show which moves ran, while native trials measure their combined cost with dispatch, branch prediction and memory accesses.

- **Preserve the Wasm shift count when freeing a scratch register** (#106). A 64-bit x64 shift masks its count to six bits. Reuse the i32 cache rule to mask it to five when the operand comes from the stack. The [eight-local test](../tests/wasm_many.fi) crosses a block boundary with a live value and checks counts 31, 32 and 33.

- **Keep register ownership changes visible to rewrite rules** (#106). An elided Wasm local write let two apparent operands reuse one register. The prefix-sum rewrite returned 781 instead of 712. Emit a zero-byte marker when a transfer changes ownership and guard the registers that must remain distinct. The [window fixture](../tests/wasm_window.fi) exercises this case.

- **Bind ghost operands before a private label.** Labels clear ghost registers, including operands captured by a rule. Save the operand in a local `let` before the label. Preserve `:reg` for register operands so the lowering reads the register instead of using its number as a constant. See `flow.bind` in `lib/flow.fi`.

- **Mutate the operand token as well as its value** (#144). An immediate property can pass for every number while the assembler silently turns a register into its index. Check the class before arithmetic loses it. Pair each invalid spelling with a legal control so a broken fixture cannot pass.

- **Keep capture names distinct from emitted mnemonics** (#217). The AArch64 branch fold substituted the register bound to `b` into `b t`. Use `rhs` for the operand and exercise a known-taken branch so that the test reaches the replacement.

- **Keep scratch files out of lexer scans** (`#113`). The lexer could list a fuzz case just before the fuzzer deleted it. It skips `build/` now. Use hidden temporary directories for tests that must write under the source tree.
- **Port `fiat0` function by function, not from the SPEC.** The Python port (`#136`) mirrored `seed/fiat0.c` name for name, Val as a tuple, captures as a linked list, and passed every case and all three self-hosted cores on its first run. `tests/run.py` takes any `CMD IN OUT`, so a port is testable before it has any other harness.
- **A sampled oracle check can pass a wrong port: run the reference beside it.** `bvashr` written `bvlshr` passed `tests/means_check.py` for one port alone, because no sampled state told the shifts apart; comparing the export byte for byte with the Python port caught it. Comparing four ports also exposed a reference bug (both `if` arms storing the same byte lost the store) that no library reached. Keep a fixture checked whole for mistakes a sample misses (`tests/means/fixture.fi`).
- **TS port files under `tsc` cannot use Node types or parameter properties.** `ports/ts/tsconfig.json` sets `types: []` and `erasableSyntaxOnly`; stdin and process I/O live in entry files excluded from the type check (`cli.ts`, `genrun.ts`, `encrun.ts`, `meanrun.ts`).
- **Probe a translator with every form before extending it.** The lifter passed its three test programs, yet a loop lowering each SPEC 7 form and lifting it back, with Z3 on each result, found a wrong branch pick, three decoder operand bugs and a wrong RV64 meaning in seconds. Write that probe first (now `check_lift_forms` in `spikes/lsp_check.py`) and grow the gate from it. Then lift all forms as one program too: merging windows across forms let sampling accept `set r6, 0` for an arithmetic run that is almost always 0, which no single form showed.

- **A capture without `:reg` takes a register as its number.** `rule set d:reg, v` accepted `set r6, r0` and RV64 emitted `li a6, 10`; the meaning read the register's value. A lifted program agreed on two ISAs and not on the third. `build/fiat --why LABEL` on each lifted statement named the rule in one command; read code only after that. Where a constant is meant, add a later `x:reg` rule that refuses, and a meaning that traps (`#128`).

- **Read the generated site when editing copy.** The homepage and verification page displayed an old bootstrap limit from the metrics collector, even after the README used the current Makefile limit. Run `python3 tools/site/build` and check the HTML and Markdown. Keep comparison builds under `build/`: an absolute `--out` outside the repository fails when the build prints its output path.

- **Profile a slow client of `fiatm serve` from both ends.** `prove_models` looked like slow Python; timing each request type showed 80% in `D`, and timers in `dis.c` then showed each `fiat --probe` build costs a fixed library load (and that the filtered library always fails over to the full one, so it builds twice). Time requests by type first, then the C side (`gprof` works); batch work that pays a fixed cost per call.

- **Count a batch protocol's outcomes before tuning it.** AArch64 `prove_models` spent 23 s in probe builds: 8,549 of 10,113 batches failed on `ubfx` candidates the decoder reads from `lsr`, and each failure was bisected with whole-library builds. Naming the failing statement and checking often-failing tables alone cut it to 4 s. Likewise, time Z3 by operation family: x86-64 `div`/`rem` (0.6 s each) were 215 of 265 s of `prove.py` (`#132`).

- **State the required proof coverage independently of the cases that run.** Dropping x86 shift cases left the old arm gate green. Derive finite operand sets from the portable contract and test omissions at both the arm and operand level (`#79`).

- **Compare complete expected stack writes.** Modeling the expected stack as two `store_le` operations made the balanced push/pop proof quick and checked the exact slots. An address-range exclusion took longer and left the slot contents unchecked.

- **Check the register class stored in a flag ghost.** A 32-bit translated `add` recorded a word register and the next `je` failed to find a `CBZ` rule. The zero-extended full register supports the branch and keeps alias invalidation based on the same register number.

- **Exercise the first unencodable device displacement.** x86-64 `dev 0x10000000` emitted the bits for a signed negative displacement, even though the index was positive. Prove the scaled offset at the indirect call and preserve the existing bytes for small slots.

- **Check displacement rejection as well as valid encodings.** AArch64 encoded unaligned branch targets by dropping their low bits. The translator's `CBZ` also wrapped a far target back to the branch itself. Prove native rejection and check both edges of the translated far sequence. Use a symbolic rule address so the proof can detect the wrong displacement base.

- **Check the range after splitting a signed displacement.** RV64 `AUIPC` and `ADDI` each sign-extend their field. Rounding the upper field moves the positive boundary to `0x7ffff7ff`. Test both ends of the combined range and the first offset beyond each end.

- **Initialize Unicorn registers with scalar writes.** Unicorn 2.1.0 exposes `reg_write_batch` as a no-op. A readback caught the empty register state before debugging the CPU model.

- **Parenthesize each comparison in a bitwise conjunction.** Fiat parses comparisons after `&`. The RV64 branch guard needed `fits(13, delta) & ((delta & 1) == 0)` to reject aligned offsets outside the short range. Trace one case on each side of a guard.

- **Run the Tile IR reader before trusting a structural corpus.** A decoder sharing the generated schema accepted a ZigZag `cat` dimension and rank-changing `broadcast`. NVIDIA's reader exposed both. Check a complete typed module and capture version-specific record bytes from the external writer.

- **Build the pinned Tile IR oracle with CMake 3.31 or newer.** The tested NVIDIA snapshot also needed `CMAKE_DISABLE_PRECOMPILE_HEADERS=ON` and an explicit MLIR Arith dependency for the standalone build. Both changes belong in the temporary oracle build configuration.

- **Guard recursive varint encoding on a known nonzero continuation.** Tile IR section lengths can be forward references. `if rest != 0` enters the one-byte path while the length is unknown. An `else` that recurses on an unknown length exhausts the rule-nesting limit before the first round can settle.


- **Resolve standalone Metal tools through the compiler driver.** `xcrun --sdk macosx metal -print-prog-name=metal-tt` found the toolchain component when `xcrun --find metal-tt` failed. Use `metal -x ir -S -emit-llvm` to check raw AIR and `metal-validate` on the linked library or native archive.
- **Review REPL state changes through live inputs.** Editing an include between queries exposes stale inspection, and an oversized PTY paste exposes partial staging. A successful cold suite alone misses both.
- **Keep kernel metadata in signal context copies.** The x86-64 signal frame stores XSAVE metadata beside the x87/SSE register bytes. Overwriting the entire legacy area made Rosetta reject `rt_sigreturn`. Copy only the register area and verify a SIMD value across separate cells.
- **A Docker guest can read ahead on scripted input.** Give the QEMU launcher a dedicated pipe and forward one line at a time through the guest's `:quit`. This leaves following commands for the host REPL. Keep direct terminal inheritance for interactive guests.

- **Exercise terminal editing through a PTY.** Pipes cannot catch cursor, paste or terminal-mode bugs. On Darwin, termios may report the transient `PENDIN` bit after returning to canonical mode with input queued. Compare the restored settings with that bit masked.
  - Learned while testing the Fiat REPL (`#32`).

- **Use ghost memory for forward references to module-wide counts and flags.** AIR's type and block tables read final values with `last(table[index])`. Indexed slots retain structural facts across labels and give the bootstrap and self-hosted assembler the same inputs.

- **Fuzz harnesses that catch `Exception` hide crashes in the lab.** `spikes/twins.py` counted unexpected Python exceptions in `odd` without failing the exit code, so `fits(0, 0)`, `arg(unknown)` and `file(123)` crashed `seed/lab.py` with `ValueError`/`TypeError`/`AttributeError` while `seed/fiat0.c` handled them cleanly.
  - Do: add explicit edge-case conformance tests in `tests/cases.txt` for every built-in function's domain boundaries (unknowns, wrong types, non-positive widths). Do not rely on fuzzing alone to catch unhandled exceptions.
  - Learned during M0 handoff review.

- **Linux `_start` `argv` walks straight into `envp` without an `argc` check.** In `lib/linux.fi`, `dev.arg(i)` indexed `[sp + 8 + i*8]` without checking `i < argc` (`[sp + 0]`), so `arg(i)` for `i > argc` returned `envp` pointers instead of `0`.
  - Do: always bounds-check `i` against `argc` (unsigned `jae`) in startup shims, and test out-of-range indices.
  - Learned during M0 handoff review.

- **Cancel CI in-progress only on pull requests, never on `master`/`main`.** Cancelling in-progress runs on the default branch starves branch-level checks when commits land quickly.
  - Do: set `cancel-in-progress: ${{ github.event_name == 'pull_request' }}` in `.github/workflows/ci.yml`.
  - Borrowed from `yrashk/ycxx`.

- **Never zero an `out` struct before reading potentially aliasing inputs in Lira.** `eval_expr` passed `out == a` to `eval_binary`, which called `val_zero(out)` before reading `a.st`, causing 30/93 conformance cases to return `unknown` at once.
  - Do: read all input fields (or only zero `out` on error/unknown exit paths) whenever an output pointer may alias an input pointer.
  - Learned during M1 (`src/expr.fi`).

- **Lira `div`/`rem` are unsigned.** Fiat's expression `/` and `%` are signed truncating toward zero (with `INT64_MIN / -1` wrapping).
  - Do: handle signs explicitly around Lira `div`/`rem`. For variable shift counts use `shlv`/`shrv`/`sarv` (count mod 64, SPEC 7, `#137`); `src/` still loops 1-bit shifts from before they existed.
  - Learned during M1 (`src/expr.fi`).

- **Memoized ratchet floors must be stored relative to the cell, not by absolute cell index.** In `seed/fiat0.c` `--session`, storing `Sym*` (`^<cell>.0`) in a memo entry leaked ratchet floors onto unrelated cells whenever an edit shifted cell indices.
  - Do: store only the invocation suffix (`.0`, `.0.1`) in memo entries and resolve `^<current_cell><suffix>` on replay; in `--probe`, reset all floors touched during a probe before the next query.
  - Learned during post-M2 `seed/lab.py` retirement.

- **An untyped wildcard pattern `v` silently matches a register of another class as an integer.** Because every register is a typed integer (`let rax : reg = 0`), a general rule like `rule mov d:reg32, v` silently matched `mov eax, rax` as `mov eax, 0` until explicit `assert 0` mismatch guards were added (`rule mov d:reg32, s:reg => assert 0, ...`).
  - Do: add explicit class-mismatch rejection rules for every immediate-taking instruction with multiple register widths, and include negative cases in `spikes/isa_diff.py`.
  - Learned during M4 (`lib/x64.fi`).

- **Check native library register names against Lira's `r0`–`r6` / `s0`–`s4` before finalizing.** Naming AArch64 32-bit FP registers `s0`–`s31` broke `lib/lira-a64.fi` (`s0 decreed twice`). Naming them `f0`–`f31` (alongside `d0`–`d31`) avoids the collision cleanly.
  - Learned during M4 (`lib/a64.fi`).

- **Inside a rule body, `$` is the start of the rule invocation, not the mid-rule byte cursor.** In `lib/elf-obj.fi`, calling `obj.rel $ - text_start` after `emit 1, 0xE8` recorded the relocation at the `0xE8` opcode byte instead of the 4-byte displacement, causing a runtime segfault after linking.
  - Do: compute explicit offsets from `$` (e.g. `($ + 1) - text_start`) when emitting multi-part instructions with relocations inside one rule.
  - For a shape that reuses an operand, test a top-level `($ + 1)` and the same expression inside a rule body. The top-level occurrences start at separate statement positions. Both occurrences in the rule body share its invocation position (`#79`).
  - Learned during M5 (`lib/elf-obj.fi`).

- **The default ad hoc signing identifier depends on the filename.** Omitting `--identifier` made the macOS self-host stages differ even though Fiat emitted identical Mach-O bytes.
  - Do: use a fixed identifier and `--timestamp=none`. Compare the signed executables across build stages.
  - Learned during M5 (`make selfhost` on Apple silicon).

- **`arena_alloc` slow path clobbers `r5`/`r6` on x86-64 (`sys.mmap`).** Holding live values in volatile `r`-registers across `call arena_alloc` works until an arena crosses 1 MiB and triggers `DEV_MEM`, which zeroes `r5` (`r9`, `mmap` offset) and `r6` (`r10`, `mmap` flags).
  - Do: push any live volatile values on the stack (or keep them in `s0`–`s4`) across `call arena_alloc`.
  - Learned during Wave 4 (`src/exec.fi:460` caught via `fiat0 --why`).

- **Later rules win (`SPEC.md` §3.2): write general `v` forms before typed `:reg` forms.** Putting `rule add d:reg, v` after `rule add d:reg, s:reg` shadows the register form because a `:reg` name is also an expression.
  - Do: always declare the untyped immediate rule first and the `:reg`-constrained rule second.
  - Learned during Wave 4 (`lib/lira-wasm.fi`).

- **In rule patterns, `x : y` is parsed identically to `x:y` (capture `x` of class `y`).** Because spaces only separate tokens in Fiat's lexer, writing `rule field f : ty` captures `f` with class `ty` instead of matching a literal `:` separator followed by `ty`.
  - Do: use `::` (two colons) or `,` as literal separators between two captures in rule patterns (e.g. `rule field f :: ty`).
  - Learned while building `lib/types.fi` (`#24`).

- **Intercepting new directive keywords in `load()` breaks rule bodies that use the same word as a parameter.** `load()` runs before block parsing, so matching `with` there intercepted `with t` inside `rule x.jz with, without, t` (`lib/x64-on-a64.fi`).
  - Do: handle top-level directives like `with "path"` in `parse()` / `parse_blocks()` under `!inner` (using `Line.w.file` / `LINE_FILE` for relative paths) so rule bodies remain unaffected.
  - Learned during issue #26 (`with "path"`).

- **Use the ordinary CLI as the cold oracle for session tests.** A fresh or reset `--session` can reuse cells between settling rounds. Run the existing conformance cases through the session path first, then compare edit sequences against `build/fiat IN OUT` with memo disabled. A comparison between two session builds can miss the same bug on both sides (`#56`, `#59`).

- **Assemble the standalone probes after changing the context layout.** `spikes/memcheck.fi`, `spikes/lexdump.fi` and `spikes/blockdump.fi` include `src/state.fi` directly. Linux runs the probes. On macOS, build their x64 and arm64 binaries to catch missing configuration declarations before CI.

- **Overlay rules with untyped immediate captures (`v`) outrank library `:reg` rules.** An overlay defining `rule add d:reg, v | v == 0 => fill 0` without a higher-ranked `rule add d:reg, s:reg` after it matches `r6` (`rax == 0` on x86-64) or `r0` (`x0 == 0` on AArch64) as `v == 0`. Always follow every immediate-taking overlay rule with a `:reg` rule dispatching directly to native rules (not `next`, which hits the overlay's immediate rule), and follow every immediate-taking shape (`mov; add d, v`) with an unconditional `:reg` shape (`mov; add d, r:reg`).
  - Learned while building `lib/opt-{x64,a64,rv64}.fi` and proved with `spikes/opt_check.py`.

- **Always test Z3 SMT provers with zero-numbered Lira registers (`r6` on x64, `r0` on a64) and verify register maps against `lib/lira-*.fi`.** `tools/prove.py` had `'r6': 10` (`r10`) instead of `0` (`rax`), which went unnoticed until `spikes/opt_check.py` added explicit `r6` aliasing cases.

- **A reserved scratch alias needs an arm that can settle.** A forward immediate can briefly exceed the signed-32 range and then fit once its instruction grows. Keep the reserved destination in the longest arm that preserves it, and test the forward-reference boundary before trusting a rejection guard (`#79`).

- **Fiat `&` evaluates both sides (no short-circuiting).** Writing `if known(g[r]) & (g[r] == v)` evaluates `g[r]` even when unset and fails in the final round (`SPEC.md` §6). Always nest `if known(g[r])` before reading `g[r]`.
  - Learned while building `lib/opt-ghost.fi`.

- **A bare word in a rule pattern is a capture.** `rule def x = const c` matched every three-token `def`. Quote words that must match literally: `rule def x = "const" c`. Lowering looked plausible until the disassembly showed every definition taking the last rule. Disassemble the first program a new library produces.

- **A multi-token capture is substituted in parentheses** (`SPEC.md` §4). `ssa.each h ps` received `((a, b))`, and `def x : "i8" = a` forwarding `def x = a` turned `const 5` into `(const 5)`. Put a comma before a captured list (`ssa.each h, ps`), and capture the op word on its own (`def x : "i8" = o a, b`). For a fresh name inside a rule, use a rule-private local (`.k`): `x.k` is one token, not `x` plus `.k`.

- **Compute test answers with the reference interpreter, not by hand.** Four of seven hand-written SSA answers were wrong while all four targets agreed. Write the interpreter from the meanings first and let it set `; expect:`. For new programs, also check the answer with an independent few lines of Python.

- **A prover that has run silently for minutes is stuck on one query.** Print each case with its time (`-v`), find the slow one, and look at both sides after `z3.simplify`. In `spikes/prove_ssa.py`, a reload came back as concatenated bytes and a 64-bit multiply then defeated bit-blasting. Keeping whole values in a shadow fixed it, and narrow results proved fast once split into their low bits and their sign-extended form.

- **An expected value that is a sum can hide a wrong implementation.** `examples/ssa-native` first summed five leading-zero counts, and two deliberately broken x86-64 versions (`xor 62`, `xor 60`) still gave 230: inputs 0 and 63 are complements, so their errors cancel. Make each result land in its own digits (`((c4*100 + c3)*100 + ...)`), and break each implementation once to see the test fail (AGENTS.md rule 4).

- **A rule the decoder never learned fails as "cannot decode", not as a missing rule.** `fiat --probe` listed `rule shl d:reg, "cl"` with `"`, `W:cl` (a capture), `"`, so x86-64 `shl d, cl` and `mov d, ["rip" + t]` never decoded and the first proof through them failed. Check `fiat --probe LIB </dev/null | grep 'RULE HEAD'` when a new native form will not decode.
  - Learned during `#137`.

- **`--probe` reads only the named file, not its includes.** The decoder learned 128 of 607 AArch64 rules because `lib/a64.fi` includes `gen/a64-ext.fi`. Flatten includes before probing (`tools/fm/dis.c` does), and when a decoder misses a rule, count what it learned first.
  - Learned during `#108`.

- **Read the architecture's pseudocode before matching an emulator.** AArch64 alignment meanings were tuned twice to Unicorn and QEMU before `AArch64.UnalignedAccessFaults` in the A64 XML settled them (FEAT_LSE2, 16-byte rule). Emulator disagreements with the pseudocode are quirks to skip by name, not the meaning to write.
  - Learned during `#108`.

- **Find a QEMU fault in a long test program with `-d exec,nochain,in_asm`.** The last block executed names the faulting statement; drop that block and rerun rather than bisecting by hand (`mcheck.faulting_statement`).
  - Learned during `#108`.

- **Ignore undefined bits, not whole words.** The QEMU tier of `mcheck` dropped a dump slot when the runs with `undefined` as 0 and as all-ones differed, so one undefined x86 flag left all of RFLAGS unchecked; a planted carry bug passed 300 tests. Compare `(got ^ want) & ~(want ^ alt)`, and plant a mistake in each new kind of state before trusting a tier.
  - Learned during `#108`.

- **Run long gates on a snapshot of the tree.** Simulated Fiat reads `lib/` at run time, and a rebase or edit mid-run changes what it assembles; `wave7` reads source line numbers at run time too. Copy `src/`, `lib/`, `tools/` and the binary to a scratch directory first (the x86-64 sim gate took 18 minutes).
  - Learned during `#108`.

- **Freeze the reference and its fixture before fanning out port agents.** Four agents wrote `--dump-model` while the Python reference and `tests/model/kinds.fi` were still changing; each round of reference fixes meant re-briefing all four. Commit the reference, the fixture and the checker first, then brief once.
  - Learned during `#143`.

- **Never encode a kind in an id string.** Provenance consumers told shapes from rules by the `shape@` prefix; when ids became the model's `head@hash`, `optcheck` broke silently until the gate. Give records an explicit field (`"kind"`) and test on it.
  - Learned during `#143`.

- **Time a refactor against its own old binary, interleaved.** With five agents and a gate on one machine, the ratio-to-`fiat0` baseline flagged the refactored Rust port 1.55x slower on a64; an interleaved A/B against the saved pre-change binary showed it 0.84x. Save the binary before starting and use `tools/port_perf.py --against OLD PORT`. When even that is noisy, count instructions: `valgrind --tool=cachegrind --cache-sim=no` (or `lackey --basic-counts=yes`) is deterministic to about 2%; the C and TS agents settled their doubts that way (`#157`).
  - Learned during the idiomatic pass of the ports.

- **Splitting a hot function to add a hook costs instructions.** Adding L3 trace hooks, the C port first moved `exec`'s statement body into its own function: +0.5% instructions on rv64 from lost inlining. Keeping one function with a null check before and after cost 0.15%. Measure hooks in hot paths with cachegrind `Ir`, not wall time.
  - Learned during L3 queries.

- **Clear `__pycache__` after planting a break in a Python file.** Restoring a planted `RDN`/`RUP` swap with `cp` in the same second, at the same size, left a stale `.pyc`, and the clean code then "failed" the gate. Delete `__pycache__` after each plant and each restore (or run with `PYTHONDONTWRITEBYTECODE=1`).
  - Learned during L5.

- **Kill a learner's process group, not its parent.** `fiat-py --rule-db` spreads probes over a `multiprocessing` pool; killing the parent left four workers running for an hour on a deleted snapshot, and every later timing on the machine was off by 2x. Start long learners with `setsid` and stop them with `kill -- -PGID`, or check `ps` for orphans before timing anything.
  - Learned during `#142`.

- **Learn the ISA databases with a compiled port first.** On `lib/{rv64,a64,x64}.fi` the C, C++, Rust and TypeScript ports take 2–16 minutes each; the Python reference takes about an hour for rv64 alone under load. Settle design questions (here, which biases to try) on the C port's databases and `ruledb_check --lib --db`. The reference learns `tests/ruledb/mini.fi` only (owner decision during `#142`); its ISA encoders are checked on the C port's databases.
  - Learned during `#142`.

- **Run `make lexer` when a generated library grows substantially.** Inline properties pushed the SIMD source past 1 MiB. The two lexer fixtures reported different hashes because they stopped on short input buffers (#212). Check the read limit and token counts before debugging token classification. Both fixtures now fail above 4 MiB.

- **Split packed arithmetic proofs at output lanes.** Wide NEON multiply-subtract and absolute differences timed out when Z3 had to rediscover the same lane boundaries inside a packed subtraction. Extract each operand lane before multiplying or taking the absolute value, simplify the extracts and check each output lane independently. Include the preserved half of narrowing writes. Learned during #242.
