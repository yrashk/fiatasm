# SSA with native code

[`clz.ssa`](clz.ssa) is portable SSA ([`docs/SSA.md`](../../docs/SSA.md)). It calls `clz64`, which is not SSA: each ISA supplies it in its own instructions.

| File | ISA | How |
|---|---|---|
| [`clz-x64.fi`](clz-x64.fi) | x86-64 | `bsr`, with a branch for zero |
| [`clz-a64.fi`](clz-a64.fi) | AArch64 | one `clz` |
| [`clz-rv64.fi`](clz-rv64.fi) | RISC-V 64 | RV64I has no `clz`, so a shift loop |

A Lira lowering includes its ISA's native rules, so SSA, Lira and native code share one build, one label space and Lira's calling convention (`docs/SSA.md` §9). The program packs the five counts into decimal digit pairs and prints `47566364` on every ISA.

```bash
make -C examples test-ssa-native
```
