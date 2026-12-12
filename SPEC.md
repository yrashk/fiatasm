# Fiat core specification, v0

Sections 1–7 are implemented by `src/fiat-*.fi` (self-hosted portable Lira) and `seed/fiat0.c` (C bootstrap), which self-host byte-identically on x86-64 and AArch64 and agree across all conformance tests and tens of thousands of fuzzed programs. Section 8 is implemented for Linux (slots 0–6). Sections 9–10 are **unvalidated** except where stated. Sections 11–14 are implemented and tested.

## 1. Model

A **world** is an assignment of values to names plus a sequence of bytes. A source file decrees one. Assembly finds a world in which every decree holds at once, or reports why it cannot.

- A **cell** is one top-level statement with everything it expands to. Cells are executed in source order.
- A **name** has a value, a kind `k` (0 number, 1 position) and an optional class.
- A **rule** gives meaning to a statement.
- The **cursor** is the current address. `org` moves it. Output bytes are simply concatenated.

Everything is deterministic: output is a function of the source, the files it loads and its arguments.

## 2. Tokens

Source is bytes, one statement per line. `;` starts a comment, outside strings. Blank lines are ignored. Case matters. Spaces only separate.

| Token | Form |
|---|---|
| number | `0x1F`, `0b101`, `10`, with `_` allowed; `'A'` is one byte as a number |
| word | `[A-Za-z_.][A-Za-z0-9_.]*` |
| string | `"..."`, no escapes, no newline |
| operator | `=> << >> == != <= >=` or one of `- + * / % & | ^ ~ ! < > = ( ) [ ] , : $ @ # { } ?` |

Any other byte is an error. Strings are byte strings. A line whose first token is `@` is an annotation (13). Otherwise `@ # { } ?` have no core meaning and are free for rules.

## 3. Statements

The core knows these. Anything else is looked up as a rule.

| Statement | Meaning |
|---|---|
| `NAME:` | decree NAME = cursor, k = 1. Alone on its line |
| `let NAME = E` | decree NAME |
| `let NAME : CLASS = E` | and give it a class |
| `emit W, E, ...` | each E as W little-endian bytes, W in 1 2 4 8. A string contributes each of its bytes as W bytes |
| `fill N` / `fill N, B` | N copies of byte B, default 0. 0 <= N <= 2^26 |
| `org E` | cursor = E. Emits nothing |
| `assert E` / `assert E, "why"` | E must be nonzero |
| `if E` ... `else` ... `end` | exact condition, see 6. `else` optional. Nests |
| `rule` ... | see 5. Top level only |
| `next STATEMENT` | inside a rule: the same, as if this rule and all that outrank it did not exist |
| `ghost NAME = E` / `ghost NAME[E] = E` | compile-time state, see 5.2 |
| `include "path"` | splice a file's lines here. Relative to the including file. Cycles are errors |
| `with "path"` | apply an overlay file of rules and shapes, see 12. Relative to the containing file. Top level only |
| `means` ... / `state` ... / `slice` ... | what instructions do, for tools. The core skips them, see 15 |

`emit` checks range: for W < 8, `-(2^(8W-1)) <= v < 2^(8W)`.

**Names are decreed once.** A second decree of a name in a world is an error. What changes as assembly proceeds is a ghost (5.2). In a round that has the error anyway, the later value stands.

**Local names** begin with `.`. Outside rules, `.x` means `L.x`, where L is the nearest preceding non-local top-level label. Inside a rule body, `.x` is private to that invocation.

## 4. Values and expressions

Values are 64-bit two's-complement integers that wrap. Strings exist only as `emit` items and function arguments.

Binary operators, loosest first, all left-associative:

1. `== != < <= > >=` (signed, yield 0 or 1)
2. `|`
3. `^`
4. `&`
5. `<< >>` (`>>` arithmetic; count 0..63, else error)
6. `+ -`
7. `* / %` (truncate toward zero; zero divisor is an error)

Unary `- ~ !` bind tightest. Parentheses group.

| Primary | Value |
|---|---|
| `$` | start of the innermost rule invocation, or of the top-level statement. Constant throughout it; k = 1 |
| name | its value |
| `fits(N, E)` | 1 if E fits N signed bits (0 if N <= 0; 1 if N >= 64) |
| `len("s")` | length |
| `file("path")` | file contents as a string |
| `arg(I)` | I-th extra command-line argument as a string, `""` past the end |
| `known(G)` | 1 if ghost G has a value here |
| `last(G)` | value of ghost G at the very end of the program. A forward reference, settled like any other |

