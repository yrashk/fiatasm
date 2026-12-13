"""Bidirectional contract language. Only the visible sentences reach the decoder."""
import ast
from dataclasses import fields
from pathlib import Path
import re
import sys
from string import Formatter

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from property_check import declarations


# Keep grouping and literals intact, including inside nested calls. Each helper
# has a distinct phrase, so the inverse needs neither an AST nor a lookup by ID.
FUNCTIONS = {
    'slt': 'signed less-than flag', 'sltu': 'unsigned less-than flag',
    'asr': 'arithmetic right shift', 'select': 'choice by condition, nonzero value, zero value',
    'sdiv': 'signed quotient', 'udiv': 'unsigned quotient',
    'srem': 'signed remainder', 'urem': 'unsigned remainder',
    'high_product': 'high 64 bits of the product with signedness flags',
    'polynomial': 'carryless product shifted right by the final argument',
    'crc': 'CRC update with bit count and polynomial',
    'ctz': 'number of trailing zero bits in', 'clz': 'number of leading zero bits in',
    'popcount': 'number of set bits in', 'reverse': 'bit reversal of', 'bswap': 'byte reversal of',
    'word': '32-bit little-endian word at byte offset', 'byte': 'byte at offset',
    'uleb_at': 'unsigned LEB128 value at offset', 'sleb_at': 'signed LEB128 value at offset',
    'uleb_fields': 'match with the unsigned LEB128 fields',
    'air_records': 'match with the AIR bitcode records',
    'wasm_bytes': 'match with the WebAssembly encoding',
    'spirv_opcode': 'SPIR-V opcode for', 'lanes': 'lane model check', 'result': 'result model check',
}
for fn, label in {
    'add': 'sum', 'sub': 'difference', 'mul': 'product', 'div': 'quotient',
    'sqrt': 'square root', 'fma': 'fused multiply-add', 'canon': 'NaN canonicalization',
    'class': 'classification', 'convert': 'precision conversion', 'round': 'rounding',
    'eq': 'equality flag', 'lt': 'less-than flag', 'le': 'less-than-or-equal flag',
    'unordered': 'unordered comparison flag', 'from_int': 'conversion from integer',
    'to_arm': 'Arm integer conversion', 'to_rv': 'RISC-V integer conversion',
    'to_x64': 'x86 integer conversion', 'to_js': 'JavaScript integer conversion',
    'max': 'maximum', 'min': 'minimum', 'num_max': 'numeric maximum', 'num_min': 'numeric minimum',
    'arm_max': 'Arm maximum', 'arm_min': 'Arm minimum',
    'x86_max': 'x86 maximum', 'x86_min': 'x86 minimum',
}.items():
    FUNCTIONS['fp_' + fn] = 'floating-point ' + label

INVERSE = {label: fn for fn, label in FUNCTIONS.items()}
if len(INVERSE) != len(FUNCTIONS):
    raise ValueError('ambiguous property helper language')

QUOTED = r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'"""
CALL = re.compile(QUOTED + r'|\bold\((\w+)\)|\b(\w+)\s*\(')
PHRASE = re.compile(QUOTED + r'|\bthe value of (\w+) before execution|\b(' +
                    '|'.join(map(re.escape, INVERSE)) + r') \(')


def formula(text, reverse=False):
    def replace(m):
        if m[1]:
            return f'old({m[1]})' if reverse else f'the value of {m[1]} before execution'
        if m[2]:
            if reverse:
                return INVERSE[m[2]] + '('
            if m[2] not in FUNCTIONS:
                raise ValueError(f'unknown property helper {m[2]}')
            return FUNCTIONS[m[2]] + ' ('
        return m[0]  # quoted literal
    return (PHRASE if reverse else CALL).sub(replace, text)


# Both halves are grammars. Repeated names mean equality (e.g. preservation).
def pattern(template):
    parts, seen = [], set()
    for literal, name, _, _ in Formatter().parse(template):
        parts.append(re.escape(literal))
        if name is None:
            continue
        if name in seen:
            parts.append(f'(?P={name})')
        else:
            value = {'target': r'[\w-]+', 'text': '.+', 'expr': '.+', 'n': r'-?\d+', 'offset': r'-?\w+'}.get(name, r'\w+')
            parts.append(f'(?P<{name}>{value})')
            seen.add(name)
    return re.compile(''.join(parts))


