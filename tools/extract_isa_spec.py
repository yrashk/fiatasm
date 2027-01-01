#!/usr/bin/env python3
"""Extract formal Schema v2 ISA specification manifests (`docs/isa/<isa>.json`)
from authoritative upstream machine-readable specifications.

Usage:
  python3 tools/extract_isa_spec.py --list              # list supported extractors
  python3 tools/extract_isa_spec.py rv64 spirv tileir   # extract selected ISAs
  python3 tools/extract_isa_spec.py --all               # extract all supported ISAs
  python3 tools/extract_isa_spec.py --dry-run rv64      # print JSON to stdout without writing

Sources (all official vendor / standards-body specifications, never third-party assemblers):
  - rv64:   RISC-V International `riscv/riscv-opcodes`
  - x64:    Intel XED `intelxed/xed` (Apache-2.0)
  - a64:    Arm Machine Readable Architecture XML (`ISA_A64_xml_A_profile-2023-12.tar.gz`)
  - wasm:   W3C WebAssembly Core Specification (`WebAssembly/spec`)
  - ebpf:   IETF RFC 9669 (`rfc9669.txt`)
  - spirv:  Khronos Group `SPIRV-Headers` (`spirv.core.grammar.json`)
  - tileir: NVIDIA `cuda-tile` (`BytecodeOpcodes.td`)
  - air:    LLVM Language Reference Manual 13.0.1 (typed-pointer LLVM IR)
"""
import argparse
import io
import json
import os
import re
import sys
import tarfile
import urllib.request
import xml.etree.ElementTree as ET

import tileir_spec
import llvm_spec

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ISA_DIR = os.path.join(ROOT, 'docs', 'isa')
VENDOR_DIR = os.path.join(ROOT, 'third_party', 'isa-specs')


