# Metal AIR compute examples

Each Fiat source emits a Metal AIR 2.5 kernel for macOS 13 or later. Assemble the
kernels with Fiat on any supported host. Package and dispatch them on a Mac with
the Xcode Metal toolchain and a Metal GPU.

| Kernel | Operation | Buffer slots in order |
|---|---|---|
| [Vector add](vector_add.fi) | `out[i] = a[i] + b[i]` | Two float inputs and one float output |
| [AXPY](axpy.fi) | `out[i] = alpha[0] * x[i] + y[i]` | Two float inputs, one float scale and one float output |
| [Threshold](threshold.fi) | `out[i] = pixels[i] >= 128 ? 255 : 0` for `i < length[0]` | A uint input, one uint length and a uint output |

Run from the repository root. The example runner compares each result with
expected values. It dispatches one thread per element for vector add and AXPY.
For threshold it launches eight threads for five pixels and verifies that the
three excess threads leave the output's trailing elements untouched.

```sh
make build/fiat
xcrun --sdk macosx clang -fobjc-arc -framework Foundation -framework Metal \
  examples/air/run.m -o build/run-air-example
for kernel in vector_add axpy threshold; do
  build/fiat "examples/air/$kernel.fi" "build/$kernel.air"
  xcrun --sdk macosx metal -target air64-apple-macosx13.0 \
    "build/$kernel.air" -o "build/$kernel.metallib"
  build/run-air-example "$kernel" "build/$kernel.metallib"
done
```

Bind buffers in `air.buffer` declaration order, starting at slot 0. Index
ordinary arrays with `air.tid`, and use a constant zero to read the scalar scale.
AXPY uses separate multiply and add instructions.

Threshold uses `air.icmp` with the unsigned predicates `air.ult` and
`air.uge`. `air.guard` exits the current thread when the predicate is false.
`air.select` picks one of two already defined values of the same scalar type
(`air.i32` or `air.f32`). For other comparisons, use `air.eq`, `air.ne`,
`air.ugt`, `air.ule`, `air.sgt`, `air.sge`, `air.slt` or `air.sle`.

`make aircheck` checks the bitstream and compares the bootstrap with self-hosted
Fiat. `make air-gpu` packages and dispatches the examples.
