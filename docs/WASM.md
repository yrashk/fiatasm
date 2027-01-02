# Compiling WebAssembly with Fiat

## Compiling raw bytes in Fiat rules

The experimental [binary reader](../lib/wasm-binary.fi) takes the original
module and a UTF-8 export name. For example, this entire x86-64 driver runs
in any Fiat engine with `byteat` and file input.

```fi
include "lib/wasm-binary-x64.fi"
wb.compile file(arg(0)), arg(1)
```

The rules read section boundaries, LEBs, types, names and function bodies.
They check the operand stack and emit Lira as they go. For example,
`wb.pair` recognizes i32 arithmetic and bitwise operations on a local and
a second local or a one-byte constant. It can write directly to the next
local destination. Padded indices go through the ordinary decoder.

On x86-64, linked functions can keep a frequently referenced i32 local
in r15. The allocator counts both fused and ordinary uses. The pin lasts
across loop edges and is saved across nested calls. Relative jump tables
require at least six ranges and no stack moves on the indexed edges.
When a loop starts with a checked byte load and a dense table, the x64
rules can repeat that load at the back edge and share the table. Each
repeated load checks the current memory size.
The x64 rules also fold a scaled byte index into the address of an i64
load or store. A successful byte read proves memory contains at least one
64 KiB page. With a shift of at most three and a one- or two-byte
displacement, the last byte is at most 16383 + 255 × 8 + 7. Longer
displacements normally keep the bounds check. For a complete
[transfer between byte-indexed cells](../lib/wasm-binary-transfer-x64.fi),
the selector accepts displacements up to 63,488. The largest cell ends
at byte 63,488 + 255 × 8 + 7 = 65,535. An indirect address computed
from a cell still needs a separate check.

The [counted loop rules](../lib/wasm-binary-loops-x64.fi) recognize
byte sums, adjacent byte searches, affine updates, folds and insertion
sorts. The search needs 17 readable bytes to check 16 pairs at once.
It resumes the original loop at the first zero or matching pair, or
when fewer than 17 bytes remain. The weighted sum leaves a final
group of four bytes for scalar code to reconstruct the live locals.

For a counted loop over 32-bit words or pairs of 32- or 64-bit words,
the [x64 selector](../lib/wasm-binary-map-x64.fi) checks the complete
loop and the body of an earlier, directly called function. It recognizes
population count, triangular sums, GCD, guarded division, multiply-add
and signed minimum. A match reuses the [map rules](../lib/wasm-map-x64.fi).
The normal decoder still validates the entire module. A nonzero starting
index, insufficient stack, a range crossing the memory boundary or unsafe
vector overlap takes the original Wasm loop. The selector uses no export
names, fixed buffer addresses or benchmark sizes.

The image begins at the callable entry. Its final 24 bytes are little-endian
64-bit counts of argument slots, result slots and required frame slots.
Each slot holds eight bytes. A scalar takes one slot. A `v128` takes
two, low word first. For example, a function taking a vector and an
i32 and returning a vector has counts 3 and 2.
Use one zeroed frame per instance at a stable address. Pass its address
in Lira r0, with arguments in the first slots. A successful call returns
zero and writes results in order starting at slot zero. A nonzero status reports a trap.
The entry preserves s0 through s4 and assumes the default FP environment.
The caller must serialize calls sharing a frame. For memory32 without a
declared maximum the frame includes a 4 GiB reservation.

The rules handle multiple results, structured branches including
`br_table`, direct and indirect calls, function imports, globals and one
memory. The [data rules](../lib/wasm-binary-data.fi) support active and
passive segments. Each instance tracks which segments it has dropped.
`memory.init` reads bytes from the calling image so another export can
reuse the frame without keeping the first image mapped.

Selecting a global with `wb.compile` reads its value. To share the cell
or a memory, use `wb.export_state data, selector` on the provider.
The result occupies three slots holding the kind, address and type or
memory limit flag. Copy these slots before reusing the provider frame.
Keep the provider and any intermediate frames alive at stable addresses.
Serialize calls across instances sharing state.

Declare `wb.provide_state ordinal, namespace, field, kind` before compiling
the consumer. Kind 2 means memory and 3 means global. Declarations use
import order across all kinds. Function callbacks still use function
indices in `wb.bind`. After compiling, emit `wb.bind_state ordinal` with
the fresh consumer frame in r0 and a trusted descriptor address in r1.
Run this binding before entering the consumer. An absent or incompatible
binding returns status 21 on entry. A memory import uses the provider's
live size and maximum. Start status stays private to each instance.
The [growth test](../tests/wasm-rules/growth-link.fi) links the three
modules from the end of the Core memory growth script on all three targets.

The [table rules](../lib/wasm-binary-refs.fi) support multiple private
`funcref` and `externref` tables, including growth, copy, fill and
initialization from passive element segments. An indirect call reads
the current entry and checks its signature. Zero means null and a
function reference is its module index plus one. A table targeted by
`table.grow` reserves space up to its maximum, almost 32 GiB of virtual
address space for an unbounded table. Other tables reserve their initial
size.

`wb.instantiate file(arg(0))` emits a callable with no arguments or
results. It accepts modules with no exports or functions. Bind function
imports before the first call. Active segments initialize first. A segment
outside the initial memory or table traps at instantiation with status 14
or 16. A start function must take and return no values. Its first call
runs after the active segments, with the export arguments below its stack.
If start traps, the frame remembers that status. A retry returns it
without repeating any callbacks.

For modules with a start function, calling an export directly or using
`wb.prepare` also runs start once. The latter returns a context pointer
on success and zero on failure. Use one stable frame for the instance,
sized for the largest of its callable images. Use a fresh zeroed frame
to instantiate the module again.

The [block rules](../lib/wasm-binary-blocks.fi) accept inline result
types and signed 33-bit type indices. A loop back edge carries the
loop's parameters. Other branches carry the target's results. The
validator restores the original parameters at `else` and checks that
an omitted `else` can return them unchanged. After an unconditional
transfer, [the validator](../lib/wasm-binary-unreachable.fi) can supply
missing operands at the current frame's floor. It still checks explicit
values. For example, a `br_if` targeting an i64 result leaves an i64 on
fallthrough even when the preceding instruction was `unreachable`.

