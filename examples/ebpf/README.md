# Linux eBPF example (`lib/ebpf.fi`)

Emits an RFC 9669 eBPF packet-length classifier (`xdp_size_filter`: drops
packets shorter than 64 bytes or longer than 1500 bytes, passes all others) as
both an `EM_BPF` ELF64 relocatable object (`.o`) and raw eBPF bytecode.

## Build, inspect, and run

```sh
make build/fiat

# Relocatable EM_BPF ELF64 object
build/fiat examples/ebpf/packet_filter.fi build/packet_filter.o
readelf -h -S -s build/packet_filter.o

# Raw bytecode executed in the included user-space RFC 9669 VM
build/fiat examples/ebpf/packet_filter_raw.fi build/packet_filter.bin
python3 examples/ebpf/run_vm.py build/packet_filter.bin
```
