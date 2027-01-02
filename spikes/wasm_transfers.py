#!/usr/bin/env python3
"""Count executed x64 transfers in one verified upstream batch using Unicorn.

Use after wasm_projects_bench.py with the same cache and both libraries.
Only the four freestanding fixtures are supported. Each has a single
mutable i32 stack pointer, one memory and no imports. The emulated entry
uses the layout in lib/wasm-entry.fi. Counts are instruction visits, not
cycles. REP instructions can produce multiple visits.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
import ctypes as c
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import subprocess
import tempfile

import unicorn as u
from unicorn.x86_const import (UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RIP,
                               UC_X86_REG_RSI, UC_X86_REG_RSP)

from wasm_profile import disassemble
import wasm_projects_bench as suite
from wasm_state import Module, image, own, state_api


def classify(text):
    text = re.sub(r'^rex\S* ', '', text)
    op, _, operands = text.partition(' ')
    if '[' in operands:
        if op == 'lea':
            return 'address'
        if '[rbp' in operands:
            return 'local frame'
        if '[rbx' in operands:
            return 'operand stack'
        return 'other memory'
    if op in ('movd', 'movq') and 'xmm' in operands:
        return 'XMM transfer'
    if op == 'movabs' or (op == 'mov' and ',0x' in operands):
        return 'immediate'
    if op == 'mov':
        return 'register copy'
    return 'other'


def trace(tmp, lib, name, cache, manifest):
    path = cache / (name + '.wasm')
    wasm = path.read_bytes()
    inputs = path.with_suffix('.bin').read_bytes()
    expected = path.with_suffix('.out').read_bytes()
    for data, key in [(wasm, 'wasm'), (inputs, 'input'), (expected, 'result')]:
        if sha256(data).hexdigest() != manifest[key + '_sha256']:
            raise ValueError(f'{name}: {key} digest mismatch')
    listing = subprocess.check_output(['wasm-objdump', '-x', path], text=True)
    match = re.search(r'Global\[1\]:\s+- global\[0\] i32 mutable=1 <__stack_pointer> - init i32=(\d+)', listing)
    if not match or 'Import[' in listing:
        raise ValueError(f'{name}: unexpected fixture layout')
    with ExitStack() as stack:
        module = Module(lib, stack, wasm)
        field = ('batch_' + name).encode()
        program = own(stack, lib.fw_free, lib.fw_export_aot, module.handle, field, len(field))
        code, slots = image(lib, program)
        size = c.c_size_t()
        mem = lib.fw_instance_memory(module.instance(), c.byref(size))
        initial = c.string_at(mem, size.value)
    binary = tmp / name
    binary.write_bytes(code)
    entry, state, frame, linear = 0x100000, 0x200000, 0x400000, 0x800000
    ret, rsp = entry + 0x10000, state + 0x20000 - 8
    end = len(initial) + 4 * 65536
    limit = frame + 8 * (slots + 131072)
    vm = u.Uc(u.UC_ARCH_X86, u.UC_MODE_64)
    vm.mem_map(entry, 0x10000)
    vm.mem_write(entry, code)
    vm.mem_map(state, 0x20000)
    vm.mem_map(frame, (limit - frame + 4095) & -4096)
    vm.mem_map(linear, end)
    vm.mem_write(linear, initial)
    vm.mem_write(linear + len(initial), inputs)
    out = linear + len(initial) + suite.bench.OUT
    vm.mem_write(out, b'\xa5' * len(expected))
    vm.mem_write(state, struct.pack('<6Q', linear, state + 64, end, limit, 0, int(match[1])))
    vm.mem_write(state + 64, struct.pack('<Q', end))
    vm.mem_write(frame, struct.pack('<Q', len(initial)))
    vm.mem_write(rsp, struct.pack('<Q', ret))
    vm.reg_write(UC_X86_REG_RSP, rsp)
    vm.reg_write(UC_X86_REG_RDI, frame)
    vm.reg_write(UC_X86_REG_RSI, state)
    hits = Counter()

    def visit(vm, address, size, data):
        hits[address - entry] += 1

    vm.hook_add(u.UC_HOOK_CODE, visit)
    vm.emu_start(entry, ret, count=100_000_000)
    if (vm.reg_read(UC_X86_REG_RIP) != ret or vm.reg_read(UC_X86_REG_RAX) or
            vm.mem_read(frame, 8) != struct.pack('<Q', suite.ROWS) or
            vm.mem_read(out, len(expected)) != expected):
        raise ValueError(f'{name}: result differs from Node or execution incomplete')
    totals = Counter()
    for pc, count in hits.items():
        totals[classify(disassemble(binary, pc))] += count
    return dict(image_sha256=sha256(code).hexdigest(), visits=sum(hits.values()),
                categories=totals, offsets=dict(sorted(hits.items())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('benchmark', type=Path)
    parser.add_argument('--cache', type=Path, default=Path('build/wasm-projects'))
    parser.add_argument('--output', type=Path, required=True)
    for key in ['baseline', 'current']:
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    bench = json.loads(args.benchmark.read_text())
    report = dict(benchmark=args.benchmark.name, rows=suite.ROWS, unicorn=u.__version__,
                  method=__doc__, results={})
    with tempfile.TemporaryDirectory() as tmp:
        for key in ['baseline', 'current']:
            library = getattr(args, key).resolve()
            if sha256(library.read_bytes()).hexdigest() != bench['libraries'][key]['sha256']:
                raise ValueError(f'{key} library mismatch')
            lib = state_api(library)
            report['results'][key] = {}
            for name, manifest in bench['modules'].items():
                if name not in suite.SOURCES:
                    raise ValueError(name)
                row = trace(Path(tmp), lib, name, args.cache, manifest)
                print(key, name, row['categories'], flush=True)
                report['results'][key][name] = row
    args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
