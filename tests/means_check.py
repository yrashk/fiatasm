#!/usr/bin/env python3
"""Port level L5 gate (docs/SIMULATE.md): every port binds, simulates and exports to SMT the meanings of
lib/{llvm,rv64,a64,x64}.fi and the portable Lira meanings exactly as `build/fiatm` does.

For each library set, statements are drawn from the rules that carry meanings (operands as tools/mcheck.py draws
them), and each runs from edge and random states, seeded, never from the time:

  bind        `IR` must give fiatm's bound IR (`fiatm serve` B), or the same NONE or error;
  simulate    `RUN` with `undefined` read as 0 and as all ones must give fiatm's end state (`MK` and `MX`: next pc,
              trap, changed registers and scalars, every store and load, or the same fault); `RUN ... track` must
              agree with both runs on every bit it does not mark undefined;
  ports       with several ports, `track` runs and SMT exports must equal the first port's byte for byte;
  SMT         the `SMT` export, its inputs fixed to the state, must give no end state other than the port's own
              `track` run (undefined bits free) nor, with every `undefined` read as 0, other than its run with 0:
              Z3 answers unsat.

usage: tests/means_check.py [--full] [--seed S] [--states N] [--smt-states N] [--no-smt] [--only SET,...]
                            [--rule HEAD]... PORT...
  default: a seeded sample of each set's meanings (fast, for `make portcheck`); --full: every meaning.
  SET: ebpf llvm rv64 a64 x64 lira-rv64 lira-a64 lira-x64 fixture (tests/means/fixture.fi: every meaning, every
  state, SMT on each)."""
import argparse, os, random, re, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import means as mn                                  # noqa: E402  (fiatm's library description)

M = (1 << 64) - 1
FIATM = os.path.join(ROOT, 'build', 'fiatm')

SETS = {
    'ebpf': (['lib/ebpf.fi'], False),
    'llvm': (['lib/llvm.fi'], False),
    'wasm': (['lib/wasm.fi'], False),
    'rv64': (['lib/rv64.fi'], False),
    'a64': (['lib/a64.fi'], False),
    'x64': (['lib/x64.fi'], False),
    'lira-rv64': (['lib/lira-rv64.fi', 'lib/lira-means.fi'], True),
    'lira-a64': (['lib/lira-a64.fi', 'lib/lira-means.fi'], True),
    'lira-x64': (['lib/lira-x64.fi', 'lib/lira-means.fi'], True),
    'fixture': (['lib/lira-rv64.fi', 'tests/means/fixture.fi'], True),   # always in full, SMT on every state
}
SAMPLE = {'ebpf': 28, 'llvm': 20, 'wasm': 30, 'rv64': 70, 'a64': 70, 'x64': 70, 'lira-rv64': 20, 'lira-a64': 20, 'lira-x64': 20}

EDGE = [0, 1, -1, 2, 3, 4, 7, 8, 15, 16, 31, 32, 33, 63, 64, 65, 127, 128, 255, 256, 2047, 2048, -2048, -2049,
        4095, 4096, 0x7FFFFFFF, -0x80000000, 0x80000000, 0xFFFFFFFF, 0x100000000, 0x7FFFFFFFFFFFFFFF,
        -0x8000000000000000, 0x5555555555555555, -0x5555555555555556, 0xFF, 0xFFFF, 0x8000, 0x80]
_BOX = 0xFFFFFFFF00000000
FEDGE = [0, 1 << 63, 0x3FF0000000000000, 0xBFF0000000000000, 0x7FF0000000000000, 0xFFF0000000000000,
         0x7FF8000000000000, 0x7FF4000000000000, 0xFFF8000000000001, 0x0000000000000001, 0x000FFFFFFFFFFFFF,
         0x0010000000000000, 0x7FEFFFFFFFFFFFFF, 0x4340000000000000, 0x43E0000000000000, 0xC3E0000000000000,
         0x41DFFFFFFFC00000, 0x3FE0000000000000, 0x3FF8000000000000, 0x4004000000000000, 0xC3F0000000000000] + \
        [_BOX | x for x in (0, 0x80000000, 0x3F800000, 0xBF800000, 0x7F800000, 0xFF800000, 0x7FC00000, 0x7FA00000,
                            0x00000001, 0x007FFFFF, 0x00800000, 0x7F7FFFFF, 0x4F000000, 0xCF000000, 0x5F000000,
                            0x3F000000, 0x3FC00000)] + [0x3F800000, 0x12345678_3F800000]