For a `br_table` with at least 32 entries, the reader checks whether the
same two single-byte label depths repeat. If they do, one unsigned bounds
check selects the default and the low bit selects the in-range target.
Both labels and the default go through normal branch validation.
The 33-entry [fixture](../tests/wasm-rules/typed.fi) produced a
1,044-byte x86-64 image, down from 1,283 bytes with the ordinary table
rule. A difference in one repeated pair kept the ordinary image intact.

Use trusted fixtures while validation is incomplete. Imported tables,
imported funcref globals and some combinations of unreachable code with vector and
reference operations still need work.

The rules-only path passed 47,996 of 48,142 pinned return and trap
checks. The other 146 cover imports (34), linking (83), elements (26)
and imported table growth (3). The new checks include 58 in
[`global`](../tests/wasm-rules/globals-x64.fi), nine in `exports`
and three in the linked memory growth test.
All 15 stack exhaustion checks returned status 15. Separately, 19 of 34
instantiation traps passed. These counts include x86-64 JIT calls and
the linked start tests. They do not imply full linked AOT coverage.

The control-flow checks include 788 assertions in `block`, `loop`, `if`,
`br`, `br_if`, `br_table`, `func`, `return` and `unreachable`. The
[name fixture](../tests/wasm-rules/name-x64.fi) takes the original
module and a file containing the exact UTF-8 export name. This keeps
embedded zero bytes intact. It checked all 482 returns in `names` and
25 returns and traps in `func_ptrs`, including the spectest bindings.

On x86-64, 7,769 return and trap checks passed across 21 Core scripts
covering memory, tables, references, bulk operations and select. This
excludes the imported instances after registration in `memory_grow` and
`table_grow`. The rules also rejected 334 invalid binaries in this set.
This is a rejection count only. For example, `ref_func.2` hit a
missing import declaration first.

The [SIMD decoder](../lib/wasm-binary-simd.fi) checks the subopcode,
lane numbers and memory alignment. Each vector has one Wasm index.
The validator tracks its two words separately so two i64s cannot
satisfy a vector argument. Only the selected operation sees the pair
as i64 slots. The x86-64 SIMD rules require SSE4.2. AArch64 and RV64
use the portable integer and floating-point lane rules.

On the pinned Core 2.0 inputs, the x86-64 JIT passed 24,281 SIMD
return checks and 54 trap checks across 57 scripts. It rejected 669
invalid SIMD binaries. These counts exclude 510 malformed text cases
and the linking script. The runner passed each original binary and
export name to the rules and checked the result slots against the
script, including lane-specific NaN expectations. The alignment and
constant tests shared a frame across exports of the same instance.

### Reproduce the rules-only checks

From the repository root, build a standalone Linux executable and try the
same input in the existing JIT. The executable checks two calls on one
frame. In the REPL, look for status zero and the bytes `ba 13` (5050).

```sh
t=tests/wasm-rules
build/fiat0 spikes/wasm.fi build/sum.wasm
build/fiat-x64 "$t/sum-x64.fi" build/sum-native build/sum.wasm sum
build/sum-native
build/fiat-repl < "$t/sum.repl"
```

For cross-engine comparisons, substitute each port executable for
`build/fiat-x64` and compare the output files with `cmp`. Use
`sum-a64.fi` or `sum-rv64.fi` for the other two targets and run those
executables under QEMU or on native hardware.

The next test links three callable images into one Linux ELF. It checks
two independent instances, writes before a trap and both growth outcomes.

```sh
build/fiat0 tests/wasm_state.fi build/state.wasm
for name in read grow update
do
    build/fiat-x64 "$t/image-x64.fi" "build/$name.img" build/state.wasm "$name"
done
build/fiat-x64 "$t/state-x64.fi" build/state-native build/read.img build/grow.img build/update.img
build/state-native
```

For direct calls, recursion and overlapping copies, run the following
pairs of fixture and export through the same entry test.

```sh
for pair in 'calls outer' 'calls count' 'recursive count' 'bulk bulk' 'multi multi' 'switch switch' 'pins pins' 'fetch fetch' 'indirect indirect' 'load load' 'indexed table' 'indexed edge' 'negative negative' 'maps xmap' 'maps xskip' 'maps xoverlap' 'maps xeffect' 'transfers yload' 'transfers ystore' 'transfers zcopy' 'transfers zadd' 'vectors vpair' 'vectors vsum' 'segments use' 'typed repeat' 'typed switch'
do
    set -- $pair
    build/fiat0 "$t/$1.fi" build/input.wasm
    build/fiat-x64 "$t/invoke-x64.fi" build/invoke build/input.wasm "$2"
    build/invoke || exit 1
done
```

The `segments` fixture drops both kinds of passive segment, checks traps
on reuse, then repeats initialization in a fresh instance. To build a
callable image for a linked Core test, set `root` to the directory
containing the pinned WABT binaries. The fixture binds all five imports
to the provider's compiled exports and reserves a second frame for them.

```sh
t=tests/wasm-rules
for i in 0 1 2 3 4
do
    build/fiat-x64 "$t/image-x64.fi" "build/ef$i" "$root/table_copy.0.wasm" "ef$i"
done
build/fiat-x64 "$t/table-link-x64.fi" build/check_t0 "$root/table_copy.1.wasm" check_t0 \
    build/ef0 build/ef1 build/ef2 build/ef3 build/ef4
```

The [start test](../tests/wasm-rules/start.fi) calls separate images of
`get` and `inc` on one frame. The two modules each return 68, 69 and 70.
The other cases check imported starts, a trap, and a callback that fails
once even when the caller retries. With `root` set as above, run the
following on x86-64. Substitute `a64` or `rv64` and run the resulting
executables under QEMU for the other targets.

