"""Reversible English for property expressions. Parse expressions without evaluating them."""
import ast
from functools import lru_cache
import re
from string import Formatter


# Operands are words, literals or grouped subexpressions. Brackets make the scope
# of a phrase explicit. Parentheses also preserve grouping written in the source.
ATOM = r'''(?:the value of \w+ before execution|#\d+|-?\w+|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')'''
OLD = re.compile(r'the value of (\w+) before execution')
RULES = {}
READERS = []


def rule(key, source, english):
    parts = []
    for literal, field, _, _ in Formatter().parse(english):
        parts.append(re.escape(literal))
        if field:
            value = ATOM if field != 'args' else ATOM + f'(?:, {ATOM})*'
            parts.append(f'(?P<{field}>{value})')
    RULES[key] = english
    READERS.append((re.compile(''.join(parts)), source))


BINARY = {
    ast.Add: ('+', '{a} plus {b}'), ast.Sub: ('-', '{a} minus {b}'),
    ast.Mult: ('*', '{a} multiplied by {b}'),
    ast.BitAnd: ('&', 'the bitwise AND of {a} and {b}'),
    ast.BitOr: ('|', 'the bitwise OR of {a} and {b}'),
    ast.BitXor: ('^', 'the bitwise XOR of {a} and {b}'),
    ast.LShift: ('<<', '{a} shifted left by {b} bits'),
    ast.RShift: ('>>', '{a} shifted right by {b} bits with zero fill'),
    ast.Eq: ('==', '{a} equals {b}'), ast.NotEq: ('!=', '{a} differs from {b}'),
    ast.Lt: ('<', '{a} is below {b} as an unsigned value'),
    ast.LtE: ('<=', '{a} is at most {b} as an unsigned value'),
    ast.Gt: ('>', '{a} exceeds {b} as an unsigned value'),
    ast.GtE: ('>=', '{a} is at least {b} as an unsigned value'),
}
for op, (symbol, phrase) in BINARY.items():
    rule(op, '{a} ' + symbol + ' {b}', phrase)
rule('compact_add', '{a}+{b}', '{a} increased by {b}')
rule('negate', '-{a}', 'the negation of {a}')
for bits in (1, 4, 8, 16, 32, 64):
    mask = hex((1 << bits) - 1)
    rule(('mask', mask), '{a} & ' + mask,
         'the lowest bit of {a}' if bits == 1 else f'the low {bits} bits of {{a}}')
for power in range(1, 64):
    mask = str((1 << power) - 1)
    rule(('mask', mask), '{a} & ' + mask,
         'the least significant bit of {a}' if power == 1 else f'{{a}} reduced modulo {1 << power}')

for fn, phrase in {
    'clz': 'the number of leading zero bits in {a}',
    'ctz': 'the number of trailing zero bits in {a}',
    'popcount': 'the number of set bits in {a}',
    'reverse': '{a} with its bits reversed', 'bswap': '{a} with its bytes reversed',
    'byte': 'the byte at offset {a}', 'word': 'the 32-bit little-endian word at byte offset {a}',
    'uleb_at': 'the unsigned LEB128 value at byte offset {a}',
    'sleb_at': 'the signed LEB128 value at byte offset {a}',
    'spirv_opcode': 'the SPIR-V opcode for {a}',
}.items():
    rule(fn, fn + '({a})', phrase)

for fn, phrase in {
    'slt': '1 if {a} is less than {b} as signed integers, otherwise 0',
    'sltu': '1 if {a} is less than {b} as unsigned integers, otherwise 0',
    'asr': '{a} shifted right by {b} bits with sign extension',
    'udiv': 'the unsigned quotient of {a} divided by {b}',
    'urem': 'the unsigned remainder of {a} divided by {b}',
    'sdiv': 'the signed quotient of {a} divided by {b}, rounded toward zero',
    'srem': 'the signed remainder of {a} divided by {b} using truncation toward zero',
    'result': 'the result of model {a} at {b} bits',
    'lanes': 'the destination predicted by model {a} with {b}-bit lanes',
    'fp_canon': '{b} with {a}-bit floating-point NaNs canonicalized',
    'fp_class': 'the classification mask of {a}-bit floating-point value {b}',
}.items():
    rule(fn, fn + '({a}, {b})', phrase)
