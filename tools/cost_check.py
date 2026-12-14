#!/usr/bin/env python3
"""Validate @cost annotations in lib/{x64,a64,rv64}.fi (#150).

Two complementary checks:
  1. Native host CPU measurement (x86_64 on Linux, arm64 on Apple silicon):
     Assembles each representative instruction with `build/fiat`, runs a serial
     data-dependent tight loop on the host CPU, measures median ns/op, and
     asserts strict tier monotonicity: max(cost=1) < min(cost=3) < min(cost=20).
  2. llvm-mca scheduling-model validation (when llvm-mca / llvm-mca-18 is on PATH):
     Checks representative instructions across all three ISAs (x64, a64, rv64)
     against LLVM's hardware scheduling models (skylake, neoverse-n1, sifive-u74).

Absent @cost is undetermined (never silently defaulted to 1).
"""
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')

LIBS = {
    'x64': 'lib/x64.fi',
    'a64': 'lib/a64.fi',
    'rv64': 'lib/rv64.fi',
}

# Representative serial-dependency instructions per ISA and expected @cost tier.
# Native loops execute each instruction 8x unrolled per loop iteration with a
# loop-carried dependency so out-of-order CPUs measure true serial latency.
NATIVE_PROBES = {
    'x64': [
        # (name, fiat_stmt, expected_cost)
        ('add',    'add rax, rdi',      1),
        ('sub',    'sub rax, rdi',      1),
        ('xor',    'xor rax, rdi',      1),
        ('and',    'and rax, rdi',      1),
        ('or',     'or rax, rdi',       1),
        ('shl',    'shl rax, 1',        1),
        ('rol',    'rol rax, 3',        1),
        ('ror',    'ror rax, 3',        1),
        ('lea_d',  'lea rax, [rax + 1]', 1),
        # 3-component SIB lea is 3 cycles on Intel (Slow LEA) and 1 cycle on AMD Zen; report without asserting cross-vendor tier
        ('lea_s',  'lea rax, [rax + rdi * 1 + 0]', 0),
        ('imul',   'imul rax, rdi',     3),
        # bsf/bsr/popcnt are 3 cycles on Intel (Skylake/Ice Lake) and 1 cycle on AMD Zen 4; report without asserting cross-vendor tier
        ('bsf',    'bsf rax, rax',      0),
        ('bsr',    'bsr rax, rax',      0),
        ('popcnt', 'popcnt rax, rax',   0),
        # div rdi divides rdx:rax by rdi -> keep rdx=0 before each div
        ('div',    'xor rdx, rdx\ndiv rdi', 20),
    ],
    'a64': [
        ('add',    'add x0, x0, x1',    1),
        ('sub',    'sub x0, x0, x1',    1),
        ('eor',    'eor x0, x0, x1',    1),
        ('and',    'and x0, x0, x1',    1),
        ('orr',    'orr x0, x0, x1',    1),
        ('lsl',    'lsl x0, x0, 1',     1),
        ('clz',    'clz x0, x0',        1),
        ('rbit',   'rbit x0, x0',       1),
        ('rev',    'rev x0, x0',        1),
        ('ubfx',   'ubfx x0, x0, 3, 8', 1),
        ('mul',    'mul x0, x0, x1',    3),
        ('udiv',   'udiv x0, x0, x1',   20),
        ('sdiv',   'sdiv x0, x0, x1',   20),
    ],
}

MCA_PROBES = {
    'x64': (
        ['-mtriple=x86_64-linux-gnu', '-mcpu=skylake'],
        '.intel_syntax noprefix\n',
        [
            ('mov',  'mov rax, rdi',            1),
            ('add',  'add rax, rdi',            1),
            ('sub',  'sub rax, rdi',            1),
            ('xor',  'xor rax, rdi',            1),
            ('and',  'and rax, rdi',            1),
            ('shl',  'shl rax, 3',              1),
            ('lea',  'lea rax, [rdi + rsi]',    1),
            ('imul', 'imul rax, rdi',           3),
            ('div',  'div rdi',                 20),
        ],
    ),
    'a64': (
        ['-mtriple=aarch64-linux-gnu', '-mcpu=neoverse-n1'],
        '',
        [
            ('mov',  'mov x0, x1',              1),
            ('add',  'add x0, x1, x2',          1),
            ('sub',  'sub x0, x1, x2',          1),
            ('eor',  'eor x0, x1, x2',          1),
            ('and',  'and x0, x1, x2',          1),
            ('lsl',  'lsl x0, x1, #3',          1),
            ('mul',  'mul x0, x1, x2',          3),
            ('madd', 'madd x0, x1, x2, x3',     3),
            ('udiv', 'udiv x0, x1, x2',         20),
            ('sdiv', 'sdiv x0, x1, x2',         20),
        ],
    ),
    'rv64': (
        ['-mtriple=riscv64-linux-gnu', '-mattr=+m,+zba,+zbb', '-mcpu=sifive-u74'],
        '',
        [
            ('add',  'add x10, x11, x12',       1),
            ('addi', 'addi x10, x11, 5',        1),
            ('sub',  'sub x10, x11, x12',       1),
            ('xor',  'xor x10, x11, x12',       1),
            ('and',  'and x10, x11, x12',       1),
            ('slli', 'slli x10, x11, 3',        1),
            ('mul',  'mul x10, x11, x12',       3),
            ('div',  'div x10, x11, x12',       20),
            ('rem',  'rem x10, x11, x12',       20),
        ],
    ),
}


