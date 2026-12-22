#!/usr/bin/env python3
"""Check symbolic immediate moves and ALU operands on x86-64 and AArch64.

The checker interprets a finite fragment of Fiat encoder source. Every
encoding arm is checked under its own guard, including a ratchet that stays
on a later arm. The ALU proofs compose with the proved immediate moves.
"""
import ast
from itertools import product
from pathlib import Path
import re
import sys
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, ROOT, bv64, solve

VALUE = 'init_r0'
SCRATCH = {'x64': ('r11', 11), 'a64': ('x17', 17)}
ALU = ('add', 'sub', 'and', 'or', 'xor', 'mul', 'cmp')
X64_GROUP1 = {'add': (0, 0x01), 'sub': (5, 0x29), 'and': (4, 0x21),
              'or': (1, 0x09), 'xor': (6, 0x31), 'cmp': (7, 0x39)}
A64_IMMEDIATE = {'add': 0x91000000, 'sub': 0xD1000000, 'cmp': 0xF1000000}
A64_REGISTER = {'add': 0x8B000000, 'sub': 0xCB000000, 'cmp': 0xEB000000,
                'and': 0x8A000000, 'or': 0xAA000000, 'xor': 0xCA000000, 'mul': 0x9B007C00}
OPS = {ast.BitOr: 'bvor', ast.BitXor: 'bvxor', ast.BitAnd: 'bvand',
       ast.LShift: 'bvshl', ast.RShift: 'bvashr',
       ast.Add: 'bvadd', ast.Sub: 'bvsub', ast.Mult: 'bvmul'}


def bits(high, low, value):
    return f'((_ extract {high} {low}) {value})'


def register_domain(arch, *selectors):
    regs = ARCH_INFO[arch][0].values()
    clauses = ['(or ' + ' '.join(f'(= {selector} {bv64(reg)})' for reg in regs) + ')'
               for selector in selectors]
    return f'(and {" ".join(clauses)})'


def sign_extend(width, value):
    return f'((_ sign_extend {64 - width}) {bits(width - 1, 0, value)})'


def arithmetic(expr, bindings):
    def term(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return bv64(node.value)
        if isinstance(node, ast.Name):
            return bindings[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            left, right = term(node.left), term(node.right)
            if isinstance(node.op, ast.Add) and left.startswith('#x') and right.startswith('#x'):
                return bv64(int(left[2:], 16) + int(right[2:], 16))
            if isinstance(node.op, (ast.LShift, ast.RShift)) and not (right.startswith('#x') and int(right[2:], 16) < 64):
                raise ValueError(f'unsupported Fiat shift count in {expr!r}')
            return f'({OPS[type(node.op)]} {left} {right})'
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Invert, ast.USub)):
            op = 'bvnot' if isinstance(node.op, ast.Invert) else 'bvneg'
            return f'({op} {term(node.operand)})'
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            if isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
                op = '=' if isinstance(node.ops[0], ast.Eq) else 'distinct'
                return f'(ite ({op} {term(node.left)} {term(node.comparators[0])}) {bv64(1)} {bv64(0)})'
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == 'fits' and not node.keywords and len(node.args) == 2):
            width, arg = node.args
            if isinstance(width, ast.Constant) and type(width.value) is int and 1 <= width.value < 64:
                value = term(arg)
                return f'(ite (= {value} {sign_extend(width.value, value)}) {bv64(1)} {bv64(0)})'
        raise ValueError(f'unsupported Fiat encoder expression {expr!r}')
    source = re.sub(r'(?<![\w.])\.([a-zA-Z]\w*)', r'_local_\1', expr.replace('$', '_pc'))
    return term(ast.parse(source, mode='eval').body)


def condition(expr, bindings):
    if not expr:
        return 'true'
    if re.fullmatch(r'!fits\(\d+, \w+\)', expr):
        return f'(= {arithmetic(expr[1:], bindings)} {bv64(0)})'
    return f'(distinct {arithmetic(expr, bindings)} {bv64(0)})'


