#!/usr/bin/env python3
"""Measure and annotate @cost N on lib/gen/{x64,a64,rv64}-ext.fi using Fiat + llvm-mc + llvm-mca (#150).

Pipeline (assembly-direction, zero manual mnemonic mapping):
  1. For each non-helper rule in lib/gen/<arch>-ext.fi, build a concrete sample statement
     (preferring its own @when if concrete, else instantiating pattern captures).
  2. Assemble all samples in one batched `build/fiat --probe` call to get exact bytes.
  3. Disassemble those bytes with `llvm-mc-18 --disassemble` (or `llvm-mc`).
  4. Query `llvm-mca-18` (or `llvm-mca`) on the disassembled instruction to obtain hardware
     scheduling-model latency. Privileged, trapping, or unmodeled instructions remain
     undetermined (no @cost emitted).
"""
import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')

CONFIG = {
    'x64': {
        'lib': 'lib/x64.fi',
        'gen': 'lib/gen/x64-ext.fi',
        'mc_flags': ['-triple=x86_64-linux-gnu', '-mattr=+avx2,+bmi,+bmi2,+fma,+lzcnt,+popcnt,+crc32,+movbe,+adx,+f16c,+rdseed,+rdrnd'],
        'mca_flags': ['-mtriple=x86_64-linux-gnu', '-mcpu=skylake'],
        'regs': {
            'reg': ['rax', 'rcx', 'rdx', 'rbx'],
            'reg32': ['eax', 'ecx', 'edx', 'ebx'],
            'reg16': ['ax', 'cx', 'dx', 'bx'],
            'reg8': ['al', 'cl', 'dl', 'bl'],
            'xmm': ['xmm0', 'xmm1', 'xmm2', 'xmm3'],
            'ymm': ['ymm0', 'ymm1', 'ymm2', 'ymm3'],
        },
        'skip_heads': {'hlt', 'cli', 'sti', 'cld', 'std', 'iretq', 'sysret', 'sysretq', 'swapgs',
                       'rdmsr', 'wrmsr', 'rdpmc', 'rdtsc', 'rdtscp', 'cpuid', 'xgetbv', 'xsetbv',
                       'invlpg', 'wbinvd', 'invd', 'lgdt', 'lidt', 'lldt', 'ltr', 'sgdt', 'sidt',
                       'sldt', 'str', 'lmsw', 'smsw', 'clts', 'int', 'int3', 'into', 'ud0', 'ud1',
                       'ud2', 'syscall', 'sysenter', 'sysexit', 'pause', 'monitor', 'mwait',
                       'vmcall', 'vmlaunch', 'vmresume', 'vmxoff', 'vmxon', 'xsave', 'xrstor',
                       'fxsave', 'fxrstor', 'ldmxcsr', 'stmxcsr'},
    },
    'a64': {
        'lib': 'lib/a64.fi',
        'gen': 'lib/gen/a64-ext.fi',
        'mc_flags': ['-triple=aarch64-linux-gnu', '-mattr=+v8.7a,+lse,+crc,+cssc,+pauth,+rcpc'],
        'mca_flags': ['-mtriple=aarch64-linux-gnu', '-mcpu=neoverse-n1', '-mattr=+v8.7a,+lse,+crc,+cssc,+pauth,+rcpc'],
        'regs': {
            'reg': ['x0', 'x1', 'x2', 'x3'],
            'wreg': ['w0', 'w1', 'w2', 'w3'],
            'freg': ['d0', 'd1', 'd2', 'd3'],
            'sreg': ['f0', 'f1', 'f2', 'f3'],
        },
        'skip_heads': {'brk', 'hlt', 'hvc', 'smc', 'svc', 'eret', 'drps', 'mrs', 'msr',
                       'sys', 'sysl', 'isb', 'dsb', 'dmb', 'clrex', 'wfi', 'wfe', 'wfet',
                       'wfit', 'yield', 'sev', 'sevl', 'hint', 'dcps1', 'dcps2', 'dcps3',
                       'sb', 'csdb', 'esb', 'psb', 'tsb', 'bti', 'udf'},
    },
    'rv64': {
        'lib': 'lib/rv64.fi',
        'gen': 'lib/gen/rv64-ext.fi',
        'mc_flags': ['-triple=riscv64-linux-gnu', '-mattr=+m,+a,+f,+d,+c,+zba,+zbb,+zbc,+zbs,+zicsr,+zifencei'],
        'mca_flags': ['-mtriple=riscv64-linux-gnu', '-mattr=+m,+a,+f,+d,+c,+zba,+zbb,+zbc,+zbs', '-mcpu=sifive-u74'],
        'regs': {
            'reg': ['x10', 'x11', 'x12', 'x13'],
            'freg': ['f0', 'f1', 'f2', 'f3'],
        },
        'skip_heads': {'ecall', 'ebreak', 'fence', 'fence.i', 'sret', 'mret', 'wfi', 'sfence.vma',
                       'csrrw', 'csrrs', 'csrrc', 'csrrwi', 'csrrsi', 'csrrci'},
    },
}


