#!/usr/bin/env python3
"""Differential check of the exact decoder transitions that the prover gives Z3."""
import argparse
from collections import Counter
from itertools import chain, islice, product
from pathlib import Path
import random
import re
import subprocess
import sys

from unicorn import Uc, UcError, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import UC_ARCH_ARM64, UC_ARCH_RISCV, UC_ARCH_X86
from unicorn import UC_MODE_ARM, UC_MODE_RISCV64, UC_MODE_64
from unicorn import arm64_const, riscv_const, x86_const

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ALU, ARCH_INFO, COMPARE, LINK, LOAD, ROOT, SHIFTS, STORE, assemble, assemble_programs, inputs
from prove_sequences import TRANSLATED_REGS
from prove_stack import NESTED_LAYOUTS, assemble_nested, nested_checks

MASK = (1 << 64) - 1
CODE = 0x400000
DATA = 0x4000000
STACK = 0x4100000
SIZE = 256


def parse(tokens, token):
    if token != '(':
        return token
    form = []
    while (token := next(tokens)) != ')':
        form.append(parse(tokens, token))
    return tuple(form)


# A constant, an initial register or an `undefined` value in an emitted SMT expression.
LITERAL = re.compile(r'#x[0-9a-fA-F]+|#b[01]+|undef_\d+|init_r\d+')
EXPRESSIONS = {}


def compile_transition(state):
    """Compile the emitted SMT expressions to concrete, width-aware evaluation: a function (regs, memory) -> (regs,
    pc, memory). Each expression is compiled on its own, and expressions that differ only in their constants and
    registers share one compiled function (a decoded run is far more often new than its shape). A shape names each
    distinct constant by its digit count and first-occurrence index, as `#x16@0`, and each distinct register by its
    index, as `init_r@0`; the function reads them from k and r."""

    def evaluator(expr):
        if expr.startswith('init_r') and expr[6:].isdigit():
            index = int(expr[6:])
            return lambda regs, memory: regs[index]
        constants, registers = {}, {}

        def hole(match):
            literal = match.group(0)
            if literal.startswith('undef_'):
                return 'undef_'       # each reads as 0 (build_expression)
            if literal.startswith('init_r'):
                return f'init_r@{registers.setdefault(literal, len(registers))}'
            index = constants.setdefault(literal, len(constants))
            return f'{literal[:2]}{len(literal) - 2}@{index}'

        shape = LITERAL.sub(hole, expr)
        function = EXPRESSIONS.get(shape)
        if function is None:
            function = EXPRESSIONS[shape] = build_expression(shape)
        values = tuple(int(literal[2:], 16 if literal[1] == 'x' else 2) for literal in constants)
        indices = tuple(int(name[6:]) for name in registers)
        return lambda regs, memory: function(regs, memory, values, indices)

    regs = [evaluator(expr) for expr in state.regs.values()]
    pc, mem = evaluator(state.cond_pc), evaluator(state.mem)

    def transition(registers, memory):
        return (tuple(value(registers, memory) for value in regs), pc(registers, memory), mem(registers, memory))
    return transition


