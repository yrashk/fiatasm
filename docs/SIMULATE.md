# Simulating Meanings in a Port (port level L5, epic #135)

A port at L5 reads a library's **meanings** ([`SPEC.md`](../SPEC.md) §15, [MEANINGS](MEANINGS.md)), runs one statement's meaning from a given machine state, and exports it to SMT-LIB2. `build/fiatm` (`tools/fm`) is the oracle: it is checked against emulators and runs Fiat's own self-build ([SIMULATOR](SIMULATOR.md)). This guide is the contract. The reference is `ports/python/fiat/{meanings,ieee754,simulate,smt}.py`; where this text is silent, the reference decides, and both follow `tools/fm/{means,ieee,vm}.c`.

    fiat-<lang> --meanings LIB[,LIB...]                                    # requests on stdin
    fiat-<lang> --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   # one SMT-LIB2 script

The gate is `tests/means_check.py PORT...` (§7): binding, simulation and SMT agree with `fiatm` on every meaning of `lib/{rv64,a64,x64}.fi` and the portable Lira meanings.

## 1. Pieces

| Piece | Python | Mirrors |
|---|---|---|
| reader, find, bind, IR text | `fiat/meanings.py` | `tools/fm/means.c` |
| IEEE 754 | `fiat/ieee754.py` | `tools/fm/ieee.c` |
| interpreter, request loop | `fiat/simulate.py` | `tools/fm/vm.c`, `mach.c` |
| SMT export | `fiat/smt.py` | – (checked by Z3 against the interpreter) |

All values are 64-bit, wrapping. Nothing depends on hash order, time or addresses.

## 2. The protocol

The library loads first. On success the port prints `READY`; on a reader error, `ERR<TAB>message`, and exits 1. Then one request per line, fields separated by tabs. Each request gets one answer line (`SMT` gets more, see below). Blank lines are ignored.

### 2.1 Requests

    IR   KIND PC STATEMENT
    RUN  KIND PC SIZE UNDEF REGS SCALARS MEM STATEMENT
    SMT  KIND PC SIZE STATEMENT

- `KIND`: `n` for a native statement, `p` for a portable Lira one (§3.3).
- `PC`: the statement's address; it is the label `$` when binding. `SIZE`: its length in bytes, so `pc.next` = PC + SIZE.
- `UNDEF`: what `undefined` reads as: a number, `stop` (reading it is a fault, as `fiatm sim --undef stop`) or `track` (§4.3).
- `REGS`: `-` or `FILE:INDEX=VALUE,...`. Registers not listed are 0.
- `SCALARS`: `-` or `NAME=VALUE,...`, each masked to the scalar's width. Scalars not listed are 0.
- `MEM`: `-` or a comma list of `zero` (the default), `fill:SEED`, and `ADDRESS:HEXBYTES` (explicit bytes, which win over the fill).
- Numbers are decimal or `0x` hex; a leading `-` negates modulo 2^64.

**Fill.** A byte never written and not listed reads as `fill(SEED, a)`, all arithmetic modulo 2^64:

    z = a + SEED * 0x9E3779B97F4A7C15
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9
    z = (z ^ (z >> 27)) * 0x94D049BB133111EB
    fill = (z ^ (z >> 31)) & 0xFF

### 2.2 Answers

    IR:   OK WHERE IR  |  NONE  |  ERR MESSAGE
    RUN:  OK NPC TRAP REGS SCALARS STORES LOADS  |  NONE  |  ERR MESSAGE  |  FAULT MESSAGE
    SMT:  OK N, then N lines of SMT-LIB2  |  NONE  |  ERR MESSAGE
    any:  BAD MESSAGE      (a malformed request; MESSAGE is free text, ports need not agree on it)

- `NONE`: no meaning applies. `ERR`: the reader, binder or the IR's compile step refused (message as `fiatm`'s). `FAULT`: the run stopped (§4.4).
- `WHERE` is `FILE:LINE` of the meaning, the file as the library path spelled it, normalized like `os.path.normpath`. `IR` is the bound IR in `fiatm serve`'s notation (§3.5).
- Values print as lowercase `0x` hex without leading zeros (`0x0`). A value with undefined bits prints `VALUE/MASK`: MASK the undefined bits, VALUE with them cleared. Only `track` gives masks.
- `NPC`: the next pc. `TRAP`: `-` or the reason of the last `trap` that ran.
- `REGS`: `-` or `FILE:INDEX=VALUE,...` for each register whose end value (or mask) differs from its start, files in declaration order, then index. `SCALARS`: the same, `NAME=VALUE`, declaration order.
- `STORES`: `-` or `N@ADDRESS=VALUE,...` in execution order, VALUE masked to its N bytes. `LOADS`: `-` or `N@ADDRESS,...` in execution order.