```sh
set -e
t=tests/wasm-rules
for i in 3 4 5 6 7 8
do
    if [ "$i" -le 4 ]; then
        for name in get inc
        do
            build/fiat-x64 "$t/image-x64.fi" "build/$name" "$root/start.$i.wasm" "$name"
        done
    fi
    build/fiat-x64 "$t/start-x64.fi" build/start "$root/start.$i.wasm" "$i" build/get build/inc
    build/start
done
build/fiat-x64 "$t/start-x64.fi" build/start "$root/start.7.wasm" f
build/start
for name in data.27 data.28 data.29 data.30 data.31 data.33 data.35 data.36 data.37 data.39 \
            elem.22 elem.23 elem.24 elem.25 elem.26 elem.28 elem.30 elem.32
do
    build/fiat-x64 "$t/start-x64.fi" build/start "$root/$name.wasm" "$name"
    build/start
done
```

The x86-64 instantiation entry rejected the original 719 malformed
binaries and 2,146 invalid binaries. All 528 malformed UTF-8 cases
reported encoding errors. These are rejection counts. In 28 invalid
cases the first error was an unsupported or undeclared import.
The runner supplies no imports and does not reconstruct syntax lost in
WABT conversion. Malformed text is outside this check.

```sh
jq -r '.commands[] | select(.type == "assert_invalid" or
    (.type == "assert_malformed" and .module_type == "binary")) | .filename' \
    "$root"/*.json > build/invalid-modules
test "$(wc -l < build/invalid-modules)" -eq 2865 || exit 1
while read -r name
do
    if build/fiat-x64 "$t/instantiate-x64.fi" build/rejected "$root/$name" 2>build/reason
    then
        echo "Unexpected success for $name"
        exit 1
    fi
    grep -q 'assert failed:' build/reason || exit 1
done < build/invalid-modules
```

The SIMD fixture passes a vector through a call and a branch, updates a
mutable global and checks a store at the end of memory. It also tests
four invalid variants. Run it with the same caller as above.

```sh
build/fiat0 "$t/simd.fi" build/input.wasm valid
build/fiat-x64 "$t/invoke-x64.fi" build/invoke build/input.wasm vector
build/invoke || exit 1
for mode in scalar index alignment lane
do
    build/fiat0 "$t/simd.fi" build/input.wasm "$mode" || exit 1
    if build/fiat-x64 "$t/invoke-x64.fi" build/invoke build/input.wasm vector
    then
        exit 1
    fi
done
```

The `dead.fi` fixture checks validation after a branch. Assemble it with
argument `valid` and invoke export `dead` as above. With argument `invalid`,
compiling the module must fail with `Wasm operand type mismatch`. The
branch can supply a missing operand in unreachable code. It cannot change
an explicit i64 into the i32 required by `i32.xor`.

### Linking a function import

Declare each expected import by index before compiling. For example,
`tests/wasm_host.fi` imports `test.grow` with one i32 argument and result.

```fi
wb.provide 0, "test", "grow", 1, 1
wb.input 0, 0, i32
wb.output 0, 0, i32
```

The reader checks both names and every parameter and result type. In
linked code, `wb.bind 0` takes the frame, callback and opaque context in
r0, r1 and r2. Bind before first use. An unbound call traps with status
17. The callback receives the context, argument/result slots, memory base
and byte size. It returns a status in the platform return register. Zero
means success. A callback with the frame as its context can use `wb.grow`
with the frame in r0 and page delta in r1. Growth returns the previous
page count or -1 in r0. Keep the frame and callback alive across calls.

```sh
build/fiat0 tests/wasm_host.fi build/host.wasm
for name in callback run
do
    build/fiat-x64 tests/wasm-rules/host-x64.fi build/host-run build/host.wasm "$name"
    build/host-run || exit 1
done
```

The two exports exercise a re-export and a nested call. Both check that
growth persists and that a callback error unwinds cleanly. To check
rejection, assemble `host-invalid.fi` with arguments `build/host.wasm grow`
or `build/host.wasm swap`. The first has the wrong result type and the
second has the wrong field name.

### Assemble Fiat with its own Wasm image

The linked Linux x64 test takes the original `build/fiat.wasm` as input.
It supplies the external `env.dev` callback in Fiat rules, reads the
source tree and writes the assembled binary to stdout. Only use the
repository's trusted image here. Its device callback opens files supplied
by the guest. The executable needs no shared compiler library.

```sh
build/fiat-x64 tests/wasm-rules/selfhost-linux.fi build/selfhost-native build/fiat.wasm
build/selfhost-native > build/selfhost-output
cmp build/selfhost-output build/fiat-x64
```

The JIT fixture `selfhost-x64.fi` instead takes a device callback pointer
and context in the first two slots of the frame. The callback can use the
separate `grow-x64.fi` entry to request pages. Both fixtures check the
same import declaration in `tests/wasm-rules/device.fi`.

### Check upstream batches on Linux x86-64

Use the existing project fixtures. The test links each original module
directly into an ELF. It uses `wb.prepare` to initialize the frame without
invoking the export and `wb.extend 4` to reserve space for inputs and results.
Each invocation must return 512 and match all 98,304 bytes of Node output.

```sh
set -e
cache=build/wasm-projects
python3 spikes/wasm_projects_bench.py --prepare-only --cache "$cache"
for p in jsmn qoi heatshrink lz4
do
    build/fiat-x64 tests/wasm-rules/projects-x64.fi "build/$p.run" \
        "$cache/$p.wasm" "batch_$p" "$cache/$p.bin" "$cache/$p.out"
    taskset -c 1 "build/$p.run" > "build/$p.ns"
    od -An -tu8 -w8 -v "build/$p.ns" | sort -n | awk 'NR==16 {print $1/512 " ns/row"}'
done
```

The test writes 31 little-endian 64-bit thread CPU times in nanoseconds
after three warmups. Each sample covers one call including the argument
store. Copying inputs, poisoning outputs and checking results are untimed.
For comparison, run the existing project benchmark with the same cache,
`--offline --samples 31`, and a baseline library built from `792935e`.
It measures the mixed compilers and Wasmtime via their host APIs. The
standalone Fiat executable runs separately and calls its entry directly.
Small differences can reflect call overhead or machine load.

### Check the Clang workloads and scalar functions

The same Linux fixture runner accepts the original batch modules and
Node vectors from `spikes/wasm_clang_bench.py`. To retain the temporary
test files, call the benchmark's existing fixture functions from the
repository root. This step only prepares test inputs and expected results.

