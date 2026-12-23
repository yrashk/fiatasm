#!/usr/bin/env python3
"""Check meanings against emulators running the bytes Fiat emitted (SPEC 15.4).

For each test: assemble a statement with Fiat (a rule may emit several instructions), run exactly those bytes in an
emulator from a chosen state, run the meaning OF THE STATEMENT AS WRITTEN from the same state, and compare the end
state: registers, scalar state the emulator exposes, every byte either side wrote, the next pc and any trap. The
decoder is never involved, so a wrong encoding cannot hide behind the meaning of the instruction it decodes to.

Inputs, per meaning: edge values; for every path through the meaning, a state reaching it (Z3); for every plausible
mistake (signed/unsigned, arithmetic/logical shift, sign/zero extension, a width off by one, a dropped mask), a state
telling the meaning apart from the mistake (Z3); then random states.

Oracles (tiers in SPEC 15.4): `unicorn` runs each test in process. `qemu` builds one program of many tests, runs it
under qemu-user and compares a register dump with the program run on meanings (Program below). Unicorn is QEMU code,
so the two share bugs: they are one oracle used two ways.

usage: mcheck.py ISA [--tests N] [--seed S] [--oracle unicorn|qemu|both] [--rule HEAD]... [--lib FILE] [--no-z3]
       mcheck.py ISA --plant     plant known mistakes in meanings and encodings; each must be caught"""
import argparse, faulthandler, os, random, re, resource, subprocess, sys, tempfile, time
from collections import ChainMap, Counter, defaultdict

import importlib.util
_spec = importlib.util.spec_from_file_location('fiat_means', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'means.py'))
mn = importlib.util.module_from_spec(_spec)
sys.modules['fiat_means'] = mn
_spec.loader.exec_module(mn)

ROOT = mn.ROOT


def isnan(w, x):
    """An IEEE 754 binary32 or binary64 NaN."""
    e, p = {32: (8, 24), 64: (11, 53)}[w]
    return (x >> (p - 1)) & ((1 << e) - 1) == (1 << e) - 1 and x & ((1 << (p - 1)) - 1) != 0


def issnan(w, x):
    """A signalling NaN: the quiet bit (the fraction's top bit) clear."""
    return isnan(w, x) and not (x >> (({32: 24, 64: 53}[w]) - 2)) & 1
FIAT = os.path.join(ROOT, 'build', 'fiat')
M = mn.M
EDGE = [0, 1, -1, 2, 3, 4, 7, 8, 15, 16, 31, 32, 33, 63, 64, 65, 127, 128, 255, 256, 2047, 2048, -2048, -2049,
        4095, 4096, 0x7FFFFFFF, -0x80000000, 0x80000000, 0xFFFFFFFF, 0x100000000, 0x7FFFFFFFFFFFFFFF,
        -0x8000000000000000, 0x5555555555555555, -0x5555555555555556, 0xFF, 0xFFFF, 0x8000, 0x80]
SCR, SCR_SIZE = 0x30000000, 0x10000
_BOX = 0xFFFFFFFF00000000
FEDGE = [0, 1 << 63, 0x3FF0000000000000, 0xBFF0000000000000, 0x7FF0000000000000, 0xFFF0000000000000,
         0x7FF8000000000000, 0x7FF4000000000000, 0xFFF8000000000001, 0x0000000000000001, 0x000FFFFFFFFFFFFF,
         0x0010000000000000, 0x7FEFFFFFFFFFFFFF, 0x4340000000000000, 0x43E0000000000000, 0xC3E0000000000000,
         0x41DFFFFFFFC00000, 0x3FE0000000000000, 0x3FF8000000000000, 0x4004000000000000, 0xC3F0000000000000] + \
        [_BOX | x for x in (0, 0x80000000, 0x3F800000, 0xBF800000, 0x7F800000, 0xFF800000, 0x7FC00000, 0x7FA00000,
                            0x00000001, 0x007FFFFF, 0x00800000, 0x7F7FFFFF, 0x4F000000, 0xCF000000, 0x5F000000,
                            0x3F000000, 0x3FC00000)] + [0x3F800000, 0x12345678_3F800000]


def fill(a):
    """Content of memory never written: the same function of the address in emulator and meaning."""
    a &= M
    return ((a * 0x9E3779B1) >> 11 ^ a >> 3 ^ a) & 0xFF

# ---------------------------------------------------------------- ISA descriptions


class Isa:
    uc_scalars = {}
    q_reset = {}

    def q_blind(s, rule):
        """{dump slot: bits} QEMU is known to get wrong for this rule; the rest of the slot is compared."""
        return {}
    uc_cpu = None

    def rand_value(s, what, rnd):
        return None

    def mask(s, key):
        return (1 << s.lib.scalars[key[1]]) - 1 if key[0] == 'st' else M

    def uc_setup(s, u):
        pass

    def operand(s, cap, rnd):
        return None

    def fp_rule(s, rule):
        return False

    def uc_get(s, u, name):
        return u.reg_read(s.uc_scalars[name])

    def uc_set(s, u, name, v):
        u.reg_write(s.uc_scalars[name], v)

    def quirk(s, t):
        return None

    def q_quirk(s, t):
        """Why QEMU cannot judge this trapping state, or None."""
        return None

    def q_reject(s, rule, line, reg):
        """Why QEMU cannot judge this block's state, or None. reg(file, number) reads the state."""
        return None

    def prelude(s, rule, stmt, rnd):
        return []

    def make_statement(s, rule, rnd, cls_regs):
        """A whole statement for a rule whose operands constrain each other, or None."""
        return None

    uc_blind = {}         # scalar: bits the Unicorn model does not maintain (compared by QEMU only)
    canonical = False     # addresses are 48-bit canonical (x86-64)

    def uc_rd(s, u, f, i):
        return u.reg_read(s.uc_reg(f, i))

    def uc_wr(s, u, f, i, v):
        u.reg_write(s.uc_reg(f, i), v)

    def __init__(s, name, lib, keep=None):
        s.name, s.libpath = name, lib
        s.lib = mn.Lib(lib)
        s.keep = keep or {lib}

    def rules(s):
        """Instruction rules with a meaning, in the ISA's own files."""
        files = {os.path.normpath(f) for f in s.keep}
        return [r for r in s.lib.rules if r.meaning and not r.helper and
                (os.path.normpath(r.file) in files or os.path.dirname(os.path.normpath(r.file)).endswith('gen'))]


class Rv64(Isa):
    code = 0x10000
    files = {'reg': 32, 'freg': 32}
    reserved_qemu = {31}           # holds the dump pointer in the qemu tier

    def make_statement(s, rule, rnd, cls_regs):
        """Compressed loads and stores take x8-x15 only: a random pair fits about 1 time in 15."""
        m = re.fullmatch(r'c\.([ls])([wd])', rule.head)
        if not m:
            return None
        a, b = rnd.randrange(8, 16), rnd.randrange(8, 16)
        off = rnd.randrange(0, 128 if m[2] == 'w' else 256, 4 if m[2] == 'w' else 8)
        return f'{rule.head} x{a}, [x{b} + {off}]' if m[1] == 'l' else f'{rule.head} [x{b} + {off}], x{a}'

    def __init__(s, lib=None):
        super().__init__('rv64', lib or os.path.join(ROOT, 'lib', 'rv64.fi'))
        from unicorn import UC_ARCH_RISCV, UC_MODE_RISCV64
        from unicorn import riscv_const as R
        s.uc_arch, s.uc_mode, s.R = UC_ARCH_RISCV, UC_MODE_RISCV64, R
        s.uc_scalars = {'fflags': R.UC_RISCV_REG_FFLAGS, 'frm': R.UC_RISCV_REG_FRM}

    def uc_reg(s, f, i):
        return (s.R.UC_RISCV_REG_F0 if f == 'freg' else s.R.UC_RISCV_REG_X0) + i

    def uc_setup(s, u):
        u.reg_write(s.R.UC_RISCV_REG_MSTATUS, 3 << 13)       # FS = dirty: the FPU is on

    def rand_value(s, what, rnd):
        if what == 'freg':
            r = rnd.random()
            if r < .5:
                return rnd.choice(FEDGE)
            if r < .7:                     # a boxed single of moderate size
                return _BOX | (rnd.choice([0, 0x80000000]) | rnd.randrange(0x3A000000, 0x46000000))
            if r < .9:
                return rnd.choice([0, 1 << 63]) | rnd.randrange(0x3C00000000000000, 0x4400000000000000)
            return rnd.getrandbits(64)
        if what == 'frm':
            return rnd.choice([0, 0, 1, 2, 3, 4, 5, 7])
        if what == 'fflags':
            return rnd.choice([0, 0, 0, rnd.randrange(32)])
        return None

    def fp_rule(s, rule):
        """Rules whose QEMU blocks set and dump the floating-point registers and fcsr."""
        return rule.head.startswith('csr') or (rule.head.startswith('f') and not rule.head.startswith('fence'))

    def operand(s, cap, rnd):
        if cap == 'rm':
            return str(rnd.choice([0, 1, 2, 3, 4, 7, 7, 5]))
        if cap == 'csr':
            return str(rnd.choice([1, 2, 3, 1, 2, 3, 0xC00, 0xC01, 0xC02, 0x300, rnd.randrange(4096)]))
        if cap == 'zimm':
            return str(rnd.randrange(32))
        return None

    def uc_pc(s):
        return s.R.UC_RISCV_REG_PC

    # Unicorn exception causes as interrupt numbers
    def trap_of(s, intno):
        return {2: 'illegal', 3: 'ebreak', 4: 'misaligned', 6: 'misaligned', 8: 'ecall', 11: 'ecall'}.get(intno, f'cause{intno}')

    def regs(s, cls):
        return [n for n, (c, v) in s.lib.regs.items() if c == cls and re.fullmatch(r'[xf]\d+', n)]

    # Linux signal a user-mode trap raises under qemu-user, for statements Unicorn cannot run
    signal_of = {'ebreak': 5, 'illegal': 4, 'misaligned': 7}
    trap_only = ('ebreak', 'c.ebreak')

    def quirk(s, t):
        """Why the emulator cannot judge this test, or None."""
        if re.search(r'\.s\b|^f\w*\.s\.|^f[ls]w\b|^fmv\.w\.x', t.rule.head):
            return 'Unicorn predates NaN-boxing (QEMU 5.2): single precision is judged by QEMU'
        if t.rule.head.startswith('csrr'):
            csr = int(re.search(r', *(-?\w+),', t.lines[-1]).group(1), 0) & 0xFFF
            if csr not in (1, 2, 3, 0xC00, 0xC01, 0xC02):
                return 'Unicorn runs in machine mode: other CSRs are judged by QEMU'
            if csr >= 0xC00 and t.rule.head in ('csrrs', 'csrrc') and not re.search(r'x0$', t.lines[-1]):
                return 'Unicorn decides a read-only CSR write by the value, not rs1 != x0: judged by QEMU'
        if t.rule.head in ('fmin.d', 'fmax.d'):
            ops = [int(x) for x in re.findall(r'f(\d+)', t.lines[-1].split(None, 1)[1])[1:]]
            if any(issnan(64, t.regs['freg', i]) for i in ops):
                return 'Unicorn predates fmin/fmax of a signalling NaN giving the other operand (F 2.2)'
        if t.rule.head in ('sc.w', 'sc.d') and len(t.lines) == 1:
            base = int(re.search(r'\[x(\d+)\]', t.lines[0]).group(1))
            if base and t.regs['reg', base] == M:
                return 'QEMU marks "no reservation" as address -1, so SC to -1 looks reserved'
        return None

    # ---- the QEMU tier: one program of blocks, each loading registers, running its lines and dumping
    qemu_bin, elf_machine, q_mark, q_helpers = 'qemu-riscv64-static', 243, 'addi x30, x0, 77', ''
    q_int = range(1, 31)
    q_slots = [f'x{j}' for j in range(31)] + ['fcsr'] + [f'f{j}' for j in range(32)]

    def q_fit(s, m, regs, rnd, fp):
        if fp:
            for j in range(32):
                regs[f'f{j}'] = m.R['freg'][j] = s.rand_value('freg', rnd)
            m.S['frm'] = rnd.choice([0, 1, 2, 3, 4])
            m.S['fflags'] = s.rand_value('fflags', rnd)
            regs['fcsr'] = m.S['frm'] << 5 | m.S['fflags']

    def q_load(s, regs, fused):
        out = []
        if 'fcsr' in regs:
            for j in fused:              # only the registers the block names: the rest agree already
                out += [f'li x5, {regs[f"f{j}"]}', f'fmv.d.x f{j}, x5']
            out += [f'li x5, {regs["fcsr"]}', 'csrrw x0, 3, x5']
        return out + [f'li x{k}, {v}' for k, v in regs.items() if isinstance(k, int)]

    def q_dump(s, at, regs, fused):
        out = [f'li x31, {at}'] + [f'sd [x31 + {8 * j}], x{j}' for j in range(1, 31)]
        if 'fcsr' in regs:
            out += ['csrrs x5, 3, x0', 'sd [x31 + 248], x5'] + [f'fsd [x31 + {256 + 8 * j}], f{j}' for j in fused]
        return out

    def q_sys(s, n, *args):
        return [f'li x{10 + k}, {a}' for k, a in enumerate(args)] + [f'li x17, {n}', 'ecall']

    def q_syscall(s, R):
        a = R['reg']
        return a[17], a[10], a[11], a[12], lambda v: a.__setitem__(10, v)

    q_trap = 'ecall'
    q_skip = ()           # rules that may end the program: judged by Unicorn only
    no_oracle = {}        # head: why no oracle can run it (DECISIONS.md); reported, not a failure

    def prelude(s, rule, stmt, rnd):
        """Statements to run first, so that a rule's state-dependent paths are reached."""
        if rule.head in ('sc.w', 'sc.d') and rnd.random() < .7:
            base = re.search(r'\[(x\d+)\]', stmt).group(1)
            other = base if rnd.random() < .7 else f'x{rnd.randrange(1, 31)}'
            return [f'lr.{rule.head[-1]} x{rnd.randrange(1, 31)}, [{other}]']
        return []


