# SSA: a portable intermediate language

Fiat's SSA language is a target for compilers, DSLs and tools. A producer writes typed values and basic blocks, never registers. `lib/ssa.fi` lowers it to portable Lira, so one program runs on x86-64, AArch64, RISC-V 64 and WebAssembly. Like Lira, it is a library of rules, not part of the core.

Status: integer language implemented and proved (issue #111). See [Limits](#limits) for what is not done yet.

## 1. A first program

```
; gcd.ssa
gcd:
func (.a : i64, .b : i64) : i64
    br .loop(.a, .b)
block .loop(.x : i64, .y : i64)
    def .z = eq .y, 0
    brif .z, .done(.x), .step(.x, .y)
block .step(.x1 : i64, .y1 : i64)
    def .r = urem .x1, .y1
    br .loop(.y1, .r)
block .done(.x2 : i64)
    ret .x2
endf
```

Build it with a target's Lira lowering, then `lib/ssa.fi`:

```
include "lib/lira-x64.fi"      ; or lira-a64.fi, lira-rv64.fi, lira-wasm.fi
include "lib/elf.fi"
include "lib/linux.fi"
include "lib/ssa.fi"
include "gcd.ssa"
```

The function is an ordinary Lira function: `call gcd` with arguments in `r0` and `r1` gets the result in `r0`. `tests/ssa/run.py` shows complete wrappers for all four targets. `examples/bf/` is a whole front end: a Brainfuck compiler in C that writes this language.

## 2. Lexical rules

SSA source is Fiat source (`SPEC.md` §2): one statement per line, `;` comments, numbers as in Fiat (`0x1F`, `-7`, `'A'`).

**Names are local names.** Write every value and block name with a leading dot: `.x`, `.loop`. Each function opens with a top-level label (`gcd:`), and Fiat makes `.x` mean `gcd.x`. So names need only be unique within a function, and they never collide with a target's register names (`x1`, `a0`, `rax`) or with library names. A plain name (`x`) also works but is global to the program, so avoid it.

Names starting with `ssa.` are reserved.

## 3. Types

| Type | Meaning |
|---|---|
| `i8`, `i16`, `i32`, `i64` | integer of that many bits, two's complement. Signedness belongs to operations, not values |
| `ptr` | an address; behaves as `i64` |
| `void` | a function result only: none |

Every value has a type. Parameters state theirs; a definition takes its type from its operands, or `i64` for `const`, `addr`, loads, calls, compares and `zext`/`sext`. `def .x : TYPE = ...` states the type:

- on `const`, `trunc`, `zext`, `sext`, loads, calls, compares and `copy`, it chooses the result type, and the result is converted to it (its low bits, sign-extended);
- on arithmetic it must equal the operands' type.

Arithmetic wraps at the type's width: `i8` 100 + 100 is -56. Binary operations need operands of one type; a mismatch is the error `stated type differs from the operands' type`, and `zext`, `sext` and `trunc` convert. Constants take the type of the other operand or the target parameter. An unknown type is a `no rule` error.

Representation, which Lira code calling SSA sees: an `iN` value is held as the 64-bit sign extension of its N bits, in registers, arguments and results. An argument passed to a narrow parameter is truncated on entry.

## 4. Functions

```
NAME:
func (PARAMS) : TYPE        ; TYPE void, or no `: TYPE`, for a function returning nothing
    ...blocks...
endf
```

- At most 6 parameters, arriving in Lira's `r0`–`r5`. The result returns in `r0`.
- The function's body starts as its **entry block**, whose parameters are the function's.
- An SSA function preserves every `s`-register it uses, so Lira code may call it with values in `s0`–`s4`. It assumes the same of everything it calls: a Lira function called from SSA must preserve `s0`–`s4`.
- Functions may call each other and themselves, in any order. `addr NAME` gives a function's address for `callr`.

## 5. Blocks

```
block .NAME(PARAMS)
    statements
    one terminator
```

- A block begins with `block` (or the `func` line) and ends with exactly one terminator.
- **Values are block-local.** A block uses only its parameters and the values it defines. Anything else it needs arrives as a block argument. The `gcd` example passes `.x` to `.step` explicitly for this reason. A use from another block is the error `value defined in another block; pass it as a block argument`.
- At most 10 block parameters.

Block-local values are a choice: every block becomes straight-line code, a block's parameters always arrive in the same registers, and a loop needs no lifetime extension. The cost falls on producers, which must thread values through block arguments. See `DECISIONS.md` (2026-12-11).

## 6. Statements

`a`, `b`, `c` are values. `K` is a constant expression. `T` is the operands' type, N its width.

| Statement | Meaning |
|---|---|
| `def .x = const K` | `K`, as the stated type (default `i64`) |
| `def .x = copy a` | `a` |
| `def .x = addr .L` | address of label `.L` (data or code) |
| `def .x = add a, b` | also `sub`, `mul`, `and`, `or`, `xor`: wrap modulo 2^N. `b` may be `K` |
| `def .x = shl a, b` | also `shr` (logical), `sar` (arithmetic): count is `b mod N`. `b` may be `K` |
| `def .x = udiv a, b` | unsigned; `a / 0` is all ones (-1 as `T`). `b` may be `K` |
| `def .x = urem a, b` | unsigned; `a % 0 = a` |
| `def .x = sdiv a, b` | signed, truncating; `a / 0 = -1`; `MIN / -1 = MIN` |
| `def .x = srem a, b` | signed, sign of `a`; `a % 0 = a`; `MIN % -1 = 0` |
| `def .x = eq a, b` | 1 or 0, as `i64` unless stated. Also `ne`, `slt`, `sle`, `sgt`, `sge` (signed), `ult`, `ule`, `ugt`, `uge` (unsigned, at width N). `b` may be `K` |
| `def .x = select c, a, b` | `a` if `c != 0`, else `b`; type of `a` and `b` |
| `def .x = zext a` | `a` as an unsigned number: its N bits zero-extended, then as the stated type (default `i64`) |
| `def .x = sext a` | `a` as a signed number, as the stated type (default `i64`) |
| `def .x = trunc a` | the low bits of `a`, as the stated type (default `T`) |
| `def .x = zext8 a` | low 8 bits of `a`. Also `zext16`, `zext32` |
| `def .x = sext8 a` | low 8 bits of `a`, sign-extended. Also `sext16`, `sext32` |
| `def .x = load64 p` / `load64 p, K` | 8 bytes at `p + K`. `load32`, `load16`, `load8` zero-extend; `sload32`, `sload16`, `sload8` sign-extend |
| `store64 p, v` / `store64 p, K, v` | store `v` at `p + K`. `store32`, `store16`, `store8` store the low bytes |
| `def .x = call F(a, ...)` | call function `F` with at most 6 arguments; each may be `K` |
| `def .x = callr p(a, ...)` | call the function at address `p` with at most 6 arguments |
| `def .x = dev N(a, ...)` | call Lira device `N` (`DEV_WRITE`, ...) with at most 4 arguments |
| `do F(a, ...)` | also `do callr p(...)`, `do dev N(...)`: call for effects; any result is dropped |

Division follows RISC-V's rules (*The RISC-V Instruction Set Manual, Volume I*, "M" extension, division by zero and overflow), at the operands' width. So every operation is defined for every input, and a program means the same on every target.

Memory is little-endian. Loads and stores take effect in program order, and so do calls. A load or store at an address the program does not own is outside the language: what happens is the target's.

The meanings are written once, as code, in `tools/ssa_means.py`. The reference interpreter and the prover (§9) both use them.

## 7. Terminators

| Terminator | Meaning |
|---|---|
| `br .T(a, ...)` | jump to block `.T`, binding its parameters to the arguments |
| `brif c, .T(a, ...), .F(b, ...)` | to `.T` if `c != 0`, else to `.F` |
| `switch v` / `case K, .T(...)` ... / `default .T(...)` | to the first case whose `K` (as `v`'s type) equals `v`, else to the default. The `case` lines and one `default` follow `switch` directly |
| `ret a` / `ret K` / `ret void` | return `a` or `K` in `r0`, or nothing |
| `unreachable` | exit the process with status 134 |

A branch's arguments are assigned to the target's parameters all at once, so `br .loop(.y, .x)` swaps. An argument may be `K`; it becomes the parameter's type. An argument's type must equal its parameter's.

## 8. Lowering

`lib/ssa.fi` turns each statement into portable Lira as it goes. Everything below is the library's business, not the language's: a producer never sees it.

- **Single assignment** is Fiat's: a value is a decree, `let .x : ssa.val = id`, and a name is decreed once.
- **Liveness** comes from settling. Each use stores a tick in ghost memory, and `last(ssa.lu[v])` tells a use whether it is the last one, with no separate pass.
- **Allocation** is linear scan over ten registers: `r1`–`r5`, then `s0`–`s4`. A value takes the register of an operand that dies at its definition, else a free one. With none free, whichever live value ends last moves to a frame slot (Poletto and Sarkar).
- **Scratch** registers are `r0` and `r6`. They reload spilled operands, hold a spilled result before its store, and break parallel-move cycles.
- **Block parameters** live in fixed registers: parameter `i` is pool register `i`. A branch moves its arguments there as a parallel move, saving one register in `r6` per cycle.
- **Narrow types** are kept sign-extended: after any operation that could leave junk above bit N, a `shl`/`sar` pair restores the form. Unsigned operations on narrow values zero-extend copies of their operands first.
- **Division** checks for zero first. Signed division works on magnitudes, because Lira's `div` is unsigned.
- **Variable shifts** shift one bit at a time, because Lira's shifts take constant counts.
- **Calls** spill the values in `r1`–`r5` that outlive the call, move the arguments to `r0`–`r5` as a parallel move, and take the result from `r0`. `callr` parks the pointer in a frame slot while the arguments move.
- **Frame**: `begin`, then pushes of the `s`-registers the function uses, then one push per frame slot. Slot `m` is `[sp + 8*m]`, reached with `getsp`. The slot count and saved registers are known only at the end of the function and are settled through `last()`.

## 9. How it is checked

- **Meanings.** `tools/ssa_means.py` states what each operation means, as Z3-style expressions over 64-bit words.
- **Interpreter.** `tools/ssa_interp.py` runs SSA from those meanings. It shares no code with the library.
- **Corpus.** `tests/ssa/` has 51 programs: algorithms (sieve, sorts, CRC-32, Ackermann, Takeuchi, binary search, linked lists), every type and conversion, switch, function pointers, devices, and register pressure past the ten registers. `tests/ssa/run.py` runs each on all four targets, compares the output byte for byte with the interpreter's, and checks that the self-hosted assembler gives the same bytes as the C bootstrap.
- **Fuzzing.** `spikes/ssa_fuzz.py` does the same for random programs with up to 30 live values, loops, calls and block arguments.
- **Proof.** `spikes/prove_ssa.py` assembles about 1600 small functions, covering every operation at every type in several allocation contexts (operands in registers, the same operand twice, operands live afterwards, operands and results spilled), as well as branches, parallel moves, switches, calls and memory. It executes the Lira bytecode symbolically, and Z3 proves on every path that the result equals the meaning, that `s0`–`s4` and `ctx` survive, that memory changes only where it should, and that no `div` sees zero. Every rule in `lib/ssa.fi` must fire in some proved case. `tools/prove.py` proves each Lira statement's native encoding on x86-64, AArch64 and RISC-V 64, so the two proofs together reach machine code.
- **A front end.** `examples/bf/` compiles Brainfuck to SSA and runs the result on all four targets.

`make ssacheck` runs the corpus, the fuzzer and the proof.

## Limits

Open work is tracked in issue #118:

- No `f32`/`f64` or vectors.
- At most 6 function arguments, 4 device arguments and 10 block parameters.
- Only the portable path exists: no direct per-target overlays, so code is correct but not fast (variable shifts loop, signed division branches).
- Values live across a call are spilled even when an `s`-register is free.
