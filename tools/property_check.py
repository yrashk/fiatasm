#!/usr/bin/env python3
"""Run source properties through Fiat, QEMU, the C meaning engine and Z3."""
import argparse
import ast
import ctypes as ct
from dataclasses import dataclass, field, replace
import functools
import itertools
import json
import operator
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

try:
    import z3
    import property_words
except ModuleNotFoundError as error:
    if error.name != 'z3' or __name__ == '__main__':
        raise
    z3 = None  # Offline site builds only generate inputs.
import means as mn
import property_report
import property_fp
import property_runtime as runtime

ROOT = Path(mn.ROOT)
QEMU = {'x64': 'qemu-x86_64', 'a64': 'qemu-aarch64', 'rv64': 'qemu-riscv64'}
TRAPS = {'x64': {'divide': signal.SIGFPE, 'illegal': signal.SIGILL},
         'a64': {'illegal': signal.SIGILL, 'brk': signal.SIGTRAP},
         'rv64': {'ebreak': signal.SIGTRAP}}
for signals in TRAPS.values():
    signals['segv'] = signal.SIGSEGV
LLVM_TARGET = {'a64-simd': 'a64', 'a64-ext': 'a64', 'rv64-vec': 'rv64',
               'x64-ext': 'x64', 'x64-sse': 'x64', 'x64-avx512': 'x64'}
GPR = {'reg': 'rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15'.split(),
       'reg32': 'eax ecx edx ebx esp ebp esi edi r8d r9d r10d r11d r12d r13d r14d r15d'.split()}
WORD = ct.c_uint64
MASK = mn.M


@dataclass
class Property:
    path: Path
    name: str
    target: str
    line: int = 0
    inputs: list = field(default_factory=list)
    assume: list = field(default_factory=list)
    when: list = field(default_factory=list)
    ensure: list = field(default_factory=list)
    memory: str = ''
    offset: int | str = 0
    branch: str = ''
    via: str = ''
    encoding: bytes = b''
    oracle: str = ''
    relative: str = ''
    page: bool = False
    trap: str = ''
    operands: dict = field(default_factory=dict)
    pair: bool = False
    prove_lanes: bool = False
    word_model: str = ""

    @property
    def stack(self):
        return self.memory == {'x64': 'rsp', 'rv64': 'x2', 'a64': 'sp'}.get(self.arch)

    @property
    def words(self):
        if not self.memory:
            return []
        return ['mem0', 'mem1', 'mem2', 'mem3'] if self.pair else ['mem0', 'mem1', 'mem2']

    @property
    def registers(self):
        return self.inputs + ([self.memory] if self.memory else [])

    def add_operands(self, value):
        """One domain per line. Names on the same line vary together."""
        names, sep, values = value.partition(' in ')
        group = tuple(name.strip() for name in names.split(','))
        if (not sep or not all(re.fullmatch(r'[A-Za-z_]\w*', n) for n in group)
                or len(set(group)) != len(group) or any(set(group) & set(old) for old in self.operands)):
            raise ValueError('expected distinct @operand names followed by in')
        row = r'-?\w+' if len(group) == 1 else r'\(' + r', *'.join([r'-?\w+'] * len(group)) + r'\)'
        if not re.fullmatch(row + '(?:, *' + row + ')*', values):
            raise ValueError('expected one value per @operand name in each row')
        self.operands[group] = [tuple(re.findall(r'-?\w+', v)) for v in re.findall(row, values)]

    def variants(self):
        if not self.operands:
            yield self
            return
        for rows in itertools.product(*self.operands.values()):
            choices = tuple(itertools.chain.from_iterable(rows))
            bindings = dict(zip(itertools.chain.from_iterable(self.operands), choices, strict=True))
            def expand(text):
                return re.sub(r'\b\w+\b', lambda m: bindings.get(m[0], m[0]), text)
            def expressions(nodes):
                return [ast.parse(expand(ast.unparse(e)), mode='eval').body for e in nodes]
            yield replace(self, name=self.name + '__' + '_'.join(choices),
                          inputs=list(dict.fromkeys(map(expand, self.inputs))),
                          assume=expressions(self.assume), when=list(map(expand, self.when)),
                          ensure=expressions(self.ensure), memory=expand(self.memory),
                          offset=int(expand(str(self.offset)),0), operands={})

    @property
    def key(self):
        return f'{self.path.stem}.{self.name}'

    @property
    def overlay(self):
        return self.target.removeprefix('cpu-').startswith('opt-')

    @property
    def arch(self):
        return self.target.removeprefix('concrete-').removeprefix('cpu-').removeprefix('opt-')

    @property
    def libdir(self):
        return self.path.parent.parent if self.path.parent.name == 'gen' else self.path.parent

    @property
    def libraries(self):
        # Keep execution and symbolic binding on the same library tree, including
        # isolated copies used for planted faults.
        base = self.libdir / f'lira-{self.arch}.fi'
        if self.overlay or self.path.stem in (self.arch, base.stem, f'{self.arch}-ext'):
            return [base]
        return [base, self.path]


def frame_conditions(prop):
    """Declared registers and memory stay unchanged unless observed as outputs."""
    if prop.trap or prop.target == 'bytes' or prop.target in runtime.TARGETS:
        return prop

    def outputs(node):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'old':
            return
        if isinstance(node, ast.Name):
            yield node.id
        for child in ast.iter_child_nodes(node):
            yield from outputs(child)

    observed = {r for e in prop.ensure for r in outputs(e)}
    preserved = [ast.parse(f'{r} == old({r})', mode='eval').body
                 for r in prop.registers + prop.words if r not in observed]
    return replace(prop, ensure=prop.ensure + preserved)


def declarations(path):
    """Annotations attach to the next rule, just like @tested."""
    pending = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        code = line.split(';', 1)[0].strip()
        if not code:
            continue
        tag, *words = code.split()
        if tag == '@property':
            if len(words) not in (1, 2) or not re.fullmatch(r'[A-Za-z_]\w*', words[0]):
                raise ValueError(f'{path}:{n}: expected @property NAME [TARGET]')
            default_target = path.stem[:-4] if path.stem.endswith('-ext') and path.stem[:-4] in ('x64', 'a64', 'rv64', 'wasm', 'ebpf') else path.stem
            pending.append(Property(path, words[0], words[1] if len(words) == 2 else default_target))
        elif tag in ('@prove', '@given', '@assume', '@when', '@ensure', '@memory', '@relative', '@encoding', '@oracle', '@exit', '@trap', '@operand', '@setup'):
            if not pending or not words:
                raise ValueError(f'{path}:{n}: misplaced or empty {tag}')
            prop = pending[-1]
            value = ' '.join(words)
            if tag == '@prove':
                if len(words)==2 and words[0]=='words' and not prop.word_model and prop.target in (
                        'neon','avx','merge','sve','rvv','rvx','rvi'):
                    prop.word_model = words[1]
                    continue
                if prop.prove_lanes or value != 'lanes' or prop.target not in ('neon','sse'):
                    raise ValueError('expected @prove lanes on NEON or SSE')
                prop.prove_lanes = True
            elif tag == '@memory':
                if words[-1] == 'pair':
                    prop.pair = True
                    words.pop()
                if prop.memory or len(words) not in (1, 2):
                    raise ValueError('expected @memory BASE [OFFSET]')
                prop.memory = words[0]
                if len(words) == 2:
                    prop.offset = words[1] if any(words[1] in group for group in prop.operands) else int(words[1], 0)
                for guard in ('mem0', prop.words[-1]):
                    prop.ensure.append(ast.parse(f'{guard} == old({guard})', mode='eval').body)
            elif tag == '@operand':
                prop.add_operands(value)
            elif tag == '@setup':
                if prop.when or prop.arch != 'x64' or value not in ('cf = 0', 'cf = 1'):
                    raise ValueError('expected x64 carry setup before @when')
                prop.when.append('stc' if value.endswith('1') else 'clc')
            elif tag == '@relative':
                if prop.relative or len(words) > 2 or words[1:] not in ([], ['page']):
                    raise ValueError('expected @relative REGISTER [page]')
                prop.relative = words[0]
                prop.page = len(words) == 2
            elif tag == '@oracle':
                if (prop.oracle or path.stem not in LLVM_TARGET or len(words) < 2
                        or words[0] != 'llvm-' + LLVM_TARGET[path.stem]):
                    raise ValueError('expected one matching LLVM oracle')
                prop.oracle = ' '.join(words[1:])
            elif tag == '@encoding':
                if prop.encoding or not re.fullmatch(r'(?:[0-9a-fA-F]{2})+', value):
                    raise ValueError('expected one hexadecimal byte string')
                prop.encoding = bytes.fromhex(value)
            elif tag == '@exit' and words[:2] == ['always', 'via'] and len(words) == 3:
                if words[2] not in {'a64': ('x16', 'x30'), 'rv64': ('x5',)}.get(prop.arch, ()):
                    raise ValueError('indirect exit needs a dedicated target register')
                prop.branch, prop.via = 'always', words[2]
            elif tag == '@exit' and value in ('taken', 'always'):
                prop.branch = value
            elif tag == '@trap' and value in TRAPS.get(prop.arch, {}):
                prop.trap = value
            elif tag in ('@exit', '@trap'):
                raise ValueError(f'unsupported {tag} {value} on {prop.arch}')
            elif tag == '@given':
                prop.inputs.extend(x.strip() for x in value.split(','))
            elif tag == '@when':
                prop.when.append(value)
            else:
                getattr(prop, tag[1:]).append(ast.parse(value, mode='eval').body)
        elif pending and not tag.startswith('@'):
            for prop in pending:
                if tag != 'rule' or not ((prop.inputs or prop.target == 'bytes') and prop.when and (prop.ensure or prop.trap)):
                    raise ValueError(f'{prop.key}: need inputs, operation, assertion and attached rule')
                prop.line = n
                if prop.trap == 'segv':
                    if prop.target != 'cpu-' + prop.arch or prop.memory or prop.branch:
                        raise ValueError('segv requires a CPU-only property without a mapped fixture')
                elif (prop.memory or prop.branch or prop.trap) and prop.target not in (
                        prop.arch, 'concrete-' + prop.arch, 'opt-' + prop.arch):
                    raise ValueError('memory, branch and trap checks require native meanings')
                if prop.oracle and (prop.target != 'bytes' or len(prop.when) != 1):
                    raise ValueError('LLVM oracle requires a single native byte property')
                if prop.relative and (prop.relative not in prop.inputs or prop.memory or prop.trap
                                      or prop.target != prop.arch or len(prop.when) != 1
                                      or (prop.page and prop.arch != 'a64')):
                    raise ValueError('@relative needs one native operation and a declared output')
                if prop.encoding and (prop.target != prop.arch or len(prop.when) != 1 or prop.branch):
                    raise ValueError('@encoding needs one straight-line native instruction')
                if prop.branch and not any(isinstance(x, ast.Name) and x.id == 'taken'
                                           for e in prop.ensure for x in ast.walk(e)):
                    raise ValueError('branch must assert its exit')
                if prop.memory and (len(prop.ensure) == 2 or prop.branch):
                    raise ValueError('memory needs an explicit postcondition and straight-line code')
                if prop.trap and (prop.ensure or prop.branch or len(prop.when) != 1):
                    raise ValueError('expected one trapping operation and no post-state')
                if prop.branch and not prop.via and not re.search(r'\btaken(?: - \$)?$', prop.when[-1]):
                    raise ValueError('the last operation must branch to taken')
                for variant in prop.variants():
                    yield frame_conditions(variant)
            pending.clear()
    if pending:
        raise ValueError(f'{path}: property without a rule')