class A64(Isa):
    code = 0x10000
    files = {'reg': 32, 'freg': 32, 'fregh': 32}
    reserved_qemu = {28}
    _flags = {'nf': 31, 'zf': 30, 'cf': 29, 'vf': 28}

    def __init__(s, lib=None):
        super().__init__('a64', lib or os.path.join(ROOT, 'lib', 'a64.fi'))
        from unicorn import UC_ARCH_ARM64, UC_MODE_ARM
        from unicorn import arm64_const as A
        s.uc_arch, s.uc_mode, s.A = UC_ARCH_ARM64, UC_MODE_ARM, A
        s.uc_cpu = A.UC_CPU_ARM64_MAX           # LSE atomics
        s.uc_scalars = {'sp': A.UC_ARM64_REG_SP, 'nf': 0, 'zf': 0, 'cf': 0, 'vf': 0}

    def uc_reg(s, f, i):
        A = s.A
        if f == 'freg':
            return A.UC_ARM64_REG_D0 + i
        return A.UC_ARM64_REG_XZR if i == 31 else A.UC_ARM64_REG_X29 + i - 29 if i >= 29 else A.UC_ARM64_REG_X0 + i

    def uc_rd(s, u, f, i):
        if f == 'fregh':
            return u.reg_read(s.A.UC_ARM64_REG_Q0 + i) >> 64
        return super().uc_rd(u, f, i)

    def uc_wr(s, u, f, i, v):
        if f == 'reg':
            return super().uc_wr(u, f, i, v)
        q = s.A.UC_ARM64_REG_Q0 + i
        old = u.reg_read(q)
        u.reg_write(q, ((old & M) | (v << 64)) if f == 'fregh' else ((old & ~M) | v))

    def uc_setup(s, u):
        u.reg_write(s.A.UC_ARM64_REG_CPACR_EL1, 3 << 20)    # FPEN: the FPU is on

    def uc_get(s, u, name):
        if name in s._flags:
            return u.reg_read(s.A.UC_ARM64_REG_NZCV) >> s._flags[name] & 1
        return u.reg_read(s.uc_scalars[name])

    def uc_set(s, u, name, v):
        if name in s._flags:
            nzcv = u.reg_read(s.A.UC_ARM64_REG_NZCV) & ~(1 << s._flags[name])
            u.reg_write(s.A.UC_ARM64_REG_NZCV, nzcv | (v & 1) << s._flags[name])
        else:
            u.reg_write(s.uc_scalars[name], v)

    def rand_value(s, what, rnd):
        if what in s._flags:
            return rnd.randrange(2)
        if what == 'sp':
            return SCR + rnd.randrange(0x100, SCR_SIZE - 0x100) & ~15
        if what == 'freg':
            return Rv64.rand_value(s, 'freg', rnd)
        return None

    def operand(s, cap, rnd):
        if cap in ('immr', 'imms'):
            return str(rnd.randrange(64))
        if cap == 'N':
            return str(rnd.randrange(2))
        if cap in ('lsb', 'width'):
            return str(rnd.randrange(1, 64) if cap == 'width' else rnd.randrange(64))
        if cap in ('nzcv', 'cond', 'mask', 'opt'):
            return str(rnd.randrange(16))
        if cap == 'sh':
            return str(rnd.randrange(64))
        if cap == 'imm':
            return str(rnd.choice([rnd.randrange(128), rnd.randrange(65536)]))
        if cap == 'n' and rnd.random() < .5:
            return str(rnd.randrange(64))
        return None

    def fp_rule(s, rule):
        return rule.head.startswith(('f', 'scvtf'))

    def make_statement(s, rule, rnd, cls_regs):
        if rule.head.startswith('casp'):               # register pairs: even, then the next
            p = 'w' if rule.pat[1][2] == 'wreg' else 'x'
            a, b = rnd.randrange(0, 30, 2), rnd.randrange(0, 30, 2)
            base = rnd.choice(cls_regs.get('reg') or ['x1'])
            return f'{rule.head} {p}{a}, {p}{a + 1}, {p}{b}, {p}{b + 1}, [{base}]'
        return None

    _atomic = re.compile(r'(ld(add|clr|eor|set|smax|smin|umax|umin)|swp|cas)(a|al|l)?[bh]?$|ld(apr|apur|ar)|st(lr|lur)'
                         r'|ld(a?)x[rp]|casp')

    def quirk(s, t):
        h = t.rule.head
        if re.fullmatch(r'ld(smax|smin)(a|al|l)?[bh]?', h):
            return 'Unicorn (QEMU 5) stores the wrong value for LDSMAX/LDSMIN: judged by QEMU'
        if h in ('eret', 'eretaa', 'eretab', 'drps', 'dcps1', 'dcps2', 'dcps3', 'hvc', 'smc', 'hlt'):
            return 'Unicorn runs at EL1, where these do not trap: judged by QEMU user mode'
        why = s.q_quirk(t)
        if why:
            return why
        if s._atomic.match(h):
            base = re.search(r'\[(\w+)', t.lines[-1]).group(1)
            i = s.lib.regs[base][1] if base in s.lib.regs else 31
            a = t.regs['st', 'sp'] if i == 31 else t.regs['reg', i]
            if a & 15:
                return 'Unicorn (QEMU 5) predates FEAT_LSE2 alignment: judged by QEMU'
        return None

    def q_quirk(s, t):
        h = t.rule.head
        if re.fullmatch(r'stl?x(r[bh]?|p)', h):
            base = re.search(r'\[(\w+)', t.lines[-1]).group(1)
            i = s.lib.regs[base][1] if base in s.lib.regs else 31
            a = t.regs.get(('st', 'sp')) if i == 31 else t.regs.get(('reg', i))
            if a is None:
                return 'base register value unknown'
            data = t.lines[-1].split(None, 1)[1].split(',')[1].strip()      # the first register stored
            size = {'b': 1, 'h': 2}.get(h[-1], 4 if data.startswith('w') else 8) * (2 if h.endswith('p') else 1)
            if (a & 15) + size > 16:
                return 'QEMU checks the monitor before alignment; Arm ExclusiveMonitorsPass faults first'
        return None

    def uc_pc(s):
        return s.A.UC_ARM64_REG_PC

    def trap_of(s, intno):
        return {1: 'illegal', 2: 'svc', 4: 'misaligned', 7: 'brk'}.get(intno, f'exception{intno}')   # 4: a data abort

    def regs(s, cls):
        return [n for n, (c, v) in s.lib.regs.items() if c == cls and re.fullmatch(r"[xdwf]\d+|xzr|wzr", n)]

    signal_of = {'illegal': 4, 'brk': 5, 'misaligned': 7}
    trap_only = ('brk', 'udf', 'hlt', 'hvc', 'smc', 'eret', 'eretaa', 'eretab', 'drps', 'dcps1', 'dcps2', 'dcps3')

    qemu_bin, elf_machine, q_mark, q_trap = 'qemu-aarch64-static', 183, 'mov x30, 77', 'svc'
    q_skip = ('hint', 'autda', 'autdb', 'autia', 'autib', 'autdza', 'autdzb', 'autiza', 'autizb', 'autiasp', 'autibsp',
              'autiaz', 'autibz', 'autia1716', 'autib1716',     # FEAT_FPAC: a failed authentication faults
              'abs', 'cnt', 'ctz', 'smax', 'smin', 'umax', 'umin',   # FEAT_CSSC: QEMU 8.2 has none (SIGILL)
              'wfet', 'wfit')                                         # FEAT_WFxT: nor these
    no_oracle = {**{h: 'FEAT_CSSC: Unicorn and QEMU 8.2 have none' for h in ('abs', 'cnt', 'ctz', 'smax', 'smin', 'umax', 'umin')},
                 **{h: 'FEAT_WFxT: Unicorn and QEMU 8.2 have none' for h in ('wfet', 'wfit')}}
    q_int = [i for i in range(31) if i != 28]
    q_slots = [f'x{j}' for j in range(28)] + ['nzcv', 'x29', 'x30', 'sp'] + [f'd{j}' for j in range(32)]
    q_helpers = '''
@says "mcheck helpers: MSR NZCV, MRS NZCV, MOV SP, MOV from SP"
rule q.nzcv.set r:reg => emit 4, 0xD51B4200|r
means
    nf = lshr(r, 31) & 1
    zf = lshr(r, 30) & 1
    cf = lshr(r, 29) & 1
    vf = lshr(r, 28) & 1
end
rule q.nzcv.get r:reg => emit 4, 0xD53B4200|r
means r = (nf << 31) | (zf << 30) | (cf << 29) | (vf << 28)
rule q.sp.set r:reg => emit 4, 0x9100001F|(r<<5)
means sp = r
rule q.sp.get r:reg => emit 4, 0x910003E0|r
means r = sp
'''

    def q_fit(s, m, regs, rnd, fp):
        regs['sp'] = m.S['sp'] = QSCR + 4096 + rnd.randrange(QSIZE - 8192) & ~15
        regs['nzcv'] = rnd.randrange(16) << 28
        for k, f in enumerate(('vf', 'cf', 'zf', 'nf')):
            m.S[f] = regs['nzcv'] >> (28 + k) & 1
        if fp:
            for j in range(32):
                regs[f'd{j}'] = m.R['freg'][j] = s.rand_value('freg', rnd)

    def q_load(s, regs, fused):
        out = []
        for j in fused:
            if f'd{j}' in regs:
                out += [f'mov x16, {regs[f"d{j}"]}', f'fmov d{j}, x16']
        out += [f'mov x16, {regs["nzcv"]}', 'q.nzcv.set x16', f'mov x16, {regs["sp"]}', 'q.sp.set x16']
        return out + [f'mov x{k}, {v}' for k, v in regs.items() if isinstance(k, int)]

    def q_dump(s, at, regs, fused):
        out = [f'mov x28, {at}'] + [f'str x{j}, [x28 + {8 * j}]' for j in s.q_int]
        out += ['q.nzcv.get x16', 'str x16, [x28 + 224]', 'q.sp.get x16', 'str x16, [x28 + 248]']
        if any(f'd{j}' in regs for j in range(32)):
            out += [f'fstr d{j}, [x28 + {256 + 8 * j}]' for j in fused]
        return out

    def q_sys(s, n, *args):
        return [f'mov x{k}, {a}' for k, a in enumerate(args)] + [f'mov x8, {n}', 'svc 0']

    def q_syscall(s, R):
        a = R['reg']
        return a[8], a[0], a[1], a[2], lambda v: a.__setitem__(0, v)


