#!/usr/bin/env python3
"""Generate one-operand mutations and require an assembler diagnostic."""
import argparse
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
import re
import subprocess
import tempfile

import property_report
from property_check import Choices, ROOT, shard


@dataclass(frozen=True)
class Case:
    isa: str
    good: str
    bad: str
    reason: str
    extension: str = ''
    simpler: tuple = ()
    expected: bytes = b""


# Unquoted, unclassed names are numeric fields in these public patterns.
# Discover them independently of the guard calls and property annotations.
TOKEN = re.compile(r'"[^"]*"|[A-Za-z_]\w*(?::\w+)?')
NATIVE = {'x64': ('x', 'sse', 'avx512'), 'a64': ('a', 'simd'),
          'rv64': ('rv', 'vec'), 'ebpf': ('bpf',)}
IMM_ERROR = 'expected an immediate or target'
VALUES = dict(t=16, o=8, off=2, bits=8, z=0, op0=3, lsb=0)


def signature(pattern):
    return TOKEN.sub(lambda m: m[0] if m[0].startswith('"') else
                     ':' + m[0].partition(':')[2], pattern)


def native(isa, choices, lib):
    prefix, *extensions = NATIVE[isa]
    base = (lib / f'{isa}.fi').read_text() + '\n' + (lib / f'gen/{isa}-ext.fi').read_text()
    for ext in ['', *extensions]:
        source = (lib / f'gen/{isa}-{ext}.fi').read_text() if ext else base
        local_names = set(re.findall(r'^let ([\w.]+)\s*:', source, re.M))
        registers = defaultdict(list)
        for name, cls in re.findall(r'^let ([\w.]+)\s*:\s*(\w+)\s*=', base + ('\n' + source if ext else ''), re.M):
            registers[cls].append(name)
        # Include one witness from every register class, including optional
        # vectors and predicates. Avoid cl, which is a legal x64 shift count.
        probe = {'x64': 'shl rax, ', 'rv64': 'slli x1, x1, ', 'a64': 'lsl x0, x0, ',
                 'ebpf': 'lddw r1, '}[isa]
        for cls, bank in registers.items():
            if ext and bank[0] not in local_names:
                continue
            yield Case(isa, probe + '1', probe + bank[0], IMM_ERROR, ext)
        rules = []
        for line in source.splitlines():
            line = line.partition(';')[0].strip()
            if not line.startswith('rule ') or '=> assert 0' in line:
                continue
            head = line.partition('=>')[0].split(None, 2)
            if len(head) == 3 and not head[1].startswith(prefix + '.'):
                rules.append((head[1], head[2].strip()))
        forms = {(op, signature(pat)) for op, pat in rules}
        for op, pat in rules:
            fields = [m[0] for m in TOKEN.finditer(pat)
                      if ':' not in m[0] and not m[0].startswith('"')]
            if not fields:
                continue
            args = {}
            for m in TOKEN.finditer(pat):
                name, _, cls = m[0].partition(':')
                if cls:
                    # Compressed RISC-V forms need the compact register bank.
                    index = 10 if isa == 'rv64' else 1
                    if op in ('ldp', 'stp') or op.endswith(('.pre', '.post')):
                        index = len(args) + 1
                    args[m[0]] = registers[cls][index]
                elif name.startswith('"'):
                    args[name] = name.strip('"')
                elif name == 'imm' and op in ('lui', 'auipc'):
                    args[name] = '4096'
                elif name == 'imm' and op.startswith('c.'):
                    args[name] = '16'
                else:
                    args[name] = str(VALUES.get(name, 1))

            def render(bindings):
                return op + ' ' + TOKEN.sub(lambda m: bindings[m[0]], pat)

            good = render(args)
            for field in fields:
                # A real classed overload is legal. Exercise another register
                # bank instead when one exists (eBPF has only one).
                for cls in ['reg', {'x64': 'xmm', 'a64': 'wreg', 'rv64': 'freg'}.get(isa)]:
                    if not cls:
                        continue
                    alternate = TOKEN.sub(lambda m: field + ':' + cls if m[0] == field else m[0], pat)
                    if (op, signature(alternate)) in forms:
                        continue
                    if isa == 'a64' and op == 'add' and field == 'imm' and cls == 'reg':
                        continue  # add Xd, Xn, Xm, lsl 12
                    bank = registers[cls]
                    index = choices.draw(8)[0] % len(bank)
                    reg = bank[index]
                    reason = IMM_ERROR
                    if isa == 'a64' and field == 'imm' and 'lsl' in pat:
                        reason = 'expected imm12'
                    if isa == 'x64' and op == 'mov' and field == 'v' and cls == 'reg':
                        reason = 'mov operand size mismatch'
                    simpler = tuple(render({**args, field: name}) for name in bank[:index])
                    yield Case(isa, good, render({**args, field: reg}), reason, ext, simpler)
                    break


