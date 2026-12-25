# Encoders generated from a rule database (port level L4, issue #142)

A generator turns a rule database (`docs/RULEDB.md`) into plain source in a host language: register classes and one encoding function per rule. The code needs no engine and no library at run time; it encodes what the rule's linear forms cover, exactly as the engine does, and says so when they do not.

    ports/<lang>/fiat-<lang> --emit-encoder DB OUT

**Status:** all six ports: Python (the reference, `ports/python/fiat/encoder.py`), C (C99), C++ (C++20 header), Rust, TS and Lean 4. Each port's `fiat-<lang>-encrun` compiles or loads the generated file under its strictest warnings. See [Assembling from C, C++, Rust, Python, TypeScript and Lean](HOST_API.md) for complete examples using generated register types, block builders and higher-level instructions in all six languages.

## What is generated

- **Classes.** Each register class of the database, its registers by name and value, in the database's order: a dict in Python, an enum (or constants) where the language has one.
- **One function per rule** that has a form that is linear and not plain pc. Its parameters are the rule's operands in pattern order: a register (by name, or by value in the class), or a 64-bit number. A rule with a linear relative form (docs/RULEDB.md, "Relative operands") takes first the statement's address, a 64-bit number named `at` (`at_` in Lean 4, where `at` is a keyword); an operand that would be named `at` is then `at_`. Its forms without a relative operand ignore `at`. It returns the bytes, or none when no form covers the operands; the caller then assembles with the engine. Its doc comment is the rule's pattern, identity and place.
- **`BY_ID`**: rule identity to function, for tools that find rules with `--query` or in the model, and the set of rules whose function takes `at` (`TAKES_AT` in Python; the other ports' entries by identity take the address always and drop it where unused).

### Generated API by language

| Language | Register type | Rule function return | Refusal reason | Lookup by rule id |
|---|---|---|---|---|
| Python | `CLASSES['<cls>']` (names or ints) | `bytes \| None` | `why(rule_id, *args)` | `BY_ID`, `TAKES_AT` |
| TypeScript | `CLASS_<cls>` const + union type | `Uint8Array \| null` | `why(id, at, args)` | `BY_ID`, `TAKES_AT` |
| Rust | `pub enum <Cls>` (`#[repr(i64)]`) | `Option<Vec<u8>>` | `why(id, at, args)` | `BY_ID` |
| C++20 | `fiat_encoder::regs::<cls>` (`enum class`) | `std::optional<bytes>` | `fiat_encoder::why(id, at, args)` | `by_id`, `find_rule(id)` |
| C99 | `enum <cls>` (`<cls>_<reg>`) | byte count or `-1` into `out` (`_fiat_max_bytes`) | `_fiat_why_<fn>(..., out, &why)` | `_fiat_encode`, `_fiat_encode_why` |
| Lean 4 | `inductive <Cls>` (`fromName`, `fromValue`, `fromArg`, `name`, `value`) | `Option ByteArray` | `why id at_ args` | `byId`, `takesAt` |

**Names.** A function is named by the rule's head and one word per operand (its class, or `n` for a number), joined by `_`, every character outside `[A-Za-z0-9_]` written `_`, a leading digit or a keyword of the language prefixed or suffixed with `_`. A name seen before gets `_2`, `_3`, ... in rule order, the first suffix still free. Each function also disambiguates its parameter names after sanitizing them, in operand order. Names are per language: a keyword, a standard library name the language forbids redefining, or a name the generated code itself uses (`BY_ID`, `CLASSES`, `why` in Python, ...) gets `_`; register aliases get no function of their own. Generated code's own names begin with `_fiat_`.

**Edge shapes** every generator must survive under strict lints: a column with no output bits, a number that learned all 64 bits (no condition at all), a number with no learned bits (a parameter never read), forms longer than 8 bytes, and fields crossing a 64-bit word.

**Encoding** (docs/RULEDB.md, "Encoding with a form"). Forms are tried in database order. A form takes the operands when every register is in its `regs` and every number either differs from its base only in learned bits (as 64-bit values) or is negative, at least its `neg` and equal to its base in its gaps (the unlearned bits below its highest learned bit). A relative operand is its offset `v - at - K` (64-bit, wrapping) in all of this. The bytes are the form's base bytes XOR the columns of the operand bits that differ from the base, XOR `sign` for a number in its negative range.

**Nested calls.** The path records the helper and arm, but omits the argument bindings. The generator skips a form if any helper has multiple arms, a guard, an assertion or an `if`, or if its body is unavailable. Callers use the engine when no eligible form remains. Unconditional helpers can still be inlined.

**Carried conditions.** Learning sees conditions only through the bits it flips, so a condition such as `v != 0x55` that every single bit and the all-ones value pass is invisible to it. The generator carries the conditions it can read straight from the model section into the form, checked after the form's register and number conditions hold, in this order:

1. for each arm before the form's arm (the first `RULE-ID ARM` of its `path`), in order, that its guard is zero;
2. that the form's arm's guard is nonzero;
3. that each `assert E` / `assert E, "why"` statement of that arm's body is nonzero, in order, up to the body's first `let` or `if`.

Only an expression whose tokens are all numbers, the form's operands, `$` when the function takes `at` (it is `at`: the conditions carried are the root rule's, whose `$` is the statement's address), the operators of SPEC 4 (`== != < <= > >= | ^ & << >> + - * / %`, unary `- ~ !`), parentheses and `fits ( E , E )` is carried; any other is left to learning, as is a number literal outside signed 64 bits (the model never writes one). C ports must evaluate an operator's left operand first when both can err, so the first error is the reference's. An operand is its value (a register's value in its class). Evaluation follows SPEC 4 exactly: 64-bit two's complement that wraps, signed comparisons giving 0 or 1, `>>` arithmetic, `/` and `%` truncating toward zero with `x / -1` wrapping, and `fits` as there. A shift count outside 0..63 or a zero divisor is an error, as in the engine. A carried condition that fails or errors makes the form refuse, and the next form is tried. Refusing more than the learned bits would is always safe: the caller falls back to the engine.

