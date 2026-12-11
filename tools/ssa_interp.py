#!/usr/bin/env python3
"""Reference interpreter for Fiat's SSA language (docs/SSA.md), written from its meanings.

It shares no code with lib/ssa.fi, so it is an independent oracle: tests/ssa/run.py and
spikes/ssa_fuzz.py compare every target's output with it.

Usage: tools/ssa_interp.py FILE.ssa [FUNC]   – prints FUNC() (default `test`) as a signed decimal.
"""
import re, sys

M = (1 << 64) - 1
MIN = 1 << 63


def s64(x):
    x &= M
    return x - (1 << 64) if x & MIN else x


def u64(x):
    return x & M


def sdiv(a, b):
    a, b = s64(a), s64(b)
    if b == 0:
        return M
    q = abs(a) // abs(b)
    return u64(-q if (a < 0) != (b < 0) else q)


def srem(a, b):
    a, b = s64(a), s64(b)
    if b == 0:
        return u64(a)
    r = abs(a) % abs(b)
    return u64(-r if a < 0 else r)


def sext(x, n):
    x &= (1 << n) - 1
    return u64(x - (1 << n) if x >> (n - 1) else x)


BIN = {
    'add': lambda a, b: u64(a + b), 'sub': lambda a, b: u64(a - b),
    'mul': lambda a, b: u64(a * b), 'and': lambda a, b: a & b,
    'or': lambda a, b: a | b, 'xor': lambda a, b: a ^ b,
    'shl': lambda a, b: u64(a << (b & 63)), 'shr': lambda a, b: a >> (b & 63),
    'sar': lambda a, b: u64(s64(a) >> (b & 63)),
    'udiv': lambda a, b: a // b if b else M, 'urem': lambda a, b: a % b if b else a,
    'sdiv': sdiv, 'srem': srem,
    'eq': lambda a, b: int(a == b), 'ne': lambda a, b: int(a != b),
    'slt': lambda a, b: int(s64(a) < s64(b)), 'sle': lambda a, b: int(s64(a) <= s64(b)),
    'sgt': lambda a, b: int(s64(a) > s64(b)), 'sge': lambda a, b: int(s64(a) >= s64(b)),
    'ult': lambda a, b: int(a < b), 'ule': lambda a, b: int(a <= b),
    'ugt': lambda a, b: int(a > b), 'uge': lambda a, b: int(a >= b),
}
UN = {f'zext{n}': (lambda n: lambda a: a & ((1 << n) - 1))(n) for n in (8, 16, 32)}
UN.update({f'sext{n}': (lambda n: lambda a: sext(a, n))(n) for n in (8, 16, 32)})
LOAD = {'load8': (1, 0), 'load32': (4, 0), 'load64': (8, 0), 'sload8': (1, 1), 'sload32': (4, 1)}
STORE = {'store8': 1, 'store32': 4, 'store64': 8}


def num(t):
    t = t.replace('_', '')
    if t.startswith("'"):
        return ord(t[1])
    neg = t.startswith('-')
    t = t.lstrip('-')
    v = int(t, 0)
    return u64(-v if neg else v)


def split_args(s):
    out, d, cur = [], 0, ''
    for ch in s:
        if ch == ',' and d == 0:
            out.append(cur.strip()); cur = ''
            continue
        d += ch in '([' ; d -= ch in ')]'
        cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def call_parts(s):
    m = re.fullmatch(r'([\w.]+)\s*\((.*)\)', s.strip())
    return m.group(1), split_args(m.group(2))