SCR, SCR_SIZE = 0x30000000, 0x10000


def fill_byte(seed, a):
    """docs/SIMULATE.md 2.2: the seeded content of memory never written."""
    z = (a + seed * 0x9E3779B97F4A7C15) & M
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M
    return (z ^ (z >> 31)) & 0xFF


def load_value(seed, n, a, written=None):
    """N bytes at A, little-endian: a byte this run stored (WRITTEN), else the fill."""
    v = 0
    for k in range(min(n, 8)):
        b = (a + k) & M
        v |= (written[b] if written and b in written else fill_byte(seed, b)) << (8 * k)
    return v


def hx(v, u=0):
    return f'{v:#x}/{u:#x}' if u else f'{v:#x}'


# ---------------------------------------------------------------- processes

class Proc:
    def __init__(s, cmd):
        s.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1, cwd=ROOT)

    def send(s, line):
        s.p.stdin.write(line + '\n'); s.p.stdin.flush()

    def recv(s):
        r = s.p.stdout.readline()
        if not r:
            raise RuntimeError(f'{s.p.args[0]} ended')
        return r.rstrip('\n')

    def close(s):
        s.p.stdin.close(); s.p.wait()


class Fiatm(Proc):
    """`fiatm serve`: B binds, MK/MX run."""

    def __init__(s, libs):
        super().__init__([FIATM, 'serve', ','.join(libs)])
        while s.recv() != 'READY':
            pass
        s.codes = {}

    def bind(s, kind, pc, stmt):
        s.send(f'B\t{int(kind == "p")}\t{stmt}\t$={pc}')
        r = s.recv().split('\t', 2)
        if r[0] == 'NONE':
            return ('NONE',)
        if r[0] == 'ERR':
            return ('ERR', r[1])
        return ('OK', r[1], r[2])

    def run(s, ir, pc, size, undef, regs, scalars, seed):
        key = (ir, pc, size)
        if key not in s.codes:
            s.codes[key] = len(s.codes) + 1
            s.send(f'MK\t{s.codes[key]}\t{pc}\t{size}\t{ir}')
            r = s.recv().split('\t', 1)
            if r[0] != 'OK':
                s.codes[key] = ('ERR', r[1])
        c = s.codes[key]
        if isinstance(c, tuple):
            return c
        rs = ','.join(f'{f}:{i}={v}' for (f, i), v in regs.items())
        ss = ','.join(f'{n}={v}' for n, v in scalars.items())
        s.send(f'MX\t{c}\t{undef}\t{rs}\t{ss}')
        stores, loads, written = [], [], {}   # fiatm asks for each load: answer what this run stored first
        while True:
            r = s.recv().split('\t')
            if r[0] == 'L':
                n, a = int(r[1]), int(r[2])
                loads.append((n, a))
                s.send(str(load_value(seed, n, a, written)))
            elif r[0] == 'S':
                n, a, v = int(r[1]), int(r[2]), int(r[3])
                stores.append((n, a, v & (M if n >= 8 else (1 << (8 * n)) - 1), 0))
                for k in range(n):
                    written[(a + k) & M] = v >> (8 * k) & 0xFF if k < 8 else 0
            else:
                break
        if r[0] == 'FAULT':
            return ('FAULT', r[1])
        if r[0] != 'OK':
            return ('ERR', '\t'.join(r[1:]))
        R = {}
        for x in filter(None, r[3].split(',')):
            fi, v = x.rsplit('=', 1); f, i = fi.rsplit(':', 1)
            R[f, int(i)] = (int(v), 0)
        S = {}
        for x in filter(None, r[4].split(',')):
            k, v = x.rsplit('=', 1)
            S[k] = (int(v), 0)
        return ('OK', (int(r[1]), 0), None if r[2] == '-' else r[2], R, S, stores, loads)


