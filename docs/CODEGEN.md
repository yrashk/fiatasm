# `.fi` to host-language code (L4)

A generator turns a `.fi` program into host-language source that builds the
engine's model directly: no lexing, no parsing, no `use` units built at load.
Users import the module to instantiate shapes, look up rules by identity,
append dynamic blocks and instructions with `append_source` (`fp_append_source`
in C, `appendSource` in TypeScript and Lean), or feed the model to their own compiler,
optimizer, verifier or simulator. See [Assembling from C, C++, Rust, Python,
TypeScript and Lean](HOST_API.md) for runnable examples in all six languages. Issue `#142`.

## Python (reference)

```sh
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

## C, C++, Rust, TypeScript and Lean

The five compiled or typed ports emit data, not code trees, so large cores
compile quickly. All five tables replay the parser's order: symbols
in id order, children before parents.

| Port | `GEN` | Shape | Entry points | a64 `GEN` |
|---|---|---|---|---|
| C | `.c` | `POOL[]` string literal + `CODE[]` int64 stream (`I()`, `O()`, `N()` ... macros); `fp_build` (`src/build.c`) walks it, bounds-checked | `fiat_gen_program(read, user, diag)` (rename with `-DFIAT_GEN_NAME`), then `fp_run` / `fp_render` | 1.24 MB, cc -O0 + run 0.65 s |
| C++20 | `.cpp` | `pool[]`, `str[]` offsets, `code[]` int64 words; `fiat::built::Builder` | `fiat::generated::image`; `fiat::built::program` / `run` | 1.08 MB, 0.6 s uncached, 0.13 s cached |
| Rust | `.rs` | `SYMS`, `GHOSTS`, `UNITS`, `FILES`, `STRS`, one `CODE: &[i64]` | `PROGRAM`, `program(read)`, `run(args, read)` | 1.12 MB, rustc -O1 + dump 0.7 s |
| TypeScript | `.ts` | imports nothing; shared token constants, bodies in ~64 KB closures, `build(b)` (typed, no `any`; typechecks under strict `tsc`) | `program(gen, read)` / `run(gen, args, read)` in `src/built.ts` | 0.94 MB, import 0.2 s |
| Lean 4 | `.lean` | pure-ASCII base64 varint blob decoded by `Fiat.Built.decodeProgram` into `syms`, `ghosts`, `units`, `files`, `strs`, and `code` | `Generated.programData`, `Generated.program read`, `Generated.run args read` (`Fiat.Built`) | base64 varint blob, cached by `fiat-lean-gen` |

`PORT-gen` caches compiled runners under the port's ignored `build/`,
`target/` or `.lake/build/` directory; nothing prunes them.

TypeScript gains no speed from generated code: Node's type stripping costs
about as much as the port's own lexer and parser. It is a model-delivery
format there.

## Port contract

Every port `PORT` (as in `make portcheck`) that generates code provides:

- `PORT --emit-code [--with RULES.fi]... IN.fi GEN` – write the generated source;
- `PORT-gen --ext` – print the extension `GEN` takes (`.py`, `.c`, ...);
- `PORT-gen GEN --dump-model OUT` – build the model from `GEN` and dump it;
- `PORT-gen GEN OUT [ARG...]` – build and assemble, as `fiat0 IN.fi OUT ARG...`.

`PORT-gen` may compile `GEN` first (C, C++, Rust, Lean); that is its business.

## Oracles

`tests/codegen_check.py PORT...` (in `make portcheck`), for every port with a
`PORT-gen`, on `tests/model/kinds.fi`, `tests/model/linked.fi` (with an ARG) and
`src/fiat-{x64,a64,rv64}.fi`:

1. the model built from the generated code dumps (`docs/MODEL.md`) the same as
   the Python reference parsing the source;
2. it assembles the same bytes as `fiat0`.

A planted change to one emitted number makes check 1 fail.
