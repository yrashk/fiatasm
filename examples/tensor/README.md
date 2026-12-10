# Portable tensor ISA (`ts.*`) – one kernel, GPU and CPU backends

Defines a small target-independent tensor compute ISA (`ts.kernel`, `ts.buf`,
`ts.load0`, `ts.load`, `ts.fma`, `ts.store`, and `ts.matmul_tile`) and lowers
the exact same kernel sources ([`axpy.fi`](axpy.fi) and
[`matmul_4x4.fi`](matmul_4x4.fi)) to three real backends using pure Fiat rules:

| Lowering ruleset | Target | How `ts.matmul_tile` lowers |
|---|---|---|
| [`tensor-air.fi`](tensor-air.fi) | Apple Metal AIR 2.5 GPU (`lib/air.fi`) | Recursive rules unroll `k = 0..N-1` into straight-line SSA `air.fmul`/`air.fadd` |
| [`tensor-x64.fi`](tensor-x64.fi) | Linux x86-64 SSE2 `.o` (`lib/x64.fi` + `lib/elf-obj.fi`) | Runtime `tid` and `k` loops using `movss`/`mulss`/`addss` |
| [`tensor-a64.fi`](tensor-a64.fi) | Linux AArch64 FP `.o` (`lib/a64.fi` + `lib/elf-obj.fi`) | Runtime `tid` and `k` loops using scalar `fmul`/`fadd` |

Adding future GPU targets (such as CUDA Tile IR or SPIR-V) requires only a new
`tensor-<target>.fi` ruleset; the kernel files stay untouched.

## Build and run on CPU (Linux x86-64)

```sh
make fiat0
build/fiat0 examples/tensor/axpy-x64.fi build/tensor_axpy-x64.o
build/fiat0 examples/tensor/matmul_4x4-x64.fi build/matmul_4x4-x64.o
cc -O2 examples/tensor/run_cpu.c build/tensor_axpy-x64.o build/matmul_4x4-x64.o -o build/tensor-cpu
./build/tensor-cpu
```

## Build and inspect Metal AIR (any host with LLVM 18)

```sh
build/fiat0 examples/tensor/axpy-air.fi build/tensor_axpy.air
build/fiat0 examples/tensor/matmul_4x4-air.fi build/matmul_4x4.air
/usr/lib/llvm-18/bin/llvm-dis build/matmul_4x4.air -o -
```

## Package and run on Apple Metal GPU (macOS)

```sh
xcrun --sdk macosx clang -fobjc-arc -framework Foundation -framework Metal \
  examples/tensor/run_metal.m -o build/run-tensor-metal
for pair in "axpy:tensor_axpy" "matmul_4x4:matmul_4x4"; do
  src="${pair%%:*}"; fn="${pair##*:}"
  build/fiat0 "examples/tensor/$src-air.fi" "build/$fn.air"
  xcrun --sdk macosx metal -target air64-apple-macosx13.0 \
    "build/$fn.air" -o "build/$fn.metallib"
  build/run-tensor-metal "$fn" "build/$fn.metallib"
done
```