class X64(Isa):
    code = 0x10000
    files = {'reg': 16, 'xmm': 16, 'xmmh': 16}
    reserved_qemu = {15}           # holds the dump pointer in the qemu tier
    _flags = {'cf': 0, 'pf': 2, 'af': 4, 'zf': 6, 'sf': 7, 'of': 11}

    def __init__(s, lib=None):
        super().__init__('x64', lib or os.path.join(ROOT, 'lib', 'x64.fi'))
        from unicorn import UC_ARCH_X86, UC_MODE_64
        from unicorn import x86_const as X
        s.uc_arch, s.uc_mode, s.X = UC_ARCH_X86, UC_MODE_64, X
        s.uc_scalars = {**{f: 0 for f in s._flags}, 'mxcsr': X.UC_X86_REG_MXCSR}
        s._gpr = [getattr(X, f'UC_X86_REG_{n}') for n in
                  ('RAX', 'RCX', 'RDX', 'RBX', 'RSP', 'RBP', 'RSI', 'RDI')] + \
                 [getattr(X, f'UC_X86_REG_R{k}') for k in range(8, 16)]

    def uc_reg(s, f, i):
        return s._gpr[i] if f == 'reg' else s.X.UC_X86_REG_XMM0 + i

    def uc_rd(s, u, f, i):
        v = u.reg_read(s.uc_reg(f, i))
        return v >> 64 if f == 'xmmh' else v & M

    def uc_wr(s, u, f, i, v):
        if f == 'reg':
            return u.reg_write(s.uc_reg(f, i), v)
        old = u.reg_read(s.uc_reg(f, i))
        new = (old & M) | v << 64 if f == 'xmmh' else (old & ~M) | v
        u.reg_write(s.uc_reg(f, i), new)

    def uc_get(s, u, name):
        if name in s._flags:
            return u.reg_read(s.X.UC_X86_REG_EFLAGS) >> s._flags[name] & 1
        return u.reg_read(s.uc_scalars[name])

    def uc_set(s, u, name, v):
        if name in s._flags:
            fl = u.reg_read(s.X.UC_X86_REG_EFLAGS) & ~(1 << s._flags[name])
            u.reg_write(s.X.UC_X86_REG_EFLAGS, fl | (v & 1) << s._flags[name])
        else:
            u.reg_write(s.uc_scalars[name], v)

    def rand_value(s, what, rnd):
        if what in s._flags:
            return rnd.randrange(2)
        if what == 'mxcsr':
            return 0x1F80 | rnd.randrange(4) << 13 | rnd.getrandbits(6)
        if what in ('xmm', 'xmmh'):
            r = rnd.random()
            if r < .35:
                return rnd.choice(FEDGE)
            if r < .6:                     # a moderate single in the low half of a moderate double
                return rnd.randrange(0x3C000000, 0x44000000) << 32 | rnd.choice([0, 1 << 31]) | \
                    rnd.randrange(0x3A000000, 0x46000000)
            if r < .9:
                return rnd.choice([0, 1 << 63]) | rnd.randrange(0x3C00000000000000, 0x4400000000000000)
            return rnd.getrandbits(64)
        return None

    q_reset = {'mxcsr': 0x1F80}       # Linux starts a process with the power-on MXCSR (SDM vol 1 10.2.3.1)
    uc_blind = {'mxcsr': 0x3F}
    canonical = True

    def quirk(s, t):
        if t.rule.head == 'syscall':
            return 'Unicorn ignores SYSCALL without a hook: checked by every QEMU program'
        if t.rule.head == 'blsi':
            return 'Unicorn (QEMU 5) clears CF in BLSI (SDM: set for a nonzero source); QEMU 8.2 checks the rest'
        if t.rule.head in ('bzhi', 'bextr'):
            return 'Unicorn (QEMU 5) mishandles BZHI and BEXTR lengths at and beyond the operand size; QEMU 8.2 checks them'
        if t.rule.head == 'cmpxchg' and any(it[0] == 'cap' and it[2] == 'reg32' for it in t.rule.pat):
            return 'Unicorn (QEMU 5) zero-extends RAX after a 32-bit CMPXCHG that succeeds; QEMU 8.2 checks it'
        if t.rule.head == 'idiv' and any(it[0] == 'cap' and it[2] == 'reg32' for it in t.rule.pat):
            m = re.match(r'idiv\s+(\w+)', t.lines[-1])
            d = t.regs.get(('reg', s.lib.regs[m[1]][1]), 0) & 0xFFFFFFFF if m else 0
            edx = t.regs.get(('reg', 2), 0) & 0xFFFFFFFF
            eax = t.regs.get(('reg', 0), 0) & 0xFFFFFFFF
            if edx == 0x80000000 and eax == 0 and d == 0xFFFFFFFF:
                return 'Unicorn (QEMU 5) helper_idivl_EAX divides INT64_MIN by -1 in host C (SIGFPE); QEMU 8.2 checks it'
        return s.q_quirk(t) or s.q_reject(t.rule, t.lines[-1], lambda f, j: t.regs[f, j])

    _nanop = re.compile(r'(add|sub|mul|div)(sd|ss|pd)$')

    def q_reject(s, rule, line, reg):
        """QEMU applies the x87 rule to SSE when both operands are NaN (the larger significand); SDM vol 1
        4.8.3.5 (Table 4-7) returns the first source operand."""
        m = s._nanop.match(rule.head)
        if not m:
            return None
        d, x = (int(j) for j in re.findall(r'xmm(\d+)', line)[:2])
        lanes = [('xmm', 32 if m[2] == 'ss' else 64)] + ([('xmmh', 64)] if m[2] == 'pd' else [])
        for f, w in lanes:
            a, b = reg(f, d), reg(f, x)
            if w == 32:
                a, b = a & 0xFFFFFFFF, b & 0xFFFFFFFF
            if isnan(w, a) and isnan(w, b):
                return 'QEMU picks the x87 NaN (larger significand) for SSE; SDM 4.8.3.5 picks the first source'
        return None

    def prelude(s, rule, stmt, rnd):
        if rule.head == 'ldmxcsr':      # a valid MXCSR to load: no emulator raises #GP for reserved bits
            return ['stmxcsr ' + stmt.split(None, 1)[1]]
        if rule.head == 'ret':          # return to just past the test: lea (7 bytes), push (2: Fiat always emits REX), ret (1)
            r = rnd.choice(["rax", "rbx", "rsi", "r9", "r12"])   # a random return address is rarely mapped
            return [f'mov rsp, {SCR + SCR_SIZE // 2}',               # a stack in the scratch area
                    f'lea {r}, $ + 10', f'push {r}']
        return []

    def q_blind(s, rule):
        if rule.head == 'blsi':      # SDM BLSI: CF is set if the source is not zero; QEMU 8.2.2 clears it
            return {'rflags': 1, 'pad13': 1}
        return {}

    def q_quirk(s, t):
        if t.rule.head.startswith('movnt') and t.rule.head != 'movnti':
            m = re.search(r'\[(\w+)\]', t.lines[-1])
            base = t.regs.get(('reg', s.lib.regs[m[1]][1])) if m else None
            if base is not None and base & 15:
                return 'QEMU raises no #GP for a misaligned MOVNT*; SDM: the operand must be 16-byte aligned'
        mx = t.regs.get(('st', 'mxcsr'))
        if s.fp_rule(t.rule) and mx is not None and (mx & 0x1F80 != 0x1F80 or mx & 0x8040):
            return 'MXCSR with unmasked exceptions, DAZ or FTZ: not modelled'
        return None

    def operand(s, cap, rnd):
        if cap == 's' and rnd.random() < .7:
            return str(rnd.choice([1, 2, 4, 8]))
        if cap in ('n', 'imm') and rnd.random() < .6:
            return str(rnd.choice([0, 1, 2, 31, 32, 33, 63, 64, 65, rnd.randrange(256)]))
        if cap == 'imm':
            return str(rnd.randrange(256))
        return None

    def fp_rule(s, rule):
        return any(c == 'xmm' for it in rule.pat if it[0] == 'cap' for c in [it[2]])

    def uc_pc(s):
        return s.X.UC_X86_REG_RIP

    def trap_of(s, intno):
        return {0: 'divide', 6: 'illegal', 13: 'gp'}.get(intno, f'exception{intno}')

    def regs(s, cls):
        return [n for n, (c, v) in s.lib.regs.items() if c == cls and n not in ('ah', 'ch', 'dh', 'bh')]

    signal_of = {'illegal': 4, 'divide': 8, 'gp': 11}
    trap_only = ('ud2',)
    no_oracle = {'syscall': 'ends every QEMU program (exit, write): checked there, not alone'}

    qemu_bin, elf_machine, q_mark, q_trap = 'qemu-x86_64-static', 62, 'mov r14, 77', 'syscall'
    q_skip = ('syscall',)
    q_int = [i for i in range(16) if i != 15]
    q_slots = [f'r{j}' for j in range(16)] + ['rflags', 'mxcsr'] + [f'xmm{j}' for j in range(16)] + \
              [f'xmmh{j}' for j in range(16)] + [f'pad{j}' for j in range(14)]
    q_helpers = '''
@says "mcheck helpers: RFLAGS and MXCSR through the stack, the high half of an XMM register"
rule q.flags.set r:reg => emit 1, 0x40|(r>>3), 0x50|(r&7), 0x9D
means
    store(8, rsp - 8, r)
    cf = r & 1
    pf = lshr(r, 2) & 1
    af = lshr(r, 4) & 1
    zf = lshr(r, 6) & 1
    sf = lshr(r, 7) & 1
    of = lshr(r, 11) & 1
end
rule q.flags.get r:reg
    emit 1, 0x9C, 0x40|(r>>3), 0x58|(r&7)
    emit 1, 0x48|(r>>3), 0x81, 0xE0|(r&7)
    emit 4, 0x8D5
end
means
    v = cf | (pf << 2) | (af << 4) | (zf << 6) | (sf << 7) | (of << 11)
    store(8, rsp - 8, v | 0x202)
    r = v
    cf = 0
    of = 0
    af = undefined
    sf = 0
    zf = v == 0
    pf = (cpop(v & 255) & 1) == 0
end
rule q.mxcsr.set r:reg => emit 1, 0x40|(r>>3), 0x50|(r&7), 0x0F, 0xAE, 0x14, 0x24, 0x48, 0x8D, 0x64, 0x24, 0x08
means
    store(8, rsp - 8, r)
    mxcsr = r
end
rule q.mxcsr.get r:reg => emit 1, 0x48, 0x8D, 0x64, 0x24, 0xF8, 0x0F, 0xAE, 0x1C, 0x24, 0x40|(r>>3), 0x58|(r&7)
means
    store(4, rsp - 8, mxcsr)
    r = load(8, rsp - 8)
end
rule q.hi.set x:xmm, r:reg => emit 1, 0x40|(r>>3), 0x50|(r&7), 0x66, 0x40|((x>>3)<<2), 0x0F, 0x16, 0x04|((x&7)<<3), 0x24, 0x48, 0x8D, 0x64, 0x24, 0x08
means
    store(8, rsp - 8, r)
    xmmh[idx(x)] = r
end
rule q.hi.get r:reg, x:xmm => emit 1, 0x48, 0x8D, 0x64, 0x24, 0xF8, 0x66, 0x40|((x>>3)<<2), 0x0F, 0x17, 0x04|((x&7)<<3), 0x24, 0x40|(r>>3), 0x58|(r&7)
means
    store(8, rsp - 8, xmmh[idx(x)])
    r = xmmh[idx(x)]
end
'''

    def q_fit(s, m, regs, rnd, fp):
        regs[4] = m.R['reg'][4] = QSCR + 4096 + rnd.randrange(QSIZE - 8192) & ~15
        regs['rflags'] = sum(rnd.randrange(2) << b for b in s._flags.values())
        for f, b in s._flags.items():
            m.S[f] = regs['rflags'] >> b & 1
        if fp:
            regs['mxcsr'] = m.S['mxcsr'] = s.rand_value('mxcsr', rnd)
            for j in range(16):
                regs[f'xmm{j}'] = m.R['xmm'][j] = s.rand_value('xmm', rnd)
                regs[f'xmmh{j}'] = m.R['xmmh'][j] = s.rand_value('xmmh', rnd)

    def q_load(s, regs, fused):
        out = [f'mov rsp, {regs[4]}']
        for j in fused:
            if f'xmm{j}' in regs:
                out += [f'mov rax, {regs[f"xmm{j}"]}', f'movq xmm{j}, rax', f'mov rax, {regs[f"xmmh{j}"]}',
                        f'q.hi.set xmm{j}, rax']
        if 'mxcsr' in regs:
            out += [f'mov rax, {regs["mxcsr"]}', 'q.mxcsr.set rax']
        out += [f'mov rax, {regs["rflags"] | 2}', 'q.flags.set rax']
        names = ['rax', 'rcx', 'rdx', 'rbx', 'rsp', 'rbp', 'rsi', 'rdi'] + [f'r{k}' for k in range(8, 16)]
        return out + [f'mov {names[k]}, {v}' for k, v in regs.items() if isinstance(k, int)]

    def q_dump(s, at, regs, fused):
        names = ['rax', 'rcx', 'rdx', 'rbx', 'rsp', 'rbp', 'rsi', 'rdi'] + [f'r{k}' for k in range(8, 16)]
        out = [f'mov r15, {at}'] + [f'mov [r15 + {8 * j}], {names[j]}' for j in s.q_int]
        out += [f'mov rsp, {at} + {BLOCK}']          # the block may move rsp: the helpers use the stack
        out += ['q.flags.get rax', 'mov [r15 + 128], rax']
        if 'mxcsr' in regs:
            out += ['q.mxcsr.get rax', 'mov [r15 + 136], rax']
            for j in fused:
                out += [f'movq rax, xmm{j}', f'mov [r15 + {144 + 8 * j}], rax',
                        f'q.hi.get rax, xmm{j}', f'mov [r15 + {272 + 8 * j}], rax']
        return out

    def q_sys(s, n, *args):
        regs = ['rdi', 'rsi', 'rdx']
        return [f'mov {regs[k]}, {a}' for k, a in enumerate(args)] + [f'mov rax, {({64: 1, 93: 60})[n]}', 'syscall']

    def q_syscall(s, R):
        a = R['reg']
        return {1: 64, 60: 93}.get(a[0], a[0]), a[7], a[6], a[2], lambda v: a.__setitem__(0, v)


ISAS = {'rv64': Rv64, 'a64': A64, 'x64': X64}

# ---------------------------------------------------------------- assembling


def assemble(isa, stmts, lib=None):
    """Assemble each statement (a list of lines) at its own label. Returns [(bytes, address) or None]."""
    lib = lib or isa.libpath
    todo = list(range(len(stmts)))
    out = [None] * len(stmts)
    with tempfile.TemporaryDirectory() as td:
        while todo:
            src = [f'include "{lib}"', f'org {isa.code}']
            where = {}
            for i in todo:
                src.append(f'mc{i}:')
                for line in stmts[i]:
                    where[len(src) + 1] = i
                    src.append(line)
            src.append('mc_end:')
            open(f'{td}/t.fi', 'w').write('\n'.join(src) + '\n')
            p = subprocess.run([FIAT, '--names', f'{td}/n', f'{td}/t.fi', f'{td}/o'], capture_output=True, text=True)
            if p.returncode:
                bad = {where[int(m.group(1))] for m in re.finditer(r't\.fi:(\d+):', p.stderr) if int(m.group(1)) in where}
                if not bad:
                    raise RuntimeError(p.stderr[-2000:])
                todo = [i for i in todo if i not in bad]
                continue
            names = {}
            for line in open(f'{td}/n'):
                n, v, *_ = line.split()
                names[n] = int(v)
            img = open(f'{td}/o', 'rb').read()
            order = todo + ['end']
            for a, b in zip(order, order[1:]):
                lo, hi = names[f'mc{a}'], names[f'mc_end' if b == 'end' else f'mc{b}']
                out[a] = (img[lo - isa.code:hi - isa.code], lo)
            break
    return out

