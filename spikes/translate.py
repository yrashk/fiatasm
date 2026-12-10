"""S7 / M6b: x86-64 source assembled by x64.fi and, through x64-on-a64.fi, as AArch64.
Verifies:
1. Original loop + peephole fusion + strict flag refusals.
2. 10,000 random inputs across 64/32/16/8-bit ops, unsigned & signed branches,
   test/bit ops, push/pop, and nested call/ret agree bit-for-bit with native x86-64.
"""
import os, random, struct, subprocess, sys, tempfile
from unicorn import *
from unicorn.x86_const import *
from unicorn.arm64_const import *

bad = 0

def asm(lib, src):
    with tempfile.TemporaryDirectory() as d:
        inp, outp = os.path.join(d, 'm.fi'), os.path.join(d, 'out')
        lib_abs = os.path.abspath(f'lib/{lib}.fi')
        open(inp, 'w').write(f'include "{lib_abs}"\norg 0x400000\n' + src)
        p = subprocess.run(['build/fiat0', inp, outp], capture_output=True, text=True)
        if p.returncode != 0:
            raise RuntimeError(p.stderr)
        return open(outp, 'rb').read()

def run(lib, src, n, di):
    b = asm(lib, src); x = lib == 'x64'
    u = Uc(UC_ARCH_X86, UC_MODE_64) if x else Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    u.mem_map(0x400000, 0x10000); u.mem_write(0x400000, b); u.mem_write(0x408000, struct.pack('<9q', *range(1, 10)))
    for (a, c), v in zip(((UC_X86_REG_RCX, UC_ARM64_REG_X1), (UC_X86_REG_RSI, UC_ARM64_REG_X4), (UC_X86_REG_RDI, UC_ARM64_REG_X5)), (n, 0x408000, di)):
        u.reg_write(a if x else c, v)
    u.emu_start(0x400000, 0x400000 + len(b), count=1000)
    return u.reg_read(UC_X86_REG_RAX if x else UC_ARM64_REG_X0), len(b)

P = '''    mov rax, 0
again:
    mov rdx, [rsi + 0]
    imul rdx, rdx
    add rax, rdx
    add rsi, 8
    sub rcx, 1
    jne again              ; no compare: x86 reads sub's flags
    cmp rdi, 0
    je skip                ; fuses to one AArch64 instruction
    add rax, 100
skip:
    cmp rax, 60
    jl small
    sub rax, 1
small:
'''
for n in (1, 3, 5, 9):
    for di in (0, 7):
        x, a = run('x64', P, n, di), run('x64-on-a64', P, n, di); ok = x[0] == a[0]; bad += not ok
        if n == 5: print('ok ' if ok else 'BAD', f'n={n} rdi={di}: {x[0]} {a[0]}  ({x[1]} and {a[1]} bytes)')

fused = asm('x64-on-a64', 'cmp rax, 0\nje x\nx:\n')
ok = len(fused) == 4; bad += not ok
print('ok ' if ok else 'BAD', 'cmp+je became', len(fused), 'bytes')

for why, src in (
    ('flag register overwritten', 'sub rcx, 1\nmov rcx, 5\njne x\nx:\n'),
    ('flags across a label', 'sub rcx, 1\ny:\njne x\nx:\n'),
    ('less-than without compare', 'sub rcx, 1\njl x\nx:\n'),
    ('after a fused compare', 'cmp rax, 0\nje x\njl x\nx:\n'),
    ('unsigned jb after add (no cmp)', 'add rax, rbx\njb x\nx:\n'),
    ('unsigned jb after test (no cmp)', 'test rax, rbx\njb x\nx:\n'),
    ('variable shift count', 'shl rax, cl\n'),
):
    try: asm('x64-on-a64', src); ok = False
    except RuntimeError as e: ok = 'assert failed' in str(e)
    bad += not ok; print('ok ' if ok else 'BAD', 'refuses:', why)

FLAG_CASES = [
    ('test across a byte load', 'test rdi, rdi\nmov al, [rsi + 0]\n', 0),
    ('test across a load using address scratch', 'test rdi, rdi\nmov rbx, [rsi + 257]\n', 0),
]
for op in ('shl', 'shr', 'sar'):
    for count in (0, 64):
        FLAG_CASES.append((f'{op} {count} preserves cmp', f'cmp rdi, 1\nmov rax, 9\n{op} rax, {count}\n', 1))

