# Compiling WebAssembly with Fiat

The experimental [C API](../tools/fm/wasm.h) accepts binary WebAssembly.
On Linux x86-64, build the shared library with

```sh
make build/libfiatwasm.so
```

The library embeds the assembler and the Fiat files used by the
integer backend. The caller supplies bytes and an export name. No temporary
files, subprocesses or working directory are required at runtime.

## What runs

The reader handles Core 2.0 binary structure. The validator checks types,
index spaces, control flow, constant expressions and memory limits.
Both report a diagnostic and byte offset on failure. Use `fw_decode` to
check structure alone or `fw_validate` for both phases.

The compiler currently accepts integer leaf functions with one i32 or i64
result, up to 65,536 parameter and local slots, and parameterless blocks
with zero or one result. It handles locals, integer operations, branches,
loops and traps. It refuses imports, start functions and nonempty segment
sections. Calls, memory access, globals, tables, floating point, references,
SIMD and multi-value execution still need runtime support. Compile trusted
inputs only. There is no execution time limit or sandbox.

## Calling an export

[The C test](../tests/wasm_embed.c) compiles signed division, releases the
input bytes and calls the same function after divide-by-zero and overflow.
[The Python test](../tests/wasm_integer.py) uses ctypes to call the same ABI.

- `fw_compile` validates the whole module, then lowers one named export to
  [Wasm-on-Lira rules](../lib/wasm-on-lira.fi). The host copies the native
  bytes to writable pages and makes them read-only and executable before use.
- `fw_call` takes argument bit patterns in 64-bit slots. It allocates a
  fresh frame sized from the local count and maximum operand depth. On a
  trap it returns a status and leaves the caller's result unchanged.
- `fw_aot` produces a read-only image. `fw_image` gives its length and
  required frame size in words. Link the bytes at a function symbol with
  the native C signature `int entry(uint64_t *slots)`. Initialize all slots
  to zero, copy in the arguments with i32 values zero-extended and read
  the result from slot zero on success. The image has no external symbols.
- `fw_aot_for` selects `x64`, `a64` or `rv64` (RV64IM). The same
  [entry rules](../lib/wasm-entry.fi) preserve the native callee-saved
  registers and return status in the target C ABI's result register.
- `fw_free` releases the image after the last call. Copy any bytes needed
  for an artifact before freeing the program.

## Reproduce the checks

```sh
make wasm-integer-check
git clone --depth 1 --branch wg-2.0 https://github.com/WebAssembly/spec build/wasm-spec
python3 tests/wasm_suite.py build/wasm-spec build/wasm-suite
make wasm-integer-check WASM_SUITE=build/wasm-suite
```

Use WABT 1.0.36 for `wast2json`. The converter checks the source revision
and a digest of all 148 command streams and their fixtures. It requires
an empty output directory. Reuse the converted directory on later runs.
The runner checks the original WABT output and restores three lost pieces
of syntax in memory before validation. WABT omits the empty data count
in two invalid modules and emits untyped select for `select (result)`.

The binary check reads all 4,581 modules. The execution check runs
`i32`, `i64`, `int_literals` and `int_exprs` through the JIT and a separately
linked library, comparing bytes and checking results and trap codes.
The remaining scripts still need execution coverage. The bit and signed
integer checks also use Node and run under QEMU when available.

Regenerate the decoder after editing Wasm encoding rules with
`python3 tools/gen_wasm_decode.py`. The generated table records immediates,
maximum alignment, lane limits and stack signatures. The build uses the
checked-in table. `make wasm-binary-check` detects stale output.

## Cross-target checks

Run these from Linux x86-64 with Clang, wasm-ld, ld.lld and the
`qemu-aarch64` and `qemu-riscv64` user-mode emulators on PATH.

```sh
python3 tests/wasm_cross.py build/wasm-suite
python3 tests/wasm_clang.py --cross
```

The first command links the AArch64 and RV64 images with a freestanding
C caller and replays the four integer scripts. The second builds six C
functions with `clang --target=wasm32 -O2`. Node supplies the results for
10,000 random inputs per export (seed 106) plus boundary cases. These
functions exercise division, a GCD loop, multiplication, shifts, popcount
and comparisons. The larger memory-dependent workloads in #102 remain open.

## Direct selection experiment

```sh
make build/libfiatwasm.so build/fiatm
python3 spikes/wasm_direct_check.py --bench
```

The [prototype](../spikes/wasm_direct_check.py) reads the bound effects
from `fiatm means`, forwards private stack loads and stores, and feeds
a standalone function to `fiatm synth --target x64`. It accepts two i64
parameters, a single i64 result, constants and six binary operators.
It rejects other effects. Each path runs the same 10,081 pairs per
fixture against Node. The timing loop alternates the two native entries
and reports thread CPU time. The direct byte count includes an adapter
for the same slot ABI. This experiment runs separately from the compiler.

## Loop experiment

With Python package `wasmtime==36.0.0` installed, run

```sh
make build/libfiatwasm.so build/fiatm
python3 spikes/wasm_sum_bench.py
```

Fiat and Wasmtime receive the same Wasm module. The benchmark rotates
call order and prints 15 warm samples of one million iterations. It checks
each result against the sum modulo 2³². The register-only Lira and
standalone meaning functions are handwritten controls. Their timings
measure the cost of that code, without an automatic Wasm translation.
