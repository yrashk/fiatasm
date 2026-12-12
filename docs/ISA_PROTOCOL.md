# ISA Contribution Protocol & Agentic Playbook

To add instructions or an ISA to Fiat, choose the track that fits your change and open a pull request against `master`.

Read [`AGENTS.md`](../AGENTS.md), [`STATUS.md`](../STATUS.md), [`DECISIONS.md`](../DECISIONS.md) and [`docs/LESSONS.md`](LESSONS.md) before starting.

For an existing instruction, check [bug priorities](BUG_PRIORITIES.md) first. Wrong bytes for a supported operand combination are P0, even when the rest of the ISA passes.

## 1. Choose a track

| Track | Scope | Files touched | Gate |
|---|---|---|---|
| **A. Missing coverage** | New instructions, addressing modes, register classes or extensions for an existing ISA (`x64`, `a64`, `rv64`, `wasm`, `ebpf`) | `lib/<isa>.fi`, `docs/isa/<isa>.json`, oracle spike (e.g. `spikes/isa_diff.py`), `STATUS.md` | `make check` (`ALL GREEN`), `tools/isa_coverage.py --check`, 0 oracle diffs, negative cases rejected, disassembler round-trip |
| **B1. New target ISA** | Fiat emits code for a new ISA (CPU, VM or GPU) | `lib/<isa>.fi`, `docs/isa/<isa>.json`, `tools/lint.py`, `spikes/<isa>_check.py`, `Makefile`, `STATUS.md`, `README.md` | `make check` (`ALL GREEN`), `tools/isa_coverage.py --check`, 0 oracle diffs, real program validated/executed, core bytes unchanged |
| **B2. New host ISA** | Fiat itself runs and self-hosts on a new CPU | Track B1 + `lib/lira-<isa>.fi`, `src/fiat-<isa>.fi`, `spikes/semantics.py`, `tools/prove.py`, `Makefile`, `STATUS.md`, `README.md` | Track B1 + 6,696+ semantics cases, 99+ conformance tests, byte-identical self-host & cross-build matrix |

Finish Track B1 and merge (or green-check) it before starting Track B2. Any machine can be a target; only a CPU-like machine with registers, jumps and addressable memory can be a host (`GROWTH.md` §1).

---

## 1a. Formal ISA specification & coverage manifests (`docs/isa/*.json`)

Every implemented and planned ISA has a formal Schema v2 JSON manifest in `docs/isa/<isa>.json`, extracted directly from authoritative upstream machine-readable specifications via [`tools/extract_isa_spec.py`](../tools/extract_isa_spec.py):

- **x86-64** (`docs/isa/x64.json`): Intel XED (`intelxed/xed`, Apache-2.0)
- **AArch64** (`docs/isa/a64.json`): Arm Machine Readable Architecture XML (`ISA_A64_xml_A_profile`)
- **RISC-V 64** (`docs/isa/rv64.json`): RISC-V International (`riscv/riscv-opcodes`)
- **WebAssembly 2.0** (`docs/isa/wasm.json`): W3C WebAssembly Core Specification (`WebAssembly/spec`)
- **Metal AIR** (`docs/isa/air.json`): LLVM 13.0.1 Language Reference instruction catalog
- **eBPF** (`docs/isa/ebpf.json`): IETF RFC 9669 (`rfc9669.txt`)
- **SPIR-V** (`docs/isa/spirv.json`, planned): Khronos `SPIRV-Headers` (`spirv.core.grammar.json`)
- **CUDA Tile IR** (`docs/isa/tileir.json`): NVIDIA `cuda-tile` (`BytecodeOpcodes.td`, `Ops.td`, `AttrDefs.td`)

Each manifest records `schema_version: 2`, `status` (`implemented` / `planned`), `spec_source`, `manuals` (official titles, revisions, URLs), `oracle`, `register_classes`, `mnemonic_aliases` / `pseudo_rules`, and `families[].instructions` (the full formal instruction catalog per extension/family).