```sh
PYTHONPATH=spikes python3 - <<'PY'
from pathlib import Path
import wasm_clang_bench as bench

cache = Path("build/clang-inputs")
cache.mkdir(exist_ok=True)
for group, exports, repeat in [
    ("workloads", dict.fromkeys(bench.wasm_workloads.EXPORTS, (32, 1)), 1),
    ("scalar", bench.wasm_clang.EXPORTS, 16),
]:
    original, _ = bench.fixtures(cache, group, exports, repeat)
    for name, inputs, expected in bench.vectors(original, exports):
        (cache / (name + ".bin")).write_bytes(inputs)
        (cache / (name + ".out")).write_bytes(expected)
PY
```

Compile the original binaries with Fiat. This example checks the sort
workload. For the other workloads substitute `string_search`, `djb2`,
`adler32` or `interpreter`.

```sh
set -e
cache=build/clang-inputs
group=workloads
name=sort
calls=10000
build/fiat-x64 "tests/wasm-rules/$group-x64.fi" "build/$name.run" \
    "$cache/$group-batch.wasm" "batch_$name" "$cache/$name.bin" "$cache/$name.out"
taskset -c 1 "build/$name.run" > "build/$name.ns"
od -An -tu8 -w8 -v "build/$name.ns" | sort -n | awk -v n="$calls" 'NR==16 {print $1/n " ns/call"}'
```

For scalar functions use `group=scalar` and `calls=160000`. The exports
are `mul_add64`, `gcd`, `sum`, `popcnt`, `quotient` and `minimum64`.
Run the existing Clang benchmark with `--cpu 1 --samples 31` to obtain
the comparison. Verify the two batch SHA-256 values against its report.

## Earlier mixed C and Fiat implementation

The remaining sections describe the existing mixed compiler, including
its conformance and benchmark results. The rules-only library above has
no dependency on this API and never falls back to it.

Version 1 of the [C API](../tools/fm/wasm.h) accepts binary WebAssembly.
On Linux x86-64, AArch64 or RV64GC, build the shared library with

```sh
make build/libfiatwasm.so
```

The library embeds the assembler and the Fiat files used by the
selected backends. The caller supplies bytes and an export name. No temporary
files, subprocesses or working directory are required at runtime.

## What runs

The reader handles Core 2.0 binary structure. The validator checks types,
index spaces, control flow, constant expressions and memory limits.
Both report a diagnostic and byte offset on failure. Use `fw_decode` to
check structure alone or `fw_validate` for both phases.

The compiler accepts functions with up to 65,536 parameter and local
slots. Blocks and loops can take parameters and return several values.
The x64 backend handles scalar integer and floating-point operations,
branches, loops, direct and indirect calls, globals, memory, tables and
references. Numeric conversion rules use integer arithmetic for rounding
and range checks. The x64 arithmetic rules use SSE2. Rounding to integral
floats requires SSE4.1. The C invocation functions set MXCSR to 0x1f80
for floating-point arithmetic and restore it on return. Callers entering
a raw image must provide the same environment.

The x64 SIMD backend requires SSE4.2. AArch64 and RV64 run
[integer lanes](../lib/wasm-simd-int-lira.fi) and
[floating-point lanes](../lib/wasm-simd-fp-lira.fi) through scalar Lira.
The latter reserve two temporary words above the stack peak. [Lane and memory rules](../lib/wasm-simd.fi)
use Lira. [Integer](../lib/wasm-simd-int.fi) and [floating-point](../lib/wasm-simd-fp.fi)
rules use packed x64 operations. Validation treats each vector as one
value. Lowering assigns two adjacent 64-bit words to it, low word first.
The same layout applies to calls, branches and mutable globals. The
[vector test](../tests/wasm_vector.fi) exercises all four together.

Compile trusted inputs only. There is no execution
time limit or sandbox.

## Calling an export

[The C test](../tests/wasm_embed.c) compiles signed division, releases the
input bytes and calls the same function after divide-by-zero and overflow.
[The Python test](../tests/wasm_integer.py) uses ctypes to call the same ABI.

- `fw_compile` validates the whole module, then lowers one named export to
  [Wasm-on-Lira rules](../lib/wasm-on-lira.fi). The host copies the native
  bytes to writable pages and makes them read-only and executable before use.
- `fw_call` takes argument bit patterns in 64-bit slots. It allocates a
  fresh frame sized from the local count and maximum operand depth. On a
  trap it returns a status and leaves the caller's result unchanged.
- `fw_aot` produces a read-only image. `fw_image` gives its length and
  required frame size in words. Link the bytes at a function symbol with
  the native C signature `int entry(uint64_t *slots)`. Initialize all slots
  to zero, copy in the arguments with i32 values zero-extended and read
  the result from slot zero on success. The image has no external symbols.
- `fw_aot_for` selects `x64`, `a64` or `rv64` (RV64GC for floating point). The same
  [entry rules](../lib/wasm-entry.fi) preserve the native callee-saved
  registers and return status in the target C ABI's result register.
- `fw_free` releases the image after the last call. Copy any bytes needed
  for an artifact before freeing the program.

## Sharing code across instances

[The instance test](../tests/wasm_state.py) builds two instances from one
module and runs the same code against both. The JIT and default AOT functions select the host architecture at build
time. Each native build embeds a matching libfiat assembler. The JIT
flushes the instruction cache before returning executable code. The
explicit AOT target functions can emit code for any of the three hosts.

1. Pass the binary to `fw_module_new`. It validates and copies the bytes.
2. Call `fw_instance_new` for each independent set of globals, data
   segments and linear memory. Each instance reserves the declared maximum
   (4 GiB if omitted) in virtual address space. Linux supplies zero pages
   on demand. Active data must fit the initial size. Passive segments share
   immutable module bytes until the instance drops them.
3. Compile each export once with `fw_export` and call `fw_invoke` with
   an instance of its module. For linked code use `fw_export_aot`, link
   the image as an `fw_entry`, then pass that symbol and its matching
   program to `fw_linked`. Both paths retain writes made before a trap.
   Status 14 signals a memory bounds violation. Bulk operations check the
   entire range before writing. A failed grow returns 0xffffffff.