# A small expression tree with identical unsigned word operations on integers and
# Z3 bit vectors. Never evaluate source strings as Python.
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.BitXor: operator.xor}
CMPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne}
if z3:
    CMPS.update({ast.Lt: z3.ULT,
        ast.LtE: z3.ULE, ast.Gt: z3.UGT, ast.GtE: z3.UGE})


@functools.lru_cache(maxsize=1)
def spirv_opcodes():
    source = ROOT / 'third_party/isa-specs/spirv/spirv.core.grammar.json'
    return {ins['opname']: ins['opcode'] for ins in json.loads(source.read_text())['instructions']}


@functools.lru_cache(maxsize=1)
def wasm_opcodes():
    rows = (ROOT / 'tools/wasm_reference.txt').read_text().splitlines()
    return {name: bytes.fromhex(code) for name, code in
            (line.split() for line in rows if line and not line.startswith('#'))}


def air_records(words):
    """Encode LLVM unabbreviated records with VBR6 fields and 32-bit padding."""
    bits = position = 0
    while words:
        code, count = words[:2]
        fields, words = words[:2+count], words[2+count:]
        if len(fields) != count + 2:
            raise ValueError('wrong number of AIR operands')
        bits |= 3 << position
        position += 8
        for field in fields:
            while True:
                field, digit = divmod(field, 32)
                bits |= (digit | (32 if field else 0)) << position
                position += 6
                if not field:
                    break
    return bits.to_bytes(4*((position+31)//32), 'little')


def wasm_bytes(op, args):
    data = bytearray(wasm_opcodes()[op])
    for v in args:
        if op in ('f32.const', 'f64.const', 'v128.const'):
            data.extend(v.to_bytes(4 if op == 'f32.const' else 8, 'little'))
        else:
            # All selected nonconstant operands are unsigned LEBs or single
            # byte lane/type indices below 128, where both formats coincide.
            data.extend(uleb_fields([v]))
    return data


def uleb_fields(values):
    data = bytearray()
    for v in values:
        while v >= 128:
            data.append(128 | (v & 127))
            v >>= 7
        data.append(v)
    return data


def expression(node, before, after, symbolic=False, defined=None, target=None, dest=1):
    def visit(x):
        if isinstance(x, ast.Name):
            return after[x.id]
        if isinstance(x, ast.Constant) and type(x.value) is int:
            return z3.BitVecVal(x.value, 64) if symbolic else x.value & MASK
        if isinstance(x, ast.UnaryOp) and isinstance(x.op, ast.USub):
            return -visit(x.operand) & MASK
        if isinstance(x, ast.BinOp) and type(x.op) in OPS:
            return OPS[type(x.op)](visit(x.left), visit(x.right)) & MASK
        if isinstance(x, ast.BinOp) and isinstance(x.op, (ast.LShift, ast.RShift)):
            a, b = visit(x.left), visit(x.right) & 63
            if isinstance(x.op, ast.LShift):
                return (a << b) & MASK
            return z3.LShR(a, b) if symbolic else a >> b
        if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and not x.keywords:
            if x.func.id == 'result' and target in runtime.VM:
                return runtime.property_vm.check(target, x.args[0].value, visit(x.args[1]), before, after)
            if x.func.id == 'lanes' and target in runtime.TARGETS:
                return runtime.lanes(target, x.args[0].value, visit(x.args[1]), before, after, dest)
            if x.func.id == 'uleb_fields':
                return int(after['_data'] == uleb_fields(map(visit, x.args)))
            if x.func.id == 'air_records':
                return int(after['_data'] == air_records(list(map(visit, x.args))))
            if x.func.id in ('spirv_opcode', 'wasm_bytes') and x.args:
                if symbolic or not isinstance(x.args[0], ast.Constant) or not isinstance(x.args[0].value, str):
                    raise ValueError('expected a literal instruction name in a byte property')
                op = x.args[0].value
                if x.func.id == 'spirv_opcode':
                    return spirv_opcodes()[op]
                return int(after['_data'] == wasm_bytes(op, map(visit, x.args[1:])))
            if x.func.id in ('high_product', 'polynomial', 'crc'):
                if symbolic:
                    raise ValueError('sampled arithmetic requires concrete properties')
                a, b, *params = map(visit, x.args)
                if x.func.id == 'high_product':
                    sa, sb = params
                    return (((mn.sg(a) if sa else a) * (mn.sg(b) if sb else b)) >> 64) & MASK
                if x.func.id == 'polynomial':
                    product = 0
                    for i in range(64):
                        if b & (1 << i):
                            product ^= a << i
                    return (product >> params[0]) & MASK
                bits, poly = params
                acc = a & 0xffffffff
                for i in range(bits):
                    acc = (acc >> 1) ^ (poly if (acc ^ (b >> i)) & 1 else 0)
                return acc
            if x.func.id.startswith('fp_'):
                if symbolic:
                    raise ValueError('numerical FP helpers require concrete properties')
                args = list(map(visit, x.args))
                return property_fp.evaluate(x.func.id[3:], *args)
            if x.func.id == 'old' and len(x.args) == 1 and isinstance(x.args[0], ast.Name):
                return before[x.args[0].id]
            if x.func.id in ('byte', 'word', 'uleb_at', 'sleb_at') and len(x.args) == 1:
                data = after['_data']
                offset = visit(x.args[0])
                fn = x.func.id
                if fn in ('byte', 'word'):
                    width = 1 if fn == 'byte' else 4
                    if offset + width > len(data):
                        return -1
                    return int.from_bytes(data[offset:offset+width], 'little')
                return decode_leb(data[offset:], fn == 'sleb_at')
            if x.func.id == 'select' and len(x.args) == 3:
                c, a, b = map(visit, x.args)
                return z3.If(c != 0, a, b) if symbolic else (a if c else b)
            if x.func.id in ('clz', 'ctz', 'bswap', 'reverse', 'popcount') and len(x.args) == 1:
                a = visit(x.args[0])
                fn = x.func.id
                if fn in ('bswap', 'reverse'):
                    step = 8 if fn == 'bswap' else 1
                    if symbolic:
                        return z3.Concat(*[z3.Extract(i+step-1, i, a) for i in range(0, 64, step)])
                    return sum(((a >> i) & ((1 << step)-1)) << (64-step-i) for i in range(0, 64, step))
                if fn == 'popcount':
                    if symbolic:
                        return sum(z3.ZeroExt(63, z3.Extract(i, i, a)) for i in range(64))
                    return a.bit_count()
                if symbolic:
                    n = z3.BitVecVal(64, 64)
                    for i in reversed(range(64)):
                        bit = i if fn == 'ctz' else 63-i
                        n = z3.If(z3.Extract(bit, bit, a) == 1, z3.BitVecVal(i, 64), n)
                    return n
                return (a & -a).bit_length()-1 if fn == 'ctz' and a else 64-a.bit_length()
            if x.func.id in ('slt', 'sltu', 'asr') and len(x.args) == 2:
                a, b = map(visit, x.args)
                if x.func.id == 'asr':
                    return (a >> (b & 63)) if symbolic else (mn.sg(a) >> (b & 63)) & MASK
                if symbolic:
                    cond = a < b if x.func.id == 'slt' else z3.ULT(a, b)
                    return z3.If(cond, z3.BitVecVal(1, 64), z3.BitVecVal(0, 64))
                return int(mn.sg(a) < mn.sg(b) if x.func.id == 'slt' else a < b)
            if x.func.id in ('sdiv', 'srem') and len(x.args) == 2:
                a, b = map(visit, x.args)
                if symbolic:
                    defined.append(b != 0)
                    return a / b if x.func.id == 'sdiv' else z3.SRem(a, b)
                a, b = mn.sg(a), mn.sg(b)
                q = abs(a) // abs(b)
                if (a < 0) != (b < 0):
                    q = -q
                return (q if x.func.id == 'sdiv' else a - b * q) & MASK
            if x.func.id in ('udiv', 'urem') and len(x.args) == 2:
                a, b = map(visit, x.args)
                if symbolic:
                    defined.append(b != 0)
                    # Use the same remainder identity as the symbolic meaning engine.
                    q = z3.UDiv(a, b)
                    return q if x.func.id == "udiv" else a - q * b
                return a // b if x.func.id == 'udiv' else a % b
        raise ValueError(f'unsupported property expression {ast.unparse(x)}')

    if target in runtime.TARGETS and isinstance(node, ast.Call):
        return visit(node)
    if not isinstance(node, ast.Compare) or len(node.ops) != 1:
        raise ValueError('a property predicate needs one comparison')
    op = type(node.ops[0])
    a, b = visit(node.left), visit(node.comparators[0])
    if not symbolic and op in (ast.Lt, ast.LtE, ast.Gt, ast.GtE):
        return {ast.Lt: a < b, ast.LtE: a <= b, ast.Gt: a > b, ast.GtE: a >= b}[op]
    return CMPS[op](a, b)


def domains(names, widths, assumptions):
    """Recognize independent unsigned intervals and power-of-two alignment.
    The original predicates remain authoritative for every proposed row.
    """
    bounds = {name: [0, (1 << w) - 1, 1] for name, w in zip(names, widths)}

    def literal(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value & MASK
        return None

    for expr in assumptions:
        if not isinstance(expr, ast.Compare) or len(expr.ops) != 1:
            continue
        left, right = expr.left, expr.comparators[0]
        op = type(expr.ops[0])
        if literal(left) is not None:
            left, right = right, left
            op = {ast.Lt: ast.Gt, ast.LtE: ast.GtE, ast.Gt: ast.Lt, ast.GtE: ast.LtE}.get(op, op)
        value = literal(right)
        if value is None:
            continue
        if op is ast.Eq and value == 0 and isinstance(left, ast.BinOp) and isinstance(left.op, ast.BitAnd):
            name, mask = left.left, literal(left.right)
            if mask is not None and mask & (mask + 1) == 0 and isinstance(name, ast.Name) and name.id in bounds:
                bounds[name.id][2] = max(bounds[name.id][2], mask + 1)
        elif isinstance(left, ast.Name) and left.id in bounds:
            bound = bounds[left.id]
            if op in (ast.Gt, ast.GtE, ast.Eq):
                bound[0] = max(bound[0], value + (op is ast.Gt))
            if op in (ast.Lt, ast.LtE, ast.Eq):
                bound[1] = min(bound[1], value - (op is ast.Lt))

    result = {}
    for i, (name, width) in enumerate(zip(names, widths)):
        low, high, step = bounds[name]
        first = (low + step - 1) // step * step
        if first > high:
            raise ValueError('unsatisfiable assumptions')
        if first or high < (1 << width) - 1 or step != 1:
            last_index = (high - first) // step
            result[i] = first, step if last_index else 1, last_index
    return result


class Choices:
    """One bounded, LSB-first stream per example. No state crosses a replay."""
    def __init__(self, seed, widths, floating=False, bounds=None):
        self.lib = ct.CDLL(str(ROOT / 'build/prop_choices.so'))
        self.lib.prop_edges.argtypes = [ct.c_uint, ct.c_uint, ct.POINTER(WORD), ct.c_int]
        self.lib.prop_edges.restype = None
        self.lib.prop_fill.argtypes = [ct.POINTER(WORD), ct.c_char_p, ct.c_size_t]
        self.lib.prop_fill.restype = None
        self.lib.prop_decode.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_char_p, ct.c_uint, ct.POINTER(WORD)]
        self.lib.prop_decode.restype = ct.c_size_t
        self.lib.prop_smaller.argtypes = [WORD, ct.c_uint]
        self.lib.prop_smaller.restype = WORD
        self.lib.prop_bounded.argtypes = [WORD, WORD, WORD, WORD]
        self.lib.prop_bounded.restype = WORD
        self.bounds = bounds or {}
        self.seed = WORD(seed)
        self.floating = floating
        self.widths = bytes(widths)
        self.capacity = (sum(widths) + 2 * len(widths) + 7) // 8
        self.streams = {}

    def encode(self, values):
        # Edge rows, solver witnesses and shrunk words also have a replay tape.
        bits = pos = 0
        for v, w in zip(values, self.widths):
            v &= (1 << w) - 1
            tag = 0 if not v else 1 if v < 64 else 3
            bits |= (tag | v << 2) << pos
            pos += 2 + (w if tag == 3 else 6 if tag else 0)
        return bits.to_bytes((pos + 7) // 8, 'little')

    def decode(self, data, strict=True):
        out = (WORD * len(self.widths))()
        used = self.lib.prop_decode(data, len(data), self.widths, len(out), out)
        if not used:
            raise ValueError('truncated choice stream')
        raw = int.from_bytes(data, 'little')
        tape = (raw & ((1 << used) - 1)).to_bytes((used + 7) // 8, 'little')
        if strict and tape != data:
            raise ValueError('trailing choice data or nonzero padding')
        return tuple(out), tape

    def bounded(self, values, tape, row=None):
        # Replay is literal. Record the mapped words whenever a draw changes.
        if not self.bounds:
            return values, tape
        mapped = list(values)
        for i, (first, step, last) in self.bounds.items():
            if row in (0, 1):
                mapped[i] = first + row * last * step
            else:
                mapped[i] = self.lib.prop_bounded(values[i], first, step, last)
        mapped = tuple(mapped)
        return (mapped, self.encode(mapped)) if mapped != values else (values, tape)

    def draw(self, row):
        if row < (17 if self.floating else 7) or row % 3 == 0:
            out = (WORD * len(self.widths))()
            self.lib.prop_edges(row, len(out), out, self.floating)
            data = self.encode(out)
        else:
            buf = ct.create_string_buffer(self.capacity)
            self.lib.prop_fill(ct.byref(self.seed), buf, self.capacity)
            data = buf.raw
        values, tape = self.decode(data, strict=False)
        values, tape = self.bounded(values, tape, row)
        self.streams.setdefault(values, tape)
        return values

    def smaller(self, values):
        seen = {values}
        tape = self.streams.get(values, self.encode(values))
        # Delete contiguous ranges. Re-reading the suffix can change subsequent
        # choices and their widths. Pad an exhausted candidate with zero draws.
        size = len(tape)
        while size:
            for start in range(0, len(tape), size):
                data = tape[:start] + tape[start+size:]
                row, trimmed = self.decode(data.ljust(self.capacity, b'\0'), strict=False)
                row, trimmed = self.bounded(row, trimmed)
                if row not in seen and sum(row) < sum(values):
                    seen.add(row)
                    self.streams[row] = trimmed
                    yield row
            size //= 2
        for i, v in enumerate(values):
            first, stride, _ = self.bounds.get(i, (0, 1, MASK))
            for step in range(68):
                x = first + stride * self.lib.prop_smaller((v - first) // stride, step)
                row = values[:i] + (x,) + values[i+1:]
                if row not in seen:
                    seen.add(row)
                    self.streams[row] = self.encode(row)
                    yield row


def solve(solver):
    result = solver.check()
    if result == z3.unknown:
        raise ValueError('Z3 unknown: ' + solver.reason_unknown())
    return result


def parse_term(text, decls, boolean=False):
    # Read the same SMT-LIB terms used by tools/prove.py.
    for name in re.findall(r'\bundef_\d+\b', text):
        decls.setdefault(name, z3.BitVec(name, 64))
    stmt = text if boolean else f'(= {text} #x0000000000000000)'
    term = z3.parse_smt2_string(f'(assert {stmt})', decls=decls)[0]
    return term if boolean else term.arg(0)


# Match the lifetime of the immutable library snapshots in means._server.
library = functools.lru_cache(maxsize=8)(mn.Lib)


def lane_reference(op, width, lhs, rhs):
    """Use lane-width bit vectors. Arithmetic wraps without software masks."""
    if op.startswith('low64_'):
        low = lane_reference(op[6:], width, z3.Extract(63,0,lhs), z3.Extract(63,0,rhs))
        return z3.ZeroExt(64, low)
    w = width
    def split(v):
        return [z3.Extract(i+w-1, i, v) for i in range(0,v.size(),w)]
    xs, ys = split(lhs), split(rhs)
    if op.startswith(('zip','uzp','trn')):
        half = int(op[-1])-1
        def weave(a,b):
            return [v for pair in zip(a,b) for v in pair]
        n = len(xs)
        result = {'zip': weave(xs,ys)[half*n:(half+1)*n],
                  'uzp': (xs+ys)[half::2],
                  'trn': weave(xs[half::2],ys[half::2])}[op[:3]]
        return z3.Concat(*reversed(result))
    if op in ('addp','sminp','smaxp','uminp','umaxp'):
        xs,ys = (xs+ys)[::2], (xs+ys)[1::2]
        op = op[:-1]

    def lane(a,b):
        if op in ('sqadd','sqsub','uqadd','uqsub'):
            signed = op.startswith('s')
            extend = z3.SignExt if signed else z3.ZeroExt
            x,y = extend(2,a),extend(2,b)
            v = x+y if op.endswith('add') else x-y
            lo = -(1 << (w-1)) if signed else 0
            hi = lo + (1 << w)-1
            return z3.Extract(w-1,0,z3.If(v < lo,lo,z3.If(v > hi,hi,v)))
        if op in ('shadd','uhadd','shsub','uhsub','urhadd','srhadd'):
            extend = z3.SignExt if op.startswith('s') else z3.ZeroExt
            x,y = extend(1,a),extend(1,b)
            v = x-y if op.endswith('sub') else x+y+int(op[1]=='r')
            return z3.Extract(w,1,v)
        if op in ('smin','smax','umin','umax','sabd','uabd'):
            lt = a < b if op.startswith('s') else z3.ULT(a,b)
            lo,hi = z3.If(lt,a,b),z3.If(lt,b,a)
            return hi-lo if op.endswith('abd') else lo if op.endswith('min') else hi
        if op in ('smulh','umulh'):
            extend = z3.SignExt if op == 'smulh' else z3.ZeroExt
            return z3.Extract(2*w-1,w,extend(w,a)*extend(w,b))
        if op.startswith('cm'):
            cond = {'cmeq':a==b, 'cmge':a>=b, 'cmgt':a>b, 'cmhs':z3.UGE(a,b),
                    'cmhi':z3.UGT(a,b), 'cmtst':(a&b)!=0}[op]
            return z3.If(cond,z3.BitVecVal(-1,w),z3.BitVecVal(0,w))
        return {'add':a+b, 'sub':a-b, 'subr':b-a, 'mul':a*b, 'and':a&b, 'eor':a^b,
                'orr':a|b, 'orn':a|~b, 'bic':a&~b, 'andn':~a&b}[op]
    return z3.Concat(*(lane(a,b) for a,b in reversed(list(zip(xs,ys)))))


def resize_reference(op, w, a, b, dest):
    """Element-wise ISA semantics, independent of the mask-based transfer."""
    length, op = op.split('_')
    n = (64 if length == 'short' else 128) // w
    old = {1:a, 2:b, 3:~a}[dest]

    def lane(x, i, size=w):
        return z3.Extract((i+1)*size-1, i*size, x)

    def join(xs):
        return xs[0] if len(xs) == 1 else z3.Concat(*reversed(xs))

    if op.startswith(('trn','zip','uzp')):
        first = int(op[-1])-1
        if op.startswith('uzp'):
            xs = [lane(v,i) for v in (a,b) for i in range(first,n,2)]
        else:
            indices = range(first,n,2) if op.startswith('trn') else range(first*n//2,(first+1)*n//2)
            xs = [lane(v,i) for i in indices for v in (a,b)]
        return z3.ZeroExt(64, join(xs))

    upper = op.endswith('2')
    name = op.removesuffix('2')
    if name.endswith(('xtn','xtun','hn')):
        xs = []
        for i in range(64//w):
            x, y = lane(a,i,2*w), lane(b,i,2*w)
            if name.endswith('hn'):
                value = x-y if 'sub' in name else x+y
                if name.startswith('r'):
                    value += 1 << (w-1)
                xs.append(z3.Extract(2*w-1,w,value))
                continue
            if name == 'uqxtn':
                y = z3.If(z3.UGT(y, (1<<w)-1), (1<<w)-1, y)
            elif name != 'xtn':
                lo,hi = (-(1<<(w-1)), (1<<(w-1))-1) if name == 'sqxtn' else (0, (1<<w)-1)
                y = z3.If(y < lo, lo, z3.If(y > hi, hi, y))
            xs.append(lane(y,0))
        return z3.Concat(join(xs), lane(old,0,64)) if upper else z3.ZeroExt(64,join(xs))

    def wide(v,i):
        extend = z3.SignExt if name.startswith('s') else z3.ZeroExt
        return extend(w//2, lane(v,i,w//2))

    xs = []
    for i in range(n):
        idx = i+n if upper else i
        x, y = wide(a,idx), wide(b,idx)
        if name.endswith('lp'):
            value = wide(b,2*i) + wide(b,2*i+1)
        elif name[1:] in ('abdl','abal'):
            value = z3.If(x-y < 0, y-x, x-y)
        elif name[1:] in ('mull','mlal','mlsl'):
            value = x*y
        else:
            if name.endswith('w'):
                x = lane(a,i)
            value = x-y if 'sub' in name else x+y
        if name[1:] in ('adalp','abal','mlal'):
            value = lane(old,i) + value
        if name.endswith('mlsl'):
            value = lane(old,i) - value
        xs.append(value)
    return z3.ZeroExt(128-n*w,join(xs))


class WordModel:
    """Prove a packed model at the fixture width, then check it against QEMU."""
    def __init__(self, p):
        self.p = p
        self.n = len(p.inputs)//2
        self.bits = self.n*64
        self.op,self.w = (node.value for node in p.ensure[0].args)
        if p.target == 'neon':
            # Never interpret a misspelled model as signed addition.
            valid = (r'(?:short_(?:zip[12]|uzp[12]|trn[12])'
                     r'|(?:full|short)_[su]a(?:dd|da)lp'
                     r'|full_[su](?:add[wl]|sub[wl]|mull|ml[as]l|ab[ad]l)2?'
                     r'|short_(?:(?:[su]q)?xtn|sqxtun|r?(?:add|sub)hn)'
                     r'|full_(?:(?:[su]q)?xtn|sqxtun|r?(?:add|sub)hn)2)')
            if self.bits != 128 or not all(re.fullmatch(valid, op) for op in (self.op, p.word_model)):
                raise ValueError('expected a NEON width-changing or shuffle model')

    def transfer(self, a, b, control):
        if self.p.target == 'neon':
            return property_words.resize(self.p.word_model,self.w,a,b,runtime.destination(self.p))
        return property_words.transfer(self.p.word_model,self.p.target,self.bits,self.w,a,b,control)

    def concrete(self, before):
        a,b = (runtime.unpack([before[f'{k}{i}'] for i in range(self.n)]) for k in 'ab')
        control = before.get('pred',before.get('vl',0))
        result = self.transfer(a,b,control)
        return {f'd{i}': (result >> (64*i)) & MASK for i in range(self.n)}

    def counterexample(self):
        n,w,bits,target = self.n,self.w,self.bits,self.p.target
        inputs = [z3.BitVec(name,64) for name in self.p.inputs]
        a = z3.Concat(*reversed(inputs[:n]))
        b = z3.Concat(*reversed(inputs[n:2*n]))
        control = z3.ZeroExt(bits-64,inputs[-1]) if len(inputs)>2*n else 0
        actual = self.transfer(a,b,control)
        if target in ('rvi','rvx'):
            scalar = z3.BitVecVal(7,w) if target=='rvi' else z3.Extract(w-1,0,b)
            b = z3.RepeatBitVec(bits//w,scalar)
        reference = (resize_reference(self.op,w,a,b,runtime.destination(self.p))
                     if target == 'neon' else lane_reference(self.op,w,a,b))
        if target == 'merge' or target.startswith('rv'):
            lanes = []
            for i in range(0,bits,w):
                enabled = (z3.Extract(i//8,i//8,control)==1 if target=='merge'
                           else z3.UGT(control,i//w))
                lanes.append(z3.If(enabled,z3.Extract(i+w-1,i,reference),z3.Extract(i+w-1,i,a)))
            reference = z3.Concat(*reversed(lanes))
        # Prove each RVV element separately. Replicated scalar operands combined
        # with symbolic tail masks make even 64-bit comparisons costly under load.
        # Narrowing and widening also need only one lane per query.
        per_lane = target.startswith('rv') or target == 'neon'
        step = w if per_lane else 64
        solver = z3.SolverFor('QF_BV') if per_lane else z3.Solver()
        solver.set(timeout=10000 if per_lane else 5000)
        for i in range(0,bits,step):
            solver.push()
            hi = i+step-1
            solver.add(z3.Extract(hi,i,actual) != z3.Extract(hi,i,reference))
            if solve(solver) == z3.sat:
                return tuple(solver.model().eval(v,model_completion=True).as_long() for v in inputs)
            solver.pop()
        return None


class PackedMeanings:
    """Read both sources before writing a possibly overlapping destination."""
    def __init__(self, p):
        self.prop = p
        arch, self.files = {'neon': ('a64', ('freg','fregh')),
                            'sse': ('x64', ('xmm','xmmh'))}[p.target]
        self.lib = library(str(p.libdir / (arch+'.fi')), str(p.path))
        bound = self.lib.find(p.when[0])
        if not bound:
            raise ValueError(f'no packed meaning for {p.when[0]}')
        self.ir = self.lib.bind(*bound)
        self.dest = runtime.destination(p)
        self.slots = [(f,i) for i in (1,2) for f in self.files]

    def concrete(self, before):
        m = mn.Machine(self.lib)
        for (f,i), name in zip(self.slots, self.prop.inputs):
            m.R[f][i] = before[name]
        _, trap = m.run(self.ir, 0, 4)
        if trap:
            raise ValueError(f'packed meaning trapped: {trap}')
        return {f'd{i}':m.R[f][self.dest] for i,f in enumerate(self.files)}

    def counterexample(self):
        initial = mn.Smt(self.lib)
        words = [z3.BitVec(initial.get(f,i),64) for f,i in self.slots]
        decls = {str(v):v for v in words}
        op,width = (a.value for a in self.prop.ensure[0].args)
        expected = lane_reference(op,width,z3.Concat(words[1],words[0]),z3.Concat(words[3],words[2]))
        paths = initial.run(self.ir,0,4)
        if len(paths)!=1 or paths[0][0] or paths[0][3] or paths[0][1].undef_when:
            raise ValueError('packed proof requires a total straight-line meaning')
        final = paths[0][1]
        actual = z3.Concat(*(parse_term(final.term(final.get(f,self.dest)),decls) for f in reversed(self.files)))
        solver = z3.Solver()
        solver.set(timeout=5000)
        solver.add(actual != expected)
        if solve(solver) == z3.sat:
            model = solver.model()
            return tuple(model.eval(word,model_completion=True).as_long() for word in words)
        return None


class Meanings:
    def __init__(self, prop):
        self.prop = prop
        self.lib = library(*map(str, prop.libraries), str(prop.libdir / 'lira-means.fi'))
        self.regs = {r: self.lib.reg(r)[2] for r in prop.registers if r != 'sp' or not prop.stack}
        if len(set(self.regs.values())) != len(self.regs):
            raise ValueError('give each physical register once')
        self.via = self.lib.reg(prop.via)[2] if prop.via else None
        if self.via in self.regs.values():
            raise ValueError('target register overlaps an input')
        self.step = len(prop.encoding) or (4 if prop.branch and prop.arch == 'a64' else 1)
        self.program = []
        if prop.target.startswith('cpu-'):
            return
        for j, stmt in enumerate(prop.when):
            if prop.relative:
                stmt = re.sub(r'\borigin\b', '0', stmt)
            if prop.memory:
                stmt = re.sub(r'\bmem1\b', '16', stmt)
            if prop.branch:
                stmt = re.sub(r'\btaken(?: - \$)?$', '64', stmt)
            bound = self.lib.find(stmt, portable=prop.overlay)
            if not bound:
                raise ValueError(f'no meaning for {stmt}')
            ir = self.lib.bind(*bound)
            reads_pc = re.search(r"'(?:pc|pcn)'", repr(ir))
            writes_pc = "'wpc'" in repr(ir)
            if (writes_pc or (reads_pc and not prop.relative)) and not (
                    prop.encoding or (prop.branch and j == len(prop.when)-1)):
                raise ValueError('control transfer requires a final @exit')
            if re.search(r"'(?:load|store)'", repr(ir)) and not prop.memory:
                raise ValueError('memory access requires @memory')
            self.program.append(ir)

    def concrete(self, before):
        state = mn.Machine(self.lib)
        p = self.prop
        for r, i in self.regs.items():
            state.R['reg'][i] = before[r]
        if self.via is not None:
            state.R['reg'][self.via] = 64
        if p.memory == 'sp' and p.arch == 'a64':
            state.S['sp'] = before['sp']
        for i, word in enumerate(p.words):
            state.mem.store(8, 8 + i*8, before[word])
        state.mem.writes.clear()
        for ir in self.program:
            pc, trap = state.run(ir, 0, self.step)
            if trap:
                if trap == p.trap:
                    return {'trap': trap}
                raise ValueError(f'meaning trapped: {trap}')
        if p.encoding and pc != len(p.encoding):
            raise ValueError('unexpected fallthrough address')
        after = {r: state.R['reg'][i] for r, i in self.regs.items()}
        if p.memory == 'sp' and p.arch == 'a64':
            after['sp'] = state.S['sp']
        if p.branch:
            if pc not in (self.step, 64):
                raise ValueError('unexpected branch target')
            after['taken'] = int(pc == 64)
        if p.memory:
            if not (state.mem.reads | state.mem.writes) <= set(range(8, 8 + 8*len(p.words))):
                raise ValueError('meaning accessed memory outside the fixture')
            after.update({w: state.mem.load(8, 8 + i*8) for i, w in enumerate(p.words)})
        return after

    def counterexample(self):
        p = self.prop
        old = {r: z3.BitVec(f'init_r{i}', 64) for r, i in self.regs.items()}
        decls = {str(v): v for v in old.values()}
        initial = mn.Smt(self.lib)
        if self.via is not None:
            initial.regs['reg', self.via] = 64
        if p.memory:
            if p.memory == 'sp' and p.arch == 'a64':
                initial.scalars['sp'] = (16 - p.offset) & MASK
            else:
                initial.regs['reg', self.regs[p.memory]] = (16 - p.offset) & MASK
            old[p.memory] = z3.BitVecVal(16 - p.offset, 64)
            decls['init_mem'] = z3.Array('init_mem', z3.BitVecSort(64), z3.BitVecSort(8))
            for i, word in enumerate(p.words):
                old[word] = parse_term(initial.call('load', [8, 8 + i*8]), decls)
        solver = z3.Solver()
        solver.set(timeout=5000)
        for e in p.assume:
            if any(isinstance(x, ast.Call) for x in ast.walk(e)):
                raise ValueError('assumptions must compare inputs without calls')
            solver.add(expression(e, old, old, True))
        if solve(solver) == z3.unsat:
            raise ValueError('unsatisfiable assumptions')
        paths = [(initial, z3.BoolVal(True))]
        violations = []
        for ir in self.program:
            new = []
            for state, guard in paths:
                for cond, final, pc, trap in state.run(ir, 0, self.step):
                    path = z3.And(guard, parse_term(cond, decls, True) if cond else True)
                    if p.trap:
                        violations.append(z3.And(path, trap != p.trap))
                        continue
                    if p.encoding:
                        dest = parse_term(final.term(pc), decls)
                        violations.append(z3.And(path, dest != len(p.encoding)))
                    if p.branch:
                        final.next_pc = pc
                    if trap or final.undef_when:
                        solver.push()
                        solver.add(path, z3.Or(bool(trap), *[parse_term(t, decls, True)
                                                             for t in final.undef_when]))
                        if solve(solver) == z3.sat:
                            raise ValueError('assumptions permit a trap or undefined operation')
                        solver.pop()
                    if not trap:
                        new.append((final, path))
            paths = new
        for state, guard in paths:
            after = {r: parse_term(state.term(state.get('reg', i)), decls)
                     for r, i in self.regs.items()}
            if p.memory == 'sp' and p.arch == 'a64':
                after['sp'] = parse_term(state.term(state.st('sp')), decls)
            if p.branch:
                pc = parse_term(state.term(state.next_pc), decls)
                violations.append(z3.And(guard, pc != self.step, pc != 64))
                after['taken'] = z3.If(pc == 64, z3.BitVecVal(1, 64), z3.BitVecVal(0, 64))
            for i, word in enumerate(p.words):
                after[word] = parse_term(state.call('load', [8, 8 + i*8]), decls)
            for e in p.ensure:
                defined = []
                check = expression(e, old, after, True, defined)
                if defined:
                    solver.push()
                    solver.add(guard, z3.Not(z3.And(*defined)))
                    if solve(solver) == z3.sat:
                        raise ValueError('assumptions permit division by zero in an assertion')
                    solver.pop()
                violations.append(z3.And(guard, z3.Not(check)))
        if not violations:
            raise ValueError('no symbolic paths')
        solver.add(z3.Or(*violations))
        if solve(solver) == z3.sat:
            model = solver.model()
            return tuple(model.eval(old[name], model_completion=True).as_long() for name in p.inputs + p.words)
        return None


class GuestFailure(Exception):
    def __init__(self, overlay, spans, reason):
        mode = 'optimized' if overlay else 'plain'
        super().__init__(f'{mode} QEMU {reason}')
        self.codes = {mode: [s.hex() for s in spans]}


def assemble(p, lines, overlay, require_hit):
    """One traced invocation per row. Keep setup outside the coverage window."""
    with tempfile.TemporaryDirectory() as td:
        src, binary, trace = (Path(td) / n for n in ('property.fi', 'out', 'trace'))
        src.write_text('\n'.join(lines) + '\n')
        flags = ['--with', p.path] if overlay else []
        subprocess.run([ROOT / 'build/fiat', '--trace', trace, *flags, src, binary], check=True)
        data = binary.read_bytes()
        last = None
        with trace.open() as events:
            for line in events:
                e = json.loads(line)
                if e['round'] != last:
                    parents, spans, hits = {}, [], set()
                    last = e['round']
                if e.get('rule', '').startswith('property.run@'):
                    parents[e['id']] = len(spans)
                    spans.append(data[e['offset']:e['offset'] + e['size']])
                elif e['parent'] in parents:
                    row = parents[e['id']] = parents[e['parent']]
                    if e['line'] == p.line and Path(e['file']).resolve() == p.path:
                        hits.add(row)
        if require_hit and len(hits) != len(spans):
            raise ValueError(f'{p.path.name}:{p.line} missed in {len(spans)-len(hits)} cases')
        if p.encoding and any(code != p.encoding for code in spans):
            raise GuestFailure(overlay, spans, f'encoding mismatch, expected {p.encoding.hex()}')
        if p.arch not in QEMU:
            return spans, b''
        qemu = QEMU[p.arch]
        binary.chmod(0o755)
        try:
            result = subprocess.run([shutil.which(qemu) or qemu+'-static', binary],
                                    cwd=td, capture_output=True, timeout=10)
        except subprocess.TimeoutExpired as error:
            raise GuestFailure(overlay, spans, 'timeout') from error
        if p.trap and result.returncode == -TRAPS[p.arch][p.trap]:
            return spans, None
        if result.returncode:
            raise GuestFailure(overlay, spans, f'exit {result.returncode}')
        return spans, result.stdout


def execute(p, rows, overlay):
    """Collect each register before the output syscall clobbers argument registers."""
    if p.trap and len(rows) > 1:
        # A signal terminates the process, so each input needs its own guest.
        return [execute(p, [row], overlay)[0] for row in rows]
    outputs = p.registers + (['taken'] if p.branch else []) + p.words
    # The payload begins at an aligned address immediately after mem0.
    # Its modeled address is 16. Normalize the base back to that coordinate
    # system before collecting results, including pre/post-index writeback.
    slots = [i*8 for i in range(len(outputs))]
    if p.memory and slots[-len(p.words)] % 16 == 0:
        slots[-len(p.words):] = [x + 8 for x in slots[-len(p.words):]]
    stride = (slots[-1] + 16) // 16 * 16 if p.memory else len(outputs) * 8
    lines = [f'include "{lib}"' for lib in p.libraries]
    lines += [f'include "{ROOT}/lib/elf.fi"', f'include "{ROOT}/lib/linux.fi"']
    target = ' taken' if p.branch else ' mem1' if p.memory else ''
    if p.relative and not p.branch:
        target = ' origin'
    lines += ['rule property.run' + target, *p.when, 'end',
              'main:', 'begin', 'lea s4, results']
    for k, values in enumerate(rows):
        lines.append(f'case{k}:')
        offset = k * stride
        if p.memory:
            start = offset + slots[-len(p.words)]
            for j, v in enumerate(values[-len(p.words):]):
                lines += [f'set r0, {mn.sg(v)}', f'st [s4 + {start + j*8}], r0']
            base = start + 8 - p.offset
            base_reg = 's1' if p.stack else p.memory
            lines += [f'mov {base_reg}, s4', f'add {base_reg}, {base}']
            if p.stack:
                # AArch64 ADD-immediate interprets register 31 as SP.
                if p.arch == 'a64':
                    lines += ['add s2, xzr, 0', 'add xzr, s1, 0']
                else:
                    lines += [f'mov s2, {p.memory}', f'mov {p.memory}, s1']
        lines.extend(f'set {r}, {mn.sg(v)}' for r, v in zip(p.inputs, values))
        if p.via:
            lines.append(f'lea {p.via}, yes{k}')
        if p.relative:
            lines.append(f'origin{k}:')
        if p.branch:
            lines += [f'property.run yes{k}', 'set s3, 0', f'jmp done{k}',
                      f'yes{k}:', 'set s3, 1', f'done{k}:']
        elif p.relative:
            lines.append(f'property.run origin{k}')
        else:
            lines.append(f'property.run results + {start+8}' if p.memory else 'property.run')
        if p.relative:
            lines.append(f'lea s2, origin{k}')
            if p.page:
                lines += ['lsr s2, s2, 12', 'lsl s2, s2, 12']
            lines.append(f'sub {p.relative}, s2')
        registers = p.registers + (['s3'] if p.branch else [])
        if p.memory:
            if p.stack:
                if p.arch == 'a64':
                    lines += ['add s1, xzr, 0', 'add xzr, s2, 0']
                else:
                    lines += [f'mov s1, {p.memory}', f'mov {p.memory}, s2']
                registers[registers.index(p.memory)] = base_reg
            lines += [f'sub {base_reg}, s4', f'sub {base_reg}, {start-8}']
        lines.extend(f'st [s4 + {offset + j * 8}], {r}' for j, r in enumerate(registers))
    size = stride * len(rows)
    lines += ['set r0, 1', 'mov r1, s4', f'set r2, {size}', 'dev DEV_WRITE', 'return',
              'image_end:', 'org (image_end + 8207) & -16', 'results:', f'org results + {size}', 'bss_end:']
    spans, output = assemble(p, lines, overlay, overlay or not p.overlay)
    if p.trap and output is None and len(spans) != 1:
        raise ValueError('incomplete trap trace')
    if p.trap and output is None:
        return [(spans[0], {'trap': p.trap})]
    if len(output) != size or len(spans) != len(rows):
        raise ValueError('incomplete QEMU report or trace')
    return [(code, dict(zip(outputs, (int.from_bytes(output[j:j+8], 'little')
                                      for j in (i*stride + slot for slot in slots)))))
            for i, code in enumerate(spans)]


def decode_leb(data, signed=False):
    if not data or data[-1] >= 128 or any(x < 128 for x in data[:-1]):
        return -1
    value = sum((b & 127) << (7*i) for i, b in enumerate(data))
    if signed and data[-1] & 64:
        value -= 1 << (7 * len(data))
    if signed and -(1 << 63) <= value < (1 << 63):
        return value & MASK
    return -1 if signed else value


def oracle_pair(prop, names, row):
    """Expand register slots identically for the assembler, oracle and browser."""
    bindings = dict(zip(names, row))

    def render(template):
        def slot(m):
            value = bindings[m[1]]
            if m[3]:
                if value >= len(GPR[m[3]]):
                    raise ValueError('invalid x64 register index')
                return GPR[m[3]][value]
            # Consecutive NEON registers wrap from V31 to V0.
            return str((value + int(m[2])) % 32 if m[2] else value)
        return re.sub(r'\{(\w+)(?:\+(\d+)|:(reg32|reg))?\}', slot, template)

    instruction = render(prop.when[0])
    statement = render(prop.oracle)
    # LLVM can swap commutative sources or reverse a register move to
    # save one byte. A high ModRM r/m source in the written operand
    # order needs VEX3. Select it from the operands, never Fiat's bytes.
    if prop.path.stem == 'x64-ext' and re.fullmatch(
            r'v\w+ [xy]mm\d+, (?:[xy]mm\d+, )?[xy]mm(?:[89]|1[0-5])(?:, \d+)?', statement):
        statement = '{vex3} ' + statement
    return instruction, statement


def assemble_oracles(items):
    """Batch direct register forms. Each source cell must hit its own rule."""
    if not items:
        return
    sys.path.insert(0, str(ROOT / 'spikes'))
    try:
        import gen_isa_diff as diff
    finally:
        sys.path.pop(0)
    prop = items[0][0].p
    arch = LLVM_TARGET[prop.path.stem]
    config = 'a64-simd' if arch == 'a64' else prop.path.stem.removesuffix('-ext')
    lines = [f'include "{prop.libdir}/{arch}.fi"']
    if not prop.path.stem.endswith('-ext'):
        lines.append(f'include "{prop.path}"')
    first = len(lines) + 1
    asm = []
    for check, row in items:
        instruction, statement = oracle_pair(check.p, check.names, row)
        lines.append(instruction)
        asm.append(statement)
    def clang_words(statements):
        # Frame each variable-length x64 instruction with its independently
        # assembled byte length. No marker byte can collide with an immediate.
        stride = 16 if arch == 'x64' else 4
        source = statements
        if arch == 'x64':
            source = ['.intel_syntax noprefix'] + [
                f'.byte 2f - 1f\n1: {stmt}\n2: .balign 16, 0' for stmt in statements]
        code, error = diff.clang_assemble(diff.ORACLE_CONFIG[config]['clang'], source)
        if error or len(code) != stride * len(statements):
            raise ValueError(f'LLVM rejected property batch: {error[:600]}')
        if arch == 'x64':
            return [code[i+1:i+1+code[i]] for i in range(0, len(code), stride)]
        return [code[i:i+4] for i in range(0, len(code), 4)]

    # LLVM diagnoses the instruction following MOVPRFX. Each example is
    # independent, so assemble those prefixes in isolation.
    prefixes = {stmt for stmt in asm if stmt.startswith('movprfx ')}
    expected = clang_words(['nop' if stmt in prefixes else stmt for stmt in asm])
    isolated = {stmt: clang_words([stmt])[0] for stmt in prefixes}
    for i, stmt in enumerate(asm):
        if stmt in isolated:
            expected[i] = isolated[stmt]
    for i, code in enumerate(traced_cells([c.p for c, _ in items], lines, first)):
        check, row = items[i]
        ref = int.from_bytes(expected[i], 'little')
        check.cache[row] = code, dict(byte_state(code), reference=ref, reference_size=len(expected[i]))


def traced_cells(props, lines, first):
    """Return bytes in source order and require one attached rule hit per cell."""
    with tempfile.TemporaryDirectory() as td:
        src, binary, trace = (Path(td) / n for n in ('property.fi', 'out', 'trace'))
        src.write_text('\n'.join(lines) + '\n')
        subprocess.run([ROOT / 'build/fiat', '--trace', trace, src, binary], check=True)
        data = binary.read_bytes()
        last = None
        with trace.open() as events:
            for event in map(json.loads, events):
                if event['round'] != last:
                    cells, hits = {}, set()
                    last = event['round']
                if event['kind'] == 'cell' and event['file'] == str(src):
                    index = event['line'] - first
                    cells[event['id']] = (index, event['offset'], event['size'])
                if event['parent'] in cells and event['file'] == str(props[0].path):
                    i = cells[event['parent']][0]
                    if props[i].line == event['line']:
                        hits.add(i)
        if len(cells) != len(props) or len(hits) != len(props):
            i = next((i for i in range(len(props)) if i not in hits), 0)
            raise ValueError(f'{props[i].key} missed attached rule for {lines[i+first-1]}')
        return [data[offset:offset+size] for _, offset, size in sorted(cells.values())]


def runtime_codes(props):
    codes = {}
    for path, group in itertools.groupby(props, key=lambda p: p.path):
        group = list(group)
        p = group[0]
        sources = [path]
        if path.stem in LLVM_TARGET:
            base = p.libdir / (LLVM_TARGET[path.stem]+'.fi')
            sources = [base] if path.stem.endswith('-ext') else [base, path]
        elif path.stem in ('wasm-ext','ebpf-ext'):
            sources = [p.libdir / (path.stem.removesuffix('-ext')+'.fi')]
        lines = [f'include "{s}"' for s in sources]
        first = len(lines)+1
        lines.extend(q.when[0] for q in group)
        codes.update(zip((q.key for q in group), traced_cells(group, lines, first)))
    return codes



def run_oracles(props, seed, audit, count, replay):
    # Use bounded batches to amortize loading the SIMD library and starting
    # clang. Single-property replay and shrinking use the identical path.
    for _, group in itertools.groupby(props, key=lambda p: p.path):
        run_oracle_group(list(group), seed, audit, count, replay)


def run_oracle_group(props, seed, audit, count, replay):
    for start in range(0, len(props), 96):
        checks = [Check(p, seed, audit) for p in props[start:start+96]]
        if replay is None:
            batch = []
            for check in checks:
                check.generated = check.generate(count) if check.names else [()]
                batch.extend((check, row) for row in check.generated)
            for i in range(0, len(batch), 3072):
                assemble_oracles(batch[i:i+3072])
        for check in checks:
            check.run(count, replay)


def bytes_only(p, rows):
    args = ', '.join(r.split(':')[0] for r in p.inputs)
    # Native extensions need their parent library's register declarations.
    source = p.path
    if source.stem in {a + '-ext' for a in (*QEMU, 'wasm', 'ebpf', 'tileir', 'llvm')}:
        source = p.libdir / (source.stem.removesuffix('-ext') + '.fi')
    lines = [f'include "{p.libdir}/air.fi"'] if source.stem == 'air-ext' else []
    lines += [f'include "{source}"', f'rule property.run {args}', *p.when, 'end']
    lines.extend('property.run ' + ', '.join(str(mn.sg(v)) for v in row) for row in rows)
    spans, _ = assemble(p, lines, False, True)
    if len(spans) != len(rows):
        raise ValueError('incomplete output trace')
    results = []
    for data in spans:
        results.append((data, byte_state(data)))
    return results


def byte_state(data):
    return dict(size=len(data), little=int.from_bytes(data, 'little'),
                uleb=decode_leb(data), _data=data)


class Audit:
    """Challenge the contract itself, independently of CPU/meaning agreement."""
    def __init__(self):
        self.killed = set()
        self.tried = set()
        self.rejected = self.implied = 0

    def assumptions(self, check):
        p = check.p
        if not p.assume:
            return
        old = {name: z3.BitVec(name, 64) for name in check.names}
        if p.memory:
            old[p.memory] = z3.BitVecVal(16 - p.offset, 64)
        clauses = [expression(e, old, old, True) for e in p.assume]
        for i, e in enumerate(p.assume):
            solver = z3.Solver()
            solver.set(timeout=5000)
            for name, width in zip(check.names, check.widths):
                if width < 64:
                    solver.add(z3.ULT(old[name], 1 << width))
            solver.add(*(clauses[:i] + [z3.Not(clauses[i])] + clauses[i+1:]))
            label = f'{p.key} without {ast.unparse(e)}'
            if solve(solver) == z3.unsat:
                self.implied += 1
                print(f'audit: {label}: implied by remaining constraints')
                continue
            model = solver.model()
            row = tuple(model.eval(old[n], model_completion=True).as_long() for n in check.names)
            decoded, _ = check.choices.decode(check.choices.encode(row))
            if decoded != row or check.allowed(decoded):
                raise ValueError(f'{label}: invalid replay escaped the input guard')
            self.rejected += 1
            # Only the symbolic engine sees the relaxed contract. An arbitrary
            # address or divisor outside the original domain may be unsafe.
            if check.prove:
                relaxed = replace(p, assume=p.assume[:i] + p.assume[i+1:])
                try:
                    witness = Meanings(relaxed).counterexample()
                    outcome = 'proof still holds' if witness is None else f'counterexample {witness}'
                except ValueError as exc:
                    if not str(exc).startswith('assumptions permit'):
                        raise
                    outcome = str(exc)
                print(f'audit: {label}: rejected {row}, {outcome}')

    def observe(self, p, before, after):
        def attempt(name, mutant):
            key = (p.key, name)
            if key in self.killed:
                return
            self.tried.add(key)
            # Deliberately exclude the differential comparison here. A bad
            # meaning and bad encoding can agree with each other.
            if (p.trap and mutant.get('trap') != p.trap) or any(
                    not expression(e, before, mutant, target=p.target, dest=runtime.destination(p)) for e in p.ensure):
                self.killed.add(key)

        if p.target in runtime.TARGETS:
            for name, value in after.items():
                for bit in (0, 63):
                    attempt(f'{name} bit {bit}', {**after, name: value ^ (1 << bit)})
            if 'd1' in after and after['d0'] != after['d1']:
                attempt('swap destination words', dict(after, d0=after['d1'], d1=after['d0']))
        elif p.trap:
            attempt('missing trap', {})
        elif p.target == 'bytes':
            data = after['_data']
            for i in range(len(data)):
                broken = data[:i] + bytes([data[i] ^ 1]) + data[i+1:]
                attempt(f'byte {i} bit 0', {**after, **byte_state(broken)})
        else:
            for name, value in after.items():
                if name == 'taken':
                    attempt('inverted exit', dict(after, taken=value ^ 1))
                    continue
                if before[name] != value:
                    attempt(f'omit {name} write', {**after, name: before[name]})
                for bit in (0, 63):
                    attempt(f'{name} bit {bit}', {**after, name: value ^ (1 << bit)})

    def report(self):
        survivors = self.tried - self.killed
        for key, name in sorted(survivors):
            print(f'audit survivor: {key}: {name}')
        print(f'audit: {len(self.killed)}/{len(self.tried)} observable mutations detected, '
              f'{len(survivors)} for review, {self.rejected} invalid inputs rejected, '
              f'{self.implied} implied assumptions')


class Samples:
    """Expand a contract into concrete inputs without running a backend."""
    def __init__(self, prop, seed):
        self.p = prop
        self.names = [r.split(':')[0] for r in prop.inputs] + prop.words
        if len(set(self.names)) != len(self.names) or prop.memory in self.names:
            raise ValueError('duplicate input')
        if prop.target == 'bytes':
            if not all(re.fullmatch(r'\w+:u(8|16|32|64)', r) for r in prop.inputs):
                raise ValueError('byte properties need unsigned inputs such as n:u32')
            self.widths = [int(r.split(':u')[1]) for r in prop.inputs]
        else:
            self.widths = [32 if prop.target == 'vulkan' else 64] * len(self.names)
        floating = any(re.search(r'\b(?:xmm|d|f)\d+\b', stmt) for stmt in prop.when)
        if prop.target in runtime.TARGETS and 'fp_' in prop.ensure[0].args[0].value:
            floating = True
        self.choices = Choices(seed, self.widths, floating, domains(self.names, self.widths, prop.assume))
        self.compare_exchange = any(stmt.split()[0].startswith(('cas', 'cmpxchg', 'lock.cmpxchg'))
                                    for stmt in prop.when)

    def before(self, values):
        before = dict(zip(self.names, values))
        if self.p.memory:
            before[self.p.memory] = (16 - self.p.offset) & MASK
        return before

    def allowed(self, values):
        if len(values) != len(self.names) or any(v < 0 or v >= 1 << w for v, w in zip(values, self.widths)):
            return False
        before = self.before(values)
        return all(expression(e, before, before) for e in self.p.assume)

    def generate(self, count):
        rows = []
        if self.p.target in runtime.TARGETS:
            for row in runtime.boundaries(self.p):
                if self.allowed(row):
                    rows.append(row)
                if len(rows) == count:
                    break
        # Equal expected and memory values alone cannot expose a missing
        # store when the replacement is equal too. Force distinct writes.
        if self.compare_exchange and self.p.memory:
            for name in self.p.inputs:
                row = tuple(int(r == name) for r in self.names)
                if self.allowed(row):
                    rows.append(row)
                if len(rows) == count:
                    break
        for i in range(count * 64):
            if len(rows) == count:
                break
            values = self.choices.draw(i)
            if self.allowed(values):
                rows.append(values)
            if len(rows) >= count:
                break
        if len(rows) < count:
            raise ValueError('not enough inputs satisfy the assumptions')
        return rows

class Check(Samples):
    def __init__(self, prop, seed, audit=None):
        self.audit = audit
        super().__init__(prop, seed)
        if prop.target in runtime.TARGETS:
            self.meanings = None
            self.instruction = None
            runtime.validate(prop)
            if prop.prove_lanes or prop.word_model:
                if prop.assume:
                    raise ValueError('packed proofs require unrestricted inputs')
                self.meanings = WordModel(prop) if prop.word_model else PackedMeanings(prop)
        elif prop.target == 'bytes':
            self.meanings = None
        else:
            if prop.arch not in QEMU:
                raise ValueError('expected x64, a64, rv64 or bytes')
            self.meanings = Meanings(prop)
            lib = self.meanings.lib
            allowed = {lib.reg(f'r{i}')[2] for i in range(7)}
            link = {'a64': 'x30', 'rv64': 'x1'}.get(prop.arch)
            if prop.branch == 'always' and prop.relative == link:
                allowed.add(lib.reg(prop.relative)[2])
            if any(lib.reg(r)[1] != 'reg' or lib.reg(r)[4] != 64 or i not in allowed
                   for r, i in self.meanings.regs.items() if not (prop.stack and r == prop.memory)):
                raise ValueError('inputs must use the seven Lira volatile GPRs or their native names')
            if prop.target.startswith('cpu-'):
                self.meanings = None

        self.prove = self.meanings is not None and not prop.target.startswith('concrete-')
        self.cache = {}
        self.generated = None
        self.outcomes = []
        self.exits = set()
        self.changed = set()

    def failures(self, rows):
        # A signal or timeout from a batched guest gives no row number. Isolate
        # it before attempting to shrink. Never report success on a lost batch.
        try:
            yield from self.compare(rows)
        except GuestFailure as error:
            if len(rows) == 1:
                yield rows[0], [str(error)], {}, error.codes
                return
            for row in rows:
                yield from self.failures([row])
            raise ValueError(f'failure only in batch {rows}: {error}') from error

    def compare(self, rows):
        p = self.p
        paths = {}
        if p.target in runtime.TARGETS:
            if self.instruction is None:
                self.instruction = runtime_codes([p])[p.key]
            paths['plain'] = runtime.execute(p, self.instruction, rows)
        elif p.target != 'bytes':
            paths['plain'] = execute(p, rows, False)
            if p.overlay:
                paths['optimized'] = execute(p, rows, True)
        elif p.oracle:
            assemble_oracles([(self, row) for row in rows if row not in self.cache])
            paths['bytes'] = [self.cache[row] for row in rows]
        else:
            paths['bytes'] = bytes_only(p, rows)
        for i, values in enumerate(rows):
            before = self.before(values)
            states = {label: results[i][1] for label, results in paths.items()}
            if self.meanings:
                states['means'] = self.meanings.concrete(before)
            if p.branch:
                self.exits.add(states['plain']['taken'])
            if self.compare_exchange and p.memory:
                self.changed.add(states['plain']['mem1'] != before['mem1'])
            failures = []
            for label, state in states.items():
                if p.trap and state.get('trap') != p.trap:
                    failures.append(f'{label}: expected {p.trap} trap')
                for e in p.ensure:
                    if not expression(e, before, state, target=p.target, dest=runtime.destination(p)):
                        failures.append(f'{label}: {ast.unparse(e)}')
                if 'plain' in states and state != states['plain']:
                    failures.append(f'{label} differs from plain')
            if not failures:
                observed = states['bytes' if p.target == 'bytes' else 'plain']
                self.outcomes.append({k: (v.hex() if isinstance(v, bytes) else
                                          hex(v) if isinstance(v, int) else str(v))
                                      for k, v in observed.items() if before.get(k) != v})
            if self.audit and not failures:
                self.audit.observe(p, before, states['bytes' if p.target == 'bytes' else 'plain'])
            if failures:
                yield values, failures, states, {k: v[i][0].hex() for k, v in paths.items()}

    def run(self, count, replay):
        if isinstance(replay, bytes):
            replay, tape = self.choices.decode(replay)
            self.choices.streams[replay] = tape
        if self.audit:
            self.audit.assumptions(self)
        witness = self.meanings.counterexample() if self.prove else None
        if witness is not None:
            print(f'{self.p.key} Z3 counterexample {witness}', flush=True)
        if not self.names and replay is None:
            # Operandless encodings have exactly one case.
            rows = [()]
        elif replay is not None:
            rows = [replay]
        elif witness is not None:
            rows = [witness]
        else:
            rows = self.generated if self.generated is not None else self.generate(count)
        if not all(map(self.allowed, rows)):
            raise ValueError('invalid replay or solver witness')
        failure = None
        for i in range(0, len(rows), 32):
            failure = next(self.failures(rows[i:i+32]), None)
            if failure:
                break
        if witness is not None and not failure:
            raise ValueError('Z3 found a violation but this concrete input did not reproduce it')
        if failure:
            values, reasons, states, codes = failure
            if values and replay is None and 'timeout' not in reasons[0]:
                while True:
                    candidates = [v for v in self.choices.smaller(values) if self.allowed(v)]
                    smaller = None
                    for i in range(0, len(candidates), 32):
                        smaller = next((f for f in self.failures(candidates[i:i+32]) if f[1] == reasons), None)
                        if smaller:
                            break
                    if not smaller:
                        break
                    values, reasons, states, codes = smaller
            path = self.p.path
            lib = '' if self.p.libdir == ROOT / 'lib' else f' --lib {shlex.quote(str(path))}'
            command = f'python3 tools/property_check.py{lib} --property {self.p.key}'
            if values:
                tape = self.choices.streams.get(values, self.choices.encode(values))
                print(f'{command} --stream {tape.hex()}', flush=True)
                command += ' --replay ' + ','.join(map(str, values))
            raise ValueError(f'{reasons} inputs={dict(zip(self.names, values))} {states} bytes={codes}\n{command}')
        if replay is None and count >= 32:
            if self.p.branch == 'always' and self.exits != {1}:
                raise ValueError('unconditional branch fell through')
            if self.p.branch == 'taken' and len(self.exits) != 2:
                raise ValueError('branch needs both taken and fallthrough cases')
            if self.compare_exchange and self.p.memory and len(self.changed) != 2:
                raise ValueError('compare-exchange needs changed and unchanged memory')
        mode = 'bytes' if self.p.target == 'bytes' else ('QEMU plain+optimized' if self.p.overlay else 'QEMU')
        if self.p.target in runtime.TARGETS:
            mode = self.p.target
        proof = 'means and Z3 unsat' if self.prove else (
            'concrete means only' if self.meanings else 'no meaning requested')
        if self.p.word_model:
            proof = 'packed model and Z3 unsat'
        property_report.record(self.p.key, property_report.inputs(rows),
                               f'{mode} · {proof}', self.outcomes)
        print(f'ok {self.p.key}: {len(rows)} {mode} cases, {proof}')


def check_coverage(props):
    """Count definitions, even when overloads share a head or signature."""
    from collections import Counter, defaultdict
    import isa_coverage as isa

    attached = defaultdict(set)
    for p in props:
        attached[p.path.resolve()].add(p.line)
    for _, doc in isa.load_manifests():
        if doc['status'] != 'implemented':
            continue
        paths = isa.doc_lib_paths(doc)
        forms = isa.parse_fi_list(paths)['rule_forms']
        required = Counter({h: len(rows) for h, rows in forms.items()
                            if h not in doc.get('pseudo_rules', [])
                            and not isa.is_internal(h, doc.get('internal_prefixes', []),
                                                    doc.get('internal_rules', []))})
        seen, covered = set(), Counter()

        def visit(path):
            path = path.resolve()
            if path in seen:
                return
            seen.add(path)
            lines = path.read_text().splitlines()
            for n, line in enumerate(lines, 1):
                code = line.partition(';')[0].strip()
                inc = isa.GEN_INCLUDE_RE.match(code)
                if inc:
                    visit(path.parent / inc[1])
                match = isa.RULE_LINE_RE.match(code)
                if code == 'rule':
                    first = next((s for raw in lines[n:] if (s := raw.partition(';')[0].strip())), '')
                    match = isa.SHAPE_HEAD_RE.match(first)
                if not match or match[1] not in required:
                    continue
                if re.search(r'=>\s*assert\s+0\s*,', code):
                    required[match[1]] -= 1
                elif n in attached[path]:
                    covered[match[1]] += 1
                else:
                    raise ValueError(f'{path}:{n}: missing property for {match[1]}')

        for path in paths:
            visit(Path(path))
        if covered != +required:
            raise ValueError(f'{doc["library"]}: property inventory disagrees with ISA manifest')
        print(f'{doc["library"]}: {sum(covered.values())} public encoding forms with properties')


def shard(properties, spec):
    """Deal variants round-robin after validating the full set of names."""
    match = re.fullmatch(r'([1-9][0-9]*)/([1-9][0-9]*)', spec)
    if not match:
        raise ValueError('expected --shard INDEX/TOTAL, for example 1/3')
    index, total = map(int, match.groups())
    if not index <= total <= len(properties):
        raise ValueError('need 1 <= index <= total <= number of variants')
    return properties[index-1::total]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cases', type=int, default=32)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--property')
    ap.add_argument('--shard', metavar='INDEX/TOTAL', help='select one 1-based CI partition')
    ap.add_argument('--audit', action='store_true', help='challenge assumptions and mutate observed results')
    source = ap.add_mutually_exclusive_group()
    source.add_argument('--stream', help='replay one packed hex choice stream')
    source.add_argument('--replay', help='comma-separated words in @given order')
    ap.add_argument('--lib', type=Path)
    args = ap.parse_args()
    if args.cases < 1 or ((args.replay is not None or args.stream is not None) and not args.property):
        ap.error('use a positive case count and select a property for replay')
    paths = [args.lib.resolve()] if args.lib else sorted(
        path for folder in ('lib', 'lib/gen') for path in (ROOT / folder).glob('*.fi'))
    props = [p for path in paths for p in declarations(path) if not args.property or args.property == p.key or p.key.startswith(args.property + '__')]
    if not props or len({p.key for p in props}) != len(props):
        ap.error('no matching property or duplicate property names')
    if not args.property and not args.lib:
        check_coverage(props)
    if args.shard:
        try:
            props = shard(props, args.shard)
        except ValueError as e:
            ap.error(str(e))
        print(f'property shard {args.shard}: {len(props)} variants', flush=True)
    if (args.stream is not None or args.replay is not None) and len(props) != 1:
        ap.error('select one operand variant for replay')
    try:
        replay = tuple(int(x, 0) for x in args.replay.split(',')) if args.replay is not None else None
        if args.stream is not None:
            replay = bytes.fromhex(args.stream)
    except ValueError:
        ap.error('invalid replay words or stream')
    audit = Audit() if args.audit else None
    try:
        codes = runtime_codes([p for p in props if p.target in runtime.TARGETS])
        run_oracles([p for p in props if p.oracle], args.seed, audit, args.cases, replay)
    except (ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as e:
        sys.exit(f'FAIL batched property: {e}')
    for p in props:
        if p.oracle:
            continue
        try:
            check = Check(p, args.seed, audit)
            check.instruction = codes.get(p.key)
            check.run(args.cases, replay)
        except (ValueError, KeyError, ArithmeticError, RuntimeError, subprocess.SubprocessError, z3.Z3Exception) as e:
            sys.exit(f'FAIL {p.key}: {e}')

    if audit:
        audit.report()


if __name__ == '__main__':
    main()