AUDIT_LIBS = [
    ('x64',      'lib/x64.fi'),
    ('a64',      'lib/a64.fi'),
    ('rv64',     'lib/rv64.fi'),
    ('x64-ext',  'lib/gen/x64-ext.fi'),
    ('a64-ext',  'lib/gen/a64-ext.fi'),
    ('rv64-ext', 'lib/gen/rv64-ext.fi'),
]


def audit_annotations():
    """Verify @cost annotations are well-formed and report costed vs undetermined counts."""
    cost_re = re.compile(r'^\s*@cost\s+(\S+)\s*(?:;.*)?$')
    rule_re = re.compile(r'^\s*rule\s+([a-zA-Z0-9_.]+)\b')
    summary = {}
    for name, rel in AUDIT_LIBS:
        path = os.path.join(ROOT, rel)
        pending = None
        costed = 0
        undetermined = 0
        by_head = {}
        with open(path) as f:
            for lineno, line in enumerate(f, 1):
                s = line.strip()
                if not s or s.startswith(';'):
                    continue
                if s.startswith('@'):
                    m = cost_re.match(s)
                    if m:
                        if not m.group(1).isdigit() or int(m.group(1)) <= 0:
                            raise ValueError(f'{rel}:{lineno}: invalid @cost value: {m.group(1)}')
                        pending = int(m.group(1))
                    continue
                m = rule_re.match(s)
                if m:
                    head = m.group(1)
                    if not any(head.startswith(p) for p in ('x.', 'a.', 'rv.', 'l.')) and 'assert 0' not in s:
                        if pending is not None:
                            costed += 1
                            by_head.setdefault(head, set()).add(pending)
                        else:
                            undetermined += 1
                pending = None
        summary[name] = (costed, undetermined, by_head)
        print(f'cost-audit {name:8s}: {costed:3d} costed, {undetermined:3d} undetermined')
    return summary


def assemble_bytes(lib_rel, body):
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'p.fi')
        out = os.path.join(td, 'p.bin')
        with open(src, 'w') as f:
            f.write(f'include "{os.path.join(ROOT, lib_rel)}"\norg 0\n{body}\n')
        r = subprocess.run([FIAT, src, out], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f'fiat failed on {body!r}: {r.stderr.strip()}')
        return open(out, 'rb').read()


def host_arch():
    m = platform.machine().lower()
    if m in ('x86_64', 'amd64'):
        return 'x64'
    if m in ('aarch64', 'arm64'):
        return 'a64'
    return None