4. Use `fw_invoke_many` for multiple results or a vector. Pass the linked
   entry or NULL for JIT. Argument counts and result capacities count
   64-bit words. Scalars and references take one and vectors take two.
   Use `fw_global_read` with the same layout to read exported globals.
   The buffer stays unchanged on a trap. The single-result calls reject
   signatures needing multiple result words before executing guest code.
5. Stateful exports can call other defined functions directly. Each
   image includes the reachable callees in discovery order. The caller
   reserves 131,072 extra words for locals and operands if the export makes
   calls. Status 15 signals exhaustion of that space or the limit of 512
   nested calls. The next invocation gets a fresh budget. Each
   instance keeps its largest top-level frame until release. The runtime
   resets local variables on entry and allocates a separate frame when a
   callback reenters the same instance.
6. Serialize access to each instance. Release the programs with `fw_free`
   and instances with `fw_instance_free` before `fw_module_free`.

Tables use zero for null and opaque 64-bit words for external references.
Function references pair an instance tag with a one-based index.
Indirect calls check local candidates first. For a reference from another
instance, compile its target with `fw_function` and add it to the caller
with `fw_register`. This works for private table entries too. Keep the
provider and its code alive for every call. The dispatcher checks the
complete parameter and result types before invoking registered code.
Missing registrations trap with status 19. The code can grow with the number of candidates. Each table
has a host limit of 2²⁴ entries. The C header lists separate trap codes
for bad indices, null entries and signature mismatches.

## Deploying a linked export

On the build host, use `fw_export_aot_for` with the destination architecture.
Link the bytes returned by `fw_image` as an aligned function symbol. Bundle
the original module with the code. Record `FW_ABI_VERSION` and the target
alongside the artifact. Only load matching, trusted code.

Build `tools/fm/wasm.c` and `tools/fm/wasm_jit.c` with
`-DFW_RUNTIME_ONLY` for the destination. This omits libfiat and the
assembler rules. Check `fw_abi_version()` before use. Create a module and
instance, then use `fw_attach` to derive the signature and frame size for
an export. Pass the linked symbol to `fw_linked` or `fw_invoke_many`.
Use `fw_start_aot_for` and `fw_attach_start` for the start function.
For private table targets, use `fw_function_aot_for` and
`fw_attach_function` with the same index, then `fw_register`.
The [static C example](../tests/wasm_linked.c) runs without a compiler
on the target. `fw_attach` cannot authenticate a native symbol or verify
that it matches the module. Keep both from the same build.

## Host functions and initialization

Use `fw_instance_import` to bind tables, memory and globals from named provider
instances. Keep providers alive until all consumers are freed. Import
matching checks current memory size, the declared maximum, global value
types and mutability. Consumers share the memory length and mutable global
storage with their providers. [The resource tests](../tests/wasm_resources.py)
exercise re-export, growth and offsets taken from imported globals.
Use `fw_instance_bind` to combine these imports with callbacks and start
code. A trap during initialization leaves earlier writes to shared tables
and memory intact. If those writes can expose a function, use
`fw_instance_bind_keep` to retain its defining instance on failure.
Free every non-null instance returned by that function.

Use `fw_instance_link` for function imports. Each `fw_binding` names the
module and field, gives the exact parameter and result type bytes, and
supplies a callback and context. The callback reads argument slots and
overwrites them with results on success. Return a nonzero status to unwind.
The callback receives the memory base and current byte count. Check bounds
before accessing guest data. `fw_instance_grow` takes a page count. Growth
is visible when execution resumes. Keep callback storage alive for the
instance lifetime. The runtime limits nested entries to 32 per thread.

For modules with a start function, compile it with `fw_start`. Pass it to
`fw_instance_start` along with the bindings and, for AOT, the linked entry.
The runtime initializes data before calling start. A trap releases the
partial instance. [The start test](../tests/wasm_start.py) covers calls to
imports, re-export, growth and trapping during initialization.

Run `make wasm-selfhost` for the full [device test](../tests/wasm_selfhost.py).
It lowers the Wasm assembler's `_start` export, implements `env.dev` in
Python and checks the bytes assembled from `src/fiat-x64.fi` against the
native assembler in both execution modes.

After building the same artifacts, run
`python3 tests/wasm_selfhost_cross.py` with the cross compilers and QEMU
described below. The [C device](../tests/wasm_selfhost_cross.c) serves
a read-only snapshot of the Fiat sources and collects the result in
memory. The driver compares the entire output with `build/fiat-x64`.
Use `--arch a64` or `--arch rv64` to run a single target. Both linked
targets produced the same 32,472 bytes as the native assembler. Each
emulated run can take tens of minutes.

[The C command example](../examples/wasm/wasi.c) supplies a subset of
WASI Preview 1. It implements `args_sizes_get`, `args_get`, `fd_write` for
stdout and stderr, and `proc_exit`. There is no guest filesystem access.
Run `python3 tests/wasm_wasi.py` with Clang and wasm-ld on PATH to exercise
the import signatures, argument strings, output bounds and exit paths.

## Reproduce the checks

```sh
make wasm-integer-check
git clone --depth 1 --branch wg-2.0 https://github.com/WebAssembly/spec build/wasm-spec
python3 tests/wasm_suite.py build/wasm-spec build/wasm-suite
make wasm-core-check WASM_SUITE=build/wasm-suite WASM_JOBS=2
make wasm-sanitize WASM_SUITE=build/wasm-suite
```

Use WABT 1.0.36 for `wast2json` and `wat2wasm`. The converter checks the source revision
and a digest of all 148 command streams and their fixtures. It requires
an empty output directory. Reuse the converted directory on later runs.
The runner checks the original WABT output and restores three lost pieces
of syntax in memory before validation. WABT omits the empty data count
in two invalid modules and emits untyped select for `select (result)`.

The sanitizer target uses AddressSanitizer and UndefinedBehaviorSanitizer
to check export metadata for the original binaries and a vector regression.

The strict x64 run accounted for all 52,230 Core 2.0 assertions.