def emit_range(width, operand):
    if width == 8:
        return 'true'
    return (f'(and (bvsge {operand} {bv64(-(1 << (width * 8 - 1)))}) '
            f'(bvslt {operand} {bv64(1 << (width * 8))}))')


def lines(source):
    return [' '.join(code.split()) for line in source.splitlines() if (code := line.split(';', 1)[0].strip())]


def operands(source):
    """Flatten base, optional index/scale, and displacement for encoder calls."""
    reg = r'\w+(?::reg)?'
    source = re.sub(rf'\[({reg}) \+ ({reg}) \* (\w+) \+ ([^\[\]]+)\]', r'\1, \2, \3, \4', source)
    source = re.sub(rf'\[({reg}) \+ ([^\[\]]+)\]', r'\1, \2', source)
    return [operand.strip() for operand in source.split(',')] if source else []


def rule_body(source, signature):
    header = 'rule ' + signature
    if source.count(header) == 1:
        start = source.index(header)
        depth = 1
        for end in range(start + 1, len(source)):
            if source[end].startswith('if '):
                depth += 1
            if source[end] == 'end':
                depth -= 1
                if not depth:
                    return source[start + 1:end]
    inline = [line[len(header + ' => '):] for line in source if line.startswith(header + ' => ')]
    if len(inline) == 1:
        return inline
    raise ValueError(f'expected exactly one complete rule {signature}')


def arms(body):
    result = [('', [])]
    for line in body:
        if line.startswith('|'):
            guard, _, statement = line[1:].partition('=>')
            result.append((guard.strip(), [statement.strip()] if statement.strip() else []))
        else:
            result[-1][1].append(line)
    if len(result) > 1:
        if result[0][1]:
            raise ValueError('unsupported statements before ratchet arms')
        result.pop(0)
    if not result or result[-1][0] or any(not rows for _, rows in result):
        raise ValueError('expected nonempty encoder arms and an unconditional fallback')
    return result


class PathEncoding(NamedTuple):
    guards: tuple = ()
    checks: tuple = ()
    words: tuple = ()
    chosen: tuple = ()

    def then(self, other):
        return PathEncoding(self.guards + other.guards, self.checks + other.checks,
                            self.words + other.words, self.chosen + other.chosen)


class Materialized(NamedTuple):
    dest: str
    value: str