def build_expression(shape):
    """Compile one expression shape (see compile_transition) to a function (regs, memory, k, r) -> value."""
    cache = {}
    lines = ['def expression(regs, memory, k, r):']

    def term(node):
        if node in cache:
            return cache[node]
        width = None
        if isinstance(node, str):
            if node.startswith('init_r@'):
                return f'regs[r[{node[7:]}]]', 64
            if node == 'init_mem':
                return 'memory', None
            if node.startswith('undef_'):
                # A meaning's `undefined` (e.g. a guarded zero divisor): any value; a reached one would differ.
                return '0', 64
            if node in ('true', 'false'):
                return str(node == 'true'), None
            if node.startswith(('#x', '#b')):
                digits, index = node[2:].split('@')
                return f'k[{index}]', int(digits) * (4 if node[1] == 'x' else 1)
            raise ValueError(f'unknown SMT atom {node}')
        op, *args = node
        evaluated = [term(arg) for arg in args]
        refs = [ref for ref, _ in evaluated]
        a, b, c = (refs + [None] * 3)[:3]
        if isinstance(op, tuple):
            if op[1] == 'extract':
                high, low = map(int, op[2:])
                width = high - low + 1
                expr = f'({a} >> {low}) & {(1 << width) - 1}'
            elif op[1] == 'zero_extend':
                width = evaluated[0][1] + int(op[2])
                expr = a
            else:
                raise ValueError(f'unknown indexed operator {op}')
        elif op == 'concat':
            expr = refs[0]
            width = evaluated[0][1]
            for ref, bits in evaluated[1:]:
                expr = f'(({expr} << {bits}) | {ref})'
                width += bits
        elif op == 'ite':
            expr, width = f'{b} if {a} else {c}', evaluated[1][1]
        elif op == 'select':
            expr, width = f'{a}.get({b}, memory.get({b}, 0))', 8
        elif op == 'store':
            expr = f'{a} | {{{b}: {c}}}'
        elif op == 'not':
            expr = f'not {a}'
        elif op in ('and', 'or'):
            expr = f' {op} '.join(refs)
        elif op in ('=', 'distinct'):
            expr = f'{a} {"==" if op == "=" else "!="} {b}'
        elif op.startswith(('bvs', 'bvu')) and op[3:] in ('lt', 'le', 'gt', 'ge'):
            left, right = a, b
            if op.startswith('bvs'):
                left, right = (f'signed({ref}, {bits})' for ref, bits in evaluated)
            relation = {'lt': '<', 'le': '<=', 'gt': '>', 'ge': '>='}[op[3:]]
            expr = f'{left} {relation} {right}'
        else:
            width = evaluated[0][1]
            ops = {'bvadd': '+', 'bvsub': '-', 'bvmul': '*', 'bvand': '&',
                   'bvor': '|', 'bvxor': '^', 'bvshl': '<<', 'bvlshr': '>>'}
            mask = (1 << width) - 1
            if op in ops:
                right = f'min({b}, {width})' if op in ('bvshl', 'bvlshr') else b
                expr = f'({a} {ops[op]} {right}) & {mask}'
            elif op == 'bvashr':
                expr = f'(signed({a}, {width}) >> min({b}, {width})) & {mask}'
            elif op == 'bvudiv':
                expr = f'{a} // {b} if {b} else {mask}'
            elif op == 'bvurem':
                expr = f'{a} % {b} if {b} else {a}'
            elif op == 'bvneg':
                expr = f'-{a} & {mask}'
            elif op == 'bvnot':
                expr = f'~{a} & {mask}'
            else:
                raise ValueError(f'unknown SMT operator {op}')
        name = f'v{len(cache)}'
        lines.append(f'    {name} = {expr}')
        cache[node] = name, width
        return cache[node]

    def convert(expr):
        tokens = iter(re.findall(r'\(|\)|[^()\s]+', expr))
        return term(parse(tokens, next(tokens)))[0]

    lines.append(f'    return {convert(shape)}')
    namespace = {'signed': lambda v, n: v - (1 << n) if v >> (n - 1) else v}
    exec(compile('\n'.join(lines), '<decoder transition>', 'exec'), namespace)
    return namespace['expression']

def emulator(arch):
    if arch == 'x64':
        prefix, module = 'UC_X86_REG_', x86_const
        regs = 'RAX RCX RDX RBX RSP RBP RSI RDI R8 R9 R10 R11 R12 R13 R14 R15'.split()
        machine, mode, pc = UC_ARCH_X86, UC_MODE_64, 'RIP'
    elif arch == 'a64':
        prefix, module = 'UC_ARM64_REG_', arm64_const
        regs = [f'X{i}' for i in range(31)] + ['SP']
        machine, mode, pc = UC_ARCH_ARM64, UC_MODE_ARM, 'PC'
    else:
        prefix, module = 'UC_RISCV_REG_', riscv_const
        regs = [f'X{i}' for i in range(32)]
        machine, mode, pc = UC_ARCH_RISCV, UC_MODE_RISCV64, 'PC'
    return Uc(machine, mode), [
        getattr(module, prefix + reg) for reg in regs
    ], getattr(module, prefix + pc)