**Reasons.** An encoder also says why it refused. The reason comes from the first form, in order, whose register and number conditions hold, and is that form's first failing condition:
- the `why` of a failing assert;
- `shift out of range` or `division by zero` for a condition whose evaluation errs;
- otherwise `condition fails: E`. E is the condition's model tokens, and an earlier arm's guard is written `! ( E )`.

An empty why counts as no reason, so the next form's reason is used. With no such form, the reason is `no form takes the operands`. The language decides how the reason is exposed. In Python it is `why(rule_id, *args)`, which gives the reason, or None when the encoder gives bytes.

**Tight code.** Columns that are one output bit each, with operand bits and output bits both counting up by one, form a field and are emitted as one shift and mask (`((d >> 3) & 0x1) << 2`). Other columns stay one test and XOR per bit. The bytes are the same either way.

## Check

`tests/encoder_check.py PORT...` (in `make portcheck`, on `tests/ruledb/mini.fi`): each PORT generates its encoder and runs it with `PORT-encrun GENERATED` (requests `RULE-ID<TAB>@ADDR<TAB>ARG...` on stdin: the statement’s address in signed 64-bit decimal, then a register by name, a number in decimal; the address is passed to functions that take `at` and dropped for the others; answers lowercase hex, `-` TAB reason for none (the reason's bytes outside printable ASCII and `\` written as `\xHH` and `\\`), `?` for a rule without a function). Requests are samples of every linear form, per number operand its edges (every learned bit flipped, its `neg`), per number operand the constants of its rule's carried conditions and their neighbours (each number literal, and each run of literals and operators without parentheses folded, and ±1 of each; for a relative operand also as offsets from the address), and per form operands just outside it (a register it does not take, a number one bit too wide, one step of its lowest bit below its `neg`). A form with a relative operand is sampled at AT, AT2, AT3 and random word addresses, with its edges at four of them. An answer must be the bytes `fiat0` assembles for the statement alone after the library at the request's address (`org`); `-` is also right outside every form, and is the only right answer when `fiat0` refuses the statement. A reason must be `no form takes the operands`, an evaluation error, start with `condition fails: `, or be one of the rule's assert whys that `fiat0` itself reports (`assert failed: why`), and every port must give the same answer, reason included.

`make encodercheck` runs it on `lib/{x64,a64,rv64}.fi` with databases from the C port: 5777, 4221 and 2222 answers per port, all right in all six ports.

## Open

- Plain pc forms and forms that are not linear fall back to the engine, as do relative offsets of the sign a form did not learn (docs/RULEDB.md, "Open").
- Decoders from the same tables (the disassembler, `tools/fm/dis.c`, already decodes this way).
