# Rule database (port level L3, issue #142)

A rule database is a library's model (`docs/MODEL.md`) plus the **forms** learned from its rules: for each way a rule encodes, the bytes of a base statement and, per operand, which output bits move when one operand bit flips. Generators turn it into host code (register enums, typed constructors, encoders) that needs no engine at run time. Every port writes the same database for the same library.

    ports/<lang>/fiat-<lang> --rule-db LIB.fi OUT

**Status:** format 2 (relative operands), in all five ports (reference `ports/python/fiat/ruledb.py`); `make portcheck` checks them on `tests/ruledb/mini.fi`. The Python reference learns that fixture only; ISA databases come from the C port (`make encodercheck`), which `ruledb_check --lib --db` checks against the engine. Relative forms found and linear: rv64 15 / 13, a64 36 / 34, x64 41 / 41; no plain pc form is left in the three libraries (`adrp` and forms of the branch helpers `rv.bcc` and `a.bcc` stay relative but not linear).

For repeated encoder checks, `make port-db ARCH=rv64` prints `build/ruledb/rv64.db`. The C port learns the database once. `make encodercheck` uses the same cache for x64, a64 and rv64. A change to the C executable, cache helper or library sources, or a checksum mismatch, forces a rebuild. To test the learner itself, invoke the port directly as above.

## Learning

Everything is decided by assembling statements, so the database knows only what the engine does, and is checked against it.

1. **Library.** LIB.fi is loaded and run alone. Its **registers** are the names whose final value is a number (not an address) with a class, however decreed (usually `let NAME : CLASS = N`); each class lists them by value, then by name (bytewise). Where names share a value, the first in that order stands for it in statements, so aliases never appear in `regs`. Its rules are those the engine holds after the run, in model order. A rule is learned when every capture has no class (a number operand) or a class with registers (a register operand) and none is a gap (`x...`).
2. **Probe.** A probe is one build: LIB.fi's text with two lines appended, `org AT` and a statement. It succeeds when the build has no diagnostics and nothing fails while parsing. Its answer is the bytes the statement wrote and its **path**: the frames of its expansion tree (`docs/QUERY.md`) in preorder, each `RULE-ID ARM` or `shape SHAPE-ID`. Probes never share a build, so no probe sees another's ghosts or errors; ports may run them in any order or in parallel.
3. **Statement text.** The rule's pattern with its tokens joined by one space: the head and literal words by name, other literals as the model prints them, a register operand by name, a number operand as `0xHEX` or `-0xHEX` (2^63 as `0x8000000000000000`). `AT` is 0x10000, `AT2` 0x11000, `AT3` 0x12344 (not page aligned).
4. **Generation 0.** For each learned rule in order: register operands take the lowest register of their class; number operands take 0, else 1, 2, 4, 8 (the first that succeeds with this rule at the root of the path). That probe is the rule's first form.
5. **Steps of a form.** With operands at the form's base values (each change below alters one operand):
   1. the base at AT2: different bytes or path mark the form **pc**; and per number operand, in order, the base with that operand plus (AT2 − AT) at AT2 (a **moved base**);
   2. each other register of each register operand;
   3. for each number operand, windows of 8 bits from bit 0: the base with bit b flipped, and the value -(1 << b). Bit windows go on while a window keeps the form's path or none has yet; negative windows go on while every probe of a window at or above the lowest bit that has kept the path (bit 0 while none has) does. Neither passes bit 63.

   The first round holds probes 1, 2 and the first windows. A pc form ends after it (its probes still seed forms) unless a moved base succeeded with the base's bytes and path; then it is **relative** (below).
6. **Keeping.** A probe *keeps the path* when it succeeds with the form's path and byte count. A probe that succeeds with the same rule at the root but another path seeds a form of the next generation. Seeds are taken in the order (parent form, probe), the first seed of each new path wins, and at most 32 forms are kept per rule. Forms are numbered per rule in the order they are found.
7. **Fitting.** For a register operand, the column of bit i is the change made by the first register (in class order) that kept the path and whose value differs from the base's in bit i alone; the form's registers are those whose bytes equal the base XOR the columns of the bits where they differ. For a number operand, the column of bit b is the change its flip made. Its **gaps** are the bits below its highest learned bit that it did not learn, and L its lowest learned bit (0 with none). Its negative range: with `sign` = the bytes for -(1 << L) XOR the prediction for its learned bits, the last -(1 << b), b counting up from L, before the first that was not probed, did not keep the path, differs from the base in a gap, or whose bytes are not its prediction XOR `sign`. (L > 0 is a scaled field, such as a branch offset in words.)
8. **Check.** One probe with every register operand at its register differing from the base in the most bits (the lowest such) and every number operand with all learned bits flipped; repeat with the same offsets at AT3 for relative forms, or the same operands at `~AT` for other forms. Complementing AT changes every address bit, including the low bits shared by AT and AT2. If two columns change the same output bit, the check cannot distinguish XOR from some nonlinear operations. Such forms fall back to the engine, including genuine XORs with shared bits. If columns overlap or the bytes or path differ from the prediction, the form is **not linear**: its columns are kept but encode nothing.

