# Building meaning programs in a host language

Use the host builders to construct a [standalone meaning](FUNCTIONS.md),
inspect or edit its statements, and compose functions into a module.
Each function has a name, ordered parameters, a body and a result type.
A block holds an ordered list of tagged statements. Conditions and loops
own or refer to nested blocks. An expression is a name, a 64-bit literal
or one binary operation on two atoms. Bind longer expressions to locals.

The helpers below compute `inc(x)` and return its result from `run(x)`.
The [five complete examples](../tests/meaning_api) add a loop, inspect
and change one assignment, and exercise buffer operations.

## Python

Set `PYTHONPATH=ports/python`. [Complete example](../tests/meaning_api/example.py).

```python
from fiat.meaning import Block, Expr, Function, Program

inc = Function("inc", ["x"], Block().ret(Expr("x", "+", 1)))
run = Function("run", ["x"], Block().call("y", inc, "x").ret("y"))
p = Program().add(inc).add(run)
call = p.functions[1].body.statements[0]
assert (call.kind, call.source, call.args) == ("call", "inc", ("x",))
assert p.evaluate(41) == 42
print(p.source())
```

The public nodes are dataclasses. Assign another `Expr` to a statement's
`value` to rewrite it. The callee name is captured when adding the call.

## TypeScript

Use Node with native TypeScript support. [Complete example](../tests/meaning_api/example.ts).

```ts
import { Block, Meaning, Program, bin } from './ports/ts/src/meaning.ts';

const inc = new Meaning('inc', ['x'], new Block().ret(bin('x', '+', 1n)));
const run = new Meaning('run', ['x'], new Block().call('y', inc, 'x').ret('y'));
const p = new Program().add(inc).add(run);
const stmt = p.functions[1].body.statements[0];
if (stmt.kind === 'call') console.log(stmt.callee, stmt.args);
console.log(p.evaluate(41n), p.source());
```

Use `bigint` for integer atoms. The `kind` field narrows the statement
union. TypeScript and Python builders mutate the receiver and keep
references to supplied blocks. Edits to a shared block affect all uses.

## Rust

Use the `fiat` library crate in `ports/rust`. [Complete example](../tests/meaning_api/example.rs).

```rust
use fiat::meaning::{bin, Block, Meaning, Program, Statement};

let inc = Meaning::new("inc", &["x"], Block::new().ret(bin("x", "+", 1)));
let run = Meaning::new("run", &["x"], Block::new().call("y", inc.name, &["x"]).ret("y"));
let p = Program::new().with(inc).with(run);
assert!(matches!(p.functions[1].body.statements[0], Statement::Call(_, "inc", _)));
assert_eq!(p.evaluate(&["41"]).as_deref(), Some("42"));
let text = p.source().unwrap();
```

Builders take and return ownership. Nodes borrow names and own the
statement vectors. Match on `&mut Statement` to rewrite a subtree.
Use `Meaning` struct literals for byte parameters or a byte result.

## C++20

Include `ports/cpp/include`. [Complete example](../tests/meaning_api/example.cpp).

```cpp
#include <fiat/meaning.hpp>
#include <cassert>

int main() {
    using namespace fiat::meaning;
    Meaning inc{"inc", {"x"}, Block{}.ret(bin("x", "+", 1))};
    Meaning run{"run", {"x"}, Block{}.call("y", inc.name, {"x"}).ret("y")};
    auto p = Program{}.add(inc).add(run);
    assert(p.functions[1].body.statements[0].kind == FP_M_CALL);
    assert(p.evaluate({"41"}) == "42");
    auto text = p.source();
}
```

C++ owns its names and subtrees. Methods mutate the receiver and
return a reference. A program takes its functions by value. Use
`std::move` to transfer large subtrees.

## C99

Include `ports/c/include`. [Complete example](../tests/meaning_api/example.c).

```c
#include <fiat/meaning.h>
#include <stdio.h>

int main(void) {
    fp_m_expr x = fp_m_ref("x");
    fp_m_function inc = {
        .name = "inc", .params = {{"x", 0}}, .argc = 1,
        .body = FP_M_BLOCK(fp_m_ret(fp_m_bin(x, "+", fp_m_num(1))))};
    const char *inputs[] = {"x"};
    fp_m_function run = {
        .name = "run", .params = {{"x", 0}}, .argc = 1,
        .body = FP_M_BLOCK(fp_m_call("y", inc.name, 1, inputs), fp_m_ret(fp_m_ref("y")))};
    fp_m_program p = FP_M_PROGRAM(inc, run);
    if (p.functions[1].body.items[0].kind != FP_M_CALL) return 1;
    char text[65537], result[32];
    const char *args[] = {"41"};
    if (!fp_m_source(p, text, sizeof text)) return 1;
    if (!fp_m_evaluate(p, 1, args, result, sizeof result)) return 1;
    puts(result);
    return 0;
}
```

C borrows all names and array storage. The two macros use C99 compound
literals that expire at the end of the enclosing block. For longer
lifetimes, provide arrays with the required lifetime and initialize
`fp_m_block` and `fp_m_program` with pointers and counts. The macros
make read-only copies. To edit statements use a mutable backing array,
as in the complete C example.

## Operations and validation

| Operation | C suffix after `fp_m_` | C++ and Rust | Python | TypeScript |
|---|---|---|---|---|
| Binary expression | bin | bin | Expr | bin |
| Assignment or return | assign, ret | assign, ret | assign, ret | assign, ret |
| Branch | if | if_else | if_ | ifElse |
| Loop | while | while_do | while_ | whileDo |
| Earlier helper | call | call | call | call |
| Cursor operations | load, store, advance | load, store, advance | load, store, advance | load, store, advance |
| Two-buffer operation | map | map | map | map |

The last function is the entry. A single function renders without a
module wrapper. Multiple functions form a closed scalar module in
insertion order. Declare helpers before their callers. Calls take
names of existing variables. For a buffer parameter specify the
`bytes` type. Use widths 8, 32 or 64 in bits and offsets in bytes.
Map takes a destination, a source, an operator (empty for copy) and
the optional disjoint promise.

Rendering validates the generated source with the port's parser.
Evaluation uses the existing interpreter in memory. Integers use
decimal or hex argument spelling and buffers use `0x` followed by
hex bytes. C returns zero on failure, Rust returns `None` and the
other ports raise exceptions. C source length excludes the terminating
NUL. The largest map result requires 65,539 bytes including the NUL.

The structured nodes belong to the builder. There is no shared
reverse parser from existing source to those editable nodes.
Rendering and parsing still cost time. For machine code, write the
rendered source to a file and use [fiatm synth](FUNCTIONS.md).
Instruction-level `.fi` meaning inspection uses [the simulator](SIMULATE.md).

Run `make meaning-api-check` to compare the enabled builders with each
other and the reference. This also compiles the four examples for x64,
AArch64 and RV64IM. The same check runs under `make portcheck`.
