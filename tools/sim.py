#!/usr/bin/env python3
"""A simulator built from rules and meanings alone (issue #108, steps 4 and 6).

Runs a static Linux RV64 or AArch64 ELF, chosen by its e_machine: bytes decode by running the rules backwards (`tools/dis.py`), and each
decoded statement executes by its meaning (`tools/means.py`, SPEC 15). There is no hand-written
decoder or instruction semantics. Straight runs of statements up to the first one that can change
the pc compile into one Python function, cached by address.

Linux services: read, write, openat, close, exit, exit_group and anonymous mmap, served by the host.

usage: sim.py [--lib FILE] [--stats] ELF [ARG ...]
Exits with the program's exit status."""
import argparse
import os
import re
import struct
import sys
import time

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import mmodel  # noqa: E402  (loads means.py and dis.py under their own names)

mn, fdis = mmodel.mn, mmodel.fdis
M = (1 << 64) - 1
PAGE = 4096
STACK_TOP = 0x3f_ffff_f000
STACK_SIZE = 8 << 20
MMAP_BASE = 0x20_0000_0000


class Fault(Exception):
    pass


class Memory:
    """Paged little-endian memory. Pages exist only inside mapped ranges; anything else faults."""

    def __init__(s):
        s.pages = {}
        s.ranges = []

    def map(s, lo, hi):
        s.ranges.append((lo, hi))

    def page(s, p):
        a = p * PAGE
        for lo, hi in s.ranges:
            if lo <= a < hi or lo < a + PAGE <= hi:
                pg = s.pages[p] = bytearray(PAGE)
                return pg
        raise Fault(f'access to unmapped {a:#x}')

    def load(s, n, a):
        o = a & (PAGE - 1)
        if o + n <= PAGE:
            pg = s.pages.get(a >> 12) or s.page(a >> 12)
            return int.from_bytes(pg[o:o + n], 'little')
        return int.from_bytes(bytes(s.load(1, (a + k) & M) for k in range(n)), 'little')

    def store(s, n, a, v):
        o = a & (PAGE - 1)
        if o + n <= PAGE:
            pg = s.pages.get(a >> 12) or s.page(a >> 12)
            pg[o:o + n] = (v & ((1 << (8 * n)) - 1)).to_bytes(n, 'little')
            return
        for k in range(n):
            s.store(1, (a + k) & M, v >> (8 * k))

    def write(s, a, data):
        for k, b in enumerate(data):
            s.store(1, a + k, b)

    def read(s, a, n):
        return bytes(s.load(1, a + k) for k in range(n))

    def cstr(s, a):
        out = bytearray()
        while (b := s.load(1, a + len(out))):
            out.append(b)
        return bytes(out)


# Per machine: lib, the trap a system call raises, its number register, argument registers, and where sp lives
# (a register number, or a state scalar). Both use the generic Linux system call numbers.
ABI = {
    243: dict(lib='rv64.fi', trap='ecall', nr=17, args=(10, 11, 12, 13, 14, 15), sp=2),
    183: dict(lib='a64.fi', trap='svc', nr=8, args=(0, 1, 2, 3, 4, 5), sp='sp'),
}


def machine(path):
    with open(path, 'rb') as f:
        head = f.read(20)
    if head[:4] != b'\x7fELF' or head[4] != 2:
        raise SystemExit(f'{path}: not an ELF64 file')
    m = struct.unpack_from('<H', head, 18)[0]
    if m not in ABI:
        raise SystemExit(f'{path}: machine {m} has no ABI here (known: {sorted(ABI)})')
    return m