**Unknown.** A name with no value yet is unknown. Any expression touching an unknown is unknown.

**k-arithmetic.** `+` adds k and `-` subtracts it when the result is 0 or 1. Comparing equal k stays relative. Every other use of a position is **absolute** and yields k = 0. Consequences:

- `target - $` has k = 0: it survives anything that shifts both ends together.
- Emitting a k = 1 value is exactly the condition for needing a relocation. Fiat gets relocations with no extra machinery.

## 5. Rules

    rule PATTERN => STATEMENT

    rule PATTERN
        STATEMENTS
    end

    rule PATTERN
    | GUARD => STATEMENT
    | GUARD
        STATEMENTS
    | => STATEMENT           ; no guard: always applies
    end

**Pattern.** The first token is a word, the **head**. After it:

- `x` captures one or more tokens, balanced in `()` and `[]`, with no comma at depth 0. Shortest first, with backtracking.
- `x:C` captures exactly one word, currently a name of class C. The name must be decreed before use in source order or in the previous round.
- `"word"` matches that word literally.
- anything else matches itself. The whole statement must match.

**Selection.** A rule exists from its definition onward. Among rules with the same head, **later outranks earlier**. Take the highest-ranking rule whose pattern matches and one of whose arms applies; a rule with no arm that applies lets the next one down try. So a specific rule can handle only the cases it improves. Write the general form first and the specific form after it. Getting this backwards makes a general rule recurse into itself.

**Body.** Captures are substituted as token sequences:

- multi-token captures act as if parenthesised, so `x*2` with x = `1+2` is 6;
- but one that stands as a whole operand (between commas, brackets and the statement ends, or directly after the head) dissolves into plain tokens so that patterns can match inside it;
- `$` and `.locals` in a capture keep the caller's meaning.

Nesting deeper than 256 is an error. Recursion is the only loop.

`next STATEMENT` reaches the rule being outranked, to wrap it: `rule mov d:reg, v` / `next mov d, v` / `x.wrote d` / `end`.

### 5.1 Shapes: rules over several statements

    rule
        cmp a:reg, 0
        je t
    => if E                  ; the condition is optional
        cbz a, t
    end

    rule
        while x:reg          ; repeat until x is zero
        body...
        done
    =>
        jmp .test
    .top:
        body...
    .test:
        jne x, 0, .top
    end

`rule` alone on its line, then statement patterns, then `=>`, then the body.

- Patterns match consecutive statements of one sequence: top level, a rule body, an `if` branch, or a captured run. Matching happens before any of them is expanded.
- `x...` alone is a **block**: any number of statements, zero included, up to the next pattern. It is balanced: a statement matching the **first** pattern inside the run needs its own closer. In the body, `x...` alone on a line puts the run back, any number of times.
- `x... MIN, MAX` is a **gap**: between MIN and MAX plain statements, not balanced, and never spanning an `if`. Shortest fit first; if the rest of the shape then fails, longer fits are tried. A shape may have several gaps.
- `! ...` lines after a gap say what it may **not** contain. `! PATTERN` forbids statements that match; `! l:` forbids labels; `! has x` forbids any mention of captured x, including another name of the same register. They are checked once everything is captured, so they may use names captured later.
- `x:` matches a label.
- A name captured twice across matched statements must match the same tokens. A top-level `$` belongs to its own statement and prevents this agreement. A `$` already bound in a rule body compares by its bound position. `!` exclusions still compare literal tokens.
- A label between two adjacent patterns stops a match, since control may arrive there. A run `x...` may contain labels; that is the author's responsibility.
- `=> if E` is a fact: unknown counts as false.
- Among shapes, later outranks earlier. Shapes are tried before single-statement rules.
- A shape must begin and end with a statement pattern, and two runs may not touch.

So blocks, loops, structures and peepholes are all library rules.

`spikes/forward.fi` replaces a load after a store to the same ordinary memory address with a register copy. The store can be adjacent or followed by one register move whose destination differs from the address base and stored source.

