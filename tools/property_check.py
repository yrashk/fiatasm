#!/usr/bin/env python3
"""Run source properties through Fiat, QEMU, the C meaning engine and Z3."""
import argparse
import ast
import ctypes as ct
from dataclasses import dataclass, field
import json
import operator
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

import z3
import means as mn

ROOT = Path(mn.ROOT)
QEMU = {'x64': 'qemu-x86_64', 'a64': 'qemu-aarch64', 'rv64': 'qemu-riscv64'}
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

    @property
    def key(self):
        return f'{self.path.stem}.{self.name}'

    @property
    def overlay(self):
        return self.target.removeprefix('cpu-').startswith('opt-')

    @property
    def arch(self):
        return self.target.removeprefix('cpu-').removeprefix('opt-')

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
            pending.append(Property(path, words[0], words[1] if len(words) == 2 else path.stem))
        elif tag in ('@given', '@assume', '@when', '@ensure'):
            if not pending or not words:
                raise ValueError(f'{path}:{n}: misplaced or empty {tag}')
            prop = pending[-1]
            value = ' '.join(words)
            if tag == '@given':
                prop.inputs.extend(x.strip() for x in value.split(','))
            elif tag == '@when':
                prop.when.append(value)
            else:
                getattr(prop, tag[1:]).append(ast.parse(value, mode='eval').body)
        elif pending and not tag.startswith('@'):
            for prop in pending:
                if tag != 'rule' or not (prop.inputs and prop.when and prop.ensure):
                    raise ValueError(f'{prop.key}: need inputs, operation, assertion and attached rule')
                prop.line = n
                yield prop
            pending.clear()
    if pending:
        raise ValueError(f'{path}: property without a rule')


# A small expression tree with identical unsigned word operations on integers and
# Z3 bit vectors. Never evaluate source strings as Python.
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.BitAnd: operator.and_, ast.BitOr: operator.or_, ast.BitXor: operator.xor}
CMPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: z3.ULT,
        ast.LtE: z3.ULE, ast.Gt: z3.UGT, ast.GtE: z3.UGE}


def expression(node, before, after, symbolic=False, defined=None):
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


class Meanings:
    def __init__(self, prop):
        self.prop = prop
        self.lib = mn.Lib(*map(str, prop.libraries), str(prop.libdir / 'lira-means.fi'))
        self.regs = {r: self.lib.reg(r)[2] for r in prop.inputs}
        if len(set(self.regs.values())) != len(self.regs):
            raise ValueError('give each physical register once')
        self.program = []
        if prop.target.startswith('cpu-'):
            return
        for stmt in prop.when:
            bound = self.lib.find(stmt, portable=prop.overlay)
            if not bound:
                raise ValueError(f'no meaning for {stmt}')
            ir = self.lib.bind(*bound)
            if re.search(r"'(?:pc|pcn|wpc|load|store)'", repr(ir)):
                raise ValueError('symbolic properties currently require straight-line register operations')
            self.program.append(ir)

    def concrete(self, before):
        state = mn.Machine(self.lib)
        for r, i in self.regs.items():
            state.R['reg'][i] = before[r]
        for ir in self.program:
            _, trap = state.run(ir, 0, 1)
            if trap:
                raise ValueError(f'meaning trapped: {trap}')
        return {r: state.R['reg'][i] for r, i in self.regs.items()}

    def counterexample(self):
        p = self.prop
        old = {r: z3.BitVec(f'init_r{i}', 64) for r, i in self.regs.items()}
        decls = {str(v): v for v in old.values()}
        solver = z3.Solver()
        solver.set(timeout=5000)
        for e in p.assume:
            if any(isinstance(x, ast.Call) for x in ast.walk(e)):
                raise ValueError('assumptions must compare inputs without calls')
            solver.add(expression(e, old, old, True))
        if solve(solver) == z3.unsat:
            raise ValueError('unsatisfiable assumptions')
        paths = [(mn.Smt(self.lib), z3.BoolVal(True))]
        for ir in self.program:
            new = []
            for state, guard in paths:
                for cond, final, _, trap in state.run(ir, 0, 1):
                    path = z3.And(guard, parse_term(cond, decls, True) if cond else True)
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
        violations = []
        for state, guard in paths:
            after = {r: parse_term(state.term(state.get('reg', i)), decls)
                     for r, i in self.regs.items()}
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
            return tuple(solver.model().eval(v, model_completion=True).as_long() for v in old.values())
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
        if p.arch not in QEMU:
            return spans, b''
        qemu = QEMU[p.arch]
        binary.chmod(0o755)
        try:
            result = subprocess.run([shutil.which(qemu) or qemu+'-static', binary],
                                    cwd=td, capture_output=True, timeout=10)
        except subprocess.TimeoutExpired as error:
            raise GuestFailure(overlay, spans, 'timeout') from error
        if result.returncode:
            raise GuestFailure(overlay, spans, f'exit {result.returncode}')
        return spans, result.stdout