class Encoder:
    """Symbolic expansion of a selected, finite subset of encoder rules."""

    def __init__(self, registers=None, materializers=(), layouts=None, pc=None, mnemonics=(), materializer_size=None):
        self.rules = {}
        self.registers = registers or {}
        self.materializers = materializers
        self.layouts = layouts or {}
        self.pc = pc
        self.mnemonics = mnemonics
        self.materializer_size = materializer_size

    def byte_offset(self, words):
        fixed_bytes = sum(word[0] for word in words if not isinstance(word, Materialized))
        offset = bv64(fixed_bytes)
        for word in words:
            if isinstance(word, Materialized):
                if self.materializer_size is None:
                    raise ValueError('PC-relative expansion needs a materializer size')
                offset = f'(bvadd {offset} {self.materializer_size})'
        return offset

    def load(self, source, signature, prefix=''):
        head, _, captures = signature.partition(' ')
        params = [param.split(':')[0] for param in operands(captures)]
        # Numeric proofs bind these captures to bit-vectors. Only inline the
        # empty numeric overload after checking its body and the binding.
        # Register-class refusals are exercised by property_invalid.py.
        body = []
        for line in rule_body(source, signature):
            guard = re.fullmatch(r'((?:x|a|rv)\.require_imm) (\w+)', line)
            if guard and guard[2] in operands(captures) and not rule_body(source, guard[1] + ' value'):
                continue
            body.append(line)
        self.rules[prefix + head, len(params)] = (params, arms(body))

    def expand(self, head, operands, stack=(), pc=None):
        key = (head, len(operands))
        if key in stack:
            raise ValueError(f'unsupported recursive helper {head}')
        params, choices = self.rules[key]
        env = self.registers | dict(zip(params, operands, strict=True))
        pc = self.pc if not stack else pc
        if pc is not None:
            env['_pc'] = pc
        result = []
        for i, (guard, body) in enumerate(choices, 1):
            selected = PathEncoding(guards=(condition(guard, env),), chosen=((head, i),))
            result.extend(selected.then(path) for path in self.execute(body, env.copy(), (*stack, key)))
        return result

    def execute(self, body, env, stack, prefix=()):
        paths = [PathEncoding()]
        pack = None
        i = 0
        while i < len(body):
            line = body[i]
            i += 1
            head, _, args = line.partition(' ')
            if env.get(head) in self.mnemonics:
                head = env[head]
            if head == 'next':
                native, _, args = args.partition(' ')
                head = f'next {native}'
            if head == 'if':
                depth = 1
                start = i
                otherwise = None
                while depth:
                    if i == len(body):
                        raise ValueError(f'unclosed {line}')
                    if depth == 1 and body[i] == 'else':
                        if otherwise is not None:
                            raise ValueError(f'duplicate else in {line}')
                        otherwise = i
                    depth += int(body[i].startswith('if ')) - int(body[i] == 'end')
                    i += 1
                if pack is not None:
                    raise ValueError('conditional statements inside a pack are unsupported')
                test = condition(args, env)
                end = i - 1
                taken = body[start:otherwise if otherwise is not None else end]
                skipped = body[otherwise + 1:end] if otherwise is not None else []
                paths = [
                    path.then(PathEncoding(guards=(guard,))).then(tail)
                    for path in paths for guard, branch in ((f'(not {test})', skipped), (test, taken))
                    for tail in self.execute(branch, env.copy(), stack, prefix + path.words)
                ]
                continue
            elif head == 'let':
                name, sep, expr = args.partition('=')
                name = name.strip()
                if not sep or not re.fullmatch(r'\.\w+', name):
                    raise ValueError(f'unsupported local declaration {line}')
                key = '_local_' + name[1:]
                if key in env:
                    raise ValueError(f'duplicate local declaration {line}')
                env[key] = arithmetic(expr.strip(), env)
                continue
            elif head == 'assert':
                test = re.sub(r',\s*"[^"]*"$', '', args)
                tails = [PathEncoding(checks=(condition(test, env),))]
            elif head == 'pack.start':
                if pack is not None:
                    raise ValueError('nested pack is unsupported')
                layout = self.layouts[args]
                pack = bv64(0)
                continue
            elif head == 'pack.set':
                field, _, expr = args.partition(',')
                if pack is None:
                    raise ValueError('pack.set needs an active layout')
                shift, width = layout[field]
                value = arithmetic(expr.strip(), env)
                pack = f'(bvor {pack} (bvshl {value} {bv64(shift)}))'
                tails = [PathEncoding(checks=(f'(bvult {value} {bv64(1 << width)})',))]
            elif head == 'pack.emit':
                if pack is None or args:
                    raise ValueError('pack.emit needs an active layout and no operands')
                tails = [PathEncoding(words=((4, pack),))]
                pack = None
            elif head == 'emit':
                width, _, emits = args.partition(',')
                if width not in ('1', '2', '4', '8'):
                    raise ValueError(f'expected a literal emit width in {line}')
                width = int(width)
                values = [arithmetic(expr.strip(), env) for expr in emits.split(',')]
                limits = tuple(emit_range(width, val) for val in values)
                tails = [PathEncoding(checks=limits, words=tuple((width, val) for val in values))]
            elif head in self.materializers and len(operands(args)) == 2:
                if pack is not None:
                    raise ValueError('materialization inside a pack is unsupported')
                actuals = [arithmetic(arg, env) for arg in operands(args)]
                tails = [PathEncoding(words=(Materialized(*actuals),))]
            else:
                actuals = [arg if arg in self.mnemonics else arithmetic(arg, env) for arg in operands(args)]
                if (head, len(actuals)) not in self.rules:
                    raise ValueError(f'unsupported encoder statement {line}')
                if pack is not None:
                    raise ValueError('helper calls inside a pack are unsupported')
                if '_pc' in env:
                    # The caller's $ is fixed. A helper starts after the
                    # bytes emitted along this path through the caller.
                    paths = [path.then(tail) for path in paths for tail in self.expand(
                        head, actuals, stack,
                        f'(bvadd {env["_pc"]} {self.byte_offset(prefix + path.words)})')]
                    continue
                tails = self.expand(head, actuals, stack)
            paths = [a.then(b) for a, b in product(paths, tails)]
        if pack is not None:
            raise ValueError('unclosed bitfield pack')
        return paths