def register_values(arch, op, args, rng, origin):
    mapping, _, count, sp, _ = ARCH_INFO[arch]
    regs = [rng.getrandbits(64) for _ in range(count)]
    regs[sp] = STACK + SIZE // 2
    if arch == 'rv64':
        regs[0] = 0
    if arch in LINK:
        regs[LINK[arch]] = origin + 64
    if op in ('div', 'rem'):
        divisor = mapping[args[1]]
        regs[divisor] = rng.choice((1, 2, 1 << 63, regs[divisor] or 1))
    if op == 'callr':
        regs[mapping[args[0]]] = origin + 64
    if op in ('ld', 'ld4', 'ld1', 'st', 'st4', 'st1'):
        _, base, offset = args
        regs[mapping[base]] = (DATA + rng.randrange(SIZE - 8) - offset) & MASK
    if op in ('jeq', 'jne', 'jlt', 'jge', 'jle', 'jgt', 'jb', 'jae'):
        a, b, _ = args
        rhs = regs[mapping[b]] if isinstance(b, str) else b & MASK
        regs[mapping[a]] = rng.choice((rhs, (rhs - 1) & MASK, (rhs + 1) & MASK, regs[mapping[a]]))
    return regs


def random_inputs(arch, count, rng):
    registers = tuple(ARCH_INFO[arch][0])
    ops = ('set', 'lea', 'jmp', 'call', *ALU, *COMPARE, *LOAD, *STORE, *SHIFTS)

    def signed(width):
        return rng.randrange(-(1 << (width - 1)), 1 << (width - 1))

    for _ in range(count):
        op = rng.choice(ops)
        a, b = rng.choices(registers, k=2)
        imm = signed(rng.choice((8, 12, 16, 32, 48, 64)))
        target = 4 * rng.randrange(16, (1 << 18) - 4) * rng.choice((-1, 1))
        if op in COMPARE:
            yield op, (a, rng.choice((b, imm)), target)
        elif op in LOAD or op in STORE:
            width = rng.choice((8, 9, 12, 15, 32, 64))
            yield op, (a, b, signed(width))
        elif op in SHIFTS:
            yield op, (a, rng.randrange(1, 64))
        elif op in ('jmp', 'call'):
            yield op, (target,)
        elif op == 'lea':
            yield op, (a, signed(21 if arch == 'a64' else 31))
        else:
            yield op, (a, imm)


def check_register_branches(arch, fiat, cases):
    library = Path(ROOT, 'lib', 'x64.fi' if arch == 'x64' else 'x64-on-a64.fi')
    registers = {name: x64 if arch == 'x64' else a64 for name, x64, a64 in TRANSLATED_REGS}
    programs = [f'{body} proof{i} + ({offset})' for i, (body, offset, _) in enumerate(cases)]
    decode = ARCH_INFO[arch][1]
    count = 0
    emitted = assemble_programs(library, programs, fiat)
    for program, (_, _, inputs), (code, _, _) in zip(programs, cases, emitted, strict=True):
        transition = compile_transition(decode(code, CODE + len(code), CODE))
        for values in inputs:
            u, reg_ids, pc_id = emulator(arch)
            u.mem_map(CODE, 0x1000)
            u.mem_write(CODE, code)
            regs = [0] * len(reg_ids)
            for reg, value in values.items():
                regs[registers[reg]] = value
                u.reg_write(reg_ids[registers[reg]], value)
            expected_regs, target, _ = transition(regs, {})
            target_page = target & -0x1000
            if target_page != CODE:
                u.mem_map(target_page, 0x1000)
            u.emu_start(CODE, target, count=16)
            if u.reg_read(pc_id) != target or tuple(u.reg_read_batch(reg_ids)) != expected_regs:
                raise AssertionError(f'{arch} branch decoder mismatch: {program}, inputs {values}')
            count += 1
    return count


def check_compare_zero(fiat):
    """Check both paths through the generated CBZ/CBNZ far expansions."""
    statements = ('cmp rax, 0\nje', 'sub rcx, rax\njne')
    cases = [(op, offset, ({'rax': 0}, {'rax': 1}))
             for op, offset in product(statements, (-2097152, 2097152))]
    count = check_register_branches('a64', fiat, cases)
    print(f'models: a64: {count} compare-with-zero far paths cross-checked in Unicorn', flush=True)


