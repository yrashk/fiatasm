# Wasm x86-64 measurements

These are exploratory results from a shared Intel Xeon Platinum 8573C
running Linux. Some earlier runs overlapped other repository checks. Scheduling and CPU
frequency varied, so compare engines within each run. Each section links the
raw samples for that experiment. The mixed baseline uses the default C99 `-O2` build.
Wasmtime 36.0.0 uses Cranelift's speed setting.

## Byte transfers and counted loops at `ab4967f`

The [shared rules](../../docs/WASM.md#compiling-raw-bytes-in-fiat-rules)
kept byte-indexed transfers in registers and recognized more loops in
the original binary. On x86-64 the adjacent byte search checks 16 pairs
at once. The Adler loop uses SSE2 to sum 16 bytes with weights 16 to 1.

All 15 batches matched the Node results. The rules beat Wasmtime on all
11 Clang medians. The four upstream projects still took 2.2 to 4.1 times
as long as Wasmtime. The [samples and hashes](rules-x64-ab4967f.json)
use the [batch protocol](../../docs/WASM.md#check-the-clang-workloads-and-scalar-functions)
with three warmups and 31 timed batches on CPU 1. Each rules-only ELF
ran separately from the mixed and Wasmtime benchmarks. The linked
self-host check overlapped the first project runs. Times are median
thread CPU ns per row or call.

| Export | Rules only | Mixed `792935e` | Wasmtime 36 |
| --- | ---: | ---: | ---: |
| string_search | 86.60 | 128.39 | 206.08 |
| sort | 165.87 | 137.10 | 311.05 |
| djb2 | 165.55 | 139.02 | 213.57 |
| adler32 | 155.69 | 178.82 | 275.99 |
| interpreter | 799.53 | 795.37 | 908.80 |
| mul_add64 | 0.67 | 0.69 | 1.87 |
| gcd | 74.78 | 70.63 | 115.50 |
| sum | 0.66 | 0.46 | 2.22 |
| popcnt | 0.47 | 0.47 | 1.80 |
| quotient | 0.68 | 0.69 | 2.15 |
| minimum64 | 0.50 | 1.07 | 2.65 |
| jsmn | 1094.25 | 280.48 | 303.09 |
| lz4 | 142.18 | 60.32 | 64.78 |
| qoi | 1603.01 | 629.27 | 650.00 |
| heatshrink | 11002.81 | 2509.64 | 2678.32 |

The callable `fiat.wasm` image shrank from 53,805 to 51,949 bytes.
The JIT and linked executable both reproduced all 32,628 bytes of
`build/fiat-x64`. Each timed JIT invocation assembled `src/fiat-x64.fi`
with a fresh frame. Times include callbacks and exclude compilation,
setup and verification.

| Engine | Median CPU seconds | Range over four runs |
| --- | ---: | ---: |
| Rules `ab4967f` | 12.13 | 11.09–16.82 |
| Rules `c81155c` | 17.53 | 14.89–21.91 |
| Mixed `792935e` | 14.94 | 12.87–17.21 |
| Wasmtime 36 | 20.01 | 16.17–22.18 |

Each round ran both rules images before and after the comparison
benchmarks. The second round reversed the image order. Other tests
ran on a separate CPU. The ranges overlap and load varied, so the
size of the win remains uncertain.

## Scalar map selection at `8ac34cb`

The [binary selector](../../lib/wasm-binary-map-x64.fi) recognizes a
complete counted loop and its leaf callee. Previously each iteration
performed a checked function call. The rules now check the invariant
bounds before entering the shared native loop. The scalar batches below
each process 160,000 rows. Times are median thread CPU ns per row.

| Export | Rules only | Mixed `792935e` | Wasmtime 36 |
| --- | ---: | ---: | ---: |
| mul_add64 | 0.67 | 0.69 | 1.93 |
| gcd | 110.54 | 91.74 | 150.96 |
| sum | 0.45 | 0.47 | 2.42 |
| popcnt | 0.47 | 0.47 | 1.59 |
| quotient | 0.68 | 0.71 | 2.26 |
| minimum64 | 0.51 | 0.55 | 1.86 |

The [raw samples](rules-x64-8ac34cb.json) cover 15 exports. All matched
the Node oracle. The six scalar medians beat Wasmtime. Wasmtime won
the other five Clang workloads and all four upstream projects. These
results measure complete loops with the guard satisfied. Individual
calls and loops that fail a guard still use ordinary lowering.

The [batch protocol](../../docs/WASM.md#check-the-clang-workloads-and-scalar-functions)
used CPU 1, three warmups and 31 samples. The rules-only ELF ran separately
from the host API benchmarks. The repository gate was idle for this run.
The `fiat.wasm` image stayed byte-identical to `5e642ba`. Fresh JIT runs
took 18.95 and 18.68 CPU seconds versus 18.48 and 18.04 for Wasmtime and
15.58 and 14.60 for the mixed baseline. Both JIT outputs matched all
32,628 bytes. With two runs and variable load, the small gap is uncertain.

## Checked byte indexing at `5e642ba`

The x64 rules use scaled addressing for checked byte indices, update a
pinned local in place and add relative dispatch offsets directly from
memory. For `fiat.wasm` the callable image shrank from 59,957 to 53,805
bytes. Both the linked executable and JIT reproduced the native compiler
byte for byte.

| CPU seconds to assemble `src/fiat-x64.fi` | First run | Second run |
| --- | ---: | ---: |
| Rules only | 18.30 | 25.12 |
| Mixed `792935e` | 11.45 | 12.79 |
| Wasmtime 36 | 14.58 | 16.18 |

The [samples and hashes](rules-x64-5e642ba.json) also cover all 15
[batch workloads](../../docs/WASM.md#check-the-clang-workloads-and-scalar-functions)
under the same protocol as the previous run below. All outputs matched.
Wasmtime won all 15 medians. The closest was GCD at 178.63 ns per call
for the rules and 122.07 ns for Wasmtime. The self-host runs included
device callbacks and excluded setup, compilation and verification.
Each rules-only invocation used a fresh process and frame on CPU 1 after
the comparison runs. Machine load varied during the repository checks.
Two samples per engine leave the size of the speed change uncertain.

## Rules-only binary input at `8561058`

The [shared binary rules](../../docs/WASM.md#compiling-raw-bytes-in-fiat-rules)
ran all 15 batch exports. The [raw thread CPU samples](rules-x64-8561058.json)
include the input and output hashes. Every batch matched the Node oracle.
The table shows median nanoseconds per guest call. Lower is faster.

| Export | Rules only | Mixed `792935e` | Wasmtime 36 |
| --- | ---: | ---: | ---: |
| jsmn | 951.58 | 290.09 | 306.35 |
| lz4 | 144.47 | 59.18 | 65.36 |
| qoi | 1394.9 | 606.94 | 736.17 |
| heatshrink | 10199.98 | 2082.08 | 2412.26 |
| string_search | 462.83 | 88.42 | 149.86 |
| sort | 783.22 | 137.37 | 305.5 |
| djb2 | 616.59 | 131.61 | 208.25 |
| adler32 | 797.08 | 179.88 | 264.01 |
| interpreter | 1615.86 | 777.31 | 920.08 |
| mul_add64 | 7.28 | 0.69 | 1.95 |
| gcd | 167.96 | 67.84 | 112.09 |
| sum | 9.82 | 0.47 | 2.29 |
| popcnt | 7.85 | 0.47 | 1.47 |
| quotient | 12.73 | 0.68 | 2.2 |
| minimum64 | 13.37 | 0.56 | 1.71 |

Each standalone executable ran three warmups and 31 checked samples on
CPU 1. The existing project and Clang runners measured the mixed baseline
and Wasmtime separately on that CPU. The runs used identical modules,
inputs and expected outputs. The ELF calls its entry directly. The other
runners include one host API call per batch. The repository gate was
running during measurement, so these are exploratory comparisons.

On `fiat.wasm`, two fresh instances of the rules-only x64 JIT assembled
`src/fiat-x64.fi` in 31.73 and 27.29 CPU seconds. The mixed baseline took
11.39 and 11.87 seconds, and Wasmtime took 13.60 and 15.10. All outputs
matched the 32,628-byte native compiler. Timing includes device callbacks
and excludes compilation, setup and checking. The rules-only image was
mapped once for both calls. The linked ELF also produced the same bytes.

## Earlier mixed C and Fiat measurements

The sections below cover the compiler with a C reader and validator.

## Scalar maps and full inputs

At `399b897`, Fiat won all six scalar and five Clang medians against
Wasmtime. The four Clang workloads that regressed in the last round took
10–16% less CPU time than the build before that regression. On the
[larger inputs](real-x64-map.json), both workloads went from behind
Wasmtime to ahead. The photo result is close enough to warrant a repeat
on another host.

| Median CPU ms per full input | Fiat 5f2cfae | Fiat 399b897 | Wasmtime | Fiat wins vs Wasmtime |
|---|---:|---:|---:|---:|
| jsmn, twitter.json | 5.210 | 3.362 | 4.651 | 258/270 |
| QOI, astronaut | 2.473 | 2.262 | 2.319 | 159/270 |

The simdjson v3.9.4 file contains 631,515 bytes and produces 27,259
tokens. The NASA photograph of Eileen Collins from scikit-image v0.22
has 512 × 512 pixels. Reference QOI encoding produced 510,161 bytes
outside timing. JIT and linked AOT matched Node on all 436,144 token
bytes and 1,048,576 RGBA bytes. The decoded pixels also matched the source.
Fiat used 27.7% less CPU on JSON and 2.5% less on the photo. Only JSON
cleared the 5% target.

A [540-trial repeat](real-x64-repeat.json) on the same CPU used the
same library, module and fixture hashes. To reproduce it, change the
real benchmark below to `--samples 540 --output repeat.json`.

| Median CPU ms per input | Fiat 5f2cfae | Fiat 399b897 | Wasmtime | Fiat wins vs Wasmtime |
|---|---:|---:|---:|---:|
| jsmn, twitter.json | 5.652 | 3.570 | 4.905 | 503/540 |
| QOI, astronaut | 2.579 | 2.307 | 2.370 | 312/540 |

The repeat gave jsmn a 27.2% lead and QOI a 2.6% lead. Splitting
both runs into consecutive blocks of 90 trials gives nine comparisons.
Within each block we divided Fiat's median by Wasmtime's median.
QOI used 0.9–8.8% less CPU and cleared 5% in two blocks. jsmn used
24.5–30.4% less CPU and cleared 5% in all nine. These blocks describe
variation on one shared machine.

The photo uses the two-byte delta format for 159,063 of 235,564
records. Testing that range directly with a signed byte comparison
and carrying channel values across the branch into the index calculation
both failed to improve the median in exploratory runs. Neither change
is in the measured compiler.

[Clang and scalar measurements](clang-x64-map.json) use the earlier
`61c4c15` baseline. Each trial runs 10,000 guest calls for Clang or
160,000 elements through the existing guest loops for the scalar exports.
The scalar numbers measure throughput inside Wasm. They do not predict
the latency of calling one export from the host.

| Median CPU ns per call or element | Fiat 61c4c15 | Fiat 399b897 | Wasmtime | Fiat wins vs Wasmtime |
|---|---:|---:|---:|---:|
| string_search | 104.370 | 88.395 | 150.777 | 87/90 |
| sort | 141.495 | 126.920 | 282.842 | 89/90 |
| djb2 | 145.275 | 130.185 | 210.697 | 87/90 |
| adler32 | 218.292 | 184.090 | 263.787 | 88/90 |
| interpreter | 771.813 | 759.308 | 917.209 | 85/90 |
| mul_add64 | 4.301 | 0.692 | 1.764 | 89/90 |
| gcd | 151.874 | 68.570 | 114.498 | 90/90 |
| sum | 4.776 | 0.465 | 2.024 | 90/90 |
| popcnt | 4.870 | 0.475 | 1.620 | 89/90 |
| quotient | 8.553 | 0.689 | 2.185 | 90/90 |
| minimum64 | 9.829 | 0.580 | 1.808 | 88/90 |

The [map rules](../../lib/wasm-map-x64.fi) recognize a complete pure
callee and its caller's traversal. They can then use binary GCD, packed
population counts or paired divisions. Guards and scalar replay preserve
overlap, partial writes and trap order. Grouped recurrences and scans
also reduce loop overhead in Clang and JSON. The [small project
batches](projects-x64-map.json) still use 512 records per trial.
LZ4 took 1.1% more CPU than the previous Fiat build.

| Median CPU ns per record | Fiat 5f2cfae | Fiat 399b897 | Wasmtime | Fiat wins vs Wasmtime |
|---|---:|---:|---:|---:|
| jsmn | 303.290 | 285.408 | 312.927 | 61/90 |
| LZ4 | 59.446 | 60.102 | 64.888 | 78/90 |
| QOI | 600.028 | 570.369 | 616.821 | 60/90 |
| Heatshrink | 2063.446 | 2043.580 | 2300.454 | 73/90 |

[Full assembly](selfhost-map.json) through `fiat.wasm` took 11.274 CPU
seconds against 11.278 for the previous Fiat and 13.910 for Wasmtime.
Fiat won all six rounds against Wasmtime. Both Fiat builds emitted the
same 6,804-byte entry. Each round reproduced the native 32,472 bytes.
Median compilation took 218 ms for Fiat, 244 ms for the previous Fiat
and 5.39 ms for Wasmtime.

The [old](costs-5f2cfae.json) and [new](costs-map.json) six-second
profiles suggest where to look next. Operand stack samples on mul_add64
fell from 335/1,241 to 0/1,214. On the photo, register or immediate
transfers fell from 332/1,177 to 176/1,191, but local frame accesses
rose from 219/1,177 to 378/1,191. Sampling ran alongside other checks
and cannot establish the cost of individual instructions. See the
[old scalar](profile-scalar-5f2cfae.json), [old inputs](profile-real-5f2cfae.json),
[new scalar](profile-scalar-map.json), [new inputs](profile-real-map.json),
[Clang](profile-clang-map.json) and [assembler](profile-assembler-map.json) profiles.

The timed runs followed the repository checks. They rotate engine order
and measure warm thread CPU time on one logical CPU. Build each library
at the indicated revision as below. Set BASE to the path for `5f2cfae`,
EARLY for `61c4c15` and CURRENT for `399b897`. The larger inputs also need
ImageMagick's `convert`. Run once online to fill the caches, then use
`--offline` on subsequent project and real runs.

```sh
python3 spikes/wasm_clang_bench.py --baseline "$EARLY" --current "$CURRENT" --samples 90 --cpu 1 --output clang.json
python3 spikes/wasm_projects_bench.py --baseline "$BASE" --current "$CURRENT" --cache /tmp/projects-cache --samples 90 --cpu 1 --output projects.json
python3 spikes/wasm_real_bench.py --baseline "$BASE" --current "$CURRENT" --cache /tmp/real-cache --samples 270 --cpu 1 --output real.json
python3 spikes/wasm_batch_check.py --offline --projects /tmp/projects-cache --real /tmp/real-cache --library "$CURRENT"
taskset -c 3 python3 spikes/wasm_selfhost_bench.py --baseline "$BASE" --library "$CURRENT" --revision "$(git rev-parse HEAD)" --wasm build/fiat.wasm --samples 6 --output assembly.json
for group in real scalar clang assembler
do
    python3 spikes/wasm_profile.py "$group" --library "$CURRENT" --cpu 1 --cache /tmp/real-cache --offline --seconds 6 --dump-dir /tmp/images --output "profile-$group.json"
done
python3 spikes/wasm_profile_costs.py --detailed /tmp/images profile-{real,scalar,clang,assembler}.json
```

## Fewer x64 transfers and shared byte dispatch

At `7a91cad`, Fiat used less median execution CPU time than Wasmtime
on the four [upstream kernels](projects-x64-cut.json) and five
[Clang workloads](clang-x64-cut.json) below. Each row reports CPU
nanoseconds per guest call. CPU 1 ran 90 samples per engine with
rotating order after the repository checks finished. Each upstream
sample processed 512 small records and each Clang sample made 10,000
calls. Compilation, setup and result checks are outside the timer.
Wins count pairs in which Fiat at `7a91cad` used less CPU than Wasmtime.

| Kernel | Fiat 61c4c15 | Fiat 7a91cad | Wasmtime 36 | Wins |
|---|---:|---:|---:|---:|
| jsmn parse | 397.81 | 306.43 | 315.00 | 50/90 |
| LZ4 decompress | 71.94 | 59.55 | 64.14 | 78/90 |
| QOI decode | 875.17 | 582.42 | 601.14 | 56/90 |
| Heatshrink decode | 6,078.21 | 2,817.22 | 3,384.33 | 57/90 |
| string_search | 103.99 | 111.13 | 148.20 | 82/90 |
| sort | 145.57 | 153.26 | 324.07 | 87/90 |
| djb2 | 141.58 | 145.86 | 206.31 | 81/90 |
| adler32 | 277.83 | 281.93 | 310.55 | 65/90 |
| interpreter | 785.64 | 760.13 | 953.66 | 83/90 |

The geometric mean of Fiat's median time divided by Wasmtime's was
0.924 upstream and 0.711 on Clang. Fiat won 241/360 and 398/450
pairs respectively. The four kernels use the same source, input and
output hashes as the [earlier run](#upstream-c-libraries). Both JIT
and linked AOT matched all 98,304 output bytes per project. The jsmn
and QOI margins are small. Small synthetic inputs, CPU frequency
changes and shared-host noise limit how far these results generalize.
Four Clang medians rose 1.5–6.9% against the previous Fiat build.
Wasmtime still won all six small scalar exports.

A [separate jsmn comparison](jsmn-21fb0b7.json) against the draft PR
at `21fb0b7` measured 383.54 ns for the draft, 307.11 ns for `7a91cad`
and 315.58 ns for Wasmtime. Fiat won 76/90 pairs against the draft
and 49/90 against Wasmtime. The recovery against the draft is clearer
than the small lead over Wasmtime.

In [six full assembly rounds](selfhost-cut.json) on CPU 3, Fiat took
15.97 CPU seconds versus 18.22 for Wasmtime and won five pairs.
All 18 assemblies reproduced the 32,472 native bytes. The baseline
measured 13.90 seconds even though the 6,804-byte entry was identical
in both Fiat builds. The current build ranged from 13.34 to 21.87
seconds. Treat the size of the lead with caution. Median compilation
cost was 332 ms for Fiat and 9.46 ms for Wasmtime.

### Where the transfers went

The [rules](../../docs/WASM.md#removing-transfers-on-x64) combine
comparisons with branches, reuse register operands across stores and
specialize loops with checked fallbacks. The [dynamic counts](transfers-cut.json)
cover one complete 512-record batch per project per build. Transfers count
register-to-register MOV instructions plus MOVD and MOVQ between integer
and XMM registers. Stack accesses are instructions addressing the Wasm
operand stack through rbx. These are instruction visits in Unicorn 2.1.4.
A repeated string instruction can generate several visits.

| Project | Transfers before | Transfers after | Stack before | Stack after |
|---|---:|---:|---:|---:|
| jsmn | 513,100 | 428,469 | 158,722 | 23,554 |
| LZ4 | 56,376 | 54,328 | 14,338 | 8,194 |
| QOI | 456,801 | 370,166 | 428,504 | 29,186 |
| Heatshrink | 3,740,259 | 1,297,092 | 591,589 | 583,651 |

QOI added 58,777 general-register moves while removing 145,412 XMM
transfers. LZ4 added 3,072 frame accesses. The profiler and counter
produced matching entry hashes for all eight images. See the sampled
[project profiles](profile-projects-cut.json), [instruction groups](costs-projects-cut.json),
[Clang profiles](profile-clang-cut.json), [assembler profile](profile-assembler-cut.json)
and [combined counts](costs-cut.json). Other checks ran during sampling.

Follow the [reproduction steps](#reproduce-the-wider-comparison)
with libraries built at `61c4c15` and `7a91cad`. For the transfer counts
install Python Unicorn 2.1.4 and put WABT's wasm-objdump on PATH.
Use the same cache, libraries and output from the project timing run.

```sh
python3 spikes/wasm_transfers.py build/projects.json --cache build/wasm-projects \
    --baseline "$old" --current "$current" --output build/transfers.json
```

## Eight locals and calls on x64

The [allocator](../../docs/WASM.md#locals-across-loop-back-edges) at
`873cd91` can carry eight i32 locals around a loop and save volatile
registers across calls. These timings compare execution CPU time
against Wasmtime 36.0.0 with Cranelift speed. Compilation, instantiation,
input copies and result checks are separate. The timed runs started
after the full repository check finished.

### Full assembly

In [six rotating rounds](selfhost-wide.json) on CPU 3, the median
execution time for assembling `src/fiat-x64.fi` through `fiat.wasm` was
10.80 CPU seconds for Fiat, 10.88 for `c19ba41` and 13.59 for Wasmtime.
Fiat used 20.5% less CPU time than Wasmtime and won five rounds. The
sixth Fiat run took 14.00 seconds. All 18 outputs matched the 32,472
native bytes. Median compilation cost was 225 ms for Fiat, 151 ms for
`c19ba41` and 6.2 ms for Wasmtime.

The [assembler profile](profile-assembler-wide.json) has the same
6,804-byte entry SHA-256 as the [earlier dispatch build](profile-assembler-dispatch.json).
Four zero-offset accesses had shortened the entry by 16 bytes. The
[dispatch rules](../../lib/wasm-dispatch-x64.fi) restore the previous
checked address sequence after recognizing a byte dispatch. This
recovers the old layout. These measurements cannot isolate the effects
of moving the later indirect jumps.

### Clang workloads

The [90-sample comparison](clang-x64-wide.json) used CPU 1, 10,000
guest calls per sample and rotating engine order. Times are median CPU
nanoseconds per call. Wins count paired trials against Wasmtime.

| Workload | Fiat 21fb0b7 | Fiat 873cd91 | Wasmtime | Wins |
|---|---:|---:|---:|---:|
| string_search | 108.61 | 106.28 | 159.76 | 80/90 |
| sort | 152.78 | 147.95 | 330.81 | 89/90 |
| djb2 | 143.79 | 138.91 | 206.08 | 87/90 |
| adler32 | 249.64 | 263.69 | 302.50 | 62/90 |
| interpreter | 760.48 | 747.21 | 917.31 | 86/90 |

Fiat won 404 of 450 pairs. The geometric mean of the five ratios to
Wasmtime was 0.677. Wasmtime won all six smaller scalar exports by
median time. The [new](profile-clang-wide.json) and
[previous](profile-clang-multi.json) batch images have identical hashes
on the five workloads above. Treat differences between Fiat builds here
as measurement variation. See the [sample counts](costs-wide.json).

### Upstream C libraries

The [driver](../../spikes/wasm_projects_bench.py) downloads and checks
the source hashes for jsmn 1.1.0, LZ4 1.10.0, QOI at `ffb2d2c` and
Heatshrink 0.4.1. Clang 18 builds the unmodified sources with
[freestanding adapters](../../spikes/wasm_projects/kernel.c). The
[records](projects-x64-wide.json) include flags, URLs, digests, raw CPU
and wall times. Each trial parses 512 JSON documents or decodes 512
small compressed records or images. Node calls each kernel individually.
Each timed batch must return 512 and match all 98,304 output bytes.
JIT and linked AOT also matched these bytes in a separate check.

| Kernel | Fiat 21fb0b7 | Fiat 873cd91 | Wasmtime | Wins |
|---|---:|---:|---:|---:|
| jsmn parse | 378.14 | 402.47 | 311.08 | 9/90 |
| LZ4 decompress | 95.58 | 70.24 | 65.09 | 20/90 |
| QOI decode | 990.10 | 877.24 | 604.38 | 4/90 |
| Heatshrink decode | 3,879.74 | 3,476.86 | 2,240.22 | 3/90 |

Wasmtime won all four medians. The new code took 26.5% less CPU time
for LZ4, 11.4% less for QOI and 10.4% less for Heatshrink. It took 6.4%
more for jsmn. The small synthetic inputs emphasize initialization and
short loops. They do not measure application throughput on large files.

[Before](profile-projects-21fb0b7.json) and [after](profile-projects-wide.json)
profiles sampled six CPU seconds per batch export at 4.5 ms intervals.
The table gives samples on local-frame accesses divided by all samples
in the generated image. Other checks were active during profiling.

| Kernel | [Before](costs-projects-21fb0b7.json) | [After](costs-projects-wide.json) |
|---|---:|---:|
| jsmn | 219/1,164 | 117/1,215 |
| LZ4 | 285/977 | 74/972 |
| QOI | 398/1,282 | 233/1,237 |
| Heatshrink | 304/1,293 | 216/1,311 |

LZ4's [forward copy loop](../../lib/wasm-copy-x64.fi) keeps both
pointers and the limit in registers. QOI and Heatshrink use a checked
bulk fill. Heatshrink also tests the intersection of two low bytes.
In jsmn, samples on register and immediate moves rose from 151/1,164
to 310/1,215. Investigate transfer costs before allocating more XMM
registers. A sampled instruction may be near the actual source of a
stall.

### Reproduce the wider comparison

Build separate libraries at `21fb0b7` and `873cd91` with
`make build/libfiatwasm.so`. Set `old` and `current` to absolute
paths to those files. Use the scripts at `a2ec3c8` or later with
Clang 18, wasm-ld, Node, GNU objdump and Python wasmtime 36.0.0.
The first driver run populates the source cache. Add `--offline`
to reuse it. The four modules passed WABT 1.0.36 validation with
GC, exceptions, tail calls and memory64 disabled by default. They
declare bulk memory, mutable globals and sign extension.

```sh
python3 spikes/wasm_projects_bench.py --baseline "$old" --current "$current" \
    --cpu 1 --samples 90 --cache build/wasm-projects --output build/projects.json
for module in build/wasm-projects/*.wasm; do
    wasm-validate "$module" && wasm-objdump -x "$module"
done
python3 spikes/wasm_clang_bench.py --baseline "$old" --current "$current" \
    --cpu 1 --samples 90 --output build/clang.json
for version in old current; do
    library=$old
    if test "$version" = current; then library=$current; fi
    python3 spikes/wasm_profile.py projects --library "$library" --cpu 1 \
        --offline --seconds 6 --dump-dir build/images --output "build/$version.json"
    python3 spikes/wasm_profile_costs.py --detailed build/images "build/$version.json"
done
```

For the [full program comparison](#reproduce-the-program-measurements)
use `c19ba41` as the assembler baseline, six rounds and CPU 3.

## Multiple loop locals and checked loop rules

The [90-sample comparison](clang-x64-multi.json) on CPU 1 used
`c19ba41` as the baseline and `0c8d4d7` as the current build. Each row
gives median execution CPU nanoseconds per call. The last column counts
paired wins over Wasmtime. Each sample ran 10,000 calls in Wasm.
The driver verified the original Clang bodies and compared each output
with Node. All three engines ran in rotating order.

| Clang workload | Previous Fiat | New Fiat | Wasmtime 36 | Wins |
|---|---:|---:|---:|---:|
| string_search | 295.22 | 186.94 | 202.70 | 64/90 |
| sort | 643.36 | 216.94 | 446.32 | 86/90 |
| djb2 | 467.19 | 278.43 | 292.87 | 65/90 |
| adler32 | 487.65 | 360.28 | 383.30 | 51/90 |
| interpreter | 1,364.70 | 1,095.72 | 1,190.49 | 62/90 |

Across these five workloads the geometric mean of per-workload speedups
over the previous build was 1.68×. Fiat used 81.9% of Wasmtime's time.
The same report includes six small scalar exports. Wasmtime won all six.
These comparisons exclude compilation and host-side result checking.

### Repeat after repository checks

The [repeat](clang-x64-multi-repeat.json) used the same CPU, binaries,
inputs, rotation and sample count. The repository checks had finished.
Fiat won 435 of 450 pairs across the five workloads. The geometric mean
speedup over `c19ba41` was 1.83× and the geometric mean time relative to
Wasmtime was 69.9%. The differences between the two runs illustrate how
sensitive these short workloads are to other activity on the host.

| Clang workload | Previous Fiat (ns) | New Fiat (ns) | Wasmtime 36 (ns) | Wins |
|---|---:|---:|---:|---:|
| string_search | 180.77 | 105.04 | 149.56 | 85/90 |
| sort | 416.03 | 143.37 | 283.23 | 90/90 |
| djb2 | 285.41 | 141.49 | 205.77 | 88/90 |
| adler32 | 311.59 | 212.88 | 262.54 | 85/90 |
| interpreter | 1,055.63 | 753.12 | 895.82 | 87/90 |

### What the profiles showed

The [new rules](../../docs/WASM.md#loop-rules-on-x64) allow up to four
i32 locals to survive a back edge in registers. The rules also combine
successive arithmetic updates, eliminate redundant memory checks and
predicate eligible switch arms. The table shows samples on local frame
accesses as a fraction of samples in the generated image.

| Workload | [Before](costs-dispatch.json) | [After](costs-multi.json) |
|---|---:|---:|
| string_search | 270/1,251 (21.6%) | 79/1,216 (6.5%) |
| sort | 521/1,230 (42.4%) | 54/1,270 (4.3%) |
| djb2 | 284/1,208 (23.5%) | 88/1,246 (7.1%) |
| adler32 | 426/1,195 (35.6%) | 217/1,274 (17.0%) |
| interpreter | 443/1,268 (34.9%) | 328/1,152 (28.5%) |

In the [Clang profile](profile-clang-multi.json), the interpreter's
indirect jump share also fell from 12.4% to 3.4%. The largest speedup
came from sort, where a checked insertion loop can process a prefix
in SSE2 registers. Its batch image grew from 1,703 to 2,022 bytes.
The other four batch images shrank. The [assembler profile](profile-assembler-multi.json)
recorded 69 frame accesses and 370 indirect jumps in 4,116 samples.
Both profiles used CPU 1 and a 4.5 ms thread CPU timer. The assembler
timer missed 440 intervals. Sampling identifies regions to investigate
and does not establish how much time a single instruction saved.

An [intermediate build](clang-x64-reuse.json) at `b388b11` preserved
register ownership changes across elided transfers. It lost to Wasmtime
on djb2 and Adler32. The [profiles](costs-reuse.json) cover both
[Clang](profile-clang-reuse.json) and [assembly](profile-assembler-reuse.json).
The final rules explicitly match the reused address register and combine
pairs of signed byte updates. The [window regression](../../tests/wasm_window.fi)
checks that an elided write cannot free a partial sum under the matcher.

### Assembling the x64 compiler through Wasm

Each comparison ran six rounds on CPU 3 with rotating engine order
and a fresh instance per sample. Every run of the unchanged `fiat.wasm`
on `src/fiat-x64.fi` matched all 32,472 native output bytes. The table
gives median execution CPU seconds including device calls and source
reads. Verification, compilation and instantiation are separate.

| Run | Previous Fiat | New Fiat | Wasmtime 36 | Wins over Wasmtime |
|---|---:|---:|---:|---:|
| [First](selfhost-multi.json) | 11.38 | 12.09 | 13.90 | 5/6 |
| [Standalone repeat](selfhost-multi-repeat.json) | 11.39 | 11.81 | 14.07 | 6/6 |

The enclosing command for the first run returned a nonzero status
after writing the report. All 18 recorded times and output checks
matched the log. The standalone repeat exited successfully.

Fiat used 13.0% and 16.0% less execution time than Wasmtime, but used
6.3% and 3.7% more than `c19ba41`. The entry shrank from 6,804 to
6,788 bytes. Compilation remains expensive. In the standalone repeat
it took 222 ms for Fiat, 152 ms for the baseline and 5 ms for Wasmtime.
An [earlier comparison under load](selfhost-reuse.json) used `b388b11`,
which produced the same entry image as `0c8d4d7`.

To reproduce, follow the [program measurements](#reproduce-the-program-measurements)
using `c19ba41` for the baseline and `0c8d4d7` for the current build.
Use 90 Clang samples on CPU 1 and six assembler samples on CPU 3.
For the [profiles](#reproducing-the-profile), use CPU 1 for both
programs and run `python3 spikes/wasm_profile_costs.py build/images
build/profile-assembler.json build/profile-clang.json` on the results.

## Checked dispatch and nested registers

On x86-64, [Fiat's new rules](../../lib/wasm-dispatch-x64.fi) beat
Wasmtime in five of six rounds assembling `src/fiat-x64.fi` through
the same `fiat.wasm`. The [six rounds](selfhost-dispatch.json) rotated
the three engines on CPU 3. Each ran first twice. We checked all 32,472
output bytes against the native assembler after every run.

| Engine | Median execution CPU seconds | Median compile CPU ms | Entry bytes |
|---|---:|---:|---:|
| Fiat at `480cc2e` | 23.57 | 214 | 6,412 |
| Fiat at `52885a6` | 19.06 | 298 | 6,804 |
| Wasmtime 36 Cranelift speed | 22.16 | 7 | — |

Execution includes guest device calls and source reads. Compilation,
instantiation and output comparison are separate. Fiat used 14.0% less
execution CPU time than Wasmtime and 19.1% less than the previous build.
Times varied substantially. In the last round Wasmtime edged out Fiat
29.78 to 29.88 seconds.

A [second set of six rounds](selfhost-dispatch-repeat.json) on CPU 3 overlapped
with more repository tests. The input and output hashes were unchanged.
Fiat won all six rounds with a 32.60 second median against 38.20 for
Wasmtime and 44.71 for the baseline. That is 14.7% less execution CPU
time than Wasmtime. Median compilation took 523 ms for Fiat, 557 ms
for the baseline and 12 ms for Wasmtime. The two runs agree on the
execution advantage for this program. The change in Fiat compilation
time relative to its baseline is inconclusive.

### What changed in the generated code

Each eligible handler now fetches the next byte and dispatches directly
through the original table. The [rules](../../docs/WASM.md#fetch-and-dispatch)
also share bounds checks across adjacent operand reads. A nested function
can keep its own frequently used i32 local in r15 across branches and
calls. These choices increase the assembler entry size by 6.1%.

In the [assembler profile](profile-assembler-dispatch.json), indirect jumps
accounted for 380 of 5,398 in-image samples (7.0%), down from 14.4% in
the [previous profile](profile-assembler-3279d16.json). Frame accesses
accounted for 90 samples (1.7%). The most sampled instruction was an
indexed store at offset `0x2f1` (201 samples). Both new profiles used
CPU 1 and a 4.5 ms thread CPU timer. The assembler timer missed 433
intervals. The [instruction counts by category](costs-dispatch.json)
describe where execution was sampled. They cannot isolate the cost of
an instruction or measure branch prediction accuracy.

### Clang workloads

Median execution CPU ns per call from [90 rotated samples on CPU 1](clang-x64-dispatch.json).
Each sample ran a batch of 10,000 calls checked against Node.

| Workload | Fiat before | Fiat after | Wasmtime |
|---|---:|---:|---:|
| string_search | 640.95 | 639.46 | 422.48 |
| sort | 1,379.29 | 1,214.74 | 852.50 |
| djb2 | 1,236.15 | 1,296.88 | 782.42 |
| adler32 | 1,099.38 | 1,062.29 | 816.66 |
| interpreter | 2,276.45 | 2,228.08 | 1,879.01 |

The geometric mean of the five per-workload speedups was 1.03×.
Fiat used 1.41× Wasmtime's time. In a [60-sample repeat on CPU 3](clang-x64-dispatch-repeat.json)
the figures were 1.08× and 1.33×. The higher median for `djb2` did
not repeat. The new build won 52/90 and 41/60 paired comparisons on
that workload. Sort improved in both runs. The six scalar batch images
were byte-identical across Fiat revisions.

The [Clang profile](profile-clang-dispatch.json) still puts 521 of
1,230 sort samples and 426 of 1,195 adler32 samples on frame accesses.
A second live local across loop back edges is worth testing there.

To repeat, follow the [program measurements](#reproduce-the-program-measurements)
with `480cc2e` as the baseline and `52885a6` as the current build.
Use the sample counts and CPUs above.

## Profiling the register cache and address checks

The [first cost report](costs-8208a9a.json) and the
[second report](costs-6733c21.json) group sampled program counters by
the x64 instruction at that address. Both used the 4.5 ms thread CPU
timer described below. The first used CPU 3 and the second CPU 1.
The categories are shares of samples inside the image. They can include
stalls from earlier instructions, and the timer missed intervals on both
runs. Use them to choose regions to inspect.

| Assembler instruction | [Before](profile-assembler-8208a9a.json) | [After](profile-assembler-6733c21.json) |
|---|---:|---:|
| Local frame access | 4,618 (18.4%) | 414 (2.6%) |
| Address calculation | 4,581 (18.3%) | 4,252 (26.6%) |
| Indirect jump | 3,501 (14.0%) | 2,074 (13.0%) |
| Memory base addition | 2,101 (8.4%) | 671 (4.2%) |
| In-image samples | 25,034 | 15,986 |

After the store change, the [final assembler profile](profile-assembler-3279d16.json)
on CPU 1 recorded 14,680 samples in the image. Fetch and dispatch at
`[0x68,0x93)` accounted for 4,951 (33.7%), including 2,115 (14.4%) on
the indirect jump at `0x91`. The [cost report](costs-3279d16.json)
shows 401 samples (2.7%) on frame accesses and 316 (2.2%) adding
the memory base. The jump remains the most frequently sampled single
instruction. These samples alone cannot distinguish misprediction
from the time spent waiting on the table load.

The [Clang profiles before](profile-clang-8208a9a.json) and
[after](profile-clang-6733c21.json) still show substantial frame traffic.
The interpreter and sort spend over half their samples on frame
accesses in the second run. The guest batch harness calls the original
functions as nested callees. These revisions pin a local only in the entry function. The later
dispatch experiment also pins locals in nested functions.

To group fresh profiles, pass the image directory saved with
`--dump-dir` alongside the profiles from a single build. The tool checks
the image hash, size, sample offsets and totals before reporting counts.

```sh
python3 spikes/wasm_profile_costs.py build/images \
    build/profile-clang.json build/profile-assembler.json
```

### Changes to the generated assembler

| Revision | Standalone entry bytes | Change |
|---|---:|---|
| `8208a9a` | 8,860 | Previous peepholes and register cache |
| `3b99af1` | 7,967 | Pin a frequently used entry local in r15 and address from it |
| `2f8df06` | 7,967 | Direct branches and forwarding, byte-identical assembler entry |
| `6733c21` | 6,757 | Fold 54 scaled loads into first-page accesses |
| `3279d16` | 6,412 | Preserve the address bound across 23 store value computations |

The [final comparison](selfhost-3279d16.json) on CPU 3 ran three
rotated rounds. The table reports execution thread CPU seconds with
compilation and instantiation outside the timer. Every output matched
the native 32,472-byte assembler.

| Engine | Round 1 | Round 2 | Round 3 | Median |
|---|---:|---:|---:|---:|
| Fiat `8208a9a` | 78.80 | 86.67 | 86.83 | 86.67 |
| Fiat `3279d16` | 45.41 | 57.12 | 51.23 | 51.23 |
| Wasmtime | 38.92 | 41.62 | 42.26 | 41.62 |

Across the three rounds, Fiat improved by 1.74×, 1.52× and 1.69×.
The ratio of medians was **1.69×** and the final build took **1.23×**
Wasmtime's time. Wasmtime won each round. These measurements support a
gain for the combined changes. The comparisons below ran separately,
so the difference between their medians cannot isolate the store rule.

The [pinning comparison](selfhost-pin.json) ran three rotated rounds
against `8208a9a` on CPU 3. In each round the pinned build finished
faster. Baseline/current CPU ratios were 1.07×, 2.26× and 1.17×. The
large variation makes a ratio of independent medians misleading here.

The [first-page load comparison](selfhost-6733c21.json) used the same
baseline and three rotated rounds. Median guest CPU seconds were
76.48 for `8208a9a`, 55.48 for `6733c21` and 45.50 for Wasmtime.
All nine runs produced the same binary. The three paired speedups
were 1.85×, 1.38× and 1.47×. Both experiments include the host device
and exclude compilation and instantiation.

### Direct branches and forwarding

The [45-sample Clang comparison](clang-x64-branches.json) on CPU 2
compares `8208a9a` with `2f8df06`. The later first-page rules produced
identical standalone bytes for all five exports. Every batch result
matched Node. All five batch images shrank. Across the five workloads
the geometric mean of median paired speedups was 1.04×, while the
geometric mean of ratios of medians was 0.99×. This run does not
establish a throughput win. Fiat used 1.46× Wasmtime's time using ratios
of medians.

The [90-sample repeat](clang-x64-3279d16.json) used the same CPU and
baseline against `3279d16`. Every batch entry had the same size as in
the 45-sample run. The following values are median thread CPU ns/call.

| Export | `8208a9a` | `3279d16` | Wasmtime |
|---|---:|---:|---:|
| string_search | 772.38 | 765.23 | 541.78 |
| sort | 1,733.79 | 1,601.15 | 1,020.56 |
| djb2 | 1,293.40 | 1,252.03 | 774.59 |
| adler32 | 1,269.82 | 1,199.73 | 844.43 |
| interpreter | 3,340.54 | 3,183.94 | 2,608.00 |

The geometric mean of speedups was 1.05× using ratios of medians and
1.06× using median paired ratios. Fiat took 1.44× Wasmtime's time
using ratios of medians. The new medians improved for all five. The
two runs together suggest a modest effect with substantial noise.
The six short scalar functions in the raw files remained slower than
Wasmtime and three regressed relative to Fiat's baseline in the repeat.

## Profile-guided rule experiments

[Assembler samples](profile-assembler-v3.json) place 5,772 of 14,024
in-image samples (41.2%) in bytecode fetch and dispatch at offsets
`[0x61,0x9f)` of `7186acf`. Of these, 4,375 fall in the dispatch itself
at `[0x7a,0x9f)`. The new code uses the original zero-extended selector
and adds a memory operand indexed by that selector to the table base.
The dispatch shrank from 37 to 24 bytes, including its bounds check.

[Clang samples](profile-clang-v3.json) locate 830 of 1,156 sort samples
in the 256 bytes starting at offset 1,280 of `batch_sort`. The loop
materialized an unsigned comparison as a Boolean before testing it again.
It also used 64-bit constants to decrement 32-bit locals. The
[peepholes](../../lib/wasm-peephole-x64.fi) fold these adjacent operations.

The [initial comparison](clang-x64-cc32ca0.json) on CPU 3 used 21 samples
and the same source (`cc32ca0`) with the peepholes disabled and enabled.
Sort improved, but djb2 took 8% longer. In `batch_djb2`, 572 of 1,195
samples were in the region starting at offset 1,280. That loop spilled
two operands to sign-extend a byte. Keeping them in registers removed
eight operand-stack references from the standalone function.

The [isolated test](clang-x64-extend8.json) compares `cc32ca0` and
`8208a9a` on CPU 0 with 63 samples. The signed-byte change reduced
median djb2 time from 1,397 to 1,070 ns/call. Wasmtime took 605 ns.
The other four standalone workload bodies were byte-identical and their
batch medians varied by 1–5%. The assembler entry was also unchanged.

The [combined comparison](clang-x64-8208a9a.json) on CPU 0 used 33
samples. It compares `cc32ca0` with the peepholes disabled against
`8208a9a` with all changes enabled. Median thread CPU ns/call follow.

| Export | Rules off | Rules and signed byte | Wasmtime |
|---|---:|---:|---:|
| string_search | 801.77 | 895.75 | 564.47 |
| sort | 2,212.10 | 2,031.99 | 1,469.28 |
| djb2 | 1,572.40 | 1,126.10 | 803.17 |
| adler32 | 1,474.28 | 1,436.17 | 891.18 |
| interpreter | 4,074.52 | 3,819.75 | 3,158.51 |

The geometric mean of the five speedups was **1.08×**. Fiat took
**1.43×** Wasmtime's time in this run. String search changed direction
between runs. The host was busy and the raw files show large deviations.
Do not multiply these results by ratios from other runs.

### Wasm assembler with peepholes disabled and enabled

The [three rotated rounds](selfhost-cc32ca0.json) on CPU 3 used
`cc32ca0` with the peepholes off and on. The signed-byte rule added
later produces the same `_start` bytes for this module. The optimized
image shrank from 9,216 to 8,860 bytes. Every run produced the same
32,472 bytes as the native assembler.

| Execution CPU seconds | Round 1 | Round 2 | Round 3 | Median |
|---|---:|---:|---:|---:|
| Peepholes off | 106.36 | 144.44 | 101.77 | 106.36 |
| Peepholes on | 91.91 | 101.29 | 92.86 | 92.86 |
| Wasmtime | 52.08 | 60.12 | 60.52 | 60.12 |

The peepholes reduced median CPU time by 12.7%. Fiat still took 1.54×
Wasmtime's time. The sample is small and the host ran other checks.
All three engines took substantially longer than in the earlier
register-allocation experiment below.

### Reproducing the profile

Use the dependencies below and GNU objdump. Select the `7186acf`
library for the original profiles. To build the comparison libraries,
use the archive example below with `cc32ca0` and `8208a9a`. For the
disabled build pass `CC="cc -DFW_NO_WASM_PEEPHOLES"` to make in a fresh
`cc32ca0` tree. Use the timed drivers below with the corresponding CPU
and sample counts.

```sh
python3 spikes/wasm_profile.py clang --library "$library" --cpu 3 \
    --dump-dir build/images --output build/profile-clang.json
python3 spikes/wasm_profile.py assembler --library "$library" --cpu 3 \
    --dump-dir build/images --output build/profile-assembler.json
```

A separate Linux x86-64 process samples the executing thread every
4.5 ms of CPU time. Each histogram uses byte offsets from a single
hashed image. Start disassembly at a sampled instruction boundary to
avoid interpreting inline data as code. Timer overruns, sampling bias
and instruction skid limit attribution to individual instructions.
Use uninstrumented timings to judge speed.

## Clang workloads and the Wasm assembler

[The Clang measurements](clang-x64-7186acf.json) compare `1d236b0` with
`7186acf` and Wasmtime 36.0.0 (Cranelift speed). Keeping integer operands
in registers within basic blocks improved the geometric mean across
the first five rows by **2.68×**. The new build still took **1.84×**
Wasmtime's time on those workloads. The largest remaining relative gaps
were on short functions, where the call and loop overhead weigh heavily.

The table gives median thread CPU ns per call over 21 timed batches
on CPU 2. Ratios divide the medians. The raw file also reports medians
of the paired ratios, median absolute deviations and wall times.

| Clang export | Previous Fiat | New Fiat | Wasmtime | Previous / new | New / Wasmtime |
|---|---:|---:|---:|---:|---:|
| `string_search` | 2,726.83 | 942.73 | 483.87 | 2.89× | 1.95× |
| `sort` | 5,974.85 | 2,076.46 | 1,220.29 | 2.88× | 1.70× |
| `djb2` | 4,634.24 | 1,829.05 | 616.71 | 2.53× | 2.97× |
| `adler32` | 4,772.81 | 1,194.02 | 737.87 | 4.00× | 1.62× |
| `interpreter` | 5,945.85 | 3,642.36 | 2,742.45 | 1.63× | 1.33× |
| `mul_add64` | 44.34 | 22.00 | 2.93 | 2.02× | 7.51× |
| `gcd` | 513.73 | 378.67 | 271.04 | 1.36× | 1.40× |
| `sum` | 52.46 | 19.73 | 7.13 | 2.66× | 2.77× |
| `popcnt` | 36.14 | 27.99 | 2.41 | 1.29× | 11.60× |
| `quotient` | 68.98 | 38.64 | 5.50 | 1.79× | 7.02× |
| `minimum64` | 70.31 | 45.10 | 5.43 | 1.56× | 8.31× |

Clang 18.1.8 compiled the C sources for wasm32 at `-O2`. A second
translation unit loops over 10,000 seeded inputs. The driver checks that
the original Wasm function bodies are byte-identical after linking the
wrapper. The six scalar functions repeat the batch 16 times. Each engine
runs three warmups before timing. The first engine rotates after each
sample. Every batch checks all output words against Node 24.22.3.
Timing includes one call from the host and the guest loop, calls and
buffer accesses. Compilation, instantiation, input setup and verification
are outside the timer. There was concurrent work elsewhere on the host.

The assembler's standalone `_start` entry shrank from 27,417 to 9,216
bytes. Its 46-way dispatch now uses a checked jump table. The original
five standalone Clang entries shrank from 2,831 to 993 bytes for string
search, 6,144 to 1,770 for sort, 3,149 to 1,215 for djb2, 4,804 to
1,504 for Adler-32 and 3,052 to 1,101 for the interpreter. The benchmark
JSON reports sizes for the batch entries including callees.

### Assembling the x64 compiler with fiat.wasm

The [sequential comparison](selfhost-paired.json) ran the same
`build/fiat.wasm` under each JIT on logical CPU 3. Each run read
`src/fiat-x64.fi` through the same Python device implementation. All
nine outputs matched the native assembler's 32,472 bytes. The order
rotated over three rounds. The execution timer includes guest startup,
device callbacks and source reads. It excludes compilation, instantiation,
verification and teardown.

| Engine | Execution CPU seconds by round | Median CPU s | Median wall s | Median compile CPU s |
|---|---|---:|---:|---:|
| Previous Fiat | 144.20, 101.24, 145.81 | 144.20 | 147.56 | 0.977 |
| New Fiat | 41.25, 40.60, 79.54 | 41.25 | 42.42 | 0.420 |
| Wasmtime | 24.43, 25.33, 23.79 | 24.43 | 24.82 | 0.007 |

The ratio of median execution times was **3.50×** in favor of the new
Fiat compiler. It still used **1.69×** Wasmtime's CPU time. Each round
had the same ranking, but the third optimized run took nearly twice
as long as the first. The magnitude of the speedup is less certain
than the ordering. Earlier overlapping pilot runs for [previous Fiat](selfhost-baseline.json),
[new Fiat](selfhost-optimized.json) and [Wasmtime](selfhost-wasmtime.json)
are included separately. They do not contribute to this table.

### Reproduce the program measurements

Use Linux x86-64, Clang and wasm-ld 18, Node and Python package
`wasmtime==36.0.0`. Choose an available logical CPU if 2 or 3 is unavailable.

```sh
base=$(mktemp -d)
git archive 1d236b0 Makefile tools src include lib seed | tar -x -C "$base"
make -C "$base" build/libfiatwasm.so
make build/libfiatwasm.so build/fiat.wasm build/fiat-x64
python3 spikes/wasm_clang_bench.py --baseline "$base/build/libfiatwasm.so" \
    --cpu 2 --samples 21 --output build/clang-bench.json
taskset -c 3 python3 spikes/wasm_selfhost_bench.py \
    --baseline "$base/build/libfiatwasm.so" --library build/libfiatwasm.so \
    --revision "$(git rev-parse HEAD)" --samples 3 --output build/selfhost-bench.json
```

## Register-resident loops

[The three-way run](x64-register-loops.json) compares the previous
compiler (`2a5f417`), the register rules (`000dde2`) and Wasmtime 36.0.0.
Each workload had 30 samples of five million iterations per engine on
logical CPU 4. Each sample rotated the execution order and checked every
result. The table gives medians except for the sample standard deviation.
Times are thread CPU times in this table. The JSON also records all wall
times and cold-start measurements.

| Workload | Runtime | Compile ms | Warm ns/iteration | Warm SD ns | Function bytes |
|---|---|---:|---:|---:|---:|
| Sum | Previous Fiat | 72.59 | 5.819 | 3.679 | 416 |
| Sum | Register Fiat | 53.33 | 1.634 | 0.859 | 105 |
| Sum | Wasmtime | 1.33 | 0.859 | 0.304 | 35 |
| Memory | Previous Fiat | 100.34 | 14.503 | 5.395 | 856 |
| Memory | Register Fiat | 56.67 | 4.298 | 2.554 | 264 |
| Memory | Wasmtime | 2.75 | 5.809 | 2.399 | 85 |

Keeping seven or fewer i32 values in registers cut median iteration time
by a factor of 3.56 for sum and 3.37 for memory. Wasmtime won 25 of
30 paired sum samples. Fiat won 23 of 30 memory samples. Dispersion was
high and other tests were running on this machine. These numbers describe
two small loops. Functions with calls, more live slots or unsupported
operations still use the ordinary stack rules. Fiat sizes include the
slot adapter. Wasmtime sizes exclude 177 bytes of trampolines per module.

To reproduce the three-way run, build the baseline in a separate
directory and pass its shared library to the current benchmark.

```sh
base=$(mktemp -d)
git archive 2a5f417 Makefile tools src include lib seed | tar -x -C "$base"
make -C "$base" build/libfiatwasm.so
make build/libfiatwasm.so
taskset -c 4 python3 spikes/wasm_runtime_bench.py --iterations 5000000 --samples 30 \
    --baseline "$base/build/libfiatwasm.so" --output build/register-loops.json
```

## Two JITs

[First runtime run](x64-runtime.json) at revision `05c088b`.

Both runtimes compiled the same validated Wasm bytes for each workload.
Each sample used a fresh module and instance. A checked call ran a million
iterations of a sum or a sum through a 16,384-word ring. The order
alternated over 16 paired samples. Cold time includes compilation,
instantiation and the first call. Warm time follows one more untimed call.
The engine and shared library were already loaded.

| Loop | Engine | Compile ms | Instantiate µs | First call ms | Cold ms | Warm ns/iteration | Warm million iterations/s |
|---|---|---:|---:|---:|---:|---:|---:|
| Sum | Fiat | 110.15 | 30.6 | 10.79 | 121.10 | 11.35 | 88.1 |
| Sum | Wasmtime | 2.56 | 178.3 | 2.01 | 4.95 | 0.78 | 1,286.5 |
| Memory | Fiat | 174.07 | 42.4 | 30.46 | 209.33 | 29.85 | 33.5 |
| Memory | Wasmtime | 3.58 | 239.9 | 7.84 | 11.91 | 6.80 | 147.0 |

Each column reports its own wall-time median. The raw report also gives
thread CPU time, means, sample variances and standard deviations. For
example, warm sum standard deviations were 2.66 ns for Fiat and 1.07 ns
for Wasmtime. Wasmtime compiled and ran both loops faster. Its
instantiation measurement includes creating the Store and looking up the
export. Fiat compiles one named export and times instance creation alone.

Fiat emitted 408 and 848 bytes including the entry adapter. Wasmtime's
function symbols occupy 35 and 85 bytes respectively, with 177 bytes of
trampolines in each artifact. Serialized module size also includes
metadata and padding. These sizes measure different packaging choices.

## Native JIT revision

[Revision e2fc840](x64-runtime-e2fc840.json) used the same workloads,
configuration and sample count on logical CPU 2. The full repository
and Wasm checks were sharing the machine. These medians include both
wall time and thread CPU time for the warm loop. Compare engines
within this run. CPU contention differed between runs.

| Workload | Runtime | Compile ms | Instance µs | First call ms | Cold total ms | Warm wall ns/iteration | Warm CPU ns/iteration | Wall M iterations/s |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Sum | Fiat | 394.81 | 37.0 | 25.95 | 418.59 | 24.99 | 12.52 | 40.0 |
| Sum | Wasmtime | 7.25 | 213.9 | 0.88 | 10.95 | 2.47 | 1.45 | 404.5 |
| Memory | Fiat | 219.06 | 55.1 | 49.65 | 254.61 | 53.28 | 32.12 | 18.8 |
| Memory | Wasmtime | 3.95 | 397.7 | 8.65 | 14.89 | 7.82 | 6.08 | 128.0 |

Fiat emitted 416 and 856 bytes. Wasmtime's function and trampoline sizes
were unchanged. Compilation dominated Fiat's cold time. Median thread
CPU times for compilation were 158.65 and 161.27 ms for Fiat versus 3.26
and 3.53 ms for Wasmtime. Fiat still spent more CPU time per iteration
after amortizing compilation across calls.

## Direct x64 experiment

[Raw samples and synthesized expressions](x64-direct.txt) from `5691f38`
compare the same slot ABI on 10,081 Node-checked input pairs per function.
Each sample made 2,580,736 native calls. Times below are medians of 15
thread CPU measurements. The direct sizes include a 29-byte adapter.

| Function | Lira bytes | Direct bytes | Lira ns/call | Direct ns/call |
|---|---:|---:|---:|---:|
| mul_add64 | 151 | 41 | 13.02 | 8.59 |
| mix | 212 | 55 | 15.59 | 7.90 |

A [repeat with the e2fc840 engine](x64-direct-e2fc840.txt) kept the
same sizes. Median Lira and direct times were 11.73 and 7.82 ns for
mul_add64, then 17.62 and 8.53 ns for mix. Both direct functions were
smaller and faster in both runs. Neither exercises memory,
traps or control flow. Keep this selector separate until the proofs and
measurements cover those cases and account for synthesis cost.

## Reproduce

From the repository root, install Python package `wasmtime==36.0.0` and
use an available CPU in place of 2 if necessary.

```sh
make build/libfiatwasm.so build/fiat build/fiat0 build/fiatm
taskset -c 2 python3 spikes/wasm_runtime_bench.py --output build/runtime.json
python3 spikes/wasm_direct_proof.py
taskset -c 2 python3 spikes/wasm_direct_check.py --bench
```
