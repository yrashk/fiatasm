# Rule database (port level L3, issue #142)

A rule database is a library's model (`docs/MODEL.md`) plus the **forms** learned from its rules: for each way a rule encodes, the bytes of a base statement and, per operand, which output bits move when one operand bit flips. Generators turn it into host code (register enums, typed constructors, encoders) that needs no engine at run time. Every port writes the same database for the same library.

    ports/<lang>/fiat-<lang> --rule-db LIB.fi OUT

**Status:** draft 1, in all five ports (reference `ports/python/fiat/ruledb.py`); `make portcheck` checks them on `tests/ruledb/mini.fi`.

## Learning

Everything is decided by assembling statements, so the database knows only what the engine does, and is checked against it.

1. **Library.** LIB.fi is loaded and run alone. Its **registers** are the names whose final value is a number (not an address) with a class, however decreed (usually `let NAME : CLASS = N`); each class lists them by value, then by name (bytewise). Where names share a value, the first in that order stands for it in statements, so aliases never appear in `regs`. Its rules are those the engine holds after the run, in model order. A rule is learned when every capture has no class (a number operand) or a class with registers (a register operand) and none is a gap (`x...`).
2. **Probe.** A probe is one build: LIB.fi's text with two lines appended, `org AT` and a statement. It succeeds when the build has no diagnostics and nothing fails while parsing. Its answer is the bytes the statement wrote and its **path**: the frames of its expansion tree (`docs/QUERY.md`) in preorder, each `RULE-ID ARM` or `shape SHAPE-ID`. Probes never share a build, so no probe sees another's ghosts or errors; ports may run them in any order or in parallel.
3. **Statement text.** The rule's pattern with its tokens joined by one space: the head and literal words by name, other literals as the model prints them, a register operand by name, a number operand as `0xHEX` or `-0xHEX` (2^63 as `0x8000000000000000`). `AT` is 0x10000.
4. **Generation 0.** For each learned rule in order: register operands take the lowest register of their class; number operands take 0, else 1, 2, 4, 8 (the first that succeeds with this rule at the root of the path). That probe is the rule's first form.
5. **Steps of a form.** With operands at the form's base values (each change below alters one operand):
   1. the base at AT 0x11000: different bytes or path mark the form **pc** (pc-relative; it takes no further steps, but the probes of this step still seed forms);
   2. each other register of each register operand;
   3. for each number operand, windows of 8 bits from bit 0: the base with bit b flipped, and the value -(1 << b). Bit windows go on while a window keeps the form's path or none has yet; negative windows go on while all of a window does. Neither passes bit 63.
6. **Keeping.** A probe *keeps the path* when it succeeds with the form's path and byte count. A probe that succeeds with the same rule at the root but another path seeds a form of the next generation. Seeds are taken in the order (parent form, probe), the first seed of each new path wins, and at most 32 forms are kept per rule. Forms are numbered per rule in the order they are found.
7. **Fitting.** For a register operand, the column of bit i is the change made by the first register (in class order) that kept the path and whose value differs from the base's in bit i alone; the form's registers are those whose bytes equal the base XOR the columns of the bits where they differ. For a number operand, the column of bit b is the change its flip made. Its negative range: with `sign` = the bytes for -1 XOR the prediction for its learned bits, the last -(1 << b), b counting up from 0, before the first that was not probed, did not keep the path or whose bytes are not its prediction XOR `sign`.
8. **Check.** One probe with every register operand at its register differing from the base in the most bits (the lowest such) and every number operand with all learned bits flipped. If the bytes or path differ from the prediction, the form is **not linear**: its columns are kept but encode nothing.

## Encoding with a form

For operand values that take the form's path: bytes = base bytes XOR the columns of the bits in which each operand differs from its base. A register must be in `regs`. A number v is encoded by its 64-bit difference from the base when that differs only in learned bits, whatever v's sign. Otherwise a negative v needs `neg` with v ≥ neg, and adds `sign`: bytes = base XOR columns((v XOR base) masked to learned bits) XOR sign. A generator tries a rule's forms in order and falls back to the engine when none applies, and always for **pc** forms.

## Format

`fiat-ruledb 1`, the model dump of LIB.fi (from `fiat-model 2` on), the register classes in bytewise name order (`class NAME`, then `  reg NUM NAME` per register in class order), then `forms`, one record per form ordered by rule (model order) and number, then `end`. Hex bytes are lowercase without spaces, `-` when empty.

    form RULE-ID K
      path RULE-ID ARM / RULE-ID ARM / ...
      bytes HEX
      pc                                  (a pc form ends here)
      op NAME CLASS base REG              (a register operand)
        regs REG ...
        col BIT HEX
      op NAME num base NUM                (a number operand)
        col BIT HEX
        neg NUM sign HEX                  (when negative values encode)
      linear 0|1

## Open

- pc-relative forms (branches, `[rip + t]`): learn columns of the offset from the statement's address.
- A faster learner: about 95% of a probe is loading the library again. Parse it once and copy the parsed state per probe.
- Gate: generated encoders re-encode samples of every linear form identically to the engine, and every port writes the same database.
