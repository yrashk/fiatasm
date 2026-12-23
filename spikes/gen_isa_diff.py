#!/usr/bin/env python3
"""Offline black-box LLVM MC (`clang`) differential verifier for generated ISA rules (`lib/gen/*-ext.fi`).

Parses every public rule directly from `lib/gen/{rv64,a64,x64}-ext.fi` (100% offline, no network
or cache required), synthesizes a valid operand instance for both Fiat and `clang -x assembler`,
extracts `.text` from the ELF64 `.o` in pure Python, and asserts 0 byte diffs.

Also verifies negative cases (out-of-range immediates, mismatched register classes) are rejected.

Usage:
  python3 spikes/gen_isa_diff.py                # verify all generated ISAs
  python3 spikes/gen_isa_diff.py rv64 a64 x64   # verify selected ISAs
"""
import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT0 = os.path.join(ROOT, 'build', 'fiat0')
RULE_RE = re.compile(r'^\s*rule\s+([A-Za-z0-9_.]+)(.*)$')


def extract_elf_text(obj_bytes):
    """Extract raw `.text` section bytes from an ELF64 little-endian object file."""
    assert obj_bytes[:4] == b'\x7fELF' and obj_bytes[4] == 2 and obj_bytes[5] == 1, 'expected ELF64 LE'
    e_shoff = struct.unpack_from('<Q', obj_bytes, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from('<HHH', obj_bytes, 58)

    def shdr(i):
        off = e_shoff + i * e_shentsize
        return struct.unpack_from('<IIQQQQIIQQ', obj_bytes, off)

    shstr_off = shdr(e_shstrndx)[4]
    for i in range(e_shnum):
        sh = shdr(i)
        name_off = shstr_off + sh[0]
        end = obj_bytes.index(b'\x00', name_off)
        name = obj_bytes[name_off:end].decode('ascii', errors='replace')
        if name == '.text':
            return obj_bytes[sh[4]:sh[4] + sh[5]]
    raise RuntimeError('.text section not found in ELF object')


def clang_assemble(target_args, asm_lines):
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'in.s')
        obj = os.path.join(td, 'out.o')
        with open(src, 'w', encoding='utf-8') as f:
            f.write('.text\n')
            for line in asm_lines:
                f.write(line + '\n')
        cmd = ['clang', '-x', 'assembler'] + target_args + ['-c', src, '-o', obj]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            return None, r.stderr.strip()
        return extract_elf_text(open(obj, 'rb').read()), ''


def fiat_assemble(lib_rel, stmts):
    libs = [lib_rel] if isinstance(lib_rel, str) else list(lib_rel)
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'in.fi')
        out = os.path.join(td, 'out.bin')
        with open(src, 'w', encoding='utf-8') as f:
            for lr in libs:
                f.write(f'include "{os.path.join(ROOT, lr)}"\n')
            for s in stmts:
                f.write(s + '\n')
        r = subprocess.run([FIAT0, src, out], capture_output=True, text=True)
        if r.returncode != 0:
            return None, r.stderr.strip()
        return open(out, 'rb').read(), ''