# ---------------------------------------------------------------- tests


class Test:
    def __init__(s, rule, lines, regs, why):
        s.rule, s.lines, s.regs, s.why = rule, lines, regs, why
        s.code = s.at = None


def operand(rnd, cls_regs, cap, cls, isa=None):
    if cls:
        return rnd.choice(cls_regs[cls])
    special = isa.operand(cap, rnd) if isa else None
    if special is not None:
        return special
    r = rnd.random()
    if r < .15:                    # small aligned offsets: compressed and scaled forms accept little else
        return str(rnd.randrange(0, 256, rnd.choice([1, 2, 4, 8, 16])))
    if r < .3:
        return str(rnd.choice(EDGE))
    if r < .55:
        return f'$ + {rnd.choice([0, 2, 4, 6, 8, 12, 16, 32, -2, -4, -8, -16, 2046, -2048, 4094, -4096, 4096, 256, -256, 0x7FFFE, -0x80000, 0xFFFFE, -0x100000])}'
    if r < .8:
        return str(rnd.randrange(-4096, 4096))
    return str(rnd.getrandbits(rnd.choice([5, 6, 12, 20, 32, 64])) - (rnd.random() < .3) * (1 << 63))


def statement(rule, rnd, cls_regs, isa=None):
    made = isa.make_statement(rule, rnd, cls_regs) if isa else None
    if made:
        return made
    parts = []
    for item in rule.pat:
        if item[0] == 'lit':
            parts.append(mn.text([item[1]]))
        else:
            parts.append(operand(rnd, cls_regs, item[1], item[2], isa))
    head, rest = parts[0], ' '.join(parts[1:]).replace(' ,', ',').replace('[ ', '[').replace(' ]', ']')
    return f'{head} {rest}'.strip()


def rand_regs(isa, rnd, addr_bias=.4):
    regs = {}
    for f, n in isa.files.items():
        for i in range(n):
            v = isa.rand_value(f, rnd)
            if v is None:
                r = rnd.random()
                if r < .3:
                    v = rnd.choice(EDGE)
                elif r < .3 + addr_bias:
                    v = SCR + rnd.randrange(SCR_SIZE) & ~rnd.choice([0, 0, 1, 3, 7])
                else:
                    v = rnd.getrandbits(64)
            regs[f, i] = v & M if i != isa.lib.files.get(f, (0, None))[1] else 0
    for n in isa.uc_scalars:  # scalar state the emulator exposes
        regs['st', n] = isa.rand_value(n, rnd)
    return regs

# ---------------------------------------------------------------- running


class Machine(mn.Machine):
    pass


def run_meaning(isa, lib, t, undef):
    """Execute the meanings of the test's statements, as written, over the bytes they emitted."""
    m = mn.Machine(lib, fill)
    for (f, i), v in t.regs.items():
        if f == 'st':
            m.S[i] = v
        elif f in m.R:
            m.R[f][i] = v
    for k, b in enumerate(t.code):
        m.mem.b[t.at + k] = b
    m.mem.writes = set()
    sizes, addr, labels = t.sizes, t.at, {}
    pc, trap, steps = t.at, None, 0
    while t.at <= pc < t.at + len(t.code) and steps < 64:
        k = t.starts.index(pc) if pc in t.starts else None
        if k is None:
            return m, pc, f'pc {pc:#x} inside a statement'
        found = lib.find(t.lines[k])
        if not found:
            return m, pc, f'no meaning: {t.lines[k]}'
        ir = lib.bind(found[0], found[1], {'$': pc})
        pc, trap = mn.Concrete.build(ir, pc, sizes[k], m.bits, lib)(m.R, m.S, m.mem, undef)
        steps += 1
        if trap:
            pc = t.starts[k]
            break
    return m, pc, trap


def run_unicorn(isa, t):
    from unicorn import Uc, UcError, UC_HOOK_CODE, UC_HOOK_INTR, UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_WRITE, \
        UC_MEM_FETCH_UNMAPPED
    u = Uc(isa.uc_arch, isa.uc_mode)
    if isa.uc_cpu is not None:
        u.ctl_set_cpu_model(isa.uc_cpu)
    lo, hi = t.at & ~0xFFF, (t.at + len(t.code) + 0xFFF) & ~0xFFF
    page = bytearray(fill(a) for a in range(lo, hi))
    page[t.at - lo:t.at - lo + len(t.code)] = t.code
    u.mem_map(lo, hi - lo)
    u.mem_write(lo, bytes(page))
    isa.uc_setup(u)
    for (f, i), v in t.regs.items():
        if f == 'st':
            isa.uc_set(u, i, v)
        else:
            isa.uc_wr(u, f, i, v)
    end = t.at + len(t.code)
    st = {'trap': None, 'left': None, 'writes': set(), 'bad': None}

    def on_code(uc, addr, size, _):
        if not t.at <= addr < end:
            st['left'] = addr
            uc.emu_stop()

    def on_intr(uc, intno, _):
        st['trap'] = isa.trap_of(intno)
        uc.emu_stop()

    def on_unmapped(uc, kind, addr, size, value, _):
        if kind == UC_MEM_FETCH_UNMAPPED:
            st['left'] = addr
            return False
        base = addr & ~0xFFF
        for p in range(base, (addr + size + 0xFFF) & ~0xFFF, 0x1000):
            try:
                uc.mem_map(p, 0x1000)
                uc.mem_write(p, bytes(fill(a) for a in range(p, p + 0x1000)))
            except UcError:
                st['bad'] = f'cannot map {addr:#x}'
                return False
        return True

    def on_write(uc, kind, addr, size, value, _):
        for k in range(size):
            st['writes'].add((addr + k) & M)

    u.hook_add(UC_HOOK_CODE, on_code)
    u.hook_add(UC_HOOK_INTR, on_intr)
    u.hook_add(UC_HOOK_MEM_UNMAPPED, on_unmapped)
    u.hook_add(UC_HOOK_MEM_WRITE, on_write)
    try:
        u.emu_start(t.at, end, count=64)
    except UcError as e:
        if st['left'] is None and st['trap'] is None:
            return None, st['bad'] or f'unicorn: {e}'
    pc = st['left'] if st['left'] is not None else u.reg_read(isa.uc_pc())
    if st['trap']:
        pc = u.reg_read(isa.uc_pc())
    regs = {(f, i): isa.uc_rd(u, f, i) for f, n in isa.files.items() for i in range(n)}
    regs.update({('st', n): isa.uc_get(u, n) for n in isa.uc_scalars})
    return (regs, pc, st['trap'], st['writes'], u), st['bad']


def compare(isa, lib, t):
    """None if the meaning agrees with Unicorn; else a description. Raises Skip for tests the oracle cannot run."""
    q = isa.quirk(t)
    if q:
        raise Skip(q)
    got, bad = run_unicorn(isa, t)
    if got is None:
        raise Skip(bad)
    uregs, upc, utrap, uwrites, u = got
    a, apc, atrap = run_meaning(isa, lib, t, lambda: 0)
    b, bpc, _ = run_meaning(isa, lib, t, lambda: M)
    if utrap == 'illegal' and atrap != 'illegal':
        raise Skip('the emulator does not know this instruction')
    if atrap and atrap.startswith('pc '):
        raise Skip('a branch into the middle of its own statement')
    if atrap and atrap.startswith('no meaning'):
        return atrap
    if any(t.at <= x < t.at + len(t.code) for x in a.mem.writes):
        raise Skip('a store into its own code')
    if any(x >> 47 for x in a.mem.reads | a.mem.writes):
        raise Skip('an address beyond the emulator\'s physical address width')
    if isa.canonical and not atrap and apc >> 47:
        raise Skip('a jump outside the user half of the address space')
    diffs = []
    for (f, i), v in sorted(uregs.items(), key=str):
        if f != 'st' and i == lib.files.get(f, (0, None))[1]:
            continue          # the zero register
        mv, mv2 = (a.S[i], b.S[i]) if f == 'st' else (a.R[f][i], b.R[f][i])
        if f == 'st' and i in isa.uc_blind:     # bits the emulator does not maintain
            v, mv, mv2 = (x & ~isa.uc_blind[i] for x in (v, mv, mv2))
        if mv != mv2:
            continue          # undefined: any value is right
        if mv != v:
            diffs.append(f'{i if f == "st" else f + str(i)}: emulator {v:#x}, meaning {mv:#x}')
    for x in sorted(uwrites | a.mem.writes):
        try:
            uv = u.mem_read(x, 1)[0]
        except Exception:
            diffs.append(f'byte {x:#x}: the meaning wrote it, the emulator never touched its page')
            break
        mv = a.mem.b.get(x, fill(x))
        if uv != mv:
            diffs.append(f'byte {x:#x}: emulator {uv:#04x}, meaning {mv:#04x}')
            break
    if (utrap or None) != (atrap or None):
        diffs.append(f'trap: emulator {utrap}, meaning {atrap}')
    elif not utrap and apc != upc and apc == bpc:      # a next pc that differs between the runs is undefined
        diffs.append(f'next pc: emulator {upc:#x}, meaning {apc:#x}')
    return '; '.join(diffs) or None


class Skip(Exception):
    pass

# ---------------------------------------------------------------- Z3 inputs


def z3_models(queries):
    """queries: list of (decls set, formula, names). Returns a list of {name: value} or None per query."""
    if not queries:
        return []
    lines = ['(set-logic QF_ABV)']
    for decls, formula, names in queries:
        lines.append('(push)')
        lines += [f'(declare-const {d} (_ BitVec 64))' for d in sorted(decls)]
        lines.append('(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))')
        lines.append(f'(assert {formula})')
        lines.append('(check-sat)')
        lines.append(f'(get-value ({" ".join(names)}))' if names else '(echo "none")')
        lines.append('(pop)')
    p = subprocess.run(['z3', '-t:4000', '-smt2', '-in'], input='\n'.join(lines) + '\n', capture_output=True, text=True)
    out, res = p.stdout, []
    chunks = re.split(r'^(sat|unsat|unknown|timeout)$', out, flags=re.M)
    # chunks: ['', verdict, rest, verdict, rest, ...]
    for k in range(1, len(chunks), 2):
        if chunks[k] != 'sat':
            res.append(None)
            continue
        vals = {m.group(1): int(m.group(2), 16) for m in re.finditer(r'\((\w+) #x([0-9a-f]+)\)', chunks[k + 1])}
        res.append(vals)
    while len(res) < len(queries):
        res.append(None)
    return res


def decls_of(*terms):
    out = set()
    for t in terms:
        out |= set(re.findall(r'\b((?:init_|undef_)[\w.]+)', str(t)))
    return {d for d in out if d != 'init_mem'}


def smt_paths(isa, lib, ir, here, size):
    s = mn.Smt(lib, prefix='init_')
    return s.run(ir, here, size)


def state_diff(isa, pa, pb):
    """Formula: the end states of two path sets differ."""
    terms = []
    for ca, sa, npa, ta in pa:
        for cb, sb, npb, tb in pb:
            ks = set(sa.regs) | set(sb.regs)
            d = [f'(distinct {mn.Smt.term(sa.get(*k))} {mn.Smt.term(sb.get(*k))})' for k in sorted(ks)]
            d += [f'(distinct {mn.Smt.term(sa.st(n))} {mn.Smt.term(sb.st(n))})'
                  for n in sorted(set(sa.scalars) | set(sb.scalars))]
            d.append(f'(distinct {mn.Smt.term(npa)} {mn.Smt.term(npb)})')
            if sa.mem != sb.mem:
                d.append(f'(not (= {sa.mem} {sb.mem}))')
            if ta != tb:
                d = ['true']
            conds = [c for c in (ca, cb) if c]
            terms.append(f'(and {" ".join(conds) or "true"} (or false {" ".join(d)}))')
    return f'(or false {" ".join(terms)})'