| Check | Assertions | Implementation |
|---|---:|---|
| Malformed binary | 719 | Fiat reader |
| Invalid binary | 2,146 | Fiat validator |
| Malformed text | 1,091 | External WABT parser |
| Scalar execution and linking | 23,939 | Both JIT and linked AOT |
| SIMD execution | 24,335 | Both JIT and linked AOT |

The binary check reads all 4,581 modules. The execution check runs
`i32`, `i64`, `int_literals` and `int_exprs` through the JIT and a separately
linked library, comparing bytes and checking results and trap codes.
The [stateful runner](../tests/wasm_state.py) checks scalar and SIMD results,
NaN classes in each lane, traps, call exhaustion and state changes on
separate instances. The [linking tests](../tests/wasm_linking.py) check
re-exports, nested calls and shared writes after instantiation traps.
The start script and the registered providers for `table_copy` and
`table_init` have their own adapters. The latter run a Wasm provider
in the same mode as the consumer. The [execution summary](../tests/wasm_execution.py)
counts unhandled assertions. The strict target invokes the binary check,
the [external text parser](../tests/wasm_text.py) and both execution modes.
It fails on missing coverage. WABT rejects all 1,091 malformed WAT inputs
with validation disabled. Four invalid integer NaNs produce no diagnostic.
The test checks their exit status and verifies a corrected literal in each
case. These results measure WABT. The Fiat API reads binary modules. The portable checks use Node and
run under QEMU when available.

Regenerate the decoder after editing Wasm encoding rules with
`python3 tools/gen_wasm_decode.py`. The generated table records immediates,
maximum alignment, lane limits and stack signatures. The build uses the
checked-in table. `make wasm-binary-check` detects stale output.

## Cross-target checks

Run these from Linux x86-64 with Clang, wasm-ld, ld.lld and the
`qemu-aarch64` and `qemu-riscv64` user-mode emulators on PATH.

```sh
python3 tests/wasm_cross.py build/wasm-suite
python3 tests/wasm_clang.py --cross
python3 tests/wasm_linked.py --cross
python3 tests/wasm_workloads.py
python3 tests/wasm_linked.py --cross --workloads
python3 tests/wasm_linked.py --cross --jit
python3 spikes/wasm_simd_fp_check.py --suite build/wasm-suite
python3 tests/wasm_simd_cross.py build/wasm-suite --arch a64
python3 tests/wasm_simd_cross.py build/wasm-suite --arch rv64
```

The first command links the AArch64 and RV64 images with a freestanding
C caller and replays four integer and nine floating-point scripts. The second builds six C
functions with `clang --target=wasm32 -O2`. Node supplies the results for
10,000 random inputs per export (seed 106) plus boundary cases. These
functions exercise division, a GCD loop, multiplication, shifts, popcount
and comparisons. The third builds static executables that use the C
instance API. It requires Linux cross compilers and static libc for both
targets. Override the compiler commands with `WASM_CC_A64` and
`WASM_CC_RV64` when using a custom sysroot.

The workload commands use [five memory-dependent functions](../tests/wasm_workloads.c)
compiled with Clang at `-O2`. A seeded argument reconstructs the inputs
for string search, insertion sort, djb2, Adler-32 and a small interpreter.
Each export runs on the same 10,000 seeds in Node and on all three
targets. The linked test compiles on x64 and embeds the images. The JIT
test embeds the assembler and compiles each export on the target.
Each instance handles the whole sequence of calls.

The floating-point rule test compares 52 instructions against Node and
the pinned direct-operation vectors. The SIMD script runner links a static executable with one copy of the runtime.
It replays assertions in order and compares the individual NaN masks.
Pass `--script simd_i16x8_arith` to isolate one script.

## Register allocation on x64

On x64 the compiler selects [register rules](../lib/wasm-reg32.fi)
for single-result i32 leaf loops with at most seven slots for parameters,
locals and live operands combined. Locals keep their registers across
branches. Each operand has a fixed register for its stack depth. Equality
tests feeding a branch become a single compare and conditional jump.
Memory operations still check the full effective address before access.

The whole-function selector requires empty block signatures and a
supported operation at every reachable instruction. Larger functions
can instead use [six registers](../tools/fm/wasm_cache.h) for the top
of the integer stack within a basic block. An unpinned local write updates its
frame slot. A later read can reuse a clean register by changing its
place in the free list. This saves both a load and a register move.

When those six registers fill, the allocator commits the live suffix
to the stack. It also commits live operands before calls, control-flow
joins and instructions handled by the ordinary stack rules. A branch
can consume its condition directly. The [x64 rules](../lib/wasm-cache-x64.fi)
fold constant shifts, reduce unsigned i32 remainders by constants and
check the end address of each memory access in 64 bits. For a table
of 6–256 entries, the compiler can use a bounds-checked relative jump
table when each indexed target has the current stack height and takes
no values. The default uses the usual branch rule.

The [Wasm peepholes](../lib/wasm-peephole-x64.fi) see the consumed
operand before lowering to ordinary Lira. For example, `wc.const` followed
by `wc.i32.add` can become a single add with an immediate. A comparison
followed by `wc.br_if` can branch on the flags directly. An intervening
spill prevents the match. The jump table uses the x64 encoder's indexed
addressing rule to add the displacement directly to the table base.
A cached zero-extended index can stay in its register unless that register
is needed for the base. The bounds check remains in both cases.

When the operand stack already matches the target height, a conditional
branch can jump directly to the target. Other branches still move results
and discard extra operands on the taken path. A local stored just before
a comparison can remain in its register on the fallthrough path.

### Locals across loop back edges

The [pinned local rules](../lib/wasm-pin-x64.fi) keep up to eight i32
locals in registers through all branches of a function. The compiler
counts references to the first 32 slots. A stack-based access disqualifies
that slot because its frame copy could be stale. After reading the entire
body, the compiler selects the most frequently used eligible locals.
Each incoming edge sees the same mapping.

Eligible integer loops use r15, r10, r9 and r8. A slot needs at
least four references in a leaf loop or eight if the function makes
calls. The [lowering](../tools/fm/wasm_emit.h) reserves r9 for indirect
calls. A switch after a cache flush can use rcx when r9 holds a local.
A peak of five or four live operands still excludes r9 or r8 respectively.
Folding an immediate restores the previous peak because the constant
never occupies a physical register. The remaining candidates need at least
16 references for a register in XMM9–XMM12. SSE2 MOVD transfers the low
32 bits and clears the upper bits on reads. XMM0–XMM8 remain available
to the packed loop rules. These thresholds count static references.
Other bodies can use r15 alone with 32 references at entry or eight in
a nested function.

