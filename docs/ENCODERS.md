# Encoders generated from a rule database (port level L4, issue #142)

A generator turns a rule database (`docs/RULEDB.md`) into plain source in a host language: register classes and one encoding function per rule. The code needs no engine and no library at run time; it encodes what the rule's linear forms cover, exactly as the engine does, and says so when they do not.

    ports/<lang>/fiat-<lang> --emit-encoder DB OUT

**Status:** all five ports: Python (the reference, `ports/python/fiat/encoder.py`), C (C99), C++ (C++20 header), Rust and TS. Each port's `fiat-<lang>-encrun` compiles or loads the generated file under its strictest warnings.

## What is generated

- **Classes.** Each register class of the database, its registers by name and value, in the database's order: a dict in Python, an enum (or constants) where the language has one.
- **One function per rule** that has a form that is linear and not pc. Its parameters are the rule's operands in pattern order: a register (by name, or by value in the class), or a 64-bit number. It returns the bytes, or none when no form covers the operands; the caller then assembles with the engine. Its doc comment is the rule's pattern, identity and place.
- **`BY_ID`**: rule identity to function, for tools that find rules with `--query` or in the model.

**Names.** A function is named by the rule's head and one word per operand (its class, or `n` for a number), joined by `_`, every character outside `[A-Za-z0-9_]` written `_`, a leading digit or a keyword of the language prefixed or suffixed with `_`. A name seen before gets `_2`, `_3`, ... in rule order, the first suffix still free. Names are per language: a keyword, a standard library name the language forbids redefining, or a name the generated code itself uses (`BY_ID`, `CLASSES`, ...) gets `_`; register aliases get no function of their own. Generated code's own names begin with `_fiat_`.

**Edge shapes** every generator must survive under strict lints: a column with no output bits, a number that learned all 64 bits (no condition at all), a number with no learned bits (a parameter never read), forms longer than 8 bytes, and fields crossing a 64-bit word.

**Encoding** (docs/RULEDB.md, "Encoding with a form"). Forms are tried in database order. A form takes the operands when every register is in its `regs` and every number either differs from its base only in learned bits (as 64-bit values) or is negative and at least its `neg`. The bytes are the form's base bytes XOR the columns of the operand bits that differ from the base, XOR `sign` for a number in its negative range.

**Tight code.** Columns that are one output bit each, with operand bits and output bits both counting up by one, form a field and are emitted as one shift and mask (`((d >> 3) & 0x1) << 2`). Other columns stay one test and XOR per bit. The bytes are the same either way.

## Check

`tests/encoder_check.py PORT...` (in `make portcheck`, on `tests/ruledb/mini.fi`): each PORT generates its encoder and runs it with `PORT-encrun GENERATED` (requests `RULE-ID<TAB>ARG...` on stdin, a register by name, a number in decimal; answers lowercase hex, `-` for none, `?` for a rule without a function). Requests are samples of every linear form, per number operand its edges (every learned bit flipped, its `neg`), and per form operands just outside it (a register it does not take, a number one bit too wide). An answer must be the bytes `fiat0` assembles for the statement alone after the library; `-` is also right outside every form, and is the only right answer when `fiat0` refuses the statement.

`make encodercheck` runs it on `lib/{x64,a64,rv64}.fi` with databases from the C port: 1459, 4773 and 2976 answers per port, all right in all five ports.

## Open

- pc-relative forms (branches, `[rip + t]`) and forms that are not linear fall back to the engine.
- Decoders from the same tables (the disassembler, `tools/fm/dis.c`, already decodes this way).