Example (`lib/rv64.fi`):

    RUN	n	0x1000	4	track	reg:2=5,reg:3=7	-	-	add x1, x2, x3
    OK	0x1004	-	reg:1=0xc	-	-	-

## 3. Reading, finding, binding

The reader is a flat line reader, not the L1 parser. It mirrors `tools/fm/means.c`; follow it line for line.

### 3.1 Lines

Files are read as Latin-1; `\r\n` and `\r` end a line as `\n` does. Each file is lexed in full before its lines are read. Each physical line is lexed (SPEC 2; `0x`, `0b`, decimal with `_`, `'c'`, words `[A-Za-z_.][A-Za-z0-9_.]*`, strings, the operators `=> << >> == != <= >=` and `-+*/%&|^~!<>=()[],:$@#{}?`; a comment starts at `;`). A lexing error fails the whole load (`FILE:LINE: bad character 'c'`). Empty lines are dropped. Then, in order:

- a line starting with `@` is skipped and does not detach a meaning from its rule;
- `include "F"` (two tokens): read F relative to the including file's directory, once per normalized path; detaches;
- `let NAME : CLASS = E` defines a register name, `let NAME = E` a constant, when E folds from numbers, earlier register names and constants with `- ~ !` and the binary operators (a division by zero does not fold); otherwise silently nothing; detaches;
- `state`, `slice` (not a label `state:`): SPEC 15 declarations; a malformed one fails the load. Later declarations replace earlier ones of the same name in place;
- `means` (not a label): §3.2; detaches;
- `rule HEAD ...`: a rule whose tokens run to `=>` (or the line's end, and then the rule's block is skipped to its matching `end`, counting `if` and arrowless `rule` lines as openers). The rule's pattern: the first token literal; then `NAME : CLASS` a class capture, a word a capture, a string the word it spells, anything else a literal. It attaches the next meaning;
- anything else detaches.

Nothing else is skipped: lines inside other blocks are read as top-level lines, as `fiatm` does.

### 3.2 Meanings

`means STMT` or `means` and a block attaches to the last rule (`an attached meaning must follow its rule (or write means PATTERN => ...)`; a second one: `rule WHERE already has a meaning`). `means PATTERN => STMT` or `means PATTERN =>` and a block is standalone. A block runs to `end`, with `if E` ... `else` ... `end` nested; a missing `end` is `means without end`. Statements: `trap "why"`, `store(N, A, V)`, `NAME = E`, `FILE[E] = E`. Expressions: SPEC 4 precedence (`== != < <= > >=` 1, `|` 2, `^` 3, `&` 4, `<< >>` 5, `+ -` 6, `* / %` 7, left-associative), unary `- ~ !` on an atom, calls checked against the builtins' arities (`unknown function F/N`), `undefined` without parentheses, `FILE[E]`, `$`.

### 3.3 Finding

The statement is lexed; its first token must be a word, the head. Patterns match token by token with backtracking: a literal equals the token; a class capture takes one word naming a register of that class; a plain capture takes the shortest run of tokens, balanced in `()` and `[]`, without a top-level comma, that lets the rest match (patterns longer than 32 items never match).

- **Native:** the latest rule with that head whose pattern matches decides. If it has a meaning, that is the meaning; if not, the latest matching standalone meaning, if any.
- **Portable:** the latest matching standalone meaning; else the latest matching rule that has a meaning and lives in a file whose name starts with `lira-`.

### 3.4 Binding

Binding resolves names and folds constants into a closed IR. A name reads as, in order: a temporary already assigned, a capture (the latest of that name), `pc`, `pc.next`, a scalar, a register name, a label (`$`), a constant. A capture that is one register name is that register; otherwise its tokens parse as an expression whose names are register names, labels or constants (`unknown name N in operand`). A register is `('reg', FILE, INDEX, LO, BITS, MODE)` from its class, or its class's slice (`no state for register class C ...`).