def check_arithmetic_branches(arch, fiat):
    cases = [
        ('add eax, ebx\nje', 128, ({'rax': 0x12345678ffffffff, 'rbx': 1}, {'rax': 0x1234567800000001, 'rbx': 1})),
        ('sub r15d, r14d\njne', 2097152, ({'r15': 0xfedcba9880000000, 'r14': 0x80000000},
                                         {'r15': 0xfedcba9880000000, 'r14': 0x80000001})),
        ('neg rax\nje', 128, ({'rax': 0}, {'rax': 1 << 63})),
        ('shl rax, 1\nje', 128, ({'rax': 1 << 63}, {'rax': 1})),
        ('shr rax, 255\njne', 128, ({'rax': 1 << 63}, {'rax': 1})),
        ('sar rax, -1\nje', 128, ({'rax': 1 << 63}, {'rax': 1})),
        ('cmp rax, rbx\nshl rax, 64\njl', 128, ({'rax': 1 << 63}, {'rax': 1})),
        ('add rax, rbx\nshr rax, -128\njne', 128, ({'rax': MASK, 'rbx': 1}, {'rax': 1, 'rbx': 1})),
    ]
    if arch == 'x64':
        cases += [
            ('add eax, ebx\njb', 128, ({'rax': 0xffffffff, 'rbx': 1}, {'rax': 0x7fffffff, 'rbx': 1})),
            ('sub eax, ebx\njl', 128, ({'rax': 0x80000000, 'rbx': 1}, {'rax': 0x7fffffff, 'rbx': 1})),
            ('shl rax, 1\njb', 128, ({'rax': 1 << 63}, {'rax': 1})),
            ('shr rax, 1\njl', 128, ({'rax': 1 << 63}, {'rax': 1})),
        ]
    count = check_register_branches(arch, fiat, cases)
    print(f'models: {arch}: {count} arithmetic and shift branch paths cross-checked in Unicorn', flush=True)


def check_immediate_branches(arch, fiat):
    cases = [
        ('add r11, -128\nje', 128, ({'r11': 128}, {'r11': 129})),
        ('add r11, -2147483648\nje', 128, ({'r11': 1 << 31}, {'r11': (1 << 31) + 1})),
        ('sub rax, 1 << 40\nje', -2097152, ({'rax': 1 << 40, 'r11': 7}, {'rax': 7, 'r11': 7})),
        ('cmp r14, 128\njl', 128, ({'r14': 127}, {'r14': 128})),
        ('cmp r10, 1 << 40\njb', 2097152, ({'r10': 1 << 39, 'r11': 7}, {'r10': 1 << 40, 'r11': 7})),
    ]
    count = check_register_branches(arch, fiat, cases)
    print(f'models: {arch}: {count} immediate ALU branch paths cross-checked in Unicorn', flush=True)


def check_nested_calls(arch, fiat):
    _, _, _, sp, _ = ARCH_INFO[arch]
    for layout in NESTED_LAYOUTS:
        blocks = assemble_nested(arch, layout, fiat, CODE)
        _, state = nested_checks(arch, blocks)
        model = compile_transition(state)
        u, reg_ids, pc_id = emulator(arch)
        u.mem_map(CODE, 0x1000)
        u.mem_map(STACK, 0x1000)
        for addr, code in blocks.values():
            if code:
                u.mem_write(addr, code)
        start_sp = STACK + 0x800
        memory_start = start_sp - 64
        data = bytes(range(128))
        memory = {memory_start + i: byte for i, byte in enumerate(data)}
        u.mem_write(memory_start, data)
        regs = [0xfedcba9876543210 ^ index for index in range(len(reg_ids))]
        regs[0], regs[sp] = 7, start_sp
        expected_regs, expected_pc, expected_mem = model(regs, memory)
        for reg_id, value in zip(reg_ids, regs, strict=True):
            u.reg_write(reg_id, value)
        start, _ = blocks['entry']
        end, _ = blocks['done']
        u.emu_start(start, end, count=64)
        actual_mem = u.mem_read(memory_start, len(data))
        if (tuple(u.reg_read_batch(reg_ids)) != expected_regs or u.reg_read(pc_id) != expected_pc
                or actual_mem != bytes(expected_mem[memory_start + i] for i in range(len(data)))):
            raise AssertionError(f'{arch} nested call decoder mismatch for layout beginning at {layout[0]}')
    print(f'models: {arch}: {len(NESTED_LAYOUTS)} nested call layouts cross-checked in Unicorn', flush=True)