def _synth_cases_from_gen(isa, gen_rel=None):
    """Parse a lib/gen/*.fi file directly and synthesize (fiat_stmt, oracle_stmt, head) pairs."""
    path = os.path.join(ROOT, gen_rel or os.path.join('lib', 'gen', f'{isa}-ext.fi'))
    base_isa = isa.split('-', 1)[0]
    cases = []
    a64_pools = {
        'reg': (['x3', 'x4', 'x5', 'x6'], ['x3', 'x4', 'x5', 'x6']),
        'wreg': (['w1', 'w2', 'w7', 'w8'], ['w1', 'w2', 'w7', 'w8']),
        'freg': (['d1', 'd2', 'd3', 'd4'], ['d1', 'd2', 'd3', 'd4']),
        'sreg': (['f1', 'f2', 'f3', 'f4'], ['s1', 's2', 's3', 's4']),
        'breg': (['b1', 'b2', 'b3', 'b4'], ['b1', 'b2', 'b3', 'b4']),
        'hreg': (['h1', 'h2', 'h3', 'h4'], ['h1', 'h2', 'h3', 'h4']),
        'qreg': (['q1', 'q2', 'q3', 'q4'], ['q1', 'q2', 'q3', 'q4']),
        'preg': (['p1', 'p2', 'p3', 'p4'], ['p1', 'p2', 'p3', 'p4']),
        'pm': (['p1.m', 'p2.m', 'p3.m', 'p4.m'], ['p1/m', 'p2/m', 'p3/m', 'p4/m']),
        'pz': (['p1.z', 'p2.z', 'p3.z', 'p4.z'], ['p1/z', 'p2/z', 'p3/z', 'p4/z']),
    }
    for arr in ('8b', '16b', '4h', '8h', '2s', '4s', '1d', '2d', '1q'):
        a64_pools[f'v{arr}'] = ([f'v{i}.{arr}' for i in range(1, 6)], [f'v{i}.{arr}' for i in range(1, 6)])
    for arr in ('b', 'h', 's', 'd', 'q'):
        a64_pools[f'z{arr}'] = ([f'z{i}.{arr}' for i in range(1, 6)], [f'z{i}.{arr}' for i in range(1, 6)])
    for arr in ('b', 'h', 's', 'd'):
        a64_pools[f'p{arr}'] = ([f'p{i}.{arr}' for i in range(1, 6)], [f'p{i}.{arr}' for i in range(1, 6)])

    pools = {
        'rv64': {
            'reg': (['x5', 'x6', 'x7', 'x8'], ['x5', 'x6', 'x7', 'x8']),
            'freg': (['f5', 'f6', 'f7', 'f8'], ['f5', 'f6', 'f7', 'f8']),
            'vreg': (['v8', 'v16', 'v24', 'v0'], ['v8', 'v16', 'v24', 'v0']),
        },
        'a64': a64_pools,
        'x64': {
            'reg': (['rax', 'rcx', 'rdx', 'r9'], ['rax', 'rcx', 'rdx', 'r9']),
            'reg32': (['eax', 'ecx', 'edx', 'r9d'], ['eax', 'ecx', 'edx', 'r9d']),
            'reg16': (['ax', 'cx', 'dx', 'r9w'], ['ax', 'cx', 'dx', 'r9w']),
            'reg8': (['al', 'cl', 'dl', 'r9b'], ['al', 'cl', 'dl', 'r9b']),
            'xmm': (['xmm1', 'xmm2', 'xmm3', 'xmm10'], ['xmm1', 'xmm2', 'xmm3', 'xmm10']),
            'ymm': (['ymm1', 'ymm2', 'ymm3', 'ymm10'], ['ymm1', 'ymm2', 'ymm3', 'ymm10']),
            'zmm': (['zmm1', 'zmm2', 'zmm3', 'zmm10'], ['zmm1', 'zmm2', 'zmm3', 'zmm10']),
            'kreg': (['k1', 'k2', 'k3', 'k4'], ['k1', 'k2', 'k3', 'k4']),
        },
    }[base_isa]

    lines = open(path, encoding='utf-8').readlines()
    for li, line in enumerate(lines):
        m = RULE_RE.match(line)
        if not m:
            continue
        head = m.group(1)
        if head.startswith(('x.', 'a.', 'rv.')):
            continue
        pat = m.group(2).split('=>', 1)[0].split(';', 1)[0].strip()
        if not pat:
            if base_isa == 'rv64' and head == 'fence':
                cases.append(('fence', '.option norvc\nfence iorw, iorw', head))
            elif base_isa == 'rv64' and head.startswith('c.'):
                cases.append((head, f'.option rvc\n{head}', head))
            elif base_isa == 'rv64':
                cases.append((head, f'.option norvc\n{head}', head))
            elif base_isa == 'a64' and head == 'dmb.ish':
                cases.append(('dmb.ish', 'dmb ish', head))
            else:
                cases.append((head, head, head))
            continue

        # Detect tied-register asserts (e.g. `assert o0 == o2` in SVE destructive forms)
        tied = {}
        if '=>' not in line:
            for nxt in lines[li + 1:li + 5]:
                if nxt.strip() == 'end':
                    break
                am = re.match(r'^\s*assert\s+([A-Za-z0-9_]+)\s*==\s*([A-Za-z0-9_]+)\s*$', nxt)
                if am:
                    tied[am.group(2)] = am.group(1)

        ops = [o.strip() for o in pat.split(',')]
        used = {}
        var_chosen = {}

        def take_reg(cls):
            if base_isa == 'rv64' and cls == 'vreg' and used.get(cls, 0) == 0 and (head.startswith('vl8re') or head == 'vs8r.v'):
                used[cls] = 1
                return 'v8', 'v8'
            i = used.get(cls, 0)
            used[cls] = i + 1
            return pools[cls][0][i], pools[cls][1][i]

        # Special syntax mappings between Fiat and GNU/LLVM assembler
        if base_isa == 'a64' and head == 'mrs':
            cases.append(('mrs x3, 3, 3, 13, 0, 2', 'mrs x3, s3_3_c13_c0_2', head))
            continue
        if base_isa == 'a64' and head == 'msr':
            cases.append(('msr 3, 3, 13, 0, 2, x3', 'msr s3_3_c13_c0_2, x3', head))
            continue
        if base_isa == 'a64' and head == 'sys':
            cases.append(('sys 3, 7, 4, 1, x3', 'sys #3, c7, c4, #1, x3', head))
            continue
        if base_isa == 'a64' and head == 'sysl':
            cases.append(('sysl x3, 3, 7, 4, 1', 'sysl x3, #3, c7, c4, #1', head))
            continue
        if base_isa == 'a64' and head in ('casp', 'caspa', 'caspal', 'caspl'):
            p = 'x' if ':reg' in ops[0] else 'w'
            cases.append((f'{head} {p}2, {p}3, {p}4, {p}5, [x6]', f'{head} {p}2, {p}3, {p}4, {p}5, [x6]', head))
            continue
        if base_isa == 'a64' and len(ops) == 3 and ops[0].startswith('o0:z') and ops[2] == '[o2:reg]':
            # SVE predicated load/store: ld1b z1.d, p1.z, [x3] -> ld1b { z1.d }, p1/z, [x3]
            arr_l = ops[0].split(':z', 1)[1]
            is_z = ops[1].endswith(':pz')
            ps, gs = ('p1.z', 'p1/z') if is_z else ('p1', 'p1')
            cases.append((f'{head} z1.{arr_l}, {ps}, [x3]', f'{head} {{ z1.{arr_l} }}, {gs}, [x3]', head))
            continue
        if base_isa == 'x64' and head in ('jmp.short', 'jmp.near') and ops == ['t']:
            if head == 'jmp.short':
                cases.append(('jmp.short $', '1:\njmp 1b', head))
            else:
                cases.append(('jmp.near $', '.byte 0xe9\n.long -5', head))
            continue
        if base_isa == 'x64' and ops == ['t']:
            cases.append((f'{head} $', f'1:\n{head} 1b', head))
            continue
        if base_isa == 'x64' and head in ('push', 'pop') and ops == ['r:reg']:
            cases.append((f'{head} r8', f'{head} r8', head))
            continue
        if base_isa == 'x64' and head in ('lock.cmpxchg', 'lock.xadd') and ops == ['[b:reg + o]', 's:reg']:
            op = head.split('.', 1)[1]
            cases.append((f'{head} [rdx + 8], rcx', f'lock {op} qword ptr [rdx + 8], rcx', head))
            continue
        if base_isa == 'x64' and head == 'test' and ops == ['d:reg', 'v']:
            cases.append(('test rcx, 3', 'test rcx, 3', head))
            continue
        if base_isa == 'x64' and head == 'xchg' and ops == ['d:reg', 's:reg']:
            cases.append(('xchg rax, r9', 'xchg rax, r9', head))
            cases.append(('xchg rdi, rdi', 'xchg rdi, rdi', head))
            continue
        if base_isa == 'x64' and head == 'xchg' and ops == ['[b:reg + o]', 's:reg']:
            cases.append(('xchg [rdx + 8], rcx', 'xchg qword ptr [rdx + 8], rcx', head))
            continue
        if base_isa == 'x64' and head in ('movsd', 'movss') and ops == ['d:xmm', 's:xmm']:
            cases.append((f'{head} xmm8, xmm1', f'{head} xmm8, xmm1', head))
            continue
        if base_isa == 'x64' and head in ('movsd', 'movss') and ops == ['d:xmm', '[b:reg + o]']:
            cases.append((f'{head} xmm8, [rdx + 8]', f'{head} xmm8, [rdx + 8]', head))
            continue
        if base_isa == 'x64' and head in ('movsd', 'movss') and ops == ['[b:reg + o]', 's:xmm']:
            cases.append((f'{head} [rdx + 8], xmm8', f'{head} [rdx + 8], xmm8', head))
            continue
        if base_isa == 'x64' and head == 'movsx' and ops == ['d:reg', 's:reg32']:
            cases.append(('movsx rdi, esi', 'movsxd rdi, esi', head))
            continue
        if base_isa == 'x64' and head in ('shl', 'shr', 'sar') and ops == ['d:reg', '"cl"']:
            cases.append((f'{head} rdi, cl', f'{head} rdi, cl', head))
            continue
        if base_isa == 'x64' and head.startswith('set') and ops == ['d:reg8']:
            cases.append((f'{head} sil', f'{head} sil', head))
            continue
        if base_isa == 'a64' and head in ('adr', 'adrp'):
            cases.append((f'{head} x5, $', f'{head} x5, .', head))
            continue
        if base_isa == 'a64' and head in ('b', 'bl'):
            cases.append((f'{head} $', f'{head} .', head))
            continue
        if base_isa == 'a64' and head in ('cbz', 'cbnz'):
            cases.append((f'{head} x5, $', f'{head} x5, .', head))
            continue
        if base_isa == 'a64' and head == 'svc':
            cases.append(('svc 3', 'svc #3', head))
            continue
        if base_isa == 'a64' and head.startswith('b.'):
            cases.append((f'{head} $', f'{head} .', head))
            continue
        if base_isa == 'a64' and head.startswith('csel.'):
            cc = head.split('.', 1)[1]
            cases.append((f'{head} x5, x6, x7', f'csel x5, x6, x7, {cc}', head))
            continue
        if base_isa == 'a64' and head.startswith('cset.'):
            cc = head.split('.', 1)[1]
            cases.append((f'{head} x5', f'cset x5, {cc}', head))
            continue
        if base_isa == 'a64' and head == 'add.lo12':
            cases.append(('add.lo12 x5, x6, 24', 'add x5, x6, #24', head))
            continue
        if base_isa == 'a64' and head in ('and.imm', 'orr.imm', 'eor.imm'):
            op = head.split('.', 1)[0]
            cases.append((f'{head} x5, x6, 1, 0, 7', f'{op} x5, x6, #0xff', head))
            continue
        if base_isa == 'a64' and head in ('lsl', 'lsr', 'asr'):
            cases.append((f'{head} x5, x6, 3', f'{head} x5, x6, #3', head))
            continue
        if base_isa == 'a64' and head in ('ubfx', 'sbfx', 'bfi'):
            cases.append((f'{head} x5, x6, 4, 8', f'{head} x5, x6, #4, #8', head))
            continue
        if base_isa == 'a64' and head in ('ldp', 'stp'):
            cases.append((f'{head} x5, x6, [x7 + 16]', f'{head} x5, x6, [x7, #16]', head))
            continue
        if base_isa == 'a64' and head in ('ld1', 'ld2', 'ld3', 'ld4', 'st1', 'st2', 'st3', 'st4', 'ld1r', 'ld2r', 'ld3r', 'ld4r') and ops[-1] == '[b:reg]':
            # NEON structure load/store: ld2 v1.4s, v2.4s, [x3] -> ld2 { v1.4s, v2.4s }, [x3]
            arr_l = ops[0].split(':v', 1)[1]
            nregs = len(ops) - 1
            rs = ', '.join(f'v{1 + k}.{arr_l}' for k in range(nregs))
            cases.append((f'{head} {rs}, [x3]', f'{head} {{ {rs} }}, [x3]', head))
            continue
        if base_isa == 'rv64' and head == 'fence' and ops == ['pred', 'succ']:
            cases.append(('fence 3, 3', '.option norvc\nfence rw, rw', head))
            continue
        if base_isa == 'rv64' and head.startswith('c.'):
            if head == 'c.addi4spn':
                cases.append(('c.addi4spn x8, 16', '.option rvc\nc.addi4spn x8, sp, 16', head))
            elif head == 'c.addi16sp':
                cases.append(('c.addi16sp 16', '.option rvc\nc.addi16sp sp, 16', head))
            elif head in ('c.lw', 'c.ld'):
                cases.append((f'{head} x8, [x9 + 24]', f'.option rvc\n{head} x8, 24(x9)', head))
            elif head in ('c.sw', 'c.sd'):
                cases.append((f'{head} [x8 + 24], x9', f'.option rvc\n{head} x9, 24(x8)', head))
            elif head in ('c.lwsp', 'c.ldsp', 'c.swsp', 'c.sdsp'):
                cases.append((f'{head} x8, 24', f'.option rvc\n{head} x8, 24(sp)', head))
            elif head == 'c.j':
                cases.append(('c.j 0', '.option rvc\nc.j .', head))
            elif head in ('c.beqz', 'c.bnez'):
                cases.append((f'{head} x8, 0', f'.option rvc\n{head} x8, .', head))
            elif ops == ['d:reg', 'imm']:
                cases.append((f'{head} x8, 3', f'.option rvc\n{head} x8, 3', head))
            elif ops == ['d:reg', 's2:reg']:
                cases.append((f'{head} x8, x9', f'.option rvc\n{head} x8, x9', head))
            elif ops == ['s1:reg']:
                cases.append((f'{head} x8', f'.option rvc\n{head} x8', head))
            else:
                raise RuntimeError(f'unhandled rv64c rule {head} {ops}')
            continue
        if base_isa == 'rv64' and head in ('lui', 'auipc'):
            cases.append((f'{head} x5, 0x12345000', f'.option norvc\n{head} x5, 0x12345', head))
            continue
        if base_isa == 'rv64' and head == 'jal':
            cases.append(('jal x5, $', '.option norvc\njal x5, .', head))
            continue
        if base_isa == 'rv64' and head in ('beq', 'bne', 'blt', 'bge', 'bltu', 'bgeu'):
            cases.append((f'{head} x5, x6, $', f'.option norvc\n{head} x5, x6, .', head))
            continue
        if base_isa == 'rv64' and len(ops) == 2 and ops[0].startswith('[') and ('+ imm]' in ops[0] or '+ o]' in ops[0]):
            # Store: fsw [s1:reg + imm], s2:freg  or  sb [b:reg + o], s:reg
            f_b, g_b = take_reg('reg')
            src_cls = ops[1].split(':', 1)[1].strip()
            f_s, g_s = take_reg(src_cls)
            cases.append((f'{head} [{f_b} + 24], {f_s}', f'.option norvc\n{head} {g_s}, 24({g_b})', head))
            continue

        f_ops, g_ops = [], []
        for op in ops:
            if op.startswith('[') and op.endswith(']'):
                inner = op[1:-1].strip()
                if '+ imm' in inner or '+ o' in inner:
                    cls = inner.split('+', 1)[0].strip().split(':', 1)[1]
                    fr, gr = take_reg(cls)
                    f_ops.append(f'[{fr} + 24]')
                    g_ops.append(f'24({gr})')
                else:
                    cls = inner.split(':', 1)[1]
                    fr, gr = take_reg(cls)
                    f_ops.append(f'[{fr}]')
                    g_ops.append(f'({gr})' if base_isa == 'rv64' else f'[{gr}]')
            elif ':' in op:
                vname, cls = [x.strip() for x in op.split(':', 1)]
                if vname in tied and tied[vname] in var_chosen:
                    fr, gr = var_chosen[tied[vname]]
                    if cls == 'wreg' and fr.startswith('x'):
                        fr = 'w' + fr[1:]
                        gr = 'w' + gr[1:]
                    elif cls == 'reg' and fr.startswith('w'):
                        fr = 'x' + fr[1:]
                        gr = 'x' + gr[1:]
                else:
                    fr, gr = take_reg(cls)
                var_chosen[vname] = (fr, gr)
                f_ops.append(fr)
                g_ops.append(gr)
            elif op == 'rm':
                f_ops.append('1')
                g_ops.append('rtz')
            elif op == 'csr':
                f_ops.append('0x001')
                g_ops.append('0x001')
            elif op in ('zimm', 'n'):
                f_ops.append('13')
                g_ops.append('13')
            elif op == 'vtype':
                f_ops.append('0x0D0')
                g_ops.append('e32, m1, ta, ma')
            elif op == 'avl':
                f_ops.append('4')
                g_ops.append('4')
            elif op == 'cond':
                f_ops.append('0')
                g_ops.append('eq')
            elif op == 'nzcv':
                f_ops.append('0')
                g_ops.append('#0')
            elif op == 'opt':
                f_ops.append('15')
                g_ops.append('#15')
            elif op == 'z':
                f_ops.append('0')
                g_ops.append('#0.0' if head.startswith('f') else '#0')
            elif op in ('imm', 'uimm', 'idx', 'immr', 'imms', 'sh', 'mask', 'v', 'o'):
                if base_isa == 'a64':
                    f_ops.append('3')
                    g_ops.append('#3')
                else:
                    f_ops.append('3')
                    g_ops.append('3')
            else:
                raise RuntimeError(f'unhandled operand {op!r} in {isa} rule {head}')

        if base_isa == 'rv64' and any(head.startswith(p) for p in ('vadc.', 'vmadc.', 'vsbc.', 'vmsbc.', 'vmerge.', 'vfmerge.')):
            if head.endswith(('vvm', 'vxm', 'vim', 'vfm')):
                g_ops.append('v0')
        cases.append((f'{head} ' + ', '.join(f_ops), f'{head} ' + ', '.join(g_ops), head))
    return cases


