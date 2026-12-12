# Native Specialization in Lira

Mix native instructions into portable Lira (`r0`–`r6`, `s0`–`s4`, `ctx`) to specialize a hot path. On the x86-64, AArch64 and RISC-V 64 backends (`lib/lira-x64.fi`, `lib/lira-a64.fi`, `lib/lira-rv64.fi`), Lira registers share the `:reg` class and numeric values with native registers. Use an inline condition for a whole loop or a rule or overlay for a reusable operation. These forms need no preprocessor or assembler changes.

## Target identification

Native ELF Lira backends define `ELF_MACHINE`.

| Backend | `ELF_MACHINE` |
|---|---|
| `lib/lira-x64.fi` | `62` (`EM_X86_64`) |
| `lib/lira-a64.fi` | `183` (`EM_AARCH64`) |
| `lib/lira-rv64.fi` | `243` (`EM_RISCV`) |
| `lib/lira-wasm.fi` | *(not defined – Wasm is not ELF)* |

If a program also targets `lib/lira-wasm.fi` (or non-ELF targets), define the same constants at the top of each target entry point before any code or rules run:

```fiat
let TARGET_X64  = 1
let TARGET_A64  = 2
let TARGET_RV64 = 3
let TARGET_WASM = 4
let TARGET      = TARGET_X64
```

Defining `TARGET` at the top of each entry point makes it available in round 1.

---

## Pattern 1: Inline `if`

`if` is a non-ratcheted fact (`SPEC.md` §6), and the untaken branch is **not executed**. Native mnemonics and registers in untaken branches are never looked up or resolved:

```fiat
sum_pair:
    begin
    if TARGET == TARGET_X64
        lea r0, [r0 + r1*1 + 0]
    else
        if TARGET == TARGET_A64
            add x0, x0, x1
        else
            add r0, r1
        end
    end
    return
```

- **Use when:** an entire leaf function or hot loop diverges algorithmically per CPU (for example, SIMD scanning vs a scalar loop) and locality matters most.
- **Avoid when:** the specialization is a small reusable operation, or you want to keep portable Lira modules clean of ISA-specific instructions.

---

## Pattern 2: Co-located specialized rules and shapes

Extract the hot operation into a named rule with an explicit Lira register contract, write the **portable Lira default first** (lower rank), and add target-specialized rules or shapes **after** it (higher rank, `SPEC.md` §5).

### 2a. Target-guarded rule arm (`|` with fallthrough)

When a rule has no applicable arm, Fiat falls through to the next lower-ranked rule (`SPEC.md` §5):

```fiat
; Default portable Lira (written first – lower rank)
rule zero_reg d:reg
    set d, 0
end

; Specialized x86-64 (higher rank; falls through when guard is 0)
@says "zero register with 3-byte xor instead of 7-byte mov imm32"
rule zero_reg d:reg
| TARGET == TARGET_X64 => xor d, d
end

; Specialized AArch64
rule zero_reg d:reg
| TARGET == TARGET_A64 => eor d, d, d
end
```

`TARGET` must be defined on every target that includes this rule (see caveats below).

### 2b. `if` inside a single rule body

If you prefer not to use `|` for a target fact, dispatch inside one rule:

```fiat
rule zero_reg d:reg
    if TARGET == TARGET_X64
        xor d, d
    else
        set d, 0
    end
end
```

### 2c. Shapes with `=> if` (single-statement or multi-statement fusion)

Shapes (`SPEC.md` §5.1) use `=> if E`, which is a non-ratcheted fact where an `unknown` expression counts as **false** (no error if a target constant is absent). Shapes can specialize either a single named operation or fuse multi-statement Lira idioms without changing the call site:

```fiat
; Single-statement specialization
rule
    double_reg d:reg
=> if TARGET == TARGET_X64
    lea d, [d + d*1 + 0]
end
rule double_reg d:reg
    add d, d
end

; Multi-statement peephole fusion on AArch64
rule
    set d:reg, 0
    add d, s:reg
=> if TARGET == TARGET_A64
    mov d, s
end
```

---

## Pattern 3: Separated target overlays (`with` / `--with`) – recommended

Keep application modules 100% portable Lira plus default semantic rules, and place native specializations (rules and shapes) in per-target overlay files:

```fiat
; app.fi – pure portable Lira
rule zero_reg d:reg
    set d, 0
end

work:
    begin
    zero_reg r0
    return
```

```fiat
; opt-x64.fi – overlay of x86-64 specializations
@says "zero register with xor"
rule zero_reg d:reg => xor d, d
```