Coverage is computed **dynamically** by intersecting `lib/<isa>.fi` against `docs/isa/<isa>.json` using [`tools/isa_coverage.py`](../tools/isa_coverage.py) (100% offline):

```sh
python3 tools/isa_coverage.py                         # Markdown summary across implemented & planned ISAs
python3 tools/isa_coverage.py --detail <isa>          # Per-family coverage breakdown (%)
python3 tools/isa_coverage.py --missing <isa>         # Formal missing mnemonics (supports --family, --limit)
python3 tools/isa_coverage.py --forms <isa>           # Exact operand-form signatures extracted from lib/<isa>.fi
python3 tools/isa_coverage.py --check                 # Strict offline schema & parity gate (run by `make lint`)
python3 tools/isa_coverage.py --json                  # Machine-readable coverage + operand-form report
python3 tools/extract_isa_spec.py --all               # Regenerate formal manifests from upstream specs
```

`--check` enforces zero drift: every library in `tools/lint.py` must have an `implemented` manifest, every public `rule` head in `lib/<isa>.fi` must map (directly, via `mnemonic_aliases`, or via `pseudo_rules`) to a formal instruction in `families[].instructions`, and `register_classes.implemented` must match `lib/<isa>.fi` exactly. For a shape that starts with an instruction, its first mnemonic is the head.

---

## 2. Hard invariants (all tracks)

