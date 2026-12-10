# C interoperability (`lib/elf-obj.fi`)

Assembles a native leaf routine directly into a relocatable ELF64 object
(`ET_REL` `.o`) with both an exported symbol (`fiat_dot_scaled`) and an
imported C callback (`c_postprocess`), then links it with `cc`.

## Build and run (Linux x86-64)

```sh
make build/fiat
build/fiat examples/c-interop/dot_x64.fi build/dot_x64.o
readelf -h -s -r build/dot_x64.o
cc -O2 examples/c-interop/main.c build/dot_x64.o -o build/c-interop-x64
./build/c-interop-x64
```

## Cross-build (Linux AArch64)

```sh
build/fiat examples/c-interop/dot_a64.fi build/dot_a64.o
aarch64-linux-gnu-gcc -O2 -static examples/c-interop/main.c build/dot_a64.o -o build/c-interop-a64
qemu-aarch64-static build/c-interop-a64
```
