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

To see exactly which lines changed, inspect both builds with `build/fiat --listing`.