The outer entry saves r15 if any function pins a local. A pinned caller
saves its own r15 across direct calls. Both saves include a padding word
to maintain SysV stack alignment. C callbacks preserve r15 under that ABI.
Before a call the caller writes volatile pins to its frame, before host
argument setup can overwrite them. MOVD saves and restores XMM pins
directly between the register and its frame slot. On return it reloads them before
testing the status in rax. Each recursive invocation has its own frame.
The [eight-local fixture](../tests/wasm_many.fi) checks direct calls,
indirect host calls, recursion, exhaustion, callback errors and recovery.
It stores all eight words separately and returns a checksum. The
[driver](../tests/wasm_state.py) also checks the XMM transfers in the
native code, so a fallback to stack slots cannot pass unnoticed.

The [operand cache](../tools/fm/wasm_cache.h) emits `wc.reuse` when an
inactive register becomes live again and `wc.discard` when a redundant
store consumes a stack word. Neither emits machine code. They keep a
rewrite from spanning a change in ownership unless it explicitly matches
the transition. The [window tests](../tests/wasm_window.fi) include
a redundant local write that frees a register between two partial sums.

### Removing transfers on x64

The [transfer rules](../lib/wasm-transfer-x64.fi) consume compares and
bulk copies before the compiler writes their operands to the Wasm stack.
A branch can compare directly against a pinned local or a frame word.
An eight-byte copy loads the entire source before storing. Longer
overlapping copies preserve the direction required by Wasm.

The rules below match operations in the lowered program. They use no
module names, export names or profiling data at compile time.

- [Byte classes](../lib/wasm-class-x64.fi) combine a switch and range
  checks into a 256-byte classifier. Each successful step writes the
  cursor before reading another byte because that write can change the
  input. An unfamiliar branch destination keeps the original switch.
  [Adjacent field checks](../lib/wasm-scan-x64.fi) retain short-circuit
  behavior when the second load might trap.
- [Bit and window loops](../lib/wasm-bits-x64.fi) read multiple bits
  across a refill and copy from a circular window. They keep a checked
  fallback for exceptional states and preserve overlapping copies.
- [Packed stores and tag dispatch](../lib/wasm-pixels-x64.fi) share
  a word across repeated records. A partial record near the memory limit
  uses byte stores in source order. Two tags with a common three-field
  payload can share the loads. When the fourth field is absent, the
  generated code selects the already checked tag address before loading
  and retains the previous field value.

The [byte](../tests/wasm_class.py), [bit](../tests/wasm_bits.py) and
[packed record](../tests/wasm_pixels.py) tests check JIT and linked AOT
results and memory contents, including writes visible after a trap.

### Scalar calls inside x64 loops

The [map rules](../lib/wasm-map-x64.fi) recognize a counted loop
that reads one or two adjacent values, calls a function and stores
its result. The caller and callee match independently. A ghost keyed
by function index records the operation only when the entire lowered
body matches, including parameter types, locals, branches and return.
The caller reads that fact with `last`. Unknown callees keep the
ordinary call. Export names, input data and benchmark sizes play no
part in selection.

The fast path checks call depth, frame space and both memory ranges
before committing any output. If a range wraps or crosses the end of
memory, the original checked loop preserves writes before a trap.
Scalar operations read both arguments before the store. Packed
operations require disjoint ranges and complete groups. The loop
restores the final address and induction locals before continuing.

| Recognized body | Operation inside the loop |
|---|---|
| i64 multiply and constant add | IMUL and wrapping ADD |
| Signed i64 minimum | CMP and conditional move |
| Euclidean remainder loop | Binary GCD with zero guards before BSF |
| Unsigned triangular sum | 64-bit product followed by a right shift |
| Population count | SSE2 masks and shifts over four i32 words |
| Guarded signed division | Two binary64 divisions followed by truncation, or scalar IDIV |

Every i32 converts exactly to binary64. For a nonintegral quotient
`x/y`, the distance to the nearest integer is at least `1/abs(y)`.
Rounding error is at most `2^-53 * abs(x/y)`, strictly smaller.
Integral results are exact. The rule saves MXCSR, installs round-to-nearest
with masked exceptions and clear flags, then restores MXCSR before
leaving the loop. Invalid conversion or division by zero triggers
replay from the unchanged input. No call or trap can interrupt the
packed writes. The ordinary guarded code handles both zero divisors
and signed overflow.

The [map checks](../spikes/wasm_map_check.py) vary the length, output
offset and multiply-add constant. They include overlapping arrays, a
different callee, signed limits, recovery and trap-time memory checks.
The [batch checks](../spikes/wasm_batch_check.py) use the same modules
as the timing runs and compare JIT and linked AOT outputs against Node.

### Loop rules on x64

* [Record scans](../lib/wasm-stride-x64.fi) keep the pointer and
  countdown in registers across misses. A final field can prove a
  miss by itself when the record is in bounds. A possible hit or
  boundary case returns to the original short-circuit tests.
* [Grouped streams](../lib/wasm-affine-x64.fi) compute up to four
  successive states from one seed and preserve the order of table reads
  and stores. The [folds](../lib/wasm-loop-x64.fi) process up to eight
  signed bytes with SSE2 and resume scalar reads at a terminator or
  short span. See the [boundary tests](../tests/wasm_series.py).
* [Forward word copies](../lib/wasm-copy-x64.fi) keep both cursors
  and the limit in registers. Each iteration checks the addresses
  against the byte length minus eight using signed comparisons. It
  loads one word before storing it and advances the cursors modulo
  2³². The [test](../tests/wasm_copy.fi) covers empty memory, overlap,
  partial writes on a later trap and cursor wrap in 4 GiB of memory32.
* [Bulk fills](../lib/wasm-cache-x64.fi) check the whole range before
  REP STOSB. A [byte comparison](../lib/wasm-peephole-x64.fi) turns
  `((a & b) & 255) != 0` into TEST on the low bytes and a zero-extended
  SETNE.