def pv(t):
    v, _, u = t.partition('/')
    return int(v, 16), int(u, 16) if u else 0


class Port(Proc):
    """A port's `--meanings` loop (docs/SIMULATE.md 2)."""

    def __init__(s, exe, libs):
        super().__init__([os.path.abspath(exe) if os.sep in exe else exe, '--meanings', ','.join(libs)])
        r = s.recv()
        if r != 'READY':
            raise RuntimeError(f'{exe}: {r}')

    def ir(s, kind, pc, stmt):
        s.send(f'IR\t{kind}\t{pc:#x}\t{stmt}')
        r = s.recv().split('\t', 2)
        return tuple(r)

    def run(s, kind, pc, size, undef, regs, scalars, seed, stmt):
        rs = ','.join(f'{f}:{i}={v:#x}' for (f, i), v in regs.items()) or '-'
        ss = ','.join(f'{n}={v:#x}' for n, v in scalars.items()) or '-'
        s.send('\t'.join(['RUN', kind, f'{pc:#x}', str(size), undef, rs, ss, f'fill:{seed}', stmt]))
        r = s.recv().split('\t')
        if r[0] != 'OK':
            return (r[0], r[1] if len(r) > 1 else '')
        R = {}
        for x in [] if r[3] == '-' else r[3].split(','):
            fi, v = x.rsplit('=', 1); f, i = fi.rsplit(':', 1)
            R[f, int(i)] = pv(v)
        S = {}
        for x in [] if r[4] == '-' else r[4].split(','):
            k, v = x.rsplit('=', 1)
            S[k] = pv(v)
        stores = []
        for x in [] if r[5] == '-' else r[5].split(','):
            na, v = x.split('=')
            n, a = na.split('@')
            stores.append((int(n), int(a, 16)) + pv(v))
        loads = []
        for x in [] if r[6] == '-' else r[6].split(','):
            n, a = x.split('@')
            loads.append((int(n), int(a, 16)))
        return ('OK', pv(r[1]), None if r[2] == '-' else r[2], R, S, stores, loads)

    def smt(s, kind, pc, size, stmt):
        s.send(f'SMT\t{kind}\t{pc:#x}\t{size}\t{stmt}')
        r = s.recv().split('\t', 1)
        if r[0] != 'OK':
            return None, r
        return '\n'.join(s.recv() for _ in range(int(r[1]))), None


# ---------------------------------------------------------------- statements and states

class Set_:
    def __init__(s, name, libs, portable):
        s.name, s.libs, s.portable = name, libs, portable
        s.lib = mn.Lib(*[os.path.join(ROOT, p) for p in libs])
        s.cls = {}
        for n, (c, v) in s.lib.regs.items():
            s.cls.setdefault(c, []).append(n)
        s.int_file = 'reg'

    def meanings(s):
        """(where, pattern, kind) for every meaning to check, in library order."""
        out = []
        if s.portable:
            for m in s.lib.standalone:
                out.append((m.where, m.pat, 'p'))
            for r in s.lib.rules:
                if r.meaning and os.path.basename(r.file).startswith('lira-'):
                    out.append((r.meaning.where, r.pat, 'p'))
            return out
        if s.name == 'llvm':
            out.extend((m.where, m.pat, 'n') for m in s.lib.standalone)
        own = os.path.normpath(os.path.join(ROOT, s.libs[0]))
        for r in s.lib.rules:
            f = os.path.normpath(r.file)
            if r.meaning and not r.helper and (f == own or os.path.dirname(f).endswith('gen')):
                out.append((r.meaning.where, r.pat, 'n'))
        return out


