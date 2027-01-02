"""Translation validation for the direct x64 spike. Requires Z3 and build/fiat.

Run python3 spikes/wasm_direct_proof.py after building the direct spike's
dependencies. For each fixture check the final bytes for all argument pairs.
The source reference shares binary validation and decoding with the spike,
but uses neither its stack forwarding nor its arithmetic meanings.

Assume valid, disjoint code, two aligned argument slots and a SysV stack
with two writable words below the return address. Trust Fiat's x64 decoder
and instruction meanings as in tools/prove.py. Ignore flags, caller-saved
scratch registers and timing. This checks individual straight-line images.
"""

from pathlib import Path
import sys
import tempfile

from wasm_direct_check import (BOTH, EXAMPLES, ROOT, compile_direct, fixture,
                               instructions, library)

sys.path.insert(0, str(Path(ROOT) / 'tools'))
from prove import bv64, decode_x64, load_le, solve, store_le


# WebAssembly Core 2.0 §4.3.2. Bit-vector operations implement wraparound.
OPS = {'i64.add': 'bvadd', 'i64.sub': 'bvsub', 'i64.mul': 'bvmul',
       'i64.and': 'bvand', 'i64.or': 'bvor', 'i64.xor': 'bvxor'}
SP, SLOTS, MEMORY = 'init_r4', 'init_r7', 'init_mem'
PRESERVED = (3, 5, 12, 13, 14, 15)  # rbx, rbp, r12..r15


def reference(body):
    stack = []
    for stmt in body:
        match stmt.split():
            case ['local.get', index]:
                stack.append({'0': 'init_r7', '1': 'init_r6'}[index])
            case ['i64.const', value]:
                stack.append(bv64(int(value)))
            case [opcode] if opcode in OPS:
                right = stack.pop()
                left = stack.pop()
                stack.append(f'({OPS[opcode]} {left} {right})')
            case _:
                raise ValueError(f'unsupported reference instruction: {stmt}')
    result, = stack
    return result


def add(address, delta):
    return f'(bvadd {address} {bv64(delta)})'


def word(address):
    return load_le(MEMORY, address, 8)


def disjoint(address, slots):
    # An aligned stack word must not overlap either aligned slot.
    return (f'(and (= (bvand {address} {bv64(7)}) {bv64(0)}) '
            f'(= (bvand {slots} {bv64(7)}) {bv64(0)}) '
            f'(distinct {address} {slots} {add(slots, 8)}))')


def mismatch(code, start, expected, stack, pc, memory, guard='true'):
    state = decode_x64(code, start + len(code), start)
    if state.paths != 1 or state.trap_when is not None:
        raise ValueError('expected one nontrapping path')
    regs = {r: f'init_r{r}' for r in PRESERVED} | {4: stack} | expected
    pairs = [(state.r(r), value) for r, value in regs.items()]
    pairs.extend([(state.cond_pc, pc), (state.mem, memory)])
    terms = ' '.join(f'(distinct {a} {b})' for a, b in pairs)
    return f'(and {guard} (or {terms}))'


def adapter_queries(adapter):
    # Prove the two sides of the call independently. At selected entry the
    # stack contains the continuation PC followed by the saved slots pointer.
    pos = 0
    while pos < len(adapter):
        text, size, _ = decode_x64.statement(adapter, 0, pos)
        pos += size
        if text.startswith('call '):
            break
    else:
        raise ValueError('missing direct call')
    saved, link = add(SP, -8), add(SP, -16)
    mem = store_le(MEMORY, saved, SLOTS, 8)
    mem = store_le(mem, link, bv64(pos), 8)
    before = disjoint(saved, SLOTS)
    entry = mismatch(adapter[:pos], 0, {7: word(SLOTS), 6: word(add(SLOTS, 8))},
                     link, bv64(len(adapter)), mem, before)

    # After the selected ret, RSP points at the saved pointer. RAX contains
    # an arbitrary result. Require exactly one slot write and status zero.
    ptr, ret = word(SP), add(SP, 8)
    after = disjoint(ret, ptr)
    resume = mismatch(adapter[pos:], pos, {0: bv64(0)}, add(SP, 16), word(ret),
                      store_le(MEMORY, ptr, 'init_r0', 8), after)
    # Also ask for witnesses that the two preconditions are satisfiable.
    return [before, after, entry, resume]


def leaf_query(start, code, body):
    # Require a register-only straight line up to a single final return.
    pos = 0
    while pos < len(code):
        text, size, _ = decode_x64.statement(code, start, start + pos)
        pos += size
        if text == 'ret' and pos == len(code):
            break
        if '[' in text or text.split()[0] not in {'mov', 'imul', 'and', 'or', 'xor', 'add', 'sub'}:
            raise ValueError(f'unmodeled selected instruction: {text}')
    else:
        raise ValueError('missing final ret')
    return mismatch(code, start, {0: reference(body)}, add(SP, 8), word(SP), MEMORY)


def main():
    lib = library()
    bodies = {op: BOTH + op for op in OPS} | EXAMPLES
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        adapter = None
        queries = []
        for name, body in bodies.items():
            wasm = fixture(base, body)
            _, prefix, code = compile_direct(base, lib, wasm)
            if adapter is None:
                adapter = prefix
            if adapter != prefix:
                raise AssertionError('adapter changed across fixtures')
            stmts = instructions(lib, wasm)
            queries.append(leaf_query(len(prefix), code, stmts))
            if name == 'i64.add':
                add_body = stmts
            if name == 'i64.sub':
                sub_code = code
        # Keep the add input fixed but substitute valid subtraction bytes.
        bad = leaf_query(len(adapter), sub_code, add_body)
        answers = solve('x64', [bad, *adapter_queries(adapter), *queries])
        if answers[:5] != ['sat', 'sat', 'sat', 'unsat', 'unsat']:
            raise AssertionError(f'negative control or adapter failed: {answers[:5]}')
        print('SAT for sub bytes substituted for add. Both adapter preconditions SAT.')
        print('UNSAT for adapter entry and continuation mismatches.')
        for name, result in zip(bodies, answers[5:], strict=True):
            if result != 'unsat':
                raise AssertionError(f'{name}: {result}')
            print(f'{name}: UNSAT for selected x64 result, ABI or memory mismatch')


if __name__ == '__main__':
    main()
