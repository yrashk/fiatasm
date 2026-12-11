# Growing Fiat

How to take Fiat past PLAN.md: new CPUs, WebAssembly, GPUs, and depth. Start after M3 (self-hosting on both CPUs). Anything that is only a rule library may start after M2.

## 1. First question: target or host?

| | Means | Costs | Needs |
|---|---|---|---|
| **Target** | Fiat emits code for it | one rule file, `lib/X.fi` | nothing from the core, usually |
| **Host** | Fiat itself runs on it | also `lib/lira-X.fi` and a device file | registers, jumps and addressable memory |

Any machine can be a target. Only a CPU-like machine can be a host. Deciding this first avoids most wasted work: Tile IR and SPIR-V are targets and never hosts.

**The rule that keeps Fiat small:** a new machine must not change the core. If one seems to need it, look in section 5, since the gap is probably listed, and fix it there once for everybody.

## 2. Recipe: a new target

1. Write `lib/X.fi`: registers as names with a class, then encodings as rules. Copy the shape of `lib/a64.fi`.
2. Encodings with several sizes are `|` arms, shortest first. Conditions with different meanings are `if`.
3. Let a wrong operand fail with `no rule`. Never mis-encode silently.
4. Find an independent oracle (column below). Generate every operand form, assemble with both, compare **disassembly**.
5. Run a real program that loops, branches and touches memory.
6. Add a spike, a `make` target and conformance cases for anything surprising.

**Gate:** differential run clean; program runs; the core's bytes are unchanged.

## 3. Recipe: a new host

1. Finish the target first.
2. Write `lib/lira-X.fi`: map r0–r6, s0–s4, ctx, t0, t1; lower every row of the table in SPEC 7. `spikes/semantics.py` checks it: add register maps for the emulator. 6,696 cases must give 0 failures.
3. Write the device file: start-up plus slots 0–6.
4. `lux`, then `lexer`, then `fiat`.

**Gate:** cross-assembled Fiat running on X rebuilds itself byte-identically.

## 4. Machines, in suggested order

| Machine | Target | Host | Oracle | Notes |
|---|---|---|---|---|
| **RISC-V 64** | easy | easy | gas, qemu-riscv64 | Do this first: the honest test that porting is one file. Scattered immediate bits. Branches reach only 4 KiB, so arms: short branch, else inverted branch over `jal` |
| **eBPF** | easy | no | kernel verifier, `llvm-mc` | Fixed 8-byte instructions. The verifier is a free correctness check |
| **WebAssembly** | **spiked, works** | hard | node, `wabt` | See 4.1 |
| **CUDA Tile IR** | medium | never | NVIDIA's `tileiras` (not yet run) | The NVIDIA target. See 4.2 |
| **SPIR-V** | medium | never | `spirv-val` | Binary words, so a natural fit. Needs unique ids: gap G2 |
| **AMD GPU** | medium | never | `llvm-mc -mcpu=gfx...` | Documented machine code, unlike NVIDIA's |
| **Metal (AIR)** | scalar compute | never | Apple `metal`, `metal-tt`, GPU | See `lib/air.fi` and [AIR coverage](STATUS.md) |
| **Cortex-M / AVR** | easy | no | gas, qemu | Good showcase for a tiny assembler |

### 4.1 WebAssembly

`spikes/wasm.fi` builds a module with a looping function; node runs it: sum(100) = 5050. Section sizes are just label differences settled as forward references, and LEB128 is just a ratchet: an over-long form is still valid wasm. **No core change was needed.**

Growth path:
1. All integer ops, memory, tables, imports. Then floats (gap G5), SIMD, GC, threads.
2. **Target done** when `wasm-validate` accepts every generated form.
3. **As host: hard.** Lira has free jumps; wasm has only structured control flow. Three ways:
   - *dispatch loop:* each label starts a block, a `br_table` in a loop selects the next. Simple, slow, works for anything. Lira registers become wasm globals or locals. **Start here.**
   - *structured Lira:* write the core with loop/if rules that each target lowers its own way. Better code, more discipline.
   - *relooper:* recover structure. Not small. Avoid.

   Calls and devices map to imports. The device table becomes imported functions: the browser is simply another host. This gives Fiat in a web page.

### 4.2 NVIDIA: Tile IR

Owner's decision, 2026-12-10: NVIDIA support means **CUDA Tile IR bytecode**. PTX is not a target (it is text only).

Tile IR is a public, versioned, binary format: https://docs.nvidia.com/cuda/tile-ir/ . NVIDIA's `tileiras` or the driver compiles it. It programs tiles of tensors, not individual threads, so a kernel is written differently from PTX or SPIR-V.

**Status: nothing built or checked yet.** Below is read from NVIDIA's 13.3 documentation through a summariser. Confirm every number against the page before relying on it.

| Piece | Form |
|---|---|
| Header | magic `7F 54 69 6C 65 49 52 00`, then major u8, minor u8, tag u16 |
| Section | id byte (top bit = alignment follows), length varint, [alignment varint, `CB` padding], payload |
| Section ids | 00 end, 01 strings, 02 functions, 03 debug, 04 constants, 05 types, 06 globals. Required: 01 02 05 00 |
| String table | count varint, start offsets u32[], bytes |
| Type table | count varint, start offsets u32[], entries: tag byte + payload. 03 i32, 07 f32, 0D tile, 0E tensor view, 0F partition view, 10 function, 11 token |
| Function | name index, signature index, flags byte (2 = kernel entry), location index (0 = none), body length, body |
| Instruction | opcode, location index, then per-operation fields; results are numbered implicitly in order |

