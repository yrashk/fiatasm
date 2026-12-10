# Portable tensor ISA (`ts.*`) – one kernel, GPU and CPU backends

Defines a small target-independent tensor compute ISA (`ts.kernel`, `ts.buf`,
`ts.load0`, `ts.load`, `ts.fma`, `ts.store`, `ts.matmul_tile`, and `ts.matmul`)
and lowers the exact same kernel sources ([`axpy.fi`](axpy.fi),
[`matmul_4x4.fi`](matmul_4x4.fi), and [`matmul.fi`](matmul.fi)) to four real
backends using pure Fiat rules:

| Lowering ruleset | Target | How matrix multiply lowers |
|---|---|---|
| [`tensor-air.fi`](tensor-air.fi) | Apple Metal AIR 2.5 GPU (`lib/air.fi`) | `ts.matmul_tile` unrolls `k = 0..N-1`; `ts.matmul` emits a 6-block CFG loop with `air.block`, `air.br`/`air.cbr`, and `air.phi` |
| [`tensor-spirv.fi`](tensor-spirv.fi) | Vulkan 1.1 / SPIR-V 1.3 GPU (`lib/spirv.fi`) | `ts.matmul_tile` unrolls `k = 0..N-1`; `ts.matmul` emits a 7-block Vulkan structured CFG (`OpSelectionMerge`, `OpLoopMerge`, `OpPhi`) |
| [`tensor-x64.fi`](tensor-x64.fi) | Linux x86-64 SSE2 `.o` (`lib/x64.fi` + `lib/elf-obj.fi`) | Runtime `tid` and `k` loops using `movss`/`mulss`/`addss` |
| [`tensor-a64.fi`](tensor-a64.fi) | Linux AArch64 FP `.o` (`lib/a64.fi` + `lib/elf-obj.fi`) | Runtime `tid` and `k` loops using scalar `fmul`/`fadd` |

Adding future GPU targets (such as CUDA Tile IR) requires only a new
`tensor-<target>.fi` ruleset; the kernel files stay untouched.

## Build and test all four targets

```sh
make -C examples/tensor test
```

## Build and inspect Vulkan SPIR-V

```sh
build/fiat examples/tensor/matmul-spirv.fi build/matmul_dyn.spv
spirv-val --target-env vulkan1.1 build/matmul_dyn.spv
spirv-dis build/matmul_dyn.spv
```

## Build and run on CPU (Linux x86-64)

```sh
make build/fiat
build/fiat examples/tensor/axpy-x64.fi build/tensor_axpy-x64.o
build/fiat examples/tensor/matmul_4x4-x64.fi build/matmul_4x4-x64.o
build/fiat examples/tensor/matmul-x64.fi build/matmul_dyn-x64.o
cc -O2 examples/tensor/run_cpu.c build/tensor_axpy-x64.o build/matmul_4x4-x64.o build/matmul_dyn-x64.o -o build/tensor-cpu
./build/tensor-cpu
```

## Build and inspect Metal AIR (any host with LLVM 18)

```sh
build/fiat examples/tensor/matmul-air.fi build/matmul_dyn.air
/usr/lib/llvm-18/bin/llvm-dis build/matmul_dyn.air -o -
```

## Package and run on Apple Metal GPU (macOS)

```sh
xcrun --sdk macosx clang -fobjc-arc -framework Foundation -framework Metal \
  examples/tensor/run_metal.m -o build/run-tensor-metal
for pair in "axpy:tensor_axpy" "matmul_4x4:matmul_4x4" "matmul:matmul_dyn"; do
  src="${pair%%:*}"; fn="${pair##*:}"
  build/fiat "examples/tensor/$src-air.fi" "build/$fn.air"
  xcrun --sdk macosx metal -target air64-apple-macosx13.0 \
    "build/$fn.air" -o "build/$fn.metallib"
  build/run-tensor-metal "$fn" "build/$fn.metallib"
done
```