class Sim:
    def __init__(s, lib_path, abi):
        s.abi = abi
        s.lib = mn.Lib(lib_path)
        s.dis = fdis.Dis(lib_path)
        s.mem = Memory()
        s.R = {f: [0] * n for f, (n, _) in s.lib.files.items()}
        s.S = {n: 0 for n in s.lib.scalars}
        s.blocks = {}
        s.steps = 0
        s.brk = MMAP_BASE
        s.exit = None

    # -- loading
    def load_elf(s, path, argv):
        img = open(path, 'rb').read()
        if img[:4] != b'\x7fELF' or img[4] != 2:
            raise SystemExit(f'{path}: not an ELF64 file')
        entry, phoff = struct.unpack_from('<QQ', img, 24)
        phentsize, phnum = struct.unpack_from('<HH', img, 54)
        for k in range(phnum):
            ptype, _, off, vaddr, _, filesz, memsz, _ = struct.unpack_from('<IIQQQQQQ', img, phoff + k * phentsize)
            if ptype != 1:
                continue
            s.mem.map(vaddr, vaddr + memsz)
            s.mem.write(vaddr, img[off:off + filesz])
            s.image = (vaddr, vaddr + filesz)
        s.mem.map(STACK_TOP - STACK_SIZE, STACK_TOP)
        # the initial stack: argc, argv[], 0, envp[] (none), 0, auxv AT_NULL
        strs, sp = [], STACK_TOP - PAGE
        for a in argv:
            b = os.fsencode(a) + b'\0'
            sp -= len(b)
            s.mem.write(sp, b)
            strs.append(sp)
        words = [len(argv), *strs, 0, 0, 0, 0]
        sp = (sp - 8 * len(words)) & ~15
        for k, w in enumerate(words):
            s.mem.store(8, sp + 8 * k, w)
        if isinstance(s.abi['sp'], int):
            s.R['reg'][s.abi['sp']] = sp
        else:
            s.S[s.abi['sp']] = sp
        s.pc = entry

    # -- decoding and compiling
    def statement(s, pc):
        code = s.mem.read(pc, 16)
        hit = s.dis.one(code, pc, plain=False)
        if not hit:
            raise Fault(f'cannot decode {code[:4].hex()} at {pc:#x}')
        text, size, _ = hit
        found = s.lib.find(text)
        if not found:
            raise Fault(f'no meaning for {text!r} at {pc:#x}')
        return text, size, s.lib.bind(found[0], found[1], {'$': pc})

    def block(s, pc):
        """Compile the straight run from pc: def blk(R, S, LD, ST, U) -> (next pc, trap, statements run).
        Registers live in locals for the block and are written back at its end."""
        body = []
        at, n = pc, 0
        while True:
            text, size, ir = s.statement(at)
            n += 1
            body.append(f'    # {at:#x}: {text}')
            body.append('    npc = None; trap = None')
            body += mn.Concrete.body(ir, at, size, 4, reg='{f}_{i}', load='LD({n}, {a})', store='ST({n}, {a}, {v})',
                                     tag=f'_{n}')
            ends = any(x[0] in ('wpc', 'trap') for x in walk(ir))
            at += size
            if ends or n >= 64:
                break
        code = '\n'.join(body)
        used = sorted(set(re.findall(r'\b(f?reg)_(\d+)\b', code)))
        written = sorted(set(re.findall(r'^\s*(f?reg)_(\d+) = ', code, re.M)))
        lines = ['def blk(R, S, LD, ST, U):']
        lines += [f'    {f}_{i} = R[{f!r}][{i}]' for f, i in used]
        lines.append(code)
        lines += [f'    R[{f!r}][{i}] = {f}_{i}' for f, i in written]
        lines.append(f'    return ({at & M} if npc is None else npc), trap, {n}')
        src = '\n'.join(lines)
        ns = {'_bin': mn._bin, '_call': mn._call, '_BITS': dict(s.lib.scalars)}
        exec(compile(src, f'<block {pc:#x}>', 'exec'), ns)
        return ns['blk']

    # -- running
    def run(s, limit=None):
        R, X, S, mem = s.R, s.R['reg'], s.S, s.mem
        LD, ST = mem.load, mem.store

        def U():
            raise Fault('an undefined value was used')
        blocks, pc = s.blocks, s.pc
        while s.exit is None:
            blk = blocks.get(pc)
            if blk is None:
                blk = blocks[pc] = s.block(pc)
            npc, trap, n = blk(R, S, LD, ST, U)
            s.steps += n
            if trap == s.abi['trap']:
                s.syscall()
            elif trap:
                raise Fault(f'trap {trap} in the block at {pc:#x}')
            pc = s.pc = npc
            if limit and s.steps > limit:
                raise Fault('step limit')
        return s.exit

    def syscall(s):
        a, (A0, A1, A2, A3, A4, _) = s.R['reg'], s.abi['args']
        n, x0, x1, x2 = a[s.abi['nr']], a[A0], a[A1], a[A2]
        mem = s.mem
        if n == 63:                      # read(fd, buf, len)
            data = os.read(x0, x2)
            mem.write(x1, data)
            r = len(data)
        elif n == 64:                    # write(fd, buf, len)
            r = os.write(x0, mem.read(x1, x2))
        elif n == 56:                    # openat(dirfd, path, flags, mode)
            path = mem.cstr(x1)
            try:
                r = os.open(path, x2, a[A3], dir_fd=None if mn.sg(x0) == -100 else x0)
            except OSError as e:
                r = -e.errno
        elif n == 57:                    # close(fd)
            try:
                os.close(x0)
                r = 0
            except OSError as e:
                r = -e.errno
        elif n in (93, 94):              # exit, exit_group
            s.exit = x0 & 255
            return
        elif n == 222:                   # mmap(0, len, prot, flags, -1, 0): anonymous only
            if a[A4] & M != M:
                raise Fault('mmap of a file')
            size = (x1 + PAGE - 1) & ~(PAGE - 1)
            r = s.brk
            mem.map(r, r + size)
            s.brk += size + PAGE
        else:
            raise Fault(f'syscall {n}')
        a[A0] = r & M


def walk(ir):
    for x in ir:
        yield x
        if x[0] == 'if':
            yield from walk(x[2])
            yield from walk(x[3])


def main():
    ap = argparse.ArgumentParser(description='Run an RV64 or AArch64 Linux ELF on rules and meanings')
    ap.add_argument('--lib', help='rules and meanings (default: by the ELF machine)')
    ap.add_argument('--stats', action='store_true')
    ap.add_argument('elf')
    ap.add_argument('args', nargs=argparse.REMAINDER)
    a = ap.parse_args()
    t0 = time.time()
    abi = ABI[machine(a.elf)]
    sim = Sim(a.lib or os.path.join(ROOT, 'lib', abi['lib']), abi)
    sim.load_elf(a.elf, [a.elf, *a.args])
    try:
        code = sim.run()
    except Fault as e:
        sys.stderr.write(f'sim: {e} (after {sim.steps} statements)\n')
        sys.exit(125)
    if a.stats:
        dt = time.time() - t0
        sys.stderr.write(f'sim: {sim.steps} statements in {dt:.1f}s ({sim.steps / dt / 1e6:.2f} M/s), '
                         f'{len(sim.blocks)} blocks\n')
    sys.exit(code)


if __name__ == '__main__':
    main()
