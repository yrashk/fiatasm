# Target Optimization Rulesets, Verification & Provenance

In Fiat, optimization uses the same mechanism as assembly itself: ordinary rules and multi-statement shapes laid over a program as an opt-in overlay ([`SPEC.md`](../SPEC.md) §§5.1, 12). There is no second optimization language, no hidden pass, and no unattributed rewrite – every optimized byte remains traceable to the source statement, the optimization rule or shape, its proof/test annotation, and the native ISA manual citation.

## 1. Using the per-target rulesets

Three target optimization overlays ship in `lib/`, backed by a shared pure-rule ghost analysis engine ([`lib/opt-ghost.fi`](../lib/opt-ghost.fi)):

- [`lib/opt-x64.fi`](../lib/opt-x64.fi) – portable Lira on x86-64 ([`lib/lira-x64.fi`](../lib/lira-x64.fi))
- [`lib/opt-a64.fi`](../lib/opt-a64.fi) – portable Lira on AArch64 ([`lib/lira-a64.fi`](../lib/lira-a64.fi))
- [`lib/opt-rv64.fi`](../lib/opt-rv64.fi) – portable Lira on RISC-V 64 ([`lib/lira-rv64.fi`](../lib/lira-rv64.fi))

Each file contains **only rules and shapes**, so it can be applied in three equivalent ways without touching portable application code:

```fiat
; 1. Source-level overlay (anywhere at top level, outranks all program rules)
with "../lib/opt-x64.fi"
include "../lib/lira-x64.fi"
include "app.fi"
```

```sh
# 2. CLI overlay (no source edits; ideal for A/B benchmarking)
build/fiat --with lib/opt-x64.fi app-x64.fi build/app-opt

# 3. Ordinary include (must appear after `include "lira-x64.fi"`)
# include "../lib/opt-x64.fi"
```

Prefer `with` or `--with`: overlay rules outrank program rules regardless of include order, appear in `overlays` inside `--provenance`, and are tallied by `--coverage`. See also [`examples/overlays/`](../examples/overlays/) and [`docs/SPECIALIZATION.md`](SPECIALIZATION.md) (Pattern 3).

---

## 2. How the optimizations work

Fiat supports three complementary optimization forms inside an overlay – all written as ordinary rules and shapes, zero compiler passes:

1. **Guarded single-statement rules (`|` with fallthrough):** An overlay rule handles the special cases it improves (zero constants, powers of two, bitmask immediates, compare-with-zero, direct `lib/types.fi` `lea.f`/`idx.ptr`) and leaves all other operands to fall through to `lib/lira-*.fi`.
2. **Multi-statement peephole shapes (`rule ... => ... end`):** Shapes match consecutive statements (at top level and inside rule expansions) before individual statements expand, fusing 2-op → 3-op ALU, `ldp`/`stp`, AArch64 post-increment pointer loops, typed `lib/types.fi` `get; get` / `set; set`, coalesced RV64 pushes/pops, and tail calls.
3. **Compile-time ghost-state analyses ([`lib/opt-ghost.fi`](../lib/opt-ghost.fi)):** Pure rules use ghost registers (`opt_bb_cur`, automatically forgotten at every label by `SPEC.md` §5.2) for O(1) intra-block constant & copy propagation, and indexed ghost memory + `last()` (`opt_fn_calls[fid]`) for whole-function leaf detection across rounds.

### Quoted examples from `lib/opt-*.fi`

#### Shared ghost engine: leaf detection & O(1) intra-block constant/copy propagation ([`lib/opt-ghost.fi`](../lib/opt-ghost.fi))

`opt_bb_cur` is a ghost **register**, so the core automatically forgets it at every label (local or global), invalidating all intra-block constant and copy facts at control-flow merges in O(1). For leaf functions, `opt_fn_cur[0]` assigns each `begin` a function ID `fid`, any `call`/`callr`/`dev` sets `opt_fn_calls[fid] = 1`, and reading `last(opt_fn_calls[fid]) == 0` via Fiat's settling loop lets AArch64 and RV64 elide `push lr`/`pop lr` (`x1`) even on leaf functions with loops and multiple `return` paths:

```fiat
@says "start a new function epoch on `begin` and set opt_fn_leaf = 1 if function has zero calls"
rule opt.fn.enter
    opt.gk.kill_all
    if known(opt_fn_cur[0])
        ghost opt_fn_cur[0] = opt_fn_cur[0] + 1
    else
        ghost opt_fn_cur[0] = 1
    end
    let .fid = opt_fn_cur[0]
    ghost opt_fn_calls[.fid] = 0
    ghost opt_fn_leaf = 0
    if last(opt_fn_calls[.fid]) == 0
        ghost opt_fn_leaf = 1
    end
end
```

In `src/fiat-a64.fi`, this elides `push lr` on **28 of 84 functions** (and **59 `pop lr`** instructions), cutting dynamic guest instructions on `fiat-spirv` by an extra ~3.9M instructions.

#### x86-64: compact constants, `mul` strength reduction & direct `lib/types.fi` `idx.ptr` ([`lib/opt-x64.fi`](../lib/opt-x64.fi))

32-bit register writes zero-extend to 64 bits on x86-64, cutting `set d, 0` to 2–3 bytes (`xor d32, d32`) and positive `u32` constants to 5–6 bytes; intra-block ghost tracking elides redundant `set`/`mov` and folds constant ALU/branch ops. Direct `lib/types.fi` specializations collapse `lea.f` into one `LEA [b + off]` and `idx.ptr` into a single SIB `LEA [p + i*scale + 0]` (for 1/2/4/8-byte elements) or scratch-register `t1` with zero stack spills (compared to `lib/types.fi`'s portable `push i; mul i, sz; add p, i; pop i`):

```fiat
@says "specialize lib/types.fi idx.ptr: 1-instr SIB LEA for 1/2/4/8B, else t1 scratch (zero stack spills)"
@from "Intel SDM vol 2A, LEA: REX.W 8D /r (SIB); IMUL: REX.W 6B/69 /r"
@proven "spikes/opt_check.py (z3 QF_ABV unsat)"
rule idx.ptr p:reg, i:reg
    assert known(reg_ty[p]), "idx.ptr: untyped pointer"
    let .elem = ty_elem[reg_ty[p]]
    let .sz = ty_size[.elem]
    if .sz == 1
        lea p, [p + i * 1 + 0]
    else
        if .sz == 2
            lea p, [p + i * 2 + 0]
        else
            if .sz == 4
                lea p, [p + i * 4 + 0]
            else
                if .sz == 8
                    lea p, [p + i * 8 + 0]
                ...
```

#### AArch64: leaf elision, `cbz`/`cbnz`, post-increment loops, and typed `ldp`/`stp` ([`lib/opt-a64.fi`](../lib/opt-a64.fi))

Portable Lira is two-operand (`mov d, s; add d, imm`) and expands `jeq a, 0, t` to `cmp a, 0; b.eq t`. On AArch64, the overlay elides leaf `push lr`/`pop lr`, collapses `jeq`/`jne 0` to `cbz`/`cbnz`, fuses 2-op → 3-op ALU, fuses consecutive 8-byte loads/stores (both raw `ld`/`st` and typed `lib/types.fi` `get`/`set`) into `ldp`/`stp`, and folds zero-offset pointer loops into post-index `ldr.post`/`str.post`/`ldrw.post`/`strw.post`/`ldrb.post`/`strb.post`:

```fiat
@says "elide push lr in leaf functions (zero calls/devs between begin and next begin)"
@tested "spikes/opt_check.py + tests/run.py (QEMU)"
rule begin
    opt.fn.enter
    if opt_fn_leaf == 0
        push lr
    end
end

@says "fuse 64-bit load [p + 0] + pointer increment into single AArch64 LDR post-index"
@proven "spikes/opt_check.py (z3 QF_ABV unsat)"
rule
    ld d:reg, [p:reg + 0]
    add p, v
=> if (d != p) & (v >= -256) & (v <= 255)
    ldr.post d, [p], v
    opt.gk.kill d
    opt.gk.kill p
end
```

#### RISC-V 64: leaf elision, hardwired `x0` branches & ABI-exact stack coalescing ([`lib/opt-rv64.fi`](../lib/opt-rv64.fi))

Default RV64 lowering emits `li t0, 0; beq a, t0, t` for `jeq a, 0, t` and two instructions per `push`/`pop`. The overlay elides `push x1`/`pop x1` in leaf functions (including inside `begin + push` and `pop + return` coalescing shapes), branches directly against `x0`, specializes `lea.f`/`idx.ptr`, propagates ghost constants/copies, and coalesces adjacent `push`/`pop` runs while preserving the exact 16-byte slot ABI:

```fiat
@says "coalesce 2 adjacent pushes into one sp adjustment (3 instrs instead of 4)"
@proven "spikes/opt_check.py (z3 QF_ABV unsat)"
rule
    push a:reg
    push b:reg
=>
    addi x2, x2, -32
    sd [x2 + 16], a
    sd [x2 + 0], b
end
```

### Summary of optimizations per target

| Optimization class | `opt-x64.fi` | `opt-a64.fi` | `opt-rv64.fi` |
|---|---|---|---|
| Leaf-function `begin`/`return` elision | – (x86-64 `begin` is 0B) | elides `push lr` / `pop lr` (`opt-ghost.fi`) | elides `push x1` / `pop x1` (`opt-ghost.fi`) |
| Ghost constant & copy propagation | redundant `set`/`mov`, ALU/branch const fold & RHS prop | redundant `set`/`mov`, ALU/branch const fold & RHS prop | redundant `set`/`mov`, ALU/branch const fold & RHS prop |
| Direct `lib/types.fi` specialization | `lea.f` → `LEA`, `idx.ptr` → SIB `LEA`/`t1`, `set; get` fwd | `lea.f` → `ADD`, `idx.ptr` → shifted `ADD`/`MADD`, `get;get` → `LDP`, `set;set` → `STP`, `set; get` fwd | `lea.f` → `ADDI`, `idx.ptr` → `SLLI`+`ADD`/`t1`, `set; get` fwd |
| Post-increment pointer loops | – | `ld`/`st`/`ld4`/`st4`/`ld1`/`st1` + `add`/`sub` → `*.post` | – |
| Compact constants & zero-offset mem | `xor r32,r32`, `mov r32,u32`, `mod=00` `[b]` | `mov d, 0` / `and.imm`/`orr.imm`/`eor.imm`/`mvn` | `addi d, x0, 0/-1` |
| Compare-with-zero branches | `test a, a; jcc` (all 6 signed) + `jb`/`jae 0` | `cbz`/`cbnz` + `jb`/`jae 0` | `bcc a, x0, t` (all 6 signed) + `jb`/`jae 0` |
| ALU identity & `mul` strength reduction | `inc`/`dec`, `shl`, `lea` (`*3`/`*5`/`*9`), `imul imm8/32` | `lsl`, shifted-reg `add` (`*3`/`*5`/`*9`) | `slli` (`2^k`), zero/identity |
| 2-op → 3-op fusion shapes | `mov; add/sub` → `lea` | `mov; add/sub/and/or/xor/mul/shl/shr/sar` | `mov; add/sub/and/or/xor/mul/shl/shr/sar` |
| Memory, stack & tail-call shapes | `st; ld` fwd, `push; pop`, `call; return` → `jmp` | `ldp`/`stp`, `st; ld` fwd, `push; pop`, `call; return` | coalesced 2–4 `push`/`pop`, `begin+push`, `pop+return`, `st; ld`, `call; return` |

---

## 3. Soundness invariants when authoring overlays

Because an overlay outranks every program rule, four Fiat-specific pitfalls must be guarded (recorded in [`docs/LESSONS.md`](LESSONS.md)):

1. **Always pair immediate overlay rules with a `:reg` pass-through.** Registers are typed integers (`r6 = rax = 0` on x86-64; `r0 = x0 = 0` on AArch64). An overlay defining `rule add d:reg, v | v == 0 => fill 0` without a following `rule add d:reg, s:reg` will match `add r1, r6` as `v == 0` and silently delete it. Dispatch the `:reg` rule straight to native rules (e.g. `x.rr 0x01, s, d`, `add d, d, s`) – never `next`, which falls into the overlay's own immediate rule.
2. **Always outrank immediate-taking shapes with an unconditional `:reg` shape.** Write `mov d:reg, s:reg; add d, v` (or `ld d:reg, [p:reg + 0]; add p, v`) first and the `:reg` shape after it (with no failing `=> if` guard), handling edge cases inside the body so register operands never fall through to the immediate shape.
3. **Never rely on `&` short-circuiting with unset ghost memory.** Fiat evaluates both sides of `&`, so guard ghost memory reads with nested `if known(...)` blocks before indexing or comparing.
4. **Never write `Rt == Rn` post-index on AArch64.** ARM ARM marks `ldr.post`/`str.post` with `Rt == Rn` as CONSTRAINED UNPREDICTABLE, so always guard `d != p` / `s != p`.

---

## 4. How we check and prove them

Optimization rulesets pass three independent verification layers before any `@proven` or `@tested` annotation is written:

### Layer 1: Formal Z3 SMT equivalence proofs (`make optcheck`, `make wave7`)

[`tools/prove.py`](../tools/prove.py) assembles Lira instructions with Fiat, decodes the actual emitted machine-code bytes (x86-64, AArch64, and RV64) into 64-bit bit-vector (`QF_ABV`) SMT-LIB2 state transitions, and asks `z3` to find any counterexample across all $2^{64}$ register values and arbitrary memory states where final Lira registers, stack pointer, memory, or next PC could differ from the portable Lira specification.

[`spikes/opt_check.py`](../spikes/opt_check.py) (`make optcheck`) runs **202 targeted SMT proof cases per ISA (606/606 `z3 QF_ABV unsat`)** covering every rule arm, peephole shape, post-increment pointer loop, direct `lib/types.fi` specialization (`lea.f`, `idx.ptr` sizes 1–40, typed `get;get`/`set;set`/`set;get`), and ghost-register constant/copy propagation rule in `lib/opt-{x64,a64,rv64}.fi`, plus explicit zero-numbered register canaries (`r6` = `rax = 0` on x64, `r0` = `x0 = 0` on a64), `Rt == Rn` post-index canaries, ghost label-forgetting verification, and QEMU leaf/non-leaf execution checks:

```sh
make optcheck
# ok  x64: 202/202 optimization rules & shapes formally proved (z3 QF_ABV unsat)
# ok  a64: 202/202 optimization rules & shapes formally proved (z3 QF_ABV unsat)
# ok  rv64: 202/202 optimization rules & shapes formally proved (z3 QF_ABV unsat)
# ok  all: ghost constant/copy facts forgotten at every label (x64, a64, rv64)
# ok  all: leaf-function begin/return elision + non-leaf preservation verified under QEMU (x64, a64, rv64)
# ok  x64: provenance + --why + --coverage + byte-identity (42B -> 18B, 25 overlay rule/shape hits)
# ok  a64: provenance + --why + --coverage + byte-identity (40B -> 24B, 22 overlay rule/shape hits)
# ok  rv64: provenance + --why + --coverage + byte-identity (40B -> 24B, 22 overlay rule/shape hits)
```

For discovering new candidate rules offline, [`tools/search.py`](../tools/search.py) `--prove` gates every candidate on a Z3 `unsat` proof before emitting an annotated overlay (verified by [`spikes/prove_check.py`](../spikes/prove_check.py)).

### Layer 2: Conformance & byte-identity checks

- All three optimized self-hosted compilers (`src/fiat-{x64,a64,rv64}.fi` built with `--with lib/opt-{x64,a64,rv64}.fi`) pass all **105/105** tests in [`tests/cases.txt`](../tests/cases.txt) (native x64, `qemu-aarch64`, `qemu-riscv64`).
- Source-level `with`, CLI `--with`, and `seed/fiat0.c` produce byte-identical binaries (`spikes/opt_check.py`, `spikes/with_check.py`).
- Every optimized self-hosted compiler assembles [`src/fiat-x64.fi`](../src/fiat-x64.fi) (~18k lines) to the exact same 31,416 bytes as the unoptimized compiler.

### Layer 3: QEMU measurement on large workloads (`make bench-opt`)

[`tools/bench_opt.py`](../tools/bench_opt.py) measures four workloads identically across `qemu-x86_64`, `qemu-aarch64`, and `qemu-riscv64`:

1. **`suite-medium`** ([`benchmarks/suite.fi`](../benchmarks/suite.fi) `medium`) – 48×48 matrix multiply, 4k recursive quicksort, 4k `lib/types.fi` struct chained hash table (4 lookup sweeps), and 64k prime sieve. Streams `qemu-<arch> -d op,exec,nochain` through an in-memory C counter for **exact dynamic guest instruction counts** with zero disk I/O and asserts identical 64-bit checksums.
2. **`suite-large`** ([`benchmarks/suite.fi`](../benchmarks/suite.fi) `large`) – 224×224 matmul, 262k quicksort, 131k typed hash table, 4M sieve; median of repeated QEMU wall-clock runs with checksum verification.
3. **`fiat-spirv`** – self-hosted [`src/fiat-{x64,a64,rv64}.fi`](../src/fiat-x64.fi) assembling [`examples/tensor/matmul-spirv.fi`](../examples/tensor/matmul-spirv.fi); exact dynamic guest instructions + byte-identical SPIR-V output.
4. **`fiat-selfhost`** – self-hosted `src/fiat-{x64,a64,rv64}.fi` assembling [`src/fiat-x64.fi`](../src/fiat-x64.fi) (~18,000 lines); median QEMU wall-clock runs + byte-identical 31,416-byte ELF output.

Measured results (QEMU 8.2.2 user mode):

| Target | Workload | Static size (plain → opt) | Exact dynamic guest insns (plain → opt) | QEMU wall-clock (median) |
|---|---|---:|---:|---:|
| **x86-64** (`opt-x64.fi`) | `suite-medium` | 2,532 → 2,172 B (**-14.22%**) | 4,689,108 → 4,437,150 (**-5.37%**) | – |
| **x86-64** (`opt-x64.fi`) | `suite-large` | 2,532 → 2,172 B (**-14.22%**) | – | 0.348s → 0.344s (**-1.12%**, 1.011×) |
| **x86-64** (`opt-x64.fi`) | `fiat-spirv` | 31,416 → 28,128 B (**-10.47%**) | 29,411,446 → 29,063,491 (**-1.18%**) | – |
| **x86-64** (`opt-x64.fi`) | `fiat-selfhost` | 31,416 → 28,128 B (**-10.47%**) | – | 3.072s → 2.879s (**-6.27%**, 1.067×) |
| **AArch64** (`opt-a64.fi`) | `suite-medium` | 2,596 → 2,372 B (**-8.63%**) | 4,833,795 → 4,429,574 (**-8.36%**) | – |
| **AArch64** (`opt-a64.fi`) | `suite-large` | 2,596 → 2,372 B (**-8.63%**) | – | 0.374s → 0.349s (**-6.70%**, 1.072×) |
| **AArch64** (`opt-a64.fi`) | `fiat-spirv` | 30,244 → 27,468 B (**-9.18%**) | 29,921,874 → 21,573,786 (**-27.90%**) | – |
| **AArch64** (`opt-a64.fi`) | `fiat-selfhost` | 30,244 → 27,468 B (**-9.18%**) | – | 3.910s → 3.282s (**-16.08%**, 1.192×) |
| **RISC-V 64** (`opt-rv64.fi`) | `suite-medium` | 3,036 → 2,700 B (**-11.07%**) | 4,997,617 → 4,363,394 (**-12.69%**) | – |
| **RISC-V 64** (`opt-rv64.fi`) | `suite-large` | 3,036 → 2,700 B (**-11.07%**) | – | 0.275s → 0.258s (**-6.08%**, 1.065×) |
| **RISC-V 64** (`opt-rv64.fi`) | `fiat-spirv` | 35,016 → 29,936 B (**-14.51%**) | 31,016,158 → 25,302,326 (**-18.42%**) | – |
| **RISC-V 64** (`opt-rv64.fi`) | `fiat-selfhost` | 35,016 → 29,936 B (**-14.51%**) | – | 3.334s → 3.055s (**-8.38%**, 1.091×) |

Run it yourself:

```sh
make bench-opt                                        # all 3 ISAs, full suite
python3 tools/bench_opt.py --arch rv64 --quick        # fast exact insn count for one ISA
python3 tools/bench_opt.py --json build/opt.json      # export structured JSON
```

---

## 5. Tracing optimization provenance

Every optimization rule and multi-statement shape emits `DEV_TRACE` events from the self-hosted core ([`src/exec.fi`](../src/exec.fi), [`src/main.fi`](../src/main.fi), [`src/settle.fi`](../src/settle.fi)) and is surfaced by [`build/fiat`](../src/fiat_cli.c) without altering a single output byte ([`SPEC.md`](../SPEC.md) §§11, 13.1).

### `--coverage`: see which rules and shapes fired

```sh
build/fiat --with lib/opt-a64.fi --coverage src/fiat-a64.fi build/fiat-a64-opt
```

```text
lib/opt-a64.fi:33: jeq: applied 158
lib/opt-a64.fi:45: jne: applied 68
lib/opt-a64.fi:101: and: applied 7
lib/opt-a64.fi:201: shape: applied 200
lib/opt-a64.fi:210: shape: applied 16
lib/opt-a64.fi:223: shape: applied 14
...
```

### `--why <addr|symbol>`: full chain for any address

Single-statement strength reduction on x86-64 (`mul r1, 8` → `shl r1, 3`):

```sh
build/fiat --with lib/opt-x64.fi --why 0x40025b benchmarks/suite-x64.fi build/suite-opt
```

```text
0x40025b +4  mul r1, 8                               ; bytes per matrix    <- benchmarks/suite.fi:90
  0x40025b +4  rule mul d:reg, v    <- lib/opt-x64.fi:131  [mul@139f007a] (overlay)
    @says strength-reduce multiply by constant: zero, identity, shift, LEA (*3/*5/*9), or 1-instr IMUL imm8/imm32
    @from Intel SDM vol 2A, IMUL: REX.W 6B /r ib, REX.W 69 /r id; LEA: REX.W 8D /r
    @proven z3 QF_ABV (spikes/opt_check.py)
    0x40025b +4  rule shl d:reg, n => emit 1, 0x48|(d>>3), 0xC1, 0xE0|(d&7), n    <- benchmarks/../lib/x64.fi:431  [shl@066c1e2f]
      @from Intel SDM vol 2B, SHL: REX.W C1 /4 ib
```

Multi-statement peephole shape on AArch64 (`mov s1, r1; add s1, 7` → `add s1, r1, 7`):

```sh
build/fiat --with lib/opt-a64.fi --why 0x400234 src/fiat-a64.fi build/fiat-a64-opt
```

```text
0x400234 +4  mov s1, r1                              ; s1 = requested size    <- src/mem.fi:90
  0x400234 +4  rule    <- lib/opt-a64.fi:1121  [mov@4f293064] (overlay)
    @says fuse 2-op mov d, s; add d, imm12 into 3-op AArch64 ADD d, s, imm12
    @proven z3 QF_ABV (spikes/opt_check.py)
    0x400234 +4  rule add d:reg, n:reg, v => a.imm 0x91000000, 0x8B000000, d, n, v    <- src/../lib/a64.fi:302  [add@22bfe92c]
      @from Arm ARM A-profile, C6.2 ADD (immediate)
      0x400234 +4  rule a.imm iop, rop, d, n, v    <- src/../lib/a64.fi:188  [a.imm@aa9dcfa6]
        @says add/sub/cmp immediate: 12-bit unsigned inline, else load into x17 and use register form
        @from Arm ARM A-profile, C6.2 ADD/SUB/SUBS (immediate & shifted register)
```

Compare-with-zero optimization on RISC-V 64 (`jeq r5, 0, .ht_miss` → `beq r5, x0, .ht_miss`):

```sh
build/fiat --with lib/opt-rv64.fi --why 0x400840 benchmarks/suite-rv64.fi build/suite-rv64-opt
```

```text
0x400840 +4  jeq r5, 0, .ht_miss    <- benchmarks/suite.fi:410
  0x400840 +4  rule jeq a:reg, v, t    <- lib/opt-rv64.fi:32  [jeq@957a56ca] (overlay)
    @says compare equal to zero directly against x0 (1 instr instead of li t0, 0 + beq)
    @proven z3 QF_ABV (spikes/opt_check.py)
    0x400840 +4  rule beq  a:reg, b:reg, t => rv.bcc 0, a, b, t    <- benchmarks/../lib/rv64.fi:308  [beq@d8e46710]
      @from RISC-V Unprivileged ISA v20191213, §2.5.2 BEQ
      0x400840 +4  rule rv.bcc f3, s1, s2, t    <- benchmarks/../lib/rv64.fi:152  [rv.bcc@744adf9d]
        @says ratcheted conditional branch: 4B B-type within ±4 KiB, else inverted B-type over 4B JAL (±1 MiB)
        @from RISC-V Unprivileged ISA v20191213, §2.5.2 Conditional Branches + §2.5.1 JAL
        0x400840 +4  rule rv.b f3, s1, s2, off    <- benchmarks/../lib/rv64.fi:145  [rv.b@1901eb07]
          @says B-type conditional branch with scattered imm[12|10:5|4:1|11] (±4 KiB)
          @from RISC-V Unprivileged ISA v20191213, §2.5.2 Conditional Branches (B-type)
```

### `--provenance` & `--provenance-note`: machine-readable audit trail

`build/fiat --provenance prov.json` emits a deterministic JSON document (input SHA-256 hashes, `overlays` list, output SHA-256, and a non-overlapping `bytes` array tiling every output byte exactly once). Pass `--provenance-note` to embed the same JSON in the ELF binary as a non-alloc `.note.fiat.provenance` section without shifting any `PT_LOAD` segment or virtual address.

Excerpt from `build/fiat --with lib/opt-a64.fi --provenance prov.json src/fiat-a64.fi build/fiat-a64-opt`:

```json
{
  "offset": 564,
  "size": 4,
  "at": 4194868,
  "file": "src/mem.fi",
  "line": 90,
  "rules": [
    {
      "id": "mov@4f293064",
      "kind": "shape",
      "file": "lib/opt-a64.fi",
      "line": 1121,
      "overlay": true,
      "offset": 564,
      "size": 4,
      "says": "fuse 2-op mov d, s; add d, imm12 into 3-op AArch64 ADD d, s, imm12",
      "proven": "z3 QF_ABV (spikes/opt_check.py)"
    },
    {
      "id": "add@22bfe92c",
      "file": "src/../lib/a64.fi",
      "line": 302,
      "overlay": false,
      "offset": 564,
      "size": 4,
      "from": "Arm ARM A-profile, C6.2 ADD (immediate)"
    },
    {
      "id": "a.imm@aa9dcfa6",
      "file": "src/../lib/a64.fi",
      "line": 188,
      "overlay": false,
      "offset": 564,
      "size": 4,
      "says": "add/sub/cmp immediate: 12-bit unsigned inline, else load into x17 and use register form",
      "from": "Arm ARM A-profile, C6.2 ADD/SUB/SUBS (immediate & shifted register)"
    }
  ]
}
```

---

## 6. Adding new optimization rules

1. Add the rule or shape to `lib/opt-<arch>.fi` (or your own overlay file) with `@says` (and `@from` if emitting raw bytes directly).
2. Add a proof case to [`spikes/opt_check.py`](../spikes/opt_check.py) (extending [`tools/prove.py`](../tools/prove.py) if a new native opcode is emitted) and run `make optcheck`.
3. Only after Z3 returns `unsat` (or tests pass for cross-frame rewrites like tail calls), add `@proven "..."` or `@tested "..."`.
4. Run `make bench-opt` to confirm static size, exact dynamic guest instruction count, and QEMU runtime improve while preserving exact outputs.