def operand(rnd, st, name, cls):
    if cls:
        return rnd.choice(st.cls[cls]) if cls in st.cls else name
    if name in ('rm',):
        return str(rnd.choice([0, 1, 2, 3, 4, 7, 7, 5]))
    r = rnd.random()
    if r < .2:
        return str(rnd.randrange(0, 64))
    if r < .3:
        return str(rnd.randrange(0, 256, rnd.choice([1, 2, 4, 8, 16])))
    if r < .45:
        return str(rnd.choice(EDGE))
    if r < .6:
        return f'$ + {rnd.choice([0, 4, 8, 16, -4, -8, 2046, -2048, 4094, -4096, 0x7FFFE, -0x80000, 0xFFFFE])}'
    if r < .8:
        return str(rnd.randrange(-4096, 4096))
    if r < .9:
        return rnd.choice(st.cls.get('reg') or ['0'])
    return str(rnd.getrandbits(rnd.choice([5, 6, 12, 20, 32, 64])))


def statement(rnd, st, pat):
    parts = []
    for it in pat:
        if it[0] == 'lit':
            parts.append(mn.text([it[1]]))
        else:
            parts.append(operand(rnd, st, it[1], it[2]))
    return ' '.join(parts)


def rand_value(rnd, f):
    if f != 'reg':
        r = rnd.random()
        if r < .5:
            return rnd.choice(FEDGE)
        if r < .7:
            return _BOX | (rnd.choice([0, 0x80000000]) | rnd.randrange(0x3A000000, 0x46000000))
        if r < .9:
            return rnd.choice([0, 1 << 63]) | rnd.randrange(0x3C00000000000000, 0x4400000000000000)
        return rnd.getrandbits(64)
    r = rnd.random()
    if r < .3:
        return rnd.choice(EDGE) & M
    if r < .7:
        return SCR + rnd.randrange(SCR_SIZE) & ~rnd.choice([0, 0, 1, 3, 7])
    return rnd.getrandbits(64)


def rand_scalar(rnd, n, bits):
    if n == 'frm':
        return rnd.choice([0, 0, 1, 2, 3, 4, 5, 7])
    if n == 'fflags':
        return rnd.choice([0, 0, 0, rnd.randrange(32)])
    if n == 'mxcsr':
        return rnd.choice([0x1F80, 0x1F80 | rnd.randrange(4) << 13, rnd.getrandbits(16), rnd.getrandbits(32)])
    r = rnd.random()
    if r < .3:
        return rnd.choice(EDGE) & ((1 << bits) - 1)
    return rnd.getrandbits(bits)


def states(rnd, st, n):
    """Edge states (every register one value), then random ones: (regs, scalars, seed)."""
    out = []
    for v in (0, 1, M, 1 << 63, (1 << 63) - 1):
        regs = {(f, i): v for f, (k, _) in st.lib.files.items() for i in range(k)}
        sc = {x: v & ((1 << b) - 1) for x, b in st.lib.scalars.items()}
        out.append((regs, sc, rnd.getrandbits(32)))
    while len(out) < n:
        regs = {(f, i): rand_value(rnd, f) for f, (k, _) in st.lib.files.items() for i in range(k)}
        sc = {x: rand_scalar(rnd, x, b) for x, b in st.lib.scalars.items()}
        out.append((regs, sc, rnd.getrandbits(32)))
    rnd.shuffle(out)       # a short --states still sees edge and random states
    return out[:n]


# ---------------------------------------------------------------- comparing

def full_state(regs, scalars, res):
    """End registers and scalars: the input with the result's changes."""
    R = {k: (v, 0) for k, v in regs.items()}
    R.update(res[3])
    S = {k: (v, 0) for k, v in scalars.items()}
    S.update(res[4])
    return R, S


