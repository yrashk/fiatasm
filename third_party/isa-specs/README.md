# Vendored Machine-Readable ISA Specifications

Authoritative upstream machine-readable ISA specifications vendored for 100% offline manifest extraction (`tools/extract_isa_spec.py`) and rule generation (`tools/gen_isa_rules.py`).

## Contents

- `rv64/` – RISC-V International [`riscv/riscv-opcodes`](https://github.com/riscv/riscv-opcodes) (`LICENSE`, `arg_lut.csv`, `extensions/*`, BSD-3-Clause)
- `x64/` – Intel XED [`intelxed/xed`](https://github.com/intelxed/xed) (`LICENSE`, `datafiles/*`, Apache-2.0)
- `a64/` – Arm Machine Readable Architecture XML (`ISA_A64_xml_A_profile-2023-12`: `notice.xml`, plus `a64-xml.tar.xz` containing the XML instruction definitions stripped of HTML/PDF/SVG docs and packed deterministically)
- `wasm/` – W3C WebAssembly Core Specification [`WebAssembly/spec`](https://github.com/WebAssembly/spec) (`LICENSE`, `lexer.mll`, `mnemonics.ml`, `encode.ml`, Apache-2.0)
- `ebpf/` – IETF BPF Instruction Set Architecture [RFC 9669](https://www.rfc-editor.org/rfc/rfc9669) (`rfc9669.json`)
- `manifest.json` – upstream URLs, revisions, and SHA-256 checksums for every vendored file

## Updating

```sh
# Refresh all vendored specs from upstream and update manifest.json
python3 tools/update_isa_specs.py --all

# Refresh selected ISAs and immediately regenerate lib/gen/*-ext.fi
python3 tools/update_isa_specs.py rv64 x64 wasm --regen

# Regenerate lib/gen/*-ext.fi completely offline from vendored specs
python3 tools/gen_isa_rules.py --all

# Regenerate docs/isa/{rv64,a64,x64,wasm}.json completely offline from vendored specs
python3 tools/extract_isa_spec.py rv64 a64 x64 wasm
```
