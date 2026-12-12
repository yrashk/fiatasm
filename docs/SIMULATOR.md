# A Simulator Made of Rules and Meanings

`fiatm sim` (`build/fiatm`, C99, `make build/fiatm`) runs static Linux ELF binaries for RV64, AArch64 and x86-64. It has no instruction decoder and no instruction semantics of its own. It decodes bytes by running Fiat's encoding rules backwards, and it executes each decoded statement by the statement's **meaning** ([MEANINGS](MEANINGS.md), [`SPEC.md`](../SPEC.md) §15). To support a new instruction, you write its rule and meaning; the simulator needs no change.

The simulator is also the final check on the meanings themselves. It runs Fiat's own self-build, about 3.8 billion statements on x86-64, and the result must match the native build byte for byte.

## 1. Running it

```bash
build/fiatm sim build/fiat-rv64 src/fiat-x64.fi out.bin
```

```bash
build/fiatm sim --stats build/fiat-x64 src/fiat-x64.fi out.bin
```

The machine is chosen from the ELF header (`e_machine`), and with it the library (`lib/rv64.fi`, `lib/a64.fi`, `lib/x64.fi`) and the system call ABI. `--lib FILE` runs on other rules and meanings. The exit status is the program's own.

| Option | Effect |
|---|---|
| `--stats` | statements run, time, rate, compiled blocks and the time spent learning the decoder, on stderr |
| `--lib FILE` | rules and meanings to use instead of the machine's default |
| `--undef V` | the value a meaning's `undefined` reads as, or `stop` to fault on it (default: `stop`; 0 on x86-64) |

## 2. How it works

### 2.1 Decoding: rules run backwards

The decoder (`tools/fm/dis.c`) is built from a library's rules when the simulator starts. It assembles each rule with probe operands, learns which bits are fixed and which come from each operand, and so learns every arm of every rule, including arms the assembler would never pick ([`SPEC.md`](../SPEC.md) §6). The simulator asks it for the statement at the pc and gets back Fiat source text, such as `add rax, rdx`, and its size.

If the bytes match no rule, the simulator stops with `cannot decode`. That is a gap in the rules, not in the simulator.

Learning runs `fiat --probe` once per probe and dominates start-up (x86-64: about 75 s in one process). Two things cut it:

- **Workers.** Rules are shared among `FIATM_JOBS` processes (default: one per online CPU), each with its own probe; the tables merge back in rule order, so the result is byte-identical to one process (x86-64: 26 s with 4).
- **A cache.** The learned tables are kept in `build/fiatm-cache/`, keyed by a hash of the flattened library and the fiat binary, so a change to either relearns. A later start loads them in milliseconds. A damaged file is ignored and rebuilt; `FIATM_NO_CACHE=1` turns the cache off. Loading a file touches it, and CI keeps the directory between runs (`actions/cache`) and drops the files a run did not touch.

Decoding checks each candidate by assembling its text again, and one `fiat --probe` build costs about 2–5 ms, nearly all of it loading the library. For many instructions at once, `fm_dis_prefetch` (`P` in `fiatm serve`, `means.Dis.prefetch`) gathers their unchecked candidates and has the probe assemble them in one build (`*N`: each statement at its own `org` between two labels). When a batch fails, the probe names the statement (`ERR K`), which is checked alone, and the rest is batched again (a failure it cannot place splits the batch in halves). A table whose candidates often fail to assemble (AArch64 `ubfx` read from an `lsr`) has its candidates checked alone, which builds only the rules for their head. A single candidate is checked alone as before, and the verdicts are the ones decoding would reach, so output does not change. `FIATM_BATCH_CHECK=1` also checks every batched result alone and stops on a difference. The provers prefetch each batch of 128 cases: `prove_models` runs about 4 times faster.

Decoding solves only the tables that one byte of the instruction allows. The decoder indexes its tables by the byte (of the first four) whose fixed bits split them best; each list keeps table order, so the first match is the same as in a full scan (x86-64: decoding about 3 times faster). The provers ask `fiatm serve` for a whole run at once (`X`: decode, find and bind each statement, `means.Dis.run`) instead of three requests per statement.

### 2.2 Executing: the statement's meaning