def find_tool(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    raise RuntimeError(f'none of {names} found on PATH')


def instantiate_rule(rule_line, cfg):
    """Build a concrete sample statement from a rule header pattern."""
    hdr = rule_line.split('=>', 1)[0].strip()
    assert hdr.startswith('rule ')
    pat = hdr[5:].strip()
    parts = re.split(r'(\s+|,|\[|\]|\+|\*)', pat)
    out = []
    rcount = {}
    for p in parts:
        if not p:
            continue
        if p.isspace() or p in (',', '[', ']', '+', '*') or p.startswith('"'):
            out.append(p.strip('"') if p.startswith('"') else p)
            continue
        if not out:
            out.append(p)  # mnemonic head
            continue
        if ':' in p:
            _, cls = p.split(':', 1)
            pool = cfg['regs'].get(cls)
            if not pool:
                return None
            idx = rcount.get(cls, 0)
            rcount[cls] = idx + 1
            out.append(pool[idx % len(pool)])
        elif re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', p):
            # immediate operand
            out.append('1')
        else:
            out.append(p)
    return ''.join(out).strip()


def parse_rules(gen_path, cfg):
    """Return list of (rule_line_idx, head, sample_stmt)."""
    lines = pathlib.Path(gen_path).read_text().splitlines()
    rules = []
    pending_when = None
    for idx, raw in enumerate(lines):
        s = raw.strip()
        if not s or s.startswith(';'):
            continue
        if s.startswith('@'):
            if s.startswith('@when '):
                w = s[6:].strip()
                if '.' not in w and 'origin' not in w and 'label' not in w:
                    pending_when = w
            continue
        m = re.match(r'^rule\s+([a-zA-Z0-9_.]+)\b', s)
        if m:
            head = m.group(1)
            if not any(head.startswith(p) for p in ('x.', 'a.', 'rv.', 'l.')) and 'assert 0' not in s:
                if head not in cfg['skip_heads'] and not head.startswith(('c.', 'csr')):
                    stmt = pending_when or instantiate_rule(s, cfg)
                    if stmt:
                        rules.append((idx, head, stmt))
        pending_when = None
    return lines, rules


def probe_all(lib_rel, stmts):
    """Assemble all statements in one batched `build/fiat --probe` call -> list of hex bytes or None."""
    lib_path = os.path.join(ROOT, lib_rel)
    payload = ''.join(f'0 \t{s}\n' for s in stmts)
    p = subprocess.run([FIAT, '--probe', lib_path], input=payload, text=True, capture_output=True)
    if 'READY\n' not in p.stdout:
        raise RuntimeError(f'probe failed for {lib_rel}: {p.stderr[:200]}')
    replies = p.stdout.split('READY\n', 1)[1].splitlines()
    out = []
    for rep in replies:
        if rep.startswith('OK '):
            out.append(rep.split()[1])
        else:
            out.append(None)
    while len(out) < len(stmts):
        out.append(None)
    return out


def disasm_all(mc_bin, mc_flags, hex_list):
    """Disassemble hex strings one per line via llvm-mc --disassemble."""
    lines = []
    valid_idx = []
    for i, hx in enumerate(hex_list):
        if not hx:
            continue
        bs = [f'0x{hx[k:k+2]}' for k in range(0, len(hx), 2)]
        lines.append(' '.join(bs))
        valid_idx.append(i)
    if not lines:
        return [None] * len(hex_list)
    p = subprocess.run([mc_bin, '--disassemble', *mc_flags],
                       input='\n'.join(lines) + '\n', text=True, capture_output=True)
    # Match one disassembled line per valid input (llvm-mc skips blank/comment lines, prints one asm line per input line)
    asm_lines = [ln.strip() for ln in p.stdout.splitlines() if ln.strip() and not ln.strip().startswith(('.', '#', ';'))]
    out = [None] * len(hex_list)
    if len(asm_lines) == len(valid_idx):
        for idx, asm in zip(valid_idx, asm_lines):
            out[idx] = asm
        return out
    # Fallback: disassemble individually if some inputs errored
    for idx, inp in zip(valid_idx, lines):
        r = subprocess.run([mc_bin, '--disassemble', *mc_flags], input=inp + '\n', text=True, capture_output=True)
        al = [ln.strip() for ln in r.stdout.splitlines() if ln.strip() and not ln.strip().startswith(('.', '#', ';'))]
        if r.returncode == 0 and len(al) == 1:
            out[idx] = al[0]
    return out


def normalize_cost(arch, head, lat):
    if lat <= 0:
        return None
    if arch == 'rv64':
        # SiFive U74 pipeline reports base ALU=3, mul=3, fadd.d=7, fdiv.d=56, div=66
        if head.startswith('mul'):
            return 3
        if lat <= 3:
            return 1
        if lat <= 9:
            return max(2, lat - 2)
        return min(20, max(5, lat // 3))
    return min(20, lat)


def format_cost(lat, uops):
    uops = max(1, uops)
    if uops > 1 or lat == 0:
        return f'@cost {lat} uops={uops}'
    return f'@cost {lat}'


def mca_batch(mca_bin, mca_flags, asm_list):
    """Query llvm-mca in one batched invocation using # LLVM-MCA-BEGIN/END regions -> list of (lat, uops) or None."""
    regions = []
    valid_idx = []
    for i, asm in enumerate(asm_list):
        if not asm:
            continue
        regions.append(f'# LLVM-MCA-BEGIN r_{i}\n{asm}\n# LLVM-MCA-END r_{i}\n')
        valid_idx.append(i)
    out = [None] * len(asm_list)
    if not regions:
        return out
    # Run in chunks of 64 to keep llvm-mca fast and isolate any single unparseable instruction
    for start in range(0, len(regions), 64):
        chunk_reg = regions[start:start + 64]
        chunk_idx = valid_idx[start:start + 64]
        p = subprocess.run([mca_bin, *mca_flags, '-iterations=1', '-resource-pressure=false'],
                           input=''.join(chunk_reg), text=True, capture_output=True)
        if p.returncode == 0:
            cur = None
            for ln in p.stdout.splitlines():
                m0 = re.match(r'^\[(\d+)\]\s+Code Region - r_(\d+)', ln)
                if m0:
                    cur = int(m0.group(2))
                    continue
                if cur is not None:
                    m1 = re.match(r'^\s*(\d+)\s+(\d+)\s+([\d.]+)', ln)
                    if m1:
                        out[cur] = (int(m1.group(2)), max(1, int(m1.group(1))))
                        cur = None
        else:
            # Bisect / run individually for this chunk so one bad instruction doesn't drop the chunk
            for idx, reg in zip(chunk_idx, chunk_reg):
                r = subprocess.run([mca_bin, *mca_flags, '-iterations=1', '-resource-pressure=false'],
                                   input=reg, text=True, capture_output=True)
                if r.returncode != 0:
                    continue
                m1 = re.search(r'^\s*(\d+)\s+(\d+)\s+([\d.]+)', r.stdout, re.M)
                if m1:
                    out[idx] = (int(m1.group(2)), max(1, int(m1.group(1))))
    return out


def annotate_arch(arch, write=True):
    cfg = CONFIG[arch]
    mc_bin = find_tool(['llvm-mc-18', 'llvm-mc'])
    mca_bin = find_tool(['llvm-mca-18', 'llvm-mca'])
    gen_path = os.path.join(ROOT, cfg['gen'])
    lines, rules = parse_rules(gen_path, cfg)
    stmts = [r[2] for r in rules]
    hexes = probe_all(cfg['lib'], stmts)
    # Retry failed probes with pattern-instantiated fallback
    for i, (ridx, head, stmt) in enumerate(rules):
        if hexes[i] is None:
            alt = instantiate_rule(lines[ridx], cfg)
            if alt and alt != stmt:
                hx = probe_all(cfg['lib'], [alt])[0]
                if hx:
                    hexes[i] = hx
    asms = disasm_all(mc_bin, cfg['mc_flags'], hexes)
    metrics = mca_batch(mca_bin, cfg['mca_flags'], asms)

    cost_by_line = {}
    multi_uop = 0
    for (ridx, head, _), met in zip(rules, metrics):
        if met is None:
            continue
        lat, uops = met
        c = normalize_cost(arch, head, lat)
        if c is not None:
            cost_by_line[ridx] = (c, uops)
            if uops > 1:
                multi_uop += 1

    if write:
        out = []
        for idx, ln in enumerate(lines):
            if idx in cost_by_line:
                c, uops = cost_by_line[idx]
                tag = format_cost(c, uops)
                if out and out[-1].startswith('@cost '):
                    out[-1] = tag
                else:
                    out.append(tag)
            out.append(ln)
        pathlib.Path(gen_path).write_text('\n'.join(out) + '\n')

    print(f'{arch}: {len(cost_by_line)}/{len(rules)} candidate rules annotated ({multi_uop} multi-uop) (from {cfg["gen"]})')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('arches', nargs='*', default=['x64', 'a64', 'rv64'])
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    for a in args.arches:
        annotate_arch(a, write=not args.dry_run)


if __name__ == '__main__':
    main()
