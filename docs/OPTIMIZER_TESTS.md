# Test an optimizer rule

A program set `r0` to 10, set `r1` to 3 and divided `r0` by `r1`. The plain x86-64 build returned 3. The optimized build returned 10.

The CPU did the division. The optimizer still believed that `rax` held the dividend, so it dropped the copy that put the quotient back in `r0`. [Issue #185](https://github.com/yrashk/fiatasm/issues/185) shows the missing bytes.

## Run the examples

From a checkout with the [build dependencies](../Makefile), run these commands on Linux.

```sh
make build/fiat build/fiat0
python3 spikes/opt_check.py --inline
```

Use `make optcheck` to include the Z3 proofs, rejection tests and checks for leaf functions and provenance. The full `make check` runs this target.

## Put the example beside the rule

Here is the fix in [opt-x64.fi](../lib/opt-x64.fi). Native `div` writes both `rax` and `rdx`. Forget their old values before deciding whether the next copy is redundant.

```fi
@tested "opt.test.quotient"
rule div s:reg
    next div s
    opt.gk.kill rax
    opt.gk.kill rdx
end

rule opt.test.quotient
    given
        set r0, 10
        set r1, 3
    when
        div r0, r1
    expect r0, 3
end
```

The example calls the two-operand Lira operation. Its lowering reaches the one-operand native rule. Both registers start with known values so the test can expose a stale assumption that an isolated division would miss.

The example is an ordinary named rule. A normal build never invokes it. The [test shapes](../spikes/opt-test.fi) give the markers their meaning when the harness calls the example.

| Marker | What to write |
| --- | --- |
| `given` | Set up registers and memory. Initialize every input you will read. |
| `when` | Write the instructions that must exercise the rule. Use Lira or instructions for the target ISA. |
| `expect r0, 3` | Require both builds to return this 64-bit value in the named register. |
| `observe r0` | Compare all 64 bits with the plain build. Both builds could share a bug, so use a known answer when you have one. |
| `reject` | Check a constant-operand refusal. Both builds must diagnose the operand. The optimized diagnostic must include the guard’s reason. |

Choose one ending. The harness runs each example in its own Linux executable. It provides a writable `scratch` area of five 64-bit words, initially `0x1234567887654321` followed by four zeros. To check a store, load the value back into the register you observe. For a branch, arrange for the two paths to produce distinct values. Compare offsets rather than absolute code addresses because optimization can move labels.

For many input values and more than one observed register, add a [rule property](PROPERTIES.md).

## Exercise a shape

A shape matches adjacent statements. Keep the whole sequence inside `when`. Here the second instruction reads the destination of the first, so a fused addition must use the new value twice.

```fi
rule opt.test.mov_add
    given
        set r1, 0x100000000
    when
        mov r0, r1
        add r0, r0
    expect r0, 0x200000000
end
```

Put `@tested "opt.test.mov_add"` above the shape. Both values have a zero low byte. Comparing process exit codes alone would miss the difference.

## What makes the gate fail?

The [harness](../spikes/opt_check.py) discovers `rule opt.test.NAME` definitions in each target overlay and [opt-ghost.fi](../lib/opt-ghost.fi). Use a distinct name within the target and shared files. Keep the rule header and its closing `end` at column one. Shared examples run on x86-64, AArch64 and RV64.

1. The plain source gets just the example. The optimized source loads the complete overlay. For each mode, the bootstrap and self-hosted assemblers must agree on the bytes.
2. QEMU runs both programs. The test writes the selected register to standard output as eight bytes. A wrong answer, timeout, crash or short result fails the run.
3. The harness follows the optimized trace under `when` in the final settling round. A rule hit only during setup, reporting or an earlier round gets no credit. A refusal produces a diagnostic instead of a successful trace.
4. Each rule and shape must name a passing example that reaches it. Several rules may share one example. For a helper, exercise the public operation that calls it.

A trace hit covers one path through a rule. Add proof cases for other arms, register aliases and immediate boundaries as described in [Target optimization](OPTIMIZE.md). Z3 checks the plain and optimized cases separately against the expected machine state, including stack writes left by the plain lowering.