class Prog:
    def __init__(self, text):
        self.funcs, self.data, self.labels = {}, bytearray(), {}
        scope, cur, blk, lab = '', None, None, None
        for raw in text.splitlines():
            line = raw.split(';', 1)[0].strip()
            if not line:
                continue
            if re.fullmatch(r'[\w][\w.]*:', line):
                scope = lab = line[:-1]
                continue
            if re.fullmatch(r'\.[\w.]*:', line):
                self.labels[scope + line[:-1]] = len(self.data)
                continue
            if line.startswith('fill '):
                self.data += bytes(num(line.split()[1]))
                continue
            if line.startswith('align '):
                n = num(line.split()[1])
                self.data += bytes(-len(self.data) % n)
                continue
            loc = lambda w: scope + w if w.startswith('.') else w
            if line.startswith('func '):
                m = re.fullmatch(r'func\s*\((.*)\)(\s*:\s*\w+)?', line)
                params = [loc(p.split(':')[0].strip()) for p in split_args(m.group(1))]
                cur = {'params': params, 'blocks': {}, 'entry': [], 'scope': scope}
                self.funcs[lab] = cur
                blk = cur['entry']
                continue
            if line == 'endf':
                cur = None
                continue
            if line.startswith('block '):
                name, ps = call_parts(line[6:])
                blk = []
                cur['blocks'][loc(name)] = ([loc(p.split(':')[0].strip()) for p in ps], blk)
                continue
            blk.append((scope, line))

    def addr(self, name):
        return 0x10000 + self.labels[name]

    def run(self, fname, args):
        f = self.funcs[fname]
        env = dict(zip(f['params'], args))
        body = f['entry']
        steps = 0
        while True:
            for scope, line in body:
                steps += 1
                if steps > 10_000_000:
                    raise RuntimeError('too many steps')
                loc = lambda w: scope + w if w.startswith('.') else w
                val = lambda w: env[loc(w)] if (w.startswith('.') or w[0].isalpha()) and loc(w) in env else num(w)
                m = re.fullmatch(r'def\s+([\w.]+)(\s*:\s*\w+)?\s*=\s*(\w+)\s*(.*)', line)
                if m:
                    x, op, rest = loc(m.group(1)), m.group(3), m.group(4)
                    if op == 'const':
                        env[x] = num(rest)
                    elif op == 'copy':
                        env[x] = val(rest)
                    elif op == 'addr':
                        env[x] = self.addr(loc(rest))
                    elif op == 'call':
                        g, a = call_parts(rest)
                        env[x] = self.run(g, [val(v) for v in a])
                    elif op == 'select':
                        c, a, b = split_args(rest)
                        env[x] = val(a) if val(c) else val(b)
                    elif op in BIN:
                        a, b = split_args(rest)
                        env[x] = BIN[op](val(a), val(b))
                    elif op in UN:
                        env[x] = UN[op](val(rest))
                    elif op in LOAD:
                        a = split_args(rest)
                        p = val(a[0]) + (num(a[1]) if len(a) > 1 else 0) - 0x10000
                        n, sx = LOAD[op]
                        v = int.from_bytes(self.data[p:p + n], 'little')
                        env[x] = sext(v, 8 * n) if sx else v
                    else:
                        raise ValueError(f'unknown op {op}')
                    continue
                w = line.split(None, 1)
                op, rest = w[0], (w[1] if len(w) > 1 else '')
                if op in STORE:
                    a = split_args(rest)
                    p = val(a[0]) + (num(a[1]) if len(a) == 3 else 0) - 0x10000
                    n = STORE[op]
                    self.data[p:p + n] = (val(a[-1]) & ((1 << 8 * n) - 1)).to_bytes(n, 'little')
                elif op == 'do':
                    g, a = call_parts(rest)
                    self.run(g, [val(v) for v in a])
                elif op == 'ret':
                    return 0 if rest == 'void' else val(rest)
                elif op == 'unreachable':
                    raise RuntimeError('unreachable')
                elif op in ('br', 'brif'):
                    if op == 'brif':
                        c, t, e = split_args(rest)
                        target = t if val(c) else e
                    else:
                        target = rest
                    name, a = call_parts(target)
                    vals = [val(v) for v in a]
                    params, body = f['blocks'][loc(name)]
                    env = dict(env)
                    env.update(zip(params, vals))
                    break
                else:
                    raise ValueError(f'unknown statement {line}')
            else:
                raise RuntimeError('fell off a block')


def main():
    prog = Prog(open(sys.argv[1]).read())
    print(s64(prog.run(sys.argv[2] if len(sys.argv) > 2 else 'test', [])))


if __name__ == '__main__':
    main()