def execute(p, rows, overlay):
    """Collect each register before the output syscall clobbers argument registers."""
    stride = len(p.inputs) * 8
    lines = [f'include "{lib}"' for lib in p.libraries]
    lines += [f'include "{ROOT}/lib/elf.fi"', f'include "{ROOT}/lib/linux.fi"']
    lines += ['rule property.run', *p.when, 'end', 'main:', 'begin', 'lea s4, results']
    for k, values in enumerate(rows):
        lines.append(f'case{k}:')
        lines.extend(f'set {r}, {mn.sg(v)}' for r, v in zip(p.inputs, values))
        lines.append('property.run')
        lines.extend(f'st [s4 + {k * stride + j * 8}], {r}' for j, r in enumerate(p.inputs))
    size = stride * len(rows)
    lines += ['set r0, 1', 'mov r1, s4', f'set r2, {size}', 'dev DEV_WRITE', 'return',
              'image_end:', 'org image_end + 8192', 'results:', f'org results + {size}', 'bss_end:']
    spans, output = assemble(p, lines, overlay, overlay or not p.overlay)
    if len(output) != size or len(spans) != len(rows):
        raise ValueError('incomplete QEMU report or trace')
    return [(code, dict(zip(p.inputs, (int.from_bytes(output[j:j+8], 'little')
                                       for j in range(i*stride, (i+1)*stride, 8)))))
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


def bytes_only(p, rows):
    args = ', '.join(r.split(':')[0] for r in p.inputs)
    lines = [f'include "{p.path}"', f'rule property.run {args}', *p.when, 'end']
    lines.extend('property.run ' + ', '.join(str(mn.sg(v)) for v in row) for row in rows)
    spans, _ = assemble(p, lines, False, True)
    if len(spans) != len(rows):
        raise ValueError('incomplete output trace')
    results = []
    for data in spans:
        actual = dict(size=len(data), little=int.from_bytes(data, 'little'),
                      uleb=decode_leb(data), _data=data)
        results.append((data, actual))
    return results


class Check:
    def __init__(self, prop, seed):
        self.p = prop
        self.names = [r.split(':')[0] for r in prop.inputs]
        if len(set(self.names)) != len(self.names):
            raise ValueError('duplicate input')
        if prop.target == 'bytes':
            if not all(re.fullmatch(r'\w+:u(8|16|32|64)', r) for r in prop.inputs):
                raise ValueError('byte properties need unsigned inputs such as n:u32')
            self.widths = [int(r.split(':u')[1]) for r in prop.inputs]
            self.meanings = None
        else:
            if prop.arch not in QEMU:
                raise ValueError('expected x64, a64, rv64 or bytes')
            self.widths = [64] * len(self.names)
            self.meanings = Meanings(prop)
            lib = self.meanings.lib
            allowed = {lib.reg(f'r{i}')[2] for i in range(7)}
            if any(lib.reg(r)[1] != 'reg' or lib.reg(r)[4] != 64 or i not in allowed
                   for r, i in self.meanings.regs.items()):
                raise ValueError('inputs must use the seven Lira volatile GPRs or their native names')
            if prop.target.startswith('cpu-'):
                self.meanings = None

        floating = any(re.search(r'\b(?:xmm|d|f)\d+\b', stmt) for stmt in prop.when)
        self.choices = Choices(seed, self.widths, floating, domains(self.names, self.widths, prop.assume))

    def allowed(self, values):
        if len(values) != len(self.names) or any(v < 0 or v >= 1 << w for v, w in zip(values, self.widths)):
            return False
        before = dict(zip(self.names, values))
        return all(expression(e, before, before) for e in self.p.assume)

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
        if p.target != 'bytes':
            paths['plain'] = execute(p, rows, False)
            if p.overlay:
                paths['optimized'] = execute(p, rows, True)
        else:
            paths['bytes'] = bytes_only(p, rows)
        for i, values in enumerate(rows):
            before = dict(zip(self.names, values))
            states = {label: results[i][1] for label, results in paths.items()}
            if self.meanings:
                states['means'] = self.meanings.concrete(before)
            failures = []
            for label, state in states.items():
                for e in p.ensure:
                    if not expression(e, before, state):
                        failures.append(f'{label}: {ast.unparse(e)}')
                if 'plain' in states and state != states['plain']:
                    failures.append(f'{label} differs from plain')
            if failures:
                yield values, failures, states, {k: v[i][0].hex() for k, v in paths.items()}

    def run(self, count, replay):
        if isinstance(replay, bytes):
            replay, tape = self.choices.decode(replay)
            self.choices.streams[replay] = tape
        witness = self.meanings.counterexample() if self.meanings else None
        if witness is not None:
            print(f'{self.p.key} Z3 counterexample {witness}', flush=True)
        if replay is not None:
            rows = [replay]
        elif witness is not None:
            rows = [witness]
        else:
            rows = []
            for i in range(count * 64):
                values = self.choices.draw(i)
                if self.allowed(values):
                    rows.append(values)
                if len(rows) >= count:
                    break
            if len(rows) < count:
                raise ValueError('not enough inputs satisfy the assumptions')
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
            if replay is None and 'timeout' not in reasons[0]:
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
            command = f'python3 tools/property_check.py{lib} --property {self.p.key} --replay ' + ','.join(map(str, values))
            tape = self.choices.streams.get(values, self.choices.encode(values))
            print(f'python3 tools/property_check.py{lib} --property {self.p.key} --stream {tape.hex()}', flush=True)
            raise ValueError(f'{reasons} inputs={dict(zip(self.names, values))} {states} bytes={codes}\n{command}')
        mode = 'bytes' if self.p.target == 'bytes' else ('QEMU plain+optimized' if self.p.overlay else 'QEMU')
        proof = 'means and Z3 unsat' if self.meanings else 'no meaning requested'
        print(f'ok {self.p.key}: {len(rows)} {mode} cases, {proof}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cases', type=int, default=32)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--property')
    source = ap.add_mutually_exclusive_group()
    source.add_argument('--stream', help='replay one packed hex choice stream')
    source.add_argument('--replay', help='comma-separated words in @given order')
    ap.add_argument('--lib', type=Path)
    args = ap.parse_args()
    if args.cases < 1 or ((args.replay is not None or args.stream is not None) and not args.property):
        ap.error('use a positive case count and select a property for replay')
    paths = [args.lib.resolve()] if args.lib else sorted(
        path for folder in ('lib', 'lib/gen') for path in (ROOT / folder).glob('*.fi'))
    props = [p for path in paths for p in declarations(path) if not args.property or args.property == p.key]
    if not props or len({p.key for p in props}) != len(props):
        ap.error('no matching property or duplicate property names')
    try:
        replay = tuple(int(x, 0) for x in args.replay.split(',')) if args.replay is not None else None
        if args.stream is not None:
            replay = bytes.fromhex(args.stream)
    except ValueError:
        ap.error('invalid replay words or stream')
    for p in props:
        try:
            Check(p, args.seed).run(args.cases, replay)
        except (ValueError, KeyError, ArithmeticError, RuntimeError, subprocess.SubprocessError, z3.Z3Exception) as e:
            sys.exit(f'FAIL {p.key}: {e}')


if __name__ == '__main__':
    main()
