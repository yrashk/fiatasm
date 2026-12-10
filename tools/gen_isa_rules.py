#!/usr/bin/env python3
"""Generate provenance-annotated Fiat ISA extension libraries (`lib/gen/<isa>-ext.fi`)
directly from official vendor / standards-body machine-readable ISA specifications.

Usage:
  python3 tools/gen_isa_rules.py rv64          # generate lib/gen/rv64-ext.fi
  python3 tools/gen_isa_rules.py a64           # generate lib/gen/a64-ext.fi
  python3 tools/gen_isa_rules.py x64           # generate lib/gen/x64-ext.fi
  python3 tools/gen_isa_rules.py --all         # generate all three
  python3 tools/gen_isa_rules.py --cache-dir /tmp/fiat-spec-cache --all

Sources (all authoritative upstream specifications, never third-party assemblers):
  - rv64: RISC-V International `riscv/riscv-opcodes`
  - a64:  Arm Machine Readable Architecture XML (`ISA_A64_xml_A_profile-2023-12.tar.gz`)
  - x64:  Intel XED `intelxed/xed` (Apache-2.0)

Invariants enforced by generated files:
  - Header comment with upstream source, revision, and regeneration command.
  - Every `rule` carries `@from "<Manual>, <Section>"` (passing `tools/lint.py`).
  - Never shadows existing hand-written rules in `lib/<isa>.fi` (byte identity preserved).
  - Explicit `assert` range/alignment checks so invalid operands fail cleanly.
"""
import argparse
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
import isa_coverage  # noqa: E402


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
    ('rv_i', 'RV64I Base Integer (remaining)', 'RISC-V Unprivileged ISA v20240411, §2 RV32I/RV64I'),
    ('rv64_i', 'RV64I 64-bit Word Operations', 'RISC-V Unprivileged ISA v20240411, §5 RV64I'),
    ('rv_m', 'M Extension (Multiply/Divide High)', 'RISC-V Unprivileged ISA v20240411, §12 M Extension'),
    ('rv64_m', 'RV64M 32-bit Word Multiply/Divide', 'RISC-V Unprivileged ISA v20240411, §12 M Extension'),
    ('rv_a', 'A Extension (32-bit Atomics)', 'RISC-V Unprivileged ISA v20240411, §13 A Extension'),
    ('rv64_a', 'RV64A (64-bit Atomics)', 'RISC-V Unprivileged ISA v20240411, §13 A Extension'),
    ('rv_f', 'F Extension (Single-Precision FP)', 'RISC-V Unprivileged ISA v20240411, §20 F Extension'),
    ('rv64_f', 'RV64F (64-bit Int <-> Single FP)', 'RISC-V Unprivileged ISA v20240411, §20 F Extension'),
    ('rv_d', 'D Extension (Double-Precision FP)', 'RISC-V Unprivileged ISA v20240411, §21 D Extension'),
    ('rv64_d', 'RV64D (64-bit Int <-> Double FP)', 'RISC-V Unprivileged ISA v20240411, §21 D Extension'),
    ('rv_zicsr', 'Zicsr (Control and Status Registers)', 'RISC-V Unprivileged ISA v20240411, §7 Zicsr'),
    ('rv_zifencei', 'Zifencei (Instruction-Fetch Fence)', 'RISC-V Unprivileged ISA v20240411, §6 Zifencei'),
    ('rv_zba', 'Zba (Address Generation Bitmanip)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zba'),
    ('rv64_zba', 'RV64 Zba (Word Address Generation)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zba'),
    ('rv_zbb', 'Zbb (Basic Bit Manipulation)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbb'),
    ('rv64_zbb', 'RV64 Zbb (Word Bit Manipulation)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbb'),
    ('rv_zbc', 'Zbc (Carry-Less Multiplication)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbc'),
    ('rv_zbs', 'Zbs (Single-Bit Instructions)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbs'),
    ('rv64_zbs', 'RV64 Zbs (Single-Bit Immediate)', 'RISC-V Unprivileged ISA v20240411, §28.4 Zbs'),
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


