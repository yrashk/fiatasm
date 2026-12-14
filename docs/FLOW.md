# Structured control flow in Lira

`lib/flow.fi` turns conditionals, loops and switches into ordinary Lira branches. Include it once after the target library. The generated code compares register values at runtime. Fiat's plain `if`, `else` and `end` still select code at assembly time.

## Sum a range

Save this as `build/sum.fi` in the checkout. The loop visits 0 through 4 and skips 2. The program exits with status 8.

```fi
include "../lib/lira-x64.fi"
include "../lib/flow.fi"
include "../lib/std.fi"
include "../lib/elf.fi"
include "../lib/linux.fi"

main:
    begin
    set r0, 0
    for r1, 0, 5
        if.eq r1, 2
            continue
        endif
        add r0, r1
    done
    dev DEV_EXIT

image_end:
let bss_end = image_end + 0x10000
```

On x86-64 Linux, run these commands from the repository root.

```sh
make fiat0
build/fiat0 build/sum.fi build/sum
chmod +x build/sum
build/sum
echo $?
```

`for counter, first, limit` sets the counter to the constant `first`. Each iteration starts with a signed comparison. If the counter is already at or above `limit`, the loop ends. Otherwise the body runs and `done` adds one. The limit can be a constant or a register, which the loop reads on every test. Use a separate register for the limit.

## Choose a branch

The first operand is a register. The second can be a register or a constant. Omit `otherwise` when the false path has no work to do.

```fi
if.lt r0, 0
    set r1, -1
otherwise
    if.eq r0, 0
        set r1, 0
    otherwise
        set r1, 1
    endif
endif
```

| Comparison | True when |
|---|---|
| `if.eq`, `if.ne` | Equal, unequal |
| `if.lt`, `if.le` | Signed less than, less than or equal |
| `if.gt`, `if.ge` | Signed greater than, greater than or equal |
| `if.b`, `if.ae` | Unsigned below, above or equal |

## Test before or after the body

`while` skips the body if the register is zero on entry. `repeat` always runs once and stops when the register after `until` is nonzero.

```fi
set r0, 3
while r0
    sub r0, 1
done

repeat
    add r0, 1
    cset.ge r1, r0, 3
until r1
```

Here the first loop counts down to zero. The second counts back to three. In a `repeat` loop, every path to `until` must leave the test register ready to read.

A ghost register can supply a loop operand. For example, after `ghost cond = r1`, `while cond` tests the live value of `r1` on every iteration. The loop label clears `cond`, so use `r1` in the body.

## Dispatch by value

Start a switch with `case` or `default`. Fiat rejects code that emits bytes between `switch` and the first arm. Move any setup instructions before `switch`.

`switch` tries each `case` in source order. The first equal value wins. Each arm exits automatically. Put an optional `default` last. Without it, an unmatched value goes straight to `endswitch`.

```fi
set r0, 0
for r1, 0, 4
    switch r1
    case 0
        continue
    case 1
        break
    default
        add r0, 10
    endswitch
    add r0, 1
done
```

The result is 23. At 0, `continue` skips the final addition. At 1, `break` leaves only the switch, so the addition runs. At 2 and 3, both additions run.

- `break` exits the innermost loop or switch.
- `continue` skips intervening switches and resumes the innermost loop at the `while` test, the `for` increment or the `until` test.

## Inspect the branches

Run `make` and then `build/fiat --listing build/sum.fi build/sum` to inspect the expansion. The loop in the first example emits the same bytes as these branches.

```fi
set r1, 0
test:
    jge r1, 5, finish
    jne r1, 2, take
    jmp step
take:
    add r0, r1
step:
    add r1, 1
    jmp test
finish:
```

The library uses ghost memory to track open blocks during assembly. It allocates no runtime stack slots. The `for` counter is the only portable register the rules write. Generated labels clear ghost registers just like handwritten labels, so re-establish any register type facts you need at a join.

On x86-64 Linux with QEMU and Node installed, run `make flow`. It compares the two loops byte for byte, tests misplaced and unclosed blocks, and runs control flow tests on x86-64, AArch64, RISC-V 64 and WebAssembly.