def agree(track, fixed, regs, scalars):
    """None if the fixed run agrees with the tracked one on every defined bit, else why."""
    if fixed[0] != 'OK':
        return f'fiatm {fixed}, port track {track[0]}'
    (tv, tu), (fv, _) = track[1], fixed[1]
    if fv & ~tu != tv:
        return f'next pc {fv:#x} vs {hx(tv, tu)}'
    if track[2] != fixed[2]:
        return f'trap {fixed[2]} vs {track[2]}'
    TR, TS = full_state(regs, scalars, track)
    FR, FS = full_state(regs, scalars, fixed)
    for k in TR:
        if FR[k][0] & ~TR[k][1] != TR[k][0]:
            return f'{k[0]}:{k[1]} {FR[k][0]:#x} vs {hx(*TR[k])}'
    for k in TS:
        if FS[k][0] & ~TS[k][1] != TS[k][0]:
            return f'{k} {FS[k][0]:#x} vs {hx(*TS[k])}'
    if [x[:2] for x in track[5]] != [x[:2] for x in fixed[5]]:
        return f'stores {fixed[5]} vs {track[5]}'
    for (n, a, v, u), f in zip(track[5], fixed[5]):
        if f[2] & ~u != v:
            return f'store {n}@{a:#x} {f[2]:#x} vs {hx(v, u)}'
    if track[6] != fixed[6]:
        return f'loads {fixed[6]} vs {track[6]}'
    return None


_DECL = re.compile(r'\(declare-const (\S+) ')
_OUT = re.compile(r'\(define-fun (out\.\S+) ')
_TRAP = re.compile(r'; trap (\d+) (.*)$', re.M)


def smt_check(z3, text, regs, scalars, seed, res, zero_undef):
    """None if no assignment of the free inputs gives an end state other than res, else why."""
    decls = _DECL.findall(text)
    outs = set(_OUT.findall(text))
    traps = {why: int(k) for k, why in _TRAP.findall(text)}
    q = [text]
    for d in decls:
        if d.startswith('in.r.'):
            _, _, f, i = d.split('.', 3)
            q.append(f'(assert (= {d} #x{regs[f, int(i)]:016x}))')
        elif d.startswith('in.s.'):
            q.append(f'(assert (= {d} #x{scalars[d[5:]]:016x}))')
        elif d.startswith('undef.') and zero_undef:
            q.append(f'(assert (= {d} #x{0:016x}))')
    if 'in.mem' in decls:
        seen = set()
        for n, a in res[6]:
            for k in range(n):
                x = (a + k) & M
                if x not in seen:
                    seen.add(x)
                    q.append(f'(assert (= (select in.mem #x{x:016x}) #x{fill_byte(seed, x):02x}))')
    R, S = full_state(regs, scalars, res)
    bad = []

    def differ(term, v, u):
        m = M & ~u
        bad.append(f'(distinct (bvand {term} #x{m:016x}) #x{v:016x})')
    differ('out.pc', *res[1])
    bad.append(f'(distinct out.trap #x{traps.get(res[2], 0) if res[2] else 0:016x})')
    if res[2] and res[2] not in traps:
        return f'trap {res[2]} not in the export'
    for (f, i), (v, u) in R.items():
        if f'out.r.{f}.{i}' in outs:
            differ(f'out.r.{f}.{i}', v, u)
        elif (v, u) != (regs[f, i], 0):
            return f'{f}:{i} changed but not exported'
    for n, (v, u) in S.items():
        if f'out.s.{n}' in outs:
            differ(f'out.s.{n}', v, u)
        elif (v, u) != (scalars[n], 0):
            return f'{n} changed but not exported'
    mem = {}
    for n, a, v, u in res[5]:
        for k in range(n):
            mem[(a + k) & M] = ((v >> 8 * k) & 255 if k < 8 else 0, (u >> 8 * k) & 255 if k < 8 else 0)
    if mem and 'out.mem' not in outs:
        return 'stores not exported'
    if 'out.mem' in outs:
        for x, (b, u) in sorted(mem.items()):
            bad.append(f'(distinct (bvand (select out.mem #x{x:016x}) #x{255 & ~u:02x}) #x{b:02x})')
        q.append('(declare-const probe (_ BitVec 64))')
        ne = ' '.join(f'(distinct probe #x{x:016x})' for x in sorted(mem))
        bad.append(f'(and {ne} (distinct (select out.mem probe) (select in.mem probe)))' if ne else
                   '(distinct (select out.mem probe) (select in.mem probe))')
    q.append(f'(assert (or {" ".join(bad)}))')
    for o in sorted(outs - {'out.mem'}):
        q.append(f'(declare-const w.{o} (_ BitVec 64))')
        q.append(f'(assert (= w.{o} {o}))')
    s = z3.Solver()
    s.set('timeout', 120000)
    try:
        s.from_string('\n'.join(q))
    except z3.Z3Exception as e:
        return f'z3 rejects the export: {e}'
    r = s.check()
    if r == z3.unsat:
        return None
    if r == z3.unknown:
        return f'z3: unknown ({s.reason_unknown()})'
    m = s.model()
    got = {str(d.name()): m.eval(d(), model_completion=True) for d in m.decls() if str(d.name()).startswith(('w.', 'undef.'))}
    return 'a different end state: ' + ', '.join(f'{k}={v}' for k, v in sorted(got.items()) if not k.startswith('out.mem'))