def overlaps():
    # The short arm needs no temporary. The next width could overwrite a
    # still-live source, including a register reached through a typed alias.
    for op in ('add', 'sub', 'and', 'or', 'xor', 'cmp'):
        stem = f'let tmp : reg = r11\n{op} tmp, '
        yield Case('x64', stem + '2147483647', stem + '2147483648', 'requires r11')
    for op in ('add x0, ', 'sub x0, ', 'cmp '):
        stem = f'let tmp : reg = x17\n{op}tmp, '
        yield Case('a64', stem + '4096', stem + '4097', 'requires x17')
    for op in ('ldr', 'str'):
        stem = f'{op} x0, [x16 + '
        yield Case('a64', stem + '32760]', stem + '32768]', 'requires x16')
    yield Case('a64', 'str x16, [x0 + 8]', 'str x16, [x0 + 32768]', 'overwrite x16')
    for op in ('ldr', 'str'):
        for mode, reg in [('pre', 'x'), ('post', 'x'), ('post', 'w'), ('b.post', 'w')]:
            name = op + ('b.post' if mode == 'b.post' else '.' + mode)
            stem = f'{name} {reg}1, '
            yield Case('a64', stem + '[x2 + 8]', stem + '[x1 + 8]', 'writeback base overlaps')
    yield Case('a64', 'ldp x1, x2, [x3 + 8]', 'ldp x1, x1, [x3 + 8]', 'distinct destinations')


def wasm(lib):
    # Group by bytes accessed, independently of the opcode generator.
    groups = [
        'i32.load8_s i32.load8_u i64.load8_s i64.load8_u i32.store8 i64.store8 v128.load8_splat',
        'i32.load16_s i32.load16_u i64.load16_s i64.load16_u i32.store16 i64.store16 v128.load16_splat',
        'i32.load i32.store f32.load f32.store i64.load32_s i64.load32_u i64.store32 v128.load32_splat v128.load32_zero',
        'i64.load i64.store f64.load f64.store v128.load64_splat v128.load64_zero '
        'v128.load8x8_s v128.load8x8_u v128.load16x4_s v128.load16x4_u v128.load32x2_s v128.load32x2_u',
        'v128.load v128.store',
    ]
    for maximum, names in enumerate(groups):
        ops = names.split()
        if maximum < 4:
            ops.extend(f'v128.{kind}{8 << maximum}_lane' for kind in ('load', 'store'))
        for name in ops:
            suffix = ', 0' if name.endswith('_lane') else ''
            good = f'{name} {maximum}, 4294967295{suffix}'
            for a in (-1, maximum + 1):
                yield Case('wasm', good, f'{name} {a}, 4294967295{suffix}', 'invalid memory alignment')
            for o in (-1, 4294967296):
                yield Case('wasm', good, f'{name} {maximum}, {o}{suffix}', 'memory offset must fit u32')
    for op, width in re.findall(r'^rule ((?:i|f)(\d+)x\d+\.\w+) lane$', (lib / 'gen/wasm-ext.fi').read_text(), re.M):
        limit = 128 // int(width)
        for lane in (-1, limit):
            yield Case('wasm', f'{op} {limit-1}', f'{op} {lane}', 'assert failed')
    for i in range(16):
        lanes = ['31'] * 16
        good = 'i8x16.shuffle ' + ', '.join(lanes)
        for bad in ('-1', '32'):
            lanes[i] = bad
            yield Case('wasm', good, 'i8x16.shuffle ' + ', '.join(lanes), 'shuffle lane must be')


def other():
    for op in ('load', 'store'):
        for width in (8, 16, 32, 64):
            stem = f'v128.{op}{width}_lane 0, 0, '
            limit = 128 // width
            for lane in (-1, limit):
                yield Case('wasm', stem + str(limit - 1), stem + str(lane), 'assert failed')
    for op, amounts in [('header', [(13, -1), (1, 256), (0, 65536)]),
                        ('section', [(1, 8), (0, -1), (4, 3)])]:
        args = [str(valid) for valid, _ in amounts]
        stem = 'tileir.' + op + ' '
        for i, (_, invalid) in enumerate(amounts):
            bad = args.copy()
            bad[i] = str(invalid)
            yield Case('tileir', stem + ', '.join(args), stem + ', '.join(bad), 'assert failed')
    for isa, p, integer, buffer in [('air', 'air', 'i32', '"src", '), ('spirv', 'spv', 'u32', '')]:
        setup = f'''{p}.kernel "test"
{p}.buffer src, {buffer}{p}.{integer}, {p}.read_write
{p}.constants
{p}.const.{integer} ci, 1
{p}.const.f32 cf, 0x3f800000
{p}.body
'''
        end = f'\n{p}.ret\n{p}.finish'
        for op in ('add', 'sub', 'mul'):
            for kind, right, wrong in [('i' if isa == 'spirv' else '', 'ci', 'cf'), ('f', 'cf', 'ci')]:
                stem = setup + f'{p}.{kind}{op} result, '
                for pair in [(right, wrong), (wrong, right)]:
                    yield Case(isa, stem + right + ', ' + right + end,
                               stem + ', '.join(pair) + end, 'operand has wrong type')


