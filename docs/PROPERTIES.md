# Check a rule with generated inputs

In [#185](https://github.com/yrashk/fiatasm/issues/185), the x86-64 optimizer kept the dividend in the result register. The division itself was correct. The optimizer removed the copy that returned the quotient.

The [inline example](OPTIMIZER_TESTS.md) checks 10 divided by 3. A property generalizes that example. Give the rule two 64-bit inputs, exclude division by zero, and require the quotient **and** the unchanged divisor.

```fi
@property quotient
@given r0, r1
@assume r1 != 0
@when div r0, r1
@ensure r0 == udiv(old(r0), old(r1))
@ensure r1 == old(r1)
rule div s:reg
    next div s
    opt.gk.kill rax
    opt.gk.kill rdx
end
```

This [native DIV rule](../lib/opt-x64.fi) runs inside the lowering of Lira’s two-operand `div`. The checker verifies that each optimized case actually reaches the annotated definition. The second assertion catches a broken lowering that returns the right quotient while overwriting the divisor.

## Run and replay

On Linux with the [build dependencies](../Makefile), run the whole property suite, including deliberate failures.

```sh
make propertycheck
```

RISC-V V requires a reduction with zero active lanes to leave its destination unchanged. Ubuntu's `qemu-user-static` build `8.2.2+ds-0ubuntu1.20` instead writes the seed on all 16 reduction forms ([#265](https://github.com/yrashk/fiatasm/issues/265)). CI uses QEMU 10.0.13 for the RISC-V property checks. On x86-64 Linux, reproduce that setup without changing system packages with

```sh
tools/rvv-qemu
PATH="$PWD/build/rvv-qemu:$PATH" make propertycheck
```

Linux CI deals the sorted list of files and their variants round-robin across three workers. Each runs the audit. The proofs job runs the planted failures once. To reproduce the second worker locally, use `make propertycheck-positive PROPERTY_SHARD=2/3`. Run the negative controls with `make propertycheck-negative`.

For one property, choose a seed and case count or supply the input words in declaration order.

```sh
python3 tools/property_check.py --property opt-x64.quotient --seed 7 --cases 128
python3 tools/property_check.py --property opt-x64.quotient --replay 1,2
```

Reintroducing the original bug shrinks to that last pair. The plain build and the meaning produce 0. The faulty optimized code produces 1. The report includes the input, each output, the failing predicate, the emitted bytes for the sequence and a replay command. The reducer tries small words and clears individual bits while preserving the preconditions and failed checks. It finds a simpler witness without guaranteeing a global minimum.

## Three checks, three questions

1. **What did the CPU execute?** Fiat assembles batches of inputs into a Linux program. QEMU runs the emitted machine code and reports all declared registers. For an overlay, both plain and optimized versions must satisfy the assertions and agree on those registers.
2. **What does the source mean?** The C meaning engine binds the statements as written, before any decoding. It executes them on the same inputs. The checker compares each declared result with QEMU and checks the assertions again.
3. **Can the meaning violate the property?** Z3 searches the bound meaning for a counterexample over all declared 64-bit input values satisfying the assumptions. A satisfying model supplies a concrete input for execution and shrinking. Unsatisfiable assumptions, unexpected traps or undefined arithmetic, solver timeouts and unknown answers fail the check.

An `unsat` result covers the assertions about the meaning for these fixed instructions and register assignments. QEMU tests the encoding and optimization on the generated inputs. A symbolic result says nothing about untested encodings or the correctness of an emulator.

## Challenge the property

`make propertycheck` runs the audit. For a single rule use `python3 tools/property_check.py --audit --property x64.branch_je`.

The audit negates one assumption at a time while retaining the others. If Z3 finds a witness, the packed replay must decode to the same words and fail the input guard. The checker also asks whether the symbolic proof survives dropping that condition. An implied condition has no such witness. A condition may be useful for sampling even if the proof holds without it. Only the symbolic engine sees the relaxed contract.

For valid rows the audit mutates copies of observed outputs. It flips low and high register or memory bits, restores previous values to simulate a missing write, reverses branch outcomes, drops expected traps and flips the low bit of individual emitted bytes for byte properties. It checks the independent assertions alone. Two implementations can agree on a wrong answer.

A mutation counts once per variant, field and tactic. A single detecting case suffices. A survivor is a prompt for review. Some bits may be unspecified or irrelevant. These samples cannot rule out every incorrect result. Separate tests in `spikes/property_check_test.py` change real instructions in temporary library copies and check replay.

## Write a property

Place the annotation group immediately above a rule or shape. Stack groups to check more than one property. The checker uses the library filename without `.fi` plus the property name as its selector. The annotations travel in the [canonical model](MODEL.md) and leave emitted code and rule identities unchanged.

| Annotation | Contract |
| --- | --- |
| `@property NAME [TARGET]` | Start a named property. The target defaults to the file stem, such as `x64` or `opt-rv64`. |
| `@given r0, r1` | Initialize and observe these registers. Declare each physical register once. Use the target’s native names or Lira’s `r0` through `r6`. |
| `@assume r1 != 0` | Filter initial states. Multiple assumptions all apply. |
| `@when STATEMENT` | Execute one ordinary assembly statement. Repeat for a sequence. |
| `@ensure EXPRESSION` | Assert a comparison on the result. Use `old(r)` for an input. Multiple assertions all apply. |

A declared register or memory word that appears only inside `old(...)` or nowhere in the assertions must keep its input value. Write an explicit assertion for each changed output. For example, `@ensure x0 == old(x0) + old(x1)` also requires a declared `x1` to be preserved if no other assertion reads its final value. Byte checks and expected traps have no such post-state.

Expressions use unsigned 64-bit words, wrapping `+`, `-`, `*`, bitwise `&`, `|`, `^`, and comparisons `==`, `!=`, `<`, `<=`, `>`, `>=`. Use parentheses for clarity. Assertions also accept `udiv(a, b)` and `urem(a, b)`. Exclude zero divisors in the assumptions. Signed `sdiv` truncates toward zero and `srem` keeps the dividend’s sign. Results wrap to 64 bits. `<<`, logical `>>` and arithmetic `asr(a, n)` use the low six bits of the count.

Use `slt` and `sltu` for signed and unsigned comparisons that produce 0 or 1. `select(c, a, b)` returns `a` for nonzero `c` and `b` otherwise. `clz`, `ctz` and `popcount` count leading zeros, trailing zeros and set bits. Both zero counts return 64 on zero. `reverse` reverses the bits and `bswap` reverses the bytes.

The native properties cover signed and unsigned division, aliasing, immediate boundaries, narrow writes and extensions, shifts and bit operations. The x64 and A64 comparison sequences consume flags in conditional moves and sets. The existing full-state checks remain responsible for flags that these sequences do not read.

For a multi-statement shape, keep every statement in the group. This example checks aliasing. Both operands of the addition must read the copied value.

```fi
@property double_copy
@given r0, r1
@when mov r0, r1
@when add r0, r0
@ensure r0 == old(r1) + old(r1)
@ensure r1 == old(r1)
```

The [checker](../tools/property_check.py) runs native properties on `x64`, `a64` and `rv64`. Use `opt-x64`, `opt-a64` or `opt-rv64` for Lira overlays. Initialize inputs and keep the harness stack, device table and output pointer intact.

## Vary the instruction and observe its effects

Use `@operand` to enumerate a finite list of assembly tokens. Every combination gets a separate trace and set of generated values. Symbolic targets also get a proof per combination. Two operand names can refer to the same register. The checker initializes it once. For example, the following checks both distinct and aliased operands.

```fi
@property operand_add
@operand dst in rax, r8
@operand src in rax, r9
@given dst, src
@when add dst, src
@ensure dst == old(dst) + old(src)
```

Run all four with `--property x64.operand_add`. Replay a specific assignment with `--property x64.operand_add__r8_r9 --replay 1,2`. Shrinking keeps that operand assignment fixed.

Names on the same `@operand` line vary together. Separate lines still form a Cartesian product. Consider an optimizer that fuses a copy and an addition.

```fi
@property copy_then_add
@operand rhs, before in (r0, r1), (r1, r1), (r2, r2)
@given r0, r1, r2
@when mov r0, r1
@when add r0, rhs
@ensure r0 == old(r1) + old(before)
```

When the second instruction reads `r0`, the copy has already changed its value. The first row therefore pairs `r0` with the original value of `r1`. The second row tests the same sum through a different source register. The last row adds an independent value. Run the longer sequence with `python3 tools/property_check.py --property opt-x64.chain_add`. It also exercises a prior constant assignment and a second copy and addition.

For a memory check, name the base register and the displacement to the first data word. This store writes eight bytes at the base plus eight.

```fi
@property memory_mov_64_store
@given rax
@memory rcx 8
@when mov [rcx + 8], rax
@ensure mem1 == old(rax)
@ensure rax == old(rax)
@ensure rcx == old(rcx)
```

The checker generates little-endian 64-bit words after the register inputs in replay order. It checks that the two guards, `mem0` and `mem2`, keep their original values. Use `@memory x2 16 pair` for two data words and guards `mem0` and `mem3`. The displacement defaults to zero. In the model `mem1` starts at address 16. The guest uses an aligned buffer and reports the base relative to that buffer so writeback is observable. A RIP-relative operand can name `mem1` directly.

These checks compare final bytes and register values. The concrete meaning engine also checks access bounds. Guard words cannot detect every guest access outside the fixture or a write that leaves the bytes unchanged. Atomic tests exercise one thread. They make no claim about memory ordering under contention.

| Annotation | Effect |
| --- | --- |
| `@setup cf = 1` | Set x64 carry with STC before the sequence. Use 0 for CLC. |
| `@exit taken` | End in a conditional branch to `taken`. Use `taken - $` for a relative displacement such as RV64 `c.beqz`. Assert `taken == 1` for the jump and 0 for fallthrough, or compare it with a predicate. The default run requires both outcomes. |
| `@exit always` | Assert `taken == 1` for a direct jump. For an indirect jump, `@exit always via x5` initializes x5 with the guest target and the corresponding modeled address. AArch64 accepts x16 or x30. |
| `@relative x10` | Compare the result with an offset from the instruction address. Use `origin` in the operand or `@relative x0 page` for AArch64 ADRP. |
| `@encoding 0faef0` | Check one traced instruction against exact bytes in emission order before running the guest. For example, LFENCE and MFENCE both preserve registers but have different bytes. This checks the encoding and fallthrough, without testing ordering across threads. |
| `@trap illegal` | Expect SIGILL on x64 or AArch64. Use `@trap brk` on AArch64 and `@trap ebreak` on RV64 for SIGTRAP. The meaning must raise the named trap. |
| `@trap divide` | Expect one x64 instruction to raise SIGFPE in its own QEMU process and a divide trap in its meaning. There is no post-state assertion. |

For stack operations, use the stack pointer as the memory base (`rsp`, `sp` or `x2`). The guest saves its stack pointer, installs the fixture, captures the updated pointer and restores the real stack before reporting. For x64 PUSH, `@memory rsp -8` places the stack pointer eight bytes above the payload so the push writes `mem1`.

The [meaning checks](MEANINGS.md) exercise additional flags, control flow and traps.

## Rules without a meaning

Use an explicit CPU-only target such as `cpu-x64` for a helper like `x.rr`. This mode runs the assertions in the execution harness and skips symbolic claims. Ordinary targets fail if a required meaning is missing.

For a byte encoder, give the input widths and check the output directly. This example from [wasm.fi](../lib/wasm.fi) verifies the length limit and decodes the emitted unsigned LEB128 value.

```fi
@property unsigned_leb bytes
@given n:u32
@when uleb n
@ensure size <= 5
@ensure uleb == old(n)
```

For an instruction with no variable operands, omit `@given` on a byte property. The runner checks the one fixed encoding once. For generated register tests use a typed local such as `@when let .d : reg = a & 31` with `@given a:u8`. AArch64 extension fixtures use LLVM reference words and field positions derived by varying one register at a time. This lets us check instructions whose execution depends on a CPU extension or authentication keys.

Byte inputs support `u8`, `u16`, `u32` and `u64`. Basic observations are `size`, `little` (the bytes as one little-endian integer) and `uleb`. The last checks continuation bits and permits valid overlong forms. These checks execute no CPU instructions from the byte stream.

## Restrict the inputs

Use one `@assume` per condition. These three lines allow exactly three values of `x0` – `0x11000`, `0x12000` and `0x13000`.

```fi
@assume 0x10001 <= x0
@assume x0 < 0x14000
@assume (x0 & 4095) == 0
```

The generator recognizes unsigned comparisons with integer literals (`<`, `<=`, `>`, `>=`, `==`) and alignment masks of the form `(x & mask) == 0` where the mask is one less than a power of two. It draws from the aligned values in the interval and shrinks their indices. Other predicates still filter candidates. A replay outside the domain fails.

For symbolic targets, Z3 first checks that all assumptions can hold together. It then searches for a violation under those same assumptions. The proof covers every permitted input, including values the generator never drew. To set machine state such as carry, put an instruction that sets it in an earlier `@when`.

## How replay and shrinking work

Each case has a packed stream of choices. The C decoder reads the low bits first. Two bits select zero, a six-bit integer, a signed boundary choice or a literal at the input width. A different choice can change how many bits the next input consumes. The generator mixes seeded streams with scheduled boundary rows.

For example, the quotient inputs 1 and 2 each take one byte. Replay them with either command.

```sh
python3 tools/property_check.py --property opt-x64.quotient --stream 0509
python3 tools/property_check.py --property opt-x64.quotient --replay 1,2
```

The reducer deletes spans of bytes, decodes the remaining stream again and tries smaller individual choices. It accepts only simpler inputs satisfying the assumptions and reproducing the same failed checks. The report includes the reduced stream and the decoded values. Save the values for long-lived regressions because the stream format may evolve.


## Check encoded fields

Use `byte(offset)` and `word(offset)` for a byte and a little-endian 32-bit word. Offsets count bytes from the start of the observed sequence. `uleb_at(offset)` and `sleb_at(offset)` decode the remaining bytes as a single unsigned or signed LEB128 integer. Signed results use the 64-bit two’s complement representation. Pair the value check with a size check for the target format.

For example, the eBPF double-word load splits one constant across two instruction slots. The inline check verifies both headers and reconstructs the full constant.

```fi
@property lddw bytes
@given n:u64
@when lddw r9, n
@ensure size == 16
@ensure word(0) == 0x918
@ensure word(8) == 0
@ensure word(4) | (word(12) << 32) == old(n)
```

## Check invalid operands

A register has two roles in Fiat. In `shl rax, rsi`, the programmer expects the value in RSI. A bare numeric capture can instead read the register number, 6. Before [#144](https://github.com/yrashk/fiatasm/issues/144), Fiat emitted `48 c1 e0 06`. A test that supplied only numbers could never expose that mistake.

`make propertycheck` now assembles a valid control and a one-operand mutation in separate processes. The control must emit bytes. The mutation must exit with a matching diagnostic. A crash, missing include or unrelated error fails the check. These are assembly checks. QEMU and Z3 still check the behaviour of legal instructions.

| Targets | What changes |
| --- | --- |
| x64, AArch64, RV64, eBPF | Substitute a register for a number in a public rule, including generated extensions. Try each register class separately on a representative instruction. |
| AArch64 | Change the shift selector, alias a writeback base or repeat a load-pair destination. |
| WebAssembly | Cross both bounds of a lane, shuffle index, memory alignment or offset. |
| AIR and SPIR-V | Swap an integer and floating-point value on either side of an operation inside a kernel. |
| Tile IR | Change a version field, section ID, size or alignment. |

Replay the original shift failure or run the whole suite with another register draw.

```sh
python3 tools/property_invalid.py --seed 144 --case 1
python3 tools/property_invalid.py --seed 73
```

The native sweep reads rule heads independently of their bodies. It skips legal register overloads and uses the C choice stream to pick a register. If the assembler accepts it, the runner tries lower-numbered registers in the same class and prints a reproducer with the bytes. The fixed boundary cases use explicit values. The sweep samples operand combinations and does not enumerate every invalid program.

When adding a numeric capture, call the target's `require_imm` helper before encoding it in each arm. Register and literal overloads still win according to rule order. A bare register fails the check. An explicit arithmetic expression still evaluates as a number. For new operand constraints, add a pair in `tools/property_invalid.py` and run `make propertycheck-negative` to exercise the planted faults.

The sweep also varies register classes one operand at a time. For fixed immediate fields it compares the bytes at both legal endpoints and requires rejection just outside them. Bitfield checks include widths large enough to overflow a signed sum. Fiat's RV64 `lui` and `auipc` take the **shifted** value, such as `4096` for a field of one. The low 12 bits must be zero.

## Check encode and decode together

Run `python3 spikes/operand_roundtrip.py` after building `fiat0`, `fiat` and `fiatm`, or use `make isa`. Each generated x64, AArch64 or RV64 instruction gets a fixed byte window. The decoder must return one instruction consuming that window. Reassembly must reproduce the bytes, even when the decoder chooses another spelling. This catches missing decoder entries. The separate assembler comparisons are still needed because the encoder and decoder could share a mistake.

## Require a property on each encoding

The full run checks the [ISA manifests](isa/) before distributing work. It counts each public rule definition once, even if several definitions share a mnemonic. An operand matrix may give one definition many variants. Internal helpers, listed pseudo-instructions and rules that immediately reject an operand combination are exempt. A missing property fails the run with the definition's file and line. Use a focused replay while editing, then run the full suite to check coverage.

| ISA | Public encoding forms with a property | Forms with an execution property |
| --- | ---: | ---: |
| AArch64 | 3,453 | 1,952 |
| x64 | 1,280 | 541 |
| RV64 | 643 | 642 |
| SPIR-V | 495 | 46 |
| Wasm | 461 | 283 |
| eBPF | 139 | 138 |
| Tile IR | 120 | 0 |
| AIR | 54 | 0 |
| Total | 6,645 | 3,602 |

A trace hit establishes which definition the example exercised. Read the target and assertions to see what it checked. An encoding check can catch a wrong opcode even if the machine state looks right. It cannot establish the effect of an instruction on a register, memory or a device.

## Reading the verification totals

This Linux run used the default case count. A variant fixes an operand assignment or a fixture such as a vector width. Most variants run 32 inputs. An operandless encoding runs once. The last row counts a separate proof suite for Lira lowering.

| Check | Count |
| --- | ---: |
| Property variants | 11,312 |
| Generated and fixed cases | 347,786 |
| Z3 checks of rule meanings | 1,971 |
| Z3 checks of vector models | 786 |
| Optimizer variants | 188 |
| Detected output mutations | 72,488 |
| Lira lowering cases proved | 71,215 |

The audit caught every output mutation it tried in this run. A mutation counts once per variant, field and tactic. See [the proof inventory](../STATUS.md#lira-lowering-verification) for assumptions and operand coverage.

## Compare instruction bytes with LLVM

Use Clang with the AArch64, RISC-V and x86 targets enabled. For example, this SSE property varies the register and shift count. Both assemblers see the same numeric choices.

```fi
@property llvm_psrlw_xmm_imm bytes
@given n0:u8, n1:u8
@assume n0 < 16
@when psrlw xmm{n0}, {n1}
@oracle llvm-x64 psrlw xmm{n0}, {n1}
@ensure size == reference_size
@ensure little == reference
```

Run `python3 tools/property_check.py --property x64-sse.llvm_psrlw_xmm_imm --replay 15,255`. The checker traces the Fiat instruction, assembles the reference separately and compares both length and value. Checking length catches extra trailing zero bytes. LLVM can choose a shorter equivalent instruction. For some x64 register forms the checker requests VEX3 from the operand order to compare the same encoding.

The other oracle targets are `llvm-a64` and `llvm-rv64`. Use `{n0+1}` for the next consecutive vector register modulo 32. For x64 use `{n0:reg}` or `{n0:reg32}` for the corresponding general-purpose register. Keep shared operands tied by repeating a placeholder. Edit [the generator](../tools/gen_isa_rules.py) for generated families.

For binary formats, use `wasm_bytes` with the [opcode table](../tools/wasm_reference.txt), `spirv_opcode` with Khronos instruction names, `air_records` for LLVM bitcode records or `uleb_fields` for a sequence of unsigned LEB128 fields. The SPIR-V grammar and Tile IR opcode data also feed generation. These checks can catch field layout and serialization mistakes but can miss a mistake in shared source data. They cover specific record shapes. Whole-module validation and execution require separate tests.

## Check generated instruction families

Run `make gen-isa` for the whole [differential suite](../spikes/gen_isa_diff.py), or select targets with `python3 spikes/gen_isa_diff.py a64-simd x64-avx512`. Install the oracle tools used in Linux CI. Check the output for skipped tools.

The suite varies register banks and operands while preserving constraints such as tied registers and vector groups. LLVM assembles the native and eBPF comparison programs. Other checks validate Wasm modules with Node, compare SPIR-V words against the Khronos grammar, and decode AIR relative references and versioned Tile IR fields. These are checks of the wire formats. The generated cases are separate from the inline properties and use the instruction text for reproduction.

The same command checks handwritten native forms against LLVM. It enumerates every signed 12-bit displacement for RV64 integer loads and stores, all x64 base and legal index registers at every scale with boundary displacements, and AArch64 scaled and unscaled memory limits. It also varies register aliases and shift counts. To run only these three targets and their base extensions, use `python3 spikes/gen_isa_diff.py x64 a64 rv64`.

## Floating-point bit patterns

Properties that name native floating-point or XMM registers also draw positive and negative zero, subnormals, infinities and quiet and signaling NaNs. The checker moves the bits through integer registers, so a comparison can detect a lost sign bit or a changed payload. Transfer and sign properties check exact bits. Arithmetic properties also test rounding on generated inputs.

For example, `x64.movss_bits` loads two XMM registers, moves the low 32 bits and checks that bits 32 through 63 of the destination survive. `rv64-ext.unboxed_single` checks that reading an improperly boxed single through a sign-injection instruction yields a boxed canonical NaN. The RISC-V generator writes these properties next to their rules in `lib/gen/rv64-ext.fi`.

## Check arithmetic on concrete inputs

Use `concrete-x64`, `concrete-a64` or `concrete-rv64` when the oracle evaluates one input at a time. For example, this property on `addsd` moves two double-precision bit patterns into XMM registers and checks the sum.

```fi
@property extra_addsd concrete-x64
@given rax, rcx
@when movq xmm1, rax
@when movq xmm2, rcx
@when addsd xmm1, xmm2
@when movq rax, xmm1
@ensure fp_canon(64, rax) == fp_add(64, 0, old(rax), old(rcx))
```

The runner compares QEMU and the C meaning engine bit for bit, including NaN payloads. It also checks each result against [an independent calculation](../tools/property_fp.py). Here Z3 evaluates a binary64 sum with rounding to nearest, ties to even. IEEE arithmetic leaves the NaN payload unspecified in Z3, so only the independent comparison uses `fp_canon`. Signed zeros remain distinct. The mode numbers are 0 for nearest even, 1 for toward zero, 2 for down, 3 for up and 4 for nearest with ties away from zero.

The same concrete mode checks high products with arbitrary-precision integers, carryless products with shifts and XORs, and CRCs one bit at a time. The runner prints `concrete means only` for these sampled checks. They support assumptions, shrinking, replay and mutation audits. They give no universal proof. Use a normal native target whenever the symbolic engine can prove the assertion.

## Check both halves of a NEON destination

For 64-bit NEON ADD and SUB, the `8b`, `4h` and `2s` arrangements alias the same register as the corresponding D register. The meaning uses masks to keep carries and borrows inside each lane. The property extracts one lane at a time and checks the low bits of its sum or difference. Three assignments cover a distinct destination and both source aliases.

The 64-bit result occupies the low word. The meaning clears the high word in `fregh`. A separate QEMU property seeds the upper half of V19 with INS and reads it back with UMOV after the operation. Those two fixture words come from LLVM. The upper half must be zero. The negative controls replace packed addition with scalar addition and redirect the destination to a different register. Both faults must fail and replay.

## Prove packed integer results

For 128-bit NEON and SSE operations, add `@prove lanes` to check the rule's meaning against a separate lane calculation. Here is the property for addition of sixteen bytes.

```fi
@property run_add_v16b_neon_128 neon
@prove lanes
@given a0, a1, b0, b1
@when add v1.16b, v1.16b, v2.16b
@ensure lanes("add", 8)
```

The meaning computes two 64-bit words with masks to stop carries at byte boundaries. Z3 splits each 128-bit input into sixteen bytes, adds each pair independently and looks for any input that makes the two results differ. The proof covers the displayed register assignment. QEMU separately runs the emitted bytes on generated inputs. One negative test writes the low result twice in the meaning and checks that the counterexample replays.

Floating-point vector properties use concrete inputs. The checker evaluates IEEE operations with Z3 on those inputs and checks the observed lanes. These checks do not prove a result for every bit pattern.

## Check a full vector in QEMU

A packed property names the operation on each lane and its width in bits. For example, this SVE instruction adds two vectors of 32-bit integers in the lanes selected by P0. Other lanes keep their original values.

```fi
@property run_add_zs_merge_128 merge
@given a0, a1, b0, b1, pred
@when add z1.s, p0.m, z1.s, z2.s
@ensure lanes("add", 32)
```

The first two words fill Z1, starting at the low end. The next two fill Z2. Each predicate bit corresponds to one byte. A 32-bit lane reads the predicate bit for its first byte. For example, this replay enables the first lane and leaves the second inactive.

```sh
python3 tools/property_check.py --property a64-simd.run_add_zs_merge_128 --replay 4294967295,0,4294967297,0,1
```

### Check an SVE predicate

```fi
@property run_cmpeq_wide_pb_128 svepred
@given a0, a1, b0, b1, pred
@when cmpeq p1.b, p0.z, z1.b, z2.d
@ensure lanes("pred_cmpeq_wide", 8)
```

Each active byte of Z1 is sign-extended and compared with the 64-bit word of Z2 covering that byte. Try this example with only byte eight enabled. Its value is 255, which becomes −1 when sign-extended. The second word of Z2 is also −1. Only bit eight of P1 should be set.

```sh
python3 tools/property_check.py --property a64-simd.run_cmpeq_wide_pb_128 --replay 0,255,0,18446744073709551615,256
```

The fixture expands every P1 bit into a byte for comparison. This catches unexpected writes between element starts. For predicate logic and permutations, P2 and P3 take the low bits of the two inputs. Loop tests use their low words in W11 and W12 or X11 and X12. Descending loops start at the high end of P1. These checks observe the predicate result only. They leave condition flags and floating-point status unchecked.

The binary16 arithmetic checks use concrete Z3 IEEE operations at the default rounding mode or the mode named by the instruction. Fixed inputs include signed zeros, subnormals, infinities and both kinds of NaN. Arithmetic accepts any quiet NaN payload where the reference produces NaN. Sign operations compare exact bits.

### Check RVV vectors

The RV64 `rvpack` fixture sets up independent vectors. The `a` words initialize the destination v1. The `b` words supply v2 and the `c` words supply v3 or its low scalar in x13 or f13. The low bits of `mask` initialize v0. The runner clamps `vl` to the selected capacity and requests undisturbed tails. Each model runs at 128 and 256 bits. Widening and narrowing use fractional LMUL so the wider side fits in one register.

The checker compares all destination bits for normal writes. For mask results it expands the active bits of v4 to whole lanes and ignores architecturally unspecified mask tails. Fixed-point tests set vxrm to round to nearest with ties up. Floating-point arithmetic uses the default nearest-even mode. Unordered sums use exact small integers and a seed of one so every allowed reduction order agrees. Z3 evaluates concrete IEEE results here. These cases do not count as symbolic proofs.

The RVV memory fixture initializes a separate scratch area for each case. The `a` words initialize load destinations, `b` supplies store and move sources, and `c` initializes memory. Each register in a group has a distinct byte pattern. Strided tests skip every other element. Indexed tests use a permutation derived from the mask, keeping each address distinct and in bounds. Store checks compare the entire region, including skipped bytes and an eight-byte guard on each side. Fault-only-first loads check data and the resulting vector length on valid addresses. They do not exercise page faults.

Run a grouped store or a signed mask comparison directly with

```sh
python3 tools/property_check.py --property rv64-vec.run_vs8r_v_256 --audit
python3 tools/property_check.py --property rv64-vec.run_vmslt_vv_128 --audit
```

A short NEON instruction still writes a 128-bit destination. For example, `lanes("low64_var_ushl", 8)` shifts eight unsigned bytes in the low half and requires the high half to become zero. The signed low byte of each count selects the shift distance and direction. Positive counts shift left and negative counts shift right. The runner supplies nonzero upper inputs so an accidental 16-byte instruction can fail even when the first eight results agree.

Fiat supplies the instruction bytes. Clang assembles the surrounding guest. QEMU runs the batch and returns the complete destination at the selected vector width. [The checker](../tools/property_runtime.py) splits the original inputs into lanes and computes the expected result with integer arithmetic. It includes a case where the low word overflows and the high word must stay independent. The mutation tests exchange words of the output, swap SUB operands and substitute an eight-byte ADD for a sixteen-byte ADD.

| Target | Execution fixture |
| --- | --- |
| `neon` | 128-bit destination |
| `svepred` | All bits of P1 at vector lengths of 128 and 256 bits |
| `sve`, `merge` | 128 and 256 bits, with a generated predicate for merging forms |
| `sse`, `avx` | XMM or YMM at the instruction width |
| `rvv`, `rvx`, `rvi` | Vector, scalar or immediate second operand. VLEN 128 uses eight-bit elements. VLEN 256 uses 32-bit elements. |

The RVV fixture clamps the last input to the maximum element count before setting VL. It checks tail preservation at zero, one, partial and full length with the tail-undisturbed policy. Immediate forms use 7. The native fixtures use fixed register assignments. They check the selected destination, leaving other registers and status flags outside the contract. These sampled properties supplement the separate LLVM byte comparisons. They do not add a full vector register file to the symbolic meaning engine.

## Check Wasm and eBPF results

```fi
@property run_i32_shr_s wasm-vm
@given a0, b0
@when i32.shr_s
@ensure result("shr_s", 32)
```

Run `python3 tools/property_check.py --property wasm.run_i32_shr_s --replay 2147483648,1`. The result must be 0xc0000000. The negative control substitutes a logical shift, which produces 0x40000000. Node instantiates a small Wasm module with the traced instruction. Inputs and results pass through linear memory so the test sees all 128 bits of a SIMD value. Division by zero and signed division overflow must trap.

The `ebpf-vm` target takes the initial values of R0, R1 and the final eight bytes of the stack. A [single-step interpreter](../tools/property_vm.py) decodes the emitted bytes. A separate source-level calculation checks both registers, the stack word and the next instruction slot. Atomic operations run in one thread. This fixture has no kernel helper environment. It leaves `call` to the encoding check.

Edit [the property generator](../tools/gen_runtime_properties.py) for generated rules. Each execution property sits beside its encoding property. Replay uses the same packed choice stream and reducer for both.

## Run SPIR-V on a Vulkan CPU device

Install `spirv-tools`, `libvulkan-dev` and `mesa-vulkan-drivers` on Debian or Ubuntu. Run `make build/property_vulkan` before a focused replay.

```fi
@property run_OpIAdd vulkan
@given a0, b0
@when OpIAdd 1, 22, 20, 21
@ensure result("add", 32)
```

Run `python3 tools/property_check.py --property spirv-ext.run_OpIAdd --replay 4294967295,1`. The sum should wrap to zero. The [fixture](../tools/property_spirv.py) loads the inputs into IDs 20 and 21, inserts Fiat's instruction and stores ID 22. It validates the completed module with `spirv-val` before the [C runner](../tools/property_vulkan.c) dispatches it on a CPU driver such as Mesa lavapipe. The checker observes both inputs and the result. A negative test substitutes a valid subtraction instruction. Physical GPU behavior remains untested.

## Check register overlap and changing lane widths

The NEON fixture loads V1 and V2 from the two inputs and sets V3 to the bitwise complement of V1. It observes the destination named in the instruction. Binary operations can overwrite V1, overwrite V2 or write a separate V3. The packed integer proof uses the same destination and reads both inputs before the write.

```fi
@property run_xtn2_v16b_d2_128 neon
@prove words full_xtn2
@given a0, a1, b0, b1
@when xtn2 v2.16b, v2.8h
@ensure lanes("full_xtn2", 8)
```

Here V2 supplies eight 16-bit elements. The old low 64 bits must survive. Each old element supplies its low byte to the high half, in order. The negative control replaces XTN2 with XTN, which writes the low half and clears the high half. The checker also covers signed and unsigned widening, saturation, pairwise results and 64-bit permutations.

For 546 NEON variants, `@prove words` compares a packed transfer with a
lane-by-lane specification. Z3 checks each output lane for every pair of input
vectors under the execution fixture. Aliased destinations start with the
corresponding source. V3 starts with the complement of V1, so this proof
does not quantify over an independent third vector. QEMU separately runs the
emitted instructions on generated examples, including writes to the upper half.

## Exercise displacement limits and memory faults

Declare a signed displacement matrix before the memory fixture. The runner adjusts the base for each displacement so that all effective addresses land on the same guarded word. For a post-indexed operation, keep the fixture offset at zero and check the final base separately.

```fi
@property edge_writeback_ldr_pre_64
@operand disp in -256, -1, 0, 255
@given x0
@memory x1 disp
@when ldr.pre x0, [x1 + disp]
@ensure x0 == old(mem1)
@ensure x1 == old(x1) + disp
```

To check an unmapped page, use a separate CPU-only property with `@assume x1 == 0`, a load or store through X1 and `@trap segv`. Each case runs in its own QEMU process. A mapped access must fail this property. The meaning engine has no page map, so these fault checks make no symbolic claim.

## Prove the wide transfer model

```fi
@property run_vpaddb_256 avx
@prove words add
@given a0, a1, a2, a3, b0, b1, b2, b3
@when vpaddb ymm1, ymm1, ymm2
@ensure lanes("add", 8)
```

The [whole-vector model](../tools/property_words.py) uses a guard bit per element to keep carries inside each byte. Z3 checks this against 32 independent byte additions for all input bits. The runner also compares the model and lane assertion with sampled QEMU results. A planted subtraction model must yield a reproducible witness.

For SVE merging operations the model expands the predicate into a write mask. RVV uses a prefix mask of the selected length with tail preservation. The fixture clamps VL to the element count. Proofs cover the declared widths and fixture settings. The report distinguishes these transfer models from the rule's own `means` and from tests of the emitted machine code.

## Check changes of representation

Wasm properties exercise signed and unsigned extension, pairwise sums, narrowing, widening products, swizzles, dot products and rounded Q15 multiplication in Node. The two narrowing modes both read signed inputs. The output range depends on the suffix.

The Vulkan fixture also checks insertion and extraction of a 13-bit field at bit 7, dynamic vector indexing, and floating-point arithmetic and comparisons. It converts integers below 4,096 to binary32 exactly. This subset avoids denormal and NaN behavior that varies by device.

With LLVM 18, run `make AIR_LLVM_BIN=/usr/lib/llvm-18/bin aircheck`. LLVM disassembles Fiat's AIR kernel and `lli` executes its integer operations using the host layout. The test compares 13 results per input and replaces addition with subtraction to check for a mismatch. This is a separate kernel test. The inline coverage table excludes it. `make tileircheck` checks records and, when available, compiles kernels with NVIDIA's `tileiras`. Compilation alone gives no evidence about GPU results.

## Inspect a generated case

Open the [Property Browser](https://fiatasm.org/properties/) from Verification
or a rule's property badge. Choose a variant and case. The URL identifies both.
The browser uses the runner's default generator, including correlated operand
rows, boundary cases and assumptions. For LLVM checks it shows the expanded
Fiat and reference instructions. The replay command runs one case locally.

The default branch publishes one complete property snapshot. Each variant
includes its ordered inputs, observed outputs and check mode. Operand checks
record the accepted control and rejected mutation. The site checks the commit,
run, keys and every ordered input before attaching outcomes. If a check fails,
look at the CI log for the failure and reduced replay. The browser shows a
preview when there is no matching complete run. Failed runs cannot replace
the last complete snapshot.

To inspect a local run from a clean checkout, use these commands.

```sh
mkdir -p build/site-data
GITHUB_SHA=$(git rev-parse HEAD) GITHUB_RUN_ID=local make propertycheck-positive PROPERTY_REPORT=build/site-data/property-results.jsonl
PROPERTY_RESULT_RUN=local REQUIRE_PROPERTY_RESULTS=1 make check-site
```
