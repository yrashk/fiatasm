"""Explain what a parsed variant checks. Never infer behavior from its mnemonic."""
import ast

MASK = (1 << 64) - 1


def join(items):
    if len(items) <= 2:
        return ' and '.join(items)
    return ', '.join(items[:-1]) + ', and ' + items[-1]


def call(node):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id
    return None


def old(node):
    if call(node) == 'old' and len(node.args) == 1 and isinstance(node.args[0], ast.Name):
        return node.args[0].id
    return None


def masked(node):
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd) and isinstance(node.right, ast.Constant):
        return old(node.left), node.right.value
    return old(node), MASK


def address(p, word):
    offset = p.offset + (8 if word == 'mem2' else 0)
    sign = ' + ' if offset > 0 else ' − '
    return p.memory + (sign + str(abs(offset)) if offset else '')


def assignment(p, name, rhs):
    words = p.words[1:-1]
    source, mask = masked(rhs)
    bits = mask.bit_length()
    low = bits in (8, 16, 32, 64) and mask == (1 << bits) - 1
    if source in words and name not in words and low:
        suffix = ' and clear the upper bits' if bits < 64 else ''
        return f'Load the {bits}-bit value at {address(p, source)} into {name}{suffix}.'
    if name in words:
        keep = 0
        if isinstance(rhs, ast.BinOp) and isinstance(rhs.op, ast.BitOr):
            saved, keep = masked(rhs.left)
            if saved != name:
                return None
            source, mask = masked(rhs.right)
        if source and mask in (255, 65535, 4294967295, MASK) and keep == MASK ^ mask:
            return f'Store the low {mask.bit_length()} bits of the original {source} at {address(p, name)}.'
    if call(rhs) in ('udiv', 'urem') and len(rhs.args) == 2 and all(map(old, rhs.args)):
        a, b = map(old, rhs.args)
        result = 'quotient' if call(rhs) == 'udiv' else 'remainder'
        return f'Divide the original {a} by the original {b} as unsigned integers. Put the {result} in {name}.'
    if name == 'taken' and isinstance(rhs, ast.Constant) and rhs.value in (0, 1):
        return 'Take the branch.' if rhs.value else 'Fall through without branching.'
    if name == 'size' and isinstance(rhs, ast.Constant):
        return f'Emit exactly {rhs.value} byte' + ('.' if rhs.value == 1 else 's.')
    if source and mask == MASK:
        return f'Set {name} to the original value of {source}.'
    if isinstance(rhs, ast.BinOp) and old(rhs.left) and old(rhs.right):
        op = {ast.Add: 'sum', ast.Mult: 'product', ast.Sub: 'difference',
              ast.BitAnd: 'bitwise AND', ast.BitOr: 'bitwise OR', ast.BitXor: 'bitwise XOR'}.get(type(rhs.op))
        if op:
            return f'Set {name} to the 64-bit {op} of the original {old(rhs.left)} and {old(rhs.right)}.'
    return None


def explain(p):
    lines, preserved, other = [], [], []
    if p.assume:
        lines.append('Use only inputs satisfying ' + join([ast.unparse(e) for e in p.assume]) + '.')
    if p.trap:
        lines.append(f'Expect a {p.trap} trap instead of a normal result.')
    if p.encoding:
        lines.append(f'Check for these exact bytes: {p.encoding.hex(" ")}.')
    if p.oracle:
        lines.append('Compare the emitted instruction with LLVM for the same operands.')
    for e in p.ensure:
        if call(e) in ('lanes', 'result') and len(e.args) == 2:
            model = e.args[0].value
            width = ast.unparse(e.args[1])
            if call(e) == 'lanes':
                lines.append(f'Check the destination vector against the {model} model using {width}-bit lanes.')
            else:
                lines.append(f'Compare the result with the {model} model at {width} bits.')
            continue
        if isinstance(e, ast.Compare) and len(e.ops) == 1 and isinstance(e.ops[0], ast.Eq):
            lhs, rhs = e.left, e.comparators[0]
            if isinstance(lhs, ast.Name):
                if old(rhs) == lhs.id:
                    preserved.append(lhs.id)
                    continue
                if p.oracle and (lhs.id, ast.unparse(rhs)) in (('little','reference'), ('size','reference_size')):
                    continue
                sentence = assignment(p, lhs.id, rhs)
                if sentence:
                    lines.append(sentence)
                    continue
            if isinstance(rhs, ast.Constant) and rhs.value == 1:
                formats = {'wasm_bytes': 'WebAssembly bytes', 'air_records': 'AIR bitcode records',
                           'uleb_fields': 'unsigned LEB128 fields'}
                if call(lhs) in formats:
                    lines.append(f'Check the {formats[call(lhs)]} against the specified values in the contract.')
                    continue
        other.append(ast.unparse(e))
    if sum(map(len, other)) > 160:
        count = len(other)
        unit = 'condition' if count == 1 else 'conditions'
        scope = 'encoded fields' if p.target == 'bytes' else 'output values'
        lines.append(f'Check the {scope} against {count} {unit} in the contract.')
        if any('old(' in v for v in other):
            lines.append('The old(…) expressions refer to inputs before execution.')
    elif other:
        prefix = 'Using old(…) for values before execution, require ' if any('old(' in s for s in other) else 'Check that '
        lines.append(prefix + join(other) + '.')
    if preserved:
        items = [name for name in preserved if name not in p.words]
        items.extend('the word at ' + address(p, w) for w in p.words[1:-1] if w in preserved)
        if p.memory and all(w in preserved for w in (p.words[0], p.words[-1])):
            items.append('both neighboring guard words')
        if items:
            lines.append('Keep ' + join(items) + ' unchanged.')
    return lines
