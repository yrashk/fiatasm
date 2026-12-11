#!/usr/bin/env python3
"""Run every SSA program in tests/ssa on every target and compare the outputs.

Each `tests/ssa/*.ssa` defines `func test() : i64` and states its answer on a line
`; expect: N`. tools/ssa_interp.py must compute N as the last line, and every target must
print exactly what the interpreter prints. The program is assembled for x86-64, AArch64, RISC-V 64 (ELF, Linux) and
WebAssembly (lira-wasm, run by Node). Every target must print the expected answer.
With --self, the self-hosted build/fiat-x64 must also give the same bytes as fiat0.

Usage: tests/ssa/run.py [--self] [--dir DIR] FIAT0 [NAME...]
"""
import os, re, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.join(ROOT, 'tests', 'ssa')

ELF = '''include "{root}/lib/lira-{isa}.fi"
include "{root}/lib/elf.fi"
include "{root}/lib/linux.fi"
include "{root}/lib/std.fi"
include "{root}/lib/ssa.fi"
include "{root}/tests/ssa/harness.fi"
include "{prog}"
image_end:
let bss_end = image_end + 0x10000
'''
WASM = '''include "{root}/lib/lira-wasm.fi"
include "{root}/lib/std.fi"
wasm.module.begin
org WASM_BASE
data_start:
start:
    call main
    set r0, 0
    dev DEV_EXIT
include "{root}/lib/ssa.fi"
include "{root}/tests/ssa/harness.fi"
include "{prog}"
image_end:
'''

def which(*names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None

RUNNERS = {
    'x64': [],
    'a64': [which('qemu-aarch64-static', 'qemu-aarch64')],
    'rv64': [which('qemu-riscv64-static', 'qemu-riscv64')],
    'wasm': [which('node'), os.path.join(ROOT, 'tools', 'fiat-wasm.js')],
}

def main():
    args = sys.argv[1:]
    self_host = '--self' in args
    args = [a for a in args if a != '--self']
    here = HERE
    if '--dir' in args:
        i = args.index('--dir')
        here = args[i + 1]
        del args[i:i + 2]
    fiat0, names = args[0], args[1:]
    progs = sorted(f for f in os.listdir(here) if f.endswith('.ssa'))
    if names:
        progs = [p for p in progs if p[:-4] in names]
    tmp = tempfile.mkdtemp()
    bad = 0
    runs = 0
    for prog in progs:
        path = os.path.join(here, prog)
        m = re.search(r'^; expect: (-?\d+)$', open(path).read(), re.M)
        if not m:
            print(f'FAIL {prog}: no "; expect: N" line'); bad += 1; continue
        ref = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'ssa_interp.py'), path], capture_output=True)
        want = ref.stdout
        last = want.decode('latin-1').rstrip('\n').split('\n')[-1]
        if ref.returncode or last != m.group(1):
            print(f'FAIL {prog}: interpreter says {last!r} (exit {ref.returncode}) {ref.stderr.decode()[-300:]}, file expects {m.group(1)}'); bad += 1
        for isa, runner in RUNNERS.items():
            if None in runner:
                print(f'SKIP {prog} {isa}: no runner'); continue
            src = os.path.join(tmp, f'{prog}-{isa}.fi')
            out = os.path.join(tmp, f'{prog}-{isa}.bin')
            text = (WASM if isa == 'wasm' else ELF).format(root=ROOT, isa=isa, prog=path)
            open(src, 'w').write(text)
            r = subprocess.run([fiat0, src, out], capture_output=True, text=True)
            if r.returncode:
                print(f'FAIL {prog} {isa}: {r.stderr.strip()}'); bad += 1; continue
            if self_host and isa != 'wasm':
                out2 = out + '.self'
                r2 = subprocess.run([os.path.join(ROOT, 'build', 'fiat-x64'), src, out2], capture_output=True, text=True)
                if r2.returncode or open(out, 'rb').read() != open(out2, 'rb').read():
                    print(f'FAIL {prog} {isa}: fiat-x64 differs from fiat0 {r2.stderr.strip()}'); bad += 1
            os.chmod(out, 0o755)
            try:
                r = subprocess.run(runner + [out], capture_output=True, timeout=60)
                got = r.stdout
            except subprocess.TimeoutExpired:
                got = 'timeout'
            runs += 1
            if got != want:
                print(f'FAIL {prog} {isa}: want {want[-200:]!r} got {got[-200:]!r} (exit {r.returncode})'); bad += 1
    shutil.rmtree(tmp)
    print(f'ssa: {len(progs)} programs, {runs} runs, {bad} failures')
    sys.exit(1 if bad else 0)

main()