def check_narrow_loads(arch, fiat):
    library = Path(ROOT, 'lib', 'x64.fi' if arch == 'x64' else 'x64-on-a64.fi')
    cases = (('al', 'rax', 0), ('sil', 'r12', 4096), ('ax', 'rax', -257), ('di', 'rdi', 8192),
             ('r15d', 'r15', -(1 << 31)), ('eax', 'r15', (1 << 31) - 1))
    programs = [f'mov {dest}, [{base} + {offset}]' for dest, base, offset in cases]
    programs[-1] += '\nmov r14d, eax'
    registers = {name: x64 if arch == 'x64' else a64 for name, x64, a64 in TRANSLATED_REGS}
    decode = ARCH_INFO[arch][1]
    data = bytes(range(32))
    memory = {DATA + i: byte for i, byte in enumerate(data)}
    for (_, base, offset), (code, _, _) in zip(cases, assemble_programs(library, programs, fiat), strict=True):
        u, reg_ids, pc_id = emulator(arch)
        u.mem_map(CODE, 0x1000)
        u.mem_map(DATA, 0x1000)
        u.mem_write(CODE, code)
        u.mem_write(DATA, data)
        regs = [0xfedcba9876543210 ^ index for index in range(len(reg_ids))]
        regs[ARCH_INFO[arch][3]] = STACK
        regs[registers[base]] = (DATA + 16 - offset) & MASK
        for reg_id, value in zip(reg_ids, regs, strict=True):
            u.reg_write(reg_id, value)
        end = CODE + len(code)
        expected_regs, expected_pc, expected_mem = compile_transition(decode(code, end, CODE))(regs, memory)
        u.emu_start(CODE, end, count=32)
        if (tuple(u.reg_read_batch(reg_ids)) != expected_regs or u.reg_read(pc_id) != expected_pc
                or u.mem_read(DATA, len(data)) != bytes(expected_mem[DATA + i] for i in range(len(data)))):
            raise AssertionError(f'{arch} narrow load decoder mismatch: {code.hex()}, {base} + {offset}')
    print(f'models: {arch}: {len(cases)} narrow load sequences cross-checked in Unicorn', flush=True)