PAIRS = [
    ('@property {name} {target}', 'Test {name} on target {target}.'),
    ('@property {name}', 'Test {name} on the library’s default target.'),
    ('@given {text}', 'Generate inputs for {text}.'),
    ('@operand {text}', 'Choose operands according to {text}.'),
    ('@assume {a} != 0', 'Use only cases where {a} is nonzero.'),
    ('@assume {a} < {n}', 'Use only cases where {a} is below {n}.'),
    ('@assume {expr}', 'Use only cases satisfying {expr}.'),
    ('@setup cf = {n}', 'Set the carry flag to {n} before execution.'),
    ('@when {text}', 'Run {text}.'),
    ('@exit taken', 'Exercise both the taken and fall-through paths.'),
    ('@exit always', 'Require the branch to be taken every time.'),
    ('@exit always via {reg}', 'Always branch through {reg}.'),
    ('@trap {kind}', 'Expect a {kind} trap.'),
    ('@relative {reg} page', 'Measure {reg} relative to the instruction page.'),
    ('@relative {reg}', 'Measure {reg} relative to the instruction address.'),
    ('@prove lanes', 'Prove the lane model.'),
    ('@prove words {op}', 'Prove the packed word model {op}.'),
    ('@encoding {hex}', 'Require the exact instruction bytes {hex}.'),
    ('@oracle {text}', 'Compare with the reference assembly {text}.'),
    ('@ensure taken == 1', 'Take the branch.'),
    ('@ensure taken == 0', 'Fall through without branching.'),
    ('@ensure mem1 == old(mem1)', 'Keep the first data word unchanged.'),
    ('@ensure word({n}) == old({reg})', 'Match the 32-bit word at byte offset {n} to the value of {reg} before execution.'),
    ('@ensure byte({n}) == {value}', 'Require byte {n} to equal {value}.'),
    ('@ensure size == 1', 'Emit exactly one byte.'),
    ('@ensure size == {n}', 'Require an encoding of {n} bytes.'),
    ('@ensure {reg} == {n}', 'Set {reg} to {n}.'),
    ('@ensure {reg} == old({reg})', 'Keep {reg} unchanged.'),
    ('@ensure {reg} == old({src})', 'Set {reg} to the value of {src} before execution.'),
    ('@ensure size == reference_size', 'Match the reference instruction length.'),
    ('@ensure little == reference', 'Match the reference bytes in little-endian order.'),
    ('@ensure lanes("{op}", {n})', 'Check the destination against model {op} with {n}-bit lanes.'),
    ('@ensure result("{op}", {n})', 'Compare the result with model {op} at {n} bits.'),
]
for pair, noun in [(' pair', 'a pair of words'), ('', 'one word')]:
    PAIRS.extend([
        ('@memory {base} -{offset}' + pair, 'Place ' + noun + ' at {base} − {offset}.'),
        ('@memory {base} {offset}' + pair, 'Place ' + noun + ' at {base} + {offset}.'),
        ('@memory {base}' + pair, 'Place ' + noun + ' at {base}.'),
    ])

for fn, sign in [('sltu', 'unsigned'), ('slt', 'signed')]:
    for invert, relation in [('', 'less than'), ('1 - ', 'greater than or equal to')]:
        for first, left in [('old({a})', '{a}'), ('0', 'the constant zero')]:
            for second, right in [('old({b})', '{b}'), ('0', 'the constant zero')]:
                PAIRS.append((f'@ensure taken == {invert}{fn}({first}, {second})',
                              f'Compare {left} and {right} as {sign} integers using their values before execution. '
                              f'Take the branch if and only if {left} is {relation} {right}.'))

for op, label in [('udiv', 'quotient'), ('urem', 'remainder')]:
    PAIRS.append(('@ensure {reg} == ' + op + '(old({a}), old({b}))',
                  'Divide {a} by {b} using their unsigned values before execution. Put the ' + label + ' in {reg}.'))

for op, name in [('+','sum'), ('-','difference'), ('*','product'),
                 ('&','bitwise AND'), ('|','bitwise OR'), ('^','bitwise XOR')]:
    PAIRS.append(('@ensure {reg} == old({a}) ' + op + ' old({b})',
                  'Set {reg} to the 64-bit ' + name + ' of {a} and {b} using their values before execution.'))

for bits in (8, 16, 32, 64):
    mask = (1 << bits) - 1
    suffix = ' and clear the upper bits' if bits < 64 else ''
    PAIRS.append(('@ensure {reg} == old(mem1) & ' + hex(mask),
                  f'Load the {bits}-bit value from the first data word into {{reg}}{suffix}.'))
    PAIRS.append(('@ensure mem1 == (old(mem1) & ' + hex((1 << 64)-1-mask) + ') | (old({reg}) & ' + hex(mask) + ')',
                  f'Store the low {bits} bits of the value of {{reg}} before execution in the first data word, preserving all other bits.'))

# Unrecognized formulae stay exact. Never replace a predicate with a count.
PAIRS.extend([
    ('@ensure taken == {expr}', 'The branch flag (1 if taken, 0 otherwise) must equal {expr}.'),
    ('@ensure {reg} == {expr}', 'Require {reg} to equal {expr}.'),
    ('@ensure {expr}', 'Require the following condition: {expr}.'),
])
FORWARD = [(pattern(src), dst) for src, dst in PAIRS]
REVERSE = [(pattern(dst), src) for src, dst in PAIRS]


def translate(line, grammar):
    for regex, template in grammar:
        match = regex.fullmatch(line)
        if match:
            values = match.groupdict()
            if 'expr' in values:
                values['expr'] = formula(values['expr'], grammar is REVERSE)
            return template.format(**values)
    raise ValueError(f'Unrecognized contract line: {line}')