def mutants(ir):
    """One-site mistakes, as alternative IRs."""
    swaps = {('bin', '<'): ('call', 'ult'), ('bin', '>>'): ('call', 'lshr'), ('bin', '/'): ('call', 'udiv'),
             ('bin', '%'): ('call', 'urem'), ('call', 'ult'): ('bin', '<'), ('call', 'lshr'): ('bin', '>>'),
             ('call', 'udiv'): ('bin', '/'), ('call', 'urem'): ('bin', '%'), ('call', 'mulh'): ('call', 'mulhu'),
             ('call', 'mulhu'): ('call', 'mulh'), ('call', 'sext'): ('call', 'zext'), ('call', 'zext'): ('call', 'sext'),
             ('bin', '<='): ('call', 'ule'), ('call', 'ule'): ('bin', '<=')}
    strict = {('bin', '<'): ('bin', '<='), ('bin', '<='): ('bin', '<'), ('call', 'ult'): ('call', 'ule'),
              ('call', 'ule'): ('call', 'ult')}          # off by one at equality
    sites = []

    def walk_e(e, put):
        if e[0] in ('bin', 'call'):
            key = (e[0], e[1])
            args = list(e[2:]) if e[0] == 'bin' else list(e[2])
            for k2, f2 in [m[key] for m in (swaps, strict) if key in m]:
                sites.append(lambda put=put, e=e, k2=k2, f2=f2, args=args:
                             put((k2, f2, *args) if k2 == 'bin' else (k2, f2, list(args))))
            if e[0] == 'call' and e[1] in ('sext', 'zext') and args[0][0] == 'k':
                for dn in (-1, 1):
                    n = args[0][1] + dn
                    if 1 <= n <= 64:
                        sites.append(lambda put=put, e=e, n=n, args=args: put(('call', e[1], [('k', n), args[1]])))
            if e[0] == 'bin' and e[1] == '&':
                sites.append(lambda put=put, a=args[0]: put(a))
                sites.append(lambda put=put, a=args[1]: put(a))
            for j, a in enumerate(args):
                if e[0] == 'bin':
                    walk_e(a, lambda x, put=put, e=e, j=j: put(tuple(e[:2 + j]) + (x,) + tuple(e[3 + j:])))
                else:
                    walk_e(a, lambda x, put=put, e=e, j=j: put(('call', e[1], e[2][:j] + [x] + e[2][j + 1:])))
        elif e[0] == 'un':
            walk_e(e[2], lambda x, put=put, e=e: put(('un', e[1], x)))

    def walk_s(body, put):
        for j, st in enumerate(body):
            def put_st(new, j=j, put=put, body=body):
                return put(body[:j] + [new] + body[j + 1:])
            k = st[0]
            if k == 'if':
                walk_e(st[1], lambda x, st=st, p=put_st: p(('if', x, st[2], st[3])))
                walk_s(st[2], lambda b, st=st, p=put_st: p(('if', st[1], b, st[3])))
                walk_s(st[3], lambda b, st=st, p=put_st: p(('if', st[1], st[2], b)))
            elif k == 'store':
                for a in (1, 2, 3):
                    walk_e(st[a], lambda x, st=st, a=a, p=put_st: p(st[:a] + (x,) + st[a + 1:]))
            elif k in ('wpc', 'wtmp', 'wst', 'wreg'):
                walk_e(st[-1], lambda x, st=st, p=put_st: p(st[:-1] + (x,)))
    walk_s(list(ir), lambda b: b)
    return [f() for f in sites]


def z3_tests(isa, lib, rule, stmt, at, size, rnd):
    """Initial register states for every path, and for every mutant a state telling it apart."""
    found = lib.find(stmt)
    if not found:
        return []
    ir = lib.bind(found[0], found[1], {'$': at})
    try:
        base = smt_paths(isa, lib, ir, at, size)
    except (ValueError, KeyError):
        return []
    queries = []
    names = [f'init_r{i}' for i in range(isa.files['reg'])]

    def ask(f):
        d = decls_of(f)
        return d | set(names), f, names + sorted(x for x in d if x.startswith('init_') and x not in names)
    conds = [c for c, _, _, _ in base if c]
    if len(conds) > 32:                      # orc.b has 256 paths; a sample is enough
        conds = rnd.sample(conds, 32)
    for c in conds:
        queries.append(ask(c))
    for mut in (mutants(ir)[:24] if len(base) <= 16 else ()):
        try:
            other = smt_paths(isa, lib, mut, at, size)
        except (ValueError, KeyError, IndexError, TypeError):
            continue
        if len(base) * len(other) > 256:     # the formula grows with path pairs (orc.b: 256 x 256)
            continue
        f = state_diff(isa, base, other)
        queries.append(ask(f))
    out = []
    for vals in z3_models(queries):
        if vals:
            regs = rand_regs(isa, rnd)
            for k, v in vals.items():
                m = re.fullmatch(r'init_r(\d+)', k)
                f = re.fullmatch(r'init_([a-z]+)(\d+)', k)
                if m:
                    regs['reg', int(m.group(1))] = v if int(m.group(1)) != isa.lib.files['reg'][1] else 0
                elif f and f.group(1) in isa.files:
                    regs[f.group(1), int(f.group(2))] = v
                elif k[5:] in isa.uc_scalars:
                    regs['st', k[5:]] = v & isa.mask(('st', k[5:]))
            out.append(regs)
    return out

# ---------------------------------------------------------------- the check