for fn, sign in [('sltu', 'unsigned'), ('slt', 'signed')]:
    rule(('select', fn), 'select(' + fn + '({a}, {b}), {c}, {d})',
         '{c} if {a} is less than {b} as ' + sign + ' integers, otherwise {d}')
rule('select', 'select({a}, {b}, {c})', '{b} if {a} is nonzero, otherwise {c}')
rule('polynomial', 'polynomial({a}, {b}, {c})',
     'the low 64 bits of the carryless product of {a} and {b} after shifting it right by {c} bits')
rule('crc', 'crc({a}, {b}, {c}, {d})',
     'the CRC starting at {a} updated with {c} bits of {b} using polynomial {d}')
SIGNS = ('unsigned', 'signed')
for i, first in enumerate(SIGNS):
    for j, second in enumerate(SIGNS):
        rule(('high_product', str(i), str(j)), f'high_product({{a}}, {{b}}, {i}, {j})',
             f'the high 64 bits of the product of {first} {{a}} and {second} {{b}}')

for fn, name in [('air_records', 'AIR bitcode records'), ('uleb_fields', 'unsigned LEB128 fields'),
                 ('wasm_bytes', 'WebAssembly encoding')]:
    rule(fn, fn + '({args})', 'a match with the ' + name + ' for {args}')
    rule(('matches', fn), fn + '({args}) == 1', 'the emitted bytes match the ' + name + ' for {args}')

ROUNDING = ('nearest with ties to even', 'toward zero', 'toward negative infinity',
            'toward positive infinity', 'nearest with ties away from zero')
FLOATS = {
    'add': 'the sum of {c} and {d}', 'sub': '{c} minus {d}', 'mul': 'the product of {c} and {d}',
    'div': '{c} divided by {d}', 'sqrt': 'the square root of {c}',
    'fma': 'the fused product of {c} and {d} plus {e}',
    'eq': '1 if {c} equals {d}, otherwise 0', 'lt': '1 if {c} is less than {d}, otherwise 0',
    'le': '1 if {c} is at most {d}, otherwise 0',
    'unordered': '1 if either {c} or {d} is NaN, otherwise 0',
    'convert': 'the conversion of {c}-bit floating-point value {d}',
    'round': '{c} rounded to an integer with range parameter {d}',
}
for prefix, label in [('', ''), ('x86_', 'x86 '), ('arm_', 'Arm '), ('num_', 'numeric ')]:
    for suffix, operation in [('min', 'minimum'), ('max', 'maximum')]:
        FLOATS[prefix + suffix] = f'the {label}{operation} of {{c}} and {{d}}'
for i, mode in enumerate(ROUNDING):
    for op, phrase in FLOATS.items():
        fn = 'fp_' + op
        args = ['{a}', str(i), '{c}'] + [x for x in ('{d}', '{e}') if x in phrase]
        rule((fn, str(i)), fn + '(' + ', '.join(args) + ')',
             phrase + ' in {a}-bit floating point with rounding mode ' + mode)
    for j, sign in enumerate(SIGNS):
        for target in ('from_int', 'to_arm', 'to_rv', 'to_x64', 'to_js'):
            fn = 'fp_' + target
            if target == 'from_int':
                phrase = f'the conversion of {{e}} from {sign} {{c}}-bit integer format to {{a}}-bit floating point'
            else:
                arch = dict(to_arm='Arm', to_rv='RISC-V', to_x64='x86', to_js='JavaScript')[target]
                phrase = f'the {arch} conversion of {{e}} from {{a}}-bit floating point to {sign} {{c}}-bit integer format'
            rule((fn, str(i), str(j)), f'{fn}({{a}}, {i}, {{c}}, {j}, {{e}})',
                 phrase + ' with rounding mode ' + mode)