def source_contracts(path):
    """Keep declaration order, literal spelling and explicit vs implicit checks."""
    result = {}
    current = None
    for raw in path.read_text().splitlines():
        line = ' '.join(raw.partition(';')[0].split())
        if not line:
            continue
        tag = line.split()[0]
        if not tag.startswith('@'):
            current = None
        elif tag == '@property':
            current = []
            result[line.split()[1]] = current
        elif tag in ('@tested', '@says', '@from', '@proven', '@clobbers'):
            continue
        if current is not None:
            current.append(line)
    return result


def implicit(p, source):
    # @memory inserts guards first. The runner appends frame conditions last.
    count = sum(line.startswith('@ensure ') for line in source)
    guards = 2 if p.memory else 0
    extra = p.ensure[:guards] + p.ensure[guards + count:]
    names = []
    for node in extra:
        if not isinstance(node, ast.Compare) or not isinstance(node.left, ast.Name):
            raise ValueError(f'{p.key}: unsupported automatic predicate')
        name = node.left.id
        if ast.unparse(node) != f'{name} == old({name})':
            raise ValueError(f'{p.key}: unexpected automatic check')
        names.append(name)
    return names


def operand_names(source):
    return [name.strip() for line in source if line.startswith('@operand ')
            for name in line[len('@operand '):].partition(' in ')[0].split(',')]


def annotate(p, source, sentences):
    lines = list(sentences)
    names = operand_names(source)
    if names:
        values = p.name.removeprefix(source[0].split()[1] + '__').split('_')
        bindings = ', '.join(f'{k} = {v}' for k, v in zip(names, values, strict=True))
        lines.append(f'For this case use {bindings}.')
    names = implicit(p, source)
    if names:
        if p.memory:
            lines.append(f'Automatically keep guard words {names[0]} and {names[1]} unchanged.')
            names = names[2:]
        if names:
            lines.append('Automatically preserve ' + ' and '.join(names) + '.')
    return lines


def parse(sentences):
    """Parse the visible lines, including the selected variant and generated checks."""
    lines = list(sentences)
    automatic, selected = [], None
    if lines and (m := re.fullmatch(r'Automatically preserve (.+)\.', lines[-1])):
        automatic = m[1].split(' and ')
        lines.pop()
    if lines and (m := re.fullmatch(r'Automatically keep guard words (\w+) and (\w+) unchanged\.', lines[-1])):
        automatic = [m[1], m[2]] + automatic
        lines.pop()
    bindings = None
    if lines and (m := re.fullmatch(r'For this case use (.+)\.', lines[-1])):
        bindings = [item.partition(' = ') for item in m[1].split(', ')]
        lines.pop()
    source = [translate(line, REVERSE) for line in lines]
    if bindings:
        if [k for k, _, _ in bindings] != operand_names(source):
            raise ValueError('operand names do not match the declaration')
        selected = source[0].split()[1] + '__' + '_'.join(v for _, _, v in bindings)
    return source, selected, automatic


def decode(sentences):
    """Recover source annotations from visible English without the property or its ID."""
    return parse(sentences)[0]


class Source:
    """Feed reconstructed annotations through the actual checker parser in memory."""
    def __init__(self, path, lines):
        self.stem = path.stem
        self.text = '\n'.join([*lines, 'rule check'])

    def read_text(self):
        return self.text


def signature(p):
    def value(v):
        if isinstance(v, ast.AST):
            return ast.dump(v)
        if isinstance(v, list):
            return tuple(map(value, v))
        return v
    return {f.name: value(getattr(p, f.name)) for f in fields(p) if f.name not in ('path', 'line')}


def verify(path, source, sentences):
    recovered, selected, automatic = parse(sentences)
    if recovered != source:
        raise ValueError(f'{path}: contract round trip failed: {source!r} != {recovered!r}')
    variants = list(declarations(Source(path, recovered)))
    if selected:
        variants = [p for p in variants if p.name == selected]
    if (len(variants) != 1 or implicit(variants[0], recovered) != automatic
            or annotate(variants[0], recovered, [translate(l, FORWARD) for l in recovered]) != sentences):
        raise ValueError(f'{path}: variant or automatic checks differ for {source[0]}')
    return variants[0]


def checked_contracts(path):
    """Fail the build even when only one expanded case or implicit condition differs."""
    sources = source_contracts(path)
    seen = set()
    for p in declarations(path):
        name = p.name if p.name in sources else p.name.split('__', 1)[0]
        source = sources[name]
        seen.add(name)
        sentences = annotate(p, source, [translate(line, FORWARD) for line in source])
        rebuilt = verify(path, source, sentences)
        if signature(p) != signature(rebuilt):
            raise ValueError(f'{path}: reconstructed variant differs: {p.name}')
        yield p, decode(sentences), sentences
    if seen != sources.keys():
        raise ValueError(f'{path}: missing explanation')


if __name__ == '__main__':
    # One sentence per line, copied from What this checks.
    lines = [line.strip() for line in sys.stdin if line.strip()]
    if not lines:
        sys.exit('Paste the lines from What this checks on standard input.')
    print('\n'.join(decode(lines)))