def make_tests(isa, rules, n, rnd, use_z3=True, reserved=()):
    cls_regs = {}
    for r in rules:
        for it in r.pat:
            if it[0] == 'cap' and it[2] and it[2] not in cls_regs:
                cls_regs[it[2]] = [x for x in isa.regs(it[2]) if isa.lib.regs[x][1] not in reserved] or isa.regs(it[2])
    per = max(1, n // max(1, len(rules)))
    tests, count = [], Counter()
    for attempt in range(12):
        want = []
        for r in rules:
            short = per - count[r.where]
            for _ in range(short * (2 + attempt) if short > 0 else 0):
                s = statement(r, rnd, cls_regs, isa)
                want.append((r, isa.prelude(r, s, rnd) + [s]))
        if not want:
            break
        for (r, lines), res in zip(want, assemble(isa, [w[1] for w in want])):
            if res is None or count[r.where] >= per:
                continue
            count[r.where] += 1
            t = Test(r, lines, rand_regs(isa, rnd), 'random')
            t.code, t.at = res
            tests.append(t)
    # sizes and starts of each line
    sized = assemble(isa, [[l] for t in tests for l in t.lines])
    k = 0
    for t in tests:
        t.sizes, t.starts, at = [], [], t.at
        for _ in t.lines:
            b, _ = sized[k] if sized[k] else (b'', 0)
            k += 1
            t.sizes.append(len(b))
            t.starts.append(at)
            at += len(b)
    tests = [t for t in tests if sum(t.sizes) == len(t.code)]
    # edge and solver-chosen states for a sample of each rule's statements
    extra = []
    by_rule = defaultdict(list)
    for t in tests:
        by_rule[t.rule.where].append(t)
    for where, ts in by_rule.items():
        for t in ts[:3]:
            for v in (0, 1, M, 1 << 63, (1 << 63) - 1):
                e = Test(t.rule, t.lines, {k: v & isa.mask(k) for k in t.regs}, 'edge')
                e.code, e.at, e.sizes, e.starts = t.code, t.at, t.sizes, t.starts
                extra.append(e)
            if use_z3:
                for regs in z3_tests(isa, isa.lib, t.rule, t.lines[-1], t.starts[-1], t.sizes[-1], rnd):
                    if t.lines[:-1]:
                        continue
                    e = Test(t.rule, t.lines, regs, 'z3')
                    e.code, e.at, e.sizes, e.starts = t.code, t.at, t.sizes, t.starts
                    extra.append(e)
    return tests + extra


def far_branch_tests(isa, rules):
    """Force the inverted skip in each far conditional expansion."""
    if isa.name == 'a64':
        head, stmt = 'b.lt', 'b.lt $ + 2097152'
        state = {('st', 'nf'): 0, ('st', 'vf'): 0}
    elif isa.name == 'rv64':
        head, stmt = 'blt', 'blt x16, x10, $ + 8192'
        state = {('reg', 16): 1, ('reg', 10): 0}
    else:
        return []
    rule = next((r for r in rules if r.head == head), None)
    if rule is None:
        return []
    test = Test(rule, [stmt], rand_regs(isa, random.Random(1)) | state, 'far fallthrough')
    (test.code, test.at), = assemble(isa, [[stmt]])
    assert len(test.code) == 8, f'{isa.name} {stmt}: expected a skip and a jump'
    test.sizes, test.starts = [len(test.code)], [test.at]
    return [test]


def check(isa, n, seed, heads=None, use_z3=True, lib=None, quiet=False):
    rnd = random.Random(seed)
    rules = [r for r in isa.rules() if not heads or r.head in heads]
    tests = make_tests(isa, rules, n, rnd, use_z3) + far_branch_tests(isa, rules)
    lib = lib or isa.lib
    bad, skipped, kinds, why = [], Counter(), Counter(), Counter()
    skipped_heads = defaultdict(set)
    ran = 0
    for t in tests:
        try:
            d = compare(isa, lib, t)
        except Skip as e:
            skipped[str(e)] += 1
            skipped_heads[str(e)].add(t.rule.head)
            continue
        ran += 1
        kinds[t.rule.head] += 1
        why[t.why] += 1
        if d:
            bad.append((t, d))
    if not quiet:
        print(f'mcheck {isa.name}: {ran} tests ({", ".join(f"{k} {v}" for k, v in sorted(why.items()))}) '
              f'over {len(kinds)} rules; {len(bad)} differ from Unicorn')
        for reason, c in skipped.most_common():
            hs = sorted(skipped_heads[reason])
            print(f'  skipped {c}: {reason} ({" ".join(hs[:12])}{" ..." if len(hs) > 12 else ""})')
        untested = sorted({r.head for r in rules} - set(kinds))
        if untested:
            print(f'  not run by this oracle: {" ".join(untested)}')
        by = Counter(t.rule.head for t, _ in bad)
        if len(by) > 1:
            print('  differ by rule: ' + ' '.join(f'{h} {c}' for h, c in by.most_common()))
        shown = set()
        for t, d in [x for x in bad if not (x[0].rule.head in shown or shown.add(x[0].rule.head))][:24]:
            regs = ', '.join(f'x{i}={v:#x}' for (f, i), v in sorted(t.regs.items()) if f == 'reg' and any(f'x{i}' in re.findall(r'x\d+', l) for l in t.lines))
            print(f'  DIFFER {" / ".join(t.lines)}  [{t.code.hex()}] ({t.why}; {regs}): {d}')
    return ran, bad, set(kinds)

# ---------------------------------------------------------------- the QEMU tier: one program, many tests

QSCR, QSIZE = 0x401000, 0x10000         # scratch memory inside the image, filled with fill(address)
BLOCK = 512                              # dump bytes per test: x1..x30, fcsr at 248, then f0..f31


def pc_targets(m):
    """Captures a meaning branches to: {name: 'abs' | 'rel'}; 'indirect' if pc comes from a register or temp."""
    out = {}
    caps = {it[1] for it in m.pat if it[0] == 'cap' and not it[2]}

    def walk(body):
        for st in body:
            if st[0] == 'if':
                walk(st[2])
                walk(st[3])
            elif st[0] == 'set' and st[1] == 'pc':
                e = st[2]
                if e == ('v', 'pc.next'):
                    continue
                if e[0] == 'v' and e[1] in caps:
                    out[e[1]] = 'abs'
                elif e[0] == 'bin' and e[1] == '+' and e[2] == ('v', 'pc') and e[3][0] == 'v' and e[3][1] in caps:
                    out[e[3][1]] = 'rel'
                else:
                    out['?'] = 'indirect'
    walk(m.body)
    return out


class Program:
    """Execute a program's own statements by meaning, from the source (no decoder): the assembly direction."""

    def __init__(s, isa, lib, lines, image, names, labels_at):
        s.isa, s.lib = isa, lib
        s.at = labels_at          # address -> (line index, size)
        s.lines = lines
        s.m = mn.Machine(lib)          # memory outside the image is .bss: zero
        s.m.S.update(isa.q_reset)       # state a process starts with (x86-64 MXCSR)
        base = names['image']
        for k, b in enumerate(image):
            s.m.mem.b[base + k] = b
        s.names = names
        s.out = bytearray()
        s.cache = {}

    def step_fn(s, pc, undef):
        if pc not in s.cache:
            if pc not in s.at:
                raise RuntimeError(f'pc {pc:#x} is not the start of a statement')
            k, size = s.at[pc]
            found = s.lib.find(s.lines[k])
            if not found:
                raise RuntimeError(f'no meaning: {s.lines[k]}')
            ir = s.lib.bind(found[0], found[1], ChainMap({"$": pc}, s.names))
            s.cache[pc] = mn.Concrete.build(ir, pc, size, s.m.bits, s.lib)
        return s.cache[pc]

    def run(s, start, undef=lambda: 0, limit=10 ** 7):
        pc, R, S, mem = start, s.m.R, s.m.S, s.m.mem
        lo, hi = s.names['image'], s.names['bss_end']
        for _ in range(limit):
            mem.reads.clear()
            mem.writes.clear()
            pc2, trap = s.step_fn(pc, undef)(R, S, mem, undef)
            for a in mem.reads | mem.writes:
                if not lo <= a < hi:
                    raise RuntimeError(f'{s.lines[s.at[pc][0]]} at {pc:#x} touches unmapped {a:#x}')
            if trap == s.isa.q_trap:
                n, a0, a1, a2, ret = s.isa.q_syscall(R)
                if n == 64:
                    s.out += bytes(mem.load(1, a1 + k) for k in range(a2))
                    ret(a2)
                elif n == 93:
                    return a0
                else:
                    raise RuntimeError(f'syscall {n}')
            elif trap:
                raise RuntimeError(f'trap {trap} at {pc:#x}')
            pc = pc2
        raise RuntimeError('step limit')


def qemu_tests(isa, rules, n, rnd):
    """Blocks for one program: (rule, lines, regs), an equal share per rule.

    Targets become labels; registers are fitted so memory falls inside the scratch area.
    Operands are drawn at random and kept when they assemble and fit, retrying rules still short."""
    cls_regs = {}
    for r in rules:
        for it in r.pat:
            if it[0] == 'cap' and it[2] and it[2] not in cls_regs:
                cls_regs[it[2]] = [x for x in isa.regs(it[2]) if isa.lib.regs[x][1] not in isa.reserved_qemu]
    usable = []
    for r in rules:
        tg = pc_targets(r.meaning)
        if 'indirect' in tg.values() or r.head in ('ecall', 'svc') + isa.trap_only + isa.q_skip:
            continue
        usable.append((r, tg))
    per = max(1, n // max(1, len(usable)))
    blocks, count, label = [], Counter(), 0
    for attempt in range(12):
        want = []
        for r, tg in usable:
            short = per - count[r.where]
            for _ in range(short * (2 + 2 * attempt) if short > 0 else 0):
                made = isa.make_statement(r, rnd, cls_regs) if not tg else None
                parts = [made] if made else []
                for item in (() if made else r.pat):
                    if item[0] == 'lit':
                        parts.append(mn.text([item[1]]))
                    elif item[1] in tg:
                        parts.append(f'T{label}' if tg[item[1]] == 'abs' else f'T{label} - $')
                    else:
                        parts.append(operand(rnd, cls_regs, item[1], item[2], isa))
                stmt = (parts[0] + ' ' + ' '.join(parts[1:]).replace(' ,', ',').replace('[ ', '[').replace(' ]', ']')).strip()
                if '$' in stmt and not tg:
                    continue                  # an address relative to the test's own place: not where the block lands
                lines = isa.prelude(r, stmt, rnd) + [stmt]
                if tg:
                    lines += [isa.q_mark, f'T{label}:']
                label += 1
                want.append((r, lines))
        if not want:
            break
        for (r, lines), res in zip(want, assemble(isa, [w[1] for w in want])):
            if res is None or count[r.where] >= per:
                continue
            regs = fit_regs(isa, isa.lib, lines, rnd, isa.fp_rule(r))
            if regs is not None and isa.q_reject(r, lines[-1], lambda f, j: regs[f'{f}{j}']):
                regs = None
            if regs is not None:
                count[r.where] += 1
                blocks.append((r, lines, regs))
    rnd.shuffle(blocks)
    return blocks


def fit_regs(isa, lib, lines, rnd, fp=False, want_trap=False, tries=40):
    """Registers for a block such that its meaning touches only scratch memory and does not trap (with
    want_trap: such that its last line traps, whatever `undefined` is; then (regs, trap)).
    Integer registers are keyed by number; with fp, also 'f0'..'f31' and 'fcsr'."""
    for _ in range(tries):
        regs = {}
        for i in isa.q_int:
            r = rnd.random()
            regs[i] = (QSCR + 4096 + rnd.randrange(QSIZE - 8192) if r < .6 else rnd.choice(EDGE) if r < .8
                       else rnd.getrandbits(64)) & M
        m = mn.Machine(lib, fill)
        for i, v in regs.items():
            m.R['reg'][i] = v
        isa.q_fit(m, regs, rnd, fp)
        ok, trapped = True, None
        try:
            for l in lines:
                if l.endswith(':') or l == isa.q_mark:
                    continue
                found = lib.find(l.replace('$', '0'))
                if not found:
                    break
                ir = lib.bind(found[0], found[1], {'$': 0, **{w: 0 for w in re.findall(r'T\d+', l)}})
                if want_trap and l == lines[-1]:
                    m2 = mn.Machine(lib, fill)
                    m2.R = {f: list(v) for f, v in m.R.items()}
                    m2.S = dict(m.S)
                    _, other = mn.Concrete.build(ir, 0, 4, m.bits, lib)(m2.R, m2.S, m2.mem, lambda: M)
                _, trap = mn.Concrete.build(ir, 0, 4, m.bits, m.lib)(m.R, m.S, m.mem, lambda: 0)
                if trap:
                    if want_trap and l == lines[-1] and trap == other:
                        trapped = trap
                    else:
                        ok = False
        except (KeyError, RuntimeError):
            ok = False
        acc = m.mem.reads | m.mem.writes
        if ok and all(QSCR <= a < QSCR + QSIZE for a in acc) and bool(trapped) == want_trap:
            return (regs, trapped) if want_trap else regs
    return None


CHUNK = 1000                             # blocks per QEMU program: assembly time grows faster than size


def check_qemu(isa, n, seed, heads=None, quiet=False):
    rnd = random.Random(seed)
    rules = [r for r in isa.rules() if not heads or r.head in heads]
    blocks = qemu_tests(isa, rules, n, rnd)
    bad, fails, kept = [], [], []
    for k in range(0, len(blocks), CHUNK):
        b, q, ran = qemu_program(isa, blocks[k:k + CHUNK], quiet)
        bad += b
        kept += ran
        if q.returncode:
            fails.append(f'qemu exit {q.returncode}: {q.stderr.decode()[-200:]}')
    blocks = kept
    kinds = Counter(r.head for r, _, _ in blocks)
    if not quiet:
        progs = (len(blocks) + CHUNK - 1) // CHUNK
        print(f'mcheck {isa.name} qemu: {len(blocks)} tests over {len(kinds)} rules in {progs} program(s); '
              f'{len(bad)} differ from QEMU' + (f' ({"; ".join(fails)})' if fails else ''))
        untested = sorted({r.head for r in rules} - set(kinds))
        if untested:
            print(f'  not run by this oracle: {" ".join(untested)}')

        def nm(k):
            return f'x{k}' if isinstance(k, int) else k
        for lines, regs, what in bad[:10]:
            print(f'  DIFFER {" / ".join(l for l in lines if not l.endswith(":"))}: {", ".join(what)}  '
                  f'({", ".join(f"{nm(k)}={v:#x}" for k, v in regs.items() if k == "fcsr" or any(nm(k) in re.findall(r"[xf]\d+", l) for l in lines))})')
    return len(blocks), bad, set(kinds)


def helper_lib(isa, td):
    """The ISA's library plus the QEMU tier's helper rules (with meanings), as one file to include."""
    if not isa.q_helpers:
        return isa.libpath, isa.lib
    open(f'{td}/h.fi', 'w').write(f'include "{isa.libpath}"\n{isa.q_helpers}')
    return f'{td}/h.fi', mn.Lib(f'{td}/h.fi')


def faulting_statement(isa, elf, names, td):
    """Rerun a program QEMU killed with a signal, tracing it: the index of the body line that faulted.
    A translation block ends just before an instruction that faults when translated, or at one that faults
    when run; the last block executed covers the fault."""
    run_qemu([isa.qemu_bin, '-cpu', 'max', '-d', 'exec,nochain,in_asm', '-D', f'{td}/trace', elf],
                   capture_output=True, timeout=600)
    log = open(f'{td}/trace').read()
    starts = [int(m.group(1), 16) for m in re.finditer(r'Trace \d+: 0x[0-9a-f]+ \[[0-9a-f]+/([0-9a-f]+)/', log)]
    if not starts:
        return None
    last, size = starts[-1], 0
    for tb in log.split('IN:'):
        m = re.search(r'0x([0-9a-f]+):', tb)
        if m and int(m.group(1), 16) == last:
            size = sum(len(x) for x in re.findall(r'OBJD-T: ([0-9a-f]+)', tb)) // 2
    qs = sorted((v, int(k[1:])) for k, v in names.items() if re.fullmatch(r'Q\d+', k))
    hit = [k for v, k in qs if last <= v < last + size + 4]
    return hit[-1] if hit else None


def _no_core():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run_qemu(args, **kw):
    """subprocess.run for qemu-user. QEMU dies by a guest's fatal signal, so a trapping test would leave a core file
    of QEMU itself; on CI runners the crash handler takes about a second for each (`#132`). Exit codes are the same."""
    return subprocess.run(args, preexec_fn=_no_core, **kw)


def qemu_program(isa, blocks, quiet):
    """Assemble the blocks into one program, run it on QEMU and by meaning, compare the dumps."""
    killed = []
    with tempfile.TemporaryDirectory() as td:
        libpath, lib = helper_lib(isa, td)
        open(f'{td}/scr.bin', 'wb').write(bytes(fill(a) for a in range(QSCR, QSCR + QSIZE)))
        while True:
            src = [f'include "{libpath}"', f'let ELF_MACHINE = {isa.elf_machine}', f'include "{ROOT}/lib/elf.fi"',
                   f'fill {QSCR} - $', 'scr:', f'emit 1, file("{td}/scr.bin")', 'start:']
            body, owner = [], []
            for i, (r, lines, regs) in enumerate(blocks):
                fused = sorted({int(x) for l in lines for x in re.findall(r'\b(?:[fds]|xmm)(\d+)\b', l)})
                part = isa.q_load(regs, fused) + lines + isa.q_dump(f'dump + {BLOCK * i}', regs, fused)
                body += part
                owner += [i] * len(part)
            body += isa.q_sys(64, 1, 'dump', BLOCK * len(blocks)) + isa.q_sys(64, 1, QSCR, QSIZE) + isa.q_sys(93, 0)
            lab, line_of = [], {}
            for k, l in enumerate(body):
                if not l.endswith(':'):
                    lab.append(f'Q{k}:')
                line_of[len(src) + len(lab) + 1] = k
                lab.append(l)
            src += lab + ['image_end:', 'let dump = (image_end + 4095) & -4096',
                          f'let bss_end = dump + {BLOCK * len(blocks) + 4096}']
            open(f'{td}/q.fi', 'w').write('\n'.join(src) + '\n')
            p = subprocess.run([FIAT, '--names', f'{td}/n', f'{td}/q.fi', f'{td}/q.elf'], capture_output=True, text=True)
            if p.returncode:
                # an operand that assembled alone may not at the block's place in the program (an absolute target)
                m = re.search(r'q\.fi:(\d+):', p.stderr)
                k = line_of.get(int(m.group(1))) if m else None
                if k is None or k >= len(owner):
                    raise RuntimeError(p.stderr[-3000:])
                blocks = blocks[:owner[k]] + blocks[owner[k] + 1:]
                continue
            os.chmod(f'{td}/q.elf', 0o755)
            names = {}
            for line in open(f'{td}/n'):
                nm, v, *_ = line.split()
                names[nm] = int(v)
            q = run_qemu([isa.qemu_bin, '-cpu', 'max', f'{td}/q.elf'], capture_output=True, timeout=600)
            if q.returncode >= 0:
                break
            k = faulting_statement(isa, f'{td}/q.elf', names, td)
            if k is None or k >= len(owner):
                break
            r, lines, regs = blocks[owner[k]]
            killed.append((lines, regs, [f'QEMU signal {-q.returncode} at {body[k]}']))
            blocks = blocks[:owner[k]] + blocks[owner[k] + 1:]
        image = open(f'{td}/q.elf', 'rb').read()
        if os.environ.get('MCHECK_KEEP'):
            subprocess.run(['cp', f'{td}/q.elf', f'{td}/q.fi', f'{td}/n', os.environ['MCHECK_KEEP']])
    at = {}
    qs = sorted((v, int(k[1:])) for k, v in names.items() if re.fullmatch(r'Q\d+', k))
    ends = [v for v, _ in qs[1:]] + [names['image_end']]
    for (v, k), e in zip(qs, ends):
        at[v] = (k, e - v)
    results = []
    for undef in (lambda: 0, lambda: M):
        P = Program(isa, lib, body, image, names, at)
        try:
            P.run(names['start'], undef)
        except RuntimeError as e:
            P.out += f'<{e}>'.encode()
            if not quiet:
                print(f'  meaning run stopped: {e}')
        results.append(bytes(P.out))
    want, alt = results
    got = q.stdout
    bad = list(killed)
    for i, (r, lines, regs) in enumerate(blocks):
        a, b, c = (x[BLOCK * i:BLOCK * (i + 1)] for x in (got, want, alt))
        if a != b:
            names = isa.q_slots
            def word(x, j):
                return int.from_bytes(x[8 * j:8 * j + 8], 'little')
            # compare the bits that do not depend on `undefined` (an undefined flag leaves the rest of RFLAGS checked)
            blind = isa.q_blind(r)          # bits an oracle is known to get wrong for this rule
            regs_bad = [f'{names[j]} QEMU {word(a, j):#x} meaning {word(b, j):#x}' for j in range(64)
                        if (word(a, j) ^ word(b, j)) & ~(word(b, j) ^ word(c, j)) & ~blind.get(names[j], 0)]
            if regs_bad or len(a) != len(b):
                bad.append((lines, regs, regs_bad or ['missing dump']))
    scr_q, scr_m = got[BLOCK * len(blocks):], want[BLOCK * len(blocks):]
    if scr_q != scr_m:
        k = next((j for j in range(min(len(scr_q), len(scr_m))) if scr_q[j] != scr_m[j]), min(len(scr_q), len(scr_m)))
        bad.append((['(scratch memory)'], {}, [f'first difference at {QSCR + k:#x}']))
    return bad, q, blocks


def check_traps(isa, heads=None, quiet=False):
    """Statements that only trap (Unicorn rejects them; they would end the QEMU program): one tiny
    program each, whose QEMU signal must be the one the meaning's trap raises."""
    rnd = random.Random(0)
    rules = [r for r in isa.rules() if r.head in isa.trap_only and (not heads or r.head in heads)]
    bad, kinds = [], set()
    for r in rules:
        stmt = mn.text([it[1] if it[0] == 'lit' else ('n', 0) for it in r.pat])
        m = mn.Machine(isa.lib, fill)
        found = isa.lib.find(stmt)
        ir = isa.lib.bind(found[0], found[1], {'$': 0})
        _, trap = mn.Concrete.build(ir, 0, 4, m.bits, m.lib)(m.R, m.S, m.mem, lambda: 0)
        with tempfile.TemporaryDirectory() as td:
            open(f'{td}/t.fi', 'w').write('\n'.join([
                f'include "{isa.libpath}"', f'let ELF_MACHINE = {isa.elf_machine}', f'include "{ROOT}/lib/elf.fi"',
                'start:', stmt, *isa.q_sys(93, 0), 'image_end:', 'let bss_end = image_end']) + '\n')
            p = subprocess.run([FIAT, f'{td}/t.fi', f'{td}/t.elf'], capture_output=True, text=True)
            if p.returncode:
                raise RuntimeError(p.stderr[-2000:])
            os.chmod(f'{td}/t.elf', 0o755)
            q = run_qemu([isa.qemu_bin, '-cpu', 'max', f'{td}/t.elf'], capture_output=True, timeout=60)
        kinds.add(r.head)
        want = -isa.signal_of.get(trap, 0) if trap else 0
        if q.returncode != want:
            bad.append((stmt, f'meaning traps {trap!r}, QEMU exit {q.returncode}'))
    if not quiet:
        print(f'mcheck {isa.name} traps: {len(kinds)} trap-only rules; {len(bad)} differ from QEMU')
        for stmt, d in bad:
            print(f'  DIFFER {stmt}: {d}')
    return len(kinds), bad, kinds


def has_trap(body):
    return any(st[0] == 'trap' or st[0] == 'if' and (has_trap(st[2]) or has_trap(st[3])) for st in body)


def check_faults(isa, n, seed, heads=None, quiet=False):
    """Rules whose meaning may trap: for each, states where it does, one small program each, whose QEMU
    signal must be the trap's. The QEMU tier proper only runs states that do not trap."""
    rnd = random.Random(seed)
    rules = [r for r in isa.rules() if (not heads or r.head in heads) and has_trap(r.meaning.body)
             and r.head not in isa.trap_only + isa.q_skip and not pc_targets(r.meaning)]
    cls_regs = {}
    for r in rules:
        for it in r.pat:
            if it[0] == 'cap' and it[2] and it[2] not in cls_regs:
                cls_regs[it[2]] = [x for x in isa.regs(it[2]) if isa.lib.regs[x][1] not in isa.reserved_qemu]
    bad, kinds, ran = [], set(), 0
    with tempfile.TemporaryDirectory() as td:
        libpath, _ = helper_lib(isa, td)
        for r in rules:
            got = 0
            for attempt in range(40):
                if got >= n:
                    break
                stmt = statement(r, rnd, cls_regs, isa)
                if '$' in stmt:
                    continue
                lines = isa.prelude(r, stmt, rnd) + [stmt]
                fit = fit_regs(isa, isa.lib, lines, rnd, isa.fp_rule(r), want_trap=True, tries=20)
                if not fit:
                    continue
                regs, trap = fit
                shim = Test(r, lines, {**{('reg', k): v for k, v in regs.items() if isinstance(k, int)},
                                       **{('st', k): v for k, v in regs.items() if k == 'sp'}}, 'fault')
                if isa.q_quirk(shim):
                    continue
                fused = sorted({int(x) for l in lines for x in re.findall(r'\b(?:[fds]|xmm)(\d+)\b', l)})
                open(f'{td}/t.fi', 'w').write('\n'.join([
                    f'include "{libpath}"', f'let ELF_MACHINE = {isa.elf_machine}', f'include "{ROOT}/lib/elf.fi"',
                    'start:', *isa.q_load(regs, fused), *lines, *isa.q_sys(93, 0),
                    f'fill {QSCR} - $', 'scr:', f'fill {QSIZE}', 'image_end:', 'let bss_end = image_end']) + '\n')
                p = subprocess.run([FIAT, f'{td}/t.fi', f'{td}/t.elf'], capture_output=True, text=True)
                if p.returncode:
                    continue
                os.chmod(f'{td}/t.elf', 0o755)
                q = run_qemu([isa.qemu_bin, '-cpu', 'max', f'{td}/t.elf'], capture_output=True, timeout=60)
                got += 1
                ran += 1
                kinds.add(r.head)
                want = -isa.signal_of.get(trap, 0)
                if q.returncode != want:
                    bad.append((' / '.join(lines), f'meaning traps {trap!r} (signal {-want}), QEMU exit {q.returncode}'))
    if not quiet:
        print(f'mcheck {isa.name} faults: {ran} trapping states over {len(kinds)} rules; {len(bad)} differ from QEMU')
        for stmt, d in bad[:10]:
            print(f'  DIFFER {stmt}: {d}')
    return ran, bad, kinds


# ---------------------------------------------------------------- planted mistakes


PLANTS = {
    'x64': [
        ('x64.fi', 'cf = ult(a, b)', 'cf = ult(b, a)', 'sub', 'sub borrow reversed'),
        ('gen/x64-ext.fi', '    cf = lshr(d, c - 1) & 1', '    cf = lshr(d, c) & 1', 'shr', 'shr carry off by one'),
        ('gen/x64-ext.fi', '    r = d >> c', '    r = lshr(d, c)', 'sar', 'sar as logical'),
        ('gen/x64-ext.fi', 'means d = sext(32, s)', 'means d = s', 'movsx', 'movsxd zero-extending'),
        ('gen/x64-ext.fi', '    rax = q\n    rdx = m', '    rax = m\n    rdx = q', 'div', 'div quotient and remainder swapped'),
        ('gen/x64-ext.fi', 'means\n    if sf != of\n        d = s', 'means\n    if sf == of\n        d = s', 'cmovl', 'cmovl as ge'),
        ('gen/x64-ext.fi', '    a = rsp - 8\n    store(8, a, v)', '    a = rsp - 8\n    store(8, rsp, v)', 'push',
         'push storing above the new top'),
        ('x64.fi', 'pf = (cpop(r & 255) & 1) == 0', 'pf = (cpop(r & 255) & 1) != 0', 'add', 'parity inverted'),
        ('x64.fi', 'slice reg32 = reg[0:32] write zext', 'slice reg32 = reg[0:32] write merge', 'mov',
         '32-bit writes keeping the upper half'),
        ('gen/x64-ext.fi', '        zf = 1\n        pf = 1\n        cf = 1', '        zf = 1\n        pf = 1\n        cf = 0', 'ucomisd',
         'ucomisd unordered clearing CF'),
        ('gen/x64-ext.fi', 'x.jcc 13, t', 'x.jcc 12, t', 'jge', 'jge emitting jl'),
        ('x64.fi', '    emit 4, t - $ - 7\nend\nmeans d = t',
         '    emit 4, (t - $ - 7) ^ 1\nend\nmeans d = t', 'lea', 'RIP-relative lea displacement bit flipped'),
        ('gen/x64-ext.fi', 'emit 1, 0xEB, t - $ - 2', 'emit 1, 0xEB, (t - $ - 2) ^ 1',
         'jmp.short', 'short JMP displacement bit flipped'),
        ('gen/x64-ext.fi', 'emit 1, 0xE9\n    emit 4, t - $ - 5', 'emit 1, 0xE9\n    emit 4, (t - $ - 5) ^ 1',
         'jmp.near', 'near JMP displacement bit flipped'),
        ('x64.fi', 'emit 1, 0x70|cc, t - $ - 2', 'emit 1, 0x70|cc, (t - $ - 2) ^ 1',
         'jl', 'short JCC displacement bit flipped'),
        ('x64.fi', 'emit 1, 0x0F, 0x80|cc\n    emit 4, t - $ - 6',
         'emit 1, 0x0F, 0x80|cc\n    emit 4, (t - $ - 6) ^ 1', 'jl', 'near JCC displacement bit flipped'),
        ('x64.fi', 'emit 1, 0xE8\n    emit 4, t - $ - 5',
         'emit 1, 0xE9\n    emit 4, t - $ - 5', 'call', 'CALL omits the return address push'),
        ('x64.fi', '0xFF, 0xD0|(r&7)', '0xFF, 0xD0|((r^1)&7)',
         'call', 'CALL target register bit flipped'),
        ('gen/x64-ext.fi', '0x50|(r&7)', '0x50|((r^1)&7)',
         'push', 'PUSH data register bit flipped'),
        ('gen/x64-ext.fi', '0x58|(r&7)', '0x58|((r^1)&7)',
         'pop', 'POP data register bit flipped'),
        ('x64.fi', 'x.rr 0x89, s, d', 'x.rr 0x89, s, (d^1)',
         'mov', 'MOV destination register bit flipped'),
        ('x64.fi', 'x.rr 0x89, s, d', 'x.rr 0x89, (s^1), d',
         'mov', 'MOV source register bit flipped'),
        ('x64.fi', 'x.rr 0x01, s, d', 'x.rr 0x29, s, d',
         'add', 'ADD encoded as SUB'),
        ('x64.fi', 'x.rr 0x29, s, d', 'x.rr 0x01, s, d',
         'sub', 'SUB encoded as ADD'),
        ('x64.fi', 'x.rr 0x21, s, d', 'x.rr 0x09, s, d',
         'and', 'AND encoded as OR'),
        ('x64.fi', 'x.rr 0x09, s, d', 'x.rr 0x31, s, d',
         'or', 'OR encoded as XOR'),
        ('x64.fi', 'x.rr 0x31, s, d', 'x.rr 0x21, s, d',
         'xor', 'XOR encoded as AND'),
        ('gen/x64-ext.fi', '    d = i2f(64, s, 64, 1, rm)\n    e = fexc(i2f(64, s, 64, 1, rm))\n    mxcsr = mxcsr |',
         '    d = i2f(64, s, 64, 1, rm)\n    e = fexc(i2f(64, s, 64, 1, rm))\n    mxcsr = 0x1F80 |', 'cvtsi2sd',
         'cvtsi2sd replacing the sticky flags (QEMU only)'),
        ('gen/x64-ext.fi', 'cf = ult(r, a) | (c & (r == a))', 'cf = ult(r, a)', 'adc', 'adc losing the carry-in carry'),
        ('gen/x64-ext.fi', 'cf = !ult(b & 255, ', 'cf = ult(b & 255, ', 'bzhi', 'bzhi carry inverted (QEMU only)'),
        ('gen/x64-ext.fi', '    else\n        rax = d\n    end', '    else\n        rax = d\n        o0 = d\n    end', 'cmpxchg',
         'cmpxchg writing a register destination when the compare fails'),
    ],
    # (file under lib/, text, planted text, rule head, what): each must make the check fail
    'rv64': [
        ('gen/rv64-ext.fi', 'means d = s >> n', 'means d = lshr(s, n)', 'srai', 'srai as logical'),
        ('gen/rv64-ext.fi', 'means d = ult(s, v)', 'means d = s < v', 'sltiu', 'sltiu as signed'),
        ('gen/rv64-ext.fi', 'means d = sext(16, load(2, b + o))', 'means d = load(2, b + o)', 'lh', 'lh zero-extending'),
        ('gen/rv64-ext.fi', '    n = (s + o) & -2', '    n = s + o', 'jalr', 'jalr keeping bit 0'),
        ('gen/rv64-ext.fi', 'a, b\nmeans\n    if b == 0\n        d = -1\n    else\n        if (a ==',
         'a, b\nmeans\n    if b == 0\n        d = 0\n    else\n        if (a ==', 'div', 'div by zero giving 0'),
        ('gen/rv64-ext.fi', 'means d = sext(32, imm & 0xFFFFF000)', 'means d = imm & 0xFFFFF000', 'lui', 'lui zero-extending'),
        ('gen/rv64-ext.fi', 'means d = a - b', 'means d = b - a', 'sub', 'sub reversed'),
        ('gen/rv64-ext.fi', 'means d = sext(32, s1) >> (s2 & 31)', 'means d = sext(32, s1) >> (s2 & 63)', 'sraw',
         'sraw masking 63 (generated)'),
        ('gen/rv64-ext.fi', 'means d = cpop(s1)', 'means d = cpop(s1) + 1', 'cpop', 'cpop off by one (Zbb: QEMU only)'),
        ('gen/rv64-ext.fi', 'means x2 = x2 + imm', 'means x2 = x2 - imm', 'c.addi16sp', 'c.addi16sp subtracting'),
        ('gen/rv64-ext.fi', 'd = sext(32, f2i(64, a, 32, 0, r))', 'd = f2i(64, a, 32, 0, r)', 'fcvt.wu.d',
         'fcvt.wu.d zero-extending'),
        ('gen/rv64-ext.fi', 'fflags = fflags | fexc(fdiv(64, a, b, r))', 'fflags = fexc(fdiv(64, a, b, r))', 'fdiv.d',
         'fdiv.d replacing the accrued flags'),
        ('gen/rv64-ext.fi', 'd = fbox(32, (a & 0x7fffffff) | (~b & 0x80000000))', 'd = (a & 0x7fffffff) | (~b & 0x80000000)',
         'fsgnjn.s', 'fsgnjn.s not NaN-boxing (QEMU only)'),
        ('gen/rv64-ext.fi', 'means d = fbox(32, load(4, s1 + imm))', 'means d = load(4, s1 + imm)', 'flw',
         'flw not NaN-boxing (QEMU only)'),
        ('gen/rv64-ext.fi', 'rv.bcc 5, a, b, t', 'rv.bcc 4, a, b, t',
         'bge', 'bge emitting blt'),
        ('gen/rv64-ext.fi', '    emit 4, 0x40005013 | ((n & 0x3F) << 20) | (s << 15) | (d << 7)',
         '    emit 4, 0x00005013 | ((n & 0x3F) << 20) | (s << 15) | (d << 7)', 'srai', 'srai emitting srli'),
        ('gen/rv64-ext.fi', 'rule sltu d:reg, a:reg, b:reg => rv.r 0x00, 3, 0x33, d, a, b',
         'rule sltu d:reg, a:reg, b:reg => rv.r 0x00, 3, 0x33, d, b, a', 'sltu', 'sltu with operands swapped'),
        ('gen/rv64-ext.fi', 'rv.u 0x17, d, imm',
         'rv.u 0x17, d, imm ^ 0x1000', 'auipc', 'AUIPC displacement bit flipped'),
        ('rv64.fi', '(((off>>1)&0x3FF)<<21)', '((((off>>1)&0x3FF)<<21) ^ 0x400000)',
         'jal', 'JAL displacement bit flipped'),
        ('rv64.fi', 'rv.b f3, s1, s2, t - $', 'rv.b f3, s1, s2, (t - $) ^ 4',
         'blt', 'short BLT displacement bit flipped'),
        ('rv64.fi', 'rv.b f3 ^ 1, s1, s2, 8', 'rv.b f3 ^ 1, s1, s2, 12',
         'blt', 'far BLT skip displacement bit flipped'),
        ('gen/rv64-ext.fi', 'rv.jal d, t - $',
         'rv.jal (d & -2), t - $', 'jal', 'JAL clears the low destination bit'),
        ('gen/rv64-ext.fi', 'rv.i 0, 0x67, d, s, o', 'rv.i 0, 0x67, d, (s ^ 1), o',
         'jalr', 'JALR target register bit flipped'),
        ('gen/rv64-ext.fi', 'rv.s 3, s, b, o', 'rv.s 3, (s^1), b, o',
         'sd', 'SD data register bit flipped'),
        ('gen/rv64-ext.fi', 'rv.i 3, 0x03, d, b, o', 'rv.i 3, 0x03, (d^1), b, o',
         'ld', 'LD data register bit flipped'),
        ('gen/rv64-ext.fi', 'rv.i 0, 0x13, d, s, v', 'rv.i 0, 0x13, (d^1), s, v',
         'addi', 'ADDI destination register bit flipped'),
        ('gen/rv64-ext.fi', 'rv.i 0, 0x13, d, s, v', 'rv.i 0, 0x13, d, (s^1), v',
         'addi', 'ADDI source register bit flipped'),
        ('gen/rv64-ext.fi', 'rv.r 0x00, 0, 0x33, d, a, b', 'rv.r 0x20, 0, 0x33, d, a, b',
         'add', 'ADD encoded as SUB'),
        ('gen/rv64-ext.fi', 'rv.r 0x20, 0, 0x33, d, a, b', 'rv.r 0x00, 0, 0x33, d, a, b',
         'sub', 'SUB encoded as ADD'),
        ('gen/rv64-ext.fi', 'rv.r 0x00, 7, 0x33, d, a, b', 'rv.r 0x00, 6, 0x33, d, a, b',
         'and', 'AND encoded as OR'),
        ('gen/rv64-ext.fi', 'rv.r 0x00, 6, 0x33, d, a, b', 'rv.r 0x00, 4, 0x33, d, a, b',
         'or', 'OR encoded as XOR'),
        ('gen/rv64-ext.fi', 'rv.r 0x00, 4, 0x33, d, a, b', 'rv.r 0x00, 7, 0x33, d, a, b',
         'xor', 'XOR encoded as AND'),
    ],
    'a64': [
        ('a64.fi', '        d = sext(32, load(4, a + o))', '        d = load(4, a + o)', 'ldrsw', 'ldrsw zero-extending'),
        ('a64.fi', '    cf = ule(y, x)\n    vf = lshr((x ^ y) & (x ^ r), 63)\nend\n@from "Arm ARM A-profile, C6.2 CMP (SUBS with Rd=XZR, shifted',
         '    cf = ult(y, x)\n    vf = lshr((x ^ y) & (x ^ r), 63)\nend\n@from "Arm ARM A-profile, C6.2 CMP (SUBS with Rd=XZR, shifted',
         'cmp', 'cmp carry as strict borrow'),
        ('gen/a64-ext.fi', 'means\n    if !zf & (nf == vf)\n        d = n', 'means\n    if nf == vf\n        d = n', 'csel.gt', 'csel.gt as ge'),
        ('gen/a64-ext.fi', '    if m == 0\n        d = 0\n    else\n        d = udiv(n, m)', '    if m == 0\n        d = -1\n    else\n        d = udiv(n, m)',
         'udiv', 'udiv by zero giving -1'),
        ('gen/a64-ext.fi', 'means d = t & -4096', 'means d = t', 'adrp', 'adrp keeping the page offset'),
        ('gen/a64-ext.fi', '0x10000000|(((t-$)&3)<<29)|((((t-$)>>2)&0x7FFFF)<<5)|d',
         '(0x10000000|(((t-$)&3)<<29)|((((t-$)>>2)&0x7FFFF)<<5)|d) ^ 0x20000000',
         'adr', 'ADR displacement bit flipped'),
        ('gen/a64-ext.fi', 'emit 4, 0x14000000|(((t-$)>>2)&0x3FFFFFF)',
         'emit 4, (0x14000000|(((t-$)>>2)&0x3FFFFFF)) ^ 1', 'b', 'B displacement bit flipped'),
        ('a64.fi', '0x54000000|((((t-$)>>2)&0x7FFFF)<<5)|cc',
         '(0x54000000|((((t-$)>>2)&0x7FFFF)<<5)|cc) ^ 0x20',
         'b.lt', 'short B.cond displacement bit flipped'),
        ('a64.fi', 'emit 4, 0x54000040|(cc^1)', 'emit 4, 0x54000060|(cc^1)',
         'b.lt', 'far B.cond skip displacement bit flipped'),
        ('gen/a64-ext.fi', '0x94000000|(((t-$)>>2)&0x3FFFFFF)',
         '0x14000000|(((t-$)>>2)&0x3FFFFFF)', 'bl', 'BL omits the X30 write'),
        ('gen/a64-ext.fi', '0xD63F0000 | (n << 5)', '0xD63F0000 | ((n ^ 1) << 5)',
         'blr', 'BLR target register bit flipped'),
        ('a64.fi', '0xF81F0FE0|r', '0xF81F0FE0|(r^1)',
         'push', 'PUSH data register bit flipped'),
        ('a64.fi', '0xF84107E0|r', '0xF84107E0|(r^1)',
         'pop', 'POP data register bit flipped'),
        ('a64.fi', 'a.rrr 0xAA000000, d, 31, s', 'a.rrr 0xAA000000, (d^1), 31, s',
         'mov', 'MOV destination register bit flipped'),
        ('a64.fi', 'a.rrr 0xAA000000, d, 31, s', 'a.rrr 0xAA000000, d, 31, (s^1)',
         'mov', 'MOV source register bit flipped'),
        ('a64.fi', 'a.rrr 0x8B000000, d, n, m', 'a.rrr 0xCB000000, d, n, m',
         'add', 'ADD encoded as SUB'),
        ('a64.fi', 'a.rrr 0xCB000000, d, n, m', 'a.rrr 0x8B000000, d, n, m',
         'sub', 'SUB encoded as ADD'),
        ('gen/a64-ext.fi', 'a.rrr 0x8A000000, d, n, m', 'a.rrr 0xAA000000, d, n, m',
         'and', 'AND encoded as ORR'),
        ('gen/a64-ext.fi', 'a.rrr 0xAA000000, d, n, m', 'a.rrr 0xCA000000, d, n, m',
         'orr', 'ORR encoded as EOR'),
        ('gen/a64-ext.fi', 'a.rrr 0xCA000000, d, n, m', 'a.rrr 0x8A000000, d, n, m',
         'eor', 'EOR encoded as AND'),
        ('a64.fi', '    sp = sp - 16\n    store(8, sp, r)', '    store(8, sp - 8, r)\n    sp = sp - 16', 'push', 'push storing in the wrong slot'),
        ('gen/a64-ext.fi', '        d = fsub(64, n, m, 0)', '        d = fsub(64, m, n, 0)', 'fsub', 'fsub reversed'),
        ('gen/a64-ext.fi', '    if feq(64, n, m)\n            nf = 0\n            zf = 1\n            cf = 1',
         '    if feq(64, n, m)\n            nf = 0\n            zf = 1\n            cf = 0', 'fcmp', 'fcmp equal clearing C'),
        ('gen/a64-ext.fi', 'a.bcc 10, t', 'a.bcc 12, t', 'b.ge', 'b.ge emitting b.gt'),
        ('gen/a64-ext.fi', 'rule csel.eq d:reg, n:reg, m:reg => a.csel 0, d, n, m', 'rule csel.eq d:reg, n:reg, m:reg => a.csel 0, d, m, n',
         'csel.eq', 'csel.eq with operands swapped'),
        ('a64.fi', 'emit 4, 0x92800000|((~v)<<5)|d', 'emit 4, 0xD2800000|((~v)<<5)|d',
         'mov', 'mov emitting movz for movn'),
        ('gen/a64-ext.fi', '    if ((a & 15) + 8) > 16       ; FEAT_LSE2: inside one 16-byte block\n        trap "misaligned"\n    end\n    v = load(8, a)\n    store(8, a, v + s)',
         '    v = load(8, a)\n    store(8, a, v + s)', 'ldaddal', 'ldaddal ignoring alignment'),
    ],
}


def plant(isa_cls, n, seed):
    """Each planted mistake must make the check fail: Unicorn where it runs the rule, else QEMU."""
    ok = True
    name = isa_cls().name
    files = (f'{name}.fi', f'gen/{name}-ext.fi')
    for where, old, new, head, what in PLANTS[name]:
        # Site builds package every .fi under lib/, including concurrent mutations.
        with tempfile.TemporaryDirectory(prefix="mcheck-", dir=os.path.join(ROOT, 'build')) as td:
            os.makedirs(f'{td}/gen')
            for f in files:
                text = open(os.path.join(ROOT, 'lib', f)).read()
                if f == where:
                    assert text.count(old) >= 1, what      # a generated meaning may serve several forms
                    text = text.replace(old, new)
                open(f'{td}/{f}', 'w').write(text.replace('include "types.fi"', f'include "{ROOT}/lib/types.fi"'))
            isa = isa_cls(f'{td}/{name}.fi')
            caught = False
            for s in range(seed, seed + 3):
                ran, bad, _ = check(isa, n, s, {head}, quiet=True)
                oracle = 'Unicorn'
                if not ran or not bad:
                    ran2, bad, _ = check_qemu(isa, n, s, {head}, quiet=True)
                    oracle = 'QEMU'
                    if not bad:
                        ran2, bad, _ = check_faults(isa, 3, s, {head}, quiet=True)
                        oracle = 'QEMU (faults)'
                    ran = ran or ran2
                if bad:
                    caught = True
                    print(f'  caught   {what}: {len(bad)}/{ran} tests differ from {oracle} (seed {s})')
                    break
            if not caught:
                ok = False
                print(f'  MISSED   {what}')
    return ok


def main():
    faulthandler.enable()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(description='Check meanings against emulators')
    ap.add_argument('isa', choices=sorted(ISAS))
    ap.add_argument('--tests', type=int, default=3000)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--rule', action='append')
    ap.add_argument('--lib')
    ap.add_argument('--no-z3', action='store_true')
    ap.add_argument('--oracle', choices=['unicorn', 'qemu', 'both'], default='both')
    ap.add_argument('--plant', action='store_true')
    a = ap.parse_args()
    t0 = time.time()
    if a.plant:
        ok = plant(ISAS[a.isa], 60, a.seed)
        print(f'mcheck {a.isa}: planted mistakes {"all caught" if ok else "NOT all caught"} ({time.time() - t0:.0f}s)')
        sys.exit(0 if ok else 1)
    isa = ISAS[a.isa](a.lib)
    heads = set(a.rule) if a.rule else None
    failed, seen = False, set()
    if a.oracle in ('unicorn', 'both'):
        ran, bad, kinds = check(isa, a.tests, a.seed, heads, not a.no_z3)
        failed |= bool(bad) or (not heads and not ran)
        seen |= kinds
    if a.oracle in ('qemu', 'both'):
        ran, bad, kinds = check_qemu(isa, a.tests, a.seed, heads)
        failed |= bool(bad) or (not heads and not ran)
        seen |= kinds
        ran, bad, kinds = check_traps(isa, heads)
        failed |= bool(bad)
        seen |= kinds
        ran, bad, kinds = check_faults(isa, 3, a.seed, heads)
        failed |= bool(bad)
    rules = [r for r in isa.rules() if not heads or r.head in heads]
    # A single selected instruction may be known only to QEMU (e.g. rv64
    # cpop). Every requested head must actually run on at least one oracle.
    never = sorted(heads - seen if heads else {r.head for r in rules} - seen - set(isa.no_oracle))
    none = [] if heads else sorted(({r.head for r in rules} - seen) & set(isa.no_oracle))
    print(f'mcheck {isa.name}: {len(seen)}/{len({r.head for r in rules})} instructions with meanings checked by an oracle'
          + (f'; no oracle: {" ".join(none)}' if none else '')
          + (f'; never checked: {" ".join(never)}' if never else '') + f' ({time.time() - t0:.0f}s)')
    sys.exit(1 if failed or never else 0)


if __name__ == '__main__':
    main()
