#!/usr/bin/env python3
"""Reference interpreter for Fiat's SSA language (docs/SSA.md), written from its meanings.

It shares no code with lib/ssa.fi, so it is an independent oracle: tests/ssa/run.py and
spikes/ssa_fuzz.py compare every target's output with it. The meanings themselves live in
tools/ssa_means.py, which the Z3 prover (spikes/prove_ssa.py) uses too.

A value of type iN is an integer of N bits, held here as its 64-bit sign extension (the same
representation docs/SSA.md promises across calls). Device 1 (write) appends to the output;
device 4 (exit) stops the program; device 0 (read) reads standard input.

Usage: tools/ssa_interp.py [-q] FILE.ssa [FUNC]
Prints what the program writes, then FUNC() (default `test`) as a signed decimal, as
tests/ssa/harness.fi does; with -q, only what it writes.
"""
import os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ssa_means as m

TYPES = {'void': 0, 'i8': 8, 'i16': 16, 'i32': 32, 'i64': 64, 'ptr': 64}
DATA = 0x10000          # where labels in data live, for this interpreter only
FUNCS = 0x100000        # where function addresses live, for this interpreter only
DEVICES = {'DEV_READ': 0, 'DEV_WRITE': 1, 'DEV_EXIT': 4}   # lib/dev.fi


class Exit(Exception):
    pass


def num(t):
    t = t.strip().replace('_', '')
    if t.startswith("'"):
        return ord(t[1])
    return eval(t, {'__builtins__': {}}) & m.M      # numbers and constant arithmetic


def split_args(s):
    out, d, cur, q = [], 0, '', False
    for ch in s:
        if ch == '"':
            q = not q
        if ch == ',' and d == 0 and not q:
            out.append(cur.strip()); cur = ''
            continue
        d += ch in '(['
        d -= ch in ')]'
        cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def call_parts(s):
    g = re.fullmatch(r'([\w.]+)\s*\((.*)\)', s.strip())
    return g.group(1), split_args(g.group(2))


def param(p):
    name, ty = [x.strip() for x in p.split(':')]
    return name, TYPES[ty]


