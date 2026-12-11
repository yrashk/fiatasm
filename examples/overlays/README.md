# Non-invasive optimization overlays (`--with`)

In Fiat, tuning is ordinary rules and multi-statement shapes laid over a
program with `--with` (or source-level `with "path"`). Neither the program
([`sum_squares.fi`](sum_squares.fi)) nor `lib/lira-x64.fi` is modified.

[`opt-x64.fi`](opt-x64.fi) applies two x86-64 optimizations:

- Replaces `set d, 0` (7 bytes) with `xor d, d` (3 bytes) via a guarded rule arm
  that falls through for non-zero immediates.
- Fuses the two-statement sequence `set d, 0; add d, s` into a single `mov d, s`
  via a multi-statement shape.

## Build, compare, and run

```sh
make build/fiat
build/fiat examples/overlays/sum_squares-x64.fi build/sum-plain
build/fiat --with examples/overlays/opt-x64.fi examples/overlays/sum_squares-x64.fi build/sum-opt

wc -c build/sum-plain build/sum-opt
./build/sum-plain
./build/sum-opt
```

To see exactly which lines changed, inspect both builds with `build/fiat --listing`, `--coverage`, `--why <addr>`, or `--provenance prov.json`.

## Full per-target optimization rulesets

Production per-target optimization overlays live in `lib/opt-x64.fi`, `lib/opt-a64.fi`, and `lib/opt-rv64.fi` (formally verified with Z3 via `make optcheck` and measured under QEMU via `make bench-opt`). Apply them via source-level `with "../lib/opt-x64.fi"` or CLI `--with lib/opt-x64.fi` and inspect every optimized byte with `--provenance`, `--provenance-note`, `--why`, and `--coverage`.