**A gap is only as safe as its `!` lines.** They see what is written, not what instructions do implicitly: that `div` destroys `rdx`, or that two addresses coincide. List such instructions by name, or track them with ghosts. Moving code across a gap always needs `! l:`.

**Limit.** A shape sees statements as written at that level, not the expansions of two separate statements. To fuse across expansions, lower to native *source* first and assemble that as a second stage (SPEC 10; **unvalidated**).

### 5.2 Ghosts: compile-time state between rules

Ghosts are registers and memory that exist only while assembling. They emit nothing.

    ghost flags = 1          ; ghost register: one value
    ghost flags = ?          ; forget it
    ghost pool[n[0]] = s     ; ghost memory: numbers or strings, at number indexes

- Written and read in execution order, so a later rule sees what an earlier one left. Nothing carries from one round to the next, except through `last`.
- **A ghost register is forgotten at every label**, local ones included, because control may arrive there from elsewhere. It suits claims about the machine: which register mirrors the zero flag, what a register holds.
- **Ghost memory is never forgotten** within a round. It suits claims about the program: counters, tables, string pools.
- A ghost set from a single word also takes that word's class, so a ghost can hold a register and be used as an operand.
- Reading an unset ghost is unknown. Ask `known(G)` first. The honest pattern is to refuse: `assert known(fl), "flags are not known here"`.
- Every name that appears after the word `ghost` anywhere is a ghost everywhere, except a capture of the enclosing rule or shape: there the word bound at each use is written, and it must already be a ghost (`ghost: q is not a ghost`). Declare such ghosts at top level, e.g. `ghost g = ?`, so that a library passing ghosts as parameters never turns a user's word into a ghost.

A ghost is the author's claim; Fiat does not check it. A rule that changes the machine must update the ghosts that describe it. `lib/x64-on-a64.fi` is the worked example.

## 6. Settling

Guesses become facts here.

    prev := nothing;  state := nothing
    repeat
        execute every cell in source order, giving  cur, state', bytes, errors
        stop if cur = prev and state' = state
        prev := cur;  state := state'

During a round, a name reads as its value in `cur` if already decreed this round, else its value in `prev`, else unknown. `state` holds, per cell, the chosen arms and the invocation-private names. Errors count only in the final round.

**Two kinds of choice, and the difference matters:**

- **`|` arms are preferences.** Counting the arms of all matching rules in rank order, take the first whose guard is nonzero *or unknown*. A given invocation never moves back to an earlier arm within a build: the **ratchet**. Every later arm must be a correct, merely worse, alternative. Use for encodings.
- **`if`, and a shape's `=> if`, are facts.** `if`: It is re-decided every round; unknown selects `else` for now. Use when the two sides mean different things.

Using `|` for a fact is a bug Fiat cannot detect: an early guess sticks. `tests/cases.txt: ratchet-sticks` shows both.

In the final round, an unknown in `emit`, `let`, `if`, `fill`, `org`, `assert` or a guard is an error.

**Termination.** Arms only advance and are finite, so arm movement ends. Values may still chase each other: after 64 consecutive rounds without arm movement the build fails with `counterfeit` and names decrees that still differ. Results are sound but not always minimal: a ratcheted jump may stay long.

**Identity of an invocation** (for ratchet and private names) is its path: cell, then at each level (ordinal of the invocation in its parent arm, chosen arm).

**Diagnostics** are `path:line: message`, one per line, on stderr, with a nonzero exit and no output. The location is the top-level statement. The substrings in `tests/cases.txt` are normative.

## 7. Lira

Portable assembly. 64-bit registers. Not a virtual machine: each statement is a rule that expands to native instructions.

| Lira | x86-64 | AArch64 | Role |
|---|---|---|---|
| r0–r3 | rdi rsi rdx rcx | x0–x3 | arguments, r0 result; volatile |
| r4–r6 | r8 r9 rax | x4–x6 | volatile |
| s0–s4 | rbx rbp r12 r13 r14 | x19–x23 | preserved by device calls |
| ctx | r15 | x28 | device table and engine state |
| t0 t1 | r10 r11 | x16 x17 | lowering only |

