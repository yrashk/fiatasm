# Queries (port level L3)

A query asks what a program's rules do and answers in canonical text, the same from every port. Compilers, optimizers and verifiers use it to see which rule and arm took a statement, to encode one statement in the context of a library, to find rules by head, class, identity or annotation, and to read what a rule does as an expression tree.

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
| `means ID` | the meaning (SPEC 15) of every rule and standalone meaning whose identity is ID, as trees |
| `notes @WORD` | every rule and shape annotated `@WORD` (SPEC 13), with those annotations, in model order |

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

## Meanings as trees

`means ID` answers, for each rule with identity ID in model order, then each standalone meaning with identity ID in load order:

- **`means ID FILE:LINE`** – where the meaning begins, then one line per statement, two spaces per level: the statements one level in, an `if` arm one level deeper;
- **`means ID none`** – a rule without a meaning.

A standalone meaning (`means PATTERN => ...`) has the identity `HEAD@HASH`, the first 8 hex digits of SHA-256 over its one canonical line `  pat PATTERN\n`, as a rule's identity begins. The body is not hashed: like a rule's meaning, it is outside identity. A meaning without a pattern that follows no rule has no identity. No match is an error, `query: no rule or meaning ID`.

| Statement | Line |
|---|---|
| `NAME = E` | `set NAME E` |
| `FILE[I] = E` | `set (index FILE I) E` |
| `pc = E` | `pc E` |
| `store(N, A, E)` | `store N A E` |
| `if E` / `else` / `end` | `if E` / `else` / `end` |
| `trap "why"` | `trap "why"` |

| Expression | Tree |
|---|---|
| number | its value in signed decimal (a literal wraps to 64 bits: `0xFFFFFFFFFFFFFFFF` is `-1`) |
| name, `$`, `pc.next`, `undefined` | as is |
| `A OP B` | `(OP A B)`, by SPEC 4 precedence, left-associative: `a - b - c` is `(- (- a b) c)` |
| `-A`, `~A`, `!A` | `(neg A)`, `(not A)`, `(lnot A)`; `-1` is `(neg 1)` |
| `F(A, ...)` | `(F A ...)`, `F()` is `(F)`; any name before `(` is a call |
| `FILE[I]` | `(index FILE I)` |
| `"s"` | quoted as in the model |
| `(E)` | E's tree |

A line that does not parse is an error at the meaning's line: `not a meaning statement: TOKENS`. Builtins are not checked against SPEC 15's list or arities: the tree is syntax, and `tools/fm` gives it semantics.

## Annotations

`notes @WORD` answers, for each rule and shape (nested ones included, overlays after the program, as in the model) that carries `@WORD` on its header or on an arm:

- `rule ID FILE:LINE` or `shape ID FILE:LINE`;
- then its `@WORD` annotations as the model prints them, two spaces in: `note @WORD T...` for the header's, then `note arm K @WORD T...` for arm K's.

The argument must start with `@`.

## Oracles

`tests/query_check.py PORT...` (in `make portcheck`) runs `tests/query/cases.txt`:

1. every port's answer equals the golden, which the Python reference records (`--record`);
2. for each `encode`, `fiat0` assembling IN.fi with TEXT appended writes IN.fi's image followed by exactly the golden's `bytes`.

The cases cover guarded arms, `next`, program and overlay shapes, ghosts, labels, a `use` unit, overlay rules, and real x64, a64 and rv64 chains through `lib/`. For `means`: `tests/query/means.fi` (every precedence level, associativity, every statement form, a standalone meaning, a rule without one) and real meanings from `lib/{rv64,a64,x64,lira-means}.fi` (nested `if`, `pc`, `trap`, `store`, a builtin call, a `FILE[E]` write). For `notes`: `@from` and arm `@cost` in the fixture, `@clobbers` in `lib/x64.fi`.

Goldens carry rule identities and line numbers, so editing a library they name means re-recording (`--record`) and reading the diff.

## Implementing it

Record a tree while the program settles, keep the last round's. In the Python reference (`ports/python/fiat/query.py`), a `Trace` wraps `execute` and `apply_shape` on the one world that answers the query, and `apply` reports the rule and arm through one `world.trace is not None` check. A normal build pays nothing.
