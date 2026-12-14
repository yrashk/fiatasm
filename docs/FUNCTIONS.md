# Compiling a meaning function

Use a standalone `.meaning` file to describe a function once and compile it for
several machines. For example, [gcd.meaning](../examples/meaning/gcd.meaning)
is a complete program.

```text
meaning gcd(a: u64, b: u64) -> u64
    while b != 0
        t = a % b
        a = b
        b = t
    end
    return a
end
```

From the repository root, run

```sh
make build/fiatm
build/fiatm eval-meaning examples/meaning/gcd.meaning 1071 462
build/fiatm synth --target x64 examples/meaning/gcd.meaning --trace
build/fiatm synth --target a64 examples/meaning/gcd.meaning -o build/gcd.a64.bin
build/fiatm synth --target rv64im examples/meaning/gcd.meaning -o build/gcd.rv64.bin
make build/fiat
build/fiatm dis lib/rv64.fi build/gcd.rv64.bin
```

The last command disassembles the RISC-V bytes with the project library.
The interpreter prints `21`. The compiler writes lowercase hex on stdout or
raw bytes with `-o`. The bytes begin at function entry and contain no object
header, symbol table, relocations or external references. Use a four-byte
aligned entry on AArch64 and RISC-V. The example has the C signature
`uint64_t gcd(uint64_t, uint64_t)`. Calling conventions are System V AMD64,
AAPCS64 and the RV64 integer psABI respectively. `rv64` also means RV64IM
here. The caller must support the M extension. The trace on stderr shows
frame size, local homes, source lines, record indices, offsets in hex and
branch targets. Register numbers use the target's encoding order. Slot 32
holds a transient condition or return expression. A fused comparison and
branch share an offset.

This language belongs to `fiatm` and the [host ports](PORTS.md).
It does not change how Fiat assembles `.fi` files. Use
`fiatm synth LIB MEANING` for an instruction sequence with a register
frame and proof obligations. Function synthesis uses the native calling
convention as its frame and **makes no whole-function proof claim**.

## Language contract

Each file holds one function. Each header, statement, `else` and `end`
occupies its own line. Space, tab and carriage return separate tokens.
A semicolon starts a comment through the next LF. Empty lines are allowed.
Here brackets denote optional parts and braces denote repetition.

```text
function   = "meaning" name "(" [parameter {"," parameter}] ")" "->" "u64"
             {statement} "return" expr "end"
parameter  = name ":" "u64"
statement  = name "=" expr
           | "if" expr {statement} ["else" {statement}] "end"
           | "while" expr {statement} "end"
           | "return" expr
expr       = atom [operator atom]
atom       = name | decimal | hexadecimal
operator   = "+" | "-" | "*" | "/" | "%" | "&" | "|" | "^" | "<<" | ">>"
           | "==" | "!=" | "<" | "<=" | ">" | ">="
```

- Names match `[A-Za-z_][A-Za-z_0-9]*` and are case sensitive. Keywords
  and `u64` are reserved. Parameters must have distinct names. There is no
  implicit access to machine registers.
- Integers are decimal (including leading zeroes) or hexadecimal with the
  prefix `0x`. Values and arguments range from 0 through 18446744073709551615.
  Arithmetic wraps modulo 2^64. Division and remainder are unsigned. At
  divisor zero, the quotient is 18446744073709551615 and the remainder is
  the dividend. Both shifts take a **literal** count. Right shift fills
  with zeros. Both shifts give zero for counts at least 64.
- Comparisons use unsigned order and return 0 or 1. A condition is true for
  any nonzero value. A loop tests its condition before every iteration.
- The right side reads the old values. Assignment updates an existing
  binding or introduces a local in the current block. Each arm and each
  loop body has its own scope. A new local expires on exit. To carry a
  result out of a branch, initialize it before the branch. Reading an
  unbound name is an error even in unreachable code.
- A nested return exits the function immediately. The only top-level
  return must be the last statement, even when both arms return. Split
  larger expressions into assignments. There are no calls, pointers,
  implicit conversions, floating-point types or vector operations.

Inputs are ASCII without NUL, at most 65,536 bytes. Limits are 1,024 bytes
per line excluding LF, 32 tokens per line, 63 bytes per token, six arguments,
32 simultaneous named bindings, 32 nested blocks and 256 lowered records.
Assignments take one record. An `if`, `while` or `return` takes one plus an
extra record for a binary expression. An `else` and a loop backedge each
take one. The interpreter rejects an execution that needs more than
100,000 records. Native loops have no such bound. Compiling a function
does not run it or establish termination.

## Implementations and checks

All five host commands accept `--eval-meaning FILE [ARG ...]`. For example,

```sh
ports/python/fiat-py --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/c/fiat-c --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/cpp/fiat-cpp --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/rust/fiat-rust --eval-meaning examples/meaning/gcd.meaning 1071 462
ports/ts/fiat-ts --eval-meaning examples/meaning/gcd.meaning 1071 462
```

They print an unsigned decimal value on success and exit 1 on a rejected
program, argument list or execution. C and C++ share the reference parser
and interpreter. Rust, Python and TypeScript implement the contract
independently. Native emission lives in the C99 `fiatm` tool.

- `make synthcheck` checks both synthesis interfaces and deterministic
  hex/raw agreement. `make portcheck` includes the common language suite
  on the enabled ports. Pass the five paths above to
  `python3 tests/function_check.py` to require all ports explicitly.
- `make functioncheck` on Linux regenerates the ALU table and executes
  native bytes against Python and Clang. It needs Z3, Clang, ld.lld,
  llvm-nm and QEMU user mode for foreign targets. No solver, target
  assembler, Python or LLVM installation is needed to compile a function
  with a built `fiatm`.
- `python3 benchmarks/meaning/run.py --count 10000` measures selection from
  parsed records, parsing plus selection, aggregate Clang process time,
  code bytes and median execution time. It uses freestanding Linux
  executables, one seeded input per generated function and 1,024 inputs
  for each of five hand-written C comparisons. Timings include harness
  dispatch. QEMU times only describe those emulator runs. Clang process
  time includes startup and is not an in-process compiler comparison.
- `python3 benchmarks/meaning/ports.py` compares in-process parse and
  evaluation with complete CLI time for the same five examples. Install the five host
  toolchains first. Timing never decides a test outcome or code choice.

## Where selection comes from

`tools/function_patterns.py` asks the existing single-instruction
synthesizer to implement six binary operations against each target library.
It probes the resulting Fiat assembly for the register fields, checks the
fit over register combinations and emits `tools/fm/function_patterns.h`.
Run it into a temporary file and compare before replacing the header.
The x64 accumulator constraint is an input. The compiler uses these
patterns for addition, subtraction, multiplication, AND, OR and XOR.
ABI moves, constants, comparisons, division, shifts, stack access and jump
fixups are explicit target lowerings in `tools/fm/function.c`.

The allocator keeps stable homes across control-flow edges, uses volatile
registers and allocates a private frame for spills. When a straight-line
function exceeds its register bank, a last-use scan lets an output take a
dying input's home. The compiler reserves scratch registers so a spill,
a tied operand and an implicit division result cannot overwrite live
arguments. Branch distances fit by construction under the record limit.