The meanings reader (`tools/fm/means.c`) finds the rule that would assemble that text (later outranks earlier, [`SPEC.md`](../SPEC.md) §5) and binds its meaning to the operands. That gives a small IR: register and scalar writes, loads, stores, `if`, `pc`, `trap`.

Because the text goes back through rule selection, a statement executes by the meaning the assembler would attach to it. The decoder and the assembler cannot disagree quietly: a decoded form that no rule assembles has no meaning, and the simulator stops with `no meaning for`.

### 2.3 Blocks

Walking the IR tree for every statement is slow. The simulator instead compiles each straight run of statements, up to the first one that can change the pc or trap (64 at most), into one flat list of operations (`tools/fm/vm.c`):

- Operands point straight at the machine's register and scalar cells, constants and temporaries.
- Writes to flags that a later statement in the same block overwrites before reading are dropped (`dead_flags`). On x86-64 most flag writes are dead.

Blocks are cached by address. Fiat's self-build runs at 17–25 million statements per second (x86-64 24.6 M/s, RV64 22.5 M/s, AArch64 16.7 M/s).

### 2.4 Memory and Linux

Memory is paged and little-endian. Only the ELF's `PT_LOAD` segments, an 8 MiB stack and anonymous `mmap` regions exist; any other access faults with the address.

A system call is a meaning that executes `trap` (`ecall`, `svc`, `syscall`). The simulator serves `read`, `write`, `openat`, `close`, `exit`, `exit_group` and anonymous `mmap` from the host. RV64 and AArch64 share Linux's generic numbering; x86-64 numbers are mapped to it. Any other trap stops the run and names the trap.

## 3. Undefined values

Some architectures leave results undefined: on x86-64, `imul` leaves AF, ZF, SF and PF unspecified, and a shift by more than one leaves OF unspecified. A meaning says `undefined` there instead of guessing what one CPU does.

By default the simulator stops when it reads an undefined value, because a program that depends on one is not portable. x86-64 flags are undefined so often that this would stop almost at once, so on x86-64 `undefined` reads as a fixed value instead, and the program is run twice:

```bash
build/fiatm sim --undef 0  build/fiat-x64 src/fiat-x64.fi a.bin
```

```bash
build/fiatm sim --undef -1 build/fiat-x64 src/fiat-x64.fi b.bin
```

If both runs give the same output, the program does not depend on undefined bits, whatever a real CPU puts there. Fiat's self-build passes this.

## 4. The self-build check

Fiat's native binaries (`build/fiat-rv64`, `build/fiat-a64`, `build/fiat-x64`) each assemble `src/fiat-x64.fi`, the self-hosted core. Run on the simulator, each must produce exactly the bytes the native build produces.

This tests every instruction Fiat's compiled core uses, in the combinations its own source drives it through. Each assumption along the way must hold: the decoder reads every form, every meaning is right, and stack, system calls and memory behave as on Linux. On x86-64 the run is 3,805,233,795 statements in about 2.5 minutes, plus the time to learn the decoder, and it is identical with undefined flags read as 0 and as all ones.

Where this sits among the other checks on meanings is described in [MEANINGS](MEANINGS.md) §3.

## 5. Debugging a run

- **`cannot decode BYTES at ADDR`**: no rule produces these bytes. Check with `build/fiatm dis LIB IMAGE`, then add the rule or the arm.
- **`no meaning for 'TEXT'`**: a rule assembles the text, but neither it nor a standalone `means` pattern gives it a meaning.
- **`access to unmapped ADDR`**: a load or store outside mapped memory, usually a wrong address computation in a meaning. Run that instruction through `mcheck` ([MEANINGS](MEANINGS.md) §5).
- **Output differs from native**: bisect on the statement count, then compare the state the simulator reaches with the native program under `qemu-*-static -g` or `gdb`.

## 6. Limits

- Static ELF only: no dynamic loader, no threads, no signals.
- Only the system calls above.
- Instructions without meanings (SIMD, AArch64 `mrs`/`msr`/`sys`) stop the run.
- The first start after a library or fiat change learns the decoder (seconds to a minute). Compiling meanings to host code for a JIT is the next step of `#108`.