## Relative operands

A branch, a call, an x86-64 `[rip + t]`, an AArch64 `adr` or a RISC-V `jal` encodes its target's distance from the statement, so its bytes depend on where it sits. A pc form's operand is **relative** when its moved base (step 1) gave the base's bytes and path: shifting the statement and the operand together changes nothing. The first such operand, in pattern order, is the form's relative operand; a form with none, which reads `$` some other way, stays plain **pc** and encodes nothing.

A relative operand with value v, in a statement at address A, is learned over its **offset** o = v − (A + K), where K, the **bias**, is the first that gives a linear form of: 0 (counting from the statement's start), the form's byte count nb (from its end, as x86-64 counts), then 1 … nb − 1 by their lowest set bit, highest first (4 2 6 1 3 5 7 for nb = 8: a jump after a 4-byte skip counts from $ + 4). Learning starts again, all operands from scratch:
1. **Base.** With K = 0, one probe: the base with the operand at AT + K (offset 0). If it keeps the form's path and byte count, it becomes the base and its bytes the form's bytes; else the base stays as found and its offset is base − (AT + K).
2. **Steps and fitting** as above (steps 2–3 at AT, the relative operand's flips and negatives taken over its offset: value AT + K + o), then the check at AT and AT3.
3. **Bias.** While the check fails, learning starts again with the next bias. The form records the last learning.

AT3 is not page aligned, so a rule that reads pages of `$` and of the target (AArch64 `adrp`) is relative at AT and AT2 but fails the check: it is recorded relative, not linear. Probes at AT2 (the pc probe and moved bases) and the AT3 check never seed forms; all others do.

Encoding at address A: o = v − (A + K) as a 64-bit value, then as a number (below) with o for v.

## Encoding with a form

For operand values that take the form's path: bytes = base bytes XOR the columns of the bits in which each operand differs from its base. A register must be in `regs`. A number v is encoded by its 64-bit difference from the base when that differs only in learned bits, whatever v's sign. Otherwise a negative v needs `neg` with v ≥ neg and the base's bits in its gaps, and adds `sign`: bytes = base XOR columns((v XOR base) masked to learned bits) XOR sign. A relative operand is encoded by its offset (above). A generator tries a rule's forms in order and falls back to the engine when none applies, and always for plain **pc** forms.

## Format

`fiat-ruledb 2`, the model dump of LIB.fi (from `fiat-model 2` on), the register classes in bytewise name order (`class NAME`, then `  reg NUM NAME` per register in class order), then `forms`, one record per form ordered by rule (model order) and number, then `end`. Hex bytes are lowercase without spaces, `-` when empty.

    form RULE-ID K
      path RULE-ID ARM / RULE-ID ARM / ...
      bytes HEX
      pc                                  (a plain pc form ends here)
      op NAME CLASS base REG              (a register operand)
        regs REG ...
        col BIT HEX
      op NAME num base NUM                (a number operand)
        col BIT HEX
        neg NUM sign HEX                  (when negative values encode)
      op NAME num rel K base NUM          (a relative operand: bias K in decimal, base offset NUM,
        col BIT HEX                        columns, neg and sign over the offset)
        neg NUM sign HEX
      linear 0|1

Format 2 (#142) adds `rel K` and the negative range from the lowest learned bit; a form with a relative operand has no `pc` line. Readers refuse other versions.

## Open

- A form whose path excludes offsets near 0 (a long arm after a short one: x86-64 `jmp` near, a far branch) keeps the base it was found with, usually a negative offset, and so encodes offsets of that sign only. Encoding the other sign needs a range like `neg` for positive values.
- The bias lies in 0 … nb; a rule counting from beyond its end (AArch32's PC + 8 for a 4-byte form) learns nothing. A form that is not linear under any bias costs nb + 1 learnings.
- A faster learner: about 95% of a probe is loading the library again. Parse it once and copy the parsed state per probe.
- Gate: generated encoders re-encode samples of every linear form identically to the engine, and every port writes the same database.