1. **Do not change the core.** `seed/fiat0.c` and portable core files in `src/` must not be modified to add an ISA or instruction. If a feature appears to require a core change (see `GROWTH.md` §5), stop and open or reference an issue labelled `status:needs-decision`.
2. **Preserve byte identity.** Existing binaries (`build/fiat-x64`, `build/fiat-a64`, `build/fiat-rv64`, `build/fiat.wasm`, `build/fiat-macos-arm64`) must remain byte-identical unless the PR explicitly fixes a verified encoding bug.
3. **Cite every encoding rule (`@from`).** Every native `.fi` library opens with a `;` header comment (purpose, layer, coverage, register/ABI invariants). Every native encoding `rule` carries `@from "<Manual>, <Section>"` from an official architecture manual, checked by `tools/lint.py`. Non-obvious rules carry `@says`. Never invent a citation; never merge a PR with `@todo "source"` on encoding rules.
4. **Black-box oracles only (`AGENTS.md` #8).** External assemblers, disassemblers and validators (`gas`, `nasm`, `llvm-mc`, `fasmg`, `objdump`, `wasm-validate`, `spirv-val`, `tileiras`) may be executed as black-box oracles only. Never copy or translate their source code.
5. **Never mis-encode silently.** Wrong register classes, out-of-range immediates, unaligned offsets or architecturally forbidden operands (such as `rsp` as an x86-64 SIB index) must fail assembly with `no rule` or `assert`.
6. **Respect Fiat's rule semantics (from `docs/LESSONS.md`):**
   - **Later rules win (`SPEC.md` §3.2):** declare general untyped immediate rules *before* `:reg`-constrained rules under the same mnemonic.
   - **Guard class mismatches:** every register is a typed integer, so an untyped wildcard `v` matches a register of another class as an integer. Add explicit `assert 0` rejection rules for mismatched register classes on every immediate-taking instruction with multiple register widths.
   - **Avoid Lira register-name collisions:** do not name native registers `r0`–`r6`, `s0`–`s4`, `ctx`, `t0` or `t1` if the ISA may underlie `lib/lira-<isa>.fi` (e.g. `lib/a64.fi` names 32-bit FP registers `f0`–`f31`, not `s0`–`s31`).
   - **`|` vs `if`:** use `|` arms (shortest/tightest first) for variable-width encodings and forward-reference relaxation (ratcheted); use `if` for semantic conditions (not ratcheted).
   - **`$` is rule-invocation start:** inside a rule body, `$` is the cursor at rule entry, not the mid-rule byte offset.
   - **Pattern separators:** `x : y` parses as typed capture `x:y`; use `::` or `,` for literal separators between captures.
   - **Disassembler hygiene:** prefix internal helper rules consistently (e.g. `x.`, `a.`, `rv.`) and confirm the disassembler (`build/fiatm dis`) round-trips the instruction stream.

---

## 3. Track A: Contributing missing coverage to an existing ISA

1. **Scope and claim.** Run `python3 tools/isa_coverage.py --missing <isa>` to pick a concrete missing family or instruction set. Find or open a GitHub issue (`area:isa`, `kind:feature` or `kind:bug`), claim it per `AGENTS.md`, and branch from `master`: `git checkout -b isa/<arch>-<scope>`.
2. **Verify baseline.** Run `make fiat0 && make lint && make conform` plus the ISA's existing check (`make isa` for `x64`/`a64`, `make wave3` for `wasm`/`ebpf`, or `make fiat` for `rv64`).
3. **Audit existing library.** Read `docs/isa/<isa>.json` (for authoritative manual URLs and current families) plus the header, register classes, helper encoders and mismatch guards in `lib/<isa>.fi`. Follow its exact operand syntax, mnemonic naming and helper conventions.
4. **Implement encoding rules.**
   - Add new register classes (if needed) without colliding with Lira names.
   - Add encoding rules with `@from` and `@says`, ordering general immediate forms before register/memory forms.
   - Add explicit `assert` range/alignment checks and class-mismatch rejection rules.
   - Update the file's top header comment and `docs/isa/<isa>.json` (`register_classes` or `mnemonic_aliases` if new classes/aliases were added; family coverage percentages update automatically from `lib/<isa>.fi`).
5. **Add differential oracle and negative tests.**
   - Add positive `(fiat_stmt, oracle_stmt)` pairs to `spikes/isa_diff.py` (for `x64`/`a64`) or the ISA's oracle spike (`spikes/wave3_check.py`, or a dedicated `spikes/<isa>_diff.py` wired into `Makefile` `CHECKS`).
   - Exercise boundary values: `0`, `1`, `-1`, min/max signed and unsigned immediates, high/extended registers (`r8`–`r15`, `x16`–`x30`, `x31`/`xzr`), special encodings (`rsp`/`rbp`/`r12`/`r13`), and PC-relative / label targets where applicable.
   - Add negative cases (`X64_BAD`, `A64_BAD` or equivalent) proving invalid register widths, out-of-range immediates, unaligned offsets and forbidden registers are rejected.
   - Confirm the disassembler round-trips all added forms cleanly (no unexpected raw-byte fallback where decoding is supported).
6. **Verify tests can fail (`AGENTS.md` #4).** Break one emitted bit or remove one mismatch guard temporarily, confirm the oracle/negative test fails, then restore it.
7. **Run full gate.** Run `make check` (which runs `make lint`, including `tools/isa_coverage.py --check`) and confirm it ends `ALL GREEN`. Update `STATUS.md` if the library's documented coverage changed.

---

## 4. Track B1: Contributing a new target-only ISA

1. **Scope and oracle check.** Open/claim an issue (`area:isa`, `kind:feature`) and branch `isa/new-<isa>`. Identify the independent black-box oracle (assembler + disassembler, validator, or emulator). If the oracle is proprietary or unavailable on Ubuntu 24.04 CI, label the issue `status:needs-decision` and wait for owner sign-off.
2. **Create `lib/<isa>.fi`.**
   - Open with a header comment: purpose, layer, coverage, register/encoding invariants.
   - Define register/type classes (`let ... : reg = ...`).
   - Write internal format helpers and public instruction rules, every rule carrying `@from` (and `@says` where non-obvious).
   - Use `|` arms (shortest first) for variable-length encodings or branch relaxation, and `assert` for range/alignment/validity invariants.
3. **Register in `tools/lint.py` and finalize `docs/isa/<isa>.json`.**
   - Append `lib/<isa>.fi` to `DEFAULT_FILES` in `tools/lint.py`.
   - If a planned manifest already exists in `docs/isa/<isa>.json`, switch `status` from `"planned"` to `"implemented"`, set `library: "lib/<isa>.fi"`, and populate `register_classes.implemented` / `mnemonic_aliases`. Otherwise add an upstream extractor to `tools/extract_isa_spec.py` and run `python3 tools/extract_isa_spec.py <isa>`.
   - Verify `make lint` passes (both `tools/lint.py` and `tools/isa_coverage.py --check`).
4. **Create oracle + execution spike (`spikes/<isa>_check.py`).**
   - Differential check: assemble every mnemonic and operand form with Fiat and the independent oracle, comparing disassembly or validated output (0 diffs).
   - Negative check: assemble invalid operand combinations and assert Fiat rejects every one.
   - End-to-end program: assemble a non-trivial program (loops, branches, memory or compute) and run or validate it on the target runtime/emulator/validator.
   - Where applicable, verify the disassembler round-trip.
5. **Wire into build and CI.**
   - Add a `<isa>` target in `Makefile`, include it in `CHECKS` and `.PHONY`.
   - If CI needs an open-source toolchain/emulator package, add it to `.github/workflows/ci.yml` and note it in the `Makefile` top comment.
6. **Verify tests can fail and run full gate.** Break one encoding once to confirm `spikes/<isa>_check.py` catches it, restore, then run `make check` (`ALL GREEN`).
7. **Update docs.** Add the library to `STATUS.md` (Libraries) and `README.md` (Repository table).

---

## 5. Track B2: Contributing a new host (self-hosting) ISA

Complete Track B1 first. Then:

1. **Write `lib/lira-<isa>.fi`.**
   - Include `lib/<isa>.fi`.
   - Document the ABI register mapping in the header: `r0`–`r6` (volatile C-ABI args/return), `s0`–`s4` (callee-saved), `ctx` (callee-saved device table), `t0`/`t1` (lowering scratch, never named by portable Lira), `sp`/`lr` and stack alignment.
   - Lower every Lira operation in `SPEC.md` §7 and every OS syscall needed by `lib/linux.fi` (or a new OS adapter implementing device slots 0–6/8 per `SPEC.md` §8).
   - Define format constants (e.g. `ELF_MACHINE`).
2. **Add semantics verification (`spikes/semantics.py`).**
   - Add register mapping and Unicorn (or equivalent emulator) configuration for `<isa>`.
   - Run `make semantics`: all 6,696+ cases must pass with 0 failures.
3. **Add formal SMT proofs (`tools/prove.py`).**
   - Add the `<isa>` instruction decoder and Lira register map to `tools/prove.py`.
   - Run `python3 tools/prove.py --arch <isa>` and require `unsat` for the operand cases. Check the traced arm coverage and report any deferred arms.
   - Run `python3 spikes/prove_models.py --arch <isa>` to check the decoder's register, memory and control-flow results against Unicorn.
4. **Create `src/fiat-<isa>.fi`.**
   - Compose `lib/lira-<isa>.fi`, `lib/std.fi`, format (`lib/elf.fi` or equivalent), OS adapter (`lib/linux.fi` or equivalent), and `src/main.fi`. Portable core files in `src/` remain unchanged.
5. **Bring-up ladder.**
   - Assemble and run `lux`, then `lexer`, then `build/fiat-<isa>`.
   - Run `python3 tests/run.py <emu> build/fiat-<isa>`: all conformance tests (99/99+) must pass.
6. **Wire self-host and cross-build matrix (`Makefile`).**
   - Add `build/fiat-<isa>` to `fiat` (conformance) and `cross` (every existing host builds `fiat-<isa>`, and `fiat-<isa>` builds every existing host and itself; `cmp` verifies byte identity across all routes).
7. **Run full gate and update docs.**
   - Update `docs/isa/<isa>.json` (`kind: "host"`, `lira_library`, `oracle.semantics_spike`, `oracle.smt_prover`).
   - `make check` must end `ALL GREEN`.
   - Update `STATUS.md`, `README.md`, and `DECISIONS.md` (if any ABI/format/tooling decisions were made).

---

## 6. Agentic execution playbook

Use these steps for all three tracks.

### Phase 0 – Preflight
1. Read `AGENTS.md`, `STATUS.md`, `DECISIONS.md`, `docs/LESSONS.md`, and this file.
2. Check open issues (`gh issue list -R yrashk/fiatasm`); claim the target issue or open a new one. Do not touch `status:needs-decision` issues without owner sign-off.
3. Create a clean feature branch from `master`.
4. Run `make fiat0 && make lint && make conform` to confirm a green baseline.

### Phase 1 – Design before editing
1. Inspect `docs/isa/<isa>.json` (or run `python3 tools/isa_coverage.py --missing <isa>`) alongside `lib/<isa>.fi` (or `lib/rv64.fi` / `lib/a64.fi` / `lib/x64.fi` as templates) and the oracle spike.
2. List every mnemonic, operand class combination, immediate/offset constraint, `@from` manual citation, and negative rejection case before writing rules.
3. Verify no register name collides with Lira (`r0`–`r6`, `s0`–`s4`, `ctx`, `t0`, `t1`) and no core change is needed.

### Phase 2 – Tight inner loop
1. Implement one cohesive instruction family at a time, updating `docs/isa/<isa>.json` alongside `lib/<isa>.fi`.
2. After each family, run the fast inner loop:
   - `make lint` (runs `tools/lint.py` and `tools/isa_coverage.py --check`)
   - `make isa` (or `python3 spikes/<isa>_check.py`)
3. When debugging a mismatch or rule-selection surprise, run `build/fiat0 --why <offset|line>` and `build/fiat0 --listing` before guessing (`AGENTS.md` #11).
4. Once tests pass, intentionally break one encoding bit or mismatch guard, verify the test fails, then revert the break (`AGENTS.md` #4).

### Phase 3 – Full gate
1. Run `make check` and confirm it ends `ALL GREEN`.
2. Inspect `git status` and `git diff --stat`:
   - Confirm no stray files, no unintended edits to `seed/` or portable `src/` core files.
   - Confirm all paths in docs/comments are repo-relative and free of AI provider links or session trailers (`AGENTS.md`).

### Phase 4 – PR delivery
1. Commit logical, well-scoped commits with terse, imperative commit messages (referencing `#N`).
2. Push the branch and open a Pull Request against `master` using `.github/pull_request_template.md`:
   ```sh
   git push -u origin <branch>
   gh pr create --base master --head <branch> --title "<concise title>" --body-file <pr-body.md>
   ```
   (If push access is unavailable, leave the branch committed locally and report the exact push command to the user.)
3. Update the linked issue with the PR URL and current status. Keep `status:claimed` until merged or handed over. If stopping incomplete, open a Draft PR or post a handover comment on the issue and remove `status:claimed`.

### Escalation / stop conditions
Stop and ask the owner (labelling the issue `status:needs-decision`) rather than improvising when:
- A new ISA or instruction requires a change to `SPEC.md`, `seed/fiat0.c`, or portable `src/` core files.
- The only available oracle is proprietary or cannot run in CI.
- Official ISA documentation is ambiguous or self-contradictory on bit layouts or opcodes.
- Existing target binaries change bytes unexpectedly.

---

## 7. PR delivery requirements

Every ISA PR must include (matching [`.github/pull_request_template.md`](../.github/pull_request_template.md)):

- **Track & scope:** `Track A`, `Track B1`, or `Track B2`, linked issue (`Closes #N` / `Refs #N`), and list of added instruction families or ISA layers.
- **Coverage manifest:** updated or new `docs/isa/<isa>.json` passing `python3 tools/isa_coverage.py --check`.
- **Authoritative manual(s):** exact manual title(s), revision/version and official URLs cited in `@from` and `docs/isa/<isa>.json`.
- **Oracle evidence:** exact tool/version used as black-box oracle, count of positive forms verified (0 diffs), count of invalid forms rejected, disassembler round-trip status, and (for Track B2) `spikes/semantics.py`, `tools/prove.py` and cross-build `cmp` results.
- **Gate confirmation:** `make lint` clean, `make check` ends `ALL GREEN`, core bytes unchanged.
- **Clean artifacts:** repo-relative paths only, no copied third-party assembler source, no `@todo "source"` on encoding rules, no AI attribution or session trailers.