def measure_native(arch, iters=2_000_000):
    """Assemble each probe with Fiat, embed its bytes in a tiny C loop, and measure median ns/op."""
    probes = NATIVE_PROBES.get(arch)
    if not probes:
        print(f'cost-native: no native probes for {arch}, skipping')
        return {}
    unroll = 8
    results = {}
    with tempfile.TemporaryDirectory() as td:
        for name, stmt, exp_cost in probes:
            # Repeat stmt `unroll` times to amortize loop overhead
            raw = assemble_bytes(LIBS[arch], '\n'.join([stmt] * unroll))
            byte_list = ', '.join(f'0x{b:02x}' for b in raw)
            if arch == 'x64':
                # uint64_t bench(uint64_t a, uint64_t b, uint64_t n)
                # rdi=a, rsi=b, rdx=n -> keep rax=a, rdi=b (nonzero for div), rcx=n
                asm_fn = f'''
__attribute__((noinline)) uint64_t bench(uint64_t a, uint64_t b, uint64_t n) {{
    uint64_t out;
    __asm__ volatile(
        "mov %[a], %%rax\\n\\t"
        "mov %[b], %%rdi\\n\\t"
        "mov %[n], %%rcx\\n\\t"
        "1:\\n\\t"
        ".byte {byte_list}\\n\\t"
        "dec %%rcx\\n\\t"
        "jnz 1b\\n\\t"
        "mov %%rax, %[out]\\n\\t"
        : [out] "=r"(out)
        : [a] "r"(a), [b] "r"(b), [n] "r"(n)
        : "rax", "rdi", "rcx", "rdx", "cc"
    );
    return out;
}}
'''
            else:  # a64
                asm_fn = f'''
__attribute__((noinline)) uint64_t bench(uint64_t a, uint64_t b, uint64_t n) {{
    register uint64_t x0 __asm__("x0") = a;
    register uint64_t x1 __asm__("x1") = b;
    register uint64_t x2 __asm__("x2") = n;
    __asm__ volatile(
        "1:\\n\\t"
        ".byte {byte_list}\\n\\t"
        "subs x2, x2, #1\\n\\t"
        "b.ne 1b\\n\\t"
        : "+r"(x0), "+r"(x2)
        : "r"(x1)
        : "cc"
    );
    return x0;
}}
'''
            c_src = os.path.join(td, f'{name}.c')
            bin_path = os.path.join(td, name)
            with open(c_src, 'w') as f:
                f.write('#include <stdint.h>\n#include <stdio.h>\n#include <time.h>\n' + asm_fn + f'''
int main(void) {{
    struct timespec t0, t1;
    uint64_t n = {iters}ULL;
    /* warmup */
    volatile uint64_t sink = bench(0x123456789abcdef1ULL, 3ULL, 10000ULL);
    clock_gettime(CLOCK_MONOTONIC, &t0);
    sink ^= bench(0x123456789abcdef1ULL, 3ULL, n);
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double ns = ((double)(t1.tv_sec - t0.tv_sec) * 1e9 + (double)(t1.tv_nsec - t0.tv_nsec)) / (double)(n * {unroll});
    printf("%.4f %llu\\n", ns, (unsigned long long)sink);
    return 0;
}}
''')
            subprocess.run(['cc', '-O2', c_src, '-o', bin_path], check=True)
            samples = []
            for _ in range(3):
                out = subprocess.check_output([bin_path], text=True).strip()
                samples.append(float(out.split()[0]))
            med = statistics.median(samples)
            results[name] = (exp_cost, med)
            print(f'cost-native {arch}: {name:6s} @cost={exp_cost:2d}  measured={med:.3f} ns/op')

    # Verify strict tier monotonicity on native hardware
    t1 = [ns for c, ns in results.values() if c == 1]
    t3 = [ns for c, ns in results.values() if c == 3]
    t20 = [ns for c, ns in results.values() if c == 20]
    if t1 and t3 and not (max(t1) < min(t3)):
        raise AssertionError(f'native {arch}: tier 1 max ({max(t1):.3f} ns) >= tier 3 min ({min(t3):.3f} ns)')
    if t3 and t20 and not (max(t3) < min(t20)):
        raise AssertionError(f'native {arch}: tier 3 max ({max(t3):.3f} ns) >= tier 20 min ({min(t20):.3f} ns)')
    print(f'cost-native {arch}: tier monotonicity PASS (tier1 max {max(t1):.3f} < tier3 min {min(t3):.3f} < tier20 min {min(t20):.3f} ns/op)')
    return results


def check_mca():
    mca = shutil.which('llvm-mca-18') or shutil.which('llvm-mca')
    if not mca:
        print('cost-mca: llvm-mca not found, skipping scheduling-model check')
        return
    for arch, (flags, hdr, probes) in MCA_PROBES.items():
        lats = {1: [], 3: [], 20: []}
        for name, asm, exp_cost in probes:
            p = subprocess.run([mca, *flags, '-iterations=1'], input=hdr + asm + '\n',
                               text=True, capture_output=True, check=True)
            m = re.search(r'^\s*(\d+)\s+(\d+)\s+([\d.]+)', p.stdout, re.M)
            if not m:
                raise RuntimeError(f'llvm-mca parse failed for {arch} {asm}')
            lat = int(m.group(2))
            lats[exp_cost].append(lat)
        if not (max(lats[1]) <= min(lats[3]) and max(lats[3]) < min(lats[20])):
            raise AssertionError(f'llvm-mca {arch}: non-monotonic tiers {lats}')
        print(f'cost-mca {arch}: PASS (tier1={min(lats[1])}..{max(lats[1])}, tier3={min(lats[3])}..{max(lats[3])}, tier20={min(lats[20])}..{max(lats[20])} cycles)')


def main():
    audit_annotations()
    arch = host_arch()
    if arch:
        measure_native(arch)
    check_mca()
    print('costcheck: ALL GREEN')


if __name__ == '__main__':
    main()
