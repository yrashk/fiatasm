# Bug priorities in Fiat

**Wrong bytes for a supported instruction are P0.** One register pair, displacement, alignment or target is enough. A passing self-build can miss a rule that Fiat never uses to assemble itself.

Use the highest impact you can reproduce. Apply the same standard to the bootstrap, self-hosted assembler, libraries, generated encoders, translations and resident builds.

## P0 – Wrong code or data loss

Fiat reports success and gives the caller a corrupt or incomplete artifact, or destroys unrelated data. Investigate these first.

- A branch lands one instruction early, a store uses the wrong register, or an optimization changes a program’s result.
- A generated encoder returns a plausible byte for an address it never checked. In [#167](https://github.com/yrashk/fiatasm/issues/167), both probes ended in zero. At address `0x12344`, the rule `emit 1, $ & 255` returned `00` instead of `44`.
- A resident build returns yesterday’s bytes after a dependency changes. A build reports success after a short write, or an option makes the CLI overwrite its input.

Record the expected and actual bytes, the target, operands and starting address. Cite the encoding rule or manual and check against an independent assembler or execution model. Some instructions have multiple legal encodings. Establish which requirement the output violates before calling a difference a misassembly.

## P1 – A required operation fails

A supported program fails to assemble, the assembler crashes or hangs, or a check that should reject invalid input lets it through. A generated module that cannot compile because two operand names collide belongs here. So does a proof gate that misses a planted mistake. If the investigation also shows a valid instruction producing wrong code, raise it to P0.

## P2 – A limited defect with correct output

The build and validation results remain trustworthy. Examples include a missing explanation on a correctly rejected operand, an incorrect source location in a listing, or a needless fallback that still produces the right bytes. A missing instruction outside the advertised coverage is usually a coverage request.

## Report and verify

Prefix the issue title with the priority. Include the smallest input, command, revision and observed result. For a resident-only failure, include the edit sequence and compare with a fresh build.

Add a regression that fails before the fix. Check nearby boundaries such as the last short branch and the first long one. For a rule change, follow the [ISA contribution protocol](ISA_PROTOCOL.md). For a language disagreement, compare both assemblers with the [specification](../SPEC.md). Run `make check` before merging.