def phrase(key, args):
    if key not in RULES:
        raise ValueError(f'unknown property helper or argument mode: {key}')
    return RULES[key].format(**dict(zip('abcde', args)), args=', '.join(args))


def arguments(text, node):
    # AST arguments exclude redundant parentheses. Split at the commas between
    # their spans so even a deliberately grouped argument survives the inverse.
    start = text.index('(') + 1
    args = []
    for i, arg in enumerate(node.args):
        end = (text.index(',', arg.end_col_offset, node.args[i+1].col_offset)
               if i+1 < len(node.args) else len(text)-1)
        args.append(text[start:end].strip())
        start = end + 1
    return args


@lru_cache(maxsize=16384)
def describe(text, nested=False, match=False):
    """Use AST spans to preserve deliberately grouped operands and literal spelling."""
    node = ast.parse(text, mode='eval').body
    if node.col_offset:
        return '(' + describe(text[1:-1].strip()) + ')'
    if isinstance(node, (ast.Name, ast.Constant)):
        return text
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        if isinstance(node.operand, ast.Constant):
            return text
        result = phrase('negate', [describe(text[1:].strip(), True)])
    elif isinstance(node, (ast.BinOp, ast.Compare)):
        if isinstance(node, ast.Compare):
            op, right = type(node.ops[0]), node.comparators[0]
        else:
            op, right = type(node.op), node.right
        symbol = BINARY[op][0]
        pos = text.index(symbol, node.left.end_col_offset, right.col_offset)
        a, b = text[:pos].strip(), text[pos + len(symbol):].strip()
        if (op == ast.Eq and b == '1' and isinstance(node.left, ast.Call)
                and ('matches', node.left.func.id) in RULES):
            return describe(a, nested, match=True)
        if op == ast.Add and text[pos-1] != ' ':
            op = 'compact_add'
        if op == ast.BitAnd and ('mask', b) in RULES:
            op = ('mask', b)
        result = phrase(op, [describe(a, True), describe(b, True)])
    elif isinstance(node, ast.Call):
        name = node.func.id
        if name == 'old':
            return 'the value of ' + node.args[0].id + ' before execution'
        raw = arguments(text, node)
        args = [describe(arg, True) for arg in raw]
        key = ('matches', name) if match else name
        if (name == 'select' and isinstance(node.args[0], ast.Call)
                and node.args[0].func.id in ('slt', 'sltu') and not raw[0].startswith('(')):
            key = name, node.args[0].func.id
            args = [describe(arg, True) for arg in arguments(raw[0], ast.parse(raw[0], mode="eval").body)] + args[1:]
        elif name == 'high_product':
            key = name, args[2], args[3]
        elif name.startswith(('fp_to_', 'fp_from_')):
            key = name, args[1], args[3]
        elif name.startswith('fp_') and name not in ('fp_class', 'fp_canon'):
            key = name, args[1]
        result = phrase(key, args)
    else:
        raise ValueError(f'unsupported property expression {text}')
    return '[' + result + ']' if nested else result


GROUP = re.compile(r'\[([^\[\]()]+)\]|\(([^\[\]()]+)\)')


@lru_cache(maxsize=16384)
def reconstruct(text):
    """Reduce inner English phrases first. No access to the original expression."""
    groups = {}

    def operand(value):
        match = OLD.fullmatch(value)
        if match:
            return f'old({match[1]})'
        return groups.get(value, value)

    def read(line):
        if re.fullmatch(ATOM, line):
            return operand(line)
        for regex, template in READERS:
            match = regex.fullmatch(line)
            if match:
                values = {k: (', '.join(map(operand, v.split(', '))) if k == 'args' else operand(v))
                          for k, v in match.groupdict().items()}
                return template.format(**values)
        raise ValueError(f'unknown expression phrase: {line}')

    def reduce_group(match):
        key = '#' + str(len(groups))
        groups[key] = read(match[1]) if match[1] else '(' + read(match[2]) + ')'
        return key

    while True:
        text, count = GROUP.subn(reduce_group, text)
        if not count:
            return read(text)
