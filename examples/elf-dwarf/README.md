# W^X multi-segment ELF64 and DWARF debugging (`lib/elf-seg.fi`)

[`counter-x64.fi`](counter-x64.fi) emits a Linux x86-64 ELF64 executable with
three page-aligned `PT_LOAD` segments (`R` `.rodata`, `R E` `.text`, `RW`
`.data` + 16 KiB `NOBITS` `.bss`).

Assembling with `build/fiat --dwarf --provenance-note` attaches DWARF v4
`.debug_line`/`.debug_info`/`.debug_abbrev` sections and a
`.note.fiat.provenance` ELF note without moving any load segment or virtual
address.

## Build, inspect, and run

```sh
make build/fiat
build/fiat --dwarf --provenance-note examples/elf-dwarf/counter-x64.fi build/counter-x64
./build/counter-x64

readelf -l -S -n build/counter-x64
addr2line -e build/counter-x64 0x401000
```