# ---------------------------------------------------------------- the check

class Stats:
    def __init__(s):
        s.meanings = s.statements = s.runs = s.smts = s.none = s.errs = s.faults = s.tfaults = 0
        s.refused = []
        s.fails = []


def check_set(st, ports, a, rnd, z3, stats):
    fm = Fiatm(st.libs)
    ps = [Port(p, st.libs) for p in ports]
    todo = st.meanings()
    if a.rule:
        todo = [t for t in todo if t[1][0][1][1] in a.rule]
    whole = st.name == 'fixture'
    if not a.full and not a.rule and not whole:
        k = a.sample if a.sample is not None else SAMPLE[st.name]
        todo = sorted(rnd.sample(todo, min(k, len(todo))), key=lambda t: todo.index(t))
    per = a.statements
    for where, pat, kind in todo:
        stats.meanings += 1
        bound = 0
        for attempt in range(12 * per):
            if bound >= per:
                break
            stmt = statement(rnd, st, pat)
            pc = 0x10000 + 4 * rnd.randrange(1 << 12)
            size = rnd.choice([4, 4, 2, 8, 5])
            want = fm.bind(kind, pc, stmt)
            last_try = attempt == 12 * per - 1
            if want[0] != 'OK' and not last_try and attempt % 4:
                continue
            for exe, p in zip(ports, ps):
                got = p.ir(kind, pc, stmt)
                if got != want:
                    stats.fails.append(f'{exe} {st.name} {where}: IR of {stmt!r}: fiatm {want}, port {got}')
            stats.statements += 1
            if want[0] == 'NONE':
                stats.none += 1; continue
            if want[0] == 'ERR':
                stats.errs += 1
                if attempt == 12 * per - 1 and bound == 0:
                    stats.refused.append(f'{st.name} {where}: {want[1]}')
                continue
            bound += 1
            ir = want[2]
            sts = states(rnd, st, a.states)
            for j, (regs, sc, seed) in enumerate(sts):
                fixed = {}
                for u in ('0', str(M)):
                    f = fm.run(ir, pc, size, u, regs, sc, seed)
                    fixed[u] = f
                    for exe, p in zip(ports, ps):
                        g = p.run(kind, pc, size, u, regs, sc, seed, stmt)
                        if f[0] in ('FAULT', 'ERR'):
                            g = g[:2]
                        if g != f:
                            stats.fails.append(f'{exe} {st.name} {where}: RUN {stmt!r} undef={u} state#{j}: fiatm {f}, port {g}')
                    stats.runs += 1
                    if f[0] == 'FAULT':
                        stats.faults += 1
                ref_t = ref_smt = None
                for exe, p in zip(ports, ps):
                    t = p.run(kind, pc, size, 'track', regs, sc, seed, stmt)
                    if ref_t is None:
                        ref_t = t
                    elif t != ref_t:
                        stats.fails.append(f'{exe} {st.name} {where}: RUN {stmt!r} track state#{j}: {ports[0]} {ref_t}, port {t}')
                    if t[0] == 'FAULT':
                        stats.tfaults += 1
                    elif t[0] != 'OK':
                        if any(f[0] == 'OK' for f in fixed.values()):
                            stats.fails.append(f'{exe} {st.name} {where}: RUN {stmt!r} track: {t}')
                    else:
                        for u, f in fixed.items():
                            why = agree(t, f, regs, sc)
                            if why:
                                stats.fails.append(f'{exe} {st.name} {where}: RUN {stmt!r} track vs undef={u} state#{j}: {why}')
                    if z3 is None or (j >= a.smt_states and not whole):
                        continue
                    text, err = p.smt(kind, pc, size, stmt)
                    if ref_smt is None:
                        ref_smt = text
                    elif text != ref_smt:
                        stats.fails.append(f'{exe} {st.name} {where}: SMT {stmt!r}: the export differs from {ports[0]}\'s')
                    if text is None:
                        stats.fails.append(f'{exe} {st.name} {where}: SMT {stmt!r}: {err}')
                        continue
                    for mode, res in (('track', t), ('undef=0', p.run(kind, pc, size, '0', regs, sc, seed, stmt))):
                        if res[0] != 'OK':
                            continue
                        why = smt_check(z3, text, regs, sc, seed, res, mode == 'undef=0')
                        stats.smts += 1
                        if why:
                            stats.fails.append(f'{exe} {st.name} {where}: SMT {stmt!r} {mode} state#{j}: {why}')
        if bound == 0 and not any(r.startswith(f'{st.name} {where}:') for r in stats.refused):
            stats.refused.append(f'{st.name} {where}: no statement drawn binds')
        if len(stats.fails) > a.max_fails:
            break
    fm.close()
    for p in ps:
        p.close()