def invariant(arch, dst, atoms):
    if arch == 'x64':
        widths = [width for width, _ in atoms]
        if widths == [1, 1, 1, 4]:
            code = (0x48 | (dst >> 3), 0xC7, 0xC0 | (dst & 7))
            value = sign_extend(32, atoms[-1][1])
        elif widths == [1, 1, 8]:
            code = (0x48 | (dst >> 3), 0xB8 | (dst & 7))
            value = atoms[-1][1]
        else:
            raise ValueError('unsupported symbolic x64 move encoding')
        checks = [f'(= {atom} {bv64(byte)})' for (_, atom), byte in zip(atoms, code)]
    else:
        if not all(width == 4 for width, _ in atoms):
            raise ValueError('AArch64 move-wide must emit 32-bit words')
        value = 'init_r1'
        checks = []
        for _, atom in atoms:
            opcode = f'(bvand {atom} {bv64(0xFF80001F)})'
            movz = f'(= {opcode} {bv64(0xD2800000 | dst)})'
            movn = f'(= {opcode} {bv64(0x92800000 | dst)})'
            movk = f'(= {opcode} {bv64(0xF2800000 | dst)})'
            checks.append(f'(or {movz} {movn} {movk})')
            shift = f'(bvshl ((_ zero_extend 62) {bits(22, 21, atom)}) {bv64(4)})'
            imm = f'(bvshl ((_ zero_extend 48) {bits(20, 5, atom)}) {shift})'
            keep = f'(bvand {value} (bvnot (bvshl {bv64(65535)} {shift})))'
            value = f'(ite {movz} {imm} (ite {movn} (bvnot {imm}) (bvor {keep} {imm})))'
    checks.append(f'(= {value} {VALUE})')
    return f'(and {" ".join(checks)})'


def prove_literals(arch, source, verbose=True):
    # Include the native registers used by ALU fallbacks and syscall shims.
    scratch = SCRATCH[arch]
    regs = ARCH_INFO[arch][0] | {scratch[0]: scratch[1]}
    if arch == 'a64':
        regs.update(x8=8, x16=16)
    encoder = Encoder()
    encoder.load(lines(source), 'mov d:reg, v')
    for i, (guard, body) in enumerate(encoder.rules['mov', 2][1], 1):
        assertions = []
        for dst in regs.values():
            bindings = {'d': bv64(dst), 'v': VALUE}
            when = condition(guard, bindings)
            path, = encoder.execute(body, bindings, (('mov', 2),))
            if path.guards or path.chosen:
                raise ValueError('move-wide symbolic proof requires straight-line emits')
            checks = f'(and {invariant(arch, dst, path.words)} {" ".join(path.checks)})'
            assertions.extend((when, f'(and {when} (not {checks}))'))
        answer = solve(arch, assertions)
        for name, reachable, disagree in zip(regs, answer[::2], answer[1::2]):
            if (reachable, disagree) != ('sat', 'unsat'):
                raise ValueError(f'{arch} mov immediate arm {i}, {name}: {reachable}/{disagree}')
        if verbose:
            print(f'immediates: {arch} mov arm {i}: all 64-bit values satisfying its guard, {len(regs)} destinations')