| Statement | Meaning |
|---|---|
| `set d, E` | d = constant |
| `lea d, label` | address, position-independent. Within 1 MiB on AArch64 |
| `mov d, s` | register copy |
| `ld d,[b + E]` `ld4` `ld1` | load 8, 4, 1 bytes, zero-extended. `+ E` is mandatory |
| `st [b + E], s` `st4` `st1` | store |
| `add sub and or xor mul d, x` | d = d op x; x register or constant |
| `div rem d, s` | unsigned; s a register; zero divisor is undefined |
| `shl shr sar d, N` | constant N, 1..63 |
| `shlv shrv sarv d, s` | shift d by s mod 64; s a register |
| `jeq jne jlt jle jgt jge jb jae a, x, label` | compare and branch; jb, jae unsigned |
| `cset.eq cset.ne cset.lt cset.le cset.gt cset.ge cset.b cset.ae d, a, x` | d = 1 if the compare of `jeq` ... `jae` holds, else 0; x register or constant |
| `jmp l` `call l` `callr r` | |
| `begin` / `return` | function prologue and epilogue. Every called function starts with `begin`. `return` without `begin` is broken on AArch64 |
| `push r` / `pop r` | balanced pairs. Slot size is target-dependent: never address the stack directly |
| `dev N` | call device N: arguments r0–r3, result r0. Clobbers r0–r6, t0, t1 |
| `c.enter` / `c.leave` | C-callable entry: first argument becomes ctx; `c.leave` returns r0 |

Own calling convention between Lira functions: arguments and result as above, r0–r6 volatile, and each function documents which s-registers it changes.