def fetch_bytes(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': 'curl/8.5.0', 'Accept': '*/*'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_text(url, timeout=60):
    return fetch_bytes(url, timeout=timeout).decode('utf-8', errors='replace')


def read_vendored_bytes(vendor_rel, url, timeout=60):
    vpath = os.path.join(VENDOR_DIR, vendor_rel)
    if os.path.isfile(vpath):
        return open(vpath, 'rb').read()
    return fetch_bytes(url, timeout=timeout)


def read_vendored_text(vendor_rel, url, timeout=60):
    return read_vendored_bytes(vendor_rel, url, timeout=timeout).decode('utf-8', errors='replace')


# ============================================================================
# 1. RISC-V 64 (official riscv/riscv-opcodes)
# ============================================================================

def extract_rv64():
    base = 'https://raw.githubusercontent.com/riscv/riscv-opcodes/master/extensions'
    groups = [
        ('rv64i', 'RV64I Base Integer Instruction Set', 'I', 'riscv-unpriv: §2 & §5', ['rv_i', 'rv64_i']),
        ('rv64m', 'M Standard Extension (Integer Multiply/Divide)', 'M', 'riscv-unpriv: §7', ['rv_m', 'rv64_m']),
        ('rv64a', 'A Standard Extension (Atomics)', 'A', 'riscv-unpriv: §8', ['rv_a', 'rv64_a']),
        ('rv64f', 'F Standard Extension (Single-Precision FP)', 'F', 'riscv-unpriv: §11', ['rv_f', 'rv64_f']),
        ('rv64d', 'D Standard Extension (Double-Precision FP)', 'D', 'riscv-unpriv: §12', ['rv_d', 'rv64_d']),
        ('rv64c', 'C Standard Extension (Compressed 16-bit)', 'C', 'riscv-unpriv: §16', ['rv_c', 'rv64_c']),
        ('zicsr-zifencei', 'Zicsr & Zifencei Extensions', 'Zicsr/Zifencei', 'riscv-unpriv: §3 & §9', ['rv_zicsr', 'rv_zifencei']),
        ('rv64b', 'Bitmanip Extensions (Zba/Zbb/Zbc/Zbs)', 'Zba/Zbb/Zbc/Zbs', 'riscv-unpriv: Bitmanip', ['rv_zba', 'rv64_zba', 'rv_zbb', 'rv64_zbb', 'rv_zbc', 'rv_zbs', 'rv64_zbs']),
        ('rvv', 'V Standard Extension (Vector 1.0)', 'V', 'riscv-unpriv: Vector', ['rv_v']),
    ]
    families = []
    for fid, name, ext, mref, files in groups:
        insns = set()
        for fn in files:
            txt = read_vendored_text(f'rv64/extensions/{fn}', f'{base}/{fn}')
            for line in txt.splitlines():
                line = line.strip()
                if not line or line.startswith('#') or line.startswith('$'):
                    continue
                tok = line.split()[0]
                if re.match(r'^[a-z][a-z0-9_.]*$', tok):
                    insns.add(tok)
        families.append({
            'id': fid,
            'name': name,
            'extension': ext,
            'manual_ref': mref,
            'instructions': sorted(insns),
        })

    return {
        'schema_version': 2,
        'isa': 'rv64',
        'name': 'RISC-V 64-bit (RV64GCV + Bitmanip)',
        'status': 'implemented',
        'kind': 'host',
        'library': 'lib/rv64.fi',
        'lira_library': 'lib/lira-rv64.fi',
        'internal_prefixes': ['rv.'],
        'internal_rules': [],
        'pseudo_rules': ['li', 'nop'],
        'mnemonic_aliases': {},
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py rv64',
            'upstream': 'https://github.com/riscv/riscv-opcodes',
            'revision': 'master',
        },
        'oracle': {
            'tool': 'qemu-riscv64-static + Unicorn RV64 + Z3 SMT prover',
            'spike': 'spikes/semantics.py',
            'dis_roundtrip': False,
            'semantics_spike': 'spikes/semantics.py',
            'smt_prover': 'tools/prove.py --arch rv64',
        },
        'manuals': [
            {
                'id': 'riscv-unpriv',
                'title': 'The RISC-V Instruction Set Manual, Volume I: Unprivileged ISA',
                'revision': 'Version 20191213 / 20240411',
                'url': 'https://riscv.org/technical/specifications/',
            }
        ],
        'register_classes': {
            'implemented': {
                'reg': '64-bit integer registers (x0..x31)',
                'freg': '64-bit floating-point registers (f0..f31)',
            },
            'missing': [
                'vreg (vector registers v0..v31 for RVV 1.0)',
            ],
        },
        'families': families,
    }


# ============================================================================
# 2. x86-64 (official Intel XED datafiles)
# ============================================================================

def _parse_xed_text(text):
    """Return dict[extension -> set[mnemonic]] from Intel XED isa txt."""
    exts = {}
    cur = {}
    for line in text.splitlines():
        s = line.strip()
        if s == '{':
            cur = {}
            continue
        if s == '}':
            ic = cur.get('ICLASS')
            ex = cur.get('EXTENSION')
            if ic and ex:
                # Normalize XED ICLASS to standard Intel mnemonic
                mnem = ic.lower()
                # Skip internal/pseudo XED classes
                if not mnem.startswith(('xed_', 'invalid')):
                    exts.setdefault(ex, set()).add(mnem)
            cur = {}
            continue
        m = re.match(r'^(ICLASS|EXTENSION)\s*:\s*(\S+)', s)
        if m:
            cur[m.group(1)] = m.group(2)
    return exts


def extract_x64():
    base = 'https://raw.githubusercontent.com/intelxed/xed/main/datafiles'
    sources = [
        'xed-isa.txt',
        'hswbmi/hsw-bmi-vex-isa.xed.txt',
        'hswbmi/tzcnt-isa.xed.txt',
        'hsw/lzcnt-isa.xed.txt',
        'avx/avx-isa.txt',
        'hswavx/hsw-int256-isa.txt',
        'hswavx/hsw-vshift-isa.txt',
        'hswavx/avx-fma-isa.xed.txt',
        'hswavx/gather-isa.txt',
        'avx512f/avx512-foundation-isa.xed.txt',
    ]
    merged = {}
    for rel in sources:
        txt = read_vendored_text(f'x64/datafiles/{rel}', f'{base}/{rel}', timeout=90)
        for ex, ms in _parse_xed_text(txt).items():
            merged.setdefault(ex, set()).update(ms)

    # Canonicalize XED ICLASS names that differ slightly from standard Intel mnemonics
    # (e.g. JZ/JNZ -> je/jne aliases, CMOVZ/CMOVNZ, SETZ/SETNZ, CALL_NEAR -> call, JMP -> jmp)
    def norm_xed(ms):
        out = set()
        for m in ms:
            if m in ('call_near', 'call_far'):
                out.add('call')
            elif m in ('ret_near', 'ret_far'):
                out.add('ret')
            elif m == 'jmp_far':
                out.add('jmp')
            elif m == 'jz':
                out.add('je')
            elif m == 'jnz':
                out.add('jne')
            elif m == 'jnb':
                out.add('jae')
            elif m == 'jnbe':
                out.add('ja')
            elif m == 'jnl':
                out.add('jge')
            elif m == 'jnle':
                out.add('jg')
            elif m == 'cmovz':
                out.add('cmove')
            elif m == 'cmovnz':
                out.add('cmovne')
            elif m == 'cmovnb':
                out.add('cmovae')
            elif m == 'cmovnbe':
                out.add('cmova')
            elif m == 'cmovnl':
                out.add('cmovge')
            elif m == 'cmovnle':
                out.add('cmovg')
            elif m == 'setz':
                out.add('sete')
            elif m == 'setnz':
                out.add('setne')
            elif m == 'setnb':
                out.add('setae')
            elif m == 'setnbe':
                out.add('seta')
            elif m == 'setnl':
                out.add('setge')
            elif m == 'setnle':
                out.add('setg')
            elif m == 'mov_cr' or m == 'mov_dr':
                out.add(m)
            elif m.startswith('rep_') or m.startswith('repe_') or m.startswith('repne_'):
                continue
            else:
                out.add(m)
        return sorted(out)

    family_defs = [
        ('base', 'x86-64 Base GPR, Control Flow, System & Atomics', 'BASE', 'intel-sdm: Vol 2A–2C (Base)', ['BASE', 'LONGMODE', 'CMOV', 'PAUSE', 'CLFLUSHOPT']),
        ('sse-sse2', 'SSE & SSE2 Scalar and Packed Floating-Point / Integer', 'SSE/SSE2', 'intel-sdm: Vol 2A–2B (SSE/SSE2)', ['SSE', 'SSE2']),
        ('sse3-sse4', 'SSE3, SSSE3, SSE4.1 & SSE4.2 (incl. POPCNT)', 'SSE3–SSE4.2', 'intel-sdm: Vol 2A–2B (SSE3–SSE4.2)', ['SSE3', 'SSSE3', 'SSE4']),
        ('bmi-bitmanip', 'BMI1, BMI2, LZCNT & TZCNT Bit Manipulation', 'BMI1/BMI2', 'intel-sdm: Vol 2A–2B (BMI1/BMI2)', ['BMI1', 'BMI2', 'LZCNT']),
        ('avx', 'AVX (VEX 128/256-bit Floating-Point)', 'AVX', 'intel-sdm: Vol 2A–2C (AVX)', ['AVX']),
        ('avx2-fma', 'AVX2 & FMA3 (256-bit Integer & Fused Multiply-Add)', 'AVX2/FMA', 'intel-sdm: Vol 2A–2C (AVX2/FMA)', ['AVX2', 'FMA', 'AVX2GATHER']),
        ('avx512f', 'AVX-512 Foundation (EVEX 512-bit)', 'AVX512F', 'intel-sdm: Vol 2A–2C (AVX-512F)', ['AVX512EVEX']),
    ]
    families = []
    for fid, name, ext, mref, xed_exts in family_defs:
        ms = set()
        for xe in xed_exts:
            ms.update(merged.get(xe, set()))
        families.append({
            'id': fid,
            'name': name,
            'extension': ext,
            'manual_ref': mref,
            'instructions': norm_xed(ms),
        })

    return {
        'schema_version': 2,
        'isa': 'x64',
        'name': 'x86-64 (Intel 64 / AMD64)',
        'status': 'implemented',
        'kind': 'host',
        'library': 'lib/x64.fi',
        'lira_library': 'lib/lira-x64.fi',
        'internal_prefixes': ['x.'],
        'internal_rules': [],
        'pseudo_rules': [],
        'mnemonic_aliases': {
            'add1': ['add'],
            'mov1': ['mov'],
            'mov4': ['mov'],
            'movzx1': ['movzx'],
            'movzx2': ['movzx'],
            'jmp.short': ['jmp'],
            'jmp.near': ['jmp'],
            'lock.cmpxchg': ['cmpxchg'],
            'lock.xadd': ['xadd'],
        },
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py x64',
            'upstream': 'https://github.com/intelxed/xed',
            'revision': 'main',
        },
        'oracle': {
            'tool': 'GNU as (--64, Intel syntax) + objdump',
            'spike': 'spikes/isa_diff.py',
            'dis_roundtrip': True,
            'semantics_spike': 'spikes/semantics.py',
            'smt_prover': 'tools/prove.py --arch x64',
        },
        'manuals': [
            {
                'id': 'intel-sdm',
                'title': "Intel 64 and IA-32 Architectures Software Developer's Manual, Volumes 2A–2D",
                'revision': 'Combined Volumes 2A–2D',
                'url': 'https://www.intel.com/content/www/us/en/developer/articles/technical/intel-sdm.html',
            },
            {
                'id': 'amd-apm',
                'title': "AMD64 Architecture Programmer's Manual, Volumes 3 & 4",
                'revision': 'Rev 3.x / 4.x',
                'url': 'https://www.amd.com/en/search/documentation/hub.html',
            },
        ],
        'register_classes': {
            'implemented': {
                'reg': '64-bit GPRs (rax..r15)',
                'reg32': '32-bit GPRs (eax..r15d)',
                'reg16': '16-bit GPRs (ax..r15w)',
                'reg8': '8-bit GPRs with uniform REX (al..r15b)',
                'xmm': '128-bit SSE/XMM registers (xmm0..xmm15)',
                'ymm': '256-bit AVX/AVX2 registers (ymm0..ymm15)',
            },
            'missing': [
                'zmm (512-bit AVX-512 registers zmm0..zmm31)',
                'kreg (AVX-512 opmask registers k0..k7)',
            ],
        },
        'families': families,
    }


# ============================================================================
# 3. AArch64 (official Arm Machine Readable Architecture XML)
# ============================================================================

def extract_a64():
    url = 'https://developer.arm.com/-/media/developer/products/architecture/armv9-a-architecture/2023-12/ISA_A64_xml_A_profile-2023-12.tar.gz'
    raw = read_vendored_bytes('a64/a64-xml.tar.xz', url, timeout=120)
    buckets = {
        'general': set(),
        'float': set(),
        'advsimd': set(),
        'system': set(),
        'sve': set(),
    }
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:*') as tf:
        for member in tf:
            if not member.isfile() or not member.name.endswith('.xml'):
                continue
            base_name = os.path.basename(member.name)
            if base_name in ('encodingindex.xml', 'fpsimdindex.xml', 'sveindex.xml', 'mortlachindex.xml', 'notice.xml', 'shared_pseudocode.xml'):
                continue
            try:
                root = ET.fromstring(tf.extractfile(member).read())
            except Exception:
                continue
            if root.tag != 'instructionsection':
                continue
            top_dvs = {dv.attrib.get('key'): dv.attrib.get('value') for dv in root.findall('./docvars/docvar')}
            mnems = set()
            for dv in root.findall('.//docvars/docvar'):
                k = dv.attrib.get('key')
                v = dv.attrib.get('value')
                if k in ('mnemonic', 'alias_mnemonic') and v:
                    mnems.add(v.lower())
            if not mnems:
                continue
            icls = top_dvs.get('instr-class', 'general').lower()
            isa = top_dvs.get('isa', 'A64').upper()
            if isa.startswith('SVE') or icls.startswith('sve') or base_name.startswith('sve_'):
                buckets['sve'].update(mnems)
            elif icls == 'advsimd':
                buckets['advsimd'].update(mnems)
            elif icls == 'float':
                buckets['float'].update(mnems)
            elif icls == 'system':
                buckets['system'].update(mnems)
            else:
                buckets['general'].update(mnems)

    families = [
        {
            'id': 'a64-general',
            'name': 'A64 Base Integer, Loads/Stores, Branches & LSE Atomics',
            'extension': 'ARMv8-A Base + LSE',
            'manual_ref': 'arm-arm: C6.2 Base Instructions',
            'instructions': sorted(buckets['general']),
        },
        {
            'id': 'a64-float',
            'name': 'A64 Scalar Floating-Point',
            'extension': 'FP',
            'manual_ref': 'arm-arm: C7.2 Scalar FP Instructions',
            'instructions': sorted(buckets['float']),
        },
        {
            'id': 'a64-advsimd',
            'name': 'A64 Advanced SIMD (NEON 128-bit)',
            'extension': 'AdvSIMD',
            'manual_ref': 'arm-arm: C7.2 Advanced SIMD Instructions',
            'instructions': sorted(buckets['advsimd']),
        },
        {
            'id': 'a64-system',
            'name': 'A64 System, Barriers & Exception Instructions',
            'extension': 'System',
            'manual_ref': 'arm-arm: C6.2 System Instructions',
            'instructions': sorted(buckets['system']),
        },
        {
            'id': 'a64-sve',
            'name': 'A64 Scalable Vector Extension (SVE / SVE2)',
            'extension': 'SVE/SVE2',
            'manual_ref': 'arm-arm: Arm A64 SVE ISA',
            'instructions': sorted(buckets['sve']),
        },
    ]

    return {
        'schema_version': 2,
        'isa': 'a64',
        'name': 'AArch64 (ARMv8/v9-A A64)',
        'status': 'implemented',
        'kind': 'host',
        'library': 'lib/a64.fi',
        'lira_library': 'lib/lira-a64.fi',
        'internal_prefixes': ['a.'],
        'internal_rules': [],
        'pseudo_rules': ['push', 'pop'],
        'mnemonic_aliases': {
            'add.lo12': ['add'],
            'and.imm': ['and'],
            'orr.imm': ['orr'],
            'eor.imm': ['eor'],
            'ldr4': ['ldr'],
            'str4': ['str'],
            'ldr.pre': ['ldr'],
            'ldr.post': ['ldr'],
            'str.pre': ['str'],
            'str.post': ['str'],
            'ldrb.post': ['ldrb'],
            'strb.post': ['strb'],
            'fldr': ['ldr'],
            'fstr': ['str'],
            'dmb.ish': ['dmb'],
            'b.eq': ['b'],
            'b.ne': ['b'],
            'b.lt': ['b'],
            'b.le': ['b'],
            'b.gt': ['b'],
            'b.ge': ['b'],
            'b.lo': ['b'],
            'b.ls': ['b'],
            'b.hi': ['b'],
            'b.hs': ['b'],
            'b.mi': ['b'],
            'b.pl': ['b'],
            'b.vs': ['b'],
            'b.vc': ['b'],
            'csel.eq': ['csel'],
            'csel.ne': ['csel'],
            'csel.lt': ['csel'],
            'csel.le': ['csel'],
            'csel.gt': ['csel'],
            'csel.ge': ['csel'],
            'csel.lo': ['csel'],
            'csel.hs': ['csel'],
            'cset.eq': ['cset'],
            'cset.ne': ['cset'],
            'cset.lt': ['cset'],
            'cset.le': ['cset'],
            'cset.gt': ['cset'],
            'cset.ge': ['cset'],
            'cset.lo': ['cset'],
            'cset.hs': ['cset'],
        },
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py a64',
            'upstream': url,
            'revision': '2023-12',
        },
        'oracle': {
            'tool': 'aarch64-linux-gnu-as (.arch armv8.1-a) + aarch64-linux-gnu-objdump',
            'spike': 'spikes/isa_diff.py',
            'dis_roundtrip': True,
            'semantics_spike': 'spikes/semantics.py',
            'smt_prover': 'tools/prove.py --arch a64',
        },
        'manuals': [
            {
                'id': 'arm-arm',
                'title': 'Arm Architecture Reference Manual for A-profile architecture (A64)',
                'revision': 'ARM DDI 0487 (2023-12 XML)',
                'url': 'https://developer.arm.com/documentation/ddi0487/latest/',
            }
        ],
        'register_classes': {
            'implemented': {
                'reg': '64-bit GPRs (x0..x30, xzr)',
                'wreg': '32-bit GPRs (w0..w30, wzr)',
                'freg': '64-bit scalar FP registers (d0..d31)',
                'sreg': '32-bit scalar FP registers (f0..f31, avoiding Lira s0..s4 collision)',
            },
            'missing': [
                'vreg / qreg (128-bit Advanced SIMD registers v0..v31 / q0..q31)',
                'zreg / preg (SVE/SVE2 scalable vector and predicate registers z0..z31, p0..p15)',
            ],
        },
        'families': families,
    }


# ============================================================================
# 4. WebAssembly 2.0 (official W3C WebAssembly/spec)
# ============================================================================

def extract_wasm():
    url = 'https://raw.githubusercontent.com/WebAssembly/spec/main/interpreter/text/lexer.mll'
    txt = read_vendored_text('wasm/lexer.mll', url)
    core_ctrl = {
        'unreachable', 'nop', 'block', 'loop', 'if', 'else', 'end',
        'br', 'br_if', 'br_table', 'return', 'call', 'call_indirect',
        'drop', 'select',
    }
    found = set()
    for m in re.finditer(r'\|\s*"([a-z][a-z0-9_.]*)"\s*->', txt):
        tok = m.group(1)
        # Script-only reference literals are not instruction mnemonics.
        if tok in {'ref.array', 'ref.exn', 'ref.extern', 'ref.host', 'ref.struct'}:
            continue
        if tok in core_ctrl or ('.' in tok and tok.split('.', 1)[0] in (
            'local', 'global', 'table', 'elem', 'memory', 'data', 'ref',
            'i32', 'i64', 'f32', 'f64', 'v128',
            'i8x16', 'i16x8', 'i32x4', 'i64x2', 'f32x4', 'f64x2',
        )):
            found.add(tok)

    # Group cleanly by Wasm 2.0 spec sections
    def bucket(op):
        if op in ('unreachable', 'nop', 'block', 'loop', 'if', 'else', 'end', 'br', 'br_if', 'br_table', 'return', 'call', 'call_indirect'):
            return 'control'
        if op in ('drop', 'select'):
            return 'parametric'
        if op.startswith(('local.', 'global.')):
            return 'variable'
        if op.startswith(('ref.', 'table.', 'elem.')):
            return 'reference-table'
        if op.startswith(('memory.', 'data.')) or '.load' in op or '.store' in op:
            return 'memory'
        if op.startswith('i32.'):
            return 'i32-numeric'
        if op.startswith('i64.'):
            return 'i64-numeric'
        if op.startswith(('f32.', 'f64.')):
            return 'f32-f64-numeric'
        if op.startswith(('v128.', 'i8x16.', 'i16x8.', 'i32x4.', 'i64x2.', 'f32x4.', 'f64x2.')):
            return 'simd-v128'
        return 'other'

    grouped = {}
    for op in sorted(found):
        grouped.setdefault(bucket(op), []).append(op)

    meta = [
        ('control', 'Control Instructions', 'Core', 'wasm-2.0: §5.4.1'),
        ('parametric', 'Parametric Instructions', 'Core', 'wasm-2.0: §5.4.3'),
        ('variable', 'Variable Instructions', 'Core', 'wasm-2.0: §5.4.4'),
        ('reference-table', 'Reference & Table Instructions', 'Reference/Table', 'wasm-2.0: §5.4.2 & §5.4.5'),
        ('memory', 'Linear Memory Instructions', 'Memory', 'wasm-2.0: §5.4.6'),
        ('i32-numeric', '32-bit Integer Numeric Instructions', 'Core i32', 'wasm-2.0: §5.4.7'),
        ('i64-numeric', '64-bit Integer Numeric Instructions', 'Core i64', 'wasm-2.0: §5.4.7'),
        ('f32-f64-numeric', 'IEEE 754 Floating-Point Instructions (f32/f64)', 'Core FP', 'wasm-2.0: §5.4.7'),
        ('simd-v128', '128-bit Vector (SIMD) Instructions', 'SIMD', 'wasm-2.0: §5.4.8'),
    ]
    families = [
        {'id': fid, 'name': name, 'extension': ext, 'manual_ref': mref, 'instructions': grouped.get(fid, [])}
        for fid, name, ext, mref in meta if grouped.get(fid)
    ]

    return {
        'schema_version': 2,
        'isa': 'wasm',
        'name': 'WebAssembly 2.0 (wasm32)',
        'status': 'implemented',
        'kind': 'host',
        'library': 'lib/wasm.fi',
        'lira_library': 'lib/lira-wasm.fi',
        'internal_prefixes': [],
        'internal_rules': ['w.mem', 'w.memarg'],
        'pseudo_rules': ['wasm', 'section', 'name', 'uleb', 'sleb', 'sleb64'],
        'mnemonic_aliases': {
            'w.if': ['if'],
            'w.else': ['else'],
            'finish': ['end'],
            'w.return': ['return'],
            'w.call': ['call'],
            'br_table.hdr': ['br_table'],
            'select.typed': ['select'],
        },
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py wasm',
            'upstream': url,
            'revision': 'main',
        },
        'oracle': {
            'tool': 'Node.js V8 WebAssembly.validate + WebAssembly.instantiate',
            'spike': 'spikes/wave3_check.py',
            'dis_roundtrip': False,
            'semantics_spike': None,
            'smt_prover': None,
        },
        'manuals': [
            {
                'id': 'wasm-2.0',
                'title': 'WebAssembly Core Specification, Version 2.0 (Binary Format §5)',
                'revision': 'W3C Core Spec 2.0',
                'url': 'https://www.w3.org/TR/wasm-core-2/',
            }
        ],
        'register_classes': {
            'implemented': {},
            'missing': [],
        },
        'families': families,
    }


# ============================================================================
# 5. eBPF (official IETF RFC 9669)
# ============================================================================

def extract_ebpf():
    url = 'https://www.rfc-editor.org/rfc/rfc9669.txt'
    txt = fetch_text(url)

    # Parse RFC 9669 tables: ALU (Table 4), JMP (Table 7), Load/Store sizes (Table 9), Atomics (Table 13)
    alu_ops = sorted(set(re.findall(r'^\s*\|\s*(ADD|SUB|MUL|DIV|OR|AND|LSH|RSH|NEG|MOD|XOR|MOV|ARSH|MOVSX|SDIV|SMOD)\s*\|\s*0x[0-9a-f]', txt, re.M)))
    jmp_ops = sorted(set(re.findall(r'^\s*\|\s*(JA|JEQ|JGT|JGE|JSET|JNE|JSGT|JSGE|CALL|EXIT|JLT|JLE|JSLT|JSLE)\s*\|\s*0x[0-9a-f]', txt, re.M)))

    alu64 = [op.lower() for op in alu_ops]
    alu32 = [f'{op.lower()}32' for op in alu_ops]
    byteswap = ['le16', 'le32', 'le64', 'be16', 'be32', 'be64', 'bswap16', 'bswap32', 'bswap64']
    jmp64 = [op.lower() for op in jmp_ops]
    jmp32 = [f'{op.lower()}32' for op in jmp_ops if op not in ('CALL', 'EXIT')]
    load_store = [
        'lddw',
        'ldxb', 'ldxh', 'ldxw', 'ldxdw',
        'ldxsb', 'ldxsh', 'ldxsw',
        'stxb', 'stxh', 'stxw', 'stxdw',
        'stb', 'sth', 'stw', 'stdw',
    ]
    atomic = [
        'atomic.add', 'atomic.or', 'atomic.and', 'atomic.xor',
        'atomic.xchg', 'atomic.cmpxchg',
    ]

    families = [
        {'id': 'alu64', 'name': '64-bit ALU Instructions (BPF_ALU64)', 'extension': 'ALU64', 'manual_ref': 'rfc-9669: §4.1', 'instructions': sorted(alu64)},
        {'id': 'alu32', 'name': '32-bit ALU Instructions (BPF_ALU)', 'extension': 'ALU32', 'manual_ref': 'rfc-9669: §4.1', 'instructions': sorted(alu32)},
        {'id': 'byteswap', 'name': 'Byte-Swap Instructions (BPF_END)', 'extension': 'END', 'manual_ref': 'rfc-9669: §4.2', 'instructions': sorted(byteswap)},
        {'id': 'jmp64', 'name': '64-bit Jumps, Calls & Exit (BPF_JMP)', 'extension': 'JMP', 'manual_ref': 'rfc-9669: §4.3', 'instructions': sorted(jmp64)},
        {'id': 'jmp32', 'name': '32-bit Jumps (BPF_JMP32)', 'extension': 'JMP32', 'manual_ref': 'rfc-9669: §4.3', 'instructions': sorted(jmp32)},
        {'id': 'load-store', 'name': 'Load & Store Instructions (LDDW, LDX, STX, ST)', 'extension': 'MEM', 'manual_ref': 'rfc-9669: §5', 'instructions': sorted(load_store)},
        {'id': 'atomic', 'name': 'Atomic Memory Operations (BPF_ATOMIC)', 'extension': 'ATOMIC', 'manual_ref': 'rfc-9669: §5.3', 'instructions': sorted(atomic)},
    ]

    return {
        'schema_version': 2,
        'isa': 'ebpf',
        'name': 'Linux eBPF (RFC 9669)',
        'status': 'implemented',
        'kind': 'target',
        'library': 'lib/ebpf.fi',
        'lira_library': None,
        'internal_prefixes': ['bpf.'],
        'internal_rules': [],
        'pseudo_rules': [],
        'mnemonic_aliases': {},
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py ebpf',
            'upstream': url,
            'revision': 'RFC 9669 (October 2024)',
        },
        'oracle': {
            'tool': 'RFC 9669 byte decoder + reference eBPF VM + EM_BPF ELF64 check',
            'spike': 'spikes/wave3_check.py',
            'dis_roundtrip': False,
            'semantics_spike': None,
            'smt_prover': None,
        },
        'manuals': [
            {
                'id': 'rfc-9669',
                'title': 'RFC 9669: BPF Instruction Set Architecture (ISA)',
                'revision': 'October 2024',
                'url': 'https://www.rfc-editor.org/rfc/rfc9669.html',
            }
        ],
        'register_classes': {
            'implemented': {
                'reg': '64-bit eBPF registers (r0..r10; r10 is read-only frame pointer)',
            },
            'missing': [],
        },
        'families': families,
    }


# ============================================================================
# 6. SPIR-V (planned target ISA – official Khronos SPIRV-Headers JSON grammar)
# ============================================================================

def extract_spirv():
    url = 'https://raw.githubusercontent.com/KhronosGroup/SPIRV-Headers/main/include/spirv/unified1/spirv.core.grammar.json'
    data = json.loads(fetch_text(url, timeout=60))
    by_class = {}
    for insn in data.get('instructions', []):
        cls = insn.get('class', 'Miscellaneous')
        if cls == '@exclude':
            continue
        # Only core (non-vendor-extension) instructions for the baseline catalog
        if insn.get('extensions') and not insn.get('version'):
            continue
        by_class.setdefault(cls, set()).add(insn['opname'])

    families = []
    for cls in sorted(by_class):
        fid = re.sub(r'[^a-z0-9]+', '-', cls.lower()).strip('-')
        families.append({
            'id': fid,
            'name': f'SPIR-V {cls}',
            'extension': 'Core',
            'manual_ref': f'spirv-spec: §3.42 ({cls})',
            'instructions': sorted(by_class[cls]),
        })

    return {
        'schema_version': 2,
        'isa': 'spirv',
        'name': 'SPIR-V (Khronos Unified Core)',
        'status': 'planned',
        'kind': 'target',
        'library': None,
        'lira_library': None,
        'internal_prefixes': [],
        'internal_rules': [],
        'pseudo_rules': [],
        'mnemonic_aliases': {},
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py spirv',
            'upstream': url,
            'revision': f"{data.get('major_version', 1)}.{data.get('minor_version', 6)} rev {data.get('revision', 0)}",
        },
        'oracle': {
            'tool': 'spirv-val (Khronos SPIRV-Tools)',
            'spike': 'spikes/spirv_check.py (planned)',
            'dis_roundtrip': False,
            'semantics_spike': None,
            'smt_prover': None,
        },
        'manuals': [
            {
                'id': 'spirv-spec',
                'title': 'Khronos SPIR-V Specification (Unified1)',
                'revision': f"{data.get('major_version', 1)}.{data.get('minor_version', 6)}",
                'url': 'https://registry.khronos.org/SPIR-V/specs/unified1/SPIRV.html',
            }
        ],
        'register_classes': {
            'implemented': {},
            'missing': ['ssa id / type id / result id (ghost counter-allocated)'],
        },
        'families': families,
    }


# ============================================================================
# 7. CUDA Tile IR (official NVIDIA cuda-tile)
# ============================================================================

def extract_tileir():
    url = f'{tileir_spec.UPSTREAM}/BytecodeOpcodes.td'
    txt = tileir_spec.read('BytecodeOpcodes.td')
    opcodes = tileir_spec.opcodes(txt)
    public_ops = [op.mnemonic for op in opcodes if op.family == 'Public']
    preview_ops = [op.mnemonic for op in opcodes if op.family == 'Preview']
    profiles = tileir_spec.fixed_profiles(txt, tileir_spec.read('Ops.td'), tileir_spec.read('AttrDefs.td'))
    records = tileir_spec.record_encodings(txt, tileir_spec.read('PreviewOps.td'), tileir_spec.read('PreviewFeatures.td'))
    supported = {f'tileir.{name}': [name] for name in tileir_spec.STRUCTURAL_OPS}
    supported.update({f'tileir.preview.{name}': [name] for name in tileir_spec.PREVIEW_STRUCTURAL_OPS})
    supported.update({forms[0][1].opcode.head: [forms[0][1].opcode.mnemonic] for forms in profiles})
    supported.update({op.head: [op.mnemonic] for op, _, _ in records})
    aliases = dict(sorted(supported.items()))

    families = [
        {
            'id': 'tileir-public',
            'name': 'CUDA Tile IR Public Bytecode Operations (0x0–0xFFF)',
            'extension': 'Public',
            'manual_ref': 'cuda-tile-spec: BytecodeOpcodes.td (PublicOpcode)',
            'instructions': sorted(set(public_ops)),
        }
    ]
    if preview_ops:
        families.append({
            'id': 'tileir-preview',
            'name': 'CUDA Tile IR Public Preview Operations (13.5 SIMT opt-in)',
            'extension': 'Preview',
            'manual_ref': 'cuda-tile-spec: BytecodeOpcodes.td (PreviewOpcode)',
            'notes': 'SIMT opt-in. Exact Tile IR 13.5 with the public-preview tag. Requires --preview=simt for NVIDIA tools.',
            'instructions': sorted(set(preview_ops)),
        })

    return {
        'schema_version': 2,
        'isa': 'tileir',
        'name': 'NVIDIA CUDA Tile IR Bytecode',
        'status': 'implemented',
        'kind': 'target',
        'library': 'lib/tileir.fi',
        'lira_library': None,
        'internal_prefixes': ['tileir.field.'],
        'internal_rules': [],
        'pseudo_rules': ['tileir.block', 'tileir.end', 'tileir.header', 'tileir.region',
                         'tileir.section', 'tileir.sleb', 'tileir.uleb'],
        'mnemonic_aliases': aliases,
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py tileir',
            'upstream': url,
            'revision': 'main',
        },
        'oracle': {
            'tool': 'Offline bytecode decoder; NVIDIA cuda-tile-translate / tileiras when installed',
            'spike': 'spikes/gen_isa_diff.py tileir',
            'dis_roundtrip': False,
            'semantics_spike': None,
            'smt_prover': None,
        },
        'manuals': [
            {
                'id': 'cuda-tile-spec',
                'title': 'NVIDIA CUDA Tile IR Specification, §5 Binary Format',
                'revision': 'CUDA 13.5 (13.1–13.5 public bytecode and 13.5 public-preview SIMT)',
                'url': 'https://docs.nvidia.com/cuda/tile-ir/13.5/sections/bytecode.html',
            }
        ],
        'register_classes': {
            'implemented': {},
            'missing': ['tile / tensor_view / partition_view / token SSA value classes'],
        },
        'families': families,
    }


def extract_air():
    revision = 'llvmorg-13.0.1'
    url = f'https://raw.githubusercontent.com/llvm/llvm-project/{revision}/llvm/docs/LangRef.rst'
    text = fetch_text(url)
    _, marker, reference = text.partition('\nInstruction Reference\n')
    reference, end_marker, _ = reference.partition('\nIntrinsic Functions\n')
    if not marker or not end_marker:
        raise ValueError('LLVM Language Reference instruction section is incomplete')

    sections = re.split(r'^([A-Z][^\n]+)\n-+\n', reference, flags=re.M)
    instructions = re.compile(r"^'``([a-z][a-z0-9_]*)(?: \.\. to)?``' Instruction\n\^+$", re.M)
    families = []
    for name, body in zip(sections[1::2], sections[2::2]):
        families.append({
            'id': name.lower().replace(' ', '-'),
            'name': name,
            'extension': 'LLVM IR',
            'manual_ref': f'llvm-langref: {name}',
            'instructions': sorted(instructions.findall(body)),
        })

    supported = (
        'add', 'sub', 'mul', 'udiv', 'sdiv', 'urem', 'srem',
        'shl', 'lshr', 'ashr', 'and', 'or', 'xor',
        'fadd', 'fsub', 'fmul', 'fdiv', 'frem', 'load', 'store', 'icmp', 'select', 'phi', 'ret',
    )
    catalog = {mnemonic for family in families for mnemonic in family['instructions']}
    aliases = {f'air.{name}': [name] for name in supported}
    aliases['air.guard'] = ['br']
    aliases['air.br'] = ['br']
    aliases['air.cbr'] = ['br']
    if len(catalog) != 65 or not set(supported + ('br',)) <= catalog:
        raise ValueError('unexpected LLVM 13.0.1 instruction catalog')

    return {
        'schema_version': 2,
        'isa': 'air',
        'name': 'Apple Metal AIR 2.5 Compute',
        'status': 'implemented',
        'kind': 'target',
        'library': 'lib/air.fi',
        'lira_library': None,
        'internal_prefixes': ['air.bc.', 'air.md.', 'air.module.', 'air.type.'],
        'internal_rules': [
            'air.address', 'air.binary', 'air.in.body', 'air.metadata',
            'air.require', 'air.require.block', 'air.require.distinct', 'air.require.phi',
            'air.ssa', 'air.types',
        ],
        'pseudo_rules': ['air.kernel', 'air.buffer', 'air.const.i32', 'air.const.f32', 'air.block'],
        'mnemonic_aliases': aliases,
        'spec_source': {
            'extractor': 'tools/extract_isa_spec.py air',
            'upstream': url,
            'revision': revision,
            'notes': 'LLVM IR is the coverage catalog. Apple tools validate AIR-specific metadata and compatibility.',
        },
        'oracle': {
            'tool': 'LLVM 18 llvm-as / llvm-dis / llvm-diff on Ubuntu; Apple Metal compiler, validator and GPU on macOS',
            'spike': 'spikes/air_check.py',
            'dis_roundtrip': False,
            'semantics_spike': None,
            'smt_prover': None,
        },
        'manuals': [
            {
                'id': 'llvm-langref',
                'title': 'LLVM Language Reference Manual',
                'revision': 'LLVM 13.0.1',
                'url': 'https://releases.llvm.org/13.0.1/docs/LangRef.html',
            },
            {
                'id': 'llvm-bitcode',
                'title': 'LLVM Bitcode File Format',
                'revision': 'LLVM 18.1.8',
                'url': 'https://releases.llvm.org/18.1.8/docs/BitCodeFormat.html',
            },
            {
                'id': 'metal-msl',
                'title': 'Metal Shading Language Specification',
                'revision': '2026-06-04',
                'url': 'https://developer.apple.com/metal/Metal-Shading-Language-Specification.pdf',
            },
        ],
        'register_classes': {'implemented': {}, 'missing': []},
        'families': families,
    }


EXTRACTORS = {
    'rv64': extract_rv64,
    'x64': extract_x64,
    'a64': extract_a64,
    'wasm': extract_wasm,
    'ebpf': extract_ebpf,
    'spirv': extract_spirv,
    'tileir': extract_tileir,
    'air': extract_air,
    'llvm': llvm_spec.manifest,
}


def main():
    ap = argparse.ArgumentParser(description='Extract formal Schema v2 ISA manifests from official upstream specs.')
    ap.add_argument('isas', nargs='*', help=f'ISAs to extract ({", ".join(sorted(EXTRACTORS))})')
    ap.add_argument('--all', action='store_true', help='Extract all supported ISAs')
    ap.add_argument('--list', action='store_true', help='List supported ISA extractors')
    ap.add_argument('--dry-run', action='store_true', help='Print extracted JSON to stdout instead of writing')
    args = ap.parse_args()

    if args.list:
        for k in sorted(EXTRACTORS):
            print(k)
        return

    targets = sorted(EXTRACTORS) if args.all else args.isas
    if not targets:
        ap.error('specify one or more ISAs or --all (see --list)')

    os.makedirs(ISA_DIR, exist_ok=True)
    for isa in targets:
        if isa not in EXTRACTORS:
            print(f'unknown ISA extractor: {isa} (available: {", ".join(sorted(EXTRACTORS))})', file=sys.stderr)
            sys.exit(2)
        print(f'extracting {isa}...', file=sys.stderr)
        doc = EXTRACTORS[isa]()
        total = sum(len(f['instructions']) for f in doc['families'])
        if args.dry_run:
            print(json.dumps(doc, indent=2))
        else:
            out_path = os.path.join(ISA_DIR, f'{isa}.json')
            with open(out_path, 'w', encoding='utf-8') as f:
                json.dump(doc, f, indent=2)
                f.write('\n')
            print(f'wrote {os.path.relpath(out_path, ROOT)}: {len(doc["families"])} families, {total} formal instructions', file=sys.stderr)


if __name__ == '__main__':
    main()
