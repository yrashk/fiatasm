#!/usr/bin/env python3
"""Run encoding rules backwards: a disassembler derived from the same rules that assemble.
usage: dis.py LIB.fi IMAGE [ADDRESS [SKIP [LENGTH]]]

No decoding tables. Each rule is probed via `build/fiat0 --probe LIB.fi` to learn which output bits
each operand bit moves. Decoding solves for the operands, then ASSEMBLES THE ANSWER and compares,
so a printed instruction is never wrong; what cannot be decoded is printed as bytes."""
import sys, os, re, subprocess

def find_fiat0():
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
    return os.path.join(root, 'build', 'fiat')

def flatten(path, seen=None):
    """The library's text with its includes inlined: the probe reads one file and does not follow them."""
    seen = set() if seen is None else seen
    path = os.path.abspath(path)
    if path in seen: return ''
    seen.add(path)
    out = []
    for line in open(path):
        m = re.match(r'\s*include\s+"([^"]+)"\s*(;.*)?$', line)
        if m:
            inc = m.group(1) if os.path.isabs(m.group(1)) else os.path.join(os.path.dirname(path), m.group(1))
            out.append(flatten(inc, seen))
        else:
            out.append(line if line.endswith('\n') else line + '\n')
    return ''.join(out)

class Dis:
    def __init__(s, lib):
        import tempfile, atexit, shutil
        s.lib = os.path.basename(lib); s.memo = {}; s.vmemo = {}; s.regs = {}; s.rules = []
        td = tempfile.mkdtemp(); atexit.register(shutil.rmtree, td, True)
        flat = os.path.join(td, os.path.basename(lib))
        open(flat, 'w').write(flatten(lib))
        s.proc = subprocess.Popen([find_fiat0(), '--probe', flat], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        while True:
            line = s.proc.stdout.readline()
            if not line or line.strip() == 'READY': break
            parts = line.strip().split()
            if parts[0] == 'REG':
                _, cls, val, nm = parts
                s.regs.setdefault(cls, {}).setdefault(int(val), nm)
            elif parts[0] == 'RULE':
                head, np = parts[1], int(parts[2])
                pat = []
                for tok in parts[3:]:
                    if tok.startswith('L:'): pat.append(('lit', tok[2:]))
                    elif tok.startswith('C:'): _, cap, cls = tok.split(':', 2); pat.append(('cap', cap, cls))
                    elif tok.startswith('W:'): pat.append(('cap', tok[2:], None))
                if not re.match(r'(rv|x|a|l|kw)\.', head): s.rules.append(pat)   # helpers encode; they are not instructions (means.HELPER_PREFIXES)
        s.t = []
        for r in s.rules: s.learn_rule(r)
        s.t.sort(key=lambda t: -t['len'])
    def __del__(s):
        if getattr(s, 'proc', None) and s.proc.poll() is None:
            try: s.proc.stdin.close(); s.proc.wait(timeout=2)
            except Exception: s.proc.kill()
    def asm(s, text, pos=0, floors=()):
        k = (text, pos, floors)
        if k in s.memo: return s.memo[k]
        fl_str = ','.join(f'{p}={v}' for p, v in floors)
        s.proc.stdin.write(f'{pos} {fl_str}\t{text}\n')
        s.proc.stdin.flush()
        resp = s.proc.stdout.readline().strip()
        if not resp.startswith('OK '):
            r = None
        else:
            parts = resp.split(' ', 2)
            data = bytes.fromhex(parts[1])
            sig_raw = parts[2] if len(parts) > 2 else ''
            nodes = []
            for item in sig_raw.split(';'):
                if not item: continue
                p, arm, na = item.rsplit(':', 2)
                nodes.append((p, int(arm), int(na)))
            r = (data, nodes, tuple((p, arm) for p, arm, _ in nodes))
        s.memo[k] = r; return r
    def text(s, r, val):
        out = []
        for x in r:
            if x[0] == 'lit': out.append(x[1])
            elif x[2]: out.append(s.regs[x[2]].get(val[x[1]], '?'))
            else: out.append(str(val[x[1]]))
        return ' '.join(out)
    def learn_rule(s, r):
        caps = [(x[1], x[2]) for x in r if x[0] == 'cap']
        if any(c and c not in s.regs for _, c in caps): return
        zero = {n: 0 for n, _ in caps}; first = s.asm(s.text(r, zero))
        if not first:
            # an immediate whose zero is refused (a SIB scale of 1, 2, 4 or 8): learn from each small power of two;
            # each table's answers are still checked by assembling them again
            for v in (1, 2, 4, 8):
                seed = {n: (v if not c else 0) for n, c in caps}
                if not s.asm(s.text(r, seed)): continue
                for n, c in caps:           # keep zero where zero is allowed: tables are linear about zero bits
                    if not c and s.asm(s.text(r, {**seed, n: 0})): seed[n] = 0
                s.learn(r, seed)
            return
        return s.learn(r, zero, first)
    def learn(s, r, zero=None, first=None):
        caps = [(x[1], x[2]) for x in r if x[0] == 'cap']
        if zero is None: return s.learn_rule(r)
        if first is None: first = s.asm(s.text(r, zero))
        plans = {()}
        for p, _, na in first[1]:
            for i in range(1, na): plans.add(((p, i),))
        free = [n for n, c in caps if not c]
        rel = 0
        if free:
            far = s.asm(s.text(r, zero), 4096)
            rel = int(bool(far) and far[0] != first[0])
            if rel and len(free) > 1: return       # one pc-relative operand at most
        for fl in plans:
            todo = [dict(zero)] + ([{**zero, **{n: -1 for n in free}}] if free and not rel else [])
            while todo:
                base = todo.pop()
                fixed = {n for n in base if base[n] != zero[n] and n not in free}
                for bias in (range(0, 9) if rel else [0]):
                    b0 = dict(base); neg = any(base[n] < 0 for n in free); [b0.__setitem__(n, base[n] + bias) for n in free]
                    a0 = s.asm(s.text(r, b0), 0, fl)
                    if not a0: continue
                    L = len(a0[0]); f0 = int.from_bytes(a0[0], 'little'); cols = []; split = None
                    def probe(n, dv):
                        v = dict(b0); v[n] = v[n] + dv; a = s.asm(s.text(r, v), 0, fl)
                        return int.from_bytes(a[0], 'little') ^ f0 if a and len(a[0]) == L and a[2] == a0[2] else None
                    for n, c in caps:
                        if c:
                            if n in fixed: continue
                            for i in range(6):
                                if 1 << i in s.regs[c]:
                                    q = probe(n, 1 << i)
                                    if q is None: split = n
                                    elif q: cols.append((n, 1 << i, q))
                        else:
                            top = None
                            for i in range(64):
                                dv = -(1 << i) if neg else 1 << i; q = probe(n, dv)
                                if q: cols.append((n, dv, q)); top = i
                                elif q is None and top is not None: break
                            q = probe(n, -(1 << i)) if top is not None and i < 64 and not neg else None
                            if q: cols.append((n, -(1 << i), q))
                    basis = []
                    for j, (n, d, q) in enumerate(cols):
                        m = 1 << j
                        for pv, vec, mm in basis:
                            if q >> pv & 1: q ^= vec; m ^= mm
                        if q: basis.append((q.bit_length() - 1, q, m))
                    if rel and len(basis) != len(cols): continue
                    mask = 0
                    for _, _, q in cols: mask |= q
                    tops = {n: max([abs(d).bit_length() for m, d, _ in cols if m == n] or [0]) for n in free}
                    s.t.append(dict(rule=r, len=L, f0=f0, cols=cols, basis=basis, base=b0, fl=fl, rel=rel, free=free,
                                    mask=mask, tops=tops))
                    if split and not fixed and bias == 0:
                        c = dict(caps)[split]
                        todo += [{**zero, split: v} for v in s.regs[c] if v]
                    if not rel: break
    def one(s, data, pos, plain=True):
        for t in s.t:
            L = t['len']
            if L > len(data): continue
            q = int.from_bytes(data[:L], 'little') ^ t['f0']; m = 0
            for pv, vec, mm in t['basis']:
                if q >> pv & 1: q ^= vec; m ^= mm
            if q: continue
            v = dict(t['base'])
            for j, (n, d, _) in enumerate(t['cols']):
                if m >> j & 1: v[n] += d
            if t['rel']:
                for n in t['free']: v[n] += pos
            x = s.text(t['rule'], v)
            if '?' in x: continue
            # the check's answer depends only on the bytes, and on the address for a pc-relative rule
            key = (id(t), bytes(data[:L]), pos if t['rel'] else None)
            if key not in s.vmemo:
                a = s.asm(x, pos, t['fl'])
                s.vmemo[key] = bool(a and a[0] == data[:L])
            if s.vmemo[key]:
                if not plain:            # callers that only need the statement skip the preference check
                    return x, L, None
                p = s.asm(x, pos)
                return x, L, bool(p and p[0] == data[:L])
        return s.enum(data, pos, plain)
    def enum(s, data, pos, plain):
        """Second pass for an encoding not linear in its immediate (AArch64 LSL is UBFM with immr = -n, imms = 63 - n):
        try each value of one small free immediate, linear-solve the rest, and keep what assembles to the bytes."""
        for t in s.t:
            L = t['len']
            if L > len(data) or t['rel'] or len(t['free']) != 1 or not 0 < t['tops'][t['free'][0]] <= 7: continue
            word = int.from_bytes(data[:L], 'little')
            if (word ^ t['f0']) & ~t['mask']: continue
            n = t['free'][0]; key = (id(t), 'enum', bytes(data[:L]))
            if key not in s.vmemo:
                s.vmemo[key] = None
                for k in range(1 << t['tops'][n]):
                    v = dict(t['base']); v[n] = k
                    q = word ^ t['f0']
                    for j, (m, d, c) in enumerate(t['cols']):
                        if m == n and k & d: q ^= c
                    mm = 0
                    for pv, vec, b in t['basis']:
                        if q >> pv & 1: q ^= vec; mm ^= b
                    for j, (m, d, _) in enumerate(t['cols']):
                        if m != n and mm >> j & 1: v[m] += d
                    x = s.text(t['rule'], v)
                    if '?' in x: continue
                    a = s.asm(x, pos, t['fl'])
                    if a and a[0] == data[:L]:
                        s.vmemo[key] = x; break
            x = s.vmemo[key]
            if x:
                if not plain: return x, L, None
                p = s.asm(x, pos)
                return x, L, bool(p and p[0] == data[:L])
        return None
    def all(s, data, pos):
        o = 0
        while o < len(data):
            h = s.one(data[o:o+64], pos + o)
            if h: yield pos + o, data[o:o+h[1]], h[0], h[2]; o += h[1]
            else: yield pos + o, data[o:o+1], f'emit 1, {data[o]}', None; o += 1
if __name__ == '__main__':
    if len(sys.argv) < 3: sys.exit(__doc__)
    d = open(sys.argv[2], 'rb').read(); n = [int(x, 0) for x in sys.argv[3:]] + [0, 0, 0]; d = d[n[1]:]; d = d[:n[2]] if n[2] else d
    for a, b, t, same in Dis(sys.argv[1]).all(d, n[0]): print(f'{a:8x}  {b.hex():<24} {t}' + ('' if same or same is None else '    ; not the encoding Fiat would pick'))
