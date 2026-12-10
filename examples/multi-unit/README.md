# Multi-unit composition (`use` and `bytes`)

`use "path" as Name` (`SPEC.md` §10.2) assembles another Fiat file in a
completely isolated symbol and rule world, then exposes its exported names and
assembled image via `bytes(Name)`.

Here, [`payload.fi`](payload.fi) uses `lib/wasm.fi` to emit a WebAssembly 2.0
module, while [`bundle-x64.fi`](bundle-x64.fi) uses `lib/lira-x64.fi` and
`lib/elf.fi` to embed `bytes(WasmPayload)` directly inside a native Linux
x86-64 executable – with zero rule or symbol collisions between the two ISAs.

## Build and run

```sh
make build/fiat
build/fiat examples/multi-unit/bundle-x64.fi build/bundle-x64
./build/bundle-x64
```