A64_SIMD_MARCH = (
    'armv9-a+sve+sve2+sve2-aes+sve2-bitperm+sve2-sha3+sve2-sm4'
    '+fp16+bf16+i8mm+dotprod+crypto+sha3+sm4+f32mm+f64mm+fcma+jscvt+rcpc+lse+flagm+fp16fml'
)

ORACLE_CONFIG = {
    'rv64': {
        'lib': 'lib/rv64.fi',
        'gen': 'lib/gen/rv64-ext.fi',
        'clang': ['--target=riscv64-linux-gnu', '-march=rv64gc_zba_zbb_zbc_zbs', '-mno-relax'],
        'negatives': [
            'addiw x5, x6, 4096',
            'slliw x5, x6, 32',
            'rori x5, x6, 64',
            'csrrw x5, 4096, x6',
            'csrrwi x5, 1, 32',
            'fadd.s x5, f6, f7',
            'addw f5, x6, x7',
            'fence 16, 0',
        ],
    },
    'rv64-vec': {
        'lib': ['lib/rv64.fi', 'lib/gen/rv64-vec.fi'],
        'gen': 'lib/gen/rv64-vec.fi',
        'clang': ['--target=riscv64-linux-gnu', '-march=rv64gv'],
        'negatives': [
            'vadd.vv x5, v2, v3',
            'vadd.vi v1, v2, 16',
            'vsll.vi v1, v2, 32',
        ],
    },
    'a64': {
        'lib': 'lib/a64.fi',
        'gen': 'lib/gen/a64-ext.fi',
        'clang': ['--target=aarch64-linux-gnu', '-march=armv8.7-a+crc+crypto+lse+fp16+dotprod+pauth+rcpc+cssc+ras'],
        'negatives': [
            'crc32b x0, w1, w2',
            'madd w0, x1, x2, x3',
            'brk 65536',
        ],
    },
    'a64-simd': {
        'lib': ['lib/a64.fi', 'lib/gen/a64-simd.fi'],
        'gen': 'lib/gen/a64-simd.fi',
        'clang': ['--target=aarch64-linux-gnu', f'-march={A64_SIMD_MARCH}'],
        'negatives': [
            'add v1.4s, v2.2d, v3.4s',
            'add z1.s, p1.m, z2.s, z3.s',
        ],
    },
    'x64': {
        'lib': 'lib/x64.fi',
        'gen': 'lib/gen/x64-ext.fi',
        'clang': ['--target=x86_64-linux-gnu', '-masm=intel', '-mbmi', '-mbmi2', '-mavx2', '-mfma', '-msse4.2', '-mpopcnt', '-mlzcnt'],
        'negatives': [
            'andn rax, ebx, rcx',
            'vaddpd xmm0, ymm1, xmm2',
            'vblendpd xmm1, xmm2, xmm3, 256',
        ],
    },
    'x64-sse': {
        'lib': ['lib/x64.fi', 'lib/gen/x64-sse.fi'],
        'gen': 'lib/gen/x64-sse.fi',
        'clang': ['--target=x86_64-linux-gnu', '-masm=intel', '-msse4.2'],
        'negatives': [
            'addps rax, xmm1',
            'shufps xmm1, xmm2, 256',
        ],
    },
    'x64-avx512': {
        'lib': ['lib/x64.fi', 'lib/gen/x64-avx512.fi'],
        'gen': 'lib/gen/x64-avx512.fi',
        'clang': ['--target=x86_64-linux-gnu', '-masm=intel', '-mavx512f', '-mavx512dq', '-mavx512bw', '-mavx512vl'],
        'negatives': [
            'vpaddq zmm1, xmm2, zmm3',
            'vshuff32x4 zmm1, zmm2, zmm3, 256',
        ],
    },
}


