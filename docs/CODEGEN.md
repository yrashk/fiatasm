# `.fi` to host-language code (L4)

A generator turns a `.fi` program into host-language source that builds the
engine's model directly: no lexing, no parsing, no `use` units built at load.
Users import the module to instantiate shapes, look up rules by identity, or
feed the model to their own compiler, optimizer, verifier or simulator. Issue
`#142`.

## Python (reference)

```
python3 -m fiat --emit-code [--with RULES.fi]... IN.fi OUT.py
```

`OUT.py` is pure ASCII and imports only `fiat.built` and `fiat.engine`. It holds:

- `SYMS`, `GHOSTS`, `UNITS`, `F` – interned symbol names, ghost names, `use`
  units and file names, by index;
- `program(read=None)` – `(world, top-level nodes, overlay nodes)`, as
  `fiat.engine.parse_program` would give before linking;
- `run(args=(), read=None)` – the image, as `fiat0 IN.fi OUT ARG...` writes it.

Nodes are built by nested `fiat.built.Builder` calls (`stmt`, `rule`, `shape`,
`if_`, `meaning`, `decl`); tokens are tuples `(I, sym, local)`, `(O, text)`,
`(N, v)`, `(P, v)`, `(S, text)`, `(G, [...])`. Meanings and `state`/`slice`
declarations are carried, so the generated model dumps the same as the source.

`src/fiat-a64.fi` gives a 1.5 MB module: import 0.7 s, build 0.06 s.

## Port contract

Every port `PORT` (as in `make portcheck`) that generates code provides:

- `PORT --emit-code [--with RULES.fi]... IN.fi GEN` – write the generated source;
- `PORT-gen --ext` – print the extension `GEN` takes (`.py`, `.c`, ...);
- `PORT-gen GEN --dump-model OUT` – build the model from `GEN` and dump it;
- `PORT-gen GEN OUT [ARG...]` – build and assemble, as `fiat0 IN.fi OUT ARG...`.

`PORT-gen` may compile `GEN` first (C, C++, Rust); that is its business.

## Oracles

`tests/codegen_check.py PORT...` (in `make portcheck`), for every port with a
`PORT-gen`, on `tests/model/kinds.fi` and `src/fiat-{x64,a64,rv64}.fi`:

1. the model built from the generated code dumps (`docs/MODEL.md`) the same as
   the Python reference parsing the source;
2. it assembles the same bytes as `fiat0`.

A planted change to one emitted number makes check 1 fail.

## Other ports

C, C++, Rust and TS emitters follow the same contract; the Python generator is
the reference.