**Virtual registers v0–v15** (`lib/lira-v.fi`, #161). Lifted code keeps values in native registers the table above does not name, so Lira has sixteen more. Each target lowers a v register to a free native register or to a slot in the ctx block:

| v | x86-64 | AArch64 | RISC-V 64 |
|---|---|---|---|
| native | – | v0–v8: x7–x15 | v0–v5: x7 x17 x28–x31 |
| slot | v0–v15 | v9–v15 | v6–v15 |

- Slot v*k* is the 8 bytes at `ctx + 0x780 + 8k`. A statement with a slot operand borrows an s-register (s4, else s3, else s2). It saves the borrowed register in `ctx + 0x758 + 8n` (n is the s number), loads the slot into it, runs, stores the slot back if written and restores the register. The ctx bytes 0x758–0x7FF belong to v; programs leave them alone.
- v registers are volatile: `dev`, `sys.*` and calls may change them, as they may r0–r6.
- Every statement that takes a register takes a v register. Where a statement takes a constant or a label, a v register is refused with a message, not read as its number: the `set` value, the `lea`, `jmp` and `call` target, the `ld`/`st` offset and the `shl`/`shr`/`sar` count.
- `c.enter` callers are unaffected: native v registers are caller-saved on each target, and slots are in ctx.

Data between code must be followed by `align 4` (`std.fi`) before AArch64 instructions.

## 8. Devices

Fiat accesses system services exclusively through the **device table** at `ctx`, an array of C-ABI function pointers. Standalone, `linux.fi` fills it with Linux syscall shims and `macos.fi` fills it with libSystem calls and Apple arm64 ABI shims. An embedded host can provide an overlay of unsaved buffers, a sandbox or a recorder.

`dev N` requires a nonnegative index whose byte offset `8 * N` fits an unsigned 64-bit value. The caller supplies a table with a callable entry at that index.

| Slot | Call | |
|---|---|---|
| 0 | `read(h, buf, n)` | bytes read, 0 at end |
| 1 | `write(h, buf, n)` | bytes written |
| 2 | `open(path, flags)` | handle. flags use Linux values: 0 read, 0x241 create/truncate/write |
| 3 | `close(h)` | |
| 4 | `exit(code)` | |
| 5 | `arg(i)` | NUL-terminated string or 0. 0 is the program |
| 6 | `mem(bytes)` | zeroed, 4096-aligned, never freed |
| 7 | `dir(path, buf, n)` | sorted names, NUL-separated. **Implemented in `src/libfiat.c`** (M6) |
| 8 | `trace(record, n)` | compact binary trace records (`TRACE_ROUND`, `TRACE_RELOC`, `TRACE_NAME`). Null = off. **Implemented in `src/exec.fi`, `src/settle.fi`, `src/libfiat.c`** (M6) |

Failure is a negative number. Slots are append-only ABI. The core treats `open` failure as a dependency too: a file that did not exist is a fact that can change.

Command line: `fiat IN OUT [ARG...]`. `arg(0)` in the language is the first ARG.

## 9. Library (`libfiat`)

`include/fiat.h` is the C ABI (**implemented in `src/libfiat.c` over `src/libfiat-{x64,a64}.fi`**, validated by `spikes/libfiat_test.c` on x86-64 and AArch64):

- The engine is one position-independent blob (`src/libfiat-{x64,a64}.fi`, zero syscalls) wrapped by `src/libfiat.c`. Standalone uses the same Lira core with the host's device and executable-format libraries.
- No shared mutable globals. All state hangs off `fiat` / `ctx` (per-call thread-local `tls_fiat`). Engines are independent, so N threads use N engines.
- Never calls `exit` after start-up: `DEV_EXIT` unwinds via `longjmp` and `fiat_build` returns diagnostic counts while preserving the last good `fiat_out`.
- All engine memory comes from `DEV_MEM` and is reclaimed at end of each build and on `fiat_free`.
- The same source with the same device answers gives the same bytes, embedded or standalone (`spikes/libfiat_test.c` builds `src/fiat-x64.fi` purely from memory and reproduces `build/fiat-x64` byte-for-byte).

## 10. Resident engine and network (unvalidated, except the memo rule in 10.1)

Motivation is the resident, query-based design of ycxx (https://ycxx.org): stay alive, record dependencies, recompute only what an edit can affect, cut off early when a recomputed value is unchanged, and stay byte-identical to a cold build.

### 10.1 Memo: incremental inside a world

Cell execution is a pure function. Key an entry by the cell's tokens, the local-name scope and its incoming `state`. Record in it:

- every name read, with its value; for k = 1 names, the **distance** from the cell's own address;
- for each rule head used, the identities of all rules then visible under that head;
- the cell's address, only if it used a position absolutely;
- every ghost read, with its value, and whether ghost registers were forgotten. A cell is keyed also by the shapes visible to it, and a shape's match makes one cell of all the statements it consumed.

The entry is valid when all of those hold now. The result stores bytes, size, names decreed (positions as distances), state, scope, errors.

Rounds always restart from nothing; only cell executions are reused. So history cannot leak into output and incremental equals cold **by construction**. Do not be tempted to start from the previous build's settled state: the ratchet would remember deleted code.

### 10.2 Units: the nodes

    use "path" as P

A unit is a world of its own with its own settle loop (**implemented in `seed/fiat0.c` and self-hosted `src/`**, with `k = 0` name exports as `P.name` preserving classes and assembled image as `bytes(P)`). Uses form an acyclic graph; `use` is recognized as a unit directive only when followed by a string literal so user rules named `use` remain valid. The **export hash** covers names, rules and, only if some user reads it, bytes. A user is stale only if an export hash it read has changed: early cutoff across units.

The first payoff is that `x64.fi` is read once per process, not once per build.

### 10.3 Pull, not push

Nothing is recomputed until asked for. Outputs, diagnostics, names and traces are queries over units. A file change only marks. Independent stale units may run in parallel on separate engines; results merge in source order.

A stage in someone else's pipeline is then a host: put texts in, pull bytes out, no files or processes needed.

### 10.4 Daemon

`fiatd` is a separate host program around the library, so that the core never learns about sockets. Unix socket at `$FIAT_SOCK`, else `.fiat/sock` beside the root, mode 0600. `fiat` becomes a thin client that falls back to in-process if there is no daemon. Both directions use one frame:

    u32 length of the rest | u32 id | u8 op or status | payload        (little-endian)

| op | payload | reply |
|---|---|---|
| 1 HELLO | u32 abi | u32 abi |
| 2 PUT | path NUL text | |
| 3 DROP | path | |
| 4 BUILD | root path | u32 diagnostics |
| 5 OUT / 6 DIAG / 7 NAMES / 8 RELOCS / 9 TRACE | | bytes |
| 10 CANCEL | u32 id | |
| 11 SHUT | | |

Status 0 is success; 1 bad request; 2 build failed (payload: diagnostics); 3 cancelled. An abi mismatch makes the client run in-process. Frames over 64 MiB are refused.

## 11. Trace: always know why

Every decision the engine makes can be seen. Modelled on ycxx's engine trace. **Implemented in `seed/fiat0.c`.**

    fiat --trace FILE ...           everything, as JSON Lines
    fiat --why 0x400389 ...         which source line and which chain of rules made this byte
    fiat --why src/lex.fi:126 ...   what this line became, and why it was re-run each round
    fiat --why lex.rem ...          each value this name took, and who reads it

**Laws**

1. Tracing observes. It never changes a byte, a diagnostic or the order of anything.
2. A trace is complete. A cell reused from the memo replays the recorded tree of the run that produced it, with current addresses. (A trace that omits reused work misleads coverage counts.)
3. A failed build still writes its trace. That is when it matters.
4. Times and memory, if ever added, go in fields named `host_*` and are excluded from comparison.
5. Readers ignore fields they do not know.

Events appear in execution order; a child follows its parent. Common fields: `id`, `parent` (0 = none), `depth`, `round`, `kind`, `at` (address), `size`, `key` (the statement after substitution), `span`, `notes` (SPEC 13).

| kind | Further fields |
|---|---|
| `cell` | `outcome` executed or reused; `why` it was executed, e.g. `lex.rem changed from -24 bytes away to -28 bytes away`; `bytes` (first 64, hex); `decrees`; `reads` (null = unknown); `absolute`; `errors` |
| `rule` | `rule` (identity), `pattern`, `span` of the definition; `rejected` (rules under this head that did not match); `arms` (each guard tried: text, value, verdict `taken`, `taken, value unknown`, `refused`, `ratcheted past`, `tuned past`); `tuning` |

The last line is `{"summary": {...}, "ok": bool, "tuning": [...]}`.

**Rule identity** is `head@hash` of pattern, guards and bodies, without locations or annotations. Moving or annotating a rule does not change it; editing it does.

**In the Lira core:** device slot 8, `trace(record, n)`; a null slot costs one test. The core emits compact binary records. JSON, `--why` and any browser belong to a host program, so the core stays small. Interactive browser, timeline and `fiat ctl trace` on a daemon: milestone M7.

## 12. Tuning: rules laid over a program

Tuning needs no language of its own. A tuning file is a file of rules, laid over a program from outside:

    fiat --with tuning.fi IN OUT

    ; tuning.fi
    rule jmp t => jmp.near t                       ; always the long form
    rule jmp t
    | ($ >= lex) & ($ < classes) => jmp.near t     ; only in this region
    end
    @for "set@bf634fc9"
    @tested "bench/42"
    rule set d:reg, v                              ; a better case; anything else falls through
    | v == 0 => xor d, d
    end

- `--with` may repeat. A source file may also apply overlays with `with "path"` (resolved relative to the containing file, like `include`). Overlay rules and shapes are visible from the first line and **outrank every rule of the program**. Later overlays outrank earlier ones, and CLI `--with` outranks source `with "path"`.
- An overlay holds only rules and shapes (`with` inside an overlay is an error; `include` may still splice rules and shapes).
- Every overlay (CLI or source) is an input: named in provenance and part of every memo key.
- `--coverage` says how often each overlay rule was applied. `@for "RULE-ID"` names the rule it was written against, and coverage reports it as stale once that rule has changed.

So that choices can be named, libraries give each encoding its own rule (`jmp.short`, `jmp.near`) and let the plain word choose.

**An overlay is code and is trusted like code.** It can be wrong: zeroing a register with `xor` is right for Lira's `set`, since Lira never carries flags between statements, and wrong for native `mov`. Shared overlays need `@proven` or `@tested`.

## 13. Annotations: what the author knows

    @says "jump; displacement counts from the next instruction"
    @from "Intel SDM vol 2A, JMP: EB cb, E9 cd"
    rule jmp t
    | ...

A line starting `@word` describes the **next** line that is not an annotation: a rule, an arm, a label, a statement. Any number may stack. **Implemented in `seed/fiat0.c`** (the self-hosted Lira core validates and skips them), except that arms' annotations do not yet appear in the trace.

**They are inert.** They never affect bytes, rule identity, memo keys or matching. Anything that must affect output is not an annotation. They appear in traces, `--why` and provenance.

Any word is allowed. These have agreed meanings:

| Annotation | Meaning |
|---|---|
| `@says "..."` | one-line meaning, for people and diagnostics |
| `@from "..."` | source of the knowledge: manual and section. **Every native encoding rule must have one** (M4 gate) |
| `@author "..."`, `@decision "D3"` | who or what decided; link to DECISIONS |
| `@needs "avx2"` | CPU feature required |
| `@clobbers r2, flags` | what is destroyed beyond the obvious |
| `@proven "..."`, `@tested "..."`, `@trusted "reason"` | evidence, strongest first |
| `@cost 3` | measured cost on a named machine, for search |
| `@unsafe "..."` | why care is needed |
| `@since 1`, `@deprecated "..."` | lifecycle |

`@from`, `@proven` and friends are claims by whoever wrote them. Tools may check them; Fiat does not.

### 13.1 Provenance

`fiat --provenance FILE` writes one deterministic JSON record per build (no timestamps, no host names):

- every input with its SHA-256, the arguments and the tuning identity;
- the output's size and SHA-256;
- for **every output byte exactly once**: offset, address, and the chain from source line through each rule, with annotations.

`fiat --provenance-note` embeds the same deterministic JSON record as a non-alloc `SHT_NOTE` section named `.note.fiat.provenance` (`Elf64_Nhdr` owner `"FIAT"`, `n_type = 1`) inside an ELF64 output without altering any `PT_LOAD` segment or virtual address. It is strictly opt-in.

`fiat --dwarf` embeds DWARF v4 `.debug_line`, `.debug_abbrev`, and `.debug_info` sections derived from settled top-level cell addresses and source locations, so `readelf --debug-dump=decodedline`, `addr2line`, and debuggers map machine addresses back to `.fi` source lines. It is strictly opt-in.

So any byte can be followed to the source line, the rule, and the page of the manual it came from. `spikes/observe.py` checks that the ranges cover the output with no gap or overlap. **Implemented in `seed/fiat0.c`.**

## 14. Disassembly: rules run backwards

**Implemented in `tools/fm/dis.c`; no decoding tables, no change to the rules.**

    build/fiatm dis lib/x64.fi IMAGE [ADDRESS [SKIP [LENGTH]]]

1. **Learn.** Assemble each rule with sample operands, flipping one operand bit at a time. Which output bits moved says where that operand lives. Encodings are nearly always linear over bits; where they are not (x86's SIB byte), the odd register is tried value by value.
2. **Solve.** Given bytes, find operands by elimination.
3. **Check.** Assemble the answer. Print it only if the bytes are identical.

Because of step 3, a printed instruction always assembles to exactly those bytes. What no rule can produce is printed as bytes. `spikes/reverse.py`: all 943 x86-64 and 912 AArch64 code bytes of the Lira tokeniser decode and reassemble identically.

Known limits: it knows only what the library knows; operands may be spelled oddly (`lsl x0, x0, -61` for `lsl x0, x0, 3`, the same bits); code and data are not told apart; a rule with two free immediates is skipped; names, labels and Lira are not recovered, though shapes run in reverse could lift native code back to Lira (**unvalidated**).

## 15. Meanings: what instructions do

A rule says which bytes a statement becomes. A **meaning** says what the statement does to the machine. The cores skip meanings, so they never change a byte. Tools read them: `tools/mcheck.py` checks them against emulators, `tools/prove.py` proves Lira lowerings from them, and `--probe` exports them (`MEANS` and `STATE` lines).

**Skipping (implemented in `seed/fiat0.c` and `src/lex.fi`).** A line whose first word is `means`, `state` or `slice`, and which is not the label `means:`, is skipped. A `means` line opens a block if it is `means` alone or its last token is `=>`. A block runs to its matching `end`, counting `if` ... `end` inside. A file that ends inside a block is an error: `means without end`.

**State.** A library declares the machine state its meanings use:

    state reg[32] zero 0            ; a register file; reg 0 reads 0 and ignores writes
    state resv : 64                 ; named scalars of a width
    slice wreg = reg[0:32] write zext   ; a register class that is part of a file

A register's class names its file, or a slice of one. A slice write is `zext` (clear the rest), `sext` or `merge` (keep the rest).

**Attaching.** A meaning follows its rule (`means STMT`, or `means` and an indented block ended by `end`), or stands alone, keyed by a pattern in rule syntax (`means PATTERN => STMT`, or `means PATTERN =>` and a block). For a statement, the rule that applies (later outranks earlier, 5) gives the meaning. If that rule has none, the latest standalone meaning whose pattern matches gives it.

**Language.** Statements: `NAME = E` (a register, a state scalar or a temporary), `FILE[E] = E` (an element of a declared file; E must fold to a constant once captures are bound, as in `xmmh[idx(d)]`), `pc = E`, `store(N, ADDR, E)`, `if E` ... `else` ... `end`, `trap "why"`. Expressions are those of 4 over 64-bit values, wrapping, with captures and names. Also:

| Term | Value |
|---|---|
| `pc`, `pc.next` | address of this statement; address after it |
| `load(N, A)` | N bytes at A, little-endian, zero-extended |
| `sext(N, E)`, `zext(N, E)` | the low N bits, extended |
| `ult`, `ule`, `lshr`, `udiv`, `urem` | unsigned forms |
| `mulh`, `mulhu`, `mulhsu` | high half of the 128-bit product |
| `udiv128`, `urem128`, `sdiv128`, `srem128` `(HI, LO, D)` | quotient or remainder of the 128-bit HI:LO by D, truncated to 64 bits (x86 `DIV`/`IDIV`; the meaning traps first when the quotient does not fit) |
| `FILE[E]` | an element of a declared file, as for writes |
| `clz`, `ctz`, `cpop`, `clmul`, `clmulh`, `clmulr` | bit counts; carry-less products |
| `fits(N, E)` | 1 if E is an N-bit signed value |
| `idx(R)` | the number of register capture R |
| `decodebitmasks(N, immr, imms)` | the AArch64 logical immediate (Arm `DecodeBitMasks`) |
| `crc32(POLY, ACC, V, N)` | ACC updated with the low N bytes of V by the reflected polynomial POLY, no inversion (Arm `CRC32*`) |
| `fadd`, `fsub`, `fmul`, `fdiv` `(W, A, B, RM)`; `fsqrt(W, A, RM)`; `fma(W, A, B, C, RM)` | IEEE 754 binary32 or binary64 (W), exactly rounded in RISC-V mode RM (0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM); a NaN result is the canonical NaN |
| `f2i(W, A, N, SIGNED, RM)`, `i2f(W, A, N, SIGNED, RM)`, `f2f(W, A, W2, RM)` | conversions; an invalid `f2i` saturates as RISC-V does |
| `feq`, `flt`, `fle`, `fmin`, `fmax` `(W, A, B)`; `fclass(W, A)`; `fisnan(W, A)` | comparisons and classes (RISC-V `fmin`/`fmax`, F 2.2) |
| `frint(W, A, RM)` | A rounded to an integral value in its own format (Arm `FRINT*`) |
| `fjcvt(64, A)` | A truncated to int32 modulo 2^32, 0 for NaN and infinity; bit 32 is 1 when exact and in range (Arm `FJCVTZS`) |
| `fissnan(W, A)` | 1 if A is a signalling NaN |
| `fprop(W, A, B)` | the NaN AArch64 returns for NaN operands (default NaN off: the first signalling, else the first quiet, quietened) |
| `fbox(32, A)`, `funbox(32, A)` | RISC-V NaN-boxing of a single in a 64-bit register |
| `fexc(OP(...))` | the RISC-V exception flags (NV 16, DZ 8, OF 4, UF 2, NX 1) that OP raises; tininess after rounding |
| `undefined` | any value |

Comparisons and `>>` are signed. A shift by 64 or more gives 0 (`>>` gives the sign). A zero divisor in `/`, `%`, `udiv`, `urem` or the 128-bit forms gives `undefined`. Statements run in order. A meaning that does not set `pc` falls through to `pc.next`. `trap` ends the meaning: what follows it does not run, and what ran before it stays. A write to the zero register is evaluated and discarded, so a load into it still touches memory.

**Checked.** A meaning is checked in the assembly direction: the statement as written is assembled, and the bytes run on an emulator from the same state. The decoder is never used to check. `tools/mcheck.py` draws inputs from edge values, Z3 models of every path and of every mutant of the meaning, and random states. It compares against Unicorn and QEMU, and it must catch the planted mistakes it carries (`--plant`).