def operand_variants(isa, cases):
    """Rename both sides of each differential case, preserving tied operands."""
    yield from cases
    seen = set(cases)
    for delta in (8, 16, 24):

        def rename(m):
            cls, num = m.groups()
            i = int(num)
            if isa.startswith('a64'):
                # p0..7 for governing predicates. Keep grouped vectors consecutive.
                if cls == 'p':
                    return 'p' + str((i + delta // 4) % 8)
                return cls + str(i + min(delta, 22))  # avoid special register 31
            if isa.startswith('rv64'):
                if cls == 'v':
                    # Whole register loads and widening ops need aligned groups.
                    return 'v' + str({8: 16, 16: 24, 24: 8}.get(i, i))
                if head.startswith('c.'):
                    return cls + str(8 + (i + delta // 4) % 8)
                return cls + str((i + delta) % 32)
            if isa == 'ebpf':
                return cls + str(1 + (i - 1 + delta) % 9) if 1 <= i <= 9 else m[0]
            if cls == 'k':
                return 'k' + str(8 - i)
            if cls == 'zmm' and i < 8:
                return cls + str(i + delta)
            # Independently exercise the extension bits of destination and
            # source fields. This also varies the length of VEX prefixes.
            high = delta == 8 or (delta == 16 and i == 1) or (delta == 24 and i != 1)
            return cls + str(i ^ 8 if high else i)

        def change(s):
            if isa.startswith('x64'):
                gprs = {'rax':'r15', 'rcx':'r14', 'rdx':'r13', 'r9':'r8',
                        'eax':'r15d', 'ecx':'r14d', 'edx':'r13d', 'r9d':'r8d',
                        'al':'r15b', 'cl':'r14b', 'dl':'r13b', 'r9b':'r8b'}
                if delta == 16:
                    gprs = {k:v for k,v in gprs.items() if k in ('rax', 'eax', 'al')}
                if delta == 24:
                    gprs = {k:v for k,v in gprs.items() if k not in ('rax', 'eax', 'al')}
                if s.endswith(', 3'):
                    s = s[:-1] + {8:'0', 16:'128', 24:'255'}[delta]
                s = re.sub(r'\b(?:'+'|'.join(gprs)+r')\b', lambda m: gprs[m[0]], s)
                pattern = 'xmm|ymm|zmm|k'
            elif isa == 'ebpf':
                pattern = 'r|w'
            else:
                pattern = '[xwdfbhqvszp]'
            return re.sub(r'\b(' + pattern + r')(\d+)\b', rename, s)

        for f, g, head in cases:
            if isa == 'x64' and (
                (head in ('shl', 'shr', 'sar') and f.endswith(', cl'))
                or (head == 'xchg' and '[' not in f)
                or (head in ('movsd', 'movss') and '[' not in f)
            ):
                continue
            oracle = change(g)
            if isa == 'rv64' and not head.startswith('c.'):
                oracle = '.option norvc\n' + oracle
            # With a high source LLVM can reverse a register move to save
            # one byte. Ask for the same load-direction VEX3 form as Fiat.
            if isa == 'x64' and re.fullmatch(r'vmov\w+ [xy]mm1, (?:[xy]mm10, )?[xy]mm1[01]', oracle):
                oracle = '{vex3} ' + oracle
            variant = change(f), oracle, head
            if variant[0] != f and variant not in seen:
                seen.add(variant)
                yield variant


def native_operand_cases(isa):
    """Handwritten forms. Generate equivalent source in each assembler's syntax."""
    if isa == 'x64':
        regs = 'rax rcx rdx rbx rsp rbp rsi rdi'.split() + [f'r{i}' for i in range(8, 16)]
        for i, dst in enumerate(regs):
            for src in regs:
                for op in 'add sub or and xor cmp imul test mov'.split():
                    text = f'{op} {dst}, {src}'
                    yield text, text, op
            for op in ('shl', 'shr', 'sar', 'rol', 'ror'):
                # LLVM uses an implicit-one form for 1, Fiat an explicit byte.
                for n in (0, 2, 31, 32, 63, 64, 65, 127, 128, 255):
                    text = f'{op} {dst}, {n}'
                    yield text, text, op
            for n in (-2147483648, -129, -128, 0, 127, 128, 2147483647):
                for src in regs:
                    text = f'imul {dst}, {src}, {n}'
                    yield text, text, 'imul'
            for index in regs:
                if index == 'rsp':
                    continue
                for scale in (1, 2, 4, 8):
                    # Explicit displacement avoids the optional no-disp form.
                    for disp in (-2147483648, -129, -128, 127, 128, 2147483647):
                        addr = f'[{dst} + {index} * {scale} + ({disp})]'
                        reg = regs[(i + scale) % 16]
                        for text in (f'mov {reg}, {addr}', f'mov {addr}, {reg}', f'lea {reg}, {addr}'):
                            yield text, text, 'SIB'
        return

    if isa == 'rv64':
        # Sweep all 12 displacement bits for both contiguous and split fields.
        for off in range(-2048, 2048):
            base, value = f'x{off % 32}', f'x{(off >> 5) % 32}'
            for op in ('lb', 'lh', 'lw', 'ld', 'lbu', 'lhu', 'lwu', 'sb', 'sh', 'sw', 'sd'):
                addr = f'[{base} + ({off})]'
                args = f'{value}, {addr}' if op.startswith('l') else f'{addr}, {value}'
                yield f'{op} {args}', f'{op} {value}, {off}({base})', op
        ops = 'add sub sll slt sltu xor srl sra or and mul div divu rem remu'
        count = 32
    elif isa == 'a64':
        for name, op, prefix, width in (
                ('ldr', 'ldr', 'x', 8), ('ldr4', 'ldr', 'w', 4), ('ldrh', 'ldrh', 'w', 2),
                ('ldrb', 'ldrb', 'w', 1), ('ldrsw', 'ldrsw', 'x', 4), ('ldrsh', 'ldrsh', 'x', 2),
                ('ldrsb', 'ldrsb', 'x', 1), ('str', 'str', 'x', 8), ('str4', 'str', 'w', 4),
                ('strh', 'strh', 'w', 2), ('strb', 'strb', 'w', 1),
                ('fldr', 'ldr', 'd', 8), ('fstr', 'str', 'd', 8)):
            for i in range(32):
                base = f'x{i}' if i != 31 else 'xzr'
                data = f'd{i}' if prefix == 'd' else base
                reg = f'{prefix}{i}' if prefix == 'd' or i != 31 else prefix+'zr'
                for off in (-256, -1, 0, 1, 255, 256, width * 4095):
                    yield (f'{name} {data}, [{base} + ({off})]',
                           f'{op} {reg}, [{"sp" if i == 31 else base}, #{off}]', name)
        ops = 'add sub and orr eor mul udiv sdiv lslv lsrv asrv rorv'
        count = 31
    else:
        return

    shifts = ('slli', 'srli', 'srai') if isa == 'rv64' else ('lsl', 'lsr', 'asr')
    for op in shifts:
        for n in range(64):
            for i in range(count):
                text = f'{op} x{i}, x{(i+n) % count}, {n}'
                yield text, text, op
    for op in ops.split():
        for i in range(count):
            for j in range(count):
                # Include destination aliases, equal sources and distinct triples.
                for dst in dict.fromkeys((i, j, (i+j+1) % count)):
                    text = f'{op} x{dst}, x{i}, x{j}'
                    yield text, text, op


def verify_isa(isa):
    cfg = ORACLE_CONFIG[isa]
    cases = _synth_cases_from_gen(isa, cfg.get('gen'))
    forms = len(cases)
    cases = list(operand_variants(isa, cases))

    def compare(rows):
        if not rows:
            return 0
        asm = [c[1] for c in rows]
        if isa.startswith('x64'):
            asm.insert(0, '.intel_syntax noprefix')
        if isa == 'rv64':
            asm.insert(0, '.option norvc')
        fb, fe = fiat_assemble(cfg['lib'], [c[0] for c in rows])
        gb, ge = clang_assemble(cfg['clang'], asm)
        if fb is not None and fb == gb:
            return 0
        if len(rows) > 1:
            mid = len(rows) // 2
            return compare(rows[:mid]) + compare(rows[mid:])
        f, g, head = rows[0]
        print(f'  DIFF [{head}]: fiat={f!r} ({fe or fb.hex()}) != oracle={g!r} ({ge or gb.hex()})')
        return 1

    # LLVM rejects a MOVPRFX followed by an unrelated instruction. Assemble
    # those prefixes alone so the rest of the vector corpus can stay batched.
    diffs = sum(compare([c]) for c in cases if c[2] == 'movprfx')
    diffs += compare([c for c in cases if c[2] != 'movprfx'])
    native = list(native_operand_cases(isa))
    if native:
        for i in range(0, len(native), 2048):
            diffs += compare(native[i:i+2048])
        print(f'gen-isa-diff [{isa}]: {len(native)} handwritten operand cases')

    neg_fail = 0
    for neg in cfg['negatives']:
        fb, _ = fiat_assemble(cfg['lib'], [neg])
        if fb is not None:
            print(f'  NEG FAIL: expected rejection for {neg!r}, got {fb.hex()}')
            neg_fail += 1

    status = 'OK' if (diffs == 0 and neg_fail == 0) else 'FAIL'
    print(f'gen-isa-diff [{isa}]: {forms} forms, {len(cases)} cases, {diffs} diffs, {len(cfg["negatives"]) - neg_fail}/{len(cfg["negatives"])} negatives rejected -> {status}')
    return diffs == 0 and neg_fail == 0


def verify_wasm():
    if not shutil.which('node'):
        print('gen-isa-diff [wasm]: SKIP (node not installed)')
        return True
    gen_path = os.path.join(ROOT, 'lib', 'gen', 'wasm-ext.fi')
    stmts = []
    for line in open(gen_path, encoding='utf-8'):
        m = RULE_RE.match(line)
        if not m:
            continue
        head = m.group(1)
        pat = m.group(2).split('=>', 1)[0].split(';', 1)[0].strip()
        if not pat:
            stmts.append(head)
        elif pat == 'bits':
            stmts.append(f'{head} 0')
        elif pat == 'lo, hi':
            stmts.append(f'{head} 0, 0')
        elif pat == 'a, o':
            stmts.append(f'{head} 0, 0')
        elif pat == 'a, o, lane':
            stmts.append(f'{head} 0, 0, 0')
        elif pat == 'lane':
            stmts.append(f'{head} 0')
        elif pat == 't':
            if head in ('block', 'loop'):
                stmts.append(f'{head} void\nfinish')
            else:
                stmts.append(f'{head} funcref')
        elif pat in ('x', 'mem', 'data', 'elem', 'tbl', 'n'):
            stmts.append(f'{head} 0')
        elif pat in ('data, mem', 'dst, src', 'elem, tbl', 'ty, tbl'):
            stmts.append(f'{head} 0, 0')
        elif head == 'i8x16.shuffle':
            stmts.append('i8x16.shuffle 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15')
        else:
            raise RuntimeError(f'unhandled wasm rule pattern: {head} {pat!r}')

    forms = len(stmts)
    for stmt in stmts[:]:
        name = stmt.split()[0]
        if name == 'v128.const':
            stmts.append(f'{name} 0x123456789abcdef, -1')
        elif name in ('f32.const', 'f64.const'):
            stmts.append(f'{name} 0x80000000')
        elif 'lane' in name and ' ' in stmt:
            if name.startswith('v128.'):
                lanes = 128 // int(re.search(r'(\d+)_lane', name)[1])
                stmts.append(f'{name} 0, 4294967295, {lanes-1}')
            else:
                lanes = int(re.search(r'x(\d+)\.', name)[1])
                stmts.append(f'{name} {lanes-1}')
        elif ('load' in name or 'store' in name) and stmt.endswith(' 0, 0'):
            stmts.extend(f'{name} 0, {off}' for off in (127, 128, 4294967295))
        elif name == 'i8x16.shuffle':
            stmts.append(name + ' ' + ', '.join(map(str, range(31, 15, -1))))

    # Build a minimal valid Wasm 2.0 module with 1 func, 1 table, 1 memory, 1 passive elem,
    # 1 passive data segment (with DataCount section), and `unreachable; <op>` for every rule.
    lib_abs = os.path.join(ROOT, 'lib', 'wasm.fi')
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'all.fi')
        out = os.path.join(td, 'all.wasm')
        lines = [
            f'include "{lib_abs}"',
            'wasm',
            'section 1, t1 - t0',
            't0:',
            'emit 1, 1, 0x60, 0, 0',
            't1:',
            'section 3, f1 - f0',
            'f0:',
            'emit 1, 1, 0',
            'f1:',
            'section 4, tb1 - tb0',
            'tb0:',
            'emit 1, 1, 0x70, 0x00, 1',
            'tb1:',
            'section 5, m1 - m0',
            'm0:',
            'emit 1, 1, 0x00, 1',
            'm1:',
            'section 6, g1 - g0',
            'g0:',
            'emit 1, 1, 0x7F, 1, 0x41, 0, 0x0B',
            'g1:',
            'section 9, e1 - e0',
            'e0:',
            'emit 1, 1, 0x01, 0x00, 1, 0',
            'e1:',
            'section 12, dc1 - dc0',
            'dc0:',
            'emit 1, 1',
            'dc1:',
            'section 10, c1 - c0',
            'c0:',
            'emit 1, 1',
            'uleb b1 - b0',
            'b0:',
            'emit 1, 1, 1, 0x7F',
        ] + [s for st in stmts for s in ('unreachable', st)] + [
            'unreachable',
            'finish',
            'b1:',
            'c1:',
            'section 11, d1 - d0',
            'd0:',
            'emit 1, 1, 0x01, 0',
            'd1:',
        ]
        with open(src, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        r = subprocess.run([FIAT0, src, out], capture_output=True, text=True)
        if r.returncode != 0:
            print(f'  FIAT FAIL [wasm]: {r.stderr.strip()}')
            return False
        js = (
            'const fs=require("fs");'
            'const b=fs.readFileSync(process.argv[1]);'
            'if(!WebAssembly.validate(b)){'
            '  try{new WebAssembly.Module(b);}catch(e){console.error(e.message);}'
            '  process.exit(1);'
            '}'
        )
        nv = subprocess.run(['node', '-e', js, out], capture_output=True, text=True)
        if nv.returncode != 0:
            print(f'  WASM VALIDATE FAIL: {nv.stderr.strip()}')
            return False

    print(f'gen-isa-diff [wasm]: {forms} opcodes, {len(stmts)} cases validated by Node.js WebAssembly.validate -> OK')
    return True


def check_bpf_fields():
    """RFC 9669 instruction fields, including signed PC-relative offsets."""
    rows = []

    def add(stmt, opcode, dst=0, src=0, offset=0, imm=0):
        rows.append((stmt, struct.pack('<BBhi', opcode, dst | (src << 4), offset, imm)))

    for i, off in enumerate((-32768, -1, 0, 1, 32767)):
        dst, src = i, 9-i
        imm = (-2147483648, -1, 0, 1, 2147483647)[i]
        target = (len(rows)+1+off)*8
        add(f'ja {target}', 5, offset=off)
        for name, code in zip(('jeq', 'jgt', 'jge', 'jne', 'jsgt', 'jlt', 'jle'), (1, 2, 3, 5, 6, 10, 11)):
            target = (len(rows)+1+off)*8
            add(f'{name} r{dst}, {imm}, {target}', code*16+5, dst, 0, off, imm)
            add(f'{name} r{dst}, r{src}, {target+8}', code*16+13, dst, src, off)
        for suffix, size in zip(('w', 'h', 'b', 'dw'), (0, 8, 16, 24)):
            add(f'ldx{suffix} r{dst}, [r{src} + ({off})]', 0x61+size, dst, src, off)
            add(f'stx{suffix} [r{src} + ({off})], r{dst}', 0x63+size, src, dst, off)
        for op, name in enumerate('add sub mul div or and lsh rsh neg mod xor mov arsh'.split()):
            if name == 'neg':
                add(f'neg r{dst}', 0x87, dst)
                continue
            add(f'{name} r{dst}, r{src}', op*16+15, dst, src)
            if name in ('add', 'sub', 'mov'):
                add(f'{name}32 r{dst}, r{src}', op*16+12, dst, src)
                add(f'{name}32 r{dst}, {imm}', op*16+4, dst, imm=imm)
        add(f'call {imm}', 0x85, imm=imm)
        add('exit', 0x95)
    data, err = fiat_assemble('lib/ebpf.fi', [s for s, _ in rows])
    assert data is not None, err
    assert len(data) == 8 * len(rows)
    for i, (stmt, expected) in enumerate(rows):
        actual = data[8*i:8*i+8]
        assert actual == expected, (stmt, actual.hex(), expected.hex())
    print(f'gen-isa-diff [ebpf]: {len(rows)} RFC 9669 field checks')


def verify_ebpf():
    check_bpf_fields()
    if not shutil.which('clang'):
        print('gen-isa-diff [ebpf]: SKIP (clang not installed)')
        return True
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    import gen_isa_rules
    _, _, _, tests = gen_isa_rules.generate_ebpf()
    forms = len(tests)
    tests = list(operand_variants('ebpf', tests))
    fiat_stmts = [c[0] for c in tests]
    gas_stmts = [c[1] for c in tests]
    clang_args = ['--target=bpf', '-mcpu=v4']

    fiat_bytes, _ = fiat_assemble('lib/ebpf.fi', fiat_stmts)
    gas_bytes, _ = clang_assemble(clang_args, gas_stmts)

    diffs = 0
    if fiat_bytes is None or gas_bytes is None or fiat_bytes != gas_bytes:
        for fiat_s, gas_s, fam in tests:
            fb, fe = fiat_assemble('lib/ebpf.fi', [fiat_s])
            gb, ge = clang_assemble(clang_args, [gas_s])
            if fb is None:
                print(f'  FIAT FAIL [ebpf/{fam}]: {fiat_s!r} -> {fe}')
                diffs += 1
            elif gb is None:
                print(f'  ORACLE FAIL [ebpf/{fam}]: {gas_s!r} -> {ge}')
                diffs += 1
            elif fb != gb:
                print(f'  DIFF [ebpf/{fam}]: fiat={fiat_s!r} ({fb.hex()}) != oracle={gas_s!r} ({gb.hex()})')
                diffs += 1

    negatives = ['movsx r1, r2, 64', 'movsx32 r1, r2, 32']
    neg_fail = 0
    for neg in negatives:
        fb, _ = fiat_assemble('lib/ebpf.fi', [neg])
        if fb is not None:
            print(f'  NEG FAIL [ebpf]: expected rejection for {neg!r}, got {fb.hex()}')
            neg_fail += 1

    status = 'OK' if (diffs == 0 and neg_fail == 0) else 'FAIL'
    print(f'gen-isa-diff [ebpf]: {forms} forms, {len(tests)} cases, {diffs} diffs, {len(negatives) - neg_fail}/{len(negatives)} negatives rejected -> {status}')
    return diffs == 0 and neg_fail == 0


def verify_spirv():
    grammar_path = os.path.join(ROOT, 'third_party', 'isa-specs', 'spirv', 'spirv.core.grammar.json')
    grammar = json.load(open(grammar_path, encoding='utf-8'))
    opcodes = {ins['opname']: ins['opcode'] for ins in grammar['instructions']}

    # Exercise the typed binary wrappers with changing SSA IDs. Resolve the
    # opcode by public grammar name, independently of each wrapper's number.
    statements, words = [], []
    for result in (101, 255, 256, 4096):
        a, b = result-2, result-1
        statements.extend(['ghost spv_st[2] = 2', 'ghost spv_st[3] = 0'])
        for name, op in zip('iadd isub imul udiv umod fadd fsub fmul fdiv ieq ine ugt uge ult ule'.split(),
                            'IAdd ISub IMul UDiv UMod FAdd FSub FMul FDiv IEqual INotEqual UGreaterThan UGreaterThanEqual ULessThan ULessThanEqual'.split()):
            ty = 'spv.f32' if name.startswith('f') else 'spv.u32'
            tid = 3 if name in ('ieq', 'ine', 'ugt', 'uge', 'ult', 'ule') else 5 if name.startswith('f') else 4
            statements.extend([f'ghost spv_st[1] = {result}', f'ghost spv_vty[{a}] = {ty}',
                               f'ghost spv_vty[{b}] = {ty}', f'spv.{name} result{len(words)}, {a}, {b}'])
            words.extend([(5 << 16) | opcodes['Op'+op], tid, result, a, b])
    data, error = fiat_assemble('lib/spirv.fi', statements)
    assert data is not None, error
    assert data == struct.pack(f'<{len(words)}I', *words), 'SPIR-V typed binary records differ'
    print(f'gen-isa-diff [spirv]: {len(words)//5} typed binary records')

    gen_path = os.path.join(ROOT, 'lib', 'gen', 'spirv-ext.fi')
    stmts = []
    expected_words = []
    for line in open(gen_path, encoding='utf-8'):
        m = RULE_RE.match(line)
        if not m:
            continue
        head = m.group(1)
        pat = m.group(2).split('=>', 1)[0].split(';', 1)[0].strip()
        params = [p.strip() for p in pat.split(',') if p.strip()] if pat else []
        wc = 1 + len(params)
        opc = opcodes[head]
        if params:
            # Vary every operand independently of the opcode and word count.
            for base in (0, 0x7fffffff, 0xffffffff - len(params)):
                vals = [base + i + 1 for i in range(len(params))]
                stmts.append(f'{head} ' + ', '.join(str(v) for v in vals))
                expected_words.append((wc << 16) | opc)
                expected_words.extend(vals)
        else:
            stmts.append(head)
            expected_words.append((wc << 16) | opc)

    fb, fe = fiat_assemble(['lib/spirv.fi', 'lib/gen/spirv-ext.fi'], stmts)
    if fb is None:
        print(f'  FIAT FAIL [spirv]: {fe}')
        return False
    expected_bytes = struct.pack(f'<{len(expected_words)}I', *expected_words)
    if fb != expected_bytes:
        print(f'  DIFF [spirv]: got {len(fb)} bytes, expected {len(expected_bytes)} bytes')
        return False

    print(f'gen-isa-diff [spirv]: {len(stmts)} cases, 0 diffs against Khronos spirv.core.grammar.json -> OK')
    return True


def verify_air():
    sys.path.insert(0, os.path.join(ROOT, 'spikes'))
    from air_check import Bitcode

    bc_hdr = open(os.path.join(ROOT, 'third_party', 'isa-specs', 'air', 'LLVMBitCodes.h'), encoding='utf-8').read()
    def find_enum(name):
        m = re.search(rf'\b{name}\s*=\s*(\d+)', bc_hdr)
        assert m, name
        return int(m.group(1))

    # Kernel 1: all 26 non-terminator generated air.* instructions
    k1 = [
        'air.kernel "test_ext"',
        '    air.buffer a, "a", air.f32, air.read',
        '    air.buffer b, "b", air.i32, air.read_write',
        'air.constants',
        'air.body',
        '    air.load fv, a, air.tid',
        '    air.load iv, b, air.tid',
        '    air.fneg fn, fv',
        '    air.fcmp fc, air.fcmp.olt, fv, fn',
        '    air.trunc c0, iv, air.i1',
        '    air.zext c1, fc, air.i32',
        '    air.sext c2, fc, air.i32',
        '    air.fptoui c3, fv, air.i32',
        '    air.fptosi c4, fv, air.i32',
        '    air.uitofp c5, iv, air.f32',
        '    air.sitofp c6, iv, air.f32',
        '    air.fptrunc c7, fv, air.f32',
        '    air.fpext c8, fv, air.f32',
        '    air.ptrtoint c9, a, air.i32',
        '    air.inttoptr c10, iv, air.i32',
        '    air.bitcast c11, iv, air.f32',
        '    air.addrspacecast c12, a, air.i32',
        '    air.fence 5, 1',
        '    air.freeze fr, iv, air.i32',
        '    air.extractelement ee, iv, iv, air.i32',
        '    air.insertelement ie, iv, iv, iv, air.i32',
        '    air.shufflevector sv, iv, iv, iv, air.i32',
        '    air.extractvalue ev, iv, 0, air.i32',
        '    air.insertvalue inv, iv, iv, 0, air.i32',
        '    air.alloca al, air.i32, air.i32, 1, 4',
        '    air.getelementptr gp, 1, air.i32, b, air.tid',
        '    air.atomicrmw ar, b, iv, 1, 0, 5, 1, air.i32',
        '    air.cmpxchg cx, b, iv, iv, 0, 5, 1, air.i32',
        '    air.ret',
        'air.finish',
    ]
    fb1, fe1 = fiat_assemble(['lib/air.fi', 'lib/gen/air-ext.fi'], k1)
    if fb1 is None:
        print(f'  FIAT FAIL [air/k1]: {fe1}')
        return False

    bc1 = Bitcode(fb1)
    _, outer1 = bc1.block(2, 8 * len(bc1.data))
    _, blocks1 = outer1[8]
    fn_recs1, _ = blocks1[12]
    codes1 = [(r[0], len(r) - 1) for r in fn_recs1]

    expected1 = [
        (find_enum('FUNC_CODE_INST_UNOP'), 2),
        (find_enum('FUNC_CODE_INST_CMP2'), 3),
        (find_enum('FUNC_CODE_INST_FENCE'), 2),
        (find_enum('FUNC_CODE_INST_FREEZE'), 1),
        (find_enum('FUNC_CODE_INST_EXTRACTELT'), 2),
        (find_enum('FUNC_CODE_INST_INSERTELT'), 3),
        (find_enum('FUNC_CODE_INST_SHUFFLEVEC'), 3),
        (find_enum('FUNC_CODE_INST_EXTRACTVAL'), 2),
        (find_enum('FUNC_CODE_INST_INSERTVAL'), 3),
        (find_enum('FUNC_CODE_INST_ALLOCA'), 4),
        (find_enum('FUNC_CODE_INST_GEP'), 4),
        (find_enum('FUNC_CODE_INST_ATOMICRMW'), 6),
        (find_enum('FUNC_CODE_INST_CMPXCHG'), 6),
    ]
    for pair in expected1:
        if pair not in codes1:
            print(f'  DIFF [air]: missing bitcode record (code, arity)={pair} in FUNCTION_BLOCK')
            return False
    cast_code = find_enum('FUNC_CODE_INST_CAST')
    cast_opcs = sorted({r[3] for r in fn_recs1 if r[0] == cast_code})
    if cast_opcs != list(range(13)):
        print(f'  DIFF [air]: expected cast opcodes 0..12, got {cast_opcs}')
        return False

    # A longer instruction chain crosses VBR6 boundaries for relative SSA
    # references. Swap the inputs to expose accidentally reversed fields.
    from air_check import INT_OPS, FLOAT_OPS
    operations = []
    expected = []
    for repeat in range(8):
        for names, ops, a, b in ((INT_OPS, range(13), 'iv', 'air.tid'),
                                           (FLOAT_OPS, (0, 1, 2, 4, 6), 'fv', 'fv2')):
            for name, op in zip(names, ops):
                lhs, rhs = (b, a) if repeat % 2 else (a, b)
                i = len(expected)
                operations.append(f'air.{name} result{i}, {lhs}, {rhs}')
                # Each load produces a widened index, a pointer and a value.
                offsets = {'iv': 4, 'fv': 7, 'fv2': 1, 'air.tid': 10}
                expected.append([2, i + offsets[lhs], i + offsets[rhs], op])
    body = k1[:k1.index('    air.fneg fn, fv')] + ['air.load fv2, a, air.tid'] + operations + ['air.ret', 'air.finish']
    blob, error = fiat_assemble('lib/air.fi', body)
    assert blob is not None, error
    reader = Bitcode(blob)
    _, outer = reader.block(2, 8 * len(reader.data))
    _, blocks = outer[8]
    records, _ = blocks[12]
    actual = [r for r in records if r[0] == 2]
    assert len(actual) == len(expected)
    for stmt, got, want in zip(operations, actual, expected):
        assert got == want, (stmt, got, want)
    print(f'gen-isa-diff [air]: {len(actual)} binary records decoded')

    # Kernel 2: air.unreachable terminator
    k2 = [
        'air.kernel "test_unreach"',
        '    air.buffer a, "a", air.i32, air.read_write',
        'air.constants',
        'air.body',
        '    air.unreachable',
        'air.finish',
    ]
    fb2, fe2 = fiat_assemble(['lib/air.fi', 'lib/gen/air-ext.fi'], k2)
    if fb2 is None:
        print(f'  FIAT FAIL [air/k2]: {fe2}')
        return False
    bc2 = Bitcode(fb2)
    _, outer2 = bc2.block(2, 8 * len(bc2.data))
    _, blocks2 = outer2[8]
    fn_recs2, _ = blocks2[12]
    if (find_enum('FUNC_CODE_INST_UNREACHABLE'), 0) not in [(r[0], len(r) - 1) for r in fn_recs2]:
        print('  DIFF [air]: missing FUNC_CODE_INST_UNREACHABLE record')
        return False

    # Negative check: invalid fcmp predicate rejected
    neg_k = [
        'air.kernel "test_neg"',
        '    air.buffer a, "a", air.f32, air.read',
        'air.constants',
        'air.body',
        '    air.load fv, a, air.tid',
        '    air.fcmp fc, 99, fv, fv',
        '    air.ret',
        'air.finish',
    ]
    fb_neg, _ = fiat_assemble(['lib/air.fi', 'lib/gen/air-ext.fi'], neg_k)
    if fb_neg is not None:
        print('  NEG FAIL [air]: expected rejection for invalid fcmp predicate 99')
        return False

    print('gen-isa-diff [air]: 27 instructions, 0 diffs against LLVM 13.0.1 LLVMBitCodes.h, 1/1 negatives rejected -> OK')
    return True


class TileIRReader:
    """Bounded reader for the §5 fields used by the Tile IR 13.1 fixtures."""

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, size):
        end = self.pos + size
        assert end <= len(self.data), f'truncated Tile IR field at offset {self.pos}'
        value = self.data[self.pos:end]
        self.pos = end
        return value

    def byte(self):
        return self.take(1)[0]

    def uleb(self):
        value = 0
        for shift in range(0, 64, 7):
            byte = self.byte()
            payload = byte & 127
            assert shift < 63 or byte <= 1, 'Tile IR varint exceeds 64 bits'
            value |= payload << shift
            if byte < 128:
                assert shift == 0 or payload != 0, 'noncanonical Tile IR varint'
                return value
        raise AssertionError('unterminated Tile IR varint')

    def align(self, alignment):
        size = -self.pos % alignment
        assert self.take(size) == b'\xcb' * size, 'invalid Tile IR alignment padding'

    def finish(self):
        assert self.pos == len(self.data), f'trailing Tile IR bytes at offset {self.pos}'


def tileir_sections(data, version=(13, 1, 0)):
    stream = TileIRReader(data)
    assert stream.take(8) == b'\x7fTileIR\x00', 'invalid Tile IR magic'
    assert struct.unpack('<BBH', stream.take(4)) == version, 'unexpected Tile IR version'
    sections = {}
    while id_align := stream.byte():
        ident = id_align & 127
        assert 1 <= ident <= 7 and ident not in sections, f'invalid or duplicate Tile IR section {ident}'
        assert ident != 7 or version >= (13, 3, 0), 'producer section requires Tile IR 13.3'
        size = stream.uleb()
        if id_align & 128:
            alignment = stream.uleb()
            assert alignment and alignment & (alignment - 1) == 0, 'invalid Tile IR section alignment'
            stream.align(alignment)
        sections[ident] = stream.take(size)
    stream.finish()
    return sections


def tileir_table(data):
    """Read §5.3.1's string/type table (aligned uint32 offsets)."""
    stream = TileIRReader(data)
    count = stream.uleb()
    stream.align(4)
    offsets = list(struct.unpack(f'<{count}I', stream.take(4 * count)))
    blob = data[stream.pos:]
    assert offsets == sorted(offsets) and (offsets[0] if offsets else len(blob)) == 0
    assert not offsets or offsets[-1] <= len(blob), 'Tile IR table offset out of bounds'
    return [blob[start:end] for start, end in zip(offsets, offsets[1:] + [len(blob)])]


def tileir_table_source(ident, entries):
    offset = 0
    offsets = []
    for entry in entries:
        offsets.append(offset)
        offset += len(entry)
    assert len(entries) < 128
    content = bytes([len(entries), 0xcb, 0xcb, 0xcb]) + struct.pack(f'<{len(entries)}I', *offsets) + b''.join(entries)
    return [f'tileir.section {ident}, {len(content)}, 4'] + [
        'emit 1, ' + ', '.join(map(str, content[i:i + 24])) for i in range(0, len(content), 24)
    ]


def tileir_module(table, params, statements, strings):
    """Construct a single entry function with no debug locations or argument attributes."""
    signature = bytes([16, len(params), *params, 0])
    module = [
        'tileir.module 13, 1, 0',
        'tileir.section tileir.section.function, function_end - function_start, 8',
        'function_start:', 'tileir.uleb 1',
        f'tileir.entry 0, {len(table)}, 0, 0, body_end - body_start',
        'body_start:', *statements, 'tileir.return []',
        'body_end:', 'function_end:',
    ]
    module += tileir_table_source(5, [*table, signature])
    module += tileir_table_source(1, strings)
    return module + ['tileir.module.end']


def tileir_check_module(data, table, params, records, strings):
    sections = tileir_sections(data)
    assert set(sections) == {1, 2, 5}, 'wrong Tile IR sections'
    assert tileir_table(sections[1]) == strings, 'wrong Tile IR string table'
    types = tileir_table(sections[5])
    assert types[:-1] == table, 'wrong Tile IR type table'
    signature = TileIRReader(types[-1])
    assert signature.uleb() == 16, 'expected a function type'
    assert [signature.uleb() for _ in range(signature.uleb())] == params
    assert signature.uleb() == 0, 'entry function must return no values'
    signature.finish()
    functions = TileIRReader(sections[2])
    assert functions.uleb() == 1 and functions.uleb() == 0, 'wrong entry count or name index'
    assert functions.uleb() == len(table) and functions.byte() == 2, 'wrong entry signature or flags'
    assert functions.uleb() == 0, 'wrong entry debug reference'
    body = TileIRReader(functions.take(functions.uleb()))
    functions.finish()
    ssa_count = len(params)
    for encoding, expected in records:
        opcode = body.uleb()
        if encoding is None:
            # Setup record: one result, a base operand, and two empty dynamic groups.
            assert opcode == 0x43 and body.uleb() == 1, 'wrong static MakeTensorView record'
            assert [body.uleb(), body.uleb()] == expected, 'wrong static view type or base'
            assert body.uleb() == body.uleb() == 0, 'expected empty shape/stride operand groups'
            ssa_count += 1
            continue
        assert opcode == encoding.opcode.value, f'{encoding.opcode.name}: got opcode 0x{opcode:x}'
        results = [body.uleb() for _ in encoding.results]
        assert all(i < len(types) for i in results), 'result type index out of range'
        units = [name for name, kind, _ in encoding.attributes if kind == 'unit']
        mask = body.uleb() if units else 0
        assert mask < 1 << len(units), 'invalid Tile IR optional attribute mask'
        attributes = []
        for name, kind, values in encoding.attributes:
            if kind == 'unit':
                value = (mask >> units.index(name)) & 1
            else:
                value = body.uleb()
                if kind == 'sleb':
                    value = (value >> 1) ^ -(value & 1)
            assert not values or value in values, f'invalid {name} on {encoding.opcode.name}'
            attributes.append(value)
        operands = [body.uleb() for _ in encoding.operands]
        assert all(i < ssa_count for i in operands), f'{encoding.opcode.name}: SSA index out of scope'
        fields = results + attributes + operands
        assert fields == expected, f'{encoding.opcode.name}: fields {fields}, expected {expected}'
        ssa_count += len(results)
    assert (body.uleb(), body.uleb(), body.uleb()) == (0x5c, 0, 0), 'expected void return'
    body.finish()


def tileir_examples(encodings):
    """Inputs are rank-zero tiles. Broadcast values for the shape-changing ops."""
    table = []

    def intern(entry):
        if entry not in table:
            table.append(entry)
        return table.index(entry)

    def tile(element, *shape):
        return intern(bytes([13, element, len(shape)]) + struct.pack(f'<{len(shape)}q', *shape))

    flag, i8, i16, i32, i64, f16, f32, f64 = map(lambda tag: tile(intern(bytes([tag]))), (0, 1, 2, 3, 4, 5, 7, 9))
    pf32 = tile(intern(bytes([12, table[f32][1]])))
    pi32 = tile(intern(bytes([12, table[i32][1]])))
    params = [flag, i8, i16, i32, i32, i64, f16, f32, f32, f64, pf32, pi32]
    strings = [b'fiat_tileir', b'condition failed']
    source = []
    records = []
    by_name = {e.opcode.mnemonic: e for e in encodings}
    next_ssa = len(params)

    def add(name, types, attrs, operands):
        nonlocal next_ssa
        encoding = by_name[name]
        values = [*types, *attrs, *operands]
        assert len(values) == len(encoding.fields), f'missing fixture operands for {name}'
        source.append(f'tileir.{name} ' + ', '.join(map(str, values)))
        records.append((encoding, values))
        result = next_ssa
        next_ssa += len(types)
        return result

    vec4 = tile(table[i32][1], 4)
    matrix = tile(table[i32][1], 2, 2)
    wide_matrix = tile(table[i32][1], 2, 4)
    mat_f16 = tile(table[f16][1], 16, 16)
    mat_f32 = tile(table[f32][1], 16, 16)
    mat_i8 = tile(table[i8][1], 16, 32)
    mat_i8_rhs = tile(table[i8][1], 32, 16)
    mat_i32 = tile(table[i32][1], 16, 16)
    # Broadcast preserves rank. Reshape scalar arguments to singleton tiles first.
    def broadcast(target, arg, shape):
        singleton = tile(table[params[arg]][1], *shape)
        reshaped = add('reshape', [singleton], [], [arg])
        return add('broadcast', [target], [], [reshaped])

    y = broadcast(matrix, 3, (1, 1))
    z = broadcast(matrix, 4, (1, 1))
    w = broadcast(vec4, 3, (1,))
    am = broadcast(mat_f16, 6, (1, 1))
    ac = broadcast(mat_f32, 7, (1, 1))
    im = broadcast(mat_i8, 1, (1, 1))
    ir = broadcast(mat_i8_rhs, 1, (1, 1))
    ic = broadcast(mat_i32, 3, (1, 1))

    integer = ('abs_i and_i div_i max_i min_i mulhi_i neg_i or_i rem_i sh_li sh_ri sub_i xor_i add_i mul_i').split()
    special_cases = {
        'assert': ([], [1], [0]),
        'bitcast': ([i32], [], [7]),
        'cat': ([wide_matrix], [1], [y, z]),
        'cmp_f': ([flag], [2, 1], [7, 8]),
        'cmp_i': ([flag], [3, 1], [3, 4]),
        'ext_i': ([i32], [1], [2]),
        'fto_f': ([f64], [0], [7]),
        'fto_i': ([i32], [1, 6], [7]),
        'get_num_tile_blocks': ([i32] * 3, [], []),
        'get_tile_block_id': ([i32] * 3, [], []),
        'int_to_ptr': ([pf32], [], [5]),
        'iota': ([vec4], [], []),
        'ito_f': ([f32], [1, 0], [3]),
        'make_token': ([intern(bytes([17]))], [], []),
        'mma_f': ([mat_f32], [], [am, am, ac]),
        'mma_i': ([mat_i32], [1, 0], [im, ir, ic]),
        'offset': ([pf32], [], [10, 3]),
        'ptr_to_int': ([i64], [], [10]),
        'ptr_to_ptr': ([pi32], [], [10]),
        'reshape': ([matrix], [], [w]),
        'select': ([i32], [], [0, 3, 4]),
        'trunc_i': ([i16], [1], [3]),
    }
    for name, encoding in by_name.items():
        if name == 'broadcast':
            continue
        if name == 'make_partition_view':
            # Fixture for a static view. MakeTensorView has two empty variadic
            # operand groups and uses a counted result list in NVIDIA's 13.1 golden.
            element = table[f32][1]
            view = intern(bytes([14, element, 1]) + struct.pack('<qBq', 16, 1, 1))
            partition = intern(bytes([15, 1]) + struct.pack('<iBBiB', 4, view, 1, 0, 0))
            special_cases[name] = ([partition], [], [next_ssa])
            source.append(f'tileir.make_tensor_view {view}, 10, [], []')
            records.append((None, [view, 10]))
            next_ssa += 1
        if name in special_cases:
            add(name, *special_cases[name])
        else:
            result, operands = (i32, [3, 4]) if name in integer else (f32, [7, 8, 7])
            attribute_values = {'overflow': 1, 'signedness': 1, 'rounding': 1, 'flush_to_zero': 1,
                                'propagate_nan': 0, 'rounding_mode': 0}
            add(name, [result], [attribute_values[f] for f, _, _ in encoding.attributes],
                operands[:len(encoding.operands)])
    return table, params, source, records, strings


def tileir_check_records(lib):
    from tileir_records import RECORDS, PREVIEW_ATTRIBUTES, PREVIEW_TYPES, PREVIEW_STRINGS, PREVIEW_RECORDS, PREVIEW_FUNCTIONS

    tested = set()
    for minor, statement, expected in RECORDS:
        data, error = fiat_assemble(lib, [f'tileir.header 13, {minor}, 0', f'tileir.{statement}'])
        assert data is not None, error
        assert data[12:] == bytes.fromhex(expected), f'{statement}: NVIDIA golden byte mismatch (got {data[12:].hex(" ")})'
        tested.add(statement.split()[0])

    # The two global-entry layouts in §5.3.3. Exercise multi-byte fields too.
    for minor, suffix in ((1, ''), (2, ''), (3, ', 1, 1'), (5, ', 1, 1')):
        source = [f'tileir.header 13, {minor}, 0', f'tileir.global 130, 128, 129, 256{suffix}']
        data, error = fiat_assemble(lib, source)
        assert data is not None, error
        expected = '82 01 80 01 81 01 80 02' + (' 01 01' if suffix else '')
        assert data[12:] == bytes.fromhex(expected), 'Tile IR global entry bytes differ'

    source = ['tileir.module 13, 5, 1', 'tileir.section 2, func_end - func_start, 8',
              'func_start:', 'tileir.uleb 3', *PREVIEW_RECORDS, 'func_end:']
    source += tileir_table_source(5, list(map(bytes.fromhex, PREVIEW_TYPES)))
    source += tileir_table_source(1, PREVIEW_STRINGS)
    source += ['tileir.module.end']
    preview, error = fiat_assemble(lib, source)
    assert preview is not None, error
    assert tileir_sections(preview, (13, 5, 1))[2] == bytes.fromhex(PREVIEW_FUNCTIONS), 'SIMT preview function table differs from NVIDIA golden'
    for statement, expected in PREVIEW_ATTRIBUTES:
        data, error = fiat_assemble(lib, ['tileir.header 13, 5, 1', statement])
        assert data is not None, error
        assert data[12:] == bytes.fromhex(expected), f'{statement.split()[0]} metadata differs from NVIDIA golden'
    tested.update(('preview.call', 'preview.func', 'preview.extern_impl', 'module', 'entry', 'global'))
    return preview, tested


def check_tileir_fields(lib, profiles):
    """Decode fixed records at ULEB boundaries for each supported version."""
    by_version = {}
    for profile in profiles:
        for minor, encoding in profile:
            for k, base in enumerate((0, 127, 128, 16383, 16384, 0x7fffffff)):
                values = [allowed[(k+i) % len(allowed)] if allowed else base+i
                          for i, (_, kind, allowed) in enumerate(encoding.fields)]
                by_version.setdefault(minor, []).append((encoding, values))
    for minor, rows in by_version.items():
        source = [f'tileir.header 13, {minor}, 0']
        for enc, values in rows:
            source.append(enc.opcode.head + ' ' + ', '.join(map(str, values)))
        blob, error = fiat_assemble(lib, source)
        assert blob is not None, error
        reader = TileIRReader(blob[12:])
        for enc, values in rows:
            assert reader.uleb() == enc.opcode.value, enc.opcode.head
            fields = [reader.uleb() for _ in enc.results]
            flags = [name for name, kind, _ in enc.attributes if kind == 'unit']
            mask = reader.uleb() if flags else 0
            assert mask < 1 << len(flags), enc.opcode.head
            for name, kind, _ in enc.attributes:
                assert kind in ('index', 'enum', 'unit'), kind
                fields.append((mask >> flags.index(name)) & 1 if kind == 'unit' else reader.uleb())
            fields.extend(reader.uleb() for _ in enc.operands)
            assert fields == values, (minor, enc.opcode.head, fields, values)
        reader.finish()
    print(f'gen-isa-diff [tileir]: {sum(map(len, by_version.values()))} fixed records decoded')


def verify_tileir():
    sys.path.insert(0, os.path.join(ROOT, 'tools'))
    import tileir_spec

    lib = 'lib/tileir.fi'
    try:
        sources = [tileir_spec.read(name) for name in (
            'BytecodeOpcodes.td', 'Ops.td', 'AttrDefs.td',
        )]
        encodings = list(tileir_spec.fixed_encodings(*sources))
        profiles = list(tileir_spec.fixed_profiles(*sources))
        preview_sources = [tileir_spec.read(name) for name in ('PreviewOps.td', 'PreviewFeatures.td')]
        record_heads = [op.head for op, _, _ in tileir_spec.record_encodings(sources[0], *preview_sources)]
        with open(os.path.join(ROOT, 'lib', 'gen', 'tileir-ext.fi'), encoding='utf-8') as f:
            heads = [m[1] for line in f if (m := RULE_RE.match(line))]
        assert heads == [profile[0][1].opcode.head for profile in profiles] + record_heads, 'generated Tile IR coverage drift'
        check_tileir_fields(lib, profiles)
        table, params, source, records, strings = tileir_examples(encodings)
        data, error = fiat_assemble(lib, tileir_module(table, params, source, strings))
        assert data is not None, error
        tileir_check_module(data, table, params, records, strings)
        preview, tested = tileir_check_records(lib)
        tested.update(item.opcode.mnemonic for item in encodings)
        expected = {op.head.removeprefix('tileir.') for op in tileir_spec.opcodes(sources[0])}
        assert tested == expected, f'Tile IR test coverage drift: {sorted(expected - tested)}'

        # Primitive limits and canonical narrowing after a forward reference settles.
        unsigned = [0, 127, 128, 16383, 16384, 1 << 63, (1 << 64) - 1]
        signed = [0, -1, 1, -64, 64, -(1 << 63), (1 << 63) - 1]
        primitives = [f'tileir.uleb {value:#x}' for value in unsigned] + [f'tileir.sleb {value}' for value in signed]
        primitives += ['tileir.uleb 128 - (finish - start)', 'start:', 'emit 1, 0', 'finish:']
        blob, error = fiat_assemble(lib, primitives)
        assert blob is not None, error
        reader = TileIRReader(blob)
        assert [reader.uleb() for _ in unsigned] == unsigned
        assert [reader.uleb() for _ in signed] == [(n << 1) ^ (n >> 63) for n in signed]
        assert reader.uleb() == 127 and reader.byte() == 0
        reader.finish()
        # NVIDIA's 13.1 negi-op golden has no overflow field even though
        # current Ops.td declares one starting in 13.2.
        negi, error = fiat_assemble(lib, ['tileir.neg_i 2, 0', 'tileir.neg_i 2, 0'])
        assert negi is not None, error
        assert negi == bytes.fromhex('50 02 00 50 02 00'), '13.1 negi golden byte mismatch'
        framing, error = fiat_assemble(lib, ['tileir.header 13, 3, 0x1234', 'tileir.section 7, 1',
                                             'tileir.uleb 5', 'tileir.end'])
        assert framing is not None, error
        assert tileir_sections(framing, (13, 3, 0x1234)) == {7: b'\x05'}

        negatives = ('tileir.header -1, 1, 0', 'tileir.header 13, 1, 65536', 'tileir.section 0, 1',
                     'tileir.section 8, 1', 'tileir.section 1, -1', 'tileir.section 1, 0, 3',
                     'tileir.abs_i -1, 0', 'tileir.abs_i 0, -1', 'tileir.abs_i 0',
                     'tileir.cmp_i 0, 6, 0, 0, 1', 'tileir.add_f 0, 0, 2, 0, 1',
                     'tileir.return [(-1)]', 'tileir.loop [(1)], []',
                     'tileir.entry 0, 0, 2, 0, 3', 'tileir.cat 0, -1, 0, 1',
                     'tileir.atan2 0, 0, 1', 'tileir.load_ptr_tko 1, 2, 0, 1, [], 0, -1, -1, -1')
        for statement in negatives:
            assert fiat_assemble(lib, [statement])[0] is None, f'expected rejection of {statement}'
        for version in ((13, 4, 1), (13, 5, 0), (13, 6, 1)):
            header = 'tileir.header ' + ', '.join(map(str, version))
            statement = 'tileir.preview.call [(1)], 0, [(2)], 0, [], [], []'
            assert fiat_assemble(lib, [header, statement])[0] is None, f'accepted SIMT preview with header {version}'
        for corrupt in (data[:-1], data + b'\0', bytes([0]) + data[1:], data[:13] + b'\x80\0' + data[14:]):
            try:
                tileir_sections(corrupt)
            except AssertionError:
                continue
            raise AssertionError('accepted malformed Tile IR section framing')

        vadd_path = os.path.join(ROOT, 'spikes', 'tileir_vadd.fi')
        with tempfile.TemporaryDirectory() as td:
            vadd_out = os.path.join(td, 'vadd.tilebc')
            r = subprocess.run([FIAT0, vadd_path, vadd_out], capture_output=True, text=True)
            assert r.returncode == 0, f'failed to assemble spikes/tileir_vadd.fi: {r.stderr}'
            vadd = open(vadd_out, 'rb').read()
        vadd_sections = tileir_sections(vadd)
        assert set(vadd_sections) == {1, 2, 4, 5}, 'wrong sections in spikes/tileir_vadd.fi'
        assert tileir_table(vadd_sections[1]) == [b'vadd'], 'wrong string table in spikes/tileir_vadd.fi'

        translator = shutil.which('cuda-tile-translate')
        assembler = shutil.which('tileiras')
        if not assembler:
            import site
            roots = list(site.getsitepackages())
            user_site = site.getusersitepackages()
            if user_site:
                roots.append(user_site)
            for root in roots:
                cand = os.path.join(root, 'nvidia', 'cu13', 'bin', 'tileiras')
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    assembler = cand
                    break

        ran_oracle = False
        if translator:
            ran_oracle = True
            with tempfile.TemporaryDirectory() as td:
                for label, module, flags in (('public13.1', data, []), ('vadd13.1', vadd, []), ('preview13.5', preview, ['--preview=simt'])):
                    src = os.path.join(td, f'{label}.tilebc')
                    with open(src, 'wb') as f:
                        f.write(module)
                    cmd = [translator, '--cudatilebc-to-mlir', *flags, src]
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                    assert result.returncode == 0, result.stderr
                    if flags:
                        result = subprocess.run([translator, '--cudatilebc-to-mlir', src],
                                                capture_output=True, text=True, timeout=60)
                        assert result.returncode != 0, 'NVIDIA reader accepted preview without --preview=simt'
            print('gen-isa-diff [tileir]: NVIDIA reader accepted the public 13.1, vadd 13.1, and SIMT preview 13.5 modules')
        if assembler:
            ran_oracle = True
            with tempfile.TemporaryDirectory() as td:
                cubin_sizes = {}
                for label, module, sym in (('vadd', vadd, b'.text.vadd'), ('examples', data, b'.text.fiat_tileir')):
                    src = os.path.join(td, f'{label}.tilebc')
                    dst = os.path.join(td, f'{label}.cubin')
                    with open(src, 'wb') as f:
                        f.write(module)
                    cmd = [assembler, '--gpu-name', 'sm_100', src, '-o', dst]
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                    assert result.returncode == 0, f'tileiras failed on {label}: {result.stderr}'
                    cubin = open(dst, 'rb').read()
                    assert cubin[:4] == b'\x7fELF' and sym in cubin, f'tileiras {label} output missing ELF/{sym.decode()}'
                    cubin_sizes[label] = len(cubin)
            print(f'gen-isa-diff [tileir]: tileiras compiled vadd ({cubin_sizes["vadd"]} B cubin) and 13.1 op corpus ({cubin_sizes["examples"]} B cubin) for sm_100')
        if not ran_oracle:
            print('gen-isa-diff [tileir]: SKIP external oracle (cuda-tile-translate and tileiras not on PATH)')
    except (AssertionError, KeyError, ValueError, subprocess.TimeoutExpired) as error:
        print(f'  DIFF [tileir]: {error}')
        return False
    print(f'gen-isa-diff [tileir]: {len(tested)} mnemonics, 0 diffs, {len(negatives) + 3} negatives rejected -> OK')
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('isas', nargs='*')
    args = ap.parse_args()

    all_isas = ('rv64', 'rv64-vec', 'a64', 'a64-simd', 'x64', 'x64-sse', 'x64-avx512', 'wasm', 'ebpf', 'spirv', 'air', 'tileir')
    special = {'wasm', 'ebpf', 'spirv', 'air', 'tileir'}
    isas = args.isas or [k for k in all_isas
                         if k in special or os.path.isfile(os.path.join(ROOT, ORACLE_CONFIG[k]['gen']))]
    ok = True
    for isa in isas:
        if isa == 'wasm':
            ok = verify_wasm() and ok
        elif isa == 'ebpf':
            ok = verify_ebpf() and ok
        elif isa == 'spirv':
            ok = verify_spirv() and ok
        elif isa == 'air':
            ok = verify_air() and ok
        elif isa == 'tileir':
            ok = verify_tileir() and ok
        else:
            if not shutil.which('clang'):
                print(f'gen-isa-diff [{isa}]: SKIP (clang not installed)')
                continue
            ok = verify_isa(isa) and ok
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