class Prog:
    def __init__(self, text):
        self.funcs, self.data, self.labels, self.out = {}, bytearray(), {}, bytearray()
        scope, cur, blk = '', None, None
        for raw in text.splitlines():
            line = raw.split(';', 1)[0].strip()
            if not line:
                continue
            if re.fullmatch(r'[A-Za-z_][\w.]*:', line):
                scope = line[:-1]
                continue
            if re.fullmatch(r'\.[\w.]*:', line):
                self.labels[scope + line[:-1]] = DATA + len(self.data)
                continue
            if line.startswith('fill '):
                self.data += bytes(num(line.split(None, 1)[1]))
                continue
            if line.startswith('emit '):
                w, *items = split_args(line[5:])
                for it in items:
                    if it.startswith('"'):
                        for ch in it[1:-1]:
                            self.data += ord(ch).to_bytes(num(w), 'little')
                    else:
                        self.data += (num(it) & ((1 << 8 * num(w)) - 1)).to_bytes(num(w), 'little')
                continue
            if line.startswith('align '):
                self.data += bytes(-len(self.data) % num(line.split()[1]))
                continue
            loc = (lambda sc: lambda w: sc + w if w.startswith('.') else w)(scope)
            if line.startswith('func '):
                g = re.fullmatch(r'func\s*\((.*)\)(\s*:\s*(\w+))?', line)
                ps = [param(p) for p in split_args(g.group(1))]
                cur = {'params': [(loc(n), w) for n, w in ps], 'blocks': {}, 'entry': [],
                       'rt': TYPES[g.group(3)] if g.group(3) else 0}
                self.funcs[scope] = cur
                self.labels[scope] = FUNCS + len(self.funcs)
                blk = cur['entry']
                continue
            if line == 'endf':
                cur = None
                continue
            if line.startswith('block '):
                name, ps = call_parts(line[6:])
                blk = []
                cur['blocks'][loc(name)] = ([(loc(n), w) for n, w in map(param, ps)], blk)
                continue
            blk.append((scope, line))
        self.byaddr = {self.labels[f]: f for f in self.funcs}

    def run(self, fname, args):
        f = self.funcs[fname]
        env, ty = {}, {}
        for (n, w), a in zip(f['params'], args):
            env[n], ty[n] = m.norm(a, w), w
        body, steps, sw = f['entry'], 0, None
        while True:
            for scope, line in body:
                steps += 1
                if steps > 20_000_000:
                    raise RuntimeError('too many steps')
                loc = lambda w: scope + w if w.startswith('.') else w
                isval = lambda w: loc(w) in env
                val = lambda w: env[loc(w)] if isval(w) else num(w)
                g = re.fullmatch(r'def\s+([\w.]+)(\s*:\s*(\w+))?\s*=\s*(\w+)\s*(.*)', line)
                if g:
                    x, want, op, rest = loc(g.group(1)), g.group(3), g.group(4), g.group(5)
                    want = TYPES[want] if want else None
                    v, t = self.define(op, rest, val, isval, ty, loc, want)
                    env[x], ty[x] = v, t
                    continue
                w = line.split(None, 1)
                op, rest = w[0], (w[1] if len(w) > 1 else '')
                if op in ('store8', 'store16', 'store32', 'store64'):
                    a = split_args(rest)
                    n = int(op[5:]) // 8
                    p = ((val(a[0]) + (num(a[1]) if len(a) == 3 else 0)) & m.M) - DATA
                    self.data[p:p + n] = (val(a[-1]) & ((1 << 8 * n) - 1)).to_bytes(n, 'little')
                elif op == 'do':
                    self.define('call' if not rest.startswith(('callr ', 'dev ')) else rest.split()[0],
                                rest if not rest.startswith(('callr ', 'dev ')) else rest.split(None, 1)[1],
                                val, isval, ty, loc, None)
                elif op == 'ret':
                    return 0 if rest == 'void' else val(rest)
                elif op == 'unreachable':
                    raise Exit(134)
                elif op == 'switch':
                    sw = rest.strip()
                elif op == 'case':
                    k, target = split_args(rest)
                    if val(sw) == m.norm(num(k), ty[loc(sw)]):
                        body, env = self.jump(f, target, val, loc, env, ty)
                        sw = None
                        break
                elif op == 'default':
                    body, env = self.jump(f, rest, val, loc, env, ty)
                    sw = None
                    break
                elif op in ('br', 'brif'):
                    if op == 'brif':
                        c, t, e = split_args(rest)
                        target = t if val(c) else e
                    else:
                        target = rest
                    body, env = self.jump(f, target, val, loc, env, ty)
                    break
                else:
                    raise ValueError(f'unknown statement {line}')
            else:
                raise RuntimeError('fell off a block')

    def jump(self, f, target, val, loc, env, ty):
        name, a = call_parts(target)
        params, body = f['blocks'][loc(name)]
        vals = [m.norm(val(v), w) for v, (_, w) in zip(a, params)]
        env = dict(env)
        env.update({n: v for (n, _), v in zip(params, vals)})
        ty.update(dict(params))
        return body, env

    def define(self, op, rest, val, isval, ty, loc, want):
        """The value and type of `def x [: want] = op rest`."""
        T = lambda dflt: want or dflt
        if op == 'const':
            t = T(64); return m.norm(num(rest), t), t
        if op == 'addr':
            t = T(64); return m.norm(self.labels[loc(rest)], t), t
        if op in ('call', 'callr', 'dev'):
            if op == 'dev':
                n, a = call_parts(rest)
                r = self.device(DEVICES[n] if n in DEVICES else num(n), [val(v) for v in a])
            else:
                g, a = call_parts(rest)
                target = self.byaddr[val(g)] if op == 'callr' else g
                r = self.run(target, [val(v) for v in a])
            t = T(64); return m.norm(r, t), t
        a = split_args(rest)
        if op == 'copy':
            t = ty[loc(a[0])]; return val(a[0]), t
        if op == 'select':
            t = ty[loc(a[1])]; return m.select(m.W(val(a[0])), m.W(val(a[1])), m.W(val(a[2]))).v, t
        if op in ('zext', 'sext', 'trunc'):
            n = ty[loc(a[0])]
            t = T(n if op == 'trunc' else 64)
            return m.convert(op, m.W(val(a[0])), n, t).v, t
        if op in m.UNARY:
            t = T(64); return m.norm(m.UNARY[op](val(a[0])), t), t
        if op.lstrip('s').startswith('load'):
            n = int(op.lstrip('s')[4:]) // 8
            p = ((val(a[0]) + (num(a[1]) if len(a) > 1 else 0)) & m.M) - DATA
            v = int.from_bytes(self.data[p:p + n], 'little')
            t = T(64); return m.loaded(m.W(v), n, op.startswith('s'), t).v, t
        if op in m.BINARY:
            n = ty[loc(a[0])]
            b = val(a[1]) if isval(a[1]) else m.norm(num(a[1]), n)
            r = m.BINARY[op](val(a[0]), b, n)
            if op in m.COMPARE:
                t = T(64); return m.norm(r, t), t
            return r, n
        raise ValueError(f'unknown op {op}')

    def device(self, n, args):
        if n == 0:
            fd, p, k = args
            got = sys.stdin.buffer.read(k) if fd == 0 else b''
            self.data[p - DATA:p - DATA + len(got)] = got
            return len(got)
        if n == 1:
            fd, p, k = args
            self.out += self.data[p - DATA:p - DATA + k]
            return k
        if n == 4:
            raise Exit(args[0])
        raise ValueError(f'device {n} is not modelled')


def main():
    args = sys.argv[1:]
    quiet = args[0] == '-q'
    args = args[quiet:]
    prog = Prog(open(args[0]).read())
    try:
        r = prog.run(args[1] if len(args) > 1 else 'test', [])
    except Exit as e:
        sys.stdout.buffer.write(bytes(prog.out))
        sys.exit(e.args[0])
    sys.stdout.buffer.write(bytes(prog.out) + (b'' if quiet else b'%d\n' % m.s64(r)))


if __name__ == '__main__':
    main()
