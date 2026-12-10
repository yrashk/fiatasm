# WebAssembly 2.0 examples (`lib/wasm.fi`)

Two hand-assembled WebAssembly 2.0 modules emitted directly by Fiat and
validated and executed in Node.js:

| Module | Demonstrates |
|---|---|
| [`fib.fi`](fib.fi) | Structured `block`/`loop`/`br_if`, `i32` locals, LEB128 section sizing |
| [`memory_sum.fi`](memory_sum.fi) | Host import (`env.scale`), exported linear memory, `i32.load`, `i64` accumulation |

## Build and run

```sh
make build/fiat
build/fiat examples/wasm/fib.fi build/fib.wasm
build/fiat examples/wasm/memory_sum.fi build/memory_sum.wasm
node examples/wasm/run.mjs build/fib.wasm build/memory_sum.wasm
```