def regressions():
    # Pin the nine original spellings alongside the generated variants.
    for op in ('shl', 'shr', 'ror'):
        yield Case('x64', f'{op} rax, 6', f'{op} rax, rsi', IMM_ERROR)
    yield Case('x64', 'mov rax, [rdi + rsi * 1 + 0]', 'mov rax, [rdi + rsi]', IMM_ERROR)
    yield Case('a64', 'lslv x0, x0, x1', 'lsl x0, x0, x1', IMM_ERROR)
    for stmt in ('slli x1, x1, {}', 'addi x1, x2, {}', 'li x1, {}', 'ld x1, [x2 + {}]'):
        index = 3 if 'x2' in stmt else 2
        yield Case('rv64', stmt.format(index), stmt.format('x' + str(index)), IMM_ERROR)
    yield Case('x64', 'shl rax, cl', 'shl rax, dl', IMM_ERROR)
    yield Case('ebpf', 'ldxb r1, [r2 + 3]', 'ldxb r1, [r2 + r3]', IMM_ERROR)


def bitfields():
    for op in ('ubfx', 'sbfx', 'bfi'):
        stem = f'{op} x0, x1, '
        for start in (0, 1, 31, 63):
            good = stem + f'{start}, {64-start}'
            for width in (0, 65-start, 9223372036854775807):
                yield Case('a64', good, stem + f'{start}, {width}', 'bitfield out of range')
        for start in (-1, 64, 9223372036854775807):
            yield Case('a64', stem + '63, 1', stem + f'{start}, 1', 'bitfield out of range')


def upper_immediates():
    for op in ('lui', 'auipc'):
        stem = f'{op} x10, '
        for good, bad in [(0, 1), (-4096, -1), (-2147483648, -2147487744), (4294963200, 4294967296)]:
            yield Case('rv64', stem + str(good), stem + str(bad), 'upper immediate')


def boundaries():
    # Legal endpoints are also checked against the architectural fields.
    def edges(isa, stem, low, high, encode, reason='assert failed'):
        for good, bad in ((low, low - 1), (high, high + 1)):
            yield Case(isa, stem + str(good), stem + str(bad), reason, expected=encode(good))

    def word(v):
        return v.to_bytes(4, 'little')

    for op, function in [('addi', 0), ('slti', 2), ('sltiu', 3), ('xori', 4), ('ori', 6), ('andi', 7)]:
        base = 0x13 | (10 << 7) | (function << 12) | (11 << 15)
        yield from edges('rv64', f'{op} x10, x11, ', -2048, 2047,
                         lambda v: word(base | ((v & 4095) << 20)))
    for op, base in [('slli', 0x1013), ('srli', 0x5013), ('srai', 0x40005013)]:
        for suffix, limit in [('', 63), ('w', 31)]:
            yield from edges('rv64', f'{op}{suffix} x10, x11, ', 0, limit,
                             lambda v: word(base | (8 if suffix else 0) | (10 << 7) | (11 << 15) | (v << 20)))
    for op, base in [('lsl', 0xd3400000), ('lsr', 0xd3400000), ('asr', 0x93400000)]:
        yield from edges('a64', f'{op} x0, x1, ', 0, 63,
                         lambda v: word(base | 32 | (((-v if op == 'lsl' else v) & 63) << 16)
                                        | ((63 - v if op == 'lsl' else 63) << 10)))
    yield from edges('a64', 'svc ', 0, 65535, lambda v: word(0xd4000001 | (v << 5)))
    for op, prefix in [('imul rax, rcx, ', '4869c1'), ('test rax, ', '48f7c0')]:
        yield from edges('x64', op, -(1 << 31), (1 << 31) - 1,
                         lambda v: bytes.fromhex(prefix) + word(v & 0xffffffff))
    for op, opcode in [('add', 7), ('sub', 0x17), ('mul', 0x27), ('mov', 0xb7)]:
        yield from edges('ebpf', f'{op} r1, ', -(1 << 31), (1 << 31) - 1,
                         lambda v: bytes([opcode, 1, 0, 0]) + word(v & 0xffffffff))