**Settle these first.** The documentation is silent or contradicts itself on:

1. The bit layout of its varint. It is called both PrefixVarInt and a LEB128 variant, which differ for every value.
2. Whether the version is fixed fields or a varint.
3. The opcode numbers. The Binary Format page gives only examples; look in Operations, or in NVIDIA's `cuda-tile` repository if the owner is content with that as a source. Record whichever in `@from`.

**Why it suits Fiat:** the shape is `lib/wasm.fi` again: variable-width integers as ratcheted arms, section sizes as forward differences. Note the ratchet's precondition: over-long integers must be legal. If Tile IR requires minimal ones, sizes must use `if`, not `|`.

**What it needs from the core:** value numbers are implicit and sequential, and every type and string has an index. By hand that is tedious, ghost memory counters carry it (SPEC 5.2).

Path:
1. Settle the three questions. Write `lib/tileir.fi`: header, sections, tables.
2. An empty kernel. **Gate:** `tileiras` accepts it. Compiling needs no GPU; `tileiras` is proprietary, so **the owner installs it** and accepts its licence. Never redistribute it.
3. Constants, arithmetic, tensor views, load and store, tokens, `if`, `for`. Differential: generate each operation, let `tileiras` accept or reject.
4. Types as Fiat classes, so a shape or element mismatch is a `no rule` error before NVIDIA sees it.
5. Vector add, then matrix multiply, on real hardware against a CPU model.

SPIR-V and AMD remain the routes to other GPUs. One kernel language over several of them would have to be tile-shaped. Unvalidated.

## 5. Core gaps

Known limits that growth will hit. Fix in the core or standard library once, with conformance cases. Each is a breaking-change risk, so take G3, G4 and G8 before anyone depends on v0.

| | Gap | Who hits it | Proposal |
|---|---|---|---|
| G1 | ~~No accumulation~~ | – | **Done:** ghost memory (SPEC 5.2) |
| G2 | ~~No counters~~ | – | **Done:** ghost memory and `last()` |
| G3 | Cannot build a name from parts | `section code` defining `code.end`; structs | `#` pastes words in rule bodies: `x # ".end"` |
| G4 | `end`, `if`, `else`, `rule` are reserved | wasm and many others use them as instructions | today: rename (`finish`). Or a `'end` escape |
| G5 | No floats | wasm, GPU, SSE constants | `float(N, "1.5")` yielding bits; no float arithmetic |
| G6 | 64-bit values only | wide SIMD constants | several `emit`s; maybe never fix |
| G7 | Little-endian only | network formats, old CPUs | rule using shifts; no core change |
| G8 | One class per name | `eax` as both `reg32` and `reg` | classes form a tree: `let eax : reg.r32` matches both |
| G9 | Recursion limit 256 | tables | `rep N, i` (PLAN D4) |
| G10 | No text of a capture | listings, debug info | `text(x)` yields the captured tokens as a string |

## 6. Depth

Directions, roughly by value for effort. All **unvalidated**.

1. **Expansion trail in errors.** Every diagnostic shows the chain Lira → native → helper, with `@says`. The trace already holds it. Cheap, and the best usability gain.
2. **Editor service.** Resident engine + LSP: hover a line to see its bytes and address; unknown names underlined as typed.
3. **Lifting.** The disassembler exists (SPEC 14). Next: shapes run in reverse, to lift native code back to Lira, then out again for another CPU. Binary translation by rules alone, where it can be vouched for.
4. **Proving rules.** Extend the [current lowering proofs](STATUS.md#lira-lowering-verification) to symbolic immediates, offsets and targets for every arm. Model device calls and syscall boundaries explicitly.
5. **Search.** Extend the offline overlay search to the resident engine. Record which operands each proof covers before writing an overlay with `@proven` evidence (SPEC 12).
6. **Higher Lira.** Structured `while`/`when`, named locals, register allocation – each as a rule library, never core. The first that shortens `src/fiat.fi` itself earns its place.
7. **Linking by network.** With units, linking is another node. Read `.o` and `.a` as units exporting names.
8. **Debug info.** DWARF line tables from cell positions and ghost memory.
9. **Native rule bodies** (PLAN M9). Only if profiling says rule execution dominates.

## 7. Waves

| Wave | After | Work | Done when |
|---|---|---|---|
| 1 | M2 | RISC-V target, then host | Fiat rebuilds itself under qemu-riscv64, core unchanged |
| 2 | M3 | G3, G4, G8, expansion trail | conformance extended; SPEC v1 |
| 3 | wave 2 | wasm target complete; eBPF | `wasm-validate` and the kernel verifier accept all forms |
| 4 | M6 | wasm host by dispatch loop | Fiat in a browser assembles `src/fiat.fi` to the same bytes |
| 5 | wave 2 | Tile IR, then SPIR-V | `tileiras` accepts every generated form; a kernel matches a CPU model on real hardware |
| 6 | M7 | editor service, lifting | edit to bytes on screen under 20 ms; lifted programs agree with originals |
| 7 | wave 6 | proofs, then search | every lowering proved; search never changes a default build |

Stop and ask the owner before waves 2 (language changes) and 5 (needs `tileiras` installed, then GPU hardware).
