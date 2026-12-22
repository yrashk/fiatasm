# Whole-function measurements

[Language, tooling and reproducibility](../../docs/FUNCTIONS.md) ·
[Source programs](../../examples/meaning) · [Clang inputs](reference.c)

Run from the root after building `build/fiatm`.

```sh
python3 benchmarks/meaning/run.py --count 10000 --repeat 250000
python3 benchmarks/meaning/ports.py
```

## R31. Guarded results

The fixed inventory now has 455 portable bindings out of 471, up from
452. That covers 215 of 231 extracted forms and 215 of 937 forms in
the broader inventory. The three additions are RV64 divu and remu and
AArch64 udiv. Their zero-divisor results are all ones, the dividend
and zero respectively. On x64 the guard skips the trapping divide.
The [proof boundary](../../docs/FUNCTIONS.md#discovery-and-verification)
excludes stack glue. The fixed x64 library has no one-operand multiply
that writes the high product. High multiplication and signed division
remain gaps, along with word division, carryless products and orc.b.

The search tries compact masked shifts first, then retries with guards
when needed. It can bind small immediates inside recipes and search
compare/select pairs. Its explicit zero-test grammar includes bit scans.
The x64 count graph shrank from 1,059 to 397 bytes. AArch64 went from
520 to 488 and RV64IM from 1,276 to 1,152. Those are still large
sequences, especially for population count.

### Direct machine code versus Clang

Run `python3 benchmarks/meaning/dag_runtime.py` from the repository root.
The [harness](dag_runtime.c) compares every graph with Clang -O2 on
1,024 input triples before timing. It alternates the order of two
indirect calls over the same inputs, including zeros. The ratio divides
median DAG CPU time by median Clang CPU time over nine timed rounds of
262,144 calls each. Sizes exclude alignment. Only x64 ran natively.
The other two ratios describe QEMU user-mode execution on the host.

| Target | Graph | Clang bytes | DAG bytes | Time ratio | Emit ns | With lookup ns |
|---|---|---:|---:|---:|---:|---:|
| x64 | count | 135 | 397 | 2.239 | 217 | 419 |
| x64 | select | 41 | 73 | 1.282 | 157 | 354 |
| x64 | divide | 95 | 103 | 0.942 | 168 | 355 |
| a64 | count | 48 | 488 | 0.619 | 179 | 415 |
| a64 | select | 44 | 100 | 1.040 | 185 | 428 |
| a64 | divide | 56 | 116 | 0.905 | 181 | 373 |
| rv64im | count | 316 | 1152 | 1.059 | 184 | 480 |
| rv64im | select | 48 | 236 | 0.912 | 707 | 854 |
| rv64im | divide | 52 | 92 | 0.946 | 169 | 364 |

The last columns use the [R30 method](#r30-predicates-and-reductions)
with `select`, `count` and the new `divide` argument. Clang compiles
the reference functions and test harness. Fiat emits the comparison
functions directly. These small graphs do not measure application speed.

## R30. Predicates and reductions

R30 found portable register results for 212 of the 231 extracted
forms (91.8%). The same 212 forms account for 22.6% of the wider
937-form inventory. At least one target implements 227 extracted
forms. The [R29 counting rule](#r29-composing-register-results)
still applies. All 399 previously portable fixed bindings remain
available. Another 53 bring the total to 452 of 471.

The new results include signed and unsigned min/max, absolute value,
leading and trailing zero counts, population count and bit extraction.
The generator searches for a selector by its truth table. The
[reduction and ordered-test transformations](../../docs/FUNCTIONS.md#discovery-and-verification)
are explicit algorithms over expression structure. A final bitvector
check rejects a proposed implementation unless the result agrees with
the original meaning. The 19 remaining forms include division and
remainder, high products, carryless multiplication and RV64 orc.b.

### Eight-node emission

The [same C harness](dag.c) adds two workloads. `select` uses signed
maximum and unsigned minimum. `count` uses leading zero count and
population count. Use the build commands in the R27 reproduction
section and pass the workload name to the executable. The table shows
median CPU time per graph over nine rounds of 50,000 calls on a pinned
CPU after warmup. The lookup column includes resolving all eight keys.
Both columns exclude input construction, text parsing, process startup
and execution of the generated function.

| Graph | Target | IDs (ns) | Lookup (ns) | Bytes |
|---|---|---:|---:|---:|
| Fixed | x64 | 156 | 334 | 68 |
| Fixed | AArch64 | 179 | 345 | 92 |
| Fixed | RV64IM | 151 | 327 | 96 |
| Mixed | x64 | 182 | 406 | 72 |
| Mixed | AArch64 | 189 | 349 | 96 |
| Mixed | RV64IM | 192 | 346 | 88 |
| Composed | x64 | 623 | 852 | 240 |
| Composed | AArch64 | 632 | 822 | 272 |
| Composed | RV64IM | 591 | 860 | 272 |
| Select | x64 | 561 | 775 | 213 |
| Select | AArch64 | 611 | 711 | 244 |
| Select | RV64IM | 532 | 747 | 236 |
| Count | x64 | 174 | 319 | 1059 |
| Count | AArch64 | 162 | 314 | 520 |
| Count | RV64IM | 175 | 342 | 1276 |

Preallocating long sequences reduces emission time at a cost in bytes.
The count graph alone occupies 1,059, 520 and 1,276 bytes across the three targets,
respectively. Also, the variable-shift guard can expand a rotate
even when a cheaper composition would work. The generated C header
grew from 155,203 to 299,954 bytes. Runtime against LLVM was not
measured in this round.

The VM comparisons passed on native x64 (24,848), QEMU AArch64
(24,944) and QEMU RV64IM (25,056). The tests include 64-node chains
of word counts, shared values and invalid field rejection. Two hash
seeds reproduced the same inventory and generated header.

## R29. Composing register results

The generator now keeps the unfolded bitvector expression as well as
its simplified result. When a target lacks a direct cover, the search
can reuse smaller results already available on all three targets. It
computes repeated subexpressions once per recipe, then checks the
composition against the source meaning. For example, RV64 rotate-left
uses a masked count in both arms. The emitter assigns that count a
home until its last use.

We kept the [R27 inventory](#r27-register-result-graphs) and the R28
bindings. A form counts once if at least one fixed binding works on
all targets. The new parameterized keys are excluded.

| Portable register results | R28 | R29 |
|---|---:|---:|
| Fixed bindings | 226 / 471 | 399 / 471 |
| Extracted forms | 126 / 231 | 171 / 231 |
| Integer inventory | 126 / 937 | 171 / 937 |

The generator inferred the ranges of 17 fields from Fiat probes,
including three AArch64 shifts. See [the bounds and their limits](../../docs/FUNCTIONS.md#late-bound-immediates).
The small-field table tries the one-instruction cover found for 7 at
each value in the lookup window. Each entry needs its own successful
encoding and equivalence check. The same table can serve several
source operations. Larger fields use the R28 register sequence.

### Eight-node emission

Use the [R28 harness](#r28-late-bound-integer-fields) with no argument
for the fixed graph, `imm` for four late-bound constants or `composed`
to replace two nodes with RV64 rotate-left and sh2add.uw. The latter
forces expansion on all targets. The numbers are median process CPU
nanoseconds per graph over nine rounds of 50,000 calls after warmup,
on one pinned logical CPU. Lookup resolves eight names on every call.
The ID path reuses those resolutions. Neither includes parsing,
startup, executable memory setup or execution.

| Graph | Target | IDs (ns) | Lookup (ns) | Bytes |
|---|---|---:|---:|---:|
| Fixed | x64 | 172 | 399 | 68 |
| Fixed | AArch64 | 155 | 348 | 92 |
| Fixed | RV64IM | 198 | 447 | 96 |
| Mixed | x64 | 173 | 357 | 72 |
| Mixed | AArch64 | 184 | 345 | 96 |
| Mixed | RV64IM | 154 | 370 | 88 |
| Composed | x64 | 474 | 636 | 152 |
| Composed | AArch64 | 427 | 703 | 184 |
| Composed | RV64IM | 467 | 655 | 184 |

The mixed graph occupied 90, 104 and 96 bytes in R28. Two shifts now
use direct encodings. The offset and multiplier still need registers.
The composition test measures the cost of extra instructions and
temporaries. We did not benchmark runtime against LLVM in this round.

The execution check compared 24,048 native x64, 24,288 QEMU AArch64
and 24,384 QEMU RV64IM results with the Fiat VM. It exercised every
small-field entry, out-of-range rejection and chains of 64 rotates.
Changing the Python hash seed reproduced the inventory and generated
tables byte for byte. The C header occupies 155,203 bytes. The name
index uses linear probing and compares the full key on each hit.

## R28. Late-bound integer fields

R28 kept the [R27 inventory](#r27-register-result-graphs) and its 471
fixed bindings. A form counts once if the same binding works on all
three targets. The new [parameterized keys](../../docs/FUNCTIONS.md#late-bound-immediates)
are excluded from these counts.

| Portable results | R27 | R28 |
|---|---:|---:|
| Fixed bindings | 197 / 471 | 226 / 471 |
| Extracted forms | 98 / 231 | 126 / 231 |
| Integer inventory | 98 / 937 | 126 / 937 |

All 197 portable bindings still compile. The deeper search found 28
more forms, including RV64 word arithmetic and x64 partial-register
extensions. The graph covers 54.5% of the extracted forms and 13.4%
of the integer inventory. A result on any one target exists for 187
forms. These counts describe register values only.

All 14 selected immediate families compile on all three targets. The
first search missed three RV64 word shifts on x64 and AArch64. Treating
a five-bit count as a full register allowed the solver to choose 32,
which the source encoding excludes. Restricting both expressions to
the field and composing previously proved results recovered all three.

For example, the search implemented RV64 `srliw` on AArch64 by clearing
the upper word, shifting right and sign extending the low word. It chose
an arithmetic shift. The first two instructions guarantee a clear sign
bit, so that choice works even for a logical source shift. Here `x10`
holds the count.

```text
lsl x9, x9, 32
lsr x9, x9, 32
asrv x9, x9, x10
lsl x9, x9, 32
asr x9, x9, 32
```

One local offline run took 142 seconds and generated an 82,762-byte
header. The source field widths and target profiles are manual.
Operand order and instruction sequences come from search. No solver
runs during emission.

The table uses the R27 warm C harness. Run the same benchmark with
`imm` as its argument to replace four nodes with late-bound fields.
Times are medians in nanoseconds for eight nodes. They include allocation
and emission. The lookup columns resolve the eight names on each call.
Input construction, text parsing, startup and execution are excluded.

| Target | Fixed IDs | Fixed lookup | Mixed IDs | Mixed lookup | Mixed bytes |
|---|---:|---:|---:|---:|---:|
| x64 | 265 | 669 | 275 | 765 | 90 |
| AArch64 | 289 | 740 | 248 | 688 | 104 |
| RV64IM | 298 | 746 | 280 | 693 | 96 |

With concurrent regeneration and site checks, ID medians ranged from
292 to 377 ns. Name resolution brought the slowest median to 1,071 ns.
Resolve names once when compiling many graphs.

The execution check ran 7,696 x64, 6,160 AArch64 and 6,848 RV64IM
comparisons against the Fiat VM. It sampled boundary and interior
values for each family and rejected values immediately outside each
range. The equivalence checks apply to register results. Constant
materialization, register allocation and binary encodings still rely on
execution tests. We did not measure runtime against LLVM in this round.

## R27. Register result graphs

[Graph syntax, C interface and proof limits](../../docs/FUNCTIONS.md#compiling-register-results-across-isas).

The generator read all 1,187 meanings attached to the three loaded
libraries. The inventory excludes rules without meanings. It includes
floating point, system, memory and control flow forms. For a narrower
count we kept all 937 forms whose typed register captures use only the
integer file or its slices, including forms with no register captures.
This conservative denominator retains unsupported cases. It includes
system operations and excludes mixed register classes.

### Coverage

Each row counts source forms. The three target columns count a form
once if any sampled binding of its result compiled there. The last
column requires the same binding to work on all three targets. Aliases
remain distinct. This measures the availability of register results,
not the fraction of machine instructions that can be emulated.

| Source | All meanings | Integer filter | Extracted | x64 | AArch64 | RV64IM | All three |
|---|---:|---:|---:|---:|---:|---:|---:|
| x64 | 306 | 262 | 79 | 61 | 47 | 36 | 35 |
| AArch64 | 611 | 503 | 64 | 39 | 51 | 27 | 25 |
| RV64 | 270 | 172 | 88 | 51 | 44 | 58 | 38 |
| Total | 1187 | 937 | 231 | 151 | 142 | 121 | 98 |

At least one target could produce a result for 182 forms. All three
could do so for 98 (10.5% of the integer filter). Counting individual
bindings instead gives 471 extracted values. Of these, 357 compiled on
x64, 251 on AArch64, 278 on RV64IM and 197 on all three. The generator
tried -1, 0, 1, 7, 31, 32 and 63 for a single immediate capture and
kept legal instances. A hit for one immediate says nothing about the
remaining range. Unsupported results include 64-bit population count,
several rotations and operations with more than two inputs.

[The comparison script](dag.py) checked the same instances against the
16 binary operators in R26, copies, both input orders, repeated inputs
and the same literal sample. Right and left shifts require constant
counts in R26. We found 179 matches to one R26 expression. Of the 197
portable R27 results, 68 fell outside that sample. The union has 247
instances. This comparison leaves out multi-statement R26 programs and
other constants. R27 has no automatic fallback to the R26 grammar.

### What the search discovered

| Requested result | x64 | AArch64 | RV64IM |
|---|---|---|---|
| RV64 signed less than | cmp, setl, and 1 | cmp, cset.lt | slt |
| RV64 AND-NOT | swap inputs, and, xor | bic | swap inputs, and, xor |
| AArch64 count trailing zeros | unavailable | rbit, clz | unavailable |
| Low word with high bits cleared | mov eax, eax | lsl 32, lsr 32 | slli 32, srli 32 |

The target profiles are handwritten subsets. In particular they exclude
optional BMI and RISC-V bit manipulation instructions. The flag search
chooses from compare/test writers and conditional-set readers. The
source keys, argument dependencies, operand permutations and value
matches come from the loaded meanings. The fixed scratch binding is
checked against a distinct-register binding before selection. Proofs
cover local results under that convention. The search makes no
optimality claim. The solver limit is 250,000 resource units per check.

### Warm host time

The [C benchmark](dag.c) emits prefixes of a mixed-source graph with
shared values. Its first four nodes are [shared.dag](../../examples/meaning/shared.dag).
The table shows median process CPU nanoseconds across nine samples of
50,000 calls after one warmup. GCC 14.2 at -O3, Linux on a Xeon Platinum
8573C, one pinned logical CPU. The final timing column resolves all
eight keys by name on every call. Other timing columns reuse the IDs.
All include validation, last-use analysis, register assignment and
emission. They exclude input construction, CLI startup, text parsing,
executable memory setup and running the result.

| Target | 1 node | 2 nodes | 4 nodes | 8 nodes | 8 with lookup | 8-node bytes |
|---|---:|---:|---:|---:|---:|---:|
| x64 | 49 | 58 | 84 | 156 | 455 | 68 |
| AArch64 | 57 | 63 | 92 | 155 | 385 | 92 |
| RV64IM | 95 | 110 | 141 | 211 | 441 | 96 |

The emitter reuses the accumulator for consecutive nodes and keeps
shared results in four other caller-saved registers before spilling.
Before forwarding the accumulator, the same eight-node graphs occupied
98, 132 and 136 bytes respectively. Runtime against LLVM was not measured
in this round. Register assignment and the fixed scratch pair leave
extra moves in the generated code.

### Reproduction

Use the R26 Linux cross tools, Python with z3-solver 5.5.0.0 and the
repository root. The CSV records the source binding, register input
order, selected sequences and rejection reasons for unsupported forms.

```sh
make meaning-dag-check
python3 tools/function_dag.py --csv build/dag.csv > build/dag.h
cmp build/dag.h tools/fm/function_dag.h
python3 benchmarks/meaning/dag.py
cc -std=c99 -O3 -Iports/c/include benchmarks/meaning/dag.c -Lbuild -lmeaning -o build/dag-bench
LD_LIBRARY_PATH=build taskset -c 2 build/dag-bench
```

One local regeneration took 38 seconds and produced a 73,926-byte C
header. Changing the Python hash seed reproduced the header and CSV
byte for byte. The solver and search run only during regeneration.

The [execution check](../../tests/meaning_dag_check.py) compares native
x64 and QEMU AArch64 and RV64IM with the concrete Fiat VM. Each
target runs every advertised result, 24 mixed graphs and three
pressure cases up to 64 nodes, each on 16 inputs. The run passed
6,144, 4,448 and 4,880 comparisons respectively. This oracle shares
the instruction specifications with the generator.

## R26. Direct compilation

[API and ownership](../../docs/MEANING_API.md#direct-machine-code).
All five hosts compiled the same module, maximum literal, guarded
buffer and disjoint map to byte-identical code on all three targets.
The direct check also constructs the three-function, eight-byte XXH64
kernel in Python and compares it with the existing text fixture.
Execution checks use 1,024 deterministic inputs per target, native x64
and QEMU for the two cross targets. These are differential checks.
The new frontend and loop expansion have no whole-program SMT proof.

### Builder costs

Warm nanoseconds per function for `x = x * 9; return x + k`. The prepared
path reuses the validated IR, including its liveness metadata. The tree
path validates and lowers an existing host tree. Both use k = 11.
Fresh construction varies k over 0 through 127 and includes building
the host objects and producing the bytes. Borrowed C++ uses a fixed
two-statement capacity. The other C++ measurements use owning trees.

| Host | Path | x64 | AArch64 | RV64IM |
|---|---|---:|---:|---:|
| C | prepared | 87.2 | 76.5 | 70.8 |
| C | tree | 187.0 | 180.7 | 172.5 |
| C | fresh | 187.9 | 181.1 | 173.3 |
| C++ | prepared | 83.4 | 71.6 | 76.6 |
| C++ | tree | 251.3 | 247.5 | 236.3 |
| C++ | fresh | 676.4 | 664.6 | 657.9 |
| C++ | borrowed | 191.7 | 185.0 | 181.8 |
| Rust | tree | 362.3 | 345.9 | 346.5 |
| Rust | fresh | 455.7 | 456.5 | 446.3 |
| TypeScript | tree | 3267.6 | 3289.5 | 3214.0 |
| TypeScript | fresh | 3680.6 | 3476.8 | 3475.4 |
| Python | tree | 15547.9 | 14834.7 | 15268.5 |
| Python | fresh | 19409.0 | 18934.6 | 18805.6 |

Each entry is the median of three serial runs on one pinned logical CPU
(Xeon Platinum 8573C). Each run discards a warmup and takes nine samples.
C, C++ and Rust use 100,000 calls per sample, Python and Node use 10,000.
C and C++ measure process CPU time. Other ports use elapsed time. The
library and adapters are loaded before timing. Measurements exclude
linking, executable memory setup and running the compiled code. Timing
varied under concurrent load. The scalar results do not bound the cost
of a module or a long block.

The native library and callers used Clang 19.1.7 at -O3. Other hosts were
Rust 1.85.1, Python 3.12.14 and Node 24.22.3. Rust used rustc directly
with the existing crate's unsigned_is_multiple_of feature enabled.
With a current Rust toolchain and Node headers installed, run

```sh
make CC=clang meaning-compile-check
CC=clang CXX=clang++ taskset -c 3 sh benchmarks/meaning/builders.sh
taskset -c 3 python3 benchmarks/meaning/calls.py --trials 13 --repeat 8000
python3 benchmarks/meaning/calls_fuzz.py
```

### Machine code and runtime

The existing calls harness measures the shared emitter against Clang
-O2. Take the median within each run, the median of the three paired
runtime ratios for each function, then the geometric mean across
functions. Values above one are slower. The last column sums function
bytes across the 16 kernels for Fiat and Clang respectively. Emulated
ratios describe this QEMU workload only.

| Execution | Original four | R22 | R23 | R24 | R25 | All 16 | Bytes |
|---|---:|---:|---:|---:|---:|---:|---:|
| Native x64 | 1.043 | 0.977 | 0.960 | 1.150 | 1.140 | 1.049 | 1851 / 2551 |
| QEMU AArch64 | 1.108 | 0.967 | 0.916 | 1.021 | 0.946 | 0.993 | 1508 / 1392 |
| QEMU RV64IM | 1.033 | 0.986 | 0.894 | 1.222 | 1.160 | 1.045 | 2180 / 1032 |

On x64 the R25 selector took 4.161 ns on zig against 3.218 ns for
Clang in a single local control run. The new median paired ratio was
0.996. Zig grew from 47 to 209 bytes against Clang's 195. The speed
policy can duplicate a straight-line select body when a mask bounds
the countdown by seven and the repeated bodies occupy at most 224
bytes before branches. The zero guard stays in place. After k updates
an equality test exits exactly when the original count is k. The body
preserves that count. This applies to sparse masks too. Smaller signed
compare literals and short forward jumps reduce the expansion.
Size mode retains the compact loop.

The expansion thresholds are hand-set. The compiler still uses the
induced rules for each step. This experiment does not identify a
specific microarchitectural cause for the earlier slowdown. The
native overall ratio met 1.10, but two individual suites missed.
Bounce measured 1.401 and stridepick 1.323. The eight-byte XXH64
case measured 0.926 and used 131 bytes against 135 for Clang.

## R25. Induced rules

[Search bounds and proof limits](../../docs/FUNCTIONS.md#discovering-rules-for-conditional-steps).
The new cases in `6cda130` predate the generator. On x64 drift uses a
negative displacement, stridepick combines a multiply and subtract
into one indexed address, and foldbits combines two XORs. The generator
does not read the corpus. At least one rule fired in 6/16 modules on
x64, 4/16 on AArch64 and 9/16 on RV64IM. Among the three new programs
the counts were 3, 2 and 3 respectively. None of the 16 exercised the
fixed-point shortcut. A separate test with a conditional OR reduced
a bounded countdown from 99 to 38 bytes on x64.

Each cell reports runtime relative to ordinary Clang -O2 and total
Fiat bytes. The leaf policy admits one operation per cover. The chain
policy admits two operations and the recurrence shortcut. Both retain
R24 fallback. Only x64 ran natively.

| Suite and target | R24 | Leaf | Chain | Combined | Clang bytes |
|---|---:|---:|---:|---:|---:|
| R24 x64 | 1.217 / 226 | 1.258 / 196 | 1.225 / 226 | 1.312 / 196 | 554 |
| Fresh x64 | 1.380 / 257 | 1.238 / 224 | 1.098 / 220 | 1.033 / 193 | 652 |
| R24 AArch64 QEMU | 1.100 / 204 | 1.017 / 192 | 1.083 / 204 | 1.071 / 192 | 244 |
| Fresh AArch64 QEMU | 0.994 / 224 | 0.945 / 212 | 0.934 / 224 | 0.955 / 212 | 304 |
| R24 RV64IM QEMU | 1.136 / 236 | 1.161 / 224 | 1.152 / 236 | 1.193 / 224 | 128 |
| Fresh RV64IM QEMU | 1.200 / 288 | 1.192 / 272 | 1.175 / 276 | 1.217 / 264 | 148 |

The native R24 suite missed 1.10×. Bounce improved from 15.500 to
13.894 ns, still behind Clang at 9.066 ns. Zig went from 3.129 to
4.172 ns despite shrinking from 59 to 47 bytes. The combined and
leaf policies emit the same code for these three kernels. Differences
between those timings indicate measurement noise. The original four,
R22 and R23 suites ran at 1.059×, 0.975× and 0.966× on x64.

| Median warm CPU ns | Scalar emit / parse + emit | Original modules | R24 loops | Fresh loops |
|---|---:|---:|---:|---:|
| x64 | 45 / 406 | 544 / 1888 | 133 / 1043 | 152 / 992 |
| AArch64 | 40 / 396 | 456 / 1778 | 180 / 982 | 200 / 1070 |
| RV64IM | 44 / 419 | 525 / 1824 | 161 / 989 | 184 / 1047 |

One offline generation took 32.1 s elapsed and produced a 12,164-byte
C header with 56 guarded instruction matches, 14 encoding families
and 34 stable updates. No solver runs during compilation.

Use the [R24 protocol](#r24-factoring-and-pairing) with baseline
`47263fd`, replacing `factor` with `leaf` and `pair` with `chain`.
Each program ran in three policy orders with 11 runtime trials and
five batches of 5,000 compilations per round. Aggregate the medians
per program across rounds and take the geometric mean of the ratios.
The compiler ran on a pinned Xeon Platinum 8573C logical CPU alongside
other checks. Clang was 19.1.7. QEMU 10.0.13 timings include emulation.

## R24. Factoring and pairing

[Rules, cost heuristic and proof limits](../../docs/FUNCTIONS.md#factoring-a-recurrence).
The three holdouts frozen in `3f1629b` cover a conditional scramble,
a threshold adjustment followed by a shift and a step with unrelated
arms. Together with the earlier loops they exercise seven pure helpers.
All three targets factored five of seven and paired two. CRC and bounce
used two copies. Collatz and zig kept their original single steps.

### Runtime and size

Each cell gives the geometric mean runtime ratio to ordinary Clang
-O2 followed by total Fiat bytes. The baseline runs the R23 compiler
at `2abb3c7`. The pair control forces two copies without factoring.
The default enables factoring and lets the cost heuristic choose one
or two copies. Only x64 ran natively.

| Suite and target | R23 | Factor only | Forced pair | Default | Clang bytes |
|---|---:|---:|---:|---:|---:|
| CRC, tent, xtime · x64 | 1.425 / 207 | 1.101 / 198 | 1.188 / 391 | 1.046 / 239 | 570 |
| Same · AArch64 QEMU | 0.991 / 172 | 0.986 / 168 | 0.957 / 316 | 0.973 / 204 | 280 |
| Same · RV64IM QEMU | 1.048 / 208 | 0.934 / 208 | 0.993 / 388 | 0.966 / 256 | 152 |
| Fresh · x64 | 1.715 / 188 | 1.376 / 172 | 1.542 / 379 | 1.298 / 226 | 554 |
| Fresh · AArch64 QEMU | 1.030 / 160 | 1.023 / 156 | 0.985 / 308 | 1.027 / 204 | 244 |
| Fresh · RV64IM QEMU | 1.196 / 184 | 1.159 / 180 | 1.133 / 356 | 1.132 / 236 | 128 |

The earlier R23 measurement on CRC, tent and xtime was 1.366×.
This comparison reruns the baseline with the expanded harness.
On native x64 the new policy took 13.767 ns for CRC, 5.732 ns for
tent and 3.700 ns for xtime. Clang took 13.566, 5.259 and 3.573 ns.
The largest new gap was bounce at 14.514 ns versus 8.692 ns.
The default still uses 104 more bytes than Clang on the three older
RV64IM loops. QEMU timings include translation overhead.

The original four and R22 holdouts kept the same bytes in the
default policy. Their respective runtime ratios were 1.037 and 0.949
on x64, 1.084 and 0.978 on AArch64, and 1.011 and 0.888 on RV64IM.
Differences on unchanged code illustrate timing noise.

### Warm compilation

Median CPU ns for emission / parsing plus emission. The last column
gives parsing plus emission for the original four modules in a separate
seven-round comparison. Each round alternated R23 and R24 in batches
of 20,000 compilations and checked byte identity.

| Target | Scalar | Original modules | CRC, tent, xtime | Fresh | Separate R23 → R24 |
|---|---:|---:|---:|---:|---:|
| x64 | 50 / 398 | 569 / 1964 | 148 / 1040 | 130 / 1017 | 1877 → 1893 |
| AArch64 | 39 / 393 | 439 / 2028 | 179 / 1083 | 158 / 1001 | 1810 → 1847 |
| RV64IM | 48 / 402 | 557 / 1868 | 162 / 1023 | 158 / 1032 | 1897 → 1915 |

AArch64 exceeded the 2 µs target in the main measurement. All targets
cleared it in the separate comparison. All 20 scalar and ranking cases
kept their bytes. The scalar column uses the first 17 cases.

### Reproduction

Use the [R23 environment](#r23-pure-helpers-in-loops). Pin one logical
CPU. Other checks ran concurrently. Run the four policies in three
orders (baseline, factor, pair, default then reverse then pair, baseline,
default, factor). Each run takes the median of five compilation batches
and 11 runtime trials of 32,768 calls. Reduce each program and
implementation to its median across runs before computing ratios.
The `direct` CSV label with `--baseline` denotes the old default.

```sh
git worktree add --detach ../r23-base 2abb3c7
make -C ../r23-base build/fiatm
make build/fiatm
python3 benchmarks/meaning/calls_fuzz.py
taskset -c 4 python3 benchmarks/meaning/calls.py --policy direct --baseline ../r23-base --trials 11 --repeat 5000
for policy in factor pair both
do
    taskset -c 4 python3 benchmarks/meaning/calls.py --policy "$policy" --trials 11 --repeat 5000
done
taskset -c 4 python3 benchmarks/meaning/paired.py ../r23-base --speed-only --repeat 8000
```

## R23. Pure helpers in loops

[Eligibility and verification](../../docs/FUNCTIONS.md#pure-helpers-and-countdown-loops).
The four original programs and three R22 holdouts are unchanged. Three
additional programs were frozen in `fd46882` before implementing R23.
They exercise a CRC update, tent map and finite-field doubling. These
small recurrences test generalization within the chosen control-flow shape.

Use the [R22 measurement method](#r22-bounded-inlining) with Clang
19.1.7, a pinned Xeon Platinum 8573C logical CPU and three rotated
policy orders. Other checks ran concurrently. Use a separate checkout
for the real R22 baseline. In this comparison the CSV label `direct`
with `--baseline` means the old checkout's default optimizer.

```sh
git worktree add --detach ../r22-base b670dd5
make -C ../r22-base build/fiatm
make build/fiatm
python3 benchmarks/meaning/calls_fuzz.py
taskset -c 4 python3 benchmarks/meaning/calls.py --policy direct --baseline ../r22-base --trials 15 --repeat 6000
for policy in branch select both size
do
    taskset -c 4 python3 benchmarks/meaning/calls.py --policy "$policy" --trials 15 --repeat 6000
done
taskset -c 4 python3 benchmarks/meaning/paired.py ../r22-base --speed-only --repeat 8000
```

Runtime is the geometric mean of per-program time ratios to ordinary
freestanding Clang -O2. Each cell shows R22 → R23 speed. Only x64
ran natively. QEMU 10.0.13 results include translation overhead.

| Suite | x64 | AArch64 QEMU | RV64IM QEMU |
|---|---:|---:|---:|
| Original four | 1.051 → 1.054 | 1.108 → 1.040 | 1.020 → 1.048 |
| R22 holdouts | 1.810 → 1.015 | 1.422 → 0.962 | 1.442 → 0.871 |
| Three new loops | 6.274 → 1.366 | 3.234 → 0.969 | 3.847 → 0.994 |

| Native Collatz | Fiat ns | Clang ns | Fiat bytes |
|---|---:|---:|---:|
| R22 | 35.065 | 5.642 | 94 |
| Inline branches | 22.879 | 5.333 | 65 |
| Add conditional selection | 6.283 | 5.828 | 49 |
| Add bottom test | 5.637 | 5.136 | 45 |

Clang used 127 bytes for Collatz. Most of the improvement came from
removing the data-dependent branch. Native CRC, tent and doubling still
took 1.26×, 1.58× and 1.28× Clang respectively. Total code bytes for
the three new loops were 207/570 on x64, 172/280 on AArch64 and
208/152 on RV64IM (Fiat/Clang). The old holdouts took 171/220,
208/120 and 284/168 bytes. Code size still needs work on both RISC targets.

Warm median CPU ns for emission / parsing plus emission, excluding
process startup and I/O. The scalar column covers the first 17 paired
cases. All 20 paired programs kept identical bytes on all three targets.

| Target | Scalar | Original modules | R22 holdouts | New modules |
|---|---:|---:|---:|---:|
| x64 | 48 / 404 | 593 / 1932 | 226 / 1264 | 138 / 1050 |
| AArch64 | 38 / 378 | 451 / 1734 | 184 / 1131 | 159 / 988 |
| RV64IM | 48 / 394 | 507 / 1806 | 186 / 1110 | 145 / 974 |

## R22. Bounded inlining

The [optimizer](../../docs/FUNCTIONS.md#call-optimization) treats the
entry and its transitive scalar helpers as one candidate. No source
annotation or benchmark identifier guides expansion. R21's four kernels
are unchanged. Three more were committed in `e81a9ab` before optimizer
work. FNV-1a consumes four bytes through a repeated helper. Cantor pairing
uses nested helpers with inputs restricted to 31 bits. A bounded Collatz
loop calls a branching helper. All seven run against ordinary freestanding
Clang `-O2` and the same C source with helper inlining disabled.

### Reproduction

Use the R21 revision `7d89321` in a separate checkout. The driver builds
the R21 batch compiler and checks it against the R21 CLI when given
`--baseline`. Without this option, `direct` disables both optimizations
in the current build. The other policies use the current implementation.
Run the following from the repository root. Pick an available CPU.

```sh
git worktree add --detach ../r21 7d89321
make -C ../r21 build/fiatm
make build/fiatm
python3 benchmarks/meaning/calls_fuzz.py
taskset -c 4 python3 benchmarks/meaning/calls.py --policy direct --baseline ../r21 --trials 15 --repeat 6000
for policy in allocate inline both size
do
    taskset -c 4 python3 benchmarks/meaning/calls.py --policy "$policy" --trials 15 --repeat 6000
done
taskset -c 4 python3 benchmarks/meaning/paired.py ../r21 --speed-only --repeat 8000
```

Measurements used the [R21 host and methodology](#r21-direct-scalar-calls)
with three runs in different policy orders. Each timing below uses the
median of three per-program medians. Each run takes five batches of 6,000
compilations per module and 15 execution trials of 32,768 calls per
implementation. Runtime ratios divide each program's median by its
contemporaneous Clang median, then take the geometric mean. A fresh R21
comparison matters because host load and linked code layout changed.
Other checks ran concurrently. The compiler used a pinned logical CPU.
Small differences are noisy, especially under emulation.

### Runtime results

Each cell gives Fiat / Clang followed by Fiat / Clang with helper
inlining disabled. Only x64 ran natively. QEMU 10.0.13 timings include
translation overhead and cannot predict hardware performance.

| Four R21 programs | x64 | AArch64 QEMU | RV64IM QEMU |
|---|---:|---:|---:|
| R21 | 2.012 / 1.239 | 1.618 / 1.091 | 1.723 / 0.782 |
| Allocation only | 2.029 / 1.242 | 1.583 / 1.022 | 1.695 / 0.744 |
| Inlining only | 1.173 / 0.736 | 1.038 / 0.688 | 1.030 / 0.457 |
| Both, speed | 1.051 / 0.633 | 0.955 / 0.671 | 1.056 / 0.470 |
| Both, size | 1.052 / 0.645 | 1.261 / 0.968 | 1.445 / 0.636 |

| Three held-out programs | x64 | AArch64 QEMU | RV64IM QEMU |
|---|---:|---:|---:|
| R21 | 4.496 / 1.650 | 2.275 / 1.199 | 2.608 / 0.739 |
| Allocation only | 4.521 / 1.693 | 2.328 / 1.220 | 2.493 / 0.699 |
| Inlining only | 1.883 / 0.699 | 1.405 / 0.761 | 1.436 / 0.402 |
| Both, speed | 1.949 / 0.623 | 1.427 / 0.795 | 1.386 / 0.381 |
| Both, size | 1.950 / 0.603 | 1.975 / 1.056 | 2.071 / 0.581 |

Inlining eliminated the largest part of the native gap. The combination
met the 1.10× goal on the original suite. Allocation alone gave no clear
runtime gain. The combined allocator reduced original x64 code from
608 bytes with inlining alone to 530 by reusing dying inputs across
former call boundaries. Across the held-out set, adding allocation to
inlining gave smaller code but no consistent runtime gain.

| Native x64 ns/call | R21 | Both, speed | Clang | Clang noinline |
|---|---:|---:|---:|---:|
| SplitMix64 pair | 6.355 | 2.621 | 2.372 | 5.858 |
| Murmur finalization | 6.914 | 2.438 | 2.378 | 6.026 |
| Nested LCM | 311.755 | 318.092 | 271.768 | 301.034 |
| XXH64 eight bytes | 4.687 | 2.411 | 2.621 | 2.867 |
| FNV-1a four bytes | 11.718 | 2.021 | 1.686 | 6.760 |
| Cantor pairing | 5.018 | 1.345 | 1.345 | 3.461 |
| Bounded Collatz | 34.540 | 34.666 | 5.614 | 16.645 |

LCM and Collatz retain calls. The latter takes 6.17× ordinary Clang,
including a substantial gap to the noinline control. A useful next
experiment is a bounded branch-aware expansion with a loop-carried
value, measuring branch layout and unrolling separately. The original
four-program result does not generalize to arbitrary control flow.

### Compilation and size

Speed-mode times in ns are warm process medians. Text includes parsing,
allocation, emission and linking. The original scalar columns use the
median of three paired suite medians across 17 functions. All 20 scalar
and ranking cases on each ISA retained identical bytes in every run.
Module columns use the four R21 programs and count entire images.

| Target | Scalar emit | Scalar text | Module emit | Module text | Held-out module text |
|---|---:|---:|---:|---:|---:|
| x64 | 47.6 | 420.6 | 562.8 | 1,871 | 1,480 |
| AArch64 | 44.8 | 407.7 | 471.3 | 1,830 | 1,369 |
| RV64IM | 48.1 | 413.4 | 513.5 | 1,964 | 1,288 |

The medians met the 100 ns scalar emission, 500 ns scalar text and
2 µs module text goals. Individual programs can exceed those budgets.
Size mode measures two layouts and took 2.20–2.26 µs per original module.

| Total bytes | R21 | Both, speed | Both, size | Clang |
|---|---:|---:|---:|---:|
| x64 original | 641 | 530 | 530 | 555 |
| AArch64 original | 752 | 692 | 680 | 444 |
| RV64IM original | 1,104 | 1,156 | 1,032 | 436 |
| x64 held-out | 327 | 220 | 211 | 220 |
| AArch64 held-out | 316 | 244 | 236 | 120 |
| RV64IM held-out | 348 | 312 | 268 | 168 |

Size mode beat R21 on all three ISAs. Speed mode grew original RV64IM
code by 52 bytes as expanding repeated helpers duplicated wide literal
construction. The size comparison avoids that trade when requested.
The compact encodings still trail Clang on both RISC targets.


## R21. Direct scalar calls

The [module language](../../docs/FUNCTIONS.md#direct-scalar-calls) gives
the backend control of every call, frame and branch inside a program.
The C runner invokes the raw image at offset zero. Clang builds the
runner and the comparison objects. No Clang pass touches the generated
image. R20 (`144b710`) rejects the module syntax.

The first three [programs](calls/) and their [C controls](calls/ref.c)
were fixed in `627485c` before adding call lowering. They compute the XOR
of two consecutive SplitMix64 outputs, the low half of MurmurHash3 x64
128-bit finalization after the length XORs and a two-stage LCM with
wrapping products, respectively. The LCM calls a helper twice, which
itself conditionally invokes Euclid's loop. A fourth program computes
the complete XXH64 of one little-endian eight-byte word with a seed.
Its C and interpreted results also matched the system XXH64 library on
1,024 pairs. These are small scalar kernels. They do not measure a full
streaming hash, compression library or application.

Run from the repository root with Clang, LLD, llvm-nm and Linux
user-mode QEMU for non-native targets. Use a separate R20 checkout
for the paired comparisons.

```sh
make build/fiatm
python3 benchmarks/meaning/calls.py --trials 15 --repeat 15000
python3 benchmarks/meaning/ports.py --calls
for suite in original heldout coupled
do
    python3 benchmarks/meaning/paired.py ../r20 --suite "$suite" --speed-only --repeat 10000
done
```

### Compilation and code size

Measurements used one pinned Xeon Platinum 8573C logical CPU, Clang
19.1.7 and a hot C process. Each program uses two or three functions.
The first column of times includes allocation, emission and linking from
parsed input. Text includes parsing too. Both exclude process startup,
file I/O and mapping executable memory. Each cell is the median across
four program medians, each from five batches of 15,000 compilations.
Code sizes sum raw bytes or the sizes of defined function symbols,
including helpers and excluding inter-symbol padding. The two Clang
columns use freestanding `-O2` and the same flags with `noinline` on
helpers. Both allow tail calls.

| Target | Emit ns/module | Text ns/module | Fiat bytes | Clang bytes | Clang noinline bytes |
|---|---:|---:|---:|---:|---:|
| x64 | 386 | 1,681 | 641 | 555 | 512 |
| AArch64 | 349 | 1,577 | 752 | 444 | 568 |
| RV64IM | 356 | 1,625 | 1,104 | 436 | 600 |

The scalar retention gate was under 100 ns parsed and 500 ns from
text on the original 17 functions. Four alternating pairs of batches
gave the medians below. All 204 comparisons across the 20 original
and ranking cases, 24 held-out cases and 24 coupled cases on three
targets produced identical bytes to R20.

| Target | R20 original emit/text ns | R21 original emit/text ns | R21 held-out emit/text ns | R21 coupled emit/text ns |
|---|---:|---:|---:|---:|
| x64 | 38.7 / 375.2 | 41.0 / 392.8 | 67.3 / 572.0 | 76.5 / 561.2 |
| AArch64 | 34.1 / 378.5 | 38.9 / 384.1 | 55.7 / 523.3 | 66.7 / 559.0 |
| RV64IM | 36.7 / 378.6 | 39.8 / 424.3 | 55.2 / 526.8 | 62.4 / 553.9 |

The larger suites missed 500 ns from text. New modules also cost more
per function than the original short leaves. The separate port driver
measures warm parsing and **interpretation**, including argument handling.
Medians across the four modules were C 1.17 µs, C++ 1.14 µs, Rust 4.02 µs,
TypeScript 19.71 µs and Python 109.96 µs. Rust includes decimal result
formatting. Each host also checks the expected CLI output separately.

### Execution

The runner checks 1,024 inputs per kernel against both controls plus
1,024 six-argument stress cases and 1,024 long-range calls through a
16-level chain per ISA. It rotates the order of three timed implementations
over 15 rounds of 32,768 indirect entry calls with a common input stream.
The table reports median CPU ns/call for native x64.

| Kernel | Fiat | Clang | Clang noinline |
|---|---:|---:|---:|
| SplitMix64 pair | 5.686 | 2.373 | 6.355 |
| Murmur finalization | 6.021 | 2.388 | 5.711 |
| Nested LCM | 280.117 | 241.546 | 255.930 |
| XXH64 eight bytes | 4.350 | 2.601 | 4.016 |

| Execution environment | Geometric mean Fiat / Clang | Fiat / Clang noinline |
|---|---:|---:|
| Native x64 | 1.850× | 1.028× |
| AArch64 under QEMU 10.0.13 | 1.638× | 0.989× |
| RV64IM under QEMU 10.0.13 | 1.645× | 0.780× |

Only the native row measures target hardware. The other rows include
translation and emulator overhead. The difference between Clang modes
motivates a bounded inlining experiment. Inlining also affects constant
propagation, register allocation and scheduling, so the ratios cannot
be attributed solely to call overhead. Code size grew on all targets.
On RV64IM the eight-byte XXH64 alone used 460 bytes against Clang's
144. Inspect constant construction and literal pools before expanding
the call optimizer.

## R20. Two-buffer maps

The [cases](systems_cases.h) and [freestanding C references](systems_ref.c)
were frozen in `e58db11` before selector changes. This measures byte loops
compiled with Clang 19 -O2, with builtins and libc calls disabled. It does
not measure optimized system libc. Copy has a restrict contract. Move and
parity preserve snapshot semantics even for overlapping inputs. The
[language guide](../../docs/FUNCTIONS.md#two-buffer-maps) describes the
ABI, proof boundaries and caller obligations.

R19 (`e89feb6`) rejected all three functions on all targets. R20 emitted
all nine combinations. The offline generator checks memory dependencies
and traversal orders, then instantiates complete ABI-specific loops.
Regenerating and checking against the existing memory and ALU tables
took 17.3 s on one CPU. The generated header is 34,453 bytes and the
48 machine bodies total 7,875 bytes before descriptors and padding.
Online emission is a lookup and byte copy for this restricted grammar.

### Native systems results

On the Xeon Platinum 8573C VM each row below gives the geometric mean
of native x64 time divided by Clang time. Smaller is faster. Each case
uses the median of four process ratios. Each process alternates which
side runs first across seven timed batches and uses the median time
per side. Buffers are hot. Initialization is outside the timed region.
The total weights each legal length/layout/kernel combination equally.

| Kernel | Cases | Ratio |
|---|---:|---:|
| Copy | 73 | 1.065× |
| Move | 171 | 0.921× |
| XOR parity | 171 | 0.571× |
| All | 415 | 0.776× |

| Relationship | Cases | Ratio |
|---|---:|---:|
| Empty | 27 | 1.430× |
| Disjoint, nonempty | 192 | 0.985× |
| Same start, nonempty | 36 | 0.408× |
| Overlap, destination below source | 80 | 0.620× |
| Overlap, destination above source | 80 | 0.595× |

The aggregate passed 1.05×. Copy alone missed it. The largest
improvements were on overlapping data. The byte tail is expensive at
seven bytes. The following ratios aggregate legal layouts by length.

| Bytes | Copy | Move | Parity |
|---:|---:|---:|---:|
| 0 | 1.70× | 1.35× | 1.28× |
| 1 | 1.31× | 1.05× | 0.83× |
| 3 | 1.24× | 1.10× | 0.91× |
| 7 | 1.21× | 1.83× | 1.37× |
| 8 | 0.89× | 0.79× | 0.99× |
| 9 | 0.87× | 0.78× | 0.84× |
| 15 | 0.92× | 1.25× | 1.07× |
| 16 | 0.89× | 0.73× | 0.93× |
| 17 | 0.85× | 0.74× | 0.77× |
| 31 | 1.13× | 1.19× | 0.84× |
| 32 | 0.96× | 0.82× | 0.61× |
| 33 | 0.70× | 0.73× | 0.44× |
| 63 | 1.05× | 1.00× | 0.47× |
| 64 | 0.67× | 0.80× | 0.36× |
| 65 | 0.56× | 0.75× | 0.34× |
| 255 | 0.87× | 0.86× | 0.26× |
| 256 | 0.84× | 0.69× | 0.21× |
| 1024 | 1.09× | 0.79× | 0.20× |
| 4096 | 1.18× | 0.86× | 0.21× |

### Compilation and size

Warm median CPU ns per function using Clang 19 -O3 for the host.
Text includes validation through machine bytes in memory. Emission
starts at parsed records. Each process takes the median of four batches
of 10,000 calls. These are medians across four processes. Bytes are
R20 / Clang -O2. RV64IM has a substantial size penalty in speed mode.
Cross-target execution uses QEMU for correctness only.

| ISA | Kernel | Text | Emission | Bytes |
|---|---|---:|---:|---:|
| x64 | Copy | 183.4 | 4.7 | 125 / 145 |
| x64 | Move | 170.3 | 7.4 | 262 / 596 |
| x64 | Parity | 182.7 | 7.9 | 348 / 647 |
| AArch64 | Copy | 188.1 | 6.4 | 140 / 168 |
| AArch64 | Move | 174.5 | 7.8 | 292 / 388 |
| AArch64 | Parity | 183.9 | 7.5 | 388 / 476 |
| RV64IM | Copy | 177.9 | 6.4 | 128 / 36 |
| RV64IM | Move | 173.5 | 7.4 | 264 / 88 |
| RV64IM | Parity | 183.9 | 10.0 | 360 / 104 |

### Existing workloads

All 68 scalar functions and both streaming kernels compiled. Speed
mode produced identical scalar and streaming bytes across versions. Native time
relative to Clang used the same paired methodology as R19. The
streaming measurement increased by 2.3% relative to its R19 ratio.
Only the original suite includes sum.

| Workload | R19 | R20 |
|---|---:|---:|
| Original 20 | 1.012× | 1.022× |
| Original excluding sum | 1.021× | 1.031× |
| R18 held-out 24 | 1.093× | 1.094× |
| R19 coupled 24 | 1.263× | 1.225× |
| XXH64 and xor_words | 1.019× | 1.042× |

Each cell below gives R19 / R20 in warm CPU ns using four alternating
pairs of 6,000 calls. Both original targets held. The RV64IM coupled
set was just above 500 ns in R20.

| Suite | ISA | Text | Emission |
|---|---|---:|---:|
| Original | x64 | 384.0 / 375.4 | 42.9 / 40.2 |
| Original | AArch64 | 377.0 / 368.2 | 35.5 / 35.1 |
| Original | RV64IM | 386.2 / 378.9 | 43.5 / 43.0 |
| R18 | x64 | 480.7 / 482.4 | 63.8 / 62.8 |
| R18 | AArch64 | 472.1 / 460.9 | 52.9 / 51.6 |
| R18 | RV64IM | 465.9 / 457.0 | 52.6 / 52.0 |
| R19 | x64 | 510.8 / 498.0 | 75.5 / 72.9 |
| R19 | AArch64 | 499.1 / 490.6 | 61.2 / 62.5 |
| R19 | RV64IM | 499.2 / 500.2 | 64.3 / 58.9 |

### Reproduction

Build `build/fiatm` in both checkouts and run from R20. Pin timed runs
to one CPU. Repeat systems.py four times. Alternate the buffer command
between checkouts for four pairs. Each systems CSV records the two
pointers as offsets into one object, the length, both times and ratio.

```sh
make functioncheck
python3 benchmarks/meaning/systems.py --trials 7 --repeat 10000
for suite in original heldout coupled
do
  python3 benchmarks/meaning/paired.py ../r19 --suite "$suite" --repeat 6000 --speed-only
done
python3 benchmarks/meaning/runtime_pairs.py ../r19 > runtime.csv
python3 benchmarks/meaning/buffers.py --count 300 --repeat 500 --trials 7
```

## R19. Ordered recurrence discovery

The [new synthetic corpus](coupled.py) was frozen in `33af595` on
R18 (`78c4686`) before changing the selector. Six pairs contrast
the consumer reading the old or new producer value. Cases 12–17
exercise feedback, mixed operations, counter dependence and a live
counter. Cases 18–23 are controls. Offline discovery reads only
the training examples. The [proof and search description](../../docs/FUNCTIONS.md#ordered-coupled-updates)
explains the supplied three-component search space and its limits.

All 68 programs compiled on each target. In speed mode the new
transformation fired on the first 12 of 24 fresh cases and on
`held9` from the older 24. No other bodies changed. Size mode
preserved every baseline body. This is coverage of a synthetic
family, with no claim of prevalence in applications.

### Native x64 runtime

Each entry is elapsed time divided by Clang 19 -O2 time. Lower is
faster. Take the median of four alternating pairs per function and
the geometric mean across functions. Each scalar process uses seven
samples of 65,536 calls per side. Streaming uses 24 length/kernel
pairs across XXH64 and xor_words. The VM reported a Xeon Platinum
8573C. The original and streaming suites produced identical machine
bytes across versions, so differences there illustrate timing noise.

| Set | R18 | R19 |
|---|---:|---:|
| Original 20 | 1.026× | 0.994× |
| Original excluding sum | 1.040× | 1.005× |
| R18 held-out 24 | 1.091× | 1.088× |
| R19 fresh 24 | 3.068× | 1.256× |
| Fresh ordered cases 0–11 | 4.959× | 0.813× |
| Fresh negative cases 12–17 | 2.994× | 2.865× |
| Fresh controls 18–23 | 1.203× | 1.315× |
| Streaming | 1.046× | 1.018× |

The original suite met the 1.05× target. The fresh suite missed it.
The slowest fresh ratios were the live-counter exit and a producer
that reads the countdown variable. Both keep the original loop.
Only the original suite contains sum.

### Compilation and size

Host Clang 19 -O3, speed mode, one pinned CPU, four alternating pairs
of 6,000 calls. Take the median per function then the median across
functions. Times are warm CPU ns per function, R18 / R19. Text includes
parsing through final bytes in memory. Emission starts with parsed
records. The final column totals encoded bytes for R18 / R19 / Clang
-O2. AArch64 and RV64IM execution under QEMU checks correctness only.

| Suite | ISA | Text | Emission | Bytes |
|---|---|---:|---:|---:|
| Original | x64 | 413.5 / 436.0 | 46.0 / 53.2 | 424 / 424 / 804 |
| Original | AArch64 | 451.0 / 422.0 | 39.0 / 36.9 | 428 / 428 / 596 |
| Original | RV64IM | 429.2 / 412.9 | 50.7 / 51.9 | 484 / 484 / 552 |
| R18 held-out | x64 | 526.0 / 566.8 | 69.5 / 73.2 | 670 / 681 / 1950 |
| R18 held-out | AArch64 | 558.0 / 564.0 | 62.1 / 58.3 | 692 / 700 / 1420 |
| R18 held-out | RV64IM | 553.3 / 538.1 | 58.7 / 58.5 | 692 / 700 / 952 |
| R19 fresh | x64 | 567.0 / 570.5 | 74.1 / 81.5 | 715 / 927 / 1803 |
| R19 fresh | AArch64 | 556.8 / 562.4 | 66.0 / 73.5 | 764 / 924 / 1304 |
| R19 fresh | RV64IM | 561.8 / 542.4 | 69.8 / 68.8 | 772 / 932 / 1464 |

The original suite met both compilation goals. Direct emission stayed
below 100 ns on all three sets. Parsing pushed both held-out sets
above 500 ns. Removing loops increased fresh code size by 212 bytes
on x64 and 160 on each other target.

### Reproduction

Build `build/fiatm` in both checkouts. Run these commands from R19
with the R18 checkout in `../r18`. Pin timing commands to the same CPU.
Omit `--speed-only` to check repeated bytes for every rank mode.
For cross-version comparisons run the same R19 driver from each
checkout. The runtime CSV uses 0 for R18 and 1 for R19.

```sh
make functioncheck
python3 benchmarks/meaning/run.py --heldout --count 0 --repeat 500
python3 benchmarks/meaning/run.py --coupled --count 0 --repeat 500
for suite in original heldout coupled
do
  python3 benchmarks/meaning/paired.py ../r18 --suite "$suite" --repeat 6000 --speed-only
done
python3 benchmarks/meaning/runtime_pairs.py ../r18 > runtime.csv
python3 benchmarks/meaning/buffers.py --count 300 --repeat 500 --trials 7
```

Alternate the last command between checkouts for four pairs.
The scalar checks compare 1,024 inputs per function with Clang.
The generated tests include all eight ordered families across
the 64 trip counts. Neither search nor SMT runs during compilation.

## R18. Learning which loop updates can be separated

The evaluation set was frozen in `943b66d` before selector changes.
It contains 16 synthetic two-update loops and eight straight-line
controls. It measures generalization within this family. It cannot
establish application-wide performance. The generator only reads
training examples from `examples/meaning`.

On a Xeon Platinum 8573C VM, native x64 runtime relative to Clang 19
-O2 was measured in four alternating pairs. Each function uses the
median ratio across pairs, with seven samples of 65,536 calls per side
per process. The table gives geometric means. Smaller is faster.

| Programs | R17 | R18 |
|---|---:|---:|
| Original 20 | 1.016× | 1.026× |
| Original excluding sum | 1.025× | 1.034× |
| Held-out 24 | 2.255× | 1.081× |
| Nine transformed loops | 4.448× | 0.627× |
| Seven remaining loops | 2.422× | 2.592× |
| Eight straight-line controls | 0.986× | 0.927× |
| XXH64 and xor_words, 24 length/kernel pairs | 1.045× | 1.024× |

All functions compiled. Nine of 16 held-out loops used a partition on
each target. These were six independent accumulators and three shared
destinations. None did in R17. The other seven have cross-reads,
noncommuting updates or unsupported multiplication recurrences.
The held-out mean missed 1.05×. All original scalar functions, the
15 unchanged held-out bodies and both streaming kernels were byte
identical across versions. Their timing variation illustrates noise.
One streaming pair gave 1.013× and 1.059× before aggregation.

Warm median CPU ns per original scalar function with Clang 19 -O3 as
host compiler, speed mode. Each cell gives R17 / R18. Text includes
parsing through machine bytes in memory. The table uses the same
four-pair method as R17. The last two columns give total function
bytes in R17 / R18 / Clang -O2 order.

| Target | Text | Emission | Original bytes | Held-out bytes |
|---|---:|---:|---:|---:|
| x64 | 440.7 / 432.1 | 53.5 / 49.7 | 424 / 424 / 804 | 611 / 670 / 1950 |
| AArch64 | 412.1 / 440.7 | 42.2 / 45.1 | 428 / 428 / 596 | 660 / 692 / 1420 |
| RV64IM | 465.6 / 445.4 | 47.8 / 48.6 | 484 / 484 / 552 | 660 / 692 / 952 |

Both compilation thresholds held. Straight-line replacements cost
59 additional bytes on x64 and 32 on each other ISA. Size mode keeps
the loops. AArch64 and RV64IM execution under QEMU checks correctness.

To reproduce, use a separate R17 checkout at `0693822`, build
`build/fiatm` in each tree, and run from R18. Pin timed runs to one
CPU. The runtime CSV uses side 0 for the baseline and 1 for R18.

```sh
make functioncheck
python3 benchmarks/meaning/paired.py ../r17 --repeat 6000
python3 benchmarks/meaning/runtime_pairs.py ../r17 > runtime.csv
python3 benchmarks/meaning/run.py --heldout --count 0 --repeat 500
(cd ../r17 && python3 ../r18/benchmarks/meaning/run.py --heldout --count 0 --repeat 500)
python3 benchmarks/meaning/buffers.py --count 300 --repeat 500 --trials 7
```

For streaming, alternate the last command between checkouts four
times, taking the median ratio per length and kernel. The two scalar
sets use separate dispatchers. Each held-out function is compared
against Clang on 1,024 inputs per target. See the [partition
checks](../../docs/FUNCTIONS.md#partitioning-two-updates) for proof scope.

## R17. Text to bytes and bounded reductions

On the same Xeon Platinum 8573C VM, compare against the published R16
checkout (`7f2e0c7`). Pin the paired runs to one CPU.

```sh
python3 benchmarks/meaning/paired.py ../r16 --repeat 6000
python3 benchmarks/meaning/paired.py ../r16 --repeat 6000 --cc cc --opt=-O2 --speed-only
python3 benchmarks/meaning/run.py --count 1000 --repeat 500
python3 benchmarks/meaning/buffers.py --count 300 --repeat 300 --trials 7
```

Warm CPU ns per scalar function, Clang 19 -O3 host compiler, speed mode.
The same 20 functions and four alternating pairs as R16 each reparse
the original text inside the timed compilation loop. This includes
validation, allocation, selection, branch repair and machine bytes in
memory. File I/O, process startup and offline generation are excluded.

| Target | R16 text | R17 text | R17 emission only | Functions under 500 ns | Bytes R16 / R17 / Clang -O2 |
|---|---:|---:|---:|---:|---:|
| x64 | 1026.6 | 425.8 | 55.7 | 15/20 | 416 / 424 / 804 |
| AArch64 | 980.0 | 462.8 | 42.0 | 16/20 | 440 / 428 / 596 |
| RV64IM | 1106.3 | 444.4 | 52.5 | 15/20 | 496 / 484 / 552 |

With GCC 14 -O2, median text-to-bytes times were 417, 453 and 412 ns
in the same order. The Clang host build took up to 1.19 µs on individual
scalar functions. Larger programs including XXH64 remain outside that
budget. All five rank modes produced stable bytes across runs.

Native x64 elapsed time divided by Clang -O2, lower is faster. Take
the median ratio per function over four alternating pairs of the x64
part of `run.py` (`--count 50 --repeat 300`), then the geometric mean.
Each process uses seven samples of 65,536 calls per implementation.

| Functions | R16 | R17 |
|---|---:|---:|
| All 20 | 1.595× | 1.043× |
| Excluding only sum | 1.577× | 1.056× |
| Excluding all five changed bodies | 1.098× | 1.136× |

Only sum, sum63, subtract, stride and toggle changed bytes in speed
mode. For example, stride fell from 7.50× to 0.98×. The variation on
unchanged code gives a sense of timing noise. The remaining multiply
loop (fallback) and rolling still took 2.09× and 1.89× Clang time.
The separate native streaming run gave 1.037× over XXH64 and xor_words.
Cross-target execution under QEMU checks results. It cannot establish
native timing on AArch64 or RV64IM.

## R16. Bounded ranking and scalar emission

The same 20 scalar programs were compiled with R15 (`52077d7`) and
R16 on a Xeon Platinum 8573C Linux VM. The paired harness alternates
which checkout runs first. For each function it takes the median of
four batches of 6,000 calls, then the median across functions. It
checks repeated output for byte stability. The new batch driver also
compares traced and untraced bytes outside the timed loop.

```sh
git worktree add --detach ../r15 52077d7
taskset -c 4 python3 benchmarks/meaning/paired.py ../r15 --repeat 6000 >paired.csv
taskset -c 4 python3 benchmarks/meaning/paired.py ../r15 --repeat 6000 --cc cc --opt=-O2 --speed-only >gcc.csv
```

Use a CPU available to your process. The following medians are in ns
for the default speed objective. Each pair is R15 → R16. Both emitter
builds in the first table used Clang 19 -O3. Parsing includes the new
target-independent analysis. Emission includes register allocation,
selection, branch patching and writing the bytes on every iteration.

| Target | Original 17 | Three ranking cases | All 20 | Parse + emit |
|---|---:|---:|---:|---:|
| x64 | 128.5 → 56.5 | 248.0 → 89.6 | 133.1 → 56.6 | 1112.1 → 907.9 |
| a64 | 107.7 → 45.1 | 121.2 → 64.8 | 112.8 → 49.3 | 1060.1 → 899.8 |
| rv64im | 106.8 → 41.5 | 165.5 → 76.5 | 111.5 → 48.2 | 1000.1 → 980.2 |

GCC 14 -O2 also met the 100 ns target across the 20 functions. Its
medians were 132.3 → 59.5, 111.1 → 82.2 and 107.4 → 60.0 ns respectively.
For just the three ranking cases GCC took 129.7, 118.0 and 114.2 ns.
Individual functions can still exceed 100 ns. Front-end work accounts
for most of the elapsed time when compiling from text.

### Where time went

In a separate Clang -O3 experiment, bypassing the R15 planner took the
three ranking cases from 226 to 158 ns on x64, 125 to 88 on a64 and
279 to 173 on rv64im. This also changed the selected code. The all-20
medians with planning disabled were 138, 96 and 137 ns. The original
17 rarely enter the planner. Forcing R16 through general emission took
111, 92 and 129 ns across the 20. Restoring compact emission took 60,
50 and 76 ns in the same experiment. Each experiment used four batches
of 30,000 emissions. These are comparisons of builds, not additive
cycle costs. Machine load and compiler layout affect the measurements.

### Generated code

The execution harness used Clang -O2 as a reference. Run
`benchmarks/meaning/run.py --count 300 --repeat 100 --rank MODE` with
Python on each checkout for runtime and size. Use the paired harness
above for compiler timings. Times below are geometric means of native
x64 execution time divided by Clang's time. AArch64 and RV64IM ran
under QEMU for correctness. Byte counts are sums for the 20 functions.

| Mode | x64 bytes | a64 bytes | rv64im bytes | x64 scalar time | x64 buffer time |
|---|---:|---:|---:|---:|---:|
| speed | 416 | 440 | 496 | 1.590× | 1.000× |
| size | 402 | 440 | 496 | 1.642× | 1.043× |
| balanced | 407 | 440 | 496 | 1.538× | 1.104× |
| latency | 425 | 440 | 496 | 1.677× | 1.060× |
| throughput | 402 | 440 | 496 | 1.883× | 1.008× |
| Clang | 804 | 596 | 552 | 1.000× | 1.000× |

Speed mode without `sum` still took 1.544× on x64. Seven of 300
scalar outputs changed relative to R15. The RV64IM `parallel` choice
changed in every mode. On x64, balanced `rolling` lost nine bytes and
latency `parallel` gained nine. Speed mode x64 bytes were identical.

All 30 buffer outputs matched R15 exactly. The buffer command used
`buffers.py --count 200 --trials 7 --repeat 100 --rank MODE`. The three
speed runs measured 0.975×, 1.032× and 1.000×. The table uses their
median. Other modes have one run each. Identical bytes can yield
different timings. At 4096 bytes, XXH64 took about 348 ns on both
compilers, while XOR took 109 ns versus Clang's 90 ns. The main benefit
of R16 is compiler speed.

## R15. Ranking after register allocation

The scalar harness now includes [scale](../../examples/meaning/scale.meaning),
[parallel](../../examples/meaning/parallel.meaning) and
[rolling](../../examples/meaning/rolling.meaning). The first two put the
same multiplication on different dependency paths. The third feeds the
result back through a loop. These small cases exercise ranking directly.
XXH64 and XOR words remain separate buffer benchmarks.

```sh
for mode in speed size balanced latency throughput; do
  python3 benchmarks/meaning/run.py --rank "$mode" --count 1000 --repeat 80000
done
python3 benchmarks/meaning/buffers.py --rank size --count 500 --repeat 2000 --trials 5
python3 benchmarks/meaning/buffers.py --rank speed --count 500 --repeat 2000 --trials 5
```

The table compares the 20 scalar functions with Clang -O2. Times are
median nanoseconds to emit from parsed input, measured separately with
three batches of 20,000 emissions per function. The last columns give
aggregate text bytes. The runs used GCC 14.2 -O2 on a shared Xeon Platinum
8573C VM. Timing varied under load.

| Target | Speed ns | Size ns | Balanced ns | Speed bytes | Size bytes | Clang bytes |
|---|---:|---:|---:|---:|---:|---:|
| x64 | 170.9 | 171.6 | 169.6 | 416 | 402 | 804 |
| a64 | 133.1 | 138.4 | 143.4 | 440 | 440 | 596 |
| rv64im | 160.5 | 158.0 | 173.2 | 496 | 496 | 552 |

The 150 ns median target was met on AArch64 output only in this run.
Speed mode's native x64 execution time was 1.651× Clang by geometric
mean, or 1.635× excluding `sum`. On just the three new cases it was
1.296×. The loop in `rolling` took 50.92 ns versus 21.15 ns. The cost
model preferred a shorter dependency chain despite extra copies. Size
mode retained the multiply and took 44.22 ns in a separate run. A single
run cannot establish a runtime win between modes.

A separate paired run alternated R14 and R15 on one logical CPU, four
batches of 15,000 emissions each. Both were compiled with GCC -O2. The
columns report median emission times in ns by group. The original
suite rarely enters the new ranking code.

| Target | R14 original 17 | R15 original 17 | R14 new 3 | R15 new 3 |
|---|---:|---:|---:|---:|
| x64 | 199.8 | 127.2 | 199.3 | 336.5 |
| a64 | 135.2 | 143.1 | 118.5 | 211.3 |
| rv64im | 103.4 | 129.3 | 84.9 | 250.1 |

The new cases expose the cost of scanning the dependency graph once
per alternative. The difference on unchanged inputs also shows how
much the environment can affect short runs.

On the two buffer kernels across input lengths, native x64 speed mode
took 1.002× Clang by geometric mean, size mode 1.073×. Omitting loop
grouping reduced XOR words from 143 to 71 bytes. XXH64 stayed at 581
bytes. AArch64 and RV64IM execution used QEMU for differential testing.
Their timings describe the emulator only.

## Earlier measurements

The 2026-12-14 run used an Intel Xeon Platinum 8573C Linux VM,
GCC 14.2, Clang 19.1.7 -O2, QEMU user 10.0.13, Rust 1.85.1,
Node 24.22.3 and Python 3.12.14. The benchmark and its children were
pinned to one logical CPU. Other checks ran on separate logical CPUs.

## R14. Variable-length buffers

[XXH64](../../examples/meaning/xxh64.meaning) takes a pointer, byte count
and seed. It handles the four-lane loop, merges, all tails and finalization.
[XOR words](../../examples/meaning/xor_words.meaning) updates the range
in place, XORing each full word with a key and each trailing byte with
the low byte of that key. Both functions include the loads and pointer
updates. The emitter writes callable bytes directly. Clang compiles the
[comparison functions](buffer_ref.c) and the Linux harness.

Run these from the repository root after building `build/fiatm`.

```sh
make functioncheck
python3 benchmarks/meaning/buffers.py --count 10000 --trials 9 --repeat 30000
python3 benchmarks/meaning/run.py --count 100 --repeat 100000
```

The correctness run puts an accessible 4 KiB page between two inaccessible
pages on Linux. For lengths 0 through 257 it places the buffer at each edge,
then runs 10,000 deterministic random cases with lengths up to 4,096.
It checks the return and all 4,096 bytes after each call. An overread
crossing a guard page faults. Reads within the accessible padding may
escape detection. Each ISA passed 10,516 cases per kernel. With
`--trials 0` the harness also checks 49 small programs at five lengths
against the Python evaluator. Changing the x64 cursor increment by one in
a disposable build failed probe 37. Where libxxhash.so.0 is installed,
the script checks the host C implementation against it on a separate
set of 10,258 inputs. This check ran here.

### Measurement method

The run used the Linux VM and tools above. CPU 4 ran three repetitions of
each benchmark alongside other checks. Compilation uses host CPU time.
The batch compiler measures repeated emission from parsed records and
reports parsing plus emission separately. The harness checks the output
against the CLI. Code size counts the function body, including prologue
and return, and excludes inter-function padding.

Each timing cell takes the median of nine trials per run, then the median
across runs. The same indirect call site invokes each implementation on
a warm buffer, alternating order. Each trial makes floor(1048576 / (n + 32))
calls. Ratios divide generated time by Clang time. Geometric means weight
each length and kernel equally. Foreign targets ran under QEMU. Only
the x64 figures measure native hardware.

### Buffer kernels

| Target | Kernel | Emit µs | Parse + emit µs | Bytes / Clang | Time / Clang |
|---|---|---:|---:|---:|---:|
| x64 | xxh64 | 4.285 | 48.73 | 581 / 646 | 1.101× |
| x64 | xor_words | 0.633 | 3.37 | 143 / 378 | 0.973× |
| a64 | xxh64 | 2.932 | 47.05 | 660 / 588 | 1.146× |
| a64 | xor_words | 0.237 | 2.86 | 72 / 320 | 0.958× |
| rv64im | xxh64 | 3.595 | 54.42 | 884 / 1112 | 0.654× |
| rv64im | xor_words | 0.342 | 5.34 | 80 / 216 | 0.555× |

Combined runtime ratios across both functions and all lengths were 1.035× on x64, 1.048× on a64, 0.602× on rv64im. Combined sizes were 724 / 1,024 bytes on x64, 732 / 908 on AArch64 and 964 / 1,328 on RV64IM. AArch64 XXH64 alone exceeded Clang by 72 bytes.

#### xxh64 nanoseconds per call, generated / Clang

| Input bytes | Native x64 | AArch64 QEMU | RV64IM QEMU |
|---:|---:|---:|---:|
| 0 | 4.02 / 3.35 | 38.95 / 38.03 | 39.56 / 39.78 |
| 1 | 4.02 / 3.35 | 39.15 / 40.19 | 39.07 / 39.67 |
| 7 | 7.05 / 4.35 | 47.16 / 43.45 | 46.48 / 45.09 |
| 8 | 4.54 / 3.69 | 40.81 / 41.80 | 41.39 / 53.38 |
| 15 | 5.70 / 5.51 | 53.56 / 47.72 | 48.79 / 50.98 |
| 31 | 7.57 / 7.26 | 60.55 / 48.41 | 52.66 / 70.74 |
| 32 | 7.60 / 7.55 | 53.82 / 45.11 | 46.12 / 72.88 |
| 33 | 8.24 / 8.15 | 53.15 / 46.46 | 58.38 / 73.02 |
| 64 | 10.11 / 10.07 | 52.40 / 49.87 | 50.55 / 82.07 |
| 256 | 26.14 / 26.12 | 90.38 / 68.43 | 85.84 / 193.02 |
| 1024 | 90.46 / 90.45 | 243.65 / 172.93 | 178.17 / 594.16 |
| 4096 | 347.68 / 347.72 | 785.10 / 606.87 | 652.75 / 2474.53 |

#### xor_words nanoseconds per call, generated / Clang

| Input bytes | Native x64 | AArch64 QEMU | RV64IM QEMU |
|---:|---:|---:|---:|
| 0 | 2.68 / 2.68 | 34.13 / 37.95 | 33.14 / 34.11 |
| 1 | 2.35 / 3.01 | 36.79 / 43.03 | 30.61 / 32.04 |
| 7 | 7.36 / 7.30 | 51.96 / 52.40 | 39.94 / 39.06 |
| 8 | 2.02 / 2.04 | 38.57 / 39.66 | 32.94 / 36.44 |
| 15 | 7.03 / 6.56 | 56.95 / 64.21 | 43.96 / 51.53 |
| 31 | 8.20 / 7.21 | 61.24 / 70.12 | 51.31 / 64.97 |
| 32 | 2.69 / 3.02 | 42.53 / 41.55 | 37.07 / 62.29 |
| 33 | 2.93 / 3.69 | 55.14 / 49.24 | 36.41 / 65.70 |
| 64 | 4.20 / 4.87 | 53.36 / 57.88 | 42.84 / 108.08 |
| 256 | 8.42 / 9.08 | 115.47 / 114.72 | 96.72 / 389.72 |
| 1024 | 27.80 / 24.94 | 440.51 / 440.83 | 305.90 / 1371.57 |
| 4096 | 108.94 / 89.74 | 1590.25 / 1619.36 | 1123.13 / 5547.91 |

### Scalar regression suite

The 17 R13 cases use the same three-run aggregation as above, with seven
trials per function inside each run. The final two columns isolate the
original five cases and the subset without the countdown sum.

| Target | Median emit ns | Parse + emit µs | Bytes / Clang | All 17 | Without sum | First 5 | First 5 without sum |
|---|---:|---:|---:|---:|---:|---:|---:|
| x64 | 117.1 | 1.272 | 338 / 643 | 1.831× | 1.750× | 1.370× | 1.065× |
| a64 | 107.8 | 1.222 | 380 / 540 | 1.131× | 1.122× | 1.060× | 1.012× |
| rv64im | 98.7 | 1.159 | 416 / 480 | 1.173× | 1.154× | 1.060× | 0.969× |

The targets apply to aggregate size, geometric mean runtime and median
emission from parsed input. All three targets met those thresholds in
this run. Individual cases varied. Native XXH64 took 4.01, 6.50 and
4.28 µs to emit. Its seven-byte input took 1.62× Clang's time, whereas
the 4,096-byte input took 347.68 ns versus 347.72 ns. XOR on 4,096 bytes
took 108.94 ns versus 89.74 ns. Clang vectorized that loop. Fiat grouped
four scalar iterations. The standalone text parser still dominates
compilation of XXH64.

The original suite still includes loops that Clang reduces to arithmetic.
The x64 sum loop occupies the same 22 bytes as in R13. The new loop
transformations require a guarded buffer cursor.

## R13. Conditional choices, fused arithmetic and register allocation

Local base 357e146 includes the cost annotations. The rebased R12 tree
matches 97cdbaf. R13 keeps the five original functions and adds four
conditional choices, three arithmetic expressions and five countdown loops.
No source loop was replaced by a formula. These are small hand-written
functions. The separate XXH64 run below measures a complete fixed-key workload.

Run `python3 benchmarks/meaning/run.py --count 100 --repeat 100000` three
times per revision. For the baseline, copy the R13 benchmark and example
directories into the R12 checkout, retaining R12's compiler. The table uses
the CPU 4 setup above and the median for each function across three runs.
Emit and parse-plus-emit are medians of the 17 function medians. Code size
is the sum of symbol lengths excluding padding. Runtime is the geometric
mean of the 17 individual median-time ratios. The dispatch now indexes a
pair of typed function pointers on both sides. A conditional between two
direct calls had introduced an extra taken branch on one side. Generated
functions start at 32-byte boundaries. Compare the two rows of a target
within this experiment, since the historical five-function harness differs.

| Target | Revision | Emit ns | Parse + emit µs | Bytes / Clang | All 17 | Original 5 | Original except sum |
|---|---|---:|---:|---:|---:|---:|---:|
| x64 native | R12 | 90.8 | 1.138 | 433 / 643 | 1.991× | 1.333× | 1.095× |
| x64 native | R13 | 108.5 | 1.167 | 338 / 643 | 1.684× | 1.124× | 0.862× |
| AArch64 QEMU | R12 | 85.4 | 1.113 | 424 / 540 | 1.175× | 1.108× | 1.040× |
| AArch64 QEMU | R13 | 104.0 | 1.141 | 380 / 540 | 1.104× | 1.055× | 1.031× |
| RV64IM QEMU | R12 | 87.3 | 1.172 | 416 / 480 | 1.195× | 1.012× | 0.941× |
| RV64IM QEMU | R13 | 90.4 | 1.174 | 416 / 480 | 1.177× | 1.034× | 0.994× |

A sensitivity check alternated R13 and R12 five times on CPU 3, running
only x64 while other checks ran. The four-function ratio was 0.999×
versus R12's 1.074×. With sum it was 1.169× versus 1.260×. On all 17 it
was 1.735× versus 1.967×. Dropping only sum from all 17 left 1.710×
(1.617× in the main run). The added loops dominate that gap. On the
alternating runs clamp measured 0.91× and mix 1.08×. Treat the original
four as close to parity given the variation on this VM. Median x64
emission rose to 163.6 ns on CPU 3. Even on CPU 4, pressure took 228.5 ns.
The 150 ns target holds for the main medians only.

On x64 clamp uses two conditional moves and shrinks from 24 to 18 bytes.
Mix removes four copies and shrinks from 40 to 28. Pressure uses r10 and
loses its frame, shrinking from 87 to 51. GCD still divides at 64 bits.
The 22-byte sum loop is unchanged. AArch64 mac and msub each use eight
bytes including the return. RV64IM keeps its existing branches.

The larger correctness run used `--count 10000 --repeat 0`. Each target
passed 11,002 Python comparisons and 17,408 Clang comparisons. Flipping
the x64 equality select to inequality in a disposable copy caused the
aliasing diamond test to fail. These execution checks leave whole-compiler equivalence unproved.

### Fixed-key XXH64 on native x64

Run `python3 benchmarks/meaning/xxh64.py` on Linux with GCC, Clang, GNU
nm and libxxhash.so.0 installed. Three directly emitted functions take
a seed and one to three little-endian words. Each computes the complete
XXH64 result including the final avalanche. A GCC driver passes already
loaded words, compares each function and its Clang counterpart with
libxxhash on 4,096 inputs, then times batches of three independent hashes.
LLVM compiles only the competing functions. The benchmark excludes
variable-length input handling, streaming, and arbitrary memory access.

| Key | R13 bytes | Clang bytes | Emit ns | Parse + emit µs |
|---|---:|---:|---:|---:|
| 8 bytes | 121 | 135 | 772 | 5.43 |
| 16 bytes | 150 | 171 | 872 | 8.39 |
| 24 bytes | 219 | 207 | 1037 | 11.91 |

The three-run median was 11.45 ns per batch versus 13.16 ns for Clang
-O2. The individual R13 medians were 10.85, 11.45 and 13.49 ns. The
Clang medians were 13.16, 12.72 and 15.05 ns. Each run alternated order
over 11 trials of 524,288 batches. The CLI took 6.49 ms for three fiatm
processes producing raw code versus 57.51 ms for one Clang process
producing an object. Both include startup. The output formats and
front ends differ. In-process emission still exceeds 150 ns on these
longer functions. Paired shift selection cut the aggregate from 921 to
657 bytes. Reusing constants and targeting shift destinations directly
reduced it to 490 bytes versus Clang's 513.

## R12. Immediate and control-flow selection

The table compares R11 (813e740) with R12 on the same five functions.
Each revision ran three times on logical CPU 4 with 250,000 compilations
per function. Each cell for compilation time is the median across the
five per-function medians. The execution column is the geometric mean
of five ratios of per-function median call times to the corresponding
Clang times. Higher ratios mean slower execution. Only x64 ran natively.

| Target | Bytes R11 → R12 | Clang bytes | Emit R11 → R12 | R12 parse + emit | Time vs Clang R11 → R12 |
|---|---:|---:|---:|---:|---:|
| x64 | 334 → 204 | 218 | 93 → 89 ns | 1.11 µs | 1.61× → 1.56× |
| AArch64 | 208 → 172 | 172 | 114 → 100 ns | 1.13 µs | 1.17× → 1.17× |
| RV64IM | 216 → 180 | 204 | 118 → 89 ns | 1.18 µs | 1.00× → 1.02× |

The size reduction did not translate into a consistent runtime gain.
For example, x64 sum shrank from 65 to 22 bytes but took 10.17 ns per
call versus Clang's 3.30 ns. Timing varies between runs on this VM.
The historical R11 sample below used a single run.

R12 executed 10,000 random functions plus 463 directed cases per ISA.
The directed cases cover every immediate index, the first out-of-range
value, destructive register overlap, all six unsigned predicates,
distant edges, a zero divisor reached on a backedge and a jump with
a second predecessor. Each ISA also passed 5,120 Clang comparisons.
The harness rejects a total size at or above the R11 baseline.

## R11. Code generation and execution

The following sample covers GCD, unsigned clamp, a multiply and XOR mix,
a bounded summation loop and a six-argument expression under register
pressure. Each compiled without a fallback. The five examples are small
and selected by hand. They provide no estimate of replacement coverage
on a general compiler workload.

| Target | Median emission | Median parse + emission | Total bytes Fiat / Clang | Execution time Fiat / Clang |
|---|---:|---:|---:|---:|
| x64 native | 101 ns | 1.36 µs | 334 / 218 | 1.20× |
| AArch64 QEMU | 119 ns | 1.24 µs | 208 / 172 | 1.49× |
| RV64IM QEMU | 117 ns | 1.22 µs | 216 / 204 | 1.10× |

Emission includes assignment of physical registers, stack layout and
branch fixups. Each compilation figure is the median across the five
per-function averages from a repeated in-process C loop. Parsing includes
tokenization and validation of source in memory. File I/O, process
startup and offline pattern generation are excluded. Clang compiled all
five C functions in one process per ISA, taking 47, 56 and 115 ms
respectively including startup. Those totals do not measure LLVM's
in-process selection time.

Execution ratios are geometric means over five ratios of per-function
medians. Each median covers seven rounds of 65,536 calls, alternating
which implementation runs first. Both include the harness and use the
same inputs. Higher ratios mean slower Fiat execution. The two emulated
ratios cannot predict performance on real hardware. Clang optimizes the
sum loop and can use conditional moves for clamp. The current compiler
preserves the source control structure.

The differential runner executes one vector on each of 10,000 generated
functions and four boundary cases against the Python evaluator. It
separately compares 1,024 calls per named function against Clang. All
passed on each target. These tests cannot establish semantic equivalence
on all inputs.

## Interpreter costs

| Host | Parse + evaluate | Relative to C | CLI including startup |
|---|---:|---:|---:|
| C | 1.11 µs | 1.00× | 10.69 ms |
| C++ | 1.07 µs | 0.97× | 13.30 ms |
| Rust | 1.48 µs | 1.33× | 10.23 ms |
| TypeScript | 11.56 µs | 10.45× | 198.89 ms |
| Python | 47.55 µs | 43.01× | 70.14 ms |

Each column takes the median across the same five functions. The
in-process harness takes five samples per function, each with 10,000
iterations (1,000 in Python). It checks the result each iteration.
The CLI harness takes seven samples per function after a warmup, including
launcher and file overhead. C and C++ compile the same code. Small
differences between them are within the noise of this measurement.
Only the C compiler emits native instructions. The five rows compare
interpreters.

The Rust host here used Debian rustc 1.85.1 with the
`unsigned_is_multiple_of` library feature enabled for the existing Fiat
library. The standalone Rust timing harness runs on stable 1.85.1.
Use a Rust release with stable `is_multiple_of` (1.87 or newer) for
ordinary port builds.

## R34 scalar ELF objects

Run from the repository root with LLVM 23.1.8, LLD, Linux cross sysroots
and QEMU user emulation. Supply unmodified source trees for
[LZ4 v1.10.0](https://github.com/lz4/lz4/tree/v1.10.0) and
[zlib v1.3.1](https://github.com/madler/zlib/tree/v1.3.1).

```sh
make llvm-object-check
python3 benchmarks/meaning/codec.py /path/to/lz4 /path/to/zlib --cross /path/to/cross/usr
```

The cross prefix contains `aarch64-linux-gnu`, `riscv64-linux-gnu` and
`lib/gcc-cross`. Use `--cpus x86_64` for the native run alone.

Each build uses 14 translation units. LZ4 supplies `lib/lz4.c` and
`tests/decompress-partial.c`. Zlib supplies 11 core sources and
`test/example.c`. The test uses its upstream `Z_SOLO` option to skip gzip
file I/O. Both upstream programs, including their entry points, go through
the [object backend](../../docs/LLVM.md#compile-a-scalar-module-to-elf).
The LZ4 frame and HC libraries and zlib gzip file API are outside the run.

The harness compares upstream program output with Clang and checks
compressed bytes and recovered data for 14 lengths from zero to 65,536
bytes on zero-filled, pseudorandom and patterned inputs. It also compares
CRC32 values. The separate timing driver is compiled by Clang for both
sides. It calls the linked codec objects directly. Static libc supplies
external functions. No system LZ4 or zlib library is linked.

For Fiat, Clang emits target-specific scalar bitcode with `-O2
-fno-vectorize -fno-slp-vectorize`. The reference runtime and sizes use
ordinary Clang `-O2` from C. For a separate compile-time comparison, both
backends read the same optimized scalar bitcode. Clang uses `-Xclang
-disable-llvm-passes` to skip a second IR optimization pass. Times include
process startup and object assembly, exclude linking and cover all 14
modules in sequence. Each compile time is a single wall-clock observation
on a shared host. Text sizes sum the library objects' `.text*` sections
without either test driver.

### Recorded run

All six upstream executions matched the corresponding Clang stdout. The
84 compression/decompression cases and three checksums per target produced
the same serialized result for both compilers across all three targets
(SHA-256 `86309f6d55bae3ecd30b4e378aa885b9ecfa441448e02b0d4a25232402e1fd0a`).

| Target | IR instructions | DAG recipes emitted | Scalar C → BC (ms) | Fiat BC → object (ms) | Clang BC → object (ms) | Clang C → object (ms) |
|---|---:|---:|---:|---:|---:|---:|
| x86-64 | 31,195 | 10,424 | 3,271 | 1,126 | 2,137 | 5,185 |
| AArch64 | 28,022 | 9,482 | 2,561 | 2,618 | 1,842 | 4,480 |
| RV64 | 26,978 | 8,928 | 2,525 | 1,323 | 2,581 | 4,742 |

Recipe counts are invocations, including multiple recipes for some
comparisons. Other instructions use explicit templates, register moves
or edge copies. There is no per-function fallback to Clang.

The timing input is 64 KiB of repeating bytes with pseudorandom changes
every 53 bytes. Each result is the median of five batches of 64 native
or eight emulated round trips, including the byte comparison. The
AArch64 and RV64 runs use QEMU user 10.0.13. They measure emulator CPU
time and cannot establish hardware performance.

| Target | Codec | Fiat text bytes | Clang text bytes | Fiat µs | Clang µs | Fiat / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | LZ4 | 401,585 | 74,920 | 230.75 | 46.36 | 4.98× |
| x86-64 | zlib | 386,056 | 54,718 | 7,620.84 | 1,521.42 | 5.01× |
| AArch64 | LZ4 | 276,040 | 58,428 | 1,367.63 | 345.00 | 3.96× |
| AArch64 | zlib | 336,128 | 51,696 | 40,391.25 | 9,138.50 | 4.42× |
| RV64 | LZ4 | 304,440 | 63,068 | 1,325.00 | 482.38 | 2.75× |
| RV64 | zlib | 331,588 | 38,612 | 43,507.50 | 5,432.63 | 8.01× |

The first stack-only emitter used 530,828 and 536,459 text bytes on
x86-64. Reusing locations and simplifying phi copies reduced both.
Each arithmetic recipe still moves operands through fixed ABI registers.
The backend also expands comparisons into integer results before testing
branches. Those are candidates for profiling and removal.

## R35 direct ELF emission

The [R34 command and corpus](#r34-scalar-elf-objects) also measure batch
compilation. Each batch reads the same 14 scalar modules in one process.
The harness checks that all 42 objects match their individual builds
byte for byte. Both upstream programs and every compressed stream,
decoded buffer and CRC matched the Clang reference on all three targets.
The serialized result has the same SHA-256 as R34.

| Target | Register or immediate forms | Fused branches | Fixed-register recipes | Fiat batch ms | Fiat separate ms | Clang separate ms |
|---|---:|---:|---:|---:|---:|---:|
| x86-64 | 3,494 | 2,617 | 592 | 98 | 305 | 1949 |
| AArch64 | 3,294 | 2,289 | 514 | 98 | 330 | 1969 |
| RV64 | 3,074 | 2,202 | 488 | 88 | 374 | 2099 |

Counts cover all 14 modules per target. The register column counts
binary IR operations lowered through the generated ALU tables. The
recipe column counts calls to the graph emitter. The separate-process
columns compare identical BC inputs with one invocation per module,
including startup, verification and object writing. Neither includes
the Clang frontend or linking. The batch column measures the extra
benefit of starting the Fiat tool once. Each is a single wall-clock run.

| Target | Codec | Fiat text bytes | Clang text bytes | Fiat µs | Clang µs | Fiat / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 160,773 | 74,920 | 125.34 | 60.19 | 2.08× |
| x86-64 | zlib | 169,037 | 54,718 | 2,522.92 | 1,416.28 | 1.78× |
| AArch64 | lz4 | 116,328 | 58,428 | 748.00 | 390.62 | 1.92× |
| AArch64 | zlib | 144,168 | 51,696 | 10,659.88 | 9,891.12 | 1.08× |
| RV64 | lz4 | 153,524 | 63,068 | 484.12 | 457.38 | 1.06× |
| RV64 | zlib | 158,400 | 38,612 | 8,292.12 | 4,314.88 | 1.92× |

Runtime uses the R34 five-batch median against Clang `-O2` from C.
Only x86-64 runs natively. QEMU times on AArch64 and RV64 can vary
substantially with host load. The codec binaries are still larger than
Clang's. Remaining costs include spills, parallel phi copies and
fixed-register recipes for variable shifts, division and intrinsics.

## R36 loop-aware allocation

Use the [R34 command and corpus](#r34-scalar-elf-objects). The batch time
now reports the median of five invocations per target, each compiling
all 14 modules. The separate-process measurements still use one run per
module. The 42 individual objects matched the final batch byte for byte.
Both upstream programs, compressed streams, decoded data and checksums
matched the reference on each target, with the same SHA-256 as R34.

| Target | Fixed-register recipes R35 → R36 | Fused branches | Fiat batch ms | Fiat separate ms | Clang separate ms | Combined codec text R35 → R36 |
|---|---:|---:|---:|---:|---:|---:|
| x86-64 | 592 → 36 | 2,688 | 86.9 | 273 | 1,755 | 329,810 → 236,975 |
| AArch64 | 514 → 16 | 2,342 | 79.2 | 276 | 1,756 | 260,496 → 202,772 |
| RV64 | 488 → 158 | 2,251 | 94.5 | 400 | 1,925 | 311,924 → 264,616 |

The recipe count measures calls to the graph emitter. Physical register
constraints still apply to other instructions. For example, 60 pairs of
unsigned divisions and remainders share x86-64 DIV results in LZ4.
The total text column excludes drivers and counts bytes.

| Target | Codec | Fiat text bytes | Clang text bytes | Fiat µs | Clang µs | Fiat / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | LZ4 | 113,827 | 74,920 | 104.77 | 49.38 | 2.12× |
| x86-64 | zlib | 123,148 | 54,718 | 2,000.25 | 1,296.38 | 1.54× |
| AArch64 (QEMU) | LZ4 | 92,792 | 58,428 | 660.75 | 493.25 | 1.34× |
| AArch64 (QEMU) | zlib | 109,980 | 51,696 | 12,894.38 | 8,451.12 | 1.53× |
| RV64 (QEMU) | LZ4 | 134,868 | 63,068 | 460.50 | 437.00 | 1.05× |
| RV64 (QEMU) | zlib | 129,748 | 38,612 | 12,757.25 | 4,409.88 | 2.89× |

Both native codecs missed 1.30×. The R35 and R36 runs used different
host sessions. The Clang baseline also changed. In a separate native
profiling pass, a 1 ms SIGPROF timer sampled instruction pointers during
1,500 rounds per codec. The hottest function in each binary was zlib's
`longest_match` (546 samples on R35, 434 on R36, 350 on Clang).
The samples locate hot code but do not measure cycle savings. Its inner
loop still reloads a base pointer and materializes intermediate addresses.
LZ4 spends time in both compression and decompression. Its constant
divisors still use hardware division. The profiling runs took 115, 100
and 52 µs per LZ4 round trip respectively, and 2,463, 1,916 and 1,434 µs
for zlib. The table above uses the ordinary uninstrumented driver.

### RV64 layout sensitivity

The default QEMU zlib result regressed. Relinking the same objects with
a separate empty text prefix of 0, 1,024, 2,048 or 3,072 zero bytes before
the driver changed the result considerably. Each cell below is one batch
of 16 round trips. The driver and library objects were unchanged.

| Prefix bytes | R35 zlib µs | R36 zlib µs |
|---:|---:|---:|
| 0 | 7,157 | 15,064 |
| 1,024 | 8,861 | 6,236 |
| 2,048 | 7,220 | 6,660 |
| 3,072 | 18,325 | 5,474 |

In the slowest layout for each version, `longest_match` straddles a
4 KiB page boundary. Moving all functions together cannot isolate which
one caused the change. The benchmark retains the original layout.
These timings describe QEMU and need confirmation on RV64 hardware.

## R37 constant division and addresses

Run the [R34 command](#r34-scalar-elf-objects) with the same upstream
sources and scalar bitcode flags. [Offline discovery](../../docs/LLVM.md#discover-strength-reductions)
uses the unsigned literal divisors observed in this corpus as well as
1 through 32. This is a training corpus for divisor selection. The
compiler has no function-name or codec-specific rules. It discovered
109 width/divisor programs and four parameterized index forms.

All 42 individual objects matched their batch outputs byte for byte.
The upstream programs and serialized codec results matched Clang on
all three targets with the same SHA-256 as R34. The batch column is
the median of five runs with **two concurrent modules**, including
startup, verification and object writing. The separate columns use one
process per module sequentially on identical bitcode. Frontend and
linker times are excluded.

| Target | Replaced divisions and remainders | Simplified indices | Inlined copies | Fiat batch ms | Fiat separate ms | Clang separate ms |
|---|---:|---:|---:|---:|---:|---:|
| x86-64 | 191 | 442 | 54 | 76.0 | 387 | 1,639 |
| AArch64 | 130 | 417 | 9 | 98.7 | 272 | 1,750 |
| RV64 | 130 | 452 | 9 | 79.3 | 250 | 1,887 |

Counts include both drivers. Simplified indices include bypassed zero
extensions. On x86-64 LZ4 alone contributed 186 replacements, including
60 quotient/remainder pairs. The table misses some literal divisors,
including 64-bit division by 65,521. Serial batch timings varied above
100 ms on this shared host. R36 used serial batches.

### Runtime versus Clang

The ordinary driver uses five alternating batches, 64 round trips on
native x86-64 and eight under QEMU. The reference is Clang 23.1.8
`-O2` from C. Text sizes exclude drivers.

| Target | Codec | Fiat text bytes | Clang text bytes | Fiat µs | Clang µs | Fiat / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | LZ4 | 114,355 | 74,920 | 71.47 | 44.00 | 1.62× |
| x86-64 | zlib | 122,529 | 54,718 | 1,871.02 | 1,329.14 | 1.41× |
| AArch64 (QEMU) | LZ4 | 89,992 | 58,428 | 395.38 | 411.75 | 0.96× |
| AArch64 (QEMU) | zlib | 105,572 | 51,696 | 10,153.88 | 8,006.88 | 1.27× |
| RV64 (QEMU) | LZ4 | 134,708 | 63,068 | 494.50 | 444.88 | 1.11× |
| RV64 (QEMU) | zlib | 126,816 | 38,612 | 9,169.50 | 4,646.88 | 1.97× |

Both native workloads missed 1.30×. A separate LZ4-only SIGPROF run
before inlining short copies sampled libc memcpy in 88 of 506 samples.
The final compiler inlined 54 short copies in that module. Changes to
allocation and layout also affect runtime, so these timings cannot
attribute the gain to division alone.

### Paired comparison with R36

To control for host variation, link the same 12 library modules from
R36 (`5dbccbd`) and R37 separately with the same driver and run five
alternating batches of 256 native or 16 emulated round trips. Both
versions produced the same serialized results. Median µs per round trip
follow.

| Target | R36 LZ4 | R37 LZ4 | R36 zlib | R37 zlib |
|---|---:|---:|---:|---:|
| x86-64 | 119.03 | 80.94 | 2,212.73 | 2,249.32 |
| AArch64 (QEMU) | 734.38 | 438.38 | 9,371.25 | 9,626.88 |
| RV64 (QEMU) | 485.56 | 318.38 | 17,084.31 | 6,657.38 |

The native LZ4 median improved by 32%. Native zlib took 1.7% longer
in this comparison. Its R36 profile pointed to pointer reloads and
intermediate addresses in `longest_match`. This pass only simplifies
single-use indices. The [R36 layout experiment](#rv64-layout-sensitivity)
shows why the QEMU results cannot establish hardware speedups.

## R38 loop and memory rewrites

Repeat the [R34 command](#r34-scalar-elf-objects) with the R37 settings.
All 42 individual objects matched batch output. The upstream checks and
serialized streams matched Clang on every target. The batch median covers
five runs of 14 scalar bitcode modules with two workers. The Clang column
times separate invocations on the same bitcode. Runtime compares against
Clang -O2 from C. Text sizes and runtime ratios list LZ4 first, then zlib.

| Target | Fiat batch ms | Clang separate ms | Fiat text bytes | Clang text bytes | Fiat / Clang time |
|---|---:|---:|---:|---:|---:|
| x86-64 | 81.9 | 2,128 | 113,539 / 114,200 | 74,920 / 54,718 | 1.755× / 1.356× |
| AArch64 (QEMU execution) | 75.8 | 1,699 | 89,912 / 98,044 | 58,428 / 51,696 | 1.053× / 1.033× |
| RV64 (QEMU execution) | 122.6 | 1,861 | 134,644 / 120,568 | 63,068 / 38,612 | 0.721× / 1.421× |

For a paired comparison, repeat the [R37 protocol](#paired-comparison-with-r36)
with R37 (`0253f62`) and R38. Both emitted identical serialized results.
Median µs per round trip follow.

| Target | R37 LZ4 | R38 LZ4 | R37 zlib | R38 zlib |
|---|---:|---:|---:|---:|
| x86-64 | 70.31 | 68.40 | 1,771.14 | 1,743.66 |
| AArch64 (QEMU) | 428.19 | 507.81 | 9,025.94 | 8,526.69 |
| RV64 (QEMU) | 345.38 | 276.38 | 6,996.63 | 7,172.31 |

Native medians fell 2.7% and 1.6%. Both missed the 1.30× target.
RV64 exceeded 100 ms per batch. Emulated results vary with layout,
including regressions on AArch64 LZ4 and RV64 zlib.

Across the 14 modules in table order, the [pass](../../docs/LLVM.md#reuse-addresses-and-memory)
hoisted one address per target, introduced 7/6/6 pointer recurrences and
folded 488/460/379 shared bases. x86-64 folded 309 memory comparisons.
The optimized inputs had no eligible split bases, invariant reads,
repeated loads or store forwarding. A separate native check on zlib
`adler32.c` at `-O0 -Xclang -disable-O0-optnone` reused seven loads and
forwarded 45 stores. After `opt -passes=mem2reg` both counts fell to zero.
Both objects matched Clang -O2 for lengths 0 through 1023 and every 17
bytes from 1024 through 131072. The paired run measures all changes
together and cannot isolate the effect of any one rewrite.

## R39 memory operands

Use the [R34 setup](#r34-scalar-elf-objects). Build `build/llvm-object`
at R38 (`bed612c`) and keep a copy at `build/llvm-object38`. Rebuild
at R39, then run

```sh
python3 benchmarks/meaning/codec.py /path/to/lz4 /path/to/zlib --cross /path/to/cross/usr --previous build/llvm-object38
```

The harness reverses the order on alternate trials and reports medians
over five runs. Each batch compiles the same 14 scalar bitcode modules
with two workers. Both versions must reproduce their own individual
objects and match Clang on upstream stdout and serialized streams.
Runtime uses 64 native or eight emulated round trips per trial. The
Clang runtime baseline uses C at -O2.

### Native profile

A separate x86-64 run requested program counter samples every millisecond of
CPU time with SIGPROF. Link the same driver and libraries statically,
then time one codec at a time on the driver's final input. Over 32,000
LZ4 rounds, R38 recorded 355 samples in `LZ4_compress_fast_extState`
and 202 in `LZ4_decompress_safe`. Clang recorded 264 and 86. We saw
stack traffic in the compressor and scalar copies in the decoder.
Over 1,200 zlib rounds, `longest_match` accounted for 353 R38 samples
and 261 Clang samples. R38 reloaded a byte comparison operand from a
spill slot on the match path. Clang used an indexed memory comparison.
R39 kept that operand in a register. The counts cover whole functions,
so they cannot isolate the cost of a particular copy or spill.

### Paired results

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R38 batch ms | R39 batch ms | R38 text bytes | R39 text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 82.5 | 73.4 | 113,539 / 114,200 | 110,339 / 113,055 | 74,920 / 54,718 |
| AArch64 | 75.7 | 56.6 | 89,912 / 98,044 | 88,184 / 95,932 | 58,428 / 51,696 |
| RV64 | 70.8 | 48.5 | 134,644 / 120,568 | 132,244 / 119,252 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R38 | R39 | Clang | R39 / R38 | R39 / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 74.969 | 70.484 | 47.547 | 0.94× | 1.482× |
| x86-64 | zlib | 1698.422 | 1717.891 | 1284.281 | 1.011× | 1.338× |
| AArch64 (QEMU) | lz4 | 402.75 | 528.875 | 414.0 | 1.313× | 1.277× |
| AArch64 (QEMU) | zlib | 9151.25 | 12718.25 | 7770.75 | 1.39× | 1.637× |
| RV64 (QEMU) | lz4 | 329.25 | 264.375 | 406.625 | 0.803× | 0.65× |
| RV64 (QEMU) | zlib | 5644.625 | 6536.75 | 3790.25 | 1.158× | 1.725× |

All 42 R39 objects matched their individual builds. Both versions
matched the R34 stream hash and Clang's upstream output on every target.
R39 met the 100 ms batch target with a window of eight results and
two workers. This changes scheduling as well as selection. The timings
cannot isolate selector cost.

Across the 14 modules, x86-64 combined 118 adjacent loads and 240
spill reads with arithmetic. The planner selected 579 indexed addresses
on x86-64 (including forms already available in R38) and 476 on AArch64.
It folded 272, 274 and 278 narrowing stores in target order.

Both native codecs missed 1.20× Clang. Native LZ4 took 6% less time
than R38. Native zlib took 1.1% longer. A separate run with the same
code generation before the scheduler change measured 3.5% less time
for zlib, so the measurements do not establish a native zlib win.
Both AArch64 codecs and RV64 zlib regressed under QEMU. See the
[layout experiment](#rv64-layout-sensitivity) before extrapolating
these results to hardware.

## R40 loop allocation and layout

Repeat the [R39 command](#r39-memory-operands) using R39 (`dd45cc6`)
as `--previous build/llvm-object39`. Both versions reproduced all 42
individual objects in batch mode and matched Clang on serialized bytes
and upstream output. All R40 batch medians stayed under 100 ms, though
compilation slowed on each target. All six text sizes shrank.

### Which instructions executed?

The generic LZ4 compressor was inlined in both builds. We traced
`LZ4_compress_fast_extState` and zlib's `longest_match` in statically
linked x86-64 programs. The R39 disassembly already saved RBX, RBP
and R12–R15. We measured the effect of [allocation and layout](../../docs/LLVM.md#allocate-and-lay-out-loops)
together.

Use `nm -S` for the two symbol ranges and GNU `objdump -d --no-show-raw-insn --disassemble=NAME`
for the listings. Run `qemu-x86_64 -d exec,nochain -dfilter START+SIZE,START+SIZE -D trace ./codec 1`
with those hexadecimal ranges. The driver executes a warmup and one
round trip per codec. Count successive guest block addresses and match
each block to the disassembly through its control transfer. Count a
direct jump as taken when the next address equals its target.

Each row covers the inclusive address interval from the target of
the most frequently taken backward jump through that jump. The intervals
can include nested loops and exclude out-of-line code. The backward
jump executed 277,532 taken transfers in zlib and 8,156 in LZ4 for all
three builds. Stack counts include explicit RSP-based memory accesses
except LEA and NOP. They approximate spill traffic. Copies count plain
register-to-register MOV instructions, including self moves.

| Region | Build | Stack accesses | Copies | Taken jumps |
|---|---|---:|---:|---:|
| longest_match | R39 | 3,297,074 | 5,645,932 | 1,781,798 |
| longest_match | R40 | 1,881,062 | 3,962,394 | 1,222,714 |
| longest_match | Clang | 125,784 | 586,068 | 1,026,336 |
| LZ4 scan | R39 | 8,156 | 23,392 | 28,008 |
| LZ4 scan | R40 | 8,156 | 0 | 11,696 |
| LZ4 scan | Clang | 0 | 0 | 11,698 |

R40 updates both LZ4 scan pointers in place. The loop still reloads
its bound. Across the entire compressor, R40 and R39 each executed
83,730 stack accesses. The narrower loop result cannot predict the
runtime of an entire compression and decompression round trip.

### R40 paired results

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R39 batch ms | R40 batch ms | R39 text bytes | R40 text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 52.5 | 57.1 | 110,339 / 113,055 | 106,195 / 110,749 | 74,920 / 54,718 |
| AArch64 | 62.5 | 68.6 | 88,184 / 95,932 | 85,688 / 92,652 | 58,428 / 51,696 |
| RV64 | 63.4 | 91.6 | 132,244 / 119,252 | 129,780 / 116,048 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R39 | R40 | Clang | R40 / R39 | R40 / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 82.188 | 94.328 | 59.906 | 1.148× | 1.575× |
| x86-64 | zlib | 2265.484 | 2066.078 | 1805.938 | 0.912× | 1.144× |
| AArch64 (QEMU) | lz4 | 389.125 | 496.75 | 361.75 | 1.277× | 1.373× |
| AArch64 (QEMU) | zlib | 12506.125 | 10692.625 | 9145.125 | 0.855× | 1.169× |
| RV64 (QEMU) | lz4 | 248.25 | 764.875 | 460.625 | 3.081× | 1.661× |
| RV64 (QEMU) | zlib | 6621.75 | 6280.625 | 4046.625 | 0.948× | 1.552× |

### Longer native run and layout sensitivity

We also ran the three x86-64 trace executables directly on CPU 2 with
`taskset -c 2`, alternating R39, R40 and Clang with the reverse order.
Medians of nine trials of 256 round trips each follow in µs.

| Codec | R39 | R40 | Clang | R40 / Clang |
|---|---:|---:|---:|---:|
| LZ4 | 73.875 | 59.355 | 44.230 | 1.342× |
| zlib | 1,746.633 | 1,611.551 | 1,299.195 | 1.240× |

The longer run improved by 19.7% on LZ4 and 7.7% on zlib. Both missed
1.10× Clang. The short run disagreed on LZ4. The trace executables
link the library objects in filename order, so placement as well as
CPU affinity and trial length differed.

The default RV64 QEMU LZ4 run regressed by 3.08×. Repeating the
[R36 prefix experiment](#rv64-layout-sensitivity) with 32 round trips
at 0, 1,024, 2,048 and 3,072 bytes gave 224, 909, 635 and 355 µs
for R39 and 585, 411, 497 and 707 µs for R40. The ordering reversed
twice. Hardware measurements are needed to judge the target impact.

## R41 loop tests and register pairs

Repeat the [R39 command](#r39-memory-operands) with `--previous build/llvm-object40`
from R40 (`72eb1c3`). The [offline generator](../../docs/LLVM.md#decompose-loop-tests)
found four branch plans and six counter test rules. The compiler decides
which values can share registers using live segments. No rule refers to
a codec or function name.

### What changed inside the loop?

In `longest_match`, the old latch tested a counter against 250 after
computing its next value. R41 compares the updated counter against
258. It uses the same updated pointer for the next byte access and
the next iteration. The byte comparison can branch straight to the
exit. The backedge needs no copies in this inner loop.

Following the [R40 tracing protocol](#which-instructions-executed),
the busiest backward jumps were taken 277,532 times in zlib and 8,156
times in LZ4 for each build. Counts below cover the same kind of address
interval as in R40. They come from x86-64 QEMU traces. Timing uses
separate runs.

| Region | Build | Instructions | Stack accesses | Register copies | Taken jumps |
|---|---|---:|---:|---:|---:|
| longest_match | R40 | 23,357,110 | 1,881,062 | 3,962,394 | 1,222,714 |
| longest_match | R41 | 18,031,804 | 1,344,230 | 1,422,218 | 945,522 |
| longest_match | Clang | 14,582,564 | 125,784 | 586,068 | 1,026,336 |
| LZ4 scan | R40 and R41 | 87,564 | 8,156 | 0 | 11,696 |
| LZ4 scan | Clang | 94,648 | 0 | 0 | 11,698 |

The zlib region executed 23% fewer instructions. Across the entire
LZ4 compressor register copies fell from 203,160 to 175,578, but stack
accesses rose from 83,730 to 88,554.

### R41 paired results

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R40 batch ms | R41 batch ms | R40 text bytes | R41 text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 102.9 | 63.1 | 106,195 / 110,749 | 103,539 / 108,146 | 74,920 / 54,718 |
| AArch64 | 62.6 | 52.9 | 85,688 / 92,652 | 83,800 / 90,752 | 58,428 / 51,696 |
| RV64 | 64.6 | 71.9 | 129,780 / 116,048 | 128,388 / 114,660 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R40 | R41 | Clang | R41 / R40 | R41 / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 59.344 | 56.062 | 45.406 | 0.945× | 1.235× |
| x86-64 | zlib | 1564.438 | 1403.859 | 1231.875 | 0.897× | 1.14× |
| AArch64 (QEMU) | lz4 | 557.625 | 555.375 | 346.625 | 0.996× | 1.602× |
| AArch64 (QEMU) | zlib | 8490.25 | 8312.625 | 7501.375 | 0.979× | 1.108× |
| RV64 (QEMU) | lz4 | 638.875 | 815.375 | 437.5 | 1.276× | 1.864× |
| RV64 (QEMU) | zlib | 6078.625 | 9662.0 | 4426.75 | 1.59× | 2.183× |

Both compilers reproduced their 42 individual objects byte for byte
and matched Clang's upstream output and serialized streams. All six
text sizes shrank. All R41 batches met 100 ms. These are host timings
including file I/O, startup and verification. The unusually slow R40
x86-64 batch in this run makes the change in compilation speed uncertain.

Across 14 modules, R41 jointly allocated 787, 349 and 345 loop-carried
pairs in target order. These totals include pairs that R40 could
already have coalesced. The emitter applied 102, 83 and 74 Boolean
branch plans. Each target reused two updated addresses and rewrote
two loop tests.

### Pinned native follow-up

Repeat the [R40 longer run](#longer-native-run-and-layout-sensitivity)
on CPU 2. Medians below cover nine trials of 256 round trips in µs.
The pinned executables use filename link order, which also changes
placement relative to the short benchmark.

| Codec | R40 | R41 | Clang | R41 / Clang |
|---|---:|---:|---:|---:|
| LZ4 | 61.211 | 58.008 | 41.938 | 1.383× |
| zlib | 1,510.926 | 1,404.270 | 1,226.383 | 1.145× |

Native LZ4 took 5.2% less time and zlib took 7.1% less. Neither reached
1.10× Clang. Both short and long runs agreed on the direction.

RV64 QEMU regressed on both codecs in the standard run. In the
[R36 layout experiment](#rv64-layout-sensitivity) with 32 rounds per
prefix, R41 LZ4 was faster at 0 bytes and slower at 1,024, 2,048 and
3,072 bytes. R41 zlib was slower at the first two placements and faster
at the last two. These measurements leave hardware performance open.

## R42 wide comparisons

Repeat the [R39 command](#r39-memory-operands) with
`--previous build/llvm-object41` built from R41 (`21a067e`).
Repeat once more with `--page-reads` for the current compiler only.
Read the [memory contract](../../docs/LLVM.md#optional-page-reads)
before using that option. Both runs check each batch against the
individual objects, run the upstream examples and compare serialized
streams against Clang. Timings include startup, verification and I/O.
The 100 ms target covers bitcode to ELF for 14 modules. It excludes
the C frontend and linking.

### What the compiler found

The generator chose seven prefix tests covering two to eight bytes.
No codec entry point gave the compiler enough information to widen
these reads by default. On x86-64 the compiler instead reused 64
mismatch computations in LZ4. In the R40 trace setup, the whole
`LZ4_compress_fast_extState` function executed 762,988 instructions,
down from 786,886 in R41. Clang executed 521,664. The R42 library
lost 336 bytes of text.

Each target found one guarded loop in zlib's `deflate.c` when given
permission to read beyond object bounds within a page. The first
seven equalities guard distinct exits. An eighth equality combines
with the counter limit in the latch. The emitted fast path performs
one word comparison, updates the pointers and counter and tests the
limit. No solver runs during compilation.

### R42 paired results

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R41 batch ms | R42 batch ms | R41 text bytes | R42 text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 54.4 | 62.7 | 103,539 / 108,146 | 103,203 / 108,146 | 74,920 / 54,718 |
| AArch64 | 47.2 | 49.8 | 83,800 / 90,752 | 83,800 / 90,752 | 58,428 / 51,696 |
| RV64 | 46.2 | 54.7 | 128,388 / 114,660 | 128,388 / 114,660 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R41 | R42 | Clang | R42 / R41 | R42 / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 53.391 | 54.766 | 41.141 | 1.026× | 1.331× |
| x86-64 | zlib | 1292.922 | 1271.047 | 1107.078 | 0.983× | 1.148× |
| AArch64 (QEMU) | lz4 | 424.75 | 433.375 | 355.875 | 1.02× | 1.218× |
| AArch64 (QEMU) | zlib | 7815.25 | 7756.375 | 6910.5 | 0.992× | 1.122× |
| RV64 (QEMU) | lz4 | 420.125 | 426.625 | 417.5 | 1.015× | 1.022× |
| RV64 (QEMU) | zlib | 7710.5 | 7459.625 | 3754.5 | 0.967× | 1.987× |

### Optional page reads

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R41 batch ms | Page batch ms | R41 text bytes | Page text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 55.5 | 55.3 | 103,539 / 108,146 | 103,203 / 108,260 | 74,920 / 54,718 |
| AArch64 | 48.9 | 48.8 | 83,800 / 90,752 | 83,800 / 90,832 | 58,428 / 51,696 |
| RV64 | 68.9 | 61.5 | 128,388 / 114,660 | 128,388 / 114,748 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R41 | Page | Clang | Page / R41 | Page / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 53.406 | 50.891 | 41.781 | 0.953× | 1.218× |
| x86-64 | zlib | 1480.438 | 1280.297 | 1251.281 | 0.865× | 1.023× |
| AArch64 (QEMU) | lz4 | 479.75 | 436.0 | 375.75 | 0.909× | 1.16× |
| AArch64 (QEMU) | zlib | 7793.375 | 6685.5 | 7395.875 | 0.858× | 0.904× |
| RV64 (QEMU) | lz4 | 449.75 | 486.625 | 402.625 | 1.082× | 1.209× |
| RV64 (QEMU) | zlib | 7862.0 | 8215.5 | 3945.5 | 1.045× | 2.082× |

The six 14-module batches stayed below 100 ms. Both modes reproduced
all 42 individual objects and matched Clang's outputs. The default
batch was measured before adding the optional first-difference path.
The final compiler reproduced the pinned default x86-64 LZ4 and
deflate objects byte for byte. On QEMU, page mode zlib ran faster
than Clang on AArch64 and took over twice as long on RV64. Native
cross-target performance remains unmeasured.

### Pinned native comparison

Alternate forward and reverse order on CPU 2, nine trials of 256
round trips per executable. These are medians in µs, using the
[R40 link order](#longer-native-run-and-layout-sensitivity).
The combined guard column is an experiment with one conservative
OR check for both addresses. The final x86-64 page mode checks the two
effective addresses separately.

| Codec | R41 | Default | Combined guard | Page | Clang | Default / Clang | Page / Clang |
|---|---:|---:|---:|---:|---:|---:|---:|
| LZ4 | 58.113 | 57.027 | 59.145 | 55.363 | 41.926 | 1.360× | 1.320× |
| zlib | 1,341.602 | 1,328.059 | 1,519.172 | 1,202.523 | 1,144.387 | 1.160× | 1.051× |

Of 383,928 inner-loop probes in the x86-64 trace of `longest_match`,
the combined guard sent 29,510 to the byte chain. Separate checks
sent 1,362. The final code skipped the chain on 276,176 equal words.
Of 106,390 mismatches, the first-difference rule computed 95,922
exit pointers directly. The remaining 10,468 differed in byte eight
and used the original latch.

| Hottest backward jump region | Instructions | Branches | Stack accesses |
|---|---:|---:|---:|
| R41 and default | 18,031,804 | 4,535,972 | 1,344,230 |
| Combined guard | 14,021,908 | 3,000,480 | 1,344,230 |
| Page | 14,697,868 | 3,230,598 | 1,344,230 |
| Clang | 14,582,564 | 4,341,114 | 125,784 |

The two checks cost more instructions but took 20.8% less time on
zlib than the combined guard. The trace measures guest control flow,
not hardware mispredictions. Stack traffic remains high. Only zlib
with the additional read permission met 1.10× Clang in this pinned run.
The default and page builds use identical LZ4 objects. Changes between
those LZ4 timings reflect placement or noise. Neither LZ4 result
establishes a consistent speedup over R41.

## R43 loop bounds and register pressure

Repeat the [R39 command](#r39-memory-operands) with
`--previous build/llvm-object42` built from R42 (`4a74190`).
Use the default memory contract throughout. R43 applies the existing
word comparisons to [bounded pointer recurrences](../../docs/LLVM.md#bound-a-loop-scan).
The execution suite covers constant and guarded limits, a local buffer,
overlapping inputs, different strides, counter wrap and a shorter second
input ending at a protected page. Three new loops qualify on each ISA.

None of the 14 codec modules supplied the necessary evidence for
a new widened scan. In zlib's `longest_match`, the window pointer
comes from a structure field. The loop's counter bounds traversal
but gives no allocation size. R43 keeps the scalar reads there.
The x86-64 changes below come from allocation and memory operands.

### R43 paired results

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R42 batch ms | R43 batch ms | R42 text bytes | R43 text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 55.3 | 58.4 | 103,203 / 108,146 | 101,875 / 107,996 | 74,920 / 54,718 |
| AArch64 | 65.4 | 56.6 | 83,800 / 90,752 | 83,800 / 90,752 | 58,428 / 51,696 |
| RV64 | 63.4 | 74.8 | 128,388 / 114,660 | 128,388 / 114,660 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R42 | R43 | Clang | R43 / R42 | R43 / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 53.156 | 54.719 | 43.719 | 1.029× | 1.252× |
| x86-64 | zlib | 1421.062 | 1522.453 | 1229.406 | 1.071× | 1.238× |
| AArch64 (QEMU) | lz4 | 463.0 | 488.25 | 359.5 | 1.055× | 1.358× |
| AArch64 (QEMU) | zlib | 8495.875 | 8993.25 | 7163.25 | 1.059× | 1.255× |
| RV64 (QEMU) | lz4 | 447.375 | 501.125 | 396.25 | 1.12× | 1.265× |
| RV64 (QEMU) | zlib | 7959.0 | 8553.25 | 4379.0 | 1.075× | 1.953× |

All three median bitcode-to-ELF batches met 100 ms. All 42 objects
matched individual compilation, and both compilers matched Clang's
upstream output and serialized streams. The timings exclude the
frontend and linker. QEMU timings leave hardware performance open.
The x86-64 libraries shrank by 1,328 and 150 bytes respectively.
Neither cross target changed text size.

### Stack traffic and native runtime

Repeat the [R40 trace](#r40-loop-allocation-and-layout). The hottest
backward edge in `longest_match` was taken 277,532 times in both
builds. Stack accesses count explicit RSP-relative operands. The
register move column includes transfers between XMM and GPRs.

| Region | Build | Instructions | Stack accesses | Register moves |
|---|---|---:|---:|---:|
| longest_match | R42 | 18,031,804 | 1,344,230 | 1,422,218 |
| longest_match | R43 | 17,751,496 | 667,352 | 2,099,096 |
| LZ4 scan | R42 | 75,868 | 8,156 | 0 |
| LZ4 scan | R43 | 67,712 | 8,156 | 0 |

The allocator replaced 676,878 dynamic stack reads with register
transfers in the zlib region, a 50.4% drop in stack accesses. Folding
a comparison against a stack home removed a further 280,308
instructions while still reading the stack. The full LZ4 compression
function went from 762,988 to 726,506 instructions.

Two CPU 2 runs used nine trials of 256 round trips each, alternating
forward and reverse order. Medians are in µs. The repeat included
an experimental fourth executable.

| Run | Codec | R42 | R43 | Clang | R43 / Clang |
|---|---|---:|---:|---:|---:|
| First | LZ4 | 64.156 | 57.719 | 44.121 | 1.308× |
| First | zlib | 1,525.578 | 1,576.473 | 1,316.824 | 1.197× |
| Repeat | LZ4 | 62.570 | 61.922 | 44.641 | 1.387× |
| Repeat | zlib | 1,509.801 | 1,538.133 | 1,305.098 | 1.179× |

Neither codec met 1.10× Clang. LZ4 changed direction between the
short and pinned runs. Zlib took 3.3% and 1.9% longer than R42
in the pinned runs. Reducing stack traffic alone did not pay for
the transfers. An experimental latch checked the first exit before
updating the counter and reused the update's zero flag. It removed
838,148 more instructions from the region but took 1,580.059 µs
on zlib in the repeat. R43 omits that change.

## R44 caller bounds and spill costs

Use R43 (`94f6e8d`) as `--previous build/llvm-object43` in the
[R39 command](#r39-memory-operands) with the default memory contract.
The execution suite now checks eight [inferred parameter bounds](../../docs/LLVM.md#infer-bounds-from-callers)
on each target. The compiler widens a scan through two direct calls
and a constant displacement, plus a scan with call-site attributes.
A second caller guaranteeing only one byte prevents widening against
that input. A protected page follows its last readable byte. Separate
tests cover an intervening call and an escaping function address.

Neither call to zlib's `longest_match` supplies a window extent.
They pass a state pointer and an integer. The callee loads the window
pointer from the state. Even an extent on the state would leave
the window's size unknown. The compiler retains the scalar scan.

### R44 paired results

Each pair of text sizes lists LZ4 then zlib. Compilation ran on x86-64
for all targets. QEMU only ran the resulting cross-target executables.

| Target | R43 batch ms | R44 batch ms | R43 text bytes | R44 text bytes | Clang text bytes |
|---|---:|---:|---:|---:|---:|
| x86-64 | 67.7 | 66.6 | 101,875 / 107,996 | 101,875 / 107,996 | 74,920 / 54,718 |
| AArch64 | 58.0 | 62.1 | 83,800 / 90,752 | 83,800 / 90,752 | 58,428 / 51,696 |
| RV64 | 64.2 | 75.0 | 128,388 / 114,660 | 128,388 / 114,660 | 63,068 / 38,612 |

Median µs per round trip follow. Smaller ratios are faster.

| Target | Codec | R43 | R44 | Clang | R44 / R43 | R44 / Clang |
|---|---|---:|---:|---:|---:|---:|
| x86-64 | lz4 | 68.734 | 61.359 | 45.281 | 0.893× | 1.355× |
| x86-64 | zlib | 1446.188 | 1435.672 | 1287.156 | 0.993× | 1.115× |
| AArch64 (QEMU) | lz4 | 677.25 | 542.625 | 349.25 | 0.801× | 1.554× |
| AArch64 (QEMU) | zlib | 8641.625 | 8594.25 | 7308.0 | 0.995× | 1.176× |
| RV64 (QEMU) | lz4 | 617.125 | 502.5 | 447.375 | 0.814× | 1.123× |
| RV64 (QEMU) | zlib | 9244.125 | 9940.375 | 4446.25 | 1.075× | 2.236× |

The 14-module batches stayed under 100 ms including startup, verification
and file I/O. The C frontend and linker ran separately. All 42 objects
matched individual compilation byte for byte. The upstream checks and
serialized streams agreed with Clang. The three targets reported zero
inherited bounds on this corpus. The new positive cases come from the
execution suite. The x86-64 allocator rebuilt one address in deflate.
Cross-target timings measure emulation only.

### Spill placement and address reuse

The first experiment added a downstream latency bonus to the priority
of every live range in x86-64 loops. In a CPU 2 run of nine trials of
256 round trips each, the bonus took 56.695 µs for LZ4 and 1,502.031 µs
for zlib. Using [dependency costs](../../docs/LLVM.md#price-dependencies-before-spilling)
only to choose between XMM and stack homes took 54.418 and 1,479.910
µs in the same run. R44 keeps the original GPR priorities.

Repeat that protocol with the final compiler and an intermediate build
with only the spill policy changed. Alternate forward and reverse
order. Medians below are µs per round trip. The release compiler
reproduced the measured R44 binary byte for byte.

| Codec | R42 | R43 | Spill policy only | R44 | Clang | R44 / Clang |
|---|---:|---:|---:|---:|---:|---:|
| LZ4 | 58.641 | 53.961 | 54.281 | 62.758 | 46.062 | 1.362× |
| zlib | 1,449.371 | 1,513.609 | 1,477.664 | 1,452.852 | 1,260.289 | 1.153× |

Native zlib took 4.0% less time than R43 here and 0.7% less in the
short run. The pinned median was within 0.3% of R42. The LZ4 object
was byte-identical to R43 and its timing changed direction across
runs. The data do not establish a speedup for LZ4. Both codecs missed
the 1.10× target.

In the [R40 trace](#r40-loop-allocation-and-layout), the hottest
backward edge in `longest_match` was taken 277,532 times in each build.
R44 moved two address inputs back to the stack. A third input was a
constant offset from a still-live GPR. Rebuilding it with LEA at the
join replaced 106,736 XMM transfers. A one-byte alignment NOP executed
on those same entries. This experiment does not isolate hardware
transfer latency.

| Build | Instructions | Stack accesses | Register moves including MOVQ |
|---|---:|---:|---:|
| R43 | 17,751,496 | 667,352 | 2,099,096 |
| Spill policy only | 17,751,496 | 1,227,970 | 1,538,478 |
| R44 | 17,858,232 | 1,227,970 | 1,431,742 |

## R45 scalar code generation and bzip2

Save the R44 (`85fb2e4`) executable alongside the new one in `build/`.
Use LLVM 23.1.8, Linux cross sysroots and the [same LZ4 and zlib
sources as R44](#r44-caller-bounds-and-spill-costs). Run from the root.

```sh
python3 benchmarks/meaning/codec.py /path/to/lz4 /path/to/zlib \
    --cross /path/to/cross/usr --previous build/llvm-object44
python3 benchmarks/meaning/bzip.py /path/to/bzip2-1.0.8 --cross /path/to/cross/usr
```

The [bzip2 release](https://sourceware.org/pub/bzip2/bzip2-1.0.8.tar.gz)
has SHA-256 `ab5a03176ee106d3f0fa90e381da478ddae405918153cca248e682cd0c4a2269`.
Both builds use the upstream `BZ_NO_STDIO` option to omit floating-point
diagnostics and `-fno-pic` for static linking. Fiat compiles scalar
bitcode from all seven unmodified library sources. Clang compiles the
same sources at `-O2` with vectorization enabled and builds the common
driver. The test compares each compressed stream to the bundled
`sample1.bz2`, `sample2.bz2` and `sample3.bz2` at levels 1, 2 and 3
respectively. Every round trip checks the decompressed bytes. Timings
cover sample2 at level 2, including allocation and byte comparison,
excluding file I/O. Take the median of five alternating runs of eight
trips natively or two under QEMU.

### What the traces showed

Repeat the [R40 trace](#r40-loop-allocation-and-layout) on x86-64.
The zlib rows cover the interval of the busiest backedge in
`longest_match`. LZ4 rows cover all of `LZ4_compress_fast_extState`,
including the inlined generic compressor. Counts estimate executed
instructions from translated blocks. Stack accesses use RSP and
exclude LEA. Moves include register-to-register MOV and MOVQ.

| Region | Build | Instructions | Stack accesses | Register moves | Taken jumps |
|---|---|---:|---:|---:|---:|
| zlib | R44 | 17,858,232 | 1,227,970 | 1,431,742 | 945,522 |
| zlib | R45 | 16,725,840 | 1,227,970 | 812,178 | 945,522 |
| zlib | Clang | 14,582,564 | 125,784 | 586,068 | 1,026,336 |
| LZ4 | R44 | 726,506 | 88,554 | 169,572 | 43,318 |
| LZ4 | R45 | 693,474 | 88,554 | 152,956 | 43,318 |
| LZ4 | Clang | 521,664 | 14,192 | 70,856 | 34,918 |

The inner LZ4 word scan alone executed 67,712 instructions in both
Fiat builds and 94,648 in Clang. Fiat compared the end pointer against
a stack operand. Clang kept it in a register. In the zlib latch,
Fiat reloaded the mask and table base before an indexed halfword load.
Clang held both in registers. All three builds compared individual
bytes in the unrolled zlib scan.

For each latch, take the instructions from the mask AND (including
Fiat's preceding copy) through the final backward branch. Feed the
fallthrough path to `llvm-mca -mcpu=emeraldrapids -iterations=100`.
Replace numeric branch targets with symbolic destinations. R44, R45
and Clang took 1,210, 1,210 and 705 simulated cycles respectively.
R45 removed one modeled µop per iteration while leaving the load
dependency intact. The model omits actual branch outcomes and cache
misses. It cannot apportion the whole-program runtime gap.

### R45 paired results

All 42 original objects and 21 bzip2 objects matched their separate
builds byte for byte. Upstream examples, serialized output and all
three bzip2 samples matched. The x86-64 host ran the cross-target
binaries under QEMU. Only the x86-64 row measures native runtime.

| Target | LZ4 / Clang | zlib / Clang | bzip2 / Clang | bzip2 text Fiat / Clang (bytes) |
|---|---:|---:|---:|---:|
| x86-64 | 1.177× | 1.213× | 1.377× | 199,773 / 62,868 |
| AArch64 (QEMU) | 2.246× | 1.514× | 1.577× | 90,392 / 48,276 |
| RV64 (QEMU) | 1.591× | 2.905× | 3.206× | 117,492 / 36,010 |

Native x86-64 text fell from 101,875 to 98,995 bytes for LZ4 and
107,996 to 104,103 for zlib. Clang took 74,920 and 54,718 bytes.
The two other targets retained their R44 text sizes. The bzip2
library still takes more than three times Clang's text on x86-64 and
RV64. R44 rejected its funnel shifts.

The standard native run measured 129.125 µs for LZ4 and 3,538.719 µs
for zlib. R44 took 167.203 and 3,818.219 µs. On this shared host,
the difference varied substantially. A separate run pinned to CPU 2
used nine trials of 256 round trips, reversing order on alternate
trials. The intermediate build used narrow compares and copies with
the old arithmetic forms plus inverse small immediates.

| Native median µs | R44 | Intermediate | R45 | Clang |
|---|---:|---:|---:|---:|
| LZ4 | 68.473 | 63.953 | 68.516 | 64.449 |
| zlib | 1,944.262 | 1,927.328 | 1,900.598 | 1,527.977 |

The pinned LZ4 result was effectively flat against R44. Both runs
missed the zlib goal of 1.10×. The standard and pinned LZ4 medians
met 1.20×, but Clang's pinned LZ4 trials alone ranged from 41 to
98 µs. These timings do not establish a repeatable LZ4 speedup.

Compilation times below are median wall milliseconds per bitcode to
ELF batch, excluding the C frontend and linker. The repeat used 11
alternating trials per compiler on the same 14 modules, measured
separately from execution. The seven bzip2 modules form a separate
batch. All compilation ran on x86-64.

| Output | Standard R44 / R45 | Repeat R44 / R45 | bzip2 R45 |
|---|---:|---:|---:|
| x86-64 | 461.3 / 292.3 | 168.8 / 104.2 | 88.9 |
| AArch64 | 97.4 / 80.2 | 102.7 / 101.2 | 64.8 |
| RV64 | 147.7 / 191.7 | 98.1 / 94.1 | 69.3 |

R45 missed the 100 ms target on two targets in each run. Even the
unchanged R44 compiler varied widely. Compare paired runs before
attributing differences across rounds to the compiler.

## R46 loop residency

Repeat the [R45 commands](#r45-scalar-code-generation-and-bzip2) with
`ecf2696` as `--previous build/llvm-object45`. The [split](../../docs/LLVM.md#split-a-live-range-around-a-dependent-load)
uses the x86-64 result register. The AArch64 and RV64 runs check that
the other allocation paths still work.

### Where the two reloads went

The compiler found a load feeding a header phi through the loop latch
in zlib's `longest_match`. Giving both inputs high global priority
put the table base and mask in registers, but displaced a pointer
used in several byte comparisons. The final allocator gives the
pointer input to the normal register pool. It reloads the integer
mask once into RAX on entry to the outer loop. The stack slot stays
valid. Here is the measured x86-64 sequence in AT&T syntax.

```asm
# R45
mov     %r12,%r8
and     0x30(%rsp),%r8d
mov     0x28(%rsp),%rdi
movzwl  (%rdi,%r8,2),%r8d

# R46
mov     %r13,%r8
and     %eax,%r8d
movzwl  (%rcx,%r8,2),%r8d
```

The table uses the [R40 trace method](#r40-loop-allocation-and-layout)
and the [R45 LLVM-MCA settings](#what-the-traces-showed). The counts
cover the hottest backedge interval. Simulated cycles cover 100
repetitions of just the final block from the copy above through the
backward jump.

| Build | Instructions | Stack accesses | Register moves | Simulated cycles |
|---|---:|---:|---:|---:|
| R45 | 16,725,840 | 1,227,970 | 812,178 | 1,210 |
| R46 | 16,455,056 | 676,878 | 812,178 | 910 |
| Clang | 14,582,564 | 125,784 | 586,068 | 705 |

Each removed access executed 280,308 times. A new load on the
less frequent update path executed 9,524 times, giving a net
reduction of 551,092 accesses (44.9%). The exit comparison still
reads the stack. LZ4's x86-64 object was byte-identical to R45.
Zlib text fell from 104,103 to 104,068 bytes.

### Native execution

Median µs per round trip on the x86-64 host. The standard run used
five trials of 64 repetitions. The longer run pinned the process to
CPU 2 for nine trials of 256, alternating R45, R46, Clang with the
reverse order. Both used the same driver and input generator.

| Run | Codec | R45 | R46 | Clang -O2 | R46 / Clang |
|---|---|---:|---:|---:|---:|
| Standard | LZ4 | 73.156 | 82.875 | 55.656 | 1.489× |
| Standard | zlib | 2,061.359 | 2,216.547 | 1,791.531 | 1.237× |
| Pinned | LZ4 | 82.105 | 81.562 | 62.465 | 1.306× |
| Pinned | zlib | 2,098.910 | 2,043.488 | 1,857.801 | 1.100× |

Pinned zlib used 2.6% less time, but the shorter run moved in the
opposite direction. LZ4 missed 1.20× and the zlib result near 1.10×
did not repeat. On this host the trace shows a shorter dependency
chain more clearly than the timers show an end-to-end speedup.

### Compilation and cross-target execution

The 14-module times are median milliseconds from scalar bitcode to
ELF, excluding the C frontend and linker. The repeat alternates both
compilers for 11 trials on the same inputs. The seven bzip2 library
modules run separately. Compilation ran on x86-64 in every row.

| Output | Standard R45 / R46 | Repeat R45 / R46 | bzip2 R46 |
|---|---:|---:|---:|
| x86-64 | 100.2 / 98.1 | 86.6 / 92.7 | 67.7 |
| AArch64 | 111.2 / 117.7 | 82.5 / 114.3 | 87.7 |
| RV64 | 86.7 / 80.8 | 71.2 / 71.8 | 50.3 |

AArch64 missed the 100 ms goal in both runs. Individual and batched
compilation agreed byte for byte on 63 objects. All upstream outputs,
compressed streams and round trips matched. Bzip2 used one split in
`bzlib.c`. Native sample2 took 58,204 µs against Clang's 41,726 µs.
The x86-64 bzip2 library occupied 199,513 text bytes against 62,868.

| Execution | LZ4 / Clang | zlib / Clang | bzip2 / Clang |
|---|---:|---:|---:|
| x86-64 native, standard | 1.489× | 1.237× | 1.395× |
| AArch64 QEMU | 1.644× | 1.159× | 2.000× |
| RV64 QEMU | 1.085× | 1.931× | 3.601× |

QEMU ratios describe the emulator. Native measurements on both
cross-target architectures remain open.

## R47 local register reuse

Repeat the [R45 commands](#r45-scalar-code-generation-and-bzip2) with
`773bd1b` as `--previous build/llvm-object46`. Only x86-64 uses the
[new allocation pass](../../docs/LLVM.md#reuse-registers-inside-loop-blocks).

### Register traffic

The allocator changed 407 operand assignments in LZ4 and 47 in
`deflate.c`. Four LZ4 casts wrote early to the next destination while
keeping a stack copy. The table counts executed instructions from a
one-round QEMU x86-64 trace. It covers the entire LZ4 function including
the inlined compressor, and the hottest backward interval in zlib.

| Region | Version | Instructions | GPR copies | Stack references | Taken branches |
|---|---|---:|---:|---:|---:|
| LZ4_compress_fast_extState | R46 | 693,474 | 152,956 | 88,554 | 43,318 |
| LZ4_compress_fast_extState | R47 | 652,026 | 113,270 | 84,426 | 43,318 |
| longest_match | R46 | 16,455,056 | 812,178 | 676,878 | 945,522 |
| longest_match | R47 | 15,913,484 | 270,606 | 676,878 | 945,522 |

The zlib latch now masks the index and loads the next index into the
same register. The stack comparison remains. For 100 repetitions of
the latch, `llvm-mca -mcpu=emeraldrapids -iterations=100` estimated
710 cycles, down from 910. The model covers only that fragment.

### Native x86-64 round trips

Median microseconds, using the [R46 repeat protocol](#r46-loop-residency)
on CPU 2 for nine trials of 256 round trips in alternating order.

| Run | Codec | R46 | R47 | Clang -O2 | R47 / Clang |
|---|---|---:|---:|---:|---:|
| Standard | LZ4 | 72.828 | 56.172 | 47.625 | 1.179× |
| Pinned repeat | LZ4 | 53.879 | 55.758 | 48.359 | 1.153× |
| Standard | zlib | 1498.016 | 1501.609 | 1253.469 | 1.198× |
| Pinned repeat | zlib | 1399.598 | 1393.691 | 1245.129 | 1.119× |

LZ4 met the 1.20× target in both runs, though R46 was faster on the
repeat. Zlib missed 1.10× in both. Neither codec showed a repeatable
speedup over R46. Native text shrank from 98,995 to 97,587 bytes for
LZ4 and from 104,068 to 103,424 for zlib. Bzip2 sample2 took 47,111 µs
against Clang's 30,129 µs, with 198,415 versus 62,868 text bytes.

### Compilation and cross-target execution

Median milliseconds from scalar bitcode to ELF on x86-64. The repeat
alternates 11 trials per compiler for the 14 LZ4 and zlib modules.
Bzip2 has seven separate modules.

| Output | Standard R46 / R47 | Repeat R46 / R47 | bzip2 R47 |
|---|---:|---:|---:|
| x86-64 | 53.9 / 63.5 | 62.7 / 64.0 | 41.0 |
| AArch64 | 56.6 / 59.1 | 58.8 / 56.2 | 46.2 |
| RV64 | 62.5 / 56.8 | 66.4 / 59.8 | 44.4 |

All 63 objects matched between individual and batch compilation.
Upstream stream and round-trip checks passed. Under QEMU the AArch64
ratios to Clang were 1.487× for LZ4, 1.083× for zlib and 1.908× for
bzip2. RV64 gave 0.968×, 1.885× and 3.540× respectively. These
measure emulator performance only.

## R48 loop-carried arithmetic

Repeat the [R45 commands](#r45-scalar-code-generation-and-bzip2) with
`ac80327` as `--previous build/llvm-object47`. The [new schedule](../../docs/LLVM.md#shorten-loop-carried-arithmetic)
targets x86-64. The final version leaves all 42 LZ4 and zlib objects
byte-identical to R47 across the three targets.

### Rejected schedule for Adler-32

Before adding the serial-input check, the scheduler found 16 regrouped pairs across the module. In the
16-byte loop in `adler32_z`, the second running sum depended on
eight successive updates. The first running sum still needs 16.
For the loop from its first byte load through the backedge,
`llvm-mca -mcpu=emeraldrapids -iterations=100` estimated 3,310 cycles
for R47 and 2,410 for the trial. Both had 5,300 instructions and 5,200 µops.

To time just this module, run from the repository root with ZLIB set
to the upstream source directory. Each driver checks the checksum
`9b439071` and reports microseconds per 64 KiB call.

```sh
clang -O2 -fno-vectorize -fno-slp-vectorize -emit-llvm -c "$ZLIB/adler32.c" -o build/adler.bc
build/llvm-object47 tools/llvm_covers.json build/adler.bc build/old.o
build/llvm-object tools/llvm_covers.json build/adler.bc build/new.o
clang -O2 -c build/adler.bc -o build/clang.o
for v in old new clang
do
    clang -O2 benchmarks/meaning/adler.c build/$v.o -o build/adler-$v
    taskset -c 2 build/adler-$v
done
```

Each median below uses 11 trials alternating the order of all three
executables. The first and second runs used the same generated code.

| Trial | R47 | Without serial-input check | Clang -O2 |
|---|---:|---:|---:|
| First | 30.670 | 31.350 | 29.271 |
| Repeat | 29.223 | 29.992 | 27.860 |

The smaller loop lost 2.2% and 2.6% on this machine. R48 skips the
rewrite when successive inputs directly depend on one another. To
reproduce the rejected trial in a separate build, omit the `if (serial)`
return in `LoopRewrites::shorten` and rebuild `build/llvm-object`.

### Independent inputs

The [product microbenchmark](product.c) multiplies 4,096 odd integers
modulo 2^64. Clang's scalar frontend unrolled the loop eight times.
The scheduler found four pairs. This tests an isolated dependency
chain. It tells us little about compression throughput.

```sh
src=benchmarks/meaning/product.c
clang -O2 -fno-vectorize -fno-slp-vectorize -emit-llvm -c "$src" -o build/product.bc
build/llvm-object47 tools/llvm_covers.json build/product.bc build/old.o
build/llvm-object tools/llvm_covers.json build/product.bc build/new.o
clang -O2 -c build/product.bc -o build/clang.o
clang -O2 -c "$src" -o build/direct.o
for v in old new clang direct
do
    clang -O2 -DDRIVER "$src" build/$v.o -o build/product-$v
    taskset -c 2 build/product-$v
done
```

Median nanoseconds per call, 32,768 calls per trial, 11 trials in
alternating order. The driver checks the result in each process.
Each row times the two Fiat executables and one Clang executable.

| Clang input | R47 | R48 | Clang -O2 |
|---|---:|---:|---:|
| Same scalar bitcode | 5,438 | 2,835 | 5,373 |
| Direct C | 4,902 | 2,407 | 4,865 |

### Codec checks

Median milliseconds from scalar bitcode to ELF, 11 alternating trials
of 14 modules on x86-64. The C frontend and linker run separately.

| Output | R47 | R48 |
|---|---:|---:|
| x86-64 | 60.3 | 67.8 |
| AArch64 | 57.4 | 55.7 |
| RV64 | 65.7 | 64.7 |

The [pinned repeat](#r46-loop-residency) used nine alternating trials
of 256 round trips. The two Fiat executables matched byte for byte.
Their varying timings illustrate the noise in this measurement.

| Native microseconds | R47 | R48 | Clang -O2 | R48 / Clang |
|---|---:|---:|---:|---:|
| LZ4 | 58.195 | 58.195 | 44.629 | 1.304× |
| zlib | 1,477.574 | 1,515.672 | 1,329.461 | 1.140× |

The upstream examples and stream checks passed on native x86-64 and
under QEMU for AArch64 and RV64. The seven bzip2 modules had no
eligible pairs even before the serial-input check. Native sample2
took 48,004 µs against 35,119 µs for Clang. No codec speedup here.

## R49 interacting recurrences

Repeat the [R45 commands](#r45-scalar-code-generation-and-bzip2) with
`6297e2b` as `--previous build/llvm-object48`. For checksums use the
[R48 driver](#rejected-schedule-for-adler-32) with the same substitution.
All native timings below are medians on this x86-64 host.

### Adler-32

The [offline search](../../docs/LLVM.md#combine-interacting-loop-recurrences)
found 12 merge plans. The compiler used two in upstream `adler32.c`
on each target. A first attempt merged every pair of inputs using a
subtraction and scaled LEA. It took 38.106 µs against R48's 26.165 µs.
Improving register reuse removed 64 text bytes from that attempt,
but a second run still took 48.551 µs against 32.651 µs for R48.

The selected schedule computes local sums for the entire unrolled
block before combining them with the incoming state. Each row covers
11 trials alternating the order of all three binaries, pinned to CPU 2.
The driver times 4,096 calls on 64 KiB and checks `9b439071`.

| Microseconds per call | R48 | R49 | Clang -O2 |
|---|---:|---:|---:|
| Initial | 27.568 | 17.691 | 26.857 |
| Repeat | 27.263 | 16.640 | 26.140 |
| Final | 29.270 | 18.009 | 29.111 |

Only `adler32.o` changed among the 12 native library objects.
Its text grew from 2,554 to 2,602 bytes. Across all three targets
the final compiler reproduced the 42 objects used in the codec run
after the miner gained AND and XOR plans.

### Round trips

The standard [codec driver](codec.c) uses zlib level 6. The pinned
repeat uses nine alternating trials of 256 round trips on CPU 2.
The timing differences between the two Fiat builds on LZ4 illustrate
the variability of these measurements. Their LZ4 objects are identical.

| Native microseconds | R48 | R49 | Clang -O2 | R49 / Clang |
|---|---:|---:|---:|---:|
| LZ4 standard | 57.016 | 63.594 | 48.641 | 1.307× |
| LZ4 pinned | 51.078 | 56.484 | 43.254 | 1.306× |
| zlib standard | 1,366.156 | 1,371.094 | 1,246.922 | 1.100× |
| zlib pinned | 1,389.016 | 1,381.176 | 1,267.848 | 1.089× |

The faster checksum barely moved the level 6 result. To measure a
case with less compression work, change only the last argument of
`compress2` in the driver from 6 to 0. Link separately with each
compiler's library objects from the same scalar bitcode. Compare
the output streams before timing. The first run used 11 alternating
trials of 1,024 round trips. Timings varied widely, so the repeat
used 2,048 round trips and all six execution orders twice.

| Level 0 microseconds | R48 | R49 | Clang -O2 | R49 / Clang |
|---|---:|---:|---:|---:|
| First | 188.757 | 155.005 | 189.509 | 0.818× |
| Repeat | 108.080 | 80.838 | 105.060 | 0.769× |

Level 0 stores blocks without compression. The speedup applies to
that workload. LZ4 and the zlib match search still need separate work.

### Compilation and cross-target checks

Median milliseconds on x86-64 from scalar bitcode to ELF for all
14 modules. The final repeat alternated compilers over 11 trials.
The seven bzip2 library modules ran separately. The C frontend and
linker are excluded.

| Output | Standard R48 / R49 | Final repeat R48 / R49 | bzip2 R49 |
|---|---:|---:|---:|
| x86-64 | 60.7 / 55.3 | 80.0 / 86.1 | 50.5 |
| AArch64 | 47.7 / 48.1 | 68.4 / 61.0 | 45.8 |
| RV64 | 69.0 / 49.1 | 64.8 / 64.3 | 55.3 |

Upstream examples, stream comparisons and round trips passed.
Bzip2 had no matches. Native sample2 took 48,621 µs against Clang's
34,977 µs. The following ratios measure QEMU execution only.

| Target | LZ4 / Clang | zlib level 6 / Clang | bzip2 / Clang |
|---|---:|---:|---:|
| AArch64 | 1.129× | 1.095× | 1.637× |
| RV64 | 1.143× | 2.040× | 3.486× |

## R50 loop decomposition grammar

Repeat the [R45 commands](#r45-scalar-code-generation-and-bzip2)
with `fe2bdb8` as `--previous build/llvm-object49`. For Adler-32 use
the [isolated driver](#rejected-schedule-for-adler-32) with the same
substitution. The [new analysis](../../docs/LLVM.md#combine-interacting-loop-recurrences)
recovers the two Adler-32 decompositions on each target. Comparing
42 objects with R49 found changes only in the three Adler-32 objects.
Total text size for each library stayed the same.

### Graphs outside R49's vocabulary

`make llvm-object-check` generates 320 graphs with two to four states,
shared arithmetic and different operand orders. It checks that all
320 triggered decomposition and compares the results of 17 iterations
with Python integer arithmetic modulo 2^64. All passed on native x86-64
and under QEMU on AArch64 and RV64 with LLVM 18 and 23. Separate
fixtures cover seven inputs, negative counts, exposed intermediates
and pressure rejection. The mixed add/subtract graph in `feedback`
fits on AArch64 and RV64. The x86-64 register estimate rejects it.

The [three-accumulator benchmark](moments.c) uses ordinary C and the
scalar Clang frontend. Each executable checks every input length
from 1 through 4,096 against a direct loop before timing 32,768 calls.
The following commands build the three executables.

```sh
src=benchmarks/meaning/moments.c
clang -O2 -fno-vectorize -fno-slp-vectorize -emit-llvm -c "$src" -o build/moments.bc
build/llvm-object49 tools/llvm_covers.json build/moments.bc build/old.o
build/llvm-object tools/llvm_covers.json build/moments.bc build/new.o
clang -O2 -c build/moments.bc -o build/clang.o
for v in old new clang
do
    clang -O2 -DDRIVER "$src" build/$v.o -o build/moments-$v
    taskset -c 2 build/moments-$v
done
```

The compiler found one group in the pointer loop. An indexed version
using `data[i]` and `i < n` exceeded the pressure estimate on x86-64.
The pointer version took 2,014 ns with R49, 1,978 ns with R50 and
1,994 ns with Clang. These medians across all six execution orders
twice are too close to claim a speedup.

### Native x86-64 runtime

Median microseconds on CPU 2. The [R49 protocol](#r49-interacting-recurrences)
uses 11 alternating trials for Adler-32, 12 trials with all six orders
twice for level 0, and nine alternating trials for the standard codecs.

| Workload | R49 | R50 | Clang -O2 | R50 / Clang |
|---|---:|---:|---:|---:|
| Adler-32, 64 KiB | 15.425 | 15.518 | 24.798 | 0.626× |
| zlib level 0 round trip | 76.296 | 76.460 | 94.801 | 0.807× |
| zlib level 6 round trip | 1,234.488 | 1,237.441 | 1,117.484 | 1.107× |
| LZ4 round trip | 51.656 | 51.047 | 42.426 | 1.203× |

To separate directions, run the linked `codec.c` drivers with
`256 --phases`. Each prints compression and decompression times on
one line per library, LZ4 first. The driver checks restored bytes
outside the timer. These measurements use all six orders twice.
They are independent of the round-trip medians.

| Operation | R49 | R50 | Clang -O2 |
|---|---:|---:|---:|
| LZ4 compress | 34.772 | 35.176 | 29.864 |
| LZ4 decompress | 11.965 | 12.306 | 8.671 |
| zlib level 6 compress | 1,133.883 | 1,135.781 | 1,027.117 |
| zlib decompress | 64.037 | 62.861 | 59.676 |

The grammar retains R49's checksum gain. It does not cover the
multi-block match searches. The remaining zlib gap is concentrated
in compression. Both directions contribute on LZ4.

### Compilation and cross-target checks

Median milliseconds from scalar bitcode to ELF on x86-64, excluding
the C frontend and linker. The repeat alternated R49 and R50 for
11 trials on the same 14 modules. Bzip2 ran separately on seven
modules and had no decompositions.

| Target | Standard R49 / R50 | Repeat R49 / R50 | bzip2 R50 |
|---|---:|---:|---:|
| x86-64 | 53.9 / 68.2 | 54.9 / 54.1 | 42.9 |
| AArch64 | 50.8 / 48.7 | 50.3 / 51.4 | 37.8 |
| RV64 | 55.8 / 61.5 | 52.1 / 62.6 | 34.5 |

Upstream examples, stream comparisons and round trips passed.
Native bzip2 sample2 took 38,765 µs against Clang's 27,874 µs.
The following ratios measure the emulator only.

| QEMU target | LZ4 / Clang | zlib level 6 / Clang | bzip2 / Clang |
|---|---:|---:|---:|
| AArch64 | 1.402× | 1.216× | 1.814× |
| RV64 | 0.928× | 2.113× | 5.047× |

## R51 synchronized pointer advances

Run the [R45 commands](#r45-scalar-code-generation-and-bzip2) with
R50 (`92bf13d`) as `--previous build/llvm-object50`. The
[stream analysis](../../docs/LLVM.md#share-synchronized-pointer-advances)
found 32 pairs in LZ4 on each of x86-64 and AArch64. It found none
in zlib or bzip2. RV64 keeps both pointers. AArch64 and RV64 also
reuse registers for short pointer advances outside these pairs.

### What changed in the scan

Trace one round trip of the static x86-64 driver with
`qemu-x86_64 -d exec,nochain`, filtering to the address range of
`LZ4_compress_fast_extState` from `nm -S`. Map the executed blocks to
`objdump -d` and take the interval from the destination of the most
frequently taken backward branch through the branch itself.

R50 loaded from `(%r9)` and advanced both registers by eight. R51
loaded from `(%r9,%r8,1)` and advanced only `%r8`. The trace recorded
11,696 comparisons and 8,156 advances in both builds. Estimated
instructions in that interval fell from 67,712 to 59,556 (12%).
Both had 19,852 branches and 8,156 stack accesses. This interval
excludes entry and exit work. The x86-64 LZ4 text grew by 80 bytes.
All eleven x86-64 zlib library objects were byte-identical to R50.

`make llvm-object-check` also exercises lengths 0 through 32, every
first mismatch, identical pointers, backward steps, unequal strides
and a third block that stops on a sentinel. The sentinel sits just
before a protected page so reading the next byte would fault.

### Batch compilation and cross checks

Median milliseconds for the 14 LZ4 and zlib modules from scalar
bitcode to ELF, excluding the C frontend and linker. The repeat
alternated the two backends for 11 trials. Bzip2 used seven modules.
Clang ran once per module on the same bitcode with LLVM passes
disabled. Its total includes 14 process starts.

| Target | Standard R50 / R51 | Repeat R50 / R51 | Clang total | bzip2 R51 |
|---|---:|---:|---:|---:|
| x86-64 | 57.0 / 57.1 | 53.9 / 59.0 | 1,699 | 36.9 |
| AArch64 | 54.8 / 58.1 | 50.1 / 59.1 | 1,768 | 45.2 |
| RV64 | 62.7 / 60.6 | 62.1 / 71.3 | 1,853 | 38.8 |

The repeat was slower on all targets. Both sets of R51 medians
stayed below 100 ms. Combined LZ4 and zlib text fell by 1,572 bytes
on AArch64 and 1,820 on RV64. Upstream examples, stream comparisons
and round trips passed. Native bzip2 sample2 took 43,805 µs against
Clang's 30,002 µs. These cross-target ratios measure QEMU only.

| QEMU target | LZ4 / Clang | zlib level 6 / Clang | bzip2 / Clang |
|---|---:|---:|---:|
| AArch64 | 1.346× | 1.186× | 1.827× |
| RV64 | 1.085× | 1.456× | 3.333× |

### Native x86-64 timings

Medians in µs on one pinned CPU. The first two rows use nine
alternating runs of 256 round trips. The next two use 12 runs of
2,048 trips with zlib level 0. Only the zlib compression level
changed for this second driver. Adler-32 uses 11 runs of the
[isolated driver](#rejected-schedule-for-adler-32).

| Operation | R50 | R51 | Clang -O2 | R51 / Clang |
|---|---:|---:|---:|---:|
| LZ4 round trip | 56.527 | 50.477 | 44.047 | 1.146× |
| zlib level 6 round trip | 1,341.543 | 1,351.648 | 1,217.516 | 1.110× |
| LZ4 round trip, longer run | 52.802 | 51.665 | 42.979 | 1.202× |
| zlib level 0 round trip | 78.916 | 79.980 | 99.648 | 0.803× |
| Adler-32 | 16.951 | 17.001 | 29.251 | 0.581× |

For individual phases run `codec.c` with `256 --phases` in all six
orders twice. Repeat with `4096 --phases` and limit the timed loop
in `main` to LZ4 (z = 0). Times are µs per operation.

| Operation | R50 | R51 | Clang -O2 |
|---|---:|---:|---:|
| LZ4 compress | 40.008 | 36.857 | 33.496 |
| LZ4 decompress | 14.652 | 13.355 | 11.258 |
| zlib level 6 compress | 1,476.203 | 1,628.392 | 1,442.939 |
| zlib decompress | 68.156 | 85.586 | 83.040 |
| LZ4 compress, longer run | 36.560 | 37.131 | 32.205 |
| LZ4 decompress, longer run | 10.205 | 10.559 | 8.897 |

The direction reversed for both LZ4 phases in the longer run.
Even the identical zlib objects produced widely different timings.
The instruction saving is visible in the scan, but these measurements
do not establish a repeatable native speedup.

## R52 loop scheduling

Repeat the [R45 codec command](#r45-scalar-code-generation-and-bzip2)
with R51 (`9a79ea4`) as `--previous build/llvm-object51`. The
[scheduler](../../docs/LLVM.md#schedule-integer-operations-inside-loops)
uses x86-64 costs. AArch64 and RV64 serve as controls.

### Schedule selection

Arithmetic-only windows changed none of the twelve x86-64 library
objects. Including simple loads, address arithmetic and casts changed
21 windows. That experiment lost 35 folded loads and added 320 bytes
to CRC-32. The final version models two load ports and preserves
adjacent load pairs and their immediate consumers. It retains all 182
folded arithmetic loads and all 32 synchronized pointer pairs.

Comparing disassembled function bytes found just three changes.

- Four windows in `deflate_stored` reduced estimated peak live results.
  The function shrank by one byte. Alignment absorbed that byte.
- Two windows across `LZ4_decompress_safe_withPrefix64k` and
  `LZ4_decompress_safe_partial_usingDict` reduced estimated completion
  time. LZ4 text fell from 97,667 to 97,635 bytes including alignment.

### Compilation and controls

Median milliseconds from scalar bitcode to ELF for all 14 modules.
The standard run alternated five trials, the repeat eleven. Clang
compiled the same bitcode once per module with LLVM passes disabled.
Its total includes 14 process starts. All stream and example outputs
matched, and batch and individual builds produced identical objects.

| Target | Standard R51 / R52 | Repeat R51 / R52 | Clang total |
|---|---:|---:|---:|
| x86-64 | 62.4 / 74.9 | 75.9 / 71.3 | 1,731 |
| AArch64 | 52.6 / 47.5 | 52.7 / 51.9 | 1,475 |
| RV64 | 50.7 / 55.9 | 55.1 / 57.1 | 1,727 |

The default driver misses the three changed functions. Its timings
show the variation between runs. Values are native x86-64 medians
in µs, pinned to one CPU. Round trips use nine alternating runs of
256 calls. Individual phases use 12 runs of `256 --phases` in all six
orders twice.

| Operation | R51 | R52 | Clang -O2 |
|---|---:|---:|---:|
| LZ4 round trip | 53.207 | 52.512 | 43.848 |
| zlib level 6 round trip | 1,370.219 | 1,366.996 | 1,261.016 |
| LZ4 compress | 37.869 | 39.812 | 32.795 |
| LZ4 decompress | 12.453 | 13.726 | 8.906 |
| zlib compress | 1,253.713 | 1,288.478 | 1,146.796 |
| zlib decompress | 69.112 | 72.453 | 67.281 |

QEMU round-trip ratios versus Clang were 1.181× and 1.004× on
AArch64 and 1.182× and 1.496× on RV64 for LZ4 and zlib respectively.
These are emulator timings.

### Dictionary and stored-block paths

Link [schedules.c](schedules.c) in place of `codec.c` with each
compiler's twelve library objects. The driver checks that decoding
without the dictionary fails and compares output bytes for a contiguous
prefix, partial prefix and partial external dictionary. It also runs
zlib at level 0. All four checks passed on native x86-64 and under
QEMU on AArch64 and RV64.

Run the three linked drivers on one pinned x86-64 CPU with `2048`
as the sole argument, then repeat with `4096`. Use each of the six
orders twice per run. Columns below give median µs per operation for
the two runs. Each driver prints the four rows in this order.

| Operation | R51 | R52 | Clang -O2 |
|---|---:|---:|---:|
| LZ4 64 KiB prefix | 3.711 / 3.723 | 3.438 / 3.677 | 2.607 / 2.973 |
| LZ4 partial prefix | 3.527 / 3.681 | 3.679 / 3.597 | 2.832 / 2.776 |
| LZ4 partial external dictionary | 3.572 / 3.736 | 3.628 / 4.107 | 2.878 / 3.100 |
| zlib level 0 round trip | 80.539 / 83.351 | 79.700 / 83.709 | 100.127 / 104.997 |

The full prefix improved in seven of twelve paired trials in each
run. The external dictionary median regressed in both runs, by 1.6%
and 9.9%. The other two results changed direction. The local model
retained the compilation budget but did not reliably predict native
speedups. In particular, a shorter modeled path can still cost more
after register assignment.

## R53 offline schedule calibration

The [learned filter](../../docs/LLVM.md#calibrate-schedule-selection-offline)
is opt-in. R52 remains the default. It had a small advantage on the
held-out generated loops. All 42 default codec objects matched R52
byte for byte.

### Training and validation

The calibration host reported Intel Xeon Platinum 8573C. The trainer
interleaves two to five integer chains with optional indexed reads.
Each function has one loop and at most one schedule decision. It
emits source and candidate objects with the same backend, prefixes
their symbols and links both into one native driver. Each pair runs
a 257-iteration warmup and ten timed trials of 32,768 iterations,
alternating which binary runs first. Every pair must return equal
values. This differential check can miss errors shared by both orders.

The 2,048 training functions yielded 992 eligible windows. An
exploratory run used seed 5301. After freezing the class thresholds
and mask, seed 5302 yielded 769 eligible windows out of 1,536.
The codec inputs did not enter training. To collect fresh samples
on a pinned Linux x86-64 core and evaluate them, run from the root.

```sh
taskset -c 2 python3 tools/llvm_schedule.py --collect > train.txt
taskset -c 2 python3 tools/llvm_schedule.py --collect --seed 5302 --count 1536 > validation.txt
python3 tools/llvm_schedule.py --training train.txt --evaluate validation.txt
```

Native timings vary. To recover the checked-in mask and the reported
validation result use the [training rows](schedule-training.txt) and
[validation rows](schedule-validation.txt).

```sh
python3 tools/llvm_schedule.py
python3 tools/llvm_schedule.py --evaluate benchmarks/meaning/schedule-validation.txt
```

The mask `0xf644` accepted 691 of 769 alternatives. Those 691 changed
aggregate function size from 116,622 to 112,209 bytes, stack references
from 6,728 to 5,672 and register copies from 10,967 to 11,296. Of the
78 rejected alternatives, 60 were faster than source order. The
geometric mean of the per-loop median time ratios was 0.93556 with
all R52 candidates and 0.93705 with the learned filter. The latter
replays the paired measurements with ratio 1 for rejected candidates.
The difference is 0.16% in favor of R52.

### Codec results

Run the [R45 codec command](#r45-scalar-code-generation-and-bzip2)
with `--schedule-learned --previous build/llvm-object52` using
`9adf757` as the baseline. Medians below cover 14 scalar bitcode
modules to ELF in milliseconds. The standard run alternated five
trials, the repeat eleven. Clang ran once per module on the same
bitcode with LLVM passes disabled, including 14 process starts.

| Target | Standard R52 / learned | Repeat R52 / learned | Clang total |
|---|---:|---:|---:|
| x86-64 | 52.5 / 56.4 | 58.6 / 66.0 | 1,614 |
| AArch64 | 59.2 / 61.4 | 53.5 / 56.6 | 1,780 |
| RV64 | 60.0 / 56.7 | 55.4 / 56.1 | 1,779 |

One x86-64 repeat reached 183.7 ms. The 100 ms target applies here
to medians. Upstream examples, streams, individual and batch checks
passed. On x86-64 the filter accepted the four deflate schedules.
Both LZ4 windows belonged to class 5, absent from training. Keeping
source order restored the R51 LZ4 object and added 32 bytes. All
other objects matched R52.

Repeat the [dictionary driver](#dictionary-and-stored-block-paths)
with the learned objects. Native x86-64 medians in µs follow for
2,048 and 4,096 repetitions, twelve runs per compiler at each length.

| Operation | R52 | Learned | Clang -O2 |
|---|---:|---:|---:|
| LZ4 64 KiB prefix | 3.659 / 3.690 | 3.399 / 3.609 | 2.664 / 2.699 |
| LZ4 partial prefix | 3.500 / 3.594 | 3.606 / 3.584 | 2.669 / 2.768 |
| LZ4 partial external dictionary | 3.696 / 3.628 | 3.548 / 3.578 | 2.883 / 3.030 |
| zlib level 0 | 79.611 / 83.570 | 83.737 / 81.327 | 101.027 / 102.791 |

The full prefix and external dictionary medians improved in both
runs. The partial prefix changed direction, as did the identical
zlib objects. The default driver misses both changed functions.
Nine alternating runs of 256 round trips took 52.555 / 53.316 /
42.434 µs for LZ4 and 1,315.918 / 1,321.688 / 1,206.336 µs for
zlib level 6 in R52, learned and Clang order. These results give
little evidence for a general runtime win.

## R54 joint selection and allocation

The [joint policy](../../docs/LLVM.md#learn-instruction-and-register-choices-together)
chooses an instruction form and a register reuse policy from one
32-bit table. It is optional. The default emitted the same 42 codec
objects as R53 (`74a4b4b`).

### Training and independent validation

Compile the sources below with Clang 23 on Linux x86-64 using
`-O2 -fno-vectorize -fno-slp-vectorize -S -emit-llvm`. Save one
`.ll` file per translation unit in the indicated directories. The
collector also accepts equivalent `.bc` files.

| Directory | Release | Translation units |
|---|---|---|
| zstd | Zstandard 1.5.7 | All C files in lib/compress and lib/decompress plus lib/common/entropy_common.c and lib/common/fse_decompress.c |
| bzip2 | bzip2 1.0.8 | blocksort, bzlib, compress, crctable, decompress, huffman and randtable |
| lua | Lua 5.4.7 | All 34 C files in src |
| xxhash | xxHash 0.8.3 | xxhash.c |
| sqlite | SQLite 3.46.1 | sqlite3.c amalgamation, validation only |

The collector keeps up to 16 operations and five independent inputs
per expression. It renames values in definition and first-use order,
hashes width, operations and operands, and removes duplicate graphs.
It drops any SQLite graph with a matching training digest. No LZ4
or zlib data enters either set.

Run from the repository root with `build/llvm-object`, clang, llvm-as,
llvm-dis, llvm-objcopy, nm and objdump available. The native driver
executes only the reconstructed integer expressions. Use an available
CPU in place of 2 if needed.

```sh
taskset -c 2 python3 tools/llvm_joint.py --collect ir/{zstd,bzip2,lua,xxhash}/*.ll > train.txt
taskset -c 2 python3 tools/llvm_joint.py --collect ir/sqlite/*.ll --exclude train.txt > validation.txt
python3 tools/llvm_joint.py --training train.txt --evaluate validation.txt
```

To replay the [training](joint-training.txt) and
[validation](joint-validation.txt) measurements and check that the
online policy emits the selected variants, use the checked-in backend.

```sh
python3 tools/llvm_joint.py --evaluate benchmarks/meaning/joint-validation.txt
python3 tools/llvm_joint.py --verify ir/{zstd,bzip2,lua,xxhash}/*.ll
python3 tools/llvm_joint.py --verify ir/sqlite/*.ll --exclude benchmarks/meaning/joint-training.txt
```

Each row records a digest, a class and four groups of function bytes,
explicit stack references, register copies and median nanoseconds.
The harness tested each variant against Clang on 64 inputs and
compared the final results of all four timed variants. It rotated
and reversed order over eight trials of 8,192 dependent calls per
variant. Timings include the driver and the five-argument call.
The host reported Intel Xeon Platinum 8573C.

Classes need at least 16 examples. Candidate times relative to the
default are clipped to 0.8–1.2 before averaging. A candidate must
save at least 0.5% on that score without increasing any aggregate
static count. Among plans within half a percentage point of the best
score, smaller byte count wins, then fewer stack references and copies.
The default remains available. The mask trained on 1,190 expressions
was `0x00cc0fee`.

The table below gives geometric means of per-expression time ratios
for the 635 unseen SQLite graphs. The learned row replays each selected
variant. All 1,825 online function bodies matched the chosen machine
code byte for byte.

| Policy | Bytes | Stack references | Register copies | Time / default |
|---|---:|---:|---:|---:|
| Default | 76,068 | 6,350 | 10,133 | 1.00000 |
| Forms | 75,955 | 6,350 | 10,103 | 0.99794 |
| Ties | 74,890 | 6,350 | 9,808 | 0.98829 |
| Both | 74,685 | 6,350 | 9,785 | 0.99738 |
| Learned | 74,912 | 6,350 | 9,803 | 0.99015 |

The small graphs never distinguished the plans on stack references.
Register reuse alone gave the best time. Combining both choices for
every graph gave the fewest bytes.

### Full codec modules

Use the [R45 codec command](#r45-scalar-code-generation-and-bzip2)
with `--joint learned --previous build/llvm-object53`. The direct
backend flag is `--joint=learned`. The standard run alternated five
trials and the two repeats alternated eleven each. Times are median
milliseconds for all 14 modules from scalar bitcode to ELF. Clang's
total includes 14 process starts with LLVM passes disabled.

| Target | Standard R53 / R54 | Repeat R53 / R54 | Second repeat R53 / R54 | Clang total |
|---|---:|---:|---:|---:|
| x86-64 | 79.2 / 70.4 | 61.8 / 62.2 | 88.8 / 99.7 | 1,976 |
| AArch64 | 54.1 / 55.0 | 59.2 / 54.7 | 93.9 / 96.0 | 1,684 |
| RV64 | 68.9 / 62.9 | 171.5 / 127.1 | 79.4 / 73.9 | 1,926 |

The first RV64 repeat missed the 100 ms budget for both versions.
The policy affected only x86-64. All AArch64 and RV64 objects matched
R53. Upstream examples, stream comparisons and batch checks passed.
QEMU ratios to Clang for LZ4 and zlib were 1.173× and 1.147× on
AArch64 and 0.999× and 1.514× on RV64. These measure the emulator.

Across the twelve x86-64 library objects, 459 regions received a
non-default plan. The emitter used 45 alternative forms and considered
516 extra register ties. Combined text fell from 201,107 to 200,302
bytes. Native medians below are µs on one pinned CPU. Round trips
used nine alternating trials of 256 calls. Separate phases used all
six orders twice with `256 --phases`.

| Operation | R53 | R54 learned | Clang -O2 |
|---|---:|---:|---:|
| LZ4 round trip | 56.250 | 63.586 | 54.266 |
| zlib level 6 round trip | 1,551.680 | 1,578.746 | 1,433.414 |
| LZ4 compress | 46.174 | 44.785 | 40.758 |
| LZ4 decompress | 13.473 | 14.671 | 10.209 |
| zlib compress | 1,569.824 | 1,613.975 | 1,404.778 |
| zlib decompress | 91.606 | 77.121 | 77.179 |

The [dictionary driver](#dictionary-and-stored-block-paths) gave
the following medians for 2,048 / 4,096 calls.

| Operation | R53 | R54 learned | Clang -O2 |
|---|---:|---:|---:|
| LZ4 64 KiB prefix | 4.732 / 6.159 | 4.230 / 5.123 | 3.277 / 4.522 |
| LZ4 partial prefix | 4.284 / 5.829 | 4.869 / 5.960 | 3.848 / 4.232 |
| LZ4 partial external dictionary | 4.409 / 5.777 | 5.265 / 5.208 | 3.763 / 4.762 |
| zlib level 0 | 105.053 / 128.481 | 108.584 / 133.346 | 146.033 / 150.343 |

The isolated expression gains did not carry over to codec round
trips. The large variation across runs also limits conclusions
about individual paths. The default stays unchanged.

## R55 whole-program CoreMark

The direct backend emitted all six objects, including `main` and the POSIX
port. Both seed sets passed on all three targets. R54 already handled these
inputs. All 18 Fiat objects matched R54 byte for byte after the intrinsic
changes. This test adds a baseline for whole programs with calls across
translation units.

On Linux with Clang 23.1.8, LLD, llvm-size, static libc, cross GCC
sysroots and QEMU user mode, run from the repository root.

```sh
make build/llvm-object
git clone https://github.com/eembc/coremark.git ../coremark
git -C ../coremark checkout 96a71e474305e2ba177bcc5427a46f5429582bc8
python3 benchmarks/meaning/coremark.py ../coremark --cross /usr
```

Use `--cpus x86_64` for the native test alone on x86-64. The driver checks
the upstream MD5 manifest, builds the unmodified sources with
`USE_CLOCK=1`, `HAS_FLOAT=0` and runtime iteration counts, and links
each executable with Clang and LLD. Fiat and the scalar control consume
the same Clang -O2 bitcode with both vectorizers disabled. The scalar
control disables repeated LLVM optimization passes. The other control
uses Clang -O2 from C with its normal vectorization settings.

| Target | Fiat batch ms | Fiat text bytes | Clang scalar text bytes | Clang -O2 text bytes |
|---|---:|---:|---:|---:|
| x86-64 | 21.86 | 23708 | 15261 | 16933 |
| AArch64 | 20.65 | 18412 | 12076 | 13693 |
| RV64 | 21.70 | 22644 | 10829 | 10822 |

Times are medians of five fresh processes reading six bitcode files and
writing six ELF objects. They exclude Clang frontend work and linking.
The driver checks batch output against separate invocations. Its printed
Clang times include six process launches, so don't infer a backend
speedup from that comparison. Text is the sum of llvm-size's text
column before linking.

Each group used identical iteration counts across its three executables,
calibrated until all three reported at least ten CPU seconds. The driver
requires upstream validation and compares the seed, list, matrix, state
and final CRCs. The first run used three concurrent target jobs.
Times below are Linux process microseconds per iteration. Only x86-64 ran
on native hardware. The QEMU runs check correctness and say little about
target hardware speed. These are development measurements, not official
CoreMark scores.

| Runner | Seed | Iterations | Fiat | Clang scalar | Clang -O2 | Final CRC |
|---|---|---:|---:|---:|---:|---|
| x86-64 | 0 | 355882 | 55.557 | 43.474 | 47.343 | 600f |
| x86-64 | 0x3415 | 318589 | 73.400 | 51.608 | 48.626 | 5710 |
| QEMU AArch64 | 0 | 58832 | 449.009 | 223.830 | 249.602 | 1657 |
| QEMU AArch64 | 0x3415 | 71192 | 606.962 | 250.608 | 193.220 | dcd0 |
| QEMU RV64 | 0 | 91568 | 526.947 | 149.298 | 188.593 | 79dc |
| QEMU RV64 | 0x3415 | 94269 | 599.081 | 219.321 | 149.525 | afd2 |

A second native run without concurrent QEMU jobs validated both seeds.
For seed 0, 300812 iterations gave 56.781, 42.467 and 47.338 microseconds
per iteration in the same column order (CRC dfc8). For 0x3415, 317535
iterations gave 59.213, 41.356 and 40.779 (CRC 62a8). Across both runs
Fiat took 1.17–1.20 times Clang -O2 on seed 0 and 1.45–1.51 times on
0x3415. Two runs are too few to attribute the variation to a cause.

### Zstd module coverage

At R55, Zstandard 1.5.7 could not link as a complete Fiat build. For each
target, compile the 28 files below independently with the same Linux
target and sysroot settings as CoreMark. Set `z` to the source root and
`cpu` to x86_64, aarch64 or riscv64. In Bash, set `cross=()` for native
or `cross=(--sysroot=/usr/$cpu-linux-gnu --gcc-toolchain=/usr)` for cross.

```bash
out=$(mktemp -d)
for src in "$z"/lib/{common,compress,decompress}/*.c "$z"/examples/simple_{compression,decompression}.c; do
    base="$out/$(basename "$src" .c)"
    clang --target="$cpu-linux-gnu" "${cross[@]}" -O2 -static -fno-pic \
        -fno-vectorize -fno-slp-vectorize -I"$z/lib" -DZSTD_DISABLE_ASM=1 \
        -DZSTD_LEGACY_SUPPORT=0 -DZSTD_TRACE=0 -DXXH_NAMESPACE=ZSTD_ \
        -DDYNAMIC_BMI2=0 -DXXH_VECTOR=0 -emit-llvm -c "$src" -o "$base.bc" || exit 1
    build/llvm-object tools/llvm_covers.json "$base.bc" "$base.o" || echo "Rejected $src"
done
```

| Objects emitted | R54 | R55 |
|---|---:|---:|
| x86-64 | 10 | 17 |
| AArch64 | 12 | 18 |
| RV64 | 12 | 23 |

The unary covers and prefetch handling added 23 objects. Funnel shifts
added one more. Of the 26 remaining rejections, 11 first failed the scalar
integer or flat pointer check, nine hit aggregate arguments or calls,
three hit call contracts and three hit constant expressions. A successful
object here has no execution check.

## R56 Zstandard

Fiat emitted every object for the Zstandard 1.5.7 scalar library and
its two simple file examples. The run included 26 library translation
units from common, compress and decompress, plus the two upstream mains.
It excludes the full command-line utility, dictionary training and legacy
formats. No upstream C files changed.

Run on Linux with Clang 23.1.8, LLD, static libc, cross GCC sysroots
and QEMU user mode. Set the last argument to the toolchain prefix
containing the cross sysroots. Use `--cpus x86_64` for x86-64 alone.

```sh
make build/llvm-object
git clone --depth 1 --branch v1.5.7 https://github.com/facebook/zstd.git ../zstd
python3 benchmarks/meaning/zstd.py ../zstd --cross /usr
```

The driver adds `ZSTD_NO_INTRINSICS` and `XXH_NO_INLINE_HINTS` to the
[R55 flags](#zstd-module-coverage). The first disables explicit SIMD
implementations. Disabling Clang's two automatic vectorizers alone leaves
SIMD arithmetic in `zstd_lazy.c` on x86-64 and AArch64. Replaying the
original R55 bitcode produced 82 of 84 objects, up from 58. The two
remaining modules fail with `unsupported vector operation`.

Clang generates scalar -O2 bitcode once per target. Fiat and Clang
with repeated IR passes disabled each emit all 28 objects from it.
Clang and LLD link the static executables. Each time below is the median
of five new Fiat processes, including bitcode reads and object writes.
It excludes C compilation, linking and execution.

| Target | Runner | Objects | Batch ms | Payloads matched |
|---|---|---:|---:|---:|
| x86-64 | native | 28/28 | 195.25 | 7/7 |
| AArch64 | QEMU | 28/28 | 210.72 | 7/7 |
| RV64 | QEMU | 28/28 | 224.99 | 7/7 |

The inputs range from empty to 1,040,000 bytes and include a single
byte, all byte values, pseudorandom data, repeated blocks and a payload
at the 128 KiB block boundary. The two upstream compressors must emit
identical level-one frames. Each upstream decompressor runs on the other
compiler's frames. Since it discards the output, a separate Clang-built
reader links against each set of library objects and sends every decoded
byte to the driver for comparison with the original. This checks the
tested paths and inputs. It does not establish runtime parity, formal
equivalence or coverage of every public API.

## R57 SIMD byte masks

The [byte mask lowering](../../docs/LLVM.md#lower-simd-byte-masks) accepts
the remaining two R55 Zstandard modules. All 84 original bitcode files
now produce objects. The `--simd` run also rebuilds all 28 translation
units per target without R56's two extra macros. Clang 23.1.8 still
disables automatic loop and SLP vectorization for Fiat input. This
preserves the library's explicit SSE2 and NEON expressions. RV64 uses
the scalar implementation.

Use the [R56 checkout and Linux tools](#r56-zstandard) plus LZ4 v1.10.0
and zlib v1.3.1. For a native-only run on a machine where CPU 2 is
available, run the last two commands in sequence.

```sh
python3 benchmarks/meaning/zstd.py ../zstd --simd --cross /usr
taskset -c 2 python3 benchmarks/meaning/zstd.py ../zstd --simd --cpus x86_64
taskset -c 2 python3 benchmarks/meaning/codec.py ../lz4 ../zlib --cpus x86_64
```

The simple examples still exercise level one. The additional Clang-built
`zstd_row.c` driver forces the lazy strategy and row matcher with search
logs 4, 5 and 6. It compresses 256 KiB of mostly repeating input. Each
library must decode its output exactly and produce matching frames at
all three widths. The direct mask fixtures in `spikes/llvm_object_check.py`
also compare against a scalar loop, including single-match cases that
distinguish each lane.

### Results on the Linux workstation

| Target | Objects | Fiat batch ms | File payloads | Row widths |
|---|---:|---:|---:|---:|
| Native x86-64 | 28/28 | 204.78 | 7/7 | 3/3 |
| QEMU AArch64 | 28/28 | 380.65 | 7/7 | 3/3 |
| QEMU RV64 | 28/28 | 252.81 | 7/7 | 3/3 |

These are host compilation times from the three-target run. The
median of five Fiat invocations includes reading bitcode and writing
objects. It excludes C compilation, linking and execution. QEMU only
runs the resulting programs.

The native comparison below uses one logical CPU on an Intel Xeon
Platinum 8573C. Each entry is the median of five samples in microseconds
per compression and decompression round trip, including the comparison
of restored bytes. Each sample follows one warmup and averages 32
iterations for Zstandard and 64 for LZ4 and zlib. The latter two use
the existing 64 KiB codec workload. Clang -O2 compiles the upstream C
with normal vectorization. The additional Zstandard control uses the
same bitcode as Fiat with repeated LLVM IR passes disabled.

| Workload | Fiat µs | Clang same BC µs | Clang -O2 µs | Fiat / -O2 |
|---|---:|---:|---:|---:|
| Zstandard 16-byte rows | 2784.500 | 1396.719 | 1139.844 | 2.443 |
| Zstandard 32-byte rows | 2582.719 | 1313.125 | 1502.750 | 1.719 |
| Zstandard 64-byte rows | 2751.938 | 1766.531 | 1557.281 | 1.767 |
| LZ4 | 59.062 | — | 52.906 | 1.116 |
| zlib | 1516.094 | — | 1255.062 | 1.208 |

Timing varied on this shared machine. The unpinned run gave ratios
of 3.60, 2.30 and 1.85 for the three Zstandard widths, 1.05 for LZ4
and 1.06 for zlib. The pinned 14-module LZ4 and zlib batch took 102.5 ms
in Fiat. Clang took 1660 ms with separate invocations on scalar bitcode.
Those process counts differ. These results establish a runtime gap on
the row workloads but do not isolate how much comes from the SIMD
sequence, the allocation barrier or other code in the two libraries.

## R58 register allocation across byte masks

Use the [R57 sources and build](#r57-simd-byte-masks). Save the R57
executable as `build/llvm-object57` in the same directory as
`libmeaning.so` before rebuilding. The comparison uses one bitcode
input per translation unit for both Fiat versions.

```sh
taskset -c 2 python3 benchmarks/meaning/zstd.py ../zstd --simd --cpus x86_64 --previous build/llvm-object57
taskset -c 2 python3 benchmarks/meaning/codec.py ../lz4 ../zlib --cpus x86_64 --previous build/llvm-object57
python3 benchmarks/meaning/zstd.py ../zstd --simd --cross /usr --cpus aarch64 riscv64
```

### Where time went

On x86-64 a separate diagnostic build sampled the interrupted instruction
pointer with a 1 ms Linux ITIMER_PROF timer over 600 iterations per width.
Mapping samples to disassembly put 839 of 1151 R57 samples in three
`ZSTD_RowFindBestMatch_noDict_4_*` functions, compared with 455 of 576
for Clang -O2. The samples locate hot functions. They cannot determine
the cost of individual instructions.

The table counts static instructions in those three functions. Stack
references count disassembled instructions containing `(%rsp`, which
includes local arrays and address calculations. Broadcasts count PSHUFD
instructions. The intermediate build only removed register barriers on
LLVM intrinsics that emit no code.

| Build | Instructions | Stack references | Broadcasts | PMOVMSKB |
|---|---:|---:|---:|---:|
| R57 | 2107 | 534 | 7 | 7 |
| Omitted hints and declarations | 1990 | 414 | 7 | 7 |
| R58 | 1946 | 358 | 3 | 7 |
| Clang -O2 | 1199 | 126 | 3 | 7 |

Across all row functions in `zstd_lazy.o`, R58 reused 60 broadcasts
at 105 SSE2 mask sites. All 84 original Zstandard bitcode inputs
compiled. The seven file payloads and three forced row widths passed
on all three targets. AArch64 and RV64 execution used QEMU.

### Native timing

Times are median microseconds per round trip on CPU 2 of a Xeon
Platinum 8573C. The Zstandard comparison alternated build order over
ten trials with 32 iterations per width. The existing LZ4 and zlib
driver used five trials with 64 iterations each. Both check output
before timing. The Clang column uses -O2 from C.

| Input | R57 | R58 | Clang | R58 / R57 | R58 / Clang |
|---|---:|---:|---:|---:|---:|
| Zstandard 16-byte rows | 2299.59 | 2365.16 | 1090.48 | 1.029 | 2.169 |
| Zstandard 32-byte rows | 2269.72 | 2133.25 | 1195.97 | 0.940 | 1.784 |
| Zstandard 64-byte rows | 2220.73 | 2136.77 | 1461.09 | 0.962 | 1.462 |
| LZ4 | 57.50 | 55.02 | 51.98 | 0.957 | 1.058 |
| zlib | 1482.69 | 1429.09 | 1188.80 | 0.964 | 1.202 |

Pinned median batch emission for 28 Zstandard modules was 325.7 ms
versus 296.6 ms for R57. The 14 LZ4 and zlib modules took 91.1 ms
versus 86.6 ms. These times exclude C compilation and linking.

To separate the row matcher from the rest of the library, a second
experiment replaced only R57's `zstd_lazy.o`. A 12-trial rotation with
96 iterations per width and all four builds in the disassembly table
gave R58/R57 ratios of 1.064, 1.209 and 0.949 (ratios of medians).
A tighter comparison alternated just the two Fiat binaries over 20
pairs of 64 iterations. Median paired ratios were 0.944, 0.988 and
0.975. R58 won 16, 12 and 12 pairs respectively. All runs used the
same pinned CPU. The different runs disagree on the direction for
two widths. The reductions in static stack references and broadcasts
are reproducible. A consistent runtime win remains unconfirmed.

## R59 prefetch inputs and register transfers

Save the R58 executable as `build/llvm-object58`. Repeat the R58 commands
with that path and add `--row-stats` to the native Zstandard command.
This requires `llvm-objdump`. The counts cover the same three x86-64
symbols as R58 and include padding up to the next symbol. Register
MOVQ includes transfers to and from XMM registers. Stack references
include local arrays.

| Build | Instructions | Stack references | Register MOVQ | LEAQ |
|---|---:|---:|---:|---:|
| R58 | 1946 | 358 | 370 | 165 |
| Remove private prefetch inputs only | 1843 | 350 | 355 | 116 |
| R59 | 1811 | 350 | 328 | 116 |
| Clang -O2 | 1199 | 126 | 42 | 59 |

Clang issued 49 prefetch instructions. Both Fiat versions omitted the
hints. R58 still computed their addresses. Removing private inputs
closed 103 of the 747 instructions between R58 and Clang. Direct
argument and select transfers closed another 32 including changes in
padding. Register MOVQ and stack accesses still differ by 286 and
224 respectively. These counts alone cannot predict execution time.

### Native x86-64 results

The repeat run on CPU 2 gave these median microseconds per round trip.
The Zstandard comparison uses the optimized Clang build. The codec
harness uses its ordinary Clang build.

| Input | R58 | R59 | Clang | R59/R58 | R59/Clang |
|---|---:|---:|---:|---:|---:|
| Zstandard 16-byte rows | 2520.95 | 2508.78 | 1258.81 | 0.995 | 1.993 |
| Zstandard 32-byte rows | 2437.28 | 2318.09 | 1407.03 | 0.951 | 1.648 |
| Zstandard 64-byte rows | 2378.30 | 2278.03 | 1718.16 | 0.958 | 1.326 |
| LZ4 | 52.27 | 52.56 | 52.31 | 1.006 | 1.005 |
| zlib | 1448.38 | 1458.50 | 1309.50 | 1.007 | 1.114 |

Median batch emission took 329.85 ms for 28 Zstandard modules (R58
344.64 ms) and 92.4 ms for 14 LZ4 and zlib modules (R58 91.9 ms).
A separate 12-pair run alternating the two compilers on the same
Zstandard bitcode gave a median R59/R58 time ratio of 0.969.

Replacing only R58's row matcher object in the R58 diagnostic setup
gave median paired ratios of 0.968, 0.964 and 0.987 over 20 alternating
pairs of 64 iterations. R59 won 11, 12 and 10 pairs. The first codec
run had LZ4 at 1.164 and zlib at 1.026 relative to R58. Over 40 more
alternating pairs of 128 iterations, the median ratios were 1.036
and 0.981. LZ4's middle half ranged from 0.907 to 1.197. The results
leave a possible LZ4 regression and give little evidence of a reliable
runtime gain across workloads.

All 28 modules emitted on each target. The seven input frames and the
three row widths matched Clang on native x86-64 and under QEMU on
AArch64 and RV64. Each decoder recovered all seven input payloads
from the other compiler's frames.

## R60 shared scalar storage

Repeat the R59 commands with `--previous build/llvm-object59`. The
x86-64 `--row-stats` counts include alignment padding. The two
intermediate builds isolate the changes in the same three matchers.

| Build | Instructions | Stack references | Register MOVQ | MOVL between registers |
|---|---:|---:|---:|---:|
| R59 | 1811 | 350 | 328 | 64 |
| Share cast storage | 1764 | 329 | 314 | 64 |
| Also reuse dying binary operands and prefer cast sources | 1741 | 329 | 298 | 64 |
| R60 | 1722 | 329 | 298 | 44 |
| Clang -O2 | 1199 | 126 | 42 | 60 |

The last change removed redundant extensions after logical right shifts.
Across the entire `zstd_lazy.o` module, 2189 casts shared an existing
location. Some of those casts already cost no instructions under R59.
The three matchers closed 89 of the 612 instructions between R59 and
Clang. They still contain 256 more register MOVQs and 203 more stack
references than Clang.

### Native x86-64 measurements

Median microseconds per round trip on CPU 2, using the R59 harness
and Clang settings.

| Input | R59 | R60 | Clang | R60/R59 | R60/Clang |
|---|---:|---:|---:|---:|---:|
| Zstandard 16-byte rows | 2172.44 | 2128.20 | 1163.34 | 0.980 | 1.829 |
| Zstandard 32-byte rows | 2119.00 | 2213.55 | 1273.44 | 1.045 | 1.738 |
| Zstandard 64-byte rows | 1993.50 | 2069.98 | 1526.92 | 1.038 | 1.356 |
| LZ4 | 51.17 | 51.08 | 46.91 | 0.998 | 1.089 |
| zlib | 1426.53 | 1298.83 | 1281.69 | 0.910 | 1.013 |

LZ4 text shrank from 96,896 to 94,240 bytes and zlib from 102,828 to
99,916. The Zstandard batch took 340.8 ms for 28 modules versus
327.1 ms for R59. Alternating compilers on the same bitcode over
12 pairs gave a median R60/R59 emission time ratio of 1.021. The
14 LZ4 and zlib modules took 93.2 ms versus 92.1 ms.

In a separate comparison, only `zstd_lazy.o` changed in the R58
diagnostic setup. Over 20 alternating pairs of 64 iterations per width,
median R60/R59 ratios were 0.937, 0.972 and 0.970. R60 won 16, 11
and 12 pairs. The wider rows ran slower in the full library comparison
above, so the smaller matchers do not establish a general speedup.

All 84 Zstandard target-module combinations emitted. Native x86-64 and
QEMU AArch64 and RV64 matched Clang on seven compressed frames and all
three forced row widths. Both decoders recovered the seven payloads
from each other's frames.

## R61 fixed register shift counts

Repeat the R60 commands with `--previous build/llvm-object60` and
`--row-stats` on the x86-64 Zstandard run. The three matchers use
31 variable shifts. Six now read a count already in RCX. Across all
of `zstd_lazy.o`, the emitter recorded 123 such sites.

| Build | Instructions | Stack references | Register MOVQ | LEAQ |
|---|---:|---:|---:|---:|
| R60 | 1722 | 329 | 298 | 116 |
| R61 | 1673 | 276 | 299 | 116 |
| Clang -O2 | 1199 | 126 | 42 | 59 |

The fixed assignment changed which registers were free for the other
values. MOVQs into RCX fell from 75 to 69, including loads. Total
register MOVQs rose by one. Stack references fell by 53. These counts
include local arrays and the instruction totals include padding.

### Native x86-64 measurements

Median microseconds per round trip on CPU 2 with the same builds
and inputs as R60.

| Input | R60 | R61 | Clang | R61/R60 | R61/Clang |
|---|---:|---:|---:|---:|---:|
| Zstandard 16-byte rows | 1983.88 | 1876.98 | 1057.36 | 0.946 | 1.775 |
| Zstandard 32-byte rows | 1841.88 | 1852.58 | 1139.47 | 1.006 | 1.626 |
| Zstandard 64-byte rows | 1784.75 | 1866.58 | 1342.25 | 1.046 | 1.391 |
| LZ4 | 53.50 | 54.19 | 45.44 | 1.013 | 1.193 |
| zlib | 1257.92 | 1265.39 | 1129.80 | 1.006 | 1.120 |

Batch emission for 28 Zstandard modules took 293.85 ms versus 300.40 ms
for R60. Over 12 alternating pairs on identical bitcode, the median
R61/R60 emission time ratio was 1.003. The 14 LZ4 and zlib modules
took 86.0 ms versus 83.6 ms.

Replacing only `zstd_lazy.o` in the R58 diagnostic setup gave median
R61/R60 ratios of 0.932, 0.994 and 1.032 for 16, 32 and 64-byte rows
over 20 alternating pairs of 64 iterations. R61 won 11, 10 and 6 pairs.
Both comparisons show a slowdown for 64-byte rows. The smaller static
instruction count did not produce a consistent runtime improvement.

All 84 Zstandard target-module combinations emitted. Native x86-64 and
QEMU AArch64 and RV64 matched Clang on seven compressed frames and
three row widths. Both decoders recovered the original seven payloads.

## R62 destructive chains

Save the R61 executable as `build/llvm-object61`. R62 below refers to
the opt-in `--joint=chains` mode. The default keeps the R61 allocation.

```sh
taskset -c 2 python3 benchmarks/meaning/zstd.py ../zstd --simd --chains --row-stats --cpus x86_64 --previous build/llvm-object61
taskset -c 2 python3 benchmarks/meaning/codec.py ../lz4 ../zlib --joint chains --cpus x86_64 --previous build/llvm-object61
```

The intermediate build
keeps the new operand loads and omits the backwards allocation pass.

| Build | Instructions | Stack references | Register MOVQ | LEAQ |
|---|---:|---:|---:|---:|
| R61 | 1673 | 276 | 299 | 116 |
| Direct operand loads | 1636 | 276 | 257 | 116 |
| R62 | 1609 | 276 | 236 | 116 |
| Clang -O2 | 1199 | 126 | 42 | 59 |

The three matchers assigned 26 producer results across 21 chains.
Direct loads removed 42 register MOVQs. The chain pass removed 21
more. The instruction counts include alignment padding. Across all of
`zstd_lazy.o`, the allocator recorded 276 chains and 296 assignments.

### Native x86-64 measurements

The standard harness reported these median microseconds per round trip
on CPU 2. The Zstandard comparison uses the optimized Clang build.
Other local checks ran concurrently during parts of the first run.

| Input | R61 | R62 | Clang | R62/R61 | R62/Clang |
|---|---:|---:|---:|---:|---:|
| Zstandard 16-byte rows | 2718.81 | 3083.89 | 1345.73 | 1.134 | 2.292 |
| Zstandard 32-byte rows | 2418.25 | 2640.64 | 1476.31 | 1.092 | 1.789 |
| Zstandard 64-byte rows | 2490.53 | 2423.38 | 1802.89 | 0.973 | 1.344 |
| LZ4 | 56.47 | 69.53 | 51.05 | 1.231 | 1.362 |
| zlib | 1523.50 | 1593.11 | 1416.72 | 1.046 | 1.125 |

The first Zstandard batch took 410.9 ms for 28 modules versus 359.0 ms
for R61. The 14 codec modules took 101.3 ms versus 108.3 ms. The latter
fell from 94,240 to 93,424 text bytes for LZ4 and from 99,893 to 99,368
for zlib.

To check sensitivity to run order, a second codec run rotated four
binaries over 20 trials of 64 iterations. Median paired time ratios
against R61 were 0.977 for LZ4 and 1.034 for zlib. R62 won 12 and
7 pairs respectively. The direct-load build alone gave 0.916 and
0.987. The first LZ4 slowdown did not reproduce. The zlib regression
remains a concern.

In the R58 setup with only `zstd_lazy.o` replaced, 20 alternating
R62/R61 pairs gave median ratios of 0.880, 0.992 and 0.994 at 16, 32
and 64 bytes. R62 won 16, 10 and 10 pairs. Rotating R61, the direct
loads build, R62 and Clang over 20 trials of 32 iterations per width
gave R62/R61 ratios of 1.032, 1.053 and 1.035. R62 won 7, 8 and 7
pairs. The direction depends on the run. We kept the existing default.

Two 12-pair runs alternating compilers on identical Zstandard bitcode
gave median R62/R61 emission time ratios of 1.038 and 1.004. Native
x86-64 and QEMU AArch64 and RV64 matched Clang on seven compressed
frames and all three row widths. Both decoders recovered the original
seven payloads.

## R63 mixed SQLite

Use the unmodified [SQLite 3.46.1 amalgamation](https://www.sqlite.org/2024/sqlite-autoconf-3460100.tar.gz)
with LLVM 23, Clang, LLD, static Linux libraries and qemu-user. The cross
option expects target sysroots under the GCC installation prefix. For a
native x86-64 run alone replace `--cross /usr` with `--cpus x86_64`.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
python3 benchmarks/meaning/sqlite.py ../sqlite-autoconf-3460100 --cross /usr --report build/sqlite-report
```

Clang builds scalar -O2 bitcode with threads and extension loading disabled.
The script rewrites internal fastcc definitions and calls to the C ABI before
llvm-extract separates the functions. Its text filter is specific to this
build. It leaves floating point, variadic definitions, wide values,
synchronization and selected intrinsics with Clang, along with global data.
A failed Fiat compile stops the test. The TSV files show each decision.
Fiat handles sqlite3_open, sqlite3_prepare_v2, sqlite3_exec and sqlite3BtreeInsert.
Clang still handles sqlite3_step and sqlite3VdbeExec.

The mixed executable links Fiat and Clang objects. The split control uses
Clang for both partitions. The unsplit control keeps the original bitcode
and calling conventions. Each runs 4,096 prepared inserts, commit and
rollback, an index build, updates, a range join, grouped and sorted results,
a floating average and an integrity check. All nine binaries produced
identical output ending in `ok` (SHA-256
`513f9d50fa7f0d1b8ef430605932faa37cb053f37adcae4f20910bfb46cbaee7`).
This exercises one workload on an in-memory database.

One pinned Linux x86-64 run, in milliseconds, including tool startup but
excluding C frontend and linking. The selected columns cover identical
functions. Add split preparation, Fiat and remainder for the mixed build.

| Target | Fiat definitions | Split preparation | Fiat selected | Clang selected | Clang remainder | Clang unsplit |
|---|---:|---:|---:|---:|---:|---:|
| x86-64 | 1373/1481 | 3172.5 | 541.5 | 8781.3 | 1957.9 | 10739.3 |
| AArch64 | 1374/1479 | 4486.0 | 1010.5 | 11150.5 | 2463.1 | 10512.9 |
| RV64 | 1385/1489 | 2993.8 | 485.8 | 8692.9 | 1896.5 | 10278.5 |

On x86-64 the selected backend speedup was 16.2×. Including partitioning
and the Clang remainder reduced it to 1.89×. Mixed object text totaled
1,587,801 bytes against 918,280 unsplit. Median native ms/database were
14.52 mixed, 10.06 split and 8.52 unsplit across 12 rotating trials of
12 databases each. A longer run on another core (21 trials of 24) measured
10.99, 8.04 and 8.09 respectively. The median paired mixed/unsplit ratio
was 1.35× with an interquartile range of 1.23–1.44×. Use QEMU only for
correctness here.

A separate 1 ms CPU timer profile over 480 databases attributed 995 of
1,579 samples to Fiat code, 421 to Clang SQLite and 163 elsewhere.
sqlite3VdbeExec alone accounted for 330. Function coverage overstates
how much of the execution time this experiment puts under Fiat.

## R64 standalone SQLite

Use the R63 source tree and toolchain. The standalone run skips partitioning
and sends the same complete bitcode file to Fiat and Clang.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
taskset -c 2 python3 benchmarks/meaning/sqlite.py ../sqlite-autoconf-3460100 --cross /usr --standalone
```

Choose an available core for taskset. Use `--cpus x86_64` for the native
run alone. The script checks every defined text symbol in the bitcode
against the ELF function table, including sqlite3_step and sqlite3VdbeExec.
It then links the driver against one SQLite object per executable. Clang
still builds the C driver and produces the input bitcode. LLD links the
static Linux runtime. No Clang-generated SQLite object enters the Fiat link.

The unmodified 3.46.1 amalgamation uses the R63 settings plus
`-Xclang -mlong-double-64 -ffp-contract=off` on Clang 23. This makes
long-double literals binary64 and disables contraction. Use this profile
only when long double stays inside the module. The normal Linux long-double
ABI uses a different representation. The two rounds have different inputs.

One pinned x86-64 Linux run gave the following times in milliseconds.
The frontend includes Clang -O2 optimization. Backend times include process
startup and object writing. Both paths exclude the driver and link.

| Target | Fiat functions | Frontend | Fiat backend | Clang backend | Backend speedup | Object text bytes, Fiat / Clang |
|---|---:|---:|---:|---:|---:|---:|
| x86-64 | 1480/1480 | 16927.9 | 722.4 | 12759.4 | 17.7× | 1775718 / 917832 |
| AArch64 | 1478/1478 | 20177.4 | 889.0 | 12177.9 | 13.7× | 1630944 / 892300 |
| RV64 LP64D | 1488/1488 | 16297.4 | 773.6 | 10248.1 | 13.2× | 1861760 / 725246 |

All six binaries returned the R63 output hash and passed the integrity
check. QEMU ran both cross targets. On native x86-64 the median across
22 alternating trials of 24 databases per process was 13.07 ms per
database for Fiat and 10.08 ms for Clang. Including the frontend, x86-64
compilation took 17.65 s and 29.69 s respectively. Timings vary with host
load. The upstream SQLite test suite remains untested.

Before the switch change, sqlite3VdbeExec accounted for 1,066 of 1,632
CPU timer samples. In a separate paired test on another core, dense
jump tables reduced median time from 51.43 to 21.64 ms per database
over 11 alternating trials of 16 databases. Compare those two numbers
within that run.

## R65 SQLite comparison

Save the R64 `build/llvm-object` as `build/llvm-r64` before rebuilding.
Use the same LLVM toolchain and the R64 binary64 configuration above.
The baseline option compares all three backends on the same input,
checks both Fiat symbol tables and rotates the native execution order.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
taskset -c 2 python3 benchmarks/meaning/sqlite.py ../sqlite-autoconf-3460100 --standalone --baseline build/llvm-r64 --cross /usr
```

All nine executables returned the R63 hash and passed integrity checks.
The comparison includes sqlite3_step and sqlite3VdbeExec on every target.
Only x86-64 ran natively. Object sizes count text bytes.

| Target | Definitions | R64 | R65 | Clang | FP transfers saved |
|---|---:|---:|---:|---:|---:|
| x86-64 | 1,480 | 1,775,718 | 1,621,843 | 917,832 | 260 |
| AArch64 | 1,478 | 1,630,944 | 1,596,088 | 892,300 | 220 |
| RV64 LP64D | 1,488 | 1,861,760 | 1,858,640 | 725,246 | 166 |

The emitter counts reads that reused a lane and writes that skipped an
integer home. Disassembling the objects confirmed the sum of those counts.
On x86-64 the FP changes alone reduced text to 1,773,526 bytes. Compact
register saves and zero tests brought it to 1,711,863 bytes. Shortening
24,460 jumps accounted for the rest. The final object used 8.7% less
text than R64 and 1.77× the text of Clang.

Native medians over 24 trials of 24 databases each were 12.27 ms for
R65, 12.81 ms for R64 and 8.60 ms for Clang. The median paired R65/R64
ratio was 0.971 with an interquartile range of 0.947–1.002. The median
paired R65/Clang ratio was 1.443. In a separate run, FP reuse alone
took 13.49 ms against 13.17 ms for R64. These results give little evidence
that eliminating FP transfers alone improves this workload.

Backend times below include startup and object writing and exclude the
C frontend and linker. The first three columns record one run with other
checks sharing the host. The last two show medians from eight additional
compiles per Fiat version on one core, alternating which went first.
Each repeat produced byte-identical output for its version.

| Target | R64 ms | R65 ms | Clang ms | R64 median ms | R65 median ms |
|---|---:|---:|---:|---:|---:|
| x86-64 | 1,104 | 1,420 | 14,227 | 714 | 697 |
| AArch64 | 911 | 704 | 11,323 | 655 | 674 |
| RV64 LP64D | 729 | 768 | 13,069 | 708 | 710 |

## R66 SQLite memory operands

Save the R65 compiler as `build/llvm-r65` and repeat the R65 command
with `--baseline build/llvm-r65`. Both versions compile the same binary64
bitcode as Clang. Text bytes exclude data. The last column counts values
kept in a register across one edge, counting each accepted pair separately.

| Target | R65 | R66 | Clang | Pairs |
|---|---:|---:|---:|---:|
| x86-64 | 1,621,843 | 1,585,555 | 917,832 | 477 |
| AArch64 | 1,596,088 | 1,592,840 | 892,300 | 374 |
| RV64 LP64D | 1,858,640 | 1,856,704 | 725,246 | 261 |

On x86-64 the emitter compared 4,281 loads and 1,821 spill slots directly
with byte literals. Enabling pointer comparisons alone gave 1,616,275
bytes. Adding the immediate forms brought that to 1,591,075. Keeping
every available pair gave 1,580,275 bytes but took 12.66 ms per database
against 11.49 for R65 in an exploratory run. Requiring an unconditional
edge found zero pairs. The shipped estimate discounts conditional reuse.

The native x86-64 test rotated three executables over 24 trials of 24
databases each. Median wall times were 13.12 ms for R66, 12.23 for R65
and 8.49 for Clang. The median of paired R66/R65 ratios was 0.997
(interquartile range 0.857–1.151). Against Clang it was 1.471
(1.208–1.604). A separate rotation measuring child process CPU time
gave paired medians of 1.031 and 1.510 respectively. Neither run
establishes a runtime gain.

Six alternating compiles per Fiat version on a single core produced
byte-identical objects within each version. Times include startup and
writing the object, excluding the frontend and link. The Clang column
uses one run on the same bitcode. Other jobs shared the host.

| Target | R65 median ms | R66 median ms | Clang ms |
|---|---:|---:|---:|
| x86-64 | 617 | 658 | 9,650 |
| AArch64 | 593 | 598 | 11,468 |
| RV64 LP64D | 700 | 757 | 10,148 |

Fiat compiled all 1,480 x86-64, 1,478 AArch64 and 1,488 RV64 definitions.
All nine executables passed the integrity check and matched the R63 hash.
AArch64 and RV64 ran under QEMU for correctness only.

## R67 SQLite dispatch profile

Use the R66 command with an R66 baseline and add `--trace-dispatch`.
The x86-64 trace needs QEMU user mode with disassembly logging. It runs
one database per executable, checks the SQL output and limits logging
to the address range of `sqlite3VdbeExec`. The benchmark counts each
translated block's instructions once per trace entry. Stack counts cover
explicit RSP-relative memory operands, excluding LEA and NOP. Jumps
include conditional and unconditional jumps. These estimates exclude
callees and cannot measure cache misses, mispredictions or cycles.

| x86-64 interpreter | Instructions | Stack accesses | Jumps |
|---|---:|---:|---:|
| R66 | 34,307,282 | 11,982,996 | 4,146,372 |
| R67 before direct indexing | 32,910,760 | 9,480,382 | 4,140,660 |
| R67 | 32,094,404 | 9,480,382 | 4,140,660 |
| Clang | 18,371,907 | 3,263,037 | 3,520,965 |

Native SIGPROF sampling over 600 databases found 710 of 2,390 R66 samples
in this function and 351 of 1,482 for Clang. R66 wrote the opcode to
the stack and immediately loaded it into the table index. The instruction
counter also went through the stack. The hot sequence changed as follows,
with targets abbreviated and unrelated instructions omitted.

```asm
# R66
leaq   1(%r8), %rax
movq   %rax, 0x238(%rsp)
movzbl (%rbx), %eax
movq   %rax, 0x240(%rsp)
movq   0x240(%rsp), %rdi
movl   $185, %esi
cmpq   %rsi, %rdi
jae    default

# R67
leaq   1(%r12), %r12
movzbl (%rbx), %ebp
cmpq   $185, %rbp
jae    default

# Clang
incq   %r15
movzbl (%rbp), %r13d
cmpq   $184, %r13
ja     default
```

Clang jumps through an absolute address table. Fiat still reads a
signed offset, adds the table base and jumps through the result.
The remaining gap includes nearly three times as many explicit stack
accesses throughout the interpreter.

The three binary64 builds compiled every definition. Each SQLite driver
matched the R63 hash and passed the integrity check. Only x86-64 ran
natively. AArch64 and RV64 ran under QEMU. Backend times are medians
of six alternating runs per version on one core, including startup and
object writing. Each version emitted identical bytes on every repeat.
Other jobs shared the host.

| Target | R66 text bytes | R67 text bytes | Clang text bytes | R66 ms | R67 ms |
|---|---:|---:|---:|---:|---:|
| x86-64 | 1,585,555 | 1,533,219 | 917,832 | 591 | 641 |
| AArch64 | 1,592,840 | 1,577,848 | 892,300 | 675 | 599 |
| RV64 LP64D | 1,856,704 | 1,845,216 | 725,246 | 629 | 625 |

Native medians over 24 trials of 24 databases were 10.957 ms for R67,
10.915 ms for R66 and 7.754 ms for Clang. Paired R67/R66 ratios had
a median of 1.034 with an interquartile range of 0.891–1.121. Against
Clang the median was 1.419 (1.319–1.598). An earlier four-way rotation
gave 0.979 against R66 and 0.970 for the version without direct indexing.
The trace and code size reductions did not establish a native speedup.

## R68 SQLite function swaps

Use the R67 standalone binary64 build on Linux x86-64. The following
command measures swaps and writes the raw timings. Drop `--cachegrind`
or `--trace-dispatch` to run without Valgrind or QEMU respectively.

```sh
taskset -c 2 python3 benchmarks/meaning/sqlite.py ../sqlite-autoconf-3460100 \
  --standalone --cpus x86_64 --swaps build/sqlite-swaps.csv --trace-dispatch --cachegrind
```

R67 samples identified seven functions before timing began. The harness
normalizes internal fastcc calls and definitions to the C ABI, extracts
each function and compiles it twice from the same bitcode. The remaining
1,473 definitions come from one backend. Both versions of every selected
function stay in the executable. LLD aliases select the version to run.
The harness checks alias targets, checks that all other named text symbols
keep their addresses and sizes within a group, and compares every SQL
result against the unsplit Clang run.

Each group has its own split control. For example, the Fiat control runs
Fiat bodies for all seven functions. One swap runs a Clang body with the
other six unchanged. The group swap runs all seven Clang bodies together.
The reverse experiment starts from Clang. Changing link order puts either
Fiat or Clang first in every pair. Two additional groups link the same
interpreter object twice to test the effect of moving that body alone.

The harness shuffles groups and cases with seed 68. Each of 18 trials
runs ten fresh databases per executable. The table reports median ratios
to the same trial's control. Values below one mean the replacement ran
faster. Splitting changes layout and calling conventions, so these ratios
apply to the split controls. They do not partition the unsplit gap into
additive shares.

| Replaced | Fiat bytes | Clang bytes | Fiat base, FC | Fiat base, CF | Clang base, FC | Clang base, CF |
|---|---:|---:|---:|---:|---:|---:|
| sqlite3VdbeExec | 87,169 | 46,295 | 0.868 | 0.895 | 1.154 | 1.185 |
| sqlite3BtreeIndexMoveto | 2,730 | 1,733 | 1.004 | 0.993 | 0.999 | 1.005 |
| sqlite3BtreeTableMoveto | 1,085 | 714 | 0.973 | 0.986 | 1.008 | 1.028 |
| checkTreePage | 3,646 | 2,421 | 0.983 | 0.969 | 1.020 | 1.045 |
| sqlite3VdbeRecordCompareWithSkip | 5,341 | 2,937 | 0.969 | 0.965 | 1.030 | 1.004 |
| sqlite3_str_vappendf | 27,110 | 12,615 | 0.980 | 0.952 | 1.024 | 1.043 |
| sqlite3BtreeInsert | 6,564 | 3,974 | 0.994 | 0.980 | 1.006 | 1.016 |
| all | 133,645 | 70,689 | 0.811 | 0.815 | 1.264 | 1.299 |

FC places the Fiat body first and CF places Clang first. Moving a second
copy of the same interpreter gave ratios of 0.986 for Fiat and
0.994 for Clang. These controls test two placements per backend.
They cannot rule out sensitivity to other alignments.

### Instruction footprint

The VM reported a 32 KiB eight-way L1 instruction cache. It denied
user-mode performance counters, including cycles, branch misses and
frontend stalls. Cachegrind 3.24 simulated the entire unsplit workload
with 64-byte lines. The 48 KiB model uses 12 ways. The others use eight.

| Simulated L1 instruction misses | Fiat | Clang |
|---|---:|---:|
| 32 KiB | 915,384 | 63,389 |
| 48 KiB | 89,030 | 21,307 |
| 64 KiB | 67,652 | 19,750 |

At 32 KiB the simulated L1 data misses were almost equal, 147,105 for
Fiat and 147,115 for Clang. Simulated branch mispredictions totaled
644,210 and 590,474 respectively. Fiat executed 102.0 million guest
instructions against Clang's 60.5 million. The simulator does not model
the host's decoded instruction cache or out-of-order scheduling.

In the separate QEMU trace, 95% of interpreter instruction starts fell in
206 distinct 64-byte regions for Fiat and 143 for Clang. The trace visited
540 and 373 regions respectively. These counts describe spatial
concentration within the interpreter and exclude the functions it calls.

With the rest of the code compiled by Fiat, switching just the interpreter
to Clang reduced simulated instruction misses from 864,941 to 744,069 in
one link order and from 997,857 to 570,630 in the other. Moving the same
Fiat body changed the count from 848,417 to 930,645. Both placement and
instruction selection affect this model. Native cycle attribution remains
open.

The host was shared and other measurements ran concurrently. The
unsplit medians in the first harness run were 19.28 ms per database for
Fiat and 11.82 for Clang. In an earlier rotation without the copy
controls, swapping the interpreter into Fiat gave 0.926 and 0.911.
The direction held across runs. The magnitude varied with host load.

Separate x86-64 controls on the existing backend measured 1.285× Clang
on LZ4 and 1.175× on zlib. Zstandard's 16, 32 and 64 byte rows took
1.84×, 1.67× and 1.55× the scalar Clang times. All seven Zstandard
frames matched and cross-decoded. These runs check the benchmark
environment. R68 changes no production code generation.

## R69 Profile-guided block layout

Save the R68 compiler as `build/llvm-r68`. Use matching LLVM 23 tools
and the compiler-rt profiling archive. The native training driver uses
a separate database, schema and SQL statements. It populates 2,000 rows
with a recursive query and exercises a composite index, aggregation and
deletion. The timed driver still uses the R63 workload.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
taskset -c 2 python3 benchmarks/meaning/sqlite.py ../sqlite-autoconf-3460100 \
  --standalone --cpus x86_64 --baseline build/llvm-r68 \
  --train "$(clang -print-file-name=libclang_rt.profile-x86_64.a)"
```

Without `--train` the benchmark retains the original bitcode. Training
uses LLVM instrumentation and llvm-profdata, then applies the profile
once before compiling the same module with all three backends. The
profile-use pass also splits edges. It changed the input from 242,803
to 246,425 IR instructions. The following comparison holds that input
fixed. Times per database are native x86-64 medians over 24 trials of
24 databases. Backend times are single observations. The C frontend
took 17.38 seconds and offline training took another 13.77 seconds.

| Profiled backend | Text bytes | Backend ms | Native ms per database |
|---|---:|---:|---:|
| R68 | 1,537,619 | 1,035 | 15.58 |
| R69 | 1,511,891 | 727 | 13.73 |
| Clang | 929,195 | 14,687 | 9.45 |

The median paired R69/R68 ratio was 0.899 (interquartile range
0.832–0.975). Against Clang it was 1.452 (1.374–1.562). A separate
rotation with both profiled and unprofiled executables over 24 trials
of 12 databases gave 0.849 against profiled R68 and 1.348 against
profiled Clang. The host was shared. The 1.25× runtime goal remains
open. Comparing profiled R69 to unprofiled Clang gave 1.200 in that
rotation, which gives only Fiat the benefit of training.

R69 placed 23,184 blocks by frequency and deferred 16,485 of them.
It selected 19,922 short register clears and 99 byte-immediate products.
The R68 Cachegrind configuration estimated 142,864 instruction-cache
misses for R69, 1,066,798 for R68 and 50,378 for Clang on the profiled
input. Simulated misses cannot establish the native cycle savings.
Using static estimates everywhere in an earlier trial increased
unprofiled runtime by about 3%. The final policy requires profile
metadata before reordering. Without profiles the compact forms reduced
x86-64 text from 1,533,219 to 1,471,827 bytes. Unprofiled R69/R68
runtime was 1.031 (0.887–1.075), with no clear speedup.

All 1,480 native definitions came from Fiat. Without profiles the
AArch64 and RV64 objects matched R68 byte for byte. As a separate
correctness test, assigning weights of 0 and 9,999 to the two edges of
every conditional branch still produced the R63 SQL output and integrity
result on all three ISAs. AArch64 and RV64 ran under QEMU.

Two more rotations each compiled the same saved bitcode six times per
version, alternating which went first. Each version reproduced its own
objects byte for byte. Backend medians in milliseconds varied with load.
Some individual compiles exceeded one second.

| Bitcode | R68 first | R69 first | R68 second | R69 second |
|---|---:|---:|---:|---:|
| x86-64 | 839 | 789 | 698 | 673 |
| x86-64 with profile | 879 | 933 | 907 | 958 |
| AArch64 | 803 | 861 | 635 | 673 |
| RV64 | 1,521 | 1,490 | 860 | 948 |

## R70 Register residency at joins

Repeat the R69 command with `--baseline build/llvm-r69` saved from
`b203d89`. This run reused the R69 training bitcode, Clang executable
and SQL driver. We rotated the starting executable on one pinned x86-64
CPU over 45 trials of 12 databases each. Every output matched.

| Profiled backend | Text bytes | Median ms per database |
|---|---:|---:|
| R69 | 1,511,891 | 9.035 |
| R70 | 1,511,747 | 8.991 |
| Clang | 929,195 | 6.252 |

The median paired R70/R69 time ratio was 0.988 (interquartile range
0.956–1.031). R70/Clang was 1.452 (1.393–1.503). The allocator found
35 cross-join carries and 44 local fills. Cachegrind counted 26,743,753
data reads for R69 and 26,655,731 for R70, a 0.33% reduction. The
small change in native runtime fell within trial variation.

We alternated compiler order for six runs per backend on each saved
module. These medians include bitcode reading and object writing.
They exclude the C frontend, training and linking.

| SQLite module | R69 ms | R70 ms |
|---|---:|---:|
| x86-64 profiled | 671.1 | 666.0 |
| x86-64 ordinary | 609.8 | 597.2 |
| AArch64 ordinary | 586.1 | 588.6 |
| RV64 ordinary | 600.2 | 594.7 |

Every repeated object matched its backend's first output byte for byte.
The ordinary objects also matched R69 across backends. For a separate
correctness run we attached weights (0, 9999) to conditional branches
without profiles. Those objects exercised both join strategies on each
target and produced the same SQL output under native x86-64 and QEMU
for AArch64 and RV64.

## R71 Edge repairs

Use the R69 training command with `--baseline build/llvm-r70` built
from `b8c822d`. We reused the saved SQLite module, training profile
and Clang executable from R70. Each native x86-64 trial rotated the
starting executable on one pinned core and ran 12 databases per
executable. We verified every output.

| Trial set | R70 ms/db | R71 ms/db | Clang ms/db | Paired R71/R70 (quartiles) | Paired R71/Clang |
|---|---:|---:|---:|---|---:|
| 45 trials | 9.392 | 9.628 | 6.593 | 0.996 (0.932–1.056) | 1.406 |
| 36 trials | 9.716 | 9.685 | 6.783 | 1.002 (0.965–1.036) | 1.433 |

Times are medians. Pairing within each trial reduces the effect of
changes in host speed. Neither set shows a clear runtime gain.

| Policy | Carries | Local fills | Edge loads | Edge moves | Text bytes | Simulated data reads |
|---|---:|---:|---:|---:|---:|---:|
| R70 | 35 | 44 | 0 | 0 | 1,511,747 | 26,655,731 |
| Edge frequency alone | 67 | 41 | 104 | 2 | 1,512,099 | 26,639,021 |
| R71 including static cost | 58 | 42 | 76 | 0 | 1,511,939 | 26,650,107 |

The static charge saved 160 bytes over the first version. R71 removed
only 5,624 simulated reads (0.021%) compared with R70. Cachegrind's
simulated instruction misses rose from 96,648 to 141,738 under the
same 32 KiB configuration. These are simulation results. The x86-64
divide regression exercises register moves even though the final
SQLite build selected none.

Median bitcode-to-object time in milliseconds over six alternating runs
per compiler, including file I/O and excluding training and linking.

| SQLite module | R70 | R71 |
|---|---:|---:|
| x86-64 profiled | 704.3 | 716.9 |
| x86-64 ordinary | 666.1 | 671.5 |
| AArch64 ordinary | 637.9 | 670.9 |
| RV64 ordinary | 652.3 | 657.0 |

All repeated objects matched their respective reference bytes. Ordinary
objects also matched R70. The skewed branch weights from the R70 test
exercised edge reloads on all three targets and a register move on
x86-64. All six ordinary and skewed runs matched the SQL output.

## R72 SQLite dispatch

Use the R69 training procedure and save R71 from `bad9587` as the
baseline. Both the profiled Fiat and Clang x86-64 binaries have one
main 185-entry opcode table in sqlite3VdbeExec. Clang's four other
indirect jumps use separate, smaller tables. Fiat loads a signed
32-bit relative offset, adds the table base and jumps. Clang jumps
through an absolute 64-bit table in this static build.

Callgrind 3.24 counted 330,258 executions and 324,333 simulated
mispredictions at the main jump in all three binaries. The simple
predictor model cannot establish a hardware misprediction rate.
These are exclusive interpreter counts from one database, including
recursive invocations. We used `--dump-instr=yes --collect-jumps=yes`,
cache and branch simulation and the R69 cache configuration.

| Interpreter metric | R71 | R72 | Clang |
|---|---:|---:|---:|
| Symbol bytes including inline tables | 87,790 | 84,128 | 45,774 |
| Instructions | 31,530,796 | 29,394,756 | 16,884,531 |
| Data reads | 10,244,122 | 9,232,276 | 5,681,392 |
| Data writes | 5,289,336 | 4,273,394 | 2,285,702 |
| Simulated conditional misses | 43,882 | 54,087 | 35,518 |
| Simulated L1 instruction misses | 34,625 | 3,861 | 9,793 |

Four latch PHIs now share their corresponding header stack slots.
In the common case the handler leaves the field alone. This avoids a
load into a temporary register followed by a store back to the same
slot. The whole module shrank from 1,511,939 to 1,508,275 text bytes.

### Opcode paths

For a static executable, get the symbol address and size from
`nm -S`. Find the main indirect jump and table with
`objdump -d --disassemble=sqlite3VdbeExec`. This example uses the
addresses of the measured R72 executable. Use the actual addresses
from each link. The final argument is 4 for the relative table and
8 for Clang's absolute table.

```sh
c++ -O3 -std=c++17 benchmarks/meaning/sqlite_dispatch.cpp -o build/sqlite-dispatch
valgrind --tool=lackey --trace-mem=yes --log-fd=2 ./standalone 1 2>&1 >sql.out |
  build/sqlite-dispatch 287f30 148a0 288304 288306 4 | sort -rn
```

The columns are visits, opcode number, executed instructions and
distinct instruction bytes. The filter attributes interpreter PCs
between successive dispatches to the last selected opcode. Bytes
include shared tails and can overlap between rows. Calls outside the
symbol contribute no bytes. Re-entry before the next dispatch can
include interpreter setup. Lackey and Callgrind ran separately.
Lackey counted 330,299 table reads per executable. The interpreter
touched 23,942 distinct instruction bytes in R71, 22,879 in R72 and
13,139 in Clang.

| Opcode | Visits | R71 bytes | R72 bytes | Clang bytes |
|---|---:|---:|---:|---:|
| Column | 43,445 | 1,504 | 1,474 | 824 |
| AggStep1 | 34,587 | 397 | 347 | 246 |
| Next | 26,496 | 336 | 313 | 206 |
| Rowid | 23,132 | 286 | 256 | 178 |
| MakeRecord | 13,058 | 1,439 | 1,394 | 870 |
| Function | 12,329 | 468 | 423 | 232 |
| Variable | 12,288 | 274 | 234 | 167 |
| SorterNext | 8,207 | 629 | 606 | 388 |
| SorterInsert | 8,207 | 208 | 178 | 102 |
| SorterData | 8,207 | 382 | 352 | 218 |

### Dispatch duplication experiment

Two experimental builds duplicated short dispatch tails after sharing
the four stack slots. The broad version copied 143 tails and the
selective version copied 22, using a higher edge frequency threshold.
The table uses whole-process Cachegrind counts. Each native comparison
rotated the binaries over 45 trials of 12 databases per executable.

| Variant | Indirect misses | L1 instruction misses | Paired time / shared slots alone (quartiles) |
|---|---:|---:|---|
| Shared slots | 364,184 | 33,594 | 1.000 |
| Broad duplication | 212,196 | 220,522 | 1.018 (0.958–1.055) |
| Selective duplication | 253,783 | 277,564 | 0.985 (0.958–1.035) |

Only stack sharing shipped. Neither duplication trial gave a clear
native benefit. Simulated instruction misses varied sharply with
layout, even for small changes in text size.

### Native and compile times

We reused the same profiled bitcode and Clang executable. Each trial
rotated the first executable on a pinned x86-64 CPU. Every batch of
12 databases matched the reference output.

| Trials | R71 ms/db | R72 ms/db | Clang ms/db | Paired R72/R71 (quartiles) | Paired R72/Clang |
|---|---:|---:|---:|---|---:|
| 45 | 9.692 | 9.356 | 6.755 | 0.971 (0.932–1.004) | 1.381 |
| 60 | 9.465 | 9.105 | 6.506 | 0.964 (0.897–1.020) | 1.387 |

Both paired medians improved, though the interquartile ranges include
parity. Six alternating bitcode-to-object runs per compiler gave these
medians in milliseconds. Training, C compilation and linking are separate.

| Module | R71 | R72 |
|---|---:|---:|
| Profiled x86-64 | 715.2 | 680.5 |
| Ordinary x86-64 | 644.5 | 637.7 |
| Ordinary AArch64 | 620.2 | 589.5 |
| Ordinary RV64 | 604.3 | 617.4 |

Every repeated object matched its reference bytes. The ordinary
objects also matched R71. All three targets passed the ordinary and
skewed-profile SQL checks. The 32-arm regression in the object suite
exercises shared dispatch slots on all three architectures.

## R73 Memory operands and narrow results

Repeat the R69 training procedure using the compiler from `8ef4eb2`
as the baseline. We reused the same SQLite 3.46.1 bitcode, SQL driver
and profiled Clang executable as R72. All three backends compiled the
whole binary64 module. Native measurements are for x86-64.

The selector emitted 1,183 memory mask branches, 546 signed loads and
420 signed spill reloads in the profiled module. It omitted 2,920
redundant extensions and combined 13 index pairs. These are static
counts. In particular the address rewrite had few opportunities.

| Metric | R72 | R73 | Clang |
|---|---:|---:|---:|
| Module text bytes | 1,508,275 | 1,479,155 | 929,195 |
| Interpreter instructions | 29,394,756 | 28,102,643 | 16,884,531 |
| Interpreter data reads | 9,232,276 | 9,256,883 | 5,681,392 |
| Interpreter data writes | 4,273,394 | 4,273,394 | 2,285,702 |
| Simulated interpreter L1 instruction misses | 3,861 | 32,157 | 9,793 |

The R72 Callgrind procedure counts only the interpreter, excluding
callees. An intermediate build with signed reads, narrow results and
composed indices executed 28,533,276 interpreter instructions. Folding
memory masks removed another 430,633. Simulated misses increased even
as the code shrank. The simulation does not measure hardware stalls.

Lackey recorded 21,795 distinct interpreter instruction bytes, down
from 22,879 in R72. Clang touched 13,139. Applying the R72 trace
filter to the same ten opcode paths gave the following byte counts.
Paths overlap in the shared dispatch code.

| Opcode | R72 | R73 | Clang |
|---|---:|---:|---:|
| Column | 1,474 | 1,457 | 824 |
| AggStep1 | 347 | 330 | 246 |
| Next | 313 | 307 | 206 |
| Rowid | 256 | 236 | 178 |
| MakeRecord | 1,394 | 1,379 | 870 |
| Function | 423 | 409 | 232 |
| Variable | 234 | 206 | 167 |
| SorterNext | 606 | 599 | 388 |
| SorterInsert | 178 | 158 | 102 |
| SorterData | 352 | 332 | 218 |

We rotated the first executable on a pinned CPU and checked the output
of every trial of 12 databases. The table reports medians and paired
ratios. A separate run overlapping with Lackey slowed the executables
to 11–18 ms per database and gave a paired R73/Clang ratio of 1.576.
We excluded that run from the timing comparison.

| Trials | R72 ms/db | R73 ms/db | Clang ms/db | Paired R73/R72 (quartiles) | Paired R73/Clang |
|---|---:|---:|---:|---|---:|
| 45 | 9.515 | 9.475 | 7.004 | 0.984 (0.950–1.052) | 1.374 |
| 60 | 9.392 | 9.223 | 6.672 | 0.995 (0.927–1.078) | 1.401 |

The paired interquartile ranges include parity. The reduction in
instructions did not produce a clear runtime improvement.

Six alternating runs of each backend produced the following median
bitcode-to-object times in milliseconds with tracing stopped. They
include file I/O and exclude training, the C frontend and linking.

| SQLite module | R72 | R73 |
|---|---:|---:|
| Profiled x86-64 | 719.8 | 697.3 |
| Ordinary x86-64 | 646.6 | 626.2 |
| Ordinary AArch64 | 598.2 | 599.7 |
| Ordinary RV64 | 627.3 | 628.3 |

Each repeated build matched its backend's reference object byte for
byte. All three targets matched the SQL reference with ordinary and
skewed branch profiles. Narrow extension elimination applies to every
target. The new memory forms and two-step index folds apply to x86-64.

## R74 SQLite allocation controls

Run on Linux x86-64 with LLVM 23, LLD, Valgrind and Python Capstone 5.
Use the SQLite amalgamation directory and the Clang profile runtime
archive from the training setup.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-allocation
python3 benchmarks/meaning/sqlite.py "$SQLITE" --standalone --cpus x86_64 \
  --train "$PROFILE_RUNTIME" --allocation-study
```

The harness ranks functions common to both traces by Fiat's exclusive
Callgrind instruction count. It decodes executed PCs to avoid counting
inline data and checks the instrumented Fiat object byte for byte
against production. All variants must match Clang's SQL output and
integrity check. The PBQP variants change assignment only in the ten
selected functions. Frequency ranking applies throughout the profiled
module. See [the cost model](../../docs/LLVM.md#compare-register-assignments).

SQLite 3.46.1, one held-out database, summed over those ten functions.
Copies count 64-bit register MOVs. Spill moves count plain 64-bit MOVs
to or from a fixed RSP offset inside Fiat's private spill area. Clang
doesn't supply that frame map.

| Backend | Instructions | Spill moves | Copies | LEA |
|---|---:|---:|---:|---:|
| Fiat R73 | 53,672,259 | 10,009,926 | 6,821,900 | 4,907,789 |
| PBQP | 57,639,430 | 8,798,724 | 11,627,900 | 4,895,242 |
| PBQP with phi affinity | 52,916,481 | 8,800,108 | 6,934,677 | 4,895,692 |
| Fiat frequency | 52,388,470 | 8,495,189 | 6,862,706 | 4,879,220 |
| Profiled Clang | 32,183,218 | — | 1,867,516 | 1,470,532 |

The idealized column in the report deletes every counted spill move
at zero cost. That leaves 43,662,333 instructions, 1.36× Clang.
It removes 10.4% of the full trace (95,878,275 instructions).
The remaining 986,103 accesses to spill slots include folded operands.
LEAs can implement arithmetic as well as addresses. These counts alone
cannot establish which computations are redundant or predict cycles.

Two native runs each rotated the five binaries through 45 trials of
12 databases. Numbers below are median paired time ratios to R73.
The last column gives one integrated run's backend time on identical
trained bitcode, excluding training, linking and tracing.

| Backend | First run | Repeat | Backend ms |
|---|---:|---:|---:|
| Fiat R73 | 1.000 | 1.000 | 965 |
| PBQP | 1.037 | 0.982 | 5,017 |
| PBQP with phi affinity | 1.017 | 1.030 | 4,833 |
| Fiat frequency | 1.003 | 0.987 | 857 |
| Profiled Clang | 0.716 | 0.694 | 11,147 |

The interquartile range of each experimental ratio included 1 in both
runs. Fiat took 1.40× and 1.44× Clang's time. Charging for transfers at
joins saved 4.69 million copies over plain PBQP with almost identical
spill counts. Fiat's existing join preferences already avoided most of
those copies. The next question is where the remaining 4.95 million
extra copies originate, especially at fixed operands and call boundaries.

## R75 operand forwarding

The R74 allocation study now reports the lowering responsible for each
executed copy and LEA in the control. The benchmark records function
offsets before emission of each IR instruction, remaps them when
shortening branches and matches them to Callgrind PCs via `llvm-nm`.
Folded operations count toward the consumer. Branches include inlined
edge transfers. Deferred transfers have their own `edge` row.
Markers leave the emitted object byte-identical to production.

SQLite 3.46.1 on the same trained bitcode and ten functions as R74,
one held-out database, native x86-64 binaries under Callgrind.

| Metric | R74 | R75 |
|---|---:|---:|
| Instructions in ten functions | 53,672,259 | 50,513,395 |
| 64-bit register copies | 6,821,900 | 5,478,584 |
| Copies in pointer calculations | 848,210 | 34,242 |
| Copies in integer comparisons | 318,887 | 0 |
| Plain spill moves | 10,009,926 | 9,014,676 |
| LEAs | 4,907,789 | 4,855,128 |
| Instructions in full trace | 95,878,275 | 91,501,775 |
| SQLite object text bytes | 1,479,155 | 1,434,707 |

The scaled product alone cut 1,206,834 instructions in those functions
while adding 406,984 LEAs. Folding frame addresses then cut LEAs in
alloca lowering from 670,389 to 8,272. Calls now form 173,508 addresses
at the use. Arithmetic adds still account for 1,083,711 LEAs.
Compared with Clang, 3.61 million extra register copies and 3.38 million
extra LEAs remain. The counts include useful work.

Two runs rotated R74, R75 and profiled Clang for 45 trials of 12
databases each on one pinned CPU. Median paired R75/R74 time ratios
were 0.960 and 0.955. The middle halves of the samples spanned
0.899–1.024 and 0.906–1.003. The medians favor R75, but the spread
includes parity. R75 took 1.355× and 1.363× Clang's time. Nine
alternating backend builds took a median 755 ms for R74 and 735 ms
for R75, excluding training and linking. Each repeated object matched
its own baseline byte for byte.

The SQLite normal and stress runs matched across x86-64, AArch64 and
RV64. Both cross-target object pairs matched R74 byte for byte.
The three-target codec checks matched LZ4 and zlib output, seven Zstd
frames per target and the 16/32/64-byte row cases. One native run
measured LZ4 at 0.94× Clang time and zlib at 1.11×. The Zstd row cases
took 1.30–1.68× Clang time. These are single-run checks.

## R76 signed division and branch transfers

Use the [R74 allocation study](#r74-sqlite-allocation-controls) on
SQLite 3.46.1. Compare the instrumented control rows with R75 on the
same trained x86-64 bitcode. Each control matched its production object
byte for byte. The ten matched functions executed the following counts
for one held-out database.

| Metric | R75 | R76 |
|---|---:|---:|
| Signed quotient register copies | 593,572 | 25,196 |
| Signed remainder register copies | 81,920 | 20,480 |
| Branch register copies | 1,278,738 | 934,922 |
| Deferred edge register copies | 101,894 | 96,113 |
| All 64-bit register copies | 5,478,584 | 4,493,957 |
| Instructions in ten functions | 50,513,395 | 49,181,775 |
| Instructions in full trace | 91,501,775 | 90,134,586 |
| SQLite object text bytes | 1,434,707 | 1,412,195 |

The text sorter accounts for most of the quotient savings. It divides
a signed 32-bit length by two. Enabling just the generated power-of-two
programs cut 909,312 executed instructions across the ten functions.
The branch row includes phi transfers. The trace counts one exchange as one instruction,
even when it takes several micro-ops.

The x86-64 test fixture executes quotient and remainder for 112
width/divisor combinations, variable divisors of both signs and a
two-register loop swap. SQLite normal and stress runs agreed across
all targets. AArch64 and RV64 SQLite objects matched R75 byte for byte.

LZ4 and zlib produced the same output on all three targets. Zstd
matched seven frames per target, cross-decoded the payloads and passed
the 16/32/64-byte row checks.

In 45 rotating native trials of 12 databases each, median paired time
was 0.993× R75 and 1.354× profiled Clang. In a second run of 55 trials
with two more variants, the R76/R75 ratio was 0.999. Both interquartile
ranges included 1. The copy savings yielded no clear native speedup.

A separate experiment forwarded the last stack access as an unindexed
address base. This removed another 92,508 branch copies. Across 81
rotating trials the median time ratio with forwarding versus without
was 1.011 (middle half 0.997–1.034). The simpler version stays in R76.

After the validation jobs finished, nine alternating backend builds
on one pinned CPU took a median 622 ms for R75 and 645 ms for R76.
The earlier run with the discarded forwarding variant overlapped
other builds and measured 1,004 ms and 1,061 ms respectively. These
times exclude training, parsing C and linking.

## R77 local register dependencies

Run the [R74 allocation study](#r74-sqlite-allocation-controls).
It now prints the 20 most common local GPR pairs and triples for
Fiat and Clang. For all rows, pass a linked executable, its Callgrind
file and comma-separated function names to `sqlite_chains.py`.

The script decodes executed PCs and follows the last full register
writer within consecutive instructions with equal visit counts.
It stops at branches, calls, returns and gaps. A partial write removes
that register's producer. Each pattern counts once per consumer visit.
A load here means a memory-to-register move, including an extending
move. Arithmetic with a memory operand keeps its own mnemonic.
These counts omit flags, memory dependencies and paths across blocks.
They cannot tell us which dependency delayed retirement.

The top ten change with code generation. For comparison with earlier
rounds we held these ten SQLite 3.46.1 functions fixed on one held-out
database with trained x86-64 bitcode.

```sh
names="sqlite3VdbeExec,vdbeSorterCompareInt,sqlite3BtreeIndexMoveto,vdbeSorterCompareText,sqlite3BtreeTableMoveto,sqlite3VdbeRecordCompareWithSkip,sqlite3_str_vappendf,sqlite3BtreeInsert,checkTreePage,vdbeSorterSort"
python3 benchmarks/meaning/sqlite_chains.py "$EXE" "$CALLGRIND" "$names"
```

| Metric | R76 | R77 | Clang -O2 |
|---|---:|---:|---:|
| MOVSX → CMP | 155,436 | 4,801 | 0 |
| LEA → load | 1,302,165 | 1,302,165 | 224 |
| Load → LEA → load | 433,417 | 433,417 | 0 |
| Instructions | 49,181,775 | 48,828,737 | 32,183,218 |
| Distinct executed instruction bytes | 36,527 | 36,469 | 23,592 |
| Distinct 64-byte lines touched | 751 | 759 | 507 |
| Instruction bytes weighted by visits | 205,957,807 | 204,750,422 | 128,377,444 |

Across the full run, instructions fell from 90,134,586 to 89,501,120.
Object text shrank from 1,412,195 to 1,410,595 bytes. Callgrind's
32 KiB, eight-way L1 instruction cache model counted 140,272 misses
for R76, 193,089 for R77 and 50,252 for Clang. Code placement changed
along with instruction size. Hardware counters were unavailable.
The LEA counts warrant a separate experiment on address generation.
Some LEAs have multiple consumers and folding one access may leave
the address computation in place.

Nine alternating compilations on one pinned CPU took a median 630.49 ms
for R76 and 630.46 ms for R77. Each build reproduced its own object.
The times cover bitcode to object and exclude training and linking.
After other jobs finished, 45 rotating trials of 12 databases each took
a median 8.251 ms per database for R76, 8.340 ms for R77 and 6.183 ms
for Clang. Median paired ratios were 1.008 for R77/R76 (middle half
0.970–1.035) and 1.372 for R77/Clang (1.322–1.404). We saw no clear
native speedup.

Disabling loop padding separately on R76 removed 628,480 instructions
in the ten functions. Simulated misses rose to 210,889 across the
full run. The median paired runtime ratio was 1.007 (0.985–1.030).
We kept the original alignment policy.

## R78 shared field addresses

Use the [R77 command and fixed function list](#r77-local-register-dependencies).
For each memory-to-register move the profiler checks which registers
supply its base and index. If a local LEA wrote one, the report labels
the LEA by its own address operands. A load can consume two LEAs, and
several loads can use a single LEA. Each row counts consumer visits.

| LEA feeding a load | R77 | R78 | Clang -O2 |
|---|---:|---:|---:|
| RIP-relative | 546,655 | 546,655 | 0 |
| Base and index | 517,558 | 271,044 | 0 |
| Base and displacement | 237,952 | 237,952 | 224 |
| Total | 1,302,165 | 1,055,651 | 224 |
| Of these, load → LEA → load | 433,417 | 186,903 | 0 |

The switch table in `sqlite3VdbeExec` alone accounts for 330,299
RIP-relative uses. A different pattern in `sqlite3BtreeTableMoveto`
shows why the number of edges overstates the number of removable LEAs.
One LEA supplied two successive byte reads, each executed 62,826 times.
R78 folds that index directly into both loads. The two reads can issue
independently once their inputs arrive. The trace does not measure
issue times or stalled cycles.

The trained SQLite 3.46.1 object used 15 indexed groups and three
constant groups. The indexed groups account for the entire change in
these ten functions. The full run executed 89,448,619 instructions,
down from 89,501,120. Text grew by 16 bytes to 1,410,611 bytes.
Callgrind's simulated L1 instruction misses fell from 193,089 to
128,495. With just the indexed groups the same model counted 155,360
misses, so layout matters even with nearly identical instruction counts.

Nine alternating bitcode-to-object builds on one pinned CPU took a
median 652.41 ms for R77 and 652.05 ms for R78. Each reproduced its
own object byte for byte. In 45 rotating native trials of 12 databases
each, median time per database was 8.645 ms for R77, 8.632 ms for R78
and 6.327 ms for Clang. The median paired R78/R77 ratio was 0.997
(middle half 0.931–1.051) and R78/Clang was 1.362 (1.284–1.445).
The reduction in local dependencies yielded no clear SQLite speedup.

The Zstd SIMD row check also varied across runs. For 16, 32 and 64
byte rows, R78/R77 ratios of median round-trip times were 1.064,
1.048 and 0.992 during validation. A separate run pinned to one CPU
gave 0.997, 0.978 and 1.018. All frames matched in both runs.

## R79 offline predicate discovery

[Search inputs and proof limits](../../docs/LLVM.md#discover-predicate-covers-without-a-corpus)
(#150). We used SQLite 3.46.1 to evaluate the generated selector. The
search reads no SQLite files. Prior profiling and early experiments
informed the choice of what to search.

The first pass generated 54 register and 59 literal cases comparing
a result with zero. A second search found 48 more comparing a result
with an input. Counts include different widths and predicates. In a
temporary copy of lib/x64.fi we raised only the costs of immediate
TEST and both RIP-relative MOV forms to 20. With identical meanings,
94 zero comparisons and all 48 shared-input cases survived. The two
relative forms dropped out. This checks sensitivity to the cost
annotations. Static costs cannot predict application throughput.

| Trained x64 build | Callgrind instructions | Object text bytes |
|---|---:|---:|
| R78 | 89,448,619 | 1,410,611 |
| R78 plus RIP-relative only | 89,309,025 | 1,400,371 |
| R78 plus initial literal tests only | 88,639,397 | 1,406,211 |
| Both changes | 88,499,840 | 1,396,019 |
| Add word shifts | 88,289,294 | 1,395,971 |
| Add logical immediates | 88,255,635 | 1,394,995 |
| Extend to 11 restricted predicate cases | 88,241,440 | 1,394,803 |
| Replace those cases with 113 synthesized cases | 87,976,068 | 1,392,707 |
| Trained Clang -O2 | 57,820,466 | — |

The optimizer selected 1,741 predicate covers, 3,313 relative accesses,
711 wide logical immediates and nine word shifts. The additional 48
cases left this object and executable byte-identical. All 161 cases
ran in a separate generated suite of 279 functions against Clang on
LLVM 18 and 23. Each function saw 19 by 19 argument pairs.

Nine alternating pinned builds took a median 667.81 ms for R78 and
665.81 ms for the 113-case selector. With other checks running, a
repeat with all 161 cases took 955.40 and 966.02 ms respectively.
After those checks finished, another nine pairs took 689.19 ms for
R78 and 671.94 ms for the final selector. Each build reproduced its
own object. Only compare within a run.

In 45 rotating pinned trials of 12 databases each, medians were
8.428 ms for R78, 8.456 ms for R79 and 6.406 ms for trained Clang.
The median paired R79/R78 ratio was 1.005 (middle half 0.964–1.043).
R79/Clang was 1.320 (1.272–1.366). The smaller program executed
1.65% fewer instructions without a clear native speedup. Simulated
L1 instruction misses ranged from 327,578 for RIP-relative alone to
122,905 for the combined version, compared with 128,495 for R78.

The separate [two-output search](../../docs/LLVM.md#search-larger-graphs-with-two-live-outputs)
used no program input. Raising the final equivalence check's Z3
resource limit from 100,000 to 1,000,000 increased the number of
accepted rows from 89 to 106. The latter comprised 12 ADD, 36 AND,
28 OR, 22 SUB and eight XOR rows, including symmetric operands and
complementary conditions. None contributed to the timings above.

## R80 two live outputs

The [offline search](../../docs/LLVM.md#search-larger-graphs-with-two-live-outputs)
(#150) generated five producer forms, 353 transitions and 214 terminal
entries. The table counts operation paths, including different input
choices and complementary predicates. Many paths have the same meaning.

| Source operations including comparison | Paths | Executed representatives |
|---:|---:|---:|
| 2 | 42 | 42 |
| 3 | 106 | 86 |
| 4 | 780 | 158 |
| 5 | 4,294 | 176 |
| 6 | 29,658 | 176 |

`make llvm-object-check` counts paths by propagating multiplicities from
the initial state. It runs one path per reachable terminal and length
on 13 by 13 input pairs, alternating branches and Boolean results.
All 638 matched Clang for both outputs under LLVM 18 and 23. Three
negative controls exercise an escaping intermediate, a volatile store
and an overlong path. Running the selection check against R79 failed
as expected. With the controls included, x64 object text fell from
41,175 bytes to 30,823 bytes. Clang -O2 used 12,914 bytes. Every
selected region in this suite still copied an input.

The trained SQLite 3.46.1 build used two direct pairs in sqlite3AtoF.
Each replaced SUB, TEST and SETL with SUB and SETS. Alignment padding
absorbed the saved bytes. Object text stayed at 1,392,707 bytes.
Callgrind counted 87,976,314 instructions against 87,976,068 for R79.
Nine alternating pinned builds reproduced their respective objects.
Median bitcode-to-object times were 652.27 ms for R79 and 666.31 ms
for R80.

In 45 rotating pinned trials of 12 databases each, median native times
were 8.536 ms for R79, 8.422 ms for R80 and 6.313 ms for trained Clang.
Paired R80/R79 was 0.995 (middle half 0.964–1.014), with no clear
speedup. R80/Clang was 1.319 (1.300–1.370). Normal and stress outputs
matched across native x64 and emulated AArch64 and RV64.

The 84 Zstd modules compiled across the three targets. On x64 we saw
one direct pair in zstd_decompress and 12 in zstd_lazy. Seven frames
and cross-decoded payloads matched. R80/R79 ratios of median native
round-trip times were 1.004, 0.997 and 0.972 for 16, 32 and 64-byte
rows in one run. Neither application exercised longer paths. The
generated suite establishes coverage within the grammar, with little
evidence of application benefit so far.

## R81 discovering the grammar

The [generator and cut matcher](../../docs/LLVM.md#discover-a-decomposition-grammar)
(#150) start with two variables. The inputs to discovery were the LLVM
and x64 Fiat libraries, fixed probe pairs and resource bounds. The
first tie-break favored alphabetically early operators. We changed it
to favor simpler input states and froze the table before application
evaluation. Its SHA-256 was
`f639c05ff9acf77ee01968c6ed56824bc17bf5c5ddb0b20bd5e2e08e7ce7efe9`.
A fresh process with PYTHONHASHSEED=17 reproduced the same bytes.

Run `python3 spikes/llvm_grammar_check.py` after building the tools.
The two experimental models change one annotation or one value
expression. Their outputs never reach the emitter. Displaced states
count distinct control recipes absent from the other 40-state grammar.

| Temporary x64 model | Matched operations | Productions | Displaced states |
|---|---:|---:|---:|
| Unchanged | 6 | 1,379 | 0 |
| Raise register ADD cost from 1 to 20 | 6 | 1,457 | 31 |
| Replace the sum with XOR in its meaning | 5 | 1,191 | 31 |

The price change kept ADD available. Changing its effect removed it
from the matched operations. A preliminary experiment reused one
filename in a single process. The model server kept the old meaning
while the cost reader read the new file. We discarded those counts and
ran each variant in a fresh process with its own path.

The generated suite contains one witness for each production plus one
shared value with a literal. LLVM 18 and 23 both passed all 1,380
functions against Clang on 144 pairs each. The pass made 1,270 cuts
and removed 2,731 IR operations. On LLVM 23 the x64 object used
54,536 bytes of text versus 66,930 for R80 and 11,853 for Clang -O2.
The suite is constructed from the grammar and cannot predict coverage
on third-party programs.

On the existing 320 synthetic recurrence graphs, the pass made 713
cuts and removed 1,024 IR operations. The subsequent loop pass saw
257 coupled blocks instead of 320. Both builds matched the Python
oracle. The original 320-block check still runs with `--no-grammar`.
Text fell from 49,369 to 48,905 bytes. Most of the local IR savings
did not survive later optimization.

SQLite and the 28 x64 Zstd modules selected zero cuts. The AArch64
and RV64 builds bypass the pass. All 84 Zstd modules compiled, and
standard and stress SQLite results matched on all three targets.
Trained SQLite x64 objects and executables were byte-identical to R80.
The median of 45 paired native ratios was 0.991× R80 and 1.335×
trained Clang. Any R80/R81 timing difference here is measurement noise.

Nine alternating pinned SQLite builds took a median 626.29 ms on R80
and 654.95 ms on R81. To separate pass overhead from other changes
in the compiler binary, we ran 13 more pairs using the same R81
executable. Medians were 620.30 ms disabled and 616.76 ms enabled.
Every output reproduced the same object. These runs do not resolve
a consistent compile-time difference.

## R82 parameter relationships

The [parameter generator](../../docs/LLVM.md#discover-parameter-relationships-across-a-graph)
(#150) used no application files, frequency data or Clang results.
We chose the local graph shapes, guard language, fixed probes and
six-operation budget. The generator selected operators, literal
expressions and guards. We froze the matcher and generated table
before the application runs. The header SHA-256 was
`dd91327708b6e7547203649fb2875837635c143ff9baca1421c0d52fcbf16fd7`.

The unchanged model produced eight chain rules, 16 ways to move a
literal, 12 ways to join two parameterized branches and 14 rules for
a shared operand. Eight more chain rules require a literal guard.
`python3 spikes/llvm_grammar_check.py` runs each model in a separate
process. The modified libraries are temporary and never emit code.

| x64 model | Unconditional rules | Guarded rules |
|---|---:|---:|
| Unchanged | 50 | 8 |
| Register ADD cost raised from 1 to 20 | 49 | 8 |
| Register ADD effect changed to XOR | 28 | 6 |

The directed test includes both sides of every guard, a seven-input
expression, a wide-literal rejection and an escaping intermediate.
It checks 67 cuts and eight accepted guards in 77 functions. Disabling
the pass tripped that check as expected. With 1,024 additional seeded
graphs, the pass made 995 cuts, removed 1,007 operations and accepted
39 guards. All 1,101 functions matched Clang on 512 argument tuples
each with LLVM 18 and 23.

| x64 text bytes, LLVM 23 | R82 disabled | R82 enabled | Clang -O2 |
|---|---:|---:|---:|
| Directed cases | 4,421 | 3,845 | 1,055 |
| Directed plus random | 95,030 | 88,678 | 20,264 |

The 13.0% and 6.7% reductions apply to those suites. The random test
deliberately repeats operators. Clang can eliminate dead computations
outside the scope of this local matcher.

SQLite and the 28 x64 Zstd modules selected zero parameter cuts. All 84
Zstd modules compiled. AArch64 and RV64 bypass this pass. Standard and
stress SQLite results matched on all three architectures. The trained
SQLite x64 object and executable matched R81 byte for byte. In 45
rotating trials of 12 databases, median paired native time was 1.007×
R81 and 1.329× trained Clang. The R81 difference is timing noise.

For compilation we used the same executable with and without
`--no-parameters`. In 13 alternating pinned pairs during another check,
medians were 639.65 ms disabled and 679.33 ms enabled. After the check
finished a repeat gave 632.69 ms disabled and 617.86 ms enabled. The
two runs do not establish a consistent change in compile time.

## R83 machine operands

We fixed the four input contracts and the encoder conventions before
running application tests. The generator reads Fiat models and invokes
the assembler and Z3. It sees no execution traces, application IR or
Clang code. The scope is x64 scalar comparisons. The decision to search
flag producers and the register and memory contracts are human inputs.
The legal widths, condition codes and operand orientations come from
the [proof search](../../docs/LLVM.md#discover-machine-operand-representations).
The two new register forms and four memory forms model instructions
missing from the original search space. Their costs are estimates.

The oracle in `spikes/llvm_object_check.py` runs 191 functions on 512
input pairs each. It includes nonadjacent loads and a branch separated
from its comparison by a store to the same pointer. During review we
found that checking only adjacency of load and comparison could defer
the read across that store. We tightened eligibility and reran the
tests with the same generated table. The change excluded 12 load
folds in trained SQLite.

| Trained SQLite x64 | R82 | R83 |
|---|---:|---:|
| Object text bytes | 1,392,707 | 1,391,971 |
| Callgrind instructions | 87,976,813 | 87,892,852 |
| Data reads | 25,030,154 | 25,030,258 |

The selector used the table 4,410 times, including 44 direct slices
and 1,854 memory reads. These counts include opportunities the previous
emitter already handled. The difference in total instructions is 0.095%.

To test cost sensitivity, change only the first `@cost 1` in a temporary
copy of `tools/fm/x64_operands.fi` to `@cost 9` and regenerate in a new
process. Six zero-extended i8 entries switched to 32-bit comparisons.
The signed and raw entries retained the byte instruction. The production
header SHA-256 stayed
`a3ecfd0cf44200a90381dd5c86d17c597e8f36a8a9794685a1c5033afb3821b0`.

LLVM 18 and 23 object checks passed. Standard and stress SQLite outputs
matched on all three targets. All 84 Zstd modules compiled. The 28 x64
modules used 3,171 table entries, including 69 slices and 959 loads.
Seven Zstd frames and cross-decoded outputs matched, along with all
three row sizes. Row timings varied in both directions.

We repeated native measurements after the other checks finished because
one timing run overlapped another process on the same core. Over 45
rotating trials of 12 databases the median paired runtime was 1.004×
R82 (interquartile range 0.956–1.065) and 1.355× trained Clang.
There is no clear runtime win. Across 13 alternating pinned compiler
pairs, median SQLite compilation took 670 ms with `--no-representations`
and 708 ms enabled. An earlier series gave 623 and 702 ms. The observed
compile-time regression merits follow-up. Disabled objects matched R82
byte for byte.

## R83.1 unoptimized bitcode

Do earlier rules fire frequently before optimization? We held the R83
backend and all generated tables fixed at `b1532d8`. The following
command needs a matching Clang, llvm-dis, opt, LLD and llvm-object,
plus GNU size and static x86-64 Linux libraries.

```sh
python3 benchmarks/meaning/unoptimized.py /path/to/sqlite /path/to/zlib
```

We used LLVM 23, the SQLite 3.46.1 amalgamation and the eleven zlib
1.3.1 library sources from the codec benchmark. We compiled the drivers
with Clang and excluded them from the counts. For each library we ran
the same bitcode with both passes off, R81 alone and both on. In the
last mode R82 runs before R81. We retained the R83 operand selector
throughout. Raw `-O0` keeps `optnone`. The promoted variant disables
that attribute and runs only `opt -passes=mem2reg`. The `-O2` control
uses no profile. All three profiles disable both vectorizers.

| Library | Profile | R81 cuts | R82 cuts | Text off | Text both | R83 pairs |
|---|---|---:|---:|---:|---:|---:|
| SQLite | O0 | 0 | 14 | 1,235,623 | 1,235,559 | 2,082 |
| SQLite | promoted | 0 | 14 | 875,516 | 875,420 | 2,079 |
| SQLite | O2 | 0 | 0 | 1,361,139 | 1,361,139 | 4,410 |
| zlib | O0 | 0 | 6 | 92,238 | 92,206 | 242 |
| zlib | promoted | 0 | 9 | 63,946 | 63,898 | 242 |
| zlib | O2 | 0 | 0 | 83,136 | 83,136 | 287 |

Each R82 cut removed one operation. None used a conditional guard.
The 58 rules are alternatives, and the counts are static applications.
Repeated applications of one rule count separately. R81 alone produced
the same text sizes as the disabled control. R83 pair counts include
comparisons that already had an efficient lowering.

All 18 executable outputs matched the corresponding Clang O2 control
byte for byte on the SQLite harness and upstream zlib example. The
script compares stdout and checks exit status. This gives no runtime
comparison or whole-program equivalence proof.

As a diagnostic, the script reads the six operator names from the
generated grammar and counts Clang SSA expressions whose direct child
is another such operator of the same width. This textual census runs
before Fiat lowering and ignores uses, guards, profitability and block
boundaries. It assumes ordinary unquoted Clang SSA names.

| Nested roots (i32 / i64) | Raw O0 | Promoted | O2 |
|---|---:|---:|---:|
| SQLite | 684 / 230 | 1,046 / 278 | 1,427 / 388 |
| zlib | 100 / 76 | 156 / 174 | 180 / 216 |

The heavy-use hypothesis failed. Stack promotion exposed more nested
i64 expressions but added only three cuts. Even O2 has hundreds of
nested i64 roots. Root count alone does not explain the absence of
profitable matches. Both grammars currently exclude i32. A separate
width experiment would need fresh proofs before measuring how many of
those expressions can actually shrink.

## R84 integer widths

We froze the [projection proofs and cast rules](../../docs/LLVM.md#project-the-grammar-across-integer-widths)
before application testing. The generator takes only Fiat model inputs.
The original binary operators and prices come from the i64 search.
We supplied the width set, projection test and two cast patterns.
The solver checked 18 operator projections and 24 conditional implications
and selected the operators that can move across each extension. The
generated parameter header SHA-256 was
`4b3862562b50835ebcf68e6f0afbaf75a0b12fc3180e494a5642a56b27c2dfe5`.
The original grammar header stayed unchanged.

Run the R83.1 command again with this revision. For the original
R81-only control use revision `1b58a01`. The current script runs
`--no-grammar`, `--i64-grammar` and the default. The table compares
the last two. Counts refer to static cuts. The parameter column
shows i64-only and full-width counts in that order. The expression
and cast columns show the full-width run.

| Library | Profile | Expression | Parameter | Cast | Text i64 | Text all widths |
|---|---|---:|---:|---:|---:|---:|
| SQLite | O0 | 0 | 14 → 21 | 57 | 1,235,559 | 1,235,415 |
| SQLite | promoted | 1 | 14 → 24 | 57 | 875,420 | 875,436 |
| SQLite | O2 | 0 | 0 → 0 | 0 | 1,361,139 | 1,361,139 |
| zlib | O0 | 0 | 6 → 16 | 3 | 92,206 | 92,195 |
| zlib | promoted | 0 | 9 → 19 | 3 | 63,898 | 63,866 |
| zlib | O2 | 0 | 0 → 0 | 0 | 83,136 | 83,136 |

All 18 outputs matched Clang. The raw builds went from 20 to 97 cuts
and saved 155 text bytes together. In promoted SQLite the pass removed
134 additional IR operations but text grew by 16 bytes. A count of
removed extensions cannot account for how the backend places values
in registers or normalizes their high bits. No guard fired in these
applications. The optimized inputs still offered no wins. All 84 Zstd
modules compiled and none of the 28 x64 modules used a cut.

Trained SQLite produced byte-identical objects and executables against
R83. This leaves no native runtime improvement to measure. In 13
alternating pinned compilation pairs during regeneration checks,
medians were 706 ms with the i64 control and 692 ms with all widths.
The ranges overlapped substantially.

The LLVM 18 and 23 object suites passed, including 1,995 grammar
functions. We also ran the LLVM 23 driver locally with each input
ranging from 0 to 255, exhausting all i8 pairs. Directed tests include
both extension signs, mixed signs, all six width pairs, and wraparound.
A first attempt passed an overflowing unsigned value to LLVM's narrow
APInt constructor. The assertion exposed the need to truncate the
computed literal explicitly. The final suite matched Clang and used
180 cast cuts. Its LLVM 23 object text shrank from 87,655 to 85,868
bytes. Standard and stress SQLite outputs agreed across all three ISAs.
Only x64 runs this grammar.

## R85 machine plans

Can a cheaper implementation survive after the source optimizer has
removed the obvious algebraic identities? We fixed the x64 instruction
formats, two-step bound, cost objective and register contracts, then
ran the [offline search](../../docs/LLVM.md#select-machine-plans-after-allocation)
on Fiat models. Neither programs, profiles nor compiler output entered
discovery. We froze the generator, table and emitter before application
tests. The table SHA-256 was
`71c68fbad52728a419b56b3bfbdd876a09ae91199cc5a15f3a7ba35566071642`.

The search found 117 distinct (operation, width, literal) keys and
197 choices with a strict cost decrease after accounting for register
ties. As a sensitivity check, in a temporary copy of the library
we changed only the immediate `shl d:reg, n` price from 1 to 12 and
regenerated in a separate process. Just 27 keys survived. One alternative
for multiplication by 2⁵⁶ read a zero-extended low byte and rotated
left by 56. The modified table never entered the application runs.

The LLVM 18 and 23 suites compared 234 functions against Clang with
512 input pairs each. They exercised 197 selections including 96
two-step sequences. On LLVM 23 the fixture text fell from 12,265 to
11,621 bytes. This fixture intentionally enumerates the generated keys.

Run the application comparison from the repository root with LLVM 23
and the same sources and drivers as R83.1.

```sh
python3 benchmarks/meaning/unoptimized.py --machine /path/to/sqlite /path/to/zlib
```

The control uses `--no-machine-plans`. Every row had identical IR
instruction and earlier pass counts across the pair. All 12 outputs
matched the Clang control.

| Library | Profile | Plans | Two steps | Estimated saving | Text off | Text on |
|---|---|---:|---:|---:|---:|---:|
| SQLite | O2 | 80 | 0 | 141 | 1,361,139 | 1,360,691 |
| SQLite | O0 | 175 | 41 | 272 | 1,235,415 | 1,235,239 |
| SQLite | promoted | 168 | 77 | 224 | 875,436 | 875,420 |
| zlib | O2 | 68 | 0 | 113 | 83,136 | 82,638 |
| zlib | O0 | 91 | 9 | 98 | 92,195 | 91,694 |
| zlib | promoted | 88 | 8 | 99 | 63,866 | 63,458 |

Estimated savings sum local latency-plus-micro-op score differences
once per static site. They cannot predict elapsed cycles. All 84 Zstd
modules compiled. The 28 x64 modules selected 420 plans, all single-step.
Seven compressed frames and cross-decoded payloads matched, as did all
three row sizes. The 16, 32 and 64 byte row trials took 2,022, 1,943
and 1,944 µs per roundtrip versus 2,043, 1,893 and 1,859 for R84.

The separate trained SQLite build saved 496 text bytes. Standard and
stress outputs matched across all three targets. Only x64 uses the new
pass. Callgrind counted 87,941,338 instructions versus 87,891,800 on
R84. In `checkTreePage`, two copy-and-mask sites became zero-extending
reads. Together they saved 8,356 dynamic instructions. Changed alignment
added 77,428 executed NOPs in that function, for a net increase of
69,072 instructions. This illustrates a cost outside the local model.

We rotated R84, R85 and trained Clang over 45 pinned trials of 12
databases. During regeneration the median paired native runtime was
1.013× R84 and 1.365× Clang. After checks finished, the repeat gave
0.986× R84 (interquartile range 0.930–1.017) and 1.314× Clang.
The measurements do not establish a speedup. To compare compilation
we alternated 13 pairs of the same binary with and without
`--no-machine-plans`, checking object bytes against R84 and R85.
Median compilation times during checks were 658 ms disabled and
680 ms enabled. The quiet repeat gave 711 ms disabled and 697 ms
enabled. Neither direction was consistent across the runs.

## R86 final layout

We froze the [layout selector](../../docs/LLVM.md#choose-machine-decompositions-during-final-layout),
generator and models before evaluating applications. Discovery used
Fiat meanings, costs and encoding probes. The search space, 16-byte
alignment, dependency weights and fetch penalties were fixed by hand.
No application traces or compiler examples entered the search. The
generated header SHA-256 was
`d3e8410b4be16753743aa32096e57f99456344de159947f93accb8a75f103d3b`.

The search admitted six immediate multiply alternatives to copy plus
shift. On a 96-function fixture we varied the shift and the number of
intervening operations before its first use. An initial chain of XORs
collapsed in the existing grammar, making all uses immediate. Replacing
the intervening expressions with logical shifts exposed both dependency
classes. LLVM 18 and 23 suites passed. The LLVM 23 disassembly had 96
of 96 aligned backedges versus zero with the old emitter. It used 18
direct forms. Object text fell from 10,361 to 9,597 bytes.

In a temporary model we priced the nine-byte NOP and immediate multiply
at 12 each. The generator decomposed a nine-byte gap into three and
six bytes. All 18 direct selections survived because some three-byte
reductions also saved a whole alignment window. Raising the multiply
cost to 40 removed all 18. These tests used a separate build.

Run `python3 benchmarks/meaning/unoptimized.py --layout /path/to/sqlite /path/to/zlib`
using the R83.1 sources. The control is `--no-layout`. All twelve
outputs matched Clang. A choice is an eligible site with distinct
physical registers. Direct counts how often the shorter form won.

| Library | Profile | Headers | Choices | Direct | Text off | Text on |
|---|---|---:|---:|---:|---:|---:|
| SQLite | O2 | 2,716 | 96 | 12 | 1,360,691 | 1,360,019 |
| SQLite | O0 | 857 | 0 | 0 | 1,235,239 | 1,235,399 |
| SQLite | promoted | 1,508 | 0 | 0 | 875,420 | 875,196 |
| zlib | O2 | 138 | 8 | 0 | 82,638 | 82,609 |
| zlib | O0 | 97 | 0 | 0 | 91,694 | 91,712 |
| zlib | promoted | 140 | 0 | 0 | 63,458 | 63,556 |

The pass runs only on x64. Standard and stress SQLite outputs matched
on all three targets. All 84 Zstd modules compiled. The x64 subset
had 1,372 aligned loops and 14 direct forms from 53 choices. Seven
cross-decoded frames and all three row sizes matched. During other
checks the 16, 32 and 64 byte row trials took 1,974, 1,890 and 2,007
µs per roundtrip against 2,272, 2,256 and 2,482 on R85. Treat these
shared-host measurements as exploratory.

The trained SQLite build had 1,839 aligned loops and 14 compact
sequences in 94 choices. It saved 272 text bytes but shortened 58
fewer branches. We classified Callgrind PCs with Capstone, counting
NOP and XCHG AX, AX. Dynamic padding fell from 868,675 to 526,817.
In checkTreePage it fell from 202,091 to 85,751. Total dynamic
instructions fell from 87,941,338 to 87,599,460. Only 20 of the
341,878 fewer instructions came from outside the padding category.

Over 45 rotating pinned trials of 12 databases, median paired
runtime during other checks was 1.000× R85 and 1.350× trained Clang.
The quiet repeat gave 0.993× R85 (interquartile range 0.963–1.033)
and 1.351× Clang. The padding reduction did not establish a native
speedup. In 13 alternating pinned pairs, compiling trained SQLite
during checks took 720 ms disabled and 752 ms enabled. We verified
that the disabled object matched R85 byte for byte.
The quiet repeat took 645 ms disabled and 659 ms enabled, a 2.2%
increase in the medians.

## R87 joint outputs

Question before application tests. Can a selector discover one instruction
that implements a live integer result and several independently requested
predicates, without a list of carry, sign or comparison idioms?

Discovery used only the Fiat LLVM and x64 libraries, encoder and costs.
The search space fixes two register inputs, a result, zero and adjacent
integer comparisons. It leaves opcode, operand order and condition choice
to the [joint output generator](../../docs/LLVM.md#select-a-register-result-and-several-predicates-together).
The first encoding check rejected our assumption that the assembler
omitted the neutral REX prefix for low i32 registers. We retained Fiat's
exact encoding. We froze the generator, table and emitter before loading
application inputs. The generated header SHA-256 was
`8f02e4d9599d65e125a3786001f92c1cbeb53660d9f4067cbf5d03673fc5c5f8`.

Both widths yielded add, subtract, AND, OR and XOR. Four operations also
admitted reversed operands. The 18 forms have 360 proved predicate
entries including reversed forms. For example, a sum can expose an
unsigned comparison against an input and the sign of the result.
A difference can expose comparisons between the original inputs.
There is no special case for either relationship in the matcher.

The old executable failed the new coverage assertion. LLVM 18 and 23
each passed 216 generated x64 functions against Clang on 512 pairs per
function. Each direct-order entry appears as the first predicate.
The expanded test counted 540 consumed comparisons, 108 direct branches
and 54 four-predicate bundles. Another 54 functions interrupt reuse with
an unsupported literal then request an otherwise eligible predicate.
Reversed entries have SMT and encoding checks. The test does not force
all physical assignments.

Run `python3 benchmarks/meaning/unoptimized.py --outputs SQLITE ZLIB`
on the same sources as R86. Every enabled output digest matched its
disabled control. Every application bundle consumed one predicate.

| Input | Bundles | Direct branches | Text disabled | Text enabled |
| --- | ---: | ---: | ---: | ---: |
| SQLite O2 | 18 | 15 | 1,360,019 | 1,359,955 |
| SQLite O0 | 0 | 0 | 1,235,399 | 1,235,399 |
| SQLite promoted | 6 | 6 | 875,196 | 875,196 |
| zlib O2 | 7 | 7 | 82,609 | 82,577 |
| zlib O0 | 0 | 0 | 91,712 | 91,712 |
| zlib promoted | 1 | 1 | 63,556 | 63,556 |

Six SQLite stress outputs agreed across the three targets. All 84 Zstd
modules emitted. The x64 subset used 16 bundles and 12 direct branches.
Seven native frames cross-decoded and all three row widths matched.
During concurrent checks the 16/32/64-byte Zstd round trips took
1966/1842/1854 microseconds versus 1920/1826/1752 on R86. All three
point estimates were slower.

Trained SQLite used 17 bundles with 14 branches. Its text shrank from
1,391,203 to 1,391,155 bytes. Callgrind counted 87,599,460 to 87,550,046
instructions, unchanged reads and writes, and 167,441 to 170,750 simulated
L1 instruction misses. A smaller static footprint did not imply fewer
simulated misses. The disabled object was byte-identical to R86.
During concurrent checks 13 alternating pinned compile pairs gave
954 ms disabled and 1017 ms enabled. The 45 rotating runtime trials of
12 databases gave a median paired 0.988× R86 and 1.317× trained Clang.

A repeat while the generators ran gave 795 ms disabled and 747 ms
enabled, reversing the compile-time ordering. Paired runtime was
0.975× R86 (interquartile range 0.915–1.019) and 1.366× trained Clang.
Neither run establishes a speedup. Adjacent sharing is mechanically
feasible. The application data provide no evidence of frequent use of
the second predicate. A follow-up could derive flag-preserving gaps
from intervening instruction meanings and reject crossings that change
the allocated inputs or consume the flags.

## R88 bounded regional oracle

Can a short machine program replace a much larger computation, and
how much does either backend leave on the table? The
[offline search](../../docs/LLVM.md#bound-regional-synthesis-offline)
uses no compiler output, training profile or application traces. The
comparison invokes the compilers only after the oracle has chosen its
programs. No changes to online compilation.

Build `build/fiat`, `build/fiatm` and `build/llvm-object` as above.
Use Python with Z3, Clang, LLVM utilities including llvm-mca, ld.lld and
qemu-riscv64 on PATH. Run from the repository root.

```sh
python3 benchmarks/meaning/regional.py build/regional
python3 benchmarks/meaning/regional.py build/regional-89 --seed 89
llvm-dis build/regional/raw.bc -o -
llvm-objdump -d --mattr=+m build/regional/oracle.o
```

### Frozen experiment

Seed 88 generates 32 regions at each length. Each step uses its predecessor
and a uniformly selected older value in random operand order. The first
step uses both inputs. All operations are syntactically reachable.
Repeated inputs and cancellations are allowed. This construction favors
shared expressions with long chains and only two independent inputs.
It is a synthetic headroom test. It cannot estimate application speed.

The search discovers add, subtract, AND, OR and XOR at price one and
multiply at price three. Source generation uses the five price-one
matches. The first implementation proved candidates in depth-first order
and kept querying after unknowns. Cost ordering, counterexample replay
and an explicit inconclusive-query budget made the offline run practical.
The final search code SHA-256 before the main comparison was
`0094674370e45b12577eef927add4a5296123ba0900e2ac81ba8b987770361e4`.

The enumerator visited 16, 272, 7,795 and 332,147 connected programs at
prices one through four. This includes redundant programs and different
topological orders. Candidate checks across all source nodes returned
708 UNSAT, 21 SAT and 107 unknown with Z3 5.5.0. Unknown never admits a
substitution. The unpruned two-step reference caught a deliberately
overaggressive frontier check. Two runs produced identical oracle objects.
The complete second run including both compilers, execution and modeling
took 47 seconds on this machine.

### Results

[Per-region measurements](regional-r88.csv) use LLVM 23.1.8. Both
backends received identical raw bitcode, then identical bitcode after
`opt -O2`. LLVM code generation uses `llc -O2` in both cases. The
RV64 integer code uses the LP64D ABI to link with Fiat. The harness
compares all five outputs under QEMU on 512 pairs per region, including
one-hot inputs and their complements. All 65,536 comparisons per backend
matched. QEMU supplies correctness checks only.

| IR nodes | Exact / 32 | Lower | Oracle | Fiat raw | LLVM raw | Fiat after O2 | LLVM after O2 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 30 | 85 | 87 | 256 | 113 | 194 | 93 |
| 8 | 14 | 122 | 166 | 352 | 203 | 284 | 179 |
| 12 | 10 | 133 | 241 | 480 | 310 | 338 | 229 |
| 20 | 2 | 153 | 518 | 736 | 559 | 570 | 452 |
| Total | 56 | 493 | 1,012 | 1,824 | 1,185 | 1,386 | 953 |

All prices above are sums of body costs. The CSV also reports full cost
through the last instruction before return, excluding post-return padding.
Body cost removes stack-pointer adjustments and stack saves/restores.
Core cost additionally excludes every zero-immediate ADDI, including
zero materialization. It is a diagnostic discount, not executable code.
The lower bound applies only to the oracle vocabulary. The oracle column
is an attainable upper bound in that vocabulary.

| Backend | Full | Body | Core | Oracle wins / ties / losses | Modeled faster / equal / slower on wins |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fiat raw | 3,360 | 1,824 | 1,440 | 128 / 0 / 0 | 128 / 0 / 0 |
| LLVM raw | 1,185 | 1,185 | 1,183 | 53 / 52 / 23 | 48 / 3 / 2 |
| Fiat after O2 | 2,922 | 1,386 | 988 | 117 / 2 / 9 | 103 / 9 / 5 |
| LLVM after O2 | 953 | 953 | 946 | 17 / 70 / 41 | 15 / 2 / 0 |
| Oracle | 1,012 | 1,012 | 1,010 | — | — |

The oracle saves 27.0% against Fiat after O2. Discounting zero-immediate
ADDI reverses the aggregate comparison. The oracle still beats that
discounted Fiat score in 35 regions. On the 56 certified cases, total
oracle cost is 138 versus 346 for Fiat and 171 for LLVM after O2. This
subset is biased toward shorter and more reducible goals.

Across all regions optimized LLVM beats the oracle by 59 cost units.
Choosing the cheaper body independently could save 42 of LLVM's 953
units (4.4%) or 394 of Fiat's 1,386 (28.4%). These are hindsight choices.
They assume free switching and give no compile-time or runtime guarantee.

For example, region 91 reduces 12 live IR operations to `xor x10, x10, x11`.
The search proved price one optimal. Both optimized backends retained nine
arithmetic instructions. The modeled cycles for 100 repetitions were 103
for the oracle, 803 for LLVM and 1,103 for Fiat including copies.

The cycle check runs each body separately through llvm-mca with the
SiFive U74 model for 100 iterations. It includes physical register
dependencies across repetitions and assigns zero to empty bodies.
Model totals were 93,130 cycles for the oracle, 114,584 for optimized Fiat
and 78,886 for optimized LLVM. Of the 17 wins against optimized LLVM, the
model totals fell from 9,652 to 6,051 cycles. Five static wins against
optimized Fiat regressed in the model. The model omits function frames,
returns, callers and cache behavior. Native hardware timing remains open.

### Replication

[Seed 89](regional-r88-89.csv) used the same frozen search and 128 fresh
regions. QEMU agreed again. The oracle certified 59 minima and cost
1,100 versus 1,489 for Fiat and 1,052 for LLVM after O2. Of 15 static
wins against optimized LLVM, 13 improved in the cycle model, one tied
and one regressed. Choosing only cheaper bodies could save 57 units
(5.4%) against optimized LLVM. No 20-node result was certified.

The strongest follow-up is to generalize short proved substitutions over
internal cuts of longer regions. Keep the original implementation available
when a decomposition adds work. Separately investigate the leaf register
copies, which account for much of Fiat's measured deficit here.

## R89 regional grammar

Can a generated matcher recover 80% of R88's available savings with
less than 10% added compile time? The [generator and matcher](../../docs/LLVM.md#generalize-regional-proofs-into-a-rewrite-grammar)
use the instruction meanings and prices. Neither consumes the oracle's
answers, measured compiler output or application data. Generation fixed
73 states and 3,108 proved transitions before the first comparison.
The table SHA-256 remained
`d7ce0544765ac958237478b794131f15234122c1c9f8f2e368fc3f630d446577`.

### Controls and correction

R88's runner requests `--no-regional` to preserve its original objects.
The new runner requires byte identity with those controls. It executes
the oracle, control, allocation without rewrites (`--leaf-only`) and
default emitter on both raw and optimized inputs. It consumes the same
LLVM tools and QEMU as R88. For example, use an available isolated core
in place of CPU 2 as needed.

```sh
python3 benchmarks/meaning/regional.py build/regions-90 --seed 90
taskset -c 2 python3 benchmarks/meaning/regional_compare.py build/regions-90 build/grammar-90 --trials 12
```

A first implementation compared only local plan costs. On seeds 88 and
89, ten raw and five optimized bodies grew against the leaf control.
Duplicating a shared value could erase the saving. One five-operation
case even reported 4,294,967,295 operations saved. A regression test
reproduced the unsigned wrap. We added a root check and a retry with
the original operations, then reran both seeds and tested fresh seed 90.
No grammar entry or search parameter changed.

### Cost and coverage

Per-region data for [seed 88](regional-r89-88.csv),
[seed 89](regional-r89-89.csv) and [seed 90](regional-r89-90.csv)
use the R88 body metric. The leaf column includes allocation only.
The R89 column includes allocation and rewriting. LLVM numbers come
from the corresponding oracle run. O2 applies the same optimized input
to both backends. The oracle always starts with the raw meaning.

| Input | R88 | Leaf | R89 | Oracle | LLVM |
| --- | ---: | ---: | ---: | ---: | ---: |
| 88 + 89 raw | 3,648 | 2,895 | 2,271 | 2,112 | 2,397 |
| 88 + 89 O2 | 2,875 | 2,572 | 2,526 | 2,112 | 2,005 |
| 90 raw | 1,824 | 1,440 | 1,138 | 1,049 | 1,178 |
| 90 O2 | 1,439 | 1,277 | 1,254 | 1,049 | 1,009 |

For each region, available savings equal the positive part of baseline
minus oracle. Credit only positive savings up to that region's available
amount. Sum credits and divide by summed availability. This prevents
a win beyond the bounded oracle in one region from concealing a miss
elsewhere. Report regressions separately. The final emitter increased
no body costs against either control across these 384 regions.

| Input | Both improvements vs R88 | Grammar alone vs leaf |
| --- | ---: | ---: |
| 88 + 89 raw | 1,295 / 1,536 (84.3%) | 542 / 783 (69.2%) |
| 88 + 89 O2 | 294 / 798 (36.8%) | 38 / 542 (7.0%) |
| 90 raw | 650 / 775 (83.9%) | 266 / 391 (68.0%) |
| 90 O2 | 162 / 399 (40.6%) | 23 / 260 (8.8%) |

The combined path cleared the raw-input target. Rewriting alone missed
it. Seed 88 region 91 became a single XOR on both input profiles.
The previous optimized body cost 12, including three copies. Across the
first two seeds llvm-mca modeled 213,863 cycles for R89 raw versus
339,968 for R88 and 210,865 for LLVM. The lower static cost against raw
LLVM did not translate to fewer modeled cycles. These are U74 simulations,
not hardware timing.

### Compilation and execution

Pinned timing uses 64 copies in a single 8,192-function bitcode module,
12 rotating trials per mode and seed, and checks repeat object identity.
The CLI timings include process startup, parsing, verification, allocation
and ELF output. Other checks ran concurrently. Median paired R89/R88
compile ratios were 0.852 and 0.818 on raw seeds 88 and 89, and 0.979
and 0.992 after O2. Seed 90 used nine trials and gave 0.856 raw and
1.051 after O2. R89 median times ranged from 22 to 39 microseconds
per function in this environment. Absolute sub-microsecond compilation
remains unestablished.

LLVM 18 and 23 object suites exercised 3,108 transition-derived functions
plus internal and escaping-use cases under QEMU with and without rewrites.
The generated tests cover syntactic combinations. They do not assert
that each edge fires after operand canonicalization. The R88 corpus
runner compared 512 pairs per function in each mode.

SQLite's two RV64 inputs matched the existing result digest. Neither
they nor the 28 RV64 Zstd modules selected a region. Nine alternating
pinned SQLite compile pairs produced identical objects and a median
paired ratio of 0.955. The absence of application hits limits the result
to synthetic regions. The next experiment should examine cuts through
multiple live outputs and mixed operations, while retaining a separate
allocation control.

## R90 partial DAGs

Question before evaluation. Can the same arithmetic proofs support a
second live value across opaque instructions without pricing the first
value twice? The [joint table](../../docs/LLVM.md#rewrite-partial-dags-with-several-live-outputs)
was derived from the Fiat libraries without reading program examples,
compiler output or the earlier oracle's results. The R89 transition
matrix stayed byte-identical. The complete generated header SHA-256
was `21e12388c979add5e533b6edcb41b5977d0506eae401aba69497e47aac736eca`.
The generator and emitter were frozen before application runs.

### Reproduction

Use the R88 toolchain. Pin to an available core for timings. Extra
modules after `--extra` are compiled in both modes and timed. Their
execution needs the corresponding program harness.

```sh
taskset -c 2 python3 benchmarks/meaning/partial.py build/partial91 --seed 91 --trials 15
taskset -c 2 python3 benchmarks/meaning/partial.py build/partial92 --seed 92 --trials 15
```

The R89 runner now passes `--no-partial` for its grammar control.
Control objects for both profiles and both seeds matched the pre-R90
executable byte for byte. All comparisons below retain the leaf allocator.

### Three outputs at arbitrary positions

Generate 64 functions per length (5, 8, 12, 20), alternating i32 and i64.
Choose operations and references with R88's random source generator.
Expose the values after one third and two thirds of the computation
through stores and return the last value. The first store overwrites the
location holding the second input. No filtering by match or reducibility.
QEMU compared all three outputs with LLVM on 128 pairs per function for
raw and optimized bitcode. All 65,536 input triples of results matched in
each mode. LLVM optimization introduced memset in some cases. The
freestanding driver provides it.

| Seed and input | R89 → R90 IR ops saved | Multi-output cuts | Explicit reuses | Instructions R89 → R90 | Modeled cycles R89 → R90 | Compile ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 91 raw | 41 → 162 | 69 | 9 | 9,506 → 9,180 | 961,168 → 928,568 | 1.026 |
| 92 raw | 55 → 143 | 67 | 12 | 9,495 → 9,255 | 960,168 → 934,768 | 1.036 |
| 91 O2 | 0 → 15 | 5 | 4 | 8,306 → 8,276 | 828,765 → 825,965 | 1.017 |
| 92 O2 | 1 → 27 | 16 | 3 | 8,295 → 8,254 | 827,462 → 823,662 | 1.019 |

The first column of counts measures the reductions credited by each
regional pass against its input IR. Instruction counts include the
function frame and exclude return and trailing padding. Optimized LLVM
emitted 4,415 and 4,342 instructions respectively. R90 still emitted
almost twice as many after O2. llvm-mca used the SiFive U74 model for
100 iterations, excluding functions with calls or branches in their
bodies. All 256 raw functions qualified per seed, and 255 and 254 after
O2. These simulated cycles do not establish a hardware speedup.

The raw instruction reduction was 3.0% and the O2 reduction was 0.4%.
Only 21 of 136 raw multi-output regions explicitly reused an earlier
result. Most wins came from being able to simplify part of a graph
while keeping other live definitions intact.

### Targeted and application checks

The new counter assertion failed against R89. LLVM 18 and 23 ran 640
functions constructed from the 320 table entries at both widths with
a load and a clobbering call between observable results. R90 selected
298 joint reductions and removed 400 IR operations. Text including
alignment fell from 78,532 to 73,084 bytes. This is a coverage test,
not an independent estimate of hit rate.

On the existing 320 recurrence graphs, 119 regions saved 542 IR
operations. Of those, 118 preserved multiple results and eight reused
a prior output. Text fell from 85,988 to 85,460 bytes. The original
coupling assertion failed because 293 feedback graphs remained coupled.
The test still requires 320 in the R89 control and executes both against
the independent Python oracle.

Both RV64 SQLite runs matched the expected digest. Neither input nor
the 28 Zstd modules selected any regional rewrite. No claim of a real
application speedup follows from these results.

Timings are the median of paired wall-time ratios for alternating CLI
invocations including parsing, verification and ELF output. Other checks
ran concurrently. The 15-pair recurrence and SQLite ratios were 1.005
and 1.025 respectively. SQLite objects were identical. R89 seed 88
batches of 8,192 functions over 12 pairs took 155.9 → 156.7 ms raw
and 142.1 → 156.9 ms after O2 (paired ratios 1.003 and 1.037).
Absolute times were about 19 microseconds per function with R90.

## R91 mixed domains

Discovery used only the bounded operation families, Fiat meanings,
encoding probes and costs described in the [protocol](../../docs/LLVM.md#select-mixed-domain-rv64-regions).
Before application evaluation the generated header had SHA-256
`a3433712f7741aa19a5b076ce0f00f6ed33c477ec619e528b57a5b5521e03629`.
No application-driven rule edits followed.

The counter test failed against R90. LLVM 18 and 23 exercised 145
functions with 128 input pairs each under QEMU, with and without the
table, against separately compiled Clang references. These include
literal endpoints, shifts, an intervening store, a shared narrow
value, a branch and an extension across a join. Generating tests from
the table measures coverage of the implementation.

Run `python3 benchmarks/meaning/partial.py build/mixed --mixed --seed 91 --trials 15`
with optional `--extra path/to/sqlite.bc`. Repeat for seed 92 (five
pairs here). Each batch has 256 functions with three observable
outputs. Counts include the entire emitted bodies. LLVM uses optimized
bitcode. The time column is the median paired R91/R90 CLI ratio.

| Seed and input | R90 instructions | R91 | LLVM | Compile ratio |
|---|---:|---:|---:|---:|
| 91 raw | 9,180 | 7,554 | 4,415 | 0.941 |
| 91 O2 | 8,276 | 7,268 | 4,415 | 1.019 |
| 92 raw | 9,255 | 7,629 | 4,342 | 1.029 |
| 92 O2 | 8,254 | 7,226 | 4,342 | 1.024 |

On seed 91 raw, llvm-mca modeled 928,568 → 766,668 cycles summed
over 256 straight-line bodies at 100 iterations on SiFive U74.
LLVM modeled 398,767. R91 still emits considerably more code.
These are model estimates. QEMU checks correctness only.

| RV64 input | R90 .text bytes | R91 .text bytes | ALU/trunc | Signed reads | Tests | Signed casts | Compile ratio |
|---|---:|---:|---:|---:|---:|---:|---:|
| SQLite | 1,817,616 | 1,697,000 | 5,050 | 543 | 860 | 11,583 | 0.988 |
| Zstd 28 modules | 1,236,436 | 1,215,520 | 1,947 | 32 | 1,088 | 727 | 1.003 |

The disabled SQLite object matched R90 byte for byte. Both ordinary
and stress SQLite executions matched the reference digest. Zstd
passed seven frames, cross-decoding and all three row widths.
The four counters record selections, including ties.

Each application used 15 alternating pairs pinned to one CPU with
other checks running. SQLite CLI medians were 932.5 → 908.6 ms.
For the Zstd bitcode batch pass all input/output pairs to one
`llvm-object` invocation per mode after one warm-up pair. Medians
were 324.8 → 287.0 ms. The median of paired ratios differs from
the ratio of medians under load. A separate five-run Zstd build
with `zstd.py --simd --cpus riscv64 --previous build/llvm-r90`
went from 388.2 to 404.5 ms. These measurements support roughly
flat compilation cost and a smaller footprint. Native RV64 runtime
remains unmeasured.

## R92 shared representations

The [transfer search](../../docs/LLVM.md#share-signed-representations-across-joins)
read Fiat definitions and costs. Before application runs the generated
header SHA-256 was
`a1aeca8d4371e2feef95fd1ebe655b80cbfe932342cc451095d9983ea3daad6c`.
It stayed unchanged. An existing x86 regression test caught a conflict
with memory predicates during the first evaluation. Four of eight
literal loads lost fusion. The initial x86 SQLite text grew by 336 bytes.
We added a veto for the emitter's existing fused comparisons and reran
the evaluation. The veto came from the compiler regression suite.
No opcode, price or threshold was selected using application results.

### Competing uses

The new counter assertion failed on R91. LLVM 18 and 23 ran 18
diamond functions on each target, with 256 input pairs, against
independent Clang references in both modes. Check the return value
and both memory words, including a store between a read and a join.
Each target widened 12 joins and restored 12 narrow unsigned values.
Addition and logical right shift stopped propagation through the join.
RV64 independently selected one additional producer downstream.
The object text totals for this targeted suite were unchanged at
2,490 bytes on x86-64 and 3,672 on AArch64. RV64 fell from 3,816 to
3,336. A successful transfer proof alone does not guarantee savings.

### Application measurements

Run `python3 benchmarks/meaning/demand.py build/demand --previous build/llvm-r91 modules/*.bc`
once per target and workload with a saved R91 executable. The script
alternates both modes after a warm-up pair and checks determinism.
For all six batches the disabled objects matched the saved compiler
byte for byte. Sizes are sums of ELF .text including padding.
The last column counts direct AArch64 signed reads, including simple
single-user loads outside the region planner.

| Input | R91 bytes | R92 bytes | Regions | Joins | Lifted ALU | Restores | A64 reads |
|---|---:|---:|---:|---:|---:|---:|---:|
| SQLite x86-64 | 1,359,955 | 1,359,731 | 88 | 0 | 2 | 1 | — |
| SQLite AArch64 | 1,563,672 | 1,556,984 | 545 | 0 | 4 | 2 | 1,024 |
| SQLite RV64 | 1,697,000 | 1,691,864 | 697 | 4 | 14 | 60 | — |
| Zstd x86-64 | 857,313 | 857,297 | 3 | 0 | 0 | 3 | — |
| Zstd AArch64 | 948,276 | 948,012 | 17 | 0 | 0 | 3 | 33 |
| Zstd RV64 | 1,215,520 | 1,215,336 | 23 | 0 | 1 | 5 | — |

SQLite 3.46.1 ordinary and stress runs matched the reference digest
on all targets. Zstd 1.5.7 passed seven frame and cross-decode cases
and the 16/32/64-byte row checks on each target. Only x86-64 ran
natively. On SQLite, 21 alternating triples after warm-up with ten
workloads per invocation gave median paired R92/R91 runtime 0.997
and R92/Clang 1.306. Clang used the same optimized bitcode with
`-O2 -Xclang -disable-llvm-passes`. Its text was 917,832 bytes.
The small changes provide no clear native speedup. The four actual
join selections across six batches limit the scope of this strategy.

### Compilation cost

The first 11 alternating pairs ran alongside compiler and application
checks. The AArch64 SQLite ratio reached 1.125. A repeat with nine
pairs also recorded process CPU time. Both runs pinned the CLI to
one logical CPU. The table gives median elapsed milliseconds in the
repeat and medians of paired ratios. Timings include parsing, input
verification and ELF output.

| Input | R91 ms | R92 ms | First wall ratio | Repeat wall ratio | Repeat CPU ratio |
|---|---:|---:|---:|---:|---:|
| SQLite x86-64 | 621.4 | 650.4 | 1.020 | 1.031 | 1.024 |
| SQLite AArch64 | 594.2 | 614.0 | 1.125 | 1.040 | 1.040 |
| SQLite RV64 | 622.2 | 658.6 | 1.016 | 1.058 | 1.058 |
| Zstd x86-64 | 471.7 | 479.1 | 0.993 | 1.033 | 1.027 |
| Zstd AArch64 | 292.6 | 295.8 | 0.987 | 1.039 | 1.030 |
| Zstd RV64 | 277.2 | 278.0 | 0.990 | 1.018 | 1.027 |

The extra scan and SSA work have a measurable cost. The next useful
experiment is to collect candidate roots during an existing traversal
and compare against this version on identical objects. Keep the
disabled path for applications that prioritize compilation latency.

## R93 two-input representations

The [proof protocol](../../docs/LLVM.md#prove-two-input-representations-across-loop-feedback)
takes no benchmark input. The frozen header SHA-256 was
`4e4a12f1d56fff9c7832242fe2c0b8efe84c5cb2decb5e2ef38d00bfddb79524`.
Of 243 combinations of operation, width and input representations,
192 preserve at least the low bits. Of those, 27 establish a completely
zero-extended result and 15 a sign-extended result. All three widths
produced the same permissions. After freezing, we added feedback
counting and deduplicated requests for the same R92 producer. The
original and final compilers emitted identical objects for all 87
application modules.

### Differential checks

R92 failed the new counter assertion. The LLVM 18 and 23 object suites
now exercise 12 loop functions plus the previous 18 diamonds on each
target, with 256 input pairs per function and separate Clang references.
The three modes are default, `--no-compat` and `--no-demand`.
The loops test wrapping arithmetic, an exact high half recovered by
masking, signed inputs and an invalid transfer through a logical right
shift. The latter must be rejected. x86-64 selected six cyclic phis
and the other two targets selected nine each. A separate AArch64
cast test now aliases two inputs instead of one output. The test
requires eight shared homes with the pass and seven in the control.

### Application coverage and code size

Use `python3 benchmarks/meaning/demand.py build/compat --compat modules/*.bc`
for each target and workload. The control keeps R92 selection and
the new collection order. Its text totals match R92. Each Zstd
batch contains 28 modules. Pairs count selected operations with
two variable operands, which can reference the same definition.
Feedback counts cyclic phis inside the selected graph. Counts are
static and may include multiple phis in one loop.

| Input | Control text | R93 text | Graphs | Pairs | Phis | Feedback | Low exits |
|---|---:|---:|---:|---:|---:|---:|---:|
| SQLite x86-64 | 1,359,731 | 1,359,267 | 24 | 30 | 60 | 28 | 20 |
| SQLite AArch64 | 1,556,984 | 1,555,640 | 107 | 161 | 82 | 30 | 68 |
| SQLite RV64 | 1,691,864 | 1,690,184 | 98 | 152 | 78 | 32 | 66 |
| Zstd x86-64 | 857,297 | 857,249 | 3 | 3 | 0 | 0 | 3 |
| Zstd AArch64 | 948,012 | 947,564 | 100 | 126 | 4 | 2 | 100 |
| Zstd RV64 | 1,215,336 | 1,214,272 | 75 | 101 | 4 | 2 | 75 |

None of the application graphs chose a signed exit. All six text
reductions were below 0.1%. The increase in coverage mainly shows
that normalization can be deferred. It does not establish a large
machine-code opportunity.

The SQLite ordinary and stress digests matched on all three targets.
Zstd passed seven frames, cross-decoding and three row widths on each.
Only x86-64 ran natively. For SQLite, 21 alternating triples after a
warm-up with ten workloads per invocation yielded median paired
runtime 1.014 times the disabled control and 1.322 times Clang on the
same optimized bitcode. Other work ran concurrently. There is no
clear native speedup.

### Speed against R91

Save the R91 compiler alongside its shared library. Run
`taskset -c 2 python3 benchmarks/meaning/demand.py build/times --pairs 9 --baseline build/llvm-r91 modules/*.bc`.
Each pair alternates the order of two fresh compiler processes after
warm-up, checking object determinism outside the timer. The first
run overlapped other checks. The repeat ran without other compiler
checks. Times include bitcode parsing, module verification and ELF
writing. The last three columns are median paired R93/R91 ratios.
Absolute times are medians from the repeat.

| Input | R91 ms | R93 ms | First wall | Repeat wall | Repeat CPU |
|---|---:|---:|---:|---:|---:|
| SQLite x86-64 | 678.78 | 641.57 | 0.958 | 0.934 | 0.934 |
| SQLite AArch64 | 609.71 | 626.52 | 0.990 | 1.048 | 1.034 |
| SQLite RV64 | 614.76 | 639.14 | 0.985 | 1.030 | 1.026 |
| Zstd x86-64 | 306.26 | 312.92 | 1.011 | 1.009 | 1.004 |
| Zstd AArch64 | 280.52 | 286.20 | 1.031 | 1.029 | 1.031 |
| Zstd RV64 | 282.96 | 299.22 | 1.047 | 1.081 | 1.077 |

The geometric mean of paired wall ratios was 1.003 in the first run
and 1.021 in the repeat. The latter CPU ratio was 1.017. R91 speed
remains an open target, especially for RV64 Zstd. The limited savings
and residual overhead suggest measuring the cost of rejected graphs
and SSA reconstruction separately before broadening the search.

## R94 direct representation selection

The [emission protocol](../../docs/LLVM.md#select-representations-during-machine-emission)
used no application input. Before evaluation the generated
`llvm_emit_reps.h` and `llvm_mixed.h` hashes were
`895bcb3c7fd90d06a4ac9136adf680d2541db413f269534418efe6aaf6bfc807`
and `526327b1bbfbd69dbb06f1bf421572e85fe60565e875e4fc4b12f7638b0d8b32`.
The solver found five AArch64 W forms. Rechecking RV64 recipes with
arbitrary input high bits yielded 27 full-result proofs and 27
low-result proofs. The latter require a separate consumer check.

### Validation and controls

The new counter test failed against R93. LLVM 18 and 23 ran the
49-function suite on all three targets with 256 input pairs each,
comparing returns and memory with Clang. It exercises both the new
default and the disabled path, the two previous SSA planners, and the
R91 control. The additional cases include competing store and shift
observers and a loop where two stores see only the low byte of a
value carried through a phi and XOR.

The R93 control (`--ssa-reps`) reproduced all 87 saved application
objects byte for byte. SQLite 3.46.1 ordinary and stress digests
matched on all targets. Zstd 1.5.7 passed seven frames, cross-decoding
and three row widths per target. Run `benchmarks/meaning/demand.py`
with `--baseline build/llvm-r93` for the saved SSA compiler or
`--emission` to disable only the new width choices. The latter
control retains the R92 direct signed read path on AArch64.

| Input | R93 bytes | Direct choices off | R94 bytes | vs R93 | W forms | Cleanups omitted | Shorter cleanups |
|---|---:|---:|---:|---:|---:|---:|---:|
| SQLite x86-64 | 1,359,267 | 1,359,955 | 1,356,723 | −0.19% | 0 | 856 | 0 |
| SQLite AArch64 | 1,555,640 | 1,561,336 | 1,526,120 | −1.90% | 5,653 | 3,191 | 0 |
| SQLite RV64 | 1,690,184 | 1,697,000 | 1,666,536 | −1.40% | 0 | 3,660 | 288 |
| Zstd x86-64 | 857,249 | 857,313 | 856,122 | −0.13% | 0 | 322 | 0 |
| Zstd AArch64 | 947,564 | 948,124 | 925,340 | −2.35% | 4,040 | 1,652 | 0 |
| Zstd RV64 | 1,214,272 | 1,215,520 | 1,197,160 | −1.41% | 0 | 2,282 | 7 |

Sizes are .text including padding. Counters describe static selection
sites. The low-join counter counts phi visits on successful walks,
which can revisit the same phi from different producers. It cannot
be compared directly with R93's cyclic definition count.

### Native execution

On x86-64 SQLite, 21 alternating triples of ten workloads after
warm-up gave median paired R94/R93 runtime 1.000 and R94/Clang
1.286 with the other checks idle. An earlier run during concurrent
checks gave 1.019 and 1.366. Clang used the same optimized bitcode
with `-O2 -Xclang -disable-llvm-passes`. The measurements show no
clear native runtime gain. AArch64 and RV64 used QEMU for correctness.

### Compile time against R91

Run `taskset -c 2 python3 benchmarks/meaning/demand.py build/times --pairs 9 --baseline build/llvm-r91 modules/*.bc`
on each batch. After warm-up, alternate order across nine pairs with
other compiler checks idle. Each invocation includes startup, bitcode
parsing, verification and ELF output. Check object determinism outside
the timer. Ratios are medians of paired ratios, which can differ
from ratios of the two elapsed medians.

| Input | R91 ms | R94 ms | Wall ratio | CPU ratio |
|---|---:|---:|---:|---:|
| SQLite x86-64 | 573.18 | 556.03 | 0.990 | 0.990 |
| SQLite AArch64 | 562.90 | 559.64 | 1.001 | 1.001 |
| SQLite RV64 | 562.60 | 576.87 | 1.017 | 1.017 |
| Zstd x86-64 | 325.77 | 314.48 | 1.010 | 1.012 |
| Zstd AArch64 | 264.76 | 261.58 | 1.006 | 1.012 |
| Zstd RV64 | 253.56 | 252.71 | 0.996 | 0.984 |

The geometric mean of the six wall ratios was 1.003, down from
1.021 in R93's separate repeat. This is close to R91 speed in this
environment. RV64 SQLite still took 1.7% longer in the paired comparison.

## R95 address and predicate fusion

Question for #150. Can a memory access absorb an address producer
and a downstream flag calculation at R91 compilation speed?
See [selection and proof boundaries](../../docs/LLVM.md#fuse-addresses-and-memory-predicates).

### Discovery and freeze

The offline search reads the x86-64 Fiat library and memory and scalar
supplements. It does not read application bitcode, profiles or Clang
output. We supplied the adjacent extension and comparison grammar,
reused the proved indexed field modes, and searched the full
predicate cross-product for each embedding. All 60 table entries
passed. The table is 60 bytes. Results for all three source widths
agreed. A signed relation after zero extension selected unsigned
flags. Both senses of the branch and the boolean consumer can use
the same condition with the emitter's usual inversion.

Before application runs, SHA-256 prefixes were `c83a09c060c5`
(generator), `e4bafe87f3a3` (header) and `a88af6405e0c` (emitter).
No application tuning followed. In `demand_check` the R94 binary
failed the new selection assertion. R95 matched Clang for 60
compositions and four refusals across 256 input pairs per function.
The refusals cover extension mismatch, immediate range and a store
between predicate and branch. Both LLVM 18 and 23 object suites passed.

For `demandFlags8zext8`, disassembly of the selected region gave

| R94 | R95 |
| --- | --- |
| `leaq (%rbp,%r8), %r8` | |
| `movzbl 1(%r8), %r8d` | |
| `cmpq $128, %r8` | `cmpb $-128, 1(%rbp,%rbx)` |
| `setl %al` | `setb %al` |

### Application checks

Use `python3 benchmarks/meaning/demand.py build/ablate --fusion modules/*.bc`.
Each disabled object matched the saved R94 compiler byte for byte.
Recompiling with both modes reproduced all 174 objects across three
targets. Sizes sum ELF .text including padding.

| x86-64 input | R94 bytes | R95 bytes | Nested fields | Extended predicates |
| --- | ---: | ---: | ---: | ---: |
| SQLite 3.46.1 | 1,356,723 | 1,356,131 | 156 | 0 |
| Zstd 1.5.7, 28 modules | 856,122 | 853,799 | 543 | 0 |

The extra address coverage saved 592 and 2,323 bytes respectively.
The flag search demonstrates composability on generated tests only.
AArch64 and RV64 serve as unchanged controls. SQLite regular and stress
outputs matched the reference on all three targets.
Zstd matched seven frames, cross-decoded payloads and 16/32/64-byte
rows per target. Only x86-64 ran natively.

### Speed

Repeat the R94 timing protocol with the saved R91 compiler. Times
include startup through object output. Medians of nine alternating
pairs after warm-up on CPU 2, other checks idle. Paired ratios use
individual runs and can differ from the ratio of elapsed medians.

| Batch | R91 ms | R95 ms | Wall ratio | CPU ratio |
| --- | ---: | ---: | ---: | ---: |
| x86-64 SQLite | 647.55 | 660.91 | 0.985 | 0.988 |
| x86-64 Zstd | 305.80 | 306.35 | 1.008 | 1.006 |
| AArch64 SQLite | 610.62 | 613.13 | 0.981 | 0.993 |
| AArch64 Zstd | 291.57 | 282.00 | 0.986 | 0.985 |
| RV64 SQLite | 640.64 | 665.17 | 1.010 | 1.015 |
| RV64 Zstd | 281.71 | 279.15 | 0.997 | 0.991 |

Geometric mean paired ratios were 0.994 wall and 0.996 CPU.
Compilation remains close to R91. Native SQLite on CPU 1 gave
1.003 times R94 and 1.293 times Clang on the same optimized bitcode
(21 alternating triples of ten workloads after warm-up, median paired
ratios). During concurrent checks the ratios were 0.991 and 1.514.
There is no clear runtime improvement. The open question is whether
more general producer-consumer graphs can avoid temporary registers
without adding another pass or moving reads across effects.

## R96 discovered address graphs

Question for #150. Can the search find the producer wiring itself,
including reconvergent expressions, and share a result between
nonadjacent address consumers? See [discovery and limits](../../docs/LLVM.md#discover-address-graphs).

### Independent discovery

The generator consumed Fiat meanings and costs without application
inputs. The bounds were one variable, one literal, six binary operations,
three producer slots and an indexed x86-64 address. Before application
runs the SHA-256 prefixes were `91cec99e1af6` for the generator,
`451f29b83e40` for the table and `482a9b1ec4fb` for the emitter.
Rechecking the hashes and regenerating the table reproduced the freeze.

Counting connected candidates after duplicate-vector pruning gave
4,490 graphs. Of those, 66 passed the seven probes and 64 survived
universal bitvector verification and the price check. Two rows used
one producer, seven used two and 55 used three. Rows include operand
orders and alternative numberings of independent nodes.

* One discovered graph adds `x & k` to `x | k`. Its final address
  uses scale one and displacement k. Neither child alone has that form.
* Two rejected rows put the same inputs to the last XOR in opposite
  orders. The probes predicted `x - k` for `x ^ (x - (x ^ k))`.
  At x = 2 and k = 1 the graph returns −3 and the prediction gives 1.
  This is why probe agreement never authorizes a rewrite.

### Controlled checks

The R95 executable failed the new selection assertion. The LLVM 18 and
23 object suites passed. The generated x86-64 tests compare against
Clang on 256 cases per function. They use two GEP strides, an intervening
store, a real byte read and rejection cases for escape and displacement
overflow. With the earlier grammar off, 65 matches covered 184 producer
nodes including all 64 table instances. The default compiler saw 45
matches covering 82 producers after earlier transformations. These
counts overlap with prior capabilities. On the complete demand test
module, enabling graphs reduced .text from 12,419 to 12,163 bytes.

### Application evaluation

Run `python3 benchmarks/meaning/demand.py build/ablate --graphs modules/*.bc`.
Disabling graphs reproduced R95 object bytes. Recompilation reproduced
all 174 objects across the two settings and three architectures.

| x86-64 batch | R95 bytes | R96 bytes | Shared matches | Producer nodes |
| --- | ---: | ---: | ---: | ---: |
| SQLite 3.46.1 | 1,356,131 | 1,356,131 | 2 | 2 |
| Zstd 1.5.7, 28 modules | 853,799 | 853,760 | 11 | 11 |

All 13 application matches used one producer with multiple consumers.
The deeper graphs contributed no measured application savings. The
39 bytes saved in Zstd are small. AArch64 and RV64 were controls.
SQLite regular and stress digests matched the reference. Zstd matched
seven frames, cross-decoded payloads and all three row widths per ISA.

### Speed

Same paired protocol as R95, nine alternating pairs after warm-up on
CPU 2 against the saved R91 compiler. Elapsed medians include startup,
parsing, verification and object output. Ratios are medians of paired
ratios. Determinism checks ran outside the timer.

| Batch | R91 ms | R96 ms | Wall ratio | CPU ratio |
| --- | ---: | ---: | ---: | ---: |
| x86-64 SQLite | 633.46 | 629.18 | 0.995 | 0.995 |
| x86-64 Zstd | 313.78 | 336.72 | 1.059 | 1.057 |
| AArch64 SQLite | 620.62 | 609.96 | 0.997 | 1.004 |
| AArch64 Zstd | 293.85 | 293.70 | 0.978 | 0.982 |
| RV64 SQLite | 674.56 | 658.14 | 0.987 | 0.992 |
| RV64 Zstd | 282.35 | 279.75 | 0.980 | 0.975 |

The geometric means were 0.999 wall and 1.000 CPU. The x86-64 Zstd
outlier prompted an eleven-pair repeat. Enabling graphs against
`--no-graphs` gave 0.991 wall and 0.997 CPU. Repeating against R91
gave 1.011 wall and 0.997 CPU. The initial slowdown did not reproduce.

Native x86-64 SQLite took 1.009 times R95 and 1.295 times Clang
on the same optimized bitcode, using the R95 protocol of 21 alternating
triples on CPU 1. No runtime improvement was established. A next
experiment could admit two independent parameter wires and measure
how many proofs still survive earlier simplifications.

## R97 shared parameter graphs

Question for #150. Can two live outputs share a computation even
when their immediate values and their producer operations differ?
See [proof and implementation boundaries](../../docs/LLVM.md#share-parameterized-results-across-consumers).

### Discovery before application testing

The generator reads the LLVM and x64 Fiat libraries. No application
IR, profiles or compiler output enter discovery. Six matched total
binary meanings supply the operation vocabulary and register costs.
Each input can be bare or transformed by one of six operations with
the literal on either side. Excluding two bare inputs gives 1,008
source configurations. The result search considers 936 recipes before
type, probe, latency and proof checks. It produced 75 projection rows,
including 44 that combine two independently symbolic parameters.
Four of the 75 reverse the literal operands. These are projection
rules, not 75 distinct pairs or guaranteed wins.

Frozen SHA-256 prefixes were `5b7a07cca6d7` for the generator,
`3f0c5e822c5f` for the generated header and `738bfed870d3` for the
emitter. Neither the rules nor the matcher changed during evaluation.

### Differential tests

The R96 compiler failed the new selection assertion. LLVM 18 and 23
object checks passed. Each row was instantiated with two different
sets of literals and a store between outputs. Three more functions
exercise a shared input, an escaping input, and a rejection when the
remaining work saving vanishes. Each function was checked on 256
inputs against Clang. For example, `demandFork0` stores
`(x + 11) + (y + 21)` and returns `(x + 11) + (y - 42)`.
The emitted x86-64 code adds the memory value to x once, uses LEA
with 32 for the store and reuses the sum with −31 for the return.

The default demand module rewrote 77 pairs, removing 166 IR
operations net. Its .text fell from 17,683 to 15,939 bytes (9.86%).
This is a constructed coverage test, including earlier rounds' cases.

### Held-out evaluation

Run `python3 benchmarks/meaning/demand.py build/ablate --observers modules/*.bc`
for the isolated comparison. Run
`python3 benchmarks/meaning/unoptimized.py --observers SQLITE ZLIB`
to compare x64 scalar profiles against Clang output.

Optimized SQLite 3.46.1 and Zstd 1.5.7 (28 modules) had zero
rewrites. SQLite and zlib also had zero at scalar O2, O0 and
after promoting O0 stack values. All twelve scalar executions
matched the Clang reference. Earlier optimization alone does not
explain the absence of matches.

To distinguish cost rejection from structural mismatch, a separate
diagnostic build counted entries before and after `Observer::bind`,
then compared each successful binding with all occupied window slots.
It did not participate in timings or rule discovery.

| x86-64 batch | Entered bind | Bound | Window pairs | Same ordered inputs |
| --- | ---: | ---: | ---: | ---: |
| SQLite | 885 | 45 | 2 | 0 |
| Zstd | 3,750 | 74 | 26 | 0 |

No pair reached the joint cost test. A more promising search would
allow a shared subset of the input wires and different private inputs.
Whether that pays for the extra live range remains open.

All 87 application objects matched R96 byte for byte across x86-64,
AArch64 and RV64. Running both ablation settings again reproduced
all 174 objects. SQLite regular and stress digests matched the
reference. Zstd matched seven frames, cross-decoded payloads and
16/32/64-byte row cases per ISA.

### Compilation and runtime

Nine alternating pairs after warm-up on CPU 2 with the R91 binary
and the same end-to-end protocol as R96. Ratios are medians of paired
ratios, which may differ from ratios of elapsed medians.

| Batch | R91 ms | R97 ms | Wall ratio | CPU ratio |
| --- | ---: | ---: | ---: | ---: |
| x86-64 SQLite | 543.76 | 556.65 | 0.996 | 0.997 |
| x86-64 Zstd | 274.55 | 272.37 | 0.987 | 0.975 |
| AArch64 SQLite | 528.34 | 534.28 | 1.004 | 1.016 |
| AArch64 Zstd | 259.52 | 256.41 | 0.994 | 0.996 |
| RV64 SQLite | 560.61 | 575.36 | 1.005 | 1.002 |
| RV64 Zstd | 251.06 | 253.33 | 1.011 | 1.022 |

Geometric means were 0.999 wall and 1.001 CPU. Native SQLite on
CPU 1 gave 0.983 times R96 and 1.293 times Clang on the same optimized
bitcode, median paired ratios across 21 alternating triples of ten
workloads. The R96 and R97 executables were identical, so their
difference is measurement noise.

## R98 joint block oracle

**Decision for #150. Keep the oracle offline.** The native threshold
was an oracle/R97 elapsed ratio of 0.90 or less across held-out blocks
in repeated trials. We measured 0.947, 0.956 and 0.953. The oracle
also took about 3% longer than Clang. This measures an achievable
improvement inside a restricted search. It leaves open how much more
a broader search could find.

### Freeze and inputs

See the [block contract, search limits and commands](../../docs/LLVM.md#joint-block-oracle).
Twelve generated cases passed symbolic and native comparisons before
application sampling. Negative tests reject a wrong address, a wider
read and incorrect arithmetic. The extractor also rejected a separate
test with a volatile read. SHA-256 prefixes at freeze were
`3e3c319ccfc4` (oracle), `cac00b4dded0` (extractor),
`33b5c5eaa448` (protocol) and `743785989bd6` (driver).
All four hashes held through evaluation. R97 commit `6899eb9` provided
the unchanged Fiat compiler. LLVM 23.1.8 Clang used `-O2 -fno-pic`
on exactly the same wrapper bitcode. Clang could run its middle end.

The inputs were the existing x86-64 SQLite 3.46.1 standalone scalar
module and 28 Zstd 1.5.7 modules in filename order. The SHA-256
prefixes of SQLite and concatenated Zstd bitcode were `b31b5ad61a75`
and `2246cab82e87`. The checked-in [SQLite](blocks-r98-sqlite.csv)
and [Zstd](blocks-r98-zstd.csv) tables include every sampled body,
its source module ordinal, function and zero-based block ordinal,
the selected program, solver attempt, search effort, static metrics
and three trials of nanoseconds per invocation. They suffice to
replay the proofs without the original bitcode.

### Coverage

Stratify by presence of a read and by length (2–3 or 4–9 nodes).
Within each stratum take the first twelve blocks in SHA-256 order
over the fixed seed 98, source identity and normalized body. Keep
duplicates, losses and ties. Zstd had only nine long arithmetic
blocks. Counts below charge the first rejection, so a block with
several unsupported features appears once.

| Disposition | SQLite | Zstd |
| --- | ---: | ---: |
| All blocks | 45,790 | 15,565 |
| Extra live outputs | 11,367 | 3,972 |
| Unsupported type | 10,533 | 2,799 |
| Unsupported read | 7,406 | 383 |
| Boundary or disconnected instructions | 5,987 | 2,853 |
| Unsupported opcode | 4,300 | 2,410 |
| Address or memory restriction | 1,714 | 1,860 |
| Unsupported exit | 519 | 317 |
| Constant, input, operand or pointer predicate | 515 | 32 |
| Domain or length | 313 | 435 |
| Eligible short / long arithmetic | 658 / 33 | 181 / 9 |
| Eligible short / long read | 2,135 / 310 | 219 / 95 |
| Sampled and proved | 48 | 45 |

The 3,640 eligible blocks represent 5.93% of 61,355. Sampling gives
each chosen block equal weight. These ratios cannot predict application
speedups. There were 70 distinct normalized bodies among 93 instances.
Keeping the last observation for each distinct body gives ratios
0.960, 0.962 and 0.963.

### Search and machine quality

The oracle expanded 12,567 alternatives (median 68, maximum 1,586)
and pruned 862 states at the beam bound in six blocks. All 93 first
choices and 93 greedy controls passed symbolic checks and replay.
No global optimality claims follow, including for blocks with no beam
pruning. Aggregate Fiat score fell from 1,222 greedy to 1,096 joint,
with estimated work falling from 517 to 454. These scores apply only
to the two enumerators. The table gives common metrics for all four
implementations. Bytes and instructions include the return and exclude
padding. The last column sums cycles per iteration from 100 repeats
of each disassembled body without its return, using llvm-mca's
Sapphire Rapids model. Repetition can introduce dependencies between
iterations that the native call harness does not have.

| Implementation | Bytes | Instructions | Modeled cycles |
| --- | ---: | ---: | ---: |
| Fiat R97 | 3,467 | 1,251 | 189.47 |
| Clang O2 | 1,202 | 443 | 165.82 |
| Greedy | 2,251 | 610 | 206.01 |
| Joint | 1,984 | 547 | 197.58 |

### Native measurements

Intel Xeon Platinum 8573C, Linux CPU 2. Check 256 input vectors per
block across all four implementations. Time 131,072 calls per batch
with a rotating call order, four warm-ups and sixteen measured batches.
Use each implementation's median time per block. Report the geometric
mean of per-block ratios. The timed loop includes argument reads,
indirect calls, return and accumulation with hot, fixed memory.
The ABI wrappers can magnify prologue savings and dilute body savings.
As a noise check, four renamed copies of each oracle object gave
aggregate ratios between 0.989 and 1.013 across modes and trials.

| Joint time divided by | Trial 1 | Trial 2 | Trial 3 |
| --- | ---: | ---: | ---: |
| R97, all | 0.947 | 0.956 | 0.953 |
| R97, SQLite | 0.940 | 0.957 | 0.958 |
| R97, Zstd | 0.955 | 0.954 | 0.947 |
| R97, arithmetic | 0.928 | 0.929 | 0.924 |
| R97, reads | 0.966 | 0.981 | 0.980 |
| Greedy, all | 0.973 | 0.978 | 0.982 |
| Clang, all | 1.033 | 1.032 | 1.032 |

The oracle tied or lost to R97 on 31, 34 and 33 blocks respectively.
The greedy control uses the same caller-saved pool, so the 1.9–2.7%
increment over greedy is a better indication of the value of searching
multiple plans than the full comparison against R97. It does not
isolate allocation from scheduling or folding.

### Production speed and R99

The oracle is outside the production compiler. Repeating the R96
nine-pair protocol against R91 gave wall ratios of 0.995 and 1.017
(x86-64 SQLite and Zstd), 0.992 and 1.002 (AArch64), 0.972 and 0.985
(RV64). The geometric means were 0.994 wall and 0.999 CPU.

For R99, measure regions with several live outputs at their original
control-flow boundaries. Extra outputs alone excluded 15,339 blocks.
Keep physical register assignments fixed at entry and exit, and
compare candidate substitutions in the calling program. This would
test whether avoiding copies across joins pays off once wrapper
saves, restores and synthetic calls are gone. The current experiment
does not justify a production joint selector or show that R97 is at
its optimization ceiling.

## R99 connected loop joins

### Question and controls

Can changing the register assignment of several connected phi results
together save 10% of native program time while staying within 5% of
R91 compilation time? R98 timed isolated blocks. R99 changes their
surrounding joins in place, leaving instruction selection fixed. The
[search](../../docs/LLVM.md#connected-loop-joins) uses the x64 transfer
work from Fiat meanings and costs. No application, profile or Clang
output supplied candidates or search parameters.

Single-latch diamonds alone produced no improvements during development.
Adding two-latch loops exposed a problem with the eight-value limit.
Preheader definitions could take all remaining positions before a
latch update got a chance. Admitting loop members first gave 188
searches, 160 involving feedback, and two cheaper backedges. The tests
compare both stored words and the return against Clang over 128
functions and 256 inputs per function, with the pass off and on.
The LLVM 18 and 23 object suites passed. R98 rejects the new flag.
The shared test driver needed a scope fix during validation.
The compiler source stayed frozen before and throughout application
evaluation (SHA-256 `3f46790dceafa978000b03e77adf5ea1c2283ecdd20c3dab271fe9c8208bf435`).

### Native x86-64

| Workload | Searches | Touch feedback | Accepted | Lower backedge work | Fewer unequal pairs | R98 → R99 text bytes |
|---|---:|---:|---:|---:|---:|---:|
| SQLite 3.46.1 | 1,561 | 1,297 | 489 | 4 | 880 | 1,356,131 → 1,353,155 |
| Zstandard 1.5.7 | 1,715 | 1,332 | 319 | 2 | 430 | 853,760 → 852,410 |

Counts are local decisions. Joins can overlap. The backedge column
counts accepted changes that strictly reduced estimated feedback work.
Counting register-only `movq` in the actual objects with
`llvm-objdump -d --no-show-raw-insn` gave 51,662 → 51,081 for SQLite
and 46,182 → 45,827 for Zstd. The corresponding `xchgq` counts fell
from 219 to 107 and 160 to 143. These are static counts.

We statically linked the same optimized bitcode with three backends.
Clang 23 used `-O2 -Xclang -disable-llvm-passes` to avoid rerunning the
mid-end. Each trial took 21 paired samples after warmup, reversing
execution order each round on CPU 1. SQLite runs ten fresh database
workloads per process and compares all output. Zstd compresses 24
copies of a seeded 65,535-byte string and decodes the frame through
a reader linked to the same library. Every frame and decoded byte
must match. Timings include processes, file and pipe traffic. The
Zstd results describe this one round trip and can hide codec changes.

| Trial | SQLite vs R98 | SQLite vs Clang | Zstd vs R98 | Zstd vs Clang |
|---|---:|---:|---:|---:|
| Initial | 1.004 | 1.272 | 0.970 | 0.997 |
| Repeat 1 | 1.013 | 1.399 | 1.017 | 1.014 |
| Repeat 2 | 1.013 | 1.295 | 0.997 | 0.986 |

Each entry is the median paired elapsed-time ratio with R99 enabled
in the numerator. Repeat 2's R98, R99 and Clang medians were
90.29, 88.72 and 68.52 ms per ten SQLite workloads and 6.88, 6.86
and 6.90 ms per Zstd round trip. VM contention varied between runs,
including concurrent verification. The median of ratios can differ
from the ratio of medians.

After verification finished, a fourth trial gave paired ratios of
0.982 and 1.294 for SQLite, 1.018 and 1.012 for Zstd (R98 and
Clang respectively). Medians in milliseconds were 89.12, 87.17,
67.47 and 6.81, 6.91, 6.83 in the same backend order as above.

### Compilation

Median paired wall time relative to R91, nine pairs per batch on CPU 2.

| Target | Default SQLite | Default Zstd | Enabled SQLite | Enabled Zstd |
|---|---:|---:|---:|---:|
| x86-64 | 0.995 | 0.994 | 1.065 | 1.067 |
| AArch64 | 0.950 | 0.982 | 0.999 | 1.033 |
| RV64 | 0.973 | 0.982 | 1.000 | 0.956 |

The six-batch geometric means were 0.979 wall and 0.980 CPU by
default, 1.019 wall and 1.017 CPU enabled. The latter aggregate
includes four batches where the search does nothing. Default objects
matched R98 byte for byte across all 87 modules. The two non-x86
targets also matched with the flag. Variation on those controls
illustrates the noise in small differences.

Repeating the enabled x86-64 batches after verification gave 1.012
and 1.046 (SQLite 574.65 ms, Zstd 295.74 ms). The initial measurements
missed the 5% budget on both. Neither workload met the 10% native
speedup gate. Keep the pass opt-in. The small number of cheaper
backedges suggests measuring a different question next. How much
of the executed loop dependence chain can change if the search can
replace computations inside the loop as well as assign registers?

### Reproduce

Use saved compilers from `7610404` (R98) and `3cdbb6e` (R91), the
same SQLite bitcode as R97, and the 28 scalar Zstd modules from
`zstd.py`. Set `src` to the directory containing `sqlite/sqlite3.h`
and `zstd/lib`. Use a fresh output directory. Keep the Zstd modules
in filename order because the linker indexes the resulting objects by
position. Use the same Clang 23 environment for each run.

```sh
export LC_ALL=C
out=build/r99
taskset -c 2 python3 benchmarks/meaning/demand.py "$out/control-x86_64-sqlite" \
  "$sqlite_bc" --baseline build/llvm-r98 --cfg --pairs 1
taskset -c 2 python3 benchmarks/meaning/demand.py "$out/control-x86_64-zstd" \
  "$zstd_bc"/*.bc --baseline build/llvm-r98 --cfg --pairs 1
taskset -c 1 python3 benchmarks/meaning/cfg_runtime.py \
  "$out" "$src" "$sqlite_bc" "$zstd_bc"
```

Add `--reuse` to the last command for another trial without relinking.
For speed comparisons, use separate output directories, point the two
batch commands at each target's modules, switch to `--baseline build/llvm-r91 --pairs 9`
and run once with `--cfg` and once without. The harness alternates
the order, drops one warmup pair, and checks object determinism.

## R100 inductive loop transitions

R99 changed registers and left computations fixed. The [R100
pass](../../docs/LLVM.md#carry-a-loop-result) tests whether a computed
quantity can replace one or two loop states. The search space is a
design choice. Neither application supplied a recurrence, instruction
sequence, profile, literal or ranking. The generator starts from six
total LLVM binary operations with x64 matches, including multiply.
It enumerates wiring within the chosen grammar and retains one proved
transition per matching source. Z3 accepted 25 rows, including 12 for
two changing inputs. The base case uses the source expression directly.
The proof checks the induction step over arbitrary 64-bit inputs.

We froze the generator, table and compiler before the application run.
The SHA-256 of `tools/llvm_carry.h` was
`8821f50e59c043ae6cf7dece8c383f11972883a613adffa1c5126c4850d43310`.
R99 rejected the new flag. On LLVM 18 and 23 the object tests ran 62
generated functions on 256 inputs each, comparing two stored words and
the return value against Clang. The matcher changed 37 loops. Twelve
kept a second live state. Another 25 exposed an intermediate update
and had to be refused.

### Coverage and timing

All 87 application objects matched R99 byte for byte. No loop in these
SQLite and Zstd batches met all the guards. A timing difference between
identical objects measures noise. The native harness nevertheless ran
the linked programs and checked their complete outputs.

Using R99's nine-pair compilation protocol with `--carry` and the R91
compiler gave the following elapsed-time ratios. AArch64 and RV64 are
controls. The geometric means were 0.991 wall and 0.995 CPU.

| Target | SQLite | Zstd |
|---|---:|---:|
| x86-64 | 1.005 | 0.943 |
| AArch64 | 0.977 | 0.976 |
| RV64 | 1.022 | 1.026 |

The synthetic driver calls all 62 functions 16,384 times each,
including the refusals, and compares the final checksum. It includes
short loops of one to sixteen iterations, function calls and setup.
Object text grew from 5,222 to 5,784 bytes. Clang emitted 5,044 bytes.
The cost filter omits setup and the allocator can introduce copies.

Each trial reversed the order on successive rounds and took the
median of 21 paired elapsed-time ratios after warmup. The first
trial overlapped other checks. The last two ran after verification.

| Synthetic trial | R100 / R99 | R100 / Clang 23 |
|---|---:|---:|
| 1 | 1.047 | 1.373 |
| 2 | 1.035 | 1.379 |
| 3 | 1.011 | 1.355 |

In the application repeat after verification, R100 took 98.89 ms
per ten SQLite workloads and 7.45 ms per Zstd round trip. Paired
ratios against R99 were 0.991 and 1.006. Against Clang they were
1.280 and 0.973. These use the same optimized bitcode with LLVM
mid-end passes disabled during Clang emission. Neither workload
met the 10% gain threshold. Keep the experiment opt-in.

Run `taskset -c 1 python3 benchmarks/meaning/carry_runtime.py build/carry build/llvm-r99`
with a saved compiler from `1c4efff`. For applications follow the
[R99 protocol](#r99-connected-loop-joins) in a fresh directory,
substituting `--carry` for `--cfg` and R99 for R98. Keep R91 as the
compilation speed baseline.

## R100 fourth target

The [leaf compiler](../../docs/LLVM.md#generate-a-register-only-leaf-backend)
had no eBPF selection table to start from. Fiat already had encodings
and an independent VM. We supplied ten RFC 9669 register meanings
with one-slot costs. The build supplies the volatile ABI and exit.
The generator found nine LLVM operations and a copy by comparing
symbolic effects. It bound each form to all 36 ordered register pairs.
Every selected target had one candidate at its cost, so this tests
semantic identification and emission. It cannot establish how well
the ranking handles competing instructions.

`make llvm-leaf-check` compared 9,216 VM results against native Clang
and ran 1,024 more comparisons on C-generated bitcode. Both LLVM 18
and 23 passed. Constants, division and an overfull live set exercised
the refusal path. The five language ports agreed with the reference
on all ten meanings (120 executions and 200 SMT checks).

For the C function below, Fiat used five slots (40 bytes) and LLVM
23 used six (48 bytes) from the same bitcode. Fiat copied one input
to the result register and reused the other after its last read.
One small function says little about larger programs. This test
covers raw bytecode in the project VM, without a kernel or JIT.

```c
unsigned long long mix(unsigned long long x, unsigned long long y) {
    return (x ^ y) * (x - y);
}
```

```sh
make llvm-leaf-check
clang -target bpfel -O2 -emit-llvm -c mix.c -o build/mix.bc
build/llvm-leaf build/mix.bc > build/mix.bin
llc -O2 -filetype=obj build/mix.bc -o build/mix.o
wc -c build/mix.bin
llvm-size build/mix.o
```

## R101 one generator for eBPF and RV64

Can the R100 selector learn control flow and memory, and can we
retarget it without a second selection implementation? The same
Python generator and C++ compiler produced both binaries. The target
inputs are the libraries and the [ABI settings](../../docs/LLVM.md#generated-memory-and-branch-forms).
The search has explicit operand templates, including a tied destination
for three-address instructions. It uses no application-derived weights.
The compiler still supplies liveness, path splitting and the shape of
a terminal return. These results cover a subset of both ISAs.

| Generated result | eBPF | RV64IM |
|---|---:|---:|
| Binary LLVM operations | 9 | 9 |
| Direct arithmetic immediate forms | 6 | 4 |
| Integer branch predicates | 8 | 10 |
| Aligned load and store forms | 2 | 2 |
| Return x + 7 with separate literal, bytes | 32 | 12 |
| Return x + 7 with direct immediate, bytes | 24 | 8 |
| Conditional store, bytes | 72 | 40 |
| LLVM 23 conditional store, .text bytes | 72 | 36 |
| Median ns per conditional store lowered | 611 | 620 |

The R100 compiler refused the literal test. An intermediate version
that always loaded literals supplied the separate-literal control.
During generation an RV64 immediate shift failed for −16. Direct
immediates now require a total source operation. Defined shifts still
have their register implementation. The finite tables cover 48 literal
values, 36 ordered register pairs and 15 forward branch distances.

The C case in `benchmarks/meaning/leaf.c` reads a word and compares
it with an argument. Equality leaves the word unchanged. The other
path stores a product and returns a sum. Clang emitted a shared return
phi, so limiting the experiment to two explicit return instructions
would have missed this case. The sizes above use target-specific
bitcode from the commands in the linked documentation. Compare the
same inputs with `llc -O2 -filetype=obj` and `llvm-size -A`. Raw
byte counts exclude object metadata. One function cannot establish
general code quality.

Timing used seven CPU-pinned invocations of `--bench` per target
on the x86-64 host with Clang 23. Each repeated selection, allocation,
emission and a byte identity check 100,000 times. Ranges were 597–643
and 605–703 ns respectively. This excludes process startup, bitcode
parsing, module verification, initial output allocation, file I/O
and offline table generation. It measures compilation, not target
execution time.

LLVM 18 and 23 each passed `make llvm-leaf-check`'s test cases.
Eight shared comparisons exercised 8,192 inputs per target against
Clang, checking both the return and final memory. The C case added
1,024 inputs per target. RV64 ran under QEMU. eBPF used the project
VM and a bounded eight-byte frame. Refusal cases include volatile
and underaligned loads, out-of-range literals and a jump beyond the
table. The earlier eBPF arithmetic and C checks still passed.
All five ports agreed with the reference for the 26 eBPF meanings
(312 executions and 520 SMT checks).

## R102 register constraints and encoding fields

R101 forced a destructive destination on both targets. R102 asks
whether the old destination is an input and whether a result can
use a dying register. It derives the answer from the candidate's
bound meaning, then enumerates placements using the instruction and
copy costs. The [generator](../../docs/LLVM.md#discover-register-constraints-and-encoding-fields)
uses the same search on both libraries. The ABI, operand templates
and bounds are unchanged. Application measurements supplied no rules.

| Measurement | eBPF | RV64IM |
|---|---:|---:|
| Binary forms requiring the old destination | 9 of 9 | 0 of 9 |
| Direct immediate forms requiring it | 6 of 6 | 0 of 4 |
| Bindings checked against Fiat | 6,768 | 14,652 |
| Encodings shared with R101 | 6,768 | 7,272 |
| Generated header bytes, R101 → R102 | 177,593 → 7,608 | 145,055 → 8,657 |
| Compiler executable bytes, R101 → R102 | 103,040 → 51,368 | 74,368 → 51,368 |

The extra 7,380 RV64 bindings let the destination differ from the
first input. We compared the compiled encoders with the R101 arrays
on all 14,040 shared bindings. Every byte matched. The first attempt
at fitting one shift per operand failed on RV64 branch displacements.
Grouping bits by shift recovered the split field. The tests also
reject a missing tuple and a grid with a single inconsistent word.

A regression case gives RV64 six live inputs. The first subtraction
must preserve its left input and can consume the right. R101 refused
the function. R102 placed the result in the right register, emitted
32 bytes and matched 1,024 executions under QEMU. The tests also
exercise every input liveness mask across nine operations with 256
inputs each, adding 9,216 results per ISA. LLVM 18 and 23 passed the
expanded suite. These tests use the project VM for eBPF.

### Compilation time

Save the two R101 binaries from `4e40754` in a separate directory.
Run `make llvm-leaf-check`, then
`taskset -c 1 python3 benchmarks/meaning/leaf_compare.py path/to/r101`.
Each trial alternates 11 pairs after warmup on the R101 C conditional
store, using target-specific Clang 23 bitcode. Each sample measures
100,000 iterations from verified IR through checked bytes. This
excludes parsing, module verification and offline generation.

| Trial | eBPF ns, R101 → R102 | Paired ratio | RV64 ns, R101 → R102 | Paired ratio |
|---|---:|---:|---:|---:|
| 1 | 596 → 570 | 0.974 | 616 → 566 | 0.919 |
| 2 | 590 → 585 | 1.020 | 613 → 575 | 0.945 |
| 3 | 596 → 572 | 0.934 | 618 → 563 | 0.921 |

Each ratio is the median of paired times. The eBPF result varied
around parity. RV64 lowered this example faster in all three trials.
Output remained 72 and 40 bytes respectively. This measures compiler
time on one leaf. It says nothing about application runtime. Offline
generation still visits the full grid, including additional RV64
destinations, so smaller generated code does not imply faster builds.

## R103 leaf immediate ranges

R102 tried 48 constants per form. R103 reads the [guard, meaning
and field](../../docs/LLVM.md#derive-leaf-immediate-ranges) before
running any workload. The ABI still supplies the register pool, result,
argument order and return statement. No target-specific operand
spelling or zero-register option remains in the generator invocation.

| Measure | eBPF | RV64IM |
|---|---:|---:|
| Signed immediate width | 32 | 12 |
| Values per literal or direct form | 4,294,967,296 | 4,096 |
| Direct forms plus literal | 6 + 1 | 4 + 1 |
| Total bindings replayed, including register and branch forms | 6,264 | 9,852 |
| Complete leaves matching Fiat assembly | 49 | 35 |
| Out-of-range leaves rejected without bytes | 14 | 10 |

The generator uses bit probes and sign boundaries for immediate
fields. It still tries every register tuple and supported branch
distance. The generated encoder expressions and placement plans
matched R102 exactly. Only the bounds declarations changed.
The test mutates the helper guard, packed mask and forwarded
argument separately. All three mutations stopped range discovery.
The saved R102 eBPF compiler rejected the new minimum literal.

Run `make llvm-leaf-check` with LLVM tools on PATH. Save both R102
binaries in one directory before rebuilding. Run
`taskset -c 1 python3 benchmarks/meaning/leaf_compare.py path/to/r102`
three times. Each trial alternates 11 pairs after warmup. One sample
lowers the C conditional store 100,000 times from verified IR to
checked bytes. This excludes generation, parsing and verification.

| Trial | eBPF ns, R102 → R103 | Paired ratio | RV64 ns, R102 → R103 | Paired ratio |
|---|---:|---:|---:|---:|
| 1 | 606 → 610 | 0.992 | 600 → 622 | 1.019 |
| 2 | 588 → 578 | 0.988 | 600 → 601 | 0.970 |
| 3 | 597 → 577 | 1.002 | 604 → 625 | 1.021 |

The paired ratios are medians of individual R103/R102 pairs.
Both targets stayed within 3% on this example and emitted the same
72 and 40 bytes. Timings used LLVM 23. The execution and byte
comparison suite passed with LLVM 18 and 23. We measured no
application runtime in this round.

## R104 wide constants

R103 rejected both targets on a return of `0x123456789abcdef0`.
R104 searches a [bounded inverse grammar](../../docs/LLVM.md#construct-wide-constants)
using only the libraries, costs and leaf ABI. No benchmark constants
enter the search. The grammar supplies signed low fields, three
possible inverse operators and arithmetic right shifts. It also
recognizes a two-slot literal split into low and high halves.
The generator chooses the forms and parameters.

- eBPF found a shift by 32 followed by addition. The worst case costs
  three slots including the initial move. The generator selected
  `lddw` at two slots after checking 402 bindings against Fiat.
- RV64 found a shift by 12 followed by XOR. A negative low digit
  flips high bits, so the inverse XORs the sign-extended digit out
  before shifting. Five reductions suffice. The worst case takes
  one seed and five pairs, with no scratch register.

The following measurements include the return instruction. Timings
are medians of 11 pinned invocations of `--bench`, each lowering the
same verified function 100,000 times and checking the bytes.

| Return of 0x123456789abcdef0 | R104 bytes | LLVM 23 bytes without pool | R104 ns |
|---|---:|---:|---:|
| eBPF | 24 | 24 | 36 |
| RV64IM | 48 | 36 | 49 |

The eBPF bytes matched exactly. LLVM used a wider initial field
and three different shift counts on RV64. With constant pools enabled
it used 12 bytes of text plus a separate 8-byte literal and relocations.
The leaf compiler emits a self-contained sequence.

```sh
echo 'define i64 @f(){ret i64 1311768467463790320}' | llvm-as -o wide.bc
taskset -c 1 build/llvm-leaf --bench wide.bc > bpf.bin
taskset -c 1 build/llvm-leaf-rv64 --bench wide.bc > rv.bin
llc -O2 -mtriple=bpfel -filetype=obj wide.bc -o bpf.o
llc -O2 -mtriple=riscv64 -mattr=+m -riscv-disable-using-constant-pool-for-large-ints -filetype=obj wide.bc -o rv.o
llvm-objdump -d bpf.o rv.o
```

For the R101 conditional store, save the R103 binaries and run
`taskset -c 1 python3 benchmarks/meaning/leaf_compare.py path/to/r103`.
Each trial alternates 11 pairs after warmup. Ratios are medians of
paired times.

| Trial | eBPF ns, R103 → R104 | Ratio | RV64 ns, R103 → R104 | Ratio |
|---|---:|---:|---:|---:|
| 1 | 575 → 561 | 0.981 | 593 → 604 | 1.009 |
| 2 | 563 → 541 | 0.966 | 597 → 620 | 1.025 |
| 3 | 565 → 546 | 0.955 | 574 → 603 | 1.039 |

The conditional store stayed at 72 and 40 bytes. RV64 took 0.9–3.9%
longer in these trials. Neither timing includes parsing or module
verification. We did not measure application runtime.

`make llvm-leaf-check` passed with LLVM 18 and 23. The 65 new leaves
per target cover 32 constants as returns and addends, plus a branch
over a wide return. The project VM ran eBPF and QEMU ran RV64.
All five ports agreed with the reference on 28 eBPF meanings,
336 executions and 560 SMT checks.

## R105 variable shifts and wider seeds

R104 took 48 bytes to return `0x123456789abcdef0` on RV64IM.
R105 takes 36 bytes, matching LLVM 23 with constant pools disabled.
The [generator](../../docs/LLVM.md#use-wider-seeds-and-variable-shifts)
found a 32-bit starting value and shifts of 14, 12 and 13 bits for
this example. LLVM used addition. Fiat used XOR and different digits.

The generator uses the ISA libraries and leaf ABI. The search grammar
specifies a sign-extended upper field and a greedy trailing-zero
shift. The library supplies the candidate forms, field width, guard,
encodings and costs. Generation checked 132 seed bindings and all
312 combinations of the six registers and shifts 12 through 63.
Tests altered the guard and field shift separately. Both mutations
prevented recognition.

Save the R104 binaries before rebuilding, then run from the root
with LLVM 23 tools, Python Z3 and QEMU on PATH.

```sh
make llvm-leaf-check
python3 benchmarks/meaning/leaf_constants.py path/to/r104
taskset -c 1 python3 benchmarks/meaning/leaf_compare.py path/to/r104
```

The corpus uses random seed 105, each single bit and offsets around
signed powers of two. The counts include returns and exclude alignment
between functions. All 384 new functions ran correctly under QEMU.
The LLVM column uses `llc -O2` with the M extension and constant pools
disabled so each function contains its own constant.

| RV64IM group | Functions | R104 bytes | R105 bytes | LLVM bytes | Equal to LLVM | Larger |
|---|---:|---:|---:|---:|---:|---:|
| Dense | 256 | 12,176 | 9,080 | 8,932 | 219 | 37 |
| Single bit | 64 | 1,112 | 648 | 648 | 64 | 0 |
| Signed edges | 64 | 1,320 | 840 | 816 | 58 | 6 |
| Total | 384 | 14,608 | 10,568 | 10,396 | 341 | 43 |

R105 cut 27.7% from R104. The remaining 172 bytes above LLVM
amount to one extra instruction in each of 43 functions. No function
beat LLVM on size.

The R104 literal timing procedure gave 46 ns on RV64 and 34 ns
on eBPF. The R101 conditional store still used 40 and 72 bytes
respectively. Three trials of 11 alternating pairs gave the following
medians. Each ratio is the median of the paired ratios.

| Trial | eBPF ns, R104 → R105 | Ratio | RV64 ns, R104 → R105 | Ratio |
|---|---:|---:|---:|---:|
| 1 | 547 → 522 | 0.980 | 589 → 581 | 1.002 |
| 2 | 539 → 531 | 1.039 | 576 → 570 | 0.990 |
| 3 | 525 → 547 | 1.011 | 572 → 570 | 1.004 |

These are verified-IR lowering times. Parsing, verification, offline
discovery and application runtime are outside the measurement.
The leaf execution suite passed on LLVM 18 and 23.

## R106 inverse discovery

R105 knew three inverse expressions and always extracted a signed
low digit. R106 [solves for both inputs](../../docs/LLVM.md#infer-inverse-circuits-from-forward-meanings)
from the forward effects. It fits circuits from 65 SMT models, checks
all inputs symbolically and proves a bound on the number of iterations.
The generator was frozen before measuring the R105 corpus. Its SHA-256
was `17c602b8b7c34188fd0e1c797355d6594ea0c5dd01080605cc776ba36223bf86`.

| Target | Prefixes visited | Pairs sent to inversion | Proved productions |
|---|---:|---:|---:|
| eBPF | 448 | 4 | 2 |
| RV64 | 960 | 3 | 2 |

Both libraries yielded a shift followed by XOR and a shift followed
by addition. The initial bit-affine fit failed on carries. Applying
the register subtraction meaning before the fitted circuit gave
a valid predecessor for addition. At equal target cost the shorter
host expression won. RV64 used XOR. On eBPF the two-slot literal
still cost less than either expansion.

### Checks beyond the two selected recipes

- With only shifts by five and six available, the generator composed
  two shifts by six. Adding an expensive shift by twelve exposed a
  deduplication bug. Retaining the cheapest equivalent prefix fixed it.
- Rotating the forward transfer by seven and 58 bits tested contiguous
  and wrapped fields. The solver recovered both immediate mappings.
- A transfer changed only at digit three agreed with all 65 probes.
  The universal check rejected the fitted inverse.
- In a separate restricted RV64 run, the only prefix atom was a shift
  by six and the only ending was addition. The generator could use
  register addition and subtraction in the inverse. Replacing the
  generated wide routine with that result passed all 384 QEMU cases.
  It used 20,860 bytes. This restriction tests the generic circuit
  emitter and is absent from the normal build.

Run `make llvm-leaf-check` for the inverse and execution tests. Save
the R105 binaries and follow the [R105 comparison](#r105-variable-shifts-and-wider-seeds)
with that directory as the baseline.

### Results

The LLVM 23 compiler executables matched the saved R105 binaries
byte for byte on both targets. All 384 RV64 functions passed under
QEMU. They still used 10,568 bytes against 10,396 for pool-free LLVM,
with 341 ties and 43 larger functions. The execution suites passed
with LLVM 18 and 23.

| Conditional store trial | eBPF ns, R105 → R106 | Paired ratio | RV64 ns, R105 → R106 | Paired ratio |
|---|---:|---:|---:|---:|
| 1 | 518 → 520 | 1.018 | 586 → 557 | 0.960 |
| 2 | 524 → 529 | 1.004 | 572 → 578 | 0.986 |
| 3 | 552 → 535 | 0.963 | 564 → 566 | 1.007 |

Each trial alternates 11 pairs after warmup. The R104 wide literal
took 34 ns on eBPF and 46 ns on RV64. Timings cover verified IR
through checked bytes. The identical binaries make this a measure
of timing noise. Discovery runs offline. There was no application
runtime measurement or code-size improvement this round.

## R107 operand partitions and prefix depth

R106 always assigned the entire immediate width to one operand
and the remaining low bits to a signed parent. R107 [infers the
partition](../../docs/LLVM.md#discover-operand-partitions-and-prefix-depth)
from each prefix's dependencies. The generator was frozen before
running the restricted libraries and measuring the corpus.
Its SHA-256 was
`b5f05ec9d2b1f760d2704ee24da5590bb2a5168b77c787710cd730379aa686c7`.

| Target | Prefixes visited | Layout and ending pairs tried | Proved R106 | Proved R107 |
|---|---:|---:|---:|---:|
| eBPF | 448 | 8 | 2 | 3 |
| RV64 | 960 | 18 | 2 | 12 |

These counts distinguish representations of the same instruction
sequence. On RV64 three proofs used 52 parent bits and a signed
12-bit digit. Nine used 53 parent bits and an 11-bit digit. A
zero-filled digit made OR a valid ending. The full-width XOR
construction still won the tie break. eBPF kept its two-slot load.

### Restricted libraries

In separate experiments we kept the RV64 literal, direct forms
and register add, subtract and XOR meanings. We restricted prefix
atoms to a single bound `slli` and regenerated the wide routine.
The tests set no operand partition or prefix length. Both restricted
emitters passed all 384 return values under QEMU.

| Available shift | Prefix length | Parent | Digit | Ending | Maximum reductions | Corpus bytes |
|---|---:|---|---|---|---:|---:|
| 2 | 6 | signed 52 | signed 12 | XOR | 5 | 45,868 |
| 3 | 3 | unsigned 55 | unsigned 9 | add | 6 | 33,724 |

The restrictions exercise discovery and generic circuit emission.
The unrestricted compiler uses neither restricted sequence.
`make llvm-leaf-check` covers the variable depths, an interior
hole in a synthetic parent's bit mask, and rejection when a prefix
loses more bits than the available immediate can supply.

### Normal build

Both LLVM 23 compiler executables matched R106 byte for byte.
The [R105 comparison](#r105-variable-shifts-and-wider-seeds)
with the saved R106 binaries again gave 10,568 RV64 bytes against
10,396 for pool-free LLVM. All 384 functions executed correctly,
with 341 size ties and 43 larger functions. The standard execution
and discovery checks passed with LLVM 18 and 23.

| Conditional store trial | eBPF ns, R106 → R107 | Paired ratio | RV64 ns, R106 → R107 | Paired ratio |
|---|---:|---:|---:|---:|
| 1 | 522 → 537 | 1.043 | 566 → 563 | 0.993 |
| 2 | 530 → 535 | 1.022 | 563 → 562 | 1.020 |
| 3 | 539 → 528 | 0.963 | 560 → 565 | 1.005 |

Each trial alternated 11 pairs after warmup. The R104 wide literal
took 33 ns on eBPF and 46 ns on RV64. These measurements cover
verified IR to checked bytes. The differences between identical
executables reflect timing noise. The expanded search runs offline.
This round showed no code-size gain and did not time applications.

## R108 shared register graphs

Can the leaf emitter shorten a graph when an intermediate must survive?
We fixed one three-node topology and let the generator discover the
replacement, operand bindings and output registers from verified forms
and costs. No benchmark or algebraic rewrite enters the search.
The [selection algorithm](../../docs/LLVM.md#select-shared-register-graphs)
covers six total operations on each target. Counting operand order and
reuse gives 2,592 graphs and 27,648 graph and liveness combinations per
target. These counts include equivalent expressions.

| Target | Cheaper combinations | Of those, p survives | Distinct plans |
|---|---:|---:|---:|
| eBPF | 5,257 | 1,899 | 322 |
| RV64 | 8,060 | 3,884 | 784 |

Save both R107 binaries from d1cc9eb in a directory named by OLD. Use
the same toolchain for both builds. We used Clang and LLVM 23 on Linux.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config llvm-leaf-check
taskset -c 1 python3 benchmarks/meaning/leaf_graphs.py "$OLD" --time
taskset -c 1 python3 benchmarks/meaning/leaf_compare.py "$OLD"
```

After freezing the generator, we sampled 256 distinct graphs with seed
108. Half have a later use of p. The table sums complete function bytes
excluding alignment. LLVM used llc -O2 on the same IR. The last three
columns compare R108 with R107.

| Target and sample | R107 | R108 | LLVM | Smaller | Equal | Larger |
|---|---:|---:|---:|---:|---:|---:|
| eBPF all | 15,872 | 14,832 | 14,368 | 58 | 198 | 0 |
| eBPF live p | 8,424 | 8,248 | 7,944 | 15 | 113 | 0 |
| RV64 all | 6,984 | 6,332 | 5,548 | 95 | 161 | 0 |
| RV64 live p | 3,736 | 3,544 | 3,072 | 35 | 93 | 0 |

The eBPF VM and RV64 QEMU each matched 2,048 wrapping integer results
from Python. The LLVM 18 and 23 leaf checks each include 272 additional
executions per target across all live masks and the escaping q fallback.

| Target | R107 median ns | R108 median ns | Median paired ratio | Ratio of sums |
|---|---:|---:|---:|---:|
| eBPF | 546.5 | 567.0 | 1.063 | 1.057 |
| RV64 | 467.0 | 411.5 | 0.936 | 0.895 |

Each function ran one pair of 100,000 lowerings with alternating order.
Timing covers verified IR to checked bytes, excluding parsing, proof
and process startup. The first matcher repeatedly searched form names
and took 1.241× and 1.133× in aggregate. Indexing by opcode and reducing
bookkeeping brought both medians below 600 ns. The eBPF slowdown remains.
Three runs of the conditional store control gave paired ratios of
0.948–1.021 on eBPF and 0.928–0.981 on RV64.

The executables grew from 51,368 bytes each to 69,120 and 73,216 bytes.
The sample measures one topology inside the search space. It says
nothing about its frequency in applications or native runtime. A useful
next test would vary graph topology and include return placement in
the cost of each plan.

## R109 connected register graphs

R108 fixed the edges between three operations. R109 enumerated 60
[connected wirings](../../docs/LLVM.md#enumerate-connected-register-graphs)
and six choices per node. This gave 12,960 ordered graphs per target.
The generator read verified register forms, their meanings and costs.
We froze it and the emitter before sampling any new functions.

| Target | Cheaper live sets across graphs | Of those, p survives | Distinct plans | Alternate return entries |
|---|---:|---:|---:|---:|
| eBPF | 20,340 | 6,176 | 703 | 2,552 |
| RV64 | 30,716 | 14,480 | 1,980 | 6,059 |

The counts include equivalent graphs and multiple bindings of the same
identity. Each alternate entry prices a specific ABI home against
the default plan plus a copy. All solver work runs during generation.

Save both R108 executables from d5628f8 in OLD. Build with the same
toolchain and run the mixed sample and original R108 control.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config llvm-leaf-check
taskset -c 1 python3 benchmarks/meaning/leaf_graphs.py "$OLD" --mixed --time
taskset -c 1 python3 benchmarks/meaning/leaf_graphs.py "$OLD" --time
```

The mixed sample draws edges independently of the generator and
rejects disconnected graphs. Of 256 functions, 128 return r directly
and 128 insert one binary instruction before r and add its result to r.
We used LLVM 23 llc -O2 on the same IR. Totals exclude alignment.

| Sample | Target | R108 bytes | R109 bytes | LLVM bytes | Smaller / equal / larger vs R108 |
|---|---|---:|---:|---:|---:|
| Mixed | eBPF | 13,304 | 12,448 | 12,480 | 48 / 208 / 0 |
| Intervening instruction subset | eBPF | 8,088 | 7,632 | 7,568 | 25 / 103 / 0 |
| Mixed | RV64 | 5,688 | 5,272 | 4,816 | 54 / 202 / 0 |
| Intervening instruction subset | RV64 | 3,416 | 3,204 | 2,924 | 30 / 98 / 0 |

Disabling just the alternate return lookup increased the mixed totals
to 12,480 and 5,296 bytes. Four eBPF and six RV64 functions saved one
instruction each. All ten came from the longer subset, where an earlier
operation can change the input homes of a later match. No benchmark
data went back into discovery.

For timing we alternated the order of the two compilers by function,
with 100,000 iterations per compiler. We measured verified IR to
checked bytes. The paired column gives the median of per-function
ratios. The aggregate column divides the sums of the measured times.

| Sample | Target | R108 ns median | R109 ns median | Paired | Aggregate |
|---|---|---:|---:|---:|---:|
| Mixed | eBPF | 481.5 | 495 | 1.026 | 0.995 |
| Mixed | RV64 | 451.5 | 491.5 | 1.079 | 1.061 |
| R108 control | eBPF | 516 | 497.5 | 0.981 | 0.982 |
| R108 control | RV64 | 470 | 486.5 | 1.040 | 1.024 |

On the original sample, eBPF shrank from 14,832 to 14,472 bytes
(20 functions) and RV64 from 6,332 to 6,292 (six functions). None grew.
The RV64 slowdown appeared in both samples. The compiler executables
grew from 69,120 to 101,840 bytes on eBPF and 73,216 to 118,224 on RV64.
The dense opcode grid alone uses two bytes per graph. Moving to four
nodes would multiply that cost by the opcode count and the extra wiring
choices. Measure a sparse index before increasing depth.

Each sample matched 2,048 Python results per target under the eBPF VM
and RV64 QEMU. LLVM 18 and 23 passed the leaf checks including a case
where r depends on the intervening instruction. These synthetic samples
give no estimate of application runtime or match frequency.

## R110 sparse graphs and chains

We froze the generator and the emitter before scanning application
bitcode. The [matcher](../../docs/LLVM.md#index-sparse-graphs-and-compose-chains)
uses the verified scalar register operations and their costs. It has
no application-specific rules. No solver runs during emission.

| Index or executable | eBPF | RV64 |
|---|---:|---:|
| R109 graph cells | 12,960 | 12,960 |
| Occupied cells | 3,015 | 3,042 |
| R109 grid bytes | 25,920 | 25,920 |
| R110 mask, offset and packed bytes | 8,190 | 8,244 |
| Two-input states | 115 | 145 |
| Admitted transitions | 546 | 693 |
| R109 executable bytes | 101,840 | 118,224 |
| R110 executable bytes | 94,104 | 110,488 |

The generator checked all 12,960 lookups against the original layout
on each target. It still builds that layout offline. Longer chains reuse
a finite set of proven values. Their matcher needs no table indexed by
chain length.

### Reproduce the coverage census

We used Clang 23 on Linux x86-64 with `-O2 -emit-llvm -c` on six
translation units. The sources were LZ4 1.10.0 (lib/lz4.c), zlib 1.3.1
(deflate.c and inflate.c), SQLite 3.46.1 (sqlite3.c) and Zstandard
1.5.7 (lib/compress/zstd_compress.c and lib/decompress/zstd_decompress.c).
Place the six bitcode files in MODULES. Save both R109 leaf executables
from c4a53b4 in OLD. Use the same LLVM version throughout.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config llvm-leaf-check
for dir in build build/leaf-rv64; do
  clang++ $(llvm-config --cxxflags) -std=c++20 -O2 -I"$dir" \
    benchmarks/meaning/leaf_coverage.cpp \
    $(llvm-config --ldflags --libs --link-shared core bitreader) -o build/leaf-coverage
  build/leaf-coverage "$MODULES"/*.bc
done
taskset -c 1 python3 benchmarks/meaning/leaf_graphs.py "$OLD" --mixed --time
taskset -c 2 python3 benchmarks/meaning/leaf_graphs.py "$OLD" --chains --time
```

### Real functions

Both targets gave the same counts. The scanner tried ordinary whole
function lowering, then inspected overlapping regions independently.
The regional scan assumes external variables start in registers and
counts even earlier uses as live. It skips literal operands. These are
local opportunities under those assumptions. No application runtime was measured.

| Stage | Count |
|---|---:|
| Defined functions | 1,834 |
| Whole functions accepted by the bounded leaf emitter | 6 |
| i64 operations in the six supported graph opcodes | 6,628 |
| Both operands variable | 2,428 |
| Followed by another such operation | 202 |
| Second node used once by a third, allowing one intervening operation | 42 |
| First node also contributes | 41 |
| Connected triples with at most three external inputs | 0 |
| Graph or chain matches | 0 |

Two positive controls (a four-step XOR chain and the intervening
operation example from R109) gave one chain and two overlapping graph
matches in total on each target. All 41 connected application triples
used four external values. Increasing the scan depth alone cannot
admit these roots. Before extending the search, check whether the
target forms can actually combine four distinct values more cheaply.
The 4,200 roots containing constants also warrant a separate test.

### Synthetic checks

The R109 mixed sample tests short matches. The chain sample draws
four to sixteen operations uniformly from the six available operations
with random input and operand order after the first node. Half append
one extra addition. No sample is filtered for a successful match.

| Sample | Target | R109 bytes | R110 bytes | LLVM 23 llc -O2 bytes | Smaller / equal / larger |
|---|---|---:|---:|---:|---:|
| Mixed | eBPF | 12,448 | 12,448 | 12,480 | 0 / 256 / 0 |
| Mixed | RV64 | 5,272 | 5,272 | 4,816 | 0 / 256 / 0 |
| Chains | eBPF | 24,136 | 23,632 | 26,912 | 26 / 230 / 0 |
| Chains | RV64 | 10,536 | 10,072 | 9,472 | 48 / 207 / 1 |

One RV64 function (f241) grew from 20 to 24 bytes. Both versions
emitted OR, XOR, MUL and ADD. R109 put the sum in a0. R110 chose a1
and needed an extra move to a0. The chain terminator checks the live
inputs but lacks the three-node table's alternate return placements.

The first implementation tried the chain matcher at every binary
operation. On the mixed sample that added 8.9% on eBPF and 12.6%
on RV64 in aggregate. We moved its entry check behind the existing
three-node structural tests and required a fourth binary operation
before looking up any chain state. The discovery tables stayed fixed.

Each function ran one alternating pair of 100,000 lowerings from
verified IR to checked bytes. The paired column is the median of
per-function ratios. The aggregate divides total measured times.
The shared VM ran concurrent checks, including contention on the
chain benchmark core for part of the run. Absolute times varied
substantially. The table gives the observed times without correcting
for load. A separate 11-pair conditional store control gave medians
of 703 → 647 ns on eBPF and 690 → 689 ns on RV64.

| Sample | Target | R109 median ns | R110 median ns | Paired | Aggregate |
|---|---|---:|---:|---:|---:|
| Mixed | eBPF | 968.5 | 980.5 | 1.007 | 0.996 |
| Mixed | RV64 | 1,151 | 1,213 | 1.036 | 1.037 |
| Chains | eBPF | 2,248 | 2,516 | 1.163 | 1.143 |
| Chains | RV64 | 1,002.5 | 1,052.5 | 1.132 | 1.105 |

The chain sample cost more to lower on both targets. It saved 2.1%
and 4.4% of emitted bytes respectively. Neither sample establishes
an application speedup. Each matched 2,048 expected results per target
under the eBPF VM and RV64 QEMU. The LLVM 18 and 23 checks each ran
352 graph results per target, including a 34-operation chain across
the scan bound.

## R111 constant parameters and field addresses

We froze the [generator and emitter](../../docs/LLVM.md#fuse-constant-parameters-and-field-addresses)
before scanning the six R110 modules. The grammar contains general
operand combinations. It takes no benchmark-derived constants or
identity list. The address path explicitly targets constant GEPs
feeding aligned i64 memory operations. LLVM computes the layout.
Fiat supplies the memory meanings, cost-ranked zero-offset forms,
displacement constraints and encoding fields.

### Four independent inputs

For each input of each of the six total binary operations, the
generator found a fixed bit for the other operand such that varying
the input over 0 and 1 produces both 0 and 1. Any read-once subtree
can therefore supply either bit. To expose a chosen leaf, set each
sibling subtree along its path to the required fixed bit. Changing
that leaf then changes the root. All four leaves are essential in
all five parenthesizations times six cubed operator choices, or
1,080 ordered trees. Two connected binary instructions read at most
three independent inputs. This rules out shortening these trees to
two such instructions. It leaves equal-length scheduling, repeated
inputs, and wider target forms open.

### Real code

We repeated the [R110 census](#r110-sparse-graphs-and-chains) on
1,834 functions compiled by Clang 23 at -O2. Local tests assume
register-resident inputs and can overlap. They measure opportunities
inside unsupported functions as well.

| Measure | eBPF | RV64 |
|---|---:|---:|
| GEP instructions examined | 50,120 | 50,120 |
| Nonzero displacement loads | 513 | 472 |
| Nonzero displacement stores | 357 | 294 |
| Existing direct immediate matches | 3,597 | 3,177 |
| Newly remapped single immediates | 0 | 10 |
| Adjacent immediate pairs folded | 0 | 0 |
| Functions with new regional matches | 351 | 326 |
| Complete leaf functions accepted, R110 → R111 | 6 → 10 | 6 → 9 |

The ten RV64 remaps occurred in LZ4. The generator discovered that a
subtraction can use an immediate addition when the transformed value
fits. All whole-function gains came from memory offsets.

We extracted sqlite3_last_insert_rowid, sqlite3_changes64 and
sqlite3_total_changes64 from sqlite3.bc. Their field displacements
were 56, 120 and 128 bytes. Each compiled to one load and return,
16 bytes on eBPF and 8 on RV64. ZSTD_nextSrcSizeToDecompress used
29,920 bytes of displacement. The signed 16-bit eBPF form handled
it and the signed 12-bit RV64 form rejected it. Native Clang supplied
the expected results for 64 random field values per function.
The eBPF VM rebased each selected word onto its one modeled memory
cell. RV64 ran under QEMU. All 448 comparisons passed.
We measured no application runtime.

### Synthetic checks and timing

The search retained eight immediate pairs on eBPF and six pairs
plus one single-operation transform on RV64. A seeded sample of
256 functions cycles over all 36 ordered operation pairs with signed
12-bit constants. Half keep the original input live.

| Target | R110 bytes | R111 bytes | LLVM 23 llc -O2 bytes | Smaller / equal / larger |
|---|---:|---:|---:|---:|
| eBPF | 9,216 | 8,752 | 8,736 | 58 / 198 / 0 |
| RV64 | 4,824 | 4,328 | 3,720 | 107 / 149 / 0 |

Each target matched 2,048 Python results. LLVM 18 and 23 also passed
128 combined load, arithmetic and store checks per target, including
the RV64 displacement boundaries and rejection tests.

Median nanoseconds from verified IR to checked bytes follow. We used
11 rounds after warmup with 100,000 iterations per run. The paired
columns give median R111/R110 ratios with alternating order. The
field load has no R110 timing because that compiler rejected it.

| Case | eBPF ns | Paired | RV64 ns | Paired |
|---|---:|---:|---:|---:|
| Conditional store | 530 → 521 | 0.983 | 573 → 565 | 1.021 |
| Two wide constants combining to a small immediate | 246 → 151 | 0.602 | 235 → 147 | 0.623 |
| Load at byte offset 24 | 228 | — | 229 | — |

The wide pair shrank from 64 to 24 bytes on eBPF and 32 to 8 on RV64.
The synthetic timing gain does not imply the same pair survived
Clang optimization in any application. A concurrent run of the
conditional store control gave medians around 1.1 microseconds for
both versions. Absolute timings depend on host load.

To repeat, use the R110 modules and coverage build instructions above,
rebuild the scanner with the new headers and save the 226b999 leaf
binaries in OLD.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config llvm-leaf-check
python3 benchmarks/meaning/leaf_accessors.py "$MODULES"
python3 benchmarks/meaning/leaf_graphs.py "$OLD" --immediates
taskset -c 1 python3 benchmarks/meaning/leaf_compare.py "$OLD" --regions
```

## R112 indexed addresses

The [whole-function emitter](../../docs/LLVM.md#select-indexed-address-plans)
uses 126 x86-64, 36 AArch64 and 15 RV64 stride plans. We froze the
generator, generated table and emitter before measuring applications.
We supplied the instruction families and scratch-register budget.
The generator determined the representable strides, parameters and
cost winners from the meanings and prices. The SMT proofs cover
address arithmetic. Encoding, placement and memory effects also need
execution tests.

### Coverage and size

We compared the default R111 and R112 compilers on identical optimized
bitcode for SQLite 3.46.1 and 28 Zstandard 1.5.7 modules. Text totals
exclude alignment between objects. Counts measure static selections.

| Target | Workload | Plans used | R111 text bytes | R112 text bytes | Change |
|---|---|---:|---:|---:|---:|
| x86-64 | SQLite | 0 | 1,356,131 | 1,356,131 | 0 |
| x86-64 | Zstandard | 25 | 853,760 | 853,696 | −64 |
| AArch64 | SQLite | 1,240 | 1,526,120 | 1,516,264 | −9,856 |
| AArch64 | Zstandard | 22 | 925,340 | 925,156 | −184 |
| RV64 | SQLite | 0 | 1,666,536 | 1,666,536 | 0 |
| RV64 | Zstandard | 0 | 1,197,160 | 1,197,160 | 0 |

The x86-64 SQLite object and all RV64 objects were byte-identical.
The separate field-offset path had zero application matches. Its
shared load and store case passed on both eligible targets in the
focused test. We have no evidence of an application gain from that
path.

### Compile time and execution

Each compile trial started a compiler process with all input modules
for that target and workload. The harness alternated order for seven
pairs after warmup, checked object determinism and measured wall time
including bitcode parsing and object output. Ratios are medians of
paired R112/R111 times.

| Target | Workload | R111 ms | R112 ms | Paired |
|---|---|---:|---:|---:|
| x86-64 | SQLite | 589.74 | 596.40 | 1.003 |
| x86-64 | Zstandard | 302.17 | 302.07 | 0.997 |
| AArch64 | SQLite | 598.11 | 580.92 | 0.971 |
| AArch64 | Zstandard | 274.32 | 276.60 | 1.032 |
| RV64 | SQLite | 621.40 | 609.98 | 1.002 |
| RV64 | Zstandard | 265.03 | 266.15 | 0.978 |

Two native x86-64 trials each used 21 measured rounds with alternating
order. The Clang 23 control compiled the same optimized bitcode with
further LLVM IR passes disabled. SQLite ran ten repetitions per process.
Zstandard compressed and decoded 1,572,840 bytes per round. The harness
checks SQL output, compressed frames and decoded bytes.

| Workload | Trial | R111 ms | R112 ms | Clang ms | Paired vs R111 | Paired vs Clang |
|---|---:|---:|---:|---:|---:|---:|
| SQLite | 1 | 157.702 | 155.190 | 109.908 | 1.005 | 1.429 |
| SQLite | 2 | 97.341 | 94.062 | 72.448 | 0.978 | 1.303 |
| Zstandard | 1 | 9.449 | 9.229 | 9.077 | 0.983 | 1.020 |
| Zstandard | 2 | 8.878 | 9.357 | 8.938 | 1.033 | 1.045 |

Host load varied considerably. Even the identical SQLite code gave
different paired ratios. Neither workload shows a repeatable speedup.
QEMU AArch64 and RV64 produced the same SQL output and compressed
frame as native x86-64. We did not measure native runtime on those
targets.

### Reproduction

Save the R111 binary from a15cd76 as build/llvm-r111 beside
libmeaning.so. Under BC, supply one SQLite bitcode file per target
and one directory per target containing the Zstandard bitcode batch
including simple_compression and simple_decompression. SRC contains
the SQLite and Zstandard source directories named sqlite and zstd.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
python3 tools/llvm_strides.py | cmp - tools/llvm_strides.h
python3 spikes/llvm_object_check.py
for cpu in x86_64 aarch64 riscv64; do
  for app in sqlite zstd; do
    files=("$BC/$cpu.bc")
    if [ "$app" = zstd ]; then files=("$BC/z$cpu/"*.bc); fi
    taskset -c 2 python3 benchmarks/meaning/demand.py "$OUT/control-$cpu-$app" \
      "${files[@]}" --baseline build/llvm-r111 --pairs 7
  done
done
taskset -c 1 python3 benchmarks/meaning/cfg_runtime.py "$OUT" "$SRC" \
  "$BC/x86_64.bc" "$BC/zx86_64"
```

The object suite executes 513 strides with 32 random 64-bit base and
index pairs each per target. It also checks a signed narrow index, a
shared field used by a load and store, and an escaping pointer that
must retain its full displacement.

## R113 Native runtime

SQLite still takes 26% longer than Clang on this workload. R113
recovered about 3.5% of R112's elapsed time. The codec comparisons
show little movement.

We sampled native x86-64 execution with a profiling timer. The SQLite
interpreter accounted for 182 of 742 samples on R112 and 137 of 575 on
Clang. This coarse sample motivated work across functions. We used
SQLite to screen alternatives, then checked the codecs. This round
tests structural compiler changes. It adds no new SMT proofs.

The [call and select changes](../../docs/LLVM.md#allocate-across-scalar-calls)
apply across the module. SQLite used 8,616 split calls, 403 comparisons
feeding flags directly to conditional moves and four shared dispatch
homes. Null comparisons can use TEST and i8 literals can use byte CMP.
No function name or training profile enters these decisions.

Forcing trace layout without profile data took 1.056 times the
baseline in a nine-trial screen. Giving every range the same length
penalty cap as a loop phi raised vector spill placements from 16 to 22
in the object suite. We dropped both changes. The first five LZ4 trials
suggested a 17.9% slowdown. Separate compression and decompression
tests and a longer run did not reproduce that magnitude.

### Native x86-64 measurements

Intel Xeon Platinum 8573C, shared VM, pinned core, Clang 23 -O2.
Each cycle runs every permutation of the three executables once.
Each column takes the median of within-trial ratios independently.
Wins count trials where R113 took less time than R112.

| Workload | R112 / Clang | R113 / Clang | R113 / R112 | Wins |
|---|---:|---:|---:|---:|
| SQLite 3.46.1 | 1.3091 | 1.2619 | 0.9648 | 51/72 |
| Zstandard 1.5.7 | 1.0190 | 1.0081 | 1.0138 | 35/72 |
| LZ4 | 1.1095 | 1.1265 | 1.0065 | 23/48 |
| zlib | 1.0928 | 1.0829 | 0.9945 | 29/48 |

SQLite and Zstandard use identical optimized bitcode for both
backends. Timing includes process startup, ten fresh databases for
SQLite, and file handling plus a compression and decompression round
trip for Zstandard. The middle half of R113/R112 ratios spans
0.934–1.007 for SQLite and 0.925–1.093 for Zstandard. LZ4 and zlib
use the scalar Fiat input and regular Clang -O2 source build from
codec.py. The driver times 64 round trips per trial. SQL output,
compressed frames, round trips and upstream example outputs agreed.

| Module | R112 text bytes | R113 text bytes | R112 ms | R113 ms | Paired time ratio |
|---|---:|---:|---:|---:|---:|
| SQLite | 1,356,131 | 1,309,277 | 588.19 | 603.29 | 1.018 |
| Zstandard, 28 modules | 853,696 | 841,381 | 299.24 | 301.02 | 1.012 |

The seven paired builds include parsing bitcode and writing ELF.
We repeated them after the object suites finished to avoid contention.
The 14-module LZ4 and zlib batch took 96.5 ms against 100.2 ms for
R112. Clang took 1,425 ms compiling those scalar modules individually.
The two libraries shrank by 754 and 1,164 text bytes respectively.

The object suite checks all ten integer predicates over all byte
inputs, reversing or rotating six arguments and preserving one across
a call to an independently compiled helper. It checks both placements
of zero in the select. LLVM 18 and 23 passed on all three targets.
Only x86-64 has native timing here.

### Reproduce R113

Use the R112 inputs and save the a206e24 compiler as build/llvm-r112.

```sh
for app in sqlite zstd; do
  files=("$BC/x86_64.bc")
  if [ "$app" = zstd ]; then files=("$BC/zx86_64/"*.bc); fi
  taskset -c 2 python3 benchmarks/meaning/demand.py "$OUT/control-x86_64-$app" \
    "${files[@]}" --baseline build/llvm-r112 --pairs 7
done
taskset -c 2 python3 benchmarks/meaning/cfg_runtime.py "$OUT" "$SRC" \
  "$BC/x86_64.bc" "$BC/zx86_64" --cycles 12
taskset -c 2 python3 benchmarks/meaning/codec.py "$SRC/lz4" "$SRC/zlib" \
  --cpus x86_64 --previous build/llvm-r112 --cycles 8
```

## R114 Physical register chains

R114 (#150) tests whether simplifying physical transfers after allocation
can close the native gap. We froze the generated table and emitter
before running the application comparisons. A later generator check
proved the store-to-reload identity and regenerated the same bytes.

The [emitter](../../docs/LLVM.md#fold-physical-register-chains) supplies
the physical source, destination and operation class. We supplied
seven encodable register operations and a one-write window. Z3 found
single-operation replacements for 46 of 49 ordered pairs, including
identity cases. Three pairs kept both writes. For instance, a sign
extension from eight bits followed by a zero extension from 16 bits
needs both operations in this alphabet. Five of six extensions after
a private reload had single-read replacements. No target form in the
search covered a zero-extending halfword reload.

The proof covers the symbolic value and checks that flags and unrelated
state stay intact. The register and address encoders, frame validity
and window boundaries remain trusted. The physical emitter test checks
12,544 combinations of register fields and operations, five stack
displacements, labels and invalidation. The executable object suite
requires all three rewrite counters to fire. LLVM 18 and 23 passed on
x86-64, AArch64 and RV64. Only x86-64 enables this pass.

### Native results

We repeated the R113 protocol on an Intel Xeon Platinum 8573C. Each
row reports medians of paired ratios on one pinned core. Each trial
checks the output. SQLite and Zstandard use the same optimized bitcode
for Clang 23 and Fiat. LZ4 and zlib compare scalar bitcode against
Clang -O2 from source. We repeated the codec batch to check the LZ4
result. Some trials shared the VM with validation work.

| Workload | R113 / Clang | R114 / Clang | R114 / R113 | Wins |
|---|---:|---:|---:|---:|
| SQLite | 1.2646 | 1.2594 | 0.9938 | 39/72 |
| Zstandard | 1.0291 | 0.9991 | 0.9909 | 40/72 |
| LZ4 | 1.1063 | 1.0440 | 0.9544 | 34/48 |
| LZ4 repeat | 1.0878 | 1.0606 | 0.9206 | 34/48 |
| zlib | 1.1068 | 1.1094 | 0.9903 | 26/48 |
| zlib repeat | 1.0802 | 1.1086 | 1.0057 | 22/48 |

LZ4 took 4.6% and 7.9% less time than R113. These trials do not
separate the effect of fewer transfers from changes in code alignment.
SQLite's middle half spanned 0.960–1.033 against R113. Zstandard
spanned 0.915–1.058. Neither shows a clear change. SQLite used
1,652 register compositions, 78 reload folds and 74 reverse-copy
removals. Stack bypasses rose from 806 to 1,148.

| Text bytes | R113 | R114 | Difference |
|---|---:|---:|---:|
| SQLite | 1,309,277 | 1,302,333 | −6,944 |
| Zstandard | 841,381 | 838,858 | −2,523 |
| LZ4 | 82,974 | 82,670 | −304 |
| zlib | 80,622 | 80,315 | −307 |

Two sets of seven paired builds measured bitcode parsing through ELF
output. R114/R113 wall time was 0.997 in both SQLite sets and 1.020
and 0.975 for Zstandard. In the second set SQLite took 634.76 ms
and Zstandard took 309.58 ms. The first 14-module codec batch took
96.4 ms against 97.4 ms. Repeated objects matched byte for byte.
The SQLite stress output also matched the previous reference.

To reproduce, save 607ff6c as build/llvm-r113 and follow the R113
commands with that baseline. Repeat codec.py once. Run
`python3 tools/llvm_post.py | cmp - tools/llvm_post.h` with build/fiat
available, then `make llvm-object-check` with the matching LLVM tools.

## R115 Block value numbering

Can a physical value survive enough intervening instructions to avoid
repeating work? We froze the rules and emitter before measuring the
applications. The [x86-64 pass](../../docs/LLVM.md#reuse-physical-values-within-blocks)
uses the R114 composition table, new identity masks and a symbolic
base-plus-displacement check. The generator uses Fiat meanings and
costs to check when a copy can replace a computation. The online pass
compares value numbers, including the current contents of private
spill slots. SMT checks the individual relations. Correct invalidation
and encoding still depend on the emitter.

SQLite reused 532 reloads and 241 addresses, skipped 26 writes and
replaced two extensions with copies. Zstandard reused 729 reloads
and 48 addresses and skipped 95 writes. Fewer bytes did not consistently
predict faster execution.

| Native x86-64 | R114 text bytes | Enabled text bytes | R114 / Clang | Enabled / Clang | Enabled / R114 |
|---|---:|---:|---:|---:|---:|
| SQLite | 1,302,333 | 1,299,997 | 1.2659 | 1.2296 | 0.9591 |
| Zstandard | 838,858 | 835,609 | 1.0419 | 1.0083 | 0.9973 |
| LZ4 | 82,670 | 82,030 | 1.0655 | 1.1238 | 1.0652 |
| zlib | 80,315 | 80,218 | 1.0850 | 1.0842 | 1.0061 |

Each time ratio is a separate paired median from the first balanced
run on a shared Xeon Platinum 8573C with Clang 23 -O2. We repeated all
six orders 12 times for SQLite and Zstandard using the same optimized
bitcode, and eight times for LZ4 and zlib using scalar bitcode against
regular Clang source builds. SQLite won 52 of 72 pairs and 48 of 72
in the repeat (0.9740). Zstandard's repeat was 0.9673 with a wide
interquartile range of 0.8204 to 1.3225. LZ4 repeated at 1.0874 and
1.0684, zlib at 1.0054 and 1.0034.

Keep the pass opt-in. An exploratory LZ4 driver tested all eight
combinations of register, address and slot reuse. Linking that driver
separately reversed the full-pass ranking. We need matched layouts
and dependency measurements before attributing the regression to any
one family.

Nine paired default and enabled builds took 606.09 and 607.97 ms for
SQLite and 298.71 and 299.34 ms for Zstandard (median wall times from
bitcode to object). The last 14-module codec batch took 92.0 ms on
R114 and 95.4 ms enabled against 1,403 ms for Clang on scalar bitcode.
Default objects matched R114 byte for byte across the four workloads.
The physical tests cover aliasing, eviction, intervening writes and
label boundaries. A local randomized check also matched 32,768 register
observations with tracking reset between events.

To reproduce, follow R113 with a1ef689 saved as build/llvm-r114.
Replace the demand.py baseline option with `--block-values` and use
`--pairs 9`. Keep cfg_runtime.py unchanged. Run codec.py three times
with `--previous build/llvm-r114 --block-values`. Regenerate the table
and run the object checks as in R114.

## R116 Dependency paths

R116 (#150) asks whether a surviving physical expression can beat a
reload or an existing copy. We fixed the [selection rule](../../docs/LLVM.md#compare-dependency-paths-after-allocation)
before running applications. The generated x86 table assigns zero
cycles to a register copy, one to each extension and base-offset LEA,
and five to a full private reload. R116 uses the R114 composition
proofs and R115 address relation. It compares only paths that share a
value origin. Timing estimates do not determine semantic equivalence.

| Native x86-64 | Rebuilt reloads | Text bytes | Default / Clang | Timed / Clang | Timed / default |
|---|---:|---:|---:|---:|---:|
| SQLite | 13 | 1,299,981 | 1.2623 | 1.2101 | 0.9724 |
| Zstandard | 17 | 835,705 | 1.0188 | 1.0264 | 0.9989 |
| LZ4 | 0 | 82,030 | 1.0204 | 1.0841 | 1.0657 |
| zlib | 0 | 80,218 | 1.1270 | 1.1510 | 1.0199 |

The repeat codec run recorded zero reconstructions across all 14
modules. LZ4 took 1.0399 times default and zlib took 1.0124.
Each ratio is a separate paired
median using the R115 setup and R114 default. SQLite won 57/72 pairs
against default. A separate run compared directly with R115. SQLite
won 34/72 (1.0017, middle half 0.9785–1.0288) and Zstandard won
39/72 (0.9849, 0.9346–1.0667). No lookup chose an earlier alias or
declined a late one in either large application. The new choices
appeared in synthetic tests. LZ4 and deflate.c produced byte-identical
objects to R115. Keep the pass opt-in.

Seven paired builds took 664.93 and 646.45 ms for SQLite and 329.83
and 318.96 ms for Zstandard (default and timed medians). The first
14-module codec batch took 147.6 and 150.1 ms against 2,409 ms for
Clang on scalar bitcode. The host was shared. A short two-pair check
during other builds put SQLite at 1.175 times default. Nine more pairs
sharing a core with the codec build gave wall ratios of 0.993 and
0.996 and CPU time ratios of 1.000 and 0.991. Repeated builds
matched byte for byte.

### Keeping LZ4 offsets fixed

A local emitter experiment reserved the original load length at every
forwarded slot. One variant emitted the stack load and the other a
64-bit register move plus a single NOP filling the remaining bytes.
Both recorded the same register fact and ended the adjacent fold at
the same offset. Symbol addresses matched and disassembly differed
only at the 108 sites. The LZ4-only codec.c driver passed the same
output check for both binaries.

We alternated order for 50 pairs of 600 round trips each, twice.
Move plus padding divided by reload took 0.9949 and 1.0353 (paired
medians, 27 and 18 wins). Padding changes decode work and some moves
were self-copies. The experiment cannot attribute the compact build's
slowdown to forwarding or alignment alone.

### Reproduction

Use the R115 commands with `--timed-values` in place of
`--block-values` and seven build pairs. For the direct comparison
use the R115 enabled binaries as the 0 group and run cfg_runtime.py
with `--reuse --cycles 12`. Regenerate llvm_post.h as in R114.
The local random differential test repeated R115 with tracking
explicitly enabled (1,029 slot reuses), then enabled R116 (1,030
reuses and 43 reconstructions). Both matched all 32,768 observations.
Disabling reconstruction caused the physical test to fail.

## R117 Whole-loop plans

Can joint planning before allocation recover opportunities lost in
R116? We froze the [six alternatives](../../docs/LLVM.md#plan-instruction-forms-registers-and-loop-order-together)
before measuring any application. Each scores a complete scalar
single-block loop on x86-64. Fiat meanings supply operand legality
and Fiat costs supply latency and work. Dispatch width, the 32-node
limit and the greedy orderings are engineering choices. Neither
training nor profile feedback enters the compiler.

| Application | Eligible | Accepted | Reordered | Preferred homes | Extra ties | Alternative forms |
|---|---:|---:|---:|---:|---:|---:|
| SQLite | 509 | 190 | 117 | 774 | 83 | 5 |
| Zstandard | 413 | 334 | 298 | 1,034 | 95 | 17 |

The last column counts the emitter's explicit alternative forms.
An accepted estimate need not change the final code. Existing
affinities and interference take precedence over local assignments.

### Native trials

Same Xeon Platinum 8573C and R115 balanced protocol. We used the
R116 default as control and Clang 23 -O2 as reference. Each column
reports paired median time ratios for two runs, in order. SQLite
and Zstandard used the same optimized bitcode for all three builds.
LZ4 and zlib used scalar bitcode against regular Clang source builds.

| Application | R117 / default | R117 / Clang | Default / Clang | Text bytes, default to R117 |
|---|---:|---:|---:|---:|
| SQLite | 1.0182, 1.0307 | 1.3648, 1.2675 | 1.3192, 1.2466 | 1,302,333 to 1,302,621 |
| Zstandard | 0.9928, 0.9668 | 1.0167, 0.9696 | 0.9834, 0.9968 | 838,858 to 838,857 |
| LZ4 | 0.9905, 1.0543 | 1.0753, 1.0959 | 1.0456, 1.0309 | 82,670 to 82,510 |
| zlib | 0.9673, 0.9951 | 1.1242, 1.0959 | 1.1529, 1.1012 | 80,315 to 80,165 |

SQLite won 33 and 29 of 72 pairs against default. Zstandard won
38 and 45. The host was shared, with concurrent test builds during
some runs. Keep the pass opt-in. SQLite slowed twice and a repeatable
speedup across applications remains unproven.

The last seven paired builds took 723.64 and 716.77 ms for SQLite,
360.47 and 340.34 ms for Zstandard (default and R117 wall medians
from bitcode to object). Across three sets of 7, 9 and 7 pairs,
median paired ratios were 0.913, 0.993 and 1.008 for SQLite and
0.932, 0.943 and 0.910 for Zstandard. The second 14-module codec
batch took 104.4 and 108.4 ms against 1,628 ms for Clang on scalar
bitcode. Repeated builds and range reporting reproduced the timed
SQLite object byte for byte.

### What ran

One SQLite database under Callgrind executed 84,802,929 instructions
with default code, 84,783,276 with R117 and 60,425,223 with Clang.
R117 removed 19,653 instructions (0.023%). We matched instruction
positions to the emitted ranges of the innermost natural loops.

| R117 block group | Static blocks | Executed blocks | Instructions | Share of process |
|---|---:|---:|---:|---:|
| Selected single-block loops | 190 | 20 | 329,070 | 0.388% |
| Other single-block loops | 523 | 68 | 543,266 | 0.641% |
| Multi-block loops | 16,674 | 2,944 | 37,182,087 | 43.855% |

The multi-block count includes 23,510,670 instructions in
`sqlite3VdbeExec`. These are instruction shares, not cycle shares.
They point to a coverage limit. The next experiment should measure
how many of those instructions fall in short paths through joins
and side exits before expanding the number of schedules per region.

### Reproduction

Follow R113 with 1a813eb saved as build/llvm-r116. For demand.py
replace the baseline option with `--joint-loops`. For codec.py use
`--previous build/llvm-r116 --joint loops`. Keep the balanced
cfg_runtime.py command. To check coverage on the linked SQLite build
run the following commands from the repository root.

```sh
build/llvm-object --joint=loop-ranges tools/llvm_covers.json "$BC/x86_64.bc" \
  "$OUT/ranges.o" 2>"$OUT/ranges.log"
cmp "$OUT/ranges.o" "$OUT/control-x86_64-sqlite/1-0.o"
valgrind --tool=callgrind --dump-instr=yes --compress-pos=no \
  --compress-strings=no --collect-jumps=yes --callgrind-out-file="$OUT/1.call" \
  "$OUT/1sqlite" 1
python3 benchmarks/meaning/loop_coverage.py "$OUT/1sqlite" "$OUT/1.call" "$OUT/ranges.log"
```

The object suite compares 64 generated loops with Clang over 64
inputs each, including aliased and distinct pointers, two interacting
carried values and a store between reads. Both return values and
memory must agree. Disabling the planner tripped the activity check.

## R118 Multi-block loops

R117 reached 0.388% of SQLite's executed instructions. We kept the
same Fiat instruction costs and operand constraints and extended
the [planner](../../docs/LLVM.md#plan-across-multi-block-loop-edges)
to blocks in multi-block loops. The policy was fixed before running
the applications. Two backward sweeps pass latency estimates and
preferred registers through joins and backedges. Instructions stay
in their original blocks. The local control runs the same search
with both signals disabled.

| Application | Windows | Accepted | Reordered | Phi preferences | Homes honored | Extra ties | Alternative forms |
|---|---:|---:|---:|---:|---:|---:|---:|
| SQLite | 12,653 | 643 | 399 | 6,325 | 2,091 | 659 | 29 |
| Zstandard | 6,816 | 1,134 | 708 | 5,826 | 1,947 | 486 | 71 |

### Reach and actual work

One database under Callgrind reached 185 of 620 selected blocks.
Their 9,053,432 instructions accounted for 10.693% of the process
total. Other multi-block loop bodies accounted for 32.983%. As in
R117, coverage counts every executed instruction in a selected block.
It overstates the share that changed.

| SQLite variant | Process instructions | 64-bit register copies in ten functions | Stack accesses in ten functions |
|---|---:|---:|---:|
| Default | 84,802,929 | 4,440,354 | 9,568,676 |
| Local control | 84,747,351 | 4,286,379 | 9,777,205 |
| Across edges | 84,665,249 | 4,164,871 | 9,870,534 |
| Clang 23 -O2 | 60,425,223 | 1,591,080 | 4,589,857 |

R118 removed 137,680 executed instructions (0.162%) against default.
Passing information across edges removed 82,102 of those relative
to local planning. It also added 93,329 stack accesses in the R77
function set. Stack accesses include non-spill traffic. In a separate
72-pair comparison against the local control, the median runtime
ratio was 1.0159 (middle half 0.9764–1.0483, 29 wins). The local
model sees a dying source but lacks the full set of live registers
that the allocator must protect. Measure actual interference and
spill changes before increasing the search width.

### Native runtime and compilation

We used R117's Xeon Platinum 8573C protocol with its default backend
as the control. Each cell gives two separately measured paired medians.
The first run overlapped other builds. SQLite and Zstandard ran
72 pairs each per run on the same optimized bitcode. The codecs ran
48 pairs each using scalar bitcode against normal Clang source builds.

| Application | R118 / default | R118 / Clang 23 -O2 | Default / Clang | Text bytes, default to R118 |
|---|---:|---:|---:|---:|
| SQLite | 1.0100, 1.0100 | 1.3899, 1.2663 | 1.3734, 1.2522 | 1,302,333 to 1,302,221 |
| Zstandard | 1.0060, 0.9829 | 0.9833, 1.0176 | 0.9724, 1.0136 | 838,858 to 837,399 |
| LZ4 | 1.1065, 1.0708 | 1.1128, 1.1100 | 1.0464, 1.0472 | 82,670 to 82,414 |
| zlib | 1.0056, 1.0143 | 1.1077, 1.0803 | 1.0968, 1.0759 | 80,315 to 80,210 |

The first seven build pairs had median bitcode-to-object time ratios
of 1.081 for SQLite and 1.072 for Zstandard. We then skipped redundant
trials when dependencies forced the order or no input could donate a
register. Objects matched the original search byte for byte for SQLite,
all 28 Zstandard modules, LZ4 and deflate.c. In nine final pairs,
SQLite took 634.00 and 640.49 ms (paired ratio 1.063), Zstandard
341.76 and 357.32 ms (1.054). The final codec batch took 96.6 and
100.7 ms against Clang's 1,482 ms for 14 scalar bitcode modules.
Keep R118 opt-in. Higher coverage did not consistently improve runtime.

### Reproduction and checks

Use the R117 commands with 79a4f12 as the saved compiler,
`--joint-paths` in demand.py, `--joint paths` in codec.py and
`--joint=path-ranges` for coverage. Repeat the SQLite build with
`--joint=local-paths` for the local control. Link with the same driver
and compare the two executables in the 0 and 1 positions of
cfg_runtime.py with `--reuse --cycles 12`. Use sqlite_allocation.py
and the R77 ten-function list on each uncompressed Callgrind trace.

The x86-64 differential test generates 64 five-block natural loops
with a diamond, a side exit, two carried values plus a counter, and
loads and stores on potentially aliasing pointers. Clang and Fiat
agreed on the return value and memory for all 4,096 cases. Replacing
the pass with the local control failed the edge activity check.
Reporting ranges preserved object bytes.

## R119 Allocation replay

Can we keep the R118 copy savings without adding stack traffic?
Freeze the [allocation comparison](../../docs/LLVM.md#check-loop-plans-against-allocation)
before measuring applications. Neither mode consults execution traces.
Both evaluate the R118 windows together per x86-64 function using
Fiat costs and the allocator's actual interference and assignments.
The budget mode also limits the amount of IR eligible for replay.

| Input | Mode | Compared | Accepted | Spill vetoes | Text bytes (default → selected) |
|---|---|---:|---:|---:|---:|
| SQLite | priced | 178 | 41 | 13 | 1,302,333 → 1,301,725 |
| SQLite | budget | 116 | 29 | 4 | 1,302,333 → 1,301,901 |
| Zstandard | priced | 137 | 89 | 20 | 838,858 → 836,849 |
| Zstandard | budget | 36 | 21 | 4 | 838,858 → 838,602 |

Other rejections failed to lower estimated cost. Budget skipped 89
SQLite and 120 Zstandard functions. Predicted spill traffic precedes
stack-slot placement, promotion and folded reloads.

SQLite Callgrind counts for one process. Instructions cover the process.
Stack accesses (including non-spills) and 64-bit register copies cover
the same ten functions as R77.

| Build | Instructions | Stack accesses | Copies |
|---|---:|---:|---:|
| Default | 84,802,929 | 9,568,676 | 4,440,354 |
| R118 paths | 84,665,273 | 9,870,534 | 4,164,871 |
| Priced | 84,622,801 | 9,560,379 | 4,271,721 |
| Budget | 84,713,189 | 9,568,676 | 4,358,317 |
| Clang | 60,425,223 | 4,589,857 | 1,591,080 |

Priced avoided 310,155 stack accesses versus paths at the expense
of 106,850 copies. Against default it removed 168,633 copies and
8,297 stack accesses, reducing total instructions by 0.21%.
Only 47 of 156 selected blocks ran, accounting for 3,394,117
instructions (4.01% of execution, down from 10.69% with paths).

Native x86-64 on a shared Xeon Platinum 8573C, pinned to one CPU.
Median paired elapsed ratios, lower is better. Each SQLite and
Zstandard run used all six orders twelve times. Commas separate
independent runs. The codecs used eight cycles each. Use the R118
input protocol with Clang 23 -O2, including scalar bitcode for the
Fiat codec builds and ordinary source builds for Clang.

| Input | Priced/default | Priced/Clang | Budget/default | Budget/Clang |
|---|---:|---:|---:|---:|
| SQLite | 1.004, 0.989 | 1.371, 1.243 | 0.977, 1.002 | 1.327, 1.269 |
| Zstandard | 1.003, 0.989 | 0.987, 1.014 | 1.034, 1.018 | 1.093, 1.025 |
| LZ4 | 0.988 | 1.039 | 1.002 | 1.066 |
| zlib | 1.003 | 1.093 | 1.007 | 1.108 |

Directly against paths, priced won 47/72 SQLite pairs with median
0.9895 and middle half 0.9706–1.0069. Neither mode showed a
repeatable runtime advantage over default. Both stay opt-in.

Compilation wall time in ms, median per build and median paired ratio.

| Input | Mode | Pairs | Default | Replay | Ratio |
|---|---|---:|---:|---:|---:|
| SQLite | priced | 7 | 577.32 | 680.06 | 1.176 |
| Zstandard | priced | 7 | 290.67 | 397.70 | 1.395 |
| SQLite | budget | 9 | 564.33 | 609.36 | 1.066 |
| Zstandard | budget | 9 | 279.87 | 288.83 | 1.043 |

An earlier seven-pair budget run gave 1.063 and 0.924 respectively
under variable host load. The 14 codec modules took 103.8 → 144.7 ms
with priced and 98.2 → 101.8 ms with budget. Replaying whole functions
is expensive for the small fraction of execution affected. A next
experiment could recompute interference only for changed live intervals.

To reproduce, follow R118 with 04ecd15 as the previous build. Use
demand.py with `--priced` or `--budget`, codec.py with `--joint priced`
or `--joint budget`, and `--joint=priced-ranges` for coverage. Use
`--joint=paths` as the direct control in cfg_runtime.py. The final
build reproduced the timed SQLite and Zstandard object bytes in both
modes.

The object check generates 96 two-block loops with 4–25 live values
and overlapping candidate windows. Both modes matched Clang for
trip counts 0–31 (3,072 comparisons per mode). In unrestricted replay
93 functions won. Separately extracting the three rejected functions
gave byte-identical objects to default. Substituting paths for priced
failed the activity check.

## R120 Incremental loop allocation

R119 could run allocation three times per function. Can we get the
benefit at the point where the allocator already knows which registers
are free? The [incremental pass](../../docs/LLVM.md#repair-short-loop-intervals)
moves at most one neighbor per spill, then tries backward operand ties
on the same set of eligible blocks. It does no scheduling. The eligibility
rule and cost comparison use no application names or trace data.

| Bitcode | Short spills tried | Placed | Chains | Text bytes (default → hot) |
|---|---:|---:|---:|---:|
| SQLite | 489 | 9 | 159 | 1,302,333 → 1,301,677 |
| SQLite with R69 training | 200 | 2 | 93 | 1,333,981 → 1,333,597 |
| Zstandard | 499 | 43 | 237 | 838,858 → 837,881 |

Each placement displaced one neighbor. Ordinary local reuse and
promotion still follow. The placement count therefore overstates what
we can infer about final spills.

| SQLite build | Process instructions | Stack accesses | 64-bit copies |
|---|---:|---:|---:|
| Default | 84,802,929 | 9,568,676 | 4,440,354 |
| Hot spills only | 84,798,394 | 9,568,676 | 4,440,354 |
| Hot | 84,773,545 | 9,568,676 | 4,403,216 |
| Trained default | 83,430,085 | 9,020,906 | 4,411,518 |
| Trained hot | 83,402,753 | 9,020,906 | 4,389,400 |

Stack and copy counts cover the ten R77 functions. Only 27 of 129
selected blocks ran, accounting for 512,603 instructions (0.605%).
With profile metadata, 12 of 69 ran (305,646 instructions, 0.366%).
These are whole blocks containing a change. R119 priced reached 4.01%
with a different set of transformations. The incremental pass removed
37,138 register copies in the unprofiled sample, yet saved just 29,384
instructions across the process. The spill-only control accounted for
4,535 of those and made no difference to the ten functions' stack traffic.

Native x86-64 on a shared Xeon Platinum 8573C. R119 protocol, pinned
to one CPU, six permutations per cycle, 12 cycles for SQLite and
Zstandard and eight for the codecs. Each entry gives median paired
elapsed time ratios. Commas separate runs.

| Workload | Hot/default | Hot/Clang 23 -O2 |
|---|---:|---:|
| SQLite | 1.006, 0.989 | 1.313, 1.291 |
| SQLite with R69 training | 1.011 | 1.267 |
| Zstandard | 1.005, 0.957 | 1.000, 0.993 |
| LZ4 | 0.983 | 1.062 |
| zlib | 1.013 | 1.096 |

The middle half of paired ratios straddled parity on both SQLite
and Zstandard runs. LZ4 text size stayed at 82,670 bytes and zlib
fell from 80,315 to 80,251. No repeatable native win.

With other builds stopped, 11 compile pairs gave 579.84 → 602.81 ms
for SQLite (paired ratio 1.057) and 292.65 → 289.31 ms for Zstandard
(1.003). Earlier seven- and nine-pair runs under varying load gave
1.016 and 0.990 for SQLite, 0.995 and 0.943 for Zstandard. Trained
SQLite took 653.18 → 657.06 ms (1.010, seven pairs). The 14-module
codec batch took 107.1 → 132.7 ms versus 1,472 ms for Clang on
scalar bitcode in a single series. Keep the default. The first
question for a broader transformation is how many executed instructions
it could remove in the interpreter. Unselected multi-block loop blocks
in sqlite3VdbeExec alone still executed 23,224,253 instructions.

Reproduce with the R119 commands, saving 477be0c as the previous
compiler. Use demand.py with `--hot`, codec.py with `--joint hot`,
and `--joint=hot-ranges` for loop_coverage.py. For the ablation
replace `--joint=hot` with `--joint=hot-spills`. For trained SQLite
substitute [R69 profile bitcode](#r69-profile-guided-block-layout)
for all three builds and run the SQLite part of cfg_runtime.py.
The training and timed databases differ. Repeated builds matched
the timed SQLite and Zstandard objects byte for byte.

On LLVM 18 and 23, the 96 pressure loops matched Clang for all
3,072 inputs. Range reporting preserved the object. The same loops
behind a cold branch produced zero trials, zero chains and default
object bytes. Substituting the older chain pass failed the activity
check.

## R121 Executed interpreter regions

How much can existing Fiat choices save if selection knows which
SQLite opcode runs next? Freeze the 17 Fiat modes in
[sqlite_oracle.py](sqlite_oracle.py) before tracing. Several modes
emit identical objects. Include default in every minimum. Keep Clang
outside the search.

Use optimized SQLite 3.46.1 bitcode from the untrained R120 run.
Normalize internal calling conventions as in R68 and extract
`sqlite3VdbeExec`. Link each body with the same Fiat remainder and
driver. Clang 23 compiles the same IR with its middle-end passes
disabled. This split changes calling conventions and code placement.
Compare split builds to each other.

Trace a fresh database. Count instructions inside the interpreter
from just after a dispatch jump through the next dispatch jump.
Stop charging the last opcode at the next function entry. This
includes shared tails and excludes callees. It assumes this driver's
single thread and no recursive interpreter invocation. All 18 builds
returned the same SQL output and selected the same 330,299 opcodes
in order. We saw 82 distinct opcodes and 253 previous/current pairs.
The previous opcode is the last observed one, even across calls.

| Choice | Interpreter instructions | Saved vs. default |
|---|---:|---:|
| Default | 25,255,014 | 0 |
| Best whole function (`--cfg-regions`) | 25,039,562 | 215,452 |
| One mode per opcode | 24,960,025 | 294,989 |
| One per previous/current pair | 24,960,023 | 294,991 |
| Cheapest mode per individual visit | 24,960,018 | 294,996 |
| Clang body | 18,425,464 | 6,829,550 |

Only the whole functions are runnable. For the three hypothetical
rows keep the 405,818 default instructions outside dispatch, sum costs
within each group, then choose its cheapest Fiat mode. Assume free
transitions between incompatible register assignments and layouts.
Even perfect hindsight saves only 1.17% of default execution inside
the interpreter, or 4.32% of its instruction gap to Clang. This
limits what selecting among these measured alternatives can achieve.
New transformations could do better.

| Opcode | Visits | Default | Best Fiat | Clang |
|---|---:|---:|---:|---:|
| Column (94) | 43,445 | 8,594,603 | 8,461,773 | 5,660,864 |
| MakeRecord (97) | 13,058 | 3,210,764 | 3,136,448 | 2,357,701 |
| AggStep1 (163) | 34,587 | 1,697,472 | 1,697,472 | 1,239,651 |
| Next (39) | 26,496 | 1,457,180 | 1,430,694 | 1,059,750 |

Column accounts for 2,800,909 excess instructions even with its best
Fiat body. The R77 classifier gives these counts for its dispatch
intervals, including shared code.

| Column metric | Default | CFG regions | Clang |
|---|---:|---:|---:|
| Direct stack accesses | 2,877,847 | 2,877,847 | 941,523 |
| LEA | 789,249 | 789,249 | 166,186 |
| 64-bit register copies | 594,446 | 448,147 | 243,909 |

Direct stack accesses include non-spill data. Instruction counts alone
cannot say how many cycles a change will save.

### Native runtime

On a shared Xeon Platinum 8573C, run ten databases per process.
Check every output. The three-way comparison runs all six orders per
cycle. The first 72 pairs were unpinned. Two more runs pinned to CPU 2
used 120 and 72 pairs. CFG regions/default median ratios were 0.993,
0.994 and 0.976. The middle half straddled parity in each run.
Default/Clang-body ratios were 1.012, 1.026 and 1.032 with Fiat
compiling the rest. These comparisons do not measure all-Clang SQLite.

For the four-way comparison, rebuild the remainder once with Clang.
Keep the driver fixed. Run all 24 orders four times on CPU 2. The
first run overlapped other work on the VM. Repeat after tracing ends.
Each cell gives a paired elapsed-time ratio. The denominator changes
only the indicated part, except in the last row.

| Fiat / Clang | First | Repeat | Repeat middle half |
|---|---:|---:|---:|
| Interpreter, Fiat remainder | 1.079 | 1.015 | 0.989–1.040 |
| Interpreter, Clang remainder | 1.122 | 1.072 | 1.042–1.098 |
| Remainder, Fiat interpreter | 1.225 | 1.175 | 1.134–1.208 |
| Remainder, Clang interpreter | 1.282 | 1.227 | 1.197–1.265 |
| Both parts | 1.376 | 1.260 | 1.220–1.290 |

Switching the remainder had the larger effect in both runs. These
ratios include layout changes and interactions between the two
parts. They cannot be added to assign percentages of the gap. The
next useful experiment is to partition the remainder into groups of
related functions, swap each group and retime before selecting a new
optimization target.

### Reproduction

Use LLVM 23, GNU binutils, Valgrind 3.24, a static x86-64 C runtime,
and Capstone for `--inspect`. Run from the repository root. Set
`SQLITE_BC` to the optimized untrained bitcode and `SQLITE_SRC` to
the directory with sqlite3.h.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
python3 benchmarks/meaning/sqlite_oracle_check.py
python3 benchmarks/meaning/sqlite_oracle.py build/r121 \
  --build "$SQLITE_BC" --source "$SQLITE_SRC" --trace --inspect 94
taskset -c 2 python3 benchmarks/meaning/sqlite_oracle.py build/r121 \
  --cycles 12 --cross 4
```

The portable driver streams Lackey through sqlite_dispatch.cpp.
Each trace can take several minutes. Keep the resulting files together
with their executables. Each event row gives the opcode and executed
instruction count. The companion .pcs file records opcode, absolute
instruction address and visit count. The reader rejects missing events,
inconsistent totals and any difference in opcode order.

For the sweep we used a temporary local Valgrind instruction counter
to avoid streaming all memory traffic. We cross-checked against the
portable filter on default and Clang for opcode order and per-opcode
counts, on CFG regions for every event, and on default for Column's
PC histogram. The automated build reproduced all 18 executables byte
for byte. The fixture exercises both dispatch styles, checks the legacy
R72 output, and rejects reordered events with identical totals. Letting
Clang participate in the per-visit minimum failed the fixture.

## R122 SQLite call graph swaps

Where does the runtime gap outside `sqlite3VdbeExec` come from?
[sqlite_groups.py](sqlite_groups.py) uses the R121 untrained SQLite
3.46.1 bitcode. The interpreter, global data and driver stay fixed.
No production compiler path reads a profile or runs this tool.

### Partition and controls

Collect Callgrind instruction counts for one database with the Fiat
interpreter. Use the R121 split before any group extraction. Weight
each remaining function by its own Fiat instructions, excluding callees.
For each unordered pair, count dynamic calls in either direction.
Break ties by the number of direct call sites in the IR, then by name.
Ignore edges to the interpreter, to external functions and to self.

Merge the strongest edges first, limiting component weight to the
larger of the heaviest function and one eighth of total work. Pack
components in decreasing weight order into the lightest group. This
last step can exceed the merge limit. Groups can contain unrelated
functions. All 1,479 definitions participate, including cold functions.
The grouping uses no Clang timings.

Extract each group with llvm-extract and compile it with both Fiat
and Clang 23 -O2 with the LLVM middle end disabled. Give the two
sets of definitions distinct names. Link both copies into every
executable. Select each public binding with LLD's `--defsym`. Within
a group, references to its own definitions follow the renamed copy.
Check every binding and the remaining text symbol addresses against
the control. Reverse the two object positions in each group for a
second layout. Each layout has two controls and 16 single-group swaps.

Run on CPU 2 of a shared Xeon Platinum 8573C. Each process runs five
databases. Check the SQL output on every invocation. Shuffle all
36 labels together, then run the reverse order. The first measurement
uses 24 such pairs, the repeat 16 with a new seed. Pair elapsed times
within each round. Divide Fiat time by Clang time for the group being
tested, holding the other groups fixed. Pool the two layouts and both
directions (all other groups Fiat or all Clang). The ratios share
controls and cannot be added. Extraction changes linkage and both
bodies occupy space, so compare within a layout. R121's split-program
ratios have a different baseline.

| Group | Example functions | Definitions | Excess instructions | First | Repeat |
|---|---|---:|---:|---:|---:|
| 0 | sqlite3_str_vappendf, sqlite3VdbeSorterWrite | 211 | 2,120,591 | 1.030 | 1.004 |
| 1 | sqlite3BtreeTableMoveto, sqlite3GetVarint | 47 | 2,168,548 | 1.012 | 1.016 |
| 2 | checkTreePage, btreeParseCellPtr, getCellInfo | 44 | 2,478,815 | 1.027 | 1.024 |
| 3 | sqlite3VdbeRecordCompareWithSkip, vdbeSorterCompareText | 12 | 2,297,131 | 1.025 | 1.008 |
| 4 | sqlite3BtreeInsert, freeSpace, balance | 79 | 1,543,232 | 1.023 | 1.018 |
| 5 | vdbeSorterCompareInt, vdbeSorterSort | 201 | 2,104,440 | 1.010 | 1.009 |
| 6 | sumStep, substrFunc, sqlite3VdbeMemSetStr | 829 | 1,818,776 | 1.029 | 1.017 |
| 7 | sqlite3BtreeIndexMoveto, vdbeRecordCompareInt | 56 | 3,082,320 | 1.021 | 1.032 |
| Entire remainder | | 1,479 | 17,613,853 | 1.167 | 1.156 |

Every single group's middle half included parity on both runs. Group
7 had the largest instruction excess. No group reliably dominated
native time. Both runs produced identical partitions, instruction
counts and 36 byte-identical executables.

### A cross-group test

The excess counts come from the two R121 calibration binaries with
the same Fiat interpreter. In the remainder, Fiat executed 52,888,872
instructions and Clang 35,275,019. The R77 classifier found 6,051,265
extra 64-bit register copies, 3,053,267 extra LEAs and 2,543,812 extra
direct stack accesses. Counting push and pop separately found a
further 2,625,271 instructions of those two kinds above Clang.

Rank functions by excess 64-bit register copies plus push/pop count.
The smallest prefix covering half the net difference contains ten
functions (4,433,819 of 8,676,536). In decreasing order they are
vdbeRecordCompareInt, getCellInfo, sqlite3GetVarint, vdbeSorterCompareInt,
btreeParseCellPtr, sqlite3BtreeTableMoveto, vdbeCompareMemString,
vdbeSorterCompareText, sqlite3_str_vappendf and sqlite3BtreeIndexMoveto.

Rebuild with just this group and its complement, using 32 pairs of
orders per run. With two groups, swapping either side from opposite
backgrounds produces the same choice of bodies twice. Time each label
separately. Treat this as an exploratory test on the same workload.

| Group changed | First | Repeat | Repeat middle half |
|---|---:|---:|---:|
| Ten functions | 1.050 | 1.045 | 1.014–1.085 |
| Other 1,469 functions | 1.100 | 1.106 | 1.071–1.142 |
| Entire remainder | 1.151 | 1.160 | 1.119–1.196 |

The ten functions show a repeatable effect. Replacing whole bodies
also changes their branches, addressing and instruction scheduling.
The table cannot attribute that effect to register traffic alone.

Two examples suggest a testable next step. In the calibration trace,
getCellInfo saved four registers on each of 53,783 entries, even
though 21,278 took the early exit. Clang tested the condition before
saving any. sqlite3GetVarint saved three registers on 62,845 entries.
Its push/pop excess was 377,070. The two functions and
vdbeRecordCompareInt together account for 1,135,408 excess pushes
and pops. All three had zero difference in direct stack accesses as
classified by R77. Test whether preserving incoming ABI registers
and deferring callee saves until the first clobber can recover some
of this cost. Measure the effect across the whole workload.

### Reproduction

Use the R121 directory after `--cross`, with GNU binutils, matching
LLVM tools, LLD, Valgrind and Python Capstone. To prepare just the
binaries from scratch without tracing the interpreter, run the
following from the repository root with the R121 input paths.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object
PYTHONPATH=benchmarks/meaning python3 - "$SQLITE_BC" "$SQLITE_SRC" <<'PY'
import sys
from pathlib import Path
from sqlite_oracle import build, cross
base = Path("build/r121")
build(base, Path(sys.argv[1]), Path(sys.argv[2]))
cross(base, 1)
PY
python3 benchmarks/meaning/sqlite_groups_check.py
taskset -c 2 python3 benchmarks/meaning/sqlite_groups.py build/r122 \
  --base build/r121 --traffic
taskset -c 2 python3 benchmarks/meaning/sqlite_groups.py build/repeat \
  --base build/r121 --traffic --rounds 16 --seed 224
python3 benchmarks/meaning/sqlite_groups.py build/r122 --report --traffic
```

`groups.tsv` lists group, function and calibration weight.
`counts.tsv` gives executed counts and Fiat minus Clang differences.
`times.tsv` and `cohort/times.tsv` contain round, label and nanoseconds.
In `fc-f2`, `fc` is the object order and `f2` changes group 2 to Clang
on a Fiat background. The four columns before `pooled` are the two
backgrounds (Fiat, Clang) in each layout (fc, cf). The final two
columns are the pooled quartiles.
## R123 Argument homes and early returns

R122 found that ten functions accounted for half the excess 64-bit
register copies and pushes and pops in SQLite's non-interpreter code.
Can we reduce these costs using the ABI and the existing generated
instruction forms? The [x86-64 options](../../docs/LLVM.md#delay-frame-setup-on-early-returns)
use no function names or application profiles.

### Unsplit SQLite 3.46.1

Use the R120 untrained module, with the original calling conventions.
The following counts cover one database. The first column of numbers
covers the whole process. The other columns cover the 1,480 SQLite
definitions, including the interpreter, using the R122 classifier.

| Mode | Instructions | 64-bit copies | Push/pop | Direct stack accesses |
|---|---:|---:|---:|---:|
| Default | 84,802,929 | 9,270,324 | 6,238,568 | 10,540,764 |
| bind | 84,774,142 | 9,241,521 | 6,238,568 | 10,540,764 |
| entry | 84,373,802 | 8,857,780 | 6,238,568 | 10,540,764 |
| wrap | 84,568,364 | 9,248,936 | 6,067,880 | 10,540,727 |
| abi | 84,114,415 | 8,807,610 | 6,067,880 | 10,540,727 |

The combined mode removed 688,514 process instructions (0.81%).
It reserved 94 incoming registers, wrote 623 narrow arguments directly
to their homes and skipped 170 unused arguments. It moved 111 guards
ahead of 390 static callee saves. These are compile-time counts.

One function explains 170,224 of the 170,688 avoided pushes and pops.
In getCellInfo the generated 16-bit memory comparison reads offset 70
from RDI. The nonzero edge returns before saving RBX, RBP, R12 and
R13. The other edge saves them and builds the original frame. This
cut getCellInfo from 1,565,587 to 1,331,529 executed instructions.
The guard cannot handle sqlite3GetVarint's first load. Its byte
remains live on both paths and its exit stores a decoded value.

| Module | Default text | Combined text | Default ms | Combined ms | Paired compile ratio |
|---|---:|---:|---:|---:|---:|
| SQLite | 1,302,333 | 1,299,709 | 598.82 | 617.59 | 1.025 |
| Zstandard | 838,858 | 838,367 | 311.75 | 309.32 | 0.996 |

These are 11 paired batch builds after the other compiler jobs finished.
Earlier seven-pair runs under load gave ratios of 0.958 and 1.001.
All repeated builds matched the timed objects. Zstandard had 36
eligible guards and 154 static saves behind them.

### Native elapsed time

Pinned to CPU 2 on a shared Xeon Platinum 8573C. Ratios are medians
of paired elapsed times. Lower is better. SQLite and Zstandard used
all six orders of the three builds, 72 pairs under load and 96 after
the checks finished. Codec runs used 48 pairs each. Use Clang 23
-O2 on the same bitcode for SQLite and Zstandard. The codec comparison
uses scalar bitcode for Fiat and the ordinary Clang source build.

| Workload | Combined/default | Repeat | Combined/Clang | Repeat |
|---|---:|---:|---:|---:|
| SQLite | 1.011 | 1.031 | 1.293 | 1.256 |
| Zstandard | 0.999 | 1.002 | 0.993 | 1.008 |
| LZ4 | 1.026 | 1.044 | 1.076 | 1.118 |
| zlib | 0.993 | 0.995 | 1.098 | 1.086 |

LZ4 text fell from 82,670 to 82,446 bytes and zlib from 80,315 to
80,082. The 14-module batch took 97.4 → 126.2 ms under load and
94.6 → 93.5 ms on repeat. Clang took 1,705 ms on repeat for the
same scalar bitcode.

A separate SQLite comparison ran all 120 orders of the five Fiat
builds, five databases per process. Median ratios to default were
1.017 for bind, 0.994 for entry, 1.012 for wrap and 1.026 for abi.
The middle half included parity in each comparison. The combined
mode lost 77 of 120 pairs. Keep all four modes opt-in.

### Reproduction

Follow the R120 commands with b0086af saved as build/llvm-r122.
Use demand.py with `--abi abi`, then cfg_runtime.py with `--cycles 12`
and `--reuse --cycles 16`. For the controls pass `--abi bind`,
`--abi entry` or `--abi wrap`. Link each SQLite object with the
same driver. For the five-way comparison, warm up in default, bind,
entry, wrap, abi order. Iterate over itertools.permutations of that
list, checking the output of every run against default. For instruction
counts, run the R122 Callgrind command with one database per build.
Apply sqlite_groups.py's diagnose classifier to the names from the
full module including the interpreter. Use codec.py with `--joint abi
--previous build/llvm-r122 --cycles 8 --cpus x86_64`.

On LLVM 18 and 23 the object check compares 80 generated functions
with Clang on 64 inputs each per mode. It covers all ten integer
predicates, four widths, argument and memory tests, both branch
directions, shared return phis, and a call on the framed path.
A store before the test and a load used again after the test both
produced default object bytes in wrap mode. Forcing all modes
through entry alone failed the activity checks.

## R124 Function placement controls

Does changing function addresses explain why R123 sometimes ran slower
after deleting instructions? Placement alone moved LZ4 time by several
percent. SQLite showed no consistent gain from matching addresses.
Keep `--joint=abi` opt-in. The experiment changes no production defaults.

### Paired builds

We used LLVM 23 and pinned the drivers to one Xeon Platinum 8573C
logical CPU on a shared host. The two ordinary SQLite objects matched
R123 byte for byte. Changing from default to abi moved 1,477 of 1,480
SQLite entries and 48 of 53 LZ4 entries in the linked programs.

For each function, placement.py reserves the larger body size rounded
up to 16 bytes. Both builds use the same slots. Four builds per mode
shift the whole module by 0, 16, 32 or 48 bytes. The script checks the
linked addresses, each function's raw object bytes against its own
natural build before relocation, and driver output. Relocation fields
can differ after linking. Matching entries still allows changes inside
a function and in other parts of the binary.

Each cell gives the median paired abi/default runtime in two runs
(32 and 48 pairs). Lower is faster. Each round shuffles layouts and
randomizes which binary goes first. The next round reverses the order.
SQLite measures elapsed time for three databases including startup.
LZ4 measures process CPU time for 256 round trips of the 64 KiB codec
input. Its driver uses the system static zlib for validation only.
That changes the link from R123's full codec comparison.

| Placement | SQLite | LZ4 |
|---|---|---|
| Natural | 1.012 / 1.011 | 0.986 / 1.015 |
| +0 | 1.012 / 0.976 | 0.991 / 1.015 |
| +16 | 1.007 / 1.017 | 1.038 / 1.010 |
| +32 | 1.002 / 0.972 | 0.978 / 1.006 |
| +48 | 0.995 / 1.007 | 1.018 / 1.048 |

All SQLite interquartile ranges included 1. At +0 Callgrind counted
78,079,772 → 77,391,225 instructions in SQLite symbols. Executed jump
instructions straddling a 32-byte boundary fell from 936,594 to 880,807.
The interpreter alone had 25,190,934 instructions and 299,027 such
jumps in both builds. A boundary count measures placement. It cannot
tell us how often the frontend stalled.

### Moving one function

Over 64 timed LZ4 round trips plus warmup, the three LZ4 functions
executed 28,641,990 → 28,641,600 instructions. The compressor
LZ4_compress_fast_extState accounted for 19.12 million. Its body
shrank from 8,102 to 8,086 bytes. With entries fixed at +0 the
busiest loop moved from 0x2304f0 to 0x2304e0. Both heads executed
380,120 times. The six instructions through the backedge were identical
after normalizing targets. llvm-mca with `-mcpu=sapphirerapids
-iterations=100` estimated 130 cycles and 700 uops for either sequence.
This models the repeated instruction dependencies and omits fetch
alignment and branch prediction.

We moved just that abi function forward 16 bytes into its spare space.
This restored the loop address while keeping all 52 other LZ4 entries
fixed. We compared against the original abi placement with identical
pre-link bodies. Two runs of 80 pairs per phase gave these results.

| Phase | Shifted / original abi | Shifted wins |
|---|---|---|
| +0 | 1.009 / 0.990 | 35 / 47 |
| +16 | 0.985 / 0.968 | 50 / 58 |
| +32 | 0.992 / 1.011 | 44 / 38 |
| +48 | 0.971 / 0.965 | 57 / 61 |

At +48 the middle halves were 0.932–1.017 and 0.938–1.000.
The effect depends on starting placement. Moving the compressor also
moves its other blocks and changes call displacements. These timings
cannot isolate a particular loop, cache or predictor. Next compare
changes across layouts and reserve a fixed window around a single
loop before attributing a gain to its instruction schedule.

### Reproduction

Use the unprofiled full.bc from sqlite.py (SQLite 3.46.1). Set
SQLITE and LZ4 to the SQLite amalgamation and LZ4 source directories.
Use a fresh directory for each control sweep. Keep the same compiler,
driver and linker for the shifted run. The script prints every sample.

```sh
make CXX=clang++ LLVM_CONFIG=llvm-config build/llvm-object build/llvm-placement
clang -O2 -fno-vectorize -fno-slp-vectorize -emit-llvm -c "$LZ4/lib/lz4.c" -o lz4.bc
p=benchmarks/meaning/placement.py
for seed in 124 125; do
  pairs=16
  if [ "$seed" = 125 ]; then pairs=24; fi
  d=build/placement-$seed
  taskset -c 2 python3 "$p" sqlite "$d" full.bc "$SQLITE" --seed "$seed" --pairs "$pairs"
  taskset -c 2 python3 "$p" lz4 "$d" lz4.bc "$LZ4/lib" --seed "$seed" --pairs "$pairs"
  taskset -c 2 python3 "$p" lz4 "$d-shift" lz4.bc "$LZ4/lib" --seed "$seed" --pairs 40 \
    --control "$d" --match-end LZ4_compress_fast_extState
done
for kind in sqlite lz4; do
  set -- 1
  if [ "$kind" = lz4 ]; then set -- 64 --lz4-only; fi
  for m in 0 1; do
    b=$d/$kind-0-$m
    valgrind --tool=callgrind --dump-instr=yes --compress-pos=no --compress-strings=no \
      --callgrind-out-file="$b.call" "$b" "$@"
  done
  python3 "$p" "$kind" "$d" --report
done
```

The optional report uses Python Capstone. It prints the ten busiest
functions with executed instructions, jumps crossing 32 bytes, one
most visited PC and its count. To repeat the scheduling check, take
the first six instructions at the reported compressor PC with objdump
in AT&T syntax, strip addresses, replace both branch targets with a
local label at the end and pipe the result to llvm-mca.

## R125 Paired iterations across placements

**Leave pairing off.** A scan took 47% less time at its natural
address. At three of four controlled placements it saved less than
3%. None of the codecs cleared the 5% runtime gate across placements.

### What the solver found

We chose a structural experiment. Duplicate a short iteration, keep
the side exit in each copy and replace the first conditional backedge
with a forward exit. This removes about half the taken backedges on
long runs. The CPU still executes both condition tests per iteration.

tools/llvm_backedges.py probes short and near branches in lib/x64.fi,
reads their costs and symbolically executes their meanings. For each
of 16 backedge conditions it finds an exit at equal or lower cost.
Z3 ruled out equal decisions for the original and replacement over
all assignments of the five relevant flag bits. Both forms preserve
the flags, registers and memory. The solver discovered the branch
mapping. We supplied the two-iteration shape and the size limit.

A first-iteration side exit still leaves at the same instruction.
Otherwise the inverted branch falls through exactly when the original
repeats. The copy starts with that same machine state and executes the
same accesses in order. Its backedge returns to the original header.
Odd trip counts need no speculative read. This argument assumes the
emitter duplicates the right bytes and repairs the edges correctly.
We tested those steps separately. The SMT check covers the branch
mapping alone.

The x86-64 experiment accepts contiguous one- or two-block loops up
to 32 bytes before shortening with at most one conditional side exit.
It skips calls, relocations, tables and unresolved layout choices in
the body. Pair before the exit's parallel copy. Our initial attempt
after the copy missed the scan entirely. The earlier R124 placement
hook also changed some Zstd bodies while building a padded module.
The harness rejected it. We now assign slots after resolving local
branches and tables, then move text symbols and relocation sites.
Every controlled build passed both the function byte comparison
before relocation and the linked entry address check.

### Measurements

LLVM 23.1.8 on a shared Xeon Platinum 8573C, pinned to one logical
CPU. Median paired time ratios below 1 favor pairing. Each cell uses
24 pairs in shuffled order with every second round reversed.

| Workload | Natural | +0 | +16 | +32 | +48 |
|---|---:|---:|---:|---:|---:|
| Equal 512-word scan | 0.527 | 0.535 | 0.971 | 0.995 | 0.976 |
| LZ4 1.10.0 | 1.132 | 1.070 | 0.958 | 1.045 | 0.975 |
| zlib 1.3.1 | 0.993 | 1.014 | 1.014 | 1.014 | 1.014 |
| Zstandard 1.5.7 | 1.011 | 1.026 | 1.018 | 1.008 | 0.989 |

The scan's natural and +0 entries coincide. Default took 386 ns at
the natural address and 209–212 ns at the three shifted entries.
Paired took 203–210 ns across all five builds. A single natural
comparison would have greatly overstated the gain. The test checks
every length from 0 to 512 and every first mismatch plus equality.
The left buffer ends at a protected page. Flipping the first forward
exit back to its original condition caused a fault in this test.

We linked 38 scalar bitcode modules into one module before either
backend ran. Pairing changed 122 of 641 functions at 294 sites.
Function bodies grew from 994,726 to 1,001,572 bytes (+0.69%).
Every variant matched Clang's compressed streams for three input
patterns at 14 lengths per codec and decoded them correctly. Timing
uses 64 KiB of mostly periodic data, 256 round trips each for LZ4
and Zstd and 12 for zlib. This measures whole codec calls on one
input distribution. It cannot establish the speed of each inner loop.

In a second comparison we ran all six orders of default, paired and
Clang four times at natural addresses. Median paired ratios to Clang
were 1.785 / 0.937 for scan, 1.149 / 1.255 for LZ4, 1.103 / 1.064
for zlib and 1.687 / 1.736 for Zstd. Clang compiled identical scalar
bitcode with LLVM optimization passes disabled. These numbers exclude
the C frontend and link time.

A repeat gave 1.122 / 1.292 for LZ4, 1.060 / 1.083 for zlib and
1.704 / 1.718 for Zstd. The small zlib gain changed sign.

Eight alternating builds of the combined module took 354.9 ms default
and 353.7 ms paired at the median. A six-order comparison overlapped
local checks (524 / 438 / 5,309 ms for default, paired and Clang).
Repeating after those checks gave 349 / 344 / 4,802 ms. Pairing stayed
within the 5% overhead budget. Its 14.0× advantage missed the 15×
target on this linked module. Stop here. The experiment gives no
reason to enable generic pairing or to build a larger schedule search.

### Reproduction

Use Linux x86-64, Python Z3 and the LLVM 23 tools on PATH. Set LZ4,
ZLIB and z to the source roots. Use a fresh directory. R55's Zstd
flags include intrinsics. Omit its example mains. llvm-link may warn
about the vendor field in the Linux x86-64 triples.

```bash
make build/fiat build/llvm-object build/llvm-placement CXX=clang++ LLVM_CONFIG=llvm-config
python3 tools/llvm_backedges.py | cmp - benchmarks/meaning/backedges.h
d=$(mktemp -d)
mkdir "$d/bc"
flags=(-O2 -fno-vectorize -fno-slp-vectorize -emit-llvm -c)
for src in "$LZ4/lib/lz4.c" "$ZLIB"/{adler32,compress,crc32,deflate,infback,inffast,inflate,inftrees,trees,uncompr,zutil}.c; do
  clang "${flags[@]}" "$src" -o "$d/bc/$(basename "$src" .c).bc"
done
for src in "$z"/lib/{common,compress,decompress}/*.c; do
  clang --target=x86_64-linux-gnu "${flags[@]}" -static -fno-pic -I"$z/lib" \
    -DZSTD_DISABLE_ASM=1 -DZSTD_LEGACY_SUPPORT=0 -DZSTD_TRACE=0 \
    -DXXH_NAMESPACE=ZSTD_ -DDYNAMIC_BMI2=0 -DXXH_VECTOR=0 \
    "$src" -o "$d/bc/$(basename "$src" .c).bc"
done
LC_ALL=C
llvm-link "$d"/bc/*.bc -o "$d/all.bc"
clang "${flags[@]}" -fno-unroll-loops benchmarks/meaning/paired_scan.c -o "$d/scan.bc"
p=benchmarks/meaning/paired_loops.py
taskset -c 2 python3 "$p" "$d/scan" "$d/scan.bc"
taskset -c 2 python3 "$p" "$d/out" "$d/all.bc" "$LZ4/lib" "$ZLIB" "$z/lib"
```

## R126 Fixed integer vectors

Can we select packed integer operations from the ISA models and keep
scalar compilation fast? Yes for small load/compute/store expressions.
The direct arithmetic patterns did **not** fire in the three codec
libraries. The compiler can now execute their vectorized bitcode through
scalar expansion and the existing byte-mask path.

### Discovery and validation

The [selector](../../docs/LLVM.md#select-fixed-integer-vectors) matches
19 operation families at four element widths. We chose the LLVM
expression shapes, input/output registers and memory wrappers. The
miner chose the register instructions using symbolic equality and
cost. It found 31 SSE2, 40 AVX2 and 71 NEON operation/width entries.
These counts include one machine instruction covering several widths.

The SSE and NEON forms use executable meanings. AVX2 uses the
`@prove words` models from x64-ext. The costs for 43 SSE and 121 NEON
rules came from LLVM 23.1.8 scheduling models. Regenerating the two
ISA files from XED and Arm XML reproduced the annotated files exactly.

The test runs 84 functions per target across the lane widths and adds
a two-copy overlap case. It exercises both enabled and disabled
selection, unaligned pointers, partial overlap, exact aliasing and
disjoint buffers. Each function runs on 64 inputs. Every output byte
matched Clang, including the surrounding buffer. We ran x86-64
natively and AArch64 under QEMU. The separate broadcast and reduction
cases exercise scalar expansion. Changing the expected SSE2 coverage
from 31 to 30 failed the activity check.

### Placement controls

The kernel adds two unaligned 4 KiB arrays of bytes, wrapping at 256.
Each process checks the output after 10,000 calls. We ran all six
orders of scalar Fiat, packed Fiat and Clang twice per placement.
We matched scalar and packed function entries and checked each
pre-link body against its natural build. Clang used one fixed layout.
The host was a shared Xeon Platinum 8573C with the test pinned to
one logical CPU.

| Form | +0 | +16 | +32 | +48 | Packed ns per call | Clang ns per call |
|---|---:|---:|---:|---:|---:|---:|
| SSE2 | 14.58× | 13.52× | 14.17× | 13.43× | 204–224 | 116–124 |
| AVX2 | 26.38× | 25.11× | 24.97× | 27.36× | 117–125 | 114–121 |

The speedups compare against Fiat expanding the same vector IR one
lane at a time. R125 rejected this operation. These figures say
nothing about discovering loops in scalar input. Clang can also
unroll the loop when compiling the IR.

### Vectorization-enabled codecs

We used LLVM 23.1.8 with vectorization enabled on all 38 translation
units of LZ4 1.10.0, zlib 1.3.1 and Zstandard 1.5.7 from R125.
All emitted independently without a Clang fallback. Compressed
streams matched Clang and round trips reproduced every input.
At natural placement the default backend took 1.264×, 1.127× and
1.700× Clang time respectively (24 alternating pairs, separately
compiled objects). The workload used R125's 64 KiB input and repeat
counts. The default retained the existing 105 byte masks. Larger
graphs, constants, splats and intermediates with multiple consumers
limit direct matches.

On the combined module the default and `--no-packed` objects were
identical. The optional `--packed-copies` selected 1,029 transfers,
changing 66 of 641 functions. Function bodies fell from 1,180,622
to 1,094,210 bytes. Median paired time ratios versus `--no-packed`
across 24 pairs per placement follow. Values above 1 mean slower.

| Codec | Natural | +0 | +16 | +32 | +48 |
|---|---:|---:|---:|---:|---:|
| LZ4 | 1.006 | 1.142 | 0.966 | 1.151 | 0.999 |
| zlib | 1.011 | 1.017 | 0.980 | 1.029 | 1.002 |
| Zstd | 0.999 | 1.002 | 1.017 | 1.030 | 0.988 |

Keep grouped copies opt-in. Two LZ4 placements lost more than 14%.
For the linked module, median bitcode-to-object time over all six
compiler orders was 443 ms with scalar expansion, 408 ms with
packed copies and 5,750 ms with Clang's backend (13.0× and 14.1×).
These timings exclude parsing C, llvm-link, linking ELF and discovery.

For the scalar regression check we alternated ten pairs of R125
and R126 on R125's scalar codec bitcode and R120's unprofiled
SQLite bitcode. Both objects matched R125 byte for byte. The
median paired compile-time ratios were 1.046 and 0.972. These
are measurements on one shared machine.

### Reproduction

Use the R125 sources, including the same 26 Zstd translation units.
Keep the LLVM tools and QEMU on PATH. Set CROSS to the cross toolchain
prefix containing aarch64-linux-gnu. Skip --avx on CPUs without AVX2.

```bash
make build/fiat build/llvm-object build/llvm-placement CXX=clang++ LLVM_CONFIG=llvm-config
python3 spikes/llvm_simd_check.py --avx --arm --cross "$CROSS"
taskset -c 2 python3 benchmarks/meaning/simd.py
d=$(mktemp -d)
mkdir "$d/bc"
for f in "$LZ4/lib/lz4.c" "$ZLIB"/{adler32,compress,crc32,deflate,infback,inffast,inflate,inftrees,trees,uncompr,zutil}.c "$z"/lib/{common,compress,decompress}/*.c; do
  base="$d/bc/$(basename "$f" .c)"
  clang -O2 -fno-pic -static -I"$z/lib" -DZSTD_DISABLE_ASM=1 -DZSTD_LEGACY_SUPPORT=0 \
    -DZSTD_TRACE=0 -DXXH_NAMESPACE=ZSTD_ -DDYNAMIC_BMI2=0 -DXXH_VECTOR=0 \
    -emit-llvm -c "$f" -o "$base.bc"
  build/llvm-object tools/llvm_covers.json "$base.bc" "$base.o"
done
link=(clang -O2 -static -fuse-ld=lld -DPAIR_CODECS -I"$LZ4/lib" -I"$ZLIB" -I"$z/lib" benchmarks/meaning/codec.c)
"${link[@]}" "$d"/bc/*.o -o "$d/fiat"
"${link[@]}" "$d"/bc/*.bc -o "$d/clang"
"$d/fiat" > "$d/out"
"$d/clang" > "$d/ref"
cmp "$d/out" "$d/ref"
llvm-link "$d"/bc/*.bc -o "$d/all.bc"
taskset -c 2 python3 benchmarks/meaning/paired_loops.py "$d/outdir" "$d/all.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --packed --seed 126
```

For separate-object timing alternate `"$d/fiat" 1` and `"$d/clang" 1`
on the same CPU, reversing the order every other pair. Each prints
three CPU times in microseconds per round trip, in table order.

## R127 SSE2 subtraction regions

On the same vectorized bitcode as R126, zlib round trips took
4.5–7.5% less time at the four controlled placements over two runs.
The smallest reduction missed R125's 5% gate. Use `--simd-regions`
to try the pass. It stays off by default.

### What was supplied and what was discovered

We chose unsigned saturating subtraction after inspecting the
remaining scalar expansions in LZ4 and zlib. We supplied a search
shape, two lane widths, a small constant set and the load, broadcast
and store adapters. This is a workload-guided experiment.

`tools/llvm_simd_regions.py` reads R126's SSE2 meanings and costs.
Z3 identifies wrapping arithmetic, bitwise operations and comparisons.
The search can transform both inputs with a common constant, build
two expressions in either operand order and combine them. It tests
49 input pairs per width. Eight candidate expressions survived at
each width. The winning plans add the high bit to both operands,
compare the results as signed lanes, subtract them and mask the
difference. The generated `psubusw` rule has a test property but
lacks the executable meaning and cost required for admission.

The allocator shares identical subexpressions and counts remaining
uses. It overwrites a dead first operand and copies a live one to the
first free XMM register. It pins both results through the last read.
Ranking minimizes micro-ops, dependency depth, then registers. The
copy charge of one cycle and one micro-op comes from
`echo 'movdqa %xmm1,%xmm2' | llvm-mca -mcpu=skylake -instruction-info`
on LLVM 23.1.8. The single output costs six micro-ops and uses three
registers. Two outputs share the transformed scalar and need eleven
micro-ops and five registers. These counts exclude setup and transfers.
Allocation is local to the region. The function allocator reserves
the resulting scratch mask.

Z3 checks all 128 bits of each output after allocation, with register
copies modeled as exact transfers. A separate proof checks narrowing
after wide subtraction. Truncating the scalar first fails, for example
when subtracting 65536 from 1. Clamping it to 65535 first works.
The solver runs offline. Fiat assembles the register sequences once.
The adapter and encoded bytes rely on differential tests. All 1,280
cases matched Clang and the scalar path with LLVM 18 and 23, including
overlap, unaligned buffers and an intervening write. Changing a
generated AND to OR in a test object made the comparison fail.

### Whole-codec results

Run R126's linked 38-module experiment with 256 KiB inputs to exercise
zlib window slides. The LZ4 single-buffer test does not force streaming
renormalization. Four single regions in zlib and two paired regions
in LZ4 changed five of 641 function bodies. Combined body bytes fell
from 1,180,622 to 1,178,649. Zstd had no matches. All streams matched
Clang and decoded correctly across three patterns and 14 lengths.

Each cell gives the median paired time ratio with regions enabled
relative to the same build with regions disabled. We ran 24 pairs
per placement on one pinned x86-64 CPU. Both builds had identical
function entry addresses at each controlled offset.

| Seed | Codec | Natural | 0 | 16 | 32 | 48 |
|---|---|---:|---:|---:|---:|---:|
| 127 | LZ4 | 1.031 | 0.998 | 0.992 | 0.991 | 1.007 |
| 127 | zlib | 0.944 | 0.945 | 0.925 | 0.952 | 0.953 |
| 127 | Zstd | 0.975 | 0.996 | 1.019 | 1.008 | 0.997 |
| 1127 | LZ4 | 0.989 | 0.999 | 1.012 | 1.011 | 0.989 |
| 1127 | zlib | 0.942 | 0.929 | 0.941 | 0.955 | 0.942 |
| 1127 | Zstd | 0.970 | 0.999 | 1.002 | 1.022 | 1.011 |

Natural placement against Clang on identical optimized bitcode,
with further LLVM IR passes disabled, gave these paired ratios.
Each run balances the six execution orders four times.

| Codec | Control | Regions | Repeat control | Repeat regions |
|---|---:|---:|---:|---:|
| LZ4 | 1.073 | 1.061 | 1.088 | 1.108 |
| zlib | 1.098 | 1.037 | 1.135 | 1.078 |
| Zstd | 1.750 | 1.730 | 1.719 | 1.706 |

The repeat's final six-order compilation comparison measured 406 ms
control, 412 ms with regions and 5,332 ms Clang. That is 1.6% overhead
and 12.9× faster than Clang, short of 15×. The first run's final
compile comparison overlapped the repeat's setup and was discarded.
Compilation excludes offline search, frontend and linking.

We also alternated ten builds per input against the saved R126 binary
on a Xeon Platinum 8573C. Median paired compile-time ratios with
regions enabled were 1.009 on the vectorized codecs, 1.022 on R125's
scalar codecs and 1.013 on SQLite. Both scalar objects matched R126
byte for byte. These measurements cover bitcode to object.

To reproduce, follow R126 through llvm-link and run

```sh
for seed in 127 1127; do
  taskset -c 2 python3 benchmarks/meaning/paired_loops.py "$d/r$seed" "$d/all.bc" \
    "$LZ4/lib" "$ZLIB" "$z/lib" --regions --seed "$seed"
done
```

## R128 Saturating arithmetic

Can a direct instruction displace a synthesized sequence through
its meaning and cost alone? We added signed and unsigned saturating
addition and subtraction for 8- and 16-bit SSE2 lanes. The generator
uses the existing lane properties to build executable meanings.
Fiat and llvm-mc supplied the instruction fixtures for llvm-mca.
LLVM 23.1.8's Skylake model reports one cycle and one micro-op for
all eight forms. These are scheduling estimates. NEON's sticky QC
flag falls outside the pure two-register contract.

The direct selector now has 39 SSE2 matches. In the region search,
each direct candidate must also match the target on symbolic inputs.
The 16-bit search admitted nine candidates. The 32-bit search still
had eight. The allocator reserves only the registers the winner uses.

| Outputs | R127 arithmetic | R128 arithmetic | XMM registers |
|---|---:|---:|---:|
| One 16-bit vector | 6 instructions | 1 | 3 → 2 |
| Two 16-bit vectors | 11 instructions | 2 | 5 → 3 |

The new plans also omit the constant broadcast. As a control, we
changed the cost of the direct winner to 20 cycles and 20 micro-ops
in memory and reranked the same trees. Both switched back to R127's
plans. The 32-bit cases retained their synthesized sequences at
the original costs.

Z3 proved all eight new lane meanings against a widened arithmetic
reference. Each passed 64 execution cases and detected all five
observable mutations. We tested direct selection and scalar fallback
with LLVM 18 and 23 on SSE2, AVX2 and NEON, including unaligned
and overlapping buffers. The region test also matched all 1,280 cases.
The native measurements below use x86-64 only.

### Codec comparison

We used R127's linked module and 256 KiB round trips on a Xeon
Platinum 8573C. Six regions matched. The first comparison enables
regions against R128's default scalar expansion for these operations.
The second enables regions on both R127 and R128 to isolate the
direct replacement. It changed three of 641 functions, shrinking
combined body bytes from 1,178,649 to 1,178,457. All compressed
streams matched Clang and decoded correctly. Each placement uses
24 pairs with reversed execution order and identical function
entry addresses between the two Fiat builds.

Median ratios below divide R128 time with regions by the control
in the first column. Lower is faster.

| Control | Codec | Natural | 0 | 16 | 32 | 48 |
|---|---|---:|---:|---:|---:|---:|
| Default | LZ4 | 0.995 | 1.003 | 1.003 | 0.979 | 0.995 |
| Default | zlib | 0.944 | 0.906 | 0.910 | 0.900 | 0.948 |
| Default | Zstd | 1.021 | 0.994 | 1.002 | 0.993 | 1.012 |
| R127 regions | LZ4 | 1.013 | 1.032 | 0.968 | 0.986 | 1.006 |
| R127 regions | zlib | 1.010 | 0.982 | 0.985 | 0.979 | 0.973 |
| R127 regions | Zstd | 1.026 | 0.981 | 1.014 | 1.010 | 0.975 |

Repeating the first comparison on the same executables with seed
2128 gave zlib ratios of 0.955 natural and 0.930, 0.904, 0.930 and
0.913 at the four offsets. All controlled placements cleared 5%
against scalar expansion twice. Natural placement fell short on
the repeat. Keep the region transform opt-in pending a second input
distribution. Plain two-load saturation uses the default selector.

Replacing the synthesized arithmetic saved 1.5–2.7% in the controlled
zlib medians. All four interquartile ranges included 1.0 and natural
placement lost 1%. Most of the improvement over scalar code already
came from R127. The experiment gives no evidence of a general speedup
for LZ4 or Zstd.

With natural placement we balanced all six execution orders of both
Fiat builds and Clang four times. Clang compiled the same optimized
bitcode with additional IR passes disabled. The table reports median
paired ratios to Clang within each comparison.

| Comparison | LZ4 | zlib | Zstd |
|---|---:|---:|---:|
| Default | 1.097 | 1.159 | 1.763 |
| Regions in the same run | 1.096 | 1.061 | 1.751 |
| R127 regions | 1.104 | 1.025 | 1.700 |
| R128 regions in the same run | 1.086 | 1.026 | 1.714 |

Bitcode-to-object medians for default, regions and Clang were 430,
429 and 5,533 ms. In the second run R127, R128 and Clang took 444,
459 and 6,578 ms. Both runs stayed within 5% compile overhead and
below the 15× compile speed target. Other checks ran on a separate
CPU during part of the experiment.

To reproduce, save the R127 build directory with its shared library
as `$old`. Follow R126 through llvm-link, then run these commands
from R128.

```sh
taskset -c 2 python3 benchmarks/meaning/paired_loops.py "$d/default" "$d/all.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --regions --seed 128
taskset -c 2 python3 benchmarks/meaning/paired_loops.py "$d/previous" "$d/all.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --region-baseline "$old" --seed 1128
```

## R129 Executed vector coverage

**The main Zstd win came from scalar code.** On the R128 workload,
x86-64 leading-zero scans cut Zstd round-trip time by 14–19% across
four controlled placements. Vector grouping alone changed the same
medians by less than 2%. We enabled the scan and left grouping opt-in.

### What actually ran

We linked a driver for one 256 KiB Zstd round trip and collected
QEMU user-mode translation block dispatches with chaining disabled.
We counted guest instructions by block frequency and joined their
addresses to objdump output for functions defined in the codec
object. This excludes the driver and libc. QEMU provided counts.
All timings below came from native execution.

| Build | Guest instructions | Instructions naming a vector register | ZSTD_buildSequencesStatistics | ZSTD_splitBlock |
|---|---:|---:|---:|---:|
| Clang | 4,742,754 | 123,132 | 197,546 | 80,930 |
| R128 | 9,364,306 | 9,855 | 2,089,637 | 317,735 |
| Vector grouping | 9,202,078 | 123,901 | 2,089,637 | 224,615 |
| Scan only | 7,236,077 | 10,060 | 296,208 | 317,735 |
| Both | 7,073,849 | 124,106 | 296,208 | 224,615 |

Counting XMM, YMM and ZMM operands includes transfers and spills.
R128's 9,855 references were MOVQ instructions in ZSTD_encodeSequences.
The vector option enabled the existing copy pass at 1,029 static
sites and found two new paired arithmetic regions. In
ZSTD_decompressSequences it executed 78,966 MOVDQU instructions.
In ZSTD_splitBlock it executed 11,520 MOVDQU and 3,840 PADDD,
matching Clang's counts there. HIST_count_parallel_wksp still ran
347,078 instructions with no vector registers. Clang used 138,061
instructions including 8,880 vector-register instructions there.
The experiment bundles copies with grouping, so its timing cannot
isolate the two new groups. It also leaves a large scalar deficit
in ZSTD_encodeSequences and ZSTD_decompressSequences.

### Discovery and proof boundaries

We supplied six binary operation classes and three shapes after
inspecting the IR. These are a pair of independent operations, two
outputs sharing their right operand and a chain with one stored
result. The generator searches executable SSE2 meanings and both
operand orders. It rejects destructive writes to live sources and
ranks choices by modeled micro-ops and dependency depth from
`@cost`. Z3 checks the primitive and replays both writes on symbolic
registers, checking each live output. Twenty-one operation and width
matches yield 63 schedules. Memory order, instruction encoding and
matching rely on separate tests. The differential suite includes
intervening writes, unaligned addresses and overlapping outputs.

The trace led us to three scalar ctlz sites in the statistics loop.
The existing total lowering expanded each into a long shift and
compare sequence. For LLVM's zero-poison variant we supplied the
BSR/XOR shape. The generator solves the immediate on a probe and
proves the composition from x64.fi over every nonzero input at each
width. Both operations may clobber flags. Zero may leave BSR's
destination undefined, so the total operation keeps its old cover.
The combined module has 259 eligible sites.

### Native results

One Xeon Platinum 8573C core, R126's linked 38-module bitcode,
R128's 256 KiB input and 24 trials per placement. The harness
randomizes the order and reverses each trial in the next. All
controlled builds had identical function entry addresses and
unchanged bodies within each mode before relocation. Every build
matched Clang's streams and passed decompression for three input
patterns at 14 lengths. Only the mostly periodic input was timed.

| Zstd time / R128 | Natural | 0 | 16 | 32 | 48 |
|---|---:|---:|---:|---:|---:|
| Vector grouping | 0.997 | 1.009 | 1.018 | 1.002 | 1.005 |
| Scan only | 0.812 | 0.812 | 0.816 | 0.860 | 0.818 |
| Both | 0.820 | 0.805 | 0.784 | 0.814 | 0.786 |

Natural placement includes a Clang control built from the same
optimized bitcode with additional IR passes disabled. Each column
reports its own median of paired ratios.

| Build | LZ4 / Clang | zlib / Clang | Zstd / Clang | Body bytes | Compile ms |
|---|---:|---:|---:|---:|---:|
| R128 | 1.078 | 1.144 | 1.641 | 1,180,622 | 462.4 |
| Vector grouping | 1.057 | 1.082 | 1.661 | 1,093,759 | 445.6 |
| Scan only | 1.148 | 1.089 | 1.389 | 998,432 | 463.7 |
| Both | 1.106 | 1.157 | 1.323 | 911,652 | 449.8 |

The scan-only LZ4 comparison regressed 3.3% in the natural paired
comparison to R128. Its controlled ratios ranged from 0.985 to
1.040. Vector grouping alone lost 11.1% on LZ4 at offset zero and
15.6% on zlib at offset 16. These data cover one workload on a
shared machine. Some tracing ran on another core. Compilation uses
eight rotating orders for the Fiat median, excluding offline search,
frontend and link time. A single Clang compilation took 6,527 ms.

### Reproduction

Follow R126 through llvm-link. The four modes in order are
`--no-scan`, `--vector-only`, default and `--vector-blocks`. The
first mode reproduced the saved R128 object byte for byte.

```sh
taskset -c 2 python3 -u benchmarks/meaning/vector_blocks.py "$d/r129" "$d/all.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --seed 129
python3 benchmarks/meaning/vector_trace.py "$d/r129" "$LZ4/lib" "$ZLIB" "$z/lib"
```

## R130 Bitstream regions

R129's trace pointed to bit extraction in ZSTD_encodeSequences
and ZSTD_decompressSequences. The original linked bitcode targets
baseline x86-64. We made a separate copy with BMI2 enabled for both
compilers. The default build of that module matched R129 byte for
byte. The experimental selector also reproduced R129's baseline
object when BMI2 was absent.

### Discovery and safety

We supplied the target expressions, the mask and table matchers and
the shared-input scheduling policy. The offline search in
`tools/llvm_bitstream.py` enumerates three-register BMI2 meanings in
lib/gen/x64-ext.fi. It ranks forms by latency, micro-ops and name.
Z3 proves the result of each shift for every source and masked count.
It checks low-field extraction for counts below the lane width, then
checks reconstruction from the low field and unconsumed suffix.
The chosen SHLX, SHRX, SARX and BZHI forms each have a modeled cost
of one cycle and one micro-op at both widths. The backend treats
flags as clobbered. Fiat supplies the encoding base. The generator
checks the VEX and ModR/M register mapping on 81 assignments per
form including aliases. Search and SMT stay outside compilation.

A load can stand for a mask only when its index selects a complete
entry of a private immutable array on defined executions. The matcher
checks every entry, element size, stride, a single inbounds index,
plain memory access and private uses. The tests include a wrong entry,
writable storage and a GEP lacking the inbounds guarantee. Rewriting
the IR, preserving memory behavior, allocation and encoding depend
on these guards and differential tests. The SMT checks cover the
register expressions.

The module selected 2,201 variable shifts and 47 low fields, including
eight table reads. Raising the allocation priority of shared inputs
and outputs gave all twelve operations in six pairs register homes
at their definitions. It also increased stack references. The second
policy schedules five complementary field and suffix pairs together
at the first use. Both operations are pure and depend on identical
inputs. All ten operations had register homes with ordinary allocation.

### One Zstd round trip

QEMU translation block counts for one 256 KiB input, restricted to
functions in the linked module. The stack column counts instructions
with an explicit RSP-based address, including address arithmetic.
It cannot distinguish spill traffic from local variables.

| Mode | Instructions | CL shifts | BZHI | Stack | Encode | Decompress |
|---|---:|---:|---:|---:|---:|---:|
| Clang | 4,561,608 | 0 | 29,567 | 1,023,109 | 1,024,912 | 1,479,349 |
| R129 | 7,236,085 | 222,972 | 0 | 2,112,252 | 1,813,262 | 2,357,253 |
| Shifts | 6,898,733 | 60 | 0 | 2,139,884 | 1,626,033 | 2,258,314 |
| Fields | 6,701,625 | 60 | 59,118 | 2,110,331 | 1,517,664 | 2,169,575 |
| Priority | 6,711,476 | 60 | 59,118 | 2,149,735 | 1,527,515 | 2,169,575 |
| Paired | 6,652,368 | 60 | 59,118 | 2,070,927 | 1,468,407 | 2,169,575 |

Encode and Decompress refer to ZSTD_encodeSequences and
ZSTD_decompressSequences. Clang kept the encoding mask table.
Fiat replaced those reads with 29,559 executed BZHI instructions.
In the decoder the paired pass still executed 926,477 stack
references against 522,077 for Clang.

### Native timing

On a Xeon Platinum 8573C we ran the R129 placement experiment twice
with different orders. Each run checks all function bodies and linked
entry addresses, matches compressed streams against Clang and decodes
them. Each placement has 24 trials on the 256 KiB mostly periodic
input. Below are median within-trial ratios for Zstd relative to
the R129 control. Other checks ran on separate cores.

| Seed | Mode | Natural | 0 | 16 | 32 | 48 | Compile ms |
|---|---|---:|---:|---:|---:|---:|---:|
| 130 | R129 | 1 | 1 | 1 | 1 | 1 | 361 |
| 130 | Shifts | 0.968 | 0.972 | 0.975 | 0.989 | 0.976 | 367 |
| 130 | Fields | 0.953 | 0.965 | 0.969 | 0.958 | 0.962 | 373 |
| 130 | Priority | 0.957 | 0.961 | 0.963 | 0.954 | 0.962 | 367 |
| 1130 | R129 | 1 | 1 | 1 | 1 | 1 | 386 |
| 1130 | Fields | 0.923 | 0.948 | 0.948 | 0.952 | 0.948 | 374 |
| 1130 | Priority | 0.938 | 0.956 | 0.964 | 0.978 | 0.956 | 376 |
| 1130 | Paired | 0.926 | 0.942 | 0.966 | 0.955 | 0.948 | 380 |

The paired mode missed the 5% gate at offsets 16 and 32. It reduced
dynamic work but did not consistently beat fields alone. Keep the
pass experimental. The next question is why the decoder needs so many
more stack accesses than Clang once both use similar shift forms.

At natural placement in the second run, ratios to Clang went from
1.522 to 1.410 for Zstd, 1.092 to 1.116 for LZ4 and 1.069 to 1.066
for zlib. The LZ4 controlled ratios to R129 ranged from 0.987 to
1.010. Body bytes across 641 functions fell from 998,443 to 985,734.
Eight rotating builds gave the Fiat compile medians above. Clang
took 5,118 and 5,038 ms in single compilations from the same bitcode
with further IR passes disabled. The second comparison gave 13.3×,
below the 15× target. This excludes offline discovery and linking.

### Reproduction

Use a BMI2-capable x86-64 host. Follow R126 through llvm-link. This
fixture has no previous BMI2 feature declarations. Only add the
feature to this benchmark copy.

```sh
llvm-dis "$d/all.bc" -o - | sed 's/"target-features"="/&+bmi2,/' | llvm-as -o "$d/bmi.bc"
taskset -c 2 python3 benchmarks/meaning/vector_blocks.py "$d/stages" "$d/bmi.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --bitstream --seed 130
taskset -c 2 python3 benchmarks/meaning/vector_blocks.py "$d/alloc" "$d/bmi.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --allocation --seed 1130
for run in stages alloc; do
  python3 benchmarks/meaning/vector_trace.py "$d/$run" "$LZ4/lib" "$ZLIB" "$z/lib" --bitstream
done
```

## R131 Decoder spill attribution

The R130 paired build used 926,477 RSP-relative operands in
`ZSTD_decompressSequences`. Of these, 798,692 touched spill slots.
Twelve field loads from three table entries compete with eleven
loop-header phis. All twelve results went to the stack. Two of the
three entry addresses did too.

Use the R130 bitcode and Python Capstone 5.0.6. The diagnostic build
prints the half-open byte range that the allocator reserved for spills.
The script rejects its offsets unless it reproduces the measured
object byte for byte. We checked this by substituting the Clang object.
The QEMU reader skips continuation lines before decoding each executed
PC. This gives the same 6,652,368 module instructions as R130.

```sh
make build/llvm-allocation
python3 benchmarks/meaning/codec_spills.py "$d/spills" "$d/bmi.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --bitstream
```

| Function | Spill reads | Of which non-MOV | Spill writes | Other stack operands | LEA or NOP |
|---|---:|---:|---:|---:|---:|
| ZSTD_decompressSequences | 522,776 | 177,887 | 275,916 | 127,777 | 8 |
| ZSTD_compressBlock_doubleFast | 382,188 | 94,124 | 139,386 | 0 | 261 |
| ZSTD_encodeSequences | 354,722 | 68,977 | 108,399 | 12 | 4 |
| All codec functions | 1,367,504 | 388,696 | 574,585 | 128,302 | 536 |

Counts cover explicit RSP operands. Indexed addresses get a separate
column in the script (zero here). A read-modify-write contributes to
both directions. Non-MOV includes comparisons and ALU instructions
with memory operands. Keeping a value in a register can speed up
such a read without removing the instruction. Other stack operands
include locals and outgoing arguments. The trace cannot establish
whether these accesses are necessary.

### Price loop temporaries

We screened 18 variations including the control. The R130 placement
harness compared three candidates with `--bitstream` held constant.
Each changed just the ranking before `iv.priority` in `allocate` in
functions containing a loop. Full span removed the eight-position
phi cap (keeping the shared pointer cap). Definition added
`frequency(iv.live.front().start)` to weight. Temporary multiplied
weight by four for non-phi instructions defined inside a loop.
These were local experiments. The shipped allocator is unchanged.

Median within-trial Zstd round-trip ratios to the paired build on a
Xeon Platinum 8573C. Seed 131, 24 trials at each placement. The last
row repeats just the two binaries in balanced order with seed 1131.
All compressed streams matched Clang on the R130 checks.

| Variant | Natural | 0 | 16 | 32 | 48 | Function bytes | Compile ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| R130 paired | 1 | 1 | 1 | 1 | 1 | 985,734 | 374 |
| Full span | 1.008 | 1.005 | 0.994 | 0.980 | 0.973 | 999,717 | 366 |
| Definition | 1.015 | 0.970 | 0.996 | 0.974 | 1.017 | 986,509 | 369 |
| Temporary | 0.983 | 0.984 | 0.959 | 0.970 | 0.926 | 984,650 | 370 |
| Temporary repeat | 0.992 | 0.967 | 0.979 | 0.944 | 0.985 | same | reused |

Temporary reduced decoder spill accesses to 670,905. The match
finder rose to 541,277 and the encoder to 482,823. Across the module
it saved 67,387 instructions (1.0%). Natural Zstd time was 1.418×
Clang versus 1.450× for paired. Across the two controlled runs LZ4
ranged from 0.928 to 1.030 and zlib from 0.954 to 1.004 relative to
paired. Compile times are medians of eight rotating builds. The first
run's Clang build took 6,455 ms. This misses the 10% runtime gate
even before testing a second input. Next, check which loop values
benefit from early backedge coalescing and which tie up a register
across cheap or infrequent uses.

## R132 Backedge reservations on two inputs

An early register assignment for a loop-header phi can also reserve
the register for its latch value. How much does that second reservation
cost? We tried three changes in scratch builds, keeping R130's
`--bitstream` enabled throughout.

* Separate disabled the second reservation. Both values could still
  choose the same home through ordinary affinity.
* Price reserved the register when the second value's priority times
  `stackCost` reached the first value's priority times
  `stackCost - edgeMoveWork`. The generated x86-64 costs were 6 and 1.
* Local used Price and multiplied the ranking weight of loop-defined
  non-phi instructions by `loadCost / edgeMoveWork` (5).

Native x86-64, R131 host, 24 balanced trials per placement. Ratios
are whole Zstd times relative to R130 paired. The first input was
the periodic fixture (seed 132). The second was 256 KiB of compiler
source (seed 1132). Each binary matched Clang's compressed streams
and decoded them. Timings on this shared machine varied between runs.

| Input | Variant | Natural | 0 | 16 | 32 | 48 |
|---|---|---:|---:|---:|---:|---:|
| Periodic | Separate | 1.019 | 1.005 | 0.984 | 0.998 | 0.967 |
| Periodic | Price | 1.030 | 1.011 | 1.026 | 1.013 | 0.973 |
| Periodic | Local | 0.977 | 0.963 | 0.945 | 0.975 | 0.951 |
| Source | Separate | 1.013 | 1.001 | 1.004 | 0.974 | 1.000 |
| Source | Price | 0.997 | 1.005 | 1.003 | 0.998 | 1.015 |
| Source | Local | 1.016 | 1.011 | 0.998 | 0.995 | 1.002 |

Local went from 1.360× to 1.320× Clang on periodic data and from
1.215× to 1.246× on source at natural placement. Its worst controlled
periodic LZ4 and zlib ratios were 1.047 and 1.055 relative to paired.
The improvement failed to carry over to source. Keep the original
coalescing policy.

| Variant | Spill accesses | Instructions | Function bytes | Compile ms |
|---|---:|---:|---:|---:|
| Paired | 1,942,089 | 6,652,368 | 985,734 | 383 |
| Separate | 1,897,547 | 6,672,879 | 997,200 | 370 |
| Price | 1,966,673 | 6,730,963 | 994,956 | 364 |
| Local | 1,827,185 | 6,659,134 | 1,004,871 | 373 |

Executed counts use R131's single QEMU round trip. Compile times are
eight-build medians from the first run. Clang took 4,644 ms. The
second run reused the same policy definitions for all measured
binaries. We discarded its compile timings because a subsequent
experiment replaced the scratch compiler during the timing step.

### Corpus and phase checks

`vector_blocks.py` accepts one `--variant` per flag string.
`--input` replaces the periodic data and preserves the zero and
random checks. `--phases` times each direction separately. Previously
the C driver's split mode called zlib for the third codec too. Linker
wrappers counted one Zstd call per direction before the fix (warmup)
and 65 after. The ordinary round-trip path already called Zstd.

Use the R130 bitcode. To compare shipped modes on the second input:

```sh
git show 836ff6b:tools/llvm_object.cpp | head -c 262144 > "$d/source"
taskset -c 2 python3 benchmarks/meaning/vector_blocks.py "$d/source-run" \
  "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" --seed 1132 \
  --variant='' --variant=--bitstream --input "$d/source"
```

## R133 Unread private fields

Of the 127,777 R131 decoder stack operands outside spill slots, 68,647
disappeared with [private field removal](../../docs/LLVM.md#eliminate-unread-private-fields).
A single indexed read kept much of a 112-byte local object in memory.
Its base starts at byte 88. The unsigned no-wrap GEP lets us rule out
reads of the prefix. We found this opportunity in a codec trace. The
pass uses only IR semantics and the target data layout.

On R130 bitcode it removed 209 stores in three functions, including
55 in `ZSTD_decompressSequences`. One periodic QEMU round trip fell
from 6,652,368 to 6,544,631 codec instructions. Spill accesses fell by
only two. The change saves work independently of register allocation.

### Native checks

Same Xeon and R132 protocol, 24 balanced trials per placement, all
streams checked against Clang. Ratios compare whole Zstd time to
R130 paired. The scratch builds also varied non-phi loop weights by
`loadCost / edgeMoveWork` (5), keeping ordinary backedge coalescing.
Only the field pass ships, opt-in. Its object matched the scratch build
byte for byte. Other checks shared the host on separate cores.

| Input | Variant | Natural | 0 | 16 | 32 | 48 | Function bytes | Compile ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Periodic | Paired | 1 | 1 | 1 | 1 | 1 | 985,734 | 361 |
| Periodic | Fields | 0.939 | 1.007 | 0.949 | 0.907 | 0.977 | 983,910 | 367 |
| Periodic | Weight | 0.954 | 1.017 | 0.956 | 0.979 | 0.975 | 989,825 | 364 |
| Periodic | Both | 0.947 | 0.964 | 0.914 | 0.915 | 0.946 | 987,899 | 369 |
| Source | Paired | 1 | 1 | 1 | 1 | 1 | 985,734 | 382 |
| Source | Fields | 0.989 | 0.992 | 0.985 | 0.974 | 0.990 | 983,910 | 373 |
| Source | Weight | 1.001 | 1.012 | 0.987 | 1.002 | 1.006 | 989,825 | 371 |
| Source | Both | 0.994 | 0.967 | 0.969 | 0.956 | 0.990 | 987,899 | 374 |

Fields at natural placement measured 1.285× Clang on periodic data
and 1.204× on source, against 1.415× and 1.216× for paired. Clang
took 5,869 and 5,015 ms to compile. Eight rotating builds supplied
the Fiat medians. Fields changed no LZ4 or zlib bodies. Even these
controls varied from 0.959 to 1.043 across matched placements.
The source gains fit within this variation.

### Correctness and reproduction

A QF_BV check of the unsigned bounds found no counterexample to
preserving the lower bound or excluding an overlapping byte. Removing
the unsigned assumption allows an advance of −8 from offset 8 to 0.
This checks the interval arithmetic. The pointer-use walk and emitted
code rely on tests. LLVM 18 and 23 matched Clang on 4,096 inputs
including a partial overlap and a negative index. A volatile store
still triggers the existing unsupported-ordering error. Four repeated
opt-in builds reproduced the same object. Without the pass, the paired
object matched R130.

Use the R132 inputs. Two variants suffice to retest Fields. This
recomputes the space between functions for the smaller set of builds.

```sh
make llvm-object-check build/llvm-placement
for run in periodic source; do
  set -- --seed 133
  if test "$run" = source; then set -- --seed 1133 --input "$d/source"; fi
  taskset -c 2 python3 benchmarks/meaning/vector_blocks.py "$d/fields-$run" \
    "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" "$@" \
    --variant=--bitstream --variant='--private-fields --bitstream'
done
```

## R134 Delayed reads

The [new option](../../docs/LLVM.md#delay-reads-across-private-writes)
moves six decoder table reads through a group of branches. R133 already
identified the private writes that separated the reads from their users.
The original values occupied spill slots across 21 live segments.
Moving the reads keeps the three table pointers live instead. It also
avoids reading fields on paths that skip the consumer.

| Code | Periodic instructions | Decoder RSP operands | Source instructions | Decoder RSP operands |
|---|---:|---:|---:|---:|
| Clang | 4,561,608 | 522,077 | 13,067,072 | 1,455,887 |
| R130 paired | 6,652,368 | 926,477 | 19,004,673 | 2,517,012 |
| R133 fields | 6,544,631 | 857,828 | 18,687,541 | 2,305,710 |
| R134 delayed | 6,455,860 | 729,743 | 18,346,454 | 1,910,231 |
| Delayed plus weight | 6,368,869 | 621,450 | 18,174,182 | 1,721,462 |

QEMU counts cover the linked module. The decoder column counts
RSP-relative operands in `ZSTD_decompressSequences` alone. On the
source input QEMU 10.0.13 sometimes split an x86 instruction inside
a long translation block. The trace reader now re-decodes blocks
containing `.byte` with Capstone from their contiguous raw bytes.
Periodic totals for the two earlier builds stayed unchanged.

### Native timings

Same CPU, inputs and 24-trial protocol as R132. Ratios compare Zstd
round trips to R130 paired at each placement. The first runs (seeds
134 and 1134) included R133 and a scratch variant with R133's
fivefold loop weight. The repeats (seed 2134) compared only paired
and delayed. Each run checked all streams and entry addresses.
The opt-in object reproduced the scratch variant without weighting.

| Input | Variant | Natural | 0 | 16 | 32 | 48 |
|---|---|---:|---:|---:|---:|---:|
| Periodic | Delayed | 0.864 | 0.979 | 0.900 | 0.908 | 0.867 |
| Periodic | Delayed plus weight | 0.893 | 0.878 | 0.907 | 0.906 | 0.918 |
| Periodic | Delayed repeat | 0.905 | 0.942 | 0.933 | 0.938 | 0.924 |
| Source | Delayed | 0.957 | 0.963 | 0.976 | 0.995 | 0.969 |
| Source | Delayed plus weight | 0.966 | 0.937 | 0.971 | 0.948 | 0.954 |
| Source | Delayed repeat | 0.976 | 0.967 | 0.986 | 0.981 | 0.981 |

On repeat the natural Zstd ratios to Clang went from 1.407× to
1.310× on periodic data and 1.239× to 1.202× on source. Median compile
times over eight builds went from 389 to 387 ms and 374 to 380 ms.
Clang took 5,164 and 5,094 ms. Function bytes fell from 985,734 to
983,423. Adding the weight raised this to 988,028. The unweighted
pass changed no LZ4 or zlib bodies, yet repeat ratios on those
controls ranged from 0.955 to 1.074. This shared host ran other checks
on separate cores. The source gains remain small relative to that
noise. Neither variant met the 10% gate on both inputs.

### Checks

LLVM 18 and 23 matched Clang on 4,096 inputs each. A diamond allows
one move. A store that may alias on one arm, a load from the object
itself and a cycle through the destination each block it. An array
SMT check found no difference when moving an eight-byte read through
a disjoint eight-byte write and found a counterexample without the
guard. The path and escape checks rely on the implementation tests.

Repeat R133's commands with `--delay-reads` in place of
`--private-fields` and seed 2134. For the source trace, use Capstone 5
and the directory containing the two natural builds.

```sh
python3 benchmarks/meaning/vector_trace.py "$d/fields-source" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --variants 2 --input "$d/source" --bitstream
make build/llvm-allocation
python3 benchmarks/meaning/codec_spills.py --input "$d/source" "$d/spills-source" \
  "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" --delay-reads --bitstream
```

## R135 Codec function swaps

Where does the remaining time go? We replaced five Zstd functions
individually and together in the R134 paired driver. Each replacement
uses a Clang body with the rest compiled by Fiat. We also ran the
reverse experiment. Selection of these five functions used R134's
profiles on both inputs. This diagnostic adds no compiler policy.

### Protocol

The harness normalizes internal fastcc calls and definitions to the
C ABI before extracting the functions. Both compilers read the same
split modules. Fiat uses `--delay-reads --bitstream` and Clang 23 uses
`-O2 -Xclang -disable-llvm-passes`. Both sets of bodies stay linked.
Only the five target aliases change. We checked all other text symbol
addresses and sizes within each group. FC places Fiat's copy first
and CF reverses the order. Separate compilation and the calling
convention change can affect absolute runtime, so keep these ratios
separate from the whole-module timings.

Each of 28 executables matched the unmodified Clang module's codec
streams, including both timing inputs. A second build reproduced
all 28 executables byte for byte. The host was the R134 Xeon. We
pinned execution to one CPU. Other checks ran on separate CPUs.
Each of 64 trials ran seven bindings in each of eight groups. Each
sample timed 48 compressions and 48 decompressions separately.
We shuffled the groups and bindings and played the next trial in
reverse. The tables show the median of 32 paired geometric means
of the within-trial ratios to unchanged bindings.

### Replacing one function

The two numbers in each cell give FC and CF. The first two rows per
input measure compression time. The decoder row measures decompression.
The last two columns swap in opposite directions.

| Input | Function | Clang in Fiat | Fiat in Clang |
|---|---|---:|---:|
| Periodic | ZSTD_compressBlock_doubleFast | 0.885 / 0.894 | 1.138 / 1.157 |
| Periodic | ZSTD_encodeSequences | 0.888 / 0.914 | 1.166 / 1.134 |
| Periodic | ZSTD_decompressSequences | 0.863 / 0.926 | 1.123 / 1.100 |
| Source | ZSTD_compressBlock_doubleFast | 0.933 / 0.905 | 1.075 / 1.102 |
| Source | ZSTD_encodeSequences | 0.968 / 0.931 | 1.067 / 1.084 |
| Source | ZSTD_decompressSequences | 0.892 / 0.876 | 1.121 / 1.159 |

Replacing `HIST_count_parallel_wksp` in Fiat gave compression ratios
of 0.992–1.020 across inputs and layouts. For
`ZSTD_buildSequencesStatistics` the range was 0.951–1.025.
Both varied in direction. The match finder and sequence encoder
showed consistent gains on both inputs. Together these deserve the
next experiments. Isolated percentages need not add.

### Replacing all five

Sum the two phase times before dividing. In the Fiat module the
ratios were 0.778 / 0.820 on periodic and 0.858 / 0.843 on source.
In the Clang module the reverse swaps gave 1.254 / 1.243 and
1.193 / 1.228. This estimates headroom. The swapped executables
are measurement controls only.

Use the R132 input files and header directories. This writes timing
samples in the output directory and prints the three ratios per case.

```sh
taskset -c 2 python3 benchmarks/meaning/codec_swap.py "$d/swaps" \
  "$d/bmi.bc" "$d/source" "$LZ4/lib" "$ZLIB" "$z/lib"
```

## R136 Split guards

R135 isolated the match finder. Its main path materialized both
comparisons before testing a compound condition. Can the first
comparison sometimes decide the branch on its own?

`tools/llvm_guards.py` checks x64 CMP and the conditional jumps
against all ten integer predicates. For each total binary form in
the predicate search it asks whether one stopping bit makes
`x == stop ? stop : y` equivalent on all four i1 assignments.
It charges the extra jump against the materialized results and the
binary operation using Fiat costs. AND and MUL stop at zero, OR at
one. XOR has no such bit. No profile enters that search.

The x64 option `--split-guards` repairs the join edges and guards
adjacent ordinary reads used only by the second comparison. LLVM
18 and 23 differential tests matched Clang on 83,968 calls each,
including reversed operands, shared predicates, a store between
load and comparison and two successors with phi inputs. The checks
also require 31 splits and 60 guarded loads in the test module.

### Zstd and controls

The 38-module BMI2 build split 466 guards and guarded 49 loads.
A preliminary restriction to pairs of reads found eleven guards.
QEMU instruction counts include one compression and decompression.
The last column isolates the source input's match finder.

| Build | Periodic | Source | Source doubleFast |
|---|---:|---:|---:|
| R130 | 6,652,368 | 19,004,673 | 7,141,821 |
| R134 | 6,455,860 | 18,346,454 | 7,141,821 |
| R134 + pairs only | 6,366,666 | 18,037,403 | 6,832,770 |
| R134 + all splits | 6,336,685 | 17,764,812 | 6,561,861 |

We retested the three reproducible builds with 64 trials per
placement on the R132 inputs, checking streams against Clang and
function bodies against their natural builds. Each number below
is a median of paired whole-codec time ratios to R130. The last
column takes the geometric mean across the four matched offsets.

| Input | Passes | Natural | 0 | 16 | 32 | 48 | Matched |
|---|---|---:|---:|---:|---:|---:|---:|
| Periodic | R134 | 0.912 | 0.908 | 0.923 | 0.919 | 0.890 | 0.910 |
| Periodic | R134 + splits | 0.922 | 0.881 | 0.923 | 0.896 | 0.889 | 0.897 |
| Source | R134 | 0.968 | 0.989 | 0.958 | 0.983 | 0.965 | 0.973 |
| Source | R134 + splits | 0.971 | 0.965 | 0.953 | 0.962 | 0.959 | 0.960 |

The full option set measured 1.317× Clang in natural layout on
periodic data and 1.201× on source. Matched LZ4 and zlib ratios
to R130 were 0.966 and 1.005 on periodic, 1.002 and 1.002 on source.
Function bytes fell from 985,734 to 976,968. Median compile time
over eight builds went from 461 to 454 ms on the first run and
479 to 468 ms on the second. Clang took 5,664 and 6,984 ms.

`placement_pairs.py` resamples the 32 forward/reverse pairs 1,000
times, keeping all four placements together. The middle 95% for the
combined Zstd ratio to R130 spans 0.884–0.915 on periodic and
0.951–0.971 on source. This quantifies variation within one run on
a shared host. It excludes differences across runs and machines.
The splits alone versus R134 measured 0.983 and 0.984 at matched
offsets, with a small loss at natural placement on both. The 10%
goal still needs work on the second input. Keep the flag optional.

Use the same R132 inputs. Omit `--input` for periodic data.

```sh
taskset -c 2 python3 benchmarks/meaning/vector_blocks.py "$d/guards" \
  "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" --seed 2136 --trials 64 \
  --input "$d/source" --variant=--bitstream --variant='--delay-reads --bitstream' \
  --variant='--split-guards --delay-reads --bitstream' > "$d/times"
python3 benchmarks/meaning/placement_pairs.py "$d/times" 2
python3 benchmarks/meaning/placement_pairs.py "$d/times" 2 1
```

## R137 Delay work inside a block

R135 identified the sequence encoder as a compression bottleneck.
In the R136 object, three table lookup chains start close together.
Some of the results occupy stack slots until all three updates finish.
Can we shorten those lifetimes without hurting load overlap?

The placement harness now tries two stable schedules. It considers
blocks of at least 32 instructions and windows of 28–256 operations
with at least three simple reads. It admits operations with a cost
from the loop scheduler and private BMI2 markers. It stops at stores,
ordered accesses, ordinary calls, divisions and control flow.

Walk backwards, assigning each movable operation the earliest rank
of its consumers in the window. Break ties in original order. Keep
the order only if it reduces total distance from each definition to
its last use, counting outside uses at the end. This proxy misses
live-ins and the final machine operand choices. `@unary` moves nodes
with at most one input defined in the window. `@reads` moves just
loads, casts and address calculations.

### Source input

We screened seven schedules, including advancing merges, delaying
all operations and leaving latency slack. Delaying all operations
reduced summed distances in a 72-operation encoder window from 831
to 588 but added 52,934 executed encoder instructions. The best
distance score gave the worst encoder count.

| Policy | Distance | Encoder instructions | RSP operands | Register moves | Module instructions |
|---|---:|---:|---:|---:|---:|
| R136 | 831 | 3,944,191 | 1,244,089 | 555,899 | 17,764,812 |
| Unary | 594 | 3,917,726 | 1,111,752 | 661,767 | 17,688,302 |
| Reads | 608 | 3,838,325 | 1,085,285 | 635,300 | 17,610,280 |
| Clang | — | 2,752,976 | 502,931 | 211,774 | 13,067,072 |

These are QEMU counts on the R132 source input. RSP operands include
address calculations. Register moves count MOV between registers.

### Native results

Each cell gives the geometric mean of four matched-placement medians
relative to R136, with 24 trials on each input. Brackets show R136's
paired resampling range.

| Policy | Periodic Zstd | Source Zstd | Function bytes |
|---|---:|---:|---:|
| R136 | 1 | 1 | 976,968 |
| Unary | 0.973 [0.935, 1.010] | 0.999 [0.966, 1.024] | 973,548 |
| Reads | 0.992 [0.954, 1.026] | 1.000 [0.978, 1.022] | 974,199 |

LZ4 and zlib ratios ranged from 0.971 to 1.032. The natural source
ratio to Clang rose from 1.154 to 1.179 and 1.215. Across the two
runs, compilation took 525 ms on R136, 526–528 ms for Unary and
531–548 ms for Reads. Each build matched Clang's streams. The
placement implementation reproduced the timing prototypes' natural
objects byte for byte. Keep both schedules in the harness only.
Next test whether removing dependent table reads changes the result.

Use the R136 command with these variants, seed 137 for periodic data
or 1137 for source and 24 trials. The `@` prefixes are harness options.

```sh
--variant=--bitstream --variant='--split-guards --delay-reads --bitstream' \
--variant='@unary --split-guards --delay-reads --bitstream' \
--variant='@reads --split-guards --delay-reads --bitstream'
```

## R138 Match both field operands

A field operation in R130 needed its mask on the right of AND. LLVM
also produces the other order. We now check both, right first.
The offline search checks the chosen BMI2 meaning against both
expressions for all defined 32- and 64-bit counts. This keeps the
same encodings and costs. Both orders use the original guards on
single-use masks, index bounds, element sizes and table contents.

LLVM 18 and 23 matched Clang on 4,096 bitstream inputs per mode with
and without BMI2. The module mixes operand orders, a malformed table,
a writable table and an index without `inbounds`. The selector must
find four fields including exactly two table matches when enabled.

### Source trace

On the linked module, the static field count rose from 47 to 70,
table replacements from 8 to 23 and paired low fields and suffixes
from 5 to 10. These counts cover all 38 modules. The QEMU trace
covers one Zstd round trip on the R132 source input. RSP operands
and register moves below count the encoder alone.

| Build | Function bytes | Module instructions | Encoder instructions | RSP operands | Register moves |
|---|---:|---:|---:|---:|---:|
| R136 | 976,968 | 17,764,812 | 3,944,191 | 1,244,089 | 555,899 |
| R136 + Reads | 974,199 | 17,610,280 | 3,838,325 | 1,085,285 | 635,300 |
| R138 | 976,661 | 17,631,787 | 3,811,848 | 1,191,155 | 608,835 |
| R138 + Reads | 973,875 | 17,371,387 | 3,600,114 | 900,016 | 608,835 |

The two changes together saved 344,077 encoder instructions, more
than the sum of the two individual reductions. Dynamic counts alone
cannot tell us whether a different schedule exposes more latency.

### Matched placements

We first ran 24 trials on CPU 2. Timing varied widely. On source
the combined schedule measured 1.053× R136 for Zstd and 1.068×
for zlib. We repeated on CPU 3 with 48 trials on each input. The
second run used a saved R137 placement compiler for both controls.
All four natural objects matched the first run byte for byte.
Ratios below compare whole round trips to R130 in that second run.
The last column uses the R136 paired resampling procedure.

| Input | Variant | Natural | 0 | 16 | 32 | 48 | Matched mean and range |
|---|---|---:|---:|---:|---:|---:|---:|
| Periodic | R136 | 0.924 | 0.915 | 0.913 | 0.908 | 0.903 | 0.910 [0.905, 0.914] |
| Periodic | R138 | 0.901 | 0.905 | 0.903 | 0.902 | 0.904 | 0.904 [0.897, 0.910] |
| Periodic | R138 + Reads | 0.870 | 0.885 | 0.887 | 0.884 | 0.886 | 0.885 [0.880, 0.890] |
| Source | R136 | 0.963 | 0.962 | 0.959 | 0.935 | 0.959 | 0.954 [0.946, 0.967] |
| Source | R138 | 0.961 | 0.947 | 0.966 | 0.934 | 0.947 | 0.948 [0.942, 0.955] |
| Source | R138 + Reads | 0.945 | 0.952 | 0.954 | 0.939 | 0.956 | 0.950 [0.942, 0.957] |

R138 versus R136 alone measured 0.993 on periodic and 0.994 on
source. Both intervals include parity. Against Clang at natural
placement, R138 measured 1.268× and 1.172×. Reads gave 1.223×
and 1.166×. On the repeat the matched LZ4 and zlib ratios to R130
ranged from 0.974 to 1.005 for the two new builds. The R130, R136,
R138 and Reads median build times were 318, 323, 320 and 328 ms
on periodic and 331, 327, 324 and 328 ms on source. Clang took
4,438 and 5,273 ms respectively. The inputs affect runtime only.
The build times measure two runs on identical bitcode.

Keep the matcher in the opt-in BMI2 field modes for coverage.
The separate scheduling experiment cleared 10% on one input in
the repeat. Its source results still fall short of the goal.

Save `build/llvm-placement` from R137 as `build/llvm-placement-r137`
before rebuilding. Omit `--input` for the periodic run.

```sh
taskset -c 3 python3 benchmarks/meaning/vector_blocks.py "$d/fields" \
  "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" --seed 2138 --trials 48 \
  --previous build/llvm-placement-r137 --input "$d/source" \
  --variant='@previous --bitstream' \
  --variant='@previous --split-guards --delay-reads --bitstream' \
  --variant='--split-guards --delay-reads --bitstream' \
  --variant='@reads --split-guards --delay-reads --bitstream' > "$d/field-times"
python3 benchmarks/meaning/placement_pairs.py "$d/field-times" 2
```

## R139 Packed record reads

Can a single memory operand serve multiple fields, even when the
consumer blocks differ? We tested two representations in temporary
x64 builds. Both required at least three nonoverlapping simple
integer loads in one block, with 1, 2 or 4 bytes per field. All
offsets had to derive from the same pointer, directly or via a
constant inbounds GEP. The union had to cover exactly 4 or 8 bytes.
We stopped at stores, ordered operations, calls and side effects.
No additional source bytes were read.

* **Word** loaded once at the first access and extracted fields with
  shifts and truncations at their R134 read sites.
* **Snapshot** copied that word to a fresh private slot and loaded
  the fields from fixed displacements at those sites. This replaced
  repeated access through spilled pointers with stack addressing.

Run `PYTHONPATH=tools python3 benchmarks/meaning/packed_fields.py`
after building Fiat. This checks the x64 wide load and store meanings
against a byte-array model of each representation. For 4 and 8 bytes
there are respectively 4 and 54 layouts, with 7 and 20 distinct
offset/width pairs. The check includes the entire private array
after the store. Moving the snapshot read one byte failed on the
first field. Source and private storage are separate arrays. This
does not prove the grouping pass, LLVM poison behavior or whether a
specific source access is legal. Each wide read has Fiat cost 5
and each private store costs 1, before accounting for extraction.

### One source round trip

| Variant | Function bytes | Module instructions | Decoder instructions | Decoder RSP operands | Decoder register moves |
|---|---:|---:|---:|---:|---:|
| R138 | 976,661 | 17,631,787 | 4,845,303 | 1,910,231 | 426,090 |
| Word | 977,151 | 18,126,753 | 5,321,739 | 1,830,824 | 823,119 |
| Snapshot | 977,320 | 17,328,447 | 4,527,709 | 1,883,762 | 452,559 |

Three groups fired in the main decoder. Word spent much of its
savings copying operands before destructive shifts. Snapshot saved
317,594 decoder instructions, but only 26,469 RSP operands. In a
separate trial cloning snapshot reads at each consumer raised
decoder instructions to 4,895,171. We also saw redundant address
calculations after common load elimination.

### Native result

We ran the R138 placement protocol with 24 trials, seeds 139 and
1139, on CPU 3. Both temporary variants matched the Clang streams
and the LLVM verifier accepted the transformed functions. Ratios
below compare matched placements to R138 without scheduling.

| Plan | Periodic Zstd | Source Zstd | Periodic build ms | Source build ms |
|---|---:|---:|---:|---:|
| R138 | 1 | 1 | 349 | 359 |
| Word | 1.019 [1.009, 1.025] | 1.006 [0.994, 1.030] | 407 | 377 |
| Snapshot | 1.006 [0.999, 1.021] | 0.989 [0.976, 1.012] | 377 | 367 |

Matched LZ4 and zlib ratios spanned 0.993–1.014. R130 compiled in
364 and 390 ms. At natural placement Snapshot measured 1.287× and
1.172× Clang, against 1.260× and 1.185× for R138. Neither packing
strategy gave a reliable gain on both inputs. Keep the executable
proof and leave both transformations out of the compiler.

## R140 Project shift counts

R139 spent extra instructions on register copies. We next asked
whether a consumer can accept the output of a cheaper instruction
directly. The search takes two steps, both offline.

1. For each selected BMI2 meaning, find the smallest number of low
   count bits for which masking the count cannot change the output.
   The solver found five for word shifts, six for 64-bit shifts and
   eight for both zero-high-bit operations.
2. Search total binary LLVM meanings in both operand orders against
   x64 unary meanings with dead flags. Use four probes to solve for
   a 64-bit literal. Require an unsatisfiable mismatch on arbitrary
   inputs and prove every low projection from 1 through 64 bits.
   Compare Fiat costs and check the encoding on all 16 registers.
   This gave twelve rules using INC, DEC, NEG and NOT.

No application enters either step. The emitter checks a literal
modulo the observed width and requires one consumer, optionally
through a single-use zero extension. The count must be argument
one of a private BMI2 marker, counting from zero. This excludes
the data operand even if the operation also has a count.

LLVM 18 and 23 each matched Clang for 4,096 inputs per mode with
and without BMI2. The test uses a count also returned as ordinary
data and a BZHI count where treating five low bits as sufficient
would be wrong. Only the paired mode with BMI2 may select the three
unary counts in the test. Both generated tables reproduced exactly.

### How far to apply the rules

The prototypes started from R138 without read scheduling. Each
includes the count rules. Tied also considers ordinary 64-bit
operations where the input has the destination register or the
literal is on the left. Left extends Tied to narrower left literals.
All tries every width and pays for any needed cleanup. Instructions
are QEMU source Zstd totals. Times are matched whole-codec ratios
to R130 over 24 trials, seeds 140 and 1140, on CPU 3.

| Policy | Static hits | Function bytes | Instructions | Periodic | Source |
|---|---:|---:|---:|---:|---:|
| R138 | 0 | 976,661 | 17,631,787 | 0.893 | 0.950 |
| Counts | 207 | 976,023 | 17,521,919 | 0.907 | 0.950 |
| Tied | 1,341 | 973,817 | 17,413,798 | 0.895 | 0.949 |
| Left | 1,397 | 973,719 | 17,413,798 | 0.889 | 0.953 |
| All | 3,281 | 976,714 | 17,448,566 | 0.916 | 0.960 |

Keep only Counts in `--bitstream`. The final compiler reproduced
that prototype's object exactly. The decoder accounted for 105,681
of the 109,868 saved instructions. Paired ratios to R138 were 1.006
[0.986, 1.029] and 0.995 [0.980, 1.005]. There is no clear incremental
runtime win. At natural placement Counts measured 1.238× and 1.163×
Clang. Matched LZ4 and zlib ratios to R130 were 0.960 and 0.984 on
periodic, 0.993 and 0.989 on source. Build medians were 350 and
365 ms versus 357 and 356 ms on R130. The broader substitutions
did not justify adding another selection mode.

For the retained variant, use R138's placement commands with the
saved R137 compiler for R130 and these two variants. The prototype
comparison also included four other builds, which affect slot sizes
and trial order.

```sh
--variant='@previous --bitstream' --variant='--split-guards --delay-reads --bitstream'
```

## R141 Scratch register opportunities

R140 removed some arithmetic but left the decoder's stack traffic
unchanged. We measured how often a reload could reuse a scratch
register within one QEMU translation block. The allocation build
had to produce the same object as the ordinary build. The R131
frame labels exclude locals, outgoing arguments and saved registers.

`codec_spills.py --scratch` records full-width MOV reloads from
aligned spill slots. Repeat means an earlier access to the slot
occurred in the block. Held means a full MOV read or write left the
value in RAX, RDI or RSI without an intervening clobber. Same counts
the subset where the reload targets that register. The final three
columns count repeats with no intervening use or definition of the
named register. Columns overlap. A read of RSI as an address base,
for example, ends its idle interval but leaves its value intact.

| Input and function | Reload | Repeat | Held | Same | RAX idle | RDI idle | RSI idle |
|---|---:|---:|---:|---:|---:|---:|---:|
| Periodic module | 998,488 | 412,952 | 174,740 | 150,345 | 143,691 | 51,047 | 324,541 |
| Source module | 3,076,516 | 1,058,782 | 418,672 | 355,429 | 339,085 | 141,526 | 840,189 |
| Source doubleFast | 1,312,319 | 271,670 | 142,858 | 142,858 | 170,423 | 114,097 | 65,502 |
| Source decompressSequences | 902,206 | 345,295 | 133,256 | 80,315 | 133,125 | 133 | 344,875 |
| Source encodeSequences | 741,142 | 370,580 | 105,876 | 105,874 | 0 | 8 | 370,560 |

The counts describe individual gaps. Some overlap in time, some
registers hold live values and reserving a register can change the
instructions selected. They are not additive savings. The harness
uses Capstone's register access data and assumes a fixed private
frame. An emission pass must separately check clobbers and joins.

Six local checks exercised a repeated reload, address use, partial
and full register overwrites, and same-slot and disjoint stores.
The original trace path still counted 17,521,919 instructions
on source and 6,257,840 on periodic data. No compiler change.

Build `llvm-allocation` and `llvm-object` from the same sources.
Use R132 inputs. Omit `--input` for periodic data.

```sh
python3 benchmarks/meaning/codec_spills.py --scratch --input "$d/source" \
  "$d/scratch" "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" \
  --split-guards --delay-reads --bitstream
```

## R142 Track reloads by register

We kept the last aligned eight-byte stack offset for each physical
register on x86-64. A full reload can disappear if the destination
still holds the requested slot. Writes kill facts for the destination.
A known stack store kills other copies of its slot. Unknown code,
untracked stores, labels and rewinding the emitter discard the facts.
We extended the tracking from copies and reloads to immediate and
arithmetic operations, addresses, signed reads and BMI2 forms.

The last experiment also carried facts across stores with a base
other than RSP. A different base can still point into the frame.
This measures potential savings only. It would need a disjointness
argument before use.

| Local build | Source instructions | Encoder | Decoder | Text bytes |
|---|---:|---:|---:|---:|
| R140 | 17,521,919 | 3,811,848 | 4,739,622 | 976,023 |
| Tracked writes | 17,333,286 | 3,705,980 | 4,660,123 | 973,106 |
| Carry across stores | 17,265,520 | 3,705,978 | 4,660,119 | 970,776 |

The counts use QEMU and the R132 source round trip. R140 here
and below means the R141 tree with `--split-guards`, `--delay-reads`
and `--bitstream`. The matched native runs used the same BMI2 bitcode
and checked outputs against Clang. In 24 trials per placement,
tracking writes took 0.9761 and 0.9962 times R140 on periodic and
source data. Carrying facts across more stores took 1.0153 and
1.0089 times the tracked version.

We repeated the conservative comparison for 64 trials per placement
with seeds 4142 and 5142. Each ratio uses the four matched placements.
Brackets give paired bootstrap intervals from `placement_pairs.py`.

| Input | Zstd / R140 | Zstd / R130 | LZ4 / R130 | zlib / R130 |
|---|---:|---:|---:|---:|
| Periodic | 0.9931 [0.9840, 1.0030] | 0.9084 | 0.9825 | 1.0054 |
| Source | 0.9862 [0.9748, 0.9993] | 0.9394 | 1.0148 | 0.9896 |

The shared host varied considerably. Whole-module build medians for
R130, R140 and the prototype were 550, 552 and 534 ms in the first
run and 387, 338 and 372 ms in the second. These runs cannot resolve
a small compile-time penalty. The source result warrants testing
reuse together with register allocation. We kept the compiler unchanged.

## R143 Borrow RSI for short live ranges

R141 found many gaps between uses of the same spill slot with no
intervening RSI access. Could a whole live interval fit into one?

The local experiments admitted single-block definitions inside
loops with a live span of at most 80 positions. We scanned for
possible RSI scratch uses, including unknown calls, right operands
without an assigned home and variable-index address formation.
The test was deliberately restrictive. It measures coverage and
does not prove the legality of arbitrary loans.

* Late scanned the remaining spills after register assignment.
* Early assigned short eligible intervals before phi coalescing,
  preferring earlier end points. It reserved their homes while the
  ordinary allocator handled other values.
* Displace moved already assigned intervals into RSI before local
  reuse, only to make room for a particular spill. It checked
  overlapping homes and excluded pinned assignments.

| Prototype | Static loans | Executed source instructions |
|---|---:|---:|
| R140 | 0 | 17,521,919 |
| Late | 118 | 17,516,744 |
| Early | 3,921 | 17,702,946 |
| Displace | 63 | 17,519,868 |

The placement build reproduced the four ordinary objects exactly.
Each QEMU source round trip matched the Clang control. Loan counts
cover the entire 38-module input, including cold code.

The native test used the R142 controls, 24 trials per placement
and seeds 143 and 1143. Times are paired to R140 in the same
trial. The last two columns give compile medians for the same
bitcode in each run.

| Prototype | Periodic Zstd | Source Zstd | Text bytes | Build ms, first | Build ms, second |
|---|---:|---:|---:|---:|---:|
| R140 | 1 | 1 | 976,023 | 370 | 329 |
| Late | 1.0066 | 0.9967 | 974,863 | 382 | 325 |
| Early | 1.0111 | 1.0019 | 973,560 | 370 | 336 |
| Displace | 1.0059 | 0.9965 | 975,478 | 386 | 334 |

All six paired bootstrap intervals included one. Relative to R130
the three prototypes ranged from 0.894 to 0.909 on periodic data
and 0.950 to 0.951 on source. LZ4 and zlib ratios ranged from
0.981 to 1.014. We retained none of these policies.

## R144 Account for allocated scale operands

R143 rejected all variable indices when testing a scratch loan.
An x86 scaled address with a 64-bit index already assigned to a
register can read that index directly. The prototype admits such
single-index forms when `plainScaled` accepts them. It uses the
same loop, length and block limits as R143 Late.

We tried earliest finish first, then the allocator's spill order
restricted to loads. The first order picked two 32-bit loads in
the sequence encoder. The second chose a byte and a 32-bit load.
Combining the latter with R142's conservative register tracking
removed six more instructions per encoder iteration than tracking
alone. The prototype relies on the observed physical forms and
does not establish scratch safety for all LLVM inputs.

| Build | Static loans | Source instructions | Encoder | Text bytes |
|---|---:|---:|---:|---:|
| R140 | 0 | 17,521,919 | 3,811,848 | 976,023 |
| Earliest finish | 131 | 17,406,654 | 3,705,984 | 974,708 |
| Loads | 113 | 17,357,224 | 3,653,046 | 974,975 |
| R142 | 0 | 17,333,286 | 3,705,980 | 973,106 |
| Loads + R142 | 113 | 17,168,719 | 3,547,178 | 972,065 |

The native runs used 24 trials at each placement on the R132 inputs
with seeds 144 and 1144. All streams matched the Clang controls.
The times below use four matched placements against R130. Build
medians cover the same 38 modules in each run.

| Build | Periodic Zstd | Source Zstd | Build ms, first | Build ms, second |
|---|---:|---:|---:|---:|
| R130 | 1 | 1 | 349 | 342 |
| R140 | 0.8923 | 0.9534 | 346 | 343 |
| Earliest finish | 0.8905 | 0.9470 | 385 | 345 |
| Loads | 0.8936 | 0.9463 | 378 | 343 |
| R142 | 0.8911 | 0.9414 | 360 | 345 |
| Loads + R142 | 0.8813 | 0.9304 | 359 | 346 |

The combined result against R140 was 0.9885 [0.9779, 0.9998] on
periodic and 0.9810 [0.9678, 0.9904] on source. Against R142 alone,
both paired bootstrap intervals included one. LZ4 and zlib ratios
for the combined build against R130 ranged from 0.969 to 1.008.
Natural Zstd took 1.259 and 1.158 times Clang. Carry both
experiments into the joint comparison and measure them separately.

## R145 Chain loop blocks by edge weight

The R140 match finder executed 204,366 unconditional jumps on the
source input. 204,063 of them went to a direct target over 2 KiB
away. Long jumps can result from the block order or from phi-copy
stubs emitted after the function body. Can changing order alone help?

### Measure the executed footprint

`vector_trace.py --hot-pc 10000` counts instruction addresses reached
at least 10,000 times in one Zstd round trip. Span is last address
minus first. Lines and pages count distinct 64-byte and 4 KiB regions
containing those instruction starts. Both depend on placement. The
last two columns count executions of unconditional JMPs in the whole
function and the subset with direct targets over 2 KiB from the jump.
This describes layout. It measures neither cache misses nor predictions.

| Function | Compiler | Hot PCs | Span | Lines | Pages | JMPs | Distant |
|---|---|---:|---:|---:|---:|---:|---:|
| doubleFast | Clang | 211 | 3,119 | 26 | 2 | 120,282 | 26,555 |
| | R140 | 253 | 25,511 | 27 | 7 | 204,366 | 204,063 |
| | Loops | 253 | 25,137 | 30 | 4 | 167,575 | 48,056 |
| | Both | 252 | 24,930 | 27 | 4 | 161,654 | 54,920 |
| decompressSequences | Clang | 141 | 1,128 | 17 | 1 | 52,776 | 0 |
| | R140 | 177 | 3,943 | 18 | 2 | 106,883 | 103,053 |
| | Loops | 176 | 1,262 | 15 | 1 | 55,958 | 549 |
| | Both | 176 | 2,043 | 17 | 2 | 83,361 | 2 |
| encodeSequences | Clang | 104 | 653 | 10 | 1 | 52,938 | 0 |
| | R140 | 144 | 1,380 | 17 | 2 | 105,870 | 0 |
| | Loops | 142 | 1,251 | 14 | 1 | 52,940 | 0 |
| | Both | 142 | 1,251 | 15 | 1 | 52,940 | 0 |

Use a `vector_blocks.py` result directory with the natural objects.
Set `--variants` to the number of Fiat builds, excluding Clang.

```sh
python3 benchmarks/meaning/vector_trace.py "$d" "$LZ4/lib" "$ZLIB" "$z/lib" \
  --variants 2 --input "$source" --hot-pc 10000
```

### Layout experiments

For functions with a loop and at least eight blocks, we kept the
same allocation inputs and changed only the emission order.
Original used input order. The three chain builders sorted direct
edges by decreasing weight and joined a chain tail to another
chain's head. Entry remains first and no edge can create a cycle.
We emitted the chains in head order. Weight starts at the smaller
of the two endpoint frequency estimates. Without metadata it uses
four to the loop depth, capped at depth five. Ties favor the
original successor, then a forward edge.

* Jumps triples the weight for one-successor blocks.
* Loops doubles the weight when endpoints belong to the same
  innermost loop or both are outside loops.
* Both applies both multipliers.

### Native results

The R132 inputs used seeds 145 and 1145, with 24 trials per
placement. The paired ratios below are to R130. Clang and Fiat used
the same BMI2 bitcode. All stream and placement checks passed.

| Layout | Periodic Zstd | Source Zstd | Text bytes | Build ms, first | Build ms, second |
|---|---:|---:|---:|---:|---:|
| R130 | 1 | 1 | 985,734 | 333 | 409 |
| R140 | 0.9050 | 0.9530 | 976,023 | 327 | 351 |
| Original | 0.8825 | 0.9329 | 955,952 | 331 | 355 |
| Jumps | 0.8780 | 0.9373 | 961,290 | 328 | 449 |
| Loops | 0.8713 | 0.9414 | 965,298 | 347 | 429 |
| Both | 0.8749 | 0.9254 | 962,898 | 329 | 364 |

We picked Both for its lower worst-case ratio across the two
inputs. Its paired ratios to R140 were 0.9719 [0.9565, 0.9863]
and 0.9745 [0.9609, 0.9839]. The LZ4 and zlib ratios to R130
spanned 0.984–1.006. With natural placement Zstd took 1.240 and
1.161 times Clang. The match finder still spans almost 25 KiB
because some edge copies live at the end of the function.

The final `--chain-blocks` mode skips constructing the previous
order and produced the same object as Both. It selected 15,091
chain joins. The default object matched R140. LLVM 18 and 23 each
checked 14 differently ordered nested loops with switches, critical
edges and loop-carried phis. Both modes matched Clang on all 7,168 calls
per mode. The option changes no phi or instruction semantics.

Build times fluctuated across runs, so we checked the final emitter
again in 16 trials pinned to a single CPU. We randomized the three
builds and reversed the order on alternate trials. Every output
matched its earlier object. Medians were 368 ms for R130, 374 ms
without chaining and 380 ms with chaining. The median paired build
ratio with chaining to R130 was 1.017.

To reproduce the selected build, add the following variant to
the R138 matched comparison with a saved R130-compatible control.

```sh
--variant='--chain-blocks --split-guards --delay-reads --bitstream'
```

## R146 Retain early consumers of shared bases

### Two ways to retain a value

The R145 layout runs and these allocation screens used separate
builds. The allocation experiments use R140 as the common control
so the effect of block ordering stays separate.

First count loop loads reached from each GEP during live-range
construction. Raising the priority of every GEP with two loads
could hurt. The variant that multiplied priority by the Fiat
load cost and reader count added 262,010 instructions to the
source round trip. We raised the threshold to three. Cost
multiplies by the generated x86 load cost of five. Fanout also
multiplies by the number of load uses. Both change the ranking
for the entire live range.

Then keep the allocation fixed. For a spilled address, look for a
free register from the definition through at least one use in the
next 48 positions of the same loop block. Stop at the first conflict.
Write the normal stack slot and expose the register only at covered
uses. Prefix tried this for GEPs. Cast also considered integer casts.
Each successful choice reserved the register before considering the
next spill. Adding loads did not reduce the dynamic count further.
These are local prototypes. The checks cover the exercised programs,
including their folded addresses.

| Build | Source instructions | Decoder stack operands | Decoder register copies | Text bytes |
|---|---:|---:|---:|---:|
| R140 | 17,521,919 | 1,910,231 | 425,776 | 976,023 |
| Cost | 17,410,832 | 1,751,427 | 478,712 | 976,467 |
| Fanout | 17,410,861 | 1,751,427 | 478,712 | 977,367 |
| Prefix | 17,388,909 | 1,777,886 | 425,776 | 975,559 |
| Cast | 17,313,809 | 1,777,886 | 425,776 | 975,387 |

Prefix covered 99 static reads of 89 values. Cast covered 155
reads of 137 values. The extra savings came mostly from the
match finder, which executed 75,100 fewer instructions.

### Native results

All variants matched the Clang streams and their own natural
function bodies. We ran 24 trials per placement, seeds 146 and
1146. Ratios use four matched placements against R140. Times
are build medians for the 38 modules across the two runs.

| Variant | Periodic Zstd | Source Zstd | Build ms, first | Build ms, second |
|---|---:|---:|---:|---:|
| R140 | 1 | 1 | 346 | 405 |
| Cost | 0.9998 | 0.9967 | 340 | 359 |
| Fanout | 1.0047 | 1.0002 | 377 | 347 |
| Prefix | 0.9943 | 0.9937 | 357 | 362 |
| Cast | 0.9893 | 0.9943 | 333 | 380 |

All eight paired bootstrap intervals crossed one. Against R130,
Cast reached 0.9153 and 0.9495 on Zstd. LZ4 and zlib ratios for
the four variants ranged from 0.981 to 1.009. The early homes merit
a joint test with spill-slot coalescing. This screen provides little
reason to change the global ranking.

## R147 Coalesce spill slots at joins

The default allocator assigns a stack slot using the interval
from a spill's earliest to latest live position. This can put the
two ends of a phi copy into separate slots even when the values
never overlap. The edge then needs a load and store.

These local prototypes rank phi inputs by the frequency of their
incoming edge. Only inputs from inside loops qualify. For every
proposed merge, compare all live segments with inclusive endpoints.
The phi result starts at the block entry. The input lives through
the predecessor terminator. Two values sharing any position cannot
use this rule.

* Move tries to recolor the input into the phi's slot and then
  tries the reverse direction. It made 67 moves.
* Group joins nonconflicting sets before assigning any slot. It
  made 161 merges. In order of earliest start, it assigns each set
  the first slot free for all its segments.
* Joint adds R146's short address and cast homes to Group.

| Build | Source instructions | Decoder stack operands | Match finder stack operands | Text bytes |
|---|---:|---:|---:|---:|
| R140 | 17,521,919 | 1,910,231 | 2,255,201 | 976,023 |
| Move | 17,467,724 | 1,857,297 | 2,255,201 | 975,364 |
| Group | 17,391,960 | 1,804,363 | 2,232,351 | 972,639 |
| R146 Cast | 17,313,809 | 1,777,886 | 2,180,101 | 975,387 |
| Joint | 17,183,985 | 1,672,018 | 2,157,251 | 972,003 |

### Cost of checking interference

The first implementation compared each set with every previously
placed member in the candidate slot. An initial 16-trial build
test found 21.6% and 16.7% overhead for Group and Joint over R140.
For the second implementation we kept the same merges and ordering
and replaced the slot search. Each instruction position has a
64-bit mask of occupied slots. OR the masks over all segments of
a set, find the lowest free bit and mark it over those segments.
When all bits are taken, try the next bank of 64 slots.

We repeated the test on the same bitcode with both implementations
and the control in one run. We pinned one CPU and used 16 randomized
trials in reverse pairs. Every output matched its original object.
These ratios use R140 within the test binary as the denominator.

| Build | First fit by pair checks | First fit by masks |
|---|---:|---:|
| Group | 1.213 | 1.018 |
| Joint | 1.201 | 1.028 |

### Native results

The paired native run used the original objects and checked
streams and placement as in R146. We used 24 trials per placement
and seeds 147 and 1147.

| Build | Periodic Zstd / R140 | Source Zstd / R140 |
|---|---:|---:|
| Move | 1.0030 | 0.9984 |
| Group | 0.9916 | 0.9944 |
| R146 Cast | 0.9950 | 1.0004 |
| Joint | 0.9873 | 0.9975 |

All eight paired bootstrap intervals included one. Against R130,
Joint took 0.8889 and 0.9499 on Zstd, 0.9761 and 1.0000 on LZ4,
and 1.0050 and 1.0058 on zlib. Replacing the search cut build
time but the native result does not justify changing spill
assignment on its own. Keep the mask version for the combined test.

## R148 Share loop spill slots and keep early reads in registers

The R146 and R147 changes can run together. First reserve a free register
for the early users of a spilled cast or address. Keep its stack home.
Then try to remove loop edge copies by grouping compatible spilled phi
ranges. See [loop spills](../../docs/LLVM.md#loop-spills) for the limits.
The 38-module object had 161 merges and 155 operand substitutions.
The allocator found them from the live ranges alone.

Use the R145 command with `--loop-spills` before `--chain-blocks`.
I screened eight builds on the R132 inputs with 40 trials per placement,
seeds 148 and 1148, BMI2 throughout. Times below are relative to R130,
with matched entry offsets and pairs from the same trial. All streams
passed the reference checks.

| Zstd build | periodic | source |
| --- | ---: | ---: |
| R140 | 0.895 | 0.946 |
| R145 | 0.882 | 0.927 |
| R145 with loop spills | 0.859 | 0.916 |
| Also reuse reloads and lend RSI | 0.850 | 0.907 |
| All four changes without block chaining | 0.871 | 0.928 |

For loop spills the paired bootstrap intervals were 0.848–0.870 and
0.904–0.925. LZ4 took 0.994× and 0.982×, zlib 0.994× and 0.995×.
At natural placement Zstd still took 1.179× and 1.162× Clang.
Source retired 17,043,748 guest instructions against 17,363,225
for R145 and 19,004,673 for R130. Text fell from 985,734 bytes in
R130 to 958,991. The extra reload and RSI experiments saved less
than another percentage point each input together. I left them out
given the extra clobber and invalidation checks they would require.

The two short build samples disagreed (+2.0% and +6.4%). I rebuilt
the clean implementation and checked byte identity against the
screened objects on every run. In 32 new pinned trials with randomized
order reversed in alternate trials, R130, R145 and this build took
391, 397 and 411 ms (medians). Median paired ratios to R130 were
1.018 and 1.037. The compile margin is small.

LLVM 18 and 23 matched Clang on 24 loop functions in three modes.
The LLVM 23 object suite passed. Both SQLite workloads also matched
with loop spills alone and with the full option sequence.

## R149 Recheck encoder and decoder headroom after block chaining

Repeat the [R135 swap experiment](#r135-codec-function-swaps) with
`--chained --seed 149 --trials 40`. This uses the R145 option sequence
including split guards. I used the saved R145 compiler. These are
20 forward/reverse pairs in each group, with both copies linked and
each binding checked against the reference streams.

Here every entry measures **total** time (compression plus decompression)
relative to unchanged bindings. FC places the Fiat body first, CF the
Clang body first. The last column replaces Clang bodies with Fiat ones.

| Input | Function | Clang in Fiat FC / CF | Fiat in Clang FC / CF |
| --- | --- | ---: | ---: |
| Periodic | ZSTD_encodeSequences | 0.913 / 0.921 | 1.123 / 1.101 |
| Periodic | ZSTD_compressBlock_doubleFast | 0.953 / 0.955 | 1.102 / 1.071 |
| Periodic | ZSTD_decompressSequences | 0.987 / 0.976 | 1.026 / 1.023 |
| Periodic | All five | 0.852 / 0.840 | 1.225 / 1.205 |
| Source | ZSTD_encodeSequences | 0.940 / 0.960 | 1.069 / 1.057 |
| Source | ZSTD_compressBlock_doubleFast | 0.939 / 0.951 | 1.080 / 1.046 |
| Source | ZSTD_decompressSequences | 0.996 / 0.980 | 1.017 / 1.004 |
| Source | All five | 0.867 / 0.876 | 1.155 / 1.125 |

On source, swapping just the decoder into Fiat reduced the decode
phase to 0.949 / 0.941, compared with 0.892 / 0.876 at R135.
Encoding looks more promising. In the intact R148 source trace
the sequence encoder still ran 3,758,920 guest instructions,
unchanged from R145. The match finder fell from 6,556,636 to
6,474,527. Neither count predicts a specific timing gain. The swap
changes the ABI and module boundaries, and isolated savings can
interact. This round leaves production code unchanged.

## R150 Reprice branches after allocation

The R145 layout precedes register assignment. I tried a second
layout after allocation in a local build. On conditional edges to
a phi block, Triangle multiplies the weight by four if the other
successor also leads directly there by a single edge. Copies uses
the same factor when any incoming value lacks the destination home.

Speculate tried to issue up to three phi copies before a branch
instead of putting them behind a conditional edge. The prototype
required source homes, destinations in registers marked free at
the terminator, and no active repairs or streams. It skipped blocks
with local windows and functions with preheader reloads. This
screen does not establish flag preservation or safety on every
untaken edge. I kept it out of the compiler.

| Variant | Source guest instructions | Text bytes | Periodic Zstd | Source Zstd |
| --- | ---: | ---: | ---: | ---: |
| R145 | 17,363,225 | 962,898 | 1 | 1 |
| Triangle | 17,291,506 | 966,386 | 0.996 | 0.991 |
| Copies | 17,272,261 | 959,572 | 0.995 | 0.997 |
| Speculate | 17,357,524 | 959,402 | 1.017 | 0.999 |
| Copies and Speculate | 17,266,601 | 957,557 | 1.000 | 0.999 |

These are matched ratios to R145 in the R132 harness, 24 trials per
placement, seeds 150 and 1150. All outputs matched. Triangle
favored 1,344 edges, Copies 6,819. With Copies, 346 branches
used speculative moves. In the match finder, dynamic jumps went
from 684,003 to 665,533 with Copies. All eight paired bootstrap
intervals included 1. The combined build took 344 and 359 ms
against 335 and 346 ms for R145 in the two short compile samples.

## R151 Discover unary memory updates

Run `PYTHONPATH=tools python3 benchmarks/meaning/memory_updates.py --native`
on x86-64 Linux with Clang. Omit `--native` to run only discovery and
proof. Neither path uses codec data.

Start from the unary operations and their costs in `lib/x64.fi`.
Find binary operations with an equivalent constant operand on either
side. Check the opcode and extension against both the register and
non-locking read/write memory patterns in the vendored XED data.
The solver composes Fiat load, arithmetic and store effects on one
side. On the other it gathers bytes from a symbolic address, applies
the unary operation and scatters the result. It checks equality of
the entire memory array, including bytes outside the update.

There were 24 unsatisfiable mismatch queries across INC, DEC, NEG
and NOT at 32 and 64 bits. This assumes that each XED memory twin
uses the register operation on the addressed word. The proof covers
ordinary writable memory with dead flags. It does not establish
atomicity, fault behavior or the encoding itself. The native check
compares each of eight forms with load, register operation and store
on 4,096 buffers at unaligned indexed addresses. The first test
harness accidentally allocated empty buffers for its zero case.
After fixing the length and checking bounds before each call,
all 32,768 comparisons passed in repeated runs.

### Whole codec

A local R145 variant folded adjacent single-use simple load, binary
operation and simple store to the identical pointer. Loops found
69 sites. All found 79. Index also allowed folding the scaled address
when both uses belonged to this same update. For the R132 inputs
I used 24 trials per placement, seeds 151 and 1151, paired to R145.

| Scope | Source guest instructions | Text bytes | Periodic Zstd | Source Zstd |
| --- | ---: | ---: | ---: | ---: |
| R145 | 17,363,225 | 962,898 | 1 | 1 |
| Loops | 17,137,941 | 962,335 | 0.986 | 0.999 |
| All with Index | 17,036,691 | 962,039 | 1.008 | 0.993 |
| Loops with Index | 17,036,695 | 962,115 | 1.009 | 0.991 |
| All | 17,137,935 | 962,199 | 0.994 | 0.996 |

Every interval included 1. All with Index took 368 and 340 ms
to compile, against 368 and 336 ms for R145. Its histogram ran
402,065 instructions against 717,902. This explains almost the
entire dynamic saving. In LLVM 23's Sapphire Rapids instruction
tables, an indexed 32-bit INC takes four micro-ops. A load,
register INC and store take one, one and two. The Fiat cost of
the separate ADD by one with load and store is seven. The script
reports it without assuming a price for the memory INC.

## R152 Repeat the checkpoint on three inputs

### Held inputs and controls

I used the intact 38-module BMI2 build from R132. The baseline is
R130 with `--bitstream`, via the R137 placement executable. The
R145 control and R148 candidate use the saved R148 placement binary.
Both enable block chaining, split guards, delayed reads and bitstream
lowering. Only the candidate enables loop spills. No tuning changed
between inputs. In addition to the R132 pair, the third input is the
first 262,144 bytes of SQLite 3.46.1's amalgamation, SHA-256
`eb7427b9cbbc7093c6441da094a3e62ee3b8646ea9adb5286ef383642fb98175`.

For each input run `benchmarks/meaning/vector_blocks.py` with these
options and the R132 paths. Use seeds 152, 1152 and 2152 respectively.
Omit `--input` on periodic data. Each trial includes Clang and all
three Fiat builds. Each executable must match the reference streams.

```sh
--trials 96 --previous build/llvm-placement-r137 \
  --variant="@previous --bitstream" \
  --variant="--chain-blocks --split-guards --delay-reads --bitstream" \
  --variant="--loop-spills --chain-blocks --split-guards --delay-reads --bitstream"
```

Use `placement_pairs.py LOG 2 0` to pool the four matched offsets.
The intervals resample forward/reverse pairs. Only the last column
uses natural placement. All times include both compression and
decompression.

| Input | LZ4 / R130 | zlib / R130 | Zstd / R130 | Zstd / R145 | Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Periodic | 0.988 | 0.999 | 0.861 [0.849, 0.874] | 0.982 | 1.219 |
| Source | 0.983 | 0.999 | 0.923 [0.919, 0.928] | 0.988 | 1.140 |
| SQLite source | 0.985 | 0.998 | 0.917 [0.910, 0.926] | 0.994 | 1.137 |

The periodic input cleared the 10% target. Both source inputs missed
it. The increment over R145 was uncertain on SQLite source, where
the interval was 0.984 to 1.007. Treat the three inputs separately.

### Compile cost

Text was 985,734, 962,898 and 958,991 bytes. The short build samples
in the runtime harness varied widely. I timed two separate 80-trial
runs on a pinned core and verified the bytes against the three
natural objects on every build. Measurement includes starting the
compiler, reading bitcode and writing the object. Each randomized
order runs again in reverse. The first run used a local driver.
The second used the checked-in version with fresh output files.
For example, with the R148 binary installed as `build/llvm-object`:

```sh
taskset -c 2 python3 benchmarks/meaning/compile_pairs.py "$d/bmi.bc" \
  --seed 2152 --trials 80 \
  --variant="build/llvm-r130 --bitstream" \
  --variant="build/llvm-object --chain-blocks --split-guards --delay-reads --bitstream" \
  --variant="build/llvm-object --loop-spills --chain-blocks --split-guards --delay-reads --bitstream" \
  --expect "$runs/run-natural-0.o" --expect "$runs/run-natural-1.o" --expect "$runs/run-natural-2.o"
```

| Seed | R130 ms | R145 ms | R148 ms | Paired R148 / R130 |
| --- | ---: | ---: | ---: | ---: |
| 152 | 622 | 621 | 629 | 1.016 [0.998, 1.032] |
| 2152 | 1070 | 1090 | 1069 | 1.024 [0.986, 1.075] |

Ratios are medians of paired times. The second run had enough noise
that its interval extends beyond the 5% overhead budget. Other work
ran on separate cores of the same VM. Absolute build times here
should not be compared to previous rounds.

### Differential checks

The new generator permutes loop state on two to five switch arms
and again at the backedge. It mixes calls, aliased loads and stores,
integer casts and arithmetic. Every eighth module includes 282
loop-carried values to stress the fallback beyond four slot banks.

```sh
python3 benchmarks/meaning/spill_loops.py "$d/spill-test" --seed 64 --trials 256 \
  --options=--loop-spills \
  --options="--loop-spills --chain-blocks --split-guards --delay-reads --bitstream"
```

Both modes matched Clang 23 on 3,072 functions with 192 inputs each.
Each recorded 51,345 joins and 2,874 early reads. The default
16-module run also passed. These checks exercise the allocator.
They do not prove arbitrary CFGs correct.

## R153 Verify both orientations of a register select

### Matching by effect

Run `PYTHONPATH=tools python3 benchmarks/meaning/select_forms.py`.
Take the integer predicates from `lib/llvm.fi`, execute the x86-64
comparison meaning and enumerate register forms with the emitter's
CMOV encoding shape. For each of ten predicates, check both the
direct and inverted conditions under the comparison state. Require
path coverage and the selected value on every path, with two
independent 64-bit payloads. Check the other register and memory
effects and preservation of the comparison flags. The selected
pairs have combined CMP and CMOV cost two and two micro-ops using
the worse orientation. This is a register proof for the tested
bindings. It assumes full-width ordinary pointer representations.

### Testing in the emitter

The local experiment starts at R148. An adjacent single-use
comparison can supply flags directly to a pointer select. If the
allocator writes the destination after the read point, the chosen
output can overlap the true arm. In that case invert the condition
and swap the payloads before materializing the destination.
The last variant also tried a stack source for a conditional move.

I generated 80 functions crossing ten predicates with pointer or
integer comparison inputs, both arm orders and extra live values.
All five modes matched Clang on 512 pairs per function. The tied
pointer version reversed 40 predicates in this test. None of these
80 functions exercised a memory source. The full codec did.

Here are the R132 paired measurements against R148 with 40 trials
per placement, seeds 153 and 1153. The changes accumulate down
the table. Dynamic counts cover one source round trip.

| Variant | Source instructions | Text bytes | Periodic Zstd | Source Zstd |
| --- | ---: | ---: | ---: | ---: |
| R148 | 17,043,748 | 958,991 | 1 | 1 |
| Pointer flags | 16,964,273 | 958,675 | 1.007 | 0.997 |
| Tie pointer arms | 16,937,794 | 958,620 | 0.993 | 0.999 |
| Also tie integer arms | 16,933,122 | 957,693 | 1.004 | 0.995 |
| Also read stack source | 16,931,043 | 957,393 | 0.999 | 1.000 |

All eight paired intervals included 1. The tied pointer variant
took 333 and 347 ms to build against 331 and 346 ms for R148.
It eliminated four instructions per hot encoder iteration with
no reduction in stack references. The object had 37 pointer
selects. The final variant reversed 21 predicates and used 68
stack sources. Only the checker ships in this round.

## R154 Reprice spilled definitions and address dependencies

The R148 allocator gives a phi credit for the cost of its incoming
edges and limits its length penalty to eight positions. Other long
values can lose to many short temporaries even when they lie on a
chain of address computations. A spill then adds a dependent read
before the actual load.

I tried four policies on values defined inside loops. For ordinary
values, Cap gives the same eight-position limit as a phi. Address
also counts a use twice when the resolved consumer is a load or
address calculation in a loop. Definition adds the estimated
execution frequency at the definition to account for the store.
Each change accumulates. Phi weights stay as they were. These are
frequency weights, with no instruction latency multiplier.

Busy uses the same weights as Definition, charging at most eight
positions where the number of live values exceeds the register
palette. A difference array and a prefix sum give these durations
from the live segments. It ignores holes in the available palette
due to calls and fixed operands. The compiler still honors those
constraints during assignment. The four variants were compared at
the R148 option settings. The unmodified R148 control reproduced
the checkpoint object.

Each variant matched Clang on 73,728 cases from `spill_loops.py`
(seeds 320 through 351), and passed both native SQLite checks.
These are local compiler experiments. Codec numbers use the R132
protocol with 48 trials per placement and seeds 154 and 1154.

| Variant | Source instructions | Text bytes | Periodic Zstd / R130 | Source Zstd / R130 |
| --- | ---: | ---: | ---: | ---: |
| R148 | 17,043,748 | 958,991 | 0.852 | 0.919 |
| Cap | 16,674,726 | 949,311 | 0.843 | 0.901 |
| Address | 16,588,759 | 949,141 | 0.824 | 0.898 |
| Definition | 16,357,356 | 950,090 | 0.837 | 0.891 |
| Busy | 16,360,316 | 951,292 | 0.834 | 0.891 |

Definition had matched-placement intervals of 0.828–0.845 and
0.884–0.897. Per-offset medians ranged from 0.826 to 0.848 and
0.881 to 0.907. The aggregate beat the target on both inputs.
One individual source placement missed it. LZ4 ran at 0.992 and
0.991, zlib at 1.000 and 1.003. Natural Zstd times against Clang
were 1.179 and 1.107. The comparison uses the same optimized
bitcode with Clang 23's LLVM passes disabled.

I chose Definition for the existing x86-64 `--loop-spills` option.
Address did better on periodic data but its source interval
extended to 0.910. Busy needed extra work and storage for nearly
the same point estimates. The clean build reproduced the winning
object byte for byte. Without loop spills it reproduced the R145
control. The new ranking removed all early register copies from
the previous differential test. Adding a second use at loop exit
restored coverage, and the test checks the address counter too.

LLVM 18 and 23 matched Clang on the strengthened loops. The LLVM
23 object suite passed. The two short compile samples gave 350
and 357 ms against R130's 343 and 338 ms. To check the margin
I repeated R152's `compile_pairs.py` protocol for 80 trials with
seed 154 and the saved R130, R148 and clean R154 binaries.
Every timed object matched the corresponding runtime control.
Median wall times on the shared host were 612, 623 and 624 ms.
R154's paired build ratio was 1.027 [1.013, 1.043]. A longer
runtime replication with the clean compiler is still needed.

## R155 Check the whole result of word bit operations

For SHLX, SHRX, SARX and BZHI the generator now asks whether
any setting of the 64-bit inputs can leave the upper 32 bits
nonzero. It rejects a form if the solver cannot exclude this.
For the low field this is stronger than the previous equivalence
check, which considered only defined mask counts. It does not
change the valid count domain for the low bits. Regenerating
`tools/llvm_bitstream.h` gave identical bytes.

The differential driver keeps the original four 32-bit stores and
writes four extra 64-bit results through zero extensions. Clang
and Fiat agreed on 4,096 inputs in every mode with BMI2 enabled
and disabled. The same test passed on a prototype that skipped
the final width cleanup for 32-bit bitstream markers. There were
872 such markers in the codec build.

### Native screening

These local variants were frozen on R148 before R154 changed
allocation. Index lets a folded index feed two nearby memory
operations. Long also increases the local search from six to
twelve IR positions. Both experiments extend liveness through
the uses of a shared address. The full combination also tried
skipping 32-bit cleanup before a literal multiply. That matched
just one static site with no change to the dynamic total.

| Variant | Source instructions | Text bytes | Periodic Zstd / R148 | Source Zstd / R148 |
| --- | ---: | ---: | ---: | ---: |
| R148 | 17,043,748 | 958,991 | 1 | 1 |
| Word | 16,844,224 | 956,876 | 1.005 | 0.999 |
| Index | 16,907,793 | 957,862 | 1.022 | 1.004 |
| Long | 16,907,793 | 957,793 | 1.019 | 0.995 |
| Full | 16,708,214 | 955,614 | 1.011 | 0.990 |

In 40 trials per placement (seeds 155 and 1155), Word had paired
intervals of 0.976–1.028 and 0.990–1.007. Its short build samples
took 413 and 388 ms against 400 and 369 ms for R148. Index slowed
periodic data. Full's source interval just excluded 1 at
0.980–0.9996. I kept the stronger checks. The shared-index
experiment still needs a full audit of folded consumers and
the changes gave no repeatable win across inputs.

## R156 Reuse stack copies across machine instructions

This screening continues [R142](#r142-track-reloads-by-register).
It uses R148 as the base so the results can be combined with the
other independent experiments. The prototype remembers which
aligned, eight-byte frame slot each register still represents.
An untracked byte range, an unknown store, a label or a rewind
invalidates the record. Known aligned stack stores invalidate
other registers for the same slot. Register definitions invalidate
the affected destination.

Same skips a reload into a register that still holds the value.
Store additionally drops a store of an unchanged copy to its
own slot. Move instead looks for the slot in any other register.
Both permits all three operations. This is a local experiment.
It requires a complete review of writes, labels and rewinding
before adoption.

Same skipped 867 static reloads. Store removed 21 more sites but
left the dynamic instruction count unchanged on source. Move
issued 1,594 conversions, including cases already handled by the
previous one-slot forwarding path. The counting point is before
that older path. Propagating facts through copies left the source
totals unchanged in all four variants.

| Variant | Source instructions | Text bytes | Periodic Zstd / R148 | Source Zstd / R148 |
| --- | ---: | ---: | ---: | ---: |
| R148 | 17,043,748 | 958,991 | 1 | 1 |
| Same | 16,850,270 | 956,638 | 0.997 | 0.991 |
| Store | 16,850,270 | 956,510 | 0.995 | 0.999 |
| Move | 16,879,145 | 954,321 | 0.980 | 0.995 |
| Both | 16,879,145 | 954,193 | 0.996 | 0.992 |

Each run used the R132 checks and 32 trials per placement, seeds
156 and 1156. Every paired interval included 1. The closest was
Move on periodic data at 0.968–1.0006. Same's two short compile
samples took 377 and 456 ms against 378 and 405 ms for R148.
The large variation makes these poor estimates of overhead.
There is no case here for shipping the extra tracking alone.

## R157 Combine spill priorities and register forwarding

We reran the R154 allocator with three independent changes.
Word uses the R155 high-half proof to omit the extra normalization
of 32-bit BMI2 results. Tie consumes an adjacent pointer comparison
and chooses the conditional-move direction to reuse the selected
register (R153). Same skips identical register reloads (R156).
The combinations are local experiments. The control objects for
R148, R154 and R148 with Word matched their separate builds byte
for byte.

| Build | Source instructions | Text bytes | Periodic / R130 | Source / R130 |
| --- | ---: | ---: | ---: | ---: |
| R148 | 17,043,748 | 958,991 | 0.8662 | 0.9237 |
| R154 | 16,357,356 | 950,090 | 0.8457 | 0.8955 |
| R148 + Word | 16,844,224 | 956,876 | 0.8567 | 0.9137 |
| R154 + Word | 16,210,593 | 947,402 | 0.8371 | 0.8950 |
| Add Tie | 16,210,453 | 947,039 | 0.8444 | 0.8873 |
| Add Same instead of Tie | 16,130,034 | 944,805 | 0.8378 | 0.8879 |
| Add both | 16,156,358 | 944,480 | 0.8339 | 0.8912 |

The encoder went from 3,547,178 to 3,388,372 executed instructions
with Word and Same on R154. In the native runs, every combination
on R154 had a paired 95% interval containing 1 against R154 on
both inputs. Word and Same together measured 0.9939 [0.9787, 1.0162]
on periodic and 0.9929 [0.9818, 1.0027] on source. Ratios here
use the median of paired trials within each placement. Dividing
two entries in the table gives a different estimate.

We used the R132 checks and 64 trials at each placement, seeds
157 and 1157. The independent R154 estimates against R130 were
0.8457 [0.8283, 0.8544] and 0.8955 [0.8874, 0.9036].
At natural addresses R154 took 1.175 and 1.098 times the Clang
time. Source input build medians were 323 ms for R130, 338 ms
for R154 and 339 ms for R154 with Word and Same. These short
rotations include experimental compiler paths. Use the separate
paired release builds for the compilation budget.

## R158 Price register residency with generated operation costs

We kept the R154 cap on the length penalty of a value defined
inside a loop and used four alternative scoring rules for non-phi
definitions. Each term carries its loop frequency. Phi ranking
stays fixed. The generated x86 constants in
[`llvm_strength.h`](../../tools/llvm_strength.h) give a load 5,
a stack round trip 6 and an ALU operation 1. Subtracting the load
from the round trip gives a store price of 1.

* Latency charges 5 per read, 1 per definition and another 5
  per load or GEP address use. Divide by 5 to compare against
  the untouched ranges.
* Address keeps a unit read and definition but charges 5 extra
  for each load or GEP address use.
* Store extends R154's unit address bonus to the pointer operand
  of a store.
* Bits adds one ALU cost per use in a selected bitstream form
  to the R154 count.

| Policy | Source instructions | Text bytes | Periodic / R154 | Source / R154 |
| --- | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 950,090 | 1 | 1 |
| Latency | 16,594,268 | 948,591 | 1.0051 | 1.0072 |
| Address | 16,491,504 | 952,634 | 0.9961 | 1.0098 |
| Store | 16,334,971 | 949,978 | 1.0023 | 1.0116 |
| Bits | 16,434,805 | 950,586 | 1.0083 | 1.0086 |

All four paired 95% intervals included 1 on each input. The
Store change cut 22,385 executed instructions on source but took
1.0116 [0.9955, 1.0286] times as long as R154. The latency rule
saved 1,499 static bytes while adding 236,912 executed instructions.
Keep the original scoring rule.

The R132 checks used 40 trials per matched placement with seeds
158 and 1158. R154 took 0.8400 and 0.8884 times R130 on Zstd.
The two sets of eight compile rotations gave R154 medians of
390 and 382 ms, with alternatives ranging from 354 to 411 ms.
Use the clean paired measurement for budget decisions.

## R159 Repeat the release comparison by placement

Freeze the R154 choice before the repeat. Compare the same BMI2
bitcode and driver with two Fiat builds. R130 uses `--bitstream`.
R154 uses `--loop-spills --chain-blocks --split-guards --delay-reads
--bitstream`. No other experimental options enter this comparison.
The third input is the R152 SQLite source excerpt. All three are
256 KiB. Every executable had to reproduce the Clang streams and
pass the decompression checks before timing.

We ran 128 trials at each matched entry offset and at the natural
addresses, with seeds 159, 1159 and 2159. For the matched result,
take the median paired time ratio at each offset, then the geometric
mean of those four medians. Resample adjacent reversed pairs together
across all offsets for 95% bootstrap intervals. These intervals
describe run variation on this machine. They do not measure
uncertainty about other machines or other workloads.

### Whole codec

The first three columns compare matched placements. The last
compares Zstd at the natural addresses only. For reproduction use
the [R152 invocation](#r152-repeat-the-checkpoint-on-three-inputs)
with 128 trials, omitting its middle Fiat variant and using the
saved R154 placement build for the candidate. R130 uses the R137
placement harness. Both natural objects on the source run matched
the release compiler objects byte for byte.

| Input | LZ4 / R130 | zlib / R130 | Zstd / R130 | Zstd / Clang |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.9995 | 1.0062 | 0.8398 [0.8328, 0.8501] | 1.1644 |
| Source | 0.9945 | 1.0084 | 0.8984 [0.8931, 0.9024] | 1.0988 |
| SQLite text | 0.9872 | 1.0059 | 0.8949 [0.8901, 0.9005] | 1.0884 |

All three matched Zstd point estimates cleared 10%. The interval
cleared it only on periodic data. LZ4 stayed close to baseline or
improved. The small zlib slowdown on source was measurable
[1.0036, 1.0143]. The other zlib intervals included 1.

| Zstd / R130 | +0 | +16 | +32 | +48 |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.8355 | 0.8462 | 0.8475 | 0.8300 |
| Source | 0.8964 | 0.9028 | 0.8925 | 0.9020 |
| SQLite text | 0.8950 | 0.8941 | 0.9019 | 0.8886 |

Text fell from 985,734 to 950,090 bytes. The short compile
rotations in these runs measured 353/348, 409/393 and 362/386 ms
for R130/R154. Even their directions disagree. The 80-pair
[R154 result](#r154-reprice-spilled-definitions-and-address-dependencies)
is consistent with the separate
[128-pair release comparison](#compilation-checkpoint-for-r159).

The reporting tool now accepts `--by-placement`. It uses the
same resampling for each offset separately. The individual
intervals are pointwise. Natural addresses remain outside the
matched estimate. Synthetic logs checked three and six columns,
constant ratios, a deliberately different natural result and
rejection of incomplete trials. The default report matched the
previous script on the R157 source log.

```sh
python3 benchmarks/meaning/placement_pairs.py "$d/log" 1 0 --by-placement
python3 benchmarks/meaning/spill_loops.py "$d/check" --seed 1000 --trials 512 \
  --options=--loop-spills \
  --options='--loop-spills --chain-blocks --split-guards --delay-reads --bitstream'
```

Both modes matched all 1,179,648 results apiece against the
Clang oracle. Each saw 112,877 joined spill slots and 1,002
reads from a temporary register prefix.

## R160 Keep short circuit paths adjacent

[trace_edges.py](trace_edges.py) reads the static executable, its
codec object and the corresponding QEMU trace from `vector_trace.py`.
In the linked functions, compare the next dispatched PC after each
direct jump with its target and fallthrough. Reject contradictory
traces and count ambiguous outcomes separately. A distant jump
here means an absolute difference of more than 2,048 bytes between
instruction and target addresses. This is a distance statistic.

The compiler experiments modify only the ordering weight of
existing edges. For a split guard, First favors the edge
to its second comparison. Both also favors the edge from the
second comparison to the common successor. Set each chosen
weight to four times the maximum of the original weight and the
estimated source frequency. Half uses two instead of four.
Triangles also recognizes the same two-branch shape with a
single-predecessor middle block elsewhere in the CFG.

### Executed direct transfers

All variants ran 1,146,840 unambiguous direct conditional branches
in the source trace and had zero ambiguous outcomes. The last
column includes both kinds of taken jump.

| Layout | Taken conditions | Unconditional jumps | Distant taken |
| --- | ---: | ---: | ---: |
| R154 | 473,496 | 319,997 | 170,957 |
| First | 399,258 | 319,997 | 96,719 |
| Both | 347,398 | 294,046 | 70,312 |
| Triangles | 371,737 | 291,212 | 61,654 |
| Half | 347,394 | 294,043 | 70,314 |

In `ZSTD_compressBlock_doubleFast`, Both changed taken conditional
branches from 232,163 to 105,882 for the same 522,349 conditions.
Each QEMU round trip produced the Clang stream. To inspect the
last variant in a `vector_trace.py` run, use its matching executable
and object before the next run replaces `blocks.trace`.

```sh
python3 benchmarks/meaning/trace_edges.py \
  "$d/run-natural-1-trace" "$d/run-natural-1.o" "$d/blocks.trace"
```

### Native runs

Use the R132 checks with seeds 160 and 1160, 40 trials per
placement. Both timing columns compare whole Zstd round trips
against R154. Build times are the short placement harness medians
on the same bitcode, in periodic and source run order.

| Layout | Text bytes | Periodic / R154 | Source / R154 | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 353 / 342 |
| First | 949,848 | 1.0031 | 0.9995 | 345 / 353 |
| Both | 950,125 | 1.0070 | 1.0045 | 345 / 360 |
| Triangles | 951,416 | 1.0025 | 0.9983 | 343 / 362 |
| Half | 949,750 | 1.0006 | 1.0003 | 343 / 383 |

Every paired interval included 1. Even with 100,645 fewer distant
taken jumps, Both measured 1.0045 [0.9916, 1.0170] on source.
The experiment gives no reason to change block ordering.

## R161 Derive shared literal count expressions

[The offline search](count_projections.py) starts with total
binary LLVM meanings that have costed x86 register matches. It
adds the three LLVM shifts after checking definedness for the
literal range. The grammar composes two operations with the same
right-hand literal from 1 through 8. Try a copy or one total
operation with a signed immediate. The register prices screen
the final operation only. They omit transfers, immediate encoding
and any benefit from deleting a private first operation.

The observed low bits come from the BMI2 meanings, not a workload.
For each projection (5, 6 or 8 bits), group candidates by concrete
probes. Ask Z3 whether any source makes the candidate and the
two-operation chain disagree on those bits. Require UNSAT for
the combined 32-bit, 32-to-64-bit with zero extension, and 64-bit
cases. This includes sign extension for a narrow arithmetic right
shift. One rule can cover several widths. The search produced
565 rules in 108 operator-pair and projection groups.

```sh
PYTHONPATH=tools python3 benchmarks/meaning/count_projections.py > counts.h
```

The prototype required the outer result to have exactly one use
as the count of a selected form. All 14 matches in the 38 modules
had a shared inner computation. For example, a logical right shift
by three followed by zero extension and a left shift by three
allows using the original source AND −8 for the private count.
The intermediate remains necessary for another use.

Early applies the rule before allocation. Late accepts a logical
immediate only if the earlier operand still has a live register
at the replacement. Two matches survived. A separate check put
585 generated expressions inside loops with shared operands.
A select discarded undefined shift results for out-of-range
counts. Early changed 585 sites and Late changed 361. All 1,024
inputs per function agreed with Clang, including an additional
run using the R155 Word normalization experiment. The register
mapping and the whole transformation received differential tests.
Only the scalar projections have SMT proofs.

| Prototype | Source instructions | Text bytes | Periodic / R154 | Source / R154 |
| --- | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 950,090 | 1 | 1 |
| Early | 16,516,283 | 950,157 | 0.9975 | 1.0067 |
| Late | 16,383,823 | 950,090 | 1.0034 | 0.9989 |
| Word | 16,210,593 | 947,402 | 0.9991 | 0.9971 |
| Late and Word | 16,210,593 | 947,402 | 0.9910 | 0.9961 |

Using R132 checks and 32 trials per placement (seeds 161 and
1161), Early slowed the source run to 1.0067 [1.0018, 1.0124].
The other intervals included 1. Both runs gave short build medians
of 343–355 ms for R154 and its variants. Keep the rules offline.
The generated header also compiled against LLVM 23 and returned
the expected AND and signed literal for the example.

## R162 Infer register width bounds from meanings

[The generator](width_transfers.py) takes the LLVM operation and
its definedness guard from the model. It admits six total operators
with costed native register matches plus the three shifts. Abstract
inputs cover 0 bits, 1 bit and each whole-byte width up to 64 bits.
For every pair, search for a small result bucket by asking whether
a defined result can have any bit above the proposed limit set.
Only UNSAT moves the upper bound down. Shifts also get separate
entries for literal counts 0 through 63.

```sh
PYTHONPATH=tools python3 benchmarks/meaning/width_transfers.py > widths.h
```

Of the 2,820 queries for transfer entries, 2,090 gave a bound
below 64 bits. Each entry can take several solver calls. Header
generation is offline. The experimental matcher consults the
table when a truncation might already be in the required form.
It recognizes constants and zero extensions, takes the wider
bound at selects and phis and uses the full type width on budget
exhaustion. This terminates even on cyclic graphs. Aliasing a
result extends the producer's allocation to the actual reads.
The larger search also tried eliminating contiguous low masks.

On 512 generated functions with 1,024 inputs each, all experimental
objects matched Clang. The larger search shared 140 truncations
and removed 286 masks. These tests include selects, a branch,
a phi, variable shifts, a full-width observer and a zero-extended
narrow observer. The solver proves the single-operation transfers.
Traversal and allocation received differential tests.

### Application check

Short uses a 12-node traversal budget. Deep allows 48 nodes and
also considers masks. The short version shared 15 truncations
in the codec modules. The longer search shared 17 and eliminated
no masks. Word is the separate R155 BMI2 output experiment.

| Variant | Source instructions | Text bytes | Periodic / R154 | Source / R154 |
| --- | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 950,090 | 1 | 1 |
| Short | 16,304,306 | 950,075 | 1.0025 | 1.0035 |
| Deep | 16,304,184 | 950,085 | 1.0031 | 1.0037 |
| Word | 16,210,593 | 947,402 | 0.9998 | 0.9999 |
| Short and Word | 16,104,607 | 947,378 | 0.9891 | 0.9915 |

The R132 comparisons used 40 trials per placement and seeds
162 and 1162. Neither change alone improved native times.
Together they measured 0.9891 [0.9793, 0.9980] and 0.9915
[0.9885, 0.9981]. The combination took 342 and 339 ms to
compile in the short rotations, versus 349 and 344 ms for R154.
These are small gains from a screen of several variants. Repeat
the combined choice independently before changing the compiler.

## R163 Follow spill slots through branches

Can we leave a spilled value in the emitter's result register
until its only reload? Replay the translation dispatches in order.
Start an interval on an aligned eight-byte write to a known spill
slot. Close it on the next write to that slot. Discard open
intervals on a stack pointer change or transition to another
function. This omits some long-lived spills and never assumes that
an open interval is dead. Frame labels must reproduce the ordinary
object byte for byte.

The counts below use one R154 round trip per input. One counts
closed intervals with exactly one read. Local means that read ran
in the same translation as its store. Short means it ran in one
of the next two translations. Unchanged is the subset of Short
with no write to RAX or its partial names between the store and
read. The read itself may overwrite RAX.

| Input | Writes | Reads | Closed | Zero reads | One | Local | Short | Unchanged |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Periodic | 423,613 | 1,030,645 | 422,285 | 49,387 | 261,569 | 129,006 | 4,105 | 255 |
| Source | 1,233,889 | 3,100,936 | 1,230,822 | 110,450 | 835,610 | 334,268 | 33,964 | 835 |

Most of the apparent opportunities would require a longer reservation
or a different register. The source decoder had 342,030 one-read
intervals, 78,782 local, 25,831 short and just 135 unchanged.
A surviving RAX need not hold the right value. A zero-read interval
on this path can still be live on another. These are diagnostics,
not sufficient conditions for eliminating a spill. Translation
boundaries can move with link layout. A separate link on the same
source input gave 334,304 local reads and the same 835 unchanged.

Build `llvm-object` and `llvm-allocation` from the same tree. Use
the R132 setup and omit the input option for periodic data.

```sh
python3 benchmarks/meaning/codec_spills.py --lifetimes --input "$d/source" \
  "$d/lifetimes" "$d/bmi.bc" "$LZ4/lib" "$ZLIB" "$z/lib" \
  --loop-spills --chain-blocks --split-guards --delay-reads --bitstream
```

Local checks covered a reload that writes RAX, a partial clobber,
a read-modify-write, empty and multiply read intervals, and each
kind of discontinuity. The R154 source and periodic runs reproduced
the ordinary object.

### Compilation checkpoint for R159

The independent 128-pair comparison of R130 and R154 is complete.
Run `compile_pairs.py` with seed 159 on the unchanged BMI2 bitcode,
using the two option sets from R159 and both archived objects as
`--expect` arguments. Every object matched. The two medians were
374.18 and 382.21 ms for the whole 38-module file. The median of
paired ratios was 1.0244 [1.0082, 1.0373], within the 5% budget.
This measures the uninstrumented compiler including process startup,
verification and object output.

## R164 Reassign multiple neighbors for one register

The local prototype starts with R154 after global assignment.
Record which registers can be freed at each program point by
moving an existing assignment to a register available for its
entire live range. Exclude pinned intervals, incoming arguments
and registers that would require additional saves. Consider
loop-defined spills in decreasing allocator priority.

To rescue a spill, intersect the free or movable masks across
all its live segments. For each proposed register, check every
overlapping owner again against the current occupancy. Commit
the moves together only if every owner fits. Owners of the same
register were already disjoint, so they can share a destination.
Do not move an owner twice. The search has no eviction chain
and creates no new spill.

Single restricts the move to one non-phi neighbor with one
segment and no paired assignment. Group allows multiple such
neighbors. Wide also admits multi-segment and phi-related
assignments. The one-neighbor experiment barely affected the
source trace, so we timed the two group variants.

| Policy | Spills rescued | Assignments moved | Source instructions | Decoder |
| --- | ---: | ---: | ---: | ---: |
| R154 | 0 | 0 | 16,357,356 | 4,266,125 |
| Single | 74 | 74 | 16,357,038 | 4,266,150 |
| Group | 126 | 278 | 16,278,805 | 4,189,257 |
| Wide | 191 | 622 | 16,279,110 | 4,189,257 |

The first two numeric columns are static counts over the whole
38-module build. The last two count executed guest instructions
on the source input. Group and Wide each matched Clang on
73,728 generated high-pressure loop executions with variable
shifts and indexed memory. The R132 checks used 48 trials per
placement and seeds 164 and 1164.

| Policy | Text bytes | Periodic / R154 | Source / R154 | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 327 / 352 |
| Group | 948,644 | 0.9933 [0.9874, 1.0007] | 0.9998 [0.9931, 1.0043] | 328 / 351 |
| Wide | 948,639 | 0.9929 [0.9849, 1.0027] | 0.9950 [0.9886, 1.0020] | 339 / 354 |

All intervals included 1. The extra moves in Wide left the
decoder count unchanged from Group. Keep the simpler allocator
and measure Group alongside independent changes before drawing
a conclusion about combined savings.

## R165 Schedule load chains within a loop

The experimental scheduler builds a dependency graph for contiguous
windows of 24 to 192 pure operations and simple reads, with at least
three loads. Keep stores, volatile accesses and arbitrary calls as
boundaries. For each escaping or unused value in original order,
visit its inputs depth first, emitting shared dependencies once.
Count live positions from definition to last use, extending escaping
values through the window end. Keep a change only if the sum falls.

- **Depth** requires a window containing a selected BMI2 operation.
- **Demand** visits the more register-hungry input first, breaking
  ties by longest dependency using the operation latencies.
- **All** runs Depth without the BMI2 requirement.
- **Early** runs All and moves independent loads up by at most
  one modeled load latency in positions, respecting producer order.

On the 38-module input Depth changed four windows, taking their
total from 1,808 live positions to 1,630. All changed 144 windows
(147,846 to 141,371). These are local estimates before allocation.
All four policies matched Clang on 98,304 generated loop executions
each (32 seeds of 24 kernels and 128 arguments with indexed reads,
arithmetic and masked shifts). The test exercised 122 to 143
changed windows per policy.

### Source trace

Count the entire round trip, then break down the sequence encoder.
The stack column counts all instructions using RSP in a memory
address, including LEA. Copies are register-to-register MOVs.

| Order | Entire trace | Encoder | Stack | Copies | LEA |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 3,547,178 | 1,058,834 | 555,895 | 317,662 |
| Depth | 16,410,272 | 3,600,110 | 873,563 | 714,697 | 423,530 |
| Demand | 16,436,737 | 3,626,575 | 900,030 | 714,695 | 397,063 |
| All | 16,374,041 | 3,600,110 | 873,563 | 714,697 | 423,530 |
| Early | 16,479,911 | 3,705,980 | 1,058,834 | 661,763 | 397,063 |

### Whole-codec timing

Use R132 with 40 trials per placement, seeds 165 and 1165.
Report paired Zstd time divided by R154 and median build times (eight runs each)
in periodic / source order.

| Order | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 386 / 354 |
| Depth | 949,972 | 0.9932 [0.9861, 1.0103] | 0.9968 [0.9923, 1.0051] | 372 / 373 |
| Demand | 949,981 | 1.0046 [0.9937, 1.0126] | 0.9976 [0.9917, 1.0068] | 378 / 367 |
| All | 947,720 | 0.9920 [0.9818, 1.0020] | 0.9951 [0.9876, 1.0024] | 363 / 380 |
| Early | 947,725 | 1.0021 [0.9931, 1.0105] | 1.0054 [0.9990, 1.0128] | 365 / 372 |

All eight intervals include 1. Even with the smaller instruction
footprint of All, the observed reduction in stack references does
not establish a standalone speedup. Keep R154. Test Depth jointly
with changes to the allocation and width passes.

## R166 Hold out three binary inputs

Keep the R159 binaries and all compiler choices fixed. For each
row take exactly the first 262,144 bytes of the named input.
DVI concatenates bzip2 1.0.8 sample1.ref and sample2.ref before
truncation. Code uses the ELF .text section of the R130 codec
object, extracted with llvm-objcopy. PDF uses zlib's
doc/crc-doc.1.0.pdf. These are byte samples for compression.
No format decoder is involved.

| Input | Seed | SHA-256 of sample |
| --- | ---: | --- |
| DVI | 1166 | `3f41cec2ef5973827c2c80009d0dd5fdabb28b5a95811edffae045523cd1234d` |
| Code | 2166 | `a4b5fa6c183de9265e150a9b1753ac2a4913dbdcb39f7ad5a26c50023013228d` |
| PDF | 3166 | `0b06eed09e9c6dcd2269764937b7d710c21c96ddf3fdd5e948cbf0226bb07bc3` |

Use R159 with 64 trials at each matched offset plus natural
addresses. First compare each executable's streams to Clang.
The first three columns of ratios summarize paired times over
matched placements. The Clang comparison uses natural addresses.

| Input | LZ4 / R130 | zlib / R130 | Zstd / R130 | Zstd / Clang |
| --- | ---: | ---: | ---: | ---: |
| DVI | 0.9780 | 1.0085 | 0.8913 [0.8856, 0.8973] | 1.1082 |
| Code | 0.9884 | 1.0130 | 0.9170 [0.9092, 0.9269] | 1.1633 |
| PDF | 0.9888 | 0.9950 | 0.9589 [0.9444, 0.9691] | 1.1989 |

| Zstd / R130 | +0 | +16 | +32 | +48 | R130 / R154 build ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| DVI | 0.8826 | 0.8955 | 0.8976 | 0.8897 | 339 / 347 |
| Code | 0.9126 | 0.9071 | 0.9217 | 0.9269 | 448 / 524 |
| PDF | 0.9465 | 0.9816 | 0.9566 | 0.9512 | 532 / 532 |

Only DVI cleared 10% at all four offsets. The four-placement intervals
exclude 10% on the other side for Code and PDF. R154 cut time by
8.3% and 4.1% there. The zlib increase is small but measurable
for DVI [1.0025, 1.0138] and Code [1.0032, 1.0205]. PDF had no
clear zlib change.

The build column gives medians of eight runs in each session on
the same bitcode. No sample data enters compilation. The Code
session exceeded the 5% budget in that short rotation. Background
builds shared the machine and the three sessions varied widely.
Use the [128-pair compiler comparison](#compilation-checkpoint-for-r159)
for the isolated estimate. All six natural objects matched their
saved release objects exactly. R154 still emits 950,090 bytes
against 985,734. No tuning or compiler changes in this round.

## R167 Model frequently executed paths

[The replay tool](path_mca.py) takes a static x86 executable and
the QEMU translation trace for one input. For each requested
function, choose the most frequently entered translation, breaking
ties by address. Count successive paths from that entry back to
itself, stopping at a function boundary or after 128 translations.
Replay the most common complete path 100 times on the LLVM 23
Sapphire Rapids model. Keep branch instructions but replace
direct destinations with a local label. Check the modeled
instruction count against the observed path.

This is a repeated trace fragment. It need not equal one source
iteration or one hardware loop. The model omits branch prediction
and fetch placement. It defaults to independent loads and stores,
including spills. The optional `--ordered` mode instead permits
aliasing between memory operations. Neither supplies real alias
information.

### One source round trip

The table shows the number of times the selected path ran divided
by visits to its entry, then instructions, micro-ops and cycles per
replay. The Fiat configuration is R154. The control uses the same
BMI2 bitcode with the R132 Clang flags. Both output streams agreed.

| Function | Compiler | Path / visits | Instructions | Micro-ops | Cycles |
| --- | --- | ---: | ---: | ---: | ---: |
| ZSTD_encodeSequences | Fiat | 26,465 / 26,467 | 134 | 138 | 24.30 |
| | Clang | 26,465 / 26,467 | 104 | 106 | 18.35 |
| ZSTD_compressBlock_doubleFast | Fiat | 11,425 / 37,550 | 75 | 81 | 14.26 |
| | Clang | 11,425 / 37,550 | 61 | 65 | 11.18 |
| ZSTD_decompressSequences | Fiat | 22,721 / 26,469 | 159 | 173 | 29.81 |
| | Clang | 22,534 / 26,469 | 141 | 173 | 30.24 |
| HIST_count_parallel_wksp | Fiat | 5,720 / 5,728 | 114 | 117 | 34.22 |
| | Clang | 5,720 / 5,728 | 50 | 95 | 17.15 |
| ZSTD_buildSequencesStatistics | Fiat | 26,461 / 26,467 | 27 | 28 | 5.22 |
| | Clang | 26,462 / 26,469 | 20 | 22 | 12.17 |

The encoder is particularly useful because its path repeats on
almost every visit. Enabling memory ordering changed its estimates
to 275.12 and 127.10 cycles. The path through doubleFast covers
under a third of its entry visits. Do not extrapolate it to the
whole function.

Replaying the R151 histogram experiment gives a useful warning.
The indexed memory update cut its repeated path from 113 to 58
instructions, from 119 to 96 micro-ops and from 34.19 to 17.15
modeled cycles. R151 found no corresponding whole-codec improvement.
The model misses actual address conflicts. Other work also limits
the whole codec.

On the R154 encoder, R165 Depth increased the path from 134 to
136 instructions but reduced micro-ops to 130 and modeled cycles
to 22.45. The R162 width experiment reached 128 instructions,
132 micro-ops and 22.85 cycles. R164 Group reduced the decoder
to 156 instructions, 169 micro-ops and 29.31 cycles. None of
these estimates substitutes for a timing interval.

Use the R159 source run directory with its original objects.
The trace driver overwrites the log for each executable. Keep
the last executable and trace together. Use `--variants 0` to
trace Clang alone. Repeat the last command with `--ordered` to
check sensitivity.

```sh
python3 benchmarks/meaning/vector_trace.py "$d" "$LZ4/lib" "$ZLIB" "$z/lib" \
  --variants 2 --input "$source"
python3 benchmarks/meaning/path_mca.py "$d/run-natural-1-trace" "$d/blocks.trace" \
  ZSTD_encodeSequences ZSTD_compressBlock_doubleFast ZSTD_decompressSequences \
  HIST_count_parallel_wksp ZSTD_buildSequencesStatistics
```

## R168 Combine the independent loop experiments

Start at R154. Add the R151 indexed memory updates (**M**),
R162 Short and Word together (**W**), R165 Depth (**D**),
R164 Group (**G**) and R160 Both (**B**). Check that the
individual W, D, G and B configurations reproduce their
separate objects byte for byte. Every native candidate must
match the Clang streams at all five placements.

### Source round trip

| Options | Guest instructions | Sequence encoder | Sequence decoder | Encoder stack references |
| --- | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 3,547,178 | 4,266,125 | 1,058,834 |
| M | 16,027,273 | 3,547,178 | 4,266,125 | 1,058,834 |
| MW | 15,774,524 | 3,388,372 | 4,266,131 | 1,058,834 |
| MWD | 15,827,438 | 3,441,302 | 4,266,131 | 820,629 |
| MWG | 15,696,034 | 3,388,372 | 4,189,263 | 1,058,834 |
| MWDG | 15,748,956 | 3,441,302 | 4,189,263 | 820,629 |
| MWDGB | 15,754,357 | 3,441,302 | 4,189,263 | 820,629 |

Adding D to MW reduces stack references in the encoder
by 238,205 but increases its register copies from 370,622
to 608,823. Its R167 repeated path goes from 128 instructions,
132 micro-ops and 22.85 modeled cycles to 130 instructions,
122 micro-ops and 26.25 modeled cycles.

### Native Zstd

Use R132 with 64 trials per placement and seeds 168 and 1168.
Times are ratios to R154 at matched addresses. Build times
are medians of eight rotations per session, periodic / source.

| Options | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 510 / 375 |
| M | 949,351 | 1.0043 [0.9889, 1.0219] | 0.9942 [0.9813, 1.0027] | 440 / 374 |
| MW | 946,575 | 1.0102 [0.9921, 1.0213] | 0.9849 [0.9788, 0.9954] | 448 / 378 |
| MWD | 946,463 | 1.0061 [0.9912, 1.0169] | 0.9867 [0.9788, 0.9976] | 458 / 379 |
| MWG | 945,312 | 1.0033 [0.9928, 1.0200] | 0.9857 [0.9758, 0.9955] | 473 / 380 |
| MWDG | 945,200 | 1.0030 [0.9888, 1.0258] | 0.9899 [0.9787, 1.0030] | 492 / 391 |
| MWDGB | 945,309 | 1.0096 [0.9860, 1.0266] | 0.9852 [0.9741, 0.9937] | 460 / 382 |

Relative to R130, MW took 0.8475 on periodic and 0.8808 on
source. Its gain over R154 on source did not carry over to
periodic data. Every periodic interval against R154 includes
1. Build times varied substantially, even for the two unchanged
controls. The short rotations cannot certify a 5% budget.
Keep these combinations out of the compiler and repeat W alone.

## R169 Assign short local ranges to temporary registers

R143 tried one scratch role. Here start with the R154 assignments
and consider spills with one segment inside a loop, no phi,
no pinned home or early assignment and an end before the
terminator. Limit the difference between first and last positions
to 80. Intersect the available roles at every instruction including
the endpoints. Reserve each chosen register through the last
use before assigning the next range.

Result lends RAX. Right lends RSI. All tries RAX, RDI and RSI
in that order. The ordinary search uses spill order. Earliest
end sorts the candidates by last use. Final read permits RAX
at the last use for selected operations that can consume it
before overwriting it. The experimental masks inspect operand
homes and the current instruction class, including BMI2 shifts,
simple addresses, folded indices and scalar memory operations.

### Source round trip

The assignment counts are static totals for the 38-module
build. The last three columns count executed guest instructions.

| Policy | RAX | RDI | RSI | Entire trace | Encoder | Decoder |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R154 | 0 | 0 | 0 | 16,357,356 | 3,547,178 | 4,266,125 |
| Result | 255 | 0 | 0 | 16,089,945 | 3,467,779 | 4,082,466 |
| Right | 0 | 0 | 150 | 16,091,345 | 3,467,777 | 4,082,466 |
| All | 256 | 5 | 83 | 15,954,789 | 3,361,911 | 4,055,985 |
| Earliest end | 255 | 6 | 85 | 15,952,916 | 3,361,911 | 4,055,985 |
| Result with final read | 259 | 0 | 0 | 16,036,915 | 3,414,845 | 4,082,370 |
| All with final read | 259 | 8 | 81 | 15,954,693 | 3,361,911 | 4,055,889 |

All six experiments matched Clang on 110,592 executions each of
[spill_loops.py](spill_loops.py) using seeds 1536–1583. They also
passed both native SQLite workloads. The SQLite builds seldom
used the new assignments. Fused regions, implicit scratch uses
and changes to a fallback remain reasons to keep this experimental.

### Native Zstd

Use R132 with 48 trials per placement and seeds 169 and 1169.
Report matched ratios to R154 and median build times over eight
rotations, periodic / source.

| Policy | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 356 / 358 |
| Result | 946,637 | 0.9926 [0.9827, 1.0051] | 0.9911 [0.9780, 1.0060] | 342 / 360 |
| Right | 948,273 | 0.9942 [0.9819, 1.0015] | 0.9881 [0.9805, 0.9980] | 348 / 350 |
| All | 945,596 | 0.9716 [0.9556, 0.9806] | 0.9823 [0.9739, 0.9898] | 339 / 355 |
| Earliest end | 945,596 | 0.9757 [0.9658, 0.9928] | 0.9865 [0.9750, 0.9971] | 351 / 362 |
| Result with final read | 946,553 | 0.9916 [0.9791, 1.0045] | 0.9810 [0.9722, 0.9925] | 352 / 355 |
| All with final read | 945,512 | 0.9751 [0.9638, 0.9896] | 0.9941 [0.9842, 1.0064] | 349 / 355 |

All improved both point estimates with intervals below 1.
Relative to R130 the ratios were 0.8191 [0.8094, 0.8305]
on periodic and 0.8808 [0.8737, 0.8903] on source. Both
versions with just one temporary register had intervals
including 1 on periodic data. Keep All as a reference for
testing stricter clobber checks. No production change.

## R170 Stress temporary registers in bitstream loops

[bit_loops.py](bit_loops.py) generates 24 functions per seed.
Each loop keeps 8–25 values live through a permuted backedge.
Within each iteration, select 24–64 operations with random
dependencies. Include 32- and 64-bit variable shifts with masked
counts, low-field masks, arithmetic, selects, truncations, signed
and unsigned extensions and indexed loads and stores. Each index
is in the initialized 64-word array. The driver observes the
entire array and return value separately after each call.

```sh
python3 benchmarks/meaning/bit_loops.py "$d/pressure" --trials 512
```

Run on native x86-64 with BMI2. The public script defaults to
the bitstream selector alone and the complete R154 configuration.
Each run needs a fresh directory. On a mismatch, the seed, kernel,
input number and output word identify the failing case. Word 64
is the return value.

The local experiment used seeds 0–511 with 128 inputs per
function. Each row matched the Clang oracle on 1,572,864
executions. Every build selected 135,160 variable shifts.
The following counts are static assignments made by the R169
experimental allocator, summed over all 512 modules.

| Policy | RAX | RDI | RSI |
| --- | ---: | ---: | ---: |
| R154 | 0 | 0 | 0 |
| Result | 5,042 | 0 | 0 |
| Right | 0 | 0 | 18,915 |
| All | 5,170 | 9,387 | 8,468 |
| Earliest end | 5,048 | 9,484 | 8,514 |
| Result with final read | 12,960 | 0 | 0 |
| All with final read | 13,018 | 2,733 | 8,023 |

This test exercises pure integer recipes, private BMI2 forms,
memory and backedges. It does not establish scratch availability
for arbitrary instructions, calls, region fusion or exceptional
paths. The public script also passed a separate 16-seed run in
both default modes, with 49,152 matching executions per mode.

## R171 Separate compilation costs from execution time

A local R154 build reads the compiler thread's CPU clock at
stage boundaries. Attribute each interval to the boundary it
reaches. This is approximate when an early exit skips a boundary.
Take the median of nine builds per stage in milliseconds. Totals
sum those medians from context setup through emission, excluding
process startup, final file output and teardown. Instrumentation
did not change either object.

| Stage | Codec module | SQLite |
| --- | ---: | ---: |
| Parse | 74.0 | 150.2 |
| Verify | 34.0 | 70.9 |
| Loop optimization | 20.1 | 25.3 |
| Layout | 19.5 | 7.2 |
| Define positions | 21.1 | 26.4 |
| Live ranges and weights | 41.9 | 45.8 |
| Assign registers | 24.5 | 23.5 |
| Residency | 17.4 | 19.9 |
| Emission interval | 47.3 | 71.3 |
| All stages | 338.4 | 484.1 |

The first experiment cached the folding decision at each
position, the block start for each position or the predecessor
terminators for each block. On the codec module none of these
alone saved more than 2% of compiler CPU time. For the release
test retain just the fold cache and skip a block lookup on a
local use. This version also produced identical objects for
both modules.

Use [compile_pairs.py](compile_pairs.py) on the 38-module
bitcode, with 96 trials pinned to one core, seed 171. The
process time includes parsing, verification, code generation
and object output. Compare every object with the original
R130 or R154 file as appropriate.

| Build | Median ms | Paired ratio to R130 |
| --- | ---: | ---: |
| R130 | 392.97 | 1 |
| R154 | 395.94 | 1.0099 [1.0002, 1.0311] |
| Cache and local lookup | 397.73 | 1.0018 [0.9877, 1.0287] |

The direct paired ratio to R154 is 1.0013 [0.9913, 1.0238].
Paired medians need not equal the ratio of the two medians.
All objects matched. Keep the existing live-range builder.

## R172 Repeat width inference and word selection

Freeze the [R162](#r162-infer-register-width-bounds-from-meanings)
Short and Word experiment. Infer a bound with a 12-node budget
and use the full word result of the chosen 32-bit BMI2 forms.
This run includes neither memory updates nor experimental
register loans. On the 38-module input the matcher shares
15 truncations and skips 872 normalizations. Text falls from
950,090 to 947,378 bytes. The source run's natural candidate
object matched the saved R162 experiment byte for byte.

Use the three R159 inputs, seeds 172, 1172 and 2172 with 96
trials per placement. Report paired Zstd ratios for whole round
trips across the four matched placements. The last column gives
the candidate at natural addresses against the Clang executable.

| Input | R154 / R130 | Candidate / R130 | Candidate / R154 | Candidate / Clang |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.8420 | 0.8377 [0.8295, 0.8444] | 0.9855 [0.9740, 0.9961] | 1.1874 |
| Source | 0.8926 | 0.8854 [0.8799, 0.8920] | 0.9943 [0.9872, 0.9994] | 1.0898 |
| SQLite text | 0.8931 | 0.8921 [0.8855, 0.8971] | 0.9932 [0.9865, 1.0006] | 1.0877 |

All three candidate intervals against R130 cleared 10%. Against
R154 the effect was small, with the SQLite input interval still
including 1. LZ4 and zlib ratios against R130 were 0.9987 / 0.9952
on periodic, 0.9942 / 1.0020 on source and 0.9878 / 1.0013 on
SQLite text. The eight-rotation compiler medians in R130,
R154 and candidate order were 386 / 391 / 378, 419 / 414 / 411
and 402 / 395 / 401 ms. Those short runs do not isolate changes
of a few percent.

Retain the pair for a joint trial with R169. Before adoption,
check the machine count representation, alias lifetimes and
the generated table independently. No compiler change here.

## R173 Discover operand regroupings for shorter live ranges

[rotations.py](rotations.py) starts with total binary LLVM
meanings and costed register matches from x64.fi. Form all ordered
pairs on three independent inputs. Try every permutation of those
inputs. A candidate must change which input reaches the outer
operation directly. Reject higher total latency or more micro-ops.
Group by six concrete probes and ask Z3 to refute equality on
64-bit inputs and on 32-bit inputs with each intermediate truncated
to 32 bits. Only UNSAT qualifies. Check a second orientation
with the inner result on the right of both outer operations.

```sh
PYTHONPATH=tools python3 benchmarks/meaning/rotations.py > rotations.h
```

The search takes no application input. It proved 26 left forms.
Of these, 22 also hold on the right. The local compiler experiment
kept both operation codes unchanged, required the mirrored proof
and identical inner and outer codes for right forms, and dropped
poison-generating flags when regrouping. The checks cover the
expressions. Moving instructions and assigning registers still
require separate validation.

In loop blocks of at least 12 instructions, visit pairs in reverse
order. Require three distinct nonconstant leaves and a single use
of the inner operation. Estimate the saving as the number of
single-use leaves consumed by the inner operation minus one,
multiplied by the gap from that operation to the outer result.
Require a score improvement of at least two. Move only pure
arithmetic after its last local input. Do not reuse a selected
operation in a second pair.

Advance moves the original pair earlier. Rotate changes the
pairing. Both permits either choice. Optimistic uses Both and
assumes all leaves die on their use. Counts are static except
for the final column, which uses the R132 source round trip.

| Choice | Rotations | Advances | Estimated saving | Guest instructions |
| --- | ---: | ---: | ---: | ---: |
| R154 | 0 | 0 | 0 | 16,357,356 |
| Advance | 0 | 33 | 465 | 16,433,296 |
| Rotate | 39 | 0 | 693 | 16,411,626 |
| Both | 34 | 16 | 850 | 16,435,012 |
| Optimistic | 29 | 83 | 1,110 | 16,434,233 |

All three policies allowing rotations matched Clang on 147,456
executions each of bit_loops.py with seeds 520–567. Use R132
with 32 trials per placement and seeds 173 and 1173. The table
gives paired Zstd ratios to R154 and median compilation times
over eight rotations, periodic / source.

| Policy | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 392 / 383 |
| Advance | 950,020 | 1.0097 [0.9777, 1.0342] | 1.0200 [1.0047, 1.0296] | 402 / 388 |
| Rotate | 949,995 | 1.0250 [1.0031, 1.0604] | 1.0051 [0.9916, 1.0155] | 374 / 372 |
| Both | 949,927 | 1.0118 [0.9843, 1.0425] | 1.0049 [0.9940, 1.0178] | 395 / 372 |
| Optimistic | 949,930 | 1.0221 [0.9869, 1.0539] | 1.0071 [0.9946, 1.0215] | 392 / 365 |

Every point estimate was slower. Advance on source and Rotate
on periodic had intervals above one. Changes in static size
were below 0.02% and all policies increased executed work.
Retain the offline discovery tool only. Reject this lifetime
estimate as a selector for regroupings.

## R174 Split live values at block entries

Insert a phi that receives the same scalar value from every
predecessor. Replace its non-phi reads in the receiving block
with that phi. This changes the available allocation boundaries
without moving the computation. Consider innermost loop blocks
of at least six instructions and inputs defined by instructions
outside the block, excluding allocas. Require at least two reads
in the block and a use elsewhere.

Local uses a single predecessor. Invariant further requires
the original definition to be outside the loop. Join permits
up to four predecessors. Wide also permits just one local use.
Counts below combine all modules for new phis and redirected
operands, followed by one source round trip for guest instructions.

| Policy | New phis | Redirected operands | Executed instructions |
| --- | ---: | ---: | ---: |
| R154 | 0 | 0 | 16,357,356 |
| Local | 548 | 1,293 | 16,433,752 |
| Invariant | 158 | 374 | 16,330,136 |
| Join | 1,166 | 3,215 | 16,673,312 |
| Wide | 5,561 | 7,610 | 17,849,463 |

Local and Invariant each matched Clang on 110,592 executions
of spill_loops.py (seeds 1700–1747). Use those two policies
for native R132 timing with 40 trials per placement, seeds
174 and 1174. Times are relative to R154. The final column
shows medians of eight builds, periodic / source.

| Policy | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 360 / 383 |
| Local | 953,204 | 1.0189 [1.0037, 1.0348] | 1.0062 [0.9958, 1.0134] | 373 / 404 |
| Invariant | 951,696 | 1.0017 [0.9895, 1.0178] | 1.0093 [0.9948, 1.0208] | 369 / 393 |

Local slowed periodic by about 1.9%. Invariant removed 27,220
instructions on the source input but neither runtime interval
excluded one. Both policies increased text and median build time.
Keep the R154 allocator.

## R175 Follow dependence cycles through stack slots

[The cycle tool](path_cycles.py) uses the observed paths from
[R167](#r167-model-frequently-executed-paths). Decode the actual
instructions with Capstone. Track individual GPR bytes, including
zeroing the upper half on 32-bit writes. Track other registers as
reported, including flags as one resource. A fixed RSP displacement
names a sequence of frame bytes. Read and write those resources
in addition to the explicit register operands. Reject calls,
returns and changes to RSP.

Read scalar `@cost` values from x64.fi and x64-ext.fi. Group
costs by mnemonic where they agree. Distinguish copies, loads,
stores and indexed or simple LEAs. Use ADD for unpriced or
ambiguous scalar operations and ordinary register extensions.
Charge a folded load to its address and memory inputs. Charging
it to the other register input as well raised the Fiat encoder
estimate from 19 to 30 because a register chain included several
adds with independent memory operands.

Each writer at the end of a traversal supplies an initial token
for the next one. Propagate the longest dependency from each token
to each final writer. For the resulting graph, find the maximum
weight of a closed walk divided by its length in traversals.
The maximum can be attained by a simple cycle, so check lengths
through the number of boundary writers. The detail option prints
instruction addresses and costs on one such cycle.

### Source paths

Entries are Fiat R154 / Clang. Free stack removes the cost of
fixed stack loads and stores while retaining the data edges.
Simple LEA charges one cycle for every LEA instead of three for
indexed forms. These are separate changes to the full model.

| Repeated path | Full | Free stack | Simple LEA |
| --- | ---: | ---: | ---: |
| Sequence encoder | 19 / 17 | 13 / 11 | 15 / 15 |
| doubleFast | 6 / 6 | 3 / 2 | 6 / 6 |
| Sequence decoder | 32 / 20 | 20 / 14 | 26 / 20 |
| Histogram | 1 / 1 | 1 / 1 | 1 / 1 |
| Sequence statistics | 1 / 1 | 1 / 1 | 1 / 1 |

The decoder cycle runs from a reload at RSP+96 through an indexed
address and a byte read, then through a store and dependent add
at RSP+40, a variable shift, a low-field extraction and an address
calculation back to the store at RSP+96. With all LEAs at one
cycle the gap halves. The encoder gap disappears in that model.

The model assumes an identical path repeats indefinitely. It
ignores resource limits, front-end stalls, branch prediction,
dependencies through other memory, partial flag updates and
unobserved paths. In particular the histogram's indexed updates
can alias. The values are diagnostic scores, not hardware cycles
per iteration or predicted speedups. No compiler change.

Use the same binary, trace and function names as path_mca.py.
Run from the repository root.

```sh
python3 benchmarks/meaning/path_cycles.py "$exe" "$trace" \
  ZSTD_encodeSequences ZSTD_decompressSequences --detail
```

Checked the cycle mean against exhaustive simple-cycle enumeration
on 1,000 random graphs of up to six operations, including cycles
that span multiple traversals. Local cases covered partial register
writes, overlapping and disjoint frame accesses, folded arithmetic,
zeroing idioms and rejection of a push.

## R176 Price scalar feedback paths at allocation

Start with innermost loops containing a selected bit operation,
up to 128 blocks. For each scalar header phi, follow its incoming
expressions backwards within the loop. Count a path only if it
returns to that same phi. Stop at other header phis. Memoize
each subproblem for the current root. Limit traversal to 64 levels
and 4,096 operand visits per loop. Use the scalar scheduler's costs
and the generated BMI2 latency. Charge a unit ALU operation for
comparisons and selects. Phi transfers themselves initially cost
zero. No benchmark names, frequencies or instruction addresses
enter the selection.

Keep paths at least one load latency long. Initially require
a load on the longest path. Root boosts just the phi's allocation
priority by half. Path also boosts its internal definitions.
Double gives those same values twice their ordinary priority.
Any uses Path and removes the load requirement. Use one bonus
per definition, even if several roots reach it.

| Policy | Paths | Guest instructions | Sequence encoder | Encoder cycle score |
| --- | ---: | ---: | ---: | ---: |
| R154 | — | 16,357,356 | 3,547,178 | 19 |
| Root | 74 | 16,383,818 | 3,573,649 | 19 |
| Path | 74 | 16,409,747 | 3,600,120 | 19 |
| Double | 74 | 16,409,784 | 3,600,114 | 19 |
| Any | 131 | 16,249,451 | 3,441,314 | 19 |

Paths are static selections. The guest counts and R175 cycle
scores use the source input. The decoder's modal path was
unchanged in all four cases. Each candidate also matched Clang
on 110,592 executions of spill_loops.py, seeds 1750–1797.

Use R132 with 48 trials per placement, seeds 176 and 1176.
Report matched ratios to R154 and eight-build medians,
periodic / source.

| Policy | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 410 / 384 |
| Root | 950,227 | 1.0048 [0.9891, 1.0189] | 1.0055 [0.9956, 1.0126] | 402 / 373 |
| Path | 950,195 | 1.0027 [0.9901, 1.0155] | 1.0077 [0.9932, 1.0188] | 396 / 378 |
| Double | 950,166 | 1.0055 [0.9918, 1.0269] | 1.0002 [0.9949, 1.0077] | 393 / 383 |
| Any | 949,327 | 1.0030 [0.9907, 1.0189] | 0.9974 [0.9903, 1.0059] | 396 / 439 |

None of the eight intervals excludes one. Despite 107,905 fewer
instructions for Any, its source timing was within 0.3% of R154.
Leave the default priority unchanged. Inspect cycles that cross
nested loops before assuming this covers the decoder recurrence.

## R177 Follow feedback paths through outer loops

The decoder recurrence crossed a 58-block outer loop with 11
header phis. Its innermost loops had only short induction chains.
Allow loops up to 512 blocks, 192 levels and 32,768 operand visits.
Keep the scope restricted to loops with selected bit operations.
R176's graph search now finds three load-dependent cycles at
that outer header, with estimated SSA costs of 23, 24 and 13.
These scores precede allocation and differ from the executed
path measurements below.

Use R176 Path and Any. Interior boosts only internal definitions
by half. Root twice doubles just the phi priority. Root plus
adds 1,024 times the estimated block frequency to each qualifying
root. The policy requiring a load selected 160 paths. Any selected
248. Keep the original allocator for unrelated values.

| Policy | Source instructions | Decoder instructions | Encoder score | Decoder score |
| --- | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 4,266,125 | 19 | 32 |
| Path | 16,407,683 | 4,318,408 | 19 | 34 |
| Interior | 16,459,873 | 4,291,112 | 27 | 34 |
| Root twice | 16,355,820 | 4,184,675 | 25 | 36 |
| Root plus | 16,331,112 | 4,159,939 | 25 | 28 |
| Any | 16,353,945 | 4,425,009 | 19 | 27 |

The scores use R175 on the most frequent observed return to each
entry. Any cut the decoder score by five while adding 158,884
decoder instructions. Root plus reduced both measures in the
decoder but raised the encoder score by six.

Use R132 with 40 trials per placement, seeds 177 and 1177.
Times compare with R154. Build times show eight-run medians,
periodic / source.

| Policy | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 358 / 379 |
| Path | 950,513 | 0.9953 [0.9819, 1.0103] | 1.0023 [0.9917, 1.0094] | 361 / 368 |
| Interior | 949,820 | 1.0062 [0.9908, 1.0185] | 1.0007 [0.9947, 1.0099] | 364 / 377 |
| Root twice | 951,062 | 0.9907 [0.9780, 1.0127] | 1.0052 [0.9981, 1.0093] | 369 / 375 |
| Root plus | 951,154 | 0.9999 [0.9887, 1.0086] | 0.9969 [0.9905, 1.0041] | 366 / 397 |
| Any | 949,521 | 0.9972 [0.9823, 1.0077] | 1.0000 [0.9896, 1.0091] | 361 / 379 |

All ten intervals include one. Root plus reduced the decoder's
instruction count by 106,186, yet whole-codec source time was
0.9969 with an interval reaching 1.0041. Do not enable an
allocation bonus for every loop with a qualifying feedback path.

## R178 Swap five functions across five inputs

Use [codec_swap.py](codec_swap.py) as in R135 with the R154
compiler. Add the following flags, supplying the R166 files in
order. The default two-input report is byte-identical on the
R149 sample log.

```sh
--loop-spills --seed 178 --trials 32 --extra "$code" --extra "$pdf" --extra "$dvi"
```

Check symbol addresses and compare output streams before timing.
Each group uses 16 randomized forward/reverse pairs. All 4,480
observations completed. Each cell reports the median paired
ratio of total compression plus decompression time relative to
the same executable layout with unchanged bindings. FC links
Fiat first, CF links Clang first. The all row includes sequence statistics
in addition to the four named functions. The two implementations
occupy different addresses in each layout.

| Input | Function | Clang in Fiat FC / CF | Fiat in Clang FC / CF |
| --- | --- | ---: | ---: |
| Periodic | Histogram | 0.989 / 1.011 | 0.995 / 1.021 |
| Periodic | Statistics | 0.996 / 1.007 | 0.989 / 1.012 |
| Periodic | Decoder | 1.020 / 1.014 | 0.987 / 1.019 |
| Periodic | Encoder | 0.892 / 0.915 | 1.088 / 1.094 |
| Periodic | doubleFast | 0.920 / 0.920 | 1.099 / 1.088 |
| Periodic | all | 0.855 / 0.869 | 1.137 / 1.182 |
| Source | Histogram | 1.005 / 0.982 | 1.037 / 0.997 |
| Source | Statistics | 0.996 / 0.990 | 1.022 / 1.003 |
| Source | Decoder | 1.010 / 1.000 | 0.993 / 0.995 |
| Source | Encoder | 0.984 / 0.938 | 1.075 / 1.061 |
| Source | doubleFast | 0.957 / 0.945 | 1.064 / 1.036 |
| Source | all | 0.915 / 0.904 | 1.115 / 1.097 |
| Code | Histogram | 0.978 / 1.001 | 1.010 / 1.007 |
| Code | Statistics | 1.008 / 0.998 | 0.988 / 0.995 |
| Code | Decoder | 1.001 / 0.973 | 1.002 / 1.023 |
| Code | Encoder | 0.968 / 0.942 | 1.043 / 1.053 |
| Code | doubleFast | 0.945 / 0.944 | 1.070 / 1.073 |
| Code | all | 0.893 / 0.897 | 1.128 / 1.129 |
| PDF | Histogram | 0.972 / 0.990 | 1.055 / 1.051 |
| PDF | Statistics | 1.043 / 1.022 | 1.008 / 1.007 |
| PDF | Decoder | 0.982 / 0.990 | 0.994 / 1.015 |
| PDF | Encoder | 0.984 / 0.992 | 1.022 / 1.026 |
| PDF | doubleFast | 0.924 / 0.925 | 1.107 / 1.088 |
| PDF | all | 0.861 / 0.885 | 1.150 / 1.151 |
| DVI | Histogram | 0.988 / 1.007 | 1.009 / 1.024 |
| DVI | Statistics | 0.988 / 1.006 | 0.997 / 0.986 |
| DVI | Decoder | 1.005 / 1.010 | 0.983 / 0.983 |
| DVI | Encoder | 0.927 / 0.965 | 1.046 / 1.057 |
| DVI | doubleFast | 0.947 / 0.965 | 1.070 / 1.063 |
| DVI | all | 0.908 / 0.917 | 1.092 / 1.091 |

The Clang match finder reduced total time in both layouts on
every input, by 3.5–8.0%. The reverse swap raised total time
in every case. The encoder gave the largest individual improvement
on periodic data, 8.5–10.8%, also with a consistent reverse effect.
The main decoder alone never saved 3% on any of the ten
Clang-in-Fiat comparisons. PDF was the one input where swapping
in the Fiat histogram cost at least 5% in both layouts.

These are intervention estimates at two layouts. Swapping all
five together saved 8.3–14.5% in Fiat. Adding individual ratios
would ignore interactions and differences in placement.
Prioritize work that affects the match finder and encoder.

## R179 Certify the tightest unsigned width buckets

R162 could leave a conservative upper bound when a solver budget
ran out. A separate check using input inequalities verified all
2,820 previous bounds, including masked machine counts. It also
ruled out tightness for 11 multiplication entries and left two
tightness queries unresolved.

The [exact mode](width_transfers.py) checks the common shift
count representation on defined LLVM inputs and requires the
masked operation to be total. For other operations require totality
directly. This is a check on the value model. No claim about
allocation or memory follows from it.

Project arbitrary inputs onto each bucket by masking. This covers
every member. Evaluate the same all-ones probe for each transfer.
Any set bit witnesses a lower bound. Binary search the remaining
buckets by checking whether the result can be unsigned greater
than the largest number in the bucket. SAT raises the lower bound,
UNSAT lowers the upper bound. The zero-width bucket contains just
zero. The full 64-bit bucket is always sufficient. The search
does not need an operator-specific bound.

```sh
PYTHONPATH=tools python3 benchmarks/meaning/width_transfers.py --exact > exact.h
```

Two runs with Z3 5.5.0 produced identical output. Default mode
reproduced R162. Exact mode tightened 12 multiplication entries,
including nine that had returned the full width. In total 2,099
bounds are narrower than 64 bits. Exactness here is relative to
the ten widths and a single operation with independent inputs.

The local matcher used both tables on nine kernels multiplying
masked operands with 15, 16 or 17 bits each. Each kernel observes
the full product and its low word after zero extension. Exact
mode shared four truncations, up from zero. Both builds matched
Clang on all 73,728 inputs. Short, Short with Word and Deep gave
identical objects across tables on the 38-module codec bitcode,
SQLite and the R162 generated functions. That leaves their online
code unchanged. No production change.

## R180 Tighten temporary register reservations

Prototype the R169 All policy again after ordinary coloring and
before assigning frame slots. Only consider the default x64 joint
mode, without block value tracking or FP. Require one unpinned
live segment, no early write or scheduled prefix, a non-phi
definition and all reads strictly before that block's terminator.
Bound the last use to 80 allocation positions after the defining
instruction. Never share with the RAX loop cache.

Exclude unmodeled operations. For integer loads and stores,
account for folded offsets, index widening and direct truncating
stores. Treat arithmetic right shifts as potentially writing
the first input register. Do not lend across an instruction with
a folded adjacent load. Count reservations by physical register
in priority order. Test the following policies on the source
round trip before timing.

| Policy | RAX | RDI | RSI | Instructions | Decoder |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 0 | 0 | 0 | 16,357,356 | 4,266,125 |
| Result | 255 | 0 | 0 | 16,089,945 | 4,082,466 |
| Right | 0 | 0 | 150 | 16,091,345 | 4,082,466 |
| Pair | 256 | 0 | 83 | 16,007,782 | 4,055,985 |
| All | 256 | 5 | 83 | 15,954,789 | 4,055,985 |
| Functions | 191 | 5 | 64 | 15,955,549 | 4,055,985 |
| Short | 41 | 3 | 23 | 16,096,612 | 4,137,844 |
| Strict | 256 | 5 | 82 | 15,954,789 | 4,055,985 |
| Across | 31 | 3 | 10 | 16,040,845 | 4,082,370 |

Functions requires at least one selected bit operation in the
function. Short limits each interval to eight positions. Strict
reserves RSI even for small integer constants in a binary operation
that might have an immediate encoding. Across requires a selected
bit operation within each interval.

All produced the same codec object as R169 All, including the
unchanged decoder. Strict makes one fewer reservation with the
same aggregate instruction count. Use R132 with 64 trials per
placement on seeds 180 and 1180, relative to R154. Last column
shows eight-build medians in periodic / source order.

| Policy | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 439 / 371 |
| Pair | 945,629 | 0.9942 [0.9740, 1.0101] | 0.9823 [0.9753, 0.9899] | 484 / 399 |
| All | 945,596 | 0.9736 [0.9559, 0.9905] | 0.9843 [0.9788, 0.9937] | 460 / 373 |
| Functions | 946,769 | 0.9834 [0.9583, 0.9981] | 0.9858 [0.9772, 0.9924] | 438 / 371 |
| Strict | 945,612 | 0.9842 [0.9715, 0.9969] | 0.9888 [0.9795, 0.9963] | 444 / 382 |

All repeats R169's improvement over R154 on both inputs.
Versus R130 it reached 0.8213 [0.8043, 0.8356] on periodic and
0.8864 [0.8807, 0.8946] on source. Strict reached 0.8264
[0.8169, 0.8355] and 0.8872 [0.8788, 0.8963]. It costs one
reservation to remove the assumption about immediate encoding.
Carry Strict forward to a clean implementation and separate
compile-time measurements. No production change yet.

## R181 Audit physical temporary lifetimes

In a diagnostic build of R180 All, record the position before the
definition, the next position and the position after the last use.
Use the same label updates as branch relaxation. Compare the full
object against the build without markers for each generated module.
Decode final bytes with Capstone. Track the physical register and
all its subregisters, including implicit operands.

Require at least one write in the definition and a read after that
definition. Reject later writes through the last consumer and any
intervening branch, call or return. Check instruction boundaries,
including the end of the defining instruction. This is a clobber
check. It cannot identify a miscomputed definition or a read of
the wrong logical value.

Use R170 bit_loops.py, seeds 1024–2047. The 1,024 modules
had 24,576 functions, 139,391 joined slots and 270,860 bit shifts.
All 3,145,728 executions matched Clang on the scalar result and
all 64 writable words. Instrumentation did not change the objects.

Initially 158 of the 44,878 recorded ranges ended inside a decoded
instruction, including 123 where the missing suffix hid a read.
For example, in kernel1 of seed 1035 the recorded boundary was
1022. A sign extension using DI began at 1019 and ended at 1023.
Adjacent truncation and extension selection can replace a previous
instruction, moving the end of the consumer.

Recheck the 143 affected modules. Include the complete last
instruction whose first byte precedes the end marker. Retain the
exact definition boundary and every clobber and control-flow check.
This covered 6,432 ranges with 158 expanded tails and no remaining
failures. The codec, ordinary SQLite and stress SQLite objects also
passed the audit with 344, 2 and 13 ranges respectively.

These checks cover the observed reservations. They do not prove
that every eligible future recipe respects the reservation.

## R182 Combine word results and temporary registers

Start with R154. Short is R179's exact table with a 12-node
budget for truncation aliases. Word accepts the already clean
upper half of the generated x64 BMI2 word result. Temps is R180
All. None of the memory updates from R151 are present.

| Build | Reservations | Shared truncations | Word results | Source instructions | Decoder |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 0 | 0 | 0 | 16,357,356 | 4,266,125 |
| Short + Word | 0 | 15 | 872 | 16,104,607 | 4,266,131 |
| Temps | 344 | 0 | 0 | 15,954,789 | 4,055,985 |
| Temps + Short | 343 | 15 | 0 | 15,928,207 | 4,108,925 |
| Temps + Word | 344 | 0 | 872 | 15,781,443 | 4,055,985 |
| All | 343 | 15 | 872 | 15,754,921 | 4,108,925 |

The Short component saves 26,522 instructions overall on top
of Temps and Word. It adds 52,940 to the decoder and removes
79,401 from the encoder. The Word component needs no additional
proof table at run time. Its proof is part of the bitstream
generator.

Use 64 trials per R132 placement and seeds 182 and 1182.
The ratios compare with R154. The last column shows medians
of eight builds on the periodic and source runs.

| Build | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 409 / 354 |
| Short + Word | 947,378 | 0.9999 [0.9831, 1.0127] | 0.9895 [0.9803, 0.9977] | 390 / 358 |
| Temps | 945,596 | 0.9790 [0.9649, 0.9948] | 0.9855 [0.9759, 0.9918] | 393 / 388 |
| Temps + Word | 943,132 | 0.9827 [0.9686, 0.9993] | 0.9741 [0.9641, 0.9832] | 405 / 399 |
| All | 943,082 | 0.9698 [0.9569, 0.9804] | 0.9758 [0.9654, 0.9827] | 405 / 381 |

Against R130, All reached 0.8146 [0.8025, 0.8248] on periodic
and 0.8708 [0.8640, 0.8753] on source. Temps + Word reached
0.8210 [0.8132, 0.8319] and 0.8768 [0.8667, 0.8857].
Pairing All directly with Temps + Word gave 0.9938
[0.9797, 1.0103] and 0.9954 [0.9875, 1.0034]. Neither interval
establishes a gain for the extra table. Prioritize the smaller
implementation with conservative register checks. The build
medians here are short samples. Test compilation separately.

## R183 Price clean temporary register implementations

Remove the experimental policy switches. Implement the register
check as a mask of available scratch roles for each instruction.
Intersect it across the entire interval and with the complement
of occupied positions from earlier reservations. Skip non-default
joint allocation, functions using FP and block value tracking.
Enable only with x64 loop spills and the full bitstream mode.
Leave R155 Word disabled for this comparison.

Use [compile_pairs.py](compile_pairs.py) with the R130, R154,
All and Strict compilers in that order. Pin to core 2. Start
each compiler once and time 144 full processes per variant,
including reading the 38 modules and writing the object. Shuffle
the order on even trials with seed 183, then reverse on odd
trials. Compare the complete ELF to the saved object from the
corresponding timing build on every invocation, outside the timer.

| Compiler | Median ms | Median paired ratio to R130 | Text bytes |
| --- | ---: | ---: | ---: |
| R130 | 403.60 | 1 | 985,734 |
| R154 | 414.40 | 1.0197 [1.0078, 1.0410] | 950,090 |
| All | 418.65 | 1.0330 [1.0218, 1.0557] | 945,596 |
| Strict | 414.97 | 1.0241 [1.0046, 1.0407] | 945,612 |

All 580 objects including warmups matched. The intervals
resample adjacent forward/reverse pairs. All's upper endpoint
exceeds 1.05. Strict's upper endpoint is 1.0407. Check the
combined compiler on its own before transferring this result
to the version with Word enabled.

## R184 Stress narrow memory operations under pressure

The new optional mode in [bit_loops.py](bit_loops.py) combines
R170 with 8, 16 and 32-bit loads and stores at arbitrary byte
alignment, using 32 or 64-bit indices and strides from 1 to 16.
The largest end offset is 500 bytes in a 512-byte initialized
buffer. Include fixed shifts from 0 to 63 and constants near the
signed-byte and signed-word encoding boundaries. Retain the same
full-buffer oracle and the original seed stream without the option.

Use the R183 clean Strict prototype. Run the following with the
prototype selected by the compiler option.

```sh
python3 benchmarks/meaning/bit_loops.py /tmp/bit-extended \
  --extended --seed 2048 --trials 768 --compiler "$compiler" \
  --options='--loop-spills --chain-blocks --split-guards --delay-reads --bitstream'
```

The 768 modules used 106,185 joined slots and 130,033 bit
shifts. All 2,359,296 executions matched Clang on 65 words
each. R181's diagnostic build reproduced every object. It checked
8,743 reservations, including 11 expanded tails, without a
clobber or missing read. Separately compared the committed
generator's IR with the experimental generator for all 18,432
functions and the original generator for 480 default functions.
Repeated 98,304 extended cases with the clean compiler and
24,576 default cases per mode with the release compiler.

## R185 Vary the distance for grouped address folding

A shared scaled GEP and its constant field pointers can feed
memory operands directly. Keep the generated field modes and
the existing checks for up to four uses, one use of each child
pointer and signed 32-bit offsets. Change just the search radius
from the GEP. Keep calls as barriers. Never change when memory
is read or written.

| Limit | Extra groups | Source instructions | Decoder instructions |
| ---: | ---: | ---: | ---: |
| 12 | 0 | 16,357,356 | 4,266,125 |
| 16 | 38 | 16,355,279 | 4,266,125 |
| 20 | 39 | 16,355,164 | 4,266,125 |
| 24 | 39 | 16,355,164 | 4,266,125 |
| 28 | 39 | 16,355,164 | 4,266,125 |
| 32 | 41 | 16,355,224 | 4,266,125 |
| 36 | 42 | 16,355,199 | 4,266,125 |
| 40 | 49 | 16,355,199 | 4,266,125 |

Counts use R132 source in one QEMU Zstd round trip. The best
drop was 0.013%. The 40-position variant restricted to indexed
roots added nine groups and 34 instructions. No native timing or
production change. Inspect the remaining address uses at the point
of allocation.

## R186 Locate split record reads after scheduling

Dump LLVM IR at register allocation for the R154 code generator.
In the original bitcode three scaled addresses (values 298, 299,
300 in the sequence decoder) lead to a group of loads from offsets
4, 2, 0 and 3. The first two sets stay close. When Fiat delays
the other sets their reads land after the guard and intervening
branches. At allocation the roots are values 274–276. All six
early reads are in block 260. All six late reads are in block 391.
This is a hardware-independent observation of the optimized IR.

Use a temporary prototype extending R185 to 128 instructions for
indexed addresses in loops. Then permit a load or store in a
different block of the same loop when its field pointer is still
defined in the original block. Exclude indices with an existing
graph decomposition. Try both all bases and loop-invariant bases,
with a minimum of one or three uses. Each of the eight experiments
ran 16,357,390 guest instructions on R132 source with 4,266,125 in
the sequence decoder, unchanged from the short indexed experiment.

The source of the miss was the placement of the field pointer
itself. The address calculation for offset 3 moved to block 391.
An experiment that splits the scaled pointer can follow it there
without speculating any loads. Leave the current folding limits
in place pending a native comparison.

## R187 Split scaled address computations by consumer block

Select variable i64 single-index GEPs in loops with loop-invariant
base, stride at most eight, two to six uses and at least two
consumer blocks, including the defining block. Permit ordinary
memory addresses and constant field GEPs with a single local
memory consumer. Require every use to remain in the loop. Copy
only the pure address operation before the first use in each
selected block. Do not move memory operations.

Remote gives each other block its own address. Local also moves
the original calculation next to its first consumer. Each and
All give the corresponding scopes separate addresses per use.
The normal address folder can absorb them independently. There
were 48 eligible roots and 68 remote uses out of 131. Relaxing
base invariance found just one more root, with identical dynamic
totals for all four policies.

| Choice | Source instructions | Decoder | Decoder stack operands | R175 decoder score |
| --- | ---: | ---: | ---: | ---: |
| R154 | 16,357,356 | 4,266,125 | 1,350,793 | 32 |
| Remote | 16,489,408 | 4,398,477 | 1,430,184 | 28 |
| Local | 16,518,431 | 4,427,500 | 1,483,126 | 29 |
| Each | 16,465,401 | 4,374,470 | 1,536,058 | 32 |
| All | 16,465,497 | 4,374,566 | 1,588,996 | 29 |

Use R132, 40 trials per placement with seeds 187 and 1187.
Times relative to R154. Last column gives the eight-build
medians for periodic / source.

| Choice | Text bytes | Periodic | Source | Build ms |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 388 / 364 |
| Remote | 950,079 | 1.0078 [0.9947, 1.0176] | 0.9935 [0.9837, 1.0049] | 401 / 363 |
| Local | 950,250 | 1.0078 [0.9881, 1.0369] | 0.9969 [0.9910, 1.0072] | 426 / 368 |
| Each | 950,316 | 1.0018 [0.9856, 1.0274] | 0.9966 [0.9879, 1.0049] | 388 / 364 |
| All | 950,679 | 1.0030 [0.9900, 1.0225] | 1.0075 [0.9955, 1.0172] | 366 / 366 |

The fastest source point estimate was Remote at 0.9935.
Its interval includes one and periodic moved in the opposite
direction. All eight intervals include one. Do not adopt any of
these address splits. The shorter modeled path did not establish
a native speedup.

## R188 Compare instruction gaps across six inputs

Use one R132 Zstd compression and decompression per 256 KiB
sample. Count QEMU guest instructions in linked codec functions.
Match each compressed stream to the Clang reference and check
the restored bytes. Use the R166 DVI, PDF and x86-64 machine
code samples. BC is the leading 256 KiB of the
local x86-64 SQLite LLVM bitcode, a separate binary input.
Its SHA-256 is `2fd8e880b8fb4e98c4cfb48c22e784d24406609638a7bc2c34c2ec906f7727df`.
Strict uses R180's conservative right-operand rule. Combined
adds R182 width selection. Combined and R182 All had
identical counts on all six.

| Input | Clang | R130 | R154 | Strict | Combined |
| --- | ---: | ---: | ---: | ---: | ---: |
| Periodic | 4,557,611 | 6,646,575 | 5,939,350 | 5,804,900 | 5,733,737 |
| Source | 13,067,072 | 19,004,673 | 16,357,356 | 15,954,789 | 15,754,921 |
| DVI | 16,904,449 | 24,534,063 | 21,295,082 | 20,828,455 | 20,574,793 |
| PDF | 4,959,092 | 7,583,487 | 7,056,963 | 7,042,213 | 6,978,749 |
| Code | 15,693,610 | 22,766,111 | 19,966,604 | 19,574,313 | 19,342,453 |
| BC | 14,719,506 | 21,182,367 | 19,005,378 | 18,860,672 | 18,644,221 |

On source, doubleFast accounts for 926,802 of the 2,687,849
remaining instructions over Clang. In the main decoder, Combined
has 1,167,070 stack operands versus 1,455,887 for Clang. In
doubleFast it has 1,950,832 versus 1,187,938. On BC the latter
comparison grows to 4,040,736 versus 2,314,046.

PDF differs from those cases. The parallel histogram runs
1,751,094 instructions against 764,652. This difference accounts
for 49% of the total gap. The top loop handles four bytes per
word with four independent indexed memory updates. R151's
ordinary memory update search applies without a new pattern.
These counts describe executed instructions. Use native runtime
before attributing any slowdown to a particular operation.

## R189 Repeat memory updates on a histogram heavy input

Repeat the R151 experiment with the same restrictions on mutable
ordinary memory, adjacency, identical pointers and flags. Index
also folds the scaled address for the two uses in the update.
Use the R154 allocator or the R188 Combined prototype, including
Short and the conservative right-operand check. No identification
of the histogram or compression algorithm enters selection.

| Policy | PDF instructions | Parallel histogram | Simple histogram |
| --- | ---: | ---: | ---: |
| R154 | 7,056,963 | 1,751,379 | 191,303 |
| Combined | 6,978,749 | 1,751,094 | 191,303 |
| R154 + Index | 6,145,508 | 900,066 | 141,381 |
| Combined + Update | 6,451,792 | 1,264,159 | 158,020 |
| Combined + Index | 6,067,385 | 899,778 | 141,381 |

The index variant removed 48.6% of the parallel histogram's
instructions on top of Combined. The whole round trip executed
13.1% fewer instructions.

Use 48 trials per placement, PDF, DVI and source with seeds 1189,
2189 and 3189. Native ratios below compare with R154. Last column
gives the medians of eight builds on those three runs.

| Variant | Text bytes | PDF | DVI | Source | Build ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 1 | 365 / 360 / 436 |
| Combined | 943,098 | 0.9929 [0.9760, 1.0085] | 0.9794 [0.9730, 0.9840] | 0.9645 [0.9549, 0.9759] | 370 / 378 / 416 |
| R154 + Index | 949,351 | 0.9784 [0.9570, 0.9891] | 0.9989 [0.9895, 1.0065] | 1.0002 [0.9884, 1.0096] | 368 / 365 / 412 |
| Combined + Update | 942,587 | 0.9976 [0.9750, 1.0115] | 0.9813 [0.9741, 0.9882] | 0.9701 [0.9601, 0.9804] | 370 / 368 / 434 |
| Combined + Index | 942,375 | 0.9628 [0.9476, 0.9839] | 0.9777 [0.9693, 0.9838] | 0.9648 [0.9560, 0.9729] | 364 / 366 / 438 |

Pair Combined + Index directly with Combined. The ratios were
0.9782 [0.9584, 0.9954] for PDF, 0.9988 [0.9918, 1.0041] for
DVI and 1.0028 [0.9887, 1.0132] for source. Only PDF showed a
clear additional gain. The form without address folding did not
establish a win on any input. Retain this as an experiment until
the extra indexing and its interaction with other allocation
choices are checked.

## R190 Measure temporary registers and word writes together

Combine R183 Strict with R155 Word. Use a standalone C++ build
without experiment selectors. This drops the extra width lookup
for smaller projections. On R130 bitcode it allocates 343 temporary
ranges. The object matches the corresponding experimental build
byte for byte. Natural placement objects for all three compilers
also match their release builds.

### Compilation

Run [compile_pairs.py](compile_pairs.py) with seed 190 on core 2.
Use the 38-module R130 bitcode. Supply the R130 compiler with
`--bitstream` and both later compilers with
`--loop-spills --chain-blocks --split-guards --delay-reads --bitstream`.
One warm process and 192 measured processes for each compiler
all produced their expected object. The ratio is the median of
paired times with a 95% bootstrap interval over reversed pairs.

| Compiler | Median ms | Ratio to R130 | Function bytes |
| --- | ---: | ---: | ---: |
| R130 | 373.81 | 1 | 985,734 |
| R154 | 387.01 | 1.0189 [1.0102, 1.0296] | 950,090 |
| Combined | 387.70 | 1.0330 [1.0220, 1.0430] | 943,148 |

### Execution

Use the R132 codec protocol with 96 trials per placement on core
3. Use seeds 190, 1190, 2190, 3190, 4190 and 5190 in table order.
SQLite denotes source text. Code is x86-64 machine code. Compare
whole Zstd round trips against each Fiat baseline at matching
function addresses. Clang is timed at natural placement only.
Report 95% intervals by resampling reversed pairs within placements.

| Input | Combined / R130 | Combined / R154 | Natural / Clang |
| --- | ---: | ---: | ---: |
| Periodic | 0.8159 [0.8059, 0.8244] | 0.9671 [0.9551, 0.9846] | 1.1580 [1.1245, 1.1796] |
| Source | 0.8800 [0.8747, 0.8854] | 0.9732 [0.9670, 0.9830] | 1.0702 [1.0544, 1.0904] |
| SQLite | 0.8785 [0.8740, 0.8848] | 0.9832 [0.9762, 0.9893] | 1.0818 [1.0712, 1.0998] |
| Code | 0.8909 [0.8856, 0.8986] | 0.9790 [0.9734, 0.9855] | 1.1171 [1.1076, 1.1378] |
| PDF | 0.9485 [0.9369, 0.9621] | 0.9912 [0.9828, 1.0047] | 1.1946 [1.1603, 1.2228] |
| DVI | 0.8732 [0.8689, 0.8777] | 0.9835 [0.9786, 0.9880] | 1.1002 [1.0935, 1.1110] |

The geometric means across inputs in those columns were 0.8803, 0.9795 and 1.1195, respectively.

| Combined / R130 | 0 | 16 | 32 | 48 |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.8122 | 0.8069 | 0.8185 | 0.8264 |
| Source | 0.8705 | 0.8824 | 0.8845 | 0.8828 |
| SQLite | 0.8631 | 0.8854 | 0.8871 | 0.8786 |
| Code | 0.8860 | 0.8858 | 0.8934 | 0.8982 |
| PDF | 0.9430 | 0.9668 | 0.9432 | 0.9412 |
| DVI | 0.8712 | 0.8716 | 0.8717 | 0.8784 |

| Combined / R130 | LZ4 | zlib |
| --- | ---: | ---: |
| Periodic | 0.9833 [0.9717, 0.9973] | 0.9971 [0.9825, 1.0085] |
| Source | 0.9870 [0.9799, 0.9929] | 1.0174 [1.0061, 1.0288] |
| SQLite | 0.9817 [0.9759, 0.9894] | 1.0052 [0.9970, 1.0132] |
| Code | 0.9677 [0.9575, 0.9758] | 1.0202 [1.0121, 1.0270] |
| PDF | 0.9756 [0.9597, 0.9971] | 0.9855 [0.9756, 1.0012] |
| DVI | 0.9863 [0.9776, 0.9922] | 1.0056 [0.9999, 1.0146] |

Five inputs cleared 10% at all four offsets. The PDF reduction
was 5.15% overall. The other codecs did not move in lockstep.
LZ4 improved on all six inputs. Zlib slowed by 1.74% on source
and 2.02% on Code. Direct zlib comparisons to R154 for those two
were 0.9992 [0.9871, 1.0137] and 1.0013 [0.9914, 1.0097].
Each statistic uses a separate median, so these ratios need
not multiply exactly. Retain both as regression checks. The
natural-placement comparison still puts Fiat 11.95% behind
Clang across the six inputs. Schedule a separate measurement
with Clang's entries also fixed.

## R191 Identify the exact outputs of an inline register choice

### Register and flag effects

The component already accepts the following x86-64 template and
constraint string. Its first two inputs are i32. The last two are
pointers with the same type as the return value. The final input
is tied to the output.

```text
cmp $1, $2
cmova $3, $0
=r,r,r,r,0,~{dirflag},~{fpsr},~{flags}
```

Use `PYTHONPATH=tools python3 benchmarks/meaning/inline_select.py`.
Probe both instructions on all ordered pairs of non-RSP register
numbers. All 450 encodings match, allowing a redundant bare REX
on CMP. Partition the three inputs read after initializing the
output by equality, keeping them distinct from the output itself.
Five alias classes cover 41,160 assignments. Check that CMP only
writes flags and compose the Fiat meanings. For each class Z3
proves the pointer result agrees with an unsigned comparison of
the two low words. Each instruction has cost one and one micro-op.
This assumes that materializing the tied operand respects the
chosen register constraints. It does not verify arbitrary asm.

### Allocation experiment

Use R154 as control. Reserve replaces the full call barrier with
an R10 reservation while retaining fixed operands. RAX, RDI and
RSI are already outside the ordinary allocation palette. Direct
reads allocated sources and writes the assigned destination but
keeps the barrier. Both combines these changes. Late additionally
allows a frame address to be formed with LEA after CMP, freeing
R10 on eight of the twenty sites. The experiment retains the
function-wide `hasCalls` flag.

| Policy | Source guest instructions | Match finder stack operands |
| --- | ---: | ---: |
| R154 | 16,357,356 | 1,950,832 |
| Reserve | 16,043,147 | 1,500,911 |
| Direct | 16,295,682 | 1,950,832 |
| Both | 15,919,799 | 1,500,911 |
| Late | 15,919,799 | 1,500,911 |

Use the extended R184 generator with pointer choices inserted
among the arithmetic and memory operations. Include stack
addresses, shared payloads, identical operands and constants at
the unsigned sign boundary. Each policy matched 786,432 executions
against Clang on seeds 4096 through 4351. The flexible forms
covered 70,786 sites, including 42,540 delayed LEAs with Late.

Use 48 R132 trials per placement with seeds 191, 1191 and 2191.
Report matched Zstd time divided by R154 and 95% intervals.

| Policy | Function bytes | Periodic | Source | PDF |
| --- | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1 | 1 | 1 |
| Reserve | 949,988 | 0.9567 [0.9356, 0.9761] | 1.0056 [0.9892, 1.0168] | 0.9268 [0.9113, 0.9617] |
| Direct | 950,026 | 0.9949 [0.9697, 1.0176] | 1.0084 [0.9982, 1.0151] | 1.0229 [0.9962, 1.0432] |
| Both | 949,796 | 0.9598 [0.9395, 0.9840] | 0.9993 [0.9896, 1.0100] | 0.9339 [0.9072, 0.9540] |
| Late | 949,796 | 0.9746 [0.9468, 0.9888] | 0.9951 [0.9884, 1.0082] | 0.9233 [0.9077, 0.9408] |

Reducing the reservation helped on periodic data and PDF. The
intervals on source included parity for all four variants.
Direct by itself reduced the instruction count but gave no clear
runtime gain. Both and Late had the same source counts and size.
Use Both for the combined experiment to avoid depending on the
flag behavior of frame address materialization. Retain Late as
a comparison.

## R192 Combine register choices with temporary ranges

Take R190 as the new baseline. Recheck that its object matches
the experimental build. Joint adds R191 Both. Short adds the
smaller projections from R179 to Joint. Late substitutes the
delayed frame address version of R191 for Both. All cases use
the same R130 bitcode and target features.

One R132 source round trip ran 15,781,443 guest instructions with
R190. Joint and Late each ran 15,343,542. In Joint the match
finder accounted for the full reduction of 437,901, including a
change from 1,950,832 to 1,500,911 stack operands. Short lowered
the total to 15,317,020. In particular, its encoder dropped from
3,282,504 to 3,203,103, while its decoder grew from 4,055,985
to 4,108,925.

Use the R132 native protocol with 56 trials per placement,
seeds 192, 1192, 2192 and 3192. Compare Zstd round trips to
R190. Brackets give placement-preserving paired 95% intervals.

| Build | Function bytes | Periodic | Source | Code | DVI |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1.0333 [1.0193, 1.0457] | 1.0160 [1.0087, 1.0241] | 1.0158 [1.0068, 1.0264] | 1.0130 [1.0069, 1.0210] |
| R190 | 943,148 | 1 | 1 | 1 | 1 |
| Joint | 942,886 | 0.9619 [0.9452, 0.9726] | 0.9893 [0.9797, 0.9971] | 0.9742 [0.9668, 0.9838] | 0.9792 [0.9720, 0.9857] |
| Short | 942,836 | 0.9615 [0.9449, 0.9759] | 0.9905 [0.9829, 0.9955] | 0.9740 [0.9664, 0.9831] | 0.9824 [0.9749, 0.9896] |
| Late | 942,886 | 0.9544 [0.9419, 0.9656] | 0.9875 [0.9786, 0.9952] | 0.9759 [0.9645, 0.9818] | 0.9815 [0.9757, 0.9903] |

Joint improves every comparison to R190. The extra machinery in
Short and Late has no consistent advantage. Keep Joint for a clean
compiler build and further checks. Its eight-build median cold
times were 388, 368, 409 and 375 ms respectively. Use more
repetitions to decide the compilation budget.

| Input | Joint / R130 | Range across four placement medians | Natural Joint / Clang | LZ4 / R130 | zlib / R130 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Periodic | 0.7854 [0.7755, 0.7941] | 0.7754–0.8014 | 1.0940 | 0.9813 | 1.0054 |
| Source | 0.8735 [0.8663, 0.8812] | 0.8675–0.8802 | 1.0661 | 0.9917 | 1.0065 |
| Code | 0.8711 [0.8660, 0.8789] | 0.8590–0.8816 | 1.1251 | 0.9739 | 1.0127 |
| DVI | 0.8583 [0.8495, 0.8654] | 0.8515–0.8671 | 1.0822 | 0.9739 | 1.0020 |

The Zstd geometric means relative to R130, R190 and natural
Clang are 0.8463, 0.9761 and 1.0917 respectively over these four
inputs. Only the Fiat comparisons match function entry addresses.
The zlib Code ratio has a 95% interval of [1.0019, 1.0255].
The other three zlib intervals include one.

## R193 Check final scratch register reservations

Use the R181 marker build on the clean R190 compiler, with all
eight combinations of the optional chain, guard and delay switches.
Keep loop spills and bitstream mode enabled. Run the 38-module
codec input plus the standard and stress SQLite modules. Compare
all 24 relocatable objects to their uninstrumented versions.
Decode from the start of each definition with Capstone, including
implicit writes and subregisters. Reject a missing definition,
a missing later read, an intervening clobber or control transfer,
or a final instruction crossing a recorded boundary.

The codec exposed 324 ranges per layout order without guard
splitting or read delay, 329 with guard splitting, 338 with
delayed reads and 343 with both. SQLite exposed two and thirteen
ranges respectively in every configuration. All 2,788 ranges
passed and all objects matched. This checks observed physical
lifetimes and does not prove the allocator on arbitrary IR.

For a separate execution check, use [bit_loops.py](bit_loops.py)
with the complete R190 flag sequence. Generate 768 extended seeds
starting at 2816 and 512 ordinary seeds starting at 3584. The
3,932,160 native executions matched Clang, including all 512
buffer bytes after each call. Both SQLite programs matched their
reference outputs.

### Integration

Enable the R190 allocator and word result path under the existing
x86-64 `--loop-spills --bitstream` combination. Keep width inference
and experimental register policies out of the compiler. The normal
and placement builds both emitted the exact R190 object for natural
layout. The new 12, 16 and 22-value pressure loops force physical
reservations. Compare their results against Clang, require a
positive reservation count and check the other modes leave it at
zero. The bitstream suite now exercises this option pair with the
target feature present and absent.

LLVM 18 and 23 passed the 27 spill cases and 4,096 bitstream inputs.
The LLVM 23 integrated build also passed `make llvm-object-check`
and `make check-quick`. See [the usage notes](../../docs/LLVM.md).

## R194 Measure register barriers for inline alignment

For the exact x64 empty template, NOP and supported .p2align
directives, omit the allocation barrier. Keep emitting the
directive at the same IR position. Exclude operand bundles,
align-stack requests, musttail calls, non-AT&T assembly and
unrecognized constraints. Leave CPUID unchanged. There were
12 empty statements, four NOPs and 34 alignments in the codec
bitcode.

Use the R132 source input. Here the size column is the entire
ELF .text section, including alignment gaps.

| Build | Section bytes | Executed instructions |
| --- | ---: | ---: |
| R154 | 955,017 | 16,357,356 |
| Empty only | 955,017 | 16,357,356 |
| NOP only | 955,017 | 16,357,356 |
| Align only | 954,969 | 16,357,420 |
| All three | 954,873 | 16,357,366 |
| R190 | 947,977 | 15,781,443 |
| R190 + all three | 947,737 | 15,807,902 |
| R192 Joint | 947,721 | 15,343,542 |
| Same + all three | 946,361 | 15,370,001 |

The last two additions each increased execution by 26,459
instructions. At level 3, many alignment sites are in unexecuted
compression strategies. Check whether different compression
levels change that result before considering any default change.

## R195 Cross check compression levels and block boundaries

[codec_levels.py](codec_levels.py) builds one static driver per
object and runs every comparison on a single process per input
and object. Use the matched Clang object as the reference. Levels
are −5, −1, 0 and 1 through 22. Sizes in bytes are 0, 1, 32, 127,
4,096, 65,535, 131,071, 131,072, 131,073 and 262,144. Check every
compression result, decompressed length and restored buffer.
Require identical frame bytes at each level and size.

```sh
python3 benchmarks/meaning/codec_levels.py "$zstd/lib" \
  clang.o r130.o r154.o r190.o joint.o alignment.o \
  --input source --input code --input pdf --input sqlite --input dvi --input periodic
```

Use R132 periodic and source data, the R152 SQLite excerpt and
the R166 Code, PDF and DVI samples. Test R130 and R154, R190's
conservative reservations plus Word, that version with R191
flexible operands and the R194 alignment extension of the latter.
All 1,500 frames per candidate matched the reference. This checks
the same bitcode at additional run-time parameter settings. It
does not establish safety for arbitrary programs or other targets.

## R196 Compare compression strategies at fixed input

Use the R132 source input and R130 bitcode with the R192
variants. The optional `--zstd-level` argument of
[vector_blocks.py](vector_blocks.py) sets the compression
level in both the round trip and separate phase measurements.
The default remains 3. Check the compressed and restored data
before timing. Warm up each codec before its measured batch.

Use 24 paired trials at each placement and level, with seeds
1196, 3196, 5196 and 9196. The table gives matched Zstd
round trip time relative to R130 with paired 95% intervals.
Align adds R194's removal of allocation barriers for empty
templates, NOPs and alignment directives to Joint.

| Build | Function bytes | Level 1 | Level 3 | Level 5 | Level 9 |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 0.9062 [0.8914, 0.9248] | 0.8858 [0.8701, 0.9014] | 0.8944 [0.8742, 0.9093] | 0.8553 [0.8494, 0.8638] |
| R190 | 943,148 | 0.8998 [0.8729, 0.9165] | 0.8796 [0.8664, 0.8928] | 0.9001 [0.8828, 0.9188] | 0.8551 [0.8388, 0.8646] |
| Joint | 942,886 | 0.8876 [0.8771, 0.8975] | 0.8693 [0.8542, 0.8864] | 0.8894 [0.8697, 0.9043] | 0.8561 [0.8479, 0.8656] |
| Align | 941,496 | 0.8614 [0.8522, 0.8738] | 0.8688 [0.8575, 0.8830] | 0.8955 [0.8793, 0.9098] | 0.8533 [0.8419, 0.8605] |

Joint takes 0.8755 times R130 by geometric mean. Its level 5
interval still permits a gain slightly below 10%. Directly
pairing Joint with Align gives 1.0312 [1.0145, 1.0487] at
level 1. The other three intervals include one. Keep the
extra barrier changes experimental.

At natural layout, Joint / Clang grows from 1.0348 and 1.0416
at levels 1 and 3 to 1.1783 and 1.2519 at 5 and 9. Most of
the improvement over R130 at the higher levels is already
present in R154. At level 9, Joint / R154 is 0.9949
[0.9784, 1.0056]. The higher compression settings remain a
useful test of work outside the level 3 hot paths.

## R197 Check indexed memory updates with flexible pointer selection

Add R189 Index to R190 and R192 Joint independently. Use the
same R151 update forms and address guards in both cases. The
R195 level checks passed on all six inputs for both builds.

| PDF variant | Guest instructions | Parallel histogram | Histogram stack operands |
| --- | ---: | ---: | ---: |
| R154 | 7,056,963 | 1,751,379 | 85,028 |
| R190 | 6,979,799 | 1,751,094 | 84,644 |
| Joint | 6,262,248 | 1,751,094 | 84,644 |
| R190 + Index | 6,068,435 | 899,778 | 9,654 |
| Joint + Index | 5,350,884 | 899,778 | 9,654 |

Use the R132 protocol with 40 trials per placement. Compare Zstd
round trip times to Joint with placement-preserving paired 95%
intervals. Seeds are 1197, 2197, 3197 and 197.

| Build | Function bytes | PDF | DVI | Source | Periodic |
| --- | ---: | ---: | ---: | ---: | ---: |
| R154 | 950,090 | 1.0841 [1.0506, 1.1133] | 1.0230 [1.0121, 1.0418] | 1.0178 [1.0061, 1.0367] | 1.0452 [1.0236, 1.0689] |
| R190 | 943,148 | 1.0815 [1.0565, 1.1069] | 1.0122 [0.9980, 1.0250] | 1.0193 [1.0080, 1.0355] | 1.0268 [1.0128, 1.0490] |
| Joint | 942,886 | 1 | 1 | 1 | 1 |
| R190 + Index | 942,425 | 1.0629 [1.0363, 1.0910] | 1.0077 [0.9942, 1.0223] | 1.0099 [0.9999, 1.0275] | 1.0466 [1.0234, 1.0813] |
| Joint + Index | 942,163 | 0.9621 [0.9240, 0.9892] | 0.9965 [0.9808, 1.0165] | 0.9840 [0.9727, 1.0013] | 0.9981 [0.9699, 1.0177] |

Index eliminated 911,364 guest instructions on PDF with Joint.
The corresponding reduction in native time is 3.8%. The direct
intervals for DVI, source and periodic include one. Relative
to R130, Joint + Index takes 0.8568, 0.8649, 0.8542 and 0.7916
respectively. At natural placement the PDF comparison with
Clang is 1.0200 [0.9907, 1.0940]. These observations support
the histogram case, with little evidence for a broader gain
from the extra address analysis. Retain Joint on its own for
the compiler check.

## R198 Reconstruct address phis from invariant components

Use `PYTHONPATH=tools python3 benchmarks/meaning/phi_recipes.py`.
Read the two-input phi meaning from lib/llvm.fi. Check its path
coverage, unique predecessor choice and trap on an unrecognized
incoming edge. Collect six total binary operators in both argument
orders. Also take an address expression with independent symbolic
stride and offset in place of the two layout literals. Try each
of the 13 outer forms with identity, truncation, zero extension
or sign extension of the varying input. Require UNSAT for a
difference on either valid phi edge. All 52 relations held for
these Fiat bitvector meanings. This does not model LLVM poison
or establish where it is legal to move the instructions.

For the compiler experiment, find a pointer phi with two incoming
single-index GEPs in address space zero. Require equal element
types and the same loop-invariant base, and a matching index phi
with corresponding preheader and latch inputs. Strip optional
zero extensions before testing index identity and widen the new
index again when necessary. Try rebuilding the pointer at the
header or deferring until a dominating user. Independently, try
moving variable GEPs to a dominating user in a different block
of the same loop. Exclude phi uses and cap fanout below 16.

| Variant | Rebuilt | Moved | Source on R154 | Source on R190 plus R191 Both |
| --- | ---: | ---: | ---: | ---: |
| Control | 0 | 0 | 16,357,356 | 15,343,542 |
| Reconstruct | 6 | 0 | 16,460,710 | 15,351,254 |
| Allow deferred reconstruction | 6 | 0 | 16,460,710 | 15,351,254 |
| Move invariant-base addresses | 0 | 88 | 16,357,356 | 15,343,542 |
| Move and reconstruct | 6 | 88 | 16,460,710 | 15,351,254 |
| Also move varying-base addresses | 6 | 173 | 16,460,710 | 15,351,254 |

The final columns are QEMU guest instruction counts for one R132
source round trip. Streams and restored bytes matched Clang.
No candidate reduced the total. Stop at the trace screen here.
No runtime conclusion or compiler change follows from this test.

## R199 Allocate the operands of an inline pointer choice

Use the R192 Joint build. Preserve the exact existing AT&T
template, argument widths, operand constraints and tied pointer
input. Use direct register operands under the same pair of
options as R193. Reserve R10 at the call site even when a
pointer is spilled. Check that the output cannot overwrite
either comparison input or the true pointer. R191 checks the
underlying register and flag expressions. The implementation
still recognizes a specific inline assembly contract.

The 38 C input modules had 20 such calls. The resulting object
matches R192 Joint. Check 16 cases covering repeated arguments,
constants and equal pointers, each with 512 argument pairs and
four combinations of the two switches. Reject align-stack and
Intel dialect cases. The focused tests passed with LLVM 18 and
23. Both R70 SQLite modules also matched their reference output.

Add the pointer choice to the R184 random loop generator,
including values that remain live across the selection. Run
512 seeds starting at 4352. All 1,572,864 executions matched
Clang with the two options and again with all five R190 options.
Each run included 141,677 direct selections.

Use R171 paired compiler timings with 192 repetitions, seed 199.
Check every emitted object against the previously measured
object for that variant.

| Build | Median ms | Paired time / R130 |
| --- | ---: | ---: |
| R130 | 382.11 | 1 |
| R154 | 391.64 | 1.0307 [1.0167, 1.0432] |
| R193 | 397.73 | 1.0420 [1.0170, 1.0618] |
| Joint | 394.33 | 1.0383 [1.0140, 1.0560] |

All 772 objects including the warm-ups matched. Joint meets
the 5% budget at the paired median. Its 95% interval still
includes overhead above 5%. Retain the optimization under
the existing switches, and repeat the compilation measurement
with the broader input support.

The integrated normal and placement compilers reproduced the
Joint object. LLVM 23 passed `make llvm-object-check` and
`make check-quick`.

## R200 Discover word operations that tolerate unnormalized inputs

Run `PYTHONPATH=tools python3 benchmarks/meaning/low_inputs.py`.
Use two independent 64-bit inputs with unconstrained high bits.
Project each total binary LLVM expression to the low word and
check whether projecting the inputs first changes the result.
Enumerate x86 register forms by signature, compare with Z3 and rank
matches by cost, length and assembly spelling.

ADD, SUB, AND, OR and XOR all have a three-byte register form
on EAX and ECX with a complete result, at one cycle and one
micro-op. For multiply the search finds only a low-word match,
the four-byte 64-bit IMUL at three cycles and one micro-op.

In the experimental compiler share a truncation's home with
its source only if every use is a qualifying, non-folded word
operation. Bound the walk at 32 uses. Compare Five with Six,
which also allows multiply and relies on the emitter's existing
word write. The latter case has only the low-word proof above.
Five found 543 aliases and Six found 588. Restriction to loop
blocks gave 311 and 353. Each of the four cases passed 589,824
R199 differential executions starting at seed 4864.

On the R132 source trace, R199 ran 15,343,542 instructions.
Five ran 15,260,996 and Six ran 15,223,444. Measure the
unrestricted variants against R199 with 48 trials per placement,
seeds 1200, 200 and 2200.

| Build | Function bytes | Source | Periodic | Code |
| --- | ---: | ---: | ---: | ---: |
| R199 | 942,886 | 1 | 1 | 1 |
| Six | 941,802 | 0.9920 [0.9790, 1.0069] | 0.9924 [0.9796, 1.0158] | 1.0004 [0.9850, 1.0062] |
| Five | 941,781 | 0.9921 [0.9807, 1.0028] | 0.9796 [0.9641, 0.9968] | 0.9917 [0.9843, 1.0018] |

The only interval excluding parity is Five on the periodic
input. Five saves 1,105 function bytes overall. Neither policy
establishes a repeatable improvement across the other inputs.
Retain the solver experiment without changing selection.

## R201 Combine SIMD grouping and register allocation

Keep R199 fixed and enable the existing SIMD regions, vector
blocks and packed copies separately and in combination in an
experimental build. The regular option parser still selects
one experiment at a time. Check all eight combinations on
the R132 source trace. Regions found six sites and left all
four guest totals unchanged when toggled.

| Other choices | Temporary ranges | SIMD blocks | Packed copies | Executed instructions |
| --- | ---: | ---: | ---: | ---: |
| None | 343 | 0 | 0 | 15,343,542 |
| Blocks | 339 | 2 | 0 | 15,260,996 |
| Copies | 178 | 0 | 1,029 | 15,195,071 |
| Blocks and copies | 174 | 2 | 1,029 | 15,112,525 |

Blocks reduced ZSTD_splitBlock from 299,508 instructions to
216,962. The combined policy removed 231,017 instructions
across the codec. All eight variants matched Clang on the
source round trip.

Measure time relative to R199, with 40 trials per placement
and seeds 1201, 201 and 2201. Brackets are paired 95% intervals.

| Build | Function bytes | Source | Periodic | Code |
| --- | ---: | ---: | ---: | ---: |
| R199 | 942,886 | 1 | 1 | 1 |
| Regions | 940,969 | 1.0032 [0.9894, 1.0152] | 0.9830 [0.9596, 1.0027] | 0.9904 [0.9837, 0.9972] |
| Blocks | 942,534 | 0.9964 [0.9813, 1.0104] | 0.9838 [0.9598, 1.0078] | 0.9961 [0.9806, 1.0073] |
| Copies | 857,612 | 0.9902 [0.9829, 1.0042] | 1.0008 [0.9708, 1.0293] | 0.9981 [0.9856, 1.0095] |
| All | 855,340 | 0.9912 [0.9756, 1.0061] | 0.9821 [0.9589, 1.0090] | 0.9866 [0.9744, 0.9988] |

All saves 87,546 function bytes, or 9.3%. Its Zstd time is
0.9866 relative to R199 by geometric mean, with only Code's
interval excluding parity. Relative to R130 it takes 0.8587,
0.7937 and 0.8570 on source, periodic and Code respectively.

| All / R199 | LZ4 | zlib |
| --- | ---: | ---: |
| Source | 0.9941 [0.9791, 1.0100] | 0.9666 [0.9504, 0.9859] |
| Periodic | 1.0098 [0.9825, 1.0343] | 0.9348 [0.9027, 0.9545] |
| Code | 0.9926 [0.9702, 1.0115] | 0.9806 [0.9665, 0.9920] |

The clearest time improvement is on zlib. The size saving
comes primarily from packed copies. Recheck this combination
with the broader frontend support before exposing it as an
option. The separate selectors remain useful for attribution.

## R202 Select explicit BMI2 low field intrinsics

Repeat the R126 build with Clang 23 and `-mbmi2` on every C
compilation, keeping the other flags and link order fixed.
At O2 this produces 25 calls to `llvm.x86.bmi.bzhi.64`. R130,
R154, R193 and R199 all rejected the module. R130's separate
feature annotation after linking had no such calls.

Identify the 32-bit and 64-bit intrinsics by LLVM ID. Retain
the call and mark it for the existing R130 register recipe
when field selection and the target feature are enabled.
Require the C calling convention, no operand bundles and no
mandatory tail call. The SMT generator now checks the entire
count domain. Use only the low byte of the index. Keep the
source unchanged when that index reaches or exceeds the lane
width and clear the upper word on every 32-bit result. The
generated instruction table is unchanged.

The focused test exercises 4,096 inputs at each width against
an independent C reference, including high count bits. Check
failure with an absent enabling option, a negative feature and
conflicting feature declarations. The previous 4,096-input
shift suite also passed. The original R130 fixture still emits
the R199 object.

For the directly targeted 38-file builds, O2 now selects 2,193
variable shifts and 72 fields. O1 selects 1,811 shifts and 75
fields. Each passed the R132 stream checks with source, SQLite,
Code, PDF and DVI. Os still rejects an aggregate in zstdmt_compress
and O3 a vector shape in zstd_compress. Keep these failures
separate from intrinsic coverage.

The LLVM 23 integrated builds reproduced both the R199 fixture
and the direct O2 object. The generated table matched byte for
byte. `make llvm-object-check` and `make check-quick` passed.

## R203 Return flat pointer pairs and expand larger lane masks

R202 isolated an Os failure in zstdmt_compress and an O3
failure in zstd_compress. Handle a first lane of type ptr
in the existing two-lane x86-64 return path, requiring address
space zero, a 64-bit pointer and an i64 second lane. Keep
the second lane in the existing private home. Test the same
function in both directions across the Clang ABI boundary
and check both a pointer increment and a length decrement.

Raise the fixed vector lane expansion limit to 64. Test a
48-lane and a 64-lane unsigned comparison, packing the i1
results into a scalar integer. Compare each with Clang on
512 input pairs. The focused checks passed with LLVM 18 and 23.

| Clang 23 frontend with -mbmi2 | IR instructions | Temporary ranges | Variable shifts | Low fields |
| --- | ---: | ---: | ---: | ---: |
| O1 | 138,382 | 109 | 1,811 | 75 |
| O2 | 175,901 | 344 | 2,193 | 72 |
| O3 | 189,268 | 357 | 2,376 | 72 |
| Os | 126,039 | 53 | 1,767 | 64 |

Each 38-file module compiled to ELF. Compare against Clang
on the same bitcode with further IR passes disabled. All
four builds passed the stream and buffer checks on five
inputs. R195 also passed 1,500 frames per build using six
inputs, ten lengths and 25 levels. Recompiling R130 still
reproduces the R199 object.

Both LLVM 23 integrated compilers matched the four directly
targeted objects. The full local LLVM object check and quick
check passed.

## R204 Match Clang and Fiat function entry addresses

[matched.py](matched.py) emits the R203 builds from the same
linked bitcode as Clang 23. Pass `-O2 -Xclang -disable-llvm-passes`
to Clang's backend and keep its functions in separate sections.
Read their alignment and sizes from the object. Reserve enough
space for the larger body and use a linker script to put both
versions at the same address. Verify every function entry and
length in both static executables. Reject any change to the
unlinked Fiat bodies. Use 0, 16, 32 and 48 byte offsets,
rounding down to preserve alignments greater than 16.
The padding can change distances relative to normal linking.

Use the R203 O2 build for all six R190 inputs. Repeat with O3,
O1 and Os frontend optimization for the first three inputs.
The backend settings stay fixed. Check all eight linked
executables on each input before timing. Run 48 comparisons
per placement on one CPU. Randomize placement and candidate
order, reversing both the next trial. Compute paired 95%
intervals as in R132. Lower ratios favor Fiat.

```sh
taskset -c 3 python3 benchmarks/meaning/matched.py out all.bc \
  "$LZ4/lib" "$ZLIB" "$z/lib" --trials 48 --seed 204 \
  --input periodic --input source --input sqlite \
  --input pdf --input dvi --input code
```

The seeds for the four frontend settings are 204, 1204, 2204
and 3204 plus the zero-based input index. The compilation
column gives a single cold backend invocation per compiler in
milliseconds, excluding linking. Use it only for scale.

| Frontend | Functions | Overaligned | Function bytes Fiat / Clang | Cold ms Fiat / Clang |
| --- | ---: | ---: | ---: | ---: |
| O2 | 641 | 29 | 942,864 / 614,234 | 490.8 / 5988.3 |
| O3 | 634 | 29 | 1,004,645 / 663,364 | 412.3 / 5722.3 |
| O1 | 643 | 29 | 769,186 / 553,879 | 325.8 / 4575.4 |
| Os | 682 | 29 | 675,805 / 477,558 | 375.9 / 4635.9 |

| Frontend | Input | Zstd Fiat / Clang | LZ4 | zlib |
| --- | --- | ---: | ---: | ---: |
| O2 | Periodic | 1.1302 [1.1026, 1.1551] | 1.0545 | 1.0332 |
| O2 | Source | 1.0781 [1.0679, 1.0883] | 1.1049 | 1.0851 |
| O2 | SQLite | 1.0839 [1.0685, 1.0935] | 1.0831 | 1.0939 |
| O2 | PDF | 1.1217 [1.0990, 1.1512] | 1.1455 | 1.1748 |
| O2 | DVI | 1.0864 [1.0710, 1.1033] | 1.1044 | 1.1080 |
| O2 | Code | 1.0968 [1.0831, 1.1147] | 1.1246 | 1.1062 |
| O3 | Periodic | 1.1229 [1.1016, 1.1378] | 1.0618 | 1.0387 |
| O3 | Source | 1.0824 [1.0695, 1.0993] | 1.0851 | 1.0978 |
| O3 | SQLite | 1.0847 [1.0696, 1.0953] | 1.1001 | 1.0799 |
| O1 | Periodic | 1.3555 [1.3167, 1.3801] | 1.0926 | 1.0366 |
| O1 | Source | 1.1829 [1.1763, 1.1928] | 1.1387 | 1.0671 |
| O1 | SQLite | 1.1925 [1.1714, 1.2092] | 1.1241 | 1.0631 |
| Os | Periodic | 1.1637 [1.1470, 1.1804] | 1.0171 | 1.0173 |
| Os | Source | 1.1014 [1.0787, 1.1208] | 1.0780 | 1.0478 |
| Os | SQLite | 1.0832 [1.0646, 1.0972] | 1.0846 | 1.0608 |

Across the six O2 inputs the time ratios to Clang by geometric
mean are 1.0993 for Zstd, 1.1025 for LZ4 and 1.0994 for zlib.
On the common first three inputs, Zstd ratios are 1.0972 with
O2, 1.0965 with O3, 1.2412 with O1 and 1.1156 with Os.
These are comparisons inside each build. They cannot rank the
absolute run times of different frontend choices. The direct O2
Fiat bodies are 53.5% larger than Clang's. Code footprint
remains a separate problem even near time parity.

## R205 Make vector fallback construction order explicit

Build R203 with GCC at `-O0` using AddressSanitizer, UBSan,
`-D_GLIBCXX_ASSERTIONS` and `-fno-sanitize-recover=all`. Use
the same LLVM 23 libraries as the optimized Clang build. Code
generation completed without diagnostics on the R203 modules and
both SQLite modules. Compare the resulting relocatable objects.

On the direct `-O2 -mbmi2` input, 6 of 641 function bodies
differed. The compiler reported 449 flag selects in the Clang
build and 509 in the GCC build. A select constructor had two
calls that each inserted an instruction. C++ lets either call
run first. Putting the subtraction before the comparison in
unsigned saturating subtraction eliminated five differences.
The remaining function, ZSTD_splitBlock, had six absolute-value
operations on two-lane vectors. Constructing the negation before
the comparison removed the remaining difference.

| Frontend | Differing bodies initially | After subtraction | After both |
| --- | ---: | ---: | ---: |
| -O1 | 0 | 0 | 0 |
| -O2 | 6 | 1 | 0 |
| -O3 | 6 | 1 | 0 |
| -Os | 3 | 1 | 0 |

An optimized GCC build of the revised source agreed with Clang
on all four complete objects and the original R130 bitcode.
The order change did not settle the separate SQLite differences.

The LLVM 23 integrated builds reproduced the four directly
targeted objects. The R130 fixture also matched the revised
compiler. The LLVM object and quick checks passed.

## R206 Repeat the integrated compiler comparison

Use R190's 38-file fixture and compiler options. R199 and
R205 share the R193 register reservations and R199 direct
selection. R203 emits the same object as R199 on this input.
The R205 object includes the evaluation order changes.
Compare cold compiler times using R171 with 160 rounds,
seed 206, one warm-up per compiler and a pinned core. Verify
every object, including all four warm-ups.

| Compiler | Median ms | Paired time / R130 | Function bytes |
| --- | ---: | ---: | ---: |
| R130 | 385.63 | 1 | 985,734 |
| R154 | 395.61 | 1.0276 [1.0148, 1.0429] | 950,090 |
| R199 | 397.85 | 1.0340 [1.0180, 1.0465] | 942,886 |
| R205 | 398.05 | 1.0408 [1.0286, 1.0582] | 942,383 |

For native timing use the R132 method with 64 trials per
placement and seeds 206 through 5206 in steps of 1,000.
The first two comparisons below match function entries.
The last compares natural layouts. R204 separately matches
Clang's entry addresses on directly targeted frontend output.
Intervals are paired 95% bootstrap estimates.

| Zstd | R205 / R130 | R205 / R154 | R205 / Clang |
| --- | ---: | ---: | ---: |
| Periodic | 0.7765 [0.7628, 0.7883] | 0.9242 [0.9144, 0.9370] | 1.0816 [1.0523, 1.1087] |
| Source | 0.8657 [0.8545, 0.8781] | 0.9716 [0.9587, 0.9874] | 1.0869 [1.0325, 1.1163] |
| SQLite | 0.8631 [0.8591, 0.8689] | 0.9704 [0.9609, 0.9804] | 1.0842 [1.0730, 1.1014] |
| Code | 0.8740 [0.8671, 0.8824] | 0.9590 [0.9498, 0.9660] | 1.1333 [1.0940, 1.1464] |
| PDF | 0.8730 [0.8619, 0.8841] | 0.9219 [0.9029, 0.9363] | 1.1004 [1.0263, 1.1384] |
| DVI | 0.8626 [0.8550, 0.8679] | 0.9604 [0.9514, 0.9689] | 1.0917 [1.0650, 1.1139] |

The geometric means across inputs are 0.8518, 0.951, 1.0962, respectively.

| R205 / R130 | 0 | 16 | 32 | 48 |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.7664 | 0.7771 | 0.7883 | 0.7744 |
| Source | 0.8787 | 0.8623 | 0.8615 | 0.8604 |
| SQLite | 0.8575 | 0.8661 | 0.8591 | 0.8696 |
| Code | 0.8591 | 0.8697 | 0.8815 | 0.8860 |
| PDF | 0.8961 | 0.8741 | 0.8549 | 0.8673 |
| DVI | 0.8507 | 0.8680 | 0.8547 | 0.8773 |

| R205 / R130 | LZ4 | zlib |
| --- | ---: | ---: |
| Periodic | 0.9917 [0.9757, 1.0057] | 0.9788 [0.9606, 1.0049] |
| Source | 0.9842 [0.9710, 0.9965] | 0.9892 [0.9742, 1.0067] |
| SQLite | 0.9917 [0.9794, 1.0004] | 1.0052 [0.9964, 1.0137] |
| Code | 0.9797 [0.9688, 0.9926] | 1.0146 [1.0051, 1.0256] |
| PDF | 0.9776 [0.9596, 1.0012] | 0.9815 [0.9665, 0.9933] |
| DVI | 0.9817 [0.9733, 0.9885] | 1.0026 [0.9954, 1.0121] |

All 24 placement medians are below 0.90. Even the highest
upper endpoint across the six pooled Zstd intervals is below
0.89. R205 reduces Zstd time by 14.8% on geometric mean. The
largest observed slowdown for another codec is 1.46% on zlib
with Code. R205 has a 4.08% median paired compilation penalty.
Its upper endpoint of 5.82% leaves some uncertainty about the
5% budget. R199 falls inside the budget on this repeat.

## R207 Sequence floating point and wide comparison lowering

The R205 vector fixes left 27 function bodies differing between
optimized GCC and Clang builds in each of the two x86-64 SQLite
modules. For example, the two expansions of an ordered FP test
could compare the first operand with itself before or after the
other comparison. That changed which results were available for
fusion and which operands were still resident.

Evaluate the first operand explicitly for ordered FP comparison
pairs, the right shift and sticky bit in unsigned conversion, the
two halves of a wide equality and the two sign extensions for
saturating subtraction. This preserves the previous Clang order.
Do not relax any FP semantics.

Build the compiler at `-O2` with each host compiler and the same
LLVM 23 reader. Use all five R190 options. Compare the entire
relocatable ELF for each of the following inputs.

* Both R70 SQLite modules (1,480 functions each).
* R130's BMI2-enabled 38-module input.
* All four R203 inputs from Clang with `-mbmi2`.

All seven pairs matched byte for byte. Both SQLite programs
matched the reference output. On the four directly targeted
builds, all 6,000 R195 frame comparisons passed. This is a
cross-build regression check, not a guarantee about every version
of the host standard library or LLVM.

For a cross-target check, build the six CoreMark and seven bzip2
modules from the existing benchmark drivers with scalar Clang
`-O2` on each of x86-64, AArch64 and RV64. Enable `-mbmi2` and
the full R190 option sequence on x86-64 only. All 39 objects
matched across compiler hosts. The CoreMark CRCs for both seed
sets at 1,000 iterations matched Clang, and the three supplied
bzip2 streams matched byte for byte on each target. The short
CoreMark run checks results only. Use native x86-64 and QEMU
user mode for the other two targets.

Rebuild the normal and placement tools from the integrated
sources. Both reproduce the four directly targeted objects
at natural layout. The normal tool also reproduces the R130
fixture compiled by R205. The LLVM object and quick checks
passed locally.

## R208 Repeat on the baseline x86 feature set

Use R126 bitcode before R130's feature annotation. Verify
that R130 emits its archived object for that fixture. All three
builds report zero bit shifts selected by the BMI2 matcher.
The latest compiler reports 289 temporary ranges and 20
direct pointer choices. The R205 placement binary in natural
mode and the R207 compiler produce the same ELF. Repeat the
R171 comparison with 96 rounds and seed 208, checking 291
outputs including warm-ups.

| Compiler | Median ms | Paired time / R130 | Function bytes |
| --- | ---: | ---: | ---: |
| R130 | 389.77 | 1 | 998,432 |
| R154 | 399.85 | 1.0228 [1.0045, 1.0341] | 962,821 |
| R207 | 407.41 | 1.0397 [1.0078, 1.0719] | 957,987 |

Use R190 options and 48 trials per placement with seeds 208,
1208, 2208 and 3208. The first two ratios compare matched
entry addresses. Clang runs at its natural layout on the same
baseline bitcode.

| Zstd | R207 / R130 | R207 / R154 | R207 / Clang |
| --- | ---: | ---: | ---: |
| Periodic | 0.8727 [0.8514, 0.8910] | 0.9789 [0.9542, 1.0000] | 1.2279 [1.1825, 1.2613] |
| Source | 0.9329 [0.9205, 0.9446] | 0.9969 [0.9873, 1.0087] | 1.1176 [1.0866, 1.1450] |
| Code | 0.9274 [0.9193, 0.9325] | 0.9804 [0.9740, 0.9857] | 1.1450 [1.1381, 1.1534] |
| PDF | 0.9114 [0.9003, 0.9220] | 0.9509 [0.9424, 0.9597] | 1.1072 [1.0935, 1.1253] |

The geometric means across inputs are 0.9108, 0.9766, 1.1484, respectively.

| R207 / R130 | 0 | 16 | 32 | 48 |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.8630 | 0.8863 | 0.8852 | 0.8565 |
| Source | 0.9315 | 0.9327 | 0.9295 | 0.9379 |
| Code | 0.9277 | 0.9408 | 0.9262 | 0.9152 |
| PDF | 0.8963 | 0.9032 | 0.9346 | 0.9118 |

| R207 / R130 | LZ4 | zlib |
| --- | ---: | ---: |
| Periodic | 0.9702 [0.9540, 0.9922] | 0.9736 [0.9515, 0.9968] |
| Source | 0.9775 [0.9625, 0.9958] | 1.0059 [0.9819, 1.0195] |
| Code | 0.9721 [0.9658, 0.9836] | 1.0092 [0.9998, 1.0149] |
| PDF | 0.9961 [0.9803, 1.0096] | 0.9832 [0.9730, 0.9952] |
The baseline build saves 8.9% on geometric mean. Only Periodic
clears the 10% target across its four placements. The baseline
feature set still benefits from allocation and scalar selection,
but R206's gains do not transfer in full. The 3.97% paired
compile penalty has an upper endpoint of 7.19%. These are runs
on the same CPU with different feature permissions. They cannot
predict the exact result on an older microarchitecture.

## R209 Exercise register reservations after scalar optimization

Give [bit_loops.py](bit_loops.py) the option to run LLVM 23
`opt` once on each generated module. Disable loop unrolling,
loop vectorization and SLP. Use the resulting bitcode for both
backends and disable Clang's further IR passes. For the size
case mark every function `optsize` and use O2, following LLVM
23's diagnostic for the removed Os pipeline. The compiler
under test receives only the bitcode.

Use 384 extended seeds starting at 5056, 24 functions per seed
and 128 argument sets per function. Compare the return value
and all 512 writable bytes. Run once with the R193 option pair
and once with all five R190 options. The counts below are per
Fiat option set.

| Pipeline | Executions | Joined slots | Variable shifts | Temporary ranges |
| --- | ---: | ---: | ---: | ---: |
| O1 | 1,179,648 | 37,029 | 55,924 | 1,910 |
| O2 | 1,179,648 | 36,803 | 55,905 | 1,926 |
| O2 with optsize | 1,179,648 | 36,803 | 55,905 | 1,926 |

Both option sets gave the same counts. The size configuration
gave the same totals as O2, so do not count these as independent
programs. All comparisons passed. This is differential coverage
of the supported scalar loops.

## R210 Check three other Zstd releases

Keep LZ4 and zlib fixed. Replace only Zstd with the following
unmodified upstream source archives from the [Debian
pool](https://deb.debian.org/debian/pool/main/libz/libzstd/),
checking the SHA-256 against the corresponding source description.

| Archive | SHA-256 |
| --- | --- |
| libzstd_1.4.8+dfsg.orig.tar.xz | `1e8ce5c4880a6d5bd8d3186e4186607dd19b64fc98a3877fc13aeefd566d67c5` |
| libzstd_1.5.4+dfsg2.orig.tar.xz | `8cf4bbb65e77ec348d052c8d6230eba66d435bddf64c8b5be2fcb16880c19953` |
| libzstd_1.6.0+dfsg.orig.tar.xz | `48a893bf7b1a2e216a1d6710604ffd447d1d5b7b857da50fd347f70f5d6cd204` |

Use the R126 C file globs, options and link order with LLVM 23.
These cover 37 translation units for the first two releases
and 38 for 1.6.0. Base is the original x86-64 target. Feature
uses R130's addition of BMI2 to the linked bitcode. Direct
passes `-mbmi2` to Clang when compiling each C file instead.
Run the R207 compiler with the five R190 switches. Check that
Fiat and Clang emit the same set of defined text symbols.
Sum their function sizes, excluding inter-function padding.

| Release | Target | Functions | Temporary ranges | Direct pointer choices | Fiat bytes | Clang bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1.4.8 | Base | 560 | 268 | 0 | 907,698 | 583,436 |
| 1.4.8 | Feature | 560 | 291 | 0 | 899,514 | 585,685 |
| 1.4.8 | Direct | 560 | 291 | 0 | 899,451 | 585,566 |
| 1.5.4 | Base | 623 | 274 | 0 | 927,045 | 593,334 |
| 1.5.4 | Feature | 623 | 295 | 0 | 912,788 | 593,216 |
| 1.5.4 | Direct | 623 | 296 | 0 | 912,766 | 592,923 |
| 1.6.0 | Base | 646 | 288 | 20 | 960,498 | 616,556 |
| 1.6.0 | Feature | 646 | 350 | 20 | 945,245 | 616,714 |
| 1.6.0 | Direct | 646 | 351 | 20 | 945,239 | 616,293 |

All nine builds passed the R195 checks of 1,500 frames each.
Also check R130 and R154 on every configuration they accept.
Both reject Direct on 1.5.4 and 1.6.0 at the explicit 64-bit
BZHI intrinsic. Their seven other builds each passed, for
34,500 verified frame comparisons including the candidate.
Retain Feature for matched comparisons with R130. The older
releases exercise the short register reservations without any
of the inline pointer choices.

## R211 Measure native performance on three other releases

Use the Feature modules from R210 and the same three compilers
as R208. Use the R132 harness with headers from the corresponding
release. Verify each natural object against its R210 build.
Measure Source and Code in that order on 1.6.0, 1.5.4 and
1.4.8, starting at seed 211 and adding 1,000 for each run.
Use 40 trials at each placement. As in R206, the two Fiat
comparisons match entry addresses. Clang uses its natural layout.
Intervals use the paired bootstrap.

| Release and payload | R207 / R130 | R207 / R154 | R207 / Clang |
| --- | ---: | ---: | ---: |
| 1.6.0-Source | 0.8812 [0.8720, 0.8902] | 0.9665 [0.9567, 0.9779] | 1.0802 [1.0490, 1.0893] |
| 1.6.0-Code | 0.8732 [0.8649, 0.8806] | 0.9510 [0.9444, 0.9591] | 1.1049 [1.0853, 1.1222] |
| 1.5.4-Source | 0.9125 [0.9020, 0.9200] | 0.9865 [0.9782, 0.9989] | 1.0811 [1.0617, 1.1047] |
| 1.5.4-Code | 0.9259 [0.9151, 0.9367] | 0.9920 [0.9810, 1.0015] | 1.1138 [1.0859, 1.1311] |
| 1.4.8-Source | 0.9266 [0.9193, 0.9348] | 0.9907 [0.9812, 1.0000] | 1.0662 [1.0495, 1.1045] |
| 1.4.8-Code | 0.9358 [0.9237, 0.9442] | 0.9959 [0.9884, 1.0067] | 1.1027 [1.0735, 1.1258] |

The geometric mean ratios across six runs by column are 0.9089, 0.9803, 1.0914, respectively.

| R207 / R130 | 0 | 16 | 32 | 48 |
| --- | ---: | ---: | ---: | ---: |
| 1.6.0-Source | 0.8850 | 0.8762 | 0.8780 | 0.8857 |
| 1.6.0-Code | 0.8910 | 0.8676 | 0.8829 | 0.8517 |
| 1.5.4-Source | 0.9134 | 0.9152 | 0.9095 | 0.9118 |
| 1.5.4-Code | 0.9339 | 0.9084 | 0.9312 | 0.9303 |
| 1.4.8-Source | 0.9371 | 0.9319 | 0.9131 | 0.9245 |
| 1.4.8-Code | 0.9298 | 0.9307 | 0.9322 | 0.9506 |

| R207 / R130 | LZ4 | zlib |
| --- | ---: | ---: |
| 1.6.0-Source | 0.9971 [0.9869, 1.0051] | 0.9959 [0.9811, 1.0059] |
| 1.6.0-Code | 0.9610 [0.9474, 0.9739] | 1.0166 [1.0061, 1.0241] |
| 1.5.4-Source | 0.9916 [0.9732, 1.0083] | 1.0003 [0.9883, 1.0157] |
| 1.5.4-Code | 0.9782 [0.9684, 0.9889] | 1.0167 [1.0071, 1.0300] |
| 1.4.8-Source | 0.9996 [0.9905, 1.0120] | 0.9886 [0.9770, 1.0041] |
| 1.4.8-Code | 0.9936 [0.9789, 1.0104] | 1.0142 [1.0018, 1.0207] |

The 1.6.0 runs save more than 10% at every tested offset on
both inputs. The two older releases save 6.4% to 8.8% on the
pooled estimates. Neither older release uses direct pointer
selection, but the release comparison also changes the source
and layout. It does not isolate that optimization. On all three
versions zlib on Code regresses between 1.4% and 1.7%.

## R212 Trace the change in compression strategy

Compile the R130 bitcode with the R207 compiler and R190 options.
Use the R196 source input and level controls in the R132 QEMU
trace driver. Count the instructions in linked codec functions
over one full round trip. Match the compressed stream against
the corresponding Clang build and verify the restored input.

| Level | R130 | R154 | R207 | Clang |
| --- | ---: | ---: | ---: | ---: |
| 1 | 16,061,611 | 14,152,839 | 13,499,779 | 11,300,604 |
| 3 | 19,004,673 | 16,357,356 | 15,343,589 | 13,067,072 |
| 5 | 37,574,100 | 35,730,970 | 35,204,775 | 30,198,032 |
| 9 | 74,366,290 | 73,564,034 | 73,634,233 | 60,008,939 |

Level 5 executes 23,492,557 Fiat instructions in
`ZSTD_RowFindBestMatch_noDict_5_5` against 20,655,948 for
Clang. At level 9 the `_4_5` version dominates.

| Level 9 row search | R207 | Clang |
| --- | ---: | ---: |
| Instructions | 58,601,625 | 48,200,471 |
| Stack operands | 5,602,061 | 5,317,478 |
| Register MOVs | 7,465,416 | 2,988,720 |
| LEAs | 7,364,979 | 3,522,836 |
| Jump instructions | 9,353,556 | 7,924,684 |
| Executed instruction bytes | 231,516,184 | 175,489,390 |

One loop header has 1,108,204 visits. A 64-bit BSF precedes
a self move of the low word, followed by a word addition,
copy, mask, indexed load and zero test. The latch also tests
a live AND result immediately after computing it. Finally,
the block order puts the latch just before the header. Two
alignment NOPs execute on each of 1,042,734 fallthroughs.
These counts suggest three independent experiments. They
cannot predict the cycle cost of the padding or copies.

## R213 Project scan results and carry live condition flags

Run `PYTHONPATH=tools python3 benchmarks/meaning/live_outputs.py`.
Separate the zero-input path of BSF, where the destination is
undefined. Check the nonzero paths cover exactly the domain
of a defined result. Test unsigned projections to 1, 8, 16
and 32 bits. Z3 proves the last three, so allow these truncations
of a 64-bit zero-poison CTZ to share the original register home.
The selected BSF costs three cycles and one micro-op.

For 32-bit and 64-bit AND, OR and XOR, check the .fi zero flag
against a comparison of the full destination with zero. Check
representative MOV and LEA forms preserve the flags. These checks
cover the register semantics and examples of preserving operations.
They do not prove every immediate or indexed encoding.

* Scan shares the home at 79 truncations.
* Flags tracks the position of the last ordinary logical operation.
  Reuse ZF for an equality or inequality against zero directly
  controlling the terminator. Require the same block, with no
  bytes emitted in between except a simple 32-bit load using
  assigned base and index registers. This version excludes
  deferred index computations. It eliminated 114 tests.
* Fall skips alignment at 446 loop headers where the preceding
  block belongs to the loop and has an edge to the header.
  This is a conservative way to identify padding that might
  execute on a backedge.

Count guest instructions for one R212 round trip at each level.
All streams and restored bytes matched Clang.

| Choice | Level 1 | Level 3 | Level 5 | Level 9 |
| --- | ---: | ---: | ---: | ---: |
| R207 | 13,499,779 | 15,343,589 | 35,204,775 | 73,634,233 |
| Scan | 13,499,770 | 15,343,590 | 34,654,302 | 71,417,830 |
| Flags | 13,499,702 | 15,343,559 | 35,204,716 | 73,634,202 |
| Fall | 13,400,731 | 15,236,525 | 34,879,630 | 71,434,415 |
| Scan + Flags | 13,499,693 | 15,343,560 | 34,654,243 | 71,417,799 |
| All | 13,400,611 | 15,236,485 | 34,307,572 | 69,217,970 |

Despite the static count, Flags saves just 31 executed
instructions at level 9. The hottest comparisons run across
a folded scaled address and inside a compound branch. Test
the actual distance to the point of emission in those cases.

## R214 Reuse flag outputs in compound branches

Retain R213 Scan and Fall. Extend Flags to resolve an index
through its folded source. Require assigned base and index
registers to cross a 32-bit load. Allow a single-use comparison
when its conditional branch is emitted with the same flag state,
including the first test of a compound decision. Track the
position after each selected producer. Reset at basic block
boundaries.

The R130 module now has 208 sites. For three builds with extended
Flags, record the physical extent of each producer and the branch
offset after layout. Compare each marked object with an ordinary
build. Disassemble the interval and check that the final logic
operation matches the expected width and opcode, followed only
by register transfers, loads or LEAs and the equality branch.
Use the R130 module, the four R203 modules, both R70 SQLite
modules and the three R210 Feature modules. All 30 objects
matched. Of 4,590 sites, 4,377 used AND and 213 used OR.
There were 756 with intervening instructions. XOR had no
coverage in this sample. This audit checks observed instructions
and does not establish general scheduling correctness.

| Build | Level 3 instructions | Level 5 | Level 9 |
| --- | ---: | ---: | ---: |
| R207 | 15,343,589 | 35,204,775 | 73,634,233 |
| Flags | 15,343,559 | 34,908,013 | 70,375,386 |
| Scan + Flags | 15,343,560 | 34,379,049 | 68,224,376 |
| All | 15,236,485 | 33,757,247 | 67,067,281 |

Use the R195 level checks on six variants and all six inputs.
All 9,000 frames and restored byte arrays matched Clang.
For timing use the R196 source experiment with twelve Zstd
round trips per measured batch and one each of LZ4 and zlib.
Report only Zstd here. Use 48 trials per placement and seeds
9214, 5214 and 3214. Normalize to R207.

| Build | Function bytes | Level 9 | Level 5 | Level 3 |
| --- | ---: | ---: | ---: | ---: |
| Fall | 939,119 | 0.9891 [0.9704, 1.0034] | 1.0099 [0.9981, 1.0217] | 1.0110 [0.9929, 1.0218] |
| Scan | 942,208 | 1.0970 [1.0730, 1.1165] | 1.0337 [1.0218, 1.0472] | 1.0200 [1.0018, 1.0354] |
| Flags | 941,982 | 0.9825 [0.9674, 0.9982] | 0.9938 [0.9785, 1.0096] | 1.0033 [0.9842, 1.0202] |
| Scan + Flags | 941,871 | 1.0823 [1.0620, 1.1029] | 1.0371 [1.0237, 1.0501] | 1.0152 [0.9981, 1.0305] |
| All | 938,373 | 1.0627 [1.0517, 1.0825] | 1.0349 [1.0221, 1.0472] | 0.9978 [0.9873, 1.0120] |

At level 9, the combined trace saves 8.9% of the instructions
but takes 6.3% longer. Scan alone takes 9.7% longer. Flags
alone saves 1.75% at this level and is inconclusive at the other
two. Fall alone has no clear benefit. Keep all experimental.
Before assigning the Scan loss to removing a move, check the
physical destination chosen after the two live ranges merge.

## R215 Stress scan results and flag lifetimes in generated loops

Use [flag_loops.py](flag_loops.py) with the R209 driver.
Generate 24 functions per module. Each carries a recurrence
through a conditional store and a compound loop exit. Force
one bit before counting trailing zeros. Truncate to 8, 16 or
32 bits. Use a 32- or 64-bit logical operation, a bounded
index and a 32-bit load. Some paths subtract one between
the load and the conditional test. Compare the return value
and all 512 buffer bytes on 128 cases per function with Clang
23 on the same IR, with further IR passes disabled.

The initial experiment always wrote through the indexed
pointer. With seeds 215 through 470, each flag-enabled mode
reported 6,144 sites. Alternate stores to the base and indexed
pointer to permit more index folding. The checked-in version
uses this second shape.

```sh
python3 benchmarks/meaning/flag_loops.py build/flag-loops --seed 471 --trials 256
```

Use a fresh directory for each compiler. Run both sets with
R207, Flags, Scan + Flags and All. The three experimental
builds use R214's local changes. Each of the eight runs
matched 786,432 cases. Both scan-enabled modes reported
6,144 scan aliases per run. No loop padding was skipped.

Repeat R214's object and instruction audit on the 256
modules from the second set. Each of the three builds emitted the same distribution
of 6,497 sites. There were 2,427 AND, 2,018 OR and 2,052 XOR
producers. In 353 cases instructions separated the producer and
the branch. All 768 objects matched their uninstrumented builds
and every recorded site passed the width and opcode checks.
This samples generated cases. It cannot prove correctness for
every path through an emitter.

## R216 Combine optional SIMD regions with bitstream selection

R201 measured combinations in a local experiment. Repeat the
full combination on R207 by accepting the existing SIMD region
and block options before a bitstream option. Keep their order
fixed. Block selection still enables packed copies. The existing
selector first attempts a block, then a region, then a packed copy,
then an ordinary store. All four choices retain their existing
feature and shape guards.

```sh
build/llvm-object --loop-spills --chain-blocks --split-guards --delay-reads \
  --simd-regions --vector-blocks --bitstream tools/llvm_covers.json in.bc out.o
```

The R130 and R203 modules keep the same sets of function symbols.
The first two size columns sum their body bytes.

| Input | R207 | Combined | SIMD blocks | Regions | Packed copies | Temporary ranges |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| R130 | 942,383 | 855,190 | 2 | 6 | 1,029 | 174 |
| Direct O2 | 942,425 | 855,246 | 2 | 6 | 1,029 | 175 |
| Direct O1 | 769,186 | 766,207 | 0 | 0 | 677 | 106 |
| Direct O3 | 1,004,142 | 916,475 | 2 | 6 | 1,031 | 187 |
| Direct Os | 675,753 | 673,221 | 0 | 1 | 662 | 53 |

The 1,280 SIMD region tests and 3,072 vector block cases matched
Clang in the combined mode. The normal and placement compilers
emitted identical objects for each input at natural layout.
Check all three codecs on six inputs per build. Check all
1,500 R195 frames per build and the two R70 SQLite programs.
All comparisons passed. The variation between O2 and O1 shows
why counting packed copies alone is a poor estimate of bytes
saved. Compare compilation and native performance separately.

The integrated LLVM object and quick checks passed. Compare
R207 and R216 on R130's bitcode with no switches and then
with each of the ten individual switches for regions, blocks,
packed copies, disabling packing, disabling scans, vector-only
selection and the four bitstream modes. All eleven ELF pairs
matched exactly. The parser also rejected five incompatible
or out-of-order combinations. Rebuilding the normal and
placement tools reproduced all four Direct objects. The
normal tool reproduced the combined R130 fixture.

## R217 Measure the combined selector against both releases

Use R130's bitcode, the R190 option sequence on R207 and
the R216 sequence on the combined build. Run R171 on one
core with seed 217. Each of the 160 measured rounds and
the warm-up round checks all three objects against the
corresponding frozen output.

| Compiler | Median ms | Paired time / R130 | Function bytes |
| --- | ---: | ---: | ---: |
| R130 | 457.73 | 1 | 985,734 |
| R207 | 474.27 | 1.0248 [1.0063, 1.0387] | 942,383 |
| R216 | 455.46 | 0.9916 [0.9819, 1.0033] | 855,190 |

Use 64 native trials per placement with seeds 217 through
5217 in steps of 1,000. Check natural placement objects
against the compiler timing references. Match the function
entries for comparisons with R130 and R207. Compare Clang
and Fiat at natural layout in the last column.

| Zstd | R216 / R130 | R216 / R207 | R216 / Clang |
| --- | ---: | ---: | ---: |
| Periodic | 0.7741 [0.7592, 0.7900] | 0.9888 [0.9688, 1.0088] | 1.0561 [1.0222, 1.1033] |
| Source | 0.8583 [0.8524, 0.8670] | 0.9781 [0.9673, 0.9914] | 1.0550 [1.0276, 1.0721] |
| Code | 0.8500 [0.8421, 0.8588] | 0.9809 [0.9691, 0.9908] | 1.0814 [1.0703, 1.1113] |
| PDF | 0.8806 [0.8580, 0.9034] | 1.0225 [0.9966, 1.0472] | 1.0714 [1.0022, 1.1245] |
| SQLite | 0.8551 [0.8412, 0.8668] | 0.9901 [0.9757, 1.0055] | 1.0547 [1.0233, 1.0830] |
| DVI | 0.8474 [0.8375, 0.8613] | 0.9954 [0.9821, 1.0100] | 1.0613 [1.0222, 1.0887] |

The geometric means across inputs are 0.8436, 0.9925, 1.0633, respectively.

| R216 / R130 | 0 | 16 | 32 | 48 |
| --- | ---: | ---: | ---: | ---: |
| Periodic | 0.7726 | 0.7805 | 0.7811 | 0.7623 |
| Source | 0.8614 | 0.8623 | 0.8586 | 0.8508 |
| Code | 0.8639 | 0.8630 | 0.8256 | 0.8479 |
| PDF | 0.8625 | 0.8533 | 0.9123 | 0.8956 |
| SQLite | 0.8565 | 0.8682 | 0.8358 | 0.8605 |
| DVI | 0.8440 | 0.8580 | 0.8460 | 0.8415 |

| R216 / R130 | LZ4 | zlib |
| --- | ---: | ---: |
| Periodic | 0.9806 [0.9616, 0.9995] | 0.9506 [0.9227, 0.9670] |
| Source | 0.9935 [0.9808, 1.0003] | 0.9866 [0.9707, 1.0007] |
| Code | 0.9782 [0.9642, 0.9889] | 0.9963 [0.9854, 1.0105] |
| PDF | 0.9806 [0.9416, 1.0099] | 0.9591 [0.9387, 0.9854] |
| SQLite | 0.9753 [0.9615, 0.9912] | 0.9760 [0.9576, 0.9933] |
| DVI | 0.9754 [0.9589, 0.9942] | 0.9766 [0.9633, 0.9909] |
Relative to R130, R216 saves 15.6% on Zstd by geometric
mean. Five inputs clear the 10% target even at the upper
endpoint. PDF clears it at the point estimate, but its
interval reaches 0.9034 and its +32 placement reaches
0.9123. Overall 23 of 24 placement medians clear 10%.
LZ4 and zlib take 0.9806 and 0.9741 times R130 by geometric
mean, with no observed slowdown in the pooled estimates.

R216 saves 13.2% in function bytes compared with R130. The
paired compiler interval is inside the budget. The difference
between R207 and R216 on Zstd is much smaller than the total
gain. Crediting SIMD with the entire improvement would overlook
the effects of register allocation, loop layout and scalar
selection. The Clang ratio here still includes natural placement.

## R218 Compare the combined selector to Clang across releases

Use [matched.py](matched.py) with R216's seven flags and
the R204 and R210 Direct O2 modules. Keep LZ4 and zlib
unchanged. Compare to Clang 23 at O2 with further IR passes
disabled. Both compilers receive identical linked bitcode.
Verify every function address and the emitted streams before
timing. Each payload gets 48 trials per placement at the
four matched offsets. The seeds start at 218 for 1.5.7 and
1,218 for 1.6.0, increasing by one in table order. Ratios
above one mean Fiat took longer.

| Zstd release | Functions | Clang bytes | Fiat bytes | Size ratio |
| --- | ---: | ---: | ---: | ---: |
| 1.5.7 | 641 | 614,234 | 855,246 | 1.3924 |
| 1.6.0 | 646 | 616,302 | 857,929 | 1.3921 |

| Release | Input | Zstd Fiat / Clang | LZ4 | zlib |
| --- | --- | ---: | ---: | ---: |
| 1.5.7 | Periodic | 1.0939 [1.0614, 1.1257] | 1.0588 | 0.9619 |
| 1.5.7 | Source | 1.0634 [1.0472, 1.0771] | 1.1224 | 1.0572 |
| 1.5.7 | SQLite | 1.0620 [1.0466, 1.0759] | 1.0812 | 1.0556 |
| 1.5.7 | PDF | 1.1021 [1.0732, 1.1332] | 1.1393 | 1.0975 |
| 1.5.7 | DVI | 1.0618 [1.0480, 1.0772] | 1.1119 | 1.0754 |
| 1.5.7 | Code | 1.0982 [1.0875, 1.1172] | 1.1179 | 1.0954 |
| 1.5.7 | Geometric mean | 1.0801 | 1.1049 | 1.0561 |
| 1.6.0 | Periodic | 1.1191 [1.0925, 1.1423] | 1.0360 | 0.9823 |
| 1.6.0 | Source | 1.0836 [1.0726, 1.0899] | 1.0951 | 1.0542 |
| 1.6.0 | SQLite | 1.0608 [1.0460, 1.0756] | 1.0824 | 1.0478 |
| 1.6.0 | PDF | 1.0839 [1.0502, 1.1120] | 1.1607 | 1.1364 |
| 1.6.0 | DVI | 1.0716 [1.0575, 1.0871] | 1.1134 | 1.0846 |
| 1.6.0 | Code | 1.0870 [1.0759, 1.0985] | 1.1178 | 1.0842 |
| 1.6.0 | Geometric mean | 1.0842 | 1.1002 | 1.0639 |

Both matched Zstd ratios are about 1.08. On 1.5.7, R204
reported 1.0993 for Zstd, 1.1025 for LZ4 and 1.0994 for
zlib. These were separate runs. Use R217 for the direct
paired comparison between selectors. Even with the smaller
objects, the current build emits 39% more function bytes than
Clang. Every Zstd interval here remains above one.

The single cold compilations for the two linked modules took
409 and 416 ms for Fiat and 6,286 and 5,878 ms for Clang.
These observations include the benchmark compilation options,
including function sections on Clang. They exclude C to bitcode
translation and do not establish a precise compile speed ratio.

## R219 Repeat compilation with the integrated executable

Use [compile_pairs.py](compile_pairs.py), pinned to one core.
Reuse the R217 module and require byte identity against the
previously timed object for every invocation of each compiler.
Use R130 with `--bitstream` and R216 with the seven options
in its example. Measure complete process time through ELF
emission after a warm-up. Exclude C frontend compilation and
linking. Use seed 219 and bootstrap reversed pairs.

| Compiler | Process median ms | Paired median / R130 | 95% interval |
| --- | ---: | ---: | ---: |
| R130 | 397.34 | 1 | |
| R216 | 393.08 | 0.9904 | 0.9837 to 0.9955 |

All 1,026 objects matched, including the two warm-ups.
The 512 measured pairs put the integrated tool inside the
5% allowance. This confirms the R217 result on another core
with two executables instead of three. The small improvement
in compilation time is specific to this fixture and machine.

Independently rerun the extended [bit_loops.py](bit_loops.py)
check with all seven options on seeds 7936 to 8031, with the
same Clang oracle used in R209. Each row covers 294,912
executions. All return values and buffers matched.

| IR | Joined slots | Variable shifts | Temporary ranges |
| --- | ---: | ---: | ---: |
| Unoptimized | 13,664 | 16,090 | 1,086 |
| O1 | 9,465 | 13,751 | 462 |
| O2 | 9,393 | 13,746 | 479 |
| O2 with optsize | 9,393 | 13,746 | 479 |

## R220 Separate compression and decompression by level

Use the R217 compiler options, R130 module and Source payload.
Measure each phase separately using the R214 repeat counts.
Time 12 Zstd calls per batch, 40 reversed-order trials per
placement, seed 220 plus 1,000 times the compression level.
Compare the natural objects byte for byte with the reference
objects in R219. Verify output and linked entry addresses
before timing. Compute paired intervals over the four matched
placements. Use natural layout only for Clang comparisons.

| Level | Encode / R130 | Decode / R130 | Encode / Clang | Decode / Clang |
| --- | ---: | ---: | ---: | ---: |
| 1 | 0.9171 [0.8959, 0.9367] | 0.7084 [0.6955, 0.7320] | 1.0691 [0.9937, 1.0980] | 0.9454 [0.9115, 0.9673] |
| 3 | 0.8879 [0.8730, 0.9093] | 0.7171 [0.6966, 0.7388] | 1.0777 [1.0326, 1.1214] | 0.9386 [0.9029, 1.0263] |
| 5 | 0.8974 [0.8854, 0.9101] | 0.7155 [0.6925, 0.7379] | 1.1697 [1.1314, 1.1912] | 0.9636 [0.9482, 1.0380] |
| 9 | 0.8583 [0.8313, 0.8754] | 0.7374 [0.7083, 0.7549] | 1.2712 [1.2105, 1.3416] | 0.9393 [0.7764, 1.0801] |

Relative to R130, decompression takes 26.3% to 29.2% less
time across these frames. Compression saves 8.3% to 14.2%.
On this input compression at level 9 still costs 27.1% more
than Clang at natural layout. Only the level 1 decompression
interval excludes parity with Clang. These phase estimates
have different cache behavior from alternating encode and
decode. Use R217 for whole round trips.

## R221 Isolate an old destination dependency in bit scans

Inspect the R214 level 9 row search. Before Scan, the loop
latch computes the new input in R8 and copies it to RCX.
BSF reads RCX and writes R8, which held the same value.
After Scan the latch still forwards R8 to RCX but the
destination of BSF is R9. On the previous iteration R9 was
loaded using the index derived from the previous scan.
An out-of-order core that treats this destination as an
input can serialize the scan, address calculation and load.

Run `PYTHONPATH=tools python3 benchmarks/meaning/scan_dependency.py`.
For distinct registers and nonzero input, Z3 checks that XOR
or SUB with identical operands clears the destination, leaves
the source intact and preserves the defined scan result.
Flags are dead here. Each clear adds one unit of latency and
one micro-op in the static model. This is a semantic check,
not a prediction of processor dependency handling.

Use the R214 Scan and Scan + Flags compilers. In ordinary
64-bit zero-poison CTZ lowering with distinct physical source
and destination, insert a three-byte XOR of the destination
with itself or a three-byte NOP immediately before BSF.
Check each complete natural ELF and repeat the check at all
four placements during level 5. Exactly 447 sites
differ in each, with all remaining bytes identical.

All four builds pass R195 on the six inputs, 6,000 frame
comparisons in total. Run 64 seeds from 757 with R215's
flag_loops.py and eight extended seeds from 839 with
bit_loops.py for each. All 884,736 executions matched Clang.
Use the R214 native setup with 40 trials per placement at
each tested level. Use seed 221 plus 1,000 times the level.
Report paired time ratios on Source with 95% intervals.

| Level | Build | XOR / NOP | XOR / R207 | NOP / R207 |
| --- | --- | ---: | ---: | ---: |
| 9 | Scan | 0.8988 [0.8922, 0.9131] | 0.9804 [0.9651, 1.0006] | 1.0869 [1.0713, 1.1040] |
| 9 | Scan + Flags | 0.9085 [0.9018, 0.9193] | 0.9923 [0.9767, 1.0072] | 1.0886 [1.0711, 1.1060] |
| 5 | Scan | 0.9800 [0.9633, 0.9940] | 1.0087 [0.9953, 1.0291] | 1.0352 [1.0003, 1.0495] |
| 5 | Scan + Flags | 0.9603 [0.9435, 0.9790] | 0.9954 [0.9757, 1.0102] | 1.0399 [1.0147, 1.0570] |
| 3 | Scan | 1.0101 [0.9792, 1.0501] | 1.0267 [0.9909, 1.0665] | 1.0087 [0.9789, 1.0264] |
| 3 | Scan + Flags | 1.0080 [0.9702, 1.0421] | 1.0253 [0.9826, 1.0489] | 0.9958 [0.9793, 1.0248] |
At level 9 the extra zeroing instruction saves 10.1% versus
the equal-length NOP for Scan alone and 9.2% with Flags.
The corresponding gains at level 5 are 2.0% and 4.0%.
Neither comparison resolves an improvement at level 3. The
results support an old destination dependency on this CPU.
They do not isolate a single scan site, since all eligible
sites were changed together.

All six XOR intervals versus R207 include one. Avoid adding
the extra instruction unconditionally, and keep the scan
projection experimental. Future allocation work can test
choosing a destination whose old value is ready with the
source, or using the source itself on its final use.

## R222 Reproduce the original baseline at every placement

R217 uses the saved R137 placement binary with just
`--bitstream` for its R130 side. Its natural output is
checked against the R130 compiler. As a separate check,
extract `tools`, `ports/c/include`, `ports/common` and
`benchmarks/meaning` from commit `836ff6b`. Build
`tools/llvm_object.cpp` with LLVM 23 and the placement
target flags, retaining the same shared meaning library
and covers as the comparison. Replay Source on the exact
R217 bitcode. The natural build and all four layouts match
the recorded R130 objects, including their relocation and
symbol tables. Each object has 641 functions.

For a two-compiler repeat, use the R130 input recipe and
the R132 source payload. Set `old` to the R130 placement
executable and `d` to a fresh working directory. Use a
BMI2-capable x86-64 Linux machine and the same LLVM version
for both builds. Keep the flag ordering shown here.

```sh
make build/llvm-object build/llvm-placement
opts="--loop-spills --chain-blocks --split-guards --delay-reads --simd-regions --vector-blocks --bitstream"
python3 benchmarks/meaning/vector_blocks.py "$d/repeat" "$d/bmi.bc" \
  "$LZ4/lib" "$ZLIB" "$z/lib" --input "$d/source" --seed 1217 --trials 64 \
  --previous "$old" --variant="@previous --bitstream" --variant="$opts" >"$d/paired.log"
python3 benchmarks/meaning/placement_pairs.py "$d/paired.log" 1 0 --by-placement
```

This repeat omits R207. That changes trial order and can
change spacing between functions. To audit the exact three-way
layout use the R217 control objects before removing the timing
directory. From the repository root, set `run` to that directory.
The Python check below reads function offsets in object order.

```sh
PYTHONPATH=benchmarks/meaning python3 - "$old" "$d/bmi.bc" "$run" <<'PY'
from pathlib import Path
import os
import subprocess
import sys
import tempfile
from placement import symbols

old, bc, root = sys.argv[1:]
with tempfile.TemporaryDirectory() as temp:
    actual = Path(temp) / "check.o"
    for offset in ("natural", 0, 16, 32, 48):
        expected = Path(root) / f"run-{offset}-0.o"
        env = os.environ.copy()
        env.pop("FIAT_NATURAL", None)
        data = b""
        if offset == "natural":
            env["FIAT_NATURAL"] = "1"
        else:
            table = symbols(expected)
            data = "".join(f"{pos}\n" for pos, size in table.values()).encode()
        subprocess.run([old, "--bitstream", "tools/llvm_covers.json", bc, actual],
                       env=env, input=data, check=True)
        if actual.read_bytes() != expected.read_bytes():
            raise ValueError(offset)
PY
```

Check the two-way command on Source with two trials as a smoke
test. Then repeat the least certain R217 case, PDF, using the
archived R130 placement compiler and integrated R216 build.
Use the R166 PDF input, seed 222, 96 trials per placement.
Both natural outputs match the R217 references.

| PDF | R216 / R130 | 95% interval |
| --- | ---: | ---: |
| Zstd pooled | 0.8718 | 0.8620 to 0.8840 |
| Zstd +0 | 0.8475 | 0.8226 to 0.8746 |
| Zstd +16 | 0.8594 | 0.8423 to 0.8809 |
| Zstd +32 | 0.9063 | 0.8887 to 0.9313 |
| Zstd +48 | 0.8752 | 0.8498 to 0.8979 |
| LZ4 pooled | 0.9757 | 0.9561 to 0.9998 |
| zlib pooled | 0.9637 | 0.9441 to 0.9804 |

The repeat supports the pooled gain. The +32 median again
misses the 10% threshold. Report both measurements instead of
replacing the first with a more favorable repeat.

## R223 Summarize the native codec comparison

### What to run

Use the R216 option sequence in [the LLVM
guide](../../docs/LLVM.md#select-x86-64-vector-blocks-and-bit-scans).
The comparison uses LLVM 23 linked bitcode on x86-64 Linux
with BMI2 available. The ELF compiler does not need a solver
or a native benchmark during selection. LLVM reads the input
IR. Clang supplies comparison code and test harnesses.

### What changed

R131 attributed 798,692 of 926,477 executed stack operands
in the decoder to spills. The gains accumulated across passes.

* R133 through R145 removed unread private writes, delayed
  reads under alias checks, split guards, expanded bitstream
  selection and laid out loop blocks for fallthrough.
* R148 and R154 coalesced noninterfering spill slots and gave
  loop definitions and address operands higher priority.
* R193 checked scratch availability over short intervals and
  reused the known upper bits of BMI2 word results. R199
  handled tied inline pointer choices without treating them
  like a general call.
* R205 and R207 removed host-dependent IR construction order.
  R216 allowed the existing SIMD selectors and packed copies
  to run with bitstream selection.

Fiat meanings and costs supplied value and operand checks.
The allocator, scheduling heuristics and experiments were
engineered and evaluated on codec workloads. This comparison
cannot establish fully automatic discovery or generalization
to unseen workloads.

### Measurements

Time ratios below one favor Fiat's integrated build. Use the
individual rounds for intervals, inputs and exclusions.

| Experiment | Comparison | Ratio |
| --- | --- | ---: |
| R217 Zstd round trip | R216 / R130 | 0.8436 |
| R217 LZ4 round trip | R216 / R130 | 0.9806 |
| R217 zlib round trip | R216 / R130 | 0.9741 |
| R217 Zstd round trip | R216 / R207 | 0.9925 |
| R217 function bytes | 855,190 / 985,734 | 0.8676 |
| R219 process time | R216 / R130 | 0.9904 |
| R218 Zstd 1.5.7 | R216 / Clang | 1.0801 |
| R218 Zstd 1.6.0 | R216 / Clang | 1.0842 |

R217 compares 38 translation units with BMI2 enabled on linked
bitcode. The six pooled Zstd estimates all improve by over 10%.
PDF at offset 32 is the exception among 24 placement medians.
R222 repeats PDF with an archived baseline. Its pooled ratio
is 0.8718, with offset 32 still above the threshold at 0.9063.
R218 separately enables BMI2 during C compilation and matches
entry addresses across compilers. The two experiments use
different bitcode. Do not divide their ratios to infer a third
comparison. The current build still emits about 39% more
function bytes than Clang.

The baseline x86-64 test without BMI2 in R208 saved 8.9% on
four inputs. R211 saved 6.4% to 8.8% on the two earlier Zstd
versions and over 10% on 1.6.0. Those two rounds used R207.
The correctness results are finite differential checks and
specific solver obligations. They are not a proof of the
whole compiler.

### Remaining work

The R220 phase measurements on Source attribute larger
relative gains to decompression than compression. Level 9
compression at natural layout still takes 1.27 times Clang.
R214 reduced dynamic instructions but slowed the workload.
R221 isolated much of that slowdown with a scan destination
experiment. A profitable follow-up would test choosing an
already available destination at allocation time without
inserting a reset before every scan.

## R224 Measure dependencies on overwritten registers

Run [old_destination.py](old_destination.py) from the repository
root with the Fiat probe built. The native harness requires
x86-64 Linux with BMI1, POPCNT and LZCNT. This experiment uses
no application code.

```sh
PYTHONPATH=tools taskset -c 1 python3 benchmarks/meaning/old_destination.py
PYTHONPATH=tools taskset -c 2 python3 benchmarks/meaning/old_destination.py --trials 160
```

Enumerate x64 meanings with two register operands in the same
32- or 64-bit class. Instantiate the accumulator and count
registers. Leave arithmetic flags dead. For nonzero low 32 bits
of the source, require coverage by the defined paths and prove
that varying the initial destination preserves the path and
result. Reject changes to the source or memory and unsupported
symbolic inputs. This checks the selected register instances.
ADD, XCHG, conditional move and two-source XOR fail this filter.

For each survivor, probe its Fiat encoding and build a loop.
Each step applies three dependent multiplies to the destination
and then overwrites it using the invariant source. Immediately
before the overwrite, insert a three-byte NOP, a self XOR or
a copy of the source. Check equal instruction lengths and the
returned value. Use 16 steps per iteration, 25,000 iterations
per batch. Reverse the shuffled order within each trial pair.
Change the nonzero input between pairs. Exclude the warm-up pair.

On an Intel Xeon Platinum 8573C, median thread CPU nanoseconds
per step for 160 trials on CPU 2 follow. The ratio is the median
of NOP time divided by the slower of the two alternatives in
each trial. The final column counts ratios above 1.5.

| Form | Cost | NOP | Clear | Copy | Ratio | Above 1.5 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| blsi rax, rcx | (1, 1) | 0.915 | 0.895 | 0.909 | 0.951 | 6 |
| blsmsk rax, rcx | (1, 1) | 0.898 | 0.922 | 0.905 | 0.944 | 5 |
| blsr rax, rcx | (1, 1) | 0.907 | 0.903 | 0.899 | 0.952 | 4 |
| bsf rax, rcx | (3, 1) | 3.727 | 1.203 | 1.199 | 2.905 | 156 |
| bsr rax, rcx | (3, 1) | 3.775 | 1.235 | 1.192 | 2.919 | 155 |
| lzcnt rax, rcx | (3, 1) | 1.188 | 1.200 | 1.192 | 0.960 | 6 |
| mov rax, rcx | (0, 1) | 0.902 | 0.898 | 0.908 | 0.935 | 6 |
| popcnt rax, rcx | (3, 1) | 1.228 | 1.203 | 1.214 | 0.946 | 5 |
| tzcnt rax, rcx | (3, 1) | 1.199 | 1.224 | 1.202 | 0.947 | 2 |
| blsi eax, ecx | (1, 1) | 0.910 | 0.900 | 0.891 | 0.954 | 4 |
| blsmsk eax, ecx | (1, 1) | 0.899 | 0.911 | 0.902 | 0.943 | 4 |
| blsr eax, ecx | (1, 1) | 0.898 | 0.905 | 0.903 | 0.944 | 7 |
| lzcnt eax, ecx | (3, 1) | 1.189 | 1.224 | 1.197 | 0.950 | 3 |
| mov eax, ecx | (1, 1) | 0.892 | 0.900 | 0.903 | 0.934 | 7 |
| tzcnt eax, ecx | (3, 1) | 1.217 | 1.189 | 1.200 | 0.965 | 7 |

BSF and BSR stand apart. The initial 80 trials on CPU 1 gave
ratios of 2.820 and 2.897. All other medians stayed below one
in both runs. The multiply chain amplifies a dependency and
does not estimate application speedup. Treat the result as
local to this CPU. No native timing enters compiler selection.

## R225 Establish the matched baseline for the parity run

Use R218's method on the Intel Xeon Platinum 8573C. Freeze the
R223 compiler and its seven options. Compare the same linked
Direct O2 bitcode, including BMI2, on one pinned CPU. Check
stream bytes and function entry addresses before measuring 48
trials at each of four offsets. Start the seeds at 225 and
1,225. The measured values divide Fiat time by Clang time.
The Zstd intervals use the paired bootstrap.

| Zstd release | Functions | Clang bytes | Fiat bytes | Size ratio |
| --- | ---: | ---: | ---: | ---: |
| 1.5.7 | 641 | 614,234 | 855,246 | 1.3924 |
| 1.6.0 | 646 | 616,302 | 857,929 | 1.3921 |

| Release | Input | Zstd Fiat / Clang | LZ4 | zlib |
| --- | --- | ---: | ---: | ---: |
| 1.5.7 | Periodic | 1.0761 [1.0563, 1.0924] | 1.0535 | 0.9769 |
| 1.5.7 | Source | 1.0671 [1.0559, 1.0780] | 1.0964 | 1.0732 |
| 1.5.7 | SQLite | 1.0611 [1.0521, 1.0706] | 1.0921 | 1.0690 |
| 1.5.7 | PDF | 1.0989 [1.0820, 1.1194] | 1.1331 | 1.1394 |
| 1.5.7 | DVI | 1.0692 [1.0624, 1.0753] | 1.1030 | 1.0749 |
| 1.5.7 | Code | 1.1008 [1.0894, 1.1086] | 1.1216 | 1.0796 |
| 1.5.7 | Geometric mean | 1.0788 | 1.0997 | 1.0677 |
| 1.6.0 | Periodic | 1.0878 [1.0577, 1.1108] | 1.0484 | 0.9607 |
| 1.6.0 | Source | 1.0768 [1.0628, 1.0862] | 1.0888 | 1.0682 |
| 1.6.0 | SQLite | 1.0684 [1.0583, 1.0799] | 1.0825 | 1.0640 |
| 1.6.0 | PDF | 1.0820 [1.0685, 1.0985] | 1.1396 | 1.1150 |
| 1.6.0 | DVI | 1.0785 [1.0675, 1.0916] | 1.1209 | 1.0838 |
| 1.6.0 | Code | 1.0944 [1.0708, 1.1173] | 1.1222 | 1.1046 |
| 1.6.0 | Geometric mean | 1.0813 | 1.1000 | 1.0648 |

The two runs put LZ4 about 10% over Clang and Zstd about 8%
over. The zlib means are 6.5% to 6.8% over. R218 measured
5.6% and 6.4% there. An improvement of a percentage point
needs a paired comparison on the same run. LZ4 and zlib use
the same code in both modules, so these are repeat measurements
for those codecs. Count a win over Clang separately for each
codec. Report natural layout as well as the controlled comparison.

## R226 Discover feature gated direct count forms

Run `python3 tools/llvm_count_forms.py` with the C probe and
Z3 Python bindings available. For every two-register rule head
with same-width operands, bind the accumulator and count
registers. Compare its paths with the 32- and 64-bit leading
zero, trailing zero and population counts. Compare the entire
64-bit result, including the upper bits on word forms. The
source's upper bits are arbitrary. Reject other register or
memory writes, traps, missing paths and unresolved inputs.
Arithmetic flags must be dead.

Check the total domain first. On failure, repeat for nonzero
inputs where LLVM permits a poison result at zero. Accept only
UNSAT for the negated equivalence. A separate probe checks
the encoding family over the 16 by 16 physical register matrix.
This verifies byte construction against Fiat. The semantic
proof uses the representative register pair.

| Operation | Width | Form | Domain | Required LLVM feature |
| --- | ---: | --- | --- | --- |
| Leading zero count | 32, 64 | LZCNT | All | +lzcnt |
| Trailing zero count | 32, 64 | TZCNT | All | +bmi |
| Population count | 64 | POPCNT | All | +popcnt |
| Trailing zero count | 64 | BSF | Nonzero | Baseline |

All six matches have cost 3 and one micro-op. Emit only the
five total feature-gated entries. The existing fallback already
handles BSF for defined nonzero inputs. The generated table
has no machine-specific timing measurements. R224 motivates
testing the alternatives even where the static price ties.
The R225 module only requests BMI2 among these extensions.
Measure any broader target against its own control.

## R227 Emit register count forms under explicit feature contracts

Use [llvm_counts_check.py](../../spikes/llvm_counts_check.py)
with the integrated compiler. Its 70 functions vary the operation,
input width, zero policy and per-function feature set. The poison
cases substitute one for a zero operand. Test 4,096 arguments per
function under QEMU x86-64 with CPU max. Both fallback and
`--bitstream` matched all 286,720 Clang results. The fixture
expects 18 static direct counts in the latter mode and none in
the former. Changing the expectation to 19 failed as intended.
The check also passed with an LLVM 18 reader. The LLVM 23
`llvm-object-check` target passed.

For both R225 releases rebuild the linked input with Clang 23
at O2, adding `-mbmi -mlzcnt -mpopcnt` to `-mbmi2`. Emit the
Clang object with further IR passes disabled. Compare R223 and
the extended emitter with the same seven options on this bitcode.
Each new object contains 709 static direct counts. The natural
placement build and regular compiler both reproduced the trial
object byte for byte. For each release, both variants matched
Clang on six inputs times 250 Zstd frames per input using
[codec_levels.py](codec_levels.py). Across both releases this
checks 6,000 candidate frames. The original BMI2 modules and
the R126 and R130 fixtures retained their R223 object bytes.
See [the feature contract](../../docs/LLVM.md). Measure the
new target separately from the R225 series.

## R228 Measure direct counts under matched feature contracts

Use R227's inputs and the R225 payloads on the same machine.
Both compilers receive the same O2 bitcode and seven switches.
For each release, interleave 128 compilations per version using
[compile_pairs.py](compile_pairs.py). Check every output against
the corresponding saved object. Time includes the LLVM reader,
object generation and process start. The reference for these
ratios is the R223 compiler. Measurements on the shared host
include periods of elevated load.

| Release | R223 ms | R227 ms | Paired ratio | R223 bytes | R227 bytes | Changed functions |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| 1.5.7 | 541.7 | 545.8 | 1.0095 [0.9920, 1.0268] | 855,246 | 852,620 | 135 |
| 1.6.0 | 402.7 | 400.5 | 0.9945 [0.9804, 1.0145] | 857,929 | 855,383 | 135 |

For execution use [vector_blocks.py](vector_blocks.py) with the
previous placement compiler, R227 as the current compiler and
48 trials per placement. Start seeds at 228 and 1,228 then
add 2,000 per input. Check all streams and function entry
addresses across the two Fiat variants. The first three ratios
divide R227 time by R223 at offsets 0, 16, 32 and 48. The last
uses natural placement on both R227 and Clang 23. Intervals
are paired bootstrap estimates. A number below one favors R227.

### Zstd 1.5.7

| Input | Zstd | LZ4 | zlib | Zstd vs natural Clang |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9903 [0.9699, 1.0208] | 1.0036 [0.9760, 1.0277] | 1.0022 [0.9704, 1.0335] | 1.0653 [1.0084, 1.0940] |
| Code | 0.9774 [0.9656, 0.9918] | 0.9971 [0.9806, 1.0187] | 1.0005 [0.9833, 1.0242] | 1.0862 [1.0629, 1.1307] |
| PDF | 0.9999 [0.9855, 1.0174] | 1.0187 [0.9879, 1.0414] | 1.0037 [0.9853, 1.0224] | 1.1222 [1.0615, 1.1669] |
| Periodic | 0.9757 [0.9582, 0.9918] | 1.0007 [0.9781, 1.0237] | 0.9872 [0.9723, 1.0029] | 1.0889 [1.0733, 1.1222] |
| DVI | 0.9916 [0.9834, 0.9987] | 0.9953 [0.9815, 1.0190] | 0.9952 [0.9842, 1.0102] | 1.0666 [1.0437, 1.0907] |
| SQLite | 0.9998 [0.9899, 1.0085] | 1.0010 [0.9916, 1.0118] | 0.9969 [0.9861, 1.0071] | 1.0499 [1.0225, 1.0664] |
| Geometric mean | 0.9891 | 1.0027 | 0.9976 | 1.0796 |

### Zstd 1.6.0

| Input | Zstd | LZ4 | zlib | Zstd vs natural Clang |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9953 [0.9875, 1.0044] | 1.0054 [0.9950, 1.0146] | 1.0047 [0.9933, 1.0122] | 1.0803 [1.0475, 1.0862] |
| Code | 0.9861 [0.9748, 0.9999] | 0.9917 [0.9793, 1.0123] | 0.9937 [0.9771, 1.0062] | 1.0827 [1.0598, 1.0977] |
| PDF | 1.0010 [0.9807, 1.0164] | 0.9918 [0.9695, 1.0178] | 1.0053 [0.9939, 1.0217] | 1.0923 [1.0660, 1.1126] |
| Periodic | 1.0243 [0.9890, 1.0749] | 1.0017 [0.9793, 1.0275] | 1.0060 [0.9811, 1.0436] | 1.1786 [1.0813, 1.2899] |
| DVI | 1.0017 [0.9819, 1.0297] | 0.9919 [0.9690, 1.0183] | 0.9770 [0.9512, 1.0079] | 1.0713 [1.0561, 1.0875] |
| SQLite | 0.9996 [0.9914, 1.0110] | 0.9994 [0.9871, 1.0117] | 1.0100 [0.9972, 1.0229] | 1.0765 [1.0593, 1.0992] |
| Geometric mean | 1.0012 | 0.9970 | 0.9994 | 1.0964 |

The smaller code repeats across releases. The Zstd time
improvement does not. It is 1.1% on 1.5.7 and the 1.6.0
mean is within 0.2% of R223. Both compilation intervals
include one. Keep the capability for explicit targets, with
no change to the BMI2 control and no claim of a general
runtime win. The gap to natural Clang remains roughly 8%
to 10% for Zstd on this wider feature set.

## R229 Attribute dynamic work to functions across three codecs

Run [codec_work.py](codec_work.py) on the R225 BMI2 pair for
1.5.7 with the six 256 KiB inputs. The two objects came from
the same bitcode. The driver checks each restored buffer then
compares the compressed lengths and bytes. QEMU user mode
records translation blocks with chaining disabled. Weight
each decoded PC by the number of block entries. Count only
symbols from the objects. This excludes the harness and libc.
Sum the six runs without normalizing by input difficulty.

The table gives executed instructions followed by Fiat minus
Clang differences. RSP counts instructions with a memory
operand based on RSP, including address calculations. Copies
count register to register MOV. Jumps include direct and
indirect jumps and exclude calls. Bytes are instruction lengths
weighted by execution count. They do not measure cache misses.
The streaming implementation reproduced every column of the
original run, which decoded each input separately.

| Function | Clang | Fiat | Extra | RSP | Copies | LEA | Jumps | Bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| lz4 | 19,306,193 | 22,748,493 | 3,442,300 | 1,617,291 | 923,283 | 1,352,330 | 232,367 | 21,140,590 |
| `LZ4_compress_fast_extState` | 15,374,167 | 18,229,513 | 2,855,346 | 1,397,433 | 807,201 | 935,350 | 229,801 | 18,029,792 |
| `LZ4_decompress_safe` | 3,931,966 | 4,518,860 | 586,894 | 219,846 | 116,034 | 416,968 | 2,566 | 3,110,648 |
| `LZ4_compress_default` | 60 | 120 | 60 | 12 | 48 | 12 | 0 | 150 |
| zlib | 272,174,441 | 350,453,055 | 78,278,614 | 36,428,870 | 12,448,774 | 37,496,661 | 1,945,251 | 443,854,263 |
| `longest_match` | 147,181,966 | 192,102,711 | 44,920,745 | 32,227,479 | -713,391 | 20,486,493 | 839,333 | 279,670,444 |
| `deflate_slow` | 64,144,355 | 80,474,673 | 16,330,318 | 573,544 | 6,420,642 | 6,529,893 | -162,685 | 81,217,175 |
| `compress_block` | 21,319,113 | 28,487,054 | 7,167,941 | 1,113,236 | 3,029,393 | 870,858 | 201,406 | 25,181,853 |
| `inflate_fast` | 21,703,306 | 26,174,869 | 4,471,563 | 1,671,682 | 3,033,738 | 1,993,153 | 787,536 | 30,693,489 |
| zstd | 66,793,019 | 79,623,406 | 12,830,387 | 3,437,594 | 2,799,499 | 7,272,385 | 493,045 | 70,197,242 |
| `ZSTD_encodeSequences` | 11,322,203 | 15,056,624 | 3,734,421 | 2,168,259 | 1,084,110 | 1,083,967 | 240,857 | 21,802,791 |
| `HIST_count_parallel_wksp` | 2,331,877 | 5,420,512 | 3,088,635 | 347,934 | 394,502 | 1,508,530 | 53,874 | 10,085,973 |
| `ZSTD_compressBlock_doubleFast` | 30,227,100 | 32,121,474 | 1,894,374 | 1,599,962 | -774,331 | 1,939,161 | 80,090 | 20,434,645 |
| `ZSTD_decompressSequences` | 17,269,816 | 18,461,850 | 1,192,034 | -1,271,540 | 969,062 | 1,788,571 | 171,847 | 5,531,805 |

LZ4 compression accounts for 83% of the instruction difference
in LZ4. The zlib match search accounts for 57% of its difference.
Zstd sequence encoding and the parallel histogram together
account for 53% of the Zstd difference. These fractions describe
dynamic work. They do not predict the speedup from deleting an
instruction. For example, the decompressor executes fewer RSP
operands than Clang while executing more total instructions.

## R230 Repeat memory updates on the current compiler

Use the R225 BMI2 module for 1.5.7. Rebuild the R151 and R189
experiments on R227. The control reproduces R223 byte for byte.
Match an ordinary load, a supported unary operation expressed
with a constant, then a store at the same pointer. Require
adjacent instructions, single-use intermediates, 32 or 64 bit
values and address space zero. Apply only in loops. Use the
[R151 checks](memory_updates.py) and the existing unary table.
For Index, let the fused update consume a two-use GEP with a
folded index. Both treatments select 69 updates. The ordinary
version changes 18 function bodies for 854,695 bytes, Index
changes 17 for 854,539 bytes, against 855,246 in the control.

Compare each of the three objects on 1,500 Zstd frames. All
matched Clang and the stream checks passed at every placement.
Use 48 trials per placement. Seeds begin at 231 and advance
by 2,000. The first three columns divide each treatment by
the control at matched addresses. The last compares Zstd
with naturally placed Clang. Use the R228 paired intervals.

### Update

| Input | Zstd | LZ4 | zlib | Zstd vs natural Clang |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9944 [0.9836, 1.0056] | 1.0016 [0.9860, 1.0207] | 1.0088 [0.9852, 1.0351] | 1.0357 [1.0110, 1.0559] |
| Code | 0.9997 [0.9820, 1.0132] | 0.9979 [0.9771, 1.0150] | 1.0119 [0.9822, 1.0291] | 1.0874 [1.0728, 1.1107] |
| PDF | 1.0205 [0.9844, 1.0445] | 1.0036 [0.9707, 1.0395] | 0.9827 [0.9508, 1.0105] | 1.0746 [1.0012, 1.1390] |
| Periodic | 1.0123 [0.9785, 1.0526] | 1.0042 [0.9658, 1.0453] | 0.9938 [0.9685, 1.0266] | 1.0658 [1.0294, 1.1782] |
| DVI | 1.0024 [0.9936, 1.0155] | 0.9963 [0.9851, 1.0142] | 1.0035 [0.9846, 1.0213] | 1.0785 [1.0574, 1.0914] |
| SQLite | 1.0016 [0.9920, 1.0143] | 1.0006 [0.9890, 1.0137] | 0.9941 [0.9800, 1.0078] | 1.0857 [1.0630, 1.0934] |
| Geometric mean | 1.0051 | 1.0007 | 0.9991 | 1.0711 |

### Index

| Input | Zstd | LZ4 | zlib | Zstd vs natural Clang |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9972 [0.9789, 1.0131] | 1.0030 [0.9787, 1.0252] | 1.0160 [0.9905, 1.0355] | 1.0741 [1.0509, 1.0932] |
| Code | 0.9893 [0.9709, 1.0101] | 0.9939 [0.9682, 1.0136] | 1.0033 [0.9827, 1.0247] | 1.0920 [1.0794, 1.1303] |
| PDF | 0.9681 [0.9370, 0.9929] | 0.9890 [0.9593, 1.0102] | 0.9779 [0.9458, 1.0159] | 0.9923 [0.9515, 1.0285] |
| Periodic | 1.0331 [0.9951, 1.0659] | 1.0001 [0.9740, 1.0208] | 1.0142 [0.9927, 1.0358] | 1.1333 [1.0920, 1.1803] |
| DVI | 0.9940 [0.9811, 1.0045] | 1.0172 [0.9991, 1.0277] | 0.9906 [0.9707, 1.0074] | 1.0655 [1.0500, 1.0887] |
| SQLite | 0.9873 [0.9792, 1.0013] | 1.0017 [0.9877, 1.0137] | 1.0004 [0.9797, 1.0117] | 1.0654 [1.0499, 1.0913] |
| Geometric mean | 0.9946 | 1.0008 | 1.0003 | 1.0696 |

On PDF the 3.2% Zstd improvement with Index repeats the
direction of R197. Its natural ratio of 0.9923 has an interval
crossing one. Across all six inputs the Zstd gain is 0.54%.
Both other codec means are within 0.1% of the control.

## R231 Carry partial computations across unchanged recurrence arms

Look for a loop header phi with two inputs. Require a unique
preheader and a latch phi that forwards the header value on
every incoming edge except one. Look for a 32 to 64 bit
extension feeding a byte GEP on top of another byte GEP with
an invariant base. Require ordinary branches and scalar
addresses with a 64 bit index. The search uses the IR alone.
It finds one opportunity in the 1.5.7 BMI2 module, in
`longest_match`.

Compute a view on entry and on the changing edge. On each
unchanged arm, pass the prior view through the latch. This
preserves the relation by induction over the backedge. Added
address arithmetic uses plain GEP without no-wrap promises.
No memory read moves. These are experimental rewrites without
a whole-loop SMT proof.

* Extend carries the extended integer alongside its narrow source.
* Base carries the invariant base plus the extended offset.
  The varying index remains local.
* Replace carries only the extended value and reconstructs
  the original integers with truncations.
* Split starts with Base and gives the header load a private
  address to allow a single indexed comparison.

Use the R230 control, placement protocol and six inputs with
seeds starting at 232. Verify all three codec streams and
buffers before timing. Time only zlib, three round trips per
batch, reusing the same linked executables for all inputs.
Use 48 trials per placement. Each variant also passed the
1,500 Zstd frame checks, which test collateral changes and
do not exercise the zlib rewrite. The control has 855,246
function bytes. Replace has the same total and the other
three variants add 64 bytes each. Matched ratios compare
against Control. Natural ratios compare against Clang.

### Matched entry addresses

| Input | Extend | Base | Replace | Split |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9821 [0.9719, 0.9928] | 1.0015 [0.9850, 1.0159] | 0.9816 [0.9727, 0.9968] | 1.0034 [0.9925, 1.0127] |
| Code | 1.0007 [0.9857, 1.0120] | 1.0220 [1.0084, 1.0342] | 1.0019 [0.9864, 1.0126] | 0.9981 [0.9826, 1.0137] |
| PDF | 1.0088 [0.9910, 1.0203] | 0.9938 [0.9776, 1.0046] | 1.0058 [0.9864, 1.0264] | 1.0044 [0.9875, 1.0195] |
| Periodic | 1.0323 [1.0106, 1.0497] | 1.0241 [1.0061, 1.0444] | 1.0187 [0.9983, 1.0294] | 1.0115 [0.9974, 1.0316] |
| DVI | 0.9821 [0.9714, 0.9969] | 1.0049 [0.9901, 1.0180] | 0.9879 [0.9753, 1.0080] | 0.9940 [0.9847, 1.0048] |
| SQLite | 0.9926 [0.9821, 1.0075] | 1.0089 [0.9967, 1.0244] | 0.9832 [0.9761, 0.9980] | 1.0017 [0.9907, 1.0108] |
| Geometric mean | 0.9996 | 1.0091 | 0.9964 | 1.0022 |

### Natural placement against Clang

| Input | Control | Extend | Base | Replace | Split |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0554 [1.0237, 1.0921] | 1.0451 [1.0008, 1.0674] | 1.0432 [1.0206, 1.0619] | 1.0291 [1.0008, 1.0675] | 1.0281 [1.0092, 1.0620] |
| Code | 1.0814 [1.0533, 1.1114] | 1.0488 [1.0340, 1.0756] | 1.0546 [1.0397, 1.0951] | 1.0870 [1.0528, 1.1292] | 1.0555 [1.0288, 1.0670] |
| PDF | 1.1132 [1.0794, 1.1632] | 1.1208 [1.0936, 1.1608] | 1.1154 [1.0745, 1.1566] | 1.1131 [1.0840, 1.1622] | 1.1180 [1.0779, 1.1769] |
| Periodic | 0.9680 [0.9409, 0.9820] | 1.0166 [0.9836, 1.0457] | 0.9957 [0.9648, 1.0243] | 1.0061 [0.9802, 1.0466] | 1.0108 [0.9844, 1.0433] |
| DVI | 1.0316 [1.0157, 1.0765] | 1.0378 [1.0066, 1.0658] | 1.0558 [1.0228, 1.0807] | 1.0653 [1.0376, 1.0736] | 1.0367 [1.0170, 1.0637] |
| SQLite | 1.0201 [0.9966, 1.0440] | 0.9920 [0.9667, 1.0357] | 1.0228 [0.9927, 1.0446] | 1.0379 [1.0230, 1.0602] | 1.0410 [1.0074, 1.0774] |
| Geometric mean | 1.0439 | 1.0428 | 1.0473 | 1.0558 | 1.0478 |

Extend removes MOVSXD in the hot probe. Replace trades it
for a word copy. Base removes a serial address dependency
but retains a transfer from XMM and an address calculation
used only on a less common successor. Split still computes
that address as well as the one used by the comparison.
The largest improvement in the matched means is 0.36% for
Replace. At natural placement that same variant loses to
Control on the geometric mean.

## R232 Check free scratch registers in the final code

For each R229 Fiat binary add the six PC counts for each
function. Decode complete functions with Capstone. Use direct
branches, fallthroughs and returns to construct instruction
predecessors. For a backward edge, walk predecessors from
the source to the header, stopping at the header. Union the
closures of backedges to the same header. Reject a closure
containing the first instruction, one with over 200 instructions
or a header without exactly one external predecessor. A closure
can include a side path laid out after the backward branch.

Consider headers reached at least 1,000 times. Reject calls,
indirect jumps, RSP writes and stack operands with unknown
access or a variable index. Collect implicit and explicit
register accesses, ignoring padding NOPs. Treat partial GPRs
as their full register. Look for one of the three SysV scratch
registers reserved by the emitter. Count 4 and 8 byte RSP reads
with no overlapping direct RSP writes in the closure. Also count
MOVABS immediate definitions. Filter out loops with neither.
This is a screening test. It does not rule out indirect stack
writes or a register being live through the loop.

| Loop in | Offset | Instructions | Scratch absent | Header visits | External predecessor executions | Most frequent opportunity |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| LZ4_compress_fast_extState | 2256 | 27 | RAX | 336,515 | 56,300 | 666,670 reads at RSP + 56 |
| inflate_table | 2336 | 11 | RAX, RSI | 22,797 | 8,480 | 22,797 reads at RSP + 48 |
| HIST_count_parallel_wksp | 224 | 114 | RAX, RSI | 45,065 | 43 | 180,260 reads at RSP |
| FSE_buildCTable_wksp | 432 | 26 | RAX, RDI, RSI | 6,592 | 46 | 13,184 reads at RSP + 24 |

One LZ4 loop, one zlib loop and seven Zstd loops survived.
These are the largest by codec. The LZ4 loop also materializes
a constant 336,515 times. Its pointer and pointer to integer
view occupy the same stack slot. A register could replace
both a folded subtraction operand and a base reload, or cache
the constant. Those alternatives compete for RAX. Compare
them separately. The existing memory update experiment may
already remove the histogram opportunity.

## R233 Delay residual addresses in loop-carried views

Use the same module, control, verification and isolated zlib
timing as R231. Start the seed sequence at 234. Base is R231
Base. Outer gives the first header load a private GEP and delays
the remaining use of the outer GEP. Inner moves the original
inner GEP. Both applies the two changes together. The movement
test requires a non-phi use in the loop that dominates every
other remaining use and caps fanout below 16. The operands
remain available at the new instruction. No memory operation
moves.

The control's first probe reloads a base from RSP, computes
an address, sign extends the evolving state, adds it to that
address and compares a byte. Both emits one indexed memory
comparison. It uses the carried base and the varying index.
The next comparison folds displacement minus one. The original
base is only reloaded if both comparisons succeed. The control
takes 718 bytes for this function and Both takes 782.

### Matched entry addresses

| Input | Base | Outer | Inner | Both |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9942 [0.9814, 1.0086] | 0.9785 [0.9700, 0.9894] | 0.9844 [0.9723, 0.9973] | 0.9761 [0.9543, 0.9922] |
| Code | 1.0187 [1.0029, 1.0286] | 0.9831 [0.9717, 0.9960] | 0.9988 [0.9798, 1.0126] | 0.9771 [0.9605, 0.9923] |
| PDF | 1.0071 [0.9883, 1.0265] | 0.9982 [0.9871, 1.0090] | 1.0052 [0.9795, 1.0249] | 1.0079 [0.9926, 1.0213] |
| Periodic | 1.0415 [1.0179, 1.0592] | 1.0157 [0.9992, 1.0341] | 1.0098 [0.9933, 1.0327] | 1.0123 [0.9869, 1.0407] |
| DVI | 0.9998 [0.9872, 1.0154] | 0.9789 [0.9672, 0.9925] | 0.9819 [0.9671, 0.9903] | 0.9747 [0.9612, 0.9911] |
| SQLite | 1.0036 [0.9862, 1.0173] | 0.9800 [0.9721, 0.9921] | 0.9768 [0.9666, 0.9876] | 0.9736 [0.9646, 0.9841] |
| Geometric mean | 1.0107 | 0.9890 | 0.9928 | 0.9868 |

### Natural placement against Clang

| Input | Control | Base | Outer | Inner | Both |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0478 [1.0252, 1.0706] | 1.0513 [1.0242, 1.0740] | 1.0260 [1.0052, 1.0455] | 1.0221 [0.9876, 1.0519] | 1.0371 [0.9910, 1.0661] |
| Code | 1.0505 [1.0321, 1.0817] | 1.0733 [1.0348, 1.1013] | 1.0489 [1.0093, 1.0736] | 1.0631 [1.0288, 1.1105] | 1.0325 [0.9978, 1.0678] |
| PDF | 1.1120 [1.0622, 1.1713] | 1.1057 [1.0690, 1.1316] | 1.1255 [1.0837, 1.1589] | 1.0993 [1.0902, 1.1353] | 1.1073 [1.0832, 1.1796] |
| Periodic | 0.9756 [0.9307, 0.9945] | 0.9937 [0.9493, 1.0221] | 1.0083 [0.9639, 1.0287] | 0.9697 [0.9328, 1.0023] | 0.9657 [0.9159, 0.9856] |
| DVI | 1.0529 [1.0344, 1.0724] | 1.0469 [1.0096, 1.0676] | 1.0387 [1.0253, 1.0706] | 1.0405 [1.0182, 1.0584] | 1.0231 [1.0121, 1.0448] |
| SQLite | 1.0329 [1.0171, 1.0525] | 1.0363 [1.0178, 1.0531] | 1.0240 [0.9919, 1.0425] | 1.0282 [1.0009, 1.0466] | 1.0112 [0.9944, 1.0348] |
| Geometric mean | 1.0445 | 1.0506 | 1.0446 | 1.0364 | 1.0286 |

With [codec_work.py](codec_work.py), compare Both directly to
Control on the six zlib inputs. The runs agree on the streams.
Executed instructions fall from 350,453,055 to 322,731,576
(7.9%). RSP operands fall by 5,840,503 and LEAs by 15,865,844.
Register copies rise by 564,330 and the jump count is unchanged.
The instruction bytes executed fall by 95,318,510.

Both takes 1.32% less time on the matched geometric mean.
The corresponding natural ratios against Clang are 1.0445
for Control and 1.0286 for Both. The intervals for Source,
DVI and SQLite favor Both at matched addresses. Periodic's
point estimate moves the other way. Repeat the combined result
before treating it as an integrated gain.

## R234 Compare pointer and constant residency in RAX

Apply the R232 observation to allocation. In an innermost
loop of up to eight blocks with an ordinary preheader,
screen for a free result register with the existing scalar
loop predicate. Exclude competing reservations, assigned
RAX definitions, FP functions and wide page probes. Load a
candidate once on entry after the parallel copy. Leave the
original spill slot valid for exits.

Constant caches a multiplier that does not fit a signed
32-bit immediate. Base caches an invariant address from a
stack home. It also lets a bit-identical alias read the
cached value in arithmetic. In the LZ4 loop this turns a
stack subtraction into a register subtraction and removes
the reload for the indexed read. PreferBase and PreferConstant
use the indicated tie break where both are possible.

| Policy | Static fills | Function bytes | Changed bodies |
| --- | ---: | ---: | ---: |
| Control | 0 | 855,246 | 0 |
| Constant | 19 | 854,967 | 10 |
| Base | 14 | 855,182 | 7 |
| PreferBase | 27 | 854,967 | 11 |
| PreferConstant | 27 | 854,967 | 12 |

Repeat R231's isolated procedure on LZ4, 64 round trips per
batch and 48 trials per placement. Seeds start at 235. Use
R225's 1.5.7 module and all six inputs. The three codec
stream checks and 7,500 Zstd frame comparisons passed. No
general proof of the new scratch reservation is claimed.

### Matched entry addresses

| Input | Constant | Base | PreferBase | PreferConstant |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0022 [0.9890, 1.0147] | 1.0084 [0.9903, 1.0253] | 0.9964 [0.9793, 1.0214] | 1.0019 [0.9910, 1.0139] |
| Code | 0.9893 [0.9725, 1.0121] | 0.9926 [0.9788, 1.0112] | 0.9934 [0.9808, 1.0214] | 0.9996 [0.9793, 1.0189] |
| PDF | 0.9843 [0.9532, 1.0185] | 1.0102 [0.9760, 1.0477] | 0.9968 [0.9623, 1.0294] | 0.9702 [0.9452, 0.9970] |
| Periodic | 1.0013 [0.9862, 1.0275] | 1.0151 [0.9856, 1.0394] | 1.0109 [0.9837, 1.0318] | 1.0046 [0.9857, 1.0291] |
| DVI | 1.0085 [0.9933, 1.0266] | 1.0064 [0.9919, 1.0187] | 1.0126 [0.9989, 1.0291] | 1.0059 [0.9907, 1.0205] |
| SQLite | 0.9999 [0.9887, 1.0126] | 1.0019 [0.9886, 1.0141] | 1.0058 [0.9934, 1.0204] | 0.9986 [0.9876, 1.0146] |
| Geometric mean | 0.9975 | 1.0057 | 1.0026 | 0.9967 |

### Natural placement against Clang

| Input | Control | Constant | Base | PreferBase | PreferConstant |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.1089 [1.0940, 1.1374] | 1.1009 [1.0804, 1.1247] | 1.1078 [1.0935, 1.1524] | 1.0953 [1.0715, 1.1326] | 1.1010 [1.0685, 1.1186] |
| Code | 1.1515 [1.0834, 1.1847] | 1.1188 [1.1056, 1.1393] | 1.1486 [1.0872, 1.1661] | 1.1174 [1.0903, 1.1673] | 1.1500 [1.1195, 1.1878] |
| PDF | 1.0120 [0.9568, 1.0635] | 0.9647 [0.9356, 1.0424] | 1.0507 [0.9784, 1.1042] | 1.0287 [0.9872, 1.0851] | 1.1234 [1.0549, 1.2060] |
| Periodic | 1.0486 [1.0073, 1.1033] | 1.0633 [1.0147, 1.1039] | 1.0636 [1.0256, 1.1234] | 1.0728 [1.0241, 1.1245] | 1.0525 [0.9688, 1.1105] |
| DVI | 1.1321 [1.0966, 1.1560] | 1.1117 [1.0752, 1.1387] | 1.1053 [1.0811, 1.1563] | 1.1056 [1.0760, 1.1230] | 1.0720 [1.0493, 1.1007] |
| SQLite | 1.0826 [1.0626, 1.0976] | 1.1073 [1.0749, 1.1280] | 1.0935 [1.0692, 1.1111] | 1.0839 [1.0455, 1.1187] | 1.0793 [1.0640, 1.1124] |
| Geometric mean | 1.0882 | 1.0764 | 1.0945 | 1.0836 | 1.0959 |

Repeat the R229 LZ4 traces against Control. Constant removes
337,952 executed instructions and 3,373,772 executed bytes.
Base removes 331,592 instructions and 610,370 RSP operands.
The two take 0.9975 and 1.0057 times Control respectively
at matched addresses. PreferConstant gives the smallest
matched mean, but at natural addresses its ratio to Clang
exceeds Control's. None closes a meaningful part of the gap.

## R235 Place conditional loop paths as a unit

Find innermost loops with a preheader and three blocks.
The header branches to the latch or to a private side block.
The side block and latch both have conditional terminators
and the side block has a path to the latch. Disallow phis in
the side and latch blocks. Keep the original CFG, allocation
and edge copies. Place each group contiguously at the first
of its original positions. This finds 14 groups in the R225
1.5.7 module. All happen to be in LZ4. Six function bodies
change in each variant.

| Policy | Block sequence | Aligned block | Function bytes |
| --- | --- | --- | ---: |
| Control | Existing chain order | Header | 855,246 |
| Header | Header, side, latch | Header | 855,246 |
| Latch | Latch, header, side | Header | 855,246 |
| AlignLatch | Latch, header, side | Latch | 855,182 |
| Side | Side, latch, header | Side | 855,246 |

Use R234's LZ4 protocol with seeds starting at 236. All stream
checks and 7,500 Zstd frame checks passed. Ratios use the
R231 conventions.

### Matched entry addresses

| Input | Header | Latch | AlignLatch | Side |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0050 [0.9864, 1.0168] | 0.9909 [0.9790, 1.0068] | 1.0075 [0.9958, 1.0222] | 0.9943 [0.9833, 1.0063] |
| Code | 0.9771 [0.9548, 0.9978] | 0.9959 [0.9797, 1.0065] | 0.9785 [0.9612, 0.9962] | 0.9767 [0.9566, 0.9940] |
| PDF | 0.9143 [0.8884, 0.9406] | 0.9888 [0.9623, 1.0144] | 0.9746 [0.9506, 1.0034] | 0.9132 [0.8968, 0.9312] |
| Periodic | 1.0237 [1.0060, 1.0426] | 1.0041 [0.9741, 1.0231] | 0.9965 [0.9764, 1.0140] | 1.0225 [1.0039, 1.0449] |
| DVI | 0.9804 [0.9703, 0.9931] | 0.9939 [0.9790, 1.0103] | 1.0055 [0.9897, 1.0199] | 0.9920 [0.9784, 1.0019] |
| SQLite | 0.9947 [0.9798, 1.0097] | 1.0075 [0.9942, 1.0263] | 0.9988 [0.9854, 1.0124] | 0.9931 [0.9788, 1.0021] |
| Geometric mean | 0.9819 | 0.9968 | 0.9935 | 0.9814 |

### Natural placement against Clang

| Input | Control | Header | Latch | AlignLatch | Side |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.1286 [1.0915, 1.1498] | 1.1005 [1.0869, 1.1173] | 1.1049 [1.0754, 1.1200] | 1.0995 [1.0917, 1.1301] | 1.1002 [1.0861, 1.1496] |
| Code | 1.1389 [1.0944, 1.1796] | 1.1194 [1.0901, 1.1616] | 1.0925 [1.0739, 1.1261] | 1.1235 [1.1003, 1.1635] | 1.0889 [1.0527, 1.1425] |
| PDF | 1.0114 [0.9450, 1.0533] | 0.9942 [0.9344, 1.0459] | 1.0439 [0.9973, 1.1504] | 1.0221 [0.9645, 1.0844] | 0.9700 [0.9266, 1.0172] |
| Periodic | 1.0644 [1.0193, 1.1040] | 1.0557 [1.0171, 1.1581] | 1.0706 [0.9993, 1.1069] | 1.0704 [1.0181, 1.0828] | 1.0690 [1.0316, 1.0816] |
| DVI | 1.0958 [1.0753, 1.1454] | 1.1085 [1.0812, 1.1419] | 1.0963 [1.0766, 1.1172] | 1.1296 [1.0976, 1.1422] | 1.0905 [1.0743, 1.1192] |
| SQLite | 1.0983 [1.0804, 1.1144] | 1.0790 [1.0572, 1.0999] | 1.0684 [1.0465, 1.1030] | 1.0962 [1.0707, 1.1119] | 1.0735 [1.0336, 1.0914] |
| Geometric mean | 1.0887 | 1.0754 | 1.0792 | 1.0896 | 1.0644 |

In the frequent LZ4 probe the old order branches to the
side block, back to the latch and then to the header. Header
falls through the first two decisions on that path. It has
exactly the same aggregate instruction count, bytes executed
and jumps as Control on the six R229 LZ4 traces. AlignLatch
removes 223,915 dynamic jumps but saves just 0.65% in time.
Side adds 106,240 jumps yet has the lowest mean time. Both
Header and Side save over 8% on PDF and cost over 2% on
Periodic. This does not support selecting solely by predicted
branch count.

## R236 Move padding off backedges and repeat branch shortening

In the R225 BMI2 1.5.7 module, 446 headers follow a block in
the same loop with an edge to the header. Their padding can
execute on the backedge. Walk backwards from each such header
while the preceding noncold block in the same loop has a
direct edge to its successor. Trace aligns the earliest block
on this path instead. Skip drops alignment at those headers.

Short repeats branch compaction up to four additional times,
stopping on no change. Leave short branches short and remap
their positions as the code shrinks. Remap all targets, layout
sites, switch entries and relocations after each round. The
later layout pass can only remove bytes. Check final signed
byte displacements when applying fixups.

| Policy | Additional short branches | Function bytes | Changed bodies |
| --- | ---: | ---: | ---: |
| Control | 0 | 855,246 | 0 |
| Short | 276 | 854,417 | 151 |
| Trace | 0 | 855,257 | 195 |
| Trace + Short | 293 | 854,309 | 248 |
| Skip + Short | 309 | 850,851 | 248 |

Use R230's procedure with 40 trials per placement and seeds
starting at 237. All streams matched, including the 7,500
Zstd frame checks. Build times summarize the median of
eight timed compilations per executable per input. They
are descriptive, without a separate confidence interval.
Matched execution ratios use the R230 control and paired
intervals. The natural column compares to Clang 23.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Short | 380.2 | 1.0051 | 1.0086 | 0.9997 | 1.0686 |
| Trace | 374.6 | 0.9978 | 0.9991 | 0.9938 | 1.0878 |
| Trace + Short | 375.9 | 0.9968 | 1.0005 | 0.9900 | 1.0728 |
| Skip + Short | 376.0 | 0.9982 | 1.0034 | 0.9988 | 1.0684 |

The median of the six control build medians was 378.9 ms.

### Zstd

| Input | Short | Trace | Trace + Short | Skip + Short |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9895 [0.9792, 1.0017] | 0.9979 [0.9827, 1.0095] | 0.9892 [0.9781, 1.0008] | 0.9906 [0.9777, 1.0047] |
| Code | 0.9972 [0.9889, 1.0064] | 1.0025 [0.9926, 1.0114] | 0.9989 [0.9902, 1.0094] | 0.9954 [0.9866, 1.0034] |
| PDF | 1.0085 [0.9755, 1.0384] | 0.9997 [0.9752, 1.0239] | 1.0120 [0.9928, 1.0395] | 1.0092 [0.9816, 1.0295] |
| Periodic | 1.0211 [0.9940, 1.0351] | 1.0043 [0.9835, 1.0207] | 0.9821 [0.9662, 1.0004] | 0.9953 [0.9713, 1.0175] |
| DVI | 1.0127 [0.9997, 1.0240] | 0.9919 [0.9819, 1.0007] | 1.0027 [0.9921, 1.0111] | 0.9983 [0.9850, 1.0136] |
| SQLite | 1.0019 [0.9897, 1.0137] | 0.9907 [0.9804, 1.0062] | 0.9961 [0.9870, 1.0079] | 1.0008 [0.9874, 1.0111] |

### LZ4

| Input | Short | Trace | Trace + Short | Skip + Short |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0026 [0.9895, 1.0159] | 1.0029 [0.9899, 1.0166] | 1.0086 [0.9899, 1.0195] | 1.0150 [1.0017, 1.0238] |
| Code | 1.0053 [0.9871, 1.0229] | 1.0060 [0.9884, 1.0240] | 1.0021 [0.9797, 1.0154] | 0.9921 [0.9785, 1.0190] |
| PDF | 1.0241 [0.9917, 1.0565] | 0.9940 [0.9714, 1.0134] | 0.9892 [0.9604, 1.0152] | 1.0084 [0.9901, 1.0392] |
| Periodic | 1.0181 [1.0005, 1.0348] | 1.0062 [0.9915, 1.0344] | 1.0079 [0.9875, 1.0270] | 1.0053 [0.9777, 1.0287] |
| DVI | 1.0037 [0.9903, 1.0188] | 0.9923 [0.9824, 1.0045] | 0.9981 [0.9867, 1.0160] | 0.9948 [0.9862, 1.0083] |
| SQLite | 0.9983 [0.9905, 1.0168] | 0.9931 [0.9846, 1.0062] | 0.9969 [0.9844, 1.0092] | 1.0052 [0.9901, 1.0190] |

### zlib

| Input | Short | Trace | Trace + Short | Skip + Short |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9945 [0.9822, 1.0115] | 0.9953 [0.9771, 1.0095] | 0.9901 [0.9717, 1.0113] | 1.0056 [0.9969, 1.0219] |
| Code | 1.0062 [0.9895, 1.0231] | 1.0015 [0.9894, 1.0299] | 0.9827 [0.9698, 1.0035] | 1.0072 [0.9897, 1.0186] |
| PDF | 0.9941 [0.9770, 1.0199] | 0.9929 [0.9709, 1.0175] | 0.9835 [0.9693, 1.0021] | 0.9886 [0.9718, 1.0193] |
| Periodic | 0.9922 [0.9702, 1.0138] | 1.0041 [0.9874, 1.0230] | 1.0185 [0.9879, 1.0370] | 1.0001 [0.9855, 1.0156] |
| DVI | 1.0130 [1.0009, 1.0273] | 0.9887 [0.9773, 1.0020] | 0.9855 [0.9753, 1.0014] | 0.9981 [0.9858, 1.0169] |
| SQLite | 0.9987 [0.9825, 1.0129] | 0.9809 [0.9679, 0.9911] | 0.9801 [0.9673, 0.9993] | 0.9930 [0.9777, 1.0060] |

Trace + Short has the best zlib point estimate and saves
937 bytes. Skip + Short saves 4,395 bytes, or 0.51%, with
execution means within 0.4% of the control. Short alone
does not help the matched means for LZ4 or Zstd. Leave
the compiler unchanged. Moving padding is worth revisiting
in combination with R233 because it changes the executed
backedge in the same loop.

## R237 Project word operations through register boundaries

Run [the solver search](word_views.py) with `PYTHONPATH=tools`.
Start from total LLVM binary meanings with a matching x64
register operation. For each operation prove that masking
both inputs leaves the low word of the result unchanged.
Then search every two-register word meaning with arbitrary
upper input bits. Require a full 64-bit output equal to
the zero-extended low word and a static price no higher than
the wide form. Accept only solver proofs. This finds ADD,
SUB, AND, OR and XOR, each priced at one cycle and one
micro-op. The proof covers the register forms. Other
encodings used by the compiler require separate checks.

* Producer selects a word result for a 64-bit operation
  followed immediately by its sole user, an i32 truncation.
  Exclude literal operands. Share the resulting register.
* Consumer shares a truncation with its source if every
  consumer reads only the low word. Require a local use list
  shorter than eight and exclude folded users and bit calls.
* Both gives Producer priority. Extra also permits multiply
  for a separate experimental comparison outside the proved set.

| Policy | Projected results | Shared inputs | Function bytes | Changed bodies |
| --- | ---: | ---: | ---: | ---: |
| Control | 0 | 0 | 855,246 | 0 |
| Producer | 502 | 0 | 854,832 | 143 |
| Consumer | 0 | 472 | 854,450 | 138 |
| Both | 502 | 308 | 854,284 | 173 |
| Extra | 504 | 351 | 854,263 | 178 |

Repeat the R236 protocol with seeds starting at 238.
Each candidate and the control passed the 1,500 Zstd frame
checks. Additionally run [bit_loops.py](bit_loops.py) with
`--extended --optimize O2 --seed 12288 --trials 160` and
R225's switches. Producer, Both and Extra each matched
Clang on 491,520 executions with full output buffers.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Producer | 364.9 | 1.0024 | 0.9918 | 0.9963 | 1.0866 |
| Consumer | 368.9 | 0.9931 | 0.9980 | 1.0015 | 1.0808 |
| Both | 360.2 | 0.9968 | 0.9969 | 0.9937 | 1.0773 |
| Extra | 362.1 | 0.9984 | 0.9957 | 0.9966 | 1.0746 |

The median of the six control build medians was 373.6 ms.

### Zstd

| Input | Producer | Consumer | Both | Extra |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0087 [0.9996, 1.0253] | 0.9946 [0.9823, 1.0106] | 0.9983 [0.9869, 1.0075] | 1.0086 [0.9929, 1.0235] |
| Code | 1.0094 [1.0021, 1.0199] | 0.9967 [0.9880, 1.0039] | 1.0053 [0.9965, 1.0131] | 1.0036 [0.9947, 1.0108] |
| PDF | 1.0062 [0.9902, 1.0222] | 0.9936 [0.9764, 1.0176] | 0.9962 [0.9799, 1.0125] | 0.9962 [0.9819, 1.0094] |
| Periodic | 0.9968 [0.9723, 1.0133] | 0.9946 [0.9745, 1.0121] | 0.9853 [0.9689, 0.9993] | 0.9909 [0.9666, 1.0023] |
| DVI | 1.0007 [0.9909, 1.0131] | 0.9956 [0.9863, 1.0062] | 1.0078 [0.9968, 1.0170] | 0.9989 [0.9882, 1.0120] |
| SQLite | 0.9926 [0.9836, 1.0040] | 0.9836 [0.9738, 0.9995] | 0.9878 [0.9759, 0.9989] | 0.9924 [0.9839, 0.9995] |

### LZ4

| Input | Producer | Consumer | Both | Extra |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0039 [0.9899, 1.0208] | 1.0019 [0.9854, 1.0215] | 0.9981 [0.9871, 1.0141] | 1.0065 [0.9836, 1.0203] |
| Code | 1.0009 [0.9866, 1.0139] | 0.9998 [0.9881, 1.0120] | 1.0027 [0.9935, 1.0173] | 0.9963 [0.9851, 1.0106] |
| PDF | 0.9741 [0.9544, 0.9933] | 0.9945 [0.9728, 1.0119] | 0.9918 [0.9633, 1.0173] | 0.9785 [0.9594, 1.0053] |
| Periodic | 0.9851 [0.9666, 0.9969] | 0.9927 [0.9808, 1.0125] | 0.9896 [0.9675, 1.0088] | 1.0007 [0.9812, 1.0166] |
| DVI | 0.9898 [0.9707, 1.0045] | 1.0016 [0.9900, 1.0147] | 0.9924 [0.9763, 1.0061] | 1.0017 [0.9887, 1.0188] |
| SQLite | 0.9976 [0.9896, 1.0062] | 0.9974 [0.9858, 1.0062] | 1.0070 [0.9946, 1.0231] | 0.9910 [0.9826, 1.0012] |

### zlib

| Input | Producer | Consumer | Both | Extra |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0015 [0.9822, 1.0192] | 0.9991 [0.9808, 1.0120] | 0.9936 [0.9780, 1.0178] | 0.9978 [0.9777, 1.0130] |
| Code | 0.9951 [0.9842, 1.0073] | 1.0065 [0.9905, 1.0192] | 0.9928 [0.9827, 1.0099] | 0.9964 [0.9839, 1.0067] |
| PDF | 1.0001 [0.9883, 1.0117] | 0.9952 [0.9798, 1.0110] | 0.9835 [0.9689, 1.0035] | 0.9910 [0.9791, 1.0024] |
| Periodic | 0.9953 [0.9791, 1.0093] | 0.9991 [0.9822, 1.0164] | 0.9916 [0.9696, 1.0129] | 0.9834 [0.9698, 0.9972] |
| DVI | 0.9959 [0.9821, 1.0067] | 1.0069 [0.9993, 1.0181] | 1.0052 [0.9882, 1.0226] | 1.0102 [1.0019, 1.0219] |
| SQLite | 0.9900 [0.9801, 0.9944] | 1.0024 [0.9861, 1.0116] | 0.9958 [0.9847, 1.0100] | 1.0012 [0.9889, 1.0087] |

Both removes 962 bytes, with matched execution means
0.31% to 0.63% lower. The best single mean reduction is
0.82% for Producer on LZ4. The build medians fluctuate
more than these small effects. Retain the proof search
for future combinations and leave the selector unchanged.
In particular, the results do not justify extending the
trusted set to an unmodeled multiply.

## R238 Sample native time at matching function addresses

Use [codec_samples.py](codec_samples.py) with the R225
1.5.7 configuration, its seven flags and matching addresses
for all 641 functions. Select `--ms 6000 --seed 238` and add
`--input` for Source, Code, PDF, Periodic, DVI and SQLite in
that order. Verify the same compressed streams across eight
executables before sampling. [The driver](codec_samples.c)
runs whole round trips with the same level and input size.
Record RIP on Linux SIGPROF with requested intervals 1,000
and 1,723 microseconds. Reverse compiler order between periods
on a pinned CPU. The effective timer resolution on this host
was about 4 ms for both requests.

Use [codec_shares.py](codec_shares.py) with the sample
directory, the R225 uninstrumented timing directory and
`--order 1 5 3 0 4 2`. For each input average the share
of samples in each function over the eight placement and
period combinations. Multiply the Fiat shares by the R225
matched time ratio for that input. Average contributions
over inputs with equal weights. The totals are therefore
arithmetic means of ratios. The deltas are percentage points
of Clang time. Sampling error, signal delivery delay and
variation between runs limit precision. These estimates
guide experiments and cannot establish causal speedups.

| Codec | Function | Clang | Fiat | Difference |
| --- | --- | ---: | ---: | ---: |
| lz4 | `all` | 100.00 | 109.99 | 9.99 |
| lz4 | `LZ4_compress_fast_extState` | 83.86 | 92.48 | +8.62 |
| lz4 | `LZ4_decompress_safe` | 14.17 | 15.41 | +1.24 |
| lz4 | `<other>` | 1.96 | 2.09 | +0.13 |
| lz4 | `LZ4_compress_default` | 0.01 | 0.02 | +0.01 |
| zlib | `all` | 100.00 | 106.88 | 6.88 |
| zlib | `longest_match` | 63.53 | 67.93 | +4.40 |
| zlib | `inflate_fast` | 7.16 | 9.04 | +1.87 |
| zlib | `adler32_z` | 2.15 | 1.30 | -0.84 |
| zlib | `compress_block` | 4.87 | 5.46 | +0.59 |
| zlib | `build_tree` | 1.93 | 2.37 | +0.44 |
| zlib | `<other>` | 0.85 | 0.98 | +0.14 |
| zstd | `all` | 100.00 | 107.89 | 7.89 |
| zstd | `ZSTD_encodeSequences` | 8.54 | 11.25 | +2.71 |
| zstd | `ZSTD_compressBlock_doubleFast` | 55.26 | 57.34 | +2.08 |
| zstd | `ZSTD_compress` | 2.66 | 4.07 | +1.41 |
| zstd | `ZSTD_decompressSequences` | 17.08 | 15.85 | -1.22 |
| zstd | `HIST_count_parallel_wksp` | 5.99 | 6.85 | +0.85 |
| zstd | `ZSTD_splitBlock` | 0.64 | 1.28 | +0.64 |

LZ4 compression accounts for about 8.6 of 10 excess points.
The zlib match search contributes about 4.4 points and fast
inflation 1.9. For Zstd, sequence encoding and the double-fast
compressor contribute 4.8 points together. The decoder offsets
some of this. The parallel histogram contributes less than
one point despite R229's large instruction difference.

A third Zstd contributor is the compression entry point. Of
2,687 Fiat samples there, 2,681 land immediately after one
of three CPUID instructions. For Clang 1,895 of 1,907 land
immediately after one of two. The middle query in the Fiat
version has an unused aggregate result. The original IR does
not mark this inline assembly as having side effects and gives
it the nounwind and memory(none) attributes. Test eliminating
that query while preserving deliberate barriers. Any cost is
sensitive to virtualization.

## R239 Carry an invariant base plus changing offset through loop joins

Run `PYTHONPATH=tools python3 benchmarks/meaning/address_views.py`.
For a byte probe at base + index + extend(state), enumerate two
binary operations from the x64 and LLVM meanings. The first
combines the base with the extended state. The second combines
that result with the index. Z3 checks entry and a symbolic join
between a forwarded and an updated value. Of 36 ordered pairs
for each of sign and zero extension, only add and add survive
(costs 1 and 1). This checks the modular arithmetic. The choice
of graph and placement comes from R231 through R233.

Use a plain byte GEP to preserve the base without requiring
the intermediate address to lie within the object. Carry the
new value through two phis. Keep the probe in place. Delay both
residual calculations only if each has an in-loop user outside
the header that dominates the other remaining uses. The proof
does not cover IR mutation, allocation or emission.

Repeat R231 on the R225 module with 96 trials per placement and
seeds starting at 240. The two integrated emitters reproduce
R233 Both byte for byte at natural placement. One site changes.
The affected function grows from 718 to 782 bytes.

### Matched entry addresses

| Input | View |
| --- | ---: |
| Source | 0.9735 [0.9652, 0.9864] |
| Code | 0.9732 [0.9643, 0.9814] |
| PDF | 0.9993 [0.9899, 1.0043] |
| Periodic | 1.0177 [1.0080, 1.0255] |
| DVI | 0.9754 [0.9681, 0.9790] |
| SQLite | 0.9710 [0.9657, 0.9776] |
| Geometric mean | 0.9849 |

### Natural placement against Clang

| Input | Control | View |
| --- | ---: | ---: |
| Source | 1.0353 [1.0025, 1.0489] | 0.9977 [0.9822, 1.0209] |
| Code | 1.0603 [1.0457, 1.0775] | 1.0319 [1.0025, 1.0439] |
| PDF | 1.1298 [1.1148, 1.1497] | 1.1238 [1.1073, 1.1392] |
| Periodic | 0.9718 [0.9385, 0.9820] | 0.9743 [0.9484, 0.9941] |
| DVI | 1.0525 [1.0442, 1.0642] | 1.0377 [1.0242, 1.0534] |
| SQLite | 1.0413 [1.0259, 1.0529] | 1.0034 [0.9928, 1.0144] |
| Geometric mean | 1.0475 | 1.0271 |

The ratios at matched placements compare with unmodified Fiat.
Four inputs favor carrying the address. Periodic takes 1.8%
longer. The natural Clang comparison includes layout effects.

With 64 shuffled pairs (seed 239), the build time ratio against
the frozen R223 placement compiler is 1.0029 [0.9703, 1.0194].
Each build must reproduce its expected object. The new QEMU
test checks 43,520 results per mode against Clang, including
volatile probes, two updates, a varying base and an extra early
use. The development build also passed those cases on LLVM 18.

## R240 Repeat the loop layout comparison across Silesia

Freeze the R235 objects and compare the four policies on the
center 256 KiB of every file in the Silesia corpus. Download
[silesia.zip](https://sun.aei.polsl.pl/~sdeor/corpus/silesia.zip)
separately. Run `python3 benchmarks/meaning/silesia.py silesia.zip center`
to check the archive digest and print offsets and sample hashes.
Use alphabetical order, seeds 241 + 2000 times the zero-based
index, 64 trials per placement and the R235 LZ4 procedure.
Every variant passed the stream comparisons. Matched ratios
compare to Fiat Control. Natural ratios use Clang.

### Matched entry addresses

| Input | Header | Latch | AlignLatch | Side |
| --- | ---: | ---: | ---: | ---: |
| dickens | 0.9836 [0.9734, 0.9964] | 0.9918 [0.9813, 0.9998] | 0.9968 [0.9858, 1.0068] | 0.9946 [0.9830, 1.0066] |
| mozilla | 0.9770 [0.9625, 0.9908] | 0.9940 [0.9848, 1.0056] | 0.9920 [0.9779, 1.0049] | 0.9732 [0.9622, 0.9823] |
| mr | 0.9528 [0.9392, 0.9713] | 0.9774 [0.9619, 0.9956] | 0.9564 [0.9436, 0.9710] | 0.9638 [0.9473, 0.9816] |
| nci | 0.9953 [0.9786, 1.0093] | 1.0059 [0.9850, 1.0222] | 0.9914 [0.9716, 1.0151] | 1.0035 [0.9903, 1.0232] |
| ooffice | 0.9620 [0.9496, 0.9769] | 0.9738 [0.9600, 0.9880] | 0.9730 [0.9612, 0.9841] | 0.9711 [0.9562, 0.9901] |
| osdb | 0.9820 [0.9698, 0.9938] | 0.9883 [0.9721, 1.0020] | 0.9766 [0.9651, 0.9984] | 0.9700 [0.9580, 0.9840] |
| reymont | 0.9854 [0.9749, 0.9966] | 0.9885 [0.9767, 1.0000] | 0.9958 [0.9780, 1.0047] | 0.9882 [0.9772, 1.0035] |
| samba | 0.9977 [0.9835, 1.0201] | 0.9879 [0.9713, 1.0038] | 0.9796 [0.9680, 0.9916] | 1.0024 [0.9866, 1.0176] |
| sao | 0.9379 [0.9246, 0.9501] | 0.9594 [0.9480, 0.9708] | 0.9333 [0.9217, 0.9453] | 0.9321 [0.9233, 0.9431] |
| webster | 0.9814 [0.9737, 0.9920] | 0.9996 [0.9885, 1.0066] | 1.0002 [0.9902, 1.0083] | 0.9834 [0.9754, 0.9952] |
| x-ray | 0.9172 [0.8938, 0.9326] | 0.8916 [0.8736, 0.9062] | 0.8734 [0.8621, 0.8837] | 0.8545 [0.8419, 0.8745] |
| xml | 1.0029 [0.9886, 1.0147] | 0.9966 [0.9809, 1.0147] | 0.9961 [0.9782, 1.0044] | 0.9999 [0.9832, 1.0150] |
| Geometric mean | 0.9726 | 0.9791 | 0.9714 | 0.9689 |

### Natural placement against Clang

| Input | Control | Header | Latch | AlignLatch | Side |
| --- | ---: | ---: | ---: | ---: | ---: |
| dickens | 1.1339 [1.1206, 1.1525] | 1.1068 [1.0856, 1.1451] | 1.1246 [1.1110, 1.1515] | 1.1197 [1.0968, 1.1372] | 1.1179 [1.0960, 1.1360] |
| mozilla | 1.1317 [1.1033, 1.1549] | 1.0969 [1.0707, 1.1292] | 1.0912 [1.0620, 1.1436] | 1.1244 [1.0937, 1.1660] | 1.1084 [1.0741, 1.1670] |
| mr | 1.1216 [1.0999, 1.1577] | 1.0770 [1.0698, 1.1056] | 1.0739 [1.0387, 1.1057] | 1.0815 [1.0590, 1.1117] | 1.0991 [1.0659, 1.1412] |
| nci | 1.0472 [1.0162, 1.0698] | 1.0561 [1.0325, 1.0806] | 1.0479 [1.0189, 1.0879] | 1.0593 [1.0227, 1.0884] | 1.0682 [1.0420, 1.1006] |
| ooffice | 1.1643 [1.1432, 1.2052] | 1.0823 [1.0488, 1.1347] | 1.1034 [1.0776, 1.1332] | 1.0974 [1.0589, 1.1492] | 1.1146 [1.0936, 1.1408] |
| osdb | 1.0965 [1.0623, 1.1289] | 1.0559 [1.0199, 1.0841] | 1.0595 [1.0274, 1.0870] | 1.0581 [1.0102, 1.0928] | 1.0522 [1.0171, 1.0931] |
| reymont | 1.0950 [1.0727, 1.1140] | 1.0954 [1.0542, 1.1200] | 1.0688 [1.0482, 1.0838] | 1.1067 [1.0902, 1.1258] | 1.0878 [1.0768, 1.1024] |
| samba | 1.0725 [1.0428, 1.0957] | 1.0716 [1.0492, 1.1349] | 1.0826 [1.0474, 1.1160] | 1.0619 [1.0348, 1.1162] | 1.0742 [1.0448, 1.1010] |
| sao | 1.2048 [1.1860, 1.2437] | 1.0973 [1.0664, 1.1234] | 1.1253 [1.0994, 1.1474] | 1.1003 [1.0678, 1.1437] | 1.1092 [1.0935, 1.1421] |
| webster | 1.0962 [1.0744, 1.1203] | 1.0862 [1.0681, 1.1166] | 1.1072 [1.0879, 1.1180] | 1.0951 [1.0811, 1.1081] | 1.0929 [1.0803, 1.1138] |
| x-ray | 1.1894 [1.1658, 1.2461] | 1.0736 [1.0526, 1.1330] | 1.0835 [1.0342, 1.1132] | 1.0501 [1.0325, 1.0729] | 1.0336 [1.0199, 1.0749] |
| xml | 0.9837 [0.9626, 1.0284] | 1.0035 [0.9868, 1.0353] | 0.9755 [0.9637, 1.0121] | 1.0163 [0.9826, 1.0346] | 1.0004 [0.9683, 1.0184] |
| Geometric mean | 1.1098 | 1.0749 | 1.0779 | 1.0805 | 1.0793 |

For sensitivity, omitting x-ray gives matched means of 0.9778,
0.9875, 0.9808 and 0.9800 in column order. Retain all 12 inputs
in the primary result. The natural comparisons still leave a
7.5% gap for Header. The intervals quantify timing uncertainty
per input and do not estimate performance on unseen programs.

## R241 Reserve a register on a short loop cycle

Find a direct header to latch edge inside a larger loop.
Restrict the RAX availability test to those two blocks. Keep
the invariant's spill home valid. Load RAX after the parallel
copies on each incoming edge from outside this pair, including
reentry from other loop blocks. One cycle in longest_match
passes, with six refill edges. The latch uses `and r14d,eax`
instead of reading the mask from the stack.

Use the R231 zlib procedure with seeds starting at 242 and
64 trials per placement. Control predates R239. View is the
R239 object. Cache adds just the short-cycle policy and Combined
adds both. All streams and 6,000 Zstd frame checks agreed.

### Matched entry addresses

| Input | View | Cache | Combined |
| --- | ---: | ---: | ---: |
| Source | 0.9777 [0.9670, 0.9861] | 0.9946 [0.9828, 1.0090] | 0.9676 [0.9571, 0.9760] |
| Code | 0.9747 [0.9688, 0.9872] | 0.9961 [0.9884, 1.0030] | 0.9647 [0.9585, 0.9700] |
| PDF | 0.9922 [0.9811, 0.9989] | 1.0005 [0.9896, 1.0098] | 0.9926 [0.9841, 1.0037] |
| Periodic | 1.0103 [1.0001, 1.0289] | 1.0114 [0.9910, 1.0298] | 1.0154 [1.0041, 1.0314] |
| DVI | 0.9763 [0.9658, 0.9873] | 0.9807 [0.9745, 0.9925] | 0.9704 [0.9648, 0.9796] |
| SQLite | 0.9714 [0.9598, 0.9834] | 0.9927 [0.9845, 1.0058] | 0.9693 [0.9592, 0.9836] |
| Geometric mean | 0.9837 | 0.9960 | 0.9798 |

### Natural placement against Clang

| Input | Control | View | Cache | Combined |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0265 [1.0114, 1.0543] | 1.0190 [0.9952, 1.0530] | 1.0166 [1.0073, 1.0374] | 1.0114 [0.9992, 1.0347] |
| Code | 1.0597 [1.0445, 1.0737] | 1.0458 [1.0247, 1.0572] | 1.0441 [1.0286, 1.0607] | 1.0182 [1.0068, 1.0476] |
| PDF | 1.1393 [1.0960, 1.1519] | 1.1369 [1.0898, 1.1724] | 1.1126 [1.0955, 1.1405] | 1.1185 [1.0905, 1.1280] |
| Periodic | 0.9529 [0.9383, 0.9783] | 0.9906 [0.9637, 1.0042] | 0.9853 [0.9651, 1.0249] | 0.9701 [0.9335, 1.0039] |
| DVI | 1.0471 [1.0281, 1.0703] | 1.0319 [1.0128, 1.0441] | 1.0512 [1.0255, 1.0758] | 1.0231 [1.0017, 1.0555] |
| SQLite | 1.0456 [1.0316, 1.0804] | 1.0322 [0.9995, 1.0752] | 1.0376 [1.0102, 1.0554] | 1.0074 [0.9878, 1.0264] |
| Geometric mean | 1.0438 | 1.0418 | 1.0405 | 1.0238 |

Direct pairing of Combined against View gives 0.9941 (ratios
of paired medians need not compose). Only Code has an interval
entirely below one, 0.9851 [0.9750, 0.9943].

For Cache alone, codec_work.py counts 360,820,989 instructions
against 350,453,055. The stack operand count drops by 7,126,460
while jumps rise by 789,421. The latch now falls through two
NOP instructions instead of one. Executed bytes rise by
38,985,452. Combined also adds 10,367,934 instructions compared
with View. Keep the smaller carried-address change alone.

## R242 Skip unused register-only CPU queries

R238 sampled a concentration immediately after CPUID. In the
bitcode for ZSTD_compress the middle of three inline queries
has no users. It has neither side effects nor memory accesses
under its LLVM contract. The same occurs in five other functions.
Check the opcode and exact constraints before testing whether
the result is dead. See [the contract](../../docs/LLVM.md) and
[the test](../../spikes/llvm_cpuid_check.py).

The module goes from 18 CPUID instructions to 12, matching
Clang. Summed function sizes drop from 855,246 to 855,102
bytes. Use the R231 timing procedure on Zstd with 96 trials
per placement and seeds starting at 243. Control is the R225
object. Dead is the isolated removal. All streams matched.
The Zstd level checks compared 3,000 frames.

### Matched entry addresses

| Input | Dead |
| --- | ---: |
| Source | 0.9911 [0.9819, 0.9967] |
| Code | 0.9918 [0.9836, 1.0024] |
| PDF | 0.9779 [0.9682, 0.9845] |
| Periodic | 0.9698 [0.9613, 0.9774] |
| DVI | 0.9950 [0.9891, 0.9984] |
| SQLite | 0.9922 [0.9842, 1.0000] |
| Geometric mean | 0.9863 |

### Natural placement against Clang

| Input | Control | Dead |
| --- | ---: | ---: |
| Source | 1.0711 [1.0608, 1.0846] | 1.0770 [1.0626, 1.0860] |
| Code | 1.0808 [1.0607, 1.0964] | 1.0845 [1.0741, 1.1013] |
| PDF | 1.0839 [1.0619, 1.1016] | 1.0542 [1.0372, 1.0779] |
| Periodic | 1.0856 [1.0740, 1.1059] | 1.0650 [1.0536, 1.0793] |
| DVI | 1.0737 [1.0563, 1.0853] | 1.0640 [1.0593, 1.0772] |
| SQLite | 1.0578 [1.0469, 1.0744] | 1.0424 [1.0372, 1.0590] |
| Geometric mean | 1.0755 | 1.0644 |

The natural mean falls from 1.0755 to 1.0644 times Clang.
The test includes setup on every 256 KiB round trip. It cannot
predict the gain for a long stream with a reused context or a
machine with a cheaper CPUID.

With R239 also enabled, all 641 function bodies agree byte for
byte with the corresponding isolated treatment or unchanged
control. Compile time against R239 is 0.9949 [0.9737, 1.0088]
in 48 paired trials with seed 242. The LLVM object suite passed.
The CPUID cases passed on LLVM 18 and 23.

## R243 Change the order of equally scaled address inputs

Start with the isolated R225 control, before R239 and R242.
Find a simple read through two nested one-use GEPs with the
same element type and 64-bit indices. The second index comes
from extending a 32-bit load that precedes the computation of
the first index. Restrict the search to one block in a loop.
Three cases occur in ZSTD_encodeSequences and four in
FSE_compress_usingCTable_generic.

Compare exchanging the two offsets (Swap) with computing one
wrapping index sum before scaling (Sum). EarlySwap places the
extension and first address at the early read. EarlySum moves
only the extension. Use plain GEPs. Sum and EarlySum produce
identical objects, so their separate measurements provide a
timing control. Use R231 on Zstd, 64 trials per placement and
seeds starting at 244. The streams and 7,500 frame checks agree.

### Matched entry addresses

| Input | Swap | Sum | EarlySwap | EarlySum |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9991 [0.9944, 1.0055] | 0.9979 [0.9925, 1.0041] | 1.0032 [0.9979, 1.0072] | 0.9988 [0.9937, 1.0054] |
| Code | 1.0034 [0.9998, 1.0066] | 1.0007 [0.9948, 1.0043] | 1.0030 [0.9981, 1.0062] | 1.0008 [0.9965, 1.0045] |
| PDF | 1.0025 [0.9966, 1.0075] | 0.9978 [0.9905, 1.0044] | 1.0005 [0.9944, 1.0048] | 0.9980 [0.9905, 1.0020] |
| Periodic | 0.9946 [0.9895, 1.0031] | 1.0015 [0.9924, 1.0082] | 1.0017 [0.9954, 1.0077] | 0.9967 [0.9909, 1.0054] |
| DVI | 0.9976 [0.9929, 1.0011] | 0.9955 [0.9917, 1.0007] | 0.9983 [0.9934, 1.0026] | 0.9977 [0.9935, 1.0002] |
| SQLite | 1.0021 [0.9912, 1.0129] | 1.0016 [0.9945, 1.0082] | 1.0007 [0.9933, 1.0085] | 0.9989 [0.9924, 1.0077] |
| Geometric mean | 0.9999 | 0.9992 | 1.0012 | 0.9985 |

### Natural placement against Clang

| Input | Control | Swap | Sum | EarlySwap | EarlySum |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0688 [1.0569, 1.0753] | 1.0689 [1.0546, 1.0804] | 1.0637 [1.0544, 1.0828] | 1.0614 [1.0468, 1.0777] | 1.0719 [1.0593, 1.0845] |
| Code | 1.0815 [1.0768, 1.0914] | 1.0921 [1.0798, 1.1044] | 1.0916 [1.0810, 1.1017] | 1.0935 [1.0821, 1.1024] | 1.0966 [1.0820, 1.1042] |
| PDF | 1.0912 [1.0823, 1.1044] | 1.0866 [1.0761, 1.0951] | 1.0976 [1.0805, 1.1105] | 1.1052 [1.0910, 1.1117] | 1.1004 [1.0889, 1.1201] |
| Periodic | 1.0887 [1.0737, 1.1131] | 1.0811 [1.0705, 1.0984] | 1.1029 [1.0741, 1.1179] | 1.0934 [1.0761, 1.1040] | 1.0900 [1.0737, 1.1107] |
| DVI | 1.0577 [1.0455, 1.0718] | 1.0584 [1.0504, 1.0676] | 1.0594 [1.0511, 1.0650] | 1.0686 [1.0557, 1.0771] | 1.0607 [1.0491, 1.0673] |
| SQLite | 1.0517 [1.0348, 1.0730] | 1.0590 [1.0449, 1.0762] | 1.0563 [1.0468, 1.0673] | 1.0487 [1.0288, 1.0682] | 1.0664 [1.0370, 1.0806] |
| Geometric mean | 1.0732 | 1.0743 | 1.0784 | 1.0783 | 1.0809 |

Sum saves 61 static bytes. With codec_work.py, instructions
fall from 79,623,406 to 79,382,110. There are 120,858 fewer
stack operands, 120,858 fewer LEAs and 120,874 fewer register
copies. Swap leaves these totals unchanged. EarlySwap adds
905 instructions. All 24 individual matched intervals contain
one. The two runs of identical code differ by 0.07 percentage
points on the matched mean.

## R244 Schedule table reads and bit merges together

Use the R239 control before R242. Before bitstream lowering,
look in loop blocks with at least two variable logical right
shifts. Delay moves a simple table read to its sole signed
extension within the block. Stop at writes, potentially
throwing operations, non-simple loads and calls other than
the BMI low-field intrinsic. Merge moves a 64-bit OR just
after its last local non-phi input. Both runs Delay then Merge.
Seven loads and five merges move in the same two functions
as R243. Run the R231 protocol on Zstd with 64 trials per
placement, starting seed 245. Every stream comparison passed.
The four objects passed 6,000 frame checks.

| Schedule | Function bytes | Executed instructions | Stack operand delta | Copy delta |
| --- | ---: | ---: | ---: | ---: |
| Control | 855,310 | 79,623,406 | 0 | 0 |
| Delay | 855,337 | 79,505,191 | -119,112 | +121,315 |
| Merge | 855,332 | 79,744,710 | +481,252 | +869 |
| Both | 855,258 | 79,625,156 | -361,264 | +482,996 |

### Matched entry addresses

| Input | Delay | Merge | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9912 [0.9861, 1.0003] | 0.9989 [0.9904, 1.0079] | 0.9926 [0.9858, 1.0032] |
| Code | 1.0026 [0.9939, 1.0082] | 0.9975 [0.9925, 1.0056] | 0.9979 [0.9930, 1.0028] |
| PDF | 0.9971 [0.9844, 1.0065] | 1.0042 [0.9928, 1.0110] | 0.9981 [0.9897, 1.0066] |
| Periodic | 1.0002 [0.9907, 1.0075] | 0.9938 [0.9846, 1.0031] | 0.9976 [0.9903, 1.0048] |
| DVI | 1.0011 [0.9954, 1.0086] | 1.0031 [0.9969, 1.0122] | 1.0048 [0.9967, 1.0148] |
| SQLite | 0.9918 [0.9773, 1.0024] | 1.0013 [0.9888, 1.0114] | 0.9907 [0.9806, 1.0016] |
| Geometric mean | 0.9973 | 0.9998 | 0.9969 |

### Natural placement against Clang

| Input | Control | Delay | Merge | Both |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0431 [1.0190, 1.0744] | 1.0580 [1.0363, 1.0799] | 1.0679 [1.0358, 1.0815] | 1.0565 [1.0297, 1.0877] |
| Code | 1.0919 [1.0784, 1.1056] | 1.0972 [1.0792, 1.1177] | 1.0917 [1.0813, 1.0968] | 1.0954 [1.0860, 1.1102] |
| PDF | 1.0976 [1.0815, 1.1151] | 1.1214 [1.1001, 1.1422] | 1.0898 [1.0582, 1.1102] | 1.1098 [1.0727, 1.1392] |
| Periodic | 1.0957 [1.0741, 1.1095] | 1.0964 [1.0868, 1.1017] | 1.0970 [1.0857, 1.1092] | 1.0931 [1.0752, 1.1188] |
| DVI | 1.0858 [1.0790, 1.1014] | 1.0749 [1.0526, 1.0857] | 1.0684 [1.0505, 1.0852] | 1.0829 [1.0720, 1.0962] |
| SQLite | 1.0774 [1.0485, 1.1166] | 1.0746 [1.0540, 1.0878] | 1.0594 [1.0339, 1.0792] | 1.0507 [1.0349, 1.0628] |
| Geometric mean | 1.0818 | 1.0869 | 1.0789 | 1.0812 |

The matched mean for Both changes by just 0.31%. The natural
mean against Clang differs by 0.06 percentage points. These
local changes do not explain the R238 time gap.

## R245 Group conditional loop paths in the x64 chain layout

Apply R235 Header only to eligible x64 chain layouts. Require an
innermost loop with a preheader, a private side block and a
latch. All three blocks end in conditional branches. Exclude
phis in the side and latch. Skip branch weights on the header
or side block by leaving those loops in their existing order.
Latch weights are allowed. Insert each group at its earliest
chain position. Checks in [llvm_triangle_check.py](../../spikes/llvm_triangle_check.py)
exercise early exits, latch updates, explicit weights and a
latch phi. Both settings agree with Clang on 49,152 results.

Repeat the 12 center slices from R240 with 96 trials per
placement, seeds starting at 246 and R239 as Control. The
extraction path was named first, but the offsets and hashes
match the center manifest. This is a repeat, not fresh data.
The stream comparisons and 3,000 Zstd frame checks pass.

### Matched entry addresses

| Input | Header |
| --- | ---: |
| dickens | 0.9986 [0.9901, 1.0045] |
| mozilla | 0.9714 [0.9635, 0.9782] |
| mr | 0.9808 [0.9753, 0.9888] |
| nci | 0.9916 [0.9791, 0.9990] |
| ooffice | 0.9698 [0.9582, 0.9818] |
| osdb | 0.9726 [0.9636, 0.9844] |
| reymont | 0.9897 [0.9812, 1.0013] |
| samba | 1.0080 [0.9979, 1.0157] |
| sao | 0.9437 [0.9360, 0.9507] |
| webster | 0.9798 [0.9708, 0.9884] |
| x-ray | 0.9006 [0.8860, 0.9141] |
| xml | 0.9900 [0.9766, 1.0070] |
| Geometric mean | 0.9743 |

### Natural placement against Clang

| Input | Control | Header |
| --- | ---: | ---: |
| dickens | 1.1149 [1.0998, 1.1382] | 1.0940 [1.0820, 1.1122] |
| mozilla | 1.1311 [1.1195, 1.1437] | 1.0964 [1.0781, 1.1083] |
| mr | 1.1160 [1.0989, 1.1320] | 1.0705 [1.0533, 1.0819] |
| nci | 1.0587 [1.0410, 1.0721] | 1.0547 [1.0322, 1.0680] |
| ooffice | 1.1386 [1.1257, 1.1493] | 1.1127 [1.0990, 1.1302] |
| osdb | 1.1016 [1.0872, 1.1265] | 1.0712 [1.0579, 1.0896] |
| reymont | 1.0740 [1.0513, 1.1018] | 1.0822 [1.0540, 1.1023] |
| samba | 1.0629 [1.0491, 1.0900] | 1.0568 [1.0307, 1.0813] |
| sao | 1.1783 [1.1636, 1.2030] | 1.0851 [1.0728, 1.1116] |
| webster | 1.1079 [1.0910, 1.1277] | 1.0914 [1.0691, 1.1010] |
| x-ray | 1.2360 [1.1870, 1.2709] | 1.0712 [1.0334, 1.1058] |
| xml | 0.9847 [0.9692, 0.9976] | 0.9868 [0.9594, 1.0030] |
| Geometric mean | 1.1071 | 1.0723 |

The integrated binary includes R242 as well. It groups 14 loops
in five LZ4 functions, all identical to the tested treatment.
Two grow by 16 bytes each. One unrelated Zstd decoder moves by
32 bytes and grows by 32 bytes. The decoder at each position
matches the earlier body at the same entry offset modulo 64.
Integrated function sizes total 855,230 bytes.

In 64 paired whole-process compilations (seed 245), the time
ratio to R223 is 1.0242 [0.9964, 1.0433] for the new compiler
and 1.0040 [0.9890, 1.0518] for R242. Each build reproduced the
expected object. The integrated LLVM object suite passed.
The integrated object also passed 1,500 frame comparisons.

## R246 Test the carried address on twelve Silesia files

Use the R240 Silesia center manifest. Freeze the R239 pair
before this zlib run. R240 and R245 used these same samples
for LZ4. No sample or function identifier enters selection.
Use the R231 procedure with 64 trials per placement, seeds
starting at 247 and increments of 2,000. Compare against Fiat
Control at matched entries. The natural column ratios compare
each compiler output against Clang. All checks on the encoded
streams passed.

### Matched entry addresses

| Input | View |
| --- | ---: |
| dickens | 0.9845 [0.9686, 0.9996] |
| mozilla | 0.9808 [0.9683, 0.9887] |
| mr | 0.9677 [0.9577, 0.9762] |
| nci | 0.9727 [0.9600, 0.9856] |
| ooffice | 0.9707 [0.9644, 0.9800] |
| osdb | 0.9743 [0.9649, 0.9845] |
| reymont | 0.9768 [0.9705, 0.9841] |
| samba | 0.9702 [0.9587, 0.9800] |
| sao | 0.9745 [0.9631, 0.9842] |
| webster | 0.9781 [0.9672, 0.9880] |
| x-ray | 0.9802 [0.9722, 0.9870] |
| xml | 0.9967 [0.9845, 1.0096] |
| Geometric mean | 0.9772 |

### Natural placement against Clang

| Input | Control | View |
| --- | ---: | ---: |
| dickens | 1.0303 [1.0025, 1.0791] | 1.0131 [0.9764, 1.0311] |
| mozilla | 1.0964 [1.0649, 1.1246] | 1.0529 [1.0421, 1.0720] |
| mr | 1.0440 [1.0079, 1.0692] | 1.0063 [0.9828, 1.0319] |
| nci | 1.0256 [0.9940, 1.0560] | 0.9815 [0.9637, 1.0290] |
| ooffice | 1.0960 [1.0665, 1.1115] | 1.0594 [1.0457, 1.0772] |
| osdb | 1.0663 [1.0406, 1.0902] | 1.0374 [0.9988, 1.0615] |
| reymont | 1.0362 [1.0151, 1.0508] | 1.0107 [0.9956, 1.0241] |
| samba | 1.0420 [1.0196, 1.0749] | 0.9936 [0.9745, 1.0222] |
| sao | 1.0770 [1.0597, 1.1069] | 1.0571 [1.0392, 1.0770] |
| webster | 1.0176 [0.9974, 1.0347] | 0.9976 [0.9854, 1.0246] |
| x-ray | 1.1358 [1.1111, 1.1554] | 1.1122 [1.0817, 1.1318] |
| xml | 0.9205 [0.9059, 0.9336] | 0.8895 [0.8630, 0.9152] |
| Geometric mean | 1.0477 | 1.0162 |

The matched improvement is 2.28% on this set and 1.51% in
R239. Only xml has a matched interval that includes one.
These are per-file intervals without a multiple-test correction.
They measure timing noise on fixed samples.

## R247 Carry an intermediate from a load across a backedge

Freeze the R242 compiler to isolate this change from R245.
Look for an innermost loop with a preheader and a distinct
latch. A header phi takes a load from the preheader and a simple
load in the header for the next iteration. The phi and recurring
load each have one use. Follow up to four one-use constant
operations among add, multiply, bitwise AND and shifts. Evaluate
the prefix for the initial and next values, carry that result
in the phi and remove the original prefix. No memory access
moves. The experiment finds 14 products followed by shifts in
five LZ4 functions.

Compare a single operation (1) and the full chain (2). Load
computes the next value directly after the load. End computes
it before the header branch. Latch computes it before the
backedge branch. Use R231 on LZ4, 64 trials per placement and
seeds starting at 248. All streams matched. The seven distinct
objects passed 10,500 Zstd frame checks.

### Matched entry addresses

| Input | Load1 | Load2 | End1 | End2 | Latch1 | Latch2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0170 [1.0081, 1.0272] | 1.0237 [1.0132, 1.0346] | 1.0076 [0.9930, 1.0168] | 0.9932 [0.9792, 1.0017] | 1.0130 [1.0016, 1.0261] | 0.9968 [0.9895, 1.0072] |
| Code | 1.0221 [1.0094, 1.0344] | 1.0239 [1.0093, 1.0386] | 1.0023 [0.9927, 1.0165] | 0.9815 [0.9700, 0.9938] | 1.0184 [1.0084, 1.0273] | 1.0061 [0.9956, 1.0233] |
| PDF | 1.0086 [0.9913, 1.0331] | 1.0095 [0.9822, 1.0379] | 0.9998 [0.9747, 1.0290] | 0.9976 [0.9734, 1.0125] | 1.0716 [1.0533, 1.1016] | 1.0731 [1.0487, 1.0947] |
| Periodic | 1.0011 [0.9855, 1.0207] | 1.0037 [0.9916, 1.0222] | 1.0021 [0.9842, 1.0177] | 0.9985 [0.9791, 1.0163] | 1.0171 [0.9942, 1.0339] | 1.0023 [0.9889, 1.0203] |
| DVI | 1.0185 [1.0096, 1.0383] | 1.0233 [1.0116, 1.0421] | 1.0053 [0.9935, 1.0173] | 0.9778 [0.9645, 0.9907] | 1.0125 [1.0006, 1.0276] | 1.0062 [0.9937, 1.0209] |
| SQLite | 1.0141 [1.0047, 1.0265] | 1.0062 [0.9913, 1.0208] | 1.0011 [0.9824, 1.0172] | 0.9841 [0.9765, 0.9988] | 1.0228 [1.0070, 1.0372] | 0.9977 [0.9862, 1.0088] |
| Geometric mean | 1.0135 | 1.0150 | 1.0030 | 0.9888 | 1.0257 | 1.0134 |

### Natural placement against Clang

| Input | Control | Load1 | Load2 | End1 | End2 | Latch1 | Latch2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0926 [1.0780, 1.1125] | 1.1077 [1.0910, 1.1244] | 1.1179 [1.0976, 1.1366] | 1.0982 [1.0756, 1.1315] | 1.0809 [1.0673, 1.1123] | 1.1109 [1.0873, 1.1285] | 1.0908 [1.0767, 1.1253] |
| Code | 1.1001 [1.0699, 1.1284] | 1.1255 [1.1029, 1.1634] | 1.1546 [1.1211, 1.1846] | 1.1331 [1.1029, 1.1532] | 1.0780 [1.0620, 1.0990] | 1.1369 [1.1151, 1.1588] | 1.1220 [1.0884, 1.1383] |
| PDF | 1.0324 [1.0023, 1.0529] | 1.0662 [1.0436, 1.1387] | 1.0240 [0.9881, 1.0654] | 1.0315 [1.0109, 1.0588] | 1.0234 [0.9899, 1.0709] | 1.0312 [0.9996, 1.0840] | 1.0099 [0.9860, 1.0510] |
| Periodic | 1.0339 [0.9984, 1.0618] | 1.0470 [1.0134, 1.1034] | 1.0544 [1.0341, 1.0823] | 1.0248 [0.9992, 1.0604] | 1.0308 [0.9941, 1.0567] | 1.0187 [0.9966, 1.0396] | 1.0405 [1.0273, 1.0783] |
| DVI | 1.0981 [1.0787, 1.1273] | 1.1382 [1.1197, 1.1565] | 1.1462 [1.1188, 1.1711] | 1.1331 [1.1060, 1.1536] | 1.0898 [1.0528, 1.1229] | 1.1233 [1.0943, 1.1382] | 1.1105 [1.0715, 1.1493] |
| SQLite | 1.0886 [1.0409, 1.1198] | 1.0856 [1.0634, 1.1286] | 1.1077 [1.0802, 1.1421] | 1.0991 [1.0660, 1.1191] | 1.0622 [1.0336, 1.0952] | 1.0846 [1.0487, 1.1126] | 1.0575 [1.0238, 1.1111] |
| Geometric mean | 1.0739 | 1.0946 | 1.0998 | 1.0858 | 1.0605 | 1.0833 | 1.0711 |

End2 reduces matched time on every point estimate. Three
intervals exclude one. The natural ratio against Clang falls
from 1.0739 to 1.0605. Executed instruction count actually
rises by 66,079 from 22,748,493 with codec_work.py. Register
copies increase by 216,476, but executed bytes fall by 951,790.
Treat the winner among six alternatives as exploratory.

## R248 Measure the integrated compiler at matched addresses

Repeat R225 with R245, 64 trials per placement, seeds 248
and 1,248. Use the same seven options, BMI2 bitcode, CPU pinning,
four offsets and order of six inputs. Check all entry addresses
and streams before measuring. Each cell is Fiat time divided by
Clang time with a paired bootstrap interval. The geometric means
use the displayed per-input estimates.

| Release | Input | LZ4 | zlib | Zstd |
| --- | --- | ---: | ---: | ---: |
| 1.5.7 | periodic | 1.0541 [1.0309, 1.0858] | 0.9859 [0.9682, 1.0091] | 1.0767 [1.0561, 1.1096] |
| 1.5.7 | Source | 1.0858 [1.0747, 1.0979] | 1.0344 [1.0236, 1.0475] | 1.0588 [1.0463, 1.0685] |
| 1.5.7 | SQLite | 1.0820 [1.0695, 1.0940] | 1.0317 [1.0184, 1.0460] | 1.0480 [1.0385, 1.0612] |
| 1.5.7 | PDF | 1.0169 [0.9853, 1.0531] | 1.1321 [1.1016, 1.1514] | 1.0765 [1.0603, 1.1013] |
| 1.5.7 | DVI | 1.1031 [1.0839, 1.1184] | 1.0413 [1.0276, 1.0520] | 1.0687 [1.0492, 1.0820] |
| 1.5.7 | Code | 1.1078 [1.0910, 1.1202] | 1.0573 [1.0418, 1.0683] | 1.0863 [1.0771, 1.0945] |
| 1.5.7 | Geometric mean | 1.0745 | 1.0462 | 1.0691 |
| 1.6.0 | periodic | 1.0748 [1.0558, 1.0961] | 0.9846 [0.9698, 1.0002] | 1.1027 [1.0829, 1.1208] |
| 1.6.0 | Source | 1.0871 [1.0710, 1.1027] | 1.0419 [1.0324, 1.0497] | 1.0748 [1.0675, 1.0835] |
| 1.6.0 | SQLite | 1.0763 [1.0674, 1.0893] | 1.0336 [1.0253, 1.0445] | 1.0735 [1.0651, 1.0816] |
| 1.6.0 | PDF | 1.0294 [1.0008, 1.0495] | 1.1099 [1.0999, 1.1295] | 1.0852 [1.0683, 1.1050] |
| 1.6.0 | DVI | 1.0958 [1.0861, 1.1048] | 1.0498 [1.0401, 1.0588] | 1.0763 [1.0696, 1.0885] |
| 1.6.0 | Code | 1.0955 [1.0862, 1.1060] | 1.0521 [1.0419, 1.0636] | 1.0963 [1.0874, 1.1024] |
| 1.6.0 | Geometric mean | 1.0762 | 1.0447 | 1.0847 |

R225 had LZ4 means of 1.0997 and 1.1000 and zlib means of
1.0677 and 1.0648. The same code for those codecs runs in both
modules. For Zstd, 1.0788 falls to 1.0691 on 1.5.7, while
1.0813 becomes 1.0847 on 1.6.0. These historical comparisons
include run-to-run variation. No codec meets parity on the mean.

Use [compile_pairs.py](compile_pairs.py) with the regular R245
and R223 llvm-object binaries, in that order, then `--with-clang`.
Use 32 trials with the same seeds, one warm-up each and the
same options as the runtime builds. Compare each output with
its expected object on every run. Use a separate pinned core
while the runtime test runs. Both processes can experience
shared VM load. Clang 23 runs with `-O2 -ffunction-sections
-Xclang -disable-llvm-passes -c`. This includes reading the
optimized bitcode and writing ELF, excluding the C frontend,
linker and offline generation.

| Release | R245 ms | R223 ms | Clang ms | R223 / R245 | Clang / R245 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1.5.7 | 421.1 | 406.7 | 5512.7 | 1.0037 [0.9825, 1.0169] | 13.36 [13.07, 13.61] |
| 1.6.0 | 392.9 | 393.0 | 5365.8 | 0.9811 [0.9346, 1.0108] | 13.59 [13.12, 14.02] |

Ratios use medians of paired times, so they can differ from
dividing the separate medians. Summed function bytes are
855,230 versus 614,234 and 857,993 versus 616,302. Both size
ratios are about 1.39. No compilation interval indicates a
10% slowdown from the opening compiler.

## R249 Check matched execution on unseen Silesia prefixes

Use R248's frozen compiler and 1.5.7 module. Run
`python3 benchmarks/meaning/silesia.py silesia.zip start --position first`.
Check that all 12 offsets are zero and every sample digest
differs from the corresponding center sample. Compare stream
bytes and all 641 entry addresses. Use matched.py with the
12 inputs in alphabetical order, seed 249 and 48 trials per
placement. Report Fiat time divided by Clang time.

| Release | Input | LZ4 | zlib | Zstd |
| --- | --- | ---: | ---: | ---: |
| 1.5.7 | dickens | 1.0909 [1.0749, 1.1111] | 1.0408 [1.0204, 1.0568] | 1.0273 [1.0024, 1.0466] |
| 1.5.7 | mozilla | 1.0675 [1.0523, 1.0805] | 1.0715 [1.0514, 1.0856] | 1.0602 [1.0395, 1.0830] |
| 1.5.7 | mr | 1.0583 [1.0416, 1.0737] | 1.0259 [1.0126, 1.0364] | 1.0462 [1.0324, 1.0578] |
| 1.5.7 | nci | 1.0620 [1.0406, 1.0825] | 0.9885 [0.9626, 1.0149] | 1.0796 [1.0642, 1.0951] |
| 1.5.7 | ooffice | 1.1015 [1.0807, 1.1324] | 1.0662 [1.0409, 1.0913] | 1.0848 [1.0609, 1.1085] |
| 1.5.7 | osdb | 1.0813 [1.0543, 1.1109] | 1.0631 [1.0296, 1.0838] | 1.0884 [1.0705, 1.1047] |
| 1.5.7 | reymont | 1.0817 [1.0651, 1.0964] | 1.0514 [1.0358, 1.0666] | 1.0470 [1.0370, 1.0625] |
| 1.5.7 | samba | 1.0758 [1.0460, 1.1045] | 1.0843 [1.0667, 1.1120] | 1.0644 [1.0473, 1.0783] |
| 1.5.7 | sao | 1.0917 [1.0767, 1.1104] | 1.0706 [1.0535, 1.0892] | 1.1075 [1.0954, 1.1255] |
| 1.5.7 | webster | 1.0790 [1.0642, 1.1022] | 1.0424 [1.0152, 1.0600] | 1.0627 [1.0427, 1.0798] |
| 1.5.7 | x-ray | 1.0969 [1.0615, 1.1298] | 1.1109 [1.0916, 1.1436] | 1.0867 [1.0625, 1.0994] |
| 1.5.7 | xml | 1.0593 [1.0288, 1.0883] | 0.9381 [0.9152, 0.9736] | 1.1146 [1.1016, 1.1326] |
| 1.5.7 | Geometric mean | 1.0787 | 1.0452 | 1.0722 |

For zlib the xml sample favors Fiat, nci includes parity and
the remaining ten favor Clang. The per-input intervals here
are descriptive and uncorrected for multiple comparisons.
The 1.5.7 means in R248 were 1.0745, 1.0462 and 1.0691. Each
of the three means changes by less than half a percentage point.

## R250 Duplicate a short loop cycle while retaining both exits

Start with R245. Look for an innermost three-block cycle with a
preheader, conditional branches and an optional side path. The
side exit has a single predecessor. Only the header has phis
in the cycle. Reject calls, allocas, fences and escaping latch
values. Require any values used outside to flow through the
side exit and any latch-exit phi input to be invariant.

Copy the body once. Substitute first-latch values for second
header phis. Update the original header to receive the second
latch and merge live outputs on the side exit. Check the IR
with the LLVM verifier and rebuild dominance and loop information.
Both iterations retain their own exit tests, loads and stores.
There are 14 groups in five LZ4 functions.

Let H, S and L denote the header, side and latch, respectively.
Chain uses the existing layout for the doubled loop. Adjacent
uses H1 S1 L1 H2 S2 L2, Split uses H1 L1 H2 L2 S1 S2 and
Reverse uses H1 L1 S1 H2 L2 S2. Measure the whole module and
use codec_work.py to count LZ4 instructions across the six inputs.

| Layout | Static function bytes | Executed instructions | Jump delta | Register copy delta |
| --- | ---: | ---: | ---: | ---: |
| Control | 855,230 | 22,748,493 | 0 | 0 |
| Chain | 856,923 | 21,510,783 | -257,922 | -730,974 |
| Adjacent | 856,964 | 21,544,789 | -223,916 | -730,974 |
| Split | 856,795 | 21,523,933 | -246,209 | -730,974 |
| Reverse | 856,705 | 21,523,933 | -246,209 | -730,974 |

Use the R231 timing protocol on LZ4, 64 trials per placement
and seeds starting at 251. Streams and 7,500 frame checks agree.

### Matched entry addresses

| Input | Chain | Adjacent | Split | Reverse |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0067 [0.9921, 1.0229] | 1.0086 [0.9946, 1.0202] | 1.0009 [0.9912, 1.0121] | 1.0023 [0.9922, 1.0153] |
| Code | 0.9934 [0.9758, 1.0071] | 0.9897 [0.9752, 1.0005] | 0.9913 [0.9812, 1.0026] | 0.9963 [0.9810, 1.0093] |
| PDF | 0.9593 [0.8850, 1.0063] | 0.8702 [0.8337, 0.9159] | 0.9657 [0.9207, 1.0326] | 1.0131 [0.9771, 1.0652] |
| Periodic | 0.9999 [0.9669, 1.0358] | 0.9871 [0.9567, 1.0248] | 1.0048 [0.9641, 1.0470] | 1.0204 [0.9980, 1.0531] |
| DVI | 0.9813 [0.9555, 1.0037] | 0.9760 [0.9555, 1.0009] | 0.9851 [0.9645, 1.0090] | 0.9930 [0.9723, 1.0234] |
| SQLite | 1.0030 [0.9887, 1.0264] | 1.0166 [0.9980, 1.0295] | 1.0179 [1.0019, 1.0365] | 1.0203 [1.0024, 1.0342] |
| Geometric mean | 0.9904 | 0.9734 | 0.9941 | 1.0075 |

### Natural placement against Clang

| Input | Control | Chain | Adjacent | Split | Reverse |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0693 [1.0503, 1.0909] | 1.1118 [1.0840, 1.1225] | 1.0873 [1.0560, 1.1235] | 1.1099 [1.0766, 1.1341] | 1.0698 [1.0494, 1.0841] |
| Code | 1.1155 [1.0965, 1.1293] | 1.1232 [1.0667, 1.1466] | 1.0860 [1.0547, 1.1385] | 1.0983 [1.0783, 1.1173] | 1.0931 [1.0608, 1.1425] |
| PDF | 0.9595 [0.8648, 1.0622] | 0.9185 [0.8322, 1.0644] | 0.8283 [0.7681, 0.9615] | 1.0319 [0.9407, 1.1245] | 0.9536 [0.8856, 1.0800] |
| Periodic | 1.0714 [0.9715, 1.1944] | 1.1095 [1.0417, 1.2022] | 1.1064 [1.0486, 1.1871] | 1.0680 [1.0096, 1.1732] | 1.0916 [1.0064, 1.1919] |
| DVI | 1.0669 [1.0296, 1.0977] | 1.1524 [1.0612, 1.1946] | 1.0659 [1.0232, 1.1120] | 1.1070 [1.0829, 1.1458] | 1.0902 [0.9989, 1.1444] |
| SQLite | 1.1051 [1.0502, 1.1571] | 1.0984 [1.0638, 1.1447] | 1.1242 [1.0926, 1.1822] | 1.0788 [1.0482, 1.1106] | 1.0872 [1.0635, 1.1339] |
| Geometric mean | 1.0634 | 1.0827 | 1.0442 | 1.0820 | 1.0630 |

Removing PDF from the Adjacent result changes 0.9734 to 0.9955.
The PDF interval favors the change and the SQLite point estimate
moves the other way. Retain all inputs in the main comparison.

## R251 Cross carried computations with loop grouping

Freeze Control at R242, Header at R245 and End2 at R247.
Both applies the R247 end-of-header computation before R245
groups the emitted loop blocks. The first three objects each
match their previous builds. Use the R240 archive with
`--position last`. Check that every offset exceeds its center
offset and that each digest differs. Use the alphabetical order
and R231 protocol on LZ4 with 48 trials per placement and seeds
starting at 252. All streams and 6,000 Zstd frame checks agree.

### Matched entry addresses

| Input | Header | End2 | Both |
| --- | ---: | ---: | ---: |
| dickens | 0.9862 [0.9695, 1.0045] | 0.9709 [0.9565, 0.9839] | 0.9651 [0.9495, 0.9829] |
| mozilla | 0.9770 [0.9511, 0.9924] | 0.9737 [0.9563, 0.9941] | 0.9668 [0.9440, 0.9885] |
| mr | 0.9760 [0.9270, 1.0130] | 1.0045 [0.9395, 1.0534] | 0.9933 [0.9270, 1.0332] |
| nci | 0.9682 [0.9353, 1.0217] | 0.9507 [0.9150, 0.9922] | 0.9659 [0.9312, 1.0011] |
| ooffice | 0.9508 [0.9193, 0.9956] | 1.0041 [0.9785, 1.0466] | 0.9900 [0.9512, 1.0368] |
| osdb | 0.9698 [0.9373, 0.9946] | 0.9746 [0.9548, 0.9929] | 0.9635 [0.9420, 0.9915] |
| reymont | 0.9795 [0.9640, 1.0034] | 0.9674 [0.9436, 1.0045] | 0.9743 [0.9451, 1.0046] |
| samba | 0.9978 [0.9699, 1.0420] | 0.9811 [0.9606, 1.0059] | 0.9966 [0.9639, 1.0267] |
| sao | 0.9452 [0.9129, 0.9733] | 1.0011 [0.9787, 1.0348] | 0.9195 [0.8824, 0.9519] |
| webster | 0.9778 [0.9634, 0.9978] | 0.9829 [0.9549, 1.0038] | 0.9640 [0.9384, 0.9878] |
| x-ray | 0.9250 [0.8956, 0.9664] | 0.9655 [0.9411, 1.0120] | 0.9227 [0.8915, 0.9516] |
| xml | 0.9946 [0.9693, 1.0185] | 0.9817 [0.9599, 1.0078] | 0.9753 [0.9448, 1.0003] |
| Geometric mean | 0.9704 | 0.9797 | 0.9661 |

### Natural placement against Clang

| Input | Control | Header | End2 | Both |
| --- | ---: | ---: | ---: | ---: |
| dickens | 1.0883 [1.0779, 1.1441] | 1.0891 [1.0562, 1.1090] | 1.0867 [1.0495, 1.1195] | 1.0745 [1.0421, 1.1103] |
| mozilla | 1.0510 [1.0280, 1.1041] | 1.0525 [1.0092, 1.1043] | 1.0630 [1.0025, 1.0833] | 1.0442 [0.9995, 1.0668] |
| mr | 1.2366 [1.1343, 1.3423] | 1.0481 [0.9917, 1.2032] | 1.1464 [1.0807, 1.1993] | 1.1261 [0.9833, 1.2725] |
| nci | 1.0866 [0.9957, 1.1610] | 1.0428 [1.0028, 1.1044] | 1.0009 [0.9054, 1.0900] | 1.0251 [0.9758, 1.1615] |
| ooffice | 1.0450 [0.9778, 1.1479] | 1.0007 [0.9265, 1.0829] | 1.0269 [0.9597, 1.1010] | 1.0266 [0.9845, 1.0713] |
| osdb | 1.0792 [1.0331, 1.1309] | 1.0652 [1.0120, 1.1009] | 1.0492 [1.0069, 1.1446] | 1.1045 [1.0214, 1.1475] |
| reymont | 1.0773 [1.0115, 1.1373] | 1.0750 [0.9960, 1.1180] | 1.0496 [1.0189, 1.1045] | 1.0850 [1.0293, 1.1306] |
| samba | 1.0249 [0.9719, 1.0862] | 1.0645 [0.9768, 1.1633] | 1.0240 [0.9454, 1.0835] | 1.0204 [0.9906, 1.0626] |
| sao | 1.2260 [1.1276, 1.2840] | 1.0613 [1.0242, 1.1320] | 1.1398 [1.0428, 1.1823] | 1.0995 [1.0309, 1.1902] |
| webster | 1.1341 [1.0962, 1.1720] | 1.1497 [1.0891, 1.1918] | 1.1146 [1.0719, 1.1688] | 1.1190 [1.0454, 1.1771] |
| x-ray | 1.1827 [1.0978, 1.2852] | 1.0618 [1.0098, 1.1295] | 1.1430 [1.0222, 1.2270] | 1.0871 [1.0312, 1.1717] |
| xml | 1.0946 [1.0630, 1.1352] | 1.0793 [1.0470, 1.1241] | 1.0848 [1.0260, 1.1566] | 1.0818 [1.0536, 1.1260] |
| Geometric mean | 1.1086 | 1.0653 | 1.0763 | 1.0739 |

Pairing Both directly with Header yields 0.9895. This measures
the median of paired ratios for each placement, so dividing
the two medians against Control need not give the same result.
None of the twelve direct intervals excludes one. At natural
placement Header alone takes 1.0653 times Clang and Both takes
1.0739. Preserve the simpler layout pending a stronger result.

## R252 Discover exact-width reads with related shift counts

Run `PYTHONPATH=tools python3 benchmarks/meaning/shifted_reads.py`.
Use the scalar LLVM meanings and x64 read, BMI2 and arithmetic
meanings with costs. Take two adjacent fields of equal byte
width, shift each by a zero-extended 32-bit count and fold both
into an arbitrary 64-bit accumulator. Enumerate count differences
from 0 through 63. Count addition wraps at 32 bits. Search for
one read of exactly the two fields, a register operation on that
word and the first count, and one update of the accumulator.

Check count zero as a filter. Use Z3 QF_ABV to prove equality
on both defined shift domains, for every count, accumulator,
address and memory snapshot. Flags are dead. The search cannot
authorize replacing volatile, atomic or potentially intervening
memory effects. It does not prove IR motion or machine emission.

| Field bytes | Count increment | Combined read | Register operation | Accumulator operations |
| ---: | ---: | --- | --- | --- |
| 1 | 8 | movzx2 eax | shlx | add, or, sub, xor |
| 2 | 16 | mov4 rax or mov eax | shlx | add, or, sub, xor |
| 4 | 32 | mov rax | shlx | add, or, sub, xor |

Each row has summed latency weights of 7 and three micro-ops
per form, excluding register setup. The two 32-bit spellings
count separately. No application or profile feeds this search.

### Word read checks

The x64 library previously had a merging word load and
register MOVZX. Add `movzx2 eax, [rcx + 8]` for the memory
form with a 32-bit destination. Writing EAX clears the upper
32 bits. The source is Intel SDM volume 2B, MOVZX 0F B7 /r.
LLVM 23 llvm-mca on Skylake reports latency 5 and one micro-op
for `movzwl 8(%rbx), %eax`. Record this in the library and
register the spelling as an alias in the manifest and extractor.

GNU as 2.44 matches all 64 bytes of ten new cases. A temporary
B7 to B6 mutation fails the comparison. Across x64, 118 forms
match, 15 invalid forms are rejected and 526 bytes round trip
without raw fallbacks. Eight properties cover 256 QEMU cases
and prove against the meanings with Z3. The audit detects 88
of 88 observable mutations.

### Decoder experiment

Use the R245 control before the library addition. Apply the
one-byte additive case to two reads in inflate_fast. Require
simple one-use reads in the same block through adjacent byte
pointers, with no intervening calls, side effects or other
reads. Use the alignment of the first load for the combined
word. Early issues the load at the first byte and computes
the sum at the first add. Late uses the second load and final
add positions. Compare zlib using R231 with 80 trials per
placement and seeds starting at 253. The streams and 4,500
Zstd frame comparisons agree.

### Matched entry addresses

| Input | Early | Late |
| --- | ---: | ---: |
| Source | 1.0014 [0.9887, 1.0190] | 0.9908 [0.9808, 1.0050] |
| Code | 0.9857 [0.9748, 1.0070] | 0.9970 [0.9846, 1.0204] |
| PDF | 1.0077 [0.9894, 1.0243] | 1.0078 [0.9851, 1.0301] |
| Periodic | 1.0244 [1.0043, 1.0477] | 1.0235 [1.0007, 1.0403] |
| DVI | 1.0035 [0.9910, 1.0141] | 0.9986 [0.9833, 1.0094] |
| SQLite | 1.0090 [0.9985, 1.0214] | 0.9962 [0.9839, 1.0082] |
| Geometric mean | 1.0052 | 1.0023 |

### Natural placement against Clang

| Input | Control | Early | Late |
| --- | ---: | ---: | ---: |
| Source | 1.0407 [0.9843, 1.1139] | 1.0539 [1.0176, 1.0805] | 1.0255 [0.9991, 1.0604] |
| Code | 1.0512 [0.9955, 1.0908] | 1.0570 [1.0384, 1.0819] | 1.0249 [0.9688, 1.0763] |
| PDF | 1.1055 [1.0234, 1.1383] | 1.1289 [1.0631, 1.1859] | 1.0996 [1.0493, 1.1376] |
| Periodic | 0.9561 [0.9384, 0.9775] | 0.9619 [0.9375, 0.9962] | 1.0077 [0.9714, 1.0300] |
| DVI | 1.0223 [1.0030, 1.0545] | 1.0504 [0.9986, 1.0810] | 1.0429 [1.0131, 1.0657] |
| SQLite | 1.0039 [0.9805, 1.0247] | 1.0020 [0.9920, 1.0316] | 1.0104 [0.9783, 1.0337] |
| Geometric mean | 1.0289 | 1.0411 | 1.0347 |

Both variants save 64 static bytes, but both take over 2% longer
on Periodic. Their matched means are 1.0052 and 1.0023.

### Integration checks

Regenerate the query expectations from Python after adding the
rule. The existing updates are source lines and one internal
variable number. Include a new R12 SIB addressing example.
All five ports and the reference byte checks agree on 168 of
168 query answers. The platform port target and LLVM object
suite pass. The x64, AArch64, RV64 and Wasm core hashes match
the pre-change files.

The first full run stopped at the RV64 oracle with QEMU
10.0.13. QEMU 8.2.2 passed the same RV64 checks, including
187 fault cases. The full rerun with that emulator and all
five ports was pending at publication.

## R253 Separate scaled addresses for two consumers of a table entry

Use the R245 compiler. Find loop reads from a shared address
with one variable index scaled by two, four or eight. Require
simple byte reads of the second and then first bytes, with
remaining consumers in other blocks. Four cases occur in
inflate_fast and 52 in two HUF decompression functions.

High clones the address for the second byte. Low clones it for
the first. Both clones it for each read. DelayHigh also sinks
the original address to the first-byte read and DelayBoth sinks
it past that read. Do not change the load order. The new GEPs
let the emitter fold an index into a memory instruction. They
also lengthen the lifetime of the input registers.

Use 48 trials per placement, seeds starting at 254, and the
R231 inputs. Check the streams on all three codecs and 9,000
Zstd frames separately. The first three timing columns use
ratios against Control at matched entries. The last column is
the natural Zstd ratio to Clang. Build samples in this run
include only the placement harness measurements.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| High | 428.8 | 1.0017 | 0.9942 | 0.9916 | 1.0623 |
| Low | 421.8 | 0.9981 | 0.9935 | 0.9851 | 1.0652 |
| Both | 410.5 | 1.0076 | 0.9964 | 0.9927 | 1.0735 |
| DelayHigh | 414.9 | 1.0084 | 0.9984 | 0.9887 | 1.0649 |
| DelayBoth | 408.8 | 1.0068 | 0.9934 | 0.9910 | 1.0811 |

The median of the six control build medians was 422.8 ms.

### Zstd

| Input | High | Low | Both | DelayHigh | DelayBoth |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0006 [0.9850, 1.0146] | 1.0095 [0.9936, 1.0264] | 1.0170 [0.9996, 1.0286] | 1.0145 [0.9998, 1.0284] | 1.0065 [0.9954, 1.0263] |
| Code | 1.0028 [0.9898, 1.0194] | 1.0052 [0.9839, 1.0181] | 1.0026 [0.9853, 1.0198] | 0.9995 [0.9904, 1.0072] | 1.0059 [0.9937, 1.0356] |
| PDF | 0.9854 [0.9667, 1.0033] | 0.9883 [0.9659, 1.0081] | 1.0004 [0.9748, 1.0314] | 0.9828 [0.9642, 1.0057] | 1.0011 [0.9790, 1.0170] |
| Periodic | 1.0150 [0.9760, 1.0567] | 0.9796 [0.9248, 1.0351] | 1.0199 [0.9824, 1.0558] | 1.0462 [0.9929, 1.0978] | 1.0198 [0.9705, 1.0697] |
| DVI | 1.0136 [0.9999, 1.0288] | 1.0045 [0.9913, 1.0187] | 1.0032 [0.9871, 1.0153] | 1.0040 [0.9903, 1.0149] | 1.0089 [0.9940, 1.0262] |
| SQLite | 0.9929 [0.9758, 1.0122] | 1.0018 [0.9898, 1.0147] | 1.0028 [0.9870, 1.0277] | 1.0045 [0.9912, 1.0161] | 0.9988 [0.9872, 1.0111] |

### LZ4

| Input | High | Low | Both | DelayHigh | DelayBoth |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9957 [0.9742, 1.0067] | 0.9871 [0.9666, 1.0037] | 1.0003 [0.9836, 1.0152] | 0.9912 [0.9677, 1.0087] | 0.9963 [0.9777, 1.0138] |
| Code | 0.9817 [0.9618, 1.0062] | 0.9920 [0.9708, 1.0169] | 0.9952 [0.9725, 1.0184] | 0.9896 [0.9645, 1.0074] | 0.9814 [0.9647, 1.0006] |
| PDF | 0.9802 [0.9633, 1.0074] | 1.0025 [0.9823, 1.0236] | 0.9887 [0.9607, 1.0251] | 1.0264 [0.9789, 1.0538] | 0.9825 [0.9501, 1.0088] |
| Periodic | 1.0059 [0.9429, 1.0514] | 0.9711 [0.9320, 1.0155] | 0.9900 [0.9435, 1.0489] | 0.9728 [0.9362, 1.0336] | 1.0092 [0.9670, 1.0640] |
| DVI | 1.0120 [0.9857, 1.0334] | 1.0077 [0.9838, 1.0253] | 1.0040 [0.9847, 1.0133] | 1.0072 [0.9852, 1.0198] | 1.0012 [0.9864, 1.0205] |
| SQLite | 0.9902 [0.9708, 1.0086] | 1.0011 [0.9812, 1.0115] | 1.0001 [0.9772, 1.0103] | 1.0040 [0.9746, 1.0253] | 0.9899 [0.9744, 1.0078] |

### zlib

| Input | High | Low | Both | DelayHigh | DelayBoth |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9832 [0.9696, 1.0011] | 0.9965 [0.9858, 1.0153] | 0.9877 [0.9733, 1.0041] | 0.9843 [0.9751, 1.0002] | 0.9916 [0.9794, 1.0101] |
| Code | 0.9848 [0.9608, 1.0051] | 0.9860 [0.9652, 1.0023] | 0.9953 [0.9813, 1.0107] | 0.9893 [0.9713, 1.0112] | 0.9991 [0.9868, 1.0142] |
| PDF | 0.9485 [0.9249, 0.9737] | 0.9663 [0.9504, 0.9839] | 0.9607 [0.9400, 0.9740] | 0.9781 [0.9481, 1.0003] | 0.9540 [0.9340, 0.9693] |
| Periodic | 1.0217 [0.9819, 1.0677] | 0.9664 [0.9179, 1.0102] | 1.0175 [0.9624, 1.0610] | 0.9989 [0.9534, 1.0496] | 0.9993 [0.9480, 1.0454] |
| DVI | 1.0099 [0.9890, 1.0299] | 0.9946 [0.9793, 1.0071] | 0.9900 [0.9799, 1.0045] | 0.9879 [0.9749, 1.0005] | 0.9995 [0.9841, 1.0142] |
| SQLite | 1.0033 [0.9857, 1.0205] | 1.0011 [0.9825, 1.0216] | 1.0059 [0.9905, 1.0213] | 0.9937 [0.9786, 1.0076] | 1.0036 [0.9833, 1.0209] |

Low increases static function bytes from 855,230 to 855,483.
On zlib its only individual interval entirely below one is
PDF. With no matching sites, LZ4 serves as a noise check.
Do not subtract its timing difference from zlib or attribute
that difference to the compiler.

## R254 Repeat the two-iteration cycle on Silesia

Use the R240 center samples and frozen R250 objects. Run the
same LZ4 checks with 80 trials per placement and seeds starting
at 255. Chain and Adjacent use identical IR. Adjacent places
two header, side and latch groups next to one another. The
original Control already uses the R245 layout for one group.
All stream checks passed.

### Matched entry addresses

| Input | Chain | Adjacent |
| --- | ---: | ---: |
| dickens | 0.9949 [0.9724, 1.0143] | 0.9913 [0.9760, 1.0058] |
| mozilla | 0.9777 [0.9586, 0.9972] | 0.9716 [0.9515, 0.9921] |
| mr | 0.9756 [0.9637, 0.9852] | 0.9576 [0.9477, 0.9740] |
| nci | 1.0124 [1.0021, 1.0256] | 0.9939 [0.9843, 1.0039] |
| ooffice | 0.9890 [0.9758, 1.0014] | 0.9710 [0.9571, 0.9799] |
| osdb | 0.9979 [0.9885, 1.0103] | 0.9749 [0.9694, 0.9883] |
| reymont | 1.0004 [0.9919, 1.0099] | 0.9990 [0.9868, 1.0089] |
| samba | 0.9931 [0.9696, 1.0110] | 0.9985 [0.9879, 1.0095] |
| sao | 0.9852 [0.9693, 1.0022] | 0.9481 [0.9347, 0.9598] |
| webster | 1.0121 [0.9956, 1.0212] | 1.0014 [0.9920, 1.0116] |
| x-ray | 0.9955 [0.9767, 1.0182] | 0.7543 [0.7419, 0.7701] |
| xml | 1.0156 [1.0012, 1.0304] | 1.0213 [1.0031, 1.0389] |
| Geometric mean | 0.9957 | 0.9626 |

### Natural placement against Clang

| Input | Control | Chain | Adjacent |
| --- | ---: | ---: | ---: |
| dickens | 1.1277 [1.0690, 1.1937] | 1.1136 [1.0721, 1.1913] | 1.1091 [1.0839, 1.1537] |
| mozilla | 1.0602 [1.0347, 1.1761] | 1.0904 [1.0347, 1.1522] | 1.0681 [0.9839, 1.1321] |
| mr | 1.0787 [1.0540, 1.0941] | 1.0906 [1.0605, 1.1205] | 1.0549 [1.0142, 1.0718] |
| nci | 1.0549 [1.0362, 1.0703] | 1.0761 [1.0541, 1.1094] | 1.0856 [1.0515, 1.1221] |
| ooffice | 1.1307 [1.1100, 1.1524] | 1.1474 [1.1035, 1.1682] | 1.0945 [1.0648, 1.1175] |
| osdb | 1.0797 [1.0534, 1.1166] | 1.0819 [1.0588, 1.0954] | 1.0561 [1.0387, 1.0973] |
| reymont | 1.0709 [1.0570, 1.0940] | 1.0753 [1.0540, 1.0950] | 1.0737 [1.0539, 1.0921] |
| samba | 1.0434 [1.0291, 1.0771] | 1.0800 [1.0497, 1.0953] | 1.0826 [1.0469, 1.1017] |
| sao | 1.0849 [1.0615, 1.1205] | 1.1229 [1.1028, 1.1508] | 1.0123 [0.9702, 1.0298] |
| webster | 1.0624 [1.0375, 1.0952] | 1.0801 [1.0625, 1.1046] | 1.0773 [1.0535, 1.0916] |
| x-ray | 1.0621 [1.0378, 1.0933] | 1.1584 [1.1076, 1.2138] | 0.7864 [0.7594, 0.8298] |
| xml | 0.9912 [0.9736, 1.0222] | 1.0208 [0.9934, 1.0690] | 1.0423 [0.9959, 1.0845] |
| Geometric mean | 1.0700 | 1.0942 | 1.0415 |

Six of twelve individual intervals favor Adjacent and one
favors Control. For sensitivity, dropping x-ray changes the
matched mean from 0.9626 to about 0.9842. Include x-ray in
the primary estimate. Natural time against Clang moves from
1.0700 to 1.0415. This is the second input set where the
largest gain comes from a single file.

## R255 Separate loop alignment from invariant residency

Repeat the R241 test on the R245 compiler. Cross Cache (load
the invariant into RAX on external edges of the header and
latch pair) with three choices for the one eligible cycle in
`longest_match`. Control and Cache align the header. Align and
Both move the alignment to the latch. Skip and SkipCache omit
it for this header. Both and SkipCache also reserve RAX.

Use the six R225 inputs, 64 trials per placement and seeds
starting at 256. Verify the three streams and 9,000 Zstd frames
across the six variants. Time zlib alone. Ratios below one
favor the column. Brackets show paired 95% bootstrap intervals.

### Matched entry addresses

| Input | Cache | Align | Both | Skip | SkipCache |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9776 [0.9598, 0.9934] | 1.0001 [0.9833, 1.0243] | 0.9797 [0.9573, 1.0008] | 0.9836 [0.9638, 0.9995] | 0.9940 [0.9753, 1.0173] |
| Code | 0.9912 [0.9715, 1.0052] | 0.9983 [0.9788, 1.0130] | 0.9980 [0.9761, 1.0095] | 0.9978 [0.9786, 1.0153] | 0.9850 [0.9684, 1.0081] |
| PDF | 1.0122 [0.9962, 1.0263] | 1.0045 [0.9918, 1.0196] | 1.0032 [0.9938, 1.0139] | 0.9953 [0.9857, 1.0172] | 0.9993 [0.9854, 1.0254] |
| Periodic | 0.9974 [0.9843, 1.0128] | 0.9865 [0.9758, 1.0048] | 1.0022 [0.9887, 1.0173] | 1.0031 [0.9870, 1.0135] | 1.0126 [0.9915, 1.0209] |
| DVI | 1.0029 [0.9894, 1.0142] | 1.0130 [1.0044, 1.0310] | 0.9956 [0.9839, 1.0043] | 1.0025 [0.9919, 1.0221] | 1.0006 [0.9884, 1.0160] |
| SQLite | 0.9886 [0.9736, 1.0039] | 1.0077 [0.9938, 1.0251] | 0.9927 [0.9812, 1.0031] | 0.9918 [0.9784, 1.0088] | 0.9927 [0.9777, 1.0080] |
| Geometric mean | 0.9949 | 1.0016 | 0.9952 | 0.9957 | 0.9973 |

### Natural placement against Clang

| Input | Control | Cache | Align | Both | Skip | SkipCache |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0111 [0.9836, 1.0432] | 1.0178 [0.9871, 1.0482] | 1.0326 [0.9916, 1.0695] | 0.9744 [0.9533, 1.0051] | 1.0075 [0.9685, 1.0376] | 1.0247 [0.9742, 1.0845] |
| Code | 1.0307 [1.0003, 1.0763] | 0.9972 [0.9823, 1.0270] | 1.0344 [0.9859, 1.0789] | 1.0255 [0.9889, 1.0653] | 1.0105 [0.9895, 1.0624] | 1.0357 [1.0147, 1.0747] |
| PDF | 1.1238 [1.0749, 1.1535] | 1.1150 [1.0850, 1.1515] | 1.1329 [1.1022, 1.1587] | 1.1222 [1.0975, 1.1502] | 1.1150 [1.0684, 1.1431] | 1.1519 [1.1008, 1.1649] |
| Periodic | 1.0045 [0.9804, 1.0273] | 0.9921 [0.9619, 1.0212] | 0.9819 [0.9699, 1.0155] | 0.9820 [0.9624, 1.0101] | 0.9841 [0.9744, 1.0007] | 1.0015 [0.9678, 1.0226] |
| DVI | 0.9992 [0.9698, 1.0528] | 1.0222 [0.9867, 1.0485] | 1.0026 [0.9770, 1.0518] | 1.0178 [0.9759, 1.0397] | 0.9948 [0.9739, 1.0065] | 1.0299 [0.9826, 1.0483] |
| SQLite | 1.0101 [0.9754, 1.0586] | 1.0279 [1.0049, 1.0467] | 1.0256 [0.9919, 1.0564] | 1.0320 [1.0076, 1.0618] | 1.0159 [0.9758, 1.0365] | 1.0048 [0.9887, 1.0384] |
| Geometric mean | 1.0290 | 1.0279 | 1.0340 | 1.0245 | 1.0204 | 1.0402 |

Cache helps on Source, as does Skip with the ordinary stack
operand. No other matched interval favors a change. Moving
alignment to the latch costs time on DVI. Even the ranking of
SkipCache changes between natural and matched placement.

## R256 Schedule reads around a selected pointer

Start at R245. Find an inline pointer choice followed by a
simple load used once in an equality test. Swap interchanges
that read with the following independent load of the other
operand. Trunc moves the other operand's single-use truncation
to just before the selected read. GEP delays the address
immediately preceding the choice to the same point when all
users are in other blocks. Try the three switches independently
and together. Only `ZSTD_compressBlock_doubleFast` changes.
There are four read pairs, one truncation and one address.

Check output against Clang on all three codecs and compare
12,000 Zstd frames. Time Zstd with the six R225 inputs, 80
trials per placement and seeds starting at 257. Brackets show
paired 95% bootstrap intervals without a multiple-test adjustment.

### Matched entry addresses

| Input | Swap | Trunc | SwapTrunc | GEP | SwapGEP | TruncGEP | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0043 [0.9931, 1.0124] | 1.0034 [0.9960, 1.0131] | 1.0060 [0.9918, 1.0205] | 0.9941 [0.9859, 1.0035] | 0.9935 [0.9824, 1.0017] | 1.0010 [0.9894, 1.0115] | 0.9999 [0.9881, 1.0101] |
| Code | 1.0050 [0.9958, 1.0128] | 1.0101 [0.9997, 1.0173] | 1.0094 [1.0000, 1.0177] | 1.0027 [0.9932, 1.0094] | 0.9970 [0.9890, 1.0057] | 1.0040 [0.9962, 1.0098] | 1.0039 [0.9921, 1.0131] |
| PDF | 1.0076 [0.9971, 1.0156] | 1.0188 [1.0057, 1.0301] | 1.0138 [1.0023, 1.0263] | 0.9986 [0.9850, 1.0103] | 0.9954 [0.9840, 1.0048] | 0.9933 [0.9849, 1.0059] | 1.0019 [0.9897, 1.0126] |
| Periodic | 1.0012 [0.9853, 1.0105] | 1.0022 [0.9904, 1.0139] | 1.0015 [0.9884, 1.0160] | 0.9911 [0.9785, 1.0038] | 0.9956 [0.9855, 1.0066] | 0.9980 [0.9852, 1.0114] | 0.9882 [0.9768, 1.0042] |
| DVI | 0.9970 [0.9891, 1.0069] | 1.0054 [0.9983, 1.0123] | 1.0045 [0.9990, 1.0149] | 1.0009 [0.9934, 1.0077] | 0.9971 [0.9895, 1.0077] | 0.9969 [0.9884, 1.0073] | 0.9994 [0.9890, 1.0073] |
| SQLite | 0.9919 [0.9803, 1.0020] | 0.9997 [0.9905, 1.0072] | 0.9911 [0.9803, 1.0034] | 0.9919 [0.9827, 0.9987] | 0.9907 [0.9814, 0.9964] | 0.9916 [0.9814, 0.9999] | 0.9861 [0.9767, 0.9974] |
| Geometric mean | 1.0012 | 1.0066 | 1.0043 | 0.9965 | 0.9949 | 0.9975 | 0.9965 |

### Natural placement against Clang

| Input | Control | Swap | Trunc | SwapTrunc | GEP | SwapGEP | TruncGEP | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0778 [1.0557, 1.0927] | 1.0593 [1.0509, 1.0728] | 1.0762 [1.0515, 1.0900] | 1.0837 [1.0640, 1.1110] | 1.0756 [1.0543, 1.1138] | 1.0633 [1.0417, 1.1025] | 1.0749 [1.0551, 1.0925] | 1.0672 [1.0542, 1.0824] |
| Code | 1.0847 [1.0670, 1.1053] | 1.0892 [1.0795, 1.1087] | 1.0987 [1.0897, 1.1182] | 1.0991 [1.0885, 1.1165] | 1.0788 [1.0695, 1.0891] | 1.0876 [1.0690, 1.0961] | 1.0833 [1.0662, 1.0945] | 1.0900 [1.0718, 1.1059] |
| PDF | 1.0841 [1.0507, 1.1044] | 1.0589 [1.0418, 1.0888] | 1.0771 [1.0588, 1.0920] | 1.0896 [1.0669, 1.1013] | 1.0725 [1.0549, 1.0952] | 1.0728 [1.0456, 1.1125] | 1.0658 [1.0493, 1.0823] | 1.0625 [1.0429, 1.0969] |
| Periodic | 1.0636 [1.0438, 1.0892] | 1.0578 [1.0346, 1.0874] | 1.0762 [1.0502, 1.0988] | 1.0869 [1.0458, 1.1191] | 1.0806 [1.0482, 1.0989] | 1.0588 [1.0380, 1.0873] | 1.0677 [1.0375, 1.0982] | 1.0746 [1.0251, 1.1084] |
| DVI | 1.0714 [1.0432, 1.0975] | 1.0662 [1.0423, 1.0888] | 1.0749 [1.0563, 1.0933] | 1.0738 [1.0586, 1.0925] | 1.0640 [1.0398, 1.0938] | 1.0549 [1.0393, 1.0800] | 1.0743 [1.0521, 1.0940] | 1.0710 [1.0521, 1.0889] |
| SQLite | 1.0555 [1.0435, 1.0714] | 1.0605 [1.0407, 1.0755] | 1.0720 [1.0546, 1.0809] | 1.0581 [1.0437, 1.0767] | 1.0538 [1.0325, 1.0708] | 1.0505 [1.0411, 1.0805] | 1.0548 [1.0418, 1.0630] | 1.0608 [1.0425, 1.0703] |
| Geometric mean | 1.0728 | 1.0653 | 1.0792 | 1.0818 | 1.0708 | 1.0646 | 1.0701 | 1.0710 |

All four GEP variants favor the change on SQLite. On PDF the
two versions that delay the truncation without delaying the
address lose time. The most favorable matched mean, 0.9949,
comes from SwapGEP. Its natural ratio to Clang is 1.0646,
close to 1.0653 for Swap alone.

## R257 Repeat indexed low byte reads on twelve inputs

Use the first 256 KiB of each Silesia file from R249.
Repeat R253 Control versus Low at the same function addresses
with 64 trials per placement, seeds starting at 258. Check
the three codec streams against Clang and time zlib alone.
Hold the compiler fixed. Only the inputs and timing sample
differ from the two corresponding R253 variants.

### Matched entry addresses

| Input | Low |
| --- | ---: |
| dickens | 0.9956 [0.9878, 1.0029] |
| mozilla | 0.9767 [0.9680, 0.9905] |
| mr | 0.9939 [0.9837, 1.0040] |
| nci | 1.0113 [0.9969, 1.0203] |
| ooffice | 0.9957 [0.9859, 1.0087] |
| osdb | 0.9885 [0.9812, 1.0013] |
| reymont | 1.0029 [0.9924, 1.0128] |
| samba | 0.9816 [0.9569, 1.0054] |
| sao | 0.9995 [0.9882, 1.0152] |
| webster | 0.9836 [0.9630, 0.9964] |
| x-ray | 0.9744 [0.9577, 0.9899] |
| xml | 1.0086 [0.9904, 1.0221] |
| Geometric mean | 0.9926 |

### Natural placement against Clang

| Input | Control | Low |
| --- | ---: | ---: |
| dickens | 1.0238 [0.9997, 1.0505] | 1.0157 [0.9779, 1.0446] |
| mozilla | 1.0423 [1.0155, 1.0622] | 1.0335 [1.0057, 1.0633] |
| mr | 0.9969 [0.9735, 1.0144] | 0.9833 [0.9655, 1.0042] |
| nci | 0.9793 [0.9648, 1.0048] | 0.9914 [0.9569, 1.0023] |
| ooffice | 1.0681 [1.0459, 1.0997] | 1.0652 [1.0420, 1.0896] |
| osdb | 1.0656 [1.0391, 1.0842] | 1.0256 [1.0078, 1.0568] |
| reymont | 0.9977 [0.9647, 1.0304] | 1.0087 [0.9804, 1.0385] |
| samba | 1.1187 [1.0381, 1.1499] | 1.0711 [1.0167, 1.1095] |
| sao | 1.0155 [0.9784, 1.0599] | 1.0163 [0.9874, 1.0759] |
| webster | 1.0202 [0.9885, 1.0489] | 0.9881 [0.9651, 1.0126] |
| x-ray | 1.0860 [1.0390, 1.1322] | 1.0566 [1.0216, 1.0900] |
| xml | 0.9141 [0.8849, 0.9594] | 0.8991 [0.8834, 0.9459] |
| Geometric mean | 1.0260 | 1.0119 |

Low wins on nine files by point estimate. The paired 95%
intervals exclude one on mozilla, webster and x-ray. The
natural-placement improvement looks larger. The matching
protocol gives the more conservative estimate.

## R258 Pair two loop visits while preserving early exits

Run the R245 command with `--pair-cycles` immediately after
`--chain-blocks`. See the [layout options](../../docs/LLVM.md#chain-loop-blocks)
for the restrictions. The two modes share the same test
for an unweighted three-block triangle. Pairing also requires
a private exit, a restricted instruction set and no changing
outputs on the latch exit. It stops after eight copies per
function. Check each exported value at the actual use edge.
Rebuild dominance after each copy and verify the modified
function before continuing with loop optimization.

### Correctness

The new loop test found a bug in the initial prototype. When
two phis swapped values, redirecting uses of the second also
redirected an input of a newly created exit phi. The verifier
caught this dominance violation. Now the pass installs all
exit inputs after redirecting the original uses. The test
compares both the result and memory for six functions on
16,384 inputs each with and without pairing. It covers a
swap, both exit paths, a shared invariant exit, volatile
reads, size optimization, explicit weights, a changing
latch output and a phi at the join.

The test passed against Clang under QEMU with LLVM 18 and 23.
The object suite passed. In normal and placement builds the
opening module produced the R245 bytes by default and the
R250 Adjacent bytes when requested. Fourteen cycles changed.
All 3,000 Zstd frame comparisons and the stream checks passed.

### LZ4 on Silesia prefixes

Use the R249 inputs and the R257 timing protocol, with seeds
starting at 259. Eight of twelve paired 95% intervals favor
the change and one favors Control. Removing x-ray changes the
matched mean to 0.9834.

### Matched entry addresses

| Input | Adjacent |
| --- | ---: |
| dickens | 0.9788 [0.9592, 0.9952] |
| mozilla | 0.9699 [0.9450, 0.9882] |
| mr | 0.9866 [0.9715, 1.0006] |
| nci | 1.0156 [0.9998, 1.0323] |
| ooffice | 0.9727 [0.9597, 0.9836] |
| osdb | 0.9806 [0.9657, 0.9949] |
| reymont | 0.9988 [0.9857, 1.0123] |
| samba | 0.9714 [0.9618, 0.9863] |
| sao | 0.9317 [0.9212, 0.9423] |
| webster | 0.9884 [0.9772, 0.9990] |
| x-ray | 0.9084 [0.8821, 0.9268] |
| xml | 1.0266 [1.0119, 1.0401] |
| Geometric mean | 0.9770 |

### Natural placement against Clang

| Input | Control | Adjacent |
| --- | ---: | ---: |
| dickens | 1.0905 [1.0680, 1.1272] | 1.0680 [1.0481, 1.0910] |
| mozilla | 1.0458 [1.0141, 1.1044] | 1.0116 [0.9911, 1.0340] |
| mr | 1.0750 [1.0363, 1.0924] | 1.0536 [1.0341, 1.1055] |
| nci | 1.0412 [1.0252, 1.0677] | 1.0530 [1.0165, 1.0932] |
| ooffice | 1.0993 [1.0733, 1.1196] | 1.0838 [1.0640, 1.1116] |
| osdb | 1.0701 [1.0347, 1.1120] | 1.0780 [1.0560, 1.1000] |
| reymont | 1.0814 [1.0599, 1.1110] | 1.0771 [1.0545, 1.1048] |
| samba | 1.0701 [1.0365, 1.0998] | 1.0401 [0.9974, 1.0619] |
| sao | 1.1096 [1.0648, 1.1321] | 1.0250 [1.0097, 1.0446] |
| webster | 1.1049 [1.0764, 1.1241] | 1.0799 [1.0606, 1.1131] |
| x-ray | 1.0402 [1.0190, 1.0847] | 0.9106 [0.8784, 0.9268] |
| xml | 1.0373 [1.0224, 1.0637] | 1.0684 [1.0463, 1.0958] |
| Geometric mean | 1.0718 | 1.0447 |

### Compilation

Run 48 pairs against the R245 executable, verifying both
object digests, using [compile_pairs.py](compile_pairs.py).
With a shared CPU the ratio is 0.9968 [0.9803, 1.0233].
On a separate logical CPU, seed 1258, medians are 567.3 and
580.9 ms and the paired ratio is 1.0316 [0.9925, 1.0647].
Other tests were running on the machine. Neither interval
establishes a change. Repeat against Clang with the release
comparison.

## R259 Compare two, three and four loop visits

Use the R258 eligibility and extend the substitution map by
one visit at a time. Each visit uses the preceding visit's
complete set of backedge operands. Each copy retains both
exit checks. The verifier caught an early draft that copied
an already redirected branch. Now the original latch changes
only after every copy is complete. All three lengths matched
Clang in the R258 loop tests. The pair object matched R258
exactly. All streams and 6,000 Zstd frame comparisons passed.

Run the six inputs with 64 LZ4 trials per placement starting
at seed 260. The total function bytes are 855,230 for Control,
856,964 for Pair, 859,340 for Triple and 861,377 for Quad.
The longer copies also move a later Zstd function. Its size
difference comes from padding. It does not run in this timing
comparison.

### Matched entry addresses

| Input | Pair | Triple | Quad |
| --- | ---: | ---: | ---: |
| Source | 1.0023 [0.9894, 1.0158] | 1.0069 [0.9969, 1.0158] | 1.0089 [0.9946, 1.0205] |
| Code | 1.0008 [0.9871, 1.0126] | 1.0037 [0.9841, 1.0142] | 1.0016 [0.9884, 1.0202] |
| PDF | 0.8408 [0.8208, 0.8658] | 0.8725 [0.8506, 0.8917] | 0.8515 [0.8342, 0.8749] |
| Periodic | 1.0200 [1.0031, 1.0333] | 0.9966 [0.9810, 1.0097] | 1.0082 [0.9895, 1.0222] |
| DVI | 0.9862 [0.9764, 0.9959] | 0.9933 [0.9789, 1.0044] | 1.0014 [0.9891, 1.0151] |
| SQLite | 1.0061 [0.9888, 1.0185] | 1.0026 [0.9896, 1.0182] | 1.0172 [1.0035, 1.0284] |
| Geometric mean | 0.9740 | 0.9780 | 0.9796 |

### Natural placement against Clang

| Input | Control | Pair | Triple | Quad |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.1063 [1.0877, 1.1217] | 1.0844 [1.0631, 1.1070] | 1.1035 [1.0754, 1.1270] | 1.1186 [1.0888, 1.1406] |
| Code | 1.1057 [1.0838, 1.1504] | 1.1124 [1.0676, 1.1478] | 1.1226 [1.1077, 1.1433] | 1.1219 [1.0951, 1.1324] |
| PDF | 1.0126 [0.9881, 1.0476] | 0.8627 [0.8218, 0.8996] | 0.8911 [0.8353, 0.9227] | 0.7898 [0.7642, 0.8141] |
| Periodic | 1.0933 [1.0651, 1.1222] | 1.0776 [1.0472, 1.1057] | 1.0643 [1.0314, 1.0871] | 1.0556 [1.0198, 1.0984] |
| DVI | 1.0815 [1.0621, 1.1127] | 1.0970 [1.0721, 1.1409] | 1.0996 [1.0735, 1.1260] | 1.1089 [1.0633, 1.1374] |
| SQLite | 1.0758 [1.0462, 1.1074] | 1.0817 [1.0536, 1.1250] | 1.0793 [1.0445, 1.1131] | 1.0894 [1.0595, 1.1057] |
| Geometric mean | 1.0787 | 1.0488 | 1.0570 | 1.0398 |

Periodic regresses for Pair and SQLite for Quad. The PDF
intervals exclude one for all three. The apparent advantage
of Quad at natural placement does not survive matching.

## R260 Schedule the inputs of related variable shifts

Use the seven R245 switches. Before bitstream selection, split
loop blocks of up to 320 instructions at stores, non-simple
loads, division, control flow and calls other than the BMI low
field intrinsic. In each straight-line window containing at
least two variable logical right shifts, walk the operands
of their counts. Require at least six distinct instructions
in the combined graph.

Late visits the window backwards and moves byte loads,
extensions and addresses to the first user when all users
are in the window. Early moves count dependencies to the
front in original order. Both applies Early and delays the
remaining inputs. This test must run before bitstream marking
because the markers replace the shift instructions.

Late moves 18 instructions across two windows. Early moves 778
across 28. Both moves five more but produces the Early object
byte for byte. Check 6,000 Zstd frames and compare streams.
Time the three distinct objects on the six R225 inputs with
64 trials per placement, seeds starting at 261.

| Policy | Function bytes | Executed instructions | Stack operand delta | Copy delta | LEA delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control | 855,230 | 79,623,376 | 0 | 0 | 0 |
| Late | 855,230 | 79,623,376 | 0 | 0 | 0 |
| Early | 857,302 | 82,289,577 | +2,886,638 | +294,476 | −263,689 |

### Matched entry addresses

| Input | Late | Early |
| --- | ---: | ---: |
| Source | 0.9998 [0.9936, 1.0063] | 1.0142 [1.0085, 1.0211] |
| Code | 1.0032 [0.9969, 1.0110] | 1.0206 [1.0139, 1.0272] |
| PDF | 0.9992 [0.9889, 1.0131] | 1.0056 [0.9904, 1.0144] |
| Periodic | 1.0034 [0.9889, 1.0144] | 1.0354 [1.0188, 1.0508] |
| DVI | 0.9972 [0.9917, 1.0044] | 1.0119 [1.0065, 1.0165] |
| SQLite | 0.9952 [0.9863, 1.0077] | 1.0170 [1.0034, 1.0247] |
| Geometric mean | 0.9996 | 1.0174 |

### Natural placement against Clang

| Input | Control | Late | Early |
| --- | ---: | ---: | ---: |
| Source | 1.0668 [1.0522, 1.0738] | 1.0506 [1.0425, 1.0680] | 1.0962 [1.0788, 1.1042] |
| Code | 1.1047 [1.0851, 1.1107] | 1.0995 [1.0828, 1.1166] | 1.1123 [1.0914, 1.1321] |
| PDF | 1.0606 [1.0437, 1.0844] | 1.0667 [1.0182, 1.0901] | 1.0820 [1.0518, 1.1173] |
| Periodic | 1.0693 [1.0390, 1.0970] | 1.0851 [1.0542, 1.1015] | 1.0878 [1.0601, 1.1154] |
| DVI | 1.0714 [1.0493, 1.0855] | 1.0703 [1.0545, 1.0982] | 1.0938 [1.0782, 1.1127] |
| SQLite | 1.0501 [1.0304, 1.0792] | 1.0510 [1.0370, 1.0775] | 1.0671 [1.0524, 1.1044] |
| Geometric mean | 1.0704 | 1.0704 | 1.0898 |

With Early, the encoder alone adds 1,324,642 stack operands.
Five of six matched intervals show a slowdown. All six Late
intervals include one.

## R261 Compare the paired loop compiler with Clang on both releases

Repeat R248 with R258 and `--pair-cycles` immediately after
`--chain-blocks`. Run [matched.py](matched.py) for 64 trials
per placement, seeds 261 and 1,261. Check all 641 and 646
function entry addresses for the four placements and compare
streams before timing. Each cell gives Fiat time divided by
Clang time with a paired 95% bootstrap interval.

| Release | Input | LZ4 | zlib | Zstd |
| --- | --- | ---: | ---: | ---: |
| 1.5.7 | periodic | 1.0827 [1.0611, 1.0969] | 0.9905 [0.9801, 1.0150] | 1.0814 [1.0570, 1.0956] |
| 1.5.7 | Source | 1.0989 [1.0860, 1.1079] | 1.0414 [1.0331, 1.0538] | 1.0586 [1.0484, 1.0654] |
| 1.5.7 | SQLite | 1.0795 [1.0713, 1.0905] | 1.0379 [1.0277, 1.0529] | 1.0560 [1.0472, 1.0622] |
| 1.5.7 | PDF | 0.8800 [0.8683, 0.8983] | 1.1093 [1.1008, 1.1255] | 1.0732 [1.0613, 1.0851] |
| 1.5.7 | DVI | 1.0892 [1.0794, 1.0996] | 1.0484 [1.0404, 1.0546] | 1.0696 [1.0616, 1.0805] |
| 1.5.7 | Code | 1.0882 [1.0781, 1.0987] | 1.0587 [1.0487, 1.0654] | 1.0953 [1.0872, 1.1041] |
| 1.5.7 | Geometric mean | 1.0499 | 1.0471 | 1.0723 |
| 1.6.0 | periodic | 1.0772 [1.0607, 1.0914] | 0.9859 [0.9754, 1.0002] | 1.0913 [1.0827, 1.1032] |
| 1.6.0 | Source | 1.0871 [1.0812, 1.0914] | 1.0418 [1.0339, 1.0462] | 1.0796 [1.0716, 1.0854] |
| 1.6.0 | SQLite | 1.0770 [1.0650, 1.0892] | 1.0463 [1.0385, 1.0535] | 1.0831 [1.0738, 1.0895] |
| 1.6.0 | PDF | 0.8473 [0.8316, 0.8721] | 1.1116 [1.0834, 1.1274] | 1.0813 [1.0681, 1.0982] |
| 1.6.0 | DVI | 1.0802 [1.0713, 1.0869] | 1.0503 [1.0400, 1.0594] | 1.0846 [1.0760, 1.0964] |
| 1.6.0 | Code | 1.0861 [1.0755, 1.1043] | 1.0510 [1.0392, 1.0641] | 1.1000 [1.0876, 1.1115] |
| 1.6.0 | Geometric mean | 1.0384 | 1.0472 | 1.0866 |

Giving each of the 36 cells equal weight yields 1.0568,
compared with 1.0658 in R248. Those runs took place at
different times. Use R258 and R259 for paired comparisons
of the transformation. The large PDF reduction masks a
remaining 8–10% LZ4 gap on most other inputs. The compiler
does not specialize on the input or the codec.

### Bitcode to ELF

Run [compile_pairs.py](compile_pairs.py) after the execution
measurements. Use 32 trials per module with the same seeds.
Check every output against its expected object. R258 uses
pairing and R245 uses the seven R225 options. Clang 23 runs
with `-O2 -ffunction-sections -Xclang -disable-llvm-passes -c`.
All three read the same optimized BMI2 bitcode. Times include
writing the object and exclude the frontend, linking and
offline discovery. Ratios use paired times.

| Release | R258 ms | R245 ms | Clang ms | R245 / R258 | Clang / R258 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1.5.7 | 379.5 | 376.6 | 4906.5 | 1.0047 [0.9514, 1.0213] | 12.83 [12.63, 13.32] |
| 1.6.0 | 372.4 | 367.4 | 4924.5 | 0.9896 [0.9641, 1.0163] | 13.11 [12.91, 13.46] |

Summed function bytes are 856,964 versus 614,234 and
859,727 versus 616,302. Both size ratios remain about 1.40.

## R262 Test four ways to branch on a live counter

Start at R258 with pairing off. Look for a latch that adds
minus one to a header phi. The result feeds the phi and an
adjacent zero comparison. A conditional select combines this
test with another comparison before the branch. Require one
physical register for the input and output with no use as a
scratch register. Only `longest_match` qualifies.

Control uses LEA, another comparison and branch, then TEST
and a second branch. Try the unary DEC form and immediate
SUB, consuming ZF directly. First tests the counter first.
Last retains the comparison order, updating the counter
after the independent branch when that branch exits without
using the result. This is a local timing experiment. The
existing unary forms assume dead flags and would need a
separate live-flag proof before use here.

All five objects have 855,230 function bytes. The alignment
padding absorbs the shorter sequence. Compare all streams
and 7,500 Zstd frames, then run the six zlib inputs with 64
trials per placement starting at seed 263.

### Matched entry addresses

| Input | DecFirst | DecLast | SubFirst | SubLast |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0039 [0.9892, 1.0187] | 1.0197 [1.0042, 1.0305] | 1.0171 [1.0011, 1.0276] | 1.0131 [1.0007, 1.0268] |
| Code | 1.0100 [1.0001, 1.0224] | 1.0104 [1.0002, 1.0234] | 1.0178 [1.0061, 1.0278] | 1.0067 [0.9957, 1.0190] |
| PDF | 0.9987 [0.9882, 1.0154] | 0.9970 [0.9857, 1.0073] | 0.9937 [0.9806, 1.0050] | 0.9970 [0.9821, 1.0076] |
| Periodic | 1.0069 [0.9837, 1.0273] | 0.9739 [0.9524, 0.9949] | 0.9924 [0.9665, 1.0253] | 0.9855 [0.9659, 1.0081] |
| DVI | 1.0087 [0.9882, 1.0411] | 1.0063 [0.9864, 1.0195] | 0.9992 [0.9823, 1.0145] | 1.0121 [0.9849, 1.0276] |
| SQLite | 1.0112 [0.9959, 1.0255] | 0.9912 [0.9789, 1.0093] | 1.0095 [0.9932, 1.0224] | 0.9996 [0.9828, 1.0306] |
| Geometric mean | 1.0066 | 0.9996 | 1.0049 | 1.0023 |

### Natural placement against Clang

| Input | Control | DecFirst | DecLast | SubFirst | SubLast |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0192 [0.9895, 1.0490] | 1.0361 [1.0178, 1.0537] | 1.0373 [0.9973, 1.0554] | 1.0269 [0.9963, 1.0602] | 1.0305 [0.9977, 1.0507] |
| Code | 1.0106 [0.9999, 1.0148] | 1.0281 [1.0042, 1.0681] | 1.0392 [1.0202, 1.0625] | 1.0385 [1.0135, 1.0558] | 1.0301 [0.9935, 1.0542] |
| PDF | 1.1226 [1.0952, 1.1493] | 1.1466 [1.1070, 1.1806] | 1.1313 [1.1051, 1.1503] | 1.1211 [1.0941, 1.1492] | 1.1215 [1.0923, 1.1665] |
| Periodic | 0.9912 [0.9449, 1.0613] | 1.0020 [0.9705, 1.0271] | 1.0093 [0.9720, 1.0499] | 1.0372 [0.9886, 1.0880] | 1.0006 [0.9562, 1.0336] |
| DVI | 1.0285 [0.9889, 1.0719] | 1.0319 [1.0007, 1.0569] | 1.0316 [0.9964, 1.0756] | 1.0452 [0.9907, 1.0780] | 1.0100 [0.9919, 1.0477] |
| SQLite | 1.0160 [0.9833, 1.0566] | 1.0161 [0.9795, 1.0405] | 1.0103 [0.9723, 1.0532] | 1.0139 [0.9816, 1.0417] | 1.0166 [0.9735, 1.0684] |
| Geometric mean | 1.0305 | 1.0424 | 1.0424 | 1.0466 | 1.0341 |

DecLast helps Periodic but loses on Source and Code. Its
natural ratio to Clang also rises from 1.0305 to 1.0424.
None of the four changes warrants a new production rule.

## R263 Profile the paired compiler on the newer release

Repeat R238 with the 646-function 1.6.0 module and R258
pairing enabled. Match addresses, check all streams, and run
[codec_samples.py](codec_samples.py) with `--ms 7000 --seed 263`
and the six R238 inputs in their original order. Use
[codec_shares.py](codec_shares.py) with R261's 1.6.0 timing
directory and `--order 1 5 3 0 4 2`. This maps the profile
inputs to the independent timing runs.

Average shares across placements and requested timer periods.
Scale each Fiat share by the corresponding ratio to Clang
before averaging over inputs. These additive estimates use
arithmetic means. They differ from R261's geometric means.
The table shows the largest absolute differences in percentage
points of Clang time.

| Codec | Function | Clang | Fiat | Difference |
| --- | --- | ---: | ---: | ---: |
| lz4 | `all` | 100.00 | 104.25 | 4.25 |
| lz4 | `LZ4_compress_fast_extState` | 83.27 | 87.04 | +3.76 |
| lz4 | `LZ4_decompress_safe` | 14.75 | 15.25 | +0.50 |
| zlib | `all` | 100.00 | 104.78 | 4.78 |
| zlib | `longest_match` | 62.72 | 65.83 | +3.12 |
| zlib | `inflate_fast` | 7.00 | 8.56 | +1.55 |
| zlib | `adler32_z` | 2.06 | 1.30 | -0.76 |
| zlib | `compress_block` | 4.85 | 5.51 | +0.66 |
| zlib | `deflate_slow` | 19.24 | 18.92 | -0.32 |
| zstd | `all` | 100.00 | 108.66 | 8.66 |
| zstd | `ZSTD_compressBlock_doubleFast` | 56.90 | 60.15 | +3.25 |
| zstd | `ZSTD_encodeSequences` | 9.33 | 11.46 | +2.14 |
| zstd | `HIST_count_parallel_wksp` | 6.39 | 7.11 | +0.73 |
| zstd | `ZSTD_decompressSequences` | 16.28 | 17.00 | +0.72 |
| zstd | `HUF_decompress4X1_usingDTable_internal` | 0.79 | 1.36 | +0.57 |
| zstd | `ZSTD_splitBlock` | 0.71 | 1.23 | +0.53 |
| zstd | `HIST_count_simple` | 0.28 | 0.64 | +0.37 |

In the Fiat double-fast loop a frequently sampled region
contains a conditional move, a load through the result and
a comparison. Its second probe compares a word with a
truncated value stored on the stack. A sample near a load
does not measure that load's latency in isolation. Use
these observations to choose experiments and the independent
elapsed timings to decide whether to keep them.

The full local check completed with ALL GREEN on the R258
code, including the five ports. The earlier run stopped
during AArch64 meaning checks. The isolated planted-error
test and the complete retry passed. The RV64 oracle used
QEMU 8.2.2.

## R264 Change the physical roles of scratch registers

Keep R245 as Control. After the existing temporary register
allocation, reconsider unassigned short spills. For each
instruction, recompute the available scratch roles. Search for
one physical register that can hold the value throughout its
range. Permit a different mapping of roles to registers at
each instruction. Require previously claimed registers to
stay free as well. Restore the original mapping after lowering
each instruction.

Inputs can swap the base and right input roles. Result also
allows exchanging either with the result role. These local
experiments assign 17 and 29 extra ranges respectively on
the opening BMI2 module. Use R193's Capstone check across
both releases and the two SQLite modules with the seven
R245 options. Each instrumented object matched its regular
counterpart. All observed ranges passed. This audit cannot
prove the absence of clobbers on other IR.

| Mode | 1.5.7 | 1.6.0 | SQLite | SQLite stress |
| --- | ---: | ---: | ---: | ---: |
| Control | 175 | 183 | 2 | 13 |
| Inputs | 192 | 200 | 6 | 17 |
| Result | 204 | 212 | 8 | 24 |

Check the streams and 4,500 Zstd frames. Use the six R225
inputs on 1.5.7, 80 Zstd trials per placement and seeds
starting at 265. Dynamic counts cover one round trip per input.

| Mode | Instructions | Stack operand delta | Copy delta | LEA delta |
| --- | ---: | ---: | ---: | ---: |
| Control | 79,623,376 | 0 | 0 | 0 |
| Inputs | 79,258,687 | −365,534 | −122,117 | +122,133 |
| Result | 79,259,103 | −365,534 | −122,117 | +122,133 |

### Matched entry addresses

| Input | Inputs | Result |
| --- | ---: | ---: |
| Source | 0.9940 [0.9878, 1.0025] | 1.0011 [0.9943, 1.0071] |
| Code | 0.9896 [0.9791, 0.9990] | 0.9969 [0.9846, 1.0050] |
| PDF | 1.0100 [0.9981, 1.0247] | 1.0087 [0.9914, 1.0213] |
| Periodic | 1.0014 [0.9793, 1.0128] | 0.9847 [0.9686, 1.0102] |
| DVI | 0.9903 [0.9823, 1.0052] | 0.9968 [0.9759, 1.0135] |
| SQLite | 0.9877 [0.9729, 1.0092] | 0.9987 [0.9794, 1.0153] |
| Geometric mean | 0.9955 | 0.9978 |

### Natural placement against Clang

| Input | Control | Inputs | Result |
| --- | ---: | ---: | ---: |
| Source | 1.0569 [1.0435, 1.0671] | 1.0468 [1.0304, 1.0672] | 1.0466 [1.0379, 1.0714] |
| Code | 1.0777 [1.0585, 1.0884] | 1.0782 [1.0600, 1.0948] | 1.0643 [1.0494, 1.0780] |
| PDF | 1.0962 [1.0512, 1.1201] | 1.0656 [1.0452, 1.0984] | 1.0971 [1.0673, 1.1301] |
| Periodic | 1.0689 [1.0326, 1.1127] | 1.0436 [1.0050, 1.0786] | 1.0495 [1.0206, 1.0901] |
| DVI | 1.0595 [1.0441, 1.1048] | 1.0511 [1.0293, 1.0675] | 1.0436 [1.0270, 1.0605] |
| SQLite | 1.0283 [0.9871, 1.1005] | 1.0413 [1.0125, 1.0963] | 1.0407 [0.9879, 1.0697] |
| Geometric mean | 1.0644 | 1.0544 | 1.0568 |

Only Inputs on Code excludes one. The natural placement
numbers suggest a larger reduction. The matched test does
not support that size of effect.

## R265 Reverse a multiply to fold a read beside a large literal

Start from the R245 switches on 1.5.7. Use the existing
`memoryRules` for 64-bit multiplication. When the literal
does not fit a signed 32-bit immediate, load it into the
destination and multiply by a memory source. Read folds an
adjacent single-use simple load. Spill uses a stack slot.
Both permits either.

The first experimental Read build failed the very first
frame run. It accepted `movabs r9, K` followed by
`imul r9, [r9]`. The old multiply could share its result
register with a dying input because it wrote after all
reads. The new order overwrote the address. Disable that
late write for this cover and reject any remaining destination
overlap with the base or index. Discard the broken objects.

With that correction, all streams and 6,000 Zstd frames
matched. Read and Both change 84 functions and reduce total
function bytes from 855,230 to 853,739. Spill changes three
without reducing total bytes. Across the six R225 inputs,
Both cuts LZ4 instructions from 22,748,493 to 22,538,076.

Run 64 trials per placement, seeds starting at 266. The
three codec columns divide the treatment by Control at
matched addresses. The last column uses Clang at natural
placement. Brackets give paired 95% intervals.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Read | 388.1 | 0.9939 | 1.0001 | 0.9987 | 1.0743 |
| Spill | 385.7 | 1.0009 | 0.9961 | 1.0004 | 1.0738 |
| Both | 394.3 | 0.9983 | 1.0051 | 0.9962 | 1.0591 |

The median of the six control build medians was 389.3 ms.

### Zstd

| Input | Read | Spill | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9893 [0.9778, 1.0033] | 1.0004 [0.9864, 1.0148] | 1.0004 [0.9877, 1.0142] |
| Code | 0.9960 [0.9856, 1.0174] | 1.0107 [0.9996, 1.0224] | 1.0006 [0.9891, 1.0162] |
| PDF | 1.0034 [0.9879, 1.0219] | 1.0097 [0.9932, 1.0362] | 0.9943 [0.9801, 1.0155] |
| Periodic | 0.9980 [0.9752, 1.0146] | 0.9966 [0.9758, 1.0141] | 0.9883 [0.9659, 1.0117] |
| DVI | 0.9988 [0.9895, 1.0080] | 0.9969 [0.9889, 1.0067] | 1.0037 [0.9926, 1.0118] |
| SQLite | 0.9779 [0.9631, 0.9996] | 0.9915 [0.9708, 1.0112] | 1.0027 [0.9790, 1.0229] |

### LZ4

| Input | Read | Spill | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9927 [0.9808, 1.0138] | 1.0021 [0.9912, 1.0158] | 1.0035 [0.9889, 1.0153] |
| Code | 1.0022 [0.9901, 1.0150] | 0.9984 [0.9893, 1.0206] | 1.0123 [0.9970, 1.0315] |
| PDF | 0.9877 [0.9736, 1.0148] | 0.9861 [0.9626, 1.0138] | 1.0097 [0.9856, 1.0340] |
| Periodic | 0.9899 [0.9822, 1.0050] | 1.0011 [0.9824, 1.0161] | 1.0001 [0.9845, 1.0212] |
| DVI | 1.0071 [0.9947, 1.0157] | 1.0017 [0.9912, 1.0169] | 1.0019 [0.9877, 1.0181] |
| SQLite | 1.0211 [0.9904, 1.0400] | 0.9872 [0.9667, 1.0112] | 1.0031 [0.9767, 1.0261] |

### zlib

| Input | Read | Spill | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9997 [0.9797, 1.0139] | 0.9944 [0.9709, 1.0077] | 0.9828 [0.9665, 0.9997] |
| Code | 1.0029 [0.9893, 1.0172] | 1.0012 [0.9859, 1.0225] | 1.0081 [0.9953, 1.0229] |
| PDF | 0.9905 [0.9771, 1.0105] | 0.9925 [0.9748, 1.0116] | 0.9868 [0.9712, 1.0041] |
| Periodic | 1.0006 [0.9780, 1.0189] | 0.9883 [0.9690, 1.0110] | 0.9993 [0.9818, 1.0259] |
| DVI | 1.0032 [0.9908, 1.0168] | 1.0058 [0.9908, 1.0154] | 0.9970 [0.9817, 1.0118] |
| SQLite | 0.9953 [0.9676, 1.0128] | 1.0201 [0.9923, 1.0429] | 1.0032 [0.9789, 1.0279] |

The best Zstd ratio at natural placement comes from Both.
Read alone gives the best matched Zstd mean. None of the
three matched LZ4 means differs from one by more than 0.6%.

## R266 Split guarded memory choices into control flow

Start from R261 on 1.6.0. Recognize a R199 pointer choice,
a simple read from its result and a branch requiring both
data equality and identity with the original address. The
other address must be a static stack allocation large enough
for the read. Restrict the inline operation to the existing
register contract with no side effects, no memory and no
unwind. This is a timing experiment under the defined input
and ordinary memory assumptions of the codec run.

When the original address wins, compare through it directly.
When the alternative wins, test whether the addresses are
equal before rejecting. Equal pointers must still reach the
read. Keep any independent comparison load before the split.
Repair incoming phi edges and verify the IR. TwoReads changes
the four cases where the comparison has another simple read.
OneRead changes the four cases where the other value already
exists. Both changes all eight in `ZSTD_compressBlock_doubleFast`.

Compare 6,000 Zstd frames and streams for all three codecs.
Time Zstd on the six R225 inputs, 80 trials per placement
and seeds starting at 267. Dynamic counts cover one round trip
on each input.

| Policy | Instructions | Stack operand delta | Branch delta | Executed byte delta |
| --- | ---: | ---: | ---: | ---: |
| Control | 78,688,829 | 0 | 0 | 0 |
| TwoReads | 78,199,340 | +135,436 | +446,732 | −349,366 |
| OneRead | 78,140,341 | −308,084 | +364,039 | −672,764 |
| Both | 77,078,625 | −480,603 | +589,111 | −3,261,650 |

### Matched entry addresses

| Input | TwoReads | OneRead | Both |
| --- | ---: | ---: | ---: |
| Source | 1.0404 [1.0293, 1.0495] | 1.0048 [0.9957, 1.0174] | 1.0410 [1.0304, 1.0558] |
| Code | 1.1064 [1.0922, 1.1213] | 1.1252 [1.1122, 1.1415] | 1.2089 [1.1943, 1.2267] |
| PDF | 1.4693 [1.4377, 1.4903] | 1.4852 [1.4619, 1.5167] | 1.8559 [1.8186, 1.8905] |
| Periodic | 1.0005 [0.9749, 1.0174] | 1.0066 [0.9765, 1.0216] | 0.9985 [0.9787, 1.0156] |
| DVI | 1.0998 [1.0857, 1.1076] | 1.0656 [1.0557, 1.0768] | 1.1385 [1.1304, 1.1464] |
| SQLite | 1.0331 [1.0242, 1.0446] | 1.0021 [0.9958, 1.0088] | 1.0225 [1.0151, 1.0327] |
| Geometric mean | 1.1151 | 1.1034 | 1.1811 |

### Natural placement against Clang

| Input | Control | TwoReads | OneRead | Both |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0657 [1.0501, 1.0855] | 1.0991 [1.0561, 1.1213] | 1.0678 [1.0439, 1.0903] | 1.1064 [1.0699, 1.1189] |
| Code | 1.0932 [1.0581, 1.1389] | 1.2063 [1.1871, 1.2444] | 1.2371 [1.2080, 1.2743] | 1.3374 [1.3134, 1.3950] |
| PDF | 1.0869 [1.0659, 1.1194] | 1.5474 [1.5095, 1.6026] | 1.5869 [1.5349, 1.6189] | 1.9668 [1.8936, 2.0331] |
| Periodic | 1.1296 [1.0932, 1.1802] | 1.1308 [1.0967, 1.1752] | 1.1095 [1.0901, 1.1356] | 1.1102 [1.0595, 1.1814] |
| DVI | 1.0639 [1.0489, 1.0839] | 1.1854 [1.1682, 1.2093] | 1.1509 [1.1329, 1.1679] | 1.2408 [1.2157, 1.2528] |
| SQLite | 1.0706 [1.0492, 1.0801] | 1.1082 [1.0875, 1.1288] | 1.0628 [1.0540, 1.0782] | 1.0889 [1.0772, 1.1041] |
| Geometric mean | 1.0847 | 1.2041 | 1.1904 | 1.2784 |

All three versions slow down Code, PDF and DVI with paired
95% intervals above one. Periodic shows little change. Both
also loses on Source and SQLite.

## R267 Fold memory and narrow inputs into compound guards

Use R266 Control. Retain the selected address and both tests.
Look for a data equality, a second equality, a Boolean select
and a branch in one block with one use per predicate. Apply
the existing width-specific operand rules at the first test.

Read folds an adjacent simple load into the first comparison.
It still executes before the second test. Slice lets that
comparison use a single-use low word of a wider register or
spill slot. The truncation need not be adjacent to the test.
Both enables both changes. Compare 6,000 frames, verify the
streams and use R266's timing protocol with seeds starting
at 268.

| Policy | Folded loads | Slices | Function bytes | Executed instructions | Stack operand delta |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control | 1,195 | 68 | 859,727 | 78,688,829 | 0 |
| Read | 1,208 | 68 | 859,671 | 78,688,829 | 0 |
| Slice | 1,195 | 69 | 859,727 | 78,508,415 | +297,264 |
| Both | 1,208 | 69 | 859,671 | 78,508,415 | +297,264 |

In the second probe Read exchanges a load followed by a
stack comparison for a reload followed by a memory
comparison. Slice removes a word copy but extends the life of
the full register across a join. Static fold counts alone do
not measure either effect.

### Matched entry addresses

| Input | Read | Slice | Both |
| --- | ---: | ---: | ---: |
| Source | 1.0023 [0.9942, 1.0074] | 0.9977 [0.9909, 1.0078] | 1.0070 [0.9969, 1.0172] |
| Code | 1.0001 [0.9938, 1.0090] | 1.0025 [0.9923, 1.0112] | 1.0017 [0.9936, 1.0118] |
| PDF | 0.9840 [0.9681, 1.0022] | 1.0225 [1.0038, 1.0357] | 0.9941 [0.9802, 1.0164] |
| Periodic | 1.0100 [0.9905, 1.0235] | 1.0253 [1.0043, 1.0386] | 1.0056 [0.9935, 1.0184] |
| DVI | 1.0032 [0.9908, 1.0102] | 1.0050 [0.9966, 1.0128] | 1.0063 [1.0000, 1.0140] |
| SQLite | 0.9955 [0.9866, 1.0049] | 1.0001 [0.9931, 1.0118] | 1.0064 [0.9951, 1.0166] |
| Geometric mean | 0.9992 | 1.0088 | 1.0035 |

### Natural placement against Clang

| Input | Control | Read | Slice | Both |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0679 [1.0492, 1.0932] | 1.0599 [1.0424, 1.0803] | 1.0801 [1.0553, 1.1036] | 1.0655 [1.0441, 1.0911] |
| Code | 1.1013 [1.0847, 1.1234] | 1.1039 [1.0913, 1.1137] | 1.0971 [1.0813, 1.1277] | 1.1050 [1.0838, 1.1210] |
| PDF | 1.1233 [1.0743, 1.2207] | 1.1121 [1.0669, 1.1743] | 1.1242 [1.0980, 1.1677] | 1.1354 [1.0456, 1.1763] |
| Periodic | 1.1402 [1.1213, 1.1605] | 1.1330 [1.1096, 1.1722] | 1.1235 [1.0925, 1.1612] | 1.1253 [1.1068, 1.1541] |
| DVI | 1.0734 [1.0626, 1.1025] | 1.0940 [1.0709, 1.1092] | 1.0899 [1.0785, 1.1058] | 1.0905 [1.0702, 1.1055] |
| SQLite | 1.0685 [1.0404, 1.0858] | 1.0643 [1.0341, 1.0909] | 1.0680 [1.0443, 1.0855] | 1.0612 [1.0251, 1.0985] |
| Geometric mean | 1.0954 | 1.0942 | 1.0969 | 1.0968 |

None of the Read intervals excludes one. Both loses the small
advantage of Read in the aggregate.

## R268 Repeat narrow reads at a successor comparison

Start with R267 Control. Look for a simple 64-bit load with
two uses, one a truncation to 32 bits in the only successor
under consideration. Require one predecessor for that block
and a single equality use for the truncation. Check a path of
at most 40 intervening instructions in the same loop. Reject
writes, fences, exceptional transfers and unrecognized calls.
Use little endian ordinary memory with no concurrent writes.

On that path issue a second read from the same pointer,
this time for four bytes. Early places it at the truncation.
Late places it just before the test. Fold adds R267 Read to
each policy. The extra read occurs in one block of
`ZSTD_compressBlock_doubleFast`. Compare 7,500 frames, check
all streams and time Zstd as in R266 with seeds starting at
269. Deltas below cover six round trips against Control.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Early | +270,287 | 0 | -90,948 | 0 | +67,402 | +1,080,960 |
| Late | +50,923 | -438,728 | -90,948 | 0 | +67,402 | -454,588 |
| EarlyFold | +11,973 | 0 | -90,948 | 0 | +67,402 | +306,018 |
| LateFold | -426,755 | -438,728 | -90,948 | 0 | +67,402 | -1,887,622 |

### Matched entry addresses

| Input | Early | Late | EarlyFold | LateFold |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0049 [0.9926, 1.0178] | 0.9984 [0.9845, 1.0118] | 1.0022 [0.9939, 1.0159] | 1.0101 [0.9991, 1.0215] |
| Code | 0.9947 [0.9824, 1.0040] | 0.9933 [0.9830, 1.0038] | 1.0031 [0.9875, 1.0170] | 0.9914 [0.9812, 1.0075] |
| PDF | 1.0172 [0.9958, 1.0444] | 1.0066 [0.9797, 1.0350] | 1.0003 [0.9801, 1.0209] | 0.9804 [0.9616, 1.0014] |
| Periodic | 1.0088 [0.9958, 1.0213] | 0.9979 [0.9853, 1.0163] | 1.0002 [0.9858, 1.0167] | 1.0028 [0.9892, 1.0153] |
| DVI | 0.9976 [0.9920, 1.0028] | 1.0065 [0.9972, 1.0147] | 0.9973 [0.9908, 1.0022] | 0.9997 [0.9931, 1.0064] |
| SQLite | 0.9985 [0.9907, 1.0074] | 0.9995 [0.9913, 1.0079] | 1.0066 [0.9980, 1.0119] | 1.0036 [0.9943, 1.0116] |
| Geometric mean | 1.0036 | 1.0003 | 1.0016 | 0.9979 |

### Natural placement against Clang

| Input | Control | Early | Late | EarlyFold | LateFold |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0950 [1.0702, 1.1335] | 1.0795 [1.0624, 1.1047] | 1.0826 [1.0641, 1.1041] | 1.0927 [1.0665, 1.1240] | 1.0974 [1.0762, 1.1250] |
| Code | 1.0718 [1.0621, 1.1026] | 1.0887 [1.0651, 1.1129] | 1.0926 [1.0780, 1.1172] | 1.0897 [1.0657, 1.1149] | 1.0944 [1.0813, 1.1082] |
| PDF | 1.0806 [1.0580, 1.1457] | 1.1176 [1.0800, 1.1413] | 1.0892 [1.0401, 1.1230] | 1.0894 [1.0555, 1.1141] | 1.0909 [1.0415, 1.1370] |
| Periodic | 1.0797 [1.0410, 1.1314] | 1.0920 [1.0629, 1.1249] | 1.0912 [1.0573, 1.1140] | 1.0815 [1.0490, 1.1324] | 1.0989 [1.0660, 1.1243] |
| DVI | 1.0723 [1.0603, 1.0925] | 1.0930 [1.0780, 1.1136] | 1.0966 [1.0781, 1.1122] | 1.0937 [1.0696, 1.1064] | 1.0841 [1.0691, 1.1030] |
| SQLite | 1.0736 [1.0612, 1.0901] | 1.0807 [1.0630, 1.1000] | 1.0822 [1.0548, 1.1017] | 1.0931 [1.0661, 1.1041] | 1.0769 [1.0620, 1.0993] |
| Geometric mean | 1.0788 | 1.0919 | 1.0891 | 1.0900 | 1.0904 |

Delaying the second read until the comparison removes a spill
and reload. Folding it into the comparison also saves a load
instruction. The reductions in executed work do not yield a
clear timing improvement.

## R269 Move a product and a shift across the loop backedge

Start with the R268 comparison build. Find a loop header
that receives a 64-bit read from the preheader and another
from the loop. Its sole consumer truncates, multiplies by a
constant and shifts right by an invariant amount. The read
inside the loop has another consumer. One chain qualifies,
in `ZSTD_compressBlock_doubleFast`.

Carry a 32-bit product (Mul) or its shifted result (Shift).
Compute the initial value before the preheader terminator.
Compute the next value immediately after the read (Read),
at the end of its block (End), or before the backedge
(Latch). Read and End can execute arithmetic on iterations
that exit. The new values feed only the header. Keep the
other use of the full read intact.

Verify the resulting IR and compare 10,500 frames. Check
all three streams and use 64 trials per placement for Zstd,
seeds starting at 270. Count changes from six round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ReadMul | +756,829 | +551,595 | +102,617 | 0 | 0 | +5,354,221 |
| ReadShift | +512,996 | 0 | +54,833 | 0 | +32,132 | +2,307,575 |
| EndMul | +756,829 | +551,595 | +102,617 | 0 | 0 | +5,354,221 |
| EndShift | +771,310 | +516,628 | +54,833 | 0 | +32,132 | +4,115,773 |
| LatchMul | +13,095 | +307,838 | -414,006 | 0 | 0 | +468,882 |
| LatchShift | +669,725 | +307,838 | +382,654 | 0 | +32,129 | +1,616,851 |

### Matched entry addresses

| Input | ReadMul | ReadShift | EndMul | EndShift | LatchMul | LatchShift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0047 [0.9934, 1.0135] | 1.0007 [0.9905, 1.0107] | 0.9979 [0.9894, 1.0076] | 1.0234 [1.0177, 1.0305] | 1.0092 [1.0014, 1.0176] | 1.0161 [1.0053, 1.0240] |
| Code | 0.9987 [0.9920, 1.0045] | 1.0020 [0.9941, 1.0111] | 1.0012 [0.9962, 1.0083] | 1.0187 [1.0112, 1.0242] | 1.0112 [1.0028, 1.0168] | 0.9989 [0.9931, 1.0077] |
| PDF | 0.9990 [0.9831, 1.0095] | 1.0157 [1.0065, 1.0345] | 0.9967 [0.9845, 1.0087] | 1.0471 [1.0357, 1.0568] | 1.0268 [1.0040, 1.0391] | 1.0183 [1.0011, 1.0305] |
| Periodic | 1.0068 [0.9927, 1.0224] | 0.9977 [0.9871, 1.0094] | 1.0065 [0.9913, 1.0209] | 0.9973 [0.9801, 1.0140] | 1.0040 [0.9832, 1.0181] | 1.0020 [0.9908, 1.0174] |
| DVI | 1.0016 [0.9916, 1.0099] | 1.0081 [0.9985, 1.0162] | 0.9948 [0.9894, 1.0034] | 1.0259 [1.0185, 1.0343] | 1.0069 [1.0000, 1.0155] | 1.0094 [0.9996, 1.0192] |
| SQLite | 0.9989 [0.9897, 1.0076] | 1.0042 [0.9979, 1.0128] | 1.0004 [0.9919, 1.0116] | 1.0275 [1.0217, 1.0361] | 1.0127 [1.0042, 1.0223] | 1.0108 [1.0006, 1.0185] |
| Geometric mean | 1.0016 | 1.0047 | 0.9996 | 1.0232 | 1.0118 | 1.0092 |

### Natural placement against Clang

| Input | Control | ReadMul | ReadShift | EndMul | EndShift | LatchMul | LatchShift |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0844 [1.0660, 1.0962] | 1.0895 [1.0692, 1.1112] | 1.0775 [1.0539, 1.0924] | 1.0661 [1.0578, 1.0804] | 1.1018 [1.0786, 1.1210] | 1.0703 [1.0580, 1.0825] | 1.0721 [1.0566, 1.0910] |
| Code | 1.1081 [1.0821, 1.1239] | 1.1043 [1.0882, 1.1297] | 1.1280 [1.1084, 1.1421] | 1.1086 [1.0973, 1.1280] | 1.1099 [1.0993, 1.1272] | 1.0979 [1.0832, 1.1196] | 1.0945 [1.0777, 1.1259] |
| PDF | 1.0727 [1.0425, 1.0962] | 1.0568 [1.0278, 1.0856] | 1.0893 [1.0407, 1.1171] | 1.0683 [1.0205, 1.1006] | 1.0918 [1.0441, 1.1177] | 1.0757 [1.0482, 1.1170] | 1.0555 [1.0250, 1.0829] |
| Periodic | 1.1351 [1.0901, 1.1628] | 1.0882 [1.0653, 1.1265] | 1.1167 [1.0892, 1.1329] | 1.1170 [1.0891, 1.1551] | 1.1210 [1.0836, 1.1644] | 1.1185 [1.0917, 1.1329] | 1.1314 [1.0835, 1.1505] |
| DVI | 1.0993 [1.0777, 1.1174] | 1.0894 [1.0756, 1.1100] | 1.0875 [1.0701, 1.1035] | 1.0846 [1.0741, 1.1036] | 1.1060 [1.0896, 1.1385] | 1.0923 [1.0743, 1.1271] | 1.1099 [1.0907, 1.1255] |
| SQLite | 1.0683 [1.0551, 1.0834] | 1.0605 [1.0494, 1.0716] | 1.0523 [1.0442, 1.0964] | 1.0632 [1.0523, 1.0799] | 1.0980 [1.0671, 1.1133] | 1.0795 [1.0566, 1.0971] | 1.0667 [1.0456, 1.0814] |
| Geometric mean | 1.0944 | 1.0813 | 1.0916 | 1.0844 | 1.1047 | 1.0889 | 1.0880 |

ReadMul and EndMul have equal dynamic counts but different
objects. Moving the shift to the end of the read block adds
516,628 stack operands relative to ReadShift. No placement
produces a useful gain at matched entry addresses.

## R270 Combine paired pointer and data equalities before allocation

Keep R266's pointer selection. Try two ways to combine the
two equalities that guard a branch. And forms the conjunction
of the comparisons. Xor takes the bitwise difference of each
pair, zero extends the data difference when needed, ORs
the two differences and compares against zero. Two and One
denote R266's two groups of four cases. Both changes all
eight. Apply these changes to the IR before allocation and
verify its structure.

This experiment assumes defined operands and ordinary x64
pointer representations. In general a select can mask a
poison value that an AND would propagate. The timing result
does not establish legality for arbitrary LLVM inputs.

Use the R269 control, stream checks, 10,500 frames and
64 trials per placement with seeds starting at 271. Here
are changes over six Zstd round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AndTwo | +1,988,612 | +219,364 | +258,314 | 0 | -38,950 | +7,837,598 |
| AndOne | +1,627,584 | +155,700 | +219,364 | 0 | -63,664 | +5,696,544 |
| AndBoth | +3,616,196 | +375,064 | +477,678 | 0 | -102,614 | +13,534,142 |
| XorTwo | +1,213,670 | +219,364 | +516,628 | 0 | -38,950 | +4,996,144 |
| XorOne | +530,764 | -283,028 | +438,728 | 0 | -63,664 | +1,089,900 |
| XorBoth | +1,744,434 | -63,664 | +955,356 | 0 | -102,614 | +6,086,044 |

### Matched entry addresses

| Input | AndTwo | AndOne | AndBoth | XorTwo | XorOne | XorBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0129 [1.0013, 1.0257] | 1.0082 [0.9964, 1.0214] | 1.0192 [1.0107, 1.0315] | 0.9988 [0.9873, 1.0189] | 1.0025 [0.9887, 1.0133] | 1.0108 [0.9953, 1.0235] |
| Code | 1.0124 [1.0013, 1.0281] | 1.0129 [0.9980, 1.0337] | 1.0385 [1.0290, 1.0529] | 1.0109 [0.9917, 1.0187] | 0.9967 [0.9882, 1.0071] | 1.0070 [0.9977, 1.0187] |
| PDF | 1.0551 [1.0378, 1.0745] | 1.0781 [1.0437, 1.0961] | 1.1033 [1.0814, 1.1268] | 1.0351 [1.0056, 1.0632] | 1.0232 [0.9972, 1.0460] | 1.0618 [1.0340, 1.0883] |
| Periodic | 0.9888 [0.9708, 1.0166] | 0.9891 [0.9687, 1.0058] | 0.9956 [0.9694, 1.0252] | 0.9850 [0.9610, 1.0080] | 0.9932 [0.9660, 1.0220] | 0.9926 [0.9681, 1.0186] |
| DVI | 1.0080 [0.9992, 1.0178] | 1.0137 [1.0017, 1.0256] | 1.0233 [1.0137, 1.0331] | 1.0113 [1.0029, 1.0189] | 0.9855 [0.9771, 0.9986] | 1.0010 [0.9917, 1.0161] |
| SQLite | 1.0170 [1.0112, 1.0306] | 1.0032 [0.9940, 1.0158] | 1.0222 [1.0115, 1.0303] | 1.0104 [1.0006, 1.0238] | 0.9969 [0.9859, 1.0126] | 1.0082 [0.9933, 1.0202] |
| Geometric mean | 1.0155 | 1.0171 | 1.0331 | 1.0085 | 0.9996 | 1.0133 |

### Natural placement against Clang

| Input | Control | AndTwo | AndOne | AndBoth | XorTwo | XorOne | XorBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0577 [1.0350, 1.0985] | 1.0900 [1.0712, 1.1209] | 1.0954 [1.0715, 1.1300] | 1.1031 [1.0726, 1.1327] | 1.0973 [1.0607, 1.1130] | 1.0821 [1.0548, 1.1085] | 1.0761 [1.0581, 1.1331] |
| Code | 1.0751 [1.0600, 1.1166] | 1.1250 [1.0817, 1.1504] | 1.1244 [1.0905, 1.1343] | 1.1206 [1.0936, 1.1533] | 1.1059 [1.0773, 1.1518] | 1.0997 [1.0711, 1.1376] | 1.1091 [1.0842, 1.1282] |
| PDF | 1.0834 [1.0208, 1.1341] | 1.1793 [1.1470, 1.2265] | 1.1956 [1.1303, 1.2428] | 1.1903 [1.1620, 1.2628] | 1.1191 [1.0968, 1.1664] | 1.1189 [1.0746, 1.1390] | 1.1633 [1.1197, 1.1909] |
| Periodic | 1.1201 [1.0621, 1.1687] | 1.1065 [1.0543, 1.1639] | 1.1315 [1.0724, 1.1591] | 1.0754 [1.0253, 1.1525] | 1.0812 [1.0396, 1.1451] | 1.1012 [1.0487, 1.1467] | 1.0962 [1.0580, 1.1522] |
| DVI | 1.1012 [1.0511, 1.1196] | 1.1162 [1.0942, 1.1512] | 1.1295 [1.0884, 1.1452] | 1.1282 [1.1173, 1.1471] | 1.1184 [1.1056, 1.1346] | 1.0906 [1.0614, 1.1056] | 1.1077 [1.0909, 1.1259] |
| SQLite | 1.0966 [1.0726, 1.1231] | 1.0817 [1.0685, 1.0943] | 1.0790 [1.0566, 1.0953] | 1.1066 [1.0925, 1.1308] | 1.0945 [1.0731, 1.1187] | 1.0862 [1.0524, 1.1024] | 1.0979 [1.0614, 1.1182] |
| Geometric mean | 1.0888 | 1.1160 | 1.1253 | 1.1201 | 1.1027 | 1.0964 | 1.1081 |

XorOne cuts 283,028 stack operands, but costs 438,728 extra
copies. Its 0.04% matched advantage disappears at natural
placement. AndBoth removes the same number of jumps as
XorBoth and adds more than twice as many instructions.

## R271 Combine condition bytes after allocation

Reuse R270's two groups. Keep the IR and allocation fixed.
At the branch, capture the first equality in AL and the
second in SIL with SETE. Test their low bytes against each
other and branch on nonzero for a match. Data computes
the data equality first. Ptr reverses the comparisons.

Reject cases where an assigned input register collides with
the return register or either of the first two argument
registers. A shipping rule would also need to certify late
scratch lifetimes and the exact TEST flag contract.

Check all three streams and 10,500 frames, then time Zstd as
in R270 with seeds starting at 272. Count changes against
Control over six round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| DataTwo | +955,356 | +219,364 | 0 | 0 | -38,950 | +4,479,516 |
| DataOne | +750,128 | +155,700 | 0 | 0 | -63,664 | +2,844,812 |
| DataBoth | +1,705,484 | +375,064 | 0 | 0 | -102,614 | +7,324,328 |
| PtrTwo | +955,356 | +219,364 | 0 | 0 | -38,950 | +4,479,516 |
| PtrOne | +750,128 | +155,700 | 0 | 0 | -63,664 | +2,844,812 |
| PtrBoth | +1,705,484 | +375,064 | 0 | 0 | -102,614 | +7,324,328 |

### Matched entry addresses

| Input | DataTwo | DataOne | DataBoth | PtrTwo | PtrOne | PtrBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0160 [1.0003, 1.0311] | 0.9993 [0.9815, 1.0147] | 1.0083 [0.9944, 1.0241] | 0.9919 [0.9817, 1.0069] | 0.9960 [0.9836, 1.0104] | 1.0083 [0.9979, 1.0187] |
| Code | 1.0060 [0.9945, 1.0168] | 1.0098 [0.9980, 1.0205] | 1.0193 [1.0069, 1.0279] | 1.0001 [0.9900, 1.0083] | 1.0058 [0.9930, 1.0183] | 1.0192 [1.0069, 1.0349] |
| PDF | 1.0583 [1.0241, 1.0776] | 1.0778 [1.0602, 1.1046] | 1.1092 [1.0871, 1.1327] | 1.0502 [1.0292, 1.0759] | 1.0520 [1.0371, 1.0636] | 1.0901 [1.0654, 1.1150] |
| Periodic | 0.9960 [0.9808, 1.0133] | 0.9944 [0.9787, 1.0121] | 1.0052 [0.9903, 1.0205] | 1.0004 [0.9841, 1.0185] | 0.9863 [0.9713, 1.0117] | 1.0026 [0.9875, 1.0204] |
| DVI | 1.0019 [0.9917, 1.0111] | 1.0075 [0.9971, 1.0205] | 1.0112 [1.0000, 1.0211] | 0.9985 [0.9883, 1.0118] | 1.0051 [0.9928, 1.0177] | 1.0062 [0.9957, 1.0221] |
| SQLite | 1.0022 [0.9911, 1.0124] | 0.9934 [0.9845, 1.0114] | 1.0013 [0.9875, 1.0134] | 1.0087 [0.9953, 1.0218] | 1.0030 [0.9836, 1.0171] | 0.9974 [0.9851, 1.0122] |
| Geometric mean | 1.0132 | 1.0133 | 1.0251 | 1.0081 | 1.0078 | 1.0201 |

### Natural placement against Clang

| Input | Control | DataTwo | DataOne | DataBoth | PtrTwo | PtrOne | PtrBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0857 [1.0691, 1.0988] | 1.1045 [1.0713, 1.1212] | 1.0788 [1.0519, 1.0922] | 1.0835 [1.0586, 1.0975] | 1.0759 [1.0541, 1.1026] | 1.0778 [1.0553, 1.1149] | 1.0876 [1.0753, 1.1069] |
| Code | 1.0926 [1.0669, 1.1200] | 1.1058 [1.0816, 1.1265] | 1.0943 [1.0903, 1.1230] | 1.1194 [1.0933, 1.1378] | 1.1036 [1.0818, 1.1282] | 1.0961 [1.0733, 1.1156] | 1.1112 [1.0963, 1.1382] |
| PDF | 1.0880 [1.0131, 1.1420] | 1.1394 [1.0780, 1.1879] | 1.1642 [1.1159, 1.2301] | 1.1989 [1.1414, 1.2611] | 1.1220 [1.0919, 1.1888] | 1.1659 [1.1370, 1.1974] | 1.2044 [1.1629, 1.2728] |
| Periodic | 1.1192 [1.1008, 1.1550] | 1.1205 [1.0851, 1.1546] | 1.1607 [1.1197, 1.2268] | 1.1044 [1.0701, 1.1468] | 1.1492 [1.1063, 1.2248] | 1.0953 [1.0599, 1.1437] | 1.1023 [1.0348, 1.1782] |
| DVI | 1.0693 [1.0519, 1.1092] | 1.0887 [1.0574, 1.1048] | 1.0902 [1.0557, 1.1231] | 1.0888 [1.0763, 1.1153] | 1.0791 [1.0625, 1.1160] | 1.0833 [1.0526, 1.1147] | 1.0870 [1.0645, 1.1052] |
| SQLite | 1.0670 [1.0273, 1.0962] | 1.0871 [1.0462, 1.1251] | 1.0620 [1.0385, 1.1227] | 1.0831 [1.0392, 1.1033] | 1.0394 [1.0231, 1.0768] | 1.0816 [1.0542, 1.1047] | 1.0506 [1.0308, 1.0846] |
| Geometric mean | 1.0868 | 1.1075 | 1.1077 | 1.1123 | 1.0943 | 1.0996 | 1.1062 |

Reversing the comparison order leaves the aggregate work
counts unchanged. Both orders take longer on the geometric
mean for every group. Neither justifies adding these machine
forms for guard fusion.

## R272 Measure the compiler effect of keeping prefetch hints

The x64 compiler discards LLVM prefetch hints. Test the
effect of keeping data hints with locality three in address
space zero. Where the address is a single-use constant GEP
in the same block, fold a signed 32-bit displacement.
Operands keeps the base live but emits no prefetch. FoldT0
issues PREFETCHT0 at those 227 sites. FoldNTA substitutes
the non-temporal hint at the same sites. AllT0 also retains
hints without a folded displacement for 921 in total.

These scratch encodings test the benefit before adding
forms to the ISA. The operand experiment includes changes
to register assignment and layout. Compare 7,500 frames,
check all streams and time six Zstd inputs as in R269,
seeds starting at 273. Dynamic changes are against Control.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Operands | +168,349 | 0 | +184,782 | 0 | 0 | +504,378 |
| FoldT0 | +170,067 | 0 | +184,782 | 0 | 0 | +982,636 |
| FoldNTA | +170,067 | 0 | +184,782 | 0 | 0 | +982,636 |
| AllT0 | +170,067 | 0 | +184,782 | 0 | 0 | +982,636 |

### Matched entry addresses

| Input | Operands | FoldT0 | FoldNTA | AllT0 |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9928 [0.9806, 1.0077] | 0.9925 [0.9772, 1.0058] | 0.9887 [0.9753, 1.0081] | 0.9866 [0.9728, 1.0057] |
| Code | 1.0064 [0.9898, 1.0259] | 1.0091 [0.9976, 1.0172] | 1.0010 [0.9876, 1.0133] | 1.0057 [0.9889, 1.0171] |
| PDF | 0.9995 [0.9748, 1.0206] | 0.9916 [0.9635, 1.0237] | 1.0103 [0.9846, 1.0365] | 0.9953 [0.9693, 1.0244] |
| Periodic | 1.0111 [0.9898, 1.0335] | 1.0008 [0.9832, 1.0143] | 1.0084 [0.9896, 1.0267] | 1.0091 [0.9814, 1.0223] |
| DVI | 0.9973 [0.9857, 1.0082] | 0.9980 [0.9853, 1.0130] | 0.9889 [0.9782, 1.0012] | 1.0014 [0.9910, 1.0132] |
| SQLite | 0.9958 [0.9828, 1.0112] | 1.0064 [0.9950, 1.0169] | 0.9887 [0.9776, 1.0001] | 1.0002 [0.9850, 1.0154] |
| Geometric mean | 1.0005 | 0.9997 | 0.9976 | 0.9997 |

### Natural placement against Clang

| Input | Control | Operands | FoldT0 | FoldNTA | AllT0 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0799 [1.0436, 1.1087] | 1.0659 [1.0162, 1.1008] | 1.0704 [1.0497, 1.0817] | 1.0645 [1.0388, 1.0820] | 1.0612 [1.0000, 1.1087] |
| Code | 1.0890 [1.0480, 1.1204] | 1.0744 [1.0433, 1.0888] | 1.0710 [1.0464, 1.0932] | 1.1123 [1.0703, 1.1470] | 1.0933 [1.0684, 1.1188] |
| PDF | 1.0944 [1.0545, 1.1210] | 1.1209 [1.0608, 1.1924] | 1.1193 [1.0631, 1.1681] | 1.0837 [1.0552, 1.1726] | 1.0697 [1.0376, 1.1257] |
| Periodic | 1.1131 [1.0357, 1.1597] | 1.1391 [1.0469, 1.1911] | 1.1142 [1.0594, 1.1670] | 1.1057 [1.0725, 1.1355] | 1.1039 [1.0471, 1.1564] |
| DVI | 1.0615 [1.0379, 1.0782] | 1.0854 [1.0660, 1.0946] | 1.0700 [1.0456, 1.0997] | 1.0741 [1.0538, 1.1004] | 1.0678 [1.0534, 1.0875] |
| SQLite | 1.0638 [1.0430, 1.1030] | 1.0569 [1.0376, 1.0730] | 1.0627 [1.0381, 1.0811] | 1.0535 [1.0334, 1.0824] | 1.0717 [1.0321, 1.1053] |
| Geometric mean | 1.0835 | 1.0900 | 1.0844 | 1.0821 | 1.0778 |

The dynamic counts cover only these 256 KiB samples. The
extra sites in AllT0 do not change those counts. This does
not establish how prefetch would behave on larger inputs.

## R273 Rebuild addresses from live indices at pointer choices

Find two phis whose inputs pair a 32-bit index with an
address formed from a common invariant base plus the
zero-extended index. Require a pointer choice using both
values that dominates every use of the address. Drop the
pointer phi and reconstruct the address at the choice (Phi).
Move a remaining calculation on an exit path into the
successor when it dominates all remaining uses. In Local,
sink a similar address computed in the header from a local
read to the later choice. Both combines the two. Head
places each new calculation at the start of the consumer
block instead of immediately before the choice.

Four Phi cases occur in `ZSTD_compressBlock_doubleFast`.
Local finds four more there and four in
`ZSTD_compressBlock_fast_dictMatchState`. Verify the IR
and check 10,500 frames plus the stream comparisons.
Use R269's Zstd timing protocol and seeds starting at 274.
Dynamic changes below cover six round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Phi | +175,349 | -118,634 | -153,477 | -16,436 | 0 | +237,996 |
| Local | -110,766 | -55,383 | 0 | -55,383 | 0 | -498,447 |
| Both | +283,947 | +264,711 | -153,477 | -71,819 | 0 | -263,417 |
| HeadPhi | +175,349 | -118,634 | -153,477 | -16,436 | 0 | +237,996 |
| HeadLocal | -110,766 | -55,383 | 0 | -55,383 | 0 | -498,447 |
| HeadBoth | +322,897 | +561,975 | -372,841 | -71,819 | 0 | +447,961 |

### Matched entry addresses

| Input | Phi | Local | Both | HeadPhi | HeadLocal | HeadBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0120 [1.0020, 1.0262] | 1.0067 [0.9934, 1.0185] | 1.0169 [1.0050, 1.0280] | 1.0091 [0.9935, 1.0184] | 1.0040 [0.9913, 1.0141] | 1.0173 [1.0046, 1.0327] |
| Code | 1.0126 [1.0013, 1.0234] | 1.0046 [0.9952, 1.0155] | 1.0003 [0.9879, 1.0149] | 0.9984 [0.9891, 1.0114] | 0.9971 [0.9868, 1.0091] | 1.0059 [0.9951, 1.0174] |
| PDF | 1.0006 [0.9820, 1.0159] | 1.0035 [0.9757, 1.0275] | 1.0004 [0.9832, 1.0216] | 0.9930 [0.9701, 1.0103] | 0.9904 [0.9727, 1.0213] | 1.0066 [0.9905, 1.0200] |
| Periodic | 0.9999 [0.9843, 1.0133] | 0.9997 [0.9862, 1.0217] | 0.9881 [0.9759, 1.0026] | 1.0163 [0.9982, 1.0330] | 1.0162 [1.0040, 1.0290] | 0.9944 [0.9775, 1.0121] |
| DVI | 1.0001 [0.9931, 1.0139] | 0.9972 [0.9858, 1.0035] | 1.0058 [0.9950, 1.0191] | 1.0046 [0.9953, 1.0124] | 0.9933 [0.9809, 1.0046] | 0.9977 [0.9848, 1.0090] |
| SQLite | 1.0043 [0.9934, 1.0161] | 0.9965 [0.9865, 1.0097] | 1.0112 [1.0009, 1.0203] | 1.0061 [0.9968, 1.0158] | 0.9938 [0.9823, 1.0044] | 1.0137 [1.0021, 1.0264] |
| Geometric mean | 1.0049 | 1.0014 | 1.0037 | 1.0046 | 0.9991 | 1.0059 |

### Natural placement against Clang

| Input | Control | Phi | Local | Both | HeadPhi | HeadLocal | HeadBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0700 [1.0550, 1.0969] | 1.0928 [1.0692, 1.1075] | 1.0763 [1.0451, 1.0941] | 1.0811 [1.0590, 1.1201] | 1.0974 [1.0803, 1.1210] | 1.0824 [1.0596, 1.1144] | 1.0860 [1.0671, 1.1021] |
| Code | 1.1019 [1.0605, 1.1429] | 1.0817 [1.0633, 1.1039] | 1.0840 [1.0712, 1.0941] | 1.0859 [1.0612, 1.1036] | 1.0832 [1.0574, 1.1150] | 1.0510 [1.0356, 1.0947] | 1.0947 [1.0739, 1.1070] |
| PDF | 1.0510 [1.0023, 1.0997] | 1.0640 [1.0079, 1.1016] | 1.0722 [1.0189, 1.1193] | 1.0305 [1.0039, 1.0638] | 1.0613 [1.0246, 1.0844] | 1.0759 [1.0063, 1.1235] | 1.0275 [0.9833, 1.1080] |
| Periodic | 1.1364 [1.0825, 1.1807] | 1.0721 [1.0454, 1.1150] | 1.0909 [1.0684, 1.1254] | 1.0997 [1.0609, 1.1594] | 1.1452 [1.0948, 1.1735] | 1.1178 [1.0672, 1.1514] | 1.0856 [1.0551, 1.1251] |
| DVI | 1.0846 [1.0538, 1.1112] | 1.0958 [1.0656, 1.1135] | 1.0872 [1.0551, 1.1271] | 1.0912 [1.0691, 1.1053] | 1.0899 [1.0674, 1.1320] | 1.0845 [1.0543, 1.1197] | 1.0801 [1.0732, 1.1327] |
| SQLite | 1.0792 [1.0597, 1.1267] | 1.0970 [1.0643, 1.1157] | 1.0866 [1.0515, 1.1103] | 1.0961 [1.0648, 1.1327] | 1.0900 [1.0628, 1.1258] | 1.0774 [1.0528, 1.0955] | 1.0921 [1.0519, 1.1260] |
| Geometric mean | 1.0869 | 1.0838 | 1.0829 | 1.0805 | 1.0942 | 1.0813 | 1.0774 |

Phi and Local each save stack operands alone. Together they
increase pressure enough to reverse the sign. HeadBoth has
the best natural mean and the worst matched mean.

## R274 Check LZ4 block boundaries and trial byte updates

Consider an ordinary byte load immediately before a branch.
Both successors must start with an optional truncation and
a byte addition that writes back to the same address. Each
must have one predecessor. The additions must account for
both uses of the read and feed only those stores.

Update delays the load to the chosen successor and emits a
single byte memory addition with a register or an immediate.
This changes 30 stores in five LZ4 functions. Byte replaces
162 byte constant stores with immediate forms. Short combines
these. Wide tries 1,710 stores of 16, 32 and 64 bits, requiring
a signed 32-bit immediate for the last group. Constants enables
Byte and Wide. All adds Update to Constants.

These scratch machine encodings assume ordinary memory and
dead flags. They test potential gain ahead of formalizing
new forms. Check 10,500 Zstd frames and the streams for all
three codecs. Use 96 trials per placement on LZ4 with R269's
protocol and seeds starting at 275.

### LZ4 block checks

Run [codec_levels.py](codec_levels.py) with `--lz4` and the
directory containing lz4.h in place of the Zstd include
directory. [lz4_blocks.c](lz4_blocks.c) checks 21 input sizes,
including 65,546 through 65,548 bytes across the table switch.
For each size, compare five acceleration settings and seven
destination limits. Also run four consecutive 64 KiB blocks
at each acceleration and decode against the original prefix.
Compare consumed lengths as well as bytes. All seven objects
agree with Clang on 272 blocks per input, 11,424 comparisons.

The dynamic counts below cover the six timed round trips,
which use default compression. They exclude this extra suite.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Update | 0 | 0 | 0 | 0 | 0 | 0 |
| Byte | -100,354 | 0 | 0 | 0 | 0 | -460,549 |
| Short | -100,354 | 0 | 0 | 0 | 0 | -460,549 |
| Wide | -11,460 | 0 | +36 | 0 | 0 | +45,595 |
| Constants | -111,814 | 0 | +36 | 0 | 0 | -414,954 |
| All | -111,814 | 0 | +36 | 0 | 0 | -414,954 |

### Matched entry addresses

| Input | Update | Byte | Short | Wide | Constants | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9930 [0.9866, 0.9997] | 0.9984 [0.9888, 1.0054] | 1.0012 [0.9911, 1.0073] | 0.9976 [0.9886, 1.0058] | 1.0011 [0.9904, 1.0133] | 0.9984 [0.9872, 1.0074] |
| Code | 0.9923 [0.9815, 1.0046] | 0.9874 [0.9742, 0.9996] | 1.0001 [0.9868, 1.0114] | 0.9981 [0.9863, 1.0104] | 0.9980 [0.9900, 1.0104] | 0.9841 [0.9764, 0.9956] |
| PDF | 1.0246 [0.9941, 1.0457] | 1.0063 [0.9846, 1.0387] | 1.0103 [0.9820, 1.0279] | 1.0017 [0.9874, 1.0252] | 1.0164 [0.9888, 1.0378] | 0.9968 [0.9774, 1.0232] |
| Periodic | 1.0116 [0.9991, 1.0219] | 1.0005 [0.9894, 1.0192] | 0.9997 [0.9855, 1.0150] | 1.0051 [0.9948, 1.0191] | 0.9985 [0.9860, 1.0163] | 0.9962 [0.9823, 1.0109] |
| DVI | 1.0095 [0.9998, 1.0161] | 0.9962 [0.9865, 1.0021] | 0.9988 [0.9886, 1.0113] | 1.0037 [0.9916, 1.0109] | 1.0036 [0.9939, 1.0121] | 0.9996 [0.9883, 1.0066] |
| SQLite | 0.9968 [0.9877, 1.0096] | 0.9993 [0.9887, 1.0112] | 0.9955 [0.9820, 1.0028] | 1.0054 [0.9918, 1.0200] | 1.0041 [0.9933, 1.0163] | 1.0031 [0.9918, 1.0102] |
| Geometric mean | 1.0046 | 0.9980 | 1.0009 | 1.0019 | 1.0036 | 0.9964 |

### Natural placement against Clang

| Input | Control | Update | Byte | Short | Wide | Constants | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0752 [1.0443, 1.0988] | 1.0960 [1.0808, 1.1136] | 1.0846 [1.0682, 1.1025] | 1.0848 [1.0632, 1.0976] | 1.0999 [1.0734, 1.1128] | 1.0906 [1.0587, 1.1089] | 1.0880 [1.0711, 1.1069] |
| Code | 1.0783 [1.0641, 1.1069] | 1.0955 [1.0808, 1.1139] | 1.0764 [1.0347, 1.0989] | 1.0878 [1.0725, 1.1006] | 1.0951 [1.0818, 1.1112] | 1.1136 [1.0951, 1.1291] | 1.1046 [1.0845, 1.1440] |
| PDF | 0.8163 [0.7908, 0.8646] | 0.8330 [0.7960, 0.8645] | 0.8287 [0.8132, 0.8446] | 0.8087 [0.7691, 0.8473] | 0.8177 [0.7625, 0.8315] | 0.8110 [0.7834, 0.8857] | 0.7777 [0.7538, 0.8091] |
| Periodic | 1.1065 [1.0805, 1.1391] | 1.0987 [1.0802, 1.1260] | 1.1167 [1.0775, 1.1479] | 1.1163 [1.0932, 1.1550] | 1.1038 [1.0790, 1.1279] | 1.0718 [1.0532, 1.0962] | 1.1126 [1.0974, 1.1382] |
| DVI | 1.0944 [1.0606, 1.1226] | 1.0830 [1.0592, 1.1012] | 1.0743 [1.0430, 1.0920] | 1.0777 [1.0634, 1.0919] | 1.0795 [1.0555, 1.1063] | 1.0877 [1.0630, 1.0992] | 1.0813 [1.0607, 1.0989] |
| SQLite | 1.0744 [1.0473, 1.0904] | 1.0705 [1.0564, 1.0840] | 1.0809 [1.0614, 1.1058] | 1.0812 [1.0664, 1.0966] | 1.0934 [1.0796, 1.1123] | 1.0956 [1.0649, 1.1157] | 1.0846 [1.0681, 1.0984] |
| Geometric mean | 1.0353 | 1.0412 | 1.0385 | 1.0367 | 1.0424 | 1.0390 | 1.0336 |

Update does not change the executed instruction counts on
these six inputs. Byte and Short have identical counts, as
do Constants and All. Differences between their timings can
include placement effects within functions and run noise.

## R275 Measure byte memory updates within one block

R274 found 30 cross-block updates and none executed on
the six inputs. Search within one block for a simple byte
read, an optional truncation, an addition and a simple
write to the original address. Require the load and sum
to have one use each. The register addend must come from
that private truncation.

Immediate combines eight cases with a literal addend.
Register combines five with a truncated value. Both does
both. Low also allows the memory operation to read the
low byte of the original register directly. Stores adds
R274 Byte and Edges includes R274 Update as well.

Use the R274 tests with seeds starting at 276. The counts
below are deltas over six LZ4 round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Immediate | -22,522 | 0 | 0 | 0 | 0 | -78,827 |
| Register | -119,738 | 0 | -86,561 | 0 | +11,861 | -210,923 |
| Both | -142,260 | 0 | -86,561 | 0 | +11,861 | -289,750 |
| Low | -368,766 | 0 | -173,122 | 0 | 0 | -1,328,689 |
| Stores | -469,120 | 0 | -173,122 | 0 | 0 | -1,789,238 |
| Edges | -469,120 | 0 | -173,122 | 0 | 0 | -1,789,238 |

### Matched entry addresses

| Input | Immediate | Register | Both | Low | Stores | Edges |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0071 [0.9983, 1.0161] | 0.9954 [0.9886, 1.0023] | 1.0011 [0.9931, 1.0109] | 0.9989 [0.9923, 1.0080] | 0.9987 [0.9893, 1.0064] | 0.9933 [0.9871, 1.0031] |
| Code | 1.0000 [0.9933, 1.0074] | 0.9946 [0.9846, 1.0049] | 1.0002 [0.9919, 1.0064] | 0.9972 [0.9895, 1.0033] | 0.9913 [0.9838, 0.9998] | 0.9985 [0.9887, 1.0060] |
| PDF | 0.9967 [0.9789, 1.0243] | 1.0151 [1.0004, 1.0275] | 1.0073 [0.9835, 1.0259] | 0.9913 [0.9713, 1.0103] | 1.0016 [0.9773, 1.0186] | 0.9933 [0.9785, 1.0118] |
| Periodic | 1.0043 [0.9945, 1.0174] | 1.0108 [1.0030, 1.0215] | 1.0145 [1.0058, 1.0295] | 0.9989 [0.9873, 1.0121] | 0.9984 [0.9873, 1.0075] | 0.9990 [0.9904, 1.0131] |
| DVI | 1.0094 [1.0012, 1.0161] | 0.9983 [0.9906, 1.0074] | 1.0033 [0.9932, 1.0116] | 0.9982 [0.9906, 1.0082] | 0.9901 [0.9823, 1.0012] | 0.9964 [0.9875, 1.0053] |
| SQLite | 0.9963 [0.9863, 1.0061] | 0.9888 [0.9835, 0.9999] | 0.9938 [0.9862, 1.0034] | 0.9892 [0.9809, 0.9966] | 0.9940 [0.9885, 1.0038] | 0.9897 [0.9806, 0.9973] |
| Geometric mean | 1.0023 | 1.0005 | 1.0033 | 0.9956 | 0.9957 | 0.9950 |

### Natural placement against Clang

| Input | Control | Immediate | Register | Both | Low | Stores | Edges |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0856 [1.0698, 1.1022] | 1.0758 [1.0591, 1.0996] | 1.0880 [1.0560, 1.1034] | 1.0893 [1.0787, 1.1138] | 1.0709 [1.0545, 1.0887] | 1.0673 [1.0438, 1.0927] | 1.0632 [1.0507, 1.0764] |
| Code | 1.0880 [1.0737, 1.1015] | 1.0910 [1.0705, 1.1132] | 1.0913 [1.0722, 1.1093] | 1.0814 [1.0559, 1.0924] | 1.0835 [1.0659, 1.1080] | 1.0722 [1.0583, 1.0852] | 1.0746 [1.0518, 1.0951] |
| PDF | 0.8489 [0.7957, 0.8778] | 0.8078 [0.7848, 0.8401] | 0.7968 [0.7545, 0.8272] | 0.8264 [0.7895, 0.8583] | 0.8109 [0.7938, 0.8441] | 0.8177 [0.7793, 0.8447] | 0.8154 [0.7788, 0.8505] |
| Periodic | 1.0928 [1.0802, 1.1226] | 1.0980 [1.0724, 1.1096] | 1.0953 [1.0628, 1.1061] | 1.1083 [1.0840, 1.1326] | 1.0762 [1.0565, 1.0931] | 1.0700 [1.0561, 1.1014] | 1.0928 [1.0622, 1.1118] |
| DVI | 1.0702 [1.0487, 1.0824] | 1.0840 [1.0598, 1.1050] | 1.0573 [1.0443, 1.0821] | 1.0731 [1.0433, 1.0883] | 1.0671 [1.0460, 1.0786] | 1.0549 [1.0411, 1.0706] | 1.0793 [1.0561, 1.0957] |
| SQLite | 1.0647 [1.0498, 1.0768] | 1.0716 [1.0451, 1.1024] | 1.0595 [1.0404, 1.0770] | 1.0726 [1.0503, 1.0957] | 1.0565 [1.0466, 1.0753] | 1.0512 [1.0341, 1.0744] | 1.0827 [1.0540, 1.1050] |
| Geometric mean | 1.0377 | 1.0322 | 1.0252 | 1.0368 | 1.0223 | 1.0176 | 1.0294 |

All 11,424 R274 block comparisons and 10,500 Zstd frames
agree with Clang. Stores saves more instructions than Low,
but their matched means differ by 0.01 percentage points.
Edges changes none of the six dynamic totals relative to Stores.

## R276 Derive byte stores and updates from x64 meanings

Add x64 `mov1 [b + o], imm8`, `add1 [b + o], imm8`
and `add [b + o], reg8`. The immediate range spans -128
through 255. The explicit byte register class requires a
REX prefix for SPL, BPL, SIL and DIL. The existing register
overload of mov1 remains available.

Use llvm-mca 23 with the Skylake model on
`movb $3, 8(%rbx)`, `addb $3, 8(%rbx)` and
`addb %al, 8(%rbx)`. The store costs one cycle and one
micro-op. Both adds cost seven cycles and three micro-ops.
This ties the summed latency of the separate load, add
and store before accounting for any transfers.

Run `PYTHONPATH=tools python3 benchmarks/meaning/byte_updates.py`.
Match memory destination rules to total LLVM arithmetic or
a copy. Check exactly one byte written, and for an update
one byte read at the same expression. Prove final array
equality for arbitrary initial memory, base register and
source register with Z3 QF_ABV. Test all 384 immediate spellings
separately. Both the old byte and the register input can
have arbitrary upper bits. The search finds add and copy
for both operand classes. It assumes ordinary writable
memory and dead flags. It does not prove motion or alias
safety across IR instructions.

### Checks

A separate solver check compared all six ADD flags against
widened carry, nibble carry, signed overflow, sign, zero and
byte parity for every literal spelling and a symbolic register.
All 385 checks gave unsat. With 48 QEMU cases per property,
the three new properties cover 5,040 executions and the
existing register overload another 336. The property audit
detected 1,225 observable mutations across those four groups.

Use wide objdump output to keep long displacements and their
immediates on one line. The previous parser counted wrapped
bytes as extra instructions. The x64 differential test checks
142 forms against GNU as, rejects 24 invalid statements and
round trips 680 bytes without a raw fallback.

Three temporary changes test the search. Changing the
register update to subtraction reclassifies the same
mnemonic as subtraction. Inverting the parity expression
fails the independent flag check. Widening the immediate
store to two bytes removes it from the byte matches.

Regenerate the affected query goldens for the three new
forms, the overlay's local identifier and two line numbers.
All 186 comparisons across 35 cases agree with C, C++,
Python, Rust, TypeScript and the reference encoding check.
The full local suite was still running at publication.

## R277 Combine private index and displacement operations

Look for two adjacent stages of address formation in a
block where the first address is private to the second.
One has a constant byte displacement that fits signed 32
bits. The other has a 64-bit index with stride 1, 2, 4 or 8.
Require address space zero and 64-bit pointer indices.
Construct one plain GEP with the same stride and displacement
using a byte array as the source element type. Drop the
original inbounds and no-wrap promises. Let the existing
address selector handle the result.

OffsetLast handles the index followed by the displacement
(775 pairs). OffsetFirst handles the reverse (70). Both
rewrites 817 pairs because earlier replacements can prevent
later matches. The Join variants additionally require a phi
consumer (144, 20 and 164 pairs). Verify each changed function,
compare 10,500 frames and check streams. Use R274's LZ4
protocol with seeds starting at 278.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| OffsetLast | -77,619 | +76 | +23,080 | -97,873 | +11,876 | -288,217 |
| OffsetFirst | +112,466 | +164,842 | 0 | -44 | 0 | +668,519 |
| Both | +34,847 | +164,918 | +23,080 | -97,917 | +11,876 | +380,302 |
| JoinLast | -77,615 | 0 | +23,124 | -97,837 | +11,876 | -288,469 |
| JoinFirst | +112,466 | +164,842 | 0 | -44 | 0 | +668,519 |
| JoinBoth | +34,851 | +164,842 | +23,124 | -97,881 | +11,876 | +380,050 |

### Matched entry addresses

| Input | OffsetLast | OffsetFirst | Both | JoinLast | JoinFirst | JoinBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9983 [0.9882, 1.0093] | 0.9972 [0.9803, 1.0106] | 0.9952 [0.9843, 1.0082] | 0.9983 [0.9871, 1.0090] | 1.0064 [0.9953, 1.0180] | 1.0010 [0.9877, 1.0169] |
| Code | 0.9944 [0.9817, 1.0080] | 0.9827 [0.9706, 1.0022] | 1.0031 [0.9905, 1.0188] | 0.9867 [0.9740, 1.0005] | 0.9963 [0.9801, 1.0103] | 0.9985 [0.9868, 1.0199] |
| PDF | 1.0041 [0.9628, 1.0366] | 0.9904 [0.9641, 1.0182] | 0.9942 [0.9673, 1.0237] | 0.9980 [0.9531, 1.0339] | 1.0118 [0.9843, 1.0430] | 0.9884 [0.9625, 1.0234] |
| Periodic | 1.0063 [0.9853, 1.0252] | 0.9980 [0.9772, 1.0153] | 1.0095 [0.9944, 1.0296] | 0.9982 [0.9825, 1.0191] | 1.0078 [0.9939, 1.0213] | 0.9928 [0.9734, 1.0112] |
| DVI | 0.9888 [0.9675, 1.0095] | 1.0039 [0.9810, 1.0267] | 1.0021 [0.9870, 1.0260] | 0.9769 [0.9608, 0.9908] | 0.9850 [0.9643, 1.0046] | 0.9847 [0.9655, 1.0069] |
| SQLite | 0.9867 [0.9683, 1.0077] | 1.0008 [0.9786, 1.0262] | 1.0227 [1.0092, 1.0443] | 0.9968 [0.9716, 1.0235] | 0.9960 [0.9711, 1.0212] | 1.0029 [0.9826, 1.0237] |
| Geometric mean | 0.9964 | 0.9955 | 1.0044 | 0.9924 | 1.0005 | 0.9947 |

### Natural placement against Clang

| Input | Control | OffsetLast | OffsetFirst | Both | JoinLast | JoinFirst | JoinBoth |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0866 [1.0600, 1.1445] | 1.0991 [1.0658, 1.1311] | 1.0858 [1.0491, 1.1022] | 1.1043 [1.0737, 1.1369] | 1.0854 [1.0542, 1.1055] | 1.0878 [1.0654, 1.1097] | 1.0949 [1.0643, 1.1277] |
| Code | 1.0867 [1.0449, 1.1097] | 1.0913 [1.0561, 1.1225] | 1.0729 [1.0422, 1.1071] | 1.1114 [1.0966, 1.1327] | 1.1002 [1.0551, 1.1375] | 1.0952 [1.0607, 1.1174] | 1.0945 [1.0583, 1.1084] |
| PDF | 0.8512 [0.8161, 0.8961] | 0.8314 [0.8144, 0.8566] | 0.8583 [0.8251, 0.8857] | 0.8390 [0.8003, 0.8761] | 0.8625 [0.8182, 0.9106] | 0.8685 [0.8377, 0.9343] | 0.8657 [0.8079, 0.9123] |
| Periodic | 1.0911 [1.0666, 1.1236] | 1.1387 [1.0789, 1.1759] | 1.1098 [1.0655, 1.1519] | 1.0955 [1.0550, 1.1361] | 1.1221 [1.0855, 1.1623] | 1.1389 [1.1115, 1.1735] | 1.1169 [1.0826, 1.1455] |
| DVI | 1.0446 [1.0018, 1.0808] | 1.0653 [1.0355, 1.0875] | 1.0447 [0.9997, 1.0889] | 1.0291 [1.0084, 1.0804] | 1.0454 [1.0294, 1.0772] | 1.0530 [1.0298, 1.1015] | 1.0389 [1.0163, 1.0758] |
| SQLite | 1.0241 [0.9627, 1.0935] | 1.0170 [0.9791, 1.0726] | 1.0534 [0.9927, 1.1202] | 1.0534 [0.9943, 1.0988] | 1.0520 [0.9627, 1.1140] | 1.0152 [0.9764, 1.0485] | 1.0235 [0.9621, 1.0994] |
| Geometric mean | 1.0270 | 1.0351 | 1.0339 | 1.0341 | 1.0408 | 1.0392 | 1.0354 |

R274's 11,424 LZ4 block checks also pass. The order of the
operations matters. Combining a leading displacement at a
join adds 164,842 stack operands while eliminating only 44
LEAs on the six round trips.

## R278 Compare peeling and pairing on seven block loops

Select innermost loops with a preheader, a single latch,
4 to 10 blocks, at most 96 instructions and at least one
side-effect-free R199 pointer choice. Allow simple memory
operations and scalar arithmetic. Exclude address-taken
blocks, non-branch terminators and duplicate successors.
Four loops in `ZSTD_compressBlock_doubleFast` qualify, each
with seven blocks and two pointer choices.

Closed uses LLVM's formLCSSA utility to place live results
on the loop exits. This is a diagnostic dependency in the
experiment. Fiat constructs all copies itself. For Pair,
substitute each original backedge input for the corresponding
header phi in the second visit. Redirect the first backedge
to the copy and reconnect the copied latch to the header.
Peel makes a separate first visit from the preheader, with
the original loop taking over afterwards. Duplicate the exit
phi inputs on every copied edge and preserve every guard.
Verify SSA before emitting either treatment.

Group places loop blocks consecutively in their original
IR order. PairGroup and PeelGroup do that for both visits,
first visit followed by second. Compare with R269 Control
and use 64 trials per placement starting at seed 279.
Check all three streams and 10,500 frames. The full repository
suite ran on separate cores at the same time. Use the paired
comparisons within this run. Natural Clang ratios here
should not be compared directly with R261.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Closed | +1,521,402 | +265,719 | +477,087 | 0 | +326,908 | +7,341,319 |
| Pair | +3,518,995 | +1,543,084 | +881,263 | 0 | +328,202 | +11,877,609 |
| PairGroup | +3,534,135 | +1,543,084 | +881,263 | 0 | +410,993 | +10,651,368 |
| Peel | +5,889,447 | +3,997,968 | +1,151,432 | 0 | +428,429 | +22,298,771 |
| PeelGroup | +5,920,267 | +3,997,968 | +1,151,432 | 0 | +639,251 | +21,437,191 |
| Group | -156,556 | 0 | 0 | 0 | +154,838 | -2,249,912 |

### Matched entry addresses

| Input | Closed | Pair | PairGroup | Peel | PeelGroup | Group |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0232 [1.0028, 1.0472] | 1.0309 [1.0034, 1.0521] | 1.0260 [1.0084, 1.0514] | 1.0713 [1.0514, 1.0960] | 1.0655 [1.0474, 1.0911] | 1.0134 [0.9931, 1.0335] |
| Code | 1.0203 [1.0110, 1.0308] | 1.0185 [1.0104, 1.0366] | 1.0269 [1.0153, 1.0394] | 1.0600 [1.0520, 1.0680] | 1.0587 [1.0469, 1.0692] | 0.9983 [0.9830, 1.0073] |
| PDF | 1.0213 [1.0084, 1.0378] | 1.0247 [1.0115, 1.0422] | 1.0186 [1.0016, 1.0323] | 1.1138 [1.0975, 1.1309] | 1.1011 [1.0888, 1.1111] | 0.9856 [0.9733, 0.9987] |
| Periodic | 0.9993 [0.9827, 1.0166] | 1.0125 [0.9943, 1.0263] | 1.0004 [0.9874, 1.0141] | 1.0158 [1.0047, 1.0332] | 1.0189 [1.0064, 1.0316] | 1.0054 [0.9937, 1.0176] |
| DVI | 1.0222 [1.0152, 1.0279] | 1.0283 [1.0197, 1.0363] | 1.0299 [1.0213, 1.0378] | 1.0616 [1.0531, 1.0770] | 1.0737 [1.0615, 1.0817] | 1.0060 [0.9968, 1.0149] |
| SQLite | 1.0214 [1.0143, 1.0285] | 1.0227 [1.0138, 1.0298] | 1.0238 [1.0153, 1.0344] | 1.0608 [1.0472, 1.0678] | 1.0579 [1.0522, 1.0675] | 1.0014 [0.9909, 1.0090] |
| Geometric mean | 1.0179 | 1.0229 | 1.0209 | 1.0635 | 1.0624 | 1.0017 |

### Natural placement against Clang

| Input | Control | Closed | Pair | PairGroup | Peel | PeelGroup | Group |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.1483 [1.0798, 1.2038] | 1.1267 [1.0580, 1.1738] | 1.1506 [1.1029, 1.2011] | 1.1113 [1.0791, 1.1337] | 1.1555 [1.1126, 1.2007] | 1.2238 [1.1634, 1.2737] | 1.1287 [1.0788, 1.1830] |
| Code | 1.1025 [1.0663, 1.1147] | 1.1183 [1.1044, 1.1360] | 1.1276 [1.1008, 1.1492] | 1.1251 [1.1064, 1.1553] | 1.1646 [1.1416, 1.1782] | 1.1749 [1.1413, 1.1986] | 1.0921 [1.0719, 1.1124] |
| PDF | 1.1550 [1.1314, 1.1790] | 1.2032 [1.1645, 1.2315] | 1.2152 [1.1821, 1.2433] | 1.1694 [1.1357, 1.1898] | 1.3209 [1.2712, 1.3504] | 1.2698 [1.2298, 1.3074] | 1.1649 [1.1239, 1.1915] |
| Periodic | 1.2049 [1.1695, 1.2532] | 1.2164 [1.1856, 1.2506] | 1.2130 [1.1912, 1.2546] | 1.2368 [1.1878, 1.2674] | 1.2606 [1.2248, 1.2947] | 1.2683 [1.2288, 1.3026] | 1.2181 [1.1714, 1.2453] |
| DVI | 1.1161 [1.1061, 1.1441] | 1.1400 [1.1199, 1.1534] | 1.1425 [1.1281, 1.1534] | 1.1478 [1.1360, 1.1553] | 1.1838 [1.1733, 1.1917] | 1.1950 [1.1747, 1.2211] | 1.1291 [1.1124, 1.1417] |
| SQLite | 1.1113 [1.0930, 1.1317] | 1.1311 [1.1084, 1.1387] | 1.1394 [1.1129, 1.1578] | 1.1660 [1.1309, 1.1893] | 1.1749 [1.1584, 1.2014] | 1.1759 [1.1519, 1.1899] | 1.1313 [1.1182, 1.1540] |
| Geometric mean | 1.1392 | 1.1553 | 1.1642 | 1.1587 | 1.2086 | 1.2173 | 1.1434 |

The function grows from 20,035 bytes to 22,073 for Closed,
24,329 for Pair and 24,158 for Peel. The extra exit values
compete for homes even when no copy of the loop is present.
All variants lose at matched addresses.

## R279 Cross loop allocation with argument and frame policies

Enable earlier allocation options alongside R261 on 1.6.0.
Keep the same optimized BMI2 bitcode and all eight R261
switches. Rescue applies the R120 short interval repair
in loops. Hot also works backwards from allocated results
to coalesce a chain of tied producers. ABI combines entry
homes, binding incoming arguments and delaying the frame
past eligible exits. Entry, Bind and Wrap apply these
individually. Try ABI with each loop policy too.

The two loop policies try 413 repairs and succeed 21 times.
Hot coalesces 83 chains. ABI reserves 63 inputs, forwards
218 arguments and guards 62 frames. Check all streams,
13,500 Zstd frames and 14,688 LZ4 blocks. The table below
gives changes from six round trips per codec. Stack counts
are instructions with RSP-based operands.

| Policy | LZ4 instructions | LZ4 stack | zlib instructions | zlib stack | Zstd instructions | Zstd stack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Rescue | 0 | 0 | -17,530 | -34,770 | +1,781,074 | +1,459,094 |
| Hot | -149,817 | 0 | -17,572 | -34,770 | +1,616,055 | +1,459,094 |
| ABI | +97,798 | 0 | -343 | 0 | -161 | -24 |
| RescueABI | +97,798 | 0 | -17,873 | -34,770 | +1,779,995 | +1,459,070 |
| HotABI | -52,019 | 0 | -17,915 | -34,770 | +1,614,976 | +1,459,070 |
| Entry | +97,798 | 0 | -343 | 0 | +31 | 0 |
| Bind | 0 | 0 | 0 | 0 | -76 | 0 |
| Wrap | 0 | 0 | 0 | 0 | -132 | -24 |

Run 40 trials per placement on each of the six R225 inputs,
starting seed 280. The first three time ratios use matching
entries against Control. The last compares Zstd with Clang
at natural addresses. Build times are medians of the six
placement harness medians. Use R261 for a direct compiler
comparison.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rescue | 523.3 | 1.0168 | 0.9960 | 1.0040 | 1.1293 |
| Hot | 530.6 | 1.0138 | 1.0007 | 0.9970 | 1.1262 |
| ABI | 565.1 | 1.0017 | 1.0093 | 1.0014 | 1.1158 |
| RescueABI | 534.1 | 1.0166 | 1.0034 | 1.0010 | 1.1294 |
| HotABI | 544.1 | 1.0129 | 0.9971 | 1.0040 | 1.1259 |
| Entry | 531.6 | 1.0040 | 1.0089 | 1.0037 | 1.1146 |
| Bind | 547.2 | 1.0018 | 0.9941 | 1.0045 | 1.1045 |
| Wrap | 501.5 | 1.0028 | 1.0046 | 1.0045 | 1.1151 |

The median of the six control build medians was 508.6 ms.

### Zstd

| Input | Rescue | Hot | ABI | RescueABI | HotABI | Entry | Bind | Wrap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0160 [1.0053, 1.0259] | 1.0105 [0.9968, 1.0216] | 0.9914 [0.9828, 1.0087] | 1.0189 [1.0099, 1.0267] | 1.0169 [1.0047, 1.0290] | 1.0019 [0.9937, 1.0120] | 0.9929 [0.9817, 0.9999] | 1.0064 [0.9932, 1.0122] |
| Code | 1.0211 [1.0054, 1.0337] | 1.0177 [1.0034, 1.0289] | 0.9991 [0.9898, 1.0161] | 1.0152 [0.9925, 1.0349] | 1.0200 [1.0046, 1.0310] | 0.9953 [0.9807, 1.0081] | 0.9916 [0.9775, 1.0042] | 1.0078 [0.9952, 1.0245] |
| PDF | 1.0087 [0.9853, 1.0294] | 1.0010 [0.9862, 1.0248] | 1.0111 [0.9911, 1.0287] | 1.0033 [0.9847, 1.0153] | 0.9960 [0.9740, 1.0102] | 1.0123 [0.9965, 1.0293] | 1.0118 [0.9784, 1.0332] | 0.9997 [0.9850, 1.0173] |
| Periodic | 1.0284 [1.0061, 1.0499] | 1.0207 [1.0094, 1.0398] | 1.0047 [0.9862, 1.0164] | 1.0377 [1.0211, 1.0566] | 1.0263 [1.0134, 1.0422] | 1.0140 [1.0029, 1.0278] | 1.0055 [0.9898, 1.0183] | 0.9899 [0.9779, 1.0032] |
| DVI | 1.0125 [1.0032, 1.0216] | 1.0164 [1.0068, 1.0266] | 1.0034 [0.9952, 1.0107] | 1.0131 [1.0030, 1.0220] | 1.0111 [1.0031, 1.0213] | 0.9984 [0.9904, 1.0065] | 1.0012 [0.9892, 1.0085] | 1.0063 [0.9954, 1.0160] |
| SQLite | 1.0142 [0.9973, 1.0329] | 1.0163 [0.9993, 1.0288] | 1.0006 [0.9861, 1.0203] | 1.0120 [1.0016, 1.0250] | 1.0076 [0.9924, 1.0269] | 1.0025 [0.9803, 1.0201] | 1.0081 [0.9910, 1.0292] | 1.0070 [0.9895, 1.0203] |

### LZ4

| Input | Rescue | Hot | ABI | RescueABI | HotABI | Entry | Bind | Wrap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9922 [0.9802, 1.0021] | 0.9942 [0.9779, 1.0089] | 1.0097 [0.9976, 1.0169] | 1.0054 [0.9920, 1.0191] | 0.9976 [0.9885, 1.0133] | 1.0090 [0.9955, 1.0190] | 1.0012 [0.9864, 1.0171] | 1.0016 [0.9864, 1.0148] |
| Code | 0.9963 [0.9811, 1.0097] | 1.0010 [0.9836, 1.0173] | 1.0067 [0.9884, 1.0228] | 1.0141 [1.0032, 1.0324] | 0.9957 [0.9771, 1.0062] | 1.0004 [0.9846, 1.0168] | 0.9900 [0.9772, 1.0097] | 1.0024 [0.9882, 1.0172] |
| PDF | 0.9870 [0.9508, 1.0418] | 1.0140 [0.9800, 1.0552] | 1.0266 [0.9835, 1.0682] | 1.0060 [0.9704, 1.0591] | 1.0096 [0.9732, 1.0325] | 1.0257 [0.9965, 1.0683] | 0.9998 [0.9591, 1.0351] | 1.0183 [0.9735, 1.0427] |
| Periodic | 0.9923 [0.9751, 1.0142] | 0.9940 [0.9757, 1.0194] | 0.9975 [0.9869, 1.0174] | 0.9997 [0.9767, 1.0203] | 0.9831 [0.9645, 1.0096] | 1.0056 [0.9823, 1.0233] | 0.9806 [0.9719, 0.9958] | 1.0029 [0.9847, 1.0256] |
| DVI | 0.9951 [0.9900, 1.0073] | 1.0034 [0.9908, 1.0161] | 1.0103 [0.9950, 1.0231] | 0.9969 [0.9869, 1.0106] | 0.9985 [0.9862, 1.0095] | 1.0121 [1.0018, 1.0205] | 0.9884 [0.9765, 1.0040] | 1.0034 [0.9885, 1.0176] |
| SQLite | 1.0133 [0.9938, 1.0426] | 0.9980 [0.9772, 1.0163] | 1.0050 [0.9867, 1.0200] | 0.9983 [0.9880, 1.0196] | 0.9985 [0.9821, 1.0158] | 1.0010 [0.9900, 1.0253] | 1.0045 [0.9866, 1.0305] | 0.9990 [0.9824, 1.0187] |

### zlib

| Input | Rescue | Hot | ABI | RescueABI | HotABI | Entry | Bind | Wrap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0116 [0.9997, 1.0249] | 1.0017 [0.9896, 1.0152] | 1.0066 [0.9952, 1.0276] | 1.0125 [0.9970, 1.0265] | 1.0214 [1.0044, 1.0402] | 1.0138 [0.9975, 1.0352] | 1.0097 [0.9954, 1.0298] | 1.0080 [0.9945, 1.0183] |
| Code | 1.0012 [0.9918, 1.0194] | 1.0020 [0.9884, 1.0198] | 1.0018 [0.9865, 1.0147] | 1.0096 [0.9918, 1.0232] | 0.9976 [0.9887, 1.0150] | 1.0023 [0.9914, 1.0176] | 1.0143 [0.9943, 1.0233] | 1.0183 [1.0063, 1.0293] |
| PDF | 1.0111 [0.9910, 1.0267] | 0.9910 [0.9770, 1.0115] | 1.0042 [0.9892, 1.0152] | 0.9847 [0.9641, 1.0009] | 0.9933 [0.9845, 1.0161] | 0.9898 [0.9682, 1.0158] | 1.0038 [0.9801, 1.0249] | 1.0093 [0.9903, 1.0230] |
| Periodic | 1.0067 [0.9876, 1.0232] | 1.0005 [0.9906, 1.0189] | 1.0002 [0.9848, 1.0190] | 1.0006 [0.9852, 1.0145] | 1.0153 [0.9907, 1.0317] | 1.0037 [0.9931, 1.0206] | 0.9993 [0.9828, 1.0185] | 1.0004 [0.9858, 1.0172] |
| DVI | 0.9957 [0.9863, 1.0137] | 1.0001 [0.9885, 1.0125] | 0.9961 [0.9805, 1.0112] | 1.0005 [0.9798, 1.0164] | 0.9988 [0.9907, 1.0096] | 1.0014 [0.9845, 1.0234] | 0.9921 [0.9812, 1.0059] | 0.9953 [0.9867, 1.0072] |
| SQLite | 0.9977 [0.9764, 1.0233] | 0.9869 [0.9716, 1.0003] | 0.9996 [0.9732, 1.0195] | 0.9986 [0.9745, 1.0241] | 0.9978 [0.9785, 1.0212] | 1.0116 [0.9894, 1.0299] | 1.0083 [0.9899, 1.0278] | 0.9957 [0.9765, 1.0159] |

The full local `make check` started in R276 finished with
`ALL GREEN`, including the cross-port tests.

## R280 Cross count projection and composed addresses with byte updates

Combine three changes to the path from a scan result to
a byte store. Count lets an i32 truncation use the 64-bit
home of a register count. For a defined input the number
of leading zeros, trailing zeros or set bits cannot exceed
64. Address adds R277 JoinLast. Low uses the byte addition
from R275 with the original input register.

Use the R274 protocol with seeds starting at 281.
Check 12,000 Zstd frames and 13,056 LZ4 blocks before
running 96 trials per placement. Count applies to 79
operations, Address to 144 and Low to 13. Here are
the changes over six LZ4 round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Count | -33,177 | 0 | -74,700 | 0 | 0 | -99,531 |
| Address | -77,615 | 0 | +23,124 | -97,837 | +11,876 | -288,469 |
| CountAddress | -152,315 | 0 | -51,576 | -97,837 | +11,876 | -388,000 |
| Low | -368,766 | 0 | -173,122 | 0 | 0 | -1,328,689 |
| CountLow | -443,466 | 0 | -247,822 | 0 | 0 | -1,428,220 |
| AddressLow | -401,343 | 0 | -63,437 | -97,837 | +11,876 | -1,482,044 |
| All | -476,043 | 0 | -138,137 | -97,837 | +11,876 | -1,581,575 |

### Matched entry addresses

| Input | Count | Address | CountAddress | Low | CountLow | AddressLow | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9921 [0.9726, 1.0048] | 0.9882 [0.9738, 0.9985] | 0.9819 [0.9657, 1.0054] | 1.0023 [0.9860, 1.0187] | 0.9819 [0.9716, 0.9972] | 0.9907 [0.9723, 1.0031] | 0.9876 [0.9715, 1.0031] |
| Code | 0.9952 [0.9841, 1.0024] | 1.0026 [0.9913, 1.0112] | 0.9954 [0.9847, 1.0013] | 0.9933 [0.9831, 1.0046] | 0.9971 [0.9853, 1.0048] | 0.9924 [0.9831, 1.0029] | 0.9888 [0.9818, 1.0006] |
| PDF | 0.9636 [0.9439, 0.9952] | 0.9675 [0.9494, 0.9952] | 0.9543 [0.9357, 0.9815] | 0.9609 [0.9446, 0.9844] | 0.9672 [0.9539, 0.9877] | 0.9729 [0.9559, 0.9898] | 0.9843 [0.9592, 1.0096] |
| Periodic | 0.9973 [0.9853, 1.0095] | 0.9928 [0.9784, 1.0083] | 0.9975 [0.9847, 1.0133] | 0.9808 [0.9610, 0.9936] | 0.9876 [0.9758, 1.0089] | 0.9896 [0.9742, 1.0058] | 0.9874 [0.9735, 1.0015] |
| DVI | 0.9937 [0.9887, 1.0018] | 0.9976 [0.9892, 1.0068] | 0.9980 [0.9884, 1.0101] | 0.9967 [0.9897, 1.0049] | 0.9897 [0.9818, 0.9965] | 1.0005 [0.9920, 1.0109] | 0.9937 [0.9850, 1.0041] |
| SQLite | 0.9828 [0.9722, 0.9956] | 0.9840 [0.9687, 0.9985] | 0.9857 [0.9767, 0.9990] | 0.9878 [0.9744, 1.0033] | 0.9797 [0.9710, 0.9911] | 0.9885 [0.9742, 0.9992] | 0.9779 [0.9698, 0.9908] |
| Geometric mean | 0.9874 | 0.9887 | 0.9853 | 0.9869 | 0.9838 | 0.9890 | 0.9866 |

### Natural placement against Clang

| Input | Control | Count | Address | CountAddress | Low | CountLow | AddressLow | All |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0596 [1.0178, 1.1007] | 1.0765 [1.0483, 1.1186] | 1.0784 [1.0592, 1.0998] | 1.0569 [1.0424, 1.0871] | 1.0473 [1.0105, 1.0786] | 1.0661 [1.0310, 1.0970] | 1.0738 [1.0348, 1.0955] | 1.0610 [1.0438, 1.0896] |
| Code | 1.0699 [1.0502, 1.0945] | 1.0853 [1.0641, 1.1142] | 1.0741 [1.0453, 1.0912] | 1.0653 [1.0454, 1.0920] | 1.0592 [1.0420, 1.0882] | 1.0666 [1.0410, 1.0871] | 1.0791 [1.0616, 1.1013] | 1.0690 [1.0429, 1.0895] |
| PDF | 0.8887 [0.8548, 0.9235] | 0.9005 [0.8632, 0.9505] | 0.9132 [0.8738, 0.9324] | 0.9141 [0.8933, 0.9433] | 0.8800 [0.8634, 0.9119] | 0.9378 [0.8972, 0.9646] | 0.9128 [0.8943, 0.9300] | 0.8854 [0.8451, 0.9294] |
| Periodic | 1.0924 [1.0677, 1.1211] | 1.0939 [1.0515, 1.1211] | 1.1230 [1.0863, 1.1570] | 1.1267 [1.0910, 1.1456] | 1.0847 [1.0655, 1.1154] | 1.0946 [1.0722, 1.1263] | 1.1053 [1.0754, 1.1433] | 1.1025 [1.0557, 1.1207] |
| DVI | 1.0782 [1.0610, 1.0934] | 1.0855 [1.0592, 1.0946] | 1.0704 [1.0574, 1.0848] | 1.0669 [1.0507, 1.0802] | 1.0876 [1.0687, 1.0981] | 1.0678 [1.0489, 1.0829] | 1.0792 [1.0684, 1.0963] | 1.0633 [1.0396, 1.0779] |
| SQLite | 1.0661 [1.0351, 1.0918] | 1.0632 [1.0491, 1.0848] | 1.0611 [1.0419, 1.0743] | 1.0862 [1.0524, 1.1127] | 1.0739 [1.0488, 1.0981] | 1.0637 [1.0423, 1.0805] | 1.0769 [1.0406, 1.1101] | 1.0815 [1.0661, 1.0988] |
| Geometric mean | 1.0400 | 1.0484 | 1.0512 | 1.0505 | 1.0360 | 1.0482 | 1.0524 | 1.0411 |

## R281 Compare early reads with conditional memory tests

The R136 transform splits a Boolean operation into branches
when one value can decide the outcome. Focus on the four
cases where an earlier block defines a comparison and the
other comparison consumes two adjacent private reads.
All four occur in `ZSTD_compressBlock_doubleFast`.

Keep retains the original LLVM operation. Eager splits
the tests and keeps both reads ahead of the first branch.
DataFirst tests the loaded data before the earlier predicate.
The reads in both variants were unconditional in the input.
Check the transformed IR and compare 10,500 frames. Moving
the first predicate into the data continuation produced
DataFirst's exact object. Attempts to sink more address
operations produced the control object. Drop those three
duplicates before timing.

Use 96 trials per placement on Zstd with seeds starting
at 282. Count changes over six round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Keep | +1,662,326 | +297,796 | +119,721 | 0 | -18,116 | +6,823,704 |
| Eager | +274,747 | 0 | 0 | 0 | 0 | +824,241 |
| DataFirst | -348,289 | -258,314 | +49,299 | 0 | -258,314 | -2,252,568 |

### Matched entry addresses

| Input | Keep | Eager | DataFirst |
| --- | ---: | ---: | ---: |
| Source | 1.0146 [1.0087, 1.0241] | 0.9905 [0.9816, 1.0038] | 1.0010 [0.9942, 1.0102] |
| Code | 1.0090 [1.0038, 1.0139] | 0.9954 [0.9895, 1.0029] | 0.9968 [0.9905, 1.0036] |
| PDF | 1.0441 [1.0266, 1.0607] | 1.0017 [0.9897, 1.0127] | 0.9931 [0.9726, 1.0083] |
| Periodic | 1.0099 [0.9980, 1.0173] | 1.0021 [0.9913, 1.0167] | 1.0072 [1.0002, 1.0163] |
| DVI | 1.0123 [1.0053, 1.0177] | 1.0040 [0.9983, 1.0098] | 1.0006 [0.9947, 1.0068] |
| SQLite | 1.0072 [1.0017, 1.0139] | 0.9981 [0.9915, 1.0060] | 1.0052 [0.9960, 1.0114] |
| Geometric mean | 1.0161 | 0.9986 | 1.0006 |

### Natural placement against Clang

| Input | Control | Keep | Eager | DataFirst |
| --- | ---: | ---: | ---: | ---: |
| Source | 1.0727 [1.0523, 1.1034] | 1.0829 [1.0580, 1.1152] | 1.0739 [1.0440, 1.0880] | 1.0693 [1.0500, 1.0985] |
| Code | 1.1156 [1.0965, 1.1226] | 1.1240 [1.1051, 1.1417] | 1.1063 [1.0928, 1.1335] | 1.1075 [1.0924, 1.1222] |
| PDF | 1.1772 [1.1346, 1.1919] | 1.2094 [1.1695, 1.2467] | 1.1423 [1.1339, 1.1744] | 1.1378 [1.1181, 1.1662] |
| Periodic | 1.1914 [1.1662, 1.2382] | 1.2319 [1.1976, 1.2616] | 1.2252 [1.1973, 1.2564] | 1.2290 [1.1796, 1.2504] |
| DVI | 1.1115 [1.0933, 1.1279] | 1.1177 [1.1046, 1.1304] | 1.1151 [1.1045, 1.1296] | 1.1038 [1.0979, 1.1178] |
| SQLite | 1.1122 [1.1032, 1.1296] | 1.1158 [1.1057, 1.1359] | 1.1150 [1.1063, 1.1297] | 1.1188 [1.1061, 1.1324] |
| Geometric mean | 1.1294 | 1.1457 | 1.1287 | 1.1266 |

## R282 Repeat count and byte updates across twelve Silesia inputs

Take the first 256 KiB of each Silesia file. R249 used
these prefixes too. Keep the R280 objects and use Count,
Low, CountLow and All with 80 trials per placement,
starting seed 283. Check LZ4 streams. The first table
compares with R261 Control at matching addresses. The
second compares all five builds against Clang at natural
addresses. Each cell shows the time ratio with a paired
95% bootstrap interval.


### Matched entry addresses

| Input | Count | Low | CountLow | All |
| --- | ---: | ---: | ---: | ---: |
| dickens | 0.9948 [0.9864, 1.0067] | 0.9982 [0.9889, 1.0064] | 1.0009 [0.9894, 1.0082] | 0.9975 [0.9874, 1.0059] |
| mozilla | 0.9910 [0.9771, 1.0100] | 0.9989 [0.9857, 1.0103] | 0.9893 [0.9762, 1.0035] | 1.0094 [0.9882, 1.0215] |
| mr | 0.9801 [0.9667, 0.9938] | 1.0064 [0.9899, 1.0190] | 0.9853 [0.9769, 0.9988] | 0.9970 [0.9819, 1.0085] |
| nci | 1.0106 [0.9962, 1.0263] | 0.9960 [0.9801, 1.0074] | 0.9890 [0.9771, 1.0040] | 1.0101 [0.9955, 1.0283] |
| ooffice | 0.9952 [0.9815, 1.0097] | 0.9815 [0.9687, 1.0002] | 0.9984 [0.9772, 1.0145] | 0.9883 [0.9703, 1.0069] |
| osdb | 0.9925 [0.9718, 1.0155] | 1.0028 [0.9785, 1.0160] | 1.0028 [0.9820, 1.0231] | 1.0075 [0.9899, 1.0279] |
| reymont | 0.9813 [0.9724, 0.9956] | 0.9990 [0.9891, 1.0073] | 0.9892 [0.9788, 0.9988] | 0.9888 [0.9745, 1.0008] |
| samba | 0.9905 [0.9805, 1.0064] | 1.0013 [0.9866, 1.0094] | 0.9906 [0.9805, 1.0040] | 0.9909 [0.9793, 1.0053] |
| sao | 1.0012 [0.9892, 1.0109] | 1.0000 [0.9871, 1.0107] | 0.9954 [0.9863, 1.0072] | 1.0008 [0.9908, 1.0101] |
| webster | 0.9932 [0.9830, 1.0065] | 0.9950 [0.9849, 1.0057] | 0.9889 [0.9804, 0.9987] | 0.9990 [0.9900, 1.0066] |
| x-ray | 0.9828 [0.9636, 0.9942] | 0.9960 [0.9701, 1.0156] | 0.9892 [0.9700, 1.0079] | 0.9958 [0.9740, 1.0082] |
| xml | 1.0001 [0.9766, 1.0194] | 0.9935 [0.9726, 1.0154] | 0.9898 [0.9724, 1.0143] | 0.9868 [0.9707, 1.0051] |
| Geometric mean | 0.9927 | 0.9974 | 0.9924 | 0.9976 |

### Natural placement against Clang

| Input | Control | Count | Low | CountLow | All |
| --- | ---: | ---: | ---: | ---: | ---: |
| dickens | 1.0548 [1.0427, 1.0740] | 1.0683 [1.0496, 1.0812] | 1.0663 [1.0491, 1.0893] | 1.0619 [1.0440, 1.0812] | 1.0642 [1.0345, 1.0834] |
| mozilla | 0.9879 [0.9745, 1.0114] | 1.0038 [0.9924, 1.0208] | 1.0009 [0.9751, 1.0297] | 1.0019 [0.9883, 1.0324] | 1.0137 [0.9778, 1.0399] |
| mr | 1.0545 [1.0347, 1.0981] | 1.0450 [1.0251, 1.0696] | 1.0681 [1.0474, 1.0864] | 1.0493 [1.0333, 1.0696] | 1.0401 [1.0284, 1.0549] |
| nci | 1.0841 [1.0565, 1.1156] | 1.0819 [1.0491, 1.1185] | 1.0456 [1.0240, 1.1009] | 1.0858 [1.0498, 1.1165] | 1.0866 [1.0611, 1.1095] |
| ooffice | 1.0501 [1.0298, 1.0750] | 1.0760 [1.0551, 1.1128] | 1.0523 [1.0227, 1.0869] | 1.0564 [1.0240, 1.1044] | 1.0409 [1.0162, 1.0722] |
| osdb | 1.0577 [1.0324, 1.0832] | 1.0607 [1.0371, 1.0903] | 1.0109 [0.9846, 1.0631] | 1.0438 [1.0003, 1.0681] | 1.0450 [1.0087, 1.0715] |
| reymont | 1.0648 [1.0431, 1.0803] | 1.0615 [1.0336, 1.0786] | 1.0631 [1.0459, 1.0788] | 1.0654 [1.0439, 1.0839] | 1.0797 [1.0509, 1.0962] |
| samba | 1.0375 [1.0172, 1.0504] | 1.0480 [1.0278, 1.0977] | 1.0409 [1.0135, 1.0648] | 1.0477 [1.0250, 1.0687] | 1.0211 [1.0003, 1.0573] |
| sao | 1.0292 [1.0079, 1.0421] | 1.0184 [0.9804, 1.0341] | 1.0063 [0.9908, 1.0342] | 0.9810 [0.9724, 0.9956] | 0.9972 [0.9748, 1.0176] |
| webster | 1.0511 [1.0239, 1.0725] | 1.0675 [1.0513, 1.1071] | 1.0746 [1.0438, 1.0875] | 1.0537 [1.0371, 1.0701] | 1.0401 [1.0188, 1.0644] |
| x-ray | 0.9551 [0.9205, 0.9857] | 0.9803 [0.9450, 1.0155] | 0.9487 [0.9131, 0.9793] | 0.9342 [0.9002, 0.9661] | 0.9670 [0.9127, 0.9877] |
| xml | 1.0897 [1.0471, 1.1030] | 1.0557 [1.0204, 1.1028] | 1.0600 [1.0144, 1.0866] | 1.0376 [1.0203, 1.0751] | 1.0443 [1.0102, 1.0818] |
| Geometric mean | 1.0424 | 1.0468 | 1.0358 | 1.0341 | 1.0361 |

## R283 Compare memory destinations and backward coalescing across three codecs

Start from R279 Control. Test R275 Low (Byte), R230 Index
and R265 Read. Filter out a shared destination before
loading a multiply constant. Check for address overlap at
emission. Memory combines these rules. The module has
13 byte updates, 69 unary memory updates and 443 wide
literal multiplies with folded loads.

Chains applies backward coalescing without attempting spill
repair. Hot restricts the backward walk to loops, also
without spill repair. All and HotMemory add these policies
to Memory. Verify the mode counters as well as the objects.
An initial harness assignment was overwritten by the command
line mode. Its identical object hashes caught the problem
before timing. The corrected Chains and Hot select 392 and
83 chains, rising to 430 and 99 with Memory.

Compare 13,500 Zstd frames and 14,688 LZ4 blocks. Here
are executed instruction and RSP operand deltas from the
six round trips per codec.

| Policy | LZ4 instructions | LZ4 stack | zlib instructions | zlib stack | Zstd instructions | Zstd stack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Byte | -368,766 | 0 | 0 | 0 | -17 | 0 |
| Index | 0 | 0 | -1,842,880 | 0 | -2,628,411 | -209,756 |
| Read | -154,117 | 0 | 0 | 0 | -239,476 | 0 |
| Chains | -154,395 | 0 | -557,574 | +856 | +1,580,839 | +2,141,395 |
| Hot | -149,817 | 0 | +1,320 | +856 | +1,956,757 | +2,141,395 |
| Memory | -522,883 | 0 | -1,842,880 | 0 | -2,867,904 | -209,756 |
| All | -914,435 | 0 | -2,400,454 | +856 | -1,286,979 | +1,931,639 |
| HotMemory | -909,857 | 0 | -1,841,560 | +856 | -911,668 | +1,931,639 |

Run 40 trials per placement on each of the six R225 inputs,
starting seed 284. The first three time ratios use matching
entries against Control. The last compares Zstd with Clang
at natural addresses. Build times are medians of the six
placement harness medians. Use R261 for a direct compiler
comparison.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Byte | 526.8 | 0.9939 | 0.9886 | 0.9969 | 1.0779 |
| Index | 530.0 | 0.9835 | 0.9961 | 0.9964 | 1.0650 |
| Read | 498.0 | 0.9984 | 1.0024 | 0.9992 | 1.0722 |
| Chains | 535.7 | 1.0216 | 1.0007 | 0.9918 | 1.1046 |
| Hot | 534.2 | 1.0154 | 1.0052 | 1.0002 | 1.0858 |
| Memory | 539.0 | 0.9787 | 1.0085 | 0.9980 | 1.0925 |
| All | 542.5 | 1.0071 | 1.0021 | 0.9967 | 1.1062 |
| HotMemory | 506.5 | 1.0059 | 0.9985 | 0.9978 | 1.0781 |

The median of the six control build medians was 519.7 ms.

### Zstd

| Input | Byte | Index | Read | Chains | Hot | Memory | All | HotMemory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9896 [0.9676, 1.0083] | 0.9887 [0.9731, 1.0023] | 0.9987 [0.9782, 1.0094] | 1.0044 [0.9811, 1.0195] | 1.0246 [1.0066, 1.0371] | 0.9757 [0.9634, 0.9868] | 1.0005 [0.9845, 1.0160] | 1.0126 [0.9967, 1.0280] |
| Code | 1.0162 [0.9950, 1.0417] | 0.9914 [0.9735, 1.0093] | 0.9998 [0.9703, 1.0187] | 1.0218 [1.0043, 1.0465] | 1.0283 [1.0018, 1.0509] | 0.9991 [0.9808, 1.0206] | 1.0141 [0.9958, 1.0259] | 1.0148 [0.9933, 1.0332] |
| PDF | 0.9922 [0.9584, 1.0309] | 0.9477 [0.9318, 0.9684] | 0.9968 [0.9649, 1.0179] | 1.0097 [0.9759, 1.0363] | 1.0043 [0.9740, 1.0397] | 0.9421 [0.9175, 0.9802] | 0.9778 [0.9443, 0.9979] | 0.9416 [0.9108, 0.9653] |
| Periodic | 0.9790 [0.9570, 1.0136] | 1.0040 [0.9847, 1.0214] | 1.0082 [0.9821, 1.0263] | 1.0441 [1.0133, 1.0765] | 1.0284 [1.0036, 1.0545] | 0.9989 [0.9794, 1.0374] | 1.0381 [1.0093, 1.0650] | 1.0330 [1.0028, 1.0688] |
| DVI | 0.9981 [0.9838, 1.0113] | 0.9974 [0.9809, 1.0161] | 1.0015 [0.9781, 1.0199] | 1.0267 [1.0079, 1.0467] | 1.0145 [1.0013, 1.0327] | 0.9925 [0.9794, 1.0142] | 1.0140 [0.9922, 1.0313] | 1.0120 [0.9964, 1.0271] |
| SQLite | 0.9890 [0.9549, 1.0152] | 0.9728 [0.9515, 0.9888] | 0.9857 [0.9671, 1.0075] | 1.0232 [0.9828, 1.0439] | 0.9929 [0.9658, 1.0228] | 0.9651 [0.9422, 0.9859] | 0.9988 [0.9709, 1.0271] | 1.0242 [0.9906, 1.0473] |

### LZ4

| Input | Byte | Index | Read | Chains | Hot | Memory | All | HotMemory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9892 [0.9671, 1.0083] | 1.0021 [0.9831, 1.0182] | 1.0013 [0.9860, 1.0166] | 0.9978 [0.9845, 1.0075] | 1.0027 [0.9920, 1.0297] | 1.0056 [0.9919, 1.0184] | 1.0010 [0.9778, 1.0199] | 0.9973 [0.9803, 1.0125] |
| Code | 0.9860 [0.9578, 1.0136] | 0.9936 [0.9670, 1.0346] | 1.0059 [0.9702, 1.0375] | 0.9989 [0.9719, 1.0200] | 0.9950 [0.9511, 1.0245] | 1.0122 [0.9889, 1.0331] | 0.9873 [0.9521, 1.0141] | 0.9961 [0.9490, 1.0290] |
| PDF | 0.9894 [0.9521, 1.0425] | 1.0028 [0.9692, 1.0475] | 1.0140 [0.9536, 1.1041] | 1.0315 [0.9944, 1.0772] | 1.0283 [0.9755, 1.0826] | 1.0281 [0.9837, 1.0769] | 1.0341 [0.9581, 1.0698] | 1.0035 [0.9382, 1.0701] |
| Periodic | 0.9830 [0.9640, 1.0187] | 0.9869 [0.9650, 1.0092] | 0.9977 [0.9691, 1.0259] | 0.9969 [0.9675, 1.0251] | 1.0084 [0.9719, 1.0303] | 1.0009 [0.9750, 1.0177] | 1.0080 [0.9845, 1.0254] | 0.9821 [0.9453, 1.0127] |
| DVI | 0.9771 [0.9637, 0.9986] | 1.0032 [0.9871, 1.0247] | 0.9946 [0.9708, 1.0219] | 0.9890 [0.9665, 1.0125] | 0.9913 [0.9630, 1.0216] | 0.9986 [0.9749, 1.0337] | 1.0059 [0.9797, 1.0354] | 1.0160 [0.9874, 1.0398] |
| SQLite | 1.0073 [0.9743, 1.0353] | 0.9880 [0.9636, 1.0144] | 1.0011 [0.9749, 1.0233] | 0.9905 [0.9674, 1.0163] | 1.0060 [0.9708, 1.0493] | 1.0057 [0.9736, 1.0283] | 0.9771 [0.9494, 1.0140] | 0.9963 [0.9683, 1.0203] |

### zlib

| Input | Byte | Index | Read | Chains | Hot | Memory | All | HotMemory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0078 [0.9801, 1.0256] | 0.9839 [0.9688, 1.0028] | 0.9971 [0.9767, 1.0176] | 0.9908 [0.9664, 1.0149] | 0.9951 [0.9702, 1.0179] | 0.9977 [0.9742, 1.0185] | 1.0082 [0.9867, 1.0206] | 0.9998 [0.9715, 1.0151] |
| Code | 0.9815 [0.9449, 1.0013] | 1.0042 [0.9554, 1.0306] | 0.9913 [0.9623, 1.0169] | 0.9924 [0.9578, 1.0201] | 0.9947 [0.9639, 1.0087] | 0.9884 [0.9580, 1.0125] | 0.9773 [0.9396, 1.0027] | 0.9905 [0.9536, 1.0137] |
| PDF | 0.9993 [0.9769, 1.0330] | 1.0093 [0.9827, 1.0289] | 1.0008 [0.9813, 1.0378] | 1.0005 [0.9612, 1.0362] | 1.0162 [0.9945, 1.0365] | 0.9947 [0.9756, 1.0205] | 1.0158 [0.9868, 1.0402] | 0.9957 [0.9683, 1.0295] |
| Periodic | 0.9879 [0.9583, 1.0347] | 0.9835 [0.9521, 1.0226] | 0.9931 [0.9737, 1.0100] | 0.9893 [0.9587, 1.0219] | 0.9978 [0.9601, 1.0274] | 1.0078 [0.9784, 1.0383] | 0.9980 [0.9780, 1.0336] | 1.0132 [0.9820, 1.0404] |
| DVI | 0.9886 [0.9632, 1.0252] | 1.0050 [0.9680, 1.0269] | 1.0128 [0.9673, 1.0399] | 0.9852 [0.9641, 1.0099] | 1.0176 [0.9824, 1.0372] | 1.0013 [0.9730, 1.0254] | 0.9888 [0.9697, 1.0089] | 0.9930 [0.9677, 1.0224] |
| SQLite | 1.0167 [0.9840, 1.0497] | 0.9926 [0.9602, 1.0188] | 1.0004 [0.9681, 1.0173] | 0.9925 [0.9736, 1.0261] | 0.9805 [0.9615, 1.0182] | 0.9979 [0.9712, 1.0244] | 0.9927 [0.9632, 1.0287] | 0.9947 [0.9601, 1.0192] |

## R284 Derive updates for projected distances with a shared input

In one loop block find two distances from the same integer
origin. The first pointer comes from a constant displacement
on the second. Both convert to i64 before subtraction, then
truncate to i32. Require private conversions and subtractions,
64-bit indices in address space zero and at most 32 IR
instructions between the first truncation and second
subtraction. Leave every memory access in order.

Origin computes the distance for the unadjusted pointer and
uses an addition for the displaced result. Displaced starts
with the other distance and subtracts the displacement to
recover the first. The 32 variants truncate both inputs
before evaluating either expression. Use wrapping operations
and plain integer results only. Do not reconstruct pointers
from the narrowed values.

Run the [offset search](projected_offsets.py) with
`PYTHONPATH=tools`. Enumerate six total two-register
LLVM meanings with costed x64 equivalents, both directions
and six choices of update. Ask Z3 whether either the wide
or the narrowed calculation can disagree in its low 32
bits for arbitrary 64-bit inputs and displacement.
Four of the 72 queries prove a match. Both addition and
subtraction admit ADD forward and SUB in reverse at one
cycle and one micro-op for the register form. The proof
starts from flat integer addresses and does not cover
motion of memory operations.

All nine distance pairs in this module have displacement
-2. Check 7,500 Zstd frames, 8,160 LZ4 blocks and all
streams. Use R274's protocol with seeds starting at 285.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Origin | -154,111 | -97,817 | -97,817 | 0 | 0 | -394,058 |
| Displaced | -56,294 | -97,817 | -97,817 | +97,817 | 0 | -112,588 |
| Origin32 | -56,294 | -97,817 | -97,817 | 0 | 0 | -193,644 |
| Displaced32 | -56,294 | -97,817 | -195,634 | +97,817 | 0 | -168,882 |

### Matched entry addresses

| Input | Origin | Displaced | Origin32 | Displaced32 |
| --- | ---: | ---: | ---: | ---: |
| Source | 0.9947 [0.9775, 1.0102] | 0.9901 [0.9693, 1.0016] | 0.9786 [0.9663, 1.0047] | 0.9922 [0.9769, 1.0074] |
| Code | 0.9955 [0.9797, 1.0094] | 1.0200 [1.0003, 1.0412] | 1.0055 [0.9847, 1.0309] | 1.0171 [0.9936, 1.0281] |
| PDF | 0.9951 [0.9582, 1.0274] | 1.0113 [0.9753, 1.0392] | 0.9770 [0.9478, 1.0066] | 1.0125 [0.9810, 1.0621] |
| Periodic | 1.0010 [0.9759, 1.0195] | 1.0011 [0.9815, 1.0212] | 1.0155 [0.9987, 1.0436] | 0.9976 [0.9698, 1.0155] |
| DVI | 1.0006 [0.9870, 1.0162] | 0.9975 [0.9787, 1.0119] | 1.0008 [0.9897, 1.0139] | 0.9949 [0.9790, 1.0116] |
| SQLite | 1.0055 [0.9919, 1.0124] | 0.9938 [0.9818, 1.0073] | 0.9904 [0.9793, 0.9996] | 1.0016 [0.9851, 1.0159] |
| Geometric mean | 0.9987 | 1.0022 | 0.9945 | 1.0026 |

### Natural placement against Clang

| Input | Control | Origin | Displaced | Origin32 | Displaced32 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0633 [1.0210, 1.1021] | 1.0675 [1.0236, 1.0863] | 1.0484 [1.0342, 1.0888] | 1.0719 [1.0458, 1.1049] | 1.0938 [1.0600, 1.1220] |
| Code | 1.0954 [1.0665, 1.1303] | 1.0698 [1.0546, 1.1037] | 1.0582 [1.0228, 1.1096] | 1.0915 [1.0386, 1.1009] | 1.0837 [1.0465, 1.1047] |
| PDF | 0.9685 [0.9182, 1.0544] | 0.9488 [0.9078, 0.9903] | 0.9104 [0.8859, 0.9783] | 0.9086 [0.8761, 0.9431] | 0.9156 [0.8838, 0.9651] |
| Periodic | 1.1047 [1.0436, 1.1548] | 1.1337 [1.0733, 1.1990] | 1.1358 [1.0722, 1.2076] | 1.1793 [1.0954, 1.2142] | 1.0878 [1.0533, 1.1298] |
| DVI | 1.0553 [1.0157, 1.0749] | 1.0855 [1.0358, 1.1068] | 1.0650 [1.0353, 1.1093] | 1.0443 [0.9991, 1.0818] | 1.0533 [1.0156, 1.0798] |
| SQLite | 1.0557 [1.0261, 1.0796] | 1.0472 [1.0152, 1.0698] | 1.0400 [1.0242, 1.0646] | 1.0524 [1.0269, 1.0797] | 1.0594 [1.0311, 1.0735] |
| Geometric mean | 1.0562 | 1.0572 | 1.0407 | 1.0549 | 1.0470 |

## R285 Preserve a frame slot across disjoint signed reads

R261 remembers the last frame slot loaded into a register.
It preserves the fact across ordinary disjoint loads, but
forgets it across a sign-extending load. Signed keeps it
if the destination differs from both the register and the
stack pointer. A label or untracked instruction still
breaks the sequence. The compiler can now skip a second
reload before reading an adjacent field with the same base.

Cross Signed with R115 block-local value tracking (Local)
and R116 dependency costing (Timed). Both reuse 859 slots
and 63 addresses in the 1.6.0 module. Each policy gets five
more stack bypasses with Signed. Count executed differences
on six Zstd round trips. Use 80 trials per placement and
seeds starting at 286. Check 9,000 Zstd frames and 9,792
LZ4 blocks against Clang before timing.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Signed | -240,831 | -240,870 | +26 | 0 | 0 | -1,926,752 |
| Local | +2,241,683 | +2,140,736 | +601,552 | -724,231 | 0 | +10,494,339 |
| LocalSigned | +2,000,826 | +1,899,866 | +601,565 | -724,231 | 0 | +8,567,379 |
| Timed | +2,241,683 | +2,140,691 | +601,552 | -724,186 | 0 | +10,494,378 |
| TimedSigned | +2,000,826 | +1,899,821 | +601,565 | -724,186 | 0 | +8,567,418 |

### Matched entry addresses

| Input | Signed | Local | LocalSigned | Timed | TimedSigned |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9916 [0.9792, 1.0035] | 1.0184 [1.0038, 1.0306] | 1.0120 [1.0012, 1.0267] | 1.0157 [0.9996, 1.0284] | 1.0175 [1.0077, 1.0297] |
| Code | 1.0018 [0.9882, 1.0180] | 1.0169 [0.9979, 1.0260] | 1.0117 [0.9997, 1.0243] | 1.0104 [1.0003, 1.0230] | 1.0164 [1.0051, 1.0297] |
| PDF | 1.0093 [0.9901, 1.0248] | 1.0003 [0.9825, 1.0161] | 1.0017 [0.9850, 1.0251] | 1.0040 [0.9829, 1.0201] | 1.0024 [0.9823, 1.0208] |
| Periodic | 1.0062 [0.9890, 1.0201] | 1.0451 [1.0239, 1.0636] | 1.0126 [0.9970, 1.0315] | 1.0388 [1.0204, 1.0582] | 1.0269 [1.0105, 1.0551] |
| DVI | 0.9974 [0.9867, 1.0066] | 1.0152 [1.0056, 1.0231] | 1.0194 [1.0081, 1.0285] | 1.0188 [1.0123, 1.0283] | 1.0135 [1.0052, 1.0231] |
| SQLite | 0.9935 [0.9841, 1.0022] | 1.0143 [1.0072, 1.0265] | 1.0128 [1.0041, 1.0186] | 1.0117 [1.0001, 1.0239] | 1.0182 [1.0015, 1.0281] |
| Geometric mean | 0.9999 | 1.0183 | 1.0117 | 1.0165 | 1.0158 |

### Natural placement against Clang

| Input | Control | Signed | Local | LocalSigned | Timed | TimedSigned |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0812 [1.0521, 1.1045] | 1.0654 [1.0401, 1.0885] | 1.0911 [1.0606, 1.1106] | 1.1099 [1.0724, 1.1330] | 1.1103 [1.0928, 1.1323] | 1.1221 [1.0814, 1.1514] |
| Code | 1.0747 [1.0578, 1.1155] | 1.1053 [1.0905, 1.1256] | 1.1144 [1.0846, 1.1385] | 1.1231 [1.0920, 1.1555] | 1.1254 [1.0900, 1.1400] | 1.1197 [1.0865, 1.1502] |
| PDF | 1.0500 [1.0256, 1.0890] | 1.0809 [1.0530, 1.1137] | 1.0776 [1.0374, 1.1320] | 1.0718 [1.0360, 1.0855] | 1.0788 [1.0449, 1.1238] | 1.0759 [1.0547, 1.1126] |
| Periodic | 1.0824 [1.0270, 1.1347] | 1.0729 [1.0227, 1.1123] | 1.0917 [1.0653, 1.1419] | 1.1137 [1.0611, 1.1416] | 1.0974 [1.0575, 1.1417] | 1.1199 [1.0503, 1.1978] |
| DVI | 1.0883 [1.0630, 1.1211] | 1.0571 [1.0435, 1.0842] | 1.0833 [1.0760, 1.0959] | 1.0989 [1.0688, 1.1187] | 1.1103 [1.0885, 1.1354] | 1.0846 [1.0683, 1.1049] |
| SQLite | 1.0896 [1.0629, 1.1110] | 1.0892 [1.0716, 1.1093] | 1.1215 [1.0855, 1.1395] | 1.0915 [1.0776, 1.1152] | 1.1377 [1.1025, 1.1729] | 1.1242 [1.1052, 1.1480] |
| Geometric mean | 1.0776 | 1.0784 | 1.0965 | 1.1014 | 1.1098 | 1.1076 |

## R286 Schedule complete read-only regions by output and operand order

Schedule whole read-only regions before bitstream selection.
Look for at least three simple loads and two variable logical
right shifts in a loop block. Limit each region to 128
operations. Allow integer arithmetic, comparisons, selects,
casts, pointer indexing and the low-bit intrinsic. Stop at
writes, ordered reads and other calls. Do not cross a block
boundary. A pass after bitstream selection found no such
regions. Moving it earlier finds 39 across nine functions,
including a 73-operation region in ZSTD_encodeSequences.

A root has no users or a user outside the region. Walk
roots in original order (Forward) or backwards (Reverse).
Late puts loads that are roots last and Early puts them
first, with R for reversed order within each group. Emit
each operand tree in postorder. Keep the first occurrence
of every shared node. B visits operands right to left.
Verify each changed function. Check 19,500 Zstd frames
and 21,216 LZ4 blocks across the thirteen objects. Run 64
trials per placement on Zstd with seeds starting at 287.
Count changes over six Zstd round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Forward | +282,945 | -543,688 | +605,895 | +39,533 | +6 | -1,146,460 |
| Reverse | +2,717,151 | +2,657,049 | +352,273 | -59,672 | +6 | +14,871,350 |
| Late | +1,366,743 | +660,532 | +726,317 | +159,955 | +6 | +5,235,906 |
| LateR | +2,957,982 | +3,018,289 | +472,721 | -300,516 | +6 | +16,436,901 |
| Early | +523,789 | -302,844 | +605,895 | +39,533 | +6 | +659,870 |
| EarlyR | +1,633,431 | +1,573,277 | -129,350 | +422,016 | +6 | +10,415,970 |
| ForwardB | +818,526 | +361,633 | +393,072 | +71,437 | +6 | +4,588,207 |
| ReverseB | +2,599,893 | +2,219,505 | +776,817 | -134,745 | 0 | +13,861,406 |
| LateB | +2,383,973 | +1,686,249 | +874,760 | -48,985 | +6 | +11,933,884 |
| LateRB | +3,322,425 | +3,062,433 | +776,843 | -255,167 | 0 | +17,955,819 |
| EarlyB | +698,104 | +361,633 | +272,650 | +71,437 | +6 | +4,588,207 |
| EarlyRB | +1,395,738 | +1,256,129 | +174,772 | -14,323 | 0 | +9,526,214 |

### Matched entry addresses

| Input | Forward | Reverse | Late | LateR | Early | EarlyR | ForwardB | ReverseB | LateB | LateRB | EarlyB | EarlyRB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9979 [0.9897, 1.0110] | 1.0184 [1.0052, 1.0315] | 1.0086 [1.0024, 1.0164] | 1.0237 [1.0117, 1.0348] | 1.0071 [0.9968, 1.0210] | 1.0192 [1.0049, 1.0348] | 1.0060 [0.9927, 1.0201] | 1.0201 [1.0076, 1.0348] | 1.0098 [0.9973, 1.0220] | 1.0179 [1.0041, 1.0307] | 1.0100 [0.9957, 1.0213] | 1.0062 [0.9953, 1.0161] |
| Code | 1.0077 [0.9970, 1.0166] | 1.0241 [1.0190, 1.0322] | 1.0077 [0.9993, 1.0169] | 1.0213 [1.0115, 1.0290] | 1.0058 [0.9997, 1.0158] | 1.0160 [1.0047, 1.0291] | 1.0056 [0.9997, 1.0133] | 1.0156 [1.0084, 1.0245] | 1.0180 [1.0114, 1.0292] | 1.0238 [1.0147, 1.0333] | 1.0050 [0.9946, 1.0163] | 1.0127 [1.0007, 1.0235] |
| PDF | 1.0163 [0.9938, 1.0346] | 0.9932 [0.9728, 1.0125] | 1.0140 [0.9781, 1.0376] | 0.9893 [0.9733, 1.0172] | 1.0094 [0.9823, 1.0273] | 1.0047 [0.9736, 1.0290] | 0.9976 [0.9734, 1.0176] | 0.9985 [0.9654, 1.0218] | 1.0157 [0.9926, 1.0377] | 1.0247 [1.0021, 1.0495] | 0.9951 [0.9720, 1.0214] | 0.9976 [0.9731, 1.0253] |
| Periodic | 1.0112 [0.9836, 1.0338] | 1.0420 [1.0207, 1.0596] | 1.0134 [0.9887, 1.0356] | 1.0481 [1.0234, 1.0730] | 1.0246 [0.9981, 1.0430] | 1.0296 [0.9998, 1.0501] | 1.0169 [0.9981, 1.0369] | 1.0269 [1.0010, 1.0603] | 1.0281 [1.0101, 1.0504] | 1.0600 [1.0345, 1.0842] | 1.0086 [0.9824, 1.0351] | 1.0202 [0.9994, 1.0364] |
| DVI | 1.0098 [0.9869, 1.0266] | 1.0212 [0.9997, 1.0372] | 1.0053 [0.9903, 1.0213] | 1.0290 [1.0151, 1.0449] | 1.0017 [0.9832, 1.0201] | 1.0115 [0.9968, 1.0295] | 1.0113 [0.9870, 1.0229] | 1.0065 [0.9900, 1.0199] | 1.0076 [0.9903, 1.0300] | 1.0191 [1.0005, 1.0360] | 1.0001 [0.9853, 1.0234] | 1.0005 [0.9785, 1.0245] |
| SQLite | 1.0111 [0.9971, 1.0285] | 1.0152 [1.0047, 1.0246] | 1.0061 [0.9913, 1.0204] | 1.0258 [1.0132, 1.0374] | 1.0107 [0.9932, 1.0199] | 1.0168 [1.0037, 1.0288] | 0.9991 [0.9864, 1.0136] | 1.0207 [1.0062, 1.0342] | 1.0128 [0.9987, 1.0256] | 1.0173 [1.0052, 1.0285] | 1.0086 [0.9931, 1.0234] | 1.0075 [0.9909, 1.0252] |
| Geometric mean | 1.0090 | 1.0189 | 1.0092 | 1.0227 | 1.0099 | 1.0163 | 1.0060 | 1.0147 | 1.0153 | 1.0270 | 1.0046 | 1.0074 |

### Natural placement against Clang

| Input | Control | Forward | Reverse | Late | LateR | Early | EarlyR | ForwardB | ReverseB | LateB | LateRB | EarlyB | EarlyRB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0689 [1.0368, 1.0916] | 1.0647 [1.0403, 1.0850] | 1.0799 [1.0637, 1.1052] | 1.0680 [1.0568, 1.1031] | 1.1168 [1.0870, 1.1446] | 1.0749 [1.0497, 1.1055] | 1.0967 [1.0767, 1.1147] | 1.0801 [1.0498, 1.0942] | 1.1097 [1.0838, 1.1284] | 1.0963 [1.0753, 1.1182] | 1.0843 [1.0665, 1.1094] | 1.0707 [1.0500, 1.1071] | 1.1083 [1.0941, 1.1239] |
| Code | 1.0808 [1.0565, 1.1077] | 1.1177 [1.0879, 1.1426] | 1.1180 [1.0944, 1.1360] | 1.1089 [1.0780, 1.1274] | 1.1390 [1.1085, 1.1512] | 1.0941 [1.0779, 1.1067] | 1.1155 [1.0863, 1.1318] | 1.1041 [1.0806, 1.1185] | 1.1285 [1.1175, 1.1445] | 1.1130 [1.0961, 1.1344] | 1.1331 [1.1060, 1.1599] | 1.1053 [1.0855, 1.1294] | 1.1237 [1.0932, 1.1478] |
| PDF | 1.1028 [1.0798, 1.1761] | 1.1060 [1.0542, 1.1442] | 1.1404 [1.1186, 1.1885] | 1.0958 [1.0615, 1.1346] | 1.1285 [1.0550, 1.1756] | 1.1061 [1.0155, 1.1560] | 1.1353 [1.0597, 1.1775] | 1.0968 [1.0463, 1.1726] | 1.0921 [1.0287, 1.1479] | 1.0778 [1.0369, 1.1326] | 1.1077 [1.0758, 1.1384] | 1.1062 [1.0845, 1.1650] | 1.0976 [1.0465, 1.1394] |
| Periodic | 1.0920 [1.0590, 1.1411] | 1.1273 [1.0832, 1.2078] | 1.1911 [1.1711, 1.2150] | 1.1318 [1.0813, 1.1862] | 1.1760 [1.1231, 1.2184] | 1.1319 [1.0856, 1.1837] | 1.1736 [1.1494, 1.2181] | 1.1539 [1.1112, 1.1958] | 1.1398 [1.1058, 1.1668] | 1.1442 [1.0988, 1.1894] | 1.1590 [1.1071, 1.2349] | 1.1303 [1.0676, 1.1767] | 1.1298 [1.0880, 1.1727] |
| DVI | 1.0752 [1.0280, 1.1149] | 1.0872 [1.0415, 1.1197] | 1.0879 [1.0599, 1.1416] | 1.0889 [1.0342, 1.1383] | 1.0882 [1.0715, 1.1243] | 1.0856 [1.0098, 1.1303] | 1.1004 [1.0556, 1.1275] | 1.0829 [1.0576, 1.1221] | 1.0960 [1.0626, 1.1524] | 1.1078 [1.0752, 1.1380] | 1.1208 [1.0843, 1.1431] | 1.0821 [1.0447, 1.1256] | 1.0886 [1.0465, 1.1296] |
| SQLite | 1.0756 [1.0471, 1.1148] | 1.0773 [1.0586, 1.1049] | 1.0896 [1.0711, 1.1537] | 1.1145 [1.0785, 1.1441] | 1.1118 [1.0885, 1.1388] | 1.0739 [1.0612, 1.1231] | 1.1269 [1.1056, 1.2013] | 1.1259 [1.0818, 1.1751] | 1.1347 [1.1087, 1.1604] | 1.1208 [1.1029, 1.1470] | 1.1032 [1.0668, 1.1554] | 1.1066 [1.0788, 1.1404] | 1.1136 [1.0699, 1.1519] |
| Geometric mean | 1.0825 | 1.0965 | 1.1172 | 1.1011 | 1.1264 | 1.0943 | 1.1244 | 1.1070 | 1.1166 | 1.1098 | 1.1178 | 1.1001 | 1.1102 |

## R287 Discover six ways to share successively shifted values

The [slice search](slice_routes.py) starts with a zero-extended
32-bit register and asks for all three successively shorter
suffixes, observing the whole register after each operation.
Try register/immediate x64 meanings with literals 1 through
31. Discard effects other than writing the result and flags.
Keep all minimum-cost ties on each edge proved with Z3.
Each suffix can use any earlier suffix. SAR and SHR tie at
one cycle and one micro-op for these nonnegative 64-bit
inputs. Do not infer that a signed 32-bit shift would work.

Try each of the six dependency graphs at the IR level with
logical i32 shifts. Only admit three non-exact shifts by
8, 16 and 24 in order with intervening byte extractions.
The initial value and each shifted value supply one byte.
Four sets occur in HIST_count_parallel_wksp. Verify the
transformed functions. Use R230 Index as the starting
point for all treatments. Control has neither change.

| Variant | Source offsets for results at 8, 16 and 24 bits |
| --- | --- |
| Index | 0, 0, 0 |
| Middle | 0, 8, 0 |
| End | 0, 0, 16 |
| Chain | 0, 8, 16 |
| Split | 0, 0, 8 |
| Fork | 0, 8, 8 |

B asks for a truncation and zero extension in place of
each internal byte mask. Run the R286 protocol with 64
trials and seeds starting at 288. Compare 19,500 Zstd
frames and 21,216 LZ4 blocks across all thirteen objects.
Here are changes on the six Zstd round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Index | -2,628,411 | -209,756 | -184,354 | -1,519,756 | 0 | -9,228,919 |
| Middle | -2,808,585 | -164,648 | -364,571 | -1,519,756 | 0 | -9,859,915 |
| End | -2,808,628 | -209,756 | -364,571 | -1,519,756 | 0 | -10,085,025 |
| Chain | -2,988,888 | -209,756 | -544,831 | -1,519,756 | 0 | -11,347,017 |
| IndexB | -2,628,368 | -209,756 | -184,354 | -1,519,756 | 0 | -10,310,135 |
| MiddleB | -2,808,542 | -164,648 | -364,571 | -1,519,756 | 0 | -10,400,179 |
| EndB | -2,808,628 | -209,756 | -364,571 | -1,519,756 | 0 | -10,625,977 |
| ChainB | -2,988,888 | -209,756 | -544,831 | -1,519,756 | 0 | -11,437,061 |
| Split | -2,808,542 | -164,648 | -364,571 | -1,519,756 | 0 | -10,400,179 |
| Fork | -2,628,282 | -164,648 | -184,311 | -1,519,756 | 0 | -9,499,051 |
| SplitB | -2,808,585 | -164,648 | -364,571 | -1,519,756 | 0 | -10,535,933 |
| ForkB | -2,628,325 | -164,648 | -184,311 | -1,519,756 | 0 | -10,040,003 |

### Matched entry addresses

| Input | Index | Middle | End | Chain | IndexB | MiddleB | EndB | ChainB | Split | Fork | SplitB | ForkB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9886 [0.9753, 1.0021] | 0.9908 [0.9788, 1.0064] | 0.9893 [0.9725, 1.0002] | 0.9743 [0.9622, 0.9892] | 0.9860 [0.9704, 1.0083] | 0.9814 [0.9670, 1.0006] | 0.9919 [0.9645, 1.0047] | 0.9799 [0.9700, 0.9976] | 0.9872 [0.9692, 0.9983] | 0.9850 [0.9730, 0.9941] | 0.9828 [0.9704, 0.9945] | 0.9922 [0.9762, 1.0026] |
| Code | 1.0043 [0.9916, 1.0154] | 1.0007 [0.9874, 1.0114] | 0.9974 [0.9840, 1.0109] | 0.9950 [0.9820, 1.0067] | 0.9943 [0.9848, 1.0046] | 0.9875 [0.9753, 1.0060] | 0.9922 [0.9812, 1.0041] | 0.9926 [0.9830, 1.0047] | 0.9978 [0.9863, 1.0096] | 0.9968 [0.9872, 1.0087] | 0.9905 [0.9746, 1.0023] | 0.9920 [0.9823, 1.0030] |
| PDF | 0.9725 [0.9507, 0.9897] | 0.9616 [0.9420, 0.9789] | 0.9668 [0.9475, 0.9858] | 0.9637 [0.9320, 0.9882] | 0.9523 [0.9315, 0.9767] | 0.9592 [0.9369, 0.9768] | 0.9709 [0.9533, 0.9881] | 0.9615 [0.9474, 0.9808] | 0.9690 [0.9493, 0.9918] | 0.9842 [0.9585, 1.0060] | 0.9715 [0.9428, 0.9925] | 0.9638 [0.9450, 0.9854] |
| Periodic | 1.0084 [0.9982, 1.0214] | 1.0214 [1.0014, 1.0370] | 1.0018 [0.9900, 1.0192] | 1.0015 [0.9887, 1.0206] | 1.0094 [0.9935, 1.0256] | 1.0095 [0.9967, 1.0202] | 1.0081 [0.9906, 1.0259] | 1.0159 [0.9945, 1.0309] | 1.0059 [0.9813, 1.0204] | 1.0093 [0.9926, 1.0319] | 1.0035 [0.9904, 1.0212] | 1.0067 [0.9906, 1.0232] |
| DVI | 0.9916 [0.9808, 1.0028] | 0.9986 [0.9908, 1.0066] | 0.9949 [0.9883, 1.0045] | 0.9949 [0.9858, 0.9996] | 0.9932 [0.9859, 0.9999] | 0.9907 [0.9830, 1.0048] | 0.9924 [0.9836, 1.0034] | 0.9896 [0.9809, 1.0022] | 0.9952 [0.9883, 1.0002] | 0.9930 [0.9849, 1.0037] | 0.9948 [0.9875, 1.0036] | 0.9908 [0.9823, 1.0016] |
| SQLite | 0.9983 [0.9850, 1.0105] | 0.9928 [0.9798, 1.0055] | 0.9917 [0.9785, 1.0065] | 1.0008 [0.9929, 1.0127] | 0.9946 [0.9814, 1.0063] | 0.9954 [0.9856, 1.0063] | 0.9975 [0.9902, 1.0055] | 1.0055 [0.9959, 1.0144] | 0.9946 [0.9819, 1.0030] | 0.9897 [0.9804, 1.0031] | 1.0062 [0.9985, 1.0142] | 0.9983 [0.9841, 1.0116] |
| Geometric mean | 0.9939 | 0.9942 | 0.9903 | 0.9883 | 0.9882 | 0.9872 | 0.9921 | 0.9907 | 0.9915 | 0.9930 | 0.9915 | 0.9905 |

### Natural placement against Clang

| Input | Control | Index | Middle | End | Chain | IndexB | MiddleB | EndB | ChainB | Split | Fork | SplitB | ForkB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0736 [1.0417, 1.0991] | 1.0891 [1.0314, 1.1165] | 1.0691 [1.0255, 1.0936] | 1.0688 [1.0254, 1.0981] | 1.0740 [1.0393, 1.1171] | 1.0731 [1.0272, 1.1073] | 1.0905 [1.0574, 1.1285] | 1.0968 [1.0605, 1.1215] | 1.0653 [1.0319, 1.0931] | 1.0835 [1.0557, 1.1294] | 1.0805 [1.0369, 1.1213] | 1.0623 [1.0377, 1.0965] | 1.0690 [1.0271, 1.1120] |
| Code | 1.0747 [1.0609, 1.1327] | 1.0747 [1.0405, 1.1041] | 1.0921 [1.0719, 1.1177] | 1.0995 [1.0635, 1.1152] | 1.1069 [1.0885, 1.1410] | 1.0928 [1.0648, 1.1206] | 1.0764 [1.0487, 1.1109] | 1.1027 [1.0657, 1.1274] | 1.1000 [1.0815, 1.1195] | 1.1004 [1.0758, 1.1462] | 1.0914 [1.0562, 1.1163] | 1.0939 [1.0641, 1.1118] | 1.0803 [1.0560, 1.1068] |
| PDF | 1.0776 [1.0363, 1.0877] | 1.1014 [1.0493, 1.1450] | 1.0450 [1.0224, 1.0744] | 1.0621 [1.0380, 1.0736] | 1.0679 [1.0203, 1.1195] | 1.0478 [1.0096, 1.0851] | 1.0714 [1.0426, 1.1391] | 1.0703 [1.0368, 1.0968] | 1.0431 [1.0103, 1.0752] | 1.0684 [1.0465, 1.1067] | 1.0461 [1.0108, 1.0796] | 1.0729 [1.0480, 1.1138] | 1.0608 [1.0099, 1.0941] |
| Periodic | 1.0659 [1.0349, 1.1062] | 1.1096 [1.0794, 1.1308] | 1.0990 [1.0742, 1.1409] | 1.1322 [1.0858, 1.1562] | 1.1220 [1.0690, 1.1589] | 1.1168 [1.0796, 1.1646] | 1.1250 [1.0835, 1.1710] | 1.1259 [1.1020, 1.1446] | 1.1349 [1.1017, 1.1692] | 1.1409 [1.0976, 1.1587] | 1.1177 [1.0980, 1.1439] | 1.1439 [1.1157, 1.1763] | 1.1138 [1.0708, 1.1686] |
| DVI | 1.0800 [1.0507, 1.0935] | 1.0808 [1.0638, 1.1022] | 1.0894 [1.0624, 1.1022] | 1.0912 [1.0613, 1.1088] | 1.0792 [1.0568, 1.0951] | 1.0860 [1.0613, 1.1013] | 1.0775 [1.0604, 1.1036] | 1.0682 [1.0535, 1.0867] | 1.0744 [1.0587, 1.0950] | 1.0820 [1.0653, 1.1012] | 1.0940 [1.0738, 1.1095] | 1.0782 [1.0603, 1.0931] | 1.0697 [1.0547, 1.0969] |
| SQLite | 1.0751 [1.0608, 1.0944] | 1.0639 [1.0411, 1.1016] | 1.0535 [1.0439, 1.0701] | 1.0762 [1.0611, 1.1011] | 1.0754 [1.0513, 1.1216] | 1.0682 [1.0374, 1.0780] | 1.0627 [1.0393, 1.0778] | 1.0754 [1.0451, 1.1086] | 1.0794 [1.0620, 1.0853] | 1.0655 [1.0452, 1.0918] | 1.0703 [1.0575, 1.0823] | 1.0811 [1.0580, 1.0996] | 1.0671 [1.0553, 1.0829] |
| Geometric mean | 1.0745 | 1.0865 | 1.0745 | 1.0881 | 1.0874 | 1.0806 | 1.0837 | 1.0897 | 1.0825 | 1.0898 | 1.0831 | 1.0884 | 1.0767 |

Pair MiddleB directly with Index on PDF for 0.9794
[0.9620, 0.9912]. The other five paired intervals include
one. These are exploratory comparisons across twelve choices.

## R288 Rank ready instructions by peak live values and dependency stalls

Use R286 regions, this time constructing the schedule from
ready operations. Count internal results still needed by
later instructions or by users outside the region. Exclude
live-ins. Minimize the sum of the live counts plus three
times the peak. Break ties by the longest path to an output,
then insertion order. Use LoopRewrites timing from Fiat
costs with a one-cycle fallback. Accept only strict score
reductions that do not raise the peak.

Peak weights the peak by 16. Wait adds the idle issue slots
for a four-wide in-order model with those latencies. Both
uses both changes. Beam retains eight partial schedules
with distinct completed subsets at each step instead of
one. Live adds four times the current live count to Beam
with Peak. LiveWait also charges for idle slots. The live
term affects pruning even though all complete schedules
end with the same live count.

Between six and 28 regions pass the gate. In the 73-operation
encoding region, six of eight distinct alternatives cut
the estimated peak from 16 to 13. The other two reach 14
and 16. Check 16,500 Zstd frames and 17,952 LZ4 blocks over
eleven builds. Two pairs of objects are identical. Keep one
of each for timing. Use 64 trials per placement on Zstd
starting at seed 289. Count differences on six round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Peak | +1,204,228 | +722,500 | +120,424 | +361,266 | 0 | +7,466,372 |
| Wait | +1,930,760 | +1,808,099 | +1,351 | +119,986 | 0 | +12,541,851 |
| Both | +993,253 | +542,287 | +220,917 | +239,896 | 0 | +6,606,253 |
| Beam | +956,993 | +742,908 | +332,283 | +359,854 | 0 | +6,911,387 |
| BeamWait | +1,083,874 | +961,237 | +240,888 | +121,294 | 0 | +7,826,052 |
| BeamBoth | +2,202,278 | +1,760,472 | +581,738 | -251,657 | +6 | +12,097,145 |
| Live | +835,245 | +502,046 | +330,963 | +360,293 | 0 | +6,065,285 |
| LiveWait | +1,797,932 | +1,347,698 | +448,282 | -109,274 | 0 | +9,827,607 |

### Matched entry addresses

| Input | Peak | Wait | Both | Beam | BeamWait | BeamBoth | Live | LiveWait |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0136 [1.0011, 1.0236] | 1.0226 [1.0137, 1.0344] | 1.0134 [1.0040, 1.0275] | 1.0115 [0.9970, 1.0239] | 1.0128 [1.0049, 1.0272] | 1.0183 [1.0021, 1.0305] | 1.0179 [1.0040, 1.0288] | 1.0080 [0.9979, 1.0178] |
| Code | 1.0003 [0.9934, 1.0092] | 1.0077 [1.0026, 1.0154] | 1.0098 [1.0006, 1.0234] | 1.0041 [0.9936, 1.0139] | 1.0078 [1.0014, 1.0160] | 1.0144 [1.0051, 1.0237] | 1.0051 [0.9977, 1.0132] | 1.0101 [1.0039, 1.0245] |
| PDF | 0.9943 [0.9698, 1.0163] | 0.9936 [0.9789, 1.0107] | 0.9951 [0.9830, 1.0164] | 0.9937 [0.9817, 1.0070] | 0.9933 [0.9757, 1.0136] | 1.0087 [0.9928, 1.0291] | 0.9897 [0.9717, 1.0112] | 1.0026 [0.9838, 1.0158] |
| Periodic | 1.0239 [1.0054, 1.0407] | 1.0229 [1.0098, 1.0342] | 0.9979 [0.9785, 1.0215] | 1.0012 [0.9813, 1.0238] | 1.0247 [1.0051, 1.0473] | 1.0175 [1.0040, 1.0360] | 1.0066 [0.9894, 1.0318] | 1.0237 [1.0038, 1.0443] |
| DVI | 1.0114 [1.0027, 1.0159] | 1.0096 [1.0004, 1.0193] | 1.0040 [0.9932, 1.0166] | 1.0018 [0.9947, 1.0104] | 1.0054 [0.9984, 1.0127] | 1.0138 [1.0024, 1.0230] | 1.0070 [0.9983, 1.0128] | 1.0081 [1.0012, 1.0160] |
| SQLite | 1.0020 [0.9937, 1.0115] | 1.0187 [1.0047, 1.0283] | 1.0042 [0.9923, 1.0161] | 1.0000 [0.9899, 1.0130] | 1.0061 [0.9944, 1.0194] | 1.0205 [1.0085, 1.0311] | 1.0138 [0.9964, 1.0259] | 1.0115 [0.9995, 1.0219] |
| Geometric mean | 1.0075 | 1.0125 | 1.0040 | 1.0021 | 1.0083 | 1.0155 | 1.0066 | 1.0107 |

### Natural placement against Clang

| Input | Control | Peak | Wait | Both | Beam | BeamWait | BeamBoth | Live | LiveWait |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0693 [1.0536, 1.1012] | 1.0795 [1.0627, 1.1021] | 1.0978 [1.0767, 1.1481] | 1.0689 [1.0494, 1.0880] | 1.0877 [1.0457, 1.1035] | 1.0813 [1.0620, 1.1038] | 1.0853 [1.0594, 1.1177] | 1.0776 [1.0561, 1.0960] | 1.0954 [1.0670, 1.1094] |
| Code | 1.0691 [1.0536, 1.0921] | 1.0893 [1.0738, 1.1165] | 1.1074 [1.0796, 1.1246] | 1.0854 [1.0602, 1.1039] | 1.1018 [1.0732, 1.1142] | 1.1060 [1.0772, 1.1310] | 1.1293 [1.0997, 1.1472] | 1.0962 [1.0791, 1.1114] | 1.1034 [1.0763, 1.1280] |
| PDF | 1.0931 [1.0282, 1.1358] | 1.0611 [1.0357, 1.0904] | 1.0877 [1.0495, 1.1008] | 1.0790 [1.0494, 1.1133] | 1.0844 [1.0497, 1.1122] | 1.0913 [1.0611, 1.1165] | 1.0844 [1.0523, 1.1168] | 1.0487 [1.0289, 1.0851] | 1.1240 [1.0846, 1.1641] |
| Periodic | 1.1095 [1.0394, 1.1387] | 1.1084 [1.0708, 1.1426] | 1.1293 [1.0946, 1.1795] | 1.1099 [1.0512, 1.1463] | 1.0881 [1.0560, 1.1467] | 1.1566 [1.0627, 1.1909] | 1.1693 [1.1421, 1.2066] | 1.1152 [1.0591, 1.1575] | 1.1321 [1.0905, 1.1625] |
| DVI | 1.0778 [1.0630, 1.1020] | 1.1006 [1.0649, 1.1189] | 1.0878 [1.0725, 1.1160] | 1.0829 [1.0476, 1.1119] | 1.0972 [1.0647, 1.1140] | 1.0922 [1.0624, 1.1120] | 1.0899 [1.0651, 1.1176] | 1.0859 [1.0507, 1.1129] | 1.1000 [1.0835, 1.1321] |
| SQLite | 1.0735 [1.0409, 1.1062] | 1.0966 [1.0755, 1.1233] | 1.0776 [1.0489, 1.0936] | 1.0819 [1.0536, 1.1149] | 1.0957 [1.0631, 1.1183] | 1.0788 [1.0399, 1.1050] | 1.1025 [1.0714, 1.1359] | 1.0976 [1.0572, 1.1353] | 1.0948 [1.0540, 1.1155] |
| Geometric mean | 1.0819 | 1.0891 | 1.0978 | 1.0846 | 1.0925 | 1.1007 | 1.1097 | 1.0867 | 1.1082 |

## R289 Test guard specialization with shared loop exits

After splitting guards, look for a loop header testing an
invariant comparison. One outcome skips a second test. The
other reaches the same continuation or leaves the loop.
Require a private second test with no results used outside
that block. Limit the search to innermost loops with three
to twelve blocks and at most 128 instructions, an ordinary
preheader and one latch. Reject address-taken blocks,
convergent calls and calls that forbid duplication.

Exits only forms loop-closed SSA. After and Before put
a copy of the loop after the latch or before the header,
respectively. Omit the second test in the copy. Dispatch
on the invariant once in the preheader. In the original
loop go directly to the second test, or retain the invariant
branch as well (Check). Update exit and internal phis.
Verify the resulting functions. The experiment assumes
a stable, defined comparison and no observable effects
on the edge skipped by the original conditional branch.

Find four seven-block loops in ZSTD_compressBlock_doubleFast
and eight larger ones in ZSTD_compressBlock_fast. Use R286
checks and timing starting at seed 290. Here are differences
over six Zstd round trips.

| Variant | Instructions | Stack operands | Copies | LEAs | Jumps | Executed bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Exits | +1,521,402 | +265,719 | +477,087 | 0 | +326,908 | +7,341,319 |
| After | +1,853,240 | +775,124 | +396,765 | 0 | +187,610 | +7,326,109 |
| AfterCheck | +2,213,898 | +697,260 | +342,992 | 0 | +445,919 | +9,036,423 |
| Before | +1,853,240 | +775,124 | +396,765 | 0 | +187,610 | +7,326,109 |
| BeforeCheck | +2,213,898 | +697,260 | +342,992 | 0 | +445,919 | +9,036,423 |

### Matched entry addresses

| Input | Exits | After | AfterCheck | Before | BeforeCheck |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9975 [0.9896, 1.0087] | 1.0101 [1.0009, 1.0210] | 1.0071 [1.0000, 1.0180] | 1.0139 [1.0047, 1.0236] | 1.0053 [0.9951, 1.0196] |
| Code | 1.0206 [1.0151, 1.0288] | 1.0141 [1.0020, 1.0209] | 1.0197 [1.0123, 1.0259] | 1.0166 [1.0050, 1.0254] | 1.0185 [1.0111, 1.0278] |
| PDF | 1.0541 [1.0403, 1.0669] | 1.0282 [1.0110, 1.0449] | 1.0415 [1.0202, 1.0526] | 1.0208 [1.0075, 1.0417] | 1.0312 [1.0193, 1.0448] |
| Periodic | 1.0661 [1.0527, 1.0840] | 0.9961 [0.9779, 1.0181] | 1.0634 [1.0492, 1.0748] | 0.9944 [0.9789, 1.0108] | 1.0703 [1.0524, 1.0900] |
| DVI | 1.0170 [1.0096, 1.0237] | 1.0109 [1.0041, 1.0172] | 1.0174 [1.0084, 1.0268] | 1.0221 [1.0124, 1.0305] | 1.0191 [1.0124, 1.0305] |
| SQLite | 1.0083 [1.0000, 1.0139] | 1.0042 [0.9965, 1.0122] | 1.0051 [0.9964, 1.0138] | 1.0099 [1.0015, 1.0146] | 1.0093 [1.0022, 1.0151] |
| Geometric mean | 1.0270 | 1.0106 | 1.0255 | 1.0129 | 1.0254 |

### Natural placement against Clang

| Input | Control | Exits | After | AfterCheck | Before | BeforeCheck |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0700 [1.0406, 1.0918] | 1.0748 [1.0596, 1.1144] | 1.0854 [1.0680, 1.1011] | 1.0852 [1.0468, 1.1015] | 1.0880 [1.0630, 1.1132] | 1.0861 [1.0513, 1.1126] |
| Code | 1.0837 [1.0773, 1.1107] | 1.1175 [1.1060, 1.1270] | 1.1136 [1.0975, 1.1386] | 1.1286 [1.1114, 1.1526] | 1.1227 [1.1005, 1.1349] | 1.1270 [1.1095, 1.1438] |
| PDF | 1.1196 [1.0939, 1.1402] | 1.1521 [1.1341, 1.1840] | 1.1314 [1.1139, 1.1617] | 1.1431 [1.1225, 1.1737] | 1.1268 [1.1023, 1.1852] | 1.1234 [1.1071, 1.1487] |
| Periodic | 1.1043 [1.0781, 1.1228] | 1.1769 [1.1388, 1.2186] | 1.1006 [1.0575, 1.1245] | 1.1838 [1.1567, 1.2397] | 1.1141 [1.0750, 1.1416] | 1.1745 [1.1489, 1.2050] |
| DVI | 1.0785 [1.0568, 1.0968] | 1.1128 [1.0986, 1.1297] | 1.0994 [1.0904, 1.1151] | 1.1087 [1.0888, 1.1190] | 1.0928 [1.0702, 1.1090] | 1.0974 [1.0833, 1.1189] |
| SQLite | 1.0695 [1.0522, 1.0838] | 1.0740 [1.0568, 1.0989] | 1.0807 [1.0662, 1.0960] | 1.0742 [1.0492, 1.0858] | 1.0838 [1.0746, 1.0983] | 1.0831 [1.0614, 1.0989] |
| Geometric mean | 1.0874 | 1.1174 | 1.1017 | 1.1200 | 1.1046 | 1.1148 |

## R290 Measure interactions between address selection and reuse

Test five combinations using one compiler and the R279
bitcode. Reuse keeps both the R280 count and the R285
signed-load slot facts. Byte adds the low byte updates
from R275. Memory adds the indexed unary updates from
R230. All also gives low byte reads a separate address
as in R253. FieldsIndex keeps only the R253 and R230
changes. The comparison does not include wide literal
multiplication or backward coalescing.

Compare 9,000 frames and 9,792 blocks with Clang. Run the
R279 protocol with 48 trials per placement starting at
seed 291. Work counts are changes against R261 Control
over six round trips. The first three time ratios compare
with Control at matched entries. The final ratio compares
Zstd with Clang at natural addresses.

| Policy | LZ4 instructions | LZ4 stack | zlib instructions | zlib stack | Zstd instructions | Zstd stack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reuse | -33,177 | 0 | -11,063 | -7,670 | -240,864 | -240,870 |
| Byte | -443,466 | 0 | -11,063 | -7,670 | -240,881 | -240,870 |
| Memory | -443,466 | 0 | -1,853,943 | -7,670 | -2,869,292 | -450,626 |
| All | -443,466 | 0 | -2,077,007 | -580,566 | -2,869,319 | -450,626 |
| FieldsIndex | 0 | 0 | -2,065,944 | -572,896 | -2,628,438 | -209,756 |

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reuse | 399.8 | 0.9927 | 0.9899 | 1.0006 | 1.0849 |
| Byte | 400.1 | 0.9950 | 0.9925 | 1.0010 | 1.0821 |
| Memory | 413.8 | 0.9920 | 0.9920 | 1.0027 | 1.0916 |
| All | 396.5 | 0.9903 | 0.9949 | 0.9975 | 1.0944 |
| FieldsIndex | 403.7 | 0.9945 | 0.9886 | 0.9882 | 1.0749 |

The median of the six control build medians was 404.5 ms.

### Zstd

| Input | Reuse | Byte | Memory | All | FieldsIndex |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9990 [0.9871, 1.0098] | 1.0051 [0.9934, 1.0211] | 0.9978 [0.9906, 1.0107] | 0.9944 [0.9832, 1.0058] | 1.0029 [0.9891, 1.0124] |
| Code | 0.9952 [0.9717, 1.0134] | 0.9941 [0.9773, 1.0241] | 0.9927 [0.9754, 1.0075] | 0.9965 [0.9790, 1.0085] | 0.9989 [0.9829, 1.0210] |
| PDF | 0.9933 [0.9690, 1.0200] | 1.0015 [0.9775, 1.0190] | 0.9511 [0.9365, 0.9697] | 0.9504 [0.9267, 0.9815] | 0.9584 [0.9358, 0.9710] |
| Periodic | 0.9855 [0.9687, 1.0043] | 0.9819 [0.9571, 1.0000] | 1.0192 [1.0007, 1.0296] | 1.0185 [1.0010, 1.0331] | 1.0148 [0.9958, 1.0371] |
| DVI | 0.9939 [0.9854, 1.0042] | 0.9932 [0.9848, 1.0008] | 0.9954 [0.9862, 1.0043] | 0.9911 [0.9829, 0.9990] | 0.9939 [0.9852, 1.0019] |
| SQLite | 0.9894 [0.9795, 1.0020] | 0.9946 [0.9853, 1.0073] | 0.9970 [0.9855, 1.0065] | 0.9923 [0.9815, 0.9996] | 0.9988 [0.9894, 1.0098] |

### LZ4

| Input | Reuse | Byte | Memory | All | FieldsIndex |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0056 [0.9862, 1.0231] | 0.9906 [0.9736, 1.0107] | 0.9946 [0.9790, 1.0110] | 0.9983 [0.9843, 1.0095] | 1.0036 [0.9841, 1.0148] |
| Code | 0.9849 [0.9502, 1.0207] | 0.9962 [0.9699, 1.0171] | 0.9864 [0.9473, 1.0166] | 0.9965 [0.9637, 1.0189] | 0.9961 [0.9734, 1.0177] |
| PDF | 0.9941 [0.9585, 1.0352] | 1.0040 [0.9758, 1.0380] | 1.0223 [0.9882, 1.0593] | 1.0097 [0.9670, 1.0467] | 0.9664 [0.9234, 1.0080] |
| Periodic | 0.9889 [0.9699, 1.0046] | 0.9880 [0.9649, 1.0075] | 0.9793 [0.9703, 0.9981] | 0.9892 [0.9733, 1.0040] | 0.9834 [0.9693, 1.0010] |
| DVI | 0.9814 [0.9710, 0.9930] | 0.9875 [0.9798, 0.9953] | 0.9830 [0.9744, 0.9910] | 0.9872 [0.9745, 0.9931] | 0.9923 [0.9767, 1.0033] |
| SQLite | 0.9844 [0.9741, 0.9921] | 0.9889 [0.9786, 0.9984] | 0.9874 [0.9807, 0.9956] | 0.9888 [0.9786, 1.0007] | 0.9901 [0.9784, 0.9986] |

### zlib

| Input | Reuse | Byte | Memory | All | FieldsIndex |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0058 [0.9907, 1.0181] | 1.0008 [0.9848, 1.0165] | 1.0186 [0.9977, 1.0418] | 1.0022 [0.9833, 1.0210] | 0.9927 [0.9740, 1.0110] |
| Code | 1.0082 [0.9872, 1.0307] | 1.0134 [0.9845, 1.0365] | 1.0058 [0.9767, 1.0235] | 0.9969 [0.9689, 1.0222] | 0.9961 [0.9688, 1.0299] |
| PDF | 0.9997 [0.9768, 1.0161] | 0.9883 [0.9721, 1.0111] | 0.9898 [0.9697, 1.0098] | 0.9795 [0.9544, 0.9982] | 0.9706 [0.9568, 0.9937] |
| Periodic | 0.9978 [0.9774, 1.0195] | 1.0031 [0.9826, 1.0215] | 0.9961 [0.9738, 1.0196] | 1.0081 [0.9841, 1.0286] | 0.9887 [0.9721, 1.0037] |
| DVI | 0.9997 [0.9913, 1.0102] | 0.9981 [0.9874, 1.0062] | 1.0016 [0.9919, 1.0131] | 0.9954 [0.9837, 1.0030] | 0.9888 [0.9773, 0.9988] |
| SQLite | 0.9927 [0.9791, 1.0058] | 1.0027 [0.9933, 1.0118] | 1.0044 [0.9944, 1.0121] | 1.0030 [0.9913, 1.0153] | 0.9930 [0.9846, 1.0010] |

FieldsIndex led on zlib and LZ4. Its executed LZ4 counts did not change. Treat its timing lead as provisional given the small margins and the number of comparisons.

## R291 Discover low word arithmetic across destructive operands

A 64-bit difference often has only one use, a truncation
to i32. Try a word result in the same allocated location.
Require the truncation immediately after its producer,
one use of the producer and no folded load. Keep the IR
types. The truncation becomes an alias for the result
when the instruction already clears its upper half.

Run the [binary projection search](projected_binary.py)
with PYTHONPATH=tools. Compare a total LLVM binary operation
followed by truncation and zero extension with the complete
destination effect of each supported register-register
word operation. Verify tied and distinct operands with Z3.
Flags must be dead. Find ADD, SUB, AND, OR, XOR and IMUL.
These are value proofs. They do not prove the compiler's
allocation or the safety of arbitrary memory folding.

Add the missing x64 word IMUL meaning and encoding. Use
a signed full product to check CF and OF. Its low word
zero extends into the destination. The other arithmetic
flags are undefined. llvm-mca 23 for Skylake gives three
cycles and one micro-op. A conditional REX experiment
left 64 undecoded prefix bytes in the differential test.
Use a uniform REX prefix like the other word ALU rules.
All 256 register pairs now decode. GNU disassembly agrees
on 398 cases after normalization. Reject 27 invalid forms
and round trip 1,704 bytes without fallback. Check 48
cases each of the distinct and tied properties under QEMU,
the meaning engine and Z3.

Sub changes 459 results. All adds one sum and two products.
Loop restricts All to 262 results in loops. Count repeats
R280 count projection. Both combines All and Count.
Enabling signed 32-bit literals has no additional effect
on this module. Check 16,500 Zstd frames and 17,952 LZ4
blocks on eleven builds. Time six of them as in R290,
starting at seed 292. The first three time ratios compare
with R261 Control. The final ratio compares with Clang at
natural addresses.

| Policy | LZ4 instructions | LZ4 stack | zlib instructions | zlib stack | Zstd instructions | Zstd stack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sub | -590,970 | 0 | -114,680 | 0 | +273,812 | +549,494 |
| All | -590,970 | 0 | -114,680 | 0 | +273,812 | +549,494 |
| Loop | -590,958 | 0 | -114,650 | 0 | +273,824 | +549,494 |
| Count | -33,177 | 0 | 0 | 0 | -33 | 0 |
| Both | -665,670 | 0 | -114,680 | 0 | +273,779 | +549,494 |

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Sub | 426.5 | 1.0047 | 1.0034 | 0.9975 | 1.0881 |
| All | 422.1 | 1.0011 | 1.0042 | 0.9950 | 1.1007 |
| Loop | 427.9 | 0.9994 | 1.0028 | 0.9915 | 1.0916 |
| Count | 417.7 | 0.9915 | 0.9961 | 0.9919 | 1.0887 |
| Both | 419.9 | 0.9946 | 0.9986 | 0.9917 | 1.0837 |

The median of the six control build medians was 413.2 ms.

### Zstd

| Input | Sub | All | Loop | Count | Both |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0056 [0.9953, 1.0107] | 1.0040 [0.9943, 1.0093] | 1.0038 [0.9922, 1.0103] | 0.9999 [0.9869, 1.0088] | 1.0041 [0.9943, 1.0155] |
| Code | 1.0069 [0.9954, 1.0149] | 1.0099 [0.9984, 1.0201] | 1.0028 [0.9928, 1.0131] | 1.0024 [0.9920, 1.0108] | 0.9971 [0.9876, 1.0084] |
| PDF | 1.0071 [0.9808, 1.0323] | 0.9902 [0.9620, 1.0170] | 0.9949 [0.9638, 1.0240] | 0.9884 [0.9508, 1.0117] | 0.9829 [0.9558, 1.0284] |
| Periodic | 0.9933 [0.9667, 1.0229] | 0.9893 [0.9507, 1.0149] | 0.9862 [0.9544, 1.0179] | 0.9679 [0.9488, 0.9980] | 0.9700 [0.9420, 0.9879] |
| DVI | 1.0064 [0.9975, 1.0169] | 1.0102 [0.9995, 1.0186] | 1.0059 [0.9960, 1.0153] | 0.9965 [0.9879, 1.0046] | 1.0111 [1.0002, 1.0218] |
| SQLite | 1.0090 [0.9925, 1.0209] | 1.0034 [0.9937, 1.0142] | 1.0030 [0.9930, 1.0191] | 0.9944 [0.9815, 1.0141] | 1.0029 [0.9939, 1.0131] |

### LZ4

| Input | Sub | All | Loop | Count | Both |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0061 [0.9966, 1.0174] | 0.9993 [0.9883, 1.0107] | 1.0075 [0.9961, 1.0133] | 1.0012 [0.9882, 1.0107] | 0.9973 [0.9865, 1.0068] |
| Code | 0.9981 [0.9846, 1.0106] | 0.9923 [0.9819, 1.0053] | 0.9935 [0.9801, 1.0073] | 1.0006 [0.9837, 1.0157] | 0.9879 [0.9730, 1.0001] |
| PDF | 1.0064 [0.9686, 1.0456] | 1.0132 [0.9667, 1.0550] | 1.0216 [0.9813, 1.0642] | 0.9701 [0.9194, 1.0213] | 1.0066 [0.9638, 1.0633] |
| Periodic | 1.0291 [1.0114, 1.0528] | 1.0233 [0.9954, 1.0544] | 1.0104 [0.9836, 1.0400] | 1.0191 [0.9917, 1.0552] | 1.0272 [1.0115, 1.0550] |
| DVI | 0.9989 [0.9878, 1.0099] | 1.0060 [0.9934, 1.0160] | 0.9891 [0.9821, 1.0043] | 0.9989 [0.9856, 1.0094] | 0.9843 [0.9727, 1.0025] |
| SQLite | 0.9826 [0.9635, 1.0053] | 0.9917 [0.9789, 1.0066] | 0.9949 [0.9790, 1.0083] | 0.9871 [0.9656, 1.0051] | 0.9889 [0.9737, 1.0099] |

### zlib

| Input | Sub | All | Loop | Count | Both |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9986 [0.9895, 1.0078] | 1.0047 [0.9921, 1.0175] | 1.0004 [0.9905, 1.0137] | 1.0038 [0.9948, 1.0129] | 1.0052 [0.9951, 1.0203] |
| Code | 0.9918 [0.9788, 1.0026] | 0.9999 [0.9803, 1.0117] | 0.9954 [0.9850, 1.0048] | 0.9949 [0.9812, 1.0089] | 0.9923 [0.9772, 1.0069] |
| PDF | 1.0105 [0.9904, 1.0281] | 0.9919 [0.9702, 1.0155] | 1.0013 [0.9787, 1.0181] | 0.9903 [0.9670, 1.0270] | 0.9890 [0.9717, 1.0178] |
| Periodic | 0.9831 [0.9648, 1.0035] | 0.9805 [0.9587, 1.0088] | 0.9760 [0.9415, 1.0130] | 0.9765 [0.9426, 1.0104] | 0.9946 [0.9607, 1.0298] |
| DVI | 1.0020 [0.9882, 1.0103] | 1.0039 [0.9928, 1.0154] | 0.9969 [0.9855, 1.0131] | 1.0015 [0.9918, 1.0092] | 0.9871 [0.9765, 1.0004] |
| SQLite | 0.9993 [0.9880, 1.0129] | 0.9890 [0.9699, 1.0080] | 0.9790 [0.9578, 0.9983] | 0.9850 [0.9689, 1.0065] | 0.9823 [0.9700, 1.0059] |

The five implementations agreed on 198 query answers across 37 cases.

## R292 Select loop memory updates and share narrow count results

Rebuild four versions on the R279 module. Reuse combines
R285's signed-read slot fact with a stricter count guard.
A total x64 count is at most 64. A fallback scan on zero
can leave arbitrary upper bits. Only alias its truncation
for a single i32 sum with another variable or a logical
right shift by 1 through 31. This keeps 77 of R280's 79
sites. Index enables R283's loop updates alone. Both
combines Index with Reuse. Compare the control object with
R261 and Index with R283 byte for byte. Check Reuse and
Both against separate builds without the experiment switch.

The unary generator now records the memory alternatives
from the vendored Intel XED data. A register-only discovery
cannot authorize a memory destination. R151's array check
proves 24 effects under the XED correspondence. All 32,768
native updates match register sequences. The count driver
checks 360,448 results against Clang in each of two modes.
The update driver checks 1,920 return values and complete
buffers per mode. Include unaligned addresses, wraparound,
volatile accesses, a second store, a different destination,
escaping results and an unsupported constant.

Check 6,000 Zstd frames and 6,528 LZ4 blocks. Repeat R290
with 64 trials per placement and seeds starting at 293.
Compare runtime against Control with matching entries
and separately against Clang at natural addresses for Zstd.
Here are the work changes over six round trips per codec.

| Policy | LZ4 instructions | LZ4 stack | zlib instructions | zlib stack | Zstd instructions | Zstd stack |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Reuse | -33,177 | 0 | -11,063 | -7,670 | -240,831 | -240,870 |
| Index | 0 | 0 | -1,842,880 | 0 | -2,628,411 | -209,756 |
| Both | -33,177 | 0 | -1,853,943 | -7,670 | -2,869,242 | -450,626 |

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Reuse | 393.3 | 0.9973 | 0.9949 | 0.9967 | 1.0728 |
| Index | 394.6 | 0.9917 | 1.0037 | 0.9961 | 1.0702 |
| Both | 410.2 | 0.9936 | 0.9899 | 1.0013 | 1.0794 |

The median of the six control build medians was 396.9 ms.

### Zstd

| Input | Reuse | Index | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9978 [0.9853, 1.0055] | 0.9929 [0.9838, 1.0038] | 0.9993 [0.9872, 1.0064] |
| Code | 0.9934 [0.9814, 1.0026] | 0.9899 [0.9815, 0.9969] | 0.9891 [0.9794, 0.9974] |
| PDF | 1.0009 [0.9920, 1.0109] | 0.9579 [0.9501, 0.9676] | 0.9631 [0.9540, 0.9759] |
| Periodic | 0.9934 [0.9752, 1.0173] | 1.0179 [1.0010, 1.0418] | 1.0228 [1.0032, 1.0447] |
| DVI | 1.0041 [0.9893, 1.0136] | 0.9958 [0.9830, 1.0070] | 0.9920 [0.9807, 1.0045] |
| SQLite | 0.9943 [0.9881, 1.0060] | 0.9968 [0.9871, 1.0052] | 0.9963 [0.9885, 1.0033] |

### LZ4

| Input | Reuse | Index | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9953 [0.9880, 1.0044] | 0.9920 [0.9836, 1.0017] | 0.9914 [0.9834, 0.9974] |
| Code | 0.9913 [0.9796, 1.0026] | 1.0066 [0.9938, 1.0162] | 0.9961 [0.9776, 1.0159] |
| PDF | 0.9980 [0.9697, 1.0183] | 1.0104 [0.9835, 1.0266] | 0.9773 [0.9477, 1.0188] |
| Periodic | 0.9857 [0.9662, 1.0030] | 1.0070 [0.9937, 1.0227] | 0.9794 [0.9616, 0.9947] |
| DVI | 1.0006 [0.9885, 1.0157] | 1.0022 [0.9931, 1.0141] | 1.0066 [0.9897, 1.0197] |
| SQLite | 0.9987 [0.9866, 1.0062] | 1.0042 [0.9947, 1.0137] | 0.9890 [0.9795, 0.9993] |

### zlib

| Input | Reuse | Index | Both |
| --- | ---: | ---: | ---: |
| Source | 0.9972 [0.9876, 1.0135] | 1.0010 [0.9930, 1.0123] | 1.0081 [0.9982, 1.0209] |
| Code | 0.9901 [0.9778, 1.0047] | 0.9895 [0.9771, 1.0021] | 1.0000 [0.9861, 1.0087] |
| PDF | 0.9999 [0.9868, 1.0104] | 0.9937 [0.9830, 1.0111] | 1.0004 [0.9883, 1.0093] |
| Periodic | 0.9906 [0.9672, 1.0110] | 0.9953 [0.9817, 1.0179] | 1.0009 [0.9769, 1.0222] |
| DVI | 0.9993 [0.9861, 1.0111] | 1.0004 [0.9862, 1.0120] | 0.9992 [0.9876, 1.0135] |
| SQLite | 1.0034 [0.9924, 1.0104] | 0.9969 [0.9907, 1.0091] | 0.9995 [0.9906, 1.0093] |

Regenerate tools/fm/function_dag.h after the R291 instruction inventory change. All 75,136 DAG comparisons and make llvm-object-check passed. The carry test now reads the three carry counters by name so count views stay independent.

## R293 Compare integrated code with Clang at matching function addresses

Repeat R261 with R292. Add `--loop-updates` immediately
after `--pair-cycles`. Use the same Clang 23 optimized
BMI2 bitcode for each pair. Run [matched.py](matched.py)
for 64 trials per placement with seeds 293 and 1,293.
Verify the 641 and 646 entry addresses at each of the four
placements, compare streams and report native x86-64 time
divided by Clang time with paired 95% bootstrap intervals.

After timing, run [compile_pairs.py](compile_pairs.py)
for 32 interleaved trials per module. Compare each object
against the expected bytes. R258 is the compiler used
in R261. The backend times include process launch, reading
the optimized module and writing the ELF object. They
exclude the source frontend, offline search and linking.
The Clang flags include `-O2 -ffunction-sections -Xclang
-disable-llvm-passes -c`. Sizes sum function bodies.


| Release | Input | LZ4 | zlib | Zstd |
| --- | --- | ---: | ---: | ---: |
| 1.5.7 | Periodic | 1.0545 [1.0429, 1.0662] | 0.9848 [0.9744, 0.9967] | 1.0837 [1.0717, 1.0966] |
| 1.5.7 | Source | 1.0717 [1.0656, 1.0807] | 1.0749 [1.0667, 1.0813] | 1.0828 [1.0765, 1.0891] |
| 1.5.7 | SQLite | 1.0731 [1.0643, 1.0804] | 1.0539 [1.0436, 1.0653] | 1.0644 [1.0507, 1.0752] |
| 1.5.7 | PDF | 0.9009 [0.8882, 0.9204] | 1.1134 [1.1008, 1.1240] | 1.0341 [1.0180, 1.0472] |
| 1.5.7 | DVI | 1.0789 [1.0722, 1.0857] | 1.0463 [1.0400, 1.0531] | 1.0613 [1.0521, 1.0654] |
| 1.5.7 | Code | 1.0848 [1.0755, 1.0934] | 1.0603 [1.0520, 1.0686] | 1.0842 [1.0776, 1.0910] |
| 1.5.7 | Geometric mean | 1.0418 | 1.0549 | 1.0683 |
| 1.6.0 | Periodic | 1.0489 [1.0350, 1.0590] | 0.9957 [0.9789, 1.0061] | 1.1191 [1.1020, 1.1337] |
| 1.6.0 | Source | 1.0734 [1.0654, 1.0836] | 1.0378 [1.0308, 1.0510] | 1.0691 [1.0605, 1.0779] |
| 1.6.0 | SQLite | 1.0740 [1.0619, 1.0832] | 1.0405 [1.0315, 1.0501] | 1.0691 [1.0599, 1.0738] |
| 1.6.0 | PDF | 0.8913 [0.8790, 0.9055] | 1.1056 [1.0974, 1.1164] | 1.0466 [1.0366, 1.0576] |
| 1.6.0 | DVI | 1.0699 [1.0604, 1.0790] | 1.0490 [1.0400, 1.0588] | 1.0762 [1.0702, 1.0856] |
| 1.6.0 | Code | 1.0814 [1.0733, 1.0950] | 1.0469 [1.0386, 1.0589] | 1.0925 [1.0823, 1.1005] |
| 1.6.0 | Geometric mean | 1.0375 | 1.0454 | 1.0785 |

The equal-weight geometric mean across 36 ratios is 1.0543.

### Bitcode to ELF

| Release | R292 ms | R258 ms | Clang ms | R258 / R292 | Clang / R292 | Fiat bytes | Clang bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.5.7 | 375.6 | 363.1 | 4744.7 | 0.9774 [0.9715, 0.9896] | 12.6660 [12.4059, 12.7394] | 855,970 | 614,234 |
| 1.6.0 | 372.0 | 363.4 | 4709.7 | 0.9742 [0.9686, 0.9865] | 12.7299 [12.5591, 12.8453] | 858,813 | 616,302 |
Zstd still shows the largest gap on both releases. Repeated LZ4 and zlib measurements use the same sources in two different linked programs.

## R294 Measure frozen codec binaries on disjoint Silesia ranges

Freeze the R293 x86-64 binaries for the release with
Zstd 1.6.0. Take a fourth range from each Silesia member
by starting at floor((length - 262144) / 4). Check that
each range is disjoint from the prefix, center and suffix.
These are new byte ranges from known files. The build
does not use any of the samples as profile input.

Use [silesia.py](silesia.py) with `--position quarter`
and the R240 archive. In alphabetical order run the
measurement step of [matched.py](matched.py) with seeds
294 through 305, 48 trials per placement and the same
four sets of function addresses for both compilers.
Compare all output streams before timing. Ratios divide
Fiat time by Clang time with paired 95% intervals.


| Member | LZ4 | zlib | Zstd |
| --- | ---: | ---: | ---: |
| dickens | 1.0817 [1.0689, 1.0977] | 1.0464 [1.0298, 1.0588] | 1.0528 [1.0435, 1.0665] |
| mozilla | 1.0378 [1.0301, 1.0519] | 1.0651 [1.0520, 1.0768] | 1.1057 [1.0950, 1.1147] |
| mr | 1.0535 [1.0417, 1.0694] | 1.0419 [1.0336, 1.0512] | 1.0591 [1.0418, 1.0704] |
| nci | 1.0758 [1.0501, 1.0943] | 0.9980 [0.9835, 1.0108] | 1.0842 [1.0657, 1.0955] |
| ooffice | 1.0532 [1.0420, 1.0685] | 1.0596 [1.0437, 1.0758] | 1.0868 [1.0765, 1.0973] |
| osdb | 1.0506 [1.0282, 1.0766] | 1.0730 [1.0580, 1.0937] | 1.0982 [1.0868, 1.1183] |
| reymont | 1.0803 [1.0681, 1.0915] | 1.0503 [1.0395, 1.0621] | 1.0671 [1.0569, 1.0755] |
| samba | 0.8841 [0.8564, 0.9070] | 1.1006 [1.0853, 1.1285] | 1.0923 [1.0665, 1.1147] |
| sao | 1.0452 [1.0194, 1.0651] | 1.0656 [1.0452, 1.0836] | 1.1129 [1.0829, 1.1398] |
| webster | 1.0683 [1.0477, 1.0796] | 1.0355 [1.0077, 1.0507] | 1.0639 [1.0539, 1.0749] |
| x-ray | 1.0099 [0.9954, 1.0327] | 1.1094 [1.0973, 1.1244] | 1.0778 [1.0705, 1.0870] |
| xml | 1.0391 [1.0241, 1.0549] | 0.9848 [0.9704, 1.0021] | 1.0890 [1.0783, 1.1015] |
| Geometric mean | 1.0386 | 1.0519 | 1.0823 |

Equal weight across 36 cells gives 1.0575.

## R295 Compare the starting and integrated compilers in the same trials

Can we attribute the net change to the compiler? Rebuild
R225 and R293 objects, then run all three producers at the
same addresses within each trial. In matched.py pass
--previous build/llvm-placement223 and --previous-options
with the original seven switches alongside R293's command.
Reject mismatched functions, order, size or entry addresses
after placement. Verify each natural object against the
archived build and each relocated Fiat body against its own
original. Reserve room for the largest of the three bodies.

Use the same six inputs per release. Check outputs, shuffle
versions within each placement and reverse both orders on
the next trial. Start at seed 295 plus 1000 for 1.6.0 plus
the zero-based input index. Take 48 trials at each of four
placements on CPU 3. Compute each comparison independently
as in R293. Count lower and higher R292/R223 ratios and
paired 95% intervals entirely below or above one, without
a multiple-comparison correction. For compile_pairs.py use
48 paired builds on the same core, seed 295 or 1295.

    Zstd    codec    R223/Clang R292/Clang R292/R223  faster slower clear +/-
    1.5.7 LZ4          1.1003     1.0373     0.9412     5      1     5/0
    1.5.7 zlib         1.0665     1.0462     0.9836     6      0     4/0
    1.5.7 Zstd         1.0839     1.0579     0.9788     6      0     4/0
    1.6.0 LZ4          1.1001     1.0400     0.9469     5      1     4/1
    1.6.0 zlib         1.0574     1.0441     0.9875     5      1     4/1
    1.6.0 Zstd         1.0866     1.0788     0.9932     5      1     1/0
    Both  all          1.0824     1.0506     0.9717    32      4    22/2
    1.5.7 ms R223 R292 392.08 407.77 ratio 1.0173 [0.9924, 1.0592]
    1.6.0 ms R223 R292 407.89 408.36 ratio 1.0100 [0.9898, 1.0433]
Each ratio is a median before geometric averaging, so the quotient of two Clang ratios need not equal the direct paired estimate. The two-compiler mode still produces the identical first placed Fiat executable on 1.6.0.

## R296 Time ordinary links and separate encoding from decoding

Use the [natural layout driver](natural.py) on the R295
1.6.0 directory. Link all three unplaced objects and a
second Clang build without -ffunction-sections. Keep the
other backend options and optimized bitcode fixed. Compare
streams before timing and verify the restored buffer.
Use codec.c --phases to time encode and decode separately.

Give the six R293 inputs in order followed by the twelve
R294 ranges alphabetically. Start at seed 296, add one
per input and use 48 trials with reversed orders in pairs.
Sum encode and decode within each trial before dividing
times. Take the median ratio per input, then geometric
means across inputs and codecs. This measures a single
link layout. It also groups repeated operations by direction,
so compare the results with R295 only qualitatively.

| Phase | Sectioned / plain Clang | Current / plain Clang | Current / previous |
| --- | ---: | ---: | ---: |
| LZ4 encode | 0.9587 | 1.0136 | 0.9234 |
| LZ4 decode | 0.9874 | 1.1011 | 1.0823 |
| zlib encode | 0.9829 | 1.0185 | 0.9797 |
| zlib decode | 1.0320 | 1.1682 | 1.0192 |
| Zstd encode | 1.0045 | 1.0884 | 0.9944 |
| Zstd decode | 1.0036 | 1.0778 | 1.0047 |
| LZ4 sum | 0.9645 | 1.0216 | 0.9399 |
| zlib sum | 0.9862 | 1.0335 | 0.9826 |
| Zstd sum | 1.0024 | 1.0861 | 0.9977 |
| Overall sum | 0.9843 | 1.0467 | 0.9731 |
The sum weights each direction by its elapsed time on the input. A faster encoder can conceal a slower decoder.

## R297 Measure the cost of enabling the complete codec configuration

On the R293 release with Zstd 1.6.0 the plain compiler
rejects llvm.x86.bmi.bzhi.64. Use --bitstream alone as the
functional baseline. Compare against the full set of switches
from the same source tree and against Clang 23. Run R295
with --previous-options=--bitstream and the same compiler
on both sides. Use 32 trials at each matched placement and
48 pairs in compile_pairs.py. Start at seed 297.

All three builds contain 646 functions. The smaller option
set emits 985,333 bytes, the full set 858,813 and Clang
616,302. Measure the six R293 inputs in the same order.

| Codec | Bitstream / Clang | Full / Clang | Full / bitstream |
| --- | ---: | ---: | ---: |
| lz4 | 1.1124 | 1.0466 | 0.9397 |
| zlib | 1.0797 | 1.0454 | 0.9634 |
| zstd | 1.2690 | 1.0796 | 0.8482 |
| All | 1.1508 | 1.0571 | 0.9157 |

Median build times in ms 400.1 403.4 and paired ratio 1.0037 [0.9692, 1.0260]
The complete invocation uses `--loop-spills --chain-blocks --pair-cycles --loop-updates --split-guards --delay-reads --simd-regions --vector-blocks --bitstream` before the covers, input and output arguments.

## R298 Measure the marginal runtime of five option groups

Remove one switch or dependent pair from R293 at a time
on the 1.6.0 module. Spills removes --loop-spills, Chain
removes --chain-blocks and --pair-cycles, Guards removes
--split-guards, Delay removes --delay-reads and SIMD
removes --simd-regions and --vector-blocks. Retain
--loop-updates and --bitstream in every variant.

Run vector_blocks.py with the same R292 placement compiler
for each variant. Start at seed 299 with inputs in R290 order
and add 2,000 per input. Compare all streams before timing.
Use 32 trials per placement. Ratios below one favor removing
the option. The final Zstd column instead compares to plain
Clang with natural layouts. Build times are descriptive.

| Variant | Build ms | Zstd | LZ4 | zlib | Natural Zstd / Clang |
| --- | ---: | ---: | ---: | ---: | ---: |
| Spills | 408.4 | 1.0816 | 0.9934 | 1.0071 | 1.1810 |
| Chain | 432.1 | 1.0068 | 1.0415 | 0.9833 | 1.1069 |
| Guards | 427.1 | 1.0200 | 1.0014 | 0.9946 | 1.1095 |
| Delay | 435.4 | 1.0010 | 1.0046 | 0.9880 | 1.1165 |
| SIMD | 441.1 | 1.0066 | 1.0182 | 1.0186 | 1.1161 |

The median of the six control build medians was 433.9 ms.

### Zstd

| Input | Spills | Chain | Guards | Delay | SIMD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0762 [1.0643, 1.0924] | 1.0221 [1.0087, 1.0432] | 1.0154 [1.0025, 1.0281] | 0.9996 [0.9872, 1.0142] | 1.0162 [0.9995, 1.0305] |
| Code | 1.0924 [1.0722, 1.1107] | 1.0196 [1.0071, 1.0330] | 1.0262 [1.0156, 1.0433] | 1.0035 [0.9892, 1.0141] | 1.0126 [0.9954, 1.0249] |
| PDF | 1.1104 [1.0854, 1.1377] | 0.9737 [0.9573, 0.9961] | 1.0257 [0.9889, 1.0551] | 1.0120 [0.9935, 1.0371] | 1.0108 [0.9707, 1.0446] |
| Periodic | 1.0862 [1.0561, 1.1293] | 1.0228 [0.9968, 1.0456] | 1.0395 [0.9958, 1.0733] | 1.0197 [0.9849, 1.0488] | 1.0180 [0.9902, 1.0488] |
| DVI | 1.0795 [1.0595, 1.1019] | 1.0200 [1.0028, 1.0448] | 1.0227 [0.9962, 1.0360] | 0.9998 [0.9770, 1.0172] | 1.0104 [0.9977, 1.0299] |
| SQLite | 1.0461 [0.9933, 1.0738] | 0.9840 [0.9333, 1.0203] | 0.9910 [0.9421, 1.0115] | 0.9717 [0.9271, 1.0114] | 0.9723 [0.9303, 1.0393] |

### LZ4

| Input | Spills | Chain | Guards | Delay | SIMD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 0.9672 [0.9469, 0.9868] | 1.0077 [0.9914, 1.0352] | 0.9884 [0.9747, 1.0030] | 0.9945 [0.9723, 1.0166] | 1.0050 [0.9813, 1.0184] |
| Code | 0.9928 [0.9742, 1.0129] | 1.0320 [1.0142, 1.0521] | 1.0198 [0.9980, 1.0333] | 1.0137 [0.9963, 1.0292] | 1.0229 [1.0043, 1.0504] |
| PDF | 1.0572 [1.0199, 1.1200] | 1.2181 [1.1634, 1.2694] | 0.9887 [0.9600, 1.0301] | 1.0102 [0.9747, 1.0615] | 1.0387 [1.0037, 1.0756] |
| Periodic | 0.9918 [0.9615, 1.0145] | 0.9828 [0.9656, 1.0053] | 1.0080 [0.9853, 1.0319] | 1.0006 [0.9763, 1.0196] | 1.0131 [0.9892, 1.0366] |
| DVI | 0.9704 [0.9488, 0.9987] | 1.0158 [0.9948, 1.0454] | 1.0086 [0.9906, 1.0251] | 0.9935 [0.9694, 1.0238] | 1.0327 [1.0052, 1.0555] |
| SQLite | 0.9838 [0.9417, 1.0326] | 1.0091 [0.9782, 1.0526] | 0.9955 [0.9411, 1.0369] | 1.0151 [0.9681, 1.0581] | 0.9974 [0.9481, 1.0391] |

### zlib

| Input | Spills | Chain | Guards | Delay | SIMD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Source | 1.0212 [1.0053, 1.0394] | 1.0100 [0.9894, 1.0210] | 0.9924 [0.9734, 1.0046] | 0.9906 [0.9694, 1.0069] | 1.0280 [1.0032, 1.0496] |
| Code | 1.0158 [1.0003, 1.0250] | 0.9821 [0.9673, 0.9952] | 0.9956 [0.9793, 1.0080] | 0.9901 [0.9755, 1.0133] | 1.0003 [0.9917, 1.0174] |
| PDF | 1.0112 [0.9897, 1.0323] | 0.9991 [0.9712, 1.0196] | 1.0030 [0.9896, 1.0298] | 0.9984 [0.9759, 1.0107] | 1.0357 [1.0042, 1.0588] |
| Periodic | 0.9921 [0.9682, 1.0234] | 0.9751 [0.9573, 1.0044] | 0.9874 [0.9636, 1.0267] | 0.9909 [0.9593, 1.0128] | 1.0478 [1.0193, 1.0685] |
| DVI | 1.0119 [0.9810, 1.0364] | 1.0060 [0.9594, 1.0250] | 1.0082 [0.9748, 1.0252] | 0.9869 [0.9580, 1.0043] | 1.0303 [0.9877, 1.0537] |
| SQLite | 0.9906 [0.9652, 1.0495] | 0.9296 [0.8786, 0.9863] | 0.9810 [0.9145, 1.0334] | 0.9716 [0.9234, 1.0332] | 0.9714 [0.8843, 1.0046] |

The largest footprint change came from removing SIMD. It added 87,361 function bytes across 69 changed bodies. Removing delayed reads changed only three bodies.

## R299 Separate decoder effects from ordinary link placement

Repeat the R296 direction test using the R295 executables
for 1.6.0. Keep all 646 entry addresses equal across R223,
R292 and sectioned Clang at each of four offsets. Run
matched.py with --phases and --previous on the same 18
inputs in R296 order, seed 299 and 24 trials per placement.

Report geometric means of per-input ratios. Count inputs
where R292 was faster than R223, then their paired 95%
intervals wholly below or above one. These counts are
exploratory, without adjustment for multiple comparisons.

| Direction | R223 / Clang | R292 / Clang | R292 / R223 | Faster | Clear faster / slower |
| --- | ---: | ---: | ---: | ---: | ---: |
| lz4-encode | 1.1354 | 1.0279 | 0.9076 | 17 | 13 / 0 |
| lz4-decode | 1.0683 | 1.0603 | 0.9939 | 10 | 1 / 0 |
| zlib-encode | 1.0673 | 1.0378 | 0.9664 | 18 | 9 / 0 |
| zlib-decode | 1.1411 | 1.1361 | 0.9948 | 13 | 0 / 0 |
| zstd-encode | 1.0890 | 1.0725 | 0.9834 | 16 | 3 / 0 |
| zstd-decode | 1.0880 | 1.0893 | 1.0007 | 7 | 0 / 0 |
The largest relative gap is in zlib decode. Its contribution to total runtime also depends on the absolute time spent there.

## R300 Quantify the remaining codec gap and test sensitivity

### What changed since R223

The x86-64 compiler reduced the measured gap from 8.24% to
5.06% against Clang 23 in R295. Comparing the two Fiat builds
directly gives a 2.83% improvement. The direct pairs and the
two Clang comparisons use separate medians. R293 measured
12.67 to 12.73 times the backend compilation throughput of
Clang, including process startup. Both consume the same
optimized bitcode. The measurement excludes the C frontend,
offline rule discovery and linking. LLVM still supplies the
bitcode reader. Function bodies occupy about 39% more bytes
than Clang's.

* R227, R239 and R242 select feature-legal counts, carry byte
  addresses across joins and eliminate unused CPUID queries
  under explicit effect constraints.
* R245 and R258 keep paths together and pair guarded visits
  while preserving both exits. R292 shares narrow counts and
  selects memory updates with matching read/write effects.
* R252, R276 and R291 extend the instruction database. Finding
  an equivalent operation does not establish its profitability.
  R291's narrower arithmetic stayed out of the online path.

R294 measured a 5.75% gap on unused ranges of twelve known
files. R296's ordinary static link gave a 4.67% gap for the
sum of separately timed phases. Neither result generalizes
to other CPUs or to a whole source build. R297 and R298
measure how much the command-line options matter.

### Reproduce the cumulative comparison

Use R204 and R210's Direct O2 linked modules on x86-64 Linux
with BMI2. Use LLVM 23 and the six R293 inputs in the same
order on both releases. R223 is d5b91aa and R292 is e401d70.
Build each checkout with make build/llvm-object build/llvm-placement.
Keep each executable next to its own libmeaning.so. The current
benchmark scripts accept the previous compiler by absolute path.

For each module, set bc to the linked file, dir to a new output
directory, old to the R223 checkout and seed to 295 or 1295.
Set lz4, zlib and zstd to the three include directories. Set
the six payload paths to 256 KiB files. From the current checkout
run the following with a CPU available to the process.

```sh
base="--loop-spills --chain-blocks"
tail_flags="--split-guards --delay-reads --simd-regions --vector-blocks --bitstream"
previous="$base $tail_flags"
current="$base --pair-cycles --loop-updates $tail_flags"
taskset -c "$cpu" python3 benchmarks/meaning/matched.py \
  "$dir" "$bc" "$lz4" "$zlib" "$zstd" \
  --previous "$old/build/llvm-placement" --previous-options="$previous" \
  --options="$current" --seed "$seed" --trials 48 \
  --input "$periodic" --input "$source" --input "$sqlite" \
  --input "$pdf" --input "$dvi" --input "$code"
```

Run `python3 benchmarks/meaning/sensitivity.py dir157 dir160`
on those output directories. Group repeated inputs across releases.
Take the median paired runtime ratio for each placement, input,
module and codec. Recompute the geometric mean after removing
each input, placement or codec in turn. The bounds show the
range of these estimates. They are descriptive, without a
confidence interpretation.

| Ratio | All | Omit input | Omit placement | Omit codec |
| --- | ---: | ---: | ---: | ---: |
| Previous / Clang | 1.0824 | 1.0755 to 1.0913 | 1.0813 to 1.0830 | 1.0735 to 1.0927 |
| Current / Clang | 1.0506 | 1.0459 to 1.0587 | 1.0488 to 1.0534 | 1.0419 to 1.0566 |
| Current / previous | 0.9717 | 0.9646 to 0.9846 | 0.9696 to 0.9731 | 0.9646 to 0.9858 |

### Where the remaining time goes

Use `sensitivity.py --phases dir` on the R299 three-way
measurements. Within each trial sum encode and decode for
each codec. Take the median paired ratio by placement and
input and the geometric mean of those ratios across all
three codecs. Replace one Fiat phase time with its paired
Clang measurement and repeat. This is arithmetic on samples.
It assumes all other times stay fixed and predicts neither
a particular optimization nor its effect on layout.

For absolute differences take the median paired difference
in microseconds per 256 KiB at each input and placement.
Report the arithmetic mean of those medians.

Measured sum ratio 1.0508

| Phase | Mean paired excess in us | Ratio with phase at parity |
| --- | ---: | ---: |
| LZ4 encode | 28.99 | 1.0419 |
| LZ4 decode | 1.67 | 1.0485 |
| zlib encode | 494.02 | 1.0395 |
| zlib decode | 144.14 | 1.0470 |
| Zstd encode | 80.71 | 1.0312 |
| Zstd decode | 26.65 | 1.0452 |
The largest relative loss in R299 was zlib decoding. Closing that gap alone moves the combined estimate by only 0.38 percentage points. For a follow-up, measure Zstd and zlib encoder hot paths separately, keep the decoder and compile-time checks, and repeat the paired comparison before accepting any change. No codec-specific profiles or Clang substitutions enter the compiler.
