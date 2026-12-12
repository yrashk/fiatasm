# Queries (port level L3)

A query asks what a program's rules do and answers in canonical text, the same from every port. Compilers, optimizers and verifiers use it to see which rule and arm took a statement, to encode one statement in the context of a library, and to find rules by head, class or identity.

    ports/<lang>/fiat-<lang> --query 'Q' [--with RULES.fi]... IN.fi OUT [ARG...]

OUT receives the answer. Errors are reported as when assembling: `fiat: ` and the diagnostics, exit 1.

## Queries

| Query | Answer |
|---|---|
| `encode TEXT` | TEXT appended to IN.fi as a new last line: its bytes and its expansion tree |
| `line FILE:LINE` | the expansion trees of the top-level statements at FILE:LINE (FILE as the program names it) |
| `rules HEAD` | the rules for HEAD in the order the engine tries them: overlay rules first, newest first |
| `class NAME` | the rules with a capture of class NAME, in model order |
| `show ID` | the model (`docs/MODEL.md`) of every rule or shape whose identity is ID |

Trees and bytes describe the final round, the one whose bytes are the image. Units (`use`) are not searched: they are other worlds.

## Format

Lines, each ending in `\n`. The first is `fiat-query 1`, the second the query as given, with its spacing normalised. Tokens print as in the model dump.

- **`bytes HH ...`** – the bytes the selected top-level statements wrote, in order, as lowercase hex (`bytes` alone when none).
- **`stmt 0xAT +N TOKENS`** – a statement as instantiated: `$` at its start, the number of bytes it wrote, its tokens.
- **`  rule ID arm K`** – under a statement, the rule that took it and the index of the arm that ran, from 0 in source order. The arm's statements follow, two spaces deeper. A built-in statement (`emit`, `let`, `ghost`, `assert`, a label ...) has no `rule` line.
- **`shape ID 0xAT +N covers C`** – a shape took C statements; its body's statements follow, one level deeper. The tree is rooted at the line of the window's first statement.
- **`next`** is a statement like any other: its `rule` line names the rule it reached.
- **`rule ID FILE:LINE [overlay]`** – one rule, in `rules` and `class` answers.

`$` and addresses print as unsigned 64-bit hex.

## Oracles

`tests/query_check.py PORT...` (in `make portcheck`) runs `tests/query/cases.txt`:

1. every port's answer equals the golden, which the Python reference records (`--record`);
2. for each `encode`, `fiat0` assembling IN.fi with TEXT appended writes IN.fi's image followed by exactly the golden's `bytes`.

The cases cover guarded arms, `next`, program and overlay shapes, ghosts, labels, a `use` unit, overlay rules, and real x64, a64 and rv64 chains through `lib/`.

## Implementing it

Record a tree while the program settles, keep the last round's. In the Python reference (`ports/python/fiat/query.py`), a `Trace` wraps `execute` and `apply_shape` on the one world that answers the query, and `apply` reports the rule and arm through one `world.trace is not None` check. A normal build pays nothing.
