# In-process JIT (`libfiat.a`)

[`jit.c`](jit.c) links directly against `build/libfiat.a`
([`include/fiat.h`](../../include/fiat.h)), feeds a native Fiat snippet from an
in-memory string via `fiat_put`, assembles it in-process with `fiat_build`, maps
the emitted bytes into an executable page, and calls the resulting function
pointer (`fn(a, b) = a * 3 + b`).

Supports both Linux x86-64 (`lib/x64.fi`) and macOS/Linux AArch64 (`lib/a64.fi`).

## Build and run

```sh
make build/libfiat.a
cc -std=c99 -O2 -Wall -Wextra examples/embed-jit/jit.c build/libfiat.a -o build/embed-jit
./build/embed-jit
```
