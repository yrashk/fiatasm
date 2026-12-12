## Summary

<!-- Concise description of the change and linked issue (e.g. Closes #N or Refs #N). -->

## Track (if ISA contribution)

- [ ] Track A – Missing coverage for an existing ISA (`lib/<isa>.fi`)
- [ ] Track B1 – New target-only ISA (`lib/<isa>.fi`)
- [ ] Track B2 – New self-hosting host ISA (`lib/<isa>.fi` + `lib/lira-<isa>.fi` + `src/fiat-<isa>.fi`)
- [ ] Not an ISA contribution

## Authoritative manual(s) cited in `@from`

<!-- List exact manual title(s) and revision/version for every new encoding rule. -->

## Verification & oracle evidence

<!-- Report exact commands and counts: e.g. positive forms vs oracle (0 diffs), negative cases rejected, disassembler round-trip, semantics/prove/cross-build results for Track B2. -->

- `make lint` (includes `tools/lint.py` and `tools/isa_coverage.py --check`):
- Oracle check (`make isa` / `spikes/<isa>_check.py`):
- `make check`:

## Checklist

- [ ] Followed [`docs/ISA_PROTOCOL.md`](docs/ISA_PROTOCOL.md) (if ISA contribution) and [`AGENTS.md`](AGENTS.md)
- [ ] Updated or added `docs/isa/<isa>.json` and verified `python3 tools/isa_coverage.py --check`
- [ ] No unintended changes to `seed/fiat0.c` or portable core files in `src/`
- [ ] Existing target binaries are byte-identical (or any intentional bugfix change is explained above)
- [ ] Every new native encoding rule carries a verified `@from` citation (no `@todo "source"`)
- [ ] Black-box oracle only – no copied/translated third-party assembler source
- [ ] Negative/invalid operand cases added and verified to fail cleanly
- [ ] Saw at least one new test fail before trusting it (`AGENTS.md` #4)
- [ ] `make check` ends `ALL GREEN`
- [ ] `STATUS.md` updated if coverage, milestones or limitations changed
- [ ] Clean artifacts: repo-relative paths only, no AI provider links or session trailers
