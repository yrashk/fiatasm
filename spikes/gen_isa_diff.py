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
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'in.fi')
        out = os.path.join(td, 'out.bin')
        lib_abs = os.path.join(ROOT, lib_rel)
        with open(src, 'w', encoding='utf-8') as f:
            f.write(f'include "{lib_abs}"\n')
            for s in stmts:
                f.write(s + '\n')
        r = subprocess.run([FIAT0, src, out], capture_output=True, text=True)
        if r.returncode != 0:
            return None, r.stderr.strip()
        return open(out, 'rb').read(), ''


def _synth_cases_from_gen(isa):
    """Parse lib/gen/<isa>-ext.fi directly and synthesize (fiat_stmt, oracle_stmt, head) pairs."""
    path = os.path.join(ROOT, 'lib', 'gen', f'{isa}-ext.fi')
    cases = []
    pools = {
        'rv64': {
            'reg': (['x5', 'x6', 'x7', 'x8'], ['x5', 'x6', 'x7', 'x8']),
            'freg': (['f5', 'f6', 'f7', 'f8'], ['f5', 'f6', 'f7', 'f8']),
        },
        'a64': {
            'reg': (['x3', 'x4', 'x5', 'x6'], ['x3', 'x4', 'x5', 'x6']),
            'wreg': (['w1', 'w2', 'w7', 'w8'], ['w1', 'w2', 'w7', 'w8']),
            'freg': (['d1', 'd2', 'd3', 'd4'], ['d1', 'd2', 'd3', 'd4']),
            'sreg': (['f1', 'f2', 'f3', 'f4'], ['s1', 's2', 's3', 's4']),
        },
        'x64': {
            'reg': (['rax', 'rcx', 'rdx', 'r9'], ['rax', 'rcx', 'rdx', 'r9']),
            'reg32': (['eax', 'ecx', 'edx', 'r9d'], ['eax', 'ecx', 'edx', 'r9d']),
            'xmm': (['xmm1', 'xmm2', 'xmm3', 'xmm10'], ['xmm1', 'xmm2', 'xmm3', 'xmm10']),
            'ymm': (['ymm1', 'ymm2', 'ymm3', 'ymm10'], ['ymm1', 'ymm2', 'ymm3', 'ymm10']),
        },
    }[isa]

    for line in open(path, encoding='utf-8'):
        m = RULE_RE.match(line)
        if not m:
            continue
        head = m.group(1)
        if head.startswith(('x.', 'a.', 'rv.')):
            continue
        pat = m.group(2).split('=>', 1)[0].split(';', 1)[0].strip()
        if not pat:
            if isa == 'rv64' and head == 'fence':
                cases.append(('fence', 'fence iorw, iorw', head))
            else:
                cases.append((head, head, head))
            continue

        ops = [o.strip() for o in pat.split(',')]
        used = {}

        def take_reg(cls):
            i = used.get(cls, 0)
            used[cls] = i + 1
            return pools[cls][0][i], pools[cls][1][i]

        # Special syntax mappings between Fiat and GNU/LLVM assembler
        if isa == 'rv64' and head == 'fence' and ops == ['pred', 'succ']:
            cases.append(('fence 3, 3', 'fence rw, rw', head))
            continue
        if isa == 'rv64' and len(ops) == 2 and ops[0].startswith('[') and '+ imm]' in ops[0]:
            # FP store: fsw [s1:reg + imm], s2:freg  ->  fsw f5, 24(x5)
            f_b, g_b = take_reg('reg')
            f_s, g_s = take_reg('freg')
            cases.append((f'{head} [{f_b} + 24], {f_s}', f'{head} {g_s}, 24({g_b})', head))
            continue

        f_ops, g_ops = [], []
        for op in ops:
            if op.startswith('[') and op.endswith(']'):
                inner = op[1:-1].strip()
                if '+ imm' in inner:
                    cls = inner.split('+', 1)[0].strip().split(':', 1)[1]
                    fr, gr = take_reg(cls)
                    f_ops.append(f'[{fr} + 24]')
                    g_ops.append(f'24({gr})')
                else:
                    cls = inner.split(':', 1)[1]
                    fr, gr = take_reg(cls)
                    f_ops.append(f'[{fr}]')
                    g_ops.append(f'({gr})' if isa == 'rv64' else f'[{gr}]')
            elif ':' in op:
                cls = op.split(':', 1)[1]
                fr, gr = take_reg(cls)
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
            elif op == 'imm':
                if isa == 'a64':
                    f_ops.append('7')
                    g_ops.append('#7')
                else:
                    f_ops.append('3')
                    g_ops.append('3')
            else:
                raise RuntimeError(f'unhandled operand {op!r} in {isa} rule {head}')

        cases.append((f'{head} ' + ', '.join(f_ops), f'{head} ' + ', '.join(g_ops), head))
    return cases