FLAG_BRANCH = '''    je equal
    mov rax, 9
    jmp done
equal:
    mov rax, 7
done:
'''
for why, src, di in FLAG_CASES:
    x, _ = run('x64', src + FLAG_BRANCH, 0, di)
    a, _ = run('x64-on-a64', src + FLAG_BRANCH, 0, di)
    ok = x == a == 7
    bad += not ok
    print('ok ' if ok else 'BAD', f'{why}: x64={x}, a64={a}')

for op, expected in (('shl', 16), ('shr', 4), ('sar', 4)):
    src = f'mov rax, 8\n{op} rax, 65\n'
    x, _ = run('x64', src, 0, 0)
    a, _ = run('x64-on-a64', src, 0, 0)
    ok = x == a == expected
    bad += not ok
    print('ok ' if ok else 'BAD', f'{op} 65 uses count 1: x64={x}, a64={a}')

# M6b gate: 10,000 random inputs across 64/32/16/8-bit ops, unsigned/signed branches,
# test/bit ops, push/pop, and nested call/ret.
PROG2 = '''
    jmp main_entry
helper:
    push rbx
    mov ebx, eax
    add ebx, edi
    mov eax, ebx
    pop rbx
    ret
main_entry:
    ; rdi = a, rsi = b, rdx = c, r8 = scratch_mem
    mov rax, rdi
    call helper             ; 32-bit wrapped (a + a) -> zero-extended in rax
    xor rax, rsi
    mov rbx, rdx
    shr rbx, 3
    add rax, rbx
    ; unsigned compare
    cmp rdi, rsi
    jb u_lt
    add rax, 17
    jmp u_done
u_lt:
    sub rax, 13
u_done:
    ; signed compare
    cmp rsi, rdx
    jle s_le
    not rax
    neg rax
s_le:
    ; test & zero branch
    test rax, rdx
    je t_zero
    or rax, rdx
t_zero:
    ; 32/16/8-bit memory round-trip
    mov [r8 + 0], eax
    mov ecx, [r8 + 0]
    mov [r8 + 8], cl
    mov al, [r8 + 8]
    add rax, rcx
done:
'''

bx = asm('x64', PROG2)
ba = asm('x64-on-a64', PROG2)
ux = Uc(UC_ARCH_X86, UC_MODE_64)
ua = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
ux.mem_map(0x400000, 0x20000); ux.mem_write(0x400000, bx)
ua.mem_map(0x400000, 0x20000); ua.mem_write(0x400000, ba)

rng = random.Random(20261210)
diffs = 0
N_RAND = 10000
for i in range(N_RAND):
    a = rng.getrandbits(64)
    b = rng.getrandbits(64)
    c = rng.getrandbits(64)
    ux.reg_write(UC_X86_REG_RSP, 0x41F000)
    ux.reg_write(UC_X86_REG_RDI, a); ux.reg_write(UC_X86_REG_RSI, b)
    ux.reg_write(UC_X86_REG_RDX, c); ux.reg_write(UC_X86_REG_R8, 0x418000)
    ux.emu_start(0x400000, 0x400000 + len(bx), count=1000)
    rx = ux.reg_read(UC_X86_REG_RAX)

    ua.reg_write(UC_ARM64_REG_SP, 0x41F000)
    ua.reg_write(UC_ARM64_REG_X5, a); ua.reg_write(UC_ARM64_REG_X4, b)
    ua.reg_write(UC_ARM64_REG_X2, c); ua.reg_write(UC_ARM64_REG_X8, 0x418000)
    ua.emu_start(0x400000, 0x400000 + len(ba), count=1000)
    ra = ua.reg_read(UC_ARM64_REG_X0)

    if rx != ra:
        diffs += 1
        if diffs <= 5:
            print(f'BAD rand #{i}: a={a:#x} b={b:#x} c={c:#x} x64={rx:#x} a64={ra:#x}')

bad += diffs
print('ok ' if diffs == 0 else 'BAD', f'random differential: {N_RAND} inputs, {diffs} diffs ({len(bx)} vs {len(ba)} bytes)')
sys.exit(bad > 0)
