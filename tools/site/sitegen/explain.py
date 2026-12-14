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


if __package__:
    from .model_language import MODELS, INVERSE
    from .expressions import describe, reconstruct
else:
    from model_language import MODELS, INVERSE
    from expressions import describe, reconstruct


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
            value = '.+' if name in MODELS else {'target': r'[\w-]+', 'text': '.+', 'inputs': '.+', 'operands': '.+', 'expr': '.+', 'n': r'-?\d+', 'offset': r'-?\w+'}.get(name, r'\w+')
            parts.append(f'(?P<{name}>{value})')
            seen.add(name)
    return re.compile(''.join(parts))


PAIRS = [
    ('@property {name} {target}', 'Test {name} on target {target}.'),
    ('@property {name}', 'Test {name} on the library’s default target.'),
    ('@given {inputs}', 'Generate inputs for {inputs}.'),
    ('@operand {operands} in {text}', 'Try each listed choice for {operands} — {text}.'),
    ('@assume {a} != 0', 'Use only cases where {a} is nonzero.'),
    ('@assume {a} < {n}', 'Use only cases where {a} is below {n}.'),
    ('@setup cf = {n}', 'Set the carry flag to {n} before execution.'),
    ('@when {text}', 'Run {text}.'),
    ('@exit taken', 'Exercise both the taken and fall-through paths.'),
    ('@exit always', 'Require the branch to be taken every time.'),
    ('@exit always via {reg}', 'Always branch through {reg}.'),
    ('@trap {kind}', 'Expect a {kind} trap.'),
    ('@relative {reg} page', 'Measure {reg} relative to the instruction page.'),
    ('@relative {reg}', 'Measure {reg} relative to the instruction address.'),
    ('@prove lanes', 'Prove the lane model.'),
    ('@prove words {lane_model}', 'Prove the packed word model for {lane_model}.'),
    ('@encoding {hex}', 'Require the exact instruction bytes {hex}.'),
    ('@oracle {text}', 'Compare with the reference assembly {text}.'),
    ('@ensure taken == 1', 'Take the branch.'),
    ('@ensure taken == 0', 'Fall through without branching.'),
    ('@ensure mem1 == old(mem1)', 'Keep the first data word (mem1) unchanged.'),
    ('@ensure mem2 == old(mem2)', 'Keep the second data word (mem2) unchanged.'),
    ('@ensure {reg} == old(mem1)', 'Copy all 8 bytes that mem1 held before execution into {reg}.'),
    ('@ensure {reg} == old(mem2)', 'Copy all 8 bytes that mem2 held before execution into {reg}.'),
    ('@ensure word({n}) == old({reg})', 'Match the 32-bit word at byte offset {n} to the value of {reg} before execution.'),
    ('@ensure byte({n}) == {value}', 'Require byte {n} to equal {value}.'),
    ('@ensure size == 1', 'Emit exactly one byte.'),
    ('@ensure size == {n}', 'Require an encoding of {n} bytes.'),
    ('@ensure {reg} == {n}', 'Set {reg} to {n}.'),
    ('@ensure {reg} == old({reg})', 'Keep {reg} unchanged.'),
    ('@ensure {reg} == old({src})', 'Set {reg} to the value of {src} before execution.'),
    ('@ensure size == reference_size', 'Match the reference instruction length.'),
    ('@ensure little == reference', 'Match the reference bytes in little-endian order.'),
    ('@ensure lanes("bits_{bits_model}", {n})', 'For {n}-bit elements, {bits_model}.'),
    ('@ensure lanes("pred_{pred_model}", {n})', 'For each active {n}-bit element, set its predicate bit if {pred_model}. Clear every other bit.'),
    ('@ensure lanes("rv_{rv_model}", {n})', 'With {n}-bit elements, check {rv_model}.'),
    ('@ensure lanes("{lane_model}", {n})', 'For {n}-bit destination lanes, check {lane_model}.'),
    ('@ensure result("{vm_model}", {n})', 'Use the {n}-bit model to check {vm_model}.'),
]
# The runner anchors mem1 at the effective address before any base writeback.
for pair, extra in [(' pair', ' The next 8 bytes form the second data word (mem2).'), ('', '')]:
    for operand, address in [(' -{offset}', '{base} − {offset}'), (' {offset}', '{base} + {offset}'),
                             ('', '{base}')]:
        PAIRS.append(('@memory {base}' + operand + pair,
                      'Before execution, the 8 bytes starting at ' + address +
                      ' form the first data word (mem1).' + extra))

GUARDS = ('To catch unintended writes, the test checks that the 8 bytes immediately before the data '
          '({left}) and the 8 bytes immediately after it ({right}) stay unchanged.')
GUARD_PATTERN = pattern(GUARDS)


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