Folding (bottom up, after resolving): the zero register reads as 0; an operation on constants is computed (§4.1); `/` and `%` by a constant 0 and builtins that give undefined become `('undef',)`; `load` never folds. `idx(R)` is R's register number; `fexc(OP(...))` becomes the call `fexc.OP`. `FILE[E]` needs E to fold to an index below the file's size. An `if` with a constant condition is replaced by its arm. Assignments: `pc` writes pc; a capture must be a register; then a scalar, a register name, else a temporary. A write to the zero register becomes the temporary `.discard` (still evaluated). Finally, at the top level only, statements after an `if` that contains a trap move into both arms, and nothing after a top-level `trap` is kept.

### 3.5 IR text

The IR prints as a Python list of tuples: expressions `('k', N)`, `('reg', 'FILE', I, LO, BITS, 'MODE')`, `('st', 'NAME')`, `('tmp', 'NAME')`, `('pc',)`, `('pcn',)`, `('undef',)`, `('un', 'OP', E)`, `('bin', 'OP', A, B)`, `('call', 'F', [ARGS])`; statements `('wreg', 'FILE', I, LO, BITS, 'MODE', E)`, `('wst', 'NAME', E)`, `('wtmp', 'NAME', E)`, `('wpc', E)`, `('store', N, A, V)`, `('if', C, [THEN], [ELSE])`, `('trap', 'WHY')`. Items join with `, `. A string is quoted with `'`, or with `"` when it contains `'` but no `"`; inside, `\` and the quote character are preceded by `\`; nothing else is escaped.

## 4. Running

### 4.1 Operations

As SPEC 15: `+ - *` wrap; `/` and `%` truncate (`%` is `a - q*b`), a zero divisor gives undefined; `<<` by 64 or more gives 0; `>>` is arithmetic and shifts by at most 63; comparisons are signed and give 0 or 1. Builtins as `fm_call`: `sext(N, x)` needs 1 ≤ N ≤ 64 (`sext width N`), `zext(N, x)` N ≤ 64; `udiv`, `urem` and the 128-bit forms give undefined for a zero divisor and truncate the quotient to 64 bits; `fits(0, x)` is an error; `decodebitmasks` gives undefined for reserved encodings and an error for N above 1; `crc32` refuses more than 2^20 bytes. A builtin error is a fault `F: MESSAGE`.

### 4.2 Order

Statements run in order. An expression evaluates depth first, left to right, every argument before its operation, so loads are recorded in that order. `if` evaluates its condition and runs one arm. `trap` records its reason and execution goes on (binding has already put the trap last on its path). `store(N, A, V)` writes the low N bytes of V little-endian (bytes past the eighth are 0); `load(N, A)` reads N bytes, keeping the low 64 bits. A scalar write masks to the scalar's width. Register writes: full width replaces; a `zext` slice writes `(v & mask) << lo`; a `sext` slice writes the sign extension of its low BITS bits (LO is ignored, as `fiatm`); `merge` replaces bits LO..LO+BITS-1. A temporary read before it is written reads 0. Without a `pc` write the next pc is PC + SIZE.

Before running, the IR is checked as `fiatm`'s `MK` compiles it: an unknown file, index, scalar or node is `ERR cannot compile ? (unknown register or state)`.

### 4.3 Undefined bits (`track`)

Every value is a pair (v, u): u marks undefined bits, and v & u = 0. Inputs and constants have u = 0; `undefined` and every undefined result is (0, all ones). With no undefined operand an operation is exact. Otherwise:

| Operation | Undefined bits of the result |
|---|---|
| `~x` | u |
| `-x`, `+`, `-`, `*` | every bit from the lowest undefined bit of the operands up |
| `&` | bits undefined in either operand, minus bits known 0 in either |
| `\|` | bits undefined in either operand, minus bits known 1 in either |
| `^` | bits undefined in either |
| `<<`, `>>`, `lshr` by a defined count | the mask shifted the same way (`>>` arithmetically) |
| `sext(N, x)`, `zext(N, x)`, N defined | the mask extended the same way |
| `!x` | 0 if x has a known 1 bit, else bit 0 |
| comparisons, `ult`, `ule`, `fits`, `feq`, `flt`, `fle`, `fisnan`, `fissnan` | bit 0 |
| anything else | all bits |

Register and scalar writes, stores and loads carry the mask along (memory keeps a mask per byte). An `if` whose condition has no known 1 bit but some undefined bit is the fault `an undefined condition was used`; a load or store whose width or address has an undefined bit is `an undefined address was used`.

The rule is sound, not exact: a bit it calls defined has the same value for every choice of the undefined bits. The checker verifies that with Z3 (§7).

### 4.4 Faults

`stop` faults with `an undefined value was used` where `fiatm` does: when an undefined value is produced (`undefined`, a zero divisor, an undefined builtin result). Builtin errors and §4.3's faults end the run as well. A fault answers `FAULT MESSAGE` and nothing else.

## 5. IEEE 754

Exact binary32 and binary64, never the host FPU, as `tools/fm/ieee.c`; flags are RISC-V's (NV 16, DZ 8, OF 4, UF 2, NX 1); tininess is detected after rounding; a NaN result is the canonical NaN. Operands are masked to the format's width, except where noted. The details a port must copy:

- Rounding: compute the exact result (sum, product, quotient, square root, conversion) and round once in mode RM (0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM). Another RM is an error (`ieee: rounding mode N`) only when the result is inexact.
- An exact zero sum is +0, or -0 when both operands are zeros of that sign or RM is RDN.
- `fsqrt` of +infinity or of a zero, `frint` of an infinity or a zero, return the operand unmasked; `frint` of a NaN returns it with the quiet bit set, unmasked. `fmin`/`fmax` return the chosen operand unmasked.
- `fma`: an infinity times a zero raises NV even when the addend is a quiet NaN.
- `f2i(W, A, N, SIGNED, RM)`: NaN gives the largest value, infinities and out-of-range values saturate (NV); the result is masked to N bits. `i2f(W, V, N, SIGNED, RM)` reads the low N bits of V.
- `f2f(TO, FROM, A, RM)`: the target format first, then the source.
- `fjcvt(64, A)`: the integer truncated modulo 2^32, bit 32 set when exact and in int32 range (not for -0 or a negative value truncated to 0); NaN and infinity give 0 and NV.
- `fprop`: the first signalling NaN quietened, else the first quiet NaN, else the canonical NaN.

Formats other than 32 and 64 are errors (`ieee: F: format N`).

## 6. SMT export

`SMT` prints a self-contained SMT-LIB2 script for the bound meaning at PC with SIZE. It has no `check-sat`: callers add their own assertions.

    ; fiat meaning: STATEMENT
    ; where WHERE
    ; pc 0xPC size SIZE
    ; trap K WHY                 (one line per trap reason, numbered from 1 in order of appearance)
    (set-logic QF_ABV)           (QF_ABVFP when a floating-point builtin is used)
    (declare-const in.r.reg.2 (_ BitVec 64))
    (define-fun t.1 () (_ BitVec 64) (bvadd in.r.reg.2 in.r.reg.3))
    ...
    (define-fun out.pc () (_ BitVec 64) ...)
    (define-fun out.trap () (_ BitVec 64) ...)
    (define-fun out.r.reg.1 () (_ BitVec 64) t.1)

- **Inputs**, declared when first read: `in.r.FILE.I` (a register), `in.s.NAME` (a scalar), `in.mem` (an `(Array (_ BitVec 64) (_ BitVec 8))`). Every `undefined` read or undefined result declares a fresh `undef.N`.
- **Outputs**: `out.pc`; `out.trap` (0 or the trap number); `out.r.FILE.I` and `out.s.NAME` for every register and scalar written on some path (files, then indices; scalars in declaration order); `out.mem` if any path stores.
- **Terms.** Every compound term gets a name `t.N` (`define-fun`), numbered in the order it is built; the same sort and text reuse the earlier name. Constants print as `#x` with 16 hex digits (narrower bit-vectors as their width). Operations whose operands are all constants fold with §4's operations; a constant undefined result is a fresh `undef.N`.
- **Control.** `if` with a non-constant condition runs both arms on copies of the state and merges them with `ite`, field by field in the order pc, trap, registers (file, index), scalars (declaration order), temporaries (by name), memory.
- **Integers.** `bvadd`, `bvshl`, `bvashr`, ... as SPEC 15 defines them (SMT-LIB's shifts already give 0 or the sign past 63); `/`, `%`, `udiv`, `urem` and the 128-bit forms are `ite` on a zero divisor between a fresh `undef.N` and `bvsdiv`/`bvsrem`/`bvudiv`/`bvurem`; `mulh*` extend to 128 bits; `clz`, `ctz` are `ite` chains, `cpop` a sum, `clmul*` and `crc32` unrolled. `sext`/`zext` with a register width shift left and back; `decodebitmasks` is a case per element size. Load and store widths, `crc32`'s byte count, `fits`' width and the floating-point formats and integer widths must be constants (otherwise `ERR SMT: ...`).
- **Faults.** An operation on which the interpreter faults (a bad width, a reserved or unknown format, `ieee` errors) exports as a fresh `undef.N`: the export says nothing about runs that fault, and the checker skips them.
- **Floating point** uses the FloatingPoint theory: an operand is `((_ to_fp E P) BITS)` of its low W bits; a result is `ite` of `fp.isNaN` between the canonical NaN and `fp.to_ieee_bv` (a Z3 extension). A dynamic RM becomes an `ite` over `RNE RTZ RTN RTP`, else `RNA`. Flags:
  - NV: a signalling NaN operand, or a NaN result from non-NaN operands (and `fma`'s infinity times zero); comparisons as §5;
  - DZ: a zero divisor of a finite nonzero dividend;
  - NX: the result is not NaN and the operation rounded `RTN` and `RTP` differ;
  - OF and UF: the operation is repeated in a format with the same precision and an exponent two bits wider than the operands' and the result's, which is rounding with an unbounded exponent; OF when its magnitude exceeds the largest finite value, UF (not with OF) when it is below the smallest normal and NX holds;
  - conversions use `fp.roundToIntegral`, `fp.to_sbv`/`fp.to_ubv` and `to_fp`/`to_fp_unsigned`; `fclass`, `fprop`, `fbox`, `funbox`, `fisnan` and `fissnan` are bit-vector terms; `fjcvt` is bit-vector arithmetic on the fields.

A port's export must be byte-identical to the reference's; the checker compares it semantically with the port's own interpreter.

## 7. The checker

    python3 tests/means_check.py PORT...                   # a seeded sample, for make portcheck
    python3 tests/means_check.py --full PORT...            # every meaning
    python3 tests/means_check.py --only x64 --rule imul PORT

For each library set (`rv64`, `a64`, `x64`, and `lira-{rv64,a64,x64}` with `lib/lira-means.fi`, portable), every rule with a meaning in the ISA's own files (and `lib/gen`), or every portable meaning, gives statements: operands drawn as `tools/mcheck.py` draws them (class captures from the class's registers; numbers from edge values, `$ + K`, small and random values). Each statement runs from five edge states (every register one of 0, 1, all ones, 2^63, 2^63 - 1) and random ones (`mcheck`'s integer and floating-point edge values, scratch addresses, random bits; `frm`, `fflags`, `mxcsr` chosen to be mostly valid), memory from `fill:SEED`. Everything comes from `--seed`, never the time. The `fixture` set (`tests/means/fixture.fi` with `lib/lira-rv64.fi`) is always checked whole, with SMT on every state: it holds meanings a sample can miss, such as two arms storing the same byte and an arithmetic shift of all ones. Loads `fiatm` asks for are answered with bytes the same run stored first, else the fill.

- **Bind:** the port's `IR` equals `fiatm serve`'s `B`, including `NONE` and error messages.
- **Simulate:** `RUN` with undefined read as 0 and as all ones equals `fiatm`'s `MK`/`MX` exactly. `RUN ... track` agrees with both on every bit it calls defined.
- **SMT:** with Z3, the export with its inputs fixed to the state and memory to the fill must have no model whose end state (pc, trap, every register and scalar, every byte stored and no other byte changed) differs from the port's `track` run on a defined bit, with every `undef.N` free; and none differing from its run with undefined as 0 when every `undef.N` is 0. Both must be unsat.

A planted mistake must be caught before the gate is trusted: a `mulhsu` sign, a merged `if` that drops a store both arms made, `RDN` and `RUP` swapped, `bvashr` written `bvlshr`, `RTN` and `RTP` swapped in the export's rounding-mode table (swapped in the NX test they change nothing). After editing a Python file to plant a mistake, remove `__pycache__`: an edit of the same size in the same second leaves a stale `.pyc` ([LESSONS](LESSONS.md)).

## 8. Adding L5 to a port

1. Mirror `fiat/meanings.py` (it mirrors `means.c`): the lexer, the reader, `find`, `bind`, the IR text. Check with `IR` requests only: `--no-smt` and compare.
2. Mirror `fiat/ieee754.py` with exact integers (a 128-bit type or bignums; the reference uses Python integers). Port its edge cases literally, garbage bits included.
3. The interpreter and the request loop (`fiat/simulate.py`), then `track`.
4. The SMT export (`fiat/smt.py`), term for term, so the text is byte-identical. Python evaluates arguments left to right and names terms as it goes; where the order is unspecified (C, C++), build each term in its own statement.
5. `python3 tests/means_check.py --full ports/<lang>/fiat-<lang>`, then plant a break and see it caught.