def main():
    ap = argparse.ArgumentParser(usage=__doc__)
    ap.add_argument('ports', nargs='+')
    ap.add_argument('--full', action='store_true')
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--states', type=int, default=6)
    ap.add_argument('--smt-states', type=int, default=2)
    ap.add_argument('--statements', type=int, default=1, help='bound statements per meaning')
    ap.add_argument('--sample', type=int, default=None, help='meanings per set (default: per-set table)')
    ap.add_argument('--no-smt', action='store_true')
    ap.add_argument('--only', default=','.join(SETS))
    ap.add_argument('--rule', action='append', default=[])
    ap.add_argument('--max-fails', type=int, default=50)
    a = ap.parse_args()
    if not os.path.exists(FIATM):
        subprocess.run(['make', '-s', '-C', ROOT, 'build/fiatm'], check=True)
    z3 = None
    if not a.no_smt:
        import z3
    t0 = time.time()
    stats = Stats()
    for name in a.only.split(','):
        libs, portable = SETS[name]
        rnd = random.Random(f'{a.seed}:{name}')
        st = Set_(name, libs, portable)
        n0, r0, s0 = stats.meanings, stats.runs, stats.smts
        check_set(st, a.ports, a, rnd, z3, stats)
        print(f'{name}: {stats.meanings - n0} meanings, {stats.runs - r0} runs, {stats.smts - s0} SMT checks', flush=True)
        if len(stats.fails) > a.max_fails:
            break
    for r in stats.refused:
        print(f'  refused: {r}')
    for f in stats.fails[:a.max_fails]:
        print(f'FAIL {f}')
    print(f'means_check: {stats.meanings} meanings, {stats.statements} statements ({stats.none} no meaning, '
          f'{stats.errs} bind errors), {stats.runs} runs ({stats.faults} faults), {stats.tfaults} tracked faults, '
          f'{stats.smts} SMT checks, {len(stats.fails)} failures, {time.time() - t0:.0f} s')
    return 1 if stats.fails else 0


if __name__ == '__main__':
    sys.exit(main())