def samples(arch, count, fiat, rule=None):
    rng = random.Random(7901)
    proof_inputs = [(op, args) for op, args in inputs(arch) if rule is None or op == rule]
    if not proof_inputs:
        sys.exit(f'models: no proof inputs for {arch} {rule!r}')
    cases = chain(proof_inputs, random_inputs(arch, count, random.Random(7902)))
    u, reg_ids, pc_id = emulator(arch)
    # Space for the generated sequences and their far branch targets.
    code_size = ((count + len(proof_inputs)) * 128 + 0x600000 + 4095) & -4096
    u.mem_map(CODE - 0x200000, code_size)
    u.mem_map(DATA, 0x1000)
    u.mem_map(STACK, 0x1000)
    if arch == 'x64':
        # Untaken paths and unrelated dynamic targets are still executable
        # when Unicorn translates a block containing them.
        u.mem_write(CODE - 0x200000, bytes([0x90]) * code_size)
    bounds = [0, 0]
    stray_writes = []

    def stop_at_exit(uc, address, size, _):
        if not bounds[0] <= address < bounds[1]:
            uc.emu_stop()

    def watch_writes(_uc, _access, address, size, _value, _user):
        if not any(base <= address <= base + SIZE - size for base in (DATA, STACK)):
            stray_writes.append((address, size))

    u.hook_add(UC_HOOK_CODE, stop_at_exit)
    u.hook_add(UC_HOOK_MEM_WRITE, watch_writes)
    decode = ARCH_INFO[arch][1]
    completed = 0
    op_counts = Counter()
    encodings = set()
    while batch := list(islice(cases, 128)):
        emitted = assemble(arch, batch, fiat)
        decode.prefetch([(raw, CODE + (completed + k) * 128) for k, (raw, _, _) in enumerate(emitted)])
        for (op, args), (raw, _, _) in zip(batch, emitted):
            origin = CODE + completed * 128
            end = origin + len(raw)
            if len(raw) > 128:
                raise ValueError(f'encoding exceeds slot: {op} {args}')
            model = compile_transition(decode(raw, end, origin))
            if raw:
                u.mem_write(origin, raw)
                encodings.add(raw)
            bounds[:] = [origin, end]
            regs = register_values(arch, op, args, rng, origin)
            data, stack = rng.randbytes(SIZE), bytearray(rng.randbytes(SIZE))
            # Ensure architectural return addresses loaded from the stack
            # always point to mapped executable memory.
            pointer = (origin + 64).to_bytes(8, 'little')
            if op == 'return' or op == 'c.ret0':
                stack[SIZE // 2:SIZE // 2 + 8] = pointer
            if op == 'c.leave':
                slot = ARCH_INFO[arch][4]
                offset = SIZE // 2 + 6 * slot
                stack[offset:offset + 8] = pointer
            initial = {DATA + i: b for i, b in enumerate(data)}
            initial.update({STACK + i: b for i, b in enumerate(stack)})
            want_regs, want_pc, want_mem = model(regs, initial)
            u.mem_write(DATA, data)
            u.mem_write(STACK, bytes(stack))
            # Unicorn 2.1.0 exposes reg_write_batch as a no-op stub.
            for reg_id, value in zip(reg_ids, regs, strict=True):
                u.reg_write(reg_id, value)
            stray_writes.clear()
            if raw:
                try:
                    u.emu_start(origin, want_pc, count=32)
                except UcError as err:
                    got_pc = u.reg_read(pc_id)
                    raise AssertionError(f'{arch} {op} {args} ({raw.hex()}): '
                                         f'pc={got_pc:#x}/{want_pc:#x}: {err}') from err
                got_pc, got_regs = u.reg_read(pc_id), tuple(u.reg_read_batch(reg_ids))
            else:
                got_pc, got_regs = end, tuple(regs)
            got_data = u.mem_read(DATA, len(data))
            got_stack = u.mem_read(STACK, len(stack))
            bad_regs = {i: (hex(a), hex(b)) for i, (a, b) in enumerate(zip(got_regs, want_regs)) if a != b}
            if (bad_regs or got_pc != want_pc or stray_writes
                    or got_data != bytes(map(want_mem.__getitem__, range(DATA, DATA + len(got_data))))
                    or got_stack != bytes(map(want_mem.__getitem__, range(STACK, STACK + len(got_stack))))):
                raise AssertionError(f'{arch} {op} {args} ({raw.hex()}): '
                                     f'regs={bad_regs}, pc={got_pc:#x}/{want_pc:#x}, '
                                     f'writes outside test memory={stray_writes}, '
                                     f'input={[hex(r) for r in regs]}')
            if raw:
                op_counts[op] += 1
            completed += 1
    # begin on x86-64 is empty and contributes no emulator instructions.
    if rule is not None:
        print(f'models: {arch} {rule}: {completed} proof inputs checked, {sum(op_counts.values())} emulator runs')
        return
    print(f'models: {arch}: {sum(op_counts.values())} emulator runs, {len(encodings)} distinct byte sequences, '
          f'{len(op_counts)} instruction families', flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--arch', choices=ARCH_INFO)
    ap.add_argument('--rule', help='Check just one portable operation on its proof inputs (requires --arch)')
    ap.add_argument('--count', type=int, help='Random sequences in addition to the proof inputs')
    ap.add_argument('--fiat', default='build/fiat')
    args = ap.parse_args()
    if args.rule is not None:
        if not args.arch or args.count is not None:
            ap.error('--rule requires --arch and excludes --count')
        samples(args.arch, 0, args.fiat, args.rule)
        return
    if args.count is None:
        args.count = 100_000
    if args.count < 0:
        ap.error('--count must be nonnegative')
    if not args.arch:
        # The targets are independent: one process each, run at once, output shown in a fixed order.
        procs = [(arch, subprocess.Popen([sys.executable, __file__, '--arch', arch, '--count', str(args.count),
                                          '--fiat', args.fiat], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True)) for arch in ARCH_INFO]
        failed = []
        for arch, proc in procs:
            out = proc.communicate()[0]
            print(out, end='', flush=True)
            if proc.returncode:
                failed.append(arch)
        if failed:
            sys.exit(f'models: failed on {", ".join(failed)}')
        return
    for arch in (args.arch,):
        if arch in ('x64', 'a64'):
            check_narrow_loads(arch, args.fiat)
            check_arithmetic_branches(arch, args.fiat)
            check_immediate_branches(arch, args.fiat)
            check_nested_calls(arch, args.fiat)
        if arch == 'a64':
            check_compare_zero(args.fiat)
        samples(arch, args.count, args.fiat)


if __name__ == '__main__':
    main()