Apply the overlay either from the target entry point (`with "opt-x64.fi"`) or on the command line (`fiat --with opt-x64.fi app-x64.fi out`). Overlay rules and shapes outrank all normal program rules (`SPEC.md` §12).

Why this is usually the best fit in Fiat:

- **Zero target checks inside rules:** the target build selects its own overlay.
- **Clean layer separation:** portable Lira files stay ISA-neutral (`AGENTS.md` #7).
- Build with and without `--with opt-x64.fi` to compare behavior and speed.
- **Proof and audit friendly:** extracted rules have small, explicit register contracts suited to SMT equivalence proofs (`tools/prove.py` + `@proven`), and `--coverage`, `--why`, and `--provenance` report every specialization that fired.
- **Automatic fallback:** adding a new target (including `lib/lira-wasm.fi`) works immediately via the portable rules.

---

## Why not a preprocessor?

Fiat intentionally has no text preprocessor:

- A second text stage breaks `--trace`, `--why`, `--provenance`, and `--dwarf` source spans.
- It breaks incremental cell memoization and early cutoff (`SPEC.md` §10.1).
- Untaken `#ifdef` regions are skipped before lexing/parsing, hiding syntax errors until you build for that target.
- `if`, rule fallthrough, shapes, and overlays already cover every case within one language.

---

## Caveats and safety checklist

1. **`rule` cannot appear inside `if`.**
   Rules are top-level only (`SPEC.md` §3). Writing `if TARGET == TARGET_X64` around `rule ... end` fails with `rule inside a block`. Use Pattern 2a, 2b, 2c, or 3 instead.

2. **`ghost` inside an untaken `if` still marks the name as a ghost globally.**
   `SPEC.md` §5.2 scans ghost names across the whole file ("Every name that appears after the word `ghost` anywhere is a ghost everywhere"). Never write `ghost x = ...` in an untaken `if` branch if `x` is a `let` name elsewhere.

3. **Unknown `TARGET` behaves differently across constructs.**
   - `if TARGET == ...` errors in the final round (`if: condition is unknown`).
   - `| TARGET == ...` errors in the final round (`guard: unknown value`) and treats unknown as true during settling (ratchet).
   - Shape `=> if TARGET == ...` treats unknown as **false** without error.
   Define `TARGET` at the top of the entry point on every target if using `if` or `|`.

4. **Rule ranking order (`SPEC.md` §5).**
   Later rules outrank earlier ones. Always define the portable/general rule **first** and specialized rules **after** it (or place specializations in a `with` / `--with` overlay, which outranks all program rules regardless of position).

5. **Fixed-register aliasing on x86-64.**
   In `lib/lira-x64.fi`, `r0`–`r3` and `r6` map to `rdi`, `rsi`, `rdx`, `rcx`, and `rax`. Native instructions with implicit fixed registers (`div`, `mul`, `rep movsb`, variable `shl cl`) can clobber or alias rule operands. Save/restore or constrain the contract explicitly (see `l.div` in `lib/lira-x64.fi`).

6. **Scratch registers, callee-saved state, and flags.**
   - `t0`/`t1` and CPU flags are free to clobber inside a specialized rule (portable Lira never carries flags across statements).
   - `s0`–`s4`, `ctx`, and 16-byte stack alignment must be preserved across native code.
   - Document any extra clobbers with `@clobbers` (`SPEC.md` §13).

7. **Flow-sensitive TAL (`lib/types.fi`).**
   Native instructions do not update `lib/types.fi`'s ghost register types (`rt_r0`–`rt_s4`). If a specialized rule writes a register whose type changes, re-establish it (`as r, T`) or update the contract inside the rule.

8. **WebAssembly host (`lib/lira-wasm.fi`).**
   `lib/lira-wasm.fi` compiles Lira statements to bytecode ops (`OP_*`) interpreted by a `br_table` loop rather than inline native Wasm instructions. You cannot interleave raw `lib/wasm.fi` instructions inside Lira code; keep a portable Lira fallback for Wasm.

---

## Quick selection guide

| Need | Recommended pattern |
|---|---|
| Hot reusable op (`mem.copy`, `bswap64`, `ctz64`) with clean separation & A/B testing | **Pattern 3** – portable rule + per-target `with` / `--with` overlay |
| Small 1–3 instruction intrinsic co-located with its fallback | **Pattern 2a / 2b** – rule with `TARGET` guard or internal `if` |
| Fuse existing multi-statement Lira idioms without changing call sites | **Pattern 2c / 3** – shape (`=> if` or in target overlay) |
| Whole leaf function whose algorithm/control flow differs per ISA | **Pattern 1** – inline `if TARGET == ...` |