def generate_rv64(cache_dir, online=False):
    lut = _parse_rv_arg_lut(cache_dir, online=online)
    existing = existing_handwritten_heads(os.path.join(LIB_DIR, 'rv64.fi'))
    seen = set(existing)

    out = [
        '; gen/rv64-ext.fi – Auto-generated RISC-V 64 extension encodings.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/riscv/riscv-opcodes (vendored in third_party/isa-specs/rv64/)',
        '; Generator: python3 tools/gen_isa_rules.py rv64',
        '; Layer:     native ISA extension rules (32-bit little-endian RV64 words), included by `lib/rv64.fi`.',
        '; Registers: adds `f0`..`f31` (class `freg`, encoding 0..31) alongside `x0`..`x31` (`reg`).',
        '; Note:      never shadows hand-written rules in `lib/rv64.fi` (byte identity preserved).',
        '',
        '; ---- Floating-point registers (class `freg`, encoding 0..31) ----',
        '',
    ]
    for i in range(32):
        out.append(f'let f{i:<2d} : freg = {i}')
    out.append('')

    total_rules = 0
    total_mnems = 0
    test_cases = []  # (fiat_stmt, gas_stmt, ext_name)

    for ext_file, title, manual_base in RV64_GROUPS:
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
            if mnem in seen:
                continue
            seen.add(mnem)
            fset = tuple(fields)
            from_str = f'{manual_base} ({mnem.upper()}, riscv-opcodes:{ext_file})'

            def emit_one(pat, asserts, parts, gas_stmt=None, fiat_stmt=None):
                nonlocal total_rules
                section_lines.append(f'@from "{from_str}"')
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

            # Map each field signature to idiomatic Fiat syntax + exact bit packing
            if fset == ():
                emit_one('', [], [], mnem, mnem)
            elif fset == ('rd', 'rs1', 'rs2'):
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
                emit_one(
                    'd:reg, s1:reg, imm', ['fits(12, imm)'],
                    [_rv_shift('imm', *lut['imm12'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, x6, -17', f'{mnem} x5, x6, -17',
                )
            elif fset == ('rd', 'rs1', 'shamtw'):
                emit_one(
                    'd:reg, s1:reg, n', ['n >= 0', 'n < 32'],
                    [_rv_shift('n', *lut['shamtw'], True), _rv_shift('s1', *lut['rs1']), _rv_shift('d', *lut['rd'])],
                    f'{mnem} x5, x6, 13', f'{mnem} x5, x6, 13',
                )
            elif fset == ('rd', 'rs1', 'shamtd'):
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

    return '\n'.join(out), total_mnems, total_rules, test_cases


# ============================================================================
# 2. AArch64 generator (from Arm Machine Readable Architecture XML)
# ============================================================================

A64_XML_URL = 'https://developer.arm.com/-/media/developer/products/architecture/armv9-a-architecture/2023-12/ISA_A64_xml_A_profile-2023-12.tar.gz'

A64_ALLOWED_FEATURES = {
    '', 'FEAT_LSE', 'FEAT_CRC32', 'FEAT_RCPC', 'FEAT_RCPC2',
    'FEAT_FRINTTS', 'FEAT_FlagM', 'FEAT_FlagM2', 'FEAT_SB',
    'FEAT_SPECRES', 'FEAT_JSCVT', 'FEAT_DPB', 'FEAT_DOTPROD',
}

# Map Arm XML operand templates -> list of (fiat_tok, field_name, fiat_sample, gas_sample, asserts)
# Each entry maps normalized asmtemplate operand string to exact register/immediate binding.
A64_TEMPLATES = {
    '': ([], []),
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
    '#<imm>': (
        [('imm', 'imm16', '7', '#7')], ['imm >= 0', 'imm < 65536'],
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
                    if not re.match(r'^[a-z][a-z0-9_.]*$', mnem):
                        continue
                    if mnem in existing:
                        continue
                    ops = re.sub(r'\s+', ' ', parts[1].strip()) if len(parts) > 1 else ''
                    # Normalize "{, #0}" -> "{,#0}"
                    ops_norm = ops.replace('{, #0}', '{,#0}')
                    if ops_norm not in A64_TEMPLATES:
                        continue
                    op_specs, asserts = A64_TEMPLATES[ops_norm]
                    fixed, var_fields = _parse_a64_bits(rd, enc)
                    if fixed is None:
                        continue

                    # Verify every variable field in the encoding is bound by op_specs
                    needed_fields = {f for _, f, _, _ in op_specs}
                    if set(var_fields.keys()) != needed_fields:
                        continue

                    fiat_pat = ', '.join(tok for tok, _, _, _ in op_specs)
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

    return '\n'.join(out), len(mnem_set), len(seen_rules), test_cases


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
    'XMM_R()': ('xmm', 'R', 'xmm1'),
    'XMM_N()': ('xmm', 'N', 'xmm2'),
    'XMM_B()': ('xmm', 'B', 'xmm3'),
    'YMM_R()': ('ymm', 'R', 'ymm1'),
    'YMM_N()': ('ymm', 'N', 'ymm2'),
    'YMM_B()': ('ymm', 'B', 'ymm3'),
}

# XED internal 64-bit ICLASS suffixes that are not standalone Intel mnemonics
XED_SKIP_MNEMS = {
    'vpcmpestri64', 'vpcmpestrm64', 'vpcmpistri64', 'vpcmpistrm64',
    'vcvtpd2dq', 'vcvttpd2dq', 'vcvtpd2ps',  # ambiguous xmm vs ymm source in Intel syntax without size ptr
}


def _parse_xed_vex_pattern(pat):
    """Parse an Intel XED VEX reg-reg PATTERN line.
    Returns dict(map, w, l, pp, op, fixed_reg, has_imm8) or None if unsupported.
    """
    toks = pat.split()
    if 'VV1' not in toks or 'MOD=3' not in toks or 'not64' in toks:
        return None
    if 'UIMM16()' in toks or 'SIMM8()' in toks or 'SIMM32()' in toks or 'MEM0' in toks:
        return None
    # Skip EVEX, VSIB, or non-standard VEX forms
    if any(t.startswith(('EVV', 'ZEROING', 'MASK', 'SE_IMM')) for t in toks):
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

    # Vector length L
    if 'VL128' in toks:
        l = 0
    elif 'VL256' in toks:
        l = 1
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
    # Reject 4-register VEX instructions with imm8[7:4] register (e.g. vpblendvb/vblendvps/vblendvpd)
    if any('XMM_SE' in t or 'YMM_SE' in t or 'IMM0=XMM' in t for t in toks):
        return None

    return {
        'm': m, 'w': w, 'l': l, 'pp': pp, 'op': op,
        'fixed_reg': fixed_reg, 'has_imm8': has_imm8,
    }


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
                        if ':SUPP' in tok or ':IMPL' in tok:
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
            sec_lines.append(f'rule {mnem} {e["fiat_pat"]}')
            sec_lines.append('    assert imm >= 0')
            sec_lines.append('    assert imm < 256')
            sec_lines.append(
                f'    x.vex.i8 {pinfo["m"]}, {pinfo["w"]}, {pinfo["l"]}, {pinfo["pp"]}, '
                f'0x{pinfo["op"]:02X}, {e["r_expr"]}, {e["v_expr"]}, {e["b_expr"]}, imm'
            )
            sec_lines.append('end')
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
        '    x.vex m, w, l, pp, op, r, v, b',
        '    emit 1, imm & 0xFF',
        'end',
        '',
    ])
    for grp, title, sec_lines in sections:
        out.append(f'; ---- {title} ({grp}) ----')
        out.append('')
        out.extend(sec_lines)
        out.append('')

    return '\n'.join(out), len(mnem_set), len(seen_rules), test_cases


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
        m.group(1): re.sub(r'\s+', ' ', m.group(2).strip())
        for m in re.finditer(r'^let\s+([a-z0-9_]+)\s*=\s*(.+)$', mne, re.M)
    }
    ast_to_enc = {
        re.sub(r'\s+', ' ', m.group(1).strip()): m.group(2).strip()
        for m in re.finditer(
            r'^\s*\|\s*(.+?)\s*->\s*(op 0x[0-9a-f]+(?:;\s*u32 0x[0-9a-f]+l)?|vecop 0x[0-9a-f]+l)\s*$',
            enc, re.M,
        )
    }

    buckets = {
        'i32-i64': [],
        'f32-f64': [],
        'simd': [],
    }
    mnem_set = set()
    test_cases = []

    for mnem, fn in sorted(mnem_to_fn.items()):
        if mnem in existing:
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
        else:
            bkey = 'simd'

        byte_list = ', '.join(f'0x{b:02X}' for b in bs)
        buckets[bkey].append(f'@from "WebAssembly Core Spec 2.0, {sec} ({mnem}: {tag})"')
        buckets[bkey].append(f'rule {mnem} => emit 1, {byte_list}')
        mnem_set.add(mnem)
        test_cases.append((mnem, mnem, bkey))

    out = [
        '; gen/wasm-ext.fi – Auto-generated WebAssembly 2.0 numeric, conversion & SIMD v128 opcodes.',
        ';',
        '; GENERATED FILE – DO NOT EDIT BY HAND.',
        '; Source:    https://github.com/WebAssembly/spec (vendored in third_party/isa-specs/wasm/)',
        '; Generator: python3 tools/gen_isa_rules.py wasm',
        '; Layer:     native target rules (WebAssembly 2.0 binary opcodes), included by `lib/wasm.fi`.',
        '; Note:      never shadows hand-written rules in `lib/wasm.fi` (byte identity preserved).',
        '',
    ]
    for key, title in (
        ('i32-i64', 'Remaining i32 / i64 Sign-Extension, Truncation & Reinterpret'),
        ('f32-f64', 'f32 / f64 Floating-Point Arithmetic, Comparisons & Conversions'),
        ('simd', 'Vector SIMD v128 Instructions (0xFD prefix)'),
    ):
        if buckets[key]:
            out.append(f'; ---- {title} ----')
            out.append('')
            out.extend(buckets[key])
            out.append('')

    return '\n'.join(out), len(mnem_set), len(mnem_set), test_cases


def main():
    ap = argparse.ArgumentParser(description='Generate Fiat ISA extension rules from vendored/official machine-readable specs')
    ap.add_argument('isas', nargs='*', choices=['rv64', 'a64', 'x64', 'wasm'], help='ISAs to generate')
    ap.add_argument('--all', action='store_true', help='Generate all supported ISAs')
    ap.add_argument('--online', action='store_true', help='Fetch from upstream URLs instead of third_party/isa-specs/')
    ap.add_argument('--cache-dir', default=None, help='Optional cache directory when using --online')
    ap.add_argument('--write-tests', action='store_true', help='Write oracle test corpus JSON to cache dir')
    args = ap.parse_args()

    targets = ['rv64', 'a64', 'x64', 'wasm'] if args.all else args.isas
    if not targets:
        ap.error('specify at least one ISA or --all')

    os.makedirs(GEN_DIR, exist_ok=True)
    for isa in targets:
        if isa == 'rv64':
            text, mnems, rules, tests = generate_rv64(args.cache_dir, online=args.online)
        elif isa == 'a64':
            text, mnems, rules, tests = generate_a64(args.cache_dir, online=args.online)
        elif isa == 'x64':
            text, mnems, rules, tests = generate_x64(args.cache_dir, online=args.online)
        elif isa == 'wasm':
            text, mnems, rules, tests = generate_wasm(args.cache_dir, online=args.online)
        else:
            continue
        out_path = os.path.join(GEN_DIR, f'{isa}-ext.fi')
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(text)
        print(f'wrote {os.path.relpath(out_path, ROOT)}: {mnems} mnemonics, {rules} rules, {len(tests)} oracle tests')
        if args.write_tests and args.cache_dir:
            tpath = os.path.join(args.cache_dir, f'{isa}_tests.json')
            with open(tpath, 'w', encoding='utf-8') as f:
                json.dump(tests, f, indent=2)


if __name__ == '__main__':
    main()
