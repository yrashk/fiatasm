# Meanings and How They Are Checked

See [whole-function meanings](FUNCTIONS.md) for the standalone `.meaning` language and `fiatm synth --target`.

A rule says which bytes a statement becomes. A **meaning** says what the statement does to the machine. Fiat's cores skip meanings, so they never change a byte. Tools read them: a simulator runs programs on them, a prover proves Lira lowerings and optimizations from them, and a lifter turns machine code back into Lira with them. [`SPEC.md`](../SPEC.md) §15 is the normative language; this guide explains the idea and, mostly, how we know the meanings are right.

## 1. What a meaning looks like

A meaning follows its rule:

```fiat
rule add  d:reg, a:reg, b:reg => rv.r 0x00, 0, 0x33, d, a, b
means d = a + b
```

A library declares the state its meanings touch: register files, slices of them and named scalars such as x86 flags.

```fiat
state reg[32] zero 0            ; reg 0 reads 0 and ignores writes
state cf : 1                    ; an x86 flag
slice wreg = reg[0:32] write zext
```

The meaning language is small: assignments, `store`, `pc = E`, `if` ... `else` ... `end`, `trap "why"`, and 64-bit wrapping expressions with a few builtins (`load`, `sext`, `ult`, `mulh`, `udiv128`, `clz`, `crc32`, IEEE 754 arithmetic). Where a manual leaves a result undefined (many x86 flags), the meaning says `undefined`. Tools then either refuse to depend on it or try it both ways (§4.4).

Portable Lira statements have meanings too, in `lib/lira-means.fi`, so `add r0, r1` and its lowering on each ISA can be compared.

Coverage today: RV64IM with F/D/A/Zb*; AArch64 integer, scalar FP and the generated ARMv8.0–8.7 rules; x86-64 integer, flags, SSE2 scalar and packed FP, MXCSR, plus the generated scalar extensions (BMI1/2, CRC32, `cmpxchg`, ...). SIMD files (`a64-simd`, VEX/AVX) have none yet.