def alu_encoder(arch, liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    scratch, index = SCRATCH[arch]
    if f'let t1 : reg = {scratch}' not in lira or f'let {scratch} : reg = {index}' not in native:
        raise ValueError(f'{arch} scratch register differs from the immediate-move proof')
    encoder = Encoder(registers={'t1': bv64(index), scratch: bv64(index)}, materializers=('mov',))
    encoder.load(lira, 'set d:reg, v')
    if arch == 'x64':
        for op in X64_GROUP1:
            encoder.load(native, f'{op} d:reg, v')
        encoder.load(lira, 'mul d:reg, v')
        encoder.load(native, 'imul d:reg, s:reg')
        encoder.load(native, 'x.imm n, op, d, v')
        encoder.load(native, 'x.rr op, r, b')
    else:
        for op in ('add', 'sub', 'and', 'or', 'xor', 'mul'):
            encoder.load(lira, f'{op} d:reg, v')
        for op in ('add', 'sub'):
            encoder.load(native, f'{op} d:reg, n:reg, v')
        for op in ('and', 'orr', 'eor', 'mul'):
            encoder.load(native, f'{op} d:reg, n:reg, m:reg')
        encoder.load(native, 'cmp n:reg, v')
        encoder.load(native, 'a.imm iop, rop, d, n, v')
        encoder.load(native, 'a.rrr op, d, n, m')
    return encoder, index


def operand_checks(arch, op, dst, scratch, words):
    """Match opcode and register fields using the proved immediate-move effect."""
    checks = []
    materialized = words and isinstance(words[0], Materialized)
    if materialized:
        moved, *words = words
        checks += [f'(= {moved.dest} {bv64(dst if op == "set" else scratch)})',
                   f'(= {moved.value} {VALUE})']
    if op == 'set':
        if not materialized or words:
            raise ValueError(f'expected {arch} set to use the immediate-move encoder')
        return checks

    if arch == 'x64':
        if materialized:
            if op == 'mul':
                prefix = 0x48 | ((dst >> 3) << 2) | (scratch >> 3)
                modrm = 0xC0 | ((dst & 7) << 3) | (scratch & 7)
                expected = ((1, prefix), (1, 0x0F), (1, 0xAF), (1, modrm))
            else:
                prefix = 0x48 | ((scratch >> 3) << 2) | (dst >> 3)
                modrm = 0xC0 | ((scratch & 7) << 3) | (dst & 7)
                expected = ((1, prefix), (1, X64_GROUP1[op][1]), (1, modrm))
        else:
            if len(words) != 4 or words[-1][0] not in (1, 4):
                raise ValueError(f'invalid x64 {op} immediate encoding')
            width, imm = words[-1]
            modrm = 0xC0 | (X64_GROUP1[op][0] << 3) | (dst & 7)
            expected = ((1, 0x48 | (dst >> 3)), (1, 0x83 if width == 1 else 0x81), (1, modrm))
            checks.append(f'(= {sign_extend(width * 8, imm)} {VALUE})')
            words = words[:-1]
        for (width, actual), (expected_width, value) in zip(words, expected, strict=True):
            if width != expected_width:
                raise ValueError(f'invalid field width in x64 {op} encoding')
            checks.append(f'(= {actual} {bv64(value)})')
        return checks

    (width, word), = words
    if width != 4:
        raise ValueError(f'invalid AArch64 {op} instruction width')
    rd = 31 if op == 'cmp' else dst
    register_fields = (dst << 5) | rd
    if materialized:
        value = bv64(A64_REGISTER[op] | (scratch << 16) | register_fields)
        checks.append(f'(= {word} {value})')
    else:
        checks.append(f'(= (bvand {word} {bv64(~(0xFFF << 10))}) '
                      f'{bv64(A64_IMMEDIATE[op] | register_fields)})')
        checks.append(f'(= ((_ zero_extend 52) {bits(21, 10, word)}) {VALUE})')
    return checks


def prove_x64_scratch(encoder, scratch, translator):
    """Check every immediate for the reserved destination, including ratcheted arms."""
    short, signed32, wide = encoder.expand('add', (bv64(scratch), VALUE))
    formulas, labels = [], []
    for path, width in ((short, 8), (signed32, 32)):
        legal = f'(and {" ".join((*path.guards, *path.checks))})'
        fits = f'(= {VALUE} {sign_extend(width, VALUE)})'
        encoded = ' '.join(operand_checks('x64', 'add', scratch, scratch, path.words))
        labels.extend((f'imm{width} acceptance', f'imm{width} bytes'))
        formulas.extend((f'(distinct {legal} {fits})', f'(and {legal} (not (and {encoded})))'))
    labels.append('the imm32 arm stays available while the operand settles')
    formulas.append(f'(not (and {" ".join(signed32.guards)}))')
    labels.append('materializer rejects the reserved destination')
    formulas.append(f'(and {" ".join((*wide.guards, *wide.checks))})')

    tr = Encoder(registers={'r11': bv64(scratch)})
    tr.load(lines(translator), 'x.imm.check d:reg, v')
    dest = 'init_r1'
    path, = tr.expand('x.imm.check', (dest, VALUE))
    if path.words:
        raise ValueError('translated immediate check must not emit bytes')
    legal = f'(and {" ".join((*path.guards, *path.checks))})'
    expected = f'(or (distinct {dest} {bv64(scratch)}) (= {VALUE} {sign_extend(32, VALUE)}))'
    labels.append('translated immediate acceptance')
    formulas.append(f'(distinct {legal} {expected})')
    for label, result in zip(labels, solve('x64', formulas), strict=True):
        if result != 'unsat':
            raise AssertionError(f'x64 wide immediate scratch: {label}: {result}')
    print('immediates: x64 r11 accepts exactly signed-32 values, including ratcheted encodings', flush=True)


def prove_alu(arch, lira, native, translator=None):
    encoder, scratch = alu_encoder(arch, lira, native)
    regs = ARCH_INFO[arch][0]
    for op in ('set', *ALU):
        cases = []
        labels = []
        for name, dst in regs.items():
            for path in encoder.expand(op, (bv64(dst), VALUE)):
                guard = f'(and true {" ".join(path.guards)})'
                checks = operand_checks(arch, op, dst, scratch, path.words) + list(path.checks)
                cases.extend((guard, f'(and {guard} (not (and {" ".join(checks)})))'))
                labels.append((name, path.chosen))
        answers = solve(arch, cases)
        for label, reachable, mismatch in zip(labels, answers[::2], answers[1::2], strict=True):
            if (reachable, mismatch) != ('sat', 'unsat'):
                raise ValueError(f'{arch} {op} immediate {label}: {reachable}/{mismatch}')
        for chosen in dict.fromkeys(chosen for _, chosen in labels):
            path = ' > '.join(f'{head} arm {arm}' for head, arm in chosen)
            print(f'immediates: {arch} {path}: symbolic operands proved for {len(regs)} portable registers')
    if translator is not None:
        prove_x64_scratch(encoder, scratch, translator)


def read_library(path):
    """Read a native library with its `include "gen/..."` files inlined."""
    out = []
    for line in path.read_text().splitlines():
        m = re.match(r'\s*include\s+"(gen/[^"]+)"', line)
        out.append((path.parent / m[1]).read_text() if m else line)
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    lib = Path(ROOT, 'lib')
    for cpu in ('x64', 'a64'):
        source = read_library(lib / f'{cpu}.fi')
        prove_literals(cpu, source)
        translator = (lib / 'x64-on-a64.fi').read_text() if cpu == 'x64' else None
        prove_alu(cpu, (lib / f'lira-{cpu}.fi').read_text(), source, translator)
