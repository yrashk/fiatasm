# The canonical model dump

What an engine parsed, as text that every engine port writes the same way. It is the port contract at level L1 (`docs/PORTS.md`), the oracle that keeps idiomatic refactors honest beyond output bytes, and the input the rule database and generators (#142) read.

    ports/<lang>/fiat-<lang> --dump-model [--with RULES.fi]... IN.fi OUT

The dump covers the program at `IN.fi` with its includes, `--with` overlays and source `with "path"` overlays, loaded and parsed but not run. Units named by `use` are built while loading (SPEC 10.2), but their models are not part of the dump. What the program sees of a unit is in it: the `let UNIT.NAME = V` statements a `use` adds, in bytewise name order (`fiat0` walks its hash table; ports never follow hash or symbol order). `tests/model_check.py` compares every port's dump with the Python port's on `src/fiat-{x64,a64,rv64}.fi`, the libraries with meanings, `tests/model/kinds.fi`, which holds every form below, and `tests/model/linked.fi` (a unit, a source overlay, ghosts, args, awkward string bytes).

## Format

Lines, each ending in `\n`. The first is `fiat-model 2` (version 2 added annotations). Then the top-level nodes in source order, an `overlays` ... `end` section if there are overlays, and the extras (state declarations and meanings not attached to a rule) in load order. Nesting indents by two spaces.

| Line | Meaning |
|---|---|
| `stmt T...` | a statement |
| `if T...` / `else` / `end` | a conditional; `else` only when the else branch has nodes |
| `rule HEAD@ID FILE:LINE` ... `end` | a rule: `pat`, then each arm, then its meaning if it has one |
| `  pat P` | the pattern |
| `  arm T...` | an arm and its guard (none: `arm` alone), then its body nodes |
| `  note @WORD T...` / `  note arm K @WORD T...` | an annotation (SPEC 13) on the rule's header, or on arm K's guard line, in source order; after the arms, before `means` |
| `  means FILE:LINE` | the rule's attached meaning, its lines below |
| `shape HEAD@ID FILE:LINE` ... `end` | a shape: its lines, `guard`, `body` |
| `  line P` / `  gap NAME... LO HI` / `  block NAME...` | a statement line, a bounded gap, an open block |
| `    not P` / `    not has NAME` | an exclusion on the gap above, in model order (the reverse of source order) |
| `  guard T...` / `  body` | the shape's guard, then its body nodes |
| `  note @WORD T...` | an annotation on the shape's `rule` line, after its body |
| `state FILE:LINE T...` / `slice FILE:LINE T...` | a state or slice declaration (SPEC 15), the tokens after the keyword |
| `means FILE:LINE [P]` ... `end` | a standalone meaning with its pattern, or, without one, a meaning that follows no rule |

**Tokens** are separated by one space. Numbers are signed 64-bit decimal: the lexer wraps, so `-9223372036854775808` written in source dumps as `- -9223372036854775808`. Strings are quoted, with `\\`, `\"` and `\xHH` for bytes outside printable ASCII. Positions are `$N`, groups `( ... )`. Operators and names are as written. A line whose token list is empty has no trailing space.

**Annotations** stack on the next line that is not one. The model keeps those on rule headers, arms and shapes; annotations above a statement, label, `means`, `state`, `include` or `use` line are dropped. Like meanings they are outside identity: `@from`, `@proven` and friends are claims about a rule, not the rule.

**Patterns** print the head bare, captures as `NAME` or `NAME:CLASS`, literal words after the head quoted (`"loud"`), other literals as tokens.

**Meanings** print one statement per line, nested by their own `if`/`else`/`end`. An attached meaning follows the closest preceding `rule NAME ...` header: annotations and `state`/`slice` lines may come between, and so may the rule's own block. Any other line breaks the link, as does a second meaning. Such a meaning is listed with the extras. This matches `tools/fm`. Execution still skips all of them (SPEC 15).

## Identity

`ID` is the first 8 hex digits of SHA-256 over the rule's lines from `pat` through its last arm (or the shape's lines from its first line through its body), each with its `\n`, indented as in a top-level dump. Locations, annotations, spacing and the meaning are not part of it. Moving or annotating a rule keeps its identity; editing its pattern, a guard or a body changes it (SPEC 11). `tests/model_check.py` checks both in every port.