# Recognize idioms only when all constants and repeated operands agree.
for fn, sign in [('sltu', 'unsigned'), ('slt', 'signed')]:
    for invert, choice in [('', 'larger'), ('(1 - ', 'smaller')]:
        end = ')' if invert else ''
        PAIRS.append(('@ensure {reg} == select(' + invert + fn +
                      '(old({a}), old({b}))' + end + ', old({b}), old({a}))',
                      f'Set {{reg}} to the {choice} of {{a}} and {{b}} using their {sign} values before execution.'))
    for prefix, suffix in [('1 ^ ', ''), ('(1 ^ ', ')')]:
        # Preserve whether the author explicitly grouped the inverted comparison.
        form = 'Compare' if not suffix else 'First compare'
        PAIRS.append(('@ensure taken == ' + prefix + fn + '(old({a}), old({b}))' + suffix,
                      form + ' the values of {a} and {b} before execution as ' + sign +
                      ' integers. Branch if and only if {a} is at least {b}.'))

for bits in (8, 16, 32):
    shift, mask = 64 - bits, hex((1 << bits) - 1)
    PAIRS.append(('@ensure {reg} == asr(old({a}) << ' + str(shift) + ', ' + str(shift) + ')',
                  f'Sign-extend the low {bits} bits of the value of {{a}} before execution to 64 bits and put the result in {{reg}}.'))
    lane = '({reg} >> {n}) & ' + mask
    for symbol, op in [('+', 'sum'), ('-', 'difference'), ('*', 'product')]:
        PAIRS.append(('@ensure ' + lane + ' == ((old({a}) >> {n}) ' + symbol + ' (old({b}) >> {n})) & ' + mask,
                      f'At bit {{n}}, set the {bits}-bit lane of {{reg}} to the {op} of the corresponding lanes '
                      f'of {{a}} and {{b}} before execution, wrapping to {bits} bits.'))
    PAIRS.append(('@ensure ' + lane + ' == {expr}',
                  f'The {bits}-bit lane of {{reg}} starting at bit {{n}} must equal {{expr}}.'))

for bits in (32, 64):
    mask = hex((1 << bits) - 1)
    PAIRS.append((f'@assume (((rax & {mask}) ^ {1 << (bits-1)}) | ((rcx & {mask}) ^ {mask})) != 0',
                  f'Exclude signed division overflow when the low {bits} bits of rax represent −{1 << (bits-1)} '
                  f'and the low {bits} bits of rcx represent −1.'))
    PAIRS.append((f'@assume ({{reg}} & {mask}) != 0',
                  f'Use only cases where the low {bits} bits of {{reg}} are not all zero.'))
PAIRS.append(('@assume ((a0 ^ 2147483648) | (b0 ^ 4294967295)) != 0',
              'Exclude the signed division overflow pair where a0 is 2147483648 and b0 is 4294967295.'))

for width in (2, 4, 8, 16, 32, 64):
    PAIRS.append(('@assume ({reg} & ' + str(width - 1) + ') == 0',
                  f'Use only values of {{reg}} divisible by {width}.'))

PAIRS.extend([
    ('@ensure taken == select((old({a}) - old({b})), 0, 1)',
     'Take the branch exactly when {a} and {b} had equal values before execution.'),
    ('@ensure taken == select((old({a}) - old({b})), 0, 1) ^ 1',
     'Take the branch exactly when {a} and {b} had different values before execution.'),
    ('@ensure taken == {expr}', 'The branch flag (1 if taken, 0 otherwise) must equal {expr}.'),
    ('@ensure word(0) == ({n} << 16) | spirv_opcode("{op}")',
     'Put the word count {n} in the upper 16 bits of the first word and the SPIR-V opcode for {op} in the lower 16 bits.'),
    ('@ensure word({n}) == {expr}', 'At byte offset {n}, the 32-bit little-endian word must equal {expr}.'),
    ('@ensure byte({n}) == {expr}', 'At offset {n}, the byte must equal {expr}.'),
    ('@ensure {reg} == {expr}', 'Require {reg} to equal {expr}.'),
    ('@ensure {expr}', 'Check that {expr}.'),
    ('@assume {expr}', 'Use only cases where {expr}.'),
])
FORWARD = [(pattern(src), dst) for src, dst in PAIRS]
REVERSE = [(pattern(dst), src) for src, dst in PAIRS]


def translate(line, grammar):
    for regex, template in grammar:
        match = regex.fullmatch(line)
        if match:
            values = match.groupdict()
            for field in values.keys() & MODELS.keys():
                lookup = INVERSE if grammar is REVERSE else MODELS
                if values[field] not in lookup[field]:
                    raise ValueError(f'Unknown {field}: {values[field]}')
                values[field] = lookup[field][values[field]]
            if 'inputs' in values:
                for bits in (8, 16, 32, 64):
                    pair = (f':u{bits}', f' (unsigned {bits}-bit integer)')
                    values['inputs'] = values['inputs'].replace(*(pair[::-1] if grammar is REVERSE else pair))
            if 'expr' in values:
                values['expr'] = (reconstruct if grammar is REVERSE else describe)(values['expr'])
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
        elif tag in ('@tested', '@says', '@from', '@proven', '@clobbers', '@cost'):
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
            lines.append(GUARDS.format(left=names[0], right=names[1]))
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
    if lines and (m := GUARD_PATTERN.fullmatch(lines[-1])):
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