The [LLVM library](LLVM.md#resolved-meanings) covers 67 core instruction IDs under explicit operand and runtime assumptions. Run `make llvmcheck` to check the typed and resolved forms.

## 2. Why meanings live next to rules

Before meanings, each tool that needed instruction semantics had its own copy: the prover had a hand-written CPU model per ISA, the lifter had regexes, a translator would have had a third. Each copy could be wrong in its own way, and nothing checked that they agreed with each other or with the rules.

With meanings there is one description per instruction, next to its encoding, checked once against real machines and then reused by every tool. `tools/prove.py` no longer has a hand-written CPU model for any ISA.

## 3. A meaning is only as good as its check

A wrong meaning is worse than none: every tool built on it inherits the mistake and reports success. So the checks are adversarial and come in tiers. Each tier catches what the one before cannot.

| Tier | Tool | Question | Catches |
|---|---|---|---|
| 1 | `tools/mcheck.py` | Does the meaning match a CPU on chosen states? | wrong semantics for single instructions |
| 2 | `mcheck.py --plant` | Would tier 1 notice a mistake? | blind spots in the checker itself |
| 3 | `tools/prove.py`, `make optcheck` | Do lowerings and rewrites keep meaning, for all inputs? | wrong lowerings, wrong optimizations |
| 4 | `fiatm sim` self-build | Does a whole real program run correctly on meanings alone? | missing instructions, decoder gaps, interactions |

A [rule property](PROPERTIES.md) can test the same assertion against QEMU, concrete meanings and Z3. Run `make propertycheck` to include planted errors and their replays.

### 3.1 Tier 1: against emulators, in the assembly direction

`mcheck` assembles a statement **as written** with Fiat, runs exactly those bytes on an emulator from a chosen state, runs the statement's meaning from the same state, and compares the end states: registers, the scalar state the emulator exposes, every byte either side wrote, the next pc and any trap.

The decoder is never involved. If it were, a wrong encoding could hide behind the meaning of whatever instruction it actually decodes to: `mov` emitted as `movsx` would be checked against `movsx`'s meaning and pass. Running assembled bytes ties each meaning to its own rule.

Inputs come from four sources:

1. **Edge values.** 0, ±1, powers of two and their neighbours, the 32-bit and 64-bit boundaries, alternating bit patterns, and for floating point zeros, infinities, quiet and signalling NaNs and subnormals.
2. **Every path.** For each path through the meaning (each `if` arm, each `trap`), Z3 finds a state that reaches it.
3. **Every plausible mistake.** `mcheck` mutates the meaning at each site: signed and unsigned swapped, arithmetic and logical shift, sign and zero extension, `<` and `<=`, `mulh` and `mulhu`. For each mutant, Z3 finds a state where the mutant and the meaning differ. A meaning that is wrong in one of these ways is caught by construction, not by luck.
4. **Random states.**

Two oracles run every test:

- **Unicorn** in process, fast and per instruction.
- **QEMU 8.2 user mode** (`qemu-*-static -cpu max`): many tests are batched into one ELF, and its register dumps are compared with the same program run on meanings.

Unicorn is QEMU code, so the two share bugs and count as one oracle used two ways. They differ in version (QEMU 5 and 8.2), which has caught real disagreements.

### 3.2 When the oracle is wrong

Meanings follow the architecture manual, not an emulator. Where an emulator departs from the manual, `mcheck` skips or blinds exactly that and nothing more, and the departure is recorded in [`DECISIONS.md`](../DECISIONS.md). Examples on x86-64:

- `BLSI` sets CF for a nonzero source per the SDM. Both emulators clear it, so that one bit is not compared.
- For SSE NaN results, the SDM picks the first source. QEMU picks the larger significand, so lanes where both sources are NaN are skipped.
- `LDMXCSR` with reserved bits set raises #GP per the SDM. No emulator does, so it is unchecked.

Comparison is **bitwise**. Where the meaning says a value is undefined, `mcheck` ignores those bits and only those. An earlier version ignored the whole word whenever any bit in it was undefined, and a planted flag mistake slipped through tier 2 because of it ([`LESSONS.md`](LESSONS.md)).

### 3.3 Tier 2: plants

`mcheck ISA --plant` edits the libraries with known mistakes (32 on RV64, 27 on AArch64, 31 on x86-64): a borrow computed the wrong way round, a shift carry off by one, `sar` written as logical, `movsxd` zero-extending, a swapped register field, or a flipped PC-relative displacement bit. Each plant must be **caught**. A plant reported `MISSED` means tier 1 has a hole, and the hole gets fixed before any meaning is trusted. `make means` runs both tier 1 (a short pass) and tier 2 on every Linux `make check`.

### 3.4 Tier 3: proofs

`tools/prove.py` lowers each portable Lira statement on each ISA, decodes the native bytes back through the rules, and runs their meanings symbolically in Z3. It then proves the result equals the Lira statement's own meaning **for all inputs**: registers, memory, the stack, the continuation and the scratch registers the ABI may clobber. A trap path counts only where the Lira meaning traps too.

`make optcheck` checks each proof case with and without the [optimization overlay](OPTIMIZE.md). The [inline examples](OPTIMIZER_TESTS.md) also check which rules ran.

Tiers 1 and 3 check different things. Tier 1 checks a meaning against hardware on chosen states. Tier 3 assumes meanings and proves lowerings for every state. A proof is only as good as the meanings it starts from, which is why tier 1 comes first.

A decoder trained on a wrong displacement encoder can invert the error and recover the original operand. The source-level displacement plants use the emulators to check the emitted bytes directly. Wave 7 uses the original decoder for 13 byte mutations across addresses, direct jumps and conditional branches. It verifies each intended native arm in the final-round trace and requires a Z3 counterexample after flipping one displacement bit. The AArch64 and RV64 far cases check the inverted skip over the long jump.

A call can reach the right address and still leave the callee with nowhere to return. Three more mutations replace a direct call with a jump. On x86-64 the jump skips the stack push. On AArch64 it leaves X30 unchanged. On RV64 it writes the return address to X0, which discards it. Wave 7 checks that both versions reach `origin + 32` before it asks Z3 to find a difference. Unicorn checks the corresponding edits to the source rules.

An indirect call can save the right return address and still call the wrong function. On each CPU, the test flips one bit in the register field that selects the target of `callr r6`. Z3 must find a difference. When the test excludes the next program counter from the comparison, Z3 must prove that the remaining state agrees, including the saved return address. Unicorn checks the same register error in the encoder.

A push and a pop can hide each other’s errors if both use the wrong register. Wave 7 checks them separately. On each CPU, flipping the low register bit changes `push r0` to `push r1` and `pop r0` to `pop r1`. Z3 must find a counterexample for the original operand and prove the altered bytes correct for `r1`. On RV64 the bit belongs to the store or load that moves the value. The stack adjustment stays intact.

For a register move, changing either operand can produce a counterexample. How do we know which one changed? Wave 7 checks that the altered bytes for `mov r0, r2` write to `r1` and still read from `r2`. For `mov r2, r0`, it checks that the bytes read from `r1` and still write to `r2`. On RV64 these tests exercise `addi` with an immediate of zero.

What if the registers are right but the operation is wrong? On x86-64, changing `48 01 d7` to `48 29 d7` turns `add r0, r2` into `sub r0, r2`. Wave 7 checks both directions on all three CPUs. Z3 must find a counterexample for the original operation and prove the altered bytes implement the other one with the same operands.

The bitwise tests show why both checks matter. With inputs `6` and `3`, AND gives `2`, OR gives `7` and XOR gives `5`. Both OR and XOR disagree with AND. When a test replaces AND with OR, Z3 must also prove that the altered bytes compute OR for every input. The other two tests on each CPU replace OR with XOR and XOR with AND.

### 3.5 Tier 4: run Fiat on its meanings

`fiatm sim` runs Fiat’s RV64, AArch64 and x86-64 binaries using the same rules and meanings. See [SIMULATOR](SIMULATOR.md). Each of them assembles `src/fiat-x64.fi`, the self-hosted core, and the output must be byte-identical to the native build.

On x86-64 that is about 3.8 billion statements: every instruction Fiat uses, in every combination its own source drives it through. A wrong meaning for any of them, a decoding gap or a missing system call shows up as a byte difference or a fault.

#### Undefined values

x86-64 leaves many flags undefined: after `imul`, AF, ZF, SF and PF are architecturally anything. The simulator reads `undefined` as one fixed value (`--undef`). The self-build is run twice, with undefined as 0 and as all ones. Both produce the native bytes, which shows Fiat's output never depends on an undefined flag. That property is about the program, not the CPU, and no emulator run can show it.

## 4. Reading the results

| Check | Result |
|---|---|
| `mcheck` RV64 | 233/233 instructions, 0 differences |
| `mcheck` AArch64 | 429/438; FEAT_CSSC and FEAT_WFxT have no oracle |
| `mcheck` x86-64 | 109/110 core (`syscall` has no oracle), 82/82 extension heads |
| plants | all caught on each ISA |
| `prove.py` | 23,455 RV64, 23,377 AArch64 and 24,383 x86-64 cases from meanings |
| `optcheck` | 224 cases in each mode per ISA |
| self-build on `fiatm sim` | byte-identical on RV64, AArch64, x86-64 |

The live numbers are in [`STATUS.md`](../STATUS.md).

## 5. Running the checks

```bash
make means
```

```bash
python3 tools/mcheck.py x64 --rule imul --tests 2000 --oracle both
```

```bash
python3 tools/mcheck.py a64 --plant
```

```bash
python3 tools/prove.py
```

Meanings are read, bound and run in C (`tools/fm`, built as `build/fiatm`): the reader, the decoder, exact IEEE 754 arithmetic and the block compiler. The Python checkers keep only what needs Z3 and the emulators; `tools/means.py` asks `fiatm serve` for the rest, one request per line. The C reader was checked against the Python one it replaced on every rule of `rv64`, `a64`, `x64` and the portable libraries (find, bind and runs from random states: 0 differences, except `decodebitmasks` with N above 1, which C refuses), and its IEEE 754 code on 6.3 million cases.

`fiatm lift x64|a64|rv64 IMAGE [BASE_HEX] [--red-zone N]` lifts machine code to portable Lira: a window of up to 12 native statements becomes the first Lira statement whose portable meaning agrees with it on sampled states, equal-operand states included, and the windows are chosen for the fewest Lira statements. A window may leave dead flags, scratch registers and bytes below the stack pointer changed, and the output says which. Bytes within the ABI's red zone (x86-64: 128) must be shown unread first. `dev N` and `sys.*` have no meaning and lift by their bytes. The lifter does not prove; `python3 tools/lift_check.py ARCH IMAGE` lifts and proves every statement with Z3. `FIATM_LIFT_WHY=STMT` prints why a candidate is rejected.

`mcheck` needs `pip install unicorn z3-solver` and `qemu-user-static` for the QEMU tier. It prints one `DIFFER` line per disagreement, naming the slot and both values.

## 6. Adding a meaning

1. Write it after the rule, citing the manual section the rule's `@from` already names.
2. Run `mcheck ISA --rule HEAD --tests 2000 --oracle both` until there are no differences. If an emulator departs from the manual, follow the manual, blind exactly the departing bits in `mcheck`, and record the departure in `DECISIONS.md`.
3. If the meaning introduces a new kind of mistake, add a plant and confirm it is caught.
4. Run `make check`. Proofs, optcheck and the simulator pick the meaning up without further work.
