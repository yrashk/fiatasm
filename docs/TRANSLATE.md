# x86-64 to AArch64 Translation Design Note (M6b)

`lib/x64-on-a64.fi` translates x86-64 assembly source directly into AArch64 machine code using ordinary Fiat rules and ghost registers. This note documents the design boundaries for **system calls** and **memory ordering** before implementing them.

## 1. Flag semantics (implemented)

- Ghost `fl = 1` means AArch64 `NZCV` holds exact comparison flags from `cmp` (where `b.eq`, `b.ne`, `b.lt`, `b.ge`, `b.le`, `b.gt`, `b.lo`, `b.hs`, `b.ls`, `b.hi` match x86 `je`, `jne`, `jl`, `jge`, `jle`, `jg`, `jb`, `jae`, `jbe`, `ja`).
- Ghost `fl = 0` means `NZCV.Z` holds x86 `ZF` after `test`. This supports `je` and `jne`.
- Ghost `zr = reg` means x86 `ZF` mirrors whether `reg == 0` (set by `add`, `sub`, `and`, `or`, `xor`, `neg`, and nonzero immediate shifts). A 32-bit arithmetic write zero-extends into the full register. The ghost records that full register so `CBZ` and `CBNZ` can consume it directly.
- A 64-bit immediate shift masks its count to six bits. A masked count of zero preserves the destination and the existing flag ghosts. Register-count shifts are rejected.
- Both ghosts are automatically forgotten at every label (`SPEC.md` §5.2). Any conditional jump whose flags cannot be vouched for fails at assembly time with `assert`.
- Arithmetic instructions (`add`, `sub`) do **not** vouch for carry/overflow (`CF`/`OF`), so unsigned/signed ordered jumps after `add`/`sub` are refused unless preceded by `cmp`.

## 2. System calls (design)

Linux x86-64 and Linux AArch64 differ in three ways:

1. **Register ABI:**
   - x86-64: syscall number in `rax`; args in `rdi, rsi, rdx, r10, r8, r9`; return in `rax`; `rcx` and `r11` clobbered.
   - AArch64: syscall number in `x8`; args in `x0..x5`; return in `x0`; `x0` overwritten.
2. **Syscall numbers:** completely distinct tables (e.g. `write`: 1 vs 64; `exit`: 60 vs 93; `mmap`: 9 vs 222).
3. **Removed legacy syscalls on AArch64:** `open` (x86-64 #2) does not exist on AArch64; it must be rewritten to `openat(AT_FDCWD=-100, path, flags, mode)` (#56). Similarly `stat`/`unlink`/`mkdir` become `*at` variants.

**Rule:** static translation can only translate `syscall` when the syscall number is statically known (tracked via a ghost `sys_nr` set by `mov rax, imm` and forgotten on any write to `rax` or label). Unknown dynamic syscall numbers must be refused with `assert known(sys_nr)` rather than emitting a broken `svc 0`.

## 3. Memory ordering (design)

x86-64 implements Total Store Order (TSO): every load has acquire semantics, every store has release semantics, and only store-load reordering is permitted (`mfence` or `lock` restores full sequential consistency). AArch64 is weakly ordered (loads and stores may reorder freely across addresses).

**Translation modes (opt-in via overlay or library flag):**
- **Single-threaded / data-race-free (default):** plain `ldr`/`str` for ordinary memory ops; `mfence` -> `dmb ish`; `lfence` -> `dmb ishld`; `sfence` -> `dmb ishst`; `lock.xadd` -> `ldaddal`; `lock.cmpxchg` -> `casal`.
- **Strict TSO preservation (for lock-free concurrent x86-64 code):** lower loads to `ldar` and stores to `stlr` (or wrap with `dmb ish` where addressing modes require base+offset), paying the AArch64 barrier cost only when requested via an overlay (`--with lib/tso.fi`).

## 4. Stack and direct calls (implemented)

Stack slots are eight bytes on x86-64 and sixteen bytes on AArch64. A native x86-64 call saves the new return address on the stack. The AArch64 wrapper saves the incoming `x30` before `BL` and restores it after the callee returns. Stack offsets and saved return-address values follow the target's layout.

The proof follows assembled calls and returns with symbolic register and memory values. It checks the intended continuation at each return, exact stack writes, and preservation of the incoming stack pointer and link register when control returns to the caller.

## 5. Wide immediates (implemented)

Fiat's native x86 `add`, `sub` and `cmp` materialize immediates outside the signed-32 range in `r11`. Both libraries reject this range when the instruction's left operand aliases `r11`. Signed-32 immediates can still use `r11` as the operand. Programs that use both libraries must treat `r11` as clobbered after an accepted wide instruction. The AArch64 translation uses its own scratch register and preserves the register mapped to `r11`. The proof checks this difference explicitly along with the branch destination, other mapped registers, stack pointer and memory.