def wrong_classes():
    # Each tuple describes a legal signature, a foreign register, and
    # positions where immediate overloads diagnose a register themselves.
    for isa, ops, regs, foreign, numeric in [
        ('x64', 'add sub and or xor cmp test', ('rax', 'rcx'), ('xmm1', 'ax', 'dl'), {1}),
        ('x64', 'addsd subsd mulsd divsd', ('xmm0', 'xmm1'), ('rax', 'ecx'), set()),
        ('a64', 'add sub', ('x0', 'x1', 'x2'), ('w3', 'd2', 'f1'), {2}),
        ('a64', 'and orr eor mul lslv lsrv asrv', ('x0', 'x1', 'x2'), ('w3', 'd2'), set()),
        ('a64', 'fadd fsub fmul fdiv', ('d0', 'd1', 'd2'), ('x3', 'f3'), set()),
        ('rv64', 'add sub and or xor mul sll srl sra', ('x10', 'x11', 'x12'), ('f1',), set()),
        ('rv64', 'fadd.s fsub.s fmul.s fdiv.s', ('f1', 'f2', 'f3'), ('x1',), set()),
    ]:
        for op in ops.split():
            good = op + ' ' + ', '.join(regs)
            for i in range(len(regs)):
                for bad in foreign:
                    operands = list(regs)
                    operands[i] = bad
                    reason = IMM_ERROR if i in numeric else 'no rule: ' + op
                    yield Case(isa, good, op + ' ' + ', '.join(operands), reason)
    # eBPF has only one register class. A typed word with the same numeric
    # value must not be allowed to stand in for a destination register.
    for op in ('add', 'sub', 'mov', 'mul', 'and', 'xor', 'or'):
        stem = f'let foreign : other = 1\n{op} '
        yield Case('ebpf', stem + 'r1, r2', stem + 'foreign, r2', 'no rule: ' + op)


def cases(lib, seed):
    yield from regressions()
    yield from bitfields()
    yield from upper_immediates()
    for isa in NATIVE:
        yield from native(isa, Choices(seed, [8]), lib)
    for mode in ('lsr', 'asr', 'typo'):
        yield Case('a64', 'add x0, x1, x2, lsl 1', f'add x0, x1, x2, {mode} 1', 'no rule: add')
    yield from overlaps()
    yield from wasm(lib)
    yield from other()
    yield from wrong_classes()
    yield from boundaries()


class Accepted(ValueError):
    pass


def check(case, directory, lib, assembler):
    source = directory / 'input.fi'
    output = directory / 'out'
    includes = f'include "{lib}/{case.isa}.fi"\n'
    if case.extension:
        includes += f'include "{lib}/gen/{case.isa}-{case.extension}.fi"\n'
    for statement, valid in [(case.good, True), (case.bad, False)]:
        source.write_text(includes + statement + '\n')
        result = subprocess.run([assembler, source, output], capture_output=True, timeout=15)
        error = result.stderr.decode(errors='replace').strip()
        if valid and result.returncode == 0 and output.stat().st_size:
            if case.expected and output.read_bytes() != case.expected:
                raise ValueError(f"{statement} expected {case.expected.hex()}, got {output.read_bytes().hex()}")
            continue
        if not valid and result.returncode == 1 and case.reason in error:
            continue
        if not valid and result.returncode == 0:
            # Keep the same operand class and instruction. Report the first
            # smaller register that is still accepted, never a setup failure.
            code = output.read_bytes().hex()[:80]
            for candidate in case.simpler:
                check(replace(case, bad=candidate, simpler=()), directory, lib, assembler)
            raise Accepted(f'mutation {statement} emitted {code}')
        role = 'control' if valid else 'mutation'
        raise ValueError(f'{role} {statement} (exit {result.returncode}) {error}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=144)
    parser.add_argument('--case', type=int)
    parser.add_argument('--shard', default='1/1')
    parser.add_argument('--assembler', default=ROOT / 'build/fiat')
    args = parser.parse_args()
    lib = ROOT / 'lib'
    tests = list(enumerate(cases(lib, args.seed), 1))
    selected = shard(tests, args.shard)
    if args.case is not None:
        if not 1 <= args.case <= len(tests):
            parser.error('unknown case')
        selected = [tests[args.case - 1]]
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for i, case in selected:
            try:
                check(case, Path(tmp), lib, args.assembler)
                property_report.record(f'invalid-{i}', [[case.good, case.bad, case.reason]],
                                       'Operand checks', [dict(control='accepted', mutation='rejected')])
            except ValueError as exc:
                print(f'FAIL {case.isa} --seed {args.seed} --case {i}: {exc}', flush=True)
                failed += 1
    print(f'operand properties: {len(selected)} pairs, {failed} failures')
    return int(bool(failed))


if __name__ == '__main__':
    raise SystemExit(main())