ORACLE_CONFIG = {
    'rv64': {
        'lib': 'lib/rv64.fi',
        'clang': ['--target=riscv64-linux-gnu', '-march=rv64g_zicsr_zifencei_zba_zbb_zbc_zbs'],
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
    'a64': {
        'lib': 'lib/a64.fi',
        'clang': ['--target=aarch64-linux-gnu', '-march=armv8.5-a+crc+crypto+lse+fp16+dotprod'],
        'negatives': [
            'crc32b x0, w1, w2',
            'madd w0, x1, x2, x3',
            'brk 65536',
        ],
    },
    'x64': {
        'lib': 'lib/x64.fi',
        'clang': ['--target=x86_64-linux-gnu', '-masm=intel', '-mbmi', '-mbmi2', '-mavx2', '-mfma', '-msse4.2', '-mpopcnt', '-mlzcnt'],
        'negatives': [
            'andn rax, ebx, rcx',
            'vaddpd xmm0, ymm1, xmm2',
            'vblendpd xmm1, xmm2, xmm3, 256',
        ],
    },
}


def verify_isa(isa):
    cfg = ORACLE_CONFIG[isa]
    cases = _synth_cases_from_gen(isa)
    fiat_stmts = [c[0] for c in cases]
    gas_stmts = [c[1] for c in cases]

    fiat_bytes, _ = fiat_assemble(cfg['lib'], fiat_stmts)
    gas_bytes, _ = clang_assemble(cfg['clang'], gas_stmts)

    diffs = 0
    if fiat_bytes is None or gas_bytes is None or fiat_bytes != gas_bytes:
        for fiat_s, gas_s, head in cases:
            fb, fe = fiat_assemble(cfg['lib'], [fiat_s])
            gb, ge = clang_assemble(cfg['clang'], [gas_s])
            if fb is None:
                print(f'  FIAT FAIL [{head}]: {fiat_s!r} -> {fe}')
                diffs += 1
            elif gb is None:
                print(f'  ORACLE FAIL [{head}]: {gas_s!r} -> {ge}')
                diffs += 1
            elif fb != gb:
                print(f'  DIFF [{head}]: fiat={fiat_s!r} ({fb.hex()}) != oracle={gas_s!r} ({gb.hex()})')
                diffs += 1

    neg_fail = 0
    for neg in cfg['negatives']:
        fb, _ = fiat_assemble(cfg['lib'], [neg])
        if fb is not None:
            print(f'  NEG FAIL: expected rejection for {neg!r}, got {fb.hex()}')
            neg_fail += 1

    status = 'OK' if (diffs == 0 and neg_fail == 0) else 'FAIL'
    print(f'gen-isa-diff [{isa}]: {len(cases)} forms, {diffs} diffs, {len(cfg["negatives"]) - neg_fail}/{len(cfg["negatives"])} negatives rejected -> {status}')
    return diffs == 0 and neg_fail == 0


def verify_wasm():
    if not shutil.which('node'):
        print('gen-isa-diff [wasm]: SKIP (node not installed)')
        return True
    gen_path = os.path.join(ROOT, 'lib', 'gen', 'wasm-ext.fi')
    ops = []
    for line in open(gen_path, encoding='utf-8'):
        m = RULE_RE.match(line)
        if m:
            ops.append(m.group(1))

    # Build a single minimal Wasm module with one function containing `unreachable` + every generated op
    # (polymorphic stack typing validates every opcode byte sequence in V8's WebAssembly.validate).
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
            'section 10, c1 - c0',
            'c0:',
            'emit 1, 1',
            'uleb b1 - b0',
            'b0:',
            'emit 1, 0',
        ] + [s for op in ops for s in ('unreachable', op)] + [
            'unreachable',
            'finish',
            'b1:',
            'c1:',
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

    print(f'gen-isa-diff [wasm]: {len(ops)} opcodes validated by Node.js WebAssembly.validate -> OK')
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('isas', nargs='*')
    args = ap.parse_args()

    isas = args.isas or [k for k in ('rv64', 'a64', 'x64', 'wasm')
                         if os.path.isfile(os.path.join(ROOT, 'lib', 'gen', f'{k}-ext.fi'))]
    ok = True
    for isa in isas:
        if isa == 'wasm':
            ok = verify_wasm() and ok
        else:
            if not shutil.which('clang'):
                print(f'gen-isa-diff [{isa}]: SKIP (clang not installed)')
                continue
            ok = verify_isa(isa) and ok
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
