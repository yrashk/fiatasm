#!/usr/bin/env python3
"""Generate provenance-annotated Fiat ISA extension libraries (`lib/gen/<isa>-ext.fi`)
directly from official vendor / standards-body machine-readable ISA specifications.

Usage:
  python3 tools/gen_isa_rules.py rv64          # generate lib/gen/rv64-ext.fi
  python3 tools/gen_isa_rules.py a64           # generate lib/gen/a64-ext.fi
  python3 tools/gen_isa_rules.py x64           # generate lib/gen/x64-ext.fi
  python3 tools/gen_isa_rules.py --all         # generate all extension libraries
  python3 tools/gen_isa_rules.py --cache-dir /tmp/fiat-spec-cache --all

Sources (all authoritative upstream specifications, never third-party assemblers):
  - rv64: RISC-V International `riscv/riscv-opcodes`
  - a64:  Arm Machine Readable Architecture XML (`ISA_A64_xml_A_profile-2023-12.tar.gz`)
  - x64:  Intel XED `intelxed/xed` (Apache-2.0)
  - tileir: NVIDIA `cuda-tile` TableGen opcode and operation declarations

Invariants enforced by generated files:
  - Header comment with upstream source, revision, and regeneration command.
  - Every `rule` carries `@from "<Manual>, <Section>"` (passing `tools/lint.py`).
  - Never shadows existing hand-written rules in `lib/<isa>.fi` (byte identity preserved).
  - Explicit `assert` range/alignment checks so invalid operands fail cleanly.
"""
import argparse
import functools
import gen_runtime_properties
import simd_costs
import csv
import io
import json
import os
import re
import sys
import tarfile
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB_DIR = os.path.join(ROOT, 'lib')
GEN_DIR = os.path.join(LIB_DIR, 'gen')
VENDOR_DIR = os.path.join(ROOT, 'third_party', 'isa-specs')

sys.path.insert(0, os.path.join(ROOT, 'tools'))
import isa_core_meta  # noqa: E402
import isa_coverage  # noqa: E402
import tileir_spec  # noqa: E402
import llvm_spec


def read_spec(vendor_rel, url, cache_path=None, online=False, timeout=90):
    """Read a spec file from `third_party/isa-specs/` by default (100% offline),
    falling back to cache/network only when `--online` is requested or vendored file is absent.
    """
    vpath = os.path.join(VENDOR_DIR, vendor_rel) if vendor_rel else None
    if not online and vpath and os.path.isfile(vpath):
        return open(vpath, 'rb').read()
    if cache_path and os.path.isfile(cache_path):
        return open(cache_path, 'rb').read()
    req = urllib.request.Request(url, headers={'User-Agent': 'curl/8.5.0', 'Accept': '*/*'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, 'wb') as f:
            f.write(data)
    return data


def existing_handwritten_heads(lib_path):
    """Return rule heads defined directly in lib/<isa>.fi (excluding gen/ includes)."""
    parsed = isa_coverage.parse_fi(lib_path, follow_gen=False)
    return set(parsed['rule_heads'])


# ============================================================================
# 1. RISC-V 64 generator (from riscv/riscv-opcodes)
# ============================================================================

RV64_BASE_URL = 'https://raw.githubusercontent.com/riscv/riscv-opcodes/master'

RV64_GROUPS = [
    ('rv_i', 'RV64I Base Integer (remaining)', 'RISC-V Unprivileged ISA v20240411, §2 RV32I/RV64I', None),
    ('rv_m', 'M Extension (Core Multiply/Divide)', 'RISC-V Unprivileged ISA v20240411, §12 M Extension', {'mul', 'div', 'divu', 'rem', 'remu'}),
    ('rv64_i', 'RV64I 64-bit Word Operations', 'RISC-V Unprivileged ISA v20240411, §5 RV64I', None),
    ('rv_m', 'M Extension (Multiply High)', 'RISC-V Unprivileged ISA v20240411, §12 M Extension', None),
    ('rv64_m', 'RV64M 32-bit Word Multiply/Divide', 'RISC-V Unprivileged ISA v20240411, §12 M Extension', None),
    ('rv_a', 'A Extension (32-bit Atomics)', 'RISC-V Unprivileged ISA v20240411, §13 A Extension', None),
    ('rv64_a', 'RV64A (64-bit Atomics)', 'RISC-V Unprivileged ISA v20240411, §13 A Extension', None),
    ('rv_f', 'F Extension (Single-Precision FP)', 'RISC-V Unprivileged ISA v20240411, §20 F Extension', None),
    ('rv64_f', 'RV64F (64-bit Int <-> Single FP)', 'RISC-V Unprivileged ISA v20240411, §20 F Extension', None),
    ('rv_d', 'D Extension (Double-Precision FP)', 'RISC-V Unprivileged ISA v20240411, §21 D Extension', None),
    ('rv64_d', 'RV64D (64-bit Int <-> Double FP)', 'RISC-V Unprivileged ISA v20240411, §21 D Extension', None),
    ('rv_zicsr', 'Zicsr (Control and Status Registers)', 'RISC-V Unprivileged ISA v20240411, §7 Zicsr', None),
    ('rv_zifencei', 'Zifencei (Instruction-Fetch Fence)', 'RISC-V Unprivileged ISA v20240411, §6 Zifencei', None),
    ('rv_zba', 'Zba (Address Generation Bitmanip)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zba', None),
    ('rv64_zba', 'RV64 Zba (Word Address Generation)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zba', None),
    ('rv_zbb', 'Zbb (Basic Bit Manipulation)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbb', None),
    ('rv64_zbb', 'RV64 Zbb (Word Bit Manipulation)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbb', None),
    ('rv_zbc', 'Zbc (Carry-Less Multiplication)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbc', None),
    ('rv_zbs', 'Zbs (Single-Bit Instructions)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbs', None),
    ('rv64_zbs', 'RV64 Zbs (Single-Bit Immediate)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbs', None),
]


def _parse_rv_arg_lut(cache_dir, online=False):
    raw = read_spec(
        'rv64/arg_lut.csv',
        f'{RV64_BASE_URL}/arg_lut.csv',
        os.path.join(cache_dir, 'rv64', 'arg_lut.csv') if cache_dir else None,
        online=online,
    ).decode('utf-8')
    lut = {}
    for row in csv.reader(io.StringIO(raw)):
        if len(row) >= 3:
            name = row[0].strip().strip('"')
            lut[name] = (int(row[1].strip()), int(row[2].strip()))
    # Add zimm5 alias used in rv_zicsr (bits 19..15, same as rs1)
    lut.setdefault('zimm5', (19, 15))
    return lut


def _parse_rv_line(line):
    """Return (mnemonic, fixed_word, fields_list) from a riscv-opcodes line."""
    parts = line.split()
    mnem = parts[0]
    fixed = 0
    fields = []
    for tok in parts[1:]:
        if '=' in tok:
            lhs, rhs = tok.split('=', 1)
            val = int(rhs, 0)
            if '..' in lhs:
                hi, lo = (int(x) for x in lhs.split('..', 1))
            else:
                hi = lo = int(lhs)
            width = hi - lo + 1
            assert 0 <= val < (1 << width), f'value {val} out of range for {tok}'
            fixed |= (val << lo)
        else:
            fields.append(tok)
    return mnem, fixed, fields


def _rv_shift(var, hi, lo, mask_needed=False):
    w = hi - lo + 1
    expr = f'({var} & 0x{(1 << w) - 1:X})' if mask_needed else var
    return f'({expr} << {lo})' if lo else expr


# ---- Meanings for generated rules (SPEC 15) ----
# Written by hand, keyed by rule head, and attached after every generated rule with that head.
# Operands mean what the encoding stores. Checked by `tools/mcheck.py` against emulators.
# Heads with no entry (F/D floating point, CSR access) have no meaning yet: see `tools/means.py LIB`.

RV64_MEANS = {
    'lui': 'd = sext(32, imm & 0xFFFFF000)',
    'auipc': 'd = pc + sext(32, imm & 0xFFFFF000)',
    'addi': 'd = s + v',
    'slti': 'd = s < v',
    'sltiu': 'd = ult(s, v)',
    'xori': 'd = s ^ v',
    'ori': 'd = s | v',
    'andi': 'd = s & v',
    'slli': 'd = s << n',
    'srli': 'd = lshr(s, n)',
    'srai': 'd = s >> n',
    'add': 'd = a + b',
    'sub': 'd = a - b',
    'sll': 'd = a << (b & 63)',
    'slt': 'd = a < b',
    'sltu': 'd = ult(a, b)',
    'xor': 'd = a ^ b',
    'srl': 'd = lshr(a, b & 63)',
    'sra': 'd = a >> (b & 63)',
    'or': 'd = a | b',
    'and': 'd = a & b',
    'mul': 'd = a * b',
    'div': '''
if b == 0
    d = -1
else
    if (a == 0x8000000000000000) & (b == -1)
        d = a
    else
        d = a / b
    end
end''',
    'divu': '''
if b == 0
    d = -1
else
    d = udiv(a, b)
end''',
    'rem': '''
if b == 0
    d = a
else
    if (a == 0x8000000000000000) & (b == -1)
        d = 0
    else
        d = a % b
    end
end''',
    'remu': '''
if b == 0
    d = a
else
    d = urem(a, b)
end''',
    'lb': 'd = sext(8, load(1, b + o))',
    'lh': 'd = sext(16, load(2, b + o))',
    'lw': 'd = sext(32, load(4, b + o))',
    'ld': 'd = load(8, b + o)',
    'lbu': 'd = load(1, b + o)',
    'lhu': 'd = load(2, b + o)',
    'lwu': 'd = load(4, b + o)',
    'sb': 'store(1, b + o, s)',
    'sh': 'store(2, b + o, s)',
    'sw': 'store(4, b + o, s)',
    'sd': 'store(8, b + o, s)',
    'jal': '''
d = pc + 4
pc = t''',
    'jalr': '''
n = (s + o) & -2      ; read s before writing d: they may be the same register
d = pc + 4
pc = n''',
    'beq': '''
if a == b
    pc = t
end''',
    'bne': '''
if a != b
    pc = t
end''',
    'blt': '''
if a < b
    pc = t
end''',
    'bge': '''
if a >= b
    pc = t
end''',
    'bltu': '''
if ult(a, b)
    pc = t
end''',
    'bgeu': '''
if !ult(a, b)
    pc = t
end''',
    'ecall': 'trap "ecall"',
    'ebreak': 'trap "ebreak"',
    'fence': '',
    'fence.i': '',
    'addiw': 'd = sext(32, s1 + imm)',
    'slliw': 'd = sext(32, s1 << n)',
    'srliw': 'd = sext(32, lshr(zext(32, s1), n))',
    'sraiw': 'd = sext(32, s1) >> n',
    'addw': 'd = sext(32, s1 + s2)',
    'subw': 'd = sext(32, s1 - s2)',
    'sllw': 'd = sext(32, s1 << (s2 & 31))',
    'srlw': 'd = sext(32, lshr(zext(32, s1), s2 & 31))',
    'sraw': 'd = sext(32, s1) >> (s2 & 31)',
    'mulh': 'd = mulh(s1, s2)',
    'mulhsu': 'd = mulhsu(s1, s2)',
    'mulhu': 'd = mulhu(s1, s2)',
    'mulw': 'd = sext(32, s1 * s2)',
    'divw': '''
if sext(32, s2) == 0
    d = -1
else
    d = sext(32, sext(32, s1) / sext(32, s2))   ; -2^31 / -1 wraps back to -2^31
end''',
    'divuw': '''
if zext(32, s2) == 0
    d = -1
else
    d = sext(32, udiv(zext(32, s1), zext(32, s2)))
end''',
    'remw': '''
if sext(32, s2) == 0
    d = sext(32, s1)
else
    d = sext(32, sext(32, s1) % sext(32, s2))
end''',
    'remuw': '''
if zext(32, s2) == 0
    d = sext(32, s1)
else
    d = sext(32, urem(zext(32, s1), zext(32, s2)))
end''',
    'sh1add': 'd = s2 + (s1 << 1)',
    'sh2add': 'd = s2 + (s1 << 2)',
    'sh3add': 'd = s2 + (s1 << 3)',
    'add.uw': 'd = s2 + zext(32, s1)',
    'sh1add.uw': 'd = s2 + (zext(32, s1) << 1)',
    'sh2add.uw': 'd = s2 + (zext(32, s1) << 2)',
    'sh3add.uw': 'd = s2 + (zext(32, s1) << 3)',
    'slli.uw': 'd = zext(32, s1) << n',
    'andn': 'd = s1 & ~s2',
    'orn': 'd = s1 | ~s2',
    'xnor': 'd = ~(s1 ^ s2)',
    'clz': 'd = clz(s1)',
    'ctz': 'd = ctz(s1)',
    'cpop': 'd = cpop(s1)',
    'max': '''
if s1 < s2
    d = s2
else
    d = s1
end''',
    'maxu': '''
if ult(s1, s2)
    d = s2
else
    d = s1
end''',
    'min': '''
if s1 < s2
    d = s1
else
    d = s2
end''',
    'minu': '''
if ult(s1, s2)
    d = s1
else
    d = s2
end''',
    'sext.b': 'd = sext(8, s1)',
    'sext.h': 'd = sext(16, s1)',
    'rol': 'd = (s1 << (s2 & 63)) | lshr(s1, 64 - (s2 & 63))',
    'ror': 'd = lshr(s1, s2 & 63) | (s1 << (64 - (s2 & 63)))',
    'rori': 'd = lshr(s1, n) | (s1 << (64 - n))',
    'orc.b': '''
x = 0
if (s1 & 0xFF) != 0
    x = x | 0xFF
end
if (s1 & 0xFF00) != 0
    x = x | 0xFF00
end
if (s1 & 0xFF0000) != 0
    x = x | 0xFF0000
end
if (s1 & 0xFF000000) != 0
    x = x | 0xFF000000
end
if (s1 & 0xFF00000000) != 0
    x = x | 0xFF00000000
end
if (s1 & 0xFF0000000000) != 0
    x = x | 0xFF0000000000
end
if (s1 & 0xFF000000000000) != 0
    x = x | 0xFF000000000000
end
if (s1 & 0xFF00000000000000) != 0
    x = x | 0xFF00000000000000
end
d = x''',
    'clzw': '''
if zext(32, s1) == 0
    d = 32
else
    d = clz(s1 << 32)
end''',
    'ctzw': 'd = ctz(s1 | 0x100000000)',
    'cpopw': 'd = cpop(zext(32, s1))',
    'rolw': '''
k = s2 & 31
x = zext(32, s1)
d = sext(32, (x << k) | lshr(x, 32 - k))''',
    'rorw': '''
k = s2 & 31
x = zext(32, s1)
d = sext(32, lshr(x, k) | (x << (32 - k)))''',
    'roriw': '''
x = zext(32, s1)
d = sext(32, lshr(x, n) | (x << (32 - n)))''',
    'rev8': '''
x = s1
d = (lshr(x, 56) & 0xFF) | (lshr(x, 40) & 0xFF00) | (lshr(x, 24) & 0xFF0000) | (lshr(x, 8) & 0xFF000000) | ((x & 0xFF000000) << 8) | ((x & 0xFF0000) << 24) | ((x & 0xFF00) << 40) | (x << 56)''',
    'clmul': 'd = clmul(s1, s2)',
    'clmulr': 'd = clmulr(s1, s2)',
    'clmulh': 'd = clmulh(s1, s2)',
    'bclr': 'd = s1 & ~(1 << (s2 & 63))',
    'bext': 'd = lshr(s1, s2 & 63) & 1',
    'binv': 'd = s1 ^ (1 << (s2 & 63))',
    'bset': 'd = s1 | (1 << (s2 & 63))',
    'bclri': 'd = s1 & ~(1 << n)',
    'bexti': 'd = lshr(s1, n) & 1',
    'binvi': 'd = s1 ^ (1 << n)',
    'bseti': 'd = s1 | (1 << n)',
    'lr.w': '''
if (s1 & 3) != 0
    trap "misaligned"
else
    resv = s1
    resv.valid = 1
    d = sext(32, load(4, s1))
end''',
    'lr.d': '''
if (s1 & 7) != 0
    trap "misaligned"
else
    resv = s1
    resv.valid = 1
    d = load(8, s1)
end''',
    'sc.w': '''
if resv.valid & (resv == s1)      ; a held reservation is aligned: LR checked it
    store(4, s1, s2)
    d = 0
else
    d = 1                         ; fails without touching memory, so no alignment trap (as QEMU)
end
resv.valid = 0''',
    'sc.d': '''
if resv.valid & (resv == s1)      ; a held reservation is aligned: LR checked it
    store(8, s1, s2)
    d = 0
else
    d = 1                         ; fails without touching memory, so no alignment trap (as QEMU)
end
resv.valid = 0''',
    'c.addi4spn': 'd = x2 + imm',
    'c.lw': 'd = sext(32, load(4, s1 + imm))',
    'c.ld': 'd = load(8, s1 + imm)',
    'c.sw': 'store(4, s1 + imm, s2)',
    'c.sd': 'store(8, s1 + imm, s2)',
    'c.nop': '',
    'c.addi': 'd = d + imm',
    'c.addiw': 'd = sext(32, d + imm)',
    'c.li': 'd = imm',
    'c.addi16sp': 'x2 = x2 + imm',
    'c.lui': 'd = sext(18, (imm & 63) << 12)',
    'c.srli': 'd = lshr(d, imm)',
    'c.srai': 'd = d >> imm',
    'c.slli': 'd = d << imm',
    'c.andi': 'd = d & imm',
    'c.sub': 'd = d - s2',
    'c.xor': 'd = d ^ s2',
    'c.or': 'd = d | s2',
    'c.and': 'd = d & s2',
    'c.subw': 'd = sext(32, d - s2)',
    'c.addw': 'd = sext(32, d + s2)',
    'c.j': 'pc = pc + off',
    'c.beqz': '''
if s1 == 0
    pc = pc + off
end''',
    'c.bnez': '''
if s1 != 0
    pc = pc + off
end''',
    'c.lwsp': 'd = sext(32, load(4, x2 + imm))',
    'c.ldsp': 'd = load(8, x2 + imm)',
    'c.swsp': 'store(4, x2 + imm, s2)',
    'c.sdsp': 'store(8, x2 + imm, s2)',
    'c.jr': 'pc = s1 & -2',
    'c.jalr': '''
n = s1 & -2          ; read s1 before writing x1: they may be the same register
x1 = pc + 2
pc = n''',
    'c.mv': 'd = s2',
    'c.add': 'd = d + s2',
    'c.ebreak': 'trap "ebreak"',
}

# Atomic memory operations: one shape, eleven operations, two widths. `x` is read before `d` is written.
_AMO_OP = {'swap': 'x', 'add': 't + x', 'xor': 't ^ x', 'and': 't & x', 'or': 't | x'}
for _w, _n, _ext in (('w', 4, 'sext(32, {})'), ('d', 8, '{}')):
    for _op in ('swap', 'add', 'xor', 'and', 'or', 'min', 'max', 'minu', 'maxu'):
        _x = _ext.format('s2')
        _t = _ext.format(f'load({_n}, s1)')
        if _op in _AMO_OP:
            _body = f'    store({_n}, s1, {_AMO_OP[_op]})'
        else:
            _cmp = {'min': 't < x', 'max': 'x < t', 'minu': 'ult(t, x)', 'maxu': 'ult(x, t)'}[_op]
            _body = f'    if {_cmp}\n        store({_n}, s1, t)\n    else\n        store({_n}, s1, x)\n    end'
        RV64_MEANS[f'amo{_op}.{_w}'] = (f'\nif (s1 & {_n - 1}) != 0\n    trap "misaligned"\nelse\n'
                                        f'    x = {_x}\n    t = {_t}\n{_body}\n    d = t\nend')


# ---- F, D and CSR meanings (SPEC 15, `tools/fm/ieee.c`). Rounding: the rule's `rm` operand, or the rm its
# default form encodes; 7 reads `frm`; 5 and 6 (or frm above 4) are illegal.

def _fp_rm(pattern, text):
    if pattern.endswith(', rm'):
        return 'rm'
    m = re.search(r'\((\d) << 12\)', text)
    return m.group(1) if m else '7'


def _fp_rounded(body):
    def make(pattern, text):
        return (f'r = {_fp_rm(pattern, text)}\nif r == 7\n    r = frm\nend\nif r > 4\n    trap "illegal"\nelse\n'
                + '\n'.join('    ' + b for b in body.strip('\n').split('\n')) + '\nend')
    return make


def _fp_in(w, x):
    return f'funbox(32, {x})' if w == 32 else x


def _fp_out(w, e):
    return f'fbox(32, {e})' if w == 32 else e


def _fp_means():
    t = {}
    for sfx, w in (('s', 32), ('d', 64)):
        sign = 1 << (w - 1)
        ins = f'a = {_fp_in(w, "s1")}\nb = {_fp_in(w, "s2")}\n'
        for op in ('add', 'sub', 'mul', 'div'):
            t[f'f{op}.{sfx}'] = _fp_rounded(f'{ins}d = {_fp_out(w, f"f{op}({w}, a, b, r)")}\n'
                                            f'fflags = fflags | fexc(f{op}({w}, a, b, r))')
        t[f'fsqrt.{sfx}'] = _fp_rounded(f'a = {_fp_in(w, "s1")}\nd = {_fp_out(w, f"fsqrt({w}, a, r)")}\n'
                                        f'fflags = fflags | fexc(fsqrt({w}, a, r))')
        # a * b + c with the operands negated as the instruction says: negation is exact
        for op, (na, nc) in (('fmadd', (0, 0)), ('fmsub', (0, 1)), ('fnmsub', (1, 0)), ('fnmadd', (1, 1))):
            a = f'a = {_fp_in(w, "s1")}' + (f' ^ {sign:#x}' if na else '')
            c = f'c = {_fp_in(w, "s3")}' + (f' ^ {sign:#x}' if nc else '')
            t[f'{op}.{sfx}'] = _fp_rounded(f'{a}\nb = {_fp_in(w, "s2")}\n{c}\n'
                                           f'd = {_fp_out(w, f"fma({w}, a, b, c, r)")}\n'
                                           f'fflags = fflags | fexc(fma({w}, a, b, c, r))')
        mag = f'(a & {sign - 1:#x})'
        t[f'fsgnj.{sfx}'] = f'{ins}d = {_fp_out(w, f"{mag} | (b & {sign:#x})")}'
        t[f'fsgnjn.{sfx}'] = f'{ins}d = {_fp_out(w, f"{mag} | (~b & {sign:#x})")}'
        t[f'fsgnjx.{sfx}'] = f'{ins}d = {_fp_out(w, f"a ^ (b & {sign:#x})")}'
        for op in ('min', 'max'):
            t[f'f{op}.{sfx}'] = f'{ins}d = {_fp_out(w, f"f{op}({w}, a, b)")}\nfflags = fflags | fexc(f{op}({w}, a, b))'
        for op in ('eq', 'lt', 'le'):
            t[f'f{op}.{sfx}'] = f'{ins}d = f{op}({w}, a, b)\nfflags = fflags | fexc(f{op}({w}, a, b))'
        t[f'fclass.{sfx}'] = f'd = fclass({w}, {_fp_in(w, "s1")})'
        for it, bits, sgn in (('w', 32, 1), ('wu', 32, 0), ('l', 64, 1), ('lu', 64, 0)):
            res = f'f2i({w}, a, {bits}, {sgn}, r)'
            t[f'fcvt.{it}.{sfx}'] = _fp_rounded(f'a = {_fp_in(w, "s1")}\n'
                                                f'd = {f"sext(32, {res})" if bits == 32 else res}\n'
                                                f'fflags = fflags | fexc(f2i({w}, a, {bits}, {sgn}, r))')
            t[f'fcvt.{sfx}.{it}'] = _fp_rounded(f'd = {_fp_out(w, f"i2f({w}, s1, {bits}, {sgn}, r)")}\n'
                                                f'fflags = fflags | fexc(i2f({w}, s1, {bits}, {sgn}, r))')
    t['fcvt.s.d'] = _fp_rounded('d = fbox(32, f2f(32, 64, s1, r))\nfflags = fflags | fexc(f2f(32, 64, s1, r))')
    t['fcvt.d.s'] = _fp_rounded('a = funbox(32, s1)\nd = f2f(64, 32, a, r)\nfflags = fflags | fexc(f2f(64, 32, a, r))')
    t['fmv.x.w'] = 'd = sext(32, s1)'
    t['fmv.w.x'] = 'd = fbox(32, s1)'
    t['fmv.x.d'] = 'd = s1'
    t['fmv.d.x'] = 'd = s1'
    t['flw'] = 'd = fbox(32, load(4, s1 + imm))'
    t['fsw'] = 'store(4, s1 + imm, s2)'
    t['fld'] = 'd = load(8, s1 + imm)'
    t['fsd'] = 'store(8, s1 + imm, s2)'
    # CSRs a user program can reach: fflags 1, frm 2, fcsr 3; cycle, time and instret read only (any value)
    for op, imm in (('csrrw', 0), ('csrrs', 0), ('csrrc', 0), ('csrrwi', 1), ('csrrsi', 1), ('csrrci', 1)):
        src = 'zimm' if imm else 's1'
        writes = '1' if op in ('csrrw', 'csrrwi') else 'zimm != 0' if imm else 'idx(s1) != 0'
        new = {'csrrw': 'v', 'csrrs': 'old | v', 'csrrc': 'old & ~v'}[op[:5]]
        lines = [f'v = {src}', 'if csr == 1', '    old = fflags', f'    fflags = {new}', '    d = old',
                 'else', '    if csr == 2', '        old = frm', f'        frm = {new}', '        d = old',
                 '    else', '        if csr == 3', '            old = (frm << 5) | fflags', f'            n = {new}',
                 '            fflags = n', '            frm = n >> 5', '            d = old',
                 '        else', '            if (csr >= 0xC00) & (csr <= 0xC02) & !(' + writes + ')',
                 '                d = undefined', '            else', '                trap "illegal"',
                 '            end', '        end', '    end', 'end']
        t[op] = '\n'.join(lines)
    return t


def rv_integer(op):
    a, b = 'old(x10)', 'old(x11)'
    lo = f'({a} & 0xffffffff)'
    n = f'({b} & 31)'
    word = {
        'addw': f'{a} + {b}', 'subw': f'{a} - {b}', 'mulw': f'{a} * {b}',
        'sllw': f'{a} << {n}', 'srlw': f'{lo} >> {n}',
        'sraw': f'asr(asr({a} << 32, 32), {n})',
        'rolw': f'({lo} << {n}) | ({lo} >> (32 - {n}))',
        'rorw': f'({lo} >> {n}) | ({lo} << (32 - {n}))',
    }
    unary = {
        'clz': f'clz({a})', 'ctz': f'ctz({a})', 'cpop': f'popcount({a})',
        'sext.b': f'asr({a} << 56, 56)', 'sext.h': f'asr({a} << 48, 48)',
        'clzw': f'clz({lo}) - 32', 'ctzw': f'ctz({a} | 0x100000000)',
        'cpopw': f'popcount({lo})', 'rev8': f'bswap({a})',
    }
    binary = {
        'andn': f'{a} & (-1 ^ {b})', 'orn': f'{a} | (-1 ^ {b})',
        'xnor': f'-1 ^ {a} ^ {b}', 'add.uw': f'{lo} + {b}',
        'rol': f'({a} << {b}) | ({a} >> (-{b}))',
        'ror': f'({a} >> {b}) | ({a} << (-{b}))',
        'bclr': f'{a} & (-1 ^ (1 << {b}))', 'bext': f'({a} >> {b}) & 1',
        'bset': f'{a} | (1 << {b})', 'binv': f'{a} ^ (1 << {b})',
    }
    for k in range(1, 4):
        binary[f'sh{k}add'] = f'({a} << {k}) + {b}'
        binary[f'sh{k}add.uw'] = f'({lo} << {k}) + {b}'
    for suffix in ('', 'u'):
        cmp = f'slt{suffix}({a}, {b})'
        binary['min'+suffix] = f'select({cmp}, {a}, {b})'
        binary['max'+suffix] = f'select({cmp}, {b}, {a})'
    if op in ('c.beqz', 'c.bnez'):
        exits = '0, 1' if op == 'c.beqz' else '1, 0'
        return ['@given x10', '@exit taken', f'@when {op} x10, taken - $',
                f'@ensure taken == select(old(x10), {exits})']
    if op in ('csrrw', 'csrrs', 'csrrc', 'csrrwi', 'csrrsi', 'csrrci'):
        # Seed fflags, capture its old value and read the updated flags back.
        src, val = ('21', '21') if op.endswith('i') else ('x11', b)
        result = {'w': val, 's': f'{a} | {val}', 'c': f'{a} & (-1 ^ {val})'}[op[4]]
        return ['@given x10, x11, x12', '@when csrrw x12, 1, x10',
                f'@when {op} x12, 1, {src}', '@when csrrsi x10, 1, 0',
                f'@ensure x12 == {a} & 31', f'@ensure x10 == ({result}) & 31']
    immediate = {
        'addiw': (-2048, f'{a} - 2048'), 'slliw': (13, f'{a} << 13'),
        'srliw': (13, f'{lo} >> 13'), 'sraiw': (13, f'asr({a} << 32, 45)'),
        'roriw': (13, f'({lo} >> 13) | ({lo} << 19)'),
        'slli.uw': (37, f'{lo} << 37'), 'rori': (37, f'({a} >> 37) | ({a} << 27)'),
        'c.addi': (-17, f'{a} - 17'), 'c.addiw': (-17, f'{a} - 17'),
        'c.li': (-17, '-17'), 'c.lui': (-17, '-69632'), 'c.andi': (-17, f'{a} & -17'),
        'c.slli': (37, f'{a} << 37'), 'c.srai': (37, f'asr({a}, 37)'),
        'c.srli': (37, f'{a} >> 37'),
    }
    for name in ('bclr', 'bext', 'binv', 'bset'):
        immediate[name+'i'] = (63, binary[name].replace(b, '63'))
    if op in immediate:
        imm, expr = immediate[op]
        if op.endswith('w') and op != 'slli.uw':
            expr = f'asr(({expr}) << 32, 32)'
        operands = 'x10' if op.startswith('c.') else 'x10, x10'
        return ['@given x10', f'@when {op} {operands}, {imm}', f'@ensure x10 == {expr}']
    if op == 'orc.b':
        unary[op] = ' | '.join(f'select({a} & {m:#x}, {m:#x}, 0)'
                               for m in (255 << i for i in range(0, 64, 8)))
    if op.startswith('c.'):
        expr = {'c.mv': b, 'c.add': f'{a} + {b}', 'c.sub': f'{a} - {b}',
                'c.xor': f'{a} ^ {b}', 'c.or': f'{a} | {b}', 'c.and': f'{a} & {b}'}.get(op)
        if op[2:] in word:
            expr = f'asr(({word[op[2:]]}) << 32, 32)'
        if expr:
            return ['@given x10, x11', f'@when {op} x10, x11', f'@ensure x10 == {expr}']
    if op in word:
        binary[op] = f'asr(({word[op]}) << 32, 32)'
    if op in unary:
        return ['@given x10', f'@when {op} x10, x10', f'@ensure x10 == {unary[op]}']
    if op in binary:
        return ['@given x10, x11', f'@when {op} x10, x10, x11',
                f'@ensure x10 == {binary[op]}', '@ensure x11 == old(x11)']


def arm_integer(op, width):
    r = 'w' if width == 32 else 'x'
    a = 'old(x0)'
    b = 'old(x1)'
    mask = (1 << width) - 1
    unary = {
        'cls': f'clz((({a} ^ ({a} << 1)) & {mask:#x}) >> 1) - {65-width}',
        'rev16': f'(({a} & 0xff00ff00ff00ff) << 8) | (({a} >> 8) & 0xff00ff00ff00ff)',
        'rev32': f'(bswap({a}) >> 32) | (bswap({a}) << 32)',
    }
    binary = {
        'adds': f'{a} + {b}', 'subs': f'{a} - {b}', 'ands': f'{a} & {b}',
        'bic': f'{a} & (-1 ^ {b})', 'bics': f'{a} & (-1 ^ {b})',
        'orn': f'{a} | (-1 ^ {b})', 'eon': f'-1 ^ {a} ^ {b}',
    }
    setup = []
    if op in ('adc', 'adcs', 'sbc', 'sbcs'):
        setup = ['@when cmp x0, x1']
        binary[op] = (f'{a} + {b} + 1 - sltu({a}, {b})' if op.startswith('a')
                      else f'{a} - {b} - sltu({a}, {b})')
    if op in ('smaddl', 'smsubl', 'umaddl', 'umsubl'):
        lines = ['@given x0, x1, x2', f'@when {op} x2, w0, w1, x2']
        sign = '+' if 'add' in op else '-'
        if op.startswith('s'):
            # Prove sign extension separately so Z3 can share the multiplier.
            for i in (0, 1):
                lines += [f'@when sbfm x{i}, x{i}, 0, 31',
                          f'@ensure x{i} == asr(old(x{i}) << 32, 32)']
            return lines + [f'@ensure x2 == old(x2) {sign} x0 * x1']
        return lines + [f'@ensure x2 == old(x2) {sign} ({a} & 0xffffffff) * ({b} & 0xffffffff)']
    if op in ('setf8', 'setf16'):
        bits = int(op[4:])
        return ['@given x0, x1, x2', f'@when {op} w0', '@when cset.eq x1', '@when cset.lt x2',
                f'@ensure x1 == select({a} & {(1<<bits)-1}, 0, 1)',
                f'@ensure x2 == ({a} >> {bits}) & 1']
    if op == 'rmif':
        return ['@given x0, x1, x2', '@when rmif x0, 7, 15', '@when cset.eq x1',
                '@when cset.hs x2', '@ensure x1 == (old(x0) >> 9) & 1',
                '@ensure x2 == (old(x0) >> 8) & 1']
    if op == 'cfinv':
        return ['@given x0, x1', '@when cmp x0, x1', '@when cfinv', '@when cset.hs x1',
                '@ensure x1 == sltu(old(x0), old(x1))']
    if op in ('bfm', 'ubfm'):
        keep = f'({b} & {mask ^ 65535:#x}) | ' if op == 'bfm' else ''
        return ['@given x0, x1', f'@when {op} {r}1, {r}0, 5, 20',
                f'@ensure x1 == {keep}(({a} >> 5) & 65535)']
    if op in ('csel', 'csinc', 'csinv', 'csneg'):
        other = {'csel': b, 'csinc': b+' + 1', 'csinv': '-1 ^ '+b, 'csneg': '-'+b}[op]
        return ['@given x0, x1, x2', '@when cmp x0, x1', f'@when {op} {r}2, {r}0, {r}1, 3',
                f'@ensure x2 == select(sltu({a}, {b}), {a}, {other}) & {mask:#x}']
    if op in ('ccmp', 'ccmn'):
        sign = '-' if op == 'ccmp' else '+'
        return ['@given x0, x1, x2', '@when cmp x0, x1', f'@when {op} {r}0, {r}1, 0, 2',
                '@when cset.eq x2',
                f'@ensure x2 == select(sltu({a}, {b}), 0, select(({a} {sign} {b}) & {mask:#x}, 0, 1))']
    if op == 'sbfm':
        return ['@given x0', f'@when sbfm {r}0, {r}0, 5, 20',
                f'@ensure x0 == asr({a} << 43, 48) & {mask:#x}']
    if op in unary:
        return ['@given x0', f'@when {op} {r}0, {r}0',
                f'@ensure x0 == ({unary[op]}) & {mask:#x}']
    if op in binary:
        return ['@given x0, x1', *setup, f'@when {op} {r}0, {r}0, {r}1',
                f'@ensure x0 == ({binary[op]}) & {mask:#x}', '@ensure x1 == old(x1)']


def intel_integer(op, width, imm):
    a, b = 'old(rax)', 'old(rcx)'
    mask = (1 << width) - 1
    x, y = ('eax', 'ecx') if width == 32 else ('rax', 'rcx')
    if op == 'bextr':
        start, length = f'({b} & 255)', f'(({b} >> 8) & 255)'
        field = f'select(sltu({length}, {width}), (1 << {length}) - 1, {mask:#x})'
        shifted = f'select(sltu({start}, {width}), ({a} & {mask:#x}) >> {start}, 0)'
        return ['@given rax, rcx', f'@when bextr {x}, {x}, {y}', f'@ensure rax == {shifted} & {field}']
    lo = f'({a} & {mask:#x})'
    sign = f'asr({a} << 32, 32)' if width == 32 else a
    count = f'({b} & {width-1})'
    unary = {
        'blsi': f'{a} & -{a}', 'blsr': f'{a} & ({a} - 1)',
        'blsmsk': f'{a} ^ ({a} - 1)', 'inc': f'{a} + 1', 'dec': f'{a} - 1',
        'bswap': f'bswap({a}) >> {64-width}', 'lzcnt': f'clz({lo}) - {64-width}',
        'tzcnt': f'ctz({a} | 0x100000000)' if width == 32 else f'ctz({a})',
        'rorx': f'({lo} >> 13) | ({a} << {width-13})',
    }
    binary = {
        'andn': f'(-1 ^ {a}) & {b}', 'shlx': f'{a} << {count}',
        'sarx': f'asr({sign}, {count})', 'shrx': f'{lo} >> {count}',
        'bzhi': f'select(sltu(({b} & 255), {width}), {a} & ((1 << {b}) - 1), {a})',
    }
    if op in unary:
        operands = x if op in ('inc', 'dec', 'bswap') else f'{x}, {x}'
        return ['@given rax', f'@when {op} {operands}' + (', 13' if imm else ''),
                f'@ensure rax == ({unary[op]}) & {mask:#x}']
    if op in binary:
        return ['@given rax, rcx', f'@when {op} {x}, {x}, {y}',
                f'@ensure rax == ({binary[op]}) & {mask:#x}', '@ensure rcx == old(rcx)']
    if op in ('adc', 'sbb', 'xadd'):
        expr = {'adc': f'{a} + {b} + sltu({a}, {b})',
                'sbb': f'{a} - {b} - sltu({a}, {b})', 'xadd': f'{a} + {b}'}[op]
        return ['@given rax, rcx', '@when cmp rax, rcx', f'@when {op} {x}, {y}',
                f'@ensure rax == ({expr}) & {mask:#x}',
                f'@ensure rcx == {a} & {mask:#x}' if op == 'xadd' else '@ensure rcx == old(rcx)']
    if op in ('cbw', 'cwde', 'cdqe', 'movsxd'):
        result = {'cbw': f'({a} & -65536) | (asr({a} << 56, 56) & 65535)',
                  'cwde': f'asr({a} << 48, 48) & 0xffffffff',
                  'cdqe': f'asr({a} << 32, 32)', 'movsxd': f'asr({a} << 32, 32)'}[op]
        return ['@given rax', '@when ' + ('movsxd rax, eax' if op == 'movsxd' else op),
                f'@ensure rax == {result}']
    if op == 'cwd':
        return ['@given rax, rdx', '@when cwd',
                '@ensure rdx == (old(rdx) & -65536) | (asr(old(rax) << 48, 63) & 65535)']
    if op in ('clc', 'stc', 'cmc'):
        carry = {'clc': '0', 'stc': '1', 'cmc': f'(1 ^ sltu({a}, {b}))'}[op]
        return ['@given rax, rcx', '@when cmp rax, rcx', f'@when {op}', '@when adc rax, rcx',
                f'@ensure rax == {a} + {b} + {carry}']
    if op == 'sahf':
        return ['@given rax, rcx', '@when sahf', '@when adc rax, rcx',
                f'@ensure rax == {a} + {b} + (({a} >> 8) & 1)']
    if op == 'lahf':
        return ['@given rax', '@when sahf', '@when lahf', '@ensure rax == (old(rax) & 0xffffffffffffd5ff) | 0x200']
    if op in ('rcl', 'rcr'):
        n = 7 if imm else 1
        carry = f'sltu({a}, {b})'
        if op == 'rcl':
            result = f'({a} << {n}) | ({carry} << {n-1})'
            if imm:
                result += f' | ({lo} >> {width+1-n})'
        else:
            result = f'({lo} >> {n}) | ({carry} << {width-n})'
            if imm:
                result += f' | ({a} << {width+1-n})'
        return ['@given rax, rcx', '@when cmp rax, rcx', f'@when {op} {x}' + (', 7' if imm else ''),
                f'@ensure rax == ({result}) & {mask:#x}']
    if op in ('shld', 'shrd'):
        src = 'edx' if width == 32 else 'rdx'
        n = '11' if imm else count
        rhs = f'(old(rdx) & {mask:#x})'
        result = (f'({a} << {n}) | ({rhs} >> ({width} - {n}))' if op == 'shld'
                  else f'({lo} >> {n}) | ({rhs} << ({width} - {n}))')
        return ['@given rax, rcx, rdx', f'@when {op} {x}, {src}' + (', 11' if imm else ''),
                f'@ensure rax == select({n}, ({result}), {a}) & {mask:#x}']
    if op == 'cmpxchg':
        src = 'edx' if width == 32 else 'rdx'
        diff = f'(({a} ^ {b}) & {mask:#x})'
        return ['@given rax, rcx, rdx', f'@when cmpxchg {y}, {src}',
                f'@ensure rax == select({diff}, {b} & {mask:#x}, {a})',
                f'@ensure rcx == select({diff}, {b}, old(rdx) & {mask:#x})']
    if op.startswith(('cmov', 'set')):
        diff = f'({a} - {b})'
        cond = {
            'o': f'((({a} ^ {b}) & ({a} ^ {diff})) >> 63)',
            'b': f'sltu({a}, {b})', 'z': f'select({diff}, 0, 1)',
            'be': f'(1 ^ sltu({b}, {a}))', 's': f'({diff} >> 63)',
            'p': f'(1 ^ (popcount({diff} & 255) & 1))',
            'l': f'slt({a}, {b})', 'le': f'(1 ^ slt({b}, {a}))',
        }
        cc = op[4:] if op.startswith('cmov') else op[3:]
        test = cond[cc[1:]] + ' ^ 1' if cc.startswith('n') else cond[cc]
        if op.startswith('set'):
            stmt = f'{op} al'
            result = f'({a} & -256) | ({test})'
        else:
            stmt = f'{op} {x}, {y}'
            result = f'select({test}, {b}, {a}) & {mask:#x}'
        return ['@given rax, rcx', '@when cmp rax, rcx', f'@when {stmt}',
                f'@ensure rax == {result}']


def rv_transfers(op, tag):
    """Exercise reservations in one uninterrupted LR/SC pair."""
    if op in ('lr.w', 'lr.d', 'sc.w', 'sc.d'):
        suffix = op[-1]
        old = 'asr(old(mem1) << 32, 32)' if suffix == 'w' else 'old(mem1)'
        lines = [tag, '@memory x12', '@given x10, x11, x13', f'@when lr.{suffix} x11, [x12]']
        mem = 'old(mem1)'
        if op.startswith('sc'):
            lines += [f'@when sc.{suffix} x13, x10, [x12]', '@ensure x13 == 0']
            mem = 'old(x10)' if suffix == 'd' else '(old(mem1) & -4294967296) | (old(x10) & 0xffffffff)'
        return lines + [f'@ensure x11 == {old}', f'@ensure mem1 == {mem}', '@ensure x12 == old(x12)']
    if op not in ('flw', 'fld', 'fsw', 'fsd', 'c.lw', 'c.sw', 'c.ld', 'c.sd'):
        return []
    fp = op.startswith('f')
    reg = 'f1' if fp else 'x10'
    load = op[-2] == 'l'
    stmt = f'{reg}, [x11 + 8]' if load else f'[x11 + 8], {reg}'
    lines = [tag, '@memory x11 8', '@given x10']
    if fp and not load:
        lines.append('@when fmv.d.x f1, x10')
    lines.append(f'@when {op} {stmt}')
    if fp and load:
        lines.append('@when fmv.x.d x10, f1')
    data, mem = 'old(mem1)', 'old(x10)'
    if op.endswith('w'):
        data = 'old(mem1) | 0xffffffff00000000' if fp else 'asr(old(mem1) << 32, 32)'
        mem = '(old(mem1) & -4294967296) | (old(x10) & 0xffffffff)'
    return lines + ['@ensure x10 == ' + (data if load else 'old(x10)'),
                    '@ensure mem1 == ' + ('old(mem1)' if load else mem), '@ensure x11 == old(x11)']


def arm_pair(op, tag, width):
    paired = width == 64 and op != 'ldpsw'
    reg = 'x' if width == 64 else 'w'
    lines = [tag, '@memory x4' + (' pair' if paired else ''), '@given x0, x1, x2, x3']
    old = ['old(mem1)', 'old(mem2)'] if paired else ['(old(mem1) & 0xffffffff)', '(old(mem1) >> 32)']
    new = ['old(x2)', 'old(x3)'] if paired else ['(old(x2) & 0xffffffff) | (old(x3) << 32)']
    mem = ['old(mem1)', 'old(mem2)'] if paired else ['old(mem1)']
    if op.startswith('casp'):
        lines.append(f'@when {op} {reg}0, {reg}1, {reg}2, {reg}3, [x4]')
        mask = (1 << width) - 1
        diff = f'((old(x0) ^ {old[0]}) | (old(x1) ^ {old[1]})) & {mask:#x}'
        mem = [f'select({diff}, {m}, {v})' for m, v in zip(mem, new)]
    elif op.startswith('ld'):
        lines.append(f'@when {op} {reg}0, {reg}1, [x4]')
        if op == 'ldpsw':
            old = ['asr(old(mem1) << 32, 32)', 'asr(old(mem1), 32)']
    elif op == 'stnp':
        lines.append(f'@when stnp {reg}2, {reg}3, [x4]')
        old, mem = ['old(x0)', 'old(x1)'], new
    else:
        lines += [f'@when ldxp {reg}0, {reg}1, [x4]', f'@when {op} w5, {reg}2, {reg}3, [x4]']
        lines[2] += ', x5'
        lines.append('@ensure x5 == 0')
        mem = new
    return lines + [f'@ensure x{i} == {v}' for i, v in enumerate(old)] + [
        f'@ensure mem{i+1} == {v}' for i, v in enumerate(mem)] + ['@ensure x4 == old(x4)']


def memory_properties(arch, head):
    """Observe target data, adjacent guards, address and returned old value."""
    op = head.split()[0]
    width = 32 if ':wreg' in head else 64
    tag = f"@property memory_{op.replace('.', '_')}_{width} {arch}"
    if arch == 'x64':
        if op in ('ldmxcsr', 'stmxcsr'):
            # Copy the floating-point environment to a separate, poisoned slot.
            return [tag, '@memory rdx pair', '@given rax', '@assume mem1 <= 65535',
                    '@when lea r10, [rdx + 8]', '@when ldmxcsr [rdx]', '@when stmxcsr [r10]',
                    '@ensure mem1 == old(mem1)', '@ensure mem2 == (old(mem2) & -4294967296) | old(mem1)']
        if op in ('movlps', 'movhps', 'movlpd', 'movhpd'):
            store = head.split()[1].startswith('[')
            high = op.startswith('movh')
            lines = [tag.replace('_64 ', '_store ' if store else '_load '),
                     '@memory rdx pair', '@given rax', '@when lea r10, [rdx + 8]',
                     '@when movq xmm1, rax', '@when movhps xmm1, [r10]']
            if store:
                return lines + [f'@when {op} [rdx], xmm1',
                                '@ensure mem1 == ' + ('old(mem2)' if high else 'old(rax)'),
                                '@ensure mem2 == old(mem2)']
            return lines + [f'@when {op} xmm1, [rdx]', '@when movq rax, xmm1',
                            '@when movhps [r10], xmm1', '@ensure mem1 == old(mem1)',
                            '@ensure rax == ' + ('old(rax)' if high else 'old(mem1)'),
                            '@ensure mem2 == ' + ('old(mem1)' if high else 'old(mem2)')]
        if op in ('movntdq', 'movntps', 'movntpd'):
            return [tag, '@memory rdx pair', '@given rax', '@when movq xmm1, rax',
                    '@when movhps xmm1, [rdx]', f'@when {op} [rdx], xmm1',
                    '@ensure mem1 == old(rax)', '@ensure mem2 == old(mem1)']
        if op in ('lddqu', 'movntdqa'):
            return [tag, '@memory rdx pair', '@given rax', f'@when {op} xmm1, [rdx]',
                    '@when movq rax, xmm1', '@when movhps [rdx], xmm1',
                    '@ensure rax == old(mem1)', '@ensure mem1 == old(mem2)', '@ensure mem2 == old(mem2)']
        if op == 'movnti':
            r = 'eax' if ':reg32' in head else 'rax'
            value = 'old(rax)' if r == 'rax' else '(old(mem1) & -4294967296) | (old(rax) & 0xffffffff)'
            return [f'@property memory_movnti_{r} x64', '@memory rdx', '@given rax',
                    f'@when movnti [rdx], {r}', f'@ensure mem1 == {value}']
        if op in ('shld', 'shrd'):
            value = ('(old(mem1) << old(rcx)) | (old(rax) >> (-old(rcx)))' if op == 'shld'
                     else '(old(mem1) >> old(rcx)) | (old(rax) << (-old(rcx)))')
            return [tag, '@memory rdx', '@given rax, rcx', f'@when {op} [rdx], rax',
                    f'@ensure mem1 == select(old(rcx) & 63, {value}, old(mem1))']
        if op.startswith('cmov'):
            lines = intel_integer(op, 64, False)
            lines[-2] = f'@when {op} rax, [rdx]'
            lines[-1] = lines[-1].replace(', old(rcx), old(rax)', ', old(mem1), old(rax)')
        elif op in ('tzcnt', 'lzcnt'):
            fn = 'ctz' if op == 'tzcnt' else 'clz'
            lines = ['@given rax', f'@when {op} rax, [rdx]', f'@ensure rax == {fn}(old(mem1))']
        elif op == 'xadd':
            return [tag, '@memory rdx', '@given rax', '@when xadd [rdx], rax',
                    '@ensure mem1 == old(mem1) + old(rax)', '@ensure rax == old(mem1)']
        elif op == 'cmpxchg':
            return [tag, '@memory rdx', '@given rax, rcx', '@when cmpxchg [rdx], rcx',
                    '@ensure mem1 == select(old(rax) ^ old(mem1), old(mem1), old(rcx))',
                    '@ensure rax == old(mem1)']
        else:
            return []
        return [tag, '@memory rdx', *lines, '@ensure mem1 == old(mem1)', '@ensure rdx == old(rdx)']

    if arch == 'rv64':
        if not op.startswith('amo'):
            return rv_transfers(op, tag)
        bits = 32 if op.endswith('.w') else 64
        kind = op[3:-2]
        source, dest, base = 'x10', 'x11', 'x12'
        stmt = f'{op} x11, x10, [x12]'
    else:
        reg = 'w' if width == 32 else 'x'
        source, dest, base = 'x0', 'x1', 'x2'
        bits = 8 if op.endswith('b') else 16 if op.endswith('h') else 32 if op.endswith('sw') else width
        if op.startswith('casp') or op in ('ldaxp', 'ldxp', 'ldnp', 'ldpsw', 'stlxp', 'stxp', 'stnp'):
            if op in ('stxp', 'stlxp'):
                width = 32 if 't1:wreg' in head else 64
                tag = f'@property memory_{op}_{width} a64'
            return arm_pair(op, tag, width)
        if op.startswith(('stxr', 'stlxr')):
            load = 'ldxr' + op.split('xr')[1]
            mask = (1 << bits) - 1
            return [tag, '@memory x2', '@given x0, x1, x3',
                    f'@when {load} {reg}3, [x2]', f'@when {op} w1, {reg}0, [x2]',
                    '@ensure x1 == 0', f'@ensure x3 == old(mem1) & {mask:#x}',
                    f'@ensure mem1 == (old(mem1) & (-1 ^ {mask:#x})) | (old(x0) & {mask:#x})']
        if head.endswith('t:wreg, [n:reg]') or head.endswith('t:reg, [n:reg]'):
            if head.count(':') == 2 and op.startswith(('ldxr', 'ldaxr', 'ldar', 'ldap', 'ldur', 'ldtr', 'stlr', 'stlur', 'stur', 'sttr')):
                load = op.startswith('ld')
                stmt = f'{op} {reg}0, [x2]'
                mask = (1 << bits) - 1
                value = f'old(mem1) & {mask:#x}'
                if op.endswith(('sb', 'sh', 'sw')):
                    value = f'asr(old(mem1) << {64-bits}, {64-bits}) & {(1<<width)-1:#x}'
                data = value if load else 'old(x0)'
                mem = 'old(mem1)' if load else f'(old(mem1) & (-1 ^ {mask:#x})) | (old(x0) & {mask:#x})'
                return [tag, '@memory x2', '@given x0', f'@when {stmt}', f'@ensure x0 == {data}',
                        f'@ensure mem1 == {mem}', '@ensure x2 == old(x2)']
        match = re.fullmatch(r'(ldadd|ldclr|ldeor|ldset|ldsmax|ldsmin|ldumax|ldumin|swp|cas)(a?l?)([bh]?)', op)
        if not match:
            return []
        kind = match[1].removeprefix('ld')
        stmt = f'{op} {reg}0, {reg}1, [x2]'

    mask = (1 << bits) - 1
    left, right = f'(old(mem1) & {mask:#x})', f'(old({source}) & {mask:#x})'
    binary = {'add': '+', 'eor': '^', 'xor': '^', 'or': '|', 'set': '|', 'and': '&'}
    if kind in binary:
        value = f'{left} {binary[kind]} {right}'
    elif kind == 'clr':
        value = f'{left} & (-1 ^ {right})'
    elif kind in ('swp', 'swap'):
        value = right
    elif kind == 'cas':
        source, dest = dest, source
        value = f'select({left} ^ {right}, {left}, old({source}))'
    else:
        assert 'min' in kind or 'max' in kind
        # Flip the sign bit to order signed bit patterns as unsigned integers.
        sign = 0 if 'u' in kind else 1 << (bits-1)
        test = f'sltu({left} ^ {sign:#x}, {right} ^ {sign:#x})'
        x, y = (left, right) if 'min' in kind else (right, left)
        value = f'select({test}, {x}, {y})'
    result = 'asr(old(mem1) << 32, 32)' if arch == 'rv64' and bits == 32 else left
    return [tag, f'@memory {base}', f'@given {source}, {dest}', f'@when {stmt}',
            f'@ensure {dest} == {result}', f'@ensure {source} == old({source})',
            f'@ensure {base} == old({base})',
            f'@ensure mem1 == (old(mem1) & (-1 ^ {mask:#x})) | (({value}) & {mask:#x})']


def numeric_properties(arch, head):
    """Build concrete IEEE checks from the operand types, independent of the meanings."""
    op = head.split()[0]
    if arch == 'rv64':
        parts = op.split('.')
        if len(parts) < 2 or parts[0] not in {
                'fadd', 'fsub', 'fmul', 'fdiv', 'fsqrt', 'fmin', 'fmax', 'fcvt',
                'fmadd', 'fmsub', 'fnmadd', 'fnmsub', 'feq', 'flt', 'fle', 'fclass'}:
            return []
        explicit = head.endswith(', rm')
        mode = 1 if explicit else 0
        suffix = ', 1' if explicit else ''
        name = op.replace('.', '_') + ('_rtz' if explicit else '')
        lines = [f'@property numeric_{name} concrete-rv64']
        src, dst = parts[-1], parts[1]
        w = 32 if src == 's' else 64
        out = 32 if dst == 's' else 64
        kind = parts[0][1:]
        n = 3 if kind in ('madd', 'msub', 'nmadd', 'nmsub') else 1 if kind in ('sqrt', 'cvt', 'class') else 2
        integer = kind in ('eq', 'lt', 'le', 'class') or dst not in ('s', 'd')
        lines.append('@given ' + ', '.join(f'x{i+10}' for i in range(n)))
        regs = []
        args = []
        for i in range(n):
            reg = f'x{i+10}'
            if src in ('s', 'd'):
                lines.append(f'@when fmv.{"w" if w == 32 else "d"}.x f{i+1}, {reg}')
                reg = f'f{i+1}'
            regs.append(reg)
            args.append(f'old(x{i+10})')
        lines.append(f'@when {op} {"x10" if integer else "f4"}, ' + ', '.join(regs) + suffix)
        if kind == 'cvt':
            if integer:
                expected = f'fp_to_rv({w}, {mode}, {32 if dst[0]=="w" else 64}, {int(len(dst)==1)}, old(x10))'
            elif src in ('s', 'd'):
                expected = f'fp_convert({out}, {mode}, {w}, old(x10))'
            else:
                expected = f'fp_from_int({out}, {mode}, {32 if src[0]=="w" else 64}, {int(len(src)==1)}, old(x10))'
        elif kind == 'class':
            expected = f'fp_class({w}, old(x10))'
        else:
            if n == 3:
                if kind.startswith('n'):
                    args[0] += f' ^ {1<<(w-1):#x}'
                if kind in ('msub', 'nmadd'):
                    args[2] += f' ^ {1<<(w-1):#x}'
                kind = 'fma'
            if kind in ('min', 'max'):
                kind = 'num_' + kind
            expected = f'fp_{kind}({w}, {mode}, ' + ', '.join(args) + ')'
        if not integer:
            lines.append('@when fmv.x.d x10, f4')
            if out == 32:
                expected += ' | 0xffffffff00000000'
        return lines + [f'@ensure x10 == {expected}']

    if arch != 'a64':
        return []
    w = 32 if ':sreg' in head else 64
    iw = 32 if ':wreg' in head else 64
    f, r = ('f' if w == 32 else 'd'), ('w' if iw == 32 else 'x')
    tag = f'@property numeric_{op}_{w}_{iw} concrete-a64'
    modes = {'n': 0, 'z': 1, 'm': 2, 'p': 3, 'a': 4, 'i': 0, 'x': 0}
    if op in ('fcsel', 'fccmp', 'fccmpe'):
        lines = [tag, '@given x0, x1, x2', '@when fmov d17, x0', '@when fmov d18, x1', '@when cmp x0, x1']
        if op == 'fcsel':
            return lines + [f'@when fcsel {f}19, {f}17, {f}18, 3', '@when fmov x2, d19',
                            f'@ensure x2 == select(sltu(old(x0), old(x1)), old(x0), old(x1)) & {(1<<w)-1:#x}']
        return lines + [f'@when {op} {f}17, {f}18, 0, 2', '@when cset.eq x2',
                        f'@ensure x2 == select(sltu(old(x0), old(x1)), 0, fp_eq({w}, 0, old(x0), old(x1)))']
    if op in ('scvtf', 'ucvtf'):
        return [tag, '@given x0', f'@when {op} {f}17, {r}0', '@when fmov x0, d17',
                f'@ensure x0 == fp_from_int({w}, 0, {iw}, {int(op=="scvtf")}, old(x0))']
    if op.startswith('fcvt') or op == 'fjcvtzs':
        kind = 'js' if op == 'fjcvtzs' else 'arm'
        return [tag, '@given x0', '@when fmov d17, x0', f'@when {op} {r}0, {f}17',
                f'@ensure x0 == fp_to_{kind}({w}, {modes[op[-2]]}, {iw}, {int(op[-1]=="s")}, old(x0))']
    if op.startswith('frint'):
        limit = int(op[5:-1] or 0)
        return [tag, '@given x0', '@when fmov d17, x0', f'@when {op} {f}18, {f}17', '@when fmov x0, d18',
                f'@ensure fp_canon({w}, x0) == fp_round({w}, {modes[op[-1]]}, old(x0), {limit})']
    if op not in ('fadd', 'fsub', 'fmul', 'fdiv', 'fsqrt', 'fnmul', 'fmadd', 'fnmadd', 'fmsub',
                  'fnmsub', 'fmin', 'fmax', 'fminnm', 'fmaxnm'):
        return []
    kind = op[1:]
    n = 3 if kind in ('madd', 'msub', 'nmadd', 'nmsub') else 1 if op == 'fsqrt' else 2
    args = [f'old(x{i})' for i in range(n)]
    lines = [tag, '@given ' + ', '.join(f'x{i}' for i in range(n))]
    lines += [f'@when fmov d{i+17}, x{i}' for i in range(n)]
    lines += [f'@when {op} {f}20, ' + ', '.join(f'{f}{i+17}' for i in range(n)), '@when fmov x0, d20']
    if n == 3:
        if kind in ('msub', 'nmadd'):
            args[0] += f' ^ {1<<(w-1):#x}'
        if kind.startswith('n'):
            args[2] += f' ^ {1<<(w-1):#x}'
        kind = 'fma'
    if kind == 'nmul':
        args[0] += f' ^ {1<<(w-1):#x}'
        kind = 'mul'
    if kind.endswith('nm'):
        kind = 'arm_' + kind[:-2]
    return lines + [f'@ensure fp_canon({w}, x0) == fp_{kind}({w}, 0, ' + ', '.join(args) + ')']


def sampled_integer(arch, head):
    op = head.split()[0]
    w = 32 if ':reg32' in head else 64
    tag = f'@property sampled_{op}_{w} concrete-{arch}'
    if op.startswith('crc32'):
        if arch == 'a64':
            bits = dict(b=8, h=16, w=32, x=64)[op[-1]]
            poly = 0x82f63b78 if op.startswith('crc32c') else 0xedb88320
            src = 'x1' if bits == 64 else 'w1'
            return [tag, '@given x0, x1', f'@when {op} w0, w0, {src}',
                    f'@ensure x0 == crc(old(x0), old(x1), {bits}, {poly:#x})']
        if arch == 'x64':
            bits = 8 if ':reg8' in head else w
            src = {8:'cl', 32:'ecx', 64:'rcx'}[bits]
            dst = 'eax' if w == 32 else 'rax'
            return [tag.replace(' concrete', f'_{bits} concrete'),
                    '@given rax, rcx', f'@when crc32 {dst}, {src}',
                    f'@ensure rax == crc(old(rax), old(rcx), {bits}, 0x82f63b78)']
    if arch == 'rv64' and op in ('divw', 'divuw', 'remw', 'remuw'):
        cast = '(old({}) & 0xffffffff)' if 'u' in op else 'asr(old({}) << 32, 32)'
        fn = ('u' if 'u' in op else 's') + op[:3]
        a, b = cast.format('x10'), cast.format('x11')
        zero = '-1' if op.startswith('div') else a
        expr = f'select({b}, {fn}({a}, select({b}, {b}, 1)), {zero})'
        return [tag, '@given x10, x11', f'@when {op} x10, x10, x11',
                f'@ensure x10 == asr(({expr}) << 32, 32)']
    if arch == 'rv64' and op in ('clmul', 'clmulr', 'clmulh'):
        shift = {'clmul': 0, 'clmulr': 63, 'clmulh': 64}[op]
        return [tag, '@given x10, x11', f'@when {op} x10, x10, x11',
                f'@ensure x10 == polynomial(old(x10), old(x11), {shift})']
    if op in ('mulh', 'mulhsu', 'mulhu', 'smulh', 'umulh'):
        a, b = ('x0', 'x1') if arch == 'a64' else ('x10', 'x11')
        sa, sb = int(op not in ('umulh', 'mulhu')), int(op in ('smulh', 'mulh'))
        return [tag, f'@given {a}, {b}', f'@when {op} {a}, {a}, {b}',
                f'@ensure {a} == high_product(old({a}), old({b}), {sa}, {sb})']
    if arch == 'x64' and op == 'idiv':
        extend, divisor = ('cdq', 'ecx') if w == 32 else ('cqo', 'rcx')
        cast = 'asr(old({}) << 32, 32)' if w == 32 else 'old({})'
        a, b = cast.format('rax'), cast.format('rcx')
        mask = (1 << w)-1
        # Exclude a zero divisor and the unrepresentable INT_MIN / -1.
        return [tag, '@given rax, rcx, rdx', f'@assume (rcx & {mask:#x}) != 0',
                f'@assume (((rax & {mask:#x}) ^ {1<<(w-1)}) | ((rcx & {mask:#x}) ^ {mask:#x})) != 0',
                f'@when {extend}', f'@when idiv {divisor}',
                f'@ensure rax == sdiv({a}, {b}) & {mask:#x}', f'@ensure rdx == srem({a}, {b}) & {mask:#x}']
    if arch == 'x64' and op in ('mul', 'mulx'):
        ax, cx, dx = ('eax', 'ecx', 'edx') if w == 32 else ('rax', 'rcx', 'rdx')
        insn = f'mul {cx}' if op == 'mul' else f'mulx {dx}, {ax}, {cx}'
        a = 'old(rax)' if op == 'mul' else 'old(rdx)'
        prod = f'({a} & 0xffffffff) * (old(rcx) & 0xffffffff)'
        hi = f'({prod}) >> 32' if w == 32 else f'high_product({a}, old(rcx), 0, 0)'
        return [tag, '@given rax, rcx, rdx', f'@when {insn}',
                f'@ensure rax == ({a} * old(rcx)) & {(1<<w)-1:#x}', f'@ensure rdx == {hi}']
    return []


# llvm-mc -triple aarch64 -mattr=+v8.7a,+cssc -show-encoding.
# Assemble once with all registers zero, then set each to one to locate its
# field. Keep the fixtures independent of the Arm XML used by the encoder.
ARM_REGISTER_WORDS = {
    'abs_w': (0x5ac02000, (0, 5)),
    'abs': (0xdac02000, (0, 5)),
    'autda': (0xdac11800, (0, 5)),
    'autdza': (0xdac13be0, (0,)),
    'autdb': (0xdac11c00, (0, 5)),
    'autdzb': (0xdac13fe0, (0,)),
    'autia': (0xdac11000, (0, 5)),
    'autiza': (0xdac133e0, (0,)),
    'autia1716': (0xd503219f, ()),
    'autiasp': (0xd50323bf, ()),
    'autiaz': (0xd503239f, ()),
    'autib': (0xdac11400, (0, 5)),
    'autizb': (0xdac137e0, (0,)),
    'autib1716': (0xd50321df, ()),
    'autibsp': (0xd50323ff, ()),
    'autibz': (0xd50323df, ()),
    'blraaz': (0xd63f081f, (5,)),
    'blraa': (0xd73f0800, (5, 0)),
    'blrabz': (0xd63f0c1f, (5,)),
    'blrab': (0xd73f0c00, (5, 0)),
    'braaz': (0xd61f081f, (5,)),
    'braa': (0xd71f0800, (5, 0)),
    'brabz': (0xd61f0c1f, (5,)),
    'brab': (0xd71f0c00, (5, 0)),
    'cnt_w': (0x5ac01c00, (0, 5)),
    'cnt': (0xdac01c00, (0, 5)),
    'ctz_w': (0x5ac01800, (0, 5)),
    'ctz': (0xdac01800, (0, 5)),
    'eretaa': (0xd69f0bff, ()),
    'eretab': (0xd69f0fff, ()),
    'pacda': (0xdac10800, (0, 5)),
    'pacdza': (0xdac12be0, (0,)),
    'pacdb': (0xdac10c00, (0, 5)),
    'pacdzb': (0xdac12fe0, (0,)),
    'pacia': (0xdac10000, (0, 5)),
    'paciza': (0xdac123e0, (0,)),
    'pacia1716': (0xd503211f, ()),
    'paciasp': (0xd503233f, ()),
    'paciaz': (0xd503231f, ()),
    'pacib': (0xdac10400, (0, 5)),
    'pacizb': (0xdac127e0, (0,)),
    'pacib1716': (0xd503215f, ()),
    'pacibsp': (0xd503237f, ()),
    'pacibz': (0xd503235f, ()),
    'retaa': (0xd65f0bff, ()),
    'retab': (0xd65f0fff, ()),
    'smax_w': (0x1ac06000, (0, 5, 16)),
    'smax': (0x9ac06000, (0, 5, 16)),
    'smin_w': (0x1ac06800, (0, 5, 16)),
    'smin': (0x9ac06800, (0, 5, 16)),
    'umax_w': (0x1ac06400, (0, 5, 16)),
    'umax': (0x9ac06400, (0, 5, 16)),
    'umin_w': (0x1ac06c00, (0, 5, 16)),
    'umin': (0x9ac06c00, (0, 5, 16)),
    'xpacd': (0xdac147e0, (0,)),
    'xpaci': (0xdac143e0, (0,)),
    'xpaclri': (0xd50320ff, ()),
    'wfet': (0xd5031000, (0,)),
    'wfit': (0xd5031020, (0,)),
}


def arm_word_property(head):
    op = head.split()[0]
    cls = 'wreg' if ':wreg' in head else 'reg'
    key = op + ('_w' if cls == 'wreg' else '')
    if key not in ARM_REGISTER_WORDS:
        return []
    base, shifts = ARM_REGISTER_WORDS[key]
    names = 'abc'[:len(shifts)]
    lines = [f'@property encoding_{key} bytes']
    if names:
        lines.append('@given ' + ', '.join(f'{n}:u8' for n in names))
    lines.extend(f'@when let .{n} : {cls} = {n} & 31' for n in names)
    stmt = op + (' ' + ', '.join('.'+n for n in names) if names else '')
    expected = [f'{base:#x}', *(f'((old({n}) & 31) << {shift})' for n, shift in zip(names, shifts))]
    return lines + [f'@when {stmt}', '@ensure size == 4', '@ensure word(0) == ' + ' | '.join(expected)]


def control_properties(arch, head):
    op = head.split()[0]
    if arch == 'a64' and op in ('sys', 'sysl', 'mrs', 'msr'):
        system = op in ('sys', 'sysl')
        names = ['rt', 'op1', 'cn', 'cm', 'op2']
        guards = ['rt < 31', 'op1 < 8', 'cn < 16', 'cm < 16', 'op2 < 8']
        fiat = '{op1}, {cn}, {cm}, {op2}'
        llvm = '#{op1}, c{cn}, c{cm}, #{op2}'
        if not system:
            names.append('op0')
            guards += ['op0 >= 2', 'op0 < 4']
            fiat = '{op0}, ' + fiat
            llvm = 's{op0}_{op1}_c{cn}_c{cm}_{op2}'
        def statement(args):
            return op + ' ' + ('x{rt}, ' + args if op in ('mrs', 'sysl') else args + ', x{rt}')
        return [f'@property llvm_{op} bytes', '@given ' + ', '.join(n+':u8' for n in names),
                *['@assume ' + g for g in guards], '@when ' + statement(fiat),
                '@oracle llvm-a64 ' + statement(llvm), '@ensure size == 4', '@ensure little == reference']
    if arch == 'a64' and (encoding := arm_word_property(head)):
        return encoding
    # Independent little-endian fixtures from llvm-mc -show-encoding.
    fixed = {
        'a64': {
            'clrex imm': ('clrex 5', '5f3503d5'), 'csdb': ('csdb', '9f2203d5'),
            'dgh': ('dgh', 'df2003d5'), 'dmb opt': ('dmb 11', 'bf3b03d5'),
            'dsb opt': ('dsb 15', '9f3f03d5'), 'esb': ('esb', '1f2203d5'),
            'hint imm': ('hint 1', '3f2003d5'), 'isb opt': ('isb 15', 'df3f03d5'),
            'sb': ('sb', 'ff3003d5'), 'sev': ('sev', '9f2003d5'),
            'sevl': ('sevl', 'bf2003d5'), 'yield': ('yield', '3f2003d5'),
            'wfe': ('wfe', '5f2003d5'), 'wfi': ('wfi', '7f2003d5'),
            'brk imm': ('brk 37', 'a00420d4', 'brk'), 'udf imm': ('udf 37', '25000000', 'illegal'),
            'dcps1 imm': ('dcps1 37', 'a104a0d4', 'illegal'), 'dcps2 imm': ('dcps2 37', 'a204a0d4', 'illegal'),
            'dcps3 imm': ('dcps3 37', 'a304a0d4', 'illegal'), 'hlt imm': ('hlt 37', 'a00440d4', 'illegal'),
            'hvc imm': ('hvc 37', 'a20400d4', 'illegal'), 'smc imm': ('smc 37', 'a30400d4', 'illegal'),
            'drps': ('drps', 'e003bfd6', 'illegal'), 'eret': ('eret', 'e0039fd6', 'illegal'),
        },
        'rv64': {
            'fence': ('fence', '0f00f00f'), 'fence pred, succ': ('fence 3, 1', '0f001003'),
            'fence.i': ('fence.i', '0f100000'), 'c.nop': ('c.nop', '0100'),
            'ebreak': ('ebreak', '73001000', 'ebreak'), 'c.ebreak': ('c.ebreak', '0290', 'ebreak'),
        },
    }
    if head in fixed.get(arch, {}):
        stmt, code, *trap = fixed[arch][head]
        reg = 'x0' if arch == 'a64' else 'x10'
        name = op.replace('.', '_') + ('_fields' if 'pred' in head else '')
        return [f'@property control_{name} {arch}', f'@given {reg}', f'@encoding {code}',
                f'@when {stmt}', f'@trap {trap[0]}' if trap else f'@ensure {reg} == old({reg})']
    if arch == 'rv64' and op in ('c.lwsp', 'c.ldsp', 'c.swsp', 'c.sdsp'):
        tag = f'@property control_{op.replace(".", "_")} rv64'
        lines = [tag, '@given x10', '@memory x2 16', f'@when {op} x10, 16']
        if op[2] == 'l':
            expr = 'asr(old(mem1) << 32, 32)' if op == 'c.lwsp' else 'old(mem1)'
            return lines + [f'@ensure x10 == {expr}']
        expr = '(old(mem1) & 0xffffffff00000000) | (old(x10) & 0xffffffff)' if op == 'c.swsp' else 'old(x10)'
        return lines + [f'@ensure mem1 == {expr}']
    if arch == 'rv64' and op == 'c.addi16sp':
        return ['@property control_c_addi16sp rv64', '@given x10', '@memory x2',
                '@when c.addi16sp -32', '@ensure x2 == old(x2) - 32']
    if arch == 'rv64' and op == 'c.addi4spn':
        return ['@property control_c_addi4spn rv64', '@given x10', '@memory x2',
                '@when c.addi4spn x10, 508', '@when sub x10, x10, x2', '@ensure x10 == 508']
    if arch == 'x64' and op == 'leave':
        return ['@property control_leave x64', '@given rax', '@memory rsp 8',
                '@when mov rbp, rsp', '@when add rbp, 8', '@when leave', '@when mov rax, rbp',
                '@ensure rax == old(mem1)', '@ensure rsp == old(rsp) + 16']
    if arch == 'rv64' and op == 'c.jr':
        return ['@property control_c_jr rv64', '@given x10', '@exit always via x5',
                '@when c.jr x5', '@ensure taken == 1']
    if arch == 'rv64' and op == 'c.jalr':
        return ['@property control_c_jalr rv64', '@given x1', '@relative x1', '@exit always via x5',
                '@when c.jalr x5', '@ensure taken == 1', '@ensure x1 == 2']
    if arch == 'rv64' and op == 'c.j':
        return ['@property control_c_j rv64', '@given x10', '@exit always',
                '@when c.j taken - $', '@ensure taken == 1']
    if arch == 'a64' and op in ('axflag', 'xaflag'):
        # RMIF seeds NZCV from the low nibble. Read N and V independently via CSINC.
        z, c, v = '(old(x0) >> 2 & 1)', '(old(x0) >> 1 & 1)', '(old(x0) & 1)'
        bits = ('0', f'{z} | {v}', f'{c} & (1 - {v})', '0') if op == 'axflag' else (
            f'1 - ({z} | {c})', f'{z} & {c}', f'{z} | {c}', f'{z} & (1 - {c})')
        return [f'@property control_{op} a64', '@given x0, x1, x2, x3, x4',
                '@when rmif x0, 0, 15', f'@when {op}', '@when csinc x1, xzr, xzr, 5',
                '@when cset.eq x2', '@when cset.hs x3', '@when csinc x4, xzr, xzr, 7',
                *[f'@ensure x{i} == {bit}' for i, bit in enumerate(bits, 1)]]
    return []


def integer_properties(arch, head):
    """Keep the oracle independent of the meaning and encoding tables."""
    if '[' in head:
        return memory_properties(arch, head)
    numeric = control_properties(arch, head) or sampled_integer(arch, head) or numeric_properties(arch, head)
    if numeric:
        return numeric
    op = head.split()[0]
    width = 32 if ':wreg' in head or ':reg32' in head else 64
    if arch == 'rv64':
        lines = rv_integer(op)
    elif arch == 'a64':
        lines = arm_integer(op, width)
    else:
        lines = intel_integer(op, width, 'imm' in head)
    if not lines:
        return []
    if op in ('rcl', 'rcr', 'shld', 'shrd') and 'imm' in head:
        op += '_imm'
    extra = []
    if arch == 'x64' and op in ('adc', 'sbb'):
        x, y = ('eax', 'ecx') if width == 32 else ('rax', 'rcx')
        sign = '+' if op == 'adc' else '-'
        for carry in (0, 1):
            extra += [f'@property carry_{op}_{width}_{carry} x64', '@given rax, rcx',
                      f'@setup cf = {carry}', f'@when {op} {x}, {y}',
                      f'@ensure rax == (old(rax) {sign} old(rcx) {sign} {carry}) & {(1<<width)-1:#x}']
    return [*extra, f"@property {op.replace('.', '_')}_{width} {arch}", *lines]


def _core_meta_entry(arch, head_str):
    meta = getattr(isa_core_meta, f'{arch.upper()}_CORE_META', None)
    if not meta:
        return None
    parts = head_str.split(None, 1)
    head = parts[0]
    pat = re.sub(r'\s+', ' ', parts[1].strip()) if len(parts) > 1 else ''
    return meta.get((head, pat))


def attach_means(text, table, arch):
    """Insert `means` after every rule whose head has an entry in `table` (SPEC 15.1)."""
    lines = text.split('\n')
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        core_entry = None
        if line.startswith('rule '):
            head_str = line[5:].split('=>')[0].strip()
            core_entry = _core_meta_entry(arch, head_str)
            if core_entry is None and not (arch == 'rv64' and head_str.split()[0] in RV64_CORE_HEADS):
                out.extend(integer_properties(arch, head_str))
        out.append(line)
        code = line.split(';')[0].strip()
        start = i
        if code.startswith('rule '):
            if '=>' not in code:
                depth = 1
                while depth:
                    i += 1
                    out.append(lines[i])
                    t = lines[i].split(';')[0].strip()
                    if t.startswith('if '):
                        depth += 1
                    elif t == 'end':
                        depth -= 1
            if core_entry is not None:
                body = core_entry['means']
            else:
                body = table.get(code[5:].split('=>')[0].split()[0])
                if callable(body):        # a meaning that depends on the rule's operands or encoding
                    body = body(code[5:].split('=>')[0].strip(), '\n'.join(lines[start:i + 1]))
            if body is not None:
                body = body.strip('\n')
                if core_entry is None and arch == 'a64' and re.match(r'rule \w+\s+d:[fs]reg', code):
                    body += '\nfregh[idx(d)] = 0'
                if body and '\n' not in body:
                    out.append(f'means {body}')
                else:
                    out.append('means')
                    out.extend(f'    {b}' for b in body.split('\n') if body)
                    out.append('end')
        i += 1
    return '\n'.join(out)


# ---------------------------------------------------------------- AArch64 meanings (SPEC 15, issue #108)

_A64_COND = '''k = cond >> 1
c = ((k == 0) & zf) | ((k == 1) & cf) | ((k == 2) & nf) | ((k == 3) & vf) | ((k == 4) & cf & !zf) | ((k == 5) & (nf == vf)) | ((k == 6) & !zf & (nf == vf)) | (k == 7)
c = c ^ ((cond & 1) & (cond != 15))'''
_A64_SIGN = {32: '0x80000000', 64: '0x8000000000000000'}
_A64_QNAN = {32: '0x7fc00000', 64: '0x7ff8000000000000'}
_A64_QBIT = {32: '0x400000', 64: '0x8000000000000'}


def _a64_caps(pat):
    return dict(re.findall(r'(\w+):(\w+)', pat))


def _a64_w(cls):
    return 32 if cls in ('wreg', 'sreg') else 64


def _a64_base(n='n'):
    return f'a = {n}\nif idx({n}) == 31\n    a = sp\nend'


def _a64_align16(size):
    """Exclusives, atomics and acquire/release under FEAT_LSE2 (Armv8.4): any address inside one 16-byte
    quantity; one that crosses it faults (AArch64.UnalignedAccessFaults; Linux leaves SCTLR_EL1.nAA clear)."""
    return f'if ((a & 15) + {size}) > 16\n    trap "misaligned"\nend\n' if size > 1 else ''


def _a64_awc(w, x, y, cin, flags, dest):
    """Arm AddWithCarry over W bits: x and y are zero-extended W-bit values."""
    mask = (1 << w) - 1
    out = [f'ci = {cin}', f'x = {x}', f'y = {y}', 'u = x + y + ci']
    if flags:
        out += [f'nf = lshr(u, {w - 1}) & 1', f'zf = (u & {mask:#x}) == 0',
                'cf = lshr(u, 32) & 1' if w == 32 else 'cf = ult(u, x) | ((u == x) & ci)',
                f'vf = lshr((x ^ u) & (y ^ u), {w - 1}) & 1']
    if dest:
        out.append(f'{dest} = u')
    return '\n'.join(out)


def _a64_nzcv_from(w, r):
    return f'nf = lshr({r}, {w - 1}) & 1\nzf = ({r} & {(1 << w) - 1:#x}) == 0\ncf = 0\nvf = 0'


def _a64_fcmp(w, n, m):
    return f'''if fisnan({w}, {n}) | fisnan({w}, {m})
    nf = 0
    zf = 0
    cf = 1
    vf = 1
else
    if feq({w}, {n}, {m})
        nf = 0
        zf = 1
        cf = 1
        vf = 0
    else
        if flt({w}, {n}, {m})
            nf = 1
            zf = 0
            cf = 0
            vf = 0
        else
            nf = 0
            zf = 0
            cf = 1
            vf = 0
        end
    end
end'''


def _indent(text, k=1):
    return '\n'.join('    ' * k + l for l in text.split('\n'))


def _a64_means():
    """Meanings of the generated AArch64 rules, keyed by head; each value maps (pattern, rule text) to a body."""
    T = {}

    def arith(sub, carry, flags):
        def f(pat, _):
            w = _a64_w(_a64_caps(pat)['d'])
            mask = (1 << w) - 1
            y = f'~m & {mask:#x}' if sub else 'm'
            cin = 'cf' if carry else ('1' if sub else '0')
            return _a64_awc(w, 'n', y, cin, flags, 'd')
        return f
    T['adc'], T['adcs'] = arith(False, True, False), arith(False, True, True)
    T['sbc'], T['sbcs'] = arith(True, True, False), arith(True, True, True)
    T['adds'], T['subs'] = arith(False, False, True), arith(True, False, True)

    def logic(op, flags):
        def f(pat, _):
            w = _a64_w(_a64_caps(pat)['d'])
            body = f'r = {op}'
            return body + ('\n' + _a64_nzcv_from(w, 'r') if flags else '') + '\nd = r'
        return f
    T['ands'], T['bics'] = logic('n & m', True), logic('n & ~m', True)
    T['bic'], T['eon'], T['orn'] = logic('n & ~m', False), logic('n ^ ~m', False), logic('n | ~m', False)

    def width_of(pat):
        return _a64_w(_a64_caps(pat)['d'])
    T['abs'] = lambda p, _: ('x = sext(32, n)' if width_of(p) == 32 else 'x = n') + \
        '\nif x < 0\n    d = -x\nelse\n    d = x\nend'
    T['cnt'] = 'd = cpop(n)'
    T['ctz'] = lambda p, _: 'd = ctz(n | 0x100000000)' if width_of(p) == 32 else 'd = ctz(n)'
    T['cls'] = lambda p, _: ('y = (n ^ (n << 1)) & 0xffffffff\nd = clz(lshr(y, 1)) - 33' if width_of(p) == 32
                             else 'y = n ^ (n << 1)\nd = clz(lshr(y, 1)) - 1')

    def minmax(signed, lt):
        def f(pat, _):
            w = width_of(pat)
            x, y = ('sext(32, n)', 'sext(32, m)') if signed and w == 32 else ('n', 'm')
            test = f'{x} < {y}' if signed else f'ult({x}, {y})'
            a, b = ('n', 'm') if lt else ('m', 'n')
            return f'if {test}\n    d = {a}\nelse\n    d = {b}\nend'
        return f
    T['smin'], T['smax'], T['umin'], T['umax'] = minmax(True, True), minmax(True, False), minmax(False, True), \
        minmax(False, False)

    for head, other in (('csel', 'm'), ('csinc', 'm + 1'), ('csinv', '~m'), ('csneg', '-m')):
        T[head] = f'{_A64_COND}\nif c\n    d = n\nelse\n    d = {other}\nend'

    def ccmp(neg):
        def f(pat, _):
            w = _a64_w(_a64_caps(pat)['n'])
            mask = (1 << w) - 1
            y, cin = ('m', '0') if neg else (f'~m & {mask:#x}', '1')
            return (f'{_A64_COND}\nif c\n{_indent(_a64_awc(w, "n", y, cin, True, None))}\nelse\n'
                    '    nf = lshr(nzcv, 3) & 1\n    zf = lshr(nzcv, 2) & 1\n    cf = lshr(nzcv, 1) & 1\n    vf = nzcv & 1\nend')
        return f
    T['ccmp'], T['ccmn'] = ccmp(False), ccmp(True)

    def bitfield(kind):
        def f(pat, _):
            w = width_of(pat)
            low = {'u': 'lshr(n, immr) & ((1 << (imms - immr + 1)) - 1)',
                   's': 'sext(imms - immr + 1, lshr(n, immr))',
                   'b': '(d & ~((1 << (imms - immr + 1)) - 1)) | (lshr(n, immr) & ((1 << (imms - immr + 1)) - 1))'}[kind]
            high = {'u': f'(n & ((1 << (imms + 1)) - 1)) << ({w} - immr)',
                    's': f'sext(imms + 1, n) << ({w} - immr)',
                    'b': f'(d & ~(((1 << (imms + 1)) - 1) << ({w} - immr))) | ((n & ((1 << (imms + 1)) - 1)) << ({w} - immr))'}[kind]
            return f'if imms >= immr\n    d = {low}\nelse\n    d = {high}\nend'
        return f
    T['ubfm'], T['sbfm'], T['bfm'] = bitfield('u'), bitfield('s'), bitfield('b')

    T['rev16'] = 'd = (lshr(n, 8) & 0xff00ff00ff00ff) | ((n & 0xff00ff00ff00ff) << 8)'
    T['rev32'] = ('x = (lshr(n, 8) & 0xff00ff00ff00ff) | ((n & 0xff00ff00ff00ff) << 8)\n'
                  'd = (lshr(x, 16) & 0xffff0000ffff) | ((x & 0xffff0000ffff) << 16)')
    T['smaddl'], T['smsubl'] = 'd = a + sext(32, n) * sext(32, m)', 'd = a - sext(32, n) * sext(32, m)'
    T['umaddl'], T['umsubl'] = 'd = a + n * m', 'd = a - n * m'
    T['smulh'], T['umulh'] = 'd = mulh(n, m)', 'd = mulhu(n, m)'
    for sz, nb in (('b', 1), ('h', 2), ('w', 4), ('x', 8)):
        T[f'crc32{sz}'] = f'd = crc32(0xEDB88320, n, m, {nb})'
        T[f'crc32c{sz}'] = f'd = crc32(0x82F63B78, n, m, {nb})'

    # ---- loads and stores (no offset in these forms; register 31 as base is SP)
    def size_of(suffix, cls):
        return {'b': 1, 'h': 2, 'sb': 1, 'sh': 2, 'sw': 4}.get(suffix, _a64_w(cls) // 8)

    def load(stem, suffix, aligned, excl):
        def f(pat, _):
            c = _a64_caps(pat)
            n = size_of(suffix, c['t'])
            v = f'load({n}, a)' if not suffix.startswith('s') else f'sext({8 * n}, load({n}, a))'
            body = _a64_base() + '\n' + (_a64_align16(n) if aligned else '')
            if excl:
                body += 'excl = a\nexcl.valid = 1\n'
            return body + f't = {v}'
        return f

    def store(stem, suffix, aligned):
        def f(pat, _):
            n = size_of(suffix, _a64_caps(pat)['t'])
            return _a64_base() + '\n' + (_a64_align16(n) if aligned else '') + f'store({n}, a, t)'
        return f

    def store_excl(suffix, pair):
        def f(pat, _):
            c = _a64_caps(pat)
            n = size_of(suffix, c['t1' if pair else 't'])
            st = f'store({n}, a, t1)\n    store({n}, a + {n}, t2)' if pair else f'store({n}, a, t)'
            # AArch64.ExclusiveMonitorsPass checks alignment before the monitor
            return (_a64_base() + '\n' + _a64_align16(2 * n if pair else n) + 'if excl.valid & (excl == a)\n'
                    f'    {st}\n    s = 0\nelse\n    s = 1\nend\n'
                    'excl.valid = 0')
        return f

    for stem, aligned, excl in (('ldur', False, False), ('ldtr', False, False), ('ldapr', True, False),
                                ('ldapur', True, False), ('ldar', True, False), ('ldxr', True, True),
                                ('ldaxr', True, True)):
        for suffix in ('', 'b', 'h', 'sb', 'sh', 'sw'):
            T[stem + suffix] = load(stem, suffix, aligned, excl)
    for stem, aligned in (('stur', False), ('sttr', False), ('stlr', True), ('stlur', True)):
        for suffix in ('', 'b', 'h'):
            T[stem + suffix] = store(stem, suffix, aligned)
    for stem in ('stxr', 'stlxr'):
        for suffix in ('', 'b', 'h'):
            T[stem + suffix] = store_excl(suffix, False)
    T['stxp'] = T['stlxp'] = store_excl('', True)

    def load_pair(excl, signed):
        def f(pat, _):
            n = 4 if signed else _a64_w(_a64_caps(pat)['t1']) // 8
            v = (lambda o: f'sext(32, load(4, a + {o}))') if signed else (lambda o: f'load({n}, a + {o})')
            body = _a64_base() + '\n' + (_a64_align16(2 * n) if excl else '')
            if excl:
                body += 'excl = a\nexcl.valid = 1\n'
            return body + (f'v = {v(0)}\nv2 = {v(n)}\nt1 = v\nt2 = v2\n'
                           'if idx(t1) == idx(t2)                 ; CONSTRAINED UNPREDICTABLE\n    t1 = undefined\nend')
        return f
    T['ldxp'] = T['ldaxp'] = load_pair(True, False)
    T['ldnp'] = load_pair(False, False)
    T['ldpsw'] = load_pair(False, True)
    T['stnp'] = lambda p, _: (_a64_base() + f'\nstore({_a64_w(_a64_caps(p)["t1"]) // 8}, a, t1)\n'
                              f'store({_a64_w(_a64_caps(p)["t1"]) // 8}, a + {_a64_w(_a64_caps(p)["t1"]) // 8}, t2)')

    # ---- LSE atomics: LD<op>, SWP, CAS, CASP, with A/AL/L ordering and B/H sizes
    def atomic(op):
        def f(pat, _):
            c = _a64_caps(pat)
            head = pat.split()[0]
            suffix = head[-1] if head[-1] in 'bh' else ''      # no op or ordering name ends in b or h
            n = size_of(suffix, c.get('s', c.get('t')))
            bits = 8 * n
            new = {'add': 'v + s', 'clr': 'v & ~s', 'eor': 'v ^ s', 'set': 'v | s', 'swp': 's',
                   'smax': f'sext({bits}, v) < sext({bits}, s)', 'smin': f'sext({bits}, s) < sext({bits}, v)',
                   'umax': f'ult(v, zext({bits}, s))', 'umin': f'ult(zext({bits}, s), v)'}[op]
            body = _a64_base() + '\n' + _a64_align16(n) + f'v = load({n}, a)\n'
            if op in ('smax', 'smin', 'umax', 'umin'):
                body += f'if {new}\n    store({n}, a, s)\nelse\n    store({n}, a, v)\nend\n'
            else:
                body += f'store({n}, a, {new})\n'
            return body + 't = v'
        return f

    def cas(pat, _):
        c = _a64_caps(pat)
        head = pat.split()[0]
        n = 1 if head[-1] == 'b' else 2 if head[-1] == 'h' else _a64_w(c['s']) // 8
        return (_a64_base() + '\n' + _a64_align16(n) + f'v = load({n}, a)\nif v == zext({8 * n}, s)\n'
                f'    store({n}, a, t)\nend\ns = v')

    def casp(pat, _):
        n = _a64_w(_a64_caps(pat)['s']) // 8
        return (_a64_base() + '\n' + _a64_align16(2 * n) +
                f'v = load({n}, a)\nv2 = load({n}, a + {n})\n'
                f'if (v == zext({8 * n}, s)) & (v2 == zext({8 * n}, s2))\n    store({n}, a, t)\n    store({n}, a + {n}, t2)\nend\n'
                's = v\ns2 = v2')
    for op in ('add', 'clr', 'eor', 'set', 'smax', 'smin', 'umax', 'umin'):
        for order in ('', 'a', 'al', 'l'):
            for sz in ('', 'b', 'h'):
                T[f'ld{op}{order}{sz}'] = atomic(op)
    for order in ('', 'a', 'al', 'l'):
        for sz in ('', 'b', 'h'):
            T[f'swp{order}{sz}'] = atomic('swp')
            T[f'cas{order}{sz}'] = cas
        T[f'casp{order}'] = casp

    # ---- barriers, hints, flag manipulation, exceptions
    for head in ('dmb', 'dsb', 'isb', 'yield', 'sev', 'sevl', 'wfe', 'wfi', 'wfet', 'wfit', 'esb', 'csdb', 'sb',
                 'dgh', 'ssbb', 'pssbb'):
        T[head] = ''
    T['clrex'] = 'excl.valid = 0'
    fpac = 'if undefined & 1        ; FEAT_FPAC: a failed authentication faults\n    trap "illegal"\nend\n'
    T['hint'] = ('if ((imm >= 28) & (imm < 32)) | (imm == 12) | (imm == 14)   ; AUT*: may fault\n'
                 + _indent(fpac.rstrip('\n')) + '\nend\n'
                 'if (imm == 7) | ((imm >= 24) & (imm < 32))   ; XPACLRI, PAC*SP, AUT*SP, ...Z: x30 under keys\n'
                 '    x30 = undefined\nend\n'
                 'if (imm >= 8) & (imm < 16) & ((imm & 1) == 0)   ; PAC*1716, AUT*1716: x17 under keys\n'
                 '    x17 = undefined\nend')
    T['cfinv'] = 'cf = !cf'
    T['axflag'] = 'z = zf | vf\nc = cf & !vf\nnf = 0\nzf = z\ncf = c\nvf = 0'
    T['xaflag'] = 'n = !cf & !zf\nz = zf & cf\nc = cf | zf\nv = !cf & zf\nnf = n\nzf = z\ncf = c\nvf = v'
    T['setf8'] = 'nf = lshr(n, 7) & 1\nzf = (n & 0xff) == 0\nvf = (lshr(n, 8) ^ lshr(n, 7)) & 1'
    T['setf16'] = 'nf = lshr(n, 15) & 1\nzf = (n & 0xffff) == 0\nvf = (lshr(n, 16) ^ lshr(n, 15)) & 1'
    T['rmif'] = ('r = lshr(n, sh) | (n << ((64 - sh) & 63))\n'
                 'if mask & 8\n    nf = lshr(r, 3) & 1\nend\nif mask & 4\n    zf = lshr(r, 2) & 1\nend\n'
                 'if mask & 2\n    cf = lshr(r, 1) & 1\nend\nif mask & 1\n    vf = r & 1\nend')
    T['brk'] = 'trap "brk"'
    for head in ('udf', 'hlt', 'hvc', 'smc', 'eret', 'eretaa', 'eretab', 'drps', 'dcps1', 'dcps2', 'dcps3'):
        T[head] = 'trap "illegal"'          # UNDEFINED at EL0, where Linux runs programs

    # ---- pointer authentication: the keys are the kernel's, so a signed or authenticated value is not known
    for head in ('pacda', 'pacdb', 'pacia', 'pacib', 'pacdza', 'pacdzb', 'paciza', 'pacizb', 'xpacd', 'xpaci'):
        T[head] = 'd = undefined'
    for head in ('autda', 'autdb', 'autia', 'autib', 'autdza', 'autdzb', 'autiza', 'autizb'):
        T[head] = fpac + 'd = undefined'
    for head in ('paciasp', 'pacibsp', 'paciaz', 'pacibz', 'xpaclri'):
        T[head] = 'x30 = undefined'
    for head in ('autiasp', 'autibsp', 'autiaz', 'autibz'):
        T[head] = fpac + 'x30 = undefined'
    for head in ('pacia1716', 'pacib1716'):
        T[head] = 'x17 = undefined'
    for head in ('autia1716', 'autib1716'):
        T[head] = fpac + 'x17 = undefined'
    for head in ('braa', 'brab', 'braaz', 'brabz', 'retaa', 'retab'):
        T[head] = 'pc = undefined'          # an authenticated target: only a valid signature gives the plain one
    for head in ('blraa', 'blrab', 'blraaz', 'blrabz'):
        T[head] = 'x30 = pc.next\npc = undefined'

    # ---- scalar floating point (FPCR = 0: round to nearest, NaNs propagate, subnormals kept)
    def fw(pat, key='d'):
        return _a64_w(_a64_caps(pat)[key])
    T['fcsel'] = f'{_A64_COND}\nif c\n    d = n\nelse\n    d = m\nend'

    def fccmp(pat, _):
        w = fw(pat, 'n')
        return (f'{_A64_COND}\nif c\n{_indent(_a64_fcmp(w, "n", "m"))}\nelse\n'
                '    nf = lshr(nzcv, 3) & 1\n    zf = lshr(nzcv, 2) & 1\n    cf = lshr(nzcv, 1) & 1\n    vf = nzcv & 1\nend')
    T['fccmp'] = T['fccmpe'] = fccmp

    def fcvt(rm, signed):
        def f(pat, _):
            c = _a64_caps(pat)
            return (f'if fisnan({_a64_w(c["n"])}, n)\n    d = 0\nelse\n'
                    f'    d = f2i({_a64_w(c["n"])}, n, {_a64_w(c["d"])}, {int(signed)}, {rm})\nend')
        return f
    for letter, rm in (('a', 4), ('m', 2), ('n', 0), ('p', 3), ('z', 1)):
        T[f'fcvt{letter}s'], T[f'fcvt{letter}u'] = fcvt(rm, True), fcvt(rm, False)
    T['ucvtf'] = lambda p, _: f'd = i2f({fw(p)}, n, {fw(p, "n")}, 0, 0)'

    def fminmax(op, nm):
        def f(pat, _):
            w = fw(pat)
            test = (f'fissnan({w}, n) | fissnan({w}, m) | (fisnan({w}, n) & fisnan({w}, m))' if nm
                    else f'fisnan({w}, n) | fisnan({w}, m)')
            return f'if {test}\n    d = fprop({w}, n, m)\nelse\n    d = {op}({w}, n, m)\nend'
        return f
    T['fmax'], T['fmin'] = fminmax('fmax', False), fminmax('fmin', False)
    T['fmaxnm'], T['fminnm'] = fminmax('fmax', True), fminmax('fmin', True)

    def fmuladd(neg_prod, neg_add):
        def f(pat, _):
            w = fw(pat)
            sign, qnan, qbit = _A64_SIGN[w], _A64_QNAN[w], _A64_QBIT[w]
            x = f'n ^ {sign}' if neg_prod else 'n'
            z = f'a ^ {sign}' if neg_add else 'a'
            inf, abs_ = ('0x7f800000' if w == 32 else '0x7ff0000000000000'), f'{int(sign, 0) - 1:#x}'
            return f'''x = {x}
z = {z}
if fissnan({w}, z)
    d = z | {qbit}
else
    if fissnan({w}, x)
        d = x | {qbit}
    else
        if fissnan({w}, m)
            d = m | {qbit}
        else
            if fisnan({w}, z)
                if (((x & {abs_}) == {inf}) & ((m & {abs_}) == 0)) | (((x & {abs_}) == 0) & ((m & {abs_}) == {inf}))
                    d = {qnan}
                else
                    d = z
                end
            else
                if fisnan({w}, x)
                    d = x
                else
                    if fisnan({w}, m)
                        d = m
                    else
                        d = fma({w}, x, m, z, 0)
                    end
                end
            end
        end
    end
end'''
        return f
    T['fmadd'], T['fmsub'] = fmuladd(False, False), fmuladd(True, False)
    T['fnmadd'], T['fnmsub'] = fmuladd(True, True), fmuladd(False, True)
    T['fnmul'] = lambda p, _: (f'if fisnan({fw(p)}, n) | fisnan({fw(p)}, m)\n    d = fprop({fw(p)}, n, m) ^ {_A64_SIGN[fw(p)]}\n'
                               f'else\n    d = fmul({fw(p)}, n, m, 0) ^ {_A64_SIGN[fw(p)]}\nend')

    def frint(rm):
        return lambda p, _: f'd = frint({fw(p)}, n, {rm})'
    for letter, rm in (('a', 4), ('i', 0), ('m', 2), ('n', 0), ('p', 3), ('x', 0), ('z', 1)):
        T[f'frint{letter}'] = frint(rm)

    def frint_n(bits, rm):
        def f(pat, _):
            w = fw(pat)
            lim = {(32, 32): '0x4f000000', (32, 64): '0x5f000000', (64, 32): '0x41e0000000000000',
                   (64, 64): '0x43e0000000000000'}[w, bits]
            neg = f'{int(lim, 0) | int(_A64_SIGN[w], 0):#x}'
            return (f'r = frint({w}, n, {rm})\n'
                    f'if fisnan({w}, n) | !flt({w}, r, {lim}) | flt({w}, r, {neg})   ; out of range: the most negative\n'
                    f'    d = {neg}\nelse\n    d = r\nend')
        return f
    T['frint32x'], T['frint32z'] = frint_n(32, 0), frint_n(32, 1)
    T['frint64x'], T['frint64z'] = frint_n(64, 0), frint_n(64, 1)
    T['fjcvtzs'] = ('r = fjcvt(64, n)\nd = r\nnf = 0\nzf = lshr(r, 32) & 1\ncf = 0\nvf = 0')
    return T


def rv_fp_properties(mnem):
    """Bit-level contracts independent of the generated floating-point meanings."""
    if mnem == 'fsgnj.s':
        yield '@property unboxed_single rv64'
        yield '@given x10'
        yield '@assume (x10 >> 32) != 0xffffffff'
        yield '@when fmv.d.x f31, x10'
        yield '@when fsgnj.s f31, f31, f31'
        yield '@when fmv.x.d x10, f31'
        yield '@ensure x10 == 0xffffffff7fc00000'
    for suffix, move_in, move_out, sign in [('s', 'fmv.w.x', 'fmv.x.w', 1 << 31),
                                            ('d', 'fmv.d.x', 'fmv.x.d', 1 << 63)]:
        single = suffix == 's'
        setup = [f'{move_in} f31, x10']
        if mnem == move_in:
            steps = setup + ['fmv.x.d x10, f31']
            expected = 'old(x10) | 0xffffffff00000000' if single else 'old(x10)'
        elif mnem == move_out:
            steps = setup + [f'{move_out} x10, f31']
            expected = 'asr(old(x10) << 32, 32)' if single else 'old(x10)'
        elif mnem in (f'fsgnj.{suffix}', f'fsgnjn.{suffix}', f'fsgnjx.{suffix}'):
            steps = setup + [f'{move_in} f1, x11', f'{mnem} f31, f31, f1', 'fmv.x.d x10, f31']
            rhs = f'(old(x11) & {sign:#x})'
            if mnem.startswith('fsgnjx'):
                expected = f'old(x10) ^ {rhs}'
            else:
                if mnem.startswith('fsgnjn'):
                    rhs = f'({rhs} ^ {sign:#x})'
                expected = f'(old(x10) & {sign-1:#x}) | {rhs}'
            if single:
                expected = f'({expected}) | 0xffffffff00000000'
        else:
            continue
        yield f'@property {mnem.replace(".", "_")} rv64'
        yield '@given x10, x11'
        for step in steps:
            yield f'@when {step}'
        yield f'@ensure x10 == {expected}'
        yield '@ensure x11 == old(x11)'


def checked_immediates(prefix):
    """Generated public rules use classed registers and bare numeric fields.

    Insert checks after property/meaning attachment, before any field arithmetic.
    Private encoding helpers also take register numbers, so leave them alone.
    """
    def decorate(generate):
        @functools.wraps(generate)
        def checked(*args, **kwargs):
            text, mnemonics, rules, tests = generate(*args, **kwargs)
            lines = text.split('\n')
            out = []
            for idx, line in enumerate(lines):
                header, arrow, body = line.partition('=>')
                parts = header.split(None, 2)
                if (len(parts) != 3 or parts[0] != 'rule'
                        or parts[1].startswith(prefix + '.')):
                    out.append(line)
                    continue
                pattern = re.sub(r'"[^"]*"|\w+:\w+', '', parts[2])
                fields = re.findall(r'\b[A-Za-z_]\w*', pattern)
                if not fields:
                    out.append(line)
                    continue
                if not arrow and idx + 1 < len(lines):
                    nxt = lines[idx + 1].lstrip()
                    if nxt.startswith('|') or nxt.startswith(f'{prefix}.require_imm '):
                        out.append(line)
                        continue
                out.append(header.rstrip())
                out.extend(f'    {prefix}.require_imm {field}' for field in fields)
                if arrow:
                    out.extend(['    ' + body.strip(), 'end'])
            return '\n'.join(out), mnemonics, rules, tests
        return checked
    return decorate


RV64_CORE_R = frozenset({
    'add', 'sub', 'sll', 'slt', 'sltu', 'xor', 'srl', 'sra', 'or', 'and',
    'mul', 'div', 'divu', 'rem', 'remu',
})
RV64_CORE_HEADS = RV64_CORE_R | frozenset({
    'lui', 'auipc', 'addi', 'slti', 'sltiu', 'xori', 'ori', 'andi',
    'slli', 'srli', 'srai',
    'lb', 'lh', 'lw', 'ld', 'lbu', 'lhu', 'lwu',
    'sb', 'sh', 'sw', 'sd',
    'jal', 'jalr', 'beq', 'bne', 'blt', 'bge', 'bltu', 'bgeu', 'ecall',
})
RV64_CORE_COSTS = {
    **{m: 1 for m in RV64_CORE_HEADS if m != 'ecall'},
    'mul': 3,
    'div': 20, 'divu': 20, 'rem': 20, 'remu': 20,
    'lb': 4, 'lh': 4, 'lw': 4, 'ld': 4, 'lbu': 4, 'lhu': 4, 'lwu': 4,
}


def _rv64_core_properties(mnem):
    """Exact @property contracts for the 46 core RV64IM instructions."""
    if mnem == 'lui':
        return ['@property extra_lui', '@given x10', '@when lui x10, 0x12345000', '@ensure x10 == 0x12345000']
    if mnem == 'auipc':
        return ['@property control_auipc', '@given x10', '@relative x10', '@when auipc x10, -8192', '@ensure x10 == -8192']
    if mnem == 'addi':
        return [
            '@property addi_negative', '@given x10, x11', '@when addi x10, x11, (-2048)',
            '@ensure x10 == old(x11) + -2048', '@ensure x11 == old(x11)',
            '@property operand_addi', '@operand dst in x10, x11', '@operand k in 0, 2047',
            '@given dst, x10', '@when addi dst, x10, k', '@ensure dst == old(x10) + k',
        ]
    if mnem in ('slti', 'sltiu'):
        fn = 'slt' if mnem == 'slti' else 'sltu'
        return [f'@property {mnem}_compare', '@given x10', f'@when {mnem} x10, x10, (-1)', f'@ensure x10 == {fn}(old(x10), -1)']
    if mnem in ('xori', 'ori', 'andi'):
        op = {'xori': '^', 'ori': '|', 'andi': '&'}[mnem]
        return [
            f'@property {mnem}_negative', '@given x10, x11', f'@when {mnem} x10, x11, (-2048)',
            f'@ensure x10 == old(x11) {op} -2048', '@ensure x11 == old(x11)',
        ]
    if mnem in ('slli', 'srli', 'srai'):
        expr = {'slli': 'old(x10) << 63', 'srli': 'old(x10) >> 63', 'srai': 'asr(old(x10), 63)'}[mnem]
        return [f'@property {mnem}_fixed', '@given x10', f'@when {mnem} x10, x10, 63', f'@ensure x10 == {expr}']
    alu_aliases = {
        'add': ('add_sum', '+'), 'sub': ('sub_words', '-'), 'xor': ('xor_words', '^'),
        'or': ('or_words', '|'), 'and': ('and_words', '&'), 'mul': ('mul_words', '*'),
    }
    if mnem in alu_aliases:
        pname, op = alu_aliases[mnem]
        return [
            f'@property {pname}', '@given x10, x11', f'@when {mnem} x10, x10, x11',
            f'@ensure x10 == old(x10) {op} old(x11)', '@ensure x11 == old(x11)',
            f'@property aliases_{mnem}', '@operand dst in x10, x12', '@operand rhs in x10, x11',
            '@operand lhs in x10, x11', '@given dst, lhs, rhs', f'@when {mnem} dst, lhs, rhs',
            f'@ensure dst == (old(lhs) {op} old(rhs))',
        ]
    if mnem in ('sll', 'srl', 'sra'):
        expr = {
            'sll': 'old(x10) << (old(x11) & 63)',
            'srl': 'old(x10) >> (old(x11) & 63)',
            'sra': 'asr(old(x10), (old(x11) & 63))',
        }[mnem]
        return [
            f'@property {mnem}_variable', '@given x10, x11', f'@when {mnem} x10, x10, x11',
            f'@ensure x10 == {expr}', '@ensure x11 == old(x11)',
        ]
    if mnem in ('slt', 'sltu'):
        lines = [
            f'@property {mnem}_compare', '@given x10, x11', f'@when {mnem} x10, x10, x11',
            f'@ensure x10 == {mnem}(old(x10), old(x11))', '@ensure x11 == old(x11)',
        ]
        if mnem == 'sltu':
            lines += [
                '@property chain_carry', '@given x10, x11, x12',
                '@when add x12, x10, x11', '@when sltu x10, x12, x10', '@when add x11, x11, x10',
                '@ensure x12 == old(x10) + old(x11)',
                '@ensure x10 == sltu(old(x10) + old(x11), old(x10))',
                '@ensure x11 == old(x11) + sltu(old(x10) + old(x11), old(x10))',
            ]
        return lines
    if mnem in ('div', 'divu', 'rem', 'remu'):
        fn = {'div': 'sdiv', 'divu': 'udiv', 'rem': 'srem', 'remu': 'urem'}[mnem]
        zval = '-1' if mnem.startswith('div') else 'old(x10)'
        return [
            f'@property {mnem}_nonzero', '@given x10, x11', '@assume x11 != 0',
            f'@when {mnem} x10, x10, x11', f'@ensure x10 == {fn}(old(x10), old(x11))', '@ensure x11 == old(x11)',
            f'@property {mnem}_zero', '@given x10', f'@when {mnem} x10, x10, x0', f'@ensure x10 == {zval}',
        ]
    loads = {
        'lb': (8, 'asr(old(mem1) << 56, 56)'), 'lh': (16, 'asr(old(mem1) << 48, 48)'),
        'lw': (32, 'asr(old(mem1) << 32, 32)'), 'ld': (64, 'old(mem1) & 0xffffffffffffffff'),
        'lbu': (8, 'old(mem1) & 0xff'), 'lhu': (16, 'old(mem1) & 0xffff'),
        'lwu': (32, 'old(mem1) & 0xffffffff'),
    }
    if mnem in loads:
        bits, expr = loads[mnem]
        lines = [
            f'@property memory_{mnem}_{bits}_load', '@given x10', '@memory x11 8',
            f'@when {mnem} x10, [x11 + 8]', f'@ensure x10 == {expr}',
            '@ensure mem1 == old(mem1)', '@ensure x11 == old(x11)',
            f'@property edge_memory_{mnem}_{bits}_load', '@operand disp in -2048, -1, 0, 2047',
            '@given x10', '@memory x11 disp', f'@when {mnem} x10, [x11 + disp]',
            f'@ensure x10 == {expr}', '@ensure mem1 == old(mem1)', '@ensure x11 == old(x11)',
        ]
        if mnem == 'ld':
            lines += [
                '@property unmapped_memory_ld_64_load cpu-rv64', '@given x10, x11',
                '@assume x11 == 0', '@when ld x10, [x11 + 0]', '@trap segv',
            ]
        return lines
    stores = {
        'sb': (8, '0xffffffffffffff00', '0xff'), 'sh': (16, '0xffffffffffff0000', '0xffff'),
        'sw': (32, '0xffffffff00000000', '0xffffffff'), 'sd': (64, '0x0', '0xffffffffffffffff'),
    }
    if mnem in stores:
        bits, keep, mask = stores[mnem]
        ens = f'@ensure mem1 == (old(mem1) & {keep}) | (old(x10) & {mask})'
        lines = [
            f'@property memory_{mnem}_{bits}_store', '@given x10', '@memory x11 8',
            f'@when {mnem} [x11 + 8], x10', ens, '@ensure x10 == old(x10)', '@ensure x11 == old(x11)',
            f'@property edge_memory_{mnem}_{bits}_store', '@operand disp in -2048, -1, 0, 2047',
            '@given x10', '@memory x11 disp', f'@when {mnem} [x11 + disp], x10', ens,
            '@ensure x10 == old(x10)', '@ensure x11 == old(x11)',
        ]
        if mnem == 'sd':
            lines += [
                '@property unmapped_memory_sd_64_store cpu-rv64', '@given x10, x11',
                '@assume x11 == 0', '@when sd [x11 + 0], x10', '@trap segv',
            ]
        return lines
    if mnem == 'jal':
        return [
            '@property control_jal', '@given x10', '@relative x10', '@exit always',
            '@when jal x10, taken', '@ensure x10 == 4', '@ensure taken == 1',
        ]
    if mnem == 'jalr':
        return [
            '@property control_jalr', '@given x10', '@relative x10', '@exit always via x5',
            '@when jalr x10, x5, 1', '@ensure taken == 1', '@ensure x10 == 4',
        ]
    branches = {
        'beq': 'select((old(x10) - old(x11)), 0, 1)',
        'bne': 'select((old(x10) - old(x11)), 0, 1) ^ 1',
        'blt': 'slt(old(x10), old(x11))',
        'bge': 'slt(old(x10), old(x11)) ^ 1',
        'bltu': 'sltu(old(x10), old(x11))',
        'bgeu': 'sltu(old(x10), old(x11)) ^ 1',
    }
    if mnem in branches:
        return [
            f'@property branch_{mnem}', '@given x10, x11', '@exit taken',
            f'@when {mnem} x10, x11, taken', f'@ensure taken == {branches[mnem]}',
        ]
    if mnem == 'ecall':
        return ['@property encoding_ecall bytes', '@when ecall', '@ensure size == 4', '@ensure word(0) == 0x73']
    return []


@checked_immediates('rv')
def generate_rv64(cache_dir, online=False):
    lut = _parse_rv_arg_lut(cache_dir, online=online)
    existing = existing_handwritten_heads(os.path.join(LIB_DIR, 'rv64.fi'))
    seen = set(existing)

    out = [
        '; gen/rv64-ext.fi – Auto-generated RISC-V 64 instruction encodings (RV64IMAFDC + Zb* + Zicsr).',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/riscv/riscv-opcodes (vendored in third_party/isa-specs/rv64/)',
        '; Generator: python3 tools/gen_isa_rules.py rv64',
        '; Layer:     native ISA rules (32-bit/16-bit little-endian RV64 words), included by `lib/rv64.fi`.',
        '; Registers: adds `f0`..`f31` (class `freg`, encoding 0..31) alongside `x0`..`x31` (`reg`).',
        '; Note:      never shadows hand-written helpers/pseudo-ops in `lib/rv64.fi` (byte identity preserved).',
        '; Meanings:  attached from `RV64_MEANS` in the generator (SPEC 15). Single values in `freg` are NaN-boxed:',
        ';            writes set the upper 32 bits, reads of an improperly boxed value see the canonical NaN.',
        '',
        '; ---- Floating-point registers (class `freg`, encoding 0..31) ----',
        '',
    ]
    for i in range(32):
        out.append(f'let f{i:<2d} : freg = {i}')
    out += ['', '@says "machine state for meanings (SPEC 15): f0..f31, and fcsr as its two fields"',
            'state freg[32]', 'state fflags : 5', 'state frm : 3', '']

    total_rules = 0
    total_mnems = 0
    test_cases = []  # (fiat_stmt, gas_stmt, ext_name)

    for ext_file, title, manual_base, only_mnems in RV64_GROUPS:
        raw = read_spec(
            f'rv64/extensions/{ext_file}',
            f'{RV64_BASE_URL}/extensions/{ext_file}',
            os.path.join(cache_dir, 'rv64', ext_file) if cache_dir else None,
            online=online,
        ).decode('utf-8')
        section_lines = []
        for raw_line in raw.splitlines():
            s = raw_line.strip()
            if not s or s.startswith('#') or s.startswith('$'):
                continue
            mnem, fixed, fields = _parse_rv_line(s)
            if not re.match(r'^[a-z][a-z0-9_.]*$', mnem):
                continue
            if only_mnems is not None and mnem not in only_mnems:
                continue
            if mnem in seen:
                continue
            seen.add(mnem)
            fset = tuple(fields)
            from_str = f'{manual_base} ({mnem.upper()}, riscv-opcodes:{ext_file})'

            def emit_one(pat, asserts, parts, gas_stmt=None, fiat_stmt=None, body=None):
                nonlocal total_rules
                section_lines.append(f'@from "{from_str}"')
                section_lines.extend(_rv64_core_properties(mnem))
                section_lines.extend(rv_fp_properties(mnem))
                if mnem in RV64_CORE_COSTS:
                    section_lines.append(f'@cost {RV64_CORE_COSTS[mnem]}')
                if body is not None:
                    if not asserts and len(body) == 1:
                        section_lines.append(f'rule {mnem} {pat} => {body[0]}' if pat else f'rule {mnem} => {body[0]}')
                    else:
                        section_lines.append(f'rule {mnem} {pat}' if pat else f'rule {mnem}')
                        for a in asserts:
                            section_lines.append(f'    assert {a}')
                        for b in body:
                            section_lines.append(f'    {b}')
                        section_lines.append('end')
                else:
                    expr = ' | '.join([f'0x{fixed:08X}'] + parts) if parts else f'0x{fixed:08X}'
                    if not asserts:
                        if pat:
                            section_lines.append(f'rule {mnem} {pat} => emit 4, {expr}')
                        else:
                            section_lines.append(f'rule {mnem} => emit 4, {expr}')
                    else:
                        section_lines.append(f'rule {mnem} {pat}' if pat else f'rule {mnem}')
                        for a in asserts:
                            section_lines.append(f'    assert {a}')
                        section_lines.append(f'    emit 4, {expr}')
                        section_lines.append('end')
                total_rules += 1
                if gas_stmt and fiat_stmt:
                    test_cases.append((fiat_stmt, gas_stmt, ext_file))

            op7 = fixed & 0x7F
            f3 = (fixed >> 12) & 7
            f7 = (fixed >> 25) & 0x7F

            # Map each field signature to idiomatic Fiat syntax + exact bit packing
            if fset == ():
                emit_one('', [], [], mnem, mnem)
            elif fset == ('rd', 'imm20'):
                emit_one(
                    'd:reg, imm',
                    ['((imm & 4095) == 0) & (fits(32, imm) | ((imm >> 32) == 0)), "upper immediate must be a 4 KiB multiple in 32 bits"'],
                    [],
                    f'{mnem} x5, 0x12345', f'{mnem} x5, 0x12345000',
                    body=[f'rv.u 0x{op7:02X}, d, imm'],
                )
            elif fset == ('rd', 'jimm20'):
                emit_one(
                    'd:reg, t', [], [],
                    f'{mnem} x5, .', f'{mnem} x5, $',
                    body=['rv.jal d, t - $'],
                )
            elif fset == ('bimm12hi', 'rs1', 'rs2', 'bimm12lo'):
                emit_one(
                    'a:reg, b:reg, t', [], [],
                    f'{mnem} x5, x6, .', f'{mnem} x5, x6, $',
                    body=[f'rv.bcc {f3}, a, b, t'],
                )
            elif fset == ('rd', 'rs1', 'rs2'):
                if mnem in RV64_CORE_R:
                    emit_one(
                        'd:reg, a:reg, b:reg', [], [],
                        f'{mnem} x5, x6, x7', f'{mnem} x5, x6, x7',
                        body=[f'rv.r 0x{f7:02X}, {f3}, 0x{op7:02X}, d, a, b'],
                    )
                else:
                    emit_one(
                        'd:reg, s1:reg, s2:reg', [],
                        [_rv_shift('s2', *lut['rs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                        f'{mnem} x5, x6, x7', f'{mnem} x5, x6, x7',
                    )
            elif fset == ('rd', 'rs1'):
                emit_one(
                    'd:reg, s1:reg', [],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, x6', f'{mnem} x5, x6',
                )
            elif fset == ('rd', 'rs1', 'imm12'):
                if op7 == 0x03:
                    emit_one(
                        'd:reg, [b:reg + o]', [], [],
                        f'{mnem} x5, 24(x6)', f'{mnem} x5, [x6 + 24]',
                        body=[f'rv.i {f3}, 0x03, d, b, o'],
                    )
                elif op7 == 0x67:
                    emit_one(
                        'd:reg, s:reg, o', [], [],
                        f'{mnem} x5, x6, 4', f'{mnem} x5, x6, 4',
                        body=[f'rv.i {f3}, 0x67, d, s, o'],
                    )
                elif op7 == 0x13:
                    emit_one(
                        'd:reg, s:reg, v', [], [],
                        f'{mnem} x5, x6, -17', f'{mnem} x5, x6, -17',
                        body=[f'rv.i {f3}, 0x13, d, s, v'],
                    )
                else:
                    emit_one(
                        'd:reg, s1:reg, imm', ['fits(12, imm)'],
                        [_rv_shift('imm', *lut['imm12'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                        f'{mnem} x5, x6, -17', f'{mnem} x5, x6, -17',
                    )
            elif fset == ('imm12hi', 'rs1', 'rs2', 'imm12lo'):
                emit_one(
                    '[b:reg + o], s:reg', [], [],
                    f'{mnem} x7, 24(x6)', f'{mnem} [x6 + 24], x7',
                    body=[f'rv.s {f3}, s, b, o'],
                )
            elif fset == ('rd', 'rs1', 'shamtw'):
                emit_one(
                    'd:reg, s1:reg, n', ['n >= 0', 'n < 32'],
                    [_rv_shift('n', *lut['shamtw'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, x6, 13', f'{mnem} x5, x6, 13',
                )
            elif fset == ('rd', 'rs1', 'shamtd'):
                if ext_file == 'rv64_i':
                    emit_one(
                        'd:reg, s:reg, n', ['(n >= 0) & (n < 64)'],
                        [_rv_shift('n', *lut['shamtd'], True), _rv_shift('s', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                        f'{mnem} x5, x6, 37', f'{mnem} x5, x6, 37',
                    )
                else:
                    emit_one(
                        'd:reg, s1:reg, n', ['n >= 0', 'n < 64'],
                        [_rv_shift('n', *lut['shamtd'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                        f'{mnem} x5, x6, 37', f'{mnem} x5, x6, 37',
                    )
            elif fset == ('rd', 'rs1', 'rs2', 'aq', 'rl'):
                emit_one(
                    'd:reg, s2:reg, [s1:reg]', [],
                    [_rv_shift('s2', *lut['rs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, x7, (x6)', f'{mnem} x5, x7, [x6]',
                )
            elif fset == ('rd', 'rs1', 'aq', 'rl'):
                emit_one(
                    'd:reg, [s1:reg]', [],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, (x6)', f'{mnem} x5, [x6]',
                )
            elif fset == ('fd', 'rs1', 'imm12'):
                emit_one(
                    'd:freg, [s1:reg + imm]', ['fits(12, imm)'],
                    [_rv_shift('imm', *lut['imm12'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, 24(x6)', f'{mnem} f5, [x6 + 24]',
                )
            elif fset == ('imm12hi', 'rs1', 'fs2', 'imm12lo'):
                emit_one(
                    '[s1:reg + imm], s2:freg', ['fits(12, imm)'],
                    ['(((imm >> 5) & 0x7F) << 25)', _rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['rs1']), '((imm & 0x1F) << 7)'],
                    f'{mnem} f7, 24(x6)', f'{mnem} [x6 + 24], f7',
                )
            elif fset == ('fd', 'fs1', 'fs2'):
                emit_one(
                    'd:freg, s1:freg, s2:freg', [],
                    [_rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['fs1']), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6, f7', f'{mnem} f5, f6, f7',
                )
            elif fset == ('fd', 'fs1', 'fs2', 'rm'):
                # Default dynamic rounding mode (rm=7) + explicit rounding mode form
                emit_one(
                    'd:freg, s1:freg, s2:freg', [],
                    [_rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['fs1']), '(7 << 12)', _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6, f7', f'{mnem} f5, f6, f7',
                )
                emit_one(
                    'd:freg, s1:freg, s2:freg, rm', ['rm >= 0', 'rm <= 7'],
                    [_rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['fs1']), _rv_shift('rm', *lut['rm'], True), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6, f7, rtz', f'{mnem} f5, f6, f7, 1',
                )
            elif fset == ('fd', 'fs1', 'fs2', 'fs3', 'rm'):
                emit_one(
                    'd:freg, s1:freg, s2:freg, s3:freg', [],
                    [_rv_shift('s3', *lut['fs3']), _rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['fs1']), '(7 << 12)', _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6, f7, f8', f'{mnem} f5, f6, f7, f8',
                )
                emit_one(
                    'd:freg, s1:freg, s2:freg, s3:freg, rm', ['rm >= 0', 'rm <= 7'],
                    [_rv_shift('s3', *lut['fs3']), _rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['fs1']), _rv_shift('rm', *lut['rm'], True), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6, f7, f8, rtz', f'{mnem} f5, f6, f7, f8, 1',
                )
            elif fset == ('fd', 'fs1', 'rm'):
                def_rm = 0 if mnem in ('fcvt.d.s',) else 7
                emit_one(
                    'd:freg, s1:freg', [],
                    [_rv_shift('s1', *lut['fs1']), f'({def_rm} << 12)', _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6', f'{mnem} f5, f6',
                )
                emit_one(
                    'd:freg, s1:freg, rm', ['rm >= 0', 'rm <= 7'],
                    [_rv_shift('s1', *lut['fs1']), _rv_shift('rm', *lut['rm'], True), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, f6, rtz', f'{mnem} f5, f6, 1',
                )
            elif fset == ('rd', 'fs1', 'rm'):
                emit_one(
                    'd:reg, s1:freg', [],
                    [_rv_shift('s1', *lut['fs1']), '(7 << 12)', _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, f6', f'{mnem} x5, f6',
                )
                emit_one(
                    'd:reg, s1:freg, rm', ['rm >= 0', 'rm <= 7'],
                    [_rv_shift('s1', *lut['fs1']), _rv_shift('rm', *lut['rm'], True), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, f6, rtz', f'{mnem} x5, f6, 1',
                )
            elif fset == ('fd', 'rs1', 'rm'):
                def_rm = 0 if mnem in ('fcvt.d.w', 'fcvt.d.wu') else 7
                emit_one(
                    'd:freg, s1:reg', [],
                    [_rv_shift('s1', *lut['rs1']), f'({def_rm} << 12)', _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, x6', f'{mnem} f5, x6',
                )
                emit_one(
                    'd:freg, s1:reg, rm', ['rm >= 0', 'rm <= 7'],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('rm', *lut['rm'], True), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, x6, rtz', f'{mnem} f5, x6, 1',
                )
            elif fset == ('rd', 'fs1', 'fs2'):
                emit_one(
                    'd:reg, s1:freg, s2:freg', [],
                    [_rv_shift('s2', *lut['fs2']), _rv_shift('s1', *lut['fs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, f6, f7', f'{mnem} x5, f6, f7',
                )
            elif fset == ('rd', 'fs1'):
                emit_one(
                    'd:reg, s1:freg', [],
                    [_rv_shift('s1', *lut['fs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, f6', f'{mnem} x5, f6',
                )
            elif fset == ('fd', 'rs1'):
                emit_one(
                    'd:freg, s1:reg', [],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['fd'])],
                    f'{mnem} f5, x6', f'{mnem} f5, x6',
                )
            elif fset == ('rd', 'rs1', 'csr'):
                emit_one(
                    'd:reg, csr, s1:reg', ['csr >= 0', 'csr < 4096'],
                    [_rv_shift('csr', *lut['csr'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, 0x001, x6', f'{mnem} x5, 0x001, x6',
                )
            elif fset == ('rd', 'csr', 'zimm5'):
                emit_one(
                    'd:reg, csr, zimm', ['csr >= 0', 'csr < 4096', 'zimm >= 0', 'zimm < 32'],
                    [_rv_shift('csr', *lut['csr'], True), _rv_shift('zimm', *lut['zimm5'], True), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, 0x001, 7', f'{mnem} x5, 0x001, 7',
                )
            elif fset == ('fm', 'pred', 'succ', 'rs1', 'rd'):
                emit_one('', [], ['(0xF << 24)', '(0xF << 20)'], 'fence iorw, iorw', 'fence')
                emit_one(
                    'pred, succ', ['pred >= 0', 'pred < 16', 'succ >= 0', 'succ < 16'],
                    [_rv_shift('pred', *lut['pred'], True), _rv_shift('succ', *lut['succ'], True)],
                    'fence rw, rw', 'fence 3, 3',
                )
            elif fset == ('imm12', 'rs1', 'rd') and mnem == 'fence.i':
                emit_one('', [], [], 'fence.i', 'fence.i')
            else:
                continue
            total_mnems += 1

        if section_lines:
            out.append(f'; ---- {title} ({ext_file}) ----')
            out.append('')
            out.extend(section_lines)
            out.append('')

    # ---- RV64C 16-bit compressed instructions (rv_c + rv64_c) ----
    c_lines = []
    for ext_file in ('rv_c', 'rv64_c'):
        raw_c = read_spec(
            f'rv64/extensions/{ext_file}',
            f'{RV64_BASE_URL}/extensions/{ext_file}',
            os.path.join(cache_dir, 'rv64', ext_file) if cache_dir else None,
            online=online,
        ).decode('utf-8')
        for raw_line in raw_c.splitlines():
            line = raw_line.split('#', 1)[0].strip()
            if not line or line.startswith('$'):
                continue
            toks = line.split()
            mnem = toks[0]
            if mnem in existing or mnem in seen:
                continue
            fixed = 0
            fields = []
            for tok in toks[1:]:
                if '=' in tok:
                    lhs, rhs = tok.split('=', 1)
                    val = int(rhs, 0)
                    lo = int(lhs.split('..', 1)[1]) if '..' in lhs else int(lhs)
                    fixed |= (val << lo)
                else:
                    fields.append(tok)
            fset = tuple(fields)
            from_str = f'RISC-V Unprivileged Spec, Ch. 16 (C-extension, {ext_file})'

            def emit_c(pat, asserts, parts, gas_s, fiat_s):
                nonlocal total_rules
                c_lines.append(f'@from "{from_str}"')
                expr = ' | '.join([f'0x{fixed:04X}'] + parts) if parts else f'0x{fixed:04X}'
                if not asserts:
                    c_lines.append(f'rule {mnem} {pat} => emit 2, {expr}' if pat else f'rule {mnem} => emit 2, {expr}')
                else:
                    c_lines.append(f'rule {mnem} {pat}' if pat else f'rule {mnem}')
                    for a in asserts:
                        c_lines.append(f'    assert {a}')
                    c_lines.append(f'    emit 2, {expr}')
                    c_lines.append('end')
                total_rules += 1
                test_cases.append((fiat_s, gas_s, ext_file))

            if mnem == 'c.ebreak':
                emit_c('', [], [], 'c.ebreak', 'c.ebreak')
            elif mnem == 'c.nop':
                emit_c('', [], [], 'c.nop', 'c.nop')
            elif fset == ('rd_p', 'c_nzuimm10'):
                # c.addi4spn rd', sp, nzuimm (4-byte aligned, 4..1020)
                emit_c(
                    'd:reg, imm',
                    ['d >= 8', 'd < 16', 'imm > 0', 'imm < 1024', '(imm & 3) == 0'],
                    [
                        '(((imm >> 3) & 1) << 5)', '(((imm >> 2) & 1) << 6)',
                        '(((imm >> 6) & 0xF) << 7)', '(((imm >> 4) & 3) << 11)',
                        '((d - 8) << 2)',
                    ],
                    'c.addi4spn x8, sp, 16', 'c.addi4spn x8, 16',
                )
            elif fset == ('rd_p', 'rs1_p', 'c_uimm7lo', 'c_uimm7hi'):
                # c.lw rd', uimm(rs1') (4-byte aligned, 0..124)
                emit_c(
                    'd:reg, [s1:reg + imm]',
                    ['d >= 8', 'd < 16', 's1 >= 8', 's1 < 16', 'imm >= 0', 'imm < 128', '(imm & 3) == 0'],
                    [
                        '(((imm >> 6) & 1) << 5)', '(((imm >> 2) & 1) << 6)',
                        '(((imm >> 3) & 7) << 10)', '((s1 - 8) << 7)', '((d - 8) << 2)',
                    ],
                    'c.lw x8, 24(x9)', 'c.lw x8, [x9 + 24]',
                )
            elif fset == ('rs1_p', 'rs2_p', 'c_uimm7lo', 'c_uimm7hi'):
                # c.sw rs2', uimm(rs1')
                emit_c(
                    '[s1:reg + imm], s2:reg',
                    ['s1 >= 8', 's1 < 16', 's2 >= 8', 's2 < 16', 'imm >= 0', 'imm < 128', '(imm & 3) == 0'],
                    [
                        '(((imm >> 6) & 1) << 5)', '(((imm >> 2) & 1) << 6)',
                        '(((imm >> 3) & 7) << 10)', '((s1 - 8) << 7)', '((s2 - 8) << 2)',
                    ],
                    'c.sw x9, 24(x8)', 'c.sw [x8 + 24], x9',
                )
            elif fset == ('rd_p', 'rs1_p', 'c_uimm8lo', 'c_uimm8hi'):
                # c.ld rd', uimm(rs1') (8-byte aligned, 0..248)
                emit_c(
                    'd:reg, [s1:reg + imm]',
                    ['d >= 8', 'd < 16', 's1 >= 8', 's1 < 16', 'imm >= 0', 'imm < 256', '(imm & 7) == 0'],
                    [
                        '(((imm >> 6) & 3) << 5)', '(((imm >> 3) & 7) << 10)',
                        '((s1 - 8) << 7)', '((d - 8) << 2)',
                    ],
                    'c.ld x8, 24(x9)', 'c.ld x8, [x9 + 24]',
                )
            elif fset == ('rs1_p', 'rs2_p', 'c_uimm8hi', 'c_uimm8lo'):
                # c.sd rs2', uimm(rs1')
                emit_c(
                    '[s1:reg + imm], s2:reg',
                    ['s1 >= 8', 's1 < 16', 's2 >= 8', 's2 < 16', 'imm >= 0', 'imm < 256', '(imm & 7) == 0'],
                    [
                        '(((imm >> 6) & 3) << 5)', '(((imm >> 3) & 7) << 10)',
                        '((s1 - 8) << 7)', '((s2 - 8) << 2)',
                    ],
                    'c.sd x9, 24(x8)', 'c.sd [x8 + 24], x9',
                )
            elif fset in (('rd_rs1_n0', 'c_nzimm6lo', 'c_nzimm6hi'), ('rd_rs1_n0', 'c_imm6lo', 'c_imm6hi'), ('rd_n0', 'c_imm6lo', 'c_imm6hi')):
                # c.addi / c.addiw / c.li (signed 6-bit imm -32..31, rd != 0)
                asserts = ['d != 0', 'imm >= -32', 'imm < 32']
                if 'c_nzimm6lo' in fset:
                    asserts.append('imm != 0')
                emit_c(
                    'd:reg, imm', asserts,
                    ['(((imm >> 5) & 1) << 12)', '((imm & 0x1F) << 2)', '(d << 7)'],
                    f'{mnem} x5, 3', f'{mnem} x5, 3',
                )
            elif fset == ('c_nzimm10hi', 'c_nzimm10lo'):
                # c.addi16sp sp, nzimm (16-byte aligned, -512..496, != 0)
                emit_c(
                    'imm',
                    ['imm >= -512', 'imm < 512', 'imm != 0', '(imm & 15) == 0'],
                    [
                        '(((imm >> 9) & 1) << 12)', '(((imm >> 4) & 1) << 6)',
                        '(((imm >> 6) & 1) << 5)', '(((imm >> 7) & 3) << 3)',
                        '(((imm >> 5) & 1) << 2)',
                    ],
                    'c.addi16sp sp, 16', 'c.addi16sp 16',
                )
            elif fset == ('rd_n2', 'c_nzimm18hi', 'c_nzimm18lo'):
                # c.lui rd, nzimm (rd != 0, rd != 2, imm in 1..31 or -32..-1)
                emit_c(
                    'd:reg, imm',
                    ['d != 0', 'd != 2', 'imm >= -32', 'imm < 32', 'imm != 0'],
                    ['(((imm >> 5) & 1) << 12)', '((imm & 0x1F) << 2)', '(d << 7)'],
                    'c.lui x5, 3', 'c.lui x5, 3',
                )
            elif fset == ('rd_rs1_p', 'c_imm6hi', 'c_imm6lo'):
                # c.andi rd', imm (-32..31)
                emit_c(
                    'd:reg, imm',
                    ['d >= 8', 'd < 16', 'imm >= -32', 'imm < 32'],
                    ['(((imm >> 5) & 1) << 12)', '((imm & 0x1F) << 2)', '((d - 8) << 7)'],
                    'c.andi x8, 3', 'c.andi x8, 3',
                )
            elif fset == ('rd_rs1_p', 'c_nzuimm6lo', 'c_nzuimm6hi'):
                # c.srli / c.srai rd', shamt (1..63)
                emit_c(
                    'd:reg, imm',
                    ['d >= 8', 'd < 16', 'imm > 0', 'imm < 64'],
                    ['(((imm >> 5) & 1) << 12)', '((imm & 0x1F) << 2)', '((d - 8) << 7)'],
                    f'{mnem} x8, 3', f'{mnem} x8, 3',
                )
            elif fset == ('rd_rs1_n0', 'c_nzuimm6hi', 'c_nzuimm6lo'):
                # c.slli rd, shamt (1..63, rd != 0)
                emit_c(
                    'd:reg, imm',
                    ['d != 0', 'imm > 0', 'imm < 64'],
                    ['(((imm >> 5) & 1) << 12)', '((imm & 0x1F) << 2)', '(d << 7)'],
                    'c.slli x5, 3', 'c.slli x5, 3',
                )
            elif fset == ('rd_rs1_p', 'rs2_p'):
                # c.sub / c.xor / c.or / c.and / c.subw / c.addw
                emit_c(
                    'd:reg, s2:reg',
                    ['d >= 8', 'd < 16', 's2 >= 8', 's2 < 16'],
                    ['((d - 8) << 7)', '((s2 - 8) << 2)'],
                    f'{mnem} x8, x9', f'{mnem} x8, x9',
                )
            elif fset == ('c_imm12',):
                # c.j target (PC-relative 2-byte aligned, -2048..2046)
                emit_c(
                    'off',
                    ['off >= -2048', 'off < 2048', '(off & 1) == 0'],
                    [
                        '(((off >> 11) & 1) << 12)', '(((off >> 4) & 1) << 11)',
                        '(((off >> 8) & 3) << 9)', '(((off >> 10) & 1) << 8)',
                        '(((off >> 6) & 1) << 7)', '(((off >> 7) & 1) << 6)',
                        '(((off >> 1) & 7) << 3)', '(((off >> 5) & 1) << 2)',
                    ],
                    'c.j .+16', 'c.j 16',
                )
            elif fset == ('rs1_p', 'c_bimm9lo', 'c_bimm9hi'):
                # c.beqz / c.bnez rs1', off (-256..254, 2-byte aligned)
                emit_c(
                    's1:reg, off',
                    ['s1 >= 8', 's1 < 16', 'off >= -256', 'off < 256', '(off & 1) == 0'],
                    [
                        '(((off >> 8) & 1) << 12)', '(((off >> 3) & 3) << 10)',
                        '(((off >> 6) & 3) << 5)', '(((off >> 1) & 3) << 3)',
                        '(((off >> 5) & 1) << 2)', '((s1 - 8) << 7)',
                    ],
                    f'{mnem} x8, .+16', f'{mnem} x8, 16',
                )
            elif fset == ('rd_n0', 'c_uimm8sphi', 'c_uimm8splo'):
                # c.lwsp rd, uimm(sp) (4-byte aligned, 0..252, rd != 0)
                emit_c(
                    'd:reg, imm',
                    ['d != 0', 'imm >= 0', 'imm < 256', '(imm & 3) == 0'],
                    [
                        '(((imm >> 5) & 1) << 12)', '(((imm >> 2) & 7) << 4)',
                        '(((imm >> 6) & 3) << 2)', '(d << 7)',
                    ],
                    'c.lwsp x5, 24(sp)', 'c.lwsp x5, 24',
                )
            elif fset == ('rd_n0', 'c_uimm9sphi', 'c_uimm9splo'):
                # c.ldsp rd, uimm(sp) (8-byte aligned, 0..504, rd != 0)
                emit_c(
                    'd:reg, imm',
                    ['d != 0', 'imm >= 0', 'imm < 512', '(imm & 7) == 0'],
                    [
                        '(((imm >> 5) & 1) << 12)', '(((imm >> 3) & 3) << 5)',
                        '(((imm >> 6) & 7) << 2)', '(d << 7)',
                    ],
                    'c.ldsp x5, 24(sp)', 'c.ldsp x5, 24',
                )
            elif fset == ('c_rs2', 'c_uimm8sp_s'):
                # c.swsp rs2, uimm(sp) (4-byte aligned, 0..252)
                emit_c(
                    's2:reg, imm',
                    ['imm >= 0', 'imm < 256', '(imm & 3) == 0'],
                    ['(((imm >> 2) & 0xF) << 9)', '(((imm >> 6) & 3) << 7)', '(s2 << 2)'],
                    'c.swsp x5, 24(sp)', 'c.swsp x5, 24',
                )
            elif fset == ('c_rs2', 'c_uimm9sp_s'):
                # c.sdsp rs2, uimm(sp) (8-byte aligned, 0..504)
                emit_c(
                    's2:reg, imm',
                    ['imm >= 0', 'imm < 512', '(imm & 7) == 0'],
                    ['(((imm >> 3) & 7) << 10)', '(((imm >> 6) & 7) << 7)', '(s2 << 2)'],
                    'c.sdsp x5, 24(sp)', 'c.sdsp x5, 24',
                )
            elif fset in (('rs1_n0',), ('c_rs1_n0',)):
                # c.jr / c.jalr rs1 (rs1 != 0)
                emit_c('s1:reg', ['s1 != 0'], ['(s1 << 7)'], f'{mnem} x5', f'{mnem} x5')
            elif fset in (('rd_n0', 'c_rs2_n0'), ('rd_rs1_n0', 'c_rs2_n0')):
                # c.mv / c.add rd, rs2 (rd != 0, rs2 != 0)
                emit_c('d:reg, s2:reg', ['d != 0', 's2 != 0'], ['(d << 7)', '(s2 << 2)'], f'{mnem} x5, x6', f'{mnem} x5, x6')
            else:
                continue
            seen.add(mnem)
            total_mnems += 1

    if c_lines:
        out.append('; ---- Compressed 16-bit Instructions (RV64C: rv_c + rv64_c) ----')
        out.append('')
        out.extend(c_lines)
        out.append('')

    return attach_means('\n'.join(out), {**RV64_MEANS, **_fp_means()}, 'rv64'), total_mnems, total_rules, test_cases


def rv_vector_property(op, fiat, llvm):
    # Give the three operands disjoint banks. Whole-register transfers must
    # also start at a multiple of their register group size.
    regs = re.findall(r'\b[vfx]\d+\b', fiat)
    slots, guards = {}, []
    group = re.match(r'v(?:mv|l|s)([1248])(?:r|re)', op)
    for i, reg in enumerate(regs):
        name = f'n{i}'
        if reg.startswith('v'):
            slots[reg] = f'v{{{name}+{8*(i+1)}}}'
            guards.append(f'@assume {name} < 8')
            if group and int(group[1]) > 1:
                guards.append(f'@assume ({name} & {int(group[1])-1}) == 0')
        else:
            slots[reg] = reg[0] + '{' + name + '}'
            guards.append(f'@assume {name} < 32')
    def expand(stmt):
        return re.sub(r'\b[vfx]\d+\b', lambda m: slots.get(m[0], m[0]), stmt)
    names = [f'n{i}:u8' for i in range(len(regs))]
    fiat, llvm = expand(fiat), expand(llvm)
    if fiat.endswith((', -3', ', 5')) or op == 'vsetivli':
        old = '4' if op == 'vsetivli' else fiat.split()[-1]
        names.append('k:u8')
        guards.append('@assume k < 32')
        imm = '({k} - 16)' if old == '-3' else '{k}'
        fiat, llvm = (stmt.replace(', ' + old, ', ' + imm) for stmt in (fiat, llvm))
    return [f"@property llvm_{op.replace('.', '_')} bytes", '@given ' + ', '.join(names),
            *guards, '@when ' + fiat, '@oracle llvm-rv64 ' + llvm,
            '@ensure size == 4', '@ensure little == reference']


@checked_immediates('rv')
def generate_rv64_vec(cache_dir, online=False):
    """Generate RVV 1.0 vector extension rules (`lib/gen/rv64-vec.fi`) from `rv_v`."""
    lut = _parse_rv_arg_lut(cache_dir, online=online)
    # RVV field positions (RISC-V V-extension 1.0)
    lut.setdefault('vd', (11, 7))
    lut.setdefault('vs3', (11, 7))
    lut.setdefault('vs1', (19, 15))
    lut.setdefault('vs2', (24, 20))
    lut.setdefault('vm', (25, 25))
    lut.setdefault('nf', (31, 29))
    lut.setdefault('simm5', (19, 15))
    lut.setdefault('zimm5', (19, 15))
    lut.setdefault('zimm10', (29, 20))
    lut.setdefault('zimm11', (30, 20))

    raw = read_spec(
        'rv64/extensions/rv_v',
        f'{RV64_BASE_URL}/extensions/rv_v',
        os.path.join(cache_dir, 'rv64', 'rv_v') if cache_dir else None,
        online=online,
    ).decode('utf-8')

    out = [
        '; gen/rv64-vec.fi – Auto-generated RISC-V 64 Vector 1.0 (RVV) encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/riscv/riscv-opcodes (vendored in third_party/isa-specs/rv64/extensions/rv_v)',
        '; Generator: python3 tools/gen_isa_rules.py rv64',
        '; Layer:     opt-in RVV 1.0 vector rules (32-bit little-endian RV64V words).',
        ';            Include after `lib/rv64.fi` when targeting RV64V.',
        '; Registers: adds `v0`..`v31` (class `vreg`, encoding 0..31).',
        '',
        '; ---- Vector registers (class `vreg`, encoding 0..31) ----',
        '',
    ]
    for i in range(32):
        out.append(f'let v{i:<2d} : vreg = {i}')
    out.append('')

    seen = set()
    total_rules = 0
    test_cases = []

    for raw_line in raw.splitlines():
        s = raw_line.strip()
        if not s or s.startswith('#') or s.startswith('$'):
            continue
        mnem, fixed, fields = _parse_rv_line(s)
        if not re.match(r'^[a-z][a-z0-9_.]*$', mnem) or mnem in seen:
            continue
        fset = tuple(fields)
        from_str = f'RISC-V Vector 1.0 ISA ({mnem.upper()}, riscv-opcodes:rv_v)'
        # Default unmasked (vm=1) when vm field is present
        base_word = fixed | (1 << 25) if 'vm' in fset else fixed
        # FP scalar operand check (`.vf`, `.wf`, `.vfm`, `vfmv.s.f`, `vfmv.v.f`, `vfmv.f.s`)
        is_fp_s1 = mnem.endswith(('.vf', '.wf', '.vfm', '.s.f', '.v.f'))
        # RVV multiply-accumulate instructions take (vd, s1, vs2) instead of (vd, vs2, s1)
        is_mac = any(k in mnem for k in ('macc', 'madd', 'msac', 'msub'))

        def emit_v(pat, asserts, parts, fiat_s, gas_s):
            nonlocal total_rules
            out.append(f'@from "{from_str}"')
            out.extend(rv_vector_property(mnem, fiat_s, gas_s))
            expr = ' | '.join([f'0x{base_word:08X}'] + parts) if parts else f'0x{base_word:08X}'
            if not asserts:
                out.append(f'rule {mnem} {pat} => emit 4, {expr}')
            else:
                out.append(f'rule {mnem} {pat}')
                for a in asserts:
                    out.append(f'    assert {a}')
                out.append(f'    emit 4, {expr}')
                out.append('end')
            total_rules += 1
            seen.add(mnem)
            test_cases.append((fiat_s, gas_s, 'rv_v'))

        if fset in (('vm', 'vs2', 'vs1', 'vd'), ('vs2', 'vs1', 'vd')):
            has_v0 = mnem.endswith(('vvm', 'vxm', 'vim', 'vfm'))
            gas_tail = ', v0' if has_v0 else ''
            if is_mac:
                emit_v(
                    'd:vreg, s1:vreg, s2:vreg', [],
                    [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['vs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v8, v3, v2', f'{mnem} v8, v3, v2{gas_tail}',
                )
            else:
                emit_v(
                    'd:vreg, s2:vreg, s1:vreg', [],
                    [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['vs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v8, v2, v3', f'{mnem} v8, v2, v3{gas_tail}',
                )
        elif fset in (('vm', 'vs2', 'rs1', 'vd'), ('vs2', 'rs1', 'vd')):
            has_v0 = mnem.endswith(('vxm', 'vfm'))
            gas_tail = ', v0' if has_v0 else ''
            if is_fp_s1:
                if is_mac:
                    emit_v(
                        'd:vreg, s1:freg, s2:vreg', [],
                        [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                        f'{mnem} v8, f6, v2', f'{mnem} v8, f6, v2{gas_tail}',
                    )
                else:
                    emit_v(
                        'd:vreg, s2:vreg, s1:freg', [],
                        [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                        f'{mnem} v8, v2, f6', f'{mnem} v8, v2, f6{gas_tail}',
                    )
            else:
                if is_mac:
                    emit_v(
                        'd:vreg, s1:reg, s2:vreg', [],
                        [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                        f'{mnem} v8, x6, v2', f'{mnem} v8, x6, v2{gas_tail}',
                    )
                else:
                    emit_v(
                        'd:vreg, s2:vreg, s1:reg', [],
                        [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                        f'{mnem} v8, v2, x6', f'{mnem} v8, v2, x6{gas_tail}',
                    )
        elif fset == ('vm', 'vs2', 'fs1', 'vd'):
            if is_mac:
                emit_v(
                    'd:vreg, s1:freg, s2:vreg', [],
                    [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['fs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v8, f6, v2', f'{mnem} v8, f6, v2',
                )
            else:
                emit_v(
                    'd:vreg, s2:vreg, s1:freg', [],
                    [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['fs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v8, v2, f6', f'{mnem} v8, v2, f6',
                )
        elif fset in (('vm', 'vs2', 'vd'), ('vs2', 'vd')):
            emit_v(
                'd:vreg, s2:vreg', [],
                [_rv_shift('s2', *lut['vs2']), _rv_shift('d', *lut['vd'])],
                f'{mnem} v8, v16', f'{mnem} v8, v16',
            )
        elif fset == ('vs1', 'vd'):
            emit_v(
                'd:vreg, s1:vreg', [],
                [_rv_shift('s1', *lut['vs1']), _rv_shift('d', *lut['vd'])],
                f'{mnem} v4, v2', f'{mnem} v4, v2',
            )
        elif fset in (('vm', 'vs2', 'simm5', 'vd'), ('vs2', 'simm5', 'vd')):
            has_v0 = mnem.endswith('vim')
            gas_tail = ', v0' if has_v0 else ''
            emit_v(
                'd:vreg, s2:vreg, imm', ['fits(5, imm)'],
                [_rv_shift('s2', *lut['vs2']), _rv_shift('imm', *lut['simm5'], True), _rv_shift('d', *lut['vd'])],
                f'{mnem} v4, v2, -3', f'{mnem} v4, v2, -3{gas_tail}',
            )
        elif fset == ('vm', 'vs2', 'zimm5', 'vd'):
            emit_v(
                'd:vreg, s2:vreg, imm', ['imm >= 0', 'imm < 32'],
                [_rv_shift('s2', *lut['vs2']), _rv_shift('imm', *lut['zimm5'], True), _rv_shift('d', *lut['vd'])],
                f'{mnem} v4, v2, 5', f'{mnem} v4, v2, 5',
            )
        elif fset == ('simm5', 'vd'):
            emit_v(
                'd:vreg, imm', ['fits(5, imm)'],
                [_rv_shift('imm', *lut['simm5'], True), _rv_shift('d', *lut['vd'])],
                f'{mnem} v4, -3', f'{mnem} v4, -3',
            )
        elif fset == ('vm', 'vd'):
            emit_v(
                'd:vreg', [],
                [_rv_shift('d', *lut['vd'])],
                f'{mnem} v4', f'{mnem} v4',
            )
        elif fset in (('rs1', 'vd'), ('nf', 'vm', 'rs1', 'vd')):
            if mnem in ('vmv.v.x', 'vmv.s.x'):
                emit_v(
                    'd:vreg, s1:reg', [],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v4, x6', f'{mnem} v4, x6',
                )
            elif mnem in ('vfmv.v.f', 'vfmv.s.f'):
                emit_v(
                    'd:vreg, s1:freg', [],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v4, f6', f'{mnem} v4, f6',
                )
            else:
                emit_v(
                    'd:vreg, [s1:reg]', [],
                    [_rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                    f'{mnem} v8, [x6]', f'{mnem} v8, (x6)',
                )
        elif fset in (('rs1', 'vs3'), ('nf', 'vm', 'rs1', 'vs3')):
            emit_v(
                's3:vreg, [s1:reg]', [],
                [_rv_shift('s1', *lut['rs1']), _rv_shift('s3', *lut['vs3'])],
                f'{mnem} v8, [x6]', f'{mnem} v8, (x6)',
            )
        elif fset == ('nf', 'vm', 'rs2', 'rs1', 'vd'):
            emit_v(
                'd:vreg, [s1:reg], s2:reg', [],
                [_rv_shift('s2', *lut['rs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                f'{mnem} v4, [x6], x7', f'{mnem} v4, (x6), x7',
            )
        elif fset == ('nf', 'vm', 'rs2', 'rs1', 'vs3'):
            emit_v(
                's3:vreg, [s1:reg], s2:reg', [],
                [_rv_shift('s2', *lut['rs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('s3', *lut['vs3'])],
                f'{mnem} v4, [x6], x7', f'{mnem} v4, (x6), x7',
            )
        elif fset == ('nf', 'vm', 'vs2', 'rs1', 'vd'):
            emit_v(
                'd:vreg, [s1:reg], s2:vreg', [],
                [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['vd'])],
                f'{mnem} v4, [x6], v2', f'{mnem} v4, (x6), v2',
            )
        elif fset == ('nf', 'vm', 'vs2', 'rs1', 'vs3'):
            emit_v(
                's3:vreg, [s1:reg], s2:vreg', [],
                [_rv_shift('s2', *lut['vs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('s3', *lut['vs3'])],
                f'{mnem} v4, [x6], v2', f'{mnem} v4, (x6), v2',
            )
        elif fset in (('vs2', 'rd'), ('vm', 'vs2', 'rd')):
            if mnem == 'vfmv.f.s':
                emit_v(
                    'd:freg, s2:vreg', [],
                    [_rv_shift('s2', *lut['vs2']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} f5, v2', f'{mnem} f5, v2',
                )
            else:
                emit_v(
                    'd:reg, s2:vreg', [],
                    [_rv_shift('s2', *lut['vs2']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, v2', f'{mnem} x5, v2',
                )
        elif fset == ('rs2', 'rs1', 'rd') and mnem == 'vsetvl':
            emit_v(
                'd:reg, s1:reg, s2:reg', [],
                [_rv_shift('s2', *lut['rs2']), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                'vsetvl x5, x6, x7', 'vsetvl x5, x6, x7',
            )
        elif fset == ('zimm11', 'rs1', 'rd') and mnem == 'vsetvli':
            emit_v(
                'd:reg, s1:reg, vtype', ['vtype >= 0', 'vtype < 2048'],
                [_rv_shift('vtype', *lut['zimm11'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                'vsetvli x5, x6, 0x0D0', 'vsetvli x5, x6, e32, m1, ta, ma',
            )
        elif fset == ('zimm10', 'zimm5', 'rd') and mnem == 'vsetivli':
            emit_v(
                'd:reg, avl, vtype', ['avl >= 0', 'avl < 32', 'vtype >= 0', 'vtype < 1024'],
                [_rv_shift('vtype', *lut['zimm10'], True), _rv_shift('avl', *lut['zimm5'], True), _rv_shift('d', *lut['rd'])],
                'vsetivli x5, 4, 0x0D0', 'vsetivli x5, 4, e32, m1, ta, ma',
            )

    return gen_runtime_properties.attach('\n'.join(out) + '\n', 'rv64'), len(seen), total_rules, test_cases


# ============================================================================
# 2. AArch64 generator (from Arm Machine Readable Architecture XML)
# ============================================================================

A64_XML_URL = 'https://developer.arm.com/-/media/developer/products/architecture/armv9-a-architecture/2023-12/ISA_A64_xml_A_profile-2023-12.tar.gz'

A64_ALLOWED_FEATURES = {
    '', 'FEAT_LSE', 'FEAT_CRC32', 'FEAT_RCPC', 'FEAT_RCPC2', 'FEAT_LRCPC', 'FEAT_LRCPC2',
    'FEAT_FRINTTS', 'FEAT_FlagM', 'FEAT_FlagM2', 'FEAT_SB', 'FEAT_RAS', 'FEAT_DGH', 'FEAT_WFxT',
    'FEAT_SPECRES', 'FEAT_JSCVT', 'FEAT_DPB', 'FEAT_DOTPROD',
    'FEAT_PAuth', 'FEAT_CSSC',
}

# Map Arm XML operand templates -> list of (fiat_tok, field_name, fiat_sample, gas_sample, asserts)
# Each entry maps normalized asmtemplate operand string to exact register/immediate binding.
A64_TEMPLATES = {
    '': ([], []),
    '<Xd>': (
        [('d:reg', 'Rd', 'x1', 'x1')], [],
    ),
    '<Xt>': (
        [('t:reg', 'Rd', 'x1', 'x1')], [],
    ),
    '<Xn>': (
        [('n:reg', 'Rn', 'x1', 'x1')], [],
    ),
    '<Xd>, <Xn|SP>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2')], [],
    ),
    '<Xn>, <Xm|SP>': (
        [('n:reg', 'Rn', 'x1', 'x1'), ('m:reg', 'Rm', 'x2', 'x2')], [],
    ),
    '<Wd>, <Wn>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2')], [],
    ),
    '<Xd>, <Xn>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2')], [],
    ),
    '<Wd>, <Wn>, <Wm>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('m:wreg', 'Rm', 'w3', 'w3')], [],
    ),
    '<Xd>, <Xn>, <Xm>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2'), ('m:reg', 'Rm', 'x3', 'x3')], [],
    ),
    '<Wd>, <Wn>, <Wm>{, <shift> #<amount>}': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('m:wreg', 'Rm', 'w3', 'w3')], [],
    ),
    '<Xd>, <Xn>, <Xm>{, <shift> #<amount>}': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2'), ('m:reg', 'Rm', 'x3', 'x3')], [],
    ),
    '<Wd>, <Wn>, <Xm>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('m:reg', 'Rm', 'x3', 'x3')], [],
    ),
    '<Wd>, <Wn>, <Wm>, <Wa>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('m:wreg', 'Rm', 'w3', 'w3'), ('a:wreg', 'Ra', 'w4', 'w4')], [],
    ),
    '<Xd>, <Xn>, <Xm>, <Xa>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2'), ('m:reg', 'Rm', 'x3', 'x3'), ('a:reg', 'Ra', 'x4', 'x4')], [],
    ),
    '<Xd>, <Wn>, <Wm>, <Xa>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('m:wreg', 'Rm', 'w3', 'w3'), ('a:reg', 'Ra', 'x4', 'x4')], [],
    ),
    '<Wd>, <Wn>, <Wm>, <cond>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('m:wreg', 'Rm', 'w3', 'w3'), ('cond', 'cond', '0', 'eq')],
        ['cond >= 0', 'cond < 16'],
    ),
    '<Xd>, <Xn>, <Xm>, <cond>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2'), ('m:reg', 'Rm', 'x3', 'x3'), ('cond', 'cond', '0', 'eq')],
        ['cond >= 0', 'cond < 16'],
    ),
    '<Sd>, <Sn>, <Sm>, <cond>': (
        [('d:sreg', 'Rd', 'f1', 's1'), ('n:sreg', 'Rn', 'f2', 's2'), ('m:sreg', 'Rm', 'f3', 's3'), ('cond', 'cond', '0', 'eq')],
        ['cond >= 0', 'cond < 16'],
    ),
    '<Dd>, <Dn>, <Dm>, <cond>': (
        [('d:freg', 'Rd', 'd1', 'd1'), ('n:freg', 'Rn', 'd2', 'd2'), ('m:freg', 'Rm', 'd3', 'd3'), ('cond', 'cond', '0', 'eq')],
        ['cond >= 0', 'cond < 16'],
    ),
    '<Sn>, <Sm>, #<nzcv>, <cond>': (
        [('n:sreg', 'Rn', 'f1', 's1'), ('m:sreg', 'Rm', 'f2', 's2'), ('nzcv', 'nzcv', '0', '#0'), ('cond', 'cond', '0', 'eq')],
        ['nzcv >= 0', 'nzcv < 16', 'cond >= 0', 'cond < 16'],
    ),
    '<Dn>, <Dm>, #<nzcv>, <cond>': (
        [('n:freg', 'Rn', 'd1', 'd1'), ('m:freg', 'Rm', 'd2', 'd2'), ('nzcv', 'nzcv', '0', '#0'), ('cond', 'cond', '0', 'eq')],
        ['nzcv >= 0', 'nzcv < 16', 'cond >= 0', 'cond < 16'],
    ),
    '<Sd>, <Sn>': (
        [('d:sreg', 'Rd', 'f1', 's1'), ('n:sreg', 'Rn', 'f2', 's2')], [],
    ),
    '<Dd>, <Dn>': (
        [('d:freg', 'Rd', 'd1', 'd1'), ('n:freg', 'Rn', 'd2', 'd2')], [],
    ),
    '<Sd>, <Sn>, <Sm>': (
        [('d:sreg', 'Rd', 'f1', 's1'), ('n:sreg', 'Rn', 'f2', 's2'), ('m:sreg', 'Rm', 'f3', 's3')], [],
    ),
    '<Dd>, <Dn>, <Dm>': (
        [('d:freg', 'Rd', 'd1', 'd1'), ('n:freg', 'Rn', 'd2', 'd2'), ('m:freg', 'Rm', 'd3', 'd3')], [],
    ),
    '<Sd>, <Sn>, <Sm>, <Sa>': (
        [('d:sreg', 'Rd', 'f1', 's1'), ('n:sreg', 'Rn', 'f2', 's2'), ('m:sreg', 'Rm', 'f3', 's3'), ('a:sreg', 'Ra', 'f4', 's4')], [],
    ),
    '<Dd>, <Dn>, <Dm>, <Da>': (
        [('d:freg', 'Rd', 'd1', 'd1'), ('n:freg', 'Rn', 'd2', 'd2'), ('m:freg', 'Rm', 'd3', 'd3'), ('a:freg', 'Ra', 'd4', 'd4')], [],
    ),
    '<Wd>, <Sn>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:sreg', 'Rn', 'f2', 's2')], [],
    ),
    '<Wd>, <Dn>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:freg', 'Rn', 'd2', 'd2')], [],
    ),
    '<Xd>, <Sn>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:sreg', 'Rn', 'f2', 's2')], [],
    ),
    '<Xd>, <Dn>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:freg', 'Rn', 'd2', 'd2')], [],
    ),
    '<Sd>, <Wn>': (
        [('d:sreg', 'Rd', 'f1', 's1'), ('n:wreg', 'Rn', 'w2', 'w2')], [],
    ),
    '<Sd>, <Xn>': (
        [('d:sreg', 'Rd', 'f1', 's1'), ('n:reg', 'Rn', 'x2', 'x2')], [],
    ),
    '<Dd>, <Wn>': (
        [('d:freg', 'Rd', 'd1', 'd1'), ('n:wreg', 'Rn', 'w2', 'w2')], [],
    ),
    '<Dd>, <Xn>': (
        [('d:freg', 'Rd', 'd1', 'd1'), ('n:reg', 'Rn', 'x2', 'x2')], [],
    ),
    '<Ws>, <Wt>, [<Xn|SP>]': (
        [('s:wreg', 'Rs', 'w1', 'w1'), ('t:wreg', 'Rt', 'w2', 'w2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Xs>, <Xt>, [<Xn|SP>]': (
        [('s:reg', 'Rs', 'x1', 'x1'), ('t:reg', 'Rt', 'x2', 'x2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Ws>, <Wt>, [<Xn|SP>{,#0}]': (
        [('s:wreg', 'Rs', 'w1', 'w1'), ('t:wreg', 'Rt', 'w2', 'w2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Xs>, <Xt>, [<Xn|SP>{,#0}]': (
        [('s:reg', 'Rs', 'x1', 'x1'), ('t:reg', 'Rt', 'x2', 'x2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Wt>, [<Xn|SP>{,#0}]': (
        [('t:wreg', 'Rt', 'w1', 'w1'), ('[n:reg]', 'Rn', '[x2]', '[x2]')], [],
    ),
    '<Xt>, [<Xn|SP>{,#0}]': (
        [('t:reg', 'Rt', 'x1', 'x1'), ('[n:reg]', 'Rn', '[x2]', '[x2]')], [],
    ),
    '<Wt>, [<Xn|SP>{, #<simm>}]': (
        [('t:wreg', 'Rt', 'w1', 'w1'), ('[n:reg]', 'Rn', '[x2]', '[x2]')], [],
    ),
    '<Xt>, [<Xn|SP>{, #<simm>}]': (
        [('t:reg', 'Rt', 'x1', 'x1'), ('[n:reg]', 'Rn', '[x2]', '[x2]')], [],
    ),
    '<Wt>, [<Xn|SP>{, #<pimm>}]': (
        [('t:wreg', 'Rt', 'w1', 'w1'), ('[n:reg]', 'Rn', '[x2]', '[x2]')], [],
    ),
    '<Xt>, [<Xn|SP>{, #<pimm>}]': (
        [('t:reg', 'Rt', 'x1', 'x1'), ('[n:reg]', 'Rn', '[x2]', '[x2]')], [],
    ),
    '<Wd>, <Wn>, #<immr>, #<imms>': (
        [('d:wreg', 'Rd', 'w1', 'w1'), ('n:wreg', 'Rn', 'w2', 'w2'), ('immr', 'immr', '3', '#3'), ('imms', 'imms', '7', '#7')],
        ['immr >= 0', 'immr < 32', 'imms >= 0', 'imms < 32'],
    ),
    '<Xd>, <Xn>, #<immr>, #<imms>': (
        [('d:reg', 'Rd', 'x1', 'x1'), ('n:reg', 'Rn', 'x2', 'x2'), ('immr', 'immr', '3', '#3'), ('imms', 'imms', '7', '#7')],
        ['immr >= 0', 'immr < 64', 'imms >= 0', 'imms < 64'],
    ),
    '<Wn>, <Wm>, #<nzcv>, <cond>': (
        [('n:wreg', 'Rn', 'w1', 'w1'), ('m:wreg', 'Rm', 'w2', 'w2'), ('nzcv', 'nzcv', '0', '#0'), ('cond', 'cond', '0', 'eq')],
        ['nzcv >= 0', 'nzcv < 16', 'cond >= 0', 'cond < 16'],
    ),
    '<Xn>, <Xm>, #<nzcv>, <cond>': (
        [('n:reg', 'Rn', 'x1', 'x1'), ('m:reg', 'Rm', 'x2', 'x2'), ('nzcv', 'nzcv', '0', '#0'), ('cond', 'cond', '0', 'eq')],
        ['nzcv >= 0', 'nzcv < 16', 'cond >= 0', 'cond < 16'],
    ),
    '<Wn>': (
        [('n:wreg', 'Rn', 'w1', 'w1')], [],
    ),
    '<Xn>, #<shift>, #<mask>': (
        [('n:reg', 'Rn', 'x1', 'x1'), ('sh', 'imm6', '3', '#3'), ('mask', 'mask', '5', '#5')],
        ['sh >= 0', 'sh < 64', 'mask >= 0', 'mask < 16'],
    ),
    '<Wt1>, <Wt2>, [<Xn|SP>{,#0}]': (
        [('t1:wreg', 'Rt', 'w1', 'w1'), ('t2:wreg', 'Rt2', 'w2', 'w2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Xt1>, <Xt2>, [<Xn|SP>{,#0}]': (
        [('t1:reg', 'Rt', 'x1', 'x1'), ('t2:reg', 'Rt2', 'x2', 'x2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Ws>, <Wt1>, <Wt2>, [<Xn|SP>{,#0}]': (
        [('s:wreg', 'Rs', 'w1', 'w1'), ('t1:wreg', 'Rt', 'w2', 'w2'), ('t2:wreg', 'Rt2', 'w7', 'w7'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Ws>, <Xt1>, <Xt2>, [<Xn|SP>{,#0}]': (
        [('s:wreg', 'Rs', 'w1', 'w1'), ('t1:reg', 'Rt', 'x3', 'x3'), ('t2:reg', 'Rt2', 'x4', 'x4'), ('[n:reg]', 'Rn', '[x5]', '[x5]')], [],
    ),
    '<Wt1>, <Wt2>, [<Xn|SP>{, #<imm>}]': (
        [('t1:wreg', 'Rt', 'w1', 'w1'), ('t2:wreg', 'Rt2', 'w2', 'w2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '<Xt1>, <Xt2>, [<Xn|SP>{, #<imm>}]': (
        [('t1:reg', 'Rt', 'x1', 'x1'), ('t2:reg', 'Rt2', 'x2', 'x2'), ('[n:reg]', 'Rn', '[x3]', '[x3]')], [],
    ),
    '#<imm>': (
        [('imm', 'imm16', '7', '#7')], ['imm >= 0', 'imm < 65536'],
    ),
    '{#<imm>}': (
        [('imm', 'imm16', '7', '#7')], ['imm >= 0', 'imm < 65536'],
    ),
    '<option>|#<imm>': (
        [('opt', 'CRm', '15', '#15')], ['opt >= 0', 'opt < 16'],
    ),
    '{<option>|#<imm>}': (
        [('opt', 'CRm', '15', '#15')], ['opt >= 0', 'opt < 16'],
    ),
}


def _parse_a64_bits(regdiagram, enc):
    """Merge <regdiagram> boxes with <encoding> box overrides.
    Returns (fixed_word, var_fields_dict) where var_fields_dict maps name -> (hi, lo, width),
    or (None, None) if a box has an unsupported partial bit pattern.
    """
    # Collect bit-level cells: 32 bits indexed 31..0
    bit_val = [None] * 32
    field_ranges = {}

    def apply_box(box):
        hi = int(box.attrib['hibit'])
        w = int(box.attrib.get('width', '1'))
        name = box.attrib.get('name', '')
        cs = box.findall('c')
        if cs:
            pos = hi
            for c in cs:
                colspan = int(c.attrib.get('colspan', '1'))
                txt = (c.text or '').strip()
                if txt in ('0', '1') and colspan == 1:
                    bit_val[pos] = int(txt)
                elif re.match(r'^[01]+$', txt) and len(txt) == colspan:
                    for j, ch in enumerate(txt):
                        bit_val[pos - j] = int(ch)
                elif txt.startswith('(') and txt.endswith(')') and txt[1:-1] in ('0', '1') and colspan == 1:
                    bit_val[pos] = int(txt[1:-1])
                pos -= colspan
        if name:
            field_ranges[name] = (hi, hi - w + 1, w)

    for box in regdiagram.findall('box'):
        apply_box(box)
    for box in enc.findall('box'):
        apply_box(box)

    fixed = 0
    for b in range(32):
        if bit_val[b] == 1:
            fixed |= (1 << b)

    # Identify variable fields (fields that still have unset bits)
    var_fields = {}
    covered_unknowns = set()
    for name, (hi, lo, w) in field_ranges.items():
        unset = [b for b in range(lo, hi + 1) if bit_val[b] is None]
        if not unset:
            continue
        if len(unset) != w:
            # Partially constrained field (not a pure register/imm slice)
            return None, None
        var_fields[name] = (hi, lo, w)
        covered_unknowns.update(unset)

    # Reject if any unnamed bit is still None
    for b in range(32):
        if bit_val[b] is None and b not in covered_unknowns:
            return None, None

    return fixed, var_fields


@checked_immediates('a')
def generate_a64(cache_dir, online=False):
    raw = read_spec(
        'a64/a64-xml.tar.xz',
        A64_XML_URL,
        os.path.join(cache_dir, 'a64', 'ISA_A64_xml.tar.gz') if cache_dir else None,
        online=online,
        timeout=120,
    )
    existing = existing_handwritten_heads(os.path.join(LIB_DIR, 'a64.fi'))
    seen_rules = set()  # (mnem, fiat_pat)
    buckets = {'general': [], 'float': [], 'system': []}
    mnem_set = set()
    test_cases = []

    xml_blobs = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:*') as tf:
        for member in tf:
            if not member.isfile() or not member.name.endswith('.xml'):
                continue
            bn = os.path.basename(member.name)
            if bn in ('encodingindex.xml', 'fpsimdindex.xml', 'sveindex.xml', 'mortlachindex.xml', 'notice.xml', 'shared_pseudocode.xml'):
                continue
            xml_blobs.append((bn, tf.extractfile(member).read()))

    for bn, blob in sorted(xml_blobs, key=lambda x: x[0]):
            try:
                root = ET.fromstring(blob)
            except Exception:
                continue
            if root.tag != 'instructionsection' or root.attrib.get('type') == 'alias':
                continue
            sec_id = root.attrib.get('id', bn[:-4])
            top_dvs = {dv.attrib.get('key'): dv.attrib.get('value') for dv in root.findall('./docvars/docvar')}
            icls = top_dvs.get('instr-class', 'general').lower()
            if icls not in buckets:
                continue

            for ic in root.findall('./classes/iclass'):
                rd = ic.find('regdiagram')
                if rd is None or rd.attrib.get('form') != '32':
                    continue
                ic_feats = {av.attrib.get('feature', '') for av in ic.findall('./arch_variants/arch_variant')}
                if ic_feats and not (ic_feats & A64_ALLOWED_FEATURES):
                    continue
                for enc in ic.findall('encoding'):
                    enc_feats = {av.attrib.get('feature', '') for av in enc.findall('./arch_variants/arch_variant')}
                    if enc_feats and not (enc_feats & A64_ALLOWED_FEATURES):
                        continue
                    at = enc.find('asmtemplate')
                    if at is None:
                        continue
                    tmpl = ''.join(at.itertext()).strip()
                    parts = tmpl.split(None, 1)
                    mnem = parts[0].lower()
                    if mnem != 'b.<cond>' and not re.match(r'^[a-z][a-z0-9_.]*$', mnem):
                        continue
                    ops = re.sub(r'\s+', ' ', parts[1].strip()) if len(parts) > 1 else ''
                    # Normalize "{, #0}" / " {,#0}" -> "{,#0}"
                    ops_norm = ops.replace('{, #0}', '{,#0}').replace(' {,#0}', '{,#0}')
                    fixed, var_fields = _parse_a64_bits(rd, enc)
                    if fixed is None:
                        continue

                    a64_core_meta = isa_core_meta.A64_CORE_META
                    def _emit_a64_alias(amnem, pat, body_lines, fiat_s, gas_s):
                        if amnem in existing or (amnem, pat) in seen_rules or (amnem, pat) not in a64_core_meta:
                            return
                        seen_rules.add((amnem, pat))
                        enc_name = enc.attrib.get('name', sec_id)
                        meta = a64_core_meta[(amnem, pat)]
                        rl = list(meta['says']) + [f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"'] + list(meta['props'])
                        if meta['cost']:
                            rl.append(meta['cost'])
                        if len(body_lines) == 1 and not body_lines[0].startswith(('assert ', 'a.require_imm ')):
                            rl.append(f'rule {amnem} {pat} => {body_lines[0]}' if pat else f'rule {amnem} => {body_lines[0]}')
                        else:
                            rl.append(f'rule {amnem} {pat}' if pat else f'rule {amnem}')
                            rl.extend(f'    {b}' for b in body_lines)
                            rl.append('end')
                        buckets[icls].extend(rl)
                        mnem_set.add(amnem)
                        test_cases.append((fiat_s, gas_s, icls))

                    # Emit dotted / alias / bitfield / logical-imm / pair rules derived from MRA XML base encodings
                    if mnem == 'b.<cond>' and fixed == 0x54000000:
                        for cname, cc in (('eq', 0), ('ne', 1), ('hs', 2), ('lo', 3), ('mi', 4), ('pl', 5),
                                          ('vs', 6), ('vc', 7), ('hi', 8), ('ls', 9), ('ge', 10), ('lt', 11),
                                          ('gt', 12), ('le', 13)):
                            _emit_a64_alias(f'b.{cname}', 't', ['a.require_imm t', f'a.bcc {cc}, t'],
                                            f'b.{cname} $', f'b.{cname} .')
                        continue
                    if mnem == 'csel' and fixed == 0x9A800000:
                        for cname, cc in (('eq', 0), ('ne', 1), ('hs', 2), ('lo', 3), ('ge', 10), ('lt', 11), ('gt', 12), ('le', 13)):
                            _emit_a64_alias(f'csel.{cname}', 'd:reg, n:reg, m:reg', [f'a.csel {cc}, d, n, m'],
                                            f'csel.{cname} x5, x6, x7', f'csel x5, x6, x7, {cname}')
                    if mnem == 'csinc' and fixed == 0x9A800400:
                        for cname, cc in (('eq', 0), ('ne', 1), ('hs', 2), ('lo', 3), ('ge', 10), ('lt', 11), ('gt', 12), ('le', 13)):
                            _emit_a64_alias(f'cset.{cname}', 'd:reg', [f'a.cset {cc}, d'],
                                            f'cset.{cname} x5', f'cset x5, {cname}')
                    if mnem == 'add' and fixed == 0x91000000:
                        _emit_a64_alias('add.lo12', 'd:reg, n:reg, t', [
                            'a.require_imm t', f'emit 4, 0x{fixed:08X}|((t&0xFFF)<<10)|(n<<5)|d',
                        ], 'add.lo12 x5, x6, 24', 'add x5, x6, #24')
                    if mnem == 'sub' and fixed == 0xCB000000:
                        _emit_a64_alias('neg', 'd:reg, m:reg', [f'a.rrr 0x{fixed:08X}, d, 31, m'],
                                        'neg x5, x6', 'neg x5, x6')
                    if mnem == 'orn' and fixed == 0xAA200000:
                        _emit_a64_alias('mvn', 'd:reg, m:reg', [f'a.rrr 0x{fixed:08X}, d, 31, m'],
                                        'mvn x5, x6', 'mvn x5, x6')
                    if mnem == 'ands' and fixed == 0xEA000000:
                        _emit_a64_alias('tst', 'n:reg, m:reg', [f'a.rrr 0x{fixed:08X}, 31, n, m'],
                                        'tst x5, x6', 'tst x5, x6')
                    if mnem == 'madd' and fixed == 0x9B000000:
                        _emit_a64_alias('mul', 'd:reg, n:reg, m:reg', [f'a.rrr 0x{fixed | (31 << 10):08X}, d, n, m'],
                                        'mul x5, x6, x7', 'mul x5, x6, x7')
                    if mnem == 'dmb' and fixed == 0xD50330BF:
                        _emit_a64_alias('dmb.ish', '', [f'emit 4, 0x{fixed | (0xB << 8):08X}'],
                                        'dmb.ish', 'dmb ish')
                    if mnem in ('and', 'orr', 'eor') and fixed in (0x92000000, 0xB2000000, 0xD2000000):
                        am = f'{mnem}.imm'
                        _emit_a64_alias(am, 'd:reg, n:reg, N, immr, imms', [
                            'a.require_imm N', 'a.require_imm immr', 'a.require_imm imms',
                            f'assert (((N == 1) & ((imms >> 6) == 0) & (imms != 63)) | ((N == 0) & ((((imms >> 5) == 0) & (imms != 31)) | (((imms >> 4) == 2) & (imms != 47)) | (((imms >> 3) == 6) & (imms != 55)) | (((imms >> 2) == 14) & (imms != 59)) | (imms == 60)))) & ((immr >> 6) == 0), "{am}: not a bitmask immediate (N, immr, imms)"',
                            f'emit 4, 0x{fixed:08X}|(N<<22)|(immr<<16)|(imms<<10)|(n<<5)|d',
                        ], f'{am} x5, x6, 1, 0, 7', f'{mnem} x5, x6, #0xff')
                    if mnem == 'ubfm' and fixed == 0xD3400000:
                        _emit_a64_alias('lsl', 'd:reg, s:reg, n', [
                            'a.require_imm n', 'assert (n >> 6) == 0, "lsl: shift out of range"',
                            f'emit 4, 0x{fixed:08X}|(((64-n)&63)<<16)|((63-n)<<10)|(s<<5)|d',
                        ], 'lsl x5, x6, 3', 'lsl x5, x6, #3')
                        _emit_a64_alias('lsr', 'd:reg, s:reg, n', [
                            'a.require_imm n', 'assert (n >> 6) == 0, "lsr: shift out of range"',
                            f'emit 4, 0x{fixed | (63 << 10):08X}|(n<<16)|(s<<5)|d',
                        ], 'lsr x5, x6, 3', 'lsr x5, x6, #3')
                        _emit_a64_alias('ubfx', 'd:reg, n:reg, lsb, width', [
                            'a.require_imm lsb', 'a.require_imm width',
                            'assert (lsb >= 0) & (lsb < 64) & (width >= 1) & (width <= 64 - lsb), "ubfx bitfield out of range"',
                            f'emit 4, 0x{fixed:08X}|(lsb<<16)|((lsb+width-1)<<10)|(n<<5)|d',
                        ], 'ubfx x5, x6, 4, 8', 'ubfx x5, x6, #4, #8')
                    if mnem == 'sbfm' and fixed == 0x93400000:
                        _emit_a64_alias('asr', 'd:reg, s:reg, n', [
                            'a.require_imm n', 'assert (n >> 6) == 0, "asr: shift out of range"',
                            f'emit 4, 0x{fixed | (63 << 10):08X}|(n<<16)|(s<<5)|d',
                        ], 'asr x5, x6, 3', 'asr x5, x6, #3')
                        _emit_a64_alias('sbfx', 'd:reg, n:reg, lsb, width', [
                            'a.require_imm lsb', 'a.require_imm width',
                            'assert (lsb >= 0) & (lsb < 64) & (width >= 1) & (width <= 64 - lsb), "sbfx bitfield out of range"',
                            f'emit 4, 0x{fixed:08X}|(lsb<<16)|((lsb+width-1)<<10)|(n<<5)|d',
                        ], 'sbfx x5, x6, 4, 8', 'sbfx x5, x6, #4, #8')
                    if mnem == 'bfm' and fixed == 0xB3400000:
                        _emit_a64_alias('bfi', 'd:reg, n:reg, lsb, width', [
                            'a.require_imm lsb', 'a.require_imm width',
                            'assert (lsb >= 0) & (lsb < 64) & (width >= 1) & (width <= 64 - lsb), "bfi bitfield out of range"',
                            f'emit 4, 0x{fixed:08X}|(((64-lsb)&63)<<16)|((width-1)<<10)|(n<<5)|d',
                        ], 'bfi x5, x6, 4, 8', 'bfi x5, x6, #4, #8')
                    if mnem == 'ldp' and fixed == 0xA9400000:
                        _emit_a64_alias('ldp', 'd1:reg, d2:reg, [b:reg + o]', [
                            'a.require_imm o',
                            'assert d1 != d2, "ldp needs distinct destinations"',
                            'assert ((o & 7) == 0) & fits(7, o >> 3), "ldp offset must be 8-byte aligned in -512..504"',
                            f'emit 4, 0x{fixed:08X}|(((o>>3)&0x7F)<<15)|(d2<<10)|(b<<5)|d1',
                        ], 'ldp x5, x6, [x7 + 16]', 'ldp x5, x6, [x7, #16]')
                        continue
                    if mnem == 'stp' and fixed == 0xA9000000:
                        _emit_a64_alias('stp', 's1:reg, s2:reg, [b:reg + o]', [
                            'a.require_imm o',
                            'assert ((o & 7) == 0) & fits(7, o >> 3), "stp offset must be 8-byte aligned in -512..504"',
                            f'emit 4, 0x{fixed:08X}|(((o>>3)&0x7F)<<15)|(s2<<10)|(b<<5)|s1',
                        ], 'stp x5, x6, [x7 + 16]', 'stp x5, x6, [x7, #16]')
                        continue

                    if mnem in existing:
                        continue
                    # Optional fields that default to 0 when omitted in syntax
                    opt_zero = set()
                    if '{, <shift> #<amount>}' in ops_norm:
                        opt_zero.update(('shift', 'imm6'))
                    if '{, #<simm>}' in ops_norm:
                        opt_zero.add('imm9')
                    if '{, #<pimm>}' in ops_norm:
                        opt_zero.add('imm12')
                    if '{, #<imm>}' in ops_norm:
                        opt_zero.add('imm7')

                    # Special core system/pair forms (clrex, hint, mrs, msr, sys, sysl, casp*)
                    if mnem == 'clrex' and ops_norm == '{#<imm>}' and set(var_fields.keys()) == {'CRm'}:
                        if ('clrex', 'imm') not in seen_rules:
                            seen_rules.add(('clrex', 'imm'))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                'rule clrex imm',
                                '    assert imm >= 0',
                                '    assert imm < 16',
                                f'    emit 4, 0x{fixed:08X} | ((imm & 0xF) << 8)',
                                'end',
                            ])
                            mnem_set.add('clrex')
                            test_cases.append(('clrex 3', 'clrex #3', icls))
                        continue
                    if mnem == 'hint' and ops_norm == '#<imm>' and set(var_fields.keys()) == {'CRm', 'op2'}:
                        if ('hint', 'imm') not in seen_rules:
                            seen_rules.add(('hint', 'imm'))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                'rule hint imm',
                                '    assert imm >= 0',
                                '    assert imm < 128',
                                f'    emit 4, 0x{fixed:08X} | ((imm & 0x7F) << 5)',
                                'end',
                            ])
                            mnem_set.add('hint')
                            test_cases.append(('hint 3', 'hint #3', icls))
                        continue
                    if mnem == 'mrs' and set(var_fields.keys()) == {'o0', 'op1', 'CRn', 'CRm', 'op2', 'Rt'}:
                        pat = 't:reg, op0, op1, crn, crm, op2'
                        if ('mrs', pat) not in seen_rules:
                            seen_rules.add(('mrs', pat))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                f'rule mrs {pat}',
                                '    assert op0 >= 2',
                                '    assert op0 < 4',
                                '    assert op1 >= 0',
                                '    assert op1 < 8',
                                '    assert crn >= 0',
                                '    assert crn < 16',
                                '    assert crm >= 0',
                                '    assert crm < 16',
                                '    assert op2 >= 0',
                                '    assert op2 < 8',
                                f'    emit 4, 0x{fixed:08X} | (((op0 - 2) & 1) << 19) | ((op1 & 7) << 16) | ((crn & 15) << 12) | ((crm & 15) << 8) | ((op2 & 7) << 5) | (t & 31)',
                                'end',
                            ])
                            mnem_set.add('mrs')
                            test_cases.append(('mrs x3, 3, 3, 13, 0, 2', 'mrs x3, s3_3_c13_c0_2', icls))
                        continue
                    if mnem == 'msr' and set(var_fields.keys()) == {'o0', 'op1', 'CRn', 'CRm', 'op2', 'Rt'}:
                        pat = 'op0, op1, crn, crm, op2, t:reg'
                        if ('msr', pat) not in seen_rules:
                            seen_rules.add(('msr', pat))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                f'rule msr {pat}',
                                '    assert op0 >= 2',
                                '    assert op0 < 4',
                                '    assert op1 >= 0',
                                '    assert op1 < 8',
                                '    assert crn >= 0',
                                '    assert crn < 16',
                                '    assert crm >= 0',
                                '    assert crm < 16',
                                '    assert op2 >= 0',
                                '    assert op2 < 8',
                                f'    emit 4, 0x{fixed:08X} | (((op0 - 2) & 1) << 19) | ((op1 & 7) << 16) | ((crn & 15) << 12) | ((crm & 15) << 8) | ((op2 & 7) << 5) | (t & 31)',
                                'end',
                            ])
                            mnem_set.add('msr')
                            test_cases.append(('msr 3, 3, 13, 0, 2, x3', 'msr s3_3_c13_c0_2, x3', icls))
                        continue
                    if mnem == 'sys' and set(var_fields.keys()) == {'op1', 'CRn', 'CRm', 'op2', 'Rt'}:
                        pat = 'op1, crn, crm, op2, t:reg'
                        if ('sys', pat) not in seen_rules:
                            seen_rules.add(('sys', pat))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                f'rule sys {pat}',
                                '    assert op1 >= 0',
                                '    assert op1 < 8',
                                '    assert crn >= 0',
                                '    assert crn < 16',
                                '    assert crm >= 0',
                                '    assert crm < 16',
                                '    assert op2 >= 0',
                                '    assert op2 < 8',
                                f'    emit 4, 0x{fixed:08X} | ((op1 & 7) << 16) | ((crn & 15) << 12) | ((crm & 15) << 8) | ((op2 & 7) << 5) | (t & 31)',
                                'end',
                            ])
                            mnem_set.add('sys')
                            test_cases.append(('sys 3, 7, 4, 1, x3', 'sys #3, c7, c4, #1, x3', icls))
                        continue
                    if mnem == 'sysl' and set(var_fields.keys()) == {'op1', 'CRn', 'CRm', 'op2', 'Rt'}:
                        pat = 't:reg, op1, crn, crm, op2'
                        if ('sysl', pat) not in seen_rules:
                            seen_rules.add(('sysl', pat))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                f'rule sysl {pat}',
                                '    assert op1 >= 0',
                                '    assert op1 < 8',
                                '    assert crn >= 0',
                                '    assert crn < 16',
                                '    assert crm >= 0',
                                '    assert crm < 16',
                                '    assert op2 >= 0',
                                '    assert op2 < 8',
                                f'    emit 4, 0x{fixed:08X} | ((op1 & 7) << 16) | ((crn & 15) << 12) | ((crm & 15) << 8) | ((op2 & 7) << 5) | (t & 31)',
                                'end',
                            ])
                            mnem_set.add('sysl')
                            test_cases.append(('sysl x3, 3, 7, 4, 1', 'sysl x3, #3, c7, c4, #1', icls))
                        continue
                    if mnem in ('casp', 'caspa', 'caspal', 'caspl') and set(var_fields.keys()) == {'Rs', 'Rn', 'Rt'}:
                        is_64 = ops_norm.startswith('<Xs>')
                        cls = 'reg' if is_64 else 'wreg'
                        pat = f's:{cls}, s2:{cls}, t:{cls}, t2:{cls}, [n:reg]'
                        if (mnem, pat) not in seen_rules:
                            seen_rules.add((mnem, pat))
                            enc_name = enc.attrib.get('name', sec_id)
                            buckets[icls].extend([
                                f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"',
                                f'rule {mnem} {pat}',
                                '    assert (s & 1) == 0',
                                '    assert s2 == s + 1',
                                '    assert (t & 1) == 0',
                                '    assert t2 == t + 1',
                                f'    emit 4, 0x{fixed:08X} | ((s & 31) << 16) | ((n & 31) << 5) | (t & 31)',
                                'end',
                            ])
                            mnem_set.add(mnem)
                            p = 'x' if is_64 else 'w'
                            test_cases.append((f'{mnem} {p}2, {p}3, {p}4, {p}5, [x6]', f'{mnem} {p}2, {p}3, {p}4, {p}5, [x6]', icls))
                        continue

                    a64_core_meta = isa_core_meta.A64_CORE_META
                    a64_core_heads = {m for m, _ in a64_core_meta}
                    a64_core_rrr = {
                        'and', 'eor', 'orr', 'asrv', 'lslv', 'lsrv', 'rorv', 'sdiv', 'udiv',
                        'fadd', 'fsub', 'fmul', 'fdiv',
                    }

                    def _emit_a64_core(pat, body_lines, fiat_s, gas_s):
                        if (mnem, pat) in seen_rules or (mnem, pat) not in a64_core_meta:
                            return
                        seen_rules.add((mnem, pat))
                        enc_name = enc.attrib.get('name', sec_id)
                        meta = a64_core_meta[(mnem, pat)]
                        rl = list(meta['says']) + [f'@from "Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})"'] + list(meta['props'])
                        if meta['cost']:
                            rl.append(meta['cost'])
                        if len(body_lines) == 1 and not body_lines[0].startswith(('assert ', 'a.require_imm ')):
                            rl.append(f'rule {mnem} {pat} => {body_lines[0]}' if pat else f'rule {mnem} => {body_lines[0]}')
                        else:
                            rl.append(f'rule {mnem} {pat}' if pat else f'rule {mnem}')
                            rl.extend(f'    {b}' for b in body_lines)
                            rl.append('end')
                        buckets[icls].extend(rl)
                        mnem_set.add(mnem)
                        test_cases.append((fiat_s, gas_s, icls))

                    if mnem == 'adr' and ops_norm == '<Xd>, <label>' and set(var_fields.keys()) == {'Rd', 'immhi', 'immlo'}:
                        _emit_a64_core('d:reg, t', [
                            'a.require_imm t',
                            'assert fits(21, t - $)',
                            f'emit 4, 0x{fixed:08X}|(((t-$)&3)<<29)|((((t-$)>>2)&0x7FFFF)<<5)|d',
                        ], 'adr x5, $', 'adr x5, .')
                        continue
                    if mnem == 'adrp' and ops_norm == '<Xd>, <label>' and set(var_fields.keys()) == {'Rd', 'immhi', 'immlo'}:
                        _emit_a64_core('d:reg, t', [
                            'a.require_imm t',
                            'assert fits(21, (t >> 12) - ($ >> 12))',
                            f'emit 4, 0x{fixed:08X}|((((t>>12)-($>>12))&3)<<29)|(((((t>>12)-($>>12))>>2)&0x7FFFF)<<5)|d',
                        ], 'adrp x5, $', 'adrp x5, .')
                        continue
                    if mnem in ('b', 'bl') and ops_norm == '<label>' and set(var_fields.keys()) == {'imm26'}:
                        _emit_a64_core('t', [
                            'a.require_imm t',
                            'assert fits(28, t - $) & (((t - $) & 3) == 0)',
                            f'emit 4, 0x{fixed:08X}|(((t-$)>>2)&0x3FFFFFF)',
                        ], f'{mnem} $', f'{mnem} .')
                        continue
                    if mnem in ('cbz', 'cbnz') and ops_norm == '<Xt>, <label>' and set(var_fields.keys()) == {'Rt', 'imm19'}:
                        _emit_a64_core('n:reg, t', [
                            'a.require_imm t',
                            'assert fits(21, t - $) & (((t - $) & 3) == 0)',
                            f'emit 4, 0x{fixed:08X}|((((t-$)>>2)&0x7FFFF)<<5)|n',
                        ], f'{mnem} x5, $', f'{mnem} x5, .')
                        continue
                    if mnem == 'ret' and ops_norm == '{<Xn>}' and set(var_fields.keys()) == {'Rn'}:
                        _emit_a64_core('', [f'emit 4, 0x{fixed | (30 << 5):08X}'], 'ret', 'ret')
                        continue
                    if mnem == 'svc' and ops_norm == '#<imm>' and set(var_fields.keys()) == {'imm16'}:
                        _emit_a64_core('n', [
                            'a.require_imm n',
                            'assert (n >> 16) == 0, "svc: immediate out of range"',
                            f'emit 4, 0x{fixed:08X}|(n<<5)',
                        ], 'svc 0', 'svc #0')
                        continue
                    if mnem == 'fcmp' and ops_norm in ('<Dn>, <Dm>', '<Sn>, <Sm>') and set(var_fields.keys()) == {'Rn', 'Rm'}:
                        cls = 'freg' if ops_norm.startswith('<D') else 'sreg'
                        p = 'd' if cls == 'freg' else 'f'
                        gp = 'd' if cls == 'freg' else 's'
                        _emit_a64_core(f'n:{cls}, m:{cls}', [
                            f'emit 4, 0x{fixed:08X}|(m<<16)|(n<<5)',
                        ], f'fcmp {p}5, {p}6', f'fcmp {gp}5, {gp}6')
                        continue
                    if mnem in ('ldaddal', 'swpal', 'casal') and ops_norm in ('<Xs>, <Xt>, [<Xn|SP>]', '<Xs>, <Xt>, [<Xn|SP>{,#0}]') and set(var_fields.keys()) == {'Rs', 'Rt', 'Rn'}:
                        _emit_a64_core('s:reg, t:reg, [b:reg]', [
                            f'emit 4, 0x{fixed:08X}|(s<<16)|(b<<5)|t',
                        ], f'{mnem} x5, x6, [x7]', f'{mnem} x5, x6, [x7]')
                        continue

                    if ops_norm not in A64_TEMPLATES:
                        continue
                    op_specs, asserts = A64_TEMPLATES[ops_norm]

                    # Verify every variable field in the encoding is bound by op_specs or opt_zero
                    needed_fields = {f for _, f, _, _ in op_specs}
                    extra = set(var_fields.keys()) - needed_fields
                    if not (needed_fields <= set(var_fields.keys()) and extra <= opt_zero):
                        continue

                    fiat_pat = ', '.join(tok for tok, _, _, _ in op_specs)
                    if mnem in a64_core_heads and (mnem, fiat_pat) not in a64_core_meta:
                        continue
                    if (mnem, fiat_pat) in seen_rules:
                        continue
                    seen_rules.add((mnem, fiat_pat))

                    enc_name = enc.attrib.get('name', sec_id)
                    from_str = f'Arm ARM (A64 XML 2023-12), {sec_id} ({enc_name})'
                    shift_parts = []
                    for tok, fname, _, _ in op_specs:
                        hi, lo, w = var_fields[fname]
                        var = tok.strip('[]').split(':', 1)[0]
                        mask = (w > 5)
                        shift_parts.append(_rv_shift(var, hi, lo, mask_needed=mask))
                    expr = ' | '.join([f'0x{fixed:08X}'] + shift_parts) if shift_parts else f'0x{fixed:08X}'

                    if (mnem, fiat_pat) in a64_core_meta:
                        meta = a64_core_meta[(mnem, fiat_pat)]
                        lines = list(meta['says']) + [f'@from "{from_str}"'] + list(meta['props'])
                        if meta['cost']:
                            lines.append(meta['cost'])
                        if mnem in a64_core_rrr and not asserts:
                            lines.append(f'rule {mnem} {fiat_pat} => a.rrr 0x{fixed:08X}, d, n, m')
                        elif not asserts:
                            lines.append(f'rule {mnem} {fiat_pat} => emit 4, {expr}' if fiat_pat else f'rule {mnem} => emit 4, {expr}')
                        else:
                            lines.append(f'rule {mnem} {fiat_pat}' if fiat_pat else f'rule {mnem}')
                            for a in asserts:
                                lines.append(f'    assert {a}')
                            lines.append(f'    emit 4, {expr}')
                            lines.append('end')
                    else:
                        lines = [f'@from "{from_str}"']
                        if not asserts:
                            lines.append(f'rule {mnem} {fiat_pat} => emit 4, {expr}' if fiat_pat else f'rule {mnem} => emit 4, {expr}')
                        else:
                            lines.append(f'rule {mnem} {fiat_pat}' if fiat_pat else f'rule {mnem}')
                            for a in asserts:
                                lines.append(f'    assert {a}')
                            lines.append(f'    emit 4, {expr}')
                            lines.append('end')
                    buckets[icls].extend(lines)
                    mnem_set.add(mnem)

                    fiat_s = f'{mnem} ' + ', '.join(fs for _, _, fs, _ in op_specs) if op_specs else mnem
                    gas_s = f'{mnem} ' + ', '.join(gs for _, _, _, gs in op_specs) if op_specs else mnem
                    test_cases.append((fiat_s, gas_s, icls))

    out = [
        '; gen/a64-ext.fi – Auto-generated AArch64 (ARMv8.0–8.5) extension encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    Arm Machine Readable Architecture XML (ISA_A64_xml_A_profile-2023-12)',
        '; Generator: python3 tools/gen_isa_rules.py a64',
        '; Layer:     native ISA extension rules (32-bit little-endian A64 words), included by `lib/a64.fi`.',
        '; Registers: uses `reg` (`x0`..`x30`,`xzr`), `wreg` (`w0`..`w30`,`wzr`), `freg` (`d0`..`d31`), `sreg` (`f0`..`f31`).',
        '; Note:      never shadows hand-written rules in `lib/a64.fi` (byte identity preserved).',
        '',
    ]
    titles = [
        ('general', 'A64 Base Integer, Multiply-Add, CRC32 & LSE Atomics'),
        ('float', 'A64 Scalar Floating-Point Extensions'),
        ('system', 'A64 System, Hint & Exception Instructions'),
    ]
    for key, title in titles:
        if buckets[key]:
            out.append(f'; ---- {title} ----')
            out.append('')
            out.extend(buckets[key])
            out.append('')

    return attach_means('\n'.join(out), _a64_means(), 'a64'), len(mnem_set), len(seen_rules), test_cases


A64_SIMD_FEATURES = {
    '', 'FEAT_AdvSIMD', 'FEAT_FP', 'FEAT_FP16', 'FEAT_DotProd', 'FEAT_BF16',
    'FEAT_I8MM', 'FEAT_FHM', 'FEAT_FCMA', 'FEAT_AES', 'FEAT_SHA1', 'FEAT_SHA256',
    'FEAT_SHA3', 'FEAT_SHA512', 'FEAT_SM3', 'FEAT_SM4', 'FEAT_PMULL', 'FEAT_RDM',
    'FEAT_FRINTTS', 'FEAT_JSCVT',
    'FEAT_SVE', 'FEAT_SVE2', 'FEAT_SVE_AES', 'FEAT_SVE_BitPerm', 'FEAT_SVE_SHA3',
    'FEAT_SVE_SM4', 'FEAT_SVE_PMULL128', 'FEAT_F32MM', 'FEAT_F64MM',
}

_A64_SIMD_TOK_RE = re.compile(
    r'^(?:'
    r'<(?:V|Z|P|X|W|B|H|S|D|Q)[a-z0-9]*>(?:\.(?:<T[a-z0-9]*>|16B|8B|8H|4H|4S|2S|2D|1D|1Q|B|H|S|D|Q))?'
    r'|<(?:V[a-z0-9]*|R)><[a-z0-9]+>'
    r'|<Pg>/(?:M|Z|<ZM>)'
    r')$'
)


def _a64_parse_valuetables(root):
    """Return list of (enclist_set_or_None, symbol_str, col_fields, rows) from <explanation> valuetables."""
    tables = []
    for exp in root.findall('.//explanation'):
        sym_el = exp.find('symbol')
        vt = exp.find('.//table[@class="valuetable"]')
        if sym_el is None or vt is None:
            continue
        sym = (sym_el.text or '').strip()
        cols = [(''.join(th.itertext())).strip() for th in vt.findall('.//thead//entry')]
        if len(cols) < 2 or cols[-1] != sym:
            continue
        col_fields = cols[:-1]
        rows = []
        for tr in vt.findall('.//tbody//row'):
            vals = [(''.join(td.itertext())).strip() for td in tr.findall('entry')]
            if len(vals) != len(cols):
                continue
            bit_strs, out_val = vals[:-1], vals[-1]
            if not out_val or 'RESERVED' in out_val.upper() or 'UNDEFINED' in out_val.upper():
                continue
            if any(not re.match(r'^[01]+$', bs) for bs in bit_strs):
                continue
            rows.append((tuple(int(bs, 2) for bs in bit_strs), out_val))
        if rows:
            enclist = exp.attrib.get('enclist', '').strip()
            enc_set = set(re.split(r'[\s,]+', enclist)) if enclist else None
            tables.append((enc_set, sym, col_fields, rows))
    return tables


def _a64_resolve_op(tok, sym_vals, var_fields):
    """Map an Arm XML operand token + resolved symbol values -> (fiat_cls, xml_field, fiat_sample_fmt, gas_sample_fmt) or None."""
    # Governing predicate <Pg>/M, <Pg>/Z, or <Pg>/<ZM>
    if tok == '<Pg>/M':
        if 'Pg' not in var_fields or var_fields['Pg'][2] not in (3, 4):
            return None
        return ('pm', 'Pg', 'p{i}.m', 'p{i}/m')
    if tok == '<Pg>/Z':
        if 'Pg' not in var_fields or var_fields['Pg'][2] not in (3, 4):
            return None
        return ('pz', 'Pg', 'p{i}.z', 'p{i}/z')
    if tok == '<Pg>/<ZM>':
        if 'Pg' not in var_fields or var_fields['Pg'][2] not in (3, 4):
            return None
        zm = sym_vals.get('<ZM>')
        if zm == 'M':
            return ('pm', 'Pg', 'p{i}.m', 'p{i}/m')
        if zm == 'Z':
            return ('pz', 'Pg', 'p{i}.z', 'p{i}/z')
        return None

    # Scalar <V><d>, <Va><n>, <Vb><d>, or GPR <R><d>/<R><n>/<R><m>
    m_v = re.match(r'^<(V[a-z0-9]*|R)><([a-z0-9]+)>$', tok)
    if m_v:
        vsym = f'<{m_v.group(1)}>'
        sfx = m_v.group(2)
        arr = sym_vals.get(vsym)
        if not arr:
            return None
        arr_l = arr.lower()
        cls_map = {
            'w': ('wreg', 'w{i}', 'w{i}'),
            'x': ('reg', 'x{i}', 'x{i}'),
            'b': ('breg', 'b{i}', 'b{i}'),
            'h': ('hreg', 'h{i}', 'h{i}'),
            's': ('sreg', 'f{i}', 's{i}'),
            'd': ('freg', 'd{i}', 'd{i}'),
            'q': ('qreg', 'q{i}', 'q{i}'),
        }
        if arr_l not in cls_map:
            return None
        fcls, fs, gs = cls_map[arr_l]
        for cand in (f'V{sfx}', f'R{sfx}'):
            if cand in var_fields and var_fields[cand][2] == 5:
                return (fcls, cand, fs, gs)
        return None

    # Register with optional arrangement: <Rd>.<T> or <Zd>.S or <Hd>
    m_r = re.match(r'^<([VZPXWBHSDQ])([a-z0-9]*)>(?:\.(<T[a-z0-9]*>|[0-9]*[BHSDQ]))?$', tok)
    if not m_r:
        return None
    kind, sfx, arr_tok = m_r.group(1), m_r.group(2), m_r.group(3)
    if arr_tok and arr_tok.startswith('<'):
        arr = sym_vals.get(arr_tok)
        if not arr:
            return None
    else:
        arr = arr_tok

    if kind == 'V':
        if not arr:
            return None
        arr_l = arr.lower()
        if arr_l not in ('8b', '16b', '4h', '8h', '2s', '4s', '1d', '2d', '1q'):
            return None
        for cand in (f'V{sfx}', f'R{sfx}'):
            if cand in var_fields and var_fields[cand][2] == 5:
                return (f'v{arr_l}', cand, f'v{{i}}.{arr_l}', f'v{{i}}.{arr_l}')
        return None
    if kind == 'Z':
        if not arr:
            return None
        arr_l = arr.lower()
        if arr_l not in ('b', 'h', 's', 'd', 'q'):
            return None
        cand = f'Z{sfx}'
        if cand in var_fields and var_fields[cand][2] == 5:
            return (f'z{arr_l}', cand, f'z{{i}}.{arr_l}', f'z{{i}}.{arr_l}')
        return None
    if kind == 'P':
        cand = f'P{sfx}'
        if cand not in var_fields:
            return None
        w = var_fields[cand][2]
        if arr:
            arr_l = arr.lower()
            if arr_l not in ('b', 'h', 's', 'd') or w != 4:
                return None
            return (f'p{arr_l}', cand, f'p{{i}}.{arr_l}', f'p{{i}}.{arr_l}')
        if w in (3, 4):
            return ('preg', cand, 'p{i}', 'p{i}')
        return None
    if kind in ('X', 'W', 'B', 'H', 'S', 'D', 'Q'):
        if arr:
            return None
        cls_map = {
            'X': ('reg', 'x{i}', 'x{i}'),
            'W': ('wreg', 'w{i}', 'w{i}'),
            'B': ('breg', 'b{i}', 'b{i}'),
            'H': ('hreg', 'h{i}', 'h{i}'),
            'S': ('sreg', 'f{i}', 's{i}'),
            'D': ('freg', 'd{i}', 'd{i}'),
            'Q': ('qreg', 'q{i}', 'q{i}'),
        }
        fcls, fs, gs = cls_map[kind]
        for cand in (f'R{sfx}', f'V{sfx}'):
            if cand in var_fields and var_fields[cand][2] == 5:
                return (fcls, cand, fs, gs)
        return None
    return None


def neon_lanes(op, width):
    """Return packed meaning statements and independent per-lane assertions."""
    count = 64 // width
    mask = (1 << width) - 1
    # The reference rearranges lists of lanes. The meaning indexes the original
    # registers directly, so a wrong half or stride is visible to the proof.
    sources = [[f'((old(x{r}) >> {i*width}) & {mask:#x})' for i in range(count)]
               for r in (0, 1)]
    a, b = sources
    pair = op in ('addp', 'sminp', 'smaxp', 'uminp', 'umaxp')
    if pair:
        a, b = (a+b)[::2], (a+b)[1::2]
    shuffle = op[:3] in ('zip', 'uzp', 'trn')
    if shuffle:
        part = int(op[-1])-1
        interleaved = [x for ab in zip(a, b) for x in ab]
        expected = {'zip': interleaved[part*count:(part+1)*count],
                    'uzp': (a+b)[part::2],
                    'trn': [x for ab in zip(a[part::2], b[part::2]) for x in ab]}[op[:3]]
    signed = op.startswith('s') or op in ('cmge', 'cmgt')
    body, checks = ['    packed = 0'], []
    for i in range(count):
        shift = i * width
        if shuffle:
            if op.startswith('zip'):
                reg, index = i % 2, (part*count+i)//2
            elif op.startswith('uzp'):
                reg, index = i//(count//2), (2*i+part) % count
            else:
                reg, index = i % 2, (i & ~1) + part
            value = f'lshr(o{reg+1}, {index*width})'
            oracle = expected[i]
        else:
            for j, var in enumerate(('a', 'b')):
                reg, index = (i//(count//2), (2*i+j) % count) if pair else (j, i)
                bits = f'lshr(o{reg+1}, {index*width})'
                extract = f'sext({width}, {bits})' if signed else f'{bits} & {mask:#x}'
                body.append(f'    {var} = {extract}')
            x, y = a[i], b[i]
            # Bias signed values into unsigned order for comparisons. In the
            # meaning the operands are already sign extended.
            bias = 1 << (width-1) if signed else 0
            lt = f'sltu({x} ^ {bias}, {y} ^ {bias})'
            gt = f'sltu({y} ^ {bias}, {x} ^ {bias})'
            if op in ('mul', 'addp'):
                sign = '*' if op == 'mul' else '+'
                value, oracle = f'a {sign} b', f'{x} {sign} {y}'
            elif op in ('cmeq', 'cmtst', 'cmge', 'cmgt', 'cmhi', 'cmhs'):
                cond = {'cmeq': 'a == b', 'cmtst': '(a & b) != 0', 'cmge': 'a >= b',
                        'cmgt': 'a > b', 'cmhi': 'a > b', 'cmhs': 'a >= b'}[op]
                value = f'0 - ({cond})'
                oracle = {'cmeq': f'select({x} ^ {y}, 0, -1)',
                          'cmtst': f'select({x} & {y}, -1, 0)',
                          'cmgt': f'-{gt}', 'cmhi': f'-{gt}',
                          'cmge': f'{lt} - 1', 'cmhs': f'{lt} - 1'}[op]
            elif op in ('smin', 'smax', 'umin', 'umax', 'sminp', 'smaxp', 'uminp', 'umaxp'):
                cmp = '<' if 'min' in op else '>'
                body.append(f'    choose = 0 - (a {cmp} b)')
                value = 'b ^ ((a ^ b) & choose)'
                oracle = f'select({lt if cmp == "<" else gt}, {x}, {y})'
            elif op in ('sabd', 'uabd'):
                value = '((a - b) ^ ((a - b) >> 63)) - ((a - b) >> 63)'
                oracle = f'select({lt}, {y} - {x}, {x} - {y})'
            elif op in ('shadd', 'uhadd', 'shsub', 'uhsub', 'srhadd', 'urhadd'):
                sign = '-' if op.endswith('sub') else '+'
                rounding = int(op[1] == 'r')
                value = f'(a {sign} b + {rounding}) >> 1'
                # For signed halving, bias both inputs. The offsets cancel
                # for subtraction and contribute one sign bit for addition.
                correction = bias if sign == '+' else 0
                oracle = f'((({x} ^ {bias}) {sign} ({y} ^ {bias}) + {rounding}) >> 1) ^ {correction}'
            else:
                return None
        body.append(f'    packed = packed | ((({value}) & {mask:#x}) << {shift})')
        checks.append(f'@ensure (x2 >> {shift}) & {mask:#x} == ({oracle}) & {mask:#x}')
    return [*body, '    o0 = packed'], checks


def neon_arithmetic(line):
    """Pack whole-register arithmetic in the meaning and check lanes separately."""
    match = re.fullmatch(r'rule ([a-z0-9]+) o0:v(8b|4h|2s), o1:v\2, o2:v\2 => .*', line)
    if not match:
        return [line]
    op, arr = match.groups()
    width = {'8b': 8, '4h': 16, '2s': 32}[arr]
    name = f'{op}_{arr}'
    if op in ('add', 'sub'):
        sign = '+' if op == 'add' else '-'
        lanes = range(0, 64, width)
        high = sum(1 << (i + width - 1) for i in lanes)
        low = (1 << 64) - 1 - high
        # Prevent inter-lane carry or borrow. Reconstruct the top bit of each
        # lane from the input signs and the carry/borrow out of the low part.
        left = f'(o1 & {low:#x})' if op == 'add' else f'(o1 | {high:#x})'
        correction = 'o1 ^ o2' if op == 'add' else f'o1 ^ o2 ^ {high:#x}'
        body = ['means', f'    partial = {left} {sign} (o2 & {low:#x})',
                f'    o0 = partial ^ (({correction}) & {high:#x})', 'end']
        checks = []
        for shift in lanes:
            mask = (1 << width) - 1
            checks.append(f'@ensure (x2 >> {shift}) & {mask:#x} == '
                         f'((old(x0) >> {shift}) {sign} (old(x1) >> {shift})) & {mask:#x}')
        destinations = (17, 18, 19)
    else:
        result = neon_lanes(op, width)
        if not result:
            return [line]
        statements, checks = result
        body = ['means', *statements, 'end']
        destinations = (17,)
    lines = []
    for dst in destinations:
        lines += [f'@property lanes_{name}_{dst} a64', '@given x0, x1, x2',
                  '@when fmov d17, x0', '@when fmov d18, x1',
                  f'@when {op} v{dst}.{arr}, v17.{arr}, v18.{arr}', f'@when fmov x2, d{dst}']
        lines.extend(checks)
    body.insert(-1, '    fregh[idx(o0)] = 0')
    # Independently seed and read
    # V19.D[1] with llvm-mc fixtures for INS V19.D[1], X0 and UMOV X0, V19.D[1].
    lines += [f'@property upper_{name} cpu-a64', '@given x0, x1',
              '@when fmov d17, x0', '@when fmov d18, x1',
              '@when emit 4, 0x4e181c13', f'@when {op} v19.{arr}, v17.{arr}, v18.{arr}',
              '@when emit 4, 0x4e183e60', '@ensure x0 == 0']
    return [*lines, line, *body]


def simd_encoding_property(mnem, resolved, fields, zero_cmp):
    """Independent assembler templates share only the declared operand choices."""
    args, fiat, llvm, classes = {}, [], [], []
    for cls, field, fiat_fmt, llvm_fmt in resolved:
        classes.append(cls)
        if field not in args:
            limit = 1 << fields[field][2]
            if cls in ('reg', 'wreg'):
                limit = min(limit, 31)  # X31 and W31 need instruction-specific spellings.
            args[field] = (f'n{len(args)}', limit)
        slot = '{' + args[field][0] + '}'
        fiat.append(fiat_fmt.format(i=slot))
        llvm.append(llvm_fmt.format(i=slot))
    if zero_cmp is not None:
        fiat.append('0')
        llvm.append(zero_cmp)
        classes.append('zero')
    key = '_'.join([mnem.replace('.', '_'), *classes])
    return [f'@property llvm_{key} bytes',
            '@given ' + ', '.join(f'{name}:u8' for name, _ in args.values()),
            *[f'@assume {name} < {limit}' for name, limit in args.values()],
            f'@when {mnem} ' + ', '.join(fiat),
            f'@oracle llvm-a64 {mnem} ' + ', '.join(llvm),
            '@ensure size == 4', '@ensure little == reference']


def extra_simd_property(line):
    """Immediate shifts, consecutive lists and predicated memory operands."""
    head = line.split('=>')[0].strip()
    _, op, args = head.split(' ', 2)
    pattern = args.split(', ')
    cls = pattern[0].split(':')[1]
    arr = cls[1:]
    limits = [32]
    guards = []
    if op == 'ext':
        limits += [32, 32, int(arr[:-1])]
        fiat = ', '.join(f'v{{n{i}}}.{arr}' for i in range(3)) + ', {n3}'
        llvm = fiat.replace('{n3}', '#{n3}')
    elif args.endswith(', sh'):
        bits = {'b': 8, 'h': 16, 's': 32, 'd': 64}[arr[-1]]
        right = op in ('sshr', 'ushr', 'srshr', 'urshr', 'sri', 'ssra', 'usra', 'srsra', 'ursra')
        limits += [32, bits + int(right)]
        if right:
            guards = ['@assume n2 > 0']
        fiat = f'v{{n0}}.{arr}, v{{n1}}.{arr}, {{n2}}'
        llvm = fiat.replace('{n2}', '#{n2}')
    elif cls.startswith('v') and args.endswith('[b:reg]'):
        # Exercise wraparound from V31 to V0.
        regs = ', '.join(f'v{{n0+{i}}}.{arr}' for i in range(len(pattern)-1))
        limits += [31]
        fiat = regs + ', [x{n1}]'
        llvm = '{ ' + regs + ' }, [x{n1}]'
    elif cls.startswith('z') and args.endswith('[o2:reg]'):
        limits += [8, 31]
        pred = 'p{n1}.z' if ':pz' in args else 'p{n1}'
        fiat = f'z{{n0}}.{arr}, {pred}, [x{{n2}}]'
        llvm = f'{{ z{{n0}}.{arr} }}, {pred.replace(".z", "/z")}, [x{{n2}}]'
    elif op in ('ptrue', 'ptrues'):
        limits = [16]
        fiat = llvm = f'p{{n0}}.{arr}'
    elif op in ('addvl', 'addpl'):
        limits = [31, 31, 64]
        fiat = 'x{n0}, x{n1}, {n2} - 32'
        llvm = 'x{n0}, x{n1}, #({n2} - 32)'
    elif args == 'o0:reg':
        limits = [31]
        fiat = llvm = 'x{n0}'
    else:
        raise ValueError(f'unrecognized SIMD form: {head}')
    key = f'{op}_{cls}_{len(pattern)}'
    return [f'@property llvm_{key} bytes',
            '@given ' + ', '.join(f'n{i}:u8' for i in range(len(limits))),
            *[f'@assume n{i} < {bound}' for i, bound in enumerate(limits)], *guards,
            f'@when {op} {fiat}', f'@oracle llvm-a64 {op} {llvm}',
            '@ensure size == 4', '@ensure little == reference']


@checked_immediates('a')
def generate_a64_simd(cache_dir, online=False):
    """Generate AArch64 NEON AdvSIMD and SVE/SVE2 register rules (`lib/gen/a64-simd.fi`) from Arm XML."""
    raw = read_spec(
        'a64/a64-xml.tar.xz',
        A64_XML_URL,
        os.path.join(cache_dir, 'a64', 'ISA_A64_xml.tar.gz') if cache_dir else None,
        online=online,
        timeout=120,
    )
    existing_base = set(isa_coverage.parse_fi(os.path.join(LIB_DIR, 'a64.fi'))['rule_heads']) | {
        m for m, _ in isa_core_meta.A64_CORE_META
    }
    scalar_only_classes = {'reg', 'wreg', 'freg', 'sreg'}

    xml_blobs = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:*') as tf:
        for member in tf:
            if not member.isfile() or not member.name.endswith('.xml'):
                continue
            bn = os.path.basename(member.name)
            if bn in ('encodingindex.xml', 'fpsimdindex.xml', 'sveindex.xml', 'mortlachindex.xml', 'notice.xml', 'shared_pseudocode.xml'):
                continue
            xml_blobs.append((bn, tf.extractfile(member).read()))

    seen_rules = set()  # (mnem, fiat_pat)
    buckets = {'neon': [], 'sve': []}
    mnem_set = set()
    test_cases = []

    for bn, blob in sorted(xml_blobs, key=lambda x: x[0]):
        try:
            root = ET.fromstring(blob)
        except Exception:
            continue
        if root.tag != 'instructionsection' or root.attrib.get('type') == 'alias':
            continue
        sec_id = root.attrib.get('id', bn[:-4])
        vtables = _a64_parse_valuetables(root)

        for ic in root.findall('./classes/iclass'):
            rd = ic.find('regdiagram')
            if rd is None or rd.attrib.get('form') != '32':
                continue
            ic_feats = {av.attrib.get('feature', '') for av in ic.findall('./arch_variants/arch_variant')}
            if ic_feats and not (ic_feats & A64_SIMD_FEATURES):
                continue

            for enc in ic.findall('encoding'):
                enc_name = enc.attrib.get('name', '')
                enc_feats = {av.attrib.get('feature', '') for av in enc.findall('./arch_variants/arch_variant')}
                if enc_feats and not (enc_feats & A64_SIMD_FEATURES):
                    continue
                at = enc.find('asmtemplate')
                if at is None:
                    continue
                tmpl = ''.join(at.itertext()).strip()
                parts = tmpl.split(None, 1)
                raw_mnem = parts[0].lower()
                has_brace2 = raw_mnem.endswith('{2}')
                mnem_base = raw_mnem[:-3] if has_brace2 else raw_mnem
                if not re.match(r'^[a-z][a-z0-9_]*$', mnem_base):
                    continue
                if len(parts) < 2:
                    continue
                ops = [o.strip() for o in re.sub(r'\s+', ' ', parts[1].strip()).split(',')]
                zero_cmp = None
                if ops and ops[-1] in ('#0', '#0.0'):
                    zero_cmp = ops[-1]
                    ops = ops[:-1]
                if not ops or not all(_A64_SIMD_TOK_RE.match(o) for o in ops):
                    continue
                is_sve = any('<Z' in o or '<P' in o for o in ops)
                is_neon = (not is_sve) and any(
                    k in o for o in ops for k in ('<V', '<H', '<B', '<Q', '.<T', '.16B', '.8B', '.8H', '.4H', '.4S', '.2S', '.2D', '.1D', '.1Q')
                )
                if not (is_sve or is_neon):
                    continue

                fixed_base, var_fields = _parse_a64_bits(rd, enc)
                if fixed_base is None:
                    continue

                # Find all <T...>, <ZM>, and scalar <V*><d>/<R><d> width symbols referenced in ops
                syms_needed = []
                for o in ops:
                    for sm in re.findall(r'<T[a-z0-9]*>|<ZM>|<(?:V[a-z0-9]*|R)(?=><)', o):
                        sym = sm if sm.endswith('>') else sm + '>'
                        if sym not in syms_needed:
                            syms_needed.append(sym)

                # Match valuetables for this encoding
                sym_tables = {}
                ok_syms = True
                for sym in syms_needed:
                    matched = None
                    for enc_set, t_sym, col_fields, rows in vtables:
                        if t_sym != sym:
                            continue
                        if enc_set is None or enc_name in enc_set:
                            matched = (col_fields, rows)
                            break
                    if matched is None:
                        ok_syms = False
                        break
                    sym_tables[sym] = matched
                if not ok_syms:
                    continue

                # Build consistent assignments of (field_bits -> sym_vals) across all needed symbols
                assignments = [({}, {})]  # list of (field_assign_dict, sym_val_dict)
                for sym in syms_needed:
                    col_fields, rows = sym_tables[sym]
                    new_assigns = []
                    for f_asgn, s_vals in assignments:
                        for bit_vals, out_val in rows:
                            nf = dict(f_asgn)
                            consistent = True
                            for cf, bv in zip(col_fields, bit_vals):
                                if cf in nf and nf[cf] != bv:
                                    consistent = False
                                    break
                                if cf in var_fields:
                                    nf[cf] = bv
                                else:
                                    consistent = False
                                    break
                            if consistent:
                                ns = dict(s_vals)
                                ns[sym] = out_val
                                new_assigns.append((nf, ns))
                    assignments = new_assigns
                    if not assignments:
                        break

                bkey = 'sve' if is_sve else 'neon'
                for f_asgn, s_vals in assignments:
                    fixed = fixed_base
                    rem_fields = dict(var_fields)
                    for cf, bv in f_asgn.items():
                        hi, lo, w = rem_fields.pop(cf)
                        fixed |= (bv << lo)

                    if has_brace2:
                        if 'Q' in f_asgn:
                            q_val = f_asgn['Q']
                        elif 'Q' not in rem_fields:
                            q_val = (fixed >> 30) & 1
                        else:
                            continue
                        mnem = (mnem_base + '2') if q_val == 1 else mnem_base
                    else:
                        mnem = mnem_base

                    resolved = []
                    ok_ops = True
                    for o in ops:
                        res = _a64_resolve_op(o, s_vals, rem_fields)
                        if res is None:
                            ok_ops = False
                            break
                        resolved.append(res)
                    if not ok_ops:
                        continue

                    used_fields = {r[1] for r in resolved}
                    if used_fields != set(rem_fields.keys()):
                        continue

                    # Avoid shadowing scalar-only rules already in lib/a64.fi
                    if mnem in existing_base and all(r[0] in scalar_only_classes for r in resolved):
                        continue

                    # Build Fiat pattern, tied-register asserts, and encoding expression
                    fiat_pats = []
                    tied_asserts = []
                    first_var_for_field = {}
                    field_terms = []
                    fiat_samples = []
                    gas_samples = []
                    reg_counter = 1
                    sample_idx_for_field = {}

                    for idx, (fcls, xfield, fs_fmt, gs_fmt) in enumerate(resolved):
                        vname = f'o{idx}'
                        fiat_pats.append(f'{vname}:{fcls}')
                        if xfield in first_var_for_field:
                            tied_asserts.append(f'assert {first_var_for_field[xfield]} == {vname}')
                            sidx = sample_idx_for_field[xfield]
                        else:
                            first_var_for_field[xfield] = vname
                            hi, lo, w = rem_fields[xfield]
                            if fcls in ('preg', 'pm', 'pz') and w == 3:
                                tied_asserts.append(f'assert {vname} < 8')
                            mask = (1 << w) - 1
                            term = f'({vname} & 0x{mask:X})' if lo == 0 else f'(({vname} & 0x{mask:X}) << {lo})'
                            field_terms.append(term)
                            sidx = reg_counter
                            reg_counter += 1
                            sample_idx_for_field[xfield] = sidx
                        fiat_samples.append(fs_fmt.format(i=sidx))
                        gas_samples.append(gs_fmt.format(i=sidx))

                    if zero_cmp is not None:
                        fiat_pats.append('z')
                        tied_asserts.append('assert z == 0')
                        fiat_samples.append('0')
                        gas_samples.append(zero_cmp)

                    fiat_pat = ', '.join(fiat_pats)
                    key = (mnem, fiat_pat)
                    if key in seen_rules:
                        continue
                    seen_rules.add(key)

                    expr = f'0x{fixed:08X}' + ('' if not field_terms else ' | ' + ' | '.join(field_terms))
                    rlines = [f'@from "Arm ARM A64 ({sec_id}, {enc_name})"']
                    if tied_asserts:
                        rlines.append(f'rule {mnem} {fiat_pat}')
                        for ta in tied_asserts:
                            rlines.append(f'    {ta}')
                        rlines.append(f'    emit 4, {expr}')
                        rlines.append('end')
                    else:
                        rlines.append(f'rule {mnem} {fiat_pat} => emit 4, {expr}')
                    if len(neon_arithmetic(rlines[1])) == 1:
                        rlines[1:1] = simd_encoding_property(mnem, resolved, rem_fields, zero_cmp)
                    # Later rules win (SPEC §3.2): untyped zero-compare rules go before register-typed rules
                    if zero_cmp is not None:
                        buckets[bkey][:0] = rlines
                    else:
                        buckets[bkey].extend(rlines)
                    mnem_set.add(mnem)
                    test_cases.append((f'{mnem} ' + ', '.join(fiat_samples), f'{mnem} ' + ', '.join(gas_samples), bkey))

    # Additional clean SVE predicate/count/VL & NEON ext forms (pattern=31 ALL, imm4=0 MUL 1)
    for bn, blob in sorted(xml_blobs, key=lambda x: x[0]):
        try:
            root = ET.fromstring(blob)
        except Exception:
            continue
        if root.tag != 'instructionsection' or root.attrib.get('type') == 'alias':
            continue
        sec_id = root.attrib.get('id', bn[:-4])
        vtables = _a64_parse_valuetables(root)
        for ic in root.findall('./classes/iclass'):
            rd = ic.find('regdiagram')
            if rd is None or rd.attrib.get('form') != '32':
                continue
            ic_feats = {av.attrib.get('feature', '') for av in ic.findall('./arch_variants/arch_variant')}
            if ic_feats and not (ic_feats & A64_SIMD_FEATURES):
                continue
            for enc in ic.findall('encoding'):
                enc_name = enc.attrib.get('name', '')
                at = enc.find('asmtemplate')
                if at is None:
                    continue
                tmpl = re.sub(r'\s+', ' ', ''.join(at.itertext()).strip())
                parts = tmpl.split(None, 1)
                if len(parts) < 2:
                    continue
                mnem, ops_s = parts[0].lower(), parts[1]
                fixed_base, vf = _parse_a64_bits(rd, enc)
                if fixed_base is None:
                    continue

                # 1. NEON EXT <Vd>.<T>, <Vn>.<T>, <Vm>.<T>, #<index>
                if mnem == 'ext' and ops_s == '<Vd>.<T>, <Vn>.<T>, <Vm>.<T>, #<index>' and set(vf.keys()) == {'Q', 'Rm', 'imm4', 'Rn', 'Rd'}:
                    for qv, fcls, lim in ((0, 'v8b', 8), (1, 'v16b', 16)):
                        pat = f'o0:{fcls}, o1:{fcls}, o2:{fcls}, idx'
                        if ('ext', pat) not in seen_rules:
                            seen_rules.add(('ext', pat))
                            fw = fixed_base | (qv << 30)
                            buckets['neon'].extend([
                                f'@from "Arm ARM A64 ({sec_id}, {enc_name})"',
                                f'rule ext {pat}',
                                '    assert idx >= 0',
                                f'    assert idx < {lim}',
                                f'    emit 4, 0x{fw:08X} | (o0 & 0x1F) | ((o1 & 0x1F) << 5) | ((o2 & 0x1F) << 16) | ((idx & 0xF) << 11)',
                                'end',
                            ])
                            mnem_set.add('ext')
                            test_cases.append((f'ext v1.{fcls[1:]}, v2.{fcls[1:]}, v3.{fcls[1:]}, 3', f'ext v1.{fcls[1:]}, v2.{fcls[1:]}, v3.{fcls[1:]}, #3', 'neon'))
                # 2. SVE PTRUE / PTRUES <Pd>.<T>{, <pattern>} (default pattern=31 ALL)
                elif ops_s == '<Pd>.<T>{, <pattern>}' and set(vf.keys()) == {'size', 'pattern', 'Pd'}:
                    for sv, arr in ((0, 'b'), (1, 'h'), (2, 's'), (3, 'd')):
                        pat = f'o0:p{arr}'
                        if (mnem, pat) not in seen_rules:
                            seen_rules.add((mnem, pat))
                            fw = fixed_base | (sv << vf['size'][1]) | (31 << vf['pattern'][1])
                            buckets['sve'].extend([
                                f'@from "Arm ARM A64 ({sec_id}, {enc_name})"',
                                f'rule {mnem} {pat} => emit 4, 0x{fw:08X} | (o0 & 0xF)',
                            ])
                            mnem_set.add(mnem)
                            test_cases.append((f'{mnem} p1.{arr}', f'{mnem} p1.{arr}', 'sve'))
                # 3. SVE ADDVL / ADDPL <Xd|SP>, <Xn|SP>, #<imm> (signed imm6 -32..31)
                elif ops_s == '<Xd|SP>, <Xn|SP>, #<imm>' and set(vf.keys()) == {'Rn', 'imm6', 'Rd'}:
                    pat = 'o0:reg, o1:reg, imm'
                    if (mnem, pat) not in seen_rules:
                        seen_rules.add((mnem, pat))
                        buckets['sve'].extend([
                            f'@from "Arm ARM A64 ({sec_id}, {enc_name})"',
                            f'rule {mnem} {pat}',
                            '    assert imm >= -32',
                            '    assert imm < 32',
                            f'    emit 4, 0x{fixed_base:08X} | (o0 & 0x1F) | ((o1 & 0x1F) << {vf["Rn"][1]}) | ((imm & 0x3F) << {vf["imm6"][1]})',
                            'end',
                        ])
                        mnem_set.add(mnem)
                        test_cases.append((f'{mnem} x3, x4, 3', f'{mnem} x3, x4, #3', 'sve'))
                # 4. SVE CNT{B,H,W,D} / INC{B,H,W,D} / DEC{B,H,W,D} / SQINC* / UQINC* <Xd>{, <pattern>{, MUL #<imm>}}
                elif ops_s in ('<Xd>{, <pattern>{, MUL #<imm>}}', '<Xdn>{, <pattern>{, MUL #<imm>}}') and 'pattern' in vf and 'imm4' in vf:
                    rfield = 'Rd' if 'Rd' in vf else ('Rdn' if 'Rdn' in vf else None)
                    if rfield and set(vf.keys()) == {rfield, 'pattern', 'imm4'}:
                        pat = 'o0:reg'
                        if (mnem, pat) not in seen_rules:
                            seen_rules.add((mnem, pat))
                            fw = fixed_base | (31 << vf['pattern'][1])
                            buckets['sve'].extend([
                                f'@from "Arm ARM A64 ({sec_id}, {enc_name})"',
                                f'rule {mnem} {pat} => emit 4, 0x{fw:08X} | ((o0 & 0x1F) << {vf[rfield][1]})',
                            ])
                            mnem_set.add(mnem)
                            test_cases.append((f'{mnem} x3', f'{mnem} x3', 'sve'))
                # 5. SVE Predicated Loads & Stores ({ <Zt>.<T> }, <Pg>/Z or <Pg>, [<Xn|SP>{, #<imm>...}])
                elif ops_s.startswith('{ <Zt>.') and '[<Xn|SP>' in ops_s and 'Zt' in vf and 'Pg' in vf and 'Rn' in vf:
                    m_sve_ls = re.match(r'^\{ <Zt>\.([BHSD]) \}, <Pg>(/Z)?, \[<Xn\|SP>(?:\{, #<imm>(?:, MUL VL)?\})?\]$', ops_s)
                    extra_ls = set(vf.keys()) - {'Zt', 'Pg', 'Rn'}
                    if m_sve_ls and extra_ls <= {'imm4', 'imm6'}:
                        arr_l = m_sve_ls.group(1).lower()
                        is_z = bool(m_sve_ls.group(2))
                        pcls = 'pz' if is_z else 'preg'
                        pat = f'o0:z{arr_l}, o1:{pcls}, [o2:reg]'
                        if (mnem, pat) not in seen_rules:
                            seen_rules.add((mnem, pat))
                            buckets['sve'].extend([
                                f'@from "Arm ARM A64 ({sec_id}, {enc_name})"',
                                f'rule {mnem} {pat}',
                                '    assert o1 < 8',
                                f'    emit 4, 0x{fixed_base:08X} | (o0 & 0x1F) | ((o1 & 7) << {vf["Pg"][1]}) | ((o2 & 0x1F) << {vf["Rn"][1]})',
                                'end',
                            ])
                            mnem_set.add(mnem)
                            ps = 'p1.z' if is_z else 'p1'
                            gs = 'p1/z' if is_z else 'p1'
                            test_cases.append((f'{mnem} z1.{arr_l}, {ps}, [x3]', f'{mnem} {{ z1.{arr_l} }}, {gs}, [x3]', 'sve'))
                # 6. NEON Structure Loads & Stores (LD1-4, ST1-4, LD1R-4R: { <Vt>.<T>, ... }, [<Xn|SP>])
                elif mnem in ('ld1', 'ld2', 'ld3', 'ld4', 'st1', 'st2', 'st3', 'st4', 'ld1r', 'ld2r', 'ld3r', 'ld4r') and ops_s.endswith('}, [<Xn|SP>]'):
                    m_ns = re.match(r'^\{ (<Vt>\.<T>(?:, <Vt[234]>\.<T>)*) \}, \[<Xn\|SP>\]$', ops_s)
                    if m_ns and 'Rt' in vf and 'Rn' in vf:
                        nregs = m_ns.group(1).count('<Vt')
                        vt_t = next(((cols, rows) for es, sym, cols, rows in vtables if sym == '<T>' and (es is None or enc_name in es)), None)
                        if vt_t:
                            cols, rows = vt_t
                            if set(cols) == set(vf.keys()) - {'Rt', 'Rn'}:
                                for bvals, arr in rows:
                                    arr_l = arr.lower()
                                    if arr_l not in ('8b', '16b', '4h', '8h', '2s', '4s', '1d', '2d'):
                                        continue
                                    fw = fixed_base
                                    for cf, bv in zip(cols, bvals):
                                        fw |= (bv << vf[cf][1])
                                    r_pats = [f'o{k}:v{arr_l}' for k in range(nregs)]
                                    pat = ', '.join(r_pats) + ', [b:reg]'
                                    if (mnem, pat) in seen_rules:
                                        continue
                                    seen_rules.add((mnem, pat))
                                    rlines = [f'@from "Arm ARM A64 ({sec_id}, {enc_name})"']
                                    if nregs == 1:
                                        rlines.append(f'rule {mnem} {pat} => emit 4, 0x{fw:08X} | (o0 & 0x1F) | ((b & 0x1F) << 5)')
                                    else:
                                        rlines.append(f'rule {mnem} {pat}')
                                        for k in range(1, nregs):
                                            rlines.append(f'    assert o{k} == ((o0 + {k}) & 31)')
                                        rlines.append(f'    emit 4, 0x{fw:08X} | (o0 & 0x1F) | ((b & 0x1F) << 5)')
                                        rlines.append('end')
                                    buckets['neon'].extend(rlines)
                                    mnem_set.add(mnem)
                                    rs = ', '.join(f'v{1 + k}.{arr_l}' for k in range(nregs))
                                    test_cases.append((f'{mnem} {rs}, [x3]', f'{mnem} {{ {rs} }}, [x3]', 'neon'))
                # 7. NEON Vector Immediate Shifts (<Vd>.<T>, <Vn>.<T>, #<shift>)
                elif ops_s == '<Vd>.<T>, <Vn>.<T>, #<shift>' and set(vf.keys()) == {'Q', 'immh', 'immb', 'Rn', 'Rd'}:
                    is_left = mnem in ('shl', 'sli', 'sqshl', 'uqshl', 'sqshlu')
                    is_right = mnem in ('sshr', 'ushr', 'srshr', 'urshr', 'sri', 'ssra', 'usra', 'srsra', 'ursra')
                    if is_left or is_right:
                        for qv, esize, arr_l in ((0, 8, '8b'), (1, 16, '16b'), (0, 16, '4h'), (1, 16, '8h'), (0, 32, '2s'), (1, 32, '4s'), (1, 64, '2d')):
                            if arr_l == '16b':
                                esize = 8
                            pat = f'o0:v{arr_l}, o1:v{arr_l}, sh'
                            if (mnem, pat) in seen_rules:
                                continue
                            seen_rules.add((mnem, pat))
                            fw = fixed_base | (qv << 30)
                            if is_left:
                                sh_min, sh_max = 0, esize - 1
                                imm_expr = f'(({esize} + sh) << 16)'
                            else:
                                sh_min, sh_max = 1, esize
                                imm_expr = f'(({2 * esize} - sh) << 16)'
                            buckets['neon'][:0] = [
                                f'@from "Arm ARM A64 ({sec_id}, {enc_name})"',
                                f'rule {mnem} {pat}',
                                f'    assert sh >= {sh_min}',
                                f'    assert sh <= {sh_max}',
                                f'    emit 4, 0x{fw:08X} | {imm_expr} | ((o1 & 0x1F) << 5) | (o0 & 0x1F)',
                                'end',
                            ]
                            mnem_set.add(mnem)
                            test_cases.append((f'{mnem} v1.{arr_l}, v2.{arr_l}, 3', f'{mnem} v1.{arr_l}, v2.{arr_l}, #3', 'neon'))

    out = [
        '; gen/a64-simd.fi – Auto-generated AArch64 NEON AdvSIMD & SVE/SVE2 register encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    Arm Architecture Reference Manual A64 XML (vendored in third_party/isa-specs/a64/)',
        '; Generator: python3 tools/gen_isa_rules.py a64',
        '; Layer:     opt-in NEON AdvSIMD & SVE/SVE2 rules; include after `lib/a64.fi`.',
        '; Registers: adds scalar `b0`..`b31` (`breg`), `h0`..`h31` (`hreg`), `q0`..`q31` (`qreg`),',
        ';            NEON `v0.8b`..`v31.1q`, SVE `z0.b`..`z31.q`, `p0`..`p15` (`preg`),',
        ';            and governing predicates `p0.m`..`p7.m` (`pm`) / `p0.z`..`p7.z` (`pz`).',
        '',
        '; ---- Scalar FP16/Byte/Quad registers ----',
        '',
    ]
    for pfx, cls in (('b', 'breg'), ('h', 'hreg'), ('q', 'qreg')):
        for i in range(32):
            out.append(f'let {pfx}{i:<2d} : {cls} = {i}')
    out.extend(['', '; ---- NEON vector registers (arrangement-typed) ----', ''])
    for arr in ('8b', '4h', '2s', '16b', '8h', '4s', '2d'):
        out.append(f'slice v{arr} = freg[0:64] write zext')
    for arr in ('8b', '16b', '4h', '8h', '2s', '4s', '1d', '2d', '1q'):
        for i in range(32):
            out.append(f'let v{i}.{arr} : v{arr} = {i}')
    out.extend(['', '; ---- SVE scalable vector & predicate registers ----', ''])
    for arr in ('b', 'h', 's', 'd', 'q'):
        for i in range(32):
            out.append(f'let z{i}.{arr} : z{arr} = {i}')
    for i in range(16):
        out.append(f'let p{i:<2d} : preg = {i}')
    for arr in ('b', 'h', 's', 'd'):
        for i in range(16):
            out.append(f'let p{i}.{arr} : p{arr} = {i}')
    for i in range(16):
        out.append(f'let p{i}.m : pm = {i}')
    for i in range(16):
        out.append(f'let p{i}.z : pz = {i}')
    out.append('')

    for key, title in (
        ('neon', 'AArch64 Advanced SIMD (NEON) & FP16'),
        ('sve', 'AArch64 Scalable Vector Extension (SVE / SVE2)'),
    ):
        if buckets[key]:
            out.append(f'; ---- {title} ----')
            out.append('')
            for line in buckets[key]:
                expanded = neon_arithmetic(line)
                if line.startswith('rule ') and len(expanded) == 1 and out[-1].startswith('@from'):
                    out.extend(extra_simd_property(line))
                out.extend(expanded)
            out.append('')

    return gen_runtime_properties.attach('\n'.join(out) + '\n', 'a64'), len(mnem_set), len(seen_rules), test_cases


# ============================================================================
# 3. x86-64 generator (from Intel XED datafiles)
# ============================================================================

XED_BASE_URL = 'https://raw.githubusercontent.com/intelxed/xed/main/datafiles'

XED_SOURCES = [
    ('bmi', 'hswbmi/hsw-bmi-vex-isa.xed.txt', 'Intel SDM Vol 2A–2C (BMI1/BMI2)'),
    ('avx', 'avx/avx-isa.txt', 'Intel SDM Vol 2A–2C (AVX)'),
    ('avx2', 'hswavx/hsw-int256-isa.txt', 'Intel SDM Vol 2A–2C (AVX2)'),
    ('vshift', 'hswavx/hsw-vshift-isa.txt', 'Intel SDM Vol 2A–2C (AVX2 Variable Shifts)'),
    ('fma', 'hswavx/avx-fma-isa.xed.txt', 'Intel SDM Vol 2A–2C (FMA3)'),
]

# Map XED operand token -> (fiat_class, slot, sample_reg)
XED_REG_MAP = {
    'VGPR32_R()': ('reg32', 'R', 'eax'),
    'VGPR32_N()': ('reg32', 'N', 'ecx'),
    'VGPR32_B()': ('reg32', 'B', 'edx'),
    'VGPR64_R()': ('reg', 'R', 'rax'),
    'VGPR64_N()': ('reg', 'N', 'rcx'),
    'VGPR64_B()': ('reg', 'B', 'rdx'),
    'GPR32_R()': ('reg32', 'R', 'eax'),
    'GPR32_B()': ('reg32', 'B', 'edx'),
    'GPR64_R()': ('reg', 'R', 'rax'),
    'GPR64_B()': ('reg', 'B', 'rdx'),
    'XMM_R()': ('xmm', 'R', 'xmm1'),
    'XMM_N()': ('xmm', 'N', 'xmm2'),
    'XMM_B()': ('xmm', 'B', 'xmm3'),
    'XMM_SE()': ('xmm', 'I4', 'xmm4'),
    'YMM_R()': ('ymm', 'R', 'ymm1'),
    'YMM_N()': ('ymm', 'N', 'ymm2'),
    'YMM_B()': ('ymm', 'B', 'ymm3'),
    'YMM_SE()': ('ymm', 'I4', 'ymm4'),
}

# XED internal 64-bit ICLASS suffixes that are not standalone Intel mnemonics
XED_SKIP_MNEMS = {
    'vpcmpestri64', 'vpcmpestrm64', 'vpcmpistri64', 'vpcmpistrm64',
}


def _parse_xed_vex_pattern(pat):
    """Parse an Intel XED VEX reg-reg PATTERN line.
    Returns dict(map, w, l, pp, op, fixed_reg, has_imm8, has_se_imm8) or None if unsupported.
    """
    toks = pat.split()
    if 'VV1' not in toks or 'MOD=3' not in toks or 'not64' in toks:
        return None
    if 'UIMM16()' in toks or 'SIMM8()' in toks or 'SIMM32()' in toks or 'MEM0' in toks:
        return None
    # Skip EVEX, VSIB, or masked forms
    if any(t.startswith(('EVV', 'ZEROING', 'MASK')) for t in toks):
        return None

    # Map
    if 'V0F' in toks:
        m = 1
    elif 'V0F38' in toks:
        m = 2
    elif 'V0F3A' in toks:
        m = 3
    else:
        return None

    # Mandatory prefix pp
    if 'VNP' in toks:
        pp = 0
    elif 'V66' in toks:
        pp = 1
    elif 'VF3' in toks:
        pp = 2
    elif 'VF2' in toks:
        pp = 3
    else:
        return None

    # Vector length L (omitted in XED for scalar VEX.LIG instructions -> L=0)
    if 'VL256' in toks:
        l = 1
    elif 'VL512' not in toks:
        l = 0
    else:
        return None

    # REX.W / VEX.W
    w = 1 if any(t in toks for t in ('W1', 'REXW_PREFIX', 'rexw_prefix', 'VEX_W1')) else 0

    # Opcode byte (first 0xNN token)
    op = None
    for t in toks:
        if re.match(r'^0x[0-9A-Fa-f]{2}$', t):
            op = int(t, 16)
            break
    if op is None:
        return None

    # ModRM.reg: either variable REG[rrr] or fixed REG[0bNNN]
    fixed_reg = None
    for t in toks:
        fm = re.match(r'^REG\[0b([01]{3})\]$', t)
        if fm:
            fixed_reg = int(fm.group(1), 2)
            break
    if fixed_reg is None and 'REG[rrr]' not in toks:
        return None
    if 'RM[nnn]' not in toks:
        return None

    has_imm8 = 'UIMM8()' in toks
    has_se_imm8 = 'SE_IMM8()' in toks

    return {
        'm': m, 'w': w, 'l': l, 'pp': pp, 'op': op,
        'fixed_reg': fixed_reg, 'has_imm8': has_imm8, 'has_se_imm8': has_se_imm8,
    }


# ---------------------------------------------------------------- x86-64 meanings (SPEC 15, issue #108)
# Scalar integer, flag and MXCSR rules of gen/x64-ext.fi. VEX/AVX vector rules are SIMD and have none
# (as gen/a64-simd.fi). No meaning: privileged and system instructions; cpuid, rdtsc, rdpmc (they report the
# machine); pushfq, popfq (RFLAGS bits that are not modelled: IF, TF, AC, ID); DF and the string instructions;
# pdep, pext (no builtin); int3, hlt.

_X64_CC = {'o': 'of', 'no': '!of', 'b': 'cf', 'nb': '!cf', 'z': 'zf', 'nz': '!zf', 'be': 'cf | zf',
           'nbe': '!(cf | zf)', 's': 'sf', 'ns': '!sf', 'p': 'pf', 'np': '!pf', 'l': 'sf != of',
           'nl': 'sf == of', 'le': 'zf | (sf != of)', 'nle': '!zf & (sf == of)'}
_X64_W = {'reg': 64, 'reg32': 32, 'reg16': 16, 'reg8': 8}


def _x64_ops(pat):
    """[(name, class, is_memory)] of a generated pattern, and its width (the first register operand)."""
    ops = [(n, c, f'[{n}:' in pat) for n, c in re.findall(r'(\w+):(\w+)', pat)]
    return ops


def _x64_width(pat):
    ops = _x64_ops(pat)
    regs = [c for _, c, m in ops if not m and c in _X64_W]
    return _X64_W[regs[0]] if regs else 64


def _x64_szp(w, r):
    return f'sf = lshr({r}, {w - 1}) & 1\nzf = {r} == 0\npf = (cpop({r} & 255) & 1) == 0'


def _x64_means():
    T = {}

    def mask(w):
        return f'{(1 << w) - 1:#x}'

    def src(pat, name):
        """Read operand `name`: a register, or 8 bytes at a memory operand."""
        for n, c, m in _x64_ops(pat):
            if n == name:
                return f'load({_x64_width(pat) // 8}, {n})' if m else n
        raise KeyError(name)

    def dst(pat, name, v):
        for n, c, m in _x64_ops(pat):
            if n == name:
                return f'store({_x64_width(pat) // 8}, {n}, {v})' if m else f'{n} = {v}'
        raise KeyError(name)

    def adc(sub):
        def f(pat, _):
            w = _x64_width(pat)
            if sub:
                r = f'r = (a - b - c) & {mask(w)}\ncf = ult(a, b) | (c & (a == b))\nof = lshr((a ^ b) & (a ^ r), {w - 1}) & 1'
            else:
                r = f'r = (a + b + c) & {mask(w)}\ncf = ult(r, a) | (c & (r == a))\nof = lshr((a ^ r) & (b ^ r), {w - 1}) & 1'
            return f'a = o0\nb = o1\nc = cf\n{r}\naf = lshr(a ^ b ^ r, 4) & 1\n{_x64_szp(w, "r")}\no0 = r'
        return f
    T['adc'], T['sbb'] = adc(False), adc(True)

    def incdec(op):
        def f(pat, _):
            w = _x64_width(pat)
            sign = f'{1 << (w - 1):#x}'
            of = f'r == {sign}' if op == '+' else f'a == {sign}'
            return f'a = o0\nr = (a {op} 1) & {mask(w)}\nof = {of}\naf = lshr(a ^ 1 ^ r, 4) & 1\n{_x64_szp(w, "r")}\no0 = r'
        return f
    T['inc'], T['dec'] = incdec('+'), incdec('-')

    undef = '\n'.join(f'{x} = undefined' for x in ('sf', 'zf', 'af', 'pf'))

    def mul(pat, _):
        if _x64_width(pat) == 64:
            return f'b = o0\na = rax\nlo = a * b\nhi = mulhu(a, b)\ncf = hi != 0\nof = hi != 0\n{undef}\nrax = lo\nrdx = hi'
        return (f'p = (rax & 0xffffffff) * o0\nhi = lshr(p, 32)\ncf = hi != 0\nof = hi != 0\n{undef}\n'
                f'rax = p & 0xffffffff\nrdx = hi')
    T['mul'] = mul

    def idiv(pat, _):
        flags = '\n'.join(f'{x} = undefined' for x in ('cf', 'of', 'sf', 'zf', 'af', 'pf'))
        if _x64_width(pat) == 64:
            return ('d = o0\nif d == 0\n    trap "divide"\nend\nq = sdiv128(rdx, rax, d)\nm = srem128(rdx, rax, d)\n'
                    'p = q * d\nlo = p + m\nhi = mulh(q, d) + (m >> 63) + ult(lo, p)\n'
                    'if (lo != rax) | (hi != rdx)\n    trap "divide"\nend\n'
                    f'{flags}\nrax = q\nrdx = m')
        return ('d = sext(32, o0)\nif d == 0\n    trap "divide"\nend\n'
                'n = (sext(32, rdx) << 32) | (rax & 0xffffffff)\nq = n / d\nm = n % d\n'
                'if q != sext(32, q)\n    trap "divide"\nend\n'
                f'{flags}\nrax = q & 0xffffffff\nrdx = m & 0xffffffff')
    T['idiv'] = idiv

    for cc, c in _X64_CC.items():
        def cmov(pat, _, c=c):
            if _x64_width(pat) == 32:
                return f'if {c}\n    v = o1\nelse\n    v = o0\nend\no0 = v'
            return f'v = {src(pat, "o1")}\nif {c}\n    o0 = v\nend'
        T['cmov' + cc] = cmov
        T['set' + cc] = f'o0 = {c}'

    def shxd(left):
        def f(pat, _):
            w = _x64_width(pat)
            n = f'imm & {w - 1}' if 'imm' in pat else f'rcx & {w - 1}'
            if left:
                r = f'r = ((a << n) | lshr(b, {w} - n)) & {mask(w)}\ncf = lshr(a, {w} - n) & 1'
            else:
                r = f'r = (lshr(a, n) | (b << ({w} - n))) & {mask(w)}\ncf = lshr(a, n - 1) & 1'
            body = [f'n = {n}', f'a = {src(pat, "o0")}', 'b = o1', 'if n != 0', *('    ' + x for x in r.split('\n')),
                    '    if n == 1', f'        of = lshr(r ^ a, {w - 1}) & 1', '    else', '        of = undefined',
                    '    end', '    af = undefined', *('    ' + x for x in _x64_szp(w, 'r').split('\n')),
                    '    ' + dst(pat, 'o0', 'r')]
            if w == 32:
                body += ['else', '    o0 = a']
            return '\n'.join(body + ['end'])
        return f
    T['shld'], T['shrd'] = shxd(True), shxd(False)

    def rc(left):
        def f(pat, _):
            w = _x64_width(pat)
            n = f'imm & {w - 1}' if 'imm' in pat else '1'
            if left:
                r = [f'r = ((a << n) | (c << (n - 1)) | lshr(a, {w + 1} - n)) & {mask(w)}', f'k = lshr(a, {w} - n) & 1',
                     'if n == 1', f'    of = (lshr(r, {w - 1}) & 1) ^ k', 'else', '    of = undefined', 'end']
            else:
                r = [f'r = (lshr(a, n) | (c << ({w} - n)) | (a << ({w + 1} - n))) & {mask(w)}', 'k = lshr(a, n - 1) & 1',
                     'if n == 1', f'    of = (lshr(a, {w - 1}) & 1) ^ c', 'else', '    of = undefined', 'end']
            body = [f'n = {n}', 'a = o0', 'c = cf', 'if n != 0', *('    ' + x for x in r), '    cf = k', '    o0 = r']
            if w == 32:
                body += ['else', '    o0 = a']
            return '\n'.join(body + ['end'])
        return f
    T['rcl'], T['rcr'] = rc(True), rc(False)

    def bswap(pat, _):
        n = _x64_width(pat) // 8
        return 'a = o0\no0 = ' + ' | '.join(f'((lshr(a, {8 * k}) & 255) << {8 * (n - 1 - k)})' for k in range(n))
    T['bswap'] = bswap

    def bmi(expr, flags):
        def f(pat, _):
            w = _x64_width(pat)
            return f'a = o1\nb = o2\nr = ({expr}) & {mask(w)}\n{flags(w)}\no0 = r'
        return f
    sz = lambda w: f'sf = lshr(r, {w - 1}) & 1\nzf = r == 0'
    T['andn'] = bmi('~a & b', lambda w: f'{sz(w)}\ncf = 0\nof = 0\naf = undefined\npf = undefined')
    T['bextr'] = bmi('lshr(a, b & 255) & ((1 << (lshr(b, 8) & 255)) - 1)',
                     lambda w: 'zf = r == 0\ncf = 0\nof = 0\naf = undefined\nsf = undefined\npf = undefined')
    T['bzhi'] = bmi('a & ((1 << (b & 255)) - 1)',
                    lambda w: f'{sz(w)}\ncf = !ult(b & 255, {w})\nof = 0\naf = undefined\npf = undefined')

    def bls(expr, cf, zf=None):
        def f(pat, _):
            w = _x64_width(pat)
            z = zf if zf is not None else 'r == 0'
            return (f'a = o1\nr = ({expr}) & {mask(w)}\nsf = lshr(r, {w - 1}) & 1\nzf = {z}\ncf = {cf}\nof = 0\n'
                    'af = undefined\npf = undefined\no0 = r')
        return f
    T['blsi'] = bls('-a & a', 'a != 0')
    T['blsmsk'] = bls('(a - 1) ^ a', 'a == 0', '0')
    T['blsr'] = bls('(a - 1) & a', 'a == 0')

    def shiftx(kind):
        def f(pat, _):
            w = _x64_width(pat)
            n = f'o2 & {w - 1}'
            if kind == 'sar':
                v = f'(o1 >> n)' if w == 64 else f'(sext(32, o1) >> n) & {mask(w)}'
            elif kind == 'shl':
                v = f'(o1 << n) & {mask(w)}'
            else:
                v = 'lshr(o1, n)'
            return f'n = {n}\no0 = {v}'
        return f
    T['sarx'], T['shlx'], T['shrx'] = shiftx('sar'), shiftx('shl'), shiftx('shr')
    T['rorx'] = lambda pat, _: (f'n = imm & {_x64_width(pat) - 1}\na = o1\n'
                                f'o0 = (lshr(a, n) | (a << ({_x64_width(pat)} - n))) & {mask(_x64_width(pat))}')

    def mulx(pat, _):
        if _x64_width(pat) == 64:
            return 'a = rdx\nb = o2\nlo = a * b\nhi = mulhu(a, b)\no1 = lo\no0 = hi'
        return 'p = (rdx & 0xffffffff) * o2\no1 = p & 0xffffffff\no0 = lshr(p, 32)'
    T['mulx'] = mulx

    def cnt(f32, f64):
        def f(pat, _):
            w = _x64_width(pat)
            r = f64 if w == 64 else f32
            return (f'a = {src(pat, "o1")}\nr = {r}\ncf = a == 0\nzf = r == 0\n'
                    'of = undefined\nsf = undefined\naf = undefined\npf = undefined\no0 = r')
        return f
    T['tzcnt'] = cnt('ctz(a | 0x100000000)', 'ctz(a)')
    T['lzcnt'] = cnt('clz(a) - 32', 'clz(a)')

    def crc(pat, _):
        caps = dict((n, c) for n, c, _ in _x64_ops(pat))
        nbytes = {'reg8': 1, 'reg32': 4, 'reg': 8}[caps['o1']]
        return f'o0 = crc32(0x82F63B78, o0 & 0xffffffff, o1, {nbytes})'
    T['crc32'] = crc

    def xadd(pat, _):
        w = _x64_width(pat)
        add = (f'r = (a + b) & {mask(w)}\ncf = ult(r, a)\nof = lshr((a ^ r) & (b ^ r), {w - 1}) & 1\n'
               f'af = lshr(a ^ b ^ r, 4) & 1\n{_x64_szp(w, "r")}')
        return f'a = {src(pat, "o0")}\nb = o1\n{add}\no1 = a\n{dst(pat, "o0", "r")}'
    T['xadd'] = xadd

    def cmpxchg(pat, _):
        w = _x64_width(pat)
        mem = any(m for _, _, m in _x64_ops(pat))
        sub = (f'r = (a - d) & {mask(w)}\ncf = ult(a, d)\nof = lshr((a ^ d) & (a ^ r), {w - 1}) & 1\n'
               f'af = lshr(a ^ d ^ r, 4) & 1\n{_x64_szp(w, "r")}')
        if mem:
            same, other = 'store(8, o0, o1)', 'store(8, o0, d)\n    rax = d'
        else:   # a register destination is not written (nor zero-extended) when the compare fails
            same, other = 'o0 = o1', 'rax = d'
        a = 'rax' if w == 64 else 'rax & 0xffffffff'
        return f'a = {a}\nd = {src(pat, "o0")}\n{sub}\nif a == d\n    {same}\nelse\n    {other}\nend'
    T['cmpxchg'] = cmpxchg

    T['movsxd'] = 'o0 = sext(32, o1)'
    T['movnti'] = lambda pat, _: f'store({4 if "reg32" in pat else 8}, o0, o1)'
    T['cbw'] = 'rax = (rax & ~0xffff) | (sext(8, rax) & 0xffff)'
    T['cwde'] = 'rax = sext(16, rax) & 0xffffffff'
    T['cdqe'] = 'rax = sext(32, rax)'
    T['cwd'] = 'rdx = (rdx & ~0xffff) | (lshr(sext(16, rax), 16) & 0xffff)'
    T['clc'], T['stc'], T['cmc'] = 'cf = 0', 'cf = 1', 'cf = !cf'
    T['lahf'] = 'v = (sf << 7) | (zf << 6) | (af << 4) | (pf << 2) | 2 | cf\nrax = (rax & ~0xff00) | (v << 8)'
    T['sahf'] = ('v = lshr(rax, 8)\nsf = lshr(v, 7) & 1\nzf = lshr(v, 6) & 1\naf = lshr(v, 4) & 1\n'
                 'pf = lshr(v, 2) & 1\ncf = v & 1')
    T['leave'] = 'b = rbp\nv = load(8, b)\nrsp = b + 8\nrbp = v'
    T['ldmxcsr'] = 'v = load(4, o0)\nif lshr(v, 16) != 0\n    trap "gp"\nend\nmxcsr = v'
    T['stmxcsr'] = 'store(4, o0, mxcsr)'

    def xmmmem(pat, _):
        ops = _x64_ops(pat)
        load = ops[0][1] == 'xmm'
        x, m = (ops[0][0], ops[1][0]) if load else (ops[1][0], ops[0][0])
        return x, m, load
    for h in ('movlps', 'movlpd'):
        T[h] = lambda pat, _: (lambda x, m, ld: f'{x} = load(8, {m})' if ld else f'store(8, {m}, {x})')(*xmmmem(pat, _))
    for h in ('movhps', 'movhpd'):
        T[h] = lambda pat, _: (lambda x, m, ld: f'xmmh[idx({x})] = load(8, {m})' if ld
                               else f'store(8, {m}, xmmh[idx({x})])')(*xmmmem(pat, _))

    def full(aligned):
        def f(pat, _):
            x, m, ld = xmmmem(pat, _)
            body = f'{x} = load(8, {m})\nxmmh[idx({x})] = load(8, {m} + 8)' if ld else \
                f'store(8, {m}, {x})\nstore(8, {m} + 8, xmmh[idx({x})])'
            return (f'if ({m} & 15) != 0\n    trap "gp"\nend\n' if aligned else '') + body
        return f
    for h in ('movntps', 'movntpd', 'movntdq', 'movntdqa'):
        T[h] = full(True)
    T['lddqu'] = full(False)
    return T


def x64_oracles(text):
    """Keep existing execution properties, check the other public encoders against LLVM."""
    out = []
    attached = False
    for line in text.split('\n'):
        if line.startswith('@property '):
            attached = True
        if line.startswith('rule '):
            head = line[5:].split('=>')[0].strip()
            op, _, args = head.partition(' ')
            if not attached and not op.startswith('x.'):
                names, types, guards, operands = [], [], [], []
                for i, arg in enumerate(args.split(', ') if args else []):
                    name = f'n{i}'
                    names.append(name + ':u8')
                    cls = arg.strip('[]').split(':')[-1]
                    types.append(('mem_' if arg.startswith('[') else '') + cls)
                    slot = '{' + name + '}'
                    if cls != 'imm':
                        limit = {'xmm': 16, 'ymm': 16, 'zmm': 32, 'kreg': 8, 'reg': 16, 'reg32': 16}[cls]
                        guards.append(f'@assume {name} < {limit}')
                        if cls in ('reg', 'reg32'):
                            slot = '{' + name + ':' + cls + '}'
                        else:
                            slot = ('k' if cls == 'kreg' else cls) + slot
                    operands.append('[' + slot + ']' if arg.startswith('[') else slot)
                key = '_'.join([op.replace('.', '_'), *types])
                stmt = (op + ' ' + ', '.join(operands)).rstrip()
                out.append(f'@property llvm_{key} bytes')
                if names:
                    out.append('@given ' + ', '.join(names))
                out.extend([*guards, '@when ' + stmt, '@oracle llvm-x64 ' + stmt,
                            '@ensure size == reference_size', '@ensure little == reference'])
            attached = False
        out.append(line)
    return '\n'.join(out)


@checked_immediates('x')
def generate_x64(cache_dir, online=False):
    existing = existing_handwritten_heads(os.path.join(LIB_DIR, 'x64.fi'))
    # Map (mnem, fiat_pat) -> entry dict; prefer shorter 2-byte VEX (m==1, w==0) when XED has multiple encodings
    entries = {}
    order = []

    for grp, rel_url, manual_base in XED_SOURCES:
        fn = os.path.basename(rel_url)
        txt = read_spec(
            f'x64/datafiles/{rel_url}',
            f'{XED_BASE_URL}/{rel_url}',
            os.path.join(cache_dir, 'x64', fn) if cache_dir else None,
            online=online,
        ).decode('utf-8', errors='replace')

        for blk in txt.split('\n{\n')[1:]:
            body = blk.split('\n}', 1)[0]
            ic_m = re.search(r'^ICLASS\s*:\s*(\S+)', body, re.M)
            ex_m = re.search(r'^EXTENSION\s*:\s*(\S+)', body, re.M)
            if not ic_m or not ex_m:
                continue
            mnem = ic_m.group(1).lower()
            ext = ex_m.group(1)
            if mnem in existing or mnem in XED_SKIP_MNEMS or mnem.startswith(('xed_', 'invalid')):
                continue
            if not re.match(r'^[a-z][a-z0-9_]*$', mnem):
                continue

            cur_pat = None
            for raw_line in body.splitlines():
                s = raw_line.strip()
                if s.startswith('PATTERN'):
                    cur_pat = s.split(':', 1)[1].split('#', 1)[0].strip()
                elif s.startswith('OPERANDS') and cur_pat:
                    ops_str = s.split(':', 1)[1].split('#', 1)[0].strip()
                    pinfo = _parse_xed_vex_pattern(cur_pat)
                    cur_pat = None
                    if not pinfo:
                        continue

                    # Parse explicit operands
                    ok = True
                    fiat_ops = []   # (var_name, fiat_cls, slot, sample)
                    slot_var = {}
                    has_imm_op = False
                    for idx, tok in enumerate(ops_str.split()):
                        if ':SUPP' in tok or ':IMPL' in tok or tok.startswith('EMX_'):
                            continue
                        head = tok.split(':', 1)[0]
                        if head == 'IMM0':
                            if not pinfo['has_imm8']:
                                ok = False
                                break
                            has_imm_op = True
                            continue
                        if '=' not in head:
                            ok = False
                            break
                        _, rhs = head.split('=', 1)
                        if rhs not in XED_REG_MAP:
                            ok = False
                            break
                        fcls, slot, sample = XED_REG_MAP[rhs]
                        if slot in slot_var:
                            ok = False
                            break
                        vname = f'o{idx}'
                        slot_var[slot] = vname
                        fiat_ops.append((vname, fcls, slot, sample))

                    if not ok or not fiat_ops:
                        continue
                    if pinfo['has_imm8'] != has_imm_op:
                        continue
                    if pinfo['has_se_imm8'] != ('I4' in slot_var):
                        continue
                    if pinfo['fixed_reg'] is not None:
                        if 'R' in slot_var:
                            continue
                        r_expr = str(pinfo['fixed_reg'])
                    else:
                        if 'R' not in slot_var:
                            continue
                        r_expr = slot_var['R']
                    if 'B' not in slot_var:
                        continue
                    b_expr = slot_var['B']
                    v_expr = slot_var.get('N', '0')
                    i4_expr = slot_var.get('I4')

                    pat_parts = [f'{vn}:{fc}' for vn, fc, _, _ in fiat_ops]
                    if has_imm_op:
                        pat_parts.append('imm')
                    fiat_pat = ', '.join(pat_parts)
                    key = (mnem, fiat_pat)
                    score = (0 if (pinfo['m'] == 1 and pinfo['w'] == 0) else 1, pinfo['m'])
                    if key in entries:
                        if score >= entries[key]['score']:
                            continue
                    else:
                        order.append(key)

                    # Build sample test statement with distinct registers
                    sample_regs = []
                    used_by_cls = {}
                    reg_pools = {
                        'reg32': ['eax', 'ecx', 'edx', 'r9d'],
                        'reg': ['rax', 'rcx', 'rdx', 'r9'],
                        'xmm': ['xmm1', 'xmm2', 'xmm3', 'xmm10'],
                        'ymm': ['ymm1', 'ymm2', 'ymm3', 'ymm10'],
                    }
                    for _, fc, _, _ in fiat_ops:
                        k = used_by_cls.get(fc, 0)
                        used_by_cls[fc] = k + 1
                        sample_regs.append(reg_pools[fc][k])
                    if has_imm_op:
                        sample_regs.append('3')
                    stmt = f'{mnem} ' + ', '.join(sample_regs)

                    entries[key] = {
                        'grp': grp,
                        'manual_base': manual_base,
                        'mnem': mnem,
                        'ext': ext,
                        'fiat_pat': fiat_pat,
                        'has_imm_op': has_imm_op,
                        'i4_expr': i4_expr,
                        'pinfo': pinfo,
                        'r_expr': r_expr,
                        'v_expr': v_expr,
                        'b_expr': b_expr,
                        'stmt': stmt,
                        'score': score,
                    }

    # Emit immediate-taking rules BEFORE register-only rules under the same mnemonic
    # because later rules win in Fiat (SPEC §3.2) and registers are also expressions.
    order_sorted = sorted(order, key=lambda k: (0 if entries[k]['has_imm_op'] else 1))
    sections_map = {}
    mnem_set = set()
    test_cases = []
    for key in order_sorted:
        e = entries[key]
        mnem = e['mnem']
        pinfo = e['pinfo']
        from_str = f'{e["manual_base"]} ({mnem.upper()}, Intel XED {e["ext"]})'
        sec_lines = sections_map.setdefault((e['grp'], e['manual_base']), [])
        sec_lines.append(f'@from "{from_str}"')
        if e['has_imm_op']:
            sec_lines.append(
                f'rule {mnem} {e["fiat_pat"]} => x.vex.i8 {pinfo["m"]}, {pinfo["w"]}, {pinfo["l"]}, '
                f'{pinfo["pp"]}, 0x{pinfo["op"]:02X}, {e["r_expr"]}, {e["v_expr"]}, {e["b_expr"]}, imm'
            )
        elif e['i4_expr'] is not None:
            sec_lines.append(
                f'rule {mnem} {e["fiat_pat"]} => x.vex.i8 {pinfo["m"]}, {pinfo["w"]}, {pinfo["l"]}, '
                f'{pinfo["pp"]}, 0x{pinfo["op"]:02X}, {e["r_expr"]}, {e["v_expr"]}, {e["b_expr"]}, ({e["i4_expr"]} << 4)'
            )
        else:
            sec_lines.append(
                f'rule {mnem} {e["fiat_pat"]} => x.vex {pinfo["m"]}, {pinfo["w"]}, {pinfo["l"]}, '
                f'{pinfo["pp"]}, 0x{pinfo["op"]:02X}, {e["r_expr"]}, {e["v_expr"]}, {e["b_expr"]}'
            )
        mnem_set.add(mnem)
        test_cases.append((e['stmt'], e['stmt'], e['grp']))

    sections = [(grp, title, lines) for (grp, title), lines in sections_map.items()]
    seen_rules = entries

    out = [
        '; gen/x64-ext.fi – Auto-generated x86-64 VEX extension encodings (BMI1/2, AVX, AVX2, FMA3).',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/intelxed/xed (Apache-2.0, datafiles/)',
        '; Generator: python3 tools/gen_isa_rules.py x64',
        '; Layer:     native ISA extension rules (VEX 2/3-byte reg-reg forms), included by `lib/x64.fi`.',
        '; Registers: adds `ymm0`..`ymm15` (class `ymm`, encoding 0..15) alongside `reg`/`reg32`/`xmm`.',
        '; Note:      never shadows hand-written rules in `lib/x64.fi` (byte identity preserved).',
        '; Meanings:  attached from `_x64_means` in the generator (SPEC 15) to the scalar integer, flag and MXCSR',
        ';            rules, checked by `tools/mcheck.py`. VEX/AVX rules are SIMD and have none; neither have',
        ';            system instructions, cpuid/rdtsc/rdpmc, pushfq/popfq, DF and string instructions, pdep/pext.',
        '',
        '; ---- 256-bit YMM registers (class `ymm`, encoding 0..15) ----',
        '',
    ]
    for i in range(16):
        out.append(f'let ymm{i:<2d} : ymm = {i}')
    out.extend([
        '',
        '; ---- Internal VEX encoding helpers ----',
        '',
        '@says "VEX prefix (2-byte C5 when map=0F, W=0, rm<8; else 3-byte C4) + opcode + ModRM(mod=11)"',
        '@from "Intel SDM vol 2A, §2.3.5 The VEX Prefix"',
        'rule x.vex m, w, l, pp, op, r, v, b',
        '    if (m == 1) & (w == 0) & (b < 8)',
        '        emit 1, 0xC5, (((~(r >> 3)) & 1) << 7) | (((~v) & 15) << 3) | (l << 2) | pp, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    else',
        '        emit 1, 0xC4, (((~(r >> 3)) & 1) << 7) | 0x40 | (((~(b >> 3)) & 1) << 5) | m, (w << 7) | (((~v) & 15) << 3) | (l << 2) | pp, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        'end',
        '',
        '@says "VEX prefix + opcode + ModRM(mod=11) + imm8"',
        '@from "Intel SDM vol 2A, §2.3.5 The VEX Prefix"',
        'rule x.vex.i8 m, w, l, pp, op, r, v, b, imm',
        '    assert imm >= 0',
        '    assert imm < 256',
        '    x.vex m, w, l, pp, op, r, v, b',
        '    emit 1, imm & 0xFF',
        'end',
        '',
        '@says "Legacy prefix (none/66/F3/F2) + optional REX + map (none/0F/0F38) + op + ModRM(mod=11)"',
        '@from "Intel SDM vol 2A, §2.1 Instruction Format (Legacy Prefixes, REX, ModRM)"',
        'rule x.leg m, w, pp, op, r, b',
        '    if pp == 1',
        '        emit 1, 0x66',
        '    end',
        '    if pp == 2',
        '        emit 1, 0xF3',
        '    end',
        '    if pp == 3',
        '        emit 1, 0xF2',
        '    end',
        '    if (w != 0) | (r >= 8) | (b >= 8)',
        '        emit 1, 0x40 | (w << 3) | ((r >> 3) << 2) | (b >> 3)',
        '    end',
        '    if m == 0',
        '        emit 1, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        '    if m == 1',
        '        emit 1, 0x0F, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        '    if m == 2',
        '        emit 1, 0x0F, 0x38, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        'end',
        '',
        '@says "x.leg with an 8-bit r/m register: encodings 4..7 are spl, bpl, sil, dil only with a REX prefix (0x40)"',
        '@from "Intel SDM vol 2A, §2.2.1.2 More on REX Prefix Fields (Table 3-1, byte registers)"',
        'rule x.leg8 m, w, pp, op, r, b',
        '    if pp == 1',
        '        emit 1, 0x66',
        '    end',
        '    if pp == 2',
        '        emit 1, 0xF3',
        '    end',
        '    if pp == 3',
        '        emit 1, 0xF2',
        '    end',
        '    if (w != 0) | (r >= 8) | (b >= 4)',
        '        emit 1, 0x40 | (w << 3) | ((r >> 3) << 2) | (b >> 3)',
        '    end',
        '    if m == 0',
        '        emit 1, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        '    if m == 1',
        '        emit 1, 0x0F, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        '    if m == 2',
        '        emit 1, 0x0F, 0x38, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        'end',
        '',
        '@says "Legacy instruction + imm8"',
        '@from "Intel SDM vol 2A, §2.1 Instruction Format"',
        'rule x.leg.i8 m, w, pp, op, r, b, imm',
        '    assert imm >= 0',
        '    assert imm < 256',
        '    x.leg m, w, pp, op, r, b',
        '    emit 1, imm & 0xFF',
        'end',
        '',
        '@says "Legacy prefix + optional REX + map (0/0F/0F38) + op + ModRM([b:reg])"',
        '@from "Intel SDM vol 2A, §2.1.5 Addressing-Mode Encoding of ModR/M and SIB Bytes"',
        'rule x.leg.mem m, w, pp, op, r, b',
        '    if pp == 1',
        '        emit 1, 0x66',
        '    end',
        '    if pp == 2',
        '        emit 1, 0xF3',
        '    end',
        '    if pp == 3',
        '        emit 1, 0xF2',
        '    end',
        '    if (w != 0) | (r >= 8) | (b >= 8)',
        '        emit 1, 0x40 | (w << 3) | ((r >> 3) << 2) | (b >> 3)',
        '    end',
        '    if m == 0',
        '        emit 1, op',
        '    end',
        '    if m == 1',
        '        emit 1, 0x0F, op',
        '    end',
        '    if m == 2',
        '        emit 1, 0x0F, 0x38, op',
        '    end',
        '    if (b & 7) == 4',
        '        emit 1, ((r & 7) << 3) | 4, 0x24',
        '    else',
        '        if (b & 7) == 5',
        '            emit 1, 0x40 | ((r & 7) << 3) | 5, 0x00',
        '        else',
        '            emit 1, ((r & 7) << 3) | (b & 7)',
        '        end',
        '    end',
        'end',
        '',
        '@says "VEX prefix + opcode + ModRM([b:reg])"',
        '@from "Intel SDM vol 2A, §2.3.5 The VEX Prefix"',
        'rule x.vex.mem m, w, l, pp, op, r, v, b',
        '    if (m == 1) & (w == 0) & (b < 8)',
        '        emit 1, 0xC5, (((~(r >> 3)) & 1) << 7) | (((~v) & 15) << 3) | (l << 2) | pp, op',
        '    else',
        '        emit 1, 0xC4, (((~(r >> 3)) & 1) << 7) | 0x40 | (((~(b >> 3)) & 1) << 5) | m, (w << 7) | (((~v) & 15) << 3) | (l << 2) | pp, op',
        '    end',
        '    if (b & 7) == 4',
        '        emit 1, ((r & 7) << 3) | 4, 0x24',
        '    else',
        '        if (b & 7) == 5',
        '            emit 1, 0x40 | ((r & 7) << 3) | 5, 0x00',
        '        else',
        '            emit 1, ((r & 7) << 3) | (b & 7)',
        '        end',
        '    end',
        'end',
        '',
    ])
    for grp, title, sec_lines in sections:
        out.append(f'; ---- {title} ({grp}) ----')
        out.append('')
        out.extend(sec_lines)
        out.append('')

    # ---- Curated usable + privileged 64-bit BASE / LONGMODE / LZCNT / TZCNT / CRC32 ----
    usable_base_allow = {
        # Arithmetic, bit, atomic, shift
        'adc', 'sbb', 'inc', 'dec', 'mul', 'idiv', 'bswap', 'movsxd',
        'shld', 'shrd', 'xadd', 'cmpxchg', 'rcl', 'rcr',
        'lzcnt', 'tzcnt', 'crc32',
        # Remaining cmovcc / setcc aliases
        'cmovnb', 'cmovnbe', 'cmovnl', 'cmovnle', 'cmovno', 'cmovnp',
        'cmovns', 'cmovnz', 'cmovo', 'cmovp', 'cmovs', 'cmovz',
        'setnb', 'setnbe', 'setnl', 'setnle', 'setno', 'setnp',
        'setns', 'setnz', 'seto', 'setp', 'sets', 'setz',
        # Zero-operand 64-bit essentials (sign-ext, flags, string, cpuid/rdtsc/int3/leave/pushfq/popfq)
        'cbw', 'cwde', 'cdqe', 'cwd', 'clc', 'stc', 'cmc', 'cld', 'std',
        'cpuid', 'rdtsc', 'rdpmc', 'int3', 'leave', 'pushfq', 'popfq',
        'lahf', 'sahf',
        'movsb', 'movsw', 'movsq', 'stosb', 'stosw', 'stosd', 'stosq',
        'lodsb', 'lodsw', 'lodsd', 'lodsq', 'cmpsb', 'cmpsw', 'cmpsd', 'cmpsq',
        'scasb', 'scasw', 'scasd', 'scasq',
        # Privileged / OS 64-bit essentials
        'cli', 'sti', 'hlt', 'clts', 'invd', 'wbinvd', 'rdmsr', 'wrmsr',
        'swapgs', 'sysret', 'iretq', 'rsm', 'lar', 'lsl',
        'lgdt', 'lidt', 'sgdt', 'sidt', 'lldt', 'sldt', 'ltr', 'str',
        'lmsw', 'smsw', 'invlpg', 'verr', 'verw',
        'fxsave', 'fxrstor', 'fxsave64', 'fxrstor64', 'ldmxcsr', 'stmxcsr',
        'lddqu', 'movntdq', 'movntdqa', 'movntpd', 'movntps', 'movnti',
        'movhpd', 'movlpd', 'movhps', 'movlps',
    }
    base_sources = [
        ('x64/datafiles/hsw/lzcnt-isa.xed.txt', f'{XED_BASE_URL}/hsw/lzcnt-isa.xed.txt'),
        ('x64/datafiles/hswbmi/tzcnt-isa.xed.txt', f'{XED_BASE_URL}/hswbmi/tzcnt-isa.xed.txt'),
        ('x64/datafiles/xed-isa.txt', f'{XED_BASE_URL}/xed-isa.txt'),
    ]
    base_rules_seen = set()  # (mnem, pat)
    base_lines = []
    for rel_spec, url in base_sources:
        btxt = read_spec(
            rel_spec, url,
            os.path.join(cache_dir, 'x64', os.path.basename(rel_spec)) if cache_dir else None,
            online=online,
        ).decode('utf-8', errors='replace')
        for blk in btxt.split('\n{\n')[1:]:
            body = blk.split('\n}', 1)[0]
            ic_m = re.search(r'^ICLASS\s*:\s*(\S+)', body, re.M)
            ex_m = re.search(r'^EXTENSION\s*:\s*(\S+)', body, re.M)
            if not ic_m or not ex_m:
                continue
            mnem = ic_m.group(1).lower()
            ext = ex_m.group(1)
            if mnem not in usable_base_allow or mnem in existing or mnem in {m for m, _ in isa_core_meta.X64_CORE_META}:
                continue

            cur_pat = None
            for raw_line in body.splitlines():
                s = raw_line.strip()
                if s.startswith('PATTERN'):
                    cur_pat = s.split(':', 1)[1].split('#', 1)[0].strip()
                elif s.startswith('OPERANDS') and cur_pat:
                    ops_str = s.split(':', 1)[1].split('#', 1)[0].strip()
                    toks = cur_pat.split()
                    cur_pat = None
                    if any(t in toks for t in ('not64', 'mode16', 'mode32')) or 'MEM1' in ops_str:
                        continue
                    if any(t in toks for t in ('UIMM16()', 'SIMM8()', 'SIMM32()', 'SIMMz()', 'UIMMv()', 'OSZ_NONTERM_DF64_EOSZ')):
                        continue
                    if any(t.startswith(('REP=', 'LOCK=')) for t in toks):
                        continue

                    explicit_ops = [t.split(':', 1)[0] for t in ops_str.split() if ':SUPP' not in t and ':IMPL' not in t and not t.startswith('EMX_')]

                    # Case A: 0-operand instruction (pure fixed bytes + optional 66/REX.W + optional fixed ModRM like swapgs)
                    if not explicit_ops and 'MODRM()' not in toks and 'SRM[rrr]' not in toks and 'REG[rrr]' not in toks and 'RM[nnn]' not in toks:
                        hexes = [int(t, 16) for t in toks if re.match(r'^0x[0-9A-Fa-f]{2}$', t)]
                        if not hexes:
                            continue
                        bs = []
                        if any(t in toks for t in ('66_prefix', 'osz_prefix', 'OSZ_NONTERM_CR_WIDTH', 'EOSZ=1')):
                            bs.append(0x66)
                        if any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1')):
                            bs.append(0x48)
                        bs.extend(hexes)
                        if 'MOD=3' in toks:
                            rm_m = next((re.match(r'^RM\[0b([01]{3})\]$', t) for t in toks if t.startswith('RM[0b')), None)
                            rg_m = next((re.match(r'^REG\[0b([01]{3})\]$', t) for t in toks if t.startswith('REG[0b')), None)
                            if not (rm_m and rg_m):
                                continue
                            bs.append(0xC0 | (int(rg_m.group(1), 2) << 3) | int(rm_m.group(1), 2))
                        key = (mnem, '')
                        if key in base_rules_seen:
                            continue
                        base_rules_seen.add(key)
                        b_csv = ', '.join(f'0x{b:02X}' for b in bs)
                        base_lines.append(f'@from "Intel SDM Vol 2A–2B ({mnem.upper()}, Intel XED {ext})"')
                        base_lines.append(f'rule {mnem} => emit 1, {b_csv}')
                        mnem_set.add(mnem)
                        test_cases.append((mnem, mnem, 'base'))
                        continue

                    # Case A2: [b:reg] memory-indirect privileged / SSE ops (MOD!=3, MEM0)
                    if 'MEM0' in ops_str and 'MOD!=3' in toks and 'RM[nnn]' in toks:
                        pp = 0
                        if 'f3_refining_prefix' in toks or 'refining_f3' in toks:
                            pp = 2
                        elif 'f2_refining_prefix' in toks or 'refining_f2' in toks:
                            pp = 3
                        elif 'osz_refining_prefix' in toks or 'REFINING66()' in toks:
                            pp = 1
                        hexes = [int(t, 16) for t in toks if re.match(r'^0x[0-9A-Fa-f]{2}$', t)]
                        if len(hexes) == 2 and hexes[0] == 0x0F:
                            m, op = 1, hexes[1]
                        elif len(hexes) == 3 and hexes[0] == 0x0F and hexes[1] == 0x38:
                            m, op = 2, hexes[2]
                        else:
                            continue
                        w_val = 1 if any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1')) else 0
                        fixed_reg = None
                        for t in toks:
                            fm = re.match(r'^REG\[0b([01]{3})\]$', t)
                            if fm:
                                fixed_reg = int(fm.group(1), 2)
                                break
                        if explicit_ops == ['MEM0'] and fixed_reg is not None:
                            key = (mnem, '[o0:reg]')
                            if key not in base_rules_seen:
                                base_rules_seen.add(key)
                                base_lines.append(f'@from "Intel SDM Vol 2A–2B ({mnem.upper()}, Intel XED {ext})"')
                                base_lines.append(f'rule {mnem} [o0:reg] => x.leg.mem {m}, {w_val}, {pp}, 0x{op:02X}, {fixed_reg}, o0')
                                mnem_set.add(mnem)
                                test_cases.append((f'{mnem} [rax]', f'{mnem} [rax]', 'base'))
                        elif len(explicit_ops) == 2 and fixed_reg is None and 'REG[rrr]' in toks:
                            rmap_m = {'XMM_R()': 'xmm', 'GPRv_R()': 'reg', 'GPR32_R()': 'reg32', 'GPR64_R()': 'reg'}
                            if explicit_ops[0] == 'MEM0' and '=' in explicit_ops[1]:
                                rhs = explicit_ops[1].split('=', 1)[1]
                                if rhs in rmap_m:
                                    fc = rmap_m[rhs]
                                    w_m = 1 if fc == 'reg' else w_val
                                    key = (mnem, f'[o0:reg], o1:{fc}')
                                    if key not in base_rules_seen:
                                        base_rules_seen.add(key)
                                        base_lines.append(f'@from "Intel SDM Vol 2A–2B ({mnem.upper()}, Intel XED {ext})"')
                                        base_lines.append(f'rule {mnem} [o0:reg], o1:{fc} => x.leg.mem {m}, {w_m}, {pp}, 0x{op:02X}, o1, o0')
                                        mnem_set.add(mnem)
                                        sr = 'xmm1' if fc == 'xmm' else ('rax' if fc == 'reg' else 'eax')
                                        test_cases.append((f'{mnem} [rcx], {sr}', f'{mnem} [rcx], {sr}', 'base'))
                            elif explicit_ops[1] == 'MEM0' and '=' in explicit_ops[0]:
                                rhs = explicit_ops[0].split('=', 1)[1]
                                if rhs in rmap_m:
                                    fc = rmap_m[rhs]
                                    w_m = 1 if fc == 'reg' else w_val
                                    key = (mnem, f'o0:{fc}, [o1:reg]')
                                    if key not in base_rules_seen:
                                        base_rules_seen.add(key)
                                        base_lines.append(f'@from "Intel SDM Vol 2A–2B ({mnem.upper()}, Intel XED {ext})"')
                                        base_lines.append(f'rule {mnem} o0:{fc}, [o1:reg] => x.leg.mem {m}, {w_m}, {pp}, 0x{op:02X}, o0, o1')
                                        mnem_set.add(mnem)
                                        sr = 'xmm1' if fc == 'xmm' else ('rax' if fc == 'reg' else 'eax')
                                        test_cases.append((f'{mnem} {sr}, [rcx]', f'{mnem} {sr}, [rcx]', 'base'))
                        continue
                    if 'MEM0' in ops_str:
                        continue

                    # Case B: BSWAP (`0x0F 0b1100_1 SRM[rrr]`)
                    if mnem == 'bswap' and 'SRM[rrr]' in toks:
                        for fcls, w, sample in (('reg32', 0, 'eax'), ('reg', 1, 'rax')):
                            key = ('bswap', f'o0:{fcls}')
                            if key in base_rules_seen:
                                continue
                            base_rules_seen.add(key)
                            base_lines.append('@from "Intel SDM Vol 2A (BSWAP, Intel XED BASE)"')
                            if w == 0:
                                base_lines.append(f'rule bswap o0:{fcls}')
                                base_lines.append('    if o0 >= 8')
                                base_lines.append('        emit 1, 0x41')
                                base_lines.append('    end')
                                base_lines.append('    emit 1, 0x0F, 0xC8 | (o0 & 7)')
                                base_lines.append('end')
                            else:
                                base_lines.append(f'rule bswap o0:{fcls} => emit 1, 0x48 | (o0 >> 3), 0x0F, 0xC8 | (o0 & 7)')
                            mnem_set.add('bswap')
                            test_cases.append((f'bswap {sample}', f'bswap {sample}', 'base'))
                        continue

                    # Case C: MOD=3 reg/reg or unary reg (+ optional UIMM8)
                    if 'MOD=3' not in toks or 'RM[nnn]' not in toks:
                        continue
                    if any(t in toks for t in ('osz_prefix', 'OSZ_NONTERM_IGNORE66', 'no_refining_prefix')) and mnem not in ('lzcnt', 'tzcnt', 'crc32'):
                        continue
                    pp = 0
                    if 'f3_refining_prefix' in toks or 'refining_f3' in toks:
                        pp = 2
                    elif 'f2_refining_prefix' in toks or 'refining_f2' in toks:
                        pp = 3
                    elif 'osz_refining_prefix' in toks:
                        pp = 1
                    hexes = [int(t, 16) for t in toks if re.match(r'^0x[0-9A-Fa-f]{2}$', t)]
                    if len(hexes) == 1:
                        m, op = 0, hexes[0]
                    elif len(hexes) == 2 and hexes[0] == 0x0F:
                        m, op = 1, hexes[1]
                    elif len(hexes) == 3 and hexes[0] == 0x0F and hexes[1] == 0x38:
                        m, op = 2, hexes[2]
                    else:
                        continue
                    fixed_reg = None
                    for t in toks:
                        fm = re.match(r'^REG\[0b([01]{3})\]$', t)
                        if fm:
                            fixed_reg = int(fm.group(1), 2)
                            break
                    # SETcc has REG[rrr] ignored by hardware (canonical 0)
                    if mnem.startswith('set') and fixed_reg is None:
                        fixed_reg = 0
                    if fixed_reg is None and 'REG[rrr]' not in toks:
                        continue
                    has_imm8 = 'UIMM8()' in toks
                    if has_imm8 and 'IMM0' not in explicit_ops:
                        continue
                    if (not has_imm8) and 'IMM0' in explicit_ops:
                        continue

                    # Determine operand width variants: GPRv/GPRy expand to both 32-bit (W=0) and 64-bit (W=1)
                    has_v = any('GPRv_' in o or 'GPRy_' in o for o in explicit_ops)
                    if mnem == 'movsxd':
                        variants = [(1, {'GPRv_R()': ('reg', 'R'), 'GPR32d_B()': ('reg32', 'B'), 'GPRz_B()': ('reg32', 'B')})]
                    elif has_v:
                        variants = [
                            (0, {'GPRv_R()': ('reg32', 'R'), 'GPRv_B()': ('reg32', 'B'), 'GPRy_R()': ('reg32', 'R'), 'GPR8_B()': ('reg8', 'B')}),
                            (1, {'GPRv_R()': ('reg', 'R'), 'GPRv_B()': ('reg', 'B'), 'GPRy_R()': ('reg', 'R'), 'GPR8_B()': ('reg8', 'B')}),
                        ]
                    else:
                        w_fix = 1 if any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1')) else 0
                        variants = [(w_fix, {
                            'GPR8_R()': ('reg8', 'R'), 'GPR8_B()': ('reg8', 'B'),
                            'GPR32_R()': ('reg32', 'R'), 'GPR32_B()': ('reg32', 'B'),
                            'GPR64_R()': ('reg', 'R'), 'GPR64_B()': ('reg', 'B'),
                        })]

                    for w_val, rmap in variants:
                        ok_v = True
                        fops = []
                        svars = {}
                        for idx, ohead in enumerate(explicit_ops):
                            if ohead == 'IMM0':
                                continue
                            if '=' not in ohead:
                                ok_v = False
                                break
                            _, rhs = ohead.split('=', 1)
                            if rhs not in rmap:
                                ok_v = False
                                break
                            fc, sl = rmap[rhs]
                            if sl in svars:
                                ok_v = False
                                break
                            vn = f'o{idx}'
                            svars[sl] = vn
                            fops.append((vn, fc, sl))
                        if not ok_v or not fops or 'B' not in svars:
                            continue
                        if fixed_reg is not None:
                            if 'R' in svars:
                                continue
                            r_expr = str(fixed_reg)
                        else:
                            if 'R' not in svars:
                                continue
                            r_expr = svars['R']
                        b_expr = svars['B']
                        # Skip reg8 if w_val != 0 or for non-setcc/crc32 to avoid REX-high-byte surprises
                        if any(fc == 'reg8' for _, fc, _ in fops) and not (mnem.startswith('set') or mnem == 'crc32'):
                            continue
                        pat_str = ', '.join([f'{vn}:{fc}' for vn, fc, _ in fops] + (['imm'] if has_imm8 else []))
                        key = (mnem, pat_str)
                        if key in base_rules_seen:
                            continue
                        base_rules_seen.add(key)
                        base_lines.append(f'@from "Intel SDM Vol 2A–2B ({mnem.upper()}, Intel XED {ext})"')
                        if has_imm8:
                            base_lines.append(f'rule {mnem} {pat_str} => x.leg.i8 {m}, {w_val}, {pp}, 0x{op:02X}, {r_expr}, {b_expr}, imm')
                        else:
                            leg = 'x.leg8' if dict((vn, fc) for vn, fc, _ in fops).get(b_expr) == 'reg8' else 'x.leg'
                            base_lines.append(f'rule {mnem} {pat_str} => {leg} {m}, {w_val}, {pp}, 0x{op:02X}, {r_expr}, {b_expr}')
                        mnem_set.add(mnem)
                        rpools = {'reg': ['rax', 'rcx'], 'reg32': ['eax', 'ecx'], 'reg8': ['sil', 'cl']}   # sil needs REX
                        u = {}
                        sr = []
                        for _, fc, _ in fops:
                            k = u.get(fc, 0)
                            u[fc] = k + 1
                            sr.append(rpools[fc][k])
                        if has_imm8:
                            sr.append('3')
                        stmt = f'{mnem} ' + ', '.join(sr)
                        test_cases.append((stmt, stmt, 'base'))

    # ---- Core 64-bit Base, CMOVcc, SETcc, Jcc & SSE2 rules from vendored Intel XED ----
    x64_core_meta = isa_core_meta.X64_CORE_META
    xed_to_fiat = {
        'ret_near': 'ret',
        'movsxd': 'movsx',
        'movsd_xmm': 'movsd',
        'cmpxchg_lock': 'lock.cmpxchg',
        'xadd_lock': 'lock.xadd',
        'cmovz': 'cmove', 'cmovnz': 'cmovne', 'cmovnb': 'cmovae', 'cmovnbe': 'cmova',
        'cmovnl': 'cmovge', 'cmovnle': 'cmovg',
        'setz': 'sete', 'setnz': 'setne', 'setnb': 'setae', 'setnbe': 'seta',
        'setnl': 'setge', 'setnle': 'setg',
        'jz': 'je', 'jnz': 'jne', 'jnb': 'jae', 'jnbe': 'ja', 'jnl': 'jge', 'jnle': 'jg',
    }
    x64_core_heads = {m for m, _ in x64_core_meta}
    if x64_core_heads:
        xed_txt = read_spec(
            'x64/datafiles/xed-isa.txt', f'{XED_BASE_URL}/xed-isa.txt',
            os.path.join(cache_dir, 'x64', 'xed-isa.txt') if cache_dir else None,
            online=online,
        ).decode('utf-8', errors='replace')
        core_lines = []
        core_emitted = set()

        def _emit_x64_core(mnem, pat, ext, body_lines, fiat_s, gas_s):
            if (mnem, pat) in core_emitted or (mnem, pat) not in x64_core_meta:
                return
            core_emitted.add((mnem, pat))
            base_rules_seen.add((mnem, pat))
            meta = x64_core_meta[(mnem, pat)]
            core_lines.extend(meta['says'])
            core_lines.append(f'@from "Intel SDM Vol 2A–2B ({mnem.upper()}, Intel XED {ext})"')
            core_lines.extend(meta['props'])
            if meta['cost']:
                core_lines.append(meta['cost'])
            if len(body_lines) == 1 and not body_lines[0].startswith(('assert ', 'x.require_imm ', '|')):
                core_lines.append(f'rule {mnem} {pat} => {body_lines[0]}' if pat else f'rule {mnem} => {body_lines[0]}')
            else:
                core_lines.append(f'rule {mnem} {pat}' if pat else f'rule {mnem}')
                for b in body_lines:
                    core_lines.append(b if b.startswith('|') else f'    {b}')
                core_lines.append('end')
            mnem_set.add(mnem)
            test_cases.append((fiat_s, gas_s, 'base'))

        for blk in xed_txt.split('\n{\n')[1:]:
            body = blk.split('\n}', 1)[0]
            ic_m = re.search(r'^ICLASS\s*:\s*(\S+)', body, re.M)
            ex_m = re.search(r'^EXTENSION\s*:\s*(\S+)', body, re.M)
            if not ic_m or not ex_m:
                continue
            ic_low = ic_m.group(1).lower()
            mnem = xed_to_fiat.get(ic_low, ic_low)
            if mnem not in x64_core_heads and not (ic_low == 'jmp' and ('jmp.short' in x64_core_heads or 'jmp.near' in x64_core_heads)):
                continue
            ext = ex_m.group(1)
            cur_pat = None
            for raw_line in body.splitlines():
                s = raw_line.strip()
                if s.startswith('PATTERN'):
                    cur_pat = s.split(':', 1)[1].split('#', 1)[0].strip()
                elif s.startswith('OPERANDS') and cur_pat:
                    ops_str = s.split(':', 1)[1].split('#', 1)[0].strip()
                    toks = cur_pat.split()
                    cur_pat = None
                    if any(t in toks for t in ('not64', 'mode16', 'mode32')):
                        continue
                    if any(t.startswith(('REP=', 'LOCK=')) for t in toks):
                        continue
                    hexes = [int(t, 16) for t in toks if re.match(r'^0x[0-9A-Fa-f]{2}$', t)]
                    if mnem == 'nop' and '0b1001_0' in toks and 'SRM[0b000]' in toks and 'not_refining_f3' in toks:
                        hexes = [0x90]

                    # 0. Memory-operand core rules (xchg, lock.cmpxchg, lock.xadd, movsd, movss)
                    if 'MEM0' in ops_str or 'MEM1' in ops_str:
                        if mnem == 'xchg' and (mnem, '[b:reg + o], s:reg') in x64_core_meta and hexes == [0x87] and 'MEM0:rw:v' in ops_str:
                            _emit_x64_core(mnem, '[b:reg + o], s:reg', ext, [
                                'x.require_imm o',
                                f'x.rm 0x48, 0x{hexes[0]:02X}, s, b, o',
                            ], 'xchg [rdx + 8], rax', 'xchg qword ptr [rdx + 8], rax')
                        elif mnem in ('lock.cmpxchg', 'lock.xadd') and (mnem, '[b:reg + o], s:reg') in x64_core_meta and len(hexes) == 2 and hexes[0] == 0x0F and ':v' in ops_str:
                            _emit_x64_core(mnem, '[b:reg + o], s:reg', ext, [
                                'x.require_imm o',
                                f'emit 1, 0xF0, 0x48|((s>>3)<<2)|(b>>3), 0x0F, 0x{hexes[1]:02X}',
                                'x.mem s, b, o',
                            ], f'{mnem} [rdx + 8], rcx', f'lock {mnem.split(".", 1)[1]} qword ptr [rdx + 8], rcx')
                        elif mnem in ('movsd', 'movss') and len(hexes) == 2 and hexes[0] == 0x0F:
                            pfx = 0xF2 if mnem == 'movsd' else 0xF3
                            if hexes[1] == 0x10 and (mnem, 'd:xmm, [b:reg + o]') in x64_core_meta:
                                _emit_x64_core(mnem, 'd:xmm, [b:reg + o]', ext, [
                                    'x.require_imm o',
                                    f'emit 1, 0x{pfx:02X}, 0x40|((d>>3)<<2)|(b>>3), 0x0F, 0x10',
                                    'x.mem d, b, o',
                                ], f'{mnem} xmm8, [rdx + 8]', f'{mnem} xmm8, [rdx + 8]')
                            elif hexes[1] == 0x11 and (mnem, '[b:reg + o], s:xmm') in x64_core_meta:
                                _emit_x64_core(mnem, '[b:reg + o], s:xmm', ext, [
                                    'x.require_imm o',
                                    f'emit 1, 0x{pfx:02X}, 0x40|((s>>3)<<2)|(b>>3), 0x0F, 0x11',
                                    'x.mem s, b, o',
                                ], f'{mnem} [rdx + 8], xmm8', f'{mnem} [rdx + 8], xmm8')
                        continue

                    # 0b. PUSH / POP short-opcode forms (0b0101_0 / 0b0101_1 SRM[rrr])
                    if mnem == 'push' and (mnem, 'r:reg') in x64_core_meta and '0b0101_0' in toks and 'SRM[rrr]' in toks:
                        _emit_x64_core('push', 'r:reg', ext, ['emit 1, 0x40|(r>>3), 0x50|(r&7)'], 'push r8', 'push r8')
                        continue
                    if mnem == 'pop' and (mnem, 'r:reg') in x64_core_meta and '0b0101_1' in toks and 'SRM[rrr]' in toks:
                        _emit_x64_core('pop', 'r:reg', ext, ['emit 1, 0x40|(r>>3), 0x58|(r&7)'], 'pop r8', 'pop r8')
                        continue

                    if not hexes:
                        continue

                    # 0c. JMP short (0xEB) / near (0xE9)
                    if ic_low == 'jmp' and hexes == [0xEB] and 'BRDISP8()' in toks and ('jmp.short', 't') in x64_core_meta:
                        _emit_x64_core('jmp.short', 't', ext, [
                            'x.require_imm t',
                            'assert fits(8, t - $ - 2), "short jump displacement must fit signed 8 bits"',
                            'emit 1, 0xEB, t - $ - 2',
                        ], 'jmp.short $', '1:\njmp 1b')
                        continue
                    if ic_low == 'jmp' and hexes == [0xE9] and 'BRDISP32()' in toks and ('jmp.near', 't') in x64_core_meta:
                        _emit_x64_core('jmp.near', 't', ext, [
                            'x.require_imm t',
                            'assert fits(32, t - $ - 5), "near jump displacement must fit signed 32 bits"',
                            'emit 1, 0xE9',
                            'emit 4, t - $ - 5',
                        ], 'jmp.near $', '1:\njmp 1b')
                        continue

                    # 1. Zero-operand instructions (nop, ret, syscall, ud2, cdq, cqo, mfence, lfence, sfence)
                    if (mnem, '') in x64_core_meta:
                        if mnem == 'nop' and hexes != [0x90]:
                            continue
                        if mnem == 'ret' and hexes != [0xC3]:
                            continue
                        if mnem == 'cdq' and any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1', 'osz_prefix', 'EOSZ=1')):
                            continue
                        if mnem == 'cqo' and not any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1')):
                            continue
                        bs = []
                        if any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1')):
                            bs.append(0x48)
                        bs.extend(hexes)
                        if 'MOD=3' in toks:
                            rm_m = next((re.match(r'^RM\[0b([01]{3})\]$', t) for t in toks if t.startswith('RM[0b')), None)
                            rg_m = next((re.match(r'^REG\[0b([01]{3})\]$', t) for t in toks if t.startswith('REG[0b')), None)
                            if rm_m and rg_m:
                                bs.append(0xC0 | (int(rg_m.group(1), 2) << 3) | int(rm_m.group(1), 2))
                            elif rg_m and 'RM[nnn]' in toks:
                                bs.append(0xC0 | (int(rg_m.group(1), 2) << 3))
                            else:
                                continue
                        b_csv = ', '.join(f'0x{b:02X}' for b in bs)
                        _emit_x64_core(mnem, '', ext, [f'emit 1, {b_csv}'], mnem, mnem)
                        continue

                    # 2. Jcc (0x70..0x7F -> x.jcc cc, t)
                    if (mnem, 't') in x64_core_meta and len(hexes) == 1 and 0x70 <= hexes[0] <= 0x7F:
                        cc = hexes[0] & 0xF
                        _emit_x64_core(mnem, 't', ext, ['x.require_imm t', f'x.jcc {cc}, t'], f'{mnem} $', f'{mnem} .')
                        continue

                    # 3. SETcc (0x0F 0x90..0x9F -> x.setcc cc, d)
                    if (mnem, 'd:reg8') in x64_core_meta and len(hexes) == 2 and hexes[0] == 0x0F and 0x90 <= hexes[1] <= 0x9F:
                        cc = hexes[1] & 0xF
                        _emit_x64_core(mnem, 'd:reg8', ext, [f'x.setcc {cc}, d'], f'{mnem} al', f'{mnem} al')
                        continue

                    # 4. Unary GPR64 (not, neg -> d:reg; div -> s:reg; 0xF7 /reg)
                    unary_pat = 'd:reg' if (mnem, 'd:reg') in x64_core_meta else ('s:reg' if (mnem, 's:reg') in x64_core_meta else None)
                    if unary_pat and 'MOD=3' in toks and 'RM[nnn]' in toks and hexes == [0xF7]:
                        rg_m = next((re.match(r'^REG\[0b([01]{3})\]$', t) for t in toks if t.startswith('REG[0b')), None)
                        if rg_m:
                            reg_ext = int(rg_m.group(1), 2)
                            var = unary_pat.split(':', 1)[0]
                            _emit_x64_core(mnem, unary_pat, ext, [f'x.leg 0, 1, 0, 0xF7, {reg_ext}, {var}'], f'{mnem} rax', f'{mnem} rax')
                        continue

                    # 4b. TEST r64, imm32 (0xF7 /0 SIMMz) and TEST r64, r64 (0x85)
                    if mnem == 'test' and (mnem, 'd:reg, v') in x64_core_meta and 'MOD=3' in toks and hexes == [0xF7] and 'REG[0b000]' in toks and 'SIMMz()' in toks:
                        _emit_x64_core('test', 'd:reg, v', ext, [
                            'x.require_imm v',
                            'assert fits(32, v), "test immediate must fit 32 signed bits"',
                            'emit 1, 0x48|(d>>3), 0xF7, 0xC0|(d&7)',
                            'emit 4, v',
                        ], 'test rax, 127', 'test rax, 127')
                        continue
                    if mnem == 'test' and (mnem, 'd:reg, s:reg') in x64_core_meta and 'MOD=3' in toks and hexes == [0x85]:
                        _emit_x64_core('test', 'd:reg, s:reg', ext, ['x.rr 0x85, s, d'], 'test rax, rcx', 'test rax, rcx')
                        continue

                    # 4c. XCHG r64, r64 (0x87 / 0x90+rd)
                    if mnem == 'xchg' and (mnem, 'd:reg, s:reg') in x64_core_meta and 'MOD=3' in toks and hexes == [0x87]:
                        _emit_x64_core('xchg', 'd:reg, s:reg', ext, [
                            '| d == 0 & s != 0',
                            'emit 1, 0x48|(s>>3), 0x90|(s&7)',
                            '|',
                            'x.rr 0x87, s, d',
                        ], 'xchg rdi, rsi', 'xchg rdi, rsi')
                        continue

                    # 4d. MOVSXD r64, r32 (0x63)
                    if ic_low == 'movsxd' and ('movsx', 'd:reg, s:reg32') in x64_core_meta and 'MOD=3' in toks and hexes == [0x63]:
                        _emit_x64_core('movsx', 'd:reg, s:reg32', ext, ['x.rr 0x63, d, s'], 'movsx rdi, esi', 'movsxd rdi, esi')
                        continue

                    # 4e. IMUL r64, r64, imm8/imm32 (0x6B / 0x69)
                    if mnem == 'imul' and (mnem, 'd:reg, s:reg, v') in x64_core_meta and 'MOD=3' in toks and hexes == [0x6B]:
                        _emit_x64_core('imul', 'd:reg, s:reg, v', ext, [
                            '| fits(8, v)',
                            'x.require_imm v',
                            'emit 1, 0x48|((d>>3)<<2)|(s>>3), 0x6B, 0xC0|((d&7)<<3)|(s&7), v',
                            '|',
                            'x.require_imm v',
                            'assert fits(32, v), "imul immediate must fit signed 32 bits"',
                            'emit 1, 0x48|((d>>3)<<2)|(s>>3), 0x69, 0xC0|((d&7)<<3)|(s&7)',
                            'emit 4, v',
                        ], 'imul rdi, rsi, 7', 'imul rdi, rsi, 7')
                        continue

                    # 5. Shifts & rotates by imm8 (rol, ror, shl, shr, sar -> 0xC1 /reg imm8) and by CL (0xD3 /reg)
                    if (mnem, 'd:reg, n') in x64_core_meta and 'MOD=3' in toks and 'RM[nnn]' in toks and hexes == [0xC1] and 'UIMM8()' in toks:
                        rg_m = next((re.match(r'^REG\[0b([01]{3})\]$', t) for t in toks if t.startswith('REG[0b')), None)
                        if rg_m:
                            reg_ext = int(rg_m.group(1), 2)
                            _emit_x64_core(mnem, 'd:reg, n', ext, [
                                'x.require_imm n',
                                f'emit 1, 0x48|(d>>3), 0xC1, 0x{0xC0 | (reg_ext << 3):02X}|(d&7), n',
                            ], f'{mnem} rax, 3', f'{mnem} rax, 3')
                        continue
                    if (mnem, 'd:reg, "cl"') in x64_core_meta and 'MOD=3' in toks and 'RM[nnn]' in toks and hexes == [0xD3] and 'XED_REG_CL' in ops_str:
                        rg_m = next((re.match(r'^REG\[0b([01]{3})\]$', t) for t in toks if t.startswith('REG[0b')), None)
                        if rg_m:
                            reg_ext = int(rg_m.group(1), 2)
                            _emit_x64_core(mnem, 'd:reg, "cl"', ext, [
                                f'emit 1, 0x48|(d>>3), 0xD3, 0x{0xC0 | (reg_ext << 3):02X}|(d&7)',
                            ], f'{mnem} rdi, cl', f'{mnem} rdi, cl')
                        continue

                    # 6. 2-op MOD=3 reg-reg (0x0F map: cmovcc, bsf, bsr, popcnt, bt/bts/btr/btc, imul, movzx, movsx, movq, movsd/movss, SSE2)
                    if 'MOD=3' not in toks or 'REG[rrr]' not in toks or 'RM[nnn]' not in toks:
                        continue
                    if not (len(hexes) == 2 and hexes[0] == 0x0F):
                        continue
                    op = hexes[1]
                    pp = 0
                    if 'f3_refining_prefix' in toks or 'refining_f3' in toks:
                        pp = 2
                    elif 'f2_refining_prefix' in toks or 'refining_f2' in toks:
                        pp = 3
                    elif 'osz_refining_prefix' in toks or 'REFINING66()' in toks:
                        pp = 1

                    if mnem in ('movzx', 'movsx') and (mnem, 'd:reg, s:reg8') in x64_core_meta and 'GPR8_B()' in ops_str:
                        _emit_x64_core(mnem, 'd:reg, s:reg8', ext, [f'x.0frr 0x{op:02X}, d, s'], f'{mnem} rdi, sil', f'{mnem} rdi, sil')
                        continue
                    if mnem in ('movzx', 'movsx') and (mnem, 'd:reg, s:reg16') in x64_core_meta and 'GPR16_B()' in ops_str:
                        _emit_x64_core(mnem, 'd:reg, s:reg16', ext, [f'x.0frr 0x{op:02X}, d, s'], f'{mnem} rdi, si', f'{mnem} rdi, si')
                        continue
                    if mnem == 'movq' and op == 0x6E and pp == 1 and (mnem, 'd:xmm, s:reg') in x64_core_meta and 'GPR64_B()' in ops_str:
                        _emit_x64_core('movq', 'd:xmm, s:reg', ext, [
                            'emit 1, 0x66, 0x48|((d>>3)<<2)|(s>>3), 0x0F, 0x6E, 0xC0|((d&7)<<3)|(s&7)',
                        ], 'movq xmm0, rax', 'movq xmm0, rax')
                        continue
                    if mnem == 'movq' and op == 0x7E and pp == 1 and (mnem, 'd:reg, s:xmm') in x64_core_meta and 'GPR64_B()' in ops_str:
                        _emit_x64_core('movq', 'd:reg, s:xmm', ext, [
                            'emit 1, 0x66, 0x48|((s>>3)<<2)|(d>>3), 0x0F, 0x7E, 0xC0|((s&7)<<3)|(d&7)',
                        ], 'movq rax, xmm0', 'movq rax, xmm0')
                        continue
                    if mnem in ('movsd', 'movss') and op == 0x10 and (mnem, 'd:xmm, s:xmm') in x64_core_meta:
                        pfx = 0xF2 if mnem == 'movsd' else 0xF3
                        _emit_x64_core(mnem, 'd:xmm, s:xmm', ext, [f'x.sse 0x{pfx:02X}, 0x10, d, s'], f'{mnem} xmm8, xmm1', f'{mnem} xmm8, xmm1')
                        continue
                    if mnem == 'imul' and op == 0xAF and (mnem, 'd:reg, s:reg') in x64_core_meta:
                        _emit_x64_core('imul', 'd:reg, s:reg', ext, [
                            'emit 1, 0x48|((d>>3)<<2)|(s>>3), 0x0F, 0xAF, 0xC0|((d&7)<<3)|(s&7)',
                        ], 'imul rdi, rsi', 'imul rdi, rsi')
                        continue
                    if (mnem, 'd:reg, s:reg') in x64_core_meta:
                        if mnem in ('bt', 'bts', 'btr', 'btc'):
                            _emit_x64_core(mnem, 'd:reg, s:reg', ext, [f'x.leg 1, 1, {pp}, 0x{op:02X}, s, d'], f'{mnem} rax, rcx', f'{mnem} rax, rcx')
                        else:
                            _emit_x64_core(mnem, 'd:reg, s:reg', ext, [f'x.leg 1, 1, {pp}, 0x{op:02X}, d, s'], f'{mnem} rax, rcx', f'{mnem} rax, rcx')
                        continue
                    if (mnem, 'd:xmm, s:xmm') in x64_core_meta:
                        _emit_x64_core(mnem, 'd:xmm, s:xmm', ext, [f'x.leg 1, 0, {pp}, 0x{op:02X}, d, s'], f'{mnem} xmm0, xmm1', f'{mnem} xmm0, xmm1')
                        continue
                    if (mnem, 'd:xmm, s:reg') in x64_core_meta and any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1', 'GPRv_B()')):
                        _emit_x64_core(mnem, 'd:xmm, s:reg', ext, [f'x.leg 1, 1, {pp}, 0x{op:02X}, d, s'], f'{mnem} xmm0, rax', f'{mnem} xmm0, rax')
                        continue
                    if (mnem, 'd:reg, s:xmm') in x64_core_meta and any(t in toks for t in ('rexw_prefix', 'REXW_PREFIX', 'W1', 'GPRv_R()')):
                        _emit_x64_core(mnem, 'd:reg, s:xmm', ext, [f'x.leg 1, 1, {pp}, 0x{op:02X}, d, s'], f'{mnem} rax, xmm0', f'{mnem} rax, xmm0')
                        continue

        if core_lines:
            out.append('; ---- Core 64-bit Base, CMOVcc, SETcc, Jcc & SSE2 (Intel XED) ----')
            out.append('')
            out.extend(core_lines)
            out.append('')

    if base_lines:
        out.append('; ---- Usable 64-bit Base, Bitmanip (LZCNT/TZCNT) & CRC32 ----')
        out.append('')
        out.extend(base_lines)
        out.append('')

    return gen_runtime_properties.attach(x64_oracles(attach_means('\n'.join(out), _x64_means(), 'x64')), 'x64'), len(mnem_set), len(seen_rules) + len(base_rules_seen), test_cases


@checked_immediates('x')
def generate_x64_sse(cache_dir, online=False):
    """Generate SSE/SSE2/SSE3/SSSE3/SSE4 reg-reg rules (`lib/gen/x64-sse.fi`) from Intel XED."""
    existing = set(isa_coverage.parse_fi(os.path.join(LIB_DIR, 'x64.fi'))['rule_heads'])
    txt = read_spec(
        'x64/datafiles/xed-isa.txt',
        f'{XED_BASE_URL}/xed-isa.txt',
        os.path.join(cache_dir, 'x64', 'xed-isa.txt') if cache_dir else None,
        online=online,
    ).decode('utf-8', errors='replace')

    sse_reg_map = {
        'XMM_R()': ('xmm', 'R'), 'XMM_B()': ('xmm', 'B'),
        'GPR32_R()': ('reg32', 'R'), 'GPR32_B()': ('reg32', 'B'),
        'GPR64_R()': ('reg', 'R'), 'GPR64_B()': ('reg', 'B'),
        'GPR32d_R()': ('reg32', 'R'), 'GPR32d_B()': ('reg32', 'B'),
        'GPR64q_R()': ('reg', 'R'), 'GPR64q_B()': ('reg', 'B'),
    }
    skip_mnems = {'pcmpestri64', 'pcmpestrm64', 'pcmpistri64', 'pcmpistrm64', 'pextrw', 'pextrw_sse4', 'cmpsd_xmm', 'movsd_xmm'}
    entries = {}
    order = []

    for blk in txt.split('\n{\n')[1:]:
        body = blk.split('\n}', 1)[0]
        ic_m = re.search(r'^ICLASS\s*:\s*(\S+)', body, re.M)
        ex_m = re.search(r'^EXTENSION\s*:\s*(\S+)', body, re.M)
        if not ic_m or not ex_m:
            continue
        mnem = ic_m.group(1).lower()
        ext = ex_m.group(1)
        if ext not in ('SSE', 'SSE2', 'SSE3', 'SSSE3', 'SSE4'):
            continue
        if mnem in existing or mnem in skip_mnems or not re.match(r'^[a-z][a-z0-9_]*$', mnem):
            continue

        cur_pat = None
        for raw_line in body.splitlines():
            s = raw_line.strip()
            if s.startswith('PATTERN'):
                cur_pat = s.split(':', 1)[1].split('#', 1)[0].strip()
            elif s.startswith('OPERANDS') and cur_pat:
                ops_str = s.split(':', 1)[1].split('#', 1)[0].strip()
                toks = cur_pat.split()
                cur_pat = None
                if 'MOD=3' not in toks or 'not64' in toks or 'MEM0' in ops_str:
                    continue
                if any(t in toks for t in ('UIMM16()', 'SIMM8()', 'SIMM32()')):
                    continue
                if 'no_refining_prefix' in toks:
                    pp = 0
                elif 'osz_refining_prefix' in toks or 'REFINING66()' in toks:
                    pp = 1
                elif 'f3_refining_prefix' in toks:
                    pp = 2
                elif 'f2_refining_prefix' in toks:
                    pp = 3
                else:
                    continue
                hexes = [int(t, 16) for t in toks if re.match(r'^0x[0-9A-Fa-f]{2}$', t)]
                if len(hexes) == 2 and hexes[0] == 0x0F:
                    m, op = 1, hexes[1]
                elif len(hexes) == 3 and hexes[0] == 0x0F and hexes[1] == 0x38:
                    m, op = 2, hexes[2]
                elif len(hexes) == 3 and hexes[0] == 0x0F and hexes[1] == 0x3A:
                    m, op = 3, hexes[2]
                else:
                    continue
                w = 1 if any(t in toks for t in ('REXW_PREFIX', 'rexw_prefix', 'W1')) else 0
                fixed_reg = None
                for t in toks:
                    fm = re.match(r'^REG\[0b([01]{3})\]$', t)
                    if fm:
                        fixed_reg = int(fm.group(1), 2)
                        break
                if fixed_reg is None and 'REG[rrr]' not in toks:
                    continue
                if 'RM[nnn]' not in toks:
                    continue
                has_imm8 = 'UIMM8()' in toks

                ok = True
                fiat_ops = []
                slot_var = {}
                has_imm_op = False
                for idx, tok in enumerate(ops_str.split()):
                    if ':SUPP' in tok or ':IMPL' in tok:
                        continue
                    head = tok.split(':', 1)[0]
                    if head == 'IMM0':
                        if not has_imm8:
                            ok = False
                            break
                        has_imm_op = True
                        continue
                    if '=' not in head:
                        ok = False
                        break
                    _, rhs = head.split('=', 1)
                    if rhs not in sse_reg_map:
                        ok = False
                        break
                    fcls, slot = sse_reg_map[rhs]
                    if slot in slot_var:
                        ok = False
                        break
                    vname = f'o{idx}'
                    slot_var[slot] = vname
                    fiat_ops.append((vname, fcls, slot))

                if not ok or not fiat_ops or has_imm8 != has_imm_op:
                    continue
                if fixed_reg is not None:
                    if 'R' in slot_var:
                        continue
                    r_expr = str(fixed_reg)
                else:
                    if 'R' not in slot_var:
                        continue
                    r_expr = slot_var['R']
                if 'B' not in slot_var:
                    continue
                b_expr = slot_var['B']

                pat_parts = [f'{vn}:{fc}' for vn, fc, _ in fiat_ops]
                if has_imm_op:
                    pat_parts.append('imm')
                fiat_pat = ', '.join(pat_parts)
                key = (mnem, fiat_pat)
                if key in entries:
                    # Prefer canonical load form (dst in ModRM.reg) over store form (dst in ModRM.rm)
                    if not (entries[key]['dst_slot'] == 'B' and fiat_ops[0][2] == 'R'):
                        continue
                else:
                    order.append(key)

                reg_pools = {'reg32': ['eax', 'ecx'], 'reg': ['rax', 'rcx'], 'xmm': ['xmm1', 'xmm2']}
                used = {}
                sregs = []
                for _, fc, _ in fiat_ops:
                    k = used.get(fc, 0)
                    used[fc] = k + 1
                    sregs.append(reg_pools[fc][k])
                if has_imm_op:
                    sregs.append('3')
                entries[key] = {
                    'mnem': mnem, 'ext': ext, 'fiat_pat': fiat_pat,
                    'dst_slot': fiat_ops[0][2],
                    'has_imm_op': has_imm_op, 'm': m, 'w': w, 'pp': pp, 'op': op,
                    'r_expr': r_expr, 'b_expr': b_expr,
                    'stmt': f'{mnem} ' + ', '.join(sregs),
                }

    order_sorted = sorted(order, key=lambda k: (0 if entries[k]['has_imm_op'] else 1))
    out = [
        '; gen/x64-sse.fi – Auto-generated x86-64 SSE / SSE2 / SSE3 / SSSE3 / SSE4 reg-reg encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/intelxed/xed (vendored in third_party/isa-specs/x64/datafiles/xed-isa.txt)',
        '; Generator: python3 tools/gen_isa_rules.py x64',
        '; Layer:     opt-in SSE–SSE4.2 reg-reg rules; include after `lib/x64.fi`.',
        '',
        '@says "Legacy SSE prefix (none/66/F3/F2) + optional REX + 0F/[38|3A] + op + ModRM(mod=11)"',
        '@from "Intel SDM vol 2A, §2.1 Instruction Format (Legacy Prefixes, REX, ModRM)"',
        'rule x.sse m, w, pp, op, r, b',
        '    if pp == 1',
        '        emit 1, 0x66',
        '    end',
        '    if pp == 2',
        '        emit 1, 0xF3',
        '    end',
        '    if pp == 3',
        '        emit 1, 0xF2',
        '    end',
        '    if (w != 0) | (r >= 8) | (b >= 8)',
        '        emit 1, 0x40 | (w << 3) | ((r >> 3) << 2) | (b >> 3)',
        '    end',
        '    if m == 1',
        '        emit 1, 0x0F, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        '    if m == 2',
        '        emit 1, 0x0F, 0x38, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        '    if m == 3',
        '        emit 1, 0x0F, 0x3A, op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        '    end',
        'end',
        '',
        '@says "Legacy SSE instruction + imm8"',
        '@from "Intel SDM vol 2A, §2.1 Instruction Format"',
        'rule x.sse.i8 m, w, pp, op, r, b, imm',
        '    assert imm >= 0',
        '    assert imm < 256',
        '    x.sse m, w, pp, op, r, b',
        '    emit 1, imm & 0xFF',
        'end',
        '',
    ]
    mnem_set = set()
    tests = []
    for key in order_sorted:
        e = entries[key]
        out.append(f'@from "Intel SDM Vol 2A–2B ({e["mnem"].upper()}, Intel XED {e["ext"]})"')
        if e['has_imm_op']:
            out.append(f'rule {e["mnem"]} {e["fiat_pat"]} => x.sse.i8 {e["m"]}, {e["w"]}, {e["pp"]}, 0x{e["op"]:02X}, {e["r_expr"]}, {e["b_expr"]}, imm')
        else:
            out.append(f'rule {e["mnem"]} {e["fiat_pat"]} => x.sse {e["m"]}, {e["w"]}, {e["pp"]}, 0x{e["op"]:02X}, {e["r_expr"]}, {e["b_expr"]}')
        mnem_set.add(e['mnem'])
        tests.append((e['stmt'], e['stmt'], e['ext']))
    return gen_runtime_properties.attach(x64_oracles('\n'.join(out) + '\n'), 'x64'), len(mnem_set), len(entries), tests


@checked_immediates('x')
def generate_x64_avx512(cache_dir, online=False):
    """Generate AVX-512 Foundation EVEX reg-reg rules (`lib/gen/x64-avx512.fi`) from Intel XED."""
    existing = set(isa_coverage.parse_fi(os.path.join(LIB_DIR, 'x64.fi'))['rule_heads'])
    txt = read_spec(
        'x64/datafiles/avx512f/avx512-foundation-isa.xed.txt',
        f'{XED_BASE_URL}/avx512f/avx512-foundation-isa.xed.txt',
        os.path.join(cache_dir, 'x64', 'avx512-foundation-isa.xed.txt') if cache_dir else None,
        online=online,
    ).decode('utf-8', errors='replace')

    evex_reg_map = {
        'ZMM_R3()': ('zmm', 'R'), 'ZMM_N3()': ('zmm', 'N'), 'ZMM_B3()': ('zmm', 'B'),
        'YMM_R3()': ('ymm', 'R'), 'YMM_N3()': ('ymm', 'N'), 'YMM_B3()': ('ymm', 'B'),
        'XMM_R3()': ('xmm', 'R'), 'XMM_N3()': ('xmm', 'N'), 'XMM_B3()': ('xmm', 'B'),
        'GPR32_R()': ('reg32', 'R'), 'GPR32_B()': ('reg32', 'B'),
        'GPR64_R()': ('reg', 'R'), 'GPR64_B()': ('reg', 'B'),
        'MASK_R()': ('kreg', 'R'), 'MASK_B()': ('kreg', 'B'),
    }
    skip_mnems = set()
    entries = {}
    order = []

    for blk in txt.split('\n{\n')[1:]:
        body = blk.split('\n}', 1)[0]
        ic_m = re.search(r'^ICLASS\s*:\s*(\S+)', body, re.M)
        ex_m = re.search(r'^EXTENSION\s*:\s*(\S+)', body, re.M)
        if not ic_m or not ex_m:
            continue
        mnem = ic_m.group(1).lower()
        ext = ex_m.group(1)
        if mnem in existing or mnem in skip_mnems or not re.match(r'^[a-z][a-z0-9_]*$', mnem):
            continue

        cur_pat = None
        for raw_line in body.splitlines():
            s = raw_line.strip()
            if s.startswith('PATTERN'):
                cur_pat = s.split(':', 1)[1].split('#', 1)[0].strip()
            elif s.startswith('OPERANDS') and cur_pat:
                ops_str = s.split(':', 1)[1].split('#', 1)[0].strip()
                toks = cur_pat.split()
                cur_pat = None
                if 'EVV' not in toks or 'MOD=3' not in toks or 'not64' in toks or 'MEM0' in ops_str:
                    continue
                if any(t in toks for t in ('UIMM16()', 'SIMM8()', 'SIMM32()', 'BCRC=1', 'SAE()')):
                    continue
                if 'V0F' in toks:
                    m = 1
                elif 'V0F38' in toks:
                    m = 2
                elif 'V0F3A' in toks:
                    m = 3
                else:
                    continue
                if 'VNP' in toks:
                    pp = 0
                elif 'V66' in toks:
                    pp = 1
                elif 'VF3' in toks:
                    pp = 2
                elif 'VF2' in toks:
                    pp = 3
                else:
                    continue
                if 'VL512' in toks:
                    l2 = 2
                elif 'VL256' in toks:
                    l2 = 1
                else:
                    l2 = 0
                w = 1 if any(t in toks for t in ('W1', 'REXW_PREFIX', 'rexw_prefix')) else 0
                op = None
                for t in toks:
                    if re.match(r'^0x[0-9A-Fa-f]{2}$', t):
                        op = int(t, 16)
                        break
                if op is None:
                    continue
                fixed_reg = None
                for t in toks:
                    fm = re.match(r'^REG\[0b([01]{3})\]$', t)
                    if fm:
                        fixed_reg = int(fm.group(1), 2)
                        break
                if fixed_reg is None and 'REG[rrr]' not in toks:
                    continue
                if 'RM[nnn]' not in toks:
                    continue
                has_imm8 = 'UIMM8()' in toks

                ok = True
                fiat_ops = []
                slot_var = {}
                has_imm_op = False
                for idx, tok in enumerate(ops_str.split()):
                    if ':SUPP' in tok or ':IMPL' in tok or tok.startswith('EMX_'):
                        continue
                    head = tok.split(':', 1)[0]
                    if head == 'IMM0':
                        if not has_imm8:
                            ok = False
                            break
                        has_imm_op = True
                        continue
                    if '=' not in head:
                        ok = False
                        break
                    _, rhs = head.split('=', 1)
                    if rhs in ('MASK1()', 'MASK0()'):
                        continue
                    if rhs not in evex_reg_map:
                        ok = False
                        break
                    fcls, slot = evex_reg_map[rhs]
                    if slot in slot_var:
                        ok = False
                        break
                    vname = f'o{idx}'
                    slot_var[slot] = vname
                    fiat_ops.append((vname, fcls, slot))

                if not ok or not fiat_ops or has_imm8 != has_imm_op:
                    continue
                if fixed_reg is not None:
                    if 'R' in slot_var:
                        continue
                    r_expr = str(fixed_reg)
                else:
                    if 'R' not in slot_var:
                        continue
                    r_expr = slot_var['R']
                if 'B' not in slot_var:
                    continue
                b_expr = slot_var['B']
                v_expr = slot_var.get('N', '0')

                pat_parts = [f'{vn}:{fc}' for vn, fc, _ in fiat_ops]
                if has_imm_op:
                    pat_parts.append('imm')
                fiat_pat = ', '.join(pat_parts)
                key = (mnem, fiat_pat)
                if key in entries:
                    continue
                order.append(key)

                reg_pools = {
                    'reg32': ['eax', 'ecx', 'edx'],
                    'reg': ['rax', 'rcx', 'rdx'],
                    'xmm': ['xmm1', 'xmm2', 'xmm3'],
                    'ymm': ['ymm1', 'ymm2', 'ymm3'],
                    'zmm': ['zmm1', 'zmm2', 'zmm3'],
                    'kreg': ['k1', 'k2', 'k3'],
                }
                used = {}
                sregs = []
                for _, fc, _ in fiat_ops:
                    k = used.get(fc, 0)
                    used[fc] = k + 1
                    sregs.append(reg_pools[fc][k])
                if has_imm_op:
                    sregs.append('3')
                entries[key] = {
                    'mnem': mnem, 'ext': ext, 'fiat_pat': fiat_pat,
                    'has_imm_op': has_imm_op, 'm': m, 'w': w, 'l2': l2, 'pp': pp, 'op': op,
                    'r_expr': r_expr, 'v_expr': v_expr, 'b_expr': b_expr,
                    'stmt': f'{mnem} ' + ', '.join(sregs),
                }

    order_sorted = sorted(order, key=lambda k: (0 if entries[k]['has_imm_op'] else 1))
    out = [
        '; gen/x64-avx512.fi – Auto-generated x86-64 AVX-512 Foundation (EVEX) reg-reg encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/intelxed/xed (vendored in third_party/isa-specs/x64/datafiles/avx512f/)',
        '; Generator: python3 tools/gen_isa_rules.py x64',
        '; Layer:     opt-in AVX-512 EVEX reg-reg rules; include after `lib/x64.fi`.',
        '; Registers: adds `zmm0`..`zmm31` (`zmm`, 0..31) and `k0`..`k7` (`kreg`, 0..7).',
        '',
        '; ---- 512-bit ZMM registers (class `zmm`, encoding 0..31) ----',
        '',
    ]
    for i in range(32):
        out.append(f'let zmm{i:<2d} : zmm = {i}')
    out.extend(['', '; ---- AVX-512 opmask registers (class `kreg`, encoding 0..7) ----', ''])
    for i in range(8):
        out.append(f'let k{i} : kreg = {i}')
    out.extend([
        '',
        '@says "EVEX 4-byte prefix (unmasked reg-reg) + opcode + ModRM(mod=11)"',
        '@from "Intel SDM vol 2A, §2.6.1 EVEX Prefix"',
        'rule x.evex m, w, l2, pp, op, r, v, b',
        '    emit 1, 0x62, (((~(r >> 3)) & 1) << 7) | (((~(b >> 4)) & 1) << 6) | (((~(b >> 3)) & 1) << 5) | (((~(r >> 4)) & 1) << 4) | m, (w << 7) | (((~v) & 15) << 3) | 4 | pp, (l2 << 5) | (((~(v >> 4)) & 1) << 3), op, 0xC0 | ((r & 7) << 3) | (b & 7)',
        'end',
        '',
        '@says "EVEX 4-byte prefix + opcode + ModRM(mod=11) + imm8"',
        '@from "Intel SDM vol 2A, §2.6.1 EVEX Prefix"',
        'rule x.evex.i8 m, w, l2, pp, op, r, v, b, imm',
        '    assert imm >= 0',
        '    assert imm < 256',
        '    x.evex m, w, l2, pp, op, r, v, b',
        '    emit 1, imm & 0xFF',
        'end',
        '',
    ])
    mnem_set = set()
    tests = []
    for key in order_sorted:
        e = entries[key]
        out.append(f'@from "Intel SDM Vol 2A–2C ({e["mnem"].upper()}, Intel XED {e["ext"]})"')
        if e['has_imm_op']:
            out.append(f'rule {e["mnem"]} {e["fiat_pat"]} => x.evex.i8 {e["m"]}, {e["w"]}, {e["l2"]}, {e["pp"]}, 0x{e["op"]:02X}, {e["r_expr"]}, {e["v_expr"]}, {e["b_expr"]}, imm')
        else:
            out.append(f'rule {e["mnem"]} {e["fiat_pat"]} => x.evex {e["m"]}, {e["w"]}, {e["l2"]}, {e["pp"]}, 0x{e["op"]:02X}, {e["r_expr"]}, {e["v_expr"]}, {e["b_expr"]}')
        mnem_set.add(e['mnem'])
        tests.append((e['stmt'], e['stmt'], e['ext']))
    return x64_oracles('\n'.join(out) + '\n'), len(mnem_set), len(entries), tests


# ============================================================================
# 4. WebAssembly 2.0 generator (from WebAssembly/spec reference interpreter)
# ============================================================================

WASM_BASE_URL = 'https://raw.githubusercontent.com/WebAssembly/spec/main'


def _uleb_bytes(n):
    out = []
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return out


def _norm_ocaml_ast(s):
    s = re.sub(r'\s+', ' ', s.strip())
    # Collapse redundant double parens like `((I8x16 V128Op.Splat))`
    while '((' in s:
        s = re.sub(r'\(\(([^()]+)\)\)', r'(\1)', s)
    return s


def _find_encode_hex(enc, pat_regex):
    m = re.search(pat_regex, enc, re.M)
    assert m, f'pattern not found in wasm/encode.ml: {pat_regex}'
    return int(m.group(1), 16)


def wasm_alignment(op):
    """Maximum log2 alignment is set by bytes accessed, not result width."""
    ty, access = op.split('.')
    packed = re.match(r'(?:load|store)(\d+)(?:x(\d+))?', access)
    bits = int(packed[1]) * int(packed[2] or 1) if packed else int(ty[1:])
    return {8: 0, 16: 1, 32: 2, 64: 3, 128: 4}[bits]


def wasm_property(rule):
    head = rule[5:].split('=>')[0].strip()
    op, _, args = head.partition(' ')
    names = args.split(', ') if args else []
    prop = [f"@property record_{op.replace('.', '_')} bytes"]
    if op == 'name':
        return prop + ['@when name "Fiat"', '@ensure size == 5', '@ensure little == 0x7461694604']
    if args == 't':
        types = '112, 111' if op.startswith('ref.') else '64, 127, 126, 125, 124'
        prop += [f'@operand ty in {types}']
        return prop + [f'@when {op} ty', f'@ensure wasm_bytes("{op}", ty) == 1']
    widths = {'f32.const': 32, 'f64.const': 64, 'v128.const': 64, 'i8x16.shuffle': 8}
    if names:
        prop.append('@given ' + ', '.join(f'{n}:u{widths.get(op, 32)}' for n in names))
    if 'lane' in names:
        bits = int(re.search(r'(?:load|store|^i|^f)(\d+)', op)[1])
        prop.append(f'@assume lane < {128 // bits}')
    if names and names[0] == 'a':
        prop.append(f'@assume a < {wasm_alignment(op) + 1}')
    if op == 'i8x16.shuffle':
        prop.extend(f'@assume {n} < 32' for n in names)
    values = ''.join(f', old({n})' for n in names)
    return prop + ['@when ' + head, f'@ensure wasm_bytes("{op}"{values}) == 1']


def generate_wasm(cache_dir, online=False):
    existing = existing_handwritten_heads(os.path.join(LIB_DIR, 'wasm.fi'))
    lex = read_spec(
        'wasm/lexer.mll',
        f'{WASM_BASE_URL}/interpreter/text/lexer.mll',
        os.path.join(cache_dir, 'wasm', 'lexer.mll') if cache_dir else None,
        online=online,
    ).decode('utf-8', errors='replace')
    mne = read_spec(
        'wasm/mnemonics.ml',
        f'{WASM_BASE_URL}/interpreter/syntax/mnemonics.ml',
        os.path.join(cache_dir, 'wasm', 'mnemonics.ml') if cache_dir else None,
        online=online,
    ).decode('utf-8', errors='replace')
    enc = read_spec(
        'wasm/encode.ml',
        f'{WASM_BASE_URL}/interpreter/binary/encode.ml',
        os.path.join(cache_dir, 'wasm', 'encode.ml') if cache_dir else None,
        online=online,
    ).decode('utf-8', errors='replace')

    mnem_to_fn = {
        m.group(1): m.group(2)
        for m in re.finditer(r'\|\s*"([a-z0-9_.]+)"\s*->\s*[A-Z0-9_]+\s+([a-z0-9_]+)\b', lex)
    }
    fn_to_ast = {
        m.group(1): _norm_ocaml_ast(m.group(2))
        for m in re.finditer(r'^let\s+([a-z0-9_]+)\s*=\s*(.+)$', mne, re.M)
    }
    ast_to_enc = {
        _norm_ocaml_ast(m.group(1)): m.group(2).strip()
        for m in re.finditer(
            r'^\s*\|\s*(.+?)\s*->\s*(op 0x[0-9a-f]+(?:;\s*u32 0x[0-9a-f]+l)?|vecop 0x[0-9a-f]+l)\s*$',
            enc, re.M,
        )
    }

    wasm_core_meta = isa_core_meta.WASM_CORE_META
    wasm_means = isa_core_meta.WASM_MEANS
    buckets = {
        'control': [],
        'i32-i64': [],
        'f32-f64': [],
        'memory': [],
        'ref-table': [],
        'simd': [],
    }
    mnem_set = set()
    test_cases = []

    def add_rule(bkey, mnem, from_str, rule_lines):
        if mnem in existing or mnem in mnem_set:
            return
        sig = rule_lines[0][5:].split('=>')[0].strip()
        pat = re.sub(r'\s+', ' ', sig[len(mnem):].strip())
        meta = wasm_core_meta.get((mnem, pat))
        if meta is not None:
            buckets[bkey].extend(meta['says'])
            buckets[bkey].append(f'@from "{from_str}"')
            buckets[bkey].extend(meta['props'])
        else:
            buckets[bkey].append(f'@from "{from_str}"')
            buckets[bkey].extend(wasm_property(rule_lines[0]))
        if rule_lines[0].startswith(f'rule {mnem} a, o'):
            rule_lines.insert(1, f'    w.memarg a, o, {wasm_alignment(mnem)}')
        buckets[bkey].extend(rule_lines)
        ms = wasm_means.get(mnem)
        if ms is not None:
            if '\n' in ms:
                buckets[bkey].append('means')
                buckets[bkey].extend('    ' + line for line in ms.splitlines())
                buckets[bkey].append('end')
            else:
                buckets[bkey].append(f'means {ms}')
        mnem_set.add(mnem)
        test_cases.append((mnem, mnem, bkey))

    # 0. Core control, parametric, variable & memory.size/grow opcodes from encode.ml
    core_zero_ops = [
        ('unreachable', r'\|\s*Unreachable\s*->\s*op 0x([0-9a-f]+)', '§5.4.1 Control Instructions'),
        ('nop', r'\|\s*Nop\s*->\s*op 0x([0-9a-f]+)', '§5.4.1 Control Instructions'),
        ('drop', r'\|\s*Drop\s*->\s*op 0x([0-9a-f]+)', '§5.4.3 Parametric Instructions'),
        ('select', r'\|\s*Select None\s*->\s*op 0x([0-9a-f]+)', '§5.4.3 Parametric Instructions'),
    ]
    for mnem, rx, sec in core_zero_ops:
        op = _find_encode_hex(enc, rx)
        add_rule('control', mnem, f'WebAssembly Core Spec 2.0, {sec} ({mnem}: 0x{op:02X})',
                 [f'rule {mnem} => emit 1, 0x{op:02X}'])
    for mnem, rx in (('block', r'\|\s*Block \(bt, es\)\s*->\s*op 0x([0-9a-f]+)'),
                     ('loop', r'\|\s*Loop \(bt, es\)\s*->\s*op 0x([0-9a-f]+)')):
        op = _find_encode_hex(enc, rx)
        add_rule('control', mnem, f'WebAssembly Core Spec 2.0, §5.4.1 Control Instructions ({mnem}: 0x{op:02X})',
                 [f'rule {mnem} t => emit 1, 0x{op:02X}, t'])
    for mnem, rx, sec in [
        ('br', r'\|\s*Br x\s*->\s*op 0x([0-9a-f]+)', '§5.4.1 Control Instructions'),
        ('br_if', r'\|\s*BrIf x\s*->\s*op 0x([0-9a-f]+)', '§5.4.1 Control Instructions'),
        ('local.get', r'\|\s*LocalGet x\s*->\s*op 0x([0-9a-f]+)', '§5.4.4 Variable Instructions'),
        ('local.set', r'\|\s*LocalSet x\s*->\s*op 0x([0-9a-f]+)', '§5.4.4 Variable Instructions'),
        ('local.tee', r'\|\s*LocalTee x\s*->\s*op 0x([0-9a-f]+)', '§5.4.4 Variable Instructions'),
        ('global.get', r'\|\s*GlobalGet x\s*->\s*op 0x([0-9a-f]+)', '§5.4.4 Variable Instructions'),
        ('global.set', r'\|\s*GlobalSet x\s*->\s*op 0x([0-9a-f]+)', '§5.4.4 Variable Instructions'),
    ]:
        op = _find_encode_hex(enc, rx)
        add_rule('control', mnem, f'WebAssembly Core Spec 2.0, {sec} ({mnem}: 0x{op:02X})',
                 [f'rule {mnem} n', f'    emit 1, 0x{op:02X}', '    uleb n', 'end'])
    op_ci = _find_encode_hex(enc, r'\|\s*CallIndirect \(x, y\)\s*->\s*op 0x([0-9a-f]+)')
    add_rule('control', 'call_indirect', f'WebAssembly Core Spec 2.0, §5.4.1 Control Instructions (call_indirect: 0x{op_ci:02X})',
             ['rule call_indirect ty, tbl', f'    emit 1, 0x{op_ci:02X}', '    uleb ty', '    uleb tbl', 'end'])
    for mnem, rx in (('memory.size', r'\|\s*MemorySize x\s*->\s*op 0x([0-9a-f]+)'),
                     ('memory.grow', r'\|\s*MemoryGrow x\s*->\s*op 0x([0-9a-f]+)')):
        op = _find_encode_hex(enc, rx)
        add_rule('memory', mnem, f'WebAssembly Core Spec 2.0, §5.4.6 Memory Instructions ({mnem}: 0x{op:02X})',
                 [f'rule {mnem} => emit 1, 0x{op:02X}, 0x00'])

    # 1. All zero-immediate opcodes joined via lexer.mll -> mnemonics.ml -> encode.ml
    for mnem, fn in sorted(mnem_to_fn.items()):
        if mnem in existing or mnem in mnem_set:
            continue
        ast = fn_to_ast.get(fn)
        if not ast or ast not in ast_to_enc:
            continue
        rhs = ast_to_enc[ast]
        m_op = re.match(r'^op 0x([0-9a-f]+)$', rhs)
        m_fc = re.match(r'^op 0xfc;\s*u32 0x([0-9a-f]+)l$', rhs)
        m_fd = re.match(r'^vecop 0x([0-9a-f]+)l$', rhs)
        if m_op:
            bs = [int(m_op.group(1), 16)]
            sec = '§5.4.7 Numeric Instructions'
            tag = f'0x{bs[0]:02X}'
        elif m_fc:
            sub = int(m_fc.group(1), 16)
            bs = [0xFC] + _uleb_bytes(sub)
            sec = '§5.4.7 Numeric Instructions (saturating truncation)'
            tag = f'0xFC 0x{sub:02X}'
        elif m_fd:
            sub = int(m_fd.group(1), 16)
            bs = [0xFD] + _uleb_bytes(sub)
            sec = '§5.4.8 Vector Instructions (SIMD v128)'
            tag = f'0xFD 0x{sub:02X}'
        else:
            continue

        if mnem.startswith(('i32.', 'i64.')):
            bkey = 'i32-i64'
        elif mnem.startswith(('f32.', 'f64.')):
            bkey = 'f32-f64'
        elif mnem.startswith('ref.'):
            bkey = 'ref-table'
        else:
            bkey = 'simd'

        byte_list = ', '.join(f'0x{b:02X}' for b in bs)
        add_rule(bkey, mnem, f'WebAssembly Core Spec 2.0, {sec} ({mnem}: {tag})', [f'rule {mnem} => emit 1, {byte_list}'])

    # 2. Integer, floating-point, and v128 constants (opcodes verified against encode.ml)
    op_i32c = _find_encode_hex(enc, r'\|\s*Const \{it = I32 c; _\}\s*->\s*op 0x([0-9a-f]+)')
    op_i64c = _find_encode_hex(enc, r'\|\s*Const \{it = I64 c; _\}\s*->\s*op 0x([0-9a-f]+)')
    op_f32c = _find_encode_hex(enc, r'\|\s*Const \{it = F32 c; _\}\s*->\s*op 0x([0-9a-f]+)')
    op_f64c = _find_encode_hex(enc, r'\|\s*Const \{it = F64 c; _\}\s*->\s*op 0x([0-9a-f]+)')
    op_v128c = _find_encode_hex(enc, r'\|\s*VecConst \{it = V128 c; _\}\s*->\s*vecop 0x([0-9a-f]+)l')
    add_rule('i32-i64', 'i32.const', f'WebAssembly Core Spec 2.0, §5.4.7 Numeric Instructions (i32.const: 0x{op_i32c:02X})',
             ['rule i32.const n', f'    emit 1, 0x{op_i32c:02X}', '    sleb n', 'end'])
    add_rule('i32-i64', 'i64.const', f'WebAssembly Core Spec 2.0, §5.4.7 Numeric Instructions (i64.const: 0x{op_i64c:02X})',
             ['rule i64.const n', f'    emit 1, 0x{op_i64c:02X}', '    sleb64 n', 'end'])
    add_rule('f32-f64', 'f32.const', f'WebAssembly Core Spec 2.0, §5.4.7 Numeric Instructions (f32.const: 0x{op_f32c:02X})',
             ['rule f32.const bits', f'    emit 1, 0x{op_f32c:02X}', '    emit 4, bits', 'end'])
    add_rule('f32-f64', 'f64.const', f'WebAssembly Core Spec 2.0, §5.4.7 Numeric Instructions (f64.const: 0x{op_f64c:02X})',
             ['rule f64.const bits', f'    emit 1, 0x{op_f64c:02X}', '    emit 8, bits', 'end'])
    add_rule('simd', 'v128.const', f'WebAssembly Core Spec 2.0, §5.4.8 Vector Instructions (v128.const: 0xFD 0x{op_v128c:02X})',
             ['rule v128.const lo, hi', f'    emit 1, 0xFD, 0x{op_v128c:02X}', '    emit 8, lo, hi', 'end'])

    # 3. Scalar memory loads & stores (align, offset) extracted from encode.ml
    mem_specs = [
        ('i32.load', r'Load \(x, \(\{ty = I32T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load', r'Load \(x, \(\{ty = I64T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('f32.load', r'Load \(x, \(\{ty = F32T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('f64.load', r'Load \(x, \(\{ty = F64T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.load8_s', r'Load \(x, \(\{ty = I32T; pack = Some \(Pack8, S\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.load8_u', r'Load \(x, \(\{ty = I32T; pack = Some \(Pack8, U\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.load16_s', r'Load \(x, \(\{ty = I32T; pack = Some \(Pack16, S\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.load16_u', r'Load \(x, \(\{ty = I32T; pack = Some \(Pack16, U\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load8_s', r'Load \(x, \(\{ty = I64T; pack = Some \(Pack8, S\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load8_u', r'Load \(x, \(\{ty = I64T; pack = Some \(Pack8, U\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load16_s', r'Load \(x, \(\{ty = I64T; pack = Some \(Pack16, S\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load16_u', r'Load \(x, \(\{ty = I64T; pack = Some \(Pack16, U\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load32_s', r'Load \(x, \(\{ty = I64T; pack = Some \(Pack32, S\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.load32_u', r'Load \(x, \(\{ty = I64T; pack = Some \(Pack32, U\); _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.store', r'Store \(x, \(\{ty = I32T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.store', r'Store \(x, \(\{ty = I64T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('f32.store', r'Store \(x, \(\{ty = F32T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('f64.store', r'Store \(x, \(\{ty = F64T; pack = None; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.store8', r'Store \(x, \(\{ty = I32T; pack = Some Pack8; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i32.store16', r'Store \(x, \(\{ty = I32T; pack = Some Pack16; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.store8', r'Store \(x, \(\{ty = I64T; pack = Some Pack8; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.store16', r'Store \(x, \(\{ty = I64T; pack = Some Pack16; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
        ('i64.store32', r'Store \(x, \(\{ty = I64T; pack = Some Pack32; _\} as mo\)\)\s*->\s*op 0x([0-9a-f]+)'),
    ]
    for mnem, rx in mem_specs:
        op = _find_encode_hex(enc, rx)
        add_rule('memory', mnem, f'WebAssembly Core Spec 2.0, §5.4.6 Memory Instructions ({mnem}: 0x{op:02X})',
                 [f'rule {mnem} a, o', f'    emit 1, 0x{op:02X}', '    uleb a', '    uleb o', 'end'])

    # 4. SIMD v128 memory loads & stores (align, offset) + lane loads/stores (align, offset, lane)
    vmem_specs = [
        ('v128.load', r'VecLoad \(x, \(\{ty = V128T; pack = None; _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load8x8_s', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtLane \(Pack8x8, S\)\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load8x8_u', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtLane \(Pack8x8, U\)\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load16x4_s', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtLane \(Pack16x4, S\)\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load16x4_u', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtLane \(Pack16x4, U\)\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load32x2_s', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtLane \(Pack32x2, S\)\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load32x2_u', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtLane \(Pack32x2, U\)\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load8_splat', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack8, ExtSplat\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load16_splat', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack16, ExtSplat\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load32_splat', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack32, ExtSplat\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load64_splat', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtSplat\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load32_zero', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack32, ExtZero\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load64_zero', r'VecLoad \(x, \(\{ty = V128T; pack = Some \(Pack64, ExtZero\); _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.store', r'VecStore \(x, \(\{ty = V128T; _\} as mo\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
    ]
    for mnem, rx in vmem_specs:
        sub = _find_encode_hex(enc, rx)
        bs = ', '.join(f'0x{b:02X}' for b in ([0xFD] + _uleb_bytes(sub)))
        add_rule('memory', mnem, f'WebAssembly Core Spec 2.0, §5.4.8 Vector Memory ({mnem}: 0xFD 0x{sub:02X})',
                 [f'rule {mnem} a, o', f'    emit 1, {bs}', '    uleb a', '    uleb o', 'end'])

    vlane_mem_specs = [
        ('v128.load8_lane', 16, r'VecLoadLane \(x, \(\{ty = V128T; pack = Pack8; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load16_lane', 8, r'VecLoadLane \(x, \(\{ty = V128T; pack = Pack16; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load32_lane', 4, r'VecLoadLane \(x, \(\{ty = V128T; pack = Pack32; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.load64_lane', 2, r'VecLoadLane \(x, \(\{ty = V128T; pack = Pack64; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.store8_lane', 16, r'VecStoreLane \(x, \(\{ty = V128T; pack = Pack8; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.store16_lane', 8, r'VecStoreLane \(x, \(\{ty = V128T; pack = Pack16; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.store32_lane', 4, r'VecStoreLane \(x, \(\{ty = V128T; pack = Pack32; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('v128.store64_lane', 2, r'VecStoreLane \(x, \(\{ty = V128T; pack = Pack64; _\} as mo\), i\)\s*->\s*vecop 0x([0-9a-f]+)l'),
    ]
    for mnem, maxl, rx in vlane_mem_specs:
        sub = _find_encode_hex(enc, rx)
        bs = ', '.join(f'0x{b:02X}' for b in ([0xFD] + _uleb_bytes(sub)))
        add_rule('memory', mnem, f'WebAssembly Core Spec 2.0, §5.4.8 Vector Lane Memory ({mnem}: 0xFD 0x{sub:02X})',
                 [f'rule {mnem} a, o, lane', '    assert lane >= 0', f'    assert lane < {maxl}',
                  f'    emit 1, {bs}', '    uleb a', '    uleb o', '    emit 1, lane', 'end'])

    # 5. Bulk memory (0xFC)
    op_minit = _find_encode_hex(enc, r'MemoryInit \(x, y\)\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_ddrop = _find_encode_hex(enc, r'DataDrop x\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_mcopy = _find_encode_hex(enc, r'MemoryCopy \(x, y\)\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_mfill = _find_encode_hex(enc, r'MemoryFill x\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    add_rule('memory', 'memory.init', f'WebAssembly Core Spec 2.0, §5.4.6 Bulk Memory (memory.init: 0xFC 0x{op_minit:02X})',
             ['rule memory.init data, mem', f'    emit 1, 0xFC, 0x{op_minit:02X}', '    uleb data', '    uleb mem', 'end'])
    add_rule('memory', 'data.drop', f'WebAssembly Core Spec 2.0, §5.4.6 Bulk Memory (data.drop: 0xFC 0x{op_ddrop:02X})',
             ['rule data.drop data', f'    emit 1, 0xFC, 0x{op_ddrop:02X}', '    uleb data', 'end'])
    add_rule('memory', 'memory.copy', f'WebAssembly Core Spec 2.0, §5.4.6 Bulk Memory (memory.copy: 0xFC 0x{op_mcopy:02X})',
             ['rule memory.copy dst, src', f'    emit 1, 0xFC, 0x{op_mcopy:02X}', '    uleb dst', '    uleb src', 'end'])
    add_rule('memory', 'memory.fill', f'WebAssembly Core Spec 2.0, §5.4.6 Bulk Memory (memory.fill: 0xFC 0x{op_mfill:02X})',
             ['rule memory.fill mem', f'    emit 1, 0xFC, 0x{op_mfill:02X}', '    uleb mem', 'end'])

    # 6. Reference & Table instructions
    op_rnull = _find_encode_hex(enc, r'RefNull t\s*->\s*op 0x([0-9a-f]+)')
    op_risnull = _find_encode_hex(enc, r'RefIsNull\s*->\s*op 0x([0-9a-f]+)')
    op_rfunc = _find_encode_hex(enc, r'RefFunc x\s*->\s*op 0x([0-9a-f]+)')
    op_req = _find_encode_hex(enc, r'RefEq\s*->\s*op 0x([0-9a-f]+)')
    op_rnonnull = _find_encode_hex(enc, r'RefAsNonNull\s*->\s*op 0x([0-9a-f]+)')
    op_rtest = _find_encode_hex(enc, r'RefTest \(NoNull, t\)\s*->\s*op 0xfb;\s*op 0x([0-9a-f]+)')
    op_rcast = _find_encode_hex(enc, r'RefCast \(NoNull, t\)\s*->\s*op 0xfb;\s*op 0x([0-9a-f]+)')
    op_ri31 = _find_encode_hex(enc, r'RefI31\s*->\s*op 0xfb;\s*op 0x([0-9a-f]+)')
    op_tget = _find_encode_hex(enc, r'TableGet x\s*->\s*op 0x([0-9a-f]+)')
    op_tset = _find_encode_hex(enc, r'TableSet x\s*->\s*op 0x([0-9a-f]+)')
    op_tinit = _find_encode_hex(enc, r'TableInit \(x, y\)\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_edrop = _find_encode_hex(enc, r'ElemDrop x\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_tcopy = _find_encode_hex(enc, r'TableCopy \(x, y\)\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_tgrow = _find_encode_hex(enc, r'TableGrow x\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_tsize = _find_encode_hex(enc, r'TableSize x\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    op_tfill = _find_encode_hex(enc, r'TableFill x\s*->\s*op 0xfc;\s*u32 0x([0-9a-f]+)l')
    add_rule('ref-table', 'ref.null', f'WebAssembly Core Spec 2.0, §5.4.2 Reference Instructions (ref.null: 0x{op_rnull:02X})',
             [f'rule ref.null t => emit 1, 0x{op_rnull:02X}, t'])
    add_rule('ref-table', 'ref.is_null', f'WebAssembly Core Spec 2.0, §5.4.2 Reference Instructions (ref.is_null: 0x{op_risnull:02X})',
             [f'rule ref.is_null => emit 1, 0x{op_risnull:02X}'])
    add_rule('ref-table', 'ref.func', f'WebAssembly Core Spec 2.0, §5.4.2 Reference Instructions (ref.func: 0x{op_rfunc:02X})',
             ['rule ref.func x', f'    emit 1, 0x{op_rfunc:02X}', '    uleb x', 'end'])
    add_rule('ref-table', 'ref.eq', f'WebAssembly Core Spec 3.0 (GC), Reference Instructions (ref.eq: 0x{op_req:02X})',
             [f'rule ref.eq => emit 1, 0x{op_req:02X}'])
    add_rule('ref-table', 'ref.as_non_null', f'WebAssembly Core Spec 3.0 (GC), Reference Instructions (ref.as_non_null: 0x{op_rnonnull:02X})',
             [f'rule ref.as_non_null => emit 1, 0x{op_rnonnull:02X}'])
    add_rule('ref-table', 'ref.test', f'WebAssembly Core Spec 3.0 (GC), Reference Instructions (ref.test: 0xFB 0x{op_rtest:02X})',
             [f'rule ref.test t => emit 1, 0xFB, 0x{op_rtest:02X}, t'])
    add_rule('ref-table', 'ref.cast', f'WebAssembly Core Spec 3.0 (GC), Reference Instructions (ref.cast: 0xFB 0x{op_rcast:02X})',
             [f'rule ref.cast t => emit 1, 0xFB, 0x{op_rcast:02X}, t'])
    add_rule('ref-table', 'ref.i31', f'WebAssembly Core Spec 3.0 (GC), Reference Instructions (ref.i31: 0xFB 0x{op_ri31:02X})',
             [f'rule ref.i31 => emit 1, 0xFB, 0x{op_ri31:02X}'])
    add_rule('ref-table', 'table.get', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.get: 0x{op_tget:02X})',
             ['rule table.get x', f'    emit 1, 0x{op_tget:02X}', '    uleb x', 'end'])
    add_rule('ref-table', 'table.set', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.set: 0x{op_tset:02X})',
             ['rule table.set x', f'    emit 1, 0x{op_tset:02X}', '    uleb x', 'end'])
    add_rule('ref-table', 'table.init', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.init: 0xFC 0x{op_tinit:02X})',
             ['rule table.init elem, tbl', f'    emit 1, 0xFC, 0x{op_tinit:02X}', '    uleb elem', '    uleb tbl', 'end'])
    add_rule('ref-table', 'elem.drop', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (elem.drop: 0xFC 0x{op_edrop:02X})',
             ['rule elem.drop elem', f'    emit 1, 0xFC, 0x{op_edrop:02X}', '    uleb elem', 'end'])
    add_rule('ref-table', 'table.copy', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.copy: 0xFC 0x{op_tcopy:02X})',
             ['rule table.copy dst, src', f'    emit 1, 0xFC, 0x{op_tcopy:02X}', '    uleb dst', '    uleb src', 'end'])
    add_rule('ref-table', 'table.grow', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.grow: 0xFC 0x{op_tgrow:02X})',
             ['rule table.grow tbl', f'    emit 1, 0xFC, 0x{op_tgrow:02X}', '    uleb tbl', 'end'])
    add_rule('ref-table', 'table.size', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.size: 0xFC 0x{op_tsize:02X})',
             ['rule table.size tbl', f'    emit 1, 0xFC, 0x{op_tsize:02X}', '    uleb tbl', 'end'])
    add_rule('ref-table', 'table.fill', f'WebAssembly Core Spec 2.0, §5.4.5 Table Instructions (table.fill: 0xFC 0x{op_tfill:02X})',
             ['rule table.fill tbl', f'    emit 1, 0xFC, 0x{op_tfill:02X}', '    uleb tbl', 'end'])

    # 7. SIMD lane extract/replace + i8x16.shuffle
    lane_specs = [
        ('i8x16.extract_lane_s', 16, r'VecExtract \(V128 \(I8x16 V128Op\.\(Extract \(i, S\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i8x16.extract_lane_u', 16, r'VecExtract \(V128 \(I8x16 V128Op\.\(Extract \(i, U\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i8x16.replace_lane', 16, r'VecReplace \(V128 \(I8x16 V128Op\.\(Replace i\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i16x8.extract_lane_s', 8, r'VecExtract \(V128 \(I16x8 V128Op\.\(Extract \(i, S\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i16x8.extract_lane_u', 8, r'VecExtract \(V128 \(I16x8 V128Op\.\(Extract \(i, U\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i16x8.replace_lane', 8, r'VecReplace \(V128 \(I16x8 V128Op\.\(Replace i\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i32x4.extract_lane', 4, r'VecExtract \(V128 \(I32x4 V128Op\.\(Extract \(i, \(\)\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i32x4.replace_lane', 4, r'VecReplace \(V128 \(I32x4 V128Op\.\(Replace i\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i64x2.extract_lane', 2, r'VecExtract \(V128 \(I64x2 V128Op\.\(Extract \(i, \(\)\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('i64x2.replace_lane', 2, r'VecReplace \(V128 \(I64x2 V128Op\.\(Replace i\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('f32x4.extract_lane', 4, r'VecExtract \(V128 \(F32x4 V128Op\.\(Extract \(i, \(\)\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('f32x4.replace_lane', 4, r'VecReplace \(V128 \(F32x4 V128Op\.\(Replace i\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('f64x2.extract_lane', 2, r'VecExtract \(V128 \(F64x2 V128Op\.\(Extract \(i, \(\)\)\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
        ('f64x2.replace_lane', 2, r'VecReplace \(V128 \(F64x2 V128Op\.\(Replace i\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l'),
    ]
    for mnem, maxl, rx in lane_specs:
        sub = _find_encode_hex(enc, rx)
        bs = ', '.join(f'0x{b:02X}' for b in ([0xFD] + _uleb_bytes(sub)))
        add_rule('simd', mnem, f'WebAssembly Core Spec 2.0, §5.4.8 Vector Lane ({mnem}: 0xFD 0x{sub:02X})',
                 [f'rule {mnem} lane', '    assert lane >= 0', f'    assert lane < {maxl}',
                  f'    emit 1, {bs}, lane', 'end'])

    op_shuf = _find_encode_hex(enc, r'VecBinary \(V128 \(I8x16 \(V128Op\.Shuffle is\)\)\)\s*->\s*vecop 0x([0-9a-f]+)l')
    add_rule('simd', 'i8x16.shuffle', f'WebAssembly Core Spec 2.0, §5.4.8 Vector Shuffle (i8x16.shuffle: 0xFD 0x{op_shuf:02X})',
             ['rule i8x16.shuffle l0, l1, l2, l3, l4, l5, l6, l7, l8, l9, l10, l11, l12, l13, l14, l15',
              *[f'    assert (l{i} >= 0) & (l{i} < 32), "shuffle lane must be 0..31"' for i in range(16)],
              f'    emit 1, 0xFD, 0x{op_shuf:02X}, l0, l1, l2, l3, l4, l5, l6, l7, l8, l9, l10, l11, l12, l13, l14, l15', 'end'])

    out = [
        '; gen/wasm-ext.fi – Auto-generated WebAssembly 2.0 numeric, memory, table, reference & SIMD v128 opcodes.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/WebAssembly/spec (vendored in third_party/isa-specs/wasm/)',
        '; Generator: python3 tools/gen_isa_rules.py wasm',
        '; Layer:     native target rules (WebAssembly 2.0 binary opcodes), included by `lib/wasm.fi`.',
        '; Note:      never shadows hand-written rules in `lib/wasm.fi` (byte identity preserved).',
        '',
    ]
    for key, title in (
        ('control', 'Control, Parametric & Variable Instructions'),
        ('i32-i64', 'i32 / i64 Constants, Arithmetic, Comparisons, Sign-Extension & Truncation'),
        ('f32-f64', 'f32 / f64 Floating-Point Constants, Arithmetic, Comparisons & Conversions'),
        ('memory', 'Memory, Bulk Memory & SIMD v128 Load/Store Instructions'),
        ('ref-table', 'Reference & Table Instructions'),
        ('simd', 'Vector SIMD v128 Instructions (0xFD prefix)'),
    ):
        if buckets[key]:
            out.append(f'; ---- {title} ----')
            out.append('')
            out.extend(buckets[key])
            out.append('')

    return gen_runtime_properties.vm_properties('\n'.join(out), 'wasm'), len(mnem_set), len(mnem_set), test_cases


# ============================================================================
# 5. Linux eBPF generator (RFC 9669 BPF ISA)
# ============================================================================

def ebpf_property(rule):
    """Pack the independent RFC 9669 class, operation, source and offset fields."""
    op, *args = rule[5:].split('=>')[0].strip().split()
    stem = op.removesuffix('32')
    form = ' '.join(args)
    source = 's:reg' in form
    inputs, guards, setup = [], [], []
    dst = src = off = imm = '0'
    if ':reg' in form:
        inputs.append('rd:u8')
        guards.append('@assume rd < 10')
        setup.append('@when let .d : reg = rd')
        dst = 'old(rd)'
    if source or op.startswith('ldx'):
        inputs.append('rs:u8')
        guards.append('@assume rs < 11')
        setup.append('@when let .s : reg = rs')
        src = 'old(rs)'
    if ' v' in form or op == 'call':
        inputs.append('k:u32')
        imm = '(old(k) ^ 0x80000000)'
    if '[' in form or op.startswith('j'):
        if op == 'ja32':
            inputs.append('dist:u32')
            imm = '(old(dist) ^ 0x80000000)'
            target = '$ + 8 + (dist - 2147483648) * 8'
        else:
            inputs.append('dist:u16')
            off = '(old(dist) ^ 32768)'
            target = '$ + 8 + (dist - 32768) * 8'
    alu = 'add sub mul div or and lsh rsh neg mod xor mov arsh'.split()
    jumps = 'ja jeq jgt jge jset jne jsgt jsge call exit jlt jle jslt jsle'.split()
    value = '.s' if source else 'k - 2147483648'
    if stem in jumps:
        opcode = 16*jumps.index(stem) + (6 if op.endswith('32') else 5) + 8*source
        if stem in ('call', 'exit'):
            operands = '' if stem == 'exit' else value
        else:
            operands = target if stem == 'ja' else f'.d, {value}, {target}'
    elif '[' in form:
        size = {'w': 0, 'h': 8, 'b': 16, 'dw': 24}
        if op.startswith('atomic.'):
            opcode = 0xdb
            imm = str({'add': 0, 'or': 64, 'and': 80, 'xor': 160, 'xchg': 225, 'cmpxchg': 241}[op[7:]])
        elif op.startswith('ldxs'):
            opcode = 0x81 + size[op[4:]]
        else:
            prefix = 'ldx' if op.startswith('ldx') else 'stx' if source else 'st'
            opcode = {'ldx': 0x61, 'st': 0x62, 'stx': 0x63}[prefix] + size[op[len(prefix):]]
        operands = '.d, [.s + (dist - 32768)]' if op.startswith('ldx') else f'[.d + (dist - 32768)], {value}'
    elif op.startswith(('le', 'be', 'bswap')):
        opcode = {'le': 0xd4, 'be': 0xdc, 'bswap': 0xd7}[op[:-2]]
        operands, imm = '.d', op[-2:]
    else:
        code = {'sdiv': 'div', 'smod': 'mod', 'movsx': 'mov'}.get(stem, stem)
        opcode = 16*alu.index(code) + (4 if op.endswith('32') else 7) + 8*source
        operands = '.d' if code == 'neg' else f'.d, {value}'
        if stem in ('sdiv', 'smod'):
            off = '1'
        if stem == 'movsx':
            guards.append('@operand width in 8, 16' + (', 32' if op == 'movsx' else ''))
            operands += ', width'
            off = 'width'
    name = op.replace('.', '_') + ('_reg' if source else '')
    return [f'@property fields_{name} bytes', *(['@given ' + ', '.join(inputs)] if inputs else []),
            *guards, *setup, f'@when {op} {operands}'.rstrip(), '@ensure size == 8',
            f'@ensure byte(0) == {opcode:#x}', f'@ensure byte(1) == {dst} | ({src} << 4)',
            f'@ensure word(0) >> 16 == {off}', f'@ensure word(4) == {imm}']


@checked_immediates('bpf')
def generate_ebpf(cache_dir=None, online=False):
    """Generate RFC 9669 eBPF instructions (`lib/gen/ebpf-ext.fi`) from vendored rfc9669.json."""
    spec = json.loads(read_spec('ebpf/rfc9669.json', '', None, online=False).decode('utf-8'))
    existing = existing_handwritten_heads(os.path.join(LIB_DIR, 'ebpf.fi'))
    ebpf_core_meta = isa_core_meta.EBPF_CORE_META
    out = [
        '; gen/ebpf-ext.fi – Auto-generated Linux eBPF (RFC 9669) instruction encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    RFC 9669 (vendored in third_party/isa-specs/ebpf/rfc9669.json)',
        '; Generator: python3 tools/gen_isa_rules.py ebpf',
        '; Layer:     native eBPF ISA rules, included by `lib/ebpf.fi`.',
        '; Note:      never shadows hand-written helpers/lddw in `lib/ebpf.fi` (byte identity preserved).',
        '',
    ]
    mnem_set = set()
    rules = 0
    tests = []

    def emit_rule(mnem, from_str, rule_lines, test_pairs):
        nonlocal rules
        if mnem in existing:
            return
        sig = rule_lines[0][5:].split('=>')[0].strip()
        pat = re.sub(r'\s+', ' ', sig[len(mnem):].strip())
        meta = ebpf_core_meta.get((mnem, pat))
        if meta is not None:
            out.extend(meta.get('says', []))
        out.append(f'@from "{from_str}"')
        if meta is not None:
            out.extend(meta.get('props', []))
            if meta.get('cost'):
                out.append(meta['cost'])
        out.extend(rule_lines)
        if meta is not None and meta.get('means'):
            ms = meta['means']
            if '\n' in ms:
                out.append('means')
                out.extend('    ' + l for l in ms.splitlines())
                out.append('end')
            else:
                out.append(f'means {ms}')
        mnem_set.add(mnem)
        rules += 1
        tests.extend(test_pairs)

    # 1. 64-bit ALU (RFC 9669 §4.1)
    out.append('; ---- 64-bit ALU (RFC 9669 §4.1) ----')
    out.append('')
    for mnem, op_k_s, op_x_s, gas_op, off in spec['alu64_bin']:
        op_k, op_x = int(op_k_s, 16), int(op_x_s, 16)
        sfx = f', off={off}' if off else ''
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions ({mnem.upper()}64 imm: 0x{op_k:02X}{sfx})',
                  [f'rule {mnem} d:reg, v => bpf.insn 0x{op_k:02X}, d, 0, {off}, v'],
                  [(f'{mnem} r1, 7', f'r1 {gas_op} 7', 'alu64')])
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions ({mnem.upper()}64 reg: 0x{op_x:02X}{sfx})',
                  [f'rule {mnem} d:reg, s:reg => bpf.insn 0x{op_x:02X}, d, s, {off}, 0'],
                  [(f'{mnem} r1, r2', f'r1 {gas_op} r2', 'alu64')])
    for mnem, op_s, gas_op in spec['alu64_unary']:
        op = int(op_s, 16)
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions ({mnem.upper()}64: 0x{op:02X})',
                  [f'rule {mnem} d:reg => bpf.insn 0x{op:02X}, d, 0, 0, 0'],
                  [(f'{mnem} r1', f'r1 = {gas_op}r1', 'alu64')])
    for mnem, op_s, widths in spec['alu64_movsx']:
        op = int(op_s, 16)
        cond = ' | '.join(f'(bits == {w})' for w in widths)
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions (MOVSX64: 0x{op:02X}, off={"/".join(map(str, widths))})',
                  [f'rule {mnem} d:reg, s:reg, bits',
                   f'    assert {cond}',
                   f'    bpf.insn 0x{op:02X}, d, s, bits, 0',
                   'end'],
                  [(f'{mnem} r1, r2, 8', 'r1 = (s8) r2', 'alu64')])
    out.append('')

    # 2. 32-bit ALU (RFC 9669 §4.1)
    out.append('; ---- 32-bit ALU (RFC 9669 §4.1) ----')
    out.append('')
    for mnem, op_k_s, op_x_s, gas_op, off in spec['alu32_bin']:
        op_k, op_x = int(op_k_s, 16), int(op_x_s, 16)
        sfx = f', off={off}' if off else ''
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions ({mnem.upper()} imm: 0x{op_k:02X}{sfx})',
                  [f'rule {mnem} d:reg, v => bpf.insn 0x{op_k:02X}, d, 0, {off}, v'],
                  [(f'{mnem} r1, 7', f'w1 {gas_op} 7', 'alu32')])
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions ({mnem.upper()} reg: 0x{op_x:02X}{sfx})',
                  [f'rule {mnem} d:reg, s:reg => bpf.insn 0x{op_x:02X}, d, s, {off}, 0'],
                  [(f'{mnem} r1, r2', f'w1 {gas_op} w2', 'alu32')])
    for mnem, op_s, gas_op in spec['alu32_unary']:
        op = int(op_s, 16)
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions ({mnem.upper()}: 0x{op:02X})',
                  [f'rule {mnem} d:reg => bpf.insn 0x{op:02X}, d, 0, 0, 0'],
                  [(f'{mnem} r1', f'w1 = {gas_op}w1', 'alu32')])
    for mnem, op_s, widths in spec['alu32_movsx']:
        op = int(op_s, 16)
        cond = ' | '.join(f'(bits == {w})' for w in widths)
        emit_rule(mnem, f'RFC 9669, §4.1 Arithmetic Instructions (MOVSX32: 0x{op:02X}, off={"/".join(map(str, widths))})',
                  [f'rule {mnem} d:reg, s:reg, bits',
                   f'    assert {cond}',
                   f'    bpf.insn 0x{op:02X}, d, s, bits, 0',
                   'end'],
                  [(f'{mnem} r1, r2, 8', 'w1 = (s8) w2', 'alu32')])
    out.append('')

    # 3. Byte Swap (RFC 9669 §4.2)
    out.append('; ---- Byte Swap Instructions (RFC 9669 §4.2) ----')
    out.append('')
    for pfx, op_s, widths in spec['byteswap']:
        op = int(op_s, 16)
        for bits in widths:
            mnem = f'{pfx}{bits}'
            emit_rule(mnem, f'RFC 9669, §4.2 Byte Swap Instructions ({mnem.upper()}: 0x{op:02X}, imm={bits})',
                      [f'rule {mnem} d:reg => bpf.insn 0x{op:02X}, d, 0, 0, {bits}'],
                      [(f'{mnem} r1', f'r1 = {mnem} r1', 'byteswap')])
    out.append('')

    # 4. Jump, Call & Exit Instructions (RFC 9669 §4.3)
    out.append('; ---- 64-bit & 32-bit Jump, Call & Exit Instructions (RFC 9669 §4.3) ----')
    out.append('')
    op_ja = int(spec['jmp_special']['ja'], 16)
    emit_rule('ja', f'RFC 9669, §4.3 Jump Instructions (JA: 0x{op_ja:02X})',
              [f'rule ja t => bpf.jcc 0x{op_ja:02X}, 0, 0, 0, t'],
              [('ja $+8', 'goto +0', 'jmp64')])
    for mnem, op_k_s, op_x_s, gas_op in spec['jmp64_cond']:
        op_k, op_x = int(op_k_s, 16), int(op_x_s, 16)
        emit_rule(mnem, f'RFC 9669, §4.3 Jump Instructions ({mnem.upper()} imm: 0x{op_k:02X})',
                  [f'rule {mnem} d:reg, v, t => bpf.jcc 0x{op_k:02X}, d, 0, v, t'],
                  [(f'{mnem} r1, 7, $+8', f'if r1 {gas_op} 7 goto +0', 'jmp64')])
        emit_rule(mnem, f'RFC 9669, §4.3 Jump Instructions ({mnem.upper()} reg: 0x{op_x:02X})',
                  [f'rule {mnem} d:reg, s:reg, t => bpf.jcc 0x{op_x:02X}, d, s, 0, t'],
                  [(f'{mnem} r1, r2, $+8', f'if r1 {gas_op} r2 goto +0', 'jmp64')])
    op_call = int(spec['jmp_special']['call'], 16)
    emit_rule('call', f'RFC 9669, §4.3 Helper Call (CALL: 0x{op_call:02X})',
              [f'rule call id => bpf.insn 0x{op_call:02X}, 0, 0, 0, id'],
              [('call 1', 'call 1', 'jmp64')])
    op_exit = int(spec['jmp_special']['exit'], 16)
    emit_rule('exit', f'RFC 9669, §4.3 Program Exit (EXIT: 0x{op_exit:02X})',
              [f'rule exit => bpf.insn 0x{op_exit:02X}, 0, 0, 0, 0'],
              [('exit', 'exit', 'jmp64')])
    op_ja32 = int(spec['jmp_special']['ja32'], 16)
    emit_rule('ja32', f'RFC 9669, §4.3 Jump Instructions (JA32: 0x{op_ja32:02X}, 32-bit imm offset)',
              ['rule ja32 t',
               '    let .d = t - ($ + 8)',
               '    assert (.d & 7) == 0',
               f'    bpf.insn 0x{op_ja32:02X}, 0, 0, 0, .d >> 3',
               'end'],
              [('ja32 $+8', 'gotol +0', 'jmp32')])
    for mnem, op_k_s, op_x_s, gas_op in spec['jmp32_cond']:
        op_k, op_x = int(op_k_s, 16), int(op_x_s, 16)
        emit_rule(mnem, f'RFC 9669, §4.3 Jump Instructions ({mnem.upper()} imm: 0x{op_k:02X})',
                  [f'rule {mnem} d:reg, v, t => bpf.jcc 0x{op_k:02X}, d, 0, v, t'],
                  [(f'{mnem} r1, 7, $+8', f'if w1 {gas_op} 7 goto +0', 'jmp32')])
        emit_rule(mnem, f'RFC 9669, §4.3 Jump Instructions ({mnem.upper()} reg: 0x{op_x:02X})',
                  [f'rule {mnem} d:reg, s:reg, t => bpf.jcc 0x{op_x:02X}, d, s, 0, t'],
                  [(f'{mnem} r1, r2, $+8', f'if w1 {gas_op} w2 goto +0', 'jmp32')])
    out.append('')

    # 5. Loads & Stores (RFC 9669 §5.1–5.2)
    out.append('; ---- Loads & Stores (RFC 9669 §5.1–5.2) ----')
    out.append('')
    for mnem, op_s, cty in spec['ldx']:
        op = int(op_s, 16)
        emit_rule(mnem, f'RFC 9669, §5.1 Regular Load and Store Operations ({mnem.upper()}: 0x{op:02X})',
                  [f'rule {mnem} d:reg, [b:reg + o] => bpf.insn 0x{op:02X}, d, b, o, 0'],
                  [(f'{mnem} r1, [r2 + 8]', f'r1 = *({cty} *)(r2 + 8)', 'load-store')])
    for mnem, op_s, cty in spec['stx']:
        op = int(op_s, 16)
        emit_rule(mnem, f'RFC 9669, §5.1 Regular Load and Store Operations ({mnem.upper()}: 0x{op:02X})',
                  [f'rule {mnem} [b:reg + o], s:reg => bpf.insn 0x{op:02X}, b, s, o, 0'],
                  [(f'{mnem} [r1 + 8], r2', f'*({cty} *)(r1 + 8) = r2', 'load-store')])
    for mnem, op_s, cty in spec['st']:
        op = int(op_s, 16)
        emit_rule(mnem, f'RFC 9669, §5.1 Regular Load and Store Operations ({mnem.upper()}: 0x{op:02X})',
                  [f'rule {mnem} [b:reg + o], v => bpf.insn 0x{op:02X}, b, 0, o, v'],
                  [(f'{mnem} [r1 + 8], 7', f'*({cty} *)(r1 + 8) = 7', 'load-store')])
    for mnem, op_s, cty in spec['ldxs']:
        op = int(op_s, 16)
        emit_rule(mnem, f'RFC 9669, §5.2 Sign-Extension Load Operations ({mnem.upper()}: 0x{op:02X})',
                  [f'rule {mnem} d:reg, [b:reg + o] => bpf.insn 0x{op:02X}, d, b, o, 0'],
                  [(f'{mnem} r1, [r2 + 8]', f'r1 = *({cty} *)(r2 + 8)', 'load-store')])
    out.append('')

    # 6. 64-bit Atomic Operations (RFC 9669 §5.3)
    out.append('; ---- 64-bit Atomic Operations (RFC 9669 §5.3, BPF_ATOMIC | BPF_DW | BPF_STX = 0xDB) ----')
    out.append('')
    for mnem, imm_op_s, gas_s in spec['atomic64']:
        imm_op = int(imm_op_s, 16)
        emit_rule(mnem, f'RFC 9669, §5.3 Atomic Operations ({mnem}: 0xDB, imm=0x{imm_op:02X})',
                  [f'rule {mnem} [b:reg + o], s:reg => bpf.insn 0xDB, b, s, o, 0x{imm_op:02X}'],
                  [(f'{mnem} [r1 + 8], r2', gas_s, 'atomic')])
    out.append('')

    annotated = []
    for line in out:
        if line.startswith('rule '):
            sig = line[5:].split('=>')[0].strip()
            parts = sig.split(None, 1)
            key = (parts[0], re.sub(r'\s+', ' ', parts[1].strip()) if len(parts) > 1 else '')
            if key not in ebpf_core_meta:
                annotated.extend(ebpf_property(line))
        annotated.append(line)
    return gen_runtime_properties.vm_properties('\n'.join(annotated), 'ebpf'), len(mnem_set), rules, tests


# ============================================================================
# 6. SPIR-V Core Grammar generator (from KhronosGroup/SPIRV-Headers)
# ============================================================================

SPIRV_GRAMMAR_URL = 'https://raw.githubusercontent.com/KhronosGroup/SPIRV-Headers/main/include/spirv/unified1/spirv.core.grammar.json'


def generate_spirv(cache_dir=None, online=False):
    """Generate fixed-word-count SPIR-V core instructions (`lib/gen/spirv-ext.fi`) from Khronos JSON grammar."""
    raw = read_spec(
        'spirv/spirv.core.grammar.json',
        SPIRV_GRAMMAR_URL,
        os.path.join(cache_dir, 'spirv', 'spirv.core.grammar.json') if cache_dir else None,
        online=online,
    )
    grammar = json.loads(raw.decode('utf-8'))
    spec_doc = json.load(open(os.path.join(ROOT, 'docs', 'isa', 'spirv.json'), encoding='utf-8'))
    spec_mnems = {m for fam in spec_doc['families'] for m in fam['instructions']}

    buckets = {}
    seen = set()
    rules = 0
    tests = []

    for ins in grammar['instructions']:
        opname = ins['opname']
        opcode = ins['opcode']
        cls = ins.get('class', '')
        if opname not in spec_mnems or opname in seen:
            continue
        if cls in ('@exclude', 'Reserved'):
            continue
        ops = ins.get('operands', [])
        ok = True
        pnames = []
        for idx, o in enumerate(ops):
            q = o.get('quantifier')
            if q == '?':
                continue
            if q == '*':
                ok = False
                break
            kind = o['kind']
            if kind in ('LiteralString', 'LiteralContextDependentNumber', 'LiteralExtInstInteger', 'LiteralSpecConstantOpInteger') or kind.startswith('Pair'):
                ok = False
                break
            if kind == 'IdResultType':
                pnames.append('ty')
            elif kind == 'IdResult':
                pnames.append('id')
            else:
                pnames.append(f'o{idx}')
        if not ok:
            continue
        seen.add(opname)
        wc = 1 + len(pnames)
        head_word = f'({wc} << 16) | {opcode}'
        sec = buckets.setdefault(cls or 'Core', [])
        sec.append(f'@from "Khronos SPIR-V Unified Spec, §3.42 {cls or "Core"} ({opname}: opcode {opcode})"')
        sec.append(f'@property record_{opname} bytes')
        args = [f'n{i}' for i in range(len(pnames))]
        if args:
            sec.append('@given ' + ', '.join(f'{n}:u32' for n in args))
        sec += [('@when ' + opname + ' ' + ', '.join(args)).rstrip(),
                f'@ensure size == {wc * 4}',
                f'@ensure word(0) == ({wc} << 16) | spirv_opcode("{opname}")']
        sec.extend(f'@ensure word({4*(i+1)}) == old({n})' for i, n in enumerate(args))
        if pnames:
            pat = ', '.join(pnames)
            sec.append(f'rule {opname} {pat} => emit 4, {head_word}, {pat}')
            sample = f'{opname} ' + ', '.join(str(i + 1) for i in range(len(pnames)))
        else:
            sec.append(f'rule {opname} => emit 4, {head_word}')
            sample = opname
        rules += 1
        tests.append((sample, opcode, wc))

    out = [
        '; gen/spirv-ext.fi – Auto-generated Khronos SPIR-V fixed-word-count core instruction encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/KhronosGroup/SPIRV-Headers (vendored in third_party/isa-specs/spirv/)',
        '; Generator: python3 tools/gen_isa_rules.py spirv',
        '; Layer:     opt-in raw SPIR-V binary word-stream rules (`emit 4, (wc << 16) | opcode, ...`).',
        ';            Include after `lib/spirv.fi` for direct SPIR-V instruction emission.',
        '',
    ]
    for cls in sorted(buckets.keys()):
        out.append(f'; ---- {cls} ----')
        out.append('')
        out.extend(buckets[cls])
        out.append('')

    return gen_runtime_properties.vm_properties('\n'.join(out), 'spirv'), len(seen), rules, tests


# ============================================================================
# 7. Apple Metal AIR / LLVM 13.0.1 Bitcode generator (from LLVM Instruction.def & LLVMBitCodes.h)
# ============================================================================

AIR_INST_URL = 'https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-13.0.1/llvm/include/llvm/IR/Instruction.def'
AIR_BC_URL = 'https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-13.0.1/llvm/include/llvm/Bitcode/LLVMBitCodes.h'


def air_property(op):
    # LLVM 13 bitcode records use backwards SSA distances, except for the
    # signed PHI operands. Vary the next value across VBR group boundaries.
    casts = 'trunc zext sext fptoui fptosi uitofp sitofp fptrunc fpext ptrtoint inttoptr bitcast addrspacecast'.split()
    alu = 'add sub mul udiv sdiv urem srem shl lshr ashr and or xor'.split()
    if op in casts:
        ty = {'trunc': 8, 'uitofp': 3, 'sitofp': 3, 'inttoptr': 4, 'bitcast': 3}.get(op, 1)
        args, record = f'.out, 35, {ty}', f'3, 3, A, {ty}, {casts.index(op)}'
    elif op in alu or op in ('fadd', 'fsub', 'fmul', 'fdiv', 'frem'):
        code = {'fdiv': 4, 'frem': 6}.get(op)
        if code is None:
            code = alu.index(op.removeprefix('f'))
        args, record = '.out, 35, 36', f'2, 3, A, B, {code}'
    else:
        args, record = {
            'icmp': ('.out, 32, 35, 36', '28, 3, A, B, 32'),
            'fcmp': ('.out, 4, 35, 36', '28, 3, A, B, 4'),
            'fneg': ('.out, 35', '56, 2, A, 0'),
            'select': ('.out, 37, 35, 36', '29, 3, A, B, C'),
            'guard': ('37', '11, 3, 1, 299, C'),
            'br': ('n', '11, 1, old(n)'),
            'cbr': ('37, n, n + 1', '11, 3, old(n), old(n)+1, C'),
            'phi': ('.out, air.i32, 35, 1, 36, 2', '16, 5, 1, 2 * A, 1, 2 * B, 2'),
            'load': ('.out, 34, 35', '3, 3, A, 2, 1, 43, 4, 0, 1, A+2, 1, 20, 4, 1, 1, 3, 0'),
            'store': ('34, 35, 36', '3, 3, A, 2, 1, 43, 4, 0, 1, A+2, 1, 44, 4, 1, B+2, 3, 0'),
            'ret': ('', '10, 0'), 'unreachable': ('', '15, 0'),
            'fence': ('5, 1', '36, 2, 5, 1'),
            'freeze': ('.out, 35, 1', '58, 1, A'),
            'extractelement': ('.out, 35, 36, 1', '6, 2, A, B'),
            'insertelement': ('.out, 35, 36, 37, 1', '7, 3, A, B, C'),
            'shufflevector': ('.out, 35, 36, 37, 1', '8, 3, A, B, C'),
            'extractvalue': ('.out, 35, n, 1', '26, 2, A, old(n)'),
            'insertvalue': ('.out, 35, 36, n, 1', '27, 3, A, B, old(n)'),
            'alloca': ('.out, 1, 1, n, 4', '19, 4, 1, 1, old(n), 4'),
            'getelementptr': ('.out, 1, 1, 34, 35', '43, 4, 1, 1, A+1, A'),
            'atomicrmw': ('.out, 34, 35, 1, 0, 5, 1, 1', '59, 6, A+1, A, 1, 0, 5, 1'),
            'cmpxchg': ('.out, 34, 35, 36, 0, 5, 1, 1', '46, 6, A+1, A, B, 0, 5, 1'),
        }[op]
    lines = [f'@property bitcode_{op} bytes']
    if op not in ('ret', 'unreachable', 'fence'):
        lines += ['@given n:u8', '@when ghost air_state[1] = 64 + n']
    lines += ['@when ghost air_bc[0] = 0', '@when ghost air_bc[1] = 0', '@when ghost air_bc[3] = $',
              '@when ghost air_state[2] = 2', '@when ghost air_state[4] = 0']
    if 'A' in record or 'B' in record:
        ty = 'air.f32' if op in ('fadd', 'fsub', 'fmul', 'fdiv', 'frem', 'fcmp', 'fneg', 'fptosi', 'fptoui', 'fptrunc', 'fpext') else 'air.i32'
        lines += [f'@when ghost air_value_type[35] = {ty}', f'@when ghost air_value_type[36] = {ty}']
    if 'C' in record:
        lines.append('@when ghost air_value_type[37] = air.i1')
    if op in ('br', 'cbr', 'guard', 'phi'):
        lines += ['@when ghost air_summary[1] = 300', '@when ghost air_state[5] = 1']
    if op == 'phi':
        lines += ['@when ghost air_summary[2] = 320', '@when ghost air_state[8] = 1']
    if op in ('load', 'store', 'getelementptr', 'atomicrmw', 'cmpxchg'):
        lines += ['@when ghost air_state[0] = 1', '@when ghost air_value_type[34] = 4',
                  '@when ghost air_arg_access[0] = air.read_write']
    for i, name in enumerate('ABC'):
        record = record.replace(name, f'(old(n)+{29-i})')
    return lines + [f'@when air.{op} {args}'.rstrip(), '@when air.bc.align',
                    f'@ensure air_records({record}) == 1']


def generate_air(cache_dir=None, online=False):
    """Generate remaining GPU-relevant LLVM 13.0.1 / Metal AIR 2.5 bitcode rules (`lib/gen/air-ext.fi`)."""
    bc_hdr = read_spec(
        'air/LLVMBitCodes.h', AIR_BC_URL,
        os.path.join(cache_dir, 'air', 'LLVMBitCodes.h') if cache_dir else None,
        online=online,
    ).decode('utf-8')
    inst_def = read_spec(
        'air/Instruction.def', AIR_INST_URL,
        os.path.join(cache_dir, 'air', 'Instruction.def') if cache_dir else None,
        online=online,
    ).decode('utf-8')

    def find_enum(name):
        m = re.search(rf'\b{name}\s*=\s*(\d+)', bc_hdr)
        assert m, f'enum {name} not found in LLVMBitCodes.h'
        return int(m.group(1))

    # Verify instruction names exist in vendored Instruction.def
    def_ops = {m.group(1).lower() for m in re.finditer(r'HANDLE_[A-Z_]+_INST\s*\(\s*\d+\s*,\s*(\w+)\s*,\s*\w+\s*\)', inst_def)}
    cast_names = [
        'trunc', 'zext', 'sext', 'fptoui', 'fptosi', 'uitofp', 'sitofp',
        'fptrunc', 'fpext', 'ptrtoint', 'inttoptr', 'bitcast', 'addrspacecast',
    ]
    fc_cast = find_enum('FUNC_CODE_INST_CAST')
    fc_unop = find_enum('FUNC_CODE_INST_UNOP')
    fc_cmp2 = find_enum('FUNC_CODE_INST_CMP2')
    fc_unreach = find_enum('FUNC_CODE_INST_UNREACHABLE')
    fc_fence = find_enum('FUNC_CODE_INST_FENCE')
    fc_extelt = find_enum('FUNC_CODE_INST_EXTRACTELT')
    fc_inselt = find_enum('FUNC_CODE_INST_INSERTELT')
    fc_shuf = find_enum('FUNC_CODE_INST_SHUFFLEVEC')
    fc_extval = find_enum('FUNC_CODE_INST_EXTRACTVAL')
    fc_insval = find_enum('FUNC_CODE_INST_INSERTVAL')
    fc_alloca = find_enum('FUNC_CODE_INST_ALLOCA')
    fc_gep = find_enum('FUNC_CODE_INST_GEP')
    fc_cmpxchg = find_enum('FUNC_CODE_INST_CMPXCHG')
    fc_atomic = find_enum('FUNC_CODE_INST_ATOMICRMW')
    fc_freeze = find_enum('FUNC_CODE_INST_FREEZE')
    unop_fneg = find_enum('UNOP_FNEG')

    out = [
        '; gen/air-ext.fi – Auto-generated Apple Metal AIR 2.5 / LLVM 13.0.1 GPU bitcode instruction rules.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/llvm/llvm-project (llvmorg-13.0.1, vendored in third_party/isa-specs/air/)',
        '; Generator: python3 tools/gen_isa_rules.py air',
        '; Layer:     opt-in GPU-relevant LLVM IR bitcode rules (`air.bc.rec`); include after `lib/air.fi`.',
        '',
        '; ---- Floating-point FCmp predicates (LLVM LangRef fcmp) ----',
        '',
        'let air.fcmp.oeq = 1',
        'let air.fcmp.ogt = 2',
        'let air.fcmp.oge = 3',
        'let air.fcmp.olt = 4',
        'let air.fcmp.ole = 5',
        'let air.fcmp.one = 6',
        'let air.fcmp.ord = 7',
        'let air.fcmp.uno = 8',
        'let air.fcmp.ueq = 9',
        'let air.fcmp.ugt = 10',
        'let air.fcmp.uge = 11',
        'let air.fcmp.ult = 12',
        'let air.fcmp.ule = 13',
        'let air.fcmp.une = 14',
        '',
        '; ---- Unary & Floating-Point Compare (LLVMBitCodes.h) ----',
        '',
        f'@from "LLVM Language Reference, fneg Instruction; LLVMBitCodes.h (FUNC_CODE_INST_UNOP={fc_unop}, UNOP_FNEG={unop_fneg})"',
        'rule air.fneg out, a',
        '    air.in.body',
        '    air.require a, air.f32',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_unop}, .next - a, {unop_fneg}',
        '    air.ssa out, air.f32',
        'end',
        '',
        f'@from "LLVM Language Reference, fcmp Instruction; LLVMBitCodes.h (FUNC_CODE_INST_CMP2={fc_cmp2})"',
        'rule air.fcmp out, predicate, a, b',
        '    air.in.body',
        '    assert (predicate >= air.fcmp.oeq) & (predicate <= air.fcmp.une), "invalid AIR float predicate"',
        '    air.require a, air.f32',
        '    air.require b, air.f32',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_cmp2}, .next - a, .next - b, predicate',
        '    air.ssa out, air.i1',
        '    ghost air_state[6] = 1',
        'end',
        '',
        '; ---- Conversion / Cast Operations (FUNC_CODE_INST_CAST) ----',
        '',
        f'@says "emit LLVM bitcode CAST record ({fc_cast}): [rel_val, dest_type_id, cast_opcode]"',
        f'@from "LLVM Bitcode File Format, FUNCTION_BLOCK Contents (FUNC_CODE_INST_CAST={fc_cast})"',
        'rule air.cast.raw out, val, dest_ty, opc',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_cast}, .next - val, dest_ty, opc',
        '    air.ssa out, dest_ty',
        'end',
        '',
    ]
    mnems = {'fneg', 'fcmp'}
    rules = 3  # fneg, fcmp, air.cast.raw
    tests = ['air.fneg', 'air.fcmp']

    for cname in cast_names:
        cval = find_enum(f'CAST_{cname.upper()}')
        out.append(f'@from "LLVM Language Reference, {cname} Instruction; LLVMBitCodes.h (CAST_{cname.upper()}={cval})"')
        out.append(f'rule air.{cname} out, val, dest_ty => air.cast.raw out, val, dest_ty, {cval}')
        mnems.add(cname)
        rules += 1
        tests.append(f'air.{cname}')

    out.extend([
        '',
        '; ---- Vector, Aggregate, Memory, Atomic & Terminator Operations ----',
        '',
        f'@from "LLVM Language Reference, unreachable Instruction; LLVMBitCodes.h (FUNC_CODE_INST_UNREACHABLE={fc_unreach})"',
        'rule air.unreachable',
        '    air.in.body',
        f'    air.bc.head {fc_unreach}, 0',
        '    ghost air_state[4] = 1',
        'end',
        f'@from "LLVM Language Reference, fence Instruction; LLVMBitCodes.h (FUNC_CODE_INST_FENCE={fc_fence})"',
        'rule air.fence ordering, syncscope',
        '    air.in.body',
        f'    air.bc.rec {fc_fence}, ordering, syncscope',
        'end',
        f'@from "LLVM Language Reference, freeze Instruction; LLVMBitCodes.h (FUNC_CODE_INST_FREEZE={fc_freeze})"',
        'rule air.freeze out, val, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_freeze}, .next - val',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, extractelement Instruction; LLVMBitCodes.h (FUNC_CODE_INST_EXTRACTELT={fc_extelt})"',
        'rule air.extractelement out, vec, idx, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_extelt}, .next - vec, .next - idx',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, insertelement Instruction; LLVMBitCodes.h (FUNC_CODE_INST_INSERTELT={fc_inselt})"',
        'rule air.insertelement out, vec, val, idx, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_inselt}, .next - vec, .next - val, .next - idx',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, shufflevector Instruction; LLVMBitCodes.h (FUNC_CODE_INST_SHUFFLEVEC={fc_shuf})"',
        'rule air.shufflevector out, v1, v2, mask, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_shuf}, .next - v1, .next - v2, .next - mask',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, extractvalue Instruction; LLVMBitCodes.h (FUNC_CODE_INST_EXTRACTVAL={fc_extval})"',
        'rule air.extractvalue out, agg, idx, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_extval}, .next - agg, idx',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, insertvalue Instruction; LLVMBitCodes.h (FUNC_CODE_INST_INSERTVAL={fc_insval})"',
        'rule air.insertvalue out, agg, val, idx, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_insval}, .next - agg, .next - val, idx',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, alloca Instruction; LLVMBitCodes.h (FUNC_CODE_INST_ALLOCA={fc_alloca})"',
        'rule air.alloca out, ty, count_ty, count, align',
        '    air.in.body',
        f'    air.bc.rec {fc_alloca}, ty, count_ty, count, align',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, getelementptr Instruction; LLVMBitCodes.h (FUNC_CODE_INST_GEP={fc_gep})"',
        'rule air.getelementptr out, inbounds, ty, ptr, idx',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.rec {fc_gep}, inbounds, ty, .next - ptr, .next - idx',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, atomicrmw Instruction; LLVMBitCodes.h (FUNC_CODE_INST_ATOMICRMW={fc_atomic})"',
        'rule air.atomicrmw out, ptr, val, op, vol, ord, scope, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.head {fc_atomic}, 6',
        '    air.bc.oper .next - ptr, .next - val, op, vol',
        '    air.bc.oper ord, scope',
        '    air.ssa out, ty',
        'end',
        f'@from "LLVM Language Reference, cmpxchg Instruction; LLVMBitCodes.h (FUNC_CODE_INST_CMPXCHG={fc_cmpxchg})"',
        'rule air.cmpxchg out, ptr, cmp, val, vol, succ_ord, scope, ty',
        '    air.in.body',
        '    let .next = air_state[1]',
        f'    air.bc.head {fc_cmpxchg}, 6',
        '    air.bc.oper .next - ptr, .next - cmp, .next - val, vol',
        '    air.bc.oper succ_ord, scope',
        '    air.ssa out, ty',
        'end',
        '',
    ])
    for extra in ('unreachable', 'fence', 'freeze', 'extractelement', 'insertelement', 'shufflevector',
                  'extractvalue', 'insertvalue', 'alloca', 'getelementptr', 'atomicrmw', 'cmpxchg'):
        mnems.add(extra)
        rules += 1
        tests.append(f'air.{extra}')

    annotated = []
    for line in out:
        if line.startswith('rule air.') and not line.startswith('rule air.cast.raw'):
            annotated.extend(air_property(line.split()[1][4:]))
        annotated.append(line)
    return '\n'.join(annotated), len(mnems), rules, tests


# Small wire-format examples for variable-length records (§5.7). Keep the
# expected fields independent of record_encodings' Fiat implementation.
# a and b vary over SSA/type indices, including multi-byte ULEBs.
TILE_RECORDS = {
    'assume_div_by': ('a, b, div_by, 8', 'a 8 8 0 b'),
    'assume_same_elements': ('a, b, same_elements, [(2)]', 'a 9 1 2 0 0 0 0 0 0 0 b'),
    'assume_bounded': ('a, b, bounded, 3, -2, 5', 'a 12 3 3 10 b'),
    'atomic_castko': ('a, 4, 1, 2, b, 6, 7, 8, -1', 'a 4 1 1 2 b 6 7 8'),
    'atomic_rmwtko': ('a, 4, 1, 2, 3, b, 6, -1, 7', 'a 4 2 1 2 3 b 6 7'),
    'break': ('[(a) (b)]', '0 2 a b'),
    'constant': ('a, b', 'a b'),
    'continue': ('[(a) (b)]', '0 2 a b'),
    'extract': ('a, b, [(3) (4)]', '1 a 3 b 3 4'),
    'for': ('[(a)], 1, 8, 2, [(b)], 1', '1 a 1 4 1 8 2 b 1'),
    'get_global': ('a, b', 'a b'),
    'get_index_space_shape': ('[(a) (3)], b', '2 a 3 b'),
    'get_tensor_shape': ('[(a) (3)], b', '2 a 3 b'),
    'if': ('[(a)], b', '1 a b 2'),
    'join_tokens': ('a, [(b) (3)]', '1 a 2 b 3'),
    'load_ptr_tko': ('a, 4, 1, 2, [], b, 6, 7, -1', 'a 4 13 1 2 b 6 7'),
    'load_view_tko': ('a, 4, 0, -1, [], [(1)], b, [(6)], 7', '2 a 4 4 0 1 1 b 1 6 7'),
    'loop': ('[(a)], [(b)]', '1 a 1 b 1'),
    'make_tensor_view': ('a, b, [(2) (3)], [(4) (5)]', '1 a b 2 2 3 2 4 5'),
    'permute': ('a, b, [(1) (0)]', 'a 2 1 0 0 0 0 0 0 0 b'),
    'print_tko_legacy': ('a, [(b)]', '0 a 1 b'),
    'print_tko': ('a, 3, [(b)], 4', '1 a 1 3 1 b 4'),
    'reduce': ('[(a)], 2, [(0)], [(b)]', '1 a 2 1 0 1 b 1'),
    'return': ('[(a) (b)]', '0 2 a b'),
    'scan': ('[(a)], 2, 1, [(0)], [(b)]', '1 a 2 1 1 0 1 b 1'),
    'store_ptr_tko': ('a, 3, 1, [], b, 4, 5, -1', 'a 5 3 1 b 4 5'),
    'store_view_tko': ('a, 0, -1, [], [(0)], b, 3, [(4)], 5', '1 a 4 0 1 0 b 3 1 4 5'),
    'yield': ('[(a) (b)]', '0 2 a b'),
    'alloca': ('a, b, 16, 1', 'a 1 b 16'),
    'atomic_red_view_tko': ('a, 1, 0, 2, [(1)], b, [(3)], 4, 5', '1 a 1 1 0 2 1 1 b 1 3 4 5'),
    'insert': ('a, b, 3, [(4)]', '1 a 3 b 3 4'),
    'gdc_launch_dependents_tko': ('a, b', 'a 1 b'),
    'gdc_wait_tko': ('a, b', 'a 1 b'),
    'multimem_load_reduce_view_tko': ('a, 4, 1, 2, 3, [(1)], b, [(6)], 7', '2 a 4 3 1 2 3 1 1 b 1 6 7'),
    'multimem_reduce_view_tko': ('a, 1, 2, 3, [(1)], b, 4, [(6)], 7', '1 a 1 1 2 3 1 1 b 4 1 6 7'),
    'multimem_store_view_tko': ('a, 0, -1, [(0)], b, 4, [(6)], 7', '1 a 2 0 1 0 b 4 1 6 7'),
    'preview.call': ('[(a)], 3, [(b)], 0, [], [], []', '1 a 0 3 0 1 b'),
}


def tile_record_property(opcode, pattern):
    name = opcode.head.removeprefix('tileir.')
    if name == 'assume':
        name += '_' + pattern.split('"')[1]
    if pattern == 'message, values':
        name += '_legacy'
    args, fields = TILE_RECORDS[name]
    expected = ', '.join(f'old({v})' if v in ('a', 'b') else v for v in fields.split())
    return [f"@property tile_{name.replace('.', '_')} bytes", '@given a:u32, b:u32',
            f'@when ghost tileir_version[0] = {3329 if name.endswith("_legacy") else 3333}',
            f'@when ghost tileir_version[1] = {int(opcode.family == "Preview")}',
            f'@when {opcode.head} {args}',
            f'@ensure uleb_fields({opcode.value}, {expected}) == 1']


def tile_fixed_property(encoding, minor):
    args, inputs, assumptions, expected, flags = [], [], [], [], []
    for i, (_, kind, values) in enumerate(encoding.fields):
        var = f'n{i}'
        if values and (len(values) == 1 or values[0] != 0):
            args.append(str(values[-1]))
            expected.append(args[-1])
            continue
        args.append(var)
        inputs.append(var + (':u8' if values else ':u32'))
        if values:
            limit = next(n for n in range(max(values) + 2) if n not in values)
            assumptions.append(f'@assume {var} < {limit}')
        if kind == 'unit':
            flags.append(f'(old({var}) << {len(flags)})')
        else:
            expected.append(f'old({var})')
    if flags:
        expected.insert(len(encoding.results), ' | '.join(flags))
    op = encoding.opcode
    given = ['@given ' + ', '.join(inputs)] if inputs else []
    return [f'@property tile_{op.mnemonic}_{minor} bytes', *given, *assumptions,
            f'@when ghost tileir_version[0] = {3328 + minor}',
            (f'@when tileir.{op.mnemonic} ' + ', '.join(args)).rstrip(),
            '@ensure uleb_fields(' + ', '.join([str(op.value), *expected]) + ') == 1']


def generate_tileir(cache_dir=None, online=False):
    sources = []
    for name in ('BytecodeOpcodes.td', 'Ops.td', 'AttrDefs.td', 'PreviewOps.td', 'PreviewFeatures.td'):
        rel = f'tileir/{tileir_spec.IR_PATH}/{name}'
        sources.append(read_spec(rel, f'{tileir_spec.UPSTREAM}/{name}',
                                 os.path.join(cache_dir, rel) if cache_dir else None,
                                 online=online).decode('utf-8'))
    out = [
        '; tileir-ext.fi – generated CUDA Tile IR operation records.',
        '; Source: vendored NVIDIA cuda-tile main, BytecodeOpcodes.td, Ops.td and AttrDefs.td.',
        '; Regenerate with python3 tools/gen_isa_rules.py tileir.',
        '; Layer: native instructions, included by lib/tileir.fi. No machine registers.',
        '; Fixed forms take result type indices, attributes, then SSA indices.',
        '; Unit attributes are 0/1 inputs combined in declaration order in the optional mask.',
        '; Callers supply valid type/SSA indices and enforce the operation’s type constraints.',
        '',
    ]
    cases = []
    for profiles in tileir_spec.fixed_profiles(*sources[:3]):
        low, _ = profiles[0]
        high, encoding = profiles[-1]
        opcode = encoding.opcode
        names = [name for name, _, _ in encoding.fields]
        head = f'tileir.{opcode.mnemonic}'
        if encoding.attributes:
            out.append('@says "explicit attributes in TableGen order, before SSA operand indices"')
        out += [
            f'@from "NVIDIA CUDA Tile IR Spec, §5.7 & BytecodeOpcodes.td ({opcode.name}: 0x{opcode.value:x})"',
            *tile_fixed_property(encoding, high),
            f'rule {head}' + (' ' + ', '.join(names) if names else ''),
        ]
        out.append(f'    tileir.field.version {low}, {high}')
        for index, (name, _, values) in enumerate(encoding.attributes):
            if values:
                if values == tuple(range(values[0], values[-1] + 1)):
                    condition = f'({name} >= {values[0]}) & ({name} <= {values[-1]})'
                else:
                    condition = ' | '.join(f'({name} == {value})' for value in values)
                out.append(f'    assert {condition}, "invalid Tile IR {name}"')
                previous = set(profiles[0][1].attributes[index][2])
                for minor, profile in profiles[1:]:
                    domain = set(profile.attributes[index][2])
                    if not previous <= domain:
                        raise ValueError(f'{opcode.name}: {name} values removed in 13.{minor}')
                    added = sorted(domain - previous)
                    if added:
                        cond = ' | '.join(f'({name} == {value})' for value in added)
                        out.extend([f'    if {cond}', f'        tileir.field.version {minor}, {high}', '    end'])
                    previous = domain
        out.append(f'    tileir.uleb 0x{opcode.value:x}')
        out.extend(f'    tileir.field.index {name}' for name, _, _ in encoding.results)
        units = [name for name, kind, _ in encoding.attributes if kind == 'unit']
        if units:
            mask = ' | '.join(f'({name} << {bit})' for bit, name in enumerate(units))
            out.append(f'    tileir.uleb {mask}')
        for name, kind, _ in encoding.attributes + encoding.operands:
            if kind != 'unit':
                encoder = 'tileir.sleb' if kind == 'sleb' else 'tileir.field.index'
                out.append(f'    {encoder} {name}')
        out += ['end', '']
        cases.append(head)
    declarations = tileir_spec.operations(sources[1])
    for opcode, pattern, fields in tileir_spec.record_encodings(sources[0], *sources[3:]):
        head = opcode.head
        if opcode.family == 'Preview':
            guards = ['    tileir.field.preview_simt']
        else:
            minor = declarations[opcode.name].version[1]
            guards = [f'    tileir.field.version {minor}, {tileir_spec.LATEST[1]}']
        out.extend([
            '@says "encode the operation header and its opcode-specific fields"',
            f'@from "NVIDIA CUDA Tile IR Spec, §5.7 & BytecodeOpcodes.td ({opcode.name}: 0x{opcode.value:x})"',
            *tile_record_property(opcode, pattern),
            f'rule {head} {pattern}',
            *guards,
            f'    tileir.uleb 0x{opcode.value:x}',
            *(f'    {field}' for field in fields),
            'end', '',
        ])
        cases.append(head)
    return '\n'.join(out), len(set(cases)), len(cases), cases


def _preserve_existing_costs(out_path, text):
    """Carry over existing `@cost ...` lines from `out_path` for rules that don't already have one."""
    if not os.path.isfile(out_path):
        return text
    costs = {}
    cur = None
    for line in open(out_path, encoding='utf-8'):
        s = line.rstrip('\n')
        if s.startswith('@cost '):
            cur = s
        elif s.startswith('rule '):
            sig = s[5:].split('=>')[0].strip()
            if cur:
                costs[sig] = cur
            cur = None
        elif not s.startswith('@') and s.strip():
            cur = None
    if not costs:
        return text
    out = []
    has_cost = False
    for line in text.split('\n'):
        if line.startswith('@cost '):
            has_cost = True
        elif line.startswith('rule '):
            sig = line[5:].split('=>')[0].strip()
            if not has_cost and sig in costs:
                out.append(costs[sig])
            has_cost = False
        elif not line.startswith('@') and line.strip():
            has_cost = False
        out.append(line)
    return '\n'.join(out)


def main():
    ap = argparse.ArgumentParser(description='Generate Fiat ISA extension rules from vendored/official machine-readable specs')
    supported = ['rv64', 'a64', 'x64', 'wasm', 'ebpf', 'spirv', 'air', 'llvm', 'tileir']
    ap.add_argument('isas', nargs='*', choices=supported, help='ISAs to generate')
    ap.add_argument('--all', action='store_true', help='Generate all supported ISAs')
    ap.add_argument('--online', action='store_true', help='Fetch from upstream URLs instead of third_party/isa-specs/')
    ap.add_argument('--cache-dir', default=None, help='Optional cache directory when using --online')
    ap.add_argument('--write-tests', action='store_true', help='Write oracle test corpus JSON to cache dir')
    args = ap.parse_args()

    targets = supported if args.all else args.isas
    if not targets:
        ap.error('specify at least one ISA or --all')

    os.makedirs(GEN_DIR, exist_ok=True)
    for isa in targets:
        if isa == 'rv64':
            text, mnems, rules, tests = generate_rv64(args.cache_dir, online=args.online)
            vtext, vmnems, vrules, vtests = generate_rv64_vec(args.cache_dir, online=args.online)
            vpath = os.path.join(GEN_DIR, 'rv64-vec.fi')
            with open(vpath, 'w', encoding='utf-8') as f:
                f.write(vtext)
            print(f'wrote {os.path.relpath(vpath, ROOT)}: {vmnems} mnemonics, {vrules} rules, {len(vtests)} oracle tests')
        elif isa == 'a64':
            text, mnems, rules, tests = generate_a64(args.cache_dir, online=args.online)
            stext, smnems, srules, stests = generate_a64_simd(args.cache_dir, online=args.online)
            spath = os.path.join(GEN_DIR, 'a64-simd.fi')
            stext = simd_costs.annotate(stext, 'a64')
            with open(spath, 'w', encoding='utf-8') as f:
                f.write(stext)
            print(f'wrote {os.path.relpath(spath, ROOT)}: {smnems} mnemonics, {srules} rules, {len(stests)} oracle tests')
        elif isa == 'x64':
            text, mnems, rules, tests = generate_x64(args.cache_dir, online=args.online)
            out_path = os.path.join(GEN_DIR, f'{isa}-ext.fi')
            text = _preserve_existing_costs(out_path, text)
            with open(out_path, 'w', encoding='utf-8') as f:
                f.write(text)
            print(f'wrote {os.path.relpath(out_path, ROOT)}: {mnems} mnemonics, {rules} rules, {len(tests)} oracle tests')
            stext, smnems, srules, stests = generate_x64_sse(args.cache_dir, online=args.online)
            spath = os.path.join(GEN_DIR, 'x64-sse.fi')
            stext = simd_costs.annotate(stext, 'x64')
            with open(spath, 'w', encoding='utf-8') as f:
                f.write(stext)
            print(f'wrote {os.path.relpath(spath, ROOT)}: {smnems} mnemonics, {srules} rules, {len(stests)} oracle tests')
            atext, amnems, arules, atests = generate_x64_avx512(args.cache_dir, online=args.online)
            apath = os.path.join(GEN_DIR, 'x64-avx512.fi')
            with open(apath, 'w', encoding='utf-8') as f:
                f.write(atext)
            print(f'wrote {os.path.relpath(apath, ROOT)}: {amnems} mnemonics, {arules} rules, {len(atests)} oracle tests')
            if args.write_tests and args.cache_dir:
                tpath = os.path.join(args.cache_dir, f'{isa}_tests.json')
                with open(tpath, 'w', encoding='utf-8') as f:
                    json.dump(tests, f, indent=2)
            continue
        elif isa == 'wasm':
            text, mnems, rules, tests = generate_wasm(args.cache_dir, online=args.online)
        elif isa == 'ebpf':
            text, mnems, rules, tests = generate_ebpf(args.cache_dir, online=args.online)
        elif isa == 'spirv':
            text, mnems, rules, tests = generate_spirv(args.cache_dir, online=args.online)
        elif isa == 'llvm':
            def read_llvm(name):
                url = llvm_spec.BASE + "/" + llvm_spec.FILES[name]
                cache = os.path.join(args.cache_dir, 'llvm', name) if args.cache_dir else None
                return read_spec('llvm/' + name, url, cache, online=args.online).decode('utf-8')
            text, mnems, rules, tests = llvm_spec.generate(
                read_llvm('Instruction.def'), read_llvm('LLVMBitCodes.h'), read_llvm('InstrTypes.h'),
                read_llvm('LangRef.md'))
        elif isa == 'air':
            text, mnems, rules, tests = generate_air(args.cache_dir, online=args.online)
        elif isa == 'tileir':
            text, mnems, rules, tests = generate_tileir(args.cache_dir, online=args.online)
        else:
            continue
        out_path = os.path.join(GEN_DIR, f'{isa}-ext.fi')
        text = _preserve_existing_costs(out_path, text)
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'wrote {os.path.relpath(out_path, ROOT)}: {mnems} mnemonics, {rules} rules, {len(tests)} oracle tests')
        if args.write_tests and args.cache_dir:
            tpath = os.path.join(args.cache_dir, f'{isa}_tests.json')
            with open(tpath, 'w', encoding='utf-8') as f:
                json.dump(tests, f, indent=2)


if __name__ == '__main__':
    main()