* [Affine updates](../lib/wasm-affine-x64.fi) compute two successive
  values of `m*x+c` from the original x. The second is
  `m*m*x+(m+1)*c` modulo 2³². Only private local writes move.
  Memory operations keep their order, including the first store on
  a later trap.
* [Byte windows](../lib/wasm-loop-x64.fi) share checks for adjacent
  reads. The last byte of memory still uses a conditional lookahead.
  Four-byte sums and signed-byte folds use wrapping scalar operations
  at the boundary.
* [Switch rules](../lib/wasm-switch-x64.fi) can replace a set of
  unpredictable branches with conditional moves. Eligible arms of a
  small table update the same pinned local, cannot trap and share the
  same exit. A bit mask selects those arms. Other selectors use the
  original checked table or its default path.
* [Backward scans](../lib/wasm-scan-x64.fi) check the entire range in
  widened arithmetic before moving a byte, word or dword sequence.
  When that proof fails, each read and conditional store keeps its
  own check so writes before a trap remain visible.
* [Insertion sweeps](../lib/wasm-insert-x64.fi) recognize a complete
  pair of loops on unsigned 16-bit keys. A checked contiguous sweep
  starting at index one can build a sorted prefix in four SSE2
  registers. Each lane computes `min(current, max(previous, key))`.
  Only the live prefix is copied back. The scalar loop handles larger
  inputs and always executes the last insertion so the final key,
  indices and last compared word are available to subsequent code.
  An inconsistent predecessor address or an unproved range selects
  the original checked scan before any memory changes.

### Fetch and dispatch

The [dispatch rules](../lib/wasm-dispatch-x64.fi) recognize a checked
unsigned byte load from the pinned address feeding a jump table. They
record its native address and table base. A handler that increments the
pinned local and branches back to exactly that address can fetch and
dispatch the next byte itself. Each eligible handler gets its own
indirect jump and shares the original relative table and default path.
The next byte address and the table index are checked independently.

After a matched dispatch, plain byte and dword accesses at offset zero
use the checked end address. This restores the earlier layout of the
assembler entry. Four shorter accesses had moved later branch sites by
up to 16 bytes. The [measurements](../benchmarks/wasm/README.md)
establish an execution time difference between builds, without isolating
the contribution of branch placement.

The branch must target a loop with the same stack height and no branch
arguments. Any code before the fetch changes the target address and
forces the ordinary branch. The [dispatch tests](../tests/wasm_dispatch.fi)
include a counter update that would be lost if this condition were omitted.

The rules also combine operand reads from the same pinned address under
one check of the furthest exclusive end. They match only sequences with
no intervening observable effects. Conditional loads stay guarded so a
skipped arm cannot trap.

A successful unsigned byte load proves the presence of a complete
64 KiB page. For a byte index scaled by 1, 2, 4 or 8, the next i64 load
fits that page if `offset + 255 * scale + 8 <= 65536`. In that case a
single indexed load suffices. The byte load retains its original check.
For i64 stores the allocator carries the maximum byte-derived address
with the cached word while the value is computed. A constant left shift
scales that maximum in 64 bits. An unrelated arithmetic operation,
a shift exceeding the first page or a cache flush discards the bound.
The rule checks the maximum plus displacement and width before
selecting the indexed store.
[Boundary tests](../tests/wasm_pin.fi) cover the exact limit, an access
one byte past it, a bad byte address and the pinned and ordinary paths.

Build with `make -B CC="cc -DFW_NO_WASM_PEEPHOLES" build/libfiatwasm.so`
to disable the peepholes for comparison. This keeps register allocation
and signed byte extension enabled. Rebuild with `-B` and the usual compiler
to restore the default. [Sampling](../spikes/wasm_profile.py) runs in a
separate process on Linux x86-64. The compiler reads no profiling data.

JIT and linked AOT use the same selection. The [regression fixture](../tests/wasm_cache.fi)
exercises spills, overwritten locals, table bounds and zero divisors.
The [Clang and assembler measurements](../benchmarks/wasm/README.md)
compare generated code on actual modules.

## Direct selection experiment

```sh
make build/libfiatwasm.so build/fiatm build/fiat build/fiat0
python3 spikes/wasm_direct_check.py --bench
python3 spikes/wasm_direct_proof.py
```

The [prototype](../spikes/wasm_direct_check.py) reads the bound effects
from `fiatm means`, forwards private stack loads and stores, and feeds
a standalone function to `fiatm synth --target x64`. It accepts two i64
parameters, a single i64 result, constants and six binary operators.
It rejects other effects. Each path runs the same 10,081 pairs per
fixture against Node. The timing loop alternates the two native entries
and reports thread CPU time. The direct byte count includes an adapter
for the same slot ABI. This experiment runs separately from the compiler.

With Z3 on PATH the [proof](../spikes/wasm_direct_proof.py) compares the
emitted x64 instructions with a bit-vector model of the decoded Wasm.
It checks six single-operation images, both composites and the adapter.
Negative controls change the operator or the adapter. Each proof assumes
the instruction models, a writable private stack and disjoint argument
storage. It applies only to the images checked.

## Runtime benchmark

Install `wasmtime==36.0.0` and make sure `readelf` is available.

```sh
make build/libfiatwasm.so
python3 spikes/wasm_runtime_bench.py --output build/wasm-runtime.json
```

This compares identical validated sum and memory workloads on x64.
The [paired runs](../benchmarks/wasm/README.md) record compilation,
instantiation, first call, warmed loop
throughput, code sizes and all paired timing samples. Each call covers
a guest loop. The engine and libraries stay loaded between samples.

## Loop experiment

With Python package `wasmtime==36.0.0` installed, run

```sh
make build/libfiatwasm.so build/fiatm
python3 spikes/wasm_sum_bench.py
```

Fiat and Wasmtime receive the same Wasm module. The benchmark rotates
call order and prints 15 warm samples of one million iterations. It checks
each result against the sum modulo 2³². The register-only Lira and
standalone meaning functions are handwritten controls. Their timings
measure the cost of that code, without an automatic Wasm translation.
